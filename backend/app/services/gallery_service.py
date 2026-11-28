"""Downloaded media gallery registry and safe file resolution service."""

from pathlib import Path
import threading
from typing import Optional

from app.core.config import Settings
from app.core.security import (
    SecurityValidationError,
    ensure_path_within_directory,
    validate_entity_id,
)
from app.database.models import MediaFile, MediaType
from app.database.sqlite import SQLiteDatabase


class GalleryService:
    """SQLite-backed media library registry with strict path confinement."""

    def __init__(
        self,
        settings: Settings,
        database: Optional[SQLiteDatabase] = None,
    ) -> None:
        self.settings = settings
        self.database = database
        self._files: dict[str, MediaFile] = {}
        self._lock = threading.RLock()

    def register_file(self, media_file: MediaFile) -> MediaFile:
        """Register a completed media file in SQLite (and memory fallback)."""
        with self._lock:
            if self.database is not None:
                self.database.upsert_media_file(media_file)
            else:
                self._files[media_file.id] = media_file
        return media_file

    def list_files(
        self,
        *,
        media_type: Optional[MediaType] = None,
        query: Optional[str] = None,
        sort: str = "newest",
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> list[MediaFile]:
        """Return registered media files matching optional filters."""
        items, _ = self.list_files_with_total(
            media_type=media_type,
            query=query,
            sort=sort,
            limit=limit,
            offset=offset,
        )
        return items

    def list_files_with_total(
        self,
        *,
        media_type: Optional[MediaType] = None,
        query: Optional[str] = None,
        sort: str = "newest",
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> tuple[list[MediaFile], int]:
        """Return filtered, sorted media files alongside total matching count."""
        with self._lock:
            if self.database is not None:
                return self.database.list_media_files(
                    media_type=media_type,
                    query=query,
                    sort=sort,
                    limit=limit,
                    offset=offset,
                )

            items = list(self._files.values())

        if media_type is not None:
            items = [item for item in items if item.media_type == media_type]
        if query is not None and query.strip():
            needle = query.strip().lower()
            items = [
                item
                for item in items
                if needle in item.title.lower() or needle in item.filename.lower()
            ]

        if sort == "oldest":
            items.sort(key=lambda item: item.created_at)
        elif sort == "largest":
            items.sort(key=lambda item: (item.size_bytes, item.created_at), reverse=True)
        elif sort == "smallest":
            items.sort(key=lambda item: (item.size_bytes, -item.created_at.timestamp()))
        elif sort == "title":
            items.sort(key=lambda item: (item.title.lower(), -item.created_at.timestamp()))
        else:
            items.sort(key=lambda item: item.created_at, reverse=True)

        total = len(items)
        start = max(0, offset)
        end = start + limit if limit is not None else None
        return items[start:end], total

    def get_file(self, file_id: str) -> Optional[MediaFile]:
        """Look up a registered media file by validated ID."""
        validate_entity_id(file_id)
        with self._lock:
            if self.database is not None:
                return self.database.get_media_file(file_id)
            return self._files.get(file_id)

    def file_exists_on_disk(self, media_file: MediaFile) -> bool:
        """Return True if the media file resolves inside downloads_dir and exists."""
        try:
            resolved = ensure_path_within_directory(
                media_file.file_path, self.settings.downloads_dir
            )
        except SecurityValidationError:
            return False
        return resolved.is_file()

    def thumbnail_exists_on_disk(self, media_file: MediaFile) -> bool:
        """Return True if the thumbnail resolves inside thumbnails_dir and exists."""
        if media_file.thumbnail_path is None:
            return False
        try:
            resolved = ensure_path_within_directory(
                media_file.thumbnail_path, self.settings.thumbnails_dir
            )
        except SecurityValidationError:
            return False
        return resolved.is_file()

    def get_file_path(self, file_id: str) -> tuple[MediaFile, Path]:
        """Resolve and confine the physical path of a registered media file."""
        media_file = self.get_file(file_id)
        if media_file is None:
            raise FileNotFoundError(f"Media file '{file_id}' was not found.")

        resolved = ensure_path_within_directory(
            media_file.file_path, self.settings.downloads_dir
        )
        if not resolved.is_file():
            raise FileNotFoundError(f"Media file '{file_id}' is missing on disk.")

        return media_file, resolved

    def get_thumbnail_path(self, file_id: str) -> tuple[MediaFile, Path]:
        """Resolve and confine the physical thumbnail path of a registered media file."""
        media_file = self.get_file(file_id)
        if media_file is None or media_file.thumbnail_path is None:
            raise FileNotFoundError(f"Thumbnail for '{file_id}' was not found.")

        resolved = ensure_path_within_directory(
            media_file.thumbnail_path, self.settings.thumbnails_dir
        )
        if not resolved.is_file():
            raise FileNotFoundError(f"Thumbnail for '{file_id}' is missing on disk.")

        return media_file, resolved

    def delete_file(self, file_id: str) -> tuple[MediaFile, int, list[str]]:
        """Delete a media file, its thumbnail, and its database record safely.

        Returns (media_file, freed_bytes, affected_task_ids).
        """
        validate_entity_id(file_id)
        with self._lock:
            media_file = self.get_file(file_id)
            if media_file is None:
                raise FileNotFoundError(f"Media file '{file_id}' was not found.")

            freed_bytes = 0
            resolved_media = ensure_path_within_directory(
                media_file.file_path, self.settings.downloads_dir
            )
            if resolved_media.is_file():
                try:
                    freed_bytes += resolved_media.stat().st_size
                except OSError:
                    pass
                resolved_media.unlink(missing_ok=True)

            if media_file.thumbnail_path is not None:
                resolved_thumb = ensure_path_within_directory(
                    media_file.thumbnail_path, self.settings.thumbnails_dir
                )
                if resolved_thumb.is_file():
                    try:
                        freed_bytes += resolved_thumb.stat().st_size
                    except OSError:
                        pass
                    resolved_thumb.unlink(missing_ok=True)

            affected_task_ids: list[str] = []
            if self.database is not None:
                self.database.delete_media_file(file_id)
                affected_task_ids = self.database.clear_file_reference(file_id)
            else:
                self._files.pop(file_id, None)

            return media_file, freed_bytes, affected_task_ids
