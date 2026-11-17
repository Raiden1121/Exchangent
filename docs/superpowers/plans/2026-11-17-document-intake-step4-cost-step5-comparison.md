# 多類文件匯入、Step 4 比較、生活費與 Step 5 深入探索 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:executing-plans` to implement this plan task by task. Each task has a checkable result. This document is a plan only; no product code has been changed for it.

**Goal:** 讓同一工作階段能正確處理甄選簡章、姐妹校清單及其他學校文件，並依序改善 Step 4 的選校體驗、生活費證據，以及 Step 5 的跨校比較與深入研究。

**Architecture:** 延續 React／FastAPI／SQLite 與既有 Document Intelligence、結構化規則、學校事實及檢索服務。先在文件與表格層建立用途分類，再讓資格規則、候選學校及描述性資料各走自己的證據流程；Step 4／5 共用版本化學校事實與成本摘要，不由前端各自推斷資料是否可比較。

**Tech Stack:** Python、FastAPI、Pydantic、SQLite、pypdf、Azure Document Intelligence／OpenAI／Foundry、pytest；React、TypeScript、Vitest、Playwright CLI。真實 Azure 與指標資料來源是獨立驗收項。

**Spec:** [既有 Step 4／5 設計](../specs/2026-11-17-step4-ranking-step5-school-details-design.md)為既有架構與資格界線；本計畫「需求契約」以使用者本次指定的五階段順序為準，覆蓋該舊規格中已過時的單校 Step 5 敘述。

**執行順序：**完成階段 1 的資料正確性與回歸後再進階段 2；階段 3 的成本資料契約完成後，階段 4 才使用它建立比較表；階段 5 最後做整體驗收。每階段留下可檢視結果，不跳過失敗的前置階段。

## 需求契約

1. 同一入口最多接收現行上限內的多種 PDF。每份文件顯示「甄選規則／學校清單／學校資料／其他」及辨識理由，使用者可修正分類。混合文件仍按**表格／章節**分流，文件主分類不把不相干表格變成候選學校。學校資料必須在確認對應學校後才供該校研究；「其他」只保存與待分類，不默默加入資格或排名。
2. Step 2 候選學校只來自有校名及可追溯頁碼的學校清單列；甄選簡章的時程／繳件表不能產生「未辨識學校名稱」。本校公告的資格規則、行政待辦與無法結構化的文字須分開顯示，保留原文與頁碼。「已上傳但規則擷取不足」與「未上傳公告」是不同狀態。
3. 已上傳文件可在同一 session 重新解析；唯一可確定對應的已確認選校與其 ID 保留。模糊對應保留在待核對清單，不能偷偷轉給另一所學校；資料版本改變時使舊 Step 4／5 結果失效。
4. Step 4 卡片資訊密度一致，摘要只放短介紹、適配原因、成本狀態與選取操作，長原文按需展開。Agent 面板只顯示後端真實活動、可核對來源數、重用／失敗／缺資料等狀態；所有使用者文案為繁體中文。
5. 成本資料嚴格區分完整學生月預算、具金額的部分價格，以及有基準與日期的城市相對消費指標。不同口徑不合計、不互相換算；只有可比較月預算可用於月預算排名。無年份總額可顯示為參考，並明寫不能比較的原因。
6. Step 5 頁首先顯示最多五校的比較表，再顯示單校主題詳情。各主題要有獨立查詢、來源核對、進度及缺口；可安全讀取的官方 PDF 可作來源。正文短中文結論附編號，完整原文與來源集中在後方，長文預設折疊。既有每校對話與五校名額限制保持隔離。

## Global Constraints

- 不擴大 Step 2 候選池；學校資料、城市指標或公開搜尋結果都不能憑空新增候選學校。
- 本校條件先篩；本校未知維持「待核對」，交換校限制另標示，偏好分數不能冒充申請資格。
- 所有可用規則與學校事實保留來源原文、文件頁碼或網址、內容版本及日期；LLM 輸出若找不到原文，保持未知。
- 本校 PDF 檢索、上傳的學校資料檢索與學校官方頁面檢索分開；RAG 是找證據的手段，不直接把自由文字判為符合資格。上傳的學校資料若未核對其官方性，不得證明交換校資格。session 到期／刪除時清除私有文件向量及研究狀態。
- 城市指標必須來自允許程式存取與顯示的資料來源。Numbeo 公開網站不得自動爬取；其 API 要有有效授權與金鑰。沒有可用來源時顯示「尚無指標」，不填虛構值。
- 現有已修改的工作樹不得重設或覆蓋；不執行 `git add`、commit、merge、push，也不重啟使用者的 backend。固定 fixture、建置、真實 Azure 與實際瀏覽器驗收分開記錄。

