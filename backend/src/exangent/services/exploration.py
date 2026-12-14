"""Session-scoped school exploration, incremental ranking, and progress."""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date
from functools import partial
from threading import Lock
from time import sleep
from urllib.parse import urlsplit

import httpx

from exangent import config
from exangent.adapters.azure.foundry_web import (
    FoundryWebSearcher,
    FoundryWebSearchUnavailable,
)
from exangent.adapters.exchange_rates import ExchangeRateProvider
from exangent.adapters.official_pdf_reader import OfficialPdfReader
from exangent.adapters.page_reader import OfficialPageReader, PageReadError
from exangent.adapters.school_store import ExplorationConcurrencyError, SchoolStore
from exangent.adapters.store import Store
from exangent.domain.eligibility import evaluate_home
from exangent.domain.exploration_ranking import (
    CandidateHomeResult,
    ExplorationSnapshot,
    PreferenceMatch,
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
from exangent.domain.preference_estimate import EstimateEvidence, SchoolEstimateInput
from exangent.domain.preference_research import PreferenceTopicResult, ResearchIntent
from exangent.domain.ranking import (
    confirmed_preference_factors,
    parse_budget_preference,
)
from exangent.domain.school_cost import city_monthly_total, summarize_school_costs
from exangent.domain.school_identity import (
    candidate_school_aliases,
    make_school_identity,
)
from exangent.domain.school_information import (
    SchoolFact,
    SchoolSource,
    city_identity_key,
    verified_city,
)
from exangent.domain.school_list_fit import evaluate_school_list_fit
from exangent.domain.source_trust import is_usable_host_url
from exangent.domain.student_budget import parse_monthly_total
from exangent.services.advisor import AdvisorRequestError, AdvisorService
from exangent.services.document_ingestion import auto_classify_home_requirement
from exangent.services.preference_estimate import (
    ESTIMATE_PROMPT_VERSION,
    PreferenceEstimateService,
)
from exangent.services.preference_explanation import PreferenceExplanationService
from exangent.services.preference_research import (
    PLANNER_VERSION,
    PreferenceResearchPlanner,
    PreferenceResearchService,
    _safe_template,
)
from exangent.services.school_information import SchoolInformationService
from exangent.services.school_summary import SUMMARY_VERSION, SchoolSummaryService

BATCH_SIZE = 20
RESEARCH_WORKERS = 2
RESEARCH_PIPELINE_VERSION = 14
SCHOOL_LIST_FILENAME = "116exchangeschoollist-1022.pdf"
logger = logging.getLogger(__name__)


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
        preference_service: PreferenceResearchService | None = None,
        pdf_reader=None,
        today: date | None = None,
    ):
        self.school_store = school_store
        self.information_service = information_service or SchoolInformationService(school_store)
        self.web_searcher = web_searcher or FoundryWebSearcher()
        self.page_reader = page_reader or OfficialPageReader()
        self.preference_service = preference_service
        self.pdf_reader = pdf_reader
        self.today = today or date.today()
        self._city_locks: dict[str, Lock] = {}
        self._city_locks_guard = Lock()

    def __call__(
        self, candidate: Candidate, school_id: str,
        progress: Callable[[str, str, str], None] | None = None,
        intents: list[ResearchIntent] | None = None,
        previous_topics: list[PreferenceTopicResult] | None = None,
    ) -> SchoolRankingFacts:
        def report(stage: str, status: str, detail: str) -> None:
            if progress is not None:
                progress(stage, status, detail)

        identity = make_school_identity(candidate.country, candidate.name)
        if identity.identity_key is None:
            report("material", "failed", "學校名稱或國家無法可靠對應資料。")
            return SchoolRankingFacts(
                gaps=["候選清單中的學校名稱或國家無法可靠對應介紹資料。"]
            )

        report("material", "running", "正在讀取已保存的學校資料。")
        material_indexes = self.school_store.find_materials(candidate.country, candidate.name)
        material_pages = 0
        for material in material_indexes:
            if material.status != "indexed" or not material.page_numbers:
                continue
            source_school_id = material.identity_key or identity.identity_key
            for page_number in material.page_numbers:
                material_pages += 1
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
        report("material", "complete" if material_pages or cached.sources else "skipped",
               "已讀取保存的學校資料。" if material_pages or cached.sources else "沒有已保存的學校資料，將搜尋公開頁面。")
        available_fields = {fact.field for fact in cached.facts if fact.status == "usable"}
        last_search = self.school_store.last_public_search_attempt(
            identity.identity_key, pipeline_version=RESEARCH_PIPELINE_VERSION
        )
        introduction_fields = ({"overview", "campus_city"} if intents is not None else {
            "overview", "programs", "courses", "housing", "living_cost", "transport", "student_life"
        })
        if not introduction_fields.issubset(available_fields) and last_search != self.today:
            report("school_search", "running", "正在搜尋學校公開頁面。")
            self._search_public_pages(candidate, identity.identity_key, report, minimal=intents is not None)
            cached = self.information_service.get_intro_facts(identity.identity_key)
        else:
            report("school_search", "complete" if cached.sources else "missing",
                   "重用已保存來源，今天不重複搜尋。" if cached.sources
                   else "今天已查找過公開頁面，但尚無可核對來源。")
            report("source_review", "complete" if cached.sources else "missing",
                   "重用先前已核對的來源。" if cached.sources
                   else "目前沒有已核對的公開來源。")

        city = verified_city(candidate, cached.facts)
        report("city", "complete" if city else "skipped",
               f"已核對校區城市：{city}。" if city else "尚無可核對的校區城市，不能查找城市資料。")
        city_intro = None
        cost_needed = any(
            intent.metric in {"city_price_index", "monthly_student_budget"}
            for intent in intents or []
        )
        aliases = self._candidate_aliases(candidate)
        search_name = aliases[1] if len(aliases) > 1 else candidate.name
        translation_service = self.preference_service or PreferenceResearchService(
            self.school_store, information_service=self.information_service, searcher=self.web_searcher,
        )
        cost_queries = [
            (template.format(
                school=search_name, name=search_name, country=candidate.country,
                city=f'"{city}"' if city else "", campus=self._candidate_campus(candidate) or "",
            ) + " " + translation_service._english_preference(intent.text)).strip()[:350]
            for intent in intents or [] if intent.metric in {"city_price_index", "monthly_student_budget"}
            and intent.scope == "city"
            for template in intent.query_templates if _safe_template(template, "city")
        ][:3]
        if not cost_queries:
            cost_queries = None
        if cost_needed and city:
            city_key = city_identity_key(candidate.country, city)
            if city_key:
                with self._city_locks_guard:
                    lock = self._city_locks.setdefault(city_key, Lock())
                with lock:
                    city_intro = self.information_service.get_intro_facts(city_key)
                    if (city_monthly_total(candidate.country, city, city_intro.facts,
                                           as_of=self.today).origin != "source"
                            and self.school_store.last_public_search_attempt(
                                city_key, pipeline_version=RESEARCH_PIPELINE_VERSION
                            ) != self.today):
                        report("city_budget", "running", f"正在查找 {city} 的學生每月生活費。")
                        try:
                            searched = self._search_city_budget(candidate.country, city, city_key,
                                                                 queries=cost_queries)
                        except (OSError, RuntimeError, ValueError, TypeError, httpx.HTTPError, sqlite3.Error):
                            logger.exception("City cost search failed for %s; cached school facts retained", city_key)
                            searched = False
                        city_intro = self.information_service.get_intro_facts(city_key)
                        city_costs = [fact for fact in city_intro.facts if fact.field == "living_cost" and fact.status in {"usable", "stale"}]
                        cost = summarize_school_costs(city_costs, None, self.today)
                        report("city_budget", "complete" if cost.monthly_budget and cost.monthly_budget.status == "comparable"
                               else "partial" if cost.monthly_budget or cost.partial_prices
                               else "missing" if searched else "failed",
                               "已取得可比較的完整月生活費。" if cost.monthly_budget and cost.monthly_budget.status == "comparable"
                               else cost.comparison_reason if cost.monthly_budget or cost.partial_prices
                               else "未找到可核對的城市生活費數字。" if searched
                               else "城市生活費搜尋失敗，已保留其他資料。")
                    else:
                        city_costs = [fact for fact in city_intro.facts if fact.field == "living_cost" and fact.status in {"usable", "stale"}]
                        cost = summarize_school_costs(city_costs, None, self.today)
                        report("city_budget", "complete" if cost.monthly_budget and cost.monthly_budget.status == "comparable"
                               else "partial" if cost.monthly_budget or cost.partial_prices else "missing",
                               "重用已保存的完整月生活費。" if cost.monthly_budget and cost.monthly_budget.status == "comparable"
                               else f"重用已保存資料：{cost.comparison_reason}" if cost.monthly_budget or cost.partial_prices
                               else "今天已搜尋過，仍未找到可核對的城市生活費數字。")
        elif cost_needed:
            report("city_budget", "skipped", "尚未核對城市，或已取得學校可比較的月生活費。")

        preference_topics: list[PreferenceTopicResult] = []
        reusable_topics = {topic.intent.preference_id: topic for topic in previous_topics or []
                           if topic.status == "usable"}
        for intent in intents or []:
            stage = f"preference:{intent.preference_id}"
            reused = reusable_topics.get(intent.preference_id)
            if reused is not None and reused.intent == intent:
                topic = reused
            elif intent.metric in {"city_price_index", "monthly_student_budget"}:
                related = [fact for fact in (city_intro.facts if city_intro else [])
                           if fact.field == "living_cost"]
                summary = summarize_school_costs(related, None, self.today)
                index = self.school_store.get_city_index(candidate.country, city) if city else None
                status = "usable" if index or (summary.monthly_budget and summary.monthly_budget.status == "comparable") else "partial" if summary.partial_prices or summary.monthly_budget else "missing"
                topic = PreferenceTopicResult(intent=intent, status=status,
                    reason="已取得可比較的城市價格資料。" if status == "usable" else summary.comparison_reason)
            else:
                report(stage, "running", f"正在研究：{intent.topic}。")
                service = self.preference_service or PreferenceResearchService(
                    self.school_store, information_service=self.information_service,
                    searcher=self.web_searcher,
                )
                try:
                    topic = service.research(candidate, identity.identity_key, city, intent)
                except (OSError, RuntimeError, ValueError, TypeError) as exc:
                    logger.error("Preference research failed school_id=%s code=%s", school_id, type(exc).__name__)
                    topic = PreferenceTopicResult(intent=intent, status="unavailable", reason="專題搜尋暫時無法完成。")
            preference_topics.append(topic)
            report(stage, "complete" if topic.status == "usable" else "failed" if topic.status == "unavailable" else topic.status,
                   f"{intent.topic}：{topic.reason}")

        gaps = list(cached.gaps)
        warnings = list(cached.warnings)
        return SchoolRankingFacts(
            preference_research_active=intents is not None,
            facts=[*cached.facts, *(city_intro.facts if city_intro else [])],
            sources=[*cached.sources, *(city_intro.sources if city_intro else [])],
            exchange_rates=self.school_store.latest_exchange_rate_snapshot(),
            as_of=self.today,
            gaps=list(dict.fromkeys(gaps)),
            warnings=list(dict.fromkeys(warnings)),
            city=city,
            city_index=self.school_store.get_city_index(candidate.country, city) if city else None,
            preference_topics=preference_topics,
        )

    def _search_public_pages(
        self, candidate: Candidate, school_id: str,
        report: Callable[[str, str, str], None],
        *, minimal: bool = False,
    ) -> None:
        aliases = self._candidate_aliases(candidate)
        search_name = aliases[1] if len(aliases) > 1 else candidate.name
        self.school_store.clear_school_information_gap(school_id, "public_search_unavailable")
        self.school_store.clear_school_information_gap(school_id, "public_search_no_pages")
        campus = self._candidate_campus(candidate)
        attempted_pages = 0
        accepted_total = 0
        seen_urls: set[str] = set()
        queries = [
            f'"{search_name}" {candidate.country} official university campus city exchange overview',
        ]
        if not minimal:
            queries.extend([
                f'"{search_name}" {candidate.country} incoming exchange courses accommodation',
                f'"{search_name}" {candidate.country} student total monthly living costs transport',
            ])
        for search_query in queries:
            results = None
            for attempt in range(2):
                try:
                    results = self.web_searcher.search(search_query)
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
                    report("school_search", "failed", "公開網頁搜尋暫時無法使用。")
                    report("source_review", "complete" if accepted_total else "skipped",
                           f"已核對 {accepted_total} 個相關公開頁面。" if accepted_total
                           else "尚未取得可核對的公開來源。")
                    return
            accepted_pages = 0
            for result in (results or [])[:5]:
                url = str(result.get("url", "")).strip()
                if not url or url in seen_urls or not is_usable_host_url(url):
                    continue
                seen_urls.add(url)
                if urlsplit(url).path.casefold().endswith(".pdf"):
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
                report("source_review", "running", "正在讀取並核對學校相關頁面。")
                if self.information_service.extract_school_facts(school_id, source):
                    accepted_pages += 1
                    accepted_total += 1
                if accepted_pages >= 2:
                    break
            if not results or self.school_store.has_retryable_school_information_gap(school_id):
                break
        if attempted_pages == 0:
            self.school_store.set_school_information_gap(
                school_id,
                "public_search_no_pages",
                "已搜尋公開網頁，但沒有找到可安全讀取的相關學校頁面。",
            )
        report("school_search", "complete" if attempted_pages else "missing",
               f"搜尋取得 {attempted_pages} 個候選頁面。" if attempted_pages
               else "搜尋未取得可讀取的學校頁面。")
        report("source_review", "complete" if accepted_total else "missing" if attempted_pages else "skipped",
               f"已核對 {accepted_total} 個相關公開頁面。" if accepted_total
               else f"已讀取 {attempted_pages} 個候選頁面，但都未通過學校身分或原句核對。" if attempted_pages
               else "沒有候選頁面可供核對。")
        if not self.school_store.has_retryable_school_information_gap(school_id):
            self.school_store.record_public_search_attempt(
                school_id, self.today, pipeline_version=RESEARCH_PIPELINE_VERSION
            )

    def _search_school_cost(self, candidate: Candidate, school_id: str, queries: list[str]) -> None:
        seen: set[str] = set()
        verified_hosts = {
            (urlsplit(source.url).hostname or "").casefold()
            for source in self.school_store.list_school_information_sources(school_id)
            if source.url and source.content_hash
        }
        for query in queries:
            try:
                results = self.web_searcher.search(query)
            except (FoundryWebSearchUnavailable, OSError, RuntimeError):
                continue
            for result in (results or [])[:5]:
                url = str(result.get("url") or "").strip()
                if not url or url in seen or not is_usable_host_url(url):
                    continue
                seen.add(url)
                if urlsplit(url).path.casefold().endswith(".pdf"):
                    host = (urlsplit(url).hostname or "").casefold()
                    if host not in verified_hosts:
                        continue
                    try:
                        document = (self.pdf_reader or OfficialPdfReader()).read(
                            url, allowed_hosts=verified_hosts)
                    except (OSError, RuntimeError, ValueError, TypeError, PageReadError):
                        continue
                    for page in document.pages[:20]:
                        source = SchoolSource(
                            source_id="school-cost-pdf:" + hashlib.sha256(
                                f"{url}\0{page.page_number}".encode()).hexdigest()[:24],
                            source_type="general_web", school_id=school_id,
                            school_name=candidate.name, country=candidate.country,
                            aliases=self._candidate_aliases(candidate),
                            campus_name=self._candidate_campus(candidate),
                            url=document.final_url, title=str(result.get("title") or candidate.name)[:300],
                            page_number=page.page_number, content_hash=document.content_hash,
                            observed_at=self.today,
                        )
                        facts = self.information_service.extract_school_facts(
                            school_id, source, verified_text=page.text)
                        budget = summarize_school_costs(facts, None, self.today).monthly_budget
                        if budget and budget.status == "comparable":
                            return
                    continue
                source = SchoolSource(
                    source_id="school-cost:" + hashlib.sha256(url.encode()).hexdigest()[:24],
                    source_type="general_web", school_id=school_id,
                    school_name=candidate.name, country=candidate.country,
                    aliases=self._candidate_aliases(candidate),
                    campus_name=self._candidate_campus(candidate), url=url,
                    title=str(result.get("title") or "學校學生月費")[:300],
                    observed_at=self.today,
                )
                try:
                    facts = self.information_service.extract_school_facts(school_id, source)
                except (OSError, RuntimeError, ValueError, TypeError):
                    continue
                budget = summarize_school_costs(facts, None, self.today).monthly_budget
                if budget and budget.status == "comparable":
                    return

    def _search_city_budget(self, country: str, city: str, city_key: str,
                            *, queries: list[str] | None = None) -> bool:
        seen: set[str] = set()
        for query in queries if queries is not None else (
            f'"{city}" {country} university international student total monthly living costs',
            f'"{city}" {country} student service monthly living budget',
        ):
            results = None
            for attempt in range(2):
                try:
                    results = self.web_searcher.search(query)
                    break
                except FoundryWebSearchUnavailable as exc:
                    if exc.retryable and attempt == 0:
                        sleep(2)
                        continue
                    return False
            for result in (results or [])[:5]:
                url = str(result.get("url") or "").strip()
                hostname = (urlsplit(url).hostname or "").casefold()
                if (not url or url in seen or not is_usable_host_url(url)
                        or urlsplit(url).path.casefold().endswith(".pdf")
                        or hostname.endswith("numbeo.com")):
                    continue
                seen.add(url)
                digest = hashlib.sha256(f"{city_key}\0{url}".encode()).hexdigest()[:24]
                source = SchoolSource(
                    source_id=f"city-web:{digest}", source_type="city_web",
                    school_id=city_key, school_name=city, city_name=city,
                    country=country, url=url,
                    title=str(result.get("title") or "城市學生生活費")[:300],
                    observed_at=self.today,
                )
                self.information_service.extract_school_facts(city_key, source)
                if city_monthly_total(country, city, self.information_service.get_intro_facts(city_key).facts,
                                      as_of=self.today).origin == "source":
                    self.school_store.record_public_search_attempt(
                        city_key, self.today, pipeline_version=RESEARCH_PIPELINE_VERSION
                    )
                    return True
        if not self.school_store.has_retryable_school_information_gap(city_key):
            self.school_store.record_public_search_attempt(
                city_key, self.today, pipeline_version=RESEARCH_PIPELINE_VERSION
            )
        return True

    @staticmethod
    def _candidate_aliases(candidate: Candidate) -> list[str]:
        return candidate_school_aliases(candidate)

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
        summary_service: SchoolSummaryService | None = None,
        preference_planner: PreferenceResearchPlanner | None = None,
        explanation_service: PreferenceExplanationService | None = None,
        estimate_service: PreferenceEstimateService | None = None,
    ):
        self.store = store
        self.school_store = school_store
        self.researcher = researcher or SelectedSchoolResearcher(school_store)
        self.advisor_service = advisor_service
        self.rate_provider = rate_provider or ExchangeRateProvider()
        self.summary_service = summary_service or SchoolSummaryService(school_store)
        self.preference_planner = preference_planner
        self.explanation_service = explanation_service or PreferenceExplanationService()
        self.estimate_service = estimate_service
        self.estimation_enabled = estimate_service is not None or type(self.researcher) is SelectedSchoolResearcher

    def start(self, session_id: str) -> dict:
        state, candidates, home_results, source_versions, selection_version = self._current_selection(session_id)
        if not candidates:
            raise ExplorationError("請先在 Step 2 選取合作學校。")
        groups = self._group(home_results)
        version_key = self._version_key(selection_version, state.summary_revision)
        existing = self.school_store.get_exploration_job_by_version(session_id, version_key)
        prior_facts = existing.get("facts_by_school", {}) if existing else {}
        source_baseline = {}
        for group in groups:
            prior = prior_facts.get(group["school_id"], {})
            keys = self._public_source_keys(group, prior.get("city"))
            for topic in prior.get("preference_topics", []):
                keys.update(self._public_source_key(item.get("source_url"), item.get("source_id"))
                            for item in topic.get("evidence", []))
            source_baseline[group["school_id"]] = sorted(keys)
        source_fingerprint = self._public_source_fingerprint(groups, prior_facts)
        if existing is not None and existing.get("status") in {"complete", "partial", "failed"} and (
            existing.get("source_fingerprint") != source_fingerprint
        ):
            existing = self.school_store.update_exploration_job(
                session_id, existing["job_id"], {"status": "stale", "phase": "stale"}
            )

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
            "source_baseline": source_baseline,
            "source_fingerprint": source_fingerprint,
            "facts_by_school": {},
            "source_versions": source_versions,
            "weights": initial_weights,
            "confirmed_preferences": (
                state.confirmed_preferences.model_dump(mode="json")
                if state.confirmed_preferences
                else {"factors": []}
            ),
            "snapshot_id": initial.snapshot_id,
            "plan_status": "pending",
            "estimate_status": "pending" if self.estimation_enabled else "skipped",
            "attempt": 1,
            "attempt_history": [],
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
        try:
            return self._run_job(session_id, job_id)
        except KeyError:
            try:
                self.school_store.get_exploration_job(session_id, job_id)
            except KeyError:
                logger.info("Exploration background work stopped after job removal job_id=%s", job_id)
                return {"job_id": job_id, "status": "cancelled"}
            raise

    def _run_job(self, session_id: str, job_id: str) -> dict:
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
        if "research_intents" not in job:
            factors = confirmed_preference_factors(job.get("confirmed_preferences", {"factors": []}))
            if factors:
                public_schools = [{
                    "name": entry.candidate.name,
                    "country": entry.candidate.country,
                    "city": verified_city(entry.candidate, []) or "",
                    "campus": SelectedSchoolResearcher._candidate_campus(entry.candidate) or "",
                } for entry in home_results]
                try:
                    planner = self.preference_planner or PreferenceResearchPlanner()
                    planned = planner.plan(factors, public_schools)
                    job["research_intents"] = [item.model_dump(mode="json") for item in planned]
                    job["plan_status"] = "complete"
                except (OSError, RuntimeError, ValueError, TypeError) as exc:
                    logger.error("Exploration planning failed job_id=%s code=%s", job_id, type(exc).__name__)
                    job["research_intents"] = []
                    job["plan_status"] = "unavailable"
            else:
                job["research_intents"] = []
                job["plan_status"] = "skipped"
            job = self.school_store.update_exploration_job(
                session_id, job_id,
                {"research_intents": job["research_intents"], "plan_status": job["plan_status"]},
                lease_token=lease_token,
            )
        intents = [ResearchIntent.model_validate(item) for item in job.get("research_intents", [])]
        results_by_id = {entry.candidate.id: entry for entry in home_results}
        facts_by_school = {
            key: SchoolRankingFacts.model_validate(value)
            for key, value in job.get("facts_by_school", {}).items()
        }
        batch_history = list(job.get("batch_history", []))
        outcomes_by_school = {item["school_id"]: item for item in job.get("outcomes", [])}
        groups = list(job.get("groups", []))

        def activity(school_id: str, stage: str, status: str, detail: str) -> None:
            self.school_store.upsert_exploration_activity(
                job_id, school_id, stage, status, detail, lease_token=lease_token
            )

        def finalize_summary(group: dict) -> None:
            school_id = group["school_id"]
            representative = self._representative(group, results_by_id)
            if school_id not in facts_by_school or representative is None:
                return
            outcome = outcomes_by_school[school_id]
            activity(school_id, "summary", "running", "正在將已核對資料整理成中文摘要。")
            outcomes_by_school[school_id] = {**outcome, "summary_status": "summarizing"}
            self.school_store.update_exploration_job(
                session_id, job_id, {"outcomes": list(outcomes_by_school.values())},
                lease_token=lease_token,
            )
            try:
                summary_school_id = make_school_identity(
                    representative.candidate.country, representative.candidate.name
                ).identity_key or school_id
                reused = self.school_store.get_school_summary(
                    summary_school_id,
                    self.summary_service.fingerprint(facts_by_school[school_id].facts),
                    SUMMARY_VERSION,
                ) is not None
                summary = self.summary_service.summarize(
                    summary_school_id, representative.candidate.name, facts_by_school[school_id].facts
                )
                summary_status = summary.status
            except (OSError, RuntimeError, ValueError, TypeError, sqlite3.Error):
                summary_status = "failed"
                reused = False
            activity(
                school_id, "summary",
                "complete" if summary_status == "ready" else "skipped" if summary_status == "insufficient" else "failed",
                "已重用保存的中文摘要。" if reused and summary_status == "ready"
                else "已產生附來源的中文摘要。" if summary_status == "ready"
                else "沒有足夠的可核對資料可產生摘要。" if summary_status == "insufficient"
                else "中文摘要暫時無法產生，已保留可核對資料。",
            )
            outcomes_by_school[school_id] = {
                **outcomes_by_school[school_id], "summary_status": summary_status
            }
            job["outcomes"] = list(outcomes_by_school.values())
            self.school_store.update_exploration_job(
                session_id, job_id, {"outcomes": job["outcomes"]}, lease_token=lease_token
            )
            snapshot, weights = self._make_snapshot(session_id, job, home_results, facts_by_school)
            self._persist_snapshot(session_id, job_id, snapshot, weights, lease_token=lease_token)

        for group in groups:
            outcome = outcomes_by_school[group["school_id"]]
            if (self._research_finished(outcome)
                    and group["school_id"] in facts_by_school
                    and outcome.get("summary_status") not in {"ready", "insufficient", "failed"}):
                try:
                    finalize_summary(group)
                except ExplorationConcurrencyError:
                    return self.school_store.get_exploration_job(session_id, job_id)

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
                    active[pool.submit(self._research_group, group, representative, results_by_id,
                                       partial(activity, group["school_id"]), intents,
                                       facts_by_school.get(group["school_id"]))] = (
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
                        previous_estimates = facts_by_school.get(school_id, SchoolRankingFacts()).preference_estimates
                        try:
                            researched = future.result()
                            if researched is None:
                                status = "skipped"
                            else:
                                researched = self._attach_rates_if_needed(researched, job)
                                if previous_estimates and not researched.preference_estimates:
                                    researched = researched.model_copy(update={"preference_estimates": previous_estimates})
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
                        except ExplorationConcurrencyError:
                            return self.school_store.get_exploration_job(session_id, job_id)
                        except (OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
                            logger.error("Exploration school research failed job_id=%s code=%s", job_id, type(exc).__name__)
                            status = "research_failed"
                            try:
                                for step in self.school_store.list_exploration_activities(job_id).get(school_id, []):
                                    if step["status"] == "running":
                                        activity(school_id, step["stage"], "failed",
                                                 "此步驟暫時無法完成，已保留其他可核對資料。")
                            except ExplorationConcurrencyError:
                                return self.school_store.get_exploration_job(session_id, job_id)
                            facts_by_school[school_id] = SchoolRankingFacts(
                                gaps=["此校資料研究失敗，已保留其他學校結果。"],
                                preference_estimates=previous_estimates,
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
                        try:
                            if status == "researched" or status == "no_verified_facts":
                                finalize_summary(group)
                                activity(school_id, "result", "complete",
                                         "此校探索已完成，可查看已核對的學校資料。" if status == "researched"
                                         else "此校探索已完成，尚無可核對的介紹資料。")
                            else:
                                activity(school_id, "result", "skipped" if status == "skipped" else "failed",
                                         "本校條件已明確不符，未搜尋介紹。" if status == "skipped"
                                         else "此校搜尋未完成；其他學校結果已保留。")
                                outcomes_by_school[school_id]["summary_status"] = "failed"
                                job["outcomes"] = list(outcomes_by_school.values())
                                self.school_store.update_exploration_job(
                                    session_id, job_id, {"outcomes": job["outcomes"]},
                                    lease_token=lease_token,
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

        if self.estimation_enabled and job.get("estimate_status") != "complete":
            job = self.school_store.update_exploration_job(
                session_id, job_id, {"status": "running", "phase": "estimating"}, lease_token=lease_token,
            )
            preferences = build_ranking_snapshot(
                home_results, {}, job.get("confirmed_preferences", {"factors": []}),
                job.get("source_versions", {}), job["selection_version"],
            ).preferences
            if preferences:
                preference_ids = [item.id for item in preferences]
                schools = [self._estimate_input(
                    group, facts_by_school.get(group["school_id"], SchoolRankingFacts()),
                    research_status=outcomes_by_school[group["school_id"]].get("research_status"),
                    preference_ids=preference_ids,
                ) for group in groups]
                unavailable_by_school = {
                    school.school_id: set(school.research_unavailable_preference_ids)
                    for school in schools
                }
                saved_rates = self.school_store.latest_exchange_rate_snapshot()
                if saved_rates is not None:
                    schools = [school if school.exchange_rates is not None else school.model_copy(
                        update={"exchange_rates": saved_rates}
                    ) for school in schools]
                for group in groups:
                    activity(group["school_id"], "preference_estimate", "running", "正在比較已確認偏好並估計符合程度。")
                try:
                    estimator = self.estimate_service or PreferenceEstimateService()
                    estimates = estimator.estimate(preferences, schools)
                    for group in groups:
                        school_id = group["school_id"]
                        previous = facts_by_school.get(school_id, SchoolRankingFacts())
                        current = [item for item in estimates if item.school_id == school_id]
                        valid = {item.preference_id: item for item in previous.preference_estimates
                                 if item.score is not None
                                 and item.preference_id not in unavailable_by_school[school_id]}
                        valid.update({item.preference_id: item for item in current if item.score is not None})
                        merged = [valid.get(preference.id) or next(
                            (item for item in current if item.preference_id == preference.id), None
                        ) for preference in preferences]
                        facts_by_school[school_id] = previous.model_copy(update={
                            "preference_estimates": [item for item in merged if item is not None],
                            "exchange_rates": previous.exchange_rates or saved_rates,
                        })
                        activity(school_id, "preference_estimate", "complete",
                                 "已保存逐項偏好預估；無合理估計的項目保留未知。")
                    job["estimate_status"] = "complete"
                except (OSError, RuntimeError, ValueError, TypeError) as exc:
                    logger.error("Exploration preference estimation failed job_id=%s code=%s", job_id, type(exc).__name__)
                    job["estimate_status"] = "failed"
                    for group in groups:
                        activity(group["school_id"], "preference_estimate", "failed", "偏好預估暫時失敗，已保留其他資料。")
                job["facts_by_school"] = {
                    key: value.model_dump(mode="json") for key, value in facts_by_school.items()
                }
                job = self.school_store.update_exploration_job(
                    session_id, job_id, {"facts_by_school": job["facts_by_school"],
                                         "estimate_status": job["estimate_status"]}, lease_token=lease_token,
                )
            else:
                job["estimate_status"] = "skipped"
                job = self.school_store.update_exploration_job(
                    session_id, job_id, {"estimate_status": "skipped"}, lease_token=lease_token,
                )

        failed = (job.get("plan_status") == "unavailable"
                  or job.get("estimate_status") == "failed"
                  or any(outcome.get("research_status") == "research_failed"
                         for outcome in outcomes_by_school.values())
                  or any(topic.status in {"partial", "missing", "conflict", "unavailable"}
                         for facts in facts_by_school.values() for topic in facts.preference_topics))
        final_status = "partial" if failed else "complete"
        final = self.school_store.update_exploration_job(
            session_id,
            job_id,
            {
                "status": "running",
                "phase": "explaining",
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
            saved = self._persist_snapshot(session_id, job_id, snapshot, weights, lease_token=lease_token)
            personalized = {} if snapshot.estimated else self._build_personalized(saved["ranking"])
            self.school_store.save_exploration_explanations(
                session_id, job_id, personalized, lease_token=lease_token,
            )
        else:
            return self.school_store.update_exploration_job(
                session_id, job_id, {"status": "stale", "phase": "stale"}
            )
        self.school_store.update_exploration_job(
            session_id, job_id, {"status": final_status, "phase": "complete",
                                 "source_fingerprint": self._public_source_fingerprint(groups, facts_by_school)},
            lease_token=lease_token,
        )
        return self.school_store.get_exploration_job(session_id, job_id)

    def _build_personalized(self, ranking: dict) -> dict[str, dict]:
        result: dict[str, dict] = {}
        for group in ("all", "unknown"):
            for school in ranking.get(group, []):
                school_id = school["school_id"]
                if school_id in result:
                    continue
                matches = [PreferenceMatch.model_validate(item)
                           for item in school.get("preference_matches", [])]
                explanation = self.explanation_service.explain(school["school_name"], matches)
                result[school_id] = explanation.model_dump(mode="json")
        return result

    @staticmethod
    def _research_finished(outcome: dict) -> bool:
        return outcome.get("research_status", outcome.get("status")) in {
            "researched", "no_verified_facts", "research_failed", "skipped"
        }

    def _research_group(
        self, group: dict, representative, results_by_id,
        progress: Callable[[str, str, str], None] | None = None,
        intents: list[ResearchIntent] | None = None,
        previous_facts: SchoolRankingFacts | None = None,
    ) -> SchoolRankingFacts | None:
        if representative is None or not any(
            (results_by_id[item].school_list_fit.status if results_by_id[item].school_list_fit
             else results_by_id[item].result.status) != "unmet" for item in group["candidate_ids"]
        ):
            return None
        if type(self.researcher) is SelectedSchoolResearcher:
            researched = self.researcher(representative.candidate, group["school_id"], progress=progress,
                                         intents=intents or [],
                                         previous_topics=previous_facts.preference_topics if previous_facts else None)
        elif isinstance(self.researcher, SelectedSchoolResearcher):
            researched = self.researcher(representative.candidate, group["school_id"], progress=progress)
        else:
            researched = self.researcher(representative.candidate, group["school_id"])
        return SchoolRankingFacts.model_validate(researched)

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
        activities = self.school_store.list_exploration_activities(job_id)
        outcomes = []
        saved_source_keys: set[str] = set()
        for outcome in job.get("outcomes", []):
            timeline = activities.get(outcome["school_id"], [])
            still_working = (outcome.get("research_status") == "searching"
                             or outcome.get("summary_status") == "summarizing")
            current = next((item for item in reversed(timeline) if item["status"] == "running"), None) if still_working else None
            current = current or (timeline[-1] if timeline else None)
            saved_facts = job.get("facts_by_school", {}).get(outcome["school_id"], {})
            source_keys = self._public_source_keys(outcome, saved_facts.get("city"))
            for topic in saved_facts.get("preference_topics", []):
                for item in topic.get("evidence", []):
                    source_keys.add(self._public_source_key(item.get("source_url"), item.get("source_id")))
            saved_source_keys.update(source_keys)
            public_source_count = len(source_keys)
            new_public_source_count = len(source_keys - set(job.get("source_baseline", {}).get(outcome["school_id"], [])))
            outcomes.append({**outcome, "public_source_count": public_source_count,
                             "new_public_source_count": new_public_source_count,
                             "activity": timeline, "current_activity": current})
        return {
            key: job.get(key)
            for key in (
                "job_id", "status", "phase", "processed_schools", "total_schools",
                "batch_size", "batch_history", "gaps", "created_at", "updated_at",
                "lease_until", "attempt", "attempt_history", "plan_status", "research_intents", "estimate_status",
            )
        } | {"outcomes": outcomes, "ranking_revision": ranking_revision,
             "saved_public_sources": len(saved_source_keys),
             "new_public_sources": len(saved_source_keys - {
                 key for keys in job.get("source_baseline", {}).values() for key in keys
             })}

    def retry(self, session_id: str, job_id: str) -> dict:
        job = self.school_store.get_exploration_job(session_id, job_id)
        if not self._is_current(session_id, job):
            raise ExplorationError("目前選校或 Step 3 摘要已變更，請重新開始探索。", 409)
        try:
            retried = self.school_store.retry_exploration_job(session_id, job_id)
        except ExplorationConcurrencyError as exc:
            raise ExplorationError(str(exc), 409) from exc
        return {**self._start_response(retried), "attempt": retried["attempt"]}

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
                "selection": self.school_store.get_detail_selection(session_id),
                "home_rules_missing": bool(job["home_results"]) and not any(
                    item.get("school_list_fit") for item in job["home_results"]
                ) and all(
                    "home_rules_missing" in item["result"].get("issues", [])
                    for item in job["home_results"]
                ),
            }
        )
        return self._add_host_statuses(session_id, ranking, job, snapshot.get("personalized", {}))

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
            "summary_prompt": str(SUMMARY_VERSION),
            "preference_planner": str(PLANNER_VERSION),
            "preference_estimate": str(ESTIMATE_PROMPT_VERSION),
            "preference_model": config.get_settings().azure_chat_deployment or "unconfigured",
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
            school_list_fit = (
                evaluate_school_list_fit(candidate, state.confirmed_facts)
                if candidate.home_reviewed and candidate.source_filename.casefold().endswith(SCHOOL_LIST_FILENAME)
                else None
            )
            home_results.append(CandidateHomeResult(
                candidate=candidate, result=result, school_list_fit=school_list_fit,
            ))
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
        payload = (f"{selection_version}\0{summary_revision}\0"
                   f"research-v{RESEARCH_PIPELINE_VERSION}\0summary-v{SUMMARY_VERSION}\0planner-v{PLANNER_VERSION}"
                   f"\0estimate-v{ESTIMATE_PROMPT_VERSION}\0model-{config.get_settings().azure_chat_deployment or 'unconfigured'}")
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
                "school_aliases": list(dict.fromkeys(
                    alias for entry in entries for alias in candidate_school_aliases(entry.candidate)
                ))[:20],
            }
            for school_id, entries in sorted(groups.items())
        ]

    @staticmethod
    def _initial_outcome(group: dict, home_results: list[CandidateHomeResult]) -> dict:
        by_id = {entry.candidate.id: entry for entry in home_results}
        statuses = [
            (by_id[item].school_list_fit.status if by_id[item].school_list_fit
             else by_id[item].result.status) for item in group["candidate_ids"] if item in by_id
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
        return next((entry for entry in entries if (
            entry.school_list_fit.status if entry.school_list_fit else entry.result.status
        ) == "met"), entries[0] if entries else None)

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
        budget_values = [
            parse_budget_preference(str(preference.get("value") or ""))[0]
            for preference in self._stored_preferences(job)
            if preference.get("key") == "budget"
        ]
        budgets = [budget for budget in budget_values if budget is not None and budget.period == "month"]
        relative_cost = any(
            intent.get("metric") in {"city_price_index", "monthly_student_budget"}
            for intent in job.get("research_intents", [])
        )
        cost_currencies = {
            parsed.currency
            for fact in facts.facts
            if fact.field == "living_cost" and fact.status == "usable"
            if (parsed := parse_monthly_total(fact.value, fact.excerpt)) is not None
        }
        cost_currencies.update(
            parsed.currency
            for cost in facts.living_costs
            if cost.status == "usable" and cost.excerpt and cost.period in {"month", "monthly", "每月"}
            if (parsed := parse_monthly_total(cost.excerpt, cost.excerpt)) is not None
        )
        if (facts.exchange_rates is not None or not (budgets or relative_cost) or not cost_currencies
                or (cost_currencies == {"TWD"}
                    and (relative_cost or all(budget.currency == "TWD" for budget in budgets)))):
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

    def _public_source_keys(self, school: dict, city: str | None = None) -> set[str]:
        identity = make_school_identity(school.get("country", ""), school.get("school_name", ""))
        if not identity.identity_key:
            return set()
        keys = set()
        identities = [(identity.identity_key, "general_web")]
        if city:
            city_key = city_identity_key(school.get("country", ""), city)
            if city_key:
                identities.append((city_key, "city_web"))
        for source_key, source_type in identities:
            for source in self.school_store.list_school_information_sources(source_key):
                if source.source_type == source_type:
                    keys.add(self._public_source_key(source.url, source.source_id))
        return keys

    def _public_source_fingerprint(self, groups: list[dict], facts_by_school: dict | None = None) -> str:
        records = []
        rates = self.school_store.latest_exchange_rate_snapshot()
        if rates is not None:
            records.append(("exchange_rate", rates.snapshot_id,
                            rates.bank_observed_at.isoformat() if rates.bank_observed_at else ""))
        for group in groups:
            identity = make_school_identity(group.get("country", ""), group.get("school_name", ""))
            if not identity.identity_key:
                continue
            facts = (facts_by_school or {}).get(group["school_id"], {})
            city = facts.get("city") if isinstance(facts, dict) else facts.city
            identities = [(identity.identity_key, "general_web")]
            if city:
                city_key = city_identity_key(group.get("country", ""), city)
                if city_key:
                    identities.append((city_key, "city_web"))
            for source_key, source_type in identities:
                for source in self.school_store.list_school_information_sources(source_key):
                    if source.source_type == source_type:
                        records.append((group["school_id"], self._public_source_key(source.url, source.source_id),
                                        source.content_hash))
        payload = json.dumps(sorted(records), ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _public_source_key(url: str | None, source_id: str | None) -> str:
        if url:
            parsed = urlsplit(url)
            return f"url:{parsed.scheme.casefold()}://{parsed.netloc.casefold()}{parsed.path.rstrip('/') or '/'}"
        return f"id:{source_id or 'unknown'}"

    @staticmethod
    def _estimate_input(
        group: dict, facts: SchoolRankingFacts, *, research_status: str | None = None,
        preference_ids: list[str] | None = None,
    ) -> SchoolEstimateInput:
        evidence = []
        seen = set()
        for topic in facts.preference_topics:
            for item in topic.evidence:
                key = (item.source_id, item.excerpt)
                if key in seen:
                    continue
                seen.add(key)
                evidence.append(EstimateEvidence(
                    source_id=item.source_id, excerpt=item.excerpt[:600],
                    title=item.source_title, url=item.source_url,
                    observed_at=item.observed_at, document_year=item.document_year,
                    preference_id=item.preference_id, metric=item.metric, scope=item.scope,
                    status=item.status, city=item.city, campus=item.campus,
                    airport=item.airport, period=item.period, unit=item.unit,
                ))
        for fact in facts.facts:
            if fact.status != "usable" or not fact.excerpt:
                continue
            key = (fact.source_id, fact.excerpt)
            if key in seen:
                continue
            seen.add(key)
            evidence.append(EstimateEvidence(
                source_id=fact.source_id, excerpt=fact.excerpt[:600],
                title=fact.source_title, url=fact.source_url,
                observed_at=fact.observed_at, document_year=fact.document_year,
                scope=getattr(fact, "scope", None), status=fact.status,
            ))
        unavailable_ids = {
            topic.intent.preference_id for topic in facts.preference_topics
            if topic.status == "unavailable" or topic.intent.unresolved_reason
            or (topic.intent.scope == "city" and not facts.city)
        }
        if research_status in {"research_failed", "skipped"}:
            unavailable_ids.update(preference_ids or [])
        return SchoolEstimateInput(
            school_id=group["school_id"], school_name=group["school_name"],
            country=group["country"], aliases=group.get("school_aliases", []), city=facts.city,
            evidence=evidence[:25], exchange_rates=facts.exchange_rates,
            research_unavailable_preference_ids=sorted(unavailable_ids),
        )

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
                "home_rules_missing": bool(job.get("home_results")) and not any(
                    item.get("school_list_fit") for item in job["home_results"]
                ) and all(
                    "home_rules_missing" in item["result"].get("issues", [])
                    for item in job["home_results"]
                ),
            }
        )
        return self._add_host_statuses(session_id, result, job, snapshot.get("personalized", {}))

    def _add_host_statuses(self, session_id: str, ranking: dict, job: dict,
                           personalized: dict[str, dict] | None = None) -> dict:
        default_status = {
            "status": "not_checked",
            "label": "交換校限制尚未核對",
            "reasons": [],
            "sources": [],
        }
        outcomes = {item["school_id"]: item for item in job.get("outcomes", [])}
        for group in ("top10", "all", "unknown", "ineligible"):
            for school in ranking.get(group, []):
                school["host_status"] = self.school_store.get_host_status(
                    session_id, school["school_id"]
                ) or default_status
                school["personalized_explanation"] = (personalized or {}).get(school["school_id"])
                outcome = outcomes.get(school["school_id"], {})
                school["summary_status"] = outcome.get("summary_status", "pending")
                school["summary"] = None
                if outcome.get("summary_status") in {"ready", "insufficient", "failed"}:
                    try:
                        summary_school_id = make_school_identity(
                            school["country"], school["school_name"]
                        ).identity_key or school["school_id"]
                        summary = self.summary_service.lookup(
                            summary_school_id,
                            [SchoolFact.model_validate(fact) for fact in school.get("facts", [])],
                            school_name=school["school_name"],
                        )
                        if summary is not None:
                            school["summary"] = summary.model_dump(mode="json")
                            school["summary_status"] = summary.status
                    except (ValueError, sqlite3.Error):
                        school["summary_status"] = "failed"
        return ranking
