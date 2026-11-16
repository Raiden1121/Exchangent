# 自由自介開場 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 新訪談以自由自介開場，一次擷取已明說的多項申請資料，之後只追問缺漏並支援逐欄修正。

**Architecture:** 在既有 `AdvisorState` 增加僅供問題與歷史使用的 `introduction` 題型；`AdvisorSlot`、資格事實及 Agent 可提問欄位維持原型別。`AdvisorService` 只在開場允許多欄更新，並以已驗證草稿選擇缺漏追問；React 訊息串只把自介修改導向既有欄位選擇。

**Tech Stack:** FastAPI、Pydantic、SQLite、Azure Language／Foundry adapter、React／TypeScript、pytest、Vitest。

**Spec:** [自由自介開場與缺漏追問設計](../specs/2026-11-16-free-introduction-interview-design.md)

## Global Constraints

- 只更新已明說且可由遮蔽後回答辨識的資料；姓名、電話與證件號碼保持遮蔽。
- `introduction` 不屬於 `ProfileFacts`、`AdvisorSlot`、Agent `question_field` 或 `revise_field`。
- 舊 session 不強制遷移；研究仍須使用已確認摘要與核對過的來源。
- 保留現有檔案分工，不新增 Azure 資源或依賴；不執行 git add／commit／push。

## Review Focus

- 自介只提供部分核心資料時，下一題應選第一個缺漏核心欄位；Task 2 的部分資料案例。
- 自介含姓名／電話時，送給 Foundry 的歷史及 API 歷史應只有遮蔽文字；Task 2 的隱私案例。
- 略過一個核心欄位後，不能重複問到回合上限；Task 2 的略過案例。
- Agent 在一般回答中重送相同事實可接受，重送不同事實須拒絕；Task 2 的範圍案例。
- 舊 session 與自介歷史的修改入口不能誤送 `introduction`；Task 3 的前端案例。

---

### Task 1: 問題型別與開場

**Files:** Modify `backend/src/exangent/domain/models.py`, `backend/src/exangent/services/advisor.py`; Test `backend/tests/test_advisor.py`.

**Interfaces:** Produce `AdvisorQuestionSlot = AdvisorSlot | Literal["introduction"]` for state/history; keep `AdvisorTurnRequest.revise_field` and `AdvisorAgentProposal.question_field` as `AdvisorSlot`.

- [x] Write a failing API test: new session returns `question_field="introduction"`, one natural self-intro question, and no fact update.
- [x] Run `backend/.venv/bin/pytest -q backend/tests/test_advisor.py::test_new_session_opens_with_free_introduction` and confirm expected failure.
- [x] Add question-only type and opening text; run the focused test to green.

### Task 2: 多欄擷取與缺漏追問

**Files:** Modify `backend/src/exangent/services/advisor.py`, `backend/src/exangent/adapters/azure/foundry_agent.py`; Test `backend/tests/test_advisor.py`.

**Interfaces:** `AdvisorService._validate_proposal_scope(...)` permits multi-field updates only when `pending_field == "introduction"`; follow-up selection uses `ProfileFacts` and skipped history.

- [x] Write failing API tests for complete/partial intros, PII-redacted Agent history, skip, equal versus different off-field updates, and old-session compatibility.
- [x] Run the focused tests and confirm failures match missing behavior.
- [x] Implement minimal scope and follow-up logic; clarify Agent instructions for multi-field intro and `year` meaning.
- [x] Run focused tests and all `backend/tests/test_advisor.py`; keep pre-existing failures separately identified.

### Task 3: 前端修正入口與說明

**Files:** Modify `frontend/src/api/client.ts`, `frontend/src/components/AdvisorInterview.tsx`, `frontend/src/components/ResearchProgress.tsx`; Test `frontend/tests/intro-interview.test.tsx`.

**Interfaces:** `AdvisorQuestionField = AdvisorSlot | 'introduction'`; history entry uses this type, while `revise_field` remains `AdvisorSlot`.

- [x] Write failing component test: intro history opens field choice, selecting `主修科系` sends `revise_field='major'`, and old single-field history still revises its original slot.
- [x] Run focused Vitest and confirm expected failure.
- [x] Implement question-field type, intro revision UI, and brief opening guidance; run focused test to green.

### Task 4: 文件與驗證

**Files:** Modify `README.md`, `docs/azure-nlp-map.md`; no new test file.

- [x] Document first-turn data flow, per-field correction, and service verification boundary.
- [x] Run backend focused/full suite, Ruff, frontend focused/full suite and production build; record any pre-existing failures by test name.
- [x] If local Azure services are available, run only synthetic, non-identifying API acceptance in a new temporary session and delete it afterward.

## 2026-11-16 執行結果

- 後端全套：257 passed、9 failed。失敗名稱為 `test_follow_up_answer_updates_confirmed_facts_and_finishes_interview`、`test_preference_draft_preserves_the_original_phrase_for_review`、`test_summary_must_be_confirmed_and_stale_revision_is_rejected`、`test_language_failure_keeps_raw_turn_private_and_never_calls_foundry`、`test_foundry_failure_keeps_only_redacted_copy_in_the_editable_draft`、`test_summary_edits_increment_revision_and_mark_prior_research_stale`、`test_summary_can_be_corrected_after_research_and_invalidates_results`、`test_health_reports_configuration_without_secret_values`、`test_session_cannot_start_another_job_while_source_approval_is_pending`；這九項與本功能開始前的失敗清單相同。程式碼審查指出的「已填欄位重問」和「達回合上限仍顯示問題」已各用失敗測試重現並修正。
- 新增前端焦點測試 2 passed；全套前端 20 passed、25 failed，25 項均為本功能開始前已有的介面測試失敗。TypeScript production build、Ruff 與 `git diff --check` 通過。
- 合成文字實際呼叫 Azure Language／Foundry：四項核心資料一次保存；只提供學校／科系／出發年級時正確追問學位，回答「學士」後保存且停止重問。所有臨時測試 session 均已刪除。這不是 PDF 或完整瀏覽器驗收。
- 瀏覽器煙霧測試確認新分頁載入上傳步驟；未上傳測試 PDF，因此訪談頁仍鎖定。瀏覽器建立的臨時 session 已刪除。
