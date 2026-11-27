"""Application configuration skeleton."""

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    """Runtime settings loaded from environment variables."""

    storage_dir: Path = Path(os.getenv("STORAGE_DIR", "./storage"))
    downloads_dir: Path = Path(os.getenv("STORAGE_DIR", "./storage")) / "downloads"
    thumbnails_dir: Path = Path(os.getenv("STORAGE_DIR", "./storage")) / "thumbnails"
    temporary_dir: Path = Path(os.getenv("STORAGE_DIR", "./storage")) / "temporary"
    database_path: Path = Path(
        os.getenv("DATABASE_PATH", "./storage/database/downloader.db")
    )
    max_concurrent_downloads: int = int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "2"))


settings = Settings()
