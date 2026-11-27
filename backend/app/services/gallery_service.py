"""Downloaded media gallery registry and safe file resolution service."""

from pathlib import Path
import threading
from typing import Optional

from app.core.config import Settings
from app.core.security import ensure_path_within_directory, validate_entity_id
from app.database.models import MediaFile


class GalleryService:
    """In-memory media library registry for Phase 1."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._files: dict[str, MediaFile] = {}
        self._lock = threading.Lock()

    def register_file(self, media_file: MediaFile) -> MediaFile:
        """Register a completed media file in the library."""
        with self._lock:
            self._files[media_file.id] = media_file
        return media_file

    def list_files(self) -> list[MediaFile]:
        """Return all registered media files sorted newest first."""
        with self._lock:
            items = list(self._files.values())
        items.sort(key=lambda item: item.created_at, reverse=True)
        return items

    def get_file(self, file_id: str) -> Optional[MediaFile]:
        """Look up a registered media file by validated ID."""
        validate_entity_id(file_id)
        with self._lock:
            return self._files.get(file_id)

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
