# Step 5 Progressive School Reveal Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Step 5 顯示逐校研究進度，且只有本輪研究完成的學校才顯示比較內容、詳情、問答與來源。

**Architecture:** 沿用現有 FastAPI 詳情研究工作與 React 輪詢。後端讓進度只代表 Step 5 工作，公開主題紀錄並區分失敗；前端以同一完成狀態控制比較列和詳情，按已選清單補齊尚未建工作的佔位列。

**Tech Stack:** Python/FastAPI/SQLite、React/TypeScript、Vitest/Testing Library、pytest。

**Spec:** `docs/superpowers/specs/2026-11-18-step5-progressive-school-reveal-design.md`

## Global Constraints

- 本輪最多五校，完成一校即顯示一校；`complete`／`partial` 可讀，`not_started`／`queued`／`running`／`stale`／`failed` 不可讀。
- 不新增研究快照、API 路徑、套件，也不改 Step 3／4 的規則、排序和搜尋策略。
- 未完成校只顯示校名、基本識別及真實進度，不顯示資格、費用、主題事實、問答或來源連結。
- 先保留使用者工作區的既有修改；依使用者偏好不執行 `git add`、commit、merge、push，也不啟動 backend。

## Review Focus

- Step 4 已完成、Step 5 尚未建工作：應回 `not_started`；Task 1 測試。
- 兩校輪詢回應先後不同：已完成校可讀，進行中校內容與來源仍鎖住；Task 2、3 測試。
- 研究拋例外而舊資料已存在：狀態應為 `failed`，重試只重排失敗工作；Task 1 測試。
- 先前的來源跳轉或對話回應在切校後到達：不得顯示於新校；Task 3 測試。
- 比較 API 暫時沒有列出新選學校或回傳錯誤：進度總數仍以選校數為準，並保留已完成校；Task 2、3 測試。

---

### Task 1: 讓 Step 5 研究工作提供可信的完成與失敗狀態

**Files:**
- Modify: `backend/src/exangent/services/school_detail.py` (`_research_progress`, `_job_response`, `run_research`)
- Modify: `backend/src/exangent/adapters/school_store.py` (`create_detail_research_jobs_batch`)
- Test: `backend/tests/test_school_detail.py`

**Interfaces:**
- `SchoolDetailService._research_progress(session_id: str, school_id: str) -> dict`：無詳情工作回 `not_started`；有工作回目前版本狀態及 `topic_outcomes`。
- `SchoolStore.create_detail_research_jobs_batch(session_id: str, selection_version: str, jobs: list[tuple[str, str, dict]]) -> list[tuple[dict, bool]]`：同版本 `failed` 工作重設為 `queued` 並回 `created=True`；其他同版本工作維持重用。
- `SchoolDetailService.run_research(...) -> dict`：資料缺口回 `partial`；未完成整理的例外回 `failed`。

- [x] **Step 1: 新增失敗測試**：在 `test_school_detail.py` 測 Step 4 `complete` 但無詳情工作時 `get_detail()["research_progress"]["status"] == "not_started"`；研究 callback 的主題 `topic_outcomes` 可由詳情 API 讀到；例外回 `failed`；批次重試只重排失敗校且完成校的 job ID 不變。
- [x] **Step 2: 執行聚焦測試，確認上述新測試先失敗。** `backend/.venv/bin/pytest backend/tests/test_school_detail.py -q`
- [x] **Step 3: 修正後端狀態與重排邏輯。** 移除 `_research_progress` 的 Step 4 fallback；`_job_response` 包含 `topic_outcomes`；`run_research` 例外狀態改 `failed`；`create_detail_research_jobs_batch` 對同版本 `failed` 原工作原子式重設為 `queued`、清空舊失敗結果並保留 job ID，避免已完成校重做。
- [x] **Step 4: 執行 `backend/.venv/bin/pytest backend/tests/test_school_detail.py -q`，確認通過。**

### Task 2: 比較表逐列解鎖並補齊等待中的學校

**Files:**
- Create: `frontend/src/components/schoolResearchStatus.ts`
- Modify: `frontend/src/components/SchoolComparison.tsx`
- Test: `frontend/tests/school-detail.test.tsx`

