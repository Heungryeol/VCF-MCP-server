"""Physical topology: host -> vmnic -> top-of-rack switch port, from LLDP/CDP.

On 159 (2026-10-21) "물리 스위치 토폴로지 상태 보여줘" was refused ("직접
그려내는 기능은 지원하지 않습니다") and "물리 토폴로지" drew the inventory
chart (vCenter -> cluster -> host -> VM). The data was already reachable:
each host's physical NICs (config.network.pnic), which vSwitch / vDS
uplink each one serves (config.network.vswitch / proxySwitch), and what the
switch on the other end announces (HostNetworkSystem.QueryNetworkHint --
a read-only query method, the same call the uplink table has used since
2026-10-16).

When a NIC has no neighbour the answer says WHY, from the switch-side
setting it can read: the vDS / vSwitch Discovery Protocol is off (or
advertise-only), it listens for CDP while the switch sends LLDP, it listens
for LLDP and nothing came (the switch port probably does not transmit),
the link is down, or the query itself failed. A switch is never invented:
without a neighbour the chart draws a "스위치 정보 없음" box with the reason.

물리 토폴로지. 이웃이 없으면 이유(Discovery 꺼짐/불일치/송신 없음/링크 다운/조회 실패)를 말한다.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .topology import CAPTION_MARK, safe, text_titled, titled
from .vc_client import scrub_text

log = logging.getLogger("vcenter_mcp.physical")

Row = Dict[str, Any]

HOST_PROPS = ["name", "runtime.connectionState", "config.network.pnic", "config.network.vswitch",
              "config.network.proxySwitch", "config.network.opaqueSwitch",
              "configManager.networkSystem"]
# "config", not "config.linkDiscoveryProtocolConfig": that path lives on
# VMwareDVSConfigInfo, the subclass, and asking the collector for it on the
# base DistributedVirtualSwitch type is an InvalidProperty on a real vCenter
# (QA on #50; the same trap as config.maxMtu, vim_client._dvs_rows).
DVS_PROPS = ["name", "uuid", "config"]
CLUSTER_PROPS = ["name", "host"]
STATE_KO = {"disconnected": "연결 끊김", "notResponding": "응답 없음"}

KIND_LABEL = {"vds": "vDS", "vss": "표준 스위치", "nvds": "NSX 스위치"}


# --------------------------------------------------------------- routing
_PHYS = re.compile(r"물리|physical|배선|결선|cabling", re.I)
_DRAWISH = re.compile(r"토폴로지|topology|구성도|다이어그램|diagram|그려|그림|연결|connect|네트워크|network"
                      r"|스위치|switch|이웃|neighbou?r|포트|(?<![a-z])ports?(?![a-z])|구성|배선|결선|cabling", re.I)
_LDP = re.compile(r"(?<![a-z])(?:lldp|cdp)(?![a-z])", re.I)
# "LLDP 설정 확인": the answer carries each switch's Discovery setting.
_LDP_SHAPE = re.compile(r"이웃|neighbou?r|토폴로지|topology|구성도|그려|그림|연결|connect|설정", re.I)
_PORT_LINK = re.compile(r"어느\s*스위치\s*포트\S*\s*연결|which\s+switch\s+port"
                        r"|(?<!분산)(?<!분산 )(?:스위치|업링크|uplink|switch)\s*(?:토폴로지|topology|연결도)"
                        r"|호스트\s*네트워크\s*(?:연결도|토폴로지|구성도)", re.I)
# Not this answer: NSX's own picture, how-to and documents, metrics
# (Operations), and the physical server's hardware (the hardware sweep).
_NOT_PHYS = re.compile(r"nsx|(?<![a-z])edge|엣지|방법|절차|how\s+to|문서|(?<![a-z])kb(?![a-z])|매뉴얼|가이드|guide"
                       r"|사용률|사용량|트래픽|traffic|추이|성능|performance|에러|error|드롭|drop|패킷|packet"
                       r"|하드웨어|hardware|제조사|vendor|시리얼|serial|bios|펌웨어|firmware|물리\s*(?:메모리|cpu|코어|서버)"
                       # A setting to change or learn ("포트 설정", "설정은?"); reading it
                       # ("LLDP 설정 확인/상태/보여줘") is this answer's Discovery line.
                       r"|설정(?!\s*(?:확인|상태|보여))|켜\s*줘|바꿔|변경|configure"
                       # Documents and advice (QA on #50, H2): requirements, design,
                       # commands, examples, why/how -- the KB answers those. A vendor
                       # name alone is not one ("Arista 물리 토폴로지", QA2).
                       r"|요구\s*사항|권장|설계|명령|예시|이유|어떻게|차이|best\s*practice|해야|원인"
                       # Logical / virtual switches are NSX's or vCenter's own (QA2 N1).
                       r"|논리|logical|세그먼트|segment|가상\s*스위치|vswitch"
                       # Alerts, events, logs, rates and latency are Operations' / logs';
                       # Tier gateways, TEPs and BGP are NSX's (M1).
                       r"|알림|경고|알람|alert|이벤트|event|로그|(?<![a-z])logs?(?![a-z])|대역폭|bandwidth|처리량"
                       r"|throughput|지연|latency|보안|security|(?<![a-z0-9])t[01](?![a-z0-9])|tier|(?<![a-z])tep"
                       r"|bgp|overlay|오버레이|분산\s*스위치|(?<![a-z])(?:vds|dvs)(?![a-z])\s*(?:토폴로지|구성도)"
                       r"|디스크|disk"
                       # A switch's alarms, health, CPU or state: no ESXi host reads them, and the
                       # picture would pose as that answer. "X 관계" is Operations'; the fleet
                       # ("인프라 구성도"), standard switches and VM networks have charts of their own
                       # (A's re-review of #50, 1). A fault on the link ("esx08 물리 연결 장애") is
                       # the picture's, as "문제" is.
                       r"|alarm|health|헬스|cpu|메모리|memory|상태\s*확인|(?<!연결)(?<!연결 )장애|관계|relation"
                       r"|인프라|infra|표준|standard|(?<![a-z])vss(?![a-z])|vm\s*네트워크", re.I)


def asks_physical_topology(request: str) -> bool:
    """"물리 토폴로지 보여줘", "물리 스위치 토폴로지", "물리 네트워크 구성도",
    "physical topology", "esx08 물리 연결", "esx08 어느 스위치 포트에 연결돼?",
    "LLDP 이웃" -- the vmnic-to-switch picture."""
    text = request or ""
    if _NOT_PHYS.search(text):
        return False
    if _PHYS.search(text) and _DRAWISH.search(text):
        return True
    if _LDP.search(text) and _LDP_SHAPE.search(text):
        return True
    return bool(_PORT_LINK.search(text))


# A host's name ("esx08", "ks-mgmt-esx01.rainbow.lab"); the same shape as
# host_info._host_like without addresses, which name vmk ports as often as hosts.
_ESX_NAME = re.compile(r"(?:^|[-_.])esxi?\d", re.I)
_IPV4 = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")


# --------------------------------------------------------------- collect
def _attr(obj: Any, *path: str) -> Any:
    for part in path:
        if obj is None:
            return None
        obj = getattr(obj, part, None)
    return obj


def _ldp(cfg: Any) -> Tuple[str, str]:
    """(protocol, operation) of a LinkDiscoveryProtocolConfig, "" when unset."""
    return (str(_attr(cfg, "protocol") or "").lower(), str(_attr(cfg, "operation") or "").lower())


def host_uses(pnics: Sequence[Any], vswitches: Sequence[Any], proxies: Sequence[Any],
              opaques: Sequence[Any], dvs: Dict[str, Dict[str, str]]) -> Dict[str, List[Row]]:
    """Which switch (and which vDS uplink) each vmnic serves, with that
    switch's Discovery Protocol setting. Plain values only."""
    by_key = {str(_attr(p, "key") or ""): str(_attr(p, "device") or "") for p in pnics}
    uses: Dict[str, List[Row]] = {str(_attr(p, "device") or ""): [] for p in pnics}

    def dev_of(key: Any) -> str:
        key = str(key or "")
        return by_key.get(key) or key.rsplit("-", 1)[-1]

    for vs in vswitches or []:
        cfg = _attr(vs, "spec", "bridge", "linkDiscoveryProtocolConfig")
        proto, op = _ldp(cfg)
        for key in (_attr(vs, "pnic") or []):
            uses.setdefault(dev_of(key), []).append({
                "kind": "vss", "switch": str(_attr(vs, "name") or ""), "uplink": "",
                # A standard switch speaks CDP only.
                "protocol": proto or "cdp", "operation": op, "readable": cfg is not None,
                "mtu": _attr(vs, "mtu")})
    for ps in proxies or []:
        uuid = str(_attr(ps, "dvsUuid") or "")
        setting = dvs.get(uuid)
        ports = {str(_attr(kv, "key") or ""): str(_attr(kv, "value") or "")
                 for kv in (_attr(ps, "uplinkPort") or [])}
        specs = list(_attr(ps, "spec", "backing", "pnicSpec") or [])
        seen = set()
        for spec in specs:
            dev = str(_attr(spec, "pnicDevice") or "")
            seen.add(dev)
            uses.setdefault(dev, []).append({
                "kind": "vds", "switch": str(_attr(ps, "dvsName") or ""),
                "uplink": ports.get(str(_attr(spec, "uplinkPortKey") or ""), ""),
                "protocol": (setting or {}).get("protocol", ""), "operation": (setting or {}).get("operation", ""),
                "readable": bool(setting and setting.get("operation")), "mtu": (setting or {}).get("mtu")})
        for key in (_attr(ps, "pnic") or []):
            dev = dev_of(key)
            if dev not in seen:
                uses.setdefault(dev, []).append({
                    "kind": "vds", "switch": str(_attr(ps, "dvsName") or ""), "uplink": "",
                    "protocol": (setting or {}).get("protocol", ""),
                    "operation": (setting or {}).get("operation", ""),
                    "readable": bool(setting and setting.get("operation"))})
    for osw in opaques or []:
        for key in (_attr(osw, "pnic") or []):
            uses.setdefault(dev_of(key), []).append({
                "kind": "nvds", "switch": str(_attr(osw, "name") or ""), "uplink": "",
                "protocol": "", "operation": "", "readable": False})
    return uses


