# Superpowers 計畫索引

截至 2026-11-15，Plan 01–04 的本機實作與固定資料測試已完成；Plan 05 Tasks 1–2 的訪談、摘要核對與 PDF 學校列審閱 UI 也已完成。Plan 02 的真實 Azure PDF 表格核對，以及 Plan 05 Tasks 3–5 的研究／推薦／問答 UI、文件與 Demo／真實服務驗收仍待執行；固定資料測試不代表 Azure 實際服務已驗收。

- Plan 03：對話 Agent、共用官網與 RAG 的後端已完成固定資料驗證。
- Plan 04：資格三態判定、證據覆蓋、鄰國訊號、偏好排序與推薦 API 已在目前 HEAD；Backend 全套測試為 239 passed，另有一則 Starlette deprecation warning。
- Plan 05：Tasks 1–2 已完成於目前工作區，包含 session、逐題訪談、可編輯摘要，以及 PDF 上傳、候選列編輯／移除、歧義與重複提醒、來源頁連結和明確確認；前端 23 個固定資料測試與 production build 通過。Tasks 3–5 仍待執行，真實 Azure 驗收尚未進行。

1. [設計規格](specs/2026-11-03-exchange-advisor-design.md)：逐題訪談、摘要確認、共用官網快取、API 契約與三態資格規則。
2. [Azure／NLP 技術對照](../azure-nlp-map.md)：每項服務的輸入輸出、課程對應、對話與 RAG 的資料邊界。
3. [01 基礎與 Azure 盤點](plans/2026-11-03-01-foundation.md)：使用階段、健康檢查、設定預檢與前端骨架。
4. [02 文件解析與核對](plans/2026-11-03-02-document-ingestion.md)：PDF 驗證、Document Intelligence 表格擷取、逐列核對。
5. [03 對話 Agent、共用官網與 RAG](plans/2026-11-03-03-web-rag.md)：PII／NER、逐題訪談、共用公開頁面、受控搜尋、向量檢索與引用問答。
6. [04 資格與排序](plans/2026-11-03-04-eligibility-ranking.md)：確認後的固定事實三態判定、研究後補問、鄰近國家地理指標、只對符合者排序。
7. [05 網站與 Demo](plans/2026-11-03-05-ui-demo.md)：對話／摘要／研究 UI、兩階段補問、雙使用階段快取展示、真實 Azure 驗收紀錄。

每份 plan 列出依賴介面、實作檔案、先失敗測試再最小實作的步驟，以及完成證據。執行順序為 01 → 02 → 03 → 04 → 05；開始 Plan 05 時仍應再次核對 03 與 04 的資料契約。
