# Step 4 適配排名與 Step 5 學校詳情改版 Implementation Plan

> **Implementation status (2026-11-17):** Local implementation and fixed-data regression are complete. Original Drive materials, live Azure search, and a real user session remain unverified. Steps use checkbox (`- [ ]`) syntax for tracking. Do not stage, commit, merge, push, or start the backend.

**Goal:** Step 4 自動初排全部已選學校，先給使用者有來源的介紹卡片再選校；Step 5 提供單校詳情、後續交換校限制警示與限校問答。

**Architecture:** 保留 Step 2 清單與 Step 3 已確認摘要為候選和偏好的唯一入口。新增獨立的學校資料索引／事實快取、僅依本校條件的初排、session 探索工作與單校詳情；舊官方研究及推薦 API 保持相容。所有描述與分數回指版本化來源，交換校資格是獨立的後續警示層。

**Tech Stack:** FastAPI、Pydantic、SQLite、pypdf、既有 Azure／Foundry adapter、pytest；React、TypeScript、Vitest。匯率使用 ECB 與臺灣銀行官方資料，測試以固定回應替身執行。

**Spec:** [Step 4／5 設計規格](../specs/2026-11-17-step4-ranking-step5-school-details-design.md)。既有 Plan 03／04／05 的正式資格與舊 API 契約仍有效；本計畫只替換網站 Step 4／5 路徑。

**測試指令工作目錄：**下列 `.venv/bin/python -m pytest` 皆在 `backend/` 執行；`npm test`／`npm run build` 皆在 `frontend/` 執行。

## Global Constraints

- 依使用者授權逐項實作，並保留每項可檢視的測試結果。不執行 `git add`、commit、merge、push，也不由代理啟動 backend。
- Step 2 保留逐校勾選；Step 3 確認後，Step 4 從已儲存清單自動處理全部學校，內部每批至多 20 校。Drive、一般網頁和匯入文件都不能擴張候選範圍。
- Step 4 標題固定為「初步符合本校條件的適配排名」；前 10 名完整卡片，第 11 名起可展開介紹，全部排名可選一校進 Step 5。Step 4 不代表交換校已核准。
- 本校明確不符不進排名；本校未知另列補充路徑；行政程序是待辦。交換校後續不符保留當前 Step 4 名次，卡片與詳情都要顯著警示。
- 同校多方案只占一張卡，由初步符合且分數最高的方案決定名次；沒有可信學校對應就不自動合併。
- 排名只使用已確認偏好，0–5 整數權重存在 session；未知保守計 0，覆蓋率與明確不吻合分開。權重變更只重算，不重新搜尋。
- 學校介紹可用相關的一般網頁；每項須有原文片段、來源與日期。過期／衝突的費用或課程不計分；學長姐心得排除。描述性來源通過相關性檢查後自動採用，不逐頁核准。
- Drive 清單連結是「校方提供資料」入口，不是交換校官網；已誤分類的舊資料在讀取時隔離，且不能支援交換校資格。畫面使用實際來源名稱。
- 生活費跨幣別只用有日期的 ECB／臺銀參考匯率估「約」，費用期間、幣別或近期匯率無法確認時維持未知。
- 固定資料測試、靜態分析、建置與真實 Azure／瀏覽器驗收分開記錄；不得把 fixture 通過寫成即時資料品質已驗收。

## Review Focus

- 舊 session 已核准的 `drive.google.com` 頁在資格、排名與問答讀取時均不得再當交換校官網。Task 1 測試。
- 不同國家的同名學校、未辨識國家資料夾與學生心得不得被配給錯誤學校。Task 2 測試。
- LLM 回傳看似合理卻找不到原文、來源校區不符或資料年份不明時，不得形成可計分事實。Task 3 測試。
- 探索處理 21 所以上、其中一批失敗、使用者中途改 Step 2／3 或重複按開始時，不得丟失已完成資料或發布舊版正式排名。Task 7 測試。
- Step 5 問答不可讀入同一 session 的其他學校；交換校限制失敗也不得移除原 Step 4 名次。Task 8 測試。

