"""Sentences only VCF Operations answers, sent to it whichever tool the model picked (#1164).

B asked the 66 October questions again on 159 (2026-12-22): six got another product's answer. The gateway's own rungs had
nothing for them, so the tool the model chose stood -- logs_incident takes the worst alert anywhere when it finds no topic
("Precheck 실패 원인" became an expired NSX password), vcenter_query lists VMs for "undersized", nsx_query its own alarm
definitions -- while ops_query had the right answer to every one of them.

Two conditions, both needed (QA of #1164, round 1):
- Operations itself reads the sentence as that subject (backends.ops_topic) and reads every word of time in it
  (backends.ops_period). The first round decided with copies of its words, and moved "통신 끊김", "지난밤" and "과배정된 VM" to
  a no_match or a 30-day default.
- what is left once the subject's words are out is asking words only, an allow-list (docs/KOREAN-PHRASING-CHECKLIST.md):
  Operations' readers are broad ("끊긴" anywhere is a disconnect), and one unknown word keeps the route the sentence had.
What a neighbour asks of another product is said beside each topic.
"""
from __future__ import annotations

import re
import time
from typing import Any, Optional

from . import backends

# The route reasons (handover._ops_own). Operations' refusal is the answer ("0 definitions", "no such host"): the tool the
# model chose would give the very answers #1164 reports -- every VM for "undersized", NSX's own definitions, the log
# search the precheck's cause was made up from. Only an Operations that could not be reached (unreachable) is no answer.
TOPIC = "operations topic"
PRECHECK = "upgrade precheck"

_JOSA = r"(?:이|가|은|는|을|를|의|에|도|만|과|와|이랑|랑|하고|로|으로|에서|엔|들|야|요)*"
_CAUSE = re.compile(r"원인|이유|왜|(?<![a-z])(?:why|root\s+cause|cause)(?![a-z])", re.I)
_ASK = (r"알려\s*줘|알려\s*주세요|알려|보여\s*줘|보여\s*주세요|보여|줘|주세요|줄래|좀|(?:확인|분석|정리|추천)?(?:해\s*(?:줘|주세요|봐)?)?|찾아(?:줘|주세요|봐)?|봐"
        r"|show|me|tell|the|is|are|what|please|list|any|there|for|of|in|with|do|we|have")
_WHAT = r"뭐|뭐지|뭔지|무엇|무엇인가|뭔가|인지|인가|있어|있나|있는지|있습니까"


def _only(text: str, words: str, request: str = "") -> bool:
    """Whether every token of `text` is one of `words`, with at most particles after it -- or, given `request`, a part of the
    period Operations reads in it: without the token the period is another one or none. "어제 아침", "어젯밤 2시" are read as
    the whole day or night, so "아침" and "2시" are words Operations did not read and the sentence stays."""
    known = re.compile(rf"(?:{words}){_JOSA}|{_JOSA}", re.I)
    left = [t for t in re.split(r"[\s,.?!·/()\[\]\"'“”‘’:;~]+", text) if t and not known.fullmatch(t)]
    if not left:
        return True
    if not request or len(left) > 6:
        return False
    return backends.ops_reads_the_words(request, left, int(time.time() * 1000))


# 1. "어젯밤 ESX08 호스트가 Not Responding 상태가 된 원인이 뭐야?" -- a host that dropped off vCenter in a PERIOD. Without a period the
# merged analysis (incident.py) answers and comes first; with one the design leaves it to Operations, which reads the
# disconnect alerts of that period, but no rung sent it there. A period Operations cannot read ("지난밤", "14시", "last
# night") stays: it would answer with its default 30 days. Not: a fix or a document, "로그" (the log lines), an alert's
# name ("GPU is not responding 알림"), a device or a VM, a general "호스트가 끊기는 원인" with no time (the documents').
_ESX = re.compile(r"(?<![\w.-])(?:[a-z0-9]+-)*esxi?-?\d+(?:\.[a-z0-9.-]+)?(?![a-z0-9_-])", re.I)
_HOST = re.compile(r"호스트|(?<![a-z])(?:hosts?|esxi?)(?![a-z0-9_-])", re.I)


