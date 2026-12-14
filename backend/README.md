# Exchangent 後端檔案導覽

此目錄是 FastAPI 後端。`api/` 接收請求，`services/` 協調流程，`domain/` 放資料模型與可獨立運算的規則，`adapters/` 負責 SQLite、網頁讀取及 Azure／Foundry 連線。以下依資料夾列出目前的專案檔案；`.venv/`、`__pycache__/` 等安裝或執行時產物不在清單內。

## `backend/`

| 檔案 | 用途 |
| --- | --- |
| [`README.md`](README.md) | 本文件；後端目錄與每個檔案的用途索引。 |
| [`Steps.md`](Steps.md) | 依畫面 Step 1–5 追蹤後端 API、處理流程與程式碼位置。 |
| [`pyproject.toml`](pyproject.toml) | Python 版本、套件依賴、Azure／開發額外依賴及 pytest 設定。 |

## `backend/scripts/`

| 檔案 | 用途 |
| --- | --- |
| [`generate_geography_reference.py`](scripts/generate_geography_reference.py) | 從固定版本的 Natural Earth 封存檔離線產生國家陸地鄰接 JSON；供維護者使用，不是線上請求流程。 |

## `backend/src/exangent/`

| 檔案 | 用途 |
| --- | --- |
| [`__init__.py`](src/exangent/__init__.py) | 標記 `exangent` 為 Python 套件；目前沒有執行邏輯。 |
| [`config.py`](src/exangent/config.py) | 讀取環境變數並定義本機路徑、Azure 端點、金鑰與部署名稱。 |

## `backend/src/exangent/api/`

| 檔案 | 用途 |
| --- | --- |
| [`README.md`](src/exangent/api/README.md) | API 入口與 `routes/` 各路由檔案的簡要說明。 |
| [`__init__.py`](src/exangent/api/__init__.py) | 標記 API 套件；目前沒有執行邏輯。 |
| [`main.py`](src/exangent/api/main.py) | 建立 FastAPI app、註冊路由、初始化 SQLite store、定期清理過期工作階段，並提供 `/api/health`。 |

### `backend/src/exangent/api/routes/`

| 檔案 | 用途 |
| --- | --- |
| [`__init__.py`](src/exangent/api/routes/__init__.py) | 標記路由套件；目前沒有路由實作。 |
| [`advisor.py`](src/exangent/api/routes/advisor.py) | Step 3 訪談回答、事實修改、偏好釐清與摘要確認；也提供舊有研究工作及來源決定路由。 |
| [`chat.py`](src/exangent/api/routes/chat.py) | 根據已授權證據回答一般問題的 `/questions` 路由。 |
| [`documents.py`](src/exangent/api/routes/documents.py) | Step 1–2 PDF 上傳、分析、分類、重新解析、人工審核、學校資料連結與原檔讀取。 |
| [`exploration.py`](src/exangent/api/routes/exploration.py) | Step 4–5 探索工作、進度、排名、權重、最多五校選擇、深入研究、比較與單校對話路由。 |
| [`preferences.py`](src/exangent/api/routes/preferences.py) | 舊版自由文字偏好路由的佔位檔；目前沒有端點。 |
| [`recommendations.py`](src/exangent/api/routes/recommendations.py) | 依已確認申請資料與證據產生資格、缺口及推薦回應的路由與回應模型。 |
| [`sessions.py`](src/exangent/api/routes/sessions.py) | 建立與刪除本機工作階段。 |
| [`speech.py`](src/exangent/api/routes/speech.py) | Step 3、5 語音輸入所需的短效 Azure Speech 權杖路由。 |

## `backend/src/exangent/adapters/`

| 檔案 | 用途 |
| --- | --- |
| [`__init__.py`](src/exangent/adapters/__init__.py) | 標記 adapter 套件；目前沒有執行邏輯。 |
| [`exchange_rates.py`](src/exangent/adapters/exchange_rates.py) | 讀取並解析歐洲央行與臺灣銀行匯率參考資料，保留資料日期。 |
| [`official_pdf_reader.py`](src/exangent/adapters/official_pdf_reader.py) | 限制網域、檔案大小與頁數後讀取公開官方 PDF；掃描檔必要時交由 Document Intelligence 辨識。 |
| [`page_reader.py`](src/exangent/adapters/page_reader.py) | 以受限 HTTPS 請求讀取公開網頁，檢查 DNS、轉址與內容大小。 |
| [`school_store.py`](src/exangent/adapters/school_store.py) | SQLite 學校資料層：匯入素材索引、公開來源與事實、摘要、探索工作、進度和深入研究結果。 |
| [`store.py`](src/exangent/adapters/store.py) | SQLite 工作階段資料層：上傳 PDF、候選學校、人工審核、訪談與私人證據；管理到期刪除。 |

