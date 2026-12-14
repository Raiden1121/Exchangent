"""Session-checked school detail, deeper research, and host warning state."""

from __future__ import annotations

import hashlib
import json
import logging
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime

from exangent.adapters.school_store import (
    SchoolSelectionError,
    SchoolStore,
    is_failed_detail_research_job,
)
from exangent.adapters.store import Store
from exangent.domain import eligibility
from exangent.domain.exploration_ranking import SchoolRankingFacts, school_identity_key
from exangent.domain.living_cost import ExchangeRateSnapshot, LivingCost, estimate_twd
from exangent.domain.models import AdvisorState, Candidate, Requirement
from exangent.domain.preference_estimate import (
    EstimateEvidence,
    EstimateRange,
    SchoolEstimateInput,
)
from exangent.domain.school_cost import city_monthly_total, summarize_school_costs
from exangent.domain.school_identity import make_school_identity
from exangent.domain.school_information import (
    SchoolFact,
    city_identity_key,
    verified_city,
)
from exangent.domain.school_summary import DetailSummarySentence, SchoolSummaryResult
from exangent.domain.source_trust import is_usable_host_url
from exangent.domain.sources import canonicalize_https_url
from exangent.domain.student_budget import parse_monthly_total
from exangent.services.deep_school_research import (
    DETAIL_RESEARCH_VERSION,
    DeepSchoolResearcher,
)
from exangent.services.exploration import RESEARCH_PIPELINE_VERSION
from exangent.services.home_document_rules import pdf_page_sections
from exangent.services.preference_estimate import PreferenceEstimateService
from exangent.services.school_information import SchoolInformationService
from exangent.services.school_summary import (
    DETAIL_SUMMARY_VERSION,
    SchoolSummaryService,
)


class SchoolDetailError(RuntimeError):
    def __init__(self, message: str, status_code: int = 404):
        super().__init__(message)
        self.status_code = status_code


logger = logging.getLogger(__name__)


class _DetailSelectionChanged(Exception):
    """The selected school or its research inputs changed while a job ran."""


