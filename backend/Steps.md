# Step 1–5 後端程式追蹤指南

這份文件依畫面上的五個步驟，說明使用者操作後，後端從哪個 API 進來、如何處理，以及資料存在哪裡。步驟名稱以 [`frontend/src/App.tsx`](../frontend/src/App.tsx#L34) 為準。

## 先認識共同入口

啟動點是 [`api/main.py`](src/exangent/api/main.py#L68)：建立 FastAPI `app` 並註冊各個 `routes/`。讀一筆請求時，依序看：

```text
前端操作 → frontend/src/api/client.ts → api/routes/ → services/
                                                    ├→ domain/：判斷規則
                                                    └→ adapters/：外部服務與資料庫
```

網址由路由的 `APIRouter(prefix=...)` 加上函式前的 `@router.get/post/put/...(...)` 組成。以 Step 3 為例，[`advisor.py`](src/exangent/api/routes/advisor.py#L27) 的前綴是 `/api/sessions/{session_id}/advisor`，[`@router.post("/turns")`](src/exangent/api/routes/advisor.py#L92) 合起來就是 `POST /api/sessions/{session_id}/advisor/turns`。`{session_id}` 是目前工作階段的 ID。

前端先透過 [`client.ts:ensureSession`](../frontend/src/api/client.ts#L813) 取得工作階段 ID：同一分頁若已有 ID 就沿用，否則呼叫 `POST /api/sessions` 建立。入口在 [`routes/sessions.py:create_session`](src/exangent/api/routes/sessions.py#L18)，資料由 [`Store.create_session`](src/exangent/adapters/store.py#L326) 保存。後端在 [`api/main.py:lifespan`](src/exangent/api/main.py#L34) 初始化本機 SQLite store。

| 畫面步驟 | 主要後端入口 | 主要結果 |
| --- | --- | --- |
| Step 1 上傳資料 | `routes/documents.py` | PDF、分析結果、文件種類與候選列草稿 |
| Step 2 選擇學校 | `routes/documents.py` | 人工確認的學校列與規則 |
| Step 3 申請訪談 | `routes/advisor.py` | 申請事實、偏好草稿與已確認摘要 |
| Step 4 學校比較 | `routes/exploration.py` | 探索工作、公開資料、排名與最多五校選擇 |
| Step 5 深入探索 | `routes/exploration.py` | 逐校研究、比較、單校詳情與對話 |

## Step 1：上傳資料

**使用者操作：**上傳交換校／名額清單或其他相關 PDF。前端送出點是 [`DocumentReview.tsx`](../frontend/src/components/DocumentReview.tsx#L265) 與 [`client.ts:uploadDocument`](../frontend/src/api/client.ts#L959)。

1. `POST /api/sessions/{session_id}/documents` 進入 [`routes/documents.py:upload_document`](src/exangent/api/routes/documents.py#L190)。
2. [`document_ingestion.py:validate_pdf`](src/exangent/services/document_ingestion.py#L59) 檢查檔名、PDF 結構、大小與頁數；[`Store.add_document`](src/exangent/adapters/store.py#L340) 保存原檔與文件紀錄。
3. 若啟用且設定好 Azure，路由呼叫 [`document_intelligence.py:analyze_pdf`](src/exangent/adapters/azure/document_intelligence.py#L268) 取得文字、表格與頁碼。接著 [`document_classification.py:classify_document`](src/exangent/domain/document_classification.py#L60) 依檔名、擷取文字與表格，判斷 `school_catalog`（學校清單）、`home_rules`（本校規則）、`school_material`（學校資料）或 `other`。
4. [`document_ingestion.py:normalize_candidates`](src/exangent/services/document_ingestion.py#L495) 將可辨識的清單表格轉成待審核學校列；路由透過 [`Store.save_candidates`](src/exangent/adapters/store.py#L1216) 和 [`Store.set_document_analysis`](src/exangent/adapters/store.py#L1229) 保存分析與分類結果，回傳給前端檢視。

分類是**待確認的判斷**，不是只靠副檔名。使用者可透過 [`PUT .../classification`](src/exangent/api/routes/documents.py#L468) 更正種類；需要時用 [`POST .../reprocess`](src/exangent/api/routes/documents.py#L487) 依指定種類重整候選列。若沒有啟用 Azure 分析，上傳可保存 PDF，但不會憑空產生已分析的學校列。

## Step 2：選擇學校

**使用者操作：**核對 Step 1 擷取的學校列、頁碼與條件，勾選要保留的學校。前端送出點是 [`DocumentReview.tsx`](../frontend/src/components/DocumentReview.tsx#L329) 與 [`client.ts:reviewDocument`](../frontend/src/api/client.ts#L997)。

1. `GET /api/sessions/{session_id}/documents` 由 [`routes/documents.py:list_documents`](src/exangent/api/routes/documents.py#L435) 讀取文件與候選列。
2. `PUT /api/sessions/{session_id}/documents/{document_id}/review` 進入 [`review_document`](src/exangent/api/routes/documents.py#L561)。它只接受該 PDF 原本擷取出的候選 ID，檢查已確認學校的名稱與來源頁碼，並核對條件所引用的 PDF 文字。
3. [`Store.save_document_review`](src/exangent/adapters/store.py#L1275) 保存使用者修正、確認狀態和本校規則；後續流程從 [`Store.get_reviewed_candidates`](src/exangent/adapters/store.py#L1357) 讀取已確認的學校。

這一步是**審核與選取上傳 PDF 中的學校**。若上傳的是學校資料 PDF，還可透過 [`PUT .../school-links`](src/exangent/api/routes/documents.py#L447) 對應到已確認學校。

## Step 3：申請訪談

Step 3 有兩條資料路徑：**表單中的申請事實**與**對話中的選校偏好**。兩者最後都要由使用者確認摘要。

### 申請事實表單

1. 前端 [`AdvisorFactsForm.tsx`](../frontend/src/components/AdvisorFactsForm.tsx) 送出 `PATCH /api/sessions/{session_id}/advisor/facts`；入口是 [`routes/advisor.py:patch_facts`](src/exangent/api/routes/advisor.py#L120)。語言檢定預覽另走 [`POST .../language-preview`](src/exangent/api/routes/advisor.py#L36)，由 [`domain/language_scores.py`](src/exangent/domain/language_scores.py) 驗證與對照。
2. [`AdvisorService.patch_facts`](src/exangent/services/advisor.py#L823) 呼叫 [`advisor_form.py:merge_form_changes`](src/exangent/services/advisor_form.py#L70) 合併並檢查資料，透過 [`Store.save_advisor_state`](src/exangent/adapters/store.py#L974) 保存草稿與版本。

### 偏好對話：從送出一則訊息開始追

```text
AdvisorInterview.submitAnswer → App.sendTurn → client.submitAdvisorTurn
→ routes/advisor.py:submit_turn → AdvisorService.turn
→ AzureLanguageAnalyzer.analyze → FoundryAdvisorAgent.next_turn
→ 驗證偏好依據 → Store.save_advisor_turn → 回傳新的訪談狀態
```

1. 前端 [`AdvisorInterview.tsx:submitAnswer`](../frontend/src/components/AdvisorInterview.tsx#L81) 將輸入整理為 `{ answer: ... }`，由 [`App.tsx:sendTurn`](../frontend/src/App.tsx#L256) 呼叫 [`client.ts:submitAdvisorTurn`](../frontend/src/api/client.ts#L896)。
2. `POST /api/sessions/{session_id}/advisor/turns` 進入 [`routes/advisor.py:submit_turn`](src/exangent/api/routes/advisor.py#L92)，再交給 [`AdvisorService.turn`](src/exangent/services/advisor.py#L91)。
3. [`AzureLanguageAnalyzer.analyze`](src/exangent/adapters/azure/language.py#L88) 先遮蔽個人資訊，再從遮蔽後文字擷取有用實體；遮蔽失敗時，路由不會將回答送給 Foundry Agent。
4. [`FoundryAdvisorAgent.next_turn`](src/exangent/adapters/azure/foundry_agent.py#L390) 依遮蔽後的對話提出結構化偏好與下一題。服務層在 [`_validated_factors`](src/exangent/services/advisor.py#L1771) 檢查每項偏好是否有本輪回答的文字依據；不明確的片段留在待釐清項目。
5. [`_persist_turn`](src/exangent/services/advisor.py#L1873) 呼叫 [`Store.save_advisor_turn`](src/exangent/adapters/store.py#L1161)，將本輪紀錄與新訪談狀態一起寫入 SQLite。回應中的對話紀錄使用遮蔽後的回答；原始回答留在本機資料庫紀錄中。

若使用語音輸入，後端 [`routes/speech.py`](src/exangent/api/routes/speech.py#L22) 只負責取得短效 Azure Speech 權杖；瀏覽器轉寫、編輯後，仍走上面的 `POST .../advisor/turns`。

### 確認後才供 Step 4 使用

按「確認目前資料，前往 Step 4」時，`PUT /api/sessions/{session_id}/advisor/summary` 進入 [`routes/advisor.py:confirm_summary`](src/exangent/api/routes/advisor.py#L106)。[`AdvisorService.confirm_summary`](src/exangent/services/advisor.py#L963) 檢查草稿版本、待釐清偏好及必要資料，再保存 `confirmed_facts`、`confirmed_preferences`。後續比較使用這份**已確認**資料；修改後需要重新確認。

## Step 4：學校比較

**使用者操作：**進入比較頁，等待探索結果，查看排名或調整權重，再選最多五校。前端主要呼叫在 [`ExplorationRanking.tsx`](../frontend/src/components/ExplorationRanking.tsx) 與 [`client.ts:startExploration`](../frontend/src/api/client.ts#L1045)。

1. `POST /api/sessions/{session_id}/exploration` 進入 [`routes/exploration.py:start_exploration`](src/exangent/api/routes/exploration.py#L122)。[`ExplorationService.start`](src/exangent/services/exploration.py#L532) 讀 Step 2 已確認清單與 Step 3 已確認摘要，檢查版本、初判本校條件，建立探索工作與初始排名快照。
2. 路由安排背景執行 [`ExplorationService.run_job`](src/exangent/services/exploration.py#L640)。流程依偏好規劃研究題目，讀取公開來源與學校資料，建立有來源的事實與摘要，並更新排名；相關程式在 [`services/preference_research.py`](src/exangent/services/preference_research.py)、[`services/school_information.py`](src/exangent/services/school_information.py)、[`services/preference_estimate.py`](src/exangent/services/preference_estimate.py)、[`services/school_summary.py`](src/exangent/services/school_summary.py) 與 [`domain/exploration_ranking.py`](src/exangent/domain/exploration_ranking.py)。外部搜尋與模型呼叫在 [`adapters/azure/`](src/exangent/adapters/azure/)；工作、進度、事實及快照由 [`SchoolStore`](src/exangent/adapters/school_store.py) 保存。
3. 前端用 `GET .../exploration/{job_id}` 讀 [`get_exploration_progress`](src/exangent/api/routes/exploration.py#L235)，用 `GET .../exploration/ranking` 讀 [`get_exploration_ranking`](src/exangent/api/routes/exploration.py#L161)。調整偏好權重走 [`PUT .../weights`](src/exangent/api/routes/exploration.py#L174)。
4. 勾選學校後，`PUT .../exploration/selection` 進入 [`save_school_selection`](src/exangent/api/routes/exploration.py#L202)，由 [`SchoolDetailService.save_selection`](src/exangent/services/school_detail.py#L394) 保存最多五校的選擇，供 Step 5 使用。

**讀結果時注意：**清單 PDF 條件初判、可核對的公開資料，以及 AI 偏好估計是不同來源；排名中有缺口或推估時，應連同來源與不確定性一起看。另有 [`POST .../recommendations`](src/exangent/api/routes/recommendations.py#L433) 的資格／推薦 API；它不是 Step 4 畫面的主要探索工作入口。

## Step 5：深入探索

**使用者操作：**查看 Step 4 選定學校的深入研究、比較表、單校資料，或在單校對話中提問。前端主要在 [`SchoolDetail.tsx`](../frontend/src/components/SchoolDetail.tsx)。

1. `POST /api/sessions/{session_id}/exploration/research-batch` 進入 [`routes/exploration.py:start_school_research_batch`](src/exangent/api/routes/exploration.py#L212)；[`SchoolDetailService.start_batch`](src/exangent/services/school_detail.py#L408) 建立逐校工作，背景執行 [`run_batch`](src/exangent/services/school_detail.py#L430)／[`run_research`](src/exangent/services/school_detail.py#L437)。單校重啟研究可看 [`POST .../schools/{school_id}/research`](src/exangent/api/routes/exploration.py#L249)。
2. [`deep_school_research.py`](src/exangent/services/deep_school_research.py) 協調課程、住宿、生活費、交通等主題；[`school_information.py`](src/exangent/services/school_information.py) 核對來源並擷取事實，結果由 [`SchoolStore`](src/exangent/adapters/school_store.py) 保存。
3. `GET .../exploration/comparison` 走 [`SchoolDetailService.get_comparison`](src/exangent/services/school_detail.py#L275)；`GET .../exploration/schools/{school_id}` 走 [`get_detail`](src/exangent/services/school_detail.py#L111)，取得單校資料、研究狀態與引用來源。
4. 在單校對話送出訊息，`POST .../exploration/schools/{school_id}/messages` 進入 [`routes/exploration.py:send_school_message`](src/exangent/api/routes/exploration.py#L303) 與 [`SchoolAnsweringService.message`](src/exangent/services/school_answering.py#L318)；讀取對話走同一路徑的 `GET`。問答會依該校可用證據回應；缺證據時會標示不足或補查公開來源。

## 找不到處理程式時

1. 在瀏覽器 Network 看 **HTTP 方法與網址**，先不要只看畫面上的 Step 編號。
2. 從 [`api/main.py`](src/exangent/api/main.py#L68) 找已註冊 router，再用 `APIRouter(prefix=...)` 與 `@router...` 找到入口函式。
3. 順著入口函式呼叫的 service 往下讀；若要追外部 API，看 `adapters/azure/`；若要追 SQLite 寫入，看 [`store.py`](src/exangent/adapters/store.py) 或 [`school_store.py`](src/exangent/adapters/school_store.py)。

也可在 `backend/` 執行 `rg -n '要找的網址片段或函式名稱' src/exangent`。API 檔案導覽另見 [`api/README.md`](src/exangent/api/README.md)。