def collect_blocking(client, si, vim) -> List[Row]:
    """Every host's physical NICs, their switch use and LLDP/CDP neighbour.

    Two property sweeps (switches, hosts) and one QueryNetworkHint per
    connected host. QueryNetworkHint only reads what the host has heard;
    it changes nothing.

    Returns:
        One row per (host, vmnic): host, pnic (vim object), hint (or None),
        hint_error ("" or why the query failed), uses (host_uses rows).
    """
    dvs: Dict[str, Dict[str, str]] = {}
    try:
        for row in client._collect_blocking(si, vim.DistributedVirtualSwitch, DVS_PROPS):
            proto, op = _ldp(_attr(row.get("config"), "linkDiscoveryProtocolConfig"))
            dvs[str(row.get("uuid") or "")] = {"name": str(row.get("name") or ""),
                                               "protocol": proto, "operation": op,
                                               # maxMtu, like the Discovery setting, is
                                               # on the subtype's config: read off it.
                                               "mtu": _attr(row.get("config"), "maxMtu")}
    except Exception as exc:                    # noqa: BLE001
        # Without the switch settings the reason is "unreadable", never "off".
        log.info("physical: distributed switch settings unavailable: %s", exc)
    # Which cluster each host is in, so "ks-mgmt-cl01 물리 구성도" picks its
    # hosts instead of answering "no host named ks-mgmt-cl01" (QA M2).
    cluster_of: Dict[str, str] = {}
    clusters: List[str] = []                    # empty ones too: "mgmt-cluster 물리 연결" is 0 hosts
    try:
        for c in client._collect_blocking(si, vim.ClusterComputeResource, CLUSTER_PROPS):
            clusters.append(str(c.get("name") or ""))
            for ref in (c.get("host") or []):
                cluster_of[str(getattr(ref, "_moId", "") or "")] = str(c.get("name") or "")
    except Exception as exc:                    # noqa: BLE001
        log.info("physical: cluster membership unavailable: %s", exc)
    rows: List[Row] = []
    for h in client._collect_blocking(si, vim.HostSystem, HOST_PROPS):
        name = str(h.get("name") or "")
        cluster = cluster_of.get(str(h.get("_moid") or ""), "")
        pnics = list(h.get("config.network.pnic") or [])
        uses = host_uses(pnics, list(h.get("config.network.vswitch") or []),
                         list(h.get("config.network.proxySwitch") or []),
                         list(h.get("config.network.opaqueSwitch") or []), dvs)
        hints: Dict[str, Any] = {}
        error = ""
        state = str(h.get("runtime.connectionState") or "")
        if state and state != "connected":
            error = f"호스트 {STATE_KO.get(state, state)}"
        else:
            try:
                devices = [str(_attr(p, "device") or "") for p in pnics]
                ns = h.get("configManager.networkSystem")
                for hint in ns.QueryNetworkHint(device=devices) or []:
                    hints[str(_attr(hint, "device") or "")] = hint
            except Exception as exc:            # noqa: BLE001
                # The fault's message is printed in the table ("조회 실패(…)"): scrubbed and clipped (#764 K-57).
                cfg = getattr(client, "config", None)
                error = scrub_text(type(exc).__name__ + (f": {getattr(exc, 'msg', '')}" if getattr(exc, "msg", "") else ""),
                                   str(getattr(cfg, "vc_user", "") or ""), str(getattr(cfg, "vc_password", "") or ""))
                log.info("physical: QueryNetworkHint failed on %s: %s", name, exc)
        for p in pnics:
            dev = str(_attr(p, "device") or "")
            rows.append({"host": name, "pnic": p, "hint": hints.get(dev), "hint_error": error,
                         "uses": uses.get(dev, []), "cluster": cluster, "all_clusters": clusters})
    return rows