# One hour of the night: Operations reads it only in a sentence that says nothing beside the object and what is asked of it (timeofday.night_hour), so it stays with the product
# that was asked.
_NIGHT_HOUR = re.compile(r"(?:간밤|지난\s*밤)\s*(?:에\s*)?\d{1,2}\s*(?:시(?!간)|:\d\d)(?!\s*(?:\d{1,2}\s*분\s*|반\s*)?(?:부터|에서|[~∼〜–-]))")


def host_lost(text: str) -> bool:
    if _NIGHT_HOUR.search(text):
        return False
    if not (_CAUSE.search(text) and (_ESX.search(text) or _HOST.search(text)) and backends.ops_period(text, int(time.time() * 1000))):
        return False
    rest, _ = backends.ops_words_out(text, "disconnect")
    for rx in (_CAUSE, _ESX, _HOST):
        rest = rx.sub(" ", rest)
    return _only(rest, _ASK + "|" + _WHAT + r"|상태|된|됐어|됐는지|됐지|됐을까|되었는지|되었어|빠진|빠졌어|vcenter|did|was|go|went|get|got|from", text)


# 2. "HA Admission Control은 슬롯 방식과 퍼센트 방식 중 우리 환경에 어느 쪽이 맞아?" -- the clusters' setting and room beside the two ways.
# Only when this environment (or a named cluster) is what is asked: the difference between the two, how to set them and
# which is better in general are the documents'.
_HA = re.compile(r"admission\s*control|어드미션\s*컨트롤|(?<![a-z])ha(?![a-z])", re.I)
_SLOT = re.compile(r"슬롯|(?<![a-z])slots?(?![a-z])", re.I)
_PERCENT = re.compile(r"퍼센트|퍼센티지|백분율|비율|percent(?:age)?|%", re.I)
_HERE = re.compile(r"우리|저희|이\s*환경|현재\s*환경|(?<![a-z])(?:our|this)\s+(?:environment|cluster)(?![a-z])|(?<![\w.-])[\w.-]*cl\d+(?![a-z0-9_-])", re.I)
_CHOICE = re.compile(r"어느|어떤|어떻|뭐가|무엇이|맞|적합|적절|나아|나은|낫|좋|추천|권장|(?<![a-z])(?:which|better|right|suitable)(?![a-z])", re.I)


def ha_choice(text: str) -> bool:
    if not all(rx.search(text) for rx in (_HA, _SLOT, _PERCENT, _HERE, _CHOICE)):
        return False
    for rx in (_HA, _SLOT, _PERCENT, _HERE):
        text = rx.sub(" ", text)
    return _only(text, _ASK + "|" + _WHAT + r"|vsphere|방식|정책|기반|중|중에|가운데|환경|클러스터|쪽|것|게|어느|어떤|뭐가|맞아|맞을까|맞는지|맞나|적합해|적합한지|적합할까"
                              r"|적절해|적절한지|나아|나은지|나을까|나은|낫나|낫지|좋아|좋을까|좋은지|추천|추천해|권장|vs|or|and|which|better|right|suitable|policy|cluster|based|our|environment")


# 3. "업그레이드 Precheck가 실패했는데 로그를 보고 원인을 알려줘" -- the result is SDDC Manager's and none of these products reads it.
# Operations says that; the log tools answered with whatever else was wrong and the model called it the cause. Only a
# failure that happened, or the question already sent to a log tool: "Precheck 실패 원인" in general is a document's.
# Not: the vSAN maintenance-mode pre-check, a component or an object named, "실패 로그 보여줘" (the lines themselves).
_PRE = re.compile(r"(?:upgrade|업그레이드)\s*(?:의\s*)?(?:pre-?\s?checks?|프리\s*체크|사전\s*점검)|(?<![a-z])pre-?checks?(?![a-z])|프리\s*체크", re.I)
_FAILED = re.compile(r"실패[가-힣]*|(?<![a-z])fail(?:s|ed|ure)?(?![a-z])", re.I)
_HAPPENED = re.compile(r"실패(?:했|됐|되었|하였|한\s*상태)|(?<![a-z])failed(?![a-z])|로그[가-힣]*\s*(?:보고|확인|분석|봐서)", re.I)


