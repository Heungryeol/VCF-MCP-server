"""The product servers the gateway can carry, and how to build each one.

Each backend is an unmodified product package (vcenter_mcp, nsx_mcp,
product_mcp). The gateway only calls the same three functions each package's
own main() calls -- Config.from_env(), load_index(), build_server() -- so a
backend behaves here exactly as it does when run on its own port. Nothing in
a backend package is edited to make it fit; that keeps "fix one product
without touching the others" true after the merge.

Adding a product (VCF Operations for Logs, VKS, Avi, ...) is one more entry
in BACKENDS.
"""
from __future__ import annotations

import importlib
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, TypeVar

log = logging.getLogger("brcm_mcp.backends")


@dataclass
class BackendSpec:
    """Static description of one product server.

    Attributes:
        name: Short id used in BRCM_BACKENDS and in logs.
        title: Human-readable product name for logs and instructions.
        package: Importable package that holds config/server modules.
        client_class: Name of the HTTP client class in `<package>.<client_module>`.
        client_module: Module that defines `client_class`.
        host_env: The env var whose presence means "this product is configured".
        spec_env: The env var that points the backend at its OpenAPI specs.
        default_spec: Where the bundle installs that backend's specs. Every
            backend's own default is /opt/specs, so on one machine they would
            all read the same directory; the gateway gives each its own.
        tool_prefix: Every tool the backend registers starts with this.
        env_aliases: Gateway-level names mapped onto the backend's own names,
            for backends whose prefix is too generic to read well in a
            combined env file.
    """

    name: str
    title: str
    package: str
    client_class: str
    client_module: str
    host_env: str
    spec_env: str
    default_spec: str
    tool_prefix: str
    env_aliases: Dict[str, str] = field(default_factory=dict)


# Same place deploy/photon/install.sh puts them (outside the git clone).
SPEC_ROOT = os.getenv("BRCM_SPEC_ROOT", "/opt/brcm-mcp-data/specs")

BACKENDS: List[BackendSpec] = [
    BackendSpec(
        name="vcenter", title="vCenter Server",
        package="vcenter_mcp", client_module="vc_client", client_class="VCenterClient",
        host_env="VC_HOST", spec_env="VC_SPEC_SOURCE",
        default_spec=os.path.join(SPEC_ROOT, "vcenter"), tool_prefix="vcenter_",
    ),
    BackendSpec(
        name="nsx", title="NSX",
        package="nsx_mcp", client_module="api_client", client_class="ApiClient",
        host_env="NSX_HOST", spec_env="NSX_SPEC_SOURCE",
        default_spec=os.path.join(SPEC_ROOT, "nsx"), tool_prefix="nsx_",
    ),
    BackendSpec(
        # The VCF Operations package kept the skeleton's generic API_* prefix.
        # In a file that also configures vCenter and NSX, "API_HOST" says
        # nothing, so the gateway accepts OPS_* and maps it onto API_*.
        name="ops", title="VCF Operations",
        package="product_mcp", client_module="api_client", client_class="ApiClient",
        host_env="API_HOST", spec_env="API_SPEC_SOURCE",
        default_spec=os.path.join(SPEC_ROOT, "ops"), tool_prefix="ops_",
        env_aliases={
            "OPS_HOST": "API_HOST", "OPS_USER": "API_USER",
            "OPS_PASSWORD": "API_PASSWORD", "OPS_VERIFY_SSL": "API_VERIFY_SSL",
            "OPS_CA_BUNDLE": "API_CA_BUNDLE", "OPS_TIMEOUT": "API_TIMEOUT",
            "OPS_SPEC_SOURCE": "API_SPEC_SOURCE", "OPS_READ_ONLY": "API_READ_ONLY",
            "OPS_REQUIRE_CONFIRM": "API_REQUIRE_CONFIRM",
            "OPS_MAX_RESPONSE_CHARS": "API_MAX_RESPONSE_CHARS",
            "OPS_MAX_SEARCH_RESULTS": "API_MAX_SEARCH_RESULTS",
            "OPS_MAX_SCHEMA_DEPTH": "API_MAX_SCHEMA_DEPTH",
            "OPS_DOCS_DB": "API_DOCS_DB", "OPS_AUTH_SOURCE": "API_AUTH_SOURCE",
            "OPS_TREND_CHART": "API_TREND_CHART", "OPS_PAGING": "API_PAGING",
            "OPS_APPROVAL_DIR": "API_APPROVAL_DIR",
            "OPS_APPROVAL_TIMEOUT": "API_APPROVAL_TIMEOUT",
            # Company or ad-hoc holidays for the baseline comparison (slowdown.py, 2026-10-27).
            "OPS_HOLIDAYS": "API_HOLIDAYS",
            # How the heatmap is drawn: table / mermaid / html (heatmap.py, 2026-10-29).
            "OPS_HEATMAP": "API_HEATMAP",
        },
    ),
    BackendSpec(
        # Signs in with the Operations account (a JWT exchanged from an
        # Operations token) and finds the log service from the same call, so
        # LOGS_HOST=auto is enough once OPS_* is set.
        name="logs", title="VCF Operations for Logs",
        package="logs_mcp", client_module="api_client", client_class="LogsClient",
        host_env="LOGS_HOST", spec_env="LOGS_PATTERN_SOURCE",
        default_spec=os.path.join(os.getenv("BRCM_KB_ROOT", "/opt/brcm-mcp-data/kb"), "logs"),
        tool_prefix="logs_",
    ),
]


