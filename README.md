# Exchangent：交換學校推薦與證據問答

Exchangent 協助交換申請者整理個人資料、核對母校 PDF 的合作校列，先依母校規則與已確認偏好瀏覽初步排名，再查看單校資料及主辦校條件來源。它不是錄取判定，也不提供即時名額保證。

## 目前狀態

目前本機介面已串接 PDF 上傳、逐校勾選與 Step 3 申請事實確認。Step 4 會自動處理 Step 2 已選學校，每批最多 20 所、同時研究最多 2 所；每完成一所就保存介紹與進度。取得已核對的本校規則後，顯示「初步符合本校條件的適配排名」、前 10 名介紹卡片及完整排名；缺本校資格公告時先顯示已選學校介紹，並提供單一公告上傳入口，暫不產生排名。偏好權重可用 0–5 滑桿調整。Step 4 是本校條件的初排，不代表交換校已核准；交換校官方限制若之後確認不符，原排名保留並顯示警示。選校後 Step 5 顯示方案、課程、住宿、生活費、交通及附來源的學校資料，問答只檢索該校資料。既有官方研究與推薦 API 仍保留供舊流程相容。

學校介紹索引與事實快取使用本機 SQLite。管理者可匯入從 Drive 下載並解壓的國家／學校資料夾；索引不會擴大候選範圍，無法確認對應的檔案不會自動配校。缺少匯入資料時，探索流程可補查公開網頁；每項事實仍須保留來源、摘錄與日期。未找到或互相衝突的資料顯示缺口／提醒，不編造介紹。跨幣別生活費只提供有日期匯率估算的「約」新臺幣參考值。

Step 3 的 GPA、語言檢定與出發西元年份由表格明確儲存；偏好對話不會寫入申請事實。本校資格判斷保留可追溯規則與逐項證據，必要資料不足時提供補充路徑；導師同意、繳件等行政事項列為待辦。真實 Azure 搜尋及學校資料品質尚須依[本次驗收紀錄](docs/acceptance/2026-11-17-step4-step5-fixtures.md)另行驗收。

2026-11-16 對舊版自由自介流程曾用不含個資的合成文字呼叫真實 Azure Language 與 Foundry Agent；Agent 當次只擷取部分欄位，未達多欄擷取的完整驗收。新版表格與偏好對話已通過本機後端測試、前端測試和建置，尚未完成真實 Azure Agent 與瀏覽器端到端驗收。較早的 [2026-11-15 預檢記錄](docs/acceptance/2026-11-15-live-azure.md) 僅描述當時未設定 Azure 的狀態，後續完整驗收仍依 [Plan 05 Task 5](docs/superpowers/plans/2026-11-03-05-ui-demo.md) 執行。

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
- Foundry Web Search 的查詢由核對過的學校名稱和固定的一般主題組成，不送入回答原句、成績、數字預算或 PDF 文字。Web Search 使用 Grounding with Bing，會依 Microsoft 文件所述產生額外費用，且傳送資料適用其獨立條款與隱私聲明；資料會流至 Azure 合規及地理邊界之外。啟用前先閱讀 [Web Search 費用與資料邊界](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/web-search) 和 [Web grounding 概覽](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/web-overview)，確認可用額度及資料政策。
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
| Step 4 顯示資料不足，或 Step 5 問答顯示「證據不足」 | 缺本校資格公告時，Step 4 會先顯示學校介紹並引導上傳公告；缺個人資格事實時，可返回 Step 3 補充。學校介紹或單校問答沒有可核對來源時維持未知，資料未知不等於明確不符。 |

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
- [Step 4／5 固定資料驗收紀錄](docs/acceptance/2026-11-17-step4-step5-fixtures.md)

Step 4 初排只根據經核對的母校規則與已確認個人事實；偏好只影響初步符合學校的順序。Step 5 的主辦校限制是後續獨立核查，不能倒改 Step 4 名次。舊正式資格推薦流程仍要求主辦校證據。「附近國家」是標示清楚的粗略地理鄰接訊號，不代表交通、簽證或旅費可行。
