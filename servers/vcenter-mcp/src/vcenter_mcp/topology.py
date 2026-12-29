"""The vSphere inventory as a chart: vCenter -> clusters -> hosts -> VMs.

"vSphere 구성도 그려줘", "ks-mgmt-cl01 구성도", "esx08 토폴로지" draw what the
inventory already holds: the host sweep (name, parent cluster, GPU) and
the VM sweep (name, host, power state). VMs are folded under each host --
five by name, the rest one "VM ×N" box -- and fewer when the cap says so.
What the VCF fleet looks like (instances, domains, Operations' relationship
API) is the Operations server's picture; this one stops at vCenter's own
objects.

Two renderings share one tree: a ```mermaid chart for a chat that draws it
(the Open WebUI) and a box-drawing text tree for one that shows mermaid as
source (the PAIS Playground). Every node is numbered so "2번 구성도",
"7번 정보" can point at it afterwards.

The chart grammar (safe labels, shapes, classes, folding) is the NSX
server's, copied: products share no code.

vSphere 인벤토리 구성도. 호스트·VM 전수 조회 둘로 그리고, VM 은 호스트마다
접는다. 상한에 맞춰 더 접고, 접었으면 답에 적는다.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

Row = Dict[str, Any]

_UNSAFE = re.compile(r"[()\"'<>\[\]{}|@`#;\\]")
_KEEP_ROUNDS = (5, 3, 2, 1, 0)
# 그림은 왼쪽에서 오른쪽으로(flowchart LR) 그린다: 위에서 아래로 그리면 가로가 맨 아랫줄의 칸 수만큼 늘어나(호스트 4대, VM 108대에 6,000px 넘게)
# 대화창 폭 770px 에 맞춰 줄면 글자가 2px 이 된다(159 11-04, #250 검증). 가로로 그리면 폭은 네 단(vCenter·클러스터·호스트·VM)으로 1,000px 안팎에 머물고
# 세로가 길어지므로, 세로 줄 수(호스트 한 줄 + 그 VM 칸들)가 _ROW_BUDGET 을 넘지 않도록 호스트마다 그리는 VM 수를 줄인다.
# The picture runs left to right: top to bottom its width is the number of boxes on the bottom row (6,000px+ for 4 hosts and 108 VMs, which the chat
# window scaled to 2px text). Left to right the width stays at four columns and the height grows, so the VMs per host shrink until the rows fit.
# 159 11-09 (dev-A): 호스트 4대 × (VM 3대 + 접힘 1칸) = 16줄은 1,250px 가까이 되어 한 화면에 들어오지 않았다("그래프 너무 커"). 8줄이면 600px 안팎이다.
# 159 11-09: 4 hosts x (3 VMs + a fold) = 16 lines drew about 1,250px, more than one screen; 8 lines draw about 600px.
_ROW_BUDGET = 8
# Kinds: the vCenter itself, a cluster, a host, a VM, a folded "VM ×N".
_SHAPES = {"root": ("{{", "}}"), "cluster": ("(", ")"), "host": ("[", "]"), "vm": ("[", "]"),
           "fold": ("[[", "]]")}
_CLASSES = [
    "classDef root fill:#dbeafe,stroke:#1d4ed8,stroke-width:2px,color:#1e3a8a,font-weight:bold",
    "classDef cluster fill:#ccfbf1,stroke:#0f766e,stroke-width:2px,color:#134e4a",
    "classDef host fill:#fef3c7,stroke:#d97706,color:#78350f",
    "classDef vm fill:#f8fafc,stroke:#94a3b8,color:#0f172a",
    "classDef fold fill:#e2e8f0,stroke:#64748b,stroke-dasharray:4 2,color:#334155",
]
_MARK = "stroke:#2563eb,stroke-width:4px"
# Label prefixes the coloured chart leaves out (the number stays in front of the name).
_BARE = {"root": "vCenter: ", "vm": "VM: "}
# 그림 폭이 대화창(770px)보다 크면 그만큼 글자가 줄어든다(1,138px 면 16px 글자가 11px). 글자를 키우고 칸 사이를 좁혀 폭을 940px 안팎으로 맞추면
# 같은 그림의 글자가 16px 안팎으로 읽힌다(159 11-04, dev-A: "글씨를 읽어볼 수가 없네"). 머리말 config 를 모르는 mermaid 는 그냥 무시한다.
# The chat window scales a picture wider than 770px down (1,138px made 16px text 11px). Bigger text and tighter gaps keep it near 940px,
# so the text reads at about 16px. A mermaid that does not know the frontmatter config ignores it.
_LOOK = ("config:\n  themeVariables:\n    fontSize: 20px\n  flowchart:\n    rankSpacing: 20\n    nodeSpacing: 12\n    padding: 6\n")
# ①..⑳ only: the ㉑..㊿ block rendered as odd double-struck glyphs in the
# Playground's code font (2026-10-20), so 21 onwards is written "21.".
_CIRCLED = [chr(0x2460 + i) for i in range(20)]
CIRCLED_INDEX = {mark: i + 1 for i, mark in enumerate(_CIRCLED)}
KIND_KO = {"root": "vCenter", "cluster": "클러스터", "host": "호스트", "vm": "VM"}


def numbered(index: int, plain: bool = False) -> str:
    """"①" for 1 … "⑳" for 20, then "21." and on; `plain` writes "1."
    throughout (the text tree: the Playground's code font draws the
    circled digits too small to read, 2026-10-20)."""
    if plain or not 0 < index <= len(_CIRCLED):
        return f"{index}."
    return _CIRCLED[index - 1]


def safe(label: str) -> str:
    """A label mermaid renders as written: no node syntax, no leading "/"."""
    text = _UNSAFE.sub(" ", str(label or ""))
    text = text.lstrip("/ ").strip()
    text = re.sub(r"\s+", " ", text)
    return text or "-"


class Graph:
    """Nodes and edges of one chart; mermaid or a text tree."""

    def __init__(self) -> None:
        self._labels: List[str] = []
        self._kinds: List[str] = []
        self._edges: List[Tuple[int, int, str]] = []
        self._marked: List[int] = []
        self._numbers: List[int] = []          # the number shown per node

    def node(self, label: str, kind: str) -> int:
        index = len(self._labels) + 1
        self._labels.append(safe(label))
        self._kinds.append(kind)
        self._numbers.append(index)
        return index

    def label(self, i: int, plain: bool = False) -> str:
        """Node i's label with its number in front."""
        return f"{numbered(self._numbers[i - 1], plain)} {self._labels[i - 1]}"

    def _children(self) -> Tuple[Dict[int, List[int]], set]:
        children: Dict[int, List[int]] = {}
        has_parent = set()
        for a, b, link in self._edges:
            if link == "~~~":
                continue
            children.setdefault(a, []).append(b)
            has_parent.add(b)
        return children, has_parent

    def reading_order(self) -> List[int]:
        """Node ids in the order the tree reads them, top to bottom: a
        host, then its VMs, then the next host -- so the numbers run down
        the picture instead of jumping (hosts 3-6, VMs 7-30)."""
        children, has_parent = self._children()
        out: List[int] = []

        def walk(i: int) -> None:
            out.append(i)
            for k in children.get(i, []):
                walk(k)

        for r in range(1, self.nodes + 1):
            if r not in has_parent:
                walk(r)
        return out

    def renumber(self) -> List[int]:
        """Number the nodes in reading order; returns the old id of each
        new number (new 1 -> old ids[0]) so a legend can follow."""
        order = self.reading_order()
        for new, old in enumerate(order, start=1):
            self._numbers[old - 1] = new
        return order

    def edge(self, parent: int, child: int) -> None:
        kind = self._kinds[child - 1]
        link = "-.->" if kind == "fold" else "==>" if self._kinds[parent - 1] == "root" else "-->"
        self._edges.append((parent, child, link))

    def mark(self, node: int) -> None:
        self._marked.append(node)

    @property
    def nodes(self) -> int:
        return len(self._labels)

    def mermaid(self, plain: bool = False) -> str:
        lines = ["flowchart LR"]
        for i, kind in enumerate(self._kinds, start=1):
            open_, close = ("[", "]") if plain else _SHAPES[kind]
            label = self.label(i)
            if not plain and kind in _BARE:
                # The hexagon and the rounded box say "vCenter" and "cluster" and the VM boxes need no "VM:": every prefix dropped is a
                # narrower picture, hence bigger text (159 11-04). The plain chart has no shapes or colours, so it keeps them.
                label = label.replace(_BARE[kind], "", 1)
            lines.append(f"n{i}{open_}{label}{close}")
        lines += [f"n{a}{'-->' if plain else link}n{b}" for a, b, link in self._edges]
        if not plain:
            lines += _CLASSES
            for kind in _SHAPES:
                members = [f"n{i}" for i, k in enumerate(self._kinds, start=1) if k == kind]
                if members:
                    lines.append(f"class {','.join(members)} {kind}")
        lines += [f"style n{i} {_MARK}" for i in self._marked]
        return "\n".join(lines)

    def tree(self) -> str:
        """The same picture in box-drawing characters, numbered "1." on
        (plain digits -- the circled ones are unreadable in a code font)."""
        children, has_parent = self._children()
        marked = set(self._marked)

        def line(i: int) -> str:
            return self.label(i, plain=True) + ("  ◀ 대상" if i in marked else "")

        out: List[str] = []

        def walk(i: int, prefix: str) -> None:
            kids = children.get(i, [])
            for n, k in enumerate(kids):
                last = n == len(kids) - 1
                out.append(prefix + ("└─ " if last else "├─ ") + line(k))
                walk(k, prefix + ("   " if last else "│  "))

        for r in [i for i in range(1, self.nodes + 1) if i not in has_parent]:
            out.append(line(r))
            walk(r, "")
        return "\n".join(out)


