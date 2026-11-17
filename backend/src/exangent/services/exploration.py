"""Session-scoped school exploration, incremental ranking, and progress."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date
from time import sleep

import httpx

from exangent.adapters.azure.foundry_web import (
    FoundryWebSearcher,
    FoundryWebSearchUnavailable,
)
from exangent.adapters.exchange_rates import ExchangeRateProvider
from exangent.adapters.page_reader import OfficialPageReader
from exangent.adapters.school_store import ExplorationConcurrencyError, SchoolStore
from exangent.adapters.store import Store
from exangent.domain.eligibility import evaluate_home
from exangent.domain.exploration_ranking import (
    CandidateHomeResult,
    ExplorationSnapshot,
    SchoolRankingFacts,
    build_ranking_snapshot,
    rerank,
    school_identity_key,
)
from exangent.domain.models import (
    AdvisorState,
    Candidate,
    ConfirmedPreference,
    Requirement,
)
from exangent.domain.school_identity import make_school_identity
from exangent.domain.school_information import SchoolSource
from exangent.domain.source_trust import is_usable_host_url
from exangent.services.advisor import AdvisorRequestError, AdvisorService
from exangent.services.document_ingestion import auto_classify_home_requirement
from exangent.services.school_information import SchoolInformationService

BATCH_SIZE = 20
RESEARCH_WORKERS = 2
RESEARCH_PIPELINE_VERSION = 3


class ExplorationError(RuntimeError):
    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code


class SelectedSchoolResearcher:
    """Read selected-school material and relevant public pages into sourced facts."""

    def __init__(
        self,
        school_store: SchoolStore,
        *,
        information_service: SchoolInformationService | None = None,
        web_searcher=None,
        page_reader=None,
        today: date | None = None,
    ):
        self.school_store = school_store
        self.information_service = information_service or SchoolInformationService(school_store)
        self.web_searcher = web_searcher or FoundryWebSearcher()
        self.page_reader = page_reader or OfficialPageReader()
        self.today = today or date.today()

    def __call__(self, candidate: Candidate, school_id: str) -> SchoolRankingFacts:
        identity = make_school_identity(candidate.country, candidate.name)
        if identity.identity_key is None:
            return SchoolRankingFacts(
                gaps=["候選清單中的學校名稱或國家無法可靠對應介紹資料。"]
            )

        material_indexes = self.school_store.find_materials(candidate.country, candidate.name)
        for material in material_indexes:
            if material.status != "indexed" or not material.page_numbers:
                continue
            source_school_id = material.identity_key or identity.identity_key
            for page_number in material.page_numbers:
                material_source_id = hashlib.sha256(
                    f"{material.root_key}\0{material.relative_path}\0{page_number}\0{material.sha256}".encode()
                ).hexdigest()
                source = SchoolSource(
                    source_id=f"school-material:{material_source_id}",
                    source_type="school_material",
                    school_id=source_school_id,
                    school_name=material.school_name or candidate.name,
                    country=material.country or candidate.country,
                    aliases=material.aliases,
                    campus_name=self._candidate_campus(candidate),
                    content_hash=material.sha256,
                    relative_path=material.relative_path,
                    page_number=page_number,
                    title=material.relative_path.rsplit("/", 1)[-1],
                    document_year=material.data_year,
                )
                self.information_service.extract_school_facts(source_school_id, source)

        cached = self.information_service.get_intro_facts(identity.identity_key)
        available_fields = {fact.field for fact in cached.facts if fact.status == "usable"}
        last_search = self.school_store.last_public_search_attempt(identity.identity_key)
        introduction_fields = {
            "overview", "programs", "courses", "housing", "living_cost", "transport", "student_life"
        }
        if not introduction_fields.issubset(available_fields) and last_search != self.today:
            self._search_public_pages(candidate, identity.identity_key)
            cached = self.information_service.get_intro_facts(identity.identity_key)

        gaps = list(cached.gaps)
        warnings = list(cached.warnings)
        return SchoolRankingFacts(
            facts=cached.facts,
            sources=cached.sources,
            exchange_rates=self.school_store.latest_exchange_rate_snapshot(),
            as_of=self.today,
            gaps=list(dict.fromkeys(gaps)),
            warnings=list(dict.fromkeys(warnings)),
        )

    def _search_public_pages(self, candidate: Candidate, school_id: str) -> None:
        aliases = self._candidate_aliases(candidate)
        search_name = aliases[1] if len(aliases) > 1 else candidate.name
        query = (
            f'"{search_name}" {candidate.country} official university '
            "exchange student courses housing student life transportation living costs"
        )
        self.school_store.clear_school_information_gap(school_id, "public_search_unavailable")
        self.school_store.clear_school_information_gap(school_id, "public_search_no_pages")
        for attempt in range(2):
            try:
                results = self.web_searcher.search(query)
                break
            except FoundryWebSearchUnavailable as exc:
                if exc.retryable and attempt == 0:
                    sleep(2)
                    continue
                self.school_store.set_school_information_gap(
                    school_id,
                    "public_search_unavailable",
                    "公開網頁搜尋目前無法使用，尚無法補充學校介紹。",
                )
                return
        campus = self._candidate_campus(candidate)
        attempted_pages = 0
        for result in results[:3]:
            url = str(result.get("url", "")).strip()
            if not url or not is_usable_host_url(url):
                continue
            attempted_pages += 1
            title = str(result.get("title") or "學校相關公開網頁")[:300]
            source_digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
            source = SchoolSource(
                source_id=f"school-web:{source_digest}",
                source_type="general_web",
                school_id=school_id,
                school_name=candidate.name,
                country=candidate.country,
                aliases=aliases,
                campus_name=campus,
                url=url,
                title=title,
                observed_at=self.today,
            )
            # SchoolInformationService rechecks HTTPS, redirects, school identity,
            # excerpt support, dates, and source hash before any fact is retained.
            self.information_service.extract_school_facts(school_id, source)
        if attempted_pages == 0:
            self.school_store.set_school_information_gap(
                school_id,
                "public_search_no_pages",
                "已搜尋公開網頁，但沒有找到可安全讀取的相關學校頁面。",
            )
        if not self.school_store.has_retryable_school_information_gap(school_id):
            self.school_store.record_public_search_attempt(school_id, self.today)

    @staticmethod
    def _candidate_aliases(candidate: Candidate) -> list[str]:
        aliases = [candidate.name]
        for header, value in candidate.raw_cells.items():
            label = "".join(header.casefold().split())
            if (
                ("學校" in label and "英文" in label)
                or ("english" in label and ("school" in label or "university" in label))
            ) and value.strip():
                aliases.append(value.strip())
        return list(dict.fromkeys(aliases))

    @staticmethod
    def _candidate_campus(candidate: Candidate) -> str | None:
        for header, value in candidate.raw_cells.items():
            if header.strip().casefold() in {"campus", "campus name", "校區", "校区"} and value.strip():
                return value.strip()
        return None


class ExplorationService:
    def __init__(
        self,
        store: Store,
        school_store: SchoolStore,
        *,
        researcher: Callable[[Candidate, str], SchoolRankingFacts] | None = None,
        advisor_service: AdvisorService | None = None,
        rate_provider: ExchangeRateProvider | None = None,
    ):
        self.store = store
        self.school_store = school_store
        self.researcher = researcher or SelectedSchoolResearcher(school_store)
        self.advisor_service = advisor_service
        self.rate_provider = rate_provider or ExchangeRateProvider()

    def start(self, session_id: str) -> dict:
        state, candidates, home_results, source_versions, selection_version = self._current_selection(session_id)
        if not candidates:
            raise ExplorationError("請先在 Step 2 選取合作學校。")
        groups = self._group(home_results)
        version_key = self._version_key(selection_version, state.summary_revision)
        existing = self.school_store.get_exploration_job_by_version(session_id, version_key)

        prompts = [
            prompt
            for entry in home_results
            for prompt in entry.result.supplemental_prompts
        ]
        if prompts and self.advisor_service is not None:
            try:
                self.advisor_service.queue_home_screening_prompts(session_id, prompts)
            except AdvisorRequestError:
                # The confirmed facts still yield a safe unknown result; Step 3
                # can recover from the explicit prompts embedded in the ranking.
                pass

        initial = build_ranking_snapshot(
            home_results,
            {},
            state.confirmed_preferences or ConfirmedPreference(),
            source_versions,
            selection_version,
        )
        initial_weights = {
            preference.id: preference.default_weight for preference in initial.preferences
        }
        if existing is not None and existing.get("status") == "stale":
            valid_weight_ids = set(initial_weights)
            initial_weights.update(
                {
                    key: value
                    for key, value in existing.get("weights", {}).items()
                    if key in valid_weight_ids and type(value) is int and 0 <= value <= 5
                }
            )
        job_data = {
            "status": "queued",
            "phase": "screening",
            "selection_version": selection_version,
            "summary_revision": state.summary_revision,
            "total_schools": len(groups),
            "processed_schools": 0,
            "batch_size": BATCH_SIZE,
            "batch_history": [],
            "outcomes": [self._initial_outcome(group, home_results) for group in groups],
            "gaps": [],
            "home_results": [entry.model_dump(mode="json") for entry in home_results],
            "groups": groups,
            "facts_by_school": {},
            "source_versions": source_versions,
            "weights": initial_weights,
            "confirmed_preferences": (
                state.confirmed_preferences.model_dump(mode="json")
                if state.confirmed_preferences
                else {"factors": []}
            ),
            "snapshot_id": initial.snapshot_id,
        }
        if existing is not None:
            if existing.get("status") == "stale":
                job = self.school_store.restart_stale_exploration_job(
                    session_id, existing["job_id"], version_key, job_data
                )
                created = True
            else:
                existing["reused"] = True
                return self._start_response(existing)
        else:
            job, created = self.school_store.create_exploration_job(
                session_id, version_key, job_data
            )
        try:
            self.school_store.get_exploration_snapshot(session_id, job["job_id"])
            has_snapshot = True
        except KeyError:
            has_snapshot = False
        if created or not has_snapshot:
            self._persist_snapshot(session_id, job["job_id"], initial, initial_weights)
        job["reused"] = not created
        return self._start_response(job)

    def run_job(self, session_id: str, job_id: str) -> dict:
        job = self.school_store.get_exploration_job(session_id, job_id)
        if not self._is_current(session_id, job):
            return self.school_store.update_exploration_job(
                session_id, job_id, {"status": "stale", "phase": "stale"}
            )
        if not self.school_store.claim_exploration_job(session_id, job_id):
            return self.school_store.get_exploration_job(session_id, job_id)

        job = self.school_store.get_exploration_job(session_id, job_id)
        lease_token = job["lease_token"]
        home_results = [CandidateHomeResult.model_validate(item) for item in job["home_results"]]
        results_by_id = {entry.candidate.id: entry for entry in home_results}
        facts_by_school = {
            key: SchoolRankingFacts.model_validate(value)
            for key, value in job.get("facts_by_school", {}).items()
        }
        batch_history = list(job.get("batch_history", []))
        outcomes_by_school = {item["school_id"]: item for item in job.get("outcomes", [])}
        groups = list(job.get("groups", []))

        for offset in range(0, len(groups), BATCH_SIZE):
            if not self._is_current(session_id, job):
                return self.school_store.update_exploration_job(
                    session_id, job_id, {"status": "stale", "phase": "stale"}
                )
            batch = groups[offset : offset + BATCH_SIZE]
            pending = [group for group in batch if not self._research_finished(outcomes_by_school[group["school_id"]])]
            with ThreadPoolExecutor(max_workers=RESEARCH_WORKERS) as pool:
                active = {}
                queue = iter(pending)

                def submit_next(queue=queue, active=active) -> bool:
                    try:
                        group = next(queue)
                    except StopIteration:
                        return False
                    outcome = outcomes_by_school[group["school_id"]]
                    outcomes_by_school[group["school_id"]] = {**outcome, "research_status": "searching"}
                    self.school_store.update_exploration_job(
                        session_id, job_id,
                        {"outcomes": list(outcomes_by_school.values())},
                        lease_token=lease_token,
                    )
                    representative = self._representative(group, results_by_id)
                    active[pool.submit(self._research_group, group, representative, results_by_id)] = (
                        group, representative
                    )
                    return True

                for _ in range(RESEARCH_WORKERS):
                    submit_next()
                while active:
                    completed, _ = wait(active, return_when=FIRST_COMPLETED)
                    for future in completed:
                        group, representative = active.pop(future)
                        school_id = group["school_id"]
                        try:
                            researched = future.result()
                            if researched is None:
                                status = "skipped"
                            else:
                                researched = self._attach_rates_if_needed(researched, job)
                                if not researched.facts and not researched.gaps:
                                    researched.gaps.append("目前沒有可引用的學校介紹資料。")
                                facts_by_school[school_id] = researched
                                information_key = (
                                    make_school_identity(
                                        representative.candidate.country, representative.candidate.name
                                    ).identity_key if representative is not None else None
                                ) or school_id
                                status = (
                                    "researched" if researched.facts
                                    else "research_failed" if self.school_store.has_school_research_failure(information_key)
                                    else "no_verified_facts"
                                )
                                if representative is not None:
                                    job.setdefault("gaps", []).extend(
                                        {"school_id": school_id, "candidate_id": representative.candidate.id, "detail": detail}
                                        for detail in researched.gaps
                                    )
                        except (OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error):
                            status = "research_failed"
                            facts_by_school[school_id] = SchoolRankingFacts(
                                gaps=["此校資料研究失敗，已保留其他學校結果。"]
                            )
                            job.setdefault("gaps", []).append({
                                "school_id": school_id,
                                "candidate_id": representative.candidate.id if representative else "",
                                "detail": "此校資料研究失敗，已保留其他學校結果。",
                            })
                        outcomes_by_school[school_id] = {
                            **outcomes_by_school[school_id],
                            "status": status,
                            "research_status": status,
                            "fact_count": len(facts_by_school[school_id].facts) if school_id in facts_by_school else 0,
                        }
                        job["processed_schools"] = sum(
                            self._research_finished(outcome) for outcome in outcomes_by_school.values()
                        )
                        job["outcomes"] = list(outcomes_by_school.values())
                        job["facts_by_school"] = {
                            key: value.model_dump(mode="json") for key, value in facts_by_school.items()
                        }
                        try:
                            self.school_store.update_exploration_job(
                                session_id, job_id,
                                {key: job[key] for key in ("processed_schools", "outcomes", "gaps", "facts_by_school")},
                                lease_token=lease_token,
                            )
                        except ExplorationConcurrencyError:
                            return self.school_store.get_exploration_job(session_id, job_id)
                        if not self._is_current(session_id, job):
                            return self.school_store.update_exploration_job(
                                session_id, job_id, {"status": "stale", "phase": "stale"}
                            )
                        snapshot, weights = self._make_snapshot(session_id, job, home_results, facts_by_school)
                        try:
                            self._persist_snapshot(
                                session_id, job_id, snapshot, weights, lease_token=lease_token
                            )
                        except ExplorationConcurrencyError:
                            return self.school_store.get_exploration_job(session_id, job_id)
                        submit_next()

            if len(batch_history) <= offset // BATCH_SIZE:
                batch_history.append(len(batch))
                job["batch_history"] = batch_history
                self.school_store.update_exploration_job(
                    session_id, job_id, {"batch_history": batch_history}, lease_token=lease_token
                )

        failed = any(outcome.get("research_status") == "research_failed" for outcome in outcomes_by_school.values())
        final_status = "partial" if failed else "complete"
        final = self.school_store.update_exploration_job(
            session_id,
            job_id,
            {
                "status": final_status,
                "phase": "complete",
                "processed_schools": len(groups),
                "batch_history": batch_history,
                "outcomes": list(outcomes_by_school.values()),
                "facts_by_school": {
                    key: value.model_dump(mode="json") for key, value in facts_by_school.items()
                },
            },
            lease_token=lease_token,
        )
        if self._is_current(session_id, final):
            snapshot, weights = self._make_snapshot(session_id, final, home_results, facts_by_school)
            self._persist_snapshot(session_id, job_id, snapshot, weights, lease_token=lease_token)
        else:
            return self.school_store.update_exploration_job(
                session_id, job_id, {"status": "stale", "phase": "stale"}
            )
        return self.school_store.get_exploration_job(session_id, job_id)

    @staticmethod
    def _research_finished(outcome: dict) -> bool:
        return outcome.get("research_status", outcome.get("status")) in {
            "researched", "no_verified_facts", "research_failed", "skipped"
        }

    def _research_group(self, group: dict, representative, results_by_id) -> SchoolRankingFacts | None:
        if representative is None or not any(
            results_by_id[item].result.status != "unmet" for item in group["candidate_ids"]
        ):
            return None
        return SchoolRankingFacts.model_validate(
            self.researcher(representative.candidate, group["school_id"])
        )

    def get_job(self, session_id: str, job_id: str) -> dict:
        job = self.school_store.get_exploration_job(session_id, job_id)
        if job.get("status") not in {"stale", "failed"} and not self._is_current(session_id, job):
            job = self.school_store.update_exploration_job(
                session_id, job_id, {"status": "stale", "phase": "stale"}
            )
        try:
            ranking_revision = self.school_store.get_exploration_snapshot(session_id, job_id)["revision"]
        except KeyError:
            ranking_revision = 0
        return {
            key: job.get(key)
            for key in (
                "job_id", "status", "phase", "processed_schools", "total_schools",
                "batch_size", "batch_history", "outcomes", "gaps", "created_at", "updated_at",
                "lease_until",
            )
        } | {"ranking_revision": ranking_revision}

    def get_ranking(self, session_id: str) -> dict:
        job = self.school_store.latest_exploration_job(session_id)
        if job is None:
            raise KeyError("exploration ranking not found")
        if job.get("status") not in {"stale", "failed"} and not self._is_current(session_id, job):
            job = self.school_store.update_exploration_job(
                session_id, job["job_id"], {"status": "stale", "phase": "stale"}
            )
        snapshot = self.school_store.get_exploration_snapshot(session_id, job["job_id"])
        ranking = dict(snapshot["ranking"])
        ranking.update(
            {
                "snapshot_id": snapshot["snapshot_id"],
                "revision": snapshot["revision"],
                "job_id": job["job_id"],
                "status": job["status"],
                "provisional": job["status"] in {"queued", "running"},
                "selection_version": job["selection_version"],
                "preferences": snapshot.get("ranking_snapshot", {}).get("preferences", []),
                "home_rules_missing": bool(job["home_results"]) and all(
                    "home_rules_missing" in item["result"].get("issues", [])
                    for item in job["home_results"]
                ),
            }
        )
        return self._add_host_statuses(session_id, ranking)

    def update_weights(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        expected_revision: int,
        weights: dict[str, int],
    ) -> dict:
        job = self.school_store.latest_exploration_job(session_id)
        if job is None:
            raise KeyError("exploration ranking not found")
        if job.get("status") == "stale" or not self._is_current(session_id, job):
            self.school_store.update_exploration_job(
                session_id, job["job_id"], {"status": "stale", "phase": "stale"}
            )
            raise ExplorationError("目前選校或 Step 3 摘要已變更，請重新開始探索。", 409)
        stored = self.school_store.get_exploration_snapshot(session_id, job["job_id"])
        if snapshot_id != stored["snapshot_id"] or expected_revision != stored["revision"]:
            raise ExplorationError("排名版本已更新，請重新載入後再調整權重。", 409)
        try:
            snapshot = ExplorationSnapshot.model_validate(stored["ranking_snapshot"])
            ranked = rerank(snapshot, weights)
        except ValueError as exc:
            raise ExplorationError(str(exc), 422) from exc
        try:
            updated = self.school_store.update_exploration_weights(
                session_id,
                job["job_id"],
                snapshot_id=snapshot_id,
                expected_revision=expected_revision,
                weights=ranked.weights,
                ranking=ranked.model_dump(mode="json"),
            )
        except ExplorationConcurrencyError as exc:
            raise ExplorationError(str(exc), 409) from exc
        return self._ranking_response(session_id, job, updated)

    def _current_selection(self, session_id: str):
        state_data = self.store.get_advisor_state(session_id)
        if state_data is None:
            raise ExplorationError("請先完成 Step 3 摘要確認。", 409)
        state = AdvisorState.model_validate(state_data)
        # A newly confirmed Step 3 summary remains in review until the legacy
        # official-source workflow runs; Step 4 only needs its confirmed revision.
        if (
            state.confirmed_facts is None
            or state.confirmed_at is None
            or state.confirmed_revision != state.summary_revision
            or state.pending_confirmation
            or state.phase not in {"review", "ready", "follow_up"}
        ):
            raise ExplorationError("請先確認目前版本的 Step 3 摘要。", 409)
        candidates = [Candidate.model_validate(item) for item in self.store.get_reviewed_candidates(session_id)]
        home_results: list[CandidateHomeResult] = []
        source_versions: dict[str, str] = {
            "confirmed_summary": str(state.summary_revision),
            "research_pipeline": str(RESEARCH_PIPELINE_VERSION),
        }
        documents: dict[str, dict] = {}
        for candidate in candidates:
            context = self.store.get_candidate_eligibility_context(session_id, candidate.id)
            candidate = Candidate.model_validate(context["candidate"])
            result = evaluate_home(
                state.confirmed_facts,
                candidate,
                [
                    auto_classify_home_requirement(Requirement.model_validate(rule))
                    for rule in context["home_rules"]
                ],
                context["evidence_state"],
            )
            home_results.append(CandidateHomeResult(candidate=candidate, result=result))
            for source in context["evidence_state"].get("home_sources", []):
                if source.get("reviewed") is not True:
                    continue
                source_id, content_hash = source.get("source_id"), source.get("content_hash")
                if source_id and content_hash:
                    source_versions[source_id] = content_hash
                    documents[source_id] = {
                        "content_hash": content_hash,
                        "review_revision": source.get("review_revision"),
                    }
        selected_payload = {
            "candidates": [entry.candidate.model_dump(mode="json") for entry in home_results],
            "documents": dict(sorted(documents.items())),
            "summary_revision": state.summary_revision,
            "confirmed_revision": state.confirmed_revision,
            "confirmed_facts": state.confirmed_facts.model_dump(mode="json"),
            "confirmed_preferences": (
                state.confirmed_preferences.model_dump(mode="json")
                if state.confirmed_preferences
                else {}
            ),
        }
        selection_version = hashlib.sha256(
            json.dumps(selected_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
                "utf-8"
            )
        ).hexdigest()
        source_versions["home_selection"] = selection_version
        source_versions["confirmed_summary"] = str(state.summary_revision)
        return state, candidates, home_results, source_versions, selection_version

    def _is_current(self, session_id: str, job: dict) -> bool:
        try:
            _state, _candidates, _home, _versions, version = self._current_selection(session_id)
        except (KeyError, ExplorationError, ValueError):
            return False
        return (
            version == job.get("selection_version")
            and job.get("version_key") == self._version_key(
                version, job.get("summary_revision")
            )
        )

    @staticmethod
    def _version_key(selection_version: str, summary_revision: int) -> str:
        payload = f"{selection_version}\0{summary_revision}\0research-v{RESEARCH_PIPELINE_VERSION}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _group(home_results: list[CandidateHomeResult]) -> list[dict]:
        groups: dict[str, list[CandidateHomeResult]] = defaultdict(list)
        for entry in home_results:
            groups[school_identity_key(entry.candidate)].append(entry)
        return [
            {
                "school_id": school_id,
                "candidate_ids": [entry.candidate.id for entry in sorted(
                    entries, key=lambda item: (item.candidate.id.casefold(), item.candidate.id)
                )],
                "school_name": entries[0].candidate.name,
                "country": entries[0].candidate.country,
            }
            for school_id, entries in sorted(groups.items())
        ]

    @staticmethod
    def _initial_outcome(group: dict, home_results: list[CandidateHomeResult]) -> dict:
        by_id = {entry.candidate.id: entry for entry in home_results}
        statuses = [
            by_id[item].result.status for item in group["candidate_ids"] if item in by_id
        ]
        home_status = (
            "met" if "met" in statuses else
            "unknown" if "unknown" in statuses else
            "unmet"
        )
        return {
            "school_id": group["school_id"],
            "school_name": group["school_name"],
            "country": group["country"],
            "candidate_ids": group["candidate_ids"],
            "status": {
                "met": "home_met",
                "unknown": "home_unknown",
                "unmet": "ineligible",
            }[home_status],
            "research_status": "pending" if home_status != "unmet" else "skipped",
            "fact_count": 0,
        }

    @staticmethod
    def _representative(group: dict, results_by_id: dict[str, CandidateHomeResult]) -> CandidateHomeResult | None:
        entries = [results_by_id[item] for item in group["candidate_ids"] if item in results_by_id]
        return next((entry for entry in entries if entry.result.status == "met"), entries[0] if entries else None)

    def _make_snapshot(
        self,
        session_id: str,
        job: dict,
        home_results: list[CandidateHomeResult],
        facts_by_school: dict[str, SchoolRankingFacts],
    ) -> tuple[ExplorationSnapshot, dict[str, int]]:
        source_versions = dict(job.get("source_versions", {}))
        for facts in facts_by_school.values():
            for source in facts.sources:
                if source.content_hash:
                    source_versions[source.source_id] = source.content_hash
            for fact in facts.facts:
                if fact.content_hash:
                    source_versions[fact.source_id] = fact.content_hash
            if facts.exchange_rates:
                source_versions["exchange_rate_snapshot"] = facts.exchange_rates.snapshot_id
        snapshot = build_ranking_snapshot(
            home_results,
            facts_by_school,
            job.get("confirmed_preferences", {"factors": []}),
            source_versions,
            job["selection_version"],
        )
        stored = self.school_store.get_exploration_snapshot(session_id, job["job_id"])
        weights = stored.get("weights", job.get("weights", {}))
        return snapshot, weights

    def _persist_snapshot(
        self,
        session_id: str,
        job_id: str,
        snapshot: ExplorationSnapshot,
        weights: dict[str, int],
        *,
        lease_token: str | None = None,
    ) -> dict:
        ranking = rerank(snapshot, weights)
        for _attempt in range(3):
            try:
                previous = self.school_store.get_exploration_snapshot(session_id, job_id)
            except KeyError:
                previous = None
            expected = previous["revision"] if previous else None
            try:
                saved = self.school_store.save_exploration_snapshot(
                    session_id,
                    job_id,
                    snapshot.snapshot_id,
                    {
                        "ranking_snapshot": snapshot.model_dump(mode="json"),
                        "ranking": ranking.model_dump(mode="json"),
                        "weights": ranking.weights,
                        "selection_version": snapshot.selection_version,
                    },
                    expected_revision=expected,
                    lease_token=lease_token,
                )
                self.school_store.update_exploration_job(
                    session_id, job_id, {"snapshot_id": snapshot.snapshot_id, "weights": ranking.weights},
                    lease_token=lease_token,
                )
                return saved
            except ExplorationConcurrencyError:
                if lease_token is not None and self.school_store.get_exploration_job(session_id, job_id).get("lease_token") != lease_token:
                    raise
                if _attempt == 2:
                    raise ExplorationError("排名在另一個分頁更新，請重新載入。", 409)
                current = self.school_store.get_exploration_snapshot(session_id, job_id)
                weights = current.get("weights", ranking.weights)
                ranking = rerank(snapshot, weights)
        raise AssertionError("snapshot persistence retry loop ended unexpectedly")

    def _attach_rates_if_needed(self, facts: SchoolRankingFacts, job: dict) -> SchoolRankingFacts:
        if facts.exchange_rates is not None or not any(
            preference.get("key") == "budget"
            for preference in self._stored_preferences(job)
        ) or not any(fact.field == "living_cost" for fact in facts.facts):
            return facts
        cached = self.school_store.latest_exchange_rate_snapshot()
        if cached is not None:
            return facts.model_copy(update={"exchange_rates": cached})
        try:
            rates = self.rate_provider.fetch_snapshot()
            self.school_store.save_exchange_rate_snapshot(rates)
            return facts.model_copy(update={"exchange_rates": rates})
        except (OSError, RuntimeError, ValueError, httpx.HTTPError):
            return facts.model_copy(
                update={"warnings": [*facts.warnings, "近期匯率無法取得，生活費預算維持未知。"]}
            )

    @staticmethod
    def _stored_preferences(job: dict) -> list[dict]:
        return (job.get("confirmed_preferences") or {}).get("factors", [])

    @staticmethod
    def _start_response(job: dict) -> dict:
        return {
            "job_id": job["job_id"],
            "status": job["status"],
            "total_schools": job["total_schools"],
            "processed_schools": job["processed_schools"],
            "batch_size": job["batch_size"],
            "snapshot_id": job.get("snapshot_id"),
            "reused": job.get("reused", False),
        }

    def _ranking_response(self, session_id: str, job: dict, snapshot: dict) -> dict:
        result = dict(snapshot["ranking"])
        result.update(
            {
                "snapshot_id": snapshot["snapshot_id"],
                "revision": snapshot["revision"],
                "job_id": job["job_id"],
                "status": job["status"],
                "provisional": job["status"] in {"queued", "running"},
                "selection_version": job["selection_version"],
                "preferences": snapshot.get("ranking_snapshot", {}).get("preferences", []),
            }
        )
        return self._add_host_statuses(session_id, result)

    def _add_host_statuses(self, session_id: str, ranking: dict) -> dict:
        default_status = {
            "status": "not_checked",
            "label": "交換校限制尚未核對",
            "reasons": [],
            "sources": [],
        }
        for group in ("all", "unknown", "ineligible"):
            for school in ranking.get(group, []):
                school["host_status"] = self.school_store.get_host_status(
                    session_id, school["school_id"]
                ) or default_status
        return ranking
