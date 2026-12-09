"""依目前資料來源判斷 UI 功能是否可用，用來隱藏該來源做不到的按鈕與指令。

各 Adapter 可宣告 `unsupported_features`（字串集合）；沒有宣告的來源（例如 application）視為全部支援。
目前使用的功能代號：
- "course_browse_all"：不輸入課名／教師就瀏覽全校課表（學期／系所／共選下拉選單與「送出查詢」按鈕）
- "classroom"：教室使用與校園地點查詢（/classroom）
- "library_open_time"：圖書館開館時間
"""
from __future__ import annotations

from NptuRequester import NptuRequester


def supports(requester: NptuRequester, feature: str) -> bool:
    adapter = requester.get_adapter()
    return feature not in getattr(adapter, "unsupported_features", frozenset())
