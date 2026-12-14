# General Preference Clarification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Save every preference expressed during Step 3 clarification, let the applicant resolve each pending item, and include every confirmed item in Step 4 research and scoring.

**Architecture:** Extend the existing JSON-backed advisor state and Foundry proposal with item-level pending preferences. Validate every proposed quote against the PII-redacted answer; keep uncovered preference text pending for review. Reuse the existing confirmed factor, research intent, AI estimate, and weighted ranking pipeline.

**Tech Stack:** FastAPI, Pydantic, SQLite JSON state, Azure Language/Foundry, React/TypeScript, pytest, Vitest.

**Spec:** `docs/superpowers/specs/2026-11-30-general-preference-clarification-design.md`

## Global Constraints

- Keep the current React, FastAPI, Azure Language, Foundry, source-verification, and SQLite architecture.
- Research only Step 2 selected schools. Only confirmed factors affect Step 4.
- Keep city living-cost UI as monthly total only; do not invent precise rank, cost, or links.
- Preserve unrelated worktree changes. Do not stage, commit, merge, push, or restart the user's backend.

## Review Focus

- Mixed clarification answer with a budget factor and an omitted ranking phrase must retain both; Task 1 tests this.
- Explicit “沒有其他” and applicant facts must not become subjective preferences; Task 1 tests this.
- An old state containing only `unresolved: list[str]` must load as pending entries; Task 1 tests this.
- Two `other` preferences must be editable and removable independently; Task 2 tests this.
- The thirteenth confirmed preference must receive a research intent; Task 3 tests this.

---

### Task 1: Persist and resolve pending preference items

**Files:**
- Modify: `backend/src/exangent/domain/models.py`
- Modify: `backend/src/exangent/adapters/azure/foundry_agent.py`
- Modify: `backend/src/exangent/services/advisor.py`
- Create: `backend/src/exangent/services/preference_clarification.py`
- Test: `backend/tests/test_advisor.py`

**Interfaces:**
- Produce: `PendingPreference(id, original_text, latest_text, follow_up_count)` in `PreferenceDraft.pending_items`, `PreferenceDraft.active_pending_id`, `AdvisorAgentProposal.pending_preference_quotes` and `non_preference_quotes`.
- Consume: exact quote substrings from the current PII-redacted answer; only validated factors become confirmed candidates.

- [ ] Write tests for one vague preference, mixed clarification, multiple pending phrases, omission fallback, no-other/PII exclusions, and legacy unresolved migration.
- [ ] Run `backend/.venv/bin/python -m pytest backend/tests/test_advisor.py -q` and confirm the new tests fail for missing behavior.
- [ ] Implement additive models, proposal schema/prompt, redacted-quote validation, active-item resolution, and deterministic pending fallback. Maintain `unresolved` as a legacy projection.
- [ ] Run the same test file and confirm it passes.

### Task 2: Item-level confirmation and Step 3 controls

**Files:**
- Modify: `backend/src/exangent/domain/models.py`
- Modify: `backend/src/exangent/services/advisor.py`
- Modify: `backend/src/exangent/api/routes/advisor.py`
- Modify: `frontend/src/api/client.ts`
- Modify: `frontend/src/App.tsx`
- Modify: `frontend/src/components/AdvisorInterview.tsx`
- Test: `backend/tests/test_advisor.py`
- Test: `frontend/tests/advisor.test.tsx`

**Interfaces:**
- Produce: version-checked item operations: accept pending phrase as subjective `other`, remove pending item, remove factor by stable ID, revise factor by stable ID; reject summary confirmation while pending items remain.
- Consume: Task 1 `pending_items` and stable factor IDs.

- [ ] Add failing backend and frontend tests for item controls, original quote/subjectivity display, summary gate, stale revisions, and two independent `other` factors.
- [ ] Run focused pytest and Vitest; confirm relevant new tests fail.
- [ ] Implement item endpoints, state revision/invalidation, client types and controls.
- [ ] Run focused pytest and Vitest; confirm passes.

### Task 3: Research and score every confirmed preference

**Files:**
- Modify: `backend/src/exangent/services/preference_research.py`
- Modify: `backend/src/exangent/services/preference_estimate.py`
- Modify: `backend/src/exangent/domain/preference_research.py` only if batch contract requires it.
- Test: `backend/tests/test_preference_research.py`
- Test: `backend/tests/test_preference_estimate.py`
- Test: `backend/tests/test_exploration_ranking.py`

**Interfaces:**
- Consume: all `confirmed_preference_factors`, in consecutive batches of at most 12 per planner request.
- Produce: one `ResearchIntent` for each confirmed preference, including `other`; source-grounded estimates retain verified quotes, `general_knowledge` has visible uncertainty, and unknown remains neutral with separate coverage.

- [ ] Add failing tests for thirteen factors and AI uncertainty labeling, plus the ranking/budget regression.
- [ ] Run focused pytest; confirm new tests fail.
- [ ] Implement bounded batching and estimate validation with no invented evidence.
- [ ] Run focused pytest; confirm passes.

### Task 4: Verify integration and preserve acceptance boundaries

**Files:**
- Test: existing backend and frontend suites; build and static checks.

**Interfaces:**
- Produce: local test/build evidence and explicit limits for live Foundry/Azure/browser acceptance.

- [ ] Run `backend/.venv/bin/python -m pytest backend/tests -q`.
- [ ] Run `backend/.venv/bin/ruff check backend/src backend/tests` if Ruff is present.
- [ ] Run frontend tests and build using scripts in `frontend/package.json`.
- [ ] Run `git diff --check` and review changed files for unrelated edits.

## Execution record (2026-11-30)

- Tasks 1–3 were implemented in the current worktree because the authorized Azure Speech, translation, and city-cost changes are already present there. Existing unrelated edits were preserved; no Git staging or commit was performed.
- The related backend tests passed (32 advisor/adapter tests and 146 research, estimate, ranking, and exploration tests). The related frontend tests passed (51 tests), and the production build passed. A PII-redacted clause is retained for user review when its classification remains uncertain; there is no deterministic guarantee that every natural-language sentence has one unique clause boundary.
- The final full backend run had 861 passing and 11 failing tests in legacy introduction, GPA, grounded-answer prompt, and citation paths. The full frontend run had 161 passing and 2 failing tests in CEFR source-link and reset-session source-link paths. These failures were not changed as part of this preference feature.
- Ruff passed for the files changed by this feature, while the repository-wide check reported 23 issues in other files. The frontend production build and `git diff --check` passed.
- Live Foundry, Azure Language, and browser acceptance with an existing user session remain unverified; the user's backend was not restarted.

