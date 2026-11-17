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
