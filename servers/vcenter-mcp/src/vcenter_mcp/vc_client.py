"""Authenticated HTTP client for the vSphere Automation API.

Auth model
----------
Private AI Services can only forward *static* headers to a remote MCP server,
so per-user vCenter credentials are impossible over that path. Instead this
client holds a service account (VC_USER / VC_PASSWORD), exchanges it for a
vCenter session token via POST /api/session, caches the token, and silently
re-authenticates on 401. Give that service account the *least* privilege the
deployment actually needs -- every MCP caller shares it.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from urllib.parse import quote, quote_plus
from typing import Iterable, Any, Dict, List, Optional, Tuple

import httpx

from .config import Config
from .invoker import PreparedRequest
from .overview import gb_figure

log = logging.getLogger("vcenter_mcp.client")

SESSION_HEADER = "vmware-api-session-id"
SESSION_PATHS = ("/api/session", "/rest/com/vmware/cis/session")
REDACT_KEYS = {"password", "secret", "token", "session_id", "credentials",
               "key", "private_key", "passphrase"}
# vCenter wraps a session id as {"value": "<token>"}; a bare 'value' key is too
# common to blanket-redact, so it is only masked when it is the sole key.
SOLE_VALUE_KEY = "value"


def redact(value: Any, _depth: int = 0) -> Any:
    """Strip anything that looks like a credential before it reaches a log/LLM.

    Walks dicts and lists, masking any key in REDACT_KEYS and a lone
    'value' key holding a session-id-shaped string.

    Args:
        value: Any decoded JSON value. Dicts and lists are walked;
            scalars are returned unchanged.
        _depth: Internal recursion counter. Past 6 levels the value is
            returned unredacted, to bound the walk.

    Returns:
        A redacted copy. A list inside the value is capped at its first 200 elements; one that IS the value -- vCenter's answer
        to a list call -- is not: counts, sorts and pages are taken from it (the 1000 VMs of a vCenter were counted as 200).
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
        return [redact(v, _depth + 1) for v in (value if _depth == 0 else value[:200])]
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


class LoginFailed(RuntimeError):
    """No session id from any session path. A RuntimeError with the message it always had, plus how it failed:
    `status` is the HTTP status of the last answer (401 is a refusal) and None when vCenter did not answer at all
    (`transport` then names the httpx error) -- "login failed" alone does not say vCenter was reached."""

    def __init__(self, message: str, *, host: str = "", path: str = "", status: Optional[int] = None,
                 transport: str = "") -> None:
        super().__init__(message)
        self.host, self.path, self.status, self.transport = host, path, status, transport


