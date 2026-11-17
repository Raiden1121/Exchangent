"""Conservative, dated conversion of school living-cost facts to TWD."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator

ECB_DAILY_XML_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
BANK_RATE_PAGE_URL = "https://rate.bot.com.tw/xrt?mode=desktop"
TWD_CENT = Decimal("0.01")
MAX_RATE_AGE_DAYS = 7


class LivingCost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Decimal | str | int | float | None
    currency: str | None
    period: str | None
    status: Literal["usable", "stale", "conflict", "unknown"] = "usable"
    data_date: date | None = None
    valid_period: str | None = None
    source_id: str | None = None
    excerpt: str | None = None

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str | None) -> str | None:
        return value.strip().upper() if isinstance(value, str) else value


class ExchangeRateSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str = Field(default_factory=lambda: str(uuid4()))
    ecb_observed_at: date | None
    ecb_eur_rates: dict[str, Decimal | str | int | float | None] = Field(default_factory=dict)
    ecb_source_url: str = ECB_DAILY_XML_URL
    bank_observed_at: datetime | None
    bank_spot_sell_twd_per_unit: dict[str, Decimal | str | int | float | None] = Field(default_factory=dict)
    bank_source_url: str = BANK_RATE_PAGE_URL

    @field_validator("ecb_eur_rates", "bank_spot_sell_twd_per_unit")
    @classmethod
    def normalize_rate_currencies(cls, value: dict) -> dict:
        return {str(currency).strip().upper(): amount for currency, amount in value.items()}

    @field_validator("bank_observed_at")
    @classmethod
    def require_aware_bank_timestamp(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("Bank of Taiwan quote timestamp must include a timezone")
        return value.astimezone(UTC) if value else None

    @property
    def bank_observed_date(self) -> date | None:
        if self.bank_observed_at is None:
            return None
        return self.bank_observed_at.astimezone(ZoneInfo("Asia/Taipei")).date()


class ExchangeRateUse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["ecb", "bank_of_taiwan"]
    currency: str
    rate: Decimal
    observed_at: date
    source_url: str
    direction: Literal["eur_base", "spot_sell"]


class CostEstimate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["known", "unknown"]
    original_amount: Decimal | None
    currency: str | None
    period: str | None
    approximate_twd: Decimal | None
    is_approximate: bool
    as_of: date
    rates_used: list[ExchangeRateUse] = Field(default_factory=list)
    unknown_reason: str | None = None


def estimate_twd(cost: LivingCost | dict, rates: ExchangeRateSnapshot | dict, as_of: date) -> CostEstimate:
    """Estimate a cost in TWD only when its currency, period, and rates are usable."""
    cost_model = LivingCost.model_validate(cost)
    snapshot = ExchangeRateSnapshot.model_validate(rates)
    amount, amount_error = _decimal_amount(cost_model.amount)
    currency = cost_model.currency

    def unknown(reason: str) -> CostEstimate:
        return CostEstimate(
            status="unknown",
            original_amount=amount,
            currency=currency,
            period=cost_model.period,
            approximate_twd=None,
            is_approximate=False,
            as_of=as_of,
            rates_used=[],
            unknown_reason=reason,
        )

    if cost_model.status != "usable":
        return unknown(
            {
                "stale": "費用資料已過期，暫不換算或納入預算比較。",
                "conflict": "費用來源互相矛盾，暫不換算或納入預算比較。",
                "unknown": "費用資料狀態尚未確認，暫不換算。",
            }[cost_model.status]
        )
    if amount_error or amount is None or amount < 0:
        return unknown("費用金額不是可用的非負數值。")
    if currency is None or not re.fullmatch(r"[A-Z]{3}", currency):
        return unknown("費用幣別未確認。")
    if cost_model.period is None or not cost_model.period.strip():
        return unknown("費用期間未確認，不能與其他期間的費用比較。")
    if currency == "TWD":
        return CostEstimate(
            status="known",
            original_amount=amount,
            currency=currency,
            period=cost_model.period.strip(),
            approximate_twd=amount.quantize(TWD_CENT, rounding=ROUND_HALF_UP),
            is_approximate=False,
            as_of=as_of,
        )

    bank_date = snapshot.bank_observed_date
    bank_recent = _is_recent(bank_date, as_of)
    direct_bank_rate = _positive_decimal(snapshot.bank_spot_sell_twd_per_unit.get(currency))
    if bank_recent and direct_bank_rate is not None:
        used = ExchangeRateUse(
            source="bank_of_taiwan",
            currency=currency,
            rate=direct_bank_rate,
            observed_at=bank_date,
            source_url=snapshot.bank_source_url,
            direction="spot_sell",
        )
        return _known_estimate(cost_model, amount * direct_bank_rate, as_of, [used])

    ecb_rate = _positive_decimal(snapshot.ecb_eur_rates.get(currency))
    eur_bank_rate = _positive_decimal(snapshot.bank_spot_sell_twd_per_unit.get("EUR"))
    ecb_recent = _is_recent(snapshot.ecb_observed_at, as_of)
    if ecb_recent and bank_recent and ecb_rate is not None and eur_bank_rate is not None:
        twd_per_unit = eur_bank_rate / ecb_rate
        uses = [
            ExchangeRateUse(
                source="ecb",
                currency=currency,
                rate=ecb_rate,
                observed_at=snapshot.ecb_observed_at,
                source_url=snapshot.ecb_source_url,
                direction="eur_base",
            ),
            ExchangeRateUse(
                source="bank_of_taiwan",
                currency="EUR",
                rate=eur_bank_rate,
                observed_at=bank_date,
                source_url=snapshot.bank_source_url,
                direction="spot_sell",
            ),
        ]
        return _known_estimate(cost_model, amount * twd_per_unit, as_of, uses)

    return unknown("近期臺銀即期賣出匯率或 ECB 歐元參考匯率不足，暫無法估算。")


def _known_estimate(
    cost: LivingCost, amount_twd: Decimal, as_of: date, rates_used: list[ExchangeRateUse]
) -> CostEstimate:
    return CostEstimate(
        status="known",
        original_amount=_decimal_amount(cost.amount)[0],
        currency=cost.currency,
        period=cost.period.strip() if cost.period else None,
        approximate_twd=amount_twd.quantize(TWD_CENT, rounding=ROUND_HALF_UP),
        is_approximate=True,
        as_of=as_of,
        rates_used=rates_used,
    )


def _decimal_amount(value: Decimal | str | float | None) -> tuple[Decimal | None, bool]:
    if value is None:
        return None, True
    try:
        raw = str(value).strip()
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", raw):
            raw = raw.replace(",", "")
        parsed = Decimal(raw)
    except (InvalidOperation, ValueError):
        return None, True
    if not parsed.is_finite():
        return None, True
    return parsed, False


def _positive_decimal(value: Decimal | str | float | None) -> Decimal | None:
    parsed, invalid = _decimal_amount(value)
    return parsed if not invalid and parsed is not None and parsed > 0 else None


def _is_recent(observed_at: date | None, as_of: date) -> bool:
    if observed_at is None:
        return False
    age = (as_of - observed_at).days
    return 0 <= age <= MAX_RATE_AGE_DAYS