class SchoolDetailService:
    def __init__(
        self,
        store: Store,
        school_store: SchoolStore,
        *,
        researcher: Callable[[Candidate, str], SchoolRankingFacts] | None = None,
        information_service: SchoolInformationService | None = None,
        summary_service: SchoolSummaryService | None = None,
        estimate_service: PreferenceEstimateService | None = None,
    ):
        self.store = store
        self.school_store = school_store
        self.researcher = researcher or DeepSchoolResearcher(school_store)
        self.information_service = information_service or SchoolInformationService(school_store)
        self.summary_service = summary_service or SchoolSummaryService(school_store)
        self.estimate_service = estimate_service or PreferenceEstimateService()

    def _information_for_school(self, candidate: Candidate, candidates: list[Candidate]):
        identity = make_school_identity(candidate.country, candidate.name)
        intro = (self.information_service.get_intro_facts(identity.identity_key)
                 if identity.identity_key else None)
        city = verified_city(candidate, intro.facts) if intro else None
        city_key = city_identity_key(candidate.country, city) if city else None
        city_intro = self.information_service.get_intro_facts(city_key) if city_key else None
        facts = [*(intro.facts if intro else []), *(city_intro.facts if city_intro else [])]
        for row in candidates:
            if not (row.language_text.strip() or row.notes_text.strip()):
                continue
            value = "；".join(part for part in (
                f"交換方案：{row.program}" if row.program else "",
                f"語言條件：{row.language_text}" if row.language_text else "",
                f"備註：{row.notes_text}" if row.notes_text else "",
            ) if part)
            digest = hashlib.sha256(value.encode()).hexdigest()
            facts.append(SchoolFact(
                id=f"home-program:{row.id}:{digest[:16]}",
                school_id=identity.identity_key or school_identity_key(row),
                field="programs", value=value, excerpt=value,
                source_id=f"home-row:{row.document_id}:{row.source_page or 0}",
                source_type="school_material", source_title=row.source_filename or "交換學校清單",
                source_page=row.source_page, content_hash=digest,
            ))
        return identity, intro, city_intro, facts

    def get_detail(self, session_id: str, school_id: str) -> dict:
        state, candidates, contexts = self._selected_school(session_id, school_id)
        candidate = candidates[0]
        identity, intro, city_intro, all_facts = self._information_for_school(candidate, candidates)
        city = verified_city(candidate, intro.facts) if intro else None
        research_job = self.school_store.get_detail_research_job_by_version(
            session_id, school_id, self._version_key(session_id, school_id, candidates),
        )
        estimate = (research_job or {}).get("monthly_living_estimate") or {}
        monthly_total = city_monthly_total(
            candidate.country, city, all_facts, as_of=date.today(),
            estimate_range=EstimateRange.model_validate(estimate["range"]) if estimate.get("range") else None,
            estimate_basis=estimate.get("basis"),
        )
        facts = [fact.model_dump(mode="json") for fact in all_facts]
        detail_summary = self.summary_service.detail_lookup(school_id, all_facts)
        if identity.identity_key and (detail_summary is None or "overview" not in detail_summary.sections):
            prior = self.summary_service.lookup(identity.identity_key, all_facts, school_name=candidate.name)
            overview_ids = {fact.id for fact in all_facts if fact.field == "overview" and fact.status == "usable"}
            introduction = next((sentence for sentence in (prior.sentences if prior and prior.status == "ready" else [])
                                 if sentence.fact_ids and set(sentence.fact_ids) <= overview_ids), None)
            if introduction is not None:
                sections = {**(detail_summary.sections if detail_summary else {}), "overview": DetailSummarySentence(
                    text=introduction.text, fact_ids=introduction.fact_ids,
                )}
                detail_summary = (detail_summary.model_copy(update={"status": "ready", "sections": sections})
                                  if detail_summary else SchoolSummaryResult(
                                      status="ready", fingerprint=self.summary_service.fingerprint(all_facts),
                                      sections=sections, missing_fields=prior.missing_fields if prior else [],
                                  ))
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
                    "home_issues": home.issues,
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
        if city_intro is not None:
            for source in city_intro.sources:
                source_rows[source.source_id] = source.model_dump(mode="json")
        for item, context in zip(candidates, contexts, strict=True):
            source_rows[f"home-row:{item.document_id}:{item.source_page or 0}"] = {
                "source_id": f"home-row:{item.document_id}:{item.source_page or 0}",
                "source_type": "home_pdf", "title": item.source_filename or "交換學校清單",
                "document_id": item.document_id, "page_number": item.source_page,
                "observed_at": context["candidate"].get("document_created_at"),
            }
            for source in context["evidence_state"].get("home_sources", []):
                if source.get("reviewed") is True and source.get("document_id") != item.document_id:
                    source_rows[source["source_id"]] = {
                        "source_id": source["source_id"],
                        "source_type": "home_pdf",
                        "title": source.get("filename") or item.source_filename,
                        "content_hash": source.get("content_hash"),
                        "document_id": source.get("document_id"),
                        "observed_at": context["candidate"].get("document_created_at"),
                    }
        linked_materials = self.linked_material_pages(session_id, school_id, candidates)
        for page in linked_materials:
            source_rows[page["source_id"]] = page

        return {
            "school_id": school_id,
            "school_name": candidate.name,
            "country": candidate.country,
            "region": self._region(candidate),
            "city": city,
            "detail_summary": detail_summary.model_dump(mode="json") if detail_summary else None,
            "programs": programs,
            "facts": facts,
            "overview": sections.get("overview", []),
            "courses": sections.get("courses", []),
            "housing": sections.get("housing", []),
            "living_cost": self._living_costs(sections.get("living_cost", [])),
            "school_cost": summarize_school_costs(
                all_facts, None, date.today(),
                self.school_store.get_city_index(candidate.country, city) if city else None,
            ).model_dump(mode="json"),
            "monthly_living_total": monthly_total.model_dump(mode="json"),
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
            "linked_materials": linked_materials,
            "gaps": intro.gaps if intro is not None else ["目前沒有可引用的學校介紹資料。"],
            "warnings": intro.warnings if intro is not None else [],
            "research_progress": self._research_progress(session_id, school_id),
            "host_status": self._host_status(session_id, school_id, state, candidates, contexts),
        }

    def linked_material_pages(self, session_id: str, school_id: str,
                              candidates: list[Candidate] | None = None) -> list[dict]:
        """Only read pages explicitly linked to this session's reviewed candidate IDs."""
        candidates = candidates or self.selected_candidates(session_id, school_id)
        documents = {item["id"]: item for item in self.store.get_documents(session_id)}
        records: list[dict] = []
        seen: set[tuple[str, int]] = set()
        for candidate in candidates:
            for link in self.store.get_school_document_links(session_id, candidate.id):
                document = documents.get(link["document_id"])
                if not document or document["document_type"] != "school_material":
                    continue
                try:
                    sections = pdf_page_sections(self.store.document_path(session_id, document["id"]).read_bytes())
                except (OSError, ValueError):
                    continue
                for section in sections:
                    key = (document["id"], section.page)
                    if (key in seen or section.page < link["first_page"]
                        or section.page > link["last_page"] or not section.exact_text.strip()):
                        continue
                    seen.add(key)
                    records.append({
                        "source_id": f"uploaded-school:{document['id']}:p{section.page}",
                        "source_type": "private_school_pdf", "title": document["filename"],
                        "document_id": document["id"], "page_number": section.page,
                        "content_hash": document["sha256"], "excerpt": section.exact_text[:4000],
                        "observed_at": document["created_at"],
                    })
        return records

    def get_comparison(self, session_id: str) -> dict:
        """Summarize the same versioned evidence used by each selected detail page."""
        selection = self.get_selection(session_id)
        started = set(selection["researched_school_ids"])
        rows = []
        for school_id in selection["school_ids"]:
            if school_id not in started:
                continue
            detail = self.get_detail(session_id, school_id)
            topic_rows = {}
            for field, label in (("courses", "課程"), ("housing", "住宿"),
                                 ("transport", "交通"), ("support_services", "學生支援")):
                facts = detail["other_facts"].get(field, []) if field == "support_services" else detail[field]
                usable = next((fact for fact in facts if fact["status"] == "usable"), None)
                stale = next((fact for fact in facts if fact["status"] == "stale"), None)
                selected = usable or stale
                summary = (detail["detail_summary"] or {}).get("sections", {}).get(field, {})
                summary_text = str(summary.get("text") or "")
                linked = next((fact for fact in facts if fact["id"] in summary.get("fact_ids", [])
                               and fact["status"] == "usable"), None)
                quote_fact = linked or selected
                topic_rows[field] = {
                    "status": "available" if usable else "reference" if stale else "missing",
                    "summary": summary_text if selected and summary_text else None,
                    "reason": None if usable else "資料年度未明或已過期，僅供參考。" if stale else f"尚無可核對的{label}資料。",
                    "source_ids": [selected["source_id"]] if selected else [],
                    "document_year": selected["document_year"] if selected else None,
                    "observed_at": selected["observed_at"] if selected else None,
                    "source_quotes": [{
                        "excerpt": quote_fact["excerpt"],
                        "excerpt_zh_hant": quote_fact.get("excerpt_zh_hant"),
                        "title": quote_fact["source_title"],
                        "url": quote_fact["source_url"],
                        "relation": "exact" if linked else "same_topic",
                    }] if quote_fact and quote_fact.get("excerpt") else [],
                }
            programs = detail["programs"]
            home_statuses = {item["home_status"] for item in programs}
            home_status = "fail" if "fail" in home_statuses else "unknown" if "unknown" in home_statuses else "pass"
            source_ids = [f"home-row:{item['source']['document_id']}:{item['source'].get('page') or 0}"
                          for item in programs if item["source"].get("document_id")]
            topic_rows["programs"] = {
                "status": "available" if programs else "missing",
                "summary": "、".join(item["program"] or "交換方案" for item in programs) if programs else None,
                "reason": None if programs else "交換學校清單未提供方案。",
                "source_ids": source_ids,
                "document_year": None,
                "observed_at": None,
            }
            monthly_total = detail["monthly_living_total"]
            has_total = monthly_total["origin"] != "unavailable"
            amount = (monthly_total["lower"] if monthly_total["lower"] == monthly_total["upper"]
                      else f"{monthly_total['lower']}–{monthly_total['upper']}") if has_total else None
            topic_rows["living_cost"] = {
                "status": "available" if monthly_total["origin"] == "source" else "reference" if has_total else "missing",
                "summary": f"{monthly_total['currency']} {amount}／月" if has_total else None,
                "reason": monthly_total["note"],
                "source_ids": [monthly_total["source_id"]] if monthly_total["source_id"] else [],
                "document_year": monthly_total["document_year"],
                "observed_at": None,
                "monthly_living_total": monthly_total,
            }
            data_fingerprint = [
                (fact["id"], fact["status"], fact["content_hash"]) for fact in detail["facts"]
            ]
            data_version = hashlib.sha256(json.dumps({"facts": data_fingerprint,
                "programs": [(item["candidate_id"], item["home_status"]) for item in programs],
                "cost": monthly_total, "research": detail["research_progress"]},
                sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
            rows.append({
                "school_id": school_id, "school_name": detail["school_name"],
                "country": detail["country"], "city": detail["city"],
                "data_version": data_version, "home_status": home_status,
                "host_status": detail["host_status"]["status"],
                "source_index": {source["source_id"]: number for number, source in enumerate(detail["sources"], 1)},
                "topics": topic_rows, "research_progress": detail["research_progress"],
            })
        return {"selection_version": selection["selection_version"], "schools": rows}

    def start_research(self, session_id: str, school_id: str) -> dict:
        _state, candidates, _contexts = self._selected_school(session_id, school_id)
        version_key = self._version_key(session_id, school_id, candidates)
        existing = self.school_store.get_detail_research_job_by_version(
            session_id, school_id, version_key
        )
        if existing is not None:
            return self._job_response(existing, reused=True)
        try:
            job, created = self.school_store.create_detail_research_job(
                session_id, school_id, version_key, self._queued_job_data()
            )
        except SchoolSelectionError as exc:
            raise SchoolDetailError(str(exc), 409) from exc
        return self._job_response(job, reused=not created)

    @staticmethod
    def _queued_job_data() -> dict:
        return {"status": "queued", "phase": "queued", "processed_schools": 0,
                "total_schools": 1, "gaps": [], "activity": [], "current_activity": None}

    def get_selection(self, session_id: str) -> dict:
        candidates = [Candidate.model_validate(row) for row in self.store.get_reviewed_candidates(session_id)]
        stored = self.school_store.get_detail_selection(session_id)
        exploration = self.school_store.latest_exploration_job(session_id)
        if stored is not None and exploration and stored["selection_version"] != exploration.get("selection_version"):
            return {"selection_version": exploration.get("selection_version"), "revision": 0,
                    "school_ids": [], "schools": [],
                    "researched_school_ids": stored["researched_school_ids"],
                    "remaining_slots": stored["remaining_slots"]}
        if stored is not None:
            names = {school_identity_key(item): item.name for item in candidates}
            return {**stored, "schools": [
                {"school_id": school_id, "school_name": names.get(school_id, school_id)}
                for school_id in stored["school_ids"]
            ]}
        return {"selection_version": exploration.get("selection_version") if exploration else None,
                "revision": 0, "school_ids": [], "schools": [],
                "researched_school_ids": [], "remaining_slots": 5}

    def save_selection(self, session_id: str, selection_version: str,
                       expected_revision: int, school_ids: list[str]) -> dict:
        exploration = self.school_store.latest_exploration_job(session_id)
        if exploration is None or exploration.get("selection_version") != selection_version:
            raise SchoolDetailError("選校資料版本已更新，請重新載入 Step 4。", 409)
        for school_id in school_ids:
            self._selected_school(session_id, school_id)
        try:
            return self.school_store.save_detail_selection(
                session_id, selection_version, expected_revision, school_ids
            )
        except SchoolSelectionError as exc:
            raise SchoolDetailError(str(exc), 409) from exc

    def start_batch(self, session_id: str, selection_version: str) -> dict:
        selection = self.get_selection(session_id)
        exploration = self.school_store.latest_exploration_job(session_id)
        if exploration is None or exploration.get("selection_version") != selection_version:
            raise SchoolDetailError("Step 2 選校或 Step 3 資料已更新，請回 Step 4 重新確認。", 409)
        school_ids = selection["school_ids"]
        if not school_ids:
            raise SchoolDetailError("請先在 Step 4 選擇至少一間學校。", 409)
        jobs = []
        for school_id in school_ids:
            candidates = self._selected_school(session_id, school_id)[1]
            jobs.append((school_id, self._version_key(session_id, school_id, candidates), self._queued_job_data()))
        try:
            reserved = self.school_store.create_detail_research_jobs_batch(
                session_id, selection_version, jobs
            )
        except SchoolSelectionError as exc:
            raise SchoolDetailError(str(exc), 409) from exc
        return {"selection": self.get_selection(session_id),
                "jobs": [self._job_response(job, reused=not created) for job, created in reserved],
                "max_concurrency": 2}

    def run_batch(self, session_id: str, jobs: list[dict]) -> None:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.run_research, session_id, job["school_id"], job["job_id"])
                       for job in jobs if job["status"] == "queued"]
            for future in futures:
                future.result()

    def run_research(self, session_id: str, school_id: str, job_id: str) -> dict:
        job = self.school_store.get_detail_research_job(session_id, school_id, job_id)

        def record_activity(stage: str, status: str, detail: str) -> None:
            current = self.school_store.get_detail_research_job(session_id, school_id, job_id)
            now = datetime.now(UTC).isoformat()
            history = list(current.get("activity") or [])
            event = {"stage": stage, "status": status, "detail": detail,
                     "created_at": now, "updated_at": now}
            if history and history[-1].get("stage") == stage:
                event["created_at"] = history[-1].get("created_at", now)
                history[-1] = event
            else:
                history.append(event)
            self.school_store.update_detail_research_job(
                session_id, school_id, job_id,
                {"activity": history[-80:], "current_activity": event},
            )

        def current_candidates() -> list[Candidate]:
            try:
                candidates = self._selected_school(session_id, school_id)[1]
            except SchoolDetailError as exc:
                raise _DetailSelectionChanged from exc
            if self._version_key(session_id, school_id, candidates) != job["version_key"]:
                raise _DetailSelectionChanged
            return candidates

        try:
            current_candidates()
            if not self.school_store.claim_detail_research_job(session_id, school_id, job_id):
                return self.school_store.get_detail_research_job(session_id, school_id, job_id)
            candidates = current_candidates()
            representative = candidates[0]
            identity = make_school_identity(representative.country, representative.name)
            research_id = identity.identity_key or school_id
            record_activity("prepare", "complete", "已確認選校版本，開始整理學校資料。")

            def update_topic(field: str, status: str, outcome: dict | None = None) -> None:
                current = self.school_store.get_detail_research_job(session_id, school_id, job_id)
                topic_outcomes = dict(current.get("topic_outcomes") or {})
                if outcome is not None:
                    topic_outcomes[field] = outcome
                self.school_store.update_detail_research_job(
                    session_id, school_id, job_id,
                    {"phase": field, "topic_status": status, "topic_outcomes": topic_outcomes},
                )

            result = (self.researcher(representative, research_id, update_topic, record_activity)
                      if isinstance(self.researcher, DeepSchoolResearcher)
                      else self.researcher(representative, research_id))
            researched = SchoolRankingFacts.model_validate(result)
            current_candidates()
            self._persist_research_result(researched)
            _, _, _, summary_facts = self._information_for_school(representative, candidates)
            city = verified_city(representative, [fact for fact in summary_facts if fact.field == "campus_city"])
            monthly_total = city_monthly_total(representative.country, city, summary_facts, as_of=date.today())
            if city and monthly_total.origin == "unavailable":
                try:
                    estimate = self._estimate_city_monthly_total(
                        school_id, representative, city, summary_facts,
                    )
                except (OSError, RuntimeError, ValueError, TypeError):
                    estimate = None
                if estimate:
                    self.school_store.update_detail_research_job(
                        session_id, school_id, job_id, {"monthly_living_estimate": estimate},
                    )
            record_activity("summary", "running", "正在依已核對資料整理中文摘要。")
            summary = self.summary_service.summarize_detail(
                school_id, representative.name, summary_facts
            )
            summary_messages = {
                "azure_unavailable": "Azure LLM 尚未設定或暫時無法使用，未產生中文摘要。",
                "generation_failed": "LLM 摘要生成失敗，尚未產生中文說明。",
                "validation_failed": "LLM 已回覆，但摘要未通過來源核對，暫不顯示。",
                "no_summary": "LLM 未產生可用的中文摘要。",
            }
            issue_labels = {
                "overview": "學校介紹", "programs": "交換方案", "courses": "課程",
                "housing": "住宿", "living_cost": "生活費", "transport": "交通",
                "student_life": "學生生活", "support_services": "學生支援",
            }
            if summary.status == "insufficient":
                summary_status = "missing"
                summary_message = "目前沒有足夠可引用的來源，尚無法產生中文摘要。"
            elif summary.status == "failed":
                summary_status = "failed"
                summary_message = summary_messages.get(
                    summary.failure_reason, "LLM 中文摘要整理失敗，尚未產生可引用的說明。"
                )
            elif summary.issues:
                summary_status = "missing"
                missing_topics = "、".join(
                    issue_labels.get(field, field) for field in summary.issues
                )
                summary_message = (
                    f"已找到來源，但以下主題未產生通過核對的中文摘要：{missing_topics}。"
                )
            else:
                summary_status = "complete"
                summary_message = "已依核對來源整理中文摘要。"
            record_activity("summary", summary_status, summary_message)
            gaps = list(getattr(researched, "gaps", []))
            if summary.status != "ready" or summary.issues:
                gaps.append(summary_message)
            if not getattr(researched, "facts", []):
                gaps.append("目前沒有可引用的深入介紹資料。")
            record_activity("result", "partial" if gaps else "complete",
                            "已整理學校資料，部分主題仍有缺口。" if gaps else "已完成學校資料整理。")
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
        except _DetailSelectionChanged:
            logger.info("Detail research selection changed for school %s", school_id)
            record_activity("result", "failed", "選校或資料版本已變更，本輪研究已停止。")
            return self.school_store.update_detail_research_job(
                session_id, school_id, job_id, {"status": "stale", "phase": "stale"}
            )
        except Exception as exc:
            logger.exception("Detail research failed for school %s", school_id)
            record_activity("result", "failed", f"深入研究失敗：{type(exc).__name__}。")
            return self.school_store.update_detail_research_job(
                session_id,
                school_id,
                job_id,
                {
                    "status": "failed",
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
        school_facts = self.information_service.get_intro_facts(identity.identity_key).facts
        city = verified_city(candidates[0], school_facts)
        city_key = city_identity_key(candidates[0].country, city) if city else None
        return [*school_facts, *(self.information_service.get_intro_facts(city_key).facts if city_key else [])]

    def conversation_version(self, session_id: str, school_id: str) -> str:
        candidates = self.selected_candidates(session_id, school_id)
        facts = self.school_facts(session_id, school_id)
        payload = {"research": self._version_key(session_id, school_id, candidates),
                   "facts": sorted((fact.id, fact.content_hash, fact.status) for fact in facts),
                   "linked_materials": sorted((page["source_id"], page["content_hash"])
                                              for page in self.linked_material_pages(session_id, school_id, candidates))}
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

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
        candidates = self._selected_school(session_id, school_id)[1]
        version_key = self._version_key(session_id, school_id, candidates)
        job = self.school_store.get_detail_research_job_by_version(session_id, school_id, version_key)
        if job is not None:
            return self._job_response(job)
        job = self.school_store.latest_detail_research_job(session_id, school_id)
        if job is not None:
            if version_key != job["version_key"] and job.get("status") != "stale":
                job = self.school_store.update_detail_research_job(
                    session_id, school_id, job["job_id"], {"status": "stale", "phase": "stale"}
                )
            return self._job_response(job)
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
        linked_versions = sorted((page["source_id"], page["content_hash"])
                                 for page in self.linked_material_pages(session_id, school_id, candidates))
        value = {
            "school_id": school_id,
            "research_pipeline_version": RESEARCH_PIPELINE_VERSION,
            "detail_research_version": DETAIL_RESEARCH_VERSION,
            "detail_summary_version": DETAIL_SUMMARY_VERSION,
            "candidates": [candidate.model_dump(mode="json") for candidate in candidates],
            "sources": sorted(source_versions, key=lambda item: item["source_id"] or ""),
            "linked_materials": linked_versions,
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

    def _estimate_city_monthly_total(
        self, school_id: str, candidate: Candidate, city: str, facts: list[SchoolFact],
    ) -> dict | None:
        from exangent.domain.exploration_ranking import ExplorationPreference

        preference = ExplorationPreference(
            id="detail-city-monthly-total", key="budget",
            value="student total monthly living costs including rent and housing",
        )
        city_key = city_identity_key(candidate.country, city)
        evidence = [EstimateEvidence(
            source_id=fact.source_id, excerpt=fact.excerpt, title=fact.source_title,
            url=fact.source_url, document_year=fact.document_year,
            status="usable" if fact.status == "usable" else "partial", city=city,
        ) for fact in facts if fact.school_id == city_key and fact.source_type == "city_web"
                    and fact.field == "living_cost"][:5]
        school = SchoolEstimateInput(
            school_id=school_id, school_name=candidate.name, country=candidate.country,
            city=city, evidence=evidence,
        )
        estimates = self.estimate_service.estimate([preference], [school])
        estimate = next((item for item in estimates if item.school_id == school_id
                         and item.preference_id == preference.id), None)
        if not estimate or not estimate.estimate_range:
            return None
        validated = city_monthly_total(
            candidate.country, city, facts, as_of=date.today(),
            estimate_range=estimate.estimate_range, estimate_basis=estimate.basis,
        )
        if validated.origin != "ai_estimate":
            return None
        return {"range": estimate.estimate_range.model_dump(mode="json"), "basis": estimate.basis}

    def _living_costs(self, costs: list[dict]) -> list[dict]:
        rates = self.school_store.latest_exchange_rate_snapshot() or ExchangeRateSnapshot(
            ecb_observed_at=None, bank_observed_at=None
        )
        result = []
        for fact in costs:
            parsed = parse_monthly_total(fact["value"], fact["excerpt"])
            estimate = None
            monthly_range = None
            if parsed is not None and fact["status"] == "usable":
                def converted(amount, parsed=parsed, fact=fact):
                    return estimate_twd(LivingCost(
                        amount=amount, currency=parsed.currency, period="month", status="usable",
                        data_date=fact.get("observed_at"), valid_period=fact.get("valid_period"),
                        source_id=fact["source_id"], excerpt=fact["excerpt"],
                    ), rates, date.today())

                lower = converted(parsed.lower)
                upper = converted(parsed.upper)
                estimate = lower.model_dump(mode="json")
                monthly_range = {
                    "lower": str(parsed.lower), "upper": str(parsed.upper),
                    "currency": parsed.currency,
                    "lower_twd": str(lower.approximate_twd) if lower.approximate_twd is not None else None,
                    "upper_twd": str(upper.approximate_twd) if upper.approximate_twd is not None else None,
                    "source_scope": "city_reference" if fact["source_type"] == "city_web" else "school",
                }
            text = f"{fact['value']} {fact['excerpt']}".casefold()
            reason = ("不含房租，不能合計為完整月生活費。"
                      if "without rent" in text or "excluding rent" in text or "不含房租" in text
                      else "項目、幣別或期間不足以確認完整月生活費。")
            result.append({**fact, "estimate": estimate, "monthly_range": monthly_range,
                           "unknown_reason": None if parsed else reason})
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
        response = {
            key: job.get(key)
            for key in (
                "job_id", "school_id", "status", "phase", "topic_status", "topic_outcomes",
                "processed_schools", "total_schools", "gaps", "activity", "current_activity", "updated_at"
            )
        } | {"reused": reused}
        if is_failed_detail_research_job(job):
            response["status"] = "failed"
        return response
