"""Unified NPTU data requester facade routing to configured source Adapters."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, Callable, Coroutine, Literal

from application.Adapter import ApplicationAdapter
from common.Adapter import CommonAdapter
from common.client import normalize_schedule_date
from core.base_adapter import BaseNptuAdapter, NPTUError, TempDataDumper
from core.gpa import ScoreSummary, summarize_scores
from core.library_schedule_renderer import render_library_schedule_png
from core.schedule_renderer import render_schedule_png
from core.score_chart_renderer import render_score_trend_png
from core.storage import BotStorage
from website.Adapter import WebsiteAdapter

logger = logging.getLogger(__name__)

ScopeType = Literal["term", "year", "all"]
AttendanceFilter = Literal["all", "leave", "absent"]


def _is_absent_record(rec: dict[str, Any]) -> bool:
    """Classifier distinguishing 曠課 (unexcused absence) from 請假 (leave) using real NPTU fields."""
    if str(rec.get("cutclass_ID") or "").strip() or str(rec.get("cutclass_TXT") or "").strip():
        return True
    combined = " ".join(
        str(rec.get(k) or "")
        for k in (
            "excuse_TXT",
            "filter_TXT",
            "excuse_NAME",
            "EXCUSE_NAME",
            "leave_NAME",
            "type_NAME",
            "status_TXT",
            "EXCUSE_ID",
            "status",
        )
    )
    return "曠" in combined or "缺席" in combined


def _safe_float(val: Any) -> float:
    try:
        return float(str(val).strip())
    except (TypeError, ValueError):
        return 0.0


def _merge_stat_dicts(items: list[Any]) -> tuple[dict[str, float], list[dict[str, Any]]]:
    """Aggregate real student_leave_statistics course records into totals and per-course rows."""
    total_leave = 0.0
    total_abwol = 0.0
    total_hours = 0.0
    course_rows: list[dict[str, Any]] = []

    for item in items:
        if not isinstance(item, list):
            continue
        for entry in item:
            if not isinstance(entry, dict):
                continue
            leave_h = _safe_float(entry.get("leave_HOURS"))
            abwol_h = _safe_float(entry.get("abwol_HOURS"))
            subj_h = _safe_float(entry.get("subj_TOTAL_HOURS"))
            total_leave += leave_h
            total_abwol += abwol_h
            total_hours += subj_h
            course_rows.append(
                {
                    "syear": str(entry.get("syear") or ""),
                    "seme": str(entry.get("seme") or ""),
                    "subj_CNAME": str(entry.get("subj_CNAME") or entry.get("subj_ID") or "未命名科目"),
                    "subj_ID": str(entry.get("subj_ID") or ""),
                    "leave_HOURS": leave_h,
                    "abwol_HOURS": abwol_h,
                    "subj_TOTAL_HOURS": subj_h,
                    "deduct_TXT": str(entry.get("deduct_TXT") or "").strip(),
                }
            )

    totals: dict[str, float] = {}
    if course_rows:
        totals = {
            "請假總節數": total_leave,
            "曠課總節數": total_abwol,
            "缺曠合計節數": total_leave + total_abwol,
            "統計課程數": float(len(course_rows)),
        }
    return totals, course_rows


class NptuRequester:
    """Facade used by discord_bot.py to access application/ or website/ adapters."""

    def __init__(
        self,
        default_source: str | None = None,
        storage: BotStorage | None = None,
        dumper: TempDataDumper | None = None,
        cache_ttl: int | None = None,
    ):
        self.default_source = (default_source or os.getenv("NPTU_DEFAULT_SOURCE", "website")).strip().lower()
        self.storage = storage or BotStorage()
        self.dumper = dumper or TempDataDumper()
        self.cache_ttl = cache_ttl if cache_ttl is not None else int(os.getenv("NPTU_CACHE_TTL", "300"))

        self._adapters: dict[str, BaseNptuAdapter] = {
            "application": ApplicationAdapter(storage=self.storage, dumper=self.dumper),
            "website": WebsiteAdapter(storage=self.storage, dumper=self.dumper),
        }
        # 通用來源（common）：跨 website / application 共用，僅需實作一次
        self.common = CommonAdapter(dumper=self.dumper)

    def get_adapter(self, source: str | None = None) -> BaseNptuAdapter:
        key = (source or self.default_source).strip().lower()
        if key not in self._adapters:
            raise NPTUError(f"不支援的資料來源：{key}（可用：{', '.join(self._adapters)}）")
        return self._adapters[key]

    def get_common_adapter(self) -> CommonAdapter:
        return self.common

    async def close(self) -> None:
        for adapter in self._adapters.values():
            await adapter.close()
        await self.common.close()

    async def _cached(
        self,
        cache_key: str,
        fetcher: Callable[[], Coroutine[Any, Any, Any]],
        *,
        force_refresh: bool = False,
        ttl: int | None = None,
    ) -> Any:
        effective_ttl = self.cache_ttl if ttl is None else ttl
        if not force_refresh and effective_ttl > 0:
            hit = self.storage.cache_get(cache_key, effective_ttl)
            if hit is not None:
                return hit
        data = await fetcher()
        if effective_ttl > 0:
            self.storage.cache_put(cache_key, data)
        return data

    # =========================================================================
    # Auth & Profile
    # =========================================================================
    async def login(self, force: bool = False, source: str | None = None) -> dict[str, Any]:
        return await self.get_adapter(source).login(force=force)

    async def logout(self, source: str | None = None) -> None:
        adapter = self.get_adapter(source)
        await adapter.logout()
        self.storage.cache_clear_prefix(f"{adapter.source_name}:")

    def get_profile(self, source: str | None = None) -> dict[str, Any]:
        return self.get_adapter(source).get_profile()

    # =========================================================================
    # Semesters
    # =========================================================================
    async def get_semesters(self, *, force_refresh: bool = False, source: str | None = None) -> list[dict[str, Any]]:
        adapter = self.get_adapter(source)
        return await self._cached(
            f"{adapter.source_name}:semesters",
            adapter.get_semesters,
            force_refresh=force_refresh,
            ttl=600,
        )

    @staticmethod
    def _pick_default_semester(semesters: list[dict[str, Any]]) -> dict[str, Any]:
        for sem in semesters:
            if str(sem.get("default") or "").strip().lower() == "yes":
                return sem
        for sem in semesters:
            if str(sem.get("default_PHASE") or "-1") not in {"-1", "0", ""}:
                return sem
        return semesters[0]

    @staticmethod
    def _format_term_label(year: str, term: str) -> str:
        if str(term) == "3":
            return f"{year} 學年暑期"
        return f"{year} 學年第 {term} 學期"

    async def get_latest_semester(self, source: str | None = None) -> tuple[str, str, str]:
        semesters = await self.get_semesters(source=source)
        if not semesters:
            raise NPTUError("找不到任何學期資料。")
        current = self._pick_default_semester(semesters)
        year = str(current.get("syear") or "")
        term = str(current.get("seme") or "1")
        phase = str(current.get("default_PHASE") or "4")
        if phase in {"-1", "0", ""}:
            phase = "1"
        return year, term, phase

    async def _resolve_semesters_for_scope(
        self,
        scope: ScopeType,
        year: str | None = None,
        term: str | None = None,
        source: str | None = None,
    ) -> tuple[list[tuple[str, str]], str]:
        semesters = await self.get_semesters(source=source)
        if not semesters and not year:
            raise NPTUError("無法取得學期清單。")

        if scope == "term":
            if year and term:
                return [(str(year), str(term))], self._format_term_label(str(year), str(term))
            latest_y, latest_t, _ = await self.get_latest_semester(source=source)
            y = str(year or latest_y)
            t = str(term or latest_t)
            return [(y, t)], self._format_term_label(y, t)

        if scope == "year":
            default_sem = self._pick_default_semester(semesters) if semesters else {}
            target_year = str(year or default_sem.get("syear") or "")
            pairs = [
                (str(s.get("syear")), str(s.get("seme")))
                for s in semesters
                if str(s.get("syear")) == target_year and s.get("seme")
            ]
            if not pairs:
                pairs = [(target_year, "1"), (target_year, "2")]
            return pairs, f"{target_year} 學年度"

        # scope == "all"
        pairs = [
            (str(s.get("syear")), str(s.get("seme")))
            for s in semesters
            if s.get("syear") and s.get("seme")
        ]
        return pairs, "在學期間（全部學期）"

    # =========================================================================
    # 1. Attendance / Leave Statistics & Records
    # =========================================================================
    async def get_attendance_statistics(
        self,
        scope: ScopeType = "term",
        year: str | None = None,
        term: str | None = None,
        *,
        force_refresh: bool = False,
        source: str | None = None,
    ) -> dict[str, Any]:
        adapter = self.get_adapter(source)
        pairs, label = await self._resolve_semesters_for_scope(scope, year, term, source=source)

        async def _fetch_one(y: str, t: str) -> tuple[str, str, Any]:
            data = await self._cached(
                f"{adapter.source_name}:leave_stat:{y}:{t}",
                lambda: adapter.get_leave_statistics(y, t),
                force_refresh=force_refresh,
            )
            return y, t, data

        results = await asyncio.gather(*[_fetch_one(y, t) for y, t in pairs], return_exceptions=True)
        raw_items: list[dict[str, Any]] = []
        raw_payloads: list[Any] = []
        for res in results:
            if isinstance(res, Exception):
                logger.warning("Failed to fetch leave statistics: %s", res)
                continue
            y, t, data = res
            if data is not None:
                raw_items.append({"year": y, "term": t, "data": data})
                raw_payloads.append(data)

        totals, course_rows = _merge_stat_dicts(raw_payloads)
        return {
            "scope": scope,
            "label": label,
            "semesters": pairs,
            "totals": totals,
            "courses": course_rows,
            "raw_by_semester": raw_items,
        }

    async def get_attendance_records(
        self,
        scope: ScopeType = "term",
        record_filter: AttendanceFilter = "all",
        year: str | None = None,
        term: str | None = None,
        *,
        force_refresh: bool = False,
        source: str | None = None,
    ) -> dict[str, Any]:
        adapter = self.get_adapter(source)
        pairs, label = await self._resolve_semesters_for_scope(scope, year, term, source=source)

        async def _fetch_one(y: str, t: str) -> list[dict[str, Any]]:
            rows = await self._cached(
                f"{adapter.source_name}:leave_list:{y}:{t}",
                lambda: adapter.get_leave_list(y, t),
                force_refresh=force_refresh,
            )
            enriched = []
            for row in rows:
                item = dict(row)
                item.setdefault("_year", y)
                item.setdefault("_term", t)
                enriched.append(item)
            return enriched

        results = await asyncio.gather(*[_fetch_one(y, t) for y, t in pairs], return_exceptions=True)
        all_rows: list[dict[str, Any]] = []
        for res in results:
            if isinstance(res, Exception):
                logger.warning("Failed to fetch leave list: %s", res)
                continue
            all_rows.extend(res)

        if record_filter == "absent":
            filtered = [r for r in all_rows if _is_absent_record(r)]
        elif record_filter == "leave":
            filtered = [r for r in all_rows if not _is_absent_record(r)]
        else:
            filtered = all_rows

        return {
            "scope": scope,
            "filter": record_filter,
            "label": label,
            "semesters": pairs,
            "records": filtered,
            "total_before_filter": len(all_rows),
        }

    # =========================================================================
    # 2. Scores & Official NPTU 4.0 GPA
    # =========================================================================
    async def get_scores(
        self,
        scope: ScopeType = "term",
        year: str | None = None,
        term: str | None = None,
        *,
        force_refresh: bool = False,
        source: str | None = None,
        demo_seed: int | None = None,
    ) -> dict[str, Any]:
        adapter = self.get_adapter(source)
        pairs, label = await self._resolve_semesters_for_scope(scope, year, term, source=source)

        async def _fetch_one(y: str, t: str) -> list[dict[str, Any]]:
            rows = await self._cached(
                f"{adapter.source_name}:scores:{y}:{t}",
                lambda: adapter.get_scores(y, t),
                force_refresh=force_refresh,
            )
            enriched = []
            for row in rows:
                item = dict(row)
                item.setdefault("_year", y)
                item.setdefault("_term", t)
                enriched.append(item)
            return enriched

        results = await asyncio.gather(*[_fetch_one(y, t) for y, t in pairs], return_exceptions=True)
        records: list[dict[str, Any]] = []
        for res in results:
            if isinstance(res, Exception):
                logger.warning("Failed to fetch scores: %s", res)
                continue
            records.extend(res)

        if demo_seed is not None:
            records = self._apply_demo_scores(records, demo_seed)
            label = f"{label}（虛擬資料）"

        summary: ScoreSummary = summarize_scores(records)
        return {
            "scope": scope,
            "label": label,
            "semesters": pairs,
            "records": records,
            "summary": summary,
            "demo_mode": demo_seed is not None,
        }

    @staticmethod
    def _apply_demo_scores(records: list[dict[str, Any]], seed: int) -> list[dict[str, Any]]:
        """Keep real course info but replace scores/ranks with deterministic random 60~86 demo data."""
        import hashlib
        import random

        by_sem: dict[tuple[str, str], list[dict[str, Any]]] = {}
        cloned: list[dict[str, Any]] = []
        for rec in records:
            item = dict(rec)
            y = str(item.get("_year") or item.get("syear") or "")
            t = str(item.get("_term") or item.get("seme") or "")
            subj_key = str(item.get("subj_ID") or item.get("subj_CN") or "")
            raw_key = f"{seed}:{y}:{t}:{subj_key}".encode("utf-8")
            h = int.from_bytes(hashlib.sha256(raw_key).digest()[:8], "big")
            rng = random.Random(h)
            fake_score = rng.randint(60, 86)
            item["score"] = f"{fake_score}.0"
            item["score_TXT"] = str(fake_score)
            item["pass_TXT"] = "是"
            item["pass_YN"] = "Y"
            cloned.append(item)
            by_sem.setdefault((y, t), []).append(item)

        # Recalculate consistent fake sco_AVG (avg, rank, conduct) per semester without leaking real stats
        for (y, t), sem_rows in by_sem.items():
            sem_summary = summarize_scores(sem_rows)
            avg_val = sem_summary.weighted_score_avg or 75.0
            meta_h = int.from_bytes(hashlib.sha256(f"{seed}:{y}:{t}:meta".encode("utf-8")).digest()[:8], "big")
            meta_rng = random.Random(meta_h)
            fake_rank = meta_rng.randint(10, 32)
            fake_conduct = meta_rng.randint(82, 88)
            fake_sco_avg = f"學業平均：{avg_val:.2f}  班級名次：{fake_rank}/51  操行成績：{fake_conduct}"
            for row in sem_rows:
                row["sco_AVG"] = fake_sco_avg
        return cloned

    async def get_score_trend(
        self,
        *,
        force_refresh: bool = False,
        source: str | None = None,
        demo_seed: int | None = None,
    ) -> dict[str, Any]:
        """Compute chronological per-semester averages & GPA and render a dark-theme line chart PNG."""
        adapter = self.get_adapter(source)
        semesters = await self.get_semesters(force_refresh=force_refresh, source=source)
        pairs: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for s in semesters:
            y = str(s.get("syear") or "").strip()
            t = str(s.get("seme") or "").strip()
            if y and t and (y, t) not in seen:
                seen.add((y, t))
                pairs.append((y, t))

        def _sort_key(pair: tuple[str, str]) -> tuple[int, int]:
            try:
                return (int(pair[0]), int(pair[1]))
            except ValueError:
                return (0, 0)

        pairs.sort(key=_sort_key)

        async def _fetch_one(y: str, t: str) -> tuple[str, str, list[dict[str, Any]]]:
            rows = await self._cached(
                f"{adapter.source_name}:scores:{y}:{t}",
                lambda: adapter.get_scores(y, t),
                force_refresh=force_refresh,
            )
            return y, t, rows

        results = await asyncio.gather(*[_fetch_one(y, t) for y, t in pairs], return_exceptions=True)

        points: list[dict[str, Any]] = []
        all_records: list[dict[str, Any]] = []
        import re

        for res in results:
            if isinstance(res, Exception):
                logger.warning("Failed to fetch semester score for trend: %s", res)
                continue
            y, t, rows = res
            if not rows:
                continue
            if demo_seed is not None:
                enriched = [{**dict(r), "_year": y, "_term": t} for r in rows]
                rows = self._apply_demo_scores(enriched, demo_seed)
            all_records.extend(rows)
            sem_summary = summarize_scores(rows)
            if sem_summary.weighted_score_avg is None:
                continue
            label = f"{y}-暑" if t == "3" else f"{y}-{t}"
            sco_avg = str(rows[0].get("sco_AVG") or "")
            m_rank = re.search(r"班級名次[：:]\s*([^\s]+)", sco_avg)
            m_cond = re.search(r"操行成績[：:]\s*([^\s]+)", sco_avg)
            points.append(
                {
                    "year": y,
                    "term": t,
                    "label": label,
                    "avg": sem_summary.weighted_score_avg,
                    "gpa": sem_summary.gpa,
                    "credits": sem_summary.earned_credits,
                    "courses": sem_summary.graded_courses,
                    "rank": m_rank.group(1).strip() if m_rank else "",
                    "conduct": m_cond.group(1).strip() if m_cond else "",
                }
            )

        overall = summarize_scores(all_records)
        student_name = str((self.get_profile(source) or {}).get("std_CNAME") or "")
        if demo_seed is not None:
            student_name = f"{student_name}（虛擬資料）" if student_name else "虛擬資料"
        png_bytes = (
            await asyncio.to_thread(render_score_trend_png, points, overall, student_name)
            if points
            else None
        )
        return {
            "points": points,
            "overall": overall,
            "png_bytes": png_bytes,
            "demo_mode": demo_seed is not None,
        }

    # =========================================================================
    # 3. Schedule & PNG Rendering
    # =========================================================================
    async def get_schedule(
        self,
        year: str | None = None,
        term: str | None = None,
        phase: str | None = None,
        *,
        force_refresh: bool = False,
        source: str | None = None,
    ) -> dict[str, Any]:
        adapter = self.get_adapter(source)
        if not year or not term or not phase:
            ly, lt, lp = await self.get_latest_semester(source=source)
            year = str(year or ly)
            term = str(term or lt)
            phase = str(phase or lp)

        courses = await self._cached(
            f"{adapter.source_name}:courses:{year}:{term}:{phase}",
            lambda: adapter.get_courses(year, term, phase),
            force_refresh=force_refresh,
        )
        png_bytes = await asyncio.to_thread(render_schedule_png, courses) if courses else None
        return {
            "year": year,
            "term": term,
            "phase": phase,
            "courses": courses,
            "png_bytes": png_bytes,
        }

    # =========================================================================
    # 4. Leave Application & Cancellation
    # =========================================================================
    async def get_leave_ask_list(self, status: str = "A", source: str | None = None) -> list[dict[str, Any]]:
        return await self.get_adapter(source).get_leave_ask_list(status=status)

    async def get_leave_basic_data(self, *, force_refresh: bool = False, source: str | None = None) -> Any:
        adapter = self.get_adapter(source)
        return await self._cached(
            f"{adapter.source_name}:leave_basic_data",
            adapter.get_leave_basic_data,
            force_refresh=force_refresh,
            ttl=3600,
        )

    async def submit_leave(
        self,
        excuse_date: str,
        lesson_ids: str,
        excuse_id: str,
        reason: str,
        file_base64: str = "",
        file_type: str = "jpg",
        source: str | None = None,
    ) -> dict[str, Any]:
        adapter = self.get_adapter(source)
        result = await adapter.submit_leave(
            excuse_date=excuse_date,
            lesson_ids=lesson_ids,
            excuse_id=excuse_id,
            reason=reason,
            file_base64=file_base64,
            file_type=file_type,
        )
        self.storage.cache_clear_prefix(f"{adapter.source_name}:leave_")
        return result

    async def delete_leave(
        self,
        excuse_date: str,
        excuse_id: str,
        lesson_id: str,
        file_pk: str,
        source: str | None = None,
    ) -> dict[str, Any]:
        adapter = self.get_adapter(source)
        result = await adapter.delete_leave(
            excuse_date=excuse_date,
            excuse_id=excuse_id,
            lesson_id=lesson_id,
            file_pk=file_pk,
        )
        self.storage.cache_clear_prefix(f"{adapter.source_name}:leave_")
        return result

    # =========================================================================
    # 5 & 6. Rewards & Academic Score Alerts
    # =========================================================================
    async def get_rewards(self, *, force_refresh: bool = False, source: str | None = None) -> Any:
        adapter = self.get_adapter(source)
        return await self._cached(
            f"{adapter.source_name}:rewards",
            adapter.get_rewards,
            force_refresh=force_refresh,
        )

    async def get_score_alerts(
        self,
        year: str | None = None,
        term: str | None = None,
        *,
        force_refresh: bool = False,
        source: str | None = None,
    ) -> dict[str, Any]:
        adapter = self.get_adapter(source)
        if not year or not term:
            ly, lt, _ = await self.get_latest_semester(source=source)
            year = str(year or ly)
            term = str(term or lt)
        data = await self._cached(
            f"{adapter.source_name}:alerts:{year}:{term}",
            lambda: adapter.get_score_alerts(year, term),
            force_refresh=force_refresh,
        )
        return {"year": year, "term": term, "data": data}

    # =========================================================================
    # 7, 8, 9. Public No-Login Queries (Courses, Classrooms, Library)
    # =========================================================================
    async def get_public_course_year_term(self, source: str | None = None) -> Any:
        adapter = self.get_adapter(source)
        return await self._cached(
            f"{adapter.source_name}:pub_course_yt_v2",
            adapter.get_course_year_term,
            ttl=3600,
        )

    async def get_public_latest_year_term(self, source: str | None = None) -> tuple[str, str]:
        raw = await self.get_public_course_year_term(source=source)
        parsed = self._extract_year_terms(raw)
        if parsed:
            return parsed[0]["year"], parsed[0]["term"]
        raise NPTUError("無法自動取得公開開課學期，請手動指定學年與學期。")

    @staticmethod
    def _extract_year_terms(raw: Any) -> list[dict[str, str]]:
        """Recursively parse any getCourseYearTerm shape into [{'id','year','term','name'}]."""
        import re

        year_terms: list[dict[str, str]] = []
        seen: set[str] = set()

        def _add(sy: str, sm: str, lbl: str = "") -> None:
            sy = sy.strip()
            sm = sm.strip()
            if not sy or not sm:
                return
            key = f"{sy}:{sm}"
            if key in seen:
                return
            seen.add(key)
            name = lbl.strip() or (f"{sy}學年暑期" if sm == "3" else f"{sy}學年第{sm}學期")
            year_terms.append({"id": key, "year": sy, "term": sm, "name": name})

        def _walk(obj: Any) -> None:
            if isinstance(obj, list):
                for item in obj:
                    _walk(item)
            elif isinstance(obj, dict):
                # Pattern 1: {"yearList": ["115","114"], "termList": ["1","2"]}
                years_arr: list[str] = []
                terms_arr: list[str] = []
                for k, v in obj.items():
                    kl = k.lower()
                    if isinstance(v, list) and "year" in kl and "term" not in kl:
                        for el in v:
                            if isinstance(el, (str, int)):
                                years_arr.append(str(el).strip())
                            elif isinstance(el, dict):
                                for ek in ("year", "YEAR", "syear", "SYEAR", "code", "CODE", "id", "ID", "value"):
                                    if el.get(ek) not in (None, ""):
                                        years_arr.append(str(el[ek]).strip())
                                        break
                    elif isinstance(v, list) and any(t in kl for t in ("term", "seme", "sem")):
                        for el in v:
                            if isinstance(el, (str, int)):
                                terms_arr.append(str(el).strip())
                            elif isinstance(el, dict):
                                for ek in ("term", "TERM", "seme", "SEME", "sem", "SEM", "code", "CODE", "id", "ID", "value"):
                                    if el.get(ek) not in (None, ""):
                                        terms_arr.append(str(el[ek]).strip())
                                        break
                if years_arr:
                    use_terms = terms_arr or ["2", "1"]
                    for y in years_arr:
                        for t in use_terms:
                            _add(y, t)
                    return

                # Pattern 2: single record dict with year + term keys (any casing)
                sy = ""
                sm = ""
                lbl = ""
                for k, v in obj.items():
                    if not isinstance(v, (str, int)):
                        continue
                    kl = k.lower()
                    sv = str(v).strip()
                    if not sv:
                        continue
                    if kl in {"syear", "year", "acad_year", "yr"} and not sy:
                        sy = sv
                    elif kl in {"seme", "term", "sem", "semester"} and not sm:
                        sm = sv
                    elif kl in {"syse_txt", "name", "txt", "title", "label", "cname"} and not lbl:
                        lbl = sv
                if sy and sm:
                    _add(sy, sm, lbl)
                    return

                # Pattern 3: combined string like "115-1" or "1151" in values
                for v in obj.values():
                    if isinstance(v, (list, dict)):
                        _walk(v)
                    elif isinstance(v, str):
                        m = re.fullmatch(r"(\d{3})[-_/]?([123])", v.strip())
                        if m:
                            _add(m.group(1), m.group(2))

        _walk(raw)
        return year_terms

    async def get_course_departments(self, year: str | None = None, source: str | None = None) -> Any:
        adapter = self.get_adapter(source)
        if not year:
            try:
                year, _ = await self.get_public_latest_year_term(source=source)
            except Exception:
                year = "115"
        cache_key = f"{adapter.source_name}:pub_course_depts_v2:{year}"
        hit = self.storage.cache_get(cache_key, 3600)
        if hit:
            return hit
        raw = await adapter.get_course_departments(str(year))
        if raw:
            self.storage.cache_put(cache_key, raw)
        return raw

    async def get_course_basic_data(self, source: str | None = None) -> Any:
        adapter = self.get_adapter(source)
        return await self._cached(
            f"{adapter.source_name}:pub_course_basic_v2",
            adapter.get_course_basic_data,
            ttl=3600,
        )

    async def get_course_filter_options(
        self,
        year: str | None = None,
        source: str | None = None,
    ) -> dict[str, list[dict[str, str]]]:
        """Extract normalized lists for year_terms, departments (deptID), and common courses (commonID)."""

        def _extract_pair(item: dict[str, Any]) -> tuple[str, str]:
            id_val = ""
            for k in (
                "deptID", "DEPT_ID", "dept_ID", "divs_ID", "DIVS_ID", "commonID", "COMMON_ID",
                "common_ID", "CODE", "code", "id", "ID", "value", "VALUE", "key", "KEY",
            ):
                if item.get(k) not in (None, ""):
                    id_val = str(item[k]).strip()
                    break
            name_val = ""
            for k in (
                "deptName", "DEPT_NAME", "dept_CNAME", "divs_CNAME", "DIVS_CNAME", "commonName",
                "COMMON_NAME", "common_CNAME", "NAME", "name", "CNAME", "cname", "TXT", "txt",
                "label", "title", "text",
            ):
                if item.get(k) not in (None, ""):
                    name_val = str(item[k]).strip()
                    break
            if not id_val or not name_val:
                scalars = [str(v).strip() for v in item.values() if isinstance(v, (str, int, float)) and str(v).strip()]
                if len(scalars) >= 2:
                    id_val = id_val or scalars[0]
                    name_val = name_val or scalars[1]
            return id_val, name_val

        def _collect_pairs(obj: Any, out: list[dict[str, str]], seen: set[str]) -> None:
            if isinstance(obj, list):
                for entry in obj:
                    if isinstance(entry, dict):
                        sub_lists = [v for v in entry.values() if isinstance(v, list)]
                        if sub_lists:
                            for sl in sub_lists:
                                _collect_pairs(sl, out, seen)
                        else:
                            did, dname = _extract_pair(entry)
                            if did and dname and did not in seen:
                                seen.add(did)
                                out.append({"id": did, "name": dname})
            elif isinstance(obj, dict):
                # Check if dict itself maps code -> name directly (e.g. {"34CM": "電腦科學系"})
                if obj and all(isinstance(v, str) for v in obj.values()):
                    for k, v in obj.items():
                        did, dname = str(k).strip(), v.strip()
                        if did and dname and did not in seen:
                            seen.add(did)
                            out.append({"id": did, "name": dname})
                    return
                for v in obj.values():
                    if isinstance(v, (list, dict)):
                        _collect_pairs(v, out, seen)

        # 1) Fetch year_terms first so we have a guaranteed valid year for getCourseDeptByYear
        year_terms: list[dict[str, str]] = []
        try:
            raw_yt = await self.get_public_course_year_term(source=source)
            year_terms = self._extract_year_terms(raw_yt)
        except Exception as exc:
            logger.warning("Failed to fetch public course year_term: %s", exc)

        # Fallback if getCourseYearTerm returns unexpected/empty structure
        if not year_terms:
            for y in ("115", "114", "113"):
                for t in ("2", "1"):
                    year_terms.append({"id": f"{y}:{t}", "year": y, "term": t, "name": f"{y}學年第{t}學期"})

        target_year = str(year or year_terms[0]["year"])

        raw_depts, raw_basic = await asyncio.gather(
            self.get_course_departments(year=target_year, source=source),
            self.get_course_basic_data(source=source),
            return_exceptions=True,
        )

        # 2) Departments (deptID)
        departments: list[dict[str, str]] = []
        seen_d: set[str] = set()
        if not isinstance(raw_depts, Exception) and raw_depts:
            _collect_pairs(raw_depts, departments, seen_d)

        # 3) Common / General Education (commonID) from course_basic_data
        commons: list[dict[str, str]] = []
        seen_c: set[str] = set()
        if isinstance(raw_basic, dict):
            for k, v in raw_basic.items():
                kl = k.lower()
                if isinstance(v, list) and any(tok in kl for tok in ("common", "general", "gec", "comm", "通識", "共選")):
                    _collect_pairs(v, commons, seen_c)
                elif not departments and isinstance(v, list) and any(tok in kl for tok in ("dept", "div")):
                    _collect_pairs(v, departments, seen_d)
            if not commons:
                for k, v in raw_basic.items():
                    kl = k.lower()
                    if isinstance(v, list) and not any(tok in kl for tok in ("week", "lesson", "system", "phase", "year")):
                        _collect_pairs(v, commons, seen_c)
                        if commons:
                            break
        elif isinstance(raw_basic, list):
            _collect_pairs(raw_basic, commons, seen_c)

        logger.info(
            "Loaded course filter options (year=%s): year_terms=%d, departments=%d, commons=%d",
            target_year,
            len(year_terms),
            len(departments),
            len(commons),
        )
        return {"year_terms": year_terms, "departments": departments, "commons": commons}

    async def query_school_courses(
        self,
        year: str | None = None,
        term: str | None = None,
        *,
        source: str | None = None,
        **filters: str,
    ) -> dict[str, Any]:
        adapter = self.get_adapter(source)
        if not year or not term:
            ly, lt = await self.get_public_latest_year_term(source=source)
            year = str(year or ly)
            term = str(term or lt)
        clean_filters = {k: str(v).strip() for k, v in filters.items() if v not in (None, "")}
        cache_key = f"{adapter.source_name}:pub_courses:{year}:{term}:{json.dumps(clean_filters, sort_keys=True, ensure_ascii=False)}"
        courses = await self._cached(
            cache_key,
            lambda: adapter.query_school_courses(year, term, **clean_filters),
            ttl=300,
        )
        return {"year": year, "term": term, "filters": clean_filters, "courses": courses}

    async def get_course_detail(self, open_id: str, source: str | None = None) -> Any:
        adapter = self.get_adapter(source)
        return await self._cached(
            f"{adapter.source_name}:pub_course_detail:{open_id}",
            lambda: adapter.get_course_detail(open_id),
            ttl=3600,
        )

    async def query_classrooms(
        self,
        year: str | None = None,
        term: str | None = None,
        week_id: str = "",
        lesson_start: str = "",
        lesson_end: str = "",
        keyword: str = "",
        *,
        source: str | None = None,
    ) -> dict[str, Any]:
        """Query classroom usage via public course timetable + campus building locations."""
        adapter = self.get_adapter(source)
        filters: dict[str, str] = {}
        if week_id:
            filters["weekID"] = week_id
        if lesson_start:
            filters["lessonStartID"] = lesson_start
        if lesson_end:
            filters["lessonEndID"] = lesson_end

        course_res = await self.query_school_courses(year, term, source=source, **filters)
        courses = course_res["courses"]
        kw = keyword.strip().lower()

        room_map: dict[str, list[dict[str, Any]]] = {}
        for c in courses:
            room = str(
                c.get("room_CNAME")
                or c.get("ROOM_CNAME")
                or c.get("room")
                or c.get("classRoom")
                or ""
            ).strip()
            if not room:
                continue
            if kw and kw not in room.lower():
                continue
            room_map.setdefault(room, []).append(c)

        locations = await self._cached(
            f"{adapter.source_name}:pub_locations",
            adapter.get_locations,
            ttl=3600,
        )
        matched_locations: list[Any] = []
        if isinstance(locations, list):
            for loc in locations:
                if not kw or kw in json.dumps(loc, ensure_ascii=False).lower():
                    matched_locations.append(loc)

        return {
            "year": course_res["year"],
            "term": course_res["term"],
            "filters": filters,
            "keyword": keyword,
            "rooms": room_map,
            "locations": matched_locations[:15],
        }

    async def search_library_books(
        self,
        qtext: str,
        qtype: str = "title",
        page: int = 1,
        *,
        source: str | None = None,
    ) -> Any:
        adapter = self.get_adapter(source)
        return await self._cached(
            f"{adapter.source_name}:lib_search:{qtype}:{qtext}:{page}",
            lambda: adapter.search_library_books(qtype=qtype, qtext=qtext, page=page),
            ttl=300,
        )

    async def get_library_book_detail(self, bib_ids: str, source: str | None = None) -> Any:
        adapter = self.get_adapter(source)
        return await self._cached(
            f"{adapter.source_name}:lib_detail:{bib_ids}",
            lambda: adapter.get_library_book_detail(bib_ids),
            ttl=300,
        )

    async def get_library_open_time(self, month: str = "", source: str | None = None) -> Any:
        adapter = self.get_adapter(source)
        return await self._cached(
            f"{adapter.source_name}:lib_opentime:{month or 'lv1'}",
            lambda: adapter.get_library_open_time(month=month),
            ttl=1800,
        )

    # =========================================================================
    # Common Source (通用來源): Library Venue Schedule
    # =========================================================================
    async def query_library_schedule(
        self,
        date: str = "",
        venue: str = "",
        applicant: str = "",
        *,
        force_refresh: bool = False,
        render_chart: bool = True,
    ) -> dict[str, Any]:
        """查詢屏大圖書館場地預約總表（透過通用來源 common）；單一場地時自動繪製類課表圖片。"""
        clean_venue = str(venue or "").strip()
        norm_date = normalize_schedule_date(date)
        clean_applicant = str(applicant or "").strip()

        cache_key = f"{self.common.source_name}:lib_schedule:{clean_venue}:{norm_date}"
        raw = await self._cached(
            cache_key,
            lambda: self.common.get_library_schedule(venue=clean_venue, date=norm_date),
            force_refresh=force_refresh,
            ttl=180,
        )

        venues: list[str] = list(raw.get("venues") or [])
        all_records: list[dict[str, Any]] = list(raw.get("records") or [])

        available_dates = sorted(
            {str(r.get("date") or "").strip() for r in all_records if str(r.get("date") or "").strip()}
        )
        available_applicants = sorted(
            {str(r.get("applicant") or "").strip() for r in all_records if str(r.get("applicant") or "").strip()}
        )

        if clean_applicant:
            kw = clean_applicant.lower()
            filtered = [r for r in all_records if kw in str(r.get("applicant") or "").lower()]
        else:
            filtered = all_records

        distinct_venues = sorted(
            {str(r.get("venue") or "").strip() for r in filtered if str(r.get("venue") or "").strip()}
        )
        chart_venue = clean_venue or (distinct_venues[0] if len(distinct_venues) == 1 else "")

        png_bytes: bytes | None = None
        if render_chart and chart_venue:
            png_bytes = await asyncio.to_thread(
                render_library_schedule_png,
                chart_venue,
                filtered,
                selected_date=norm_date,
                applicant_filter=clean_applicant,
            )

        return {
            "date": norm_date,
            "venue": clean_venue,
            "applicant": clean_applicant,
            "venues": venues,
            "available_dates": available_dates,
            "available_applicants": available_applicants,
            "records": filtered,
            "total_before_applicant_filter": len(all_records),
            "chart_venue": chart_venue,
            "png_bytes": png_bytes,
        }

    # =========================================================================
    # Background Polling Diff Engine (Score & Leave Notifications -> DM)
    # =========================================================================
    async def check_score_updates(self, source: str | None = None) -> list[dict[str, Any]]:
        """Detect newly published or updated scores for the latest semester."""
        year, term, _ = await self.get_latest_semester(source=source)
        res = await self.get_scores("term", year, term, force_refresh=True, source=source)
        records = res["records"]

        current_map: dict[str, dict[str, Any]] = {}
        for rec in records:
            subj_id = str(rec.get("subj_ID") or rec.get("subj_CN") or "")
            if not subj_id:
                continue
            current_map[subj_id] = {
                "subj_ID": subj_id,
                "subj_CN": str(rec.get("subj_CN") or subj_id),
                "score": str(rec.get("score") or "").strip(),
                "pass_TXT": str(rec.get("pass_TXT") or "").strip(),
                "credits": str(rec.get("credits") or ""),
                "year": year,
                "term": term,
            }

        snap_key = f"scores:{year}:{term}"
        previous = self.storage.get_snapshot(snap_key)
        self.storage.save_snapshot(snap_key, current_map)

        if previous is None:
            # First run establishes baseline without spamming
            return []

        changes: list[dict[str, Any]] = []
        for subj_id, cur in current_map.items():
            prev = previous.get(subj_id)
            if cur["score"] and (prev is None or prev.get("score") != cur["score"]):
                changes.append({**cur, "old_score": prev.get("score") if prev else ""})
        return changes

    async def check_leave_updates(self, source: str | None = None) -> list[dict[str, Any]]:
        """Detect newly created or status-changed leave records for the latest semester."""
        year, term, _ = await self.get_latest_semester(source=source)
        res = await self.get_attendance_records("term", "all", year, term, force_refresh=True, source=source)
        records = res["records"]

        current_map: dict[str, dict[str, Any]] = {}
        for idx, rec in enumerate(records):
            key = "|".join(
                str(rec.get(k) or "")
                for k in ("excuse_DT", "EXCUSE_DT", "lesson_ID", "LESSON_ID", "excuse_ID", "EXCUSE_ID", "open_ID", "FILE_PK")
            ).strip("|")
            if not key:
                key = f"row_{idx}"
            status_val = str(
                rec.get("check_M_TXT")
                or rec.get("status_TXT")
                or rec.get("STATUS_TXT")
                or rec.get("verify_TXT")
                or rec.get("status")
                or rec.get("STATUS")
                or ""
            ).strip()
            current_map[key] = {
                "key": key,
                "status": status_val,
                "year": year,
                "term": term,
                "raw": rec,
            }

        snap_key = f"leaves:{year}:{term}"
        previous = self.storage.get_snapshot(snap_key)
        self.storage.save_snapshot(snap_key, current_map)

        if previous is None:
            return []

        changes: list[dict[str, Any]] = []
        for key, cur in current_map.items():
            prev = previous.get(key)
            if prev is None:
                changes.append({**cur, "change_type": "new", "old_status": ""})
            elif prev.get("status") != cur["status"]:
                changes.append({**cur, "change_type": "status_changed", "old_status": prev.get("status", "")})
        return changes
