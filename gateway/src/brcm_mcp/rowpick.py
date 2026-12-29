"""A row of the last answer's table said by its number: "1번 VM 상세 보여줘", "맨 위 VM 스냅샷" (159 12-24).

After Operations' "메모리를 가장 많이 쓰는 VM 5개" the next sentence was asked of vCenter as the name "1번 VM": "'1번 VM' 이라는 이름의 객체가 없습니다".
After a list of vCenter's own it was no better -- the list came again, with no word on the number. No product sees another one's answer,
so the gateway keeps the names of the last named table the user got (Turn.rows) and asks the sentence again with the name in the number's
place: what follows is the answer the name gets, from the tool the model chose -- from vCenter for the questions of `_ASKED_OF`,
and for what a VM, a host … is made of (`_DETAILS`) where the model sent that to Operations.

- **A named table only** (`read`): one table, its first column a name's (after a rank column). An alert list, an "항목 | 값" profile, two tables
  or a merged answer keep nothing, and the sentence goes on as it was.
- **The whole sentence is an allow-list** (docs/KOREAN-PHRASING-CHECKLIST.md): the number, the thing, and what is asked of it. "1번 VM 말고",
  "1번 VM 이랑 2번 VM", "1번 더 보여줘", "1번 알림" are not read. What else is asked of one kind ("2번 호스트 시리얼 번호") is `_ASKED_OF`: each question
  has one form and one tool it is sent in, whatever words it came in, and with no such row the sentence goes on as it was.
- What is not known is said: no table before, a number past its rows, "1번 호스트" of a table of VMs. A picture's numbers are vCenter's own
  ("3번 구성도"): after one, with no table since, the sentence is vCenter's.
- An object really called "1번 VM" goes first (the hand-over asks vCenter, by its VM probe).

BRCM_ROW_PICK=off: nothing is kept, so every sentence is answered as before.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Tuple

from . import askback, infraline
from .vmtopo import wire_len

SOURCE = "gateway-row-pick"


def enabled() -> bool:
    return os.getenv("BRCM_ROW_PICK", "on").strip().lower() not in ("off", "0", "false", "no")


class Rows:
    """A named table the user got: the names in its order, the number of its first row, what they are ("" not known) and, for a registered copy's answer, whose.

    The one that `Turn.rows` holds is the table in front, whose rows a number with no kind ("2번 상세") is of. A list that was a row's own answer (the VMs under
    "1번 데이터스토어 상세") is its `inner`; the table it was itself opened from is `under` it ("클러스터 목록", then "2번 클러스터 호스트 목록"). A number with a kind
    is of the nearest of them that is of that kind (`nearest`). Lists of other kinds that the same row gave stay under the newest of them. So do the lists of other
    kinds that were asked for before this one ("호스트 목록", then "VM 목록"), each marked `before`."""
    __slots__ = ("names", "first", "kind", "target", "at", "inner", "under", "given", "opened", "before", "chips")

    def __init__(self, names: List[str], first: int, kind: str, target: str) -> None:
        self.names, self.first, self.kind, self.target, self.at = names, first, kind, target, time.monotonic()
        self.inner: Optional["Rows"] = None
        self.under: Optional["Rows"] = None
        self.given: Optional["Rows"] = None                  # the list the last answer gave: this one or `inner`
        self.opened: Optional[Tuple["Rows", str]] = None     # the table and the name of the row that gave this list
        self.chips: List[str] = []                           # what Operations offered to ask under it (`its_own_chip`)
        self.before = False                                  # asked for before the table in front, which was not opened from it


def _all(rows: Optional[Rows]) -> List[Rows]:
    """The table in front, the lists opened from it, then what they were opened from, the nearest first."""
    out: List[Rows] = []
    while rows is not None:
        out.append(rows)
        inner = rows.inner if len(out) == 1 else None
        while inner is not None:
            out.append(inner)
            inner = inner.under
        rows = rows.under
    return out


def nearest(rows: Optional[Rows], kind: str) -> Optional[Rows]:
    return next((t for t in _all(rows) if t.kind == kind), None)


def _without(rows: Optional[Rows], kind: str) -> Optional[Rows]:
    """The tables without those of `kind`: a list of them was asked for and had none, so "1번 VM" is not of the list before it."""
    if rows is None:
        return None
    under = _without(rows.under, kind)
    if rows.kind == kind:
        return under
    rows.under = under
    rows.inner = _without(rows.inner, kind)
    return rows


def _over(rows: Optional[Rows], seen: Optional[Rows]) -> Optional[Rows]:
    """`seen` in front of the lists of other kinds the user asked for before it: "3번 호스트 상세" after "호스트 목록" and "VM 목록" was refused (T-05 of #1195). Not under a
    table of an unknown kind, which may be of that very kind, nor across two vCenters: the number would be of a list of the other one."""
    if seen is None or not seen.kind or rows is None:
        return seen
    lists, last = [t for t in _all(rows) if t.kind and t.kind != seen.kind and t.target == seen.target], seen
    kinds = {seen.kind}
    for t in lists:
        if t.kind in kinds:
            continue
        kinds.add(t.kind)
        t.inner, t.under, t.before, t.opened, last.under = None, None, True, None, t
        last = t
    return seen


# ------------------------------------------------------------------ the table
_KINDS = {"vm": "VM", "host": "호스트", "datastore": "데이터스토어", "cluster": "클러스터", "network": "네트워크"}
_HEAD = {"name": "", "이름": "", "vm": "vm", "vm 이름": "vm", "vm명": "vm", "가상 머신": "vm", "가상머신": "vm", "host": "host", "호스트": "host",
         "호스트 이름": "host", "호스트명": "host", "datastore": "datastore", "데이터스토어": "datastore", "cluster": "cluster", "클러스터": "cluster",
         "network": "network", "네트워크": "network"}
_RANK_HEAD = {"#", "순위", "번호", "no", "no.", "rank", "순번"}
_USED_KIND = {"virtualmachine": "vm", "hostsystem": "host", "datastore": "datastore", "clustercomputeresource": "cluster"}
_FIRST_LINE_KIND = re.compile(r"^\W*(?:전체\s*\d+\s*대\s*중\s*|템플릿 제외 )?(VM|호스트|데이터스토어|클러스터)(?![가-힣a-z])", re.I)
# In front of it, which infrastructure answered (infraline.py); and "ks-mgmt-cl01 클러스터의 VM 133대 — …", whose rows are the VMs.
_FROM = re.compile(r"^\*\*[^*\n]{1,120}\*\*(?:\([^()\n]{0,160}\))? 에서 조회한 결과입니다\. ")
_VMS_OF_A_PLACE = re.compile(r"^\S{1,120}(?: (?:클러스터|호스트|데이터스토어|네트워크|폴더|리소스 풀|데이터센터))? ?의 (?:템플릿 제외 )?(VM) \d+대(?:, 템플릿 \d+개)? [—-]", re.I)
# vCenter's column names as the user sees them with VC_TABLE_LABELS=ko (tabledeco.LABELS): 159 has it on, and no list but the plain one was
# known to be of VMs there.
_COLUMN_OF = {"전원": "power_state", "연결 상태": "connection_state", "가상 스위치": "vswitch", "스위치": "switch", "호스트": "host"}
# Rows that are no object: a sum under the list, or what stands where a name would ("(할당 없음)" of the vGPU table).
_FOOT = re.compile(r"(?:외|그\s*외|나머지)\s*\d+\s*(?:대|개|건)?|(?:합계|총계|소계|평균|총합|total|sum)(?:\s.*)?|(?:…|\.\.\.).*", re.I)
_NO_NAME = re.compile(r"\(.*\)|[-—–]+|없음|미지정|n/?a|none|unknown", re.I)
_PAGE = re.compile(r"(\d+)\s*(?:~\s*\d+)?\s*번째")


def _cells(line: str) -> List[str]:
    line = re.sub(r"^\s*\||(?<!\\)\|\s*$", "", line.strip())
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line)]


def _is_rule(line: str) -> bool:
    """The line under a table's head. Cell by cell: one pattern for the line tried every way to share out its dashes (17 seconds for 38 of
    them), and this runs on every answer."""
    return "-" in line and all(re.fullmatch(r":?-+:?", c) for c in _cells(line))


def _tables(text: str) -> List[Tuple[List[str], List[List[str]]]]:
    """Every markdown table in `text` as (head cells, rows)."""
    lines, out, i = text.splitlines(), [], 0
    while i + 1 < len(lines):
        if lines[i].lstrip().startswith("|") and _is_rule(lines[i + 1]):
            head, rows, i = _cells(lines[i]), [], i + 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(_cells(lines[i]))
                i += 1
            out.append((head, rows))
        else:
            i += 1
    return out


def _table_of(payload: Dict[str, Any]) -> Optional[Tuple[List[str], List[List[str]]]]:
    """The one table of an answer, whatever form it was laid out in; None for none, and for more than one."""
    data = payload.get("data")
    if isinstance(data, dict) and isinstance(data.get("columns"), list) and isinstance(data.get("rows"), list):
        return [str(c) for c in data["columns"]], [[str(c) for c in r] for r in data["rows"] if isinstance(r, list)]
    if isinstance(data, list) and data and all(isinstance(r, dict) for r in data):
        head = [str(k) for k in data[0]]
        return head, [[str(r.get(k, "")) for k in head] for r in data]
    texts = [data.get("table") if isinstance(data, dict) else None, payload.get("table"), payload.get("reply"), payload.get("suggested_reply")]
    for text in texts:
        found = _tables(text) if isinstance(text, str) else []
        if found:
            return found[0] if len(found) == 1 else None
    return None


def _kind_by_columns(heads: List[str]) -> str:
    """What a "name" column names, by the columns only such a table has: vCenter's sweeps of VMs say it nowhere else ("VM IP 목록")."""
    have = {_COLUMN_OF.get(h, h) for h in heads}
    if "connection_state" in have or {"vswitch", "switch", "vlan"} & have:
        return "host" if "connection_state" in have and "host" not in have else ""
    return "vm" if "power_state" in have else ""


