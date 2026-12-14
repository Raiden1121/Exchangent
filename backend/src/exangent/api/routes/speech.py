"""Session-scoped Azure Speech token endpoint for the local browser UI."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from exangent import config
from exangent.adapters.azure.speech import (
    AzureSpeechTokenIssuer,
    SpeechExchangeFailed,
    SpeechNotConfigured,
)
from exangent.adapters.store import Store
from exangent.api.routes.sessions import get_store
from exangent.services.speech import SpeechTokenLimiter

router = APIRouter(prefix="/api/sessions/{session_id}/speech", tags=["speech"])
_default_limiter = SpeechTokenLimiter()


@router.post("/token")
def issue_speech_token(
    session_id: str,
    request: Request,
    store: Annotated[Store, Depends(get_store)],
) -> JSONResponse:
    store.cleanup_expired()
    if not store.session_exists(session_id):
        raise HTTPException(status_code=404, detail="session not found")

    limiter = getattr(request.app.state, "speech_token_limiter", _default_limiter)
    if not limiter.allow(session_id):
        raise HTTPException(status_code=429, detail="Speech token request limit reached")

    settings = config.get_settings()
    issuer = getattr(request.app.state, "speech_token_issuer", None)
    if issuer is None:
        issuer = AzureSpeechTokenIssuer(settings=settings)
    try:
        token = issuer.issue()
    except SpeechNotConfigured:
        raise HTTPException(status_code=503, detail="Azure Speech is not configured") from None
    except SpeechExchangeFailed:
        raise HTTPException(status_code=502, detail="Azure Speech token exchange failed") from None

    return JSONResponse(
        {"token": token, "region": settings.azure_speech_region.strip().lower(), "expires_in": 600},
        headers={"Cache-Control": "no-store"},
    )
