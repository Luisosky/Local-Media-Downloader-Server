"""SQLite persistence layer with schema migrations for tasks and media files."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import threading
from typing import Any, Optional

from app.database.models import DownloadTask, MediaFile, MediaType, TaskStatus

TERMINAL_TASK_STATUSES: frozenset[TaskStatus] = frozenset(
    {
        TaskStatus.COMPLETED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    }
)

ACTIVE_TASK_STATUSES: frozenset[TaskStatus] = frozenset(
    {
        TaskStatus.QUEUED,
        TaskStatus.DOWNLOADING,
        TaskStatus.PROCESSING,
        TaskStatus.CANCELLING,
    }
)

_SCHEMA_V1_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS download_tasks (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    media_type TEXT NOT NULL,
    status TEXT NOT NULL,
    title TEXT,
    format_id TEXT,
    quality TEXT NOT NULL,
    container TEXT,
    audio_bitrate TEXT NOT NULL,
    embed_metadata INTEGER NOT NULL DEFAULT 1,
    download_thumbnail INTEGER NOT NULL DEFAULT 1,
    progress REAL NOT NULL DEFAULT 0.0,
    downloaded_bytes INTEGER,
    total_bytes INTEGER,
    speed_bytes_per_sec REAL,
    eta_seconds INTEGER,
    file_id TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_download_tasks_created_at
    ON download_tasks (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_download_tasks_status
    ON download_tasks (status);
CREATE INDEX IF NOT EXISTS idx_download_tasks_media_type
    ON download_tasks (media_type);

CREATE TABLE IF NOT EXISTS media_files (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    stored_filename TEXT NOT NULL,
    thumbnail_filename TEXT,
    media_type TEXT NOT NULL,
    extension TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    duration_seconds REAL,
    video_codec TEXT,
    audio_codec TEXT,
    width INTEGER,
    height INTEGER,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_media_files_created_at
    ON media_files (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_files_task_id
    ON media_files (task_id);
CREATE INDEX IF NOT EXISTS idx_media_files_media_type
    ON media_files (media_type);
"""


