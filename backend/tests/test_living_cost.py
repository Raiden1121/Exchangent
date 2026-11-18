from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from exangent.adapters.exchange_rates import (
    BANK_RATE_PAGE_URL,
    ECB_DAILY_XML_URL,
    ExchangeRateProvider,
    parse_bank_rate_page,
    parse_ecb_xml,
)
from exangent.adapters.school_store import SchoolStore
from exangent.domain.living_cost import (
    ExchangeRateSnapshot,
    LivingCost,
    estimate_twd,
)
from exangent.domain.student_budget import parse_monthly_total


def test_monthly_total_parser_selects_explicit_total_from_budget_table():
    table = """Feasible monthly budget for exchange students:\nHousing: SEK 6,000–10,000\nFood: SEK 3,000\nInsurance: SEK 500\nLocal transportation: SEK 650\nHobbies: SEK 2,000\nTotal: SEK 12,150–16,150"""
    result = parse_monthly_total(table, table)
    assert result is not None
    assert (result.lower, result.upper, result.currency) == (Decimal(12150), Decimal(16150), "SEK")


def test_monthly_total_parser_reads_inline_html_budget_table_total():
    flattened = ("The following is a feasible monthly budget for exchange students: "
                 "Housing: SEK 6,000–10,000 Food: SEK 3,000 Insurance: SEK 500 "
                 "Transport: SEK 650 Total: SEK 12,150–16,150 per month.")
    result = parse_monthly_total(flattened, flattened)
    assert result is not None
    assert (result.lower, result.upper, result.currency) == (Decimal(12150), Decimal(16150), "SEK")


def test_cost_summary_keeps_undated_total_as_reference_and_ignores_prose():
    from exangent.domain.school_cost import summarize_school_costs
    from exangent.domain.school_information import SchoolFact

    table = "Monthly student budget including housing. Housing SEK 6,000; Food SEK 3,000; Total: SEK 12,150."
    facts = [SchoolFact(
        id="total", school_id="sse", field="living_cost", value=table, excerpt=table,
        source_id="official", source_type="general_web", source_title="Living costs",
        source_url="https://school.example.edu/costs", content_hash="a" * 64,
        document_year=None, status="stale",
    ), SchoolFact(
        id="prose", school_id="sse", field="living_cost",
        value="Insurance and gym membership may also be needed.",
        excerpt="Insurance and gym membership may also be needed.",
        source_id="official", source_type="general_web", source_title="Living costs",
        source_url="https://school.example.edu/costs", content_hash="a" * 64,
        document_year=None, status="stale",
    )]
    summary = summarize_school_costs(facts, rates(), date(2026, 11, 17))
    assert summary.monthly_budget is not None
    assert summary.monthly_budget.status == "reference"
    assert "年份" in summary.comparison_reason
    assert all(price.fact_id != "prose" for price in summary.partial_prices)


@pytest.mark.parametrize("price_text", ["$450 per month", "450 $ par mois"])
def test_cost_summary_keeps_official_dollar_rent_as_partial_price(price_text):
    from exangent.domain.school_cost import summarize_school_costs
    from exangent.domain.school_information import SchoolFact

    text = f"Student residence costs about {price_text}; other expenses vary."
    fact = SchoolFact(
        id="rent", school_id="CAN:sample university", field="living_cost", value=text, excerpt=text,
        source_id="official", source_type="general_web", source_title="Student residence",
        source_url="https://school.example.edu/housing", content_hash="a" * 64,
        document_year=None, status="stale",
    )

    summary = summarize_school_costs([fact], rates(), date(2026, 11, 17))

    assert summary.monthly_budget is None
    assert [(price.amount, price.currency, price.item) for price in summary.partial_prices] == [
        ("450", "CAD", "住宿或房租"),
    ]


def test_monthly_total_parser_does_not_treat_rent_in_another_sentence_as_total():
    assert parse_monthly_total(
        "EUR 850 per month",
        "Total student living costs vary. Dormitory rent is EUR 850 per month.",
    ) is None


def test_monthly_total_parser_rejects_mixed_currency_table_and_missing_period():
    mixed = "Student monthly budget including housing. Housing: EUR 700; Food: USD 300; Total: EUR 1000"
    assert parse_monthly_total(mixed, mixed) is None
    undated_period = "Housing included. Total: EUR 1000"
    assert parse_monthly_total(undated_period, undated_period) is None


