# Step 5 Live Activity Timeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show each selected school's actual Step 5 research actions as they happen, while keeping school details locked until that school's research finishes.

**Architecture:** Persist bounded events in each existing detail job's JSON data. Deep research emits search and source review activity independently of topic outcomes; the service records preparation, summary, and terminal state. The existing progress component reads these events and falls back to topic outcomes for old jobs.

**Tech Stack:** Python/FastAPI/SQLite/Pytest, React/TypeScript/Vitest.

**Spec:** `docs/superpowers/specs/2026-11-18-step5-live-activity-timeline-design.md`

## Global Constraints

- Preserve the existing Step 5 job and API architecture; add no table or endpoint.
- Retain per-school reveal only after `complete` or `partial`.
- Describe actual actions only; distinguish searched pages from accepted sources and reused data from a new search.
- Keep all work in the current worktree. Do not start the backend or commit.

## Review Focus

- A missing activity array from an old job should still display saved topic outcomes (Task 2 test).
- Two concurrent schools must not share events (Task 1 test).
- A retried job must lose the failed attempt's events (Task 1 test).
- A detail poll from an earlier job or earlier timestamp must not replace newer comparison progress (Task 2 test).
- Search and summary failures must appear as failures rather than completed research (Task 1 tests).

---

### Task 1: Persist Actual Per-School Research Activity

**Files:**
- Modify: `backend/src/exangent/services/deep_school_research.py`
- Modify: `backend/src/exangent/services/school_detail.py`
- Modify: `backend/src/exangent/adapters/school_store.py`
- Test: `backend/tests/test_school_detail.py`

**Interfaces:**
- `DeepSchoolResearcher.__call__(candidate, school_id, progress=None, activity=None)`; activity receives `(stage, status, detail)`.
- Each job exposes `activity: list[{stage,status,detail,created_at,updated_at}]`, `current_activity`, and `updated_at` through `_job_response`.

- [x] Add tests for real search/review/result sequence, reusing today's search, accepted source counts, summary and job failure, retry reset, and independent schools.
- [x] Run focused Pytest cases; confirm they fail because activity is absent.
- [x] Implement bounded upsert events in the existing job data, deep researcher callbacks, summary and terminal events, retry reset, and response fields.
- [x] Run focused Pytest cases and the school detail test module; confirm green.

### Task 2: Render the Live Timeline

**Files:**
- Modify: `frontend/src/api/client.ts`
- Modify: `frontend/src/components/SchoolResearchProgress.tsx`
- Modify: `frontend/src/style.css`
- Test: `frontend/tests/school-detail.test.tsx`

**Interfaces:**
- Consume `SchoolDetailResearchProgress.activity`, `.current_activity`, `.updated_at`, and `.job_id` from Task 1.
- Keep `SchoolResearchProgress` props unchanged.

- [x] Add tests for an active school's expanded chronological events and current activity, old job fallback, stale poll protection, and completed school's collapsed history.
- [x] Run focused Vitest cases; confirm missing timeline fails.
- [x] Implement typed event rendering, per-school open state, status labels, source counts from topic outcomes, and responsive layout.
- [x] Run focused Vitest cases and the school detail test file; confirm green.

### Task 3: Verify the Integrated Change

**Files:**
- Review: files in Tasks 1 and 2; update this plan's checkboxes.

- [x] Run relevant backend tests, frontend tests, frontend build, and inspect their outputs.
- [x] Inspect the diff and worktree for unrelated modifications; preserve pre-existing Step 4 changes.
- [x] Report what is verified and what remains unverified without claiming live browser acceptance.
