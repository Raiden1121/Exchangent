"""Fetch and parse dated ECB and Bank of Taiwan reference rates."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

from exangent.domain.living_cost import (
    BANK_RATE_PAGE_URL,
    ECB_DAILY_XML_URL,
    ExchangeRateSnapshot,
)

_TAIPEI = ZoneInfo("Asia/Taipei")
_TIMESTAMP_PATTERNS = (
    re.compile(r"牌價最新掛牌時間\s*[:：]\s*(\d{4})/(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})"),
    re.compile(r"(?:資料時間|更新時間|Updated)\s*[:：]?\s*(\d{4})[-/](\d{1,2})[-/](\d{1,2})\s+(\d{1,2}):(\d{2})", re.IGNORECASE),
)
_CURRENCY_CODE = re.compile(r"\b([A-Z]{3})\b")


def parse_ecb_xml(document: str | bytes) -> tuple[date, dict[str, Decimal]]:
    """Return the ECB observation date and EUR-base currency units."""
    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError as exc:
        raise ValueError("ECB response is not valid XML") from exc

    observed_at: date | None = None
    rates: dict[str, Decimal] = {}
    for element in root.iter():
        if element.attrib.get("time"):
            try:
                observed_at = date.fromisoformat(element.attrib["time"])
            except ValueError as exc:
                raise ValueError("ECB response contains an invalid observation date") from exc
        currency = element.attrib.get("currency")
        raw_rate = element.attrib.get("rate")
        if currency and raw_rate:
            parsed = _positive_decimal(raw_rate)
            if parsed is not None:
                rates[currency.upper()] = parsed

    if observed_at is None or not rates:
        raise ValueError("ECB response is missing its date or currency rates")
    return observed_at, rates


def parse_bank_rate_page(document: str) -> tuple[datetime, dict[str, Decimal]]:
    """Read the dated spot-selling column by its semantic table headers."""
    soup = BeautifulSoup(document, "html.parser")
    page_text = " ".join(soup.stripped_strings)
    observed_at = _parse_bank_timestamp(page_text)
    if observed_at is None:
        raise ValueError("Bank of Taiwan page is missing its posted quote timestamp")

    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        header_rows = [index for index, row in enumerate(rows) if row.find("th")]
        if not header_rows:
            continue
        header_end = max(header_rows)
        grid = _expand_table_rows(rows[: header_end + 1])
        if not grid:
            continue
        width = max(map(len, grid))
        header_labels = [
            " ".join(
                dict.fromkeys(
                    label
                    for row in grid
                    for label in ([row[column]] if column < len(row) else [])
                    if label
                )
            )
            for column in range(width)
        ]
        sell_column = next(
            (
                column
                for column, label in enumerate(header_labels)
                if ("即期" in label and "賣出" in label)
                or ("spot" in label.lower() and "sell" in label.lower())
            ),
            None,
        )
        if sell_column is None:
            continue

        result: dict[str, Decimal] = {}
        for row in rows[header_end + 1 :]:
            cells = row.find_all(["td", "th"], recursive=False)
            if not cells:
                continue
            values = [" ".join(cell.stripped_strings) for cell in cells]
            row_grid = _expand_table_rows([row])
            expanded = row_grid[0] if row_grid else values
            if sell_column >= len(expanded):
                continue
            currency = _currency_code(" ".join(values[: min(3, len(values))]))
            amount = _positive_decimal(expanded[sell_column])
            if currency and amount is not None:
                result[currency] = amount
        if result:
            return observed_at, result

    raise ValueError("Bank of Taiwan page has no readable spot-selling rates")


class ExchangeRateProvider:
    """Fetch the two official reference sources; tests inject fixed responses."""

    def __init__(
        self,
        fetch_text: Callable[[str], str] | None = None,
        *,
        timeout_seconds: float = 8.0,
    ) -> None:
        self.fetch_text = fetch_text or self._fetch_text
        self.timeout_seconds = timeout_seconds

    def fetch_snapshot(self) -> ExchangeRateSnapshot:
        ecb_document = self.fetch_text(ECB_DAILY_XML_URL)
        bank_document = self.fetch_text(BANK_RATE_PAGE_URL)
        ecb_date, ecb_rates = parse_ecb_xml(ecb_document)
        bank_date, bank_rates = parse_bank_rate_page(bank_document)
        return ExchangeRateSnapshot(
            ecb_observed_at=ecb_date,
            ecb_eur_rates=ecb_rates,
            ecb_source_url=ECB_DAILY_XML_URL,
            bank_observed_at=bank_date,
            bank_spot_sell_twd_per_unit=bank_rates,
            bank_source_url=BANK_RATE_PAGE_URL,
        )

    def _fetch_text(self, url: str) -> str:
        response = httpx.get(url, timeout=self.timeout_seconds, follow_redirects=False)
        response.raise_for_status()
        return response.text


def _parse_bank_timestamp(text: str) -> datetime | None:
    for pattern in _TIMESTAMP_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        year, month, day, hour, minute = map(int, match.groups())
        try:
            return datetime(year, month, day, hour, minute, tzinfo=_TAIPEI)
        except ValueError as exc:
            raise ValueError("Bank of Taiwan page contains an invalid quote timestamp") from exc
    return None


def _expand_table_rows(rows) -> list[list[str]]:
    """Expand rowspan/colspan into a cell grid while retaining header labels."""
    grid: list[list[str]] = []
    pending: dict[int, tuple[str, int]] = {}
    for row_index, row in enumerate(rows):
        values: list[str] = []
        column = 0
        for cell in row.find_all(["th", "td"], recursive=False):
            while column in pending and pending[column][1] > row_index:
                value, _end = pending[column]
                values.append(value)
                column += 1
            text = " ".join(cell.stripped_strings)
            colspan = max(1, int(cell.get("colspan", 1)))
            rowspan = max(1, int(cell.get("rowspan", 1)))
            for offset in range(colspan):
                values.append(text)
                if rowspan > 1:
                    pending[column + offset] = (text, row_index + rowspan)
            column += colspan
        while column in pending and pending[column][1] > row_index:
            value, _end = pending[column]
            values.append(value)
            column += 1
        grid.append(values)
    return grid


def _currency_code(text: str) -> str | None:
    match = _CURRENCY_CODE.search(text)
    return match.group(1) if match else None


def _positive_decimal(value: str | Decimal) -> Decimal | None:
    try:
        parsed = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() and parsed > 0 else None
