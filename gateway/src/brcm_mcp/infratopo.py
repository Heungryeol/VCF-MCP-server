"""A legacy vCenter's topology under its infrastructure answer: vCenter -> datacenter -> cluster -> host.

The admin (11-17): "인프라현황 볼때 레거시 환경은 토폴로지가 안보이는데, 레거시 환경은 VC - dc -클러스터 - 호스트 이렇게
토폴로지 만들어줘" -- and every table the answer had stays as it was. A VCF infrastructure's picture is Operations'
fleet picture (its chip, "VCF 인프라 현황 보여줘"); Operations never sees a legacy vCenter, so this one is drawn here,
from the vCenter's own answers, at the top of the answer above the five tables (infra.build -- the admin, 11-17
11:29: "토폴로지가 항상 젤 위에 있어야해") or alone ("<이름> 인프라 토폴로지 보여줘").

Where each relation comes from -- three answers the vCenter product already gives, asked through the same call
infra.run asks the overview with (a fleet copy's `_copy_call`, which counts each question in Target.side_calls so
"나머지 보여줘" asks the user's own question again, or the hand-over's call for the mounted vCenter):
- "데이터센터 목록 보여줘": the datacenters' names (REST /api/vcenter/datacenter);
- "클러스터 목록 보여줘": which names are clusters, with each one's host count (the SDK clusters sweep);
- "클러스터별 호스트 목록 보여줘": each host under its parent (one SDK host sweep, `| cluster | hosts | host names |`).
  A host outside a cluster has a ComputeResource of its own for a parent, named after the host: a parent that is no
  cluster of the cluster list is such a host.
No answer says which datacenter a cluster is in (the lean vcenter_query has no filter argument, and the clusters
sweep reads no parent). With one datacenter that is no question: every cluster and host is in it. With two or more
the datacenters are drawn by name and the clusters under one box that says their datacenter was not read -- a
datacenter is never guessed (rule 4).

The picture is the vCenter product's grammar (topology.py: flowchart LR, the frontmatter that keeps the text
readable in the chat window, shapes), with VC_TOPOLOGY_CHART read the way the product reads it:
mermaid (default), text (a box-drawing tree, for a chat that shows mermaid as source) or off. BRCM_INFRA_TOPOLOGY=off
asks nothing and adds nothing. A read that failed or ran out of time is one line above the tables, never a reason to
drop them (rule 3).

Colours (the admin, 11-17 16:42: "오브젝트 색깔은 우리 VCF 인프라 현황처럼 … 기본 색깔은 통일하고 해당 객체에 대한 알람이 있으면
알람에 따라 색깔을 다르게"): every node has the one default look, as in Operations' fleet picture, and only an object
that vCenter's own triggered alarms name is coloured -- red `bad`, yellow `warn`, Operations' two classes to the
value. The alarms are the answer table ⑤ is read from (no call more in the infrastructure's answer; the chip's
picture alone asks it, a fourth call). A legacy vCenter has no Operations: the line under the picture says the
colours are vCenter alarms, not Operations health, and says so when they were not read -- no colour is never left
to read as no alarm.
"""
from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .incident import FAILED, SLOW, Asker, _alarm_cell, _rows
from .vmtopo import safe

DC_REQUEST = "데이터센터 목록 보여줘"
CLUSTER_REQUEST = "클러스터 목록 보여줘"
HOSTS_REQUEST = "클러스터별 호스트 목록 보여줘"
REQUESTS = (DC_REQUEST, CLUSTER_REQUEST, HOSTS_REQUEST)

SHAPE = "vCenter → 데이터센터 → 클러스터 → 호스트"
STANDALONE = "(standalone)"     # the product's parent name for a host it read no parent of
# Host names drawn per cluster, fullest first; past the last, "호스트 ×N" alone.
KEEPS = (None, 5, 3, 1, 0)
# Then clusters drawn, the rest one "클러스터 ×N · 호스트 M" box (review F2: twenty clusters were 2,229 chars at any cap).
CLUSTER_KEEPS = (8, 4, 2, 1, 0)
# Datacenters drawn by name when their clusters cannot be placed; the rest are one box.
DC_NAMED = 6

