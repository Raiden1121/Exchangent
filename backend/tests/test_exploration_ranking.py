from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from exangent.domain.exploration_ranking import (
    CandidateHomeResult,
    SchoolRankingFacts,
    build_ranking_snapshot,
    preference_id,
    rerank,
    school_identity_key,
)
from exangent.domain.living_cost import ExchangeRateSnapshot, LivingCost
from exangent.domain.models import Candidate, HomeScreeningResult, PreferenceFactor
from exangent.domain.school_information import SchoolFact, SchoolSource


def candidate(candidate_id: str, name: str, country: str, program: str = "Exchange") -> Candidate:
    return Candidate(
        id=candidate_id,
        name=name,
        document_id=f"document-{candidate_id}",
        source_page=2,
        source_filename="partners.pdf",
        country=country,
        program=program,
        home_reviewed=True,
    )


def home_result(item: Candidate, status: str = "met") -> CandidateHomeResult:
    return CandidateHomeResult(
        candidate=item,
        result=HomeScreeningResult(status=status),
    )


def fact(item: Candidate, field: str, value: str, *, status: str = "usable") -> SchoolFact:
    return SchoolFact(
        id=f"{item.id}-{field}",
        school_id=item.id,
        field=field,
        value=value,
        excerpt=value,
        source_id=f"source-{item.id}",
        source_type="general_web",
        source_title=f"{item.name} factsheet",
        source_url=f"https://{item.id}.example.edu/info",
        content_hash="a" * 64,
        observed_at=date(2026, 11, 17),
        document_year="2026-2027",
        status=status,
    )


def build(
    entries: list[CandidateHomeResult],
    preferences: list[PreferenceFactor] | None = None,
    facts: dict | None = None,
    *,
    source_versions: dict[str, str] | None = None,
):
    versions = {"selection": "selection-v1", "rules": "rules-v1"}
    for school_facts in (facts or {}).values():
        if isinstance(school_facts, SchoolRankingFacts):
            for source_fact in school_facts.facts:
                versions.setdefault(source_fact.source_id, source_fact.content_hash)
            for source in school_facts.sources:
                versions.setdefault(source.source_id, source.content_hash or "")
            if school_facts.exchange_rates:
                versions.setdefault(
                    "exchange_rate_snapshot", school_facts.exchange_rates.snapshot_id
                )
        elif isinstance(school_facts, list):
            for source_fact in school_facts:
                versions.setdefault(source_fact.source_id, source_fact.content_hash)
    if source_versions:
        versions.update(source_versions)
    return build_ranking_snapshot(
        home_results=entries,
        facts_by_school=facts or {},
        confirmed_preferences=preferences or [],
        source_versions=versions,
        selection_version="selection-v1",
    )


def test_builds_full_ranking_and_top_ten_for_more_than_twenty_candidates():
    entries = [home_result(candidate(f"program-{i:02}", f"University {i:02}", "France")) for i in range(25)]
    snapshot = build(
        entries,
        [PreferenceFactor(key="destination", value="France", confirmed=True)],
    )

    result = rerank(snapshot, {})

    assert len(result.all) == 25
    assert len(result.top10) == 10
    assert result.top10 == result.all[:10]
    assert [school.rank for school in result.all] == list(range(1, 26))


def test_bilingual_country_cell_matches_confirmed_destination():
    item = candidate("fr-bilingual", "塞吉巴黎大學", "法國 France")
    snapshot = build(
        [home_result(item)],
        [PreferenceFactor(key="destination", value="France", confirmed=True)],
    )

    result = rerank(snapshot, {})

    assert result.all[0].preference_matches[0].status == "matched"
    assert result.all[0].score == 1


def test_missing_home_rules_explain_the_gap_without_internal_issue_codes():
    item = candidate("unknown-1", "Unknown University", "France")
    snapshot = build([CandidateHomeResult(
        candidate=item,
        result=HomeScreeningResult(status="unknown", issues=["home_rules_missing"]),
    )])

    result = rerank(snapshot, {})

    assert len(result.unknown) == 1
    assert any("本校公告" in reason for reason in result.unknown[0].unknown_reasons)
    assert all("home_rules_missing" not in reason for reason in result.unknown[0].unknown_reasons)


