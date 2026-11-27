"""FastAPI application entrypoint skeleton."""

from fastapi import FastAPI

from app.api import analyze, downloads, files

app = FastAPI(title="Local Media Downloader Server")

app.include_router(analyze.router)
app.include_router(downloads.router)
app.include_router(files.router)


@app.get("/health", tags=["health"])
async def health_check() -> dict[str, str]:
    """Return service health status."""
    return {"status": "ok"}
