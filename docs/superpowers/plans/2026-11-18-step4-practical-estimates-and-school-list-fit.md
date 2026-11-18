# Step 4 Practical Estimates and School List Fit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rank selected schools from all confirmed Step 3 preferences using clearly labeled LLM estimates, and show preliminary school conditions from the reviewed exchange-school PDF.

**Architecture:** Keep `ExplorationService` orchestration and SQLite snapshots. Add a pure school-list evaluator and a structured, bounded LLM preference estimator; let the backend combine per-preference estimates using existing 0–5 weights. Change source counts to distinguish saved records from sources first obtained in this job.

**Tech Stack:** FastAPI, Pydantic, SQLite, Azure OpenAI, React, TypeScript, Vitest, pytest.

**Spec:** `docs/superpowers/specs/2026-11-18-step4-practical-estimates-and-school-list-fit-design.md`

## Global Constraints

- Only Step 2 selected schools and Step 3 confirmed preferences participate.
- The reviewed school-list PDF is Step 4's primary preliminary condition source; other home rules and host pages are separate warnings.
- LLM estimates may use verified public pages and general knowledge, with their origins labeled separately.
- Unknown preference contributions are neutral 0.5 with separate coverage; all unknown means no rank.
- No user backend start or restart. Preserve existing worktree changes; no git add, commit, merge, or push.

## Review Focus

- A PDF row saying `適合管院` must not exclude other majors; pin in Task 1 tests.
- A TOEIC 855 estimate near B2 must carry estimated status and avoid inventing exam acceptance; pin in Task 1 tests.
- A model claim citing a source ID but unsupported by that source must not be shown as sourced; pin in Task 2 tests.
- A user preference outside the existing metric enum must still be estimated; pin in Task 3 tests.
- Old saved pages must not appear in the new-source count; pin in Task 5 tests.

---

### Task 1: Preliminary PDF school-list condition evaluator

**Files:** Create `backend/src/exangent/domain/school_list_fit.py`; modify `backend/src/exangent/domain/exploration_ranking.py`, `backend/src/exangent/services/exploration.py`; test `backend/tests/test_school_list_fit.py` and focused exploration API tests.

**Interfaces:** `evaluate_school_list_fit(candidate: Candidate, facts: ProfileFacts) -> SchoolListFit`, where the result carries overall `met|unmet|unknown`, per-clause explanation, source page, and estimated-language warning. `CandidateHomeResult` and `RankedSchool` carry it separately from legacy home screening.

- [x] Write failing tests for B2 language versus TOEIC 855, explicit same-exam threshold, `適合` versus `限`, missing major restriction, unresolved restriction, and missing exam date.
- [x] Run the focused tests and confirm failures.
- [x] Implement the pure evaluator, preserving the PDF row and its page citation; wire it into `ExplorationService._current_selection` and the snapshot while keeping other home rules as separate warnings.
- [x] Run the focused tests and confirm pass.

### Task 2: General preference estimate contract and Azure adapter

**Files:** Create `backend/src/exangent/domain/preference_estimate.py`, `backend/src/exangent/adapters/azure/preference_estimate.py`, `backend/src/exangent/services/preference_estimate.py`; test `backend/tests/test_preference_estimate.py`.

**Interfaces:** `PreferenceEstimateService.estimate(preferences: list[ExplorationPreference], schools: list[SchoolEstimateInput]) -> list[PreferenceEstimate]`. Each estimate has school/preference IDs, `0..1` score or unknown, readable value, reason, `source_grounded|mixed|general_knowledge`, verified source IDs, uncertainty, and optional topic-specific numeric range. Reject extra schools, duplicate pairs, invalid numbers and unsupported source claims; keep unknowns.

- [x] Write failing tests for source-grounded, mixed, and general-knowledge estimates; wrong source IDs, unsupported claims, malformed scores, duplicate IDs, refusal, and topic-specific ranges.
- [x] Run focused tests and confirm failures.
- [x] Implement Pydantic output, Azure structured call, source validation and cache-safe normalization. The LLM receives the entire selected cohort per preference and can use general knowledge without fake citations.
- [x] Run focused tests and confirm pass.

### Task 3: Use all confirmed preferences in the exploration job

**Files:** Modify `backend/src/exangent/services/preference_research.py`, `backend/src/exangent/services/exploration.py`, `backend/src/exangent/domain/exploration_ranking.py`; test `backend/tests/test_preference_research.py`, `backend/tests/test_exploration_api.py`.

**Interfaces:** Existing `PreferenceResearchPlanner.plan` retains the user's original words. `ExplorationService` saves per-school, per-preference estimates in the job and snapshot; selection, preference, model and prompt versions identify the job, while saved source fingerprints invalidate completed results when sources change. Only preference topics from Step 3 cause public research; no fixed metric prevents a score.

- [x] Write failing tests for free-text preference, no cost search for non-cost preference, general-knowledge estimate when web data is partial, reuse on same version, source/version invalidation and per-preference failure retention.
- [x] Run focused tests and confirm failures.
- [x] Integrate estimation after selected-school research, saving results through the existing lease and snapshot path; preserve researched facts and prior successful estimates on partial retries.
- [x] Run focused tests and confirm pass.

### Task 4: Weighted estimated ranking and response

**Files:** Modify `backend/src/exangent/domain/exploration_ranking.py`, `backend/src/exangent/services/exploration.py`; test `backend/tests/test_exploration_ranking.py`, `backend/tests/test_exploration_api.py`.

**Interfaces:** `rerank(snapshot, weights)` combines accepted per-preference scores; unknown has neutral `0.5`, coverage counts only estimated weight, and zero coverage produces no rank. PDF school-list result controls the primary preliminary condition grouping; legacy home result is an independent warning. Weight updates use the saved snapshot only.

- [x] Write failing tests for weighted scores, neutral unknown, all unknown, ties, PDF mismatch, and slider rerank without search or LLM calls.
- [x] Run focused tests and confirm failures.
- [x] Implement snapshot and ranking response changes, maintaining backward reading of older snapshots.
- [x] Run focused tests and confirm pass.

### Task 5: Frontend comparison and honest progress counters

**Files:** Modify `frontend/src/api/client.ts`, `frontend/src/components/ExplorationRanking.tsx`, `backend/src/exangent/services/exploration.py`; test `frontend/tests/exploration-ranking.test.tsx`, `backend/tests/test_exploration_api.py`.

**Interfaces:** Job response exposes `saved_public_sources` and `new_public_sources` for the selected cohort, plus per-school `public_source_count` and `new_public_source_count`; ranking response exposes PDF initial condition and each preference estimate. Cards show estimated rank, evidence origin and uncertainty; cost range only for cost preference, stray partial prices in details.

- [x] Write failing UI/API tests for saved versus current-job sources, initial PDF condition, each preference reason, cost range and no-cost preference.
- [x] Run focused tests and confirm failures.
- [x] Persist each selected school's source-ID baseline when its job starts; derive the new-source count by set difference, then update card/progress copy without hiding currently saved research.
- [x] Run focused tests and confirm pass.

### Task 6: Integration verification and documentation

**Files:** Modify `README.md` only if its Step 4 description becomes stale; test existing backend and frontend suites.

- [x] Run focused tests from Tasks 1–5, then backend full suite, frontend full suite, build, Ruff on changed Python files, and `git diff --check`.
- [x] Inspect failures for old-contract regressions and fix only concrete failures; re-run affected checks.
- [x] Report source changes, test/build results, and limits: no backend start, no real Azure or original-session live acceptance unless separately run by the user.
