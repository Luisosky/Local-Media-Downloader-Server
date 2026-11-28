"""Bounded-concurrency asynchronous download queue and worker pool."""

import asyncio
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime, timezone
import errno
import logging
import os
from pathlib import Path
import secrets
import shutil
import threading
import time
from typing import Any, AsyncIterator, Optional

from app.api.schemas import CreateDownloadRequest, DownloadTaskResponse
from app.core.config import Settings
from app.core.security import (
    check_free_disk_space,
    ensure_path_within_directory,
    generate_entity_id,
    sanitize_filename,
    validate_entity_id,
)
from app.database.models import DownloadTask, MediaFile, MediaType, TaskStatus
from app.database.sqlite import (
    ACTIVE_TASK_STATUSES,
    SQLiteDatabase,
    TERMINAL_TASK_STATUSES,
)
from app.services.gallery_service import GalleryService
from app.services.media_service import MediaProcessingError, MediaService
from app.services.storage_service import StorageService
from app.services.ytdlp_service import (
    DownloadCancelledError,
    DownloadProgress,
    YtDlpService,
)

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def _promote_file_safely(src: Path, dest: Path, allowed_dir: Path) -> Path:
    """Atomically promote src to dest inside allowed_dir, handling cross-device EXDEV."""
    resolved_dest = ensure_path_within_directory(dest, allowed_dir)
    if not src.is_file():
        raise FileNotFoundError(f"Source file does not exist: {src}")

    resolved_dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(src, resolved_dest)
        return resolved_dest
    except OSError as exc:
        is_exdev = exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == 17
        if not is_exdev:
            raise

    staging_name = f".{resolved_dest.name}.{secrets.token_hex(6)}.tmp"
    staging_path = ensure_path_within_directory(
        resolved_dest.parent / staging_name, allowed_dir
    )
    try:
        shutil.copyfile(src, staging_path)
        os.replace(staging_path, resolved_dest)
    except BaseException:
        staging_path.unlink(missing_ok=True)
        raise

    src.unlink(missing_ok=True)
    return resolved_dest


