"""Unit tests for URL, format, container, filename, and path security validators."""

from pathlib import Path
import socket

import pytest

from app.core.security import (
    InsufficientDiskSpaceError,
    SecurityValidationError,
    check_free_disk_space,
    ensure_path_within_directory,
    generate_entity_id,
    sanitize_filename,
    validate_container_for_media_type,
    validate_entity_id,
    validate_format_id,
    validate_media_url,
)


def test_validate_media_url_accepts_valid_public_urls() -> None:
    assert (
        validate_media_url("  https://example.com/watch?v=abc123  ", resolve_dns=False)
        == "https://example.com/watch?v=abc123"
    )
    assert (
        validate_media_url("http://media.example.org:8080/video.mp4", resolve_dns=False)
        == "http://media.example.org:8080/video.mp4"
    )


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "file:///etc/passwd",
        "ftp://example.com/video.mp4",
        "javascript:alert(1)",
        "-https://example.com/watch",
        "https://example.com/watch\n--exec=whoami",
        "https://example.com/watch\x00evil",
        "https://user:pass@example.com/watch",
        "https://localhost/video",
        "http://localhost.:8000/video",
        "http://api.localhost/video",
        "http://nas.local/video",
        "http://service.internal/video",
        "http://127.0.0.1:8000/video",
        "http://192.168.1.50/video",
        "http://10.0.0.5/video",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]:8000/video",
        "http://[::ffff:127.0.0.1]/video",
        "https://example.com/" + ("a" * 2048),
    ],
)
def test_validate_media_url_rejects_unsafe_inputs(bad_url: str) -> None:
    with pytest.raises(SecurityValidationError):
        validate_media_url(bad_url, allow_private=False, resolve_dns=False)


def test_validate_media_url_blocks_dns_resolving_to_private_ip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_getaddrinfo(host: str, port: object) -> list[tuple[object, ...]]:
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                ("127.0.0.1", 0),
            )
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(SecurityValidationError):
        validate_media_url("https://rebind.example.com/watch", allow_private=False)


def test_validate_format_id_allowlist() -> None:
    assert validate_format_id(None) is None
    assert validate_format_id("137") == "137"
    assert validate_format_id("137+140") == "137+140"
    assert validate_format_id("hls-720p_1") == "hls-720p_1"

    for bad_fmt in ("-exec", "137;whoami", "137 140", "../137", "137&calc"):
        with pytest.raises(SecurityValidationError):
            validate_format_id(bad_fmt)


def test_validate_container_for_media_type() -> None:
    assert validate_container_for_media_type("video", "mp4") == "mp4"
    assert validate_container_for_media_type("video", "MKV") == "mkv"
    assert validate_container_for_media_type("audio", "mp3") == "mp3"
    assert validate_container_for_media_type("audio", "opus") == "opus"

    with pytest.raises(SecurityValidationError):
        validate_container_for_media_type("video", "mp3")
    with pytest.raises(SecurityValidationError):
        validate_container_for_media_type("audio", "mp4")


def test_sanitize_filename_removes_traversal_and_invalid_chars() -> None:
    cleaned = sanitize_filename('../../bad:name*?"<>|\x01   title. ')
    assert ".." not in cleaned
    assert "/" not in cleaned
    assert "\\" not in cleaned
    assert ":" not in cleaned
    assert "*" not in cleaned
    assert "?" not in cleaned
    assert cleaned == "____bad_name_ title"
    assert sanitize_filename("...") == "media"


def test_ensure_path_within_directory(tmp_path: Path) -> None:
    base = tmp_path / "downloads"
    base.mkdir()
    inside = base / "video.mp4"
    inside.write_bytes(b"ok")

    assert ensure_path_within_directory(inside, base) == inside.resolve()

    with pytest.raises(SecurityValidationError):
        ensure_path_within_directory(base, base)
    with pytest.raises(SecurityValidationError):
        ensure_path_within_directory(tmp_path / "outside.mp4", base)


def test_entity_id_generation_and_validation() -> None:
    entity_id = generate_entity_id()
    assert len(entity_id) == 32
    assert validate_entity_id(entity_id) == entity_id

    for bad_id in ("short", "../etc", "ZZZZZZZZZZZZZZZZ", "abc-123-def-456-7890"):
        with pytest.raises(SecurityValidationError):
            validate_entity_id(bad_id)


def test_check_free_disk_space_raises_when_below_threshold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeUsage = type("FakeUsage", (), {"total": 1000, "used": 900, "free": 50 * 1024 * 1024})
    monkeypatch.setattr("shutil.disk_usage", lambda _path: FakeUsage())

    with pytest.raises(InsufficientDiskSpaceError):
        check_free_disk_space(tmp_path, min_free_mb=100)
