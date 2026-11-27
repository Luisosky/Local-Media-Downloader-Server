"""API, worker concurrency, cancellation, and LAN header tests."""

import asyncio
from pathlib import Path
import shutil
import threading
import time
from typing import Callable, Optional

from fastapi.testclient import TestClient
import pytest

from app.api.schemas import AnalyzeResponse, FormatOption
from app.core.config import Settings
from app.database.models import DownloadTask, MediaType
from app.main import create_app
from app.services.ytdlp_service import (
    DownloadCancelledError,
    DownloadedArtifact,
    DownloadProgress,
)


class FakeYtDlpService:
    """Deterministic fake yt-dlp service tracking concurrency and cancellation."""

    def __init__(self, delay_seconds: float = 0.05) -> None:
        self.delay_seconds = delay_seconds
        self._lock = threading.Lock()
        self.active = 0
        self.peak_active = 0
        self.downloaded_urls: list[str] = []
        self.started_events: dict[str, threading.Event] = {}
        self.release_events: dict[str, threading.Event] = {}

    def check_availability(self) -> dict[str, bool]:
        return {"yt_dlp": True, "deno": False}

    async def analyze_url(self, url: str) -> AnalyzeResponse:
        return AnalyzeResponse(
            url=url,
            webpage_url=url,
            extractor="FakeExtractor",
            id="demo123",
            title="Demo Video: Part 1",
            uploader="Test Channel",
            duration_seconds=42.0,
            thumbnail="https://example.com/thumb.jpg",
            is_live=False,
            formats=[
                FormatOption(
                    format_id="137",
                    ext="mp4",
                    resolution="1920x1080",
                    width=1920,
                    height=1080,
                    vcodec="avc1",
                    acodec=None,
                    has_video=True,
                    has_audio=False,
                ),
                FormatOption(
                    format_id="140",
                    ext="m4a",
                    resolution="audio only",
                    vcodec=None,
                    acodec="mp4a",
                    has_video=False,
                    has_audio=True,
                ),
            ],
        )

    async def download(
        self,
        task: DownloadTask,
        temp_dir: Path,
        *,
        cancel_event: threading.Event,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> DownloadedArtifact:
        def _run() -> DownloadedArtifact:
            with self._lock:
                self.active += 1
                self.peak_active = max(self.peak_active, self.active)
                self.downloaded_urls.append(task.url)
                started = self.started_events.get(task.url)
                release = self.release_events.get(task.url)

            try:
                temp_dir.mkdir(parents=True, exist_ok=True)
                if started is not None:
                    started.set()

                if on_progress is not None:
                    on_progress(
                        DownloadProgress(
                            progress=25.0,
                            speed_bytes_per_sec=102400.0,
                            eta_seconds=1,
                            status="downloading",
                        )
                    )

                if release is not None:
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline:
                        if cancel_event.is_set():
                            raise DownloadCancelledError("Download cancelled by user.")
                        if release.wait(timeout=0.02):
                            break
                elif self.delay_seconds > 0:
                    deadline = time.monotonic() + self.delay_seconds
                    while time.monotonic() < deadline:
                        if cancel_event.is_set():
                            raise DownloadCancelledError("Download cancelled by user.")
                        time.sleep(0.01)

                if cancel_event.is_set():
                    raise DownloadCancelledError("Download cancelled by user.")

                ext = (
                    task.container
                    or ("mp3" if task.media_type == MediaType.AUDIO else "mp4")
                )
                media_path = temp_dir / f"media.{ext}"
                payload = f"payload-for-{task.url}".encode("utf-8")
                media_path.write_bytes(payload)

                thumb_path: Optional[Path] = None
                if task.download_thumbnail:
                    thumb_path = temp_dir / "media.jpg"
                    thumb_path.write_bytes(b"fake-jpg-bytes")

                if on_progress is not None:
                    on_progress(
                        DownloadProgress(
                            progress=100.0,
                            speed_bytes_per_sec=102400.0,
                            eta_seconds=0,
                            status="finished",
                        )
                    )

                return DownloadedArtifact(
                    media_path=media_path,
                    thumbnail_path=thumb_path,
                    title=f"Sample Title ({task.url.rsplit('/', 1)[-1]})",
                    extractor="FakeExtractor",
                    duration_seconds=12.5,
                )
            finally:
                with self._lock:
                    self.active -= 1

        return await asyncio.to_thread(_run)


def _test_settings(tmp_path: Path, **overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "storage_dir": tmp_path / "storage",
        "max_concurrent_downloads": 2,
        "min_free_disk_mb": 1,
        "allow_private_urls": False,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _wait_until_tasks_settled(
    client: TestClient, expected_count: int, timeout: float = 5.0
) -> list[dict[str, object]]:
    terminal = {"completed", "failed", "cancelled"}
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get("/api/downloads")
        assert resp.status_code == 200
        tasks = resp.json()
        if len(tasks) >= expected_count and all(t["status"] in terminal for t in tasks):
            return tasks
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for download tasks to settle.")


def test_health_cors_and_analyze_validation(tmp_path: Path) -> None:
    cfg = _test_settings(tmp_path)
    fake_yt = FakeYtDlpService()
    app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

    with TestClient(app) as client:
        health = client.get(
            "/health",
            headers={"Origin": "http://192.168.1.50:5173"},
        )
        assert health.status_code == 200
        data = health.json()
        assert data["status"] == "ok"
        assert "yt_dlp" in data["capabilities"]
        assert data["queue"]["max_concurrent_downloads"] == 2
        assert health.headers.get("access-control-allow-origin") == "*"
        expose = health.headers.get("access-control-expose-headers", "")
        assert "Content-Disposition" in expose

        ok_analyze = client.post(
            "/api/analyze",
            json={"url": "https://example.com/watch?v=1"},
        )
        assert ok_analyze.status_code == 200
        body = ok_analyze.json()
        assert body["title"] == "Demo Video: Part 1"
        assert len(body["formats"]) == 2

        blocked = client.post(
            "/api/analyze",
            json={"url": "http://127.0.0.1:8000/secret"},
        )
        assert blocked.status_code == 400


def test_worker_respects_concurrency_limit_and_serves_files(tmp_path: Path) -> None:
    cfg = _test_settings(tmp_path, max_concurrent_downloads=2)
    fake_yt = FakeYtDlpService(delay_seconds=0.12)
    app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

    with TestClient(app) as client:
        created_ids: list[str] = []
        for idx in range(5):
            resp = client.post(
                "/api/downloads",
                json={
                    "url": f"https://example.com/video-{idx}",
                    "media_type": "video",
                    "quality": "1080p",
                    "container": "mp4",
                },
            )
            assert resp.status_code == 202
            created_ids.append(resp.json()["id"])

        tasks = _wait_until_tasks_settled(client, expected_count=5, timeout=8.0)
        assert fake_yt.peak_active == 2
        assert all(task["status"] == "completed" for task in tasks)
        assert all(task["progress"] == 100.0 for task in tasks)

        # Temporary workspace must be completely cleaned up after task completion.
        assert list(cfg.temporary_dir.iterdir()) == []
        assert len(list(cfg.downloads_dir.iterdir())) == 5
        assert len(list(cfg.thumbnails_dir.iterdir())) == 5

        files_resp = client.get("/api/files")
        assert files_resp.status_code == 200
        files = files_resp.json()
        assert len(files) == 5
        for item in files:
            assert "file_path" not in item
            assert "thumbnail_path" not in item
            assert item["has_thumbnail"] is True
            assert item["download_url"] == f"/api/files/{item['id']}/download"
            assert str(tmp_path) not in str(item)

        first_file = files[0]
        dl_resp = client.get(first_file["download_url"])
        assert dl_resp.status_code == 200
        assert "attachment" in dl_resp.headers.get("content-disposition", "")
        assert dl_resp.content.startswith(b"payload-for-https://example.com/video-")

        assert client.get("/api/files/bad-id/download").status_code == 400
        assert client.get(f"/api/files/{'0' * 32}/download").status_code == 404


def test_cancel_queued_and_active_tasks(tmp_path: Path) -> None:
    cfg = _test_settings(tmp_path, max_concurrent_downloads=1)
    fake_yt = FakeYtDlpService(delay_seconds=0.02)

    active_url = "https://example.com/active-slow"
    queued_url = "https://example.com/queued-next"
    started = threading.Event()
    release = threading.Event()
    fake_yt.started_events[active_url] = started
    fake_yt.release_events[active_url] = release

    app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

    with TestClient(app) as client:
        r1 = client.post("/api/downloads", json={"url": active_url})
        assert r1.status_code == 202
        active_id = r1.json()["id"]

        assert started.wait(timeout=2.0)

        r2 = client.post("/api/downloads", json={"url": queued_url})
        assert r2.status_code == 202
        queued_id = r2.json()["id"]
        assert r2.json()["status"] == "queued"

        # Cancel queued task immediately.
        c2 = client.post(f"/api/downloads/{queued_id}/cancel")
        assert c2.status_code == 200
        assert c2.json()["status"] == "cancelled"

        # Cancel active downloading task.
        c1 = client.post(f"/api/downloads/{active_id}/cancel")
        assert c1.status_code == 200
        assert c1.json()["status"] in {"cancelling", "cancelled"}

        tasks = _wait_until_tasks_settled(client, expected_count=2, timeout=5.0)
        assert {t["id"]: t["status"] for t in tasks} == {
            active_id: "cancelled",
            queued_id: "cancelled",
        }
        assert queued_url not in fake_yt.downloaded_urls
        assert list(cfg.temporary_dir.iterdir()) == []
        assert client.get("/api/files").json() == []


def test_cancel_completed_task_returns_conflict(tmp_path: Path) -> None:
    cfg = _test_settings(tmp_path, max_concurrent_downloads=1)
    fake_yt = FakeYtDlpService(delay_seconds=0.01)
    app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

    with TestClient(app) as client:
        r = client.post("/api/downloads", json={"url": "https://example.com/fast"})
        assert r.status_code == 202
        task_id = r.json()["id"]

        _wait_until_tasks_settled(client, expected_count=1, timeout=5.0)
        cancel_resp = client.post(f"/api/downloads/{task_id}/cancel")
        assert cancel_resp.status_code == 409


def test_enqueue_rejects_when_disk_space_is_low(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _test_settings(tmp_path, min_free_disk_mb=500)
    fake_yt = FakeYtDlpService()
    app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

    with TestClient(app) as client:
        FakeUsage = type(
            "FakeUsage",
            (),
            {"total": 1000 * 1024 * 1024, "used": 900 * 1024 * 1024, "free": 100 * 1024 * 1024},
        )
        monkeypatch.setattr(shutil, "disk_usage", lambda _path: FakeUsage())

        resp = client.post("/api/downloads", json={"url": "https://example.com/lowdisk"})
        assert resp.status_code == 507
