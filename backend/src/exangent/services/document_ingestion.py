"""Local PDF upload validation performed before any cloud analysis."""

import hashlib
import math
import re
import unicodedata
from dataclasses import dataclass
from io import BytesIO
from typing import Any
from urllib.parse import urlsplit

from pypdf import PdfReader

from exangent.adapters.azure import openai_client
from exangent.adapters.azure.document_intelligence import (
    AnalyzedDocument,
    as_analyzed_document,
)
from exangent.domain.language import exam_restrictions_supported
from exangent.domain.models import (
    Candidate,
    Evidence,
    Requirement,
    RequirementDraft,
    RequirementDraftBatch,
)
from exangent.domain.source_trust import classify_candidate_link

MAX_PDF_SIZE_BYTES = 10 * 1024 * 1024
MAX_SESSION_PAGES = 50
PDF_HEADER_SEARCH_BYTES = 1024


class PdfValidationError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 422):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class RuleDraftingError(RuntimeError):
    pass


@dataclass(frozen=True)
class PdfInfo:
    filename: str
    page_count: int


def _sanitize_filename(filename: str) -> str:
    leaf = filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    safe_name = "".join(character for character in leaf if character.isprintable()).strip()
    if not safe_name or safe_name in {".", ".."} or not safe_name.lower().endswith(".pdf"):
        raise PdfValidationError("invalid_filename", "Upload must have a PDF filename.")
    return safe_name


def validate_pdf(content: bytes, filename: str, existing_pages: int) -> PdfInfo:
    """Validate file bounds, PDF structure, filename and session page budget."""
    safe_name = _sanitize_filename(filename)
    if len(content) > MAX_PDF_SIZE_BYTES:
        raise PdfValidationError(
            "file_too_large",
            "Each PDF must be 10 MiB or smaller.",
            status_code=413,
        )
    if b"%PDF-" not in content[:PDF_HEADER_SEARCH_BYTES]:
        raise PdfValidationError("invalid_pdf", "The uploaded file is not a valid PDF.")
    if b"%%EOF" not in content[-PDF_HEADER_SEARCH_BYTES:]:
        raise PdfValidationError("invalid_pdf", "The uploaded PDF is incomplete or truncated.")

    try:
        reader = PdfReader(BytesIO(content), strict=True)
        if reader.is_encrypted:
            raise PdfValidationError("invalid_pdf", "Encrypted PDFs are not supported.")
        page_count = len(reader.pages)
    except PdfValidationError:
        raise
    except Exception as exc:
        raise PdfValidationError("invalid_pdf", "The uploaded file is not a valid PDF.") from exc

    if page_count < 1:
        raise PdfValidationError("invalid_pdf", "The PDF must contain at least one page.")
    if existing_pages + page_count > MAX_SESSION_PAGES:
        raise PdfValidationError(
            "page_limit_exceeded",
            "PDFs in one session may contain at most 50 pages in total.",
            status_code=413,
        )
    return PdfInfo(filename=safe_name, page_count=page_count)


def _unparsed_requirement(draft: RequirementDraft, evidence: Evidence) -> Requirement:
    return Requirement(
        side="home",
        field="unparsed",
        operator="unparsed",
        value=draft.quote,
        evidence=evidence,
        mandatory=draft.mandatory,
    )