@dataclass
class Backend:
    """One backend after it was built: what the gateway mounts and closes."""

    spec: BackendSpec
    mcp: Any                      # FastMCP instance with the backend's tools
    client: Any                   # HTTP client; closed on shutdown
    stats: Dict[str, Any]         # index statistics, for --check and logs
    short_instructions: str
    instructions: str
    index: Any = None             # kept so fleet copies of the product reuse it


def apply_env_aliases(spec: BackendSpec) -> None:
    """Copy gateway-level names onto the backend's own env names.

    The backend's own name wins when both are set, so an existing
    per-product env file keeps working unchanged. Empty counts as unset on
    both sides, as in wanted(), fleet._ops_env and the logs backend: a
    template line "API_HOST=" left beside OPS_HOST=ops.lab skipped
    Operations while the fleet signed in to OPS_HOST (QA 2026-10-16).
    """
    for alias, target in spec.env_aliases.items():
        value = os.environ.get(alias, "")
        if value.strip() and not os.environ.get(target, "").strip():
            os.environ[target] = value


def wanted(spec: BackendSpec) -> bool:
    """Decide whether this backend should be loaded.

    BRCM_BACKENDS (comma list, e.g. "vcenter,ops") is an explicit choice.
    Without it, a backend loads when its host variable is set -- so a site
    that has no NSX simply leaves NSX_HOST out and gets no nsx_* tools,
    instead of a gateway that refuses to start.
    """
    # Aliases first: a combined env file that sets only OPS_HOST must count
    # as "Operations is configured", or the backend is silently skipped.
    apply_env_aliases(spec)
    chosen = os.getenv("BRCM_BACKENDS", "").strip()
    if chosen:
        names = {n.strip().lower() for n in chosen.split(",") if n.strip()}
        return spec.name in names
    return bool(os.getenv(spec.host_env, "").strip())


def build_backend(spec: BackendSpec, check_only: bool = False) -> Optional[Backend]:
    """Build one backend the same way its own main() would.

    Args:
        spec: Which product to build.
        check_only: Load the spec index and stop; skip config validation and
            the HTTP client (for --check without credentials).

    Returns:
        The built backend, or None when its configuration is not usable --
        the gateway logs why and serves the remaining products.
    """
    apply_env_aliases(spec)
    os.environ.setdefault(spec.spec_env, spec.default_spec)

    config_mod = importlib.import_module(f"{spec.package}.config")
    server_mod = importlib.import_module(f"{spec.package}.server")

    saved = {k: os.environ.get(k) for k in product_handoff_env()}
    os.environ.update(product_handoff_env())
    try:
        config = config_mod.Config.from_env()
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    index = server_mod.load_index(config)
    stats = index.stats()
    if check_only:
        return Backend(spec, None, None, stats, "", "")

    problems = config.validate()
    if problems:
        for problem in problems:
            log.error("[%s] configuration error: %s", spec.name, problem)
        log.error("[%s] not loaded -- fix the settings above or remove %s",
                  spec.name, spec.host_env)
        return None

    client_mod = importlib.import_module(f"{spec.package}.{spec.client_module}")
    client = getattr(client_mod, spec.client_class)(config)
    mcp = server_mod.build_server(config, index, client)
    return Backend(
        spec=spec, mcp=mcp, client=client, stats=stats,
        short_instructions=getattr(server_mod, "SHORT_INSTRUCTIONS", ""),
        instructions=getattr(server_mod, "INSTRUCTIONS", ""),
        index=index,
    )


def close_all(backends: List[Backend]) -> Callable:
    """Return one shutdown coroutine that closes every backend's client."""
    async def _close() -> None:
        for backend in backends:
            closer = getattr(backend.client, "aclose", None)
            if closer is None:
                continue
            try:
                await closer()
            except Exception:  # noqa: BLE001 - one bad close must not skip the rest
                log.exception("[%s] client close failed", backend.spec.name)
    return _close


