"""One cause question about one object, answered from three products at once.

"esx11 응답없음 에러 관련 원인 분석해봐" (159 Open WebUI, 2026-10-26) reached
logs_incident alone: it found the Operations alert "Host has lost connection
to vCenter Server" and showed the host's six remote-syslog failures -- while
vpxa had lost its connection to vCenter. The admin's rule since then: a cause
analysis reads the logs, the alerts AND vCenter's state, and one answer puts
them together; no tool presents the problem alone.

The model still makes one call. Behind it the gateway asks, in turn,
vcenter_query (the host's connection state, vCenter's own triggered alarms),
ops_query (the object's ACTIVE alerts, most severe first) and logs_incident
(the alert and its logs) -- and, when the fault is a lost vCenter connection,
logs_query once more for the hostd/vpxa lines -- and writes one reply from
what came back. Each product is called with a sentence its own routing
answers with that data (vmtopo.py does the same with NSX); each call has a
time limit and a failure says "읽지 못함" in that section. Nothing is filled
in from a guess: the verdict at the end names only evidence that was read,
and says what could not be read (CLAUDE.md rules 1, 3 and 4).
"""
from __future__ import annotations

import asyncio
import os
import re
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from .vmtopo import fullest_fitting, wire_len  # noqa: F401 -- tests measure through incident.wire_len

ROUTE = "incident"

# Seconds one product call may take, and seconds the whole analysis may take: a hung product must
# not hold the other two (CLAUDE.md rule 3), and the model's turn has its own clock.


def _seconds(env: str, default: float) -> float:
    # "10s" in the env file must not stop the gateway at import (A's review on vmtopo, low).
    try:
        return float(os.getenv(env, "") or default)
    except ValueError:
        return default


CALL_TIMEOUT = _seconds("BRCM_INCIDENT_TIMEOUT", 10.0)
TOTAL_BUDGET = _seconds("BRCM_INCIDENT_BUDGET", 30.0)


_SCALE_WARNED = False


def model_scale() -> float:
    """BRCM_MAX_MODEL_LEN / BRCM_BASE_MODEL_LEN (base 16384), clipped to 1-8 (it only grows, R999 P2-1); 1.0 when unset (#990).

    The products read their *_CHARS caps through the same rule (config._scaled, a copy each -- the gateway imports no
    product code for this), so a cap the gateway reads and the product's own cap stay equal."""
    try:
        top = int(os.getenv("BRCM_MAX_MODEL_LEN", "") or 0)
        base = int(os.getenv("BRCM_BASE_MODEL_LEN", "") or 16384)
    except ValueError:
        # "32k"·"32,768" 은 읽지 못해 배율 1 -- 말없이 넘기면 토큰을 올렸는데 상한이 그대로인 까닭을 알 수 없다(R999 P3-b).
        # Unreadable ("32k", "32,768"): factor 1, logged once so a cap that did not grow can be traced.
        global _SCALE_WARNED
        if not _SCALE_WARNED:
            _SCALE_WARNED = True
            import logging
            logging.getLogger("brcm_mcp").warning(
                "BRCM_MAX_MODEL_LEN/BRCM_BASE_MODEL_LEN not an integer (%r/%r): character caps not scaled",
                os.getenv("BRCM_MAX_MODEL_LEN"), os.getenv("BRCM_BASE_MODEL_LEN"))
        return 1.0
    if top <= 0 or base <= 0:
        return 1.0
    return min(8.0, max(1.0, top / base))


def scaled(value: int) -> int:
    """A character cap written for the base model length, read for the model length in use (#990, decision A):
    unset, equal or smaller = the value as is (it only grows, R999 P2-1)."""
    f = model_scale()
    if value <= 0 or f == 1.0:
        return value
    return int(round(value * f))


def _chars(*envs: str, default: int = 2800) -> int:
    """The first positive integer among the env names, else the default (issues.cap reads the same way),
    scaled by the model length (#990)."""
    for env in envs:
        try:
            value = int(os.getenv(env, "") or 0)
        except ValueError:
            value = 0
        if value > 0:
            return scaled(value)
    return scaled(default)


def cap() -> int:
    """The wire cap of the merged reply: the Logs cap, whose answer is the largest piece, unless
    BRCM_INCIDENT_CHARS says otherwise."""
    return _chars("BRCM_INCIDENT_CHARS", "LOGS_MAX_RESPONSE_CHARS")


# ------------------------------------------------------------------ the sentences each product gets
# Only ESXi hosts have a connection state vCenter reports in its host table; the same shape
# vcenter_mcp.host_info.host_shaped reads (a copy: the gateway imports no product code).
HOST_LIKE = re.compile(r"(?:^|[-_.])esxi?\d", re.I)
# A fault that is the host's link to vCenter: the vpxa/hostd lines are then the evidence to read.
CONNECTION_FAULT = re.compile(
    r"not.?responding|응답\s*(?:이\s*)?없|응답하지|연결\s*(?:이\s*)?끊|끊겼|끊긴|끊어|disconnect|lost\s*connection"
    r"|connection\s*(?:and\s*power\s*state|failure|lost)|연결\s*해제|호스트\s*(?:가\s*)?다운|host\s*down|통신\s*(?:이\s*)?두절"
    r"|heartbeat|하트비트|vpxa|hostd", re.I)


def state_request(name: str) -> str:
    """vcenter_query's host table for one host: "| 상태 | 응답 없음 |" is the line read."""
    return f"{name} 호스트 정보"


VC_ALARM_REQUEST = "vCenter 트리거된 알람 보여줘"       # with `name`: that object's alarms only


def ops_request(name: str) -> str:
    """ops_query's "why is X that colour" answer (A3, 2026-10-26): X's ACTIVE alerts, worst level first.
    The colour word only opens that path; the answer reads the alerts, not the colour."""
    return f"{name} 이 왜 RED 상태야?"


def logs_topic_request(name: str) -> str:
    """logs_query's hostd/vpxa topic: the management agents' own lines."""
    return f"{name} hostd vpxa 로그"


# ------------------------------------------------------------------ reading each product's answer
NOT_MOUNTED = "이 MCP 에 연결되어 있지 않아 읽지 못함"
SLOW = "제때 답하지 않아 읽지 못함"
FAILED = "조회가 실패해 읽지 못함"
# A question of the gateway's own to vCenter that the gateway did not ask (handover._vcenter_reads_ledger is false, G-1 of
# #1104 QA r2). Short and without the why (A's review P3-2 on #1113): the reason -- asked, it would stay in vCenter's own
# memory in place of the list the user saw -- is the gateway's, written in GATEWAY-RULES 1.22, not the user's to read; and a
# bracket here would nest inside the "괜찮아?" line's "읽지 못한 것: …(…)".
NOT_ASKED = "이번 답에서는 묻지 않음"


