"""Bounded, privacy-conscious planning of selected-school research."""

from __future__ import annotations

import hashlib
import re
import string
from urllib.parse import urlsplit

import httpx

from exangent import config
from exangent.adapters.azure.foundry_web import (
    FoundryWebSearcher,
    FoundryWebSearchUnavailable,
)
from exangent.adapters.azure.translator import AzureTranslator, TranslationUnavailable
from exangent.adapters.official_pdf_reader import OfficialPdfReader
from exangent.adapters.page_reader import PageReadError
from exangent.adapters.school_store import SchoolStore
from exangent.domain.exploration_ranking import preference_id
from exangent.domain.models import Candidate, PreferenceFactor
from exangent.domain.preference_research import (
    PreferenceEvidence,
    PreferenceObservationBatch,
    PreferenceTopicResult,
    ResearchIntent,
    ResearchPlanDraft,
)
from exangent.domain.ranking import confirmed_preference_factors
from exangent.domain.school_identity import (
    candidate_school_aliases,
    make_school_identity,
)
from exangent.domain.school_information import (
    SchoolSource,
    city_identity_key,
    normalize_excerpt,
)
from exangent.domain.source_trust import is_usable_host_url
from exangent.services.school_information import SchoolInformationService

PLANNER_VERSION = 5
_PUBLIC_FIELDS = ("name", "country", "city", "campus")
_ALLOWED_PLACEHOLDERS = set(_PUBLIC_FIELDS) | {"school"}
_EMAIL = re.compile(r"\b[^\s@]+@[^\s@]+\.[^\s@]+\b")
_PHONE = re.compile(r"(?<!\d)(?:\+?\d[ -]?){8,15}(?!\d)")
_PRIVATE_FACT = re.compile(
    r"(?i)\b(?:GPA|TOEFL|TOEIC|IELTS)\s*[:：]?\s*\d+(?:\.\d+)?\b"
    r"|(?:學號|學籍號|身分證字號|護照號碼)\s*[:：]?\s*[A-Za-z0-9-]{4,}"
)
_RANKING_WORD = re.compile(r"排名|名次|\brank(?:ing)?\b", re.IGNORECASE)
_RANKING_LIMIT = re.compile(r"前\s*\d+\s*名|\d+\s*名內|\btop\s*\d+\b", re.IGNORECASE)


def _is_school_rank_preference(item: PreferenceFactor) -> bool:
    return item.key in {"other", "lifestyle"} and bool(
        _RANKING_WORD.search(f"{item.value} {item.original_text}")
        or _RANKING_LIMIT.search(item.value)
    )


def _redact(value: str) -> str:
    return _PRIVATE_FACT.sub("[private]", _PHONE.sub("[private]", _EMAIL.sub("[private]", value)))


def _safe_template(value: str, scope: str) -> bool:
    if (not 1 <= len(value) <= 180 or "[private]" in value or _redact(value) != value
            or re.search(r"https?://|www\.|@", value, re.IGNORECASE)):
        return False
    try:
        parts = list(string.Formatter().parse(value))
        if any(spec or conversion for _literal, _name, spec, conversion in parts):
            return False
        fields = {name for _literal, name, _spec, _conversion in parts if name}
    except ValueError:
        return False
    if not fields or not fields <= _ALLOWED_PLACEHOLDERS:
        return False
    return "city" in fields if scope == "city" else bool(fields & {"school", "name", "campus"})


