"""HTML 解析器：解析屏大圖書館場地預約系統（main.asp）的場地選單與預約總表。"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any

from common.constants import DEFAULT_LIBRARY_VENUES, LIBRARY_PERIOD_IDS, LIBRARY_PERIOD_MAP


class _LibraryScheduleHTMLParser(HTMLParser):
    """只解析可見的 <select name="r_type"> 與 <table id="table1">（自動忽略 HTML 註解）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_select = False
        self._in_option = False
        self._cur_opt_val = ""
        self._cur_opt_text: list[str] = []

        self._in_table1 = False
        self._in_tr = False
        self._in_td = False
        self._cur_row: list[str] = []
        self._cur_cell: list[str] = []

        self.venues: list[str] = []
        self.rows: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag_l == "select" and attr_map.get("name") == "r_type":
            self._in_select = True
        elif tag_l == "option" and self._in_select:
            self._in_option = True
            self._cur_opt_val = attr_map.get("value", "").strip()
            self._cur_opt_text = []
        elif tag_l == "table" and attr_map.get("id") == "table1":
            self._in_table1 = True
        elif tag_l == "tr" and self._in_table1:
            self._in_tr = True
            self._cur_row = []
        elif tag_l in ("td", "th") and self._in_tr:
            self._in_td = True
            self._cur_cell = []
        elif tag_l == "br" and self._in_td:
            self._cur_cell.append(" ")

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "select" and self._in_select:
            self._in_select = False
        elif tag_l == "option" and self._in_option:
            self._in_option = False
            val = self._cur_opt_val or "".join(self._cur_opt_text).strip()
            if val and val not in self.venues and "請下拉" not in val:
                self.venues.append(val)
        elif tag_l == "table" and self._in_table1:
            self._in_table1 = False
        elif tag_l == "tr" and self._in_tr:
            self._in_tr = False
            if self._cur_row:
                self.rows.append(self._cur_row)
        elif tag_l in ("td", "th") and self._in_td:
            self._in_td = False
            cleaned = " ".join("".join(self._cur_cell).split())
            self._cur_row.append(cleaned)

    def handle_data(self, data: str) -> None:
        if self._in_option:
            self._cur_opt_text.append(data)
        elif self._in_td:
            self._cur_cell.append(data)


def _extract_period_ids_from_header(header_cells: list[str]) -> list[str]:
    """從表頭第 5 欄之後抽出節次代碼（1~4, N, 5~9, A~D）；若格式變動則退回預設順序。"""
    extracted: list[str] = []
    for cell in header_cells[4:]:
        m = re.search(r"第\s*([0-9A-Za-z]+)\s*節", cell)
        if m:
            extracted.append(m.group(1).upper())
    if len(extracted) == len(LIBRARY_PERIOD_IDS):
        return extracted
    return list(LIBRARY_PERIOD_IDS)


def format_period_ranges(periods: list[str]) -> str:
    """把節次列表（例如 ['6', '7', 'A', 'B']）合併成易讀區間與時間（例如 '第6~7節 (14:30-16:30)、第A~B節 (18:30-20:05)'）。"""
    if not periods:
        return "無"
    order = {pid: idx for idx, pid in enumerate(LIBRARY_PERIOD_IDS)}
    valid = sorted({p.upper() for p in periods if p.upper() in order}, key=lambda p: order[p])
    if not valid:
        return "、".join(periods)

    groups: list[list[str]] = [[valid[0]]]
    for pid in valid[1:]:
        if order[pid] == order[groups[-1][-1]] + 1:
            groups[-1].append(pid)
        else:
            groups.append([pid])

    parts: list[str] = []
    for grp in groups:
        start_id, end_id = grp[0], grp[-1]
        start_time = LIBRARY_PERIOD_MAP[start_id]["time"].split("-")[0]
        end_time = LIBRARY_PERIOD_MAP[end_id]["time"].split("-")[1]
        if start_id == end_id:
            parts.append(f"第{start_id}節 ({start_time}-{end_time})")
        else:
            parts.append(f"第{start_id}~{end_id}節 ({start_time}-{end_time})")
    return "、".join(parts)


def parse_library_schedule_html(html: str) -> dict[str, Any]:
    """解析 main.asp HTML，回傳標準化的 venues 與 records。"""
    parser = _LibraryScheduleHTMLParser()
    parser.feed(html)

    venues = parser.venues or list(DEFAULT_LIBRARY_VENUES)
    if not parser.rows:
        return {"venues": venues, "records": []}

    header = parser.rows[0]
    period_ids = _extract_period_ids_from_header(header)

    records: list[dict[str, Any]] = []
    for row in parser.rows[1:]:
        if len(row) < 4:
            continue
        venue = row[0].strip()
        applicant = row[1].strip()
        date_str = row[2].strip()
        status = row[3].strip()
        if not venue and not applicant and not date_str:
            continue

        slot_cells = row[4:]
        slots: dict[str, bool] = {}
        periods: list[str] = []
        for idx, pid in enumerate(period_ids):
            cell_val = slot_cells[idx].strip().upper() if idx < len(slot_cells) else ""
            booked = cell_val == "O"
            slots[pid] = booked
            if booked:
                periods.append(pid)

        records.append(
            {
                "venue": venue,
                "applicant": applicant,
                "date": date_str,
                "status": status,
                "periods": periods,
                "period_text": format_period_ranges(periods),
                "slots": slots,
            }
        )

    return {"venues": venues, "records": records}