def _requirement_from_draft(draft: RequirementDraft, evidence: Evidence) -> Requirement:
    if draft.field == "unparsed" or draft.operator == "unparsed":
        return _unparsed_requirement(draft, evidence)

    value: Any
    if draft.field == "grade" and draft.operator == "gte":
        if (
            draft.minimum is None
            or draft.minimum < 0
            or not draft.scale.strip()
            or not math.isfinite(draft.minimum)
        ):
            return _unparsed_requirement(draft, evidence)
        value = {"minimum": draft.minimum, "scale": draft.scale.strip()}
    elif draft.field == "year" and draft.operator == "gte":
        if (
            draft.minimum is None
            or draft.minimum < 0
            or not math.isfinite(draft.minimum)
            or not draft.minimum.is_integer()
        ):
            return _unparsed_requirement(draft, evidence)
        value = int(draft.minimum)
    elif draft.field == "language" and draft.operator == "gte":
        if (
            draft.score is None
            or draft.score < 0
            or not draft.exam.strip()
            or not math.isfinite(draft.score)
        ):
            return _unparsed_requirement(draft, evidence)
        sections = {}
        for section in draft.sections:
            if (
                not section.name.strip()
                or section.minimum < 0
                or not math.isfinite(section.minimum)
            ):
                return _unparsed_requirement(draft, evidence)
            if section.name in sections:
                return _unparsed_requirement(draft, evidence)
            sections[section.name] = section.minimum
        value = {
            "exam": draft.exam.strip(),
            "score": draft.score,
            "sections": sections,
        }
    elif draft.field in {"major", "nationality", "term", "degree"}:
        alternatives = [item.strip() for item in draft.alternatives if item.strip()]
        if draft.operator == "eq" and len(alternatives) == 1:
            value = alternatives[0]
        elif draft.operator in {"in", "not_in"} and alternatives:
            value = alternatives
        else:
            return _unparsed_requirement(draft, evidence)
    else:
        return _unparsed_requirement(draft, evidence)

    return Requirement(
        side="home",
        field=draft.field,
        operator=draft.operator,
        value=value,
        evidence=evidence,
        mandatory=draft.mandatory,
    )


def _numeric_values(text: str) -> set[float]:
    return {float(value) for value in re.findall(r"(?<![\w.])\d+(?:\.\d+)?", text)}


def _contains_value(text: str, value: str) -> bool:
    normalized_text = re.sub(r"\s+", " ", text).casefold()
    normalized_value = re.sub(r"\s+", " ", value).strip().casefold()
    return bool(normalized_value) and normalized_value in normalized_text


def requirement_value_is_supported(requirement: Requirement, source_excerpt: str) -> bool:
    """Check that a typed value is present in the exact evidence quoted for it."""
    if requirement.field == "unparsed":
        return requirement.operator == "unparsed" and requirement.value == requirement.evidence.excerpt
    if requirement.operator == "unparsed":
        return False

    numbers = _numeric_values(source_excerpt)
    if requirement.field == "grade" and requirement.operator == "gte":
        value = requirement.value
        if not isinstance(value, dict) or not isinstance(value.get("scale"), str):
            return False
        try:
            minimum = float(value["minimum"])
            scale = float(value["scale"])
        except (KeyError, TypeError, ValueError):
            return False
        return minimum in numbers and scale in numbers
    if requirement.field == "language" and requirement.operator == "gte":
        value = requirement.value
        if isinstance(value, dict) and str(value.get("framework", "")).casefold() == "cefr":
            language = str(value.get("language", "")).strip()
            level = str(value.get("minimum_level", "")).strip()
            accepted = value.get("accepted_exams")
            excluded = value.get("excluded_exams")
            if not language or not level or not _contains_value(source_excerpt, language) or not _contains_value(source_excerpt, level):
                return False
            if any(entry is not None and (not isinstance(entry, list) or not entry) for entry in (accepted, excluded)):
                return False
            if not all(isinstance(name, str) and name.strip() for name in (accepted or []) + (excluded or [])):
                return False
            return exam_restrictions_supported(source_excerpt, accepted, excluded)
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("exam"), str)
            or not isinstance(value.get("sections", {}), dict)
        ):
            return False
        sections = value.get("sections") or {}
        try:
            thresholds = [float(value["score"])] + [
                float(score) for score in sections.values()
            ]
        except (KeyError, TypeError, ValueError):
            return False
        return _contains_value(source_excerpt, value["exam"]) and all(
            threshold in numbers for threshold in thresholds
        ) and all(
            isinstance(name, str) and _contains_value(source_excerpt, name)
            for name in sections
        )
    if requirement.field == "year" and requirement.operator == "gte":
        try:
            return float(requirement.value) in numbers
        except (TypeError, ValueError):
            return False
    if requirement.field in {"major", "nationality", "term", "degree"}:
        if requirement.operator == "eq" and isinstance(requirement.value, str):
            values = [requirement.value]
        elif requirement.operator in {"in", "not_in"} and isinstance(requirement.value, list):
            values = requirement.value
        else:
            return False
        return bool(values) and all(
            isinstance(value, str) and _contains_value(source_excerpt, value)
            for value in values
        )
    return False


