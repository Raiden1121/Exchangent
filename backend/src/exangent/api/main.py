from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from exangent.adapters.store import Store
from exangent.api.routes.documents import router as documents_router
from exangent.api.routes.sessions import router as sessions_router
from exangent.config import ROOT, get_settings
from exangent.services.azure_preflight import readiness


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    if getattr(application.state, "store", None) is None:
        local_dir = ROOT / ".local"
        store = Store(local_dir / "exangent.sqlite", local_dir / "uploads")
        store.cleanup_expired()
        application.state.store = store
    yield


app = FastAPI(title="Exangent", version="0.1.0", lifespan=lifespan)
app.include_router(sessions_router)
app.include_router(documents_router)


@app.get("/api/health")
def health() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "process": {"status": "ok"},
        "azure": readiness(settings).to_dict(),
    }
