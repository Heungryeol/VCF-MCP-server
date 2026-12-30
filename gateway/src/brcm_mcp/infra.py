"""The infrastructure overview: a list of the registered infrastructures, then one of them item by item.

"VMware 인프라 현황 보여줘" reached ops_query's VCF fleet picture, which walks VCF instances and
their domains: a vSphere 7 vCenter kept beside VCF (ks-vcs7) was never in it (2026-11-13, user).
The first answer here put every vCenter into five tables at once. With many vCenters that is a
wall, so the admin's rule (2026-11-14): the unit is an *infrastructure* -- one VCF instance (its
vCenters together) or one legacy vCenter. With two or more registered, legacy or not, the answer is
a table of them, newest version first, and chips for the first four -- "<이름> 인프라 현황 보여줘" then
reads that infrastructure alone (five tables). With one registered the sentence is not taken at all:
it keeps the answer it had (Operations' fleet picture). "VCF 인프라 항목별 현황" is this view over the VCF
infrastructures only. "VCF 인프라 현황" was Operations' fleet picture alone until 11-17: the admin asked for that
picture on top of a VCF infrastructure's tables, its status line under them, and then for the sentence itself to
be that answer (infrafleet.py) -- with BRCM_INFRA_FLEET=off both are as they were.

What picks an infrastructure is a sentence any site can say, not a name: customers name their
vCenters by their own rules, so "7버전 환경 보여줘", "vSphere 8.0 인프라 현황", "VCF 환경만 보여줘" choose
by kind and version (one of that kind: its tables; more: the list of that kind; none: two sentences
that say so, then what is connected -- the list, or the one infrastructure's tables; the admin, 11-14).
A name alone ("ks-vcs7 현황 보여줘") is not taken here -- it may as well be a VM's name (re-QA 605-26). For a fleet target
the hand-over asks first (admin decision 11-17, targets.py): that VM's answer if there is one, else this module's
answer for the target's infrastructure.

A VCF instance's kind is its generation, worked out from its vCenter's major version and shown with it:
"VCF 5.x (vCenter 8.0)" (the admin, 11-14 -- "VCF 8.x" named a release that never existed, re-QA 605-37).
SDDC Manager is not asked, so the minor release (5.2) is not known and the answer says so.

A VCF infrastructure is named by its SDDC Manager, since one fleet may hold several vCenters; the
list shows which vCenters each holds, by domain when there are several.

The list asks each vCenter one thing (vcenter_server_info: version, connection). One
infrastructure's answer asks each of its vCenters three, in parallel: vcenter_query's inventory
overview ("vCenter 규모 한눈에 알려줘"), its triggered alarms and vcenter_server_info. A vCenter that
fails is a row that says 읽지 못함 rather than a missing one (CLAUDE.md rule 1: nothing filled in
from a guess) -- the kind of an infrastructure whose version was not read says so too.

What is an infrastructure comes from configuration, never from the model: the fleet's domains
grouped by SDDC Manager are VCF, FLEET_LEGACY_VCENTERS are vSphere (fleet.py), and the mounted,
env-configured vCenter is the domain it matched or, matching none, what BRCM_PRIMARY_PLATFORM says
(no SDDC Manager is known then, and the list says what the name is instead). Where that is not set
and no Operations is configured either, nothing says the vCenter is VCF or not: its kind is its own
version with "(VCF 여부 미확인)", and a question for the VCF or the vSphere ones is answered "not
confirmed", never "none" (review R605-2: the default alone made it "VCF 5.x (vCenter 8.0)").
The mounted vCenter is asked through the hand-over's own call; the others through their
unmounted copies, as the fleet router does. No product code runs here.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass, replace
from typing import Any, Awaitable, Callable, Dict, List, NamedTuple, Optional, Tuple

from . import envswitch, infrafleet, infratopo, infraver
from .incident import FAILED, Asker, _chars, _seconds, alarm_rows
from .vmtopo import fitting_or_last, wire_len

log = logging.getLogger("brcm_mcp.infra")

ROUTE = "infra"

CALL_TIMEOUT = _seconds("BRCM_INFRA_TIMEOUT", 10.0)
TOTAL_BUDGET = _seconds("BRCM_INFRA_BUDGET", 30.0)
# vCenters read at most: three calls each, all in parallel. The ones past it are still counted in the
# headline and named in the answer (re-QA 605-14).
MAX_SITES = 12
# vCenters the list asks at most (read_rows): one call each, as many calls as one infrastructure's answer makes.
LIST_CALLS = MAX_SITES * 3

VCF, LEGACY = "VCF", "레거시"
# A vCenter nothing says is VCF or not (review R605-2): of neither family, so neither "VCF 환경" nor
# "vSphere 환경" counts it -- and neither is answered "none" while one of these is registered.
UNSURE = "미확인"
UNSURE_KIND = "(VCF 여부 미확인)"

OVERVIEW_REQUEST = "vCenter 규모 한눈에 알려줘"
ALARM_REQUEST = "vCenter 트리거된 알람 보여줘"
# One spelling: the versions table asks the same tool -- a second literal here could drift from the one that is sent.
INFO_TOOL = infraver.INFO_TOOL

Call = Callable[[str, Dict[str, Any]], Awaitable[Optional[Dict[str, Any]]]]


def enabled() -> bool:
    """BRCM_INFRA=off sends "VMware 인프라 현황" where it went before (Operations' VCF fleet picture)."""
    return envswitch.on("BRCM_INFRA")


def cap() -> int:
    """The wire cap of the merged reply: BRCM_INFRA_CHARS, else the vCenter cap."""
    from . import infratypo
    # Less the room a read-as line takes when the sentence came with an infrastructure name misspelt (infratypo.reserve).
    return max(1, _chars("BRCM_INFRA_CHARS", "VC_MAX_RESPONSE_CHARS") - infratypo.room())


# ------------------------------------------------------------------ the infrastructures
@dataclass
class Site:
    """One vCenter the overview reads. `call` asks it (tool, arguments) -> payload."""
    name: str            # the row label: the vCenter's short name, its FQDN when two share the short one
    platform: str        # VCF, LEGACY or UNSURE
    domain: str = ""     # the VCF domain ("ks-m01"), "" for legacy
    call: Optional[Call] = None
    host: str = ""       # the vCenter as configured (FQDN or IP): what used.read is keyed by
    unnamed: bool = False  # SDDC Manager gave no vCenter for the domain: `name` is the domain's, not a vCenter's

    def __post_init__(self):
        self.host = self.host or self.name


@dataclass
class Infra:
    """One infrastructure: a VCF instance with its vCenters, or one legacy (vSphere) vCenter."""
    name: str            # what the list shows and a question names: the SDDC Manager, or the legacy vCenter
    platform: str        # VCF, LEGACY or UNSURE (a mounted vCenter nothing says is VCF or not)
    sites: List[Site]
    # What `name` is when no SDDC Manager is known for a VCF infrastructure ("Operations", "vCenter"):
    # shown beside the name, so a stand-in is never read as the SDDC Manager.
    via: str = ""
    # How to ask the mounted Operations (call(tool, arguments)), for a VCF infrastructure: its fleet picture, its
    # status line and its alerts are Operations' (infrafleet.py). None where ops_query is not mounted.
    ops: Optional[Call] = None

    @property
    def shown(self) -> str:
        return f"{self.name} ({self.via})" if self.via else self.name


# The fleet's targets, set once by server.compose; [] when no fleet is configured.
_TARGETS: List[Any] = []


def configure(targets) -> None:
    """Remember the fleet's targets (fleet.Target): the vCenters this overview reads besides the mounted one."""
    global _TARGETS
    _TARGETS = list(targets or [])


def has_legacy() -> bool:
    """Whether any legacy vCenter is configured: the mounted one by BRCM_PRIMARY_PLATFORM, or a fleet entry."""
    if any(getattr(t.domain, "legacy", False) for t in _TARGETS):
        return True
    return not any(t.primary for t in _TARGETS) and _primary_platform() == LEGACY


# The values of BRCM_PRIMARY_PLATFORM that were warned about, so a typo is one log line and not one per question.
_WARNED: set = set()


def _primary_platform() -> str:
    """What the operator wrote in BRCM_PRIMARY_PLATFORM: LEGACY, VCF, or "" when it says neither.

    Unset used to read as "vcf", and a lone vSphere 8 vCenter was then shown as "VCF 5.x (vCenter 8.0)"
    on no evidence (review R605-2). Only "vcf" or a word for legacy is a statement: "legcy", "unknown"
    or "0" read as VCF too, which made a typo of "legacy" the opposite claim (QA 620-1). Such a value is
    read as unset and logged once."""
    raw = os.getenv("BRCM_PRIMARY_PLATFORM", "").strip().lower()
    if raw in ("legacy", "레거시", "vsphere"):
        return LEGACY
    if raw == "vcf":
        return VCF
    if raw and raw not in _WARNED:
        _WARNED.add(raw)
        log.warning("BRCM_PRIMARY_PLATFORM=%r is neither vcf nor legacy: read as not set", raw[:40])
    return ""


def _is_ip(host: str) -> bool:
    return bool(re.fullmatch(r"[\d.]+", (host or "").strip()))


def _short(host: str) -> str:
    host = (host or "").strip()
    return host if _is_ip(host) else host.split(".")[0]


def _ops_host() -> str:
    """The Operations host the gateway is configured with: the name of the VCF infrastructure the mounted
    vCenter belongs to (the admin names the lab's VCF by ks-ops.rainbow.lab). Read as fleet reads it, so
    the two cannot name two different Operations."""
    from .fleet import _ops_env
    return _ops_env("HOST").split("://")[-1].split("/")[0].strip()


def _copy_call(server, account=None, target=None) -> Call:
    """call(tool, arguments) on an unmounted product copy, the way the fleet router calls it.

    `account` is what the copy signs in with: the reason a vCenter gives for a failed login is shown
    in the answer ("연결·로그인 실패: ..."), so it is cleared of that account first (re-QA 605-59).
    `target` is told of each question (fleet.note_side_call): it replaces what the copy continues on
    "나머지 보여줘", and the router asks the user's list again (review R705r2-3)."""
    async def call(tool: str, arguments: Dict[str, Any]):
        from fastmcp import Client

        from .fleet import note_side_call, scrubbed
        from .handover import result_payload
        # nsx_query too: the verdict asks a workload domain's NSX copy its alarms (statefine.read_nsx_places), which
        # replaces what that copy continues on "나머지" just as a vCenter question does (review A783r2-1).
        if target is not None and tool in ("vcenter_query", "nsx_query"):
            note_side_call(target)
        async with Client(server) as client:
            result = await client.call_tool(tool, arguments, raise_on_error=False)
        return scrubbed(result_payload(result), account)
    return call


# Infra.via of a VCF infrastructure named by the Operations host (no SDDC Manager registered for the mounted vCenter).
OPS_VIA = "Operations"


async def _no_call(tool: str, arguments: Dict[str, Any]):
    """Stands for the mounted vCenter where only the infrastructures' names are wanted (which sentence)."""
    return None


def infras(primary_call: Optional[Call], targets=None, ops: Optional[Call] = None) -> List[Infra]:
    """Every registered infrastructure, in the configuration's order, each vCenter with how to ask it.

    The mounted vCenter (primary_call; None when vcenter_query is not mounted) is the fleet's primary
    domain when one matched VC_HOST, else one infrastructure of BRCM_PRIMARY_PLATFORM -- or, with that
    unset and no Operations configured, one of no known family (UNSURE). A VCF
    infrastructure is one SDDC Manager's domains, named by that SDDC Manager as configured (the admin,
    2026-11-14: a fleet may hold several vCenters, so a vCenter is not its name). Only a mounted
    vCenter no fleet domain matched has no SDDC Manager to show: it is named by the Operations host,
    else its own, and `via` says which. A legacy vCenter is its own infrastructure, named by its host.
    A domain SDDC Manager returned no vCenter account for is still a vCenter of its infrastructure,
    one that says it was not connected (re-QA 605-30: the whole instance vanished from the list).
    """
    targets = _TARGETS if targets is None else list(targets)
    out: List[Infra] = []
    instances: Dict[str, Infra] = {}
    vc_host = os.getenv("VC_HOST", "").strip().split("://")[-1].strip("/")

    def add(dom, site: Site) -> None:
        if dom is None or dom.legacy:
            out.append(Infra(site.host, LEGACY, [site]))
            return
        key = dom.instance.lower()
        if key not in instances:
            instances[key] = Infra(dom.instance, VCF, [])
            out.append(instances[key])
        instances[key].sites.append(site)

    primary = next((t for t in targets if t.primary), None)
    if primary_call is not None:
        if primary is not None:
            dom = primary.domain
            host = (dom.vcenter.host if dom.vcenter else vc_host) or dom.name
            add(dom, Site(_short(host), LEGACY if dom.legacy else VCF, "" if dom.legacy else dom.name,
                          primary_call, host))
        elif _primary_platform() == LEGACY:
            add(None, Site(_short(vc_host) or "vcenter", LEGACY, "", primary_call, vc_host or "vcenter"))
        else:
            # Not `ops`: that is the call to the mounted Operations, given to every VCF infrastructure below. A
            # local of that name made it the host string here, and the answer said "Operations 조회 실패" of an
            # Operations nobody had asked (R716-1 -- the one-infrastructure site without an SDDC Manager).
            ops_host = _ops_host()
            # VCF because the operator said so, or because an Operations stands beside it (the admin
            # names the lab's VCF by it). With neither, nothing read or written says which it is.
            family = VCF if ops_host or _primary_platform() == VCF else UNSURE
            if ops_host and not os.getenv("BRCM_PRIMARY_PLATFORM", "").strip() and "unset+ops" not in _WARNED:
                # Only when nothing was written: a typo has its own "neither vcf nor legacy" line (R748-5).
                # The registration wizard (brcm-setup infra) always writes the kind; an env written by hand may not, and
                # then an Operations beside the vCenter is read as VCF. A VVF or a stand-alone Operations needs
                # BRCM_PRIMARY_PLATFORM=legacy -- said once in the log (#659 G-24, admin decision 11-19: VCF and vSphere
                # are what registration defines, VVF stays unsupported).
                _WARNED.add("unset+ops")
                log.warning("BRCM_PRIMARY_PLATFORM is not set: the vCenter is read as VCF because OPS_HOST is set -- "
                            "register it with brcm-setup infra, or set BRCM_PRIMARY_PLATFORM=legacy for VVF or a "
                            "stand-alone Operations")
            out.append(Infra(ops_host or vc_host or "vcenter", family,
                             [Site(_short(vc_host) or "vcenter", family, "", primary_call, vc_host or "vcenter")],
                             via=OPS_VIA if ops_host else "vCenter"))
    for t in targets:
        if t.primary:
            continue
        dom = t.domain
        if dom.vcenter is None and not dom.legacy:
            add(dom, Site(dom.name, VCF, dom.name, None, dom.name, unnamed=True))
            continue
        server = t.servers.get("vcenter")
        host = dom.vcenter.host if dom.vcenter else dom.name
        add(dom, Site(_short(host), LEGACY if dom.legacy else VCF, "" if dom.legacy else dom.name,
                      _copy_call(server, dom.vcenter, t) if server is not None else None, host))
    # Two vCenters of one short name (ks-vc01.site-a, ks-vc01.site-b) were one row label and one key:
    # the second's failure overwrote the first's success (re-QA 605-23). Those are shown whole.
    every = [s for i in out for s in i.sites]
    shorts = [s.name.lower() for s in every]
    for s in every:
        if shorts.count(s.name.lower()) > 1:
            s.name = s.host
    for one in out:
        if one.platform == VCF:
            one.ops = ops
    return out


# Short names that are the words a sentence chooses a kind with. "vcf.rainbow.lab" made "vcf" a name, and
# "VCF 인프라 현황 보여줘" -- Operations' fleet picture -- became that one infrastructure's answer, as
# "vmware.corp" took "VMware 인프라 현황" from the list (review R605-6). The FQDN still names it.
_KIND_WORDS = frozenset({"vcenter", "vcf", "vmware", "vsphere", "legacy", "infra"})


def _labels(infra: Infra) -> List[str]:
    """The words that name an infrastructure in a question: its name and, unless it is an IP, the short
    name. "vcenter" (the placeholder of a gateway with no VC_HOST) and names under three letters name
    nothing, and a short name that is a kind word (_KIND_WORDS) is not one."""
    name = infra.name.lower()
    out = [name] + ([] if _is_ip(name) else [_short(name)])
    return [w for w in dict.fromkeys(out) if len(w) >= 3 and w not in _KIND_WORDS]


def _label_rx(label: str) -> "re.Pattern[str]":
    # Bounded as fleet._named: Korean particles are \w ("ks-vcs7의"), so only Latin letters, digits, '_', '-'
    # and a dot followed by more name end a name.
    return re.compile(rf"(?<![a-z0-9_.-]){re.escape(label)}(?![a-z0-9_-]|\.[a-z0-9])", re.I)


def _quoted_labels(infra: Infra) -> List[str]:
    """The names _labels leaves out because they are kind words ("vsphere", "vcf"): they name the infrastructure in
    quotes alone ("'vsphere' 인프라 현황 보여줘"). An infrastructure whose name is nothing but such a word had no label
    at all -- no chip in the list and no sentence that opened it (review R605-21)."""
    name = infra.name.lower()
    out = [name] + ([] if _is_ip(name) else [_short(name)])
    # Not "vcenter": that is the placeholder of a gateway with no VC_HOST, which names nothing (_labels).
    return [w for w in dict.fromkeys(out) if len(w) >= 3 and w in _KIND_WORDS and w != "vcenter"]


def _quoted_rx(label: str) -> "re.Pattern[str]":
    return re.compile(rf"['\"‘“]\s*{re.escape(label)}\s*['\"’”]", re.I)


def _found(infra: Infra, request: str, quoted: bool = True) -> Tuple[int, str]:
    """(the length of the longest label of `infra` the sentence says, that label), (0, "") for none. `quoted` False
    leaves the quoted kind-word names out (ask's second reading)."""
    said = [(len(lb), lb) for lb in _labels(infra) if _label_rx(lb).search(request or "")]
    if quoted:
        said += [(len(lb), lb) for lb in _quoted_labels(infra) if _quoted_rx(lb).search(request or "")]
    return max(said, default=(0, ""))


def named(request: str, estate: List[Infra], quoted: bool = True) -> Tuple[List[Infra], str]:
    """(the infrastructures the sentence names, the label found). The longest label wins, so the FQDN
    picks one of two that share a short name; a shared short name alone names both."""
    best, hits, found = 0, [], ""
    for infra in estate:
        size, label = _found(infra, request, quoted)
        if size > best:
            best, hits, found = size, [infra], label
        elif size and size == best:
            hits.append(infra)
    return hits, found


# ------------------------------------------------------------------ reading each answer
_VM = re.compile(r"VM\s*([\d,]+)대(?:\(([^)]*)\))?")
_COUNT = {"datacenters": re.compile(r"데이터센터\s*([\d,]+)개"), "clusters": re.compile(r"클러스터\s*([\d,]+)개"),
          "hosts": re.compile(r"호스트\s*([\d,]+)대"), "datastores": re.compile(r"데이터스토어\s*([\d,]+)개")}
_SPACE = re.compile(r"총\s*([\d.,]+)\s*GB,\s*여유\s*([\d.,<]+)\s*GB\s*\(([\d.]+)%\)")
_POWER = {"켜짐": "on", "꺼짐": "off", "일시중지": "suspended"}


def _int(text: str) -> int:
    return int(str(text).replace(",", ""))


def read_overview(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"vms", "on", "off", "datacenters", "clusters", "hosts", "datastores", "capacity_gb", "free_gb",
    "free_pct", "floor"} from vCenter's inventory overview, or {"error"}.

    The lean tool drops the `counts` dict, so the headline and the table are read: the counts the
    product wrote itself. A truncated collection makes its count a floor, which `floor` carries.
    """
    if not isinstance(payload, dict):
        return {"error": FAILED}
    if (payload.get("used") or {}).get("source") != "inventory-overview" or not payload.get("headline"):
        return {"error": "vCenter 가 규모 표를 돌려주지 않음" + (f"({payload.get('error')})" if payload.get("error") else "")}
    head = str(payload["headline"])
    out: Dict[str, Any] = {"floor": "floor" in str(payload.get("note") or "")}
    m = _VM.search(head)
    if m:
        out["vms"] = _int(m.group(1))
        for part in (m.group(2) or "").split(","):
            word, _, n = part.strip().partition(" ")
            if word in _POWER and n.strip().replace(",", "").isdigit():
                out[_POWER[word]] = _int(n)
    for key, rx in _COUNT.items():
        m = rx.search(head)
        if m:
            out[key] = _int(m.group(1))
    table = ((payload.get("data") or {}).get("table") if isinstance(payload.get("data"), dict) else "") or ""
    m = _SPACE.search(str(table))
    if m:
        out["capacity_gb"] = float(m.group(1).replace(",", ""))
        free = m.group(2).replace(",", "")
        out["free_gb"] = 0.0 if free.startswith("<") else float(free)
        out["free_pct"] = float(m.group(3))
    return out


_ALARM_HEAD = re.compile(r"알람\s*([\d,]+)개\s*—\s*red\s*([\d,]+),\s*yellow\s*([\d,]+)")


def read_alarms(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"red", "yellow", "top"} from vCenter's triggered alarms, or {"error"}. The counts are the
    headline's (the whole list); `top` is the first red alarm row's name and object, else the first row's."""
    if not isinstance(payload, dict):
        return {"error": FAILED}
    head = str(payload.get("headline") or "")
    if "트리거된" not in head or (payload.get("used") or {}).get("source") != "vsphere-sdk":
        return {"error": "vCenter 가 알람 표를 돌려주지 않음"}
    if "없습니다" in head:
        return {"red": 0, "yellow": 0, "top": ""}
    m = _ALARM_HEAD.search(head)
    if not m:
        return {"error": "알람 수를 읽지 못함"}
    rows = alarm_rows(payload)
    first = next((r for r in rows if r.get("status", "").lower() == "red"), rows[0] if rows else None)
    top = f"{first['alarm']} ({first['entity']})" if first and first.get("alarm") else ""
    return {"red": _int(m.group(2)), "yellow": _int(m.group(3)), "top": top}


def read_info(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"version", "connected"} from vcenter_server_info, or {"error"}."""
    if not isinstance(payload, dict):
        return {"error": FAILED}
    vc = payload.get("vcenter")
    if not isinstance(vc, dict):
        return {"error": "서버 정보에 vCenter 가 없음"}
    if vc.get("authenticated") is False or vc.get("reachable") is False:
        return {"version": "", "connected": False, "why": str(vc.get("error") or "")[:60]}
    appliance = vc.get("appliance") if isinstance(vc.get("appliance"), dict) else {}
    version = str(appliance.get("version") or "")
    build = str(appliance.get("build") or "")
    return {"version": f"{version} ({build})" if version and build else version, "connected": True,
            "release": version}


# The release each vCenter last answered vcenter_server_info with, by its host as configured (lower case). Read by
# answers that say a vCenter's version without asking it again: the legacy refusal ("vSphere 7.0 인프라(레거시
# vCenter)") makes no call at all, and the every-environment answer heads each target with it (targets.py). A
# version never read is not said -- rule 4, nothing from a guess.
_RELEASES: Dict[str, str] = {}


def note_release(host: str, info: Dict[str, Any]) -> None:
    release = str((info or {}).get("release") or "")
    if host and release:
        _RELEASES[host.strip().lower()] = release


def known_release(host: str) -> str:
    return _RELEASES.get((host or "").strip().lower(), "")


def platform_of(host: str, estate: Optional[List["Infra"]] = None) -> str:
    """VCF, LEGACY or UNSURE: the family infras() gives the vCenter of this host; "" when none is it."""
    host = (host or "").strip().lower()
    for one in (infras(_no_call) if estate is None else estate):
        for site in one.sites:
            if site.host.strip().lower() == host:
                return site.platform
    return ""


def kind_label(host: str, release: str = "") -> str:
    """"vSphere 7.0", "VCF 9.x", "vCenter 8.0 (VCF 여부 미확인)" for a vCenter whose version was read; "" when not."""
    release = release or known_release(host)
    top = release_of({"release": release})
    if not top or len(top) < 2:
        return ""
    platform = platform_of(host)
    if not platform:
        return f"vCenter {top[0]}.{top[1]}"
    return kind_of(platform, [{"release": release}])[0]


# "8.0 vCenter 에 VM 몇 대 있어" (159, 12-29): the 9.x vCenter's VMs, since a vCenter is chosen by its name alone. The whole sentence or nothing -- a
# vCenter by its version (or 레거시), one kind of object, and a list or a count of it -- so an upgrade, a document, a "말고", a period and every other
# word keep the answer they had. "vSphere 8" and a bare "8.0 호스트" may be the hosts' own ESXi version: those are only told whose answer it is.
_VC_WORD = r"(?:vcenter|브이센터)(?:\s*(?:서버|server))?"
_VC_NUMBER = r"(?P<{0}>[6-9](?:\.\d{{1,2}}){{0,2}})(?:\.x)?(?:\s*버전)?"
_LISTED = (r"\s*(?:(?:에|에서|의|에\s*있는)\s+|\s)(?P<ask>(?:(?:켜진|꺼진)\s*)?(?:vms?|가상\s*머신|(?:esxi\s*)?호스트|클러스터|데이터\s*스토어)\s*(?:은|는|이|가|들)?\s*"
           r"(?:목록|리스트|총\s*(?:메모리|v?cpu|코어)|(?:메모리|v?cpu|코어)\s*(?:합계|총합|총량)|(?:총\s*)?(?:몇\s*(?:대|개)|개수|수|대수)|용량|(?:을|를)?\s*(?:좀\s*)?(?=(?:보여|알려)\s*(?:줘|주)))(?:\s*(?:을|를|은|는|이|가))?(?:\s*(?:야|예요|이야|인가요|인지|있어요?|있나요?|있습니까|있는지|돼요?))?"
           r"(?:\s*(?:좀\s*)?(?:(?:보여|알려)\s*(?:줘요?|주세요|줄래요?)|(?:조회|확인)(?:\s*해\s*(?:줘요?|주세요))?))?)\s*[?.!~]*")
_BY_VERSION = re.compile(rf"\s*(?:(?P<vc>{_VC_WORD}\s*(?:버전\s*)?{_VC_NUMBER.format('a')}|{_VC_NUMBER.format('b')}\s*{_VC_WORD}|(?:레거시|legacy)\s*{_VC_WORD})"
                         rf"|vsphere\s*(?:버전\s*)?{_VC_NUMBER.format('c')}|(?P<d>[6-9]\.\d))(?={_LISTED})", re.I)


class ByVersion(NamedTuple):
    said: str                                             # "8.0", "" for 레거시
    ask: str                                              # what is asked of it: "VM 몇 대 있어"
    vcenter: bool                                         # the sentence says vCenter: that one is meant


def vcenter_by_version(request: str) -> Optional[ByVersion]:
    """The vCenter a list or a count is asked of by its version or as the legacy one; None for any other sentence."""
    text = " ".join((request or "").split())
    if len(text) > 80:
        return None
    m = _BY_VERSION.match(text)
    ask = re.fullmatch(_LISTED, text[m.end():], re.I) if m else None
    if ask is None:
        return None
    return ByVersion(m.group("a") or m.group("b") or m.group("c") or m.group("d") or "", ask.group("ask"), bool(m.group("vc")))


def _is_version(release: str, said: str) -> bool:
    return release == said or release.startswith(said + ".")


async def of_version(asked: ByVersion, estate: List["Infra"]) -> Tuple[List["Infra"], bool]:
    """(the infrastructures of that version, whether every vCenter's version is known). Asked only where not read yet."""
    if not asked.said:
        return [i for i in estate if i.platform == LEGACY], True
    if any(s.host and not known_release(s.host) for i in estate for s in i.sites):
        await read_rows(estate)
    hits = [i for i in estate if any(_is_version(known_release(s.host), asked.said) for s in i.sites)]
    return hits, all(known_release(s.host) for i in estate for s in i.sites)


def none_of_version(asked: ByVersion, estate: List["Infra"], sure: bool) -> str:
    """What is said over the default vCenter's answer where no vCenter is of the version asked: its VMs were shown as that one's (sweep of 12-29).
    "" for "8.0 호스트 목록", which may be the hosts' own ESXi version, and where nothing was read of any."""
    if not asked.vcenter and re.search(r"호스트", asked.ask):
        return ""
    known = [(s.host, known_release(s.host)) for i in estate for s in i.sites if s.host and known_release(s.host)]
    if asked.said and not known:
        return ""
    said = f"{asked.said}{'' if '.' in asked.said else '.x'}" if asked.said else "레거시"
    have = ", ".join(f"{_short(h)} {'.'.join(r.split('.')[:max(2, asked.said.count('.') + 1)])}" for h, r in known[:4]) + (" 등" if len(known) > 4 else "")
    none = f"{said} vCenter 는 등록돼 있지 않습니다{f'(등록된 vCenter: {have})' if have else ''}." if sure else \
        f"버전을 읽은 vCenter({have}) 가운데 {said} 은(는) 없고, 버전을 읽지 못한 vCenter 가 있습니다."
    return f"{none} 아래는 기본 vCenter 에서 읽은 것입니다."


def infra_of(host: str, estate: List["Infra"]) -> Optional["Infra"]:
    """The infrastructure one of whose vCenters is `host`: a legacy vCenter's own, a VCF domain's instance."""
    host = (host or "").strip().lower()
    return next((one for one in estate if any(s.host.strip().lower() == host for s in one.sites)), None)


# ------------------------------------------------------------------ the answer
NOT_READ = "읽지 못함"
RED = "🔴"


def yellow() -> str:
    """The yellow mark, by the products' BRCM_EMOJI rule (vcenter_mcp.tabledeco.yellow, the Ops heatmap):
    🟡 is Emoji 12 and the operators' Windows PCs drew it as a black box (159, 10-31), so ⚠️ unless the
    site says "modern". Read here rather than imported: one env name is not worth a guarded import, and
    test_infra holds the two to the same answer."""
    return "🟡" if os.getenv("BRCM_EMOJI", "").strip().lower() == "modern" else "⚠️"


def _gb(value: float) -> str:
    return f"{value / 1024:.1f} TB" if value >= 1024 else f"{value:g} GB"


def _n(info: Dict[str, Any], key: str, floor: bool = False) -> str:
    if key not in info:
        return "-"
    return f"{info[key]:,}" + ("+" if floor else "")


def _label(site: Site) -> str:
    # A domain SDDC Manager named no vCenter for: its row's vCenter is "-", not the domain's name twice
    # ("ks-wld09 (ks-wld09)" read as a vCenter called ks-wld09, re-QA 605-43).
    if site.unnamed:
        return f"- ({site.domain})"
    return f"{site.name} ({site.domain})" if site.domain else site.name


def _cell(text: str) -> str:
    # A product's reason for a failure is its client library's text: a line break in it ended the
    # table row there and the rest stood under the table as a line of its own (review R605-8).
    # The match starts AT a line break: with "\s*" in front a long run of spaces was tried from every
    # one of them (40,000 spaces took 8.5 s on the event loop -- re-review R605-19).
    return re.sub(r"[\r\n]+\s*", " ", text).replace("|", "/")


def _row(cells: List[str]) -> str:
    return "| " + " | ".join(_cell(c) for c in cells) + " |"


Read = List[Tuple[Site, Dict[str, Any], Dict[str, Any], Dict[str, Any]]]

# A vCenter that does not resolve or refuses the connection also comes back authenticated False (QA 605-8):
# "로그인 실패" alone sent the operator to the password when the name was wrong.
NOT_CONNECTED = "연결·로그인 실패"
# A vCenter that answered: a connection state, not a verdict. It said "정상", and on 159 the model read the list's 연결
# column as "no issues" (review R761-8; #768 G-54, the admin 11-21).
CONNECTED_OK = "연결됨"
# A vCenter past the list's calls (read_rows): not asked at all, which is not a failure of it (review R605-13).
NOT_ASKED = "묻지 않음"
NO_ACCOUNT = "연결 안 됨(계정 없음)"
UNREAD_KIND = "(버전 읽지 못함)"
_RELEASE = re.compile(r"\d+(?:\.\d+)+")


def release_of(info: Dict[str, Any]) -> Optional[Tuple[int, ...]]:
    """(9, 1, 1, 0) from the version a vCenter answered, None when it answered none."""
    m = _RELEASE.match(str(info.get("release") or ""))
    return tuple(int(n) for n in m.group(0).split(".")) if m else None


# The VCF generation a vCenter's major version belongs to (the admin, 2026-11-14). Only VCF 9 shares
# its vCenter's number; before it the bill of materials paired VCF 5 with vCenter 8, 4 with 7, 3 with 6.
VCF_GENERATION = {9: 9, 8: 5, 7: 4, 6: 3}
# The vCenter release each of those is shown as where no version was read to show ("vCenter 8.0 은
# VCF 5.x"): the same pairs the list's kinds print.
VCENTER_OF = {8: "8.0", 7: "7.0", 6: "6.7"}


def vcf_kind(top: Tuple[int, ...]) -> str:
    """"VCF 9.x", "VCF 5.x (vCenter 8.0)", "VCF (vCenter 10.0)". The vCenter version stands beside a
    generation it does not share: the generation is derived from it, not read from SDDC Manager, and a
    major version with no known generation claims none."""
    gen = VCF_GENERATION.get(top[0])
    vcenter = f"vCenter {top[0]}.{top[1] if len(top) > 1 else 0}"
    if gen is None:
        return f"VCF ({vcenter})"
    return f"VCF {gen}.x" if gen == top[0] else f"VCF {gen}.x ({vcenter})"


def kind_of(platform: str, infos: List[Dict[str, Any]]) -> Tuple[str, Tuple[Any, ...]]:
    """("VCF 9.x" | "VCF 5.x (vCenter 8.0)" | "vSphere 8.0" | "vCenter 8.0 (VCF 여부 미확인)" |
    "… (버전 읽지 못함)", sort key) from the
    versions read of an infrastructure's vCenters -- the highest one. Never from the name or the
    configuration: "ks-vcs7" running 8.0 is vSphere 8.0, and a vCenter that did not answer has no kind
    to show (rule 1). The order stays the vCenter version's, so a VCF 5.x sits with the 8s.
    The key orders newest first: the major version, VCF before vSphere within it, then the whole
    version (9.1.1 before 9.1.0 before 9.0.2 -- by major.minor alone the fourth chip went to an older
    instance, re-QA 605-28); unread last."""
    family = {VCF: "VCF", UNSURE: "vCenter"}.get(platform, "vSphere")
    # VCF, then the one that may be either, then vSphere.
    rank = {VCF: 0, UNSURE: 1}.get(platform, 2)
    found = sorted(r for r in (release_of(i) for i in infos) if r)
    if not found:
        # Both marks: without the second, an unread row looked like a kind that was merely not read (QA 620-7).
        return f"{family} {UNREAD_KIND}" + (f" {UNSURE_KIND}" if platform == UNSURE else ""), (1, 0, rank, ())
    top = found[-1]
    if platform == UNSURE:
        # Its own version and what is not known of it: a generation would be a claim (review R605-2).
        kind = f"vCenter {top[0]}.{top[1]} {UNSURE_KIND}"
    else:
        kind = vcf_kind(top) if platform == VCF else f"vSphere {top[0]}.{top[1]}"
    return kind, (0, -top[0], rank, tuple(-n for n in top[1:]))


OVERVIEW_QUESTION = "어느 인프라의 현황을 볼까요?"


@dataclass
class Frame:
    """What stands around an answer that is not the answer itself: `lead` above it (no infrastructure of
    the kind asked for -- what follows is what there is instead), `notes` under its headline (what of the
    sentence could not be told apart)."""
    lead: Tuple[str, ...] = ()
    notes: Tuple[str, ...] = ()
    none: str = ""       # the kind none is of, for `used`: counted against the cap with the rest
    # More of `used` the caller sends with the answer (the hand-over's asked_as, vm_check): in it from the start, so
    # the cap is measured with them (#710 re-check R1: added after build() fitted, 2,839 chars at a 2,800 cap).
    used: Optional[Dict[str, Any]] = None
    # `notes` as the cap gets tight: the "…는 뺌: <names>" line with its count alone. Without it the names stood while
    # the cap took the tables -- five tables became one and rows went, for names an operator can ask again for
    # (QA 620-5). None: the notes have nothing to give up.
    brief: Optional[Tuple[str, ...]] = None

    def tight(self) -> "Frame":
        """The frame with its notes given up as far as they go (the lead is the answer's first sentence and stays)."""
        return replace(self, notes=self.brief) if self.brief is not None else self


def _head(infra: Infra, read: Read, skipped: List[Site], how: str, frame: Optional[Frame] = None,
          keep: Optional[int] = None) -> List[str]:
    """The headline and the line about what was not read. The count is of every vCenter of the
    infrastructure, read or not, shown or not (re-QA 605-14)."""
    frame = frame or Frame()
    kind, _ = kind_of(infra.platform, [info for *_, info in read])
    lines = list(frame.lead)
    lines.append(f"**{infra.name} 인프라 현황** — {kind}, vCenter {len(read) + len(skipped)}개, {how}.")
    lines += list(frame.notes)
    if skipped:
        lines.append(f"읽지 않은 vCenter: {_some([s.name for s in skipped], keep)} — 한 번에 {MAX_SITES}개까지 읽음.")
    return lines


def compose_compact(infra: Infra, read: Read, skipped: List[Site], shown: Optional[int] = None,
                    frame: Optional[Frame] = None, keep: Optional[int] = None) -> str:
    """One table, one row per vCenter, for a site with more vCenters than five tables fit (QA 605-2:
    7 vCenters were 2,920 chars against 2,800). Every item is still there, folded into a cell; `shown`
    lists only the first vCenters, says how many of how many and names the rest -- a row is never dropped
    unsaid, and "ask by name" was no way to the rest: a named vCenter is not this overview (re-QA 605-17).
    `keep` names that many of the vCenters left out and counts the rest (None: all of them): fourteen long
    names were more than the rows they stood for (re-QA 605-42)."""
    total = len(read)
    rows = read if shown is None else read[:shown]
    lines = _head(infra, read, skipped, "vCenter 가 많아 한 표로 줄임", frame, keep)
    if len(rows) < total:
        lines.append(f"답 상한 때문에 vCenter {total}개 중 {len(rows)}개 표시(showing {len(rows)} of {total}).")
        lines.append(f"표에 없는 vCenter: {_some([s.name for s, *_ in read[len(rows):]], keep)}")
    head = ["구분", "vCenter", "버전", "클러스터/호스트", "VM(켜짐)", "데이터스토어(여유)", f"알람 {RED}/{yellow()}"]
    lines += ["", _row(head), "|" + "---|" * len(head)]
    for site, ov, al, info in rows:
        if site.call is None:
            lines.append(_row([site.platform, _label(site) if site.unnamed else site.name, NO_ACCOUNT, "-", "-", "-", "-"]))
            continue
        if "error" in info:
            version = NOT_READ
        else:
            version = (info.get("version") or "-") if info.get("connected") else NOT_CONNECTED
        if "error" in ov:
            sizes = [NOT_READ, "-", "-"]
        else:
            fl = ov.get("floor", False)
            free = f"({ov['free_pct']:g}%)" if "free_pct" in ov else ""
            sizes = [f"{_n(ov, 'clusters', fl)}/{_n(ov, 'hosts', fl)}", f"{_n(ov, 'vms', fl)}({_n(ov, 'on')})",
                     f"{_n(ov, 'datastores', fl)}{free}"]
        alarms = NOT_READ if "error" in al else f"{al['red']}/{al['yellow']}"
        lines.append(_row([site.platform, site.name, version] + sizes + [alarms]))
    return "\n".join(lines)


def compose(infra: Infra, read: Read, skipped: List[Site], terse: bool = False, alarm_names: bool = True,
            frame: Optional[Frame] = None) -> str:
    """The reply: a headline and one table per item. `read` is [(site, overview, alarms, info)]."""
    lines = _head(infra, read, skipped, "항목별", frame)

    def why(part: Dict[str, Any]) -> str:
        return NOT_READ if terse else f"{NOT_READ}: {part.get('error', '')}".rstrip(": ")

    # ① vCenter
    lines += ["", "**① vCenter**", _row(["구분", "vCenter", "버전", "연결"]), "|---|---|---|---|"]
    for site, ov, al, info in read:
        if site.call is None:
            lines.append(_row([site.platform, _label(site), "-", NO_ACCOUNT]))
        elif "error" in info:
            lines.append(_row([site.platform, _label(site), "-", why(info)]))
        else:
            state = CONNECTED_OK if info.get("connected") else (NOT_CONNECTED + (f": {info['why']}" if info.get("why") and not terse else ""))
            lines.append(_row([site.platform, _label(site), info.get("version") or "-", state]))

    live = [(s, ov, al) for s, ov, al, _ in read if s.call is not None]
    if not live:
        # Nothing was asked: four tables with a header and no row read as an answer that failed (re-QA 605-33).
        return "\n".join(lines + ["", "vCenter 계정이 없어 ②~⑤(클러스터·호스트, 가상 머신, 스토리지, 알람)는 읽지 못함."])

    # ② 클러스터·호스트
    lines += ["", "**② 클러스터·호스트**", _row(["구분", "vCenter", "데이터센터", "클러스터", "호스트"]), "|---|---|---|---|---|"]
    for site, ov, _ in live:
        if "error" in ov:
            lines.append(_row([site.platform, site.name, why(ov), "-", "-"]))
        else:
            fl = ov.get("floor", False)
            lines.append(_row([site.platform, site.name, _n(ov, "datacenters", fl), _n(ov, "clusters", fl), _n(ov, "hosts", fl)]))

    # ③ 가상 머신
    lines += ["", "**③ 가상 머신**", _row(["구분", "vCenter", "전체", "켜짐", "꺼짐"]), "|---|---|---|---|---|"]
    for site, ov, _ in live:
        if "error" in ov:
            lines.append(_row([site.platform, site.name, why(ov), "-", "-"]))
        else:
            fl = ov.get("floor", False)
            lines.append(_row([site.platform, site.name, _n(ov, "vms", fl), _n(ov, "on"), _n(ov, "off")]))

    # ④ 스토리지
    lines += ["", "**④ 스토리지**", _row(["구분", "vCenter", "데이터스토어", "총 용량", "여유"]), "|---|---|---|---|---|"]
    for site, ov, _ in live:
        if "error" in ov:
            lines.append(_row([site.platform, site.name, why(ov), "-", "-"]))
        else:
            fl = ov.get("floor", False)
            total = _gb(ov["capacity_gb"]) if "capacity_gb" in ov else "-"
            free = f"{_gb(ov['free_gb'])} ({ov['free_pct']:g}%)" if "free_gb" in ov else "-"
            lines.append(_row([site.platform, site.name, _n(ov, "datastores", fl), total, free]))

    # ⑤ 알람
    head = ["구분", "vCenter", f"{RED} red", f"{yellow()} yellow"] + (["대표 알람"] if alarm_names else [])
    lines += ["", "**⑤ 트리거된 알람**", _row(head), "|" + "---|" * len(head)]
    for site, _, al in live:
        if "error" in al:
            lines.append(_row([site.platform, site.name, why(al), "-"] + (["-"] if alarm_names else [])))
        else:
            lines.append(_row([site.platform, site.name, str(al["red"]), str(al["yellow"])]
                              + ([al.get("top") or "-"] if alarm_names else [])))
    return "\n".join(lines)


ALL_CHIP = "VMware 인프라 현황 보여줘"
# The chip is the very sentence infrafleet asks Operations: one spelling, so the two cannot drift apart.
VCF_CHIP = infrafleet.REQUEST
CHIPS = 4
# What a failed vCenter costs in `used`: the first few by name, the rest as a count.
READ_NAMED = 4


def chip_name(infra: Infra) -> str:
    """The infrastructure's name as a chip writes it: in quotes when it is a kind word and nothing else names it
    (_quoted_labels) -- unquoted, "vsphere 인프라 현황 보여줘" is the vSphere kind's list, so the chip was dropped."""
    return f"'{infra.name}'" if not _labels(infra) and _quoted_labels(infra) else infra.name


def chip_for(infra: Infra) -> str:
    return f"{chip_name(infra)} 인프라 현황 보여줘"


def topology_chip(infra: Infra) -> str:
    """The sentence that draws a legacy infrastructure's topology alone (run_topology): with the estate word, as
    every name this module takes ("ks-vcs7 토폴로지" alone is the fleet router's -- the copy's vSphere picture)."""
    return f"{chip_name(infra)} 인프라 토폴로지 보여줘"


def topology_head(infra: Infra) -> str:
    return f"**{infra.name} 인프라 토폴로지**"


def topology_sections(infra: Infra, topo: Optional["infratopo.Topology"], kind: str = "", instead_of: str = ""):
    """[(the section at the top of the answer, what used.topology says, the chip it brings or "")], fullest first;
    None when the answer has no topology (not legacy, or switched off). A read that failed is one line, and past
    the cap the picture is the chip that draws it alone -- the tables are never what gives way to it.

    At the top (the admin, 11-17 11:29: "토폴로지가 항상 젤 위에 있어야해"), so its first line is the first line of
    the answer -- the one a small model relays alone (re-QA 605-45). It says whose infrastructure and what kind
    it is, and that the tables follow; the tables' own headline stays as it was, right under the picture."""
    if topo is None:
        return None
    head = topology_head(infra) + (f" — {kind}," if kind else " —")
    if instead_of:
        # A VCF infrastructure whose picture Operations did not give (`instead_of` says why): the vCenter's own, so
        # the topology is still on top. No chip past the cap -- the sentence that draws this one alone is a legacy
        # infrastructure's, and Operations' picture is what could not be had.
        if topo.error:
            return [(f"{head} 토폴로지를 읽지 못함: 플릿 구성도는 {instead_of}, vCenter 토폴로지는 {topo.error}. "
                     "항목별 현황은 아래.", "failed", "")]
        lead = (f"{head} {infratopo.SHAPE}(VM 은 그리지 않음) — 플릿 구성도 대신 vCenter 의 토폴로지: {instead_of}. "
                "항목별 현황은 그림 아래.")
        out = [(f"{lead}\n{text}", used, "") for text, used in infratopo.drawings(topo)]
        out.append((f"{head} 답 상한 때문에 vCenter 토폴로지를 뺌(플릿 구성도는 {instead_of}). 항목별 현황은 아래.",
                    "left out", ""))
        return out
    if topo.error:
        return [(f"{head} 토폴로지를 읽지 못함: {topo.error}. 항목별 현황은 아래.", "failed", "")]
    lead = f"{head} {infratopo.SHAPE}(VM 은 그리지 않음). 항목별 현황은 그림 아래."
    out = [(f"{lead}\n{text}", used, "") for text, used in infratopo.drawings(topo)]
    chip = topology_chip(infra)
    out.append((f"{head} 답 상한 때문에 그림을 뺌: '{chip}' 로 따로 볼 수 있음. 항목별 현황은 아래.", "chip", chip))
    return out


# Short: the note is measured against the cap with the reply, and every word of it is one the alert table cannot have.
FLEET_NOTE = (" Operations' ```mermaid block and its lines under the tables go out as they are; never add vCenter alarms "
              "and Operations alerts.")


def fleet_tops(name: str, fleet: "infrafleet.Fleet", kind: str = "", below: str = "항목별 현황",
               fallback=None):
    """[(the section at the top, what used.topology says, the chip it brings or "")] for a VCF answer, fullest first:
    Operations' fleet picture as Operations drew it, then the line that leaves a chip which draws it alone. Where
    Operations gave none: the vCenter's own topology (`fallback`, topology_sections), else one line that says why."""
    head = f"**{name} 인프라 토폴로지**" + (f" — {kind}," if kind else " —")
    if fleet.drawn:
        chip = infrafleet.DRAW_CHIP
        return [(f"{head} {infrafleet.SHAPE}. {below}은 그림 아래.\n{fleet.chart}{outside_line(fleet)}", "fleet", ""),
                (f"{head} 답 상한 때문에 플릿 구성도를 뺌: '{chip}' 로 따로 볼 수 있음. {below}은 아래.", "fleet chip", chip)]
    if fallback:
        return fallback
    return [(f"{head} 플릿 구성도를 읽지 못함: {fleet.why}. {below}은 아래.", "failed", "")]


def outside_line(fleet: "infrafleet.Fleet") -> str:
    """Under a picture laid over a list of several VCF infrastructures: whose it is, and which of the listed ones
    are not in it -- the alerts and the status line under the list are of the same Operations, so of the same ones.
    Without it "VCF 9.x 환경 2개" over one instance's picture read as both (R716-3)."""
    if not fleet.outside:
        return ""
    ops = f"Operations({fleet.source})" if fleet.source else "이 Operations"
    return (f"\n※ 이 구성도와 아래 Operations 알림·상태 주의는 {ops} 가 수집하는 인프라의 것입니다 — "
            f"그림에 없는 인프라: {', '.join(fleet.outside)}.")


def _chip_steps(lead: List[str], ops: List[str], own: List[str]):
    """The chips of a VCF answer, fullest first: the chip that draws a picture left out, Operations' follow-ups (what
    to do about what is not GREEN, worst first), then the answer's own -- MAX_CHIPS in all, given up from the end."""
    chips = list(dict.fromkeys(lead + ops + own))[:infrafleet.MAX_CHIPS]
    for n in range(len(chips), -1, -1):
        yield chips[:n]


def with_fleet(candidates, tops, fleet: "infrafleet.Fleet", frame: Optional[Frame] = None):
    """Each of the answer's shapes, as it was, inside Operations' part: the picture above it (under a frame's lead, as
    with_topology), Operations' alerts by object and its status line under it, Operations' chips in front of its own.

    What gives way, in order, before the shape itself does (a table never gives way to any of this -- #710 F1): the
    answer's own chips, the alert table's rows (the objects with most alerts stay; then one line that names each
    with its count; then their count alone), Operations' chips from the least severe, the alert line, and only then
    the picture -- to the line with the chip that draws it -- and last the status line. After that the shape as main
    sends it, to the byte."""
    lead = "\n".join(frame.lead) + "\n" if frame and frame.lead else ""
    blocks = infrafleet.alert_blocks(fleet)
    status = infrafleet.readable_status(fleet.status) if fleet.drawn else ""

    def made(payload, text, used, block, said, chips):
        reply = payload["reply"]
        top, rest = (lead, reply[len(lead):]) if lead and reply.startswith(lead) else ("", reply)
        # With no section on top the reply is the shape's own, to the byte, and Operations' lines follow it.
        parts = [f"{top}{text}", rest, block, status] if text else [reply, block, status]
        more = {"topology": used}
        if fleet.state != "ok":
            more["fleet"] = fleet.state
        if said:
            more["ops_alerts"] = said
        out = dict(payload, reply="\n\n".join(p for p in parts if p), used=dict(payload["used"], **more))
        if used == "fleet":
            out["note"] = payload["note"] + FLEET_NOTE
        elif used not in ("failed", "fleet chip", "left out", "dropped"):
            out["note"] = payload["note"] + infratopo.chart_note()
        out.pop("next", None)
        if chips:
            out["next"] = chips
        return out

    for payload in candidates:
        own = list(payload.get("next") or [])
        ops = fleet.chips if fleet.drawn else []
        for text, used, chip in tops:
            first = [chip] if chip else []
            if not blocks:
                for chips in _chip_steps(first, ops, own):
                    yield made(payload, text, used, "", "", chips)
                continue
            # Every chip with the whole alert table; Operations' chips alone while the table folds to a line that
            # still names each object; that line down to CHIPS_KEPT of them; then the count alone, and the chips.
            for chips in _chip_steps(first, ops, own):
                if len(chips) < len(first + ops):
                    break
                yield made(payload, text, used, *blocks[0], chips)
            every = list(dict.fromkeys(first + ops))[:infrafleet.MAX_CHIPS]
            named = [b for b in blocks if b[1] != "counted"] or blocks
            tables = [b for b in named if b[1] != infrafleet.LISTED]
            fewer = range(len(every) - 1, min(len(every), len(first) + infrafleet.CHIPS_KEPT) - 1, -1)
            for block, said in tables:
                yield made(payload, text, used, block, said, every)
            # The narrow table before the line (the admin, 11-17: ⑤ carries the alerts of the picture's objects):
            # Operations' chips past CHIPS_KEPT, the least severe, are what it may cost -- never more than the line
            # itself already cost them below.
            for n in fewer:
                for block, said in tables[-len(infrafleet.NARROW):]:
                    yield made(payload, text, used, block, said, every[:n])
            for block, said in named[len(tables):]:
                yield made(payload, text, used, block, said, every)
            for n in fewer:
                for block, said in named[len(tables):]:
                    yield made(payload, text, used, block, said, every[:n])
            for chips in _chip_steps(first, ops, []):
                yield made(payload, text, used, *blocks[-1], chips)
            # The alert line itself before the picture: the answer then says nothing of Operations' alerts (used says
            # it was left out) -- the picture is what the admin wants on top of every answer.
            for chips in _chip_steps(first, ops, []):
                yield made(payload, text, used, "", "left out", chips)
        if status:
            # The picture and the line about it gone: what needs action stays, with the chip that draws the picture.
            yield made(payload, "", "dropped", "", "", [infrafleet.DRAW_CHIP])
            yield made(payload, "", "dropped", "", "", [])
        # As with_topology: the marker only where it fits, then the shape as main sends it.
        yield dict(payload, used=dict(payload["used"], topology="dropped"))
        yield payload


def with_topology(candidates, sections, frame: Optional[Frame] = None):
    """Each of build()'s shapes, as it was, with the topology section above it (fullest first, then the chip line),
    and then without: a table never gives way to the picture -- the picture gives way at every step first.

    Above everything but a frame's lead: a sentence that says the answer is not what was asked ("연동된 VCF 환경이
    없습니다 …", "'ks-vcs7' 이라는 VM 은 … 찾지 못해 …") stays the first line, because a small model relays the first
    sentence alone (re-QA 605-45) -- the picture is right under it, above the headline and the tables."""
    lead = "\n".join(frame.lead) + "\n" if frame and frame.lead else ""
    for payload in candidates:
        reply = payload["reply"]
        top, rest = (lead, reply[len(lead):]) if lead and reply.startswith(lead) else ("", reply)
        for text, used, chip in sections or ():
            out = dict(payload, reply=f"{top}{text}\n\n{rest}", used=dict(payload["used"], topology=used))
            if used not in ("failed", "chip"):
                out["note"] = payload["note"] + infratopo.chart_note()
            if chip:
                out["next"] = list(payload.get("next") or []) + [chip]
            yield out
        if sections:
            # The marker only where it fits: next to a shape main's answer just fits, its 27 chars put that shape over
            # the cap, and the ladder fell to one table (review F1, demo inventory at 976~1000) -- then the shape as
            # main sends it, to the byte.
            yield dict(payload, used=dict(payload["used"], topology="dropped"))
        yield payload


def followups(infra: Optional[Infra], estate: List[Infra]) -> List[str]:
    """After one infrastructure's answer: the way back to the list when there is one (two or more
    infrastructures -- with one, the sentence is not this module's), and "VCF 인프라 현황" for a VCF
    infrastructure where that is another answer than this one. No per-vCenter chip: the vCenter's name would reach the
    product in the sentence, where it reads as an object to filter on."""
    out = [ALL_CHIP] if len(estate) > 1 else []
    if infra is None or infra.platform != VCF:
        return out
    # "VCF 인프라 현황" is this very answer since 11-17 (the fleet picture is on top of it) unless several VCF
    # infrastructures are registered -- then it is their list. With the topology off it is Operations' answer, as on main.
    again = fleet_on() and sum(1 for i in estate if i.platform == VCF) < 2
    return out if again else out + [VCF_CHIP]


def read_summary(ask_read: Optional[Dict[str, str]]) -> Tuple[str, Dict[str, str]]:
    """("36 read, 0 failed", {vCenter: what was not read}) from run()'s "<vCenter host>:<key>" -> state.

    The reply is capped on the wire, `used` included: one line per call (three per vCenter, about 108
    chars) was 1,291 of 2,797 chars at 12 vCenters and cost a vCenter's row (re-QA 605-13). What was read
    is a count; what was not is one short entry per vCenter -- one word when every call of it ended the
    same way -- and past READ_NAMED vCenters a count: ten dead vCenters' entries alone put a 1,500 cap
    over (re-QA 605-22), and each is already a row that says 읽지 못함."""
    ask_read = ask_read or {}
    asked: Dict[str, int] = {}
    bad: Dict[str, List[Tuple[str, str]]] = {}
    # Not asked is not failed: the list's 37th vCenter on was counted "failed" and named in used.read beside the
    # ones that did fail, with no line in the answer to say why (review R605-13).
    skipped = sum(1 for state in ask_read.values() if state == "skipped")
    for key, state in ask_read.items():
        if state == "skipped":
            continue
        site, _, what = key.rpartition(":")
        asked[site] = asked.get(site, 0) + 1
        if state != "ok":
            bad.setdefault(site, []).append((what, state))
    failed = sum(len(v) for v in bad.values())
    out: Dict[str, str] = {}
    for site, parts in list(bad.items())[:READ_NAMED]:
        states = {state for _, state in parts}
        whole = len(parts) == asked[site] and len(states) == 1
        out[site] = states.pop() if whole else ", ".join(f"{what} {state}" for what, state in sorted(parts))
    if len(bad) > READ_NAMED:
        out["…"] = f"외 vCenter {len(bad) - READ_NAMED}대"
    calls = f"{len(ask_read) - failed - skipped} read, {failed} failed"
    return calls + (f", {skipped} not asked" if skipped else ""), out


def build(infra: Infra, read, skipped: Optional[List[Site]] = None, ask_read: Optional[Dict[str, str]] = None,
          limit: Optional[int] = None, estate: Optional[List[Infra]] = None,
          frame: Optional[Frame] = None, topo: Optional["infratopo.Topology"] = None,
          fleet: Optional["infrafleet.Fleet"] = None) -> Dict[str, Any]:
    """One infrastructure's payload within the cap: the fullest shape that fits, then without alarm names,
    then terse cells, then one table for every vCenter, then that table for as many vCenters as fit (and it
    names the rest). `skipped` are the infrastructure's vCenters that were not read (past MAX_SITES).
    `topo` is a legacy vCenter's topology (infratopo): at every one of those shapes it is tried above the
    tables, folded, then as a chip, before the shape is given up (with_topology)."""
    limit = limit or cap()
    skipped = list(skipped or [])
    calls, not_read = read_summary(ask_read)
    base = {"status": "ok", "ok": True,
            "note": ("One infrastructure read in one call; print `reply` as is -- every table, every row. "
                     "A cell that says 읽지 못함 was not read: do not fill it in."),
            "used": {"source": "gateway-infra", "view": "infra", "infra": infra.name, "calls": calls,
                     "read": not_read, **({"none": frame.none} if frame and frame.none else {}),
                     **((frame.used or {}) if frame else {})}}

    chips = followups(infra, estate if estate is not None else [infra])
    kind = kind_of(infra.platform, [info for *_, info in read])[0] if topo is not None or fleet is not None else ""
    # The frame's notes with their names given up (Frame.brief) come before any of the tables does -- a column, a cell's
    # reason, a row (QA 620-5); the chip still outlives both, as it outlives a column. Only where nothing main's ladder
    # kept is lost for it (never_less): at 1040 the names' room made five tables fit with the topology line and both
    # chips gone, where main had one table under the topology line and its chips (review R761-4).
    main = _fitted(_build_shapes(infra, read, skipped, base, chips, [frame], topo, fleet, kind, frame), limit)
    if frame is None or frame.brief is None:
        return main
    tight = _fitted(_build_shapes(infra, read, skipped, base, chips, [frame, frame.tight()], topo, fleet, kind, frame), limit)
    return tight if never_less(tight, main) else main


def _fitted(shaped, limit: int) -> Dict[str, Any]:
    """The first shape within the cap, else the last (the smallest, which still says what it left out)."""
    return fitting_or_last(shaped, limit, {})


def never_less(new: Dict[str, Any], old: Dict[str, Any]) -> bool:
    """Whether `new` keeps what `old` kept besides the notes' names: a section on top (the topology or Operations'
    picture, as a picture or as its chip line) where `old` had one, and every chip of `old`."""
    gone = (None, "dropped")
    if (old.get("used") or {}).get("topology") not in gone and (new.get("used") or {}).get("topology") in gone:
        return False
    return set(old.get("next") or []) <= set(new.get("next") or [])


def _build_shapes(infra: Infra, read, skipped: List[Site], base: Dict[str, Any], chips: List[str], frames: List[Any],
                  topo, fleet, kind: str, frame: Optional[Frame]):
    """build()'s shapes, fullest first, with the frames given: [frame] is main's ladder, [frame, frame.tight()] the
    one where the notes' names give way before the tables do."""
    not_read = base["used"]["read"]

    def five():
        yield compose(infra, read, skipped, terse=False, alarm_names=True, frame=frames[0])
        for names, terse in ((True, False), (False, False), (False, True))[1 if len(frames) == 1 else 0:]:
            yield compose(infra, read, skipped, terse=terse, alarm_names=names, frame=frames[-1])

    # used.read as a count: what the last steps give up, as the list does (re-QA 605-42: fourteen
    # vCenters that did not answer were 1,346 chars against 1,000).
    slim = dict(base, used=dict(base["used"], read={"…": f"vCenter {len(not_read)}대"} if not_read else {}))

    def one_table():
        for fr in frames:
            yield base, compose_compact(infra, read, skipped, frame=fr)
        # A row before a name: each row count is tried with every name of what it leaves out, then a
        # few of them, then their count.
        # Past here a row is what gives way: the notes' names have gone already (frames[-1]).
        for shown in range(len(read) if skipped else len(read) - 1, 0, -1):
            for keep, shell in ((None, base), (NAMED, base), (0, base), (0, slim)):
                yield shell, compose_compact(infra, read, skipped, shown if shown < len(read) else None, frames[-1], keep)

    def candidates():
        with_chips = (True, False) if chips else (False,)

        def payload(reply, with_next, shell=base):
            return dict(shell, reply=reply, **({"next": chips} if with_next else {}))
        # Five tables: the chip outlives a column (as before).
        replies = list(five())
        for with_next in with_chips:
            for reply in replies:
                yield payload(reply, with_next)
        # One table: every step drops a vCenter's row, so the chip goes first at each (re-QA 605-16:
        # 12 vCenters answered 11 rows with the chip still on).
        for shell, reply in one_table():
            for with_next in with_chips:
                yield payload(reply, with_next, shell)

    if fleet is not None:
        # A VCF infrastructure (the admin, 11-17 14:10): Operations' fleet picture on top, its alerts and status line
        # under the tables, its chips -- or, where Operations gave no picture of it, the vCenter's own topology.
        tops = fleet_tops(infra.name, fleet, kind, fallback=topology_sections(infra, topo, kind, fleet.why))
        return with_fleet(candidates(), tops, fleet, frame)
    return with_topology(candidates(), topology_sections(infra, topo, kind), frame)


class Unanswered(Exception):
    """Raised only for the sentence that was Operations' own before 11-17 ("VCF 인프라 현황"), so the hand-over lets
    Operations answer it as it did -- never worse than main: no vCenter of the infrastructure answered anything, or
    Operations answered and its answer could not be laid over these tables (OPERATIONS_OWN). For a sentence that
    picks an infrastructure by name Operations' answer is not what main gave, and that one keeps the vCenter's
    topology and the line that says why."""


# Operations answered "VCF 인프라 현황" and the answer is not this infrastructure's picture: none of the configured
# names stands in it (VC_HOST an address or an alias, R716-2), or it holds no picture at all. Main sent that answer
# out; so does the sentence still. A failure or a timeout is not an answer: those keep the vCenter's topology.
OPERATIONS_OWN = (infrafleet.NOT_COVERED, infrafleet.NO_CHART)


async def run(infra: Infra, limit: Optional[int] = None, estate: Optional[List[Infra]] = None,
              frame: Optional[Frame] = None, must_read: bool = False) -> Dict[str, Any]:
    """Ask every vCenter of one infrastructure its overview, alarms and version, all in parallel, and merge.

    Each call is held to CALL_TIMEOUT and what is left of TOTAL_BUDGET (incident.Asker); a vCenter
    that fails or is slow is a row that says so, never a reason to drop the others (CLAUDE.md rule 3).
    """
    skipped = infra.sites[MAX_SITES:]
    in_scope = infra.sites[:MAX_SITES]
    asked: Dict[str, str] = {}
    marks: Dict[str, "infratopo.Alarms"] = {}

    async def one(site: Site):
        if site.call is None:
            return site, {}, {}, {}
        ask = Asker(site.call, CALL_TIMEOUT, TOTAL_BUDGET)
        (ov, w1), (al, w2), (info, w3) = await asyncio.gather(
            ask("overview", "vcenter_query", {"request": OVERVIEW_REQUEST}),
            ask("alarms", "vcenter_query", {"request": ALARM_REQUEST}),
            ask("info", INFO_TOOL, {}))
        parts = {"overview": read_overview(ov) if not w1 else {"error": w1},
                 "alarms": read_alarms(al) if not w2 else {"error": w2},
                 "info": read_info(info) if not w3 else {"error": w3}}
        note_release(site.host, parts["info"])
        # The topology's colours are this same alarm answer (table ⑤'s): one read, so the picture and the table
        # cannot disagree, and no call more.
        marks[site.host] = infratopo.read_marks(al, parts["alarms"].get("error", ""))
        for key, state in ask.read.items():
            # A call that returned something the reader could not use was not read either. Keyed by the
            # host as configured: two vCenters of one short name shared a key (re-QA 605-23).
            asked[f"{site.host}:{key}"] = "unread" if state == "ok" and "error" in parts[key] else state
        return site, parts["overview"], parts["alarms"], parts["info"]

    loop = asyncio.get_running_loop()
    started = loop.time()
    jobs = [one(s) for s in in_scope]
    drawn, of_fleet = has_topology(infra), has_fleet(infra)
    if drawn:
        jobs.append(read_topology(infra.sites[0]))
    elif of_fleet:
        jobs.append(read_fleet(infra.ops, [infra]))
    got = await asyncio.gather(*jobs)
    read = list(got[:len(in_scope)])
    if must_read and not any("error" not in part for _, *parts in read for part in parts if part):
        raise Unanswered(infra.name)
    topo, fleet = (got[-1], None) if drawn else (None, got[-1] if of_fleet else None)
    if must_read and fleet is not None and fleet.state in OPERATIONS_OWN:
        raise Unanswered(infra.name)
    if fleet is not None and not fleet.drawn and len(infra.sites) == 1 and infra.sites[0].call is not None:
        # Operations gave no picture of this instance: its one vCenter's own, in what is left of the budget. Asked
        # only now -- three more questions to a vCenter are not worth asking beside a picture that is there.
        topo = await read_topology(infra.sites[0], max(0.0, TOTAL_BUDGET - (loop.time() - started)))
    if topo is not None:
        # Coloured from table ⑤'s alarm read, also where a VCF instance falls back to its vCenter's picture.
        topo.alarms = marks.get(infra.sites[0].host)
    return build(infra, read, skipped, asked, limit, estate, frame, topo, fleet)


def has_fleet(infra: Infra) -> bool:
    """A VCF infrastructure's topology is Operations' fleet picture (the admin, 11-17 14:10) -- with the topology
    switched off the answer is main's."""
    return infra.platform == VCF and fleet_on()


def fleet_on() -> bool:
    return infratopo.enabled() and infrafleet.enabled()


async def read_fleet(ops: Optional[Call], pool: List[Infra]) -> "infrafleet.Fleet":
    """Operations' fleet answer and its alerts by object, when its fleet is one of `pool` (infrafleet.covers: the SDDC
    Manager or a vCenter as configured -- a stand-in name is not asked for). Never raises.

    An infrastructure named by the Operations host (OPS_VIA) is, by how it got that name, what the mounted
    Operations collects: nothing is looked for in the picture (hosts None). Looking for VC_HOST there threw the
    picture away wherever the operator wrote an address or another name than Operations shows (R716-2)."""
    if ops is None:
        return infrafleet.Fleet(why="Operations 가 연결돼 있지 않음", state="not mounted")
    hosts: Optional[List[str]] = [i.name for i in pool if not i.via] + [s.host for i in pool for s in i.sites if not s.unnamed]
    if any(i.via == OPS_VIA for i in pool):
        hosts = None
    try:
        fleet = await infrafleet.read(ops, hosts, CALL_TIMEOUT, TOTAL_BUDGET)
        fleet.source = _ops_host()
        if fleet.drawn and len(pool) > 1:
            # A list of several instances under one Operations' picture: the ones that Operations does not show.
            fleet.outside = [i.name for i in pool if i.via != OPS_VIA and not infrafleet.covers(
                fleet.text, [i.name] + [s.host for s in i.sites if not s.unnamed])]
        return fleet
    except Exception:  # noqa: BLE001 - the tables beat a crash (rule 3)
        log.exception("infra: Operations' fleet answer failed")
        return infrafleet.Fleet(why="Operations 조회 실패", state="failed")


def has_topology(infra: Infra) -> bool:
    """A legacy vCenter we can ask (the admin, 11-17): a VCF infrastructure's picture is Operations' (has_fleet)."""
    return (infra.platform == LEGACY and len(infra.sites) == 1 and infra.sites[0].call is not None
            and infratopo.enabled())


async def read_topology(site: Site, budget: Optional[float] = None) -> "infratopo.Topology":
    """The vCenter's topology, asked with the same call, timeout and budget as the tables -- in parallel with them.
    Never raises: what went wrong is the topology's one line."""
    try:
        return await infratopo.read(site.call, site.name, CALL_TIMEOUT, TOTAL_BUDGET if budget is None else budget)
    except Exception:  # noqa: BLE001 - the tables beat a crash (rule 3)
        log.exception("infra topology of %s failed", site.host)
        return infratopo.Topology(site.name, error=FAILED)


async def _with(topology, alarms):
    """(the topology, its alarms) read side by side; the alarm read never fails the picture (rule 3)."""
    topo, marks = await asyncio.gather(topology, alarms, return_exceptions=True)
    if isinstance(topo, BaseException):
        raise topo
    return topo, marks if isinstance(marks, infratopo.Alarms) else infratopo.Alarms(error=FAILED)


async def run_topology(infra: Infra, limit: Optional[int] = None,
                       estate: Optional[List[Infra]] = None) -> Dict[str, Any]:
    """"<이름> 인프라 토폴로지 보여줘": the picture alone, as folded as the cap needs (the chip of the answer's top) --
    hosts, then clusters, and past the last fold the counts in one line with the table they come from as a chip:
    always within the cap (review F2)."""
    limit = limit or cap()
    head = f"{topology_head(infra)} — {infratopo.SHAPE}(VM 은 그리지 않음)."
    chips = [chip_for(infra)] + ([ALL_CHIP] if estate is not None and len(estate) > 1 else [])
    base = {"status": "ok", "ok": True, "note": "One legacy vCenter's topology; print `reply` as is.",
            "used": {"source": "gateway-infra", "view": "topology", "infra": infra.name}}
    if not has_topology(infra):
        why = "vCenter 계정이 없음" if infra.sites and infra.sites[0].call is None else "토폴로지 그림이 꺼져 있음"
        return dict(base, reply=f"{head}\n\n토폴로지를 읽지 못함: {why}.", next=chips,
                    used=dict(base["used"], topology="off"))
    site = infra.sites[0]
    # The picture alone has no table ⑤ to share the alarm read with: asked here, next to the three topology answers.
    topo, topo.alarms = await _with(read_topology(site),
                                    infratopo.ask_marks(site.call, ALARM_REQUEST, CALL_TIMEOUT, TOTAL_BUDGET))
    if topo.error:
        return dict(base, reply=f"{head}\n\n토폴로지를 읽지 못함: {topo.error}.", next=chips,
                    used=dict(base["used"], topology="failed"))
    for text, used in infratopo.drawings(topo):
        for with_next in (True, False):
            out = dict(base, reply=f"{head}\n\n{text}", note=base["note"] + infratopo.chart_note(alone=True),
                       used=dict(base["used"], topology=used), **({"next": chips} if with_next else {}))
            if wire_len(out) <= limit:
                return out
    table = f"{infra.name} {infratopo.HOSTS_REQUEST}"
    counted = dict(base, reply=f"{head}\n\n{infratopo.counts(topo)} — 그림이 답 상한에 들어가지 않아 수만 적음. "
                                 f"클러스터별 호스트는 '{table}' 로.", next=[table],
                   used=dict(base["used"], topology="counts only"))
    # A cap under even that line keeps the line (what it is is said); the chip goes first.
    return counted if wire_len(counted) <= limit else dict(counted, next=[])


# ------------------------------------------------------------------ the list of infrastructures
# Names shown of what a line leaves out, the rest as a count: nine long names that did not answer
# put a 1,000 cap over by themselves (re-QA 605-32).
NAMED = 3
# vCenters named in a row of the list; an instance of twelve would be the whole table's width.
VCENTERS_NAMED = 4


def _some(names: List[str], keep: Optional[int] = NAMED, unit: str = "개") -> str:
    """The first `keep` names and the count of the rest; None is every name, 0 the count alone."""
    names = list(names)
    if keep is None:
        return ", ".join(names)
    if keep <= 0:
        return f"{len(names)}{unit}"
    return ", ".join(names[:keep]) + (f" 외 {len(names) - keep}{unit}" if len(names) > keep else "")


@dataclass
class Row:
    """One infrastructure in the list: what was read of its vCenters' versions and connections."""
    infra: Infra
    kind: str
    order: Tuple[Any, ...]
    versions: str
    state: str
    top: Optional[Tuple[int, ...]] = None     # the highest version read; None when none was


def vcenters_cell(infra: Infra, brief: bool = False) -> str:
    """Which vCenters the infrastructure holds: their short names, "<도메인>:<vCenter>" when a VCF
    infrastructure has several domains (the admin, 2026-11-14: which vCenter is in which domain), the
    count in front when there are several. A domain whose vCenter is not known is "-", not a guess.
    `brief` is the count alone for several: the names are what a tight cap gives up before a row."""
    if brief and len(infra.sites) > 1:
        return f"{len(infra.sites)}대"
    by_domain = infra.platform == VCF and len({s.domain for s in infra.sites}) > 1
    names = []
    for site in infra.sites:
        vc = "-" if site.unnamed else site.name
        names.append(f"{site.domain}:{vc}" if by_domain and site.domain else vc)
    if len(names) < 2:
        return names[0] if names else "-"
    return f"{len(names)}대: " + _some(names, VCENTERS_NAMED, "")


def list_row(infra: Infra, infos: List[Dict[str, Any]]) -> Row:
    """`infos` are read_info's results, one per vCenter of the infrastructure ({} for one with no account)."""
    kind, order = kind_of(infra.platform, infos)
    states = []
    for site, info in zip(infra.sites, infos):
        if site.call is None:
            states.append(NO_ACCOUNT)
        elif info.get("error") == NOT_ASKED:
            states.append(NOT_ASKED)
        elif "error" in info:
            states.append(NOT_READ)
        else:
            states.append(CONNECTED_OK if info.get("connected") else NOT_CONNECTED)
    good = states.count(CONNECTED_OK)
    state = states[0] if len(states) == 1 else (CONNECTED_OK if good == len(states)
                                                else f"{len(states)}대 중 {good}대 {CONNECTED_OK}")
    # The highest version, the one the kind is read from; a range when the vCenters differ. The last
    # one read was shown alone, which said nothing of an instance mid-upgrade (re-QA 605-29).
    found = sorted({r: str(i.get("release")) for r, i in ((release_of(i), i) for i in infos) if r}.items())
    if found:
        versions = found[-1][1] if len(found) == 1 else f"{found[0][1]}~{found[-1][1]}"
    elif all(s.call is None for s in infra.sites):
        versions = "-"
    else:
        live = [i for s, i in zip(infra.sites, infos) if s.call is not None]
        versions = NOT_ASKED if all(i.get("error") == NOT_ASKED for i in live) else NOT_READ
    return Row(infra, kind, order + (infra.name.lower(),), versions, state, found[-1][0] if found else None)


def _kinds(rows: List[Row]) -> str:
    counts: Dict[str, int] = {}
    for row in rows:
        counts[row.kind] = counts.get(row.kind, 0) + 1
    return ", ".join(f"{kind} 환경 {n}개" for kind, n in counts.items())


def compose_list(head: List[str], rows: List[Row], shown: Optional[int] = None, tail: str = "",
                 brief: bool = False, keep: int = NAMED) -> str:
    """The list under its headline: one row per infrastructure, newest first. `shown` lists only the
    first rows and then says how many of how many and names `keep` of the rest -- never cut unsaid."""
    total = len(rows)
    lines = list(head)
    visible = rows if shown is None else rows[:shown]
    if len(visible) < total:
        lines.append(f"답 상한 때문에 인프라 {total}개 중 {len(visible)}개 표시(showing {len(visible)} of {total}).")
        lines.append(f"표에 없는 인프라: {_some([r.infra.name for r in rows[len(visible):]], keep)}")
    cols = ["종류", "이름", "vCenter", "버전", "연결"]
    lines += ["", _row(cols), "|" + "---|" * len(cols)]
    for row in visible:
        lines.append(_row([row.kind, row.infra.shown, vcenters_cell(row.infra, brief), row.versions, row.state]))
    return "\n".join(lines + (["", tail] if tail else []))


def kind_chip(kind: str) -> str:
    # Without the vCenter version in brackets: "VCF 5.x 환경 보여줘" is the sentence that chooses it.
    return f"{kind.split(' (')[0]} 환경 보여줘"


def by_kind_hint(rows: List[Row], estate: List[Infra]) -> str:
    """"종류별로 보기: 'VCF 9.x 환경 보여줘', …" under a list too long for its chips (the admin,
    2026-11-14): more infrastructures than chips and two kinds or more. Only sentences this module
    takes as that kind, and only kinds that were read."""
    kinds = list(dict.fromkeys(r.kind for r in rows))
    if len(rows) <= CHIPS or len(kinds) < 2:
        return ""
    asks = [kind_chip(k) for k in kinds if UNREAD_KIND not in k and ask(kind_chip(k), estate)[0] == "kind"]
    return "종류별로 보기: " + ", ".join(f"'{a}'" for a in asks) if asks else ""


def build_list(scope: str, rows: List[Row], estate: List[Infra], ask_read: Optional[Dict[str, str]] = None,
               limit: Optional[int] = None, label: str = "", pick: Optional["Pick"] = None,
               unread: Optional[List[Row]] = None, frame: Optional[Frame] = None,
               fleet: Optional["infrafleet.Fleet"] = None) -> Dict[str, Any]:
    """The list's payload within the cap: every row with up to CHIPS chips, then fewer chips, then
    without the by-kind line, then the vCenters of an instance as a count, then fewer rows, and last
    the left-out line and used.read as counts -- a chip is a shortcut, a row is the answer.
    `pick` is the kind the sentence chose (the rows are that kind alone); `unread` are the
    infrastructures left out of it because their version was not read. A `frame` with a lead is the
    answer to a kind none is of: every infrastructure, under the sentences that say so."""
    limit = limit or cap()
    frame = frame or Frame()
    rows = sorted(rows, key=lambda r: r.order)
    calls, not_read = read_summary(ask_read)
    base = {"status": "ok", "ok": True,
            "note": ("The registered infrastructures, newest version first; print `reply` as is -- every row. "
                     "The user picks one: `next` are the sentences that open one. 읽지 못함 was not read: "
                     "do not fill it in."),
            "used": {"source": "gateway-infra", "view": "list", "scope": scope,
                     "calls": calls, "read": not_read,
                     **({"kind": pick.label} if pick else {}), **({"none": frame.none} if frame.none else {})}}
    if label:
        # A short name two infrastructures share: both, and how to say which.
        head = [f"'{label}' 이름의 인프라 {len(rows)}개 — {_kinds(rows)}. 전체 이름(FQDN)으로 다시 물어보기."]
    elif pick and not frame.lead:
        chosen = f"{pick.label} 환경 {len(rows)}개"
        # Said once when the kinds read are the kind asked ("… 중 VCF 9.x 환경 3개 — VCF 9.x 환경 3개.",
        # re-QA 605-44); "7.x" against "vSphere 7.0" is still worth both.
        kinds = "" if _kinds(rows) == chosen else f" — {_kinds(rows)}"
        # The count is of those whose version was read. A model with a small context relays the first
        # sentence alone, and "7.x 환경 1개" was then a flat count with the doubt a line below
        # (re-QA 605-53, as 605-45 for "없습니다"): the sentence itself says how many it could not place.
        doubt = f"(버전을 읽지 못한 {len(unread)}개 제외)" if unread else ""
        head = [f"등록된 인프라 {len(estate)}개 중 {chosen}{doubt}{kinds}. {OVERVIEW_QUESTION}"]
    else:
        what = "VCF 인프라" if scope == "vcf" else "인프라"
        # Under "연동된 … 환경이 없습니다" the list keeps that word (the admin, 11-14).
        word = "연동된" if frame.lead else "등록된"
        head = [f"{word} {what} {len(rows)}개 — {_kinds(rows)}. {OVERVIEW_QUESTION}"]
    skipped = {key.rpartition(":")[0].lower() for key, state in (ask_read or {}).items() if state == "skipped"}

    def unasked_of(of: List[Row]) -> int:
        return sum(1 for r in of for site in r.infra.sites if site.host.lower() in skipped)
    # Said in the answer, not only in `used`: the rows say 묻지 않음, and why is one line (review R605-13). Counted once
    # (R761-3): the ones in the table here, the ones a kind's list leaves out in its "…는 뺌" line -- which had them a
    # second time, under a line that pointed at a '묻지 않음' the table did not have.
    listed = unasked_of(rows)
    left = unasked_of(unread or [])
    if listed:
        # No "(표의 '묻지 않음')": past the cap those rows are the ones folded into "표에 없는 인프라", and the line pointed at
        # cells the answer did not have (R761-3). The rows shown say 묻지 않음 themselves.
        head.append(f"묻지 않은 vCenter {listed}대 — 한 번에 vCenter {LIST_CALLS}대까지 물음.")
    # The same headline with the left-out infrastructures as a count (the frame's own "…는 뺌" line too): what a row
    # is given up after. The names stood while rows went, and the list got shorter for names (QA 620-5).
    short = list(frame.lead) + head + list(frame.tight().notes) + ([_unread_line(unread, 0, left)] if unread else [])
    head = list(frame.lead) + head + list(frame.notes)
    if unread:
        head.append(_unread_line(unread, NAMED, left))
    hint = by_kind_hint(rows, estate) if scope == "all" and not label else ""
    # Only a chip this module answers: the sentence must name that infrastructure and no other.
    chips = [chip_for(r.infra) for r in rows if ask(chip_for(r.infra), estate) == ("one", [r.infra])][:CHIPS]

    def candidates(tight: bool):
        full = compose_list(head, rows, tail=hint)
        for n in range(len(chips), -1, -1):
            yield dict(base, reply=full, **({"next": chips[:n]} if n else {}))
        if hint:
            yield dict(base, reply=compose_list(head, rows))
        if any(len(r.infra.sites) > 1 for r in rows):
            yield dict(base, reply=compose_list(head, rows, brief=True))
        # Names of what is left out can cost more than the row they stand for (long FQDNs), and so can
        # used.read's: each row count is tried with the names, with their count, then with used.read as
        # a count too -- a row before a name (re-QA 605-32).
        # Counted from what was asked, not from `not_read`: past READ_NAMED that holds four names and
        # an "외 …" entry, and six dead vCenters were "vCenter 5대".
        failed = len({key.rpartition(":")[0] for key, state in (ask_read or {}).items() if state not in ("ok", "skipped")})
        slim = dict(base, used=dict(base["used"], read={"…": f"vCenter {failed}대"} if not_read else {}))
        # `tight`: the ladder where the left-out names go before a row does (QA 620-5); else main's.
        rows_head = short if tight else head
        if tight and short != head:
            for shell in (base, slim):
                yield dict(shell, reply=compose_list(short, rows, brief=True))
        for shown in range(len(rows) - 1, 0, -1):
            for keep, shell in ((NAMED, base), (0, base), (0, slim)):
                yield dict(shell, reply=compose_list(rows_head, rows, shown, brief=True, keep=keep))
        # A list of one row has no row to give up, and the steps above never ran for it: one row, six
        # long names left out and a patch note were 1,015 chars at a 1,000 cap (re-QA 605-52). The
        # names of what was left out go before the last row does -- the first sentence keeps their count.
        if unread:
            last = 1 if len(rows) > 1 else None
            for shell in (base, slim):
                yield dict(shell, reply=compose_list(short, rows, last, brief=True, keep=0))

    def shaped(tight: bool):
        if fleet is None:
            return candidates(tight)
        # "VCF 인프라 현황" with several VCF infrastructures (the admin, 11-17): Operations' fleet picture over their
        # list, its alerts and status line under it. No vCenter's own picture stands in for it: there are several.
        return with_fleet(candidates(tight), fleet_tops("VCF", fleet, _kinds(rows), below="인프라 목록"), fleet, frame)
    main = _fitted(shaped(False), limit)
    if short == head:
        return main
    # As build(): only where nothing main kept is lost for it (review R761-4).
    tight = _fitted(shaped(True), limit)
    return tight if never_less(tight, main) else main


def _unread_line(unread: List[Row], keep: int = NAMED, unasked: int = 0) -> str:
    """The infrastructures a kind's list leaves out; `keep` 0 is their count alone. `unasked` of their vCenters were not
    asked at all (past LIST_CALLS): said here, the one place they are counted (review R761-3)."""
    why = f"(그중 vCenter {unasked}대는 묻지 않음 — 한 번에 {LIST_CALLS}대까지 물음)" if unasked else ""
    said = f"버전을 읽지 못해 종류를 모르는 인프라 {len(unread)}개는 뺌{why}"
    return f"{said}: {_some([r.infra.name for r in unread], keep)}" if keep else f"{said}."


CONNECTED = "연동된 VMware 인프라는 다음과 같습니다."


VERSION_TOO = "(버전도 읽지 못함)"


def _unsure_line(unsure: List[str], keep: int = NAMED) -> str:
    """The infrastructures a family's answer leaves out because nothing says which family they are.
    `unsure` are their names as shown (run_kind marks the ones whose version was not read either); `keep` 0 is their
    count alone."""
    said = f"VCF 여부를 확인하지 못한 인프라 {len(unsure)}개는 뺌"
    return f"{said}: {_some(unsure, keep)}" if keep else f"{said}."


def _left_out(unsure: List[str], notes: Tuple[str, ...] = ()) -> Optional[Frame]:
    """The frame of an answer that leaves the infrastructures of no known family out: the line under the headline,
    and its count alone as the cap gets tight (Frame.brief). None when there is nothing to say."""
    if not unsure and not notes:
        return None
    if not unsure:
        return Frame(notes=tuple(notes))
    return Frame(notes=tuple(notes) + (_unsure_line(unsure),), brief=tuple(notes) + (_unsure_line(unsure, 0),))


def none_lead(label: str, unread: Optional[List[Row]] = None, why: str = "",
              unsure: Optional[List[str]] = None) -> Frame:
    """The two sentences over what is connected when nothing is of the kind asked for (the admin,
    2026-11-14: one line that only counted kinds left the operator to ask again).

    "없습니다" is said only when every version in question was read. An infrastructure whose version
    was not read may be of that kind, and a model with a small context repeats the first sentence
    alone: with the doubt on a second line the answer relayed was a flat "none" (re-QA 605-45). So
    the first sentence itself says it could not be confirmed, and `used.none` keeps the difference.
    `why` is what makes the "none" certain whatever was read (a generation VCF never had).
    `unsure` are the infrastructures (their names as shown) nothing says are VCF or not: one of them
    may be of the family asked for, so it is the same doubt, said the same way and in the same sentence
    (review R605-2). One infrastructure is counted under one reason only: unsure and unread is unsure,
    its name marked VERSION_TOO (QA 620-4)."""
    doubts, noted = [], []
    if unread:
        doubts.append(f"버전을 읽지 못한 인프라 {len(unread)}개: {_some([r.infra.name for r in unread])}")
        noted.append(f"{len(unread)} unread")
    if unsure:
        doubts.append(f"VCF 여부를 확인하지 못한 인프라 {len(unsure)}개: {_some(unsure)}")
        noted.append(f"{len(unsure)} of unknown family")
    if doubts:
        return Frame(lead=(f"연동된 {label} 환경을 확인하지 못했습니다 — {', '.join(doubts)}. {CONNECTED}",),
                     none=f"{label}: not confirmed, {', '.join(noted)}")
    return Frame(lead=(f"연동된 {label} 환경이 없습니다{why}. {CONNECTED}",), none=label)


async def nothing(label: str, estate: List[Infra], limit: Optional[int] = None,
                  read: Optional[Tuple[List[Row], Dict[str, str]]] = None,
                  unread: Optional[List[Row]] = None, why: str = "",
                  unsure: Optional[List[str]] = None) -> Dict[str, Any]:
    """No connected infrastructure is the kind asked for: that, then what is connected -- the list when
    there are two or more, the one infrastructure's own tables when it is the only one. `read` are the
    rows when the versions were already asked (a version was what found none)."""
    frame = none_lead(label, unread, why, unsure)
    if not estate:
        return {"status": "ok", "ok": True, "reply": "연동된 VMware 인프라가 없습니다.", "note": "Print `reply` as is.",
                "used": {"source": "gateway-infra", "view": "empty", "calls": "0 read, 0 failed", "read": {}}}
    if len(estate) == 1:
        return await run(estate[0], limit, estate, frame)
    rows, asked = read if read is not None else await read_rows(estate)
    return build_list("all", rows, estate, asked, limit, frame=frame)


async def read_rows(pool: List[Infra]) -> Tuple[List[Row], Dict[str, str]]:
    """Ask every vCenter of every infrastructure in `pool` its version and connection (one
    vcenter_server_info each, in parallel, the same timeout and budget as run): (the rows, what was
    asked). A vCenter that does not answer leaves its infrastructure a row, its kind unread."""
    asked: Dict[str, str] = {}
    # One call a vCenter where run() makes three: the same number of calls in all.
    left = LIST_CALLS

    async def one(site: Site, read_it: bool) -> Dict[str, Any]:
        if site.call is None:
            return {}
        if not read_it:
            asked[f"{site.host}:info"] = "skipped"
            return {"error": NOT_ASKED}
        ask_site = Asker(site.call, CALL_TIMEOUT, TOTAL_BUDGET)
        info, why = await ask_site("info", INFO_TOOL, {})
        part = read_info(info) if not why else {"error": why}
        note_release(site.host, part)
        state = ask_site.read.get("info", "failed")
        asked[f"{site.host}:info"] = "unread" if state == "ok" and "error" in part else state
        return part

    jobs = []
    for infra in pool:
        for site in infra.sites:
            jobs.append(one(site, left > 0))
            left -= site.call is not None
    infos = iter(await asyncio.gather(*jobs))
    return [list_row(infra, [next(infos) for _ in infra.sites]) for infra in pool], asked


async def run_list(scope: str, pool: List[Infra], estate: List[Infra], limit: Optional[int] = None,
                   label: str = "", pick: Optional["Pick"] = None, frame: Optional[Frame] = None,
                   of_fleet: bool = False) -> Dict[str, Any]:
    """The list of the infrastructures in `pool`, read (read_rows) and built (build_list). `of_fleet`: under
    Operations' fleet picture (the sentence that was Operations' own) -- Unanswered when no vCenter answered."""
    if not of_fleet:
        rows, asked = await read_rows(pool)
        return build_list(scope, rows, estate, asked, limit, label, pick, frame=frame)
    (rows, asked), fleet = await asyncio.gather(read_rows(pool), read_fleet(next((i.ops for i in pool if i.ops), None), pool))
    if not any(state == "ok" for state in asked.values()) or fleet.state in OPERATIONS_OWN:
        raise Unanswered("VCF")
    return build_list(scope, rows, estate, asked, limit, label, pick, frame=frame, fleet=fleet)


class _Chosen(NamedTuple):
    """What a version picked out of the estate: run_kind and run_versions say different things after it, and must not
    pick differently before it (BACKLOG #111 -- the ten lines were in both, and only one half was held by a test)."""
    rows: List[Row]          # every infrastructure, as read_rows gave them
    asked: Dict[str, str]    # read_rows' record of the calls
    match: List[Row]         # those of the version asked for
    unread: List[Row]        # version not read, of the family asked for (of any, when none was)
    unsure: List[str]        # names of those of no known family that may be of it


def _unsure_names(estate: List[Infra]) -> List[str]:
    return [i.name for i in estate if i.platform == UNSURE]


async def _by_version(pick: "Pick", estate: List[Infra]) -> _Chosen:
    """A version is what each vCenter answers, so every vCenter is asked its version first."""
    rows, asked = await read_rows(estate)
    match = [r for r in rows if pick.how(r)]
    # An infrastructure that did not say its version may be of this kind: left out, and said so.
    unread = [r for r in rows if r.top is None and pick.family in ("", r.infra.platform)]
    # So may one of no known family, when its version is the one asked for (or was not read).
    unsure = [r.infra.name + (VERSION_TOO if r.top is None else "") for r in rows
              if pick.family and r.infra.platform == UNSURE and (r.top is None or pick.how(r, pick.family))]
    return _Chosen(rows, asked, match, unread, unsure)


async def _none_of(pick: "Pick", estate: List[Infra], limit: Optional[int], chosen: _Chosen) -> Dict[str, Any]:
    """That none is of the version asked for. The rows read go with it: the list nothing() then shows does not ask the
    versions again (with one infrastructure it shows that one's tables, and run() asks its own)."""
    no_such = pick.no_such_generation()
    # A generation VCF never had is none whatever was not read: no doubt to state (re-QA 605-50).
    return await nothing(no_such[0] if no_such else pick.label, estate, limit, (chosen.rows, chosen.asked),
                         [] if no_such else chosen.unread, no_such[1] if no_such else "",
                         [] if no_such else chosen.unsure)


async def run_kind(pick: "Pick", estate: List[Infra], limit: Optional[int] = None) -> Dict[str, Any]:
    """The infrastructures of the kind a sentence chose: the one there is (its tables), the list of
    them, or that none is connected and what is (nothing()).

    A family alone (VCF, vSphere) is known from the configuration. A version is not -- it is what each
    vCenter answers -- so every vCenter is asked its version first; the one chosen is then read as any
    other, which asks its version a second time: one call, against a second code path."""
    if pick.major is None:
        # A vCenter nothing says is VCF or not may be of the family asked for: never a flat "none",
        # and left out of that family's answer in so many words (review R605-2).
        # (A pick without a version always names a family.)
        family = [i for i in estate if pick.family in ("", i.platform)]
        unsure = _unsure_names(estate)
        if not family:
            return await nothing(pick.label, estate, limit, unsure=unsure)
        left_out = _left_out(unsure)
        if len(family) == 1:
            return await run(family[0], limit, estate, left_out)
        return await run_list("kind", family, estate, limit, pick=pick, frame=left_out)
    chosen = await _by_version(pick, estate)
    if not chosen.match:
        return await _none_of(pick, estate, limit, chosen)
    frame = _left_out(chosen.unsure, tuple(pick.notes(chosen.match))) or Frame()
    if len(chosen.match) == 1 and not chosen.unread:
        return await run(chosen.match[0].infra, limit, estate, frame)
    return build_list("kind", chosen.match, estate, chosen.asked, limit, pick=pick, unread=chosen.unread, frame=frame)


async def run_versions(request: str, hits: List[Infra], estate: List[Infra], limit: Optional[int] = None) -> Dict[str, Any]:
    """The versions of the infrastructures a version question chose (infraver.py): those it names, or those of the
    kind it chose, picked as run_kind picks them -- with the same doubts said, and nothing() when none is of it."""
    notes: List[str] = []
    if hits:
        pool, title = hits, f"{', '.join(i.name for i in hits)} 버전"
    else:
        pick = _version_pick(_named_words(request or "", estate, _quoted_reading(request or "", estate))[1])
        title = f"{pick.label} 환경 버전"
        if pick.major is None:
            unsure = _unsure_names(estate)
            pool = [i for i in estate if i.platform == pick.family]
            if not pool:
                return await nothing(pick.label, estate, limit, unsure=unsure)
            notes += [_unsure_line(unsure)] if unsure else []
        else:
            chosen = await _by_version(pick, estate)
            if not chosen.match:
                return await _none_of(pick, estate, limit, chosen)
            pool = [r.infra for r in chosen.match]
            notes += (pick.notes(chosen.match) + ([_unread_line(chosen.unread)] if chosen.unread else [])
                      + ([_unsure_line(chosen.unsure)] if chosen.unsure else []))
    # Past MAX_INFRAS an infrastructure is named as not read, never left out unsaid (review R725b-4).
    pool, left_out = pool[:infraver.MAX_INFRAS], [i.name for i in pool[infraver.MAX_INFRAS:]]
    reads, asked = await infraver.read(pool, CALL_TIMEOUT, TOTAL_BUDGET, MAX_SITES)
    chips = [chip_for(i) for i in pool][:CHIPS - 1] + ([ALL_CHIP] if len(estate) > 1 else [])

    def kind_of_infra(infra: Infra, releases: List[str]) -> str:
        releases = [r for r in releases if r]
        return kind_of(infra.platform, [{"release": r} for r in releases])[0] if releases else ""
    return infraver.build(title, reads, asked, notes, chips, kind_of_infra, limit or cap(), left_out)


async def answer(request: str, estate: List[Infra], limit: Optional[int] = None, name: str = "") -> Dict[str, Any]:
    """The reply to a sentence resolve() took: the infrastructure it names; the kind it chose; else, of
    those in scope, the one there is, or the list when there are more. `name` is the object the model
    named beside the sentence."""
    scope, hits = resolve(request, name, estate)
    if scope == "one":
        if len(hits) == 1:
            if _words(request or "", _labels(hits[0])).topology:
                return await run_topology(hits[0], limit, estate)
            return await run(hits[0], limit, estate)
        return await run_list("all", hits, estate, limit, label=named(request, estate)[1])
    if scope == "kind":
        return await run_kind(pick_of(request, estate), estate, limit)
    if scope == VERSIONS:
        return await run_versions(request, hits, estate, limit)
    pool = [i for i in estate if scope == "all" or i.platform == VCF]
    # "VCF 인프라 항목별 현황" asks for a family too: what may be VCF is a doubt here as in run_kind.
    unsure = [i.name for i in estate if scope != "all" and i.platform == UNSURE]
    if scope == FLEET:
        # "VCF 인프라 현황" (ask() took it only with a VCF infrastructure registered): the one there is, as picking it
        # from the list answers, or the VCF ones' list -- under Operations' fleet picture either way.
        left_out = _left_out(unsure)
        if len(pool) == 1:
            return await run(pool[0], limit, estate, left_out, must_read=True)
        return await run_list("vcf", pool, estate, limit, frame=left_out, of_fleet=True)
    if not pool:
        # "VCF 인프라 항목별 현황" where the only vCenter is legacy (QA 605-6): the same answer as any
        # other kind none is of.
        return await nothing("VCF", estate, limit, unsure=unsure)
    left_out = _left_out(unsure)
    if len(pool) == 1:
        return await run(pool[0], limit, estate, left_out)
    return await run_list(scope, pool, estate, limit, frame=left_out)


# ------------------------------------------------------------------ which sentences
# This overview takes a sentence only when every word of it is one it knows. Two rounds of lists of the
# *other* answers' words each let a class of sentences through or kept one out (QA 605-1: subject
# questions taken; re-QA 605-15: the fix refused sentences listing the tables; re-QA 605-20: lifting that
# took the subject questions again) -- a sentence has more ways to be about something else than a list
# has words. So the test is the reverse: take away the words that make it this overview, and anything
# left over means it is someone else's question.
_ASK = re.compile(r"현황|개요|한\s*눈에|요약|overview|summary|status|인벤토리|inventory", re.I)
# "상태" asks what "현황" asks ("VMware 인프라 상태 보여줘", review R605-7) -- but only by itself. As a
# plain _ASK word it took two answers that were someone else's: "VMware 인프라 상태 요약" (Operations'
# fleet picture) and "VMware 환경 상태 어때요" (the issues summary), where "상태" is health, not a list.
# So beside another asking word or "어때" it stays a word this overview does not know. Every subject's
# own question ("호스트 상태", "esx08 상태", "vCenter 연결 상태") leaves its subject over as before.
_STATE = re.compile(r"상태")
_STATE_ELSE = re.compile(r"어때")
# "인프라 목록", "인프라 리스트": the list by its own name (re-QA 605-31). A subject's list ("VM 목록")
# leaves the subject over, as any other word does.
_LIST = re.compile(r"목록|리스트|(?<![a-z])list(?![a-z])", re.I)
# "연동된 인프라 상태 보여줘" (QA 620-9): whose estate is the subject -- the registered ones, all of them, as the VMware
# word says ("VMware 인프라 상태 보여줘", R605-7). Without either word "인프라 현황" stays the answer it had.
_OWNED = re.compile(r"등록된|연동된|연결된")
_FLEET = re.compile(r"인프라|infrastructures?|infra|환경|플릿|fleet", re.I)
# The words a kind is chosen with and a name is confirmed by: "환경"/"인프라". Not "플릿": a fleet is
# Operations' word for what its picture draws.
_ESTATE = re.compile(r"인프라|infrastructures?|infra|환경", re.I)
# Every infrastructure, whatever its kind.
_VMWARE = re.compile(r"vmware|브이엠웨어|모든\s*vcenter|전체\s*vcenter|vcenter\s*(?:전체|모두)", re.I)
# The vSphere kind: what is not VCF. "레거시 포함" is the other meaning -- everything, legacy too.
_VSPHERE = re.compile(r"vsphere|v\s*스피어|레거시|legacy", re.I)
_INCLUDING = re.compile(r"(?:레거시|legacy)\s*(?:vcenter\s*)?(?:도\s*)?(?:포함|까지)", re.I)
_VCF = re.compile(r"(?<![a-z])vcf(?![a-z])|cloud\s*foundation", re.I)
_ONLY = re.compile(r"(?:인프라|환경|vcf|vsphere|레거시)\s*만(?![가-힣])", re.I)
# "7버전", "7.0", "9.x", "8.0.3", "9", "8.0 U3": a version as a site says it. Bounded so a digit of a
# name ("esx11", "ks-vcs7") or of a longer number is not one; names are taken away first anyway. Three
# parts at most: a fourth makes it an address ("10.20.30.7 환경 현황" was "10.20 환경", re-QA 605-40).
# The version word may stand right before the number as well ("버전8 환경보여줘", "버전 8 환경"): with it left
# over the sentence went to Operations' alert list on 159 (11-18). Only right before it -- "8 환경 버전 알려줘" is
# still a question about a version (re-QA 605-46). The bound on the left is for a bare number only: after the word,
# "version8" is a version too (review R725-1).
_PICK_VERSION = re.compile(r"(?:(?:버전|version)\s*|(?<![a-z0-9_.\-]))(\d{1,2})(?:\.(\d{1,2}|x))?(?:\.(\d+|x))?"
                           r"(?:\s*(?:update\s*|u)(\d{1,2}))?\s*(?:버전대?|점대|version)?"
                           r"(?![a-z0-9_\-]|\.\d)", re.I)
# The major versions a sentence can choose: vCenter 6~10 and VCF 3~9. Any other number before
# "환경" is a count, an ordinal or an id ("1 환경", "99 환경", "vCenter 80 환경" -- re-QA 605-49), and
# those keep the answer they had rather than a "none of that kind" from here.
_MAJORS = range(3, 11)
# What stands where a word this overview knows was taken away. Not a space: "8 환경 버전 알려줘"
# became "8 버전" with the estate word gone, and the question about a version was read as the kind
# "8버전" (re-QA 605-46). Nothing matches across it; _SPLIT splits on it.
_GONE = "\x00"
# "vCenter 7 환경 보여줘": the number is the vCenter's own version, whatever runs on it (re-QA 605-41).
# Only right before a number -- "vCenter" elsewhere is a subject or one of the overview's tables.
_VC_VERSION = re.compile(r"(?<![a-z0-9_.\-])vcenter(?=\s*(?:(?:버전|version)\s*)?\d)", re.I)
_SHOW = re.compile(r"보여|알려|show|give", re.I)
# "vCenter 8 환경 버전 알려줘" (the admin, 11-18): the versions of the environment the kind words choose -- its vCenters'
# and its ESXi hosts' (infraver.py). Every word left over must be one of these, and one of them the version word:
# "vCenter 8 환경 버전 호환성" and "버전 8 환경 업그레이드" keep the answers they had.
VERSIONS = infraver.VIEW
_VERSION_ASK = re.compile(r"(?:버전|version)s?(?:정보)?(?:을|를|은|는|이|가|들|만|도)?|정보(?:를|는|도)?", re.I)
_VERSION_WORD = re.compile(r"버전|version", re.I)


def versions_on() -> bool:
    return envswitch.on("BRCM_INFRA_VERSIONS")


def _asks_versions(w: "_Words") -> bool:
    """Whether the words left over are the version word alone, beside an estate word ("vCenter 8 환경 버전 알려줘")."""
    return (versions_on() and w.estate and bool(w.left) and all(_VERSION_ASK.fullmatch(x) for x in w.left)
            and any(_VERSION_WORD.search(x) for x in w.left)
            and not (w.listing or w.itemized or w.topology or w.everything))


def _version_pick(w: "_Words") -> Optional["Pick"]:
    """The kind a version question chooses: a version (as _pick reads it), or a family alone -- "VCF 환경 버전" needs
    no 만, the version word is what says this is not Operations' fleet picture."""
    if w.vcf and w.vsphere:
        return None
    family = VCF if w.vcf else LEGACY if w.vsphere else ""
    if w.version:
        return _pick(w)
    return Pick(family) if family and not w.vcenter else None


# "VCF 인프라 현황 보여줘", "VCF 인프라 현황요약해줘": the sentence that was Operations' fleet answer alone and is, since
# 11-17 14:14 (the admin: "VCF 인프라 현황도 바꾼 내용처럼"), the VCF infrastructure's answer under that picture. Only
# the asking words Operations takes for its fleet overview (product_mcp.tools._OVERVIEW_WORDS; test_infra holds the
# sentences taken here to that): with "한눈에", "인벤토리" or "status" the sentence was never the fleet picture.
FLEET = "fleet"
_FLEET_ASK = re.compile(r"현황|개요|요약|overview|summary", re.I)
_FLEET_NOT = re.compile(r"한\s*눈에|status|인벤토리|inventory", re.I)
# "ks-vcs7 인프라 토폴로지 보여줘" (topology_chip): a legacy infrastructure's picture alone. Taken with a legacy
# infrastructure's name and the estate word only -- "VMware 인프라 구성도" and every other sentence with the word
# stay where they were (ask()).
_TOPOLOGY = re.compile(r"토폴로지|구성도|topology", re.I)
# "… 인프라 토폴로지 그려줘" (review F7): the drawing verb, a word this overview knows only beside the topology word.
_DRAW = re.compile(r"그려(?:줘요|줘|주세요|줄래|봐)?|그리기|draw", re.I)
_ITEMIZED = re.compile(r"항목\s*별|항목\s*마다|by\s*item|per\s*item", re.I)
# The overview's own tables. Only an itemized sentence may name them, and only as one list joined by
# separators ("호스트·VM·스토리지 항목별로"): two of them side by side with no separator are a subject and
# its attribute ("호스트 알람 현황", re-QA 605-20). Latin words are bounded so "VM" is not found in
# "VMware" nor "esx" in "esx11".
_ITEM = (r"(?:(?<![a-z0-9_-])(?:vms?|hosts?|esxi?|clusters?|datastores?|storage|alarms?|vcenters?)(?![a-z0-9_-])"
         r"|가상\s*머신|호스트|클러스터|데이터\s*스토어|스토리지|알람)")
_ITEM_RUN = re.compile(rf"{_ITEM}(?:\s*(?:[·,/]|와|과|및)\s*{_ITEM})*", re.I)
_SPLIT = re.compile(r"[\s\x00.,?!·/—–\-:;()\[\]\"'`~…]+")
# What else a request for the overview is made of: the asking, whose estate, and particles left standing
# when the word they followed was taken away ("현황을", "항목별로").
_FILLER = re.compile(
    r"(?:보여|알려|정리해|조회해|확인해|말해|해)(?:줘|줘요|주세요|줄래|줄래요|봐|봐줘|주라)|정리|조회|확인|줘|주세요"
    r"|현재|지금|내|우리|전체|모든|모두|전부|좀|한번|포함|포함한|포함해|포함해서|등록된|연동된|연결된|각"
    r"|다시|표로|표|자세히|자세하게|상세히|어때|어때요"
    # "연동된"/"연결된" say whose estate, as "등록된" does ("연동된 인프라 목록 보여줘" was vcenter_query's
    # no_match, review R605-7). Only the whole word: "연결" of "연결 상태" stays a word left over.
    r"|을|를|은|는|이|가|의|도|로|으로|에|에서|만"
    r"|show|me|the|please|my|our|all|whole|entire|current|give|of|a|an|what|is", re.I)


@dataclass
class Pick:
    """The kind a sentence chose: a family (VCF, LEGACY or "" for either) and a version (major, and the
    minor when one was said: "8.0" is 8.0, "8버전" and "8.x" any 8).

    What the number counts is `by`: beside "VCF" it is the VCF generation ("VCF 5 환경" is the instances
    on vCenter 8), beside "vCenter" or "vSphere" the vCenter's version, and alone ("8버전 환경") either
    -- a site says "8" of its vSphere 8 and of the VCF that runs vCenter 8 alike (the admin, 11-14)."""
    family: str = ""
    major: Optional[int] = None
    minor: Optional[int] = None
    by: str = ""         # "vcf", "vcenter" or "" (either)
    update: str = ""     # "U3" as the sentence said it: not told apart, and said so
    patch: str = ""      # "8.0.1" when a third part was said: not told apart either

    @property
    def label(self) -> str:
        family = {VCF: "VCF", LEGACY: "vSphere"}.get(self.family, "vCenter" if self.by == "vcenter" else "")
        # A VCF generation before 9 has no minor a vCenter can tell: "VCF 5.2" is asked of VCF 5.x.
        loose = self.minor is None or (self.by == "vcf" and self.major != VCF_GENERATION.get(self.major))
        version = "" if self.major is None else f"{self.major}.{'x' if loose else self.minor}"
        return " ".join(w for w in (family, version) if w)

    def how(self, row: Row, platform: str = "") -> str:
        """"" (not this kind), "family", "vcenter" (its vCenter's version is the number) or "generation"
        (its VCF generation is, which leaves a minor unchecked). By the version read, never the name: an
        infrastructure whose version was not read is of no version (run_kind says it left those out).
        `platform` asks what the row would be were it of that family: what an infrastructure of no
        known family is held to before it is called a doubt."""
        platform = platform or row.infra.platform
        if self.family not in ("", platform):
            return ""
        if self.major is None:
            return "family"
        if not row.top:
            return ""
        same = row.top[0] == self.major and self.minor in (None, row.top[1])
        if self.by != "vcf" and same:
            return "vcenter"
        if self.by != "vcenter" and platform == VCF and VCF_GENERATION.get(row.top[0]) == self.major:
            if row.top[0] == self.major:        # VCF 9: the generation's minor is the vCenter's
                return "vcenter" if same else ""
            return "generation"
        return ""

    def no_such_generation(self) -> Optional[Tuple[str, str]]:
        """(the kind, why there is none) when the number said beside "VCF" is a vCenter's major version
        and no VCF generation: "VCF 8 환경" most likely means the VCF on vCenter 8, and "VCF 8.x 환경이
        없습니다" alone read as if such a generation existed and was merely not connected (re-QA 605-50)."""
        gen = VCF_GENERATION.get(self.major)
        if self.by != "vcf" or gen is None or self.major in VCF_GENERATION.values():
            return None
        return (f"VCF {self.major} 세대",
                f"(VCF 에 {self.major} 세대는 없음 — vCenter {VCENTER_OF[self.major]} 은 VCF {gen}.x)")

    def notes(self, rows: List[Row]) -> List[str]:
        """What the sentence said that the answer could not tell apart (rule 4: not known, not claimed).
        One line, in the terms the rows were chosen by: "VCF 5.2 U1 환경" got a line that said VCF 5.x
        was shown and another that said 5.2 was (re-QA 605-50)."""
        how = {self.how(r) for r in rows}
        extra = [f"패치 자리({self.patch})"] if self.patch else []
        extra += [f"업데이트({self.update})"] if self.update else []
        if self.minor is not None and "generation" in how:
            said = "·".join(["부 버전"] + extra)
            return [f"VCF {self.major}.{self.minor} 의 {said}{'는' if extra else '은'} vCenter 버전으로 가릴 수 없어 "
                    f"VCF {self.major}.x 환경 전체를 보여줌."]
        if not extra:
            return []
        version = f"{self.major}.{'x' if self.minor is None else self.minor}"
        whole = f"VCF {self.major}.x" if how == {"generation"} else version
        return [f"{'·'.join(extra)}는 가리지 않고 {whole} 환경 전체를 보여줌."]


@dataclass
class _Words:
    """What a sentence is made of once the infrastructures' names are taken away."""
    overview: bool
    listing: bool
    itemized: bool
    fleet: bool          # an estate word, "플릿" included
    estate: bool         # "인프라"/"환경"
    everything: bool     # a VMware word, or "레거시 포함"
    vcf: bool
    vsphere: bool
    only: bool
    version: Optional[Tuple[int, Optional[int]]]
    left: List[str]      # the words this overview does not know
    shown: bool = False    # a verb that asks to be shown something ("보여줘", "알려줘")
    vcenter: bool = False  # "vCenter" right before the version
    update: str = ""       # "U3" after it
    patch: str = ""        # "8.0.1": the version with its third part, when one was said
    topology: bool = False  # "토폴로지"/"구성도"
    fleet_ask: bool = False  # an asking word Operations' fleet overview takes, and none it does not
    owned: bool = False      # "등록된"/"연동된"/"연결된": the registered estate


def _words(text: str, labels: List[str]) -> _Words:
    rest = text
    for label in labels:
        rest = _label_rx(label).sub(" ", rest)
    itemized = bool(_ITEMIZED.search(rest))
    including = bool(_INCLUDING.search(rest))
    foundation = bool(re.search(r"cloud\s*foundation", rest, re.I))
    state = bool(_STATE.search(rest)) and not _ASK.search(rest) and not _STATE_ELSE.search(rest)
    out = _Words(overview=state or bool(_ASK.search(rest)), listing=bool(_LIST.search(rest)), itemized=itemized,
                 fleet=bool(_FLEET.search(rest)), estate=bool(_ESTATE.search(rest)),
                 everything=including or (bool(_VMWARE.search(rest)) and not foundation),
                 vcf=bool(_VCF.search(rest)), vsphere=bool(_VSPHERE.search(rest)) and not including,
                 only=bool(_ONLY.search(rest)), version=None, left=[], vcenter=bool(_VC_VERSION.search(rest)),
                 shown=bool(_SHOW.search(rest)), owned=bool(_OWNED.search(rest)))
    out.fleet_ask = bool(_FLEET_ASK.search(rest)) and not _FLEET_NOT.search(rest) and not state
    # With the topology off the word is not this overview's at all: the sentence keeps the answer it had (review F4).
    out.topology = infratopo.enabled() and bool(_TOPOLOGY.search(rest))
    picture = (_TOPOLOGY, _DRAW) if out.topology else ()
    for rx in (_VC_VERSION, _VMWARE, _VSPHERE, _VCF, _ITEMIZED, _FLEET, _ASK, _LIST) + picture + ((_STATE,) if state else ()):
        rest = rx.sub(_GONE, rest)
    if itemized:
        rest = _ITEM_RUN.sub(_GONE, rest, count=1)
    # After the family words: the 9 of "VCF9" stands alone only once "VCF" is gone.
    m = _PICK_VERSION.search(rest)
    # A number that is no version stays where it is, a word this overview does not know.
    if m and int(m.group(1)) in _MAJORS:
        minor, third = m.group(2) or "x", m.group(3) or "x"
        out.version = (int(m.group(1)), int(minor) if minor.isdigit() else None)
        out.update = f"U{m.group(4)}" if m.group(4) else ""
        out.patch = f"{m.group(1)}.{minor}.{third}" if minor.isdigit() and third.isdigit() else ""
        rest = rest[:m.start()] + " " + rest[m.end():]
    out.left = [w for w in _SPLIT.split(rest) if w and not _FILLER.fullmatch(w)]
    return out


def _pick(w: _Words) -> Optional[Pick]:
    """The kind the words choose, or None. A version chooses by itself ("7버전 환경"). A family alone
    must say more: "VCF 인프라 현황" is Operations' fleet picture (demo 11-03), so VCF is a choice only
    with 만 ("VCF 환경만 보여줘"); "vSphere 환경 현황" has no other answer to keep, and neither has
    "vSphere 환경 보여줘" (the admin's 11-14 cases ask it both ways) -- but the two words alone ask nothing."""
    if w.vcf and w.vsphere:
        return None
    family = VCF if w.vcf else LEGACY if w.vsphere else ""
    if w.version:
        by = "vcenter" if w.vcenter or family == LEGACY else "vcf" if family == VCF else ""
        return Pick(family, *w.version, by=by, update=w.update, patch=w.patch)
    if w.vcenter:
        return None
    if family == VCF and w.only:
        return Pick(family)
    if family == LEGACY and (w.overview or w.only or w.itemized or w.listing or w.shown):
        return Pick(family)
    return None


def _named_words(request: str, estate: List[Infra], quoted: bool = True) -> Tuple[List[Infra], _Words]:
    hits, _ = named(request, estate, quoted)
    labels = sorted({lb for i in hits for lb in _labels(i)}, key=len, reverse=True)
    # A quoted kind-word name is taken away in its quotes: the same word bare elsewhere is still the kind.
    for lb in ({lb for i in hits for lb in _quoted_labels(i)} if quoted else ()):
        request = _quoted_rx(lb).sub(" ", request)
    return hits, _words(request, labels)


def _by_quote(request: str, estate: List[Infra]) -> bool:
    """Whether the sentence names an infrastructure only through a quoted kind-word name ("'vsphere' …")."""
    return named(request, estate)[0] != named(request, estate, quoted=False)[0]


def pick_of(request: str, estate: Optional[List[Infra]] = None) -> Optional[Pick]:
    """The kind a sentence ask() took as "kind" chose."""
    estate = infras(_no_call) if estate is None else estate
    return _pick(_named_words(request or "", estate, _quoted_reading(request or "", estate))[1])


def ask(request: str, estate: Optional[List[Infra]] = None) -> Tuple[str, List[Infra]]:
    """(scope, the infrastructures named): "one" with the infrastructure(s) the sentence names, "kind"
    (those of the kind and version it chose -- pick_of), "all" (every infrastructure), "vcf" (the VCF
    ones), or "" when the sentence is not this overview.

    The shapes, and nothing else (the admin's decisions, 2026-11-14):
    - an infrastructure's name, an estate word and an overview word: "ks-vcs7 인프라 현황 보여줘", the
      list's chip. Without "인프라"/"환경" the name may be a VM's ("ks-ops 현황 보여줘", re-QA 605-26);
    - a kind and an estate word: "7버전 환경 보여줘", "vSphere 8.0 인프라 현황", "VCF 환경만 보여줘",
      "레거시 환경 현황" -- what a site with any naming rule can say;
    - a VMware word, an estate word and an overview word, or the list by name: "VMware 인프라 현황
      보여줘", "등록된 인프라 목록 보여줘" -- all, and only with two or more registered: with one, the
      sentence keeps the answer it had (Operations' fleet picture);
    - 항목별, alone or with the tables named as one separated list: "VCF 인프라 항목별 현황" (vcf), "VMware 인프라 현황을 호스트·VM·스토리지
      항목별로 보여줘" (all); "VCF 항목별 현황" needs no estate word (re-QA 605-18).
    - "VCF 인프라 현황 [보여줘/요약해줘]" (FLEET, 11-17): the VCF infrastructure's answer under Operations' fleet
      picture, where a VCF infrastructure is registered and BRCM_INFRA_FLEET is not off -- else Operations' own.
    Any word beyond those leaves the sentence to the answer it had ("ks-vcs7 VM 목록 보여줘" is the
    fleet router's, "VMware 환경 호스트 알람 현황" vcenter_query's, "7버전 호스트 보여줘" too)."""
    text = request or ""
    estate = infras(_no_call) if estate is None else estate
    return _ask(text, estate, _quoted_reading(text, estate))


def _quoted_reading(text: str, estate: List[Infra]) -> bool:
    """Whether a quoted kind-word name is read as that infrastructure's name. Not when that reading takes nothing:
    "'vsphere' 7 환경 보여줘", "'vSphere' 환경만 보여줘" were the vSphere kind's list before quoted names were names, and
    read as a name they were nobody's (review R761-2). pick_of and the versions answer read the sentence the same way."""
    return not (_by_quote(text, estate) and _ask(text, estate) == ("", []))


def _ask(text: str, estate: List[Infra], quoted: bool = True) -> Tuple[str, List[Infra]]:
    hits, w = _named_words(text, estate, quoted)
    if _asks_versions(w):
        # "vCenter 8 환경 버전 알려줘", "ks-vcs8 환경 버전 알려줘": the chosen environments' versions (infraver.py).
        return (VERSIONS, hits) if hits or _version_pick(w) else ("", [])
    if w.left:
        return "", []
    if w.topology:
        # Only the chip's shape: one legacy infrastructure by name, the estate word, nothing but asking words.
        # Before the word was known every such sentence had it left over -- and so keeps the answer it had.
        lone = len(hits) == 1 and hits[0].platform == LEGACY and has_topology_words(w)
        return ("one", hits) if lone else ("", [])
    asked = w.overview or w.itemized or w.listing
    if hits:
        return ("one", hits) if w.estate and asked else ("", [])
    if w.estate and _pick(w):
        return "kind", []
    # "연동된 인프라 보여줘" asks for them by whose they are, with no overview word (review R761-8; #768 G-54).
    owned = (w.owned and w.estate and (w.overview or w.shown)
             and not (w.vcf or w.vsphere or w.version or w.vcenter))
    if (w.everything and w.fleet and asked) or (w.listing and w.estate and not w.vcf) or owned:
        # One infrastructure is no list: the tables are for the one who asks for them by item.
        return ("all", []) if len(estate) > 1 or w.itemized else ("", [])
    if w.itemized and (w.fleet or w.vcf):
        return "vcf", []
    if (w.vcf and w.estate and w.fleet_ask and fleet_on() and any(i.platform == VCF for i in estate)
            and not (w.vsphere or w.version or w.vcenter or w.only or w.everything or w.listing)):
        # Every sentence before this one kept the answer it had; this one was Operations' fleet picture -- and
        # still is where no VCF infrastructure is registered or the topology is off.
        return FLEET, []
    return "", []


def has_topology_words(w: _Words) -> bool:
    """The topology word with the estate word and no other choice: "ks-vcs7 인프라 토폴로지 보여줘"."""
    return (w.topology and w.estate and not (w.overview or w.listing or w.itemized or w.vcf or w.vsphere
                                             or w.version or w.everything or w.only))


def resolve(request: str, name: str = "", estate: Optional[List[Infra]] = None) -> Tuple[str, List[Infra]]:
    """ask(), with the object the model named beside the sentence (`name`). A named object is not the
    estate -- unless it is an infrastructure: the model may split the chip "<이름> 인프라 현황 보여줘"
    into the sentence "인프라 현황 보여줘" and the name, and that is still the chip (re-QA 605-27).
    A name that is no infrastructure, or that the sentence's own choice contradicts, is not taken."""
    estate = infras(_no_call) if estate is None else estate
    scope, hits = ask(request, estate)
    if scope == VERSIONS:
        # The sentence chose (a kind or a name in it): a name beside it is the model's copy of a word of it.
        return scope, hits
    name = (name or "").strip().lower()
    if not name or (scope and scope != "one" and _echoes(name, request or "")):
        return scope, hits
    if scope == "one":
        return (scope, hits) if named(name, hits)[0] else ("", [])
    w = _words(request or "", [])
    if w.topology:
        # "인프라 토폴로지 보여줘" with the name beside it: the chip split in two, as for 현황 (re-QA 605-27).
        chosen = [i for i in estate if name in _labels(i) and i.platform == LEGACY]
        return ("one", chosen) if has_topology_words(w) and not w.left and len(chosen) == 1 else ("", [])
    plain = (w.estate and (w.overview or w.listing) and not w.left
             and not (w.vcf or w.vsphere or w.version or w.itemized))
    chosen = [i for i in estate if name in _labels(i)]
    return ("one", chosen) if plain and len(chosen) == 1 else ("", [])


def _echoes(name: str, request: str) -> bool:
    """Whether `name` only repeats the sentence's own kind words ("7버전 환경 보여줘" with name "7버전",
    "VMware 인프라 현황 보여줘" with name "VMware"): the model filling the argument from the sentence,
    not an object (re-QA 605-39 -- such a call fell back to the answer it had). Every word of it must
    be in the sentence and be a family, a version or an estate word."""
    w = _words(name, [])
    if w.left or not (w.version or w.vcf or w.vsphere or w.everything):
        return False
    return all(part in request.lower() for part in name.split())


def asks_for_infra(request: str, name: str = "") -> str:
    """The scope ("all"/"vcf"/"kind"/"one") when the sentence is this overview, else ""."""
    return resolve(request, name)[0]