def test_same_school_programs_form_one_card_ranked_by_best_home_met_program():
    ai = candidate("program-ai", "Université Exemple", "France", "AI exchange")
    arts = candidate("program-arts", "Université Exemple", "France", "Fine Arts exchange")
    ai.document_id = arts.document_id = "selected-list"
    preferences = [PreferenceFactor(key="course_interest", value="machine learning", confirmed=True)]
    facts = {
        ai.id: SchoolRankingFacts(facts=[fact(ai, "courses", "Machine learning and robotics")]),
        arts.id: SchoolRankingFacts(facts=[fact(arts, "courses", "Fine arts and sculpture")]),
    }

    result = rerank(build([home_result(ai), home_result(arts)], preferences, facts), {})

    assert len(result.all) == 1
    school = result.all[0]
    assert len(school.programs) == 2
    assert school.best_program_id == ai.id
    assert school.programs[0].preference_matches[0].status == "matched"
    assert school.programs[1].preference_matches[0].status == "unknown"


def test_conflicting_course_information_remains_visible_but_does_not_score():
    item = candidate("conflicting-course", "Example University", "France")
    preference = PreferenceFactor(key="course_interest", value="Robotics", confirmed=True)
    conflicting = fact(item, "courses", "Robotics", status="conflict")
    snapshot = build(
        [home_result(item)], [preference],
        {school_identity_key(item): SchoolRankingFacts(facts=[conflicting])},
    )

    result = rerank(snapshot, {})

    assert result.all[0].preference_matches[0].status == "unknown"
    assert result.all[0].coverage == 0
    assert result.all[0].facts[0].status == "conflict"


def test_same_name_in_different_countries_is_not_merged():
    france = candidate("fr", "University of Example", "France")
    japan = candidate("jp", "University of Example", "Japan")
    result = rerank(build([home_result(france), home_result(japan)]), {})

    assert len(result.all) == 2
    assert result.all[0].school_key != result.all[1].school_key


def test_same_name_from_different_documents_is_not_merged_without_identity_evidence():
    first = candidate("first", "Université Exemple", "France")
    second = candidate("second", "Université Exemple", "France")
    result = rerank(build([home_result(first), home_result(second)]), {})

    assert len(result.all) == 2
    assert result.all[0].school_key != result.all[1].school_key


def test_same_name_with_distinct_campuses_is_not_merged():
    first = candidate("main", "Université Exemple", "France")
    second = candidate("lyon", "Université Exemple", "France")
    first.document_id = second.document_id = "selected-list"
    first.raw_cells["Campus"] = "Main Campus"
    second.raw_cells["Campus"] = "Lyon Campus"
    result = rerank(build([home_result(first), home_result(second)]), {})

    assert len(result.all) == 2
    assert result.all[0].school_key != result.all[1].school_key


def test_confirmed_preferences_have_stable_ids_and_unconfirmed_drafts_are_ignored():
    selected = PreferenceFactor(key="destination", value=" France ", confirmed=True)
    draft = PreferenceFactor(key="lifestyle", value="quiet", confirmed=False)
    item = candidate("fr", "University France", "France")
    snapshot = build([home_result(item)], [selected, draft])

    assert [preference.id for preference in snapshot.preferences] == [
        preference_id("destination", "france")
    ]
    assert snapshot.preferences[0].default_weight == 3


def test_weight_updates_rerank_same_snapshot_and_show_unknown_coverage_separately():
    france = candidate("fr", "A University", "France")
    japan = candidate("jp", "B University", "Japan")
    preferences = [
        PreferenceFactor(key="destination", value="France", confirmed=True),
        PreferenceFactor(key="lifestyle", value="student housing", confirmed=True),
    ]
    school_key = school_identity_key(japan)
    snapshot = build(
        [home_result(france), home_result(japan)],
        preferences,
        {school_key: SchoolRankingFacts(facts=[fact(japan, "housing", "Student housing available")])},
    )
    destination_id, lifestyle_id = [preference.id for preference in snapshot.preferences]

    destination_first = rerank(snapshot, {destination_id: 5, lifestyle_id: 0})
    lifestyle_first = rerank(snapshot, {destination_id: 0, lifestyle_id: 5})

    assert destination_first.all[0].school_name == "A University"
    assert lifestyle_first.all[0].school_name == "B University"
    japan_card = next(school for school in lifestyle_first.all if school.school_name == "B University")
    assert japan_card.coverage == pytest.approx(1.0)
    assert {match.status for match in japan_card.preference_matches} == {"matched", "not_matched"}
    balanced = rerank(snapshot, {})
    france_card = next(school for school in balanced.all if school.school_name == "A University")
    assert france_card.coverage == pytest.approx(0.5)
    assert any(match.status == "unknown" for match in france_card.preference_matches)


