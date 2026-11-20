from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from exangent.domain.eligibility import evaluate_candidate, requirement_fact_status
from exangent.domain.models import (
    AdvisorDraft,
    Candidate,
    Evidence,
    PreferenceDraft,
    PreferenceFactor,
    Profile,
    Requirement,
)

HOME = Evidence(kind="home_pdf", title="quota.pdf", page=2, excerpt="IELTS 6.5")
HOST = Evidence(
    kind="host_web",
    title="Example U",
    url="https://example.edu/exchange",
    excerpt="IELTS 6.5",
    observed_at=datetime.now(UTC).isoformat(),
)


def candidate(*requirements: Requirement, host_verified: bool = True) -> Candidate:
    return Candidate(
        id="school-1",
        name="Example U",
        document_id="doc-1",
        source_page=2,
        home_reviewed=True,
        host_verified=host_verified,
        requirements=list(requirements),
    )


def _cefr_requirement(language: str, minimum_level: str = "B2") -> Requirement:
    return Requirement(
        side="host",
        field="language",
        operator="gte",
        value={
            "framework": "CEFR",
            "language": language,
            "minimum_level": minimum_level,
        },
        evidence=HOST,
        source_id="host-page-2",
    )


def _evaluate_group(candidate_: Candidate, profile: Profile):
    try:
        return evaluate_candidate(candidate_, profile)
    except (AttributeError, TypeError) as exc:
        pytest.fail(f"evaluator should traverse requirement groups without raising: {exc}")


def test_both_sources_and_all_known_rules_are_required_for_eligibility():
    school = candidate(
        Requirement(side="home", field="year", operator="gte", value=3, evidence=HOME),
        Requirement(
            side="host",
            field="language",
            operator="gte",
            value={"exam": "IELTS", "score": 6.5},
            evidence=HOST,
        ),
    )
    profile = Profile(year=3, language_tests=[{"exam": "IELTS", "score": 7.0}])
    result = evaluate_candidate(school, profile)
    assert result.status == "eligible"
    assert [item.status for item in result.checks] == ["met", "met"]


def test_legacy_evaluator_does_not_treat_a_known_expired_host_page_as_fresh():
    stale_host = HOST.model_copy(
        update={"observed_at": (datetime.now(UTC) - timedelta(days=3)).isoformat()}
    )
    school = candidate(
        Requirement(
            side="host",
            field="term",
            operator="eq",
            value="Fall 2027",
            evidence=stale_host,
        )
    )

    result = evaluate_candidate(school, Profile(term="Fall 2027"))

    assert result.status == "unknown"
    assert result.checks[0].status == "unknown"
    assert any("stale" in reason for reason in result.staleness_reasons)


def test_missing_language_score_is_unknown():
    school = candidate(
        Requirement(side="host", field="language", operator="gte", value={"exam": "IELTS", "score": 6.5}, evidence=HOST)
    )
    result = evaluate_candidate(school, Profile())
    assert result.status == "unknown"
    assert result.checks[0].status == "unknown"


def test_toeic_reference_can_meet_unrestricted_english_b2_with_source_reason():
    rule = _cefr_requirement("英語")
    result = evaluate_candidate(candidate(rule), Profile(language_tests=[{"exam": "多益", "score": 855}]))
    assert result.status == "eligible"
    assert result.checks[0].status == "met"
    assert "TOEIC" in result.checks[0].reason
    assert "B2" in result.checks[0].reason
    assert result.checks[0].reference_url.startswith("https://")
    assert result.checks[0].reference_version


def test_restricted_cefr_rule_filters_exams_and_untyped_levels():
    rule = _cefr_requirement("English")
    rule.evidence = HOST.model_copy(update={"excerpt": "English CEFR B2; TOEFL iBT or TOEIC accepted"})
    rule.value["accepted_exams"] = ["TOEFL iBT"]
    assert requirement_fact_status(rule, Profile(language_tests=[{"exam": "TOEIC", "score": 855}])) == "unknown"
    assert requirement_fact_status(rule, Profile(language_levels=[{"language": "English", "level": "B2"}])) == "unknown"
    rule.value["accepted_exams"] = ["TOEIC"]
    assert requirement_fact_status(rule, Profile(language_tests=[{"exam": "TOEIC", "score": 855}])) == "unknown"
    rule.value["accepted_exams"] = ["TOEFL iBT", "TOEIC"]
    assert requirement_fact_status(rule, Profile(language_tests=[{"exam": "TOEIC", "score": 855}])) == "met"