class DownloadWorker:
    """Manages queued download tasks with bounded concurrency and SQLite persistence."""

    _promote_file_safely = staticmethod(_promote_file_safely)

    def __init__(
        self,
        settings: Settings,
        ytdlp_service: YtDlpService,
        media_service: MediaService,
        gallery_service: GalleryService,
        database: Optional[SQLiteDatabase] = None,
        storage_service: Optional[StorageService] = None,
    ) -> None:
        self.settings = settings
        self.ytdlp_service = ytdlp_service
        self.media_service = media_service
        self.gallery_service = gallery_service
        self.database = database
        self.storage_service = storage_service

        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._tasks: dict[str, DownloadTask] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._worker_tasks: list[asyncio.Task[None]] = []
        self._cleanup_task: Optional[asyncio.Task[None]] = None
        self._active_task_ids: set[str] = set()
        self._active_count = 0
        self._running = False

        self._state_lock = threading.Lock()
        self._subscribers_lock = threading.Lock()
        self._subscribers: set[asyncio.Queue[Optional[dict[str, Any]]]] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._last_progress_broadcast: dict[str, float] = {}

    def _persist_task(self, task: DownloadTask) -> None:
        """Persist task state to SQLite when a database backend is wired."""
        if self.database is not None:
            self.database.upsert_task(task)

    def _hydrate_from_database(self) -> None:
        """Reconcile interrupted jobs and hydrate recent history from SQLite."""
        if self.database is None:
            return
        self.database.initialize()
        reconciled = self.database.reconcile_interrupted_tasks()
        if reconciled > 0:
            logger.info("Reconciled %d interrupted task(s) from previous run.", reconciled)

        recent_tasks, _ = self.database.list_tasks(
            limit=max(self.settings.sse_snapshot_limit, 100)
        )
        with self._state_lock:
            self._tasks = {task.id: task for task in recent_tasks}

    async def start(self) -> None:
        """Start worker coroutines after hydrating SQLite and cleaning orphan temps."""
        if self._running:
            return
        self._loop = asyncio.get_running_loop()
        self.settings.ensure_storage_dirs()
        self._hydrate_from_database()
        self._cleanup_temporary_dir()
        self._running = True
        self._worker_tasks = [
            asyncio.create_task(self._worker_loop(idx), name=f"download-worker-{idx}")
            for idx in range(self.settings.max_concurrent_downloads)
        ]
        if (
            self.storage_service is not None
            and self.settings.temp_cleanup_interval_seconds > 0
        ):
            self._cleanup_task = asyncio.create_task(
                self._periodic_cleanup_loop(),
                name="storage-temp-cleanup",
            )

    async def stop(self) -> None:
        """Cancel active downloads, stop workers and cleanup loop, and notify SSE clients."""
        self._running = False
        with self._state_lock:
            cancel_events = list(self._cancel_events.values())
        for cancel_event in cancel_events:
            cancel_event.set()

        tasks_to_cancel: list[asyncio.Task[None]] = list(self._worker_tasks)
        if self._cleanup_task is not None:
            tasks_to_cancel.append(self._cleanup_task)

        for bg_task in tasks_to_cancel:
            bg_task.cancel()

        if tasks_to_cancel:
            await asyncio.gather(*tasks_to_cancel, return_exceptions=True)

        self._worker_tasks.clear()
        self._cleanup_task = None
        with self._state_lock:
            self._active_task_ids.clear()
            self._active_count = 0
            self._last_progress_broadcast.clear()

        await self._broadcast_shutdown_sentinel()

    async def _periodic_cleanup_loop(self) -> None:
        """Periodically sweep stale temporary artifacts without disturbing active tasks."""
        interval = float(self.settings.temp_cleanup_interval_seconds)
        while self._running and interval > 0:
            try:
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                break

            if not self._running or self.storage_service is None:
                break

            try:
                result = await asyncio.to_thread(
                    self.storage_service.cleanup_storage,
                    get_active_task_ids=self.get_active_task_ids,
                    clean_temporary=True,
                    clean_orphans=False,
                    prune_missing_records=False,
                    min_age_seconds=float(self.settings.temp_file_max_age_seconds),
                    is_startup_cleanup=False,
                )
                if result["removed_temp_items"] > 0:
                    logger.info(
                        "Periodic temp cleanup removed %d item(s), freeing %d bytes.",
                        result["removed_temp_items"],
                        result["freed_bytes"],
                    )
            except Exception:
                logger.exception("Periodic temporary cleanup failed.")

    def _cleanup_temporary_dir(self) -> None:
        """Remove orphaned files and directories inside temporary_dir except .gitkeep."""
        if self.storage_service is not None:
            self.storage_service.cleanup_storage(
                active_task_ids=set(),
                clean_temporary=True,
                clean_orphans=False,
                prune_missing_records=False,
                min_age_seconds=0.0,
                is_startup_cleanup=True,
            )
            return

        temp_root = self.settings.temporary_dir
        if not temp_root.is_dir():
            return

        for entry in list(temp_root.iterdir()):
            if entry.name == ".gitkeep":
                continue
            try:
                if entry.is_symlink() or entry.is_file():
                    entry.unlink(missing_ok=True)
                elif entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Failed to remove orphaned temporary entry %s: %s", entry, exc)

    def get_active_task_ids(self) -> set[str]:
        """Return IDs of tasks currently active, queued, or cancelling."""
        with self._state_lock:
            non_terminal = {
                task.id
                for task in self._tasks.values()
                if task.status in ACTIVE_TASK_STATUSES
            }
            return set(self._active_task_ids) | non_terminal

    @asynccontextmanager
    async def subscribe(
        self,
    ) -> AsyncIterator[asyncio.Queue[Optional[dict[str, Any]]]]:
        """Subscribe to live task updates with a bounded non-blocking queue."""
        queue: asyncio.Queue[Optional[dict[str, Any]]] = asyncio.Queue(maxsize=100)
        with self._subscribers_lock:
            self._subscribers.add(queue)
        try:
            yield queue
        finally:
            with self._subscribers_lock:
                self._subscribers.discard(queue)

    def _dispatch_to_subscribers(self, payload: Optional[dict[str, Any]]) -> None:
        """Push an SSE payload or shutdown sentinel to all active subscriber queues."""
        with self._subscribers_lock:
            subscribers = list(self._subscribers)

        for queue in subscribers:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    def _publish_event(self, payload: Optional[dict[str, Any]]) -> None:
        """Schedule event dispatch safely on the worker's event loop."""
        loop = self._loop
        if loop is None:
            try:
                loop = asyncio.get_running_loop()
                self._loop = loop
            except RuntimeError:
                return
        if loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._dispatch_to_subscribers, payload)
        except RuntimeError:
            pass

    async def _broadcast_shutdown_sentinel(self) -> None:
        """Flush pending callbacks and deliver None sentinel to close SSE streams."""
        loop = self._loop
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        if loop is not None and not loop.is_closed() and loop is running_loop:
            done = loop.create_future()

            def _send_sentinel() -> None:
                try:
                    self._dispatch_to_subscribers(None)
                finally:
                    if not done.done():
                        done.set_result(None)

            loop.call_soon_threadsafe(_send_sentinel)
            await done
        else:
            self._dispatch_to_subscribers(None)

    def _get_queue_stats_locked(self) -> dict[str, int]:
        """Compute queue metrics while holding _state_lock."""
        queued_count = sum(
            1 for task in self._tasks.values() if task.status == TaskStatus.QUEUED
        )
        return {
            "max_concurrent_downloads": self.settings.max_concurrent_downloads,
            "active": len(self._active_task_ids),
            "queued": queued_count,
        }

    def _build_task_update_payload_locked(self, task: DownloadTask) -> dict[str, Any]:
        """Serialize a task_update event payload while holding _state_lock."""
        return {
            "event": "task_update",
            "task_id": task.id,
            "data": {
                "task": DownloadTaskResponse.from_model(task).model_dump(mode="json"),
                "queue": self._get_queue_stats_locked(),
            },
        }

    def _build_snapshot_data_locked(self) -> dict[str, Any]:
        """Serialize bounded snapshot payload (all active + recent terminal tasks)."""
        all_tasks = sorted(
            self._tasks.values(), key=lambda t: t.created_at, reverse=True
        )
        active_tasks = [t for t in all_tasks if t.status in ACTIVE_TASK_STATUSES]
        terminal_tasks = [
            t for t in all_tasks if t.status not in ACTIVE_TASK_STATUSES
        ][: self.settings.sse_snapshot_limit]
        combined = sorted(
            [*active_tasks, *terminal_tasks],
            key=lambda t: t.created_at,
            reverse=True,
        )
        return {
            "tasks": [
                DownloadTaskResponse.from_model(task).model_dump(mode="json")
                for task in combined
            ],
            "queue": self._get_queue_stats_locked(),
        }

    def get_snapshot_payload(self) -> dict[str, Any]:
        """Return serialized snapshot of active and recent tasks plus queue metrics."""
        with self._state_lock:
            return self._build_snapshot_data_locked()

    def get_task_update_payload(self, task_id: str) -> Optional[dict[str, Any]]:
        """Return serialized task_update data for a single task ID."""
        validate_entity_id(task_id)
        with self._state_lock:
            task = self._tasks.get(task_id)
            if task is None and self.database is not None:
                task = self.database.get_task(task_id)
            if task is None:
                return None
            return {
                "task": DownloadTaskResponse.from_model(task).model_dump(mode="json"),
                "queue": self._get_queue_stats_locked(),
            }

    async def enqueue(
        self, request: CreateDownloadRequest, validated_url: str
    ) -> DownloadTask:
        """Validate disk space and storage quota, persist, and enqueue a download task."""
        check_free_disk_space(
            self.settings.resolved_storage_dir, self.settings.min_free_disk_mb
        )
        if self.storage_service is not None:
            self.storage_service.check_storage_quota(include_temporary=True)

        now = _utc_now()
        task_id = generate_entity_id()
        initial_title = (
            request.title.strip() or None if request.title is not None else None
        )
        task = DownloadTask(
            id=task_id,
            url=validated_url,
            media_type=request.media_type,
            status=TaskStatus.QUEUED,
            title=initial_title,
            format_id=request.format_id,
            quality=request.quality,
            container=request.container,
            audio_bitrate=request.audio_bitrate,
            embed_metadata=request.embed_metadata,
            download_thumbnail=request.download_thumbnail,
            created_at=now,
            updated_at=now,
        )

        with self._state_lock:
            self._persist_task(task)
            self._tasks[task_id] = task
            self._cancel_events[task_id] = threading.Event()
            payload = self._build_task_update_payload_locked(task)

        self._publish_event(payload)
        await self._queue.put(task_id)
        return task

    def list_tasks(
        self,
        status: Optional[TaskStatus] = None,
        *,
        media_type: Optional[MediaType] = None,
        query: Optional[str] = None,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> list[DownloadTask]:
        """List download tasks sorted newest first with optional filters."""
        items, _ = self.list_tasks_with_total(
            status=status,
            media_type=media_type,
            query=query,
            limit=limit,
            offset=offset,
        )
        return items

    def list_tasks_with_total(
        self,
        *,
        status: Optional[TaskStatus] = None,
        media_type: Optional[MediaType] = None,
        query: Optional[str] = None,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> tuple[list[DownloadTask], int]:
        """Query persisted download tasks merged with live progress for active jobs."""
        if self.database is not None:
            tasks, total = self.database.list_tasks(
                status=status,
                media_type=media_type,
                query=query,
                limit=limit,
                offset=offset,
            )
            with self._state_lock:
                merged = [
                    self._tasks[t.id] if t.id in self._active_task_ids and t.id in self._tasks else t
                    for t in tasks
                ]
            return merged, total

        with self._state_lock:
            tasks = list(self._tasks.values())

        if status is not None:
            tasks = [t for t in tasks if t.status == status]
        if media_type is not None:
            tasks = [t for t in tasks if t.media_type == media_type]
        if query is not None and query.strip():
            needle = query.strip().lower()
            tasks = [
                t
                for t in tasks
                if needle in (t.title or "").lower() or needle in t.url.lower()
            ]

        tasks.sort(key=lambda t: t.created_at, reverse=True)
        total = len(tasks)
        start = max(0, offset)
        end = start + limit if limit is not None else None
        return tasks[start:end], total

    def get_task(self, task_id: str) -> Optional[DownloadTask]:
        """Look up a download task by validated ID."""
        validate_entity_id(task_id)
        with self._state_lock:
            task = self._tasks.get(task_id)
            if task is not None:
                return task
        if self.database is not None:
            return self.database.get_task(task_id)
        return None

    async def cancel(self, task_id: str) -> DownloadTask:
        """Request cancellation of a queued or active download task."""
        validate_entity_id(task_id)
        payload: Optional[dict[str, Any]] = None
        with self._state_lock:
            task = self._tasks.get(task_id)
            if task is None and self.database is not None:
                task = self.database.get_task(task_id)
            if task is None:
                raise KeyError(f"Download task '{task_id}' was not found.")

            if task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
                raise ValueError(
                    f"Cannot cancel task in terminal status '{task.status.value}'."
                )

            if task.status in (TaskStatus.CANCELLED, TaskStatus.CANCELLING):
                return task

            cancel_event = self._cancel_events.get(task_id)
            if cancel_event is not None:
                cancel_event.set()

            now = _utc_now()
            if task.status == TaskStatus.QUEUED:
                task.status = TaskStatus.CANCELLED
                task.speed_bytes_per_sec = None
                task.completed_at = now
            elif task.status in (TaskStatus.DOWNLOADING, TaskStatus.PROCESSING):
                task.status = TaskStatus.CANCELLING

            task.updated_at = now
            self._persist_task(task)
            payload = self._build_task_update_payload_locked(task)

        self._publish_event(payload)
        return task

    def delete_task(
        self, task_id: str, *, delete_file: bool = False
    ) -> tuple[bool, int]:
        """Delete a terminal download task from history (and optionally its media file)."""
        validate_entity_id(task_id)
        freed_bytes = 0
        file_id_to_delete: Optional[str] = None

        with self._state_lock:
            task = self._tasks.get(task_id)
            if task is None and self.database is not None:
                task = self.database.get_task(task_id)
            if task is None:
                raise KeyError(f"Download task '{task_id}' was not found.")

            if task.status not in TERMINAL_TASK_STATUSES:
                raise ValueError(
                    f"Cannot delete active task in status '{task.status.value}'. Cancel it first."
                )

            if delete_file and task.file_id:
                file_id_to_delete = task.file_id

            if self.database is not None:
                self.database.delete_task(task_id)
            self._tasks.pop(task_id, None)
            self._cancel_events.pop(task_id, None)
            self._last_progress_broadcast.pop(task_id, None)
            snapshot_payload = {
                "event": "snapshot",
                "task_id": None,
                "data": self._build_snapshot_data_locked(),
            }

        try:
            if file_id_to_delete is not None:
                try:
                    _, freed_bytes, _ = self.gallery_service.delete_file(file_id_to_delete)
                except FileNotFoundError:
                    pass
        finally:
            self._publish_event(snapshot_payload)
        return True, freed_bytes

    def clear_history(self, *, status: Optional[TaskStatus] = None) -> int:
        """Delete terminal download tasks from history and broadcast updated snapshot."""
        if status is not None and status not in TERMINAL_TASK_STATUSES:
            raise ValueError(
                f"Cannot clear non-terminal status '{status.value}'."
            )

        with self._state_lock:
            if self.database is not None:
                deleted_ids = self.database.clear_terminal_tasks(status=status)
            else:
                target_statuses = (
                    {status} if status is not None else set(TERMINAL_TASK_STATUSES)
                )
                deleted_ids = [
                    tid
                    for tid, task in self._tasks.items()
                    if task.status in target_statuses
                ]

            for tid in deleted_ids:
                self._tasks.pop(tid, None)
                self._cancel_events.pop(tid, None)
                self._last_progress_broadcast.pop(tid, None)

            snapshot_payload = {
                "event": "snapshot",
                "task_id": None,
                "data": self._build_snapshot_data_locked(),
            }

        if deleted_ids:
            self._publish_event(snapshot_payload)
        return len(deleted_ids)

    def clear_file_references(self, task_ids: list[str]) -> None:
        """Synchronize in-memory task cache and SSE clients after file deletion."""
        if not task_ids:
            return

        updated_any = False
        now = _utc_now()
        snapshot_payload: Optional[dict[str, Any]] = None
        with self._state_lock:
            for tid in task_ids:
                task = self._tasks.get(tid)
                if task is not None and task.file_id is not None:
                    task.file_id = None
                    task.updated_at = now
                    updated_any = True
            if updated_any:
                snapshot_payload = {
                    "event": "snapshot",
                    "task_id": None,
                    "data": self._build_snapshot_data_locked(),
                }

        if snapshot_payload is not None:
            self._publish_event(snapshot_payload)

    def get_queue_stats(self) -> dict[str, int]:
        """Return live concurrency and queue depth metrics."""
        with self._state_lock:
            return self._get_queue_stats_locked()

    async def _worker_loop(self, worker_index: int) -> None:
        """Continuously dequeue and process download tasks."""
        while self._running:
            try:
                task_id = await self._queue.get()
            except asyncio.CancelledError:
                break

            try:
                cancel_payload: Optional[dict[str, Any]] = None
                skip_task = False
                with self._state_lock:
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
                            task.speed_bytes_per_sec = None
                            task.updated_at = now
                            task.completed_at = now
                            self._persist_task(task)
                            cancel_payload = self._build_task_update_payload_locked(task)
                        skip_task = True
                    else:
                        self._active_task_ids.add(task.id)
                        self._active_count = len(self._active_task_ids)

                if skip_task:
                    if cancel_payload is not None:
                        self._publish_event(cancel_payload)
                    continue

                assert task is not None and cancel_event is not None
                try:
                    await self._process_task(task, cancel_event)
                finally:
                    with self._state_lock:
                        self._active_task_ids.discard(task.id)
                        self._active_count = len(self._active_task_ids)
                        self._last_progress_broadcast.pop(task.id, None)
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Unhandled error in download worker %s", worker_index)
            finally:
                self._queue.task_done()

    @staticmethod
    def _cleanup_task_artifacts(
        promoted_paths: list[Path],
        task_temp_dir: Path,
        *,
        registration_completed: bool,
    ) -> None:
        """Rollback un-registered destination files and delete the task temp directory."""
        if not registration_completed:
            for promoted in promoted_paths:
                try:
                    promoted.unlink(missing_ok=True)
                except OSError as cleanup_exc:
                    logger.warning(
                        "Failed to rollback promoted file %s: %s",
                        promoted,
                        cleanup_exc,
                    )
        shutil.rmtree(task_temp_dir, ignore_errors=True)

    def _finalize_aborted_task(
        self,
        task: DownloadTask,
        cancel_event: threading.Event,
        promoted_paths: list[Path],
        task_temp_dir: Path,
        *,
        registration_completed: bool,
        force_cancelled: bool,
        error_message: Optional[str] = None,
    ) -> None:
        """Clean up artifacts and transition task to CANCELLED or FAILED atomically."""
        self._cleanup_task_artifacts(
            promoted_paths, task_temp_dir, registration_completed=registration_completed
        )
        with self._state_lock:
            self._active_task_ids.discard(task.id)
            self._active_count = len(self._active_task_ids)
            self._last_progress_broadcast.pop(task.id, None)
            is_cancelled = (
                force_cancelled
                or cancel_event.is_set()
                or task.status in (TaskStatus.CANCELLING, TaskStatus.CANCELLED)
            )
            now = _utc_now()
            task.status = TaskStatus.CANCELLED if is_cancelled else TaskStatus.FAILED
            task.error_message = None if is_cancelled else error_message
            task.speed_bytes_per_sec = None
            task.eta_seconds = None
            task.updated_at = now
            task.completed_at = now
            self._persist_task(task)
            payload = self._build_task_update_payload_locked(task)
        self._publish_event(payload)

    async def _process_task(
        self, task: DownloadTask, cancel_event: threading.Event
    ) -> None:
        """Execute download, media probing, quota checks, and atomic storage promotion."""
        task_temp_dir = self.settings.temporary_dir / task.id
        promoted_paths: list[Path] = []
        registration_completed = False

        try:
            check_free_disk_space(
                self.settings.resolved_storage_dir, self.settings.min_free_disk_mb
            )
            if self.storage_service is not None:
                self.storage_service.check_storage_quota(include_temporary=True)

            with self._state_lock:
                if cancel_event.is_set() or task.status in (
                    TaskStatus.CANCELLING,
                    TaskStatus.CANCELLED,
                ):
                    raise DownloadCancelledError("Download cancelled before start.")
                task.status = TaskStatus.DOWNLOADING
                task.updated_at = _utc_now()
                self._last_progress_broadcast.pop(task.id, None)
                self._persist_task(task)
                downloading_payload = self._build_task_update_payload_locked(task)

            self._publish_event(downloading_payload)

            def _on_progress(progress: DownloadProgress) -> None:
                if not self._running:
                    return
                payload_to_send: Optional[dict[str, Any]] = None
                with self._state_lock:
                    if task.status in (
                        TaskStatus.CANCELLING,
                        TaskStatus.CANCELLED,
                        TaskStatus.COMPLETED,
                        TaskStatus.FAILED,
                    ):
                        return

                    prev_status = task.status
                    if progress.status == "processing":
                        new_status = TaskStatus.PROCESSING
                    elif prev_status == TaskStatus.PROCESSING:
                        new_status = TaskStatus.PROCESSING
                    else:
                        new_status = TaskStatus.DOWNLOADING

                    task.status = new_status
                    task.progress = progress.progress
                    if progress.downloaded_bytes is not None:
                        task.downloaded_bytes = progress.downloaded_bytes
                    if progress.total_bytes is not None:
                        task.total_bytes = progress.total_bytes
                    task.speed_bytes_per_sec = progress.speed_bytes_per_sec
                    task.eta_seconds = progress.eta_seconds
                    task.updated_at = _utc_now()

                    now_mono = time.monotonic()
                    last_broadcast = self._last_progress_broadcast.get(task.id)
                    status_changed = new_status != prev_status
                    if status_changed:
                        self._persist_task(task)

                    if new_status == TaskStatus.PROCESSING:
                        should_broadcast = status_changed
                    else:
                        should_broadcast = (
                            status_changed
                            or last_broadcast is None
                            or progress.progress >= 100.0
                            or (now_mono - last_broadcast)
                            >= self.settings.sse_progress_interval_seconds
                        )

                    if should_broadcast:
                        self._last_progress_broadcast[task.id] = now_mono
                        payload_to_send = self._build_task_update_payload_locked(task)

                if payload_to_send is not None:
                    self._publish_event(payload_to_send)

            artifact = await self.ytdlp_service.download(
                task,
                task_temp_dir,
                cancel_event=cancel_event,
                on_progress=_on_progress,
            )

            processing_payload: Optional[dict[str, Any]] = None
            with self._state_lock:
                if cancel_event.is_set() or task.status in (
                    TaskStatus.CANCELLING,
                    TaskStatus.CANCELLED,
                ):
                    raise DownloadCancelledError("Download cancelled by user.")

                prev_status = task.status
                prev_title = task.title
                task.status = TaskStatus.PROCESSING
                task.title = artifact.title
                task.speed_bytes_per_sec = None
                task.updated_at = _utc_now()
                if prev_status != TaskStatus.PROCESSING or prev_title != artifact.title:
                    self._persist_task(task)
                    processing_payload = self._build_task_update_payload_locked(task)

            if processing_payload is not None:
                self._publish_event(processing_payload)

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

            # Post-download size guard before acquiring promotion lock
            if self.settings.max_filesize_mb > 0:
                max_file_bytes = self.settings.max_filesize_mb * 1024 * 1024
                if size_bytes > max_file_bytes:
                    size_mb = round(size_bytes / (1024 * 1024), 1)
                    raise ValueError(
                        f"Downloaded file ({size_mb} MB) exceeds the {self.settings.max_filesize_mb} MB per-file limit."
                    )

            ext = artifact.media_path.suffix.lower()
            if not ext:
                ext = ".mp3" if task.media_type == MediaType.AUDIO else ".mp4"

            file_id = generate_entity_id()
            stored_filename = f"{file_id}{ext}"
            display_filename = f"{sanitize_filename(artifact.title)}{ext}"
            thumb_size = (
                artifact.thumbnail_path.stat().st_size
                if artifact.thumbnail_path is not None
                and artifact.thumbnail_path.is_file()
                else 0
            )

            # Hold StorageService.promotion_lock() across post-download quota check,
            # atomic file promotion, and SQLite registration so concurrent promotions
            # cannot bypass max_storage_mb and orphan cleanup cannot race promotion.
            promo_guard = (
                self.storage_service.promotion_lock()
                if self.storage_service is not None
                else nullcontext()
            )
            with promo_guard:
                if self.storage_service is not None:
                    self.storage_service.check_storage_quota(
                        additional_bytes=size_bytes + thumb_size,
                        include_temporary=False,
                    )

                with self._state_lock:
                    if cancel_event.is_set() or task.status in (
                        TaskStatus.CANCELLING,
                        TaskStatus.CANCELLED,
                    ):
                        raise DownloadCancelledError("Download cancelled by user.")

                dest_media_path = self._promote_file_safely(
                    artifact.media_path,
                    self.settings.downloads_dir / stored_filename,
                    self.settings.downloads_dir,
                )
                promoted_paths.append(dest_media_path)

                dest_thumb_path: Optional[Path] = None
                if artifact.thumbnail_path is not None and artifact.thumbnail_path.is_file():
                    thumb_ext = artifact.thumbnail_path.suffix.lower() or ".jpg"
                    dest_thumb_path = self._promote_file_safely(
                        artifact.thumbnail_path,
                        self.settings.thumbnails_dir / f"{file_id}{thumb_ext}",
                        self.settings.thumbnails_dir,
                    )
                    promoted_paths.append(dest_thumb_path)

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

                with self._state_lock:
                    if cancel_event.is_set() or task.status in (
                        TaskStatus.CANCELLING,
                        TaskStatus.CANCELLED,
                    ):
                        raise DownloadCancelledError("Download cancelled by user.")

                    self.gallery_service.register_file(media_file)
                    registration_completed = True

                    self._active_task_ids.discard(task.id)
                    self._active_count = len(self._active_task_ids)
                    self._last_progress_broadcast.pop(task.id, None)

                    task.status = TaskStatus.COMPLETED
                    task.progress = 100.0
                    if task.downloaded_bytes is None:
                        task.downloaded_bytes = size_bytes
                    if task.total_bytes is None:
                        task.total_bytes = size_bytes
                    task.speed_bytes_per_sec = None
                    task.eta_seconds = 0
                    task.file_id = file_id
                    task.updated_at = now
                    task.completed_at = now
                    self._persist_task(task)
                    completed_payload = self._build_task_update_payload_locked(task)

            shutil.rmtree(task_temp_dir, ignore_errors=True)
            self._publish_event(completed_payload)

        except DownloadCancelledError:
            self._finalize_aborted_task(
                task,
                cancel_event,
                promoted_paths,
                task_temp_dir,
                registration_completed=registration_completed,
                force_cancelled=True,
            )
        except Exception as exc:
            self._finalize_aborted_task(
                task,
                cancel_event,
                promoted_paths,
                task_temp_dir,
                registration_completed=registration_completed,
                force_cancelled=False,
                error_message=str(exc),
            )
        finally:
            self._cleanup_task_artifacts(
                promoted_paths, task_temp_dir, registration_completed=registration_completed
            )
