"""通用來源（common）常數定義：圖書館場地預約系統等跨來源共用端點。"""
from __future__ import annotations

LIBRARY_SCHEDULE_URL = "https://library.nptu.edu.tw/schedule/main.asp"
DEFAULT_TIMEOUT = 20.0
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# 屏大圖書館場地預約表 14 個節次（與 main.asp table1 欄位順序完全一致）
LIBRARY_PERIOD_SLOTS: tuple[dict[str, str], ...] = (
    {"id": "1", "label": "第1節", "time": "08:20-08:50"},
    {"id": "2", "label": "第2節", "time": "09:00-09:50"},
    {"id": "3", "label": "第3節", "time": "10:10-11:00"},
    {"id": "4", "label": "第4節", "time": "11:10-12:00"},
    {"id": "N", "label": "第N節", "time": "12:00-13:20"},
    {"id": "5", "label": "第5節", "time": "13:30-14:20"},
    {"id": "6", "label": "第6節", "time": "14:30-15:20"},
    {"id": "7", "label": "第7節", "time": "15:40-16:30"},
    {"id": "8", "label": "第8節", "time": "16:40-17:30"},
    {"id": "9", "label": "第9節", "time": "17:35-18:25"},
    {"id": "A", "label": "第A節", "time": "18:30-19:15"},
    {"id": "B", "label": "第B節", "time": "19:20-20:05"},
    {"id": "C", "label": "第C節", "time": "20:10-20:55"},
    {"id": "D", "label": "第D節", "time": "21:00-21:45"},
)

LIBRARY_PERIOD_IDS: tuple[str, ...] = tuple(slot["id"] for slot in LIBRARY_PERIOD_SLOTS)
LIBRARY_PERIOD_MAP: dict[str, dict[str, str]] = {slot["id"]: slot for slot in LIBRARY_PERIOD_SLOTS}

# 預設場地清單（若網站即時下拉選項尚未載入時作為備援）
DEFAULT_LIBRARY_VENUES: tuple[str, ...] = (
    "總館-8-1討論室",
    "總館-8-2討論室",
    "總館-8-3討論室",
    "總館-9-1討論室",
    "總館-9-2討論室",
    "總館-9-3討論室",
    "總館-視聽教室",
    "總館-教育訓練室",
    "總館-教學演示平台",
    "總館-創思手作坊",
    "分館-4-1討論室",
    "分館-4-2討論室",
    "分館-4-3討論室",
    "分館-4-4討論室",
    "分館-4-5討論室",
    "分館-多元教室",
)
