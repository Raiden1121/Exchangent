from datetime import UTC, datetime, timedelta

import pytest

from exangent.adapters.store import Store
from exangent.domain import eligibility, geography, ranking
from exangent.domain.models import (
    Candidate,
    ConfirmedPreference,
    EligibilityCoverage,
    EligibilityCoverageSource,
    EligibilityResult,
    Evidence,
    PreferenceFactor,
    ProfileFacts,
    Requirement,
)
from exangent.domain.sources import SharedOfficialPage

HOME = Evidence(
    kind="home_pdf",
    title="partners.pdf",
    page=2,
    excerpt="Home exchange conditions were reviewed.",
)
HOST_URL = "https://host.example.edu/exchange/conditions"
HOST = Evidence(
    kind="host_web",
    title="Host exchange conditions",
    url=HOST_URL,
    excerpt="Applicants need a TOEFL score of 100.",
    observed_at="2026-11-15T11:00:00Z",
)
NOW = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)


def _candidate(*, reviewed: bool = True) -> Candidate:
    return Candidate(
        id="school-1",
        name="Host University",
        document_id="doc-1",
        source_page=2,
        home_reviewed=reviewed,
        # The strict evidence state must be authoritative over this legacy flag.
        host_verified=True,
    )


def _evaluate(*args):
    evaluator = getattr(eligibility, "evaluate", None)
    assert callable(evaluator), "Task 2 must expose the evidence-aware evaluate interface"
    return evaluator(*args)


def _home_source(*, reviewed: bool = True, rules_reviewed: bool = True) -> dict:
    return {
        "document_id": "doc-1",
        "source_id": "home_pdf:partners.pdf",
        "filename": "partners.pdf",
        "content_hash": "home-version-1",
        "review_revision": 1,
        "reviewed": reviewed,
        "rules_reviewed": rules_reviewed,
    }


def _host_source(
    *,
    url: str = HOST_URL,
    topic_class: str = "condition",
    approval_status: str = "approved",
    freshness: str = "fresh",
    current_version: bool = True,
    fetched_at: str = "2026-11-15T11:00:00Z",
) -> dict:
    return {
        "page_id": "page-1",
        "canonical_url": url,
        "source_id": f"host_web:{url}",
        "topic_class": topic_class,
        "content_hash": "host-version-1",
        "fetched_at": fetched_at,
        "approval_status": approval_status,
        "provenance": "session_user_confirmation" if approval_status == "approved" else None,
        "authorized_at": "2026-11-15T11:30:00Z" if approval_status == "approved" else None,
        "readable": True,
        "requirements_covered": topic_class == "condition",
        "current_version": current_version,
        "freshness": freshness,
    }


def _evidence_state(*, candidate_reviewed: bool = True, host_sources: list[dict] | None = None) -> dict:
    return {
        "candidate_reviewed": candidate_reviewed,
        "home_sources": [_home_source()],
        "host_sources": [_host_source()] if host_sources is None else host_sources,
    }


def _home_rule(field: str, operator: str, value: object) -> Requirement:
    return Requirement(
        side="home",
        field=field,
        operator=operator,
        value=value,
        evidence=HOME,
    )


def _host_rule(field: str, operator: str, value: object, *, evidence: Evidence = HOST) -> Requirement:
    return Requirement(
        side="host",
        field=field,
        operator=operator,
        value=value,
        evidence=evidence,
    )


def test_neighboring_countries_returns_distinct_land_neighbors_and_pinned_source():
    signal = geography.neighboring_countries("DEU")

    assert signal.status == "known"
    assert signal.country_code == "DEU"
    assert {"AUT", "BEL", "CZE", "DNK", "FRA", "LUX", "NLD", "POL", "CHE"} <= set(
        signal.adjacent_country_codes
    )
    assert len(signal.adjacent_country_codes) == len(set(signal.adjacent_country_codes))
    assert signal.dataset_name == "Natural Earth Admin 0 Countries 1:50m"
    assert signal.dataset_version == "5.1.1"
    assert signal.source_url.startswith("https://")
    assert len(signal.source_sha256) == 64


def test_island_country_has_known_empty_land_adjacency():
    signal = geography.neighboring_countries("JPN")

    assert signal.status == "known"
    assert signal.adjacent_country_codes == []


def test_unresolved_country_code_returns_unknown():
    signal = geography.neighboring_countries("ZZZ")

    assert signal.status == "unknown"
    assert signal.adjacent_country_codes == []
    assert signal.reason


def test_duplicate_country_polygons_do_not_duplicate_neighbors():
    signal = geography.neighboring_countries("FRA")

    assert signal.status == "known"
    # France's overseas geometry is grouped under the same country identity.
    assert {"BEL", "ESP", "BRA", "SUR"} <= set(signal.adjacent_country_codes)
    assert len(signal.adjacent_country_codes) == len(set(signal.adjacent_country_codes))


def test_disputed_border_classification_returns_unknown():
    signal = geography.neighboring_countries("IND")

    assert signal.status == "unknown"
    assert signal.adjacent_country_codes == []
    assert "ambiguous" in (signal.reason or "").casefold()


def test_country_name_resolver_uses_only_unambiguous_exact_names():
    assert geography.resolve_country_code("Germany") == "DEU"
    assert geography.resolve_country_code("Exampleland") is None


def test_missing_dataset_version_degrades_to_unknown(monkeypatch):
    reference = geography._load_reference()
    reference["metadata"]["dataset_version"] = ""
    monkeypatch.setattr(geography, "_load_reference", lambda: reference)

    signal = geography.neighboring_countries("DEU")

    assert signal.status == "unknown"
    assert signal.adjacent_country_codes == []
    assert "version" in (signal.reason or "").casefold()


