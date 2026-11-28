"""Download queue API router."""

import asyncio
import json
from typing import Any, AsyncIterator, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.api.schemas import CreateDownloadRequest, DownloadTaskResponse
from app.core.security import (
    InsufficientDiskSpaceError,
    SecurityValidationError,
    validate_media_url,
)
from app.database.models import TaskStatus

router = APIRouter(prefix="/api/downloads", tags=["downloads"])

_SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}

_TERMINAL_STATUSES = frozenset(
    {
        TaskStatus.COMPLETED.value,
        TaskStatus.FAILED.value,
        TaskStatus.CANCELLED.value,
    }
)


def _format_sse_event(event_name: str, payload: dict[str, Any]) -> str:
    """Serialize an event name and JSON data payload into an SSE frame."""
    return f"event: {event_name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"


async def _iter_worker_events(
    request: Request,
    queue: asyncio.Queue[Optional[dict[str, Any]]],
    heartbeat_seconds: float,
    *,
    filter_task_id: Optional[str] = None,
) -> AsyncIterator[str]:
    """Yield formatted SSE events and keepalives until disconnect, shutdown, or terminal."""
    loop = asyncio.get_running_loop()
    next_keepalive = loop.time() + heartbeat_seconds

    while True:
        if await request.is_disconnected():
            break

        remaining = next_keepalive - loop.time()
        if remaining <= 0:
            yield ": keepalive\n\n"
            next_keepalive = loop.time() + heartbeat_seconds
            continue

        try:
            event = await asyncio.wait_for(queue.get(), timeout=remaining)
        except asyncio.TimeoutError:
            if await request.is_disconnected():
                break
            yield ": keepalive\n\n"
            next_keepalive = loop.time() + heartbeat_seconds
            continue

        if event is None:
            break

        if filter_task_id is not None and event.get("task_id") != filter_task_id:
            if loop.time() >= next_keepalive:
                if await request.is_disconnected():
                    break
                yield ": keepalive\n\n"
                next_keepalive = loop.time() + heartbeat_seconds
            continue

        yield _format_sse_event(event["event"], event["data"])
        next_keepalive = loop.time() + heartbeat_seconds
        if (
            filter_task_id is not None
            and event["data"]["task"]["status"] in _TERMINAL_STATUSES
        ):
            break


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


@router.get("/events")
async def stream_downloads_events(request: Request) -> StreamingResponse:
    """Stream global download snapshot and live task updates via Server-Sent Events."""
    settings = request.app.state.settings
    worker = request.app.state.download_worker
    heartbeat_seconds = settings.sse_heartbeat_seconds

    async def _event_stream() -> AsyncIterator[str]:
        async with worker.subscribe() as queue:
            snapshot = worker.get_snapshot_payload()
            yield _format_sse_event("snapshot", snapshot)
            async for chunk in _iter_worker_events(request, queue, heartbeat_seconds):
                yield chunk

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


@router.get("/{download_id}/events")
async def stream_task_events(
    download_id: str, request: Request
) -> StreamingResponse:
    """Stream live SSE task_update events for a specific download until terminal."""
    settings = request.app.state.settings
    worker = request.app.state.download_worker
    heartbeat_seconds = settings.sse_heartbeat_seconds

    try:
        task = worker.get_task(download_id)
    except SecurityValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if task is None:
        raise HTTPException(status_code=404, detail="Download task not found.")

    async def _event_stream() -> AsyncIterator[str]:
        async with worker.subscribe() as queue:
            initial_payload = worker.get_task_update_payload(download_id)
            if initial_payload is None:
                return

            yield _format_sse_event("task_update", initial_payload)
            if initial_payload["task"]["status"] in _TERMINAL_STATUSES:
                return

            async for chunk in _iter_worker_events(
                request,
                queue,
                heartbeat_seconds,
                filter_task_id=download_id,
            ):
                yield chunk

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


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
