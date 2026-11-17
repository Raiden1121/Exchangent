from io import BytesIO

import pytest
from pypdf import PdfWriter
from pypdf.annotations import Link

from exangent.adapters.azure import document_intelligence
from exangent.domain.models import Evidence, Requirement
from exangent.services import document_ingestion


def call_validator(content: bytes, filename: str, existing_pages: int = 0):
    validator = getattr(document_ingestion, "validate_pdf", None)
    assert callable(validator), "document_ingestion.validate_pdf must be implemented"
    return validator(content, filename, existing_pages)


def validation_error_type():
    error_type = getattr(document_ingestion, "PdfValidationError", None)
    assert isinstance(error_type, type), "PdfValidationError must be implemented"
    return error_type


def test_reviewed_cefr_exam_restriction_must_appear_in_source_excerpt():
    excerpt = "English CEFR B2; only TOEIC is accepted"
    rule = Requirement(
        side="home", field="language", operator="gte",
        value={"framework": "CEFR", "language": "English", "minimum_level": "B2", "accepted_exams": ["TOEIC"]},
        evidence=Evidence(kind="home_pdf", title="rules.pdf", page=1, excerpt=excerpt),
    )
    assert document_ingestion.requirement_value_is_supported(rule, excerpt)
    assert not document_ingestion.requirement_value_is_supported(rule, "English CEFR B2")
    rule.value.pop("accepted_exams")
    assert not document_ingestion.requirement_value_is_supported(rule, excerpt)


def test_automatic_home_rule_classification_keeps_unclear_text_unknown():
    advisor = Requirement(
        side="home", field="unparsed", operator="unparsed", value="需取得導師同意",
        evidence=Evidence(kind="home_pdf", title="notice.pdf", page=2, excerpt="需取得導師同意"),
    )
    unclear = Requirement(
        side="home", field="unparsed", operator="unparsed", value="申請者應具良好適應力",
        evidence=Evidence(kind="home_pdf", title="notice.pdf", page=2, excerpt="申請者應具良好適應力"),
        home_rule_classification="eligibility", home_rule_classification_confirmed=True,
    )

    classified = document_ingestion.auto_classify_home_requirement(advisor)
    unresolved = document_ingestion.auto_classify_home_requirement(unclear)

    assert classified.home_rule_classification == "administrative"
    assert classified.home_rule_classification_confirmed is True
    assert unresolved.home_rule_classification == "unresolved"
    assert unresolved.home_rule_classification_confirmed is False


@pytest.mark.parametrize(("excerpt", "exam", "field"), [
    ("English CEFR B2; TOEIC is not accepted", "TOEIC", "accepted_exams"),
    ("English CEFR B2; TOEIC is not an accepted test", "TOEIC", "accepted_exams"),
    ("English CEFR B2; TOEIC is unacceptable", "TOEIC", "accepted_exams"),
    ("English CEFR B2；多益非可接受檢定", "TOEIC", "accepted_exams"),
    ("English CEFR B2; TOEIC is accepted", "TOEIC", "excluded_exams"),
    ("English CEFR B2; TOEIC Bridge only", "TOEIC", "accepted_exams"),
    ("English CEFR B2; TOEIC-Bridge only", "TOEIC", "accepted_exams"),
    ("English CEFR B2; TOEIC accepted; IELTS only", "TOEIC", "accepted_exams"),
    ("English CEFR B2; IELTS only; TOEIC not accepted", "TOEIC", "excluded_exams"),
    ("English CEFR B2; TOEIC not accepted; TFI not accepted", "TFI", "excluded_exams"),
])
def test_cefr_exam_lists_need_matching_source_polarity_and_exact_exam(excerpt, exam, field):
    rule = Requirement(
        side="home", field="language", operator="gte",
        value={"framework": "CEFR", "language": "English", "minimum_level": "B2", field: [exam]},
        evidence=Evidence(kind="home_pdf", title="rules.pdf", page=1, excerpt=excerpt),
    )
    assert not document_ingestion.requirement_value_is_supported(rule, excerpt)


def test_cefr_excluded_exam_is_supported_by_matching_negative_source():
    excerpt = "English CEFR B2; TOEIC is not recognized"
    rule = Requirement(
        side="home", field="language", operator="gte",
        value={"framework": "CEFR", "language": "English", "minimum_level": "B2", "excluded_exams": ["TOEIC"]},
        evidence=Evidence(kind="home_pdf", title="rules.pdf", page=1, excerpt=excerpt),
    )
    assert document_ingestion.requirement_value_is_supported(rule, excerpt)


