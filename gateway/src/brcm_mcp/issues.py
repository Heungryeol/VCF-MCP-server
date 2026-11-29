"""The fleet's main issues, from three products at once (issue #114, admin 2026-10-29).

"현재 VCF 인프라 주요 이슈를 정리해봐" reached ops_query alone: the ACTIVE alerts, tiered
(alert_tiers.py). The logs of the last week, where a fault that raised no alert still shows
(a pattern that is up tenfold against the week before), and vCenter's own triggered alarms
were not read. incident.py answers one object's cause from vCenter, Operations and Logs;
this is the same merge widened to the whole fleet and seven days.

The model still makes one call. Behind it the gateway reads, in parallel, ops_query (the
sentence as it is today -- the tiered ACTIVE list -- and the by-object summary for the
names), logs_query (the week's error candidates, every host; then one topic question per
top pattern, for its count against the week before), and vcenter_query (the triggered
alarms). Each call has a time limit and a failure says "읽지 못함" in its section; a name
seen in two or more products is put first as what to look at first. Nothing is filled in
from a guess (CLAUDE.md rules 1, 3 and 4). Mounted tool calls only, like incident.py: no
product code runs in the gateway.
"""
from __future__ import annotations

import asyncio
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from .backends import logs_topic_label
from .incident import FAILED, NOT_MOUNTED, VC_ALARM_REQUEST, Asker, Call, _after_window, _chars, _no_parens, _seconds, _tables, _col, _trim, alarm_rows
from . import incident, infra
from .vmtopo import fullest_fitting, wire_len  # noqa: F401 -- tests measure through issues.wire_len

ROUTE = "issues"

# Seconds one product call may take, and seconds the whole summary may take: a hung product must
# not hold the other two (CLAUDE.md rule 3), and the model's turn has its own clock.
CALL_TIMEOUT = _seconds("BRCM_ISSUES_TIMEOUT", 10.0)
TOTAL_BUDGET = _seconds("BRCM_ISSUES_BUDGET", 30.0)
# Tool calls at most, all products together: the fleet read, the by-object read, the alarms, the
# week's logs and the per-pattern counts (PATTERN_CALLS of them).
MAX_CALLS = 12
# Topic questions at most (QA F5): each is a week-long search on Logs; four cover the top of the table.
PATTERN_CALLS = max(0, min(int(_seconds("BRCM_ISSUES_TOPICS", 4)), MAX_CALLS - 4))
DEFAULT_PERIOD = "지난 7일"
# Topics wider than the pattern that names them (QA F4): "hostd" counts every hostd/vpxa line, "vSAN" every
# vSAN line, so their count against the week before says nothing about the pattern. Not asked, "-".
# "연결 끊김" (#261) counts every "disconnected" / "not responding" line -- dvPort and NFS ones too -- not only the host's.
BROAD_TOPICS = frozenset({"hostd", "vSAN", "스위치 포트", "메모리 부족(OOM)", "디스크·드라이브", "vmkernel", "vob 이벤트",
                          "연결 끊김"})


def enabled() -> bool:
    """BRCM_ISSUES=off keeps the shape before this merge (Operations' tiered list alone)."""
    return os.getenv("BRCM_ISSUES", "on").strip().lower() not in ("off", "0", "false", "no")


def cap() -> int:
    """The wire cap of the merged reply: the Logs cap, whose answer is the largest piece, unless
    BRCM_ISSUES_CHARS says otherwise (the same rule as incident.cap)."""
    from . import infratypo
    # Less the room a read-as line takes when the sentence came with an infrastructure name misspelt (infratypo.reserve).
    return max(1, _chars("BRCM_ISSUES_CHARS", "LOGS_MAX_RESPONSE_CHARS") - infratypo.room())


# ------------------------------------------------------------------ the sentences each product gets
# A period the sentence names: the logs window follows it ("어제 주요 이슈" reads yesterday's logs);
# without one the week is read. Operations' ACTIVE list and vCenter's alarms are the state now either way.
# A day word may carry a clock range ("어젯밤 2시~3시 사이"), handed to Logs as written: parsing it is Logs' job.
_CLOCK = r"(?:\s*(?:오전|오후|새벽|밤)?\s*\d{1,2}(?::\d{2})?\s*시?(?:\s*(?:~|부터|-|에서)\s*(?:오전|오후)?\s*\d{1,2}(?::\d{2})?\s*시?(?:\s*까지)?)?(?:\s*사이)?)?"
_PERIOD = re.compile(
    r"(?:지난|최근)\s*\d+\s*(?:일|시간|분|주|개월|달)|(?:지난|최근)\s*(?:주|달|한\s*주|한\s*달|일주일)|일주일|(?:어제|어젯밤|지난밤|오늘|그제)" + _CLOCK
    + r"|last\s+(?:\d+\s+)?(?:days?|hours?|week|month)|yesterday|today", re.I)


def period_of(request: str) -> str:
    """The period word of the sentence, or the default week."""
    m = _PERIOD.search(request or "")
    return re.sub(r"\s+", " ", m.group(0)).strip() if m else DEFAULT_PERIOD


OPS_BY_OBJECT_REQUEST = "진행 중 알림 대상별로 보여줘"      # the ACTIVE list carries no object column
# Operations' tiered ACTIVE list, whatever the user's words (QA F1): "지난 3일 문제 정리해봐" sent as it is was
# no_match, "어제 인프라 이슈 정리" yesterday's period list. The sentence test_fix1026 pins to the tiered list.
OPS_LIST_REQUEST = "현재 인프라 주요 이슈"


def logs_request(period: str) -> str:
    """logs_query's fleet-wide error analysis: "전체 N줄 중 오류 후보 M줄, 알려진 패턴 K종. 최근 7일 …"."""
    return f"{period} 오류 로그 보여줘"


def pattern_request(period: str, title: str) -> str:
    """logs_query's topic path for one pattern's title: its first line counts the topic's lines
    against the window before ("최근 7일 2건, 직전 7일 1건(2배)")."""
    return f"{period} {title} 로그"


# ------------------------------------------------------------------ reading each product's answer
def _first_line(payload: Dict[str, Any]) -> str:
    return str(payload.get("reply") or "").split("\n", 1)[0].strip()


def read_ops_list(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"head", "rows": [{"alert", "severity", "status", "start"}], "table": the table lines} from
    Operations' tiered ACTIVE list (its head says the levels and "나머지 보여줘"), or {"error"}."""
    if not isinstance(payload, dict):
        return {"error": FAILED}
    reply = str(payload.get("reply") or "")
    if payload.get("error") or not payload.get("ok") or not reply:
        return {"error": f"Operations 조회 실패({payload.get('error') or 'no answer'})"}
    head = _first_line(payload)
    if "알림" not in head and "알람" not in head:
        return {"error": "Operations 가 알림 목록을 돌려주지 않음"}
    rows = []
    table: List[str] = []
    for ln in reply.split("\n"):
        if ln.strip().startswith("|"):
            table.append(ln.strip())
    for t in _tables(reply):
        for r in t:
            alert = _col(r, "알림", "알람", "Alert")
            sev = _col(r, "심각도", "Criticality", "Severity")
            if alert and sev:
                rows.append({"alert": alert, "severity": sev.upper(), "status": _col(r, "상태", "Status"),
                             "start": _col(r, "시작", "Start", "최근", "Last"), "object": _col(r, "대상", "Object")})
    m = re.search(r"(?:ACTIVE\)|진행 중)\s*(\d+)건", head)
    return {"head": head, "rows": rows, "table": table, "total": int(m.group(1)) if m else len(rows)}