_ADMINISTRATIVE_CLAUSE = re.compile(
    r"(?:導師|指導教授|系所主管).{0,16}(?:同意|簽章|簽名)"
    r"|(?:繳交|繳件|提交|送交|上傳|檢附).{0,40}(?:申請|表單|文件|資料|證明)"
    r"|(?:申請|繳件).{0,16}(?:期限|截止)"
    r"|(?:advisor|supervisor).{0,24}(?:approval|signature)"
    r"|submit.{0,40}(?:application|document|form)",
    re.IGNORECASE,
)


def auto_classify_home_requirement(requirement: Requirement) -> Requirement:
    """Classify source-backed home rules without applicant review controls.

    Only a supported typed rule or a clearly procedural clause is confirmed.
    Ambiguous prose remains unresolved even if an older session marked it so.
    """
    excerpt = requirement.evidence.excerpt
    if (
        requirement.side == "home"
        and requirement.evidence.kind == "home_pdf"
        and requirement.field != "unparsed"
        and requirement_value_is_supported(requirement, excerpt)
    ):
        classification = "eligibility"
    elif (
        requirement.side == "home"
        and requirement.evidence.kind == "home_pdf"
        and requirement.field == "unparsed"
        and _ADMINISTRATIVE_CLAUSE.search(excerpt)
    ):
        classification = "administrative"
    else:
        classification = "unresolved"
    return requirement.model_copy(update={
        "home_rule_classification": classification,
        "home_rule_classification_confirmed": classification != "unresolved",
    })


def draft_rules(raw_text: str, evidence: Evidence) -> list[Requirement]:
    """Draft only supported rules whose verbatim quote exists in home-PDF text."""
    if evidence.kind != "home_pdf":
        raise ValueError("Eligibility rules must cite a home-university PDF.")
    if not raw_text.strip():
        return []

    try:
        proposals = openai_client.draft_requirement_proposals(raw_text, evidence)
        if isinstance(proposals, RequirementDraftBatch):
            drafts = proposals.proposals
        elif isinstance(proposals, dict):
            drafts = RequirementDraftBatch.model_validate(proposals).proposals
        else:
            drafts = [RequirementDraft.model_validate(item) for item in proposals]
    except Exception as exc:
        raise RuleDraftingError("The rule-drafting service could not return a valid response.") from exc

    requirements = []
    for draft in drafts:
        if not draft.quote or draft.quote not in raw_text:
            continue
        source = Evidence(
            kind="home_pdf",
            title=evidence.title,
            excerpt=draft.quote,
            page=evidence.page,
        )
        requirement = _requirement_from_draft(draft, source)
        if requirement.field != "unparsed" and not requirement_value_is_supported(
            requirement, draft.quote
        ):
            requirement = _unparsed_requirement(draft, source)
        requirements.append(requirement)
    return requirements


def _normalise_label(value: str) -> str:
    normalised = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[^\w\u3400-\u9fff]+", "", normalised)


def _header_role(label: str) -> str | None:
    value = _normalise_label(label)
    if any(token in value for token in ("language", "語言", "語文")):
        return "language"
    if any(token in value for token in ("quota", "名額", "名额")):
        return "quota"
    if any(token in value for token in ("note", "remark", "備註", "备注", "ps")):
        return "notes"
    if any(token in value for token in ("country", "國家", "国家")):
        return "country"
    if any(token in value for token in ("continent", "洲別", "洲别", "洲")):
        return "continent"
    if any(token in value for token in ("program", "programme", "系所", "科系")):
        return "program"
    if any(token in value for token in ("chinese", "中文")) and any(
        token in value for token in ("school", "university", "partner", "學校", "学校", "校名")
    ):
        return "chinese_name"
    if any(token in value for token in ("english", "英文")) and any(
        token in value for token in ("school", "university", "partner", "學校", "学校", "校名")
    ):
        return "english_name"
    if any(
        token in value
        for token in ("partneruniversity", "university", "school", "學校", "学校", "校名", "合作校")
    ):
        return "school_name"
    return None


def _table_grid(table) -> tuple[list[list[str]], dict[tuple[int, int], Any]]:
    grid = [["" for _ in range(table.column_count)] for _ in range(table.row_count)]
    sources: dict[tuple[int, int], Any] = {}
    for cell in sorted(table.cells, key=lambda item: (item.row_index, item.column_index)):
        for row in range(cell.row_index, min(table.row_count, cell.row_index + cell.row_span)):
            for column in range(
                cell.column_index,
                min(table.column_count, cell.column_index + cell.column_span),
            ):
                if (row, column) not in sources or (
                    row == cell.row_index and column == cell.column_index
                ):
                    grid[row][column] = cell.content
                    sources[(row, column)] = cell
    return grid, sources


