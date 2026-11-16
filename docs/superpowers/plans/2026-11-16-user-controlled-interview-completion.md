# 使用者決定訪談完成時機 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Step 3 持續顯示已驗證草稿與單題訪談，只有使用者確認目前資料後才解鎖 Step 4。

**Architecture:** 延續現有 `AdvisorState`、SQLite 交易與 React workflow。`additional_info` 僅作為開放式對話題型；回答的跨題更新以本次遮蔽文字證據驗證，確認和補充以完整狀態快照防止並發覆寫。

**Tech Stack:** FastAPI、Pydantic、SQLite、Azure Language／Foundry、React／TypeScript、pytest、Vitest。

**Spec:** [使用者決定訪談完成時機與持續補充設計](../specs/2026-11-16-user-controlled-interview-completion-design.md)

## Global Constraints

- 沿用現有五種 phase；`additional_info` 不加入資格事實或 Agent 可問欄位。
- 不改候選池、官方來源審查、資格判斷規則；未提供的條件保持未知。
- 原始回答只存在本機 session，送 Foundry 前先遮蔽；診斷日誌不記錄回答。
- 沿用回合上限與失敗重試；不遷移舊 session，不新增依賴。
- 保留工作區既有未提交修改；不執行 git add、commit、merge 或 push；不啟動或重啟使用者的 backend。

## Review Focus

- `complete=true` 且四個核心欄位已知時，仍可自由補充或自行確認；Task 2 API 測試。
- 確認與較慢的 Agent 回答並發時，後寫入者得到 409；Task 1 交易測試。
- 跨題新值欠缺本次回答證據，或試圖覆寫既有值時，草稿不變；Task 2 證據測試。
- 已研究 `ready` 補充後若草稿沒變可恢復研究，變了則須重查；Task 3 測試。
- 輸入框有未送出文字或待重試回答時，確認不會丟掉內容；Task 4 UI/API 測試。

---

### Task 1: 問題型別與 SQLite 快照交易

**Files:** Modify `backend/src/exangent/domain/models.py`, `backend/src/exangent/adapters/store.py`; Test `backend/tests/test_store.py`.

**Interfaces:** `AdvisorQuestionSlot` 增加 `additional_info`；`save_advisor_state`、`save_advisor_turn`、`save_pending_advisor_turn` 接受 `expected_state: dict | None`，在同一 SQLite `BEGIN IMMEDIATE` 交易比對完整已存狀態。

- [x] 寫完整快照相同可儲存、不同則衝突，以及舊 session 可解析 `additional_info` 的失敗測試。
- [x] 跑焦點 pytest，確認因缺少快照比對或題型而失敗。
- [x] 加入型別與交易比對；跑焦點測試到通過。

### Task 2: 持續訪談與有證據的跨題資訊

**Files:** Modify `backend/src/exangent/services/advisor.py`, `backend/src/exangent/domain/models.py`, `backend/src/exangent/adapters/azure/foundry_agent.py`, `backend/src/exangent/services/explicit_facts.py`; Test `backend/tests/test_advisor.py`.

**Interfaces:** Agent `question_field` 維持 `AdvisorSlot | None`，事實更新附本次回答片段；`AdvisorService.turn()` 保留 `intake` 的開放式補充、每次草稿變動遞增版本，回傳 `can_continue_interview`。回合上限或官網 `follow_up` 沿用既有終止路徑。

- [x] 寫失敗 API 測試：`complete=true` 不結束、跨題新增且不重問、無證據/覆寫被丟棄、上限、失敗重試及歷史修復。
- [x] 跑焦點 pytest 確認失敗原因；實作最小狀態、提示與驗證改動。
- [x] 跑焦點 pytest 到通過，並記錄既有測試中因新契約需更新的斷言。

### Task 3: 繼續補充、確認與研究版本

**Files:** Modify `backend/src/exangent/services/advisor.py`, `backend/src/exangent/api/routes/advisor.py`, `backend/src/exangent/adapters/store.py`; Test `backend/tests/test_advisor.py`, `backend/tests/test_web_rag.py`.

**Interfaces:** `POST /api/sessions/{session_id}/advisor/continue` 呼叫 `AdvisorService.continue_interview(session_id)`；`PUT /summary` 可從正常 `intake` 確認並清掉待問問題；研究只讀已確認且版本相同的狀態。

- [x] 寫失敗 API 測試：舊 `review`/已研究 `ready` 重新開啟、研究執行中拒絕、未變更重確認沿用、變更後研究過期、並發確認/回答衝突。
- [x] 跑焦點 pytest 確認失敗原因；實作端點及服務狀態交易。
- [x] 跑焦點 pytest 到通過，並確認研究閘門拒絕未確認草稿。

### Task 4: 前端摘要、補充、確認與流程連動

**Files:** Modify `frontend/src/api/client.ts`, `frontend/src/components/AdvisorInterview.tsx`, `frontend/src/components/AdvisorSummaryMessage.tsx`, `frontend/src/App.tsx`, `frontend/src/workflow.ts`, `frontend/src/components/ResearchProgress.tsx`, `frontend/src/style.css`; Test `frontend/tests/intro-interview.test.tsx`, `frontend/tests/session.test.tsx`, `frontend/tests/workflow.test.ts`.

**Interfaces:** `continueAdvisorInterview(sessionId)` 呼叫新端點；`AdvisorResponse.can_continue_interview` 控制補充入口；確認成功後 `App.openStep('research')` 並保存步驟。

- [x] 寫失敗 UI 測試：摘要與問題共存、未送出文字阻止確認、確認導向 Step 4、`additional_info` 無略過且歷史修改選欄位、上限與研究執行中狀態。
- [x] 跑焦點 Vitest 確認失敗原因；實作元件與 workflow。
- [x] 跑焦點 Vitest 到通過，並確認 TypeScript build。

### Task 5: 整體驗證與契約檢查

**Files:** Update this plan's execution notes if needed; no product scope expansion.

- [x] 跑後端全套 pytest、Ruff、前端全套 Vitest、production build、`git diff --check`。
- [x] 逐項對照設計稿七個驗收情境；清楚區分本次通過、原有失敗和未做的真實 Azure 驗收。
- [x] 檢查工作區差異，確認保留原有未提交修改且沒有提交或啟動 backend。

## 執行前基線

- 2026-11-16 後端全套：282 passed、9 failed；9 項失敗與既有自由自介計畫記錄的失敗清單相同。
- 2026-11-16 前端全套：22 passed、24 failed；包含既有文件/UI 舊斷言失敗。這些基線失敗會與本次新增回歸分開核對。

## 實作後驗證

- 後端全套：337 passed、1 項既有 Starlette/httpx 棄用警告；本次新增的研究快照競態、事實證據及補問修正測試均通過。
- 修改範圍的 Ruff：通過；全套 `ruff check src tests` 仍有 6 個未修改舊測試檔的 import 排序問題。
- 前端訪談、workflow、研究、session 與推薦焦點測試：26 passed；TypeScript 與 Vite production build 通過。
- 前端全套：33 passed、23 failed；失敗仍在基線的 App、advisor、documents、guided-app、summary 舊測試檔，未增加新的失敗檔案。
- `git diff --check` 通過。未啟動或重啟 backend，未做真實 Azure 呼叫或瀏覽器／裝置驗收；上述測試使用本機 fixture。
