# Superpowers 計畫索引

截至 2026-11-17，本機固定資料回歸為 backend `557 passed`、frontend `86 passed`；ruff、前端 production build 與 `git diff --check` 通過。Step 4／5 的固定 API 回應亦完成 375px 瀏覽器檢查。這些結果不代表 Azure 搜尋、原始 Drive 資料或真實前後端流程已驗收。2026-11-16 曾以獨立暫存工作階段呼叫 Azure Language＋Foundry 測試合成訪談文字；Agent 當次只擷取部分欄位，後續對「學士」短答的測試則成功保存學位。雲端驗收細節仍應依各 acceptance 記錄查看。

- Plan 03：對話 Agent、共用官網與 RAG 的後端有固定資料測試；即時搜尋與雲端服務仍須依各階段紀錄驗收。
- Plan 04：正式資格三態判定、證據覆蓋、鄰國訊號、偏好排序與推薦 API 保持相容；Step 4 的本校初排另見 2026-11-17 計畫。
- Plan 05：網站主流程與本機完整前端回歸通過；真實 PDF 解析、Azure 研究與推薦仍須另行驗收。

1. [設計規格](specs/2026-11-03-exchange-advisor-design.md)：逐題訪談、摘要確認、共用官網快取、API 契約與三態資格規則。
2. [Azure／NLP 技術對照](../azure-nlp-map.md)：每項服務的輸入輸出、課程對應、對話與 RAG 的資料邊界。
3. [01 基礎與 Azure 盤點](plans/2026-11-03-01-foundation.md)：使用階段、健康檢查、設定預檢與前端骨架。
4. [02 文件解析與核對](plans/2026-11-03-02-document-ingestion.md)：PDF 驗證、Document Intelligence 表格擷取、逐列核對。
5. [03 對話 Agent、共用官網與 RAG](plans/2026-11-03-03-web-rag.md)：PII／NER、逐題訪談、共用公開頁面、受控搜尋、向量檢索與引用問答。
6. [04 資格與排序](plans/2026-11-03-04-eligibility-ranking.md)：確認後的固定事實三態判定、研究後補問、鄰近國家地理指標、只對符合者排序。
7. [05 網站與 Demo](plans/2026-11-03-05-ui-demo.md)：對話／摘要／研究 UI、兩階段補問、雙使用階段快取展示、真實 Azure 驗收紀錄。
8. [自由自介與缺漏追問設計](specs/2026-11-16-free-introduction-interview-design.md)及[實作計畫](plans/2026-11-16-free-introduction-interview.md)：首題多欄擷取、後續缺漏追問與逐欄修正。
9. [Agent 依缺漏資料追問設計](specs/2026-11-16-agent-guided-interview-questions-design.md)及[實作計畫](plans/2026-11-16-agent-guided-interview-questions.md)：Agent 選欄位與措辭，後端驗證並限一次問題修正。
10. [Step 4 適配排名／Step 5 學校詳情設計](specs/2026-11-17-step4-ranking-step5-school-details-design.md)及[實作計畫](plans/2026-11-17-step4-ranking-step5-school-details.md)：全部已選學校自動初排、各國學校資料索引、前 10 介紹卡片、可展開完整排名與單校詳情。**2026-11-17 本機實作及固定資料回歸完成；原始 Drive 資料、即時 Azure 與實際 session 操作待驗收。**
11. [Step 4／5 固定資料驗收](../acceptance/2026-11-17-step4-step5-fixtures.md)：記錄本次 PDF hash／頁數、測試數、窄螢幕操作與尚未執行的外部資料驗收。

每份 plan 列出依賴介面、實作檔案、先失敗測試再最小實作的步驟，以及完成證據。執行順序為 01 → 02 → 03 → 04 → 05；開始 Plan 05 時仍應再次核對 03 與 04 的資料契約。