### `backend/src/exangent/adapters/azure/`

這些檔案才是主要的 Azure／Foundry 對外連線邊界；服務層負責決定何時呼叫與驗證回傳資料。

| 檔案 | 用途 |
| --- | --- |
| [`README.md`](src/exangent/adapters/azure/README.md) | Azure adapter 資料夾導覽與各外部服務檔案的簡介。 |
| [`__init__.py`](src/exangent/adapters/azure/__init__.py) | 標記 Azure adapter 套件；目前沒有連線邏輯。 |
| [`document_intelligence.py`](src/exangent/adapters/azure/document_intelligence.py) | 呼叫 Document Intelligence `prebuilt-layout`，保留 PDF 文字、表格、頁碼與連結。 |
| [`foundry_agent.py`](src/exangent/adapters/azure/foundry_agent.py) | 建立 Foundry 訪談 Agent，取得結構化的下一題與申請資料提案；資格判定仍由本機規則負責。 |
| [`foundry_web.py`](src/exangent/adapters/azure/foundry_web.py) | 用 Foundry Web Search 執行受限的公開搜尋，取回引用網址。 |
| [`language.py`](src/exangent/adapters/azure/language.py) | 使用 Azure Language 遮蔽訪談文字中的 PII、擷取實體，並支援公開文字的擷取式摘要。 |
| [`openai_client.py`](src/exangent/adapters/azure/openai_client.py) | Azure OpenAI embedding、PDF 資格規則結構化草稿與有引用的問答生成。 |
| [`preference_estimate.py`](src/exangent/adapters/azure/preference_estimate.py) | 用 Azure OpenAI 對已確認偏好及候選學校產生結構化的適配估計。 |
| [`preference_research.py`](src/exangent/adapters/azure/preference_research.py) | 用 Azure OpenAI 規劃偏好研究題目、從來源擷取觀察，並草擬個人化說明。 |
| [`school_extractor.py`](src/exangent/adapters/azure/school_extractor.py) | 用 Azure OpenAI 從已讀取的來源文字擷取結構化學校事實。 |
| [`school_summarizer.py`](src/exangent/adapters/azure/school_summarizer.py) | 用 Azure OpenAI 依學校事實產生帶事實 ID 的繁體中文簡介與分主題摘要。 |
| [`speech.py`](src/exangent/adapters/azure/speech.py) | 以後端持有的 Speech 金鑰向 Azure 交換短效權杖；瀏覽器直接傳送語音給 Azure。 |
| [`translator.py`](src/exangent/adapters/azure/translator.py) | 使用 Azure Translator 翻譯受限長度的搜尋文字或已核對來源摘錄。 |

## `backend/src/exangent/domain/`

此資料夾主要定義資料結構、判斷條件與純運算；外部服務呼叫不應放在這裡。

