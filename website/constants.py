"""行動屏大 RWD 網站 (https://rwdapp.nptu.edu.tw) 的 API 常數與代碼對照。"""
from __future__ import annotations

BASE_URL = "https://rwdapp.nptu.edu.tw/api"
SITE_ORIGIN = "https://rwdapp.nptu.edu.tw"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
DEFAULT_TIMEOUT = 20.0
SESSION_COOKIE = "connect.sid"

# 個人課表固定查「選課完成」階段（PHASE_MAP: "4" = 選課完成）
DEFAULT_PHASE = "4"

# 課程搜尋每頁 20 筆；最多抓 10 頁避免一次打太多請求
COURSE_SEARCH_MAX_PAGES = 10

# 網站節次代碼 -> 節次名稱（與 /course/options 回傳的 lesson 清單一致）
# 注意：網站的 "9" 是 A 節、"89" 才是 09 節，不能直接當成 application 的 LESSON_MAP 使用
LESSON_CODE_TO_NAME: dict[str, str] = {
    "78": "M",
    "1": "01",
    "2": "02",
    "3": "03",
    "4": "04",
    "45": "N",
    "5": "05",
    "6": "06",
    "7": "07",
    "8": "08",
    "89": "09",
    "9": "A",
    "10": "B",
    "11": "C",
    "12": "D",
}
LESSON_NAME_TO_CODE: dict[str, str] = {name: code for code, name in LESSON_CODE_TO_NAME.items()}

# 節次時間（與 /course/options 回傳一致），供 get_leave_basic_data 的 lessonList 使用
LESSON_TIMES: dict[str, tuple[str, str]] = {
    "M": ("07:00", "07:50"),
    "01": ("08:00", "08:50"),
    "02": ("09:00", "09:50"),
    "03": ("10:10", "11:00"),
    "04": ("11:10", "12:00"),
    "N": ("12:10", "13:00"),
    "05": ("13:30", "14:20"),
    "06": ("14:30", "15:20"),
    "07": ("15:40", "16:30"),
    "08": ("16:40", "17:30"),
    "09": ("17:35", "18:25"),
    "A": ("18:30", "19:15"),
    "B": ("19:20", "20:05"),
    "C": ("20:10", "20:55"),
    "D": ("21:00", "21:45"),
}
LESSON_ORDER: list[str] = list(LESSON_TIMES.keys())

# /course/{OPEN_ID} 各段落標題 -> 標準欄位
COURSE_DETAIL_SECTION_MAP: dict[str, str] = {
    "主要教學型態": "tchtype_TXT",
    "教學目標": "target",
    "預期學習成果": "outcomes",
    "每週課程內容及教學方法": "syllabus",
    "與預期學習成果搭配的多元評量": "score_WAY",
    "主要讀本": "mastread",
    "參考書目": "reference",
    "其他事項": "othermm",
}

# 「課程資訊」段落內 key -> 標準欄位
COURSE_DETAIL_INFO_MAP: dict[str, str] = {
    "班級": "show_CLASS",
    "學分": "credits",
    "授課時數": "hours",
    "選修別": "must_TXT",
    "科目名稱": "subj_CNAME",
    "科目英文名稱": "subj_ENAME",
    "任課教師": "emp_CNAME",
}

# /course/search 的 courseInfo 文字內 key -> 標準欄位
COURSE_INFO_MAP: dict[str, str] = {
    "科目代碼": "subj_ID",
    "任課教師": "emp_CNAME",
    "班級": "show_CLASS",
    "地點": "room_CNAME",
    "開課號碼(完整)": "open_ID",
}