def read_ops_objects(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"rows": [{"object", "active", "top"}]} from the by-object alert summary, or {"error"}."""
    if not isinstance(payload, dict):
        return {"error": FAILED}
    reply = str(payload.get("reply") or "")
    if payload.get("error") or not payload.get("ok") or not reply:
        return {"error": f"Operations 조회 실패({payload.get('error') or 'no answer'})"}
    rows = []
    for t in _tables(reply):
        for r in t:
            obj = _col(r, "대상", "Object")
            if obj and _col(r, "건수", "Count"):
                active = _col(r, "진행 중", "Active") or _col(r, "건수", "Count")
                rows.append({"object": obj, "active": int(active) if active.isdigit() else 0,
                             "top": _col(r, "가장 많은", "Top")})
    if not rows and "0건" not in reply:
        return {"error": "Operations 가 대상별 표를 돌려주지 않음"}
    return {"rows": rows}


# "전체 0줄 중 오류 후보 0줄 (받은 로그 0줄 = 판단할 로그 없음, ...), 알려진 패턴 0종": the 0-line case explains
# itself in parentheses before the pattern count (QA F6). The parentheses -- there can be two, #635 -- are read by
# incident.coverage_parts; this is what must stand before them.
_LOGS_COUNTS = re.compile(r"전체\s*([\d,]+)줄 중 오류 후보\s*([\d,]+)줄\s*$")
# "최근 7일 12건, 직전 7일 1건(12배)", "이 구간 3건, 직전 1시간 0건", "평소 수준(직전 7일 3건)": the window
# label is one token (7일, 1시간, 30분), as logs' window_label writes it.
_BASELINE = re.compile(r"((?:최근 \S+|이 구간) ([\d,]+)건, 직전 \S+ ([\d,]+)건(?:\(([^)]+)\))?|평소 수준\(직전 \S+ ([\d,]+)건\))")
_WINDOW = re.compile(r"(\d{2}-\d{2} \d{2}:\d{2}) ~ (\d{2}-\d{2} \d{2}:\d{2}) KST \(([^)]*)\)")


# Logs' counts are read by the cause analysis's one reader of them: two copies of the same "1,775" -> 1775 could drift
# apart the way the sample reading did before #635 put it in one place (#659 G-17, review 641-7).
_int = incident._num


def read_baseline(head: str) -> Dict[str, Any]:
    """{"now", "before", "mult", "said"} from a logs first line's "평소 대비" sentence, or {}."""
    m = _BASELINE.search(head or "")
    if not m:
        return {}
    if m.group(5):
        return {"now": -1, "before": _int(m.group(5)), "mult": "", "said": m.group(1), "usual": True}
    return {"now": _int(m.group(2)), "before": _int(m.group(3)), "mult": m.group(4) or "", "said": m.group(1)}


