from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from exangent.domain.city_cost_index import CityCostIndex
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
from exangent.domain.preference_estimate import PreferenceEstimate
from exangent.domain.preference_research import (
    PreferenceEvidence,
    PreferenceTopicResult,
    ResearchIntent,
)
from exangent.domain.school_information import SchoolFact, SchoolSource
from exangent.domain.school_list_fit import SchoolListFit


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


def test_planner_gap_does_not_score_descriptive_fact_by_keyword():
    item = candidate("school-one", "Example University", "France")
    pref = PreferenceFactor(key="lifestyle", value="生活費用不要太高", confirmed=True)
    school_facts = SchoolRankingFacts(
        preference_research_active=True,
        facts=[fact(item, "student_life", "生活費用不要太高的學生歡迎參加社團")],
    )

    snapshot = build([home_result(item)], [pref], {item.id: school_facts})

    match = snapshot.programs[0].preference_matches[0]
    assert match.status == "unknown"
    assert match.contribution is None


def test_missing_home_notice_does_not_split_pdf_met_and_unknown_schools():
    items = [candidate(f"pdf-{i}", f"University {i}", "France") for i in range(3)]
    entries = [CandidateHomeResult(
        candidate=item,
        result=HomeScreeningResult(status="unknown", issues=["home_rules_missing"]),
        school_list_fit=SchoolListFit(status=status, source_title="partners.pdf", source_page=2),
    ) for item, status in zip(items, ("met", "unknown", "unmet"), strict=True)]
    pref = PreferenceFactor(key="lifestyle", value="生活費低一點", confirmed=True)
    pref_id = preference_id(pref.key, pref.value)
    facts = {school_identity_key(item): SchoolRankingFacts(preference_estimates=[PreferenceEstimate(
        school_id=school_identity_key(item), preference_id=pref_id, score=score,
        value="含住宿的學生每月費用估計", reason="依一般知識估計", basis="general_knowledge",
    )]) for item, score in zip(items, (0.6, 0.8, 0.9), strict=True)}

    snapshot = build(entries, [pref], facts)
    ranked = rerank(snapshot, {})

    assert snapshot.ranking_mode == "preference_exploration"
    assert {school.school_name for school in ranked.all} == {"University 0", "University 1"}
    assert ranked.unknown == []
    assert [school.school_name for school in ranked.ineligible] == ["University 2"]
    assert ranked.score_enabled is True


def test_relative_city_prices_rank_only_comparable_selected_schools():
    items = [candidate(f"city-{i}", f"University {i}", "France") for i in range(3)]
    intent = ResearchIntent(preference_id=preference_id("lifestyle", "生活費用不要太高"),
                            text="生活費用不要太高", topic="相對物價", scope="city",
                            metric="city_price_index", direction="lower",
                            query_templates=["{city} cost of living index"])
    indexes = [CityCostIndex(
        city=city, country="France", metric="cost_of_living_index", value=value,
        baseline="New York City = 100", includes_rent=False, period="2026-11",
        source_url=f"https://licensed.example.org/{city}", provider="fixture",
        observed_at=date(2026, 11, 17), licence_status="authorized_api",
    ) for city, value in [("Lyon", 45), ("Paris", 60)]]
    facts = {
        school_identity_key(item): SchoolRankingFacts(city=index.city, city_index=index,
            as_of=date(2026, 11, 18),
            preference_topics=[PreferenceTopicResult(intent=intent, status="usable", reason="已核對城市指標。")])
        for item, index in zip(items[:2], indexes)
    }
    facts[school_identity_key(items[2])] = SchoolRankingFacts(city="Nice", preference_topics=[
        PreferenceTopicResult(intent=intent, status="missing", reason="城市指標缺失。")
    ])

    ranked = rerank(build([home_result(item) for item in items],
                          [PreferenceFactor(key="lifestyle", value="生活費用不要太高", confirmed=True)], facts), {})

    by_name = {school.school_name: school for school in ranked.all}
    assert by_name["University 0"].score == 1
    assert by_name["University 1"].score == 0
    assert by_name["University 2"].score is None
    assert by_name["University 0"].preference_matches[0].comparison_group_size == 2
    assert by_name["University 2"].preference_matches[0].status == "unknown"


