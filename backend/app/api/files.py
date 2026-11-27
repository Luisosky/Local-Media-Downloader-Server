"""Media library files API router."""

import mimetypes

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.api.schemas import MediaFileResponse
from app.core.security import SecurityValidationError

router = APIRouter(prefix="/api/files", tags=["files"])


@router.get("", response_model=list[MediaFileResponse])
async def list_files(request: Request) -> list[MediaFileResponse]:
    """List downloaded media files and metadata."""
    gallery_service = request.app.state.gallery_service
    return [
        MediaFileResponse.from_model(media_file)
        for media_file in gallery_service.list_files()
    ]


@router.get("/{file_id}/download")
async def download_file(file_id: str, request: Request) -> FileResponse:
    """Stream or serve the final downloaded media file."""
    gallery_service = request.app.state.gallery_service
    try:
        media_file, resolved_path = gallery_service.get_file_path(file_id)
    except SecurityValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Media file not found.") from exc

    guessed_mime, _ = mimetypes.guess_type(media_file.filename)
    return FileResponse(
        path=resolved_path,
        filename=media_file.filename,
        media_type=guessed_mime or "application/octet-stream",
    )
