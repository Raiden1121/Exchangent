# Step 5 Qualification and Summary Display Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Step 5 show one concise preliminary qualification result with PDF language/major checks, display grounded LLM summaries, and keep detailed source material in the page footer.

**Architecture:** Reuse the existing `RankedExplorationSchool.school_list_fit` checks in the comparison UI and keep the current home-rule result as fallback. Relax validation only for Step 5 detail summaries while preserving source IDs, same-topic checks, and Step 4 validation. Consolidate topic and conversation citations into the existing footer source index.

**Tech Stack:** React 19, TypeScript, Vitest, FastAPI service layer, Pydantic models, pytest.

**Spec:** `docs/superpowers/specs/2026-11-20-step5-qualification-summary-display-design.md`

## Global Constraints

- A qualification outcome based on the school-list PDF remains explicitly preliminary.
- LLM text must cite existing facts from the same topic; no facts or no valid citations means no generated summary is displayed.
- Source excerpts and links are consolidated in the existing footer; no duplicate source blocks remain under individual topics.
- Keep Step 4 summary validation, ranking weights, profile facts, and PDF parsing rules unchanged.
- Preserve existing worktree changes; do not stage or commit files.

## Review Focus

- A school without `school_list_fit` still shows its existing home-rule result; test the fallback row label.
- A PDF with an unrestricted major or an unknown language condition shows concise, correctly scoped check labels; test `科系不限` and `語言待核對` together.
- A summary with no citation IDs, unknown IDs, or cross-topic IDs is rejected; test each invalid citation case.
- A conversation cites a source absent from the stored school source list; test that the citation is added once to the footer and links to its footer entry.
- A topic has stale facts but no usable summary; test that the exact removed warning is absent while the source excerpt remains available at the footer.

---

### Task 1: Show the school-list qualification as one concise result

**Files:**
- Modify: `frontend/src/components/SchoolComparison.tsx`
- Modify: `frontend/src/components/SchoolDetail.tsx`
- Test: `frontend/tests/school-detail.test.tsx`

**Interfaces:**
- Consumes: `RankedExplorationSchool.school_list_fit` (`status`, `checks`) passed through the existing `rankedSchools` prop.
- Produces: One qualification cell per completed school. Prefer `school_list_fit.status` when present; otherwise retain `SchoolComparisonResponse.schools[].home_status`.

- [x] **Step 1: Add a failing comparison test for the merged PDF result**

In `frontend/tests/school-detail.test.tsx`, add a ranking fixture for a school whose comparison `home_status` is `unknown` and whose `school_list_fit.status` is `met`. Include a met language check and a met major check whose reason is `科系不限。`. Assert the qualification cell shows `本校資格初步符合`, `語言：符合`, and `科系不限`, and does not show the conflicting pending label.

- [x] **Step 2: Run the focused test and confirm it fails**

Run: `cd frontend && npm test -- tests/school-detail.test.tsx -t "merged PDF qualification"`

Expected: FAIL because the table currently ignores `school_list_fit` and only renders `home_status`.

- [x] **Step 3: Add fallback and missing-rule coverage**

Add assertions that an unknown language check renders `語言：待核對`, an unrestricted major renders `科系不限`, a school with no `school_list_fit` retains the existing home-rule label, and a loaded school-list result suppresses the duplicate `缺少本校甄選公告` banner.

- [x] **Step 4: Implement the compact single-cell result**

In `SchoolComparison.tsx`, resolve the displayed qualification from `school_list_fit.status` first and fall back to `home_status`. Map `met`/`unmet`/`unknown` to explicitly preliminary qualification labels. Render language and major check labels from their statuses, using `語言：符合／不符／待核對`, `語言不限`, and `科系不限／符合／不符／待核對`; do not expose the PDF check's long `reason` text. In `SchoolDetail.tsx`, hide the missing-home-rule banner only when the selected ranked school has a `school_list_fit` result.

- [x] **Step 5: Run the focused comparison tests**

Run: `cd frontend && npm test -- tests/school-detail.test.tsx -t "qualification|home notice"`

Expected: PASS for the merged PDF result, status labels, fallback, and duplicate-banner behavior.

### Task 2: Accept grounded Step 5 summaries with modest paraphrase differences

**Files:**
- Modify: `backend/src/exangent/services/school_summary.py`
- Modify: `backend/src/exangent/adapters/azure/school_summarizer.py`
- Test: `backend/tests/test_school_summary.py`

**Interfaces:**
- Consumes: `SchoolDetailSummaryDraft.sections`, including each section's `field`, `text`, and `fact_ids`.
- Produces: A detail-only `_detail_sentence_supported(section, by_id)` validator; the existing `_sentence_supported()` remains the Step 4 validator.

- [x] **Step 1: Add a failing test for a cited paraphrase with a changed number or named token**

Add tests using valid same-field facts where the concise Chinese summary varies one number or named token, mentions a related topic word, or contains many English names. Assert each cited section is retained.

- [x] **Step 2: Add regression tests for invalid citations and absent facts**

Add `test_detail_summary_rejects_empty_or_invalid_citations` (parameterized if useful). Assert a section with no `fact_ids`, an ID absent from the submitted facts, or an ID whose fact belongs to another field is omitted and cannot make the result `ready`. Add a no-facts detail-summary test asserting `insufficient`, no sections, and no generator call. The model schema already requires at least one ID, and the service already rejects unknown and cross-topic IDs; these cases protect existing safeguards while the detail validator is refactored.

- [x] **Step 3: Run the new backend tests and confirm they fail**

