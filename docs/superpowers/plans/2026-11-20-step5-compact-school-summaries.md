# Step 5 Compact School Summaries Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Simplify the Step 5 comparison table, show LLM summaries when the topic has source facts, and keep source references at the page footer.

**Architecture:** Reuse existing comparison and detail APIs, school-list qualification checks, and footer source index. Relax citation-ID matching only for Step 5 detail summaries; keep Step 4 summary validation and eligibility/ranking logic unchanged. Remove inline citation rendering and comparison-table status/source columns.

**Tech Stack:** React 19, TypeScript, Vitest, FastAPI service layer, Pydantic models, pytest.

**Spec:** `docs/superpowers/specs/2026-11-20-step5-compact-school-summaries-design.md`

## Global Constraints

- The comparison table columns are `學校｜資格摘要｜課程｜住宿｜完整月預算｜交通｜學生支援`.
- A qualification cell shows concise language/major checks such as `語言符合・科系不限`; it does not show generic eligibility or data-status labels.
- A Step 5 summary is displayable only when the same topic has at least one source fact; citation-ID mismatches do not hide the generated text.
- Keep Step 4 summary validation, ranking weights, qualification checks, search, and research topics unchanged.
- Keep the footer source list and source opening links; remove inline `[n]` references from the table and detail content.
- Preserve existing worktree changes; do not start the user's backend, stage, or commit files.

## Review Focus

- A summary has no usable citation IDs but its topic has facts: show the text; cover in Task 1 and Task 3.
- A topic has no source facts: do not show generated text; cover in Task 1.
- A table school has qualification checks but no comparison summary: show the check text and a short missing-summary placeholder; cover in Task 2.
- A selected school is still researching: do not repeat progress status in every table cell; use one row-level placeholder; cover in Task 2.
- Chat history has citations absent from the detail source list: hide inline IDs but preserve the deduplicated source in the footer; cover in Task 3.

---

### Task 1: Accept Step 5 summaries when topic facts exist

**Files:**
- Modify: `backend/src/exangent/domain/school_summary.py`
- Modify: `backend/src/exangent/services/school_summary.py`
- Modify: `backend/src/exangent/services/school_detail.py`
- Test: `backend/tests/test_school_summary.py`
- Test: `backend/tests/test_school_detail.py`

**Interfaces:**
- Consumes: `SchoolDetailSummaryDraft.sections` (`field`, `text`, optional or imperfect `fact_ids`) and the existing selected facts grouped by field.
- Produces: A Step 5 summary section that may have an empty `fact_ids` list but is accepted only when its field has at least one eligible fact. The Step 4 `SummarySentence` validation remains strict, and comparison rows no longer reject longer or English-heavy Chinese summary text.

- [x] **Step 1: Add tests for summary text with missing or mismatched citation IDs**

Add `test_detail_summary_accepts_fact_bearing_topic_with_missing_or_mismatched_citations`, parameterized with absent, unknown, and cross-field IDs. Assert that the field text is retained and the result is `ready`. In `test_school_detail.py`, add `test_comparison_keeps_long_fact_backed_topic_summary` showing that a summary longer than 180 characters or containing multiple English names is returned as the topic summary. Keep the existing no-facts test and assert the generator is not called and the result remains `insufficient`. Correct the existing identity-scope answer fixture to generate Traditional Chinese, which is required by the existing answer contract, so the full detail test file can verify citation scoping.

- [x] **Step 2: Run the new summary tests and confirm the citation cases fail**

Run: `cd backend && .venv/bin/pytest tests/test_school_summary.py tests/test_school_detail.py -k 'missing_or_mismatched_citations or without_facts or long_fact_backed_topic_summary' -q`

Expected: FAIL because the draft schema and detail validator currently require valid same-field IDs.

- [x] **Step 3: Add a detail-only summary model and loosen the detail validator**

Add a detail-only `DetailSummarySentence` model with an empty-by-default `fact_ids` list, use it for both `DetailSummarySection` and `SchoolSummaryResult.sections`, and leave Step 4 `SummarySentence` unchanged. In `summarize_detail`, accept a non-empty section when at least one eligible fact exists for that section's field; retain valid same-field IDs when present and store an empty list when none match. Preserve the existing minimum-text and forbidden eligibility-claim checks. Do not alter `_sentence_supported()` or `summarize()`.

- [x] **Step 4: Invalidate cached Step 5 detail summaries**

Bump `DETAIL_SUMMARY_VERSION` in `school_summary.py` so previously rejected LLM responses are regenerated under the new detail-only rule.

- [x] **Step 5: Remove the comparison-summary length and language display gates**

In `school_detail.py`, leave the comparison summary empty when a topic has facts but no generated text; the table supplies its concise `尚無摘要` placeholder. Remove the 180-character and Chinese-character checks so a fact-backed Step 5 summary is returned to the comparison table as generated.

- [x] **Step 6: Run the focused summary and comparison tests**

Run: `cd backend && .venv/bin/pytest tests/test_school_summary.py tests/test_school_detail.py -q`

Expected: PASS, including strict Step 4 tests, relaxed Step 5 citation cases, comparison summary passthrough, and no-facts behavior.

