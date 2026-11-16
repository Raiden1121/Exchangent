# Step 3 語言成績選單與 CEFR 換算 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking. This checkout contains the user's prior staged work; do not stage or commit.

**Goal:** Step 3 lets applicants choose degree, GPA scale and exam, enter valid scores, see a sourced CEFR reference level, and use supported levels in deterministic eligibility checks.

**Architecture:** Keep raw test results in `ProfileFacts.language_tests`; a pure backend mapping returns derived CEFR without persisting a second fact. The form calls a session-scoped preview endpoint for the same mapping used by eligibility. Reviewed official rules govern acceptable evidence; unknown remains unknown.

**Tech Stack:** FastAPI, Pydantic, pytest, React, TypeScript, Vitest.

**Spec:** [2026-11-17-guided-language-scores-design.md](../specs/2026-11-17-guided-language-scores-design.md)

## Global Constraints

- Preserve the current worktree and existing staged changes; no `git add`, commit, merge or push.
- Only 4.0 and 4.3 are new GPA scale choices; keep historic other scales readable and clearable.
- A mapped CEFR level is derived from the current score, never written to `language_levels`.
- No score conversion across exams or from TOEFL iBT 1–6 to 0–120; only a score report's separately entered comparable total can meet a legacy threshold.
- Unknown exam, missing sections, ambiguous legacy scale or unsupported range gives unknown, not a guessed level.
- Qualification still requires reviewed home and host evidence, with missing/conflicting conditions shown as unknown.

## Review Focus

- Legacy `TOEFL` without an iBT/ITP label must not silently map or match a specific exam.
- TOEIC with two sections uses the lower section level and rejects a total that differs from their sum.
- A 2026 iBT 1–6 score cannot satisfy a school's legacy 0–120 threshold without the report's comparable total.
- A CEFR rule limited to named exams cannot be met by a different converted exam or an untyped direct level.
- An unsaved score edit must update its preview but leave persisted facts and qualification unchanged.

---

### Task 1: Versioned language score mapping

**Files:** Create `backend/src/exangent/domain/language_scores.py`; modify `backend/src/exangent/domain/language.py`, `backend/src/exangent/domain/models.py`; test `backend/tests/test_language_scores.py`.

**Interfaces:** `exam_key(name: str) -> str`; `language_key(name: str) -> str`; `map_language_test(test: LanguageTest) -> MappedLanguageLevel` with status, language, level, basis, source URL/version, estimate and reason. `LanguageTest` gains optional `score_scale` and `reported_legacy_total`.

- [x] Write parameterized failing tests for TOEIC 855→B2, lower L/R section, ITP 543→B2, IELTS 6.5→B2 and 7.0→C1, iBT 0–120 and 1–6, TFI two sections, unknown exams/ambiguous legacy values, and exact source metadata.
- [x] Run `backend/.venv/bin/pytest -q backend/tests/test_language_scores.py` and verify failures are missing behavior.
- [x] Implement canonical aliases, language keys, versioned threshold tables and pure mapping. Keep raw test fields backward compatible.
- [x] Run the focused tests to green.

### Task 2: Form validation and preview API

**Files:** Modify `backend/src/exangent/services/advisor_form.py`, `backend/src/exangent/api/routes/advisor.py`; test `backend/tests/test_advisor.py`.

**Interfaces:** `merge_form_changes` validates new degree, 4.0/4.3 scale, exam-specific range/step/sections and report total. `POST /api/sessions/{session_id}/advisor/language-preview` accepts one `LanguageTest`, returns `MappedLanguageLevel` without changing session state.

- [x] Write failing route tests for valid preview with unchanged revision, atomic rejection of bad score/section/scale/degree, and retention of historic values.
- [x] Run those tests and confirm expected failures.
- [x] Implement validation and preview route using Task 1 mapping; keep legacy session JSON readable.
- [x] Run focused tests to green.

### Task 3: Qualification and source restrictions

**Files:** Modify `backend/src/exangent/domain/eligibility.py`, `backend/src/exangent/services/document_ingestion.py`, `backend/src/exangent/domain/models.py` if structured rule fields need validation; test `backend/tests/test_eligibility.py`, `backend/tests/test_document_ingestion.py`.

**Interfaces:** CEFR rule `value` may contain canonical `accepted_exams`/`excluded_exams`; `requirement_fact_status` and `evaluate_candidate` use Task 1 mapping. A specific iBT legacy score rule may compare `reported_legacy_total` but never a new-scale `score`. Requirement checks include a readable source/basis reason when mapped evidence is decisive.

- [x] Write failing tests for converted CEFR satisfying an unrestricted rule, language aliases, exam restrictions, unknown for a restricted untyped level, iBT scale mismatch, and explicit source restrictions retained by reviewed requirements.
- [x] Run focused tests and confirm expected failures.
- [x] Implement eligibility filtering and rule-evidence validation; update missing-slot detection so a mapped level does not trigger a redundant follow-up.
- [x] Run focused tests to green.

### Task 4: Step 3 guided controls and preview

**Files:** Modify `frontend/src/components/AdvisorFactsForm.tsx`, `frontend/src/api/client.ts`, `frontend/src/App.tsx`, `frontend/src/style.css`; test `frontend/tests/structured-facts.test.tsx` and affected form tests.

**Interfaces:** `previewLanguageTest(sessionId, test)` calls Task 2 endpoint. The form receives `sessionId`, selects degree and scale, selects canonical exams, shows only relevant score/section fields and source-linked CEFR preview, and sends `score_scale`/`reported_legacy_total` when relevant.

- [x] Write failing component tests for dropdown entry, preview, section fields, new iBT report total, legacy unknown exam/scale, multiple rows, unsaved isolation and save payload.
- [x] Run `npm test -- --run tests/structured-facts.test.tsx` from `frontend` and confirm expected failures.
- [x] Implement the form, client and styling; keep historical values editable/removable without inventing a new supported mapping.
- [x] Run focused tests to green.

### Task 5: Full verification and review

**Files:** No product changes unless a failing check requires a focused fix.

- [x] Run `backend/.venv/bin/pytest -q`, `backend/.venv/bin/ruff check backend/src backend/tests`, `npm test -- --run` and `npm run build` in their respective directories.
- [x] Check `git diff --check` and `git status --short`; report new changes separately from pre-existing staged work.
- [x] Review the full change against the design, fix material findings with a failing test first, and rerun affected plus full verification.

## 驗證紀錄（2026-11-17）

- 後端完整測試：472 passed；Ruff 檢查通過。
- 前端完整測試：76 passed；TypeScript 與 Vite build 通過。
- `git diff --check` 通過；完成程式碼審查並補上來源否定語意、分制與成績單數字的回歸測試。
- 在獨立瀏覽器 session 檢查桌面與 390px 窄螢幕表單；即時預覽使用攔截回應。當時執行中的舊後端未載入新預覽路由，之後 8000 服務已停止。嘗試用暫存資料庫另啟 8001 服務時，環境拒絕綁定本機連接埠（`Errno 1`）；因此尚未以實際執行的前後端串接驗收。API 的進程內路由測試已通過；真實 Azure 尚未驗收。
