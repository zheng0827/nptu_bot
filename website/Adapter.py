"""Adapter implementation for NPTU RWD Website data source (https://rwdapp.nptu.edu.tw)."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from core.base_adapter import BaseNptuAdapter, NPTUError, TempDataDumper
from core.storage import BotStorage
from website import parser
from website.client import NptuWebClient, WebClientConfig
from website.constants import (
    COURSE_SEARCH_MAX_PAGES,
    DEFAULT_PHASE,
    LESSON_CODE_TO_NAME,
    LESSON_NAME_TO_CODE,
    LESSON_ORDER,
)

logger = logging.getLogger(__name__)

# 查課程詳細資料（補必選修）時的最大並行請求數
_DETAIL_CONCURRENCY = 4

# 網站請假事由上限（前端 maxLength）
_LEAVE_REASON_MAX = 60

_TAIPEI = timezone(timedelta(hours=8))


def _leave_result(payload: Any) -> dict[str, Any]:
    """把網站回應轉成 UI 期待的 {"result": bool, "data": {...}, "reason": ...} 格式。"""
    if isinstance(payload, dict) and payload.get("error"):
        code = str(payload["error"])
        desc = str(payload.get("error_description") or code)
        return {"result": False, "data": {"errorCode": code, "errorDescription": desc}, "reason": desc}
    return {"result": True, "data": payload}


def _leave_failure(code: str, desc: str) -> dict[str, Any]:
    return {"result": False, "data": {"errorCode": code, "errorDescription": desc}, "reason": desc}


def _leave_date_iso(excuse_date: str) -> str:
    """西元 8 碼 YYYYMMDD -> 網站前端送出的格式：台灣時間當天 00:00 換算成 UTC 的 ISO 字串。

    例如 20261205 -> "2026-12-04T16:00:00.000Z"（前端日期選擇器的值經 JSON.stringify 後即為此格式）。
    """
    day = datetime.strptime(excuse_date, "%Y%m%d").replace(tzinfo=_TAIPEI)
    return day.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _leave_lesson_codes(lesson_ids: str) -> list[int] | None:
    """UI 傳入網站節次代碼（"1,2,45"）；也接受節次名稱（"01,N"）。有無法辨識的節次時回傳 None。"""
    codes: list[int] = []
    for part in str(lesson_ids or "").replace("，", ",").split(","):
        tok = part.strip().upper()
        if not tok:
            continue
        if tok in LESSON_CODE_TO_NAME:
            code = tok
        else:
            code = LESSON_NAME_TO_CODE.get(tok.zfill(2) if tok.isdigit() else tok, "")
        if not code:
            return None
        codes.append(int(code))
    # 依節次先後排序並去除重複（與網站前端一致）
    order = {int(LESSON_NAME_TO_CODE[name]): idx for idx, name in enumerate(LESSON_ORDER)}
    return sorted(set(codes), key=lambda c: order.get(c, 99))


def _to_int(value: Any, label: str) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise NPTUError(f"{label}格式錯誤：{value!r}") from exc


def _sem_body(year: str, term: str) -> dict[str, int]:
    return {"SYEAR": _to_int(year, "學年"), "SEME": _to_int(term, "學期")}


def _normalize_lesson_name(raw: str) -> str:
    tok = str(raw or "").strip().upper()
    return tok.zfill(2) if tok.isdigit() else tok


def _lesson_codes_between(start: str, end: str) -> list[str]:
    """節次名稱範圍（例如 "01"~"04"）-> 網站節次代碼清單（["1","2","3","4"]）。"""
    s, e = _normalize_lesson_name(start), _normalize_lesson_name(end or start)
    if s not in LESSON_ORDER or e not in LESSON_ORDER:
        return []
    i, j = LESSON_ORDER.index(s), LESSON_ORDER.index(e)
    if i > j:
        i, j = j, i
    return [LESSON_NAME_TO_CODE[name] for name in LESSON_ORDER[i : j + 1]]


class WebsiteAdapter(BaseNptuAdapter):
    """Concrete adapter targeting the 行動屏大 RWD website JSON API."""

    source_name = "website"

    # 網站本身做不到、UI 需隱藏的功能（ui/features.py 讀取；application 來源沒有此屬性即全部支援）
    unsupported_features: frozenset[str] = frozenset(
        {
            "course_browse_all",  # 不輸入課名／教師就瀏覽全校課表（學期／系所／共選下拉選單）
            "classroom",  # 教室使用與校園地點查詢
            "library_open_time",  # 圖書館開館時間
        }
    )

    def __init__(
        self,
        storage: BotStorage,
        dumper: TempDataDumper | None = None,
        config: WebClientConfig | None = None,
    ):
        self.storage = storage
        self.dumper = dumper or TempDataDumper()
        self.client = NptuWebClient(config=config or WebClientConfig.from_env(), storage=storage, dumper=self.dumper)
        # OPEN_ID -> 必選修；學期中不會變動，記在記憶體避免重複查詢
        self._must_cache: dict[str, str] = {}
        self._course_options: dict[str, Any] | None = None

    def _not_supported(self, feature: str, reason: str) -> Any:
        raise NotImplementedError(f"website 來源不支援{feature}：{reason}")

    async def close(self) -> None:
        await self.client.close()

    # --- Auth & Profile ---
    async def login(self, force: bool = False) -> dict[str, Any]:
        return await self.client.login(force=force)

    async def logout(self) -> None:
        await self.client.logout()

    def get_profile(self) -> dict[str, Any]:
        return dict(self.client.config.profile)

    # --- Personal Academic ---
    async def get_semesters(self) -> list[dict[str, Any]]:
        payload = await self.client.request(
            "score_options",
            "/user/score/options",
            body={"semester": {}, "default_semester": {}},
        )
        return parser.parse_semesters(payload, DEFAULT_PHASE) if isinstance(payload, dict) else []

    async def _timetable_raw(self, year: str, term: str, phase: str) -> list[dict[str, Any]]:
        body = {**_sem_body(year, term), "PHASE": str(phase)}
        payload = await self.client.request("timetable", "/user/timetable", body=body)
        return [r for r in payload if isinstance(r, dict)] if isinstance(payload, list) else []

    async def _subject_ids(self, year: str, term: str) -> dict[str, str]:
        """成績與缺曠統計沒有科目代碼，改用同學期課表以科目名稱對應；查不到的科目留空。"""
        try:
            rows = await self._timetable_raw(year, term, DEFAULT_PHASE)
        except NPTUError as exc:
            logger.warning("查詢課表以補科目代碼失敗（%s-%s）：%s", year, term, exc)
            return {}
        return parser.timetable_subject_ids(rows)

    async def get_scores(self, year: str, term: str) -> list[dict[str, Any]]:
        payload = await self.client.request("score", "/user/score", body=_sem_body(year, term))
        if not isinstance(payload, dict) or not payload.get("score"):
            return []
        subj_ids = await self._subject_ids(year, term)
        return parser.parse_scores(payload, str(year), str(term), subj_ids)

    async def _fetch_must(self, open_id: str, sem: asyncio.Semaphore) -> None:
        async with sem:
            try:
                await self.get_course_detail(open_id)
            except NPTUError as exc:
                logger.warning("查詢課程 %s 必選修失敗：%s", open_id, exc)

    async def _fill_must_cache(self, open_ids: list[str]) -> None:
        missing = [oid for oid in dict.fromkeys(open_ids) if oid and oid not in self._must_cache]
        if missing:
            sem = asyncio.Semaphore(_DETAIL_CONCURRENCY)
            await asyncio.gather(*(self._fetch_must(oid, sem) for oid in missing))

    async def get_courses(self, year: str, term: str, phase: str) -> list[dict[str, Any]]:
        rows = await self._timetable_raw(year, term, phase or DEFAULT_PHASE)
        if not rows:
            return []
        # 課表沒有必選修，改查公開的課程詳細資料（「選修別」欄位）
        await self._fill_must_cache([str(r.get("OPEN_ID") or "") for r in rows])
        return parser.parse_timetable(rows, self._must_cache)

    async def get_leave_statistics(self, year: str, term: str) -> Any:
        payload = await self.client.request("absence_statistics", "/user/absence-statistics", body=_sem_body(year, term))
        if not isinstance(payload, list) or not payload:
            return []
        subj_ids = await self._subject_ids(year, term)
        return parser.parse_absence_statistics(payload, str(year), str(term), subj_ids)

    async def get_leave_list(self, year: str, term: str, status: str = "") -> list[dict[str, Any]]:
        payload = await self.client.request("leave_records", "/user/leave-records", body=_sem_body(year, term))
        return parser.parse_leave_records(payload, str(year), str(term))

    async def _default_semester(self) -> tuple[str, str]:
        semesters = await self.get_semesters()
        if not semesters:
            raise NPTUError("找不到任何學期資料。")
        cur = next((s for s in semesters if s.get("default") == "yes"), semesters[0])
        return str(cur["syear"]), str(cur["seme"])

    async def _revokable_raw(self) -> tuple[str, str, Any]:
        year, term = await self._default_semester()
        payload = await self.client.request(
            "leave_revokable",
            "/user/leave-application/getRevokable",
            body=_sem_body(year, term),
        )
        return year, term, payload

    async def get_leave_ask_list(self, status: str = "A") -> list[dict[str, Any]]:
        # 網站沒有「線上請假單列表」，改用本學期「可撤銷（尚未核定）假單」列表；status 參數無對應而忽略
        year, term, payload = await self._revokable_raw()
        return parser.parse_revokable_leaves(payload, year, term)

    async def get_leave_basic_data(self) -> Any:
        payload = await self.client.request(
            "leave_application_options",
            "/user/leave-application/options",
            body={"leaveType": {}},
        )
        return parser.parse_leave_basic_data(payload if isinstance(payload, dict) else {})

    async def submit_leave(
        self,
        excuse_date: str,
        lesson_ids: str,
        excuse_id: str,
        reason: str,
        file_base64: str = "",
        file_type: str = "jpg",
    ) -> dict[str, Any]:
        """尚未以真實假單實測（見 website/README.MD）。格式依網站前端：multipart 的 image + jsonData。"""
        date_digits = "".join(ch for ch in str(excuse_date) if ch.isdigit())
        try:
            leave_date = _leave_date_iso(date_digits)
        except ValueError:
            return _leave_failure("invalid_date", f"日期格式須為西元 8 碼 YYYYMMDD，收到：{excuse_date!r}")

        lessons = _leave_lesson_codes(lesson_ids)
        if not lessons:
            return _leave_failure("invalid_lesson", f"無法辨識的節次：{lesson_ids!r}")

        reason_txt = str(reason or "").strip()
        if not reason_txt:
            return _leave_failure("invalid_reason", "請填寫請假事由。")
        if len(reason_txt) > _LEAVE_REASON_MAX:
            return _leave_failure("invalid_reason", f"請假事由最多 {_LEAVE_REASON_MAX} 字（目前 {len(reason_txt)} 字）。")

        if file_base64:
            try:
                image_bytes = base64.b64decode(file_base64, validate=True)
            except (binascii.Error, ValueError):
                return _leave_failure("invalid_file", "附件不是有效的 base64 圖片資料。")
            ext = (file_type or "jpg").lower().lstrip(".")
            mime = "image/png" if ext == "png" else "image/jpeg"
            image_part: tuple[Any, ...] = (f"leave.{ext}", image_bytes, mime)
        else:
            # 網站前端沒有附件時執行 FormData.append("image", null)，實際送出的是字串 "null"
            image_part = (None, "null")

        json_data = {
            "leavedate": leave_date,
            "leaveLessons": lessons,
            "leaveType": str(excuse_id or "").strip().upper(),
            "leaveReason": reason_txt,
        }
        payload = await self.client.request(
            "leave_apply",
            "/user/leave-application/apply",
            files={"image": image_part, "jsonData": (None, json.dumps(json_data, ensure_ascii=False))},
            dump_params={"date": date_digits, "lessons": ",".join(map(str, lessons)), "type": json_data["leaveType"]},
            raise_errors=False,
        )
        return _leave_result(payload)

    async def delete_leave(
        self,
        excuse_date: str,
        excuse_id: str,
        lesson_id: str,
        file_pk: str,
    ) -> dict[str, Any]:
        """尚未以真實假單實測。比照網站前端：先從可撤銷列表找出完全相符的假單，再以該筆原始值撤銷。

        找不到相符假單時回傳 errorCode "323"，不會送出任何撤銷請求；UI 收到 323 會改用單一節次重試，
        但單一節次同樣不會相符，因此不會誤刪其他假單。
        """
        date_digits = "".join(ch for ch in str(excuse_date) if ch.isdigit())
        _, _, payload = await self._revokable_raw()
        rows = payload.get("list") if isinstance(payload, dict) else None
        target = next(
            (
                r
                for r in (rows or [])
                if isinstance(r, dict)
                and str(r.get("EXCUSE_ID") or "").strip() == str(excuse_id).strip()
                and str(r.get("EXCUSE_DT") or "").strip() == date_digits
                and str(r.get("LESSON_CNAME") or "").strip() == str(lesson_id).strip()
            ),
            None,
        )
        if target is None:
            return _leave_failure("323", "找不到符合的可撤銷假單（可能已核定或已撤銷）。")

        body = {
            "EXCUSE_ID": target.get("EXCUSE_ID"),
            "EXCUSE_DT": _to_int(target.get("EXCUSE_DT"), "請假日期"),
            "LESSON_CNAME": target.get("LESSON_CNAME"),
            "FILE_PK": target.get("FILE_PK") if target.get("FILE_PK") is not None else "",
        }
        payload = await self.client.request(
            "leave_revoke",
            "/user/leave-application/revoke",
            body=body,
            raise_errors=False,
        )
        return _leave_result(payload)

    async def get_rewards(self) -> Any:
        payload = await self.client.request(
            "reward_punishment",
            "/user/reward-punishment",
            body={"SYEAR": "all", "SEME": "all"},
        )
        return payload if isinstance(payload, list) else []

    async def get_score_alerts(self, year: str, term: str) -> Any:
        payload = await self.client.request("learning_alert", "/user/learning-alert", body=_sem_body(year, term))
        return payload if isinstance(payload, list) else []

    # --- Public Queries (No Login Required) ---
    async def _get_course_options(self) -> dict[str, Any]:
        if self._course_options is None:
            payload = await self.client.request("course_options", "/course/options", body={}, auth=False)
            self._course_options = payload if isinstance(payload, dict) else {}
        return self._course_options

    async def get_course_year_term(self) -> Any:
        rows = parser.parse_semesters(await self._get_course_options(), DEFAULT_PHASE)
        # NptuRequester.get_public_latest_year_term 取第一筆，因此把網站預設學期排到最前面
        return sorted(rows, key=lambda r: r["default"] != "yes")

    async def get_course_departments(self, year: str) -> Any:
        payload = await self.client.request(
            "course_departments",
            "/course/options",
            body={"department": {"SYEAR": str(year)}},
            auth=False,
            dump_params={"year": str(year)},
        )
        return parser.parse_course_departments(payload if isinstance(payload, dict) else {})

    async def get_course_basic_data(self) -> Any:
        return await self._get_course_options()

    async def query_school_courses(self, year: str, term: str, **filters: str) -> list[dict[str, Any]]:
        subject = str(filters.get("subjectName") or "").strip()
        teacher = str(filters.get("teacherName") or "").strip()
        if not subject and not teacher:
            raise NPTUError("網站來源的課程查詢必須輸入課程名稱或教師姓名，不支援只用星期、節次或系所查詢全校課表。")

        lesson_start = str(filters.get("lessonStartID") or "").strip()
        lesson_codes = _lesson_codes_between(lesson_start, str(filters.get("lessonEndID") or "")) if lesson_start else []
        body: dict[str, Any] = {
            "SUBJ_CNAME": subject,
            "EMP_CNAME": teacher,
            "SYEAR": str(year),
            "SEME": str(term),
            "DEPT_ID": str(filters.get("deptID") or "").strip() or None,
            "SCH_SYS_M": str(filters.get("systemID") or "").strip() or None,
            "COMMON_ID": str(filters.get("commonID") or "").strip() or None,
            "WEEK_ID": str(filters.get("weekID") or "").strip() or None,
            "LESSON_IDS": ",".join(lesson_codes),
        }

        courses: list[dict[str, Any]] = []
        page, page_count = 0, 1
        while page < min(page_count, COURSE_SEARCH_MAX_PAGES):
            payload = await self.client.request(
                "course_search",
                "/course/search",
                body={**body, "PAGEINDEX": page},
                auth=False,
            )
            if not isinstance(payload, dict):
                break
            courses.extend(parser.parse_course_search_item(x) for x in payload.get("data") or [] if isinstance(x, dict))
            page_count = _to_int(payload.get("PAGECOUNT") or 0, "頁數")
            page += 1
        return courses

    async def get_course_detail(self, open_id: str) -> Any:
        oid = str(open_id).strip()
        payload = await self.client.request(
            "course_detail",
            f"/course/{quote(oid, safe='')}",
            method="GET",
            auth=False,
            dump_params={"open_ID": oid},
        )
        detail = parser.parse_course_detail(payload, oid)
        if detail is not None:
            self._must_cache[oid] = str(detail.get("must_TXT") or "")
        return detail

    async def get_locations(self) -> Any:
        return self._not_supported("校園地點查詢", "網站沒有對應的端點。")

    async def get_map_poi(self, poi_type: str = "") -> Any:
        return self._not_supported("校園地圖查詢", "網站沒有對應的端點。")

    async def search_library_books(self, qtype: str, qtext: str, page: int = 1) -> Any:
        # 網站只有單一關鍵字搜尋，qtype（書名／作者／ISBN）無法區分，一律以關鍵字查詢
        payload = await self.client.request(
            "library_search",
            "/library/search",
            method="GET",
            params={"query": qtext, "page": int(page)},
            auth=False,
        )
        return parser.parse_library_search(payload) if isinstance(payload, dict) else []

    async def get_library_book_detail(self, bib_ids: str) -> Any:
        ids = [x.strip() for x in str(bib_ids).split(",") if x.strip()]
        if not ids or not all(x.isdigit() for x in ids):
            raise NPTUError(f"館藏編號格式錯誤：{bib_ids!r}")
        results: list[dict[str, Any]] = []
        for bib_id in ids[:5]:
            payload = await self.client.request(
                "library_book",
                f"/library/book/{bib_id}",
                body={"secret": {"encryptedPwd": None}},
                auth=False,
                dump_params={"bibId": bib_id},
            )
            if isinstance(payload, dict):
                results.append(parser.parse_library_book(payload, bib_id))
        return results

    async def get_library_open_time(self, month: str = "") -> Any:
        return self._not_supported("圖書館開館時間查詢", "網站沒有對應的端點。")

    async def get_library_news(self, page: int = 1) -> Any:
        return self._not_supported("圖書館公告查詢", "網站沒有對應的端點。")


# Alias for uniform dynamic import across sources
Adapter = WebsiteAdapter
