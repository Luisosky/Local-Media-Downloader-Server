"""yt-dlp integration service for URL analysis and media downloads."""

import asyncio
from dataclasses import dataclass
import importlib.util
from pathlib import Path
import shutil
import threading
from typing import Any, Callable, Optional

import yt_dlp
from yt_dlp.utils import DownloadError

from app.api.schemas import AnalyzeResponse, FormatOption
from app.core.config import Settings
from app.database.models import DownloadTask, MediaType


class YtDlpError(RuntimeError):
    """Raised when yt-dlp metadata extraction or download fails."""


class YtDlpTimeoutError(YtDlpError):
    """Raised when a yt-dlp operation exceeds its configured timeout."""


class DownloadCancelledError(YtDlpError):
    """Raised when an active download is cancelled."""


@dataclass(frozen=True)
class DownloadProgress:
    """Progress snapshot emitted from yt-dlp progress hooks."""

    progress: float
    speed_bytes_per_sec: Optional[float]
    eta_seconds: Optional[int]
    status: str
    downloaded_bytes: Optional[int] = None
    total_bytes: Optional[int] = None


@dataclass(frozen=True)
class DownloadedArtifact:
    """Resulting file paths and metadata produced by yt-dlp."""

    media_path: Path
    thumbnail_path: Optional[Path]
    title: str
    extractor: Optional[str]
    duration_seconds: Optional[float]


_THUMBNAIL_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
_TRANSIENT_SUFFIXES = frozenset({".part", ".ytdl", ".temp"})


def _has_stream(codec: Optional[str]) -> bool:
    """Return True if a yt-dlp codec field denotes an active stream."""
    return bool(codec and codec != "none")


def _normalize_format(fmt: dict[str, Any]) -> Optional[FormatOption]:
    """Normalize a raw yt-dlp format entry, filtering out storyboards."""
    ext = fmt.get("ext")
    vcodec = fmt.get("vcodec")
    acodec = fmt.get("acodec")
    has_video = _has_stream(vcodec)
    has_audio = _has_stream(acodec)

    if ext == "mhtml" or (not has_video and not has_audio):
        return None

    format_id = str(fmt.get("format_id") or "").strip()
    if not format_id:
        return None

    width = fmt.get("width")
    height = fmt.get("height")
    resolution = fmt.get("resolution")
    if not resolution and width and height:
        resolution = f"{width}x{height}"
    elif not resolution and has_audio and not has_video:
        resolution = "audio only"

    return FormatOption(
        format_id=format_id,
        ext=ext,
        resolution=resolution,
        width=int(width) if isinstance(width, (int, float)) else None,
        height=int(height) if isinstance(height, (int, float)) else None,
        fps=float(fmt["fps"]) if isinstance(fmt.get("fps"), (int, float)) else None,
        vcodec=vcodec if has_video else None,
        acodec=acodec if has_audio else None,
        abr=float(fmt["abr"]) if isinstance(fmt.get("abr"), (int, float)) else None,
        tbr=float(fmt["tbr"]) if isinstance(fmt.get("tbr"), (int, float)) else None,
        filesize=(
            int(fmt["filesize"])
            if isinstance(fmt.get("filesize"), (int, float))
            else None
        ),
        filesize_approx=(
            int(fmt["filesize_approx"])
            if isinstance(fmt.get("filesize_approx"), (int, float))
            else None
        ),
        has_video=has_video,
        has_audio=has_audio,
        format_note=fmt.get("format_note"),
    )


def _select_format_expression(task: DownloadTask) -> str:
    """Build a safe, server-controlled yt-dlp format selector string."""
    if task.format_id:
        if task.media_type == MediaType.VIDEO and "+" not in task.format_id:
            return f"{task.format_id}+bestaudio/{task.format_id}"
        return task.format_id

    if task.media_type == MediaType.AUDIO or task.quality == "audio_best":
        return "bestaudio/best"

    if task.quality == "best":
        return "bestvideo+bestaudio/best"

    if task.quality.endswith("p") and task.quality[:-1].isdigit():
        height = task.quality[:-1]
        return f"bestvideo[height<={height}]+bestaudio/best[height<={height}]/best"

    return "bestvideo+bestaudio/best"


