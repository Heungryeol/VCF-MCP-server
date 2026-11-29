"""Operations' part of a VCF infrastructure's answer: its fleet picture on top, what is not GREEN at the end.

The admin (11-17, 14:10): the infrastructure answer for a VCF instance ("<이름> 인프라 현황 보여줘", five tables) had
no picture, while "VCF 인프라 현황" (Operations' fleet answer) had the picture, the line that says what needs
action ("상태 주의(not GREEN): …") and the follow-ups about it, and no table. Both are now one answer: Operations'
picture exactly as Operations drew it, the five tables as they were, Operations' status line, Operations' chips.
And (14:16) table ⑤ also says what Operations holds against the objects of that picture: its ACTIVE alerts by object.

Everything here is read from two answers of the mounted ops_query, asked through the hand-over's call like every
other merge (no product code runs here, rule 1):
- "VCF 인프라 현황 보여줘" (infra.VCF_CHIP, the sentence the user's own question is): the fenced mermaid block with
  the reading line under it, the paragraph after the scope bullets (the status line), and `next`;
- "진행 중 알림 대상별로 보여줘" (issues.OPS_BY_OBJECT_REQUEST, read by issues.read_ops_objects): one row per object
  with its ACTIVE count and its most frequent alert. That answer carries no severity and no object kind, so
  neither is shown: a kind is said only where the fleet answer itself names that very object with one.

Whether Operations' fleet is this infrastructure is not taken from a naming rule: the SDDC Manager or one of the
vCenters, as configured, must stand in the fleet answer. When it does not -- or Operations is not mounted, fails, is
slow, or drew no picture -- there is no picture from here, no status line and no alert row: infra.py falls back to
the vCenter's own topology (infratopo) and says why in one line. Nothing is ever said to be fine because it was not
read (rule 4).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, List, Optional, Tuple

from . import issues
from .incident import FAILED, SLOW, Asker
from .vmtopo import wire_len

REQUEST = "VCF 인프라 현황 보여줘"
ALERTS_REQUEST = issues.OPS_BY_OBJECT_REQUEST
# The sentence Operations draws its fleet picture alone for, at its whole cap: the chip left when the picture does
# not fit this answer's.
DRAW_CHIP = "VCF 플릿 구성도 그려줘"
SHAPE = "VCF 플릿 구성도(Operations 가 그린 그림 그대로)"
# Operations' chips first, then the answer's own; this many in all.
MAX_CHIPS = 6
# Objects with alerts shown in ⑤, fullest first; past the last, their count alone.
ALERT_KEEPS = (None, 8, 5, 3, 0)
# Then the objects named in one line with their counts.
LISTED_KEEPS = (None, 5, 3)
LISTED = "listed"
# The narrow table (no kind column): (objects shown, the alert name's length), fullest first. Its last shape is what
# keeps the alerts a table at the default cap, and is the one Operations' chips past CHIPS_KEPT give way to.
NARROW = ((5, 40), (3, 40), (3, 28), (3, 20))
# Operations' chips kept while the alerts are still said object by object; under it the line gives way first.
CHIPS_KEPT = 3
# Fleet.state when Operations drew a picture and none of the infrastructure's configured names stands in it.
NOT_COVERED = "not covered"
# Fleet.state when Operations answered and its answer holds no picture.
NO_CHART = "no chart"



def enabled() -> bool:
    """BRCM_INFRA_FLEET=off leaves a VCF infrastructure's answer and "VCF 인프라 현황" as they were before 11-17 (five
    tables with no picture; Operations' fleet answer) while a legacy vCenter keeps its topology -- the switch for a
    site whose Operations is not the fleet's. BRCM_INFRA_TOPOLOGY=off switches both off (infra.has_fleet)."""
    return os.getenv("BRCM_INFRA_FLEET", "on").strip().lower() not in ("off", "0", "false", "no")


_CHART = re.compile(r"```mermaid\n.*?\n```(?:\n[^\n]+)*", re.S)
_SCOPE = "구성 범위(scope)"
_HOSTLIKE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]*")
_SHOWN = re.compile(r"([\d,]+)개 중\s*([\d,]+)개 표시")
_TOTAL = re.compile(r"알람\s*([\d,]+)건\(진행 중\s*([\d,]+)건")


