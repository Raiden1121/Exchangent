# Exchangent

### 交換學校探索與比較助理

Exchangent 協助交換申請者整理合作校名單、申請條件與個人偏好，再透過公開資料比較學校，並提供可追溯來源的深入研究。使用者可以先看整體比較與待確認事項，再挑選有興趣的學校繼續探索。

Exchangent 提供的是申請前的整理與參考，不是母校或姊妹校的正式資格審查，也不保證交換名額或錄取結果。校方公告仍是最後確認依據；資料缺口、推估與已查證內容會分開呈現。

## 功能特色

- **整理交換申請資料**：上傳交換校名單與相關 PDF，檢視擷取結果，確認候選學校及申請條件。
- **初步比對申請條件**：將使用者確認的科系、學位及語言等資料，與名單 PDF 列出的條件逐校比對；沒有足夠依據的條件會標示待確認，不當作正式資格判定。
- **依個人偏好研究與排序**：研究題目依 Step 3 確認的需求規劃，例如生活預算、交通或天氣。天氣偏好會依已核對校區城市查長期氣候常態，包括逐月氣溫與降雨。LLM 可結合搜尋資料與一般知識提供估算；推估會標示範圍與不確定性，缺少的證據不會偽裝成查證結果。
- **逐項釐清偏好**：Agent 無法判斷的回答會保留原句與後續補充；可逐項繼續追問、以目前描述納入主觀 AI 推估，或移除。未處理項目不能跳過確認；已確認的每項偏好都會進入 Step 4 比較。
- **深入查看最多五所學校**：比較交換方案、課程、住宿、生活費、交通與學生支援。Agent 逐校記錄研究進度，每校完成後顯示繁體中文說明、來源連結與可繼續追問的研究對話。
- **保留來源脈絡**：可從摘要與主題資料跳到引用來源或查看原文；過期、部分或互相矛盾的資料會加以提示。
- **雙向翻譯與語音輸入**：已遮蔽的中文問題與偏好可譯成英文搜尋；通過來源核對的英文原句可補上繁中譯句，並保留原句及連結。Step 3、5 可用繁中或英文語音轉寫，回填後可編輯再送出。
- **城市每月生活費總額**：確認校區城市後，顯示含住宿的學生月總額、幣別及來源；若只取得 AI 推估則清楚標示，未確認城市不顯示金額。

## 使用者流程

![Exchangent 使用者流程圖](docs/diagrams/exangent-user-flow.svg)

Step 4 會顯示研究進度，但等整批已選學校都完成後才呈現學校比較清單。已確認偏好可由 LLM 結合公開資料與一般知識估計；即使個別學校沒有可核對的公開資料，也可取得標明「依一般知識推估」的暫定名次與理由。這個名次與學校清單的申請條件初判分開。Step 5 則逐校解鎖：一所學校完成研究，就先顯示該校整理結果。

[開啟互動式使用者流程圖](docs/diagrams/exangent-user-flow.html)

## 系統架構

![Exchangent 系統架構圖](docs/diagrams/exangent-system-architecture.svg)

前端負責五步驟的操作、進度與結果呈現；FastAPI 協調文件處理、搜尋、摘要和排序。工作階段與研究結果保存在本機 SQLite，上傳 PDF 原檔另存於本機。啟用 Azure 整合後，文件分析、偏好處理、公開網頁搜尋、向量與 LLM 摘要會依各服務分工處理。

[查看 Step 1–5 技術架構與資料流互動圖](docs/diagrams/exangent-ai-technology-guide.html)

[開啟互動式系統架構圖](docs/diagrams/exangent-system-architecture.html)

## 本機需求與啟動

需要 Python 3.12–3.14、Node.js 20.19 以上（20.x）或 22.12 以上，以及 npm。先在專案根目錄建立環境設定檔：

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

開啟 <http://127.0.0.1:5173/>。Vite 會將 `/api` 請求代理至 `127.0.0.1:8000`。後端健康檢查網址為 <http://127.0.0.1:8000/api/health>。

`AZURE_ENABLED` 預設為 `0`。未設定 Azure 時仍可啟動本機前後端，但文件雲端分析、LLM 與公開網頁搜尋等功能需要正確設定 Azure 資源與權限。

## Azure 設定

設定值放在專案根目錄 `.env`，欄位可參考 [`.env.example`](.env.example)。端點與部署名稱需從對應 Azure 資源或 Foundry 專案取得；不要將金鑰寫進程式碼或提交 `.env`。

