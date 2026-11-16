"""Session-scoped, evidence-backed recommendation responses."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from exangent.adapters.store import Store
from exangent.api.routes.sessions import get_store
from exangent.domain import eligibility, geography
from exangent.domain.models import (
    AdvisorSlot,
    AdvisorState,
    Candidate,
    EligibilityResult,
    Evidence,
    MissingFieldPrompt,
    Requirement,
    RequirementCheck,
)
from exangent.domain.preference_signals import extract_preference_signals
from exangent.domain.ranking import (
    CandidateRankingEvidence,
    PreferenceMatch,
    RankedCandidate,
    RankingEvidenceSnapshot,
    rank_eligible,
)

router = APIRouter(
    prefix="/api/sessions/{session_id}/recommendations", tags=["recommendations"]
)


class RecommendationSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["home_pdf", "host_web", "geo_reference"]
    title: str
    excerpt: str
    page: int | None = None
    url: str | None = None
    fetched_at: str | None = None
    source_version: str | None = None
    source_sha256: str | None = None


class RecommendationMissingField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: AdvisorSlot
    candidate_id: str | None = None
    question: str
    reason: str
    requirement: Requirement | None = None
    citations: list[Evidence] = Field(default_factory=list)


class NeededEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    side: Literal["home", "host"]
    source_id: str
    status: Literal[
        "not_covered",
        "not_reviewed",
        "missing",
        "unapproved",
        "stale",
        "version_changed",
        "unreadable",
    ]
    message: str
    page_id: str | None = None
    url: str | None = None
    topic_class: Literal["general", "condition", "quota", "deadline"] | None = None
    fetched_at: datetime | None = None


class RecommendationCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    school: str
    program: str
    country: str
    status: Literal["eligible", "unknown", "ineligible"]
    rank: int | None = Field(default=None, ge=1)
    score: float | None = Field(default=None, ge=0, le=1)
    checks: list[RequirementCheck] = Field(default_factory=list)
    missing_fields: list[RecommendationMissingField] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    sources: list[RecommendationSource] = Field(default_factory=list)
    needed_evidence: list[NeededEvidence] = Field(default_factory=list)
    preference_matches: list[PreferenceMatch] = Field(default_factory=list)


class RecommendationWarning(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    candidate_ids: list[str] = Field(default_factory=list)


class RecommendationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    eligible: list[RecommendationCandidate] = Field(default_factory=list)
    unknown: list[RecommendationCandidate] = Field(default_factory=list)
    ineligible: list[RecommendationCandidate] = Field(default_factory=list)
    evaluated_at: datetime
    summary_revision: int = Field(ge=0)
    partial: bool = False
    warnings: list[RecommendationWarning] = Field(default_factory=list)


_GAP_MESSAGES = {
    "not_covered": "此來源尚未涵蓋目前要判斷的條件。",
    "not_reviewed": "此來源尚未完成檢視。",
    "missing": "缺少可用來源；需要讀取並核准主辦校官方資訊。",
    "unapproved": "來源尚未由本 session 核准。",
    "stale": "來源已過期；需要重新研究官方資訊。",
    "version_changed": "來源內容已更新；需要重新研究並核對新版本。",
    "unreadable": "來源目前沒有可讀取的內容。",
}


def _missing_field(prompt: MissingFieldPrompt) -> RecommendationMissingField:
    return RecommendationMissingField(
        field=prompt.field,
        candidate_id=prompt.candidate_id,
        question=prompt.question,
        reason=prompt.reason,
        requirement=prompt.requirement,
        citations=prompt.citations,
    )


def _follow_up_guidance(state: AdvisorState) -> list[RecommendationMissingField]:
    guidance = [_missing_field(prompt) for prompt in state.pending_prompts]
    if guidance:
        return guidance
    if state.pending_field is not None:
        return [
            RecommendationMissingField(
                field=state.pending_field,
                question=state.pending_question or "請補充目前缺少的資料。",
                reason="advisor_follow_up_pending",
            )
        ]
    return [
        RecommendationMissingField(
            field=field,
            question="請補充此欄位，或明確略過後查看仍為未知的結果。",
            reason="advisor_follow_up_pending",
        )
        for field in dict.fromkeys(state.unresolved)
        if field in AdvisorSlot.__args__
    ]


def _current_source_versions(context: dict, output: dict[str, str]) -> None:
    evidence_state = context["evidence_state"]
    for source in evidence_state.get("home_sources", []):
        source_id = source.get("source_id")
        version = source.get("content_hash")
        if source_id and version:
            output[source_id] = version
    for source in evidence_state.get("host_sources", []):
        source_id = source.get("source_id")
        version = source.get("content_hash")
        if source_id and version and source.get("current_version") is True:
            output[source_id] = version


def _candidate_ranking_evidence(
    candidate: Candidate,
    result: EligibilityResult,
    context: dict,
    summary_revision: int,
    preference_pages: list[dict] | None = None,
) -> CandidateRankingEvidence:
    home_source = next(
        (
            source
            for source in context["evidence_state"].get("home_sources", [])
            if source.get("document_id") == candidate.document_id
            and source.get("reviewed") is True
        ),
        None,
    )
    code = geography.resolve_country_code(candidate.country)
    country_evidence = None
    geo_signal = None
    if code and home_source:
        country_evidence = Evidence(
            kind="home_pdf",
            title=home_source.get("filename") or candidate.source_filename,
            excerpt=f"Reviewed partner row lists country: {candidate.country}.",
            page=candidate.source_page,
            observed_at=context["candidate"].get("document_created_at"),
            source_version=home_source.get("content_hash"),
            source_sha256=home_source.get("content_hash"),
        )
        geo_signal = geography.neighboring_countries(code)
    approved_preference_sources: dict[str, str] = {}
    preference_signals = []
    if home_source and home_source.get("content_hash"):
        source_id = home_source["source_id"]
        version = home_source["content_hash"]
        approved_preference_sources[source_id] = version
        for header, value in candidate.raw_cells.items():
            if not any(term in header.casefold() for term in (
                "housing", "dorm", "club", "societ", "sport", "shuttle",
                "metro", "rail", "bus", "transport", "住宿", "宿舍", "社團",
                "運動", "接駁", "交通", "捷運", "地鐵", "鐵路", "公車",
            )):
                continue
            citation = Evidence(
                kind="home_pdf", title=candidate.source_filename or candidate.document_id,
                excerpt="", page=candidate.source_page,
                observed_at=context["candidate"].get("document_created_at"),
                source_version=version, source_sha256=version,
            )
            preference_signals.extend(extract_preference_signals(
                candidate_id=candidate.id, source_id=source_id, evidence=citation,
                text=f"{header}: {value}",
            ))
    for page in preference_pages or []:
        source_id = f"host_web:{page['canonical_url']}"
        version = page["content_hash"]
        approved_preference_sources[source_id] = version
        citation = Evidence(
            kind="host_web", title=page["school_name"], excerpt="",
            url=page["canonical_url"], observed_at=page["fetched_at"],
            source_version=version, source_sha256=version,
        )
        preference_signals.extend(extract_preference_signals(
            candidate_id=candidate.id, source_id=source_id, evidence=citation,
            text=page["public_text"],
        ))
    return CandidateRankingEvidence(
        candidate_id=candidate.id,
        evaluated_summary_revision=summary_revision,
        eligibility=result,
        host_country_verified=bool(code and home_source),
        host_country_code=code if home_source else None,
        host_country_evidence=country_evidence,
        geo_signal=geo_signal,
        approved_preference_sources=approved_preference_sources,
        preference_signals=preference_signals,
    )


def _source_from_evidence(evidence: Evidence) -> RecommendationSource:
    return RecommendationSource(
        kind=evidence.kind,
        title=evidence.title,
        excerpt=evidence.excerpt,
        page=evidence.page,
        url=evidence.url,
        fetched_at=evidence.observed_at,
        source_version=evidence.source_version,
        source_sha256=evidence.source_sha256,
    )


def _sources_for_candidate(
    candidate: Candidate,
    result: EligibilityResult,
    ranking: RankedCandidate | None,
    context: dict,
) -> list[RecommendationSource]:
    citations = list(result.citations)
    if ranking is not None:
        citations.extend(
            citation for match in ranking.matches for citation in match.citations
        )
    home_source = next(
        (
            source
            for source in context["evidence_state"].get("home_sources", [])
            if source.get("document_id") == candidate.document_id
        ),
        None,
    )
    if home_source:
        citations.append(
            Evidence(
                kind="home_pdf",
                title=home_source.get("filename") or candidate.source_filename,
                excerpt="Reviewed partner-school program row.",
                page=candidate.source_page,
                observed_at=context["candidate"].get("document_created_at"),
                source_version=home_source.get("content_hash"),
                source_sha256=home_source.get("content_hash"),
            )
        )

    unique: dict[tuple[object, ...], RecommendationSource] = {}
    for citation in citations:
        if citation.kind == "host_web" and citation.url:
            matching_host = next(
                (
                    source
                    for source in context["evidence_state"].get("host_sources", [])
                    if source.get("canonical_url") == citation.url
                ),
                None,
            )
            if matching_host is not None:
                citation = citation.model_copy(
                    update={
                        "observed_at": citation.observed_at
                        or matching_host.get("fetched_at"),
                        "source_version": citation.source_version
                        or matching_host.get("content_hash"),
                        "source_sha256": citation.source_sha256
                        or matching_host.get("content_hash"),
                    }
                )
        source = _source_from_evidence(citation)
        key = (
            (source.kind, source.url)
            if source.kind == "host_web"
            else (
                source.kind,
                source.title,
                source.page,
                source.url,
                source.fetched_at,
                source.source_version,
            )
        )
        unique.setdefault(key, source)
    return list(unique.values())


def _flatten_checks(checks: list[RequirementCheck]) -> list[str]:
    reasons = []
    for check in checks:
        if check.status != "met":
            field = check.requirement.field or "requirement group"
            reasons.append(f"{field}: {check.reason}")
        reasons.extend(_flatten_checks(check.subchecks))
    return reasons


def _needed_evidence(result: EligibilityResult) -> list[NeededEvidence]:
    if result.coverage is None:
        return []
    return [
        NeededEvidence(
            side=source.side,
            source_id=source.source_id,
            status=source.status,
            message=_GAP_MESSAGES[source.status],
            page_id=source.page_id,
            url=source.url,
            topic_class=source.topic_class,
            fetched_at=source.fetched_at,
        )
        for source in result.coverage.sources
        if source.status != "covered"
    ]


def _recommendation_item(
    candidate: Candidate,
    result: EligibilityResult,
    context: dict,
    ranking: RankedCandidate | None = None,
) -> RecommendationCandidate:
    reasons = [*result.issues, *result.staleness_reasons]
    reasons.extend(conflict.reason for conflict in result.conflicts)
    reasons.extend(_flatten_checks(result.checks))
    if ranking is not None:
        reasons.extend(ranking.missing_data)
    if not reasons and result.status == "eligible":
        reasons.append("目前證據支持此候選資格，並依已確認偏好排序。")
    if not reasons and result.status != "eligible":
        reasons.append("目前資料不足，無法確認此候選資格。")
    return RecommendationCandidate(
        candidate_id=candidate.id,
        school=candidate.name,
        program=candidate.program,
        country=candidate.country,
        status=result.status,
        rank=ranking.rank if ranking is not None else None,
        score=ranking.score if ranking is not None else None,
        checks=result.checks,
        missing_fields=[_missing_field(prompt) for prompt in result.missing_fields],
        reasons=list(dict.fromkeys(reasons)),
        sources=_sources_for_candidate(candidate, result, ranking, context),
        needed_evidence=_needed_evidence(result),
        preference_matches=ranking.matches if ranking is not None else [],
    )


def _web_failure_warning(
    jobs: list[dict], summary_revision: int
) -> RecommendationWarning | None:
    current_jobs = [
        job for job in jobs if job.get("summary_revision") == summary_revision
    ]
    if not current_jobs:
        return None
    latest = current_jobs[-1]
    failed_ids = list(
        dict.fromkeys(
            outcome.get("candidate_id")
            for outcome in latest.get("outcomes", [])
            if outcome.get("status") in {"failed", "stale"}
            and isinstance(outcome.get("candidate_id"), str)
        )
    )
    if not failed_ids and latest.get("source_coverage", {}).get("failed", 0) == 0:
        return None
    return RecommendationWarning(
        code="web_evidence_unavailable",
        message=(
            "部分主辦校官方資料無法取得；只有仍有目前有效且核准來源的候選可列為 eligible，"
            "其他候選會保留為 unknown。"
        ),
        candidate_ids=failed_ids,
    )


@router.post("", response_model=RecommendationResponse)
def get_recommendations(
    session_id: str,
    store: Annotated[Store, Depends(get_store)],
) -> RecommendationResponse:
    try:
        state_data = store.get_advisor_state(session_id)
        if state_data is None:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "confirmed_summary_required",
                    "message": "請先確認申請者摘要。",
                },
            )
        state = AdvisorState.model_validate(state_data)
        if (
            state.confirmed_at is None
            or state.confirmed_facts is None
            or state.confirmed_preferences is None
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "confirmed_summary_required",
                    "message": "請先確認申請者摘要。",
                },
            )
        if state.phase == "follow_up" or state.pending_prompts:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "follow_up_required",
                    "message": "請先回答目前待補充的資格欄位。",
                    "missing_fields": [
                        item.model_dump(mode="json")
                        for item in _follow_up_guidance(state)
                    ],
                },
            )
        if state.research_status == "running" or state.phase == "research":
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "research_in_progress",
                    "message": "官方資料研究尚未完成。",
                },
            )
        if (
            state.phase != "ready"
            or state.research_status != "complete"
            or state.research_revision != state.summary_revision
            or state.pending_confirmation
            or state.confirmed_revision != state.summary_revision
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "research_not_current",
                    "message": "摘要或研究結果已變更，請先完成目前版本的官方資料研究。",
                    "summary_revision": state.summary_revision,
                    "research_revision": state.research_revision,
                },
            )

        reviewed_candidates = store.get_reviewed_candidates(session_id)
        if not reviewed_candidates:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "reviewed_candidate_list_required",
                    "message": "請先檢視並確認 PDF 中的合作校清單。",
                },
            )

        evaluated_at = datetime.now(UTC)
        evaluated: list[tuple[Candidate, EligibilityResult, dict]] = []
        candidate_evidence: list[CandidateRankingEvidence] = []
        current_source_versions: dict[str, str] = {}
        for row in reviewed_candidates:
            context = store.get_candidate_eligibility_context(
                session_id, row["id"], now=evaluated_at
            )
            candidate = Candidate.model_validate(context["candidate"])
            result = eligibility.evaluate(
                state.confirmed_facts,
                candidate,
                context["home_rules"],
                context["host_rules"],
                context["evidence_state"],
            )
            _current_source_versions(context, current_source_versions)
            preference_pages = store.get_usable_preference_pages(
                session_id, candidate.id, now=evaluated_at
            )
            evaluated.append((candidate, result, context))
            candidate_evidence.append(
                _candidate_ranking_evidence(
                    candidate, result, context, state.summary_revision, preference_pages
                )
            )

        ranking_snapshot = RankingEvidenceSnapshot(
            summary_revision=state.summary_revision,
            current_source_versions=current_source_versions,
            candidates=candidate_evidence,
        )
        ranked = rank_eligible(
            state.confirmed_facts,
            state.confirmed_preferences,
            [candidate for candidate, _, _ in evaluated],
            ranking_snapshot,
        )
        ranked_by_id = {item.candidate.id: item for item in ranked}

        response = RecommendationResponse(
            evaluated_at=evaluated_at,
            summary_revision=state.summary_revision,
        )
        for candidate, result, context in evaluated:
            ranking = ranked_by_id.get(candidate.id)
            item = _recommendation_item(candidate, result, context, ranking)
            if result.status == "eligible" and ranking is not None:
                response.eligible.append(item)
            elif result.status == "ineligible":
                response.ineligible.append(item)
            elif result.status == "unknown":
                response.unknown.append(item)
            else:
                # Eligibility may only enter the recommendation list when the
                # ranker confirms its revision and source versions are current.
                item.status = "unknown"
                item.reasons.append("排序所需的摘要或來源版本目前無法確認。")
                item.needed_evidence.extend(_needed_evidence(result))
                response.unknown.append(item)

        failed_web = _web_failure_warning(
            store.get_research_jobs(session_id), state.summary_revision
        )
        if failed_web is not None:
            response.warnings.append(failed_web)
        response.partial = bool(response.unknown or response.warnings)
        return response
    except KeyError as exc:
        if exc.args and exc.args[0] != "session not found":
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "recommendation_evidence_changed",
                    "message": "建立推薦快照時，候選或證據資料已變更，請重新取得清單。",
                },
            ) from exc
        raise HTTPException(
            status_code=404,
            detail={"code": "session_not_found", "message": str(exc)},
        ) from exc
