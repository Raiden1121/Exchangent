# Exangent：交換學校推薦與證據問答

**專案骨架與實作計畫**。規劃由 AI Agent 逐題詢問 GPA、托福／雅思／英檢等申請事實及自由文字偏好，例如「我想交換的時候可以去附近國家」。申請者可修正並確認摘要，也會上傳母校交換簡章與合作校清單；系統只從核對後的清單推薦學校。研究官網時可共用已擷取的公開頁面，個人資料與 PDF 各自隔離，再以 RAG 提供有 PDF 頁碼或網頁 URL 的回答。

> 專案仍在分階段實作。Foundation Task 1–3 與 Plan 02 Task 1–3 的本機程式／固定資料測試已完成；Plan 02 的真實 Azure 表格核對仍待執行。前端仍是靜態版面；對話 Agent、共用官網快取、網路研究、RAG、推薦與問答 **尚未完成**。單元測試不代表完整流程或真實 Azure 驗收。

## 專案結構

```text
Exangent/
├── .env.example                 # Azure 服務設定欄位；不含金鑰
├── backend/
│   ├── pyproject.toml
│   ├── src/exangent/
│   │   ├── api/                  # FastAPI 使用階段與 PDF 上傳／下載 API
│   │   ├── domain/               # 資料模型、資格與排序骨架
│   │   ├── services/             # 文件、網路研究、檢索、回答骨架
│   │   └── adapters/             # Azure、頁面擷取、SQLite 骨架
│   └── tests/                   # 使用階段、Azure 預檢與 PDF 上傳驗證
├── frontend/
│   ├── src/api/                 # API client 位置
│   └── src/components/          # 現有靜態版面；待改成對話、摘要核對與研究流程
├── samples/README.md           # 示範 PDF 來源及人工核對方式
└── docs/
    ├── azure-nlp-map.md         # Azure 功能、NLP 技術與使用邊界
    └── superpowers/
        ├── specs/               # 專題設計與資料／API 契約
        └── plans/               # 五階段可執行的 TDD plans
```

完整設計見 [設計規格](docs/superpowers/specs/2026-11-03-exchange-advisor-design.md)，Azure 與 NLP 的逐項用途見 [技術對照](docs/azure-nlp-map.md)，依序執行的 plans 見 [計畫索引](docs/superpowers/README.md)。缺少 Azure 服務時，上傳仍可在本機保存 PDF，分析會回報具體服務缺口。

## 輸入方式

規劃由 Agent 一次問一題，蒐集母校、學位／年級、科系、GPA 與滿分制、語言考試種類、總分／分項分數及考試日期。國籍、申請學期等條件若在官網研究後才發現，可再補問。國家喜好、預算、課程興趣、生活方式與旅遊想法可用自然語言回答。使用者能跳過或修正，並須確認固定事實與偏好的摘要後才開始研究。偏好只影響**符合資格學校的排序**，不會改寫 GPA 或語言門檻。現有 `Profile` 程式仍是初步骨架，後續須依 Plan 03–04 拆分欄位。

## 本機啟動骨架

需要 Python 3.12、Node.js 20.19 以上（20.x）或 22.12 以上與 npm。以下指令在兩個終端機分別執行；前端和 API 都只綁定本機 `127.0.0.1`。

終端機 A：

```bash
cd /Users/ray/Desktop/Exangent/backend
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[azure,dev]'
.venv/bin/uvicorn exangent.api.main:app --host 127.0.0.1 --port 8000
```

終端機 B：

```bash
cd /Users/ray/Desktop/Exangent/frontend
npm ci
npm test
npm run build
npm run dev
```

開啟 `http://127.0.0.1:5173/`；骨架 API 的 `http://127.0.0.1:8000/api/health` 只回報程序與設定欄位狀態，**不代表 Azure 服務連線成功**。目前按鈕沒有完整工作流程。

## Azure 前置條件與費用界線

