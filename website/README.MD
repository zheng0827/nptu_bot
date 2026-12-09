# 來源：行動屏大 RWD 網站 (`website/`)

本資料夾負責「行動屏大 RWD 網站」資料來源的爬蟲與 API 適配實作。

## 開發前必讀
請先閱讀專案根目錄的 **[`ARCHITECTURE.md`](../ARCHITECTURE.md)**，裡面完整說明了：
1. **紅綠燈修改守則**：本資料夾 (`website/`) 可自由新增／修改檔案；`application/`、`core/`、`ui/`、`discord_bot.py`、`main.py` 皆已鎖定請勿更動。
2. **固定資料結構規格（Data Contract）**：`website/Adapter.py` 必須繼承 `core/base_adapter.py` 的 `BaseNptuAdapter`，並將抓回的資料轉換為文件第 4 節規定的標準欄位名稱。
3. **非同步與快取規範**：請使用 `httpx.AsyncClient`（全 `async def`），並透過 `self.dumper.dump("website", ...)` 保存原始抓包至 `temp_data/`。

> [!NOTE]
> 經組員同意，為了在 website 來源隱藏做不到的功能，`ui/` 與 `discord_bot.py` 有小幅修改：新增 `ui/features.py`，並在 `ui/views_public.py`、`ui/panel.py`、`discord_bot.py` 依來源隱藏按鈕與指令（詳見下方「網站做不到的功能」）。application 來源的行為不變。

## 檔案結構
```text
website/
├── README.MD
├── __init__.py
├── Adapter.py      # WebsiteAdapter：實作 BaseNptuAdapter，負責跨端點補欄位；保留 Adapter = WebsiteAdapter
├── client.py       # NptuWebClient：Cookie Session 登入、自動重新登入、temp_data 保存
├── parser.py       # 網站原始回應 -> ARCHITECTURE.md 第 4 節標準欄位（純資料轉換，不發請求）
└── constants.py    # 網址、節次代碼對照、課程資訊欄位對照
```

## 測試切換方式
在 `.env` 設定 `NPTU_DEFAULT_SOURCE=website` 即可讓整個 Discord Bot 無縫切換使用本來源進行測試。

---

## 網站 API 概要

網站 `https://rwdapp.nptu.edu.tw` 是 React 單頁應用，資料全部來自 `https://rwdapp.nptu.edu.tw/api` 的 JSON API，不需要解析 HTML。

* **登入**：`POST /auth/login`，body 為 `{"login_id": 學號, "secret": {"password": 密碼}}`；登入狀態以 `connect.sid` Cookie 維持（伺服器設定 7 天）。
* **Session 保存**：Cookie 值存在 SQLite `auth_state` 表的 `access_token` 欄位（`source="website"`），重開 Bot 不必重新登入。
* **錯誤格式**：`{"error": "...", "error_description": "..."}`。未帶 Cookie 回 `unauthenticated`；帶著已失效的 Cookie 會回 `permission_denied`（網站把它當成新的匿名訪客），兩者都會自動重新登入一次再重試。
* **公開端點**（課程、圖書）使用另一條不帶登入 Cookie 的連線，不會觸發個人登入；若帶著登入 Cookie 查館藏詳細資料，網站會回「解密失敗」。

| Adapter 方法 | 網站端點 |
| :--- | :--- |
| `login` / `get_profile` | `POST /auth/login`、`POST /user/info` |
| `get_semesters` | `POST /user/score/options` |
| `get_scores` | `POST /user/score` |
| `get_courses` | `POST /user/timetable`（`PHASE` 1~4） |
| `get_leave_statistics` | `POST /user/absence-statistics` |
| `get_leave_list` | `POST /user/leave-records` |
| `get_leave_ask_list` | `POST /user/leave-application/getRevokable`（本學期可撤銷假單） |
| `get_leave_basic_data` | `POST /user/leave-application/options` + 固定節次表 |
| `submit_leave` | `POST /user/leave-application/apply`（multipart） |
| `delete_leave` | `getRevokable` 找出相符假單後 `POST /user/leave-application/revoke` |
| `get_rewards` | `POST /user/reward-punishment`（`SYEAR`/`SEME` 為 `"all"`） |
| `get_score_alerts` | `POST /user/learning-alert` |
| `get_course_year_term` / `get_course_departments` / `get_course_basic_data` | `POST /course/options`（`get_course_basic_data` 回傳原始選項，`NptuRequester.get_course_filter_options` 從 `common_course_type` 取出共選／通識清單） |
| `query_school_courses` | `POST /course/search`（每頁 20 筆，最多抓 10 頁） |
| `get_course_detail` | `GET /course/{OPEN_ID}` |
| `search_library_books` / `get_library_book_detail` | `GET /library/search`、`POST /library/book/{id}` |

