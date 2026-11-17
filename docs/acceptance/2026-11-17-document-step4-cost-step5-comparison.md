# 多類文件、Step 4／5 與生活費改版驗收（2026-11-17）

本紀錄對應 [實作計畫](../superpowers/plans/2026-11-17-document-intake-step4-cost-step5-comparison.md)。`通過` 限於表內明列的固定資料或檢查範圍；真實 Azure 與使用者原本的 `5173` 工作階段未由這些結果代替。

## 交付與證據

| 階段 | 結果 | 可核對內容 |
| --- | --- | --- |
| 1. 文件匯入 | 固定資料通過；真實雲端解析未驗收 | 同一上傳入口可逐份顯示及修正「甄選規則／學校清單／學校資料／其他」。只有可辨識學校表的具名列進 Step 2；簡章時程表不生成空校名。簡章第 6 頁資格及語言原文保留頁碼，複雜或量尺不明條款保持待核對；行政待辦另列。重新解析沿用保存的 layout，唯一匹配的已核對選校與 ID 保留，模糊匹配待核對；缺 layout 才需重新呼叫 Azure。上傳學校資料的指定頁必須辨識到該校名稱與國家。 |
| 2. Step 4 | 固定資料及先前隔離瀏覽器流程通過；最後 CSS 微調待瀏覽器複驗 | 卡片摘要與操作位置一致，長文及探索紀錄折疊。活動面板依真實事件顯示搜尋／讀取／核對／摘要、來源數、重用、缺資料與失敗；無後端事件時不補假進度。 |
| 3. 生活費 | 固定資料通過；真實城市指標未驗收 | 完整學生月預算、部分價格、城市相對指標分開。表格換行或 HTML 展平後的 `Total` 須有每月、幣別、房租與年份才能比較；無年份總額僅供參考。Toruń 不含房租的價格不冒充完整月費；混合幣別、互相矛盾總額與純敘述不進預算排名。城市指標需城市、基準、日期與授權來源，未接合法真實提供者時顯示未知。 |
| 4. Step 5 | 固定資料通過；真實來源品質未驗收 | 頁首先顯示已啟動研究的最多五校比較表，再顯示單校詳情。課程、方案、住宿、生活費、交通、學生支援有各自主題查詢與結果；官方 PDF 有網域／轉址／大小／頁數檢查及逐頁引用，掃描檔可交既有 Document Intelligence 辨識。正文短中文結論，長原文折至頁尾按主題來源。每校問答與資料版本隔離；已連結的上傳學校 PDF 可按頁建立 session 私有向量，無向量服務時使用同校文字檢索，取消連結後不再能讀取舊向量。 |
| 5. 回歸 | 自動化檢查通過；真實雲端與最後畫面複驗未驗收 | 見下方執行結果與界線。 |

兩份使用者 PDF 皆保持原檔：`docs/116exchangenotice.pdf` SHA-256 `2503f05463954cf222108578442f5b4dc85ca1c231539341f7f11e7c2f00a303`；`docs/116exchangeschoollist-1022.pdf` SHA-256 `cb248b65a4a6533732d2afa26d83cd968df70528091646e4461869090e5299db`。固定測試直接讀取簡章原檔以核對第 4／6 頁，並用固定 Document Intelligence 表格回應檢查名額表及時程表。這不是對兩份 PDF 再跑一次 Azure 雲端版面辨識。

## 檢查結果

| 檢查 | 結果 |
| --- | --- |
| Backend 全套 `cd backend && .venv/bin/python -m pytest -q` | `670 passed`；1 個既有 Starlette／httpx 棄用警告。 |
| Backend `cd backend && .venv/bin/ruff check src tests` | 通過。 |
| Frontend `cd frontend && npm test -- --run` | `16` 檔、`98 passed`。測試環境缺少 Canvas 實作，既有 `getContext()` 提示不影響結果。 |
| 比較表鍵盤語義 | JSDOM 測試確認表格標頭、可聚焦橫向捲動區、學校按鈕以 Enter／Space 切校及跨校來源錨點；這不等於 VoiceOver 語音實測。 |
| Frontend `cd frontend && npm run build` | 通過；Vite 提示單一 chunk 約 507 kB，Lucide 的 `use client` 指令被忽略。 |
| `git diff --check` | 通過。 |

先前使用隔離 SQLite、固定三校研究資料、FastAPI `8765` 與 Vite `5175`，由真實 headless Chrome 操作 Step 4 勾選兩校進 Step 5。桌面三張卡高度均為 580px、比較表有兩校且來源錨點含校別；375px 手機表格區寬 285px、內容寬 1521px，可獨立橫向捲動並以鍵盤聚焦，頁面沒有 JS 錯誤。這是**固定資料的瀏覽器流程**。在最後加入比較表滑動提示、修正表內按鈕顏色與長英文摘要後，Browser 連線逾時、隔離 Chrome 在 sandbox 中啟動失敗；最後版本的視覺、Tab／Enter／Space 及 VoiceOver 語音仍列為未驗收。測試服務未重啟使用者原本 backend。

## 尚需真實驗收

1. 以隔離工作階段及真實 Azure Document Intelligence 將兩份 PDF 同時匯入，核對實際表格列、簡章第 6 頁資格和行政待辦；舊文件缺 layout 時的 Azure 重新解析也需實測。
2. 以真實 Foundry Web Search、官方頁面與官方 PDF 檢查六個 Step 5 主題及中文摘要品質，包含掃描版 PDF 的 Document Intelligence 路徑；`/api/health` 設定齊全不能作為服務成功證據。
3. 若取得可程式存取、可顯示的城市指標授權及金鑰，再接實際提供者並核對基準／日期；目前只有來源契約與固定 fixture，沒有自動抓取 Numbeo 公開網站。
4. 在可連線的瀏覽器重做兩份 PDF → Step 2 → Step 4 → Step 5 桌面及 375px 手機流程，逐一檢查切校、重載、來源跳轉、鍵盤焦點與 VoiceOver。使用者目前 `5173` 的舊 session 需重新載入新版 backend 才能驗證，不能由本次隔離資料推論。

原工作樹保留既有修改；沒有執行 `git add`、commit、merge 或 push。
