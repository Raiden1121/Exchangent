# Departure Calendar Year Interview Implementation Plan

> **For agentic workers:** Use `superpowers:executing-plans` task by task. Steps use checkboxes for tracking. Leave all changes in the worktree; do not stage or commit.

**Goal:** Step 3 asks for and stores the departure calendar year while home school, study year, and exchange term remain optional until a reviewed eligibility rule needs them.

**Architecture:** Add `departure_year` to the existing profile and Agent proposal contracts without changing `year` or `term`. Keep fact extraction and evidence checks in their current service modules, interview state transitions in `AdvisorService`, trusted requirement follow-up in eligibility/research, and display in React.

**Tech Stack:** FastAPI, Pydantic, SQLite JSON state, Foundry Agent, React, TypeScript, pytest, Vitest.

**Spec:** `docs/superpowers/specs/2026-11-16-departure-calendar-year-interview-design.md`

## Global Constraints

- Preserve the existing `year` = year of study and `term` = complete exchange term semantics.
- Do not infer calendar departure year from a current year of study, GPA, admission year, or graduation year.
- General Step 3 must not ask home school, study year, or season; a trusted structured requirement may ask them in Step 4.
- Do not start or restart the user's backend. Do not stage, commit, merge, or push.

## Review Focus

- A plain `2027` in the departure-year question is accepted; the same number in GPA context is not (Task 1 test).
- `2027 秋季交換` can populate both calendar year and complete term, but `2027 年出發` cannot populate complete term (Task 1 test).
- A legacy intake pending on its old introduction, school, or study-year question changes safely without dropping a pending retry (Task 2 test).
- Foundry proposing an unneeded school or study-year question cannot create a repeat loop (Task 2 test).
- Official-page keyword text alone cannot demand a study-year or term answer; a trusted structured rule still can (Task 2 test).

---

### Task 1: Profile contract and supported year evidence

**Files:** `backend/src/exangent/domain/models.py`, `backend/src/exangent/services/explicit_facts.py`, `backend/src/exangent/services/advisor_evidence.py`, `backend/src/exangent/adapters/azure/foundry_agent.py`, `backend/tests/test_advisor.py`, `backend/tests/test_api.py`.

**Interfaces:** `ProfileFacts.departure_year: int | None`, `AdvisorFactUpdates.departure_year: int | None`, `AdvisorSlot`/Agent tool schema include `departure_year`; a conservative extractor returns only an explicitly stated exchange departure calendar year. `fact_matches_quote` checks both the whole redacted answer and its literal quote.

- [ ] Write tests: `2027 年出發` and the direct `2027` answer save `departure_year=2027`; `2027 秋季交換` can also save `term`; `目前大二`, `GPA 3.8`, `2027 年畢業`, and a non-departure 2027 cannot save it; the existing study-year rule still sees `year=4`.
- [ ] Run focused tests and confirm each new case fails for the expected missing behavior.
- [ ] Add only the model, schema, extraction, and evidence code needed to pass; require a four-digit calendar year and current-answer evidence.
- [ ] Run the focused tests and targeted Ruff check.

### Task 2: Interview questions, legacy sessions, and trusted follow-up

**Files:** `backend/src/exangent/services/advisor.py`, `backend/src/exangent/services/web_research.py`, `backend/tests/test_advisor.py`, `backend/tests/test_web_rag.py`.

**Interfaces:** `_INTRO_CORE_FIELDS` becomes `major`, `degree`, `departure_year`; `AdvisorService` normalizes only safe legacy intake questions under the existing state snapshot CAS. Step 4 continues to use structured `MissingFieldPrompt` rules for home school, study year, and complete term.

- [ ] Write tests for the new opening and next question, no proactive school/study-year/term question, older introduction/school/study-year pending states, pending retry preservation, and a changed state snapshot conflict.
- [ ] Write tests showing a trusted `year`/`term` rule still creates a Step 4 question, while keyword-only web text does not.
- [ ] Run focused tests and confirm the new assertions fail for the expected behavior.
- [ ] Update opening prompt, Agent context/prompt, question validation, state normalization, and research keyword handling without altering rule evaluation.
- [ ] Run backend tests and targeted Ruff check.

### Task 3: React contract and interview presentation

**Files:** `frontend/src/api/client.ts`, `frontend/src/components/AdvisorInterview.tsx`, `frontend/src/components/AdvisorSummaryMessage.tsx`, `frontend/tests/user-controlled-interview.test.tsx`, `frontend/tests/session.test.tsx`.

**Interfaces:** Frontend `ProfileFacts` and `AdvisorSlot` include `departure_year`; summary shows `出發年份：2027 年` and does not list unknown home school, study year, or term as general missing items. Supplied optional facts remain visible and revisable.

- [ ] Write interaction tests for year display, missing-item wording, supplied optional fields, and a departure-year correction.
- [ ] Run focused Vitest cases and confirm the new expectations fail for the expected UI behavior.
- [ ] Update API types, labels, summary, and correction choices.
- [ ] Run focused Vitest cases and frontend build.

### Task 4: Final verification and documentation consistency

**Files:** `docs/superpowers/specs/2026-11-16-user-controlled-interview-completion-design.md`, `README.md` only where existing copy conflicts with the approved behavior.

- [ ] Align earlier interview docs with this approved revision; keep this design as the source for the new temporal meaning.
- [ ] Run `backend/.venv/bin/pytest backend/tests -q`, targeted Ruff, relevant Vitest, `npm run build` in `frontend`, and `git diff --check`.
- [ ] Inspect `git status --short`; report local test results separately from live Azure/browser acceptance and do not restart the backend.