# ---------------------------------------------------------------------------------------------
# Product helpers read through a protected import (CLAUDE.md rule 1).
#
# The gateway must not copy a product's word lists or rules: every copy drifted within days (logs'
# object-name rule learnt driver words, QA round 2; Operations' capacity words, QA on #152). So the
# pure helpers below are read from the product packages themselves. Protected, because rule 3 says
# one product must not take the gateway down: when a package cannot be imported or its helper
# raises, the default comes back -- the route that needs it is simply off -- and the operator is
# told ONCE per process at WARNING with the traceback. At debug only (QA round 2) a broken helper
# turned cause routing off with nothing in the default log.
#
# GUARDED is the list CLAUDE.md rule 1 keeps by hand; test_gateway compares it with the import
# lines of this file, so the hand-written list cannot fall behind the code.
# ---------------------------------------------------------------------------------------------
GUARDED = (
    "logs_mcp.timewin.object_name",
    "logs_mcp.timewin.parse_window",            # whether Logs reads a period in the sentence -- then it asks for lines (R782r3-1)
    "logs_mcp.patterns.PatternIndex", "logs_mcp.patterns.kb_followup",
    "logs_mcp.service.searched_phrases", "logs_mcp.service.topic_terms",
    "logs_mcp.service.k8s_states",              # pod states (CrashLoopBackOff …) as a Kubernetes cause (#503 QA-6)
    "logs_mcp.service.EXPORT",                  # an export/download Logs answers itself, kept from the documents (#766 L-14)
    "product_mcp.tools.ToolService",            # its class data _DETAIL_TOPIC and _ALERT_WORDS_KO
    "product_mcp.capacity",                     # RUNWAY_WORDS, HEADROOM_WORDS, _FIT
    "vcenter_mcp.tools.asks_datastore_space_users",
    "vcenter_mcp.vim_client.match_fleet_query", "nsx_mcp.routes.match_route",
    "vcenter_mcp.kb.host_connection_hint",
    "vcenter_mcp.kb.alert_symptom",             # an alarm name told as a symptom is the documents' (#393)
    "product_mcp.netdrop.asks",                 # a VM's packet drops are Operations' counters (#418)
    "vcenter_mcp.pnic_health.drop_window",      # a host NIC's drops: the last hour is vCenter's table, longer Operations' (G-62)
    "vcenter_mcp.pnic_health.asked_minutes",    # ... the length vCenter read, to compare with Operations' (R786-2)
    "product_mcp.netdrop.period_of",            # ... the period Operations' drop answer reads of the sentence (R786-1·2)
    "vcenter_mcp.vks_certs.asks_vks_certificates",  # Supervisor / VKS certificate expiry is vCenter's (11-12)
    "vcenter_mcp.followup.asks_for_solution",   # "해결 방법" about the last answer, now the gateway's to route (#669)
    "nsx_mcp.kb.asks_nsx_alarm_cause",          # "NSX 알람 원인 알려줘" is NSX's alarm table with each alarm's cause (#652)
    "vcenter_mcp.kb.asks_vsphere_eos",          # a vSphere release's end of support is vCenter's lifecycle table (#768 G-49)
    "vcenter_mcp.kb.eos_part",                  # ... but for a part (NFS, controller): its own page or vCenter's miss (R771-2)
    "vcenter_mcp.kb.support_bundle_hint",       # where a vCenter support bundle is got: the memo's section (#830 G-02)
)

_T = TypeVar("_T")
# The helpers that have warned in this process, by key (see _guarded).
_warned: Set[str] = set()


def _guarded(key: str, loader: Callable[[], _T], default: _T, message: str, once: bool = True) -> _T:
    """Run `loader` (an import plus a pure read of the product); on any failure return `default` and
    log `message` at WARNING with the traceback -- once per `key` when `once`, else every time."""
    try:
        return loader()
    except Exception:  # noqa: BLE001 - a broken product package turns its route off, never the gateway
        if not once or key not in _warned:
            _warned.add(key)
            log.warning(message, exc_info=True)
        return default


# Whether logs_object_name has already warned in this process. Its own flag, not _warned: after the
# one WARNING it keeps saying so at DEBUG for every question (the other helpers go quiet), and
# test_gateway pins both that and this name.
_logs_helper_warned = False


def logs_object_name(request: str) -> str:
    """The object logs_incident will look at for `request`, or "" for none.

    The gateway hands a cause question to logs_incident only when that tool
    will find a target; otherwise it analyses the worst alert anywhere. A
    copy of logs' rule in the gateway drifted within a day (logs learnt
    driver words such as e1000e and k8s; the copy kept reading them as hosts,
    QA round 2), so the gateway calls logs' own pure helper instead.

    Guarded, because rule 3 says one product must not take the gateway down:
    the cause route exists only when the logs tools are mounted, so if
    logs_mcp cannot be imported -- or its helper raises -- "no target" is the
    right answer and the question stays with the product it was asked of.
    """
    global _logs_helper_warned
    try:
        from logs_mcp.timewin import object_name
        return object_name(request) or ""
    except Exception:  # noqa: BLE001 - a broken logs package means "no target", never a crash
        # At debug only, a broken helper turned cause routing off with nothing
        # in the default log (QA round 2): say it once at WARNING so the
        # operator sees why cause questions stopped reaching logs_incident,
        # then stay at debug so every question does not repeat it.
        if not _logs_helper_warned:
            _logs_helper_warned = True
            log.warning("logs_mcp.timewin.object_name unavailable; cause questions stay with the "
                        "product they were asked of (first failure: %r)", request, exc_info=True)
        else:
            log.debug("logs_mcp.timewin.object_name unavailable; treating %r as having no target",
                      request, exc_info=True)
        return ""


