# Step 4 依偏好探索 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 依 Step 3 已確認的原文偏好研究已選學校，以可核對來源做同口徑相對比較、排名與說明，並修正現有搜尋失敗狀態。

**Architecture:** 保留 Step 2 候選與本校資格規則；新增結構化研究意圖、獨立偏好證據和相對比較層。LLM 規劃查詢及生成說明，後端核對來源、計算分數與處理未知；既有學校簡介及 Step 5 研究分開。

**Tech Stack:** Python 3.12、FastAPI、Pydantic、SQLite、pytest、React、TypeScript、Vitest。

**Spec:** `docs/superpowers/specs/2026-11-18-step4-preference-driven-research-design.md`

## Global Constraints

- 不啟動使用者 backend，不執行 `git add`、commit、merge 或 push。
- 只研究 Step 2 已保存學校；偏好不改寫本校資格或交換校限制。
- 價格僅在同定義、同基準、相近期間且至少兩校可比時排序；無來源顯示未知。
- 查詢只使用去識別化偏好及公開學校資料；公開網頁內容不得提升為資格規則。
- 不購買 API 或抓取未授權城市價格資料。

## File Map

- `backend/src/exangent/adapters/school_store.py`: 活動狀態、重試與偏好證據持久化。
- `backend/src/exangent/domain/models.py`, `domain/ranking.py`, `frontend/src/api/client.ts`, `components/AdvisorInterview.tsx`: 開放式偏好相容性。
- `backend/src/exangent/domain/preference_research.py`: 研究意圖、證據、比較資料模型與純函式驗證。
- `backend/src/exangent/adapters/azure/preference_research.py`: 結構化規劃、擷取和有引用的個人化說明。
- `backend/src/exangent/services/preference_research.py`: 查詢規劃、來源核對、題目狀態與快取。
- `backend/src/exangent/services/exploration.py`: 工作流程與安全重試。
- `backend/src/exangent/domain/exploration_ranking.py`: 同口徑相對數值比較與加權分數。
- `backend/src/exangent/api/routes/exploration.py`, `frontend/src/components/ExplorationRanking.tsx`: 重試 API 與研究結果畫面。
- `backend/tests/test_exploration_api.py`, `test_exploration_ranking.py`, 新增偏好研究測試、`frontend/tests/exploration-ranking.test.tsx`: 行為驗證。

## Review Focus

1. 五校同時研究且部分城市費用缺失：其他已核對內容保留；Task 1 測試持久化與背景工作。
2. 英文來源與中文偏好：查詢及證據按意圖，不靠中文片語子字串；Task 3 測試。
3. 不同城市使用不同價格口徑或只有一個可比：未知且不評分；Task 4 測試。
4. 使用者只調滑桿或重新開頁：不重搜；Task 1、4、5 測試。
5. 未確認偏好、錯校頁、城市中心資料：不得變成可評分證據；Task 2、3 測試。

---

### Task 1: 活動狀態及同版本重試

**Files:** Modify `school_store.py`, `exploration.py`, `api/routes/exploration.py`, `frontend/src/api/client.ts`, `frontend/src/components/ExplorationRanking.tsx`; Test `backend/tests/test_exploration_api.py`, `frontend/tests/exploration-ranking.test.tsx`.

**Interfaces:** `SchoolStore.retry_exploration_job(session_id, job_id) -> dict`; `ExplorationService.retry(session_id, job_id) -> dict`; `POST /api/sessions/{session_id}/exploration/{job_id}/retry`。活動狀態含 `partial`、`missing`，重試沿用同一工作與成功資料，更新 lease／attempt。

- [ ] 寫 SQLite 活動保存和同版本 `partial` 重試的失敗測試；執行指定 pytest，Expected: 以舊狀態驗證或無 retry 方法失敗。
- [ ] 修正狀態契約、錯誤記錄、重試持久化與背景執行；執行指定 pytest，Expected: PASS。
- [ ] 加入前端重試動作與測試；執行 Vitest，Expected: PASS。
- [ ] 執行後端與前端完整測試、建置；Expected: PASS。

