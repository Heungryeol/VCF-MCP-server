"""HTTP client: VCF Operations (alerts, objects, relationships) and Log Management search.

Sign-in, per specifications/vcf-operations in vmware/vcf-api-specs (9.1):
  1. POST https://<ops>/suite-api/api/auth/token/acquire  {username, password[, authSource]}
     -> {"token": ...}; sent as "Authorization: vRealizeOpsToken <token>".
  2. POST https://<ops>/suite-api/api/auth/token/exchange  {"serviceKeys": ["ops-li"]}
     -> {"jwtToken": ..., "services": [{"key": "ops-li", "address": ..., "port": ...}]}
  3. POST https://<logs>/api/v2/search with "X-JWT-Token: <jwt>"  (QueryRequest -> QueryResponse)

Read-only: the only POSTs are the two sign-in calls, the alert query and the
log search. Ingest, forwarder and agent endpoints of the same API are never
called.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .config import Config

log = logging.getLogger("logs_mcp.client")

# The 9.1 spec marks /api/v2/search deprecated; /api/v2/logs/search is current.
SEARCH_PATHS = ("/api/v2/logs/search", "/api/v2/search")


class LogsError(RuntimeError):
    """A call failed; `kind` says which side (ops-login, exchange, search, ops)."""

    def __init__(self, kind: str, detail: str, status: int = 0):
        super().__init__(f"{kind}: {detail}")
        self.kind, self.detail, self.status = kind, detail, status


class LogsClient:
    def __init__(self, config: Config):
        self.config = config
        self._http = httpx.AsyncClient(verify=config.tls_verify(), timeout=config.timeout,
                                       follow_redirects=True,
                                       headers={"Accept": "application/json",
                                                "User-Agent": "vcf-logs-mcp/0.1"})
        self._ops_token: Optional[str] = None
        self._jwt: Optional[str] = None
        self._service: Dict[str, Any] = {}
        self._search_path: Optional[str] = None
        # One token refresh at a time: logs_correlate counts up to 40 objects at once, and an
        # expiring JWT made every one of them exchange (QA M4, 2026-10-19).
        self._auth_lock: Optional[asyncio.Lock] = None

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------- sign-in
    @property
    def ops_base(self) -> str:
        host = self.config.ops_host
        return host if host.startswith("http") else f"https://{host}"

    @property
    def logs_base(self) -> str:
        cfg = self.config
        host = cfg.logs_host if cfg.logs_host and cfg.logs_host.lower() != "auto" \
            else str(self._service.get("address") or "")
        # The exchange example answers 0.0.0.0 when the service binds every
        # interface; then the log service sits on the Operations node itself.
        if not host or host in ("0.0.0.0", "::"):
            host = cfg.ops_host.split("://")[-1].split("/")[0].split(":")[0]
        if host.startswith("http"):
            return host.rstrip("/") + cfg.logs_api_prefix
        if ":" in host and not host.startswith("["):        # IPv6 literal (addressType IPV6)
            host = f"[{host}]"
        port = cfg.logs_port or int(self._service.get("port") or 0)
        base_path = cfg.logs_api_prefix or str(self._service.get("basePath") or "").rstrip("/")
        return f"{cfg.logs_scheme}://{host}{f':{port}' if port else ''}{base_path}"

    async def _ops_login(self) -> str:
        body = {"username": self.config.ops_user, "password": self.config.ops_password}
        if self.config.ops_auth_source:
            body["authSource"] = self.config.ops_auth_source
        try:
            r = await self._http.post(f"{self.ops_base}/suite-api/api/auth/token/acquire", json=body)
        except httpx.HTTPError as exc:
            raise LogsError("ops-login", f"{type(exc).__name__}: {exc}") from exc
        if r.status_code >= 400:
            raise LogsError("ops-login", f"HTTP {r.status_code}", r.status_code)
        token = (_json(r, "ops-login") or {}).get("token")
        if not token:
            raise LogsError("ops-login", "no token in the answer")
        self._ops_token = token
        return token

    def _ops_headers(self) -> Dict[str, str]:
        return {"Authorization": f"vRealizeOpsToken {self._ops_token}"}

    async def _exchange(self) -> str:
        if not self._ops_token:
            await self._ops_login()
        # Without includeServiceDetails=true the answer carries no address
        # (spec default false), and "auto" fell back to the Operations UI.
        url = f"{self.ops_base}/suite-api/api/auth/token/exchange"
        params = {"includeServiceDetails": "true"}
        try:
            r = await self._http.post(url, params=params, json={"serviceKeys": ["ops-li"]},
                                      headers=self._ops_headers())
            if r.status_code == 401:
                await self._ops_login()
                r = await self._http.post(url, params=params, json={"serviceKeys": ["ops-li"]},
                                          headers=self._ops_headers())
        except httpx.HTTPError as exc:
            raise LogsError("exchange", f"{type(exc).__name__}: {exc}") from exc
        if r.status_code >= 400:
            raise LogsError("exchange", f"HTTP {r.status_code}", r.status_code)
        data = _json(r, "exchange") or {}
        jwt = data.get("jwtToken")
        if not jwt:
            raise LogsError("exchange", "no jwtToken -- is Log Management (ops-li) enabled in VCF Operations?")
        self._jwt = jwt
        for svc in data.get("services") or []:
            if svc.get("key") == "ops-li":
                self._service = svc
        return jwt

    async def _refresh(self, stale: Optional[str]) -> None:
        """A new JWT unless another call already replaced `stale` while this one waited."""
        if self._auth_lock is None:
            self._auth_lock = asyncio.Lock()
        async with self._auth_lock:
            if self._jwt and self._jwt != stale:
                return
            if stale:
                self._ops_token = None
            await self._exchange()

    def search_headers(self) -> Dict[str, str]:
        scheme = self.config.auth_scheme
        return {self.config.auth_header: f"{scheme} {self._jwt}" if scheme else (self._jwt or "")}

    # -------------------------------------------------------------- search
    async def search(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """One QueryRequest; refreshes the JWT once on 401/403."""
        if not self._jwt:
            await self._refresh(None)
        paths = [self._search_path] if self._search_path else list(SEARCH_PATHS)
        attempt = 0
        while paths:
            attempt += 1
            path = paths[0]
            used = self._jwt
            try:
                r = await self._http.post(self.logs_base + path, json=body, headers=self.search_headers())
            except httpx.HTTPError as exc:
                raise LogsError("search", f"{type(exc).__name__}: {exc} ({self.logs_base})") from exc
            # 9.1.1 on 443 answers 403 "This API endpoint is not available on
            # this port." to /api/v2/logs/search and serves /api/v2/search
            # (first lab, 2026-10-15); 9543 serves both. Try the next path
            # before spending a token refresh on a refusal that is not about
            # the token.
            if r.status_code in (403, 404) and len(paths) > 1:
                paths.pop(0)
                continue
            if r.status_code in (401, 403) and attempt <= 2:
                await self._refresh(used)
                continue
            self._search_path = path
            if r.status_code >= 400:
                detail = ""
                try:
                    err = r.json() or {}
                    detail = f"{err.get('errorCode', '')} {err.get('errorMessage', '')}".strip()
                except ValueError:
                    detail = r.text[:200]
                # Say where: a 403 from the Operations UI and one from the log
                # service read the same otherwise (first lab run, 2026-10-15).
                raise LogsError("search", f"HTTP {r.status_code} {detail} at {self.logs_base}{path}"
                                          .replace("  ", " "), r.status_code)
            data = _json(r, "search") or {}
            if data.get("timedOut") or data.get("failureReason"):
                raise LogsError("search", f"{data.get('failureReason') or 'TIMEOUT'}: "
                                          f"{data.get('failureMessage') or 'the search timed out'}")
            return data
        raise LogsError("search", "unauthorised after a fresh token")

    # ------------------------------------------------------ VCF Operations
    async def ops(self, method: str, path: str, *, params=None, json=None) -> Any:
        """A read against /suite-api/api (GET, or the alert query POST)."""
        if not self._ops_token:
            await self._ops_login()
        url = f"{self.ops_base}/suite-api/api{path}"
        for attempt in (1, 2):
            try:
                r = await self._http.request(method, url, params=params, json=json,
                                             headers=self._ops_headers())
            except httpx.HTTPError as exc:
                raise LogsError("ops", f"{type(exc).__name__}: {exc}") from exc
            if r.status_code == 401 and attempt == 1:
                await self._ops_login()
                continue
            if r.status_code >= 400:
                raise LogsError("ops", f"HTTP {r.status_code} {path}", r.status_code)
            return _json(r, "ops") if r.content else {}
        raise LogsError("ops", "unauthorised after a fresh token")

    async def health(self) -> Dict[str, Any]:
        """For brcm-setup check: Operations login, JWT exchange, one tiny search."""
        info: Dict[str, Any] = {"host": self.config.ops_host, "verify_ssl": bool(self.config.verify_ssl)}
        try:
            await self._ops_login()
            await self._exchange()
            info["logs_endpoint"] = self.logs_base
            info["logs_service"] = self._service_summary()
            out = await self.search({"query": {"match_all": {}}, "size": 1})
            info["authenticated"] = True
            hits = ((out.get("events") or {}).get("hits") or [])
            info["sample_fields"] = sorted({f.get("internalName") or f.get("displayName")
                                            for h in hits for f in (h.get("msgContent") or {}).get("fields") or []
                                            if isinstance(f, dict)} - {None})
        except LogsError as exc:
            info["authenticated"] = False
            info["error"] = str(exc)
            if self._jwt:
                info["logs_endpoint"] = self.logs_base
                info["logs_service"] = self._service_summary()
        return info

    def _service_summary(self) -> Any:
        """The exchange's "ops-li" entry as brcm-setup check prints it."""
        return {k: self._service.get(k) for k in ("key", "address", "port", "addressType", "basePath", "version")
                if self._service.get(k) not in (None, "")} or "none in the exchange answer"


