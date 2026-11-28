"""Phase 4 tests: SQLite persistence, restart recovery, library APIs, cleanup, and space control."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import threading
import time
from typing import Callable, Optional

from fastapi.testclient import TestClient

from app.api.schemas import AnalyzeResponse
from app.core.config import Settings
from app.database.models import DownloadTask, MediaType, TaskStatus
from app.database.sqlite import SQLiteDatabase
from app.main import create_app
from app.services.ytdlp_service import (
    DownloadCancelledError,
    DownloadedArtifact,
    DownloadProgress,
)


class Phase4FakeYtDlpService:
    """Configurable fake yt-dlp service supporting payloads of chosen byte sizes."""

    def __init__(
        self,
        *,
        payload_size_bytes: int = 2048,
        delay_seconds: float = 0.02,
    ) -> None:
        self.payload_size_bytes = payload_size_bytes
        self.delay_seconds = delay_seconds
        self.started_events: dict[str, threading.Event] = {}
        self.release_events: dict[str, threading.Event] = {}
        self.per_url_size: dict[str, int] = {}
        self.per_url_title: dict[str, str] = {}

    def check_availability(self) -> dict[str, bool]:
        return {"yt_dlp": True, "deno": False}

    async def analyze_url(self, url: str) -> AnalyzeResponse:
        return AnalyzeResponse(url=url, title="Demo", formats=[])

    async def download(
        self,
        task: DownloadTask,
        temp_dir: Path,
        *,
        cancel_event: threading.Event,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> DownloadedArtifact:
        def _run() -> DownloadedArtifact:
            temp_dir.mkdir(parents=True, exist_ok=True)
            partial = temp_dir / "active.part"
            partial.write_bytes(b"active-stream-data")

            started = self.started_events.get(task.url)
            release = self.release_events.get(task.url)
            if started is not None:
                started.set()

            if release is not None:
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if cancel_event.is_set():
                        raise DownloadCancelledError("Download cancelled.")
                    if release.wait(timeout=0.02):
                        break
            elif self.delay_seconds > 0:
                time.sleep(self.delay_seconds)

            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled.")

            ext = task.container or ("mp3" if task.media_type == MediaType.AUDIO else "mp4")
            media_path = temp_dir / f"output.{ext}"
            byte_size = self.per_url_size.get(task.url, self.payload_size_bytes)
            media_path.write_bytes(b"X" * byte_size)

            thumb_path: Optional[Path] = None
            if task.download_thumbnail:
                thumb_path = temp_dir / "thumb.jpg"
                thumb_path.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg-thumb")

            title = self.per_url_title.get(
                task.url,
                task.title or f"Item {task.url.rsplit('/', 1)[-1]}",
            )
            return DownloadedArtifact(
                media_path=media_path,
                thumbnail_path=thumb_path,
                title=title,
                extractor="FakeExtractor",
                duration_seconds=95.0,
            )

        return await asyncio.to_thread(_run)


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "storage_dir": tmp_path / "storage",
        "max_concurrent_downloads": 2,
        "min_free_disk_mb": 1,
        "max_storage_mb": 0,
        "max_filesize_mb": 2048,
        "temp_cleanup_interval_seconds": 0,
        "temp_file_max_age_seconds": 3600,
        "allow_private_urls": False,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _wait_settled(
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
    raise AssertionError("Timed out waiting for tasks to settle.")


def test_sqlite_persistence_across_restart_and_interrupted_recovery(
    tmp_path: Path,
) -> None:
    cfg = _settings(tmp_path)
    fake_yt = Phase4FakeYtDlpService()
    app1 = create_app(settings_override=cfg, ytdlp_service=fake_yt)

    with TestClient(app1) as client1:
        res = client1.post(
            "/api/downloads",
            json={
                "url": "https://example.com/watch?v=persist1",
                "title": "Persisted Talk",
                "media_type": "video",
                "container": "mp4",
                "download_thumbnail": True,
            },
        )
        assert res.status_code == 202
        completed_task_id = res.json()["id"]
        settled = _wait_settled(client1, 1)
        assert settled[0]["status"] == "completed"
        persisted_file_id = settled[0]["file_id"]
        assert persisted_file_id

    # Simulate an unclean crash leaving active/cancelling rows in SQLite.
    db = SQLiteDatabase(
        cfg.resolved_database_path,
        downloads_dir=cfg.downloads_dir,
        thumbnails_dir=cfg.thumbnails_dir,
    )
    db.initialize()
    try:
        now = datetime.now(timezone.utc)
        db.upsert_task(
            DownloadTask(
                id="a" * 32,
                url="https://example.com/interrupted",
                media_type=MediaType.VIDEO,
                status=TaskStatus.DOWNLOADING,
                title="Interrupted Job",
                created_at=now,
                updated_at=now,
            )
        )
        db.upsert_task(
            DownloadTask(
                id="b" * 32,
                url="https://example.com/cancelling",
                media_type=MediaType.AUDIO,
                status=TaskStatus.CANCELLING,
                title="Cancelling Job",
                created_at=now,
                updated_at=now,
            )
        )
    finally:
        db.close()

    # Boot a brand new app instance against the same storage directory.
    app2 = create_app(settings_override=cfg, ytdlp_service=fake_yt)
    with TestClient(app2) as client2:
        tasks_resp = client2.get("/api/downloads")
        assert tasks_resp.status_code == 200
        assert tasks_resp.headers.get("x-total-count") == "3"
        by_id = {item["id"]: item for item in tasks_resp.json()}

        assert by_id[completed_task_id]["status"] == "completed"
        assert by_id[completed_task_id]["file_id"] == persisted_file_id
        assert by_id["a" * 32]["status"] == "failed"
        assert "restart" in (by_id["a" * 32]["error_message"] or "").lower()
        assert by_id["b" * 32]["status"] == "cancelled"

        # Persisted file + thumbnail remain downloadable and streamable after restart.
        file_meta = client2.get(f"/api/files/{persisted_file_id}")
        assert file_meta.status_code == 200
        meta_json = file_meta.json()
        assert meta_json["title"] == "Persisted Talk"
        assert meta_json["file_exists"] is True
        assert meta_json["has_thumbnail"] is True
        assert meta_json["thumbnail_url"] == f"/api/files/{persisted_file_id}/thumbnail"

        dl = client2.get(f"/api/files/{persisted_file_id}/download")
        assert dl.status_code == 200
        assert "attachment" in dl.headers.get("content-disposition", "")
        assert len(dl.content) == 2048

        thumb = client2.get(f"/api/files/{persisted_file_id}/thumbnail")
        assert thumb.status_code == 200
        assert thumb.content.startswith(b"\xff\xd8\xff\xe0")
        assert "max-age=" in thumb.headers.get("cache-control", "")


def test_library_filtering_sorting_streaming_range_and_deletion(tmp_path: Path) -> None:
    cfg = _settings(tmp_path)
    fake_yt = Phase4FakeYtDlpService()
    fake_yt.per_url_size = {
        "https://example.com/v1": 5000,
        "https://example.com/a1": 1500,
        "https://example.com/v2": 9000,
    }
    fake_yt.per_url_title = {
        "https://example.com/v1": "Alpha 100% Video",
        "https://example.com/a1": "Podcast Episode",
        "https://example.com/v2": "Zeta Documentary",
    }
    app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

    with TestClient(app) as client:
        for url, mtype, thumb in (
            ("https://example.com/v1", "video", True),
            ("https://example.com/a1", "audio", False),
            ("https://example.com/v2", "video", True),
        ):
            r = client.post(
                "/api/downloads",
                json={"url": url, "media_type": mtype, "download_thumbnail": thumb},
            )
            assert r.status_code == 202

        settled = _wait_settled(client, 3)
        assert all(t["status"] == "completed" for t in settled)

        # Filter by media_type
        audio_resp = client.get("/api/files", params={"media_type": "audio"})
        assert audio_resp.status_code == 200
        assert audio_resp.headers["x-total-count"] == "1"
        audio_file = audio_resp.json()[0]
        assert audio_file["title"] == "Podcast Episode"
        assert audio_file["has_thumbnail"] is False
        assert audio_file["thumbnail_url"] is None
        assert client.get(f"/api/files/{audio_file['id']}/thumbnail").status_code == 404

        # Search with SQL LIKE wildcard '%' escaped safely
        pct_resp = client.get("/api/files", params={"q": "100%"})
        assert pct_resp.status_code == 200
        assert pct_resp.headers["x-total-count"] == "1"
        assert pct_resp.json()[0]["title"] == "Alpha 100% Video"

        # Sort largest + pagination
        largest_resp = client.get(
            "/api/files", params={"sort": "largest", "limit": 2, "offset": 0}
        )
        assert largest_resp.status_code == 200
        assert largest_resp.headers["x-total-count"] == "3"
        largest_items = largest_resp.json()
        assert len(largest_items) == 2
        assert largest_items[0]["size_bytes"] == 9000
        assert largest_items[1]["size_bytes"] == 5000

        # Inline playback + HTTP Range partial content
        video_id = largest_items[0]["id"]
        inline_resp = client.get(
            f"/api/files/{video_id}/download",
            params={"inline": "true"},
            headers={"Range": "bytes=0-99"},
        )
        assert inline_resp.status_code == 206
        assert "inline" in inline_resp.headers.get("content-disposition", "")
        assert len(inline_resp.content) == 100

        # Invalid entity ID rejected with 400
        assert client.get("/api/files/not-valid-id").status_code == 400
        assert client.get("/api/files/not-valid-id/thumbnail").status_code == 400
        assert client.delete("/api/files/not-valid-id").status_code == 400

        # Delete file removes media, thumbnail, DB row, and clears task.file_id
        task_id = largest_items[0]["task_id"]
        del_resp = client.delete(f"/api/files/{video_id}")
        assert del_resp.status_code == 200
        del_json = del_resp.json()
        assert del_json["deleted"] is True
        assert del_json["freed_bytes"] >= 9000

        assert client.get(f"/api/files/{video_id}").status_code == 404
        assert client.delete(f"/api/files/{video_id}").status_code == 404
        assert client.get(f"/api/files/{video_id}/download").status_code == 404
        assert client.get(f"/api/files/{video_id}/thumbnail").status_code == 404

        updated_task = client.get(f"/api/downloads/{task_id}").json()
        assert updated_task["file_id"] is None


def test_history_filtering_deletion_and_clear_protects_active_tasks(
    tmp_path: Path,
) -> None:
    cfg = _settings(tmp_path)
    fake_yt = Phase4FakeYtDlpService()
    active_url = "https://example.com/active-job"
    started = threading.Event()
    release = threading.Event()
    fake_yt.started_events[active_url] = started
    fake_yt.release_events[active_url] = release

    app = create_app(settings_override=cfg, ytdlp_service=fake_yt)
    with TestClient(app) as client:
        done_res = client.post(
            "/api/downloads",
            json={"url": "https://example.com/done-job", "title": "Finished Clip"},
        )
        assert done_res.status_code == 202
        done_id = done_res.json()["id"]
        _wait_settled(client, 1)

        active_res = client.post(
            "/api/downloads",
            json={"url": active_url, "title": "Active Stream"},
        )
        assert active_res.status_code == 202
        active_id = active_res.json()["id"]
        assert started.wait(timeout=3.0)

        # Cannot delete active task (409 Conflict)
        assert client.delete(f"/api/downloads/{active_id}").status_code == 409

        # Cannot bulk-clear non-terminal status (400 Bad Request)
        assert client.delete("/api/downloads", params={"status": "downloading"}).status_code == 400

        # Search query filters history cleanly
        search_resp = client.get("/api/downloads", params={"q": "Finished"})
        assert search_resp.status_code == 200
        assert search_resp.headers["x-total-count"] == "1"
        assert search_resp.json()[0]["id"] == done_id

        # Delete terminal task with delete_file=true deletes both task and file
        del_task_resp = client.delete(
            f"/api/downloads/{done_id}", params={"delete_file": "true"}
        )
        assert del_task_resp.status_code == 200
        assert del_task_resp.json()["deleted"] is True
        assert del_task_resp.json()["freed_bytes"] >= 2048
        assert client.get("/api/files").json() == []

        # Release active task, let it finish, then bulk-clear finished history
        release.set()
        settled = _wait_settled(client, 1)
        assert settled[0]["id"] == active_id
        assert settled[0]["status"] == "completed"

        clear_resp = client.delete("/api/downloads")
        assert clear_resp.status_code == 200
        assert clear_resp.json()["deleted_count"] == 1
        assert client.get("/api/downloads").json() == []


def test_storage_cleanup_protects_active_temp_and_removes_orphans_and_missing(
    tmp_path: Path,
) -> None:
    cfg = _settings(tmp_path)
    fake_yt = Phase4FakeYtDlpService()
    active_url = "https://example.com/in-progress"
    started = threading.Event()
    release = threading.Event()
    fake_yt.started_events[active_url] = started
    fake_yt.release_events[active_url] = release

    app = create_app(settings_override=cfg, ytdlp_service=fake_yt)
    with TestClient(app) as client:
        # Preserve .gitkeep markers across storage directories
        for d in (cfg.temporary_dir, cfg.downloads_dir, cfg.thumbnails_dir):
            (d / ".gitkeep").write_text("", encoding="utf-8")

        # Complete two downloads; then delete one physical file externally
        for idx in (1, 2):
            r = client.post(
                "/api/downloads",
                json={"url": f"https://example.com/item-{idx}", "title": f"Item {idx}"},
            )
            assert r.status_code == 202
        _wait_settled(client, 2)

        files_before = client.get("/api/files").json()
        assert len(files_before) == 2
        vanished_file_id = files_before[0]["id"]
        vanished_task_id = files_before[0]["task_id"]
        # Remove physical file from disk to simulate external deletion
        for candidate in cfg.downloads_dir.glob(f"{vanished_file_id}.*"):
            candidate.unlink()

        # Verify file_exists=False is reported
        vanished_meta = client.get(f"/api/files/{vanished_file_id}").json()
        assert vanished_meta["file_exists"] is False

        # Start an active download whose temp folder MUST NOT be deleted
        active_res = client.post("/api/downloads", json={"url": active_url})
        assert active_res.status_code == 202
        active_id = active_res.json()["id"]
        assert started.wait(timeout=3.0)

        # Plant idle temp leftovers + untracked download/thumbnail orphans
        idle_temp_dir = cfg.temporary_dir / "deadbeef12345678"
        idle_temp_dir.mkdir(parents=True, exist_ok=True)
        (idle_temp_dir / "junk.part").write_bytes(b"T" * 1024)
        (cfg.downloads_dir / "untracked.mp4").write_bytes(b"O" * 512)
        (cfg.thumbnails_dir / "untracked.jpg").write_bytes(b"U" * 256)

        cleanup = client.post(
            "/api/storage/cleanup",
            json={
                "clean_temporary": True,
                "clean_orphans": True,
                "prune_missing_records": True,
            },
        )
        assert cleanup.status_code == 200
        body = cleanup.json()
        assert body["removed_temp_items"] >= 1
        assert body["removed_orphan_files"] == 2
        assert body["pruned_missing_records"] == 1
        assert body["freed_bytes"] >= 1024 + 512 + 256

        # Active temp dir and all .gitkeep markers survived
        assert (cfg.temporary_dir / active_id).is_dir()
        assert not idle_temp_dir.exists()
        assert not (cfg.downloads_dir / "untracked.mp4").exists()
        assert not (cfg.thumbnails_dir / "untracked.jpg").exists()
        for d in (cfg.temporary_dir, cfg.downloads_dir, cfg.thumbnails_dir):
            assert (d / ".gitkeep").is_file()

        # Missing DB row pruned and task.file_id cleared
        assert client.get(f"/api/files/{vanished_file_id}").status_code == 404
        assert client.get(f"/api/downloads/{vanished_task_id}").json()["file_id"] is None

        # Active download finishes successfully after cleanup
        release.set()
        settled = _wait_settled(client, 3)
        by_id = {item["id"]: item for item in settled}
        assert by_id[active_id]["status"] == "completed"


def test_storage_quota_enforcement_filesize_cap_and_prune(tmp_path: Path) -> None:
    # 1 MB managed storage quota; files are ~600 KB each
    cfg = _settings(tmp_path, max_storage_mb=1, max_filesize_mb=2)
    fake_yt = Phase4FakeYtDlpService(payload_size_bytes=600 * 1024)
    app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

    with TestClient(app) as client:
        # First 600 KB file fits within 1 MB quota
        r1 = client.post("/api/downloads", json={"url": "https://example.com/file1"})
        assert r1.status_code == 202
        settled = _wait_settled(client, 1)
        assert settled[0]["status"] == "completed"

        stats = client.get("/api/storage").json()
        assert stats["limits"]["max_storage_mb"] == 1
        assert stats["counts"]["files_total"] == 1
        assert stats["quota_used_percent"] is not None
        assert stats["quota_used_percent"] > 50.0

        # Second 600 KB file exceeds 1 MB quota at promotion -> fails cleanly & cleans temp
        r2 = client.post("/api/downloads", json={"url": "https://example.com/file2"})
        assert r2.status_code == 202
        settled2 = _wait_settled(client, 2)
        by_id = {item["id"]: item for item in settled2}
        assert by_id[r2.json()["id"]]["status"] == "failed"
        assert "quota" in (by_id[r2.json()["id"]]["error_message"] or "").lower()
        assert len(client.get("/api/files").json()) == 1

        # Push managed dir over 1 MB directly -> enqueue itself is rejected with HTTP 507
        (cfg.downloads_dir / "extra-padding.bin").write_bytes(b"P" * (500 * 1024))
        r3 = client.post("/api/downloads", json={"url": "https://example.com/file3"})
        assert r3.status_code == 507
        assert "quota" in r3.json()["detail"].lower()

        stats_critical = client.get("/api/storage").json()
        assert stats_critical["status"] == "critical"
        assert len(stats_critical["warnings"]) >= 1

        # Clean the orphan padding file, then prune the library with keep_latest=0
        client.post(
            "/api/storage/cleanup",
            json={"clean_temporary": True, "clean_orphans": True},
        )
        assert client.post("/api/storage/prune", json={}).status_code == 422

        prune_resp = client.post("/api/storage/prune", json={"keep_latest": 0})
        assert prune_resp.status_code == 200
        prune_body = prune_resp.json()
        assert prune_body["deleted_files"] == 1
        assert prune_body["freed_bytes"] >= 600 * 1024
        assert prune_body["storage"]["counts"]["files_total"] == 0


def test_post_download_max_filesize_limit_and_periodic_cleanup(tmp_path: Path) -> None:
    cfg = _settings(
        tmp_path,
        max_filesize_mb=1,
        temp_cleanup_interval_seconds=1,
        temp_file_max_age_seconds=0,
    )
    # Downloaded artifact is 1.5 MB > 1 MB cap
    fake_yt = Phase4FakeYtDlpService(payload_size_bytes=1536 * 1024)
    app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

    with TestClient(app) as client:
        res = client.post("/api/downloads", json={"url": "https://example.com/too-big"})
        assert res.status_code == 202
        settled = _wait_settled(client, 1)
        assert settled[0]["status"] == "failed"
        assert "exceeds" in (settled[0]["error_message"] or "").lower()
        assert client.get("/api/files").json() == []

        # Plant a leftover temp file after startup and verify periodic sweeper removes it
        (cfg.temporary_dir / ".gitkeep").write_text("", encoding="utf-8")
        stale = cfg.temporary_dir / "periodic-stale.tmp"
        stale.write_bytes(b"stale-data")

        deadline = time.monotonic() + 3.5
        while time.monotonic() < deadline and stale.exists():
            time.sleep(0.1)

        assert not stale.exists()
        assert (cfg.temporary_dir / ".gitkeep").is_file()


def test_prune_older_than_days_and_target_free_mb(tmp_path: Path) -> None:
    cfg = _settings(tmp_path)
    fake_yt = Phase4FakeYtDlpService(payload_size_bytes=600 * 1024)
    app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

    with TestClient(app) as client:
        for idx in (1, 2, 3):
            r = client.post(
                "/api/downloads",
                json={"url": f"https://example.com/p-{idx}", "title": f"Clip {idx}"},
            )
            assert r.status_code == 202
        _wait_settled(client, 3)

        files = client.get("/api/files", params={"sort": "oldest"}).json()
        assert len(files) == 3

        # Backdate the oldest record by 40 days directly in SQLite
        old_dt = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
        db = app.state.database
        with db._lock:
            conn = db._require_conn()
            with conn:
                conn.execute(
                    "UPDATE media_files SET created_at = ? WHERE id = ?",
                    (old_dt, files[0]["id"]),
                )

        res_age = client.post("/api/storage/prune", json={"older_than_days": 30})
        assert res_age.status_code == 200
        assert res_age.json()["deleted_files"] == 1
        assert res_age.json()["storage"]["counts"]["files_total"] == 2

        # Free at least 1 MB (each remaining file is 600 KB -> must delete 2 files = 1.2 MB)
        res_mb = client.post("/api/storage/prune", json={"target_free_mb": 1})
        assert res_mb.status_code == 200
        assert res_mb.json()["deleted_files"] == 2
        assert res_mb.json()["storage"]["counts"]["files_total"] == 0


def test_concurrent_promotions_enforce_storage_quota_atomically(tmp_path: Path) -> None:
    """Two simultaneous 600 KB downloads under a 1 MB quota must never both promote."""
    cfg = _settings(tmp_path, max_concurrent_downloads=2, max_storage_mb=1)
    fake_yt = Phase4FakeYtDlpService(payload_size_bytes=600 * 1024)
    u1, u2 = "https://example.com/race-1", "https://example.com/race-2"
    s1, s2 = threading.Event(), threading.Event()
    rel = threading.Event()
    fake_yt.started_events[u1] = s1
    fake_yt.started_events[u2] = s2
    fake_yt.release_events[u1] = rel
    fake_yt.release_events[u2] = rel

    app = create_app(settings_override=cfg, ytdlp_service=fake_yt)
    with TestClient(app) as client:
        assert client.post("/api/downloads", json={"url": u1}).status_code == 202
        assert client.post("/api/downloads", json={"url": u2}).status_code == 202
        assert s1.wait(timeout=3.0) and s2.wait(timeout=3.0)

        # Release both downloads at the exact same moment so both race promotion
        rel.set()
        settled = _wait_settled(client, 2)
        statuses = sorted(t["status"] for t in settled)
        assert statuses == ["completed", "failed"]
        failed_task = next(t for t in settled if t["status"] == "failed")
        assert "quota" in (failed_task["error_message"] or "").lower()
        assert len(client.get("/api/files").json()) == 1


def test_live_cleanup_protects_newly_active_task_and_fresh_staging_file(
    tmp_path: Path,
) -> None:
    cfg = _settings(tmp_path)
    fake_yt = Phase4FakeYtDlpService()
    app = create_app(settings_override=cfg, ytdlp_service=fake_yt)

    with TestClient(app) as client:
        storage_svc = app.state.storage_service

        # Create two temp folders; dynamically mark one active via callback
        dynamic_id = "c" * 32
        stale_id = "d" * 32
        (cfg.temporary_dir / dynamic_id).mkdir(parents=True, exist_ok=True)
        (cfg.temporary_dir / dynamic_id / "part.bin").write_bytes(b"live")
        (cfg.temporary_dir / stale_id).mkdir(parents=True, exist_ok=True)
        (cfg.temporary_dir / stale_id / "old.bin").write_bytes(b"old")

        # Create a fresh EXDEV staging .tmp file inside downloads/ (mtime = now)
        fresh_staging = cfg.downloads_dir / ".abc123.deadbe.tmp"
        fresh_staging.write_bytes(b"copying-now")

        result = storage_svc.cleanup_storage(
            get_active_task_ids=lambda: {dynamic_id},
            clean_temporary=True,
            is_startup_cleanup=False,
        )

        assert result["removed_temp_items"] == 1
        assert (cfg.temporary_dir / dynamic_id).is_dir()
        assert not (cfg.temporary_dir / stale_id).exists()
        assert fresh_staging.is_file()

        # Startup cleanup (is_startup_cleanup=True) removes staging files with 0 grace
        startup_result = storage_svc.cleanup_storage(
            active_task_ids=set(),
            clean_temporary=True,
            is_startup_cleanup=True,
        )
        assert startup_result["removed_temp_items"] >= 1
        assert not fresh_staging.exists()

        # Delete non-existent / invalid task IDs return 404 / 400
        assert client.delete(f"/api/downloads/{'f' * 32}").status_code == 404
        assert client.delete("/api/downloads/invalid-id").status_code == 400


def test_sqlite_closed_database_does_not_silently_reopen(tmp_path: Path) -> None:
    cfg = _settings(tmp_path)
    db = SQLiteDatabase(
        cfg.resolved_database_path,
        downloads_dir=cfg.downloads_dir,
        thumbnails_dir=cfg.thumbnails_dir,
    )
    db.initialize()
    db.close()

    try:
        db.get_task_status_counts()
        raise AssertionError("Expected RuntimeError when querying closed SQLiteDatabase")
    except RuntimeError as exc:
        assert "closed" in str(exc).lower()