# --------------------------------------------------------------- shape
def _speed(pnic: Any) -> Tuple[str, bool]:
    mb = _attr(pnic, "linkSpeed", "speedMb")
    if not isinstance(mb, int) or mb <= 0:
        return "링크 다운", True
    text = f"{mb / 1000:g} Gb/s" if mb >= 1000 else f"{mb} Mb/s"
    if _attr(pnic, "linkSpeed", "duplex") is False:
        text += " half"
    return text, False


def _use_text(use: Optional[Row]) -> str:
    if not use:
        return "업링크 미사용"
    text = f"{KIND_LABEL.get(use['kind'], use['kind'])} {use['switch']}".strip()
    return text + (f" {use['uplink']}" if use.get("uplink") else "")


def _reason(row: Row, use: Optional[Row], any_lldp: bool, any_cdp: bool) -> Dict[str, str]:
    """Why this NIC has no neighbour: code, short tag, chart box, headline
    phrase and the full sentence -- from what was read, never guessed
    beyond what the sentence says it guesses."""
    if row["down"]:
        return {"code": "down", "short": "링크 다운", "box": "링크 다운", "head": "링크 다운",
                "long": "링크 다운이라 이웃 정보가 없습니다 — Discovery Protocol 문제가 아닙니다(케이블·스위치 포트 확인)."}
    if row["hint_error"]:
        err = row["hint_error"]
        return {"code": "query_failed", "short": "조회 실패", "box": "조회 실패", "head": "이웃 정보 조회 실패",
                "long": f"이웃 정보 조회 실패({err}) — 꺼져 있다는 뜻이 아니라 읽지 못한 것입니다."}
    if not use:
        return {"code": "unused", "short": "업링크 미사용", "box": "업링크 미사용", "head": "어느 스위치의 업링크도 아님",
                "long": "어느 vSwitch·vDS 의 업링크도 아니라 이 NIC 에서는 Discovery Protocol 이 수신하지 않습니다."}
    label = _use_text(dict(use, uplink=""))
    if not use["readable"]:
        nsx = " (NSX 관리 스위치)" if use["kind"] == "nvds" else ""
        return {"code": "unreadable", "short": "설정 읽기 불가", "box": "설정 읽기 불가",
                "head": f"{label} Discovery 설정 읽기 불가",
                "long": (f"{label}{nsx} 의 Discovery Protocol 설정을 읽지 못했습니다 — 스위치 포트의 LLDP 송신과 "
                         "업링크 쪽 LLDP 설정을 확인하세요(꺼졌다고 단정하지 않습니다).")}
    op, proto = use["operation"], (use["protocol"] or "").upper() or "LLDP"
    if op in ("none", "advertise"):
        what = "꺼져 있어" if op == "none" else "송신만 하고 수신은 꺼져 있어"
        fix = ("vDS ▸ 설정 ▸ 고급 ▸ 검색 프로토콜을 LLDP·수신(listen) 이상으로 켜면 나옵니다."
               if use["kind"] == "vds" else
               "표준 스위치는 CDP 만 지원합니다 — 가상 스위치 편집 ▸ CDP 를 수신(listen) 이상으로 켜면, "
               "스위치가 CDP 를 보낼 때 나옵니다.")
        return {"code": "off", "short": f"Discovery 꺼짐(operation={op})", "box": f"{proto} 수신 꺼짐",
                "head": f"{label} Discovery Protocol 꺼짐(operation={op})",
                "long": f"{label} 의 Discovery Protocol 이 {what}(operation={op}) 이웃 스위치 정보를 받지 않습니다 — {fix}"}
    if proto == "CDP":
        seen = " 다른 NIC 는 LLDP 로 이웃을 받고 있습니다." if any_lldp else ""
        fix = (" vDS 검색 프로토콜을 LLDP 로 바꾸면 나옵니다." if use["kind"] == "vds" else
               " 표준 스위치는 LLDP 를 받을 수 없으니 스위치에서 CDP 를 켜거나 이 NIC 를 vDS 로 옮겨야 합니다.")
        return {"code": "mismatch", "short": "프로토콜 불일치 추정(CDP 수신)", "box": "프로토콜 불일치 추정 · CDP 수신",
                "head": f"{label} 프로토콜 불일치 추정(CDP 수신)",
                "long": (f"{label} 는 CDP 를 수신(operation={op}) 중인데 이웃 정보가 없습니다 — 스위치가 LLDP 만 보내면"
                         f"(Arista 기본) 받지 못하므로 프로토콜 불일치가 유력한 원인입니다.{seen}{fix}")}
    if any_cdp and not any_lldp:
        return {"code": "mismatch", "short": "프로토콜 불일치 추정(LLDP 수신)", "box": "프로토콜 불일치 추정 · LLDP 수신",
                "head": f"{label} 프로토콜 불일치 추정(LLDP 수신)",
                "long": (f"{label} 는 LLDP 를 수신(operation={op}) 중인데 이웃 정보가 없고, 다른 NIC 의 스위치는 CDP 를 "
                         "보냅니다 — 프로토콜 불일치가 유력한 원인입니다(vDS 검색 프로토콜을 CDP 로).")}
    return {"code": "no_tx", "short": "스위치 LLDP 송신 없음(추정)", "box": "스위치가 LLDP 를 보내지 않음 추정",
            "head": f"{label} LLDP 수신 중이나 스위치 송신 없음(추정)",
            "long": (f"{label} 는 LLDP 수신(operation={op}) 중이지만 스위치에서 LLDP 를 받지 못했습니다 — 스위치 포트의 "
                     "LLDP 송신(transmit)이 꺼져 있을 가능성(확정 못 함).")}


