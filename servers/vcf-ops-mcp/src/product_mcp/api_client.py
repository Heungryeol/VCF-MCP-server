"""Authenticated HTTP client for the target product's REST API.

여기서 제품마다 달라지는 것은 **로그인 방식 하나**다. 나머지(재인증, 응답
정제, 크기 맞춤)는 그대로 쓴다.

이 서버(Operations)는 POST /api/auth/token/acquire 로 토큰을 받아 Authorization
헤더에 'vRealizeOpsToken <token>' 형식으로 싣는다(아래 _login 구현). 토큰은 6시간
후 만료되고, 만료된 토큰으로 호출하면 401 이 오므로 token(force=True) 로 다시
받는다. (참고로 원본 뼈대는 vCenter 용이었다: 그쪽은 /api/session 으로 세션 id 를
받아 vmware-api-session-id 헤더에 실었다.)

플랫폼(Private AI Services)은 원격 MCP 서버에 **정적 헤더만** 전달할 수 있어
사용자별 자격증명을 넘길 방법이 없다. 그래서 서비스 계정 하나를 서버가 들고
있고, 그 계정은 배포가 실제로 필요로 하는 최소 권한이어야 한다. 모든 호출자가
이 계정을 공유한다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

import os
import httpx

from .config import Config
from .invoker import PreparedRequest

log = logging.getLogger("product_mcp.client")

# VCF Operations carries its auth token in the standard Authorization header,
# with the scheme word "vRealizeOpsToken" (not Bearer). vCenter used a custom
# header (vmware-api-session-id); Operations does not.
SESSION_HEADER = "Authorization"
SESSION_SCHEME = "vRealizeOpsToken"
# The token-acquire endpoint. base_url already includes /suite-api, so this is
# the path under it.
SESSION_PATHS = ("/suite-api/api/auth/token/acquire",)
REDACT_KEYS = {"password", "secret", "token", "session_id", "credentials",
               "key", "private_key", "passphrase"}
# vCenter wraps a session id as {"value": "<token>"}; a bare 'value' key is too
# common to blanket-redact, so it is only masked when it is the sole key.
SOLE_VALUE_KEY = "value"

# 라이선스 키 모양 -- 알림 메시지(tools._hide_license_key)와 licensing 필드 값(looks_like_license_key)이 같은 판단을
# 쓰도록 여기 한 곳에 둔다(두 사본이 어긋나면 한쪽에서 샌다).
#   * 5자 묶음 5개 이상을 '-' 로 이은 꼴(랩에서 본 5x5, 소문자·6묶음 포함)
#   * 32자 hex
#   * 구분자 없이 이어 붙인 16자 이상 한 덩어리 -- "key AB0CD1234E56F7G8H9J0K1L2M" 이 메시지에서 그대로
#     나갔다(QA #49 확인 N1).
# 경계는 ASCII 영숫자로만 본다 -- \w 는 한글·'_' 도 낱말로 쳐서 "라이선스 키AB0CD-…", "…QR5ST가 곧", "…K1L2M의
# 만료일", "license_key_AB0CD-…", "…3J4K5.Expires", "…9Q8W7- expires" 의 키가 그대로 나갔다(독립 QA #44 M1).
# 호스트 이름(ks-nsx9-mgr-01)·IP·NTP 대상(ntp:192.168.201.250)·날짜·UUID 묶음은 5x5 도 16자 덩어리도 아니다.
LICENSE_KEY_TOKEN_RE = re.compile(
    r"(?<![0-9A-Za-z*])(?:[0-9A-Za-z*]{5}(?:-[0-9A-Za-z*]{5}){4,}|[0-9a-fA-F]{32}|[0-9A-Za-z*]{16,})(?![0-9A-Za-z*])")
# 필드 값은 키 모양일 때만 가린다 -- VCF 9 는 licenseKey(deprecated)·licenseName 에 라이선스 이름("VMware Cloud
# Foundation 9 Enterprise")을 넣어, "짧은 낱말이 아니면 가린다" 로는 이름이 통째로 가려졌다(QA #49 M1).
# 띄어쓰기가 든 값은 키가 아니다(2026-10-21 사용자 결정) -- 띄어 쓴 5자 묶음("AB1CD EF2GH …")은 가리지 않는다.
# 띄어 쓴 5자 낱말 줄은 호스트·포트·빌드 목록이었고(QA 5차), 키 뒤 낱말을 묶음으로 잘못 읽기도 했다.
# '-' 가 섞인 16자 이상 한 덩어리는 키인지 이름("VCF-Enterprise-Plus")인지 모른다(QA #49 확인, LMODE=dashname).
_DASHED_5X5 = re.compile(r"[0-9A-Za-z*]{5}(?:-[0-9A-Za-z*]{5}){4,}")
_LICENSE_FIELD_AMBIGUOUS = re.compile(r"^(?=[^-]*-)[0-9A-Za-z*-]{16,}$")


def mask_license_key(token: str) -> str:
    """Mask the tail of one key-shaped token, the same way everywhere (alert messages, licence table, redact).

    2026-10-21 사용자 결정: 키를 통째로 가리면("[license key hidden]", "***REDACTED***") 운영자가 어느 키인지
    맞춰 볼 수 없다 -- 뒤쪽만 가린다.
      * '-' 가 있으면 마지막 '-' 까지 두고 그 뒤를 같은 길이의 '*' 로
        ("AB0CD-AAAAA-BBBBB-CCCCC-DDDDD" -> "AB0CD-AAAAA-BBBBB-CCCCC-*****", "VCF-ENTERPRISE-PLUS" -> "VCF-ENTERPRISE-****")
      * 구분자가 없으면(32 hex, 16자 이상 한 덩어리) 끝 8자를 "********" 로(2026-10-21 사용자 결정, 앞 5자만
        두던 것을 바꿈).
    두 번 적용해도 같다(가린 값이 다시 와도 모양이 바뀌지 않는다)."""
    cut = token.rfind("-")
    if cut >= 0:
        return token[:cut + 1] + "*" * (len(token) - cut - 1)
    return token[:-8] + "********" if len(token) > 8 else "*" * len(token)


def license_field_mask(value: Any) -> Optional[str]:
    """How a licensing field value (licenseKey / licenseName) may be shown: None when it is not key-shaped
    (show as is), otherwise the value with its key-shaped part(s) tail-masked by mask_license_key."""
    if not isinstance(value, str):
        return None
    v = value.strip()
    if LICENSE_KEY_TOKEN_RE.search(v):
        return LICENSE_KEY_TOKEN_RE.sub(lambda m: mask_license_key(m.group(0)), v)
    if _LICENSE_FIELD_AMBIGUOUS.match(v):
        return mask_license_key(v)
    return None


def looks_like_license_key(value: Any) -> bool:
    """True when a licensing field value needs masking."""
    return license_field_mask(value) is not None


def is_license_key_token(token: str) -> bool:
    """One token (no spaces) of a key shape: dashed 5x5, 32 hex, a 16+ run, or an ambiguous dashed 16+ token."""
    return bool(LICENSE_KEY_TOKEN_RE.fullmatch(token) or _LICENSE_FIELD_AMBIGUOUS.match(token))


def hide_license_key_tokens(text: str, keyed: bool) -> str:
    """Tail-mask key-shaped tokens in a licence-related message (mask_license_key)."""
    return hide_license_key_tokens_n(text, keyed)[0]


def hide_dashed_keys_n(text: str) -> tuple:
    """Outside any licence wording, only the strict dashed 5x5 shape is a key (독립 QA #44 L3: "key AB0CD-… expires
    soon" 에 license 낱말이 없어 그대로 나갔다 -- 이 꼴은 다른 것으로 보일 일이 거의 없다). Returns (text, masked count)."""
    n = [0]

    def one(m):
        if not _DASHED_5X5.fullmatch(m.group(0)):
            return m.group(0)
        n[0] += 1
        return mask_license_key(m.group(0))
    return LICENSE_KEY_TOKEN_RE.sub(one, text), n[0]


def hide_license_key_tokens_n(text: str, keyed: bool) -> tuple:
    """Like hide_license_key_tokens, also returning how many tokens were masked (callers decide on what the
    message says from that, not by looking for '*' in the text -- 독립 QA #44 M3).

    Outside an explicit "license/product/serial key" phrase a separator-less run needs a digit (or '*') to
    count -- a long word cannot be told from prose there (QA 5차). A dashed 5x5 counts even with letters
    only: "License AAAAA-BBBBB-CCCCC-DDDDD-EEEEE expires" was shown verbatim (A 리뷰 #44 낮음)."""
    n = [0]

    def one(m):
        tok = m.group(0)
        if keyed or re.search(r"[\d*]", tok) or _DASHED_5X5.fullmatch(tok):
            n[0] += 1
            return mask_license_key(tok)
        return tok
    return LICENSE_KEY_TOKEN_RE.sub(one, text), n[0]


def redact(value: Any, _depth: int = 0, _parent: str = "") -> Any:
    """Strip anything that looks like a credential before it reaches a log/LLM.

    Args:
        value: Any decoded JSON value. Dicts are rebuilt key by key, lists are
            rebuilt element by element, and every other type is returned as-is.
        _depth: Internal recursion counter. Beyond depth 6 the value is handed
            back untouched, so a deeply nested payload cannot recurse forever.
        _parent: Internal; the key this value sat under (for the statKey
            exception below).

    Returns:
        A value of the same shape, with any key in REDACT_KEYS and any lone
        long "value" key replaced by the literal "***REDACTED***". Lists are
        also capped at their first 1000 elements.
    """
    # 목록 상한은 200 이었다. 24시간 5분 원본은 288개라 뒤 88개(약 7시간)가
    # 조용히 잘려, 최근 피크와 마지막 값이 빠진 채 "최대" 가 나갔다
    # (2026-10-07). 응답 크기는 이후 _fit/요약 단계가 맞추므로 여기서는 넉넉히.
    if _depth > 6:
        return value
    if isinstance(value, dict):
        if set(value) == {SOLE_VALUE_KEY} and isinstance(value[SOLE_VALUE_KEY], str) \
                and len(value[SOLE_VALUE_KEY]) >= 24:
            return {SOLE_VALUE_KEY: "***REDACTED***"}
        # stats 응답의 statKey.key 는 지표 이름("gpu|power.used_latest")이지 비밀값이 아니다.
        # 이것까지 가려 같은 키로 온 시계열 두 개(호스트 합계 gpu|power.used_latest 와 카드별
        # gpu:0000:33:00.0|power.used_latest) 중 물은 것을 못 골랐고, 이름 순서로 먼저 온 카드
        # 한 장의 값을 호스트 값으로 냈다(2026-10-16 "esx08 GPU 전력 추이"). 카탈로그
        # (_catalog_for)도 같은 이유로 invoke_api 를 우회하고 있다. 문자열일 때만 예외.
        def keep(k, v):
            return _parent.lower() == "statkey" and k.lower() == "key" and isinstance(v, str)

        # product/licensing/info 의 licenseKey 는 "key" 와 이름이 달라 그대로 나갔다(QA 2026-10-21, "라이선스 할당
        # 현황" 이 원래 경로로 가면 키 원문이 답에 실렸다). 키 모양일 때만 가린다 -- VCF 9 는 이 칸에 라이선스
        # 이름을 넣어 이름까지 REDACTED 가 됐다(QA #49 M1). licenseName 도 키 모양이면 가린다(새면 되돌릴 수 없다).
        # 키 모양이면 뒤쪽만 '*'(license_field_mask -> mask_license_key) -- 메시지·표와 같은 규칙(2026-10-21 사용자 결정).
        def license_mask(k, v):
            if k.lower() not in ("licensekey", "license_key", "licensename", "license_name"):
                return None
            return license_field_mask(v)

        def one(k, v):
            if keep(k, v):
                return v
            if k.lower() in REDACT_KEYS:
                return "***REDACTED***"
            m = license_mask(k, v)
            return m if m is not None else redact(v, _depth + 1, k)
        return {k: one(k, v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, _depth + 1, _parent) for v in value[:1000]]
    return value


class ApiClient:
    """One shared, authenticated httpx session against the product's REST API.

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
                `config.api_timeout` as the per-request timeout, and
                `config.tls_verify()` as httpx's `verify` (True, False, or the
                path to a CA bundle).
        """
        self.config = config
        self._token: Optional[str] = None
        self._lock = asyncio.Lock()
        verify: Any = config.tls_verify()
        self._http = httpx.AsyncClient(
            verify=verify,
            timeout=config.api_timeout,
            follow_redirects=True,
            headers={"Accept": "application/json",
                     "User-Agent": "product-mcp/0.1"},
        )

    async def aclose(self) -> None:
        """Close the underlying httpx client and its connection pool."""
        await self._http.aclose()

    # ------------------------------------------------------------------ auth
    async def _login(self) -> str:
        """Authenticate as the service account and return a session token.

        This is the one method a new product server has to replace: the rest of
        this module (re-authentication, response shaping, size fitting) is
        product independent. The body below is vCenter's -- it POSTs basic-auth
        credentials to each path in SESSION_PATHS and reads the session id out
        of the response. NSX would instead carry basic auth on every request,
        and Operations would call its own token-acquire endpoint.

        Returns:
            The session token, to be sent as the SESSION_HEADER value.

        Raises:
            RuntimeError: When every path in SESSION_PATHS fails. The message
                carries the last transport error, HTTP status, or missing-token
                complaint seen.
        """
        cfg = self.config
        last_error = ""
        # Operations expects the credentials in a JSON body, not basic auth, and
        # returns the token under "token". authSource is omitted here, which
        # means the default LOCAL source; set API_AUTH_SOURCE if the service
        # account lives in LDAP/AD/vIDM instead.
        body = {"username": cfg.api_user, "password": cfg.api_password}
        auth_source = os.getenv("API_AUTH_SOURCE", "").strip()
        if auth_source:
            body["authSource"] = auth_source
        for path in SESSION_PATHS:
            url = f"{cfg.base_url}{path}"
            try:
                response = await self._http.post(
                    url, json=body,
                    headers={"Content-Type": "application/json",
                             "Accept": "application/json"},
                )
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            if response.status_code in (200, 201):
                try:
                    payload = response.json()
                except ValueError:
                    last_error = f"{path}: response was not JSON"
                    continue
                token = payload.get("token") if isinstance(payload, dict) else None
                if isinstance(token, str) and token:
                    log.info("authenticated to %s via %s", cfg.api_host, path)
                    return token
                last_error = f"{path}: no token in response"
            else:
                last_error = f"{path}: HTTP {response.status_code} {response.text[:200]}"
        raise RuntimeError(f"login failed for {cfg.api_host} -- {last_error}")

    async def token(self, force: bool = False) -> str:
        """Return the cached session token, logging in when there is none.

        Args:
            force: When True, drop the cached token first and log in again.
                `send` passes this on its second attempt so an expired session
                is replaced rather than reused.

        Returns:
            A usable session token string.

        Raises:
            RuntimeError: Propagated from `_login` when authentication fails.
        """
        async with self._lock:
            if force:
                self._token = None
            if self._token is None:
                self._token = await self._login()
            return self._token

    async def logout(self) -> None:
        """Best-effort delete of the server-side session, then forget it here.

        Transport errors are swallowed: the local token is cleared either way,
        so a failed logout cannot break shutdown.
        """
        if not self._token:
            return
        try:
            # Operations releases a token by POSTing to token/release with the
            # token carried the same way as any other call.
            await self._http.post(
                f"{self.config.base_url}/suite-api/api/auth/token/release",
                headers={SESSION_HEADER: f"{SESSION_SCHEME} {self._token}",
                         "Accept": "application/json"},
            )
        except httpx.HTTPError:
            pass
        self._token = None

    # --------------------------------------------------------------- request
    async def send(self, prepared: PreparedRequest) -> Tuple[int, Any, Dict[str, str]]:
        """Execute a PreparedRequest, refreshing the session once on 401.

        Args:
            prepared: The request to run, as built by `invoker.build_request`.
                Its method, url, query, body and headers are used as given; the
                session header is added here, and a JSON Content-Type is
                defaulted in whenever there is a body.

        Returns:
            A (status_code, payload, headers) tuple. `payload` is the decoded
            JSON when the response content-type mentions json and it parses,
            and the raw response text otherwise. `headers` is a plain dict of
            the response headers.

        Raises:
            RuntimeError: From `token()` when re-authentication fails.
            httpx.HTTPError: Propagated from the underlying transport.
        """
        for attempt in (1, 2):
            token = await self.token(force=(attempt == 2))
            headers = dict(prepared.headers)
            # Authorization: vRealizeOpsToken <token>
            headers[SESSION_HEADER] = f"{SESSION_SCHEME} {token}"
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
        """Probe configuration, authentication, and one cheap read call.

        Returns:
            A dict that always carries "host", "verify_ssl" and
            "authenticated". If authentication failed it also carries "error"
            and nothing further is attempted. Otherwise it adds
            "appliance_version_status" and, on HTTP 200, the redacted
            "appliance" payload -- or "appliance_version_error" when that probe
            raised.
        """
        info: Dict[str, Any] = {"host": self.config.api_host,
                                "verify_ssl": bool(self.config.api_ca_bundle
                                                   or self.config.api_verify_ssl)}
        try:
            await self.token()
            info["authenticated"] = True
        except Exception as exc:  # noqa: BLE001 - surfaced to the caller as text
            info["authenticated"] = False
            info["error"] = str(exc)
            return info
        try:
            # 뼈대(vCenter)의 /api/appliance/system/version 을 그대로 쓰고 있어 매번 404 였다
            # (brcm-setup check, 2026-10-14). Operations 의 버전은 /api/versions/current 다.
            status, payload, _ = await self.send(
                PreparedRequest(method="GET",
                                url=f"{self.config.base_url}/suite-api/api/versions/current")
            )
            if status == 404:
                # base_url 은 /suite-api 를 붙이지 않은 origin 이다(스펙의 servers 가 붙인다).
                # 버전 경로가 없는 빌드면 도구들이 늘 쓰는 가벼운 읽기 하나로 확인한다.
                status, payload, _ = await self.send(
                    PreparedRequest(method="GET", url=f"{self.config.base_url}/suite-api/api/resources",
                                    query={"pageSize": 1}))
                info["probe_path"] = "/suite-api/api/resources?pageSize=1"
            info["appliance_version_status"] = status
            if status == 200:
                info["appliance"] = redact(payload)
        except Exception as exc:  # noqa: BLE001
            info["appliance_version_error"] = str(exc)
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

    A vCenter list response repeats every key on every element. At a 2,000-char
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
        # 뼈대 시절 문구는 product_describe_api 를 안내했는데, 이 서버의 tool 은
        # ops_* 이고 lean 배포에는 search/describe 가 아예 없다. 모델이 없는
        # tool 을 찾아 헤매지 않도록 사용자에게 할 말만 적는다.
        out["_note"] = (f"showing {len(kept_rows)} of {len(rows)} rows. Tell the "
                        "user the total and show these rows; offer to narrow by "
                        "name, kind, severity or period.")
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
            "_note": (f"showing {len(kept)} of {len(payload)} items. Tell the "
                      "user the total and show these items; offer to narrow by "
                      "name, kind, severity or period."),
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


# statKey 에는 단위가 없다. 그래서 모델이 "(GB)" 를 지어냈다(HANDOFF 3절).
# 아는 것만 붙인다 -- 모르면 아무 말도 하지 않는 편이 낫다.
# 좁은 것부터 본다: timeRemaining 은 diskspace 안에 들어 있어서, 순서가
# 반대면 "남은 날짜" 가 GB 로 나온다.
_UNITS = (
    ("timeremaining", "days"),
    # 네트워크 처리량은 KBps(Operations "Network|Usage Rate"). usage_average 의 % 보다 먼저 본다.
    ("net|usage", "KBps"), ("net|received", "KBps"), ("net|transmitted", "KBps"),
    # virtualDisk 의 read/write_average 는 처리량(KBps), numberRead/WriteAveraged 는 IOPS -- 단위가 "-" 로 나가
    # 24.21 이 무엇인지 알 수 없었다(#589).
    # virtualDisk read/write_average is throughput, number…Averaged is IOPS; "-" left 24.21 unreadable (#589).
    ("virtualdisk|write_average", "KBps"), ("virtualdisk|read_average", "KBps"),
    ("numberwriteaveraged", "IOPS"), ("numberreadaveraged", "IOPS"),
    ("readypct", "%"),
    ("usedspacepct", "%"),      # capacity|usedSpacePct (데이터스토어 사용률, 사용 / 총용량)
    ("demandpct", "%"),
    ("usagepct", "%"),          # cpu|capacity_usagepct_average (9.1.1 CPU 사용률)
    ("utilization", "%"),       # gpu|utilization_average (GPU Compute Utilization)
    ("gpu|power.used", "W"),    # GPU Power Used (Watt). gpu 접두어로 다른 지표에 안 붙게
    ("|temperature", "C"),      # gpu:<PCI>|temperature_average
    ("gpu|total_memory", "KB"), # GPU Total Memory (KB)
    ("gpu|mem.used", "KB"),     # GPU Memory Used (KB)
    ("usage_average", "%"),
    ("|usage", "%"),
    ("latency", "ms"),
    ("throughput", "KBps"),
    ("iops", "IOPS"),
    ("freespace", "GB"),
    ("diskspace", "GB"),
    ("capacity|used_space", "GB"),   # 데이터스토어 사용량(vCenter "사용됨" 기준)
)


def unit_of(stat_key: Any) -> str:
    """이 지표의 단위. 아는 것만 돌려주고, 모르면 빈 문자열이다.

    Args:
        stat_key: Operations 의 statKey 문자열.

    Returns:
        "%", "ms", "GB" 같은 단위 또는 "".
    """
    low = str(stat_key or "").lower()
    for needle, unit in _UNITS:
        if needle in low:
            return unit
    return ""


def summarize_timeseries(payload: Any) -> Any:
    """VCF Operations stats 시계열 응답을 요약 레코드로 접는다.

    stats 응답은 리소스마다 수십~수백 개의 데이터 포인트를 준다. 그대로
    내보내면 응답 크기 상한을 훌쩍 넘는다("지난 일주일"이면 168포인트,
    "6개월"이면 수천). 그래서 리소스·지표마다 한 줄로 요약한다:

        { resourceId, statKey, points, avg, min, max, first, last, latest }

    구조:
        values[] -> stat-list -> stat[] -> { statKey.key, data[], timestamps[] }

    stats 모양이 아니면(다른 응답) payload 를 그대로 통과시킨다.

    Args:
        payload: invoke_api 가 받은 원본 응답.

    Returns:
        리소스×지표별 요약 레코드의 리스트, 또는 원본 그대로.
    """
    if not isinstance(payload, dict) or "values" not in payload:
        return payload
    values = payload.get("values")
    if not isinstance(values, list):
        return payload
    rows = []
    for v in values:
        if not isinstance(v, dict):
            continue
        rid = v.get("resourceId")
        stat_list = v.get("stat-list", {})
        stats = stat_list.get("stat", []) if isinstance(stat_list, dict) else []
        for s in stats:
            if not isinstance(s, dict):
                continue
            key = s.get("statKey", {})
            key = key.get("key") if isinstance(key, dict) else key
            data = [x for x in (s.get("data") or []) if isinstance(x, (int, float))]
            row = {"statKey": key}
            unit = unit_of(key)
            if unit:
                row["unit"] = unit
            if rid is not None:
                row["resourceId"] = rid
            if data:
                n = len(data)
                row["points"] = n
                row["avg"] = round(sum(data) / n, 2)
                row["min"] = round(min(data), 2)
                row["max"] = round(max(data), 2)
                row["first"] = round(data[0], 2)
                row["last"] = round(data[-1], 2)
            rows.append(row)
    return rows if rows else payload


def flatten_operations(payload: Any) -> Any:
    """VCF Operations 의 중첩 응답을 사람이 읽을 수 있는 평평한 행으로 편다.

    Operations 는 vCenter 와 응답 모양이 근본적으로 다르다. 목록이 최상위
    리스트가 아니라 {"resourceList": [...]} 처럼 래퍼 키 안에 있고, 각 항목의
    이름·종류·상태가 여러 겹 안에 흩어져 있다:

        resourceKey.name            -> name
        resourceKey.resourceKindKey -> kind
        resourceKey.adapterKindKey  -> adapter
        resourceStatusStates[0].resourceState -> state
        resourceHealth              -> health (이미 최상위)
        identifier                  -> id (이미 최상위)

    이걸 펴 두지 않으면 select("name") 도 sort 도 그 값을 찾지 못한다(최상위만
    보기 때문). 실환경에서 "가상 머신 목록"이 205개를 가져오고도 이름을 한 줄도
    못 보여준 것이 이 때문이었다.

    Operations 응답이 아닌 것(다른 엔드포인트, 이미 평평한 것)은 그대로
    통과시킨다 -- resourceList / alertList 같은 알려진 래퍼가 있고 그 항목이
    Operations 모양일 때만 편다.

    Args:
        payload: invoke_api 가 받은 원본 응답(보통 dict).

    Returns:
        래퍼 안 리스트를 평평한 레코드 리스트로 바꾼 것. Operations 모양이
        아니면 payload 를 그대로 돌려준다.
    """
    # Operations 목록 응답의 알려진 래퍼 키. 값이 리스트이면 그것이 본문이다.
    WRAPPERS = ("resourceList", "alerts", "alertList", "symptomList",
                "recommendations", "adapterInstancesInfoDto", "adapterKind",
                "resourceStateList")

    def flatten_resource(item):
        """resource 한 건을 평평한 레코드로. 유용한 필드만 위로 끌어올린다."""
        if not isinstance(item, dict):
            return item
        flat = {}
        key = item.get("resourceKey")
        if isinstance(key, dict):
            if key.get("name") is not None:
                flat["name"] = key["name"]
            if key.get("resourceKindKey") is not None:
                flat["kind"] = key["resourceKindKey"]
            if key.get("adapterKindKey") is not None:
                flat["adapter"] = key["adapterKindKey"]
        if item.get("identifier") is not None:
            flat["id"] = item["identifier"]
        if item.get("resourceHealth") is not None:
            flat["health"] = item["resourceHealth"]
        states = item.get("resourceStatusStates")
        if isinstance(states, list) and states and isinstance(states[0], dict):
            st = states[0]
            if st.get("resourceState") is not None:
                flat["state"] = st["resourceState"]
            if st.get("resourceStatus") is not None:
                flat["status"] = st["resourceStatus"]
        # 아무 것도 못 끌어올렸으면(모양이 다르면) 원본을 그대로 둔다 -- 조용히
        # 정보를 버리지 않기 위해.
        return flat if flat else item

    def flatten_alert(item):
        """alert 한 건을 평평하게. 이름·심각도·상태·시각만 위로."""
        if not isinstance(item, dict):
            return item
        flat = {}
        if item.get("alertDefinitionName") is not None:
            flat["alert"] = item["alertDefinitionName"]
        if item.get("alertLevel") is not None:
            flat["criticality"] = item["alertLevel"]
        if item.get("status") is not None:
            flat["status"] = item["status"]
        if item.get("alertImpact") is not None:
            flat["impact"] = item["alertImpact"]
        # startTimeUTC 는 밀리초 epoch. 사람이 읽게 ISO 문자열로.
        ts = item.get("startTimeUTC")
        if isinstance(ts, (int, float)) and ts > 0:
            import datetime as _dt
            # epoch(ms, UTC) 를 한국 시간(KST=UTC+9)으로. 한국 사용자가 읽는
            # 화면이므로 UTC 그대로 두면 9시간 어긋나 보인다.
            kst = _dt.datetime.fromtimestamp(
                ts / 1000, _dt.timezone.utc) + _dt.timedelta(hours=9)
            flat["startTime"] = kst.strftime("%Y-%m-%d %H:%M KST")
            # 원시 epoch 도 남긴다 -- 연결 끊김 원인 질문이 앞뒤 1시간 창과
            # 지속 시간을 계산한다. 알림 목록은 ALERT_COLUMNS 로 열을 고르므로
            # 사용자에게 보이지 않는다.
            flat["startMs"] = ts
        cancel = item.get("cancelTimeUTC")
        if isinstance(cancel, (int, float)) and cancel > 0:
            flat["cancelMs"] = cancel
        if item.get("resourceId") is not None:
            flat["resourceId"] = item["resourceId"]
        # 조치 상태(OPEN/ASSIGNED/SUSPENDED…)와 담당자 -- "이슈와 조치 현황" 요약이
        # 센다(2026-10-08 질문 17). 목록은 ALERT_COLUMNS 로 열을 고르므로 안 보인다.
        if item.get("controlState") is not None:
            flat["control"] = item["controlState"]
        if item.get("ownerName"):
            flat["owner"] = item["ownerName"]
        return flat if flat else item

    if not isinstance(payload, dict):
        return payload
    for wrapper in WRAPPERS:
        body = payload.get(wrapper)
        if isinstance(body, list):
            # resource 계열이면 필드를 끌어올리고, 그 외 래퍼는 항목이 이미
            # 평평하다고 보고 그대로 리스트만 벗겨 낸다.
            if wrapper == "resourceList":
                return [flatten_resource(x) for x in body]
            if wrapper in ("alerts", "alertList"):
                return [flatten_alert(x) for x in body]
            return [x for x in body if isinstance(x, dict)] or body
    return payload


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
        after them; "desc" reverses the whole ordering.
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

