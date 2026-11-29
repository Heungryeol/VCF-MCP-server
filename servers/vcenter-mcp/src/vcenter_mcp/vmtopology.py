"""One VM's picture: cluster -> host -> VM -> each NIC -> port group, and its datastores.

"ks-translate 와 연관된 개체와 topology 보여줘" had no answer that drew the
VM itself: the agent drew its own chart with placeholder boxes ("Distributed
Port Group", "Datastore") and only a later table request showed the real
names (159 lab, 2026-10-21). vCenter knows every piece of that picture --
the VM's host and cluster, its datastores, and for each network adapter the
port group, the switch and the VLAN -- so it draws it.

What vCenter does not know is where an NSX segment goes next. A port group
backed by NSX (a vDS port group with backingType "nsx" on VCF 9, or an
N-VDS opaque network) is drawn down to the segment and the line says that
the Tier-1/Tier-0 are NSX's to tell. The answer carries `vm_topology.nsx`
(NIC number, segment name and id) so the gateway, when NSX is mounted, can
ask NSX and finish the chain in the same reply; on its own this server
never guesses it.

The chart grammar (safe labels, shapes, classes) is topology.py's.

VM 한 대의 구성도. 클러스터 → 호스트 → VM → NIC → 포트그룹, 그리고
데이터스토어. NSX 세그먼트의 Tier-1/Tier-0 은 vCenter 가 모르므로 그렸다고
하지 않고, 게이트웨이가 채울 수 있게 세그먼트를 따로 적어 둔다.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .topology import CAPTION_MARK, safe, text_titled, titled

Row = Dict[str, Any]

# A picture, a relationship or a network path of one named object. The name
# must turn out to be a VM before this answers; anything else falls through
# to the routes that answered before (the vSphere chart, the lists).
_DRAW = re.compile(r"토폴로지|topology|구성도|다이어그램|diagram|그려|그림|연관\s*(?:된\s*)?(?:개체|객체)"
                   r"|관계(?!\s*없)|relationships?|related\s+objects?", re.I)
# "어느 T1, T0 를 통해?", "네트워크 경로": the network half of the picture.
# t0/t1 stand alone: "t1-vks-data" is a name, not the word.
_NET_PATH = re.compile(r"(?<![a-z0-9-])t[01](?![a-z0-9-])|tier\s*-?\s*[01]|티어\s*-?\s*[01]"
                       r"|네트워크\s*(?:경로|토폴로지|구성도|흐름)|network\s*(?:path|topology|diagram)"
                       # "ks-translate 어떤 포트그룹에 맵핑되어 있어?" (the admin's own words, QA on #43):
                       # a mapping, not "which port group" alone (that stays the VM network table).
                       r"|포트\s*그룹[^.?!]{0,12}(?:맵핑|매핑)|(?:맵핑|매핑)[^.?!]{0,12}포트\s*그룹"
                       r"|port\s*groups?[^.?!]{0,20}mapp|mapped\s+to\s+(?:which\s+|what\s+)?port\s*group"
                       # "<VM> 어느 세그먼트에 붙어 있어?" (200-question run, 2026-10-29): the segment the NIC
                       # sits on is the network half of the picture.
                       r"|(?:어느|어떤|무슨)\s*세그먼트|세그먼트에\s*(?:붙|연결|물려)|which\s+segment", re.I)
# Other questions about a VM that carry a drawing word: a metric over time,
# logs, documents, a firewall check, snapshots, GPUs, storage policy.
_NOT_OURS = re.compile(r"사용률|사용량|추이|그래프|graph|chart|차트|지표|metric|성능|performance|"
                       r"(?<![a-z])cpu(?![a-z])|메모리|memory|iops|지연|latency|트래픽|traffic|"
                       r"로그|(?<![a-z])logs?(?![a-z])|알람|alarm|스냅샷|snapshot|방법|절차|how\s+to|설정|configure|"
                       r"문서|매뉴얼|(?<![a-z])kb(?![a-z])|방화벽|firewall|규칙|(?<![a-z])rules?(?![a-z])|gpu|vsan|"
                       r"vmotion|상관|인과|correlat|원인|이유|비교|목록|(?<![a-z])list(?![a-z])"
                       # NSX group/tag membership and Operations' capacity are other relations (QA on #43).
                       r"|(?<!포트)(?<!포트 )그룹|(?<!port)(?<!port )groups?|태그|(?<![a-z])tags?(?![a-z])|dfw|용량|capacity"
                       # NSX routing services: "ks-translate 의 T1 NAT 규칙", "T1 라우팅 테이블" (A's review #3).
                       r"|(?<![a-z])nat(?![a-z])|라우팅|routing|(?<![a-z])routes?(?![a-z])|bgp|vpn|dhcp"
                       # "bvx-testvm01 vSphere 구성도": the inventory chart with the VM outlined.
                       r"|vsphere|인벤토리|inventory", re.I)
# "ks-translate VM 토폴로지" says it is a VM: no such VM is then the answer.
_VM_WORD = re.compile(r"(?<![a-z0-9])vms?(?![a-z0-9])|가상\s*머신|virtual\s+machine", re.I)

_POWER_KO = {"poweredon": "켜짐", "poweredoff": "꺼짐", "suspended": "일시 중지"}
# Shapes and colours: topology.py's cluster/host/VM, plus a NIC, a port
# group, an NSX segment (NSX's own segment look) and a datastore cylinder.
_SHAPES = {"cluster": ("(", ")"), "host": ("[", "]"), "vm": ("[", "]"), "nic": ("[", "]"),
           "pg": ("[", "]"), "seg": ("[", "]"), "ds": ("[(", ")]"), "fold": ("[[", "]]")}
_CLASSES = {
    "cluster": "classDef cluster fill:#ccfbf1,stroke:#0f766e,stroke-width:2px,color:#134e4a",
    "host": "classDef host fill:#fef3c7,stroke:#d97706,color:#78350f",
    "vm": "classDef vm fill:#dbeafe,stroke:#1d4ed8,stroke-width:2px,color:#1e3a8a,font-weight:bold",
    "nic": "classDef nic fill:#f8fafc,stroke:#94a3b8,color:#0f172a",
    "pg": "classDef pg fill:#ede9fe,stroke:#6d28d9,color:#3b0764",
    "seg": "classDef seg fill:#f8fafc,stroke:#0f766e,stroke-dasharray:3 2,color:#0f172a",
    "ds": "classDef ds fill:#f1f5f9,stroke:#475569,color:#0f172a",
    "fold": "classDef fold fill:#e2e8f0,stroke:#64748b,stroke-dasharray:4 2,color:#334155",
}
# The sentence vCenter writes where the Tier-1/Tier-0 would go; the gateway
# replaces the whole NIC line when NSX answers. Kept literal so a reader of
# a standalone vCenter answer knows where to ask.
NSX_ASK = "Tier-1·Tier-0 는 NSX 에서: \"{seg} 세그먼트의 T1 T0 경로\""


# Object names ("ks-gpu01", "ks-list-app", "esx08.rainbow.lab"): the stop words
# are looked for after they are taken out -- "ks-gpu01 토폴로지" is a picture,
# not a GPU question (QA on #43). Same idea as the gateway's _without_names.
# Digit-leading names too ("261018-esx09-vcf911-esx-04a", demo chat 2026-10-29); two letters in a row keep
# dates and version strings out.
_NAME_TOKEN = re.compile(r"(?<![\w.\-])(?:[A-Za-z][\w.\-]*[\d\-_.][\w.\-]*\w"
                         r"|(?=[\w.\-]*[A-Za-z]{2})[0-9][\w.\-]*[\-_.][\w.\-]*\w)(?![\w.\-])")
_TIER_TOKEN = re.compile(r"tier-?[01]s?|t[01]", re.I)


def _without_names(text: str) -> str:
    return _NAME_TOKEN.sub(lambda m: m.group(0) if _TIER_TOKEN.fullmatch(m.group(0)) else " ", text or "")


def name_in(text: str) -> str:
    """The one object name in the sentence, Tier words aside: "ks-translate tier-1
    tier-0 경로" and the English "ks-translate topology" name ks-translate, where
    the general name rule sees two names or (in English) none (QA on #43)."""
    found: List[str] = []
    for m in _NAME_TOKEN.finditer(text or ""):
        token = m.group(0).rstrip(".")
        if _TIER_TOKEN.fullmatch(token) or token in found:
            continue
        found.append(token)
    return found[0] if len(found) == 1 else ""


# The gateway's probe marker (handover.py keeps a copy; gateway/tests/
# test_vm_topology checks they are equal): a request carrying it is answered
# with this VM picture or "not_a_vm" and nothing else.
PROBE_MARK = "[vm-topology-only]"
DRAW_MARK = "[vm-topology]"


def asks_vm_topology(text: str) -> bool:
    """A picture, relationship or network-path question -- about a VM if the name is one."""
    t = text or ""
    return bool(_DRAW.search(t) or _NET_PATH.search(t)) and not _NOT_OURS.search(_without_names(t))


def names_a_vm(text: str) -> bool:
    return bool(_VM_WORD.search(text or ""))


def power_ko(state: Any) -> str:
    return _POWER_KO.get(str(state or "").lower(), str(state or "") or "전원 상태 모름")


# ----------------------------------------------------------------- reading

def _attr(obj: Any, *path: str) -> Any:
    cur = obj
    for part in path:
        if cur is None:
            return None
        cur = cur.get(part) if isinstance(cur, dict) else getattr(cur, part, None)
    return cur


def _moid(ref: Any) -> str:
    return str(getattr(ref, "_moId", "") or "") if ref is not None else ""


def portgroup_info(row: Row, switches: Dict[str, Row], vlan_text: Callable[[Any], str],
                   nsx_known: bool) -> Row:
    """One DistributedVirtualPortgroup row -> name, switch, VLAN and NSX backing.

    VCF 9 puts NSX segments on the vDS as port groups whose config.backingType
    is "nsx", with config.segmentId / config.logicalSwitchUuid naming the
    segment. Either id alone is taken as NSX too: an older vCenter that has
    the ids but answers backingType empty must not draw an NSX segment as a
    VLAN port group.
    """
    backing = str(row.get("config.backingType") or "").lower()
    vlan = vlan_text(row.get("config.defaultPortConfig"))
    seg_id = str(row.get("config.segmentId") or "")
    ls_uuid = str(row.get("config.logicalSwitchUuid") or "")
    nsx = backing == "nsx" or bool(seg_id or ls_uuid)
    return {
        "name": str(row.get("name") or ""),
        "switch": str(switches.get(_moid(row.get("config.distributedVirtualSwitch")), {}).get("name") or ""),
        # An NSX VLAN segment's port group still carries its VLAN; an overlay one says 0.
        "vlan": vlan if not (nsx and vlan == "0") else "",
        "nsx": nsx, "nsx_known": nsx_known or nsx,
        # Both, apart: a policy path names one segment (one of a project's or
        # VPC's too), a logical switch id is matched more loosely (A's review #2).
        "segment_id": seg_id, "ls_uuid": ls_uuid,
    }


def nics_of(devices: Optional[Sequence[Any]], networks: Sequence[Any], dvpgs: Dict[str, Row],
            host_pgs: Dict[str, Row], opaque: Dict[str, Row], net_names: Dict[str, Row]) -> List[Row]:
    """The VM's network adapters, one row each, in device order.

    Args:
        devices: config.hardware.device, or None when it could not be read.
        networks: The VM's `network` refs -- the fallback when there is no
            device list: the port groups, without NIC numbers.
        dvpgs: portgroupInfo per dvPG key/moid (portgroup_info).
        host_pgs: The host's standard port groups by name: vswitch, vlan.
        opaque: N-VDS opaque networks by opaqueNetworkId: name.
        net_names: Every network's name by moid.

    Returns:
        Rows: index, label, connected (True/False/None), portgroup, switch,
        switch_kind ("vds" | "vss" | "nvds" | ""), vlan, nsx (True/False/None
        for unknown), segment, segment_id.
    """
    out: List[Row] = []
    for dev in devices or []:
        backing = getattr(dev, "backing", None)
        if backing is None or getattr(dev, "macAddress", None) is None:
            continue
        row: Row = {"index": len(out) + 1, "label": str(_attr(dev, "deviceInfo", "label") or ""),
                    "connected": _attr(dev, "connectable", "connected"), "portgroup": "", "switch": "",
                    "switch_kind": "", "vlan": "", "nsx": None, "segment": "", "segment_id": ""}
        port = getattr(backing, "port", None)
        if port is not None and getattr(port, "portgroupKey", None) is not None:
            pg = dvpgs.get(str(port.portgroupKey))
            if pg is None:
                row["portgroup"] = str(net_names.get(str(port.portgroupKey), {}).get("name") or port.portgroupKey)
                row["switch_kind"] = "vds"
            else:
                row.update(portgroup=pg["name"], switch=pg["switch"], switch_kind="vds", vlan=pg["vlan"],
                           nsx=pg["nsx"] if pg["nsx_known"] else None)
                if pg["nsx"]:
                    row.update(segment=pg["name"], segment_id=pg["segment_id"], ls_uuid=pg["ls_uuid"])
        elif getattr(backing, "opaqueNetworkId", None):
            net = opaque.get(str(backing.opaqueNetworkId)) or {}
            name = str(net.get("name") or backing.opaqueNetworkId)
            row.update(portgroup=name, switch="N-VDS", switch_kind="nvds", nsx=True, segment=name,
                       ls_uuid=str(backing.opaqueNetworkId))
        else:
            name = str(getattr(backing, "deviceName", "") or
                       net_names.get(_moid(getattr(backing, "network", None)), {}).get("name") or "")
            pg = host_pgs.get(name) or {}
            row.update(portgroup=name, switch=str(pg.get("vswitch") or ""), switch_kind="vss",
                       vlan=str(pg.get("vlan", "")) if pg else "", nsx=False)
        out.append(row)
    if out:
        return out
    # No adapter read (the device list failed, or held none while the VM
    # lists networks): the VM's networks, unnumbered, so the picture still
    # names the port groups instead of nothing.
    for ref in networks or []:
        moid = _moid(ref)
        pg = dvpgs.get(moid)
        row = {"index": len(out) + 1, "label": "", "connected": None, "portgroup": "", "switch": "",
               "switch_kind": "", "vlan": "", "nsx": None, "segment": "", "segment_id": "", "unnumbered": True}
        if pg is not None:
            row.update(portgroup=pg["name"], switch=pg["switch"], switch_kind="vds", vlan=pg["vlan"],
                       nsx=pg["nsx"] if pg["nsx_known"] else None)
            if pg["nsx"]:
                row.update(segment=pg["name"], segment_id=pg["segment_id"], ls_uuid=pg["ls_uuid"])
        else:
            row["portgroup"] = str(net_names.get(moid, {}).get("name") or moid)
        out.append(row)
    return out


# ----------------------------------------------------------------- writing

def nic_name(nic: Row) -> str:
    """"NIC 1", or "네트워크 1" when the adapters could not be read (the VM's
    networks are listed then, and their order is not the adapters')."""
    return f"네트워크 {nic['index']}" if nic.get("unnumbered") else f"NIC {nic['index']}"


def switch_text(nic: Row) -> str:
    kind, name = nic.get("switch_kind"), nic.get("switch") or ""
    if kind == "vds":
        return f"vDS {name}" if name else "vDS"
    if kind == "vss":
        return f"표준 vSwitch {name}" if name else "표준 vSwitch"
    if kind == "nvds":
        return "N-VDS opaque 네트워크"
    return ""


def _vlan_words(vlan: str) -> str:
    if not vlan:
        return ""
    if vlan == "0":
        return "VLAN 없음"
    return vlan if vlan.startswith(("trunk", "pvlan")) else f"VLAN {vlan}"


def nic_line(nic: Row) -> str:
    """One line per NIC, the whole path in reading order."""
    head = nic_name(nic) + (" (연결 끊김)" if nic.get("connected") is False else "")
    detail = ", ".join(x for x in (switch_text(nic), _vlan_words(str(nic.get("vlan") or ""))) if x)
    pg = f"포트그룹 {nic.get('portgroup') or '이름 없음'}" + (f" ({detail})" if detail else "")
    if nic.get("segment"):
        if nic.get("switch_kind") == "nvds":
            pg = f"NSX 네트워크 {nic['segment']} (N-VDS)"
            return f"{head} → {pg} — " + NSX_ASK.format(seg=nic["segment"])
        return f"{head} → {pg} → NSX 세그먼트 {nic['segment']} — " + NSX_ASK.format(seg=nic["segment"])
    if nic.get("nsx") is False:
        return f"{head} → {pg} — NSX 아님"
    return f"{head} → {pg} — NSX 여부는 읽지 못했습니다"


def summary_line(vm: Row) -> str:
    stores = ", ".join(vm.get("datastores") or []) or "없음"
    parts = [f"호스트 {vm.get('host') or '모름'}"]
    if vm.get("cluster"):
        parts.append(f"클러스터 {vm['cluster']}")
    parts.append(f"데이터스토어 {stores}")
    return f"{vm['name']} ({power_ko(vm.get('power'))}) — " + " · ".join(parts)


def title_of(vm: Row) -> str:
    """"vm01 (켜짐) 구성도 -- 호스트 esx08 · 클러스터 c1 · 데이터스토어 ds1": the line that stood under the chart is the title now
    (dev-A 2026-11-04) -- and it still names every datastore when the chart folds some into a box."""
    stores = ", ".join(vm.get("datastores") or []) or "없음"
    parts = [f"호스트 {vm.get('host') or '모름'}"]
    if vm.get("cluster"):
        parts.append(f"클러스터 {vm['cluster']}")
    parts.append(f"데이터스토어 {stores}")
    return f"{vm['name']} ({power_ko(vm.get('power'))}) 구성도 -- " + " · ".join(parts)


def reading_line(text: bool, brief: bool) -> str:
    """The ※ 참고 line under the picture. The NIC lines under it stay: they are the per-NIC detail."""
    if text:
        how = "위에서 아래로 클러스터, 호스트, VM 순이고 VM 아래에 NIC 와 포트그룹(NSX 세그먼트면 이어서 게이트웨이), 데이터스토어가 있습니다."
    else:
        how = "왼쪽에서 오른쪽으로 클러스터, 호스트, VM 순이고 VM 에서 NIC 와 포트그룹(NSX 세그먼트면 이어서 게이트웨이), 데이터스토어로 이어집니다."
    if not brief:
        how += " 점선 칸은 접은 항목입니다."
    return f"{CAPTION_MARK}참고: {how}"


def _pg_label(nic: Row) -> str:
    if nic.get("switch_kind") == "nvds":
        return f"NSX 네트워크: {nic.get('portgroup')}"
    detail = " · ".join(x for x in (switch_text(nic), _vlan_words(str(nic.get("vlan") or ""))) if x)
    return f"포트그룹: {nic.get('portgroup') or '이름 없음'}" + (f" · {detail}" if detail else "")


def _nodes(vm: Row, keep_nics: int, keep_ds: int) -> Tuple[List[Tuple[str, str, str]], List[Tuple[str, str, str]]]:
    """(id, kind, label) nodes and (from, to, link) edges, the NSX segment of
    NIC i always as node "s<i>" -- the gateway hangs the Tier-1 off it."""
    nodes: List[Tuple[str, str, str]] = []
    edges: List[Tuple[str, str, str]] = []
    top = ""
    if vm.get("cluster"):
        nodes.append(("c1", "cluster", f"클러스터: {vm['cluster']}"))
        top = "c1"
    if vm.get("host"):
        nodes.append(("h1", "host", f"호스트: {vm['host']}"))
        if top:
            edges.append((top, "h1", "-->"))
        top = "h1"
    power = power_ko(vm.get("power"))
    nodes.append(("v1", "vm", f"VM: {vm['name']} · {power}"))
    if top:
        edges.append((top, "v1", "-->"))
    nics = list(vm.get("nics") or [])
    for nic in nics[:keep_nics]:
        i = nic["index"]
        nodes.append((f"n{i}", "nic", nic_name(nic) + (" · 연결 끊김" if nic.get("connected") is False else "")))
        nodes.append((f"p{i}", "pg", _pg_label(nic)))
        edges += [("v1", f"n{i}", "-->"), (f"n{i}", f"p{i}", "-->")]
        if nic.get("segment") and nic.get("switch_kind") != "nvds":
            nodes.append((f"s{i}", "seg", f"NSX 세그먼트: {nic['segment']}"))
            edges.append((f"p{i}", f"s{i}", "-->"))
        elif nic.get("segment"):
            # An N-VDS opaque network IS the segment: one node, still "s<i>".
            nodes[-1] = (f"s{i}", "seg", _pg_label(nic))
            edges[-1] = (f"n{i}", f"s{i}", "-->")
    if len(nics) > keep_nics:
        nodes.append(("nx", "fold", f"NIC ×{len(nics) - keep_nics}"))
        edges.append(("v1", "nx", "-.->"))
    stores = list(vm.get("datastores") or [])
    for j, ds in enumerate(stores[:keep_ds], start=1):
        nodes.append((f"d{j}", "ds", f"데이터스토어: {ds}"))
        edges.append(("v1", f"d{j}", "-->"))
    if len(stores) > keep_ds:
        nodes.append(("dx", "fold", f"데이터스토어 ×{len(stores) - keep_ds}"))
        edges.append(("v1", "dx", "-.->"))
    return nodes, edges


def mermaid(vm: Row, keep_nics: int, keep_ds: int, plain: bool = False) -> str:
    nodes, edges = _nodes(vm, keep_nics, keep_ds)
    lines = ["flowchart LR"]
    for nid, kind, label in nodes:
        open_, close = ("[", "]") if plain else _SHAPES[kind]
        lines.append(f"{nid}{open_}{safe(label)}{close}")
    lines += [f"{a}{'-->' if plain else link}{b}" for a, b, link in edges]
    if not plain:
        used = []
        for _, kind, _ in nodes:
            if kind not in used:
                used.append(kind)
        lines += [_CLASSES[k] for k in used]
        for k in used:
            lines.append(f"class {','.join(n for n, kind, _ in nodes if kind == k)} {k}")
    return "\n".join(lines)


def tree(vm: Row, keep_nics: int, keep_ds: int) -> str:
    """The same picture as box-drawing text, for a chat that shows mermaid as
    source (the PAIS Playground); the segment line is the one the gateway
    hangs the Tier-1/Tier-0 under."""
    nodes, edges = _nodes(vm, keep_nics, keep_ds)
    label = {nid: safe(text) for nid, _, text in nodes}
    children: Dict[str, List[str]] = {}
    has_parent = set()
    for a, b, _ in edges:
        children.setdefault(a, []).append(b)
        has_parent.add(b)
    out: List[str] = []

    def walk(nid: str, prefix: str) -> None:
        kids = children.get(nid, [])
        for n, k in enumerate(kids):
            last = n == len(kids) - 1
            out.append(prefix + ("└─ " if last else "├─ ") + label[k])
            walk(k, prefix + ("   " if last else "│  "))

    for nid, _, _ in nodes:
        if nid not in has_parent:
            out.append(label[nid])
            walk(nid, "")
    return "\n".join(out)


def _rounds(n: int, d: int) -> List[Tuple[int, int, bool]]:
    """(NICs, datastores, with a chart) kept, most first. Every NIC without a
    chart comes before a chart that folds NICs away: the NIC lines are the
    answer, the chart is how it is shown. The last rounds are lines only, fewer of
    them: boxes without a single NIC line answered nothing (QA on #43, cap 1000)."""
    out: List[Tuple[int, int, bool]] = []
    for kn, kd, chart in ((n, d, True), (n, 1, True), (n, d, False), (n, 1, False),
                          (4, 1, True), (2, 1, True), (1, 1, True),
                          (4, 0, False), (2, 0, False), (1, 0, False), (0, 0, False)):
        row = (min(kn, n), min(kd, d), chart)
        if row not in out:
            out.append(row)
    return out


# Room left for the gateway to add each segment's Tier-1/Tier-0 (two nodes,
# two edges, the longer NIC line) and, once, the two class lines -- measured
# on the lab's names with some slack.
RESERVE_PER_SEGMENT = 150
RESERVE_CLASSES = 220


def chart_result(vm: Row, envelope: Dict[str, Any], fits: Callable[[Dict[str, Any], int], bool],
                 mode: str = "mermaid") -> Optional[Dict[str, Any]]:
    """The answer that fits the cap with room for the NSX part, or None.

    Args:
        vm: name, power, host, cluster, datastores, nics (nics_of rows).
        envelope: The result keys to carry (ok, used, headline, next ...).
        fits: fits(candidate, reserve) -- is the candidate plus `reserve`
            characters within the cap.
        mode: "mermaid" or "text" (the box-drawing tree).

    Returns:
        envelope + reply (chart, then one line per path), `vm_topology` for
        the gateway, note; None when even one NIC and no datastore is over.
    """
    nics = list(vm.get("nics") or [])
    stores = list(vm.get("datastores") or [])
    text = mode == "text"
    styles = (False,) if text else (False, True)
    # Content first, then colours, then the gateway's room: a NIC folded away
    # to leave room for styling or for Tier-1/Tier-0 boxes loses the very
    # thing asked. Without the room the gateway still writes the Tier-1/Tier-0
    # into the NIC line (no longer than the line it replaces) and says the
    # chart could not take them.
    for keep_nics, keep_ds, chart in _rounds(len(nics), len(stores)):
        for plain, with_room in [(p, r) for p in styles for r in (True, False)]:
            if not chart and (plain or with_room):
                continue
            drawn = nics[:keep_nics]
            if not chart:
                parts = [summary_line(vm)]
            else:
                body = tree(vm, keep_nics, keep_ds) if text else mermaid(vm, keep_nics, keep_ds, plain)
                body = text_titled(body, title_of(vm)) if text else titled(body, title_of(vm))
                parts = ["```text" if text else "```mermaid", body, "```", reading_line(text, plain)]
            for nic in drawn:
                parts += ["", nic_line(nic)]
            if not chart:
                parts += ["", "그림은 응답 상한을 넘어 줄로만 답합니다."]
            folded = []
            if len(nics) > keep_nics and chart:
                folded.append(f"NIC {len(nics) - keep_nics}개")
            if len(stores) > keep_ds and chart:
                folded.append(f"데이터스토어 {len(stores) - keep_ds}개")
            if folded:
                parts += ["", f"응답 상한 때문에 {', '.join(folded)}는 그림에서 접었습니다 — "
                              f"\"{vm['name']} 정보 전부 알려줘\" 로 전부 볼 수 있습니다."]
            elif not chart and len(nics) > keep_nics:
                parts += ["", f"응답 상한 때문에 NIC {len(nics)}개 중 {keep_nics}개만 적었습니다 — "
                              f"\"{vm['name']} 정보 전부 알려줘\" 로 전부 볼 수 있습니다."]
            segs = [{"nic": n["index"], "segment": n["segment"], "id": n.get("segment_id") or "",
                     "ls": n.get("ls_uuid") or "",
                     "switch": n.get("switch") or "", "kind": "opaque" if n.get("switch_kind") == "nvds" else "dvpg"}
                    for n in drawn if n.get("segment")]
            out = dict(envelope)
            out["reply"] = "\n".join(parts)
            out["data"] = []
            out["vm_topology"] = {"vm": vm["name"], "chart": ("text" if text else "mermaid") if chart else "",
                                  "nsx": segs}
            if segs:
                nxt = [f"{segs[0]['segment']} 세그먼트의 T1 T0 경로"] + list(out.get("next") or [])
                out["next"] = nxt[:2]
            # Short: at a 1,000 character cap every sentence here is a NIC line less.
            out["note"] = "Print `reply` exactly, fences and all, then `next`. Draw no chart of your own."
            reserve = (RESERVE_PER_SEGMENT * len(segs) + (0 if text or plain else RESERVE_CLASSES)) \
                if segs and with_room else 0
            if fits(out, reserve):
                return out
    return None