def test_cefr_rule_with_exam_list_without_source_support_remains_unknown():
    rule = _cefr_requirement("English")
    rule.evidence = HOST.model_copy(update={"excerpt": "English CEFR B2"})
    rule.value["accepted_exams"] = ["TOEIC"]
    assert requirement_fact_status(rule, Profile(language_tests=[{"exam": "TOEIC", "score": 855}])) == "unknown"


def test_unstructured_exam_restriction_keeps_cefr_unknown():
    rule = _cefr_requirement("English")
    rule.evidence = HOST.model_copy(update={"excerpt": "English B2; IELTS only"})
    assert requirement_fact_status(rule, Profile(language_tests=[{"exam": "TOEIC", "score": 855}])) == "unknown"


@pytest.mark.parametrize(("excerpt", "lists"), [
    ("English CEFR B2; TOEIC is not recognized", {}),
    ("English CEFR B2; TOEIC is not accepted", {"accepted_exams": ["TOEIC"]}),
    ("English CEFR B2; TOEIC is not an accepted test", {"accepted_exams": ["TOEIC"]}),
    ("English CEFR B2; TOEIC is unacceptable", {}),
    ("English CEFR B2；多益非可接受檢定", {"accepted_exams": ["TOEIC"]}),
    ("English CEFR B2; TOEIC is accepted", {"excluded_exams": ["TOEIC"]}),
    ("English CEFR B2; TOEIC Bridge only", {"accepted_exams": ["TOEIC"]}),
    ("English CEFR B2; TOEIC-Bridge only", {"accepted_exams": ["TOEIC"]}),
    ("English CEFR B2; Cambridge English only", {}),
    ("English CEFR B2; TOEFL only", {}),
    ("English CEFR B2; TOEIC accepted; IELTS only", {"accepted_exams": ["TOEIC"]}),
    ("English CEFR B2; IELTS only; TOEIC not accepted", {"excluded_exams": ["TOEIC"]}),
    ("English CEFR B2; TOEIC not accepted; TFI not accepted", {"excluded_exams": ["TFI"]}),
])
def test_cefr_exam_restriction_without_matching_structured_evidence_is_unknown(excerpt, lists):
    rule = _cefr_requirement("English")
    rule.evidence = HOST.model_copy(update={"excerpt": excerpt})
    rule.value.update(lists)
    assert requirement_fact_status(rule, Profile(language_tests=[{"exam": "TOEIC", "score": 855}])) == "unknown"


def test_exclusive_ielts_cannot_be_lost_when_only_toeic_exclusion_is_structured():
    rule = _cefr_requirement("English")
    rule.evidence = HOST.model_copy(update={"excerpt": "English CEFR B2; IELTS only; TOEIC not accepted"})
    rule.value["excluded_exams"] = ["TOEIC"]
    assert requirement_fact_status(rule, Profile(language_tests=[{"exam": "TOEFL iBT", "score": 95, "score_scale": "0-120"}])) == "unknown"


def test_exam_alternatives_in_source_require_structured_acceptance_list():
    rule = _cefr_requirement("English")
    rule.evidence = HOST.model_copy(update={"excerpt": "English CEFR B2: IELTS or TOEIC"})
    profile = Profile(language_tests=[{"exam": "TOEFL iBT", "score": 4, "score_scale": "1-6"}])
    assert requirement_fact_status(rule, profile) == "unknown"


def test_new_ibt_does_not_meet_legacy_score_without_reported_comparable_total():
    rule = Requirement(
        side="host", field="language", operator="gte",
        value={"exam": "TOEFL iBT", "score": 80, "score_scale": "0-120"}, evidence=HOST,
    )
    new = {"exam": "TOEFL iBT", "score": 4, "score_scale": "1-6"}
    assert requirement_fact_status(rule, Profile(language_tests=[new])) == "unknown"
    assert requirement_fact_status(rule, Profile(language_tests=[{**new, "reported_legacy_total": 85}])) == "met"
    assert requirement_fact_status(rule, Profile(language_tests=[{"exam": "TOEFL iBT", "score": 90, "score_scale": "0-120"}])) == "met"


