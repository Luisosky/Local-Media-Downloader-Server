"""FFmpeg/FFprobe media processing service skeleton."""

from pathlib import Path
from typing import Any


class MediaService:
    """Service for probing and post-processing media files using FFmpeg/FFprobe."""

    async def probe_file(self, file_path: Path) -> dict[str, Any]:
        """Inspect media stream metadata via FFprobe."""
        raise NotImplementedError("MediaService.probe_file is not implemented yet.")

    async def process_media(
        self, input_path: Path, output_path: Path, options: dict[str, Any]
    ) -> Path:
        """Transcode or remux media via FFmpeg into the destination path."""
        raise NotImplementedError("MediaService.process_media is not implemented yet.")
