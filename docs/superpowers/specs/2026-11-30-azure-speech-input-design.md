# Exangent Azure Speech 語音輸入設計

## 目的與現況

Step 3 回答與 Step 5 學校問答共用 `VoiceInput`。目前 Voice Glow／Voice Ring 使用 `voice-glow` 的麥克風串流，轉寫則依賴 Chrome／Edge 的 `SpeechRecognition`。使用者在 Chrome 收到 `network` 錯誤，已選擇改用 Azure Speech。轉寫完成後仍須能編輯文字並由使用者手動送出。

## 已考慮的做法

| 做法 | 取捨 |
| --- | --- |
| 繼續使用瀏覽器 `SpeechRecognition`，改為本機辨識 | 不需 Azure 金鑰，但瀏覽器版本、語言套件及支援狀態難以控制，無法穩定解決目前的跨環境問題。 |
| **採用 Azure Speech 瀏覽器 SDK，後端換發短效權杖** | 保留即時辨識和現有動效，Azure 金鑰只放後端；需要 Speech 資源、費用額度，且瀏覽器須連得上 Azure Speech。**使用者選定此做法。** |
| 錄音結束後傳至後端做一次性 REST 辨識 | 金鑰不會到瀏覽器，但短音訊 REST API 只有最終結果且有時長／格式限制，無法保留目前即時文字預覽。 |

## 範圍與約束

- 保留 React、FastAPI、現有 Step 3／5 表單與 Voice Glow／Voice Ring 版面。繁中 `zh-TW` 為預設，英文 `en-US` 可切換。
- 改用 Azure Speech 作為語音轉寫路徑，移除 `SpeechRecognition` 的執行依賴。文字輸入在設定不足、權限遭拒或服務失敗時始終可用。
- 語音內容由瀏覽器透過 SDK 直接送往 Azure Speech；後端只負責以金鑰取得短效權杖，不接收或保存音訊。辨識文字只在目前表單草稿中使用，未按「送出回答／傳送訊息」前不交給問答 API。
- 此設計依目前本機服務方式：Vite 與 FastAPI 綁定 `127.0.0.1`，既有工作階段沒有登入驗證。公開部署前須補使用者驗證與可持續的用量控制；不能把工作階段 ID 視為公開服務的完整防護。
- 先支援一般公網 Azure Speech 資源的「金鑰＋區域」。自訂網域、私有端點及主權雲不在這次範圍內。

## 後端與設定

1. 在 `backend/src/exangent/config.py` 與根目錄 `.env.example` 增加 `AZURE_SPEECH_KEY`、`AZURE_SPEECH_REGION`。金鑰放在專案根目錄的後端 `.env`，不得放進 `frontend/.env` 或任何 `VITE_` 欄位。沿用 `AZURE_ENABLED` 開關；Speech 欄位是可選功能，不列入現有其他 Azure 功能的必填檢查。
2. 新增小型 Azure Speech 權杖交換 adapter，向 `https://<region>.api.cognitive.microsoft.com/sts/v1.0/issueToken` 送出金鑰。區域只能由後端設定提供並驗證格式。設定缺失、上游逾時／拒絕及異常回應分別變成可辨識錯誤；回應、例外與日誌不得包含金鑰或權杖。
3. 新增 `POST /api/sessions/{session_id}/speech/token`。先核對現有工作階段，然後取得短效權杖；回傳權杖、區域及有效秒數，設 `Cache-Control: no-store`。本機版為權杖發放設每工作階段與全域的短時間上限，避免重複點擊或程式迴圈耗用服務；不新增音訊或轉寫資料表。
4. 更新 README，說明建立或使用有 Speech 權限的 Azure 資源、填入資源金鑰與區域、重啟後端，以及語音音訊送往 Azure 的資料邊界。Translator 金鑰不充當 Speech 金鑰。

## 前端行為

1. `VoiceInput` 接收目前的 `sessionId`；Step 3 由 `App` 傳入 `AdvisorInterview`，Step 5 由 `SchoolDetail` 傳入。按下「語音輸入」後才載入 Azure Speech JS SDK、請求短效權杖並擷取麥克風。
2. 使用 `SpeechConfig.fromAuthorizationToken(token, region)` 設語言，以 `AudioConfig.fromStreamInput(stream)` 將現有 `useMicrophone()` 的同一個 `MediaStream` 交給 Speech SDK。`VoiceBeam` 與 `VoiceRing` 仍讀取這個串流，不開第二次麥克風。
3. 使用連續辨識的 `recognizing`／`recognized` 事件展示暫存與已確認文字。按「停止並回填」時等待停止回呼，再將文字接到啟動錄音前的既有內容；使用者可以編輯，系統不自動送出。每次錄音最多五分鐘，屆時自動停止並回填，以避開十分鐘權杖效期；可再次錄音接續輸入。
4. 權杖取得失敗、麥克風拒絕、Azure 連線或辨識取消時，清理 SDK 與音軌，顯示對應的繁中提示，保留已輸入及已辨識文字。元件卸載、切換頁面及重複點擊也須安全停止，不留下收音狀態。權杖不寫入 localStorage、sessionStorage、日誌或錯誤提示。
5. 維持現有語言選單、中央 Voice Ring 視窗、Voice Glow 文字框及文字輸入退路。更新介面或 README 中關於「由瀏覽器語音辨識服務處理」的說明。

## 驗收

- 後端測試：未設定、失效工作階段、上游逾時／拒絕、有效權杖與 no-store、用量上限；回應與日誌不洩漏金鑰。
- 前端測試：Step 3／5 都可選繁中／英文；即時預覽、停止後回填、可編輯且不自動送出；既有文字保留；失敗時顯示提示並釋放音軌；連續點擊、五分鐘上限、卸載時清理。
- 執行聚焦測試、既有後端測試與檢查、前端測試與建置；若既有測試另有失敗，分開列明。
- 只有填好真實 Azure Speech 資源與金鑰後，才能在 Chrome／Edge 用實際麥克風驗收兩處輸入與兩種語言。須分別確認瀏覽器麥克風權限、後端權杖交換及瀏覽器到 Azure Speech 的網路；本機測試通過不等於實際語音服務已通過。

## 參考

- [Azure Speech 即時辨識與瀏覽器麥克風](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/how-to-recognize-speech?pivots=programming-language-javascript)
- [Speech SDK 的 MediaStream 輸入](https://learn.microsoft.com/en-us/javascript/api/microsoft-cognitiveservices-speech-sdk/audioconfig?view=azure-node-latest)
- [SpeechConfig 權杖與區域設定](https://learn.microsoft.com/en-us/javascript/api/microsoft-cognitiveservices-speech-sdk/speechconfig?view=azure-node-latest)
- [權杖交換與十分鐘有效期](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/rest-speech-to-text-short)