def test_qualitative_research_does_not_erase_verified_destination_match():
    items = [candidate(f"qual-{i}", f"University {i}", "France") for i in range(2)]
    intent = ResearchIntent(preference_id=preference_id("destination", "France"),
                            text="France", topic="法國", scope="school", metric="qualitative",
                            direction="match", query_templates=[])
    facts = {school_identity_key(item): SchoolRankingFacts(preference_topics=[
        PreferenceTopicResult(intent=intent, status="usable", reason="已核對。")
    ]) for item in items}
    ranked = rerank(build([home_result(item) for item in items],
                          [PreferenceFactor(key="destination", value="France", confirmed=True)], facts), {})
    assert [school.score for school in ranked.all] == [1, 1]


def test_numeric_preference_respects_higher_direction():
    items = [candidate(f"high-{i}", f"University {i}", "France") for i in range(2)]
    intent = ResearchIntent(preference_id=preference_id("lifestyle", "偏好較高物價"),
                            text="偏好較高物價", topic="相對物價", scope="city",
                            metric="city_price_index", direction="higher",
                            query_templates=["{city} price index"])
    facts = {school_identity_key(item): SchoolRankingFacts(
        city=f"City {i}", as_of=date(2026, 11, 18), city_index=CityCostIndex(
            city=f"City {i}", country="France", metric="cost_of_living_index",
            value=40 + 20 * i, baseline="New York City = 100", includes_rent=False,
            period="2026-11", source_url=f"https://licensed.example.org/{i}",
            provider="fixture", observed_at=date(2026, 11, 17), licence_status="authorized_api",
        ), preference_topics=[PreferenceTopicResult(intent=intent, status="usable", reason="已核對。")],
    ) for i, item in enumerate(items)}
    ranked = rerank(build([home_result(item) for item in items],
                          [PreferenceFactor(key="lifestyle", value="偏好較高物價", confirmed=True)], facts), {})
    by_name = {school.school_name: school for school in ranked.all}
    assert by_name["University 0"].score == 0
    assert by_name["University 1"].score == 1


def test_relative_city_prices_do_not_mix_periods():
    items = [candidate(f"period-{i}", f"University {i}", "France") for i in range(2)]
    intent = ResearchIntent(preference_id=preference_id("lifestyle", "生活費用不要太高"),
                            text="生活費用不要太高", topic="相對物價", scope="city",
                            metric="city_price_index", direction="lower",
                            query_templates=["{city} cost of living index"])
    facts = {school_identity_key(item): SchoolRankingFacts(city=f"City {i}", city_index=CityCostIndex(
        city=f"City {i}", country="France", metric="cost_of_living_index", value=40 + i * 10,
        baseline="New York City = 100", includes_rent=False, period=f"2026-{i + 10}",
        source_url=f"https://licensed.example.org/{i}", provider="fixture",
        observed_at=date(2026, 11, 17), licence_status="authorized_api",
    ), preference_topics=[PreferenceTopicResult(intent=intent, status="usable", reason="已核對城市指標。")])
        for i, item in enumerate(items)}

    ranked = rerank(build([home_result(item) for item in items],
                          [PreferenceFactor(key="lifestyle", value="生活費用不要太高", confirmed=True)], facts), {})

    assert ranked.score_enabled is False


def test_relative_city_prices_reject_stale_index_even_when_periods_match():
    items = [candidate(f"stale-{i}", f"University {i}", "France") for i in range(2)]
    intent = ResearchIntent(preference_id=preference_id("lifestyle", "生活費用不要太高"),
                            text="生活費用不要太高", topic="相對物價", scope="city",
                            metric="city_price_index", direction="lower",
                            query_templates=["{city} cost of living index"])
    facts = {school_identity_key(item): SchoolRankingFacts(
        city=f"City {i}", as_of=date(2026, 11, 18), city_index=CityCostIndex(
            city=f"City {i}", country="France", metric="cost_of_living_index",
            value=40 + i * 10, baseline="New York City = 100", includes_rent=False,
            period="2020-11", source_url=f"https://licensed.example.org/{i}",
            provider="fixture", observed_at=date(2020, 11, 17), licence_status="authorized_api",
        ), preference_topics=[PreferenceTopicResult(intent=intent, status="usable", reason="已核對城市指標。")],
    ) for i, item in enumerate(items)}
    ranked = rerank(build([home_result(item) for item in items],
                          [PreferenceFactor(key="lifestyle", value="生活費用不要太高", confirmed=True)], facts), {})
    assert ranked.score_enabled is False
    assert all(school.preference_matches[0].status == "unknown" for school in ranked.all)


