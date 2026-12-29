"""Rows into what the model can paste: a markdown table, a Korean headline,
and a memory of what was shown so "나머지 보여줘" continues it.

Everything here is product-neutral. It is the part of the vCenter server
that the 16K agent instructions already know how to render (`_format:
"markdown"`, `table`, `_note`, `headline`, `next`), kept small.
"""
from __future__ import annotations

import itertools
import json
import re
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote

from . import turn_context

# What the platform measures: the indented JSON that goes on the wire.
def wire_len(value: Any) -> int:
    """Size of a result as the platform sees it.

    Args:
        value: The result dict.

    Returns:
        Length of the indented JSON text, non-ASCII left as is.
    """
    return len(json.dumps(value, ensure_ascii=False, default=str, indent=2))


def cell(value: Any) -> str:
    """One table cell: scalars as text, lists joined, dicts as JSON, None as ""."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.1f}".rstrip("0").rstrip(".")
    if isinstance(value, (list, tuple)):
        return ", ".join(cell(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, default=str)
    text = str(value)
    # A pipe inside a cell breaks the table; a newline breaks the row.
    return text.replace("|", "/").replace("\n", " ").strip()


def markdown_table(columns: Sequence[str], rows: Sequence[Dict[str, Any]]) -> str:
    """Render rows as one markdown table the model can paste whole.

    Args:
        columns: Column names, in order.
        rows: Dicts; a missing key renders as an empty cell.

    Returns:
        The table text.
    """
    head = "| " + " | ".join(columns) + " |"
    rule = "|" + "---|" * len(columns)
    body = ["| " + " | ".join(cell(r.get(c)) for c in columns) + " |" for r in rows]
    return "\n".join([head, rule] + body)


def table_result(columns: Sequence[str], rows: Sequence[Dict[str, Any]],
                 total: int, max_chars: int,
                 envelope: Optional[Dict[str, Any]] = None,
                 keep: Sequence[str] = ()) -> Dict[str, Any]:
    """A table that fits the cap: columns are dropped from the right first,
    then rows from the end, and the note says what was kept.

    `keep` names columns that go after the rows: a table whose point is a relation (a pool, its member and
    the virtual servers that use it) cuts rows before it cuts the column that says the relation.

    Args:
        columns: Column names, most important first.
        rows: The rows to show (already paged).
        total: How many rows the whole answer has (for the note).
        max_chars: The wire cap.
        envelope: Other keys the result carries (headline, used, ...),
            counted against the cap.
        keep: Columns shed only after the rows have been cut as far as one row (default none).

    Returns:
        {"_format": "markdown", "columns": [...], "table": "...", "_note": ...}
        merged into a copy of `envelope`.
    """
    base = dict(envelope or {})
    cols = list(columns)
    kept = list(rows)

    def packed(cs: List[str], rs: List[Dict[str, Any]]) -> Dict[str, Any]:
        out = dict(base)
        out["data"] = {
            "_format": "markdown",
            "columns": cs,
            "table": markdown_table(cs, rs),
            "_note": (f"all {len(rs)} rows; paste `table` as-is."
                      if len(rs) == total and len(rs) == len(rows)
                      else f"{len(rs)} of {total} rows; paste `table` as-is."),
        }
        if len(cs) < len(columns):
            out["data"]["_dropped"] = ", ".join(c for c in columns if c not in cs)
        return out

    out = packed(cols, kept)
    held = [c for c in cols if c in set(keep or ())]
    if held:
        # The columns that are not held go first, from the right (down to the held ones), then rows down to
        # one, and only then a held column from the right.
        while wire_len(out) > max_chars and len(cols) > len(held):
            drop = next(c for c in reversed(cols) if c not in held)
            cols = [c for c in cols if c != drop]
            out = packed(cols, kept)
        while wire_len(out) > max_chars and len(kept) > 1:
            kept = kept[:-1]
            out = packed(cols, kept)
        if wire_len(out) <= max_chars:
            return out
        # Even one row with the held columns does not fit: a table of one row is worse than the table the cap gives
        # without holding anything (5 members of a pool, 30 long-named virtual servers: 1 row of 2 columns where 5 rows
        # of 3 fit, #745 Q745-4). Cut as if nothing were held.
        cols, kept = list(columns), list(rows)
        out = packed(cols, kept)
    # Shed columns from the right, down to two.
    while wire_len(out) > max_chars and len(cols) > 2:
        cols = cols[:-1]
        out = packed(cols, kept)
    # Then rows from the end, down to one.
    while wire_len(out) > max_chars and len(kept) > 1:
        kept = kept[:-1]
        out = packed(cols, kept)
    return out


def korean_headline(total: int, matched: Optional[int], shown: int,
                    unit: str = "개", start: int = 0, subject: str = "") -> str:
    """The totals sentence the model pastes above a table.

    Args:
        total: Rows in the whole collection.
        matched: Rows that matched the condition, or None when unfiltered.
        shown: Rows in this page.
        unit: Counter word ("개" for most NSX objects, "대" for nodes).
        start: Zero-based index of the first row of this page.
        subject: What the rows are ("세그먼트"). Said on a later page only: "나머지 보여줘" may come after another
            answer -- "esx99 … 없습니다" -- and the count alone does not tell which list goes on (#953 C-08).

    Returns:
        A Korean sentence; "" when there is nothing to count.
    """
    if total <= 0:
        return ""
    goes_on = f"{subject} 이어서: " if subject else ""
    if matched is not None and matched != total:
        if matched == 0:
            return f"전체 {total}{unit} 중 0{unit}가 해당합니다."
        if start:
            return (f"{goes_on}전체 {total}{unit} 중 해당 {matched}{unit}의 "
                    f"{start + 1}~{start + shown}번째를 표시합니다.")
        line = f"전체 {total}{unit} 중 {matched}{unit}가 해당합니다."
        if shown < matched:
            line += f" 그중 {shown}{unit}를 표시합니다."
        return line
    if start:
        return f"{goes_on}전체 {total}{unit} 중 {start + 1}~{start + shown}번째를 표시합니다."
    if shown < total:
        return f"전체 {total}{unit} 중 {shown}{unit}를 표시합니다."
    return f"전체 {total}{unit}입니다."


_CONTINUE = ("나머지", "show the rest", "rest of", "next page", "더 보여")
# "계속" only when it is the sentence: "BGP 세션이 계속 flap 해" (16 chars) passed the length test and
# continued the previous answer (#392, 159 2026-11-09).
_BARE_CONTINUE = re.compile(
    r"^\s*(?:(?:네|예|응|그럼|그래서|자|좋아)[,\s]*)?"                      # "네 계속", "그럼 계속" (A's review of #400)
    r"(?:계속|이어서)(?:\s*(?:이어서|계속))?"                                # "계속 이어서 보여줘"
    r"(?:\s*(?:해서|해|서))?(?:\s*(?:좀|더))?"
    r"(?:\s*\d+\s*(?:개|건|대|줄|행|페이지|쪽))?"
    r"(?:\s*(?:(?:보여|알려|말해|설명해|읽어)\s*(?:줘|주세요|줄래|볼래)?"
    r"|해\s*(?:줘|주세요|봐|주실래요)|진행(?:\s*해\s*(?:줘|주세요))?|부탁(?:해|해요|드려요|합니다)?))?"   # "계속해줘", "계속 진행해줘", "계속 부탁해"
    r"\s*[.!?~]*\s*$")
# A bare "다음" · "더" · "next" · "more" (#764 K-53): the gateway's _PAGING reads them as "go on" and sends them to the product
# that answered last, which said no_match. Only as the whole sentence -- "것/거/꺼", a particle ("다음은?", "다음요", "더요",
# "다음으로"), a count and a polite ending may follow (review R805-6). This pattern never matches inside a longer sentence
# ("다음으로 큰 데이터스토어", "next hop 이 뭐야"); what such a sentence is read as is left to the older word lists beside it,
# unchanged here (vCenter's _PAGING still takes "다음 …" after a list, as on main -- review R805-2).
_BARE_NEXT = re.compile(
    r"^\s*(?:(?:네|예|응|그럼|그래서|자|좋아)[,\s]*)?"
    r"(?:다음|더|next|more)(?:\s*(?:것|거|꺼|페이지|쪽|page))?(?:은|는|도|요|으로)?(?:\s*\d+\s*(?:개|건|대|줄|행|페이지|쪽))?"
    r"(?:\s*(?:(?:보여|알려)\s*(?:줘|주세요|줄래|볼래)?|줘|주세요|부탁(?:해|해요|드려요|합니다)?|please))?"
    r"\s*[.!?~]*\s*$", re.I)


def asks_for_rest(request: str) -> bool:
    """Is this "show me the rest of what you just showed me"?"""
    text = (request or "").lower()
    if any(w in text for w in _CONTINUE) and len(text) < 40:
        return True
    return bool(_BARE_CONTINUE.match(request or "") or _BARE_NEXT.match(request or ""))


# One number per remembered list, for the mark the conversation ledger tells two lists apart by (PageMemory._mark).
_LIST_MARKS = itertools.count(1)


class PageMemory:
    """The last list answer, so the next page can be served without a
    question of its own. Global on purpose: Private AI Services opens a new
    MCP session every turn, so a per-session key would forget every time.
    """

    def __init__(self, ttl: float = 600.0) -> None:
        self.ttl = ttl
        self._lock = threading.Lock()
        self._rows: List[Dict[str, Any]] = []
        self._columns: List[str] = []
        self._offset = 0
        self._stamp = 0.0
        self._envelope: Dict[str, Any] = {}
        self._keep: Tuple[str, ...] = ()
        # 대화 원장(W-779, turn_context)이 읽는 값. _mark: 지금 기억한 목록의 표식 -- 기억할 때마다 새 값이라, 같은 줄 수의
        # 다른 목록과도 갈린다. 이 기억을 바꾸는 세 곳(remember·move_to·next_page)은 바꾼 뒤의 값을 그 맥락의 호출에
        # 알린다(_tell) -- 프로세스 전체로 세지 않는다(#1080 QA P2-1).
        # What the conversation ledger reads (W-779, turn_context). _mark: which list is remembered -- a new value at
        # every remember(), so another list of the same length is another list. The three places that change this
        # memory tell the call of their own context what it holds after the change (_tell); nothing is counted for the
        # whole process (#1080 QA P2-1).
        self._mark = ""

    def remember(self, columns: Sequence[str], rows: Sequence[Dict[str, Any]],
                 shown: int, envelope: Dict[str, Any], keep: Sequence[str] = ()) -> None:
        """Record a list answer and how much of it was shown. `keep`: the columns its table sheds last, so the next
        pages are cut the way the first one was (#745 Q745-1)."""
        with self._lock:
            self._columns = list(columns)
            self._rows = list(rows)
            self._offset = shown
            self._envelope = dict(envelope)
            self._keep = tuple(keep or ())
            self._stamp = time.time()
            self._mark = f"{self._stamp:.3f}#{next(_LIST_MARKS)}"
            self._tell()

    def _held(self) -> Tuple[str, int, int]:
        return (self._mark, self._offset, len(self._rows)) if self._rows else ("", 0, 0)

    def _tell(self) -> None:
        """Called with the lock held, after a change: the list fields as they now stand, to the call this runs in."""
        turn_context.note_write(dict(zip(turn_context.FOLLOW_GROUPS["rest"], self._held())))

    def follow(self) -> Tuple[str, int, int]:
        """(the remembered list's mark, the rows shown, the rows it has); ("", 0, 0) when no list is remembered. Not cut
        by the TTL: the ledger row has its own time."""
        with self._lock:
            return self._held()

    def live(self) -> bool:
        """Whether next_page would still serve from this memory: a list is remembered and it is not older than the TTL."""
        with self._lock:
            return bool(self._rows) and time.time() - self._stamp <= self.ttl

    def read_from(self, mark: str, shown: int) -> None:
        """Read (W-779, NSX step 3): the ledger says which list the user was last shown and how far (`mark`, `shown`).
        The rows are not in the ledger -- only this process has them. If the list held here is that list, it is
        continued from where the user stopped; if it is another one (an answer the gateway asked for and dropped
        remembered it), or the ledger has none, there is no list to continue and the one held is let go. Not a write of
        the call's: nothing is told, and the time the list was remembered stays (the TTL counts from it)."""
        with self._lock:
            if mark and mark == self._mark and self._rows:
                self._offset = max(0, min(int(shown), len(self._rows)))
                return
            self._rows, self._columns, self._offset = [], [], 0
            self._envelope, self._keep, self._mark = {}, (), ""

    def keep(self) -> Tuple[str, ...]:
        """The columns the remembered table sheds last (empty when none)."""
        with self._lock:
            return self._keep

    def move_to(self, offset: int) -> None:
        """The next page starts at `offset`: the table was cut to the wire cap after the page was chosen, and the rows
        it did not show are the next page's first (#745 Q745-2)."""
        with self._lock:
            self._offset = max(0, min(offset, len(self._rows)))
            self._stamp = time.time()
            self._tell()

    def envelope(self) -> Dict[str, Any]:
        """The remembered answer's envelope (empty when nothing is remembered)."""
        with self._lock:
            return dict(self._envelope)

    def next_page(self, page_rows: int) -> Optional[Tuple[List[str], List[Dict[str, Any]], int, int, Dict[str, Any]]]:
        """The next slice, or None when nothing is remembered or it expired.

        Returns:
            (columns, page, start, total, envelope).
        """
        with self._lock:
            if not self._rows or time.time() - self._stamp > self.ttl:
                return None
            if self._offset >= len(self._rows):
                return self._columns, [], self._offset, len(self._rows), dict(self._envelope)
            start = self._offset
            page = self._rows[start:start + page_rows]
            self._offset = start + len(page)
            self._stamp = time.time()
            self._tell()
            return self._columns, page, start, len(self._rows), dict(self._envelope)


# ASCII only inside the name, and a Korean particle may follow it directly:
# "bvx-dev과" names bvx-dev (\w would swallow the 과; 2026-10-16).
_NAME_TOKEN = re.compile(r"(?<![A-Za-z0-9_가-힣])([A-Za-z][A-Za-z0-9.]*[-_][A-Za-z0-9.\-_]*"
                         r"|[A-Za-z][A-Za-z0-9]*\d[A-Za-z0-9]*)(?![A-Za-z0-9_])")
_NOT_A_NAME = {"tier-0", "tier-1", "tier0", "tier1", "t0", "t1", "ip-pool",
               "ip-pools", "read-only", "e-mail", "show-me", "edge-cluster",
               "edge-node", "tier-0s", "tier-1s", "nsx-t", "vlan", "vni",
               # A mode or a property is what the sentence asks ABOUT, never the object it asks for.
               # "security-only 모드인 호스트 있어?" answered "'security-only' 이름의 호스트 스위치(은)는
               # 없습니다" while the same data says one switch carries the marker -- a false "없음" on a
               # security question, which rule 1 forbids (admin QA, 2026-11-02). The spaced spelling
               # ("security only") already worked, so only the hyphenated ones were caught.
               "security-only", "securityonly", "active-standby", "active-active", "non-preemptive",
               "preemptive", "vlan-backed", "overlay-backed", "ens-interrupt", "ens-i", "standby-relocation",
               "pre-emptive", "a-a", "a-s", "in-band", "out-of-band", "multi-tep", "single-tep",
               # Feature names the segment rule below cannot catch -- a digit (L2, L7) or a segment common in real names (edge) (#187).
               "l2-vpn", "l2vpn", "l3-vpn", "ipsec-vpn", "l2-bridge", "l7-rule", "l4-rule", "no-snat",
               "edge-only"}   # edge 는 진짜 이름에 흔해 어휘에 넣지 않는다 / edge is common in real names


# The kind nouns a sentence uses to say WHAT it asks for. A model that fills the `name`
# argument with them has named a kind, not an object: "Tier-0 게이트웨이 상태 보여줘" came
# back as "'Tier-0 게이트웨이' 이름의 Tier-0 게이트웨이(은)는 없습니다" -- a false "없음" over an
# environment that has one (159 demo rehearsal, 2026-11-03), which rule 1 forbids.
# Nouns and the modifiers that only qualify them ("엣지 노드", "IP 풀", "전송 존"): both are
# stripped from the end, one at a time, so a modifier left behind by its noun goes too.
_KIND_NOUN = re.compile(
    r"\s*(?:게이트웨이|gateways?|노드|nodes?|클러스터|clusters?|세그먼트|segments?|"
    r"스위치|switch(?:es)?|라우터|routers?|풀|pools?|정책|polic(?:y|ies)|규칙|rules?|"
    r"그룹|groups?|서비스|services?|알람|alarms?|인증서|certificates?|존|zones?|"
    r"상태|status|현황|목록|list|"
    r"엣지|edge|ip|분산|distributed|전송|transport|오버레이|overlay|논리|logical|"
    r"전체|모든|all|"
    # What a sentence calls a kind of thing without it being a gateway or a segment: "NSX 네트워크 토폴로지"
    # filled name="NSX 네트워크" and answered "없습니다" (admin QA on the demo script, 2026-11-04, #240).
    r"네트워크|network(?:s)?|매니저|manager|보안|security|방화벽|firewall|토폴로지|topology|구성도|diagram)\s*$", re.IGNORECASE)

# The product a sentence is ABOUT is never the object it asks for: after the kind nouns are stripped,
# "NSX 세그먼트" leaves "NSX", "NSX 네트워크" leaves "NSX". Only this check reads the set -- the sentence
# reader's _NOT_A_NAME (hyphenated tokens) stays as it was.
_PRODUCT_WORDS = {"nsx", "nsx-t", "vcf", "vsphere", "vcenter", "vmware", "broadcom"}


def is_kind_not_name(given: str) -> bool:
    """True when the `name` argument only names a KIND of object.

    The kind nouns are stripped from the end one at a time ("Tier-0 게이트웨이 상태" ->
    "Tier-0"); what is left decides. A real name that merely contains a kind word
    ("tier-0-prod", "EC-01 엣지 클러스터") keeps its own part and stays a name.
    """
    text = (given or "").strip()
    if not text:
        return False
    while True:
        shorter = _KIND_NOUN.sub("", text)
        if shorter == text:
            break
        text = shorter.strip()
    if not text:
        return True
    if text.lower() in _NOT_A_NAME:
        return True
    words = text.lower().split()
    return bool(words) and all(w in _PRODUCT_WORDS or w in _NOT_A_NAME for w in words)


# Hyphenated compounds of plain words with no digit and a known mode/feature word are modes too, wherever they stand:
# "No-SNAT 규칙 있어?", "inter-SR 라우팅", "L2-VPN 세션", "multi-tier 앱".
# 모든 마디가 모드 어휘 안에 있어야 모드다 -- 마디 하나만 보면 web-tier·corp-vpn·edge-ha 같은 진짜 이름이 지워져 이름 필터
# 없이 목록 전체가 나갔다(A 리뷰 #367). 어휘 밖의 모드는 예전처럼 이름으로 읽힌다 -- main 보다 더 틀리지는 않는다.
# Every segment must be a mode word: one matching segment erased real names like web-tier (A's review on #367).
_MODE_SEGMENTS = frozenset("""snat dnat nat vpn only based closed open tier sr dr tep standby active preemptive backed
relocation band interrupt poll stateful stateless distributed centralized reflexive ipsec l2vpn bgp ospf ecmp bfd ha mtu
vlan overlay no non pre multi inter intra fail route policy security dual single local global in out of ens""".split())


def is_mode_word(token: str) -> bool:
    """Whether `token` is a mode/setting word rather than an object name (#187)."""
    low = (token or "").lower()
    if low in _NOT_A_NAME:
        return True
    if "-" in low and not any(ch.isdigit() for ch in low):
        return all(seg in _MODE_SEGMENTS for seg in low.split("-") if seg)
    return False


def name_in_sentence(text: str) -> str:
    """A hyphenated or numbered identifier inside the sentence ("web-01",
    "T1-PROD", "seg_app"), or "" when there is none or more than one.

    Args:
        text: The user's sentence.

    Returns:
        The one candidate name, else "".
    """
    found = [m.group(1) for m in _NAME_TOKEN.finditer(text or "")]
    found = [f for f in found if not is_mode_word(f)]
    return found[0] if len(found) == 1 else ""


def filter_by_name(rows: List[Dict[str, Any]], name: str,
                   field: str = "name") -> List[Dict[str, Any]]:
    """Rows whose `field` equals the name, else contains it (case-insensitive).

    Args:
        rows: Shaped rows.
        name: The wanted name.
        field: Which column holds the display name.

    Returns:
        The matching rows; an empty list when none match.
    """
    wanted = (name or "").strip().lower()
    if not wanted:
        return rows
    exact = [r for r in rows if str(r.get(field, "")).lower() == wanted]
    if exact:
        return exact
    return [r for r in rows if wanted in str(r.get(field, "")).lower()]


_SEVERITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}


def apply_sort_top(rows: List[Dict[str, Any]], sort: str, top: int) -> List[Dict[str, Any]]:
    """Order by "<field> asc|desc" and keep the first `top` rows.

    Args:
        rows: Shaped rows.
        sort: "field", "field desc" or "".
        top: 0 keeps every row.

    Returns:
        The ordered (and cut) rows; unknown fields leave the order alone.
    """
    out = list(rows)
    if sort:
        parts = sort.split()
        field = parts[0]
        reverse = len(parts) > 1 and parts[1].lower().startswith("desc")
        if out and any(field in r for r in out):
            def key(r):
                v = r.get(field)
                if field == "severity":
                    # Alphabetical put LOW before MEDIUM; severity has an order.
                    return (0, _SEVERITY_RANK.get(str(v or "").upper(), 9))
                if isinstance(v, (int, float)):
                    return (0, v)
                return (1, str(v or "").lower())
            # A row without the value stays last when descending too (as sort_rows); in a column of numbers a word ("-",
            # "읽지 못함") is no value either, and headed "the most rules first".
            numbers = any(isinstance(r.get(field), (int, float)) for r in out)

            def without(r):
                v = r.get(field)
                return v in (None, "") or (numbers and isinstance(v, str))
            out = sorted((r for r in out if not without(r)), key=key, reverse=reverse) + [r for r in out if without(r)]
    if top and top > 0:
        out = out[:top]
    return out


def path_id(value: Any) -> str:
    """An object's id as one segment of a URL path. NSX's own services make ids like "NLB.VIP.[kube-dns_53_UDP]", the HTTP client
    sends the brackets as they are, and the manager answers HTTP 400 "The URI is invalid" (159, 12-24)."""
    return quote(str(value), safe="!$&'()*+,;=:@")


def leaf(path: Any) -> str:
    """The last element of a policy path: "/infra/tier-1s/t1-prod" -> "t1-prod"."""
    if not path:
        return ""
    return str(path).rstrip("/").rsplit("/", 1)[-1]


def epoch_ms(value: Any) -> str:
    """An NSX millisecond timestamp as "YYYY-MM-DD HH:MM"."""
    try:
        stamp = int(value) / 1000.0
    except (TypeError, ValueError):
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(stamp))