class VCenterClient:
    """Async vCenter REST client sharing one service-account session.

    Caches the session token, re-authenticates once on 401, and passes
    anything it surfaces from the appliance through redact().
    """
    def __init__(self, config: Config) -> None:
        """Build the client and its HTTP pool. Makes no network call.

        Args:
            config: Deployment settings. Supplies the base URL, the service
                account, the request timeout and the TLS verify setting.
        """
        self.config = config
        self._token: Optional[str] = None
        self._lock = asyncio.Lock()
        verify: Any = config.tls_verify()
        self._http = httpx.AsyncClient(
            verify=verify,
            timeout=config.vc_timeout,
            follow_redirects=True,
            headers={"Accept": "application/json",
                     "User-Agent": "vcenter-mcp/0.1"},
        )

    async def aclose(self) -> None:
        """Close the underlying HTTP connection pool."""
        await self._http.aclose()

    # ------------------------------------------------------------------ auth
    async def _login(self) -> str:
        """Exchange the service-account credentials for a session token.

        Tries each path in SESSION_PATHS in turn, so one deployment shape
        failing does not end the attempt.

        Returns:
            The vCenter session id.

        Raises:
            RuntimeError: Every candidate path failed. The message carries
                the last error seen.
        """
        cfg = self.config
        last_error = ""
        last_status: Optional[int] = None       # the HTTP status of the last answer, None when none came back
        last_path, transport = "", ""
        # A refusal on one path is what the login was, whatever a later path said (#764 K-56, Q776r3-3): only the last
        # answer was kept, so /api/session 401 followed by /rest/…/session 404 -- a wrong password on a vCenter without the
        # older path -- was reported as a 404 and read as "unknown" instead of "refused".
        refused: Optional[Tuple[str, int, str]] = None
        for path in SESSION_PATHS:
            url = f"{cfg.base_url}{path}"
            try:
                response = await self._http.post(
                    url, auth=(cfg.vc_user, cfg.vc_password),
                    headers={"Content-Type": "application/json"},
                )
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                last_status, last_path, transport = None, path, type(exc).__name__
                continue
            last_status, last_path, transport = int(response.status_code), path, ""
            if response.status_code in (401, 403):
                refused = (f"{path}: HTTP {response.status_code}", int(response.status_code), path)
            if response.status_code in (200, 201):
                try:
                    payload = response.json()
                except ValueError:
                    payload = response.text.strip().strip('"')
                token = payload.get("value") if isinstance(payload, dict) else payload
                if isinstance(token, str) and token:
                    log.info("authenticated to %s via %s", cfg.vc_host, path)
                    return token
                last_error = f"{path}: no session id in response"
            else:
                # The path and the code only (#764 K-57): the first 200 characters of the body rode along into every
                # answer that says why the login failed, and a body may repeat the account it refused.
                last_error = f"{path}: HTTP {response.status_code}"
        if refused is not None and last_status not in (401, 403):
            last_error, last_status, last_path = refused
            transport = ""
        raise LoginFailed(f"vCenter login failed for {cfg.vc_host} -- {last_error}", host=str(cfg.vc_host or ""),
                          path=last_path, status=last_status, transport=transport)

    async def token(self, force: bool = False) -> str:
        """Return the cached session token, logging in when there is none.

        Args:
            force: Discard the cached token first, forcing a fresh login.

        Returns:
            A vCenter session id.

        Raises:
            RuntimeError: Propagated from _login when authentication fails.
        """
        async with self._lock:
            if force:
                self._token = None
            if self._token is None:
                self._token = await self._login()
            return self._token

    async def logout(self) -> None:
        """Drop the cached session, best-effort deleting it server-side.

        Transport errors are swallowed; the local token is cleared either way.
        """
        if not self._token:
            return
        try:
            await self._http.delete(
                f"{self.config.base_url}/api/session",
                headers={SESSION_HEADER: self._token},
            )
        except httpx.HTTPError:
            pass
        self._token = None

    # --------------------------------------------------------------- request
    async def send(self, prepared: PreparedRequest) -> Tuple[int, Any, Dict[str, str]]:
        """Execute a PreparedRequest, refreshing the session once on 401.

        Args:
            prepared: Method, URL, query, body and headers to send. The
                session header is added here, and a body implies a JSON
                content type unless one is already set.

        Returns:
            (status_code, payload, headers). The payload is decoded JSON when
            the response is JSON; non-JSON and undecodable bodies fall back
            to the raw text.
        """
        for attempt in (1, 2):
            token = await self.token(force=(attempt == 2))
            headers = dict(prepared.headers)
            headers[SESSION_HEADER] = token
            if prepared.body is not None:
                headers.setdefault("Content-Type", "application/json")

            response = await self._http.request(
                prepared.method,
                prepared.url,
                params=prepared.query or None,
                json=prepared.body if prepared.body is not None else None,
                headers=headers,
            )
            if response.status_code == 401 and attempt == 1:
                log.info("session expired, re-authenticating")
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
        """Report whether the configured vCenter answers and accepts a login.

        Never raises: login and version-probe failures are recorded in the
        returned mapping so the caller can show them as text.

        Returns:
            A dict with host, verify_ssl and authenticated, plus the redacted
            appliance version under 'appliance' on success. Failures appear as
            'error' or 'appliance_version_error'.
        """
        info: Dict[str, Any] = {"host": self.config.vc_host,
                                "verify_ssl": bool(self.config.vc_ca_bundle
                                                   or self.config.vc_verify_ssl)}
        try:
            await self.token()
            info["authenticated"] = True
        except Exception as exc:  # noqa: BLE001 - surfaced to the caller as text
            info["authenticated"] = False
            info["error"] = scrub_text(exc, self.config.vc_user, self.config.vc_password)
            return info
        try:
            status, payload, _ = await self.send(
                PreparedRequest(method="GET",
                                url=f"{self.config.base_url}/api/appliance/system/version")
            )
            info["appliance_version_status"] = status
            if status == 200:
                info["appliance"] = redact(payload)
        except Exception as exc:  # noqa: BLE001
            info["appliance_version_error"] = scrub_text(exc, self.config.vc_user, self.config.vc_password)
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
        payload: A record, or a list of records, to narrow.
        select: Comma-separated field names, or a sequence of names. Empty
            means no projection and the payload is returned untouched.

    Returns:
        The payload with only the named fields kept. Passes the input
        through unchanged when no requested name matches any key present,
        and any record that would come back empty is returned whole.
    """
    if isinstance(select, str):
        fields = [f.strip() for f in select.split(",") if f.strip()]
    else:
        fields = [str(f) for f in (select or [])]
    if not fields:
        return payload

    def keys_of(item: Any) -> set:
        """Return the key set of a record, or an empty set for a non-dict."""
        return set(item) if isinstance(item, dict) else set()

    present = set()
    for item in (payload if isinstance(payload, list) else [payload]):
        present |= keys_of(item)
    if present and not (present & set(fields)):
        return payload

    def pick(item: Any) -> Any:
        """Keep the selected fields of one record.

        Returns the record unchanged when it is not a dict, or when none of
        the selected fields are present, so a row never comes back empty.
        """
        if not isinstance(item, dict):
            return item
        kept = {k: item[k] for k in fields if k in item}
        # Never hand back an empty record: it reads as "no data" rather than
        # "you asked for fields this record does not have".
        return kept or item

    if isinstance(payload, list):
        return [pick(item) for item in payload]
    return pick(payload)


def snap_select(payload: Any, select: str) -> str:
    """Rewrite a select of invented names onto the columns that exist.

    The model writes guestOS, hostName, ipAddress; the rows carry guest_os,
    hostname and ip. Refusing the select gives the person every column and
    a note; matching on the words gives them the three they asked for.

    Args:
        payload: The rows the select is meant for.
        select: Comma-separated names as the model wrote them.

    Returns:
        A select naming real columns, keeping the ones that already matched;
        "" when nothing can be matched at all.
    """
    if not select:
        return ""
    columns: List[str] = []
    for item in (payload if isinstance(payload, list) else [payload]):
        if isinstance(item, dict):
            for column in item:
                if column not in columns:
                    columns.append(column)
    if not columns:
        return select
    # camelCase has to split: "ipAddress" is the words ip and address, and
    # the column is called ip.
    from .spec_index import tokenize

    def words_of(text: str) -> set:
        return {w for w in tokenize(text) if w not in _SORT_UNITS}

    wanted = [f.strip() for f in str(select).split(",") if f.strip()]
    out: List[str] = []
    def flat(text: str) -> str:
        return re.sub(r"[^0-9a-z]+", "", text.lower())

    for field in wanted:
        if field in columns:
            out.append(field)
            continue
        # hostName is hostname once case and separators are gone; take that
        # before any word scoring, which would split it into host + name and
        # hand it to the name column.
        exact = next((c for c in columns if flat(c) == flat(field)), None)
        if exact:
            if exact not in out:
                out.append(exact)
            continue
        words = words_of(field)
        best, best_score = None, 0.0
        for column in columns:
            parts = words_of(column)
            if not parts:
                continue
            shared = {w for w in words for p in parts
                      if w == p or (len(w) >= 3 and len(p) >= 3
                                    and (w.startswith(p) or p.startswith(w)))}
            if not shared:
                continue
            score = len(shared) / len(parts) + len(shared) / max(1, len(words)) / 10
            if score > best_score:
                best, best_score = column, score
        if best is None:
            # disk_GiB, memory, cpu: the aliases the sort resolver knows.
            # "disk" shares no word with provisioned_GB, and the column the
            # person asked for silently vanished from the table.
            best = next((c for w in words for c in _SORT_ALIASES.get(w, ())
                         if c in columns), None)
        if best and best not in out:
            out.append(best)
    # A name column is what makes the rows readable; keep it in front.
    for name_column in ("name", "display_name"):
        if name_column in columns and name_column not in out and out:
            out.insert(0, name_column)
            break
    return ",".join(out)


def unmatched_fields(payload: Any, select: Any) -> List[str]:
    """Which requested field names appear nowhere in the data.

    Args:
        payload: A record, or a list of records, to inspect.
        select: Comma-separated field names, or a sequence of names.

    Returns:
        The requested names that appear on no record, in the order asked.
        Empty when nothing was requested. Use it to tell the caller which
        names exist after project() has passed the data through.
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
    """Drop the columns that are empty in every row.

    모든 행에서 비어 있는 열은 뺀다.

    스냅샷 목록의 description 처럼, 이 환경에서는 한 번도 채워지지 않는 열이
    있다. 그런 열은 응답 크기를 늘리고, 모델이 표를 그릴 때 칸을 하나 더
    쓰게 만든다. 실제로 답변 표가 그리다 말고 끊긴 적이 있다.

    사용자가 그 열을 콕 집어 물었을 때는 부르지 않는다. "비어 있다" 는 것도
    답이고, 열이 통째로 사라지면 그 말을 할 수 없다.

    Args:
        payload: A list of flat records. Anything else passes through.

    Returns:
        The rows without their all-empty columns. Passes the payload
        through unchanged when it is not a list of dicts or when no
        column is empty everywhere. A row left with no fields at all is
        dropped. 0 and False are values, not emptiness.
    """
    if not isinstance(payload, list) or not payload:
        return payload
    if not all(isinstance(item, dict) for item in payload):
        return payload
    def is_empty(value: Any) -> bool:
        """Is this cell empty? 0 and False count as values, not emptiness."""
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

    A vCenter list response repeats every key on every element. At a 2,000-char
    tool-result budget that repetition is most of the payload -- dropping it
    roughly doubles how many records fit. Only applied when every element is a
    flat dict, so nothing is lost in the transformation.

    Args:
        payload: A list of flat records.
        min_items: Shorter lists are left alone, the header costing more
            than it saves on a handful of rows.

    Returns:
        A columns+rows mapping. Passes the payload through unchanged when
        it is not a list of dicts, is shorter than min_items, holds a
        nested value, or exceeds MAX_COMPACT_COLUMNS columns.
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