def read_logs_fleet(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The week's error analysis as data: the coverage counts, the baseline, the pattern rows
    (pattern, severity, count, span, hosts); or {"error"}."""
    if not isinstance(payload, dict):
        return {"error": FAILED}
    reply = str(payload.get("reply") or "")
    if payload.get("error") or not reply:
        return {"error": f"Logs 조회 실패({payload.get('error') or 'no answer'})"}
    head = _first_line(payload)
    if not head.startswith("로그(Logs)"):
        return {"error": "Logs 가 오류 분석을 돌려주지 않음"}
    parts = incident.coverage_parts(head)
    cov = _LOGS_COUNTS.search(parts["before"]) if parts else None
    notes = parts["notes"] if cov else []
    win = _WINDOW.search(head)
    patterns = []
    for t in _tables(reply):
        for r in t:
            if _col(r, "패턴", "Pattern") and _col(r, "건수", "Count"):
                patterns.append({"pattern": _col(r, "패턴", "Pattern"), "severity": _col(r, "심각도", "Severity"),
                                 "count": _int(_col(r, "건수", "Count")), "span": _col(r, "처음", "First"),
                                 "hosts": _col(r, "호스트", "Hosts")})
    out = {"head": head, "window": f"{win.group(1)} ~ {win.group(2)}" if win else "", "how": win.group(3) if win else "",
           "total": _int(cov.group(1)) if cov else -1, "candidates": _int(cov.group(2)) if cov else -1,
           # One parenthesis is Logs' text as it is; two are joined, so each is still read and still said.
           "zero_why": "; ".join(notes),
           "kinds": parts["kinds"] if cov else len(patterns), "baseline": read_baseline(head),
           "patterns": patterns, "capped": "분석한 줄 안의 수" in head}
    # The whole first line, not only its parenthesis: a sample said in words this module does not know still
    # shows in the sentence after it, or in the words themselves (incident.read_sample, #635).
    out["sample"] = incident.read_sample(head)
    # What the parentheses say besides the sample ("감사 로그(audit)가 많아 timeout 단어를 빼고 다시 검색"): the
    # sampled sentence names the sample itself, and this must not go with the parenthesis it replaces.
    out["notes"] = [n for n in notes if not incident.SAMPLE_SCOPE.match(n)]
    return out


def read_sample(why: str, capped: bool = False) -> Optional[Dict[str, Any]]:
    """incident.read_sample -- one reading of Logs' wording for both merges -- for a caller that holds the
    parenthesis and the "counts within the lines read" flag apart (a dict built without read_logs_fleet)."""
    return incident.read_sample(why) or ({"partial": True, "read": -1} if capped else None)


def _sample_of(logs: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """read_logs_fleet's sample, read here for a dict that has none (a caller that built the dict itself)."""
    if "sample" in logs:
        return logs["sample"]
    return read_sample(logs.get("zero_why") or "", bool(logs.get("capped")))


def sample_words(sample: Dict[str, Any], terse: bool = False) -> str:
    """The sample as the noun of a sentence: "분석한 1,775줄(앞 1,000 + 뒤 1,000 표본)". #628: as a parenthesis
    after the count ("… 3종 (앞 1000줄과 뒤 1000줄, 1775줄만 분석)") the model dropped it and kept the count.
    `terse`: without where the lines came from -- "분석한 1,775줄 표본" still says it is a sample."""
    if sample.get("partial"):
        return "일부만 분석한 표본"
    if sample.get("read", -1) >= 0:
        return (f"분석한 {sample['read']:,}줄 표본" if terse else
                f"분석한 {sample['read']:,}줄(앞 {sample['head']:,} + 뒤 {sample['tail']:,} 표본)")
    return "분석한 표본" if terse else f"분석한 표본(앞 {sample['head']:,}줄 + 뒤 {sample['tail']:,}줄)"


def sample_short(sample: Dict[str, Any]) -> str:
    """The same scope in a few words, for a table header or a list lead: "분석한 1,775줄", "분석한 표본"."""
    return f"분석한 {sample['read']:,}줄" if sample.get("read", -1) >= 0 else "분석한 표본"


def read_logs_topic(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"baseline"} of a topic answer -- only when its first line says the count is the topic's
    ("주제 …(topic"): a title Logs knows no topic for falls back to the whole fleet's analysis,
    whose count is not the pattern's."""
    if not isinstance(payload, dict) or payload.get("error"):
        return {"error": FAILED}
    head = _first_line(payload)
    if not head.startswith("로그(Logs)") or "(topic" not in head:
        return {"error": "주제 아님"}
    return {"baseline": read_baseline(head)}


def read_vc_alarms(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"rows": [{"alarm", "entity", "status", "time"}], "head"} from vCenter's own alarm answer, or {"error"}.
    The rows come from incident.alarm_rows (English keys or VC_TABLE_LABELS=ko labels alike)."""
    if not isinstance(payload, dict):
        return {"error": FAILED}
    head = str(payload.get("headline") or "")
    if "트리거된" not in head or (payload.get("used") or {}).get("source") != "vsphere-sdk":
        return {"error": "vCenter 가 알람 표를 돌려주지 않음" + (f"({payload.get('error')})" if payload.get("error") else "")}
    return {"head": head, "rows": alarm_rows(payload)}


NSX_ALARM_REQUEST = "NSX 알람 보여줘"
_NSX_ROWS = re.compile(r"(?:all\s+(\d+)|(\d+)\s+of\s+(\d+))\s+rows")


def read_nsx_alarms(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"rows": [{"severity", "feature", "event", "node", "last_reported", "status"}], "total", "head"} from nsx_query's alarm list, or {"error"}.
    `total` is the rows the answer says match when it shows only a page of them, else the rows read."""
    if not isinstance(payload, dict):
        return {"error": FAILED}
    data = payload.get("data")
    if (payload.get("used") or {}).get("query") != "alarms" or not isinstance(data, dict) or not data.get("table"):
        return {"error": "NSX 가 알람 표를 돌려주지 않음" + (f"({payload.get('error')})" if payload.get("error") else "")}
    tables = _tables(str(data["table"]))
    rows = [{str(k).strip().lower(): v for k, v in r.items()} for r in tables[0]] if tables else []
    seen = _NSX_ROWS.search(str(data.get("_note") or ""))
    total = int(seen.group(3)) if seen and seen.group(3) else len(rows)
    return {"head": str(payload.get("headline") or ""), "rows": rows, "total": total}


# ------------------------------------------------------------------ the names seen in two products
_IPV4 = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")


def short(name: str) -> str:
    """esx11.rainbow.lab, esx11 and ESX11 are one host: the first label, lower-case."""
    name = (name or "").strip().lower()
    if not name or _IPV4.match(name):
        return name
    return name.split(".", 1)[0]


def _hosts_of(cell: str) -> List[str]:
    """The names in a logs hosts cell ("esx08, esx11 외 3대(+3 more)")."""
    out = []
    for part in re.split(r",", re.sub(r"\s*외 \d+대\([^)]*\)", "", cell or "")):
        part = part.strip()
        if part and part != "-":
            out.append(part)
    return out


def overlaps(ops_objects: Dict[str, Any], logs: Dict[str, Any], alarms: Dict[str, Any],
             critical: Optional[set] = None) -> List[Dict[str, Any]]:
    """Names seen in two or more products, the most sources first -- among equals the one under a
    CRITICAL Operations alert (`critical`: the alert names of the tiered list's rows), then one under a
    red vCenter alarm (QA F6) -- with what each product says about them."""
    seen: Dict[str, Dict[str, Any]] = {}
    critical = critical or set()
    red = {short(r["entity"]) for r in alarms.get("rows") or [] if str(r.get("status", "")).lower() == "red"}

    def add(name: str, source: str, what: str):
        key = short(name)
        if not key:
            return
        entry = seen.setdefault(key, {"name": name, "sources": {}})
        if len(name) > len(entry["name"]):
            entry["name"] = name           # the full name over a short one (esx11.rainbow.lab over esx11)
        entry["sources"].setdefault(source, what)

    for r in ops_objects.get("rows") or []:
        if r.get("active", 0) > 0:
            add(r["object"], "ops", r.get("top") or "알림")
    for p in logs.get("patterns") or []:
        for h in _hosts_of(p.get("hosts", "")):
            add(h, "logs", p["pattern"])
    for r in alarms.get("rows") or []:
        add(r["entity"], "vcenter", r["alarm"])
    out = [e for e in seen.values() if len(e["sources"]) >= 2]
    out.sort(key=lambda e: (-len(e["sources"]), 0 if e["sources"].get("ops") in critical else 1,
                            0 if short(e["name"]) in red else 1, e["name"]))
    return out


def _said(entry: Dict[str, Any], n: int = 50) -> str:
    labels = {"ops": "Ops 알림", "logs": "로그", "vcenter": "vCenter 알람"}
    return " + ".join(f"{labels[s]} {_trim(w, n)}" for s, w in entry["sources"].items())


# ------------------------------------------------------------------ the merged reply
def _before_cell(b: Dict[str, Any]) -> str:
    if not b:
        return "-"
    # The verdict leads and the topic's raw count follows: the 10-29 run put "1364964 (평소 수준)" beside a
    # pattern seen once in the sample, and the number read as the pattern's. It is the topic's lines in
    # the window before -- the whole fleet's "포트 링크" chatter -- which only the ratio makes sense of.
    if b.get("usual"):
        return f"평소 수준 (직전 {b['before']:,})"
    if b.get("before", 0) == 0 and b.get("now", 0) > 0:
        return "새로 (직전 0)"
    return (f"{b['mult']} " if b.get("mult") else "") + f"(직전 {b['before']:,})"


def _ops_section(mounted: Dict[str, bool], ops: Dict[str, Any], ops_rows: int, terse: bool) -> List[str]:
    """Operations' tiered ACTIVE list: its head line and its own table, cut to `ops_rows` rows."""
    out = ["", "1. 진행 중 알림(Operations)"]
    if not mounted.get("ops"):
        out.append(f"- Operations 가 {NOT_MOUNTED}.")
    elif "head" in ops:
        # Terse: the English glosses in parentheses go ("(showing 3 of 3)"); the counts and the paging hint stay.
        out.append("- " + (_no_parens(ops["head"]) if terse else ops["head"]))
        table = ops.get("table") or []
        if table and ops_rows < len(table) - 2:
            table = table[: 2 + ops_rows] if ops_rows > 0 else []
            out.append(f"- (표 {ops_rows}/{len(ops.get('table') or []) - 2}행 표시)" if ops_rows > 0 else
                       "- (표는 상한에 밀려 생략; '알림 보여줘' 로 다시)")
        out += table
    else:
        out.append(f"- Operations 가 {ops.get('error', FAILED)}.")
    return out


def _none_found(logs: Dict[str, Any], period: str) -> List[str]:
    """The "no known pattern" answer, as a one-row table (issue #296, 159 11-05).

    First it was a sentence inside the head line: the model rewrote the head line and "1846줄만 분석" went
    with it, so 734,747,290 lines read as "알려진 오류 패턴은 발견되지 않았습니다". Then the sentence itself carried the
    scope (#298) -- and the 16:09 run showed the model rewrites or drops a prose line whole (1 copy in 3; once the
    entire section was gone). What survived all three runs were the tables: the model copies a table row for row
    and rewrites prose. So the answer is a table whose cells say what was read and what was found.

    Left as it was: no lines received (said once in the head line, QA F6) and a head line of another shape."""
    zero_why = logs.get("zero_why") or ""
    sample = _sample_of(logs)
    # A sample read in a head line of another shape still says how much was read (#659 G-16): "- 알려진 오류 패턴 없음."
    # alone read as the whole window having none.
    if "받은 로그 0줄" in zero_why or (logs.get("candidates", -1) < 0 and not sample):
        return ["- 알려진 오류 패턴 없음."]
    total = logs.get("total", -1)
    of_all = f"전체 {total:,}줄 중 " if total >= 0 else ""
    if sample and sample.get("partial"):
        # A partial read of unknown size (the audit-filled fetch): "전체 N줄" in this cell said all of it was read.
        cell = of_all + "일부(표본)"
    elif sample:
        scope = f"앞 {sample['head']}줄과 뒤 {sample['tail']}줄"
        cell = of_all + (f"{sample['read']:,}줄 ({scope})" if sample["read"] >= 0 else scope)
    else:
        cell = f"전체 {total:,}줄" if total >= 0 else "-"
    return ["| 기간 | 분석한 줄 | 알려진 오류 패턴 |", "|---|---|---|",
            f"| {period} | {cell} | 0종 (없음) |"]


def _logs_section(period: str, mounted: Dict[str, bool], logs: Dict[str, Any], topics: Dict[str, Dict[str, Any]],
                  logs_rows: int, terse: bool) -> List[str]:
    """The period's error analysis: the coverage and baseline line, then the pattern table (`logs_rows`
    rows, the topic count beside each) or, with no rows, the patterns named in one line."""
    word_n = 30 if terse else 50
    out = ["", f"2. {period} 로그(Logs)"]
    if not mounted.get("logs"):
        out.append(f"- Logs 가 {NOT_MOUNTED}.")
        return out
    if "patterns" not in logs:
        out.append(f"- Logs 가 {logs.get('error', FAILED)}.")
        return out
    sample = _sample_of(logs)
    # A first line of another shape is said in Logs' own words below; its counts are not this module's to reword.
    counted = logs.get("candidates", -1) >= 0
    b = logs.get("baseline") or {}
    if sample and counted:
        # A sampled read (#628, #296): the scope is the noun the pattern count hangs on, not a parenthesis after
        # it. The model copied "알려진 패턴 N종" and left "(…1775줄만 분석)" behind (159 11-05, and 11-14 on the
        # newest instructions) -- so every clause with a count here names what the count is of ("전체" or
        # "분석한 …"), and a clause copied alone is still true. The terse shape keeps it: it is the claim's subject.
        line = f"- 전체 {logs['total']:,}줄 중 {sample_words(sample, terse)}에서 알려진 오류 패턴 {logs['kinds']}종"
        if sample.get("partial") and logs.get("zero_why") and not terse:
            line += f" ({_trim(logs['zero_why'], 120)})"       # why it was partial, in Logs' words
        if terse and not logs["patterns"] and "받은 로그 0줄" not in (logs.get("zero_why") or ""):
            # The smallest shape with no pattern: the one-row table below is the claim and carries the scope in
            # its own cells, so the sentence is not said twice (it cost the last chip at a 1,000 cap).
            line = "-"
        else:
            line += ";"
        # The candidates and their baseline are the store's own counts over the whole window, not the sample's:
        # their clause says so, apart from the pattern count's.
        line += f" 전체 오류 후보 {logs['candidates']:,}줄"
        said = "; ".join(logs.get("notes") or [])
        if said and not sample.get("partial") and not terse:
            # What Logs said of the search besides the sample (it left a word out and searched again, #635):
            # that is about the candidates, so it stays with their count. A partial read says it above.
            line += f"({_trim(said, 120)})"
        if b.get("usual"):
            line += f"은 직전 기간 대비 평소 수준(직전 {b['before']:,}건)"
        elif b and b.get("before", 0) == 0:
            line += "은 직전 기간 0건(이번 기간에 새로 나타남)"
        elif b:
            line += f"은 직전 기간 {b['before']:,}건 대비" + (f" {b['mult']}" if b.get("mult") else "")
    else:
        if logs.get("candidates", -1) >= 0:
            line = f"- 오류 후보 {logs['candidates']}줄(전체 {logs['total']}줄), 알려진 패턴 {logs['kinds']}종"
            if logs.get("zero_why") and not terse:
                line += f" ({_trim(logs['zero_why'], 120)})"
        elif sample:
            # A first line of another shape that still says it is a sample (#635): Logs' own words, with the
            # scope put before its pattern count where there is one, else before the whole line. Nothing is
            # added after it -- the line already has its baseline and its "counts within" sentence, and saying
            # them again gave "….; 직전 기간 1건 대비 313배. 표의 건수는 …".
            said = _after_window(logs["head"]).rstrip(". ")
            scoped = incident.scoped_coverage(said)
            line = "- " + (scoped if scoped != said else f"{sample_words(sample, terse)}의 결과 -- {said}")
            b = {}
        else:
            # A first line of another shape: said whole after its window, the window not repeated (QA F6).
            line = "- " + _after_window(logs["head"])
        if b.get("usual"):
            line += f"; 직전 기간 대비 평소 수준(직전 {b['before']}건)"
        elif b and b.get("before", 0) == 0:
            line += "; 직전 기간 0건(이번 기간에 새로 나타남)"
        elif b:
            line += f"; 직전 기간 {b['before']}건 대비" + (f" {b['mult']}" if b.get("mult") else "")
    if logs.get("window") and not terse and logs.get("candidates", -1) >= 0:
        line += f" ({logs['window']} KST)"
    # One full stop: a head line of another shape already ends with one ("알려진 패턴 0종..", #659 G-16).
    out.append(line.rstrip(".") + ".")
    pats = logs["patterns"]
    if pats and logs_rows > 0:
        # The count column names its scope when sampled: the model copies a table header and rows as they are (#296).
        out.append(f"| 패턴 | {sample_short(sample) + ' 중 건수' if sample else '건수'} | 직전 기간(주제 기준) | 호스트 | 마지막 발생 |")
        out.append("|---|---|---|---|---|")
        for p in pats[:logs_rows]:
            last = (p.get("span") or "-").split("~")[-1].strip()
            out.append(f"| {_trim(p['pattern'], 40)} | {p['count']} | "
                       f"{_before_cell((topics.get(p['pattern']) or {}).get('baseline') or {})} | "
                       f"{_trim(p.get('hosts') or '-', 30)} | {last} |")
        # Of the kinds the line above counted, not of the rows Logs' table kept: "알려진 오류 패턴 6종" over
        # "(…패턴 3종 중 2종 표시)" did not add up when Logs' own table was cut to three rows (review 641-2).
        kinds, shown = max(logs.get("kinds") or 0, len(pats)), min(logs_rows, len(pats))
        if kinds > shown:
            out.append(f"- ({sample_short(sample)}의 패턴 {kinds}종 중 {shown}종 표시)" if sample else
                       f"- (패턴 {shown}/{kinds}종 표시)")
        if not terse:
            # The column is the topic's count, not the pattern's, and a "-" means not asked (QA F4, F6).
            out.append("- 직전 기간 열은 패턴의 주제 낱말이 든 줄 수를 직전 같은 길이 기간과 견준 것(괄호는 그때의 줄 수); '-' 는 세지 않음.")
    elif pats:
        n = 2 if terse else 3
        # "외 N종" against the count the line above gave (#635): Logs' own table can hold fewer rows than the
        # kinds its first line counts (its cap), and "패턴 6종" over "… 외 1종" under three names did not add up.
        rest = max(logs.get("kinds") or 0, len(pats)) - min(n, len(pats))
        out.append(f"- {sample_short(sample) + ' 안의 패턴' if sample else '패턴'}: " + ", ".join(f"{_trim(p['pattern'], word_n)} {p['count']}건" for p in pats[:n])
                   + (f" 외 {rest}종" if rest > 0 else "") + ".")
    else:
        out += _none_found(logs, period)
    return out


def _vc_section(mounted: Dict[str, bool], alarms: Dict[str, Any], vc_rows: int, terse: bool) -> List[str]:
    """vCenter's own triggered alarms, `vc_rows` of them with the object each fired on."""
    out = ["", "3. vCenter 알람(트리거됨)"]
    if not mounted.get("vcenter"):
        out.append(f"- vCenter 가 {NOT_MOUNTED}.")
    elif "rows" in alarms:
        if not alarms["rows"]:
            out.append("- 트리거된 알람 없음(vCenter 의 triggeredAlarmState).")
        else:
            out.append("- " + (_no_parens(alarms["head"]) if terse else alarms["head"]))
            for r in alarms["rows"][:vc_rows]:
                out.append(f"  - {r['alarm']} -- {r['entity']} ({r['status']}"
                           + (f", {r['time']}" if r.get("time") and not terse else "") + ")")
            if len(alarms["rows"]) > vc_rows > 0:
                out.append(f"  - (알람 {vc_rows}/{len(alarms['rows'])}개 표시)")
    else:
        out.append(f"- vCenter 가 {alarms.get('error', FAILED)}.")
    return out


def _overlap_section(ops_objects: Dict[str, Any], logs: Dict[str, Any], alarms: Dict[str, Any],
                     found: List[Dict[str, Any]], terse: bool) -> List[str]:
    """The names seen in two or more products, or why there are none (a product that was not read)."""
    out = ["", "4. 겹치는 대상"]
    if found:
        for e in found[: 2 if terse else 4]:
            out.append(f"- {e['name']}: {_said(e, 30 if terse else 50)}")
    else:
        unread = [k for k, v in (("Operations", ops_objects), ("Logs", logs), ("vCenter", alarms)) if "error" in v]
        out.append("- 둘 이상의 제품에서 함께 보이는 대상 없음" + (f" (읽지 못한 제품: {', '.join(unread)})" if unread else "") + ".")
    return out


def compose(request: str, period: str, mounted: Dict[str, bool], ops: Dict[str, Any], ops_objects: Dict[str, Any],
            logs: Dict[str, Any], topics: Dict[str, Dict[str, Any]], alarms: Dict[str, Any],
            found: List[Dict[str, Any]], logs_rows: int = 8, vc_rows: int = 5, ops_rows: int = 99,
            terse: bool = False, title: str = "VCF 인프라", lead: str = "") -> str:
    """The reply text: four sections, each product's own answer read as data; a product that was
    not read says so in one line (never an empty section). `terse`: the smallest shape -- short
    head lines, two overlaps, the patterns named in one line. `title`: whose issues, when the sentence chose one
    of several infrastructures (run_one). `lead`: a line put first, which the cap ladder sizes with the rest -- the
    answer to "괜찮아?" (statefine.py), whose first sentence is the one a small model copies."""
    # Terse, the lead keeps its verdict and drops its pointer to what follows (" 아래는 …").
    out = ([lead.split(" 아래는 ")[0] if terse else lead] if lead else []) + [f"{title} 주요 이슈(Operations·Logs·vCenter)" if terse else
           f"{title} 주요 이슈 -- Operations 진행 중 알림 + {period} 로그 + vCenter 트리거된 알람을 한 번에 읽은 답입니다."]
    if found and terse:
        out.append(f"가장 먼저 볼 것: {found[0]['name']} (4절).")
    elif found:
        top = found[0]
        out.append(f"가장 먼저 볼 것: {top['name']} -- {_said(top, 50)}."
                   + (f" 그 밖에 둘 이상에서 보이는 대상: {', '.join(e['name'] for e in found[1:4])}." if len(found) > 1 else ""))
    out += _ops_section(mounted, ops, ops_rows, terse)
    out += _logs_section(period, mounted, logs, topics, logs_rows, terse)
    out += _vc_section(mounted, alarms, vc_rows, terse)
    out += _overlap_section(ops_objects, logs, alarms, found, terse)
    return "\n".join(out)


def critical_alerts(ops: Dict[str, Any]) -> set:
    """The alert names at CRITICAL in the tiered list: what ranks an overlap first and what the "왜 RED"
    chip is offered for -- one definition so the two agree."""
    return {r["alert"] for r in ops.get("rows") or [] if r.get("severity") == "CRITICAL"}


# What to look at next for the most severe alert, by the words in its name (#412, 2026-11-10): the chips used to
# be the same three whatever the table said ("나머지 보여줘", the biggest log pattern), and the user asked "so what
# do I do about THAT alert?". Each chip is a sentence a product already answers -- checked against the routes,
# not guessed: the vMotion/MTU one is vcenter's host_vmk fleet query, the datastore one its space-user table.
# The object name is the bare one ("vSAN Cluster(ks-mgmt-cl01)" -> "ks-mgmt-cl01").
_ALERT_NEXT: Tuple[Tuple["re.Pattern[str]", Tuple[str, ...]], ...] = (
    (re.compile(r"vmotion|mtu|ping test|vmkernel", re.I),
     ("{obj} {service} VMkernel MTU 보여줘",)),
    # Only when the alert or its object KIND is a datastore: "disk space"/"capacity" alerts also sit on VMs, hosts and
    # clusters, and "<VM> 용량 많이 쓰는 VM 보여줘" asks the datastore route about a name that is not one (review of #422).
    (re.compile(r"datastore|데이터스토어", re.I),
     ("{obj} 용량 많이 쓰는 VM 보여줘",)),
    (re.compile(r"password|비밀번호|certificate|인증서|expire", re.I),
     ("{alert} 알림이 떠",)),              # the alarm name told as a symptom: the kb symptom route opens its KB
)
_OBJECT_IN_PARENS = re.compile(r"\(([^()]+)\)\s*$")
# vcenter's asks_datastore_space_users answers False for any sentence with these words (a host/cluster question), so a
# datastore called "ks-mgmt-cluster-ds01" gets no space chip rather than a chip that misses its own route.
_SPACE_ROUTE_BLOCK = re.compile(r"호스트|클러스터|host|cluster", re.I)
# The VMkernel service the alert names, in vcenter's own words for its VMkernel table (vim_client._VMK_SERVICE_ASK,
# A's #427: the table keeps the adapters of every service the sentence names). Read from the ALERT's name, not the
# object's -- "…adapters with vMotion traffic enabled" on "vSAN Cluster(ks-mgmt-cl01)" is a vMotion problem.
_VMK_SERVICES = (("vmotion", "vMotion"), ("vsan", "vSAN"), ("management", "관리"))


def _vmk_service(alert: str) -> str:
    low = (alert or "").lower()
    for word, label in _VMK_SERVICES:
        if word in low:
            return label
    return "vMotion"


def alert_chips(alert: str, obj: str) -> List[str]:
    """The next questions for one alert: by its name's words, with its object's bare name. Empty when the
    name says nothing a product has a specific route for -- the generic colour question ("이 왜 RED 상태야?")
    is offered below, after the overlap chip, as before."""
    name = obj or ""
    kind = ""                                   # "Datastore(esx09-ds-bay8)" -> kind "Datastore", name "esx09-ds-bay8"
    m = _OBJECT_IN_PARENS.search(name)
    if m:
        kind = name[:m.start()]
        name = m.group(1)
    name = name.strip()
    for pattern, chips in _ALERT_NEXT:
        if pattern.search(f"{alert or ''} {kind}"):
            return [c.format(obj=name, alert=(alert or "").strip().rstrip("."), service=_vmk_service(alert)) for c in chips
                    if ("{obj}" not in c or name)
                    and not ("용량" in c and _SPACE_ROUTE_BLOCK.search(name))]
    return []


# How many alert chips lead the list: two leaves room for the log pattern and the overlapping object within four.
LEAD_CHIPS = 2


def lead_chips(ops: Dict[str, Any], most: int = LEAD_CHIPS) -> List[str]:
    """The next questions for the CRITICAL alerts, in the table's own order, skipping an alert whose name
    offers nothing specific. 159, 2026-11-10 14:36: the first CRITICAL row was "Guest OS CPU queue has
    reached a critical level" on ks-vro -- no chip of its own -- and reading only that row left the vMotion
    ping failure and the full datastore right under it with no chip, which is what #412 was filed for. Two
    ping-test alerts on one cluster give the same sentence once."""
    out: List[str] = []
    for r in ops.get("rows") or []:
        if r.get("severity") != "CRITICAL" or not r.get("alert"):
            continue
        for chip in alert_chips(r["alert"], r.get("object") or ""):
            if chip not in out:
                out.append(chip)
        if len(out) >= most:
            break
    return out[:most]


def followups(ops: Dict[str, Any], ops_objects: Dict[str, Any], logs: Dict[str, Any],
              topics: Dict[str, Dict[str, Any]], found: List[Dict[str, Any]], period: str) -> List[str]:
    """Chips, most severe alerts first (#412): what to look at next for the CRITICAL alerts the table leads
    with (lead_chips, at most two), then the biggest pattern among those Logs reads as a topic (its own log question answers it,
    QA F3; by count, QA F4), the object to ask about, and Operations' next alert level. At most four."""
    out: List[str] = lead_chips(ops)
    pats = [p for p in logs.get("patterns") or [] if p["pattern"] in topics]
    if pats:
        best = max(pats, key=lambda p: p["count"])
        out.append(f"{best['pattern']} 로그 보여줘")
    elif "patterns" in logs:
        out.append(logs_request(period))
    if found:
        out.append(f"{found[0]['name']} 왜 문제야?")
    else:
        # An Operations object under a CRITICAL alert: the fleet summary's own chip wording, which
        # the incident analysis answers for a host and Operations' colour reason for the rest.
        critical = critical_alerts(ops)
        for r in ops_objects.get("rows") or []:
            if r.get("top") in critical:
                out.append(f"{r['object']} 이 왜 RED 상태야?")
                break
    if "head" in ops:
        # Only after Operations' own list answered: the phrase pages that list (QA F1, F6).
        out.append("나머지 보여줘")      # Operations' own paging phrase: "나머지 알림 보여줘" is a new list, not the next level
    # No chip twice (the alert's object may also be the overlap), and at most four so the reply stays short.
    seen: List[str] = []
    for chip in out:
        if chip not in seen:
            seen.append(chip)
    return seen[:4]


def build(request: str, period: str, mounted: Dict[str, bool], ops: Dict[str, Any], ops_objects: Dict[str, Any],
          logs: Dict[str, Any], topics: Dict[str, Dict[str, Any]], alarms: Dict[str, Any], read: Dict[str, str],
          limit: Optional[int] = None, used: Optional[Dict[str, Any]] = None, **titled: str) -> Dict[str, Any]:
    """The payload the model gets, within the cap: the fullest shape that fits. Past the cap the log
    table loses rows first, then the vCenter alarms, then the log table altogether (issue #114), then
    Operations' own table and the long lines; the chips go before any section does. `used`: more of `used` (the
    verdict, statefine.py), in the payload before it is measured against the cap."""
    limit = limit or cap()
    found = overlaps(ops_objects, logs, alarms, critical_alerts(ops))
    base = {"status": "ok", "ok": True,
            "note": ("Operations, Logs and vCenter read in one call; print `reply` as is, add no cause of your "
                     "own; its tables stay tables, every row. A section that says 읽지 못함 was not read: do not fill it in."),
            "used": {"source": "gateway-issues", "read": read, "period": period, **(used or {})}}
    # (log table rows, vCenter alarm rows, Operations table rows, terse)
    levels = [(8, 5, 99, False), (5, 5, 99, False), (3, 5, 99, False), (3, 2, 99, False), (3, 1, 99, False),
              (0, 1, 99, False), (0, 1, 3, False), (0, 1, 2, True), (0, 1, 1, True), (0, 0, 0, True)]
    # The fullest shape that fits; past every size, the smallest (its reply still answers).
    replies = (compose(request, period, mounted, ops, ops_objects, logs, topics, alarms, found,
                       logs_rows, vc_rows, ops_rows, terse, **titled)
               for logs_rows, vc_rows, ops_rows, terse in levels)
    out = fullest_fitting(base, replies, followups(ops, ops_objects, logs, topics, found, period), limit)
    # The severity pie and the two gantts (alerts, log pattern spans) when they fit under the cap with
    # the sections; otherwise as chips that draw each alone (charts.py, admin 10-29).
    from . import charts
    if charts.enabled():
        own = list(out.get("next") or [])
        charts.attach(out, charts.composite_charts(ops, logs, period), limit)
        # A verdict first ("괜찮아?", statefine.py) lengthens the reply the same way, and its chips are the briefing's way on.
        if (titled.get("title") or titled.get("lead")) and any(chip not in (out.get("next") or []) for chip in own):
            # One infrastructure's answer (run_one): its first line is longer by the name, and at the cap attach()
            # gave up a product chip for the chart chips ("esx11.rainbow.lab 왜 문제야?" at 2,800, review R718-4).
            # Here the product chips are what answers "the most urgent alarm's action", so the drawings go first.
            # Without a title the answer keeps attach()'s own order (159 11-02), as on main.
            drawn = [chip for chip in out.get("next") or [] if chip not in own]
            while drawn and wire_len(dict(out, next=own + drawn)) > limit:
                drawn.pop()
            if wire_len(dict(out, next=own + drawn)) <= limit:
                out["next"] = own + drawn
    return out


async def run(call: Call, mounted: Dict[str, bool], request: str, limit: Optional[int] = None,
              lead_of: Optional[Callable[..., str]] = None, side=None, **titled: str) -> Dict[str, Any]:
    """Read the three products in parallel and merge.

    Args:
        call: call(tool, arguments) -> the product's payload; raises on failure. Each call is held to
            CALL_TIMEOUT and to what is left of TOTAL_BUDGET (asyncio.TimeoutError past either).
        mounted: {"vcenter", "ops", "logs"}: which products this gateway mounts.
        request: The user's sentence: its period word sets the logs window; Operations gets a fixed one.
        lead_of: lead_of(ops, alarms) -> a first line from what Operations' list and vCenter's alarms said, read here
            and nowhere else, so the line cannot disagree with the sections under it (statefine.py); or (the line, more
            of `used`), so the answer says the verdict too (review A783-2).
        side: side(ask) -> awaitable, read beside the three lanes under the same Asker (its time and its call limit),
            its result given to lead_of as a third argument: the other vCenters of the same infrastructure, which the
            verdict must have read before it may say all is fine (statefine.py, review R783-1).
    """
    ask = Asker(call, CALL_TIMEOUT, TOTAL_BUDGET, MAX_CALLS)
    period = period_of(request)

    async def ops_lane() -> Tuple[Dict[str, Any], Dict[str, Any]]:
        # The by-object read first, the tiered list last: Operations' "나머지 보여줘" continues the list
        # it answered last, which must be the one the section shows.
        got, why = await ask("ops_objects", "ops_query", {"request": OPS_BY_OBJECT_REQUEST})
        objects = read_ops_objects(got) if not why else {"error": why}
        got, why = await ask("ops_alerts", "ops_query", {"request": OPS_LIST_REQUEST})
        return (read_ops_list(got) if not why else {"error": why}), objects

    async def logs_lane() -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]]]:
        got, why = await ask("logs_week", "logs_query", {"request": logs_request(period)})
        fleet = read_logs_fleet(got) if not why else {"error": why}
        topics: Dict[str, Dict[str, Any]] = {}
        if "patterns" not in fleet:
            return fleet, topics
        # One topic question per top pattern whose title Logs reads as a topic (its own topic_terms, through
        # the guarded import): the first line then counts that topic's lines against the window before.
        # A title with no topic would be the fleet analysis again -- a count that is not the pattern's.
        labels = {p["pattern"]: logs_topic_label(p["pattern"]) for p in fleet["patterns"]}
        asked = [p for p in fleet["patterns"]
                 if labels[p["pattern"]] and labels[p["pattern"]] not in BROAD_TOPICS][:PATTERN_CALLS]

        async def one(p: Dict[str, Any]):
            got, why = await ask(f"logs_topic:{labels[p['pattern']]}", "logs_query",
                                 {"request": pattern_request(period, p["pattern"])})
            topics[p["pattern"]] = read_logs_topic(got) if not why else {"error": why}
        if asked:
            await asyncio.gather(*(one(p) for p in asked))
        return fleet, topics

    async def vc_lane() -> Dict[str, Any]:
        got, why = await ask("vcenter_alarms", "vcenter_query", {"request": VC_ALARM_REQUEST})
        return read_vc_alarms(got) if not why else {"error": why}

    async def unmounted(*empty):
        return empty if len(empty) > 1 else empty[0]

    (ops, ops_objects), (logs, topics), alarms, besides = await asyncio.gather(
        ops_lane() if mounted.get("ops") else unmounted({}, {}),
        logs_lane() if mounted.get("logs") else unmounted({}, {}),
        vc_lane() if mounted.get("vcenter") else unmounted({}),
        side(ask) if side is not None else unmounted(None))
    extra: Dict[str, Any] = {}
    if lead_of is not None:
        titled["lead"], extra = _lead_and_used(lead_of(ops, alarms, besides) if side is not None else lead_of(ops, alarms))
    return build(request, period, mounted, ops, ops_objects, logs, topics, alarms, ask.read, limit, used=extra, **titled)


