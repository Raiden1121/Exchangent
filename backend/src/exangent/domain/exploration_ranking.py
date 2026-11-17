"""Pure ranking of reviewed partner programs and sourced school facts."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from exangent.domain import geography
from exangent.domain.city_cost_index import CityCostIndex
from exangent.domain.living_cost import (
    CostEstimate,
    ExchangeRateSnapshot,
    LivingCost,
    estimate_twd,
)
from exangent.domain.models import (
    Candidate,
    ConfirmedPreference,
    HomeAdministrativeTodo,
    HomeScreeningResult,
    PreferenceFactor,
    RequirementCheck,
)
from exangent.domain.ranking import (
    confirmed_preference_factors,
    normalize_preference_value,
    parse_budget_preference,
)
from exangent.domain.school_cost import SchoolCostSummary, summarize_school_costs
from exangent.domain.school_identity import country_code_for_label, make_school_identity
from exangent.domain.school_information import (
    SchoolFact,
    SchoolIntroFacts,
    SchoolSource,
    year_end,
)
from exangent.domain.student_budget import parse_monthly_total

PreferenceMatchStatus = Literal["matched", "not_matched", "unknown"]
HomeStatus = Literal["met", "unmet", "unknown"]
_PERIODS = {
    "month": "month",
    "monthly": "month",
    "per month": "month",
    "每月": "month",
    "月": "month",
    "year": "year",
    "yearly": "year",
    "annually": "year",
    "每年": "year",
    "週": "week",
    "周": "week",
    "week": "week",
    "weekly": "week",
    "semester": "semester",
    "per semester": "semester",
    "每學期": "semester",
    "每学期": "semester",
}
_NEGATION_BEFORE = re.compile(
    r"(?i)(?:\b(?:no|without)\s+(?:[\w-]+\s+){0,3}|不提供|沒有|无|無|未設|未設置|不設|不設置)\s*$"
)
_NEGATION_AFTER = re.compile(
    r"(?i)^\s*(?:(?:is|are|was|were|service\s+is)\s+)?"
    r"(?:not\b|unavailable\b|not\s+offered\b|不提供|沒有|无|無|未設|未設置|不設|不設置)"
)


class RankingCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    source_type: Literal[
        "home_pdf", "school_material", "general_web", "city_web", "ecb", "bank_of_taiwan", "geo_reference", "unknown"
    ]
    title: str
    excerpt: str
    url: str | None = None
    page: int | None = None
    observed_at: date | None = None
    document_year: str | None = None
    content_hash: str | None = None


class ExplorationPreference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    key: str
    value: str
    default_weight: int = Field(default=3, ge=0, le=5)


class CandidateHomeResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate: Candidate
    result: HomeScreeningResult


class SchoolRankingFacts(BaseModel):
    """Evidence ready for scoring; any import/search has already happened upstream."""

    model_config = ConfigDict(extra="forbid")

    facts: list[SchoolFact] = Field(default_factory=list)
    sources: list[SchoolSource] = Field(default_factory=list)
    living_costs: list[LivingCost] = Field(default_factory=list)
    exchange_rates: ExchangeRateSnapshot | None = None
    as_of: date = Field(default_factory=date.today)
    gaps: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    city: str | None = None
    city_index: CityCostIndex | None = None


class PreferenceMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preference_id: str
    key: str
    value: str
    status: PreferenceMatchStatus
    explanation: str
    citations: list[RankingCitation] = Field(default_factory=list)


class MonthlyCostCard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lower: str
    upper: str
    currency: str
    source_scope: Literal["school", "city_reference"]
    citations: list[RankingCitation] = Field(default_factory=list)


class CostEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["comparable", "partial", "missing"]
    reason: str
    partial_facts: list[SchoolFact] = Field(default_factory=list)


def describe_cost_evidence(facts: list[SchoolFact], summary: SchoolCostSummary) -> CostEvidence:
    budget = summary.monthly_budget
    if budget and budget.status == "comparable":
        return CostEvidence(status="comparable", reason=summary.comparison_reason)
    ids = {price.fact_id for price in summary.partial_prices}
    partial = [fact for fact in facts if fact.id in ids]
    return CostEvidence(
        status="partial" if budget or partial else "missing",
        reason=summary.comparison_reason,
        partial_facts=partial,
    )


class ExplorationProgram(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate: Candidate
    home_result: HomeScreeningResult
    school_key: str
    city: str | None = None
    city_index: CityCostIndex | None = None
    preference_matches: list[PreferenceMatch] = Field(default_factory=list)
    school_facts: list[SchoolFact] = Field(default_factory=list)
    source_gaps: list[str] = Field(default_factory=list)
    source_warnings: list[str] = Field(default_factory=list)


class ExplorationSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str
    selection_version: str
    source_versions: dict[str, str] = Field(default_factory=dict)
    preferences: list[ExplorationPreference] = Field(default_factory=list)
    programs: list[ExplorationProgram] = Field(default_factory=list)
    ranking_mode: Literal["preference_exploration", "home_screened"] = "home_screened"


class RankedProgram(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate: Candidate
    home_status: HomeStatus
    score: float | None = Field(default=None, ge=0, le=1)
    coverage: float | None = Field(default=None, ge=0, le=1)
    preference_matches: list[PreferenceMatch] = Field(default_factory=list)
    home_checks: list[RequirementCheck] = Field(default_factory=list)
    home_issues: list[str] = Field(default_factory=list)
    supplemental_prompts: list[str] = Field(default_factory=list)
    administrative_todos: list[HomeAdministrativeTodo] = Field(default_factory=list)


class RankedSchool(BaseModel):
    model_config = ConfigDict(extra="forbid")

    school_id: str
    school_key: str
    school_name: str
    country: str
    city: str | None = None
    monthly_cost: MonthlyCostCard | None = None
    school_cost: SchoolCostSummary = Field(default_factory=lambda: SchoolCostSummary(comparison_reason="尚未找到可核對的生活費數字。"))
    cost_evidence: CostEvidence = Field(default_factory=lambda: CostEvidence(status="missing", reason="尚未找到可核對的生活費數字。"))
    rank: int | None = Field(default=None, ge=1)
    home_status: HomeStatus
    score: float | None = Field(default=None, ge=0, le=1)
    coverage: float | None = Field(default=None, ge=0, le=1)
    best_program_id: str | None = None
    preference_matches: list[PreferenceMatch] = Field(default_factory=list)
    mismatch_reasons: list[str] = Field(default_factory=list)
    unknown_reasons: list[str] = Field(default_factory=list)
    supplemental_prompts: list[str] = Field(default_factory=list)
    administrative_todos: list[HomeAdministrativeTodo] = Field(default_factory=list)
    programs: list[RankedProgram] = Field(default_factory=list)
    facts: list[SchoolFact] = Field(default_factory=list)
    source_gaps: list[str] = Field(default_factory=list)
    source_warnings: list[str] = Field(default_factory=list)


class ExplorationRanking(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str
    ranking_mode: Literal["preference_exploration", "home_screened"] = "home_screened"
    score_enabled: bool
    weights: dict[str, int]
    top10: list[RankedSchool] = Field(default_factory=list)
    all: list[RankedSchool] = Field(default_factory=list)
    unknown: list[RankedSchool] = Field(default_factory=list)
    ineligible: list[RankedSchool] = Field(default_factory=list)


def preference_id(key: str, normalized_value: str) -> str:
    """Stable identity for one confirmed key/value preference."""
    normalized = normalize_preference_value(normalized_value)
    digest = hashlib.sha256(f"{key}\0{normalized}".encode()).hexdigest()
    return f"pref-{digest[:24]}"


def school_identity_key(candidate: Candidate | dict[str, Any]) -> str:
    candidate = candidate if isinstance(candidate, Candidate) else Candidate.model_validate(candidate)
    identity = make_school_identity(candidate.country, candidate.name)
    if not identity.identity_key:
        return f"candidate:{candidate.id}"
    campus = _candidate_campus(candidate)
    if campus:
        return f"{identity.identity_key}:campus:{campus}"
    # Rows from one reviewed source may describe alternate programs at one school.
    # Across documents, an equal name alone is not enough proof to merge them.
    return f"{identity.identity_key}:document:{candidate.document_id}"


def build_ranking_snapshot(
    home_results: list[CandidateHomeResult | dict[str, Any]],
    facts_by_school: dict[str, SchoolRankingFacts | SchoolIntroFacts | list | dict[str, Any]],
    confirmed_preferences: ConfirmedPreference
    | list[PreferenceFactor | dict[str, Any]]
    | dict[str, Any],
    source_versions: dict[str, str],
    selection_version: str | int,
) -> ExplorationSnapshot:
    """Freeze current home-screening and sourced preference evidence for reranking."""
    parsed_entries = [
        item if isinstance(item, CandidateHomeResult) else CandidateHomeResult.model_validate(item)
        for item in home_results
    ]
    ids = [entry.candidate.id for entry in parsed_entries]
    if len(ids) != len(set(ids)):
        raise ValueError("candidate IDs in home screening results must be unique")

    factors = confirmed_preference_factors(confirmed_preferences)
    preferences = [
        ExplorationPreference(
            id=preference_id(factor.key, factor.value),
            key=factor.key,
            value=factor.value.strip(),
        )
        for factor in factors
    ]
    grouping_keys_by_base: dict[str, set[str]] = {}
    for entry in parsed_entries:
        identity = make_school_identity(entry.candidate.country, entry.candidate.name)
        if identity.identity_key:
            grouping_keys_by_base.setdefault(identity.identity_key, set()).add(
                school_identity_key(entry.candidate)
            )
    programs: list[ExplorationProgram] = []
    for entry in parsed_entries:
        candidate = entry.candidate
        key = school_identity_key(candidate)
        identity = make_school_identity(candidate.country, candidate.name)
        can_use_base_facts = bool(
            identity.identity_key
            and len(grouping_keys_by_base.get(identity.identity_key, set())) == 1
        )
        school_facts = _lookup_school_facts(
            facts_by_school, key, candidate, identity.identity_key if can_use_base_facts else None
        )
        matches = [
            _match_preference(preference, candidate, school_facts, source_versions)
            for preference in preferences
        ]
        programs.append(
            ExplorationProgram(
                candidate=candidate,
                home_result=entry.result,
                school_key=key,
                city=school_facts.city,
                city_index=school_facts.city_index,
                preference_matches=matches,
                school_facts=school_facts.facts,
                source_gaps=school_facts.gaps,
                source_warnings=school_facts.warnings,
            )
        )

    programs.sort(key=lambda item: (item.school_key, item.candidate.id.casefold(), item.candidate.id))
    version = str(selection_version)
    fingerprint_data = {
        "selection_version": version,
        "source_versions": dict(sorted(source_versions.items())),
        "preferences": [item.model_dump(mode="json") for item in preferences],
        "programs": [item.model_dump(mode="json") for item in programs],
    }
    # An uploaded notice may contain drafted clauses without a single reviewed
    # eligibility rule. Those clauses cannot screen applicants yet, but they
    # must not hide the schools from a preference-only exploration list.
    unscreenable_issues = {
        "home_rules_missing",
        "home_rule_classification_unresolved",
        "home_rule_classification_unconfirmed",
    }
    no_reviewed_home_screen = bool(programs) and all(
        item.home_result.status == "unknown"
        and bool(unscreenable_issues.intersection(item.home_result.issues))
        and not any(
            check.requirement.home_rule_classification == "eligibility"
            and check.requirement.home_rule_classification_confirmed
            for check in item.home_result.checks
        )
        for item in programs
    )
    ranking_mode = "preference_exploration" if no_reviewed_home_screen else "home_screened"
    fingerprint_data["ranking_mode"] = ranking_mode
    fingerprint = hashlib.sha256(
        json.dumps(fingerprint_data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    return ExplorationSnapshot(
        snapshot_id=f"explore-{fingerprint}",
        selection_version=version,
        source_versions=source_versions,
        preferences=preferences,
        programs=programs,
        ranking_mode=ranking_mode,
    )


def rerank(snapshot: ExplorationSnapshot | dict[str, Any], weights: dict[str, int]) -> ExplorationRanking:
    """Recompute scores from a frozen snapshot; this function performs no research."""
    snapshot = snapshot if isinstance(snapshot, ExplorationSnapshot) else ExplorationSnapshot.model_validate(snapshot)
    valid_ids = {item.id for item in snapshot.preferences}
    unknown_ids = set(weights) - valid_ids
    if unknown_ids:
        raise ValueError(f"unknown preference IDs: {', '.join(sorted(unknown_ids))}")
    if any(type(value) is not int or value < 0 or value > 5 for value in weights.values()):
        raise ValueError("preference weights must be integers between 0 and 5")
    normalized_weights = {
        item.id: weights.get(item.id, item.default_weight) for item in snapshot.preferences
    }
    programs = [_rank_program(item, normalized_weights, snapshot.ranking_mode) for item in snapshot.programs]
    grouped: dict[str, list[tuple[ExplorationProgram, RankedProgram]]] = {}
    for source_program, ranked_program in zip(snapshot.programs, programs, strict=True):
        grouped.setdefault(source_program.school_key, []).append((source_program, ranked_program))

    ranked_schools: list[RankedSchool] = []
    unknown_schools: list[RankedSchool] = []
    ineligible_schools: list[RankedSchool] = []
    for school_key, school_programs in sorted(grouped.items()):
        ranked_school = _rank_school(school_key, school_programs, snapshot.ranking_mode)
        if ranked_school.home_status == "met" or (
            snapshot.ranking_mode == "preference_exploration" and ranked_school.home_status == "unknown"
        ):
            ranked_schools.append(ranked_school)
        elif ranked_school.home_status == "unknown":
            unknown_schools.append(ranked_school)
        else:
            ineligible_schools.append(ranked_school)

    ranked_schools.sort(key=_school_sort_key)
    score_enabled = any(value > 0 for value in normalized_weights.values()) and any(
        (school.coverage or 0) > 0 for school in ranked_schools
    )
    if score_enabled:
        next_rank = 1
        for index, school in enumerate(ranked_schools):
            if (school.coverage or 0) > 0:
                ranked_schools[index] = school.model_copy(update={"rank": next_rank})
                next_rank += 1
    unknown_schools.sort(key=_school_sort_key)
    ineligible_schools.sort(key=_school_sort_key)
    return ExplorationRanking(
        snapshot_id=snapshot.snapshot_id,
        ranking_mode=snapshot.ranking_mode,
        score_enabled=score_enabled,
        weights=normalized_weights,
        top10=ranked_schools[:10],
        all=ranked_schools,
        unknown=unknown_schools,
        ineligible=ineligible_schools,
    )


def _rank_program(item: ExplorationProgram, weights: dict[str, int], ranking_mode: str) -> RankedProgram:
    status = item.home_result.status
    matches = item.preference_matches
    denominator = sum(weights.values())
    score = None
    coverage = None
    if denominator and (status == "met" or ranking_mode == "preference_exploration"):
        score = sum(
            weights.get(match.preference_id, 0)
            for match in matches
            if match.status == "matched"
        ) / denominator
        coverage = sum(
            weights.get(match.preference_id, 0)
            for match in matches
            if match.status in {"matched", "not_matched"}
        ) / denominator
    prompts = [prompt.question for prompt in item.home_result.supplemental_prompts]
    return RankedProgram(
        candidate=item.candidate,
        home_status=status,
        score=round(score, 6) if score is not None and coverage else None,
        coverage=round(coverage, 6) if coverage is not None else None,
        preference_matches=matches,
        home_checks=item.home_result.checks,
        home_issues=item.home_result.issues,
        supplemental_prompts=prompts,
        administrative_todos=item.home_result.administrative_todos,
    )


_HOME_ISSUE_LABELS = {
    "home_rules_missing": "缺少可核對的本校公告資格規則；請補上本校甄選簡章。",
    "home_rule_classification_unresolved": "系統尚無法判定本校公告中的一項規則，需由資料維護者補充來源。",
    "home_rule_classification_unconfirmed": "本校公告中的一項規則尚未通過系統核對。",
    "home_source_not_reviewed": "本校公告來源尚未完成核對。",
    "candidate_not_reviewed": "所選學校的清單資料尚未保存。",
    "home_evidence_not_covered": "本校資格來源不足，暫無法完成初排。",
}


def _home_issue_text(issue: str) -> str:
    if issue in _HOME_ISSUE_LABELS:
        return _HOME_ISSUE_LABELS[issue]
    if issue and all(character.isascii() and (character.islower() or character.isdigit() or character == "_") for character in issue):
        return "本校資格證據尚待系統確認。"
    return issue


def _rank_school(
    school_key: str,
    programs: list[tuple[ExplorationProgram, RankedProgram]],
    ranking_mode: str,
) -> RankedSchool:
    ordered_programs = sorted(
        (ranked for _source, ranked in programs),
        key=lambda item: (
            item.home_status != "met",
            -(item.score or 0),
            item.candidate.id.casefold(),
            item.candidate.id,
        ),
    )
    eligible_programs = [item for item in ordered_programs if item.home_status == "met"]
    if eligible_programs:
        winner = eligible_programs[0]
        status: HomeStatus = "met"
    elif any(item.home_status == "unknown" for item in ordered_programs):
        winner = next(item for item in ordered_programs if item.home_status == "unknown")
        status = "unknown"
    else:
        winner = ordered_programs[0]
        status = "unmet"

    source_program = next(item for item, ranked in programs if ranked.candidate.id == winner.candidate.id)
    mismatches = [match.explanation for match in winner.preference_matches if match.status == "not_matched"]
    unknown_reasons = [match.explanation for match in winner.preference_matches if match.status == "unknown"]
    for ranked in ordered_programs:
        if ranked.home_status == "unknown":
            unknown_reasons.extend(_home_issue_text(issue) for issue in ranked.home_issues)
            unknown_reasons.extend(
                _home_issue_text(check.reason)
                for check in ranked.home_checks if check.status == "unknown"
            )
            unknown_reasons.extend(ranked.supplemental_prompts)
    unknown_reasons.extend(
        _home_issue_text(issue)
        for issue in (source_program.home_result.issues if status == "unknown" else [])
    )
    if status == "unknown" and not unknown_reasons:
        unknown_reasons.append("缺少已核對的本校條件或必要資格事實。")
    facts: dict[str, SchoolFact] = {}
    gaps: set[str] = set()
    warnings: set[str] = set()
    for source, _ranked in programs:
        for fact in source.school_facts:
            facts.setdefault(fact.id, fact)
        gaps.update(source.source_gaps)
        warnings.update(source.source_warnings)
    todo_by_key = {
        f"{todo.requirement.source_id}:{todo.requirement.field}:{todo.requirement.evidence.excerpt}": todo
        for _source, ranked in programs
        for todo in ranked.administrative_todos
    }
    school_cost = summarize_school_costs(
        list(facts.values()), None, date.today(), source_program.city_index,
    )
    monthly_cost = _card_monthly_cost(list(facts.values()), school_cost)
    return RankedSchool(
        school_id=school_key,
        school_key=school_key,
        school_name=winner.candidate.name or winner.candidate.id,
        country=winner.candidate.country,
        city=source_program.city,
        monthly_cost=monthly_cost,
        school_cost=school_cost,
        cost_evidence=describe_cost_evidence(list(facts.values()), school_cost),
        home_status=status,
        score=winner.score if status == "met" or ranking_mode == "preference_exploration" else None,
        coverage=winner.coverage if status == "met" or ranking_mode == "preference_exploration" else None,
        best_program_id=winner.candidate.id if status == "met" else None,
        preference_matches=winner.preference_matches,
        mismatch_reasons=mismatches,
        unknown_reasons=list(dict.fromkeys(unknown_reasons)),
        supplemental_prompts=list(
            dict.fromkeys(prompt for item in ordered_programs for prompt in item.supplemental_prompts)
        ),
        administrative_todos=list(todo_by_key.values()),
        programs=ordered_programs,
        facts=sorted(facts.values(), key=lambda fact: (fact.field, fact.source_id, fact.id)),
        source_gaps=sorted(gaps),
        source_warnings=sorted(warnings),
    )


def _school_sort_key(item: RankedSchool) -> tuple[float, float, str, str]:
    return (-(item.score or 0), -(item.coverage or 0), item.school_key.casefold(), item.best_program_id or "")


def _lookup_school_facts(
    facts_by_school: dict[str, Any],
    key: str,
    candidate: Candidate,
    base_identity_key: str | None,
) -> SchoolRankingFacts:
    values: list[SchoolRankingFacts] = []
    seen: set[str] = set()
    for lookup_key in (key, candidate.id, base_identity_key):
        if lookup_key and lookup_key not in seen and lookup_key in facts_by_school:
            seen.add(lookup_key)
            values.append(_coerce_school_facts(facts_by_school[lookup_key]))
    return _merge_school_facts(*values)


def _coerce_school_facts(value: Any) -> SchoolRankingFacts:
    if isinstance(value, SchoolRankingFacts):
        return value
    if isinstance(value, SchoolIntroFacts):
        return SchoolRankingFacts(
            facts=value.facts,
            sources=value.sources,
            gaps=value.gaps,
            warnings=value.warnings,
        )
    if isinstance(value, list):
        return SchoolRankingFacts(facts=value)
    if isinstance(value, dict):
        if "facts" not in value and all(isinstance(item, (SchoolFact, dict)) for item in value.values()):
            return SchoolRankingFacts(facts=list(value.values()))
        return SchoolRankingFacts.model_validate(value)
    raise TypeError("school facts must be a SchoolRankingFacts, SchoolIntroFacts, list, or mapping")


def _merge_school_facts(*values: SchoolRankingFacts | None) -> SchoolRankingFacts:
    present = [value for value in values if value is not None]
    if not present:
        return SchoolRankingFacts()
    facts: dict[str, SchoolFact] = {}
    sources: dict[str, SchoolSource] = {}
    costs: dict[tuple[str | None, str, str | None], LivingCost] = {}
    gaps: set[str] = set()
    warnings: set[str] = set()
    snapshots = {value.exchange_rates.snapshot_id: value.exchange_rates for value in present if value.exchange_rates}
    cities = {value.city for value in present if value.city}
    for value in present:
        for fact in value.facts:
            facts.setdefault(fact.id, fact)
        for source in value.sources:
            sources.setdefault(source.source_id, source)
        for cost in value.living_costs:
            costs.setdefault((cost.source_id, cost.currency, str(cost.amount)), cost)
        gaps.update(value.gaps)
        warnings.update(value.warnings)
    exchange_rates = next(iter(snapshots.values())) if len(snapshots) == 1 else None
    if len(snapshots) > 1:
        warnings.add("不同來源使用了不同匯率版本，預算比較維持未知。")
    return SchoolRankingFacts(
        facts=list(facts.values()),
        sources=list(sources.values()),
        living_costs=list(costs.values()),
        exchange_rates=exchange_rates,
        as_of=min(value.as_of for value in present),
        gaps=sorted(gaps),
        warnings=sorted(warnings),
        city=next(iter(cities)) if len(cities) == 1 else None,
        city_index=next((value.city_index for value in present if value.city_index is not None), None),
    )


def _card_monthly_cost(facts: list[SchoolFact], summary: SchoolCostSummary) -> MonthlyCostCard | None:
    if summary.monthly_budget is None or summary.monthly_budget.status != "comparable":
        return None
    available = []
    for fact in facts:
        if fact.field != "living_cost" or fact.status != "usable":
            continue
        parsed = parse_monthly_total(fact.value, fact.excerpt)
        if parsed is not None and fact.source_id == summary.monthly_budget.source_id and (
            str(parsed.lower), str(parsed.upper), parsed.currency
        ) == (
            summary.monthly_budget.lower, summary.monthly_budget.upper,
            summary.monthly_budget.currency,
        ):
            available.append((fact, parsed))
    school = [item for item in available if item[0].source_type != "city_web"]
    selected = school or available
    currencies = {parsed.currency for _fact, parsed in selected}
    if not selected or len(currencies) != 1:
        return None
    return MonthlyCostCard(
        lower=str(min(parsed.lower for _fact, parsed in selected)),
        upper=str(max(parsed.upper for _fact, parsed in selected)),
        currency=next(iter(currencies)),
        source_scope="school" if school else "city_reference",
        citations=[_cost_citation(
            LivingCost(amount=parsed.lower, currency=parsed.currency, period="month",
                       source_id=fact.source_id, excerpt=fact.excerpt), None, fact
        ) for fact, parsed in selected],
    )


def _match_preference(
    preference: ExplorationPreference,
    candidate: Candidate,
    facts: SchoolRankingFacts,
    source_versions: dict[str, str],
) -> PreferenceMatch:
    if preference.key == "destination":
        return _match_destination(preference, candidate, source_versions)
    if preference.key == "budget":
        return _match_budget(preference, facts, source_versions)
    if preference.key == "regional_travel":
        return _match_region(preference, candidate)
    if preference.key == "course_interest":
        fields = {"courses", "programs"}
    elif preference.key == "transport":
        fields = {"transport", "facilities", "overview"}
    else:
        fields = {"student_life", "facilities", "housing", "support_services", "overview"}
    return _match_descriptive_fact(preference, facts, fields, source_versions)


def _match_destination(
    preference: ExplorationPreference, candidate: Candidate, source_versions: dict[str, str]
) -> PreferenceMatch:
    preferred = preference.value.strip()
    actual = candidate.country.strip()
    if not preferred or not actual:
        return _unknown_match(preference, "已選學校列缺少可核對的國家。")
    preferred_code = geography.resolve_country_code(preferred) or country_code_for_label(preferred)
    actual_code = geography.resolve_country_code(actual) or country_code_for_label(actual)
    matched = preferred_code == actual_code if preferred_code and actual_code else (
        normalize_preference_value(preferred) == normalize_preference_value(actual)
    )
    citation = RankingCitation(
        source_id=f"home_pdf:{candidate.document_id}#page={candidate.source_page or ''}",
        source_type="home_pdf",
        title=candidate.source_filename or candidate.document_id,
        excerpt=f"{candidate.name}; country: {actual}; program: {candidate.program}",
        page=candidate.source_page,
        content_hash=source_versions.get(f"home_pdf:document:{candidate.document_id}"),
    )
    return PreferenceMatch(
        preference_id=preference.id,
        key=preference.key,
        value=preference.value,
        status="matched" if matched else "not_matched",
        explanation=(
            f"候選資料列的國家為 {actual}，符合已確認目的地。"
            if matched
            else f"候選資料列記載國家為 {actual}，與已確認目的地 {preferred} 不同。"
        ),
        citations=[citation],
    )


def _match_budget(
    preference: ExplorationPreference,
    facts: SchoolRankingFacts,
    source_versions: dict[str, str],
) -> PreferenceMatch:
    budget, reason = parse_budget_preference(preference.value)
    if budget is None:
        return _unknown_match(preference, f"已確認預算{reason}")
    cost_sources = _living_cost_sources(facts, source_versions)
    if not cost_sources:
        return _unknown_match(preference, "沒有可核對的完整每月生活費資料。")
    rates = facts.exchange_rates
    if rates and source_versions.get("exchange_rate_snapshot") != rates.snapshot_id:
        rates = None
    rates = rates or ExchangeRateSnapshot(ecb_observed_at=None, bank_observed_at=None)
    budget_cost = LivingCost(
        amount=budget.amount,
        currency=budget.currency,
        period=budget.period,
        status="usable",
    )
    budget_estimate = estimate_twd(budget_cost, rates, facts.as_of)
    if budget_estimate.status != "known" or budget_estimate.approximate_twd is None:
        return _unknown_match(preference, budget_estimate.unknown_reason or "預算幣別無法換算。")

    compatible: list[tuple[LivingCost, CostEstimate, CostEstimate, SchoolSource | None, SchoolFact | None]] = []
    for lower_cost, upper_cost, source, source_fact in cost_sources:
        if _normalize_period(lower_cost.period) != budget.period:
            continue
        lower = estimate_twd(lower_cost, rates, facts.as_of)
        upper = estimate_twd(upper_cost, rates, facts.as_of)
        if lower.status == upper.status == "known" and lower.approximate_twd is not None and upper.approximate_twd is not None:
            compatible.append((lower_cost, lower, upper, source, source_fact))
    if not compatible:
        return _unknown_match(preference, "費用期間、幣別、匯率或費用資料狀態不足，預算不計分。")
    # A school's own complete budget is more specific than a city guide.
    school_costs = [item for item in compatible if item[3] is None or item[3].source_type != "city_web"]
    chosen = school_costs or compatible
    lower_bound = min(item[1].approximate_twd for item in chosen)
    upper_bound = max(item[2].approximate_twd for item in chosen)
    citations = [_cost_citation(cost, source, source_fact) for cost, _low, _high, source, source_fact in chosen]
    citations.extend(_rate_citation(rate) for rate in chosen[0][1].rates_used)
    within_budget = budget_estimate.approximate_twd >= upper_bound
    above_budget = budget_estimate.approximate_twd < lower_bound
    if not within_budget and not above_budget:
        return PreferenceMatch(
            preference_id=preference.id, key=preference.key, value=preference.value,
            status="unknown", explanation="已確認預算落在城市月生活費估計範圍內，暫不計分。",
            citations=citations,
        )
    scope = "城市參考估算" if not school_costs else "學校月生活費估算"
    return PreferenceMatch(
        preference_id=preference.id,
        key=preference.key,
        value=preference.value,
        status="matched" if within_budget else "not_matched",
        explanation=(
            f"{scope}約新臺幣 {lower_bound}–{upper_bound}／月，上限未超過已確認預算。"
            if within_budget else f"{scope}約新臺幣 {lower_bound}–{upper_bound}／月，下限高於已確認預算。"
        ),
        citations=citations,
    )


def _match_descriptive_fact(
    preference: ExplorationPreference,
    facts: SchoolRankingFacts,
    fields: set[str],
    source_versions: dict[str, str],
) -> PreferenceMatch:
    relevant = [
        fact
        for fact in facts.facts
        if fact.field in fields and fact.status == "usable"
        and source_versions.get(fact.source_id) == fact.content_hash
    ]
    if not relevant:
        stale_or_conflict = any(fact.field in fields for fact in facts.facts)
        reason = (
            "相關介紹資料已過期或互相矛盾，暫不計分。"
            if stale_or_conflict
            else "沒有可引用的相關學校介紹資料。"
        )
        return _unknown_match(preference, reason)
    terms = _terms(preference.value)
    positive: list[tuple[SchoolFact, str]] = []
    negative: list[tuple[SchoolFact, str]] = []
    for item in relevant:
        text = f"{item.value} {item.excerpt}"
        for term in terms:
            match = _find_term(text, term)
            if match is None:
                continue
            start, end = match
            normalized_text = normalize_preference_value(text)
            before = normalized_text[max(0, start - 40) : start]
            after = normalized_text[end : end + 32]
            has_negation = bool(_NEGATION_BEFORE.search(before) or _NEGATION_AFTER.search(after))
            (negative if has_negation else positive).append((item, term))
    if positive and negative:
        return _unknown_match(preference, "相關介紹資料同時出現符合與不符描述，暫不計分。")
    if positive:
        citations = [_fact_citation(item, facts.sources) for item, _term in _unique_fact_terms(positive)]
        matched_terms = sorted({term for _fact, term in positive})
        return PreferenceMatch(
            preference_id=preference.id,
            key=preference.key,
            value=preference.value,
            status="matched",
            explanation=f"學校介紹資料明列相關內容：{', '.join(matched_terms)}。",
            citations=citations,
        )
    if negative:
        citations = [_fact_citation(item, facts.sources) for item, _term in _unique_fact_terms(negative)]
        return PreferenceMatch(
            preference_id=preference.id,
            key=preference.key,
            value=preference.value,
            status="not_matched",
            explanation="學校介紹資料明確表示此項服務或設施不提供。",
            citations=citations,
        )
    return _unknown_match(preference, "資料沒有明確回答這項偏好；未提及不代表沒有。")


def _match_region(preference: ExplorationPreference, candidate: Candidate) -> PreferenceMatch:
    country_code = geography.resolve_country_code(candidate.country) or country_code_for_label(candidate.country)
    signal = geography.neighboring_countries(country_code) if country_code else None
    if signal is None or signal.status != "known":
        return _unknown_match(preference, "目前沒有可用且版本固定的國家鄰接資料。")
    requested = [
        code
        for term in _terms(preference.value)
        if (code := geography.resolve_country_code(term)) is not None
    ]
    generic = any(token in normalize_preference_value(preference.value) for token in ("nearby", "neighbor", "鄰近", "附近", "鄰國"))
    if not requested and not generic:
        return _unknown_match(preference, "旅遊偏好不是可辨識的鄰國需求。")
    if requested:
        matched = any(code in signal.adjacent_country_codes for code in requested)
        explanation = "所選目的地與交換校所在國有陸地鄰接。" if matched else "此資料沒有列出所選目的地為交換校所在國的陸地鄰國。"
    else:
        matched = bool(signal.adjacent_country_codes)
        explanation = "交換校所在國有陸地鄰國；這不代表實際交通或入境可行。" if matched else "此資料沒有列出陸地鄰國。"
    citation = RankingCitation(
        source_id=f"geo:{signal.dataset_name}:{signal.dataset_version}",
        source_type="geo_reference",
        title=f"{signal.dataset_name} {signal.dataset_version}",
        excerpt=f"{signal.country_name or candidate.country}: {', '.join(signal.adjacent_country_names)}",
        url=signal.source_url,
        content_hash=signal.source_sha256,
    )
    return PreferenceMatch(
        preference_id=preference.id,
        key=preference.key,
        value=preference.value,
        status="matched" if matched else "not_matched",
        explanation=explanation,
        citations=[citation],
    )


def _fact_citation(fact: SchoolFact, sources: list[SchoolSource]) -> RankingCitation:
    source = next((item for item in sources if item.source_id == fact.source_id), None)
    return RankingCitation(
        source_id=fact.source_id,
        source_type=fact.source_type,
        title=source.title if source and source.title else fact.source_title,
        excerpt=fact.excerpt,
        url=fact.source_url or (source.url if source else None),
        page=fact.source_page or (source.page_number if source else None),
        observed_at=fact.observed_at or (source.observed_at if source else None),
        document_year=fact.document_year or (source.document_year if source else None),
        content_hash=fact.content_hash,
    )


def _living_cost_sources(
    facts: SchoolRankingFacts, source_versions: dict[str, str]
) -> list[tuple[LivingCost, LivingCost, SchoolSource | None, SchoolFact | None]]:
    cost_facts = [fact for fact in facts.facts if fact.field == "living_cost"]
    budget = summarize_school_costs(cost_facts, facts.exchange_rates, facts.as_of).monthly_budget
    if cost_facts and (budget is None or budget.status != "comparable"):
        return []
    sources_by_id = {source.source_id: source for source in facts.sources}
    result: list[tuple[LivingCost, LivingCost, SchoolSource | None, SchoolFact | None]] = []
    used_ids: set[tuple[str | None, str, str]] = set()
    for cost in facts.living_costs:
        source = sources_by_id.get(cost.source_id or "")
        if source is None or not source.content_hash:
            continue
        if source_versions.get(source.source_id) != source.content_hash:
            continue
        used_ids.add((cost.source_id, str(cost.currency), str(cost.amount)))
        parsed = parse_monthly_total(cost.excerpt or "", cost.excerpt or "")
        if parsed is None or _normalize_period(cost.period) != "month" or cost.status != "usable":
            continue
        if budget and (cost.source_id, str(parsed.lower), str(parsed.upper), parsed.currency) != (
            budget.source_id, budget.lower, budget.upper, budget.currency,
        ):
            continue
        if year_end(source.document_year) is None or year_end(source.document_year) < facts.as_of.year - 2:
            continue
        if not re.search(r"(?i)\b(?:housing|rent|accommodation)\b|房租|住宿", cost.excerpt or ""):
            continue
        result.append((cost.model_copy(update={"amount": parsed.lower}),
                       cost.model_copy(update={"amount": parsed.upper}), source, None))

    for fact in facts.facts:
        if fact.field != "living_cost" or fact.status not in {"usable", "stale", "conflict"}:
            continue
        if source_versions.get(fact.source_id) != fact.content_hash:
            continue
        parsed = parse_monthly_total(fact.value, fact.excerpt)
        if parsed is None or budget is None or (
            fact.source_id, str(parsed.lower), str(parsed.upper), parsed.currency,
        ) != (budget.source_id, budget.lower, budget.upper, budget.currency):
            continue
        key = (fact.source_id, parsed.currency, str(parsed.lower))
        if key in used_ids:
            continue
        source = sources_by_id.get(fact.source_id)
        result.append(
            (
                LivingCost(
                    amount=parsed.lower,
                    currency=parsed.currency,
                    period="month",
                    status=fact.status,
                    data_date=fact.observed_at,
                    valid_period=fact.valid_period,
                    source_id=fact.source_id,
                    excerpt=fact.excerpt,
                ),
                LivingCost(
                    amount=parsed.upper, currency=parsed.currency, period="month",
                    status=fact.status, data_date=fact.observed_at,
                    valid_period=fact.valid_period, source_id=fact.source_id, excerpt=fact.excerpt,
                ), source, fact,
            )
        )
    return result


def _cost_citation(
    cost: LivingCost, source: SchoolSource | None, fact: SchoolFact | None
) -> RankingCitation:
    return RankingCitation(
        source_id=cost.source_id or (source.source_id if source else "living-cost:unknown"),
        source_type=(source.source_type if source else fact.source_type if fact else "unknown"),
        title=(source.title if source and source.title else fact.source_title if fact else "生活費來源（來源資訊缺失）"),
        excerpt=cost.excerpt or f"{cost.amount} {cost.currency}／{cost.period}",
        url=source.url if source else fact.source_url if fact else None,
        page=source.page_number if source else fact.source_page if fact else None,
        observed_at=cost.data_date or (source.observed_at if source else fact.observed_at if fact else None),
        document_year=source.document_year if source else fact.document_year if fact else None,
        content_hash=source.content_hash if source else fact.content_hash if fact else None,
    )


def _rate_citation(rate) -> RankingCitation:
    return RankingCitation(
        source_id=f"{rate.source}:{rate.currency}:{rate.observed_at.isoformat()}",
        source_type=rate.source,
        title="ECB 歐元參考匯率" if rate.source == "ecb" else "臺灣銀行即期賣出匯率",
        excerpt=f"{rate.currency} {rate.rate}; {rate.direction}",
        url=rate.source_url,
        observed_at=rate.observed_at,
    )


def _unknown_match(preference: ExplorationPreference, explanation: str) -> PreferenceMatch:
    return PreferenceMatch(
        preference_id=preference.id,
        key=preference.key,
        value=preference.value,
        status="unknown",
        explanation=explanation,
    )


def _normalize_period(value: str | None) -> str | None:
    if not value:
        return None
    normalized = normalize_preference_value(value)
    if normalized in _PERIODS:
        return _PERIODS[normalized]
    parsed, _reason = parse_budget_preference(f"TWD 1 per {normalized}")
    return parsed.period if parsed else None


def _candidate_campus(candidate: Candidate) -> str | None:
    for header, value in candidate.raw_cells.items():
        normalized_header = normalize_preference_value(header)
        if normalized_header in {"campus", "campus name", "校區", "校区"} and value.strip():
            return normalize_preference_value(value)
    return None


def _terms(value: str) -> list[str]:
    parts = [part.strip() for part in re.split(r"[,;，；、\n]+", value) if part.strip()]
    return parts or [value.strip()]


def _find_term(text: str, term: str) -> tuple[int, int] | None:
    normalized = normalize_preference_value(text)
    target = normalize_preference_value(term)
    if target and target in normalized:
        start = normalized.find(target)
        return start, start + len(target)
    return None


def _unique_fact_terms(items: list[tuple[SchoolFact, str]]) -> list[tuple[SchoolFact, str]]:
    result: list[tuple[SchoolFact, str]] = []
    seen: set[str] = set()
    for fact, term in items:
        if fact.id not in seen:
            seen.add(fact.id)
            result.append((fact, term))
    return result
