"""Media library files API router."""

import mimetypes
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse

from app.api.schemas import DeleteFileResponse, MediaFileResponse
from app.core.security import SecurityValidationError
from app.database.models import MediaType

router = APIRouter(prefix="/api/files", tags=["files"])


@router.get("", response_model=list[MediaFileResponse])
async def list_files(
    request: Request,
    response: Response,
    media_type: Optional[MediaType] = Query(default=None),
    q: Optional[str] = Query(default=None, max_length=200),
    sort: Literal["newest", "oldest", "largest", "smallest", "title"] = Query(
        default="newest"
    ),
    limit: Optional[int] = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[MediaFileResponse]:
    """List downloaded media files with optional search, filter, sort, and pagination."""
    gallery_service = request.app.state.gallery_service
    items, total = gallery_service.list_files_with_total(
        media_type=media_type,
        query=q,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    response.headers["X-Total-Count"] = str(total)
    return [
        MediaFileResponse.from_model(
            media_file,
            file_exists=gallery_service.file_exists_on_disk(media_file),
            has_thumbnail=gallery_service.thumbnail_exists_on_disk(media_file),
        )
        for media_file in items
    ]


@router.get("/{file_id}", response_model=MediaFileResponse)
async def get_file(file_id: str, request: Request) -> MediaFileResponse:
    """Retrieve public metadata for a single downloaded media file."""
    gallery_service = request.app.state.gallery_service
    try:
        media_file = gallery_service.get_file(file_id)
    except SecurityValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if media_file is None:
        raise HTTPException(status_code=404, detail="Media file not found.")

    return MediaFileResponse.from_model(
        media_file,
        file_exists=gallery_service.file_exists_on_disk(media_file),
        has_thumbnail=gallery_service.thumbnail_exists_on_disk(media_file),
    )


@router.get("/{file_id}/download")
async def download_file(
    file_id: str,
    request: Request,
    inline: bool = Query(default=False),
) -> FileResponse:
    """Download or inline-stream the final media file with Range request support."""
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
        content_disposition_type="inline" if inline else "attachment",
    )


@router.get("/{file_id}/thumbnail")
async def get_file_thumbnail(file_id: str, request: Request) -> FileResponse:
    """Serve the locally stored thumbnail image for a media file."""
    gallery_service = request.app.state.gallery_service
    try:
        _, resolved_path = gallery_service.get_thumbnail_path(file_id)
    except SecurityValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Thumbnail not found.") from exc

    guessed_mime, _ = mimetypes.guess_type(resolved_path.name)
    return FileResponse(
        path=resolved_path,
        media_type=guessed_mime or "image/jpeg",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.delete("/{file_id}", response_model=DeleteFileResponse)
async def delete_file(file_id: str, request: Request) -> DeleteFileResponse:
    """Delete a media file, its thumbnail, and its database metadata."""
    gallery_service = request.app.state.gallery_service
    worker = request.app.state.download_worker
    try:
        _, freed_bytes, affected_task_ids = gallery_service.delete_file(file_id)
    except SecurityValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Media file not found.") from exc

    if affected_task_ids:
        worker.clear_file_references(affected_task_ids)

    return DeleteFileResponse(id=file_id, deleted=True, freed_bytes=freed_bytes)
