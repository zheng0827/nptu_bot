"""Main interactive control panel (buttons embedded directly under the hub Embed)."""
from __future__ import annotations

import io
import random

import discord

from NptuRequester import NptuRequester
from ui.features import supports
from ui.formatters import (
    build_generic_personal_embed,
    build_library_schedule_embed,
    build_main_panel_embed,
    build_schedule_embed,
)
from ui.views_personal import (
    AttendanceView,
    LeaveView,
    RewardAlertView,
    ScheduleView,
    ScoreView,
)
from ui.views_public import CourseQueryView, LibraryScheduleView


class MainPanelView(discord.ui.View):
    """Unified NPTU Bot control panel: Row 0 = Personal (Owner only), Row 1 = Demo & Public."""

    def __init__(self, requester: NptuRequester, owner_id: int | None):
        super().__init__(timeout=None)
        self.requester = requester
        self.owner_id = owner_id

    def _is_owner(self, interaction: discord.Interaction) -> bool:
        return (not self.owner_id) or (interaction.user.id == self.owner_id)

    async def _require_owner(self, interaction: discord.Interaction) -> bool:
        if not self._is_owner(interaction):
            await interaction.response.send_message(
                "🔒 此按鈕為個人校務功能，僅限 Bot 擁有者操作；公開課程查詢則所有人皆可使用。",
                ephemeral=True,
            )
            return False
        return True

    async def return_to_main(self, interaction: discord.Interaction) -> None:
        notify_enabled = bool(self.requester.storage.get_setting("notify_enabled", True))
        embed = build_main_panel_embed(
            self.requester.get_profile(),
            notify_enabled=notify_enabled,
            source=self.requester.default_source,
        )
        view = MainPanelView(self.requester, self.owner_id)
        if interaction.response.is_done():
            await interaction.edit_original_response(embed=embed, view=view, attachments=[])
        else:
            await interaction.response.edit_message(embed=embed, view=view, attachments=[])

    # === Row 0: Personal Academic (Owner Only) ===
    @discord.ui.button(label="📅 課表", style=discord.ButtonStyle.primary, row=0, custom_id="nptu_panel:schedule")
    async def btn_schedule(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if not await self._require_owner(interaction):
            return
        await interaction.response.defer()
        try:
            semesters = await self.requester.get_semesters()
            year, term, phase = await self.requester.get_latest_semester()
            res = await self.requester.get_schedule(year, term, phase)
            embed = build_schedule_embed(res, self.requester.get_profile())
            view = ScheduleView(
                self.requester,
                self.owner_id,
                semesters,
                year,
                term,
                phase,
                courses=res.get("courses") or [],
                on_back=self.return_to_main,
            )
            files = []
            if res.get("png_bytes"):
                files.append(discord.File(io.BytesIO(res["png_bytes"]), filename="schedule.png"))
            await interaction.edit_original_response(embed=embed, attachments=files, view=view)
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 載入課表失敗", description=str(exc), color=0xE74C3C),
                view=self,
            )

    @discord.ui.button(label="🎓 成績 & GPA", style=discord.ButtonStyle.primary, row=0, custom_id="nptu_panel:score")
    async def btn_score(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if not await self._require_owner(interaction):
            return
        await interaction.response.defer()
        try:
            semesters = await self.requester.get_semesters()
            year, term, _ = await self.requester.get_latest_semester()
            view = ScoreView(
                self.requester,
                self.owner_id,
                semesters=semesters,
                selected_year=year,
                selected_term=term,
                on_back=self.return_to_main,
                scope="term",
            )
            await view.render(interaction)
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 載入成績失敗", description=str(exc), color=0xE74C3C),
                view=self,
            )

    @discord.ui.button(label="📋 缺曠課", style=discord.ButtonStyle.primary, row=0, custom_id="nptu_panel:attendance")
    async def btn_attendance(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if not await self._require_owner(interaction):
            return
        view = AttendanceView(self.requester, self.owner_id, on_back=self.return_to_main)
        await view.render(interaction)

    @discord.ui.button(label="📝 請假", style=discord.ButtonStyle.primary, row=0, custom_id="nptu_panel:leave")
    async def btn_leave(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if not await self._require_owner(interaction):
            return
        view = LeaveView(self.requester, self.owner_id, on_back=self.return_to_main)
        embed = discord.Embed(
            title="📝 屏大請假管理",
            description="請選擇要查詢目前假單、檢視線上請假單、查看假別代碼、申請請假或撤回未核定假單。",
            color=0x2B7DE9,
        )
        await interaction.response.edit_message(embed=embed, view=view, attachments=[])

    @discord.ui.button(label="🏅 獎懲／預警", style=discord.ButtonStyle.primary, row=0, custom_id="nptu_panel:reward_alert")
    async def btn_reward_alert(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if not await self._require_owner(interaction):
            return
        await interaction.response.defer()
        view = RewardAlertView(self.requester, self.owner_id, on_back=self.return_to_main)
        try:
            data = await self.requester.get_rewards()
            embed = build_generic_personal_embed("🏅 個人獎懲紀錄", data, "目前查無獎懲紀錄。")
            await interaction.edit_original_response(embed=embed, view=view, attachments=[])
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 查詢失敗", description=str(exc), color=0xE74C3C),
                view=view,
            )

    # === Row 1: Demo Score, Public Course Query, Notification Toggle ===
    @discord.ui.button(label="🎭 成績(虛擬資料)", style=discord.ButtonStyle.secondary, row=1, custom_id="nptu_panel:demo_score")
    async def btn_demo_score(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if not await self._require_owner(interaction):
            return
        await interaction.response.defer()
        try:
            semesters = await self.requester.get_semesters()
            year, term, _ = await self.requester.get_latest_semester()
            view = ScoreView(
                self.requester,
                self.owner_id,
                semesters=semesters,
                selected_year=year,
                selected_term=term,
                on_back=self.return_to_main,
                scope="term",
                demo_seed=random.randint(1, 999999),
            )
            await view.render(interaction)
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 載入虛擬成績失敗", description=str(exc), color=0xE74C3C),
                view=self,
            )

    @discord.ui.button(label="📚 課程查詢", style=discord.ButtonStyle.success, row=1, custom_id="nptu_panel:public_course")
    async def btn_public_course(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer()
        filter_options = None
        if supports(self.requester, "course_browse_all"):
            try:
                filter_options = await self.requester.get_course_filter_options()
            except Exception:
                filter_options = None
        # 不支援下拉選單瀏覽的來源（website），說明文字由 _selection_summary_embed 依來源切換
        view = CourseQueryView(self.requester, on_back=self.return_to_main, filter_options=filter_options)
        embed = view._selection_summary_embed()
        await interaction.edit_original_response(embed=embed, view=view, attachments=[])

    @discord.ui.button(label="🏛️ 圖書館場地", style=discord.ButtonStyle.success, row=1, custom_id="nptu_panel:library_schedule")
    async def btn_library_schedule(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            res = await self.requester.query_library_schedule()
            view = LibraryScheduleView(self.requester, res, on_back=self.return_to_main)
            await interaction.edit_original_response(
                embed=build_library_schedule_embed(res, page=0, page_size=view.PAGE_SIZE),
                view=view,
                attachments=view.build_attachments(),
            )
        except Exception as exc:
            await interaction.edit_original_response(
                embed=discord.Embed(title="❌ 載入場地預約總表失敗", description=str(exc), color=0xE74C3C),
                view=self,
            )

    @discord.ui.button(label="🔔 切換DM推播", style=discord.ButtonStyle.secondary, row=1, custom_id="nptu_panel:toggle_notify")
    async def btn_toggle_notify(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if not await self._require_owner(interaction):
            return
        current = bool(self.requester.storage.get_setting("notify_enabled", True))
        self.requester.storage.set_setting("notify_enabled", not current)
        await self.return_to_main(interaction)
