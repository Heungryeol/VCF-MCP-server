"""Runtime configuration for the NSX MCP server.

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
        raw: The raw NSX_HOST value, possibly carrying a scheme or a path.

    Returns:
        The bare host (or host:port), with scheme and path stripped.
    """
    host = raw.strip()
    if "://" in host:
        host = host.split("://", 1)[1]
    return host.split("/", 1)[0].strip()



HANDOFF_DEFAULT = "/var/lib/mcp-shared"


def _handoff_dir() -> str:
    """MCP_HANDOFF_DIR, or the installer's shared directory when it exists.

    The env line was easy to forget on an upgrade (install.sh leaves an
    existing env file alone), and without it "나머지 보여줘" after the other
    server's answer came back as "이어서 보여줄 내용이 없습니다"
    (2026-10-07). An empty value turns the hand-off off explicitly.
    """
    if "MCP_HANDOFF_DIR" in os.environ:
        return os.environ["MCP_HANDOFF_DIR"].strip()
    return HANDOFF_DEFAULT if os.path.isdir(HANDOFF_DEFAULT) else ""


def _kb_mode(raw: str) -> str:
    """Normalise NSX_KB_MODE: builtin (default, aliases on/internal) or
    external (aliases off/platform/none)."""
    value = (raw or "").strip().lower()
    if value in ("external", "off", "platform", "none", "false", "0"):
        return "external"
    return "builtin"

