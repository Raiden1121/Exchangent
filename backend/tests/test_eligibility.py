from exangent.domain.eligibility import evaluate_candidate
from exangent.domain.models import Candidate, Evidence, Profile, Requirement

HOME = Evidence(kind="home_pdf", title="quota.pdf", page=2, excerpt="IELTS 6.5")
HOST = Evidence(kind="host_web", title="Example U", url="https://example.edu/exchange", excerpt="IELTS 6.5")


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


def test_missing_language_score_is_unknown():
    school = candidate(
        Requirement(side="host", field="language", operator="gte", value={"exam": "IELTS", "score": 6.5}, evidence=HOST)
    )
    result = evaluate_candidate(school, Profile())
    assert result.status == "unknown"
    assert result.checks[0].status == "unknown"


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
