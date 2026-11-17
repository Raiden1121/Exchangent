"""Conservative document and table roles for the upload review workflow."""

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

DocumentRole = Literal["home_rules", "school_catalog", "school_material", "other"]
TableRole = Literal["school_catalog", "non_catalog", "uncertain"]


@dataclass(frozen=True)
class DocumentClassification:
    document_type: DocumentRole
    reason: str
    table_roles: list[TableRole]


def _label(text: str) -> str:
    return re.sub(r"[^\w\u3400-\u9fff]", "", unicodedata.normalize("NFKC", text).casefold())


def _value(item: object, key: str, default=None):
    if isinstance(item, Mapping):
        camel = key.split("_")[0] + "".join(part.title() for part in key.split("_")[1:])
        return item.get(key, item.get(camel, default))
    return getattr(item, key, default)


def _table_role(table) -> TableRole:
    rows: dict[int, list[str]] = {}
    cells = _value(table, "cells", []) or []
    for cell in cells:
        rows.setdefault(int(_value(cell, "row_index", 0)), []).append(str(_value(cell, "content", "") or ""))
    if not rows:
        return "non_catalog"
    first = min(rows)
    header = [_label(value) for value in rows[first]]
    name_columns = sum(
        any(token in value for token in ("學校", "学校", "校名", "university", "partneruniversity"))
        for value in header
    )
    country_columns = sum(any(token in value for token in ("國家", "国家", "country")) for value in header)
    has_school_value = any(
        int(_value(cell, "row_index", 0)) != first and bool(str(_value(cell, "content", "") or "").strip())
        for cell in cells
    )
    has_page = bool(_value(table, "page_numbers") or _value(table, "bounding_regions")) or any(
        _value(cell, "page_numbers") or _value(cell, "bounding_regions")
        for cell in cells if int(_value(cell, "row_index", 0)) != first
    )
    if name_columns and (not country_columns or not has_page):
        return "uncertain"
    if name_columns and country_columns and has_school_value and has_page:
        return "school_catalog"
    return "non_catalog"


def classify_document(
    analysis: object, filename: str
) -> DocumentClassification:
    table_roles: list[TableRole] = [_table_role(table) for table in (_value(analysis, "tables", []) or [])]
    normalized_name = _label(filename)
    normalized_text = _label(str(_value(analysis, "markdown_content") or _value(analysis, "content", ""))[:4000])
    if any(token in normalized_name for token in ("notice", "簡章", "甄選", "rules", "regulation")):
        role = "home_rules"
        reason = "文件名稱顯示為本校甄選規則；其中的學校表格仍單獨辨識"
    elif "school_catalog" in table_roles:
        role: DocumentRole = "school_catalog"
        reason = "辨識到含校名、國家與來源頁碼的學校表格"
    elif any(
        token in normalized_text for token in ("申請資格", "甄選資格", "甄選簡章")
    ):
        role = "home_rules"
        reason = "文件名稱或內容顯示為本校甄選規則；未辨識到可選校表格"
    elif any(token in normalized_name for token in ("factsheet", "schoolinfo", "學校資料")):
        role = "school_material"
        reason = "文件名稱顯示為學校資料；須對應已確認的學校"
    else:
        role = "other"
        reason = "未辨識到可選校表格或本校甄選規則，請人工分類"
    return DocumentClassification(role, reason, table_roles)