def _vm_label(vm: Row) -> str:
    power = str(vm.get("power_state") or "")
    tail = " · off" if power.lower().endswith("off") else ""
    return f"VM: {vm.get('name', '')}{tail}"


def _host_label(host: Row) -> str:
    gpu = str(host.get("gpu") or "")
    return f"호스트: {host.get('name', '')}" + (f" · GPU {gpu}" if gpu else "")


def counts_line(hosts: Sequence[Row], vms: Sequence[Row], clusters: Sequence[str] = ()) -> str:
    clusters = set(clusters) | {str(h.get("cluster") or "") for h in hosts if h.get("cluster")}
    on = sum(1 for v in vms if not str(v.get("power_state") or "").lower().endswith("off"))
    gpu = sum(1 for h in hosts if h.get("gpu"))
    return (f"클러스터 {len(clusters)}, 호스트 {len(hosts)}" + (f"(GPU {gpu})" if gpu else "")
            + f", VM {len(vms)}(켜짐 {on})")


def host_name_of(hosts: Sequence[Row], lowered: str) -> str:
    """The host's name as the inventory spells it, from its lower-cased key."""
    for h in hosts:
        if str(h.get("name", "")).lower() == lowered:
            return str(h.get("name", ""))
    return lowered


def build(root: str, hosts: Sequence[Row], vms: Sequence[Row], keep: int,
          target: str = "", clusters: Sequence[str] = ()) -> Tuple[Graph, int, List[Tuple[str, str]]]:
    """The chart: root -> clusters -> hosts -> VMs, `keep` VMs per host.

    Args:
        root: The vCenter's name, the top node.
        hosts: Rows with name, cluster ("" when standalone), gpu.
        vms: Rows with name, host, power_state.
        keep: VMs drawn by name under each host before the rest fold.
        target: The object the user named, outlined when drawn.

    Returns:
        The graph, how many VMs were folded, and (kind, name) per node in
        number order -- ("", "") for a folded group.
    """
    g = Graph()
    legend: List[Tuple[str, str]] = []
    want = (target or "").strip().lower()
    top = g.node(f"vCenter: {root}", "root")
    legend.append(("root", root))
    cluster_ids: Dict[str, int] = {}
    host_ids: Dict[str, int] = {}
    for h in sorted(hosts, key=lambda r: (str(r.get("cluster") or "~"), str(r.get("name", "")).lower())):
        cluster = str(h.get("cluster") or "")
        if cluster and cluster not in cluster_ids:
            cluster_ids[cluster] = g.node(f"클러스터: {cluster}", "cluster")
            legend.append(("cluster", cluster))
            g.edge(top, cluster_ids[cluster])
            if want and cluster.lower() == want:
                g.mark(cluster_ids[cluster])
        name = str(h.get("name", ""))
        host_ids[name.lower()] = g.node(_host_label(h), "host")
        legend.append(("host", name))
        g.edge(cluster_ids[cluster] if cluster else top, host_ids[name.lower()])
        if want and (name.lower() == want or name.lower().split(".")[0] == want):
            g.mark(host_ids[name.lower()])
    # Clusters without a host, after the ones with (QA #14 M4: the chart
    # said "클러스터 1" where the overview counts 2); last, so the numbers
    # of the populated part do not move.
    for cluster in sorted(clusters, key=str.lower):
        if cluster and cluster not in cluster_ids:
            cluster_ids[cluster] = g.node(f"클러스터: {cluster}", "cluster")
            legend.append(("cluster", cluster))
            g.edge(top, cluster_ids[cluster])
            if want and cluster.lower() == want:
                g.mark(cluster_ids[cluster])
    folded = 0
    by_host: Dict[str, List[Row]] = {}
    for v in vms:
        by_host.setdefault(str(v.get("host") or "").lower(), []).append(v)
    for host in sorted(by_host):
        parent = host_ids.get(host)
        if parent is None:                       # a VM whose host is not drawn
            continue
        group = sorted(by_host[host], key=lambda r: str(r.get("name", "")).lower())
        if want:
            group.sort(key=lambda r: 0 if str(r.get("name", "")).lower() == want else 1)
        shown, rest = group[:keep], group[keep:]
        for v in shown:
            node = g.node(_vm_label(v), "vm")
            legend.append(("vm", str(v.get("name", ""))))
            g.edge(parent, node)
            if want and str(v.get("name", "")).lower() == want:
                g.mark(node)
        if rest:
            folded += len(rest)
            node = g.node(f"VM ×{len(rest)}", "fold")
            # The folded group remembers its host, so "9번 펼쳐줘" can list it.
            legend.append(("fold", host_name_of(hosts, host)))
            g.edge(parent, node)
    # Numbers run down the picture (host, its VMs, next host), not in the
    # order the nodes were made -- the text tree is read top to bottom.
    legend = [legend[old - 1] for old in g.renumber()]
    return g, folded, legend


