"""Media library files API router skeleton."""

from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/api/files", tags=["files"])


@router.get("/")
async def list_files() -> list[dict[str, object]]:
    """List downloaded media files and metadata."""
    raise HTTPException(status_code=501, detail="Not implemented")


@router.get("/{file_id}/download")
async def download_file(file_id: str) -> None:
    """Stream or serve the final downloaded media file."""
    raise HTTPException(status_code=501, detail="Not implemented")
