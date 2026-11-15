"""Offline Natural Earth country-border signals for soft travel preferences."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from exangent.domain.models import GeoSignal

DATASET_NAME = "Natural Earth Admin 0 Countries 1:50m"
DATASET_VERSION = "5.1.1"
SOURCE_URL = "https://www.naturalearthdata.com/downloads/50m-cultural-vectors/"
SOURCE_ARCHIVE_URL = (
    "https://naciscdn.org/naturalearth/50m/cultural/ne_50m_admin_0_countries.zip"
)
SOURCE_SHA256 = "5fed433373581fa648920435f937d95f2d3c0200e067409c6478dcdf1b853139"
_DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "country_adjacency.json"


def _load_reference() -> dict[str, Any]:
    try:
        value = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _canonical_payload(reference: dict[str, Any]) -> dict[str, Any]:
    return {
        "countries": reference.get("countries"),
        "ambiguous_country_reasons": reference.get("ambiguous_country_reasons"),
        "policy": reference.get("policy"),
    }


def _reference_problem(reference: dict[str, Any]) -> str | None:
    metadata = reference.get("metadata")
    if not isinstance(metadata, dict):
        return "The pinned geography source metadata is unavailable."
    if metadata.get("dataset_version") != DATASET_VERSION:
        return "The pinned geography source version is missing or changed."
    if metadata.get("dataset_name") != DATASET_NAME:
        return "The pinned geography source name is missing or changed."
    if metadata.get("source_sha256") != SOURCE_SHA256:
        return "The pinned geography source checksum is missing or changed."
    if (
        metadata.get("source_url") != SOURCE_URL
        or metadata.get("source_archive_url") != SOURCE_ARCHIVE_URL
    ):
        return "The pinned geography source URL is missing or changed."
    countries = reference.get("countries")
    ambiguous = reference.get("ambiguous_country_reasons")
    policy = reference.get("policy")
    if (
        not isinstance(countries, dict)
        or not isinstance(ambiguous, dict)
        or not isinstance(policy, dict)
    ):
        return "The pinned geography reference is incomplete."
    try:
        payload = json.dumps(
            _canonical_payload(reference),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError):
        return "The pinned geography reference is malformed."
    if hashlib.sha256(payload).hexdigest() != metadata.get("reference_sha256"):
        return "The pinned geography reference checksum is invalid."
    return None


def _base_signal(
    status: str,
    *,
    country_code: str | None = None,
    country_name: str | None = None,
    adjacent_country_codes: list[str] | None = None,
    adjacent_country_names: list[str] | None = None,
    reason: str | None = None,
) -> GeoSignal:
    return GeoSignal(
        status=status,
        country_code=country_code,
        country_name=country_name,
        adjacent_country_codes=adjacent_country_codes or [],
        adjacent_country_names=adjacent_country_names or [],
        dataset_name=DATASET_NAME,
        dataset_version=DATASET_VERSION,
        source_url=SOURCE_URL,
        source_archive_url=SOURCE_ARCHIVE_URL,
        source_sha256=SOURCE_SHA256,
        reason=reason,
    )


def neighboring_countries(host_country_code: str) -> GeoSignal:
    """Return known land-border neighbors, or unknown when identity is ambiguous.

    Codes are Natural Earth enhanced ISO alpha-3 values. This function performs
    only a local lookup and cannot establish routes, visas, costs, or access.
    """
    reference = _load_reference()
    problem = _reference_problem(reference)
    if problem:
        return _base_signal("unknown", reason=problem)

    if not isinstance(host_country_code, str):
        return _base_signal(
            "unknown", reason="A three-letter country code is required."
        )
    code = host_country_code.strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", code):
        return _base_signal(
            "unknown", reason="A three-letter country code is required."
        )
    countries: dict[str, dict[str, Any]] = reference["countries"]
    country = countries.get(code)
    if not isinstance(country, dict):
        return _base_signal(
            "unknown",
            country_code=code,
            reason="The country code is not resolved in the pinned Natural Earth reference.",
        )

    ambiguous: dict[str, list[str]] = reference["ambiguous_country_reasons"]
    if code in ambiguous:
        return _base_signal(
            "unknown",
            country_code=code,
            country_name=country.get("name")
            if isinstance(country.get("name"), str)
            else None,
            reason="The source marks this country or one of its borders as ambiguous.",
        )

    neighbors = country.get("adjacent_country_codes")
    if not isinstance(neighbors, list) or any(
        not isinstance(neighbor, str) or not re.fullmatch(r"[A-Z]{3}", neighbor)
        for neighbor in neighbors
    ):
        return _base_signal(
            "unknown",
            country_code=code,
            country_name=country.get("name")
            if isinstance(country.get("name"), str)
            else None,
            reason="The pinned geography reference has an unresolved adjacency entry.",
        )
    unique_neighbors = sorted(set(neighbors))
    if code in unique_neighbors or any(
        neighbor not in countries for neighbor in unique_neighbors
    ):
        return _base_signal(
            "unknown",
            country_code=code,
            country_name=country.get("name")
            if isinstance(country.get("name"), str)
            else None,
            reason="The pinned geography reference has an unresolved country identity.",
        )
    if any(neighbor in ambiguous for neighbor in unique_neighbors):
        return _base_signal(
            "unknown",
            country_code=code,
            country_name=country.get("name")
            if isinstance(country.get("name"), str)
            else None,
            reason="A neighboring border classification is ambiguous in the source.",
        )
    adjacent_names = [
        str(countries[neighbor].get("name") or neighbor)
        for neighbor in unique_neighbors
    ]
    return _base_signal(
        "known",
        country_code=code,
        country_name=str(country.get("name") or code),
        adjacent_country_codes=unique_neighbors,
        adjacent_country_names=adjacent_names,
    )


def resolve_country_code(country_name_or_code: str) -> str | None:
    """Resolve an exact pinned ISO alpha-3 code or unambiguous source name."""
    if not isinstance(country_name_or_code, str) or not country_name_or_code.strip():
        return None
    reference = _load_reference()
    if _reference_problem(reference):
        return None
    countries: dict[str, dict[str, Any]] = reference["countries"]
    query = country_name_or_code.strip()
    code = query.upper()
    if re.fullmatch(r"[A-Z]{3}", code) and code in countries:
        return code

    normalized = " ".join(query.casefold().split())
    matches = {
        country_code
        for country_code, record in countries.items()
        if isinstance(record, dict)
        and isinstance(record.get("names"), list)
        and any(
            isinstance(name, str) and " ".join(name.casefold().split()) == normalized
            for name in record["names"]
        )
    }
    return next(iter(matches)) if len(matches) == 1 else None