def shape(raw: Sequence[Row]) -> List[Row]:
    """One row per (host, vmnic): link, neighbour, switch use, and the reason
    when the neighbour is missing."""
    from .vim_client import _uplink_rows      # the LLDP/CDP parsing the uplink table uses
    rows: List[Row] = []
    for r in raw or []:
        base = _uplink_rows([{"host": r.get("host"), "pnic": r.get("pnic"), "hint": r.get("hint")}])[0]
        speed, down = _speed(r.get("pnic"))
        uses = list(r.get("uses") or [])
        use = uses[0] if uses else None
        base.update({"speed": speed, "down": down, "hint_error": str(r.get("hint_error") or ""),
                     "driver": str(_attr(r.get("pnic"), "driver") or ""),
                     "mac": str(_attr(r.get("pnic"), "mac") or ""),
                     "use": " + ".join(_use_text(u) for u in uses) if uses else _use_text(None),
                     "_use": use, "cluster": str(r.get("cluster") or "")})
        if down:
            # A down port can still carry the last hint; a neighbour on a dead
            # link is not a connection.
            base.update({"switch": "", "switch_port": "", "protocol": ""})
        rows.append(base)
    any_lldp = any(r["protocol"] == "LLDP" for r in rows)
    any_cdp = any(r["protocol"] == "CDP" for r in rows)
    for r in rows:
        r["reason"] = None if r["switch"] else _reason(r, r["_use"], any_lldp, any_cdp)
    rows.sort(key=lambda r: (r["host"].lower(), _nic_order(r["vmnic"])))
    return rows


