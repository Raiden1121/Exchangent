"""Topic-by-topic Step 5 research, separate from the Step 4 introduction pass."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from datetime import date
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from exangent.adapters.azure.foundry_web import (
    FoundryWebSearcher,
    FoundryWebSearchUnavailable,
)
from exangent.adapters.official_pdf_reader import OfficialPdfReader
from exangent.adapters.page_reader import PageReadError
from exangent.adapters.school_store import SchoolStore
from exangent.domain.exploration_ranking import SchoolRankingFacts
from exangent.domain.models import Candidate
from exangent.domain.school_cost import city_monthly_total
from exangent.domain.school_information import (
    SchoolSource,
    city_identity_key,
    verified_city,
    year_end,
)
from exangent.domain.source_trust import host_page_relevant, is_usable_host_url
from exangent.services.exploration import SelectedSchoolResearcher
from exangent.services.school_information import SchoolInformationService

DETAIL_RESEARCH_VERSION = 4
TOPIC_QUERIES = (
    ("overview", "exchange university overview campus academic profile"),
    ("courses", "incoming exchange course catalogue ECTS language"),
    ("programs", "international exchange application requirements semester"),
    ("housing", "international student dormitory accommodation rent"),
    ("living_cost", "student monthly living budget rent food transport"),
    ("transport", "campus public transport student travel"),
    ("support_services", "international student support orientation visa"),
    ("student_life", "student life clubs campus activities"),
)
TOPIC_PAGE_HINTS = {
    "overview": r"(?i)\b(?:university|campus|history|about us)\b|大學|校園|簡介",
    "courses": r"(?i)\b(?:courses?|modules?|ects|curriculum)\b|課程|學分",
    "programs": r"(?i)\b(?:exchange|erasmus|mobility|application)\b|交換|申請",
    "housing": r"(?i)\b(?:housing|dorm|accommodation|rent)\b|住宿|宿舍|房租",
    "living_cost": r"(?i)\b(?:budget|living cost|expenses|rent)\b|生活費|預算|房租",
    "transport": r"(?i)\b(?:transport|transit|bus|train)\b|交通|公車|火車",
    "support_services": r"(?i)\b(?:support|orientation|visa|counselling)\b|支援|輔導|簽證",
    "student_life": r"(?i)\b(?:student life|clubs?|activities|societies)\b|學生生活|社團|活動",
}


class TopicResearchOutcome(BaseModel):
    field: str
    status: str
    accepted_source_ids: list[str] = Field(default_factory=list)
    usable_fact_ids: list[str] = Field(default_factory=list)
    gap_reason: str | None = None
    updated_at: date


class DeepSchoolResearcher:
    def __init__(self, school_store: SchoolStore, *, introduction=None,
                 information_service: SchoolInformationService | None = None,
                 web_searcher=None, pdf_reader=None, today: date | None = None):
        self.school_store = school_store
        self.information_service = information_service or SchoolInformationService(school_store)
        self.introduction = introduction or SelectedSchoolResearcher(
            school_store, information_service=self.information_service
        )
        self.web_searcher = web_searcher or FoundryWebSearcher()
        self.pdf_reader = pdf_reader or OfficialPdfReader()
        self.today = today or date.today()

    def __call__(self, candidate: Candidate, school_id: str,
                 progress: Callable[[str, str, dict | None], None] | None = None,
                 activity: Callable[[str, str, str], None] | None = None) -> SchoolRankingFacts:
        def report(stage: str, status: str, detail: str) -> None:
            if activity:
                activity(stage, status, detail)

        report("material", "running", "正在整理已保存的學校資料。")
        if isinstance(self.introduction, SelectedSchoolResearcher):
            intro = self.introduction(candidate, school_id, intents=[],
                                      progress=lambda stage, status, detail: report(f"intro:{stage}", status, detail))
        else:
            intro = self.introduction(candidate, school_id)
        report("material", "complete", "已整理已保存的學校資料。")
        aliases = self._search_aliases(SelectedSchoolResearcher._candidate_aliases(candidate))
        search_name = aliases[1] if len(aliases) > 1 else candidate.name
        search_name = re.sub(r"\s*\(\s*[A-Z]{2,8}\s*\)\s*$", "", search_name).strip()
        gaps = list(intro.gaps)
        verified_hosts = {
            (urlsplit(source.url).hostname or "").casefold()
            for source in self.information_service.get_intro_facts(school_id).sources
            if source.source_type == "general_web" and source.url
        }

        school_intro = self.information_service.get_intro_facts(school_id)
        city = verified_city(candidate, school_intro.facts)
        city_key = city_identity_key(candidate.country, city) if city else None
        city_intro = self.information_service.get_intro_facts(city_key) if city_key else None
        if city and city_key and city_intro:
            current_total = city_monthly_total(candidate.country, city, city_intro.facts, as_of=self.today)
            if current_total.origin == "unavailable":
                report("city_budget", "running", f"正在查找 {city} 的學生每月生活費總額。")
                city_researcher = (self.introduction if isinstance(self.introduction, SelectedSchoolResearcher)
                                   else SelectedSchoolResearcher(self.school_store,
                                       information_service=self.information_service, web_searcher=self.web_searcher,
                                       today=self.today))
                try:
                    city_researcher._search_city_budget(candidate.country, city, city_key)
                except (FoundryWebSearchUnavailable, OSError, RuntimeError, ValueError):
                    pass
                city_intro = self.information_service.get_intro_facts(city_key)
                current_total = city_monthly_total(candidate.country, city, city_intro.facts, as_of=self.today)
            report("city_budget", "complete" if current_total.origin == "source" else "missing",
                   "已核對城市每月總額。" if current_total.origin == "source" else "未找到可核對的城市每月總額。")
        else:
            report("city_budget", "skipped", "校區城市尚未核對，沒有顯示生活費數字。")

        def emit(outcome: TopicResearchOutcome) -> None:
            if progress:
                progress(outcome.field, outcome.status, outcome.model_dump(mode="json"))

        for field, search_terms in TOPIC_QUERIES:
            if field == "living_cost":
                if progress:
                    progress(field, "usable" if city_intro and city_monthly_total(
                        candidate.country, city, city_intro.facts, as_of=self.today).origin == "source"
                        else "missing", None)
                continue
            label = {"overview": "學校介紹", "courses": "課程", "programs": "交換方案",
                     "housing": "住宿", "living_cost": "生活費", "transport": "交通",
                     "support_services": "學生支援", "student_life": "學生生活"}[field]
            if progress:
                progress(field, "running", None)
            attempt_key = f"detail:{DETAIL_RESEARCH_VERSION}:{school_id}:{field}"
            if self.school_store.last_public_search_attempt(attempt_key, pipeline_version=DETAIL_RESEARCH_VERSION) == self.today:
                report(f"topic:{field}:search", "skipped", f"重用今日已查找的{label}資料，未重新搜尋。")
                existing = self.information_service.get_intro_facts(school_id)
                usable = [fact for fact in existing.facts if fact.field == field and fact.status == "usable"]
                report(f"topic:{field}:result", "complete" if usable else "missing",
                       f"{label}重用資料；採用 {len({fact.source_id for fact in usable})} 個來源。"
                       if usable else f"{label}今日已查找，仍缺少可核對資料。")
                emit(TopicResearchOutcome(field=field, status="reused" if usable else "missing",
                     accepted_source_ids=sorted({fact.source_id for fact in usable}),
                     usable_fact_ids=[fact.id for fact in usable],
                     gap_reason=None if usable else "已查找過，仍缺少可核對的本主題資料。", updated_at=self.today))
                continue
            query = f'"{search_name}" {candidate.country} official university {search_terms}'
            report(f"topic:{field}:search", "running", f"正在搜尋{label}公開頁面。")
            try:
                results = self.web_searcher.search(query)
            except FoundryWebSearchUnavailable:
                report(f"topic:{field}:search", "failed", f"{label}公開搜尋暫時無法使用。")
                report(f"topic:{field}:result", "failed", f"{label}查找失敗：公開搜尋暫時無法使用。")
                gaps.append(f"{field}：公開搜尋暫時無法使用。")
                emit(TopicResearchOutcome(field=field, status="failed",
                    gap_reason="公開搜尋暫時無法使用。", updated_at=self.today))
                continue
            report(f"topic:{field}:search", "complete", f"{label}搜尋回傳 {len(results or [])} 個候選頁面。")
            report(f"topic:{field}:review", "running" if results else "skipped",
                   f"正在核對{label}候選來源。" if results else f"{label}沒有候選來源可核對。")
            accepted_ids: set[str] = set()
            usable_ids: set[str] = set()
            source_errors: list[str] = []
            for result in (results or [])[:5]:
                url = str(result.get("url") or "").strip()
                if not is_usable_host_url(url):
                    continue
                is_pdf = urlsplit(url).path.casefold().endswith(".pdf")
                host = (urlsplit(url).hostname or "").casefold()
                if is_pdf and host not in verified_hosts and not host_page_relevant(url, candidate.name, candidate.country):
                    continue
                source = SchoolSource(
                    source_id=f"school-web:{hashlib.sha256(url.encode()).hexdigest()[:24]}",
                    source_type="general_web", school_id=school_id,
                    school_name=candidate.name, country=candidate.country, aliases=aliases,
                    url=url, title=str(result.get("title") or field)[:300],
                    observed_at=self.today,
                    document_year=str(year_end(str(result.get("title") or "")))
                    if year_end(str(result.get("title") or "")) else None,
                )
                try:
                    if is_pdf:
                        pdf = self.pdf_reader.read(url, allowed_hosts={host})
                        if not SchoolInformationService._mentions_school(source,
                                f"{source.title} {' '.join(page.text for page in pdf.pages)}"):
                            raise PageReadError("school_mismatch", "PDF does not identify the selected school.")
                        candidate_pages = [page for page in pdf.pages if re.search(
                            TOPIC_PAGE_HINTS[field], page.text)]
                        for page in candidate_pages[:12]:
                            page_source = source.model_copy(update={
                                "source_id": f"{source.source_id}:p{page.page_number}",
                                "page_number": page.page_number,
                                "url": pdf.final_url,
                                "content_hash": pdf.content_hash,
                            })
                            new_facts = self.information_service.extract_school_facts(
                                school_id, page_source, expected_field=field,
                                verified_text=page.text)
                            usable = [fact for fact in new_facts if fact.status == "usable"]
                            if new_facts:
                                accepted_ids.add(page_source.source_id)
                            if usable:
                                usable_ids.update(fact.id for fact in usable)
                    else:
                        new_facts = self.information_service.extract_school_facts(
                            school_id, source, expected_field=field)
                        usable = [fact for fact in new_facts if fact.status == "usable"]
                        if new_facts:
                            accepted_ids.add(source.source_id)
                        if usable:
                            usable_ids.update(fact.id for fact in usable)
                except PageReadError as exc:
                    source_errors.append({
                        "ocr_unavailable": "官方 PDF 為掃描檔，文字辨識服務目前無法使用。",
                        "scanned_pdf": "官方 PDF 沒有可核對的逐頁文字。",
                        "page_limit": "官方 PDF 超過頁數上限。",
                        "invalid_pdf": "官方 PDF 無法安全讀取。",
                        "domain_mismatch": "官方 PDF 轉址後不在已核對的學校網域。",
                    }.get(exc.code, "官方來源目前無法讀取。"))
                    continue
                except (OSError, ValueError):
                    source_errors.append("官方來源目前無法讀取。")
                    continue
                if len(accepted_ids) >= 2:
                    break
            latest = self.information_service.get_intro_facts(school_id)
            all_usable = [fact for fact in latest.facts if fact.field == field and fact.status == "usable"]
            stale = [fact for fact in latest.facts if fact.field == field and fact.status == "stale"]
            if all_usable and not source_errors and not self.school_store.has_retryable_school_information_gap(school_id):
                self.school_store.record_public_search_attempt(
                    attempt_key, self.today, pipeline_version=DETAIL_RESEARCH_VERSION
                )
            status = "usable" if all_usable else "partial" if stale else "failed" if source_errors else "missing"
            gap_reason = None if all_usable else "只找到過期資料。" if stale else source_errors[0] if source_errors else "尚無可核對的本主題資料。"
            if source_errors:
                gaps.append(f"{field}：{source_errors[0]}")
            outcome = TopicResearchOutcome(field=field, status=status,
                accepted_source_ids=sorted(accepted_ids or {fact.source_id for fact in all_usable}),
                usable_fact_ids=sorted(usable_ids or {fact.id for fact in all_usable}),
                gap_reason=gap_reason,
                updated_at=self.today)
            if results:
                report(f"topic:{field}:review", "complete" if outcome.accepted_source_ids else "missing",
                       f"{label}採用 {len(outcome.accepted_source_ids)} 個可核對來源。")
            report(f"topic:{field}:result", "complete" if status == "usable" else status,
                   f"{label}已整理；採用 {len(outcome.accepted_source_ids)} 個來源。"
                   if status == "usable" else f"{label}：{gap_reason}")
            emit(outcome)
        current = self.information_service.get_intro_facts(school_id)
        fields = {fact.field for fact in current.facts if fact.status == "usable"}
        for field, _query in TOPIC_QUERIES:
            if field == "living_cost":
                if not city_intro or city_monthly_total(candidate.country, city, city_intro.facts,
                                                        as_of=self.today).origin != "source":
                    gaps.append("living_cost：尚無可核對的城市每月總額。")
                continue
            if field not in fields:
                gaps.append(f"{field}：尚無可核對資料。")
        return SchoolRankingFacts(
            facts=[*current.facts, *(city_intro.facts if city_intro else [])],
            sources=[*current.sources, *(city_intro.sources if city_intro else [])],
            exchange_rates=intro.exchange_rates, city=city,
            gaps=list(dict.fromkeys(gaps)), warnings=list(dict.fromkeys([*intro.warnings, *current.warnings])),
        )

    @staticmethod
    def _search_aliases(aliases: list[str]) -> list[str]:
        """Add name forms printed on official sites without dropping the reviewed name."""
        expanded = list(aliases)
        for alias in aliases:
            if not re.search(r"[A-Za-z]", alias):
                continue
            plain = re.sub(r"\s*\(\s*[A-Z]{2,8}\s*\)\s*$", "", alias).strip()
            if plain != alias and len(plain.split()) >= 2:
                expanded.append(plain)
            words = re.findall(r"[A-Za-z]+", plain)
            if (len(words) >= 5 and len(words[-1]) >= 5
                    and any(word.casefold() in {"university", "college", "institute"} for word in words[:-1])):
                acronym = "".join(word[0].upper() for word in words[:-1]
                                  if word.casefold() not in {"of", "the", "and", "for", "at"})
                if 3 <= len(acronym) <= 6:
                    expanded.append(f"{acronym} {words[-1]}")
        return list(dict.fromkeys(expanded))