def precheck_cause(text: str, from_logs: bool = False) -> bool:
    if not (_CAUSE.search(text) and _PRE.search(text) and _FAILED.search(text) and (from_logs or _HAPPENED.search(text))):
        return False
    rest = text
    for rx in (_PRE, _FAILED, _CAUSE):
        rest = rx.sub(" ", rest)
    return _only(rest, _ASK + "|" + _WHAT + r"|업그레이드|upgrade|vcf|로그|logs?|보고|봐서|확인하고|확인해서|분석해서|근거|look|at|and|did|check|my|our", text)


# 4. "GPU 호스트별 vGPU 프로파일 할당 현황을 보여줘" -- cards, sharing mode and profile memory per HOST. vCenter's answer is its VMs with
# their profile, which stays the answer when the host is not what it is counted by ("vGPU 프로파일 할당된 VM").
_GPU = re.compile(r"(?<![a-z])v?gpus?(?![a-z])|지피유", re.I)
_PER_HOST = re.compile(r"호스트\s*(?:별|마다|당)|(?:gpu|지피유)\s*호스트|(?:per|by)\s+host|gpu\s+hosts?", re.I)
_ASSIGNED = re.compile(r"할당|프로파일|프로필|allocat\w*|assign\w*|profiles?", re.I)


def gpu_by_host(text: str) -> bool:
    if not all(rx.search(text) for rx in (_GPU, _PER_HOST, _ASSIGNED)) or re.search(r"호스트\s*프로파일", text):
        return False            # "호스트 프로파일" is vSphere's Host Profile
    for rx in (_PER_HOST, _GPU, _ASSIGNED):
        text = rx.sub(" ", text)
    return _only(text, _ASK + r"|현황|목록|리스트|된|상태|현재|지금|전체|각|호스트|별|status|each|current")


# 5. "할당이 부족한(undersized) VM 있어?" -- Operations' Rightsizing verdict. Not: what the word means, how to resize, one VM named.
_VM = re.compile(r"(?<![a-z])vms?(?![a-z])|가상\s*머신", re.I)


def sizing(text: str) -> bool:
    if not _VM.search(text) or re.search(r"적정\s*크기", text):
        return False            # "VM 적정 크기 알려줘" may ask how a size is worked out: the documents'
    rest, said = backends.ops_words_out(_VM.sub(" ", text), "rightsize")
    # One side turned down needs the other beside it: "undersized 아닌 VM" alone is neither list.
    turned = "|말고|아니라|아닌|아님" if said > 1 else ""
    return said > 0 and _only(rest, _ASK + r"|있어|있나|있는지|있습니까|목록|리스트|현황|몇|몇개|개|대|대야|개야|대상|권장|후보|현재|지금|전체|중|것|거|된|인" + turned)


# 6. '경보 정의 중 "host cpu" 와 관련된 것 보여줘' -- the definitions, not the alerts raised. vcenter_query hands this on by itself and
# logs_query's alert-list rung takes it; nsx_query answered with its own definitions and logs_incident with one alert.
# "NSX 알람 정의" stays NSX's, and best practice, how to make or change one stays the documents'. The model often drops the
# product's name on its way to nsx_query ("알람 정의 보여줘"), so from there only a subject NSX does not have moves it.
_DEFINITION = re.compile(r"(?:경보|알림|알람|(?<![a-z])(?:alerts?|alarms?))\s*(?:의\s*)?(?:정의|definitions?(?![a-z]))", re.I)
_NSX = re.compile(r"(?<![a-z])(?:nsx|edge|tier-?[01]|bgp)(?![a-z])|엣지|에지", re.I)
_NOT_NSX = re.compile(r"호스트|데이터스토어|(?<![a-z])(?:hosts?|esxi?|vms?|v?gpus?|datastores?)(?![a-z])", re.I)
_QUOTED = re.compile(r"[\"“”'‘’][^\"“”'‘’]{2,60}[\"“”'‘’]")


