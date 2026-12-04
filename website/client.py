"""行動屏大 RWD 網站的非同步 HTTP 客戶端：Cookie Session 登入、自動重登與 temp_data 保存。"""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Mapping

import httpx

from core.base_adapter import NPTUAuthError, NPTUError, TempDataDumper
from core.storage import BotStorage
from website.constants import BASE_URL, DEFAULT_TIMEOUT, SESSION_COOKIE, SITE_ORIGIN, USER_AGENT

logger = logging.getLogger(__name__)

_COOKIE_DOMAIN = SITE_ORIGIN.split("://", 1)[1]

# Session 失效的錯誤代碼：未帶 Cookie 時回 unauthenticated；
# 帶著已失效的 Cookie 時，網站會當成新的匿名訪客而回 permission_denied
_SESSION_LOST_ERRORS = {"unauthenticated", "permission_denied"}


@dataclass
class WebClientConfig:
    student_id: str = ""
    password: str = ""
    profile: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "WebClientConfig":
        return cls(
            student_id=(os.getenv("STUDENT_ID") or os.getenv("NPTU_STUDENT_ID") or "").strip().upper(),
            password=(os.getenv("PASSWORD") or os.getenv("NPTU_PASSWORD") or "").strip(),
        )


def _error_of(payload: Any) -> tuple[str, str] | None:
    """網站錯誤格式為 {"error": "...", "error_description": "..."}；非錯誤回傳 None。"""
    if isinstance(payload, dict) and payload.get("error"):
        return str(payload["error"]), str(payload.get("error_description") or payload["error"])
    return None