def test_geography_reference_evidence_cannot_be_an_eligibility_requirement():
    evidence = Evidence(
        kind="geo_reference",
        title="Natural Earth neighbor reference",
        excerpt="Germany shares land borders with neighboring countries.",
        url=geography.SOURCE_URL,
        source_version=geography.DATASET_VERSION,
        source_sha256=geography.SOURCE_SHA256,
    )

    with pytest.raises(ValueError, match="cannot support eligibility"):
        Requirement(
            side="host",
            field="nationality",
            operator="eq",
            value="German",
            evidence=evidence,
        )


@pytest.mark.parametrize(
    ("candidate_reviewed", "host_sources", "expected_reason"),
    [
        (False, [_host_source()], "candidate"),
        (True, [], "host"),
        (True, [_host_source(approval_status="pending")], "unapproved"),
        (True, [_host_source(freshness="stale")], "stale"),
    ],
)
def test_unreviewed_or_untrusted_host_evidence_cannot_establish_eligibility(
    candidate_reviewed, host_sources, expected_reason
):
    requirement = _host_rule("term", "eq", "Fall 2027")

    result = _evaluate(
        ProfileFacts(term="Spring 2027"),
        _candidate(reviewed=candidate_reviewed),
        [],
        [requirement],
        _evidence_state(candidate_reviewed=candidate_reviewed, host_sources=host_sources),
    )

    assert result.status == "unknown"
    assert result.checks[0].status == "unknown"
    assert expected_reason in " ".join(result.issues + result.staleness_reasons).casefold()


def test_home_source_must_have_explicit_reviewed_rule_coverage_even_when_empty():
    state = _evidence_state(host_sources=[_host_source()])
    state["home_sources"] = [_home_source(rules_reviewed=False)]

    result = _evaluate(ProfileFacts(), _candidate(), [], [], state)

    assert result.status == "unknown"
    assert result.coverage.home_covered is False
    assert result.coverage.host_covered is True


def test_explicitly_reviewed_empty_home_rules_and_read_host_page_are_covered():
    result = _evaluate(
        ProfileFacts(), _candidate(), [], [], _evidence_state(host_sources=[_host_source()])
    )

    assert result.status == "eligible"
    assert result.coverage.home_covered is True
    assert result.coverage.host_covered is True
    assert any(citation.url == HOST_URL for citation in result.citations)


def test_unparsed_mandatory_rule_stays_unknown_with_its_home_citation():
    unparsed = Requirement(
        side="home",
        field="unparsed",
        operator="unparsed",
        value="See the original notice.",
        evidence=HOME,
    )

    result = _evaluate(
        ProfileFacts(), _candidate(), [unparsed], [], _evidence_state(host_sources=[_host_source()])
    )

    assert result.status == "unknown"
    assert result.checks[0].status == "unknown"
    assert any(item.title == HOME.title and item.page == HOME.page for item in result.citations)


def test_failed_trusted_major_degree_and_year_rules_remain_ineligible():
    rules = [
        _home_rule("major", "in", ["Engineering"]),
        _home_rule("degree", "eq", "Bachelor"),
        _home_rule("year", "gte", 3),
    ]

    result = _evaluate(
        ProfileFacts(major="Art", degree="Master", year=2),
        _candidate(),
        rules,
        [],
        _evidence_state(host_sources=[_host_source()]),
    )

    assert result.status == "ineligible"
    assert [check.status for check in result.checks] == ["unmet", "unmet", "unmet"]


def test_trusted_failure_stays_ineligible_even_when_another_fact_is_missing():
    result = _evaluate(
        ProfileFacts(major="Art"),
        _candidate(),
        [_home_rule("major", "in", ["Engineering"]), _home_rule("grade", "gte", {"minimum": 3, "scale": "4.0"})],
        [],
        _evidence_state(host_sources=[_host_source()]),
    )

    assert result.status == "ineligible"
    assert result.missing_fields == []
    assert result.checks[1].status == "unknown"
    assert result.checks[1].reason == "此 GPA 條件未納入系統資格判定。"


def test_home_host_rule_conflict_is_unknown_and_cites_both_sources():
    host_term = Evidence(
        kind="host_web",
        title="Host term page",
        url=HOST_URL,
        excerpt="Exchange is available in Spring 2027.",
        observed_at="2026-11-15T11:00:00Z",
    )

    result = _evaluate(
        ProfileFacts(term="Fall 2027"),
        _candidate(),
        [_home_rule("term", "eq", "Fall 2027")],
        [_host_rule("term", "eq", "Spring 2027", evidence=host_term)],
        _evidence_state(host_sources=[_host_source()]),
    )

    assert result.status == "unknown"
    assert result.checks[0].status == "unknown"
    assert result.checks[1].status == "unknown"
    assert len(result.conflicts) == 1
    assert {citation.kind for citation in result.conflicts[0].citations} == {"home_pdf", "host_web"}
    assert {citation.kind for citation in result.citations} == {"home_pdf", "host_web"}


def test_not_in_conflicts_with_another_sources_required_value():
    result = _evaluate(
        ProfileFacts(major="Computer Science"),
        _candidate(),
        [_home_rule("major", "not_in", ["Computer Science"])],
        [_host_rule("major", "eq", "Computer Science")],
        _evidence_state(host_sources=[_host_source()]),
    )

    assert result.status == "unknown"
    assert [check.status for check in result.checks] == ["unknown", "unknown"]
    assert len(result.conflicts) == 1
    assert {citation.kind for citation in result.conflicts[0].citations} == {"home_pdf", "host_web"}


