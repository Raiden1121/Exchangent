"""Validate model estimates against the selected cohort and saved excerpts."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from exangent.domain.exploration_ranking import ExplorationPreference
from exangent.domain.preference_estimate import (
    PreferenceEstimate,
    SchoolEstimateInput,
)

ESTIMATE_PROMPT_VERSION = 6

_COST_WORDS = re.compile(
    r"生活費|物價|花費|費用|預算|住宿|房租|租金|每月支出|"
    r"cost|budget|rent|expense|affordab", re.IGNORECASE,
)


def _source_supports_direct_claim(estimate: PreferenceEstimate, excerpts: list[str]) -> bool:
    """Only verbatim claims may be labelled directly sourced; interpretation is mixed."""
    joined = " ".join(excerpts)
    if not estimate.value.strip() or estimate.value.strip() not in joined:
        return False
    interval = estimate.estimate_range
    if interval is None:
        return True
    return (f"{interval.lower:g}" in joined and f"{interval.upper:g}" in joined
            and interval.unit in joined and bool(re.search(r"month|monthly|每月|月", joined, re.IGNORECASE))
            and bool(re.search(r"housing|accommodation|rent|住宿|房租|租金|總計|合計", joined, re.IGNORECASE)))


class PreferenceEstimateService:
    def __init__(self, *, adapter=None):
        self.adapter = adapter

    def estimate(
        self, preferences: list[ExplorationPreference], schools: list[SchoolEstimateInput],
    ) -> list[PreferenceEstimate]:
        if not preferences or not schools:
            return []
        results: list[PreferenceEstimate] = []
        for start in range(0, len(preferences), 12):
            results.extend(self._estimate_batch(preferences[start:start + 12], schools))
        return results

    def _estimate_batch(
        self, preferences: list[ExplorationPreference], schools: list[SchoolEstimateInput],
    ) -> list[PreferenceEstimate]:
        allowed = {(school.school_id, preference.id) for school in schools for preference in preferences}
        unavailable_pairs = allowed & {
            (school.school_id, preference_id)
            for school in schools for preference_id in school.research_unavailable_preference_ids
        }
        if unavailable_pairs == allowed:
            return [PreferenceEstimate(school_id=school.school_id, preference_id=preference.id,
                                       basis="unknown", reason="偏好來源搜尋未完成，暫不估計。")
                    for preference in preferences for school in schools]
        adapter = self.adapter or self._default_adapter()
        payload = {
            "preferences": [{"id": item.id, "text": item.value, "key": item.key} for item in preferences],
            "schools": [school.model_dump(mode="json") for school in schools],
        }
        evidence = {school.school_id: {} for school in schools}
        direct_evidence_pairs = {
            (school.school_id, item.preference_id)
            for school in schools for item in school.evidence
            if item.preference_id and item.excerpt.strip()
        }
        preferences_by_id = {item.id: item for item in preferences}
        for school in schools:
            for item in school.evidence:
                evidence[school.school_id].setdefault(item.source_id, []).append(item)
        saved: dict[tuple[str, str], PreferenceEstimate] = {}
        seen_pairs: set[tuple[str, str]] = set()

        def collect(raw) -> None:
            items = raw.get("estimates", []) if isinstance(raw, dict) else raw.estimates
            for item in items:
                pair_hint = ((item.get("school_id"), item.get("preference_id")) if isinstance(item, dict)
                             else (getattr(item, "school_id", None), getattr(item, "preference_id", None)))
                if pair_hint in allowed:
                    seen_pairs.add(pair_hint)
                try:
                    estimate = PreferenceEstimate.model_validate(item)
                    pair = (estimate.school_id, estimate.preference_id)
                    if pair not in allowed or (pair in saved and saved[pair].score is not None):
                        continue
                    if pair in unavailable_pairs and estimate.score is not None:
                        continue
                    if estimate.basis == "general_knowledge" and estimate.source_quotes:
                        continue
                    if estimate.basis == "general_knowledge" and pair in direct_evidence_pairs:
                        continue
                    if estimate.basis in {"source_grounded", "mixed"} and not estimate.source_quotes:
                        continue
                    if estimate.basis == "unknown" and (estimate.source_quotes or estimate.estimate_range):
                        continue
                    preference = preferences_by_id[estimate.preference_id]
                    is_cost = bool(_COST_WORDS.search(f"{preference.key} {preference.value}"))
                    interval = estimate.estimate_range
                    if interval is not None and (interval.period or "").casefold() not in {
                        "month", "monthly", "per month", "每月", "月",
                    } and is_cost:
                        continue
                    if is_cost and estimate.basis != "unknown" and (
                        (interval is None and (not estimate.value.strip() or
                                               bool(re.search(r"\d", estimate.value))))
                        or (interval is not None and interval.includes_housing is not True)
                    ):
                        continue
                    matched_sources = []
                    for quote in estimate.source_quotes:
                        candidates = evidence[estimate.school_id].get(quote.source_id, [])
                        match = next((source for source in candidates if quote.excerpt in source.excerpt
                                      and source.preference_id in {None, estimate.preference_id}), None)
                        if match is None:
                            break
                        matched_sources.append(match)
                    if len(matched_sources) != len(estimate.source_quotes):
                        continue
                    if pair in direct_evidence_pairs and estimate.basis in {"source_grounded", "mixed"} and not any(
                        source.preference_id == estimate.preference_id for source in matched_sources
                    ):
                        continue
                    matched_excerpts = [source.excerpt for source in matched_sources]
                    if estimate.basis == "source_grounded" and (
                        preference.key == "climate"
                        or not _source_supports_direct_claim(estimate, matched_excerpts)
                        or any(source.status in {"partial", "conflict"} for quote in estimate.source_quotes
                               for source in evidence[estimate.school_id][quote.source_id]
                               if quote.excerpt in source.excerpt)
                    ):
                        estimate = estimate.model_copy(update={
                            "basis": "mixed",
                            "uncertainty": (estimate.uncertainty + "；" if estimate.uncertainty else "")
                                           + ("氣候來源提供觀測資料；與個人天氣偏好的符合程度仍由 AI 推論。"
                                              if preference.key == "climate" else
                                              "來源只支持部分敘述，估計含模型推論。"),
                        })
                    if estimate.basis == "general_knowledge" and not estimate.uncertainty.strip():
                        estimate = estimate.model_copy(update={
                            "uncertainty": "AI 主觀推估；缺少可核對的逐校來源。",
                        })
                    elif estimate.basis == "mixed" and not estimate.uncertainty.strip():
                        estimate = estimate.model_copy(update={
                            "uncertainty": "AI 推論只獲得部分來源支持，實際符合程度未核對。",
                        })
                    saved[pair] = estimate.model_copy(update={
                        "generated_at": estimate.generated_at or datetime.now(UTC)
                    })
                except (TypeError, ValueError):
                    continue

        try:
            collect(adapter.estimate(payload))
        except (OSError, RuntimeError, ValueError, TypeError):
            # A long excerpt batch can fail structured output parsing. Keep the
            # entire cohort for a consistent comparison while shrinking context.
            compact_payload = {
                **payload,
                "schools": [school.model_copy(update={"evidence": school.evidence[:3]})
                            .model_dump(mode="json") for school in schools],
                "focus_pairs": [{"school_id": school.school_id, "preference_id": preference.id}
                                for preference in preferences for school in schools],
                "reference_estimates": [],
            }
            collect(adapter.estimate(compact_payload))
        unresolved = [pair for pair in allowed if pair not in unavailable_pairs
                      and (pair not in saved or saved[pair].score is None)]
        if unresolved:
            focus = set(unresolved)
            retry_schools = []
            for school in schools:
                target_ids = {preference_id for school_id, preference_id in focus if school_id == school.school_id}
                relevant = [item for item in school.evidence if item.preference_id in target_ids]
                others = [item for item in school.evidence if item not in relevant]
                retry_schools.append(school.model_copy(update={
                    "evidence": (relevant + others)[:3],
                }).model_dump(mode="json"))
            retry_payload = {
                **payload,
                "schools": retry_schools,
                "focus_pairs": [{"school_id": school.school_id, "preference_id": preference.id}
                                for preference in preferences for school in schools
                                if (school.school_id, preference.id) in focus],
                "reference_estimates": [item.model_dump(mode="json") for item in saved.values()
                                        if item.score is not None],
            }
            try:
                collect(adapter.estimate(retry_payload))
            except (OSError, RuntimeError, ValueError, TypeError):
                pass  # Preserve accepted first-pass estimates when the focused retry fails.

        results = []
        for preference in preferences:
            for school in schools:
                pair = (school.school_id, preference.id)
                if pair in unavailable_pairs:
                    results.append(PreferenceEstimate(
                        school_id=school.school_id, preference_id=preference.id,
                        basis="unknown", reason="偏好來源搜尋未完成，暫不估計。",
                    ))
                    continue
                estimate = saved.get(pair)
                if estimate is not None:
                    if estimate.score is None and not estimate.reason.strip():
                        estimate = estimate.model_copy(update={"reason": "模型判斷目前無法合理估計。"})
                    results.append(estimate)
                else:
                    reason = ("模型回覆的估計未通過月費範圍或來源驗證。" if pair in seen_pairs
                              else "模型未回覆此校的偏好估計。")
                    results.append(PreferenceEstimate(
                        school_id=school.school_id, preference_id=preference.id,
                        basis="unknown", reason=reason,
                    ))
        return results

    @staticmethod
    def _default_adapter():
        from exangent.adapters.azure.preference_estimate import AzurePreferenceEstimator

        return AzurePreferenceEstimator()