| 檔案 | 用途 |
| --- | --- |
| [`__init__.py`](src/exangent/domain/__init__.py) | 標記 domain 套件；目前沒有執行邏輯。 |
| [`city_cost_index.py`](src/exangent/domain/city_cost_index.py) | 相對城市物價指數的資料模型；與學生每月生活費總額區分。 |
| [`document_classification.py`](src/exangent/domain/document_classification.py) | 根據檔名、擷取文字與表格欄位，保守分類甄選規則、學校清單、學校資料或其他。 |
| [`document_scope.py`](src/exangent/domain/document_scope.py) | 區分學校清單列條件與全校適用的甄選規則，避免來源範圍混用。 |
| [`eligibility.py`](src/exangent/domain/eligibility.py) | 比對已確認申請事實與有來源的規則，輸出符合、不符合或證據不足及待補欄位。 |
| [`exploration_ranking.py`](src/exangent/domain/exploration_ranking.py) | Step 4 依學校清單初判、已確認偏好、公開事實及估計結果建立排名快照並重新排序。 |
| [`geography.py`](src/exangent/domain/geography.py) | 讀取離線國家鄰接資料，提供保守的鄰近國家訊號。 |
| [`language.py`](src/exangent/domain/language.py) | 統一考試名稱與語言條件標籤，處理可接受考試的限制。 |
| [`language_scores.py`](src/exangent/domain/language_scores.py) | 驗證語言檢定分數，依有來源的對照資料保守映射 CEFR 等級。 |
| [`living_cost.py`](src/exangent/domain/living_cost.py) | 定義匯率快照與有日期的生活費換算結果。 |
| [`models.py`](src/exangent/domain/models.py) | 共用 Pydantic 模型：PDF 候選、資格條款、申請事實、訪談狀態、證據與請求內容。 |
| [`preference_estimate.py`](src/exangent/domain/preference_estimate.py) | 偏好估計的輸入、分數、範圍、引用及不確定性模型。 |
| [`preference_explanation.py`](src/exangent/domain/preference_explanation.py) | 個人化偏好說明與逐句引用的資料模型。 |
| [`preference_research.py`](src/exangent/domain/preference_research.py) | 偏好研究意圖、來源觀察與研究結果的資料模型。 |
| [`preference_signals.py`](src/exangent/domain/preference_signals.py) | 從明確偏好與來源摘錄擷取生活、設施及交通訊號。 |
| [`preferences.py`](src/exangent/domain/preferences.py) | 舊版自由文字偏好模型的佔位檔；目前沒有模型。 |
| [`ranking.py`](src/exangent/domain/ranking.py) | 舊有推薦流程中，依已確認偏好與當前證據決定候選學校排序。 |
| [`school_cost.py`](src/exangent/domain/school_cost.py) | 區分完整學生月預算、部分價格及城市物價指數，整理學校生活費證據。 |
| [`school_identity.py`](src/exangent/domain/school_identity.py) | 正規化校名、國家與別名，建立匯入學校素材的識別鍵。 |
| [`school_information.py`](src/exangent/domain/school_information.py) | 學校來源、事實、城市核對與擷取結果模型。 |
| [`school_list_fit.py`](src/exangent/domain/school_list_fit.py) | 依已審核交換校清單列，初步比對個人學位、科系及語言條件。 |
| [`school_summary.py`](src/exangent/domain/school_summary.py) | 學校簡介與深入摘要的結構化句子、段落及驗證結果模型。 |
| [`source_trust.py`](src/exangent/domain/source_trust.py) | 判斷 PDF 連結是素材入口、可能的校方頁面或不支援網址。 |
| [`sources.py`](src/exangent/domain/sources.py) | 公開官方頁面、工作階段內來源核准及 HTTPS 網址正規化模型。 |
| [`student_budget.py`](src/exangent/domain/student_budget.py) | 從來源摘錄保守解析包含住宿的學生每月生活費總額。 |

## `backend/src/exangent/services/`

此資料夾串接路由、domain 規則、資料庫與外部 adapter；模型回覆會在這一層核對後才供畫面使用。