def read(payload: Any) -> Optional[Rows]:
    """The names of the answer's table, or None when it is no table of named things."""
    if not isinstance(payload, dict) or payload.get("error") or payload.get("redirect") or payload.get("source") == "kb":
        return None
    used = payload.get("used") if isinstance(payload.get("used"), dict) else {}
    if str(used.get("source") or "").startswith("gateway-") or used.get("source") == "knowledge-base":
        return None                                   # a merged answer: its numbers are its own sections'
    table = _table_of(payload)
    if table is None or not table[1]:
        return None
    heads = [re.sub(r"\s*\(.*?\)\s*$", "", h.strip("* ")).strip().lower() for h in table[0]]
    at = 1 if len(heads) > 1 and heads[0] in _RANK_HEAD else 0
    if heads[at] not in _HEAD:
        return None
    rows = [r for r in table[1] if len(r) > at]
    names = [re.sub(r"^[*`]+|[*`]+$", "", r[at]).strip() if len(r) <= len(heads) else "|" for r in rows]      # more cells: a bare pipe in one
    while names and _FOOT.fullmatch(names[-1]):
        names.pop()
    # Kept as places without a name: the rows after them keep their numbers. A name with a pipe is cut or escaped by one layout or another.
    names = ["" if _NO_NAME.fullmatch(n) or "|" in n else n for n in names]
    if not any(names):
        return None
    line = next((str(payload[k]) for k in ("headline", "reply", "suggested_reply") if isinstance(payload.get(k), str)), "").splitlines()[:1]
    first_line = _FROM.sub("", line[0], count=1) if line else ""
    op = str(used.get("op_id") or "")
    said = _FIRST_LINE_KIND.match(first_line) or _VMS_OF_A_PLACE.match(first_line)
    kind = (_HEAD[heads[at]] or _kind_by_columns(heads) or _USED_KIND.get(str(used.get("resourceKind") or "").lower(), "")
            or next((k for k in _KINDS if op.startswith(f"get_api_vcenter_{k}")), "")
            or (next(k for k, v in _KINDS.items() if v.lower() == said.group(1).lower()) if said else ""))
    page = _PAGE.search(first_line)
    rank = re.match(r"\d+", rows[0][0].strip("* ")) if at else None        # the numbers the user sees are the column's
    return Rows(names, int(rank.group()) if rank else int(page.group(1)) if page else 1, kind, str(payload.get("target") or ""))


