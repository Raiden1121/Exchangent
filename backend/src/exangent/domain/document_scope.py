"""Distinguish partner-school catalogs from home-wide rule documents."""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

_CATALOG_TITLE = re.compile(
    r"school[\s_-]*list|partner.{0,16}(?:list|quota)|(?:姐妹校|姊妹校|交換校).{0,12}(?:名額|清單|列表)",
    re.IGNORECASE,
)


def is_school_catalog(
    candidates: Iterable[Mapping[str, Any] | Any],
    *,
    filename: str = "",
    extracted_text: str = "",
) -> bool:
    """A multi-school country/name table is a candidate list, not a global rule source.

    Small mixed documents can contain a school table and home rules. A catalog
    title or a large number of schools is needed to classify the whole document.
    """
    identified = 0
    for candidate in candidates:
        if isinstance(candidate, Mapping):
            name = candidate.get("name", "")
            country = candidate.get("country", "")
        else:
            name = getattr(candidate, "name", "")
            country = getattr(candidate, "country", "")
        if str(name).strip() and str(country).strip():
            identified += 1
    return identified >= 2 and (
        identified >= 40
        or bool(_CATALOG_TITLE.search(filename))
        or bool(_CATALOG_TITLE.search(extracted_text[:240]))
    )


def is_candidate_row_requirement(
    requirement: Mapping[str, Any] | Any,
    candidates: Iterable[Mapping[str, Any] | Any],
) -> bool:
    """Find a quoted clause inside an actual school row, ignoring PDF spacing."""
    if isinstance(requirement, Mapping):
        evidence = requirement.get("evidence", {})
        excerpt = evidence.get("excerpt", "") if isinstance(evidence, Mapping) else ""
    else:
        excerpt = getattr(getattr(requirement, "evidence", None), "excerpt", "")
    normalized_quote = _normalized_text(str(excerpt))
    if len(normalized_quote) < 8:
        return False
    for candidate in candidates:
        raw_cells = candidate.get("raw_cells", {}) if isinstance(candidate, Mapping) else getattr(candidate, "raw_cells", {})
        for cell in raw_cells.values():
            normalized_cell = _normalized_text(str(cell))
            if normalized_quote in normalized_cell or (
                len(normalized_cell) >= 20 and normalized_cell in normalized_quote
            ):
                return True
    return False


def _normalized_text(value: str) -> str:
    return re.sub(r"[^\w]+", "", unicodedata.normalize("NFKC", value)).casefold()