@dataclass
class Alerts:
    """Operations' ACTIVE alerts by object. `error` set: not read, and nothing is said of any object."""
    rows: List[Tuple[str, int, str]] = field(default_factory=list)   # (object, active alerts, its most frequent alert)
    active: Optional[int] = None    # every ACTIVE alert, as the answer's first line counts them
    objects: Optional[int] = None   # how many objects the answer counted when its table was cut short
    error: str = ""

    @property
    def cut(self) -> bool:
        return self.objects is not None and self.objects > len(self.rows)


@dataclass
class Fleet:
    chart: str = ""          # the fenced block and the line(s) right under it, as Operations wrote them
    status: str = ""         # the paragraph that says what is not GREEN, as Operations wrote it
    chips: List[str] = field(default_factory=list)
    why: str = ""            # why there is no picture of this infrastructure from Operations
    state: str = "ok"        # for used.fleet: ok, timeout, failed, error, no chart, not covered, not mounted
    alerts: Alerts = field(default_factory=lambda: Alerts(error="묻지 않음"))
    text: str = ""           # the whole fleet answer: where an object's kind is looked up
    source: str = ""         # the Operations host as configured: whose objects the alerts and the status are of
    outside: List[str] = field(default_factory=list)   # the infrastructures of a list that are not in this picture

    @property
    def drawn(self) -> bool:
        return bool(self.chart)


def _short(host: str) -> str:
    host = (host or "").strip().lower().rstrip(".")
    return host if re.fullmatch(r"[\d.]+", host) else host.split(".")[0]


def covers(reply: str, hosts: List[str]) -> bool:
    """Whether any of `hosts` (the SDDC Manager and the vCenters as configured) stands in Operations' fleet answer:
    the same name, or -- for a host configured by its short name -- a full name of that short name. A short word of
    the answer never stands for a full name ("SDDC" of "SDDC Manager: …" is not sddc.other.lab), and an address is
    itself only."""
    wanted = [h.strip().lower().rstrip(".") for h in hosts if h and h.strip()]
    for token in {t.lower().rstrip(".-") for t in _HOSTLIKE.findall(reply or "")}:
        for host in wanted:
            if token == host:
                return True
            numeric = re.fullmatch(r"[\d.]+", token) or re.fullmatch(r"[\d.]+", host)
            if "." not in host and "." in token and not numeric and len(host) >= 3 and _short(token) == host:
                return True
    return False


def parse(payload: Any, hosts: Optional[List[str]]) -> Fleet:
    """The picture, the status line and the chips of Operations' fleet answer, when it is one and it is of `hosts`
    (None: the infrastructure is this Operations' by definition, and no name is looked for)."""
    if not isinstance(payload, dict):
        return Fleet(why="Operations 조회 실패", state="failed")
    reply = str(payload.get("reply") or "")
    if payload.get("error") or not payload.get("ok") or not reply:
        code = str(payload.get("error") or "no answer")[:40]
        return Fleet(why=f"Operations 가 답하지 못함({code})", state="error")
    m = _CHART.search(reply)
    if not m:
        return Fleet(why="Operations 답에 플릿 구성도가 없음", state=NO_CHART)
    if hosts is not None and not covers(reply, hosts):
        # Another fleet's picture over this infrastructure's tables would be another environment's answer under
        # this one's name (as "ks-vcs7 vSAN 상태" was VCF 9's, 159 11-17).
        return Fleet(why="Operations 의 플릿 구성도에 이 인프라의 SDDC Manager·vCenter 가 보이지 않음", state=NOT_COVERED)
    # The paragraphs after the picture: the scope bullets (not asked for here), then the status line, then the
    # version table. The status line is taken by its place, not by its words -- it may start with what was not
    # collected (GREY) rather than with what is not GREEN.
    after = [p for p in reply[m.end():].split("\n\n") if p.strip()]
    status = next((p.strip() for p in after if not p.lstrip().startswith(_SCOPE)), "")
    if status.startswith(("|", "**")):
        status = ""
    chips = [c for c in payload.get("next") or [] if isinstance(c, str) and c.strip()]
    return Fleet(chart=m.group(0), status=status, chips=chips, text=reply)


def read_alerts(payload: Any) -> Alerts:
    """Operations' by-object answer through the reader the issues summary uses for it (issues.read_ops_objects)."""
    got = issues.read_ops_objects(payload if isinstance(payload, dict) else None)
    if "error" in got:
        return Alerts(error=str(got["error"]))
    head = str(payload.get("reply") or "").split("\n", 1)[0]
    rows = [(r["object"], r["active"], r.get("top") or "") for r in got["rows"] if r["active"] > 0]
    out = Alerts(rows=rows)
    m = _TOTAL.search(head)
    if m:
        out.active = int(m.group(2).replace(",", ""))
    m = _SHOWN.search(head)
    if m:
        # Operations cut its table at its own cap: the objects past the cut were not read here.
        out.objects = int(m.group(1).replace(",", ""))
    return out