def _hint_line(legend: Sequence[Tuple[str, str]]) -> str:
    """The follow-up examples, with numbers that are ON this chart: the first
    host, the first VM, the first folded box (a fixed "7번" pointed at nothing
    on a four-node chart, 157 2026-10-20)."""
    first = {}
    for i, (kind, _) in enumerate(legend, start=1):
        first.setdefault(kind, i)
    examples = []
    if "host" in first:
        examples.append(f"\"{first['host']}번 구성도\"")
    elif "cluster" in first:
        examples.append(f"\"{first['cluster']}번 구성도\"")
    if "vm" in first:
        examples += [f"\"{first['vm']}번 정보\"", f"\"{first['vm']}번은 어느 호스트에서 돌고 있어?\""]
    if "fold" in first:
        examples.append(f"접힌 칸은 \"{first['fold']}번 펼쳐줘\"")
    return "그림의 번호로 이어 물을 수 있습니다: " + ", ".join(examples) if examples else ""


# 그림 제목은 Operations 선그래프와 같은 『 … 』 이고, 그림 아래 한 줄은 "※ 참고: …" 이다(dev-A 2026-11-04). 그림 아래에 따로 있던 개수 줄은
# 제목으로, 번호 안내 줄은 참고 줄로 들어간다. mermaid 는 머리말(frontmatter)의 title 로, 글 그림(text)은 첫 줄로 제목을 적는다.
# The title is the line charts' 『 … 』 and the line under the chart is "※ 참고: …". The counts line that stood under the chart is in the
# title now, the numbering hint in the reading line. A mermaid chart takes it as frontmatter, a text tree as its first line.
TITLE_OPEN = "『 "
TITLE_CLOSE = " 』"
CAPTION_MARK = "※ "


