import hashlib
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pypdf.errors import PdfReadError
from pydantic import BaseModel, Field

from exangent import config
from exangent.adapters.azure import document_intelligence
from exangent.adapters.azure.document_intelligence import (
    AnalyzedDocument,
    DocumentIntelligenceError,
    as_analyzed_document,
)
from exangent.adapters.store import DocumentQuotaError, Store
from exangent.api.routes.sessions import get_store
from exangent.domain.document_classification import classify_document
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
from exangent.services.home_document_rules import draft_home_sections, pdf_page_sections

router = APIRouter(prefix="/api/sessions", tags=["documents"])
MAX_DOCUMENTS_PER_SESSION = 5
MAX_PAGES_PER_SESSION = 50
logger = logging.getLogger(__name__)


class SchoolDocumentLink(BaseModel):
    school_id: str
    first_page: int = Field(ge=1)
    last_page: int = Field(ge=1)


class SchoolDocumentLinksRequest(BaseModel):
    expected_review_revision: int = Field(ge=0)
    links: list[SchoolDocumentLink]


class ClassificationRequest(BaseModel):
    document_type: str
    expected_review_revision: int = Field(ge=0)


class ReprocessRequest(BaseModel):
    expected_review_revision: int = Field(ge=0)


def _raise_validation_error(error: PdfValidationError) -> None:
    raise HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "message": str(error)},
    ) from error


def _upload_response(store: Store, session_id: str, document: dict) -> dict[str, object]:
    candidates = store.get_candidates(session_id, document_id=document["id"])
    typed_home_rules = [
        rule for rule in document["home_requirements"]
        if rule.get("home_rule_classification") == "eligibility"
        and rule.get("home_rule_classification_confirmed") is True
    ]
    home_notice_state = (
        "missing" if document["document_type"] != "home_rules"
        else "review_ready" if document["analysis_status"] == "reviewed" and typed_home_rules
        else "uploaded_insufficient"
    )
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
        "document_type": document["document_type"],
        "classification_reason": document["classification_reason"],
        "table_roles": document["table_roles"],
        "candidate_count": len(candidates),
        "home_notice_state": home_notice_state,
        "school_links": store.get_document_school_links(session_id, document["id"]),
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
    pdf_page_texts: dict[int, str] | None = None,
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
    exact_pdf_page = (
        pdf_page_texts.get(evidence.page, "")
        if candidate_source is None and pdf_page_texts is not None and evidence.page is not None
        else ""
    )
    if evidence.excerpt not in original_text and evidence.excerpt not in exact_pdf_page:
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
            classification = classify_document(analysis, document["filename"])
            allowed_tables = {
                index for index, role in enumerate(classification.table_roles)
                if role == "school_catalog"
            }
            candidates = normalize_candidates(
                analysis, document["id"], document["filename"],
                allowed_table_indexes=allowed_tables,
            )
            review_issues = []
            if not analysis.tables:
                review_issues.append("No table was detected; inspect the uploaded PDF manually.")
            elif classification.document_type == "school_catalog" and not candidates:
                review_issues.append(
                    "No table rows could be safely mapped; inspect the source PDF manually."
                )
            for candidate in candidates:
                review_issues.extend(
                    f"{candidate.id}: {issue}" for issue in candidate.review_issues
                )
            home_requirements = []
            if classification.document_type == "home_rules":
                page_drafts = draft_home_sections(
                    pdf_page_sections(content), document["filename"]
                )
                home_requirements.extend(page_drafts.requirements)
            rule_drafting_status = "disabled"
            if classification.document_type == "school_catalog":
                rule_drafting_status = "not_applicable"
            elif classification.document_type == "home_rules" and settings.azure_enabled:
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
                        home_requirements.extend(
                            auto_classify_home_requirement(rule)
                            for rule in _attach_requirement_drafts(candidates, proposed_rules)
                        )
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
                document_type=classification.document_type,
                classification_reason=classification.reason,
                table_roles=classification.table_roles,
                layout_snapshot=analysis.model_dump(mode="json"),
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


@router.put("/{session_id}/documents/{document_id}/school-links")
def link_school_material(
    session_id: str,
    document_id: str,
    request: SchoolDocumentLinksRequest,
    store: Annotated[Store, Depends(get_store)],
) -> dict[str, object]:
    links = [link.model_dump() for link in request.links]
    try:
        revision = store.save_school_document_links(
            session_id, document_id, request.expected_review_revision, links,
        )
    except KeyError as exc:
        raise _review_error(404, "document_not_found", str(exc)) from exc
    except ValueError as exc:
        raise _review_error(422, "invalid_school_link", str(exc)) from exc
    except RuntimeError as exc:
        raise _review_error(409, "review_revision_conflict", str(exc)) from exc
    return {"review_revision": revision, "links": links}


