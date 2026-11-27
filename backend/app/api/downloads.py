"""Download queue API router skeleton."""

from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/api/downloads", tags=["downloads"])

# TODO(Phase 3): Add Server-Sent Events (SSE) endpoint for real-time download progress.


@router.post("/")
async def create_download() -> dict[str, object]:
    """Register and enqueue a new download task."""
    raise HTTPException(status_code=501, detail="Not implemented")


@router.get("/")
async def list_downloads() -> list[dict[str, object]]:
    """List download tasks and their current statuses."""
    raise HTTPException(status_code=501, detail="Not implemented")


@router.get("/{download_id}")
async def get_download(download_id: str) -> dict[str, object]:
    """Retrieve details for a specific download task."""
    raise HTTPException(status_code=501, detail="Not implemented")


@router.post("/{download_id}/cancel")
async def cancel_download(download_id: str) -> dict[str, object]:
    """Cancel an active or queued download task."""
    raise HTTPException(status_code=501, detail="Not implemented")
