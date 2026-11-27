"""Database model definitions skeleton.

SQLite persistence and schema migrations will be wired in subsequent phases.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


@dataclass
class DownloadTask:
    """Represents a queued, active, or completed media download job."""

    id: str
    url: str
    media_type: str
    status: str = "queued"
    title: Optional[str] = None
    format_id: Optional[str] = None
    progress: float = 0.0
    error_message: Optional[str] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class MediaFile:
    """Represents a finalized media file stored in the local library."""

    id: str
    task_id: str
    filename: str
    file_path: str
    media_type: str
    size_bytes: int = 0
    thumbnail_path: Optional[str] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