---

### Task 1：隔離 Drive 誤分類並修正來源名稱

**Files:** Create `backend/src/exangent/domain/source_trust.py`; modify `backend/src/exangent/domain/models.py`, `backend/src/exangent/services/document_ingestion.py`, `backend/src/exangent/services/web_research.py`, `backend/src/exangent/adapters/store.py`, `backend/src/exangent/services/retrieval.py`, `frontend/src/api/client.ts`, `frontend/src/components/SchoolPicker.tsx`, `frontend/src/components/ResearchProgress.tsx`; test `backend/tests/test_document_ingestion.py`, `backend/tests/test_shared_sources.py`, `backend/tests/test_web_rag.py`, `frontend/tests/documents.test.tsx`.

**Interfaces:** `classify_candidate_link(url: str) -> Literal['material_portal','potential_host_page','unsupported']`；`Candidate.material_url` 新增可選欄位，`official_url` 保留舊資料相容。`potential_host_page` 仍須經校名／國家／網域相關性核對，不能僅因 PDF 有連結就自動宣稱官方。所有官方來源讀取入口共用 `is_usable_host_url(url: str) -> bool`，拒絕 Drive／Docs 入口；真實網頁標題由來源 metadata 或網址取得。

- [x] 先寫失敗測試：本校清單 PDF 的 207 個 URI annotation 均為 `drive.google.com`；新解析把這些放進 `material_url`、`official_url=None`；舊 session 的已核准 Drive 頁在 `get_candidate_eligibility_context`、偏好來源與問答檢索均不可用。
- [x] 執行 `.venv/bin/python -m pytest -q tests/test_document_ingestion.py tests/test_shared_sources.py tests/test_web_rag.py`，確認新增測試先失敗且失敗原因正確。
- [x] 加入來源分類與讀取時隔離；官方研究遇 Drive 連結改為搜尋真正的交換校來源，拒絕使用者再將 Drive 提案核准為官網；來源卡顯示「校方提供資料」或實際頁名，移除固定 `Official school page` 文案。
- [x] 重跑上述焦點測試與 `frontend` 的 `npm test -- --run tests/documents.test.tsx`；舊研究／推薦 API 契約測試仍通過。

### Task 2：建立所有國家資料夾的本機索引與匯入報告

**Files:** Create `backend/src/exangent/domain/school_identity.py`, `backend/src/exangent/services/school_import.py`, `backend/src/exangent/adapters/school_store.py`, `backend/src/exangent/cli/__init__.py`, `backend/src/exangent/cli/import_school_materials.py`, `backend/tests/test_school_import.py`; modify `backend/src/exangent/api/main.py` only for schema initialization if required；document command in `samples/README.md`.

**Interfaces:** `scan_material_root(root: Path, school_store: SchoolStore) -> ImportReport` 遞迴處理所有國家資料夾，建立 `SchoolMaterialIndex`（相對路徑、國家、學校別名、來源類型、SHA-256、頁數／頁碼、明示年份、狀態）。CLI：`backend/.venv/bin/python -m exangent.cli.import_school_materials --root <解壓資料根目錄> --report <本機 JSON 路徑>`。`SchoolStore` 與現有 `Store` 共用 SQLite 檔但以獨立模組管理學校資料；未配對、心得、損毀 PDF、符號連結越界均列報告。

- [x] 寫失敗測試：兩個以上國家、同名異國學校、中文／英文別名、UTT 不同年份 PDF、含姓名心得、年份不明、模糊名稱、損毀 PDF 與越界路徑；不得自動錯配，檔案修改時間不能冒充資料年份。
- [x] 執行 `.venv/bin/python -m pytest -q tests/test_school_import.py`，確認測試先失敗。
- [x] 實作全國家索引與保守對應；匯入只記錄 metadata，Step 4 才對已選學校讀取／擷取內容；提供可選的管理者別名對照重試，不要求事前手工整理所有學校。原始下載資料不複製進 Git。
- [x] 跑匯入焦點測試與不含個資的固定 PDF fixture，核對頁碼、hash、資料年份與匯入報告。
- [ ] 以提供的法國 Drive 資料夾原始 PDF 核對實際頁數與內容 hash；本次連線只能讀取文字，未能安全下載原始檔，因此不宣稱此項已驗收。

