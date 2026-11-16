# 前端五步驟 UI 驗收（固定資料）

日期：2026-11-16。範圍：React 前端與固定 API 回應；沒有執行即時 Azure 呼叫。

## 已檢查

- 五步驟狀態、已鎖定步驟說明、文件與訪談狀態恢復、返回修改、摘要確認、來源核准、資格補問、三類推薦與引用：`frontend` 元件及流程測試 43/43 通過。
- `npm run build` 通過。
- Playwright 桌面 1280×720 與手機 390×844：上傳頁、訪談頁、核對頁與手機 PDF 切換均可顯示。手機頁面沒有水平溢位（`scrollWidth = innerWidth = 390`）。
- 手機 PDF 預覽使用專案內 `docs/116exchangeschoollist-1022.pdf`，可在「學校列」與「原始 PDF」間切換；頁碼連結指向原始檔對應頁。
- 鍵盤 Tab 可聚焦流程導覽並顯示焦點框；模擬 `prefers-reduced-motion: reduce` 時，按鈕轉場為 `0s`。

畫面截圖：[桌面上傳](assets/frontend-desktop-upload.png)、[手機 PDF 預覽](assets/frontend-mobile-pdf.png)。

## 驗收邊界

本紀錄使用固定資料確認前端流程與畫面。文件解析、官方網頁研究、推薦品質及 Azure 權限／配額等即時服務結果另見 `2026-11-15-live-azure.md`，不能由本次 UI 驗收推定為通過。
