"""Background download queue worker skeleton."""

from typing import Any


class DownloadWorker:
    """Manages queued download tasks with bounded concurrency."""

    async def enqueue(self, task_payload: dict[str, Any]) -> str:
        """Add a download task to the queue and return its task ID."""
        raise NotImplementedError("DownloadWorker.enqueue is not implemented yet.")

    async def cancel(self, task_id: str) -> bool:
        """Cancel a queued or running download task."""
        raise NotImplementedError("DownloadWorker.cancel is not implemented yet.")

    async def start(self) -> None:
        """Start background worker processing loop."""
        raise NotImplementedError("DownloadWorker.start is not implemented yet.")

    async def stop(self) -> None:
        """Gracefully stop background worker processing loop."""
        raise NotImplementedError("DownloadWorker.stop is not implemented yet.")