def _alert_topic_data() -> tuple:
    """ToolService's alert class data in both shapes the gateway reads, from one guarded step:
    (ops_alert_topics' flat topic words, its Korean alert-name words, ops_detail_topics' (word,
    fragment) pairs); the three empty when product_mcp is missing. One read, one warning: the two
    public functions used to import the class separately, and the second one warned nothing."""
    def load():
        from product_mcp.tools import ToolService
        return (tuple(w for pair in ToolService._DETAIL_TOPIC for w in pair),
                tuple(ko for ko, _en in ToolService._ALERT_WORDS_KO),
                tuple((str(w), str(en)) for w, en in ToolService._DETAIL_TOPIC))
    return _guarded("product_mcp.tools.ToolService", load, ((), (), ()),
                    "product_mcp alert topics unavailable; alert-detail hand-off from logs is off")


def ops_alert_topics():
    """(topic words, Korean alert-name words) the Operations alert-detail path answers, read from
    product_mcp.tools.ToolService (_DETAIL_TOPIC, _ALERT_WORDS_KO) -- pure class data, no side effects.

    The gateway sends "지난 24시간 NTP 알림 왜 떠?" asked of logs_incident to ops_query's alert detail
    (159, 2026-10-22: logs_incident picked the most severe alert and ignored the topic). A copy of
    the topic list here would drift from Operations' own, as the logs object-name copy did, so it
    is read from the product. Guarded like logs_object_name: if product_mcp cannot be imported the
    hand-off is simply off ((), ()) and the gateway keeps running (rule 3).
    """
    topics, ko, _pairs = _alert_topic_data()
    return topics, ko


def ops_detail_topics():
    """((topic word, English alert-name fragment), ...) from Operations' alert detail
    (product_mcp.tools.ToolService._DETAIL_TOPIC): ("ntp", "ntp"), ("라이선스", "licens") ...

    logs_incident needs the fragment, not just the word: "NTP 알림 관련 로그 보여줘" (159, 2026-10-22)
    asks for logs, so it stays with logs_incident, which then analysed the most severe alert and the
    agent said no NTP alert existed while one was active. The gateway passes the fragment as
    logs_incident's `alert` -- the same substring Operations matches alert names with, read from the
    product so the two cannot drift. Guarded as ops_alert_topics: () when product_mcp is missing.
    """
    return _alert_topic_data()[2]


# Read once (see logs_kb_patterns); a failed read caches () too, so its warning is said once per fill.
_logs_kb_cache: Optional[tuple] = None


def logs_kb_patterns() -> tuple:
    """Every logs pattern with a pinned Broadcom KB and the words a fix question names it by, read
    from logs_mcp's pattern packs (built-in, plus LOGS_PATTERN_SOURCE when set) through its pure
    helper logs_mcp.patterns.kb_followup -- no copied word lists (rule 1).

    "vCenter 로그인 실패 해결방법" sent to logs_incident went to vCenter's generic KB search and came
    back as KB 344773 (159, 2026-10-22); the logs pack knows the pattern's KB is 326186. Read once:
    the packs are files shipped with the code. Guarded like logs_object_name: if logs_mcp cannot be
    imported the route is off (()) and the gateway keeps running (rule 3).
    """
    global _logs_kb_cache
    if _logs_kb_cache is not None:
        return _logs_kb_cache

    def load():
        from logs_mcp.patterns import PatternIndex, kb_followup
        dirs = [d.strip() for d in os.environ.get("LOGS_PATTERN_SOURCE", "").split(",") if d.strip()]
        index = PatternIndex.load(dirs)
        return tuple(e for p in index.patterns for e in kb_followup(p) if e["words"])
    # The cache is what says it once: a cache reset (tests) reads, and may warn, again.
    _logs_kb_cache = _guarded("logs_mcp.patterns", load, (),
                              "logs_mcp pattern KBs unavailable; fix questions use the KB search only", once=False)
    return _logs_kb_cache


def logs_asks_export(request: str) -> bool:
    """Whether logs_query reads the sentence as an export or a download (logs_mcp.service.EXPORT): it answers that itself --
    "로그 내보내기(export)는 하지 않음(read-only) … 원본은 VCF Operations for Logs 화면에서" -- and the document route for
    logs_query (handover.logs_document_shape) leaves it there -- a how-to of it keeps Logs' answer with the documents chip
    (logsdocs.AMBIGUOUS). With kb/vcenter loaded the documents opened "Suspending a virtual
    machine … to collect diagnostic information" for "Logs 에서 로그 export 하는 법" and an offline-depot download page for "로그
    다운로드 경로", where Logs' own notice was the honest answer (#766 L-14). Guarded: without logs_mcp nothing is an export."""
    def load():
        from logs_mcp.service import EXPORT
        return bool(EXPORT.search(request or ""))
    return _guarded("logs_mcp.service.EXPORT", load, False,
                    "logs_mcp.service.EXPORT unavailable; an export sentence asked of logs_query may go to the documents")