def alert_definitions(text: str) -> bool:
    if not _DEFINITION.search(text) or _NSX.search(text):
        return False
    text = _QUOTED.sub(" ", _DEFINITION.sub(" ", text))
    return _only(text, _ASK + r"|중|중에|중에서|관련|관련된|관련한|들어간|포함된|포함한|것|거|목록|리스트|현황|몇|몇개|개|개야|개수|이름|있어|있는지|전체|종류|별"
                              r"|gpu|cpu|온도|메모리|디스크|호스트|클러스터|데이터스토어|vms?|vcf|operations|오퍼레이션|related|to|named|host|memory")


def route(source: str, request: str, name: str = "") -> str:
    """TOPIC or PRECHECK when Operations owns the sentence and the model asked `source`; "" leaves it where it is.
    The two lists over every host or VM move only without a `name`: one host's cards or one VM's size is another question."""
    text = request or ""
    if len(text) > 300:
        return ""           # a pasted log or a report is no question of these, and every reader below scans it
    logs = source.startswith("logs_")
    read = backends.ops_topic(text, name)
    if read == "precheck":
        return PRECHECK if precheck_cause(text, from_logs=logs) else ""
    if read == "definitions":
        # vCenter's own refusal already names Operations here, with vCenter's reading of its alarm words first (as on main).
        if source == "vcenter_query" or not alert_definitions(text):
            return ""
        return TOPIC if not source.startswith("nsx_") or _NOT_NSX.search(text) else ""
    asks = {"disconnect": host_lost, "ha": ha_choice, "gpu": gpu_by_host, "rightsize": sizing}.get(read)
    return TOPIC if asks is not None and asks(text) else ""


# The client's own errors (httpx's names, its failed login) and the two statuses of a refused account. A 500 or a 404 is an
# Operations that answered: its "조회 실패" stands.
_UNREACHED = re.compile(r"\bHTTP 40[13]\b|\b(?:Connect|Read|Write|Pool|Network|RemoteProtocol)\w*(?:Error|Timeout)\b|\bTimeout\w*|login failed|unreachable", re.I)


def unreachable(payload: Optional[dict]) -> str:
    """Why Operations could not be asked at all (no connection, a refused account), or "" when it answered."""
    if not isinstance(payload, dict):
        return ""
    if payload.get("status") in (401, 403):
        return f"HTTP {payload['status']}"
    detail: Any = payload.get("detail") if payload.get("error") else ""
    # "failed" first: a not_found quoting the question may hold a status or a name of its own.
    found = _UNREACHED.search(str(detail)) if "failed" in str(detail) or payload.get("error") == "request_failed" else None
    return found.group(0) if found else ""


# "esx08.rainbow.lab vCenter disconnect 알람 0건입니다 … 기간(Period) 2026-12-27 18:00 ~ 2026-12-28 09:00 · 확인할 곳(Where to check)
# vCenter Events, ESXi logs (vpxa, hostd)": product_mcp's zero answer, read and not imported.
_NO_DISCONNECT = re.compile(r"vCenter disconnect 알람 0건입니다.*?기간\(Period\) (\d{4}-\d\d-\d\d \d\d:\d\d ~ \d{4}-\d\d-\d\d \d\d:\d\d)", re.S)


def logs_chip(payload: Optional[dict]) -> str:
    """The question that reads the logs Operations' "0 disconnect alarms" points to: one host's hostd/vpxa lines in the very
    period it read. "" for any other answer. Asked of a log tool, "지난밤 esx08 연결 끊긴 원인" ended in being told to go and
    look at the ESXi logs, with three chips about something else (158, 2026-12-28)."""
    if not isinstance(payload, dict):
        return ""
    said = _NO_DISCONNECT.search(str(payload.get("reply") or ""))
    hosts = (payload.get("used") or {}).get("hosts")
    if not said or not isinstance(hosts, list) or len(hosts) != 1:
        return ""
    return f"{hosts[0]} {said.group(1)} hostd vpxa 로그 보여줘"