# The product's look (vcenter_mcp/topology.py _LOOK), copied: products share no code, and the 159 chat
# window scaled a wider picture's text down until it could not be read (11-04).
_LOOK = ("config:\n  themeVariables:\n    fontSize: 20px\n  flowchart:\n    rankSpacing: 20\n    nodeSpacing: 12\n"
         "    padding: 6\n")
_SHAPES = {"root": ("{{", "}}"), "dc": ("([", "])"), "cluster": ("(", ")"), "host": ("[", "]"),
           "fold": ("[[", "]]"), "unknown": ("[[", "]]")}
# Operations' fleet picture's two classes (product_mcp/topology.py _CLASS_DEF), to the value: the admin reads the
# two pictures side by side. No class for a kind -- a node with no alarm is the theme's default, as there.
# test_infra holds this copy to the product's.
_CLASS_DEF = {
    "bad": "fill:#fde2e1,stroke:#c0392b,color:#7f1d1d",
    "warn": "fill:#fef3c7,stroke:#b45309,color:#78350f",
}
_COLOUR = {"red": "bad", "yellow": "warn"}
_WORD = {"bad": "red", "warn": "yellow"}
# vCenter's managed object types (the alarm table's entity_type) that are a kind drawn here. A standalone host's
# ComputeResource, a VM, a datastore, a network are not drawn: their alarms are counted in the line, on no parent.
_KIND_OF = {"HostSystem": "host", "ClusterComputeResource": "cluster", "Datacenter": "dc"}
# The root folder, where vCenter-wide alarms fire ("Memory Exhaustion on ks-vcs8" was on it, 159 11-17): vSphere
# names every vCenter's root folder so, and its alarms are the vCenter's own.
ROOT_FOLDER = ("Folder", "Datacenters")


def switched_on() -> bool:
    """BRCM_INFRA_TOPOLOGY alone: the gateway's switch, without the vCenter product's chart mode that enabled() also reads."""
    return os.getenv("BRCM_INFRA_TOPOLOGY", "on").strip().lower() not in ("off", "0", "false", "no")


def enabled() -> bool:
    return switched_on() and mode() != "off"


def mode() -> str:
    """VC_TOPOLOGY_CHART as the vCenter product reads it (vcenter_mcp.config._chart_mode): the site that told the
    product its chat shows mermaid as source, or wants no chart, has told this picture the same. Read here rather
    than imported -- one env name is not worth a guarded import (as infra.yellow reads BRCM_EMOJI)."""
    value = os.getenv("VC_TOPOLOGY_CHART", "").strip().lower()
    if value in ("0", "false", "no", "off", "none", "table"):
        return "off"
    if value in ("text", "tree", "ascii"):
        return "text"
    return "mermaid"


# ------------------------------------------------------------------ reading the three answers
@dataclass
class Group:
    name: str
    hosts: List[str] = field(default_factory=list)   # the names read; fewer than `count` when the product dropped them
    count: int = 0


@dataclass
class Alarms:
    """vCenter's triggered alarms by the object they fired on: {(kind, name): "bad" | "warn"} for the kinds drawn
    (red wins), `outside` alarms on what is not a kind drawn, or `error` -- why no colour can be trusted."""
    by: Dict[Tuple[str, str], str] = field(default_factory=dict)
    outside: int = 0
    total: int = 0
    error: str = ""


@dataclass
class Topology:
    vcenter: str
    datacenters: Optional[List[str]] = None   # None: the list was not read
    clusters: List[Group] = field(default_factory=list)
    standalone: Group = field(default_factory=lambda: Group(""))
    unlisted: int = 0      # clusters the cluster list counted but did not show, less the parents in `unknown`
    unknown: List[Group] = field(default_factory=list)  # parents that may be clusters the cut list did not show, or lone hosts
    total_clusters: int = 0  # the cluster list's own count (its headline)
    dc_why: str = ""       # why the datacenter list was not read (why_not), for the line that says so
    unread: int = 0        # hosts the host table counted but no row of it was read for
    error: str = ""        # why there is no picture at all
    alarms: Optional["Alarms"] = None   # None: nobody read them for this picture (said in the line, never "none")

    @property
    def placed(self) -> bool:
        """Whether every cluster and host is known to be in a datacenter drawn: there is exactly one."""
        return self.datacenters is not None and len(self.datacenters) == 1

    @property
    def hosts(self) -> int:
        return sum(g.count for g in self.clusters + self.unknown) + self.standalone.count + self.unread


