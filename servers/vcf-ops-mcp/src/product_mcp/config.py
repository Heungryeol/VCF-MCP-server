"""Runtime configuration for a product MCP server.

All settings come from environment variables because VCF Automation's
Private AI Services can only pass *static* headers to a remote MCP server --
it cannot inject per-user credentials. Credentials therefore live on the
server side (Kubernetes Secret / Docker secret), never in the MCP transport.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, List, Optional


_HOSTNAME = re.compile(r"^[A-Za-z0-9._\-\[\]:]+$")


def _clean_host(raw: str) -> str:
    """Accept 'https://vcsa/', 'vcsa', 'vcsa:443' -- reject nothing here.

    Args:
        raw: The raw API_HOST value, possibly carrying a scheme or a path.

    Returns:
        The bare host (or host:port), with scheme and path stripped.
    """
    host = raw.strip()
    if "://" in host:
        host = host.split("://", 1)[1]
    return host.split("/", 1)[0].strip()


def _bool(name: str, default: bool = False) -> bool:
    """Read an environment variable as a boolean flag.

    Args:
        name: Environment variable to read.
        default: Value used when the variable is not set at all.

    Returns:
        True when the value is one of 1/true/yes/on, case-insensitively;
        False for anything else.
    """
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    """Read an environment variable as an int, tolerating junk.

    Args:
        name: Environment variable to read.
        default: Value used when the variable is unset, empty, or not a
            valid integer.

    Returns:
        The parsed integer, or ``default``. Never raises.
    """
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default

# 글자 상한은 "기준 모델 길이"(기본 16384 토큰, 지금 16K 판)의 값으로 적고, vLLM --max-model-len 이 바뀌면(BRCM_MAX_MODEL_LEN)
# 읽는 곳에서 그 비율만큼 곱한다 -- 28개 상한을 손으로 고치지 않게(#990, 관리자 결정 12-09 A 안). 값이 없거나 기준과 같으면
# 배율 1 이라 지금 설정 그대로다. 배율은 1~8 로 자른다 -- 키우기만 한다(작은 모델은 profile 4k 가 맡는다; 0.25 까지 줄이게 두었더니
# Ops 상한 375 에서 답 16개 중 10개가 상한을 넘었고, 4k profile 값에 4096 을 넣으면 두 번 줄어 모든 상한이 300 이 됐다 -- R999 P2-1).
# 0·음수(꺼짐·"기본 사용" 표시)는 곱하지 않는다. 같은 규칙의 사본이 제품마다·게이트웨이에 있다(제품은 서로 import 하지 않는다).
# Character caps are written for the base model length (16384 tokens by default, today's 16K build) and multiplied where
# read when vLLM's --max-model-len changes (BRCM_MAX_MODEL_LEN), so 28 caps are not edited by hand (#990, decision A).
# Unset or equal to the base: factor 1, today's values byte for byte. The factor is clipped to 1-8 -- it only grows
# (small models are the 4k profile's job: shrinking to 0.25 left Ops at 375 with 10 of 16 answers over it, and 4096 on
# top of the 4k profile values shrank twice, every cap 300 -- R999 P2-1). Zero or negative is not multiplied.
def _model_scale() -> float:
    try:
        top = int(os.getenv("BRCM_MAX_MODEL_LEN", "") or 0)
        base = int(os.getenv("BRCM_BASE_MODEL_LEN", "") or 16384)
    except ValueError:
        return 1.0
    if top <= 0 or base <= 0:
        return 1.0
    return min(8.0, max(1.0, top / base))


def _scaled(value: int) -> int:
    f = _model_scale()
    if value <= 0 or f == 1.0:
        return value
    return int(round(value * f))


def _list(name: str) -> List[str]:
    """Read an environment variable as a comma-separated list.

    Args:
        name: Environment variable to read.

    Returns:
        The non-empty, whitespace-stripped items; an empty list when unset.
    """
    raw = os.getenv(name, "")
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass
class Config:
    """Every runtime setting of the server, in one place.

    Built by :meth:`from_env` at startup and then treated as read-only. The
    fields below carry their own inline comments; the defaults are the safe
    ones (read-only, TLS verification on, approvals off).
    """

    # ---- target product API connection -------------------------------------------------
    api_host: str = ""                 # FQDN or IP, no scheme
    api_user: str = ""
    api_password: str = ""
    api_verify_ssl: bool = True
    api_ca_bundle: Optional[str] = None
    api_timeout: float = 60.0

    # ---- OpenAPI spec source ------------------------------------------------
    # A file, a directory of files, or an https URL. Directory is preferred:
    # drop every VCF component spec in it and all of them get indexed.
    spec_source: str = "/opt/specs"

    # ---- MCP transport ------------------------------------------------------
    transport: str = "http"           # "http" (Streamable HTTP) | "sse" | "stdio"
    host: str = "0.0.0.0"
    port: int = 8080
    path: str = "/mcp"                # SSE transport also exposes /sse
    stateless_http: bool = True       # False makes the server issue Mcp-Session-Id
    # Human approval for writes. confirm=true is the MODEL saying yes; this
    # is a person saying yes, on the server, where the model cannot reach.
    require_approval: bool = False
    approval_dir: str = "/etc/product-mcp/approvals"
    approval_timeout: float = 60.0

    # ---- MCP server-side auth (static token from Private AI Services) -------
    api_token: Optional[str] = None
    api_token_header: str = "Authorization"
    api_token_scheme: str = "Apikey"  # VCF Automation's documented example

    # ---- Safety -------------------------------------------------------------
    read_only: bool = True            # secure by default: only GET is allowed
    usage_examples: bool = True       # English "ask this / call that" in describe

    # vSphere SDK 경로. REST가 못 하는 전수 속성 질의(Tools, 스냅샷 등)만 맡는다.
    # 기본값은 꺼짐: pyVmomi 의존성이 없는 배포에서도 서버가 그대로 뜬다.

    # "이 VM" 처럼 이름 없이 가리키는 말을 서버가 직전 객체로 풀어줄지.
    # session = 요청마다 다른 대화 식별자가 있을 때만 (기본, 격리됨)
    # global  = 식별자가 없어도 전역 슬롯 하나 사용 (단일 사용자 데모 전용)
    # off     = 사용하지 않음

    # 이름으로 부른 객체 하나를 프로필 한 장으로 정리해서 돌려줄지.
    # 원본을 그대로 주면 잘릴 때 CPU 와 메모리부터 사라진다.
    # 바이트와 MiB 옆에 GB 환산을 같이 넣을지.
    readable_units: bool = True
    # 한 대화가 이만큼 무거워지면 새 대화를 권하는 문구를 한 번 붙인다.
    # 실환경에서 다섯에서 여섯 턴째에 턴이 통째로 죽는 것을 반복해서 봤다.
    # 그래서 넷째 턴에 알린다. 벽에 부딪히기 한 턴 전이다.
    #
    # 고객이 즉석에서 묻는 자리에서는 대본을 미리 짤 수 없다. 언제 끊을지
    # 서버가 알려주는 것이 유일한 방법이다. 늦게 알리면 소용이 없어서,
    # 크기와 턴 수 중 먼저 닿는 쪽으로 잡는다. 둘 다 관측에 근거한 값이고
    # 환경마다 다를 수 있다. 0 이면 끄기.
    require_confirm: bool = True      # mutating calls need confirm=True
    denied_path_patterns: List[str] = field(default_factory=list)
    allowed_path_patterns: List[str] = field(default_factory=list)

    # ---- Response shaping ---------------------------------------------------
    # 플랫폼이 잘라내는 지점은 3KB 부근이다. 이 값은 wire_len 기준, 즉
    # 실제로 전선에 나가는 들여쓴 JSON 기준으로 센다. 예전 1500 은 압축
    # JSON 을 재던 시절의 값이라 지금 기준으로는 예산을 절반으로 깎는다.
    max_response_chars: int = 2_800
    max_search_results: int = 25
    max_schema_depth: int = 4
    # 이름 없이 검색으로 컬렉션을 고를 때, 1등 점수가 이 값 미만이면 고르지
    # 않고 "처리하지 못했다" 고 답한다. 실제 Operations 명세에서 잰 값
    # (2026-10-08): 맞힌 질문은 103~177("라이선스 정보", "수집기 목록"),
    # 틀린 질문은 34~74("백업 상태" -> node status, "호스트 펌웨어 버전" ->
    # 감사 로그). 0 이면 끈다(점수 규모가 다른 합성 명세 테스트용).
    min_search_score: float = 0

    # Re-encode list results as columns+rows to fit more records in the cap.
    # Turn off if a platform cannot read the columnar shape.
    compact_lists: bool = True

    # Flat scalar tool parameters only. Some tool-calling stacks (Private AI
    # Services among them) cannot express anyOf/null unions or nested object
    # parameters, and silently fail to call any tool that has one.
    simple_schema: bool = True
    # 4K 모델에 붙일 때는 tool 9개의 스키마만으로 창의 절반이 나간다.
    # True 면 읽기 tool 셋만 내보낸다(server.py 의 LEAN_TOOLS).
    lean_tools: bool = False
    # 문서 코퍼스(the docs tooling 의 corpus.sqlite) 경로. 비어 있으면 문서 질문은 전처럼
    # 주제 게이트가 vCenter MCP 로 안내한다 -- vCenter MCP 와 합친 뒤에는 비워서 끈다
    # (두 서버가 같은 문서 질문에 따로 답하지 않게).
    docs_db: str = ""
    # 추이 답에 붙이는 그래프: "mermaid"(Open WebUI 가 그림으로 보임) 또는 "off"(표와 스파크라인만).
    trend_chart: str = "mermaid"
    # 목록 답의 "나머지 보여줘"(paging.py). False 면 잘린 행을 맡기지 않는다.
    paging: bool = True

    @classmethod
    def from_env(cls) -> "Config":
        """Build a Config from the process environment.

        Each field falls back to its dataclass default when the matching
        variable is unset, so an empty environment still yields an object --
        one that :meth:`validate` will then complain about.

        Returns:
            A new Config populated from the API_* and MCP_* variables.
        """
        return cls(
            api_host=_clean_host(os.getenv("API_HOST", "")),
            api_user=os.getenv("API_USER", ""),
            api_password=os.getenv("API_PASSWORD", ""),
            api_verify_ssl=_bool("API_VERIFY_SSL", True),
            api_ca_bundle=os.getenv("API_CA_BUNDLE") or None,
            api_timeout=float(os.getenv("API_TIMEOUT", "60")),
            spec_source=os.getenv("API_SPEC_SOURCE", "/opt/specs"),
            transport=os.getenv("MCP_TRANSPORT", "http"),
            stateless_http=_bool("MCP_STATELESS", True),
            require_approval=_bool("API_REQUIRE_APPROVAL", False),
            approval_dir=os.getenv("API_APPROVAL_DIR", "/etc/product-mcp/approvals"),
            approval_timeout=float(os.getenv("API_APPROVAL_TIMEOUT", "60") or 60),
            host=os.getenv("MCP_HOST", "0.0.0.0"),
            port=_int("MCP_PORT", 8080),
            path=os.getenv("MCP_PATH", "/mcp"),
            api_token=os.getenv("MCP_API_TOKEN") or None,
            api_token_header=os.getenv("MCP_API_TOKEN_HEADER", "Authorization"),
            api_token_scheme=os.getenv("MCP_API_TOKEN_SCHEME", "Apikey"),
            read_only=_bool("API_READ_ONLY", True),
            require_confirm=_bool("API_REQUIRE_CONFIRM", True),
            denied_path_patterns=_list("API_DENY_PATHS"),
            allowed_path_patterns=_list("API_ALLOW_PATHS"),
            max_response_chars=_scaled(_int("API_MAX_RESPONSE_CHARS", 2_800)),
            max_search_results=_int("API_MAX_SEARCH_RESULTS", 25),
            min_search_score=_int("API_MIN_SEARCH_SCORE", 100),
            max_schema_depth=_int("API_MAX_SCHEMA_DEPTH", 4),
            simple_schema=_bool("MCP_SIMPLE_SCHEMA", True),
            lean_tools=_bool("MCP_LEAN_TOOLS", False),
            docs_db=os.getenv("API_DOCS_DB", "").strip(),
            trend_chart=(os.getenv("API_TREND_CHART", "mermaid").strip().lower() or "mermaid"),
            paging=_bool("API_PAGING", True),
            compact_lists=_bool("API_COMPACT_LISTS", True),
            usage_examples=_bool("API_USAGE_EXAMPLES", True),
            readable_units=_bool("API_READABLE_UNITS", True),
        )

    def validate(self) -> List[str]:
        """Check the settings that would otherwise fail obscurely later.

        Covers the API host shape, the credentials, the approval directory's
        existence and permissions, the transport name and the CA bundle path.

        Returns:
            One human-readable problem per entry; an empty list means the
            configuration is usable. Nothing is raised -- the caller decides
            what is fatal.
        """
        problems = []
        if not self.api_host:
            problems.append("API_HOST is not set")
        elif not _HOSTNAME.match(self.api_host):
            problems.append(
                f"API_HOST {self.api_host!r} is not a bare hostname or IP "
                "(drop any scheme, path, or port-with-path)"
            )
        if not self.api_user or not self.api_password:
            problems.append("API_USER / API_PASSWORD are not set")
        if self.require_approval:
            if not os.path.isdir(self.approval_dir):
                problems.append(
                    f"API_REQUIRE_APPROVAL is on but {self.approval_dir} does not "
                    f"exist. Create it as root-owned 0755 so the service can read "
                    f"it but not write to it, or writes will always be refused.")
            elif os.access(self.approval_dir, os.W_OK):
                # Not fatal -- but if this process can create markers, it can
                # approve its own writes, and the gate is decoration.
                problems.append(
                    f"{self.approval_dir} is writable by the service account; "
                    f"only root may approve. chown root:root and chmod 0755.")
            if self.approval_timeout < 5:
                problems.append(
                    f"API_APPROVAL_TIMEOUT={self.approval_timeout} is too short "
                    f"for a person to react; use at least 5 seconds.")
        if self.transport not in {"http", "sse", "stdio"}:
            problems.append(f"unsupported MCP_TRANSPORT: {self.transport}")
        # Without this check the missing file surfaces as a bare
        # FileNotFoundError from deep inside httpx's SSL setup, with no clue
        # which path was wrong or why the service is crash-looping.
        # Skipped when verification is explicitly off -- see tls_verify().
        if not self.api_verify_ssl:
            return problems
        if self.api_ca_bundle and not os.path.exists(self.api_ca_bundle):
            problems.append(
                f"API_CA_BUNDLE points at {self.api_ca_bundle!r}, which does not "
                "exist. Put the vCenter issuing CA there, or comment out "
                "API_CA_BUNDLE to use the system trust store."
            )
        if self.api_ca_bundle and os.path.isdir(self.api_ca_bundle):
            problems.append(
                f"API_CA_BUNDLE {self.api_ca_bundle!r} is a directory; it must be "
                "a PEM file."
            )
        return problems

    @property
    def base_url(self) -> str:
        """The https:// origin of the product API, built from `api_host`.

        VCF Operations serves everything under /suite-api, so append it here.
        The token-acquire endpoint and all resource paths hang off this."""
        return f"https://{self.api_host}"

    def tls_verify(self) -> Any:
        """What to hand httpx as `verify`.

        An explicit API_VERIFY_SSL=false wins over a configured CA bundle. The
        old precedence (bundle first) meant that turning verification off did
        nothing while a stale API_CA_BUNDLE line was still in the env file --
        the service kept crash-looping on a path the operator thought they had
        just disabled.

        Returns:
            False to disable verification, the CA bundle path when one is
            configured, or True for the system trust store.
        """
        if not self.api_verify_ssl:
            return False
        return self.api_ca_bundle or True
