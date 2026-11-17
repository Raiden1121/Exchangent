"""Azure Document Intelligence layout adapter with lazy SDK loading."""

from collections.abc import Mapping
from io import BytesIO
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from exangent import config


class DocumentIntelligenceError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 502):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class DocumentRegion(BaseModel):
    model_config = ConfigDict(extra="ignore")

    page_number: int
    polygon: tuple[float, ...] = ()


class DocumentPage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    page_number: int
    width: float | None = None
    height: float | None = None
    unit: str | None = None
    text: str = ""


class PdfLink(BaseModel):
    model_config = ConfigDict(extra="ignore")

    page_number: int
    url: str
    rect: tuple[float, float, float, float]


class DocumentCell(BaseModel):
    model_config = ConfigDict(extra="ignore")

    row_index: int
    column_index: int
    content: str = ""
    kind: str | None = None
    row_span: int = 1
    column_span: int = 1
    page_numbers: tuple[int, ...] = ()
    bounding_regions: list[DocumentRegion] = Field(default_factory=list)


class DocumentTable(BaseModel):
    model_config = ConfigDict(extra="ignore")

    row_count: int
    column_count: int
    cells: list[DocumentCell]
    page_numbers: tuple[int, ...] = ()


class AnalyzedDocument(BaseModel):
    model_config = ConfigDict(extra="ignore")

    markdown_content: str = ""
    page_count: int = 0
    pages: list[DocumentPage] = Field(default_factory=list)
    tables: list[DocumentTable]
    pdf_links: list[PdfLink] = Field(default_factory=list)


def _camel_case(snake_name: str) -> str:
    first, *rest = snake_name.split("_")
    return first + "".join(part[:1].upper() + part[1:] for part in rest)


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, value.get(_camel_case(name), default))
    return getattr(value, name, default)


def _page_numbers(value: Any) -> tuple[int, ...]:
    regions = _field(value, "bounding_regions", ()) or ()
    return tuple(
        sorted(
            {
                int(page_number)
                for region in regions
                if (page_number := _field(region, "page_number")) is not None
            }
        )
    )


def _regions(value: Any) -> list[DocumentRegion]:
    return [
        DocumentRegion(
            page_number=int(_field(region, "page_number")),
            polygon=tuple(float(point) for point in (_field(region, "polygon", ()) or ())),
        )
        for region in (_field(value, "bounding_regions", ()) or ())
        if _field(region, "page_number") is not None
    ]


def _extract_pdf_links(content: bytes) -> list[PdfLink]:
    """Return only safe HTTP(S) links with normalized page rectangles."""
    try:
        reader = PdfReader(BytesIO(content), strict=False)
    except (PdfReadError, OSError, ValueError, TypeError):
        return []

    links = []
    for page_number, page in enumerate(reader.pages, start=1):
        geometry = _page_link_geometry(page)
        if geometry is None:
            continue
        page_width, page_height, left_edge, bottom_edge, annotations = geometry

        for annotation_ref in annotations:
            link = _annotation_pdf_link(
                annotation_ref,
                page_number,
                page_width,
                page_height,
                left_edge,
                bottom_edge,
            )
            if link is not None:
                links.append(link)
    return links


def _page_link_geometry(page: Any) -> tuple[float, float, float, float, Any] | None:
    try:
        if int(page.get("/Rotate", 0) or 0) % 360:
            return None
        box = page.mediabox
        page_width = float(box.width)
        page_height = float(box.height)
        if page_width <= 0 or page_height <= 0:
            return None
        return (
            page_width,
            page_height,
            float(box.left),
            float(box.bottom),
            page.get("/Annots", ()) or (),
        )
    except (PdfReadError, AttributeError, KeyError, TypeError, ValueError):
        return None