async def read(call, hosts: Optional[List[str]], timeout: float, budget: float) -> Fleet:
    """Both answers, each within `timeout` and what is left of `budget`. Never raises.

    One after the other, the alerts first: Operations keeps the rows a cut table left out for "나머지 보여줘"
    (product_mcp.paging, one memory for every chat), and its answer to any other question clears that. Asked last,
    the fleet answer leaves Operations with nothing to continue -- asked first, the next "나머지 보여줘" would have
    been the second page of an alert table the user never saw (the kind of leftover R669-1 was)."""
    ask = Asker(call, timeout, budget)
    alerts, why_a = await ask("alerts", "ops_query", {"request": ALERTS_REQUEST})
    fleet, why_f = await ask("fleet", "ops_query", {"request": REQUEST})
    if why_f:
        out = (Fleet(why="Operations 가 제때 답하지 않음", state="timeout") if why_f == SLOW
               else Fleet(why="Operations 조회 실패", state="failed"))
    else:
        out = parse(fleet, hosts)
    if not out.drawn:
        # Alerts of a fleet that was not shown to be this infrastructure's are not this infrastructure's either.
        return out
    out.alerts = Alerts(error="시간 초과" if why_a == SLOW else FAILED) if why_a else read_alerts(alerts)
    return out


def kind_of(fleet: Fleet, name: str) -> str:
    """The kind Operations' own fleet answer gives the object of exactly this name, "" when it names no such object:
    the word in front of it in the status line ("NSX 관리 노드 <이름> -- YELLOW") or the label of its box in the
    picture ("vCenter: <이름>"). Never from the alert's words or the look of the name."""
    m = re.search(rf"(?:[:;]\s)([^;:\n]+?)\s{re.escape(name)}\s--\s", fleet.status)
    if m:
        return m.group(1).strip()
    m = re.search(rf"\[([^\[\]:\n]+):\s{re.escape(name)}(?:\s·[^\]\n]*)?\]", fleet.chart)
    return m.group(1).strip() if m else ""


# The most frequent alert's name in a cell: Operations' names run past a hundred characters, and three of them were
# a fifth of the answer. Cut names end in "…".
TOP_CHARS = 60


def _cell(text: str, most: int = 0) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).replace("|", "/").strip() or "-"
    return text[:most - 1].rstrip() + "…" if most and len(text) > most else text