### Task 3：建立獨立的學校介紹事實流程

**Files:** Create `backend/src/exangent/domain/school_information.py`, `backend/src/exangent/services/school_information.py`, `backend/src/exangent/adapters/azure/school_extractor.py`, `backend/tests/test_school_information.py`; extend `backend/src/exangent/adapters/school_store.py` and reuse `backend/src/exangent/adapters/page_reader.py` 的安全讀取限制。

**Interfaces:** `SchoolSource` 保存來源類型／學校 ID／內容 hash／頁碼或 URL／資料日期；`SchoolFact` 保存 `field,value,excerpt,source_id,document_year,valid_period,status`。`extract_school_facts(school_id: str, source: SchoolSource) -> list[SchoolFact]` 以結構化輸出擷取並逐項核對原文與學校相關性；`get_intro_facts(school_id)` 只回可用事實與缺口。描述性 `general_web` 通過檢查即採用，不走舊的 session 逐頁核准；其資料永不傳入本校規則判斷。

- [x] 寫失敗測試：來源年份與頁碼保留、一般網頁可以描述生活、錯校／錯校區、原文不存在、模型臆造、過期與互相矛盾費用／課程、缺資料時空介紹、學生心得排除。
- [x] 跑 `.venv/bin/python -m pytest -q tests/test_school_information.py`，確認先失敗。
- [x] 實作來源相關性、擷取與事實狀態；來源文字只在 Task 2 已安全對應的已選學校或受控公開搜尋結果上處理，卡片介紹由可引用事實組成，不用無來源自由生成。
- [x] 重跑焦點測試；Azure 未設定或搜尋失敗時回明確缺口，不製造介紹。

### Task 4：新增本校條件初排與行政待辦判別

**Files:** Modify `backend/src/exangent/domain/eligibility.py`, `backend/src/exangent/domain/models.py`, `backend/src/exangent/services/advisor.py`, `backend/src/exangent/api/routes/documents.py`, `frontend/src/components/DocumentReview.tsx`, `frontend/src/api/client.ts`; create `backend/tests/test_home_screening.py`; extend `backend/tests/test_eligibility.py`, `backend/tests/test_advisor.py`, `frontend/tests/documents.test.tsx`.

**Interfaces:** `evaluate_home(confirmed_facts, candidate, home_rules, evidence_state) -> HomeScreeningResult` 重用既有規則比較與來源覆蓋邏輯，回 `met|unmet|unknown`、逐條檢查、補充問題、行政待辦及引用；不要求交換校網頁。系統先區分多校清單與本校公告，只讓可由公告引文支持的本校規則自動分類；未知分類不能偷偷視為符合，也不要求申請者逐條核對。

- [x] 寫失敗測試：本校 GPA／語言／年級明確失敗不上榜、可回答的缺事實連回 Step 3、未解析規則留未知、導師同意與繳件進待辦且不擋初排、舊版正式 `evaluate` 仍要求主辦校證據。後續補測多校清單與舊 session 的誤分類隔離。
- [x] 跑 `.venv/bin/python -m pytest -q tests/test_home_screening.py tests/test_eligibility.py`，確認新情境先失敗。
- [x] 實作共用規則運算的本校篩選，不複製另一套 GPA／CEFR 判斷；系統核對公告引文及可判斷欄位，清單規則不當全校條件，舊資料分類不明維持未知；只有缺個人事實才回 Step 3 補問。依使用者回饋移除 Step 2 逐條規則分類控制及每列重複的 Drive 資料連結。
- [x] 重跑焦點測試；檢查本校未知、明確不符與行政待辦在 API 資料中分開。

### Task 5：有日期的生活費與匯率估算

**Files:** Create `backend/src/exangent/adapters/exchange_rates.py`, `backend/src/exangent/domain/living_cost.py`, `backend/tests/test_living_cost.py`; extend `backend/src/exangent/adapters/school_store.py` 儲存報價版本；document source/method in `samples/README.md`.