def _table(payload: Dict[str, Any]) -> str:
    data = payload.get("data")
    if isinstance(data, dict) and data.get("table"):
        return str(data["table"])
    return str(payload.get("table") or payload.get("reply") or "")


def _int(text: Any) -> Optional[int]:
    m = re.match(r"\s*([\d,]+)", str(text or ""))
    return int(m.group(1).replace(",", "")) if m else None


def _short(name: str) -> str:
    name = (name or "").strip().lower()
    return name if re.fullmatch(r"[\d.]+", name) else name.split(".")[0]


# The product's Korean column labels (VC_TABLE_LABELS=ko, vcenter_mcp.tabledeco.LABELS) back to its own column names.
# 159 runs with them: every answer read here came back "| 이름 | 호스트 수 | …" / "| 클러스터 | 호스트 수 | host names |"
# and the cluster list was "not returned" on both legacy vCenters (run 44002812738). test_infra holds this map to
# the product's (one map of four labels is not worth a guarded import).
_EN = {"이름": "name", "호스트 수": "hosts", "클러스터": "cluster", "호스트 이름": "host names", "host_names": "host names"}


def _table_rows(payload: Dict[str, Any]) -> List[Dict[str, str]]:
    """The answer's table rows keyed by the product's column names, whichever labels the site prints."""
    return [{_EN.get(k, k): v for k, v in r.items()} for r in _rows(_table(payload))]


def why_not(payload: Any, wanted: Tuple[str, ...]) -> str:
    """Why an answer is not the table wanted, short and with no value of the answer in it -- the error code, the
    keys it came with, the columns it had: what the next 159 run needs to say what happened (run 44002812738 said
    only "not returned")."""
    if not isinstance(payload, dict):
        # A tool that raised comes back as text, not JSON (handover.result_payload): not its words -- they are the
        # client library's and may hold more than a code.
        return "JSON 답 없음(도구 오류)"
    if payload.get("error"):
        return f"error={str(payload['error'])[:40]}"
    header = list((_rows(_table(payload)) or [{}])[0])
    if not header:
        return "표 없음(키: " + ",".join(sorted(str(k) for k in payload)[:8]) + ")"
    return f"열 {'·'.join(w for w in wanted if w not in [_EN.get(h, h) for h in header])} 없음(받은 열: {'·'.join(header[:5])})"


def read_datacenters(payload: Any) -> Optional[List[str]]:
    """The datacenters' names from vCenter's datacenter list, None when the answer is not that list."""
    if not isinstance(payload, dict) or payload.get("error") or "datacenter" not in str((payload.get("used") or {}).get("op_id") or ""):
        return None
    rows = _table_rows(payload)
    if rows and "name" not in rows[0]:
        return None
    return [r["name"] for r in rows if r.get("name")]


def read_clusters(payload: Any) -> Optional[Tuple[List[Tuple[str, int]], int]]:
    """([(cluster, hosts)], how many the list counted) from vCenter's cluster list, None when it is not that list.
    The count is the headline's ("클러스터 2개 — …"): the table may show fewer."""
    if not isinstance(payload, dict) or payload.get("error"):
        return None
    if payload.get("ok") and payload.get("data") == [] and (payload.get("used") or {}).get("source") == "vsphere-sdk":
        return [], 0        # no cluster at all: "해당하는 항목이 0개입니다."
    used = payload.get("used") or {}
    rows = _table_rows(payload)
    # The SDK sweep's table, or the REST list's (no hosts column) where the site runs without the SDK: only the
    # names are read here -- the host counts are the host table's (assemble).
    if not rows or "name" not in rows[0] or not ("hosts" in rows[0] or "cluster" in str(used.get("op_id") or "")):
        return None
    out = [(r["name"], _int(r.get("hosts")) or 0) for r in rows if r.get("name")]
    m = re.search(r"클러스터\s*([\d,]+)개", str(payload.get("headline") or ""))
    return out, (int(m.group(1).replace(",", "")) if m else len(out))


