"""Which VMs talked the most: the sentence that asks it, the request bodies, and the two answers put together.

The API that reads it is POST /api/ni/search/groupby (VCF Operations for Networks 9.0 API guide, "Group By": the sum of
flow.totalBytes.delta.summation.bytes of Flow entities by source_ip and destination_ip; the search guide has the same by "src vm" and
"dest vm"). A flow has one source and one destination, so a VM's traffic is two groupings: the flows it began and the flows it
received. Not yet seen on a real appliance: that "source_vm" is taken as a group, so a refusal is said and never read as "no traffic".
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

BYTES = "flow.totalBytes.delta.summation.bytes"
PAGE = 100
PAGES = 10                                                 # a thousand VMs each way; past that the ranking is said not to be settled
# A reference groups by its name in the filter syntax ("host.name"); which spelling the grouping takes is tried in this order.
GROUPS = (("source_vm", "destination_vm"), ("source_vm.name", "destination_vm.name"))

_MOST = re.compile(r"많이|많은|많았|많던|가장|제일|상위|순위|순으로|최다|(?<![a-z])(?:top|most|heaviest|busiest|talkers?)(?![a-z])", re.I)
_LEAST = re.compile(r"적게|적은|적었|하위|최소|(?<![a-z])(?:least|lowest|fewest)(?![a-z])", re.I)
_WHO = re.compile(r"VM|가상\s*머신|서버|상대|누구|어디|어느|talkers?", re.I)
_OTHER_GROUP = re.compile(r"(포트|프로토콜|호스트|클러스터|세그먼트|네트워크|서브넷|대역|규칙|나라|국가|IP|시간대|(?<![a-z])(?:ports?|protocols?|hosts?|clusters?|segments?|subnets?)(?![a-z]))"
                          r"\s*(?:별|순위|상위|top|는|은|이|가|을|를)?\s*(?:\d+\s*개)?\s*(?:보여|알려|뭐|어디|목록|순|[?.!]|$)", re.I)
# "호스트별", "by port": another grouping wherever it stands.
_GROUPED_BY = re.compile(r"(포트|프로토콜|호스트|클러스터|세그먼트|네트워크|서브넷|대역|규칙|나라|국가|IP|시간대?|날짜|요일|일|앱|애플리케이션)\s*별|(?<![a-z])(?:by|per)\s+(ports?|protocols?|hosts?|clusters?|segments?|subnets?|hours?|days?)(?![a-z])", re.I)
_CONDITION = re.compile(r"(?<![a-z])(?:TCP|UDP|ICMP)(?![a-z])|차단(?:된|한)?|허용(?:된|한)?|막힌|거부(?:된|한)?|외부|내부|인터넷|같은\s*호스트|암호화된|실패한|문제|오류|에러"
                        r"|(?<![a-z])(?:blocked|denied|dropped|allowed|external|internal|internet|outbound|inbound|east[-\s]west|north[-\s]south)(?![a-z])", re.I)
_BY_COUNT = re.compile(r"(?:건수|횟수|세션\s*수|연결\s*수|번\s*수|자주)", re.I)
_HOW_MANY = re.compile(r"(?:상위|top)\s*(\d{1,2})(?!\d)|(?<!\d)(\d{1,2})\s*(?:개(?!월)|대(?![가-힣]))", re.I)
READS = ('물을 수 있는 꼴: "지난주 많이 통신한 VM", "web-01 과 가장 많이 통신한 VM", "web-01 통신 보여줘", "web-01 과 db-01 통신 지난 7일"')


def asked(text: str, named: bool) -> bool:
    """A ranking of VMs by traffic. With a VM named the sentence also has to ask who the other end is: "web-01 통신 많아?" is about web-01."""
    if not (_MOST.search(text) or _LEAST.search(text)):
        return False
    return not named or bool(_WHO.search(text) or _OTHER_GROUP.search(text) or _GROUPED_BY.search(text))


_ONE_WAY = re.compile(r"나가는|나간|들어오는|들어온|보낸|보내는|(?<!고)받은|받는|(?:으로|로|에게)\s*가는|에서\s*오는|(?<![a-z])(?:inbound|outbound|incoming|outgoing|sent|received)(?![a-z])", re.I)


def not_used(text: str, in_a_list: bool = False) -> List[str]:
    """The conditions that cut neither the sums nor the list of flows: "차단된 통신 많은 VM" ranked all of it without a word."""
    said = [m.group(0) for m in _CONDITION.finditer(text) if not (in_a_list and re.match(r"문제|오류|에러", m.group(0))) and not _ONE_WAY.fullmatch(m.group(0))]
    return list(dict.fromkeys(said)) + (["방향"] if _ONE_WAY.search(text) else [])


# "가장 많이 통신한 VM 쌍" (159, 12-29): each row was one VM. Not with a VM named: its other ends are the ranking read.
_PAIR = re.compile(r"(?<![가-힣])(?:VM\s*)?쌍(?=$|[\s?.!,]|을|를|은|는|이|가|의|별|끼리|\d|들|순)|(?<![a-z])(?:pairs?)(?![a-z])", re.I)


def not_read(text: str, named: bool = False) -> str:
    """What of a ranking question this server does not read, said instead of ranking something else; "" when it does."""
    if _LEAST.search(text):
        return "통신이 적은 순서는"
    if not named and _PAIR.search(text):
        return "서로 통신한 VM 쌍의 순위는(VM 하나씩의 통신량 순위와, 이름을 주면 그 VM 의 상대 순위만 읽음)"
    if _BY_COUNT.search(text):
        return "통신 건수 순위는(통신량 순위만 읽음)"
    m = _GROUPED_BY.search(text)
    if m:
        return f"{m.group(1) or m.group(2)} 별 통신량 순위는"
    m = _OTHER_GROUP.search(text)
    if m and not re.search(r"VM|가상\s*머신", text[m.start():], re.I):
        return f"{m.group(1)} 별 통신량 순위는"
    return ""


def how_many(text: str, cap: int) -> int:
    m = _HOW_MANY.search(text)
    return max(1, min(int(m.group(1) or m.group(2)) if m else 10, cap))


def body(group: str, flt: str, time_range: Dict[str, int]) -> Dict[str, Any]:
    of = {"field": BYTES, "aggregation_type": "SUM"}
    out = {"entity_type": "Flow", "aggregations": [of], "group_by": [group], "sort_by": [dict(of, order="DESC")],
           "time_range": time_range, "size": PAGE}
    return dict(out, filter=flt) if flt else out


class Side:
    """The sums of one direction, over the pages read. By the VM's id where the appliance gives it: two VMs can have one name."""

    def __init__(self) -> None:
        self.sums: Dict[str, float] = {}
        self.label: Dict[str, str] = {}
        self.read = self.pages = 0
        self.more = ""                                     # the cursor of the next page
        self.followed: set = set()
        self.cut = False                                   # there are VMs that were not read
        self.by_name_twice = False
        self.unread: set = set()                           # the VMs whose sum could not be read

    def add(self, answer: Any) -> bool:
        """One SearchGroupByResponse; False when it has groups and no sum could be read in any of them."""
        results = answer.get("results") if isinstance(answer, dict) else None
        if not isinstance(results, list):
            self.cut = bool(self.read)
            return False
        unread = 0
        nothing: Dict[str, str] = {}
        for g in results:
            g = g if isinstance(g, dict) else {}
            bucket = next((b for b in g.get("bucket") or [] if isinstance(b, dict)), {})
            who = bucket.get("value")
            label = who
            if isinstance(who, dict):
                label = who.get("entity_name") or who.get("name") or who.get("entity_id")
                who = who.get("entity_id") or label
            total = next((a.get("value") for a in g.get("aggregations") or [] if isinstance(a, dict)), None)
            if isinstance(total, bool) or not isinstance(total, (int, float)):
                unread += 1
                if who and str(who).lower() not in ("null", "none", "-"):
                    nothing[str(who)] = str(label)
            elif who and str(who).lower() not in ("null", "none", "-"):      # the end of a flow that is no VM has no value
                key = str(who)
                self.by_name_twice = self.by_name_twice or key in self.sums
                self.sums[key] = self.sums.get(key, 0.0) + float(total)
                self.label[key] = str(label)
        if unread and unread == len(results):
            self.cut = bool(self.read)
            return False
        self.unread |= set(nothing)
        self.label.update({k: v for k, v in nothing.items() if k not in self.label})
        self.read += len(results)
        self.pages += 1
        self.more = str(answer.get("cursor") or "") if results else ""
        buckets = answer.get("total_bucket")
        # Cardinality {"value", "is_approx"}: an approximate count can be below the real one, and ends nothing.
        known = buckets.get("value") if isinstance(buckets, dict) and not buckets.get("is_approx") else None
        exact = isinstance(known, int) and not isinstance(known, bool)
        if exact and known <= self.read:
            self.more = ""
        again = bool(self.more) and self.more in self.followed        # a cursor that comes back leads nowhere new
        if again:
            self.more = ""
        self.followed.add(self.more)
        self.cut = not self.more and (again or (known > self.read if exact else len(results) >= PAGE))
        return True


