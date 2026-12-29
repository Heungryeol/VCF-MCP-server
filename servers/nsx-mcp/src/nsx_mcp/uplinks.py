"""Two live answers the route table's words could not reach (#1170 Q-2, Q-3).

"T0 업링크 상태 보여줘" was the Tier-0 list (the word T0) and "엣지 노드 패킷 드롭 있어?" the transport node list (the word
엣지 노드): a table of the right objects that says nothing of what was asked. Each is behind an allow-list in the shape of
nsx_health_lookup (#765 N-24) -- every token of the sentence is a known piece, or is the one object name -- because a word
list with vetoes took sentences about segments, profiles, BGP and procedures with it each time it was tried here.

The endpoints and fields are specs/nsx_policy_api.json and specs/nsx_api.json (9.1.1.0); not seen on a lab yet.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Awaitable, Callable, Dict, List, NamedTuple, Optional, Tuple

from .shape import path_id

Reader = Callable[..., Awaitable[Any]]
Row = Dict[str, Any]

# A lab has 2-4 uplinks per Tier-0 and 2-6 interfaces per Edge; the caps bound the reads of one question, and what is left
# out is said in the headline.
MAX_TIER0S = 8
MAX_UPLINKS = 24
MAX_EDGES = 8
MAX_NICS = 8
_AT_ONCE = 6


class Asked(NamedTuple):
    """What the sentence is about: `kind` says the tier / the Edge itself was said, `name` the one object named."""
    kind: bool
    name: str


_JOIN = ((re.compile(r"(?<![a-z0-9])(?:tier|티어)[\s-]*(?:0|제로)(?![0-9])|(?<![a-z0-9])t-0(?![0-9])"), "t0"),
         (re.compile(r"(보여|알려|확인해|조회해|점검해|체크해)\s*(줘요|줘|주세요|줄래)"), r"\1\2"),
         (re.compile(r"up[\s-]link"), "uplink"), (re.compile(r"업\s*링크"), "업링크"))
_TAIL = r"상태|현황|정보|status|state"
_ASK = r"(?:보여|알려|확인해|조회해|점검해|체크해)(?:주세요|줘요|줘|줄래)|어떤가요|어때요|어떤가|어떤지|어때"
_LEAD = r"지금|현재|show|check|get|the|any|is|are|there|of|on"
_PARTICLE = re.compile(r"의|은|는|이|가|을|를|에서|에|들|쪽")
_TIER0_PIECE = re.compile("|".join(f"(?P<{k}>{alt})" for k, alt in (
    ("lead", _LEAD), ("nsx", r"nsx"), ("subject", r"t0"), ("gw", r"게이트웨이|gateway|gw|라우터|router"),
    ("asked", r"업링크들|업링크|uplinks|uplink"), ("part", r"인터페이스|interfaces|interface|포트|ports|port"),
    ("tail", _TAIL + r"|목록|리스트|list|ip|아이피|주소|mtu"), ("fine", r"정상이야|정상인가요|정상인지|정상|괜찮아|살아"), ("ask", _ASK),
    ("exist", r"있어요|있나요|있는지|있어|있나"), ("down", r"다운된|다운|down|끊긴|끊어진"), ("thing", r"거|것|게"))))
_EDGE_PIECE = re.compile("|".join(f"(?P<{k}>{alt})" for k, alt in (
    ("lead", _LEAD), ("nsx", r"nsx"), ("subject", r"엣지|에지|edges|edge"), ("node", r"노드들|노드별|노드|nodes|node|vm"),
    ("packet", r"패킷|packets|packet|트래픽|인터페이스|interfaces|interface|nic|포트"),
    ("asked", r"드롭|드랍|dropped|drops|drop|손실|유실|loss"),
    ("tail", _TAIL + r"|카운터|카운트|통계|건수|수치|개수|수|counters|counter|count|stats|statistics"),
    ("happen", r"발생하고|발생했어|발생했나|발생하나|발생해|발생|나고|되고|되는|나는|생기고"),
    ("exist", r"있어요|있나요|있는지|있어|있나|있니|없어|없나|없는지"), ("thing", r"거|것|게|곳|데"), ("ask", _ASK))))
# A name: ASCII with a digit, dot, hyphen or underscore in it. "vlan", "bgp", "ospf" are not one, so they are a remainder
# and the sentence keeps its route. An address is no name of a gateway or an Edge.
_NAME = re.compile(r"(?=[^\s]*[0-9._-])[a-z0-9][a-z0-9._-]*[a-z0-9]")
_ADDRESS = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")


def _token(token: str, piece: "re.Pattern[str]") -> Optional[List[str]]:
    """The kinds of a token that is known pieces end to end with at most one particle, else None."""
    kinds: List[str] = []
    at = 0
    while at < len(token):
        m = piece.match(token, at)
        if not m:
            break
        # An English piece is a whole word: "t0" in "t0x", "is" in "isp", "port" in "portgroup".
        if m.group(0).isascii() and m.end() < len(token) and token[m.end()].isascii() and token[m.end()].isalnum():
            return None
        kinds.append(m.lastgroup or "")
        at = m.end()
    rest = token[at:]
    if not kinds or (rest and not _PARTICLE.fullmatch(rest)):
        return None
    return kinds


def _read(request: str, piece: "re.Pattern[str]") -> Optional[Tuple[List[str], str]]:
    """(kinds, name) when every token is a piece or the one name, else None."""
    text = (request or "").lower()
    for pattern, put in _JOIN:
        text = pattern.sub(put, text)
    kinds: List[str] = []
    name = ""
    for raw in re.sub(r"[?!,~]", " ", text).split():
        token = raw.strip(".")
        if not token:
            continue
        got = _token(token, piece)
        if got is not None:
            kinds += got
            continue
        said = re.match(r"[a-z0-9._-]+", token)
        rest = token[said.end():] if said else token
        if (said is None or name or _ADDRESS.fullmatch(said.group(0)) or not _NAME.fullmatch(said.group(0))
                or (rest and not _PARTICLE.fullmatch(rest))):
            return None
        name = said.group(0)
    return kinds, name


def tier0_uplinks_asked(request: str, name: str = "") -> Optional[Asked]:
    """Is the sentence only "the state of the Tier-0's uplinks"?

    "T0 업링크 상태 보여줘", "Tier-0 게이트웨이 업링크 인터페이스 상태", "t0-mgmt 업링크 상태", "T0 uplink status", "T0 업링크 다운된
    거 있어?". The word uplink is required: "T0 인터페이스 상태" also covers service and loopback interfaces, which this answer
    does not list. "T0 업링크 경로", "T0 업링크 BGP 상태", "T0 업링크 세그먼트", "T0 업링크 구성 방법", "T0 업링크 vmnic" leave a
    remainder and keep their route. `name` is the tool's own argument, for "업링크 상태" with the gateway lifted out of it.
    """
    got = _read(request, _TIER0_PIECE)
    if got is None or "asked" not in got[0]:
        return None
    kinds, said = got
    if kinds.count("asked") > 1 or kinds.count("subject") > 1 or not ("subject" in kinds or said or name):
        return None
    # "T0 업링크 있어?" and "T0 업링크" ask for the same table; a bare "정상"/"다운" too.
    return Asked("subject" in kinds, said)


def edge_drops_asked(request: str, name: str = "") -> Optional[Asked]:
    """Is the sentence only "are the Edge nodes dropping packets"?

    "엣지 노드 패킷 드롭 있어?", "edge-01 패킷 손실 있어?", "엣지 드롭 카운터 보여줘", "edge node packet drops". A cause, a
    procedure, a period ("최근 1시간", "어제") or a firewall word leaves a remainder: the counters are since the Edge's data
    path started and cannot answer for an hour.
    """
    got = _read(request, _EDGE_PIECE)
    if got is None or "asked" not in got[0]:
        return None
    kinds, said = got
    if kinds.count("asked") > 1 or kinds.count("subject") > 1 or not ("subject" in kinds or said or name):
        return None
    return Asked("subject" in kinds, said)


def named(records: List[Dict[str, Any]], wanted: str) -> List[Dict[str, Any]]:
    """The records whose display name (or id, or first DNS label) is `wanted`, whole and in any case."""
    key = (wanted or "").strip().lower()
    if not key:
        return []
    full = [r for r in records if key in (str(r.get("display_name") or "").lower(), str(r.get("id") or "").lower())]
    return full or [r for r in records if str(r.get("display_name") or "").lower().split(".")[0] == key]


def failed(answer: Any) -> bool:
    return isinstance(answer, dict) and bool(answer.get("error"))


def label(record: Dict[str, Any]) -> str:
    return str(record.get("display_name") or record.get("id") or "")


async def _together(jobs: List[Awaitable[Any]]) -> List[Any]:
    """The reads side by side, a few at a time: one after another, 8 Edges are 40 waits in one turn."""
    gate = asyncio.Semaphore(_AT_ONCE)

    async def one(job: Awaitable[Any]) -> Any:
        async with gate:
            return await job
    return list(await asyncio.gather(*(one(j) for j in jobs)))


# ------------------------------------------------------------------ the Tier-0 uplinks
UPLINK_COLUMNS = ["name", "tier0", "edge", "ip", "admin", "realized", "mtu"]
_REALIZED_FINE = ("SUCCESS", "REALIZED", "UP")
# NSX's words for "I cannot say": neither fine nor a fault.
_REALIZED_UNSAID = ("UNKNOWN", "UNAVAILABLE", "UNINITIALIZED")
# Cut the rows before these columns: an uplink table without its address and state answers nothing.
UPLINK_KEEP = ("name", "tier0", "edge", "ip", "admin", "realized")


def _addresses(interface: Dict[str, Any]) -> str:
    out = []
    for subnet in interface.get("subnets") or []:
        for ip in subnet.get("ip_addresses") or []:
            out.append(f"{ip}/{subnet.get('prefix_len')}" if subnet.get("prefix_len") is not None else str(ip))
    return ", ".join(out)


def _realized(status: Any, why: Callable[[Any], str]) -> str:
    """NSX's own word for whether the interface is in place, or the reason it was not read -- never an empty cell."""
    if failed(status):
        return f"읽지 못함({why(status)})"
    inner = (status or {}).get("consolidated_status") if isinstance(status, dict) else None
    word = str((inner or {}).get("consolidated_status") or (status or {}).get("publish_status") or "") \
        if isinstance(status, dict) else ""
    return word or "값 없음"