---

## 與 application 來源的差異與補救方式

application 的 Adapter 直接回傳 APP API 原始資料，`ARCHITECTURE.md` 第 4 節的欄位就是 APP 的格式；網站 API 是另一套較精簡的後端，以下欄位需要在 `website/` 內補齊或轉換。

| 項目 | 問題 | 做法 | 查不到時 |
| :--- | :--- | :--- | :--- |
| 課表 `must_TXT` | 網站課表沒有必選修 | 用課表的 `OPEN_ID` 查公開課程詳細資料的「選修別」，結果記在記憶體 | 留空，課表圖顯示預設顏色 |
| 成績、缺曠統計 `subj_ID` | 網站沒有科目代碼 | 用科目名稱對應同學期課表（`PHASE=4`）的 `SUBJ_ID` | 留空；沒排課表的課（磨課師、實習等）會查不到 |
| 課表 `lesson_ID` | 網站用內部代碼（`2`、`45`、`78`、`89`、`9`…） | 依 `constants.LESSON_CODE_TO_NAME` 轉成 `02`、`N`、`M`、`09`、`A` | 未知代碼原樣保留 |
| 成績 `score` | 網站只有 `SCORE_TXT`，可能是「停修」「抵免」或 `-7` 等特殊代碼 | 只有 0~100 的數字才填入 `score`，其餘留空；原始文字保留在 `score_TXT` | — |
| 成績 `pass_TXT` | 網站是 `PASS_YN`（`Y`/`N`） | 轉成「是」／「否」 | — |
| 學期 `default_PHASE` | 網站沒有選課階段 | 固定為 `"4"`（選課完成） | — |
| 欄位值 `"undefined"` | 網站部分欄位缺值時回傳字面字串 `"undefined"` | 視為空字串 | — |

> [!WARNING]
> `-7` 這類特殊成績若當成數字，`core/gpa.py` 會算成 X 等第，學期平均會被大幅拉低，與官方平均不符。新增任何分數處理時請保留「0~100 才算分數」的規則。

---

## 網站做不到的功能（UI 已自動隱藏）

`WebsiteAdapter.unsupported_features` 宣告了下列功能，`ui/features.py` 的 `supports()` 會依目前資料來源決定是否顯示。application 來源沒有宣告，所以全部照常顯示。

| 功能代號 | 原因 | 隱藏的介面 |
| :--- | :--- | :--- |
| `course_browse_all` | 網站課程搜尋**必須輸入課名或教師姓名**（伺服器回 `查詢教師姓名或科目名稱不可都為空`） | 課程查詢的學期／系所／共選下拉選單與「✅ 送出查詢」按鈕；`/course`、主控台課程查詢與翻頁時的選單操作說明（改顯示關鍵字搜尋說明） |
| `classroom` | 教室查詢依賴「不輸入關鍵字查全校課表」，且網站沒有校園地點資料 | `/classroom` 指令（不註冊） |
| `library_open_time` | 網站沒有圖書館開館時間資料 | 圖書館的「🕒 開館時間」按鈕；`/library` 未輸入關鍵字時改顯示提示 |

其他限制（未隱藏，直接呼叫時拋出 `NotImplementedError` 或照常運作）：

* `get_locations`、`get_map_poi`、`get_library_news`：網站沒有對應端點，目前 UI 只有教室查詢會用到。
* 館藏查詢的 `qtype`（書名／作者／ISBN）無法區分：網站只有單一關鍵字搜尋，一律以關鍵字查詢。
* `/course` 只填星期、沒填課名或教師時，會在本機擋下並顯示「必須輸入課程名稱或教師姓名」的錯誤訊息，不會送出請求。
* 關鍵字搜尋可以再加系所篩選（`deptID`，名稱或代碼皆可）；共選／通識篩選（`commonID`）只有下拉選單會用到，website 來源隱藏了下拉選單，所以介面上無法使用，`query_school_courses` 本身支援。
* 課程查詢結果最多 200 筆（每頁 20 筆，最多抓 10 頁），超過的部分不會顯示。
* 課程查詢結果的課名保留網站自己的標記，例如 `課程名稱[程]`、`課程名稱[程][遠]`。
* 課程詳細資料沒有科目代碼，`subj_ID` 為空，畫面顯示 `-`。
* 「🗓️ 線上請假單」按鈕只會列出本學期尚未核定、可撤回的假單（見下方請假功能），不是完整的線上請假單列表。
* 第一次查看課表比 application 來源慢：需要多查 6~8 次課程詳細資料來取得必選修，之後記在記憶體，重新啟動 Bot 後才會再查。
* 獎懲與學習預警是網站原始欄位名稱，由 UI 的通用排版顯示；尚未取得有資料的回應，實際畫面尚未確認。
* 館藏詳細資料（`/library bib_id:`）的欄位與 application 來源不同（含館藏位置、借閱狀態），由通用排版顯示。

