"""HTTP client for the Avi Controller REST API.

Sign-in (Avi API guide, "Authentication"): POST /login {username, password} sets the `sessionid` and
`csrftoken` cookies and answers with the controller's version. Every later call carries the session
cookie plus `X-Avi-Version` (the answer's shape) and `X-Avi-Tenant`.

Read-only: the only POST is the sign-in. The CSRF token is never sent because nothing here writes.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

import httpx

from .config import Config

log = logging.getLogger("avi_mcp.client")


class AviError(RuntimeError):
    """A call failed; `kind` says which (login, get) and `status` the HTTP code (0 = no answer)."""

    def __init__(self, kind: str, detail: str, status: int = 0):
        super().__init__(f"{kind}: {detail}")
        self.kind, self.detail, self.status = kind, detail, status


def version_of(login_answer: Any) -> str:
    """The controller version from the login answer: {"version": {"Version": "31.1.1", ...}}."""
    if isinstance(login_answer, dict):
        v = login_answer.get("version")
        if isinstance(v, dict):
            return str(v.get("Version") or v.get("version") or "").strip()
        if isinstance(v, str):
            return v.strip()
    return ""


class AviClient:
    def __init__(self, config: Config, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.config = config
        host = config.host if config.host.startswith("http") else f"https://{config.host}"
        self.base = host.rstrip("/")
        self._http = httpx.AsyncClient(verify=config.tls_verify(), timeout=config.timeout,
                                       follow_redirects=True, transport=transport,
                                       headers={"Accept": "application/json", "User-Agent": "avi-mcp/0.1"})
        self.version = config.api_version
        self._signed_in = False
        # One sign-in at a time: an expired session must not make every concurrent call log in. `_session`
        # counts sign-ins; a call that saw a 401 on session N signs in only if nobody has since (#878 review P3).
        self._lock: Optional[asyncio.Lock] = None
        self._session = 0

    @property
    def signed_in(self) -> bool:
        return self._signed_in

    async def aclose(self) -> None:
        await self._http.aclose()

    async def login(self, force: bool = False, stale: Optional[int] = None) -> str:
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if not force and self._signed_in and (stale is None or stale != self._session):
                return self.version
            try:
                r = await self._http.post(f"{self.base}/login",
                                          json={"username": self.config.user, "password": self.config.password})
            except httpx.HTTPError as e:
                raise AviError("login", f"{type(e).__name__}: {e}") from e
            if r.status_code >= 400:
                raise AviError("login", f"HTTP {r.status_code}", r.status_code)
            try:
                found = version_of(r.json())
            except ValueError:
                found = ""
            if not self.config.api_version and found:
                self.version = found
            self._signed_in = True
            self._session += 1
            return found

    def _headers(self, tenant: Optional[str] = None) -> Dict[str, str]:
        h = {"X-Avi-Tenant": tenant or self.config.tenant}
        if self.version:
            h["X-Avi-Version"] = self.version
        return h

    async def get(self, path: str, params: Optional[Dict[str, Any]] = None, tenant: Optional[str] = None) -> Any:
        """GET one API path (e.g. "/api/virtualservice-inventory"); signs in again once on 401.

        `tenant` reads as another tenant for this call only ("*" = every tenant the role may see): VRF contexts of
        an organisation live in its own tenant (#1070). Per call, never client state -- calls run concurrently."""
        if not self._signed_in:
            await self.login()
        for attempt in (1, 2):
            seen = self._session
            try:
                r = await self._http.get(f"{self.base}{path}", params=params or {}, headers=self._headers(tenant))
            except httpx.HTTPError as e:
                raise AviError("get", f"{path}: {type(e).__name__}: {e}") from e
            if r.status_code == 401 and attempt == 1:
                await self.login(stale=seen)
                continue
            if r.status_code >= 400:
                raise AviError("get", f"{path}: HTTP {r.status_code}", r.status_code)
            try:
                return r.json()
            except ValueError as e:
                raise AviError("get", f"{path}: not JSON") from e
        raise AviError("get", f"{path}: still 401 after signing in again", 401)
