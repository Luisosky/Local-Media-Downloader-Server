"""Downloaded media gallery service skeleton."""

from pathlib import Path
from typing import Any


class GalleryService:
    """Service for browsing and resolving completed files in local storage."""

    async def list_files(self) -> list[dict[str, Any]]:
        """List stored media files and their metadata."""
        raise NotImplementedError("GalleryService.list_files is not implemented yet.")

    async def get_file_path(self, file_id: str) -> Path:
        """Resolve the storage path for a downloaded file by ID."""
        raise NotImplementedError("GalleryService.get_file_path is not implemented yet.")