def _locate_downloaded_files(
    info: dict[str, Any], temp_dir: Path
) -> tuple[Path, Optional[Path]]:
    """Locate the finalized media file and optional thumbnail inside temp_dir."""
    media_path: Optional[Path] = None

    requested = info.get("requested_downloads")
    if isinstance(requested, list):
        for item in requested:
            if not isinstance(item, dict):
                continue
            filepath = item.get("filepath") or item.get("_filename")
            if filepath:
                candidate = Path(filepath)
                if candidate.is_file() and candidate.suffix.lower() not in _THUMBNAIL_EXTENSIONS:
                    media_path = candidate
                    break

    all_files = sorted(
        (
            p
            for p in temp_dir.iterdir()
            if p.is_file() and p.suffix.lower() not in _TRANSIENT_SUFFIXES
        ),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )

    if media_path is None:
        non_thumb = [p for p in all_files if p.suffix.lower() not in _THUMBNAIL_EXTENSIONS]
        if non_thumb:
            media_path = non_thumb[0]
        elif all_files:
            media_path = all_files[0]

    if media_path is None or not media_path.is_file():
        raise YtDlpError("yt-dlp completed without producing an output media file.")

    thumbnail_path: Optional[Path] = None
    for candidate in all_files:
        if candidate != media_path and candidate.suffix.lower() in _THUMBNAIL_EXTENSIONS:
            thumbnail_path = candidate
            break

    return media_path, thumbnail_path


