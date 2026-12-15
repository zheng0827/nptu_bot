# nptu_bot：行動屏大 Discord Bot

把行動屏大的課表、成績、缺曠與請假搬到 Discord 上查詢，成績公布或假單審核狀態改變時會私訊通知。

國立屏東大學「大數據分析程式設計」期末專題，第三組。

> 本專案不是學校官方專案，僅供學習與研究使用。使用時請遵守學校的資訊使用規範，帳號與資料由使用者自行負責。

## 功能

在頻道輸入 `/panel` 會開啟主控台，大部分功能都可以用按鈕操作，也可以直接使用下列斜線指令。

| 指令 | 說明 | 使用者 |
| :--- | :--- | :--- |
| `/panel` | 開啟主控台面板 | 所有人 |
| `/schedule` | 查詢並繪製課表圖片 | 僅擁有者 |
| `/score` | 成績、屏大 4.0 GPA 與歷年平均折線圖 | 僅擁有者 |
| `/attendance` | 缺曠課統計與紀錄 | 僅擁有者 |
| `/leave` | 查詢假單、線上申請與撤回請假 | 僅擁有者 |
| `/reward` | 個人獎懲紀錄 | 僅擁有者 |
| `/alert` | 學習預警紀錄 | 僅擁有者 |
| `/notify` | 管理成績與請假的私訊通知 | 僅擁有者 |
| `/auth` | 手動登入、清除登入狀態或檢視登入狀態 | 僅擁有者 |
| `/course` | 全校課程與課綱查詢（免登入） | 所有人 |
| `/library` | 圖書館館藏與開館時間查詢（免登入） | 所有人 |
| `/library_schedule` | 圖書館場地預約總表與單一場地課表圖（免登入） | 所有人 |
| `/classroom` | 教室使用狀況與校園地點查詢（免登入） | 所有人 |

「僅擁有者」是指 `.env` 中 `DISCORD_OWNER_ID` 設定的那個 Discord 帳號。使用 website 資料來源時，`/classroom` 不會出現，部分選項也會隱藏，詳見 [website/README.MD](website/README.MD)。

## 快速開始

1. **安裝 Python 3.10 以上**，在專案資料夾執行：

   ```powershell
   pip install -r requirements.txt
   ```