def alert_blocks(fleet: Fleet) -> List[Tuple[str, str]]:
    """[(what stands under ⑤'s vCenter table, what used.ops_alerts says)], fullest first; [] when Operations'
    picture is not in the answer. vCenter's triggered alarms and Operations' alerts are two counts of two systems:
    a table of its own, named by its source, never added to the rows above it.

    The shapes: the table with every object and its kind; that table for fewer objects; the narrow table (object,
    count, most frequent alert -- what the admin asked ⑤ to carry, at a price the 2800 answer can pay: on 159 the
    answer stood at the cap with 32 alerts over 24 objects and said them in one line, lab716); one line that names
    the objects with their counts; the count alone. The objects left out of any of them are one line, never dropped.

    What is said of the other objects is said of what this Operations collects, and only when its table was whole:
    "the objects not in the table" was read as the vCenter table right above when the alerts were a line, and as
    every infrastructure's objects under a list of two instances (R716-3). A read that failed or a table Operations
    cut short says 확인 못 함 and why."""
    if not fleet.drawn:
        return []
    a = fleet.alerts
    src = "Operations 진행 중 알림"
    apart = "vCenter 알람과 별개 집계 — 합산하지 않음"
    if a.error:
        return [(f"{src}({apart}): 확인 못 함 — {a.error}.", "unread")]
    total = f" {a.active}건" if a.active is not None else ""
    if not a.rows and not a.cut:
        return [(f"{src}({apart}): 0건.", "0")]
    rows = sorted(a.rows, key=lambda r: -r[1])
    scope = f"Operations({fleet.source}) 가 수집하는 대상 기준" if fleet.source else "Operations 가 수집하는 대상 기준"

    def rest(shown: int, bare: bool = False) -> str:
        if a.cut:
            return f"받지 못한 대상은 확인 못 함(Operations 가 대상 {a.objects}개 중 {len(rows)}개만 돌려줌)."
        of = "" if bare else f" — {scope}"
        if shown == len(rows):
            return f"그 밖의 대상은 진행 중 알림 없음{of}."
        # The objects folded into "그 밖 대상 N개" do have alerts: "the others have none" starts after them.
        return f"이 {len(rows)}개 밖의 대상은 알림 없음{of}."

    def folded(shown: int) -> str:
        return f"{_left(rows[shown:])}. " if shown < len(rows) else ""

    out = []
    for keep in ALERT_KEEPS[:-1]:
        shown = rows if keep is None else rows[:keep]
        if keep is not None and keep >= len(rows):
            continue
        lines = [f"{src}{total}({apart}) — 대상별, 심각도는 이 집계에 없음.",
                 "| 대상 | 종류 | 진행 중 | 대표 알림 |", "|---|---|---|---|"]
        lines += [f"| {_cell(name)} | {_cell(kind_of(fleet, name))} | {n} | {_cell(top, TOP_CHARS)} |"
                  for name, n, top in shown]
        # A blank line first: a line right under a table is one more row of it in GFM (#726 review, out of scope then).
        lines.append("")
        lines.append((f"답 상한 때문에 알림이 많은 대상 {len(shown)}개만 표시 — " if len(shown) < len(rows) else "")
                     + folded(len(shown)) + rest(len(shown)))
        out.append(("\n".join(lines), "ok" if keep is None and not a.cut else "cut"))
    for keep, most in NARROW:
        shown = rows[:keep]
        # Every word here is one the table cannot have: this shape is what has to fit beside the picture at 2800.
        # The source stands once, in the first line, and the last line is about the other objects only.
        whose = f"{fleet.source} 수집 대상, " if fleet.source else ""
        lines = [f"{src}{total}({whose}vCenter 알람과 합산하지 않음):", "| 대상 | 건수 | 대표 알림 |", "|---|---|---|"]
        lines += [f"| {_cell(name)} | {n} | {_cell(top, most)} |" for name, n, top in shown]
        lines.append("")                                      # as under the wide table: the sentence is not a row of it
        lines.append(folded(len(shown)) + rest(len(shown), bare=bool(whose)))
        out.append(("\n".join(lines), "cut" if a.cut or len(shown) < len(rows) else "ok"))
    # Then one line: each object with its count (the alerts' names are what is given up), then fewer objects.
    for keep in LISTED_KEEPS:
        if keep is not None and keep >= len(rows):
            continue
        shown = rows if keep is None else rows[:keep]
        # One object a line, a blank line before the closing sentence (R726b-1: a line right under a list item is that item's
        # next line in Markdown, so "- 외 2개" and "수집 안 됨 …" read as one item). The cap is the indented JSON's size, where a
        # line break is two characters ("\\n"): "\n- " is four against " · "'s three, so the line gives back what that costs -- it
        # says "합산하지 않음" as the narrow table does, without "별개 집계 —" (8 characters, R726-1) -- and the blank line costs
        # two. Each line is followed by the sentence main sends, a step of the ladder before an object is given up (R726b-2:
        # with seven or eight objects the lines are longer than the sentence, and main named all of them at a cap the lines
        # miss by a few characters).
        said = "\n".join(f"- {_cell(name)} {n}건" for name, n, _ in shown)
        more = f"\n- {_left(rows[len(shown):])}" if len(shown) < len(rows) else ""
        out.append((f"{src}{total}(vCenter 알람과 합산하지 않음), 대상별:\n{said}{more}\n\n{rest(len(shown))}", LISTED))
        said = " · ".join(f"{_cell(name)} {n}건" for name, n, _ in shown)
        more = f" · {_left(rows[len(shown):])}" if len(shown) < len(rows) else ""
        out.append((f"{src}{total}({apart}), 대상별: {said}{more}. {rest(len(shown))}", LISTED))
    top = rows[0]
    out.append((f"{src}({apart}):{total}, 대상 {a.objects if a.cut else len(rows)}개 — 가장 많은 대상 "
                f"{_cell(top[0])} {top[1]}건." + (" 일부만 받아 나머지 대상은 확인 못 함." if a.cut else ""), "counted"))
    return out


def _left(rows: List[Tuple[str, int, str]]) -> str:
    return f"그 밖 대상 {len(rows)}개 {sum(n for _, n, _ in rows)}건"


