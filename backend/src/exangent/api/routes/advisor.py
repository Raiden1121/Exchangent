from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status

from exangent.adapters.azure.foundry_agent import FoundryAdvisorAgent
from exangent.adapters.azure.foundry_web import FoundryWebSearcher
from exangent.adapters.azure.language import AzureLanguageAnalyzer
from exangent.adapters.page_reader import OfficialPageReader
from exangent.adapters.store import Store
from exangent.api.routes.sessions import get_store
from exangent.domain.models import (
    AdvisorSummaryRequest,
    AdvisorTurnRequest,
    CandidateSourceDecisionRequest,
    ResearchRequest,
)
from exangent.services.advisor import AdvisorRequestError, AdvisorService
from exangent.services.web_research import WebResearchError, WebResearchService

router = APIRouter(prefix="/api/sessions/{session_id}/advisor", tags=["advisor"])


def get_advisor_service(request: Request, store: Annotated[Store, Depends(get_store)]) -> AdvisorService:
    service = getattr(request.app.state, "advisor_service", None)
    if service is not None:
        return service
    language_analyzer = getattr(request.app.state, "advisor_language_analyzer", None)
    foundry_agent = getattr(request.app.state, "advisor_foundry_agent", None)
    service = AdvisorService(
        store,
        language_analyzer or AzureLanguageAnalyzer(),
        foundry_agent or FoundryAdvisorAgent(),
        max_turns=getattr(request.app.state, "advisor_max_turns", 20),
        max_tool_calls=getattr(request.app.state, "advisor_max_tool_calls", 1),
    )
    request.app.state.advisor_service = service
    return service


def _raise_http(exc: AdvisorRequestError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": str(exc)},
    ) from exc


def get_web_research_service(
    request: Request, store: Annotated[Store, Depends(get_store)]
) -> WebResearchService:
    service = getattr(request.app.state, "web_research_service", None)
    if service is None or getattr(service, "store", None) is not store:
        service = WebResearchService(store, FoundryWebSearcher(), OfficialPageReader())
        request.app.state.web_research_service = service
    return service


def _raise_research_http(exc: WebResearchError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": str(exc)},
    ) from exc


@router.post("/turns")
def submit_turn(
    session_id: str,
    body: AdvisorTurnRequest,
    service: Annotated[AdvisorService, Depends(get_advisor_service)],
) -> dict:
    try:
        return service.turn(session_id, body)
    except AdvisorRequestError as exc:
        _raise_http(exc)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc


@router.put("/summary")
def confirm_summary(
    session_id: str,
    body: AdvisorSummaryRequest,
    service: Annotated[AdvisorService, Depends(get_advisor_service)],
) -> dict:
    try:
        return service.confirm_summary(session_id, body)
    except AdvisorRequestError as exc:
        _raise_http(exc)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc


@router.post("/research", status_code=status.HTTP_202_ACCEPTED)
def start_research(
    session_id: str,
    body: ResearchRequest,
    background_tasks: BackgroundTasks,
    service: Annotated[WebResearchService, Depends(get_web_research_service)],
) -> dict:
    try:
        result = service.start(session_id, body)
        if result.get("status") == "narrowing_required":
            # FastAPI's route status is otherwise 202 for both outcomes.
            from fastapi.responses import JSONResponse

            return JSONResponse(status_code=200, content=result)
        background_tasks.add_task(service.run_job, session_id, result["job_id"])
        return {"job_id": result["job_id"], "status": result["status"]}
    except WebResearchError as exc:
        _raise_research_http(exc)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc


@router.get("/research/{job_id}")
def get_research_job(
    session_id: str,
    job_id: str,
    service: Annotated[WebResearchService, Depends(get_web_research_service)],
) -> dict:
    try:
        return service.get_job(session_id, job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc


@router.put("/sources/{candidate_id}")
def decide_candidate_source(
    session_id: str,
    candidate_id: str,
    body: CandidateSourceDecisionRequest,
    service: Annotated[WebResearchService, Depends(get_web_research_service)],
) -> dict:
    try:
        return service.decide_source(session_id, candidate_id, body.canonical_url, body.decision)
    except WebResearchError as exc:
        _raise_research_http(exc)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc
