# Exchangent：交換學校推薦與證據問答

Exchangent 協助交換申請者整理個人資料、核對母校 PDF 的合作校列，先依母校規則與已確認偏好瀏覽初步排名，再查看單校資料及主辦校條件來源。它不是錄取判定，也不提供即時名額保證。

## 目前狀態

目前本機介面已串接 PDF 上傳、逐校勾選與 Step 3 申請事實確認。同一入口接收甄選簡章、學校清單、學校資料或其他 PDF，每份可檢查及修正分類；只有有校名、國家與頁碼的清單表格列會進入 Step 2。簡章資格條款保留原文與頁碼，未能安全結構化的條款保持待核對，行政待辦另列。已上傳文件可重新解析；有保存 layout 時不重新呼叫 Azure，唯一匹配的已確認選校保留。已連到特定學校的上傳資料可按頁供該校檢索，向量服務不可用時使用同校文字檢索。

Step 4 自動簡介 Step 2 已選學校，每批最多 20 所、同時研究最多 2 所；即時面板顯示目前學校、階段、已處理校數、目前保存與本輪新取得的公開來源數。系統依 Step 3 已確認偏好規劃研究題目，重用已保存來源後再搜尋；沒有提及的題目不列為必查。對已確認的學校清單 `116exchangeschoollist-1022.pdf`，以逐列語言、科系及學位條件對照 Step 3 事實，顯示「依學校清單 PDF 初判」與待查條件；其他本校公告及姊妹校限制分開提醒。若沒有該清單，沿用既有本校條件初篩。LLM 以本次已選學校、搜尋摘錄及一般知識對每項已確認偏好作同批估計，後端再依 0–5 權重計算預估名次；生活費偏好可估含住宿的每月區間，缺完整來源時標明推估與不確定性。未知偏好使用中立值並另顯示估計涵蓋率；全部未知時不給名次。卡片可展開完整事實和探索紀錄。部分研究可在同版本下重試，保留已核對結果。使用者可勾選最多 5 所進入 Step 5，已啟動研究的名額不能改選成第六所。

Step 5 頁首先比較最多五校的資格、課程、住宿、完整月費、部分價格、城市相對指標、交通與支援，再對選校批次啟動獨立的課程、方案、住宿、生活費、交通與學生支援查詢，同時最多 2 所；可切換學校閱讀更新。可安全讀取的官方 PDF 依頁碼引用，掃描版可由 Document Intelligence 辨識。完整來源按主題集中在正文後方，正文編號連回來源與原文。部分生活費數字（如不含房租）會照實列出原因，不當成完整月費或參與預算排序；來源總額互相矛盾時也不比較。「缺本校甄選公告」集中在頁首，指申請者所屬大學的交換申請簡章。每校 Agent 對話保留本次工作階段、該校及資料版本內的歷史，接續追問仍重新核對該校證據。既有官方研究與推薦 API 保留供舊流程相容。

學校介紹索引、事實、城市預算、偏好估計與摘要快取使用本機 SQLite。管理者可匯入從 Drive 下載並解壓的國家／學校資料夾；索引不會擴大候選範圍，無法確認對應的檔案不會自動配校。缺少匯入資料時，探索流程可補查公開網頁；網頁事實仍保留來源、摘錄與日期。Step 4 的偏好預估會區分網頁依據、一般知識與混合推論；不完整的部分價格不當成整月費用，若模型能合理估計則另列含住宿的月費區間與不確定性。Step 5 的單校正式資料比較仍以可核對來源為準。

Step 3 的 GPA、語言檢定與出發西元年份由表格明確儲存；偏好對話不會寫入申請事實。Step 4 的 PDF 初判保留逐項條件、頁碼與不確定性；導師同意、繳件等行政事項列為待辦。真實 Azure 搜尋、LLM 偏好估計與摘要品質、已選城市資料覆蓋及學校資料品質尚須依[本次改版驗收紀錄](docs/acceptance/2026-11-17-document-step4-cost-step5-comparison.md)與[新版 Step 4 設計](docs/superpowers/specs/2026-11-18-step4-practical-estimates-and-school-list-fit-design.md)另行驗收。

