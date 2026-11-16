# Step 3 申請事實表格與偏好對話 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Step 3 讓申請者直接保存可核對的申請事實，由 Agent 只整理排名偏好；生活方式與交通依目前有效的官方證據參與排名。

**Architecture:** 沿用 `AdvisorState` 的草稿／確認版本及 SQLite state CAS；新增事實表格專用 PATCH，保留 Step 4 來源指定補問。偏好對話只更新偏好，推薦服務將本 session 已核准的版本化來源轉成受控特徵，`ranking.py` 以確定規則計分。

**Tech Stack:** FastAPI、Pydantic、SQLite、React、TypeScript、Vitest、pytest、Ruff。

**Spec:** `docs/superpowers/specs/2026-11-16-structured-facts-preference-conversation-design.md`

## Global Constraints

- GPA、語言檢定與偏好都可留空；未提供資料維持未知，只有使用者確認可進 Step 4。
- `departure_year` 為四位西元年；`year` 仍是出發時年級，不得互轉。
- Step 3 Agent 不得寫入資格事實；Step 4 只依可信結構化官方規則補問。
- PDF 已核對清單限定候選；生活／交通只用本 session 核准且目前有效的官方來源或已審查 PDF 列，沒有證據不推測。
- 不啟動／重啟使用者的既有後端；本機 fixture 與真實 Azure 驗收分開回報。
- 依使用者偏好，不執行 `git add`、commit、merge 或 push；完成後保留工作樹修改。

## Review Focus

1. 表格只送一個欄位或送 `null`／`[]` 時，未送欄位維持原值，已清除欄位維持未知：Task 1 的 PATCH 測試。
2. GPA／檢定含 `NaN`、負值、無滿分制或部分檢定列時拒絕整次寫入：Task 1 的驗證測試。
3. 舊 session 有待重試或正在修正的回答時，切換模式不遺失回答：Task 2 的遷移測試。
4. 另一分頁送出不改草稿的偏好回合時，舊頁的摘要確認仍衝突：Task 1 的確認測試。
5. 核准頁面失效、過期或不屬於此候選時，生活／交通不得匹配或計分：Task 3 的證據測試。

---

## File map

- `backend/src/exangent/domain/models.py`：表格 PATCH 請求、訪談模式、偏好修正動作及確認版本模型。
- `backend/src/exangent/services/advisor_form.py`：表格欄位標準化、配對驗證和部分更新合併；不呼叫 Azure。
- `backend/src/exangent/services/advisor.py`：Step 3／Step 4 模式邊界、CAS、待重試、偏好類別修改及摘要確認。
- `backend/src/exangent/api/routes/advisor.py`：事實 PATCH 與偏好明確移除端點。
- `backend/src/exangent/adapters/azure/foundry_agent.py`：偏好模式的提案說明；保留官方補問提示。
- `backend/src/exangent/adapters/store.py`：讀取與核對候選所屬的已核准官方頁面；沿用 SQLite state CAS。
- `backend/src/exangent/domain/preference_signals.py`：生活／交通的受控需求與來源特徵映射、引句檢查。
- `backend/src/exangent/domain/ranking.py`、`backend/src/exangent/api/routes/recommendations.py`：版本化偏好證據與確定性計分。
- `frontend/src/api/client.ts`：型別與兩個新寫入 API；`frontend/src/components/AdvisorFactsForm.tsx`：申請事實表格；`frontend/src/components/AdvisorInterview.tsx`：偏好對話和類別操作；`frontend/src/App.tsx`：同頁儲存與確認；`frontend/src/style.css`：窄螢幕布局。
- `backend/tests/test_advisor.py`、`backend/tests/test_api.py`、`backend/tests/test_recommendations.py`、`backend/tests/test_store.py`、`frontend/tests/*`：對應行為與回歸測試。

### Task 1: 表格事實的原子儲存與確認版本

**Files:** Create `backend/src/exangent/services/advisor_form.py`; modify `backend/src/exangent/domain/models.py`, `backend/src/exangent/services/advisor.py`, `backend/src/exangent/api/routes/advisor.py`; test `backend/tests/test_advisor.py`, `backend/tests/test_api.py`。

**Interfaces:** `AdvisorFactsPatchRequest(expected_revision: int, expected_turn_count: int, changes: AdvisorFormFactChanges)`；`AdvisorService.patch_facts(session_id: str, request: AdvisorFactsPatchRequest) -> dict[str, Any]`；`AdvisorSummaryRequest.expected_turn_count: int`。`changes` 只含表格欄位（及舊 session 已有值的學校／年級／學期），未送欄位保持原值，`null`／空字串／`[]` 為明確清除。