---

## 請假功能（申請、撤銷尚未實測）

> [!CAUTION]
> `submit_leave` 與 `delete_leave` 的格式是依網站前端程式碼實作，**尚未用真實假單測試**（避免送出不必要的假單）。第一次實際使用後，請到學校網站確認日期與節次正確，並把結果補記在這裡。

* **申請**：`multipart/form-data`，兩個欄位：
  * `image`：附件圖片；沒有附件時與網站前端一樣送出字串 `"null"`。
  * `jsonData`：`{"leavedate": ..., "leaveLessons": [1, 2], "leaveType": "B", "leaveReason": "..."}`
  * `leavedate` 是**唯一無法事先確認**的地方：網站前端送出的是日期選擇器值經 `JSON.stringify` 的結果，也就是台灣時間當天 00:00 換算成 UTC，例如 12/5 送出 `"2026-12-04T16:00:00.000Z"`。
  * 節次使用網站代碼（與 `application/constants.py` 的 `LEAVE_LESSON_NAME_TO_ID` 相同）；事由上限 60 字。日期、節次、事由格式錯誤會在本機擋下，不會送出。
  * 網站可申請的假別是 `B` 事假、`C` 病假、`I` 產假、`J` 生理假、`L` 疫苗假；公假 `F` 無法線上申請。
* **撤銷**：比照網站前端，先查 `getRevokable` 找出 `EXCUSE_ID`、`EXCUSE_DT`（西元 8 碼）、`LESSON_CNAME` 完全相符的假單，再用該筆原始值呼叫 `revoke`。找不到相符假單時回傳 `errorCode "323"` 且**不送出任何撤銷請求**，因此不會誤刪其他假單。
* **線上請假單列表**：網站沒有完整列表，`get_leave_ask_list` 改回傳本學期可撤銷（尚未核定）的假單，供「撤回未核定假單」選單使用。

---

## 已知待討論

* **暑期在成績趨勢圖的位置**：網站把暑期課程標為該學年的暑期（例如 `115-3`），但暑假實際上在該學年第 1 學期開始之前，`NptuRequester.get_score_trend` 依學年、學期代號排序，因此會排在同學年第 1 學期之後。只影響圖上點的先後，不影響平均與 GPA。
* **暑期的 `sco_AVG`**：網站回傳的班級名次與操行成績可能是 `0/0`、`0`，這是網站原始資料，不是轉換錯誤。

---

## 測試方式

不啟動 Discord Bot，直接透過 `NptuRequester` 呼叫（參考 `ARCHITECTURE.md` 第 5 節）：

```python
import asyncio
from dotenv import load_dotenv
from NptuRequester import NptuRequester

load_dotenv()

async def main():
    req = NptuRequester(default_source="website")
    try:
        print(await req.get_semesters())
        print((await req.get_scores("term", "114", "2"))["summary"])
        print((await req.get_schedule())["courses"][:3])
    finally:
        await req.close()

asyncio.run(main())
```

已驗證項目（2026-12-04，以實際帳號測試）：登入與 Session 還原、Session 失效自動重新登入、學期、成績（含 GPA 與官方平均一致）、趨勢圖、課表圖（必選修顏色、節次位置、連堂合併）、缺曠統計、缺曠紀錄、假別、獎懲、學習預警、可撤銷假單列表、成績與請假異動偵測、課程搜尋（含星期與節次篩選、分頁）、課程詳細與每週進度、系所清單、館藏搜尋與館藏詳細，以及兩種資料來源下 UI 按鈕與指令的顯示。

追加驗證（2026-12-10，配合新版課程查詢介面，腳本測試）：課程篩選選項（學期、系所、共選／通識）、關鍵字加系所篩選、關鍵字加共選篩選、只選系所時在本機擋下、搜尋視窗的系所名稱／代碼解析、website 來源不顯示下拉選單與送出按鈕，以及斜線指令維持 11 個。同日在 Discord 實機確認：website 來源的課程查詢與翻頁只顯示關鍵字搜尋說明，沒有下拉選單與「送出查詢」。

Discord 實機測試（2026-12-04，`NPTU_DEFAULT_SOURCE=website`）：`/panel` 面板與各項功能皆正常。尚未實測的只有**實際送出請假申請**與**撤回假單**（見上方請假功能）。