def read_parents(payload: Any) -> Optional[Tuple[List[Group], int]]:
    """(every host under its parent, how many hosts the headline counted) from "클러스터별 호스트 목록", None when it is
    not that table. The product drops the names column when the table is over its cap: the counts stay and the names
    are []. A row the table reader could not split (a "|" in a name) is not dropped unsaid: the headline's count is
    the difference."""
    if not isinstance(payload, dict) or payload.get("error"):
        return None
    rows = _table_rows(payload)
    if not rows or "cluster" not in rows[0] or "hosts" not in rows[0]:
        return None
    out = []
    for r in rows:
        names = [n.strip() for n in (r.get("host names") or "").split(",") if n.strip()]
        out.append(Group(r["cluster"], names, _int(r.get("hosts")) or len(names)))
    m = re.search(r"호스트\s*([\d,]+)대", str(payload.get("headline") or ""))
    return out, (int(m.group(1).replace(",", "")) if m else sum(g.count for g in out))


_ALARM_COUNT = re.compile(r"알람\s*([\d,]+)개")


def read_marks(payload: Any, error: str = "") -> Alarms:
    """Which objects vCenter's triggered alarms are on, from the answer table ⑤ is read from. `error` is what the
    caller already knows went wrong (timed out, failed, not the alarm table). Anything short of every alarm with
    its object and the object's type is an error: a picture coloured from part of the list would show an object
    with an alarm as one without (rule 4)."""
    if error or not isinstance(payload, dict):
        return Alarms(error=error or FAILED)
    head = str(payload.get("headline") or "")
    if "트리거된" not in head or payload.get("error"):
        return Alarms(error="vCenter 가 알람 표를 돌려주지 않음")
    if "없습니다" in head:
        return Alarms()
    m = _ALARM_COUNT.search(head)
    total = int(m.group(1).replace(",", "")) if m else -1
    if payload.get("truncated"):
        # Rows, columns or cells went to the product's cap (about 14 alarms at 2,800) -- which, the answer does not say.
        return Alarms(error=f"알람 {total}개의 표가 답 상한에 맞춰 잘림" if m else "알람 표가 답 상한에 맞춰 잘림")
    data = payload.get("data")
    rows = ([{str(k): str(v) for k, v in r.items()} for r in data if isinstance(r, dict)] if isinstance(data, list)
            else _rows(_table(payload)))
    if len(rows) != total:
        # A row the table reader could not split (a "|" in a name), or a headline with no count.
        return Alarms(error=f"알람 {total}개 중 {len(rows)}개만 읽힘" if m else "알람 수를 읽지 못함")
    if rows and "entity_type" not in rows[0]:
        # Without the type a VM named as a host would colour the host: never matched on the name alone.
        return Alarms(error="알람 표에 대상 종류(entity_type) 열이 없음")
    out = Alarms(total=total)
    for r in rows:
        # The Korean labels as incident.alarm_rows reads them (159 runs with VC_TABLE_LABELS=ko).
        entity, kind = _alarm_cell(r, "entity", "대상", "객체"), r.get("entity_type", "").split(".")[-1]
        mark = _COLOUR.get(_alarm_cell(r, "status", "상태").lower())
        key = ("root", "") if (kind, entity) == ROOT_FOLDER else (_KIND_OF.get(kind, ""), entity)
        if not mark or not key[0] or (key[0] != "root" and not entity):
            out.outside += 1
        elif out.by.get(key) != "bad":
            out.by[key] = mark
    return out


async def ask_marks(call, request: str, timeout: float, budget: float) -> Alarms:
    """The alarms asked for the picture alone (the chip's answer has no table ⑤ to share the read with)."""
    payload, why = await Asker(call, timeout, budget)("alarms", "vcenter_query", {"request": request})
    return read_marks(payload, "시간 초과" if why == SLOW else why)


