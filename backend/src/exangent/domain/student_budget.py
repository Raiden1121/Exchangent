"""Conservative parsing of a sourced, complete student monthly living budget."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class MonthlyBudgetRange:
    lower: Decimal
    upper: Decimal
    currency: str


_CURRENCIES = "EUR|USD|GBP|JPY|TWD|CAD|AUD|CHF|CNY|KRW|SGD|SEK|NOK|DKK|CZK|PLN|HUF|HKD"
_AMOUNT = r"\d+(?:,\d{3})*(?:\.\d+)?"
_SEPARATOR = r"\s*(?:[-–—~]|\bto\b)\s*"
_PREFIX = re.compile(rf"(?P<currency>\b(?:{_CURRENCIES})\b|€|£)\s*(?P<lower>{_AMOUNT})(?:{_SEPARATOR}(?P<upper>{_AMOUNT}))?", re.IGNORECASE)
_SUFFIX = re.compile(rf"(?P<lower>{_AMOUNT})(?:{_SEPARATOR}(?P<upper>{_AMOUNT}))?\s*(?P<currency>\b(?:{_CURRENCIES})\b|€|£)", re.IGNORECASE)
_TOTAL = re.compile(
    r"(?i)\b(?:living\s+(?:costs?|expenses?)|student\s+(?:budget|expenses?)|monthly\s+(?:budget|costs?|expenses?)|cost\s+of\s+living)\b|生活費|生活開銷|每月預算"
)
_MONTH = re.compile(r"(?i)\b(?:per\s+month|monthly|a\s+month)\b|/\s*month|每月|月費")


def parse_monthly_total(value: str, excerpt: str) -> MonthlyBudgetRange | None:
    """Reject rent/fees and ambiguous amounts before comparing a monthly budget."""
    normalized = value.replace("\u00a0", " ")
    source = excerpt.replace("\u00a0", " ")
    if re.search(r"(?i)without\s+rent|excluding\s+rent|不含房租|未含房租", source):
        return None
    total_lines = re.findall(
        r"(?im)(?:^|[\s;])(?:total|總計|合計)\s*[:：]\s*([^;\n]+)", source,
    )
    if len(total_lines) == 1 and _MONTH.search(source):
        line_matches = list(_PREFIX.finditer(total_lines[0])) or list(_SUFFIX.finditer(total_lines[0]))
        all_matches = list(_PREFIX.finditer(source)) or list(_SUFFIX.finditer(source))
        if len(line_matches) == 1 and len({
            match.group("currency").casefold() for match in all_matches
        }) == 1:
            match = line_matches[0]
            try:
                lower = Decimal(match.group("lower").replace(",", ""))
                upper = Decimal((match.group("upper") or match.group("lower")).replace(",", ""))
            except InvalidOperation:
                return None
            if lower >= 0 and upper >= lower:
                currency = {"€": "EUR", "£": "GBP"}.get(
                    match.group("currency"), match.group("currency").upper()
                )
                # The extracted value may be the entire table or the total cell.
                if len(list(_PREFIX.finditer(normalized)) or list(_SUFFIX.finditer(normalized))) > 1 or (
                    str(match.group("lower")) in normalized
                ):
                    return MonthlyBudgetRange(lower=lower, upper=upper, currency=currency)
    matches = list(_PREFIX.finditer(normalized)) or list(_SUFFIX.finditer(normalized))
    if len(matches) != 1:
        return None
    match = matches[0]
    currency = {"€": "EUR", "£": "GBP"}.get(match.group("currency"), match.group("currency").upper())
    try:
        lower = Decimal(match.group("lower").replace(",", ""))
        upper = Decimal((match.group("upper") or match.group("lower")).replace(",", ""))
    except InvalidOperation:
        return None
    if lower < 0 or upper < lower:
        return None
    for clause in re.split(r"\.(?!\d)|[!?。；;]", excerpt.replace("\u00a0", " ")):
        if (not _TOTAL.search(clause) or not _MONTH.search(clause)
                or re.search(r"(?i)\btuition\b|學費", clause)):
            continue
        source_matches = list(_PREFIX.finditer(clause)) or list(_SUFFIX.finditer(clause))
        if len(source_matches) != 1:
            continue
        source_match = source_matches[0]
        source_currency = {"€": "EUR", "£": "GBP"}.get(
            source_match.group("currency"), source_match.group("currency").upper()
        )
        source_lower = Decimal(source_match.group("lower").replace(",", ""))
        source_upper = Decimal(
            (source_match.group("upper") or source_match.group("lower")).replace(",", "")
        )
        if (currency, lower, upper) == (source_currency, source_lower, source_upper):
            return MonthlyBudgetRange(lower=lower, upper=upper, currency=currency)
    return None
