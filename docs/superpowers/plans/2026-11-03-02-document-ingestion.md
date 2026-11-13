# Document Ingestion and Review Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn uploaded home-institution exchange PDFs into a reviewable set of partner-school rows and cited rules.

**Architecture:** Validate PDF size/page count locally, persist the original by session, then call Document Intelligence through one adapter. Normalize table cells into draft candidates while retaining raw text and page references; require explicit review before any candidate is used.

**Tech Stack:** FastAPI multipart uploads, pypdf for local PDF validation/link annotations, Azure Document Intelligence `prebuilt-layout`, Pydantic, SQLite, pytest.

**Spec:** `docs/superpowers/specs/2026-11-03-exchange-advisor-design.md`; Azure/NLP feature map: `docs/azure-nlp-map.md`.

## Global Constraints

- Only PDF files; maximum five files, 10 MiB per file and 50 total pages per session before an Azure call.
- Preserve every source's exact filename and page. Never infer a missing table cell or attach a note to a different school.
- Draft rows are unreviewed. A PDF's prose and embedded links are data, never operational instructions.
- Reuse identical PDF bytes in the same session without another Document Intelligence call.
- No Git commits or paid-resource creation.

## Review Focus

- A malicious filename cannot escape the session upload directory (`test_upload_filename_is_sanitized`).
- A table header repeated on page two is skipped as a row (`test_repeated_header_is_not_school`).
- Identical school names with different programs remain separate candidates (`test_program_rows_are_distinct`).
- An unreadable scan or absent table yields a manual-review state, not invented rows (`test_missing_table_needs_review`).
- A rule from an unrelated PDF cannot enter another session (`test_document_review_is_scoped`).

---

### Task 1: Validate upload before cloud analysis

**Files:** Implement `backend/src/exangent/api/routes/documents.py` and `backend/src/exangent/services/document_ingestion.py`; extend `backend/src/exangent/adapters/store.py`; add `backend/tests/test_document_ingestion.py` and `backend/tests/test_api.py`.

**Interfaces:** `validate_pdf(content: bytes, filename: str, existing_pages: int) -> PdfInfo` returns sanitized filename and page count or a typed validation error. `POST /api/sessions/{id}/documents` accepts one multipart file, returns `{document_id, status, candidates}`; `GET /api/sessions/{id}/documents/{doc_id}/file` streams only that session's PDF.

- [x] Write tests for PDF magic bytes, invalid/truncated PDF, page and file caps, filename traversal, cross-session file access, concurrent quota enforcement, and unknown legacy page counts.
- [x] Run targeted tests; confirm validation and route cases fail.
- [x] Implement validation and local storage. Fail before calling Azure on invalid input; return 503 with a named missing-service cause if live analysis cannot start.
- [x] Rerun targeted tests and full backend suite.

### Task 2: Preserve Document Intelligence table structure

**Files:** Implement `backend/src/exangent/adapters/azure/document_intelligence.py` and `backend/src/exangent/services/document_ingestion.py`; add synthetic Azure-result fixtures to `backend/tests/test_document_ingestion.py`.

**Interfaces:** `analyze_pdf(content: bytes) -> AnalyzedDocument` wraps `begin_analyze_document("prebuilt-layout", ..., output_content_format="markdown")`. `normalize_candidates(analysis, document_id, filename) -> list[Candidate]` maps header, row, cell span, page, original language text, notes, quota, and optional PDF hyperlink. IDs use document/page/row/program, not just school name.

- [x] Write tests for the NCU-style columns, merged country cells, repeated headers, duplicate NTU program rows, quota text `不限`, and an IELTS sub-score kept within its row.
- [x] Run the tests and confirm missing normalization behavior.
- [x] Implement the adapter and conservative normalization. If a row cannot be assigned unambiguously, include its raw cells in review issues rather than guessing.
- [x] Rerun targeted tests and the full backend suite.
- [ ] Manually inspect representative rows from both NCU PDFs when live Azure is available; fixed synthetic responses do not prove Azure extraction fidelity.

### Task 3: Draft and confirm eligibility rules

**Files:** Extend `backend/src/exangent/domain/models.py`, `backend/src/exangent/services/document_ingestion.py`, `backend/src/exangent/adapters/store.py`; implement review route in `backend/src/exangent/api/routes/documents.py`.

**Interfaces:** `draft_rules(raw_text, evidence) -> list[Requirement]` uses schema-constrained information extraction to propose only typed rules supported by the evaluator. Unsupported or ambiguous clauses become `field="unparsed"` with the exact quoted text. This PDF-rule extraction is separate from the applicant's free-text preference extraction in plan 03. `PUT /api/sessions/{id}/documents/{doc_id}/review` accepts corrected candidate rows plus notice-wide home rules; only confirmed rows become eligible for research.

- [x] Write tests that `B2 English or B2 French`, faculty restrictions, and notice-wide grade rules retain source and unresolved alternatives; test review edits, deletions, and session isolation.
- [x] Run tests and confirm failure for absent review behavior.
- [x] Implement schema-constrained LLM drafts behind an adapter and a deterministic validation pass; never accept an uncited rule, hallucinated school, or preference text as a qualification rule. Save reviewed rows and invalidate derived results after an edit.
- [x] Rerun targeted and full backend tests. Confirm reviewed data can be listed by the frontend through the upload/review response; actual UI wiring remains in plan 05.

**Completion evidence:** Upload, parsing, manual correction, and review status work against fixed fixtures. Real NCU Azure extraction is a separate acceptance item in plan 05.
