# Azure Speech Input Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the Step 3 and Step 5 browser speech recognition path with Azure Speech while keeping the existing Voice Glow/Ring interface and editable, manually submitted text.

**Architecture:** FastAPI exchanges a backend-only Speech key for a short-lived regional token, guarded by an existing local session and local rate limits. The React voice component dynamically loads the browser Speech SDK, passes its existing microphone `MediaStream` to the recognizer, and appends recognized text to the current draft after stopping.

**Tech Stack:** FastAPI, httpx, pydantic-settings, React 19, TypeScript, Vite, `microsoft-cognitiveservices-speech-sdk`, Vitest, pytest.

**Spec:** `docs/superpowers/specs/2026-11-30-azure-speech-input-design.md`

## Global Constraints

- Keep the existing Step 3/5 form flow, Voice Glow/Ring appearance, `zh-TW` default, and `en-US` option.
- Azure Speech key stays in the repository-root backend `.env`; never expose it in a `VITE_` variable, frontend response, or log.
- Existing `AZURE_ENABLED` gates Speech; Speech fields remain optional to other Azure features.
- Token mode targets ordinary public Azure Speech regional endpoints; no audio or transcript is saved by the token API.
- One recording lasts at most five minutes; text stays editable and is never auto-submitted.
- Preserve all unrelated worktree changes. Do not stage, commit, merge, push, or restart the user's running backend.

## File Map

- `backend/src/exangent/adapters/azure/speech.py`: regional Azure STS exchange, bounded response, safe errors.
- `backend/src/exangent/services/speech.py`: per-session and process-wide token issuance limits.
- `backend/src/exangent/api/routes/speech.py`: session-scoped HTTP token route and no-store response.
- `backend/src/exangent/config.py`, `backend/src/exangent/api/main.py`, `.env.example`: settings and router wiring.
- `backend/tests/test_speech.py`: adapter and route contract tests.
- `frontend/src/api/client.ts`: typed token request.
- `frontend/src/components/VoiceInput.tsx`: Azure SDK microphone lifecycle and transcript behavior.
- `frontend/src/components/AdvisorInterview.tsx`, `frontend/src/App.tsx`, `frontend/src/components/SchoolDetail.tsx`: pass session ID to the shared input.
- `frontend/tests/voice-input.test.tsx`: mock SDK and voice-flow tests.
- `frontend/package.json`, `frontend/package-lock.json`: Speech SDK dependency.
- `README.md`: setup and privacy description.

## Review Focus

- Missing or expired session must not mint a Speech token (Task 1 route test).
- Azure timeout, rejection, empty token, or invalid region must return a safe error without a key/token (Task 1 adapter/route tests).
- Permission denial after token issuance must leave existing text and release audio tracks (Task 2 test).
- Stop while starting, rapid double click, and unmount must not leave a recognizer or microphone live (Task 2 tests).
- A long or failed recognition must preserve available transcript, stop within five minutes, and never submit the form (Task 2 tests).

---

### Task 1: Backend Speech token boundary

**Files:** Create the backend adapter, service, route, and `backend/tests/test_speech.py`; modify backend settings, router registration, and `.env.example`.

**Interfaces:** `AzureSpeechTokenIssuer.issue() -> str` raises safe `SpeechNotConfigured` or `SpeechExchangeFailed`; `SpeechTokenLimiter.allow(session_id: str) -> bool` allows at most 12 issues per session and 60 total per five-minute window; `POST /api/sessions/{session_id}/speech/token` returns `{token: str, region: str, expires_in: 600}` with `Cache-Control: no-store`.

- [x] Write failing tests for a successful regional STS request, optional settings, invalid region, timeout/rejection/empty token, unknown session, rate limit, and safe HTTP response.
- [x] Run `cd backend && .venv/bin/python -m pytest tests/test_speech.py -q`; confirm the new tests fail on missing implementation.
- [x] Add the two settings, adapter, limiter, route, app router, and `.env.example` fields. Use `httpx` with a finite timeout; keep the token in memory only. Return 404 for an unknown session, 503 for unconfigured Speech, 502 for upstream failure, and 429 for a local limit.
- [x] Re-run the focused pytest file and `cd backend && .venv/bin/ruff check src/exangent/adapters/azure/speech.py src/exangent/services/speech.py src/exangent/api/routes/speech.py tests/test_speech.py` until green.

### Task 2: Shared Azure Speech voice component

**Files:** Modify frontend package files, API client, `VoiceInput`, Step 3 and Step 5 prop paths, and `frontend/tests/voice-input.test.tsx`.

**Interfaces:** `getSpeechToken(sessionId: string): Promise<ApiResult<SpeechTokenResponse>>`, where `SpeechTokenResponse` has `token`, `region`, and `expires_in`; `VoiceInput` requires `sessionId: string | null`. `VoiceInput` uses `AudioConfig.fromStreamInput(mic.stream)` and `SpeechConfig.fromAuthorizationToken`.

- [x] Replace the browser-recognizer test mock with an SDK mock; write failing tests for Step 3/5, the shared stream, `zh-TW`/`en-US`, interim/final text, manual submission, cancellation, permission denial, token failure, five-minute stop, double click, and unmount.
- [x] Run `cd frontend && npm test -- tests/voice-input.test.tsx`; confirm failures before implementation.
- [x] Add the Speech SDK dependency and lockfile, typed token API call, session prop flow, and a lazy-loaded SDK recognizer. Wait for the stop callback before cleanup; guard async start/stop against stale callbacks, cap at five minutes, and map failures to safe Chinese messages.
- [x] Re-run the focused Vitest file and `cd frontend && npm run build` until green.

### Task 3: User setup and final verification

**Files:** Modify `README.md`.

**Interfaces:** Document backend `.env` keys `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION`, existing `AZURE_ENABLED`, Azure audio data path, and the live mic acceptance boundary.

- [x] Update the setup and privacy sections and remove the outdated claim that browser `SpeechRecognition` performs transcription.
- [x] Run backend pytest and Ruff, frontend test suite and build; identify any failures outside the Speech change separately.
- [x] Review the changed files for key/token leaks, unintentional worktree changes, and doc/spec alignment. Do not claim live Chrome/Edge or Azure acceptance without a real configured resource and microphone run.
