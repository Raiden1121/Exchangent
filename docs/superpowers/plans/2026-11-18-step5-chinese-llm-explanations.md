# Step 5 中文 LLM 說明實作計畫

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**目標：**Step 5 的主題摘要與研究對話都以有來源依據的繁體中文說明，並清楚呈現摘要缺口與原文。

**架構：**保留現有 Azure 結構化輸出、學校事實、證據 ID 與來源索引。放寬聊天的逐字摘錄要求，改為繁中改寫並核對引用 ID、數字、幣別及受限資格主張；摘要則區分來源不足、LLM 不可用、生成失敗和引用驗證失敗。前端將主題卡改成單欄，讓原文可在同一主題下展開查看。

**技術：**Python、FastAPI、Pydantic、React、TypeScript、Vite。

**設計文件：**docs/superpowers/specs/2026-11-18-step5-chinese-llm-explanations-design.md

## 全域限制

- 僅依目前已核對來源改寫；不得捏造數字、幣別、日期、課程或申請資格。
- 保留現有引用 ID、來源索引、逐校解鎖與 Step 4 行為。
- 使用目前工作樹並保留既有未提交變更；不啟動或重啟 backend，不提交或暫存變更。
- 本次不新增或執行測試；以程式檢閱、型別／lint、前端 production build 與 diff 檢查驗證。

## 檢閱焦點

- 英文來源可以回答中文問題：回答應為繁體中文，且引用 ID 必須屬於本次檢索資料。
- 改寫答案新增來源未提供的數字、幣別、日期或受限資格主張時，應回覆證據不足。
- 缺少主題來源、Azure 未設定、LLM 未回覆、LLM 內容未通過驗證，畫面需能區分。
- 後端接受的 221–240 字繁中摘要不應被前端隱藏。
- 多主題以 DOM 順序單欄呈現，且每張卡可展開檢視帶來源索引的原文。

---

### 工作 1：繁中來源改寫與聊天回答核對

**檔案：**
- 修改：backend/src/exangent/adapters/azure/openai_client.py
- 修改：backend/src/exangent/services/answering.py

**介面：**
- 保留 generate_grounded_answer(question, evidence) 與 AnsweringService.answer 的現有輸入輸出。
- LLM 每段回答仍須回傳一個或多個原始 evidence_id；後端仍負責產生使用者可點的來源編號。

- [x] 將系統提示改為繁體中文、短句、忠於引用原文，要求保留數字與幣別，不逐字複製整句。
- [x] 驗證每個 evidence_id 均存在，至少有一個繁中文字，數字／幣別均出現在所引來源，且不出現肯定式資格、錄取或簽證保證。
- [x] 引用 ID 或內容核對失敗時，保留既有「證據不足」回應；不要把未核對的回答送進對話歷史。

### 工作 2：主題摘要原因與引用核對

**檔案：**
- 修改：backend/src/exangent/adapters/azure/school_summarizer.py
- 修改：backend/src/exangent/domain/school_summary.py
- 修改：backend/src/exangent/services/school_summary.py
- 修改：backend/src/exangent/services/school_detail.py

**介面：**
- SchoolSummaryResult 新增可序列化的 failure_reason 與逐欄 issues；保留既有 status、sections、missing_fields。
- DETAIL_SUMMARY_VERSION 更新，使舊版摘要不會被誤當成本次繁中說明。
- 深入研究活動摘要事件記錄可辨識的中文原因；不改動研究與來源檢索 API。

- [x] 明確區分沒有可用來源、Azure 未設定／不可用、LLM 未產生摘要，以及摘要未通過欄位與引用核對。
- [x] 逐欄保留未產生或未通過驗證的原因；已通過的主題仍可顯示。
- [x] 加強提示要求繁體中文說明，只保留必要原文專有名詞，不新增事實。

### 工作 3：單欄主題卡、繁中摘要與原文入口

**檔案：**
- 修改：frontend/src/api/client.ts
- 修改：frontend/src/components/SchoolDetail.tsx
- 修改：frontend/src/style.css

**介面：**
- SchoolDetailResponse.detail_summary 接收後端 failure_reason 與 issues。
- SchoolDetail 維持現有來源連結與研究活動資料。

- [x] 統一前後端 240 字摘要上限，避免已驗證摘要被前端隱藏。
- [x] 有來源但摘要缺失時，依原因顯示可理解的繁中狀態；無來源時維持明確缺口。
- [x] 每個主題卡提供可展開原文與來源入口；摘要引用仍連到同一來源索引。
- [x] 將主題卡改為單欄，並調整對話氣泡寬度與行距，方便閱讀長回答。

### 工作 4：非測試驗證與差異檢閱

**檔案：**
- 檢閱：上述 backend、frontend 檔案與本計畫。

- [x] 對本次修改的 backend 檔案執行 Ruff、frontend production build 與 git diff --check；不執行測試。
- [x] 檢視差異，確認未改動 Step 4 排名、來源搜尋範圍、費用估算、資格判定或其他既有未提交工作。
- [x] 回報程式檢查與 build 證據；說明未執行測試、未啟動 backend，且實際 Azure／瀏覽器回應尚未驗證。

> 檢查紀錄：修改檔案的 Ruff 與前端 build 通過。全 backend Ruff 另外回報既有的 documents.py 匯入排序問題，未修改該無關檔案。