def test_cefr_complete_acceptance_and_exclusion_lists_are_source_supported():
    excerpt = "English CEFR B2; IELTS only; TOEIC and TOEFL iBT not accepted"
    rule = Requirement(
        side="home", field="language", operator="gte",
        value={
            "framework": "CEFR", "language": "English", "minimum_level": "B2",
            "accepted_exams": ["IELTS"], "excluded_exams": ["TOEIC", "TOEFL iBT"],
        },
        evidence=Evidence(kind="home_pdf", title="rules.pdf", page=1, excerpt=excerpt),
    )
    assert document_ingestion.requirement_value_is_supported(rule, excerpt)


def test_valid_pdf_returns_sanitized_name_and_page_count(make_pdf):
    result = call_validator(make_pdf(2), r"../../private\exchange.pdf")

    assert result.filename == "exchange.pdf"
    assert result.page_count == 2


def test_non_pdf_magic_is_rejected():
    with pytest.raises(validation_error_type()) as error:
        call_validator(b"not a PDF", "notice.pdf")

    assert error.value.code == "invalid_pdf"


def test_truncated_pdf_is_rejected(make_pdf):
    with pytest.raises(validation_error_type()) as error:
        call_validator(make_pdf()[:-20], "notice.pdf")

    assert error.value.code == "invalid_pdf"


def test_file_larger_than_ten_mib_is_rejected_before_parsing():
    content = b"%PDF-1.4\n" + b"x" * (10 * 1024 * 1024)

    with pytest.raises(validation_error_type()) as error:
        call_validator(content, "large.pdf")

    assert error.value.code == "file_too_large"


def test_upload_that_exceeds_session_page_limit_is_rejected(make_pdf):
    with pytest.raises(validation_error_type()) as error:
        call_validator(make_pdf(2), "notice.pdf", existing_pages=49)

    assert error.value.code == "page_limit_exceeded"


def _cell(
    row,
    column,
    content,
    *,
    page=1,
    kind=None,
    row_span=1,
    column_span=1,
    polygon=None,
):
    region = {"page_number": page}
    if polygon is not None:
        region["polygon"] = polygon
    return {
        "row_index": row,
        "column_index": column,
        "content": content,
        "kind": kind,
        "row_span": row_span,
        "column_span": column_span,
        "bounding_regions": [region],
    }


def _table(headers, rows, *, page=1):
    cells = [
        _cell(0, column, header, page=page, kind="columnHeader")
        for column, header in enumerate(headers)
    ]
    for row_index, row in enumerate(rows, start=1):
        row_page = row.get("_page", page)
        row_values = row.get("values", row)
        for column, value in enumerate(row_values):
            cells.append(_cell(row_index, column, value, page=row_page))
    return {
        "row_count": len(rows) + 1,
        "column_count": len(headers),
        "cells": cells,
        "bounding_regions": [{"page_number": page}],
    }


def _normalize(analysis, document_id="doc-1", filename="partners.pdf"):
    normalizer = getattr(document_ingestion, "normalize_candidates", None)
    assert callable(normalizer), "document_ingestion.normalize_candidates must be implemented"
    return normalizer(analysis, document_id, filename)


def test_document_classification_routes_only_school_tables_to_candidates():
    from exangent.domain.document_classification import classify_document

    analysis = {
        "content": "交換甄選資格與合作學校名額",
        "tables": [
            _table(["項目", "日期"], [{"values": ["申請截止", "10 月 22 日"]}], page=2),
            _table(
                ["國家 Country", "學校(中文) Partner University (Chinese)", "名額 Quota"],
                [{"values": ["波蘭 Poland", "哥白尼大學", "2"]}],
                page=3,
            ),
        ],
    }
    classification = classify_document(analysis, "exchange.pdf")
    assert classification.document_type == "school_catalog"
    assert classification.table_roles == ["non_catalog", "school_catalog"]
    candidates = document_ingestion.normalize_candidates(
        analysis, "doc-1", "exchange.pdf", allowed_table_indexes={1}
    )
    assert [(candidate.name, candidate.source_page) for candidate in candidates] == [
        ("哥白尼大學", 3)
    ]


def test_notice_schedule_tables_never_become_blank_school_candidates():
    from exangent.domain.document_classification import classify_document

    analysis = {
        "content": "交換學生甄選簡章 申請資格 線上申請",
        "tables": [_table(["項目", "辦理時間"], [{"values": ["上傳資料", "10 月 22 日"]}], page=6)],
    }
    classification = classify_document(analysis, "116exchangenotice.pdf")
    assert classification.document_type == "home_rules"
    assert classification.table_roles == ["non_catalog"]
    assert document_ingestion.normalize_candidates(
        analysis, "doc-1", "116exchangenotice.pdf", allowed_table_indexes=set()
    ) == []