def size_text(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return ""


def merged(sent: Side, got: Side) -> List[Dict[str, Any]]:
    """A row for each VM of either direction, most first. Absent from a direction that was cut is not zero: it is below the ones read."""
    rows = []
    for who in dict.fromkeys([*sent.sums, *got.sums]):
        cells = [size_text(side.sums[who]) if who in side.sums else "못 읽음" if who in side.unread else (f"{side.read}개 밖" if side.cut else "0 B") for side in (sent, got)]
        total = sent.sums.get(who, 0.0) + got.sums.get(who, 0.0)
        rows.append({"id": who, "vm": sent.label.get(who) or got.label[who], "bytes": total,
                     "total": size_text(total) + (" 이상" if any("밖" in c or c == "못 읽음" for c in cells) else ""), "sent": cells[0], "got": cells[1]})
    return sorted(rows, key=lambda r: -r["bytes"])


def tell_apart(rows: List[Dict[str, Any]]) -> None:
    """Two VMs of one name in the table get the end of their ids."""
    names = [r["vm"] for r in rows]
    for r in rows:
        if names.count(r["vm"]) > 1 and r["id"] != r["vm"]:
            r["same"], r["vm"] = True, f"{r['vm']} (id …{r['id'].rsplit(':', 1)[-1][-8:]})"
