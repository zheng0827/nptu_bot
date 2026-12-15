"""通用來源（common）的非同步 HTTP 客戶端。"""
from __future__ import annotations

import logging
import re

import httpx

from common.constants import DEFAULT_TIMEOUT, LIBRARY_SCHEDULE_URL, USER_AGENT
from core.base_adapter import NPTUError

logger = logging.getLogger(__name__)


def normalize_schedule_date(raw_date: str | None) -> str:
    """將使用者輸入的日期正規化為 main.asp 所需的 YYYY/MM/DD；空字串表示不限日期。"""
    text = str(raw_date or "").strip()
    if not text:
        return ""
    cleaned = text.replace("-", "/").replace(".", "/")
    m_compact = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", cleaned)
    if m_compact:
        return f"{m_compact.group(1)}/{m_compact.group(2)}/{m_compact.group(3)}"
    m_slash = re.fullmatch(r"(\d{4})/(\d{1,2})/(\d{1,2})", cleaned)
    if m_slash:
        y, mo, d = int(m_slash.group(1)), int(m_slash.group(2)), int(m_slash.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}/{mo:02d}/{d:02d}"
    raise NPTUError(f"日期格式錯誤：{raw_date!r}（請輸入 YYYY/MM/DD 或 YYYY-MM-DD，例如 2026/12/15）")


class CommonClient:
    """負責抓取跨來源共用的校內公開網頁（例如圖書館場地預約系統）。"""

    SOURCE_NAME = "common"

    def __init__(self) -> None:
        self._http = httpx.AsyncClient(
            timeout=DEFAULT_TIMEOUT,
            follow_redirects=True,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
            },
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def fetch_library_schedule_html(self, venue: str = "", date: str = "") -> str:
        """抓取 library.nptu.edu.tw/schedule/main.asp；指定場地或日期時以表單 POST 查詢。"""
        clean_venue = str(venue or "").strip()
        clean_date = normalize_schedule_date(date)
        try:
            if clean_venue or clean_date:
                resp = await self._http.post(
                    LIBRARY_SCHEDULE_URL,
                    data={
                        "r_type": clean_venue,
                        "r_date": clean_date,
                        "search": "查詢場地",
                    },
                    headers={"Referer": LIBRARY_SCHEDULE_URL},
                )
            else:
                resp = await self._http.get(LIBRARY_SCHEDULE_URL)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            logger.warning("Failed to fetch library schedule: %s", exc)
            raise NPTUError(f"無法連線至屏大圖書館場地預約系統：{exc}") from exc

        resp.encoding = resp.encoding or "utf-8"
        return resp.text
