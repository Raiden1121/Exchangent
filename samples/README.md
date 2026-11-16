# 示範資料

本專題使用國立中央大學 116 學年度的兩份交換申請 PDF：

| 文件 | 專案內檔案 | 用途 |
| --- | --- | --- |
| 交換簡章 `116exchangenotice.pdf` | [`docs/116exchangenotice.pdf`](../docs/116exchangenotice.pdf) | 母校申請條件、校級規則與說明。 |
| 交換學校清單 `116exchangeschoollist-1022.pdf` | [`docs/116exchangeschoollist-1022.pdf`](../docs/116exchangeschoollist-1022.pdf) | 合作校、名額、學期及原始列內容。 |

兩份檔案都與原始 Downloads 副本比對過 SHA-256：

- `116exchangenotice.pdf`: `2503f05463954cf222108578442f5b4dc85ca1c231539341f7f11e7c2f00a303`
- `116exchangeschoollist-1022.pdf`: `cb248b65a4a6533732d2afa26d83cd968df70528091646e4461869090e5299db`

## 本機畫面操作

1. 先在「交換目標訪談」回答或略過問題，檢查並確認摘要中的固定申請事實與自由文字偏好。
2. 在「交換文件」上傳上述兩份 PDF。請注意每階段最多 5 份、每份 10 MiB、總頁數 50 頁的限制。
3. 逐列與 PDF 原文核對合作校清單，修正擷取欄位並勾選要納入研究的列；只有按下「儲存核對結果」的確認列才成為候選學校。
4. 開始官網研究，檢查研究進度、頁面日期和來源網域；由使用者核准來源後，才用於資格檢查及問答。
5. 若官網條件要求補充 GPA 制度、考試級別或其他事實，回到訪談回答或略過。推薦結果分列符合、資料不足及不符合，並保留規則檢查與引用。
6. 問答引用可打開 PDF 頁碼或官方 URL。無法由本階段核准來源支持的問題應顯示「證據不足」。

## Azure 與測試邊界

有效 PDF 可在 Azure 停用時保存到本機，但不會因此取得版面擷取結果。啟用 Document Intelligence 後，分析結果仍需使用者對照原始 PDF；固定資料 fixture 通過只驗證程式契約，不代表 Azure 已正確解析這兩份文件。Plan 02 的真實 Document Intelligence 逐列核對仍需另行完成並記錄。

展示前依根目錄 [`.env.example`](../.env.example) 設定資源，並先閱讀 [README 的 Azure 資料流與費用界線](../README.md#資料流費用與保留期限)。使用假姓名、假聯絡方式和假成績，不送入真實個資。Foundry Web Search 會向 Grounding with Bing 傳送由已核對學校名稱及一般主題組成的查詢，可能產生額外費用且適用外部服務條款；額度、權限及資料政策未確認時保持 `AZURE_ENABLED=0`。

固定資料自動測試與實際 Azure 操作須分開記錄。20 分鐘流程見 [`docs/demo-script.md`](../docs/demo-script.md)。截至 2026-11-15，Task 5 的 live 預檢因本機 Azure 設定與登入不存在而標記為 **blocked**；沒有呼叫 Azure，也沒有把兩份 PDF 上傳至雲端。細節、fixture 測試和重啟條件見[本次 acceptance 記錄](../docs/acceptance/2026-11-15-live-azure.md)。

## 附帶的地理鄰接資料

「附近國家」示範訊號使用離線固定版 Natural Earth Admin 0 Countries 1:50m（5.1.1），來源：<https://www.naturalearthdata.com/downloads/50m-cultural-vectors/>。使用的 ZIP SHA-256 為 `5fed433373581fa648920435f937d95f2d3c0200e067409c6478dcdf1b853139`；衍生國家鄰接資料和重建方式見 [`backend/src/exangent/data/README.md`](../backend/src/exangent/data/README.md)。

此訊號以國家全域幾何彙整，可能包含海外領地，不是校區位置或距離；它只是粗略陸地鄰接代理，不能證明實際路線、簽證、入境資格或旅行費用可行，也不參與資格判定。
