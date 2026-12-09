# `nptu_bot` 專案架構與開發指南

> 本文件說明 `nptu_bot` 的整體架構、每個檔案的職責，以及兩個資料來源共同遵守的資料結構規格（Data Contract）。

---

## 1. 系統分層架構

本專案採用 **Facade + Adapter 模式**：
* **前端與排程層 (`discord_bot.py` + `ui/`)**：只負責 Discord Slash Commands、Embed 互動面板與 DM 推播，**完全不碰任何 HTTP 請求或爬蟲邏輯**。
* **統一門面層 (`NptuRequester.py`)**：接收 Bot 呼叫，依 `.env` 的 `NPTU_DEFAULT_SOURCE`（`application` 或 `website`）路由到對應的 `Adapter.py`，並統一負責 SQLite 快取、跨學期彙整、GPA 計算、折線圖／課表繪圖與異動比對。
* **資料來源適配層 (`application/` & `website/`)**：各自實作 `core/base_adapter.py` 定義的 `BaseNptuAdapter` 抽象介面，將不同來源（行動屏大 APK vs 行動屏大 RWD 網站）的原始回傳轉換成**完全一致的資料結構**。

```mermaid
flowchart TD
    Main["main.py (程式進入點)"] --> Bot["discord_bot.py (Slash CMD + DM推播排程)"]
    Bot --> UI["ui/ (Panel / Views / Modals / Embed格式化)"]
    Bot --> Req["NptuRequester.py (統一門面 / 快取 / 彙整 / Diff引擎)"]
    UI --> Req

    Req --> Base["core/base_adapter.py (固定介面 BaseNptuAdapter)"]
    Req --> Core["core/ (storage / gpa / schedule & chart renderers)"]

    Base -. 實作 (已完成) .-> App["application/Adapter.py (APK來源)"]
    Base -. 實作 (已完成) .-> Web["website/Adapter.py (RWD網站來源)"]
```

---

## 2. 資料來源的實作原則

* 每個資料來源在自己的資料夾內實作 `BaseNptuAdapter`，並把原始資料**轉換成第 4 節規定的標準欄位名稱**；不要為了配合某個來源的原始格式而修改 `ui/formatters.py` 或 `NptuRequester.py`。
* 來源本身做不到的功能，在 Adapter 的 `unsupported_features` 宣告，UI 會透過 `ui/features.py` 自動隱藏對應的按鈕與指令。
* 需要新套件時補到 `requirements.txt`；需要額外環境變數時加到 `.env.example`（**嚴禁提交 `.env`**）。

---

## 3. 全專案檔案職責一覽

### 根目錄
| 檔案 | 職責說明 | 注意事項 |
| :--- | :--- | :--- |
| `main.py` | 程式進入點：載入 `.env`、設定 logging、初始化 `NptuRequester` 與啟動 `NptuBot`。 | — |
| `discord_bot.py` | 註冊所有 Discord Slash Commands（`/panel`, `/schedule`, `/score`, `/attendance`, `/leave`, `/reward`, `/alert`, `/course`, `/library`, `/classroom`, `/notify`, `/auth`）與背景 DM 推播排程 (`tasks.loop`)。 | 個人功能限 `DISCORD_OWNER_ID`，公開功能所有人皆可使用。 |
| `NptuRequester.py` | 統一門面：管理 `application` 與 `website` 兩個 Adapter、SQLite 快取、跨學期（學期／學年／在學期間）彙整、GPA 趨勢計算與成績／請假異動 Diff 引擎。 | 所有 Bot 請求必經此檔。 |
| `requirements.txt` | 本機 Conda 環境所需的 pip 套件清單。 | 新增依賴時補充。 |
| `.env.example` | 環境變數範本。 | 切勿把真實帳密、Token 或金鑰寫進來。 |
| `.gitignore` | 排除 `.env`、`data/`、`temp_data/`、Python 快取。 | 確保 `temp_data/` 與 `data/` 永不上傳 GitHub。 |