def _header_rows(table, grid: list[list[str]]) -> list[int]:
    explicit = sorted(
        {
            cell.row_index
            for cell in table.cells
            if (cell.kind or "").casefold() == "columnheader"
        }
    )
    if explicit:
        header_rows = [explicit[0]]
        for row in explicit[1:]:
            if row == header_rows[-1] + 1:
                header_rows.append(row)
            else:
                break
        return header_rows

    for row_index, row in enumerate(grid):
        recognized = sum(_header_role(value) is not None for value in row if value.strip())
        if recognized >= 2:
            return [row_index]
    return []


def _joined_headers(grid: list[list[str]], header_rows: list[int], column_count: int) -> list[str]:
    headers = []
    for column in range(column_count):
        values = []
        for row in header_rows:
            value = grid[row][column].strip()
            if value and _normalise_label(value) not in {
                _normalise_label(previous) for previous in values
            }:
                values.append(value)
        headers.append(" / ".join(values))
    return headers


def _looks_like_repeated_header(
    row: list[str], headers: list[str], roles: dict[str, list[int]], cells: list[Any], row_index: int
) -> bool:
    if any(
        cell.row_index == row_index and (cell.kind or "").casefold() == "columnheader"
        for cell in cells
    ):
        return True
    comparable = [index for index, header in enumerate(headers) if header.strip()]
    if len(comparable) < 2:
        return False
    matches = sum(
        _normalise_label(row[index]) == _normalise_label(headers[index])
        for index in comparable
    )
    mapped = sum(bool(columns) for columns in roles.values())
    return matches >= min(2, mapped or len(comparable))


def _column_value(row: list[str], roles: dict[str, list[int]], role: str) -> str:
    columns = roles.get(role, [])
    if len(columns) != 1:
        return ""
    return row[columns[0]]


def _row_pages(table, sources: dict[tuple[int, int], Any], row_index: int) -> tuple[int, ...]:
    page_numbers = set()
    for (source_row, _), cell in sources.items():
        if source_row == row_index and cell.row_index == row_index:
            page_numbers.update(cell.page_numbers)
    if not page_numbers and len(table.page_numbers) == 1:
        page_numbers.update(table.page_numbers)
    return tuple(sorted(page_numbers))


def _school_hyperlink(
    analysis: AnalyzedDocument,
    source_cell: Any | None,
) -> tuple[str | None, bool]:
    if source_cell is None or not source_cell.bounding_regions:
        return None, False
    page_dimensions = {
        page.page_number: (page.width, page.height) for page in analysis.pages
    }
    matching_urls = set()
    for region in source_cell.bounding_regions:
        dimensions = page_dimensions.get(region.page_number)
        if dimensions is None or not all(dimensions) or len(region.polygon) < 6:
            continue
        width, height = dimensions
        polygon_x = region.polygon[0::2]
        polygon_y = region.polygon[1::2]
        cell_rect = (
            min(polygon_x) / width,
            min(polygon_y) / height,
            max(polygon_x) / width,
            max(polygon_y) / height,
        )
        for link in analysis.pdf_links:
            if link.page_number != region.page_number or urlsplit(link.url).scheme.lower() not in {
                "http",
                "https",
            }:
                continue
            link_x0, link_y0, link_x1, link_y1 = link.rect
            overlap_width = max(0.0, min(cell_rect[2], link_x1) - max(cell_rect[0], link_x0))
            overlap_height = max(0.0, min(cell_rect[3], link_y1) - max(cell_rect[1], link_y0))
            link_area = (link_x1 - link_x0) * (link_y1 - link_y0)
            if link_area > 0 and (overlap_width * overlap_height) / link_area >= 0.8:
                matching_urls.add(link.url)
    if len(matching_urls) == 1:
        return next(iter(matching_urls)), False
    return None, len(matching_urls) > 1


