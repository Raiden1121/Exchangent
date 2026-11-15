from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from exangent.adapters.store import SESSION_TTL_HOURS, Store

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


def get_store(request: Request) -> Store:
    store = getattr(request.app.state, "store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="session store unavailable")
    return store


@router.post("", status_code=status.HTTP_201_CREATED)
def create_session(store: Annotated[Store, Depends(get_store)]) -> dict[str, str]:
    session_id = store.create_session()
    expires_at = datetime.now(UTC) + timedelta(hours=SESSION_TTL_HOURS)
    return {"id": session_id, "expires_at": expires_at.isoformat()}


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_session(
    session_id: str,
    store: Annotated[Store, Depends(get_store)],
) -> Response:
    try:
        store.delete_session(session_id)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=exc.args[0],
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