def test_new_ibt_inconsistent_reported_old_total_cannot_meet_legacy_threshold():
    rule = Requirement(
        side="host", field="language", operator="gte",
        value={"exam": "TOEFL iBT", "score": 115, "score_scale": "0-120"}, evidence=HOST,
    )
    profile = Profile(language_tests=[{
        "exam": "TOEFL iBT", "score": 4.5, "score_scale": "1-6", "reported_legacy_total": 120,
    }])
    assert requirement_fact_status(rule, profile) == "unknown"


def test_section_only_exam_rule_compares_reported_sections_without_total():
    rule = Requirement(
        side="host", field="language", operator="gte",
        value={"exam": "TOEIC Speaking and Writing", "sections": {"Speaking": 160, "Writing": 150}},
        evidence=HOST,
    )
    profile = Profile(language_tests=[{
        "exam": "TOEIC Speaking and Writing", "sections": {"Speaking": 160, "Writing": 160},
    }])
    assert requirement_fact_status(rule, profile) == "met"


def test_degree_comparison_accepts_common_bachelor_alias():
    rule = Requirement(side="host", field="degree", operator="eq", value="Bachelor", evidence=HOST)
    assert requirement_fact_status(rule, Profile(degree="學士")) == "met"


def test_major_restriction_that_fails_is_ineligible():
    school = candidate(
        Requirement(side="home", field="major", operator="in", value=["Civil Engineering"], evidence=HOME)
    )
    result = evaluate_candidate(school, Profile(major="Computer Science"))
    assert result.status == "ineligible"
    assert result.checks[0].status == "unmet"


def test_unparsed_rule_or_missing_host_source_stays_unknown():
    school = candidate(Requirement(side="home", field="unparsed", operator="unparsed", value="see link", evidence=HOME))
    assert evaluate_candidate(school, Profile()).status == "unknown"
    school.requirements = []
    school.host_verified = False
    assert evaluate_candidate(school, Profile()).status == "unknown"


def test_requirement_model_preserves_any_of_source_and_cefr_language_facts():
    alternatives = [
        {
            "side": "host",
            "field": "language",
            "operator": "gte",
            "value": {
                "framework": "CEFR",
                "language": language,
                "minimum_level": "B2",
            },
            "evidence": HOST.model_dump(),
            "source_id": "host-page-2",
        }
        for language in ("English", "French")
    ]

    try:
        requirement = Requirement.model_validate(
            {
                "side": "host",
                "value": "B2 English or B2 French",
                "evidence": HOST.model_dump(),
                "source_id": "host-page-2",
                "any_of": alternatives,
            }
        )
    except ValidationError:
        requirement = None

    assert requirement is not None, "Requirement should support alternatives without discarding the source clause"
    assert requirement.source_id == "host-page-2"
    assert requirement.value == "B2 English or B2 French"
    assert [rule.value["language"] for rule in requirement.any_of] == ["English", "French"]

    profile = Profile.model_validate(
        {
            "language_levels": [
                {"framework": "CEFR", "language": "English", "level": "B2"}
            ]
        }
    )
    assert len(profile.language_levels) == 1
    assert profile.language_levels[0].level == "B2"

    with pytest.raises(ValidationError):
        Requirement.model_validate(
            {
                "side": "host",
                "evidence": HOST.model_dump(),
                "all_of": alternatives,
                "any_of": alternatives,
            }
        )


def test_requirement_derives_a_stable_source_id_from_its_evidence():
    requirement = Requirement(
        side="home",
        field="year",
        operator="gte",
        value=3,
        evidence=HOME,
    )

    assert requirement.source_id == "home_pdf:quota.pdf#page=2"


@pytest.mark.parametrize("value_payload", [{}, {"value": None}, {"value": ""}, {"value": []}])
def test_leaf_requirement_rejects_missing_or_empty_comparison_values(value_payload):
    requirement_payload = {
        "side": "home",
        "field": "major",
        "operator": "eq",
        "evidence": HOME.model_dump(),
        **value_payload,
    }

    with pytest.raises(ValidationError):
        Requirement.model_validate(requirement_payload)


