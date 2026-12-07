"""Public (no-login) interactive Views and Modals open to all server members."""
from __future__ import annotations

from typing import Any, Callable, Coroutine

import discord

from NptuRequester import NptuRequester
from ui.features import supports
from ui.formatters import (
    build_classroom_embed,
    build_course_detail_embed,
    build_generic_personal_embed,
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

    def __init__(self, requester: NptuRequester, on_back: BackCallback | None = None):
        super().__init__()
        self.requester = requester
        self.on_back = on_back

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        year = None
        term = None
        yt = str(self.year_term.value or "").strip()
        if "-" in yt:
            parts = yt.split("-", 1)
            year, term = parts[0].strip(), parts[1].strip()
        try:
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
            view = CourseQueryView(self.requester, res, page=0, on_back=self.on_back)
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
        super().__init__(timeout=300)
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
            await interaction.response.send_modal(CourseSearchModal(self.requester, on_back=self.on_back))

    @discord.ui.button(label="🔍 重新搜尋", style=discord.ButtonStyle.secondary)
    async def btn_search(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(CourseSearchModal(self.requester, on_back=self.on_back))

    @discord.ui.button(label="🏠 返回主控台", style=discord.ButtonStyle.secondary)
    async def btn_home(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.on_back:
            await self.on_back(interaction)
        else:
            await interaction.response.defer()


class CourseQueryView(discord.ui.View):
    """Public course query panel: deptID & commonID & weekID dropdowns + course-detail Select + modal."""

    PAGE_SIZE = 8
    OPT_BATCH = 24

    def __init__(
        self,
        requester: NptuRequester,
        result: dict[str, Any] | None = None,
        page: int = 0,
        on_back: BackCallback | None = None,
        filter_options: dict[str, list[dict[str, str]]] | None = None,
        dept_batch: int = 0,
        common_batch: int = 0,
    ):
        super().__init__(timeout=300)
        self.requester = requester
        self.result = result
        self.on_back = on_back
        self.page = page
        self.filter_options = filter_options or {"departments": [], "commons": []}
        self.dept_batch = dept_batch
        self.common_batch = common_batch
        self._browse_all = supports(requester, "course_browse_all")
        if not self._browse_all:
            self.remove_item(self.btn_all_courses)
        self._build_selects()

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

        cur_filters = (self.result or {}).get("filters") or {}

        # Row 1: Department (deptID) dropdown with pagination batching for >24 departments
        depts = self.filter_options.get("departments") or []
        if depts:
            total_batches = max(1, (len(depts) + self.OPT_BATCH - 1) // self.OPT_BATCH)
            batch_idx = self.dept_batch % total_batches
            slice_depts = depts[batch_idx * self.OPT_BATCH : (batch_idx + 1) * self.OPT_BATCH]
            cur_dept = str(cur_filters.get("deptID") or "")
            dept_opts = [
                discord.SelectOption(
                    label=f"{d['name']}"[:100],
                    description=f"系所代碼：{d['id']}"[:100],
                    value=d["id"],
                    default=(d["id"] == cur_dept),
                )
                for d in slice_depts
            ]
            if total_batches > 1:
                next_idx = (batch_idx + 1) % total_batches
                dept_opts.append(
                    discord.SelectOption(
                        label=f"➡️ 切換其他系所清單（目前第 {batch_idx + 1}/{total_batches} 批）",
                        value=f"__NEXT_BATCH__:{next_idx}",
                    )
                )
            dept_sel = discord.ui.Select(
                placeholder=f"🏫 選擇系所查詢整系開課（第 {batch_idx + 1}/{total_batches} 批）...",
                options=dept_opts,
                row=1,
            )
            dept_sel.callback = self._on_select_dept
            self.add_item(dept_sel)

        # Row 2: Common / General Education (commonID) dropdown
        commons = self.filter_options.get("commons") or []
        if commons:
            total_cb = max(1, (len(commons) + self.OPT_BATCH - 1) // self.OPT_BATCH)
            cb_idx = self.common_batch % total_cb
            slice_commons = commons[cb_idx * self.OPT_BATCH : (cb_idx + 1) * self.OPT_BATCH]
            cur_common = str(cur_filters.get("commonID") or "")
            common_opts = [
                discord.SelectOption(
                    label=f"{c['name']}"[:100],
                    description=f"共選代碼：{c['id']}"[:100],
                    value=c["id"],
                    default=(c["id"] == cur_common),
                )
                for c in slice_commons
            ]
            if total_cb > 1:
                next_cb = (cb_idx + 1) % total_cb
                common_opts.append(
                    discord.SelectOption(
                        label=f"➡️ 切換其他共選清單（第 {cb_idx + 1}/{total_cb} 批）",
                        value=f"__NEXT_BATCH__:{next_cb}",
                    )
                )
            common_sel = discord.ui.Select(
                placeholder="🌐 選擇共選／通識課程查詢...",
                options=common_opts,
                row=2,
            )
            common_sel.callback = self._on_select_common
            self.add_item(common_sel)

        # Row 3: Quick week / all-courses filter dropdown
        cur_week = str(cur_filters.get("weekID") or "")
        week_opts = [
            discord.SelectOption(label="📋 全部開課（不限星期）", value="ALL", default=(bool(self.result) and not cur_week)),
            discord.SelectOption(label="星期一開課", value="1", default=(cur_week == "1")),
            discord.SelectOption(label="星期二開課", value="2", default=(cur_week == "2")),
            discord.SelectOption(label="星期三開課", value="3", default=(cur_week == "3")),
            discord.SelectOption(label="星期四開課", value="4", default=(cur_week == "4")),
            discord.SelectOption(label="星期五開課", value="5", default=(cur_week == "5")),
            discord.SelectOption(label="星期六開課", value="6", default=(cur_week == "6")),
            discord.SelectOption(label="星期日開課", value="7", default=(cur_week == "7")),
        ]
        week_sel = discord.ui.Select(
            placeholder="🗓️ 快速依星期瀏覽全校課表...",
            options=week_opts,
            row=3,
        )
        week_sel.callback = self._on_quick_week
        self.add_item(week_sel)

    def _clone(
        self,
        result: dict[str, Any] | None = None,
        page: int = 0,
        dept_batch: int | None = None,
        common_batch: int | None = None,
    ) -> "CourseQueryView":
        return CourseQueryView(
            self.requester,
            result if result is not None else self.result,
            page=page,
            on_back=self.on_back,
            filter_options=self.filter_options,
            dept_batch=self.dept_batch if dept_batch is None else dept_batch,
            common_batch=self.common_batch if common_batch is None else common_batch,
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

    async def _on_select_dept(self, interaction: discord.Interaction) -> None:
        val = interaction.data["values"][0]
        if val.startswith("__NEXT_BATCH__:"):
            next_batch = int(val.split(":", 1)[1])
            new_view = self._clone(page=self.page, dept_batch=next_batch)
            await interaction.response.edit_message(view=new_view)
            return
        await interaction.response.defer()
        try:
            res = await self.requester.query_school_courses(deptID=val)
            new_view = self._clone(result=res, page=0)
            await interaction.edit_original_response(
                embed=build_public_courses_embed(res, page=0),
                view=new_view,
                attachments=[],
            )
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 查詢系所課程失敗", description=str(exc), color=0xE74C3C),
                view=self,
            )

    async def _on_select_common(self, interaction: discord.Interaction) -> None:
        val = interaction.data["values"][0]
        if val.startswith("__NEXT_BATCH__:"):
            next_cb = int(val.split(":", 1)[1])
            new_view = self._clone(page=self.page, common_batch=next_cb)
            await interaction.response.edit_message(view=new_view)
            return
        await interaction.response.defer()
        try:
            res = await self.requester.query_school_courses(commonID=val)
            new_view = self._clone(result=res, page=0)
            await interaction.edit_original_response(
                embed=build_public_courses_embed(res, page=0),
                view=new_view,
                attachments=[],
            )
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 查詢共選課程失敗", description=str(exc), color=0xE74C3C),
                view=self,
            )

    async def _on_quick_week(self, interaction: discord.Interaction) -> None:
        val = interaction.data["values"][0]
        await interaction.response.defer()
        try:
            filters = {} if val == "ALL" else {"weekID": val}
            res = await self.requester.query_school_courses(**filters)
            new_view = self._clone(result=res, page=0)
            await interaction.edit_original_response(
                embed=build_public_courses_embed(res, page=0),
                view=new_view,
                attachments=[],
            )
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 查詢全校課表失敗", description=str(exc), color=0xE74C3C),
                view=self,
            )

    @discord.ui.button(label="📋 查詢全校課表", style=discord.ButtonStyle.success, row=4)
    async def btn_all_courses(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            res = await self.requester.query_school_courses()
            new_view = self._clone(result=res, page=0)
            await interaction.edit_original_response(
                embed=build_public_courses_embed(res, page=0),
                view=new_view,
                attachments=[],
            )
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 查詢全校課表失敗", description=str(exc), color=0xE74C3C),
                view=self,
            )

    @discord.ui.button(label="🔍 進階條件搜尋", style=discord.ButtonStyle.primary, row=4)
    async def btn_search(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(CourseSearchModal(self.requester, on_back=self.on_back))

    @discord.ui.button(label="◀ 上頁", style=discord.ButtonStyle.secondary, row=4)
    async def btn_prev(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.result and self.page > 0:
            new_page = self.page - 1
            new_view = self._clone(page=new_page)
            await interaction.response.edit_message(
                embed=build_public_courses_embed(self.result, page=new_page),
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
                    embed=build_public_courses_embed(self.result, page=new_page),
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
        super().__init__(timeout=300)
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
        super().__init__(timeout=300)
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