async def tier0_uplinks(get: Reader, get_all: Reader, policy: str, tier0s: List[Dict[str, Any]],
                        edges: Any, why: Callable[[Any], str]) -> Tuple[List[Row], str]:
    """(rows, headline): every EXTERNAL interface of the given Tier-0s, its setting and NSX's realization of it.

    A Tier-0 whose interfaces could not be read is named, not counted as one without uplinks.
    """
    labels = {str(n.get("id") or ""): label(n) for n in edges} if isinstance(edges, list) else {}
    unread: List[str] = []
    found: List[Tuple[str, Dict[str, Any]]] = []
    for t0 in tier0s[:MAX_TIER0S]:
        base = f"{policy}/infra/tier-0s/{path_id(t0.get('id'))}/locale-services"
        services = await get_all(base)
        if failed(services):
            unread.append(f"{label(t0)}({why(services)})")
            continue
        for service in services:
            interfaces = await get_all(f"{base}/{path_id(service.get('id'))}/interfaces")
            if failed(interfaces):
                unread.append(f"{label(t0)}({why(interfaces)})")
                continue
            # Spec: EXTERNAL is the default type, so a record without one is an uplink.
            found += [(label(t0), i) for i in interfaces if str(i.get("type") or "EXTERNAL").upper() == "EXTERNAL"]
    shown = found[:MAX_UPLINKS]
    states = await _together([get(f"{policy}/infra/realized-state/status", {"intent_path": str(i.get("path") or "")})
                              for _, i in shown])
    rows = []
    for (tier0, i), status in zip(shown, states):
        edge = str(i.get("edge_path") or "").rstrip("/").rsplit("/", 1)[-1]
        rows.append({"name": label(i), "tier0": tier0, "edge": labels.get(edge, edge), "ip": _addresses(i),
                     # Spec: "If admin_state flag value is not specified then default is UP".
                     "admin": str(i.get("admin_state") or "UP(기본값)"), "realized": _realized(status, why),
                     "mtu": i.get("mtu", "")})
    # The rows a small cap cuts are the last ones: a fault first, then what was not read, then the rest.
    rows.sort(key=lambda r: 0 if r["admin"].upper().startswith("DOWN") or _state(r) == "bad" else 1 if _state(r) == "unsaid" else 2)
    return rows, _uplink_headline(rows, len(found), unread, tier0s)