def test_any_of_b2_alternatives_is_met_by_either_confirmed_language_level():
    language_rule = Requirement(
        side="host",
        value="B2 English or B2 French",
        evidence=HOST,
        source_id="host-page-2",
        any_of=[_cefr_requirement("English"), _cefr_requirement("French")],
    )

    result = _evaluate_group(
        candidate(language_rule),
        Profile(language_levels=[{"framework": "CEFR", "language": "English", "level": "B2"}]),
    )

    assert result.status == "eligible"
    assert result.checks[0].status == "met"
    assert [check.status for check in result.checks[0].subchecks] == ["met", "unknown"]


def test_any_of_remains_unknown_when_no_alternative_is_met_and_one_is_missing():
    language_rule = Requirement(
        side="host",
        value="B2 English or B2 French",
        evidence=HOST,
        any_of=[_cefr_requirement("English"), _cefr_requirement("French")],
    )

    result = _evaluate_group(
        candidate(language_rule),
        Profile(language_levels=[{"framework": "CEFR", "language": "English", "level": "B1"}]),
    )

    assert result.status == "unknown"
    assert [check.status for check in result.checks[0].subchecks] == ["unmet", "unknown"]


def test_all_of_reports_unmet_when_a_confirmed_clause_fails_and_another_is_missing():
    academic_rule = Requirement(
        side="home",
        value="must be an engineering student and in year 3 or later",
        evidence=HOME,
        all_of=[
            Requirement(
                side="home",
                field="major",
                operator="in",
                value=["Engineering"],
                evidence=HOME,
            ),
            Requirement(side="home", field="year", operator="gte", value=3, evidence=HOME),
        ],
    )

    result = _evaluate_group(candidate(academic_rule), Profile(major="Art"))

    assert result.status == "ineligible"
    assert result.checks[0].status == "unmet"
    assert [check.status for check in result.checks[0].subchecks] == ["unmet", "unknown"]


def test_optional_child_does_not_fail_an_all_of_requirement_group():
    requirement = Requirement(
        side="home",
        value="at least year 3; engineering preferred",
        evidence=HOME,
        all_of=[
            Requirement(side="home", field="year", operator="gte", value=3, evidence=HOME),
            Requirement(
                side="home",
                field="major",
                operator="in",
                value=["Engineering"],
                evidence=HOME,
                mandatory=False,
            ),
        ],
    )

    result = _evaluate_group(candidate(requirement), Profile(year=3, major="Art"))

    assert result.status == "eligible"
    assert result.checks[0].status == "met"
    assert [check.status for check in result.checks[0].subchecks] == ["met", "unmet"]


def test_optional_child_cannot_satisfy_an_any_of_requirement_group():
    requirement = Requirement(
        side="home",
        value="must be in Engineering or year 3 is optional context",
        evidence=HOME,
        any_of=[
            Requirement(
                side="home",
                field="major",
                operator="in",
                value=["Engineering"],
                evidence=HOME,
            ),
            Requirement(
                side="home",
                field="year",
                operator="gte",
                value=3,
                evidence=HOME,
                mandatory=False,
            ),
        ],
    )

    result = _evaluate_group(candidate(requirement), Profile(major="Art", year=3))

    assert result.status == "ineligible"
    assert result.checks[0].status == "unmet"
    assert [check.status for check in result.checks[0].subchecks] == ["unmet", "met"]


def test_requirement_group_with_only_optional_children_stays_unknown():
    requirement = Requirement(
        side="home",
        value="optional background detail",
        evidence=HOME,
        all_of=[
            Requirement(
                side="home",
                field="year",
                operator="gte",
                value=3,
                evidence=HOME,
                mandatory=False,
            )
        ],
    )

    result = _evaluate_group(candidate(requirement), Profile(year=3))

    assert result.status == "unknown"
    assert result.checks[0].status == "unknown"
    assert result.checks[0].subchecks[0].status == "met"