**Interfaces:**
- `isSchoolResearchReady(status: SchoolDetailResearchProgress['status']): boolean`：只對 `complete`／`partial` 回 `true`。
- `SchoolComparison` 新增 `selectedSchools: Array<{ school_id: string; school_name: string }>` props；依選校順序顯示每校，即使比較 API 尚未有該列。
- 未解鎖列的各事實欄只顯示狀態佔位，沒有來源連結；已解鎖列保留既有欄位與連結。

- [x] **Step 1: 新增前端失敗測試。** 斷言 `queued`／`running`／`stale`／`failed` 列沒有資格、費用、主題摘要或來源連結；`partial` 列保留資料；比較回應缺一校時仍有選校清單上的佔位列，列數與順序正確。
- [x] **Step 2: 執行 `cd frontend && npm test -- --run tests/school-detail.test.tsx`，確認新測試先失敗。**
- [x] **Step 3: 加入共享解鎖函式，讓 `SchoolComparison` 以已選清單建立列。** 保留未完成校的可切換按鈕與研究狀態；避免未完成列計算資料年份、來源索引及外部來源連結。
- [x] **Step 4: 執行同一前端聚焦測試，確認通過。**

### Task 3: Step 5 逐校進度畫面與詳情解鎖

**Files:**
- Create: `frontend/src/components/SchoolResearchProgress.tsx`
- Modify: `frontend/src/components/SchoolDetail.tsx`
- Modify: `frontend/src/style.css`
- Test: `frontend/tests/school-detail.test.tsx`

**Interfaces:**
- `SchoolResearchProgress({ selectedSchools, comparison, selectedSchoolId, selectedProgress, onRetry }: Props)`：用已選數作分母，顯示當前研究學校／主題、進度條與可展開主題紀錄；來源數由 `topic_outcomes.accepted_source_ids` 計。
- `SchoolDetail` 使用 `isSchoolResearchReady(detail.research_progress.status)` 控制整個校別詳情區，包含來源、問答、資格與來源跳轉。
- 研究啟動失敗、單校讀取失敗或 `failed`／`stale` 顯示可重試操作；重試呼叫現有批次 API，之後立即刷新進度。

- [x] **Step 1: 新增前端失敗測試。** 斷言研究中只見校名、進度、真實主題紀錄，且看不到詳情、問答與來源；第一校變 `complete` 後自動顯示而第二校仍鎖住；`partial` 顯示缺口；啟動錯誤可重試；切校後舊回應不得顯示。
- [x] **Step 2: 執行 `cd frontend && npm test -- --run tests/school-detail.test.tsx`，確認新測試先失敗。**
- [x] **Step 3: 製作 `SchoolResearchProgress` 與樣式。** 延續 Step 4 的進度視覺；`progress` 有文字標籤，更新有 `aria-live`，主題紀錄用原生 `details`，僅列實際回傳的來源數。
- [x] **Step 4: 調整 `SchoolDetail` 狀態與輪詢。** 選校版本／學校切換清掉前一版內容；未解鎖時不讀對話或觸發來源跳轉；完成時才渲染原有詳情；批次錯誤與單校錯誤分別保存；重試後立即刷新比較與詳情；無工作或工作仍進行時繼續輪詢，其他校完成仍可使用。
- [x] **Step 5: 執行前端聚焦測試及 `cd frontend && npm run build`，確認通過。**

### Task 4: 整合驗證與狀態回報

**Files:**
- Test: `backend/tests/test_school_detail.py`、`frontend/tests/school-detail.test.tsx`

**Interfaces:** 無新介面；確認既有 API 契約與頁面行為相符。

- [x] **Step 1: 跑必要的後端測試與前端測試。** `backend/.venv/bin/pytest backend/tests/test_school_detail.py -q`；`cd frontend && npm test -- --run`。
- [x] **Step 2: 跑 `cd frontend && npm run build` 與 `git diff --check`。** 確認編譯、格式與型別無錯。
- [x] **Step 3: 檢查變更只限本次範圍，回報測試通過數、未跑的真實瀏覽器／即時搜尋驗收及既有未提交修改。**