def assemble(vcenter: str, dcs: Optional[List[str]], clusters,
             parents: Optional[Tuple[List[Group], int]], why: str = "") -> Topology:
    """The tree from the three readings; `error` set when the clusters or the hosts were not read, with `why`
    (why_not) when it is known."""
    topo = Topology(vcenter, dcs)
    if clusters is None or parents is None:
        topo.error = ("vCenter 가 " + ("클러스터 목록을" if clusters is None else "클러스터별 호스트 표를") + " 돌려주지 않음"
                      + (f"({why})" if why else ""))
        return topo
    listed, total = clusters
    parents, counted = parents
    topo.unread = max(0, counted - sum(g.count for g in parents))
    complete = len(listed) >= total
    topo.total_clusters = max(total, len(listed))
    # The host counts are the host sweep's alone: it reads every host, and a cluster it has no row for has none
    # (the cluster list's own count is another sweep's; the demo inventory's two disagree).
    by_name = {name.lower(): Group(name) for name, _ in listed}
    extra: List[Group] = []
    for g in parents:
        key = g.name.lower()
        if key in by_name:
            by_name[key].hosts, by_name[key].count = g.hosts, g.count
            continue
        # A parent the cluster list does not have is a lone host's own ComputeResource -- unless the list was cut
        # short, and then only one named after its single host is taken for one. Any other is not known to be either:
        # drawn as such, never as a cluster (review F3: "클러스터: lone0"; and those that are clusters were drawn twice,
        # once by name and once in "클러스터 ×N").
        lone = key in (STANDALONE, "") or complete or (
            g.count == 1 and g.hosts and _short(g.hosts[0]) == _short(g.name))
        if lone:
            topo.standalone.hosts += g.hosts
            topo.standalone.count += g.count
        else:
            extra.append(g)
    topo.clusters = list(by_name.values())
    topo.unknown = extra
    topo.unlisted = max(0, total - len(listed) - len(extra))
    return topo


async def read(call, vcenter: str, timeout: float, budget: float) -> Topology:
    """Ask the three answers at once, each within `timeout` and what is left of `budget` (incident.Asker)."""
    ask = Asker(call, timeout, budget)
    (dc, why_dc), (cl, why_cl), (hp, why_hp) = await asyncio.gather(
        ask("datacenters", "vcenter_query", {"request": DC_REQUEST}),
        ask("clusters", "vcenter_query", {"request": CLUSTER_REQUEST}),
        ask("hosts", "vcenter_query", {"request": HOSTS_REQUEST}))
    if why_cl or why_hp:
        return Topology(vcenter, error="시간 초과" if SLOW in (why_cl, why_hp) else FAILED)
    clusters, parents = read_clusters(cl), read_parents(hp)
    why = (why_not(cl, ("name", "hosts")) if clusters is None else
           why_not(hp, ("cluster", "hosts")) if parents is None else "")
    topo = assemble(vcenter, None if why_dc else read_datacenters(dc), clusters, parents, why)
    if topo.datacenters is None:
        topo.dc_why = why_dc or why_not(dc, ("name",))
    return topo


# ------------------------------------------------------------------ drawing
@dataclass
class Node:
    kind: str
    label: str
    children: List["Node"] = field(default_factory=list)
    dashed: bool = False    # the edge to it: a fold or a box of what was not read
    mark: str = ""          # "bad" | "warn": a triggered alarm on this object, or on what this box folds away


def _worst(marks) -> str:
    marks = [m for m in marks if m]
    return "bad" if "bad" in marks else "warn" if marks else ""


def object_keys(topo: Topology) -> List[Tuple[str, str]]:
    """Every object of the tree an alarm can be on, drawn or folded: what is not here is "not in the picture"."""
    groups = topo.clusters + topo.unknown
    return ([("root", "")] + [("dc", d) for d in topo.datacenters or []] + [("cluster", g.name) for g in groups]
            + [("host", h) for g in groups + [topo.standalone] for h in g.hosts])


