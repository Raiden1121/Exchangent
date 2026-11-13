# Superpowers 計畫索引

已完成 Plan 01 的 Task 1–3，以及 Plan 02 的 Task 1–3 本機實作與固定資料測試；Plan 02 的真實 Azure 表格核對待執行。Plans 03–05 尚未實作。以下是後續的對話式 Agent 與共用公開資料規劃，不代表功能已上線。

1. [設計規格](specs/2026-11-03-exchange-advisor-design.md)：逐題訪談、摘要確認、共用官網快取、API 契約與三態資格規則。
2. [Azure／NLP 技術對照](../azure-nlp-map.md)：每項服務的輸入輸出、課程對應、對話與 RAG 的資料邊界。
3. [01 基礎與 Azure 盤點](plans/2026-11-03-01-foundation.md)：使用階段、健康檢查、設定預檢與前端骨架。
4. [02 文件解析與核對](plans/2026-11-03-02-document-ingestion.md)：PDF 驗證、Document Intelligence 表格擷取、逐列核對。
5. [03 對話 Agent、共用官網與 RAG](plans/2026-11-03-03-web-rag.md)：PII／NER、逐題訪談、共用公開頁面、受控搜尋、向量檢索與引用問答。
6. [04 資格與排序](plans/2026-11-03-04-eligibility-ranking.md)：確認後的固定事實三態判定、研究後補問、鄰近國家地理指標、只對符合者排序。
7. [05 網站與 Demo](plans/2026-11-03-05-ui-demo.md)：對話／摘要／研究 UI、兩階段補問、雙使用階段快取展示、真實 Azure 驗收紀錄。

每份 plan 列出依賴介面、實作檔案、先失敗測試再最小實作的步驟，以及完成證據。執行順序為 01 → 02 → 03 → 04 → 05；03 與 04 的資料契約應在開始時再次核對。