def test_any_of_conflicts_only_when_every_alternative_disagrees():
    def home_major_options(*values: str) -> Requirement:
        return Requirement(
            side="home",
            value="one of the listed majors",
            evidence=HOME,
            any_of=[_home_rule("major", "eq", value) for value in values],
        )

    state = _evidence_state(host_sources=[_host_source()])
    conflict = _evaluate(
        ProfileFacts(major="Engineering"),
        _candidate(),
        [home_major_options("Arts", "Science")],
        [_host_rule("major", "eq", "Engineering")],
        state,
    )
    compatible = _evaluate(
        ProfileFacts(major="Engineering"),
        _candidate(),
        [home_major_options("Arts", "Engineering")],
        [_host_rule("major", "eq", "Engineering")],
        state,
    )

    assert conflict.status == "unknown"
    assert conflict.conflicts
    assert compatible.status == "eligible"
    assert compatible.conflicts == []


def test_general_host_page_does_not_establish_exchange_requirement_coverage():
    result = _evaluate(
        ProfileFacts(),
        _candidate(),
        [],
        [],
        _evidence_state(host_sources=[_host_source(topic_class="general")]),
    )

    assert result.status == "unknown"
    assert result.coverage.host_covered is False


def test_general_host_page_cannot_cover_a_trusted_explicit_requirement():
    result = _evaluate(
        ProfileFacts(term="Fall 2027"),
        _candidate(),
        [],
        [_host_rule("term", "eq", "Fall 2027")],
        _evidence_state(host_sources=[_host_source(topic_class="general")]),
    )

    assert result.status == "unknown"
    assert result.checks[0].status == "unknown"
    assert result.coverage.host_covered is False


@pytest.mark.parametrize("topic_class", ["quota", "deadline"])
def test_stale_quota_or_deadline_page_cannot_prove_a_host_rule(topic_class):
    url = f"https://host.example.edu/exchange/{topic_class}"
    evidence = Evidence(
        kind="host_web",
        title=f"Host {topic_class}",
        url=url,
        excerpt="A dated exchange notice.",
        observed_at=(NOW - timedelta(hours=25)).isoformat(),
    )
    stale_page = _host_source(
        url=url,
        topic_class=topic_class,
        freshness="stale",
        fetched_at=(NOW - timedelta(hours=25)).isoformat(),
    )
    rule = _host_rule("term", "eq", "Fall 2027", evidence=evidence)

    result = _evaluate(
        ProfileFacts(term="Fall 2027"),
        _candidate(),
        [],
        [rule],
        _evidence_state(host_sources=[_host_source(), stale_page]),
    )

    assert result.status == "unknown"
    assert result.checks[0].status == "unknown"
    assert any(topic_class in reason for reason in result.staleness_reasons)


def test_new_host_requirement_returns_a_typed_cited_follow_up_field():
    rule = _host_rule("language", "gte", {"exam": "TOEFL", "score": 100})

    result = _evaluate(
        ProfileFacts(), _candidate(), [], [rule], _evidence_state(host_sources=[_host_source()])
    )

    assert result.status == "unknown"
    assert len(result.missing_fields) == 1
    assert result.missing_fields[0].field == "language_tests"
    assert result.missing_fields[0].citations[0].url == HOST_URL
    assert result.missing_fields[0].requirement.value["exam"] == "TOEFL"

    skipped_answer = _evaluate(
        ProfileFacts(), _candidate(), [], [rule], _evidence_state(host_sources=[_host_source()])
    )
    assert skipped_answer.status == "unknown"


def test_form_exam_name_matches_official_label_but_gpa_remains_unjudged():
    language_rule = _host_rule("language", "gte", {"exam": "IELTS　Academic", "score": 7})
    grade_rule = _host_rule("grade", "gte", {"scale": "4.0", "minimum": 3.5})
    facts = ProfileFacts(
        language_tests=[{"exam": "IELTS Academic", "score": 7.5}],
        )

    assert eligibility.requirement_fact_status(language_rule, facts) == "met"
    assert eligibility.requirement_fact_status(grade_rule, facts) == "unknown"