def tree(topo: Topology, keep: Optional[int], ckeep: Optional[int] = None) -> Tuple[Node, bool]:
    """(the root, whether any host was folded). `keep` host names per cluster (None: all), `ckeep` clusters (None:
    all; the rest one box with their host count)."""
    by = topo.alarms.by if topo.alarms else {}     # empty when the read was an error (read_marks)
    root = Node("root", f"vCenter: {topo.vcenter}", mark=by.get(("root", ""), ""))
    folded = False

    def fold(label: str, keys) -> Node:
        # A fold never hides an alarm (Operations' folded boxes take the worst colour too): how many of the
        # objects folded away have one, and the worst of them as the box's colour.
        marks = [by[k] for k in keys if k in by]
        return Node("fold", label + (f" · 알람 {len(marks)}" if marks else ""), dashed=True, mark=_worst(marks))

    def of(group: Group) -> List[Tuple[str, str]]:
        return [("cluster", group.name)] + [("host", h) for h in group.hosts]

    def hosts_of(group: Group, lone: bool) -> List[Node]:
        nonlocal folded
        shown = group.hosts if keep is None else group.hosts[:keep]
        out = [Node("host", f"호스트: {h}" + (" · 단독" if lone else ""), mark=by.get(("host", h), "")) for h in shown]
        rest = group.count - len(shown)
        if rest > 0:
            folded = folded or len(shown) < len(group.hosts)
            out.append(fold(f"{'단독 호스트' if lone else '호스트'} ×{rest}", [("host", h) for h in group.hosts[len(shown):]]))
        return out

    under: Node
    if topo.placed:
        under = Node("dc", f"데이터센터: {topo.datacenters[0]}", mark=by.get(("dc", topo.datacenters[0]), ""))
        root.children.append(under)
    else:
        for name in (topo.datacenters or [])[:DC_NAMED]:
            root.children.append(Node("dc", f"데이터센터: {name}", mark=by.get(("dc", name), "")))
        if topo.datacenters and len(topo.datacenters) > DC_NAMED:
            root.children.append(fold(f"데이터센터 ×{len(topo.datacenters) - DC_NAMED}",
                                      [("dc", d) for d in topo.datacenters[DC_NAMED:]]))
        under = Node("unknown", "데이터센터 확인 못 함", dashed=True)
        root.children.append(under)
    shown = topo.clusters if ckeep is None else topo.clusters[:ckeep]
    for g in shown:
        under.children.append(Node("cluster", f"클러스터: {g.name}", hosts_of(g, False), mark=by.get(("cluster", g.name), "")))
    rest = topo.clusters[len(shown):]
    if rest:
        under.children.append(fold(f"클러스터 ×{len(rest)} · 호스트 {sum(g.count for g in rest)}",
                                   [k for g in rest for k in of(g)]))
    if topo.unlisted:
        under.children.append(Node("fold", f"클러스터 ×{topo.unlisted}", dashed=True))
    if topo.unknown:
        box = Node("unknown", "클러스터 여부 확인 못 함", dashed=True)
        if ckeep is None:
            box.children = [Node("cluster", g.name, hosts_of(g, False), mark=by.get(("cluster", g.name), ""))
                            for g in topo.unknown]
        else:
            box.children = [fold(f"부모 ×{len(topo.unknown)} · 호스트 {sum(g.count for g in topo.unknown)}",
                                 [k for g in topo.unknown for k in of(g)])]
        under.children.append(box)
    under.children += hosts_of(topo.standalone, True)
    if topo.unread:
        under.children.append(Node("fold", f"읽지 못한 호스트 ×{topo.unread}", dashed=True))
    return root, folded


def _walk(node: Node, depth: int = 0):
    yield node, depth
    for child in node.children:
        yield from _walk(child, depth + 1)


def _label(n: Node, coloured: bool) -> str:
    """The node's label; where no colour can carry the alarm (the text tree, the picture without class lines) the
    label says it -- dropping the class lines must not drop the alarm."""
    if not n.mark or coloured:
        return n.label
    # No brackets: `safe` takes them out of a label (they end a mermaid node).
    return n.label + (f" {_WORD[n.mark]}" if n.kind == "fold" else f" · 알람 {_WORD[n.mark]}")


def mermaid(root: Node, title: str = "", styled: bool = True) -> str:
    ids: Dict[int, str] = {}
    nodes, edges, by_class = [], [], {}
    for n, _ in _walk(root):
        ids[id(n)] = f"n{len(ids) + 1}"
        a, b = _SHAPES[n.kind]
        nodes.append(f"{ids[id(n)]}{a}{safe(_label(n, styled))}{b}")
        if n.mark:
            by_class.setdefault(n.mark, []).append(ids[id(n)])
    for n, _ in _walk(root):
        for c in n.children:
            arrow = "-.->" if c.dashed else ("==>" if n.kind in ("root", "dc", "unknown") and c.kind != "host" else "-->")
            edges.append(f"{ids[id(n)]}{arrow}{ids[id(c)]}")
    head = f'---\ntitle: "『 {safe(title)} 』"\n{_LOOK}---\n' if title else ""
    body = ["flowchart LR"] + nodes + edges
    if styled:
        # As Operations writes them: each class's definition, then its nodes, in the order they first appear.
        for cls, members in by_class.items():
            body += [f"classDef {cls} {_CLASS_DEF[cls]}", f"class {','.join(members)} {cls}"]
    return f"```mermaid\n{head}" + "\n".join(body) + "\n```"


