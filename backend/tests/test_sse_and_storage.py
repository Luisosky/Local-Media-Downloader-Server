"""Async SSE streaming, cancellation, throttling, orphan cleanup, and atomic storage tests."""

import asyncio
import errno
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable, Optional

import httpx
import pytest
import yt_dlp

from app.api.schemas import AnalyzeResponse
from app.core.config import Settings
from app.core.security import SecurityValidationError
from app.database.models import DownloadTask, MediaType, TaskStatus
from app.main import create_app
from app.services.ytdlp_service import (
    DownloadCancelledError,
    DownloadedArtifact,
    DownloadProgress,
    YtDlpService,
)
from app.workers.download_worker import _promote_file_safely


class FakeStreamingYtDlpService:
    """Deterministic fake yt-dlp service emitting progress, bytes, and postprocessing."""

    def __init__(
        self,
        *,
        progress_steps: Optional[list[DownloadProgress]] = None,
        step_delay: float = 0.01,
    ) -> None:
        self.progress_steps = progress_steps
        self.step_delay = step_delay
        self._lock = threading.Lock()
        self.started_events: dict[str, threading.Event] = {}
        self.release_events: dict[str, threading.Event] = {}
        self.captured_on_progress: dict[str, Callable[[DownloadProgress], None]] = {}

    def check_availability(self) -> dict[str, bool]:
        return {"yt_dlp": True, "deno": False}

    async def analyze_url(self, url: str) -> AnalyzeResponse:
        return AnalyzeResponse(url=url, title="Fake Title")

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
                started = self.started_events.get(task.url)
                release = self.release_events.get(task.url)
                if on_progress is not None:
                    self.captured_on_progress[task.url] = on_progress

            temp_dir.mkdir(parents=True, exist_ok=True)
            part_file = temp_dir / "media.mp4.part"
            part_file.write_bytes(b"partial-stream-data")

            if started is not None:
                started.set()

            steps = self.progress_steps or [
                DownloadProgress(
                    progress=25.0,
                    speed_bytes_per_sec=102400.0,
                    eta_seconds=3,
                    status="downloading",
                    downloaded_bytes=256,
                    total_bytes=1024,
                ),
                DownloadProgress(
                    progress=75.0,
                    speed_bytes_per_sec=204800.0,
                    eta_seconds=1,
                    status="downloading",
                    downloaded_bytes=768,
                    total_bytes=1024,
                ),
                DownloadProgress(
                    progress=100.0,
                    speed_bytes_per_sec=204800.0,
                    eta_seconds=0,
                    status="finished",
                    downloaded_bytes=1024,
                    total_bytes=1024,
                ),
                DownloadProgress(
                    progress=100.0,
                    speed_bytes_per_sec=None,
                    eta_seconds=None,
                    status="processing",
                ),
            ]

            for step in steps:
                if cancel_event.is_set():
                    raise DownloadCancelledError("Download cancelled by user.")
                if on_progress is not None:
                    on_progress(step)
                if self.step_delay > 0:
                    time.sleep(self.step_delay)

            if release is not None:
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if cancel_event.is_set():
                        raise DownloadCancelledError("Download cancelled by user.")
                    if release.wait(timeout=0.02):
                        break

            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.")

            ext = task.container or ("mp3" if task.media_type == MediaType.AUDIO else "mp4")
            media_path = temp_dir / f"media.{ext}"
            media_path.write_bytes(f"final-media-{task.url}".encode("utf-8"))
            part_file.unlink(missing_ok=True)

            thumb_path: Optional[Path] = None
            if task.download_thumbnail:
                thumb_path = temp_dir / "media.jpg"
                thumb_path.write_bytes(b"thumb-bytes")

            return DownloadedArtifact(
                media_path=media_path,
                thumbnail_path=thumb_path,
                title=f"Final Title ({task.url.rsplit('/', 1)[-1]})",
                extractor="FakeExtractor",
                duration_seconds=15.0,
            )

        return await asyncio.to_thread(_run)


