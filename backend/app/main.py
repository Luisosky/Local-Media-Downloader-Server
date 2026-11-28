"""FastAPI application factory, lifespan wiring, and LAN server entrypoint."""

from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

from app.api import analyze, downloads, files, storage
from app.api.schemas import HealthResponse
from app.core.config import Settings, settings
from app.database.sqlite import SQLiteDatabase
from app.services.gallery_service import GalleryService
from app.services.media_service import MediaService
from app.services.storage_service import StorageService
from app.services.ytdlp_service import YtDlpService
from app.workers.download_worker import DownloadWorker


def create_app(
    settings_override: Optional[Settings] = None,
    ytdlp_service: Optional[YtDlpService] = None,
    media_service: Optional[MediaService] = None,
) -> FastAPI:
    """Create and configure a FastAPI instance with SQLite and managed workers."""
    cfg = settings_override or settings

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
        cfg.ensure_storage_dirs()

        database = SQLiteDatabase(
            cfg.resolved_database_path,
            downloads_dir=cfg.downloads_dir,
            thumbnails_dir=cfg.thumbnails_dir,
        )
        database.initialize()

        yt_service = ytdlp_service or YtDlpService(cfg)
        m_service = media_service or MediaService(ffmpeg_location=cfg.ffmpeg_location)
        gallery = GalleryService(cfg, database=database)
        storage_svc = StorageService(cfg, database=database, gallery_service=gallery)
        worker = DownloadWorker(
            settings=cfg,
            ytdlp_service=yt_service,
            media_service=m_service,
            gallery_service=gallery,
            database=database,
            storage_service=storage_svc,
        )

        fastapi_app.state.settings = cfg
        fastapi_app.state.database = database
        fastapi_app.state.ytdlp_service = yt_service
        fastapi_app.state.media_service = m_service
        fastapi_app.state.gallery_service = gallery
        fastapi_app.state.storage_service = storage_svc
        fastapi_app.state.download_worker = worker

        await worker.start()
        try:
            yield
        finally:
            await worker.stop()
            database.close()

    fastapi_app = FastAPI(title=cfg.app_name, lifespan=lifespan)

    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins_list,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition", "X-Total-Count"],
    )

    fastapi_app.include_router(analyze.router)
    fastapi_app.include_router(downloads.router)
    fastapi_app.include_router(files.router)
    fastapi_app.include_router(storage.router)

    @fastapi_app.get("/health", response_model=HealthResponse, tags=["health"])
    async def health_check(request: Request) -> HealthResponse:
        """Return service health, tool capabilities, and queue status."""
        yt_caps = request.app.state.ytdlp_service.check_availability()
        media_caps = request.app.state.media_service.check_availability()
        queue_stats = request.app.state.download_worker.get_queue_stats()
        return HealthResponse(
            status="ok",
            app=cfg.app_name,
            capabilities={**media_caps, **yt_caps},
            queue=queue_stats,
        )

    return fastapi_app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=settings.backend_host,
        port=settings.backend_port,
    )