def text_tree(root: Node, title: str = "", styled: bool = True) -> str:
    lines = [safe(title)] if title else []
    lines.append(safe(_label(root, False)))

    def down(node: Node, prefix: str) -> None:
        for i, child in enumerate(node.children):
            last = i == len(node.children) - 1
            lines.append(prefix + ("└─ " if last else "├─ ") + safe(_label(child, False)))
            down(child, prefix + ("   " if last else "│  "))
    down(root, "")
    return "```text\n" + "\n".join(lines) + "\n```"


CAPTION_MARK = "※ "     # Operations' mark for the line under a chart (product_mcp.trend.CAPTION_MARK)
ALARM_TABLE = "⑤ 트리거된 알람"


def reading(topo: Topology, coloured: bool = True, text: bool = False, brief: bool = False) -> str:
    """The line under the picture, in the form of Operations' fleet picture's ("※ 읽는 법: … 색 있는 칸은 …"): which way
    it runs, what a colour is -- this vCenter's triggered alarms, not Operations health: the two pictures look alike
    and a legacy vCenter has no Operations -- and what the alarms said, or why there is no colour to read.
    `brief` leaves the way it runs out (the step before a host name is folded away); what a colour is and what the
    alarms said are never left out."""
    way = "" if brief else f"읽는 법: {'위에서 아래로' if text else '왼쪽에서 오른쪽으로'} vCenter, 데이터센터, 클러스터, 호스트 순이고 "
    what = "색 있는 칸은" if coloured else "'알람 red'·'알람 yellow' 가 붙은 칸은"
    line = (f"{CAPTION_MARK}{way}{what} 이 vCenter 의 트리거된 알람이 걸린 "
            f"객체({'red 분홍, yellow 노랑' if coloured else '접힌 칸은 그 안의 수'})입니다 — Operations 건강 색이 아닙니다.")
    alarms = topo.alarms
    if alarms is None:
        return line + " 알람을 읽지 않아 색을 칠하지 않음."
    if alarms.error:
        return line + f" 알람을 읽지 못해 색을 칠하지 않음 — {alarms.error}."
    keys = set(object_keys(topo))
    on = [m for k, m in alarms.by.items() if k in keys]
    # A host the product's table had no name for is in the picture as a count only: its alarm is not on a node.
    outside = alarms.outside + len(alarms.by) - len(on)
    # Acknowledged alarms are painted too, as vSphere Client lists them; the admin asked (11-17 18:54) that the line say
    # so, since "확인했는데 왜 빨간가" is the first question an operator who acknowledged an alarm would ask.
    line += (f" 알람이 걸린 객체 {len(on)}개(red {on.count('bad')}, yellow {on.count('warn')}) — 확인(ack)된 알람도 칠함."
             if on else " 그림의 객체 중 트리거된 알람이 걸린 객체 없음.")
    if outside:
        line += f" 그림에 없는 대상(VM 등)의 알람 {outside}개는 칠하지 않음 — 인프라 현황의 {ALARM_TABLE} 수에는 포함."
    return line


