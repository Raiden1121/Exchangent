from datetime import date

from exangent.domain.preference_estimate import EstimateRange
from exangent.domain.school_cost import city_monthly_total
from exangent.domain.school_information import SchoolFact


def fact(*, school_id="city:DEU:munich", source_type="city_web", value="EUR 1100 per month",
         excerpt="Munich student living costs including rent are EUR 1100 per month (2026)."):
    return SchoolFact(
        id=source_type, school_id=school_id, field="living_cost", value=value, excerpt=excerpt,
        source_id=source_type, source_type=source_type, source_title="Student budget",
        source_url="https://students.example.de/budget", content_hash="a" * 64,
        document_year="2026", status="usable",
    )


def test_city_total_uses_city_source_and_preserves_original_quote():
    school = fact(school_id="school-one", source_type="general_web", value="EUR 900 per month")
    city = fact()
    result = city_monthly_total("Germany", "Munich", [school, city], as_of=date(2026, 11, 30))

    assert result.origin == "source"
    assert (result.lower, result.upper, result.currency) == ("1100", "1100", "EUR")
    assert result.city == "Munich"
    assert result.source_url == "https://students.example.de/budget"
    assert result.source_excerpt == city.excerpt


def test_city_total_uses_labeled_ai_estimate_only_after_city_is_verified():
    estimate = EstimateRange(lower=900, upper=1300, unit="EUR", period="month", includes_housing=True)
    result = city_monthly_total("Germany", "Munich", [], as_of=date(2026, 11, 30),
                                estimate_range=estimate, estimate_basis="general_knowledge")

    assert result.origin == "ai_estimate"
    assert (result.lower, result.upper, result.currency) == ("900", "1300", "EUR")
    assert result.source_url is None
    assert city_monthly_total("Germany", None, [], as_of=date(2026, 11, 30),
                              estimate_range=estimate, estimate_basis="general_knowledge").origin == "unavailable"


def test_city_total_does_not_turn_partial_price_into_monthly_total():
    partial = fact(value="EUR 400", excerpt="Munich dormitory rent is EUR 400 per month (2026).")
    result = city_monthly_total("Germany", "Munich", [partial], as_of=date(2026, 11, 30))

    assert result.origin == "unavailable"
    assert result.lower is None


def test_city_total_rejects_monthly_figure_that_excludes_rent():
    without_rent = fact(
        value="EUR 1100 per month",
        excerpt="Munich student living costs without rent are EUR 1100 per month (2026).",
    )
    result = city_monthly_total("Germany", "Munich", [without_rent], as_of=date(2026, 11, 30))

    assert result.origin == "unavailable"
    assert result.lower is None