def test_normalize_ncu_partner_table_preserves_source_and_columns():
    analysis = {
        "content": "NCU partner list",
        "tables": [
            _table(
                [
                    "洲別 Continent",
                    "國家 Country",
                    "學校(中文) Partner University (Chinese)",
                    "學校(英文) Partner University (English)",
                    "名額 Quota",
                    "語言能力限制 Language requirement",
                    "備註 P.S.",
                ],
                [
                    {
                        "values": [
                            "歐洲",
                            "法國 France",
                            "塞吉巴黎大學",
                            "Cergy Paris Université",
                            "2",
                            "B2 English OR B2 French",
                            "秋季班",
                        ]
                    }
                ],
            )
        ],
    }

    candidate = _normalize(analysis)[0]

    assert candidate.name == "塞吉巴黎大學"
    assert candidate.country == "法國 France"
    assert candidate.quota == "2"
    assert candidate.language_text == "B2 English OR B2 French"
    assert candidate.notes_text == "秋季班"
    assert candidate.source_page == 1
    assert candidate.source_filename == "partners.pdf"
    assert candidate.raw_cells["學校(英文) Partner University (English)"] == "Cergy Paris Université"


def test_normalize_merged_country_cell_carries_only_its_declared_row_span():
    cells = [
        _cell(0, 0, "Country", kind="columnHeader"),
        _cell(0, 1, "Partner University", kind="columnHeader"),
        _cell(1, 0, "France", row_span=2),
        _cell(1, 1, "University A"),
        _cell(2, 1, "University B"),
        _cell(3, 0, "", page=2),
        _cell(3, 1, "University C", page=2),
    ]
    analysis = {
        "tables": [
            {
                "row_count": 4,
                "column_count": 2,
                "cells": cells,
                "bounding_regions": [{"page_number": 1}, {"page_number": 2}],
            }
        ]
    }

    candidates = _normalize(analysis)

    assert [candidate.country for candidate in candidates] == ["France", "France", ""]
    assert candidates[1].source_page == 1
    assert candidates[2].source_page == 2
    assert next(cell for cell in candidates[1].source_cells if cell["header"] == "Country")["row_span"] == 2
    assert candidates[2].review_issues


def test_repeated_header_on_later_page_is_not_emitted_as_a_school():
    headers = ["Country", "Partner University", "Quota"]
    cells = [
        *[_cell(0, column, header, kind="columnHeader") for column, header in enumerate(headers)],
        *[_cell(1, column, value, page=1) for column, value in enumerate(["France", "NTU", "2"])],
        *[_cell(2, column, header, page=2, kind="columnHeader") for column, header in enumerate(headers)],
        *[_cell(3, column, value, page=2) for column, value in enumerate(["Japan", "University B", "3"])],
    ]
    analysis = {
        "tables": [
            {
                "row_count": 4,
                "column_count": 3,
                "cells": cells,
                "bounding_regions": [{"page_number": 1}, {"page_number": 2}],
            }
        ]
    }

    candidates = _normalize(analysis)

    assert [candidate.name for candidate in candidates] == ["NTU", "University B"]
    assert [candidate.source_page for candidate in candidates] == [1, 2]


def test_duplicate_school_program_rows_remain_distinct_and_quota_text_is_exact():
    analysis = {
        "tables": [
            _table(
                ["Partner University", "Program", "Quota"],
                [
                    {"values": ["National Taiwan University", "Business", "不限"]},
                    {"values": ["National Taiwan University", "Engineering", "2"]},
                ],
            )
        ]
    }

    candidates = _normalize(analysis)

    assert len(candidates) == 2
    assert candidates[0].name == candidates[1].name
    assert [candidate.program for candidate in candidates] == ["Business", "Engineering"]
    assert candidates[0].quota == "不限"
    assert candidates[0].id != candidates[1].id


def test_language_subscores_stay_with_their_own_school_row():
    analysis = {
        "tables": [
            _table(
                ["Partner University", "Quota", "Language requirement", "Notes"],
                [
                    {"values": ["Western Sydney University", "2", "IELTS overall 6.5; all bands at least 6.0", "One semester"]},
                    {"values": ["University B", "1", "TOEFL iBT 80", ""]},
                ],
            )
        ]
    }

    candidates = _normalize(analysis)

    assert candidates[0].language_text == "IELTS overall 6.5; all bands at least 6.0"
    assert candidates[1].language_text == "TOEFL iBT 80"
    assert candidates[1].notes_text == ""