| 環境變數 | 用途 |
| --- | --- |
| `AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT`、`AZURE_DOCUMENT_INTELLIGENCE_KEY` | PDF 版面與文字擷取。 |
| `AZURE_LANGUAGE_ENDPOINT`、`AZURE_LANGUAGE_KEY` | 偏好訪談文字的 PII 遮蔽與實體擷取。 |
| `AZURE_TRANSLATOR_ENDPOINT`、`AZURE_TRANSLATOR_KEY`、`AZURE_TRANSLATOR_REGION` | 中文搜尋詞轉英文、已核對英文原句補譯繁中；區域欄位依 Translator 資源設定。 |
| `AZURE_SPEECH_KEY`、`AZURE_SPEECH_REGION` | Step 3、5 即時語音轉文字；使用 Speech 資源金鑰與區域代碼（例如 `eastasia`）。不設定時仍可輸入文字。 |
| `AZURE_OPENAI_ENDPOINT`、`AZURE_OPENAI_KEY` | Azure OpenAI 資源端點與金鑰。 |
| `AZURE_CHAT_DEPLOYMENT` | 已建立的 chat 部署名稱；供摘要、問答等 LLM 工作使用。 |
| `AZURE_EMBEDDING_DEPLOYMENT` | 已建立的 embedding 部署名稱。 |
| `AZURE_FOUNDRY_CHAT_MODEL` | 可選；Foundry 連線模型識別，格式為 `<connection-name>/<model-name>`。未設定時沿用 `AZURE_CHAT_DEPLOYMENT`。 |
| `AZURE_FOUNDRY_PROJECT_ENDPOINT` | Foundry 專案 endpoint，包含 `/api/projects/<project-name>`。Agent 與 Web Search 透過 Azure Identity 驗證。 |
| `AZURE_ENABLED` | 設為 `true` 才啟用雲端服務；預設停用。 |

Foundry Agent 和 Web Search 使用 Azure Identity 的 `DefaultAzureCredential`。本機可先以 `az login` 登入，並確認帳號具備 Foundry 專案所需權限。`/api/health` 只檢查設定欄位是否存在，不會實際連線或驗證部署、權限及額度。Foundry Web Search 可能產生額外費用，且搜尋服務有獨立的資料處理條款；啟用前請閱讀[費用與資料邊界](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/web-search)及[服務概覽](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/web-overview)。

Translator 可填入全域端點 `https://api.cognitive.microsofttranslator.com` 或 Azure 資源的 `https://<resource>.cognitiveservices.azure.com`；後者會使用文字翻譯 v3 路徑。區域型資源須填入 `AZURE_TRANSLATOR_REGION`。設定方式見 [Microsoft Translator 驗證文件](https://learn.microsoft.com/en-us/azure/ai-services/translator/text-translation/reference/authentication)。

語音輸入需有可用的 Azure Speech 資源；在 Azure 入口網站的資源「金鑰與端點」取得金鑰和區域代碼，填入專案根目錄的後端 `.env`：

```dotenv
AZURE_ENABLED=1
AZURE_SPEECH_KEY=<你的 Speech 資源金鑰>
AZURE_SPEECH_REGION=<你的資源區域代碼>
```

Translator 金鑰不等於 Speech 金鑰；不要將 Speech 金鑰放在 `frontend/.env` 或任何 `VITE_` 變數。修改 `.env` 後重新啟動後端。Step 3、5 按「語音輸入」時，後端才以金鑰交換短效權杖；瀏覽器取得權杖後直接連線 Azure Speech。每次錄音最多五分鐘，可停止回填、編輯後手動送出。此模式需要瀏覽器的麥克風權限、後端能向 Azure 交換權杖，以及瀏覽器能連到 Azure Speech；`/api/health` 不會驗證這些實際連線，也不把 Speech 設定列為其他 Azure 功能的必填欄位。[Azure Speech JavaScript 語音辨識文件](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/how-to-recognize-speech?pivots=programming-language-javascript)

## 資料與隱私

- 工作階段、研究資料與上傳 PDF 保存在本機的 `.local/exangent.sqlite` 與 `.local/uploads/`。工作階段 24 小時後到期；後端運作時定期清理，到期後重新啟動也會清理。頁首「刪除本次資料」可刪除目前工作階段及其上傳檔案。供跨工作階段重用的公開學校資料會另外保存。
- 啟用文件分析後，PDF 會送至 Azure Document Intelligence。偏好訪談會經 Azure Language 的 PII 遮蔽與實體擷取，再交由 Foundry Agent 整理；自動遮蔽可能漏掉個資，請勿輸入不必要的敏感資料。
- Step 4 公開搜尋使用已選學校名稱、已確認地點與偏好相關查詢；不以完整 PDF 或私人申請資料作為搜尋內容。LLM 的一般知識估算不等同來源查證，系統應將估算與引用資料分開閱讀。
- 語音輸入經瀏覽器 Speech SDK 將麥克風音訊直接送至 Azure Speech；後端只交換短效權杖，不接收或保存音訊。轉寫文字回填目前的表單草稿，使用者確認並手動送出後才進入問答流程。關閉視窗或發生錯誤時會停止收音；Azure Speech 的資料處理依服務條款。
- Azure 服務的資料處理與保留依各服務條款；刪除本機工作階段不會取代 Azure 服務端的資料政策。

## 開發者指令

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

## 相關文件

- [示範 PDF 與核對步驟](samples/README.md)
- [展示腳本](docs/demo-script.md)
- [Azure／NLP 技術與資料流](docs/azure-nlp-map.md)
- [系統設計文件](docs/superpowers/specs/2026-11-03-exchange-advisor-design.md)
- [互動式系統架構圖](docs/diagrams/exangent-system-architecture.html)
- [互動式使用者流程圖](docs/diagrams/exangent-user-flow.html)
