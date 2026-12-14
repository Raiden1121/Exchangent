# API 資料夾說明

這裡是 FastAPI 的 HTTP 入口。`main.py` 建立應用程式並註冊 `routes/` 的路由；路由負責檢查請求、取得服務、轉換回應與 HTTP 錯誤。實際訪談、研究、資格判斷和資料儲存由 `services/`、`domain/`、`adapters/` 分別處理。

## `api/`

| 檔案 | 用途 |
| --- | --- |
| [`README.md`](README.md) | 本資料夾的檔案導覽。 |
| [`__init__.py`](__init__.py) | 標記 `api` 為 Python 套件；目前沒有執行邏輯。 |
| [`main.py`](main.py) | 建立 FastAPI app、註冊各路由、初始化本機 SQLite store、定期清理過期工作階段，並提供 `/api/health`。健康檢查回報設定狀態，不會實際測試 Azure 連線。 |

## `api/routes/`

| 檔案 | 主要路由與用途 |
| --- | --- |
| [`__init__.py`](routes/__init__.py) | 標記路由套件；目前沒有路由實作。 |
| [`sessions.py`](routes/sessions.py) | `/api/sessions`：建立工作階段，以及依 ID 刪除工作階段與其私人資料。其他路由也從這裡取得 `Store`。 |
| [`documents.py`](routes/documents.py) | `/api/sessions/{session_id}/documents`：上傳 PDF、列出文件、指定文件用途、重新解析、審核學校列、連結學校資料及讀取原檔。 |
| [`advisor.py`](routes/advisor.py) | `/api/sessions/{session_id}/advisor`：Step 3 訪談、申請事實、偏好釐清與摘要確認；另有研究與來源決定路由。`/api/reference` 提供語言對照 PDF。 |
| [`exploration.py`](routes/exploration.py) | `/api/sessions/{session_id}/exploration`：Step 4 探索工作、進度、排名和權重；Step 5 選校、批次研究、比較、單校詳情與對話。 |
| [`chat.py`](routes/chat.py) | `/api/sessions/{session_id}/questions`：以工作階段內可用的證據回答一般問題。 |
| [`recommendations.py`](routes/recommendations.py) | `/api/sessions/{session_id}/recommendations`：產生有來源的資格、待補資料和推薦結果，並定義其回應模型。 |
| [`speech.py`](routes/speech.py) | `/api/sessions/{session_id}/speech/token`：檢查工作階段與請求頻率，向 Azure Speech 交換短效權杖。 |
| [`preferences.py`](routes/preferences.py) | 舊版自由文字偏好路由的佔位檔；目前沒有端點，也未在 `main.py` 註冊。 |

## 如何追一筆請求

以 PDF 上傳為例：[`main.py`](main.py) 註冊 [`documents.py`](routes/documents.py) 的路由；路由呼叫 [`services/document_ingestion.py`](../services/document_ingestion.py) 驗證與整理文件，再由 [`adapters/azure/document_intelligence.py`](../adapters/azure/document_intelligence.py) 分析 PDF，最後透過 [`adapters/store.py`](../adapters/store.py) 儲存本次工作階段資料。

其他檔案的用途可查閱[後端總覽](../../../README.md)；Azure 接點另見 [Azure adapter 說明](../adapters/azure/README.md)。