def logs_reads_period(request: str) -> bool:
    """Whether Logs itself reads a period in the sentence (logs_mcp.timewin.parse_window: anything but its default
    window). A sentence with a period asks for that window's lines even in a how-to's words -- "새벽 3시 로그 수집 방법" was
    answered on main with "02:00 ~ 04:00: 받은 로그 0줄 = 판단할 로그 없음", which a document page replaced (review R782r3-1).
    The gateway's own list of period words was a copy of this function and missed "새벽 3시", "2시부터 3시까지", "어젯밤",
    "2026-11-20", "현재" -- the lesson of #152 again, so the product is asked.
    Guarded, and True when logs_mcp cannot be read: with no way to tell a period, every sentence is a value question and
    the document route for logs_query is off -- main, not a guess (handover._lines_asked)."""
    def load():
        from logs_mcp.timewin import parse_window
        return not str(parse_window(request or "")[2]).endswith("(default)")
    return _guarded("logs_mcp.timewin.parse_window", load, True,
                    "logs_mcp.timewin.parse_window unavailable; logs_query's document questions stay with Logs (main)")


def logs_searched_phrases(request: str) -> tuple:
    """The quoted phrases logs_query would search the lines for, or () -- logs_mcp.service's own
    searched_phrases, a pure function of the sentence.

    is_how_to drops quoted words only when they are what the logs are searched for: '"vCenter 로그
    번들 수집 방법" 문서 보여줘' quotes a document title, and without its 방법 the sentence went to
    logs_query (QA H3 on the rehearsal branch). A copy of logs' "find" words here would drift as the
    object-name copy did. Guarded like logs_object_name: without logs_mcp nothing is a log search,
    the quotes stay and the gateway keeps running (rule 3).
    """
    def load():
        from logs_mcp.service import searched_phrases
        return tuple(searched_phrases(request))
    return _guarded("logs_mcp.service.searched_phrases", load, (),
                    "logs_mcp.service.searched_phrases unavailable; quoted words count as the question")


def logs_pod_states(request: str) -> tuple:
    """The pod states the sentence names (CrashLoopBackOff, OOMKilled …), or () -- logs_mcp.service's own k8s_states.

    Logs reads a sentence that names one as a Kubernetes question (its SUPERVISOR words hold them), but the
    gateway's _VKS_WORD did not: "CrashLoopBackOff 원인" asked of ops_query ended in "no data" and of vcenter_query
    in no_match, and only "... 원인 로그" reached the logs (admin QA on #503, QA-6). A copy of the state list here
    would drift as the object-name copy did. () without logs_mcp: the sentence stays where it was sent (rule 3).
    """
    def load():
        from logs_mcp.service import k8s_states
        return tuple(k8s_states(request))
    return _guarded("logs_mcp.service.k8s_states", load, (),
                    "logs_mcp.service.k8s_states unavailable; pod-state sentences stay put")


def logs_topic_label(sentence: str) -> str:
    """The log topic logs_query would read `sentence` as ("GPU", "APD", "hostd"), or "" -- logs_mcp.service's
    own topic_terms, a pure function of the sentence.

    The issues summary (issues.py) asks Logs one topic question per top pattern for its count against
    the week before; a pattern title Logs knows no topic for would get the whole fleet's analysis back,
    whose count is not the pattern's, so such a title is not asked. A copy of logs' topic list here
    would drift as the object-name copy did. Guarded like logs_object_name: without logs_mcp no title
    is a topic, the column stays "-" and the gateway keeps running (rule 3).
    """
    def load():
        from logs_mcp.service import topic_terms
        return str(topic_terms(sentence)[0] or "")
    return _guarded("logs_mcp.service.topic_terms", load, "",
                    "logs_mcp.service.topic_terms unavailable; the issues summary counts no pattern "
                    "against the week before")


def ops_capacity_words():
    """(runway words, headroom words, the VM-fit regex) from Operations' capacity.py -- pure module data
    (RUNWAY_WORDS, HEADROOM_WORDS, _FIT). The gateway hands "클러스터별 남은 용량", "VM 몇 대 더" asked of
    vcenter_query to ops_query (A's M2 on #150); a copy of the words here drifted at once (QA on #152:
    "얼마나 더 버틸" was handed over and Operations said no_match). Guarded as ops_alert_topics: with
    product_mcp missing the hand-off is off ((), (), None)."""
    def load():
        from product_mcp import capacity
        return tuple(capacity.RUNWAY_WORDS), tuple(capacity.HEADROOM_WORDS), capacity._FIT
    return _guarded("product_mcp.capacity", load, ((), (), None),
                    "product_mcp capacity words unavailable; capacity hand-off to ops_query is off")