def _nic_order(dev: str) -> Tuple[int, str]:
    m = re.search(r"(\d+)$", dev or "")
    return (int(m.group(1)) if m else 9999, dev)


# --------------------------------------------------------------- render
def _short(host: str) -> str:
    return host.split(".")[0] if re.match(r"esxi?\d", host.lower()) else host


def headline(rows: Sequence[Row], name: str = "") -> str:
    hosts = {r["host"] for r in rows}
    switches = sorted({r["switch"] for r in rows if r["switch"]})
    models = sorted({r["switch_model"] for r in rows if r["switch"] and r.get("switch_model")})
    who = f"{name} 물리 연결" if name else f"물리 토폴로지 — 호스트 {len(hosts)}대"
    line = f"{who}, 물리 NIC {len(rows)}개"
    if switches:
        line += f", 이웃 스위치 {', '.join(switches)}" + (f" ({' / '.join(models)})" if models else "")
    line += "."
    blind = [r for r in rows if r["reason"]]
    if blind:
        counts: Dict[str, int] = {}
        for r in blind:
            counts[r["reason"]["head"]] = counts.get(r["reason"]["head"], 0) + 1
        ranked = sorted(counts.items(), key=lambda kv: -kv[1])
        line += f" 물리 NIC {len(rows)}개 중 {len(blind)}개는 이웃 정보 없음 — "
        if len(ranked) == 1:
            line += ranked[0][0]
        else:
            # The dominant reason first, a second one by name, the rest counted.
            line += ", ".join(f"{head} {n}개" for head, n in ranked[:2])
            rest = sum(n for _, n in ranked[2:])
            if rest:
                line += f", 그 밖의 이유 {rest}개"
        line += "."
    return line


def _target(r: Row) -> Tuple[str, str]:
    """("switch", name) or ("none", reason head) -- what the vmnic connects to."""
    return ("switch", r["switch"]) if r["switch"] else ("none", r["reason"]["head"])


def _mermaid(rows: Sequence[Row], pairs: bool, plain: bool) -> str:
    lines = ["flowchart TB"]
    ids: Dict[Tuple[str, str], str] = {}
    for r in rows:                                   # switches (and reason boxes) first: top row
        key = _target(r)
        if key in ids:
            continue
        nid = f"s{len(ids) + 1}"
        ids[key] = nid
        if key[0] == "switch":
            model = r.get("switch_model") or ""
            label = safe(f"스위치: {key[1]}" + (f" · {model}" if model else ""))
            lines.append(f"{nid}[{label}]" if plain else f"{nid}[[{label}]]")
        else:
            label = safe(f"스위치 정보 없음 · {r['reason']['box']}"
                         + (f" · {_use_text(dict(r['_use'], uplink=''))}" if r.get("_use") and r["reason"]["code"]
                            in ("off", "mismatch", "no_tx", "unreadable") else ""))
            lines.append(f"{nid}[{label}]")
    host_ids: Dict[str, str] = {}
    for r in rows:
        if r["host"] not in host_ids:
            host_ids[r["host"]] = f"h{len(host_ids) + 1}"
            lines.append(f"{host_ids[r['host']]}[{safe('호스트: ' + _short(r['host']))}]")
    edges: List[Tuple[str, str, str, bool]] = []
    if pairs:
        grouped: Dict[Tuple[str, Tuple[str, str]], List[Row]] = {}
        for r in rows:
            grouped.setdefault((r["host"], _target(r)), []).append(r)
        for (host, key), group in grouped.items():
            speeds = sorted({g["speed"] for g in group})
            label = "·".join(g["vmnic"] for g in group) + (f" {speeds[0]}" if len(speeds) == 1 else "")
            edges.append((ids[key], host_ids[host], label, key[0] == "none"))
    else:
        for r in rows:
            key = _target(r)
            port = f"{r['switch_port']} ↔ " if r["switch"] and r["switch_port"] else ""
            edges.append((ids[key], host_ids[r["host"]], f"{port}{r['vmnic']} {r['speed']}", key[0] == "none"))
    for a, b, label, dashed in edges:
        link = "-.-" if dashed and not plain else "---"
        lines.append(f"{a} {link}|{safe(label)}| {b}")
    if not plain:
        lines.append("classDef sw fill:#dbeafe,stroke:#1d4ed8,stroke-width:2px,color:#1e3a8a")
        lines.append("classDef none fill:#fef2f2,stroke:#b91c1c,stroke-dasharray:4 2,color:#7f1d1d")
        lines.append("classDef host fill:#fef3c7,stroke:#d97706,color:#78350f")
        sw = [v for k, v in ids.items() if k[0] == "switch"]
        nn = [v for k, v in ids.items() if k[0] == "none"]
        if sw:
            lines.append(f"class {','.join(sw)} sw")
        if nn:
            lines.append(f"class {','.join(nn)} none")
        lines.append(f"class {','.join(host_ids.values())} host")
    return "\n".join(lines)


