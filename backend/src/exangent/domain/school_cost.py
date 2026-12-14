"""Shared evidence status for student budgets, partial prices and city indexes."""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from exangent.domain.city_cost_index import CityCostIndex
from exangent.domain.living_cost import ExchangeRateSnapshot
from exangent.domain.preference_estimate import EstimateRange
from exangent.domain.school_information import SchoolFact, city_identity_key, year_end
from exangent.domain.student_budget import parse_monthly_total

_RENT = re.compile(r"(?i)\b(?:housing|rent|accommodation|dormitory|residence|résidence|logement)\b|房租|住宿|宿舍")
_EXCLUDES_RENT = re.compile(r"(?i)without\s+rent|excluding\s+rent|不含房租|未含房租")
_PRICE = re.compile(
    r"(?i)(?P<currency>\b(?:EUR|USD|GBP|JPY|TWD|CAD|AUD|CHF|CNY|KRW|SGD|SEK|NOK|DKK|CZK|PLN|HUF|HKD)\b|US\$|C\$|\$|€|£|zł)\s*(?P<amount>\d+(?:,\d{3})*(?:\.\d+)?)"
)
_PRICE_AFTER = re.compile(r"(?i)(?P<amount>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<currency>US\$|C\$|\$|€|£|zł)")


class StudentMonthlyBudget(BaseModel):
    status: Literal["comparable", "reference"]
    lower: str
    upper: str
    currency: str
    source_id: str
    document_year: str | None = None
    reason: str


class PartialPrice(BaseModel):
    fact_id: str
    amount: str
    currency: str
    item: str
    period: str | None = None
    source_id: str


class SchoolCostSummary(BaseModel):
    monthly_budget: StudentMonthlyBudget | None = None
    partial_prices: list[PartialPrice] = Field(default_factory=list)
    city_index: CityCostIndex | None = None
    comparison_reason: str


class CityMonthlyTotal(BaseModel):
    """One display-safe total, with provenance separate from internal price facts."""

    city: str | None = None
    origin: Literal["source", "ai_estimate", "unavailable"]
    lower: str | None = None
    upper: str | None = None
    currency: str | None = None
    source_id: str | None = None
    source_title: str | None = None
    source_url: str | None = None
    source_excerpt: str | None = None
    source_excerpt_zh_hant: str | None = None
    document_year: str | None = None
    note: str


def city_monthly_total(
    country: str, city: str | None, facts: list[SchoolFact], *, as_of: date,
    estimate_range: EstimateRange | None = None, estimate_basis: str | None = None,
) -> CityMonthlyTotal:
    key = city_identity_key(country, city or "") if city else None
    if not key:
        return CityMonthlyTotal(origin="unavailable", note="尚未核對校區城市。")
    city_facts = [fact for fact in facts if fact.school_id == key
                  and fact.source_type == "city_web" and fact.field == "living_cost"]
    housing_totals = [fact for fact in city_facts
                      if _RENT.search(f"{fact.value}\n{fact.excerpt}")
                      and not _EXCLUDES_RENT.search(f"{fact.value}\n{fact.excerpt}")]
    summary = summarize_school_costs(housing_totals, None, as_of)
    budget = summary.monthly_budget
    if budget:
        source = next((fact for fact in housing_totals if fact.source_id == budget.source_id), None)
        if source:
            return CityMonthlyTotal(
                city=city, origin="source", lower=budget.lower, upper=budget.upper,
                currency=budget.currency, source_id=budget.source_id,
                source_title=source.source_title, source_url=source.source_url,
                source_excerpt=source.excerpt, source_excerpt_zh_hant=source.excerpt_zh_hant,
                document_year=budget.document_year, note=budget.reason,
            )
    if "互相矛盾" in summary.comparison_reason:
        return CityMonthlyTotal(city=city, origin="unavailable", note=summary.comparison_reason)
    if (estimate_range and estimate_basis not in {None, "unknown"}
            and estimate_range.includes_housing is True
            and (estimate_range.period or "").casefold() in {"month", "monthly", "per month", "月", "每月"}
            and re.fullmatch(r"[A-Z]{3}", estimate_range.unit)):
        return CityMonthlyTotal(
            city=city, origin="ai_estimate",
            lower=f"{estimate_range.lower:g}", upper=f"{estimate_range.upper:g}",
            currency=estimate_range.unit,
            note="AI 推估，缺少可核對的城市每月總額來源。",
        )
    return CityMonthlyTotal(city=city, origin="unavailable", note="尚無可核對的城市每月總額。")