def vcenter_asks_space_users(request: str) -> bool:
    """Whether vcenter_query answers the sentence as "who is using the space / why is it short"
    (vcenter_mcp.tools.asks_datastore_space_users, a pure function of the sentence).

    On 159 (2026-10-26) "왜 공간이 부족해?" right after vCenter's datastore list was asked of ops_query
    and came back as the cluster capacity forecast; vCenter's datastore memory never saw it. The
    gateway asks vCenter's own word rule rather than keeping a copy that would drift. Guarded like
    logs_object_name: without vcenter_mcp nothing moves and the gateway keeps running (rule 3).
    """
    def load():
        from vcenter_mcp.tools import asks_datastore_space_users
        return bool(asks_datastore_space_users(request))
    return _guarded("vcenter_mcp.tools.asks_datastore_space_users", load, False,
                    "vcenter_mcp.tools.asks_datastore_space_users unavailable; space questions stay put")


# The sweep fleet queries and NSX routes (docs/fleet-sweeps-20261102.md, 11-02): the model sent "VMware Tools 버전
# 현황", "ESXi 빌드", "폴트 도메인" to ops_query and "NSX on DVPG", "LB 구성" to vcenter_query on 159 before
# (the same drift as the host certs). The products' own matchers decide, guarded like the helpers above.
# vsan_cmmds (2026-11-19): "vSAN CMMDS 마스터 누구야" is each host's own vSAN status, read only by vCenter's
# SDK -- Operations' vSAN answers do not say which host is the master.
SWEEP_VCENTER_KEYS = ("vm_tools", "host_builds", "vsan_fault_domains", "login_failures", "vsan_cmmds", "vm_uptime")
SWEEP_NSX_KEYS = ("lb_config", "node_password_policy", "host_switch_mode", "node_os")


def vcenter_sweep_key(request: str) -> str:
    """The sweep fleet query vcenter_query would answer the sentence with (vim_client.match_fleet_query), else ""."""
    def load():
        from vcenter_mcp.vim_client import match_fleet_query
        found = match_fleet_query(request)
        key = getattr(found, "key", "") if found else ""
        return key if key in SWEEP_VCENTER_KEYS else ""
    return _guarded("vcenter_mcp.vim_client.match_fleet_query", load, "",
                    "vcenter_mcp.vim_client.match_fleet_query unavailable; sweep sentences stay put")


def host_connection_hint(request: str, name: str = "") -> str:
    """vcenter_mcp.kb.host_connection_hint, or "" when vcenter_mcp is not importable.

    One definition, in the product: vcenter adds the same subject to its own KB search for a sentence
    that never reaches this handover (no name, so no hand-over fires).
    """
    def load():
        from vcenter_mcp.kb import host_connection_hint as _hint
        return _hint(request, name)
    return _guarded("vcenter_mcp.kb.host_connection_hint", load, "",
                    "vcenter_mcp.kb.host_connection_hint unavailable; the KB how-to goes unhinted")


def vcenter_support_bundle(request: str) -> bool:
    """vcenter_mcp.kb.support_bundle_hint (the whole sentence asks where / how a vCenter support bundle is got), or False
    when vcenter_mcp is not importable -- then logs_query keeps the sentence, as on main (#831 review R831-4)."""
    def load():
        from vcenter_mcp.kb import support_bundle_hint as _hint
        return bool(_hint(request))
    return _guarded("vcenter_mcp.kb.support_bundle_hint", load, False,
                    "vcenter_mcp.kb.support_bundle_hint unavailable; support bundle sentences stay with logs_query")


def vcenter_alert_symptom(request: str) -> bool:
    """vcenter_mcp.kb.alert_symptom, or False when vcenter_mcp is not importable.

    One definition, in the product (#393, A's rung 5'): "TRUSTED_ROOTS 인증서 만료 alarm 이 떠" is an alert told
    by its name, a document question in vcenter's ladder, and the gateway must judge the same sentence the
    same way when the model sent it to ops_query. Off (False) without the product: the sentence then stays
    where the model sent it.
    """
    def load():
        from vcenter_mcp.kb import alert_symptom
        return alert_symptom(request)
    return _guarded("vcenter_mcp.kb.alert_symptom", load, False,
                    "vcenter_mcp.kb.alert_symptom unavailable; alarm-name symptoms stay with Operations")


def nsx_asks_vm_pair(request: str) -> bool:
    """Does nsx_query answer the sentence with its two-VM firewall check (routes.match_route -> dfw_between)?

    One definition, in the product (#417): "sc-fill01 VM 과 sc-mig01 VM 통신에 문제가 있는지 확인해봐" asked of
    vcenter_query came back as one VM's alarms. False without nsx_mcp: the sentence stays where it was sent.
    """
    def load():
        from nsx_mcp.routes import match_route
        found = match_route(request)
        return getattr(found, "key", "") == "dfw_between"
    return _guarded("nsx_mcp.routes.match_route", load, False,
                    "nsx_mcp.routes.match_route unavailable; sweep sentences stay put")