Run: `cd backend && .venv/bin/pytest tests/test_school_summary.py -k 'same_field_fact_when_paraphrase or many_english_names or detail_adapter_receives_reference' -q`

Expected: FAIL because the detail validator rejects valid same-field wording that mentions a related topic, English-heavy Chinese text is filtered, and the prompt does not yet require every field with facts.

- [x] **Step 4: Implement detail-only grounded validation and invalidate old cache rows**

Add `_detail_sentence_supported(section, by_id)` in `school_summary.py`. Require at least one citation ID, require every ID to exist and point to the section's own field, keep the minimum Chinese-text and forbidden-eligibility-claim checks, and omit exact number, proper-name, currency-symbol, English-ratio, and cross-topic-keyword matching. Require the prompt to produce one section for every field with supplied facts. Use this only in `summarize_detail`; leave `_sentence_supported()` and `summarize()` unchanged. Bump `DETAIL_SUMMARY_VERSION` to invalidate summaries rejected by the prior checks.

- [x] **Step 5: Run focused and full summary-service tests**

Run: `cd backend && .venv/bin/pytest tests/test_school_summary.py -q`

Expected: PASS, including existing Step 4 rejection tests, no-facts behavior, detail caching, and the new citation/paraphrase tests.

### Task 3: Put source details at the footer and simplify progress/citation display

**Files:**
- Modify: `frontend/src/components/SchoolDetail.tsx`
- Modify: `frontend/src/components/SchoolResearchProgress.tsx`
- Test: `frontend/tests/school-detail.test.tsx`

**Interfaces:**
- Consumes: Detail facts and source records plus `SchoolConversationMessage.citations`.
- Produces: A footer source index that preserves the existing `detail.sources` order, adds linked upload and program PDF excerpts, then appends deduplicated conversation-only citations; chat references are compact numbered links to that index.

- [x] **Step 1: Add failing source-placement and citation tests**

Extend `frontend/tests/school-detail.test.tsx` to assert that topic sections contain no `.school-topic-originals` disclosure and do not contain the exact warning `部分來源年份未明或較早，僅供參考；實際資訊請以來源頁面為準。`; assert the cited fact excerpt remains in `資料來源與原文`. Add a conversation history citation whose `source_id` is absent from `detail.sources`; assert the answer shows only a compact numbered link, the citation title/excerpt appear in the footer, and repeated references to that citation create only one footer entry. Update the existing PDF-language test so it asserts the concise language result remains in the program card, raw PDF text is absent there, and that text appears in the footer. Add a linked upload whose record is absent from `detail.sources` and assert it remains available in the footer after removing the top linked-materials list.

- [x] **Step 2: Add a failing skipped-activity label test**

Render a research activity with status `skipped` and assert the UI says `略過` and does not say `重用或略過`.

- [x] **Step 3: Run the focused tests and confirm they fail**

Run: `cd frontend && npm test -- tests/school-detail.test.tsx -t "footer|citation|skipped|stale-source"`

Expected: FAIL because topic source expanders and the warning are currently rendered, chat citations include titles beside answers, and `skipped` has the combined label.

- [x] **Step 4: Consolidate citations and remove duplicate inline source blocks**

In `SchoolDetail.tsx`, remove the exact stale-source warning and topic/program raw-source expanders; keep concise source-number links and keep full excerpts in the footer. Replace inline PDF language/notes disclosure with the existing concise condition text and a source-number link. Remove the top linked-materials list because it duplicates source metadata already present in the footer. Build the footer entries from `detail.sources`, `linked_materials`, program PDF language/notes, and conversation citations, deduplicating by source ID or stable URL/document-page identity while preserving stored source numbering. Render chat citations as `[n]` links to the matching footer anchor; do not put titles, URLs, or excerpts beside the answer. Update the fallback summary status text to direct users to the footer instead of a removed expander.

- [x] **Step 5: Rename the skipped activity label**

In `SchoolResearchProgress.tsx`, map `skipped` to `略過`; retain reuse descriptions in activity details where the backend explicitly reports reuse.

- [x] **Step 6: Run all school-detail UI tests**

Run: `cd frontend && npm test -- tests/school-detail.test.tsx`

Expected: PASS, including footer ordering, source anchors, citation deduplication, the removed warning, and skipped activity wording.

### Final Verification

- [x] Run: `cd backend && .venv/bin/pytest tests/test_school_summary.py -q`
- [ ] Run: `cd frontend && npm test`
- [x] Run: `cd frontend && npm run build`

Expected: All commands pass. Review `git diff` and `git status --short` to confirm only the planned files changed and the pre-existing worktree edits remain intact; leave all changes unstaged and uncommitted.


Verification note: The initial implementation passed its focused tests but the screenshot still showed source-backed topics hidden. Follow-up regression tests reproduced two remaining rejection paths: an overview paragraph mentioning courses was rejected by `_TOPIC_CITATIONS`, and a Chinese language summary with multiple test names was rejected by the English-letter ratio in both backend and frontend. The LLM prompt also permitted omitting fact-bearing fields. The follow-up keeps valid same-field citation checks and the unsupported-eligibility guard, removes these display gates, asks for every fact-bearing field, and bumps the cache version to 8. Verification: detail-summary tests 20 passed; Step 5 UI tests 33 passed; frontend build passed. Full backend suite: 800 passed, 12 failed in existing advisor/API/rule-drafting/RAG tests. Full frontend suite: 142 passed, 1 failed in the existing CEFR source-link expectation in `tests/recommendations.test.tsx`.