def _annotation_pdf_link(
    annotation_ref: Any,
    page_number: int,
    page_width: float,
    page_height: float,
    left_edge: float,
    bottom_edge: float,
) -> PdfLink | None:
    try:
        annotation = annotation_ref.get_object()
        action = annotation.get("/A")
        if action is None or action.get("/S") != "/URI":
            return None
        url = str(action.get("/URI", ""))
        if urlsplit(url).scheme.lower() not in {"http", "https"}:
            return None
        rectangle = annotation.get("/Rect")
        if rectangle is None or len(rectangle) != 4:
            return None
        x0, y0, x1, y1 = (float(value) for value in rectangle)
        normalized_rect = (
            max(0.0, min(1.0, (min(x0, x1) - left_edge) / page_width)),
            max(0.0, min(1.0, 1.0 - (max(y0, y1) - bottom_edge) / page_height)),
            max(0.0, min(1.0, (max(x0, x1) - left_edge) / page_width)),
            max(0.0, min(1.0, 1.0 - (min(y0, y1) - bottom_edge) / page_height)),
        )
        if normalized_rect[2] <= normalized_rect[0] or normalized_rect[3] <= normalized_rect[1]:
            return None
        return PdfLink(page_number=page_number, url=url, rect=normalized_rect)
    except (PdfReadError, AttributeError, KeyError, TypeError, ValueError):
        return None


def as_analyzed_document(result: Any) -> AnalyzedDocument:
    if isinstance(result, AnalyzedDocument):
        return result
    to_dict = getattr(result, "as_dict", None)
    raw = to_dict() if callable(to_dict) else result
    raw_tables = _field(raw, "tables", ()) or ()
    tables = []
    for raw_table in raw_tables:
        cells = [
            DocumentCell(
                row_index=int(_field(cell, "row_index", 0)),
                column_index=int(_field(cell, "column_index", 0)),
                content=str(_field(cell, "content", "") or ""),
                kind=_field(cell, "kind"),
                row_span=int(_field(cell, "row_span", 1) or 1),
                column_span=int(_field(cell, "column_span", 1) or 1),
                page_numbers=_page_numbers(cell),
                bounding_regions=_regions(cell),
            )
            for cell in (_field(raw_table, "cells", ()) or ())
        ]
        tables.append(
            DocumentTable(
                row_count=int(_field(raw_table, "row_count", 0)),
                column_count=int(_field(raw_table, "column_count", 0)),
                cells=cells,
                page_numbers=_page_numbers(raw_table),
            )
        )
    pages = _field(raw, "pages", ()) or ()
    return AnalyzedDocument(
        markdown_content=str(_field(raw, "content", "") or ""),
        page_count=len(pages),
        pages=[
            DocumentPage(
                page_number=int(_field(page, "page_number", index)),
                width=_field(page, "width"),
                height=_field(page, "height"),
                unit=_field(page, "unit"),
                text="\n".join(str(_field(line, "content", "") or "")
                               for line in (_field(page, "lines", ()) or ())).strip(),
            )
            for index, page in enumerate(pages, start=1)
        ],
        tables=tables,
        pdf_links=[
            PdfLink(
                page_number=int(_field(link, "page_number")),
                url=str(_field(link, "url", "")),
                rect=tuple(float(value) for value in _field(link, "rect", ())),
            )
            for link in (_field(raw, "pdf_links", ()) or ())
        ],
    )


def _create_client(settings: config.Settings):
    try:
        from azure.ai.documentintelligence import DocumentIntelligenceClient
        from azure.core.credentials import AzureKeyCredential
    except ImportError as exc:
        raise DocumentIntelligenceError(
            "azure_document_intelligence_sdk_unavailable",
            "Install the backend azure extra to use Document Intelligence.",
            status_code=503,
        ) from exc

    return DocumentIntelligenceClient(
        endpoint=settings.azure_document_intelligence_endpoint,
        credential=AzureKeyCredential(settings.azure_document_intelligence_key),
    )


def analyze_pdf(content: bytes) -> AnalyzedDocument:
    """Run prebuilt-layout and preserve cells, spans, pages, and Markdown text."""
    settings = config.get_settings()
    if not settings.azure_document_intelligence_endpoint or not settings.azure_document_intelligence_key:
        raise DocumentIntelligenceError(
            "azure_document_intelligence_not_configured",
            "Document Intelligence endpoint and key are required.",
            status_code=503,
        )

    try:
        client = _create_client(settings)
        poller = client.begin_analyze_document(
            "prebuilt-layout",
            body=BytesIO(content),
            output_content_format="markdown",
        )
        result = poller.result()
    except DocumentIntelligenceError:
        raise
    except Exception as exc:
        raise DocumentIntelligenceError(
            "azure_document_intelligence_analysis_failed",
            "Azure Document Intelligence could not analyze this PDF.",
        ) from exc
    analysis = as_analyzed_document(result)
    return analysis.model_copy(update={"pdf_links": _extract_pdf_links(content)})
