# Step 4／5 固定資料驗收紀錄（2026-11-17）

> 下方原始紀錄保留當時的驗收快照。頁尾「選校比較與深入探索改版增補」記載本次改版的最新結果。

## 驗收範圍

本次驗證涵蓋程式契約、固定 PDF／API 替身、前端測試與 production build。測試不啟動 backend、不呼叫 Azure，也不代表公開網頁資料已由人工確認。

## 固定資料與結果

| 固定資料 | SHA-256 | 頁數／年份 | 驗證結果 |
| --- | --- | --- | --- |
| [`116exchangenotice.pdf`](../116exchangenotice.pdf) | `2503f05463954cf222108578442f5b4dc85ca1c231539341f7f11e7c2f00a303` | 9 頁 | 保存為本校簡章固定來源；資格規則仍由經核對的本校規則測試驗證。 |
| [`116exchangeschoollist-1022.pdf`](../116exchangeschoollist-1022.pdf) | `cb248b65a4a6533732d2afa26d83cd968df70528091646e4461869090e5299db` | 7 頁 | 讀出 207 個 URI；207 個網域皆為 `drive.google.com`，且分類器全部回報 `material_portal`，不當成交換校官網。 |
| 測試生成 `France/UTT/Factsheet 2026-27.pdf` | `5482e39221c9b16f52dc4af00026f2b3fe96bd5fcb63d3652f63ce3cfe669eba` | 2 頁；明示 `2026-2027` | 臨時目錄生成、不含私人原檔；測試比對頁碼、年份與內容雜湊。 |
| 測試生成 `France/UTT/factsheet-sample.pdf` | `a86a11a40fef2aaf48726eca6de7b164324a01b1241846d7ffdaa3ecd96a982a` | 2 頁；明示 `2025-2026` | 測試學校中英文別名及學年解析。 |
| 測試生成 `Japan/UTT/Factsheet.pdf` | `e967b47f6cf201b47b189896b0ba9d8210559f9e9ece774b87b7d395c529a623` | 1 頁；沒有明示年份 | 測試國家分類隔離；不以檔案修改日期推定年份。 |

PDF 樣本由 [`test_school_import.py`](../../backend/tests/test_school_import.py) 在暫存目錄產生，原始測試 PDF 不放入 Git。`test_source_trust.py` 直接讀取交換學校清單 PDF，確認其 207 個連結均屬於資料入口。

固定探索測試以 22 筆已勾選方案建立 21 所學校（其中同一所學校有兩個方案），驗證工作自動分為 `[20, 1]`、前 10／完整 21 所、同校方案整合、來源頁碼與資料年份，以及權重更新後不重新研究。無資料、研究部分失敗、本校條件不符／未知與補充路徑由對應服務及 UI fixture 測試覆蓋。交換校官方限制後續核對不符時，另有回歸測試確認 Step 4 原名次不變並顯示警示。

依畫面回饋補測：多校名額清單不觸發全校規則擷取；舊 session 中誤存的清單列內語言限制在讀取時排除；混合文件中獨立的本校規則仍保留。Step 2 不要求申請者逐條分類，也不在每列重複顯示 Drive 資料入口；Step 4 的系統解析缺口不導向 Step 3 作無效補問，內部問題代碼轉為可讀說明。

Step 4 搜尋進度再以 93 所固定候選測試：每批最多 20 所、同時最多研究 2 所，第一所完成後即可讀到介紹與新版排名快照；過期工作從已完成學校續跑。另測試多頁簡介並列、過期／互相衝突的課程與費用保留提醒且不計分、缺少課程或住宿時繼續搜尋、同日無結果不重複搜尋，以及持續 HTTP 429 不當成永久無資料。搜尋服務失敗和查無可核對內容分開記錄。缺本校公告時僅顯示學校介紹與前往上傳步驟的單一公告補充入口，不宣稱前 10 名為零所符合學校，也不在每張卡片重複相同的本校資格警示。

## 測試與建置