## Review Focus

- 一份 PDF 同時有學校表與一般規則表時，只把學校表轉候選列，規則文字仍進本校規則流程。Task 1 測試。
- 重新解析後 Azure 改變表格列順序或頁碼時，舊確認選校不得配到同名異國／不同方案。Task 3 測試。
- 本校公告含「60／70 分」但未明示成績量尺或含複雜國籍例外時，保留引文與待核對狀態，不自行補值。Task 2 測試。
- 生活費頁有多個分項與一個 `Total`、但無資料年份時，顯示總額參考與限制，不把整段保險／活動文字當部分價格。Task 6 測試。
- Step 5 部分學校研究失敗、資料更新或切換學校時，比較表與來源錨點仍對到正確學校及版本。Task 9 測試。

---

## 階段 1：文件匯入與既有資料修復

### Task 1：文件／表格用途分類與候選列門檻

**Files:** Create `backend/src/exangent/domain/document_classification.py`; modify `backend/src/exangent/adapters/azure/document_intelligence.py`, `backend/src/exangent/services/document_ingestion.py`, `backend/src/exangent/api/routes/documents.py`, `backend/src/exangent/adapters/store.py`; test `backend/tests/test_document_ingestion.py`, `backend/tests/test_api.py`.

**Interfaces:** `DocumentRole = Literal['home_rules','school_catalog','school_material','other']`；`TableRole = Literal['school_catalog','non_catalog','uncertain']`。`classify_document(analysis: AnalyzedDocument, filename: str) -> DocumentClassification` 回文件建議類別、辨識依據與每張表的角色。`normalize_candidates(..., allowed_table_indexes: set[int])` 只處理已辨識學校表；表格需有唯一校名欄、可核對來源頁碼，以及明示國家欄或可無歧義沿用的國家段落，否則列為待核對而不灌入 Step 2。

- [ ] 寫失敗測試：名額表的學校／語言／名額欄正常擷取；甄選簡章的時程及資料準備表產生零候選列；同檔混合表格只轉學校表；空校名不能進 Step 2。
- [ ] 在 `backend/` 跑 `.venv/bin/python -m pytest -q tests/test_document_ingestion.py tests/test_api.py`，確認新增測試因分類門檻未實作而失敗。
- [ ] 加入資料欄位與 SQLite 遷移；原始分析結果以版本化 layout 快照保存供後續重新分類。後端回應加入文件類別、分類依據及 `candidate_count`，原有欄位維持相容。
- [ ] 重跑焦點測試；同一 PDF 的非學校表不出現在 `get_candidates()`，混合文件的其他章節不因此被丟棄。

### Task 2：按章節／頁碼處理分類文件與限定範圍檢索

**Files:** Create `backend/src/exangent/services/home_document_rules.py`; modify `backend/src/exangent/adapters/azure/document_intelligence.py`, `backend/src/exangent/adapters/azure/openai_client.py`, `backend/src/exangent/services/document_ingestion.py`, `backend/src/exangent/services/retrieval.py`, `backend/src/exangent/services/school_information.py`, `backend/src/exangent/adapters/store.py`, `backend/src/exangent/adapters/school_store.py`, `backend/src/exangent/api/routes/documents.py`, `backend/src/exangent/domain/models.py`; test `backend/tests/test_rule_drafting.py`, `backend/tests/test_home_screening.py`, `backend/tests/test_web_rag.py`, `backend/tests/test_school_information.py`, `backend/tests/test_api.py`.

**Interfaces:** `PageSection(page: int, heading: str, exact_text: str)` 從 layout 頁面／pypdf 可核對文字建立；`draft_home_sections(sections: list[PageSection]) -> HomeRuleDraftResult` 逐節擷取並回資格、行政待辦、未解析條款及章節覆蓋狀態。`RetrievalService.index_private_document_sections(session_id, document_id, scope, school_id, sections)` 儲存**私有、按頁碼切分**的檢索單位；`scope=home_rules` 不綁學校，`scope=school_material` 必須綁本 session 已確認的候選學校。`PUT /api/sessions/{session_id}/documents/{document_id}/school-links` 接 `expected_review_revision, [{school_id, first_page, last_page}]`，原子保存對應並檢查校名／國家及頁碼。錯校或模糊配對不供 Step 4／5 使用。文字只能輔助找引文，不能取代結構化規則評估。