def _test_settings(tmp_path: Path, **overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "storage_dir": tmp_path / "storage",
        "max_concurrent_downloads": 2,
        "min_free_disk_mb": 1,
        "allow_private_urls": False,
        "sse_heartbeat_seconds": 5.0,
        "sse_progress_interval_seconds": 0.0,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _parse_sse_frames(raw_text: str) -> list[dict[str, Any]]:
    """Parse SSE text frames into structured event/comment entries."""
    frames: list[dict[str, Any]] = []
    for block in raw_text.split("\n\n"):
        if not block.strip():
            continue
        lines = block.splitlines()
        if all(line.startswith(":") for line in lines):
            frames.append({"comment": "\n".join(lines)})
            continue

        event_name = "message"
        data_lines: list[str] = []
        for line in lines:
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        payload = json.loads("\n".join(data_lines)) if data_lines else None
        frames.append({"event": event_name, "data": payload})
    return frames


async def _wait_for(
    predicate: Callable[[], bool], *, timeout: float = 5.0, interval: float = 0.01
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(interval)
    raise AssertionError("Timed out waiting for async condition.")


def test_global_sse_streams_snapshot_and_full_lifecycle(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _test_settings(tmp_path, max_concurrent_downloads=2, sse_progress_interval_seconds=0.0)
        fake_yt = FakeStreamingYtDlpService()
        app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

        async with app.router.lifespan_context(app):
            worker = app.state.download_worker
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                sse_task = asyncio.create_task(client.get("/api/downloads/events"))
                await _wait_for(lambda: len(worker._subscribers) == 1)

                create_resp = await client.post(
                    "/api/downloads",
                    json={
                        "url": "https://example.com/watch?v=alpha",
                        "title": "  Queued Custom Title  ",
                        "media_type": "video",
                        "quality": "1080p",
                        "container": "mp4",
                    },
                )
                assert create_resp.status_code == 202
                created = create_resp.json()
                task_id = created["id"]
                assert created["title"] == "Queued Custom Title"

                # Wait for task completion via per-task SSE stream.
                per_task_resp = await client.get(f"/api/downloads/{task_id}/events")
                assert per_task_resp.status_code == 200

                # Shutdown sentinel closes the global SSE stream cleanly.
                await worker.stop()
                sse_resp = await sse_task

                assert sse_resp.status_code == 200
                assert "text/event-stream" in sse_resp.headers["content-type"]
                assert "no-cache" in sse_resp.headers["cache-control"]
                assert "no-transform" in sse_resp.headers["cache-control"]
                assert sse_resp.headers["x-accel-buffering"] == "no"

                frames = [f for f in _parse_sse_frames(sse_resp.text) if "event" in f]
                assert frames[0]["event"] == "snapshot"
                assert frames[0]["data"]["tasks"] == []
                assert frames[0]["data"]["queue"] == {
                    "max_concurrent_downloads": 2,
                    "active": 0,
                    "queued": 0,
                }

                updates = [f["data"] for f in frames[1:]]
                assert all(f["event"] == "task_update" for f in frames[1:])
                statuses = [u["task"]["status"] for u in updates]

                assert statuses[0] == "queued"
                assert updates[0]["task"]["title"] == "Queued Custom Title"
                assert updates[0]["queue"] == {
                    "max_concurrent_downloads": 2,
                    "active": 0,
                    "queued": 1,
                }

                assert "downloading" in statuses
                assert "processing" in statuses
                assert statuses[-1] == "completed"

                downloading_updates = [u for u in updates if u["task"]["status"] == "downloading"]
                assert any(
                    u["task"]["downloaded_bytes"] == 256
                    and u["task"]["total_bytes"] == 1024
                    and u["task"]["speed_bytes_per_sec"] == 102400.0
                    and u["task"]["eta_seconds"] == 3
                    and u["queue"]["active"] == 1
                    and u["queue"]["queued"] == 0
                    for u in downloading_updates
                )

                final_update = updates[-1]
                assert final_update["task"]["progress"] == 100.0
                assert final_update["task"]["file_id"] is not None
                assert final_update["task"]["title"] == "Final Title (watch?v=alpha)"
                assert final_update["queue"] == {
                    "max_concurrent_downloads": 2,
                    "active": 0,
                    "queued": 0,
                }
                assert len(worker._subscribers) == 0

    asyncio.run(_run())


def test_per_task_sse_filters_events_closes_on_terminal_and_validates_id(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        cfg = _test_settings(tmp_path, max_concurrent_downloads=2)
        fake_yt = FakeStreamingYtDlpService()
        url_a = "https://example.com/task-a"
        url_b = "https://example.com/task-b"

        started_a = threading.Event()
        release_a = threading.Event()
        fake_yt.started_events[url_a] = started_a
        fake_yt.release_events[url_a] = release_a

        app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bad_resp = await client.get("/api/downloads/bad-id/events")
                assert bad_resp.status_code == 400

                missing_resp = await client.get(f"/api/downloads/{'0' * 32}/events")
                assert missing_resp.status_code == 404

                resp_a = await client.post("/api/downloads", json={"url": url_a})
                assert resp_a.status_code == 202
                task_a_id = resp_a.json()["id"]

                await _wait_for(started_a.is_set)

                # Subscribe specifically to task A while task B runs concurrently.
                task_a_sse = asyncio.create_task(
                    client.get(f"/api/downloads/{task_a_id}/events")
                )
                await _wait_for(lambda: len(app.state.download_worker._subscribers) == 1)

                resp_b = await client.post("/api/downloads", json={"url": url_b})
                assert resp_b.status_code == 202
                task_b_id = resp_b.json()["id"]

                # Wait for task B to finish completely before releasing task A.
                await _wait_for(
                    lambda: (
                        app.state.download_worker.get_task(task_b_id) is not None
                        and app.state.download_worker.get_task(task_b_id).status
                        == TaskStatus.COMPLETED
                    )
                )

                release_a.set()
                sse_a_resp = await asyncio.wait_for(task_a_sse, timeout=5.0)
                assert sse_a_resp.status_code == 200

                frames = _parse_sse_frames(sse_a_resp.text)
                assert len(frames) >= 2
                assert all(f["event"] == "task_update" for f in frames)
                assert all(f["data"]["task"]["id"] == task_a_id for f in frames)
                assert frames[-1]["data"]["task"]["status"] == "completed"
                assert len(app.state.download_worker._subscribers) == 0

                # Subscribing to an already-terminal task emits one event and closes immediately.
                already_done = await asyncio.wait_for(
                    client.get(f"/api/downloads/{task_a_id}/events"), timeout=2.0
                )
                assert already_done.status_code == 200
                done_frames = _parse_sse_frames(already_done.text)
                assert len(done_frames) == 1
                assert done_frames[0]["event"] == "task_update"
                assert done_frames[0]["data"]["task"]["status"] == "completed"

    asyncio.run(_run())


def test_live_cancellation_over_sse_cleans_temporary_and_keeps_downloads_empty(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        cfg = _test_settings(tmp_path, max_concurrent_downloads=1)
        fake_yt = FakeStreamingYtDlpService(
            progress_steps=[
                DownloadProgress(
                    progress=30.0,
                    speed_bytes_per_sec=50000.0,
                    eta_seconds=5,
                    status="downloading",
                    downloaded_bytes=300,
                    total_bytes=1000,
                )
            ],
            step_delay=0.0,
        )
        target_url = "https://example.com/cancel-me"
        started = threading.Event()
        release = threading.Event()
        fake_yt.started_events[target_url] = started
        fake_yt.release_events[target_url] = release

        app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

        async with app.router.lifespan_context(app):
            worker = app.state.download_worker
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                sse_task = asyncio.create_task(client.get("/api/downloads/events"))
                await _wait_for(lambda: len(worker._subscribers) == 1)

                create_resp = await client.post("/api/downloads", json={"url": target_url})
                assert create_resp.status_code == 202
                task_id = create_resp.json()["id"]

                await _wait_for(started.is_set)
                await _wait_for(
                    lambda: (
                        worker.get_task(task_id) is not None
                        and worker.get_task(task_id).status == TaskStatus.DOWNLOADING
                    )
                )

                cancel_resp = await client.post(f"/api/downloads/{task_id}/cancel")
                assert cancel_resp.status_code == 200
                assert cancel_resp.json()["status"] in {"cancelling", "cancelled"}

                # Late progress callbacks must never regress CANCELLING/CANCELLED back.
                late_cb = fake_yt.captured_on_progress.get(target_url)
                if late_cb is not None:
                    late_cb(
                        DownloadProgress(
                            progress=90.0,
                            speed_bytes_per_sec=99999.0,
                            eta_seconds=1,
                            status="downloading",
                            downloaded_bytes=900,
                            total_bytes=1000,
                        )
                    )
                    late_cb(
                        DownloadProgress(
                            progress=100.0,
                            speed_bytes_per_sec=None,
                            eta_seconds=None,
                            status="processing",
                        )
                    )

                await _wait_for(
                    lambda: (
                        worker.get_task(task_id) is not None
                        and worker.get_task(task_id).status == TaskStatus.CANCELLED
                    )
                )

                await worker.stop()
                sse_resp = await sse_task

                frames = [f for f in _parse_sse_frames(sse_resp.text) if "event" in f]
                statuses = [
                    f["data"]["task"]["status"]
                    for f in frames
                    if f["event"] == "task_update"
                ]
                assert "cancelling" in statuses or "cancelled" in statuses
                assert statuses[-1] == "cancelled"
                # Ensure no regression to downloading/processing occurred after cancelling.
                if "cancelling" in statuses:
                    idx = statuses.index("cancelling")
                    assert all(s in {"cancelling", "cancelled"} for s in statuses[idx:])

                assert not (cfg.temporary_dir / task_id).exists()
                assert list(cfg.temporary_dir.iterdir()) == []
                assert list(cfg.downloads_dir.iterdir()) == []
                assert list(cfg.thumbnails_dir.iterdir()) == []
                files_resp = await client.get("/api/files")
                assert files_resp.json() == []

    asyncio.run(_run())


def test_sse_keepalive_and_throttling(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _test_settings(
            tmp_path,
            sse_heartbeat_seconds=0.1,
            sse_progress_interval_seconds=0.5,
        )
        fake_yt = FakeStreamingYtDlpService(
            progress_steps=[
                DownloadProgress(
                    progress=10.0,
                    speed_bytes_per_sec=1000.0,
                    eta_seconds=9,
                    status="downloading",
                    downloaded_bytes=100,
                    total_bytes=1000,
                ),
                DownloadProgress(
                    progress=20.0,
                    speed_bytes_per_sec=1000.0,
                    eta_seconds=8,
                    status="downloading",
                    downloaded_bytes=200,
                    total_bytes=1000,
                ),
                DownloadProgress(
                    progress=30.0,
                    speed_bytes_per_sec=1000.0,
                    eta_seconds=7,
                    status="downloading",
                    downloaded_bytes=300,
                    total_bytes=1000,
                ),
                DownloadProgress(
                    progress=100.0,
                    speed_bytes_per_sec=1000.0,
                    eta_seconds=0,
                    status="finished",
                    downloaded_bytes=1000,
                    total_bytes=1000,
                ),
            ],
            step_delay=0.005,
        )
        app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

        async with app.router.lifespan_context(app):
            worker = app.state.download_worker
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 1) Verify keepalive comment emission during idle period.
                sse_task = asyncio.create_task(client.get("/api/downloads/events"))
                await _wait_for(lambda: len(worker._subscribers) == 1)
                await asyncio.sleep(0.25)

                # 2) Verify per-task throttling drops intermediate ticks (20%, 30%)
                #    while emitting first tick (10%) and progress >= 100.0.
                create_resp = await client.post(
                    "/api/downloads", json={"url": "https://example.com/throttled"}
                )
                assert create_resp.status_code == 202
                task_id = create_resp.json()["id"]
                await _wait_for(
                    lambda: (
                        worker.get_task(task_id) is not None
                        and worker.get_task(task_id).status == TaskStatus.COMPLETED
                    )
                )

                await worker.stop()
                sse_resp = await sse_task

                frames = _parse_sse_frames(sse_resp.text)
                assert any(f.get("comment") == ": keepalive" for f in frames)

                downloading_progress = [
                    f["data"]["task"]["progress"]
                    for f in frames
                    if f.get("event") == "task_update"
                    and f["data"]["task"]["id"] == task_id
                    and f["data"]["task"]["status"] == "downloading"
                ]
                assert 10.0 in downloading_progress
                assert 100.0 in downloading_progress
                assert 20.0 not in downloading_progress
                assert 30.0 not in downloading_progress

    asyncio.run(_run())


def test_slow_subscriber_bounded_queue_and_disconnect_cleanup(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _test_settings(tmp_path, sse_heartbeat_seconds=0.1)
        app = create_app(settings_override=cfg, ytdlp_service=FakeStreamingYtDlpService())

        async with app.router.lifespan_context(app):
            worker = app.state.download_worker

            # Bounded queue (maxsize=100) drops oldest item without blocking.
            async with worker.subscribe() as slow_queue:
                for seq in range(120):
                    worker._dispatch_to_subscribers({"seq": seq})
                assert slow_queue.qsize() == 100
                assert slow_queue.get_nowait() == {"seq": 20}
            assert len(worker._subscribers) == 0

            # Client disconnect via ASGI receive({"type": "http.disconnect"}) closes stream cleanly.
            disconnect_ready = asyncio.Event()
            sent_chunks: list[bytes] = []

            async def receive() -> dict[str, Any]:
                await disconnect_ready.wait()
                return {"type": "http.disconnect"}

            async def send(message: dict[str, Any]) -> None:
                if message["type"] == "http.response.body" and message.get("body"):
                    sent_chunks.append(message["body"])
                    disconnect_ready.set()

            scope = {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.3"},
                "http_version": "1.1",
                "method": "GET",
                "headers": [],
                "scheme": "http",
                "path": "/api/downloads/events",
                "raw_path": b"/api/downloads/events",
                "query_string": b"",
                "server": ("test", 80),
                "client": ("127.0.0.1", 12345),
                "root_path": "",
            }
            await asyncio.wait_for(app(scope, receive, send), timeout=2.0)

            combined = b"".join(sent_chunks).decode("utf-8")
            frames = _parse_sse_frames(combined)
            assert frames[0]["event"] == "snapshot"
            assert len(worker._subscribers) == 0

    asyncio.run(_run())


def test_startup_orphan_cleanup_preserves_gitkeep(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _test_settings(tmp_path)
        cfg.ensure_storage_dirs()

        gitkeep = cfg.temporary_dir / ".gitkeep"
        gitkeep.write_text("", encoding="utf-8")

        orphan_file = cfg.temporary_dir / "stale.part"
        orphan_file.write_bytes(b"stale")

        orphan_dir = cfg.temporary_dir / ("a" * 32)
        (orphan_dir / "nested").mkdir(parents=True)
        (orphan_dir / "media.mp4.part").write_bytes(b"leftover")
        (orphan_dir / "nested" / "sub.tmp").write_bytes(b"nested-leftover")

        app = create_app(settings_override=cfg, ytdlp_service=FakeStreamingYtDlpService())

        async with app.router.lifespan_context(app):
            remaining = [p.name for p in cfg.temporary_dir.iterdir()]
            assert remaining == [".gitkeep"]
            assert gitkeep.is_file()

    asyncio.run(_run())


def test_atomic_promotion_exdev_fallback_and_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Part 1: _promote_file_safely rejects path traversal and handles EXDEV fallback.
    allowed_dir = tmp_path / "downloads"
    allowed_dir.mkdir(parents=True)
    temp_dir = tmp_path / "temporary"
    temp_dir.mkdir(parents=True)

    src = temp_dir / "video.mp4"
    src.write_bytes(b"atomic-video-payload")

    with pytest.raises(SecurityValidationError):
        _promote_file_safely(src, allowed_dir / ".." / "escape.mp4", allowed_dir)

    real_replace = os.replace
    replace_calls: list[tuple[Path, Path]] = []

    def _exdev_once(source: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        src_p = Path(source)
        dst_p = Path(dst)
        replace_calls.append((src_p, dst_p))
        if src_p == src:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        real_replace(source, dst)

    monkeypatch.setattr(os, "replace", _exdev_once)

    dest = allowed_dir / "promoted.mp4"
    promoted = _promote_file_safely(src, dest, allowed_dir)
    assert promoted == dest.resolve()
    assert dest.read_bytes() == b"atomic-video-payload"
    assert not src.exists()
    assert len(replace_calls) == 2
    assert replace_calls[1][0].parent == dest.parent
    assert replace_calls[1][0].name.startswith(".promoted.mp4.")
    assert [p.name for p in allowed_dir.iterdir()] == ["promoted.mp4"]

    monkeypatch.undo()

    # Part 2: Rollback removes already-moved files in downloads/ and thumbnails/
    # if registration fails before completion.
    async def _run_rollback() -> None:
        cfg = _test_settings(tmp_path / "rollback_case", max_concurrent_downloads=1)
        fake_yt = FakeStreamingYtDlpService(step_delay=0.0)
        app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

        async with app.router.lifespan_context(app):
            worker = app.state.download_worker
            gallery = app.state.gallery_service

            def _boom(_media_file: object) -> None:
                raise RuntimeError("Simulated registration failure")

            monkeypatch.setattr(gallery, "register_file", _boom)

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.post(
                    "/api/downloads",
                    json={"url": "https://example.com/rollback-test"},
                )
                assert resp.status_code == 202
                task_id = resp.json()["id"]

                await _wait_for(
                    lambda: (
                        worker.get_task(task_id) is not None
                        and worker.get_task(task_id).status == TaskStatus.FAILED
                    )
                )

                task = worker.get_task(task_id)
                assert task is not None
                assert "Simulated registration failure" in (task.error_message or "")
                assert list(cfg.downloads_dir.iterdir()) == []
                assert list(cfg.thumbnails_dir.iterdir()) == []
                assert list(cfg.temporary_dir.iterdir()) == []
                assert (await client.get("/api/files")).json() == []

    asyncio.run(_run_rollback())


def test_ytdlp_service_progress_bytes_and_postprocessor_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _run() -> None:
        cfg = _test_settings(tmp_path)
        service = YtDlpService(cfg)
        task = DownloadTask(
            id="a" * 32,
            url="https://example.com/video",
            media_type=MediaType.VIDEO,
            container="mp4",
        )

        class FakeYoutubeDL:
            def __init__(self, opts: dict[str, Any]) -> None:
                self.opts = opts

            def __enter__(self) -> "FakeYoutubeDL":
                return self

            def __exit__(self, *_args: object) -> None:
                return None

            def extract_info(self, _url: str, download: bool = True) -> dict[str, Any]:
                assert download is True
                for hook in self.opts["progress_hooks"]:
                    hook(
                        {
                            "status": "downloading",
                            "downloaded_bytes": 512,
                            "total_bytes_estimate": 2048,
                            "speed": 4096.0,
                            "eta": 2,
                        }
                    )
                for pp_hook in self.opts["postprocessor_hooks"]:
                    pp_hook({"status": "started", "postprocessor": "Merger"})

                out_file = tmp_path / "temp" / "media.mp4"
                out_file.parent.mkdir(parents=True, exist_ok=True)
                out_file.write_bytes(b"video-data")
                return {
                    "title": "Hook Test Video",
                    "duration": 10.0,
                    "requested_downloads": [{"filepath": str(out_file)}],
                }

        monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYoutubeDL)

        events: list[DownloadProgress] = []
        cancel_event = threading.Event()
        artifact = await service.download(
            task,
            tmp_path / "temp",
            cancel_event=cancel_event,
            on_progress=events.append,
        )

        assert artifact.title == "Hook Test Video"
        assert len(events) == 2
        assert events[0].status == "downloading"
        assert events[0].downloaded_bytes == 512
        assert events[0].total_bytes == 2048
        assert events[0].progress == 25.0
        assert events[1].status == "processing"
        assert events[1].progress == 100.0

        # Cancelled during postprocessor hook raises DownloadCancelledError.
        class CancelDuringPPYoutubeDL(FakeYoutubeDL):
            def extract_info(self, _url: str, download: bool = True) -> dict[str, Any]:
                cancel_event.set()
                for pp_hook in self.opts["postprocessor_hooks"]:
                    pp_hook({"status": "started", "postprocessor": "Merger"})
                return {}

        monkeypatch.setattr(yt_dlp, "YoutubeDL", CancelDuringPPYoutubeDL)
        with pytest.raises(DownloadCancelledError):
            await service.download(
                task,
                tmp_path / "temp2",
                cancel_event=cancel_event,
                on_progress=events.append,
            )

        # TimeoutError raised while cancel_event is set still maps to DownloadCancelledError.
        async def _timeout_wait_for(coro: Any, **_kwargs: object) -> Any:
            close_fn = getattr(coro, "close", None)
            if callable(close_fn):
                close_fn()
            cancel_event.set()
            raise asyncio.TimeoutError()

        cancel_event.clear()
        monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYoutubeDL)
        monkeypatch.setattr(asyncio, "wait_for", _timeout_wait_for)
        with pytest.raises(DownloadCancelledError):
            await service.download(
                task,
                tmp_path / "temp3",
                cancel_event=cancel_event,
                on_progress=events.append,
            )

    asyncio.run(_run())


def test_cancelling_task_never_regresses_to_failed_on_exception(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        started = threading.Event()
        release = threading.Event()

        class FailingAfterCancelYtDlp:
            def check_availability(self) -> dict[str, bool]:
                return {"yt_dlp": True, "deno": False}

            async def analyze_url(self, url: str) -> AnalyzeResponse:
                return AnalyzeResponse(url=url, title="Fake")

            async def download(
                self,
                task: DownloadTask,
                temp_dir: Path,
                *,
                cancel_event: threading.Event,
                on_progress: Optional[Callable[[DownloadProgress], None]] = None,
            ) -> DownloadedArtifact:
                def _run_dl() -> DownloadedArtifact:
                    temp_dir.mkdir(parents=True, exist_ok=True)
                    if on_progress is not None:
                        on_progress(
                            DownloadProgress(
                                progress=10.0,
                                speed_bytes_per_sec=100.0,
                                eta_seconds=5,
                                status="downloading",
                            )
                        )
                    started.set()
                    release.wait(timeout=5.0)
                    # Simulate a generic exception (e.g. OSError/RuntimeError) racing with cancel().
                    raise RuntimeError("Simulated concurrent I/O error")

                return await asyncio.to_thread(_run_dl)

        cfg = _test_settings(tmp_path, max_concurrent_downloads=1)
        app = create_app(settings_override=cfg, ytdlp_service=FailingAfterCancelYtDlp())

        async with app.router.lifespan_context(app):
            worker = app.state.download_worker
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.post(
                    "/api/downloads", json={"url": "https://example.com/race"}
                )
                assert resp.status_code == 202
                task_id = resp.json()["id"]

                await _wait_for(started.is_set)
                await _wait_for(
                    lambda: (
                        worker.get_task(task_id) is not None
                        and worker.get_task(task_id).status == TaskStatus.DOWNLOADING
                    )
                )

                cancel_resp = await client.post(f"/api/downloads/{task_id}/cancel")
                assert cancel_resp.status_code == 200
                assert cancel_resp.json()["status"] == "cancelling"

                release.set()
                await _wait_for(
                    lambda: (
                        worker.get_task(task_id) is not None
                        and worker.get_task(task_id).status
                        in {TaskStatus.CANCELLED, TaskStatus.FAILED}
                    )
                )

                task = worker.get_task(task_id)
                assert task is not None
                assert task.status == TaskStatus.CANCELLED
                assert task.error_message is None

    asyncio.run(_run())


def test_per_task_sse_keepalive_not_starved_by_other_tasks(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _test_settings(tmp_path, sse_heartbeat_seconds=0.1, max_concurrent_downloads=2)
        fake_yt = FakeStreamingYtDlpService(step_delay=0.0)
        url_a = "https://example.com/keepalive-target"
        started_a = threading.Event()
        release_a = threading.Event()
        fake_yt.started_events[url_a] = started_a
        fake_yt.release_events[url_a] = release_a

        app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

        async with app.router.lifespan_context(app):
            worker = app.state.download_worker
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                resp_a = await client.post("/api/downloads", json={"url": url_a})
                assert resp_a.status_code == 202
                task_a_id = resp_a.json()["id"]
                await _wait_for(started_a.is_set)

                sse_task = asyncio.create_task(
                    client.get(f"/api/downloads/{task_a_id}/events")
                )
                await _wait_for(lambda: len(worker._subscribers) == 1)

                # Spam events for another task faster than sse_heartbeat_seconds (0.1s).
                other_id = "f" * 32
                for seq in range(10):
                    worker._dispatch_to_subscribers(
                        {
                            "event": "task_update",
                            "task_id": other_id,
                            "data": {"seq": seq, "task": {"status": "downloading"}},
                        }
                    )
                    await asyncio.sleep(0.025)

                release_a.set()
                sse_resp = await asyncio.wait_for(sse_task, timeout=5.0)
                assert sse_resp.status_code == 200

                frames = _parse_sse_frames(sse_resp.text)
                assert any(f.get("comment") == ": keepalive" for f in frames)
                event_frames = [f for f in frames if "event" in f]
                assert all(f["data"]["task"]["id"] == task_a_id for f in event_frames)
                assert event_frames[-1]["data"]["task"]["status"] == "completed"

    asyncio.run(_run())