class NptuWebClient:
    """以 connect.sid Cookie 維持登入狀態；Session 會存入 SQLite，重開 Bot 不必重新登入。"""

    SOURCE_NAME = "website"

    def __init__(self, config: WebClientConfig, storage: BotStorage, dumper: TempDataDumper | None = None):
        self.config = config
        self.storage = storage
        self.dumper = dumper or TempDataDumper()
        self._auth_lock = asyncio.Lock()
        # 每次成功登入加 1；並行請求以此判斷是否已有其他請求完成重新登入
        self._login_generation = 0
        # 個人端點用 _http（帶登入 Cookie）；公開端點用 _public_http（不帶登入 Cookie），
        # 避免網站把公開查詢當成已登入請求（例如館藏詳細資料會因此回傳「解密失敗」）
        self._http = self._new_http()
        self._public_http = self._new_http()
        self._load_saved_auth()

    @staticmethod
    def _new_http() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=BASE_URL,
            timeout=DEFAULT_TIMEOUT,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
                "Origin": SITE_ORIGIN,
                "Referer": f"{SITE_ORIGIN}/",
            },
        )

    async def close(self) -> None:
        await self._http.aclose()
        await self._public_http.aclose()

    # --- Session 保存與還原 ---
    def _session_value(self) -> str:
        for cookie in self._http.cookies.jar:
            if cookie.name == SESSION_COOKIE and cookie.value:
                return cookie.value
        return ""

    def _load_saved_auth(self) -> None:
        if not self.config.student_id:
            return
        saved = self.storage.load_auth(self.SOURCE_NAME, self.config.student_id)
        if not saved:
            return
        if saved.get("access_token"):
            self._http.cookies.set(SESSION_COOKIE, saved["access_token"], domain=_COOKIE_DOMAIN, path="/")
        self.config.profile = saved.get("profile") or {}

    def _save_auth(self) -> None:
        if self.config.student_id:
            self.storage.save_auth(
                self.SOURCE_NAME,
                self.config.student_id,
                self._session_value(),
                "",
                self.config.profile,
            )

    def _require_credentials(self) -> None:
        if not self.config.student_id or not self.config.password:
            raise NPTUAuthError("請先在 .env 設定 STUDENT_ID 與 PASSWORD。")

    # --- 底層請求 ---
    async def _perform(
        self,
        name: str,
        path: str,
        method: str,
        body: Any,
        params: Mapping[str, Any] | None,
        *,
        public: bool = False,
        files: Mapping[str, Any] | None = None,
    ) -> Any:
        http = self._public_http if public else self._http
        try:
            if method == "GET":
                resp = await http.get(path, params=dict(params or {}) or None)
            elif method == "POST" and files is not None:
                # multipart/form-data（請假申請用）；文字欄位以 (None, 值) 傳入 files
                resp = await http.post(path, files=dict(files), params=dict(params or {}) or None)
            elif method == "POST":
                resp = await http.post(path, json=body if body is not None else {}, params=dict(params or {}) or None)
            else:
                raise NPTUError(f"不支援的 HTTP 方法：{method}")
        except httpx.HTTPError as exc:
            raise NPTUError(f"無法連線至行動屏大網站（{name}）：{exc.__class__.__name__}") from exc
        try:
            return resp.json()
        except ValueError as exc:
            raise NPTUError(f"網站端點 {name} 未回傳 JSON（HTTP {resp.status_code}）") from exc

    # --- 登入 / 登出 ---
    async def login(self, force: bool = False) -> dict[str, Any]:
        self._require_credentials()
        async with self._auth_lock:
            if not force and self._session_value() and self.config.profile:
                return {"profile": self.config.profile, "logged_in": True}
            await self._do_login()
            return {"profile": self.config.profile, "logged_in": True}

    async def _do_login(self) -> None:
        """呼叫前須持有 _auth_lock。"""
        result = await self._perform(
            "auth_login",
            "/auth/login",
            "POST",
            {"login_id": self.config.student_id, "secret": {"password": self.config.password}},
            None,
        )
        err = _error_of(result)
        if err and err[0] != "already_logged_in":
            raise NPTUAuthError(f"行動屏大網站登入失敗：{err[1]}")
        # encryptedPwd 只有圖書館個人功能會用到，不保存也不寫入 temp_data
        self.dumper.dump(self.SOURCE_NAME, "auth_login", {"message": result.get("message") if isinstance(result, dict) else ""})

        info = await self._perform("user_info", "/user/info", "POST", {}, None)
        err = _error_of(info)
        if err or not isinstance(info, dict):
            raise NPTUAuthError(f"登入後無法取得個人資料：{err[1] if err else '格式錯誤'}")
        self.dumper.dump(self.SOURCE_NAME, "user_info", info)
        self.config.profile = {
            "std_CNAME": str(info.get("name") or ""),
            "std_ID": str(info.get("STUDENT_ID") or self.config.student_id),
            "now_TXT": str(info.get("NOW_M_TXT") or ""),
            "isStudent": bool(info.get("isStudent")),
        }
        self._login_generation += 1
        self._save_auth()
        logger.info("NPTU website login succeeded for %s", self.config.student_id)

    async def _relogin_if_stale(self, generation_seen: int) -> None:
        """多個並行請求同時發現 Session 失效時，只讓第一個重新登入。

        不能用 Cookie 值判斷：網站回 permission_denied 時會同時發一個新的匿名 Cookie。
        """
        async with self._auth_lock:
            if self._login_generation != generation_seen:
                return
            self._http.cookies.clear()
            await self._do_login()

    async def logout(self) -> None:
        async with self._auth_lock:
            if self._session_value():
                try:
                    await self._perform("auth_logout", "/auth/logout", "POST", {}, None)
                except NPTUError as exc:
                    logger.warning("網站登出請求失敗（仍會清除本機登入狀態）：%s", exc)
            self._http.cookies.clear()
            self.config.profile = {}
            if self.config.student_id:
                self.storage.clear_auth(self.SOURCE_NAME, self.config.student_id)

    # --- 對外請求介面 ---
    async def request(
        self,
        name: str,
        path: str,
        *,
        method: str = "POST",
        body: Any = None,
        params: Mapping[str, Any] | None = None,
        auth: bool = True,
        dump_params: Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        raise_errors: bool = True,
    ) -> Any:
        """auth=False 的公開端點不會觸發登入。

        網站回傳錯誤時預設拋出 NPTUError / NPTUAuthError；raise_errors=False 時改為原樣回傳錯誤 payload
        （請假申請／撤銷需要把網站的錯誤說明顯示給使用者）。Session 失效仍會先自動重新登入一次。
        """
        method = method.upper()
        if auth:
            self._require_credentials()
            if not self._session_value() or not self.config.profile:
                await self.login()

        generation_seen = self._login_generation
        payload = await self._perform(name, path, method, body, params, public=not auth, files=files)
        err = _error_of(payload)
        if auth and err and err[0] in _SESSION_LOST_ERRORS:
            await self._relogin_if_stale(generation_seen)
            payload = await self._perform(name, path, method, body, params, files=files)
            err = _error_of(payload)

        log_params = dump_params if dump_params is not None else (body if isinstance(body, Mapping) else params)
        self.dumper.dump(self.SOURCE_NAME, name, payload, params=log_params)

        if err and raise_errors:
            if err[0] == "unauthenticated":
                raise NPTUAuthError(f"行動屏大網站登入狀態失效：{err[1]}")
            raise NPTUError(f"行動屏大網站回傳錯誤（{name}）：{err[1]}")
        return payload