### `core/`（共用核心）
| 檔案 | 職責說明 | 注意事項 |
| :--- | :--- | :--- |
| `core/base_adapter.py` | 定義 `BaseNptuAdapter` 抽象基類、`NPTUError`/`NPTUAuthError` 例外，以及 `TempDataDumper`（自動將每次抓回的原始資料脫敏後存成 JSON 到 `temp_data/`）。 | **`website/Adapter.py` 必須繼承 `BaseNptuAdapter`。** |
| `core/storage.py` | 執行緒安全的 SQLite 儲存層 (`data/nptu_bot.sqlite3`)，管理 `auth_state`（依 `source` + `student_id` 分開存）、`api_cache`、`notify_snapshots`、`bot_settings`。 | `website` 可直接呼叫 `self.storage.save_auth("website", ...)` 存登入狀態。 |
| `core/gpa.py` | 屏大官方 4.0 等第績分換算（`A:80~100=4.0`、`B:70~79=3.0`、`C:60~69=2.0`、`D:50~59=1.0`、`E:1~49=0`、`X:0=0`）與加權平均統計。 | 依賴成績物件中的 `score`、`credits`、`pass_TXT`。 |
| `core/schedule_renderer.py` | Pillow 深色高畫質課表 PNG 繪圖器（自動 5/7 天、連堂合併、必選修雙色、自動偵測系統中文字體）。 | 依賴課表物件中的 `week_ID`、`lesson_ID`、`plan_OPEN_ID`、`subj_CNAME`、`room_CNAME`、`must_TXT`。 |
| `core/score_chart_renderer.py` | Pillow 深色高畫質「歷年學期成績平均趨勢折線圖」繪圖器。 | 由 `NptuRequester.get_score_trend()` 呼叫。 |

### `application/`（來源一：行動屏大 APK）
| 檔案 | 職責說明 | 注意事項 |
| :--- | :--- | :--- |
| `application/constants.py` | APK 端點清冊 (`API_CATALOG`)、節次對照 (`TIME_SLOTS`, `LESSON_MAP`)、選課階段 (`PHASE_MAP`)、請假假別與節次代碼對照 (`LEAVE_TYPE_MAP`, `LEAVE_LESSON_NAME_TO_ID`)。 | 已依實機回傳驗證完成。 |
| `application/crypto.py` | 3DES-ECB + PKCS7 + JS `encodeURIComponent` 路徑加密。 | 金鑰僅從 `.env` 的 `NPTU_APP_3DES_KEY` 讀取，零硬編碼。 |
| `application/client.py` | `httpx.AsyncClient` 非同步請求層，實作 OAuth 自動登入、903 刷新、902 重登、公私端點分流，以及寫入 `temp_data/`。 | 已修正明文 POST 傳參與 `profile` 持久化。 |
| `application/Adapter.py` | 實作 `BaseNptuAdapter`，已處理 `errorCode=310`（查無資料轉為 `[]`/`None`）與 `student_leave_list` 的 `data["leaveList"]` 解包。 | 可作為 `website/Adapter.py` 的最佳範本參考。 |

### `website/`（來源二：行動屏大 RWD 網站）
| 檔案 | 職責說明 | 注意事項 |
| :--- | :--- | :--- |
| `website/Adapter.py` | `WebsiteAdapter` 實作（並保留別名 `Adapter = WebsiteAdapter`），負責跨端點補齊欄位，並以 `unsupported_features` 宣告網站做不到的功能。 | 網站限制與欄位補法見 `website/README.MD`。 |
| `website/client.py` | `httpx.AsyncClient` 非同步請求層：Cookie Session 登入、Session 失效自動重新登入、公開查詢使用不帶登入 Cookie 的連線，以及寫入 `temp_data/`。 | — |
| `website/parser.py` | 將網站原始回應轉換為第 4 節的標準欄位（純資料轉換，不發請求）。 | — |
| `website/constants.py` | 網址、節次代碼對照、課程資訊欄位對照。 | — |

### `ui/`（Discord 互動介面）
| 檔案 | 職責說明 | 注意事項 |
| :--- | :--- | :--- |
| `ui/panel.py` | `/panel` 主控台按鈕面板（第一排個人校務限 Owner、第二排公開查詢所有人可用）。 | — |
| `ui/views_personal.py` | 課表、成績（含學期／學年下拉選單與折線圖按鈕）、缺曠、請假（含 Modal 與二次確認按鈕）、獎懲／預警互動 View。 | — |
| `ui/views_public.py` | 課程查詢（含每堂課專屬快速詳情按鈕與每週進度切換）、圖書查詢、教室查詢互動 View。 | — |
| `ui/features.py` | `supports()`：依目前資料來源 Adapter 的 `unsupported_features` 判斷功能是否顯示。 | — |
| `ui/formatters.py` | 所有 Embed 排版函式。 | **所有欄位名稱以此檔讀取的 Key 為最終標準（見第 4 節）。** |

---

