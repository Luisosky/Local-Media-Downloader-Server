"""In-memory domain models for Phase 1.

SQLite persistence and schema migrations will be wired in Phase 4.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Optional


def _utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class TaskStatus(str, Enum):
    """Lifecycle states for a download task."""

    QUEUED = "queued"
    DOWNLOADING = "downloading"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"


class MediaType(str, Enum):
    """Supported download output categories."""

    VIDEO = "video"
    AUDIO = "audio"


@dataclass
class DownloadTask:
    """Represents a queued, active, or completed media download job."""

    id: str
    url: str
    media_type: MediaType
    status: TaskStatus = TaskStatus.QUEUED
    title: Optional[str] = None
    format_id: Optional[str] = None
    quality: str = "best"
    container: Optional[str] = None
    audio_bitrate: str = "192"
    embed_metadata: bool = True
    download_thumbnail: bool = True
    progress: float = 0.0
    downloaded_bytes: Optional[int] = None
    total_bytes: Optional[int] = None
    speed_bytes_per_sec: Optional[float] = None
    eta_seconds: Optional[int] = None
    file_id: Optional[str] = None
    error_message: Optional[str] = None
    created_at: datetime = field(default_factory=_utc_now)
    updated_at: datetime = field(default_factory=_utc_now)
    completed_at: Optional[datetime] = None


@dataclass
class MediaFile:
    """Represents a finalized media file stored in the local library."""

    id: str
    task_id: str
    title: str
    filename: str
    stored_filename: str
    file_path: Path
    media_type: MediaType
    extension: str
    size_bytes: int = 0
    duration_seconds: Optional[float] = None
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    thumbnail_path: Optional[Path] = None
    created_at: datetime = field(default_factory=_utc_now)