def _chart_mode(raw: str) -> str:
    """NSX_TOPOLOGY_CHART -> mermaid | text | off (true/false are aliases)."""
    value = (raw or "").strip().lower()
    if value in ("", "1", "true", "yes", "on", "mermaid"):
        return "mermaid"
    if value in ("0", "false", "no", "off", "none", "table"):
        return "off"
    if value in ("text", "tree", "ascii"):
        return "text"
    return "mermaid"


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

    # ---- NSX manager connection --------------------------------------------
    nsx_host: str = ""                 # FQDN or VIP, no scheme
    nsx_user: str = ""
    nsx_password: str = ""
    # "basic"   : credentials on every request. Works out of the box.
    # "session" : POST /api/session/create, then carry the cookie and the CSRF
    #             token. The only way in once basic auth has been hardened off.
    auth_mode: str = "basic"
    nsx_verify_ssl: bool = True
    nsx_ca_bundle: Optional[str] = None
    nsx_timeout: float = 60.0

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
    approval_dir: str = "/etc/nsx-mcp/approvals"
    approval_timeout: float = 60.0

    # ---- MCP server-side auth (static token from Private AI Services) -------
    api_token: Optional[str] = None
    api_token_header: str = "Authorization"
    api_token_scheme: str = "Apikey"  # VCF Automation's documented example

    # ---- Safety -------------------------------------------------------------
    read_only: bool = True            # secure by default: only GET is allowed
    usage_examples: bool = True       # English "ask this / call that" in describe

    # Put a GB figure next to bytes and MiB.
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

    # Re-encode list results as columns+rows to fit more records in the cap.
    # Turn off if a platform cannot read the columnar shape.
    compact_lists: bool = True

    # Flat scalar tool parameters only. Some tool-calling stacks (Private AI
    # Services among them) cannot express anyOf/null unions or nested object
    # parameters, and silently fail to call any tool that has one.
    simple_schema: bool = True

    # ---- Lean tool set and conversation memory ------------------------------
    # MCP_LEAN_TOOLS=true serves nsx_query and nsx_server_info only: the
    # read-only demo needs nothing else, and the write-flow schemas cost
    # the model tokens on every turn.
    lean_tools: bool = False
    # Private AI Services opens a new MCP session on every turn, so the
    # "show the rest" paging memory is keyed globally (one user at a time).
    turn_memory_ttl: float = 600.0
    # Pages are cut to this many rows for the model to lay out in Korean.
    page_rows: int = 15

    # ---- Documents (knowledge base) -----------------------------------------
    kb_source: str = ""                # NSX_KB_SOURCE; empty = feature off
    # builtin: documents are answered from the tars above. external: the
    # tars are left unread and a documentation question comes back as a
    # redirect to the knowledge base attached on the platform (PAIS vector
    # DB), never as an inventory answer. NSX_KB_MODE; on/off are aliases.
    kb_mode: str = "builtin"
    # NSX_KB_FIRST=digest: an article's first page is the related-KB digest (kb.KnowledgeBase.digest);
    # "full" (default) is the article's own first page.
    kb_first: str = "full"
    # Directory both MCP servers on the VM can write their "I answered last"
    # note into (MCP_HANDOFF_DIR); empty = no hand-off.
    handoff_dir: str = ""
    kb_min_score: float = 12.0
    kb_response_chars: int = 0         # 0 = max_response_chars
    kb_translate: str = "all"          # kb | all | none
    # "NSX 토폴로지 그려줘": "mermaid" = a ```mermaid chart (the Open WebUI
    # draws it), "text" = the same tree in box-drawing characters (for a chat
    # that shows mermaid as source, such as the PAIS Playground), "off" =
    # the gateways-and-segments table (a 4k profile). NSX_TOPOLOGY_CHART;
    # true/false are aliases of mermaid/off.
    topology_chart: str = "mermaid"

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
            nsx_host=_clean_host(os.getenv("NSX_HOST", "")),
            nsx_user=os.getenv("NSX_USER", ""),
            nsx_password=os.getenv("NSX_PASSWORD", ""),
            nsx_verify_ssl=_bool("NSX_VERIFY_SSL", True),
            nsx_ca_bundle=os.getenv("NSX_CA_BUNDLE") or None,
            nsx_timeout=float(os.getenv("NSX_TIMEOUT", "60")),
            auth_mode=(os.getenv("NSX_AUTH_MODE", "basic") or "basic").strip().lower(),
            spec_source=os.getenv("NSX_SPEC_SOURCE", "/opt/specs"),
            transport=os.getenv("MCP_TRANSPORT", "http"),
            stateless_http=_bool("MCP_STATELESS", True),
            require_approval=_bool("NSX_REQUIRE_APPROVAL", False),
            approval_dir=os.getenv("NSX_APPROVAL_DIR", "/etc/nsx-mcp/approvals"),
            approval_timeout=float(os.getenv("NSX_APPROVAL_TIMEOUT", "60") or 60),
            host=os.getenv("MCP_HOST", "0.0.0.0"),
            port=_int("MCP_PORT", 8080),
            path=os.getenv("MCP_PATH", "/mcp"),
            api_token=os.getenv("MCP_API_TOKEN") or None,
            api_token_header=os.getenv("MCP_API_TOKEN_HEADER", "Authorization"),
            api_token_scheme=os.getenv("MCP_API_TOKEN_SCHEME", "Apikey"),
            read_only=_bool("NSX_READ_ONLY", True),
            require_confirm=_bool("NSX_REQUIRE_CONFIRM", True),
            denied_path_patterns=_list("NSX_DENY_PATHS"),
            allowed_path_patterns=_list("NSX_ALLOW_PATHS"),
            max_response_chars=_scaled(_int("NSX_MAX_RESPONSE_CHARS", 2_800)),
            max_search_results=_int("NSX_MAX_SEARCH_RESULTS", 25),
            max_schema_depth=_int("NSX_MAX_SCHEMA_DEPTH", 4),
            simple_schema=_bool("MCP_SIMPLE_SCHEMA", True),
            lean_tools=_bool("MCP_LEAN_TOOLS", False),
            turn_memory_ttl=float(os.getenv("NSX_TURN_MEMORY_TTL", "600") or 600),
            page_rows=_int("NSX_PAGE_ROWS", 15),
            kb_source=os.getenv("NSX_KB_SOURCE", ""),
            kb_first=os.getenv("NSX_KB_FIRST", "full").strip().lower(),
            kb_mode=_kb_mode(os.getenv("NSX_KB_MODE", "")),
            handoff_dir=_handoff_dir(),
            kb_min_score=float(os.getenv("NSX_KB_MIN_SCORE", "12") or 12),
            kb_response_chars=_scaled(_int("NSX_KB_RESPONSE_CHARS", 0)),
            kb_translate=(os.getenv("NSX_KB_TRANSLATE", "all") or "all").strip().lower(),
            topology_chart=_chart_mode(os.getenv("NSX_TOPOLOGY_CHART", "")),
            compact_lists=_bool("NSX_COMPACT_LISTS", True),
            usage_examples=_bool("NSX_USAGE_EXAMPLES", True),
            readable_units=_bool("NSX_READABLE_UNITS", True),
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
        if not self.nsx_host:
            problems.append("NSX_HOST is not set")
        elif not _HOSTNAME.match(self.nsx_host):
            problems.append(
                f"NSX_HOST {self.nsx_host!r} is not a bare hostname or IP "
                "(drop any scheme, path, or port-with-path)"
            )
        if not self.nsx_user or not self.nsx_password:
            problems.append("NSX_USER / NSX_PASSWORD are not set")
        if self.auth_mode not in {"basic", "session"}:
            problems.append(
                f"NSX_AUTH_MODE {self.auth_mode!r} is neither 'basic' nor "
                "'session'")
        if self.require_approval:
            if not os.path.isdir(self.approval_dir):
                problems.append(
                    f"NSX_REQUIRE_APPROVAL is on but {self.approval_dir} does not "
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
                    f"NSX_APPROVAL_TIMEOUT={self.approval_timeout} is too short "
                    f"for a person to react; use at least 5 seconds.")
        if self.transport not in {"http", "sse", "stdio"}:
            problems.append(f"unsupported MCP_TRANSPORT: {self.transport}")
        # Without this check the missing file surfaces as a bare
        # FileNotFoundError from deep inside httpx's SSL setup, with no clue
        # which path was wrong or why the service is crash-looping.
        # Skipped when verification is explicitly off -- see tls_verify().
        if not self.nsx_verify_ssl:
            return problems
        if self.nsx_ca_bundle and not os.path.exists(self.nsx_ca_bundle):
            problems.append(
                f"NSX_CA_BUNDLE points at {self.nsx_ca_bundle!r}, which does not "
                "exist. Put the NSX manager's issuing CA there, or comment out "
                "NSX_CA_BUNDLE to use the system trust store."
            )
        if self.nsx_ca_bundle and os.path.isdir(self.nsx_ca_bundle):
            problems.append(
                f"NSX_CA_BUNDLE {self.nsx_ca_bundle!r} is a directory; it must be "
                "a PEM file."
            )
        return problems

    @property
    def base_url(self) -> str:
        """The https:// origin of the NSX manager, built from `nsx_host`."""
        return f"https://{self.nsx_host}"

    def tls_verify(self) -> Any:
        """What to hand httpx as `verify`.

        An explicit NSX_VERIFY_SSL=false wins over a configured CA bundle. The
        old precedence (bundle first) meant that turning verification off did
        nothing while a stale NSX_CA_BUNDLE line was still in the env file --
        the service kept crash-looping on a path the operator thought they had
        just disabled.

        Returns:
            False to disable verification, the CA bundle path when one is
            configured, or True for the system trust store.
        """
        if not self.nsx_verify_ssl:
            return False
        return self.nsx_ca_bundle or True