def _tree(rows: Sequence[Row]) -> str:
    """The same picture as text, grouped by switch (for a chat that shows
    mermaid as source)."""
    groups: Dict[Tuple[str, str], List[Row]] = {}
    for r in rows:
        groups.setdefault(_target(r), []).append(r)
    out: List[str] = []
    for (kind, label), group in groups.items():
        out.append(f"스위치: {label}" if kind == "switch" else f"스위치 정보 없음: {label}")
        for i, r in enumerate(group):
            port = f" ↔ {r['switch_port']}" if r["switch"] and r["switch_port"] else ""
            out.append(("└─ " if i == len(group) - 1 else "├─ ")
                       + f"{_short(r['host'])} {r['vmnic']} {r['speed']}{port}")
    return "\n".join(out)


def _counts(rows: Sequence[Row]) -> str:
    """"호스트 4, 스위치 2, NIC 8": what the picture holds (it stood in the headline above; the title carries it now)."""
    switches = {r["switch"] for r in rows if r.get("switch")}
    return f"호스트 {len({r['host'] for r in rows})}, 스위치 {len(switches)}, NIC {len(rows)}"


def _reading(diagram: str, rows: Sequence[Row]) -> str:
    """The ※ 참고 line under the picture (dev-A 2026-11-04). The NIC lines under it stay: they are the per-NIC detail."""
    if diagram == "text":
        how = "스위치마다 묶고 그 아래에 연결된 호스트의 NIC(vmnic 속도, 스위치 포트)를 적었습니다."
    elif diagram in ("pair", "plain"):
        how = "위쪽은 스위치, 아래쪽은 호스트이고 선 하나는 호스트와 스위치 한 쌍이며 선 위 글씨는 그 쌍의 vmnic 입니다."
    else:
        how = "위쪽은 스위치, 아래쪽은 호스트이고 선 하나는 물리 NIC 하나이며 선 위 글씨는 스위치 포트 ↔ vmnic 속도입니다."
    if diagram in ("full", "pair") and any(not r.get("switch") for r in rows):
        how += " 점선은 연결된 스위치를 알 수 없는 NIC 입니다."
    return f"{CAPTION_MARK}참고: {how}"


def _nic_line(r: Row) -> str:
    head = f"- {_short(r['host'])} {r['vmnic']} ({r['speed']}) → "
    if r["switch"]:
        port = r["switch_port"] + (f" [{r['port_label']}]" if r.get("port_label") else "")
        return head + f"{r['switch']} {port} ({r['protocol']}) · {r['use']}"
    return head + f"이웃 정보 없음: {r['reason']['short']} · {r['use']}"


def _pairs(rows: Sequence[Row]) -> List[Tuple[str, List[Row]]]:
    """One line per (host, switch or reason), with the NICs behind it."""
    grouped: Dict[Tuple[str, Tuple[str, str]], List[Row]] = {}
    for r in rows:
        grouped.setdefault((r["host"], _target(r)), []).append(r)
    out = []
    for (host, (kind, label)), group in grouped.items():
        # "vDS X uplink2·uplink4", not the switch name once per NIC.
        by_switch: Dict[str, List[str]] = {}
        for g in group:
            u = g.get("_use")
            key = _use_text(dict(u, uplink="")) if u else _use_text(None)
            if u and u.get("uplink") and u["uplink"] not in by_switch.setdefault(key, []):
                by_switch[key].append(u["uplink"])
            by_switch.setdefault(key, [])
        uses = [f"{k} {'·'.join(v)}".strip() for k, v in by_switch.items()]
        speeds = sorted({g["speed"] for g in group})
        if kind == "switch":
            nics = ", ".join(f"{g['vmnic']} {g['switch_port']}".strip() for g in group)
            text = f"- {_short(host)} → {label}: {nics} ({'/'.join(speeds)}) · {' + '.join(uses)}"
        else:
            text = (f"- {_short(host)} → 이웃 정보 없음({group[0]['reason']['short']}): "
                    f"{'·'.join(g['vmnic'] for g in group)} · {' + '.join(uses)}")
        out.append((text, group))
    return out