| 檔案 | 用途 |
| --- | --- |
| [`__init__.py`](src/exangent/services/__init__.py) | 標記 services 套件；目前沒有執行邏輯。 |
| [`advisor.py`](src/exangent/services/advisor.py) | Step 3 訪談流程：PII 遮蔽、Foundry 提案驗證、回答紀錄、事實與偏好修改及摘要確認。 |
| [`advisor_evidence.py`](src/exangent/services/advisor_evidence.py) | 確認新申請事實有本輪已遮蔽回答中的原文依據。 |
| [`advisor_form.py`](src/exangent/services/advisor_form.py) | 合併並驗證 Step 3 表單中的申請事實修改。 |
| [`answering.py`](src/exangent/services/answering.py) | 使用已授權證據產生問答，逐項檢查模型回答的引用與主張。 |
| [`azure_preflight.py`](src/exangent/services/azure_preflight.py) | 檢查 Azure 各功能所需設定是否齊全；不測試實際連線。 |
| [`city_cost_index.py`](src/exangent/services/city_cost_index.py) | 查詢、核對並快取有來源的相對城市物價指數。 |
| [`deep_school_research.py`](src/exangent/services/deep_school_research.py) | Step 5 逐主題搜尋與核對課程、住宿、生活費、交通等單校資料。 |
| [`document_ingestion.py`](src/exangent/services/document_ingestion.py) | 驗證上傳 PDF、將分析表格轉為候選學校、草擬並核對申請規則。 |
| [`explicit_facts.py`](src/exangent/services/explicit_facts.py) | 從已遮蔽訪談回答恢復明確陳述的申請事實與文字依據。 |
| [`exploration.py`](src/exangent/services/exploration.py) | Step 4 協調已確認學校的公開搜尋、資料整理、進度、摘要、估計及排名快照。 |
| [`home_document_rules.py`](src/exangent/services/home_document_rules.py) | 以 PDF 頁面原文整理本校甄選規則草稿與覆蓋情況。 |
| [`preference_analysis.py`](src/exangent/services/preference_analysis.py) | 舊版偏好分析服務佔位檔；目前沒有服務實作。 |
| [`preference_clarification.py`](src/exangent/services/preference_clarification.py) | 保留與更新訪談中尚未釐清的偏好片段，供逐項確認或移除。 |
| [`preference_estimate.py`](src/exangent/services/preference_estimate.py) | 驗證 AI 偏好估計與選校清單、來源摘錄及不確定性標示相符。 |
| [`preference_explanation.py`](src/exangent/services/preference_explanation.py) | 驗證個人化說明每句話的數值、方向與引用來源。 |
| [`preference_research.py`](src/exangent/services/preference_research.py) | 依已確認偏好規劃受限搜尋，核對來源並整理可引用的偏好觀察。 |
| [`retrieval.py`](src/exangent/services/retrieval.py) | 對工作階段私人 PDF 與已核准公開頁面建立向量並檢索相關證據。 |
| [`school_answering.py`](src/exangent/services/school_answering.py) | Step 5 將問答限定於所選學校；證據不足時可補查公開來源並保存對話。 |
| [`school_detail.py`](src/exangent/services/school_detail.py) | Step 5 選校版本檢查、批次研究、比較表、單校詳情及研究進度。 |
| [`school_import.py`](src/exangent/services/school_import.py) | 掃描本機下載的學校 PDF，只匯入可核對的檔案中繼資料與對應關係。 |
| [`school_information.py`](src/exangent/services/school_information.py) | 讀取學校來源、核對學校與校區，再擷取、翻譯並保存有引用的學校事實。 |
| [`school_summary.py`](src/exangent/services/school_summary.py) | 篩選可摘要事實，產生、驗證與快取 Step 4 簡介和 Step 5 分主題中文摘要。 |
| [`speech.py`](src/exangent/services/speech.py) | 限制同一工作階段交換 Azure Speech 權杖的頻率。 |
| [`web_research.py`](src/exangent/services/web_research.py) | 舊有校方公開來源研究、來源核准、頁面快取與研究工作流程。 |

## `backend/src/exangent/cli/`

| 檔案 | 用途 |
| --- | --- |
| [`__init__.py`](src/exangent/cli/__init__.py) | 標記本機維護命令套件。 |
| [`import_school_materials.py`](src/exangent/cli/import_school_materials.py) | 從本機 Google Drive 學校資料匯出目錄建立素材索引及匯入報告。 |

## `backend/src/exangent/data/`

| 檔案 | 用途 |
| --- | --- |
| [`README.md`](src/exangent/data/README.md) | 記錄離線地理參考資料的來源、固定版本、雜湊值與產生方式。 |
| [`country_adjacency.json`](src/exangent/data/country_adjacency.json) | 離線國家陸地鄰接資料，供 `domain/geography.py` 使用。 |

## `backend/tests/`

測試檔多使用固定資料或替身服務；通過測試不代表已驗證真實 Azure 連線或瀏覽器操作。