**Interfaces:** `estimate_twd(cost: LivingCost, rates: ExchangeRateSnapshot, as_of: date) -> CostEstimate` 回原幣值、期間、約略 TWD、使用的 ECB／臺銀日期與 URL、未知原因。優先臺銀即期賣出；其他 ECB 有列示幣別經 EUR 交叉換算。每段報價以 7 個日曆日為近期上限；期間不同不自動換算。

- [x] 寫失敗測試：TWD 原幣、臺銀直接估算、ECB＋臺銀交叉、週末兩日期、缺幣別／期間／報價、過期 8 日、衝突或過期費用、分母為 0／非數字；未知結果不提供可計分的新臺幣金額（排名排除未知值由 Task 6 驗證）。
- [x] 跑 `.venv/bin/python -m pytest -q tests/test_living_cost.py`，確認測試先失敗。
- [x] 實作 Decimal 計算與官方來源解析／版本保存；實際取價優先機器可讀的 ECB 資料並檢查頁面日期，不依賴固定語系 HTML 的表格位置；臺銀保存明確牌告時間與即期賣出欄。文件標示估算與參考用途。
- [x] 用固定官方回應重跑焦點測試；不在單元測試發即時網路請求。
- [x] 在 Task 6 的偏好排名測試確認 unknown living-cost fact 不獲得預算分數。

### Task 6：方案合併、權重分數與快照純函式

**Files:** Create `backend/src/exangent/domain/exploration_ranking.py`, `backend/tests/test_exploration_ranking.py`; modify `backend/src/exangent/domain/ranking.py` 僅抽出可共用的偏好比對，保持舊 `rank_eligible` 的前五與正式資格契約。

**Interfaces:** `build_ranking_snapshot(home_results, facts_by_school, confirmed_preferences, source_versions, selection_version) -> ExplorationSnapshot`；`rerank(snapshot: ExplorationSnapshot, weights: dict[str,int]) -> ExplorationRanking`。每個偏好 ID 由已確認 `key+正規化 value` 穩定產生；預設權重 3、範圍 0–5。每方案加權分數與覆蓋率依設計規格計算，校級排名取最佳初步符合方案，返回前 10、完整列表、未知與本校不符分組。

- [x] 寫失敗測試：21+ 列完整排名、前 10 截取、同校多方案一張卡、同名異國不合併、0–5 滑桿重排、未知 0 分但覆蓋率較低、明確不吻合單獨顯示、所有權重 0、穩定同分、原正式前五行為不變。
- [x] 跑 `.venv/bin/python -m pytest -q tests/test_exploration_ranking.py tests/test_recommendations.py`，確認新增測試先失敗。
- [x] 實作純排名與版本校驗；不讓偏好改動資格狀態，不讓交換校後續警示進分數或改動本次原名次。
- [x] 重跑焦點測試；檢查同一快照只改權重不呼叫來源擷取。

### Task 7：session 探索工作、批次進度與新 API

**Files:** Create `backend/src/exangent/services/exploration.py`, `backend/src/exangent/api/routes/exploration.py`, `backend/tests/test_exploration_api.py`; extend `backend/src/exangent/adapters/school_store.py`, `backend/src/exangent/api/main.py`, `backend/src/exangent/adapters/store.py` 的 session 清理整合。

**Interfaces:** `POST /api/sessions/{id}/exploration` 無 `candidate_ids`，只從 `Store.get_reviewed_candidates(id)` 取清單；`GET /api/sessions/{id}/exploration/{job_id}` 回 `processed_schools,total_schools,batch_size,status,outcomes,gaps`；`GET /api/sessions/{id}/exploration/ranking` 回 `snapshot_id,provisional,top10,all,unknown,ineligible`；`PUT /api/sessions/{id}/exploration/weights` 收 `snapshot_id,expected_revision,weights` 並回新排名。批次上限固定 20，工作狀態與每校結果落 SQLite；同一版本重複開始回同一工作或快照。