def _pair_lines(rows: Sequence[Row]) -> List[str]:
    return [text for text, _ in _pairs(rows)]


def _discovery_line(rows: Sequence[Row]) -> str:
    """Each switch's Discovery Protocol setting as read ("vDS LLDP 설정 확인"
    gets its answer here; QA L7)."""
    seen: Dict[str, str] = {}
    for r in rows:
        use = r.get("_use")
        if not use or not use.get("switch"):
            continue
        label = _use_text(dict(use, uplink=""))
        if label in seen:
            continue
        if not use.get("readable"):
            text = f"{label} 읽지 못함"
        else:
            text = f"{label} {(use.get('protocol') or '?').upper()} {use.get('operation') or '?'}"
        # The switch MTU rides along: "esx08 물리 연결 MTU" (QA2) -- a pNIC
        # has no MTU of its own; the vSwitch / vDS it serves does.
        if isinstance(use.get("mtu"), int):
            text += f" (MTU {use['mtu']})"
        seen[label] = text
    return ("Discovery 설정: " + " · ".join(seen.values())) if seen else ""


def _reason_lines(rows: Sequence[Row], with_names: bool) -> List[str]:
    by: Dict[str, List[Row]] = {}
    for r in rows:
        if r["reason"]:
            by.setdefault(r["reason"]["long"], []).append(r)
    if not by:
        return []
    out = ["이웃 정보가 없는 이유:"]
    for long, group in by.items():
        if with_names:
            names = [f"{_short(g['host'])} {g['vmnic']}" for g in group]
            who = ", ".join(names[:4]) + (f" 외 {len(names) - 4}개" if len(names) > 4 else "")
            out.append(f"- {long} ({len(group)}개: {who})")
        else:
            out.append(f"- {long} ({len(group)}개)")
    return out


