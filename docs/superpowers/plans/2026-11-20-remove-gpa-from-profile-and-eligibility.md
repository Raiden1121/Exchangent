# 移除申請人 GPA 資料與資格比較實作計畫

> 本計畫依 `docs/superpowers/specs/2026-11-20-remove-gpa-from-profile-and-eligibility-design.md` 執行。開始修改程式前需先確認此計畫。

**目標：** 從 Step 3、訪談、結構化事實與資格比較中移除申請人 GPA，同時保留官方 GPA 條件的來源證據並明確標為未判定。

**架構：** 申請資料由 `ProfileFacts` 經 Advisor API 儲存在 `advisor_states` JSON 中；資格引擎以 `Requirement` 比較已確認事實。移除 ProfileFacts 的 GPA 欄位後，以定向舊資料遷移清理已儲存的 `draft.facts`、`confirmed_facts` 及 profile JSON。官方 GPA 規則維持為來源條件，但 evaluator 固定回傳 unknown，且不建立缺件提示。

**技術：** FastAPI／Pydantic、SQLite JSON payload、React／TypeScript、既有 Python 與 Vitest 測試檔（只改寫既有案例，不執行測試）。

## 全域限制

- 不刪除官方來源文件的 GPA 門檻與引文；不得因為移除 GPA 比較而把仍有必要 GPA 條件的候選校標成 eligible。
- 只移除申請人的結構化 GPA；訪談文字按既有 session 清除期限處理。
- 保留語言檢定分數、語言級別、其他事實和偏好行為。
- 不新增或執行測試；不提交或暫存變更。
- 保留工作目錄中本任務以外的既有變更。

## 審查重點

- `ProfileFacts` 和 API 不再接受／回傳申請人 `grade`、`grade_scale`。
- 舊 SQLite JSON 能在模型移除欄位後讀取；讀取遷移會清除結構化 GPA 及過期 GPA pending prompt。
- 歷史對話中的 GPA 不會因舊槽位被視為新 GPA 事實，也不會造成 UI 修正入口錯誤。
- 官方 GPA 條件的證據仍可見；單一條件顯示未納入判定，整體必要條件有 unknown 時不會 eligible。
- GPA 條件不再進入 Step 3 缺件補問或 Web Research follow-up。

---

### Task 1：移除申請人 GPA 的領域模型與 API 欄位

**Files:**
- Modify: `backend/src/exangent/domain/models.py`
- Modify: `backend/src/exangent/services/advisor_form.py`
- Modify: `backend/src/exangent/services/advisor_evidence.py`
- Modify: `backend/src/exangent/services/advisor.py`
- Modify: `frontend/src/api/client.ts`
- Modify: affected existing backend and frontend tests

- [x] 從 `ProfileFacts`、`AdvisorFormFactChanges`、`AdvisorFactUpdates`、新訪談槽位與新 API 請求型別移除 GPA 欄位。
- [x] 移除 GPA 成對驗證、GPA quote/scale 驗證、修正映射及 unresolved 處理。
- [x] 為歷史訪談 entry 保留安全的相容讀取方式，避免舊 `grade` 槽位讓 AdvisorState 讀取失敗；新的 turn request 與 agent schema 不接受這些槽位。
- [x] 更新既有契約與服務案例，覆蓋舊狀態可載入及新 API 不再接受 GPA。

### Task 2：遷移已儲存結構化事實並清除過期追問

**Files:**
- Modify: `backend/src/exangent/adapters/store.py`
- Modify: `backend/tests/test_advisor.py` 或現有 Store 測試檔

- [x] 在讀取舊 AdvisorState 時，定向移除 `draft.facts`、`confirmed_facts` 和巢狀 profile facts 的 `grade`／`grade_scale`，不要觸碰來源 Requirement 的 `grade`、門檻值或 evidence。
- [x] 清除 GPA `pending_prompts`、`deferred_prompts`、`unresolved` 與待處理 GPA turn；讓狀態回到可繼續訪談或摘要確認的狀態。
- [x] 對已遷移 JSON 寫回 SQLite，避免之後持續保存舊結構化 GPA；在 `profiles` JSON 的讀寫路徑也套用同一個事實清理規則。
- [x] 保留歷史對話文字與其既有 session 到期清除機制；歷史 GPA 槽位只作相容讀取，不可重新成為可修正欄位。

### Task 3：移除 Step 3、摘要及訪談中的 GPA 入口

**Files:**
- Modify: `frontend/src/components/AdvisorFactsForm.tsx`
- Modify: `frontend/src/components/AdvisorSummaryMessage.tsx`
- Modify: `frontend/src/components/AdvisorInterview.tsx`
- Modify: `frontend/src/App.tsx`
- Modify: affected existing frontend tests

- [x] 移除 Step 3 GPA 與 GPA 滿分制欄位及成對輸入驗證，讓剩餘網格自然重排。
- [x] 移除摘要欄位標籤、事實摘要字串與 GPA 修正按鈕。
- [x] 更新訪談說明文字與個資提示，反映 GPA 不再是申請事實欄位；歷史 GPA turn 不顯示可用的 GPA 修正入口。
- [x] 更新既有表單、摘要與訪談案例，不新增測試案例。

### Task 4：停止 Advisor 抽取與研究流程收集 GPA

**Files:**
- Modify: `backend/src/exangent/adapters/azure/foundry_agent.py`
- Modify: `backend/src/exangent/adapters/azure/openai_client.py`
- Modify: `backend/src/exangent/services/web_research.py`
- Modify: affected existing advisor/research tests

- [x] 從 Foundry function schema、訪談指示與允許欄位移除申請人 GPA 更新、追問與證據。
- [x] 移除 GPA-specific quote 驗證；Web Research 的缺件欄位清單不再包含 GPA 或滿分制。
- [x] 官方規則抽取仍可記錄頁面中的 GPA 條件作為 requirement/evidence，不把申請人 GPA 加入 profile。
- [x] 更新現有 agent schema 與研究 follow-up 案例。

### Task 5：讓 GPA 官方條件固定為未判定且不追問

**Files:**
- Modify: `backend/src/exangent/domain/eligibility.py`
- Modify: `backend/src/exangent/domain/models.py`
- Modify: `frontend/src/components/Recommendations.tsx` only if a display label needs adjustment
- Modify: affected existing eligibility/recommendation/home-screening tests

- [x] 移除 `_same_grade_scale`、GPA 數值比較與 GPA 缺件槽位；`grade` requirement leaf 固定得到 `unknown`。
- [x] 為 GPA requirement check 提供明確原因「此 GPA 條件未納入系統資格判定」。
- [x] 不從 GPA requirement 產生 missing-field prompt，包含 home screening、host research 和巢狀條件。
- [x] 保留目前必要 unknown 條件阻止 `eligible` 的總體規則；更新既有測試驗證 GPA 規則不會導致追問或錯誤的 eligible 結果。

### Task 6：更新現行文件並做靜態差異檢視

**Files:**
- Modify: current product documentation that describes GPA as an applicant fact or qualification comparison
- Modify: affected existing test assertions only

- [x] 更新目前 README／現行流程文件中的 GPA 行為說明；不改寫歷史規格封存內容。
- [x] 檢視剩餘 `grade` 參照，確認只屬於官方 requirement/evidence、來源原文或訪談歷史相容讀取。
- [x] 依本次工作約束不執行測試；完成程式碼與文件差異檢視後回報未執行的驗證項目。