def test_relative_complete_monthly_budgets_rank_without_absolute_user_budget():
    items = [candidate(f"budget-{i}", f"University {i}", "France") for i in range(2)]
    intent = ResearchIntent(preference_id=preference_id("lifestyle", "生活費用不要太高"),
                            text="生活費用不要太高", topic="學生月生活費", scope="city",
                            metric="monthly_student_budget", direction="lower",
                            query_templates=["{city} student monthly budget"])
    facts = {}
    for item, city, amount in zip(items, ("Lyon", "Paris"), (900, 1200)):
        excerpt = f"{city}, France: total student living expenses including rent are EUR {amount} per month."
        source_fact = SchoolFact(
            id=f"cost-{item.id}", school_id=f"city-{city}", field="living_cost",
            value=f"EUR {amount} per month", excerpt=excerpt,
            source_id=f"source-{city}", source_type="city_web", source_title=f"{city} budget",
            source_url=f"https://{city.lower()}.example.edu/budget", content_hash="a" * 64,
            observed_at=date(2026, 11, 17), document_year="2026",
        )
        facts[school_identity_key(item)] = SchoolRankingFacts(city=city, facts=[source_fact],
            as_of=date(2026, 11, 18), preference_topics=[
                PreferenceTopicResult(intent=intent, status="usable", reason="完整月費已核對。")
            ])

    ranked = rerank(build([home_result(item) for item in items],
                          [PreferenceFactor(key="lifestyle", value="生活費用不要太高", confirmed=True)], facts), {})

    assert [school.school_name for school in ranked.all] == ["University 0", "University 1"]
    assert [school.score for school in ranked.all] == [1, 0]
    assert all(school.preference_matches[0].metric == "monthly_student_budget" for school in ranked.all)


def test_monthly_budgets_with_different_stated_coverage_do_not_rank():
    items = [candidate(f"scope-{i}", f"University {i}", "France") for i in range(2)]
    intent = ResearchIntent(preference_id=preference_id("lifestyle", "生活費用不要太高"),
                            text="生活費用不要太高", topic="學生月生活費", scope="city",
                            metric="monthly_student_budget", direction="lower",
                            query_templates=["{city} student monthly budget"])
    facts = {}
    for item, city, amount, coverage in zip(items, ("Lyon", "Paris"), (900, 1200),
                                            ("including rent and food", "including rent and transport")):
        source_fact = SchoolFact(
            id=f"cost-{item.id}", school_id=f"city-{city}", field="living_cost",
            value=f"EUR {amount} per month",
            excerpt=f"{city}, France: total student living expenses {coverage} are EUR {amount} per month.",
            source_id=f"source-{city}", source_type="city_web", source_title=f"{city} budget",
            source_url=f"https://{city.lower()}.example.edu/budget", content_hash="a" * 64,
            observed_at=date(2026, 11, 17), document_year="2026",
        )
        facts[school_identity_key(item)] = SchoolRankingFacts(
            city=city, facts=[source_fact], as_of=date(2026, 11, 18),
            preference_topics=[PreferenceTopicResult(intent=intent, status="usable", reason="已核對月費。")],
        )

    ranked = rerank(build([home_result(item) for item in items],
                          [PreferenceFactor(key="lifestyle", value="生活費用不要太高", confirmed=True)], facts), {})

    assert ranked.score_enabled is False
    assert all(school.preference_matches[0].status == "unknown" for school in ranked.all)