def _texts(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for v in value.values() if isinstance(value, dict) else value:
            yield from _texts(v)


_NUMBER = re.compile(r"[(\[{][(\[{]?\s*\"?[\u2460-\u2473\u3251-\u325f\u32b1-\u32bf]")


def _numbered(text: str) -> bool:
    for block in text.split("```")[1::2]:
        lines = block.splitlines()
        if not lines or lines[0].strip() != "mermaid":
            continue
        at = next((i for i, x in enumerate(lines) if re.match(r"\s*(?:flowchart|graph)\b(?!:)", x)), None)
        if at is not None and any(_NUMBER.search(x) for x in lines[at + 1:]):
            return True
    return False


def drew(payload: Any) -> bool:
    """Whether the answer is a picture whose boxes carry numbers ("③ 호스트: esx08"), its title and settings in front of the chart or not. One
    VM's own picture, the switches', Operations' pies and time lines have none."""
    return isinstance(payload, dict) and any(_numbered(t) for t in _texts(payload) if "```mermaid" in t)


def expire(turn: Any) -> None:
    now = time.monotonic()
    if turn.rows is not None and (not enabled() or now - turn.rows.at > askback.ttl()):
        turn.rows = None
    for table in _all(turn.rows):
        if table.under is not None and now - table.under.at > askback.ttl():
            table.under = None
    if turn.drawn_at is not None and now - turn.drawn_at > askback.ttl():
        turn.drawn_at = None


def after(turn: Any, picked: bool, payload: Any, row: Optional["Picked"] = None) -> None:
    """After an answer the user got. A row's own answer leaves the table where it is ("2번 VM 상세" is the next sentence), a list too: after
    "1번 호스트 nic 상태" "2번 호스트" was a row of the network cards. So does an answer about one object of the table ("디스크는?"). A numbered
    picture takes its place whatever else it carries -- its numbers are the ones on the screen -- and any other answer does. `row`: the row that was picked."""
    if not enabled():
        turn.rows = None
        return
    if drew(payload):
        turn.rows, turn.drawn_at = None, time.monotonic()
        return
    seen = read(payload)
    if turn.rows is not None and picked:
        _opened(turn, seen, row)
        return
    if picked:
        return
    about = str(payload.get("resolved_name") or "").lower() if isinstance(payload, dict) else ""
    if turn.rows is not None and about and (seen is None or len(seen.names) < 2) and any(about in (n.lower() for n in t.names) for t in _all(turn.rows) if not t.before):
        if seen is None and _no_vms(payload):
            turn.rows = _without(turn.rows, "vm")                 # "esx09 의 꺼진 VM" has none: "1번 VM" was of the list before it (T-03 of #1195)
        return
    if seen is not None and getattr(turn, "last_product", None) == "ops" and isinstance(payload.get("next"), list):
        seen.chips = [" ".join(c.split()) for c in payload["next"] if isinstance(c, str)]
    turn.rows = _over(turn.rows, seen)


_NONE_OF_THEM = re.compile(r"\b0\s*대가\s*해당합니다")
_NONE_THERE = re.compile(r"\S{1,120}(?: (?:클러스터|호스트|데이터스토어|네트워크|폴더|리소스 풀|데이터센터))?에 VM 이 없습니다", re.I)


def _no_vms(payload: Any) -> bool:
    """Whether the answer is a list of a place's VMs with none in it. A host's card says "VM 0대" too, of the host."""
    line = _FROM.sub("", next((str(payload[k]) for k in ("headline", "reply", "suggested_reply") if isinstance(payload.get(k), str)), "").split("\n", 1)[0], count=1)
    line = re.sub(r"^\[대상\(target\): [^\]\n]{1,120}\] ", "", line)
    return not payload.get("data") and bool(_VMS_OF_A_PLACE.match(line) and _NONE_OF_THEM.search(line) or _NONE_THERE.match(line))


def _under(rows: Rows) -> List[Rows]:
    out = []
    while rows.under is not None:
        rows = rows.under
        out.append(rows)
    return out


def _opened(turn: Any, seen: Optional[Rows], row: Optional["Picked"]) -> None:
    """Where the list that a row's own answer gave goes among the tables, if it gave one."""
    table = row.table if row is not None and row.table is not None else turn.rows
    for t in _all(turn.rows):
        t.given = None
    # One row is a list too where it is of another kind: the one VM of "1번 데이터스토어 VM 목록" (159, 12-25). Of the same kind it is the picked row itself.
    if seen is None or seen.kind == table.kind or len(seen.names) < 2 and not (seen.kind and table.kind):
        if row is not None and row.lists:
            turn.rows = _without(turn.rows, row.lists)
        return
    seen.target, seen.opened = seen.target or table.target, (table, row.name) if row is not None else None
    # What stays above the table: lists of other kinds that this same row gave ("2번 클러스터 VM 목록" after its hosts, G4 of #1238), and what was opened from those.
    kept: List[Rows] = []
    below = turn.rows if table is not turn.rows and table not in _under(turn.rows) else table.under
    for t in sorted(_all(turn.rows), key=lambda t: t.at):                     # the oldest first: a list after the one it was opened from
        if t.opened is not None and t.kind != seen.kind and (t.opened == seen.opened or t.opened[0] in kept):
            kept.append(t)
    turn.rows.inner = None
    table.inner, table.under, turn.rows = None, below, table                  # "2번 호스트 VM 목록" of the hosts under a cluster: they are what "3번 호스트" is of still
    in_front = row is not None and row.lists and row.tool                    # asked for by a name of its own ("2번 클러스터 호스트 목록")
    last = table if in_front else None
    for t in (*kept, seen):
        t.inner, t.under, last = None, last, t
    if in_front:
        turn.rows = seen
    else:
        table.inner = seen
    turn.rows.given = seen


# ------------------------------------------------------------------ the sentence
_NTH = {"첫": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
_ENGLISH = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "top": 1}
_WHERE = (r"(?:(?:그럼|그러면|그)\s*,?\s*)?(?:(?:(?:앞|위|방금|직전|아까)(?:의|에서|에)?\s*)?(?:이|그)?\s*(?:답|표|목록|리스트|결과|순위)\s*(?:중(?:에서?)?|에서|의|가운데)?\s*"
          r"|(?:그|이|저)\s*중(?:에서?)?\s*)?")
_ORD = (r"(?P<ord>(?<![\d.-])(?P<n>\d{1,3})(?:\s*(?:번(?:째)?|위)|등)(?:에\s*있는|의)?(?=\s|[가-힣a-z]|[?.!]|$)|(?P<nth>첫|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*번째(?:에\s*있는|의)?"
        r"|(?:맨|제일|가장)\s*(?P<edge>위|처음|앞|첫\s*번째|아래|밑|끝)(?:쪽)?(?:에\s*있는|에|의)?)")
_REAL = {"vm": r"vms?|가상\s*머신", "host": r"esxi?(?:\s*호스트)?|호스트|hosts?", "datastore": r"데이터\s*스토어|datastores?", "cluster": r"클러스터|clusters?",
         "network": r"네트워크|networks?"}
_THING = rf"(?P<thing>{'|'.join(_REAL.values())}|서버|장비|객체|대상|항목|줄|행|거|것|건|놈|녀석)"
_JOSA = r"(?:\s*(?:은|는|이|가|을|를|의|에\s*대해(?:서)?|도|만)(?=\s|$|[?.!]))?"
_TELL = r"(?:좀\s*)?(?:(?:알려|보여|찾아|설명해|말해)\s*(?:줘요?|주세요|줄래요?)|(?:확인|조회)\s*(?:해\s*(?:줘요?|주세요))?)"
_OF_IT = (r"(?:상세(?:히|하게)?|자세(?:히|하게|한)|세부|정보|내용|상태|현황|사양|스펙|설정|구성(?!도)|하드웨어|스냅샷|디스크|네트워크|어댑터|nic|ip|아이피|주소|tools|os|운영\s*체제|게스트|cpu|메모리|스왑"
          r"|사용(?:률|량)|추이|성능|업타임|가동\s*시간|이벤트|알람|알림|경고|로그|토폴로지|구성도|호스트|데이터\s*스토어|클러스터|용량|이름|전원|버전|개수|크기|전부|모두|어느|어떤|어디|언제|몇\s*개"
          r"|(?:지난|최근)\s*\d+\s*(?:시간|일|주)(?:간|동안)?|오늘|어제|켜졌어|올라가|떠)")
_ENDS = rf"(?:{_TELL}|(?:뭐|무엇|누구|어디)(?:야|지|예요|인가요|니)|(?:이야|야|인가요?|이지|인지)|있(?:어요?|나요?|는지|지)|어때요?|괜찮(?:아요?|나요?)|돼요?|얼마(?:야|나\s*돼))"
_REST = rf"(?P<rest>{_JOSA}(?:\s*{_OF_IT}(?:\s*(?:이?랑|과|와|하고|,|및|은|는|이|가|을|를|의|에|도|만))?)*(?:\s*{_ENDS}){{0,2}})\s*[?.!~]*\s*"
_SENTENCE = re.compile(rf"{_WHERE}{_ORD}\s*(?:{_THING})?{_REST}", re.I)
_SENTENCE_EN = re.compile(r"(?:(?:show|tell|give)\s+(?:me\s+)?)?(?:the\s+)?(?P<rest>details?|info(?:rmation)?|status|snapshots?|disks?)\s+(?:of|for|about|on)\s+(?:the\s+)?"
                          r"(?P<ord>first|second|third|fourth|fifth|top)\s*(?P<thing>one|vms?|hosts?|datastores?|clusters?|row)\s*[?.!]*\s*", re.I)
_PHRASE = re.compile(rf"\s*{_WHERE}{_ORD}\s*(?:{_THING})?{_JOSA}\s*", re.I)


_COUNTED = re.compile(r"\s*(?:스냅샷|디스크|네트워크|어댑터|nic|ip|아이피|주소|이벤트|알람|알림|경고|로그|구성도|토폴로지|호스트|데이터\s*스토어|클러스터|cpu|메모리)", re.I)


_VMS_OF_IT = re.compile(rf"{_WHERE}{_ORD}\s*(?:{_THING})(?P<rest>\s*(?:의|에\s*(?:있는|올라간)|에서\s*도는)?\s*(?:(?:전원\s*(?:이\s*)?)?(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는)\s*)?(?:{_REAL['vm']})(?:\s*들)?(?:\s*(?:목록|리스트|현황|이름))?{_JOSA}(?:\s*{_TELL})?)\s*[?.!~]*", re.I)


# What else is asked of one kind, each asked with the name by hand and answered of it alone: "2번 호스트 시리얼 번호" was every host's row, "2번 VM 켜져 있어?" the 125 that
# are on. What the product does not cut to a name ("연결 상태", "게스트 OS 이름") is left as it was.
_TOLD = rf"(?:\s*{_TELL})?\s*[?.!~]*"
_HOW_MANY = r"몇\s*(?:대|개)(?:야|예요|인가요?|있어요?|있나요?|\s*있어요?|\s*있나요?)?"
# Each is sent to vCenter in the one form its answer was checked in, whatever words it was asked in: sent on as written, "얼마나 남았지?" was a list of VMs, and to
# Operations, where the model may have sent it, the same words named nothing (QA of 32089eaf). So a new wording is added here and needs no other place.
_SENT_TO = "vcenter_query"
_VMS_COUNTED = rf"(?:에\s*)?(?:{_REAL['vm']})\s*(?:이|가|은|는)?\s*{_HOW_MANY}"
_IS_ON = r"(?:\s*상태|(?:는|가|은|이)?\s*(?:켜져|꺼져)\s*있(?:어|나)요?)"
_ASKED_OF = [(re.compile(rf"{_WHERE}{_ORD}\s*(?P<thing>{_REAL[kind]})(?P<rest>{asks}){_TOLD}", re.I), sent) for kind, asks, sent in (
    ("datastore", r"(?:의)?\s*(?:(?:여유|남은|빈|전체|총)\s*(?:공간|용량)(?:은|이|을)?(?:\s*얼마(?:야|나\s*(?:돼|남았어|남았나))?요?)?|얼마나\s*남았(?:어|나|지)요?)", " 여유 공간"),
    ("datastore", rf"(?:의)?\s*{_VMS_COUNTED}", " VM 몇 대야?"),
    ("datastore", rf"에\s*(?:어떤|무슨)\s*(?:{_REAL['vm']})\s*(?:이|가|들이)?\s*있(?:어|나)요?", " VM 목록"),
    ("cluster", rf"(?:의)?\s*ha{_IS_ON}", " HA 켜져 있어?"),           # "HA 상태" has it in the table alone, and no word of it in the first line
    ("cluster", rf"(?:의)?\s*drs{_IS_ON}", " DRS 켜져 있어?"),
    ("cluster", r"(?:의)?\s*호스트\s*목록", " 호스트 목록"),
    ("cluster", rf"(?:의)?\s*호스트\s*(?:이|가|는|은)?\s*{_HOW_MANY}", " 호스트 몇 대야?"),
    ("cluster", rf"(?:의)?\s*{_VMS_COUNTED}", " VM 몇 대야?"),
    ("host", r"(?:의)?\s*모델(?:명)?(?:은|이)?", " 모델"),
    ("host", r"(?:의)?\s*시리얼(?:\s*(?:번호|넘버))?(?:는|가)?", " 시리얼 번호"),
    ("host", r"(?:의)?\s*제조사(?:는|가)?", " 제조사"),
    ("host", r"(?:의)?\s*유지\s*보수\s*모드(?:야|인가요?|\s*상태)?", " 유지보수 모드야?"),
    ("host", r"(?:의)?\s*esxi\s*버전(?:은|이)?", " ESXi 버전"),
    ("host", rf"(?:의)?\s*{_VMS_COUNTED}", " VM 몇 대야?"),
    # By its name "언제 만들었어?" is the VM's card, with no date on it.
    ("vm", r"(?:의|은|는|이|가)?\s*(?:생성일(?:은|이)?|언제\s*(?:만들었|만들어졌|생성됐|생성했)(?:어|나|지)요?)", " 생성일"),
    ("vm", r"(?:의|은|는|이|가)?\s*(?:켜져|꺼져)\s*있(?:어|나)요?", " 켜져 있어?"),
    # "어떻게 돼" of these words alone: "이면 어떻게 돼?" and "상태가 어떻게 돼?" ask something else.
    *((kind, r"(?:의|은|는|이|가)?\s*(?:사양|스펙|상세\s*정보|구성)\s*(?:은|는|이|가)?\s*어떻게\s*(?:돼|되나|되어\s*있어|되어\s*있나|돼\s*있어)요?", sent)
      for kind, sent in (("vm", " 상세 정보"), ("host", " 정보"), ("cluster", " 정보"))))]


# Of vCenter these came as one field or the bare record, with nothing in the first line but which row it is ("2번 VM 메모리" on 159, G2 of the QA of 61d86af2): sent as
# the question whose first line has the value in it. What has none ("IP 주소", "운영체제", a host's "디스크") is asked as it was.
_IN_THE_FIRST_LINE = {kind: [(re.compile(rf"(?:의|은|는|이|가)?\s*(?:{asks}){_JOSA}(?:\s*{_ENDS}){{0,2}}", re.I), sent) for asks, sent in of] for kind, of in {
    "vm": ((r"(?:메모리|cpu)(?:\s*(?:용량|크기|개수))?|(?:전원|(?:vmware\s*)?tools)(?:\s*상태)?", " 상태"),),
    "host": ((r"(?:메모리|cpu)(?:\s*개수)?|상태|설정|구성(?!도)|자세(?:히|하게)|은|는", " 정보"), (r"nic", " NIC 상태")),
    "cluster": ((r"(?:메모리|cpu)(?:\s*(?:용량|개수))?|상태|설정|구성(?!도)|사양|스펙|상세(?:히|하게)?|자세(?:히|하게)|은|는", " 정보"),)}.items()}


class Said(NamedTuple):
    number: int                 # from 1; -1 for the last row
    top: bool                   # "맨 위", "첫 번째": of the rows on the screen
    kind: str                   # the kind the sentence gives it, "" for none ("1번 거") or a word for several ("서버")
    thing: str                  # that word as written
    phrase: str                 # "1번 VM"
    rest: str                   # " 상세 보여줘"
    tool: str = ""              # who is asked, "" for whom the model chose. With one set and no such row, the sentence goes on as it was: the product's own table has the answer in it
    lists: str = ""             # the kind it asks for a list of, "" for none


def said(request: str, name: str = "") -> Optional[Said]:
    """The row the whole sentence is about and what it asks, or None. `name`: nothing, the row's words ("1번 VM") or the sentence itself."""
    text, sent = " ".join((request or "").split()), " ".join((name or "").split())
    if not text or len(text) > 120 or len(sent) > 120:
        return None
    sent = _without_a_piece(text, sent)
    if sent and sent != text and not _PHRASE.fullmatch(sent):
        return None
    m = _SENTENCE.fullmatch(text) or _SENTENCE_EN.fullmatch(text)
    if m is None and sent and sent != text:
        m = _SENTENCE.fullmatch(f"{sent} {text}")               # "상세 보여줘" + name="1번 VM"
    if m is None:
        m = _VMS_OF_IT.fullmatch(text)                          # "1번 데이터스토어 VM 목록": of a place, not of a VM
        m = m if m and not re.fullmatch(_REAL["vm"], m.group("thing"), re.I) and any(re.fullmatch(_REAL[k], m.group("thing"), re.I) for k in ("host", "datastore", "cluster")) else None      # by a network's name the VMs did not come
    lists = "vm" if m is not None and m.re is _VMS_OF_IT else ""
    sent_as = ""
    if m is None:
        m, sent_as = next(((found, as_) for rx, as_ in _ASKED_OF if (found := rx.fullmatch(text))), (None, ""))
    if m is None:
        return None
    g = m.groupdict()
    thing = str(g.get("thing") or "")
    kind = next((k for k, rx in _REAL.items() if thing and re.fullmatch(rx, thing, re.I)), "")
    rest = sent_as or str(g.get("rest") or "")
    lists = {" VM 목록": "vm", " 호스트 목록": "host"}.get(sent_as, lists)
    if not thing and not rest.strip():
        return None                                              # "1번" alone may be a choice offered, or a picture's number
    if not thing and _COUNTED.match(rest):
        return None                                              # "1번 알림 상세", "2번 스냅샷": that one, not the row's
    if m.re is _SENTENCE_EN:
        return Said(_ENGLISH[g["ord"].lower()], True, kind, thing, f"{g['ord']} {thing}", f" {rest}")
    if g["edge"]:
        number = -1 if g["edge"] in ("아래", "밑", "끝") else 1
    else:
        number = int(g["n"]) if g["n"] else _NTH[g["nth"]]
    return Said(number, not g["n"], kind, thing, text_of(m), rest, _SENT_TO if sent_as else "", lists)


_IT = re.compile(rf"(?P<before>{_WHERE}{_ORD}\s*)(?:거|것|건)(?:은|는)?(?=\s|에\s)", re.I)


def said_of_it(request: str, name: str, rows: Optional[Rows]) -> Optional[Said]:
    """"3번째 거 VM 몇 대야?" after a table of hosts, as "3번째 호스트 VM 몇 대야?": what is asked of one kind alone (`_ASKED_OF`, `_VMS_OF_IT`) names the kind, and
    here the table in front has it (158 sweep, 12-29: every VM was listed, with no word on the number)."""
    text, sent = " ".join((request or "").split()), " ".join((name or "").split())
    m = _IT.match(text) if rows is not None and rows.kind in _KINDS and len(text) <= 120 else None
    if m is None or sent and sent != text and not _PHRASE.fullmatch(sent):
        return None
    return said(f"{m.group('before').rstrip()} {_KINDS[rows.kind]}{text[m.end():]}")


def another_rows_name(request: str, name: str, rows: Optional[Rows]) -> Optional[Said]:
    """The sentence read without `name`, where the model put another row of the same table beside a number with its kind: "99번 데이터스토어 상세" with name="sc-nfs01-ds" was
    the card of the first one (159, 12-27). A name that is not in the table may be what the user means, and stays."""
    asked = said(request) if name else None
    table = nearest(rows, asked.kind) if asked is not None and asked.kind else None
    sent = name.strip().lower()
    # "esx08" is the row "esx08.rainbow.lab", as the model shortens it.
    return asked if table is not None and any(sent == n.lower() or table.kind == "host" and sent == n.lower().split(".", 1)[0] for n in table.names if n) else None


def _without_a_piece(text: str, sent: str) -> str:
    """`sent` as nothing where it is only a piece of the row's words: "1번 VM 상세" came with name="VM", and "2번 호스트 상세" with name="2"."""
    if re.fullmatch(_THING.replace("?P<thing>", "?:"), sent, re.I):
        return ""
    if re.fullmatch(r"\d{1,3}(?:\s*번(?:째)?)?", sent) and re.match(rf"{_WHERE}{re.match(r'[0-9]+', sent).group()}\s*번", text, re.I):
        return ""
    return sent


def text_of(m: "re.Match[str]") -> str:
    """The row's words as an object's name would be written: "1번 VM"."""
    return f"{m.group('ord')} {m.group('thing') or ''}".strip()


class Picked(NamedTuple):
    name: str                   # the row's object
    request: str                # the sentence with it in the number's place
    line: str                   # what the answer is headed with
    tool: str = ""              # who is asked, "" for whom the model chose
    table: Optional[Rows] = None        # the table it is a row of
    lists: str = ""             # the kind that a list is asked for of
    address: bool = False       # it is the VM's address that is asked for (`with_address`)


def _word(kind: str) -> str:
    return _KINDS.get(kind, "")


# "1번 VM 상세 보여줘" right after Operations' ranking: the model sent it to ops_query, where "상세" of a VM is no question, five times in five on 158 (12-28), and the
# user read "상세 정보를 찾을 수 없습니다" of a VM that is there. What an object is made of is vCenter's; its state, metrics and alerts stay where they were asked.
# "있어?" and "뭐야?" are asked of the information only: "1번 VM 설정 있어?" may be of one setting. The configuration is vCenter's as well ("1번 VM 구성" had no route there,
# #1195), a picture ("구성도") is not in here.
_DETAILS = re.compile(rf"\s*(?:의|은|는|이|가|을|를)?\s*(?:(?:(?:상세|세부)(?:\s*(?:정보|내용|사양))?|상세(?:히|하게)|자세(?:히|하게)|자세한\s*(?:정보|내용)|정보|사양|스펙|하드웨어"
                      rf"|(?:구성|설정)(?:\s*(?:정보|내용))?)\s*(?:을|를|은|는)?{_TOLD}|(?:(?:상세|세부)\s*)?(?:정보|내용|사양|스펙)\s*(?:이|가|은|는)?\s*(?:있(?:어|나)요?|뭐(?:야|예요))"
                      r"|details?|info(?:rmation)?)", re.I)
_OF_VCENTER = frozenset(_KINDS)
_ADDRESS = re.compile(rf"\s*(?:의|은|는)?\s*(?:ip|아이피)(?:\s*주소)?\s*(?:은|는|이|가|을|를)?(?:\s*(?:뭐|무엇|어떻게)?\s*(?:야|이야|예요|인가요?|돼요?|되나요?))?{_TOLD}", re.I)


def pick(rows: Optional[Rows], asked: Said, tool: str = "") -> Tuple[Optional[Picked], str]:
    """(the row's object and the sentence about it, "") or (None, why there is none: a finished first line). `tool`: the one it came to."""
    number = "맨 아래 줄" if asked.number == -1 else "맨 위 줄" if asked.top and asked.number == 1 else f"{asked.number}번째 줄"
    if rows is None:
        return None, f"바로 앞의 답에 이름이 있는 표가 없어 '{asked.phrase}' 이(가) 무엇인지 알 수 없습니다. 이름으로 물어 주세요."
    if asked.kind:
        rows = nearest(rows, asked.kind) or rows                     # "1번 데이터스토어 상세" listed its VMs, then "2번 VM 상세"
    if asked.kind and not rows.kind:
        return None, f"바로 앞의 표가 {_word(asked.kind)} 의 표인지 알 수 없어 '{asked.phrase}' 을(를) 정하지 못했습니다. 이름으로 물어 주세요."
    if asked.kind and asked.kind != rows.kind:
        return None, f"바로 앞의 표는 {_word(rows.kind)} 의 표라 '{asked.phrase}' 이(가) 없습니다. 이름으로 물어 주세요."
    which = f"앞서 본 {_word(rows.kind)} 표" if rows.before else "바로 앞의 표"
    count, last = len(rows.names), rows.first + len(rows.names) - 1
    if asked.number == -1:
        at = count - 1
    elif asked.top or rows.first == 1:
        at = asked.number - 1
    elif rows.first <= asked.number <= last:
        at = asked.number - rows.first                           # "16번" of the page that shows 16 to 30
        if asked.number <= count:
            return None, f"{which}는 {rows.first}~{last}번째 줄이라 '{asked.phrase}' 이(가) 표의 몇째 줄인지 분명하지 않습니다. 이름으로 물어 주세요."
    else:
        at = asked.number - 1
    if not 0 <= at < count:
        span = f"{rows.first}~{last}번째 줄" if rows.first > 1 else f"{count}줄"
        return None, f"{which}는 {span}이라 '{asked.phrase}' 이(가) 없습니다. 이름으로 묻거나 표를 더 보여 달라고 해 주세요."
    name = rows.names[at]
    if not name or name.endswith(("…", "...")):
        return None, f"{which} {number}의 이름을 다 읽지 못했습니다. 이름으로 물어 주세요."
    rest = asked.rest if asked.rest.strip() else " 상세 정보 보여줘"
    of = asked.tool
    if not of and tool.startswith("ops_") and (asked.kind or rows.kind) in _OF_VCENTER and _DETAILS.fullmatch(rest) \
            and not ((asked.kind or rows.kind) in ("datastore", "network") and re.search("구성|설정", rest)):      # by a datastore's name that is its VMs there
        of = _SENT_TO
    if (of or tool) == _SENT_TO and not asked.tool:
        rest = next((sent for rx, sent in _IN_THE_FIRST_LINE.get(asked.kind or rows.kind, ()) if rx.fullmatch(rest.strip())), rest)
    kind = _word(asked.kind or rows.kind)
    said_of = f"{name}{' ' + kind if kind else ''}"
    # "2번상세": the number's words end where the ask begins; a particle alone stands on the name.
    return Picked(name, said_of + (rest if rest[:1].isspace() or re.match(_JOSA + r"(?<=.)", rest) else f" {rest}"),
                  f"{which.replace('바로 앞의', '앞')}의 {number}은 {name} 입니다.", of, rows, asked.lists, (asked.kind or rows.kind) == "vm" and bool(_ADDRESS.fullmatch(rest))), ""


# "이 호스트들 업타임", "이 3대 호스트 업타임": the hosts of the table right above. Which they are only the table says; asked as they were, "이 3대" was dropped and
# "이 호스트들" asked back for a name (#1195).
_THESE_HOSTS = re.compile(r"\s*(?:(?:그럼|그러면)\s+)?(?:이|그|저|위|위의|해당)\s*(?:(?P<n>\d{1,3})\s*대(?:의)?\s*(?:esxi?\s*)?(?:호스트|서버)(?:들)?|(?:esxi?\s*)?호스트들)(?:의|은|는)?\s*(?:업\s*타임|uptime|가동\s*(?:시간|일수))"
                          r"(?:은|는|이|을)?(?:\s*(?:얼마나?\s*(?:돼|됐어|되나요)|어때))?(?:\s*(?:좀\s*)?(?:알려|보여)\s*(?:줘요?|주세요))?\s*[?.!~]*", re.I)


def these_hosts(request: str, rows: Optional[Rows]) -> "Picked | str | None":
    """The sentence asked of every host, headed with what the table held; the line to answer with where it cannot be known which hosts; None for any
    other sentence. Operations gives one host's uptime or everybody's, so a part of them is not cut out: that is said."""
    m = _THESE_HOSTS.fullmatch(request or "")
    if not m:
        return None
    n = int(m.group("n") or 0)
    said = f"{n}대" if n else "호스트들"
    rows = nearest(rows, "host")
    rows = None if rows is not None and rows.before else rows        # "이 호스트들" of a list of VMs may be the hosts those are on
    names = rows.names if rows is not None and not rows.target else []
    if not names or rows is not None and rows.first != 1:
        return f"바로 앞의 답에 호스트 표가 없어 어느 {said}인지 알 수 없습니다. 호스트 이름으로 물어 주세요."
    if n and n != len(names):
        return f"바로 앞의 표에 있는 호스트는 {len(names)}대라 어느 {n}대인지 알 수 없습니다. 호스트 이름으로 물어 주세요."
    shown = ", ".join(x for x in names[:4] if x) + (" 등" if len(names) > 4 else "")
    return Picked("", "호스트 업타임 보여줘", f"앞 표의 호스트 {len(names)}대({shown})만 골라 볼 수 없어 전체 호스트의 업타임을 보여 드립니다.")


def its_own_chip(rows: Optional[Rows], request: str, name: str = "") -> str:
    """The VM's name where the sentence is, letter for letter, a question Operations offered under its own table of VMs, which holds that VM ("ks-vcs7의 지난 24시간
    메모리 사용률 추이는?", 158 12-28); "" for any other. A legacy vCenter's name is refused at Operations since the answer would be another environment's value; here the
    VM is one that Operations has just reported on. Its English half ("(memory usage trend, …)") may be left out."""
    text = " ".join((request or "").split())
    if rows is None or rows.kind != "vm" or rows.target or not any(text in (c, re.sub(r"\s*\([^()]*\)$", "", c)) for c in rows.chips):
        return ""
    vm = next((n for n in rows.names if n and text.startswith(f"{n}의 ")), "")
    return vm if not name.strip() or name.strip().lower() == vm.lower() else ""


def held(line: str, rows: Optional[Rows]) -> Dict[str, Any]:
    names = [n for n in (rows.names if rows is not None else []) if n and not n.endswith(("…", "..."))][:2]
    return {"status": "ok", "ok": True, "reply": line, "suggested_reply": line, "note": "Print `reply` as written.",
            "next": [f"{n} 상세 정보 보여줘" for n in names] or ["VM 목록 보여줘", "호스트 목록 보여줘"], "used": {"source": SOURCE}}


def led(payload: Any, line: str, short: str, product: str) -> Any:
    """`payload` with a line of the gateway's own in front that costs its table nothing: chips go first, the last one first, then the line is said in
    `short`, then it is left out. Not headed(), which gives rows: "나머지 보여줘" goes on behind the product's page, so a row given for a courtesy was
    shown nowhere (QA 12-29)."""
    if not isinstance(payload, dict) or payload.get("redirect"):
        return payload
    # infraline's caps are of the four products it heads: Avi's, NI's and vDefend's own are read here.
    room = infraline.cap(product) if product in infraline._CAP_ENV else infraline._chars(f"{(product or '').upper()}_MAX_RESPONSE_CHARS")
    chips = payload.get("next") if isinstance(payload.get("next"), list) else []
    keys = [k for k in ("reply", "suggested_reply", "headline") if isinstance(payload.get(k), str) and payload[k].strip()]
    for first in (line, short):
        out = dict(payload)
        for k in keys:
            out[k] = f"{first}\n\n{out[k]}" if out[k].lstrip().startswith(("|", "```", "#", "-")) else f"{first} {out[k]}"
        out = out if keys else dict(out, headline=first)
        for n in range(len(chips), -1, -1):
            if n < len(chips):
                out["next"] = chips[:n]
            if wire_len(out) <= room:
                return out
    return payload


def _shorter(out: Dict[str, Any]) -> bool:
    """One row off the end of the answer's table, wherever it is written; False when there is none to take."""
    done, data = False, out.get("data")
    if isinstance(data, list) and len(data) > 1:
        out["data"], done = data[:-1], True
    elif isinstance(data, dict) and isinstance(data.get("rows"), list) and len(data["rows"]) > 1:
        out["data"], done = dict(data, rows=data["rows"][:-1]), True
    elif isinstance(data, dict) and isinstance(data.get("table"), str) and (text := _less(data["table"])) is not None:
        out["data"], done = dict(data, table=text), True
    for k in ("table", "reply", "suggested_reply"):
        if isinstance(out.get(k), str) and (text := _less(out[k])) is not None:
            out[k], done = text, True
    return done


def _less(text: str) -> Optional[str]:
    lines = text.split("\n")
    at = [i for i, x in enumerate(lines) if x.lstrip().startswith("|")]
    if len(at) < 4 or not lines[at[-2]].lstrip().startswith("|") or re.fullmatch(r"[\s|:-]+", lines[at[-2]]):
        return None
    del lines[at[-1]]
    return "\n".join(lines)


def only_shown(turn: Any, payload: Any) -> None:
    """The rows headed() took off the end are not on the screen: "맨 아래 VM" under the VMs of a row was one of them."""
    table = _table_of(payload) if isinstance(payload, dict) else None
    given = turn.rows.given if turn.rows is not None else None       # of this answer: the card of one of them wiped the list, and "3번 VM" after "2번 VM" had none
    if given is not None:
        given.names = given.names[:len(table[1])] if table is not None else []
        if not given.names and given is turn.rows:
            turn.rows = given.under
        elif not given.names:
            turn.rows.inner = given.under


def _last_names(payload: Dict[str, Any], count: int) -> List[str]:
    """What the last `count` rows of the answer's table are of, "" for one that has no name."""
    table = _table_of(payload)
    if table is None or not count:
        return []
    at = 1 if len(table[0]) > 1 and table[0][0].strip("* ").lower() in _RANK_HEAD else 0
    names = [re.sub(r"^[*`]+|[*`]+$", "", r[at]).strip() if len(r) > at else "" for r in table[1][-count:]]
    return [n for n in names if n and not _FOOT.fullmatch(n)]


_CUT = "\n(응답 상한 때문에 뒷부분은 잘랐습니다.)"


def _cut_at(text: str, size: int) -> str:
    """The first `size` characters, to the end of a line or a word, and not into a picture: half a chart draws nothing."""
    kept = text[:max(size, 0)]
    if kept.count("```") % 2:
        kept = kept[:kept.rindex("```")]
    elif len(kept) < len(text):
        kept = kept[:max(kept.rfind("\n"), kept.rfind(" "), 0)]
    return kept.rstrip()


def not_there(payload: Any, row: "Picked") -> Any:
    """`payload` with the reason in words where vCenter has no object of the row's name: Operations' table held it, and "no VM named …" (or "호스트가 없습니다"
    of a VM whose name starts with esx) was all that was said of it (QA 12-28). Which of the two reasons it is no product knows, so both are said."""
    if not isinstance(payload, dict) or payload.get("error") != "not_found" or row.tool != _SENT_TO or row.table is None or row.name not in str(payload.get("detail") or ""):
        return payload
    kind = _word(row.table.kind)
    return dict(payload, headline=f"{row.name}{' ' + kind if kind else ''} 은(는) 앞 표에는 있으나 이 vCenter 에서 찾지 못했습니다. 지워졌거나 다른 vCenter 의 것일 수 있습니다.")


def with_address(payload: Any, row: "Picked") -> Any:
    """`payload` with the address in its first line where that was the question: vCenter's guest record has no line of its own, so "앞 표의 1번째 줄은 … 입니다." stood
    there alone, and the VM's card says all but the address (T-04 of #1195). An answer with no address in it, an error too, is left as it is."""
    data = payload.get("data") if isinstance(payload, dict) and row.address and not payload.get("error") else None
    if not isinstance(data, dict) or any(isinstance(payload.get(k), str) and payload[k].strip() for k in ("reply", "suggested_reply")):
        return payload
    guest = data.get("guest") if isinstance(data.get("guest"), dict) else {}
    address, told = str(data.get("ip_address") or guest.get("ip_address") or ""), str(payload.get("headline") or "")
    if not re.fullmatch(r"[0-9a-f.:]{3,45}", address, re.I) or address in told:
        return payload
    return dict(payload, headline=f"IP 주소: {address} (게스트 보고).{' ' + told if told.strip() else ''}")


def headed(payload: Any, line: str, product: str) -> Any:
    """`payload` with which row it is in front. The line is never left out: it is all that shows a number read against another chat's table (the
    conversation is one for every user until the ids come). Without room the table gives rows -- named, since "나머지 보여줘" goes on behind
    them -- then the chips go, then the end of the text."""
    if not isinstance(payload, dict) or payload.get("redirect"):
        return payload
    out, room = dict(payload), infraline.cap(product)

    def with_line(body: Dict[str, Any], first: str) -> Dict[str, Any]:
        body = dict(body)
        keys = [k for k in ("reply", "suggested_reply", "headline") if isinstance(body.get(k), str) and body[k].strip()]
        for k in keys:
            body[k] = f"{first} {body[k]}" if not body[k].lstrip().startswith(("|", "```", "#", "-")) else f"{first}\n\n{body[k]}"
        return body if keys else dict(body, headline=first)
    said, cut, first = with_line(out, line), 0, line
    while wire_len(said) > room and _shorter(out):
        cut += 1
        names = _last_names(payload, cut)
        first = f"{line} 응답 상한 때문에 표의 끝 {cut}줄은 뺐습니다{'(' + ', '.join(names) + ')' if names else ''}."
        said = with_line(out, first)
    if wire_len(said) > room:
        said.pop("next", None)
        out.pop("next", None)
    texts = {k: out[k] for k in ("reply", "suggested_reply", "headline") if isinstance(out.get(k), str) and out[k].strip()}
    size = max((len(t) for t in texts.values()), default=0)
    while wire_len(said) > room and size > 0:
        size -= max(20, (wire_len(said) - room) // (2 * len(texts)))
        shorter = {k: _cut_at(t, size) + _CUT if len(t) > size else t for k, t in texts.items()}
        if any(t == _CUT for t in shorter.values()):
            break
        said = with_line({**out, **shorter}, first)
    if wire_len(said) > room:
        said = {"status": "ok", "ok": True, "reply": f"{line} 답이 응답 상한에 차서 함께 싣지 못했습니다. 이름으로 물어 주세요.", "used": {"source": SOURCE}}
        said["suggested_reply"] = said["reply"]
    return said
