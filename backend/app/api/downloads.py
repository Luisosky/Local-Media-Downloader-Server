"""Download queue API router."""

from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request

from app.api.schemas import CreateDownloadRequest, DownloadTaskResponse
from app.core.security import (
    InsufficientDiskSpaceError,
    SecurityValidationError,
    validate_media_url,
)
from app.database.models import TaskStatus

router = APIRouter(prefix="/api/downloads", tags=["downloads"])

# TODO(Phase 3): Add Server-Sent Events (SSE) endpoint for real-time download progress.


@router.post("", status_code=202, response_model=DownloadTaskResponse)
async def create_download(
    payload: CreateDownloadRequest, request: Request
) -> DownloadTaskResponse:
    """Register and enqueue a new download task."""
    settings = request.app.state.settings
    worker = request.app.state.download_worker

    try:
        validated_url = validate_media_url(
            payload.url, allow_private=settings.allow_private_urls
        )
    except SecurityValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        task = await worker.enqueue(payload, validated_url)
    except InsufficientDiskSpaceError as exc:
        raise HTTPException(status_code=507, detail=str(exc)) from exc

    return DownloadTaskResponse.from_model(task)


@router.get("", response_model=list[DownloadTaskResponse])
async def list_downloads(
    request: Request,
    status: Optional[TaskStatus] = Query(default=None),
) -> list[DownloadTaskResponse]:
    """List download tasks and their current statuses."""
    worker = request.app.state.download_worker
    return [
        DownloadTaskResponse.from_model(task)
        for task in worker.list_tasks(status=status)
    ]


@router.get("/{download_id}", response_model=DownloadTaskResponse)
async def get_download(
    download_id: str, request: Request
) -> DownloadTaskResponse:
    """Retrieve details for a specific download task."""
    worker = request.app.state.download_worker
    try:
        task = worker.get_task(download_id)
    except SecurityValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if task is None:
        raise HTTPException(status_code=404, detail="Download task not found.")

    return DownloadTaskResponse.from_model(task)


@router.post("/{download_id}/cancel", response_model=DownloadTaskResponse)
async def cancel_download(
    download_id: str, request: Request
) -> DownloadTaskResponse:
    """Cancel an active or queued download task."""
    worker = request.app.state.download_worker
    try:
        task = await worker.cancel(download_id)
    except SecurityValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Download task not found.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return DownloadTaskResponse.from_model(task)
