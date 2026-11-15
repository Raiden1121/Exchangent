"""Evidence-grounded question endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from exangent.adapters.azure.language import AzureLanguageAnalyzer
from exangent.adapters.store import Store
from exangent.api.routes.sessions import get_store
from exangent.domain.models import QuestionRequest
from exangent.services.answering import AnsweringError, AnsweringService

router = APIRouter(prefix="/api/sessions/{session_id}", tags=["questions"])


def get_answering_service(
    request: Request, store: Annotated[Store, Depends(get_store)]
) -> AnsweringService:
    service = getattr(request.app.state, "chat_answer_service", None)
    if service is None or getattr(service, "store", None) is not store:
        summary_provider = getattr(request.app.state, "public_page_summarizer", None)
        if summary_provider is None:
            summary_provider = AzureLanguageAnalyzer()
        service = AnsweringService(
            store,
            summary_provider=summary_provider,
        )
        request.app.state.chat_answer_service = service
    return service


@router.post("/questions")
def answer_question(
    session_id: str,
    body: QuestionRequest,
    service: Annotated[AnsweringService, Depends(get_answering_service)],
) -> dict:
    try:
        return service.answer(session_id, body.question, body.candidate_id)
    except AnsweringError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