def _state(row: Row) -> str:
    """"fine", "bad" or "unsaid" (not read, no value, or NSX itself does not know)."""
    word = str(row["realized"])
    if word.startswith("읽지 못함") or word == "값 없음" or word in _REALIZED_UNSAID:
        return "unsaid"
    return "fine" if word in _REALIZED_FINE else "bad"


def _uplink_headline(rows: List[Row], total: int, unread: List[str], tier0s: List[Dict[str, Any]]) -> str:
    parts = []
    if rows:
        parts.append(f"Tier-0 업링크 인터페이스 {total}개" + (f" 중 앞의 {len(rows)}개" if total > len(rows) else ""))
        down = [r["name"] for r in rows if str(r["admin"]).upper().startswith("DOWN")]
        parts.append(f"관리 상태 DOWN {len(down)}개: {', '.join(down[:4])}" if down else "관리 상태 모두 UP")
        unsaid = [r["name"] for r in rows if _state(r) == "unsaid"]
        bad = [f"{r['name']}={r['realized']}" for r in rows if _state(r) == "bad"]
        if bad:
            parts.append(f"NSX 구현 상태가 정상이 아닌 것 {len(bad)}개: {', '.join(bad[:4])}")
        elif not unsaid:
            parts.append("NSX 구현 상태 모두 정상")
        if unsaid:
            parts.append(f"구현 상태를 확인하지 못한 것 {len(unsaid)}개")
    elif not unread:
        names = ", ".join(label(t) for t in tier0s[:4])
        parts.append(f"Tier-0 {names} 에 업링크(EXTERNAL) 인터페이스가 없습니다 (0개)" if tier0s
                     else "Tier-0 게이트웨이가 없습니다 (0개)")
    if unread:
        parts.append("업링크를 읽지 못한 Tier-0: " + ", ".join(unread[:4]))
    if len(tier0s) > MAX_TIER0S:
        parts.append(f"읽지 않은 Tier-0 {len(tier0s) - MAX_TIER0S}개")
    head = " · ".join(parts) + "."
    # What the two columns are not: a cable pulled from the host leaves both of them as they were.
    return head + (" 설정과 구현 상태이며 링크·이웃 통신의 실측은 아닙니다." if rows else "")