- [ ] **Step 1: 寫失敗測試。** `test_facts_patch_merges_only_supplied_fields_and_clears_explicit_values` 斷言未送事實不變、`language_tests=[]` 清除；`test_facts_patch_rejects_invalid_grade_and_partial_test_without_mutation` 覆蓋非有限／負數、GPA 滿分制配對及缺考試／總分；`test_facts_patch_conflicts_with_concurrent_turn_or_research` 覆蓋 409 與研究失效；`test_summary_confirm_rejects_unseen_turn_with_same_revision` 覆蓋回合數。
- [ ] **Step 2: 確認測試先失敗。** Run: `backend/.venv/bin/pytest -q backend/tests/test_advisor.py backend/tests/test_api.py -k 'facts_patch or unseen_turn'`；Expected: 新 API／欄位測試失敗。
- [ ] **Step 3: 實作型別化 PATCH、驗證與 CAS。** `advisor_form.py` 提供 `merge_form_changes(facts: ProfileFacts, changes: AdvisorFormFactChanges) -> ProfileFacts`；考試名稱標準化與資格比較共用相同名稱鍵，日期用 ISO `YYYY-MM-DD`，GPA 滿分制標準十進位字串。只在草稿變動時加版本；已確認資料變動時標研究過期；保存中保留完整 state 快照 CAS。確認 API 必檢查 `expected_turn_count`。
- [ ] **Step 4: 跑測試及相關回歸。** Run: `backend/.venv/bin/pytest -q backend/tests/test_advisor.py backend/tests/test_api.py`；Expected: PASS。

### Task 2: 偏好專用訪談與舊 session 安全切換

**Files:** Modify `backend/src/exangent/domain/models.py`, `backend/src/exangent/services/advisor.py`, `backend/src/exangent/adapters/azure/foundry_agent.py`, `backend/src/exangent/api/routes/advisor.py`; test `backend/tests/test_advisor.py`, `backend/tests/test_api.py`。

**Interfaces:** `AdvisorState.intake_mode: Literal['legacy','structured_preferences']`（缺值視為 legacy）；`AdvisorTurnRequest.revise_preference_key: PreferenceKey | None`；`AdvisorService.remove_preference_key(session_id: str, key: PreferenceKey, expected_revision: int, expected_turn_count: int) -> dict[str, Any]`。後端回應保留既有欄位並新增 `intake_mode`。

- [ ] **Step 1: 寫失敗測試。** `test_new_intake_asks_only_ranking_preferences_and_ignores_fact_proposals`；`test_preference_category_replace_and_explicit_remove_keep_other_categories`；`test_legacy_retry_and_revision_finish_before_mode_switch`；`test_failed_turn_may_be_retried_or_explicitly_abandoned`；`test_follow_up_still_accepts_source_named_fact`。
- [ ] **Step 2: 確認失敗。** Run: `backend/.venv/bin/pytest -q backend/tests/test_advisor.py -k 'new_intake_asks_only or preference_category_replace or legacy_retry_and_revision or explicitly_abandoned'`；Expected: FAIL。
- [ ] **Step 3: 實作模式、提案範圍與明確操作。** 新 session 直接問偏好；偏好模式拒絕任何 `fact_updates`／`clear_fields`，普通回合忽略 `remove_preference_keys`；類別修正只取代使用者指定的一類，刪除須獨立明確請求與 CAS。舊 session 的待重試／修正先完成原題，再以 CAS 切換；放棄待重試須原子清除私有 pending 記錄，不默默丟棄。Step 4 保留來源指定補問。
- [ ] **Step 4: 跑訪談與 API 測試。** Run: `backend/.venv/bin/pytest -q backend/tests/test_advisor.py backend/tests/test_api.py`；Expected: PASS。

### Task 3: 生活與交通的版本化證據計分

**Files:** Create `backend/src/exangent/domain/preference_signals.py`; modify `backend/src/exangent/domain/ranking.py`, `backend/src/exangent/adapters/store.py`, `backend/src/exangent/api/routes/recommendations.py`; test `backend/tests/test_recommendations.py`, `backend/tests/test_store.py`。

**Interfaces:** `PreferenceSignal(key: Literal['lifestyle','transport'], feature: str, polarity: Literal['available','unavailable'], evidence: Evidence, source_id: str, candidate_id: str)`；`CandidateRankingEvidence.preference_signals: list[PreferenceSignal]`。來源擷取服務只回傳本 session、該候選、核准、可讀、目前版本且新鮮的官方頁面，或已審查 PDF 列的明確內容；排名器仍驗證來源與版本。