2. **建立 Discord Bot**：到 [Discord Developer Portal](https://discord.com/developers/applications) 建立應用程式，在 Bot 頁面取得 Token，再用 OAuth2 產生邀請連結，勾選 `bot` 和 `applications.commands`，把 Bot 邀請進自己的伺服器。不需要開啟任何特殊的 Intent。

3. **建立 `.env`**：複製 `.env.example` 為 `.env`，填入下列設定。

   | 設定 | 說明 |
   | :--- | :--- |
   | `DISCORD_TOKEN` | Discord Bot Token |
   | `DISCORD_OWNER_ID` | 自己的 Discord 使用者 ID（Discord 設定開啟「開發者模式」後，對自己按右鍵「複製使用者 ID」）。**一定要設定**，否則所有人都能使用個人功能 |
   | `STUDENT_ID`、`PASSWORD` | 校務系統的學號與密碼 |
   | `NPTU_APP_3DES_KEY` | 只有 application 資料來源需要，見下方「資料來源」 |
   | `NPTU_DEFAULT_SOURCE` | `website` 或 `application`，預設 `website` |
   | `NPTU_POLL_INTERVAL_MINUTES` | 私訊通知的檢查間隔（分鐘），預設 30，最少 5 |
   | `NPTU_CACHE_TTL` | 查詢快取時間（秒），預設 300，0 表示不快取 |
   | `NPTU_DUMP_TEMP_DATA` | 是否把抓到的原始資料存到 `temp_data/`，除錯用，預設關閉 |
   | `SCHEDULE_FONT_PATH` | 課表圖使用的字型檔，留空會自動尋找系統中的中文字型 |

4. **啟動 Bot**，二選一：

   * **雙擊 `launcher.pyw`（推薦）**：開啟圖形化啟動器，可以在視窗中修改設定、啟動與停止 Bot，見下方「圖形化啟動器」。
   * 在終端機執行：

     ```powershell
     python main.py
     ```

5. 在 Discord 頻道輸入 `/panel`。斜線指令第一次註冊可能需要等幾分鐘才會出現。

## 圖形化啟動器

不想打指令的話，可以用 `launcher.pyw` 完成設定與啟動：

* 雙擊 `launcher.pyw` 開啟。雙擊沒反應時（例如只裝了 Anaconda），在專案資料夾執行 `python launcher.pyw`。
* 還沒有 `.env` 時，會詢問是否用 `.env.example` 建立一份。
* 會自動尋找已安裝 `requirements.txt` 套件的 Python，找不到時會列出缺少什麼。
* 可以在視窗中修改常用設定、輸入學號密碼與 Token，密碼和 Token 不會顯示出來。
* 沒有設定 `DISCORD_OWNER_ID` 時不允許啟動，避免別人使用你的個人功能。
* 可以勾選「意外結束時自動重新啟動」，網路中斷造成 Bot 結束時會自動重新啟動。

詳細說明見 [LAUNCHER.md](LAUNCHER.md)。

## 資料來源

Bot 可以從兩個地方取得校務資料，兩者輸出相同的欄位格式，切換時只要修改 `.env` 的 `NPTU_DEFAULT_SOURCE`，其他程式不需要改動。

| | website（預設） | application |
| :--- | :--- | :--- |
| 資料來源 | 行動屏大 RWD 網站 | 行動屏大 Android APP 使用的 API |
| 需要的設定 | 學號、密碼 | 學號、密碼、3DES 金鑰 |
| 功能 | 隱藏網站沒有提供的 3 項功能 | 全部功能 |
| 說明文件 | [website/README.MD](website/README.MD) | [application/README.MD](application/README.MD) |

application 來源的參數需要用 3DES 金鑰加密，**本專案不提供金鑰**。預設使用 website 來源，有金鑰再改成 application。公開查詢（課程、圖書館等）不需要登入，兩種來源都可以使用。

## 隱私與安全

* **一定要設定 `DISCORD_OWNER_ID`。** 沒有設定時，`python main.py` 仍然可以啟動，但伺服器裡的任何人都能查詢你的成績和請假。圖形化啟動器在沒有設定時會拒絕啟動，這也是推薦使用啟動器的原因之一。
* **查詢結果會公開在頻道中。** 課表、成績、缺曠等查詢結果會直接顯示在頻道裡，同一個頻道的人都看得到；「僅擁有者」只限制誰能操作，不限制誰能看。建議在只有自己的私人伺服器使用。
* **不要分享 `data/` 資料夾。** 登入狀態（登入憑證或 Cookie）以明文存在 `data/nptu_bot.sqlite3`，別人拿到就能用你的身分查詢資料。
* **`temp_data/` 存有原始資料。** 開啟 `NPTU_DUMP_TEMP_DATA` 後，成績、課表等回應會存成 JSON（密碼與憑證會先遮蔽）。除錯完請關閉並刪除這個資料夾。
* `.env`、`data/`、`temp_data/` 與虛擬環境資料夾（`venv/`、`.venv/`、`env/`）都已列在 `.gitignore`，不會被 commit。
* 目前一個 Bot 只服務一位使用者（擁有者）。
* 送出與撤回請假會真的修改學校的資料，Bot 會先顯示確認畫面，按下確認才會送出。

## 專案結構

```text
nptu_bot/
├── main.py              # 程式進入點：讀取 .env、啟動 Bot
├── discord_bot.py       # 斜線指令、擁有者檢查、背景私訊通知
├── NptuRequester.py     # 統一的資料入口：選擇資料來源、快取、跨學期彙整、GPA、異動比對
├── launcher.pyw         # 圖形化啟動器（tkinter）
├── core/
│   ├── base_adapter.py  # 兩個資料來源都要實作的統一介面 BaseNptuAdapter、共用錯誤類型
│   ├── storage.py       # SQLite：登入狀態、快取、通知快照、設定
│   ├── gpa.py           # 屏大 4.0 GPA 換算
│   ├── schedule_renderer.py      # 課表圖片繪製（Pillow）
│   ├── library_schedule_renderer.py # 圖書館單一場地類課表圖片繪製（Pillow）
│   └── score_chart_renderer.py   # 成績趨勢圖繪製（Pillow）
├── ui/                  # Discord 介面：主控台、按鈕、選單、訊息排版
├── application/         # 資料來源一：行動屏大 APP API
├── website/             # 資料來源二：行動屏大 RWD 網站 API
└── common/              # 通用來源：跨來源共用的公開服務（例如圖書館場地預約）
```

介面層（`discord_bot.py`、`ui/`）不直接發送網路請求，一律透過 `NptuRequester` 取得資料；`NptuRequester` 再依設定選擇 `application/` 或 `website/` 的 Adapter（轉接層）。兩個 Adapter 都繼承 `core/base_adapter.py` 的 `BaseNptuAdapter`，並回傳相同的標準欄位。

新增資料來源時，實作 `BaseNptuAdapter` 的所有抽象方法，網站做不到的功能可以在 `unsupported_features` 宣告，`ui/features.py` 會自動隱藏對應的介面。
