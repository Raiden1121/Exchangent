# Step 4 School Summary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show a source-backed Traditional Chinese summary on each Step 4 school card as soon as that school finishes research.

**Architecture:** Keep source extraction and eligibility separate. A summary service reads validated per-school facts, filters low-information and non-current fields, calls an Azure structured-output adapter, validates every sentence's fact IDs and literal claims, and caches accepted summaries by fact content. Exploration saves facts before attempting the summary and updates its ranking revision when the summary arrives.

**Tech Stack:** FastAPI, Pydantic, SQLite, Azure OpenAI, React, TypeScript, Vitest, pytest.

**Spec:** `docs/superpowers/specs/2026-11-17-step4-school-summary-design.md`

## Global Constraints

- Step 2 selected schools remain the only candidate pool; each research batch has at most 20 schools and at most two simultaneous school research workers.
- Summaries never decide home or host eligibility, change ranking scores, or assert that a school is available to apply to.
- Stale or conflicting course and cost facts do not enter summaries or scores. Source dates and page numbers remain visible.
- Existing exploration API routes remain compatible. Do not start the user's backend or commit worktree changes.

## Review Focus

- A search result is a PDF or unrelated school: continue to later citations while keeping source safety checks; Task 1.
- A page contains only navigation text: reject it as summary material; Task 2.
- An LLM invents a number, currency or unsupported name: reject that sentence; Task 2.
- The LLM is unavailable after facts were saved: keep facts and progress, show a safe fallback; Task 3.
- A new source version arrives for a school with a cached summary: regenerate instead of showing the old summary; Task 2.

---

### Task 1: Source selection and fact quality

**Files:** Modify `backend/src/exangent/services/exploration.py`, `backend/src/exangent/services/school_information.py`; test `backend/tests/test_exploration_api.py`, `backend/tests/test_school_information.py`.

**Interfaces:** `SelectedSchoolResearcher._search_public_pages(candidate, school_id) -> None`; `SchoolInformationService.extract_school_facts(school_id, source) -> list[SchoolFact]`.

- [x] Add tests with five citations: PDF, wrong school, then valid page, and assert later valid facts are saved and wrong-school text is excluded.
- [x] Run focused tests and confirm failure.
- [x] Try up to five distinct citations, skip obvious PDF URLs, and continue after rejected pages; make at most one bounded topic query if the first search had citations but no supported facts.
- [x] Reject obvious navigation/URL-only proposals before saving facts; keep source identity and excerpt checks.
- [x] Run focused tests and confirm pass.

### Task 2: Verified summary generation and cache

**Files:** Create `backend/src/exangent/domain/school_summary.py`, `backend/src/exangent/services/school_summary.py`, `backend/src/exangent/adapters/azure/school_summarizer.py`; modify `backend/src/exangent/adapters/school_store.py`; test `backend/tests/test_school_summary.py`.

**Interfaces:** `SchoolSummaryService.summarize(school_id: str, school_name: str, facts: list[SchoolFact]) -> SchoolSummaryResult`; `SchoolSummaryService.lookup(school_id: str, facts: list[SchoolFact]) -> SchoolSummaryResult | None`. Result contains `status`, `sentences` (`text`, `fact_ids`), and source fingerprint.

- [x] Add tests for cited Traditional Chinese sentences, unsupported IDs/numbers/names, stale/conflicting facts, empty data, cache hit and cache invalidation.
- [x] Run tests and confirm failure.
- [x] Add strict Pydantic output models and Azure structured-output adapter.
- [x] Add deterministic fact selection and sentence validation; cache only accepted or insufficient results in SQLite by school, fingerprint and prompt version.
- [x] Run focused tests and confirm pass.

### Task 3: Incremental exploration integration

**Files:** Modify `backend/src/exangent/services/exploration.py`, `backend/src/exangent/api/routes/exploration.py` if injection needs it; test `backend/tests/test_exploration_api.py`.

**Interfaces:** Existing `get_job`, `get_ranking`, and `update_weights` paths add optional `summary_status` and `summary` per school; existing fields remain.

- [x] Add tests proving facts are saved before summary completes, a failed summary leaves researched facts intact, and reranking does not call the summarizer.
- [x] Run tests and confirm failure.
- [x] Generate each summary after the school's fact snapshot is persisted, track summary status in that school's outcome, and persist a new ranking revision when a summary is ready.
- [x] Decorate all ranking groups with the cached summary keyed to their current facts.
- [x] Run focused tests and confirm pass.

### Task 4: Step 4 summary card

**Files:** Modify `frontend/src/api/client.ts`, `frontend/src/components/ExplorationRanking.tsx`, `frontend/src/style.css`; test `frontend/tests/exploration-ranking.test.tsx`.

**Interfaces:** `RankedExplorationSchool.summary_status` and `summary` are optional for old sessions; source links derive from cited fact IDs.

- [x] Add tests for immediate per-school Chinese summary, clickable cited sources, no raw fabricated text when summary fails, and old API response compatibility.
- [x] Run focused tests and confirm failure.
- [x] Put summary before source facts, keep detailed facts behind the existing disclosure, and show a concise no-summary state when needed.
- [x] Run frontend tests and build, backend tests, and `git diff --check`.