- [ ] **Step 1: 寫失敗測試。** `test_lifestyle_and_transport_score_only_explicit_current_candidate_evidence`；`test_generic_convenience_is_not_scored_and_absence_is_unknown`；`test_negative_source_statement_is_not_a_positive_match`；`test_preference_signal_rejects_unapproved_stale_or_other_candidate_page`；`test_preference_signal_citations_survive_recommendation_response`。
- [ ] **Step 2: 確認失敗。** Run: `backend/.venv/bin/pytest -q backend/tests/test_recommendations.py -k 'lifestyle_and_transport or generic_convenience or preference_signal'`；Expected: FAIL。
- [ ] **Step 3: 實作受控映射與證據快照。** 具體需求限校內住宿、學生社團、運動設施、校園接駁、地鐵／鐵路、公車等可核對特徵；模糊需求回 `not_scored`。只接受有肯定／否定語境的原文引句，沒有明確證據回 `unknown`；來源失效時不計分。`ranking.py` 增加兩類到 `_SUPPORTED_KEYS` 並保留現有每匹配項一分與最多五校規則。
- [ ] **Step 4: 跑推薦與來源回歸。** Run: `backend/.venv/bin/pytest -q backend/tests/test_recommendations.py backend/tests/test_store.py`；Expected: PASS。

### Task 4: Step 3 事實表格與偏好對話

**Files:** Create `frontend/src/components/AdvisorFactsForm.tsx`; modify `frontend/src/api/client.ts`, `frontend/src/components/AdvisorInterview.tsx`, `frontend/src/components/AdvisorSummaryMessage.tsx`, `frontend/src/App.tsx`, `frontend/src/style.css`; test `frontend/tests/advisor.test.tsx`, `frontend/tests/summary.test.tsx`, `frontend/tests/user-controlled-interview.test.tsx`。

**Interfaces:** `patchAdvisorFacts(sessionId: string, request: AdvisorFactsPatchRequest)`、`removeAdvisorPreference(sessionId: string, request: RemoveAdvisorPreferenceRequest)`；`AdvisorFactsForm` 接收 `state`、`busy`、`onSave`、`onDirtyChange`；確認請求傳 `expected_revision` 與 `expected_turn_count`。

- [ ] **Step 1: 寫失敗測試。** 表格保存多筆檢定與清除、未儲存阻擋確認、GPA 與檢定列行內驗證、偏好類別修改／刪除、對話中的資格數字不寫草稿、窄螢幕單欄及返回 Step 3 重新確認。
- [ ] **Step 2: 確認失敗。** Run: `cd frontend && npm test -- --run tests/advisor.test.tsx tests/summary.test.tsx tests/user-controlled-interview.test.tsx`；Expected: 新互動測試失敗。
- [ ] **Step 3: 實作表格、偏好 UI 與資料流。** 初始表格帶入草稿；編輯 dirty 時保留輸入、409 顯示重新核對；只按明確保存寫入。Step 3 顯示表格＋偏好對話＋共同確認，Step 4 只顯示來源補問。編輯已確認資料讓研究過期；偏好摘要標示計分條件及明確的類別操作。
- [ ] **Step 4: 跑前端相關測試與 build。** Run: `cd frontend && npm test -- --run tests/advisor.test.tsx tests/summary.test.tsx tests/user-controlled-interview.test.tsx && npm run build`；Expected: PASS。

### Task 5: 全流程回歸與驗收

**Files:** Modify `frontend/tests/App.test.tsx`, `frontend/tests/documents.test.tsx`, `frontend/tests/guided-app.test.tsx` only where assertions no longer describe current UI；update `README.md` and relevant specs only for actual behavior。

**Interfaces:** No new production API; checks Task 1–4 together。

- [ ] **Step 1: 核對並修正舊測試斷言。** 保留文件上傳、學校核對、摘要確認與導覽的行為覆蓋；更新舊標題／流程預期，不刪除仍有效的驗證。
- [ ] **Step 2: 執行完整檢查。** Run: `backend/.venv/bin/ruff check backend/src backend/tests && backend/.venv/bin/pytest -q backend/tests --tb=short`、`cd frontend && npm test -- --run && npm run build`、`git diff --check`；Expected: 全部 PASS。
- [ ] **Step 3: 實際檢查可用環境。** 若可用獨立測試服務，以瀏覽器操作新舊 session 的 Step 3、確認及返回修改；不重啟既有 backend。記錄 fixture、瀏覽器及真實 Azure 各自有無驗收，不把本機測試當成 live Azure 成功。