def ops_asks_packet_drop(request: str) -> bool:
    """Does ops_query answer the sentence with its packet-drop counters (netdrop.asks)?

    One definition, in the product (#418): "sc-fill01 VM 에서 패킷드롭이 있는지 확인해 봐." went to nsx_query twice on
    159 (11-10) and came back as "확인할 수 없습니다". False without product_mcp: the sentence stays where it was sent.
    """
    def load():
        from product_mcp.netdrop import asks
        return bool(asks(request))
    return _guarded("product_mcp.netdrop.asks", load, False,
                    "product_mcp.netdrop.asks unavailable; packet-drop sentences stay put")


def vcenter_pnic_drop_window(request: str) -> str:
    """"now", "longer" or "": which counts a host's physical NIC sentence asks for (pnic_health.drop_window).

    One definition, in the product (#768 G-62, admin decision 2026-11-21; only the times it lists, decision (가) of
    11-22): no period or an hour at most is vCenter's physical NIC table (real-time samples per vmnic), a longer period
    Operations' drop counters, anything else "". Before it,
    "esx10 NIC 패킷 드롭" and "esx10 vmnic 드롭" -- one question -- went to the two products on their words. "" without
    vcenter_mcp: the drop sentences go where they went before.
    """
    def load():
        from vcenter_mcp.pnic_health import drop_window
        return str(drop_window(request) or "")
    return _guarded("vcenter_mcp.pnic_health.drop_window", load, "",
                    "vcenter_mcp.pnic_health.drop_window unavailable; host NIC drop sentences go where they went before")


def vcenter_pnic_drop_minutes(request: str) -> int:
    """The minutes of drop_window's "longer" period -- said as a count or a word ("어제" 1440, "지난주" 10080) --, 0 for
    none (pnic_health.asked_minutes). 0 without vcenter_mcp: then drop_window is "" too and this is not asked."""
    def load():
        from vcenter_mcp.pnic_health import asked_minutes
        return int(asked_minutes(request) or 0)
    return _guarded("vcenter_mcp.pnic_health.asked_minutes", load, 0,
                    "vcenter_mcp.pnic_health.asked_minutes unavailable; host NIC drop sentences go where they went before")


