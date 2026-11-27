"""yt-dlp integration service skeleton."""

from pathlib import Path
from typing import Any


class YtDlpService:
    """Wrapper service for metadata extraction and media downloads via yt-dlp."""

    async def analyze_url(self, url: str) -> dict[str, Any]:
        """Extract metadata and available formats for the given URL."""
        raise NotImplementedError("YtDlpService.analyze_url is not implemented yet.")

    async def download(self, url: str, options: dict[str, Any], output_dir: Path) -> Path:
        """Download media from the given URL into the temporary output directory."""
        raise NotImplementedError("YtDlpService.download is not implemented yet.")
