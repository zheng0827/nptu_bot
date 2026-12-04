"""將行動屏大 RWD 網站的原始回應轉換為 ARCHITECTURE.md 第 4 節規定的標準欄位。

本模組只做純資料轉換，不發送任何請求；跨端點補欄位（subj_ID、must_TXT）由 Adapter 負責。
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

from website.constants import (
    COURSE_DETAIL_INFO_MAP,
    COURSE_DETAIL_SECTION_MAP,
    COURSE_INFO_MAP,
    LESSON_CODE_TO_NAME,
    LESSON_TIMES,
)


def _s(value: Any) -> str:
    """None 轉為空字串，其餘轉字串並去除前後空白（網站部分欄位帶有尾端空白）。

    網站部分欄位缺值時會回傳字面字串 "undefined"，一併視為空字串。
    """
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text == "undefined" else text


def _dicts(items: Any) -> list[dict[str, Any]]:
    return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []


def _join(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(_s(v).rstrip(",:/ ") for v in value if _s(v))
    return _s(value)


def _split_kv(line: str) -> tuple[str, str] | None:
    """解析「key : value」或「key:value」格式的一行（只切第一個冒號，值內可再含冒號）。"""
    m = re.match(r"\s*([^:：]+?)\s*[:：]\s*(.*)$", line)
    if not m:
        return None
    return m.group(1).strip(), m.group(2).strip()


def split_semester_value(value: Any) -> tuple[str, str]:
    """"115-1" -> ("115", "1")。"""
    parts = _s(value).split("-", 1)
    return (parts[0], parts[1]) if len(parts) == 2 else (parts[0], "")


def lesson_code_to_name(code: Any) -> str:
    """網站節次代碼 -> 節次名稱（"2" -> "02"、"45" -> "N"、"9" -> "A"）；未知代碼原樣回傳。"""
    raw = _s(code)
    return LESSON_CODE_TO_NAME.get(raw, raw)


# --- 學期 ---
def parse_semesters(options: Mapping[str, Any], default_phase: str) -> list[dict[str, Any]]:
    default = options.get("default_semester")
    if isinstance(default, Mapping):
        default_pair = (_s(default.get("SYEAR")), _s(default.get("SEME")))
    else:
        default_pair = split_semester_value(default)

    rows: list[dict[str, Any]] = []
    for item in _dicts(options.get("semester")):
        syear, seme = split_semester_value(item.get("value"))
        if not syear or not seme:
            continue
        rows.append(
            {
                "syear": syear,
                "seme": seme,
                "default": "yes" if (syear, seme) == default_pair else "no",
                "default_PHASE": default_phase,
                "syse_TXT": _s(item.get("title")),
            }
        )
    return rows


# --- 成績 ---
def _score_number(score_txt: str) -> str:
    """"84" -> "84.0"；「停修」「抵免」、尚未結算、以及 0~100 以外的特殊代碼（例如 "-7"）-> ""。

    特殊代碼若轉成數字，GPA 模組會把它算成 X 等第並拉低平均，因此一律視為無分數。
    """
    try:
        value = float(score_txt)
    except ValueError:
        return ""
    return f"{value:.1f}" if 0 <= value <= 100 else ""


def parse_scores(
    payload: Mapping[str, Any],
    year: str,
    term: str,
    subj_ids: Mapping[str, str],
) -> list[dict[str, Any]]:
    sco_avg = _s(payload.get("SCO_AVG"))
    pass_map = {"Y": "是", "N": "否"}
    rows: list[dict[str, Any]] = []
    for item in _dicts(payload.get("score")):
        name = _s(item.get("SUBJ_CN"))
        score_txt = _s(item.get("SCORE_TXT"))
        rows.append(
            {
                "syear": str(year),
                "seme": str(term),
                "subj_ID": subj_ids.get(name, ""),
                "subj_CN": name,
                "score": _score_number(score_txt),
                "score_TXT": score_txt,
                "credits": _s(item.get("CREDITS")),
                "pass_TXT": pass_map.get(_s(item.get("PASS_YN")).upper(), ""),
                "course_CNAME": _s(item.get("COURSE_CNAME")),
                "must_TXT": _s(item.get("MUST_TXT")),
                "sco_AVG": sco_avg,
            }
        )
    return rows


# --- 課表 ---
def timetable_subject_ids(rows: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """科目名稱 -> 科目代碼，供成績與缺曠統計補 subj_ID。"""
    out: dict[str, str] = {}
    for r in rows:
        name, sid = _s(r.get("SUBJ_CNAME")), _s(r.get("SUBJ_ID"))
        if name and sid:
            out.setdefault(name, sid)
    return out


def parse_timetable(rows: Any, must_by_open_id: Mapping[str, str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in _dicts(rows):
        open_id = _s(r.get("OPEN_ID"))
        out.append(
            {
                "week_ID": _s(r.get("WEEK_ID")),
                "lesson_ID": lesson_code_to_name(r.get("LESSON_ID")),
                "plan_OPEN_ID": open_id,
                "subj_ID": _s(r.get("SUBJ_ID")),
                "subj_CNAME": _s(r.get("SUBJ_CNAME")),
                "room_CNAME": _s(r.get("ROOM_CNAME")),
                "emp_CNAME": _s(r.get("EMP_CNAMES")),
                "must_TXT": must_by_open_id.get(open_id, ""),
                "divs_CNAME": _s(r.get("DIVS_CNAME")),
            }
        )
    return out


# --- 缺曠 ---
def parse_absence_statistics(
    rows: Any,
    year: str,
    term: str,
    subj_ids: Mapping[str, str],
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in _dicts(rows):
        name = _s(r.get("SUBJ_CNAME"))
        out.append(
            {
                "syear": str(year),
                "seme": str(term),
                "subj_ID": subj_ids.get(name, ""),
                "subj_CNAME": name,
                "leave_HOURS": _s(r.get("LEAVE_HOURS")) or "0",
                "abwol_HOURS": _s(r.get("ABWOL_HOURS")) or "0",
                "subj_TOTAL_HOURS": _s(r.get("SUBJ_TOTAL_HOURS")) or "0",
                "deduct_TXT": _s(r.get("DEDUCT_TXT")),
            }
        )
    return out


def parse_leave_records(rows: Any, year: str, term: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in _dicts(rows):
        out.append(
            {
                "syear": str(year),
                "seme": str(term),
                "excuse_DT": _s(r.get("EXCUSE_DT_TXT")) or _s(r.get("EXCUSE_DT")),
                "excuse_ID": _s(r.get("EXCUSE_ID")),
                "excuse_TXT": _s(r.get("EXCUSE_ID_TXT")),
                "cutclass_TXT": _s(r.get("CUTCLASS_TXT")),
                "cutclass_ID": _s(r.get("CUTCLASS_ID")),
                "subj_CN": _s(r.get("SUBJ_CN")),
                "lesson_ID": _s(r.get("LESSON_CNAME")),
                "check_M": _s(r.get("CHECK_M")),
                "check_M_TXT": _s(r.get("CHECK_TXT")),
                "reason": _s(r.get("REASON")),
                "open_ID": _s(r.get("OPEN_ID")),
            }
        )
    return out


def parse_revokable_leaves(payload: Any, year: str, term: str) -> list[dict[str, Any]]:
    """/user/leave-application/getRevokable 回傳 {"list": [...]}。

    網站前端只用到 EXCUSE_ID、EXCUSE_DT（西元 8 碼）、LESSON_CNAME、FILE_PK 四個欄位，
    其餘欄位名稱尚未見過實際資料，因此保留原始欄位並以常見名稱嘗試對應。
    """
    rows = payload.get("list") if isinstance(payload, Mapping) else None
    out: list[dict[str, Any]] = []
    for r in _dicts(rows):
        item = dict(r)
        lesson = _s(r.get("LESSON_CNAME"))
        item.update(
            {
                "syear": str(year),
                "seme": str(term),
                "excuse_DT": _s(r.get("EXCUSE_DT")),
                "excuse_ID": _s(r.get("EXCUSE_ID")),
                "excuse_ID_TXT": _s(r.get("EXCUSE_ID_TXT")),
                "lessona": lesson,
                "lesson_ID": lesson,
                "file_PK": _s(r.get("FILE_PK")),
                "reason": _s(r.get("REASON")),
                "check_M": _s(r.get("CHECK_M")),
                "check_M_TXT": _s(r.get("CHECK_TXT") or r.get("CHECK_M_TXT")),
            }
        )
        out.append(item)
    return out


def parse_leave_basic_data(options: Mapping[str, Any]) -> dict[str, Any]:
    leave_types = [
        {"EXCUSE_ID": _s(t.get("value")), "EXCUSE_ID_TXT": _s(t.get("title"))}
        for t in _dicts(options.get("leaveType"))
        if _s(t.get("value"))
    ]
    lessons = [
        {"LESSON_ID": code, "LESSON_CNAME": name, "BTIME": LESSON_TIMES[name][0], "ETIME": LESSON_TIMES[name][1]}
        for code, name in LESSON_CODE_TO_NAME.items()
    ]
    return {"leaveTypeList": leave_types, "lessonList": lessons}


# --- 公開課程查詢 ---
def parse_course_departments(options: Mapping[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for d in _dicts(options.get("department")):
        dept_id = _s(d.get("value"))
        title = _s(d.get("title"))
        # title 形如 "代碼:系所名稱"，去掉前綴代碼
        name = title.split(":", 1)[1].strip() if ":" in title else title
        if dept_id:
            out.append({"deptID": dept_id, "deptName": name})
    return out


def parse_course_search_item(item: Mapping[str, Any]) -> dict[str, Any]:
    """courseName 形如 "(選)課程名稱[程]"；courseInfo 為多行「key : value」文字。"""
    name = _s(item.get("courseName"))
    must = ""
    m = re.match(r"^\((必|選|通)\)\s*(.*)$", name)
    if m:
        must, name = m.group(1), m.group(2).strip()

    row: dict[str, Any] = {
        "open_ID": _s(item.get("OPEN_ID")),
        "subj_CNAME": name,
        "must_TXT": must,
        "emp_CNAME": "",
        "room_CNAME": "",
        "week_CNAME": "",
        "lesson_CNAME": "",
        "credits": "",
        "show_CLASS": "",
        "stds_Y": "",
        "std_MAX": "",
        "subj_ID": "",
    }
    for line in _s(item.get("courseInfo")).splitlines():
        if line.strip().startswith("時間"):
            t = re.search(r"星期\s*\[([^\]]*)\]\s*-\s*\[([^\]]*)\]", line)
            if t:
                row["week_CNAME"] = f"[{t.group(1).strip()}]"
                row["lesson_CNAME"] = f"[{t.group(2).strip()}]"
            continue
        kv = _split_kv(line)
        if not kv:
            continue
        key, val = kv
        if key in COURSE_INFO_MAP:
            target = COURSE_INFO_MAP[key]
            if not (target == "open_ID" and row["open_ID"]):
                row[target] = val
        elif key == "學分":
            row["credits"] = val.split("/", 1)[0].strip()
        elif key.startswith("已選"):
            parts = val.split("/", 1)
            row["stds_Y"] = parts[0].strip()
            row["std_MAX"] = parts[1].strip() if len(parts) == 2 else ""
    return row


def parse_course_detail(sections: Any, open_id: str) -> dict[str, Any] | None:
    """/course/{OPEN_ID} 回傳 [{title, content}, ...]，轉成單一課程詳細資料 dict。"""
    secs = _dicts(sections)
    if not secs:
        return None
    item: dict[str, Any] = {"open_ID": str(open_id), "subj_ID": ""}
    for sec in secs:
        title = _s(sec.get("title"))
        content = sec.get("content") if isinstance(sec.get("content"), str) else _s(sec.get("content"))
        if title == "課程資訊":
            for line in content.splitlines():
                kv = _split_kv(line)
                if kv and kv[0] in COURSE_DETAIL_INFO_MAP:
                    item[COURSE_DETAIL_INFO_MAP[kv[0]]] = re.sub(r"\s{2,}", " ", kv[1])
        elif title == "授課語言":
            langs = [kv[1] for kv in (_split_kv(x) for x in content.splitlines()) if kv and kv[1]]
            for idx, lang in enumerate(langs[:3], start=1):
                item[f"lang{idx}"] = lang
        elif title in COURSE_DETAIL_SECTION_MAP:
            item[COURSE_DETAIL_SECTION_MAP[title]] = content.strip()
    return item


# --- 圖書館 ---
def parse_library_search(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for b in _dicts(payload.get("data")):
        isbn = b.get("ISBN")
        out.append(
            {
                "bibId": _s(b.get("mid")),
                "title": _s(b.get("name")).rstrip(" /"),
                "author": _join(b.get("author")),
                "publisher": _join(b.get("publisher")),
                "pubYear": _join(b.get("publishDate")),
                "isbn": _join(isbn) if isinstance(isbn, list) else _s(isbn),
                "bookCount": b.get("bookCount"),
                "lang": _s(b.get("lang")),
            }
        )
    return out


def parse_library_book(payload: Mapping[str, Any], bib_id: str) -> dict[str, Any]:
    return {
        "bibId": str(bib_id),
        "title": _s(payload.get("title")),
        "author": _join(payload.get("authors")),
        "publisher": _join(payload.get("publishers")),
        "pubYear": _s(payload.get("publish_year")),
        "holdings": payload.get("holdings") if isinstance(payload.get("holdings"), list) else [],
        "electronic_resource_url": _s(payload.get("electronic_resource_url")),
    }