def _lead_and_used(got: Any) -> Tuple[str, Dict[str, Any]]:
    """A lead_of's answer: the first line, or (the first line, more of `used`)."""
    return (got[0], dict(got[1])) if isinstance(got, tuple) else (got, {})


# ------------------------------------------------------------------ which infrastructure (the admin, 2026-11-17)
# On the lab three infrastructures are registered (one VCF 9, legacy vSphere 8.0 and 7.0) and "주요 이슈 정리" answered
# from the mounted Operations, Logs and vCenter -- the VCF's -- without saying whose issues they were. With two or more
# registered the summary first asks which one, with infra.py's own list, and a sentence that names one answers for it:
# the one the mounted products read as before, any other from its vCenter's triggered alarms alone. Operations and Logs
# are not asked about an infrastructure they are not said to collect -- their answer would be another environment's
# value under its name ("ks-vcs7 vSAN 상태" on 159, targets.py).
ASK_SOURCE = "gateway-issues-ask"
# The first sentence says nothing was read yet: on 159 (11-17, agent mode) the model read the list's 연결 column
# ("정상" = the vCenter answered) as a verdict and added "모든 인프라가 정상이라 주요 장애나 이슈가 없습니다" while
# Operations held 32 active alerts. Small models copy the first sentence, so the guard lives there, not only in the note.
# The question alone, no table (the admin, 11-17 23:18). With the infrastructure list under it the model on 159 wrote
# "분석 가능한 주요 이슈가 확인되지 않았습니다 … 모두 정상" (22:43) and, with the 연결 column gone, "현재 확인된 이슈가
# 없습니다" (23:15): a table answers a question about issues, whatever the note says -- and on 159 only `reply` and
# `next` reach the model (plain.py), never the note. So the reply is the question and the names, and nothing to sum up.
QUESTION = "어느 인프라의 주요 이슈를 분석할까요?"
ASK_LEAD = QUESTION + " 아직 아무것도 분석하지 않았습니다 — 인프라를 고르면 그 인프라의 알림·알람·로그를 읽습니다."
ASK_HINT = "칩에 없는 인프라는 '<이름> 주요 이슈 정리해줘' 로 물어보기."
ASK_NOTE = ("Nothing was analysed yet: this asks the user which infrastructure. Print `reply` as is and stop; `next` "
            "are the sentences that analyse one. Never say there are no issues.")
