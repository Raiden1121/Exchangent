"""Read selected-school sources and persist only verified, citable facts."""

from __future__ import annotations

import hashlib
import os
import re
from collections import defaultdict
from datetime import date
from io import BytesIO
from pathlib import Path, PurePosixPath
from time import sleep
from urllib.parse import urlsplit

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from exangent import config
from exangent.adapters.azure.translator import AzureTranslator, TranslationUnavailable
from exangent.adapters.page_reader import OfficialPageReader, PageReadError
from exangent.adapters.school_store import SchoolStore
from exangent.domain.ranking import parse_budget_preference
from exangent.domain.school_identity import (
    country_code_for_label,
    normalize_identity_name,
)
from exangent.domain.school_information import (
    SCHOOL_INFORMATION_FIELDS,
    VOLATILE_FIELDS,
    SchoolFact,
    SchoolFactProposal,
    SchoolIntroFacts,
    SchoolSource,
    normalize_excerpt,
    year_end,
)
from exangent.domain.source_trust import is_usable_host_url

MAX_MATERIAL_BYTES = 20_000_000
_MONEY_CODES = {"EUR", "USD", "GBP", "JPY", "TWD", "CAD", "AUD", "CHF", "CNY", "KRW", "SGD"}


class SchoolInformationService:
    def __init__(
        self,
        school_store: SchoolStore,
        *,
        material_root: Path | None = None,
        extractor=None,
        page_reader=None,
        translator=None,
        today: date | None = None,
        max_material_bytes: int = MAX_MATERIAL_BYTES,
    ):
        self.school_store = school_store
        self.material_root = Path(material_root).resolve() if material_root is not None else None
        self.extractor = extractor
        self.page_reader = page_reader
        self.translator = translator
        self.today = today or date.today()
        self.max_material_bytes = max_material_bytes

    def _translate_excerpt(self, excerpt: str) -> str | None:
        if not re.search(r"[A-Za-z]", excerpt) or re.search(r"[\u3400-\u9fff]", excerpt):
            return None
        translator = self.translator
        if translator is None:
            settings = config.get_settings()
            if not (settings.azure_enabled and settings.azure_translator_endpoint
                    and settings.azure_translator_key):
                return None
            translator = AzureTranslator(settings=settings)
        try:
            translated = translator.translate(excerpt, source="en", target="zh-Hant")
        except (TranslationUnavailable, OSError, ValueError):
            return None
        return translated if re.search(r"[\u3400-\u9fff]", translated) else None

    def extract_school_facts(self, school_id: str, source: SchoolSource, *,
                             expected_field: str | None = None,
                             verified_text: str | None = None) -> list[SchoolFact]:
        if source.school_id != school_id:
            self.school_store.set_school_information_gap(
                school_id,
                f"source_school_mismatch:{source.source_id}",
                "來源所屬學校與目前選取的學校不同。",
            )
            return []
        try:
            if verified_text is None:
                text, verified_source = self._read_source(source)
            else:
                if (source.source_type != "general_web" or source.page_number is None
                    or not source.content_hash or not source.url or not is_usable_host_url(source.url)
                    or not self._mentions_school(source, f"{source.title} {verified_text}")
                    or not self._campus_matches(source, verified_text)):
                    raise ValueError("verified PDF page does not identify the selected school")
                text, verified_source = verified_text, source
        except (OSError, ValueError, PdfReadError, PageReadError) as exc:
            code = "source_unavailable"
            self.school_store.set_school_information_gap(
                school_id,
                f"{code}:{source.source_id}",
                f"來源目前無法安全讀取：{self._safe_error(exc)}",
            )
            return []
        if not text.strip():
            self.school_store.set_school_information_gap(
                school_id,
                f"source_empty:{source.source_id}",
                "來源沒有可讀取的學校介紹文字。",
            )
            return []

        extractor = self.extractor or self._default_extractor()
        try:
            if expected_field and hasattr(extractor, "extract_topic"):
                extracted = extractor.extract_topic(text, verified_source.school_name,
                                                    verified_source, expected_field)
            else:
                extracted = extractor.extract(text, verified_source.school_name, verified_source)
            proposals = self._proposals(extracted)
        except (OSError, RuntimeError, ValueError):
            self.school_store.set_school_information_gap(
                school_id,
                f"extractor_unavailable:{source.source_id}",
                "學校介紹擷取服務目前無法使用，尚未產生介紹內容。",
            )
            return []

        facts: list[SchoolFact] = []
        for proposal in proposals:
            try:
                fact_proposal = SchoolFactProposal.model_validate(proposal)
            except (TypeError, ValueError):
                continue
            if fact_proposal.field not in SCHOOL_INFORMATION_FIELDS:
                continue
            if expected_field and fact_proposal.field != expected_field:
                continue
            if source.source_type == "city_web" and fact_proposal.field != "living_cost":
                continue
            if not self._excerpt_is_in_source(fact_proposal.excerpt, text):
                continue
            if not self._value_is_supported(fact_proposal.value, fact_proposal.excerpt):
                continue
            if not self._is_informative_fact(fact_proposal.value):
                continue
            if fact_proposal.field == "campus_city" and not self._has_campus_city_claim(
                fact_proposal.value, fact_proposal.excerpt
            ):
                continue
            fact_year = verified_source.document_year
            if fact_proposal.field in VOLATILE_FIELDS:
                excerpt_year = year_end(fact_proposal.excerpt)
                if excerpt_year:
                    fact_year = str(excerpt_year)
            status = self._fact_status(
                fact_proposal.field,
                fact_year,
                verified_source.valid_period,
            )
            facts.append(
                SchoolFact(
                    id=hashlib.sha256(
                        "\0".join((verified_source.source_id, verified_source.content_hash or "",
                                    fact_proposal.field, fact_proposal.value, fact_proposal.excerpt)).encode("utf-8")
                    ).hexdigest(),
                    school_id=school_id,
                    field=fact_proposal.field,
                    value=fact_proposal.value,
                    excerpt=fact_proposal.excerpt,
                    excerpt_zh_hant=self._translate_excerpt(fact_proposal.excerpt),
                    source_id=verified_source.source_id,
                    source_type=verified_source.source_type,
                    source_title=verified_source.title,
                    source_url=verified_source.url,
                    source_page=verified_source.page_number,
                    content_hash=verified_source.content_hash or "",
                    observed_at=verified_source.observed_at,
                    document_year=fact_year,
                    valid_period=verified_source.valid_period,
                    status=status,
                )
            )

        try:
            self.school_store.save_school_information(verified_source, facts)
        except (OSError, ValueError):
            self.school_store.set_school_information_gap(
                school_id,
                f"fact_storage_failed:{source.source_id}",
                "學校介紹資料暫時無法保存。",
            )
            return []
        if facts:
            self.school_store.clear_school_information_source_gaps(school_id, source.source_id)
        else:
            self.school_store.clear_school_information_source_gaps(school_id, source.source_id)
            self.school_store.set_school_information_gap(
                school_id,
                f"no_verified_facts:{source.source_id}",
                "來源已讀取，但找不到可核對原文的學校介紹資料。",
            )
        return facts

    def get_intro_facts(self, school_id: str) -> SchoolIntroFacts:
        stored = self.school_store.list_school_information_facts(school_id)
        facts: list[SchoolFact] = []
        warnings: list[str] = []
        for fact in stored:
            if fact.excerpt_zh_hant is None:
                translated = self._translate_excerpt(fact.excerpt)
                if translated:
                    self.school_store.update_fact_translation(fact.id, fact.excerpt, translated)
                    fact = fact.model_copy(update={"excerpt_zh_hant": translated})
            status = self._fact_status(fact.field, fact.document_year, fact.valid_period)
            if status == "stale":
                warnings.append(f"{fact.field} 資料年份不明或已過期，請先查看來源。")
            facts.append(fact.model_copy(update={"status": status}))

        # Narrative passages from separate pages can complement each other.
        # Only comparable, current amounts for the same currency and period
        # establish a cost conflict; retain the passages for display either way.
        cost_groups: dict[tuple[str, str, str], set[str]] = defaultdict(set)
        for fact in facts:
            if fact.field != "living_cost" or fact.status != "usable":
                continue
            parsed, _reason = parse_budget_preference(fact.value)
            category = self._cost_category(fact.excerpt)
            if parsed is not None and category is not None:
                cost_groups[(parsed.currency, parsed.period, category)].add(str(parsed.amount))
        conflicting_costs = {key for key, amounts in cost_groups.items() if len(amounts) > 1}
        if conflicting_costs:
            warnings.append("living_cost 的同期間費用來源互相矛盾，請比較引用原文。")
            facts = [
                fact.model_copy(update={"status": "conflict"})
                if fact.field == "living_cost"
                and fact.status == "usable"
                and (parsed := parse_budget_preference(fact.value)[0]) is not None
                and (category := self._cost_category(fact.excerpt)) is not None
                and (parsed.currency, parsed.period, category) in conflicting_costs
                else fact
                for fact in facts
            ]

        course_groups: dict[tuple[str, str], set[str]] = defaultdict(set)
        for fact in facts:
            if fact.field == "courses" and fact.status == "usable":
                availability = self._course_availability(fact.excerpt)
                if availability is not None:
                    course_groups[(normalize_excerpt(fact.value).casefold(), fact.valid_period or fact.document_year or "")].add(availability)
        conflicting_courses = {key for key, values in course_groups.items() if len(values) > 1}
        if conflicting_courses:
            warnings.append("同一學年課程是否開設的來源互相矛盾，請比較引用原文。")
            facts = [
                fact.model_copy(update={"status": "conflict"})
                if fact.field == "courses"
                and fact.status == "usable"
                and self._course_availability(fact.excerpt) is not None
                and (normalize_excerpt(fact.value).casefold(), fact.valid_period or fact.document_year or "") in conflicting_courses
                else fact
                for fact in facts
            ]

        gaps = self.school_store.list_school_information_gaps(school_id)
        if not facts and not gaps:
            gaps = ["目前沒有可引用的學校介紹資料。"]
        sources = self.school_store.list_school_information_sources(school_id)
        warnings = list(dict.fromkeys(warnings))
        return SchoolIntroFacts(
            school_id=school_id,
            facts=facts,
            gaps=list(dict.fromkeys(gaps)),
            warnings=warnings,
            sources=sources,
        )

    def _read_source(self, source: SchoolSource) -> tuple[str, SchoolSource]:
        if source.source_type == "school_material":
            return self._read_material(source)
        return self._read_general_web(source)

    def _read_material(self, source: SchoolSource) -> tuple[str, SchoolSource]:
        if not source.relative_path or source.page_number is None or not source.content_hash:
            raise ValueError("imported school source is missing its indexed locator")
        indexed = self.school_store.get_material(source.school_id, source.relative_path)
        if indexed is None:
            raise ValueError("document is not indexed for the selected school")
        if normalize_identity_name(source.school_name) != normalize_identity_name(indexed.school_name or ""):
            raise ValueError("source school name does not match the indexed school")
        if country_code_for_label(source.country) != indexed.country_code:
            raise ValueError("source country does not match the indexed school")
        if indexed.sha256 != source.content_hash or indexed.data_year != source.document_year:
            raise ValueError("document hash or data year no longer matches the school index")
        registered_root = self.school_store.material_root(indexed.root_key)
        root = self.material_root or registered_root
        if root is None:
            raise ValueError("school material root is not registered")
        root = root.resolve(strict=True)
        relative = PurePosixPath(source.relative_path)
        if relative.is_absolute() or ".." in relative.parts or "\\" in source.relative_path:
            raise ValueError("school material path is not relative to its import root")
        path = root.joinpath(*relative.parts)
        for parent in [root, *(root.joinpath(*relative.parts[:index]) for index in range(1, len(relative.parts) + 1))]:
            if parent.is_symlink():
                raise ValueError("symbolic links are not accepted for school material")
        resolved_path = path.resolve(strict=True)
        try:
            resolved_path.relative_to(root)
        except ValueError as exc:
            raise ValueError("school material path escaped its import root") from exc

        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(resolved_path, flags)
        try:
            size = os.fstat(descriptor).st_size
            if size <= 0 or size > self.max_material_bytes:
                raise ValueError("school PDF is empty or exceeds the configured size limit")
            with os.fdopen(descriptor, "rb", closefd=False) as stream:
                content = stream.read(self.max_material_bytes + 1)
        finally:
            os.close(descriptor)
        if len(content) > self.max_material_bytes:
            raise ValueError("school PDF exceeds the configured size limit")
        digest = hashlib.sha256(content).hexdigest()
        if digest != indexed.sha256:
            raise ValueError("school PDF content changed after it was indexed")

        reader = PdfReader(BytesIO(content), strict=True)
        if len(reader.pages) != indexed.page_count or source.page_number > len(reader.pages):
            raise ValueError("school PDF page count changed after it was indexed")
        page_texts = [(page.extract_text() or "") for page in reader.pages]
        full_text = "\n".join(page_texts)
        if not self._mentions_school(source, full_text):
            raise ValueError("PDF contents do not identify the selected school")
        page_text = page_texts[source.page_number - 1]
        if not self._campus_matches(source, full_text):
            raise ValueError("PDF contents identify a different campus")

        verified = source.model_copy(
            update={
                "content_hash": digest,
                "title": source.title or Path(source.relative_path).name,
                "observed_at": source.observed_at or self.today,
            }
        )
        return page_text, verified

    def _read_general_web(self, source: SchoolSource) -> tuple[str, SchoolSource]:
        if not source.url or not is_usable_host_url(source.url):
            raise ValueError("web source is not a usable public HTTPS page")
        reader = self.page_reader or OfficialPageReader()
        for attempt in range(2):
            try:
                result = reader.read(source.url)
                break
            except PageReadError as exc:
                status = re.search(r"HTTP (\d{3})", str(exc))
                retryable_http = bool(status and (
                    status.group(1) == "429" or status.group(1).startswith("5")
                ))
                if attempt == 0 and (
                    exc.code in {"timeout", "network_error", "dns_error"} or retryable_http
                ):
                    sleep(0.5)
                    continue
                raise
        title = str(result.get("title") or "").strip()
        text = str(result.get("text") or "").strip()
        final_url = str(result.get("final_url") or result.get("canonical_url") or source.url)
        original_host = (urlsplit(source.url).hostname or "").casefold()
        final_host = (urlsplit(final_url).hostname or "").casefold()
        if final_host != original_host:
            raise ValueError("web source redirected to an unrelated host")
        if source.source_type == "city_web":
            if not self._mentions_city_and_country(source, f"{title} {text}"):
                raise ValueError("web page does not identify the verified city and country")
        else:
            if not self._mentions_school(source, f"{title} {text}"):
                raise ValueError("web page does not identify the selected school")
            if not self._campus_matches(source, f"{title} {text}"):
                raise ValueError("web page identifies a different campus")
        digest = hashlib.sha256((title + "\n" + text).encode("utf-8")).hexdigest()
        verified = source.model_copy(
            update={
                "content_hash": digest,
                "url": final_url,
                "title": title or (urlsplit(final_url).hostname or "School information page"),
                "observed_at": source.observed_at or self.today,
                "document_year": source.document_year or (
                    str(result.get("document_year")) if year_end(str(result.get("document_year") or "")) else None
                ),
            }
        )
        return text, verified

    @staticmethod
    def _mentions_school(source: SchoolSource, text: str) -> bool:
        normalized_text = normalize_identity_name(text)
        names = [source.school_name, *source.aliases]
        normalized_names = [normalize_identity_name(name) for name in names if name.strip()]
        if any(
            normalized_name and f" {normalized_name} " in f" {normalized_text} "
            for normalized_name in normalized_names
        ):
            return True
        # Some partner lists pair a Chinese name with a longer Latin name, while
        # the school's own site uses only its acronym (for example, ECE). Trust
        # the short form only when the fetched page, domain and country agree.
        if source.source_type != "general_web" or not source.url:
            return False
        match = re.match(r"^([A-Z]{3,8})(?=[\u3400-\u9fff])", source.school_name)
        if not match:
            return False
        acronym = match.group(1)
        if not any(re.match(rf"^{re.escape(acronym)}\b", alias) for alias in source.aliases):
            return False
        host = (urlsplit(source.url).hostname or "").casefold().removeprefix("www.")
        if not re.fullmatch(rf"{acronym.casefold()}\.[a-z]{{2,}}", host):
            return False
        country = " ".join(re.findall(r"[A-Za-z]+", source.country))
        normalized_country = normalize_identity_name(country)
        return bool(
            normalized_country
            and f" {acronym.casefold()} " in f" {normalized_text} "
            and f" {normalized_country} " in f" {normalized_text} "
        )

    @staticmethod
    def _mentions_city_and_country(source: SchoolSource, text: str) -> bool:
        city = normalize_identity_name(source.city_name or "")
        normalized = normalize_identity_name(text)
        if not city or f" {city} " not in f" {normalized} ":
            return False
        return country_code_for_label(text[:600]) == country_code_for_label(source.country)

    @staticmethod
    def _has_campus_city_claim(city: str, excerpt: str) -> bool:
        if normalize_identity_name(city) not in normalize_identity_name(excerpt):
            return False
        return bool(re.search(
            r"(?i)\b(?:campus|located|based|situated|university|school)\b|校區|位於|坐落",
            excerpt,
        ))

    @staticmethod
    def _campus_matches(source: SchoolSource, text: str) -> bool:
        if not source.campus_name:
            return True
        target = re.escape(source.campus_name.strip())
        return not re.search(r"\bcampus\b", text, flags=re.IGNORECASE) or bool(
            re.search(rf"\b{target}\s+campus\b|\bcampus\s+{target}\b", text, flags=re.IGNORECASE)
        )

    @staticmethod
    def _excerpt_is_in_source(excerpt: str, text: str) -> bool:
        normalized_excerpt = normalize_excerpt(excerpt)
        normalized_text = normalize_excerpt(text)
        return bool(normalized_excerpt) and normalized_excerpt in normalized_text

    @staticmethod
    def _value_is_supported(value: str, excerpt: str) -> bool:
        if normalize_excerpt(value).casefold() not in normalize_excerpt(excerpt).casefold():
            return False
        numbers = set(re.findall(r"\d+(?:[.,]\d+)?", value))
        excerpt_numbers = set(re.findall(r"\d+(?:[.,]\d+)?", excerpt))
        if not numbers.issubset(excerpt_numbers):
            return False
        currencies = {token.upper() for token in re.findall(r"\b[A-Za-z]{3}\b", value)} & _MONEY_CODES
        excerpt_currencies = {token.upper() for token in re.findall(r"\b[A-Za-z]{3}\b", excerpt)}
        return currencies.issubset(excerpt_currencies)

    @staticmethod
    def _is_informative_fact(value: str) -> bool:
        normalized = normalize_excerpt(value).strip()
        if re.search(r"https?://|www\.", normalized, re.IGNORECASE):
            return False
        return re.match(r"^(?:search here|click here|read more|learn more|key dates|faq)\b", normalized, re.IGNORECASE) is None

    def _fact_status(self, field: str, document_year: str | None, valid_period: str | None) -> str:
        if field not in VOLATILE_FIELDS:
            return "usable"
        valid_end = self._valid_period_end(valid_period)
        if valid_end is not None:
            return "stale" if valid_end < self.today else "usable"
        end_year = year_end(document_year)
        if end_year is None:
            return "stale"
        return "stale" if end_year < self.today.year - 2 else "usable"

    @staticmethod
    def _cost_category(excerpt: str) -> str | None:
        patterns = {
            "housing": r"\b(?:rent|housing|accommodation|dormitory)\b|住宿|房租|宿舍",
            "food": r"\b(?:food|meal|groceries)\b|餐費|伙食|飲食",
            "transport": r"\b(?:transport|transit|commuting)\b|交通",
            "overall": r"\b(?:living costs?|living expenses?|cost of living)\b|生活費|生活成本",
        }
        matches = [category for category, pattern in patterns.items() if re.search(pattern, excerpt, re.IGNORECASE)]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _course_availability(excerpt: str) -> str | None:
        if re.search(r"\b(?:not|no longer)\s+(?:currently\s+)?(?:offered|available)\b|不開設|未開設|不提供|暫停開課", excerpt, re.IGNORECASE):
            return "unavailable"
        if re.search(r"\b(?:offered|available)\b|開設|提供", excerpt, re.IGNORECASE):
            return "available"
        return None

    @staticmethod
    def _valid_period_end(value: str | None) -> date | None:
        if not value:
            return None
        date_matches = re.findall(r"20\d{2}-\d{2}-\d{2}", value)
        if date_matches:
            try:
                return date.fromisoformat(date_matches[-1])
            except ValueError:
                return None
        end_year = year_end(value)
        return date(end_year, 12, 31) if end_year is not None else None

    @staticmethod
    def _proposals(extracted) -> list:
        if hasattr(extracted, "facts"):
            return list(extracted.facts)
        if isinstance(extracted, dict):
            return list(extracted.get("facts", []))
        return list(extracted or [])

    @staticmethod
    def _default_extractor():
        from exangent.adapters.azure.school_extractor import AzureSchoolExtractor

        return AzureSchoolExtractor()

    @staticmethod
    def _safe_error(exc: Exception) -> str:
        if isinstance(exc, PageReadError):
            if exc.code == "http_error":
                status = re.search(r"HTTP (\d{3})", str(exc))
                if status:
                    return f"HTTP {status.group(1)}"
            return exc.code
        if isinstance(exc, PdfReadError):
            return "PDF 格式無法讀取"
        return str(exc)[:160]