- [ ] 寫失敗測試：簡章第 6 頁的申請資格與語言條款保留頁碼；時程／繳件屬行政待辦；量尺不明的成績門檻及複雜國籍例外保持未解析；學校資料若未綁校或綁錯校不能進 Step 4／5；另一文件的選校儲存不得清掉簡章規則；檢索不能把私有文字串到其他 session 或交換校。
- [ ] 在 `backend/` 跑 `.venv/bin/python -m pytest -q tests/test_rule_drafting.py tests/test_home_screening.py tests/test_web_rag.py tests/test_school_information.py tests/test_api.py`，確認新增測試先失敗。
- [ ] 實作逐章擷取、原文完全匹配與覆蓋檢查，並為上傳學校資料建立逐頁對應與引用。新增 `home_notice_state = missing|uploaded_insufficient|review_ready`，讓已收到簡章但有效規則不足時顯示準確原因；保留現有三態資格評估。
- [ ] 重跑焦點測試；固定簡章不再只因有一條 `unparsed` 規則就被稱為「已核對資格」，也不錯稱「未上傳公告」。

### Task 3：可重試的重新解析與選校保留

**Files:** Modify `backend/src/exangent/api/routes/documents.py`, `backend/src/exangent/adapters/store.py`, `backend/src/exangent/services/document_ingestion.py`, `backend/src/exangent/services/exploration.py`, `backend/src/exangent/services/school_detail.py`; test `backend/tests/test_api.py`, `backend/tests/test_store.py`, `backend/tests/test_exploration_api.py`.

**Interfaces:** `PUT /api/sessions/{session_id}/documents/{document_id}/classification` 接 `document_type, expected_review_revision`；`POST /api/sessions/{session_id}/documents/{document_id}/reprocess` 接 `expected_review_revision`，回新分類、候選列、規則覆蓋及保留／待核對的選校數。重複同文件 hash＋解析版本的請求回同一結果。舊資料沒有 layout 快照時才需重新呼叫 Document Intelligence；只需修規則且已有文字時重用原文。

- [ ] 寫失敗測試：同一 session 重新解析不占第二份 PDF 名額；唯一的國家＋校名＋方案＋來源頁對應保留原 candidate ID 與已確認狀態；模糊／衝突對應列入待核對，不自動轉移；並行請求檢查 revision。
- [ ] 跑 `.venv/bin/python -m pytest -q tests/test_api.py tests/test_store.py tests/test_exploration_api.py`，確認新增測試先失敗。
- [ ] 以 SQLite `BEGIN IMMEDIATE` 原子替換文件分析與候選對應；保留可確定的已確認列，將受影響的 Step 4／5 工作標為舊版，要求以新證據重新整理，不清除其他文件。
- [ ] 重跑焦點測試；以既有兩份 PDF 的保存資料驗證「可本機重分類」與「需重新 Azure 分析」各自明確回報，不悄悄耗費雲端請求。

### Task 4：統一上傳入口與文件核對介面

**Files:** Modify `frontend/src/components/DocumentReview.tsx`, `frontend/src/components/SchoolPicker.tsx`, `frontend/src/api/client.ts`, `frontend/src/App.tsx`, `frontend/src/style.css`; test `frontend/tests/documents.test.tsx`, `frontend/tests/App.test.tsx`.

**Interfaces:** 一個上傳控制支援多份 PDF；每份卡片顯示建議類別、理由、頁數、候選列數或資格條款數、低信心提示、變更類別與重新解析操作。學校資料提供「對應已確認學校」控制，對應未確認前只保留檔案與待辦。Step 2 只讀學校清單候選列；規則文件顯示章節覆蓋、原文頁碼及「已上傳但待核對」原因。

- [ ] 寫失敗互動測試：同時上傳兩類 PDF 後，簡章顯示「甄選規則」且不出現在選校表；修正分類後重載仍保存；重新解析保留可確定的已選學校，失敗可重試。
- [ ] 在 `frontend/` 跑 `npm test -- --run tests/documents.test.tsx tests/App.test.tsx`，確認新增測試先失敗。
- [ ] 更新文案與文件卡片；`SchoolPicker` 不再輸出空校名的假學校列；維持文件上限、頁數上限及錯誤可讀性。
- [ ] 重跑焦點測試與 `npm run build`；完成階段 1 驗收後才進階段 2。

