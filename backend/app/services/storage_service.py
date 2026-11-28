"""Storage accounting, quota enforcement, temporary cleanup, and library pruning."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
import shutil
import threading
import time
from typing import Any, Callable, Iterator, Optional

from app.core.config import Settings
from app.core.security import (
    SecurityValidationError,
    StorageQuotaExceededError,
    ensure_path_within_directory,
)
from app.database.models import MediaType, TaskStatus
from app.database.sqlite import SQLiteDatabase
from app.services.gallery_service import GalleryService

logger = logging.getLogger(__name__)

_PRESERVED_NAMES = frozenset({".gitkeep"})
_DEFAULT_STAGING_GRACE_SECONDS = 60.0


def _is_staging_temp_file(path: Path) -> bool:
    """Return True if path matches the atomic EXDEV staging pattern (.name.<hex>.tmp)."""
    return path.name.startswith(".") and path.name.endswith(".tmp")


def _entry_size_bytes(path: Path) -> int:
    """Compute disk usage in bytes for a file or directory tree without following symlinks."""
    try:
        if path.is_symlink():
            return 0
        if path.is_file():
            return path.stat().st_size
        if path.is_dir():
            total = 0
            for child in path.rglob("*"):
                try:
                    if not child.is_symlink() and child.is_file():
                        total += child.stat().st_size
                except OSError:
                    continue
            return total
    except OSError:
        return 0
    return 0


def _directory_metrics(directory: Path) -> dict[str, int]:
    """Return total byte size and non-.gitkeep file count inside a directory."""
    if not directory.is_dir():
        return {"bytes": 0, "file_count": 0}

    total_bytes = 0
    file_count = 0
    for child in directory.rglob("*"):
        if child.name in _PRESERVED_NAMES:
            continue
        try:
            if not child.is_symlink() and child.is_file():
                total_bytes += child.stat().st_size
                file_count += 1
        except OSError:
            continue

    return {"bytes": total_bytes, "file_count": file_count}


def _database_metrics(settings: Settings) -> dict[str, int]:
    """Measure SQLite database files whether in default database_dir or a custom path."""
    db_path = settings.resolved_database_path
    if db_path.parent == settings.database_dir:
        return _directory_metrics(settings.database_dir)

    total_bytes = 0
    file_count = 0
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(f"{db_path}{suffix}")
        try:
            if not candidate.is_symlink() and candidate.is_file():
                total_bytes += candidate.stat().st_size
                file_count += 1
        except OSError:
            continue
    return {"bytes": total_bytes, "file_count": file_count}


class StorageService:
    """Manages disk usage reporting, quota enforcement, cleanup, and pruning."""

    def __init__(
        self,
        settings: Settings,
        database: SQLiteDatabase,
        gallery_service: GalleryService,
    ) -> None:
        self.settings = settings
        self.database = database
        self.gallery_service = gallery_service
        # Lock order invariant: _cleanup_lock -> worker._state_lock -> gallery._lock -> database._lock
        self._cleanup_lock = threading.Lock()

    @contextmanager
    def promotion_lock(self) -> Iterator[None]:
        """Serialize post-download quota checks, file promotion, and DB registration
        against concurrent promotions, orphan sweeps, and library pruning."""
        with self._cleanup_lock:
            yield

    def get_quota_used_bytes(self, *, include_temporary: bool = True) -> int:
        """Compute total managed media storage bytes subject to max_storage_mb."""
        total = _directory_metrics(self.settings.downloads_dir)["bytes"]
        total += _directory_metrics(self.settings.thumbnails_dir)["bytes"]
        if include_temporary:
            total += _directory_metrics(self.settings.temporary_dir)["bytes"]
        return total

    def check_storage_quota(
        self,
        *,
        additional_bytes: int = 0,
        include_temporary: bool = True,
    ) -> None:
        """Raise StorageQuotaExceededError if managed storage exceeds max_storage_mb."""
        max_storage_mb = self.settings.max_storage_mb
        if max_storage_mb <= 0:
            return

        quota_bytes = max_storage_mb * 1024 * 1024
        used_bytes = self.get_quota_used_bytes(include_temporary=include_temporary)
        projected = used_bytes + max(0, additional_bytes)

        exceeded = (
            projected > quota_bytes if additional_bytes > 0 else used_bytes >= quota_bytes
        )
        if exceeded:
            used_mb = round(projected / (1024 * 1024), 1)
            raise StorageQuotaExceededError(
                f"Storage quota exceeded: {used_mb} MB used/projected of {max_storage_mb} MB limit. "
                "Delete files or run storage cleanup to free space."
            )

    def get_storage_stats(
        self,
        *,
        active_task_ids: Optional[set[str]] = None,
        queue_stats: Optional[dict[str, int]] = None,
    ) -> dict[str, Any]:
        """Return comprehensive disk, directory, quota, and library statistics."""
        probe_dir = self.settings.resolved_storage_dir
        while not probe_dir.exists() and probe_dir.parent != probe_dir:
            probe_dir = probe_dir.parent

        usage = shutil.disk_usage(probe_dir)
        used_percent = (
            round((usage.used / usage.total) * 100.0, 2) if usage.total > 0 else 0.0
        )

        downloads_metrics = _directory_metrics(self.settings.downloads_dir)
        temporary_metrics = _directory_metrics(self.settings.temporary_dir)
        thumbnails_metrics = _directory_metrics(self.settings.thumbnails_dir)
        database_metrics = _database_metrics(self.settings)

        quota_used_bytes = (
            downloads_metrics["bytes"]
            + temporary_metrics["bytes"]
            + thumbnails_metrics["bytes"]
        )
        managed_total_bytes = quota_used_bytes + database_metrics["bytes"]

        media_counts = self.database.get_media_type_counts()
        task_counts = self.database.get_task_status_counts()
        active_ids = active_task_ids or set()

        active_tasks_count = (
            task_counts.get(TaskStatus.QUEUED.value, 0)
            + task_counts.get(TaskStatus.DOWNLOADING.value, 0)
            + task_counts.get(TaskStatus.PROCESSING.value, 0)
            + task_counts.get(TaskStatus.CANCELLING.value, 0)
        )
        if queue_stats is not None:
            active_tasks_count = max(
                active_tasks_count,
                queue_stats.get("active", 0) + queue_stats.get("queued", 0),
            )

        warnings: list[str] = []
        status = "ok"

        min_free_bytes = self.settings.min_free_disk_mb * 1024 * 1024
        if min_free_bytes > 0:
            if usage.free < min_free_bytes:
                status = "critical"
                free_mb = usage.free // (1024 * 1024)
                warnings.append(
                    f"Free disk space ({free_mb} MB) is below the required minimum ({self.settings.min_free_disk_mb} MB)."
                )
            elif usage.free < min_free_bytes * 2:
                status = "warning"
                free_mb = usage.free // (1024 * 1024)
                warnings.append(
                    f"Free disk space ({free_mb} MB) is approaching the minimum threshold ({self.settings.min_free_disk_mb} MB)."
                )

        max_storage_bytes = self.settings.max_storage_mb * 1024 * 1024
        quota_used_percent: Optional[float] = None
        if max_storage_bytes > 0:
            quota_used_percent = round((quota_used_bytes / max_storage_bytes) * 100.0, 2)
            if quota_used_bytes >= max_storage_bytes:
                status = "critical"
                warnings.append(
                    f"Managed storage quota reached ({quota_used_percent:.0f}% of {self.settings.max_storage_mb} MB)."
                )
            elif quota_used_percent >= 85.0:
                if status != "critical":
                    status = "warning"
                warnings.append(
                    f"Managed storage usage is at {quota_used_percent:.0f}% of the {self.settings.max_storage_mb} MB quota."
                )

        if temporary_metrics["file_count"] > 0 and len(active_ids) == 0:
            if status == "ok":
                status = "warning"
            warnings.append(
                f"{temporary_metrics['file_count']} leftover temporary file(s) detected with no active downloads."
            )

        return {
            "status": status,
            "warnings": warnings,
            "disk": {
                "total_bytes": usage.total,
                "used_bytes": usage.used,
                "free_bytes": usage.free,
                "used_percent": used_percent,
            },
            "directories": {
                "downloads": downloads_metrics,
                "temporary": temporary_metrics,
                "thumbnails": thumbnails_metrics,
                "database": database_metrics,
            },
            "managed_total_bytes": managed_total_bytes,
            "quota_used_bytes": quota_used_bytes,
            "quota_used_percent": quota_used_percent,
            "limits": {
                "min_free_disk_mb": self.settings.min_free_disk_mb,
                "max_storage_mb": self.settings.max_storage_mb,
                "max_filesize_mb": self.settings.max_filesize_mb,
                "temp_cleanup_interval_seconds": self.settings.temp_cleanup_interval_seconds,
                "temp_file_max_age_seconds": self.settings.temp_file_max_age_seconds,
            },
            "counts": {
                "files_total": sum(media_counts.values()),
                "video_files": media_counts.get(MediaType.VIDEO.value, 0),
                "audio_files": media_counts.get(MediaType.AUDIO.value, 0),
                "tasks_total": sum(task_counts.values()),
                "tasks_active": active_tasks_count,
                "tasks_completed": task_counts.get(TaskStatus.COMPLETED.value, 0),
                "tasks_failed": task_counts.get(TaskStatus.FAILED.value, 0),
                "tasks_cancelled": task_counts.get(TaskStatus.CANCELLED.value, 0),
            },
        }

    def cleanup_storage(
        self,
        *,
        active_task_ids: Optional[set[str]] = None,
        get_active_task_ids: Optional[Callable[[], set[str]]] = None,
        clean_temporary: bool = True,
        clean_orphans: bool = False,
        prune_missing_records: bool = False,
        min_age_seconds: float = 0.0,
        is_startup_cleanup: bool = False,
        on_file_refs_cleared: Optional[Callable[[list[str]], None]] = None,
    ) -> dict[str, int]:
        """Safely clean temporary leftovers, orphaned files, and dangling DB rows."""
        base_protected = set(active_task_ids or set())

        def _current_protected_ids() -> set[str]:
            if get_active_task_ids is not None:
                return base_protected | get_active_task_ids()
            return base_protected

        now_ts = time.time()
        removed_temp_items = 0
        removed_orphan_files = 0
        pruned_missing_records = 0
        freed_bytes = 0
        cleared_task_ids: list[str] = []

        with self._cleanup_lock:
            if clean_temporary:
                temp_root = self.settings.temporary_dir
                if temp_root.is_dir():
                    for entry in list(temp_root.iterdir()):
                        if entry.name in _PRESERVED_NAMES:
                            continue
                        # Re-query live active task IDs right before deleting each entry
                        if entry.name in _current_protected_ids():
                            continue
                        if min_age_seconds > 0:
                            try:
                                if (now_ts - entry.lstat().st_mtime) < min_age_seconds:
                                    continue
                            except OSError:
                                pass

                        size = _entry_size_bytes(entry)
                        try:
                            if entry.is_symlink() or entry.is_file():
                                entry.unlink(missing_ok=True)
                            elif entry.is_dir():
                                shutil.rmtree(entry, ignore_errors=False)
                            else:
                                entry.unlink(missing_ok=True)
                            removed_temp_items += 1
                            freed_bytes += size
                        except OSError as exc:
                            logger.warning(
                                "Failed to remove temporary entry %s: %s", entry, exc
                            )

                # Sweep stale staging .tmp files in downloads/ and thumbnails/.
                # Keep a safety grace window during live operation so active EXDEV copies
                # are never disturbed; startup cleanup sweeps with 0 grace.
                staging_min_age = (
                    0.0
                    if is_startup_cleanup
                    else max(min_age_seconds, _DEFAULT_STAGING_GRACE_SECONDS)
                )
                for target_dir in (
                    self.settings.downloads_dir,
                    self.settings.thumbnails_dir,
                ):
                    if not target_dir.is_dir():
                        continue
                    for entry in list(target_dir.iterdir()):
                        if not _is_staging_temp_file(entry):
                            continue
                        is_link = entry.is_symlink()
                        if not is_link and not entry.is_file():
                            continue
                        if staging_min_age > 0:
                            try:
                                if (now_ts - entry.lstat().st_mtime) < staging_min_age:
                                    continue
                            except OSError:
                                pass
                        size = _entry_size_bytes(entry)
                        try:
                            entry.unlink(missing_ok=True)
                            removed_temp_items += 1
                            freed_bytes += size
                        except OSError as exc:
                            logger.warning(
                                "Failed to remove staging file %s: %s", entry, exc
                            )

            if clean_orphans:
                # Safe under _cleanup_lock because worker holds promotion_lock() across
                # promotion + SQLite registration.
                referenced_stored, referenced_thumbs = (
                    self.database.get_referenced_filenames()
                )
                for target_dir, referenced in (
                    (self.settings.downloads_dir, referenced_stored),
                    (self.settings.thumbnails_dir, referenced_thumbs),
                ):
                    if not target_dir.is_dir():
                        continue
                    for entry in list(target_dir.iterdir()):
                        if (
                            entry.name in _PRESERVED_NAMES
                            or entry.name in referenced
                            or _is_staging_temp_file(entry)
                        ):
                            continue
                        size = _entry_size_bytes(entry)
                        try:
                            if entry.is_symlink() or entry.is_file():
                                entry.unlink(missing_ok=True)
                            elif entry.is_dir():
                                shutil.rmtree(entry, ignore_errors=False)
                            else:
                                entry.unlink(missing_ok=True)
                            removed_orphan_files += 1
                            freed_bytes += size
                        except OSError as exc:
                            logger.warning(
                                "Failed to remove orphan entry %s: %s", entry, exc
                            )

            if prune_missing_records:
                all_files, _ = self.database.list_media_files(sort="oldest")
                for media_file in all_files:
                    if self.gallery_service.file_exists_on_disk(media_file):
                        continue
                    if media_file.thumbnail_path is not None:
                        try:
                            resolved_thumb = ensure_path_within_directory(
                                media_file.thumbnail_path, self.settings.thumbnails_dir
                            )
                            if not resolved_thumb.is_symlink() and resolved_thumb.is_file():
                                freed_bytes += _entry_size_bytes(resolved_thumb)
                                resolved_thumb.unlink(missing_ok=True)
                        except (SecurityValidationError, OSError):
                            pass

                    if self.database.delete_media_file(media_file.id):
                        pruned_missing_records += 1
                        cleared_task_ids.extend(
                            self.database.clear_file_reference(media_file.id)
                        )

        if cleared_task_ids and on_file_refs_cleared is not None:
            on_file_refs_cleared(cleared_task_ids)

        return {
            "removed_temp_items": removed_temp_items,
            "removed_orphan_files": removed_orphan_files,
            "pruned_missing_records": pruned_missing_records,
            "freed_bytes": freed_bytes,
        }

    def prune_library(
        self,
        *,
        older_than_days: Optional[int] = None,
        keep_latest: Optional[int] = None,
        target_free_mb: Optional[int] = None,
        on_file_refs_cleared: Optional[Callable[[list[str]], None]] = None,
    ) -> dict[str, int]:
        """Delete oldest library files according to retention or space-reclaim criteria."""
        if older_than_days is None and keep_latest is None and target_free_mb is None:
            raise ValueError(
                "Specify at least one pruning criterion: older_than_days, keep_latest, or target_free_mb."
            )

        deleted_files = 0
        freed_bytes = 0
        cleared_task_ids: list[str] = []

        with self._cleanup_lock:
            files_oldest_first, _ = self.database.list_media_files(sort="oldest")
            total_files = len(files_oldest_first)
            cutoff = (
                datetime.now(timezone.utc) - timedelta(days=older_than_days)
                if older_than_days is not None
                else None
            )
            target_bytes = (
                target_free_mb * 1024 * 1024 if target_free_mb is not None else None
            )

            delete_candidates: list[str] = []
            for idx, media_file in enumerate(files_oldest_first):
                remaining_after = total_files - idx
                should_delete = False
                if cutoff is not None and media_file.created_at < cutoff:
                    should_delete = True
                if keep_latest is not None and remaining_after > keep_latest:
                    should_delete = True
                if should_delete:
                    delete_candidates.append(media_file.id)

            candidate_set = set(delete_candidates)
            for file_id in delete_candidates:
                try:
                    _, file_freed, affected = self.gallery_service.delete_file(file_id)
                    deleted_files += 1
                    freed_bytes += file_freed
                    cleared_task_ids.extend(affected)
                except FileNotFoundError:
                    continue

            if target_bytes is not None and freed_bytes < target_bytes:
                for media_file in files_oldest_first:
                    if media_file.id in candidate_set:
                        continue
                    if freed_bytes >= target_bytes:
                        break
                    try:
                        _, file_freed, affected = self.gallery_service.delete_file(
                            media_file.id
                        )
                        deleted_files += 1
                        freed_bytes += file_freed
                        cleared_task_ids.extend(affected)
                    except FileNotFoundError:
                        continue

        if cleared_task_ids and on_file_refs_cleared is not None:
            on_file_refs_cleared(cleared_task_ids)

        return {
            "deleted_files": deleted_files,
            "freed_bytes": freed_bytes,
        }
