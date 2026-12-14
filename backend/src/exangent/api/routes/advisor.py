from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse

from exangent.adapters.azure.foundry_agent import FoundryAdvisorAgent
from exangent.adapters.azure.foundry_web import FoundryWebSearcher
from exangent.adapters.azure.language import AzureLanguageAnalyzer
from exangent.adapters.page_reader import OfficialPageReader
from exangent.adapters.store import Store
from exangent.api.routes.sessions import get_store
from exangent.config import ROOT
from exangent.domain.language_scores import map_language_test, validate_language_test
from exangent.domain.models import (
    AdvisorFactsPatchRequest,
    AdvisorSummaryRequest,
    AdvisorTurnRequest,
    AdvisorVersionRequest,
    CandidateSourceDecisionRequest,
    LanguageTest,
    PreferenceKey,
    ResearchRequest,
)
from exangent.services.advisor import AdvisorRequestError, AdvisorService
from exangent.services.web_research import WebResearchError, WebResearchService

router = APIRouter(prefix="/api/sessions/{session_id}/advisor", tags=["advisor"])
reference_router = APIRouter(prefix="/api/reference", tags=["reference"])


@reference_router.get("/language-comparison.pdf")
def language_comparison_pdf() -> FileResponse:
    return FileResponse(ROOT / "docs" / "2018language.pdf", media_type="application/pdf")


@router.post("/language-preview")
def preview_language_test(
    session_id: str,
    body: LanguageTest,
    store: Annotated[Store, Depends(get_store)],
) -> dict:
    if store.get_advisor_state(session_id) is None:
        raise HTTPException(status_code=404, detail="Session not found")
    try:
        test = validate_language_test(body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return map_language_test(test).model_dump()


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


@router.patch("/facts")
def patch_facts(
    session_id: str,
    body: AdvisorFactsPatchRequest,
    service: Annotated[AdvisorService, Depends(get_advisor_service)],
) -> dict:
    try:
        return service.patch_facts(session_id, body)
    except AdvisorRequestError as exc:
        _raise_http(exc)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc


@router.delete("/preferences/{key}")
def remove_preference_key(
    session_id: str,
    key: PreferenceKey,
    body: AdvisorVersionRequest,
    service: Annotated[AdvisorService, Depends(get_advisor_service)],
) -> dict:
    try:
        return service.remove_preference_key(session_id, key, body)
    except AdvisorRequestError as exc:
        _raise_http(exc)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc


@router.post("/preferences/pending/{item_id}/accept")
def accept_pending_preference(
    session_id: str, item_id: str, body: AdvisorVersionRequest,
    service: Annotated[AdvisorService, Depends(get_advisor_service)],
) -> dict:
    try:
        return service.change_preference_item(session_id, item_id, "accept_pending", body)
    except AdvisorRequestError as exc:
        _raise_http(exc)


@router.post("/preferences/pending/{item_id}/clarify")
def focus_pending_preference(
    session_id: str, item_id: str, body: AdvisorVersionRequest,
    service: Annotated[AdvisorService, Depends(get_advisor_service)],
) -> dict:
    try:
        return service.change_preference_item(session_id, item_id, "focus_pending", body)
    except AdvisorRequestError as exc:
        _raise_http(exc)


@router.delete("/preferences/pending/{item_id}")
def remove_pending_preference(
    session_id: str, item_id: str, body: AdvisorVersionRequest,
    service: Annotated[AdvisorService, Depends(get_advisor_service)],
) -> dict:
    try:
        return service.change_preference_item(session_id, item_id, "remove_pending", body)
    except AdvisorRequestError as exc:
        _raise_http(exc)


@router.delete("/preferences/items/{item_id}")
def remove_preference_item(
    session_id: str, item_id: str, body: AdvisorVersionRequest,
    service: Annotated[AdvisorService, Depends(get_advisor_service)],
) -> dict:
    try:
        return service.change_preference_item(session_id, item_id, "remove_factor", body)
    except AdvisorRequestError as exc:
        _raise_http(exc)


@router.post("/turns/abandon")
def abandon_pending_turn(
    session_id: str,
    body: AdvisorVersionRequest,
    service: Annotated[AdvisorService, Depends(get_advisor_service)],
) -> dict:
    try:
        return service.abandon_pending_turn(session_id, body)
    except AdvisorRequestError as exc:
        _raise_http(exc)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc


@router.post("/continue")
def continue_interview(
    session_id: str,
    service: Annotated[AdvisorService, Depends(get_advisor_service)],
) -> dict:
    try:
        return service.continue_interview(session_id)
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
