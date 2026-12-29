"""Authenticated HTTP client for the NSX REST API.

NSX offers two ways in and they are not interchangeable in the field:

  - basic    : the service account's credentials ride on every request. This
               is the default and needs no login call at all.
  - session  : POST /api/session/create returns a JSESSIONID cookie and an
               X-XSRF-TOKEN header, and both must be echoed back. Hardened
               deployments switch basic auth off, and then this is the only
               way in.

`NSX_AUTH_MODE` picks between them. Everything else in this module -- response
shaping, size fitting, redaction -- is the same code the vCenter server runs.

Private AI Services can pass a remote MCP server only STATIC headers, so there
is no way to carry a per-user credential in. The server holds one service
account instead, and every caller shares it -- which is exactly why that
account must be read-only unless someone deliberately widened it.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from urllib.parse import quote, quote_plus

import httpx

from .config import Config
from .invoker import PreparedRequest

log = logging.getLogger("nsx_mcp.client")

# NSX session auth. The cookie carries the session; the token defeats CSRF and
# is required on every write when session auth is in use.
SESSION_CREATE = "/api/session/create"
SESSION_DESTROY = "/api/session/destroy"
XSRF_HEADER = "X-XSRF-TOKEN"
# license_key: GET /api/v1/licenses through nsx_invoke_api / nsx_raw_request
# (non-lean mode) gave the key whole (QA on #52 L5).
REDACT_KEYS = {"password", "secret", "token", "session_id", "credentials",
               "key", "private_key", "passphrase", "license_key"}
# vCenter wraps a session id as {"value": "<token>"}; a bare 'value' key is too
# common to blanket-redact, so it is only masked when it is the sole key.
SOLE_VALUE_KEY = "value"


def redact(value: Any, _depth: int = 0) -> Any:
    """Strip anything that looks like a credential before it reaches a log/LLM.

    Args:
        value: Any decoded JSON value. Dicts are rebuilt key by key, lists are
            rebuilt element by element, and every other type is returned as-is.
        _depth: Internal recursion counter. Beyond depth 6 the value is handed
            back untouched, so a deeply nested payload cannot recurse forever.

    Returns:
        A value of the same shape, with any key in REDACT_KEYS and any lone
        long "value" key replaced by the literal "***REDACTED***". Lists are
        also capped at their first 200 elements.
    """
    if _depth > 6:
        return value
    if isinstance(value, dict):
        if set(value) == {SOLE_VALUE_KEY} and isinstance(value[SOLE_VALUE_KEY], str) \
                and len(value[SOLE_VALUE_KEY]) >= 24:
            return {SOLE_VALUE_KEY: "***REDACTED***"}
        return {
            k: ("***REDACTED***" if k.lower() in REDACT_KEYS else redact(v, _depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v, _depth + 1) for v in value[:200]]
    return value


# What a failure answer may carry of a backend's or an exception's text (#764 K-57, review R805-3). The text went into
# `detail`, health() and the server-info answer as it was: the login failure quoted the first 200 characters of the response
# body, and a body or a client library that repeats the request (the URL with its userinfo, the sign-in name, a header)
# would hand the account to the model. The gateway takes the account out of a copy's error text (fleet.scrubbed, re-QA
# 605-59); a product answering on its own had nothing. Its rules, and the forms review R805-3 found it missing:
#   - the password only when it is 8 characters or longer -- a four-character "1234" took host names and build numbers
#     with it. A STATED LIMIT: a shorter password is not hidden here. Also in the forms a client library or a body writes
#     it in: URL-encoded, JSON-escaped (\" \\ \uXXXX), HTML-entity-escaped (&amp; &lt; &quot; &#x27; &#39;), and -- when it
#     holds a digit or a symbol -- in any letter case (#764 K-64; a password of letters only is matched as written, since
#     its lower-cased form can be an ordinary word of the message).
#   - the user only as a whole sign-in name with its domain ("svc@vsphere.local", "VSPHERE\\svc" -- "admin" is an ordinary
#     word), in either spelling of the pair, in any letter case, and URL-encoded (%40, %5C). A STATED LIMIT: a bare user
#     name without a domain is not hidden.
#   - a URL's userinfo, an Authorization header's Basic/Bearer value and a vmware-api-session-id value, whoever they belong to.
# This function has a twin in the other product's client (vcenter_mcp.vc_client / nsx_mcp.api_client): no import crosses
# the packages, so a change here is made there too.
DETAIL_CHARS = 300
# Up to the LAST "@" before the path: an unencoded sign-in name has one of its own ("https://svc@vsphere.local:pw@vc/").
# Not across a quote, a comma, a semicolon, "?", "&", "#" or a bracket (#764 K-64, review R805b-3): with no path and no
# blank after the host, "[^/\s]*@" ran on to an "@" later in the text and took the host and what followed with it --
# {"url":"https://vc.lab","mail":"a@b.com"} became https://****@b.com, and "https://vc.lab:443;Contact=admin@corp.com"
# and "https://vc.lab?next=x&mail=ops@corp.com" lost the host.
_URL_USERINFO = re.compile(r"(?<=://)[^/\s\"',;?&#<>{}\[\]]*@")
# A password with one of those characters in it, written unencoded ("https://root:p#ssw0rd99@esx01/sdk"): the rule above
# alone left the whole userinfo in the text (review R810-4; main masked it). It is a userinfo when a name of legal
# characters and a ":" come first -- which no host, query or JSON string after "://" gives, but "host:port", so digits
# up to a delimiter are not a password -- and the password runs to the first "@". A STATED LIMIT: a password holding both
# an "@" and one of those characters is masked up to that "@" only, and a numeric one before a delimiter is read as a port;
# the configured password is taken out before either rule.
_URL_USERINFO_LOOSE = re.compile(r"(?<=://)[^/\s:\"',;?&#<>{}\[\]]*:(?!\d{1,5}(?:[/;,?&#\"']|$))[^/\s\"<>{}\[\]@]*@"
                                 r"(?:[^/\s\"',;?&#<>{}\[\]@]*@)*")
_AUTH_HEADER = re.compile(r"(authorization[\"']?\s*[:=]\s*[\"']?(?:basic|bearer)\s+)[A-Za-z0-9._~+/=-]+", re.I)
_SESSION_HEADER = re.compile(r"(vmware-api-session-id[\"']?\s*[:=]\s*[\"']?)[^\s\"',;}\])]+", re.I)
PASSWORD_MIN = 8


def _sign_in_names(user: str) -> List[str]:
    """The spellings of one sign-in name: as configured, the other form of the pair ("svc@vsphere.local" <->
    "vsphere.local\\svc", and the short "VSPHERE\\svc"), each also URL-encoded. Empty for a bare name."""
    user = (user or "").strip()
    if len(user) < PASSWORD_MIN or not ("@" in user or "\\" in user):
        return []
    if "@" in user:
        name, _, domain = user.rpartition("@")
    else:
        domain, _, name = user.partition("\\")
    if not name or not domain:
        return []
    plain = [user, f"{name}@{domain}", f"{domain}\\{name}", f"{domain.split('.')[0]}\\{name}"]
    out: List[str] = []
    for form in plain:
        # A repr() or a JSON body writes the backslash twice.
        for spelled in (form, form.replace("\\", "\\\\"), quote(form, safe=""), quote(form, safe="!$&'()*+,;=")):
            if spelled not in out:
                out.append(spelled)
    return out


def scrub_text(text: Any, user: str = "", password: str = "", limit: int = DETAIL_CHARS) -> str:
    """`text` without the account it was read with and no longer than `limit` (0: not clipped) -- what an error answer may say."""
    out = str(text if text is not None else "")
    password = password if password and len(password.strip()) >= PASSWORD_MIN else ""
    if password:
        forms = (password, quote(password, safe=""), quote_plus(password), quote(password, safe="!$&'()*+,;="),
                 json.dumps(password)[1:-1], json.dumps(password, ensure_ascii=False)[1:-1],
                 html.escape(password), html.escape(password, quote=False), html.escape(password).replace("&#x27;", "&#39;"))
        # The longest first: an escaped form holds more characters than the password it spells.
        loose = re.I if re.search(r"[^A-Za-z\s]", password) else 0
        for secret in sorted(dict.fromkeys(forms), key=len, reverse=True):
            out = re.sub(re.escape(secret), "****", out, flags=loose)
    # After the password: one with "#", "?" or "&" in it, written unencoded in a URL, would end the userinfo early (K-64).
    out = _URL_USERINFO.sub("****@", _URL_USERINFO_LOOSE.sub("****@", out))
    out = _AUTH_HEADER.sub(r"\1****", out)
    out = _SESSION_HEADER.sub(r"\1****", out)
    for form in _sign_in_names(user):
        out = re.sub(r"(?<![\w.@-])" + re.escape(form) + r"(?![\w@-])", "****", out, flags=re.I)
    return out if not limit or len(out) <= limit else out[:limit].rstrip() + " …"


def failure_text(exc: BaseException, user: str = "", password: str = "") -> str:
    """"ConnectError: …" for a `detail`: the exception's kind and its text, scrubbed and clipped (scrub_text)."""
    return scrub_text(f"{type(exc).__name__}: {exc}", user, password)


