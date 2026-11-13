# Azure 服務與 NLP 技術對照（規劃）

本文件描述**預定**用途，並不代表相關 Azure 呼叫已完成或驗收。服務與部署是否可用，須在學生／試用額度內實際盤點。課程 [115-1 NLP 大綱](https://hospitable-top-f1b.notion.site/115-1-NLP-NCU-bc3419cb831a83ffb705016c703d5b5e) 列有語言服務、摘要、AI Agent 等主題，也註明進度可能調整；下表是**專題技術對應**，不宣稱每項已授課。

| 階段 | Azure 功能 | NLP／處理技術 | 輸入 → 輸出 | 在決策中的地位 |
| --- | --- | --- | --- | --- |
| 交換文件 | [Document Intelligence `prebuilt-layout`](https://learn.microsoft.com/en-us/azure/ai-services/document-intelligence/prebuilt/layout) | OCR、版面與表格結構擷取 | 上傳 PDF → 頁碼、段落、表格列、跨欄資訊 | 候選校與母校規則的**草稿**；保留原文，須逐列核對。 |
| 對話防護 | [Azure Language Text PII](https://learn.microsoft.com/en-us/azure/ai-services/language-service/personally-identifiable-information/overview) | 個資實體辨識與遮蔽 | 使用者回答原文 → 遮蔽文字與命中項目 | 原文會送至 PII 服務；送往 Agent 的遮蔽後內容可能仍含 GPA／考試成績，須於首題前告知。 |
| 地名辨識 | [Azure Language NER](https://learn.microsoft.com/en-us/azure/ai-services/language-service/named-entity-recognition/overview) | 命名實體辨識 | 對話文字 → 明確提及的國家、城市、組織候選 | 僅作草稿提示；「附近國家」沒有具名地點，NER 單獨無法理解完整意圖。 |
| 對話與偏好理解 | [Foundry Agent Service function calling](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/function-calling) ＋受控後端工具 | 逐題訪談、意圖／槽位擷取、語意解析、問題選擇 | PII 遮蔽後的回答 → 一題問題、固定事實與偏好草稿、待釐清欄位 | 使用者可跳過、修正、確認摘要；後端驗證狀態與欄位，模型不能設定資格或新增候選校。 |
| 官方來源發現 | [Foundry Agent Service Web Search](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/web-search) | 受控工具使用、查詢規劃 | 已核對的公開校名＋已確認偏好轉成的通用主題 → 帶 URL 的搜尋結果 | 只用於發現頁面；本使用階段確認官方來源並讀取網頁後才成為證據。查詢不含原句、個資、成績或預算數字。 |
| 長文閱讀 | [Azure Language extractive summarization](https://learn.microsoft.com/en-us/azure/ai-services/language-service/summarization/how-to/summarize?tabs=text-summarization) | 擷取式摘要 | 已取得的公開學校頁面文字 → 重要原句及位置 | 幫助瀏覽，**不**單憑摘要判資格；引用仍指向原頁。 |
| 檢索 | [Azure OpenAI embeddings](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/embeddings?view=foundry-classic) ＋本機 SQLite | 分段、向量化、餘弦相似度 | 私有 PDF 列＋獲本階段批准的共用官網片段＋問題 → 相關證據 | RAG 的檢索層；PDF 依使用階段隔離，公開官方頁面及向量跨階段共用，仍保留頁碼／URL、日期與版本。 |
| 回答 | Azure OpenAI chat deployment | RAG、證據約束生成、引用驗證 | 問題＋取回的證據 ID → 有引用的回答 | 每個事實須對得上證據；無足夠證據時回答「證據不足」。 |
| 資格與排序 | 本機規則引擎（非 Azure） | 三態規則判定、可解釋排序 | 已核對條件＋個人事實＋已確認偏好 → 符合／不符合／證據不足與排序 | LLM 可解釋，不可改寫規則結果。 |

## 與課程大綱的關係

| 大綱項目 | 本專題預定展示 | 狀態說明 |
| --- | --- | --- |
| 人事時地物擷取 | Azure Language NER 找出偏好文字中的具名國家／城市。 | 規劃中；「附近國家」這類語意需另外做意圖解析。 |
| 個人識別資訊擷取 | Azure Language Text PII 遮蔽偏好中的姓名、電話等。 | 規劃中；必須以假資料驗收。 |
| 文章摘要 | Azure Language 擷取式摘要協助閱讀公開學校頁面。 | 規劃中；摘要不可當資格證據。 |
| AI Agent & NLP | Foundry Agent Service 逐題訪談、呼叫受控函式工具研究已核對學校；RAG 引用 PDF 與已批准官網原文。 | 規劃中；搜尋結果仍要驗證官方來源，程式負責資格與排序。 |
| 情緒分析、健康資訊、語音、翻譯 | 首版未納入。 | 目前沒有必要的使用情境，不為對齊大綱而硬加。 |

對話狀態管理、結構化槽位擷取、embedding、RAG 是專題另外採用的 NLP／LLM 技術；大綱未逐項列出，不能宣稱老師已教過。

## 輸入分工

**對話蒐集固定申請事實，摘要可編輯：**母校、學位／年級、科系、GPA 數值與滿分制、托福／雅思／英檢等考試類型、總分／分項分數、考試日期；如官網規則要求，第二輪再問國籍與申請學期。使用者可跳過或修正；未確認的模型草稿不能成為資格事實。這些值由本機規則引擎比對，不能從偏好句子猜測或補齊。

**自由文字回答描述想要的生活與學習條件：**例如「我想交換的時候可以去附近國家玩，也希望生活費不要太高」或「想修 AI 課、城市有大眾運輸」。Agent 一次問一題，系統把原句留在該使用階段，產生可編輯的偏好草稿：`regional_travel=true`、`affordable_living=true`、`ai_courses=true` 等，並標出明確提及的國家、城市、金額、時間、否定詞與未釐清處。確認摘要前不研究或排序。

範例「我想交換的時候可以去附近國家」沒有指出要去哪一國，也沒有交通方式。系統應顯示「偏好：容易探索鄰近國家」並請使用者確認；確認後可將**地理鄰近**當作軟性偏好。規劃使用有版本與來源的 [Natural Earth 國界資料](https://www.naturalearthdata.com/downloads/50m-cultural-vectors/) 計算候選校所在國家的相鄰國家數，只當粗略地理指標，顯示具體國家與資料版本。交通、簽證、入境資格及實際旅費不能由「相鄰」推出；若學校國家不明或國界有爭議，此項不計分並說明原因。具名目的地或「火車 3 小時內」等要求，要另有可引用的距離／交通資料才能計分。

## 對話與證據資料流

```text
逐題對話 → 長度/格式檢查 → Azure Language PII＋NER
                         → 遮蔽後文字 → Foundry Agent／受控函式工具
                         → 可編輯的固定事實＋偏好摘要 → 使用者確認
上傳 PDF → 核對合作校及規則 ────────────────────────┘
確認摘要＋核對校單 → 最多 20 方案研究 → 共用官方公開頁面快取
                                     → 新發現條件 → 第二輪逐題補問
固定事實＋有效的母校／目標校證據 → 本機資格規則
已確認偏好＋符合資格的方案 → 本機排序 → LLM 引用說明
私有 PDF 片段＋本階段批准的共用官網片段 → SQLite 檢索 → RAG 引用問答
```

- 原始回答只保存在本機使用階段，會傳給 Azure Language 進行 PII／NER；送往 Foundry Agent 前須遮蔽 PII，但仍可能含 GPA／考試成績。首題前要明示此邊界；可跳過問題，相關資格保留資料不足。
- Azure Language PII 不是萬無一失。使用者在送出前可查看文字；系統應避免在日誌寫入原文或遮蔽前字串。Web Search 僅接收已核對公開校名與由已確認偏好轉成的通用主題，不接收原句、成績或預算數字。[Web Search 資料與費用說明](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/web-overview) 應在真實展示前盤點。
- 官網快取只保存公開頁面、正式 URL、學校識別、擷取日期、版本與向量；一般資訊 30 天，資格／期限／名額 24 小時。過期先重讀原 URL，失效再搜尋；本階段仍要各自確認來源。個人對話、摘要、PDF 與 PDF 向量在刪除／24 小時清理時移除，公開快取保留。
- 「旅遊方便」「生活費低」「有 AI 課」都是偏好，不是資格門檻。沒有可查核資料時顯示「此偏好缺少證據」，不猜測。
- 情緒分析、健康資訊擷取、語音與翻譯雖在課程大綱，這個專題首版沒有相符且必要的用途，故不列為必做功能。

## 驗收應展示的 NLP 步驟

1. 逐題對話中使用含具名國家與「附近國家」的回答，展示 NER 找到具名地點、Agent 解析旅行偏好，並在摘要中確認／修正或跳過。
2. 一句含姓名或電話的假回答，展示 PII 命中與送往 Agent 前的遮蔽；不記錄真實個資。
3. 一份交換 PDF，展示 Document Intelligence 的頁碼、跨欄與原文核對。
4. 一個問答，展示向量檢索的 PDF 頁與官方網頁 URL、回答引用與「證據不足」反例。
5. 展示資格規則與偏好排序分離：相同 GPA／語言成績不因偏好文字改變資格狀態。
6. 展示研究後第二輪補問，以及兩個使用階段命中同一公開官網快取；不同使用者的 PDF、對話與來源批准不共用。

真實 Azure 呼叫結果與固定資料測試分開記錄。[Foundry Web Search 官方文件](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/web-search) 明示使用會產生費用；其可用性和費用須依現有學生／試用額度先行檢查，不自動建立付費資源。