class YtDlpService:
    """Wrapper service for metadata extraction and media downloads via yt-dlp."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def check_availability(self) -> dict[str, bool]:
        """Return availability status of yt-dlp and Deno JS runtime."""
        return {
            "yt_dlp": importlib.util.find_spec("yt_dlp") is not None,
            "deno": shutil.which("deno") is not None,
        }

    def _base_options(self) -> dict[str, Any]:
        """Build common hardened yt-dlp options."""
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
        }
        if self.settings.ffmpeg_location:
            opts["ffmpeg_location"] = self.settings.ffmpeg_location
        if shutil.which("deno") is not None:
            opts["js_runtimes"] = {"deno": {}}
        return opts

    async def analyze_url(self, url: str) -> AnalyzeResponse:
        """Extract metadata and normalized format options without downloading."""
        ydl_opts = self._base_options()
        ydl_opts.update(
            {
                "skip_download": True,
                "extract_flat": False,
            }
        )

        def _extract() -> Any:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                return ydl.extract_info(url, download=False)

        try:
            info = await asyncio.wait_for(
                asyncio.to_thread(_extract),
                timeout=self.settings.analyze_timeout_seconds,
            )
        except asyncio.TimeoutError as exc:
            raise YtDlpTimeoutError("URL analysis timed out.") from exc
        except DownloadError as exc:
            raise YtDlpError(f"Failed to analyze URL: {exc}") from exc
        except Exception as exc:
            raise YtDlpError(f"Unexpected error analyzing URL: {exc}") from exc

        if not isinstance(info, dict):
            raise YtDlpError("yt-dlp did not return structured metadata.")

        if "entries" in info and "formats" not in info:
            raise YtDlpError(
                "Playlist URLs are not supported yet; provide a single media URL."
            )

        raw_formats = info.get("formats") or []
        formats: list[FormatOption] = []
        for raw in raw_formats:
            if not isinstance(raw, dict):
                continue
            normalized = _normalize_format(raw)
            if normalized is not None:
                formats.append(normalized)

        duration = info.get("duration")
        return AnalyzeResponse(
            url=url,
            webpage_url=info.get("webpage_url"),
            extractor=info.get("extractor_key") or info.get("extractor"),
            id=str(info["id"]) if info.get("id") is not None else None,
            title=str(info.get("title") or "Untitled"),
            uploader=info.get("uploader") or info.get("channel"),
            duration_seconds=(
                float(duration) if isinstance(duration, (int, float)) else None
            ),
            thumbnail=info.get("thumbnail"),
            is_live=bool(info.get("is_live", False)),
            formats=formats,
        )

    async def download(
        self,
        task: DownloadTask,
        temp_dir: Path,
        *,
        cancel_event: threading.Event,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> DownloadedArtifact:
        """Download media into temp_dir while reporting progress and checking cancellation."""
        if cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled before start.")

        temp_dir.mkdir(parents=True, exist_ok=True)
        ydl_opts = self._base_options()
        ydl_opts.update(
            {
                "format": _select_format_expression(task),
                "outtmpl": str(temp_dir / "media.%(ext)s"),
                "writethumbnail": task.download_thumbnail,
                "overwrites": True,
            }
        )

        if self.settings.max_filesize_mb > 0:
            ydl_opts["max_filesize"] = self.settings.max_filesize_mb * 1024 * 1024

        postprocessors: list[dict[str, Any]] = []
        if task.media_type == MediaType.AUDIO:
            postprocessors.append(
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": task.container or "mp3",
                    "preferredquality": task.audio_bitrate,
                }
            )
        else:
            ydl_opts["merge_output_format"] = task.container or "mp4"

        if task.embed_metadata:
            postprocessors.append({"key": "FFmpegMetadata"})

        if postprocessors:
            ydl_opts["postprocessors"] = postprocessors

        def _progress_hook(status_dict: dict[str, Any]) -> None:
            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.")

            if on_progress is None:
                return

            hook_status = str(status_dict.get("status") or "downloading")
            raw_downloaded = status_dict.get("downloaded_bytes")
            downloaded_bytes = (
                int(raw_downloaded)
                if isinstance(raw_downloaded, (int, float))
                and not isinstance(raw_downloaded, bool)
                else None
            )

            raw_total = status_dict.get("total_bytes")
            if not (
                isinstance(raw_total, (int, float))
                and not isinstance(raw_total, bool)
                and raw_total > 0
            ):
                raw_total = status_dict.get("total_bytes_estimate")
            total_bytes = (
                int(raw_total)
                if isinstance(raw_total, (int, float))
                and not isinstance(raw_total, bool)
                and raw_total > 0
                else None
            )
            if (
                hook_status == "finished"
                and total_bytes is None
                and downloaded_bytes is not None
                and downloaded_bytes > 0
            ):
                total_bytes = downloaded_bytes

            progress_pct = 0.0
            if hook_status == "finished":
                progress_pct = 100.0
            elif downloaded_bytes is not None and total_bytes is not None and total_bytes > 0:
                progress_pct = min(
                    100.0, max(0.0, (float(downloaded_bytes) / float(total_bytes)) * 100.0)
                )

            speed = status_dict.get("speed")
            eta = status_dict.get("eta")
            on_progress(
                DownloadProgress(
                    progress=round(progress_pct, 2),
                    speed_bytes_per_sec=(
                        float(speed)
                        if isinstance(speed, (int, float)) and not isinstance(speed, bool)
                        else None
                    ),
                    eta_seconds=(
                        int(eta)
                        if isinstance(eta, (int, float)) and not isinstance(eta, bool)
                        else None
                    ),
                    status=hook_status,
                    downloaded_bytes=downloaded_bytes,
                    total_bytes=total_bytes,
                )
            )

        def _postprocessor_hook(status_dict: dict[str, Any]) -> None:
            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.")

            if on_progress is None:
                return

            pp_status = str(status_dict.get("status") or "")
            if pp_status in ("started", "processing"):
                on_progress(
                    DownloadProgress(
                        progress=100.0,
                        speed_bytes_per_sec=None,
                        eta_seconds=None,
                        status="processing",
                    )
                )

        ydl_opts["progress_hooks"] = [_progress_hook]
        ydl_opts["postprocessor_hooks"] = [_postprocessor_hook]

        def _run_download() -> Any:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                return ydl.extract_info(task.url, download=True)

        try:
            info = await asyncio.wait_for(
                asyncio.to_thread(_run_download),
                timeout=self.settings.download_timeout_seconds,
            )
        except DownloadCancelledError:
            raise
        except asyncio.TimeoutError as exc:
            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.") from exc
            raise YtDlpTimeoutError("Download timed out.") from exc
        except DownloadError as exc:
            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.") from exc
            raise YtDlpError(f"Download failed: {exc}") from exc
        except Exception as exc:
            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.") from exc
            raise YtDlpError(f"Unexpected download error: {exc}") from exc

        if cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled by user.")

        info_dict = info if isinstance(info, dict) else {}
        media_path, thumbnail_path = _locate_downloaded_files(info_dict, temp_dir)
        duration = info_dict.get("duration")

        return DownloadedArtifact(
            media_path=media_path,
            thumbnail_path=thumbnail_path,
            title=str(info_dict.get("title") or task.title or "media"),
            extractor=info_dict.get("extractor_key") or info_dict.get("extractor"),
            duration_seconds=(
                float(duration) if isinstance(duration, (int, float)) else None
            ),
        )