def notes(topo: Topology, keep: Optional[int], folded: bool, ckeep: Optional[int] = None) -> List[str]:
    """What the picture could not tell, in so many words (rule 4)."""
    out = []
    if topo.datacenters is None:
        why = f"({topo.dc_why})" if topo.dc_why else ""
        out.append(f"데이터센터 목록을 읽지 못해{why} 클러스터·호스트를 '데이터센터 확인 못 함' 아래에 그림.")
    elif not topo.datacenters:
        out.append("vCenter 의 데이터센터 목록이 비어 있어 클러스터·호스트를 '데이터센터 확인 못 함' 아래에 그림.")
    elif not topo.placed:
        names = ", ".join(topo.datacenters[:DC_NAMED]) + (" 외" if len(topo.datacenters) > DC_NAMED else "")
        out.append(f"데이터센터 {len(topo.datacenters)}개({names}) — vCenter 답에 클러스터가 어느 데이터센터에 있는지가 없어 "
                   "클러스터·호스트를 '데이터센터 확인 못 함' 아래에 그림.")
    # Counted, not named, where the product's table had no names for them -- not where `keep` folded them.
    if any(len(g.hosts) < g.count and (keep is None or len(g.hosts) < keep) for g in topo.clusters + [topo.standalone]):
        out.append("vCenter 답에 호스트 이름이 없는 곳은 수로만 그림.")
    if folded:
        out.append(f"호스트는 클러스터마다 {keep}대까지 그리고 나머지는 '호스트 ×N' 한 칸으로 접음." if keep else
                   "호스트는 클러스터마다 '호스트 ×N' 한 칸으로 접음.")
    if ckeep is not None and len(topo.clusters) > ckeep:
        out.append(f"클러스터는 {ckeep}개까지 그리고 나머지는 '클러스터 ×N' 한 칸으로 접음." if ckeep else
                   "클러스터는 '클러스터 ×N' 한 칸으로 접음.")
    if topo.unlisted:
        out.append(f"클러스터 목록에 보이지 않은 클러스터 {topo.unlisted}개는 '클러스터 ×{topo.unlisted}' 한 칸으로 그림.")
    if topo.unknown:
        out.append(f"클러스터 목록이 {topo.total_clusters}개 중 일부만 보여, 목록에 없는 부모 {len(topo.unknown)}개는 클러스터인지 "
                   "단독 호스트인지 몰라 '클러스터 여부 확인 못 함' 아래에 그림.")
    if topo.unread:
        out.append(f"vCenter 의 호스트 표에서 읽지 못한 호스트 {topo.unread}대는 어느 클러스터인지 모르는 한 칸으로 그림.")
    return out


def title_of(topo: Topology) -> str:
    return f"{topo.vcenter} 토폴로지 -- {counts(topo)}"


def counts(topo: Topology) -> str:
    """"데이터센터 2, 클러스터 3, 호스트 8": the cluster count is the cluster list's own (its headline)."""
    dcs = "?" if topo.datacenters is None else str(len(topo.datacenters))
    return f"데이터센터 {dcs}, 클러스터 {max(topo.total_clusters, len(topo.clusters))}, 호스트 {topo.hosts}"


def drawings(topo: Topology) -> List[Tuple[str, str]]:
    """[(the chart with its notes, what `used.topology` says)], fullest first: every host name with the title, then
    fewer names per cluster, each with the title, without it, and without the class lines too (the alarm is then
    said in the node's label; with no alarm on a node the two are one picture)."""
    out, seen = [], set()
    draw = text_tree if mode() == "text" else mermaid
    steps = [(keep, None) for keep in KEEPS] + [(0, ckeep) for ckeep in CLUSTER_KEEPS]
    for keep, ckeep in steps:
        root, folded = tree(topo, keep, ckeep)
        if ckeep is not None and len(topo.clusters) <= ckeep and not topo.unknown:
            continue        # no cluster folded: the step before drew the same
        if ckeep is None and keep is not None and not folded:
            continue        # nothing more folded than the step before
        # The line under the picture gives way before a name does: whole, then without the way the picture runs
        # (the demo vCenter's four hosts were folded at a 1,000 cap for the sake of that half-line).
        for titled, styled, brief in ((True, True, False), (False, True, False), (False, True, True), (False, False, True)):
            chart = draw(root, title_of(topo) if titled else "", styled)
            if (chart, brief) in seen:
                continue
            seen.add((chart, brief))
            text = "\n".join([chart, reading(topo, styled and draw is mermaid, draw is text_tree, brief)]
                             + notes(topo, keep, folded, ckeep))
            used = (f"folded to {ckeep} clusters" if ckeep is not None else
                    f"folded to {keep} hosts a cluster" if folded else "drawn")
            out.append((text, used))
    return out


def chart_note(alone: bool = False) -> str:
    """What the model is told of the picture: above the tables in the infrastructure's answer, the whole answer in the
    chip's (review F5: one note for both described neither)."""
    fence = "```text" if mode() == "text" else "```mermaid"
    if alone:
        return (f" The answer is the topology alone: print it exactly as it is -- its {fence} fenced block with every "
                "line and the lines under it. Do not redraw it.")
    return (f" The topology comes first, above the tables: print it exactly as it is -- its {fence} fenced block with "
            "every line and the lines under it -- then the rest. Do not redraw or move it.")