def test_campus_airport_times_compare_only_verified_public_transport():
    items = [candidate(f"airport-{i}", f"University {i}", "France") for i in range(2)]
    intent = ResearchIntent(preference_id=preference_id("transport", "離機場近"),
                            text="離機場近", topic="校區到機場", scope="campus",
                            metric="transit_minutes", direction="lower",
                            query_templates=["{school} {campus} airport time"])
    facts = {}
    for item, minutes in zip(items, (35, 55)):
        evidence = PreferenceEvidence(
            preference_id=intent.preference_id, school_id=school_identity_key(item),
            metric="transit_minutes", scope="campus", status="usable",
            numeric_value=minutes, raw_value=str(minutes), unit="minutes",
            period="2026", city="Paris", campus="Main", airport="Paris Airport",
            transport_mode="train", excerpt=f"Main campus to Paris Airport: {minutes} minutes by train (2026).",
            source_id=f"route-{item.id}", source_title="Campus route",
            source_url=f"https://{item.id}.example.edu/route", content_hash="a" * 64,
            observed_at=date(2026, 11, 17), document_year="2026",
        )
        facts[school_identity_key(item)] = SchoolRankingFacts(as_of=date(2026, 11, 18), preference_topics=[
            PreferenceTopicResult(intent=intent, status="usable", reason="已核對校區路線。", evidence=[evidence])
        ])

    ranked = rerank(build([home_result(item) for item in items],
                          [PreferenceFactor(key="transport", value="離機場近", confirmed=True)], facts), {})

    assert [school.score for school in ranked.all] == [1, 0]
    assert ranked.all[0].preference_matches[0].citations[0].source_id == "route-airport-0"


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

    assert result.ranking_mode == "preference_exploration"
    assert len(result.all) == 1
    assert result.all[0].home_status == "unknown"
    assert result.all[0].score is None
    assert result.all[0].rank is None
    assert any("本校公告" in reason for reason in result.all[0].unknown_reasons)
    assert all("home_rules_missing" not in reason for reason in result.all[0].unknown_reasons)


def test_missing_home_rules_ranks_confirmed_preferences_without_claiming_eligibility():
    france = candidate("fr", "France University", "France")
    japan = candidate("jp", "Japan University", "Japan")
    entries = [CandidateHomeResult(candidate=item, result=HomeScreeningResult(
        status="unknown", issues=["home_rules_missing"]
    )) for item in [japan, france]]
    result = rerank(build(entries, [PreferenceFactor(
        key="destination", value="France", confirmed=True
    )]), {})

    assert result.ranking_mode == "preference_exploration"
    assert [item.school_name for item in result.all] == ["France University", "Japan University"]
    assert [item.rank for item in result.all] == [1, 2]
    assert [item.score for item in result.all] == [1, 0]
    assert all(item.home_status == "unknown" for item in result.all)


def test_unreviewed_notice_rules_still_allow_preference_exploration():
    france = candidate("fr-unreviewed", "France University", "France")
    japan = candidate("jp-unreviewed", "Japan University", "Japan")
    entries = [CandidateHomeResult(candidate=item, result=HomeScreeningResult(
        status="unknown", issues=["home_rule_classification_unresolved"]
    )) for item in [japan, france]]

    result = rerank(build(entries, [PreferenceFactor(
        key="destination", value="France", confirmed=True
    )]), {})

    assert result.ranking_mode == "preference_exploration"
    assert [item.school_name for item in result.all] == ["France University", "Japan University"]
    assert [item.rank for item in result.all] == [1, 2]
    assert all(item.home_status == "unknown" for item in result.all)


def test_unknown_individual_fit_does_not_switch_to_preference_exploration():
    item = candidate("fr-unknown-fit", "France University", "France")
    result = rerank(build([CandidateHomeResult(candidate=item, result=HomeScreeningResult(
        status="unknown", issues=["home_requirement_unknown"]
    ))], [PreferenceFactor(key="destination", value="France", confirmed=True)]), {})

    assert result.ranking_mode == "home_screened"
    assert result.all == []
    assert len(result.unknown) == 1


def test_preferences_without_comparable_evidence_remain_an_unranked_list():
    entries = [CandidateHomeResult(candidate=item, result=HomeScreeningResult(
        status="unknown", issues=["home_rule_classification_unresolved"]
    )) for item in [candidate("jp-unknown", "Japan University", "Japan"),
                   candidate("fr-unknown", "France University", "France")]]
    result = rerank(build(entries, [PreferenceFactor(
        key="budget", value="物價不要太高", confirmed=True
    )]), {})

    assert result.ranking_mode == "preference_exploration"
    assert result.score_enabled is False
    assert all(item.rank is None and item.score is None for item in result.all)
    assert len(result.all) == 2


