# Exangent：交換學校推薦與證據問答

NLP 課程專題的**專案骨架與實作計畫**。預定讓申請者填寫條件、上傳母校交換簡章與合作校清單，只從核對後的清單推薦學校，再查詢目標校官方網頁，以 RAG 提供有 PDF 頁碼或網頁 URL 的回答。

> 目前是規劃與檔案架構階段。前端只有靜態版面；後端只有健康檢查、SQLite 使用階段存取等初步程式。PDF 上傳、Azure 解析、網路研究、推薦與問答 API **尚未完成**，目前的單元測試也不能代表完整流程或真實 Azure 驗收。

## 專案結構

```text
Exangent/
├── .env.example                 # Azure 服務設定欄位；不含金鑰
├── backend/
│   ├── pyproject.toml
│   ├── src/exangent/
│   │   ├── api/                  # FastAPI 主程式及預留路由
│   │   ├── domain/               # 資料模型、資格與排序骨架
│   │   ├── services/             # 文件、網路研究、檢索、回答骨架
│   │   └── adapters/             # Azure、頁面擷取、SQLite 骨架
│   └── tests/                   # 目前只驗證基礎骨架；其餘為測試位置
├── frontend/
│   ├── src/api/                 # API client 位置
│   └── src/components/          # 表單、文件核對、推薦、問答版面
├── samples/README.md           # 示範 PDF 來源及人工核對方式
└── docs/superpowers/
    ├── specs/                   # 專題設計與資料／API 契約
    └── plans/                   # 五階段可執行的 TDD plans
```

完整設計見 [設計規格](docs/superpowers/specs/2026-11-03-exchange-advisor-design.md)，依序執行的 plans 見 [計畫索引](docs/superpowers/README.md)。目前所有 plan checkbox 都尚未標為完成；已存在的少量程式只是後續實作的起點。

## 本機啟動骨架

需要 Python 3.12、Node.js 20.19 以上與 npm。以下指令在兩個終端機分別執行；前端和 API 都只綁定本機 `127.0.0.1`。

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
npm install
npm run dev
```

開啟 `http://127.0.0.1:5173/`；骨架 API 的 `http://127.0.0.1:8000/api/health` 只回報程序與設定欄位狀態，**不代表 Azure 服務連線成功**。目前按鈕沒有完整工作流程。

## Azure 前置條件與費用界線

實作時預定使用 Azure Document Intelligence `prebuilt-layout` 解析表格、Azure Language 做偏好文字的實體／PII 處理與公用資料摘要、Azure 模型做 embedding 與引用回答、Foundry Web Search 找目標校網頁。向量與文件片段預定存在本機 SQLite，不建 Azure AI Search。

`.env.example` 列出需要的端點、金鑰與部署名稱。待有可用的學生／試用額度時，在專案根目錄複製為 `.env` 並填入；`.env` 已忽略，不應加入版本控制。開始真實驗收前，需確認訂閱、額度、部署與 Web Search 是否可用。專案計畫不會自動建立付費資源；服務缺少時記錄為受阻，不把固定資料測試當成 Azure 成功紀錄。

## 示範資料與驗收邊界

兩份示範 PDF 的路徑與人工核對方式見 [samples/README.md](samples/README.md)。`docs/` 有與 Downloads 原檔內容相同的副本；目前沒有接通上傳流程，也沒有執行真實 Azure 端到端驗收。

現有基礎單元測試可用以下指令執行：

```bash
cd /Users/ray/Desktop/Exangent/backend
.venv/bin/pytest -q
```

日後完成 plan 05 時，應將固定資料的自動測試、瀏覽器操作，以及實際 Azure 呼叫分開記錄。網站的「符合」僅表示依使用者提供且核對的文件、已確認的目標校來源和個人條件比對符合，不代表交換錄取或即時名額保證。