- [x] 寫失敗測試：25／90 已選校自動分批，沒有第二次手動挑 20；總進度是去重學校數；中途暫時排名已包含全部本校初步符合學校、未研究項以未知計分；部分失敗保留其他結果；同時啟動冪等；Step 2／3 版本變動使舊工作 stale；滑桿只重算；刪除／到期隔離另一 session。
- [x] 跑 `.venv/bin/python -m pytest -q tests/test_exploration_api.py`，確認先失敗。
- [x] 實作快照識別、逐批持久化與背景排程；每批只補 Step 4 所需基本事實，來源錯誤寫缺口，避免全域失敗；權重以本次 session 儲存並檢查 revision。
- [x] 重跑焦點測試與舊 `tests/test_web_rag.py`、`tests/test_recommendations.py`，確認舊 API 相容且 Drive 隔離仍生效。

### Task 8：單校詳情、交換校警示及限校問答

**Files:** Create `backend/src/exangent/services/school_detail.py`, `backend/src/exangent/services/school_answering.py`, `backend/tests/test_school_detail.py`; extend `backend/src/exangent/api/routes/exploration.py`, `backend/src/exangent/services/answering.py` 的可共用引用驗證，並按需沿用 `backend/src/exangent/services/retrieval.py` 的候選範圍過濾。

**Interfaces:** `POST /api/sessions/{id}/exploration/schools/{school_id}/research` 冪等啟動深入研究；`GET /api/sessions/{id}/exploration/schools/{school_id}` 回各方案、課程、住宿、生活費、交通、逐項來源、研究進度及 `host_status`；`POST /api/sessions/{id}/exploration/schools/{school_id}/questions` 只用該校的本校列、匯入事實與相關來源。可信交換校官方限制查證結果另存 `host_status` 警示，不覆寫 Task 6 排名快照。

- [x] 寫失敗測試：未選學校 404、相似名稱異校隔離、無資料回答「證據不足」、引用不支持回答時拒絕、交換校官方限制明確不符但原名次不變、待核對一般網頁不得宣告交換校不符。
- [x] 跑 `.venv/bin/python -m pytest -q tests/test_school_detail.py`，確認先失敗。
- [x] 實作單校來源集合與引用驗證；原始匯入 PDF 若提供查看入口，必須限於索引根目錄及本 session 已選來源，頁碼導向原檔；來源檔缺失仍保留片段與缺口標示。詳情提供有來源頁碼與缺口；未新增原始 PDF 檢視入口。
- [x] 重跑焦點測試與現有問答／檢索測試，檢查其他學校資料不出現在回答或引用中。

### Task 9：Step 4 排名、介紹卡片與滑桿

**Files:** Create `frontend/src/components/ExplorationRanking.tsx`, `frontend/tests/exploration-ranking.test.tsx`; modify `frontend/src/api/client.ts`, `frontend/src/App.tsx`, `frontend/src/workflow.ts`, `frontend/src/style.css`; update affected `frontend/tests/workflow.test.ts`, `frontend/tests/App.test.tsx`, `frontend/tests/research.test.tsx`, `frontend/tests/recommendations.test.tsx`.

**Interfaces:** 現有內部 `research` 步驟改呈現 Step 4「初步符合本校條件的適配排名」，不再用 `ResearchProgress` 的二次多選與 20 校提示；進 Step 4 時呼叫 Task 7 新 API。前 10 卡片、完整排名可展開簡介並可點選、來源連結、0–5 整數滑桿、資料覆蓋率／未知／不吻合、行政待辦、暫時排名與失敗缺口按新契約呈現。

- [x] 寫失敗互動測試：Step 3 確認後自動探索、前 10／完整排名、任一列展開與進 Step 5、滑桿以鍵盤調整且顯示數值、權重保存後重新載入、進度／部分失敗、本校未知補充連結、來源年份與頁碼、交換校不符警示。
- [x] 在 `frontend/` 執行 `npm test -- --run tests/exploration-ranking.test.tsx tests/workflow.test.ts`，確認先失敗。
- [x] 實作 client 型別、狀態導航與響應式卡片；進度未完不鎖住 Step 4，排名未完成明標「暫時」。第 11 名後展開相同類型簡介，缺欄位用未知文案。
- [x] 重跑焦點測試及 `npm run build`；固定資料測試通過；375px 瀏覽器視窗量得 document/body 寬度與 viewport 相同，range 滑桿鍵盤增值、學校介紹展開正常。