| 檔案 | 主要驗證範圍 |
| --- | --- |
| [`conftest.py`](tests/conftest.py) | pytest 共用 fixture、環境與測試資料。 |
| [`test_advisor.py`](tests/test_advisor.py) | 訪談狀態、PII 遮蔽、事實與偏好證據、重試及摘要確認。 |
| [`test_api.py`](tests/test_api.py) | FastAPI 工作階段、文件、訪談等路由的請求與錯誤回應。 |
| [`test_city_living_research.py`](tests/test_city_living_research.py) | 城市生活費搜尋、已核對城市與偏好研究的重用條件。 |
| [`test_document_ingestion.py`](tests/test_document_ingestion.py) | PDF 分類、學校表格擷取、資格條款與原文支持檢查。 |
| [`test_eligibility.py`](tests/test_eligibility.py) | 申請資格的來源覆蓋、語言條件與未知結果。 |
| [`test_embeddings.py`](tests/test_embeddings.py) | Azure OpenAI embedding 回傳順序與錯誤處理。 |
| [`test_exploration_api.py`](tests/test_exploration_api.py) | Step 4 探索 API、逐校進度、估計與重試。 |
| [`test_exploration_ranking.py`](tests/test_exploration_ranking.py) | Step 4 排名、證據與偏好比較規則。 |
| [`test_health.py`](tests/test_health.py) | 健康檢查的設定回報及機密資訊遮蔽。 |
| [`test_home_screening.py`](tests/test_home_screening.py) | 本校 PDF 規則初判與待補申請資料。 |
| [`test_language_scores.py`](tests/test_language_scores.py) | 語言檢定與 CEFR 保守映射。 |
| [`test_language_summary.py`](tests/test_language_summary.py) | Azure Language 擷取式摘要與來源文字位置。 |
| [`test_living_cost.py`](tests/test_living_cost.py) | 來源月預算、部分價格與幣別換算規則。 |
| [`test_monthly_city_total.py`](tests/test_monthly_city_total.py) | 已核對城市的學生每月總費用與 AI 推估標示。 |
| [`test_page_reader_dates.py`](tests/test_page_reader_dates.py) | 網頁日期、公開 PDF 頁碼、轉址及掃描 PDF 處理。 |
| [`test_preference_estimate.py`](tests/test_preference_estimate.py) | AI 偏好估計的來源使用、主觀標示與不確定性。 |
| [`test_preference_explanation.py`](tests/test_preference_explanation.py) | 個人化說明的數值、方向與引用核對。 |
| [`test_preference_research.py`](tests/test_preference_research.py) | 偏好研究規劃、地點前提、搜尋與來源觀察。 |
| [`test_preferences.py`](tests/test_preferences.py) | 舊版偏好測試佔位檔；目前沒有測試案例。 |
| [`test_preflight.py`](tests/test_preflight.py) | Azure 各功能設定缺漏的檢查。 |
| [`test_recommendations.py`](tests/test_recommendations.py) | 推薦與地理鄰接參考資料的保守判斷。 |
| [`test_rule_drafting.py`](tests/test_rule_drafting.py) | PDF 資格規則草稿的逐字引用與不確定條款處理。 |
| [`test_school_detail.py`](tests/test_school_detail.py) | Step 5 詳情、比較、逐校研究與摘要。 |
| [`test_school_import.py`](tests/test_school_import.py) | 本機學校素材匯入、識別與 CLI 報告。 |
| [`test_school_information.py`](tests/test_school_information.py) | 學校公開來源、校區核對、事實擷取及保存。 |
| [`test_school_list_fit.py`](tests/test_school_list_fit.py) | 交換校清單列對個人條件的初步比對。 |
| [`test_school_summary.py`](tests/test_school_summary.py) | 中文摘要的引用、快取與不支持內容過濾。 |
| [`test_shared_sources.py`](tests/test_shared_sources.py) | 公開來源跨工作階段重用與私人資料隔離。 |
| [`test_source_trust.py`](tests/test_source_trust.py) | 來源連結分類、校方頁面相關性與素材入口辨識。 |
| [`test_speech.py`](tests/test_speech.py) | Speech 權杖交換、工作階段限制與錯誤回應。 |
| [`test_store.py`](tests/test_store.py) | SQLite 工作階段隔離、並行更新、檔案刪除與到期清理。 |
| [`test_translation.py`](tests/test_translation.py) | Translator 請求邊界、原文保留與譯文保存。 |
| [`test_web_rag.py`](tests/test_web_rag.py) | 私人與公開證據檢索、研究工作版本及來源核准。 |

## 從哪裡開始讀

1. 先看 [`api/main.py`](src/exangent/api/main.py) 找 API 入口，再看 [`api/routes/`](src/exangent/api/routes/) 找對應 HTTP 端點。
2. 路由會呼叫 [`services/`](src/exangent/services/) 執行流程；資格、分類與排序的判斷在 [`domain/`](src/exangent/domain/)。
3. 外部 API 呼叫集中在 [`adapters/azure/`](src/exangent/adapters/azure/)；SQLite 寫入集中在 [`adapters/store.py`](src/exangent/adapters/store.py) 與 [`adapters/school_store.py`](src/exangent/adapters/school_store.py)。

本機安裝與啟動指令、Azure 環境變數及資料保留說明請看[專案根目錄 README](../README.md)。
