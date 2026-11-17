import hashlib
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from exangent import config
from exangent.adapters.azure import document_intelligence
from exangent.adapters.azure.document_intelligence import (
    DocumentIntelligenceError,
    as_analyzed_document,
)
from exangent.adapters.store import DocumentQuotaError, Store
from exangent.api.routes.sessions import get_store
from exangent.domain.document_scope import (
    is_candidate_row_requirement,
    is_school_catalog,
)
from exangent.domain.models import (
    Candidate,
    DocumentReviewRequest,
    Evidence,
    Requirement,
)
from exangent.services.azure_preflight import readiness
from exangent.services.document_ingestion import (
    MAX_PDF_SIZE_BYTES,
    PdfValidationError,
    RuleDraftingError,
    auto_classify_home_requirement,
    draft_rules,
    normalize_candidates,
    requirement_value_is_supported,
    validate_pdf,
)

router = APIRouter(prefix="/api/sessions", tags=["documents"])
MAX_DOCUMENTS_PER_SESSION = 5
MAX_PAGES_PER_SESSION = 50
logger = logging.getLogger(__name__)


def _raise_validation_error(error: PdfValidationError) -> None:
    raise HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "message": str(error)},
    ) from error


def _upload_response(store: Store, session_id: str, document: dict) -> dict[str, object]:
    candidates = store.get_candidates(session_id, document_id=document["id"])
    return {
        "document_id": document["id"],
        "filename": document["filename"],
        "page_count": document["page_count"],
        "status": document["analysis_status"],
        "candidates": candidates,
        "review_issues": document["review_issues"],
        "home_requirements": document["home_requirements"],
        "rule_drafting_status": document["rule_drafting_status"],
        "review_revision": document["review_revision"],
    }


def _attach_requirement_drafts(
    candidates: list[Candidate], drafts: list[Requirement]
) -> list[Requirement]:
    home_requirements = []
    for draft in drafts:
        matching_candidates = [
            candidate
            for candidate in candidates
            if is_candidate_row_requirement(draft, [candidate])
        ]
        if not matching_candidates:
            home_requirements.append(draft)
            continue
        for candidate in matching_candidates:
            evidence = draft.evidence.model_copy(
                update={"page": candidate.source_page}
            )
            candidate.requirements.append(draft.model_copy(update={"evidence": evidence}))
    return home_requirements


def _review_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message},
    )


def _validate_review_requirement(
    requirement: Requirement,
    *,
    document: dict,
    source_text: str,
    candidate_source: str | None = None,
    candidate_source_page: int | None = None,
) -> None:
    evidence = requirement.evidence
    if (
        requirement.side != "home"
        or evidence.kind != "home_pdf"
        or evidence.title != document["filename"]
        or evidence.url is not None
        or not evidence.excerpt
    ):
        raise _review_error(
            422,
            "invalid_requirement_evidence",
            "Requirements must cite an exact excerpt from this home-university PDF.",
        )
    original_text = candidate_source if candidate_source is not None else source_text
    if evidence.excerpt not in original_text:
        raise _review_error(
            422,
            "uncited_requirement",
            "The requirement excerpt is not present in its source text.",
        )
    if evidence.page is not None and not 1 <= evidence.page <= document["page_count"]:
        raise _review_error(
            422,
            "invalid_requirement_page",
            "The cited PDF page is outside this document.",
        )
    if candidate_source is not None and evidence.page != candidate_source_page:
        raise _review_error(
            422,
            "candidate_requirement_page_mismatch",
            "A school-specific requirement must cite that candidate's source page.",
        )
    if not requirement_value_is_supported(requirement, evidence.excerpt):
        raise _review_error(
            422,
            "unsupported_requirement_value",
            "The typed requirement value is not supported by its cited excerpt.",
        )


