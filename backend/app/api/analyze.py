"""URL analysis API router skeleton."""

from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/api", tags=["analyze"])


@router.post("/analyze")
async def analyze_url() -> dict[str, object]:
    """Analyze a media URL and return metadata and available formats."""
    raise HTTPException(status_code=501, detail="Not implemented")
