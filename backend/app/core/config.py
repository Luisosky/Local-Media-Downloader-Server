"""Application runtime configuration using pydantic-settings."""

from pathlib import Path
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_storage_dir() -> Path:
    """Resolve the default storage directory across local and Docker layouts."""
    current = Path(__file__).resolve()
    candidates: list[Path] = []
    if len(current.parents) > 3:
        candidates.append(current.parents[3] / "storage")
    if len(current.parents) > 2:
        candidates.append(current.parents[2] / "storage")

    for candidate in candidates:
        if candidate.exists():
            return candidate

    return candidates[0] if candidates else Path("./storage")


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and optional .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Local Media Downloader Server"
    backend_host: str = "0.0.0.0"
    backend_port: int = Field(default=8000, ge=1, le=65535)
    cors_origins: str = "*"

    storage_dir: Path = Field(default_factory=_default_storage_dir)
    database_path: Optional[Path] = None

    max_concurrent_downloads: int = Field(default=2, ge=1, le=8)
    max_filesize_mb: int = Field(default=2048, ge=0)
    min_free_disk_mb: int = Field(default=1024, ge=0)
    max_storage_mb: int = Field(default=0, ge=0)
    temp_cleanup_interval_seconds: int = Field(default=900, ge=0, le=86400)
    temp_file_max_age_seconds: int = Field(default=3600, ge=0, le=604800)
    analyze_timeout_seconds: int = Field(default=30, ge=5, le=300)
    download_timeout_seconds: int = Field(default=3600, ge=30, le=86400)
    sse_heartbeat_seconds: float = Field(default=15.0, ge=0.1, le=300.0)
    sse_progress_interval_seconds: float = Field(default=0.2, ge=0.0, le=5.0)
    sse_snapshot_limit: int = Field(default=50, ge=1, le=500)

    ffmpeg_location: Optional[str] = None
    allow_private_urls: bool = False

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS origins into a normalized list."""
        raw = self.cors_origins.strip()
        if not raw or raw == "*":
            return ["*"]
        origins = [item.strip() for item in raw.split(",") if item.strip()]
        return origins or ["*"]

    @property
    def resolved_storage_dir(self) -> Path:
        """Return the absolute storage root path."""
        return self.storage_dir.resolve()

    @property
    def downloads_dir(self) -> Path:
        """Return the directory for completed downloads."""
        return self.resolved_storage_dir / "downloads"

    @property
    def thumbnails_dir(self) -> Path:
        """Return the directory for extracted thumbnails."""
        return self.resolved_storage_dir / "thumbnails"

    @property
    def temporary_dir(self) -> Path:
        """Return the directory for in-progress download artifacts."""
        return self.resolved_storage_dir / "temporary"

    @property
    def database_dir(self) -> Path:
        """Return the directory reserved for SQLite storage."""
        return self.resolved_storage_dir / "database"

    @property
    def resolved_database_path(self) -> Path:
        """Return the resolved SQLite database file path."""
        if self.database_path is not None:
            return self.database_path.resolve()
        return self.database_dir / "downloader.db"

    def ensure_storage_dirs(self) -> None:
        """Create required storage subdirectories if they do not exist."""
        for directory in (
            self.downloads_dir,
            self.thumbnails_dir,
            self.temporary_dir,
            self.database_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


settings = Settings()
