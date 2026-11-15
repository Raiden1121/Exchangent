# Demo 文件

手動驗收使用者提供的兩份國立中央大學 PDF：`116exchangenotice.pdf` 與 `116exchangeschoollist-1022.pdf`。原檔在使用者的 Downloads，專案的 `docs/` 也有內容相同的副本（已比對 SHA-256）。後續完成上傳功能後，從本機畫面選取檔案；目前無法在骨架網站上傳。

自動測試將使用測試程式產生的最小文件與固定網頁內容。真實 Azure 驗收和這些測試分開記錄。

附近國家的示範訊號來自離線固定版 Natural Earth Admin 0 Countries 1:50m（5.1.1），來源頁面：<https://www.naturalearthdata.com/downloads/50m-cultural-vectors/>。使用的 ZIP SHA-256 為 `5fed433373581fa648920435f937d95f2d3c0200e067409c6478dcdf1b853139`；衍生國家鄰接資料與重建方式見 `backend/src/exangent/data/README.md`。此訊號以國家全域幾何彙整，可能包含海外領地，並非校區位置或距離；它只是粗略陸地鄰接代理，不能證明實際路線、簽證或旅行費用可行性，也不參與資格判定。