# The way back to the question from one infrastructure's answer: the summary's own plainest sentence.
BACK_CHIP = "주요 이슈 정리해줘"
# vCenters read of an infrastructure the mounted products do not cover: each is one alarm question.
VC_ONLY_SITES = 4


def ask_enabled() -> bool:
    """BRCM_ISSUES_ASK=off: the summary answers from the mounted products whatever is registered, as before."""
    return os.getenv("BRCM_ISSUES_ASK", "on").strip().lower() not in ("off", "0", "false", "no")


def chip_for(one: "infra.Infra") -> str:
    # The name as the overview's chips write it: an infrastructure called by a kind word alone ("vsphere") is named in
    # quotes, and unquoted it had no chip here (review R761-7).
    return f"{infra.chip_name(one)} 주요 이슈 정리해줘"


def named_pick(request: str, name: str = "", estate: Optional[List["infra.Infra"]] = None
               ) -> Optional[Tuple["infra.Infra", str]]:
    """(the one infrastructure the sentence or `name` names, the sentence without that name); None when there is
    nothing to choose from (fewer than two registered), none is named, two share the name, or `name` is another object.

    The name is taken out as the fleet router takes a target's out (its first mention with the particle on it): what is
    left is the question the summary is known by."""
    estate = infra.infras(infra._no_call) if estate is None else estate
    if len(estate) < 2:
        return None
    text = request or ""
    if set_aside(text, name, estate) is not None:
        return None                     # "ks-sddc9-mgr 환경 말고 다른 인프라 …" names the one not meant (#768 G-63)
    given = (name or "").strip().lower()
    hits, label = infra.named(text, estate)
    if len(hits) == 1:
        if given and given not in infra._labels(hits[0]):
            return None
        from .fleet import _target_label_rx
        return hits[0], " ".join(_target_label_rx(label).sub(" ", text, count=1).split())
    if not hits and given:
        own = [one for one in estate if given in infra._labels(one)]
        if len(own) == 1:
            return own[0], " ".join(text.split())
    return None


