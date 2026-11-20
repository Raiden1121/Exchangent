"""Build and cache sourced Step 4 summaries without changing eligibility."""

from __future__ import annotations

import hashlib
import json
import re

from exangent.adapters.school_store import SchoolStore
from exangent.domain.school_information import SchoolFact
from exangent.domain.school_summary import (
    DetailSummarySection,
    SchoolDetailSummaryDraft,
    SchoolSummaryDraft,
    SchoolSummaryGenerationError,
    SchoolSummaryResult,
    SummarySentence,
)

SUMMARY_VERSION = 3
DETAIL_SUMMARY_VERSION = 8
_FIELDS = {
    "overview": "學校介紹", "programs": "交換方案", "courses": "課程", "housing": "住宿",
    "living_cost": "生活費", "transport": "交通", "student_life": "學生生活",
    "support_services": "學生支援",
}
_FORBIDDEN_CLAIMS = re.compile(r"可申請|已核准|符合資格|保證錄取|保證入學|正式資格")
_NAVIGATION = re.compile(r"^(?:search here|click here|read more|learn more|key dates|faq)\b|https?://|www\.", re.IGNORECASE)
_TOPIC_CITATIONS = (
    (re.compile(r"住宿|宿舍"), {"housing"}),
    (re.compile(r"課程|修讀"), {"courses", "programs"}),
    (re.compile(r"生活費|房租|餐費|學費"), {"living_cost"}),
    (re.compile(r"交通|捷運|公車|火車"), {"transport"}),
    (re.compile(r"社團|學生生活"), {"student_life"}),
    (re.compile(r"校園|校區"), {"overview", "facilities", "courses", "housing", "transport"}),
)
_DETAIL_REFERENCE_FIELDS = {"programs", "courses", "housing", "transport"}


def eligible_summary_facts(facts: list[SchoolFact]) -> list[SchoolFact]:
    """Only informative, current and non-conflicting descriptive facts may be summarized."""
    return sorted(
        (
            fact for fact in facts
            if fact.status == "usable" and fact.field in _FIELDS
            and not _NAVIGATION.search(fact.value.strip())
        ),
        key=lambda fact: (fact.field, fact.source_id, fact.id),
    )


def eligible_detail_summary_facts(facts: list[SchoolFact]) -> list[SchoolFact]:
    """Allow dated or undated descriptive references without treating them as current facts."""
    return sorted(
        (fact for fact in facts
         if fact.field in _FIELDS
         and (fact.status == "usable" or
              fact.status == "stale" and fact.field in _DETAIL_REFERENCE_FIELDS)
         and not _NAVIGATION.search(fact.value.strip())),
        key=lambda fact: (fact.field, fact.status != "usable", fact.source_id, fact.id),
    )


