# Superpowers 計畫索引

目前已建立規格與五份分階段實作計畫，**尚未執行完任何一份 plan**。計畫中的勾選框維持未勾選；少量既有程式僅是骨架。

1. [設計規格](specs/2026-11-03-exchange-advisor-design.md)：固定申請事實、自由文字偏好、使用流程、API 契約與三態資格規則。
2. [Azure／NLP 技術對照](../azure-nlp-map.md)：每項服務的輸入輸出、課程對應、偏好文字處理與技術限制。
3. [01 基礎與 Azure 盤點](plans/2026-11-03-01-foundation.md)：使用階段、健康檢查、設定預檢與前端骨架。
4. [02 文件解析與核對](plans/2026-11-03-02-document-ingestion.md)：PDF 驗證、Document Intelligence 表格擷取、逐列核對。
5. [03 自由文字、官方網頁與 RAG](plans/2026-11-03-03-web-rag.md)：PII／NER、偏好草稿、Foundry 搜尋、向量檢索、引用問答。
6. [04 資格與排序](plans/2026-11-03-04-eligibility-ranking.md)：固定事實三態判定、鄰近國家地理指標、只對符合者排序。
7. [05 網站與 Demo](plans/2026-11-03-05-ui-demo.md)：偏好核對 UI、完整流程、20 分鐘展示、真實 Azure 驗收紀錄。

每份 plan 列出依賴介面、實作檔案、先失敗測試再最小實作的步驟，以及完成證據。執行順序為 01 → 02 → 03 → 04 → 05；03 與 04 的資料契約應在開始時再次核對。
