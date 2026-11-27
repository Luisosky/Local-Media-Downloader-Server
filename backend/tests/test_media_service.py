"""Integration tests for MediaService using real local FFmpeg and FFprobe binaries."""

import asyncio
from pathlib import Path
import subprocess

import pytest

from app.core.security import SecurityValidationError
from app.services.media_service import MediaService


def _create_sample_mp4(ffmpeg_bin: str, target_path: Path) -> None:
    """Synthesize a 1-second 160x120 MP4 test video with a 440Hz audio stream."""
    cmd = [
        ffmpeg_bin,
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=160x120:rate=25:duration=1",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=1",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(target_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"ffmpeg synthesis failed: {result.stderr}"
    assert target_path.is_file()


def test_media_service_availability() -> None:
    service = MediaService()
    caps = service.check_availability()
    assert caps == {"ffmpeg": True, "ffprobe": True}


def test_media_service_probe_and_process_media(tmp_path: Path) -> None:
    service = MediaService()
    assert service.ffmpeg_bin is not None

    sample_mp4 = tmp_path / "sample.mp4"
    _create_sample_mp4(service.ffmpeg_bin, sample_mp4)

    metadata = asyncio.run(service.probe_file(sample_mp4))
    assert metadata.size_bytes > 0
    assert metadata.duration_seconds is not None
    assert 0.8 <= metadata.duration_seconds <= 1.5
    assert metadata.width == 160
    assert metadata.height == 120
    assert metadata.video_codec == "h264"
    assert metadata.audio_codec == "aac"

    mp3_out = tmp_path / "output.mp3"
    asyncio.run(
        service.process_media(
            sample_mp4,
            mp3_out,
            media_type="audio",
            target_container="mp3",
            audio_bitrate="192",
        )
    )
    mp3_meta = asyncio.run(service.probe_file(mp3_out))
    assert mp3_meta.size_bytes > 0
    assert mp3_meta.audio_codec == "mp3"
    assert mp3_meta.video_codec is None

    mkv_out = tmp_path / "output.mkv"
    asyncio.run(
        service.process_media(
            sample_mp4,
            mkv_out,
            media_type="video",
            target_container="mkv",
        )
    )
    mkv_meta = asyncio.run(service.probe_file(mkv_out))
    assert mkv_meta.size_bytes > 0
    assert mkv_meta.width == 160
    assert mkv_meta.height == 120


def test_media_service_rejects_disallowed_container(tmp_path: Path) -> None:
    service = MediaService()
    assert service.ffmpeg_bin is not None

    sample_mp4 = tmp_path / "sample.mp4"
    _create_sample_mp4(service.ffmpeg_bin, sample_mp4)

    with pytest.raises(SecurityValidationError):
        asyncio.run(
            service.process_media(
                sample_mp4,
                tmp_path / "invalid.exe",
                media_type="video",
                target_container="exe",
            )
        )