### Task 2: Make the comparison table show concise summaries

**Files:**
- Modify: `frontend/src/components/SchoolComparison.tsx`
- Modify: `frontend/src/components/SchoolDetail.tsx`
- Modify: `frontend/src/style.css`
- Test: `frontend/tests/school-detail.test.tsx`

**Interfaces:**
- Consumes: Existing `SchoolComparisonResponse`, `RankedExplorationSchool.school_list_fit`, topic summaries, and monthly budget estimates.
- Produces: A seven-column comparison table with concise qualification/content cells and no source-select callback.

- [x] **Step 1: Update comparison tests for the seven-column table and direct summaries**

Update the comparison fixture/test to assert the headers are `學校`, `資格摘要`, `課程`, `住宿`, `完整月預算`, `交通`, and `學生支援`. Assert the qualification cell contains the concise language and major checks without preliminary/data-status labels; assert topic text is visible without `已有資料`, `僅供參考`, source links, partial prices, city indices, or research-age labels. Cover missing summaries and a not-ready school row.

- [x] **Step 2: Run the focused comparison tests and confirm they fail**

Run: `cd frontend && npm test -- tests/school-detail.test.tsx -t 'comparison|qualification'`

Expected: FAIL because the table currently renders extra columns, status labels, and source links.

- [x] **Step 3: Render the compact table and remove source navigation from its cells**

In `SchoolComparison.tsx`, render the seven specified columns. Show language/major check labels directly in `資格摘要`, with `尚無資格摘要` when no checks exist. Render topic summaries without status, year, or source anchors; use a short placeholder when a summary is absent. Keep only the complete monthly budget or existing Step 4 budget estimate as a concise amount, without generic status or source copy. Replace repeated not-ready cell labels with one row-level placeholder, update the table intro copy to describe summaries, and remove the unused `onSourceSelect` prop and its `SchoolDetail.tsx` wiring.

- [x] **Step 4: Update comparison layout for the reduced column count**

In `style.css`, reduce the comparison table's minimum width and preserve horizontal scroll and keyboard focus behavior for narrow screens.

- [x] **Step 5: Run the focused comparison tests**

Run: `cd frontend && npm test -- tests/school-detail.test.tsx -t 'comparison|qualification'`

Expected: PASS with exactly seven headers, concise content, and no removed status/source columns or links.

### Task 3: Show fact-backed LLM text and remove inline references

**Files:**
- Modify: `frontend/src/components/SchoolDetail.tsx`
- Test: `frontend/tests/school-detail.test.tsx`

**Interfaces:**
- Consumes: `detail_summary.sections`, topic facts, conversation citations, and the existing footer source index.
- Produces: Detail prose without inline source numbers; source records remain available in the footer.

- [x] **Step 1: Add tests for fact-backed summaries and footer-only sources**

Add a detail fixture with a generated topic summary whose `fact_ids` do not map to the displayed facts, but whose topic has at least one source fact. Assert that the LLM text is displayed. Assert that no `[n]` citation links appear in the school header, topic summaries, exchange-program card, cost section, or conversation log; assert the source title and excerpt remain in `資料來源與原文`. Update existing chat/source-anchor tests to expect no inline citation link.

- [x] **Step 2: Run the focused detail tests and confirm they fail**

Run: `cd frontend && npm test -- tests/school-detail.test.tsx -t 'summary|footer|citation|comparison'`

Expected: FAIL because topic rendering currently requires mapped citations and detail sections render inline source links.

- [x] **Step 3: Display a generated summary when its topic has source facts**

In `TopicSection` and the exchange-program summary, display non-empty LLM text when the corresponding topic has at least one eligible source fact. Do not require exact fact-ID mapping or the current Chinese-length heuristic. The exchange-program condition row should point to the summary whenever the summary is displayed, even if no citation ID maps to the program source. Keep the no-source-facts placeholder and preserve the footer source collector.

- [x] **Step 4: Remove inline source links while retaining the footer index**

Remove source-number rendering from the school header, topic summaries, program cards, cost facts, and conversation answers. Replace the header sentence about jumping by number with a short note that sources are listed at the bottom. Preserve the existing footer source grouping, deduplication, source anchors, external URLs, PDF links, and excerpts. Remove the now-unused inline source navigation state/effect and helpers/imports, but keep `schoolSourceAnchor()` for footer entry IDs and keep conversation citations in the footer collector.

- [x] **Step 5: Run all school-detail tests**

Run: `cd frontend && npm test -- tests/school-detail.test.tsx`

Expected: PASS, including fact-backed summary display, hidden inline citation IDs, footer source retention, school switching, and comparison behavior.

### Final Verification

- [x] Run: `cd backend && .venv/bin/pytest tests/test_school_summary.py -q`
- [x] Run: `cd backend && .venv/bin/pytest tests/test_school_detail.py -q`
- [x] Run: `cd frontend && npm test -- tests/school-detail.test.tsx`
- [x] Run: `cd frontend && npm run build`
- [x] Review `git diff` and `git status --short`; confirm only planned files changed and leave all changes unstaged and uncommitted.
