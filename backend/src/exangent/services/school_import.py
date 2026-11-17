"""Safe, metadata-only indexing of locally downloaded school PDFs."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from exangent.adapters.school_store import SchoolStore
from exangent.domain.school_identity import (
    ImportReport,
    SchoolMaterialIndex,
    country_code_for_label,
    make_school_identity,
    normalize_identity_name,
)

_STUDENT_EXPERIENCE_TERMS = (
    "心得", "經驗分享", "心得報告", "reflection", "testimonial", "student report",
    "experience report", "personal report", "exchange experience", "my exchange",
    "student sharing", "alumni story",
)
_GENERIC_SCHOOL_NAMES = {
    "other", "others", "other schools", "various schools", "multiple schools",
    "school information", "partner schools", "unknown", "unnamed", "未分類", "其他學校",
    "學校資料", "多校資料",
}
_ACADEMIC_YEAR_RANGE = re.compile(r"\b(20\d{2})\s*[-–—/]\s*(20\d{2}|\d{2})\b")
_ACADEMIC_SEASON_RANGE = re.compile(
    r"\b(20\d{2})\s*(?:fall|spring|summer|winter)\s*[-–—/]\s*"
    r"(20\d{2})\s*(?:fall|spring|summer|winter)\b",
    flags=re.IGNORECASE,
)
_LABELED_YEAR = re.compile(
    r"(?:academic year|school year|academic session|academic period|"
    r"ann[ée]e universitaire|ann[ée]e acad[ée]mique|學年度|學年|資料年份)"
    r"[^0-9]{0,20}(20\d{2})\b",
    flags=re.IGNORECASE,
)


def _year_from_text(text: str) -> str | None:
    season_match = _ACADEMIC_SEASON_RANGE.search(text)
    if season_match:
        start, finish = season_match.groups()
        return f"{start}-{finish}"
    range_match = _ACADEMIC_YEAR_RANGE.search(text)
    if range_match:
        start, end = range_match.groups()
        finish = end if len(end) == 4 else f"{start[:2]}{end}"
        return f"{start}-{finish}"
    labeled = _LABELED_YEAR.search(text)
    return labeled.group(1) if labeled else None


def _is_student_experience(path: Path) -> bool:
    value = normalize_identity_name(" ".join(path.parts))
    return any(normalize_identity_name(term) in value for term in _STUDENT_EXPERIENCE_TERMS)


def _aliases_for(aliases: dict, country: str, school: str) -> list[str]:
    country_map = None
    for label, mapping in aliases.items():
        if normalize_identity_name(label) == normalize_identity_name(country):
            country_map = mapping
            break
        if country_code_for_label(label) == country_code_for_label(country):
            country_map = mapping
            break
    if not isinstance(country_map, dict):
        return []
    for label, values in country_map.items():
        if normalize_identity_name(label) == normalize_identity_name(school):
            return [str(value) for value in values if isinstance(value, str) and value.strip()]
    return []


def _index_item(
    root_key: str,
    relative_path: Path,
    *,
    status: str,
    message: str | None = None,
    country: str | None = None,
    school_name: str | None = None,
    source_type: str = "unknown",
    sha256: str | None = None,
    page_count: int | None = None,
    data_year: str | None = None,
    aliases: list[str] | None = None,
    country_code: str | None = None,
    identity_key: str | None = None,
) -> SchoolMaterialIndex:
    return SchoolMaterialIndex(
        root_key=root_key,
        relative_path=relative_path.as_posix(),
        country=country,
        country_code=country_code,
        school_name=school_name,
        aliases=aliases or [],
        identity_key=identity_key,
        source_type=source_type,
        sha256=sha256,
        page_count=page_count,
        page_numbers=list(range(1, page_count + 1)) if page_count else [],
        data_year=data_year,
        status=status,
        message=message,
    )


def scan_material_root(
    root: Path,
    school_store: SchoolStore,
    *,
    aliases: dict | None = None,
) -> ImportReport:
    """Index all country/school folders without copying or publishing PDFs."""
    requested_root = Path(root).expanduser()
    try:
        resolved_root = requested_root.resolve(strict=True)
    except OSError as exc:
        raise ValueError("material root does not exist") from exc
    if not resolved_root.is_dir():
        raise ValueError("material root must be a directory")
    root_key = hashlib.sha256(str(resolved_root).encode("utf-8")).hexdigest()
    school_store.register_root(root_key, resolved_root)
    alias_map = aliases or {}
    items: list[SchoolMaterialIndex] = []

    for directory, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        current = Path(directory)
        kept_dirs = []
        for dirname in sorted(dirnames):
            path = current / dirname
            if not path.is_symlink():
                kept_dirs.append(dirname)
                continue
            target = path.resolve(strict=False)
            try:
                target.relative_to(resolved_root)
            except ValueError:
                status = "symlink_escape"
                reason = "Directory symlink points outside the selected import root."
            else:
                status = "symlink_skipped"
                reason = "Directory symlinks are skipped to avoid duplicate or indirect imports."
            items.append(_index_item(root_key, path.relative_to(resolved_root), status=status, message=reason))
        dirnames[:] = kept_dirs

        for filename in sorted(filenames):
            path = current / filename
            relative_path = path.relative_to(resolved_root)
            if path.is_symlink():
                target = path.resolve(strict=False)
                try:
                    target.relative_to(resolved_root)
                except ValueError:
                    status = "symlink_escape"
                    reason = "File symlink points outside the selected import root."
                else:
                    status = "symlink_skipped"
                    reason = "File symlinks are skipped to avoid indirect imports."
                items.append(_index_item(root_key, relative_path, status=status, message=reason))
                continue
            if path.suffix.casefold() != ".pdf":
                items.append(
                    _index_item(root_key, relative_path, status="unsupported_file", message="Only PDFs are indexed.")
                )
                continue

            parts = relative_path.parts
            country = parts[0] if len(parts) >= 1 else None
            school_name = parts[1] if len(parts) >= 3 else None
            country_code = country_code_for_label(country or "")
            raw_digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if country is None or school_name is None:
                items.append(
                    _index_item(
                        root_key, relative_path, status="unmatched_school",
                        message="Expected a country/school/PDF folder path.", country=country,
                        sha256=raw_digest,
                    )
                )
                continue
            if country_code is None:
                items.append(
                    _index_item(
                        root_key, relative_path, status="unresolved_country",
                        message="Top-level folder is not a recognized country name or ISO alpha-3 code.",
                        country=country, school_name=school_name, sha256=raw_digest,
                    )
                )
                continue
            if normalize_identity_name(school_name) in {
                normalize_identity_name(name) for name in _GENERIC_SCHOOL_NAMES
            }:
                items.append(
                    _index_item(
                        root_key, relative_path, status="unmatched_school",
                        message="Folder name does not identify one school.", country=country,
                        country_code=country_code, school_name=school_name, sha256=raw_digest,
                    )
                )
                continue

            identity = make_school_identity(
                country, school_name, _aliases_for(alias_map, country, school_name)
            )
            source_type = "student_experience" if _is_student_experience(relative_path) else "school_material"
            try:
                reader = PdfReader(path, strict=True)
                if reader.is_encrypted:
                    raise ValueError("encrypted PDFs are not readable")
                page_count = len(reader.pages)
                if page_count < 1:
                    raise ValueError("PDF has no pages")
                if source_type == "student_experience":
                    status = "excluded_student_experience"
                    year = None
                    message = "Personal/student experience material is excluded from school facts."
                else:
                    text = "\n".join(page.extract_text() or "" for page in reader.pages)
                    status = "indexed"
                    year = _year_from_text(text)
                    message = None
            except (OSError, ValueError, PdfReadError) as exc:
                status = "corrupt_pdf"
                page_count = None
                year = None
                message = f"PDF could not be read: {type(exc).__name__}."
            items.append(
                _index_item(
                    root_key,
                    relative_path,
                    status=status,
                    message=message,
                    country=country,
                    country_code=identity.country_code,
                    school_name=school_name,
                    aliases=identity.aliases,
                    identity_key=identity.identity_key,
                    source_type=source_type,
                    sha256=raw_digest,
                    page_count=page_count,
                    data_year=year,
                )
            )

    items.sort(key=lambda item: item.relative_path)
    school_store.replace_root_materials(root_key, items)
    return ImportReport(root=str(resolved_root), items=items)
