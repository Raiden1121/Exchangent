# Azure 服務與 NLP 技術對照

本文依目前程式整理各服務用途與資料邊界。adapter 和 fixture 測試已存在，不代表 Azure 資源、部署、權限或額度可用。2026-11-15 live 預檢因本機缺少 Azure 設定而受阻，沒有發出 Azure 請求；逐項狀態見[獨立 acceptance 記錄](acceptance/2026-11-15-live-azure.md)。課程大綱列出的主題可能調整；本表說明的是專題採用方式，不宣稱每項都已授課。

## 功能對照與狀態

| 階段 | Azure 服務／本機元件 | NLP／處理技術 | 輸入 → 輸出 | 專題中的角色與目前狀態 |
| --- | --- | --- | --- | --- |
| 交換文件 | [Azure AI Document Intelligence `prebuilt-layout`](https://learn.microsoft.com/en-us/azure/ai-services/document-intelligence/prebuilt/layout) | OCR、版面與表格結構擷取 | PDF → 頁碼、文字、表格列、跨列／欄資訊 | 提供候選校與母校規則的草稿；保留來源頁碼與原文並由使用者核對。adapter 與合成結果測試存在；尚未以 Azure 解析並人工比對兩份 NCU 原始 PDF。 |
| 個資防護 | [Azure Language Text PII](https://learn.microsoft.com/en-us/azure/ai-services/language-service/personally-identifiable-information/overview) | PII 偵測與遮蔽 | 使用者回答 → 遮蔽文字與命中位置／類別 | 在送入訪談 Agent 前遮蔽回答。遮蔽不保證抓到所有個資，原文在呼叫前會顯示資料告知。adapter 使用 `disable_service_logs=True`；真實服務結果未驗收。 |
| 地名與實體 | [Azure Language NER](https://learn.microsoft.com/en-us/azure/ai-services/language-service/named-entity-recognition/overview) | 命名實體辨識 | PII 遮蔽後文字 → 地點、組織、技能等候選實體 | 僅作偏好理解的輸入線索；「附近國家」需要語意理解，NER 單獨不會推出目的地。adapter 有 fixture 測試；真實 Azure 結果未驗收。 |
| 逐題訪談 | [Microsoft Foundry Agent function calling](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/function-calling) ＋後端驗證 | 結構化槽位擷取、工具呼叫、對話狀態管理 | PII 遮蔽後回答與既有草稿 → 一個下一題、事實更新、偏好草稿與未解欄位 | Agent 每回合只能提出一個結構化建議；後端決定狀態、允許的欄位及摘要修訂，Agent 不能新增候選校或判資格。接線與 adapter 測試存在；實際部署未驗收。 |
| 官網發現 | [Foundry Agent Web Search](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/web-search) | 受控搜尋工具呼叫、URL citation 擷取 | 已核對的公開學校名稱＋固定的一般主題 → 網址與標題 | 只用於找候選官方頁面；頁面還要安全讀取、驗證網域並由本工作階段核准。程式限制每個候選的搜尋呼叫；fixture 測試不代表 Bing grounding 的即時結果或額度。 |
| 官網長文提示 | Azure Language extractive summarization | 擷取式摘要、原文位置對照 | 已讀取的公開網頁片段 → 原文句子、偏移位置及顯示摘要 | 只在問答引用中作輔助顯示；答案引用仍必須對應原始證據，不使用摘要決定資格。adapter 接線與 fixture 測試存在；服務可用性未驗收。Microsoft 的[Foundry SDK／端點總覽](https://learn.microsoft.com/en-us/azure/foundry/how-to/develop/sdk-overview)目前將 summarization 列入需規劃遷移的 retiring Language 功能，故不保證真實展示時仍可使用。 |
| 語意檢索 | [Azure OpenAI embeddings](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/embeddings) ＋本機 SQLite | 分段、embedding、餘弦相似度 | 私有 PDF 列、已核准的公開網頁片段與提問 → 相關證據片段 | 私有 PDF 向量依 session 隔離；公開頁面版本和向量跨 session 重用，來源核准仍按 session 隔離。不使用 Azure AI Search。adapter 與固定向量測試存在；真實 embedding 部署未驗收。 |
| 證據回答 | Azure OpenAI chat deployment ＋本機引用驗證 | RAG、結構化 claim、引用檢查 | 使用者問題＋取回證據 → 有頁碼／URL 的回答，或 `insufficient_evidence` | 回答不得只靠模型信心；後端要求事實 claim 能在引用片段中找到支持，沒有足夠資料時拒答。fixture 已驗證契約，尚未驗收真實模型回答品質。 |
| 資格與排序 | 本機規則引擎，不呼叫 Azure | 三態規則判定、可解釋偏好排序 | 確認事實、已核對母校規則、有效主辦校來源與偏好 → eligible／unknown／ineligible 及排序 | 固定規則產生資格狀態；已確認偏好只排序 eligible 項目。資料不足、來源過期、衝突或未核准時維持 unknown。 |

## 資料流

```text
使用者回答原文 ──→ Azure Language PII ──→ 遮蔽文字＋NER ──→ Foundry Agent
                                                           │
PDF ──→ 本機格式／頁數驗證 ──→ Azure Document Intelligence ──→ 使用者核對
                                                           │
確認摘要＋已核對合作校 ──→ 後端固定研究主題 ──→ Foundry Web Search
                                         └────→ 安全讀取＋本次來源核准
私有 PDF 片段／核准官網片段 ──→ Azure OpenAI embeddings ──→ 本機 SQLite 向量
問題＋取回證據 ──→ Azure OpenAI chat ──→ 後端引用驗證 ──→ 有引用回答／證據不足
固定申請事實＋完整有效規則 ──→ 本機資格規則 ──→ 依確認偏好排序
```

## Azure Web Search 資料與費用界線

Foundry Agent Web Search 使用 Grounding with Bing。Microsoft 文件指出它有額外費用；傳送至該 grounding 服務的資料適用其獨立條款與 Microsoft Privacy Statement，且資料會流到 Azure 合規及地理邊界之外，Microsoft Data Protection Addendum 不適用於這部分資料。啟用前應閱讀最新的[工具說明](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/web-search)與[資料處理說明](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/web-overview)，在 Azure Portal 確認可用權限、訂閱額度與費用；本專題不自動建立付費資源。

後端只從已核對的公開學校名稱與固定一般主題組成搜尋輸入，不把個人原句、PII、成績、數字預算或 PDF 文字送去 Web Search。這不代表其他 Azure 服務不會收到必要的工作資料：回答原文會交給 Language 做 PII／NER，PDF 內容會交給 Document Intelligence，遮蔽文字和回答證據仍可能送到 Agent／Azure OpenAI。遮蔽可能不完整，首題前的資料告知不可省略，展示應使用假個資。

## 本機保存、共用與到期

- 本機 SQLite 保存 session 私有的回答、摘要、候選校、來源核准、研究工作與 PDF 向量；PDF 檔存於 `.local/uploads/`。
- 使用者刪除工作階段或 session 到期時，私有資料列與上傳檔案移除；共用官方頁面版本及其向量不跟著刪除。
- 新 session 可以命中相同的公開頁面快取，但必須再次核准該來源。共用快取不包含其他 session 的回答、摘要、PDF 或來源核准。
- session 自建立後 24 小時到期。API 啟動時立即清理，執行期間每 60 秒掃描；後端停止時清理會在下次啟動進行。

## 與課程 NLP 主題的對照

| 課程主題 | 專題展示 | 界線 |
| --- | --- | --- |
| 人事時地物擷取 | Azure Language NER 對遮蔽後回答找出具名地點／組織候選。 | NER 是線索，不理解未具名的「附近國家」完整意圖。 |
| 個人識別資訊 | Azure Language Text PII 偵測並遮蔽假姓名、假電話。 | PII 不是完整隱私保證；不使用真實個資。 |
| 摘要 | Azure Language extractive summarization 顯示官網原文的句子摘錄。 | 僅是瀏覽輔助，不作資格依據，也不能取代原文引用。 |
| AI Agent 與 NLP | Foundry Agent 一次提出一題並回傳受限結構；後端驗證欄位和狀態。 | Agent 不具資格決定權，也不能自行加入學校。 |
| 語意檢索與 RAG | Azure OpenAI embedding＋本機 SQLite，再以 Azure OpenAI chat 產生受引用回答。 | 私有 PDF 向量依 session 隔離；未找到證據時需回答證據不足。 |
| 情緒分析、健康資訊、語音、翻譯 | 首版沒有必要使用情境，未納入展示。 | 不為了對齊大綱而宣稱實作。 |

對話狀態管理、結構化槽位擷取、embedding、RAG 與確定式 eligibility 是專題採用的技術；不能據此宣稱課程已逐項教授。逐段展示流程與講稿見 [`docs/demo-script.md`](demo-script.md)。真實 Azure 使用結果應依 Plan 05 Task 5 另行記錄。