def summarize_school_costs(
    facts: list[SchoolFact], rates: ExchangeRateSnapshot | None, as_of: date,
    city_index: CityCostIndex | None = None,
) -> SchoolCostSummary:
    """Never combine different facts or infer a monthly budget from an index."""
    del rates  # Currency conversion belongs to the separate ranking calculation.
    reference: StudentMonthlyBudget | None = None
    partial: list[PartialPrice] = []
    comparable_budget: StudentMonthlyBudget | None = None
    observed_totals: set[tuple[str, str, str]] = set()
    for fact in facts:
        if fact.field != "living_cost" or fact.status == "conflict":
            continue
        text = f"{fact.value}\n{fact.excerpt}"
        parsed = parse_monthly_total(fact.value, fact.excerpt)
        if parsed is not None:
            covers_rent = bool(_RENT.search(text)) and not _EXCLUDES_RENT.search(text)
            end_year = year_end(fact.document_year)
            recent = end_year is not None and end_year >= as_of.year - 2
            comparable = covers_rent and recent and fact.status == "usable"
            if not covers_rent:
                reason = "總額未確認涵蓋房租，僅供參考。"
            elif end_year is None:
                reason = "找到完整總額，但年份未明，僅供參考。"
            elif not recent or fact.status == "stale":
                reason = "找到完整總額，但資料年度已過期，僅供參考。"
            else:
                reason = "已核對涵蓋房租的學生完整月預算。"
            budget = StudentMonthlyBudget(
                status="comparable" if comparable else "reference",
                lower=str(parsed.lower), upper=str(parsed.upper), currency=parsed.currency,
                source_id=fact.source_id, document_year=fact.document_year, reason=reason,
            )
            observed_totals.add((budget.currency, budget.lower, budget.upper))
            if comparable and comparable_budget is None:
                comparable_budget = budget
            if reference is None:
                reference = budget
            continue
        match = _PRICE.search(text) or _PRICE_AFTER.search(text)
        if not match:
            continue
        symbol = match.group("currency")
        currency = {"€": "EUR", "£": "GBP", "zł": "PLN", "C$": "CAD", "US$": "USD"}.get(
            symbol, symbol.upper()
        )
        if symbol == "$":
            currency = {"CAN": "CAD", "USA": "USD"}.get(fact.school_id.split(":", 1)[0], "")
            if not currency:
                continue
        if _EXCLUDES_RENT.search(text):
            item = "不含房租的生活費"
        elif _RENT.search(text):
            item = "住宿或房租"
        elif re.search(r"(?i)\b(?:food|meal|groceries)\b|餐費|伙食", text):
            item = "餐飲"
        elif re.search(r"(?i)\b(?:transport|transit)\b|交通", text):
            item = "交通"
        else:
            item = "未明確分類的價格"
        period = "月" if re.search(r"(?i)per\s+month|monthly|/\s*month|每月", text) else None
        partial.append(PartialPrice(
            fact_id=fact.id,
            amount=match.group("amount"), currency=currency, item=item,
            period=period, source_id=fact.source_id,
        ))
    if len(observed_totals) > 1:
        return SchoolCostSummary(
            monthly_budget=None, partial_prices=partial, city_index=city_index,
            comparison_reason="生活費總額來源互相矛盾，尚不能比較；請查看各來源原文。",
        )
    if comparable_budget is not None:
        reason = comparable_budget.reason
    elif reference is not None:
        reason = reference.reason
    elif partial:
        reason = (
            "已找到部分價格，但不含房租，不能作為完整月生活費或參與預算排名。"
            if any(price.item == "不含房租的生活費" for price in partial)
            else "已找到部分價格，但不足以確認完整學生月預算。"
        )
        if any(fact.status == "stale" and fact.id in {price.fact_id for price in partial} for fact in facts):
            reason += " 資料年度未明或已過期，僅供參考。"
    else:
        reason = "尚未找到可核對的生活費數字。"
    return SchoolCostSummary(
        monthly_budget=comparable_budget or reference, partial_prices=partial,
        city_index=city_index, comparison_reason=reason,
    )