@router.post("/{session_id}/documents", status_code=status.HTTP_201_CREATED)
async def upload_document(
    session_id: str,
    store: Annotated[Store, Depends(get_store)],
    file: Annotated[UploadFile, File()],
) -> dict[str, object]:
    try:
        existing_documents = store.get_documents(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc

    content = await file.read(MAX_PDF_SIZE_BYTES + 1)
    digest = hashlib.sha256(content).hexdigest()
    duplicate = next(
        (document for document in existing_documents if document["sha256"] == digest),
        None,
    )
    existing_pages = 0 if duplicate else sum(doc["page_count"] for doc in existing_documents)
    try:
        pdf_info = validate_pdf(content, file.filename or "", existing_pages)
    except PdfValidationError as exc:
        _raise_validation_error(exc)

    if any(document["page_count"] <= 0 for document in existing_documents):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "existing_document_page_count_unknown",
                "message": (
                    "An existing document has no known page count. Reconcile it before "
                    "uploading more PDFs."
                ),
            },
        )

    if duplicate is None and len(existing_documents) >= MAX_DOCUMENTS_PER_SESSION:
        raise HTTPException(
            status_code=413,
            detail={
                "code": "document_limit_exceeded",
                "message": "A session may contain at most five PDFs.",
            },
        )

    settings = config.get_settings()
    should_analyze = settings.azure_enabled and (
        duplicate is None
        or duplicate["analysis_status"] in {"awaiting_analysis", "analysis_failed"}
    )
    if should_analyze:
        missing = readiness(settings).capabilities["document_intelligence_layout"].missing
        if missing:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "azure_document_intelligence_not_configured",
                    "message": "Document analysis is enabled but its Azure settings are incomplete.",
                    "missing": list(missing),
                },
            )

    if duplicate:
        document = duplicate
    else:
        try:
            document = store.add_document(
                session_id,
                pdf_info.filename,
                content,
                page_count=pdf_info.page_count,
                max_documents=MAX_DOCUMENTS_PER_SESSION,
                max_pages=MAX_PAGES_PER_SESSION,
            )
        except DocumentQuotaError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc

    if should_analyze and store.claim_document_analysis(session_id, document["id"]):
        try:
            analysis_result = await run_in_threadpool(
                document_intelligence.analyze_pdf,
                content,
            )
        except DocumentIntelligenceError as exc:
            store.set_document_analysis(
                session_id,
                document["id"],
                "analysis_failed",
                [exc.code],
            )
            raise HTTPException(
                status_code=exc.status_code,
                detail={
                    "code": exc.code,
                    "message": str(exc),
                    "document_id": document["id"],
                },
            ) from exc
        except Exception as exc:
            logger.exception("Document Intelligence analysis failed unexpectedly.")
            store.set_document_analysis(
                session_id,
                document["id"],
                "analysis_failed",
                ["document_analysis_failed"],
            )
            raise HTTPException(
                status_code=502,
                detail={
                    "code": "document_analysis_failed",
                    "message": "Document analysis failed; retry the upload.",
                    "document_id": document["id"],
                },
            ) from exc

        try:
            analysis = as_analyzed_document(analysis_result)
            candidates = normalize_candidates(analysis, document["id"], document["filename"])
            review_issues = []
            if not analysis.tables:
                review_issues.append("No table was detected; inspect the uploaded PDF manually.")
            elif not candidates:
                review_issues.append(
                    "No table rows could be safely mapped; inspect the source PDF manually."
                )
            for candidate in candidates:
                review_issues.extend(
                    f"{candidate.id}: {issue}" for issue in candidate.review_issues
                )
            home_requirements = []
            rule_drafting_status = "disabled"
            if is_school_catalog(candidates, filename=document["filename"], extracted_text=analysis.markdown_content):
                rule_drafting_status = "not_applicable"
            elif settings.azure_enabled:
                capability = readiness(settings).capabilities[
                    "azure_openai_chat_structured_outputs"
                ]
                if not capability.configured:
                    rule_drafting_status = "unavailable"
                elif not analysis.markdown_content.strip():
                    rule_drafting_status = "source_text_unavailable"
                else:
                    rule_evidence = Evidence(
                        kind="home_pdf",
                        title=document["filename"],
                        excerpt=analysis.markdown_content,
                    )
                    try:
                        proposed_rules = await run_in_threadpool(
                            draft_rules,
                            analysis.markdown_content,
                            rule_evidence,
                        )
                        home_requirements = [
                            auto_classify_home_requirement(rule)
                            for rule in _attach_requirement_drafts(candidates, proposed_rules)
                        ]
                        rule_drafting_status = "drafted"
                    except RuleDraftingError:
                        logger.warning(
                            "Eligibility rule drafting failed for document %s.",
                            document["id"],
                        )
                        rule_drafting_status = "failed"
                        review_issues.append(
                            "Eligibility requirements need manual review or entry."
                        )
            analysis_status = "needs_manual_review" if review_issues else "review_required"
        except Exception as exc:
            logger.exception("Document Intelligence returned an invalid analysis result.")
            store.set_document_analysis(
                session_id,
                document["id"],
                "analysis_failed",
                ["document_analysis_result_invalid"],
            )
            raise HTTPException(
                status_code=502,
                detail={
                    "code": "document_analysis_result_invalid",
                    "message": "Document analysis returned data that could not be processed.",
                    "document_id": document["id"],
                },
            ) from exc

        try:
            store.save_candidates(
                session_id,
                document["id"],
                [candidate.model_dump(mode="json") for candidate in candidates],
            )
            store.set_document_analysis(
                session_id,
                document["id"],
                analysis_status,
                review_issues,
                extracted_text=analysis.markdown_content,
                home_requirements=[
                    requirement.model_dump(mode="json")
                    for requirement in home_requirements
                ],
                rule_drafting_status=rule_drafting_status,
            )
        except Exception as exc:
            logger.exception("Could not persist Document Intelligence analysis results.")
            store.set_document_analysis(
                session_id,
                document["id"],
                "analysis_failed",
                ["document_analysis_persistence_failed"],
            )
            raise HTTPException(
                status_code=500,
                detail={
                    "code": "document_analysis_persistence_failed",
                    "message": "The analyzed document could not be saved; retry the upload.",
                    "document_id": document["id"],
                },
            ) from exc

    current_document = next(
        item for item in store.get_documents(session_id) if item["id"] == document["id"]
    )
    return _upload_response(store, session_id, current_document)