def test_conflicting_total_sources_do_not_produce_comparable_monthly_budget():
    from exangent.domain.school_cost import summarize_school_costs
    from exangent.domain.school_information import SchoolFact

    def total(amount: int, identifier: str) -> SchoolFact:
        text = f"Monthly student budget including housing:\nTotal: EUR {amount} per month."
        return SchoolFact(
            id=identifier, school_id="school", field="living_cost", value=text, excerpt=text,
            source_id=identifier, source_type="general_web", source_title="Living costs",
            source_url=f"https://school.example.edu/{identifier}", content_hash="a" * 64,
            document_year="2026", status="usable",
        )

    summary = summarize_school_costs([total(1000, "first"), total(1500, "second")],
                                     rates(), date(2026, 11, 17))
    assert summary.monthly_budget is None
    assert "矛盾" in summary.comparison_reason


def bank_time(day: date, hour: int = 16) -> datetime:
    return datetime(day.year, day.month, day.day, hour, 1, tzinfo=ZoneInfo("Asia/Taipei"))


def rates(
    *,
    ecb_day=date(2026, 11, 17),
    ecb_rates=None,
    bank_day=date(2026, 11, 17),
    bank_rates=None,
) -> ExchangeRateSnapshot:
    return ExchangeRateSnapshot(
        ecb_observed_at=ecb_day,
        ecb_eur_rates=(
            {"JPY": "160", "USD": "1.10"} if ecb_rates is None else ecb_rates
        ),
        ecb_source_url=ECB_DAILY_XML_URL,
        bank_observed_at=bank_time(bank_day),
        bank_spot_sell_twd_per_unit=(
            {"EUR": "35.50", "USD": "32.90"} if bank_rates is None else bank_rates
        ),
        bank_source_url=BANK_RATE_PAGE_URL,
    )


def cost(amount="100", currency="USD", period="每月", **kwargs):
    return LivingCost(amount=amount, currency=currency, period=period, **kwargs)


def test_twd_cost_keeps_original_currency_without_converting_or_claiming_fx():
    result = estimate_twd(cost("1234.50", "TWD"), rates(), date(2026, 11, 17))

    assert result.status == "known"
    assert result.original_amount == Decimal("1234.50")
    assert result.currency == "TWD"
    assert result.period == "每月"
    assert result.approximate_twd == Decimal("1234.50")
    assert result.is_approximate is False
    assert result.rates_used == []


def test_direct_bank_estimate_uses_current_spot_selling_rate():
    result = estimate_twd(cost("100", "USD"), rates(), date(2026, 11, 17))

    assert result.status == "known"
    assert result.approximate_twd == Decimal("3290.00")
    assert result.is_approximate is True
    assert len(result.rates_used) == 1
    assert result.rates_used[0].source == "bank_of_taiwan"
    assert result.rates_used[0].direction == "spot_sell"
    assert result.rates_used[0].source_url == BANK_RATE_PAGE_URL
    assert result.rates_used[0].observed_at == date(2026, 11, 17)


def test_ecb_currency_is_cross_converted_through_eur_and_bank_spot_sell():
    result = estimate_twd(cost("16000", "JPY"), rates(), date(2026, 11, 17))

    assert result.status == "known"
    assert result.approximate_twd == Decimal("3550.00")
    assert [use.source for use in result.rates_used] == ["ecb", "bank_of_taiwan"]
    assert result.rates_used[0].source_url == ECB_DAILY_XML_URL
    assert result.rates_used[1].source_url == BANK_RATE_PAGE_URL


def test_friday_rates_remain_recent_for_a_weekend_as_of_date():
    friday = date(2026, 11, 13)
    result = estimate_twd(
        cost("100", "USD"),
        rates(ecb_day=friday, bank_day=friday),
        date(2026, 11, 15),
    )

    assert result.status == "known"
    assert result.rates_used[0].observed_at == friday


@pytest.mark.parametrize(
    ("value", "snapshot", "expected_reason"),
    [
        (cost("100", None), rates(), "幣別"),
        (cost("100", "USD", None), rates(), "期間"),
        (cost("100", "ABC"), rates(), "匯率"),
        (cost("100", "USD"), rates(ecb_rates={}, bank_rates={"EUR": "35.50"}), "匯率"),
    ],
)
def test_missing_currency_period_or_rate_stays_unknown(value, snapshot, expected_reason):
    result = estimate_twd(value, snapshot, date(2026, 11, 17))

    assert result.status == "unknown"
    assert result.approximate_twd is None
    assert expected_reason in result.unknown_reason


