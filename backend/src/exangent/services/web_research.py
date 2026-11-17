"""Bounded public-school research with private candidate approval boundaries."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from exangent.adapters.azure.foundry_web import FoundryWebSearchUnavailable
from exangent.adapters.page_reader import PageReadError
from exangent.adapters.store import AdvisorConcurrencyError, ResearchJobConflict, Store
from exangent.domain.eligibility import evaluate
from exangent.domain.models import (
    AdvisorState,
    Evidence,
    MissingFieldPrompt,
    ResearchRequest,
)
from exangent.domain.source_trust import host_page_relevant, is_usable_host_url
from exangent.domain.sources import (
    PAGE_TOPIC_CLASSES,
    SharedOfficialPage,
    canonicalize_https_url,
)

MAX_RESEARCH_CANDIDATES = 20
MAX_SEARCH_LEADS_PER_CANDIDATE = 5
GENERIC_TOPIC_BY_PREFERENCE = {
    "destination": "exchange location",
    "regional_travel": "nearby travel options",
    "budget": "student living costs",
    "course_interest": "course catalog",
    "lifestyle": "student life",
    "transport": "local transportation",
}


class WebResearchError(Exception):
    def __init__(self, code: str, message: str, status_code: int):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class WebResearchService:
    def __init__(self, store: Store, searcher: Any, page_reader: Any, *, now=None) -> None:
        self.store = store
        self.searcher = searcher
        self.page_reader = page_reader
        self.now = now or (lambda: datetime.now(UTC))

    @staticmethod
    def _state_matches_job(state_data: dict | None, job: dict) -> bool:
        if state_data is None:
            return False
        return bool(
            state_data.get("summary_revision") == job.get("summary_revision")
            and state_data.get("confirmed_revision") == job.get("summary_revision")
            and state_data.get("confirmed_at")
            and state_data.get("confirmed_facts") is not None
            and state_data.get("confirmed_preferences") is not None
            and not state_data.get("pending_confirmation")
            and state_data.get("phase") == "research"
            and state_data.get("research_status") == "running"
        )

    def _mark_job_stale(self, session_id: str, job_id: str) -> dict:
        return self.store.update_research_job(
            session_id,
            job_id,
            {
                "status": "stale", "phase": "review",
                "message": "已確認摘要在研究期間變動，請使用新摘要重新研究。",
            },
        )

    def start(self, session_id: str, request: ResearchRequest | dict) -> dict:
        request = ResearchRequest.model_validate(request)
        state_data = self.store.get_advisor_state(session_id)
        if state_data is None:
            raise WebResearchError(
                "confirmed_summary_required", "Confirm the applicant summary before research.", 409
            )
        state = AdvisorState.model_validate(state_data)
        active = next(
            (
                job
                for job in self.store.get_research_jobs(session_id)
                if job.get("status") in {"queued", "running", "awaiting_approval"}
            ),
            None,
        )
        if active is not None:
            raise WebResearchError(
                "research_job_in_progress",
                "A research job is already active for this session.",
                409,
            )
        if (
            state.confirmed_at is None
            or state.confirmed_facts is None
            or state.confirmed_preferences is None
            or state.pending_confirmation
            or state.confirmed_revision != state.summary_revision
            or state.phase not in {"review", "ready"}
            or state.revision_mode
        ):
            raise WebResearchError(
                "confirmed_summary_required", "Confirm the applicant summary before research.", 409
            )
        reviewed = self.store.get_reviewed_candidates(session_id)
        if not reviewed:
            raise WebResearchError(
                "reviewed_candidate_list_required", "Review the partner-school list before research.", 409
            )
        by_id = {candidate["id"]: candidate for candidate in reviewed}
        selected_ids = list(dict.fromkeys(request.candidate_ids))
        invalid = [candidate_id for candidate_id in selected_ids if candidate_id not in by_id]
        if invalid:
            raise WebResearchError(
                "candidate_not_in_reviewed_list",
                "Research can only use candidates from the reviewed partner-school list.",
                422,
            )
        if len(selected_ids) > MAX_RESEARCH_CANDIDATES:
            return {
                "status": "narrowing_required",
                "limit": MAX_RESEARCH_CANDIDATES,
                "question": "請先從已核對的合作校中選出 20 個以內的學校或方案，再開始研究。",
            }

        state = state.model_copy(
            update={"phase": "research", "research_status": "running"}, deep=True
        )
        try:
            self.store.save_advisor_state(
                session_id,
                state.model_dump(mode="json"),
                expected_summary_revision=state.summary_revision,
                expected_state=state_data,
            )
        except AdvisorConcurrencyError as exc:
            raise WebResearchError(
                "research_state_changed", "訪談資料已變更，請重新載入後再開始研究。", 409
            ) from exc
        try:
            return self.store.create_research_job(
                session_id,
                {
                    "summary_revision": state.summary_revision,
                    "status": "queued",
                    "phase": "research",
                    "progress": 0,
                    "total": len(selected_ids),
                    "candidate_ids": selected_ids,
                    "outcomes": [],
                    "missing_facts": [],
                    "missing_fields": [],
                    "approval_requests": [],
                    "source_coverage": {
                        "ready": 0,
                        "awaiting_approval": 0,
                        "failed": 0,
                        "stale": 0,
                    },
                    "message": "研究候選學校的官方公開資訊。",
                },
            )
        except ResearchJobConflict as exc:
            raise WebResearchError(
                "research_job_in_progress",
                "A research job is already active for this session.",
                409,
            ) from exc

    def run_job(self, session_id: str, job_id: str) -> dict:
        job = self.store.get_research_job(session_id, job_id)
        state_data = self.store.get_advisor_state(session_id)
        if state_data is None:
            raise KeyError("advisor state not found")
        state = AdvisorState.model_validate(state_data)
        if not self._state_matches_job(state_data, job):
            return self.store.update_research_job(
                session_id,
                job_id,
                {"status": "failed", "phase": "failed", "message": "已確認摘要有變動，請重新開始研究。"},
            )
        candidates = {candidate["id"]: candidate for candidate in self.store.get_reviewed_candidates(session_id)}
        self.store.update_research_job(session_id, job_id, {"status": "running", "phase": "research"})
        outcomes: list[dict] = []
        missing_slots: list[str] = []
        missing_fields: list[dict] = []
        for position, candidate_id in enumerate(job["candidate_ids"], start=1):
            latest_state = self.store.get_advisor_state(session_id)
            if not self._state_matches_job(latest_state, job):
                return self._mark_job_stale(session_id, job_id)
            candidate = candidates.get(candidate_id)
            if candidate is None:
                outcome = self._failed_outcome(candidate_id, "candidate_not_reviewed", "候選學校清單在研究期間已變動。")
            else:
                candidate_for_research = dict(candidate)
                candidate_for_research["_confirmed_preferences"] = [
                    {"key": factor.key}
                    for factor in (state.confirmed_preferences.factors if state.confirmed_preferences else [])
                ]
                self.store.update_research_job(
                    session_id,
                    job_id,
                    {
                        "status": "running",
                        "phase": "research",
                        "progress": position - 1,
                        "current_candidate_id": candidate_id,
                        "message": f"正在研究 {candidate.get('name') or candidate_id} 的官方來源。",
                    },
                )
                outcome, approved_texts = self._research_candidate(session_id, candidate_for_research)
                missing_slots.extend(self._missing_fact_slots(state, approved_texts))
                missing_fields.extend(
                    prompt.model_dump(mode="json")
                    for prompt in self._missing_field_prompts(
                        state,
                        candidate_id,
                        approved_texts,
                        outcome.get("sources", []),
                    )
                )
                context = self.store.get_candidate_eligibility_context(
                    session_id, candidate_id, now=self.now()
                )
                eligibility_result = evaluate(
                    state.confirmed_facts,
                    context["candidate"],
                    context["home_rules"],
                    context["host_rules"],
                    context["evidence_state"],
                )
                for prompt in eligibility_result.missing_fields:
                    missing_slots.append(prompt.field)
                    missing_fields.append(prompt.model_dump(mode="json"))
            outcomes.append(outcome)
            self.store.update_research_job(
                session_id,
                job_id,
                {
                    "status": "running",
                    "phase": "research",
                    "progress": position,
                    "outcomes": outcomes,
                    "missing_facts": list(dict.fromkeys(missing_slots)),
                    "missing_fields": self._dedupe_missing_fields(missing_fields),
                },
            )

        missing_slots = list(dict.fromkeys(missing_slots))
        missing_fields = self._dedupe_missing_fields(missing_fields)
        pending_approval = any(outcome["status"] == "awaiting_approval" for outcome in outcomes)
        next_phase = "research" if pending_approval else ("follow_up" if missing_slots else "ready")
        pending_prompts = (
            self._pending_requirement_prompts(missing_fields)
            if next_phase == "follow_up"
            else []
        )
        next_field = pending_prompts[0].field if pending_prompts else (
            missing_slots[0] if next_phase == "follow_up" else None
        )
        latest_state_data = self.store.get_advisor_state(session_id)
        if not self._state_matches_job(latest_state_data, job):
            return self._mark_job_stale(session_id, job_id)

        latest_state = AdvisorState.model_validate(latest_state_data)
        updated_state = latest_state.model_copy(
            update={
                "phase": next_phase,
                "pending_field": next_field,
                "pending_question": (
                    pending_prompts[0].question
                    if pending_prompts
                    else self._follow_up_question(next_field)
                    if next_phase == "follow_up"
                    else None
                ),
                "pending_prompts": pending_prompts,
                "unresolved": missing_slots,
                "research_status": "running" if pending_approval else "complete",
                "research_revision": None if pending_approval else latest_state.summary_revision,
            },
            deep=True,
        )
        try:
            self.store.save_advisor_state(
                session_id,
                updated_state.model_dump(mode="json"),
                expected_summary_revision=latest_state.summary_revision,
                expected_state=latest_state_data,
            )
        except AdvisorConcurrencyError:
            return self._mark_job_stale(session_id, job_id)
        status = "awaiting_approval" if pending_approval else "complete"
        approval_requests = self._approval_requests(outcomes)
        coverage = self._coverage(outcomes)
        return self.store.update_research_job(
            session_id,
            job_id,
            {
                "status": status,
                "phase": updated_state.phase,
                "progress": len(outcomes),
                "outcomes": outcomes,
                "missing_facts": missing_slots,
                "missing_fields": missing_fields,
                "approval_requests": approval_requests,
                "source_coverage": coverage,
                "message": (
                    "請先確認待核准的來源。" if pending_approval else
                    "研究完成，請檢視官方來源與證據。"
                ),
            },
        )

    def get_job(self, session_id: str, job_id: str) -> dict:
        return self.store.get_research_job(session_id, job_id)

    def decide_source(
        self, session_id: str, candidate_id: str, canonical_url: str, decision: str
    ) -> dict:
        try:
            canonical_url = canonicalize_https_url(canonical_url)
        except ValueError as exc:
            raise WebResearchError("invalid_source_url", str(exc), 422) from exc
        try:
            proposal = self.store.get_candidate_source_proposal(
                session_id, candidate_id, canonical_url
            )
        except ValueError as exc:
            raise WebResearchError(
                "candidate_not_found",
                "Source decisions require a reviewed candidate in this session.",
                404,
            ) from exc
        if proposal is None:
            raise WebResearchError(
                "source_proposal_not_found", "This URL is not a pending proposal for the selected school.", 404
            )
        page_id = proposal["page_id"]
        try:
            if decision == "reject":
                source = self.store.reject_candidate_source(session_id, candidate_id, page_id)
            else:
                candidate = next(
                    item for item in self.store.get_reviewed_candidates(session_id) if item["id"] == candidate_id
                )
                candidate_url = candidate.get("official_url")
                if isinstance(candidate_url, str) and canonicalize_https_url(candidate_url) == canonical_url:
                    source = self.store.approve_candidate_source_from_pdf_url(session_id, candidate_id, page_id)
                else:
                    source = self.store.confirm_candidate_source(session_id, candidate_id, page_id)
        except (ValueError, StopIteration) as exc:
            raise WebResearchError("invalid_source_decision", str(exc), 409) from exc
        page = self.store.get_shared_official_page(page_id)
        updated_jobs = self._reconcile_source_decision(
            session_id, candidate_id, canonical_url, source["approval_status"], page
        )
        return {
            "status": source["approval_status"],
            "candidate_id": candidate_id,
            "canonical_url": canonical_url,
            "updated_jobs": updated_jobs,
        }

    def _reconcile_source_decision(
        self,
        session_id: str,
        candidate_id: str,
        canonical_url: str,
        decision: str,
        page: dict | None,
    ) -> list[str]:
        state_data = self.store.get_advisor_state(session_id)
        if state_data is None:
            return []
        state = AdvisorState.model_validate(state_data)
        updated_jobs: list[str] = []
        for job in self.store.get_research_jobs(session_id):
            if job.get("status") != "awaiting_approval":
                continue
            outcomes = job.get("outcomes", [])
            changed = False
            discovered: list[str] = []
            discovered_fields: list[dict] = []
            for outcome in outcomes:
                if outcome.get("candidate_id") != candidate_id:
                    continue
                for source_info in outcome.get("sources", []):
                    if (
                        source_info.get("canonical_url") != canonical_url
                        or source_info.get("approval_status") != "pending"
                    ):
                        continue
                    source_info["approval_status"] = decision
                    changed = True
                    if decision == "approved" and page:
                        authorized = self.store.get_usable_page(
                            session_id,
                            candidate_id,
                            page["topic_class"],
                            self.now(),
                        )
                        if authorized and authorized["id"] == page["id"]:
                            discovered.extend(
                                self._missing_fact_slots(state, [page["public_text"]])
                            )
                            discovered_fields.extend(
                                prompt.model_dump(mode="json")
                                for prompt in self._missing_field_prompts(
                                    state,
                                    candidate_id,
                                    [page["public_text"]],
                                    [source_info],
                                )
                            )
                            if state.confirmed_facts is not None:
                                context = self.store.get_candidate_eligibility_context(
                                    session_id, candidate_id, now=self.now()
                                )
                                eligibility_result = evaluate(
                                    state.confirmed_facts,
                                    context["candidate"],
                                    context["home_rules"],
                                    context["host_rules"],
                                    context["evidence_state"],
                                )
                                for prompt in eligibility_result.missing_fields:
                                    discovered.append(prompt.field)
                                    discovered_fields.append(
                                        prompt.model_dump(mode="json")
                                    )
                        else:
                            source_info["freshness"] = "expired"
                    elif decision == "rejected":
                        source_info["rejection_reason"] = "user_rejected"
            if not changed:
                continue

            for outcome in outcomes:
                sources = outcome.get("sources", [])
                pending = any(
                    item.get("approval_status") == "pending" for item in sources
                )
                usable_approved = any(
                    item.get("approval_status") == "approved"
                    and item.get("freshness") != "expired"
                    for item in sources
                )
                expired_approved = any(
                    item.get("approval_status") == "approved"
                    and item.get("freshness") == "expired"
                    for item in sources
                )
                if pending:
                    outcome["status"] = "awaiting_approval"
                elif usable_approved:
                    outcome["status"] = "ready"
                elif expired_approved:
                    outcome["status"] = "stale"
                    outcome["errors"] = [
                        {
                            "code": "source_expired",
                            "message": "來源已過期，請重新研究以讀取最新資訊。",
                        }
                    ]
                elif any(
                    item.get("approval_status") == "rejected" for item in sources
                ):
                    outcome["status"] = "failed"
                    outcome["errors"] = [
                        {"code": "source_rejected", "message": "使用者未核准此來源。"}
                    ]

            missing = list(dict.fromkeys([*job.get("missing_facts", []), *discovered]))
            missing_fields = self._dedupe_missing_fields(
                [*job.get("missing_fields", []), *discovered_fields]
            )
            approval_requests = self._approval_requests(outcomes)
            pending_approval = bool(approval_requests)
            refresh_required = any(
                outcome.get("status") == "stale" for outcome in outcomes
            )
            phase = (
                "research"
                if pending_approval or refresh_required
                else "follow_up"
                if missing
                else "ready"
            )
            pending_prompts = (
                self._pending_requirement_prompts(missing_fields)
                if phase == "follow_up"
                else []
            )
            next_field = pending_prompts[0].field if pending_prompts else (
                missing[0] if phase == "follow_up" else None
            )
            if self._state_matches_job(state_data, job):
                updated_state = state.model_copy(
                    update={
                        "phase": phase,
                        "pending_field": next_field,
                        "pending_question": (
                            pending_prompts[0].question
                            if pending_prompts
                            else self._follow_up_question(next_field)
                            if phase == "follow_up"
                            else None
                        ),
                        "pending_prompts": pending_prompts,
                        "unresolved": missing,
                        "research_status": (
                            "running"
                            if pending_approval
                            else "stale"
                            if refresh_required
                            else "complete"
                        ),
                        "research_revision": (
                            None
                            if pending_approval or refresh_required
                            else state.summary_revision
                        ),
                    },
                    deep=True,
                )
                try:
                    self.store.save_advisor_state(
                        session_id,
                        updated_state.model_dump(mode="json"),
                        expected_summary_revision=state.summary_revision,
                        expected_state=state_data,
                    )
                except AdvisorConcurrencyError:
                    self._mark_job_stale(session_id, job["job_id"])
                    updated_jobs.append(job["job_id"])
                    continue
                state_data = updated_state.model_dump(mode="json")
                state = updated_state
            else:
                self._mark_job_stale(session_id, job["job_id"])
                updated_jobs.append(job["job_id"])
                continue

            job_status = (
                "awaiting_approval"
                if pending_approval
                else "refresh_required"
                if refresh_required
                else "complete"
            )
            self.store.update_research_job(
                session_id,
                job["job_id"],
                {
                    "status": job_status,
                    "phase": phase,
                    "outcomes": outcomes,
                    "missing_facts": missing,
                    "missing_fields": missing_fields,
                    "approval_requests": approval_requests,
                    "source_coverage": self._coverage(outcomes),
                    "message": (
                        "請先確認待核准的來源。"
                        if pending_approval
                        else "來源已過期，請重新開始研究以讀取最新資訊。"
                        if refresh_required
                        else "來源確認完成。"
                    ),
                },
            )
            updated_jobs.append(job["job_id"])
        return updated_jobs

    def _research_candidate(self, session_id: str, candidate: dict) -> tuple[dict, list[str]]:
        candidate_id = candidate["id"]
        name = str(candidate.get("name") or "").strip()
        if not name:
            return self._failed_outcome(candidate_id, "candidate_name_missing", "候選學校名稱尚未核對。"), []
        for topic in PAGE_TOPIC_CLASSES:
            usable = self.store.get_usable_page(session_id, candidate_id, topic, self.now())
            if usable:
                return self._with_research_steps(
                    self._ready_outcome(candidate_id, usable["school_id"], usable, authorized=True),
                    ["cache_hit"],
                ), [usable["public_text"]]
        known_url = candidate.get("official_url")
        if isinstance(known_url, str) and known_url.strip():
            try:
                known_url = canonicalize_https_url(known_url)
            except ValueError:
                known_url = None
        if known_url and (
            not is_usable_host_url(known_url)
            or not host_page_relevant(known_url, name, str(candidate.get("country") or ""))
        ):
            known_url = None
        if known_url:
            school_id = self._school_id(name, urlsplit(known_url).hostname or "")
            latest = self._latest_page_any(school_id, known_url)
            if latest and self._is_fresh(latest, latest["topic_class"]):
                outcome, texts = self._link_page(session_id, candidate, latest, from_pdf=True)
                return self._with_research_steps(outcome, ["cache_hit"]), texts
            refresh_errors: list[dict] = []
            previous_steps = ["refetch"] if latest else ["official_url_read"]
            if latest:
                try:
                    page = self.page_reader.read(known_url)
                except PageReadError as exc:
                    if not exc.retry_search:
                        return self._with_research_steps(
                            self._failed_outcome(
                                candidate_id,
                                exc.code,
                                str(exc),
                                school_id,
                                errors=[self._attempt_error(exc.code, str(exc), known_url)],
                            ),
                            previous_steps,
                        ), []
                    refresh_errors.append(self._attempt_error(exc.code, str(exc), known_url))
                else:
                    outcome, texts = self._save_read_page(
                        session_id, candidate, school_id, known_url, page, from_pdf=True
                    )
                    return self._with_research_steps(outcome, previous_steps), texts
            else:
                try:
                    page = self.page_reader.read(known_url)
                except PageReadError as exc:
                    if not exc.retry_search:
                        return self._with_research_steps(
                            self._failed_outcome(
                                candidate_id,
                                exc.code,
                                str(exc),
                                school_id,
                                errors=[self._attempt_error(exc.code, str(exc), known_url)],
                            ),
                            previous_steps,
                        ), []
                    refresh_errors.append(self._attempt_error(exc.code, str(exc), known_url))
                else:
                    outcome, texts = self._save_read_page(
                        session_id, candidate, school_id, known_url, page, from_pdf=True
                    )
                    return self._with_research_steps(outcome, previous_steps), texts
            return self._search_candidate(
                session_id,
                candidate,
                prior_errors=refresh_errors,
                prior_steps=previous_steps,
            )
        return self._search_candidate(session_id, candidate)

    def _search_candidate(
        self,
        session_id: str,
        candidate: dict,
        *,
        prior_errors: list[dict] | None = None,
        prior_steps: list[str] | None = None,
    ) -> tuple[dict, list[str]]:
        candidate_id = candidate["id"]
        name = str(candidate.get("name") or "").strip()
        query = self._safe_query(name, candidate)
        if not query:
            return self._with_research_steps(
                self._failed_outcome(candidate_id, "candidate_name_missing", "候選學校名稱尚未核對。"),
                prior_steps or [],
            ), []
        research_steps = [*(prior_steps or []), "search"]
        try:
            leads = self.searcher.search(query)
        except FoundryWebSearchUnavailable as exc:
            failures = [*(prior_errors or []), self._attempt_error("web_search_unavailable", str(exc))]
            return self._with_research_steps(
                self._failed_outcome(
                    candidate_id, "web_search_unavailable", str(exc), errors=failures
                ),
                research_steps,
            ), []
        if not isinstance(leads, list):
            return self._with_research_steps(
                self._failed_outcome(candidate_id, "invalid_search_result", "Web Search 未回傳可處理的引用。"),
                research_steps,
            ), []
        failures: list[dict] = list(prior_errors or [])
        for lead in leads[:MAX_SEARCH_LEADS_PER_CANDIDATE]:
            url = lead.get("url") if isinstance(lead, dict) else None
            title = str(lead.get("title") or "").strip()[:300] if isinstance(lead, dict) else ""
            if not isinstance(url, str):
                continue
            try:
                canonical_url = canonicalize_https_url(url)
            except ValueError:
                failures.append({"code": "unsafe_url", "message": "搜尋結果不是有效的 HTTPS 網頁。"})
                continue
            if not is_usable_host_url(canonical_url):
                failures.append({"code": "material_portal", "message": "搜尋結果是校方資料入口，不是交換校網頁。"})
                continue
            title = title or self._source_display_name(canonical_url)
            host = urlsplit(canonical_url).hostname or ""
            school_id = self._school_id(name, host)
            latest = self._latest_page_any(school_id, canonical_url)
            if latest and self._is_fresh(latest, latest["topic_class"]):
                outcome, texts = self._link_page(session_id, candidate, latest, title=title)
                outcome["errors"].extend(failures)
                return self._with_research_steps(outcome, [*research_steps, "cache_hit"]), texts
            try:
                page = self.page_reader.read(canonical_url)
            except PageReadError as exc:
                failures.append(self._attempt_error(exc.code, str(exc), canonical_url))
                if not exc.retry_search:
                    break
                continue
            outcome, texts = self._save_read_page(
                session_id, candidate, school_id, canonical_url, page, title=title
            )
            outcome["errors"].extend(failures)
            return self._with_research_steps(outcome, research_steps), texts
        if failures:
            last = failures[-1]
            outcome = self._failed_outcome(candidate_id, last["code"], last["message"])
            outcome["errors"] = failures
            return self._with_research_steps(outcome, research_steps), []
        return self._with_research_steps(
            self._failed_outcome(
                candidate_id,
                "no_official_source_found",
                "Web Search 沒有找到可讀取的學校公開網頁。",
            ),
            research_steps,
        ), []

    @staticmethod
    def _with_research_steps(outcome: dict, steps: list[str]) -> dict:
        outcome["research_steps"] = list(dict.fromkeys(steps))
        return outcome

    def _save_read_page(
        self,
        session_id: str,
        candidate: dict,
        school_id: str,
        requested_url: str,
        page_data: dict,
        *,
        from_pdf: bool = False,
        title: str | None = None,
    ) -> tuple[dict, list[str]]:
        candidate_id = candidate["id"]
        try:
            final_url = canonicalize_https_url(page_data.get("final_url") or page_data.get("canonical_url") or requested_url)
        except (AttributeError, ValueError):
            return self._failed_outcome(candidate_id, "invalid_page_url", "讀取結果未提供有效的 HTTPS 網址。", school_id, errors=[self._attempt_error("invalid_page_url", "讀取結果未提供有效的 HTTPS 網址。", requested_url)]), []
        requested = urlsplit(requested_url)
        final = urlsplit(final_url)
        if not is_usable_host_url(final_url):
            return self._failed_outcome(
                candidate_id,
                "material_portal",
                "校方提供資料入口不能作為交換校網頁。",
                school_id,
                errors=[self._attempt_error("material_portal", "校方提供資料入口不能作為交換校網頁。", final_url)],
            ), []
        if requested.hostname != final.hostname or requested.port != final.port:
            return self._failed_outcome(candidate_id, "domain_mismatch", "網頁重新導向至不同網域，已丟棄其內容。", school_id, errors=[self._attempt_error("domain_mismatch", "網頁重新導向至不同網域，已丟棄其內容。", requested_url)]), []
        text = page_data.get("text")
        if not isinstance(text, str) or not text.strip():
            return self._failed_outcome(candidate_id, "empty_page", "網頁沒有可讀取的文字內容。", school_id, errors=[self._attempt_error("empty_page", "網頁沒有可讀取的文字內容。", requested_url)]), []
        content_type = str(page_data.get("content_type") or "text/html").split(";", 1)[0].lower()
        if content_type not in {"text/html", "application/xhtml+xml", "text/plain"}:
            return self._failed_outcome(candidate_id, "unsupported_content_type", "網頁不是可讀取的文字內容。", school_id, errors=[self._attempt_error("unsupported_content_type", "網頁不是可讀取的文字內容。", requested_url)]), []
        topic_class = self._topic_class(final_url, text)
        now = self.now()
        page = self.store.save_shared_official_page(
            SharedOfficialPage(
                school_id=school_id,
                school_name=str(candidate.get("name") or "School"),
                canonical_url=final_url,
                topic_class=topic_class,
                fetched_at=now,
                public_text=text[:2_000_000],
                embedding_version="unindexed-v1",
            )
        )
        source_title = title or page_data.get("title") or self._source_display_name(final_url)
        # A PDF URL is a lead only. It is auto-approved only after the caller
        # has matched its domain to this school's name or country.
        if from_pdf and final_url == canonicalize_https_url(candidate.get("official_url", "")):
            self.store.approve_candidate_source_from_pdf_url(session_id, candidate_id, page["id"])
            return self._ready_outcome(candidate_id, school_id, page, authorized=True, title=source_title), [page["public_text"]]
        self.store.link_candidate_source(
            {
                "session_id": session_id,
                "candidate_id": candidate_id,
                "page_id": page["id"],
                "approval_status": "pending",
            }
        )
        return self._ready_outcome(candidate_id, school_id, page, authorized=False, title=source_title), []

    def _link_page(
        self,
        session_id: str,
        candidate: dict,
        page: dict,
        *,
        from_pdf: bool = False,
        title: str | None = None,
    ) -> tuple[dict, list[str]]:
        candidate_id = candidate["id"]
        if from_pdf:
            self.store.approve_candidate_source_from_pdf_url(session_id, candidate_id, page["id"])
            return self._ready_outcome(candidate_id, page["school_id"], page, authorized=True, title=title), [page["public_text"]]
        self.store.link_candidate_source(
            {
                "session_id": session_id,
                "candidate_id": candidate_id,
                "page_id": page["id"],
                "approval_status": "pending",
            }
        )
        return self._ready_outcome(candidate_id, page["school_id"], page, authorized=False, title=title), []

    def _latest_page(self, school_id: str, url: str, topic: str) -> dict | None:
        versions = self.store.get_shared_official_page_versions(school_id, url, topic)
        return versions[-1] if versions else None

    def _latest_page_any(self, school_id: str, url: str) -> dict | None:
        pages = [
            page
            for topic in PAGE_TOPIC_CLASSES
            if (page := self._latest_page(school_id, url, topic)) is not None
        ]
        return max(pages, key=lambda page: (page["fetched_at"], page["recorded_at"], page["id"])) if pages else None

    def _is_fresh(self, page: dict, topic: str) -> bool:
        fetched_at = datetime.fromisoformat(page["fetched_at"])
        if fetched_at.tzinfo is None:
            return False
        max_age = timedelta(days=30) if topic == "general" else timedelta(hours=24)
        age = self.now().astimezone(UTC) - fetched_at.astimezone(UTC)
        return timedelta(0) <= age <= max_age

    @staticmethod
    def _school_id(name: str, host: str) -> str:
        normalized = re.sub(r"\s+", " ", name).strip().casefold()
        identity = f"{normalized}|{host.casefold().rstrip('.')}"
        return "school-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]

    @staticmethod
    def _safe_query(name: str, candidate: dict) -> str:
        clean_name = re.sub(r"[\x00-\x1f\x7f]", " ", name).strip()[:160]
        preferences = candidate.get("_confirmed_preferences") or []
        topics = []
        for item in preferences:
            key = item.get("key") if isinstance(item, dict) else None
            topic = GENERIC_TOPIC_BY_PREFERENCE.get(key)
            if topic and topic not in topics:
                topics.append(topic)
        # One search request per school; only fixed labels derived from confirmed
        # preference categories can augment the public school name.
        suffix = " ".join(["official exchange program", *topics[:2]])
        return f"{clean_name} {suffix}"[:500] if clean_name else ""

    @staticmethod
    def _topic_class(url: str, text: str) -> str:
        target = f"{url} {text[:1200]}".casefold()
        if any(token in target for token in ("deadline", "application date", "截止", "申請期限")):
            return "deadline"
        if any(token in target for token in ("quota", "places available", "名額", "交換名額")):
            return "quota"
        if any(token in target for token in ("eligibility", "minimum gpa", "gpa requirement", "language score", "minimum score", "資格", "門檻")):
            return "condition"
        return "general"

    @staticmethod
    def _ready_outcome(
        candidate_id: str,
        school_id: str,
        page: dict,
        *,
        authorized: bool,
        title: str | None = None,
    ) -> dict:
        canonical_url = page["canonical_url"]
        content_hash = page.get("content_hash") or ""
        fetched_at = page["fetched_at"]
        return {
            "candidate_id": candidate_id,
            "status": "ready" if authorized else "awaiting_approval",
            "school_id": school_id,
            "sources": [
                {
                    "page_id": page["id"],
                    "page_version": content_hash or page["id"],
                    "content_hash": content_hash,
                    "school_id": school_id,
                    "canonical_url": canonical_url,
                    "topic_class": page["topic_class"],
                    "fetched_at": fetched_at,
                    "title": title or WebResearchService._source_display_name(canonical_url),
                    "approval_status": "approved" if authorized else "pending",
                    "source_read": True,
                    "readable": bool(page.get("public_text", "").strip()),
                    "requirements_covered": page["topic_class"] == "condition",
                    "freshness": "fresh",
                }
            ],
            "errors": [],
        }

    @staticmethod
    def _source_display_name(url: str) -> str:
        parsed = urlsplit(url)
        path = parsed.path.rstrip("/").rsplit("/", 1)[-1]
        return f"{parsed.hostname}{f'/{path}' if path else ''}"

    def _attempt_error(self, code: str, message: str, canonical_url: str | None = None) -> dict:
        error = {"code": code, "message": message, "observed_at": self.now().isoformat()}
        if canonical_url:
            error["canonical_url"] = canonical_url[:2048]
        return error

    @staticmethod
    def _failed_outcome(
        candidate_id: str,
        code: str,
        message: str,
        school_id: str | None = None,
        *,
        errors: list[dict] | None = None,
    ) -> dict:
        outcome = {
            "candidate_id": candidate_id,
            "status": "failed",
            "research_steps": [],
            "sources": [],
            "errors": errors or [{"code": code, "message": message}],
        }
        if school_id:
            outcome["school_id"] = school_id
        return outcome

    @staticmethod
    def _approval_requests(outcomes: list[dict]) -> list[dict]:
        return [
            {
                "candidate_id": outcome["candidate_id"],
                "canonical_url": source["canonical_url"],
                "title": source.get("title") or source["canonical_url"],
            }
            for outcome in outcomes
            for source in outcome.get("sources", [])
            if source.get("approval_status") == "pending"
        ]

    @staticmethod
    def _coverage(outcomes: list[dict]) -> dict[str, Any]:
        return {
            "ready": sum(outcome.get("status") == "ready" for outcome in outcomes),
            "awaiting_approval": sum(outcome.get("status") == "awaiting_approval" for outcome in outcomes),
            "failed": sum(outcome.get("status") == "failed" for outcome in outcomes),
            "stale": sum(outcome.get("status") == "stale" for outcome in outcomes),
            "pages": [
                {
                    "candidate_id": outcome["candidate_id"],
                    "page_id": source["page_id"],
                    "page_version": source.get("page_version", source.get("content_hash", "")),
                    "source_id": f"host_web:{source['canonical_url']}",
                    "url": source["canonical_url"],
                    "topic_class": source["topic_class"],
                    "fetched_at": source["fetched_at"],
                    "approval_status": source["approval_status"],
                    "source_read": source.get("source_read", True),
                    "readable": source.get("readable", True),
                    "freshness": source.get("freshness", "unknown"),
                    "requirements_covered": source.get("requirements_covered", False),
                }
                for outcome in outcomes
                for source in outcome.get("sources", [])
            ],
        }

    @classmethod
    def _missing_field_prompts(
        cls,
        state: AdvisorState,
        candidate_id: str,
        texts: list[str],
        sources: list[dict],
    ) -> list[MissingFieldPrompt]:
        if state.confirmed_facts is None:
            return []
        eligible_sources = [
            source
            for source in sources
            if source.get("approval_status") == "approved"
            and source.get("source_read", True)
            and source.get("readable", True)
            and source.get("freshness", "fresh") == "fresh"
        ]
        if not eligible_sources:
            return []
        text = " ".join(texts)
        source = eligible_sources[0]
        citation = Evidence(
            kind="host_web",
            title=str(source.get("title") or source.get("canonical_url") or "未命名來源"),
            excerpt=cls._missing_fact_excerpt(text),
            url=source.get("canonical_url"),
            observed_at=source.get("fetched_at"),
        )
        return [
            MissingFieldPrompt(
                field=slot,
                candidate_id=candidate_id,
                question=cls._follow_up_question(slot),
                reason="host_source_mentions_required_applicant_fact",
                citations=[citation],
            )
            for slot in cls._missing_fact_slots(state, texts)
        ]

    @staticmethod
    def _missing_fact_excerpt(text: str, *, max_chars: int = 320) -> str:
        if len(text) <= max_chars:
            return text
        cues = (
            "nationality", "citizenship", "passport", "semester", "academic term",
            "year of study", "degree program", "major", "gpa", "toefl", "ielts",
            "cefr", "language level",
        )
        folded = text.casefold()
        position = min((folded.find(cue) for cue in cues if folded.find(cue) >= 0), default=0)
        start = max(0, position - max_chars // 3)
        return text[start : start + max_chars]

    @staticmethod
    def _dedupe_missing_fields(prompts: list[dict]) -> list[dict]:
        unique: dict[tuple[str, str, str, str], dict] = {}
        typed_groups: set[tuple[str, str, str]] = set()
        for prompt in prompts:
            citations = prompt.get("citations", [])
            source_id = citations[0].get("url", "") if citations else ""
            group = (prompt.get("field", ""), prompt.get("candidate_id", ""), source_id)
            if prompt.get("requirement") is not None:
                parsed = MissingFieldPrompt.model_validate(prompt)
                rule_key = parsed.requirement.model_dump_json()
                typed_groups.add(group)
            else:
                rule_key = ""
            unique.setdefault((*group, rule_key), prompt)
        return [
            prompt
            for (field, candidate_id, source_id, rule_key), prompt in unique.items()
            if rule_key or (field, candidate_id, source_id) not in typed_groups
        ]

    @staticmethod
    def _pending_requirement_prompts(prompts: list[dict]) -> list[MissingFieldPrompt]:
        result = []
        for prompt in prompts:
            if prompt.get("requirement") is not None:
                result.append(MissingFieldPrompt.model_validate(prompt))
        return result

    @staticmethod
    def _missing_fact_slots(state: AdvisorState, texts: list[str]) -> list[str]:
        facts = state.confirmed_facts
        if facts is None:
            return []
        combined = " ".join(texts).casefold()
        cues = (
            ("nationality", ("nationality", "citizenship", "citizen", "passport", "國籍", "公民"), not facts.nationality),
            ("degree", ("degree program", "undergraduate", "bachelor degree", "master degree", "學位"), not facts.degree),
            ("major", ("field of study", "academic major", "discipline", "major requirement", "主修", "科系"), not facts.major),
            ("grade", ("gpa", "grade point average", "最低成績", "平均成績"), facts.grade is None),
            ("language_tests", ("toefl", "ielts", "language test", "english proficiency", "英語檢定"), not facts.language_tests),
            ("language_levels", ("cefr", "language level", "proficiency level", "語言級別"), not facts.language_levels),
        )
        return [slot for slot, words, missing in cues if missing and any(word in combined for word in words)]

    @staticmethod
    def _follow_up_question(slot: str) -> str:
        questions = {
            "home_institution": "你目前就讀哪一所大學？",
            "degree": "你目前就讀的學位類別是什麼？",
            "nationality": "你的國籍或護照身份是什麼？",
            "term": "你預計申請哪一個交換學期？",
            "year": "你預計出發時會是大學幾年級？",
            "major": "你的主修科系是什麼？",
            "grade": "你目前可提供的 GPA 或平均成績是多少？",
            "grade_scale": "你的成績使用哪一種滿分或評分尺度？",
            "language_tests": "你有符合頁面要求的英語檢定成績嗎？",
            "language_levels": "你目前可直接確認的 CEFR 語言級別與語言是什麼？",
        }
        return questions[slot]
