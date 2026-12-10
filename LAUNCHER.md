# nptu_bot 啟動器（`launcher.pyw`）

不用打指令就能修改常用設定、啟動和停止 bot，並在視窗裡看 log。

## 開啟方式

* **雙擊 `launcher.pyw`**：Windows 會用已安裝的 Python 開啟，不會出現黑色命令列視窗。
* **雙擊沒反應時**（例如只裝了 Anaconda／Miniconda）：在 Anaconda Prompt 切到專案資料夾，執行：
  ```powershell
  conda activate 你的環境名稱
  python launcher.pyw
  ```

啟動器本身只用 Python 內建的套件（tkinter），任何 Python 3.10 以上都能開啟。

## 會用哪個 Python 執行 bot

啟動器會依下列順序尋找，使用第一個 **3.10 以上**且已安裝 `requirements.txt` 套件的 Python，並顯示在「執行環境」：

1. 上次手動選擇的 Python（記在 `data/launcher.json`，不會被 commit）
2. 專案裡的 `venv\`、`.venv\`、`env\`
3. 目前啟用的 Conda 環境
4. Anaconda／Miniconda 底下的環境（名稱含 `nptu` 的優先）
5. 開啟啟動器的那個 Python

找不到時會列出檢查過的環境，以及每個環境不能用的原因（版本太舊或缺少哪個套件）。在要用的環境執行 `pip install -r requirements.txt` 後按「重新偵測」，或按「選擇…」手動指定 `python.exe`。

檢查成功的結果會記在 `data/launcher.json`，下次開啟時直接使用，不必再等檢查。Python 執行檔或 `requirements.txt` 有變動時會自動重新檢查；按「重新偵測」則一定會全部重新檢查。

## 設定

修改後按「儲存設定」才會寫入 `.env`；bot 執行中的話要按「重新啟動」才會生效。啟動器只改對應的那一行，`.env` 的註解、順序和其他設定都不會動。

| 設定 | `.env` 名稱 | 預設值 | 說明 |
| :--- | :--- | :--- | :--- |
| 資料來源 | `NPTU_DEFAULT_SOURCE` | `application` | `website` 為學校 RWD 網站；`application` 為行動屏大 APP，個人功能需要 `NPTU_APP_3DES_KEY` |
| DM 推播檢查間隔 | `NPTU_POLL_INTERVAL_MINUTES` | `30` | 分鐘，最少 5 |
| 查詢快取時間 | `NPTU_CACHE_TTL` | `300` | 秒，0 表示不快取 |
| 保存原始資料到 temp_data/ | `NPTU_DUMP_TEMP_DATA` | `false` | 開啟時會把抓到的成績、課表等存成 JSON，除錯用；日常使用建議關閉 |

* 預設值與程式中的預設值相同。和預設值一樣時顯示灰色「預設」，不同時顯示「已修改（預設：X）」，旁邊的「還原」可改回預設值。
* `.env` 裡的值是空白或無效時（例如 `NPTU_CACHE_TTL=` 留空會讓 bot 無法啟動），會顯示紅字，按「儲存設定」就會寫入正確的值。
* `NPTU_APP_3DES_KEY`、`SCHEDULE_FONT_PATH` 很少需要改，請直接編輯 `.env`。

## 帳號設定

Discord Bot Token、Discord 使用者 ID、密碼只顯示「已設定／未設定／格式有誤」，不會顯示內容；學號會直接顯示，方便確認登入的帳號。按「重新輸入」可以更新，輸入密碼和 token 時以 `●` 遮住。

## 安全設計

* log 裡出現 token、密碼、3DES 金鑰、Discord 使用者 ID 時會換成 `***`，學號只顯示前 3 碼。
* 沒有設定 Discord 使用者 ID（或格式錯誤）時不允許啟動，因為這時所有人都能使用個人功能。
* 啟動前會檢查是否已有其他 bot 在執行（例如在 PowerShell 手動啟動的），避免同一個 token 同時執行兩個。
* 啟動器會讓 `.env` 的設定優先於系統環境變數，確保畫面上的設定就是 bot 實際使用的設定。

## 停止與關閉

* 「停止」會直接結束 bot，不會有 `Ctrl+C` 沒反應的問題。登入狀態存在 SQLite，下次啟動會自動還原。
* 因為是直接結束，Discord 不會立刻收到離線通知，bot 在成員列表上大約還會顯示「線上」1 分鐘，之後自動變成離線。這不影響使用，馬上重新啟動也沒問題。
* 關閉啟動器視窗時，bot 會一起停止。在 Windows 上，即使啟動器當掉或被工作管理員強制結束，bot 也會跟著結束，不會留在背景佔用 token。
* bot 意外結束時，狀態會顯示紅字和結束代碼，原因請看下方 log。

## 自動重新啟動

勾選「意外結束時自動重新啟動」後，bot 意外結束（例如網路中斷造成程式結束）會自動重新啟動。這個選項記在 `data/launcher.json`，預設關閉。

* 等待時間逐次拉長：10 秒、30 秒、1 分鐘、2 分鐘，之後每次 5 分鐘。bot 穩定執行超過 10 分鐘後，下次意外結束會從 10 秒重新算起。
* 一小時內意外結束超過 5 次就停止自動重新啟動，避免設定錯誤（例如 token 失效）時不斷重試。這時請看 log 找出原因，再手動按「啟動」。
* 自動重新啟動使用 `.env` 目前的內容，不會跳出任何確認視窗；畫面上尚未儲存的設定不會生效。
* 按「停止」、取消勾選或手動按「啟動」都會取消排定中的自動重新啟動。