def test_ielts_overall_and_each_of_four_subscores_must_meet_their_own_minimum():
    requirement = Requirement(
        side="host",
        field="language",
        operator="gte",
        value={
            "exam": "IELTS",
            "score": 6.5,
            "sections": {
                "Listening": 6.0,
                "Reading": 6.0,
                "Speaking": 6.0,
                "Writing": 6.0,
            },
        },
        evidence=HOST,
    )
    school = candidate(requirement)

    met = evaluate_candidate(
        school,
        Profile(
            language_tests=[
                {
                    "exam": "IELTS",
                    "score": 7.0,
                    "sections": {
                        "Listening": 6.5,
                        "Reading": 6.5,
                        "Speaking": 6.0,
                        "Writing": 6.0,
                    },
                }
            ]
        ),
    )
    missing = evaluate_candidate(
        school,
        Profile(language_tests=[{"exam": "IELTS", "score": 7.0, "sections": {"Listening": 6.5}}]),
    )
    failed = evaluate_candidate(
        school,
        Profile(
            language_tests=[
                {
                    "exam": "IELTS",
                    "score": 7.0,
                    "sections": {
                        "Listening": 6.5,
                        "Reading": 6.5,
                        "Speaking": 5.5,
                        "Writing": 6.5,
                    },
                }
            ]
        ),
    )

    assert met.status == "eligible"
    assert missing.status == "unknown"
    assert failed.status == "ineligible"


def test_language_exam_types_are_not_converted_into_each_other():
    requirements = [
        Requirement(
            side="host",
            field="language",
            operator="gte",
            value={"exam": exam, "score": minimum},
            evidence=HOST,
        )
        for exam, minimum in (("IELTS", 6.5), ("TOEFL", 100), ("TOEIC", 850))
    ]

    result = evaluate_candidate(
        candidate(*requirements),
        Profile(
            language_tests=[
                {"exam": "IELTS", "score": 7.0},
                {"exam": "TOEFL", "score": 105},
                {"exam": "TOEIC", "score": 900},
            ]
        ),
    )
    different_exam = evaluate_candidate(
        candidate(requirements[0]),
        Profile(language_tests=[{"exam": "TOEFL", "score": 105}]),
    )

    assert result.status == "eligible"
    assert [check.status for check in result.checks] == ["met", "met", "met"]
    assert different_exam.status == "unknown"
    assert different_exam.checks[0].status == "unknown"


def test_gpa_requirement_is_unknown_regardless_of_applicant_facts():
    requirement = Requirement(
        side="home",
        field="grade",
        operator="gte",
        value={"minimum": 2.8, "scale": "4.3"},
        evidence=HOME,
    )

    result = evaluate_candidate(candidate(requirement), Profile())

    assert result.status == "unknown"
    assert result.checks[0].status == "unknown"
    assert result.checks[0].reason == "此 GPA 條件未納入系統資格判定。"


def test_notice_wide_home_institution_restriction_uses_confirmed_fixed_fact():
    home_rule = Requirement(
        side="home",
        field="home_institution",
        operator="eq",
        value="NCU",
        evidence=HOME,
        source_id="notice-page-1",
    )

    matching = evaluate_candidate(candidate(home_rule), Profile(home_institution="NCU"))
    different = evaluate_candidate(candidate(home_rule), Profile(home_institution="NTHU"))

    assert matching.status == "eligible"
    assert different.status == "ineligible"


def test_free_text_preference_cannot_turn_gpa_requirement_into_eligibility():
    draft = AdvisorDraft(
        facts=Profile(),
        preference_draft=PreferenceDraft(
            source_texts=["I want GPA 4.3 and would like to study in France."],
            factors=[
                PreferenceFactor(
                    key="destination",
                    value="France",
                    evidence="study in France",
                    confirmed=False,
                )
            ],
        ),
    )
    requirement = Requirement(
        side="home",
        field="grade",
        operator="gte",
        value={"minimum": 3.5, "scale": "4.3"},
        evidence=HOME,
    )

    result = evaluate_candidate(candidate(requirement), draft.facts)

    assert result.status == "unknown"
    assert result.checks[0].status == "unknown"
    assert result.checks[0].reason == "此 GPA 條件未納入系統資格判定。"
