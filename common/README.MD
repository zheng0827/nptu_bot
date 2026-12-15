# common：通用資料來源

`common/` 是獨立於 `website/` 與 `application/` 之外的**通用來源**。

凡是直接對接校內公開網頁或獨立系統、不需要區分 APP / RWD 網站登入態的功能，都實作在這裡，由 `NptuRequester` 統一呼叫；無論 `.env` 中的 `NPTU_DEFAULT_SOURCE` 設為 `website` 或 `application`，都能直接使用，只需要實作一次。

## 目前提供的功能

- **屏大圖書館場地預約總表**（`https://library.nptu.edu.tw/schedule/main.asp`）
  - 支援依日期（`r_date`）、場地（`r_type`）即時查詢與快取
  - 解析 14 個節次（第 1～4 節、N 節、第 5～9 節、A～D 節）的預約狀態（`O` / `X`）
  - 單一場地時搭配 `core/library_schedule_renderer.py` 繪製類課表圖表
