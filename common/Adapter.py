"""通用來源（common）Adapter：實作一次即可同時提供給 website 與 application 使用的功能。"""
from __future__ import annotations

from typing import Any

from common.client import CommonClient, normalize_schedule_date
from common.parser import parse_library_schedule_html
from core.base_adapter import TempDataDumper


class CommonAdapter:
    """通用資料來源轉接層（source_name = 'common'）。

    凡是不依賴行動屏大 APP API 或 RWD 網站登入態、直接對接校內公開服務的功能
    （例如圖書館場地預約系統），皆統一實作於此，避免在 application/ 與 website/ 重複撰寫。
    """

    source_name = "common"

    def __init__(self, dumper: TempDataDumper | None = None) -> None:
        self.dumper = dumper or TempDataDumper()
        self.client = CommonClient()

    async def close(self) -> None:
        await self.client.close()

    async def get_library_schedule(self, venue: str = "", date: str = "") -> dict[str, Any]:
        """抓取並解析屏大圖書館場地預約表格（https://library.nptu.edu.tw/schedule/main.asp）。"""
        clean_venue = str(venue or "").strip()
        clean_date = normalize_schedule_date(date)
        html = await self.client.fetch_library_schedule_html(venue=clean_venue, date=clean_date)
        parsed = parse_library_schedule_html(html)
        payload = {
            "query": {"venue": clean_venue, "date": clean_date},
            "venues": parsed["venues"],
            "records": parsed["records"],
        }
        self.dumper.dump(
            self.source_name,
            "library_schedule",
            payload,
            params={"venue": clean_venue, "date": clean_date},
        )
        return payload
