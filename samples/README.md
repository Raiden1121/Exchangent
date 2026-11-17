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
4. Step 3 確認後進入 Step 4。系統自動處理已勾選的全部學校，依已核對的本校規則初步篩選，提供前 10 名與完整排名。可展開卡片查看學校介紹、來源年份／頁碼、資料覆蓋與缺口，並用 0–5 滑桿調整已確認偏好；不必再手動挑 20 所。
5. 本校資格資訊若仍不足，從排名卡片的補充連結回 Step 3。明確不符合本校規則的學校不列入排名；導師同意、繳件等行政事項顯示為待辦。Step 4 是初步排名，不代表主辦校已核准。
6. 選一校進 Step 5，查看交換方案、課程、住宿、生活費、交通、來源及研究缺口，並在限該校資料的問答區提問。若之後核對到主辦校限制不符，Step 4 原排名保留，但詳情會顯示原因與來源。

## Azure 與測試邊界

有效 PDF 可在 Azure 停用時保存到本機，但不會因此取得版面擷取結果。啟用 Document Intelligence 後，分析結果仍需使用者對照原始 PDF；固定資料 fixture 通過只驗證程式契約，不代表 Azure 已正確解析這兩份文件。Step 4／5 的固定資料測試也不代表公開網頁搜尋成功或資料內容已人工確認；即時 Azure 搜尋和學校資料品質仍需另行驗收並記錄。

展示前依根目錄 [`.env.example`](../.env.example) 設定資源，並先閱讀 [README 的 Azure 資料流與費用界線](../README.md#資料流費用與保留期限)。使用假姓名、假聯絡方式和假成績，不送入真實個資。Foundry Web Search 會向 Grounding with Bing 傳送由已核對學校名稱及一般主題組成的查詢，可能產生額外費用且適用外部服務條款；額度、權限及資料政策未確認時保持 `AZURE_ENABLED=0`。

固定資料自動測試與實際 Azure 操作須分開記錄。20 分鐘流程見 [`docs/demo-script.md`](../docs/demo-script.md)。截至 2026-11-15，Task 5 的 live 預檢因本機 Azure 設定與登入不存在而標記為 **blocked**；沒有呼叫 Azure，也沒有把兩份 PDF 上傳至雲端。細節、fixture 測試和重啟條件見[本次 acceptance 記錄](../docs/acceptance/2026-11-15-live-azure.md)。

## 附帶的地理鄰接資料

「附近國家」示範訊號使用離線固定版 Natural Earth Admin 0 Countries 1:50m（5.1.1），來源：<https://www.naturalearthdata.com/downloads/50m-cultural-vectors/>。使用的 ZIP SHA-256 為 `5fed433373581fa648920435f937d95f2d3c0200e067409c6478dcdf1b853139`；衍生國家鄰接資料和重建方式見 [`backend/src/exangent/data/README.md`](../backend/src/exangent/data/README.md)。

此訊號以國家全域幾何彙整，可能包含海外領地，不是校區位置或距離；它只是粗略陸地鄰接代理，不能證明實際路線、簽證、入境資格或旅行費用可行，也不參與資格判定。

## 本機匯入校方提供資料

管理者可先從 Drive 下載並解壓國家／學校資料夾，再建立本機索引與 JSON 報告：

```bash
cd backend
.venv/bin/python -m exangent.cli.import_school_materials \
  --root "/path/to/unzipped-school-materials" \
  --report "/path/to/private-school-import-report.json"
```

索引會寫入網站使用的 `.local/exangent.sqlite`；`--db` 可指定另一個 SQLite 檔。匯入只記錄相對路徑、國家／學校名稱、PDF 頁數、內容 SHA-256、文件明示年份和狀態，不複製 PDF。個人心得會列為排除項；無法安全辨識國家／學校、損毀檔案與越界符號連結會列入報告，不自動配對。檔案修改日期不會當成資料年份。

可用 `--aliases "/path/to/private-school-aliases.json"` 提供選用的別名對照，例如 `{"France":{"UTT":["Université de technologie de Troyes"]}}`。別名檔與匯入報告都應留在本機，勿放入 Git。索引不會增加 Step 2 候選學校；只有已選學校符合國家和別名時，後續探索才會讀取其資料。

## 生活費與匯率估算

跨幣別生活費只提供標示「約」的參考值，來源為 [ECB 歐元參考匯率](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/html/index.en.html)及[臺灣銀行牌告匯率](https://rate.bot.com.tw/xrt?mode=desktop)。系統保留兩邊的報價日期與來源網址，採用方式如下：

- 有近期臺銀幣別即期賣出價時，以「原幣金額 × 臺銀即期賣出價」估算新臺幣。
- 否則，若 ECB 有該幣別報價且臺銀有 EUR 即期賣出價，以「臺銀 EUR 即期賣出價 ÷ ECB 每 EUR 的該幣別單位數」交叉估算。
- 每段匯率必須在估算日 7 個日曆日內。幣別、費用期間、日期或匯率任一項無法確認時，金額維持未知；不把每月、每學期或每年的費用互相換算。
- 過期或互相矛盾的費用資料不換算，也不納入預算偏好比較。匯率只供初步比較，並非銀行成交報價。
