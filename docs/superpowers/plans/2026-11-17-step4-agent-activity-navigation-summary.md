# Step 4 探索活動、選校導覽與學校摘要 Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task by task. Steps use checkbox syntax for tracking.

**Goal:** Step 4 如實顯示逐校探索動作，清楚引導選校進 Step 5，並以一段中文摘要及去重來源介紹學校。

**Architecture:** 沿用 `ExplorationService` 的逐校背景工作，另以 SQLite 逐校階段表保存活動，避免兩個 worker 覆寫同一份 `outcomes` JSON；為 `SelectedSchoolResearcher` 加可選進度回報，進度 API 合併活動。保留逐句事實 ID 的後端引用驗證，前端合成段落與來源清單。工作流程仍以選定一校解鎖 Step 5。

**Tech Stack:** FastAPI、SQLite、React、TypeScript、pytest、Vitest。

**Spec:** [Step 4 探索活動、選校導覽與學校摘要設計](../specs/2026-11-17-step4-agent-activity-navigation-summary-design.md)

## Global Constraints

- Step 2 已選清單是候選範圍；本校條件未知不妨礙查看 Step 5，但不能產生資格排名。
- 活動紀錄只記錄真實執行、略過與失敗，不顯示模型內部推理或原始例外。
- 沿用每批最多 20 校、最多兩校並行、逐校保存、工作續跑及排名版本。
- 保留現有髒工作樹；不執行 `git add`、commit、merge、push，也不啟動或重啟 backend。

## Review Focus

- 90 校以上的活動資料須有上限，進度輪詢不能隨來源數無限變大。
- 同時兩校回報活動時，不能互相覆寫 outcome 或已完成的結果。
- 中斷續跑與同校重試不能把失敗顯示成完成，或重複堆疊同一階段。
- 快取來源必須標成重用，不能聲稱本次重新搜尋。
- 摘要引用須逐句驗證，段落來源去重後仍可追溯每一句。

---

### Task 1：後端逐校活動紀錄

**Files:** `backend/src/exangent/services/exploration.py`、`backend/src/exangent/adapters/school_store.py`、`backend/tests/test_exploration_api.py`、`backend/tests/test_city_living_research.py`。

**Interfaces:** `SelectedSchoolResearcher.__call__(candidate, school_id, progress=None)` 可回報 `{stage, status, detail}`；`ExplorationService.get_job()` 的每校 outcome 加 `activity` 和 `current_activity`，保持舊欄位相容。

- [x] 先寫失敗測試：固定搜尋與資料服務，確認搜尋、來源核對、城市費用與摘要的真實階段；快取／缺城市顯示略過。
- [x] 執行聚焦測試確認失敗。
- [x] 實作受限、有時間戳且可續跑的逐校活動更新；沿用兩校並行，避免 JSON 更新互相覆寫。
- [x] 執行聚焦與探索 API 測試確認通過。

### Task 2：Step 4 進度與進入 Step 5

**Files:** `frontend/src/api/client.ts`、`frontend/src/components/ExplorationRanking.tsx`、`frontend/src/App.tsx`、`frontend/src/workflow.ts`、`frontend/src/style.css`、`frontend/tests/exploration-ranking.test.tsx`、`frontend/tests/workflow.test.ts`。

**Interfaces:** 消費 Task 1 的 outcome 活動；總覽顯示目前最多兩校及其動作，逐校卡片以可展開時間線顯示歷史。Step 4 點「查看學校詳情」直接進 Step 5；頁尾改為選校指引。

- [x] 先寫失敗互動測試：工作中／完成／部分失敗的活動；可展開紀錄；無本校公告仍可進 Step 5；已確認 Step 3 不再被錯誤提示。
- [x] 執行聚焦測試確認失敗。
- [x] 實作進度、卡片時間線與頁尾導覽，保持手機、鍵盤與螢幕閱讀器可用。
- [x] 執行聚焦測試確認通過。

### Task 3：段落式中文摘要與來源

**Files:** `backend/src/exangent/adapters/azure/school_summarizer.py`、`backend/src/exangent/services/school_summary.py`、`backend/tests/test_school_summary.py`、`frontend/src/components/ExplorationRanking.tsx`、`frontend/src/style.css`、`frontend/tests/exploration-ranking.test.tsx`。

**Interfaces:** 後端仍存有 `sentences[*].fact_ids`，提示要求連貫描述並提升摘要版本；前端單段展示句子，按來源 ID 去重並列出來源標題與日期。

- [x] 先寫失敗測試：多句同源只展示一個引用、不同來源都可開啟；模型引用錯誤仍被拒用。
- [x] 執行聚焦測試確認失敗。
- [x] 調整摘要提示與版本，實作段落與來源清單；資料不足不補寫推測。
- [x] 執行聚焦測試確認通過。

### Task 4：整體驗證

- [x] 執行 `backend/.venv/bin/python -m pytest backend/tests -q`。
- [x] 在 `frontend` 執行 `npm test` 與 `npm run build`。
- [x] 執行 `git diff --check`，核對改動範圍，並分開回報固定資料測試與未做的即時 Azure／瀏覽器驗收。

## 驗證結果

- 後端全套：629 passed；其後新增的工作租約、摘要版本及失敗紀錄回歸測試以聚焦測試通過。探索 API 全套另有 44 passed。
- 前端全套：105 passed；摘要來源去重與鍵盤展開測試在最後修改後再以聚焦測試通過。正式建置成功，`git diff --check` 通過。
- 即時 Azure 搜尋品質與手機實機畫面尚未驗收；依既定要求未啟動 backend。