def test_explicit_mismatch_is_covered_but_missing_information_is_unknown():
    no_housing = candidate("no-housing", "No Housing University", "France")
    missing = candidate("missing", "Unknown University", "France")
    preferences = [PreferenceFactor(key="lifestyle", value="student housing", confirmed=True)]
    key = school_identity_key(no_housing)
    snapshot = build(
        [home_result(no_housing), home_result(missing)],
        preferences,
        {key: SchoolRankingFacts(facts=[fact(no_housing, "housing", "No student housing is available")])},
    )
    result = rerank(snapshot, {})

    assert result.all[0].preference_matches[0].status == "not_matched"
    assert result.all[0].coverage == 1
    assert result.all[1].preference_matches[0].status == "unknown"
    assert result.all[1].coverage == 0


def test_home_unknown_and_unmet_are_separate_from_ranked_schools():
    met = candidate("met", "Eligible University", "France")
    unknown = candidate("unknown", "Unknown University", "Japan")
    unmet = candidate("unmet", "Ineligible University", "Canada")
    result = rerank(
        build(
            [home_result(met, "met"), home_result(unknown, "unknown"), home_result(unmet, "unmet")]
        ),
        {},
    )

    assert [school.school_name for school in result.all] == ["Eligible University"]
    assert [school.school_name for school in result.unknown] == ["Unknown University"]
    assert [school.school_name for school in result.ineligible] == ["Ineligible University"]


def test_unknown_or_stale_living_cost_does_not_receive_budget_points():
    item = candidate("cost", "Cost University", "France")
    budget = PreferenceFactor(key="budget", value="TWD 20,000 per month", confirmed=True)
    key = school_identity_key(item)
    facts = SchoolRankingFacts(
        living_costs=[
            {
                "amount": "100000",
                "currency": "JPY",
                "period": "每月",
                "status": "usable",
                "source_id": "living-cost-source",
                "excerpt": "JPY 100000 per month",
            }
        ],
        as_of=date(2026, 11, 17),
    )

    result = rerank(build([home_result(item)], [budget], {key: facts}), {})

    assert result.all[0].preference_matches[0].status == "unknown"
    assert result.all[0].score == 0
    assert result.all[0].coverage == 0


def test_sourced_twd_living_cost_can_match_budget_and_keeps_its_citation():
    item = candidate("cost-twd", "Taipei Budget University", "France")
    budget = PreferenceFactor(key="budget", value="TWD 20,000 per month", confirmed=True)
    source_fact = fact(item, "living_cost", "TWD 15,000 per month")
    key = school_identity_key(item)
    snapshot = build(
        [home_result(item)],
        [budget],
        {key: SchoolRankingFacts(facts=[source_fact])},
    )

    result = rerank(snapshot, {})

    match = result.all[0].preference_matches[0]
    assert match.status == "matched"
    assert result.all[0].score == 1
    assert match.citations[0].source_type == "general_web"
    assert match.citations[0].content_hash == source_fact.content_hash