def test_store_builds_a_versioned_evidence_snapshot_and_records_empty_home_coverage(tmp_path):
    store = Store(tmp_path / "recommendations.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    document = store.add_document(session_id, "partners.pdf", b"private home agreement")
    store.save_document_review(
        session_id,
        document["id"],
        [
            {
                "id": "school-1",
                "name": "Host University",
                "source_page": 2,
                "country": "Exampleland",
                "program": "Fall Exchange",
                "quota": "2 students",
                "language_text": "",
                "notes_text": "",
                "home_reviewed": True,
                "host_verified": False,
                "requirements": [],
            }
        ],
        [],
        [],
    )
    page = store.save_shared_official_page(
        SharedOfficialPage(
            school_id="host-university",
            school_name="Host University",
            canonical_url=HOST_URL,
            topic_class="condition",
            fetched_at=NOW - timedelta(hours=1),
            public_text="The official exchange page has been read.",
            embedding_version="unindexed-v1",
        )
    )
    store.confirm_candidate_source(session_id, "school-1", page["id"])

    getter = getattr(store, "get_candidate_eligibility_context", None)
    assert callable(getter), "Store must assemble the current candidate evidence snapshot"
    context = getter(session_id, "school-1", now=NOW)

    assert context["candidate"]["id"] == "school-1"
    assert context["home_rules"] == []
    assert context["evidence_state"]["candidate_reviewed"] is True
    assert context["evidence_state"]["home_sources"] == []
    assert context["evidence_state"]["host_sources"][0]["page_id"] == page["id"]
    assert context["evidence_state"]["host_sources"][0]["content_hash"] == page["content_hash"]
    assert context["evidence_state"]["host_sources"][0]["freshness"] == "fresh"
    assert context["evidence_state"]["host_sources"][0]["approval_status"] == "approved"


def test_store_marks_expired_page_versions_stale_even_when_the_session_approved_them(tmp_path):
    store = Store(tmp_path / "stale-recommendations.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    document = store.add_document(session_id, "partners.pdf", b"private home agreement")
    store.save_document_review(
        session_id,
        document["id"],
        [
            {
                "id": "school-1",
                "name": "Host University",
                "source_page": 2,
                "country": "Exampleland",
                "program": "Fall Exchange",
                "quota": "2 students",
                "language_text": "",
                "notes_text": "",
                "home_reviewed": True,
                "host_verified": False,
                "requirements": [],
            }
        ],
        [],
        [],
    )
    old_page = store.save_shared_official_page(
        SharedOfficialPage(
            school_id="host-university",
            school_name="Host University",
            canonical_url="https://host.example.edu/exchange/deadline",
            topic_class="deadline",
            fetched_at=NOW - timedelta(hours=25),
            public_text="An old deadline page.",
            embedding_version="unindexed-v1",
        )
    )
    store.confirm_candidate_source(session_id, "school-1", old_page["id"])

    getter = getattr(store, "get_candidate_eligibility_context", None)
    assert callable(getter), "Store must assemble the current candidate evidence snapshot"
    context = getter(session_id, "school-1", now=NOW)

    assert context["evidence_state"]["host_sources"][0]["approval_status"] == "approved"
    assert context["evidence_state"]["host_sources"][0]["freshness"] == "stale"
    assert context["evidence_state"]["host_sources"][0]["current_version"] is True


def test_store_invalidates_page_when_same_url_is_reclassified(tmp_path):
    store = Store(tmp_path / "reclassified-page.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    document = store.add_document(session_id, "partners.pdf", b"private home agreement")
    old_fetched_at = NOW - timedelta(hours=1)
    rule = _host_rule(
        "term",
        "eq",
        "Fall 2027",
        evidence=Evidence(
            kind="host_web",
            title="Host conditions",
            url=HOST_URL,
            excerpt="Exchange is available in Fall 2027.",
            observed_at=old_fetched_at.isoformat(),
        ),
    )
    store.save_document_review(
        session_id,
        document["id"],
        [
            {
                "id": "school-1",
                "name": "Host University",
                "source_page": 2,
                "country": "Exampleland",
                "program": "Fall Exchange",
                "quota": "2 students",
                "language_text": "",
                "notes_text": "",
                "home_reviewed": True,
                "host_verified": False,
                "requirements": [rule.model_dump(mode="json")],
            }
        ],
        [],
        [],
    )
    old_page = store.save_shared_official_page(
        SharedOfficialPage(
            school_id="host-university",
            school_name="Host University",
            canonical_url=HOST_URL,
            topic_class="condition",
            fetched_at=old_fetched_at,
            public_text="Eligibility for exchange: Fall 2027.",
            embedding_version="unindexed-v1",
        )
    )
    store.confirm_candidate_source(session_id, "school-1", old_page["id"])
    store.save_shared_official_page(
        SharedOfficialPage(
            school_id="host-university",
            school_name="Host University",
            canonical_url=HOST_URL,
            topic_class="general",
            fetched_at=NOW - timedelta(minutes=30),
            public_text="Updated university page without eligibility information.",
            embedding_version="unindexed-v1",
        )
    )

    context = store.get_candidate_eligibility_context(session_id, "school-1", now=NOW)
    result = _evaluate(
        ProfileFacts(term="Fall 2027"),
        Candidate.model_validate(context["candidate"]),
        context["home_rules"],
        context["host_rules"],
        context["evidence_state"],
    )

    assert context["evidence_state"]["host_sources"][0]["current_version"] is False
    assert store.get_usable_page(session_id, "school-1", "condition", NOW) is None
    assert result.status == "unknown"
    assert "host_source_version_changed" in " ".join(result.issues)


def test_unreviewed_duplicate_filename_cannot_borrow_reviewed_document_rules(tmp_path):
    store = Store(tmp_path / "duplicate-home-name.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    reviewed_document = store.add_document(session_id, "partners.pdf", b"reviewed partner list")
    store.save_document_review(
        session_id,
        reviewed_document["id"],
        [
            {
                "id": "school-1",
                "name": "Host University",
                "source_page": 2,
                "country": "Exampleland",
                "program": "Fall Exchange",
                "quota": "2 students",
                "language_text": "",
                "notes_text": "",
                "home_reviewed": True,
                "host_verified": False,
                "requirements": [],
            }
        ],
        [],
        [],
    )
    unreviewed_document = store.add_document(session_id, "partners.pdf", b"different, unreviewed rules")
    store.set_document_analysis(
        session_id,
        unreviewed_document["id"],
        "review_required",
        [],
        home_requirements=[_home_rule("year", "gte", 3).model_dump(mode="json")],
        rule_drafting_status="drafted",
    )
    page = store.save_shared_official_page(
        SharedOfficialPage(
            school_id="host-university",
            school_name="Host University",
            canonical_url=HOST_URL,
            topic_class="condition",
            fetched_at=NOW - timedelta(hours=1),
            public_text="Official exchange requirements.",
            embedding_version="unindexed-v1",
        )
    )
    store.confirm_candidate_source(session_id, "school-1", page["id"])

    context = store.get_candidate_eligibility_context(session_id, "school-1", now=NOW)
    result = _evaluate(
        ProfileFacts(year=2),
        Candidate.model_validate(context["candidate"]),
        context["home_rules"],
        context["host_rules"],
        context["evidence_state"],
    )

    assert result.status == "unknown"
    assert result.checks[0].status == "unknown"
    assert result.coverage.home_covered is False


def test_unreviewed_home_document_keeps_session_home_coverage_incomplete(tmp_path):
    store = Store(tmp_path / "unreviewed-home.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    candidate_document = store.add_document(session_id, "partners.pdf", b"partner list")
    store.save_document_review(
        session_id,
        candidate_document["id"],
        [
            {
                "id": "school-1",
                "name": "Host University",
                "source_page": 2,
                "country": "Exampleland",
                "program": "Fall Exchange",
                "quota": "2 students",
                "language_text": "",
                "notes_text": "",
                "home_reviewed": True,
                "host_verified": False,
                "requirements": [],
            }
        ],
        [],
        [],
    )
    rules_document = store.add_document(session_id, "home-rules.pdf", b"home rules")
    store.set_document_analysis(
        session_id,
        rules_document["id"],
        "review_required",
        [],
        home_requirements=[_home_rule("year", "gte", 3).model_dump(mode="json")],
        rule_drafting_status="drafted",
    )
    page = store.save_shared_official_page(
        SharedOfficialPage(
            school_id="host-university",
            school_name="Host University",
            canonical_url=HOST_URL,
            topic_class="condition",
            fetched_at=NOW - timedelta(hours=1),
            public_text="Official exchange requirements.",
            embedding_version="unindexed-v1",
        )
    )
    store.confirm_candidate_source(session_id, "school-1", page["id"])

    context = store.get_candidate_eligibility_context(session_id, "school-1", now=NOW)
    result = _evaluate(
        ProfileFacts(year=3),
        Candidate.model_validate(context["candidate"]),
        context["home_rules"],
        context["host_rules"],
        context["evidence_state"],
    )

    assert len(context["evidence_state"]["home_sources"]) == 1
    assert context["evidence_state"]["home_sources"][0]["filename"] == "home-rules.pdf"
    assert result.status == "unknown"
    assert result.coverage.home_covered is False


def _rank_candidate(
    candidate_id: str,
    *,
    name: str = "Host University",
    country: str = "Germany",
    program: str = "Exchange Program",
    raw_cells: dict[str, str] | None = None,
) -> Candidate:
    return Candidate(
        id=candidate_id,
        name=name,
        document_id="doc-1",
        source_page=4,
        source_filename="partners.pdf",
        country=country,
        program=program,
        raw_cells=raw_cells or {},
    )


def _ranking_context(
    candidate: Candidate,
    *,
    status: str = "eligible",
    evaluated_revision: int = 3,
    host_country_verified: bool = False,
    host_country_code: str | None = None,
    host_country_evidence: Evidence | None = None,
    geo_signal=None,
) -> dict:
    home_id = f"home_pdf:{candidate.id}"
    host_id = f"host_web:{candidate.id}"
    coverage = EligibilityCoverage(
        home_covered=True,
        host_covered=True,
        sources=[
            EligibilityCoverageSource(
                side="home", source_id=home_id, status="covered", version="home-v1"
            ),
            EligibilityCoverageSource(
                side="host",
                source_id=host_id,
                status="covered",
                version="host-v1",
                url="https://host.example.edu/about",
            ),
        ],
    )
    return {
        "candidate_id": candidate.id,
        "evaluated_summary_revision": evaluated_revision,
        "eligibility": EligibilityResult(
            status=status,
            checks=[],
            coverage=coverage,
        ),
        "host_country_verified": host_country_verified,
        "host_country_code": host_country_code,
        "host_country_evidence": host_country_evidence,
        "geo_signal": geo_signal,
    }


def _ranking_snapshot(*contexts: dict, summary_revision: int = 3) -> dict:
    current_source_versions = {}
    for context in contexts:
        for source in context["eligibility"].coverage.sources:
            current_source_versions[source.source_id] = source.version
    return {
        "summary_revision": summary_revision,
        "current_source_versions": current_source_versions,
        "candidates": list(contexts),
    }


def _preference(key: str, value: str, *, confirmed: bool = True, negated: bool = False):
    return PreferenceFactor(
        key=key,
        value=value,
        evidence=value,
        confirmed=confirmed,
        negated=negated,
    )


def test_ranker_returns_only_currently_eligible_candidates():
    eligible = _rank_candidate("eligible")
    unknown = _rank_candidate("unknown")
    ineligible = _rank_candidate("ineligible")
    evidence = _ranking_snapshot(
        _ranking_context(eligible),
        _ranking_context(unknown, status="unknown"),
        _ranking_context(ineligible, status="ineligible"),
    )

    ranked = ranking.rank_eligible(
        ProfileFacts(), ConfirmedPreference(), [eligible, unknown, ineligible], evidence
    )

    assert [item.candidate.id for item in ranked] == ["eligible"]


def test_ranker_excludes_stale_revision_and_source_versions():
    current = _rank_candidate("current")
    old_summary = _rank_candidate("old-summary")
    changed_source = _rank_candidate("changed-source")
    current_context = _ranking_context(current)
    old_context = _ranking_context(old_summary, evaluated_revision=2)
    changed_context = _ranking_context(changed_source)
    evidence = _ranking_snapshot(current_context, old_context, changed_context)
    changed_host_id = changed_context["eligibility"].coverage.sources[1].source_id
    evidence["current_source_versions"][changed_host_id] = "host-v2"

    ranked = ranking.rank_eligible(
        ProfileFacts(),
        ConfirmedPreference(),
        [changed_source, old_summary, current],
        evidence,
    )

    assert [item.candidate.id for item in ranked] == ["current"]


def test_ranker_uses_stable_ties_and_keeps_same_school_programs_separate():
    later_id = _rank_candidate("program-b", program="Engineering exchange")
    earlier_id = _rank_candidate("program-a", program="Arts exchange")
    evidence = _ranking_snapshot(
        _ranking_context(later_id), _ranking_context(earlier_id)
    )
    preferences = ConfirmedPreference(factors=[_preference("destination", "Germany")])

    ranked = ranking.rank_eligible(
        ProfileFacts(), preferences, [later_id, earlier_id], evidence
    )

    assert [item.candidate.id for item in ranked] == ["program-a", "program-b"]
    assert {item.candidate.name for item in ranked} == {"Host University"}
    assert {item.candidate.program for item in ranked} == {
        "Arts exchange",
        "Engineering exchange",
    }


def test_ranker_scores_only_supported_confirmed_destination_budget_term_and_interest():
    candidate = _rank_candidate(
        "supported",
        program="Data Science exchange, Fall 2027",
        raw_cells={"Estimated monthly living cost": "EUR 800 per month"},
    )
    preferences = ConfirmedPreference(
        factors=[
            _preference("destination", "Germany"),
            _preference("budget", "EUR 900/month"),
            _preference("course_interest", "Data Science"),
        ]
    )

    ranked = ranking.rank_eligible(
        ProfileFacts(term="Fall 2027"),
        preferences,
        [candidate],
        _ranking_snapshot(_ranking_context(candidate)),
    )

    assert ranked[0].score == 1.0
    assert {match.key for match in ranked[0].matches} == {
        "destination",
        "budget",
        "course_interest",
        "term",
    }
    assert all(match.status == "matched" and match.citations for match in ranked[0].matches)


def test_ranker_marks_missing_preference_evidence_without_inventing_matches():
    candidate = _rank_candidate("missing", country="", raw_cells={})
    preferences = ConfirmedPreference(
        factors=[
            _preference("destination", "Germany"),
            _preference("budget", "EUR 900/month"),
        ]
    )

    ranked = ranking.rank_eligible(
        ProfileFacts(),
        preferences,
        [candidate],
        _ranking_snapshot(_ranking_context(candidate)),
    )

    assert ranked[0].score == 0.0
    assert [match.status for match in ranked[0].matches] == ["unknown", "unknown"]
    assert len(ranked[0].missing_data) == 2


def test_ranker_does_not_compare_budget_with_ambiguous_currency():
    candidate = _rank_candidate(
        "budget", raw_cells={"Estimated monthly living cost": "EUR 800/month"}
    )
    preferences = ConfirmedPreference(
        factors=[_preference("budget", "$1,000/month")]
    )

    ranked = ranking.rank_eligible(
        ProfileFacts(),
        preferences,
        [candidate],
        _ranking_snapshot(_ranking_context(candidate)),
    )

    assert ranked[0].score == 0.0
    assert ranked[0].matches[0].status == "unknown"
    assert "幣別" in ranked[0].matches[0].explanation


def test_ranker_ignores_unconfirmed_and_negated_preference_factors():
    candidate = _rank_candidate("draft")
    preferences = ConfirmedPreference.model_construct(
        factors=[
            _preference("destination", "Germany", confirmed=False),
            _preference("budget", "EUR 900/month", negated=True),
        ]
    )

    ranked = ranking.rank_eligible(
        ProfileFacts(),
        preferences,
        [candidate],
        _ranking_snapshot(_ranking_context(candidate)),
    )

    assert ranked[0].score == 0.0
    assert ranked[0].matches == []


def test_generic_nearby_country_preference_uses_verified_versioned_adjacency_only():
    candidate = _rank_candidate("nearby")
    host_evidence = Evidence(
        kind="host_web",
        title="Host country identity",
        url="https://host.example.edu/about",
        excerpt="The host campus is in Germany.",
        source_version="host-v1",
    )
    signal = geography.neighboring_countries("DEU")
    context = _ranking_context(
        candidate,
        host_country_verified=True,
        host_country_code="DEU",
        host_country_evidence=host_evidence,
        geo_signal=signal,
    )
    preferences = ConfirmedPreference(
        factors=[_preference("regional_travel", "附近國家")]
    )

    ranked = ranking.rank_eligible(
        ProfileFacts(), preferences, [candidate], _ranking_snapshot(context)
    )

    match = ranked[0].matches[0]
    assert match.status == "matched"
    assert match.citations[0].kind == "geo_reference"
    assert signal.dataset_version in match.citations[0].excerpt
    assert signal.adjacent_country_names[0] in match.explanation


def test_generic_nearby_country_preference_stays_unknown_without_verified_host_country():
    candidate = _rank_candidate("unverified-nearby")
    preferences = ConfirmedPreference(
        factors=[_preference("regional_travel", "nearby countries")]
    )

    ranked = ranking.rank_eligible(
        ProfileFacts(),
        preferences,
        [candidate],
        _ranking_snapshot(
            _ranking_context(candidate, geo_signal=geography.neighboring_countries("DEU"))
        ),
    )

    assert ranked[0].matches[0].status == "unknown"
    assert "確認" in ranked[0].matches[0].explanation
    assert ranked[0].matches[0].citations == []


def test_generic_nearby_country_preference_uses_known_empty_island_adjacency():
    candidate = _rank_candidate("island", country="Japan")
    host_evidence = Evidence(
        kind="host_web",
        title="Host country identity",
        url="https://host.example.edu/about",
        excerpt="The host campus is in Japan.",
        source_version="host-v1",
    )
    context = _ranking_context(
        candidate,
        host_country_verified=True,
        host_country_code="JPN",
        host_country_evidence=host_evidence,
        geo_signal=geography.neighboring_countries("JPN"),
    )
    preferences = ConfirmedPreference(
        factors=[_preference("regional_travel", "nearby countries")]
    )

    ranked = ranking.rank_eligible(
        ProfileFacts(), preferences, [candidate], _ranking_snapshot(context)
    )

    assert ranked[0].matches[0].status == "not_matched"
    assert ranked[0].matches[0].citations[0].kind == "geo_reference"


@pytest.mark.parametrize(
    "travel_preference",
    ["I want to travel to France", "nearby countries like France"],
)
def test_named_travel_request_is_unscored_without_route_evidence(travel_preference):
    candidate = _rank_candidate("named-travel")
    preferences = ConfirmedPreference(
        factors=[_preference("regional_travel", travel_preference)]
    )

    ranked = ranking.rank_eligible(
        ProfileFacts(),
        preferences,
        [candidate],
        _ranking_snapshot(_ranking_context(candidate)),
    )

    assert ranked[0].score == 0.0
    assert ranked[0].matches[0].status == "not_scored"
    assert "路線" in ranked[0].matches[0].explanation


def test_ranker_caps_results_at_five():
    candidates = [_rank_candidate(f"candidate-{index}") for index in range(7)]
    evidence = _ranking_snapshot(*[_ranking_context(candidate) for candidate in candidates])

    ranked = ranking.rank_eligible(
        ProfileFacts(), ConfirmedPreference(), candidates, evidence
    )

    assert len(ranked) == 5
    assert [item.rank for item in ranked] == [1, 2, 3, 4, 5]


def _preference_signal(candidate_id: str, key: str, feature: str, *,
                       polarity: str = "available", version: str = "host-v1") -> dict:
    return {
        "candidate_id": candidate_id,
        "source_id": "host_web:https://host.example.edu/about",
        "key": key,
        "feature": feature,
        "polarity": polarity,
        "evidence": Evidence(
            kind="host_web", title="Official student life", url="https://host.example.edu/about",
            excerpt="On-campus housing is available. Campus shuttle service is available.",
            source_version=version,
        ),
    }


def test_lifestyle_and_transport_score_only_explicit_current_candidate_evidence():
    candidate = _rank_candidate("school-1")
    context = _ranking_context(candidate)
    context["eligibility"].coverage.sources[1].source_id = "host_web:https://host.example.edu/about"
    context["approved_preference_sources"] = {"host_web:https://host.example.edu/about": "host-v1"}
    context["preference_signals"] = [
        _preference_signal("school-1", "lifestyle", "campus_housing"),
        _preference_signal("school-1", "transport", "campus_shuttle"),
    ]
    ranked = ranking.rank_eligible(
        ProfileFacts(), ConfirmedPreference(factors=[
            _preference("lifestyle", "校內住宿"),
            _preference("transport", "校園接駁"),
        ]), [candidate], _ranking_snapshot(context),
    )
    assert ranked[0].score == 1.0
    assert [(match.key, match.status) for match in ranked[0].matches] == [
        ("lifestyle", "matched"), ("transport", "matched")
    ]
    assert all(match.citations[0].url == "https://host.example.edu/about" for match in ranked[0].matches)


def test_generic_convenience_is_not_scored_and_absence_is_unknown():
    candidate = _rank_candidate("school-1")
    ranked = ranking.rank_eligible(
        ProfileFacts(), ConfirmedPreference(factors=[
            _preference("lifestyle", "生活熱鬧"),
            _preference("transport", "交通方便"),
            _preference("transport", "校園接駁"),
        ]), [candidate], _ranking_snapshot(_ranking_context(candidate)),
    )
    assert [(item.value, item.status) for item in ranked[0].matches] == [
        ("生活熱鬧", "not_scored"), ("交通方便", "not_scored"),
        ("校園接駁", "unknown"),
    ]
    assert ranked[0].score == 0


def test_negative_source_statement_is_not_a_positive_match():
    from exangent.domain.preference_signals import extract_preference_signals

    signals = extract_preference_signals(
        candidate_id="school-1", source_id="host_web:school-1",
        evidence=Evidence(
            kind="host_web", title="Official student life", url="https://host.example.edu/about",
            excerpt="No on-campus housing is available.", source_version="host-v1",
        ),
        text="No on-campus housing is available.",
    )
    assert [(item.feature, item.polarity) for item in signals] == [
        ("campus_housing", "unavailable")
    ]


def test_preference_signal_negation_stays_with_its_clause():
    from exangent.domain.preference_signals import extract_preference_signals

    signals = extract_preference_signals(
        candidate_id="school-1", source_id="host_web:https://host.example.edu/life",
        evidence=Evidence(
            kind="host_web", title="Student life", url="https://host.example.edu/life",
            excerpt="", source_version="host-v1",
        ),
        text="No on-campus housing is available, but student clubs are available.",
    )
    assert {(signal.feature, signal.polarity) for signal in signals} == {
        ("campus_housing", "unavailable"), ("student_clubs", "available"),
    }


def test_preference_signal_does_not_treat_no_extra_fee_as_no_shuttle():
    from exangent.domain.preference_signals import extract_preference_signals

    signals = extract_preference_signals(
        candidate_id="school-1", source_id="host_web:https://host.example.edu/life",
        evidence=Evidence(kind="host_web", title="Transport", excerpt="",
                          url="https://host.example.edu/life", source_version="host-v1"),
        text="No extra fee for campus shuttle service is required.",
    )
    assert signals == []


def test_preference_signal_splits_opposite_polarities_at_semicolon():
    from exangent.domain.preference_signals import extract_preference_signals

    signals = extract_preference_signals(
        candidate_id="school-1", source_id="host_web:https://host.example.edu/life",
        evidence=Evidence(kind="host_web", title="Transport", excerpt="",
                          url="https://host.example.edu/life", source_version="host-v1"),
        text="No campus shuttle is offered; bus service is available.",
    )
    assert {(signal.feature, signal.polarity) for signal in signals} == {
        ("campus_shuttle", "unavailable"), ("bus", "available"),
    }


@pytest.mark.parametrize("statement", [
    "On-campus housing is available for graduate students only.",
    "On-campus housing is available for graduate students.",
    "校內住宿僅供研究生使用。",
])
def test_preference_signal_rejects_restricted_degree_claim(statement):
    from exangent.domain.preference_signals import extract_preference_signals

    signals = extract_preference_signals(
        candidate_id="school-1", source_id="host_web:https://host.example.edu/life",
        evidence=Evidence(kind="host_web", title="Housing", excerpt="",
                          url="https://host.example.edu/life", source_version="host-v1"),
        text=statement,
    )
    assert signals == []


@pytest.mark.parametrize("approval,version,candidate_id", [
    ({}, "host-v1", "school-1"),
    ({"host_web:https://host.example.edu/about": "host-v1"}, "host-v2", "school-1"),
    ({"host_web:https://host.example.edu/about": "host-v1"}, "host-v1", "other-school"),
])
def test_preference_signal_rejects_unapproved_stale_or_other_candidate_page(
    approval, version, candidate_id
):
    candidate = _rank_candidate("school-1")
    context = _ranking_context(candidate)
    context["eligibility"].coverage.sources[1].source_id = "host_web:https://host.example.edu/about"
    context["approved_preference_sources"] = approval
    context["preference_signals"] = [
        _preference_signal(candidate_id, "lifestyle", "campus_housing", version=version)
    ]
    ranked = ranking.rank_eligible(
        ProfileFacts(), ConfirmedPreference(factors=[_preference("lifestyle", "校內住宿")]),
        [candidate], _ranking_snapshot(context),
    )
    assert ranked[0].matches[0].status == "unknown"
    assert ranked[0].score == 0


def test_preference_signal_citations_survive_recommendation_response():
    from exangent.api.routes.recommendations import _recommendation_item

    candidate = _rank_candidate("school-1")
    context = _ranking_context(candidate)
    context["eligibility"].coverage.sources[1].source_id = "host_web:https://host.example.edu/about"
    context["approved_preference_sources"] = {"host_web:https://host.example.edu/about": "host-v1"}
    context["preference_signals"] = [_preference_signal("school-1", "lifestyle", "campus_housing")]
    ranked = ranking.rank_eligible(
        ProfileFacts(), ConfirmedPreference(factors=[_preference("lifestyle", "校內住宿")]),
        [candidate], _ranking_snapshot(context),
    )[0]
    output = _recommendation_item(
        candidate, context["eligibility"],
        {"evidence_state": {"home_sources": [], "host_sources": []}, "candidate": {}},
        ranked,
    )
    assert output.preference_matches[0].citations[0].excerpt.startswith("On-campus housing")
    assert any(source.url == "https://host.example.edu/about" for source in output.sources)


def test_store_returns_only_candidate_approved_fresh_preference_pages(tmp_path):
    store = Store(tmp_path / "preferences.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    document = store.add_document(session_id, "partners.pdf", b"private partner list")
    store.save_document_review(session_id, document["id"], [
        {"id": candidate_id, "name": "Host University", "source_page": index,
         "country": "Germany", "program": "Exchange", "home_reviewed": True}
        for index, candidate_id in enumerate(("school-1", "school-2"), start=1)
    ], [], [])
    page = store.save_shared_official_page(SharedOfficialPage(
        school_id="host-university", school_name="Host University",
        canonical_url="https://host.example.edu/life", topic_class="general",
        fetched_at=NOW - timedelta(days=1),
        public_text="On-campus housing is available.", embedding_version="unindexed-v1",
    ))
    store.confirm_candidate_source(session_id, "school-1", page["id"])

    assert [item["id"] for item in store.get_usable_preference_pages(session_id, "school-1", now=NOW)] == [page["id"]]
    assert store.get_usable_preference_pages(session_id, "school-2", now=NOW) == []
    assert store.get_usable_preference_pages(session_id, "school-1", now=NOW + timedelta(days=31)) == []

    store.save_shared_official_page(SharedOfficialPage(
        school_id="host-university", school_name="Host University",
        canonical_url="https://host.example.edu/life", topic_class="general",
        fetched_at=NOW,
        public_text="Updated page without the old claim.", embedding_version="unindexed-v1",
    ))
    assert store.get_usable_preference_pages(session_id, "school-1", now=NOW) == []


def test_recommendation_evidence_assembles_official_page_signals():
    from exangent.api.routes.recommendations import _candidate_ranking_evidence

    candidate = _rank_candidate("school-1")
    context = _ranking_context(candidate)
    context["eligibility"].coverage.sources[1].source_id = "host_web:https://host.example.edu/life"
    context["eligibility"].coverage.sources[1].version = "page-v1"
    context["evidence_state"] = {
        "home_sources": [{
            "document_id": "doc-1", "source_id": "home_pdf:document:doc-1",
            "content_hash": "home-v1", "filename": "partners.pdf", "reviewed": True,
        }],
        "host_sources": [],
    }
    context["candidate"] = {"document_created_at": "2026-11-15T00:00:00Z"}
    page = {
        "canonical_url": "https://host.example.edu/life", "content_hash": "page-v1",
        "school_name": "Host University", "fetched_at": "2026-11-15T10:00:00Z",
        "public_text": "On-campus housing is available. Campus shuttle service is available.",
    }
    assembled = _candidate_ranking_evidence(
        candidate, context["eligibility"], context, 3, [page]
    )
    assert {(signal.key, signal.feature) for signal in assembled.preference_signals} == {
        ("lifestyle", "campus_housing"), ("transport", "campus_shuttle")
    }
    assert assembled.approved_preference_sources == {
        "home_pdf:document:doc-1": "home-v1",
        "host_web:https://host.example.edu/life": "page-v1",
    }


def test_recommendation_evidence_extracts_only_relevant_reviewed_pdf_cells():
    from exangent.api.routes.recommendations import _candidate_ranking_evidence

    candidate = _rank_candidate("school-1", raw_cells={
        "校內住宿": "提供宿舍", "備註": "校園接駁有待確認",
    })
    context = _ranking_context(candidate)
    context["evidence_state"] = {
        "home_sources": [{
            "document_id": "doc-1", "source_id": "home_pdf:document:doc-1",
            "content_hash": "home-v1", "filename": "partners.pdf", "reviewed": True,
        }], "host_sources": [],
    }
    context["candidate"] = {"document_created_at": "2026-11-15T00:00:00Z"}
    signals = _candidate_ranking_evidence(
        candidate, context["eligibility"], context, 3
    ).preference_signals
    assert [(signal.feature, signal.evidence.page) for signal in signals] == [
        ("campus_housing", 4)
    ]