def test_unmapped_or_missing_school_row_is_not_a_selectable_candidate():
    analysis = {
        "tables": [
            _table(
                ["Country", "Quota", "Language"],
                [{"values": ["France", "2", "B2 English"]}],
            )
        ]
    }

    assert _normalize(analysis) == []


def test_source_pdf_link_is_attached_only_to_the_overlapping_school_cell():
    analysis = {
        "pages": [{"page_number": 1, "width": 100, "height": 100, "unit": "inch"}],
        "pdf_links": [
            {"page_number": 1, "url": "https://partner.example.edu", "rect": [0.1, 0.1, 0.3, 0.2]}
        ],
        "tables": [
            {
                "row_count": 3,
                "column_count": 2,
                "cells": [
                    _cell(0, 0, "Country", kind="columnHeader"),
                    _cell(0, 1, "Partner University", kind="columnHeader"),
                    _cell(1, 0, "Japan", page=1, polygon=[50, 10, 70, 10, 70, 20, 50, 20]),
                    _cell(1, 1, "Partner A", page=1, polygon=[10, 10, 30, 10, 30, 20, 10, 20]),
                    _cell(2, 0, "Korea", page=1, polygon=[50, 30, 70, 30, 70, 40, 50, 40]),
                    _cell(2, 1, "Partner B", page=1, polygon=[10, 30, 30, 30, 30, 40, 10, 40]),
                ],
                "bounding_regions": [{"page_number": 1}],
            }
        ],
    }

    candidates = _normalize(analysis)

    assert candidates[0].official_url == "https://partner.example.edu"
    assert candidates[1].official_url is None


def test_missing_table_produces_no_candidate_rows():
    assert _normalize({"content": "scanned page without a detectable table", "tables": []}) == []


def test_document_intelligence_adapter_requests_layout_markdown(monkeypatch):
    class FakePoller:
        def result(self):
            return {
                "content": "| Country | Partner University |\n| --- | --- |\n| France | NTU |",
                "pages": [{"page_number": 1}],
                "tables": [
                    {
                        "row_count": 2,
                        "column_count": 2,
                        "cells": [
                            _cell(0, 0, "Country", kind="columnHeader"),
                            _cell(0, 1, "Partner University", kind="columnHeader"),
                            _cell(1, 0, "France"),
                            _cell(1, 1, "NTU"),
                        ],
                        "bounding_regions": [{"page_number": 1}],
                    }
                ],
            }

    class FakeClient:
        def __init__(self):
            self.request = None

        def begin_analyze_document(self, model_id, *, body, output_content_format):
            self.request = (model_id, body.read(), output_content_format)
            return FakePoller()

    client = FakeClient()
    settings = type(
        "FakeSettings",
        (),
        {
            "azure_document_intelligence_endpoint": "https://di.example.test",
            "azure_document_intelligence_key": "local-test-key",
        },
    )()
    monkeypatch.setattr(document_intelligence.config, "get_settings", lambda: settings)
    monkeypatch.setattr(document_intelligence, "_create_client", lambda _: client)

    result = document_intelligence.analyze_pdf(b"synthetic PDF bytes")

    assert client.request == (
        "prebuilt-layout",
        b"synthetic PDF bytes",
        "markdown",
    )
    assert result.markdown_content.startswith("| Country | Partner University |")
    school_cell = next(
        cell for cell in result.tables[0].cells if cell.row_index == 1 and cell.column_index == 1
    )
    assert school_cell.content == "NTU"
    assert school_cell.page_numbers == (1,)


def test_document_intelligence_adapter_keeps_only_normalized_http_pdf_links():
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=200)
    writer.add_annotation(
        page_number=0,
        annotation=Link(rect=(10, 150, 30, 170), url="https://partner.example.edu"),
    )
    writer.add_annotation(
        page_number=0,
        annotation=Link(rect=(40, 150, 60, 170), url="javascript:alert(1)"),
    )
    pdf = BytesIO()
    writer.write(pdf)

    links = document_intelligence._extract_pdf_links(pdf.getvalue())

    assert [(link.page_number, link.url) for link in links] == [
        (1, "https://partner.example.edu")
    ]
    assert links[0].rect == pytest.approx((0.1, 0.15, 0.3, 0.25))