def test_budget_ranking_uses_dated_ecb_and_bank_cross_rate_evidence():
    item = candidate("cost-jpy", "Tokyo Budget University", "Japan")
    budget = PreferenceFactor(key="budget", value="USD 1,000 per month", confirmed=True)
    source = SchoolSource(
        source_id="living-cost-source",
        source_type="general_web",
        school_id=school_identity_key(item),
        school_name=item.name,
        country="Japan",
        content_hash="b" * 64,
        url="https://cost-jpy.example.edu/living",
        title="Estimated monthly costs",
        observed_at=date(2026, 11, 16),
    )
    rates = ExchangeRateSnapshot(
        snapshot_id="rates-2026-11-17",
        ecb_observed_at=date(2026, 11, 17),
        ecb_eur_rates={"USD": "1.10", "JPY": "160"},
        bank_observed_at=datetime(2026, 11, 17, 16, 1, tzinfo=ZoneInfo("Asia/Taipei")),
        bank_spot_sell_twd_per_unit={"EUR": "35.50", "USD": "32.90"},
    )
    key = school_identity_key(item)
    facts = SchoolRankingFacts(
        sources=[source],
        living_costs=[
            LivingCost(
                amount="90000",
                currency="JPY",
                period="每月",
                source_id=source.source_id,
                data_date=date(2026, 11, 16),
                excerpt="Monthly costs are JPY 90,000.",
            )
        ],
        exchange_rates=rates,
        as_of=date(2026, 11, 17),
    )

    result = rerank(build([home_result(item)], [budget], {key: facts}), {})

    match = result.all[0].preference_matches[0]
    assert match.status == "matched"
    assert {citation.source_type for citation in match.citations} == {
        "general_web",
        "ecb",
        "bank_of_taiwan",
    }


def test_stale_living_cost_fact_does_not_receive_budget_points():
    item = candidate("stale-cost", "Stale Cost University", "France")
    preference = PreferenceFactor(key="budget", value="TWD 20,000 per month", confirmed=True)
    stale_cost = fact(item, "living_cost", "TWD 15,000 per month", status="stale")
    snapshot = build(
        [home_result(item)],
        [preference],
        {school_identity_key(item): SchoolRankingFacts(facts=[stale_cost])},
    )

    result = rerank(snapshot, {})

    assert result.all[0].preference_matches[0].status == "unknown"
    assert result.all[0].coverage == 0


def test_outdated_source_version_cannot_match_descriptive_preference():
    item = candidate("outdated", "Outdated University", "France")
    source_fact = fact(item, "housing", "Student housing available")
    preference = PreferenceFactor(key="lifestyle", value="student housing", confirmed=True)
    key = school_identity_key(item)
    snapshot = build(
        [home_result(item)],
        [preference],
        {key: SchoolRankingFacts(facts=[source_fact])},
        source_versions={source_fact.source_id: "b" * 64},
    )

    result = rerank(snapshot, {})

    assert result.all[0].preference_matches[0].status == "unknown"
    assert result.all[0].coverage == 0


def test_all_zero_weights_disables_score_and_uses_stable_school_order():
    zed = candidate("zed", "Zed University", "France")
    alpha = candidate("alpha", "Alpha University", "Japan")
    preferences = [PreferenceFactor(key="destination", value="France", confirmed=True)]
    snapshot = build([home_result(zed), home_result(alpha)], preferences)
    weight = snapshot.preferences[0].id

    result = rerank(snapshot, {weight: 0})

    assert result.score_enabled is False
    assert all(school.score is None for school in result.all)
    assert [school.school_name for school in result.all] == ["Zed University", "Alpha University"]


def test_weight_values_outside_zero_to_five_are_rejected():
    item = candidate("fr", "University France", "France")
    snapshot = build(
        [home_result(item)],
        [PreferenceFactor(key="destination", value="France", confirmed=True)],
    )
    preference_key = snapshot.preferences[0].id

    with pytest.raises(ValueError, match="0 and 5"):
        rerank(snapshot, {preference_key: 6})


def test_ties_use_stable_identity_instead_of_input_order():
    zed = candidate("z", "Zed University", "France")
    alpha = candidate("a", "Alpha University", "France")
    preference = [PreferenceFactor(key="destination", value="France", confirmed=True)]

    first = rerank(build([home_result(zed), home_result(alpha)], preference), {})
    second = rerank(build([home_result(alpha), home_result(zed)], preference), {})

    assert [school.school_key for school in first.all] == [school.school_key for school in second.all]
    assert [school.school_name for school in first.all] == ["Alpha University", "Zed University"]
