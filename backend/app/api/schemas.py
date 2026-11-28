"""Pydantic request and response schemas for the HTTP API."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.security import (
    validate_container_for_media_type,
    validate_format_id,
)
from app.database.models import DownloadTask, MediaFile, MediaType, TaskStatus


class AnalyzeRequest(BaseModel):
    """Payload to inspect metadata and formats for a media URL."""

    url: str = Field(..., min_length=1)


class FormatOption(BaseModel):
    """Normalized media format option returned by URL analysis."""

    format_id: str
    ext: Optional[str] = None
    resolution: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None
    vcodec: Optional[str] = None
    acodec: Optional[str] = None
    abr: Optional[float] = None
    tbr: Optional[float] = None
    filesize: Optional[int] = None
    filesize_approx: Optional[int] = None
    has_video: bool = False
    has_audio: bool = False
    format_note: Optional[str] = None


class AnalyzeResponse(BaseModel):
    """Metadata and available formats extracted for a media URL."""

    url: str
    webpage_url: Optional[str] = None
    extractor: Optional[str] = None
    id: Optional[str] = None
    title: str
    uploader: Optional[str] = None
    duration_seconds: Optional[float] = None
    thumbnail: Optional[str] = None
    is_live: bool = False
    formats: list[FormatOption] = Field(default_factory=list)


class CreateDownloadRequest(BaseModel):
    """Payload to enqueue a validated download task."""

    url: str = Field(..., min_length=1)
    title: Optional[str] = Field(default=None, max_length=300)
    media_type: MediaType = MediaType.VIDEO
    format_id: Optional[str] = None
    quality: Literal[
        "best", "2160p", "1440p", "1080p", "720p", "480p", "360p", "audio_best"
    ] = "best"
    container: Optional[
        Literal["mp4", "mkv", "webm", "mp3", "m4a", "opus", "flac", "wav"]
    ] = None
    audio_bitrate: Literal["128", "192", "256", "320"] = "192"
    embed_metadata: bool = True
    download_thumbnail: bool = True

    @field_validator("format_id")
    @classmethod
    def _check_format_id(cls, value: Optional[str]) -> Optional[str]:
        return validate_format_id(value)

    @model_validator(mode="after")
    def _check_container_matches_media_type(self) -> "CreateDownloadRequest":
        validate_container_for_media_type(self.media_type.value, self.container)
        return self


class DownloadTaskResponse(BaseModel):
    """Serialized view of a download task."""

    id: str
    url: str
    media_type: MediaType
    status: TaskStatus
    title: Optional[str] = None
    format_id: Optional[str] = None
    quality: str
    container: Optional[str] = None
    audio_bitrate: str
    embed_metadata: bool
    download_thumbnail: bool
    progress: float
    downloaded_bytes: Optional[int] = None
    total_bytes: Optional[int] = None
    speed_bytes_per_sec: Optional[float] = None
    eta_seconds: Optional[int] = None
    file_id: Optional[str] = None
    error_message: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime] = None

    @classmethod
    def from_model(cls, task: DownloadTask) -> "DownloadTaskResponse":
        """Build response schema from a domain DownloadTask."""
        return cls(
            id=task.id,
            url=task.url,
            media_type=task.media_type,
            status=task.status,
            title=task.title,
            format_id=task.format_id,
            quality=task.quality,
            container=task.container,
            audio_bitrate=task.audio_bitrate,
            embed_metadata=task.embed_metadata,
            download_thumbnail=task.download_thumbnail,
            progress=task.progress,
            downloaded_bytes=task.downloaded_bytes,
            total_bytes=task.total_bytes,
            speed_bytes_per_sec=task.speed_bytes_per_sec,
            eta_seconds=task.eta_seconds,
            file_id=task.file_id,
            error_message=task.error_message,
            created_at=task.created_at,
            updated_at=task.updated_at,
            completed_at=task.completed_at,
        )


class MediaFileResponse(BaseModel):
    """Public metadata for a completed media file in the library."""

    id: str
    task_id: str
    title: str
    filename: str
    media_type: MediaType
    extension: str
    size_bytes: int
    duration_seconds: Optional[float] = None
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    has_thumbnail: bool
    download_url: str
    created_at: datetime

    @classmethod
    def from_model(cls, media_file: MediaFile) -> "MediaFileResponse":
        """Build public response schema without exposing raw server paths."""
        return cls(
            id=media_file.id,
            task_id=media_file.task_id,
            title=media_file.title,
            filename=media_file.filename,
            media_type=media_file.media_type,
            extension=media_file.extension,
            size_bytes=media_file.size_bytes,
            duration_seconds=media_file.duration_seconds,
            video_codec=media_file.video_codec,
            audio_codec=media_file.audio_codec,
            width=media_file.width,
            height=media_file.height,
            has_thumbnail=media_file.thumbnail_path is not None
            and media_file.thumbnail_path.is_file(),
            download_url=f"/api/files/{media_file.id}/download",
            created_at=media_file.created_at,
        )


class HealthResponse(BaseModel):
    """Service health, media tool availability, and queue summary."""

    status: str
    app: str
    capabilities: dict[str, bool]
    queue: dict[str, int]