def set_aside(request: str, name: str = "", estate: Optional[List["infra.Infra"]] = None) -> Optional[str]:
    """The sentence without the infrastructures' names, when it names one and sets that name aside
    (SET_ASIDE right after the name, or before it in English); None otherwise. "ks-sddc9-mgr 환경 말고 다른 인프라 주요 이슈" named the one it did not mean, and
    named_pick answered for it (review R778-5) -- family_pick already refused the same sentence by kind (R718r2-1).
    "ks-vcs7 말고 ks-vcs8 주요 이슈" may well mean ks-vcs8, but which name is set aside is a reading of Korean word
    order this does not make: the question back costs one tap, the wrong infrastructure's issues a wrong answer. The
    words are looked for with the names taken out, so a name with "not" in it ("dc-not-01") sets nothing aside."""
    estate = infra.infras(infra._no_call) if estate is None else estate
    text = request or ""
    said = [one for one in estate if infra._found(one, text)[0]]
    if not said:
        # The name beside a sentence that begins by setting it aside ("말고 다른 인프라 주요 이슈" + name).
        given = (name or "").strip().lower()
        if given and any(given in infra._labels(one) for one in estate) and SET_ASIDE.match(text.strip()):
            return " ".join(text.split())
        return None
    from .fleet import _target_label_rx
    rest, aside = text, False
    for label in sorted({lb for one in said for lb in infra._labels(one)}, key=len, reverse=True):
        rx = _target_label_rx(label)
        # Only right after a name (its "인프라/환경" and particle between), as family_pick reads a kind (R718r2-1):
        # anywhere in the sentence took the words that filter the answer -- "ks-vcs7 주요 이슈 정리해줘 차트는 필요 없어",
        # "… warning 은 제외", "… 정상이 아닌 것만" asked back where main answered for ks-vcs7 (review R780-2).
        aside = aside or any(SET_ASIDE.match(_AFTER_NAME.sub("", rest[m.end():])) or _BEFORE_NAME.search(rest[:m.start()])
                             for m in rx.finditer(rest))
        rest = rx.sub(" ", rest)
    return " ".join(rest.split()) if aside else None