_STATUS = re.compile(r"^(상태 주의\(not GREEN\)): (.+?)\.((?: 읽은 객체 중 GREEN [\d,]+개\.)?(?: .+)?)$", re.S)
_ITEM = re.compile(r"^(.+?) -- (RED|ORANGE|YELLOW)$")
_MORE = re.compile(r"^(.*?) 외 ([\d,]+)개$")


def readable_status(status: str) -> str:
    """Operations' status paragraph, one object a line, in the order Operations gave (worst colour first):

        상태 주의(not GREEN)
        - RED: vSAN 클러스터 vSAN Cluster (ks-mgmt-cl01)
        - ORANGE: vCenter ks-vcs9-mgmt.rainbow.lab

        읽은 객체 중 GREEN 25개. 수집 안 됨(GREY, 판단 불가) 1개: esx11-datastore1.

    The blank line keeps the closing sentence out of the last list item in Markdown (R726b-1). The words are Operations' own, in
    another order (the colour first); nothing is added, dropped or recounted -- an object Operations folded into "외 N개" stays that
    count ("- 외 N개", three characters more than the sentence's). In the indented JSON the cap measures (a line break is two
    characters there) the lines are the paragraph's length plus the blank line's two: the head has no colon and the colour takes
    ": " where it would be " · ", and no count is said (R726-1). A paragraph that is not
    exactly this shape (nothing is not GREEN, a read that failed, another wording) is returned as it came: this reads
    the line, it never guesses."""
    m = _STATUS.match((status or "").strip())
    if not m:
        return status
    items = m.group(2).split("; ")
    more = ""
    last = _MORE.match(items[-1])
    if last:
        items[-1], more = last.group(1), last.group(2)
    lines = []
    for item in items:
        got = _ITEM.match(item.strip())
        if not got or "\n" in item:
            return status
        lines.append(f"- {got.group(2)}: {got.group(1)}")
    if more:
        lines.append(f"- 외 {more}개")
    return f"{m.group(1)}\n" + "\n".join(lines) + (f"\n\n{m.group(3).strip()}" if m.group(3).strip() else "")


STATUS_HEAD = "상태 주의(not GREEN): "


def status_lines_in(payload: Any, limit: int) -> Optional[dict]:
    """Operations' own answer with its status paragraph laid out as readable_status does, or None to leave it.

    "VMware 인프라 상태 요약" and the other questions Operations answers alone reach the user as Operations wrote them: one
    paragraph, the objects joined by "; " (159, 11-18, seven objects and a closing count in four lines of chat). The overview
    of this module's infra.py reads the same paragraph one object a line; this gives the sentences that never pass through it
    the same lines. Only a paragraph that starts with the words and has the shape readable_status reads is changed; it never
    guesses. It also never costs the answer: when the lines would take the answer past `limit` (the product's cap, in the
    indented JSON the cap measures) while the sentence stayed under it, the answer stays as it came."""
    if not enabled() or not isinstance(payload, dict):
        return None
    reply = payload.get("reply")
    if not isinstance(reply, str) or STATUS_HEAD not in reply:
        return None
    paragraphs = reply.split("\n\n")
    laid = [readable_status(p) if p.startswith(STATUS_HEAD) else _status_items(p) for p in paragraphs]
    if laid == paragraphs:
        return None
    out = dict(payload, reply="\n\n".join(laid))
    return out if wire_len(out) <= max(limit, wire_len(payload)) else None


def _status_items(paragraph: str) -> str:
    """A list whose item is the status sentence -- the relation answer's "- 상태 주의(not GREEN): A -- RED; B -- YELLOW. 읽은 객체 중 GREEN
    n개." (#733 review 3: a list item, so the paragraph rule above never saw it) -- with that item as a sub-list, one object a line, and the
    closing sentence as the next item of the same list:

        - 상태 주의(not GREEN)
          - RED: 호스트 esx11.rainbow.lab
          - YELLOW: vCenter ks-vcs9-mgmt.rainbow.lab
        - 읽은 객체 중 GREEN 25개.

    The same words as readable_status reads them; an item it does not read stays as it came."""
    lines = paragraph.split("\n")
    out, changed = [], False
    for line in lines:
        if not line.startswith("- " + STATUS_HEAD):
            out.append(line)
            continue
        laid = readable_status(line[2:])
        if laid == line[2:]:
            out.append(line)
            continue
        head, _, closing = laid.partition("\n\n")
        first, *items = head.split("\n")
        out.append(f"- {first}")
        out += [f"  {item}" for item in items]
        if closing.strip():
            out.append(f"- {closing.strip()}")
        changed = True
    return "\n".join(out) if changed else paragraph