def test_rate_older_than_seven_calendar_days_is_unknown():
    old_day = date(2026, 11, 9)
    result = estimate_twd(
        cost("100", "USD"),
        rates(ecb_day=old_day, bank_day=old_day),
        date(2026, 11, 17),
    )

    assert result.status == "unknown"
    assert "近期" in result.unknown_reason


@pytest.mark.parametrize("status", ["stale", "conflict", "unknown"])
def test_stale_conflicting_or_unknown_cost_cannot_be_estimated(status):
    result = estimate_twd(
        cost("100", "USD", status=status), rates(), date(2026, 11, 17)
    )

    assert result.status == "unknown"
    assert result.approximate_twd is None


@pytest.mark.parametrize(
    ("amount", "ecb_rates", "expected_reason"),
    [
        ("not a number", {"JPY": "160"}, "數值"),
        ("100", {"JPY": "0"}, "匯率"),
        ("100", {"JPY": "not numeric"}, "匯率"),
    ],
)
def test_invalid_amount_or_zero_and_non_numeric_rate_stay_unknown(amount, ecb_rates, expected_reason):
    result = estimate_twd(
        cost(amount, "JPY"), rates(ecb_rates=ecb_rates, bank_rates={"EUR": "35.50"}), date(2026, 11, 17)
    )

    assert result.status == "unknown"
    assert expected_reason in result.unknown_reason


def test_ecb_xml_parser_uses_document_observation_date_and_currency_units():
    document = """<?xml version="1.0"?><gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref"><Cube><Cube time="2026-11-17"><Cube currency="USD" rate="1.10"/><Cube currency="JPY" rate="160.0"/></Cube></Cube></gesmes:Envelope>"""

    observed_at, parsed = parse_ecb_xml(document)

    assert observed_at == date(2026, 11, 17)
    assert parsed == {"USD": Decimal("1.10"), "JPY": Decimal("160.0")}


def test_bank_parser_uses_named_spot_sell_column_and_posted_timestamp():
    html = """<html><body><p>牌價最新掛牌時間：2026/11/17 16:01</p><table><thead><tr><th rowspan="2">幣別</th><th colspan="2">現金匯率</th><th colspan="2">即期匯率</th></tr><tr><th>本行買入</th><th>本行賣出</th><th>本行買入</th><th>本行賣出</th></tr></thead><tbody><tr><td>美金 (USD)</td><td>32.50</td><td>33.17</td><td>32.825</td><td>32.975</td></tr></tbody></table></body></html>"""

    observed_at, parsed = parse_bank_rate_page(html)

    assert observed_at == bank_time(date(2026, 11, 17))
    assert parsed == {"USD": Decimal("32.975")}


def test_rate_provider_uses_fixed_official_responses_without_live_requests():
    ecb = """<Envelope><Cube><Cube time="2026-11-17"><Cube currency="JPY" rate="160"/></Cube></Cube></Envelope>"""
    bank = """<p>牌價最新掛牌時間：2026/11/17 16:01</p><table><tr><th rowspan="2">幣別</th><th colspan="2">即期匯率</th></tr><tr><th>本行買入</th><th>本行賣出</th></tr><tr><td>歐元 (EUR)</td><td>35.4</td><td>35.5</td></tr></table>"""
    responses = {ECB_DAILY_XML_URL: ecb, BANK_RATE_PAGE_URL: bank}
    provider = ExchangeRateProvider(fetch_text=lambda url: responses[url])

    snapshot = provider.fetch_snapshot()

    assert snapshot.ecb_observed_at == date(2026, 11, 17)
    assert snapshot.ecb_eur_rates == {"JPY": Decimal(160)}
    assert snapshot.bank_spot_sell_twd_per_unit == {"EUR": Decimal("35.5")}
    assert set(responses) == {ECB_DAILY_XML_URL, BANK_RATE_PAGE_URL}


def test_school_store_keeps_versioned_exchange_rate_snapshots(tmp_path):
    store = SchoolStore(tmp_path / "school.sqlite")
    snapshot = rates()

    snapshot_id = store.save_exchange_rate_snapshot(snapshot)
    restored = store.get_exchange_rate_snapshot(snapshot_id)

    assert restored.snapshot_id == snapshot_id
    assert restored.ecb_observed_at == snapshot.ecb_observed_at
    assert restored.bank_observed_at == snapshot.bank_observed_at
    assert restored.bank_spot_sell_twd_per_unit == snapshot.bank_spot_sell_twd_per_unit
