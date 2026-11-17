from exangent.domain.eligibility import evaluate_home
from exangent.domain.models import (
    Candidate,
    EligibilityEvidenceState,
    Evidence,
    HomeDocumentEvidenceState,
    ProfileFacts,
    Requirement,
)


def _rule(field, operator, value, excerpt, classification="eligibility", confirmed=True):
    return Requirement(
        side="home",
        field=field,
        operator=operator,
        value=value,
        evidence=Evidence(
            kind="home_pdf",
            title="home exchange rules.pdf",
            page=2,
            excerpt=excerpt,
        ),
        home_rule_classification=classification,
        home_rule_classification_confirmed=confirmed,
    )


def _evidence():
    return EligibilityEvidenceState(
        candidate_reviewed=True,
        home_sources=[
            HomeDocumentEvidenceState(
                document_id="home-doc",
                source_id="home_pdf:home-doc",
                filename="home exchange rules.pdf",
                content_hash="abc123",
                review_revision=1,
                reviewed=True,
                rules_reviewed=True,
            )
        ],
    )


def _candidate():
    return Candidate(
        id="host-1",
        name="Example University",
        document_id="exchange-list",
        source_page=3,
        home_reviewed=True,
    )


def test_confirmed_home_gpa_language_and_year_failures_are_unmet():
    rules = [
        _rule("grade", "gte", {"minimum": 3.0, "scale": "4.0"}, "GPA 至少 3.0"),
        _rule(
            "language",
            "gte",
            {"framework": "CEFR", "language": "English", "minimum_level": "B2"},
            "English CEFR B2",
        ),
        _rule("year", "gte", 3, "出發時至少大三"),
    ]

    result = evaluate_home(
        ProfileFacts(
            grade=2.5,
            grade_scale="4.0",
            year=2,
            language_levels=[{"language": "English", "level": "B1"}],
        ),
        _candidate(),
        rules,
        _evidence(),
    )

    assert result.status == "unmet"
    assert [check.status for check in result.checks] == ["unmet", "unmet", "unmet"]
    assert result.administrative_todos == []


def test_missing_answerable_fact_links_to_step_three_supplement_prompt():
    requirement = _rule("grade", "gte", {"minimum": 3.0, "scale": "4.0"}, "GPA 至少 3.0")

    result = evaluate_home(ProfileFacts(), _candidate(), [requirement], _evidence())

    assert result.status == "unknown"
    assert len(result.supplemental_prompts) == 1
    assert result.supplemental_prompts[0].field == "grade"
    assert result.supplemental_prompts[0].requirement.source_id == requirement.source_id


def test_unresolved_or_unconfirmed_home_rule_remains_unknown():
    unresolved = _rule("unparsed", "unparsed", "交換生應具備良好適應力", "應具備良好適應力", "unresolved", False)
    unconfirmed = _rule("grade", "gte", {"minimum": 3.0, "scale": "4.0"}, "GPA 至少 3.0", "eligibility", False)

    result = evaluate_home(
        ProfileFacts(grade=4.0, grade_scale="4.0"),
        _candidate(),
        [unresolved, unconfirmed],
        _evidence(),
    )

    assert result.status == "unknown"
    assert [check.status for check in result.checks] == ["unknown", "unknown"]


def test_administrative_advisor_approval_and_submission_are_todos_not_rank_blockers():
    qualification = _rule("year", "gte", 3, "出發時至少大三")
    advisor = _rule("unparsed", "unparsed", "需取得導師同意", "需取得導師同意", "administrative")
    submission = _rule("unparsed", "unparsed", "須於期限前繳交申請表", "須繳交申請表", "administrative")

    result = evaluate_home(
        ProfileFacts(year=3),
        _candidate(),
        [qualification, advisor, submission],
        _evidence(),
    )

    assert result.status == "met"
    assert [todo.requirement.value for todo in result.administrative_todos] == [
        "需取得導師同意",
        "須於期限前繳交申請表",
    ]
    assert len(result.citations) == 3


def test_home_rule_without_a_reviewed_home_pdf_is_unknown():
    rule = _rule("grade", "gte", {"minimum": 3.0, "scale": "4.0"}, "GPA 至少 3.0")
    evidence = _evidence().model_copy(update={"home_sources": []})

    result = evaluate_home(ProfileFacts(grade=4.0, grade_scale="4.0"), _candidate(), [rule], evidence)

    assert result.status == "unknown"
    assert result.checks[0].status == "unknown"


def test_existing_formal_evaluator_still_requires_host_evidence():
    from exangent.domain.eligibility import evaluate

    rule = _rule("grade", "gte", {"minimum": 3.0, "scale": "4.0"}, "GPA 至少 3.0")
    result = evaluate(
        ProfileFacts(grade=4.0, grade_scale="4.0"),
        _candidate(),
        [rule],
        [],
        _evidence(),
    )

    assert result.status == "unknown"
    assert result.coverage.host_covered is False
