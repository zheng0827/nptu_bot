"""Public (no-login) interactive Views and Modals open to all server members."""
from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Coroutine

import discord

from NptuRequester import NptuRequester
from ui.features import supports
from ui.formatters import (
    build_classroom_embed,
    build_course_detail_embed,
    build_generic_personal_embed,
    build_library_schedule_embed,
    build_library_search_embed,
    build_public_courses_embed,
)

BackCallback = Callable[[discord.Interaction], Coroutine[Any, Any, None]]


def _resolve_dept_id(depts: list[dict[str, Any]], query: str) -> str:
    """Resolve a user-typed department name or code into NPTU deptID."""
    q = query.strip()
    if not q:
        return ""
    q_lower = q.lower()
    for d in depts:
        for id_key in ("deptID", "DEPT_ID", "divs_ID", "DIVS_ID", "id", "ID", "CODE", "code"):
            val = str(d.get(id_key) or "").strip()
            if val and val.lower() == q_lower:
                return val
    for d in depts:
        name = " ".join(
            str(d.get(k) or "")
            for k in ("deptName", "DEPT_NAME", "divs_CNAME", "DIVS_CNAME", "name", "NAME", "CNAME")
        ).lower()
        if q_lower in name:
            for id_key in ("deptID", "DEPT_ID", "divs_ID", "DIVS_ID", "id", "ID", "CODE", "code"):
                val = str(d.get(id_key) or "").strip()
                if val:
                    return val
    return q


def _parse_week_and_lessons(raw: str) -> tuple[str, str, str]:
    """Parse inputs like '3', '3 01-04', '01-04', or '2 5-7' into (weekID, lessonStartID, lessonEndID)."""
    text = raw.strip()
    if not text:
        return "", "", ""
    tokens = text.replace("～", "-").replace("~", "-").split()
    week_id = ""
    lesson_start = ""
    lesson_end = ""
    for tok in tokens:
        if "-" in tok:
            parts = tok.split("-", 1)
            lesson_start = parts[0].strip().zfill(2) if parts[0].strip().isdigit() else parts[0].strip().upper()
            lesson_end = parts[1].strip().zfill(2) if parts[1].strip().isdigit() else parts[1].strip().upper()
        elif not week_id and tok in {"1", "2", "3", "4", "5", "6", "7"}:
            week_id = tok
        elif not lesson_start:
            lesson_start = tok.zfill(2) if tok.isdigit() else tok.upper()
            lesson_end = lesson_start
    return week_id, lesson_start, lesson_end


class CourseSearchModal(discord.ui.Modal, title="📚 免登入全校課程進階搜尋"):
    subject_name = discord.ui.TextInput(label="課程名稱關鍵字（可留空）", placeholder="例如：資料結構 / 量子", required=False)
    teacher_name = discord.ui.TextInput(label="授課教師（可留空）", placeholder="例如：郭柏辰", required=False)
    dept_query = discord.ui.TextInput(label="系所名稱或代碼（可留空）", placeholder="例如：電腦科學 / 應物 / 34CM", required=False)
    week_lesson = discord.ui.TextInput(label="星期與節次（可留空）", placeholder="例如：3 或 3 01-04（週三第1~4節）", required=False)
    year_term = discord.ui.TextInput(label="學年-學期（留空自動抓最新）", placeholder="例如：115-1", required=False)

    def __init__(
        self,
        requester: NptuRequester,
        on_back: BackCallback | None = None,
        filter_options: dict[str, list[dict[str, str]]] | None = None,
    ):
        super().__init__()
        self.requester = requester
        self.on_back = on_back
        self.filter_options = filter_options

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        year = None
        term = None
        yt = str(self.year_term.value or "").strip()
        if "-" in yt:
            parts = yt.split("-", 1)
            year, term = parts[0].strip(), parts[1].strip()
        try:
            opts = self.filter_options
            if opts is None:
                try:
                    opts = await self.requester.get_course_filter_options(year=year)
                except Exception:
                    opts = None

            dept_id = ""
            dept_raw = str(self.dept_query.value or "").strip()
            if dept_raw:
                depts = await self.requester.get_course_departments(year=year)
                dept_id = _resolve_dept_id(depts, dept_raw)

            week_id, lesson_start, lesson_end = _parse_week_and_lessons(str(self.week_lesson.value or ""))
            res = await self.requester.query_school_courses(
                year=year,
                term=term,
                subjectName=str(self.subject_name.value or "").strip(),
                teacherName=str(self.teacher_name.value or "").strip(),
                deptID=dept_id,
                weekID=week_id,
                lessonStartID=lesson_start,
                lessonEndID=lesson_end,
            )
            view = CourseQueryView(
                self.requester,
                res,
                page=0,
                on_back=self.on_back,
                filter_options=opts,
                selected_year=res.get("year"),
                selected_term=res.get("term"),
                selected_dept=dept_id,
            )
            await interaction.edit_original_response(embed=build_public_courses_embed(res, page=0), view=view, attachments=[])
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 課程查詢失敗", description=str(exc), color=0xE74C3C),
            )