class PreferenceResearchPlanner:
    def __init__(self, *, adapter=None):
        self.adapter = adapter

    def plan(self, factors: list[PreferenceFactor], selected_public_schools: list[dict]) -> list[ResearchIntent]:
        selected = confirmed_preference_factors(factors)
        if not selected:
            return []
        intents: list[ResearchIntent] = []
        for start in range(0, len(selected), 12):
            batch = selected[start:start + 12]
            for item in batch:
                if item.key == "climate":
                    intents.append(ResearchIntent(
                        preference_id=preference_id(item.key, item.value),
                        text=_redact(item.value.strip())[:300],
                        topic="城市長期氣候：每月氣溫與降雨",
                        scope="city", metric="climate_normals", direction="match",
                        query_templates=[
                            "{city} {country} WMO climate normals monthly temperature precipitation rainy days",
                            "{city} {country} national meteorological service climate normals monthly temperature rainfall",
                        ],
                    ))
                elif _is_school_rank_preference(item):
                    # An unspecified ranking provider changes how a result is
                    # interpreted, but should not prevent source discovery.
                    intents.append(ResearchIntent(
                        preference_id=preference_id(item.key, item.value),
                        text=_redact(item.value.strip())[:300],
                        topic="學校排名（榜單未指定）", scope="school",
                        metric="qualitative", direction="match",
                        query_templates=[
                            "{school} {country} QS World University Rankings latest ranking",
                            "{school} {country} Times Higher Education World University Rankings latest ranking",
                        ],
                    ))
            remaining = [item for item in batch if item.key != "climate" and not _is_school_rank_preference(item)]
            if not remaining:
                continue
            try:
                intents.extend(self._plan_batch(remaining, selected_public_schools))
            except (OSError, RuntimeError, ValueError, TypeError):
                intents.extend(ResearchIntent(
                    preference_id=preference_id(item.key, item.value),
                    text=_redact(item.value.strip())[:300], topic=_redact(item.value.strip())[:120],
                    scope="school", metric="unknown", direction="match",
                    unresolved_reason="研究規劃暫時失敗，尚無可核對的研究題目。",
                ) for item in remaining)
        return intents

    def _plan_batch(self, selected: list[PreferenceFactor], selected_public_schools: list[dict]) -> list[ResearchIntent]:
        payload = {
            "preferences": [
                {"id": preference_id(factor.key, factor.value), "key": factor.key,
                 "text": _redact(factor.value.strip())}
                for factor in selected
            ],
            "schools": [
                {field: str(school.get(field) or "")[:200] for field in _PUBLIC_FIELDS}
                for school in selected_public_schools[:100]
            ],
        }
        adapter = self.adapter or self._default_adapter()
        result = ResearchPlanDraft.model_validate(adapter.plan(payload))
        originals = {item["id"]: item["text"] for item in payload["preferences"]}
        intents: list[ResearchIntent] = []
        seen: set[str] = set()
        for intent in result.intents:
            if intent.preference_id not in originals or intent.preference_id in seen:
                continue
            seen.add(intent.preference_id)
            if intent.metric in {"city_price_index", "monthly_student_budget"}:
                # Monthly student totals are tied to the verified campus city.
                # The separate city price index is not a monthly budget.
                intent = intent.model_copy(update={
                    "topic": "學生每月生活費（含住宿）", "scope": "city",
                    "metric": "monthly_student_budget",
                    "query_templates": ["{city} {country} student monthly living cost rent housing"],
                    "unresolved_reason": None,
                })
            valid = [query for query in intent.query_templates if _safe_template(query, intent.scope)]
            invalid_target = any(
                value and value.casefold() not in originals[intent.preference_id].casefold()
                for value in (intent.requested_airport, intent.requested_transport_mode)
            )
            invalid_metric_scope = (
                intent.metric == "city_price_index" and intent.scope != "city"
                or intent.metric in {"transit_minutes", "distance_km"} and intent.scope != "campus"
            )
            intents.append(intent.model_copy(update={
                "text": originals[intent.preference_id],
                "query_templates": [] if invalid_target or invalid_metric_scope else valid[:3],
                "unresolved_reason": intent.unresolved_reason or (
                    "研究題目的範圍或指定條件無法核對。" if invalid_target or invalid_metric_scope
                    else "研究查詢超出已選學校範圍或無法安全執行。" if not valid else None
                ),
            }))
        for item in payload["preferences"]:
            if item["id"] not in seen:
                intents.append(ResearchIntent(
                    preference_id=item["id"], text=item["text"], topic=item["text"],
                    scope="school", metric="unknown", direction="match",
                    unresolved_reason="研究規劃尚未釐清這項偏好需要的證據。",
                ))
        return intents

    @staticmethod
    def _default_adapter():
        from exangent.adapters.azure.preference_research import (
            AzurePreferenceResearchPlanner,
        )

        return AzurePreferenceResearchPlanner()