## 階段 2：Step 4 卡片與 Agent 活動

### Task 5：一致的摘要卡與可操作的真實進度

**Files:** Modify `frontend/src/components/ExplorationRanking.tsx`, `frontend/src/style.css`, `frontend/src/api/client.ts`; as needed modify `backend/src/exangent/services/exploration.py` 的活動輸出；test `frontend/tests/exploration-ranking.test.tsx`, `backend/tests/test_exploration_api.py`.

**Interfaces:** 卡片只顯示城市／國家、最多三句簡介、兩項適配理由、成本狀態、勾選控制；選取列固定在卡片底部，完整事實與探索紀錄用可鍵盤操作的展開區。活動面板按學校列出目前階段、真實來源數、完成／部分／失敗／重用結果；內部狀態 `running` 等一律轉成中文。

- [ ] 寫失敗測試：摘要極長、沒有簡介、部分價格為長段文字、重用快取、來源讀取失敗及多人批次時，卡片操作位置與狀態文案仍可預期；無後端事件時不增加假階段／假百分比。
- [ ] 跑 `frontend/` 的 `npm test -- --run tests/exploration-ranking.test.tsx` 與 `backend/` 的 `.venv/bin/python -m pytest -q tests/test_exploration_api.py`，確認新增情境先失敗。
- [ ] 將桌面雙欄卡片設為同列等高、手機單欄；摘要限制長度並提供展開全文，來源與研究紀錄不擠壓選取控制。活動列表沿用持久化事件與目前輪詢，不另造進度。
- [ ] 重跑焦點測試與前端建置；桌面、手機、鍵盤與螢幕閱讀器檢查留到階段 5 整體驗收。

## 階段 3：生活費三種證據

### Task 6：完整月預算、部分價格與無年份總額

**Files:** Modify `backend/src/exangent/domain/student_budget.py`, `backend/src/exangent/domain/exploration_ranking.py`, `backend/src/exangent/services/school_detail.py`, `backend/src/exangent/services/exploration.py`; create `backend/src/exangent/domain/school_cost.py` 作 Step 4／5 共用摘要；modify `frontend/src/api/client.ts`, `frontend/src/components/ExplorationRanking.tsx`, `frontend/src/components/SchoolDetail.tsx`; test `backend/tests/test_living_cost.py`, `backend/tests/test_exploration_ranking.py`, `backend/tests/test_school_detail.py`, `frontend/tests/exploration-ranking.test.tsx`, `frontend/tests/school-detail.test.tsx`.

**Interfaces:** `summarize_school_costs(facts: list[SchoolFact], rates: ExchangeRateSnapshot, as_of: date) -> SchoolCostSummary`；`SchoolCostSummary` 分成 `monthly_budget`、`partial_prices`、`city_index`、`comparison_reason`。月預算解析優先使用明示 `Total` 的單一總額／範圍，必須核對原文、幣別、每月、涵蓋房租與資料年份；多分項不得自行加總。部分價格必須有真實金額、幣別及可辨項目；純文字敘述不算價格。既有 `cost_evidence`／`living_cost` 回應欄位在前端遷移期間保持相容。

- [ ] 寫失敗測試：同段有房租／食物／交通／`Total` 時擷取總額；缺房租、缺期間、混合幣別、互相矛盾及無年份時不進可比較月費；保險／健身敘述沒有數字時不得列「部分價格」。
- [ ] 在 `backend/` 跑 `.venv/bin/python -m pytest -q tests/test_living_cost.py tests/test_exploration_ranking.py tests/test_school_detail.py`，確認新增測試先失敗。
- [ ] 實作共用摘要與原因碼；對無年份的來源顯示「找到完整總額，但年份未明，僅供參考」，保留引用，不參與預算分數或匯率估算；Step 4／5 用同一狀態文案。
- [ ] 重跑後端與前端焦點測試；哥白尼的「不含房租」維持部分參考，斯德哥爾摩資料的長段原文不再直接佔滿成本卡片。

### Task 7：城市相對消費指標與來源授權邊界

