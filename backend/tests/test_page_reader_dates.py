from io import BytesIO

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from exangent.adapters.azure.document_intelligence import (
    AnalyzedDocument,
    DocumentPage,
    as_analyzed_document,
)
from exangent.adapters.official_pdf_reader import OfficialPdfReader
from exangent.adapters.page_reader import OfficialPageReader, PageReadError


def _reader(html, headers=None):
    return OfficialPageReader(
        resolver=lambda *args, **kwargs: [(None, None, None, None, ("1.1.1.1", 443))],
        fetcher=lambda *_args: (200, {"content-type": "text/html", **(headers or {})}, html.encode()),
    )


def test_page_reader_exposes_publication_year_from_page_metadata():
    page = _reader('''<html><head><title>Munich student budget</title>
        <meta property="article:modified_time" content="2026-05-04T10:00:00+02:00"></head>
        <body>Munich, Germany. Student living costs are EUR 1100 per month.</body></html>''')

    assert page.read("https://students.example.de/budget")["document_year"] == "2026"


def test_page_reader_does_not_promote_observation_date_to_cost_publication_date():
    page = _reader("<html><title>Budget</title><body>Monthly student living cost is EUR 1100.</body></html>")

    assert page.read("https://students.example.de/budget").get("document_year") is None


def test_official_pdf_reader_keeps_page_numbers_and_rejects_other_domains():
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    font = writer._add_object(DictionaryObject({NameObject('/Type'): NameObject('/Font'),
        NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')}))
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    content = DecodedStreamObject()
    content.set_data(b'BT /F1 12 Tf 20 210 Td (University of Lille course guide) Tj ET')
    page[NameObject('/Contents')] = writer._add_object(content)
    stream = BytesIO()
    writer.write(stream)
    class BinaryReader:
        def read_binary(self, url):
            return {"final_url": url, "body": stream.getvalue(), "content_type": "application/pdf"}
    reader = OfficialPdfReader(page_reader=BinaryReader())
    document = reader.read("https://official.example.edu/guide.pdf", allowed_hosts={"official.example.edu"})
    assert document.pages[0].page_number == 1
    assert len(document.content_hash) == 64
    with pytest.raises(PageReadError, match="verified school domain"):
        reader.read("https://other.example.edu/guide.pdf", allowed_hosts={"official.example.edu"})


def test_pdf_binary_fetch_rejects_redirect_to_another_host():
    reader = OfficialPageReader(
        resolver=lambda *args, **kwargs: [(None, None, None, None, ("1.1.1.1", 443))],
        fetcher=lambda *_args: (302, {"location": "https://other.example.edu/file.pdf"}, b""),
    )
    with pytest.raises(PageReadError, match="different host"):
        reader.read_binary("https://official.example.edu/file.pdf")


def test_scanned_official_pdf_uses_page_numbered_document_intelligence_text():
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    stream = BytesIO()
    writer.write(stream)
    class BinaryReader:
        def read_binary(self, url):
            return {"final_url": url, "body": stream.getvalue(), "content_type": "application/pdf"}
    calls = []
    def ocr(content):
        calls.append(content)
        return AnalyzedDocument(page_count=1, pages=[DocumentPage(page_number=1, text="University of Lille courses")], tables=[])
    document = OfficialPdfReader(page_reader=BinaryReader(), ocr_analyzer=ocr).read(
        "https://official.example.edu/guide.pdf", allowed_hosts={"official.example.edu"})
    assert document.pages[0].text == "University of Lille courses"
    assert calls == [stream.getvalue()]


def test_document_intelligence_adapter_keeps_ocr_lines_per_page():
    analyzed = as_analyzed_document({"content": "course guide", "tables": [], "pages": [
        {"pageNumber": 1, "lines": [{"content": "University of Lille"}]},
        {"pageNumber": 2, "lines": [{"content": "Exchange courses"}]},
    ]})
    assert [(page.page_number, page.text) for page in analyzed.pages] == [
        (1, "University of Lille"), (2, "Exchange courses"),
    ]
