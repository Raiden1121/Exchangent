import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI

from exangent.adapters.school_store import SchoolStore
from exangent.adapters.store import Store
from exangent.api.routes.advisor import reference_router
from exangent.api.routes.advisor import router as advisor_router
from exangent.api.routes.chat import router as chat_router
from exangent.api.routes.documents import router as documents_router
from exangent.api.routes.exploration import router as exploration_router
from exangent.api.routes.recommendations import router as recommendations_router
from exangent.api.routes.sessions import router as sessions_router
from exangent.api.routes.speech import router as speech_router
from exangent.config import ROOT, get_settings
from exangent.services.azure_preflight import readiness

SESSION_CLEANUP_INTERVAL_SECONDS = 60
logger = logging.getLogger(__name__)


async def _cleanup_expired_sessions(store: Store) -> None:
    while True:
        await asyncio.sleep(SESSION_CLEANUP_INTERVAL_SECONDS)
        try:
            await asyncio.to_thread(store.cleanup_expired)
        except Exception:
            logger.exception("Expired local session cleanup failed.")


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    store = getattr(application.state, "store", None)
    if store is None:
        local_dir = ROOT / ".local"
        store = Store(local_dir / "exangent.sqlite", local_dir / "uploads")
    store.cleanup_expired()
    application.state.store = store
    application.state.school_store = SchoolStore(store.db_path)
    cleanup_task = asyncio.create_task(_cleanup_expired_sessions(store))
    try:
        yield
    finally:
        cleanup_task.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup_task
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
        exploration_service = getattr(application.state, "exploration_service", None)
        researcher = getattr(exploration_service, "researcher", None)
        exploration_searcher = getattr(researcher, "web_searcher", None)
        close = getattr(exploration_searcher, "close", None)
        if callable(close):
            close()


app = FastAPI(title="Exchangent", version="0.1.0", lifespan=lifespan)
app.include_router(sessions_router)
app.include_router(speech_router)
app.include_router(documents_router)
app.include_router(advisor_router)
app.include_router(reference_router)
app.include_router(chat_router)
app.include_router(recommendations_router)
app.include_router(exploration_router)


@app.get("/api/health")
def health() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "process": {"status": "ok"},
        "azure": readiness(settings).to_dict(),
    }