def normalize_candidates(
    analysis: AnalyzedDocument | dict[str, Any],
    document_id: str,
    filename: str,
    allowed_table_indexes: set[int] | None = None,
) -> list[Candidate]:
    """Convert table rows conservatively, retaining exact source cells and row IDs."""
    analyzed = as_analyzed_document(analysis)
    candidates: list[Candidate] = []
    for table_index, table in enumerate(analyzed.tables):
        if allowed_table_indexes is not None and table_index not in allowed_table_indexes:
            continue
        grid, sources = _table_grid(table)
        header_rows = _header_rows(table, grid)
        if not header_rows:
            if not grid:
                continue
            header_rows = [0]
            unrecognized_header = True
        else:
            unrecognized_header = False
        headers = _joined_headers(grid, header_rows, table.column_count)
        roles: dict[str, list[int]] = {}
        for column, header in enumerate(headers):
            role = _header_role(header)
            if role:
                roles.setdefault(role, []).append(column)

        header_end = max(header_rows)
        for row_index in range(header_end + 1, table.row_count):
            row = grid[row_index]
            if not any(value.strip() for value in row):
                continue
            if _looks_like_repeated_header(row, headers, roles, table.cells, row_index):
                continue

            raw_cells: dict[str, str] = {}
            source_cells: list[dict[str, Any]] = []
            for column, header in enumerate(headers):
                label = header or f"Column {column + 1}"
                key = label
                suffix = 2
                while key in raw_cells:
                    key = f"{label} [{suffix}]"
                    suffix += 1
                raw_cells[key] = row[column]
                source_cell = sources.get((row_index, column))
                if source_cell is not None:
                    source_cells.append(
                        {
                            "header": key,
                            "content": row[column],
                            "row_index": source_cell.row_index,
                            "column_index": source_cell.column_index,
                            "row_span": source_cell.row_span,
                            "column_span": source_cell.column_span,
                            "page_numbers": list(source_cell.page_numbers),
                        }
                    )

            issues: list[str] = []
            if unrecognized_header:
                issues.append("Table headers could not be mapped; review the raw cells manually.")
            name_role = next(
                (
                    role
                    for role in ("chinese_name", "english_name", "school_name")
                    if len(roles.get(role, [])) == 1
                    and _column_value(row, roles, role).strip()
                ),
                None,
            )
            name = _column_value(row, roles, name_role).strip() if name_role else ""
            if not name:
                continue
            for role in ("country", "quota", "language", "notes", "program"):
                if len(roles.get(role, [])) > 1:
                    issues.append(f"Multiple {role} columns were detected; confirm this row manually.")
            country = _column_value(row, roles, "country")
            if not country.strip():
                issues.append("Country is missing or ambiguous in this row; confirm manually.")
            pages = _row_pages(table, sources, row_index)
            if allowed_table_indexes is not None and (not country.strip() or len(pages) != 1):
                continue
            if not pages:
                issues.append("Source page could not be determined from the table response.")
            elif len(pages) > 1:
                issues.append("This row spans multiple pages; confirm its citation manually.")

            program = _column_value(row, roles, "program")
            school_source_cell = (
                sources.get((row_index, roles[name_role][0])) if name_role else None
            )
            candidate_url, ambiguous_link = _school_hyperlink(analyzed, school_source_cell)
            link_kind = classify_candidate_link(candidate_url) if candidate_url else "unsupported"
            official_url = candidate_url if link_kind == "potential_host_page" else None
            material_url = candidate_url if link_kind == "material_portal" else None
            if ambiguous_link:
                issues.append("Multiple PDF hyperlinks overlap the school name; confirm manually.")
            program_digest = hashlib.sha256(program.encode("utf-8")).hexdigest()[:10]
            source_page = pages[0] if pages else None
            candidate_id = (
                f"{document_id}:p{source_page or 'unknown'}:t{table_index}:"
                f"r{row_index}:pg{program_digest}"
            )
            candidates.append(
                Candidate(
                    id=candidate_id,
                    name=name,
                    document_id=document_id,
                    source_page=source_page,
                    country=country,
                    program=program,
                    quota=_column_value(row, roles, "quota"),
                    language_text=_column_value(row, roles, "language"),
                    notes_text=_column_value(row, roles, "notes"),
                    raw_cells=raw_cells,
                    source_cells=source_cells,
                    review_issues=issues,
                    source_filename=filename,
                    official_url=official_url,
                    material_url=material_url,
                )
            )
    return candidates