2026-11-16 對舊版自由自介流程曾用不含個資的合成文字呼叫真實 Azure Language 與 Foundry Agent；Agent 當次只擷取部分欄位，未達多欄擷取的完整驗收。新版表格與偏好對話已通過本機後端測試、前端測試和建置；Step 4／5 另以隔離固定資料完成 Chromium 前後端互動檢查。真實 Azure Agent、公開來源資料品質及使用者原本頁籤的完整流程仍待驗收。較早的 [2026-11-15 預檢記錄](docs/acceptance/2026-11-15-live-azure.md) 僅描述當時未設定 Azure 的狀態，後續完整驗收仍依 [Plan 05 Task 5](docs/superpowers/plans/2026-11-03-05-ui-demo.md) 執行。

## 本機需求與啟動

需要 Python 3.12–3.14、Node.js 20.19 以上（20.x）或 22.12 以上，以及 npm。首次設定時在專案根目錄建立 `.env`；預設不會呼叫 Azure：

```bash
cd /path/to/Exangent
cp .env.example .env
```

**終端機 A：後端 API**

```bash
cd /path/to/Exangent/backend
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[azure,dev]'
.venv/bin/uvicorn exangent.api.main:app --host 127.0.0.1 --port 8000 --reload
```

**終端機 B：前端**

```bash
cd /path/to/Exangent/frontend
npm ci
npm run dev
```

開啟 <http://127.0.0.1:5173/>。Vite 將同源 `/api` 請求代理至 `127.0.0.1:8000`，所以瀏覽器不需要跨來源設定。後端 API 為 <http://127.0.0.1:8000/api/health>。
目前若已用未加 `--reload` 的指令啟動後端，程式碼變更後須先停止並重新執行上述指令；只重新整理瀏覽器不會更新執行中的後端。

測試與正式建置指令：

```bash
cd /path/to/Exangent/backend
.venv/bin/python -m pytest -q
.venv/bin/ruff check src tests
```

```bash
cd /path/to/Exangent/frontend
npm test
npm run build
```

本機資料存於專案 `.local/exangent.sqlite` 和 `.local/uploads/`。每個瀏覽器分頁在 `sessionStorage` 保存自己的 session ID；關閉分頁只會忘記該 ID，不會立即刪除伺服器資料。使用頁首「刪除本次資料」可刪除並重設目前分頁的工作階段。

## Azure 設定

設定值放在專案根目錄 `.env`，範例欄位見 [`.env.example`](.env.example)。端點請從各資源或 Foundry 專案入口複製，不要把金鑰寫入程式碼或提交 `.env`。

