"""The NSX network topology as a mermaid chart.

"NSX 토폴로지 그려줘" is what the NSX Manager UI's Network Topology screen
shows: Tier-0 -> Tier-1 -> segments. The Policy API has no topology call
(2,324 paths, none of them topology), so the picture is drawn from the
connection fields the gateways-and-segments route already reads: a Tier-1's
`tier0_path`, a segment's `connectivity_path`. No extra call.

The chart must survive two things. The model copies the ```mermaid block
into the answer, so the text has to render in Open WebUI's mermaid (11.x):
no quotes, brackets, `@` (the `@{shape}` syntax) or a leading `/` (the
trapezoid syntax) in a label, or the whole picture is gone. And the answer
has to fit the wire cap, so a gateway with many segments folds them into
one "세그먼트 ×N" node, fewer kept each round (5, 3, 2, 1, 0), the table is
dropped next, and when even the bare chart does not fit the caller falls
back to the table. Folding is said in the answer; nothing is cut silently.

NSX 네트워크 토폴로지를 mermaid 그림으로. 게이트웨이·세그먼트 경로가 이미 읽는
연결 필드로 그리고, 상한에 맞춰 세그먼트를 접는다(접었으면 답에 적는다).
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

Row = Dict[str, Any]

# Mermaid 11 label syntax that breaks a flowchart label. Kept in step with
# the Ops server's chart (servers/vcf-ops-mcp .../topology.py), copied, not
# imported: products share no code.
_UNSAFE = re.compile(r"[()\"'<>\[\]{}|@`#;\\]")
_SEGMENT_KIND = "세그먼트"
_KEEP_ROUNDS = (5, 3, 2, 1, 0)


def safe(label: str) -> str:
    """A label mermaid renders as written.

    Args:
        label: Any object name or subnet.

    Returns:
        The label without the characters that are syntax inside a node,
        without a leading "/", whitespace collapsed; "-" when nothing is
        left.
    """
    text = _UNSAFE.sub(" ", str(label or ""))
    text = text.lstrip("/ ").strip()
    text = re.sub(r"\s+", " ", text)
    return text or "-"


# One look per kind: shape, fill and stroke. Tier-0 a hexagon (the
# border router), Tier-1 a rounded box, a segment a plain box, a VLAN
# segment amber, a folded "세그먼트 ×N" a dashed subroutine box. The named
# object gets a thick blue outline on top of its class.
_SHAPES = {"t0": ("{{", "}}"), "t1": ("(", ")"), "seg": ("[", "]"), "vlan": ("[", "]"),
           "fold": ("[[", "]]")}
_CLASSES = [
    "classDef t0 fill:#dbeafe,stroke:#1d4ed8,stroke-width:2px,color:#1e3a8a,font-weight:bold",
    "classDef t1 fill:#ccfbf1,stroke:#0f766e,stroke-width:2px,color:#134e4a",
    "classDef seg fill:#f8fafc,stroke:#94a3b8,color:#0f172a",
    "classDef vlan fill:#fef3c7,stroke:#d97706,color:#78350f",
    "classDef fold fill:#e2e8f0,stroke:#64748b,stroke-dasharray:4 2,color:#334155",
]
_MARK = "stroke:#2563eb,stroke-width:4px"
# Thick link from a Tier-0, plain to a segment, dotted to a folded group.
_LINKS = {"t0": "==>", "seg": "-->", "fold": "-.->"}
# Node numbers the user can point at ("2번 토폴로지"): circled up to 50.
# ①..⑳ only: the ㉑..㊿ block rendered as odd double-struck glyphs in the
# Playground's code font (2026-10-20), so 21 onwards is written "21.".
_CIRCLED = [chr(0x2460 + i) for i in range(20)]


CIRCLED_INDEX = {mark: i + 1 for i, mark in enumerate(_CIRCLED)}


def numbered(index: int, plain: bool = False) -> str:
    """"①" for 1 … "⑳" for 20, then "21." and on; `plain` writes "1."
    throughout (the text tree: the Playground's code font draws the
    circled digits too small to read, 2026-10-20)."""
    if plain or not 0 < index <= len(_CIRCLED):
        return f"{index}."
    return _CIRCLED[index - 1]


class Graph:
    """Nodes and edges of one chart, rendered as a mermaid flowchart."""

    def __init__(self) -> None:
        self._labels: List[str] = []
        self._kinds: List[str] = []
        self._edges: List[Tuple[int, int, str]] = []
        self._marked: List[int] = []
        self._numbers: List[int] = []          # the number shown per node

    def node(self, label: str, kind: str = "seg") -> int:
        """Add a node; its number is its position until renumber()."""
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

    def _roots(self, has_parent: set) -> Tuple[List[int], List[int]]:
        roots = [i for i in range(1, self.nodes + 1) if i not in has_parent and self._kinds[i - 1] in ("t0", "t1")]
        loose = [i for i in range(1, self.nodes + 1) if i not in has_parent and self._kinds[i - 1] not in ("t0", "t1")]
        return roots, loose

    def reading_order(self) -> List[int]:
        """Node ids in the order the tree reads them, top to bottom: a
        gateway, then its segments, then the next gateway -- so the numbers
        run down the picture instead of jumping."""
        children, has_parent = self._children()
        out: List[int] = []

        def walk(i: int) -> None:
            out.append(i)
            for k in children.get(i, []):
                walk(k)

        roots, loose = self._roots(has_parent)
        for r in roots:
            walk(r)
        out += loose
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
        link = _LINKS["fold"] if kind == "fold" else _LINKS["t0"] if self._kinds[parent - 1] == "t0" and kind == "t1" else _LINKS["seg"]
        self._edges.append((parent, child, link))

    def below(self, anchor: int, node: int) -> None:
        """An invisible link: keeps a segment with no gateway under the
        chart instead of beside the Tier-0 at the top."""
        self._edges.append((anchor, node, "~~~"))

    def mark(self, node: int) -> None:
        """Outline the node the user named."""
        self._marked.append(node)

    @property
    def nodes(self) -> int:
        return len(self._labels)

    def tree(self) -> str:
        """The same picture as box-drawing text, for a chat that shows a
        ```mermaid block as code (the PAIS Playground, 2026-10-20).

        Tier-0 at the root, Tier-1 below it, segments below that; a node
        with no parent (a VLAN segment without a gateway) lists at the end
        under "게이트웨이 없음". Numbers and labels are the chart's.
        """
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

        roots, loose = self._roots(has_parent)
        for r in roots:
            out.append(line(r))
            walk(r, "")
        if loose:
            out.append("게이트웨이 없음")
            for n, k in enumerate(loose):
                out.append(("└─ " if n == len(loose) - 1 else "├─ ") + line(k))
        return "\n".join(out)

    def mermaid(self, plain: bool = False) -> str:
        """The chart; `plain` leaves out the colours and shapes (a 4k
        profile may not have room for them)."""
        lines = ["flowchart TB"]
        for i, kind in enumerate(self._kinds, start=1):
            open_, close = ("[", "]") if plain else _SHAPES[kind]
            lines.append(f"n{i}{open_}{self.label(i)}{close}")
        lines += [f"n{a}{link if link == '~~~' or not plain else '-->'}n{b}" for a, b, link in self._edges]
        if not plain:
            lines += _CLASSES
            for kind in _SHAPES:
                members = [f"n{i}" for i, k in enumerate(self._kinds, start=1) if k == kind]
                if members:
                    lines.append(f"class {','.join(members)} {kind}")
        lines += [f"style n{i} {_MARK}" for i in self._marked]
        return "\n".join(lines)


def _segment_label(row: Row) -> str:
    name = str(row.get("name", ""))
    subnet = str(row.get("subnet", "") or "")
    detail = str(row.get("detail", "") or "")
    vlan = re.search(r"VLAN\s*(\d[\w,-]*)", detail, re.I)
    tail = subnet or (f"VLAN {vlan.group(1)}" if vlan else "")
    # "VLAN100 · VLAN 100" says it twice (QA #14 L3): the name carries it.
    if tail and re.sub(r"\s+", "", tail).lower() in re.sub(r"\s+", "", name).lower():
        tail = ""
    return f"{_SEGMENT_KIND}: {name} · {tail}" if tail else f"{_SEGMENT_KIND}: {name}"


def counts_line(rows: Sequence[Row]) -> str:
    """"Tier-0 1, Tier-1 2, 세그먼트 8(VLAN 1)" for the rows drawn."""
    t0 = sum(1 for r in rows if r.get("kind") == "Tier-0")
    t1 = sum(1 for r in rows if r.get("kind") == "Tier-1")
    segs = [r for r in rows if r.get("kind") == _SEGMENT_KIND]
    vlan = sum(1 for r in segs if "VLAN" in str(r.get("detail", "")))
    seg = f"{_SEGMENT_KIND} {len(segs)}" + (f"(VLAN {vlan})" if vlan else "")
    return f"Tier-0 {t0}, Tier-1 {t1}, {seg}"


def _is_vlan(row: Row) -> bool:
    return "VLAN" in str(row.get("detail", "") or "").upper()


def build(rows: Sequence[Row], keep: int, target: str = "") -> Tuple[Graph, int, List[Tuple[str, str]]]:
    """The chart for the rows, at most `keep` segments drawn per gateway.

    Args:
        rows: Gateways-and-segments rows (kind, name, connected_to, subnet,
            detail), in any order.
        keep: Segments drawn under each gateway before the rest fold into
            one "세그먼트 ×N" node. 0 draws no segment by name.
        target: The object the user named, outlined when drawn.

    Returns:
        The graph, how many segments were folded away, and the numbered
        objects in node order as (kind, name) -- "" for a folded group --
        so a follow-up "2번 토폴로지" can name what ② is.
    """
    g = Graph()
    ids: Dict[str, int] = {}
    legend: List[Tuple[str, str]] = []
    want = (target or "").strip().lower()
    gateways = [r for r in rows if r.get("kind") in ("Tier-0", "Tier-1")]
    # Tier-0 first so parents come before children in the picture.
    gateways.sort(key=lambda r: (0 if r.get("kind") == "Tier-0" else 1, str(r.get("name", "")).lower()))
    for r in gateways:
        name = str(r.get("name", ""))
        kind = "t0" if r.get("kind") == "Tier-0" else "t1"
        ids[name.lower()] = g.node(f"{r.get('kind')}: {name}", kind)
        legend.append((str(r.get("kind")), name))
        if want and name.lower() == want:
            g.mark(ids[name.lower()])
    for r in gateways:
        parent = str(r.get("connected_to", "") or "").lower()
        if parent in ids:
            g.edge(ids[parent], ids[str(r.get("name", "")).lower()])
    folded = 0
    by_gateway: Dict[str, List[Row]] = {}
    for r in rows:
        if r.get("kind") != _SEGMENT_KIND:
            continue
        by_gateway.setdefault(str(r.get("connected_to", "") or "").lower(), []).append(r)
    for parent, segs in by_gateway.items():
        segs = sorted(segs, key=lambda r: str(r.get("name", "")).lower())
        # The named segment is always drawn, first.
        if want:
            segs.sort(key=lambda r: 0 if str(r.get("name", "")).lower() == want else 1)
        shown, rest = segs[:keep], segs[keep:]
        anchor = next(iter(ids.values()), 0)           # the first gateway drawn
        for s in shown:
            node = g.node(_segment_label(s), "vlan" if _is_vlan(s) else "seg")
            legend.append((_SEGMENT_KIND, str(s.get("name", ""))))
            if parent in ids:
                g.edge(ids[parent], node)
            elif anchor:
                g.below(anchor, node)
            if want and str(s.get("name", "")).lower() == want:
                g.mark(node)
        if rest:
            folded += len(rest)
            label = f"{_SEGMENT_KIND} ×{len(rest)}" if parent in ids else f"게이트웨이 없는 {_SEGMENT_KIND} ×{len(rest)}"
            node = g.node(label, "fold")
            # The folded group remembers its gateway (as spelled), so
            # "9번 펼쳐줘" can list its segments; "" when it has none.
            legend.append(("fold", next((str(r.get("name", "")) for r in gateways
                                         if str(r.get("name", "")).lower() == parent), "")))
            if parent in ids:
                g.edge(ids[parent], node)
            elif anchor:
                g.below(anchor, node)
    # Numbers run down the picture (gateway, its segments, next gateway),
    # not in the order the nodes were made -- the tree is read top to bottom.
    legend = [legend[old - 1] for old in g.renumber()]
    return g, folded, legend


def _hint_line(legend: Sequence[Tuple[str, str]]) -> str:
    """The follow-up examples, with numbers that are ON this chart: the first
    Tier-1 (or Tier-0), the first segment, the first folded box."""
    first = {}
    for i, (kind, _) in enumerate(legend, start=1):
        first.setdefault(kind, i)
    examples = []
    gw = first.get("Tier-1") or first.get("Tier-0")
    if gw:
        examples.append(f"\"{gw}번 토폴로지\"")
    if _SEGMENT_KIND in first:
        examples += [f"\"{first[_SEGMENT_KIND]}번 정보\"",
                     f"\"{first[_SEGMENT_KIND]}번 세그먼트는 어느 게이트웨이에 붙어 있어?\""]
    if "fold" in first:
        examples.append(f"접힌 칸은 \"{first['fold']}번 펼쳐줘\"")
    return "그림의 번호로 이어 물을 수 있습니다: " + ", ".join(examples) if examples else ""


# 그림 제목은 Operations 선그래프와 같은 『 … 』 이고, 그림 아래 한 줄은 "※ 읽는 법: …" 이다(dev-A 2026-11-04). 그림 아래에 따로 있던 개수 줄은
# 제목으로, 번호 안내 줄은 읽는 법으로 들어간다. mermaid 는 머리말(frontmatter)의 title 로, 글 그림(text)은 첫 줄로 제목을 적는다.
# The title is the line charts' 『 … 』 and the line under the chart is "※ 읽는 법: …". The counts line that stood under the chart is in the
# title now, the numbering hint in the reading line. A mermaid chart takes it as frontmatter, a text tree as its first line.
TITLE_OPEN = "『 "
TITLE_CLOSE = " 』"
CAPTION_MARK = "※ "


def title_text(text: str) -> str:
    """A title safe inside the frontmatter's double quotes: no quote, no backslash, one line."""
    return re.sub(r"\s+", " ", str(text or "").replace('"', "'").replace("\\", " ")).strip()


# 159 11-09 (dev-A 스크린샷): 세그먼트 7개의 그림이 자연 폭 1,944px 로 그려져 대화창(770px)에 맞춰 줄면 글자가 6px 안팎이었다. 글자를 20px 로 키우고 칸 사이를
# 좁히고 칸 안 글을 130px 에서 줄바꿈하면 같은 그림이 1,128px(글자 13px 안팎)가 된다(vCenter 구성도의 _LOOK 과 같은 방식, #250). 머리말 config 를 모르는 mermaid 는 무시한다.
# The 7-segment chart was 1,944px wide, which the 770px chat window scaled to ~6px text. Bigger text, tighter gaps and boxes that wrap at 130px
# make it 1,128px (~13px text), the same trick as the vCenter chart's _LOOK. A mermaid that does not know the frontmatter config ignores it.
_LOOK = ("config:\n  themeVariables:\n    fontSize: 20px\n  flowchart:\n    rankSpacing: 20\n    nodeSpacing: 12\n    padding: 6\n"
         "    wrappingWidth: 130\n")


def titled(code: str, title: str, look: str = "") -> str:
    return f'---\ntitle: "{TITLE_OPEN}{title_text(title)}{TITLE_CLOSE}"\n{look}---\n{code}'


def text_titled(tree: str, title: str) -> str:
    return f"{TITLE_OPEN}{title_text(title)}{TITLE_CLOSE}\n\n{tree}"


def reading_line(hint: str, brief: bool = False) -> str:
    tail = "순입니다." if brief else "순이고 칸마다 번호가 있습니다."
    return f"{CAPTION_MARK}읽는 법: 위에서 아래로 Tier-0, Tier-1, 세그먼트 {tail}" + (f" {hint}" if hint else "")


def chart_result(rows: Sequence[Row], envelope: Dict[str, Any], fits: Callable[[Dict[str, Any]], bool],
                 table: str = "", target: str = "", mode: str = "mermaid") -> Optional[Dict[str, Any]]:
    """The topology answer that fits, or None when even the bare chart does not.

    Args:
        rows: The rows to draw (already narrowed to the named object's tree
            when one was named).
        envelope: The result keys to carry (ok, used, headline, next ...).
        fits: Says whether a candidate result is within the wire cap.
        table: The markdown table of the same rows; appended after the chart
            when there is room, dropped before the chart is folded further.
        target: The named object, outlined in the chart.
        mode: "mermaid" (a ```mermaid chart; the Open WebUI renders it) or
            "text" (the same tree in box-drawing characters inside a plain
            code block, for a chat that shows mermaid as source).

    Returns:
        `envelope` plus `reply` (the chart block, the counts line, a
        folding note when segments were folded, then the table when it
        fit) and `note`, or None.
    """
    counts = counts_line(rows)
    text = mode == "text"
    # Styled first; when even the barest styled chart is over the cap, the
    # same rounds again without colours and shapes (and without the hint).
    rounds = [(False, k, False) for k in _KEEP_ROUNDS] if text else \
        [(False, k, False) for k in _KEEP_ROUNDS] + [(True, k, False) for k in _KEEP_ROUNDS]
    # Last, the title without the counts and the reading line without its sentence (the small profiles' caps).
    rounds += [(True, k, True) for k in _KEEP_ROUNDS]
    for plain, keep, brief in rounds:
        g, folded, legend = build(rows, keep, target)
        title = "NSX 토폴로지" if brief else f"NSX 토폴로지 -- {counts}"
        reading = reading_line("" if plain else _hint_line(legend), brief)
        if text:
            parts = ["```text", text_titled(g.tree(), title), "```", reading]
        else:
            parts = ["```mermaid", titled(g.mermaid(plain=plain), title, "" if brief else _LOOK), "```", reading]
        for with_table in ((True, False) if table else (False,)):
            fold_note = []
            if folded:
                fold_note = ["", f"세그먼트는 게이트웨이마다 {keep}개까지 그리고 나머지 {folded}개는 "
                                 f"'{_SEGMENT_KIND} ×N' 한 칸으로 접었습니다. 접힌 세그먼트는 그 칸의 번호로 \"N번 펼쳐줘\", 전체는 "
                                 + ("아래 표에." if with_table else "'게이트웨이와 세그먼트 목록 보여줘' 로.")]
            reply = "\n".join(parts + fold_note + (["", table] if with_table else []))
            out = dict(envelope)
            out["reply"] = reply
            out["data"] = []
            out["_legend"] = legend
            out["note"] = ("Output `reply` exactly as given -- the " + ("```text" if text else "```mermaid")
                           + " block with its fences and every line, the ※ 읽는 법 line under it"
                           + (", the table" if with_table else "")
                           + " -- then the `next` lines. Add no sentence of your own.")
            if fits({k: v for k, v in out.items() if k != "_legend"}):
                return out
    return None