@router.put("/{session_id}/documents/{document_id}/classification")
def classify_uploaded_document(
    session_id: str, document_id: str, request: ClassificationRequest,
    store: Annotated[Store, Depends(get_store)],
) -> dict[str, object]:
    try:
        revision = store.update_document_classification(
            session_id, document_id, request.document_type, request.expected_review_revision,
        )
        document = next(item for item in store.get_documents(session_id) if item["id"] == document_id)
    except (KeyError, StopIteration) as exc:
        raise _review_error(404, "document_not_found", str(exc)) from exc
    except ValueError as exc:
        raise _review_error(422, "invalid_document_type", str(exc)) from exc
    except RuntimeError as exc:
        raise _review_error(409, "review_revision_conflict", str(exc)) from exc
    return {**_upload_response(store, session_id, document), "review_revision": revision}


@router.post("/{session_id}/documents/{document_id}/reprocess")
async def reprocess_uploaded_document(
    session_id: str, document_id: str, request: ReprocessRequest,
    store: Annotated[Store, Depends(get_store)],
) -> dict[str, object]:
    try:
        document = next(item for item in store.get_documents(session_id) if item["id"] == document_id)
    except (KeyError, StopIteration) as exc:
        raise _review_error(404, "document_not_found", str(exc)) from exc
    key = hashlib.sha256(
        f"{document['sha256']}:layout-v2:{document['document_type']}:"
        f"{request.expected_review_revision}".encode()
    ).hexdigest()
    if (document["review_revision"] != request.expected_review_revision
        and document["last_reprocess_key"] != key):
        raise _review_error(409, "review_revision_conflict", "文件版本已變更，請重新載入。")
    snapshot = document["layout_snapshot"]
    analysis_source = "saved_layout" if snapshot else "azure_reanalysis"
    if not snapshot:
        settings = config.get_settings()
        if not settings.azure_enabled or readiness(settings).capabilities["document_intelligence_layout"].missing:
            raise _review_error(
                409, "layout_snapshot_missing",
                "This older document has no saved layout; Azure Document Intelligence is required to re-analyze it.",
            )
        try:
            analyzed = await run_in_threadpool(
                document_intelligence.analyze_pdf,
                store.document_path(session_id, document_id).read_bytes(),
            )
            snapshot = as_analyzed_document(analyzed).model_dump(mode="json")
            store.set_document_analysis(
                session_id, document_id, document["analysis_status"], document["review_issues"],
                layout_snapshot=snapshot,
            )
        except DocumentIntelligenceError as exc:
            raise _review_error(exc.status_code, exc.code, str(exc)) from exc
    analysis = (
        AnalyzedDocument.model_validate(snapshot) if "markdown_content" in snapshot
        else as_analyzed_document(snapshot)
    )
    classification = classify_document(analysis, document["filename"])
    table_roles = classification.table_roles
    allowed = {
        index for index, role in enumerate(table_roles)
        if role == "school_catalog"
    } if document["document_type"] in {"home_rules", "school_catalog"} else set()
    candidates = normalize_candidates(
        analysis, document_id, document["filename"], allowed_table_indexes=allowed,
    )
    page_sections = (
        pdf_page_sections(store.document_path(session_id, document_id).read_bytes())
        if document["document_type"] == "home_rules" else []
    )
    home_requirements = (
        [rule.model_dump(mode="json") for rule in draft_home_sections(page_sections, document["filename"]).requirements]
        if page_sections else None
    )
    coverage = (draft_home_sections(page_sections, document["filename"]).coverage
                if page_sections else None)
    try:
        result = store.reprocess_document_candidates(
            session_id, document_id, request.expected_review_revision,
            [candidate.model_dump(mode="json") for candidate in candidates], key, table_roles,
            home_requirements=home_requirements,
            extracted_text="\n\n".join(section.exact_text for section in page_sections) if page_sections else None,
            rule_coverage=coverage, analysis_source=analysis_source,
        )
    except RuntimeError as exc:
        raise _review_error(409, "review_revision_conflict", str(exc)) from exc
    return {**result, "document_type": document["document_type"], "table_roles": table_roles,
            }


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
    has_home_rule_scope = document["document_type"] == "home_rules" or (
        document["document_type"] == "other"
        and not is_school_catalog(
            review.candidates, filename=document["filename"], extracted_text=source_text,
        )
    )
    if has_home_rule_scope:
        try:
            pdf_page_texts = {
                section.page: section.exact_text
                for section in pdf_page_sections(store.document_path(session_id, document_id).read_bytes())
            }
        except (PdfReadError, OSError):
            pdf_page_texts = {}
        for requirement in review.home_requirements:
            if is_candidate_row_requirement(requirement, review.candidates):
                continue
            _validate_review_requirement(
                requirement,
                document=document,
                source_text=source_text,
                pdf_page_texts=pdf_page_texts,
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
