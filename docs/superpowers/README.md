# Superpowers 計畫索引

截至 2026-11-16，五步驟網站已接上訪談、文件核對、官網研究、資格推薦與引用問答。訪談首題為自由自介，缺漏追問由 Agent 產生並經後端驗證。2026-11-16 以獨立暫存工作階段重跑 Azure Language＋Foundry 合成自介，API 無錯誤並進入下一題，但 Agent 當次只擷取年級與交換時間，未達多欄擷取的完整雲端驗收；另曾有本機 DNS 無法解析 Language 端點的嘗試。隨後以真實 Azure 服務測試「學士」短答，後端清除 Agent 過期的下一題欄位、捨棄沒有本題證據的舊偏好，並成功保存學位。PDF 解析、官網研究、推薦與完整瀏覽器流程尚未完成同等的真實服務驗收。本機回歸目前為後端 273 passed／9 個既有失敗、前端 20 passed／25 個既有介面測試失敗，前端 production build 通過；詳細現況以實際測試輸出為準。

- Plan 03：對話 Agent、共用官網與 RAG 的後端已完成固定資料驗證。
- Plan 04：資格三態判定、證據覆蓋、鄰國訊號、偏好排序與推薦 API 已存在於目前工作區；全套測試仍有上述既有失敗。
- Plan 05：網站主流程已接線，仍需修復舊介面測試並完成 PDF、研究、推薦及瀏覽器驗收。訪談自由自介的新增焦點測試與合成 Azure 呼叫已通過。

1. [設計規格](specs/2026-11-03-exchange-advisor-design.md)：逐題訪談、摘要確認、共用官網快取、API 契約與三態資格規則。
2. [Azure／NLP 技術對照](../azure-nlp-map.md)：每項服務的輸入輸出、課程對應、對話與 RAG 的資料邊界。
3. [01 基礎與 Azure 盤點](plans/2026-11-03-01-foundation.md)：使用階段、健康檢查、設定預檢與前端骨架。
4. [02 文件解析與核對](plans/2026-11-03-02-document-ingestion.md)：PDF 驗證、Document Intelligence 表格擷取、逐列核對。
5. [03 對話 Agent、共用官網與 RAG](plans/2026-11-03-03-web-rag.md)：PII／NER、逐題訪談、共用公開頁面、受控搜尋、向量檢索與引用問答。
6. [04 資格與排序](plans/2026-11-03-04-eligibility-ranking.md)：確認後的固定事實三態判定、研究後補問、鄰近國家地理指標、只對符合者排序。
7. [05 網站與 Demo](plans/2026-11-03-05-ui-demo.md)：對話／摘要／研究 UI、兩階段補問、雙使用階段快取展示、真實 Azure 驗收紀錄。
8. [自由自介與缺漏追問設計](specs/2026-11-16-free-introduction-interview-design.md)及[實作計畫](plans/2026-11-16-free-introduction-interview.md)：首題多欄擷取、後續缺漏追問與逐欄修正。
9. [Agent 依缺漏資料追問設計](specs/2026-11-16-agent-guided-interview-questions-design.md)及[實作計畫](plans/2026-11-16-agent-guided-interview-questions.md)：Agent 選欄位與措辭，後端驗證並限一次問題修正。

每份 plan 列出依賴介面、實作檔案、先失敗測試再最小實作的步驟，以及完成證據。執行順序為 01 → 02 → 03 → 04 → 05；開始 Plan 05 時仍應再次核對 03 與 04 的資料契約。