def test_verified_home_rules_restore_home_screened_ranking():
    item = candidate("fr", "France University", "France")
    result = rerank(build([home_result(item)], [PreferenceFactor(
        key="destination", value="France", confirmed=True
    )]), {})
    assert result.ranking_mode == "home_screened"
    assert result.all[0].home_status == "met"


def test_home_screened_without_preferences_is_an_unscored_stable_list():
    entries = [home_result(candidate("fr", "France University", "France")),
               home_result(candidate("jp", "Japan University", "Japan"))]
    result = rerank(build(entries), {})
    assert result.ranking_mode == "home_screened"
    assert result.score_enabled is False
    assert all(item.score is None and item.rank is None for item in result.all)


def test_partial_city_price_is_visible_but_not_a_comparable_monthly_total():
    item = candidate("torun", "Nicolaus Copernicus University", "Poland")
    partial = fact(item, "living_cost", "A single person's monthly costs average around zł1,931.52 without rent")
    partial.source_type = "city_web"
    result = rerank(build([home_result(item)], facts={school_identity_key(item): [partial]}), {})
    school = result.all[0]
    assert school.monthly_cost is None
    assert school.cost_evidence.status == "partial"
    assert "不含房租" in school.cost_evidence.reason
    assert school.cost_evidence.partial_facts[0].id == partial.id


def test_undated_total_is_reference_and_cannot_match_budget_preference():
    item = candidate("undated", "Budget Example", "Sweden")
    total = fact(item, "living_cost", "Monthly budget including housing: Total: SEK 12,150")
    total.document_year = None
    total.status = "stale"
    snapshot = build(
        [home_result(item)],
        [PreferenceFactor(key="budget", value="SEK 15,000 per month", confirmed=True)],
        {school_identity_key(item): SchoolRankingFacts(facts=[total])},
    )
    ranked = rerank(snapshot, {}).all[0]
    assert ranked.school_cost.monthly_budget.status == "reference"
    assert ranked.monthly_cost is None
    assert ranked.preference_matches[0].status == "unknown"


def test_stale_partial_city_price_remains_visible_with_date_caveat():
    item = candidate("torun-stale", "Nicolaus Copernicus University", "Poland")
    partial = fact(item, "living_cost", "zł1,931.52 per month without rent", status="stale")
    partial.source_type = "city_web"
    result = rerank(build([home_result(item)], facts={school_identity_key(item): [partial]}), {})
    assert result.all[0].monthly_cost is None
    assert result.all[0].cost_evidence.status == "partial"
    assert "資料年度未明" in result.all[0].cost_evidence.reason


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
    assert result.all[0].score is None
    assert result.all[0].coverage == 0


def test_sourced_twd_living_cost_can_match_budget_and_keeps_its_citation():
    item = candidate("cost-twd", "Taipei Budget University", "France")
    budget = PreferenceFactor(key="budget", value="TWD 20,000 per month", confirmed=True)
    source_fact = fact(item, "living_cost", "Total student living costs including housing are TWD 15,000 per month")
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


def test_conflicting_complete_cost_sources_do_not_score_budget():
    item = candidate("cost-conflict", "Budget University", "France")
    first = fact(item, "living_cost", "Monthly student budget including housing:\nTotal: TWD 15,000 per month")
    second = first.model_copy(update={"id": "second-total", "source_id": "second-source",
        "value": "Monthly student budget including housing:\nTotal: TWD 25,000 per month",
        "excerpt": "Monthly student budget including housing:\nTotal: TWD 25,000 per month"})
    result = rerank(build([home_result(item)],
        [PreferenceFactor(key="budget", value="TWD 30,000 per month", confirmed=True)],
        {school_identity_key(item): SchoolRankingFacts(facts=[first, second])}), {})
    school = result.all[0]
    assert school.school_cost.monthly_budget is None
    assert school.monthly_cost is None
    assert school.preference_matches[0].status == "unknown"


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
        document_year="2026",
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
                excerpt="Total monthly costs including housing are JPY 90,000.",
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


def test_budget_does_not_treat_rent_as_total_monthly_living_cost():
    item = candidate("rent-only", "Rent Example", "France")
    rent = fact(item, "living_cost", "Dormitory rent is TWD 15,000 per month.")
    snapshot = build(
        [home_result(item)],
        [PreferenceFactor(key="budget", value="TWD 20,000 per month", confirmed=True)],
        {school_identity_key(item): SchoolRankingFacts(facts=[rent])},
    )

    match = rerank(snapshot, {}).all[0].preference_matches[0]

    assert match.status == "unknown"
    assert "完整" in match.explanation


