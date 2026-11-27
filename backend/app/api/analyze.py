"""URL analysis API router."""

from fastapi import APIRouter, HTTPException, Request

from app.api.schemas import AnalyzeRequest, AnalyzeResponse
from app.core.security import SecurityValidationError, validate_media_url
from app.services.ytdlp_service import YtDlpError, YtDlpTimeoutError

router = APIRouter(prefix="/api", tags=["analyze"])


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze_url(
    payload: AnalyzeRequest, request: Request
) -> AnalyzeResponse:
    """Analyze a media URL and return metadata and available formats."""
    settings = request.app.state.settings
    ytdlp_service = request.app.state.ytdlp_service

    try:
        validated_url = validate_media_url(
            payload.url, allow_private=settings.allow_private_urls
        )
    except SecurityValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        return await ytdlp_service.analyze_url(validated_url)
    except YtDlpTimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except YtDlpError as exc:
        message = str(exc)
        status_code = 400 if "not supported" in message.lower() else 502
        raise HTTPException(status_code=status_code, detail=message) from exc
