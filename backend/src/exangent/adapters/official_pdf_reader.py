"""Bounded reading of publicly accessible official PDF pages."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from urllib.parse import urlsplit

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from exangent.adapters.azure.document_intelligence import (
    AnalyzedDocument,
    DocumentIntelligenceError,
    analyze_pdf,
)
from exangent.adapters.page_reader import OfficialPageReader, PageReadError


@dataclass(frozen=True)
class OfficialPdfPage:
    page_number: int
    text: str


@dataclass(frozen=True)
class OfficialPdfDocument:
    final_url: str
    content_hash: str
    pages: tuple[OfficialPdfPage, ...]


class OfficialPdfReader:
    def __init__(self, *, page_reader: OfficialPageReader | None = None,
                 max_bytes: int = 10_000_000, max_pages: int = 60,
                 ocr_analyzer: Callable[[bytes], AnalyzedDocument] | None = None):
        if max_bytes <= 0 or max_pages <= 0:
            raise ValueError("PDF limits must be positive")
        self.max_bytes = max_bytes
        self.max_pages = max_pages
        self.page_reader = page_reader or OfficialPageReader(max_bytes=max_bytes)
        self.ocr_analyzer = ocr_analyzer or analyze_pdf

    def read(self, url: str, *, allowed_hosts: set[str]) -> OfficialPdfDocument:
        host = (urlsplit(url).hostname or "").casefold()
        if not host or host not in {item.casefold() for item in allowed_hosts}:
            raise PageReadError("domain_mismatch", "PDF is outside the verified school domain.")
        downloaded = self.page_reader.read_binary(url)
        final_url = str(downloaded["final_url"])
        if (urlsplit(final_url).hostname or "").casefold() != host:
            raise PageReadError("domain_mismatch", "PDF redirected outside the verified school domain.")
        body = downloaded["body"]
        if not isinstance(body, bytes) or not body.startswith(b"%PDF-") or len(body) > self.max_bytes:
            raise PageReadError("invalid_pdf", "Official PDF is invalid or too large.")
        try:
            pdf = PdfReader(BytesIO(body), strict=True)
            if not 0 < len(pdf.pages) <= self.max_pages:
                raise PageReadError("page_limit", "Official PDF has too many pages.")
            pages = tuple(OfficialPdfPage(number, (page.extract_text() or "").strip())
                          for number, page in enumerate(pdf.pages, 1))
        except (PdfReadError, ValueError, KeyError) as exc:
            raise PageReadError("invalid_pdf", "Official PDF cannot be read.") from exc
        if not any(page.text for page in pages):
            try:
                analysis = self.ocr_analyzer(body)
            except DocumentIntelligenceError as exc:
                raise PageReadError("ocr_unavailable", "Scanned official PDF could not be analyzed.") from exc
            pages = tuple(OfficialPdfPage(page.page_number, page.text.strip()) for page in analysis.pages)
            if not pages or len(pages) > self.max_pages or not any(page.text for page in pages):
                raise PageReadError("scanned_pdf", "Official PDF has no page-numbered readable text.")
        return OfficialPdfDocument(final_url, hashlib.sha256(body).hexdigest(), pages)
