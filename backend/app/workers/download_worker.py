"""Bounded-concurrency asynchronous download queue and worker pool."""

import asyncio
from datetime import datetime, timezone
import logging
from pathlib import Path
import shutil
import threading
from typing import Optional

from app.api.schemas import CreateDownloadRequest
from app.core.config import Settings
from app.core.security import (
    check_free_disk_space,
    ensure_path_within_directory,
    generate_entity_id,
    sanitize_filename,
    validate_entity_id,
)
from app.database.models import DownloadTask, MediaFile, MediaType, TaskStatus
from app.services.gallery_service import GalleryService
from app.services.media_service import MediaProcessingError, MediaService
from app.services.ytdlp_service import (
    DownloadCancelledError,
    DownloadProgress,
    YtDlpService,
)

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class DownloadWorker:
    """Manages queued download tasks with bounded concurrency."""

    def __init__(
        self,
        settings: Settings,
        ytdlp_service: YtDlpService,
        media_service: MediaService,
        gallery_service: GalleryService,
    ) -> None:
        self.settings = settings
        self.ytdlp_service = ytdlp_service
        self.media_service = media_service
        self.gallery_service = gallery_service

        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._tasks: dict[str, DownloadTask] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._worker_tasks: list[asyncio.Task[None]] = []
        self._active_count = 0
        self._running = False

    async def start(self) -> None:
        """Start the configured number of concurrent worker coroutines."""
        if self._running:
            return
        self.settings.ensure_storage_dirs()
        self._running = True
        self._worker_tasks = [
            asyncio.create_task(self._worker_loop(idx), name=f"download-worker-{idx}")
            for idx in range(self.settings.max_concurrent_downloads)
        ]

    async def stop(self) -> None:
        """Cancel active downloads and stop all worker coroutines gracefully."""
        self._running = False
        for cancel_event in self._cancel_events.values():
            cancel_event.set()

        for worker_task in self._worker_tasks:
            worker_task.cancel()

        if self._worker_tasks:
            await asyncio.gather(*self._worker_tasks, return_exceptions=True)

        self._worker_tasks.clear()
        self._active_count = 0

    async def enqueue(
        self, request: CreateDownloadRequest, validated_url: str
    ) -> DownloadTask:
        """Validate available disk space and enqueue a new download task."""
        check_free_disk_space(
            self.settings.resolved_storage_dir, self.settings.min_free_disk_mb
        )

        now = _utc_now()
        task_id = generate_entity_id()
        task = DownloadTask(
            id=task_id,
            url=validated_url,
            media_type=request.media_type,
            status=TaskStatus.QUEUED,
            format_id=request.format_id,
            quality=request.quality,
            container=request.container,
            audio_bitrate=request.audio_bitrate,
            embed_metadata=request.embed_metadata,
            download_thumbnail=request.download_thumbnail,
            created_at=now,
            updated_at=now,
        )

        self._tasks[task_id] = task
        self._cancel_events[task_id] = threading.Event()
        await self._queue.put(task_id)
        return task

    def list_tasks(
        self, status: Optional[TaskStatus] = None
    ) -> list[DownloadTask]:
        """List download tasks sorted newest first, optionally filtered by status."""
        tasks = list(self._tasks.values())
        if status is not None:
            tasks = [t for t in tasks if t.status == status]
        tasks.sort(key=lambda t: t.created_at, reverse=True)
        return tasks

    def get_task(self, task_id: str) -> Optional[DownloadTask]:
        """Look up a download task by validated ID."""
        validate_entity_id(task_id)
        return self._tasks.get(task_id)

    async def cancel(self, task_id: str) -> DownloadTask:
        """Request cancellation of a queued or active download task."""
        validate_entity_id(task_id)
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(f"Download task '{task_id}' was not found.")

        if task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
            raise ValueError(
                f"Cannot cancel task in terminal status '{task.status.value}'."
            )

        if task.status == TaskStatus.CANCELLED:
            return task

        cancel_event = self._cancel_events.get(task_id)
        if cancel_event is not None:
            cancel_event.set()

        now = _utc_now()
        if task.status == TaskStatus.QUEUED:
            task.status = TaskStatus.CANCELLED
            task.completed_at = now
        elif task.status in (TaskStatus.DOWNLOADING, TaskStatus.PROCESSING):
            task.status = TaskStatus.CANCELLING

        task.updated_at = now
        return task

    def get_queue_stats(self) -> dict[str, int]:
        """Return live concurrency and queue depth metrics."""
        queued_count = sum(
            1 for task in self._tasks.values() if task.status == TaskStatus.QUEUED
        )
        return {
            "max_concurrent_downloads": self.settings.max_concurrent_downloads,
            "active": self._active_count,
            "queued": queued_count,
        }

    async def _worker_loop(self, worker_index: int) -> None:
        """Continuously dequeue and process download tasks."""
        while self._running:
            try:
                task_id = await self._queue.get()
            except asyncio.CancelledError:
                break

            try:
                task = self._tasks.get(task_id)
                cancel_event = self._cancel_events.get(task_id)
                if (
                    task is None
                    or cancel_event is None
                    or task.status == TaskStatus.CANCELLED
                    or cancel_event.is_set()
                ):
                    if task is not None and task.status != TaskStatus.CANCELLED:
                        now = _utc_now()
                        task.status = TaskStatus.CANCELLED
                        task.updated_at = now
                        task.completed_at = now
                    continue

                self._active_count += 1
                try:
                    await self._process_task(task, cancel_event)
                finally:
                    self._active_count -= 1
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Unhandled error in download worker %s", worker_index)
            finally:
                self._queue.task_done()

    async def _process_task(
        self, task: DownloadTask, cancel_event: threading.Event
    ) -> None:
        """Execute download, media probing, and final storage promotion."""
        task_temp_dir = self.settings.temporary_dir / task.id
        try:
            check_free_disk_space(
                self.settings.resolved_storage_dir, self.settings.min_free_disk_mb
            )

            task.status = TaskStatus.DOWNLOADING
            task.updated_at = _utc_now()

            def _on_progress(progress: DownloadProgress) -> None:
                task.progress = progress.progress
                task.speed_bytes_per_sec = progress.speed_bytes_per_sec
                task.eta_seconds = progress.eta_seconds
                task.updated_at = _utc_now()

            artifact = await self.ytdlp_service.download(
                task,
                task_temp_dir,
                cancel_event=cancel_event,
                on_progress=_on_progress,
            )

            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.")

            task.status = TaskStatus.PROCESSING
            task.title = artifact.title
            task.updated_at = _utc_now()

            size_bytes = artifact.media_path.stat().st_size
            duration_seconds = artifact.duration_seconds
            video_codec: Optional[str] = None
            audio_codec: Optional[str] = None
            width: Optional[int] = None
            height: Optional[int] = None

            if self.media_service.check_availability().get("ffprobe"):
                try:
                    metadata = await self.media_service.probe_file(artifact.media_path)
                    size_bytes = metadata.size_bytes or size_bytes
                    if metadata.duration_seconds is not None:
                        duration_seconds = metadata.duration_seconds
                    video_codec = metadata.video_codec
                    audio_codec = metadata.audio_codec
                    width = metadata.width
                    height = metadata.height
                except MediaProcessingError as exc:
                    logger.warning(
                        "ffprobe failed for task %s (%s); continuing with file stats",
                        task.id,
                        exc,
                    )

            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.")

            ext = artifact.media_path.suffix.lower()
            if not ext:
                ext = ".mp3" if task.media_type == MediaType.AUDIO else ".mp4"

            file_id = generate_entity_id()
            stored_filename = f"{file_id}{ext}"
            dest_media_path = ensure_path_within_directory(
                self.settings.downloads_dir / stored_filename,
                self.settings.downloads_dir,
            )
            shutil.move(str(artifact.media_path), str(dest_media_path))

            dest_thumb_path: Optional[Path] = None
            if artifact.thumbnail_path is not None and artifact.thumbnail_path.is_file():
                thumb_ext = artifact.thumbnail_path.suffix.lower() or ".jpg"
                thumb_candidate = ensure_path_within_directory(
                    self.settings.thumbnails_dir / f"{file_id}{thumb_ext}",
                    self.settings.thumbnails_dir,
                )
                shutil.move(str(artifact.thumbnail_path), str(thumb_candidate))
                dest_thumb_path = thumb_candidate

            display_filename = f"{sanitize_filename(artifact.title)}{ext}"
            now = _utc_now()
            media_file = MediaFile(
                id=file_id,
                task_id=task.id,
                title=artifact.title,
                filename=display_filename,
                stored_filename=stored_filename,
                file_path=dest_media_path,
                media_type=task.media_type,
                extension=ext.lstrip("."),
                size_bytes=size_bytes,
                duration_seconds=duration_seconds,
                video_codec=video_codec,
                audio_codec=audio_codec,
                width=width,
                height=height,
                thumbnail_path=dest_thumb_path,
                created_at=now,
            )
            self.gallery_service.register_file(media_file)

            task.status = TaskStatus.COMPLETED
            task.progress = 100.0
            task.eta_seconds = 0
            task.file_id = file_id
            task.updated_at = now
            task.completed_at = now

        except DownloadCancelledError:
            now = _utc_now()
            task.status = TaskStatus.CANCELLED
            task.error_message = None
            task.updated_at = now
            task.completed_at = now
        except Exception as exc:
            now = _utc_now()
            task.status = TaskStatus.FAILED
            task.error_message = str(exc)
            task.updated_at = now
            task.completed_at = now
        finally:
            shutil.rmtree(task_temp_dir, ignore_errors=True)