## 4. `website/Adapter.py` 固定資料結構規格（Data Contract）

> [!IMPORTANT]
> `website/Adapter.py` 的每個方法都必須是 **`async def`**（請使用 `httpx.AsyncClient`，**切勿使用同步 `requests`** 以免卡死 Discord Bot 心跳）。
> 若某學期查無資料，請回傳 **`[]`**（清單型方法）或 **`None`**（物件型方法），**不要拋出例外**。

### A. 開發必守規則
1. **類別與別名**：保留 `class WebsiteAdapter(BaseNptuAdapter)`、`source_name = "website"` 與模組底部 `Adapter = WebsiteAdapter`。
2. **保留原始抓包到 `temp_data/`**：每次從網站抓回原始回應時，呼叫：
   ```python
   self.dumper.dump(self.source_name, endpoint_name, raw_payload, params=params)
   ```
   `TempDataDumper` 會自動遮罩密碼／Token 並存成 `temp_data/website_<endpoint>.json`。
3. **公私端點分流**：標記「免登入」的方法（課程、教室、圖書、校園地點）**不可要求或觸發個人帳號登入**。
4. **錯誤處理**：登入失敗請拋出 `NPTUAuthError`；一般網路或系統錯誤請拋出 `NPTUError`；尚未實作的端點可暫時保留 `raise NotImplementedError(...)`。

---

### B. 各方法必要回傳欄位對照表

#### 1. 登入與個人資料
* `async def login(self, force: bool = False) -> dict[str, Any]`
  * 回傳：`{"profile": {"std_CNAME": "學生姓名", ...}, "logged_in": True}`
* `def get_profile(self) -> dict[str, Any]`
  * 至少包含：`std_CNAME`（顯示於面板與課表／成績標題）。

#### 2. 學期清單：`get_semesters() -> list[dict]`
每筆元素需包含：
```json
{
  "syear": "115",
  "seme": "1",
  "default": "yes",
  "default_PHASE": "4",
  "syse_TXT": "115學年第1學期"
}
```
* `default`：當學期請設為 `"yes"`，其餘 `"no"`（`NptuRequester` 依此決定預設學期）。
* `seme`：`"1"` 上學期、`"2"` 下學期、`"3"` 暑期。

#### 3. 個人成績：`get_scores(year, term) -> list[dict]`
每筆科目需包含：
```json
{
  "syear": "113",
  "seme": "2",
  "subj_ID": "COS2007",
  "subj_CN": "資料結構",
  "score": "95.0",
  "score_TXT": "95",
  "credits": "3.0",
  "pass_TXT": "是",
  "course_CNAME": "專業",
  "must_TXT": "必",
  "sco_AVG": "學業平均：88.13  班級名次：8/51  已取得累計學分：46    操行成績：86"
}
```
* `score` / `score_TXT`：若尚未結算請給 `""`。
* `sco_AVG`：系統會自動以正則擷取其中的 `班級名次：X/Y`（單學期顯示於 Footer）與 `操行成績：Z`（單學期 Footer 與學年／在學總表）。

#### 4. 個人課表：`get_courses(year, term, phase) -> list[dict]`
每筆節次（一堂課若有 3 節會拆成 3 筆或每節一筆）需包含：
```json
{
  "week_ID": "1",
  "lesson_ID": "01",
  "plan_OPEN_ID": "1151000880",
  "subj_CNAME": "大數據分析程式設計",
  "room_CNAME": "五育樓203",
  "must_TXT": "必",
  "divs_CNAME": "電腦科學系"
}
```
* `week_ID`：`"1"`~`"7"`（週一～週日）。
* `lesson_ID`：`"M"`, `"01"`~`"09"`, `"N"`, `"A"`~`"D"`（`"1"`~`"9"` 也會自動補零）。
* `plan_OPEN_ID`：同一天相同的 `plan_OPEN_ID` 會被繪圖器自動合併成連堂卡片。

#### 5. 缺曠課統計：`get_leave_statistics(year, term) -> list[dict]`
每筆課程需包含：
```json
{
  "syear": "115",
  "seme": "1",
  "subj_ID": "COS3051",
  "subj_CNAME": "大數據分析程式設計",
  "leave_HOURS": "3",
  "abwol_HOURS": "0",
  "subj_TOTAL_HOURS": "54"
}
```
* `leave_HOURS`：請假節數；`abwol_HOURS`：曠課節數。