def _json(r: httpx.Response, kind: str) -> Any:
    """The JSON body, or a LogsError: an HTML page (a UI at the wrong port) must
    read as "wrong endpoint", not escape the tool as a decode error."""
    try:
        return r.json()
    except ValueError as exc:
        raise LogsError(kind, f"not JSON from {r.request.url} (HTTP {r.status_code}) -- wrong "
                              "address or port? set LOGS_HOST/LOGS_PORT") from exc


def hit_parts(hit: Dict[str, Any], host_names: Tuple[str, ...]) -> Tuple[int, str, str]:
    """(log time ms, host, text) from one LogMessage."""
    msg = hit.get("msgContent") or hit
    text = str(msg.get("originalText") or "")
    host = ""
    for f in msg.get("fields") or []:
        if not isinstance(f, dict):
            continue
        name = str(f.get("internalName") or f.get("displayName") or "").lower()
        if name in host_names:
            host = str(f.get("value") or "")
            if host:
                break
    if not host:
        host = str(msg.get("incomingAddress") or "")
    when = int(msg.get("logTimestamp") or msg.get("ingestTimestamp") or 0)
    return when, host, text


# Fields of a vCenter event that say what changed and who did it (Logs' vSphere integration; 159,
# 10-23: "esx08.rainbow.lab vcenter-server: Task: Update virtual NIC" carries vc_username =
# VSPHERE.LOCAL\Administrator, vc_task_event_task_name = UpdateVirtualNic). An allowlist: the
# other fields are not read into answers.
AUDIT_FIELDS = ("vc_username", "vc_task_event_task_name", "vc_task_event_task_desc_id", "vc_event_obj_name")


def hit_fields(hit: Dict[str, Any], names: Tuple[str, ...] = AUDIT_FIELDS) -> Dict[str, str]:
    """The allowlisted fields a LogMessage carries, with a value, in `names` order."""
    msg = hit.get("msgContent") or hit
    got: Dict[str, str] = {}
    wanted = {n.lower(): n for n in names}
    for f in msg.get("fields") or []:
        if not isinstance(f, dict):
            continue
        value = str(f.get("value") or "").strip()
        # Either name, in any case: a build may show only the display name (QA L3).
        for key in (f.get("internalName"), f.get("displayName")):
            name = wanted.get(str(key or "").lower())
            if name and value and name not in got:
                got[name] = value
                break
    return {n: got[n] for n in names if n in got}


def ops_records(data: Any, key: str) -> List[Dict[str, Any]]:
    if isinstance(data, dict):
        rows = data.get(key)
        if isinstance(rows, list):
            return [r for r in rows if isinstance(r, dict)]
    return []
