# 地理參考資料

`country_adjacency.json` 是由 Natural Earth Admin 0 Countries 1:50m 產生的離線國家鄰接參考資料。來源頁面列出 50m Admin 0 Countries 圖層及版本，下載封存檔與產生方式見 `backend/scripts/generate_geography_reference.py`。

- Natural Earth 版本：5.1.1
- 資料頁：<https://www.naturalearthdata.com/downloads/50m-cultural-vectors/>
- ZIP：<https://naciscdn.org/naturalearth/50m/cultural/ne_50m_admin_0_countries.zip>
- ZIP SHA-256：`5fed433373581fa648920435f937d95f2d3c0200e067409c6478dcdf1b853139`
- 衍生參考 SHA-256：`f5dbbab21d80cb50a13c7e7f9ac1a3f7bc9d1c3a47dcf2bfcac099a53c431def`

產生器以 `ISO_A3_EH` 合併同一國家的多個幾何圖形，僅將至少 100 公尺的共享邊界列為陸地鄰接；點接觸不算邊界。來源中身份或邊界有歧義的國家會標記為未知。重新產生前，需先取得同一個固定版本的 ZIP，並以 SHA-256 和封存內版本檔驗證；執行方式：

```sh
python backend/scripts/generate_geography_reference.py /path/to/ne_50m_admin_0_countries.zip
```

此訊號以國家全域幾何彙整，只描述資料集中的粗略陸地邊界相接，可能包含海外領地；它不是校區所在地或實際旅行距離，也不表示有可用交通路線、可取得簽證、可通行或旅費可負擔，更不得作為交換資格規則。資料不確定時回傳 `unknown`。