**Files:** Create `backend/src/exangent/domain/city_cost_index.py`, `backend/src/exangent/services/city_cost_index.py`; extend `backend/src/exangent/adapters/school_store.py`, `backend/src/exangent/services/exploration.py`, `backend/src/exangent/services/school_detail.py`, `frontend/src/api/client.ts` and both Step 4／5 components; test `backend/tests/test_city_living_research.py`, `backend/tests/test_living_cost.py`, `frontend/tests/exploration-ranking.test.tsx`, `frontend/tests/school-detail.test.tsx`.

**Interfaces:** `CityCostIndex(city_key, metric, value, baseline, includes_rent, period, source_url, provider, observed_at, licence_status)`；只接受可證明同一城市／國家、指標名稱、基準、日期及授權存取方式的資料。建立 `CityCostIndexProvider` 抽象介面與固定 fixture；如取得合法 API 授權再接實際提供者。指標不轉 TWD、不推算學生月預算、不進現有 `budget` 偏好分數。

- [ ] 寫失敗測試：相同來源／基準／期間的城市指標可顯示；只有國家級數字、基準不明、城市同名異國、日期缺少或來源不允許程式取用時維持未知。
- [ ] 在 `backend/` 跑 `.venv/bin/python -m pytest -q tests/test_city_living_research.py tests/test_living_cost.py`，確認新增測試先失敗。
- [ ] 加入來源契約、快取與「含房租／不含房租」標籤；UI 將指標與完整月費並列但分欄說明。若選用 Numbeo，僅用獲授權的官方 API；未取得金鑰／授權時不自動抓其網站。
- [ ] 重跑焦點測試及前端建置；把「有 fixture 指標」與「真實來源已接通」分成不同驗收結果。完成階段 3 後，Step 5 比較表才引用該資料契約。

## 階段 4：Step 5 深入研究與跨校比較

### Task 8：真正按主題研究，支援官方 PDF

**Files:** Modify `backend/src/exangent/services/deep_school_research.py`, `backend/src/exangent/services/school_information.py`, `backend/src/exangent/adapters/azure/school_extractor.py`, `backend/src/exangent/services/school_detail.py`; create `backend/src/exangent/adapters/official_pdf_reader.py`，共用現有公開網頁讀取的 DNS／TLS／redirect／大小邊界；test `backend/tests/test_school_information.py`, `backend/tests/test_school_detail.py`, `backend/tests/test_page_reader_dates.py`.

**Interfaces:** `TopicResearchOutcome(field, status, accepted_source_ids, usable_fact_ids, gap_reason, updated_at)`，`status=usable|partial|missing|failed|reused`。每主題有專用查詢與抽取欄位；只有該主題的可核對事實才算成功，不能因網頁提供其他欄位就提前結束。官方 PDF 限可信網域、大小／頁數上限、頁碼及內容 hash；有文字時用 pypdf，掃描檔依既有 Document Intelligence 能力處理，無法擷取則報缺口。

- [ ] 寫失敗測試：課程搜尋只找到學校簡介時課程仍為 `missing`；住宿／交通／支援各自保存結果；同校官方 PDF 引用精確頁碼；錯校、跨網域 redirect、損毀或過大 PDF 被拒；重試和快取不重複發查詢。
- [ ] 跑 `backend/` 的 `.venv/bin/python -m pytest -q tests/test_school_information.py tests/test_school_detail.py tests/test_page_reader_dates.py`，確認新增情境先失敗。
- [ ] 實作主題查詢與主題結果持久化，保持每批最多同時兩校及每 session 最多五校；進度回應給出中文可映射的狀態碼、已核對來源數與缺口，不把 `running` 原字串送到畫面。
- [ ] 重跑焦點測試；任一主題失敗時其他主題仍可閱讀，來源快取與跨校隔離維持有效。

### Task 9：比較表、單校詳情及來源錨點

**Files:** Create `frontend/src/components/SchoolComparison.tsx`; modify `frontend/src/components/SchoolDetail.tsx`, `frontend/src/api/client.ts`, `frontend/src/style.css`, `backend/src/exangent/services/school_detail.py`, `backend/src/exangent/api/routes/exploration.py`; test `frontend/tests/school-detail.test.tsx`, `frontend/tests/App.test.tsx`, `backend/tests/test_school_detail.py`, `backend/tests/test_exploration_api.py`.

**Interfaces:** `GET /api/sessions/{session_id}/exploration/comparison` 僅回本 session 已選且已啟動研究的最多五校、`selection_version`、每校 `data_version`、課程／方案／住宿／生活費三類／交通／支援／資格狀態／日期及來源 ID；回應由與單校詳情相同的事實整理器產生。此靜態路由需宣告在既有 `/{job_id}` 路由之前。比較表在 Step 5 首屏，點校名切到下方詳情；每格來源編號連到該校頁尾的來源項，錨點包含 school ID 與 source ID，避免 `[1]` 跨校混淆。

