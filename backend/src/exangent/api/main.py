from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from exangent.adapters.store import Store
from exangent.api.routes.advisor import router as advisor_router
from exangent.api.routes.chat import router as chat_router
from exangent.api.routes.documents import router as documents_router
from exangent.api.routes.recommendations import router as recommendations_router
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
    try:
        yield
    finally:
        advisor_service = getattr(application.state, "advisor_service", None)
        foundry_agent = getattr(advisor_service, "foundry_agent", None)
        close = getattr(foundry_agent, "close", None)
        if callable(close):
            close()
        web_research_service = getattr(application.state, "web_research_service", None)
        web_searcher = getattr(web_research_service, "searcher", None)
        close = getattr(web_searcher, "close", None)
        if callable(close):
            close()


app = FastAPI(title="Exangent", version="0.1.0", lifespan=lifespan)
app.include_router(sessions_router)
app.include_router(documents_router)
app.include_router(advisor_router)
app.include_router(chat_router)
app.include_router(recommendations_router)


@app.get("/api/health")
def health() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "process": {"status": "ok"},
        "azure": readiness(settings).to_dict(),
    }