# What may stand between an infrastructure's name and the word that sets it aside: "ks-vcs7 환경은 빼고", "ks-vcs7 인프라 말고".
_AFTER_NAME = re.compile(r"^[\s'\"’”)\]]*(?:(?:인프라|환경|쪽|것|거)\s*)?(?:가|이|은|는|을|를|만|도|의)?\s*")
# English sets aside before the name: "all but ks-vcs7", "except ks-vcs7", "not ks-vcs7" -- not a bare "but" ("nothing but ks-vcs7" chooses it, R780r2-2).
_BEFORE_NAME = re.compile(r"(?<![a-z])(?:not|except|without|all\s+but|other\s+than|instead\s+of)\s*['\"‘“(\[]*$", re.I)


def choice_to_make() -> bool:
    """Whether the summary has a choice to ask about: two or more infrastructures registered (read from the
    configuration, nothing is called)."""
    return len(infra.infras(infra._no_call)) >= 2


# A word that sets aside what stands before it: "VCF 환경 말고 다른 인프라 주요 이슈" names the VCF as the one not meant,
# and "주요 이슈는 됐고, 가장 시급한 알람 조치 방안" the summary as the part not wanted. Both read as a choice of exactly
# that (review 2 of #718, R718r2-1): a sentence with one of these is not a choice, and answers as it did.
SET_ASIDE = re.compile(r"말고|빼고|제외|아닌|아니[고라]|대신|됐고|되었고|필요\s*없"
                       r"|(?<![a-z])(?:not|except|without|instead|other\s+than)(?![a-z])", re.I)


async def family_pick(request: str, estate: List["infra.Infra"]) -> Optional[Tuple["infra.Infra", str]]:
    """"VCF 인프라 주요 이슈" where one VCF instance is registered (or "레거시 환경 주요 이슈" with one legacy vCenter):
    the sentence already chose, and asking back would ask what it said.

    Only in the shape infra.py reads a kind in -- the family word with "인프라"/"환경" right after it, a version
    between them at most -- and with infra.py's own doubts. The family word anywhere chose the legacy vCenter for
    "vSphere HA 문제 정리해줘" and "vSphere 9 환경 문제 정리" where the only vSphere was 7.0 (review R718-2). Anything
    short of one certain infrastructure is still the question: both families named, two of the family, a version
    none or several have, a vCenter whose version was not read, and one nothing says is VCF or not (미확인 may be
    of either family and is counted as neither)."""
    text = request or ""
    said = [(m, infra.VCF) for m in infra._VCF.finditer(text)] + [(m, infra.LEGACY) for m in infra._VSPHERE.finditer(text)]
    if len(said) != 1:
        return None
    (word, family), = said
    after = text[word.end():].lstrip()
    version = infra._PICK_VERSION.match(after)
    if version:
        after = after[version.end():].lstrip()
    kind = infra._ESTATE.match(after)
    if not kind or SET_ASIDE.match(re.sub(r"^(?:가|이|은|는|을|를|만|도)?\s*", "", after[kind.end():])):
        return None
    if any(one.platform == infra.UNSURE for one in estate):
        return None
    if not version:
        of = [one for one in estate if one.platform == family]
        return (of[0], request) if len(of) == 1 else None
    if int(version.group(1)) not in infra._MAJORS:
        return None
    # The version as infra.py reads it out of its own sentences (_words), and matched as its kind answer matches
    # (Pick.how): by what each vCenter says its version is, asked now.
    w = infra._words(version.group(0), [])
    if not w.version:
        return None
    pick = infra.Pick(family, *w.version, by="vcf" if family == infra.VCF else "vcenter")
    rows, _asked = await infra.read_rows(estate)
    if any(r.top is None for r in rows if r.infra.platform == family):
        return None
    match = [r.infra for r in rows if pick.how(r)]
    return (match[0], request) if len(match) == 1 else None


async def ask_back(estate: List["infra.Infra"], limit: Optional[int] = None) -> Dict[str, Any]:
    """The question, the registered infrastructures by name and kind, newest first as the infrastructure list has
    them, and a chip per infrastructure that this summary answers. No alarm, alert or log is read for it."""
    def chip(one: "infra.Infra") -> str:
        found = named_pick(chip_for(one), "", estate)
        return chip_for(one) if found is not None and found[0] is one else ""

    limit = limit or cap()
    # The same version read (one vcenter_server_info a vCenter) and order as the infrastructure list, for the kind
    # beside each name -- and nothing that reads as health: no 연결 column, no table (see QUESTION).
    rows, asked = await infra.read_rows(estate)
    rows = sorted(rows, key=lambda r: r.order)
    chips = [c for c in (chip(r.infra) for r in rows) if c][:infra.CHIPS]
    names = (f"등록된 인프라 {len(rows)}개: " + ", ".join(f"{r.infra.shown}({r.kind})" if r.kind else r.infra.shown
                                                       for r in rows) + ".")
    calls, not_read = infra.read_summary(asked)
    base = {"status": "ok", "ok": True, "note": ASK_NOTE,
            "used": {"source": ASK_SOURCE, "view": "question", "infrastructures": len(estate),
                     "calls": calls, "read": not_read}}

    def shaped(listed: bool, hinted: bool, n: int) -> Dict[str, Any]:
        lines = [ASK_LEAD, names if listed else f"등록된 인프라 {len(estate)}개."] + ([ASK_HINT] if hinted else [])
        return dict(base, reply="\n".join(lines), **({"next": chips[:n]} if n else {}))
    more = len(chips) < len(estate)
    # Past the cap the names go first (the chips name them), then the hint, then chips from the last -- chips are
    # the way on, so every shape with them is tried before one with fewer (review R724r2-1: the chips went first and
    # the hint was left pointing at none). No chip, no hint.
    for n in range(len(chips), -1, -1):
        for listed, hinted in ((True, more and n > 0), (False, more and n > 0)):
            out = shaped(listed, hinted, n)
            if wire_len(out) <= limit:
                return out
    return shaped(False, False, 0)