def scrub_values(value: Any, user: str = "", password: str = "", _depth: int = 0) -> Any:
    """Every string of a decoded error body scrubbed (not clipped), the structure kept: what a non-2xx answer passes
    on as `data`. redact() masks by key; an error message is free text under any key."""
    if isinstance(value, str):
        return scrub_text(value, user, password, limit=0)
    if _depth > 12:
        return value
    if isinstance(value, dict):
        return {k: scrub_values(v, user, password, _depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub_values(v, user, password, _depth + 1) for v in value]
    return value


class ApiClient:
    """One shared, authenticated httpx session against the NSX REST API.

    The platform passes only static headers, so the server holds a single
    service account: every MCP caller shares this client and the session token
    it caches. The lock keeps concurrent callers from logging in several times
    over.
    """

    def __init__(self, config: Config) -> None:
        """Build the HTTP client. No network call is made here.

        Args:
            config: Resolved server configuration. It supplies the base URL and
                the service-account credentials used by `_login`,
                `config.nsx_timeout` as the per-request timeout, and
                `config.tls_verify()` as httpx's `verify` (True, False, or the
                path to a CA bundle).
        """
        self.config = config
        # Session headers (cookie + CSRF token) once a session is open; None
        # in basic mode, where there is nothing to cache.
        self._token: Optional[Dict[str, str]] = None
        self._lock = asyncio.Lock()
        verify: Any = config.tls_verify()
        self._http = httpx.AsyncClient(
            verify=verify,
            timeout=config.nsx_timeout,
            follow_redirects=True,
            headers={"Accept": "application/json",
                     "User-Agent": "nsx-mcp/0.1"},
        )

    async def aclose(self) -> None:
        """Close the underlying httpx client and its connection pool."""
        await self._http.aclose()

    # ------------------------------------------------------------------ auth
    async def _login(self) -> Dict[str, str]:
        """Open an NSX session and return the headers that carry it.

        NSX's session endpoint is form-encoded, not JSON -- posting JSON here
        answers 403 with an empty body, which reads like a permission problem
        and is not one. The session id comes back as a cookie and the CSRF
        token as a response header; both have to be echoed on every later
        request or writes are refused.

        Returns:
            The headers to merge into each request. Empty in basic mode, where
            there is no session to open.

        Raises:
            RuntimeError: When the session endpoint refuses the credentials or
                answers without the pieces a session needs.
        """
        cfg = self.config
        if cfg.auth_mode != "session":
            return {}
        url = f"{cfg.base_url}{SESSION_CREATE}"
        try:
            response = await self._http.post(
                url,
                data={"j_username": cfg.nsx_user, "j_password": cfg.nsx_password},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        except httpx.HTTPError as exc:
            raise RuntimeError(scrub_text(
                f"login failed for {cfg.nsx_host} -- {type(exc).__name__}: {exc}", cfg.nsx_user, cfg.nsx_password))
        if response.status_code not in (200, 201):
            # The code only (#764 K-57, as vCenter's login): the first 200 characters of the body went into every
            # answer that says why the login failed, and a body may repeat the account it refused.
            raise RuntimeError(
                f"login failed for {cfg.nsx_host} -- HTTP {response.status_code}")
        cookie = response.cookies.get("JSESSIONID")
        xsrf = response.headers.get(XSRF_HEADER) or response.headers.get(
            XSRF_HEADER.lower())
        if not cookie:
            raise RuntimeError(
                f"login to {cfg.nsx_host} returned no JSESSIONID; the manager "
                f"may be behind a proxy that strips cookies")
        log.info("authenticated to %s via %s", cfg.nsx_host, SESSION_CREATE)
        headers = {"Cookie": f"JSESSIONID={cookie}"}
        if xsrf:
            headers[XSRF_HEADER] = xsrf
        return headers

    async def token(self, force: bool = False) -> Dict[str, str]:
        """The session headers, opening a session when there is none.

        Args:
            force: Drop the cached session first. `send` passes this on its
                second attempt so an expired session is replaced, not reused.

        Returns:
            Headers to merge into the request; empty in basic mode.

        Raises:
            RuntimeError: Propagated from `_login`.
        """
        if self.config.auth_mode != "session":
            return {}
        async with self._lock:
            if force:
                self._token = None
            if self._token is None:
                self._token = await self._login()
            return self._token

    async def logout(self) -> None:
        """Best-effort close of the NSX session, then forget it here.

        Transport errors are swallowed: the local session is dropped either
        way, so a failed logout cannot break shutdown.
        """
        if not self._token:
            return
        try:
            await self._http.post(
                f"{self.config.base_url}{SESSION_DESTROY}",
                headers=dict(self._token),
            )
        except httpx.HTTPError:
            pass
        self._token = None

    # --------------------------------------------------------------- request
    async def send(self, prepared: PreparedRequest) -> Tuple[int, Any, Dict[str, str]]:
        """Execute a PreparedRequest, refreshing the session once on 401/403.

        Args:
            prepared: The request as built by `invoker.build_request`. Method,
                url, query, body and headers are used as given; the session
                headers (or basic credentials) are added here, and a JSON
                Content-Type is defaulted in whenever there is a body.

        Returns:
            A (status_code, payload, headers) tuple. `payload` is decoded JSON
            when the response says json and parses, the raw text otherwise.

        Raises:
            RuntimeError: From `token()` when re-authentication fails.
            httpx.HTTPError: Propagated from the underlying transport.
        """
        cfg = self.config
        basic = (cfg.nsx_user, cfg.nsx_password) if cfg.auth_mode != "session" else None
        for attempt in (1, 2):
            headers = dict(prepared.headers)
            headers.update(await self.token(force=(attempt == 2)))
            if prepared.body is not None:
                headers.setdefault("Content-Type", "application/json")

            response = await self._http.request(
                prepared.method,
                prepared.url,
                params=prepared.query or None,
                json=prepared.body if prepared.body is not None else None,
                headers=headers,
                auth=basic,
            )
            # NSX answers an expired session with 403 as often as 401, and the
            # body reads like a permission error either way. Retrying once
            # costs a round trip; not retrying costs the user their answer.
            if response.status_code in (401, 403) and attempt == 1 \
                    and cfg.auth_mode == "session":
                log.info("session rejected, re-authenticating")
                continue

            content_type = response.headers.get("content-type", "")
            if "json" in content_type:
                try:
                    payload: Any = response.json()
                except ValueError:
                    payload = response.text
            else:
                payload = response.text
            return response.status_code, payload, dict(response.headers)
        raise RuntimeError("unreachable")

    async def health(self) -> Dict[str, Any]:
        """Probe configuration, authentication, and one cheap read call.

        Returns:
            A dict that always carries "host", "verify_ssl" and
            "authenticated". If authentication failed it also carries "error"
            and nothing further is attempted. Otherwise it adds
            "appliance_version_status" and, on HTTP 200, the redacted
            "appliance" payload -- or "appliance_version_error" when that probe
            raised.
        """
        info: Dict[str, Any] = {"host": self.config.nsx_host,
                                "auth_mode": self.config.auth_mode,
                                "verify_ssl": bool(self.config.nsx_ca_bundle
                                                   or self.config.nsx_verify_ssl)}
        try:
            await self.token()
            info["authenticated"] = True
        except Exception as exc:  # noqa: BLE001 - surfaced to the caller as text
            info["authenticated"] = False
            info["error"] = scrub_text(exc, self.config.nsx_user, self.config.nsx_password)
            return info
        try:
            # The node version endpoint is the cheapest read that still proves
            # the credentials work: it needs no inventory and no policy role.
            status, payload, _ = await self.send(
                PreparedRequest(method="GET",
                                url=f"{self.config.base_url}/api/v1/node/version")
            )
            info["node_version_status"] = status
            if status == 200:
                info["node"] = redact(payload)
            # In basic mode nothing above ever authenticates, so a 401 here is
            # the first sign the credentials are wrong. Say so plainly.
            if status in (401, 403):
                info["authenticated"] = False
                info["error"] = f"HTTP {status} from /api/v1/node/version"
        except Exception as exc:  # noqa: BLE001
            info["node_version_error"] = scrub_text(exc, self.config.nsx_user, self.config.nsx_password)
        return info


def project(payload: Any, select: Any) -> Any:
    """Keep only the named fields. `select` is a comma-separated string.

    Fails OPEN. A model that guesses a field name -- `capacity_in_bytes` when
    vCenter calls it `capacity` -- used to get rows of `{}` back, conclude the
    tool was broken, and burn its remaining turns re-reading the schema. An
    empty projection is far more likely to be a wrong guess than a real intent,
    so when nothing matches, return the data untouched and let the caller say
    which names actually exist.

    Args:
        payload: A list of records, or a single record. Non-dict elements are
            passed through untouched.
        select: Field names, either as a comma-separated string or as any
            iterable of names. Empty or None means "keep everything".

    Returns:
        The shape that came in -- a list for a list, one record for a record --
        carrying only the named fields. The payload is returned unchanged when
        `select` is empty, or when none of the names appear anywhere in the
        data; and an individual record that has none of the names is returned
        whole rather than as an empty dict.
    """
    if isinstance(select, str):
        fields = [f.strip() for f in select.split(",") if f.strip()]
    else:
        fields = [str(f) for f in (select or [])]
    if not fields:
        return payload

    def keys_of(item: Any) -> set:
        """The keys of one record, or an empty set when it is not a dict."""
        return set(item) if isinstance(item, dict) else set()

    present = set()
    for item in (payload if isinstance(payload, list) else [payload]):
        present |= keys_of(item)
    if present and not (present & set(fields)):
        return payload

    def pick(item: Any) -> Any:
        """Keep the selected fields of one record, never returning an empty."""
        if not isinstance(item, dict):
            return item
        kept = {k: item[k] for k in fields if k in item}
        # Never hand back an empty record: it reads as "no data" rather than
        # "you asked for fields this record does not have".
        return kept or item

    if isinstance(payload, list):
        return [pick(item) for item in payload]
    return pick(payload)


def unmatched_fields(payload: Any, select: Any) -> List[str]:
    """Which requested field names appear nowhere in the data.

    Args:
        payload: A list of records, or a single record; only dict entries
            contribute key names.
        select: Field names, as a comma-separated string or an iterable.

    Returns:
        The requested names that match no key anywhere in `payload`, in the
        order they were asked for. Empty when `select` is empty or every name
        was found. Use it to tell the caller why a projection did nothing.
    """
    if isinstance(select, str):
        fields = [f.strip() for f in select.split(",") if f.strip()]
    else:
        fields = [str(f) for f in (select or [])]
    if not fields:
        return []
    present = set()
    for item in (payload if isinstance(payload, list) else [payload]):
        if isinstance(item, dict):
            present |= set(item)
    return [f for f in fields if f not in present]


MAX_COMPACT_COLUMNS = 25


def drop_empty_columns(payload: Any) -> Any:
    """Drop columns that are empty in every row of a list response.

    모든 행에서 비어 있는 열은 뺀다.

    스냅샷 목록의 description 처럼, 이 환경에서는 한 번도 채워지지 않는 열이
    있다. 그런 열은 응답 크기를 늘리고, 모델이 표를 그릴 때 칸을 하나 더
    쓰게 만든다. 실제로 답변 표가 그리다 말고 끊긴 적이 있다.

    사용자가 그 열을 콕 집어 물었을 때는 부르지 않는다. "비어 있다" 는 것도
    답이고, 열이 통째로 사라지면 그 말을 할 수 없다.

    Args:
        payload: Expected to be a non-empty list of dicts. Anything else -- a
            non-list, an empty list, or a list holding a non-dict -- is
            returned unchanged.

    Returns:
        A new list of rows with the all-empty columns removed, and any row that
        ended up empty dropped. The original payload is returned when no column
        qualifies. 0 and False count as values; only None, empty strings and
        empty containers count as empty.
    """
    if not isinstance(payload, list) or not payload:
        return payload
    if not all(isinstance(item, dict) for item in payload):
        return payload
    def is_empty(value: Any) -> bool:
        """True for None and empty strings/containers, but not for 0/False."""
        # 0 과 False 는 값이다. 빈 문자열, None, 빈 컨테이너만 빈 것으로 본다.
        return value is None or (isinstance(value, (str, list, dict, tuple))
                                 and len(value) == 0)

    columns = {k for item in payload for k in item}
    drop = {c for c in columns
            if all(is_empty(item.get(c)) for item in payload)}
    if not drop:
        return payload
    trimmed = [{k: v for k, v in item.items() if k not in drop}
               for item in payload]
    return [item for item in trimmed if item]


def compact_rows(payload: Any, min_items: int = 3) -> Any:
    """Re-encode a list of flat records as columns + rows.

    A list response repeats every key on every element -- an NSX segment
    carries a dozen path fields per row. At a 2,000-char
    tool-result budget that repetition is most of the payload -- dropping it
    roughly doubles how many records fit. Only applied when every element is a
    flat dict, so nothing is lost in the transformation.

    Args:
        payload: Expected to be a list of flat dicts.
        min_items: Shortest list worth re-encoding. Below this the payload is
            returned unchanged, because the header costs more than it saves.

    Returns:
        A dict {"_format": "columns+rows", "_note", "columns", "rows"} in which
        each row lists values in `columns` order and a key a record lacks
        becomes None. The payload is returned unchanged when it is not a list,
        is shorter than `min_items`, holds a non-dict element, has any nested
        dict or list value, or would need more than MAX_COMPACT_COLUMNS
        columns.
    """
    if not isinstance(payload, list) or len(payload) < min_items:
        return payload
    if not all(isinstance(item, dict) for item in payload):
        return payload

    columns: List[str] = []
    for item in payload:
        for key in item:
            if key not in columns:
                columns.append(key)
                if len(columns) > MAX_COMPACT_COLUMNS:
                    return payload
        for value in item.values():
            if isinstance(value, (dict, list)):
                return payload   # nested data: leave it readable as-is

    return {
        "_format": "columns+rows",
        "_note": "each row lists values in the order given by 'columns'",
        "columns": columns,
        "rows": [[item.get(column) for column in columns] for item in payload],
    }


def truncate_json(payload: Any, max_chars: int) -> Tuple[Any, bool]:
    """Shrink oversized responses so a `list VMs` call cannot blow the context.

    Args:
        payload: Any JSON-serializable response, already shaped by the earlier
            steps of the pipeline.
        max_chars: Budget for the JSON rendering of the result.

    Returns:
        A (payload, truncated) tuple. When the rendering already fits,
        `truncated` is False and the payload comes back untouched. Otherwise
        `truncated` is True and the payload is: the same columns+rows dict with
        fewer "rows" plus "_truncated"/"_total_items"/"_note"; for a list, a
        dict of "_truncated", "_note", "_total_items" and the kept elements
        under "items"; for a dict, whatever `_shrink_object` returns; and for a
        scalar, a dict of "_truncated", "_note" and a clipped "preview" string.
    """
    rendered = json.dumps(payload, ensure_ascii=False, default=str)
    if len(rendered) <= max_chars:
        return payload, False

    if isinstance(payload, dict) and payload.get("_format") == "columns+rows":
        rows = payload.get("rows") or []
        kept_rows = []
        size = 0
        for row in rows:
            chunk = json.dumps(row, ensure_ascii=False, default=str)
            if size + len(chunk) > max_chars:
                break
            kept_rows.append(row)
            size += len(chunk)
        out = dict(payload)
        out["rows"] = kept_rows
        out["_truncated"] = True
        out["_total_items"] = len(rows)
        out["_note"] = (f"showing {len(kept_rows)} of {len(rows)} rows. Narrow "
                        "the result with query filters from nsx_describe_api, "
                        "or pass select= to keep fewer columns, or tell the user "
                        "the total and show the first few.")
        return out, True

    if isinstance(payload, list):
        kept = []
        size = 0
        for item in payload:
            chunk = json.dumps(item, ensure_ascii=False, default=str)
            if size + len(chunk) > max_chars:
                break
            kept.append(item)
            size += len(chunk)
        return {
            "_truncated": True,
            "_note": (f"showing {len(kept)} of {len(payload)} items. Narrow the "
                      "result with query filters from nsx_describe_api "
                      "(names, clusters, folders, power_states...) rather than "
                      "asking for everything, or tell the user how many there "
                      "are and show the first few."),
            "_total_items": len(payload),
            "items": kept,
        }, True

    if isinstance(payload, dict):
        return _shrink_object(payload, max_chars), True

    return {
        "_truncated": True,
        "_note": f"response was {len(rendered)} chars, truncated to {max_chars}",
        "preview": rendered[:max_chars],
    }, True



# Ordered by how often a question is about the field, not by size.
_FIELD_PRIORITY = (
    "cpu", "memory", "disks", "nics", "identity", "boot", "hardware",
    "guest", "storage", "network", "power", "capacity", "space",
)


def _field_rank(name: str) -> int:
    """Rank a field name by how often questions are about it; lower is better.

    Args:
        name: A field name, matched case-insensitively as a substring against
            _FIELD_PRIORITY.

    Returns:
        The index of the first priority token found in the name, or
        len(_FIELD_PRIORITY) when none matches, so unranked fields shed first.
    """
    lowered = name.lower()
    for index, token in enumerate(_FIELD_PRIORITY):
        if token in lowered:
            return index
    return len(_FIELD_PRIORITY)


def _shrink_object(payload: Dict[str, Any], max_chars: int) -> Dict[str, Any]:
    """Shrink one object by shedding fields, never by becoming prose.

    A single VM's detail is a dict: scalars that identify it (name,
    power_state, memory_size_MiB) plus nested structures that dwarf them
    (disks, nics, cdroms, boot). Rendering the whole thing as a text preview
    left the model with prose where it expected an object -- it retried the
    same read through a different tool, got the same prose, and gave up.

    Scalars are what the question was almost always about, so they go first;
    containers are added while they fit, and whatever is left is named rather
    than silently dropped.

    Args:
        payload: One object that is too large to return whole.
        max_chars: Budget for the JSON rendering of the returned dict, footer
            note included.

    Returns:
        A dict holding the scalar fields first, then as many containers as fit
        in `_field_rank` order. When anything was left out it also carries
        "_truncated": True, "_omitted_fields" naming each dropped field with
        its shape ("disks (array, 3 items)"), and a "_note" pointing the caller
        at select=. Empty containers are dropped silently, since they answer
        nothing.
    """
    def size(value: Any) -> int:
        """Length of one value's JSON rendering, the budget's unit."""
        return len(json.dumps(value, ensure_ascii=False, default=str))

    scalars: Dict[str, Any] = {}
    containers: List[Tuple[str, Any]] = []
    for key, value in payload.items():
        if isinstance(value, (dict, list)):
            # An empty container answers nothing. vCenter returns a dozen of
            # them on every VM (parallel_ports, floppies, nvme_adapters...);
            # keeping them pushed `cpu` into _omitted_fields, which is exactly
            # the field the question was about.
            if not value:
                continue
            containers.append((key, value))
        else:
            scalars[key] = value

    out: Dict[str, Any] = dict(scalars)
    # Even the scalars can overflow on a wide object; keep the first that fit.
    while size(out) > max_chars and len(out) > 1:
        out.pop(next(reversed(list(out))))

    omitted: List[str] = []
    # Size alone is the wrong order to shed in: it is indifferent to whether
    # anyone asks for the field. Fields people actually ask about go first,
    # and only then smallest-first among the rest.
    containers.sort(key=lambda pair: (_field_rank(pair[0]), size(pair[1])))
    for key, value in containers:
        candidate = dict(out)
        candidate[key] = value
        if size(candidate) + 120 <= max_chars:
            out = candidate
        else:
            shape = (f"object, {len(value)} keys" if isinstance(value, dict)
                     else f"array, {len(value)} items")
            omitted.append(f"{key} ({shape})")

    LONG_NOTE = ("Fields listed in _omitted_fields were too large to include. "
                 "Ask for one of them specifically, or use select= to choose "
                 "the fields you need.")

    def finish(kept: Dict[str, Any], dropped: List[str],
               terse: bool = False) -> Dict[str, Any]:
        """Attach the truncation footer; `terse` picks the shorter note."""
        result = dict(kept)
        if dropped or len(kept) < len(payload):
            result["_truncated"] = True
            result["_omitted_fields"] = dropped
            # Even the terse form keeps the one actionable word: without it
            # the model knows fields are missing but not how to ask for them.
            result["_note"] = ("some fields omitted; use select= to pick them"
                               if terse else LONG_NOTE)
        return result

    # The footer has its own cost, so verify the finished object rather than
    # the one before the note was added, and shed the footer's own prose before
    # shedding data the caller asked for.
    result = finish(out, omitted)
    if size(result) > max_chars:
        result = finish(out, omitted, terse=True)

    while size(result) > max_chars:
        droppable = [k for k, v in out.items() if isinstance(v, (dict, list))]
        if droppable:
            largest = max(droppable, key=lambda k: size(out[k]))
            value = out.pop(largest)
            shape = (f"object, {len(value)} keys" if isinstance(value, dict)
                     else f"array, {len(value)} items")
            omitted.append(f"{largest} ({shape})")
        elif len(out) > 1:
            # Only scalars left: keep the earliest, which for a vCenter object
            # is the identity (name, then state), and name what went.
            last = next(reversed(list(out)))
            out.pop(last)
            omitted.append(last)
        elif omitted:
            omitted = omitted[:1] + ["..."] if len(omitted) > 1 else omitted
            candidate = finish(out, omitted, terse=True)
            if size(candidate) >= size(result):
                return candidate
            result = candidate
            continue
        else:
            break
        result = finish(out, omitted, terse=True)
    return result

# vCenter reports bytes and leaves the arithmetic to whoever asked. "Which
# datastores are below 20% free" then becomes a division the model has to do
# across every row -- and that is exactly where the small models available on
# an appliance fall over. Doing it here turns the question into a comparison.
RATIO_PAIRS = (
    ("free_space", "capacity", "free_pct"),
    ("free_space_bytes", "capacity_bytes", "free_pct"),
)


# 바이트와 MiB 는 vCenter 가 쓰는 단위이고, 사람이 쓰는 단위가 아니다. 고객
# 앞에서 21474836480 을 읽어 주는 답변은 아무도 원하지 않는다. 원본 필드는
# 남긴다. sort 와 select 가 그 이름으로 걸려 있기 때문이다.
BYTE_FIELDS = (("capacity", "capacity_GB"), ("free_space", "free_GB"),
               ("used_space", "used_GB"), ("size", "size_GB"),
               ("capacity_bytes", "capacity_GB"),
               ("free_space_bytes", "free_GB"))
MIB_FIELDS = (("memory_size_MiB", "memory_GiB"),)
_GIB = 1024 ** 3


def readable_rows(payload: Any) -> Any:
    """Add human-scale GB/GiB conversions beside raw byte and MiB fields.

    바이트와 MiB 옆에 GB 환산을 나란히 놓는다.

    Args:
        payload: A list of records or a single record. Non-dict items pass
            through untouched.

    Returns:
        The same shape, with the derived keys named by BYTE_FIELDS and
        MIB_FIELDS added (capacity_GB, free_GB, memory_GiB...). The raw fields
        are kept, because sort and select refer to them by their original
        names. A conversion is skipped when the target key already exists, the
        raw value is a bool, or -- for byte fields -- the value is under one
        GiB. Results are rounded to one decimal below 100 and to a whole number
        at or above it.
    """
    def convert(item: Any) -> Any:
        """Add the GB/GiB keys to one record; non-dicts pass through."""
        if not isinstance(item, dict):
            return item
        added = {}
        for raw, nice in BYTE_FIELDS:
            value = item.get(raw)
            if nice in item or isinstance(value, bool):
                continue
            if isinstance(value, (int, float)) and value >= _GIB:
                size = value / _GIB
                added[nice] = round(size, 1) if size < 100 else round(size)
        for raw, nice in MIB_FIELDS:
            value = item.get(raw)
            if nice in item or isinstance(value, bool):
                continue
            if isinstance(value, (int, float)) and value:
                size = value / 1024
                added[nice] = round(size, 1) if size < 100 else round(size)
        return {**item, **added} if added else item

    if isinstance(payload, list):
        return [convert(item) for item in payload]
    return convert(payload)


def enrich_rows(payload: Any) -> Any:
    """Add derived percentages where the raw pair is present.

    Args:
        payload: A list of records or a single record. Non-dict items pass
            through untouched.

    Returns:
        The same shape, with "free_pct" added to any record carrying a
        RATIO_PAIRS part/whole pair of numbers whose whole is non-zero, rounded
        to one decimal. Only the first matching pair is applied per record, and
        a record that already has the derived name is left alone.
    """
    def enrich(item: Any) -> Any:
        """Add the derived percentage to one record, or return it unchanged."""
        if not isinstance(item, dict):
            return item
        for part, whole, name in RATIO_PAIRS:
            if name in item:
                continue
            a, b = item.get(part), item.get(whole)
            if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b:
                out = dict(item)
                out[name] = round(a / b * 100, 1)
                return out
        return item

    if isinstance(payload, list):
        return [enrich(item) for item in payload]
    return enrich(payload)


def sort_rows(payload: Any, spec: str) -> Any:
    """`sort="free_pct asc"` -- ordering the model would otherwise do itself.

    Sorting has to happen before the response is trimmed, or "the five largest"
    is chosen from whichever rows happened to fit.

    Args:
        payload: The list of records to order. Anything else is returned as-is.
        spec: "<field> [asc|desc]"; commas are accepted as separators too. The
            field has to be a real column name already, so run the spec through
            `resolve_sort_key` first. Direction defaults to ascending.

    Returns:
        A new sorted list. The payload is returned untouched when it is not a
        list, when `spec` is empty, or when no record carries the key -- an
        unknown field never reorders anything. Real values sort first (numbers
        by value, strings case-insensitively), with None and booleans grouped
        after them; "desc" reverses the values and leaves those last.
    """
    if not isinstance(payload, list) or not spec:
        return payload
    parts = spec.replace(",", " ").split()
    if not parts:
        return payload
    key = parts[0]
    descending = len(parts) > 1 and parts[1].lower().startswith("desc")

    def sortable(item: Any):
        """Sort key for one record: (is_missing, number, lowercased text)."""
        value = item.get(key) if isinstance(item, dict) else None
        if isinstance(value, bool) or value is None:
            return (1, 0.0, "")
        if isinstance(value, (int, float)):
            return (0, float(value), "")
        return (0, 0.0, str(value).lower())

    if not any(isinstance(i, dict) and key in i for i in payload):
        return payload          # unknown field: leave the order alone
    # A row without the value goes last either way: reversed with the rest it led the list, and "the five largest" were rows nothing was read of.
    # 값이 없는 줄은 큰 순에서도 맨 뒤: 함께 뒤집으면 읽지 못한 줄이 "가장 큰" 자리에 왔다.
    return (sorted((i for i in payload if not sortable(i)[0]), key=sortable, reverse=descending)
            + [i for i in payload if sortable(i)[0]])


# 모델이 부르는 정렬 이름과 이 서버가 실제로 내보내는 열 이름은 다르다.
# "sort": "disk_capacity desc" 를 그대로 못 찾으면 정렬은 조용히 건너뛰어지고,
# 그 상태에서 top 5 를 자르면 아무 다섯 줄이 "가장 큰 다섯" 으로 나간다.
# 조용히 틀린 답을 내미는 것이 이 프로젝트에서 가장 나쁜 실패다.
# 단위 꼬리는 이름이 아니라 표기다. used_space_GB 와 used_GB 는 같은 것을
# 가리킨다.
_SORT_UNITS = {"gb", "mb", "mib", "gib", "kb", "tb", "bytes", "byte",
               "pct", "percent", "ratio"}


def _sort_words(text: str) -> set:
    """Split a column name into comparable words, dropping unit suffixes.

    Args:
        text: A column name or a caller's sort key, e.g. "used_space_GB".

    Returns:
        The lowercase alphanumeric words with the unit tails in _SORT_UNITS
        ("gb", "pct", "bytes"...) removed, so used_space_GB and used_GB still
        share the word "used". Empty for empty or all-unit input.
    """
    words = re.split(r"[^0-9a-z]+", (text or "").lower())
    return {w for w in words if w and w not in _SORT_UNITS}


_SORT_ALIASES = {
    "disk": ("provisioned_GB", "used_GB", "capacity_GB"),
    "disk_capacity": ("provisioned_GB", "used_GB", "capacity_GB"),
    "disk_size": ("provisioned_GB", "used_GB", "capacity_GB"),
    "capacity": ("capacity_GB", "provisioned_GB", "used_GB"),
    "storage": ("provisioned_GB", "used_GB", "capacity_GB"),
    "provisioned": ("provisioned_GB",),
    "used": ("used_GB",),
    "size": ("provisioned_GB", "capacity_GB", "memory_GB"),
    "memory": ("memory_GB", "memory_size_MiB"),
    "memory_size": ("memory_GB", "memory_size_MiB"),
    "cpu": ("cpu_count",),
    "cpu_count": ("cpu_count",),
    "free": ("free_GB", "free_pct"),
    "free_space": ("free_GB", "free_pct"),
    "age": ("age_days",),
    "created": ("created", "age_days"),
}


def resolve_sort_key(rows: Any, spec: str):
    """정렬 스펙을 실제 열 이름으로 바꾼다.

    돌려주는 값은 (쓸 수 있는 스펙 또는 None, 열 이름 목록).
    None 이면 이 행들로는 그 정렬을 할 수 없다는 뜻이고, 부르는 쪽은
    그것을 숨기지 말아야 한다.

    Args:
        rows: The rows about to be sorted. Their keys, in first-seen order, are
            the candidate column names; a non-list yields no columns.
        spec: "<field> [asc|desc]" exactly as the caller wrote it.

    Returns:
        A (spec, columns) tuple. `spec` is the input with its field word
        replaced by a real column name and the direction word preserved --
        matched exactly, then case-insensitively, then through _SORT_ALIASES,
        then by the best word overlap. It is None when nothing matches, which
        means these rows cannot be sorted that way; the caller must say so
        rather than sort by an arbitrary column. `spec` is returned unchanged
        when `rows` is not a list or `spec` is empty. `columns` is every key
        seen across `rows`, in first-seen order.
    """
    if not isinstance(rows, list) or not spec:
        return spec, []
    columns = []
    for row in rows:
        if isinstance(row, dict):
            for column in row:
                if column not in columns:
                    columns.append(column)
    parts = spec.replace(",", " ").split()
    if not parts:
        return spec, columns
    key, rest = parts[0], parts[1:]
    if key in columns:
        return spec, columns
    lowered = {c.lower(): c for c in columns}
    if key.lower() in lowered:
        return " ".join([lowered[key.lower()]] + rest), columns
    for candidate in _SORT_ALIASES.get(key.lower(), ()):
        if candidate in columns:
            return " ".join([candidate] + rest), columns

    # 모델은 열 이름을 지어내서 부른다. 실환경에서 온 것: used_space_GB,
    # disk_capacity. 낱말이 겹치는 열을 찾아 준다. 겹치는 것이 없으면
    # 없다고 말한다 -- 아무 열로나 정렬하는 것이 가장 나쁘다.
    wanted = _sort_words(key)
    best, best_score = None, 0.0
    if wanted:
        for column in columns:
            words = _sort_words(column)
            if not words:
                continue
            shared = wanted & words
            if not shared:
                continue
            # 겹치는 낱말이 그 열의 전부에 가까울수록 좋은 후보다.
            score = len(shared) / len(words) + len(shared) / len(wanted) / 10
            if score > best_score:
                best, best_score = column, score
    if best is not None:
        return " ".join([best] + rest), columns
    return None, columns

