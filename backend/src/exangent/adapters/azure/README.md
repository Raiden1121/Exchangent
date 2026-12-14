# Azure adapter 檔案說明

這個資料夾集中處理後端與 Azure、Foundry 的連線。API 路由接收請求，`services/` 決定何時呼叫這些 adapter，並核對回傳資料；資格判斷與排序規則在 `domain/`。環境變數由 [`config.py`](../../config.py) 讀取，設定範例見專案根目錄的 [`.env.example`](../../../../../.env.example)。

| 檔案 | 大致用途 |
| --- | --- |
| [`README.md`](README.md) | 本資料夾的檔案導覽。 |
| [`__init__.py`](__init__.py) | 標記 Azure adapter 為 Python 套件；目前沒有連線邏輯。 |
| [`document_intelligence.py`](document_intelligence.py) | 呼叫 Azure Document Intelligence 的 `prebuilt-layout` 分析 PDF，整理文字、表格、頁碼與 PDF 連結。主要由文件上傳流程使用。 |
| [`foundry_agent.py`](foundry_agent.py) | 建立 Foundry 訪談 Agent，根據已遮蔽的回答提出下一題與結構化資料；它不負責判定申請資格。 |
| [`foundry_web.py`](foundry_web.py) | 用 Foundry Web Search 搜尋公開學校資料，回傳附引用的候選網址；來源內容還要經過後續讀取與核對。 |
| [`language.py`](language.py) | 使用 Azure Language 對訪談文字做 PII 遮蔽與實體辨識，也提供公開文字的擷取式摘要。 |
| [`openai_client.py`](openai_client.py) | Azure OpenAI 共用接點：產生 embedding、從本校 PDF 草擬資格條款，以及根據證據生成問答。 |
| [`preference_estimate.py`](preference_estimate.py) | 用 Azure OpenAI 估計已確認偏好與各候選學校的適配程度，回傳結構化分數與依據。 |
| [`preference_research.py`](preference_research.py) | 用 Azure OpenAI 規劃偏好研究查詢、從來源文字擷取觀察，並草擬有引用的個人化說明。 |
| [`school_extractor.py`](school_extractor.py) | 用 Azure OpenAI 從已讀取的學校來源擷取課程、住宿、費用等結構化事實。 |
| [`school_summarizer.py`](school_summarizer.py) | 用 Azure OpenAI 依已整理的學校事實產生繁體中文簡介及深入探索的分主題摘要。 |
| [`speech.py`](speech.py) | 以後端保存的 Azure Speech 金鑰交換短效權杖；瀏覽器取得權杖後直接連 Azure Speech 轉寫語音。 |
| [`translator.py`](translator.py) | 呼叫 Azure Translator Text v3，翻譯受限長度的搜尋文字或已核對來源摘錄，並保留原文。 |

**閱讀路徑：**若要追查一次外部呼叫，先從 [`api/routes/`](../../api/routes/) 找入口，再追到 [`services/`](../../services/) 的呼叫條件，最後看本目錄中的實際 SDK 或 HTTP 請求。完整後端檔案索引在 [`backend/README.md`](../../../../README.md)。
