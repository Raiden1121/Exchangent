from pathlib import Path
from urllib.parse import urlsplit

from pypdf import PdfReader

from exangent.domain.source_trust import classify_candidate_link, host_page_relevant
from exangent.services import document_ingestion


def test_ncu_school_list_fixture_has_207_drive_links():
    pdf_path = Path(__file__).parents[2] / "docs" / "116exchangeschoollist-1022.pdf"
    reader = PdfReader(pdf_path)
    urls = [
        annotation.get_object().get("/A", {}).get("/URI")
        for page in reader.pages
        for annotation in (page.get("/Annots") or [])
        if annotation.get_object().get("/A", {}).get("/URI")
    ]

    assert len(urls) == 207
    assert all(urlsplit(url).hostname == "drive.google.com" for url in urls)
    assert all(classify_candidate_link(url) == "material_portal" for url in urls)


def test_candidate_link_classifier_distinguishes_material_from_host_page():
    classify = getattr(document_ingestion, "classify_candidate_link", None)

    assert callable(classify), "candidate links need a shared trust classifier"
    assert classify("https://drive.google.com/drive/folders/abc") == "material_portal"
    assert classify("https://docs.google.com/document/d/abc/edit") == "material_portal"
    assert classify("https://partner.example.edu/exchange") == "potential_host_page"
    assert classify("http://partner.example.edu/exchange") == "unsupported"


def test_pdf_host_candidate_requires_school_or_country_domain_match():
    assert host_page_relevant(
        "https://troyes.example.edu/exchange", "Université de technologie de Troyes", "France"
    )
    assert not host_page_relevant(
        "https://unrelated.example.edu/exchange", "Université de technologie de Troyes", "France"
    )


def test_drive_school_link_is_saved_as_material_url_not_host_url():
    drive_url = "https://drive.google.com/drive/folders/french-school-materials"
    analysis = {
        "pages": [{"page_number": 1, "width": 100, "height": 100}],
        "pdf_links": [
            {"page_number": 1, "url": drive_url, "rect": [0.1, 0.1, 0.3, 0.2]}
        ],
        "tables": [
            {
                "row_count": 2,
                "column_count": 2,
                "cells": [
                    {"row_index": 0, "column_index": 0, "content": "Country", "kind": "columnHeader"},
                    {"row_index": 0, "column_index": 1, "content": "School", "kind": "columnHeader"},
                    {"row_index": 1, "column_index": 0, "content": "France", "bounding_regions": [{"page_number": 1}]},
                    {"row_index": 1, "column_index": 1, "content": "UTT", "bounding_regions": [{"page_number": 1, "polygon": [10, 10, 30, 10, 30, 20, 10, 20]}]},
                ],
                "bounding_regions": [{"page_number": 1}],
            }
        ],
    }

    candidate = document_ingestion.normalize_candidates(analysis, "doc-1", "partners.pdf")[0]

    assert candidate.material_url == drive_url
    assert candidate.official_url is None