# ------------------------------------------------------------------ the Edge nodes' drops
DROP_COLUMNS = ["name", "interface", "link", "rx_dropped", "tx_dropped", "rx_misses", "rx_nombufs", "tx_drops",
                "no_match"]
# The counters that are a drop at the interface. rx_drop_no_match is apart: by the spec it counts packets that no port
# of this Edge was looking for (MAC lookup failure), which a healthy Edge has too.
_DROPS = ("rx_dropped", "tx_dropped", "rx_misses", "rx_nombufs", "tx_drops")
# As UPLINK_KEEP: the counters are the answer, so the rows (the largest first) are cut before them.
DROP_KEEP = ("name", "interface") + _DROPS


def _count(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


async def edge_drops(get: Reader, get_all: Reader, manager: str, edges: List[Dict[str, Any]],
                     why: Callable[[Any], str]) -> Tuple[List[Row], str]:
    """(rows, headline): the drop counters of every interface of the given Edge nodes, the dropping ones first."""
    asked = edges[:MAX_EDGES]
    lists = await _together([get_all(f"{manager}/transport-nodes/{path_id(e.get('id'))}/network/interfaces") for e in asked])
    unread: List[str] = []
    nics: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    cut = 0
    for edge, got in zip(asked, lists):
        if failed(got) or not got:
            unread.append(f"{label(edge)}({why(got) if failed(got) else '인터페이스 목록이 비어 있음'})")
            continue
        real = [n for n in got if str(n.get("interface_id") or "") not in ("", "lo")]
        cut += max(0, len(real) - MAX_NICS)
        nics += [(edge, n) for n in real[:MAX_NICS]]
    stats = await _together([get(f"{manager}/transport-nodes/{path_id(e.get('id'))}/network/interfaces/{n['interface_id']}/stats")
                             for e, n in nics])
    rows: List[Row] = []
    for (edge, nic), got in zip(nics, stats):
        row: Row = {"name": label(edge), "interface": str(nic["interface_id"]),
                    "link": str(nic.get("link_status") or "")}
        counts = {} if failed(got) or not isinstance(got, dict) else got
        for key in _DROPS:
            value = _count(counts.get(key))
            row[key] = "-" if value is None else value
        value = _count(counts.get("rx_drop_no_match"))
        row["no_match"] = "-" if value is None else value
        if all(row[k] == "-" for k in _DROPS):
            unread.append(f"{row['name']} {row['interface']}({why(got) if failed(got) else '드롭 값 없음'})")
            continue
        rows.append(row)
    rows.sort(key=lambda r: -max(r[k] for k in _DROPS if r[k] != "-"))
    head = _drop_headline(rows, unread, len(edges), cut)
    # A column with no count in it takes the room of one that has: left out, and said.
    empty = [k for k in _DROPS + ("no_match",) if rows and all(r[k] in ("-", 0) for r in rows)]
    if set(_DROPS) <= set(empty):
        # Nothing dropped: the two counters every interface has stay, or the zeros the headline claims are not in the table.
        empty = [k for k in empty if k not in ("rx_dropped", "tx_dropped")]
    if empty:
        head += f" 0 이거나 값이 없는 열은 뺐습니다({', '.join(empty)})."
    return [{k: v for k, v in r.items() if k not in empty} for r in rows], head


def _drop_headline(rows: List[Row], unread: List[str], total: int, cut: int) -> str:
    where = "NSX Manager > System > Fabric > Nodes > Edge Transport Nodes 의 해당 노드 인터페이스 통계"
    parts = []
    if not total:
        return "Edge 트랜스포트 노드가 없습니다 (0대)."
    if rows:
        dropping = [r for r in rows if any(r[k] not in ("-", 0) for k in _DROPS)]
        nodes = len({r["name"] for r in rows})
        scope = f"Edge 노드 {nodes}대 · 인터페이스 {len(rows)}개"
        if dropping:
            named_ = ", ".join(f"{r['name']} {r['interface']}" for r in dropping[:4])
            # The number itself, with the interface it is of: whatever a cap cuts from the table, this line stays.
            top = max(((r[k], r, k) for r in dropping for k in _DROPS if r[k] != "-"), key=lambda t: t[0])
            parts.append(f"드롭 카운터 최댓값 {top[1]['name']} {top[1]['interface']} {top[2]} {top[0]}")
            parts.append(f"0 이 아닌 Edge 인터페이스 {len(dropping)}개: {named_}"
                         + (f" 외 {len(dropping) - 4}개" if len(dropping) > 4 else "") + f" ({scope} 확인)")
        else:
            parts.append(f"읽은 드롭 카운터는 모두 0 입니다 ({scope} 확인)")
    if unread:
        parts.append(f"드롭 카운터를 읽지 못한 곳 {len(unread)}: {', '.join(unread[:4])}"
                     + ("" if rows else f" — 드롭이 있는지 확인하지 못했습니다. 볼 곳: {where}"))
    if total > MAX_EDGES:
        parts.append(f"읽지 않은 Edge 노드 {total - MAX_EDGES}대")
    if cut:
        parts.append(f"읽지 않은 인터페이스 {cut}개")
    head = " · ".join(parts) + "."
    # A count since boot is not "now": 12 drops from the day the Edge was deployed read as a fault in progress.
    return head + (" 누적값(Edge 재시작·데이터 경로 재시작 때 초기화)이라 지금 늘고 있는지는 잠시 뒤 다시 물어 견줘야 합니다."
                   if rows else "")