| 檢查 | 結果 |
| --- | --- |
| Backend `.venv/bin/pytest -q backend/tests`（根目錄） | `589 passed`；1 個 Starlette／httpx 相容性棄用警告。 |
| Backend `cd backend && .venv/bin/ruff check src tests` | 通過。 |
| Frontend `npm test -- --run` | `16` 個測試檔、`96 passed`。 |
| Frontend `npm run build` | TypeScript 與 Vite production build 通過；Lucide 依賴有 `use client` 指令忽略提示。 |
| `git diff --check` | 通過。 |
| Step 5 瀏覽器固定回應檢查 | 375px viewport 時 document/body 寬度皆為 375px；Tab 進入來源連結、問題欄及啟用的送出鈕，Enter 可提交限校問題。無資料時顯示「證據不足」，交換校限制不符警示保留。 |

瀏覽器檢查使用前端本機 preview 頁與固定 `fetch` 替身，之後已移除 preview 檔案；未啟動 backend 或發出 Azure 請求。

## 尚未驗收

- 提供的[法國學校 Drive 資料夾](https://drive.google.com/drive/folders/1yWHWKsAz6GC5RgSFK8-pjmYY_ygw5U-F)原始 PDF 本次未下載；上表法國／日本檔案是合成固定樣本，不能代表 Drive 原始內容、實際頁碼或資料品質已驗收。
- 提供的[多國學校 Drive 資料夾](https://drive.google.com/drive/u/1/folders/1-LEY07r8C1l-LmwfRNXtcPzSVd5wHE4A)亦未整批下載或匯入。測試只以法國與日本目錄 fixture 驗證多國分類、名稱對應、頁數、SHA-256、資料年份與未配對報告。
- Azure 搜尋、公開網頁相關性與日期品質、即時 ECB／臺銀取價及真實瀏覽器前後端流程尚未驗收。
- 尚待管理者在本機下載並解壓資料夾，執行 [`samples/README.md`](../../samples/README.md) 的匯入指令，查看未配對報告，再以測試之外的真實 session 操作 Step 2 → Step 5。即時 Azure 驗收須另行確認設定、權限與費用後執行。

## 選校比較與深入探索改版增補

本節以 2026-11-17 新版 Step 4／5 為準，取代上方「缺本校公告不排序」、「Step 5 僅單校」及「真實瀏覽器流程尚未驗收」的舊敘述。缺本校公告且有 Step 3 已確認偏好時，Step 4 顯示偏好探索排序與獨立的「資格待核對」；沒有偏好時為無分數的穩定清單。補入本校公告後按本校條件先篩。勾選最多五校後，Step 5 批次分主題研究並提供每校獨立對話。

固定資料回歸覆蓋：缺公告／有公告／無偏好的排序模式、五校原子名額與重試、選校版本更新、同校對話接續及跨校隔離、資料版本隔離、Toruń「不含房租」部分價格、快取活動文案、主題獨立查詢、來源原文與頁碼。活動面板會區分完整月費、部分價格、未找到及搜尋失敗；部分價格不計入預算排名。

另以隔離 SQLite 與固定研究替身，在本機啟動 FastAPI `8001` 和 Vite `5174`，由 Playwright 真實 Chromium 操作 Step 4 → Step 5。驗證三校比較、勾選兩校、進入批次詳情、切校、發送問題、證據不足回覆、返回學校後保留對話，以及 390px 手機視窗下無水平溢出；鍵盤 Tab 可到訊息欄和送出鈕，Enter 可提交。這是**固定資料的瀏覽器與前後端流程**，不是 Azure 即時查詢或使用者原本 `5173` 頁籤的驗收。原本的 Browser 頁籤介面無法連接，因此改用隔離測試頁籤；使用者工作階段和資料庫未改動。

最新檢查結果：Backend 全套 `642 passed`（1 個既有 Starlette／httpx 棄用警告）、Frontend `16` 檔 `91 passed`；Ruff、TypeScript／Vite production build 與 `git diff --check` 通過。尚需以真實 Azure 搜尋結果、原始匯入學校資料與使用者 `5173` 頁籤驗證資料品質及完整互動；螢幕閱讀器語音輸出尚未實測。固定測試和瀏覽器視覺檢查不能替代這些驗收。