def _serialize_dt(value: Optional[datetime]) -> Optional[str]:
    """Serialize a datetime into an ISO-8601 UTC string."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.isoformat()


def _deserialize_dt(value: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp back into a timezone-aware UTC datetime."""
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _escape_like(value: str) -> str:
    """Escape SQL LIKE wildcard characters using backslash."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class SQLiteDatabase:
    """Thread-safe SQLite repository for download task history and media library."""

    def __init__(
        self,
        db_path: Path,
        *,
        downloads_dir: Path,
        thumbnails_dir: Path,
    ) -> None:
        self.db_path = db_path.resolve()
        self.downloads_dir = downloads_dir.resolve()
        self.thumbnails_dir = thumbnails_dir.resolve()
        self._lock = threading.RLock()
        self._conn: Optional[sqlite3.Connection] = None
        self._closed = False

    def initialize(self) -> None:
        """Open the SQLite connection, configure pragmas, and apply migrations."""
        with self._lock:
            if self._conn is not None:
                return
            self._closed = False
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=30.0,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA busy_timeout = 5000;")
            self._conn = conn
            self._apply_migrations(conn)

    def _require_conn(self) -> sqlite3.Connection:
        if self._closed:
            raise RuntimeError("SQLite database connection has been closed.")
        if self._conn is None:
            self.initialize()
        assert self._conn is not None
        return self._conn

    def _apply_migrations(self, conn: sqlite3.Connection) -> None:
        """Ensure schema tables and version tracking exist."""
        with conn:
            conn.executescript(_SCHEMA_V1_SQL)
            row = conn.execute(
                "SELECT version FROM schema_migrations WHERE version = 1"
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (1, _serialize_dt(datetime.now(timezone.utc))),
                )

    def close(self) -> None:
        """Close the active SQLite connection cleanly."""
        with self._lock:
            self._closed = True
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    # ------------------------------------------------------------------
    # Download tasks
    # ------------------------------------------------------------------

    def upsert_task(self, task: DownloadTask) -> None:
        """Insert or update a DownloadTask record."""
        with self._lock:
            conn = self._require_conn()
            with conn:
                conn.execute(
                    """
                    INSERT INTO download_tasks (
                        id, url, media_type, status, title, format_id, quality,
                        container, audio_bitrate, embed_metadata, download_thumbnail,
                        progress, downloaded_bytes, total_bytes, speed_bytes_per_sec,
                        eta_seconds, file_id, error_message,
                        created_at, updated_at, completed_at
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?,
                        ?, ?, ?
                    )
                    ON CONFLICT(id) DO UPDATE SET
                        url = excluded.url,
                        media_type = excluded.media_type,
                        status = excluded.status,
                        title = excluded.title,
                        format_id = excluded.format_id,
                        quality = excluded.quality,
                        container = excluded.container,
                        audio_bitrate = excluded.audio_bitrate,
                        embed_metadata = excluded.embed_metadata,
                        download_thumbnail = excluded.download_thumbnail,
                        progress = excluded.progress,
                        downloaded_bytes = excluded.downloaded_bytes,
                        total_bytes = excluded.total_bytes,
                        speed_bytes_per_sec = excluded.speed_bytes_per_sec,
                        eta_seconds = excluded.eta_seconds,
                        file_id = excluded.file_id,
                        error_message = excluded.error_message,
                        updated_at = excluded.updated_at,
                        completed_at = excluded.completed_at
                    """,
                    (
                        task.id,
                        task.url,
                        task.media_type.value,
                        task.status.value,
                        task.title,
                        task.format_id,
                        task.quality,
                        task.container,
                        task.audio_bitrate,
                        int(task.embed_metadata),
                        int(task.download_thumbnail),
                        float(task.progress),
                        task.downloaded_bytes,
                        task.total_bytes,
                        task.speed_bytes_per_sec,
                        task.eta_seconds,
                        task.file_id,
                        task.error_message,
                        _serialize_dt(task.created_at),
                        _serialize_dt(task.updated_at),
                        _serialize_dt(task.completed_at),
                    ),
                )

    def _row_to_task(self, row: sqlite3.Row) -> DownloadTask:
        created_at = _deserialize_dt(row["created_at"]) or datetime.now(timezone.utc)
        updated_at = _deserialize_dt(row["updated_at"]) or created_at
        return DownloadTask(
            id=row["id"],
            url=row["url"],
            media_type=MediaType(row["media_type"]),
            status=TaskStatus(row["status"]),
            title=row["title"],
            format_id=row["format_id"],
            quality=row["quality"],
            container=row["container"],
            audio_bitrate=row["audio_bitrate"],
            embed_metadata=bool(row["embed_metadata"]),
            download_thumbnail=bool(row["download_thumbnail"]),
            progress=float(row["progress"]),
            downloaded_bytes=row["downloaded_bytes"],
            total_bytes=row["total_bytes"],
            speed_bytes_per_sec=row["speed_bytes_per_sec"],
            eta_seconds=row["eta_seconds"],
            file_id=row["file_id"],
            error_message=row["error_message"],
            created_at=created_at,
            updated_at=updated_at,
            completed_at=_deserialize_dt(row["completed_at"]),
        )

    def get_task(self, task_id: str) -> Optional[DownloadTask]:
        """Return a single DownloadTask by ID, or None."""
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM download_tasks WHERE id = ?",
                (task_id,),
            ).fetchone()
            return self._row_to_task(row) if row is not None else None

    def list_tasks(
        self,
        *,
        status: Optional[TaskStatus] = None,
        media_type: Optional[MediaType] = None,
        query: Optional[str] = None,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> tuple[list[DownloadTask], int]:
        """Query persisted download tasks sorted newest first with total count."""
        clauses: list[str] = []
        params: list[Any] = []

        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if media_type is not None:
            clauses.append("media_type = ?")
            params.append(media_type.value)
        if query is not None and query.strip():
            pattern = f"%{_escape_like(query.strip())}%"
            clauses.append(
                "(LOWER(COALESCE(title, '')) LIKE LOWER(?) ESCAPE '\\' "
                "OR LOWER(url) LIKE LOWER(?) ESCAPE '\\')"
            )
            params.extend([pattern, pattern])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        with self._lock:
            conn = self._require_conn()
            count_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM download_tasks {where_sql}",
                params,
            ).fetchone()
            total = int(count_row["cnt"]) if count_row is not None else 0

            sql = f"SELECT * FROM download_tasks {where_sql} ORDER BY created_at DESC"
            query_params = list(params)
            if limit is not None:
                sql += " LIMIT ? OFFSET ?"
                query_params.extend([limit, max(0, offset)])
            elif offset > 0:
                sql += " LIMIT -1 OFFSET ?"
                query_params.append(offset)

            rows = conn.execute(sql, query_params).fetchall()
            return [self._row_to_task(row) for row in rows], total

    def reconcile_interrupted_tasks(self) -> int:
        """Mark persisted non-terminal tasks as failed/cancelled on server restart."""
        now_str = _serialize_dt(datetime.now(timezone.utc))
        with self._lock:
            conn = self._require_conn()
            with conn:
                cancelling_cur = conn.execute(
                    """
                    UPDATE download_tasks
                    SET status = ?,
                        speed_bytes_per_sec = NULL,
                        eta_seconds = NULL,
                        updated_at = ?,
                        completed_at = COALESCE(completed_at, ?)
                    WHERE status = ?
                    """,
                    (
                        TaskStatus.CANCELLED.value,
                        now_str,
                        now_str,
                        TaskStatus.CANCELLING.value,
                    ),
                )
                interrupted_cur = conn.execute(
                    """
                    UPDATE download_tasks
                    SET status = ?,
                        error_message = COALESCE(error_message, ?),
                        speed_bytes_per_sec = NULL,
                        eta_seconds = NULL,
                        updated_at = ?,
                        completed_at = COALESCE(completed_at, ?)
                    WHERE status IN (?, ?, ?)
                    """,
                    (
                        TaskStatus.FAILED.value,
                        "Interrupted by server restart.",
                        now_str,
                        now_str,
                        TaskStatus.QUEUED.value,
                        TaskStatus.DOWNLOADING.value,
                        TaskStatus.PROCESSING.value,
                    ),
                )
                return cancelling_cur.rowcount + interrupted_cur.rowcount

    def delete_task(self, task_id: str) -> bool:
        """Delete a download task row by ID; returns True if deleted."""
        with self._lock:
            conn = self._require_conn()
            with conn:
                cur = conn.execute(
                    "DELETE FROM download_tasks WHERE id = ?",
                    (task_id,),
                )
                return cur.rowcount > 0

    def clear_terminal_tasks(
        self, status: Optional[TaskStatus] = None
    ) -> list[str]:
        """Delete terminal download tasks and return the deleted task IDs."""
        if status is not None:
            if status not in TERMINAL_TASK_STATUSES:
                raise ValueError(
                    f"Cannot clear non-terminal task status '{status.value}'."
                )
            target_statuses = (status.value,)
        else:
            target_statuses = tuple(s.value for s in TERMINAL_TASK_STATUSES)

        placeholders = ", ".join("?" for _ in target_statuses)
        with self._lock:
            conn = self._require_conn()
            with conn:
                rows = conn.execute(
                    f"SELECT id FROM download_tasks WHERE status IN ({placeholders})",
                    target_statuses,
                ).fetchall()
                deleted_ids = [str(row["id"]) for row in rows]
                if deleted_ids:
                    conn.execute(
                        f"DELETE FROM download_tasks WHERE status IN ({placeholders})",
                        target_statuses,
                    )
                return deleted_ids

    def clear_file_reference(self, file_id: str) -> list[str]:
        """Clear download_tasks.file_id references when a media file is removed."""
        now_str = _serialize_dt(datetime.now(timezone.utc))
        with self._lock:
            conn = self._require_conn()
            with conn:
                rows = conn.execute(
                    "SELECT id FROM download_tasks WHERE file_id = ?",
                    (file_id,),
                ).fetchall()
                task_ids = [str(row["id"]) for row in rows]
                if task_ids:
                    conn.execute(
                        "UPDATE download_tasks SET file_id = NULL, updated_at = ? WHERE file_id = ?",
                        (now_str, file_id),
                    )
                return task_ids

    def get_task_status_counts(self) -> dict[str, int]:
        """Return task counts grouped by status."""
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM download_tasks GROUP BY status"
            ).fetchall()
            counts = {status.value: 0 for status in TaskStatus}
            for row in rows:
                counts[str(row["status"])] = int(row["cnt"])
            return counts

    # ------------------------------------------------------------------
    # Media files
    # ------------------------------------------------------------------

    def upsert_media_file(self, media_file: MediaFile) -> None:
        """Insert or update a MediaFile record storing relative filenames."""
        thumbnail_filename = (
            media_file.thumbnail_path.name
            if media_file.thumbnail_path is not None
            else None
        )
        with self._lock:
            conn = self._require_conn()
            with conn:
                conn.execute(
                    """
                    INSERT INTO media_files (
                        id, task_id, title, filename, stored_filename,
                        thumbnail_filename, media_type, extension, size_bytes,
                        duration_seconds, video_codec, audio_codec,
                        width, height, created_at
                    ) VALUES (
                        ?, ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?,
                        ?, ?, ?
                    )
                    ON CONFLICT(id) DO UPDATE SET
                        task_id = excluded.task_id,
                        title = excluded.title,
                        filename = excluded.filename,
                        stored_filename = excluded.stored_filename,
                        thumbnail_filename = excluded.thumbnail_filename,
                        media_type = excluded.media_type,
                        extension = excluded.extension,
                        size_bytes = excluded.size_bytes,
                        duration_seconds = excluded.duration_seconds,
                        video_codec = excluded.video_codec,
                        audio_codec = excluded.audio_codec,
                        width = excluded.width,
                        height = excluded.height
                    """,
                    (
                        media_file.id,
                        media_file.task_id,
                        media_file.title,
                        media_file.filename,
                        media_file.stored_filename,
                        thumbnail_filename,
                        media_file.media_type.value,
                        media_file.extension,
                        int(media_file.size_bytes),
                        media_file.duration_seconds,
                        media_file.video_codec,
                        media_file.audio_codec,
                        media_file.width,
                        media_file.height,
                        _serialize_dt(media_file.created_at),
                    ),
                )

    def _row_to_media_file(self, row: sqlite3.Row) -> MediaFile:
        stored_filename = str(row["stored_filename"])
        thumb_name = row["thumbnail_filename"]
        created_at = _deserialize_dt(row["created_at"]) or datetime.now(timezone.utc)
        return MediaFile(
            id=row["id"],
            task_id=row["task_id"],
            title=row["title"],
            filename=row["filename"],
            stored_filename=stored_filename,
            file_path=self.downloads_dir / stored_filename,
            media_type=MediaType(row["media_type"]),
            extension=row["extension"],
            size_bytes=int(row["size_bytes"]),
            duration_seconds=row["duration_seconds"],
            video_codec=row["video_codec"],
            audio_codec=row["audio_codec"],
            width=row["width"],
            height=row["height"],
            thumbnail_path=(
                self.thumbnails_dir / str(thumb_name) if thumb_name else None
            ),
            created_at=created_at,
        )

    def get_media_file(self, file_id: str) -> Optional[MediaFile]:
        """Return a MediaFile by ID, or None."""
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM media_files WHERE id = ?",
                (file_id,),
            ).fetchone()
            return self._row_to_media_file(row) if row is not None else None

    def list_media_files(
        self,
        *,
        media_type: Optional[MediaType] = None,
        query: Optional[str] = None,
        sort: str = "newest",
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> tuple[list[MediaFile], int]:
        """Query media files with filtering, sorting, and pagination."""
        clauses: list[str] = []
        params: list[Any] = []

        if media_type is not None:
            clauses.append("media_type = ?")
            params.append(media_type.value)
        if query is not None and query.strip():
            pattern = f"%{_escape_like(query.strip())}%"
            clauses.append(
                "(LOWER(title) LIKE LOWER(?) ESCAPE '\\' "
                "OR LOWER(filename) LIKE LOWER(?) ESCAPE '\\')"
            )
            params.extend([pattern, pattern])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        order_map = {
            "newest": "created_at DESC",
            "oldest": "created_at ASC",
            "largest": "size_bytes DESC, created_at DESC",
            "smallest": "size_bytes ASC, created_at DESC",
            "title": "LOWER(title) ASC, created_at DESC",
        }
        order_sql = order_map.get(sort, "created_at DESC")

        with self._lock:
            conn = self._require_conn()
            count_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM media_files {where_sql}",
                params,
            ).fetchone()
            total = int(count_row["cnt"]) if count_row is not None else 0

            sql = f"SELECT * FROM media_files {where_sql} ORDER BY {order_sql}"
            query_params = list(params)
            if limit is not None:
                sql += " LIMIT ? OFFSET ?"
                query_params.extend([limit, max(0, offset)])
            elif offset > 0:
                sql += " LIMIT -1 OFFSET ?"
                query_params.append(offset)

            rows = conn.execute(sql, query_params).fetchall()
            return [self._row_to_media_file(row) for row in rows], total

    def delete_media_file(self, file_id: str) -> bool:
        """Delete a MediaFile row by ID; returns True if deleted."""
        with self._lock:
            conn = self._require_conn()
            with conn:
                cur = conn.execute(
                    "DELETE FROM media_files WHERE id = ?",
                    (file_id,),
                )
                return cur.rowcount > 0

    def get_referenced_filenames(self) -> tuple[set[str], set[str]]:
        """Return sets of (stored_filenames, thumbnail_filenames) referenced in SQLite."""
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                "SELECT stored_filename, thumbnail_filename FROM media_files"
            ).fetchall()
            stored: set[str] = set()
            thumbs: set[str] = set()
            for row in rows:
                if row["stored_filename"]:
                    stored.add(str(row["stored_filename"]))
                if row["thumbnail_filename"]:
                    thumbs.add(str(row["thumbnail_filename"]))
            return stored, thumbs

    def get_media_type_counts(self) -> dict[str, int]:
        """Return counts of media files grouped by media_type."""
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                "SELECT media_type, COUNT(*) AS cnt FROM media_files GROUP BY media_type"
            ).fetchall()
            counts = {mt.value: 0 for mt in MediaType}
            for row in rows:
                counts[str(row["media_type"])] = int(row["cnt"])
            return counts