#### 6. 缺曠課紀錄（假單明細）：`get_leave_list(year, term, status="") -> list[dict]`
每筆紀錄需包含：
```json
{
  "excuse_DT": "115-10-29",
  "excuse_TXT": "公假",
  "cutclass_TXT": "",
  "cutclass_ID": "",
  "subj_CN": "大數據分析程式設計",
  "lesson_ID": "05,06,07",
  "check_M_TXT": "已核定",
  "reason": "參訪活動",
  "open_ID": "1151000880"
}
```
* 若為**曠課**，請讓 `cutclass_TXT`（如 `"曠課"`）或 `cutclass_ID` 非空，系統會自動歸類為「曠課」。
* `check_M_TXT` 同時用於背景 DM 推播偵測審核狀態變更。

#### 7. 請假申請與查詢
* `get_leave_ask_list(status="A") -> list[dict]`：每筆含 `excuse_DT`（8 碼 `YYYYMMDD`）、`excuse_ID`（`B`/`C`/`F`/`J`）、`syear`、`seme`、`reason`、`lesson_ID`。
* `get_leave_basic_data() -> dict`：
  ```json
  {
    "leaveTypeList": [{"EXCUSE_ID": "B", "EXCUSE_ID_TXT": "事假"}],
    "lessonList": [{"LESSON_ID": "1", "LESSON_CNAME": "01", "BTIME": "08:00", "ETIME": "08:50"}]
  }
  ```
* `submit_leave(excuse_date, lesson_ids, excuse_id, reason, file_base64="", file_type="jpg") -> dict`：
  * 傳入的 `excuse_date` 已正規化為 8 碼 `YYYYMMDD`。
  * 回傳：`{"result": True/False, "data": {"errorCode": "...", "errorDescription": "..."}, "reason": "..."}`。

#### 8. 個人獎懲 & 學習預警
* `get_rewards() -> list[dict] | Any`
* `get_score_alerts(year, term) -> list[dict] | Any`
  * 目前 UI 支援通用欄位自動排版，實機抓到結構後可透過 `temp_data/` 確認並統一。

#### 9. 免登入公開查詢（課程 / 教室 / 圖書）
* `get_course_year_term() -> list[dict]`：至少含 `syear`、`seme`。
* `query_school_courses(year, term, **filters) -> list[dict]`：
  ```json
  {
    "open_ID": "1151002143",
    "subj_CNAME": "量子力學導論(一)",
    "emp_CNAME": "郭柏辰",
    "room_CNAME": "敬業樓407 (46人)",
    "week_CNAME": "[3]",
    "lesson_CNAME": "[050607]",
    "credits": "3.0",
    "show_CLASS": "應物系",
    "must_TXT": "選",
    "stds_Y": "31",
    "std_MAX": "46"
  }
  ```
* `get_course_detail(open_id) -> list[dict] | dict`：
  * 支援欄位：`subj_CNAME`, `subj_ENAME`, `subj_ID`, `open_ID`, `emp_CNAME`, `show_CLASS`, `must_TXT`, `credits`, `hours`, `tchtype_TXT`, `lang1`, `lang2`, `lang3`, `score_WAY`, `target`, `outcomes`, `mastread`, `reference`, `othermm`, `syllabus`。
* `get_locations()` / `get_map_poi()`：回傳校園建築／地點清單（供 `/classroom` 使用）。
* `search_library_books(qtype, qtext, page=1)` / `get_library_book_detail(bib_ids)` / `get_library_open_time(month="")`：回傳館藏清單（含 `title`, `author`, `publisher`, `bibId`）與開館時間。

---

## 5. 如何開發與測試 `website/` 來源

1. **獨立單測（不啟動 Discord Bot）**：
   ```python
   import asyncio
   from dotenv import load_dotenv
   from NptuRequester import NptuRequester

   load_dotenv()

   async def main():
       req = NptuRequester(default_source="website")
       try:
           print(await req.get_semesters())
       finally:
           await req.close()

   asyncio.run(main())
   ```
2. **切換整個 Discord Bot 使用 `website` 來源**：
   修改本機 `.env` 中的：
   ```ini
   NPTU_DEFAULT_SOURCE=website
   ```
   重新執行 `python main.py`，所有 Slash Commands 與 `/panel` 都會自動改走 `website/Adapter.py`，完全不需改動任何 Bot 或 UI 程式碼。
3. **驗證資料結構**：執行測試後請檢查 `temp_data/website_*.json`，並比對 `temp_data/application_*.json` 確認關鍵鍵名一致。