async def run_one(one: "infra.Infra", call: Call, mounted: Dict[str, bool], request: str,
                  limit: Optional[int] = None, lead_of=None, side=None) -> Dict[str, Any]:
    """The summary of the infrastructure the mounted products read, as run() gives it, its first line naming it:
    a small model relays that line alone, and "VCF 인프라" did not say which of three. The name is in the line the
    cap ladder already sizes, so nothing is added after it."""
    return await run(call, mounted, request, limit, lead_of, side, title=f"{one.shown} 인프라")


def compose_vcenter_only(one: "infra.Infra", kind: str, reads: List[Tuple["infra.Site", Dict[str, Any]]], skipped: int,
                         whose: str, vc_rows: int, terse: bool, lead: str = "") -> str:
    """The reply for an infrastructure only its vCenter(s) can be asked about: what was read, what was not asked and
    why, then each vCenter's alarms. An alarm list that was not read is never "no alarms"."""
    name = one.shown
    read = [alarms for _site, alarms in reads if "rows" in alarms]
    count = sum(len(alarms["rows"]) for alarms in read)
    label = f"{name}{f' ({kind})' if kind else ''}"
    if not read:
        opening = (f"{label} 인프라의 주요 이슈를 읽지 못했습니다 — vCenter 트리거된 알람을 읽지 못함"
                "(이슈가 없다는 뜻이 아님).")
    else:
        missing = len(reads) - len(read) + skipped
        opening = (f"{label} 인프라의 주요 이슈 — vCenter 트리거된 알람 {count}개"
                + (f"(vCenter {len(reads) + skipped}대 중 {missing}대는 읽지 못함)" if missing else "")
                + "; 이 인프라에서 읽을 수 있는 것은 vCenter 알람뿐입니다.")
    of = f"({whose} 의 것)" if whose else ""
    out = ([lead] if lead else []) + [opening,
           f"Operations 알림·로그 패턴은 묻지 않음({name} 은 vCenter 로만 연결)." if terse else
           f"Operations 진행 중 알림과 로그 패턴은 묻지 않았습니다 — 이 게이트웨이에 {name} 은 vCenter 로만 연결돼 있어 "
           f"Operations·Logs{of}의 답이 {name} 의 값인지 확인할 수 없습니다."]
    for site, alarms in reads:
        out += ["", f"vCenter 알람(트리거됨) — {site.name}"]
        if "rows" not in alarms:
            why = str(alarms.get("error") or FAILED)
            out.append(f"- {why}." if why.startswith("vCenter") else f"- vCenter 가 {why}.")
        elif not alarms["rows"]:
            out.append("- 트리거된 알람 없음(vCenter 의 triggeredAlarmState).")
        else:
            out.append("- " + (_no_parens(alarms["head"]) if terse else alarms["head"]))
            for r in alarms["rows"][:vc_rows]:
                out.append(f"  - {r['alarm']} -- {r['entity']} ({r['status']}"
                           + (f", {r['time']}" if r.get("time") and not terse else "") + ")")
            if len(alarms["rows"]) > vc_rows:
                out.append(f"  - (알람 {vc_rows}/{len(alarms['rows'])}개 표시)")
    if skipped:
        out += ["", f"vCenter {skipped}대는 묻지 않음(한 번에 {VC_ONLY_SITES}대까지)."]
    return "\n".join(out)


async def read_vcenter_only(one: "infra.Infra", ask: "Asker"
                            ) -> Tuple[List[Tuple["infra.Site", Dict[str, Any]]], int]:
    """(each asked vCenter of `one` with its alarms as read_vc_alarms reads them, how many were not asked). Each is
    asked by its name through vcenter_query, so the fleet router sends it to that vCenter's copy."""
    from . import targets
    by_host = {targets._host(t).strip().lower(): t for t in targets.configured() if not t.primary}

    async def read(site: "infra.Site") -> Tuple["infra.Site", Dict[str, Any]]:
        target = by_host.get(site.host.strip().lower())
        if site.call is None or target is None:
            return site, {"error": infra.NO_ACCOUNT}
        got, why = await ask(f"vcenter_alarms:{site.host}", "vcenter_query",
                             {"request": f"{targets.chip_name(target)} {VC_ALARM_REQUEST}"})
        return site, (read_vc_alarms(got) if not why else {"error": why})

    sites = one.sites[:VC_ONLY_SITES]
    return list(await asyncio.gather(*(read(site) for site in sites))), len(one.sites) - len(sites)


async def run_vcenter_only(one: "infra.Infra", estate: List["infra.Infra"], call: Call,
                           limit: Optional[int] = None, lead_of=None) -> Dict[str, Any]:
    """An infrastructure the mounted Operations and Logs are not said to collect -- a legacy vCenter, another VCF
    instance: its vCenters' triggered alarms and nothing else.

    Each vCenter is asked by its name through vcenter_query, so the fleet router sends the question to that vCenter's
    copy as it sends the user's own "<이름> 트리거된 알람 보여줘"; Operations, Logs and NSX are not called at all. A
    vCenter with no account, no answer or another answer is a line that says so. `lead_of(reads)`: a first line from
    those alarms (statefine.py)."""
    from . import targets
    limit = limit or cap()
    ask = Asker(call, CALL_TIMEOUT, TOTAL_BUDGET, MAX_CALLS)
    by_host = {targets._host(t).strip().lower(): t for t in targets.configured() if not t.primary}
    reads, skipped = await read_vcenter_only(one, ask)
    lead, extra = _lead_and_used(lead_of(reads)) if lead_of is not None else ("", {})
    kind = infra.kind_label(one.sites[0].host) if len(one.sites) == 1 else ""
    whose = next((other.shown for other in estate if any(s.call is call for s in other.sites)), "")
    chips: List[str] = []
    target = by_host.get(one.sites[0].host.strip().lower()) if len(one.sites) == 1 else None
    if target is not None and one.sites[0].call is not None:
        chips += targets.vcenter_chips(target)[2:3] + targets.vcenter_chips(target)[:1]
    chips += [infra.chip_for(one), BACK_CHIP]
    base = {"status": "ok", "ok": any("rows" in alarms for _site, alarms in reads),
            "note": ("Only this infrastructure's vCenter alarms were read; print `reply` as is. Operations and Logs "
                     "were not asked about it: do not add alerts or log patterns from another answer. A line that "
                     "says 읽지 못함 was not read: it does not mean there are no alarms."),
            "used": {"source": "gateway-issues", "infra": one.name, "scope": "vcenter-only", "read": ask.read,
                     "not_asked": ["ops", "logs"], **extra}}
    # Not the summary's ladder (fullest_fitting keeps every chip until no reply fits beside them): here the reply is
    # short and an alarm row is the whole answer, so two chips go before the last alarm does.
    out = base
    for vc_rows, terse, keep in ((8, False, 4), (5, False, 4), (3, False, 4), (3, True, 4), (3, True, 2), (1, True, 2),
                                 (1, True, 0), (0, True, 0)):
        out = dict(base, reply=compose_vcenter_only(one, kind, reads, skipped, whose, vc_rows, terse, lead),
                   **({"next": chips[:keep]} if keep else {}))
        if wire_len(out) <= limit:
            break
    return out


async def answer(call: Call, mounted: Dict[str, bool], request: str, name: str = "",
                 limit: Optional[int] = None) -> Dict[str, Any]:
    """run(), once it is known whose issues are asked for: with two or more infrastructures registered a sentence
    that chooses none gets the question (ask_back), one that names an infrastructure that one's answer.

    With one registered, the switch off, or no vCenter mounted (the list is read from the vCenters) this is run()."""
    if not (ask_enabled() and infra.enabled() and mounted.get("vcenter")):
        return await run(call, mounted, request, limit)
    estate = infra.infras(call)
    if len(estate) < 2:
        return await run(call, mounted, request, limit)
    found = named_pick(request, name, estate) or await family_pick(request, estate)
    if found is None:
        return await ask_back(estate, limit)
    one, rest = found
    if any(site.call is call for site in one.sites):
        return await run_one(one, call, mounted, rest, limit)
    return await run_vcenter_only(one, estate, call, limit)
