"""Session-checked school detail, deeper research, and host warning state."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime

from exangent.adapters.school_store import SchoolStore
from exangent.adapters.store import Store
from exangent.domain import eligibility
from exangent.domain.exploration_ranking import SchoolRankingFacts, school_identity_key
from exangent.domain.living_cost import LivingCost, estimate_twd
from exangent.domain.models import AdvisorState, Candidate, Requirement
from exangent.domain.ranking import parse_budget_preference
from exangent.domain.school_identity import make_school_identity
from exangent.domain.school_information import SchoolFact
from exangent.domain.source_trust import is_usable_host_url
from exangent.domain.sources import canonicalize_https_url
from exangent.services.exploration import SelectedSchoolResearcher
from exangent.services.school_information import SchoolInformationService


class SchoolDetailError(RuntimeError):
    def __init__(self, message: str, status_code: int = 404):
        super().__init__(message)
        self.status_code = status_code


class SchoolDetailService:
    def __init__(
        self,
        store: Store,
        school_store: SchoolStore,
        *,
        researcher: Callable[[Candidate, str], SchoolRankingFacts] | None = None,
        information_service: SchoolInformationService | None = None,
    ):
        self.store = store
        self.school_store = school_store
        self.researcher = researcher or SelectedSchoolResearcher(school_store)
        self.information_service = information_service or SchoolInformationService(school_store)

    def get_detail(self, session_id: str, school_id: str) -> dict:
        state, candidates, contexts = self._selected_school(session_id, school_id)
        candidate = candidates[0]
        identity = make_school_identity(candidate.country, candidate.name)
        if identity.identity_key is None:
            intro = None
        else:
            intro = self.information_service.get_intro_facts(identity.identity_key)
        facts = [fact.model_dump(mode="json") for fact in (intro.facts if intro else [])]
        sections: dict[str, list[dict]] = defaultdict(list)
        for fact in facts:
            sections[fact["field"]].append(fact)
        programs = []
        for item, context in zip(candidates, contexts, strict=True):
            home = eligibility.evaluate_home(
                state.confirmed_facts,
                item,
                context["home_rules"],
                context["evidence_state"],
            )
            source = next(
                (
                    value
                    for value in context["evidence_state"].get("home_sources", [])
                    if value.get("document_id") == item.document_id
                ),
                None,
            )
            programs.append(
                {
                    "candidate_id": item.id,
                    "program": item.program,
                    "quota": item.quota,
                    "language": item.language_text,
                    "notes": item.notes_text,
                    "home_status": home.status,
                    "home_checks": [check.model_dump(mode="json") for check in home.checks],
                    "supplemental_prompts": [
                        prompt.model_dump(mode="json") for prompt in home.supplemental_prompts
                    ],
                    "administrative_todos": [
                        todo.model_dump(mode="json") for todo in home.administrative_todos
                    ],
                    "source": self._home_source(item, source),
                }
            )

        source_rows: dict[str, dict] = {}
        if intro is not None:
            for source in intro.sources:
                source_rows[source.source_id] = source.model_dump(mode="json")
        for item, context in zip(candidates, contexts, strict=True):
            for source in context["evidence_state"].get("home_sources", []):
                if source.get("reviewed") is True:
                    source_rows[source["source_id"]] = {
                        "source_id": source["source_id"],
                        "source_type": "home_pdf",
                        "title": source.get("filename") or item.source_filename,
                        "content_hash": source.get("content_hash"),
                        "document_id": source.get("document_id"),
                        "observed_at": context["candidate"].get("document_created_at"),
                    }

        return {
            "school_id": school_id,
            "school_name": candidate.name,
            "country": candidate.country,
            "region": self._region(candidate),
            "programs": programs,
            "facts": facts,
            "overview": sections.get("overview", []),
            "courses": [*sections.get("courses", []), *sections.get("programs", [])],
            "housing": sections.get("housing", []),
            "living_cost": self._living_costs(sections.get("living_cost", [])),
            "transport": sections.get("transport", []),
            "student_life": sections.get("student_life", []),
            "other_facts": {
                key: value
                for key, value in sections.items()
                if key not in {
                    "overview", "courses", "programs", "housing", "living_cost",
                    "transport", "student_life",
                }
            },
            "sources": list(source_rows.values()),
            "gaps": intro.gaps if intro is not None else ["目前沒有可引用的學校介紹資料。"],
            "warnings": intro.warnings if intro is not None else [],
            "research_progress": self._research_progress(session_id, school_id),
            "host_status": self._host_status(session_id, school_id, state, candidates, contexts),
        }

    def start_research(self, session_id: str, school_id: str) -> dict:
        _state, candidates, _contexts = self._selected_school(session_id, school_id)
        version_key = self._version_key(session_id, school_id, candidates)
        existing = self.school_store.get_detail_research_job_by_version(
            session_id, school_id, version_key
        )
        if existing is not None:
            return self._job_response(existing, reused=True)
        job, created = self.school_store.create_detail_research_job(
            session_id,
            school_id,
            version_key,
            {
                "status": "queued",
                "phase": "queued",
                "processed_schools": 0,
                "total_schools": 1,
                "gaps": [],
            },
        )
        return self._job_response(job, reused=not created)

    def run_research(self, session_id: str, school_id: str, job_id: str) -> dict:
        job = self.school_store.get_detail_research_job(session_id, school_id, job_id)
        if self._version_key(session_id, school_id, self._selected_school(session_id, school_id)[1]) != job["version_key"]:
            return self.school_store.update_detail_research_job(
                session_id, school_id, job_id, {"status": "stale", "phase": "stale"}
            )
        if not self.school_store.claim_detail_research_job(session_id, school_id, job_id):
            return self.school_store.get_detail_research_job(session_id, school_id, job_id)
        job = self.school_store.get_detail_research_job(session_id, school_id, job_id)
        _state, candidates, _contexts = self._selected_school(session_id, school_id)
        representative = candidates[0]
        identity = make_school_identity(representative.country, representative.name)
        research_id = identity.identity_key or school_id
        try:
            researched = SchoolRankingFacts.model_validate(
                self.researcher(representative, research_id)
            )
            self._persist_research_result(researched)
            gaps = list(getattr(researched, "gaps", []))
            if not getattr(researched, "facts", []):
                gaps.append("目前沒有可引用的深入介紹資料。")
            return self.school_store.update_detail_research_job(
                session_id,
                school_id,
                job_id,
                {
                    "status": "partial" if gaps else "complete",
                    "phase": "complete",
                    "processed_schools": 1,
                    "gaps": list(dict.fromkeys(gaps)),
                },
            )
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            return self.school_store.update_detail_research_job(
                session_id,
                school_id,
                job_id,
                {
                    "status": "partial",
                    "phase": "complete",
                    "processed_schools": 1,
                    "gaps": [f"深入研究失敗：{type(exc).__name__}。"],
                },
            )

    def selected_candidates(self, session_id: str, school_id: str) -> list[Candidate]:
        return self._selected_school(session_id, school_id)[1]

    def school_facts(self, session_id: str, school_id: str) -> list[SchoolFact]:
        candidates = self.selected_candidates(session_id, school_id)
        identity = make_school_identity(candidates[0].country, candidates[0].name)
        if identity.identity_key is None:
            return []
        return self.information_service.get_intro_facts(identity.identity_key).facts

    def _selected_school(self, session_id: str, school_id: str):
        try:
            rows = self.store.get_reviewed_candidates(session_id)
        except KeyError as exc:
            raise SchoolDetailError("session not found", 404) from exc
        candidates = [Candidate.model_validate(row) for row in rows]
        selected = [candidate for candidate in candidates if school_identity_key(candidate) == school_id]
        if not selected:
            raise SchoolDetailError("school is not selected in this session", 404)
        state_data = self.store.get_advisor_state(session_id)
        if state_data is None:
            raise SchoolDetailError("confirmed Step 3 summary is not available", 409)
        state = AdvisorState.model_validate(state_data)
        contexts = [
            self.store.get_candidate_eligibility_context(session_id, candidate.id)
            for candidate in selected
        ]
        return state, selected, contexts

    def _host_status(
        self,
        session_id: str,
        school_id: str,
        state: AdvisorState,
        candidates: list[Candidate],
        contexts: list[dict],
    ) -> dict:
        stored = self.school_store.get_host_status(session_id, school_id)
        verified_sources = {}
        for context in contexts:
            for source in context["evidence_state"].get("host_sources", []):
                if (
                    source.get("approval_status") != "approved"
                    or source.get("current_version") is not True
                    or source.get("freshness") != "fresh"
                    or source.get("readable") is not True
                    or source.get("requirements_covered") is not True
                    or source.get("topic_class") not in {"condition", "quota", "deadline"}
                    or not is_usable_host_url(source.get("canonical_url", ""))
                ):
                    continue
                verified_sources[(source["canonical_url"], source["content_hash"])] = source

        mismatches = []
        if state.confirmed_facts is not None:
            for candidate, context in zip(candidates, contexts, strict=True):
                for raw_requirement in self._flatten_rules(context["host_rules"]):
                    requirement = Requirement.model_validate(raw_requirement)
                    if requirement.side != "host" or not requirement.mandatory:
                        continue
                    url = requirement.evidence.url
                    if not url or not is_usable_host_url(url):
                        continue
                    try:
                        canonical_url = canonicalize_https_url(url)
                    except ValueError:
                        continue
                    version = requirement.evidence.source_version or requirement.evidence.source_sha256
                    source = verified_sources.get((canonical_url, version))
                    if source is None:
                        continue
                    try:
                        check = eligibility.evaluate_requirement(
                            state.confirmed_facts,
                            requirement,
                            context["evidence_state"],
                        )
                    except (ValueError, TypeError):
                        continue
                    if check.status != "unmet":
                        continue
                    mismatches.append(
                        {
                            "candidate_id": candidate.id,
                            "reason": check.reason,
                            "field": requirement.field,
                            "value": requirement.value,
                            "source": {
                                "title": source.get("canonical_url"),
                                "url": source.get("canonical_url"),
                                "content_hash": source.get("content_hash"),
                                "observed_at": source.get("fetched_at"),
                            },
                        }
                    )
        if mismatches:
            return self.school_store.save_host_status(
                session_id,
                school_id,
                {
                    "status": "restriction_mismatch",
                    "label": "交換校官方條件不符",
                    "checked_at": datetime.now(UTC).isoformat(),
                    "reasons": mismatches,
                    "sources": list({item["source"]["url"]: item["source"] for item in mismatches}.values()),
                },
            )
        if stored is not None:
            return stored
        return {
            "status": "not_checked",
            "label": "交換校限制尚未核對",
            "reasons": [],
            "sources": [],
        }

    def _research_progress(self, session_id: str, school_id: str) -> dict:
        job = self.school_store.latest_detail_research_job(session_id, school_id)
        if job is not None:
            candidates = self._selected_school(session_id, school_id)[1]
            if self._version_key(session_id, school_id, candidates) != job["version_key"]:
                job = self.school_store.update_detail_research_job(
                    session_id, school_id, job["job_id"], {"status": "stale", "phase": "stale"}
                )
            return self._job_response(job)
        exploration = self.school_store.latest_exploration_job(session_id)
        if exploration is not None:
            outcome = next(
                (
                    item
                    for item in exploration.get("outcomes", [])
                    if item.get("school_id") == school_id
                ),
                None,
            )
            if outcome is not None:
                return {
                    "job_id": exploration["job_id"],
                    "status": exploration["status"],
                    "phase": exploration["phase"],
                    "processed_schools": exploration["processed_schools"],
                    "total_schools": exploration["total_schools"],
                    "gaps": [item for item in exploration.get("gaps", []) if item.get("school_id") == school_id],
                }
        return {"status": "not_started", "phase": "queued", "processed_schools": 0, "total_schools": 1, "gaps": []}

    def _version_key(self, session_id: str, school_id: str, candidates: list[Candidate]) -> str:
        state_data = self.store.get_advisor_state(session_id) or {}
        source_versions = []
        for candidate in candidates:
            context = self.store.get_candidate_eligibility_context(session_id, candidate.id)
            source_versions.extend(
                {
                    "source_id": source.get("source_id"),
                    "content_hash": source.get("content_hash"),
                    "review_revision": source.get("review_revision"),
                }
                for source in context["evidence_state"].get("home_sources", [])
            )
        value = {
            "school_id": school_id,
            "candidates": [candidate.model_dump(mode="json") for candidate in candidates],
            "sources": sorted(source_versions, key=lambda item: item["source_id"] or ""),
            "summary_revision": state_data.get("summary_revision"),
        }
        return hashlib.sha256(
            json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def _persist_research_result(self, result) -> None:
        facts = list(getattr(result, "facts", []))
        sources = list(getattr(result, "sources", []))
        source_map = {source.source_id: source for source in sources}
        by_source: dict[str, list[SchoolFact]] = defaultdict(list)
        for fact in facts:
            if fact.source_id in source_map:
                by_source[fact.source_id].append(fact)
        for source_id, source in source_map.items():
            self.school_store.save_school_information(source, by_source.get(source_id, []))

    def _living_costs(self, costs: list[dict]) -> list[dict]:
        rates = self.school_store.latest_exchange_rate_snapshot()
        result = []
        for fact in costs:
            value, reason = parse_budget_preference(fact["value"])
            estimate = None
            if value is not None and rates is not None:
                cost = LivingCost(
                    amount=value.amount,
                    currency=value.currency,
                    period=value.period,
                    status=fact["status"],
                    data_date=fact.get("observed_at"),
                    valid_period=fact.get("valid_period"),
                    source_id=fact["source_id"],
                    excerpt=fact["excerpt"],
                )
                estimate = estimate_twd(cost, rates, date.today()).model_dump(mode="json")
            result.append({**fact, "estimate": estimate, "unknown_reason": reason if value is None else None})
        return result

    @staticmethod
    def _home_source(candidate: Candidate, source: dict | None) -> dict:
        return {
            "source_type": "home_pdf",
            "title": source.get("filename") if source else candidate.source_filename,
            "page": candidate.source_page,
            "document_id": candidate.document_id,
            "content_hash": source.get("content_hash") if source else None,
        }

    @staticmethod
    def _region(candidate: Candidate) -> str | None:
        for header, value in candidate.raw_cells.items():
            if any(term in header.casefold() for term in ("city", "region", "ville", "城市", "地區", "區域")) and value.strip():
                return value.strip()
        return None

    @staticmethod
    def _flatten_checks(checks):
        for check in checks:
            yield check
            yield from SchoolDetailService._flatten_checks(check.subchecks)

    @staticmethod
    def _flatten_rules(rules):
        for rule in rules:
            if rule.get("all_of") is not None:
                yield from SchoolDetailService._flatten_rules(rule["all_of"])
            elif rule.get("any_of") is not None:
                yield from SchoolDetailService._flatten_rules(rule["any_of"])
            else:
                yield rule

    @staticmethod
    def _job_response(job: dict, reused: bool = False) -> dict:
        return {
            key: job.get(key)
            for key in (
                "job_id", "school_id", "status", "phase", "processed_schools", "total_schools", "gaps"
            )
        } | {"reused": reused}