@router.get("/{session_id}/documents")
def list_documents(
    session_id: str,
    store: Annotated[Store, Depends(get_store)],
) -> list[dict[str, object]]:
    try:
        documents = store.get_documents(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc
    return [_upload_response(store, session_id, document) for document in documents]


@router.put("/{session_id}/documents/{document_id}/review")
def review_document(
    session_id: str,
    document_id: str,
    review: DocumentReviewRequest,
    store: Annotated[Store, Depends(get_store)],
) -> dict[str, object]:
    try:
        document = next(
            item for item in store.get_documents(session_id) if item["id"] == document_id
        )
        existing_candidates = store.get_candidates(session_id, document_id=document_id)
        source_text = store.get_document_text(session_id, document_id)
    except KeyError as exc:
        code = "session_not_found" if "session" in str(exc).casefold() else "document_not_found"
        raise _review_error(404, code, str(exc)) from exc
    except StopIteration as exc:
        raise _review_error(404, "document_not_found", "Document not found.") from exc

    if document["analysis_status"] not in {
        "review_required",
        "needs_manual_review",
        "reviewed",
    }:
        raise _review_error(
            409,
            "document_not_ready_to_review",
            "Finish document analysis before submitting a review.",
        )

    existing_by_id = {candidate["id"]: candidate for candidate in existing_candidates}
    requested_ids = [candidate.id for candidate in review.candidates]
    if len(requested_ids) != len(set(requested_ids)):
        raise _review_error(422, "duplicate_candidate_id", "Candidate IDs must be unique.")
    unknown_ids = set(requested_ids) - existing_by_id.keys()
    if unknown_ids:
        raise _review_error(
            422,
            "unknown_candidate_id",
            "A review cannot add a school that was not extracted from this PDF.",
        )

    confirmed_candidates: list[dict] = []
    review_issues = []
    for entry in review.candidates:
        original = Candidate.model_validate(existing_by_id[entry.id])
        if entry.source_page is not None and not 1 <= entry.source_page <= document["page_count"]:
            raise _review_error(
                422,
                "invalid_candidate_page",
                "The candidate source page is outside this document.",
            )
        if entry.confirmed and (not entry.name.strip() or entry.source_page is None):
            raise _review_error(
                422,
                "candidate_source_required",
                "Confirm a school only after its name and PDF page are identified.",
            )

        corrected_source = " ".join(original.raw_cells.values())
        for requirement in entry.requirements:
            _validate_review_requirement(
                requirement,
                document=document,
                source_text=source_text,
                candidate_source=corrected_source,
                candidate_source_page=entry.source_page,
            )

        updated = original.model_copy(
            update={
                "name": entry.name.strip(),
                "source_page": entry.source_page,
                "country": entry.country.strip(),
                "program": entry.program.strip(),
                "quota": entry.quota.strip(),
                "language_text": entry.language_text.strip(),
                "notes_text": entry.notes_text.strip(),
                "home_reviewed": entry.confirmed,
                "host_verified": False,
                # Keep the hyperlink extracted from this candidate's PDF row. It
                # is immutable review provenance; approval still checks that the
                # fetched page has this exact canonical URL.
                "official_url": original.official_url,
                "review_issues": [] if entry.confirmed else original.review_issues,
                "requirements": entry.requirements,
            }
        )
        if not entry.confirmed:
            review_issues.append(f"{entry.id} remains unconfirmed.")
        confirmed_candidates.append(updated.model_dump(mode="json"))

    home_requirements = []
    if not is_school_catalog(review.candidates, filename=document["filename"], extracted_text=source_text):
        for requirement in review.home_requirements:
            if is_candidate_row_requirement(requirement, review.candidates):
                continue
            _validate_review_requirement(
                requirement,
                document=document,
                source_text=source_text,
            )
            home_requirements.append(
                auto_classify_home_requirement(requirement).model_dump(mode="json")
            )

    try:
        revision = store.save_document_review(
            session_id,
            document_id,
            confirmed_candidates,
            home_requirements,
            review_issues,
        )
    except KeyError as exc:
        raise _review_error(404, "document_not_found", "Document not found.") from exc

    updated_document = next(
        item for item in store.get_documents(session_id) if item["id"] == document_id
    )
    response = _upload_response(store, session_id, updated_document)
    response["review_revision"] = revision
    return response


@router.get("/{session_id}/documents/{document_id}/file")
def get_document_file(
    session_id: str,
    document_id: str,
    store: Annotated[Store, Depends(get_store)],
) -> FileResponse:
    try:
        path = store.document_path(session_id, document_id)
        document = next(
            item for item in store.get_documents(session_id) if item["id"] == document_id
        )
    except (KeyError, StopIteration) as exc:
        raise HTTPException(status_code=404, detail="document not found") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="document file not found")
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=document["filename"],
        content_disposition_type="inline",
    )
