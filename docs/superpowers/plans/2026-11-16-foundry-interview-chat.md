# Foundry Interview Chat Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Repair Foundry interview failures and replace Step 3's large summary form with a conversation that confirms requirements before research.

**Architecture:** Keep the existing FastAPI advisor service, Foundry adapter, SQLite store, and React workflow. Add a private pending-turn store for retries; make review and follow-up confirmation explicit; render the structured draft as a chat summary while keeping the backend research gate authoritative.

**Tech Stack:** Python/FastAPI/Pydantic/SQLite, Azure AI Projects/OpenAI SDK, React/TypeScript/Vite.

**Spec:** `docs/superpowers/specs/2026-11-16-foundry-interview-chat-design.md`

## Global Constraints

- Keep raw answers local except for the existing Azure Language call; send only redacted current text and minimal draft metadata to Foundry.
- Unconfirmed facts and preferences never unlock research or recommendations.
- Do not change the reviewed-school candidate boundary or official-source rules.
- Preserve the current uncommitted Step 1/2 frontend work.
- Do not add or run tests unless the user separately requests them; use static checks/build only.

## Review Focus

- Foundry initialization errors must identify stage and sanitized status without logging answer content or secrets.
- Failed turns must remain pending and retry after refresh without counting as completed turns.
- Old `review + unavailable` states must migrate once without duplicating the last answer.
- Review corrections must replace/clear values and require a fresh confirmation before research.
- Follow-up answers must also be reconfirmed before updating eligibility results.

---

### Task 1: Foundry adapter diagnostics and request contract

**Files:** `backend/src/exangent/adapters/azure/foundry_agent.py`, `backend/src/exangent/services/advisor.py`

**Interfaces:** `FoundryAgentUnavailable` carries sanitized `stage`, `category`, `status_code`, `request_id`; `next_turn(history, draft)` retains the existing proposal shape.

- [x] Classify and log safe exception metadata for agent initialization and response calls, preserving chained causes server-side.
- [x] Check the installed SDK's agent/function-call protocol and correct the function output continuation to disable further tool calls.
- [x] Send field-presence/minimal prompt context instead of repeating the full structured applicant profile.

### Task 2: Pending retry and legacy state recovery

**Files:** `backend/src/exangent/adapters/store.py`, `backend/src/exangent/domain/models.py`, `backend/src/exangent/services/advisor.py`, `backend/src/exangent/api/routes/advisor.py`

**Interfaces:** Store methods save/get/clear one session-scoped pending answer; advisor retry action invokes the same `turn` pipeline without exposing raw text in API responses. `AdvisorResponse.retry_available` is boolean.

- [x] Add SQLite persistence for a pending turn separate from `advisor_turns`, with 24-hour session deletion behavior.
- [x] On Language/Foundry failure, keep the pending question/count unchanged, persist pending input, and return a safe service error.
- [x] On successful response, atomically clear pending input and append one completed turn.
- [x] Add an idempotent transaction that restores old `review + unavailable` sessions and moves their last failed turn into pending input.
- [x] Expose a retry action and clear pending input when a replacement answer is submitted.

### Task 3: Confirmation and research gate

**Files:** `backend/src/exangent/domain/models.py`, `backend/src/exangent/services/advisor.py`, `backend/src/exangent/services/web_research.py`, `frontend/src/workflow.ts`

**Interfaces:** `AdvisorState.pending_confirmation` marks a draft awaiting user consent; `AdvisorSummaryRequest` and `summary_revision` keep optimistic concurrency. Research requires `pending_confirmation == false` and a matching current confirmed revision.

- [x] Accept bounded `revise_field` answers during review; replace or clear that field and support preference removal/replacement.
- [x] Mark post-confirmation changes stale and pending, without immediately changing confirmed facts used by research.
- [x] Stop auto-confirming follow-up proposals; show an updated conversation summary and require user confirmation.
- [x] Block research and frontend step completion while confirmation is pending or revision is stale.

### Task 4: Conversation interface

**Files:** `frontend/src/components/AdvisorInterview.tsx`, `frontend/src/components/AdvisorSummary.tsx`, `frontend/src/App.tsx`, `frontend/src/api/client.ts`, `frontend/src/style.css`

**Interfaces:** `AdvisorInterview` receives turn, retry, and confirm callbacks. The summary renderer uses `AdvisorResponse.draft`, never Agent free text, and submits `AdvisorSummaryRequest` only on explicit confirmation.

- [x] Render chronological Agent/user bubbles, one active question, skip/revise controls, and text progress/error states.
- [x] Render a prose summary bubble in the same thread with confirm/revise actions; remove the large form from Step 3.
- [x] Preserve typed input on failures, offer retry after refresh, and expose the same conversation UI for Step 4 follow-up.
- [x] Update responsive layout, focus behavior, and privacy copy to match actual Azure/Foundry data flow.

### Task 5: Static integration review

**Files:** all files above.

- [x] Review state transitions and private-data logging paths against the approved spec.
- [x] Run Python compile, frontend build, and `git diff --check`; report live Azure behavior separately.

## Live Azure observation

Read-only inspection on 2026-11-16 confirmed that the configured East Asia project exists and has an API Management connection to `exchangent-openai-students.openai.azure.com`. The similarly named Japan East project has no connections. Listing Agents in the configured East Asia project returned HTTP 500. No Agent version was created and no interview response was accepted during this inspection, so cloud availability remains unverified.