def ops_drop_period_minutes(request: str) -> int:
    """How many minutes of drops Operations' drop answer reads for `request`; 0 when it would not answer with the period
    the sentence asks: a part of the day in it (netdrop does not apply one), a time phrase it refuses ("last night" --
    `_unread_time`, the door every ops_query passes before netdrop) or its default 24 hours ("48시간", "반나절", "2h").

    The reader is Operations' own (netdrop.period_of with ToolService's time parser, which reads class data and no
    instance state -- hence the bare instance; the methods are read through, not copied). vCenter's reader and this one
    disagreed on sentences such as these, and the hand-over sent them to Operations to come back as a refusal or as
    "지난 24시간(기본)" under a question about 48 hours (review R786-1·2). 0 without product_mcp: the sentence stays where
    it was.
    """
    def load():
        from product_mcp.netdrop import period_of
        from product_mcp.tools import ToolService
        svc = ToolService.__new__(ToolService)
        if svc._time_mask(request) is not None:
            # "새벽", "야간" alone are Operations' time-of-day refusal; beside a date netdrop drops the part of the day and
            # sums the whole day ("오늘 오전" read as 00:00 to now, R786r2-1). Either way not the period asked.
            return 0
        if svc._unread_time(request) is not None:
            return 0        # a time phrase Operations says it cannot read
        now = int(time.time() * 1000)
        begin, end, label = period_of(svc, request, now)
        return 0 if label.endswith("(기본)") else max(0, int((end - begin) // 60000))
    return _guarded("product_mcp.netdrop.period_of", load, 0,
                    "product_mcp.netdrop.period_of unavailable; host NIC drop sentences over a longer period stay put")


def vcenter_asks_vks_certs(request: str) -> bool:
    """Does vcenter_query answer the sentence with the Supervisor / VKS certificate expiry table?

    One definition, in the product (vks_certs.asks_vks_certificates, 2026-11-12): asked of ops_query, "VKS 인증서
    만료일" came back as the VCF Fleet certificate list -- other certificates. False without vcenter_mcp: the
    sentence stays where it was sent.
    """
    def load():
        from vcenter_mcp.vks_certs import asks_vks_certificates
        return bool(asks_vks_certificates(request))
    return _guarded("vcenter_mcp.vks_certs.asks_vks_certificates", load, False,
                    "vcenter_mcp.vks_certs.asks_vks_certificates unavailable; VKS certificate sentences stay put")


def asks_for_solution(request: str) -> bool:
    """"해결 방법" / "조치 방법은?" with no subject of its own: it refers to the answer before it.

    The products' own rule (followup.asks_for_solution; vCenter's and NSX's copies are one file). Inside the gateway the
    products' hand-off records are off (product_handoff_env), so the gateway sends this sentence to the product that
    answered last, as it does "나머지 보여줘". False without vcenter_mcp: the sentence stays where it was sent.
    """
    def load():
        from vcenter_mcp.followup import asks_for_solution as rule
        return bool(rule(request))
    return _guarded("vcenter_mcp.followup.asks_for_solution", load, False,
                    "vcenter_mcp.followup.asks_for_solution unavailable; solution follow-ups stay where they were sent")


def product_handoff_env() -> Dict[str, str]:
    """The environment a mounted product reads its config with: MCP_HANDOFF_DIR empty, unless BRCM_PRODUCT_HANDOFF=on.

    vCenter and NSX note "I answered last" in a shared directory so that "나머지 보여줘" asked of the other one is
    handed over. Inside the gateway that note is written by every call -- also by a call the gateway makes and throws
    away (#669: the other product's documents asked once and not used), and the next "나머지 보여줘" then continued a
    page the user never saw (review R669-1). The gateway already knows which product's answer the user got
    (Turn.last_product) and routes "나머지 보여줘" and "해결 방법" by it, so one record is kept, the gateway's -- the
    products' would be a second, uncommitted one. A product served on its own keeps its hand-off as before."""
    if os.getenv("BRCM_PRODUCT_HANDOFF", "").strip().lower() in ("on", "1", "true", "yes"):
        return {}
    return {"MCP_HANDOFF_DIR": ""}


def nsx_asks_backup_setting(request: str) -> bool:
    """Does nsx_query answer the sentence with its backup-setting route (routes.match_route -> nsx_backup)?

    One definition, in the product (#449, #453 QA): the gateway kept a hand-made copy of the route's words that had already
    drifted ("vSAN 과 NSX 백업 일정" went to NSX and was "no match" there). False without nsx_mcp: the sentence stays put.
    """
    def load():
        from nsx_mcp.routes import match_route
        found = match_route(request)
        return getattr(found, "key", "") == "nsx_backup"
    return _guarded("nsx_mcp.routes.match_route", load, False,
                    "nsx_mcp.routes.match_route unavailable; NSX backup sentences stay put")


def nsx_asks_alarm_cause(request: str) -> bool:
    """Is the sentence "why are NSX's alarms open" with no alarm, node or document named (nsx_mcp.kb.asks_nsx_alarm_cause)?

    nsx_query answers it with the alarm table and each alarm's own cause (#652). Asked of vcenter_query the same sentence
    stopped being a document question there too (the two kb.py are one file), came back not_available_yet (alerts are
    Operations') and ended in Operations' alert table -- vCenter service health, vSAN cluster health -- as the answer to
    "NSX 알람 원인" (#652 admin QA, R652-1). False without nsx_mcp: the sentence stays put.
    """
    def load():
        from nsx_mcp.kb import asks_nsx_alarm_cause
        return bool(asks_nsx_alarm_cause(request))
    return _guarded("nsx_mcp.kb.asks_nsx_alarm_cause", load, False,
                    "nsx_mcp.kb.asks_nsx_alarm_cause unavailable; NSX alarm-cause sentences stay put")


def vcenter_asks_vsphere_eos(request: str) -> bool:
    """Is the sentence a vSphere release's end of support, which vcenter_query answers with its lifecycle table
    (vcenter_mcp.kb.asks_vsphere_eos)?

    Asked of nsx_query, the table was asked for only when NSX's page was weak (handover.better_document, #692 R692-1): a
    ★★★ page of NSX's documents or a miss kept NSX's answer (#768 G-49, R697-5; handover.asks_vcenters_lifecycle). One
    judgement, the product's. False without vcenter_mcp: NSX's answer stands.
    """
    def load():
        from vcenter_mcp.kb import asks_vsphere_eos
        return bool(asks_vsphere_eos(request))
    return _guarded("vcenter_mcp.kb.asks_vsphere_eos", load, False,
                    "vcenter_mcp.kb.asks_vsphere_eos unavailable; end-of-support sentences stay put")


def vcenter_eos_part(request: str) -> str:
    """The part ("nfs", "controller", ...) of a sentence that would be a vSphere release's end of support but for it
    (vcenter_mcp.kb.eos_part, review R771-2), or "". vCenter answers it with that part's own page or "not found" with the
    reason; "" without vcenter_mcp."""
    def load():
        from vcenter_mcp.kb import eos_part
        return str(eos_part(request) or "")
    return _guarded("vcenter_mcp.kb.eos_part", load, "", "vcenter_mcp.kb.eos_part unavailable; part sentences keep the page")


def nsx_sweep_key(request: str) -> str:
    """The sweep route nsx_query would answer the sentence with (routes.match_route), else ""."""
    def load():
        from nsx_mcp.routes import match_route
        found = match_route(request)
        key = getattr(found, "key", "") if found else ""
        return key if key in SWEEP_NSX_KEYS else ""
    return _guarded("nsx_mcp.routes.match_route", load, "",
                    "nsx_mcp.routes.match_route unavailable; sweep sentences stay put")