# Which columns to give up first when a table has to shrink. Lower keeps
# longer. The name is what a reader recognises a row by, the state is what
# most questions are about, readable units beat the raw bytes they were
# derived from, and opaque ids are the first to go -- the server resolves
# names itself, so a reader never needs them.
def _column_keep_rank(name: str, preferred: Iterable[str] = (),
                      holds_ids: Optional[bool] = None) -> float:
    """How important a column is to keep when a table must lose some.

    Args:
        name: The column name.
        preferred: Columns the question is actually about. A Tools question
            that keeps power_state and drops tools_status has kept the wrong
            column, whatever the generic ranking says.
        holds_ids: Whether the column's values are managed-object ids
            (vm-123). None means unknown, and the name decides: a REST
            `vm` or `datastore` column is an id. False means the caller
            looked and found names -- an SDK row's `host` column -- and
            those rank like any other fact.

    Returns:
        A small number for columns to keep, a large one for columns to drop.
    """
    lowered = name.lower()
    if lowered in ("name", "display_name"):
        return 0
    # Raw bytes and identifiers are never rescued by the question: "여유"
    # matches free_space (bytes) as well as free_GB and free_pct, and
    # "데이터스토어" matches the datastore id column. Keeping those on the
    # question's say-so pushed the readable columns out of a 1,000-char
    # table.
    if lowered.endswith(("_mib", "_bytes", "bytes")) or lowered in (
            "capacity", "free_space", "used_space"):
        return 4
    if holds_ids or (holds_ids is None and (
            lowered in ("vm", "host", "cluster", "datastore", "datacenter",
                        "folder", "network", "resource_pool")
            or lowered.endswith("_id"))):
        return 5
    ordered = list(preferred)
    if lowered in ordered:
        # Earlier in `preferred` is more wanted; keep the order as a tiny
        # rank difference so a tie never falls back to column order.
        return 0.5 + ordered.index(lowered) * 0.01
    if lowered in ("power_state", "state", "status", "connection_state"):
        return 1
    if lowered.endswith(("_gib", "_gb", "_pct", "_tb")):
        return 2
    return 3