實作時預定使用 Azure Document Intelligence `prebuilt-layout` 擷取 PDF 頁碼與表格；Azure Language 的 NER 找出文字中具名地點、Text PII 遮蔽個資、擷取式摘要協助閱讀公開網頁；Azure OpenAI 的結構化輸出理解「附近國家」等偏好、embedding 做語意檢索、chat 模型做引用回答；Foundry Web Search 發現目標校官方頁面。資格判定維持本機規則，向量與文件片段存在本機 SQLite，不建 Azure AI Search。每個功能的輸入、輸出、NLP 技術與限制在 [技術對照](docs/azure-nlp-map.md) 詳列。

`.env.example` 列出需要的端點、金鑰與部署名稱。待有可用的學生／試用額度時，在專案根目錄複製為 `.env` 並填入；`.env` 已忽略，不應加入版本控制。`/api/health` 只檢查設定值是否存在，回傳缺少欄位名稱；它不會連線 Azure，也不代表服務或部署可用。專案不會自動建立付費資源；服務缺少時記錄為受阻，不把固定資料測試當成 Azure 成功紀錄。

### Azure Portal 人工預檢（不送出服務請求）

在開始真實驗收前，先用 Azure Portal 與 Foundry 入口檢查下列資料。此清單只查看現有訂閱與資源；不要建立資源或模型部署，也不要在 Playground 送出提示、執行 Document Intelligence／Language 範例請求，或執行 Web Search。這些操作可能產生用量費用。Foundry Web Search 的[官方文件](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/web-search)說明其額外費用與資料處理條款；建立或使用前先確認費用與資料流。

- [ ] **訂閱與額度：**在 Azure Portal 確認使用中的訂閱、學生／試用額度餘額與到期日、支出限制及可查看帳單的權限。無法查看的項目標記「未知」，不要用服務請求試探。
- [ ] **Document Intelligence：**只查看既有資源的狀態、區域、Endpoint／Key 是否可取得，以及目前方案是否支援 Layout。不要建立資源或送出 PDF。
- [ ] **Azure Language：**只查看既有資源的狀態、區域與 Endpoint／Key；另確認 NER、Text PII、擷取式摘要的支援情形、限制與計價。不要送出含個資或測試文字的請求。
- [ ] **Azure OpenAI／Foundry 模型：**只查看既有聊天與 embedding 部署的名稱、模型版本、區域、狀態及配額。依目前的[結構化輸出文件](https://learn.microsoft.com/en-us/azure/ai-services/openai/how-to/structured-outputs)確認部署模型與 API 版本是否支援；設定檢查本身不會驗證支援情形。
- [ ] **Foundry Web Search：**確認專案與搜尋工具是否已存在、帳戶是否有使用權限，並閱讀費用與資料處理條款。健康檢查只知道專案 Endpoint 是否有填，不能判斷搜尋工具已設定或可用。
- [ ] **本機設定：**只在本機 `.env` 填入已確認的設定；不要把金鑰貼到 README、測試輸出或問題回報。預檢 API 只回傳設定狀態與缺少的環境變數名稱，不會回傳 Endpoint 或 Key。

## 示範資料與驗收邊界

兩份示範 PDF 的路徑與人工核對方式見 [samples/README.md](samples/README.md)。`docs/` 有與 Downloads 原檔內容相同的副本；前端尚未接通上傳流程，後端目前只驗證並保存 PDF，沒有執行 Document Intelligence 或真實 Azure 端到端驗收。

後端測試（含 PDF 上傳限制與使用階段隔離）可用以下指令執行：

```bash
cd /Users/ray/Desktop/Exangent/backend
.venv/bin/pytest -q
```

前端測試可用 `cd /Users/ray/Desktop/Exangent/frontend && npm test` 執行：React smoke test 驗證骨架提示與區塊標題，API client 測試驗證本機 API 位址及型別化錯誤結果。`npm run build` 驗證 TypeScript 與 Vite 打包。這些檢查都不代表上傳、推薦、RAG 或 Azure 功能已完成。

日後完成 plan 05 時，應將固定資料的自動測試、瀏覽器操作，以及實際 Azure 呼叫分開記錄。網站的「符合」僅表示依使用者提供且核對的文件、已確認的目標校來源和個人條件比對符合，不代表交換錄取或即時名額保證。