def title_text(text: str) -> str:
    """A title safe inside the frontmatter's double quotes: no quote, no backslash, one line."""
    return re.sub(r"\s+", " ", str(text or "").replace('"', "'").replace("\\", " ")).strip()


def titled(code: str, title: str, look: str = "") -> str:
    return f'---\ntitle: "{TITLE_OPEN}{title_text(title)}{TITLE_CLOSE}"\n{look}---\n{code}'


def text_titled(tree: str, title: str) -> str:
    return f"{TITLE_OPEN}{title_text(title)}{TITLE_CLOSE}\n\n{tree}"


def reading_line(hint: str, brief: bool = False, text: bool = False) -> str:
    """The line under the chart: a mermaid chart runs left to right, the text tree top to bottom."""
    way = "위에서 아래로" if text else "왼쪽부터"
    return (f"{CAPTION_MARK}참고: {way} vCenter, 클러스터, 호스트, VM 순이고 칸마다 번호가 있습니다."
            if not brief else f"{CAPTION_MARK}참고: {way} vCenter, 클러스터, 호스트, VM 순입니다.") + (f" {hint}" if hint else "")


def rows_of(hosts: Sequence[Row], vms: Sequence[Row], keep: int) -> int:
    """How many lines tall the left-to-right chart is at `keep` VMs per host: a host's own line, or its drawn VMs and the one folded box."""
    per_host: Dict[str, int] = {}
    for v in vms:
        per_host[str(v.get("host") or "").lower()] = per_host.get(str(v.get("host") or "").lower(), 0) + 1
    total = 0
    for h in hosts:
        n = per_host.get(str(h.get("name", "")).lower(), 0)
        total += max(1, n if n <= keep else keep + 1)
    return total


