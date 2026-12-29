"""HTTP client for the VCF Operations for Networks public API (/api/ni).

Sign-in (KB 313764): POST /api/ni/auth/token {username, password, domain: {domain_type[, value]}} -> {token, expiry}.
Later calls carry "Authorization: <scheme> <token>" (scheme "NetworkInsight" by default).

Read-only: POST is used only where the API reads with a body -- sign-in, /search and /entities/fetch.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

import httpx

from .config import Config

log = logging.getLogger("ni_mcp.client")

# The only POST paths this client calls. Anything else would be a write, and the server never writes.
READ_POSTS = ("/api/ni/auth/token", "/api/ni/search", "/api/ni/entities/fetch", "/api/ni/entities/problems/fetch",
              "/api/ni/entities/names", "/api/ni/search/groupby")


class NiError(RuntimeError):
    """A call failed; `kind` says which (login, get, post) and `status` the HTTP code (0 = no answer)."""

    def __init__(self, kind: str, detail: str, status: int = 0):
        super().__init__(f"{kind}: {detail}")
        self.kind, self.detail, self.status = kind, detail, status


def _why(r: httpx.Response) -> str:
    """NI's own reason for a refused call: {"message": "Search request validation failed.", "details": [{"message":
    "Unknown property 'status' ..."}]}. 159 (12-01) answered HTTP 400 and the reason was dropped, so the fix took three
    hand-run probes; with it the answer says which property. Short, and never the request (no secret is in a reply)."""
    try:
        body = r.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    parts = [str(d.get("message")) for d in body.get("details") or [] if isinstance(d, dict) and d.get("message")]
    text = "; ".join(parts) or str(body.get("message") or "")
    return f" -- {text[:200]}" if text else ""


class NiClient:
    def __init__(self, config: Config, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.config = config
        host = config.host if config.host.startswith("http") else f"https://{config.host}"
        self.base = host.rstrip("/")
        self._http = httpx.AsyncClient(verify=config.tls_verify(), timeout=config.timeout, follow_redirects=True,
                                       transport=transport,
                                       headers={"Accept": "application/json", "User-Agent": "ni-mcp/0.1"})
        self._token: Optional[str] = None
        self._session = 0
        self._lock: Optional[asyncio.Lock] = None

    async def aclose(self) -> None:
        await self._http.aclose()

    async def login(self, stale: Optional[int] = None) -> None:
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            # A call that saw a 401 on session N signs in only if nobody has since.
            if self._token and (stale is None or stale != self._session):
                return
            domain: Dict[str, Any] = {"domain_type": self.config.domain_type}
            if self.config.domain_value:
                domain["value"] = self.config.domain_value
            try:
                r = await self._http.post(f"{self.base}/api/ni/auth/token",
                                          json={"username": self.config.user, "password": self.config.password,
                                                "domain": domain})
            except httpx.HTTPError as e:
                raise NiError("login", f"{type(e).__name__}: {e}") from e
            if r.status_code >= 400:
                raise NiError("login", f"HTTP {r.status_code}", r.status_code)
            try:
                token = r.json().get("token")
            except (ValueError, AttributeError):
                token = None
            if not token:
                raise NiError("login", "no token in the answer")
            self._token = token
            self._session += 1

    async def _call(self, method: str, path: str, params: Optional[Dict[str, Any]] = None,
                    body: Optional[Dict[str, Any]] = None) -> Any:
        if method not in ("GET", "POST") or (method == "POST" and path not in READ_POSTS):
            raise NiError("post", f"{path} is not a read path")      # never write, whatever the caller asks
        if not self._token:
            await self.login()
        for attempt in (1, 2):
            seen = self._session
            headers = {"Authorization": f"{self.config.auth_scheme} {self._token}"}
            try:
                r = await self._http.request(method, f"{self.base}{path}", params=params or None, json=body,
                                             headers=headers)
            except httpx.HTTPError as e:
                raise NiError(method.lower(), f"{path}: {type(e).__name__}: {e}") from e
            if r.status_code == 401 and attempt == 1:
                await self.login(stale=seen)
                continue
            if r.status_code >= 400:
                raise NiError(method.lower(), f"{path}: HTTP {r.status_code}{_why(r)}", r.status_code)
            try:
                return r.json()
            except ValueError as e:
                raise NiError(method.lower(), f"{path}: not JSON") from e
        raise NiError(method.lower(), f"{path}: still 401 after signing in again", 401)

    async def search(self, body: Dict[str, Any]) -> Any:
        return await self._call("POST", "/api/ni/search", body=body)

    async def group_by(self, body: Dict[str, Any]) -> Any:
        """Sums over a search, by a property (API guide "Group By"): the traffic of each VM."""
        return await self._call("POST", "/api/ni/search/groupby", body=body)

    async def fetch(self, ids: list) -> Any:
        return await self._call("POST", "/api/ni/entities/fetch", body={"entity_ids": ids})

    async def fetch_problems(self, ids: list) -> Any:
        # The problem-event bulk read ("Bulk Fetch Problem Events"): 159's /entities/fetch gave the ids only (12-01).
        return await self._call("POST", "/api/ni/entities/problems/fetch", body={"entity_ids": ids})

    async def names(self, ids: list) -> Any:
        """Names of up to 1,000 objects. NamesRequest is {"entities": [{"entity_id", "time"}]} (SDK, names_request.py): sent as "entity_ids",
        like the bulk reads, it never gave a name on 159 (12-24, every object of the problems an id)."""
        return await self._call("POST", "/api/ni/entities/names", body={"entities": ids})

    async def get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        return await self._call("GET", path, params=params)
