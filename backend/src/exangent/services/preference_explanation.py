"""Validate every LLM sentence against the verified comparison supplied to it."""

from __future__ import annotations

import re

from exangent.domain.exploration_ranking import PreferenceMatch
from exangent.domain.preference_explanation import (
    PersonalizedExplanation,
    PersonalizedExplanationDraft,
)

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_ELIGIBILITY = re.compile(r"申請資格已符合|符合申請資格|保證錄取|一定錄取|eligible to apply|guaranteed admission", re.IGNORECASE)
_MONTHLY_COST = re.compile(r"每月.{0,8}(?:花費|費用|歐元|台幣|元|EUR|TWD)|(?:EUR|TWD|歐元|台幣).{0,8}(?:每月|月費)", re.IGNORECASE)
_COST_HIGHER = re.compile(r"(?:物價|生活費|費用).{0,8}(?:較高|較貴|更高|更貴)")
_COST_LOWER = re.compile(r"(?:物價|生活費|費用).{0,8}(?:較低|較便宜|更低|更便宜)")
_ROUTE_LONGER = re.compile(r"(?:路程|交通|時間).{0,8}(?:較長|較久|更長|更久|較遠)")
_ROUTE_SHORTER = re.compile(r"(?:路程|交通|時間).{0,8}(?:較短|較快|更短|更快|較近)")
_CURRENCY = re.compile(r"\b(?:EUR|TWD|USD|GBP|CZK|PLN)\b|歐元|台幣|美元|英鎊|克朗|茲羅提", re.IGNORECASE)
_TIME_UNIT = re.compile(r"\b(?:minutes?|mins?)\b|分鐘", re.IGNORECASE)
_DISTANCE_UNIT = re.compile(r"\b(?:km|kilometres?|kilometers?)\b|公里", re.IGNORECASE)
_NAMED_AIRPORT = re.compile(r"\b(?:[A-Z][a-z]+\s+){1,4}Airport\b")


def _unsupported_direction(text: str, matches: list[PreferenceMatch]) -> bool:
    for match in matches:
        if match.metric in {"city_price_index", "monthly_student_budget"}:
            if match.status == "matched" and _COST_HIGHER.search(text):
                return True
            if match.status == "not_matched" and _COST_LOWER.search(text):
                return True
        if match.metric in {"transit_minutes", "distance_km"}:
            if match.status == "matched" and _ROUTE_LONGER.search(text):
                return True
            if match.status == "not_matched" and _ROUTE_SHORTER.search(text):
                return True
    return False


class PreferenceExplanationService:
    def __init__(self, *, generator=None):
        self.generator = generator

    def explain(self, school_name: str, matches: list[PreferenceMatch]) -> PersonalizedExplanation:
        supported = [item for item in matches if item.status in {"matched", "not_matched"} and item.citations]
        if not supported:
            return PersonalizedExplanation(status="insufficient")
        payload = [item.model_dump(mode="json") for item in supported]
        generator = self.generator or self._default_generator()
        try:
            draft = PersonalizedExplanationDraft.model_validate(generator.explain(school_name, payload))
        except (OSError, RuntimeError, ValueError, TypeError):
            return PersonalizedExplanation(status="unavailable")
        by_id = {citation.source_id: citation for item in supported for citation in item.citations}
        matches_by_id = {citation.source_id: item for item in supported for citation in item.citations}
        sentences = []
        for sentence in draft.sentences:
            cited = [matches_by_id[citation_id] for citation_id in sentence.citation_ids
                     if citation_id in matches_by_id]
            cited_text = " ".join(
                f"{matches_by_id[citation_id].explanation} {by_id[citation_id].excerpt}"
                for citation_id in sentence.citation_ids if citation_id in by_id
            ).casefold()
            if (_ELIGIBILITY.search(sentence.text)
                    or not all(citation_id in by_id for citation_id in sentence.citation_ids)
                    or (_MONTHLY_COST.search(sentence.text) and all(
                        matches_by_id[citation_id].metric == "city_price_index"
                        for citation_id in sentence.citation_ids
                    ))
                    or not set(_NUMBER.findall(sentence.text)) <= {
                        number for citation_id in sentence.citation_ids
                        for value in (matches_by_id[citation_id].explanation,
                                      by_id[citation_id].excerpt)
                        for number in _NUMBER.findall(value)
                    }
                    or _unsupported_direction(sentence.text,
                                              cited)
                    or (_CURRENCY.search(sentence.text) and all(
                        item.metric == "city_price_index" for item in cited
                    ))
                    or (_DISTANCE_UNIT.search(sentence.text) and all(
                        item.metric == "transit_minutes" for item in cited
                    ))
                    or (_TIME_UNIT.search(sentence.text) and all(
                        item.metric == "distance_km" for item in cited
                    ))
                    or any(name.casefold() not in cited_text
                           for name in _NAMED_AIRPORT.findall(sentence.text))):
                continue
            sentences.append(sentence)
        return PersonalizedExplanation(status="ready" if sentences else "insufficient", sentences=sentences)

    @staticmethod
    def _default_generator():
        from exangent.adapters.azure.preference_research import AzurePreferenceExplainer

        return AzurePreferenceExplainer()
