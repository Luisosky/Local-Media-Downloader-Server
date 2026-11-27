"""FFmpeg and FFprobe media inspection and processing service."""

import asyncio
from dataclasses import dataclass
import json
from pathlib import Path
import shutil
from typing import Optional

from app.core.security import (
    ALLOWED_AUDIO_BITRATES,
    SecurityValidationError,
    validate_container_for_media_type,
)


class MediaProcessingError(RuntimeError):
    """Raised when FFmpeg or FFprobe execution fails."""


@dataclass(frozen=True)
class MediaMetadata:
    """Extracted stream and container metadata for a media file."""

    duration_seconds: Optional[float] = None
    size_bytes: int = 0
    format_name: Optional[str] = None
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    bitrate: Optional[int] = None


_AUDIO_CODEC_MAP: dict[str, tuple[str, bool]] = {
    "mp3": ("libmp3lame", True),
    "m4a": ("aac", True),
    "opus": ("libopus", True),
    "flac": ("flac", False),
    "wav": ("pcm_s16le", False),
}


def _resolve_binary(name: str, ffmpeg_location: Optional[str]) -> Optional[str]:
    """Locate ffmpeg or ffprobe from explicit ffmpeg_location or system PATH."""
    if ffmpeg_location:
        loc_path = Path(ffmpeg_location)
        search_dirs: list[Path] = []
        if loc_path.is_dir():
            search_dirs.append(loc_path)
        elif loc_path.is_file():
            if loc_path.stem.lower() == name.lower():
                return str(loc_path)
            search_dirs.append(loc_path.parent)

        for directory in search_dirs:
            for candidate_name in (f"{name}.exe", name):
                candidate = directory / candidate_name
                if candidate.is_file():
                    return str(candidate)

    return shutil.which(name)


def _safe_float(value: object) -> Optional[float]:
    """Convert numeric string/value to float when valid."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_int(value: object) -> Optional[int]:
    """Convert numeric string/value to int when valid."""
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class MediaService:
    """Service for probing and post-processing media files via FFmpeg/FFprobe."""

    def __init__(self, ffmpeg_location: Optional[str] = None) -> None:
        self.ffmpeg_location = ffmpeg_location
        self.ffmpeg_bin = _resolve_binary("ffmpeg", ffmpeg_location)
        self.ffprobe_bin = _resolve_binary("ffprobe", ffmpeg_location)

    def check_availability(self) -> dict[str, bool]:
        """Return availability status of FFmpeg and FFprobe binaries."""
        return {
            "ffmpeg": self.ffmpeg_bin is not None,
            "ffprobe": self.ffprobe_bin is not None,
        }

    async def probe_file(
        self, file_path: Path, timeout_seconds: float = 30.0
    ) -> MediaMetadata:
        """Inspect media container and stream metadata using FFprobe."""
        if not self.ffprobe_bin:
            raise MediaProcessingError("ffprobe binary is not available.")
        if not file_path.is_file():
            raise MediaProcessingError(f"Media file does not exist: {file_path}")

        cmd = [
            self.ffprobe_bin,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(file_path),
        ]

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                process.communicate(), timeout=timeout_seconds
            )
        except asyncio.TimeoutError as exc:
            process.kill()
            await process.wait()
            raise MediaProcessingError("ffprobe timed out.") from exc

        if process.returncode != 0:
            err_text = stderr_bytes.decode("utf-8", errors="replace").strip()
            raise MediaProcessingError(
                f"ffprobe failed with exit code {process.returncode}: {err_text}"
            )

        try:
            payload = json.loads(stdout_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MediaProcessingError("ffprobe returned invalid JSON output.") from exc

        fmt = payload.get("format") or {}
        streams = payload.get("streams") or []

        video_stream = next(
            (s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"),
            None,
        )
        audio_stream = next(
            (s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"),
            None,
        )

        size_bytes = _safe_int(fmt.get("size"))
        if size_bytes is None:
            size_bytes = file_path.stat().st_size

        return MediaMetadata(
            duration_seconds=_safe_float(fmt.get("duration")),
            size_bytes=size_bytes,
            format_name=fmt.get("format_name"),
            video_codec=video_stream.get("codec_name") if video_stream else None,
            audio_codec=audio_stream.get("codec_name") if audio_stream else None,
            width=_safe_int(video_stream.get("width")) if video_stream else None,
            height=_safe_int(video_stream.get("height")) if video_stream else None,
            bitrate=_safe_int(fmt.get("bit_rate")),
        )

    async def process_media(
        self,
        input_path: Path,
        output_path: Path,
        *,
        media_type: str,
        target_container: str,
        audio_bitrate: str = "192",
        timeout_seconds: float = 600.0,
    ) -> Path:
        """Convert or remux a media file using allowlisted FFmpeg arguments."""
        if not self.ffmpeg_bin:
            raise MediaProcessingError("ffmpeg binary is not available.")
        if not input_path.is_file():
            raise MediaProcessingError(f"Input file does not exist: {input_path}")

        normalized_container = validate_container_for_media_type(
            media_type, target_container
        )
        if normalized_container is None:
            raise SecurityValidationError("Target container must be specified.")
        if audio_bitrate not in ALLOWED_AUDIO_BITRATES:
            raise SecurityValidationError(
                f"Audio bitrate '{audio_bitrate}' is not allowed."
            )

        output_path.parent.mkdir(parents=True, exist_ok=True)

        cmd: list[str] = [self.ffmpeg_bin, "-y", "-i", str(input_path)]
        if media_type == "audio":
            codec, is_lossy = _AUDIO_CODEC_MAP[normalized_container]
            cmd.extend(["-vn", "-c:a", codec])
            if is_lossy:
                cmd.extend(["-b:a", f"{audio_bitrate}k"])
        elif media_type == "video":
            cmd.extend(["-c", "copy"])
            if normalized_container == "mp4":
                cmd.extend(["-movflags", "+faststart"])
        else:
            raise SecurityValidationError(f"Unsupported media type '{media_type}'.")

        cmd.append(str(output_path))

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr_bytes = await asyncio.wait_for(
                process.communicate(), timeout=timeout_seconds
            )
        except asyncio.TimeoutError as exc:
            process.kill()
            await process.wait()
            raise MediaProcessingError("ffmpeg processing timed out.") from exc

        if process.returncode != 0 or not output_path.is_file():
            err_text = stderr_bytes.decode("utf-8", errors="replace").strip()
            raise MediaProcessingError(
                f"ffmpeg failed with exit code {process.returncode}: {err_text}"
            )

        return output_path
