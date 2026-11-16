# Agent Guided Interview Questions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let Foundry choose and word follow-up questions from missing applicant information while the backend validates them and requests at most one question repair.

**Architecture:** Keep `AdvisorService` responsible for privacy, state, evidence and scope validation. Pass field-presence metadata to the existing Foundry adapter; inspect the proposal after applying its fact updates. If its next question is invalid, request one question-only proposal without persisting the draft. Keep official requirement prompts as the existing authoritative questions.

**Tech Stack:** FastAPI, Pydantic, Azure Language, Azure AI Foundry Agent, pytest.

**Spec:** `docs/superpowers/specs/2026-11-16-agent-guided-interview-questions-design.md`

## Global Constraints

- Only redacted dialogue reaches Foundry; raw answers remain in local session storage.
- `year` is the year of study at exchange departure; no inferred degree, GPA or eligibility.
- Do not change official requirement prompts, opening introduction, revision prompts, database schema or frontend contracts.
- Each Foundry response has at most one tool call; an invalid question gets at most one separate repair request.
- Do not stage, commit, merge or push worktree changes without the user's request.

## Review Focus

- An answer to `degree` that repeats a major must produce a contextual degree follow-up; test in Task 2.
- An introduction that fills several core fields must keep the Agent's question for a still missing core field; test in Task 2.
- A question about an answered or skipped field must be repaired once or return a retriable error; test in Task 2.
- A PII-containing answer must not leak raw text through repair metadata; test in Task 2.
- A pending official requirement prompt must remain authoritative over Agent questions; test in Task 2.

---

### Task 1: Pass field state to Foundry

**Files:**
- Modify: `backend/src/exangent/services/advisor.py`
- Modify: `backend/src/exangent/adapters/azure/foundry_agent.py`
- Test: `backend/tests/test_advisor.py`

**Interfaces:**
- Produce: `AdvisorService._question_context(state: AdvisorState, skipped: bool) -> dict[str, Any]` with `known_fact_fields`, `missing_core_fields`, `skipped_fields`, and the existing proposal context.
- Consume: `FoundryAgent.next_turn(history: list[dict[str, str]], draft: dict) -> dict[str, Any]`.

- [x] Add a focused test that inspects the fake Agent's context after introduction and skip, checking known, missing and skipped field lists.
- [x] Run the new test and confirm it fails for missing context.
- [x] Implement `_question_context()` and use it in the current Foundry call; update Agent instructions to compute missing core fields again after proposed intro updates and to ask one contextual missing question.
- [x] Run the focused test and confirm it passes.

### Task 2: Preserve valid questions and repair invalid ones

**Files:**
- Modify: `backend/src/exangent/services/advisor.py`
- Test: `backend/tests/test_advisor.py`

**Interfaces:**
- Consume: `AdvisorAgentProposal` and Task 1's `_question_context()`.
- Produce: a question validation and one-repair path that returns the Agent's `question` and `question_field` only when valid; repair proposals may supply no fact or preference updates.

- [x] Add focused tests for exact Agent wording, missing core choice, repeated major on a degree answer, answered or skipped fields, two-part questions, repair exhaustion, redacted repair input, turn limit, and official prompt priority.
- [x] Run these tests and confirm they fail against fixed-question overrides.
- [x] Remove `_INTRO_CORE_QUESTIONS` use and other general intake fixed-question replacement; validate the post-update question field, one-question limit and complete state. Call Foundry once more only for a question repair, with sanitized metadata and strict rejection of new facts or preferences. Keep the existing retriable-error path on repair failure.
- [x] Run the focused tests and confirm they pass.
- [x] Run `backend/.venv/bin/pytest backend/tests/test_advisor.py -q` and report results separately from any pre-existing failures.

### Task 3: Verify the workflow and document the result

**Files:**
- Modify: `docs/superpowers/README.md`
- Modify: `docs/superpowers/specs/2026-11-16-free-introduction-interview-design.md`

**Interfaces:**
- Consume: Task 1 and 2 behavior and test output.

- [x] Update the older introduction spec and plan index to point to the Agent-guided behavior, removing the obsolete fixed-question description.
- [x] Run focused tests once after documentation changes and inspect `git diff --check` plus `git status --short`.
- [x] Report implementation, tests, and any live Azure checks separately. Do not claim Azure acceptance from fake-Agent tests.

## Execution record (2026-11-16)

- Implemented in the existing worktree without staging or committing.
- Focused Agent question, repair, redaction and official prompt checks passed with synthetic data.
- Backend suite after the 2026-11-16 degree-answer fix: 273 passed, 9 existing failures. `git diff --check` passed. Reviewer-raised skipped-field and deferred-question edge cases were reproduced with failing tests, fixed, and retested.
- Live Azure acceptance attempt stopped at Azure Language because this environment could not resolve the configured Language endpoint; Foundry was not called in that attempt. This is not evidence of an Azure service outage.
- A later isolated live Azure run completed one synthetic self-introduction without a service error, but the Agent extracted only year and term from an answer that also named a school and major; multi-field extraction accuracy is not yet live-accepted. A separate replay of a redacted pending answer produced an incomplete Foundry proposal with neither a question nor `complete=true`, confirming an intermittent validation failure. The service requests one full-proposal regeneration for other malformed structures or invalid fact values and retains the answer for retry if regeneration also fails. For a valid short degree answer, a later isolated Azure Language＋Foundry run succeeded after normalizing `complete=true` with a stale `question_field` and discarding a preference whose evidence came only from an earlier turn; the degree was saved without a service error.
- A later diagnostic replay in an isolated temporary session used only the already-redacted pending introduction and recorded field names and reason codes. It reproduced `question_repair / multiple_questions`: the repaired proposal targeted `degree` but contained more than one question mark, so the answer stayed pending. `AdvisorServiceError` now persists `stage` and `reason`, and warnings log only those codes, never answers or question text. The question-repair request now includes allowed fields and a one-question-mark limit; the Foundry tool schema and instructions state that limit explicitly. Two subsequent live Foundry replays completed a turn without a service error, but one saved no facts and re-asked the school, and the other saved only the school. This is limited evidence for the question repair, not acceptance of multi-field extraction or the complete browser workflow.