@pytest.mark.parametrize(
    ("budget", "expected"),
    [("TWD 40,000 per month", "matched"), ("TWD 28,000 per month", "not_matched"),
     ("TWD 32,000 per month", "unknown")],
)
def test_budget_compares_total_monthly_range_conservatively(budget, expected):
    item = candidate("city-range", "City Example", "France")
    cost = fact(item, "living_cost", "Total student living expenses including housing are EUR 850–1000 per month.")
    rates = ExchangeRateSnapshot(
        snapshot_id="rates-range", ecb_observed_at=date(2026, 11, 17),
        bank_observed_at=datetime(2026, 11, 17, 16, 1, tzinfo=ZoneInfo("Asia/Taipei")),
        bank_spot_sell_twd_per_unit={"EUR": "35"},
    )
    snapshot = build(
        [home_result(item)], [PreferenceFactor(key="budget", value=budget, confirmed=True)],
        {school_identity_key(item): SchoolRankingFacts(facts=[cost], exchange_rates=rates,
                                                      as_of=date(2026, 11, 17))},
    )

    assert rerank(snapshot, {}).all[0].preference_matches[0].status == expected


def test_school_card_exposes_verified_city_monthly_budget_with_city_source_label():
    item = candidate("city-card", "City Example", "Germany")
    city_cost = SchoolFact(
        id="city-card-cost", school_id="city:DEU:munich", field="living_cost",
        value="EUR 1100 per month",
        excerpt="Total student living expenses including housing are EUR 1100 per month.",
        source_id="city-budget", source_type="city_web", source_title="Munich student budget",
        source_url="https://students.example.de/munich", content_hash="c" * 64,
        document_year="2026", status="usable",
    )
    snapshot = build([home_result(item)], facts={school_identity_key(item): SchoolRankingFacts(
        facts=[city_cost], city="Munich"
    )})

    school = rerank(snapshot, {}).all[0]

    assert school.city == "Munich"
    assert school.monthly_cost.source_scope == "city_reference"
    assert school.monthly_cost.upper == "1100"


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


def test_model_estimates_rank_pdf_matched_schools_and_keep_unknown_neutral():
    low = candidate("low", "Low Cost University", "Czech")
    high = candidate("high", "High Cost University", "Germany")
    pdf = SchoolListFit(status="met", source_title="116exchangeschoollist-1022.pdf", source_page=4)
    entries = [
        CandidateHomeResult(candidate=item, result=HomeScreeningResult(status="unknown"), school_list_fit=pdf)
        for item in (low, high)
    ]
    factors = [
        PreferenceFactor(key="other", value="生活費低", confirmed=True),
        PreferenceFactor(key="other", value="交通便利", confirmed=True),
    ]
    cost_id = preference_id("other", "生活費低")
    travel_id = preference_id("other", "交通便利")
    facts = {
        school_identity_key(low): SchoolRankingFacts(preference_estimates=[
            PreferenceEstimate(school_id=school_identity_key(low), preference_id=cost_id,
                               score=0.9, value="約 NT$ 20,000/月", reason="預估費用較低",
                               basis="general_knowledge", uncertainty="依一般知識估計"),
        ]),
        school_identity_key(high): SchoolRankingFacts(preference_estimates=[
            PreferenceEstimate(school_id=school_identity_key(high), preference_id=cost_id,
                               score=0.2, value="約 NT$ 50,000/月", reason="預估費用較高",
                               basis="general_knowledge", uncertainty="依一般知識估計"),
            PreferenceEstimate(school_id=school_identity_key(high), preference_id=travel_id,
                               score=0.8, value="市區交通便利", reason="交通網較密集",
                               basis="general_knowledge", uncertainty="依一般知識估計"),
        ]),
    }
    ranking = rerank(build(entries, factors, facts), {})
    assert [item.school_name for item in ranking.all] == [low.name, high.name]
    assert ranking.all[0].rank == 1
    assert ranking.all[0].score == 0.7  # (0.9 + neutral 0.5) / 2
    assert ranking.all[0].coverage == 0.5
    assert ranking.all[0].school_list_fit.status == "met"