# vSphere managed-object ids: vm-123, datastore-15, domain-c8, resgroup-42.
_MOID_SHAPE = re.compile(r"^[a-z]+-[a-z]?\d+$", re.IGNORECASE)
# REST list columns that carry the object's own id next to its name.
_ID_COLUMN_NAMES = ("vm", "host", "cluster", "datastore", "datacenter",
                    "folder", "network", "resource_pool")

# The fewest rows a cut list should carry when the data has that many. Below
# this, columns go first, the question's own columns included.
MIN_ROWS = 5


def truncate_json(payload: Any, max_chars: int,
                  prefer_rows: bool = False,
                  preferred: Iterable[str] = (),
                  as_table: bool = False) -> Tuple[Any, bool]:
    """Shrink oversized responses so a `list VMs` call cannot blow the context.

    Args:
        payload: Any JSON-serialisable response.
        max_chars: Budget, measured against the rendered JSON.
        prefer_rows: When the caller asked for a number of rows, drop COLUMNS
            first and rows only as a last resort. "VM 목록 10개" answered
            with five rows is a wrong answer however tidy the table; the
            same ten rows with two columns is the right one.
        preferred: Column names the question is about; kept ahead of the
            generic ranking when columns are shed.
        as_table: Deliver a list as one markdown table even when it fits,
            with raw-bytes and id columns removed when a readable twin or
            a name is there. For results the model will paste; never for
            reads the server consumes itself.

    Returns:
        (payload, was_truncated). Under budget the payload is returned
        untouched with False. Over budget the result always says so with
        a _truncated flag and a _note telling the caller how to ask for
        less, so a shortened list is never mistaken for the whole one.
    """
    if (prefer_rows and as_table and isinstance(payload, list) and payload
            and all(isinstance(r, dict) for r in payload)):
        # Two records are still a table. Below compact_rows' threshold the
        # list stayed a list, took the generic path, and lost a row -- one
        # of two datastores under 20%, with "showing 1 of 2 items".
        # A list cell ("datastores": [a, b]) becomes "a, b": a table cell
        # holds text, and compact_rows leaves nested values alone.
        payload = [{k: (", ".join(str(x) for x in v)
                        if isinstance(v, (list, tuple))
                        and all(not isinstance(x, (dict, list)) for x in v)
                        else v) for k, v in row.items()} for row in payload]
        payload = compact_rows(payload, min_items=1)
    table_shaped = (isinstance(payload, dict)
                    and payload.get("_format") == "columns+rows")
    # The row-preserving path measures the way the platform does (indented);
    # a compact measurement here would wave through a table that then fails
    # on the wire, and the caller's next round over-corrects.
    rendered = json.dumps(payload, ensure_ascii=False, default=str,
                          indent=2 if (prefer_rows and table_shaped) else None)
    if len(rendered) <= max_chars and not (prefer_rows and table_shaped
                                           and as_table):
        return payload, False

    if prefer_rows and table_shaped:
        columns = list(payload.get("columns") or [])
        rows = payload.get("rows") or []
        # A list answer always goes out as one markdown table, fitting or
        # not: a nested JSON array is something a 4K model re-types, and
        # re-typing it, it dropped one datastore of two. A table it pastes.
        # Raw bytes next to their GB twin, and an id next to a name, are
        # noise it also has to re-type; they go first, without being asked.
        lowered = [c.lower() for c in columns]
        readable = any(c.endswith(("_gb", "_gib", "_pct", "_tb")) for c in lowered)
        named = "name" in lowered or "display_name" in lowered
        asked = {x.lower() for x in preferred}

        def holds_ids(column: str) -> bool:
            """Is this column moids (datastore-15, vm-123, domain-c8)? An
            SDK row's `host` or `cluster` column holds a NAME, and that is
            the answer, not noise."""
            at = columns.index(column)
            values = [row[at] for row in rows[:10]
                      if at < len(row) and row[at] not in (None, "")]
            return bool(values) and all(
                isinstance(v, str) and _MOID_SHAPE.match(v) for v in values)

        # Both the name and the values have to say "id": a datastore
        # called ds-01 is a name that happens to look like a moid, and the
        # `datastores` column holding it is the answer, not noise.
        id_columns = {c for c in columns
                      if (c.lower() in _ID_COLUMN_NAMES
                          or c.lower().endswith("_id")) and holds_ids(c)}

        def rank(c: str, wanted: Iterable[str] = ()) -> float:
            """The generic rank, with ids decided by the values, not the
            name: `vm` holding vm-123 is an id; `host` holding a hostname
            is the answer to "어느 호스트"."""
            return _column_keep_rank(c, wanted, holds_ids=c in id_columns)

        # An id column is noise next to a name even when the question said
        # "VM": nobody asked for vm-1000.
        dropped: List[str] = [
            c for c in columns
            if as_table and (
                (rank(c) == 4 and readable and c.lower() not in asked)
                or (rank(c) == 5 and named))]

        def narrowed() -> Dict[str, Any]:
            """The table without the dropped columns, note included, so the
            size test measures exactly what would be sent."""
            keep = [i for i, c in enumerate(columns) if c not in dropped]
            trial = dict(payload)
            trial["columns"] = [columns[i] for i in keep]
            trial["rows"] = [[row[i] for i in keep] for row in rows]
            if dropped:
                trial["_columns_dropped"] = dropped
                trial["_note"] = (f"all {len(rows)} rows kept; columns "
                                  f"{', '.join(dropped)} dropped to fit "
                                  "(ask with select= for one of them).")
            return trial

        # Shed columns one at a time, least useful first, and stop the moment
        # the whole table fits. Two columns is the floor: a table needs a name
        # and one fact to be a table at all.
        def on_wire(obj: Any) -> int:
            """Size as the platform sees it -- indented, the way tools.wire_len
            measures. Compact JSON says a table fits when the wire says it does
            not, and the caller's shrink loop then throws away far more than
            was needed."""
            return len(json.dumps(obj, ensure_ascii=False, default=str, indent=2))

        # Two columns is the floor -- unless the question named more. Then
        # those stay and rows go instead: three columns asked for and two
        # delivered is not the table the person asked for.
        present = {x.lower() for x in columns}
        floor = max(2, 1 + len([c for c in preferred
                                if c.lower() in present and rank(c) < 4]))

        def markdown(table: Dict[str, Any], kept: List[str]) -> str:
            """The rows as one finished markdown table.

            A list of "a | b" strings came back from the model as a single
            run-on paragraph. A table it can paste whole, it pastes whole.
            """
            head = "| " + " | ".join(table["columns"]) + " |"
            rule = "|" + "---|" * len(table["columns"])
            return "\n".join([head, rule] + [f"| {line} |" for line in kept])

        def as_markdown(table: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
            """The table in the shape that costs the least on the wire. The
            platform measures INDENTED JSON, where a two-cell row is four
            lines and a "| a | b |" string is one: same facts, forty percent
            of the space -- which is why this shape is tried before any
            column is given up."""
            lines = [" | ".join("" if c is None else str(c) for c in row)
                     for row in table["rows"]]
            gone = table.get("_columns_dropped") or []
            packed: Dict[str, Any] = {
                "_format": "markdown",
                "columns": table["columns"],
                "table": markdown(table, lines),
            }
            # One string, not a list: indented, a five-name list is six
            # lines and 120 characters -- two rows of a 1,000-char answer.
            if gone:
                packed["_dropped"] = ", ".join(gone)
            packed["_note"] = f"all {len(rows)} rows; paste `table` as-is."
            return packed, lines

        def lines_that_fit(packed: Dict[str, Any], lines: List[str]) -> int:
            """How many rows of this table survive the cap."""
            kept = list(lines)
            trial = dict(packed)
            trial["_truncated"] = True
            trial["_total_items"] = len(rows)
            while len(kept) > 1:
                kept.pop()
                trial["table"] = markdown(packed, kept)
                trial["_note"] = f"{len(kept)} of {len(rows)} rows; paste `table` as-is."
                if on_wire(trial) <= max_chars:
                    break
            return len(kept)

        noise = list(dropped)
        while True:
            trial = narrowed()
            if not as_table and on_wire(trial) <= max_chars:
                return trial, True
            packed, lines = as_markdown(trial)
            if on_wire(packed) <= max_chars:
                # Shedding noise columns is not a cut; shedding others is.
                return packed, (len(rendered) > max_chars
                                or any(c not in noise for c in dropped))
            if len(columns) - len(dropped) <= floor:
                # The question's columns are protected -- but not at the
                # price of the rows. One row of two, four columns wide, is
                # not an answer; five rows is the least a list can be.
                if (floor > 2 and len(rows) > 1
                        and lines_that_fit(packed, lines) < min(MIN_ROWS, len(rows))):
                    floor = 2
                else:
                    break
            if len(columns) - len(dropped) <= 2:
                break
            wanted = [c.lower() for c in preferred]
            dropped.append(max((c for c in columns if c not in dropped),
                               key=lambda c: rank(c, wanted)))
        table = narrowed()
        packed, lines = as_markdown(table)
        # Only now do rows go, one at a time from the end, and the note says
        # exactly how many survived.
        packed["_truncated"] = True
        packed["_total_items"] = len(rows)
        kept_lines = list(lines)
        # One line always stays: an empty table with a "showing 0 of 127"
        # note answers nothing, and going a few characters over the cap is
        # the lesser harm.
        while len(kept_lines) > 1:
            kept_lines.pop()
            packed["table"] = markdown(table, kept_lines)
            packed["_note"] = (f"{len(kept_lines)} of {len(rows)} rows; "
                               "paste `table` as-is.")
            if on_wire(packed) <= max_chars:
                break
        return packed, True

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
                        "the result with query filters from vcenter_describe_api, "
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
                      "result with query filters from vcenter_describe_api "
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
    """Rank a field by how often questions are about it. Lower goes first.

    Args:
        name: A field name. Matched against _FIELD_PRIORITY as a
            case-insensitive substring.

    Returns:
        Index of the first priority token that matches, or a rank past
        the end of the table when none does.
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
        payload: One object whose rendered JSON is over budget.
        max_chars: Budget for the returned object, its footer included.

    Returns:
        A trimmed copy carrying _truncated, an _omitted_fields list naming
        what went, and a _note on how to ask for the rest. Always an
        object, never prose.
    """
    def size(value: Any) -> int:
        """Rendered JSON length of a value, in characters."""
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
        """Attach the truncation footer to a candidate object.

        Args:
            kept: The fields that survived.
            dropped: Names, with shapes, of the fields that were shed.
            terse: Use the short note. The long one has its own size cost.

        Returns:
            A copy of kept, plus the footer when anything was omitted.
        """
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
_PART_OF_CAPACITY = ("free_space", "used_space", "free_space_bytes")


_PEM = "-----BEGIN CERTIFICATE-----"


def _certificate_facts(pem: str) -> Optional[Dict[str, Any]]:
    """Issuer, subject and dates out of one PEM certificate.

    cryptography 가 없는 배포도 있으므로 없으면 조용히 포기한다. 그때는
    본문을 빼는 것만으로도 응답이 살아난다.

    Args:
        pem: One PEM-encoded certificate.

    Returns:
        A small dict, or None when the certificate cannot be parsed.
    """
    try:
        from cryptography import x509                       # noqa: PLC0415
        from cryptography.hazmat.backends import default_backend
    except Exception:                                       # noqa: BLE001
        return None
    try:
        cert = x509.load_pem_x509_certificate(pem.encode(), default_backend())
        not_after = cert.not_valid_after_utc
        not_before = cert.not_valid_before_utc
    except Exception:                                       # noqa: BLE001
        try:
            cert = x509.load_pem_x509_certificate(pem.encode(), default_backend())
            not_after, not_before = cert.not_valid_after, cert.not_valid_before
        except Exception:                                   # noqa: BLE001
            return None
    from datetime import datetime, timezone                 # noqa: PLC0415
    now = datetime.now(timezone.utc)
    if not_after.tzinfo is None:
        now = now.replace(tzinfo=None)
    return {
        "subject": cert.subject.rfc4514_string()[:120],
        "issuer": cert.issuer.rfc4514_string()[:120],
        "valid_from": not_before.strftime("%Y-%m-%d"),
        "expires": not_after.strftime("%Y-%m-%d"),
        "days_left": (not_after - now).days,
        "expired": not_after < now,
    }


def summarize_certificates(payload: Any, _depth: int = 0) -> Any:
    """Replace PEM blobs with the facts a person asked for.

    실환경: /certificate-management/vcenter/signing-certificate 는 인증서
    본문을 통째로 돌려준다. 수천 자라 응답 상한에 걸려 잘리고, 남는 것은
    아무 의미 없는 base64 조각이다. 모델은 쓸 것이 없어 같은 호출을 반복하다
    턴이 죽었다. 발급자와 만료일이 질문의 답이므로 그것만 남긴다.

    Args:
        payload: Any decoded response body.
        _depth: Recursion guard.

    Returns:
        The same structure with certificate bodies replaced by
        {"subject", "issuer", "valid_from", "expires", "days_left"} where the
        certificate could be parsed, and by a short marker where it could not.
    """
    if _depth > 6:
        return payload
    if isinstance(payload, str) and _PEM in payload:
        facts = _certificate_facts(payload)
        if facts:
            return facts
        return f"<certificate body omitted, {len(payload)} chars>"
    if isinstance(payload, list):
        return [summarize_certificates(item, _depth + 1) for item in payload]
    if isinstance(payload, dict):
        return {key: summarize_certificates(value, _depth + 1)
                for key, value in payload.items()}
    return payload


def readable_rows(payload: Any) -> Any:
    """Add GB/GiB conversions beside the raw byte and MiB fields.

    바이트와 MiB 옆에 GB 환산을 나란히 놓는다.

    Args:
        payload: A record, or a list of records.

    Returns:
        Records with the converted fields added alongside. The raw
        fields are kept, because sort= and select= name them. A record
        already carrying the target field, a bool, or a byte value
        under 1 GiB is left alone; a non-dict passes through.
    """
    def convert(item: Any) -> Any:
        """Add the GB/GiB companion fields to one record, or pass it through."""
        if not isinstance(item, dict):
            return item
        added = {}
        # A small free/used figure is still bytes when the same record's
        # capacity is: the 1 GiB floor was there to keep stray counts out,
        # and it blanked FREE_GB on a 19.5 GB NFS share with 271 MB left
        # (159 rehearsal F2, 10-22) -- the one row the reader looks for.
        whole = max((v for v in (item.get("capacity"), item.get("capacity_bytes"))
                     if isinstance(v, (int, float)) and not isinstance(v, bool)),
                    default=0)
        for raw, nice in BYTE_FIELDS:
            value = item.get(raw)
            if nice in item or isinstance(value, bool):
                continue
            if not isinstance(value, (int, float)):
                continue
            if value >= _GIB or (raw in _PART_OF_CAPACITY and whole >= _GIB
                                 and value >= 0):
                added[nice] = gb_figure(value / _GIB)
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
        payload: A record, or a list of records.

    Returns:
        Records with free_pct added from the first RATIO_PAIRS pair that
        is present and numeric with a non-zero whole. A record that
        already carries the derived name, or lacks the pair, passes
        through unchanged.
    """
    def enrich(item: Any) -> Any:
        """Add the derived percentage to one record, or pass it through."""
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
        payload: The rows to order.
        spec: '<column> [asc|desc]'. Anything not starting with 'desc'
            sorts ascending.

    Returns:
        The rows in order. Passes them through in their original order
        when the payload is not a list, the spec is empty, or no row
        carries that column -- so resolve the column with
        resolve_sort_key() first rather than assume the result is sorted.
        None and bool values are grouped apart from comparable values.
    """
    if not isinstance(payload, list) or not spec:
        return payload
    parts = spec.replace(",", " ").split()
    if not parts:
        return payload
    key = parts[0]
    descending = len(parts) > 1 and parts[1].lower().startswith("desc")

    def sortable(item: Any):
        """Sort key for one row: (is_missing, number, lowercased text).

        Args:
            item: One row. A non-dict, a missing field, None and bools all
                land in the trailing group rather than posing as a value.
        """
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
    """Split a name into comparable words, dropping unit suffixes.

    Args:
        text: A column or sort-key name. Split on non-alphanumerics and
            lowercased.

    Returns:
        The words that carry meaning. Unit tails such as GB, pct and
        bytes are notation rather than part of the name, so they go.
    """
    # freeSpacePercent -> free Space Percent: the model writes camelCase
    # names that no column has, and unsplit they match nothing.
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text or "")
    words = re.split(r"[^0-9a-z]+", spaced.lower())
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
    """Map a sort spec onto a column these rows actually have.

    정렬 스펙을 실제 열 이름으로 바꾼다.

    돌려주는 값은 (쓸 수 있는 스펙 또는 None, 열 이름 목록).
    None 이면 이 행들로는 그 정렬을 할 수 없다는 뜻이고, 부르는 쪽은
    그것을 숨기지 말아야 한다.

    Args:
        rows: The rows to be sorted. Their keys are the candidates.
        spec: '<name> [asc|desc]' as the model wrote it. Matched
            exactly, then case-insensitively, then through
            _SORT_ALIASES, then on words shared with a column once
            unit tails are removed.

    Returns:
        (spec, columns) with the name rewritten to a real column, or
        (None, columns) when nothing matches. None means these rows
        cannot be sorted that way. The caller must surface that and
        must not sort arbitrarily: ordering by whatever column and
        then cutting a top N hands back any N rows dressed up as the
        largest, which is the worst failure this server has.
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
    # "freeSpacePercent", "free_ratio": the unit word says which of the
    # free_* columns is meant. Without it free_space (bytes) wins on word
    # overlap and the percentage the person asked about is ignored.
    wants_pct = bool(re.search(r"pct|percent|ratio|%", key, re.IGNORECASE))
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
            if wants_pct and column.lower().endswith("_pct"):
                score += 1
            if score > best_score:
                best, best_score = column, score
    if best is not None:
        return " ".join([best] + rest), columns
    return None, columns