def chart_result(root: str, hosts: Sequence[Row], vms: Sequence[Row], envelope: Dict[str, Any],
                 fits: Callable[[Dict[str, Any]], bool], table: str = "", target: str = "",
                 mode: str = "mermaid", clusters: Sequence[str] = (), aside: str = "") -> Optional[Dict[str, Any]]:
    """The answer that fits the cap, or None when even the bare chart does not.

    Folding rounds (5, 3, 2, 1, 0 VMs per host), each tried with the table
    and without; in mermaid mode the same rounds again without colours and
    shapes. The reply carries `_legend` for the caller to remember. `aside`: a line under the picture, in every round -- the table,
    which has it too, is the first thing to go.
    """
    counts = counts_line(hosts, vms, clusters)
    text = mode == "text"
    # The text tree is read down a page, so it keeps every round; the mermaid chart keeps those that fit the row budget (0 always).
    keeps = _KEEP_ROUNDS if text else tuple(k for k in _KEEP_ROUNDS if k == 0 or rows_of(hosts, vms, k) <= _ROW_BUDGET)
    rounds = [(False, k, False) for k in keeps] if text else \
        [(False, k, False) for k in keeps] + [(True, k, False) for k in keeps]
    # Last, the title without the counts and the reading line without its sentence (and without the text-size config, ~110 chars): the
    # 4K profile's 1,000 chars held the chart and a counts line before the title and the reading line were added.
    rounds += [(True, k, True) for k in keeps]
    for plain, keep, brief in rounds:
        g, folded, legend = build(root, hosts, vms, keep, target, clusters)
        title = f"{root} 구성도" if brief else f"{root} 구성도 -- {counts}"
        reading = reading_line("" if plain else _hint_line(legend), brief, text)
        if text:
            parts = ["```text", text_titled(g.tree(), title), "```", reading]
        else:
            parts = ["```mermaid", titled(g.mermaid(plain=plain), title, "" if brief else _LOOK), "```", reading]
        parts += ["", aside] if aside else []
        for with_table in ((True, False) if table else (False,)):
            fold_note = []
            if folded:
                # The table below is one row per host, not the VM list, so
                # the way to the folded VMs is the unfold question.
                fold_note = ["", f"VM 은 호스트마다 {keep}대까지 그리고 나머지 {folded}대는 'VM ×N' 한 칸으로 "
                                 "접었습니다." + ("" if aside and brief else " 접힌 VM 은 그 칸의 번호로 \"N번 펼쳐줘\", 또는 \"<호스트> 에 올라간 VM 목록 보여줘\" 로.")]
            reply = "\n".join(parts + fold_note + (["", table] if with_table else []))
            out = dict(envelope)
            out["reply"] = reply
            out["data"] = []
            out["_legend"] = legend
            out["note"] = ("Output `reply` exactly as given -- the " + ("```text" if text else "```mermaid")
                           + " block with its fences and every line, the ※ 참고 line under it" + (", the line below it" if aside else "")
                           + (", the table" if with_table else "")
                           + " -- then the `next` lines. Add no sentence of your own.")
            if fits({k: v for k, v in out.items() if k != "_legend"}):
                return out
    return None