- [ ] 寫失敗測試：兩至五校比較、來源／日期／缺資料原因、資料更新後版本變動、切校與重載、跨校引用隔離；對話歷史仍屬原校。
- [ ] 跑 `backend/` 的 `.venv/bin/python -m pytest -q tests/test_school_detail.py tests/test_exploration_api.py` 與 `frontend/` 的 `npm test -- --run tests/school-detail.test.tsx tests/App.test.tsx`，確認新增測試先失敗。
- [ ] 實作表格、單校短中文主題段落與頁尾按主題分組的來源；長原文預設折疊。手機使用可鍵盤捲動的橫向表格與明確欄標，不以顏色單獨表示缺口。
- [ ] 重跑焦點測試與前端建置；比較格與詳情格說明相同，同一來源的頁碼／日期／連結一致。

## 階段 5：回歸、真實服務與瀏覽器驗收

### Task 10：固定 PDF 回歸及實際操作紀錄

**Files:** Extend `backend/tests/test_document_ingestion.py`, `backend/tests/test_rule_drafting.py`, `backend/tests/test_living_cost.py`, `backend/tests/test_school_detail.py`, `frontend/tests/documents.test.tsx`, `frontend/tests/exploration-ranking.test.tsx`, `frontend/tests/school-detail.test.tsx`; create `docs/acceptance/2026-11-17-document-step4-cost-step5-comparison.md`; update `README.md` 的完成／待驗收狀態。

**Interfaces:** 固定資料驗收不需要即時 Azure；真實服務驗收另記 Azure Document Intelligence、OpenAI、Foundry、指標提供者、實際瀏覽器與測試日期。文檔逐項標 `通過／部分通過／未驗收／失敗`，附錯誤原因，不把 fixture 成功等同真實資料品質。

- [ ] 用這兩份實際 PDF 的頁面文字及固定 Document Intelligence layout 回應建立可重現的無個資回歸輸入，驗證簡章零空校名、名額表有具名可選列、簡章第 6 頁條款原文／頁碼／核對狀態及重新解析選校保留；實際雲端重跑另列真實驗收。
- [ ] 在 `backend/` 跑 `.venv/bin/python -m pytest -q` 與 `.venv/bin/ruff check src tests`；在 `frontend/` 跑 `npm test -- --run`、`npm run build`。記錄完整輸出與任何既有失敗。
- [ ] 在隔離前後端埠上做桌面與 375px 手機流程：兩 PDF 上傳→Step 2 選校→Step 4 活動與等高卡→最多五校→Step 5 比較與詳情→切校／重載／來源。檢查鍵盤 Tab／Enter／Space、焦點、`aria-live`、表格標頭與 VoiceOver 可讀性。
- [ ] 另用真實 Azure 及已授權的指標來源做實測；若金鑰、授權或服務不可用，明列未驗收與下一步。更新 README 與驗收文件後才宣稱整體完成。

## 階段完成定義

| 階段 | 必須交付的可檢視結果 |
| --- | --- |
| 1 | 同一入口正確標示兩份 PDF；簡章不產生空校名；本校規則有頁碼、覆蓋與待核對狀態；重新解析不誤轉已選校。 |
| 2 | Step 4 卡片摘要與選取位置一致，真實活動、重用、失敗及來源數清楚。 |
| 3 | 三種成本資料分開；只有具備完整口徑與日期的月預算可比較；指標來源合法且有基準。 |
| 4 | Step 5 先顯示最多五校比較表，再給單校主題詳情；官方 PDF、來源錨點及跨校隔離可核對。 |
| 5 | 固定資料、靜態檢查／建置、真實 Azure／指標與實際瀏覽器結果分開留證。 |

## 外部資料備註

城市相對消費指標的數值與完整學生月預算意義不同。Numbeo 的官方條款禁止未經事先書面許可的自動擷取，官方 API 需金鑰與付費方案；若未提供適用授權，階段 3 可完成資料契約與 UI，但「真實城市指標已接通」必須維持未驗收。來源：[Numbeo Terms of Use](https://www.numbeo.com/common/terms_of_use.jsp)、[Price Index API](https://www.numbeo.com/api/price-index-api)。