def answer(raw: Sequence[Row], name: str, envelope: Row, fits: Callable[[Row], bool],
           mode: str = "mermaid") -> Optional[Row]:
    """The reply, folded until it fits: per-NIC chart and lines, then the
    chart by host-switch pair, then the lines by pair, then no chart, then
    fewer lines -- each step said in the answer. None when ``name`` is no
    host, cluster or neighbour switch and not host-shaped either."""
    rows = shape(raw)
    out = dict(envelope)
    scope = ""                                       # "host" | "cluster" | "" (all)
    if name:
        want = name.strip().lower()
        picked = [r for r in rows if r["host"].lower() == want
                  or ("." not in want and r["host"].lower().split(".")[0] == want)]
        if picked:
            scope = "host"
            name = picked[0]["host"]
        else:
            # A cluster's name: its hosts (QA M2: "ks-mgmt-cl01 물리 구성도"
            # answered "no host named ks-mgmt-cl01").
            picked = [r for r in rows if str(r.get("cluster") or "").lower() == want]
            on_switch = [r for r in rows if str(r.get("switch") or "").lower() == want]
            empty = next((c for r in raw for c in (r.get("all_clusters") or []) if c.lower() == want), "")
            if picked:
                scope = "cluster"
                name = picked[0]["cluster"]
            elif on_switch:
                # A neighbour switch's name ("ks-tor-01 물리 연결"): the NICs
                # cabled to it (QA2).
                picked, scope, name = on_switch, "switch", on_switch[0]["switch"]
            elif empty:
                out.update({"data": [], "resolved_name": empty,
                            "headline": f"클러스터 {empty} 에 호스트 0대 — 그릴 물리 연결이 없습니다.",
                            "note": "Reply with `headline` only."})
                return out
            elif not any(r.get("cluster") for r in rows):
                # Membership could not be read: never "없음" for what may be a
                # cluster -- all hosts, and say why.
                out["scope_note"] = f"'{name}' 은 호스트 이름이 아니고 클러스터 소속을 읽지 못해 전체를 보여 줍니다."
                name = ""
            elif _ESX_NAME.search(want) and not _IPV4.fullmatch(want):
                # Shaped like a host and absent from the full host list just read:
                # no other route knows hosts better, so say it is not there.
                return {"error": "not_found", "detail": f"no host or cluster named {name!r}",
                        "headline": f"'{name}' 이라는 이름의 호스트·클러스터가 없습니다. 이름을 확인해 주세요.",
                        "next_step": "List the hosts to see the available names.",
                        "used": envelope.get("used")}
            else:
                # A VM, a vDS, an address: not this picture's object. None lets the
                # next route answer it as main did -- "bvx-testvm01 물리 토폴로지" is
                # the vSphere chart of where that VM sits (A's re-review of #50, 2).
                return None
        if picked and scope:
            rows = picked
            out["resolved_name"] = name
    if not rows:
        out.update({"data": [], "headline": "물리 NIC 정보를 읽지 못했습니다(호스트가 보고한 NIC 가 없음).",
                    "note": "Reply with `headline` only."})
        return out
    line = headline(rows, name if scope == "host" else "")
    if scope == "cluster":
        line = line.replace("물리 토폴로지 —", f"{name} 물리 토폴로지 —", 1)
    elif scope == "switch":
        line = line.replace("물리 토폴로지 —", f"스위치 {name} 에 연결된 물리 NIC —", 1)
    if out.get("scope_note"):
        line = f"{out.pop('scope_note')} {line}"
    out["headline"] = line
    out["data"] = []
    name = name if scope == "host" else ""
    chart = mode not in ("off", "", None, False)
    pairs = _pairs(rows)
    # (diagram, lines by pair, reasons: "names" | "count" | "", line limit)
    rounds: List[Tuple[str, bool, str, Optional[int]]] = []
    if chart:
        first = "text" if mode == "text" else "full"
        rounds += [(first, False, "names", None)]
        if mode != "text":
            # Colours go before NIC lines are merged: a small cap (1000 on the
            # 4K demo) keeps one host's chart that way.
            rounds += [("pair", False, "names", None), ("plainnic", False, "count", None),
                       ("pair", True, "names", None), ("plain", True, "count", None)]
            # The chart carries every link: fewer text lines before no chart
            # (QA M6: 34 uplinks at 2800 dropped a chart that fit alone).
            rounds += [("plain", True, "count", k) for k in range(len(pairs) - 1, -1, -1)]
    rounds += [("", False, "names", None), ("", True, "count", None)]
    rounds += [("", True, "count", k) for k in range(len(pairs) - 1, -1, -1)]
    # Last: the headline alone still carries the counts and the main reason.
    rounds += [("", True, "", 0)]
    discovery = _discovery_line(rows)
    last = out
    for diagram, by_pair, reason_mode, keep in rounds:
        parts = [line, ""]
        # The title carries the counts, short in the plain rounds (a small cap keeps the chart by shedding words first).
        title = (f"{name} " if name else "") + "물리 토폴로지" + ("" if diagram in ("plain", "plainnic") else f" -- {_counts(rows)}")
        if diagram == "text":
            parts += ["```text", text_titled(_tree(rows), title), "```", _reading(diagram, rows), ""]
        elif diagram:
            parts += ["```mermaid", titled(_mermaid(rows, pairs=diagram in ("pair", "plain"),
                                                    plain=diagram in ("plain", "plainnic")), title),
                      "```", _reading(diagram, rows), ""]
        body = [text for text, _ in pairs] if by_pair else [_nic_line(r) for r in rows]
        cut_nics: List[Row] = []
        if keep is not None and keep < len(body):
            cut_nics = [g for _, group in pairs[keep:] for g in group]
            body = body[:keep]
        parts += body
        reasons = _reason_lines(rows, reason_mode == "names") if reason_mode else []
        if reasons:
            parts += [""] + reasons
        if discovery and reason_mode:
            parts += ["", discovery]
        folded = []
        # One host asked for: there is no smaller question to point at.
        per_host = "" if name else " — \"<호스트> 물리 연결\" 로 한 대씩 보세요"
        if diagram in ("pair", "plain"):
            folded.append("그림은 호스트-스위치 쌍으로 접었습니다.")
        if chart and not diagram:
            folded.append(f"그림은 응답 상한 때문에 뺐습니다{per_host}.")
        if by_pair:
            folded.append(f"NIC 별 줄은 호스트-스위치 쌍으로 접었습니다{per_host}.")
        if cut_nics:
            # Count NICs, not pair lines, and say whose (QA L1).
            hosts = []
            for g in cut_nics:
                if _short(g["host"]) not in hosts:
                    hosts.append(_short(g["host"]))
            who = ", ".join(hosts[:4]) + (f" 외 {len(hosts) - 4}대" if len(hosts) > 4 else "")
            what = "줄" + ("과 그림" if chart and not diagram else "")
            drawn = "(그림에는 있음)" if diagram else ""
            folded = [f"NIC {len(cut_nics)}개(호스트 {who})의 {what}은 응답 상한 때문에 뺐습니다{drawn}{per_host}."]
        if reasons == [] and reason_mode == "" and any(r["reason"] for r in rows):
            folded.append("이유 설명도 뺐습니다.")
        if folded:
            parts += [""] + folded
        candidate = dict(out)
        candidate["reply"] = "\n".join(p for i, p in enumerate(parts) if p or (i and parts[i - 1]))
        candidate["note"] = ("Output `reply` exactly as given"
                             + (", the ```mermaid block with its fences" if diagram and diagram != "text" else "")
                             + (", the ```text block" if diagram == "text" else "")
                             + ". Add nothing; name no switch not in it.")
        if folded:
            candidate["folded"] = True             # the reply says what; not twice on the wire
        last = candidate
        if fits(candidate):
            return candidate
    return last
