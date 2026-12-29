"""Runtime configuration for the vCenter MCP server.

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


# The lowest VC_MAX_RESPONSE_CHARS every answer is known to keep. A table never gives up its last row, the line above it or the way to
# the rest (ToolService._fit, no less than 300 characters of data), and the three alone are up to 984 characters in the demo.
LEAST_RESPONSE_CHARS = 1_000
_HOSTNAME = re.compile(r"^[A-Za-z0-9._\-\[\]:]+$")


def _clean_host(raw: str) -> str:
    """Accept 'https://vcsa/', 'vcsa', 'vcsa:443' -- reject nothing here."""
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
    """Normalise VC_KB_MODE: builtin (default, aliases on/internal) or
    external (aliases off/platform/none)."""
    value = (raw or "").strip().lower()
    if value in ("external", "off", "platform", "none", "false", "0"):
        return "external"
    return "builtin"

def _chart_mode(raw: str) -> str:
    """VC_TOPOLOGY_CHART -> mermaid | text | off (true/false are aliases)."""
    value = (raw or "").strip().lower()
    if value in ("", "1", "true", "yes", "on", "mermaid"):
        return "mermaid"
    if value in ("0", "false", "no", "off", "none", "table"):
        return "off"
    if value in ("text", "tree", "ascii"):
        return "text"
    return "mermaid"


def _bool(name: str, default: bool = False) -> bool:
    """Read a boolean environment variable.

    Args:
        name: Environment variable to read.
        default: Value returned when the variable is not set at all.

    Returns:
        True for "1", "true", "yes" or "on" (case-insensitive, surrounding
        whitespace ignored); False for anything else that is set.
    """
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    """Read an integer environment variable.

    Args:
        name: Environment variable to read.
        default: Value returned when the variable is unset, empty, or not
            parseable as an integer -- a bad value never crashes startup.

    Returns:
        The parsed integer, or `default`.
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
    """Read a comma-separated environment variable.

    Args:
        name: Environment variable to read.

    Returns:
        The comma-separated items with surrounding whitespace stripped and
        empty entries dropped; an empty list when the variable is unset.
    """
    raw = os.getenv(name, "")
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass
class Config:
    """Every runtime setting the server reads, with its default.

    The fields below are grouped by concern and described by the inline
    comments next to them. `from_env` builds an instance from the process
    environment, `validate` reports what would otherwise fail at runtime,
    and `tls_verify` turns the two TLS fields into httpx's `verify`
    argument. Defaults are the safe ones: read-only on, TLS verification
    on, human approval off.
    """

    # ---- vCenter connection -------------------------------------------------
    vc_host: str = ""                 # FQDN or IP, no scheme
    vc_user: str = ""
    vc_password: str = ""
    vc_verify_ssl: bool = True
    vc_ca_bundle: Optional[str] = None
    vc_timeout: float = 60.0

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
    approval_dir: str = "/etc/vcenter-mcp/approvals"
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
    enable_vim: bool = False

    # "이 VM" 처럼 이름 없이 가리키는 말을 서버가 직전 객체로 풀어줄지.
    # session = 요청마다 다른 대화 식별자가 있을 때만 (기본, 격리됨)
    # global  = 식별자가 없어도 전역 슬롯 하나 사용 (단일 사용자 데모 전용)
    # off     = 사용하지 않음
    turn_memory: str = "session"
    turn_memory_ttl: float = 600.0
    turn_memory_header: str = ""   # 플랫폼이 쓰는 대화 헤더를 알면 지정
    # 게이트웨이의 맥락 상자(turn_memory.ContextBox)에서 이 기억이 어느 vCenter 것인지: "" = 기본, 사본은 도메인 이름 (W-779).
    # 내부용: fleet.py 가 사본을 지을 때 넣는다. 운영자가 환경 파일에 넣지 말 것(마운트된 vCenter 가 사본처럼 적힌다).
    turn_memory_target: str = ""
    # "vSphere 구성도 그려줘": mermaid = a ```mermaid chart (the Open WebUI
    # draws it), text = the same tree in box-drawing characters (the PAIS
    # Playground shows mermaid as source), off = the hosts-per-cluster table.
    # VC_TOPOLOGY_CHART; true/false are aliases of mermaid/off.
    topology_chart: str = "mermaid"

    # 이름으로 부른 객체 하나를 프로필 한 장으로 정리해서 돌려줄지.
    # 원본을 그대로 주면 잘릴 때 CPU 와 메모리부터 사라진다.
    object_profile: bool = True
    # 바이트와 MiB 옆에 GB 환산을 같이 넣을지.
    readable_units: bool = True

    # Serve only vcenter_query and vcenter_server_info, with a short schema.
    # For model deployments whose context window is too small to carry all
    # seven tool schemas (max-model-len 4096: the schemas alone are a third
    # of it). The write flow is unreachable in this mode, which on a
    # read-only server changes nothing.
    lean_tools: bool = False
    # Table decoration (tabledeco.py): Korean labels with units, units in cells, usage marks.
    # VC_TABLE_LABELS=ko, VC_TABLE_UNITS=cell, VC_TABLE_MARKS=on; all off by default.
    table_labels: bool = False
    table_units: bool = False
    table_marks: bool = False

    # ---- Broadcom KB (documents answered from inside the server) -----------
    kb_source: str = ""                # directory holding the tars; empty = off
    # builtin: documents are answered from the tars above. external: the
    # tars are left unread and a documentation question comes back as a
    # redirect to the knowledge base attached on the platform (PAIS vector
    # DB), never as an inventory answer. VC_KB_MODE; on/off are aliases.
    kb_mode: str = "builtin"
    # VC_KB_FIRST=digest: an article's first page is the related-KB digest (kb.KnowledgeBase.digest);
    # "full" (default) is the article's own first page.
    kb_first: str = "full"
    # Directory both MCP servers on the VM can write their "I answered last"
    # note into (MCP_HANDOFF_DIR); empty = no hand-off.
    handoff_dir: str = ""
    kb_min_score: float = 12.0         # a hit below this counts as no hit
    kb_excerpt_chars: int = 450        # most we quote from one section
    kb_response_chars: int = 0         # cap for document answers; 0 = max_response_chars
    next_in_note: bool = True          # spell the `next` list out in `note` as finished lines (#236); VC_NEXT_IN_NOTE=0 turns it off
    starter_chips: bool = True         # an answer with no follow-ups gets three starting questions as `next`; VC_STARTER_CHIPS=0 turns it off
    kb_translate: str = "kb"           # which passages the model translates: kb | all | none
    kb_passages: int = 1               # passages carried in one answer
    # 한 대화가 이만큼 무거워지면 새 대화를 권하는 문구를 한 번 붙인다.
    # 실환경에서 다섯에서 여섯 턴째에 턴이 통째로 죽는 것을 반복해서 봤다.
    # 그래서 넷째 턴에 알린다. 벽에 부딪히기 한 턴 전이다.
    #
    # 고객이 즉석에서 묻는 자리에서는 대본을 미리 짤 수 없다. 언제 끊을지
    # 서버가 알려주는 것이 유일한 방법이다. 늦게 알리면 소용이 없어서,
    # 크기와 턴 수 중 먼저 닿는 쪽으로 잡는다. 둘 다 관측에 근거한 값이고
    # 환경마다 다를 수 있다. 0 이면 끄기.
    session_warn_chars: int = 6_000
    session_warn_turns: int = 4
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

    @classmethod
    def from_env(cls) -> "Config":
        """Build a Config from the process environment.

        Returns:
            A Config in which each field is taken from its VC_/MCP_ variable
            and falls back to the dataclass default when that variable is
            unset or unparseable. Nothing is checked here; call `validate`.
        """
        return cls(
            vc_host=_clean_host(os.getenv("VC_HOST", "")),
            vc_user=os.getenv("VC_USER", ""),
            vc_password=os.getenv("VC_PASSWORD", ""),
            vc_verify_ssl=_bool("VC_VERIFY_SSL", True),
            vc_ca_bundle=os.getenv("VC_CA_BUNDLE") or None,
            vc_timeout=float(os.getenv("VC_TIMEOUT", "60")),
            spec_source=os.getenv("VC_SPEC_SOURCE", "/opt/specs"),
            transport=os.getenv("MCP_TRANSPORT", "http"),
            stateless_http=_bool("MCP_STATELESS", True),
            require_approval=_bool("VC_REQUIRE_APPROVAL", False),
            approval_dir=os.getenv("VC_APPROVAL_DIR", "/etc/vcenter-mcp/approvals"),
            approval_timeout=float(os.getenv("VC_APPROVAL_TIMEOUT", "60") or 60),
            host=os.getenv("MCP_HOST", "0.0.0.0"),
            port=_int("MCP_PORT", 8080),
            path=os.getenv("MCP_PATH", "/mcp"),
            api_token=os.getenv("MCP_API_TOKEN") or None,
            api_token_header=os.getenv("MCP_API_TOKEN_HEADER", "Authorization"),
            api_token_scheme=os.getenv("MCP_API_TOKEN_SCHEME", "Apikey"),
            read_only=_bool("VC_READ_ONLY", True),
            require_confirm=_bool("VC_REQUIRE_CONFIRM", True),
            denied_path_patterns=_list("VC_DENY_PATHS"),
            allowed_path_patterns=_list("VC_ALLOW_PATHS"),
            max_response_chars=_scaled(_int("VC_MAX_RESPONSE_CHARS", 2_800)),
            max_search_results=_int("VC_MAX_SEARCH_RESULTS", 25),
            max_schema_depth=_int("VC_MAX_SCHEMA_DEPTH", 4),
            simple_schema=_bool("MCP_SIMPLE_SCHEMA", True),
            compact_lists=_bool("VC_COMPACT_LISTS", True),
            usage_examples=_bool("VC_USAGE_EXAMPLES", True),
            enable_vim=_bool("VC_ENABLE_VIM", False),
            turn_memory=os.getenv("VC_TURN_MEMORY", "session"),
            turn_memory_ttl=float(os.getenv("VC_TURN_MEMORY_TTL", "600") or 600),
            topology_chart=_chart_mode(os.getenv("VC_TOPOLOGY_CHART", "")),
            turn_memory_header=os.getenv("VC_TURN_MEMORY_HEADER", ""),
            turn_memory_target=os.getenv("VC_TURN_MEMORY_TARGET", ""),
            object_profile=_bool("VC_OBJECT_PROFILE", True),
            readable_units=_bool("VC_READABLE_UNITS", True),
            lean_tools=_bool("MCP_LEAN_TOOLS", False),
            kb_first=os.getenv("VC_KB_FIRST", "full").strip().lower(),
            table_labels=os.getenv("VC_TABLE_LABELS", "off").strip().lower() in ("ko", "on", "true", "1"),
            table_units=os.getenv("VC_TABLE_UNITS", "off").strip().lower() in ("cell", "on", "true", "1"),
            table_marks=_bool("VC_TABLE_MARKS", False),
            kb_source=os.getenv("VC_KB_SOURCE", ""),
            kb_mode=_kb_mode(os.getenv("VC_KB_MODE", "")),
            handoff_dir=_handoff_dir(),
            kb_min_score=float(os.getenv("VC_KB_MIN_SCORE", "12") or 12),
            kb_excerpt_chars=_scaled(_int("VC_KB_EXCERPT_CHARS", 450)),
            kb_response_chars=_scaled(_int("VC_KB_RESPONSE_CHARS", 0)),
            next_in_note=_bool("VC_NEXT_IN_NOTE", True),
            starter_chips=_bool("VC_STARTER_CHIPS", True),
            kb_translate=os.getenv("VC_KB_TRANSLATE", "kb"),
            kb_passages=_int("VC_KB_PASSAGES", 1),
            session_warn_chars=_scaled(_int("VC_SESSION_WARN_CHARS", 6_000)),
            session_warn_turns=_int("VC_SESSION_WARN_TURNS", 4),
        )

    def small_cap(self) -> str:
        """What to tell the operator about a VC_MAX_RESPONSE_CHARS under LEAST_RESPONSE_CHARS, "" at that or above (#953 C-17).

        A word and no more: the value is used as it is set, and it is no configuration error (validate). Read after
        BRCM_MAX_MODEL_LEN has scaled it. The server says it at startup, `brcm-setup check` under vCenter's line.
        """
        if self.max_response_chars >= LEAST_RESPONSE_CHARS:
            return ""
        return (f"VC_MAX_RESPONSE_CHARS is {self.max_response_chars}, under {LEAST_RESPONSE_CHARS}: a table keeps one row, the line above it "
                f"and the way to the rest, so some answers are longer than that (up to about {LEAST_RESPONSE_CHARS}). The value is used "
                f"as set; {LEAST_RESPONSE_CHARS} or more is recommended.")

    def validate(self) -> List[str]:
        """Check the settings that would otherwise fail only at runtime.

        Returns:
            Human-readable problems, empty when the configuration is usable.
            Covers missing credentials, a VC_HOST that is not a bare host,
            the approval directory's existence and permissions, the approval
            timeout, the transport name, and the CA bundle path -- the last
            skipped entirely when verification is switched off.
        """
        problems = []
        if not self.vc_host:
            problems.append("VC_HOST is not set")
        elif not _HOSTNAME.match(self.vc_host):
            problems.append(
                f"VC_HOST {self.vc_host!r} is not a bare hostname or IP "
                "(drop any scheme, path, or port-with-path)"
            )
        if not self.vc_user or not self.vc_password:
            problems.append("VC_USER / VC_PASSWORD are not set")
        if self.require_approval:
            if not os.path.isdir(self.approval_dir):
                problems.append(
                    f"VC_REQUIRE_APPROVAL is on but {self.approval_dir} does not "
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
                    f"VC_APPROVAL_TIMEOUT={self.approval_timeout} is too short "
                    f"for a person to react; use at least 5 seconds.")
        if self.transport not in {"http", "sse", "stdio"}:
            problems.append(f"unsupported MCP_TRANSPORT: {self.transport}")
        # Without this check the missing file surfaces as a bare
        # FileNotFoundError from deep inside httpx's SSL setup, with no clue
        # which path was wrong or why the service is crash-looping.
        # Skipped when verification is explicitly off -- see tls_verify().
        if not self.vc_verify_ssl:
            return problems
        if self.vc_ca_bundle and not os.path.exists(self.vc_ca_bundle):
            problems.append(
                f"VC_CA_BUNDLE points at {self.vc_ca_bundle!r}, which does not "
                "exist. Put the vCenter issuing CA there, or comment out "
                "VC_CA_BUNDLE to use the system trust store."
            )
        if self.vc_ca_bundle and os.path.isdir(self.vc_ca_bundle):
            problems.append(
                f"VC_CA_BUNDLE {self.vc_ca_bundle!r} is a directory; it must be "
                "a PEM file."
            )
        return problems

    @property
    def base_url(self) -> str:
        """The https origin of the vCenter appliance, with no trailing path."""
        return f"https://{self.vc_host}"

    def tls_verify(self) -> Any:
        """What to hand httpx as `verify`.

        An explicit VC_VERIFY_SSL=false wins over a configured CA bundle. The
        old precedence (bundle first) meant that turning verification off did
        nothing while a stale VC_CA_BUNDLE line was still in the env file --
        the service kept crash-looping on a path the operator thought they had
        just disabled.

        Returns:
            False when verification is off, the CA bundle path when one is
            configured, otherwise True for the system trust store.
        """
        if not self.vc_verify_ssl:
            return False
        return self.vc_ca_bundle or True