| 環境變數 | 填入內容 |
| --- | --- |
| `AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT` | Document Intelligence 資源的 base endpoint（例如 `https://<resource>.cognitiveservices.azure.com/`）；adapter 呼叫 `prebuilt-layout`。 |
| `AZURE_DOCUMENT_INTELLIGENCE_KEY` | 該資源的 Key。 |
| `AZURE_LANGUAGE_ENDPOINT` | Language 資源的 endpoint（通常為 `https://<resource>.cognitiveservices.azure.com/`；以 Portal 顯示值為準）。 |
| `AZURE_LANGUAGE_KEY` | 該資源的 Key；目前 adapter 使用 Text PII、NER 和可選的 extractive summary。[Azure 文件已將 summarization 列入需規劃遷移的 retiring Language 功能](https://learn.microsoft.com/en-us/azure/foundry/how-to/develop/sdk-overview)，真實展示前請確認替代服務與可用性。 |
| `AZURE_OPENAI_ENDPOINT` | Azure OpenAI 資源 base endpoint（例如 `https://<resource>.openai.azure.com/`），不要填部署 URL。 |
| `AZURE_OPENAI_KEY` | 該資源的 Key。 |
| `AZURE_CHAT_DEPLOYMENT` | Azure OpenAI 資源中已建立且支援本專案所需 chat、工具呼叫／結構化輸出的部署名稱；不是基礎模型名稱。 |
| `AZURE_EMBEDDING_DEPLOYMENT` | 已建立的 embedding 部署名稱。 |
| `AZURE_FOUNDRY_CHAT_MODEL` | 可選的 Foundry 連線模型識別名稱，格式為 `<connection-name>/<model-name>`。設定後供 Foundry Agent 和 Web Search 使用；未設定時沿用 `AZURE_CHAT_DEPLOYMENT`。 |
| `AZURE_FOUNDRY_PROJECT_ENDPOINT` | Foundry **專案** endpoint，格式為 `https://<resource>.services.ai.azure.com/api/projects/<project>`；請以 Portal 提供的值為準，不要只填資源根 endpoint。 |
| `AZURE_ENABLED` | 預設 `0`。只有確認服務、權限、資料處理條款及費用後，才改為 `true`。 |

Foundry Agent 和 Foundry Web Search 使用 Azure Identity 的 `DefaultAzureCredential`，不是 `.env` 金鑰欄位；本機可先以 `az login` 登入，並確認帳號有該 Foundry 專案所需權限。裝好 Python 環境後，若未啟用 Azure，Agent、文件解析、向量生成或問答會回報服務未啟用；有效 PDF 仍可本機保存及人工核對。

`/api/health` 只回報設定欄位是否有值，以及 `verification_status: not_performed`。它不會連線 Azure、確認部署功能或驗證額度；欄位齊全不等於服務可用。模型名稱、API 版本、區域、配額及服務權限須在實際使用前逐項確認。請勿為了讓展示通過而自動建立 Azure 資源或付費部署。

## 資料流、費用與保留期限

- Step 3 表格先填主修、學位與預計出發西元年份；GPA、語言檢定、語言級別及國籍可留空，按「儲存申請資料」才更新草稿。下方 Agent 對話只整理排名偏好，可按類別修改或移除；使用者可隨時確認目前資料並前往 Step 4。就讀學校、出發時年級與完整交換學期不作為一般必填項；已核對的本校資格規則若需要更多個人事實，Step 4 會提供回 Step 3 補充的路徑。`departure_year` 與年級 `year`、完整學期 `term` 分開保存，舊 session 的年級不會轉成西元年份。舊 session 未完成題目與待重試回答會依模式安全處理。
- 表格資料由後端直接保存，不經 Azure Language 或 Foundry Agent。對話回答原文仍會送至 Azure Language 執行 PII 遮蔽與 NER；處理後文字送至 Foundry Agent 整理偏好。姓名、電話、證件號碼與聯絡方式等直接識別資訊會遮蔽，但 PII 偵測可能漏掉個資；若在對話中輸入 GPA 或考試分數，文字仍可能傳送給 Agent，卻不會寫入表格事實。展示時使用假姓名、假電話和假成績。
- 啟用 PDF 分析時，PDF 內容會送至 Document Intelligence。PDF 片段與公開頁面片段的 embedding 會送至 Azure OpenAI；向量和工作階段資料保存在本機 SQLite。
- Step 4 的偏好研究查詢由去識別化的已確認偏好規劃，再以已選學校公開名稱與已核對地點組成；不把表格成績、上傳 PDF 全文或私人申請事實送入公開搜尋。關鍵字可能反映使用者偏好原意，請避免在偏好原文輸入私人資料；自動遮蔽仍可能漏掉敏感內容。Foundry Web Search 使用 Grounding with Bing，會依 Microsoft 文件所述產生額外費用，且傳送資料適用其獨立條款與隱私聲明；資料會流至 Azure 合規及地理邊界之外。啟用前先閱讀 [Web Search 費用與資料邊界](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/web-search) 和 [Web grounding 概覽](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/web-overview)，確認可用額度及資料政策。
- 後端將私有對話、摘要、PDF、候選校、來源核准、研究工作及私有 PDF 向量保存在本機。手動刪除或到期清理會移除這些資料及 PDF 檔；共用的公開官網版本和向量保留供之後工作階段重用。Azure 服務本身的資料處理與保留仍依各服務條款，不能由本機刪除 API 代替。
- 工作階段自建立起 24 小時到期。後端啟動時先清理一次，運作中每 60 秒再掃描；後端停機期間不會執行背景工作，重啟時會先清除已到期資料。建立 session 的 API 會回傳 `expires_at`。

## 常見狀況

| 現象或訊息 | 檢查方式 |
| --- | --- |
| 「無法連線到本機 Exchangent API，請確認後端服務已啟動。」 | 確認終端機 A 正常運行，並以 `http://127.0.0.1:8000/api/health` 檢查 API 程序。 |
| 健康檢查顯示 `configuration_status: incomplete` | 查看回應的 `missing` 欄位名稱並修正根目錄 `.env`。健康檢查不會回傳 Key。 |
| `Azure services are disabled. Set AZURE_ENABLED=true ...` | 預設是刻意停用。確認額度、資料邊界與設定後才啟用；不要在未知額度下測試付費服務。 |
| `Missing Foundry Agent settings`、`Missing Azure OpenAI ... settings` 或 `Missing Foundry Web Search settings` | 補齊錯誤訊息列出的 endpoint／deployment；Foundry 還需可用的 Azure Identity 與專案權限。 |
| `Install the backend azure extra ...` | 在 `backend/` 重新執行 `.venv/bin/python -m pip install -e '.[azure,dev]'`。 |
| PDF 顯示解析失敗或人工核對狀態 | 檢查 PDF 格式及 Azure Document Intelligence 設定；原檔仍留在本機工作階段，可人工檢視或稍後重試。 |
| 「本次工作階段已不存在或已逾期」 | 到期資料已清除；重新載入頁面建立新的分頁工作階段。 |
| Step 4 顯示資料不足，或 Step 5 問答顯示「證據不足」 | 已確認學校清單的條件會先與 Step 3 事實逐校初判；沒有可解析條件時標示待查。偏好預估失敗時保留已找到的學校資料，沒有已確認偏好時顯示無分數清單。缺個人資格事實時，可返回 Step 3 補充。Step 5 單校問答沒有可核對來源時維持未知。 |

多數文件、研究和問答業務錯誤會使用 HTTP 狀態與 `detail.code`／`detail.message`；部分 session 404 使用純文字 `detail`。前端不呈現伺服器原始錯誤本文。請回報狀態碼與不含個資、PDF 文字或金鑰的錯誤摘要。

## 文件與展示

- [兩份 NCU 示範 PDF 與核對步驟](samples/README.md)
- [20 分鐘展示逐段腳本與一頁 NLP 對照投影片](docs/demo-script.md)
- [Azure／NLP 技術、資料流與驗收狀態](docs/azure-nlp-map.md)
- [系統設計規格](docs/superpowers/specs/2026-11-03-exchange-advisor-design.md)
- [自由自介與缺漏追問設計](docs/superpowers/specs/2026-11-16-free-introduction-interview-design.md)
- [使用者決定訪談完成時機設計](docs/superpowers/specs/2026-11-16-user-controlled-interview-completion-design.md)
- [出發西元年份訪談設計](docs/superpowers/specs/2026-11-16-departure-calendar-year-interview-design.md)
- [Step 3 表格與排名偏好對話設計](docs/superpowers/specs/2026-11-16-structured-facts-preference-conversation-design.md)
- [實作計畫索引](docs/superpowers/README.md)
- [Step 4／5 設計規格與實作計畫](docs/superpowers/specs/2026-11-17-step4-ranking-step5-school-details-design.md)
- [Step 4 學校摘要設計](docs/superpowers/specs/2026-11-17-step4-school-summary-design.md)與[實作計畫](docs/superpowers/plans/2026-11-17-step4-school-summary.md)
- [Step 4 探索活動、選校導覽與摘要設計](docs/superpowers/specs/2026-11-17-step4-agent-activity-navigation-summary-design.md)與[實作計畫](docs/superpowers/plans/2026-11-17-step4-agent-activity-navigation-summary.md)
- [Step 4／5 固定資料驗收紀錄](docs/acceptance/2026-11-17-step4-step5-fixtures.md)
- [多類文件、生活費與 Step 4／5 改版驗收](docs/acceptance/2026-11-17-document-step4-cost-step5-comparison.md)

Step 4 優先以已確認學校清單 PDF 作申請條件初判；未取得該清單時沿用既有本校規則或偏好探索模式。偏好預估只影響學校順序，不改寫 PDF 條件結果。Step 5 的主辦校限制是後續獨立核查，不能倒改 Step 4 名次。舊正式資格推薦流程仍要求主辦校證據。「附近國家」是標示清楚的粗略地理鄰接訊號，不代表交通、簽證或旅費可行。