class CourseDetailView(discord.ui.View):
    """View shown when inspecting a single course's syllabus/detail, with Syllabus toggle & Back."""

    def __init__(
        self,
        requester: NptuRequester,
        detail: Any,
        result: dict[str, Any] | None = None,
        page: int = 0,
        on_back: BackCallback | None = None,
        show_syllabus: bool = False,
        filter_options: dict[str, list[dict[str, str]]] | None = None,
    ):
        super().__init__(timeout=None)
        self.requester = requester
        self.detail = detail
        self.result = result
        self.page = page
        self.on_back = on_back
        self.show_syllabus = show_syllabus
        self.filter_options = filter_options

    @discord.ui.button(label="📑 切換每週進度／課程簡介", style=discord.ButtonStyle.success)
    async def btn_toggle_syllabus(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.show_syllabus = not self.show_syllabus
        await interaction.response.edit_message(
            embed=build_course_detail_embed(self.detail, show_syllabus=self.show_syllabus),
            view=self,
        )

    @discord.ui.button(label="⬅️ 返回課程列表", style=discord.ButtonStyle.primary)
    async def btn_back_list(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.result:
            view = CourseQueryView(
                self.requester,
                self.result,
                page=self.page,
                on_back=self.on_back,
                filter_options=self.filter_options,
            )
            await interaction.response.edit_message(
                embed=build_public_courses_embed(self.result, page=self.page),
                view=view,
            )
        else:
            await interaction.response.send_modal(
                CourseSearchModal(self.requester, on_back=self.on_back, filter_options=self.filter_options)
            )

    @discord.ui.button(label="🔍 重新搜尋", style=discord.ButtonStyle.secondary)
    async def btn_search(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            CourseSearchModal(self.requester, on_back=self.on_back, filter_options=self.filter_options)
        )

    @discord.ui.button(label="🏠 返回主控台", style=discord.ButtonStyle.secondary)
    async def btn_home(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.on_back:
            await self.on_back(interaction)
        else:
            await interaction.response.defer()


class CourseQueryView(discord.ui.View):
    """Public course query panel: pick Semester / Dept / Common via dropdowns, then click Submit."""

    PAGE_SIZE = 8
    OPT_BATCH = 23

    def __init__(
        self,
        requester: NptuRequester,
        result: dict[str, Any] | None = None,
        page: int = 0,
        on_back: BackCallback | None = None,
        filter_options: dict[str, list[dict[str, str]]] | None = None,
        dept_batch: int = 0,
        common_batch: int = 0,
        selected_year: str | None = None,
        selected_term: str | None = None,
        selected_dept: str = "",
        selected_common: str = "",
    ):
        super().__init__(timeout=None)
        self.requester = requester
        self.result = result
        self.on_back = on_back
        self.page = page
        self.filter_options = filter_options or {"year_terms": [], "departments": [], "commons": []}
        self.dept_batch = dept_batch
        self.common_batch = common_batch

        cur_filters = (self.result or {}).get("filters") or {}
        year_terms = self.filter_options.get("year_terms") or []
        default_y = year_terms[0]["year"] if year_terms else ""
        default_t = year_terms[0]["term"] if year_terms else ""

        self.selected_year = str(selected_year or (self.result or {}).get("year") or default_y or "")
        self.selected_term = str(selected_term or (self.result or {}).get("term") or default_t or "")
        self.selected_dept = str(selected_dept if selected_dept != "" else cur_filters.get("deptID") or "")
        self.selected_common = str(selected_common if selected_common != "" else cur_filters.get("commonID") or "")

        self._browse_all = supports(requester, "course_browse_all")
        if not self._browse_all:
            self.remove_item(self.btn_submit_query)
        self._build_selects()

    def _selection_summary_embed(self) -> discord.Embed:
        yt_label = f"{self.selected_year} 學年第 {self.selected_term} 學期" if self.selected_year else "最新學期（自動）"
        dept_map = {d["id"]: d["name"] for d in (self.filter_options.get("departments") or [])}
        comm_map = {c["id"]: c["name"] for c in (self.filter_options.get("commons") or [])}
        dept_label = dept_map.get(self.selected_dept, self.selected_dept) if self.selected_dept else "不限系所"
        comm_label = comm_map.get(self.selected_common, self.selected_common) if self.selected_common else "不限共選"

        # 資料來源不支援下拉選單瀏覽時（website），不顯示選單與「送出查詢」的操作說明
        if not self._browse_all:
            if self.result is not None:
                return build_public_courses_embed(self.result, page=self.page)
            return discord.Embed(
                title="📚 屏大全校課程查詢（免登入）",
                description=(
                    "可透過下方操作查詢課程：\n"
                    "• **🔍 關鍵字搜尋**：輸入課名或教師（必填其一），可再加上系所、星期與節次、學期篩選\n"
                    "查詢到課表後，可直接用選單挑選課程查看完整資訊與每週進度。"
                ),
                color=0x1ABC9C,
            )

        if self.result is not None:
            embed = build_public_courses_embed(self.result, page=self.page)
            embed.description = (
                f"**目前篩選條件**：學期 `{yt_label}` ｜ 系所 `{dept_label}` ｜ 共選 `{comm_label}`\n"
                "切換下方選單後，請按 **✅ 送出查詢** 重新查詢；或用第一排選單查看課程大綱。"
            )
            return embed

        return discord.Embed(
            title="📚 屏大全校課程查詢（免登入）",
            description=(
                f"**目前選擇條件**：\n"
                f"• **學期**：`{yt_label}`\n"
                f"• **系所**：`{dept_label}`\n"
                f"• **共選／通識**：`{comm_label}`\n\n"
                "請先在下方下拉選單選擇欲查詢的 **學期／系所／共選**，再點擊 **✅ 送出查詢** 按鈕送出請求；"
                "或點擊 **🔍 關鍵字搜尋** 依課名、教師、星期節次篩選。"
            ),
            color=0x1ABC9C,
        )

    def _build_selects(self) -> None:
        # Row 0: Course detail selector when results are loaded
        if self.result:
            courses = self.result.get("courses") or []
            start = self.page * self.PAGE_SIZE
            chunk = courses[start : start + self.PAGE_SIZE]
            course_opts: list[discord.SelectOption] = []
            for idx, course in enumerate(chunk, start=1):
                name = str(course.get("subj_CNAME") or course.get("subj_CN") or f"課程{idx}").strip()
                teacher = str(course.get("emp_CNAME") or "-").strip()
                room = str(course.get("room_CNAME") or "-").split("(")[0].strip()
                open_id = str(course.get("open_ID") or course.get("plan_OPEN_ID") or "").strip()
                if not open_id:
                    continue
                course_opts.append(
                    discord.SelectOption(
                        label=f"{idx}. {name}"[:100],
                        description=f"教師：{teacher}｜教室：{room}｜{open_id}"[:100],
                        value=open_id,
                    )
                )
            if course_opts:
                course_sel = discord.ui.Select(
                    placeholder="📖 選擇課程查看完整資訊與每週進度...",
                    options=course_opts,
                    row=0,
                )
                course_sel.callback = self._on_select_course
                self.add_item(course_sel)

        if not self._browse_all:
            return

        # Row 1: Semester (year_term) dropdown
        year_terms = self.filter_options.get("year_terms") or []
        if year_terms:
            yt_opts = [
                discord.SelectOption(
                    label=yt["name"][:100],
                    value=yt["id"],
                    default=(yt["year"] == self.selected_year and yt["term"] == self.selected_term),
                )
                for yt in year_terms[:25]
            ]
            yt_sel = discord.ui.Select(placeholder="📅 選擇查詢學期...", options=yt_opts, row=1)
            yt_sel.callback = self._on_pick_year_term
            self.add_item(yt_sel)

        # Row 2: Department (deptID) dropdown with "不限系所" + batch switching
        depts = self.filter_options.get("departments") or []
        if depts:
            total_batches = max(1, (len(depts) + self.OPT_BATCH - 1) // self.OPT_BATCH)
            batch_idx = self.dept_batch % total_batches
            slice_depts = depts[batch_idx * self.OPT_BATCH : (batch_idx + 1) * self.OPT_BATCH]
            dept_opts = [
                discord.SelectOption(label="🏫 不限系所", value="__NONE__", default=(not self.selected_dept))
            ]
            for d in slice_depts:
                dept_opts.append(
                    discord.SelectOption(
                        label=f"{d['name']}"[:100],
                        description=f"系所代碼：{d['id']}"[:100],
                        value=d["id"],
                        default=(d["id"] == self.selected_dept),
                    )
                )
            if total_batches > 1:
                next_idx = (batch_idx + 1) % total_batches
                dept_opts.append(
                    discord.SelectOption(
                        label=f"➡️ 切換其他系所（目前第 {batch_idx + 1}/{total_batches} 批）",
                        value=f"__NEXT_BATCH__:{next_idx}",
                    )
                )
            dept_sel = discord.ui.Select(
                placeholder=f"🏫 選擇系所（第 {batch_idx + 1}/{total_batches} 批）...",
                options=dept_opts[:25],
                row=2,
            )
            dept_sel.callback = self._on_pick_dept
            self.add_item(dept_sel)

        # Row 3: Common / General Education (commonID) dropdown
        commons = self.filter_options.get("commons") or []
        if commons:
            total_cb = max(1, (len(commons) + self.OPT_BATCH - 1) // self.OPT_BATCH)
            cb_idx = self.common_batch % total_cb
            slice_commons = commons[cb_idx * self.OPT_BATCH : (cb_idx + 1) * self.OPT_BATCH]
            common_opts = [
                discord.SelectOption(label="🌐 不限共選／通識", value="__NONE__", default=(not self.selected_common))
            ]
            for c in slice_commons:
                common_opts.append(
                    discord.SelectOption(
                        label=f"{c['name']}"[:100],
                        description=f"共選代碼：{c['id']}"[:100],
                        value=c["id"],
                        default=(c["id"] == self.selected_common),
                    )
                )
            if total_cb > 1:
                next_cb = (cb_idx + 1) % total_cb
                common_opts.append(
                    discord.SelectOption(
                        label=f"➡️ 切換其他共選（第 {cb_idx + 1}/{total_cb} 批）",
                        value=f"__NEXT_BATCH__:{next_cb}",
                    )
                )
            common_sel = discord.ui.Select(
                placeholder="🌐 選擇共選／通識課程...",
                options=common_opts[:25],
                row=3,
            )
            common_sel.callback = self._on_pick_common
            self.add_item(common_sel)

    def _clone(
        self,
        result: dict[str, Any] | None = None,
        page: int = 0,
        dept_batch: int | None = None,
        common_batch: int | None = None,
        selected_year: str | None = None,
        selected_term: str | None = None,
        selected_dept: str | None = None,
        selected_common: str | None = None,
        filter_options: dict[str, list[dict[str, str]]] | None = None,
    ) -> "CourseQueryView":
        return CourseQueryView(
            self.requester,
            result if result is not None else self.result,
            page=page,
            on_back=self.on_back,
            filter_options=filter_options if filter_options is not None else self.filter_options,
            dept_batch=self.dept_batch if dept_batch is None else dept_batch,
            common_batch=self.common_batch if common_batch is None else common_batch,
            selected_year=self.selected_year if selected_year is None else selected_year,
            selected_term=self.selected_term if selected_term is None else selected_term,
            selected_dept=self.selected_dept if selected_dept is None else selected_dept,
            selected_common=self.selected_common if selected_common is None else selected_common,
        )

    async def _on_select_course(self, interaction: discord.Interaction) -> None:
        open_id = interaction.data["values"][0]
        await interaction.response.defer()
        try:
            detail = await self.requester.get_course_detail(open_id)
            embed = build_course_detail_embed(detail, show_syllabus=False)
            detail_view = CourseDetailView(
                self.requester,
                detail,
                self.result,
                self.page,
                on_back=self.on_back,
                filter_options=self.filter_options,
            )
            await interaction.edit_original_response(embed=embed, view=detail_view, attachments=[])
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 查詢課程詳情失敗", description=str(exc), color=0xE74C3C),
                view=self,
            )

    async def _on_pick_year_term(self, interaction: discord.Interaction) -> None:
        val = interaction.data["values"][0]
        new_y, new_t = val.split(":", 1)
        await interaction.response.defer()
        new_opts = self.filter_options
        if new_y != self.selected_year:
            try:
                new_opts = await self.requester.get_course_filter_options(year=new_y)
            except Exception:
                pass
        new_view = self._clone(
            page=self.page,
            selected_year=new_y,
            selected_term=new_t,
            dept_batch=0,
            filter_options=new_opts,
        )
        await interaction.edit_original_response(embed=new_view._selection_summary_embed(), view=new_view)

    async def _on_pick_dept(self, interaction: discord.Interaction) -> None:
        val = interaction.data["values"][0]
        if val.startswith("__NEXT_BATCH__:"):
            next_batch = int(val.split(":", 1)[1])
            new_view = self._clone(page=self.page, dept_batch=next_batch)
            await interaction.response.edit_message(embed=new_view._selection_summary_embed(), view=new_view)
            return
        dept_val = "" if val == "__NONE__" else val
        new_view = self._clone(page=self.page, selected_dept=dept_val)
        await interaction.response.edit_message(embed=new_view._selection_summary_embed(), view=new_view)

    async def _on_pick_common(self, interaction: discord.Interaction) -> None:
        val = interaction.data["values"][0]
        if val.startswith("__NEXT_BATCH__:"):
            next_cb = int(val.split(":", 1)[1])
            new_view = self._clone(page=self.page, common_batch=next_cb)
            await interaction.response.edit_message(embed=new_view._selection_summary_embed(), view=new_view)
            return
        comm_val = "" if val == "__NONE__" else val
        new_view = self._clone(page=self.page, selected_common=comm_val)
        await interaction.response.edit_message(embed=new_view._selection_summary_embed(), view=new_view)

    @discord.ui.button(label="✅ 送出查詢", style=discord.ButtonStyle.success, row=4)
    async def btn_submit_query(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            filters: dict[str, str] = {}
            if self.selected_dept:
                filters["deptID"] = self.selected_dept
            if self.selected_common:
                filters["commonID"] = self.selected_common
            res = await self.requester.query_school_courses(
                year=self.selected_year or None,
                term=self.selected_term or None,
                **filters,
            )
            new_view = self._clone(result=res, page=0)
            await interaction.edit_original_response(
                embed=new_view._selection_summary_embed(),
                view=new_view,
                attachments=[],
            )
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 查詢課程失敗", description=str(exc), color=0xE74C3C),
                view=self,
            )

    @discord.ui.button(label="🔍 關鍵字搜尋", style=discord.ButtonStyle.primary, row=4)
    async def btn_search(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            CourseSearchModal(self.requester, on_back=self.on_back, filter_options=self.filter_options)
        )

    @discord.ui.button(label="◀ 上頁", style=discord.ButtonStyle.secondary, row=4)
    async def btn_prev(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.result and self.page > 0:
            new_page = self.page - 1
            new_view = self._clone(page=new_page)
            await interaction.response.edit_message(
                embed=new_view._selection_summary_embed(),
                view=new_view,
            )
        else:
            await interaction.response.defer()

    @discord.ui.button(label="下頁 ▶", style=discord.ButtonStyle.secondary, row=4)
    async def btn_next(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.result:
            total = len(self.result.get("courses") or [])
            if (self.page + 1) * self.PAGE_SIZE < total:
                new_page = self.page + 1
                new_view = self._clone(page=new_page)
                await interaction.response.edit_message(
                    embed=new_view._selection_summary_embed(),
                    view=new_view,
                )
                return
        await interaction.response.defer()

    @discord.ui.button(label="🏠 返回主控台", style=discord.ButtonStyle.secondary, row=4)
    async def btn_back(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.on_back:
            await self.on_back(interaction)
        else:
            await interaction.response.defer()


class LibrarySearchModal(discord.ui.Modal, title="📖 屏大圖書館館藏查詢"):
    qtext = discord.ui.TextInput(label="搜尋關鍵字", placeholder="例如：Python / 演算法", required=True)
    qtype = discord.ui.TextInput(label="查詢類型 (title / author / keyword / isbn)", default="title", required=True)

    def __init__(self, requester: NptuRequester, on_back: BackCallback | None = None):
        super().__init__()
        self.requester = requester
        self.on_back = on_back

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        qtext = str(self.qtext.value).strip()
        qtype = str(self.qtype.value or "title").strip().lower()
        try:
            data = await self.requester.search_library_books(qtext=qtext, qtype=qtype, page=1)
            view = LibraryView(self.requester, on_back=self.on_back)
            await interaction.edit_original_response(
                embed=build_library_search_embed(qtext, qtype, data),
                view=view,
                attachments=[],
            )
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 圖書查詢失敗", description=str(exc), color=0xE74C3C),
            )


class LibraryView(discord.ui.View):
    """Public library search & opening hours hub."""

    def __init__(self, requester: NptuRequester, on_back: BackCallback | None = None):
        super().__init__(timeout=None)
        self.requester = requester
        self.on_back = on_back
        if not supports(requester, "library_open_time"):
            self.remove_item(self.btn_open_time)

    @discord.ui.button(label="🔍 搜尋館藏", style=discord.ButtonStyle.primary)
    async def btn_search(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(LibrarySearchModal(self.requester, on_back=self.on_back))

    @discord.ui.button(label="🕒 開館時間", style=discord.ButtonStyle.secondary)
    async def btn_open_time(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            data = await self.requester.get_library_open_time()
            embed = build_generic_personal_embed("🕒 屏大圖書館開館時間", data, "查無開館時間資料。")
            await interaction.edit_original_response(embed=embed, view=self, attachments=[])
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 查詢開館時間失敗", description=str(exc), color=0xE74C3C),
                view=self,
            )

    @discord.ui.button(label="🏛️ 場地預約", style=discord.ButtonStyle.success)
    async def btn_venue_schedule(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            res = await self.requester.query_library_schedule()
            view = LibraryScheduleView(self.requester, res, on_back=self.on_back)
            await interaction.edit_original_response(
                embed=build_library_schedule_embed(res, page=0, page_size=view.PAGE_SIZE),
                view=view,
                attachments=view.build_attachments(),
            )
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 查詢場地預約失敗", description=str(exc), color=0xE74C3C),
                view=self,
            )

    @discord.ui.button(label="🏠 返回主控台", style=discord.ButtonStyle.secondary)
    async def btn_back(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.on_back:
            await self.on_back(interaction)
        else:
            await interaction.response.defer()


class ClassroomSearchModal(discord.ui.Modal, title="🏫 免登入教室與地點查詢"):
    keyword = discord.ui.TextInput(label="教室或建築關鍵字", placeholder="例如：民生 / 屏商 / 電腦（可留空）", required=False)
    week_id = discord.ui.TextInput(label="星期 (1~7)", placeholder="例如：1（可留空）", required=False)
    lesson_start = discord.ui.TextInput(label="起始節次 (如 01~09, A~D)", placeholder="例如：01（可留空）", required=False)
    lesson_end = discord.ui.TextInput(label="結束節次", placeholder="例如：04（可留空）", required=False)

    def __init__(self, requester: NptuRequester, on_back: BackCallback | None = None):
        super().__init__()
        self.requester = requester
        self.on_back = on_back

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            res = await self.requester.query_classrooms(
                week_id=str(self.week_id.value or "").strip(),
                lesson_start=str(self.lesson_start.value or "").strip(),
                lesson_end=str(self.lesson_end.value or "").strip(),
                keyword=str(self.keyword.value or "").strip(),
            )
            view = ClassroomView(self.requester, on_back=self.on_back)
            await interaction.edit_original_response(embed=build_classroom_embed(res), view=view, attachments=[])
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 教室查詢失敗", description=str(exc), color=0xE74C3C),
            )


class ClassroomView(discord.ui.View):
    """Public classroom usage & campus location hub."""

    def __init__(self, requester: NptuRequester, on_back: BackCallback | None = None):
        super().__init__(timeout=None)
        self.requester = requester
        self.on_back = on_back

    @discord.ui.button(label="🔍 查詢教室／地點", style=discord.ButtonStyle.primary)
    async def btn_search(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(ClassroomSearchModal(self.requester, on_back=self.on_back))

    @discord.ui.button(label="🏠 返回主控台", style=discord.ButtonStyle.secondary)
    async def btn_back(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.on_back:
            await self.on_back(interaction)
        else:
            await interaction.response.defer()


_TAIPEI_TZ = timezone(timedelta(hours=8))


class LibraryScheduleFilterModal(discord.ui.Modal, title="🔍 篩選圖書館場地預約"):
    date_input = discord.ui.TextInput(
        label="查詢日期（留空表示全部近期日期）",
        placeholder="例如：2026/12/15 或 2026-12-15",
        required=False,
    )
    applicant_input = discord.ui.TextInput(
        label="申請人姓名／關鍵字（留空表示全部）",
        placeholder="例如：王小明 或 中文系",
        required=False,
    )

    def __init__(
        self,
        requester: NptuRequester,
        *,
        current_date: str = "",
        current_venue: str = "",
        current_applicant: str = "",
        on_back: BackCallback | None = None,
    ):
        super().__init__()
        self.requester = requester
        self.current_venue = current_venue
        self.on_back = on_back
        if current_date:
            self.date_input.default = current_date
        if current_applicant:
            self.applicant_input.default = current_applicant

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        new_date = str(self.date_input.value or "").strip()
        new_applicant = str(self.applicant_input.value or "").strip()
        try:
            res = await self.requester.query_library_schedule(
                date=new_date,
                venue=self.current_venue,
                applicant=new_applicant,
            )
            view = LibraryScheduleView(self.requester, res, page=0, on_back=self.on_back)
            await interaction.edit_original_response(
                embed=build_library_schedule_embed(res, page=0, page_size=view.PAGE_SIZE),
                view=view,
                attachments=view.build_attachments(),
            )
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 篩選場地預約失敗", description=str(exc), color=0xE74C3C),
            )


class LibraryScheduleView(discord.ui.View):
    """互動式圖書館場地預約總表：支援日期、場地、姓名篩選，單一場地自動繪製類課表圖表。"""

    PAGE_SIZE = 10
    APP_BATCH = 23

    def __init__(
        self,
        requester: NptuRequester,
        result: dict[str, Any],
        *,
        page: int = 0,
        applicant_batch: int = 0,
        on_back: BackCallback | None = None,
    ):
        super().__init__(timeout=None)
        self.requester = requester
        self.result = result
        self.page = page
        self.applicant_batch = applicant_batch
        self.on_back = on_back

        self.selected_date = str(result.get("date") or "").strip()
        self.selected_venue = str(result.get("venue") or "").strip()
        self.selected_applicant = str(result.get("applicant") or "").strip()

        if not self.on_back:
            self.remove_item(self.btn_back)
        self._build_selects()

    def build_attachments(self) -> list[discord.File]:
        png_bytes = self.result.get("png_bytes")
        if png_bytes:
            return [discord.File(io.BytesIO(png_bytes), filename="library_schedule.png")]
        return []

    def _build_date_choices(self) -> list[str]:
        today = datetime.now(_TAIPEI_TZ).date()
        candidates: set[str] = set(self.result.get("available_dates") or [])
        for offset in range(7):
            candidates.add((today + timedelta(days=offset)).strftime("%Y/%m/%d"))
        if self.selected_date:
            candidates.add(self.selected_date)
        return sorted(candidates)[:24]

    def _build_selects(self) -> None:
        # Row 0: 日期選單
        date_opts: list[discord.SelectOption] = [
            discord.SelectOption(
                label="📅 全部近期日期",
                value="__ALL__",
                default=(not self.selected_date),
            )
        ]
        for d in self._build_date_choices():
            date_opts.append(
                discord.SelectOption(
                    label=d,
                    value=d,
                    default=(d == self.selected_date),
                )
            )
        date_sel = discord.ui.Select(placeholder="📅 選擇查詢日期...", options=date_opts[:25], row=0)
        date_sel.callback = self._on_pick_date
        self.add_item(date_sel)

        # Row 1: 場地選單
        venues = list(self.result.get("venues") or [])
        if self.selected_venue and self.selected_venue not in venues:
            venues.insert(0, self.selected_venue)
        venue_opts: list[discord.SelectOption] = [
            discord.SelectOption(
                label="🏛️ 全部場地（顯示總表）",
                value="__ALL__",
                default=(not self.selected_venue),
            )
        ]
        for v in venues[:24]:
            venue_opts.append(
                discord.SelectOption(
                    label=v[:100],
                    description="選擇單一場地將自動繪製類課表圖表",
                    value=v,
                    default=(v == self.selected_venue),
                )
            )
        venue_sel = discord.ui.Select(placeholder="🏛️ 選擇場地（單一場地會畫課表圖）...", options=venue_opts[:25], row=1)
        venue_sel.callback = self._on_pick_venue
        self.add_item(venue_sel)

        # Row 2: 申請人姓名選單（支援分批切換）
        applicants = list(self.result.get("available_applicants") or [])
        if self.selected_applicant and self.selected_applicant not in applicants:
            applicants.insert(0, self.selected_applicant)
        total_batches = max(1, (len(applicants) + self.APP_BATCH - 1) // self.APP_BATCH)
        batch_idx = self.applicant_batch % total_batches
        slice_apps = applicants[batch_idx * self.APP_BATCH : (batch_idx + 1) * self.APP_BATCH]

        app_opts: list[discord.SelectOption] = [
            discord.SelectOption(
                label="👤 全部申請人",
                value="__ALL__",
                default=(not self.selected_applicant),
            )
        ]
        for name in slice_apps:
            app_opts.append(
                discord.SelectOption(
                    label=name[:100],
                    value=name[:100],
                    default=(name == self.selected_applicant),
                )
            )
        if total_batches > 1:
            next_idx = (batch_idx + 1) % total_batches
            app_opts.append(
                discord.SelectOption(
                    label=f"➡️ 切換其他申請人（第 {batch_idx + 1}/{total_batches} 批）",
                    value=f"__NEXT_BATCH__:{next_idx}",
                )
            )
        app_placeholder = (
            f"👤 選擇申請人（第 {batch_idx + 1}/{total_batches} 批）..."
            if total_batches > 1
            else "👤 選擇申請人姓名..."
        )
        app_sel = discord.ui.Select(placeholder=app_placeholder, options=app_opts[:25], row=2)
        app_sel.callback = self._on_pick_applicant
        self.add_item(app_sel)

    async def _requery_and_update(
        self,
        interaction: discord.Interaction,
        *,
        date: str | None = None,
        venue: str | None = None,
        applicant: str | None = None,
        force_refresh: bool = False,
    ) -> None:
        await interaction.response.defer()
        q_date = self.selected_date if date is None else date
        q_venue = self.selected_venue if venue is None else venue
        q_applicant = self.selected_applicant if applicant is None else applicant
        try:
            res = await self.requester.query_library_schedule(
                date=q_date,
                venue=q_venue,
                applicant=q_applicant,
                force_refresh=force_refresh,
            )
            new_view = LibraryScheduleView(self.requester, res, page=0, on_back=self.on_back)
            await interaction.edit_original_response(
                embed=build_library_schedule_embed(res, page=0, page_size=new_view.PAGE_SIZE),
                view=new_view,
                attachments=new_view.build_attachments(),
            )
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 查詢場地預約失敗", description=str(exc), color=0xE74C3C),
                view=self,
            )

    async def _on_pick_date(self, interaction: discord.Interaction) -> None:
        val = interaction.data["values"][0]
        new_date = "" if val == "__ALL__" else val
        await self._requery_and_update(interaction, date=new_date)

    async def _on_pick_venue(self, interaction: discord.Interaction) -> None:
        val = interaction.data["values"][0]
        new_venue = "" if val == "__ALL__" else val
        await self._requery_and_update(interaction, venue=new_venue)

    async def _on_pick_applicant(self, interaction: discord.Interaction) -> None:
        val = interaction.data["values"][0]
        if val.startswith("__NEXT_BATCH__:"):
            next_batch = int(val.split(":", 1)[1])
            new_view = LibraryScheduleView(
                self.requester,
                self.result,
                page=self.page,
                applicant_batch=next_batch,
                on_back=self.on_back,
            )
            await interaction.response.edit_message(
                embed=build_library_schedule_embed(self.result, page=self.page, page_size=self.PAGE_SIZE),
                view=new_view,
            )
            return
        new_applicant = "" if val == "__ALL__" else val
        await self._requery_and_update(interaction, applicant=new_applicant)

    @discord.ui.button(label="🔍 輸入日期／姓名", style=discord.ButtonStyle.primary, row=3)
    async def btn_custom_filter(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(
            LibraryScheduleFilterModal(
                self.requester,
                current_date=self.selected_date,
                current_venue=self.selected_venue,
                current_applicant=self.selected_applicant,
                on_back=self.on_back,
            )
        )

    @discord.ui.button(label="🔄 重新整理", style=discord.ButtonStyle.secondary, row=3)
    async def btn_refresh(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._requery_and_update(interaction, force_refresh=True)

    @discord.ui.button(label="🧹 清除篩選", style=discord.ButtonStyle.secondary, row=3)
    async def btn_reset(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._requery_and_update(interaction, date="", venue="", applicant="")

    @discord.ui.button(label="◀ 上頁", style=discord.ButtonStyle.secondary, row=3)
    async def btn_prev(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.page > 0:
            new_page = self.page - 1
            new_view = LibraryScheduleView(
                self.requester,
                self.result,
                page=new_page,
                applicant_batch=self.applicant_batch,
                on_back=self.on_back,
            )
            await interaction.response.edit_message(
                embed=build_library_schedule_embed(self.result, page=new_page, page_size=self.PAGE_SIZE),
                view=new_view,
            )
        else:
            await interaction.response.defer()

    @discord.ui.button(label="下頁 ▶", style=discord.ButtonStyle.secondary, row=3)
    async def btn_next(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        total = len(self.result.get("records") or [])
        if (self.page + 1) * self.PAGE_SIZE < total:
            new_page = self.page + 1
            new_view = LibraryScheduleView(
                self.requester,
                self.result,
                page=new_page,
                applicant_batch=self.applicant_batch,
                on_back=self.on_back,
            )
            await interaction.response.edit_message(
                embed=build_library_schedule_embed(self.result, page=new_page, page_size=self.PAGE_SIZE),
                view=new_view,
            )
        else:
            await interaction.response.defer()

    @discord.ui.button(label="🏠 返回主控台", style=discord.ButtonStyle.secondary, row=4)
    async def btn_back(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.on_back:
            await self.on_back(interaction)
        else:
            await interaction.response.defer()
