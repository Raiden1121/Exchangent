# Exangent：交換學校推薦與證據問答

**專案骨架與實作計畫**。預定讓申請者在固定欄位填 GPA、托福／雅思／英檢等可驗證成績，再用自由文字描述交換偏好，例如「我想交換的時候可以去附近國家」。申請者也會上傳母校交換簡章與合作校清單；系統只從核對後的清單推薦學校，再查詢目標校官方網頁，以 RAG 提供有 PDF 頁碼或網頁 URL 的回答。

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
│   └── src/components/          # 固定事實／偏好、文件核對、推薦、問答版面
├── samples/README.md           # 示範 PDF 來源及人工核對方式
└── docs/
    ├── azure-nlp-map.md         # Azure 功能、NLP 技術與使用邊界
    └── superpowers/
        ├── specs/               # 專題設計與資料／API 契約
        └── plans/               # 五階段可執行的 TDD plans
```

完整設計見 [設計規格](docs/superpowers/specs/2026-11-03-exchange-advisor-design.md)，Azure 與 NLP 的逐項用途見 [技術對照](docs/azure-nlp-map.md)，依序執行的 plans 見 [計畫索引](docs/superpowers/README.md)。目前所有 plan checkbox 都尚未標為完成；已存在的少量程式只是後續實作的起點。

## 輸入方式

固定表單只填申請資格會用到的事實：母校、學位／年級、科系、GPA 與滿分制、語言考試種類、總分／分項分數及考試日期。國籍、申請學期在文件條件需要時再填。國家喜好、預算、課程興趣、生活方式與旅遊想法可直接寫成一段文字；系統預定擷取偏好後讓使用者修改與確認。偏好只影響**符合資格學校的排序**，不會改寫 GPA 或語言門檻。現有 `Profile` 程式仍是初步骨架，後續須依 plan 04 拆分欄位。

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

實作時預定使用 Azure Document Intelligence `prebuilt-layout` 擷取 PDF 頁碼與表格；Azure Language 的 NER 找出文字中具名地點、Text PII 遮蔽個資、擷取式摘要協助閱讀公開網頁；Azure OpenAI 的結構化輸出理解「附近國家」等偏好、embedding 做語意檢索、chat 模型做引用回答；Foundry Web Search 發現目標校官方頁面。資格判定維持本機規則，向量與文件片段存在本機 SQLite，不建 Azure AI Search。每個功能的輸入、輸出、NLP 技術與限制在 [技術對照](docs/azure-nlp-map.md) 詳列。

`.env.example` 列出需要的端點、金鑰與部署名稱。待有可用的學生／試用額度時，在專案根目錄複製為 `.env` 並填入；`.env` 已忽略，不應加入版本控制。開始真實驗收前，需確認訂閱、額度、部署與 Web Search 是否可用。專案計畫不會自動建立付費資源；服務缺少時記錄為受阻，不把固定資料測試當成 Azure 成功紀錄。

## 示範資料與驗收邊界

兩份示範 PDF 的路徑與人工核對方式見 [samples/README.md](samples/README.md)。`docs/` 有與 Downloads 原檔內容相同的副本；目前沒有接通上傳流程，也沒有執行真實 Azure 端到端驗收。

現有基礎單元測試可用以下指令執行：

```bash
cd /Users/ray/Desktop/Exangent/backend
.venv/bin/pytest -q
```

日後完成 plan 05 時，應將固定資料的自動測試、瀏覽器操作，以及實際 Azure 呼叫分開記錄。網站的「符合」僅表示依使用者提供且核對的文件、已確認的目標校來源和個人條件比對符合，不代表交換錄取或即時名額保證。