### Task 10：Step 5 單校詳情與限校問答介面

**Files:** Create `frontend/src/components/SchoolDetail.tsx`, `frontend/tests/school-detail.test.tsx`; modify `frontend/src/App.tsx`, `frontend/src/workflow.ts`, `frontend/src/api/client.ts`, `frontend/src/style.css`; update `frontend/tests/chat.test.tsx`, `frontend/tests/session.test.tsx` if navigation/storage assertions change.

**Interfaces:** 現有內部 `results` 步驟改呈現 Step 5；Step 4 點選的 `school_id` 以本分頁 sessionStorage 保存供重載返回，後端仍驗證該校在本 session 已選集合。Step 5 顯示方案／課程／住宿／生活費／交通和來源；問答呼叫 Task 8 的限校端點，交換校狀態顯著呈現。

- [x] 寫失敗測試：Step 4 選校後解鎖 Step 5、重載恢復、切換學校不混用前校資料、限制不符警示與禁用「可申請」、問答只送 school ID、無來源或部分失敗畫面、手機與鍵盤操作。
- [x] 在 `frontend/` 跑 `npm test -- --run tests/school-detail.test.tsx tests/session.test.tsx`，確認先失敗。
- [x] 實作詳情、來源引用與問答；刪除 session 時清除所選校與權重的前端殘留，逾期或資料改版導回 Step 4。
- [x] 重跑焦點測試與 `npm run build`；以固定 API 回應檢查窄螢幕與鍵盤焦點順序。

### Task 11：固定資料驗收、文件與相容回歸

**Files:** Extend `backend/tests/test_exploration_api.py`, `backend/tests/test_school_import.py`, `frontend/tests/exploration-ranking.test.tsx`, `frontend/tests/school-detail.test.tsx`; update `README.md`, `docs/superpowers/README.md`, `samples/README.md`; add `docs/acceptance/YYYY-MM-DD-step4-step5-fixtures.md` at actual implementation date.

**Interfaces:** 固定資料集由兩份本校 PDF、超過 20 所已選校、法國資料夾樣本及至少另一國分類樣本組成；記錄 fixture 來源 hash／年份／頁碼及省略的私人原檔。真實 Azure 搜尋、公開網頁品質與真實前後端流程另列待驗收，不能由固定資料測試推論成功。

- [x] 加入端到端固定資料測試，斷言 207 個清單連結均不變交換校官網、全國家索引、>20 自動分批、前 10／完整排名、合併方案、滑桿重排、無資料不造文、未知補充、後續限制警示保留名次。
- [x] 分別在 `backend/` 跑 `.venv/bin/python -m pytest -q` 與 `.venv/bin/ruff check src tests`；在 `frontend/` 跑 `npm test` 與 `npm run build`。如有既有失敗，先記錄基準與新增失敗，不把「測試有執行」寫成「全部通過」。
- [x] 執行 `git diff --check`，檢查 API 契約、手機／鍵盤／部分失敗的固定資料畫面，更新 README 的現況與本計畫狀態；不啟動 backend，不做即時 Azure 呼叫。
- [x] 在驗收紀錄分開寫「固定資料／建置結果」、「真實 Azure／資料品質未驗收」及後續需人工執行的前後端流程；維持舊官方研究、推薦與問答 API 的契約回歸。

## 執行順序與交付

先完成 Task 1 的來源隔離，再做 Task 2–3 資料底座、Task 4–6 純判斷、Task 7–8 API，最後 Task 9–11 介面與驗收。各 Task 僅在自己的依賴已存在時開始；每個 Task 以焦點測試證明可獨立審查。真實 Azure／資料品質驗收仍須與固定資料測試分開記錄。