# "vSphere 구성도 그려줘", "ks-mgmt-cl01 구성도", "esx08 토폴로지", "클러스터와
# 호스트 구성도". Not the VCF fleet ("VCF 구성도", "인프라 상태 요약" -- the
# Operations server's), not NSX ("NSX 토폴로지" -- nsx_query's), not a
# relationship chart ("X 관계 보여줘" -- Operations'), not a how-to.
_DRAW = re.compile(r"토폴로지|topology|구성도|다이어그램|diagram|그려|그림", re.I)
# Not this chart: another product's picture, a how-to, and -- QA on #14
# (2026-10-20) -- a metric or trend ("CPU 추이 그래프 그려줘" is Operations')
# or an object the chart does not hold (vSAN, a distributed switch, a
# network, a datastore: those stay on their own lists).
_NOT_OURS = re.compile(r"nsx|\bedge|엣지|에지|vcf\b|vcf |플릿|fleet|인프라\s*상태|관계|segment|세그먼트|tier|게이트웨이|"
                       r"방법|절차|how|설정|구성하|configure|문서|매뉴얼|"
                       r"사용률|사용량|추이|그래프|graph|chart|차트|지표|metric|성능|performance|"
                       r"\bcpu\b|메모리|memory|iops|지연|latency|트래픽|traffic|부하|"
                       r"vsan|\bdvs\b|\bvds\b|분산\s*스위치|스위치|switch|네트워크|network|"
                       r"데이터스토어|datastore|스토리지|storage|포트\s*그룹|portgroup|vmotion|vmk|"
                       r"업링크|uplink|알람|alarm|로그|\blog|스냅샷|snapshot|인증서|certificate|"
                       # "esx08 GPU 구성도" is the vGPU allocation table, as on main (QA 2 on #14).
                       r"gpu|그래픽", re.I)


def asks_vsphere_topology(text: str) -> bool:
    """Is this a request to draw vCenter's own inventory?"""
    t = (text or "").strip()
    return bool(_DRAW.search(t)) and not _NOT_OURS.search(t)