class NotAsked(Exception):
    """Raised by the gateway's call in place of a vCenter question it must not ask now (handover's `_caller`); Asker
    turns it into NOT_ASKED, so each merged answer says that part was not read -- never that it failed."""


def _rows(table: str) -> List[Dict[str, str]]:
    """A markdown table's rows as dicts keyed by its header cells."""
    lines = [ln for ln in (table or "").split("\n") if ln.strip().startswith("|")]
    if len(lines) < 2:
        return []
    header = [c.strip() for c in lines[0].strip().strip("|").split("|")]
    out = []
    for ln in lines[2:]:
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) == len(header):
            out.append(dict(zip(header, cells)))
    return out


def _tables(text: str) -> List[List[Dict[str, str]]]:
    blocks, block = [], []
    for ln in (text or "").split("\n"):
        if ln.strip().startswith("|"):
            block.append(ln)
        elif block:
            blocks.append(_rows("\n".join(block)))
            block = []
    if block:
        blocks.append(_rows("\n".join(block)))
    return [b for b in blocks if b]


def _col(row: Dict[str, str], *keys: str) -> str:
    for k, v in row.items():
        if any(key in k for key in keys):
            return v
    return ""


# vCenter's host table takes a name by its shape (host_info.asks_host_info: esx<n>, or a dotted name not "word-…"): for
# another host name Operations confirmed it answers "not found" though the host is in its inventory. Said as that, not as
# "찾지 못함" -- the analysis read "vCenter 가 그 호스트를 찾지 못함" beside a host vCenter has (review R748b-1).
SHAPE_UNREAD = "vCenter 가 이 이름 꼴(esx… 아님)의 호스트 표를 주지 않음 — 호스트가 없다는 뜻은 아님"


def read_state(payload: Optional[Dict[str, Any]], by_shape: bool = True) -> Dict[str, Any]:
    """{"state": "응답 없음", "cluster": ..., "host": ...} from the host table, or {"error": why}.

    by_shape: the name has a host's shape (HOST_LIKE), so vCenter's "not found" means what it says."""
    if not isinstance(payload, dict):
        return {"error": FAILED}
    if payload.get("error"):
        if payload.get("error") in ("no_match", "not_found", "unverified_name"):
            return {"error": "vCenter 가 그 호스트를 찾지 못함" if by_shape else SHAPE_UNREAD}
        return {"error": f"vCenter 조회 실패({payload.get('error')})"}
    reply = str(payload.get("reply") or "")
    m = re.search(r"^\|\s*상태\s*\|\s*([^|]+?)\s*\|", reply, re.M)
    if not m:
        return {"error": "vCenter 가 연결 상태를 돌려주지 않음" if by_shape else SHAPE_UNREAD}
    c = re.search(r"^\|\s*클러스터\s*\|\s*([^|]+?)\s*\|", reply, re.M)
    host = str(payload.get("resolved_name") or "")
    return {"state": m.group(1), "cluster": c.group(1) if c else "", "host": host}


def _alarm_cell(r: Dict[str, str], *keys: str) -> str:
    """A cell of vCenter's alarm table by its English key or tabledeco's Korean label (VC_TABLE_LABELS=ko
    on 159: "알람 | entity | 상태 | 시각 | 확인"); an exact key first, since the list rows also carry
    `entity_type`, which a substring match on "entity" could take for the object."""
    for k in keys:
        if k in r:
            return r[k]
    return _col(r, *keys)


def alarm_rows(payload: Dict[str, Any]) -> List[Dict[str, str]]:
    """vCenter's triggered alarms as {"alarm", "entity", "status", "time", "acknowledged"} rows, from the
    list or the table its answer carries. issues.read_vc_alarms and this module's reader share it:
    two copies lost the alarm names under the Korean labels, one of them twice (QA round 2)."""
    data = payload.get("data")
    rows: List[Dict[str, str]] = []
    if isinstance(data, list):
        rows = [{str(k): str(v) for k, v in r.items()} for r in data if isinstance(r, dict)]
    elif isinstance(data, dict) and data.get("table"):
        rows = _rows(str(data["table"]))
    return [{"alarm": _alarm_cell(r, "alarm", "알람"), "entity": _alarm_cell(r, "entity", "대상", "객체"),
             "status": _alarm_cell(r, "status", "상태"), "time": _alarm_cell(r, "time", "시각"),
             "acknowledged": _alarm_cell(r, "acknowledged", "확인")} for r in rows]


def read_vc_alarms(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"rows": [{"alarm", "status", "time", "acknowledged"}]} from vCenter's own alarm answer, or {"error"}."""
    if not isinstance(payload, dict):
        return {"error": FAILED}
    head = str(payload.get("headline") or "")
    if "트리거된" not in head or (payload.get("used") or {}).get("source") != "vsphere-sdk":
        if payload.get("error"):
            return {"error": "vCenter 에 그 이름의 객체가 없거나 알람을 읽지 못함"}
        return {"error": "vCenter 가 알람 표를 돌려주지 않음"}
    return {"rows": alarm_rows(payload)}


