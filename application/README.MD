# 來源：行動屏大 APP（`application/`）

這個資料夾是「行動屏大 Android APP」資料來源的實作：直接呼叫 APP 使用的 API，取得個人校務資料與公開資料。

在 `.env` 設定 `NPTU_DEFAULT_SOURCE=application` 即可使用。個人功能需要 `STUDENT_ID`、`PASSWORD` 與 `NPTU_APP_3DES_KEY`；公開查詢（課程、圖書館、教室）不需要登入，也不需要金鑰。

## 檔案結構

```text
application/
├── README.MD
├── __init__.py
├── Adapter.py      # ApplicationAdapter：實作 core/base_adapter.py 的 BaseNptuAdapter
├── client.py       # NptuAppClient：登入、憑證更新、參數加密與送出請求
├── crypto.py       # 3DES-ECB 參數加密
└── constants.py    # API 端點清單 API_CATALOG、節次／假別對照表
```

## 分析方式

APP 的 API 是從 Android 安裝檔分析出來的：

1. 用反編譯工具（JADX）還原 APP 的程式碼。
2. 從資源檔 `strings.xml` 找出各個 API 的網址。
3. 追蹤 Java 程式碼，確認每個 API 的用途、HTTP 方法與參數。
4. 分析共用的請求流程（登入憑證、參數加密），再用 Python 重新實作。

所有找到的端點都集中寫在 `constants.py` 的 `API_CATALOG`。

## 登入與登入憑證

* 伺服器：`https://app.nptu.edu.tw:8443`
* 以學號、密碼呼叫 OAuth 登入端點，取得 `accessToken` 與 `refreshToken`，存在 SQLite 的 `auth_state` 表，Bot 重新啟動時會自動還原。
* 個人 API 回傳錯誤時會自動處理：
  * `903`：先用 `refreshToken` 更新憑證，更新失敗再重新登入，然後重送原本的請求。
  * `902`：直接重新登入後重送。
* `310` 代表查無資料（例如該學期沒有缺曠紀錄），`Adapter.py` 會轉成空的結果，不當成錯誤。

## 參數加密

需要登入的個人 API（`constants.py` 的 `ENCRYPTED_STUDENT_ENDPOINTS`）參數必須加密：

1. 把學號、`accessToken` 與查詢參數組成 `key=value&...` 字串，編碼方式與 JavaScript 的 `encodeURIComponent` 相同。
2. 以 3DES-ECB、PKCS7 填充加密，金鑰為 24 bytes。
3. 加密結果轉成小寫 16 進位字串，接在端點網址後面（`端點/加密字串`）送出。

金鑰從 `.env` 的 `NPTU_APP_3DES_KEY` 讀取，**本專案不提供金鑰**。公開 API 不加密，直接帶參數送出。

## 安全設計

* 送出請假、撤回假單這類會修改學校資料的 API，在 `API_CATALOG` 標記為 `mutating`。`client.request()` 必須帶 `allow_mutation=True` 才會送出，而介面只有在使用者按下確認按鈕後才會這樣呼叫。
* 每次回應都會交給 `TempDataDumper`；只有開啟 `NPTU_DUMP_TEMP_DATA` 時才會存到 `temp_data/`，存檔前會遮蔽密碼、憑證與金鑰。

## 已知限制

* 連線設定為不驗證 SSL 憑證（`verify=False`）。
* 這些 API 是學校 APP 內部使用的，沒有公開文件，學校更新 APP 後端點或格式可能改變。
