"""Storage accounting, temporary cleanup, and library pruning API router."""

import asyncio
from typing import Optional

from fastapi import APIRouter, Body, HTTPException, Request

from app.api.schemas import (
    StorageCleanupRequest,
    StorageCleanupResponse,
    StoragePruneRequest,
    StoragePruneResponse,
    StorageStatsResponse,
)

router = APIRouter(prefix="/api/storage", tags=["storage"])


@router.get("", response_model=StorageStatsResponse)
async def get_storage_stats(request: Request) -> StorageStatsResponse:
    """Return disk space metrics, directory breakdown, quotas, and entity counts."""
    storage_service = request.app.state.storage_service
    worker = request.app.state.download_worker
    stats = await asyncio.to_thread(
        storage_service.get_storage_stats,
        active_task_ids=worker.get_active_task_ids(),
        queue_stats=worker.get_queue_stats(),
    )
    return StorageStatsResponse(**stats)


@router.post("/cleanup", response_model=StorageCleanupResponse)
async def run_storage_cleanup(
    request: Request,
    payload: Optional[StorageCleanupRequest] = Body(default=None),
) -> StorageCleanupResponse:
    """Safely remove idle temporary files, orphaned files, or dangling DB records."""
    options = payload or StorageCleanupRequest()
    storage_service = request.app.state.storage_service
    worker = request.app.state.download_worker

    result = await asyncio.to_thread(
        storage_service.cleanup_storage,
        get_active_task_ids=worker.get_active_task_ids,
        clean_temporary=options.clean_temporary,
        clean_orphans=options.clean_orphans,
        prune_missing_records=options.prune_missing_records,
        min_age_seconds=0.0,
        is_startup_cleanup=False,
        on_file_refs_cleared=worker.clear_file_references,
    )
    stats = await asyncio.to_thread(
        storage_service.get_storage_stats,
        active_task_ids=worker.get_active_task_ids(),
        queue_stats=worker.get_queue_stats(),
    )
    return StorageCleanupResponse(
        **result,
        storage=StorageStatsResponse(**stats),
    )


@router.post("/prune", response_model=StoragePruneResponse)
async def prune_library_files(
    payload: StoragePruneRequest,
    request: Request,
) -> StoragePruneResponse:
    """Delete oldest library media files according to retention or free-space criteria."""
    storage_service = request.app.state.storage_service
    worker = request.app.state.download_worker

    try:
        result = await asyncio.to_thread(
            storage_service.prune_library,
            older_than_days=payload.older_than_days,
            keep_latest=payload.keep_latest,
            target_free_mb=payload.target_free_mb,
            on_file_refs_cleared=worker.clear_file_references,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    stats = await asyncio.to_thread(
        storage_service.get_storage_stats,
        active_task_ids=worker.get_active_task_ids(),
        queue_stats=worker.get_queue_stats(),
    )
    return StoragePruneResponse(
        **result,
        storage=StorageStatsResponse(**stats),
    )