def read_ops(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """{"total", "levels", "rows": [{"alert", "severity", "count", "last"}], "shown"} from Operations'
    colour-reason answer, or {"error"}."""
    if not isinstance(payload, dict):
        return {"error": FAILED}
    reply = str(payload.get("reply") or payload.get("suggested_reply") or "")
    if payload.get("error") or not payload.get("ok"):
        if "객체 0개" in reply or "0 match" in reply:
            return {"error": "Operations 에 그 이름의 객체가 없음"}
        return {"error": f"Operations 조회 실패({payload.get('error') or 'no answer'})"}
    if "상태 색의 근거" not in reply:
        return {"error": "Operations 가 알림 목록을 돌려주지 않음"}
    first = reply.split("\n", 1)[0]
    if re.search(r"알람\s*0건", first):
        return {"total": 0, "levels": "", "rows": [], "shown": ""}
    m = re.search(r"알람\s*(\d+)건", first)
    levels = re.search(r"--\s*([A-Z]+\s*\d+(?:,\s*[A-Z]+\s*\d+)*)", first)
    shown = re.search(r"([A-Z/]+)\s*단계\s*\d+건을\s*표시", first)
    rows = []
    for table in _tables(reply):
        for r in table:
            alert = _col(r, "알람", "알림", "Alert")
            if alert and _col(r, "심각도", "Severity", "Criticality"):
                rows.append({"alert": alert, "severity": _col(r, "심각도", "Severity", "Criticality"),
                             "count": _col(r, "건수", "Count"), "last": _col(r, "최근", "Last", "시작", "Start")})
    return {"total": int(m.group(1)) if m else len(rows), "levels": levels.group(1) if levels else "",
            "rows": rows, "shown": shown.group(1) if shown else ""}


# "앞 1000줄과 뒤 1000줄, 1846줄만 분석" / "앞 1000줄과 뒤 1000줄만 분석 -- 창 가운데는 …": what Logs read when its
# window held more lines than its fetch cap (logs service.py _coverage). Without the line count Logs gave none.
# The spaces are loose: one moved space sent the read back to "not a sample" (#635).
SAMPLE_SCOPE = re.compile(r"앞\s*([\d,]+)\s*줄과\s*뒤\s*([\d,]+)\s*줄(?:,\s*([\d,]+)\s*줄)?만\s*분석")
# The other partial reads, which give no size (#635). Logs' own two: the fetch that was mostly Kubernetes audit
# records, and the sentence it puts after a capped read's first line. Then the words a reworded sample would
# still carry -- kept to phrases a read of everything never has: Logs also writes "분석한 13줄에서 오류 수준 줄을
# 못 찾음" and "… 알림을 분석함" for whole reads, so "분석" alone is no signal.
_PARTIAL_READ = re.compile(r"감사 로그\(audit\)라 제외|분석한 줄 안의 수|counts within the lines read"
                           r"|만\s*(?:분석|읽)|표본|앞\s*[\d,]+\s*줄|\bsampled?\b|\blines? only\b"
                           r"|\bonly (?:the )?(?:first|last)\b|\bfirst\b[^()]{0,40}\blast\b", re.I)
_KINDS = re.compile(r", 알려진 패턴\s*(\d+)종")
_SCOPE_NOTE = re.compile(r"^\s*--\s*")
# Logs' note that it left a word out and searched again (the audit-filled fetch, #635).
_REDONE = re.compile(r"다시\s*검색|searched again")


def read_sample(text: str) -> Optional[Dict[str, Any]]:
    """What part of its window a Logs first line says was analysed, or None when it read all of it.

    The one reading of Logs' wording for both merges (issues.py and this module): #635 found the cause analysis
    calling an audit-filled read whole while the issue summary called it partial.
    {"head", "tail"}: the first and last lines fetched; "read": the lines analysed after duplicates went, when
    Logs said the number (else -1). A partial read whose size is not said, or is said in words this module does
    not know, is {"partial": True, "read": -1}: known to be a sample, so no count is passed on as the window's,
    and no size is made up."""
    # After the window: the object's name stands before it, and a VM called "sample-01" is not a sample.
    text = _after_window(text)
    m = SAMPLE_SCOPE.search(text)
    if m:
        return {"head": _num(m.group(1)), "tail": _num(m.group(2)), "read": _num(m.group(3)) if m.group(3) else -1}
    if _PARTIAL_READ.search(text):
        return {"partial": True, "read": -1}
    return None


def _num(text: str) -> int:
    try:
        return int(str(text).replace(",", ""))
    except ValueError:
        return 0


def coverage_parts(text: str) -> Optional[Dict[str, Any]]:
    """A Logs first line around its pattern count: {"before": the text up to the parentheses that sit right
    before ", 알려진 패턴 K종", "notes": what each of those parentheses says, "kinds": K, "after": the rest}.
    None when the line has no pattern count or its parentheses do not pair.

    Logs appends one parenthesis per thing it has to say about the read, so two can stand in a row -- "(감사
    로그(audit)가 많아 timeout 단어를 빼고 다시 검색)(앞 100줄과 뒤 100줄, 200줄만 분석)" (#635) -- and each may
    hold its own. Walked by hand from the count backwards rather than matched: the pattern that read one
    parenthesis took 483 ms on 40,000 characters of "(a", and this is one pass."""
    text = str(text or "")
    m = _KINDS.search(text)
    if not m:
        return None
    notes: List[str] = []
    end = m.start()
    while end > 0 and text[end - 1] == ")":
        depth, at = 0, end - 1
        while at >= 0:
            if text[at] == ")":
                depth += 1
            elif text[at] == "(":
                depth -= 1
                if depth == 0:
                    break
            at -= 1
        if at < 0:
            return None
        notes.append(text[at + 1:end - 1])
        end = at
    notes.reverse()
    return {"before": text[:end], "notes": notes, "kinds": int(m.group(1)), "after": text[m.end():]}


def scoped_coverage(text: str) -> str:
    """A Logs first line with its sample as the noun the pattern count hangs on (#628).

    Logs writes "오류 후보 M줄(앞 1000줄과 뒤 1000줄, L줄만 분석), 알려진 패턴 K종": the model copied "알려진 패턴 K종"
    and dropped the parenthesis, and _no_parens here drops it by design -- either way K read as the whole
    window's. "…, 그 가운데 분석한 L줄(… 표본)에서 알려진 패턴 K종" keeps "분석한 L줄에서" beside K through both.
    #635: the same for a partial read with no size -- "…, 그 가운데 일부만 분석한 표본에서 알려진 패턴 K종(why)". The
    audit-filled read's long reason stood before K, and the cut at the smaller shapes took K with it.
    Only Logs' own numbers are moved; a read of everything comes back as it was."""
    text = str(text or "")
    if read_sample(text) is None:
        return text
    parts = coverage_parts(text)
    if parts is None:
        return text
    kept, redone, scope, why = "", "", "", ""
    for note in parts["notes"]:
        m = SAMPLE_SCOPE.match(note)
        if m and not scope:
            ends = f"앞 {m.group(1)}줄 + 뒤 {m.group(2)}줄"
            scope = f"분석한 {m.group(3)}줄({ends} 표본)" if m.group(3) else f"분석한 표본({ends})"
            why = _SCOPE_NOTE.sub("", note[m.end():], count=1)
        elif _PARTIAL_READ.search(note) and not scope and not why:
            why = note                           # why it was partial, in Logs' words, after the count
        elif _REDONE.search(note):
            # The search was redone: said after the pattern count, as issues.py says it. Before it, the line cut
            # at line_n+40 lost "알려진 패턴 K종" at 18 caps of 27, 15 of them mid-number ("…분석한 200줄(앞 100줄
            # + 뒤 10…", review 641-1).
            redone += f"({note})"
        else:
            kept += f"({note})"                  # belongs to the noun before it ("변경 3건(로그 12줄)"): where it was
    return (f"{parts['before']}{kept}, 그 가운데 {scope or '일부만 분석한 표본'}에서 알려진 패턴 {parts['kinds']}종"
            + (f"({why})" if why else "") + redone + parts["after"])


def read_logs(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The parts of a logs answer the merged reply shows: the alert line, the coverage line, the
    pattern rows, the sample lines, the unclassified rows and the advice lines; or {"error"}."""
    if not isinstance(payload, dict):
        return {"error": FAILED}
    reply = str(payload.get("reply") or "")
    if payload.get("error") or not reply:
        return {"error": f"Logs 조회 실패({payload.get('error') or 'no answer'})"}
    if (payload.get("used") or {}).get("query") == "period not read":
        # Its ask-back ("매일 9시부터 18시까지"): nothing was searched, and "알려진 오류 패턴 없음" was concluded from it.
        return {"error": re.sub(r"^로그\(Logs\)\s*", "", reply.split("\n", 1)[0]).rstrip(".")}
    if re.search(r"객체\(object\)\s*0개", reply):
        # Logs looks the name up in Operations first: not there, it reads nothing.
        return {"error": "Operations 에 그 이름의 객체가 없어 Logs 가 로그를 고르지 못함"}
    paras = [p.strip() for p in reply.split("\n\n") if p.strip()]
    alert = ""
    coverage = ""
    for p in paras[:2]:
        if p.startswith("로그(Logs)"):
            coverage = p.split("\n", 1)[0]
        elif not p.startswith("|"):
            alert = p.split("\n", 1)[0]
    patterns: List[Dict[str, str]] = []
    unclassified: List[Dict[str, str]] = []
    for table in _tables(reply):
        for r in table:
            if _col(r, "패턴", "Pattern") and _col(r, "건수", "Count"):
                patterns.append({"pattern": _col(r, "패턴", "Pattern"), "severity": _col(r, "심각도", "Severity"),
                                 "count": _col(r, "건수", "Count"), "when": _col(r, "처음", "First")})
            elif _col(r, "미분류", "Unclassified"):
                unclassified.append({"line": _col(r, "미분류", "Unclassified"), "count": _col(r, "건수", "Count")})
    samples: List[str] = []
    advice: List[str] = []
    section = ""
    for ln in reply.split("\n"):
        if ln.startswith("대표 줄"):
            section = "sample"
        elif ln.startswith("조치·확인할 것"):
            section = "advice"
        elif ln.startswith("- ") and section == "sample":
            samples.append(ln[2:])
        elif ln.startswith("- ") and section == "advice":
            advice.append(ln[2:])
        elif not ln.strip():
            section = ""
    # How the alert and the lines stand to the period asked goes before everything else, whole: at the end of a trimmed alert line it was cut.
    asked = alert[:max(alert.find("알림(Alert) "), 0)] if alert.startswith(("말한 때 중 ", "물은 기간 ")) else ""
    alert = alert[len(asked):]
    # The ones it did not pick get a line of their own: under "Logs 가 고른 알림" they read as picked, and at the end of the alert's line they were cut.
    others = re.search(r" 그 밖에 지금 진행 중인 알림 \d+건\(심각도 .*?, 시작 \d\d-\d\d \d\d:\d\d\)\.", alert)
    alert = alert.replace(others[0], "", 1) if others else alert
    # "sampled": the counts below are counts within the lines analysed, so each line that shows one says so.
    return {"alert": alert, "asked": asked.strip(), "beside": others[0].strip() if others else "", "coverage": scoped_coverage(coverage), "sampled": read_sample(coverage) is not None,
            "patterns": patterns, "samples": samples, "unclassified": unclassified, "advice": advice, "reply": reply}


# ------------------------------------------------------------------ what the evidence says
# An alert or alarm that is the host's link to vCenter -- not "GPU is not responding".
_CONN_ALERT = re.compile(r"lost connection|disconnect|connection and power|connection failure|"
                         r"host[^|]{0,30}not responding|연결 끊김", re.I)
# A log pattern (its title) or line that is that link: logs' esxi.disconnect and esxi.hostd patterns,
# or a line in which vpxa/hostd lost vCenter or died.
_CONN_LOG = re.compile(r"연결 끊김|hostd/vpxa|lost connection|connection to vcenter|host[^|]{0,30}not responding"
                       r"|heartbeat|disconnected (?:from|to) vcenter"
                       r"|vpxa[^|]{0,80}\b(?:crash|core dump|exited|died|restart)|hostd[^|]{0,80}\b(?:crash|panic|core dump|restart)",
                       re.I)
_SYSLOG_LOG = re.compile(r"syslog", re.I)
_NIC_LOG = re.compile(r"NIC 링크|업링크|uplink|link", re.I)
_BAD_STATE = re.compile(r"응답 없음|연결 끊김|notresponding|disconnected", re.I)


def connection_evidence(state: Dict[str, Any], alarms: Dict[str, Any], ops: Dict[str, Any]) -> bool:
    """Whether vCenter's state or alarm, or an Operations alert, names the host's link to vCenter.
    verdict() counts the same three pieces one by one for its "confirmed" lines; this is the yes/no."""
    return bool(_BAD_STATE.search(str(state.get("state") or ""))) \
        or any(_CONN_ALERT.search(r["alarm"]) for r in alarms.get("rows") or []) \
        or any(_CONN_ALERT.search(r["alert"]) for r in ops.get("rows") or [])


def verdict(name: str, connection: bool, state: Dict[str, Any], alarms: Dict[str, Any], ops: Dict[str, Any],
            logs: Dict[str, Any], topic: Optional[Dict[str, Any]]) -> Tuple[List[str], List[str], List[str]]:
    """(what was confirmed, the likely cause and the order to check, what could not be read) -- from
    the pieces read, by rule; nothing beyond them."""
    seen: List[str] = []
    missing: List[str] = []
    conn_evidence = 0
    if "state" in state:
        seen.append(f"vCenter 연결 상태 '{state['state']}'")
        if _BAD_STATE.search(state["state"]):
            conn_evidence += 1
    elif state.get("error"):
        missing.append(f"vCenter 호스트 상태({state['error']})")
    if "rows" in alarms:
        conn = [r for r in alarms["rows"] if _CONN_ALERT.search(r["alarm"])]
        if conn:
            seen.append(f"vCenter 알람 '{conn[0]['alarm']}' ({conn[0]['status']})")
            conn_evidence += 1
        elif alarms["rows"]:
            seen.append(f"vCenter 알람 {len(alarms['rows'])}개(" + ", ".join(r["alarm"] for r in alarms["rows"][:2]) + ")")
        else:
            seen.append("vCenter 트리거된 알람 없음")
    elif alarms.get("error"):
        missing.append(f"vCenter 알람({alarms['error']})")
    if "rows" in ops:
        conn = [r for r in ops["rows"] if _CONN_ALERT.search(r["alert"])]
        if conn:
            seen.append(f"Operations 알림 '{conn[0]['alert']}' ({conn[0]['severity']})")
            conn_evidence += 1
        elif ops["rows"]:
            seen.append(f"Operations 가장 심한 알림 '{ops['rows'][0]['alert']}' ({ops['rows'][0]['severity']})")
        elif ops.get("total", 0) == 0:
            seen.append("Operations 진행 중 알림 없음")
    elif ops.get("error"):
        missing.append(f"Operations 알림({ops['error']})")
    log_pats = list(logs.get("patterns") or []) + list((topic or {}).get("patterns") or [])
    log_lines = list(logs.get("samples") or []) + list((topic or {}).get("samples") or []) \
        + [u["line"] for u in (logs.get("unclassified") or []) + list((topic or {}).get("unclassified") or [])]
    conn_pats = [p for p in log_pats if _CONN_LOG.search(p["pattern"])]
    conn_lines = [ln for ln in log_lines if _CONN_LOG.search(ln)]
    syslog_pats = [p for p in log_pats if _SYSLOG_LOG.search(p["pattern"])]
    nic_pats = [p for p in log_pats if _NIC_LOG.search(p["pattern"])]
    # A sampled read (#628): a count is the sample's, and "no pattern" is of the sample, in the same clause.
    within = "분석한 줄 중 " if logs.get("sampled") or (topic or {}).get("sampled") else ""
    if "patterns" in logs:
        if conn_pats:
            seen.append(f"로그 패턴 '{conn_pats[0]['pattern']}' {within}{conn_pats[0]['count']}건")
            conn_evidence += 1
        elif conn_lines:
            seen.append(f"로그에 vpxa/hostd 줄 {within}{len(conn_lines)}건")
            conn_evidence += 1
        elif log_pats:
            seen.append(f"로그 패턴 '{log_pats[0]['pattern']}' {within}{log_pats[0]['count']}건")
        elif "받은 로그 0줄" in str(logs.get("coverage")):
            missing.append("로그(받은 로그 0줄 -- 오류 패턴이 없다는 뜻이 아님)")        # nothing received holds no pattern, and says nothing of the host
        elif logs.get("coverage"):
            seen.append("분석한 로그 표본에 알려진 오류 패턴 없음" if within else "로그에 알려진 오류 패턴 없음")
    elif logs.get("error"):
        missing.append(f"로그({logs['error']})")
    if topic is not None and topic.get("error"):
        missing.append(f"hostd/vpxa 로그({topic['error']})")

    cause: List[str] = []
    if connection and conn_evidence:
        cause.append("vCenter 와 호스트 사이 연결(vpxa → vCenter 하트비트, UDP 902)이 끊긴 것으로 보임"
                     f" (근거 {conn_evidence}가지).")
        if "state" in state and not _BAD_STATE.search(state["state"]):
            cause.append(f"지금 vCenter 에는 '{state['state']}' -- 끊김이 지나갔거나(알람·알림이 남음) 간헐적일 수 있음.")
        if nic_pats:
            cause.append(f"같은 호스트 로그에 '{nic_pats[0]['pattern']}' {within}{nic_pats[0]['count']}건 -- 관리 네트워크 링크(업링크)를 먼저 확인.")
        if syslog_pats:
            cause.append(f"'{syslog_pats[0]['pattern']}' {within}{syslog_pats[0]['count']}건은 같은 네트워크 단절의 결과일 수 있음(원인이 아니라 증상).")
        cause.append("확인 순서: 호스트 전원·콘솔(DCUI) → 관리 네트워크(vmk0, 상단 스위치 포트, 방화벽 902) → "
                     "hostd/vpxa 서비스 상태(services.sh restart) → vCenter 에서 재연결.")
    elif connection and not conn_evidence and not missing:
        cause.append("읽은 세 제품 어디에도 vCenter 연결이 끊긴 기록이 없음 -- 지금은 연결돼 있거나, 기간(기본 24시간) 밖의 일일 수 있음."
                     " 기간을 넣어('어제 ...') 다시 물어보거나 이름을 확인.")
    elif log_pats or (ops.get("rows")):
        worst = ops["rows"][0]["alert"] if ops.get("rows") else ""
        if worst and (logs.get("error") or "받은 로그 0줄" in str(logs.get("coverage"))) and not log_pats:
            # Logs that were not read have no "오류 패턴 없음" to set beside the alert.
            why = "로그는 읽지 못함" if logs.get("error") else "받은 로그 0줄"
            cause.append(f"Operations 의 가장 심한 알림 '{worst}' 부터 볼 것({why}).")
        elif worst:
            cause.append(f"Operations 의 가장 심한 알림 '{worst}' 과 로그의 "
                         + (f"'{log_pats[0]['pattern']}'" if log_pats else "오류 패턴 없음") + " 을 함께 볼 것.")
        if logs.get("advice"):
            cause.append("확인할 것(로그 패턴의 점검 항목): " + "; ".join(logs["advice"][:2]))
    elif not missing and (seen):
        cause.append("세 제품 어디에도 그 이름의 이상 기록이 없음(상태·알림·로그 모두 정상 범위). 기간이나 이름을 바꿔 다시 물어볼 것.")
    if missing:
        cause.append("읽지 못한 것이 있어 판단은 읽은 범위 안에서만 유효함.")
    return seen, cause, missing


# ------------------------------------------------------------------ the merged reply
def _trim(text: str, n: int) -> str:
    text = str(text or "")
    return text if len(text) <= n else text[: max(0, n - 1)] + "…"


def _after_window(text: str) -> str:
    """A logs line after its window: "이 기간 로그 6줄 중 ...", "전체 6줄 중 오류 후보 1줄, ..."."""
    return re.sub(r"^.*?\):\s*", "", str(text or ""), count=1)


def _no_parens(text: str) -> str:
    """A head line without its parenthesised glosses ("(showing 3 of 3)"): the counts stay."""
    return re.sub(r"\s*\([^)]*\)", "", text)


def compose(name: str, request: str, mounted: Dict[str, bool], connection: bool, state: Dict[str, Any],
            alarms: Dict[str, Any], ops: Dict[str, Any], logs: Dict[str, Any], topic: Optional[Dict[str, Any]],
            detail: int = 3, judged: Optional[Tuple[List[str], List[str], List[str]]] = None,
            avi: Optional[Dict[str, Any]] = None) -> str:
    """The reply text at a level of detail: 3 everything, 2 fewer rows, 1 no sample lines and short
    lines, 0 one row per section and the verdict's first sentence.

    `judged` is verdict()'s result when the caller already has it: the verdict does not depend on
    the level of detail, and build() composes up to eight levels of the same pieces."""
    rows_n = {3: 5, 2: 3, 1: 2, 0: 1}[detail]
    line_n = {3: 160, 2: 120, 1: 90, 0: 60}[detail]
    out = [f"{name} 원인 분석 -- 질문: {_trim(request, 80)}" if detail >= 1 else
           f"{name} 원인 분석(vCenter·Operations·Logs" + ("·Avi)" if mounted.get("avi") else ")")]
    if detail >= 1:
        out.append("vCenter 상태·알람, Operations 알림, Logs" + (", Avi" if mounted.get("avi") else "")
                   + " 를 한 번에 읽고 합친 답입니다.")

    if logs.get("asked"):
        out.append(f"Logs 가 고른 알림: {logs['asked']}")

    out += ["", "현재 상태(vCenter)"]
    if not mounted.get("vcenter"):
        out.append(f"- vCenter 가 {NOT_MOUNTED}.")
    else:
        if "state" in state:
            out.append(f"- 연결 상태: {state['state']}"
                       + (f" (클러스터 {state['cluster']})" if state.get("cluster") and detail >= 1 else ""))
        elif state.get("skipped"):
            out.append(f"- 연결 상태: ESXi 호스트 이름이 아니어서 읽지 않음({state['skipped']}).")
        else:
            out.append(f"- 연결 상태: {state.get('error', FAILED)}.")
        if "rows" in alarms:
            if alarms["rows"] and detail >= 1:
                out.append(f"- 트리거된 알람 {len(alarms['rows'])}개:")
                for r in alarms["rows"][:rows_n]:
                    extra = f", {r['time']}" if detail >= 2 and r.get("time") else ""
                    ack = (", 확인됨" if r.get("acknowledged") == "예" else "") if detail >= 2 else ""
                    out.append(f"  - {r['alarm']} ({r['status']}{extra}{ack})")
            elif alarms["rows"]:
                out.append(f"- 트리거된 알람 {len(alarms['rows'])}개: {alarms['rows'][0]['alarm']} ({alarms['rows'][0]['status']})")
            else:
                out.append("- 트리거된 알람 없음" + ("(vCenter 의 triggeredAlarmState)." if detail >= 1 else "."))
        else:
            out.append(f"- 트리거된 알람: {alarms.get('error', FAILED)}.")

    out += ["", "진행 중 알림(Operations)"]
    if not mounted.get("ops"):
        out.append(f"- Operations 가 {NOT_MOUNTED}.")
    elif "rows" in ops:
        if ops.get("total", 0) == 0:
            out.append("- 진행 중(ACTIVE) 알림 0건.")
        else:
            out.append(f"- 진행 중(ACTIVE) 알림 {ops['total']}건" + (f" -- {ops['levels']}" if ops.get("levels") and detail >= 1 else "") + ".")
            for r in ops["rows"][:rows_n]:
                out.append(f"  - {r['severity']}: {r['alert']}" + (f" (최근 {r['last']})" if r.get("last") and detail >= 1 else ""))
            if ops.get("shown") and detail >= 2 and ops["total"] > len(ops["rows"]):
                out.append(f"  - ({ops['shown']} 단계만 표시, 아래 단계는 건수만)")
    else:
        out.append(f"- {ops.get('error', FAILED)}.")

    out += ["", "로그 근거(Logs)"]
    if not mounted.get("logs"):
        out.append(f"- Logs 가 {NOT_MOUNTED}.")
    elif "patterns" in logs:
        if logs.get("alert") and detail >= 1:
            out.append(f"- {_trim(logs['alert'], line_n + 60)}")
            if logs.get("beside"):
                out.append(f"- {logs['beside']}")
        if logs.get("coverage"):
            out.append("- " + _trim(logs["coverage"] if detail >= 2 else "로그(Logs) " + _after_window(logs["coverage"]),
                                    line_n + 40))
        ordered = sorted(logs["patterns"], key=lambda p: 0 if _CONN_LOG.search(p["pattern"]) else 1)
        # Sampled (#628): each count line names its scope, since the model may copy one line and not the coverage.
        within = "분석한 줄 중 " if logs.get("sampled") else ""
        for p in ordered[:rows_n]:
            out.append(f"  - 패턴 {p['pattern']} {p['severity']} {within}{p['count']}건" + (f" ({p['when']})" if p.get("when") and detail >= 2 else ""))
        if detail >= 1:
            samples = sorted(logs.get("samples") or [], key=lambda s: 0 if _CONN_LOG.search(s) else 1)
            for s in samples[: max(1, rows_n - 2)]:
                out.append(f"  - 대표: {_trim(s, line_n)}")
        if detail >= 2:
            for u in (logs.get("unclassified") or [])[: rows_n - 1]:
                out.append(f"  - 미분류 {within}{u['count']}건: {_trim(u['line'], line_n)}")
        if not logs["patterns"] and not logs.get("unclassified"):
            out.append("  - 받은 로그가 없어 오류 패턴을 판단하지 못함." if "받은 로그 0줄" in str(logs.get("coverage")) else
                       "  - 분석한 줄에는 알려진 오류 패턴 없음." if within else "  - 알려진 오류 패턴 없음.")
    else:
        out.append(f"- {logs.get('error', FAILED)}.")
    if topic is not None and mounted.get("logs"):
        if "patterns" in topic:
            # The coverage after its window: "이 기간 로그 6줄 중 그 말이 든 줄 4줄, 그중 오류 후보 0줄 ...".
            cov = _after_window(topic.get("coverage")) or "읽음"
            if detail <= 1:
                cov = _no_parens(cov)          # the parentheses explain; the counts stay
            if detail == 0:
                cov = re.sub(r"^이 기간 로그 \d+줄 중 ", "", cov).replace("그중 ", "")
            out.append(f"- hostd/vpxa 로그: {_trim(cov, line_n + 40)}")
            shown = {p["pattern"] for p in logs.get("patterns") or []}
            t_within = "분석한 줄 중 " if topic.get("sampled") else ""
            for p in [p for p in topic["patterns"] if p["pattern"] not in shown][:rows_n]:
                out.append(f"  - 패턴 {p['pattern']} {p['severity']} {t_within}{p['count']}건" + (f" ({p['when']})" if p.get("when") and detail >= 2 else ""))
            if detail >= 1:
                seen_lines = set(logs.get("samples") or [])
                for s in [s for s in topic.get("samples") or [] if s not in seen_lines][: max(1, rows_n - 2)]:
                    out.append(f"  - 대표: {_trim(s, line_n)}")
            if detail >= 2:
                seen_un = {u["line"] for u in logs.get("unclassified") or []}
                for u in [u for u in topic.get("unclassified") or [] if u["line"] not in seen_un][: rows_n - 1]:
                    out.append(f"  - 미분류 {t_within}{u['count']}건: {_trim(u['line'], line_n)}")
        else:
            out.append(f"- hostd/vpxa 로그: {topic.get('error', FAILED)}.")

    out += _avi_lines(mounted, avi, rows_n)
    seen, cause, missing = judged if judged is not None else verdict(name, connection, state, alarms, ops, logs, topic)
    if mounted.get("avi") and (avi or {}).get("bad"):
        # Avi's own failures are evidence read, not a guess: said beside the verdict, after the three products' causes.
        cause = list(cause) + [f"Avi: {b.lstrip('✖ ')}" for b in avi["bad"][:2]]
    if mounted.get("avi") and "error" in (avi or {"error": 1}):
        missing = list(missing) + ["Avi"]
    out += ["", "종합 판단"]
    if seen and detail >= 1:
        out.append("- 확인한 것: " + "; ".join(seen[: rows_n + 1]) + ".")
    for c in cause[: rows_n + 1 if detail >= 1 else 1]:
        out.append(f"- {c}")
    if missing:
        out.append("- 확인하지 못한 것: " + "; ".join(missing) + ".")
    return "\n".join(out)


# Avi in a cause analysis, only where avi_query is mounted (admin 12-06 21:11). The name is first asked as a service
# (avi_mcp.check.service_check: its engines, hosts, pool servers, alerts); a name Avi has no service of is looked for
# among the summary's problem objects -- a VS, a pool, an engine of that name, or an engine on that host.
AVI_CHECK_REQUEST = "{name} 점검"


def _names(name: str, text: str) -> bool:
    """The name as a whole token of the text ("esx1" is not in "esx10.lab"; "esx10" and "esx10.lab.local" are in
    "esx10.lab") -- review R931-1 P1-2: a substring gave esx1 the cause of esx10's engine."""
    # An address is no FQDN: its "10" is in every other address and in "최근 10일".
    address = re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", name or "")
    if address:
        return bool(re.search(rf"(?<![A-Za-z0-9_.-]){re.escape(name)}(?![A-Za-z0-9_-]|\.\d)", text or ""))
    for key in dict.fromkeys([name, name.split(".")[0]]):
        if key and re.search(rf"(?<![A-Za-z0-9_-]){re.escape(key)}(?![A-Za-z0-9_-])", text or "", re.I):
            return True
    return False


def _checked_names(reply: str) -> List[str]:
    """The services Avi's check answer lists: the first cell of the rows of its VS table only -- the table whose header is
    "| 가상 서비스 | 상태 |" (the engine table also starts with 가상 서비스; a pool's name is no service, R931-2 P3-B)."""
    out, inside = [], False
    for line in (reply or "").splitlines():
        if not line.startswith("|"):
            inside = False
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells[:2] == ["가상 서비스", "상태"]:
            inside = True
        elif inside and cells and not cells[0].startswith("---"):
            out.append(cells[0])
    return out


async def read_avi(name: str, ask: "Asker") -> Dict[str, Any]:
    """{"lines": [...], "bad": [...]} for the section, {"none": True} when Avi has nothing about the name, or {"error"}."""
    got, why = await ask("avi_check", "avi_query", {"request": AVI_CHECK_REQUEST.format(name=name), "name": name})
    if why:
        return {"error": f"Avi 가 {why}"}
    # Avi matches the name as a part ("app" finds app-vs): its check counts only when a service of exactly that name is in
    # it (review R931-1 P1-2).
    if (isinstance(got, dict) and got.get("kind") == "check" and got.get("found")
            and any(n.lower() == name.lower() for n in _checked_names(str(got.get("reply") or "")))):
        verdict = [str(v) for v in got.get("verdict") or []]
        head = str(got.get("reply") or "").split("\n", 1)[0]
        return {"lines": [head] + verdict, "bad": [v for v in verdict if v.startswith("✖")]}
    got, why = await ask("avi_summary", "avi_query", {"request": "Avi 상태 요약해줘"})
    if why:
        return {"error": f"Avi 가 {why}"}
    if not isinstance(got, dict) or got.get("kind") != "summary":
        return {"error": "Avi 가 요약을 돌려주지 않음"}
    mine = [r for r in got.get("problems") or [] if isinstance(r, dict)
            and (str(r.get("name", "")).lower() == name.lower() or _names(name, str(r.get("why", ""))))]
    if not mine:
        return {"none": True, "complete": bool(got.get("complete"))}
    lines = [f"✖ {r.get('kind')} {r.get('name')}: {r.get('state')}" + (f" ({r.get('why')})" if r.get("why") else "") for r in mine]
    return {"lines": lines, "bad": lines}


def _avi_lines(mounted: Dict[str, bool], avi: Optional[Dict[str, Any]], rows_n: int) -> List[str]:
    if not mounted.get("avi"):
        return []
    out = ["", "Avi 로드 밸런서"]
    avi = avi or {"error": FAILED}
    if "lines" in avi:
        out += [f"- {line}" for line in avi["lines"][: rows_n + 1]]
    elif avi.get("none"):
        out.append("- 이 대상과 관련된 Avi 문제 객체 없음" + ("" if avi.get("complete") else "(일부 목록을 읽지 못함)") + ".")
    else:
        out.append(f"- {avi.get('error', FAILED)}.")
    return out


def followups(name: str, connection: bool) -> List[str]:
    # The remedy first (admin, 10-26 22:21): after a cause, the next question is what to do
    # about it; the state and alert lists come after.
    first = "ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘" if connection else f"{name} 로그에 오류 있어?"
    return [first, "ESXi 호스트 목록이랑 연결 상태 보여줘", f"{name} 알림 보여줘"]


def build(name: str, request: str, mounted: Dict[str, bool], connection: bool, state: Dict[str, Any],
          alarms: Dict[str, Any], ops: Dict[str, Any], logs: Dict[str, Any], topic: Optional[Dict[str, Any]],
          read: Dict[str, str], limit: Optional[int] = None, avi: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The payload the model gets, within the cap: the fullest level of detail that fits, the
    follow-ups dropped before the verdict."""
    limit = limit or cap()
    base = {"status": "ok", "ok": True,
            "note": ("vCenter, Operations and Logs read in one call; print `reply` as is, add no cause of your "
                     "own. A section that says 읽지 못함 was not read: do not fill it in."),
            "used": {"source": "gateway-incident", "read": read}}
    judged = verdict(name, connection, state, alarms, ops, logs, topic)
    # The fullest level of detail that fits; past every size, the smallest (its reply still answers).
    replies = (compose(name, request, mounted, connection, state, alarms, ops, logs, topic, detail, judged=judged, avi=avi)
               for detail in (3, 2, 1, 0))
    out = fullest_fitting(base, replies, followups(name, connection), limit)
    # The host's log patterns on a time axis (first~last) when it fits with the verdict, else as a chip
    # that draws it alone (charts.py, admin 10-29). The patterns' `when` is their span column.
    from . import charts
    if charts.enabled() and "patterns" in logs:
        pats = [dict(p, span=p.get("when", "")) for p in logs["patterns"]]
        # The window Logs read ("알림 1시간 전부터", "지난 7일") from its first line, not the sentence's period word.
        m = re.search(r"\d{2}-\d{2} \d{2}:\d{2} ~ \d{2}-\d{2} \d{2}:\d{2} KST \(([^)]*)\)", logs.get("coverage") or "")
        found = charts.logs_pattern_charts("", pats, window=m.group(1) if m else "분석 구간", host=name)
        charts.attach(out, [c for c in found if c.kind == "gantt"], limit, chips_too=False)
    return out


Call = Callable[[str, Dict[str, Any]], Awaitable[Optional[Dict[str, Any]]]]


class Asker:
    """One merged answer's product calls: each held to `timeout` seconds and to what is left of
    `budget` (asyncio.TimeoutError past either), and to `max_calls` in all when given. The outcome
    of each call is kept under its key in `read` ("ok", "timeout", "failed", "skipped"), which the
    payload's `used.read` shows the model. issues.run shares this; the limits are read when the run
    starts, so a test may set a module's CALL_TIMEOUT / TOTAL_BUDGET before calling it."""

    def __init__(self, call: Call, timeout: float, budget: float, max_calls: Optional[int] = None):
        self._call = call
        self._timeout = timeout
        self._max_calls = max_calls
        self._loop = asyncio.get_running_loop()
        self._deadline = self._loop.time() + budget
        self.read: Dict[str, str] = {}
        self.calls = 0

    async def __call__(self, key: str, tool: str, arguments: Dict[str, Any],
                       via: Optional[Call] = None) -> Tuple[Optional[Dict[str, Any]], str]:
        # `via`: another way to the product (a fleet copy's own client, infra.Site.call) under the same limits -- one
        # answer's reads of several vCenters share its time and its number of calls (statefine.py).
        left = min(self._timeout, self._deadline - self._loop.time())
        if left <= 0 or (self._max_calls is not None and self.calls >= self._max_calls):
            self.read[key] = "timeout" if left <= 0 else "skipped"
            return None, SLOW
        self.calls += 1
        try:
            got = await asyncio.wait_for((via or self._call)(tool, arguments), left)
        except asyncio.TimeoutError:
            self.read[key] = "timeout"
            return None, SLOW
        except NotAsked:
            # Not a failure: the question was held back on purpose; "skipped" as vmotionsum's vCenter lane says it.
            self.read[key] = "skipped"
            return None, NOT_ASKED
        except Exception:  # noqa: BLE001 - said in the section, never a crash
            self.read[key] = "failed"
            return None, FAILED
        self.read[key] = "ok"
        return got, ""


async def run(name: str, request: str, mounted: Dict[str, bool], call: Call, alert: str = "",
              limit: Optional[int] = None, host: bool = False) -> Dict[str, Any]:
    """Read the three products in turn and merge.

    Args:
        name: The object the question is about.
        request: The user's sentence, given to logs_incident unchanged.
        mounted: {"vcenter", "ops", "logs"}: which products this gateway mounts.
        call: call(tool, arguments) -> the product's payload; raises on failure. Each call is held to
            CALL_TIMEOUT and to what is left of TOTAL_BUDGET (asyncio.TimeoutError past either).
        alert: logs_incident's `alert` topic, when the sentence names one (handover.topic_alert).
        host: Operations said the name is a host (colourkind.py): its connection state is read whatever the name's
            shape -- "ks-host-11" got "ESXi 호스트 이름이 아니어서 읽지 않음" beside a host Operations had confirmed (R748-1).
    """
    ask = Asker(call, CALL_TIMEOUT, TOTAL_BUDGET)
    state: Dict[str, Any] = {}
    alarms: Dict[str, Any] = {}
    if mounted.get("vcenter"):
        if host or HOST_LIKE.search(name):
            got, why = await ask("vcenter_state", "vcenter_query", {"request": state_request(name), "name": name})
            state = read_state(got, bool(HOST_LIKE.search(name))) if not why else {"error": f"vCenter 가 {why}"}
        else:
            state = {"skipped": name}
        got, why = await ask("vcenter_alarms", "vcenter_query", {"request": VC_ALARM_REQUEST, "name": name})
        alarms = read_vc_alarms(got) if not why else {"error": f"vCenter 가 {why}"}
    ops: Dict[str, Any] = {}
    if mounted.get("ops"):
        got, why = await ask("ops_alerts", "ops_query", {"request": ops_request(name), "name": name})
        ops = read_ops(got) if not why else {"error": f"Operations 가 {why}"}
    logs: Dict[str, Any] = {}
    topic: Optional[Dict[str, Any]] = None
    kb_followup = None
    # The fault is the vCenter link when the question, vCenter's state or alarm, or an Operations
    # alert says so: then the agents' own lines are the evidence, whatever the incident picked.
    connection = bool(CONNECTION_FAULT.search(request)) or connection_evidence(state, alarms, ops)
    if mounted.get("logs"):
        args: Dict[str, Any] = {"request": request, "name": name}
        if alert:
            args["alert"] = alert
        got, why = await ask("logs_incident", "logs_incident", args)
        logs = read_logs(got) if not why else {"error": f"Logs 가 {why}"}
        # The KB the logs answer pins (its kb_followup) travels on: "해결 방법" after this answer
        # opens it, as after a logs answer (handover._remember takes it off the payload).
        kb_followup = got.get("kb_followup") if isinstance(got, dict) else None
        # ... or the Logs answer's own alert line, when there is one.
        connection = connection or bool(_CONN_ALERT.search(str(logs.get("alert") or "")))
        # A period asked back is not read by the agents' lines either: the last day's stood under "로그를 조회하지 않았음" as "이 기간 로그".
        if connection and not (isinstance(got, dict) and (got.get("used") or {}).get("query") == "period not read"):
            got, why = await ask("logs_topic", "logs_query", {"request": logs_topic_request(name), "name": name})
            topic = read_logs(got) if not why else {"error": f"Logs 가 {why}"}
    avi = await read_avi(name, ask) if mounted.get("avi") else None
    out = build(name, request, mounted, connection, state, alarms, ops, logs, topic, ask.read, limit, avi=avi)
    if kb_followup:
        out["kb_followup"] = kb_followup
    return out