### Task 2: Step 3 開放式偏好與 LLM 研究計畫

**Files:** Modify `domain/models.py`, `domain/ranking.py`, `adapters/azure/foundry_agent.py`, `frontend/src/api/client.ts`, `components/AdvisorInterview.tsx`; Create `domain/preference_research.py`, `adapters/azure/preference_research.py`, `services/preference_research.py`; Test `backend/tests/test_preferences.py`, `backend/tests/test_preference_research.py`。

**Interfaces:** `PreferenceFactor.key` 新增 `other`；`ResearchIntent` 包含 preference_id、原文、題目、度量、方向、範圍、查詢；`PreferenceResearchPlanner.plan(factors, selected_public_schools) -> list[ResearchIntent]`。LLM 結構化輸出受限，無法規劃時維持明示未知。

- [ ] 寫舊 session 相容、其他原文偏好、未確認與模糊語句、規劃輸入隱私及查詢上限的失敗測試；執行 pytest，Expected: FAIL。
- [ ] 加入開放式偏好和結構化 Azure 規劃器，將結果綁定已選校與偏好 ID；執行 pytest，Expected: PASS。
- [ ] 執行相關既有偏好、訪談及 API 測試；Expected: PASS。

### Task 3: 按題目搜尋及獨立證據

**Files:** Modify `services/exploration.py`, `adapters/school_store.py`; Create/modify `services/preference_research.py`, `domain/preference_research.py`, `adapters/azure/preference_research.py`; Test `backend/tests/test_preference_research.py`, `test_exploration_api.py`。

**Interfaces:** `PreferenceEvidence` 以偏好、校區／城市、數值／單位／口徑／期間、原文與來源版本保存；每個 `ResearchIntent` 有 `usable`／`partial`／`missing`／`conflict`／`unavailable` 狀態。

- [ ] 寫只搜尋已確認意圖、拒絕錯校／不安全網址、保留原文片段與部分成功的失敗測試；執行 pytest，Expected: FAIL。
- [ ] 重用既有安全頁面讀取與匯入資料，加入題目擷取、持久化和工作進度；執行 pytest，Expected: PASS。
- [ ] 執行完整後端測試；Expected: PASS。

### Task 4: 本次已選校的相對比較、排名與說明

**Files:** Modify `domain/exploration_ranking.py`, `services/exploration.py`; Create/modify `domain/preference_research.py`, `adapters/azure/preference_research.py`; Test `backend/tests/test_exploration_ranking.py`, `test_preference_research.py`。

**Interfaces:** 對同口徑數值按平均並列名次計算 0–1 貢獻；LLM 說明只引用驗證過的證據與比較結果。

- [ ] 寫兩校以上相對物價、不同口徑／年份、並列、機場路程、未知與調權重不搜尋的失敗測試；執行 pytest，Expected: FAIL。
- [ ] 實作比較快照、加權分數和有引用的個人化說明；執行 pytest，Expected: PASS。
- [ ] 執行完整後端測試；Expected: PASS。

### Task 5: Step 4 畫面與完整驗證

**Files:** Modify `frontend/src/api/client.ts`, `components/ExplorationRanking.tsx`, 相關 CSS； Test `frontend/tests/exploration-ranking.test.tsx`。

**Interfaces:** 逐偏好題目、來源、可比母體、未知原因、重試與相對值顯示；學校簡介及 Step 5 選擇保留。

- [ ] 寫偏好題目和相對物價、無法比較、重試的失敗畫面測試；執行 Vitest，Expected: FAIL。
- [ ] 更新畫面與型別；執行 Vitest，Expected: PASS。
- [ ] 執行後端完整 pytest、前端完整 Vitest、`npm run build`、`git diff --check`；Expected: PASS，並將真實 Azure 驗收另行列出。