class SchoolSummaryService:
    def __init__(self, store: SchoolStore, *, generator=None):
        self.store = store
        self.generator = generator

    @staticmethod
    def fingerprint(facts: list[SchoolFact]) -> str:
        payload = [
            [fact.id, fact.field, fact.value, fact.excerpt, fact.content_hash]
            for fact in eligible_summary_facts(facts)
        ]
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    @staticmethod
    def detail_fingerprint(facts: list[SchoolFact]) -> str:
        payload = [
            [fact.id, fact.field, fact.value, fact.excerpt, fact.content_hash,
             fact.status, fact.document_year, fact.valid_period]
            for fact in eligible_detail_summary_facts(facts)
        ]
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    def lookup(self, school_id: str, facts: list[SchoolFact], *, school_name: str = "") -> SchoolSummaryResult | None:
        fingerprint = self.fingerprint(facts)
        cached = self.store.get_school_summary(school_id, fingerprint, SUMMARY_VERSION)
        if cached is not None:
            return cached
        allowed = eligible_summary_facts(facts)
        by_id = {fact.id: fact for fact in allowed}
        accepted: list[SummarySentence] = []
        for previous in self.store.list_recent_school_summaries(school_id, SUMMARY_VERSION):
            if previous.status != "ready":
                continue
            for sentence in previous.sentences:
                if self._sentence_supported(sentence, school_name, by_id) and sentence not in accepted:
                    accepted.append(sentence)
                if len(accepted) == 3:
                    break
            if len(accepted) == 3:
                break
        if not accepted:
            return None
        missing = [label for field, label in _FIELDS.items() if not any(fact.field == field for fact in allowed)]
        return SchoolSummaryResult(
            status="ready", fingerprint=fingerprint, sentences=accepted, missing_fields=missing
        )

    def summarize(self, school_id: str, school_name: str, facts: list[SchoolFact]) -> SchoolSummaryResult:
        allowed = eligible_summary_facts(facts)
        fingerprint = self.fingerprint(facts)
        cached = self.store.get_school_summary(school_id, fingerprint, SUMMARY_VERSION)
        if cached is not None:
            return cached
        missing = [label for field, label in _FIELDS.items() if not any(fact.field == field for fact in allowed)]
        if not allowed:
            result = SchoolSummaryResult(status="insufficient", fingerprint=fingerprint, missing_fields=missing)
            self.store.save_school_summary(school_id, SUMMARY_VERSION, result)
            return result
        selected = []
        for field in _FIELDS:
            selected.extend(
                [fact for fact in allowed if fact.field == field][:3 if field == "overview" else 1]
            )
        generator = self.generator or self._default_generator()
        try:
            draft = SchoolSummaryDraft.model_validate(generator.summarize(school_name, selected))
            by_id = {fact.id: fact for fact in selected}
            accepted: list[SummarySentence] = []
            for sentence in draft.sentences:
                if self._sentence_supported(sentence, school_name, by_id):
                    accepted.append(sentence)
                if len(accepted) == 3:
                    break
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            return SchoolSummaryResult(status="failed", fingerprint=fingerprint, missing_fields=missing)
        if not accepted:
            return SchoolSummaryResult(status="failed", fingerprint=fingerprint, missing_fields=missing)
        result = SchoolSummaryResult(
            status="ready", fingerprint=fingerprint, sentences=accepted, missing_fields=missing
        )
        self.store.save_school_summary(school_id, SUMMARY_VERSION, result)
        return result

    def detail_lookup(self, school_id: str, facts: list[SchoolFact]) -> SchoolSummaryResult | None:
        return self.store.get_school_summary(school_id, self.detail_fingerprint(facts), DETAIL_SUMMARY_VERSION)

    def summarize_detail(self, school_id: str, school_name: str, facts: list[SchoolFact]) -> SchoolSummaryResult:
        allowed = eligible_detail_summary_facts(facts)
        fingerprint = self.detail_fingerprint(facts)
        cached = self.store.get_school_summary(school_id, fingerprint, DETAIL_SUMMARY_VERSION)
        if cached is not None:
            return cached
        missing = [label for field, label in _FIELDS.items() if not any(item.field == field for item in allowed)]
        if not allowed:
            result = SchoolSummaryResult(status="insufficient", fingerprint=fingerprint, missing_fields=missing)
            self.store.save_school_summary(school_id, DETAIL_SUMMARY_VERSION, result)
            return result
        selected: list[SchoolFact] = []
        for field in _FIELDS:
            field_facts = [fact for fact in allowed if fact.field == field]
            if field == "programs":
                home_facts = [fact for fact in field_facts if fact.source_id.startswith("home-row:")][:5]
                field_facts = home_facts + [fact for fact in field_facts
                                            if fact not in home_facts][:max(0, 2 - len(home_facts))]
            selected.extend(field_facts[:5 if field == "programs" else 2])
        try:
            draft = SchoolDetailSummaryDraft.model_validate(
                (self.generator or self._default_generator()).summarize_detail(school_name, selected)
            )
            by_id = {fact.id: fact for fact in selected}
            sections: dict[str, SummarySentence] = {}
            rejected_fields: set[str] = set()
            for section in draft.sections:
                if section.field not in _FIELDS or section.field in sections:
                    continue
                if any(by_id.get(fact_id) is None or by_id[fact_id].field != section.field
                       for fact_id in section.fact_ids):
                    rejected_fields.add(section.field)
                    continue
                if self._detail_sentence_supported(section, by_id):
                    sections[section.field] = SummarySentence(
                        text=section.text, fact_ids=section.fact_ids
                    )
                else:
                    rejected_fields.add(section.field)
        except SchoolSummaryGenerationError as exc:
            return SchoolSummaryResult(
                status="failed", fingerprint=fingerprint, missing_fields=missing,
                failure_reason=exc.reason,
            )
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
            return SchoolSummaryResult(
                status="failed", fingerprint=fingerprint, missing_fields=missing,
                failure_reason="generation_failed",
            )
        if not sections:
            return SchoolSummaryResult(
                status="failed", fingerprint=fingerprint, missing_fields=missing,
                failure_reason="validation_failed" if rejected_fields or draft.sections else "no_summary",
            )
        issues = {
            field: "validation_failed" if field in rejected_fields else "not_generated"
            for field in {fact.field for fact in selected}
            if field not in sections
        }
        result = SchoolSummaryResult(
            status="ready", fingerprint=fingerprint, sections=sections, missing_fields=missing,
            issues=issues,
        )
        self.store.save_school_summary(school_id, DETAIL_SUMMARY_VERSION, result)
        return result

    @staticmethod
    def _sentence_supported(sentence: SummarySentence, school_name: str, by_id: dict[str, SchoolFact]) -> bool:
        text = sentence.text.strip()
        chinese_count = len(re.findall(r"[\u4e00-\u9fff]", text))
        latin_count = len(re.findall(r"[A-Za-z]", text))
        if chinese_count < 4 or chinese_count * 5 < latin_count or _FORBIDDEN_CLAIMS.search(text):
            return False
        if any(fact_id not in by_id for fact_id in sentence.fact_ids):
            return False
        cited_fields = {by_id[fact_id].field for fact_id in sentence.fact_ids}
        if any(pattern.search(text) and not cited_fields.intersection(fields)
               for pattern, fields in _TOPIC_CITATIONS):
            return False
        cited = " ".join(
            f"{by_id[fact_id].value} {by_id[fact_id].excerpt}"
            for fact_id in sentence.fact_ids
        ) + " " + school_name
        if not set(re.findall(r"\d+(?:[.,]\d+)?", text)).issubset(
            set(re.findall(r"\d+(?:[.,]\d+)?", cited))
        ):
            return False
        for token in re.findall(r"\b[A-Z][A-Za-zÀ-ÿ]{2,}\b|\b(?:EUR|USD|GBP|TWD|NTD)\b", text):
            if token.casefold() not in cited.casefold():
                return False
        for symbol in ("€", "£", "¥", "$", "%"):
            if symbol in text and symbol not in cited:
                return False
        return True

    @staticmethod
    def _detail_sentence_supported(
        section: DetailSummarySection,
        by_id: dict[str, SchoolFact],
    ) -> bool:
        text = section.text.strip()
        chinese_count = len(re.findall(r"[\u4e00-\u9fff]", text))
        if chinese_count < 4 or _FORBIDDEN_CLAIMS.search(text):
            return False
        if not section.fact_ids or any(
            fact_id not in by_id or by_id[fact_id].field != section.field
            for fact_id in section.fact_ids
        ):
            return False
        return True

    @staticmethod
    def _default_generator():
        from exangent.adapters.azure.school_summarizer import AzureSchoolSummarizer

        return AzureSchoolSummarizer()
