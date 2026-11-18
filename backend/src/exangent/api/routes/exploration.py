"""Session-scoped Step 4 school discovery and ranking endpoints."""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from exangent.adapters.school_store import SchoolStore
from exangent.adapters.store import Store
from exangent.api.routes.advisor import get_advisor_service
from exangent.api.routes.sessions import get_store
from exangent.services.advisor import AdvisorService
from exangent.services.answering import AnsweringError
from exangent.services.exploration import ExplorationError, ExplorationService
from exangent.services.school_answering import SchoolAnsweringService
from exangent.services.school_detail import SchoolDetailError, SchoolDetailService

router = APIRouter(prefix="/api/sessions/{session_id}/exploration", tags=["exploration"])


class WeightUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str
    expected_revision: int = Field(ge=0)
    weights: dict[str, StrictInt]

    @field_validator("weights")
    @classmethod
    def validate_weights(cls, value: dict[str, int]) -> dict[str, int]:
        if any(weight < 0 or weight > 5 for weight in value.values()):
            raise ValueError("preference weights must be integers between 0 and 5")
        return value


class SchoolQuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)

    @field_validator("question")
    @classmethod
    def reject_blank_question(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("question must not be blank")
        return value


class SchoolSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    selection_version: str
    expected_revision: int = Field(ge=0)
    school_ids: list[str] = Field(max_length=5)


class SchoolBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    selection_version: str


def get_exploration_service(
    request: Request,
    store: Annotated[Store, Depends(get_store)],
    advisor_service: Annotated[AdvisorService, Depends(get_advisor_service)],
) -> ExplorationService:
    service = getattr(request.app.state, "exploration_service", None)
    if service is not None and getattr(service, "store", None) is store:
        return service
    school_store = getattr(request.app.state, "school_store", None)
    if school_store is None or getattr(school_store, "db_path", None) != store.db_path:
        school_store = SchoolStore(store.db_path)
        request.app.state.school_store = school_store
    service = ExplorationService(store, school_store, advisor_service=advisor_service)
    request.app.state.exploration_service = service
    return service


def _raise_http(exc: ExplorationError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def get_school_detail_service(
    request: Request,
    store: Annotated[Store, Depends(get_store)],
    exploration: Annotated[ExplorationService, Depends(get_exploration_service)],
) -> SchoolDetailService:
    service = getattr(request.app.state, "school_detail_service", None)
    if (
        service is not None
        and getattr(service, "store", None) is store
        and getattr(service, "school_store", None) is exploration.school_store
    ):
        return service
    service = SchoolDetailService(
        store,
        exploration.school_store,
    )
    request.app.state.school_detail_service = service
    return service


def get_school_answering_service(
    store: Annotated[Store, Depends(get_store)],
    detail: Annotated[SchoolDetailService, Depends(get_school_detail_service)],
    request: Request,
) -> SchoolAnsweringService:
    service = getattr(request.app.state, "school_answering_service", None)
    if service is not None and getattr(service, "store", None) is store:
        return service
    service = SchoolAnsweringService(
        store,
        detail,
        answer_generator=getattr(request.app.state, "school_answer_generator", None),
        summary_provider=getattr(request.app.state, "public_page_summarizer", None),
    )
    request.app.state.school_answering_service = service
    return service


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def start_exploration(
    session_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    service: Annotated[ExplorationService, Depends(get_exploration_service)],
) -> dict:
    if (await request.body()).strip():
        raise HTTPException(
            status_code=422,
            detail="探索候選僅由 Step 2 已保存清單決定，不接受候選學校 ID。",
        )
    try:
        started = service.start(session_id)
    except ExplorationError as exc:
        _raise_http(exc)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc
    background_tasks.add_task(service.run_job, session_id, started["job_id"])
    return started


@router.post("/{job_id}/retry")
def retry_exploration(
    session_id: str,
    job_id: str,
    background_tasks: BackgroundTasks,
    service: Annotated[ExplorationService, Depends(get_exploration_service)],
) -> dict:
    try:
        started = service.retry(session_id, job_id)
    except ExplorationError as exc:
        _raise_http(exc)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc
    background_tasks.add_task(service.run_job, session_id, job_id)
    return started


@router.get("/ranking")
def get_exploration_ranking(
    session_id: str,
    service: Annotated[ExplorationService, Depends(get_exploration_service)],
) -> dict:
    try:
        return service.get_ranking(session_id)
    except ExplorationError as exc:
        _raise_http(exc)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc


@router.put("/weights")
def update_exploration_weights(
    session_id: str,
    body: WeightUpdateRequest,
    service: Annotated[ExplorationService, Depends(get_exploration_service)],
) -> dict:
    try:
        return service.update_weights(
            session_id,
            snapshot_id=body.snapshot_id,
            expected_revision=body.expected_revision,
            weights=body.weights,
        )
    except ExplorationError as exc:
        _raise_http(exc)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc


@router.get("/selection")
def get_school_selection(session_id: str,
                         service: Annotated[SchoolDetailService, Depends(get_school_detail_service)]) -> dict:
    try:
        return service.get_selection(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/selection")
def save_school_selection(session_id: str, body: SchoolSelectionRequest,
                          service: Annotated[SchoolDetailService, Depends(get_school_detail_service)]) -> dict:
    try:
        return service.save_selection(session_id, body.selection_version,
                                      body.expected_revision, body.school_ids)
    except SchoolDetailError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/research-batch", status_code=status.HTTP_202_ACCEPTED)
def start_school_research_batch(session_id: str, body: SchoolBatchRequest,
                                background_tasks: BackgroundTasks,
                                service: Annotated[SchoolDetailService, Depends(get_school_detail_service)]) -> dict:
    try:
        batch = service.start_batch(session_id, body.selection_version)
    except SchoolDetailError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    background_tasks.add_task(service.run_batch, session_id, batch["jobs"])
    return batch


@router.get("/comparison")
def get_school_comparison(session_id: str,
                          service: Annotated[SchoolDetailService, Depends(get_school_detail_service)]) -> dict:
    try:
        return service.get_comparison(session_id)
    except SchoolDetailError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc


@router.get("/{job_id}")
def get_exploration_progress(
    session_id: str,
    job_id: str,
    service: Annotated[ExplorationService, Depends(get_exploration_service)],
) -> dict:
    try:
        return service.get_job(session_id, job_id)
    except ExplorationError as exc:
        _raise_http(exc)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc


@router.post("/schools/{school_id}/research", status_code=status.HTTP_202_ACCEPTED)
def start_school_detail_research(
    session_id: str,
    school_id: str,
    background_tasks: BackgroundTasks,
    service: Annotated[SchoolDetailService, Depends(get_school_detail_service)],
) -> dict:
    try:
        job = service.start_research(session_id, school_id)
    except SchoolDetailError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    background_tasks.add_task(service.run_research, session_id, school_id, job["job_id"])
    return job


@router.get("/schools/{school_id}")
def get_school_detail(
    session_id: str,
    school_id: str,
    service: Annotated[SchoolDetailService, Depends(get_school_detail_service)],
) -> dict:
    try:
        return service.get_detail(session_id, school_id)
    except SchoolDetailError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/schools/{school_id}/questions")
def answer_school_question(
    session_id: str,
    school_id: str,
    body: SchoolQuestionRequest,
    service: Annotated[SchoolAnsweringService, Depends(get_school_answering_service)],
) -> dict:
    try:
        return service.answer(session_id, school_id, body.question)
    except AnsweringError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


@router.get("/schools/{school_id}/messages")
def get_school_messages(
    session_id: str, school_id: str,
    service: Annotated[SchoolAnsweringService, Depends(get_school_answering_service)],
) -> dict:
    try:
        return service.history(session_id, school_id)
    except AnsweringError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc


@router.post("/schools/{school_id}/messages")
def send_school_message(
    session_id: str, school_id: str, body: SchoolQuestionRequest,
    service: Annotated[SchoolAnsweringService, Depends(get_school_answering_service)],
) -> dict:
    try:
        return service.message(session_id, school_id, body.question)
    except AnsweringError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc
