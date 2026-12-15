"""High-resolution dark-theme timetable PNG renderer for single-venue library bookings."""
from __future__ import annotations

import hashlib
import io
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw

from common.constants import LIBRARY_PERIOD_IDS, LIBRARY_PERIOD_MAP, LIBRARY_PERIOD_SLOTS
from core.schedule_renderer import (
    _draw_dashed_line,
    _load_font,
    _resolve_font_path,
    _wrap_text,
)

_TAIPEI = timezone(timedelta(hours=8))
_WEEKDAY_ZH = ("一", "二", "三", "四", "五", "六", "日")

# 核可預約使用的深色系柔和卡片色票（依申請人名稱穩定分配，方便一眼區分不同人）
_APPLICANT_PALETTE = (
    "#3A5B7C",  # 霧藍
    "#417865",  # 灰綠
    "#5E4B7A",  # 暮紫
    "#3A6F7C",  # 湖藍
    "#7A583B",  # 暖棕
    "#6B4C5B",  # 梅灰
    "#486B5A",  # 松綠
    "#4A5580",  # 靛藍
)
_PENDING_COLOR = "#8A6D2F"
_REJECTED_COLOR = "#7A3B3B"


def _format_date_with_weekday(date_str: str) -> str:
    """將 '2026/12/15' 轉為 '2026/12/15 (二)'；無法解析時原樣回傳。"""
    try:
        dt = datetime.strptime(date_str.strip(), "%Y/%m/%d")
        return f"{date_str.strip()} ({_WEEKDAY_ZH[dt.weekday()]})"
    except ValueError:
        return date_str.strip()


def _pick_card_color(applicant: str, status: str) -> str:
    st = status.strip()
    if "不核" in st or "退" in st or "取消" in st:
        return _REJECTED_COLOR
    if st and "核可" not in st:
        return _PENDING_COLOR
    digest = hashlib.sha256(applicant.encode("utf-8")).digest()
    return _APPLICANT_PALETTE[digest[0] % len(_APPLICANT_PALETTE)]


def _split_contiguous_runs(periods: Sequence[str]) -> list[tuple[int, int]]:
    """將節次代碼清單轉成連續的 (start_idx, end_idx) 區間（0-based）。"""
    order = {pid: idx for idx, pid in enumerate(LIBRARY_PERIOD_IDS)}
    indices = sorted({order[p.upper()] for p in periods if str(p).upper() in order})
    if not indices:
        return []
    runs: list[tuple[int, int]] = []
    start = prev = indices[0]
    for idx in indices[1:]:
        if idx == prev + 1:
            prev = idx
        else:
            runs.append((start, prev))
            start = prev = idx
    runs.append((start, prev))
    return runs


def _assign_lanes(blocks: list[dict[str, Any]]) -> None:
    """同一天內若有重疊時段，自動分配並排欄位（lane / total_lanes），避免卡片重疊遮蓋。"""
    by_col: dict[int, list[dict[str, Any]]] = {}
    for b in blocks:
        by_col.setdefault(b["col"], []).append(b)

    for col_blocks in by_col.values():
        col_blocks.sort(key=lambda b: (b["start"], b["end"]))
        # 先拆成互不重疊的群組（connected components）
        groups: list[list[dict[str, Any]]] = []
        for blk in col_blocks:
            if not groups:
                groups.append([blk])
                continue
            max_end = max(x["end"] for x in groups[-1])
            if blk["start"] <= max_end:
                groups[-1].append(blk)
            else:
                groups.append([blk])

        for grp in groups:
            lane_ends: list[int] = []
            for blk in grp:
                placed = False
                for lane_idx, lend in enumerate(lane_ends):
                    if blk["start"] > lend:
                        blk["lane"] = lane_idx
                        lane_ends[lane_idx] = blk["end"]
                        placed = True
                        break
                if not placed:
                    blk["lane"] = len(lane_ends)
                    lane_ends.append(blk["end"])
            total_lanes = max(1, len(lane_ends))
            for blk in grp:
                blk["total_lanes"] = total_lanes


def render_library_schedule_png(
    venue: str,
    records: Sequence[Mapping[str, Any]],
    *,
    selected_date: str = "",
    applicant_filter: str = "",
    max_dates: int = 7,
) -> bytes:
    """將單一場地的圖書館預約紀錄繪製成深色主題類課表 PNG。"""
    if selected_date:
        dates = [selected_date]
    else:
        found_dates = sorted({str(r.get("date") or "").strip() for r in records if str(r.get("date") or "").strip()})
        if found_dates:
            dates = found_dates[:max_dates]
        else:
            dates = [datetime.now(_TAIPEI).strftime("%Y/%m/%d")]

    date_to_col = {d: idx for idx, d in enumerate(dates)}

    # 計算畫布尺寸：依日期欄數自適應寬度，確保 1 天與多天都清晰美觀
    num_dates = len(dates)
    margin = 64
    banner_h = 132
    header_h = 110
    cell_h = 128
    time_col_w = 240
    date_col_w = 560 if num_dates == 1 else (420 if num_dates == 2 else (340 if num_dates <= 4 else 270))
    width = margin * 2 + time_col_w + num_dates * date_col_w
    height = margin * 2 + banner_h + header_h + len(LIBRARY_PERIOD_SLOTS) * cell_h

    img = Image.new("RGB", (width, height), "#181A1F")
    draw = ImageDraw.Draw(img)
    font_path = _resolve_font_path()

    title_font = _load_font(font_path, 42)
    subtitle_font = _load_font(font_path, 24)
    header_font = _load_font(font_path, 30 if num_dates <= 4 else 24)
    slot_id_font = _load_font(font_path, 34)
    slot_time_font = _load_font(font_path, 21)

    # 頂部標題區塊
    banner_top = margin
    banner_bottom = margin + banner_h - 16
    draw.rounded_rectangle(
        [margin, banner_top, width - margin, banner_bottom],
        radius=28,
        fill="#21252B",
    )
    draw.text(
        (margin + 36, banner_top + 40),
        f"{venue}  預約課表",
        fill="#FFFFFF",
        font=title_font,
        anchor="lm",
    )
    date_range_txt = dates[0] if len(dates) == 1 else f"{dates[0]} ~ {dates[-1]}（共 {len(dates)} 天）"
    sub_parts = [f"日期：{date_range_txt}"]
    if applicant_filter:
        sub_parts.append(f"申請人篩選：{applicant_filter}")
    sub_parts.append(f"預約筆數：{len(records)} 筆")
    draw.text(
        (margin + 36, banner_top + 88),
        " ｜ ".join(sub_parts),
        fill="#9AA3B5",
        font=subtitle_font,
        anchor="lm",
    )

    grid_top = margin + banner_h
    grid_bottom = grid_top + header_h + len(LIBRARY_PERIOD_SLOTS) * cell_h
    grid_left = margin
    grid_right = width - margin

    # 虛線網格
    for i in range(num_dates + 1):
        x = grid_left + time_col_w + i * date_col_w
        _draw_dashed_line(draw, (x, grid_top + header_h), (x, grid_bottom), "#282C34", width=2, dash=10, gap=10)
    for r in range(len(LIBRARY_PERIOD_SLOTS) + 1):
        y = grid_top + header_h + r * cell_h
        _draw_dashed_line(draw, (grid_left + time_col_w, y), (grid_right, y), "#282C34", width=2, dash=10, gap=10)

    # 星期／日期表頭列
    draw.rounded_rectangle(
        [grid_left, grid_top, grid_right, grid_top + header_h - 10],
        radius=24,
        fill="#21252B",
    )
    draw.text(
        (grid_left + time_col_w / 2, grid_top + (header_h - 10) / 2),
        "節次 / 時間",
        fill="#E5E9F0",
        font=header_font,
        anchor="mm",
    )
    for idx, d in enumerate(dates):
        cx = grid_left + time_col_w + idx * date_col_w + date_col_w / 2
        cy = grid_top + (header_h - 10) / 2
        draw.text((cx, cy), _format_date_with_weekday(d), fill="#E5E9F0", font=header_font, anchor="mm")

    # 左側節次時間欄
    draw.rounded_rectangle(
        [grid_left, grid_top + header_h, grid_left + time_col_w - 12, grid_bottom],
        radius=24,
        fill="#21252B",
    )
    for idx, slot in enumerate(LIBRARY_PERIOD_SLOTS):
        cx = grid_left + (time_col_w - 12) / 2
        cy = grid_top + header_h + idx * cell_h + cell_h / 2
        is_special = slot["id"] in {"N", "9"}
        id_color = "#E5C07B" if is_special else "#FFFFFF"
        draw.text((cx, cy - 18), slot["label"], fill=id_color, font=slot_id_font, anchor="mm")
        draw.text((cx, cy + 24), slot["time"], fill="#8B92A5", font=slot_time_font, anchor="mm")

    # 建立預約卡片區塊
    blocks: list[dict[str, Any]] = []
    for rec in records:
        d = str(rec.get("date") or "").strip()
        if d not in date_to_col:
            continue
        col = date_to_col[d]
        applicant = str(rec.get("applicant") or "未具名").strip()
        status = str(rec.get("status") or "").strip()
        periods = rec.get("periods") or []
        for start_idx, end_idx in _split_contiguous_runs(periods):
            start_pid = LIBRARY_PERIOD_IDS[start_idx]
            end_pid = LIBRARY_PERIOD_IDS[end_idx]
            t_start = LIBRARY_PERIOD_MAP[start_pid]["time"].split("-")[0]
            t_end = LIBRARY_PERIOD_MAP[end_pid]["time"].split("-")[1]
            p_label = f"第{start_pid}節" if start_pid == end_pid else f"第{start_pid}~{end_pid}節"
            blocks.append(
                {
                    "col": col,
                    "start": start_idx,
                    "end": end_idx,
                    "span": end_idx - start_idx + 1,
                    "applicant": applicant,
                    "status": status,
                    "meta": f"{p_label} ({t_start}-{t_end})" + (f"・{status}" if status else ""),
                    "lane": 0,
                    "total_lanes": 1,
                }
            )

    _assign_lanes(blocks)

    if not blocks:
        empty_font = _load_font(font_path, 34)
        cx = grid_left + time_col_w + (num_dates * date_col_w) / 2
        cy = grid_top + header_h + (len(LIBRARY_PERIOD_SLOTS) * cell_h) / 2
        draw.text((cx, cy), "此查詢條件下目前無人預約（全時段空閒）", fill="#6C7385", font=empty_font, anchor="mm")
    else:
        base_name_size = 30 if num_dates <= 3 else 24
        base_meta_size = 20 if num_dates <= 3 else 17

        for blk in blocks:
            col_x = grid_left + time_col_w + blk["col"] * date_col_w
            pad = 8
            lane_w = (date_col_w - pad * 2) / blk["total_lanes"]
            x1 = col_x + pad + blk["lane"] * lane_w + (3 if blk["lane"] > 0 else 0)
            x2 = col_x + pad + (blk["lane"] + 1) * lane_w - (3 if blk["lane"] < blk["total_lanes"] - 1 else 0)
            y1 = grid_top + header_h + blk["start"] * cell_h + pad
            y2 = grid_top + header_h + (blk["end"] + 1) * cell_h - pad
            card_w = x2 - x1
            card_h = y2 - y1

            radius = min(24, card_w / 3, card_h / 3)
            card_color = _pick_card_color(blk["applicant"], blk["status"])
            draw.rounded_rectangle([x1, y1, x2, y2], radius=radius, fill=card_color)

            scale = 0.85 if blk["total_lanes"] > 1 else 1.0
            name_size = max(18, int(base_name_size * scale))
            meta_size = max(14, int(base_meta_size * scale))
            name_font = _load_font(font_path, name_size)
            meta_font = _load_font(font_path, meta_size)

            max_text_w = max(40.0, card_w - 28)
            name_lines = _wrap_text(draw, blk["applicant"], name_font, max_text_w)
            meta_lines = _wrap_text(draw, blk["meta"], meta_font, max_text_w)

            # 單節高度較緊湊，限制行數避免文字溢出卡片
            max_name_lines = 2 if blk["span"] == 1 else 4
            if len(name_lines) > max_name_lines:
                name_lines = name_lines[:max_name_lines]
                name_lines[-1] = name_lines[-1][:-1] + "…"
            if blk["span"] == 1 and len(meta_lines) > 1:
                meta_lines = [meta_lines[0][:-1] + "…"]

            name_lh = name_size + 8
            meta_lh = meta_size + 6
            gap = 6
            total_h = len(name_lines) * name_lh + len(meta_lines) * meta_lh + gap
            cx = (x1 + x2) / 2
            cy = (y1 + y2) / 2
            cur_y = cy - total_h / 2 + name_lh / 2

            for line in name_lines:
                draw.text((cx, cur_y), line, fill="#FFFFFF", font=name_font, anchor="mm")
                cur_y += name_lh
            cur_y += gap - (name_lh - meta_lh) / 2
            for line in meta_lines:
                draw.text((cx, cur_y), line, fill="#DCE3F0", font=meta_font, anchor="mm")
                cur_y += meta_lh

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