class PreferenceResearchService:
    """Read selected-school sources and retain only source-supported observations."""

    def __init__(self, school_store: SchoolStore, *, information_service=None, searcher=None,
                 extractor=None, pdf_reader=None, translator=None):
        self.school_store = school_store
        self.information_service = information_service or SchoolInformationService(school_store, translator=translator)
        self.searcher = searcher or FoundryWebSearcher()
        self.extractor = extractor
        self.pdf_reader = pdf_reader
        self.translator = translator

    def _english_preference(self, text: str) -> str:
        safe = _redact(text)
        if "[private]" in safe:
            return ""
        if not re.search(r"[\u3400-\u9fff]", safe):
            return safe[:180] if re.search(r"[A-Za-z]", safe) else ""
        translator = self.translator
        if translator is None:
            settings = config.get_settings()
            if not (settings.azure_enabled and settings.azure_translator_endpoint
                    and settings.azure_translator_key):
                return ""
            translator = AzureTranslator(settings=settings)
        try:
            translated = translator.translate(safe, source="zh-Hant", target="en")
        except (TranslationUnavailable, OSError, ValueError):
            return ""
        return translated[:180] if re.search(r"[A-Za-z]", translated) and _redact(translated) == translated else ""

    def research(self, candidate: Candidate, school_id: str, city: str | None,
                 intent: ResearchIntent) -> PreferenceTopicResult:
        if intent.unresolved_reason or not intent.query_templates:
            return PreferenceTopicResult(intent=intent, status="missing",
                                         reason=intent.unresolved_reason or "研究題目尚無安全可執行的查詢。")
        if intent.scope == "city" and not city:
            return PreferenceTopicResult(intent=intent, status="missing", reason="尚未核對校區城市。")
        if intent.metric == "city_price_index":
            return PreferenceTopicResult(intent=intent, status="missing",
                                         reason="尚無合法授權的共同城市物價指標。")
        sources = self._saved_sources(candidate, city, intent)
        verified_hosts = {
            (urlsplit(source.url).hostname or "").casefold()
            for source in sources if source.url and source.content_hash
        }
        evidence = self._read_sources(candidate, school_id, city, intent, sources,
                                      verified_hosts=verified_hosts)
        if any(item.status == "usable" for item in evidence):
            return self._result(intent, evidence)
        tried: set[str] = {source.url for source in sources if source.url}
        unavailable = False
        campus = self._campus(candidate)
        aliases = candidate_school_aliases(candidate)
        search_name = aliases[1] if len(aliases) > 1 else candidate.name
        english_preference = self._english_preference(intent.text)
        for template in intent.query_templates[:3]:
            if not _safe_template(template, intent.scope):
                continue
            if intent.scope == "campus" and not campus and intent.metric in {"transit_minutes", "distance_km"}:
                query = f"{search_name} {candidate.country} campus airport public transport time"
            else:
                query = template.format(
                    school=search_name, name=search_name, country=candidate.country,
                    city=city or "", campus=campus or "",
                )
            if english_preference:
                query = f"{query} {english_preference}"
            try:
                results = self.searcher.search(query)
            except (FoundryWebSearchUnavailable, OSError, RuntimeError):
                unavailable = True
                continue
            for item in (results or [])[:5]:
                url = str(item.get("url") or "").strip()
                if (not url or url in tried or not is_usable_host_url(url)
                        or (urlsplit(url).hostname or "").casefold().endswith("numbeo.com")):
                    continue
                if (urlsplit(url).path.casefold().endswith(".pdf")
                        and (urlsplit(url).hostname or "").casefold() not in verified_hosts):
                    continue
                tried.add(url)
                source = self._source(candidate, school_id, city, intent, url,
                                      str(item.get("title") or "偏好研究來源")[:300])
                evidence.extend(self._read_sources(candidate, school_id, city, intent, [source],
                                                   verified_hosts=verified_hosts))
                if len(evidence) >= 2:
                    break
            if len(evidence) >= 2:
                break
        if evidence:
            return self._result(intent, evidence)
        return PreferenceTopicResult(intent=intent, status="unavailable" if unavailable else "missing",
                                     reason="搜尋服務暫時無法使用。" if unavailable else "未找到可核對的偏好資料。")

    def _saved_sources(self, candidate: Candidate, city: str | None,
                       intent: ResearchIntent) -> list[SchoolSource]:
        if intent.scope == "city":
            key = city_identity_key(candidate.country, city or "")
        else:
            key = make_school_identity(candidate.country, candidate.name).identity_key
        return self.school_store.list_school_information_sources(key) if key else []

    def _read_sources(self, candidate: Candidate, school_id: str, city: str | None,
                      intent: ResearchIntent, sources: list[SchoolSource],
                      *, verified_hosts: set[str]) -> list[PreferenceEvidence]:
        evidence: list[PreferenceEvidence] = []
        extractor = self.extractor or self._default_extractor()
        for source in sources[:8]:
            try:
                documents = self._source_documents(source, verified_hosts)
            except (OSError, RuntimeError, ValueError, TypeError, PageReadError, httpx.HTTPError):
                continue
            for text, verified in documents:
                try:
                    proposals = PreferenceObservationBatch.model_validate(extractor.extract(text[:20000], intent))
                except (OSError, RuntimeError, ValueError, TypeError):
                    continue
                evidence.extend(self._verified_observations(candidate, school_id, city, intent,
                                                             text, verified, proposals))
        return evidence

    def _source_documents(self, source: SchoolSource,
                          verified_hosts: set[str]) -> list[tuple[str, SchoolSource]]:
        if not source.url or not urlsplit(source.url).path.casefold().endswith(".pdf"):
            return [self.information_service._read_source(source)]
        host = (urlsplit(source.url).hostname or "").casefold()
        if host not in verified_hosts:
            return []
        reader = self.pdf_reader or OfficialPdfReader()
        document = reader.read(source.url, allowed_hosts=verified_hosts)
        full_text = "\n".join(page.text for page in document.pages)
        identity_text = f"{source.title} {full_text}"
        if source.source_type == "city_web":
            identified = self.information_service._mentions_city_and_country(source, identity_text)
        else:
            identified = (self.information_service._mentions_school(source, identity_text)
                          and self.information_service._campus_matches(source, identity_text))
        if not identified:
            return []
        result = []
        for page in document.pages[:20]:
            if not page.text.strip():
                continue
            verified = source.model_copy(update={
                "source_id": f"{source.source_id}:p{page.page_number}",
                "url": document.final_url,
                "page_number": page.page_number,
                "content_hash": document.content_hash,
                "observed_at": self.information_service.today,
            })
            result.append((page.text, verified))
        return result

    def _verified_observations(self, candidate: Candidate, school_id: str, city: str | None,
                               intent: ResearchIntent, text: str, verified: SchoolSource,
                               proposals: PreferenceObservationBatch) -> list[PreferenceEvidence]:
        evidence: list[PreferenceEvidence] = []
        for proposal in proposals.observations:
                if not self.information_service._excerpt_is_in_source(proposal.excerpt, text):
                    continue
                raw = proposal.value_text.strip() if proposal.value_text else None
                if raw and raw not in proposal.excerpt:
                    continue
                excerpt_folded = proposal.excerpt.casefold()
                if any(value and value.casefold() not in excerpt_folded
                       for value in (proposal.unit, proposal.definition, proposal.baseline,
                                     proposal.transport_mode)):
                    continue
                if (proposal.period and proposal.period.casefold() not in excerpt_folded
                        and proposal.period != verified.document_year):
                    continue
                numeric = None
                if raw and re.fullmatch(r"\d+(?:[.,]\d+)?", raw):
                    numeric = float(raw.replace(",", "."))
                is_numeric = intent.metric in {"monthly_student_budget", "transit_minutes", "distance_km"}
                if is_numeric and (numeric is None or numeric < 0 or not proposal.unit):
                    continue
                if intent.scope == "campus":
                    campus = self._campus(candidate)
                    if (not proposal.airport or not proposal.campus
                            or (intent.requested_airport and
                                intent.requested_airport.casefold() not in proposal.airport.casefold())
                            or (intent.requested_transport_mode and
                                intent.requested_transport_mode.casefold() not in
                                (proposal.transport_mode or "").casefold())
                            or proposal.airport.casefold() not in proposal.excerpt.casefold()
                            or proposal.campus.casefold() not in proposal.excerpt.casefold()):
                        continue
                    if campus and (
                        " ".join(campus.casefold().split()) != " ".join(proposal.campus.casefold().split())
                        or campus.casefold() not in proposal.excerpt.casefold()
                    ):
                        continue
                if (intent.scope == "city" and city
                        and intent.metric != "climate_normals"
                        and city.casefold() not in proposal.excerpt.casefold()):
                    continue
                status = "usable" if (not is_numeric or proposal.period or verified.document_year) else "partial"
                if intent.scope == "campus" and not self._campus(candidate):
                    status = "partial"
                evidence.append(PreferenceEvidence(
                    preference_id=intent.preference_id, school_id=school_id, metric=intent.metric,
                    scope=intent.scope, status=status, numeric_value=numeric, raw_value=raw,
                    unit=proposal.unit, definition=proposal.definition, baseline=proposal.baseline,
                    period=proposal.period or verified.document_year, city=city,
                    campus=proposal.campus, airport=proposal.airport,
                    transport_mode=proposal.transport_mode,
                    excerpt=normalize_excerpt(proposal.excerpt), source_id=verified.source_id,
                    excerpt_zh_hant=self.information_service._translate_excerpt(proposal.excerpt),
                    source_title=verified.title, source_url=verified.url,
                    source_page=verified.page_number, content_hash=verified.content_hash or "",
                    observed_at=verified.observed_at, document_year=verified.document_year,
                ))
        return evidence

    @staticmethod
    def _result(intent: ResearchIntent, evidence: list[PreferenceEvidence]) -> PreferenceTopicResult:
        usable = any(item.status == "usable" for item in evidence)
        return PreferenceTopicResult(intent=intent, status="usable" if usable else "partial",
                                     reason="已取得可核對來源。" if usable else "有來源，但校區、期間或口徑尚未核對。",
                                     evidence=evidence)

    @staticmethod
    def _campus(candidate: Candidate) -> str | None:
        for key, value in candidate.raw_cells.items():
            if key.strip().casefold() in {"campus", "campus name", "校區", "校区"} and value.strip():
                return value.strip()
        return None

    @staticmethod
    def _source(candidate: Candidate, school_id: str, city: str | None,
                intent: ResearchIntent, url: str, title: str) -> SchoolSource:
        city_scope = intent.scope == "city"
        source_id = "preference-web:" + hashlib.sha256(url.encode()).hexdigest()[:24]
        return SchoolSource(
            source_id=source_id, source_type="city_web" if city_scope else "general_web",
            school_id=city_identity_key(candidate.country, city or "") if city_scope else school_id,
            school_name=city if city_scope else candidate.name,
            city_name=city if city_scope else None, country=candidate.country,
            campus_name=None if city_scope else PreferenceResearchService._campus(candidate),
            aliases=[] if city_scope else candidate_school_aliases(candidate),
            url=url, title=title,
        )

    @staticmethod
    def _default_extractor():
        from exangent.adapters.azure.preference_research import (
            AzurePreferenceObservationExtractor,
        )

        return AzurePreferenceObservationExtractor()
