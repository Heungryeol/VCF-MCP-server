"""Operations for Networks questions answered in one tool call: which kind the sentence asks about, a search, one bulk
fetch of the hits, and a short table.

Kinds (first match wins):
  out_of_scope  firewall path, micro-segmentation, how-to, write requests, another product's objects, or nothing this
                server reads -- said as such, never answered with a table (Avi review #878, NI review #881 P1-1)
  flow          통신·트래픽·흐름·flow + a VM name (and a peer)  search Flow between the two VMs, or to/from one
  problem       문제·이슈·이벤트·problem·event                  search ProblemEvent (open ones unless asked otherwise);
                also 알림·알람·alert when the sentence names Operations for Networks (stage 2): NI shows a triggered
                problem-type alert, built-in or search-based, as an open problem event
  vm            a VM name with a VM word (IP·주소·정보·보안 그룹) search VirtualMachine by name
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import json
import logging
import os
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from . import doubt, flowrank, reading, shorten
from .api_client import NiClient, NiError
from .config import Config

log = logging.getLogger("ni_mcp.service")

# "어떻게" alone is also "how is it" ("통신 상태 어떻게 돼?"): only "어떻게 해/설정/만들…" is a how-to (as in avi_mcp).
_OUT_OF_SCOPE = re.compile(
    r"방화벽\s*(?:경로|규칙|정책)|firewall\s*(?:path|rules?|polic)|경로\s*분석|path\s*(?:analysis|trace)|"
    r"마이크로\s*세그|micro[- ]?seg|애플리케이션\s*(?:발견|탐색)|application\s*discovery|"
    r"어떻게\s*(?:해|하|설정|만들|바꾸|바꿔|구성|추가|삭제)|방법|하려면|how\s+(?:to|do\s+i)|configure|설정\s*(?:변경|방법)|"
    r"만들어|생성해|추가해|삭제해|지워|변경해|바꿔|차트|그래프|charts?\b|graphs?\b|"
    # Change-type alerts live under Changes, and alert definitions are settings: neither is a problem event (stage 2).
    # Every word _ALERT takes, and up to two words between ("NI 알림 이메일 설정") (#885 review P2-2, P3).
    r"변경\s*(?:알림|알람|경보)|change\s*(?:alerts?|alarms?)|"
    # "… 정의 말고 지금 뜬 거" puts the settings aside: that one is not a settings question (#885 round 2 P3-a).
    r"(?:알림|알람|경보|alerts?|alarms?)\s*(?:\S+\s+){0,2}?(?:설정|정의|규칙|definitions?|rules?|settings?)(?!\S*\s*(?:말고|빼고|제외))", re.I)
# Another product named without Operations for Networks: its alarms and objects are not these problem events.
# Letter boundaries, not \b: "NSX의" (a particle right after) must read as NSX too (#881 round 2 N2).
_OTHER_PRODUCT = re.compile(r"(?<![A-Za-z])(?:NSX|Avi|ALB|Ops)(?![A-Za-z])|vCenter|VCF\s*Operations(?!\s*for\s*Networks)|오퍼레이션즈", re.I)
# Letter boundaries for NI as for _OTHER_PRODUCT: "NI알림", "NI의 알림" (a Korean letter is \w, so \b failed; #885 P2-1);
# not inside a host or VM name ("web-ni-01", "ni-gw-01" -- #885 round 2 P3-b).
_OURS = re.compile(r"Operations\s*for\s*Networks|Network\s*Insight|(?<![\w-])NI(?![A-Za-z0-9-])|vRNI|네트워크\s*인사이트", re.I)
# NI calls them problems / events; 알림·알람 belong to Avi, NSX and Operations (NI review #881 P1-1).
_PROBLEM = re.compile(r"문제|이슈|이벤트|problems?\b|issues?\b|events?\b|괜찮|이상\s*(?:이|은|는)?\s*(?:있|없)|뜬\s*거|떴|healthy|any\s*thing\s*wrong", re.I)
# NI's own alerts (stage 2, admin 12-01): only with NI named -- 알림·알람 alone are Avi's, NSX's and Operations' (#881 P1-1).
_ALERT = re.compile(r"알림|알람|경보|alerts?\b|alarms?\b", re.I)
_FLOW = re.compile(r"통신|트래픽|흐름|플로우|flows?\b|traffic|연결\s*(?:돼|되|됐|상태|기록|내역)|주고받|talk", re.I)
_VM_WORD = re.compile(r"\bIP\b|아이피|주소|address|정보|info|보안\s*그룹|security\s*groups?|\bOS\b|가상\s*머신|\bVM\b", re.I)
# "상태"·"보여줘" alone name no topic: with a name they mean the VM itself, unless another topic is in the sentence
# (#881 round 3 R3-1: "web-01 로그 보여줘" got the VM table).
_VM_WEAK = re.compile(r"상태|보여|어디|status|show", re.I)
_OTHER_TOPIC = re.compile(r"로그|logs?\b|CPU|메모리|memory|디스크|disk|성능|performance|사용률|usage|스냅샷|snapshot|백업|backup|"
                         r"이력|history|vMotion|알림|알람|alert|alarm|용량|capacity|온도|전원|power", re.I)
# Closed ones too only when asked so. "지난"·"전체"·"all" are a period or a quantity, not closed problems (P2), and
# "열린"·"open" always keeps the open filter.
_CLOSED = re.compile(r"닫힌|종료된|해결된|해제된|(?<![a-z])(?:closed|resolved|cleared)", re.I)
_OPEN = re.compile(r"열린|진행\s*중|open\b", re.I)
# "심각도" / "severity" orders by severity; it does not mean "critical only" (P2).
_SEVERE = re.compile(r"심각(?!도)|중요|크리티컬|critical(?!ity)|severe(?!ity)", re.I)
# "경고 수준만" listed all 63 problems, criticals first (159, 12-02 round 2). Only the level word with a "only/level" mark:
# a bare "경고" is also how Koreans say "alert" ("경고 떴어?").
_WARNING_ONLY = re.compile(r"(?:경고\s*(?:수준|등급|레벨|단계)|warning\s*level)(?!\s*(?:이상|부터|위로|넘는|초과|or\s*above|and\s*above|or\s*higher))"
                           r"|경고(?:인\s*것|만)|warnings?\s*only|only\s*warnings?", re.I)
_OLDEST = re.compile(r"오래된\s*(?:순|것\s*부터|거\s*부터)|옛날\s*(?:순|것\s*부터)|oldest\s*first", re.I)
_TODAY = re.compile(r"오늘|today", re.I)
_YESTERDAY = re.compile(r"어제|yesterday", re.I)
_SINCE_YESTERDAY = re.compile(r"어제[^,.?!]{0,8}?(?:부터|이후)|since\s*yesterday", re.I)
# "A 말고 / 빼고 / except A": a topic or port said this way is the one NOT wanted (#893 review P2-1) -- nothing is cut.
# The negation may sit a few words on in the same clause ("라이선스 만료 알림 말고", "BGP 관련 문제는 빼고") -- one word
# only took the neighbours of the tested sentence the wrong way (#893 review round 2 P2-A). "아닌지" asks, it does not negate.
_NOT_AFTER = re.compile(r"^[^,.?!]{0,15}?(?:말고|빼고|제외|외에|외의|외(?![부국래])\s|아닌(?!지)|아니라|except)", re.I)
_NOT_BEFORE = re.compile(r"(?:except|other\s*than|besides|not)\s*$", re.I)
# Problem-name topics (NI's names are CamelCase event types: NSXTLogicalPortOperationalStatusDownEvent). Matched on
# the name among what was read; "NI 포트 다운 문제" and "NI BGP 관련 문제" listed every problem (159, 12-02 round 2).
# The words the table itself uses for an event come first, made from its own list: what it shows can be asked for and left out by that name
# ("BGP 이웃 다운이랑 esx09 빼고" showed the BGP ones alone, as "BGP" was all that was read of it).
# Not "인증서 만료": the table says it of an expired one alone, and a question means the ones about to expire as well (QA round 8).
_TABLE_TOPICS = tuple((re.compile(re.escape(words).replace("NSX\\ ", r"(?:NSX\s*)?").replace("\\ ", r"\s*"), re.I), code, words) for code, words in shorten.EVENT_WORDS if words != "인증서 만료")
_TOPICS = _TABLE_TOPICS + (
    # Case kept on the name side: "Port.*Down" with re.I took NSXTTransportNodeConnectionDownEvent (#893 review P3-2).
    (re.compile(r"포트\s*(?:가\s*)?다운(?!그레이드|로드)|port\s*(?:is\s*)?down", re.I), re.compile(r"(?<!Trans)(?<!Re)(?<!Sup)Port\w*Down"), "포트 다운"),
    (re.compile(r"링크\s*(?:가\s*)?다운(?!그레이드|로드)|link\s*(?:is\s*)?down", re.I), re.compile(r"[Ll]ink\w*Down"), "링크 다운"),   # Uplink too (#893 r2 P2-B)
    (re.compile(r"(?<![A-Za-z])BGP(?![A-Za-z])", re.I), re.compile(r"BGP", re.I), "BGP"),
    (re.compile(r"(?<![A-Za-z])MTU(?![A-Za-z])", re.I), re.compile(r"MTU", re.I), "MTU"),
    (re.compile(r"(?<![A-Za-z])DNS(?![A-Za-z])", re.I), re.compile(r"DNS", re.I), "DNS"),
    (re.compile(r"(?<![A-Za-z])NTP(?![A-Za-z])", re.I), re.compile(r"NTP", re.I), "NTP"),
    (re.compile(r"인증서|certificates?", re.I), re.compile(r"Certificate", re.I), "인증서"),
)
# "NI 포트 다운 말고 다른 문제" (#1170 Q-6): what a sentence asks to leave out. The shape is a thing (or several joined), at most a noun
# and a particle, and a finished "leave out". The rest of the sentence is not looked at: with an allow-list for it, a host's name,
# "이번 주" or "외에" in the sentence kept the port-down events in the answer without a word (#1185 review P2-4).
# A thing is a topic, a severity or a state: "심각한 거 빼고" gave the critical ones only.
_LEVELS = ((re.compile(r"심각(?!도)|중요|크리티컬|critical(?!ity)|severe(?!ity)", re.I), "CRITICAL", "심각"),
           (re.compile(r"중간|보통|moderate", re.I), "MODERATE", "중간"),
           (re.compile(r"경고|warnings?", re.I), "WARNING", "경고"),
           (re.compile(r"정보성|info(?![a-z])", re.I), "INFO", "정보"))
_STATES = ((_CLOSED, "CLOSED", "닫힌 것"), (re.compile(r"열린|진행\s*중|open(?![a-z])", re.I), "OPEN", "열린 것"))
_TOPIC = "|".join(f"(?:{asked.pattern})" for asked, _n, _l in _TOPICS)
_GRADE = "|".join(f"(?:{rx.pattern})" for rx, _v, _l in _LEVELS + _STATES)
_JOIN = r"\s*(?:·|이랑|랑|하고|과|와|및|도|and|or)\s*"
_THING = r"(?:\s*(?:문제|이슈|이벤트|알림|알람|거|것|건|problems?|issues?|events?|alerts?|ones)(?:들)?)?"
_GRADED = rf"(?:{_GRADE})(?:\s*(?:등급|수준|레벨|단계))?(?:한|인|의)?"
_ITEM = rf"(?:(?:{_GRADED}\s*)?(?:{_TOPIC})|{_GRADED}{_THING})"
# A comma joins bare words only: "심각한 문제, 포트 다운 빼고" is about the critical ones.
_ITEM_LIST = rf"(?:(?:{_TOPIC}|{_GRADE})\s*,\s*|{_ITEM}{_JOIN}){{0,9}}{_ITEM}"
_NOUN = (r"(?:된|인)?\s*(?:관련(?:된|한)?\s*)?(?:(?:만료|장애|오류|피어|세션|이웃|네이버|끊김|다운|불일치|때문(?:인|에\s*생긴)?)\s*){0,2}"
         r"(?:문제|이슈|이벤트|알림|알람|거|것|건)?(?:들)?\s*"
         r"(?:은|는|을|를|이|가|도|만)?\s*")
# Not leaving out: "빼지 말고", "말고도", "뿐 아니라" keep the thing, and "아닌 게 아니라" does not say no.
_KEEP = (r"(?:(?:말고|빼고|외에|이외에|제외하고)\s*도|(?:빼(?:놓|먹)?|빠뜨리|제외하|숨기|거르)지(?:\s*(?:말고|말아|않고|마(?:세요|요)?))?|(?:빼|제외하)면\s*안|안\s*빼|제외\s*안"
         r"|뿐(?:만)?\s*(?:이\s*)?아니라|아닌\s*(?:게|것이?|건)\s*아니)")
_KEPT = re.compile(rf"(?:{_ITEM}){_NOUN}{_KEEP}|(?<![a-z])without\s+(?:excluding|hiding|skipping|ignoring|omitting|removing|leaving\s+out)\s+(?:the\s+)?(?:{_ITEM})", re.I)
# "포트 다운 문제 아닌지 봐줘" asks whether it is that: the topic is what the sentence is about.
_ASKED_IF = re.compile(rf"(?:{_TOPIC}){_NOUN}(?:아닌(?:지|가|\s*건가)|아니(?:야|에요|죠|지))", re.I)
_LEAVE_KO = (
    r"(?:말(?:고|구)(?!\s*(?:할|도))(?:는|요)?|빼(?:고(?!\s*도)|구|놓고|두고|버리고|면|서|줘|주고|주세요|\s*줘|\s*주세요)(?:는|요)?|뺀"
    r"|제외(?:하고(?!\s*도)|하구|하면|한|해서|해\s*줘|해\s*주세요)?(?:는|요)?(?![가-힣])|이?외(?:에는?|의)?(?=\s|$)|없는(?=\s*(?:문제|이슈|이벤트|알림)(?![가-힣]))"
    r"|아닌(?![가-힣])|아니(?:고|라(?![가-힣]))|(?:필요|관심)\s*없(?:고|으니까?|어)|무시하고|생략하고|건너뛰고"
    # Known is not unwanted: "BGP 문제는 알겠고 원인이 뭐야?" is about BGP. With "다른" behind it, it is.
    rf"|{doubt.KNOWN}{doubt.OTHERS_AHEAD})")
_LEAVE_EN = (r"(?<![a-z])(?:(?:(?:(?:everything|anything|all)\s+)?(?:except|excluding|without|besides|ignoring|(?:other|apart|aside)\s+(?:than|from))|(?:everything|all|anything)\s+but"
             r"|(?:problems?|issues?|events?|alerts?|but)\s+not)\s+(?:for\s+)?(?:the\s+|any\s+)?)")
# "without excluding port down" keeps it; "non-critical port down" and "심각하지 않은 포트 다운" deny the severity, not the topic.
_NOT_TWICE = r"(?<!without )(?<!not )(?<!n't )(?<!never )"
_LEFT_OUT = re.compile(rf"(?P<non>non[-\s]?critical|{_GRADED}\s*하지\s*않은(?!\s*지))|(?P<ko>{_ITEM_LIST}){_NOUN}{_LEAVE_KO}|{_NOT_TWICE}{_LEAVE_EN}(?P<en>{_ITEM_LIST})(?![a-z])", re.I)
_PARTS = re.compile(rf"(?:(?P<grade>{_GRADED})\s*)?(?P<topic>{_TOPIC})|(?P<alone>{_GRADE})", re.I)
# "다른 문제", "나머지", "anything else": the sentence is after the others, so a topic in front of it is never what to show alone --
# "포트 다운은 됐고 다른 문제" gave the port-down events only.
_OTHERS = re.compile(r"(?:다른|나머지|딴|그\s*(?:밖|외)(?:의|에)?)\s*(?:심각한|중요한|열린|큰)?\s*(?:문제|이슈|이벤트|알림|알람|거|것|게|건|뭐|종류)|나머지(?![가-힣]*\s*(?:포트|링크))"
                     r"|(?<![a-z])(?:other\s+(?:problems?|issues?|events?|alerts?|ones)|anything\s+else|(?:the\s+)?rest)(?![a-z])", re.I)
_NOT_OTHERS = re.compile(r"^\s*(?:은|는|을|를)?\s*(?:말고|빼고|제외|필요\s*없)")
# "포트 다운이랑 다른 문제" wants both.
_WITH_OTHERS = re.compile(rf"(?:{_TOPIC})\s*(?:관련\s*)?(?:문제|이슈|이벤트|알림)?\s*(?:이랑|랑|하고|과|와|및|and)\s*$", re.I)
# What is asked to be left out and is no name, topic or severity here: "호스트 다운 말고", "문제 중 백업은 빼고", "except host down". It has to begin
# at the sentence's start, a comma or "중": "esx08 호스트 다운 말고" may as well be about esx08.
_OBJECT = re.compile(
    r"(?:^|,|[가-힣]\s*중(?:에서|에)?(?=\s))\s*(?:(?:NI|vRNI|네트워크)(?:\s*에서)?\s+)?(?P<ko>(?!중\s)[^\s,](?:(?!\s중(?:에서|에)?\s)[^,]){0,28}?)\s*(?:은|는|을|를|도|만)?\s*"
    r"(?:말고(?!\s*도)는?|빼고(?!\s*도)|빼줘|제외하고(?!\s*도)|제외한|제외|(?<=\s)외에(?!\s*도)|이외(?:에|의)|숨기고|거르고|무시하고|감추고)(?![가-힣])"
    r"|(?<![a-z])(?:except|excluding|exclude|hide|hiding|skip|skipping|ignore|besides|ignoring|(?:other|apart|aside)\s+(?:than|from))\s+(?:for\s+)?(?:the\s+)?(?P<en>[a-z][a-z ]{0,28}?)(?=\s+(?:problems?|issues?|events?|flows?|traffic)|\s*(?:[,.?!]|$))", re.I)
_NOT_A_THING = re.compile(r"(?:빼|놓치|빠뜨리|빠트리|숨기|제외하)지$|(?:다른|나머지|딴)\s*\S*$|(?:요약|표|그래프|차트|목록|설명)$|^(?:전체|모든|열린)?\s*(?:문제|이슈|이벤트)(?:들)?$", re.I)


@dataclass(frozen=True)
class LeaveOut:
    """One thing to leave out of the rows: every condition it has must hold ("심각한 포트 다운" is both)."""
    label: str
    name_rx: Any = None
    severity: str = ""
    state: str = ""
    object: str = ""

    def hits(self, row: Dict[str, Any]) -> bool:
        return ((not self.name_rx or bool(self.name_rx.search(row["name"]))) and (not self.severity or row["raw_severity"] == self.severity)
                and (not self.state or row["status"] == self.state) and (not self.object or _names_match(self.object, row["object"])))


@dataclass(frozen=True)
class TopicsAsked:
    only: "Tuple[Any, str] | None" = None                  # show this topic alone
    aside: Tuple[LeaveOut, ...] = ()                       # leave these out
    not_left_out: str = ""                                 # asked to leave out and not done: said in the first line
    objects: Tuple[str, ...] = ()                          # the same, in the sentence's words: no name, topic or severity of this server
    rest: str = ""                                         # the sentence without them: where "심각한" and "닫힌" still ask for that


@dataclass(frozen=True)
class _AnyOf:
    patterns: Tuple[Any, ...]

    def search(self, name: str) -> bool:
        return any(rx.search(name) for rx in self.patterns)


# Two severities or both states: "심각이랑 경고 문제", "열린 것과 닫힌 것". The first alone was the filter.
_LEVEL_WORDS = "|".join(f"(?:{rx.pattern})" for rx, _v, _l in _LEVELS)
_LEVELS_TOGETHER = re.compile(rf"(?:(?:{_LEVEL_WORDS})(?:한|인)?{_THING}(?:\s*,\s*|{_JOIN})){{1,3}}(?:{_LEVEL_WORDS})", re.I)
_ONE_LEVEL = re.compile(r"(중간|보통|moderate|정보성?|info)\s*(?:등급|수준|레벨|단계|severity)", re.I)
_BOTH_STATES = re.compile(rf"(?:(?:{_OPEN.pattern})[^,.?!]{{0,8}}(?:{_CLOSED.pattern})|(?:{_CLOSED.pattern})[^,.?!]{{0,8}}(?:{_OPEN.pattern}))", re.I)


def levels_asked(rest: str) -> Tuple[str, ...]:
    """The severities asked for that the search's one-value filter does not take."""
    m = _LEVELS_TOGETHER.search(rest)
    said = m.group(0) if m else (_ONE_LEVEL.search(rest) or [""])[0]
    found = tuple(value for rx, value, _l in _LEVELS if rx.search(said) or value == "INFO" and said.startswith("정보"))
    return found if len(found) > 1 or not m else ()


def _graded(words: str) -> Dict[str, str]:
    for table, key in ((_LEVELS, "severity"), (_STATES, "state")):
        for rx, value, _label in table:
            if rx.search(words or ""):
                return {key: value}
    return {}


def _left_out_in(said: str) -> List[LeaveOut]:
    out = []
    for m in _PARTS.finditer(said):
        if m.group("topic"):
            _rx, name_rx, label = next(x for x in _TOPICS if x[0].search(m.group("topic")))
            words = (m.group("grade") or "").strip()
            out.append(LeaveOut(f"{words} {label}".strip(), name_rx, **_graded(words)))
        else:
            label = next(label for rx, _v, label in _LEVELS + _STATES if rx.search(m.group("alone")))
            out.append(LeaveOut(label, **_graded(m.group("alone"))))
    return out


# "포트 다운 없는 문제" is without the event. A thing can be what is missing: "BGP 세션이 없는", "인증서 없는 문제" are about BGP and certificates.
_ABSENT = re.compile(r"없는$")
_EVENT_ABSENT = re.compile(r"(?:다운|down)\s*(?:문제|이슈|이벤트|알림|알람)?\s*(?:이|가|은|는|도)?\s*없는$", re.I)


def _takes_out(said: str) -> bool:
    return not _ABSENT.search(said) or bool(_EVENT_ABSENT.search(said))


def _topics_said(text: str) -> List[Tuple[int, int, Tuple[Any, str]]]:
    """(from, to, topic) of each topic in the text; "BGP 이웃 다운" is that one, and not "BGP" as well."""
    out: List[Tuple[int, int, Tuple[Any, str]]] = []
    for asked, name_rx, label in _TOPICS:
        out += [(m.start(), m.end(), (name_rx, label)) for m in asked.finditer(text) if not any(a <= m.start() and m.end() <= b for a, b, _t in out)]
    return out


def topics_asked(text: str) -> TopicsAsked:
    """What the sentence wants of the problem topics, severities and states. What it asks to leave out is left out, or said not to
    have been: never shown alone, and never kept in silence."""
    kept = [m.span() for m in _KEPT.finditer(text)]
    said = [m for m in _LEFT_OUT.finditer(text) if not any(s < m.end() and m.start() < e for s, e in kept) and _takes_out(m.group(0))]
    rules: Dict[str, LeaveOut] = {}
    for m in said:
        for rule in _left_out_in(m.group("ko") or m.group("en") or m.group("non")):
            rules.setdefault(rule.label, rule)
    order = [label for _a, _n, label in _TOPICS]
    aside = tuple(sorted(rules.values(), key=lambda x: order.index(x.label) if x.label in order else -1))
    rest = _blank(text, [m.span() for m in said] + kept)
    # The topics are read without the severities put aside: "포트 다운 해결된 문제 말고 열린 문제" is about port down.
    # So is the whole of "경고 BGP 말고 심각한 BGP": only the warnings of it are put aside.
    text = _blank(text, [m.span() for m in said if all(x.severity or x.state for x in _left_out_in(m.group("ko") or m.group("en") or m.group("non")))])
    found, rest = _objects(rest)
    objects = tuple(found)
    text = _objects(text)[1]
    text = doubt.after_known(text, lambda s: re.search(_TOPIC, s, re.I))
    rest = doubt.after_known(rest, lambda s: re.search(_GRADE, s, re.I))
    named = _topics_said(text)
    others = [m for m in _OTHERS.finditer(text) if not _NOT_OTHERS.search(text[m.end():])]
    others_put_aside = any(_NOT_OTHERS.search(text[m.end():]) for m in _OTHERS.finditer(text))
    if aside and others_put_aside and not others:
        # "포트 다운 말고 다른 거 말고" takes back what it said.
        return TopicsAsked(not_left_out=_not_left_out([(None, x.label) for x in aside]), rest=rest, objects=objects)
    if not named:
        return TopicsAsked(aside=aside, rest=rest, objects=objects)
    if kept:
        return TopicsAsked(aside=aside, rest=rest, objects=objects)
    out = [m.span() for m in _LEFT_OUT.finditer(text) if _takes_out(m.group(0))]
    gone = {x.name_rx for x in aside if not (x.severity or x.state)}       # "경고 BGP 말고 심각한 BGP": the other BGP is still asked for
    left = [(a, b, t) for a, b, t in named if not any(s <= a and b <= e for s, e in out) and t[0] not in gone]
    after = [m for m in others if m.start() >= max(b for _a, b, _t in named)]
    if left:
        if after and _WITH_OTHERS.search(text[:after[0].start()]):
            return TopicsAsked(aside=aside, rest=rest, objects=objects)
        plain = [t for asked, name_rx, label in _TOPICS for t in ((name_rx, label),)
                 if any(t == x for _a, _b, x in left) and said_unless_negated(asked, text)]
        things = _things(text)
        off = {things[i].label for i in _denied(text, things)}
        plain = [t for t in plain if t[1] not in off]
        if plain and not after:
            # The topics asked for already leave the others out ("포트 다운 말고 BGP 문제"). Two are both: "BGP 와 MTU 문제" gave the first.
            only = plain[0] if len(plain) == 1 else (_AnyOf(tuple(rx for rx, _l in plain)), "·".join(label for _rx, label in plain))
            return TopicsAsked(only=only, aside=tuple(x for x in aside if not x.name_rx or x.severity or x.state), rest=rest, objects=objects)
        if not aside and not off & {t[1] for _a, _b, t in left} and _ASKED_IF.search(text):
            return TopicsAsked(rest=rest, objects=objects)
        return TopicsAsked(aside=aside, not_left_out=_not_left_out(dict((t[1], t) for _a, _b, t in left).values()), rest=rest, objects=objects)
    # "포트 다운 빼고 호스트 다운도 빼고": the second one is still in the answer.
    return TopicsAsked(aside=aside, rest=rest, objects=objects)


def _blank(text: str, spans: List[Tuple[int, int]]) -> str:
    """The text without those parts; a comma stays, so the words on both sides do not read as one phrase."""
    for a, b in sorted(spans, reverse=True):
        text = text[:a] + " , " + text[b:]
    return text


def _objects(text: str) -> Tuple[List[str], str]:
    """(what it asks to leave out that this server has no event for, in its words; the sentence without them)."""
    out: List[str] = []
    for _round in range(5):                                # "오늘 말고 호스트 다운 빼고": the second begins where the first ended
        found, text = _objects_once(text)
        out += found
        if not found:
            break
    return out, text


def _objects_once(text: str) -> Tuple[List[str], str]:
    out, spans = [], []
    for m in _OBJECT.finditer(text):
        what = (m.group("ko") or m.group("en")).strip()
        if _things(what):
            continue                                       # a name, topic or severity is read where those are
        if _NOT_A_THING.search(what):
            spans.append((m.start("ko") if m.group("ko") else m.start("en"), m.end()))
        else:
            out.append(what)
            spans.append((m.start("ko") if m.group("ko") else m.start(), m.end()))
    return out, _blank(text, spans)


def _objects_said(objects: Any) -> str:
    return " · ".join(f"'{x}' 은(는) 빼지 못했습니다" for x in objects)


@dataclass(frozen=True)
class Thing:
    """A host, topic, severity or state named in a sentence, and where."""
    label: str
    span: Tuple[int, int]
    grade: bool = False
    event: bool = True                                     # it happens ("포트 다운"), and is not a thing that can be missing ("인증서")


def _things(text: str, names: Tuple[str, ...] = ()) -> List[Thing]:
    out = [Thing(n, at) for n in dict.fromkeys([*names, *names_said(text)]) for at in doubt.places(text, n)]
    out += [Thing(label, (a, b), event="다운" in label) for a, b, (_rx, label) in _topics_said(text)]
    return out + [Thing(label, m.span(), True) for rx, _v, label in _LEVELS + _STATES for m in rx.finditer(text)]


def _denied(text: str, things: List[Thing]) -> set:
    return doubt.denied(text, [x.span for x in things], [i for i, x in enumerate(things) if x.grade], [i for i, x in enumerate(things) if not x.event])


# "이 대상 말고 다른 문제" with the name sent beside it.
_THIS_ONE = re.compile(r"(?:이|그|해당)\s*(?:대상|호스트|서버|장비|노드|VM)(?![A-Za-z])")


@dataclass(frozen=True)
class Wanted:
    """What the problems are cut to. A thing asked to be left out that could not be (`refused`) is never one of them: a list cut to it
    beside "빼지 못했습니다" is the opposite of what was asked. What else was asked for still holds ("호스트 다운 말고 심각한 문제만")."""
    names: Tuple[str, ...] = ()                            # said in the sentence
    name: str = ""                                         # sent as the tool's `name`
    topic: "Tuple[Any, str] | None" = None
    severity: str = ""
    refused: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        def off(label: str) -> bool:
            return any(label == x or _names_match(label, x) for x in self.refused)
        object.__setattr__(self, "names", tuple(n for n in self.names if not off(n)))
        for field, label, empty in (("name", self.name, ""), ("topic", self.topic[1] if self.topic else "", None), ("severity", _SEVERITY_KO.get(self.severity, ""), "")):
            if label and off(label):
                object.__setattr__(self, field, empty)


def _not_left_out(topics: Any) -> str:
    said = "·".join(label for _rx, label in topics)
    last = ord(said[-1]) - 0xAC00
    return f"{said}{('을' if last % 28 else '를') if 0 <= last < 11172 else '을(를)'} 빼지 못했습니다 — 아래에 섞여 있을 수 있습니다"


# An object's name in the sentence, for a call that did not send it as `name`: "NI esx08 포트 다운 말고" listed every host's problems.
# A digit or a hyphen makes it a name, said when it cuts nothing.
_NAME_SAID = re.compile(r"(?<![A-Za-z0-9_.\-])(?!(?:NSX-T|IPv?\d|L[2-7]|T[LC][SP]|UDP|HTTPS?|(?:VX?LAN|vSphere|VCF)(?![_\-]?[a-z])|MTU|(?:port|top)s?(?![a-z]|[_\-][a-z]{2})|ESXi?-?\d(?!\d)|NSX-?v?\d|SHA|CVE|k8s|(?:last|past)(?![a-z]))[\w.\-]*"
                        r"(?![A-Za-z0-9_\-]))(?=[A-Za-z0-9_.]*[\d\-_])[A-Za-z][A-Za-z0-9_.\-]*[A-Za-z0-9](?![A-Za-z0-9_\-])"
                        r"|(?<![\w.\-])\d{1,3}(?:\.\d{1,3}){3}(?![\w./\-])", re.I | re.A)


# "port-down", "non-critical", "east-west": English words, no object.
_WORDS_JOINED = re.compile(r"(?:non|un|re|pre|multi|real|read|east|west|north|south|port|link|up|down|in|out|on|off|high|low|open|end|day|long|short|cross|inter|intra)-[a-z\-]+$", re.I)


# The same with a digit or a word of its own: "tier-0", "self-signed", "x-large", "BGP-neighbor", "DNS-related", "VCF-Operations". An object that is
# really called so is known by _READ_NAMES.
_PART = (r"(?:self|signed|x|extra|large|small|medium|end|to|up|date|active|standby|passive|point|site|peer|hour|day|step|by|how|well|known|built|in|out|of|sync|third|party|follow|ad|hoc|full|half|duplex|mesh"
         r"|dual|stack|high|availability|auto|semi|critical|warning|info|only|first|second|level|time|real|mail|e|wi|fi|vm|host|problems?|issues?|alerts?|down|mismatch|flap|flapping|session|neighbou?r|bgp|ospf|bfd|mtu"
         r"|tier|layer|link|port|uplink|interface|nic|top|talkers?|vms|hosts|peers?|flows?|count|cert|certificate|expired|cross|user|defined|network|insight|operations|for|networks|vrealize|aria|vcf|vsphere|ops|logs|automation|foundation|client|show|list|open|closed|resolved)")
_WORDS_JOINED_TOO = re.compile(rf"(?:tier|layer|level|sev|severity|priority)[\-_]\d|{_PART}(?:[\-_]{_PART})+|[a-z]+[\-_](?:related|based|wide|only|signed|specific|level|free|aware|ready|like)", re.I)
# The names of objects the appliance gave that are in this sentence, as it writes them.
_READ_NAMES: "ContextVar[Tuple[str, ...]]" = ContextVar("ni_read_names", default=())


def _joined(word: str) -> bool:
    return word not in _READ_NAMES.get() and bool(_WORDS_JOINED.match(word) or _WORDS_JOINED_TOO.fullmatch(word))


def names_said(text: str) -> List[str]:
    found = [(m.span(), m.group(0)) for m in _NAME_SAID.finditer(text) if len(m.group(0)) > 2 and not re.search(r"events?$", m.group(0), re.I)]
    for n in _READ_NAMES.get():
        for a, b in doubt.places(text, n):
            if not any(x <= a and b <= y for (x, y), _n in found):
                found = [((x, y), w) for (x, y), w in found if not (a <= x and y <= b)] + [((a, b), text[a:b])]
    return list(dict.fromkeys(w for _at, w in sorted(found)))


# An object with only such a name is the word it is in a question: "NI edge 문제" is about the edges.
_COMMON = re.compile(r"(?:nsx-?t?|vcenter|esxi?|avi|vcf|vsphere|ni|edges?|clusters?|managers?|gateways?|routers?|switch(?:es)?|segments?|controllers?|uplinks?|interfaces?|storage|datacenters?|data\s*center"
                     r"|firewalls?|critical|warning|info|down|error|default|health|latency|system|management|vmotion|vsan|overlay|external|internal|backup|tier-?\d|t[01])", re.I)


# "BGP Neighbor", "session", "mismatch": objects of these names are what a question calls its kind or its time.
_KIND_WORDS = re.compile(r"neighbou?rs?|peers?|sessions?|mismatch(?:ed)?|flap(?:s|ping)?|expir\w+|lost|loss|failed|failure|(?:last|past|next|this)|(?:minute|hour|day|week|month)s?|daily|since|until", re.I)


def _plain_words(name: str) -> bool:
    """Is it made of words a question has anyway? A mark or a digit in it makes it a name."""
    return not re.search(r"[\d_\-./]", name) and all(_COMMON.fullmatch(w) or _KIND_WORDS.fullmatch(w) for w in _unread(name, [], False))


def _objects_in(text: str, rows: List[Dict[str, Any]], sent: str) -> Tuple[str, ...]:
    """The objects of these problems that the sentence names and names_said does not find, by the whole name or its first label."""
    out: Dict[str, None] = {}
    said = [n for n in names_said(text) if not _joined(n)]
    for o in dict.fromkeys(o.strip() for r in rows for o in r["object"].split(",")):
        if _ID_ONLY.fullmatch(o):
            continue
        for n in dict.fromkeys((o, o.split(".")[0] if " " not in o else o)):
            if n.lower() not in text.lower() or len(n) < 4 or not re.search(r"[^\W\d_]", n) or _COMMON.fullmatch(n) or _WORDS_JOINED.match(n) and re.match(r"non|un", n, re.I) or _plain_words(n):
                continue
            for a, b in doubt.places(text, n):
                # "구결제서버" is not 결제서버, and "결제서버에" is.
                if re.match(r"[가-힣]", n) and re.search(r"[가-힣]$", text[:a]) or re.search(r"[가-힣]$", n) and not reading.ends_here(text[b:]):
                    continue
                if text[a:b] not in said and not (sent and _names_match(text[a:b], sent)):
                    out[text[a:b]] = None
    return tuple(out)


@dataclass
class Read:
    """What one question read, for the second reading of its sentence."""
    kind: str
    filter: Optional[str]
    until: float
    hits: List[Dict[str, Any]]
    total: int
    entities: List[Dict[str, Any]]
    crit_total: int
    crit_done: bool
    dropped: bool
    unread: int
    bare_reads: int
    last_err: Optional[NiError]
    period: str = ""
    kept: str = ""                                         # what is said when its first days are not kept, and where it began then
    known: Optional[Dict[str, str]] = None
    no_names_why: str = ""


_AGAIN: "ContextVar[Optional[Read]]" = ContextVar("ni_again", default=None)


# What stands between the other end of a flow and "빼고": "db-01 이랑 한 거 빼고", "10.0.0.5 로 가는 통신 제외하고".
_FLOW_WITH = (r"\s*(?:(?:과|와|이랑|랑|하고)\s*(?:의|한|통신\s*한|통신\s*하는|주고받은)?|(?:으로|로|에게)\s*(?:가는|보낸)|에서\s*(?:오는|온)|쪽)?\s*(?:통신|트래픽|흐름|플로우|flows?|traffic)?\s*")


_OR = r"\s*(?:/|&|\+|또는|혹은|이나)\s*"
# Where what is left out begins: after a noun that ends another thing ("심각한 문제 esx09 빼고", "BGP 문제 중 …"), an earlier leaving out, a request.
_GOES_ON = rf"(?!{_JOIN}|{_OR}|\s*(?:그리고|아니면))"
_BEGINS = re.compile(rf"(?<!스템 )(?<!스템)(?:(?:문제|이슈|이벤트|알림|알람)(?:들)?(?:은|는|을|를|이|가|도|만|에서)?(?=[\s,])|(?:거|것|건)(?:들)?(?:은|는|을|를|이|가|도|만)?(?=\s*중)){_GOES_ON}\s*(?:중(?:에서|에)?(?=\s))?\s*,?"
                     rf"|{_LEAVE_KO}|보여\s*줘|알려\s*줘|[.?!;]\s", re.I)
_TAKES_OUT_KO = re.compile(r"(?<!지)(?<!지 )(?:말(?:고|구)(?!\s*(?:할|도))|(?<![가-힣])빼(?:고(?!\s*도)|구|놓고|두고|버리고|면|줘|주고|주세요|\s*줘)|(?<![가-힣])뺀|제외(?!\s*안)|이외|(?<![가-힣])외에?(?=\s|$)|무시하고|생략하고|숨기고|거르고|건너뛰고)", re.I)
_EN_STOPS = re.compile(r"(?<![a-z])(?:problems?|issues?|events?|alerts?)(?![a-z])|[.?!;]", re.I)
_BLANK_NOUN = re.compile(r"\s*(?:문제|이슈|이벤트|알림|알람|거|것|건)?(?:들)?\s*(?:은|는|을|를|도|만)?\s*$", re.I)
# The parts of the sentence that ask for a leaving out and could not be read to the end: said, and nothing of them filters.
_NOT_TAKEN: "ContextVar[Tuple[str, ...]]" = ContextVar("ni_not_taken", default=())


def _asides_said(text: str) -> List[Tuple[int, int, int, int]]:
    """(from, to, first, last) for each asking to leave out: the words it is about, and the whole of it with its verb."""
    out = []
    benign = [m.span() for m in doubt._BENIGN.finditer(text)]
    for m in _TAKES_OUT_KO.finditer(text):
        if any(a < m.end() and m.start() < b for a, b in benign):
            continue
        start = max([b.end() for b in _BEGINS.finditer(text[:m.start()]) if text[b.end():m.start()].strip(" 은는을를도만,")] or [0])
        out.append((start, m.start(), start, m.end()))
    for m in re.finditer(rf"{_NOT_TWICE}{_LEAVE_EN}", text, re.I):
        stop = _EN_STOPS.search(text, m.end())
        end = stop.start() if stop else len(text)
        out.append((m.end(), end, m.start(), end))
    return out


def _filters_what_it_leaves_out(text: str, topic: str, grades: List[str], names: List[str], labels: List[str]) -> List[Tuple[int, int, int, int]]:
    """The askings to leave out whose own words became what the list is cut to: they were not read to the end, whatever the reason."""
    out = []
    asides = _asides_said(text)

    def only_in(spans: List[Tuple[int, int]]) -> List[Tuple[int, int, int, int]]:
        inside = [next((s for s in asides if s[0] <= a and b <= s[1]), None) for a, b in spans]
        return [s for s in inside if s] if spans and all(inside) else []
    for label in topic.split("·") if topic else ():
        out += only_in([(a, b) for a, b, (_rx, said) in _topics_said(text) if said == label])
    for value in grades:
        out += only_in([m.span() for rx, v, _l in _LEVELS if v == value for m in rx.finditer(text)])
    every = names_said(text)
    for a, b, start, end in asides:
        words, korean = text[a:b], end > b
        here = [(n, y) for n in every for _x, y in doubt.places(words, n)]
        kinds = _left_out_in(words)
        # "esx08 포트 다운 말고" is about esx08, and only that: any other name in there was one to leave out.
        about = any(n in names and not (korean and re.match(r"\s", words[y:]) and _PARTS.match(re.sub(r"^\s+(?:의\s+)?", "", words[y:]))) for n, y in here)
        if here and kinds and (about or any(k.label not in labels for k in kinds)):
            out.append((a, b, start, end))
    return list(dict.fromkeys(out))


def _mixed_aside(text: str, one: str) -> Tuple[str, str]:
    """(the parts of the lists to leave out that have names among kinds or severities, the sentence with those names out of them).
    "BGP 랑 esx09 빼고" left esx09 out and showed BGP alone: each half read its own part. A space alone joins no kind to a name: "esx08 포트 다운
    말고" is about esx08. After a noun a comma begins another thing: "심각한 문제, esx09 빼고"."""
    named = rf"{one}(?:\s+{one}){{0,9}}"
    # Of a kind the bare word, then what may stand behind it before a joining word.
    kind = rf"(?:(?:{_GRADED}\s*)?(?:{_TOPIC})|{_GRADED})(?![a-z])"
    joined = rf"(?:(?:{named}(?:\s*호스트|\s*서버|\s*장비)?|{kind}){_THING}(?:{_JOIN}|{_OR})|(?:{named}|{kind})\s*,\s*)"
    ko = rf"(?P<ko>{joined}{{1,9}}(?:{named}|{kind}))\s*(?:호스트|서버|장비|노드)?\s*(?:둘\s*다|모두|전부|다)?{_NOUN}(?P<leave>{_LEAVE_KO})"
    either = rf"(?:{one}|{kind}{_THING})"
    en = rf"(?P<how>{_NOT_TWICE}{_LEAVE_EN})(?P<en>{either}(?:(?:\s*,\s*(?:and\s+)?|{_JOIN}){either}){{1,9}}(?=\s*(?:problems?|issues?|events?|alerts?)?\s*[.?!]*$)|{either}(?:{_JOIN}{either}){{1,9}})(?![a-z])"
    parts: List[str] = []

    def without_names(m: Any) -> str:
        said = m.group("ko") or m.group("en")
        kinds = [x.group(0) for x in _PARTS.finditer(re.sub(one, " , ", said, flags=re.I))]
        if not kinds or not re.search(rf"(?<![A-Za-z0-9_.\-]){one}", said, re.I):
            return m.group(0)
        parts.append(said)
        if m.group("en"):
            return f" {m.group('how')} {' and '.join(kinds)} , "
        # "없는" says less of a kind than of a host ("BGP 없는 문제"), so it stays the word it was.
        return f" , {' 랑 '.join(kinds)} {'없는' if m.group('leave').endswith('없는') else '빼고'} "
    text = re.sub(rf"(?<![A-Za-z0-9_.\-]){ko}|{en}", without_names, text, flags=re.I)
    return " , ".join(parts), text


def names_put_aside(text: str, names: List[str], between: str = "", subject: str = "") -> Tuple[List[str], List[str], str]:
    """(the names the sentence asks to leave out, the ones it says to keep beside the others ("esx08 말고도"), the sentence without
    the first request)."""
    if not names:
        return [], [], text
    names = list(dict.fromkeys(names))                     # the one sent and the one said twice over doubled the ways to match a list
    one = "(?:" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")(?![A-Za-z0-9_\-])"
    # "esx08 esx09 제외하고" is both. In a flow question the one whose flows they are stands in front the same way ("web-01 db-01 빼고 통신").
    lead = rf"(?!{re.escape(subject)}\s+{one})" if subject else ""
    listed = rf"{one}(?:(?:\s*,\s*|{_JOIN}){one}){{0,9}}"
    in_a_row = rf"{lead}{one}(?:(?:\s*,\s*|{_JOIN}|\s+){one}){{0,9}}"
    what = r"\s*(?:호스트|서버|장비|노드|엣지|에지|클러스터|VM|가상\s*머신|에서\s*생긴|의)?\s*" + between
    def said_in(words: str) -> List[str]:
        return [n for n in names if re.search(rf"(?<![a-z0-9_.\-]){re.escape(n.lower())}(?![a-z0-9_\-])", words.lower())]
    mixed = ""
    if not between:                                        # a flow has no kinds
        mixed, text = _mixed_aside(text, one)
    out: List[str] = said_in(mixed)
    keep: List[str] = []
    spans = []
    for m in re.finditer(rf"(?P<ko>{listed}){what}{_NOUN}{_KEEP}", text, re.I):
        keep += said_in(m.group("ko"))
        spans.append(m.span())
    for m in re.finditer(rf"(?P<ko>{in_a_row}){what}(?:둘\s*다|모두|전부|다)?\s*(?P<more>{_JOIN}{_ITEM_LIST})?{_NOUN}{_LEAVE_KO}|{_LEAVE_EN}(?P<en>{listed}(?=\s*[.?!]*$)|{one}(?:{_JOIN}{one}){{0,9}})", text, re.I):
        # In English a comma lists more only at the end: "except db-01, web-01 flows" is about web-01.
        out += [n for n in said_in(m.group("ko") or m.group("en")) if n not in keep]
        if any(a < m.end() and m.start() < b for a, b in spans):
            continue
        # "esx08이랑 포트 다운 빼고": the topic is still to be read.
        spans.append((m.start(), m.end("ko") if m.group("more") else m.end()))
    return out, keep, _blank(text, spans)


_IP = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")
_NETWORK = re.compile(r"(?<![\w.\-])\d{1,3}(?:\.\d{1,3}){3}/\d{1,2}(?!\d)")
_INTERFACE = re.compile(r"(?:vmnic|vmk|eth|ens|eno|uplink|dvport|port-?channel|port)[\-_]?\d", re.I)
_PORT_ASIDE = re.compile(r"(?:(?:포트|port)\s*(?:번호\s*)?(\d{1,5})|(?<![\w.\-])(\d{1,5})\s*(?:번\s*)?(?:포트|port))\s*(?:통신|트래픽)?\s*(?:은|는|을|를|이|가|만)?\s*"
                         r"(?:말고|빼고|제외하고|제외한|제외|외에|외의|아닌|숨기고|거르고)(?!\s*도)|(?<![a-z])(?:except|excluding|without|not|other\s+than)\s+(?:on\s+|for\s+)?(?:the\s+)?port\s*(\d{1,5})", re.I)
_PORT_BESIDE = re.compile(r"(?:(?:포트|port)\s*\d{1,5}|(?<![\w.\-])\d{1,5}\s*(?:번\s*)?(?:포트|port))\s*(?:말고|빼고|외에|제외하고)\s*도", re.I)


@dataclass(frozen=True)
class FlowAsked:
    """Whose flows a sentence asks for: `one` and, when said, the other ends; the ends to leave out; what could not be done."""
    one: str = ""
    others: Tuple[str, ...] = ()
    aside: Tuple[str, ...] = ()
    notes: Tuple[str, ...] = ()
    both: Tuple[str, ...] = ()                             # the flows of any of these: which one was meant could not be read
    guessed: bool = False                                  # the other end is a word of the sentence that may be no VM ("ks-mgmt-cl01 의 web-01")


def flow_asked(text: str, name: str, peer: str) -> FlowAsked:
    notes = [f"포트 {m.group(1) or m.group(2) or m.group(3)} 을(를) 빼지 못했습니다" for m in _PORT_ASIDE.finditer(text)]
    text = _PERIOD_ASIDE.sub(" , ", _PORT_ASIDE.sub(" , ", text))
    for m in re.finditer(rf"(?P<net>{_NETWORK.pattern}){_FLOW_WITH}{_NOUN}(?P<out>{_LEAVE_KO})?", text):
        notes.append(f"대역 {m.group('net')} " + ("을(를) 빼지 못했습니다" if m.group("out") else "(으)로 거르지 못했습니다"))
        text = text.replace(m.group(0), " , ")
    # "web-01(10.0.0.11)": the VM's own address, not the other end.
    text = re.sub(r"(?<=[A-Za-z0-9])\s*\(\s*\d{1,3}(?:\.\d{1,3}){3}\s*\)", " ", text)
    said = [n for n in names_said(text) if not _INTERFACE.match(n) and not _joined(n)]
    given = [n for n in (name, peer) if n]
    known = names_said(text)
    before = text
    text = doubt.after_known(text, names_said)
    gone = [n for n in known if n not in names_said(text)]
    if len(gone) == 1:
        given = [n for n in given if not _names_match(gone[0], n)]      # "db-01 은 봤으니 web-01 통신"
    if len(gone) > 1 and not given:
        given = [known[0]]                                 # "web-01 과 db-01 통신은 알고 있고 app-01 과의 통신" is still about web-01
    elif peer and text != before and not doubt.places(text, peer) and names_said(text):
        given = [n for n in given if n != peer]            # the pair already known, sent along
    said = [n for n in said if n in names_said(text)]
    def off(words: str, names: List[str]) -> List[str]:
        things = _things(words, tuple(names))
        labels = {things[i].label for i in _denied(words, things)}
        return [n for n in names if n in labels]
    lost = []
    for n in [n for n in said if _PLACE.search(_around(text, n)) and n not in given]:
        said.remove(n)                                     # "esx08 호스트의 web-01": no VM, and a flow is not filtered by it
        if off(text, [n]):
            lost.append(n)
        else:
            notes.append(f"{n} (으)로는 거르지 못했습니다")
    every = list(dict.fromkeys(given + said))
    here = [n for n in every if doubt.places(text, n)]
    first = min(here, key=lambda n: doubt.places(text, n)[0]) if here and all(n in here for n in given[:1]) else ""
    aside, kept, rest = names_put_aside(text, every, _FLOW_WITH, first)
    objects, rest = _objects(rest)
    if objects:
        notes.append(_objects_said(objects))
    ends = [n for n in every if n not in kept and not any(_names_match(x, n) for x in aside)]
    ends = [n for i, n in enumerate(ends) if not any(_names_match(n, x) for x in ends[:i])]
    # Asked to be left out and not done: said, and never one of the ends shown.
    lost += [n for n in off(rest, every) if n in ends]
    if lost:
        notes.append(f"{'·'.join(lost)} 을(를) 빼지 못했습니다")
    ends = [n for n in ends if n not in lost]
    odd = [] if lost or not every else _unread(rest, every + names_said(text), bool(aside or objects))
    odd += re.findall(r"안\s*(?:보이는|나오는)", rest) if len(every) > 1 and not lost else []         # a state of a host, not of the other end
    both: Tuple[str, ...] = ()
    # The VM and the other end the caller sent hold, unless what was not read can be against them.
    sent = bool(given) and not reading.against(odd)
    asked_for = [n for n in every if n in given] if sent else []
    if odd and not (sent and len(asked_for) == len(every)):
        # Not all of it is read, so no other end cuts the flows and none is left out. Whose they are is the one the flows are said of;
        # when that is not plain either, the flows of each are shown.
        plain = [n for n in ends if re.search(rf"(?<![A-Za-z0-9_.\-]){re.escape(n)}\s*(?:의|이|가)?\s*(?:통신|트래픽|flows?|traffic)|(?:flows?|traffic)\s+(?:of|from|to|for)\s+{re.escape(n)}(?![A-Za-z0-9_\-])", rest, re.I)]
        one = asked_for[0] if asked_for and asked_for[0] in ends else plain[0] if len(plain) == 1 and (not given or plain[0] in given) else ends[0] if len(ends) == 1 and ends[0] in given else ""
        both = tuple(ends) if not one and len(ends) > 1 else ()
        pair = tuple(n for n in asked_for[1:] if one == asked_for[0] and n in ends)
        others = [n for n in [*ends, *dict.fromkeys(aside)] if n != one and n not in both and n not in pair]
        notes.append((f"{'·'.join(others)} (으)로 거르지 않았습니다 — " if others else "") + reading.said(odd))
        return FlowAsked(one, pair, (), tuple(notes), both=both)
    one = ends[0] if ends else ""
    others = tuple(ends[1:]) if len(given) < 2 else tuple(n for n in ends[1:] if n in given)
    return FlowAsked(one, others, tuple(dict.fromkeys(aside)), tuple(notes), guessed=any(n not in given and not _IP.fullmatch(n) for n in others))


# A kind of thing that is no VM beside the name, or the place the VMs are in: "esx08 호스트의", "host esx08", "ks-mgmt-cl01 에서 통신 많은 VM".
_KIND = r"(?:호스트|클러스터|세그먼트|데이터센터|데이터스토어|스위치|게이트웨이|네트워크|엣지|에지|hosts?|clusters?|segments?|datacenter|switch|gateway|network|edge)"
_PLACE = re.compile(rf"^\s*{_KIND}(?![a-z])|^\s*(?:에\s*(?:있는|속한)|에서\s*(?:통신|트래픽)\S*\s*(?:가장|제일)?\s*(?:많|상위))|(?<![a-z]){_KIND}\s*\x00$", re.I)


def _around(text: str, name: str) -> str:
    """What follows the name, then what precedes it with a mark at the end, for _PLACE."""
    at = next(iter(doubt.places(text, name)), None)
    return "" if at is None else text[at[1]:] + "\x01" + text[:at[0]].rstrip() + "\x00"


def _flow_end(side: str, who: str) -> str:
    """An address is matched on the flow's own ip field (API guide, "Group By"), a name on the VM's."""
    return f"{side}_ip.ip_address = '{who}'" if _IP.fullmatch(who) else f"{side}_vm.name = '{who}'"


def _flow_filter(one: str, others: Tuple[str, ...] = ()) -> str:
    if not others:
        return f"{_flow_end('source', one)} or {_flow_end('destination', one)}"
    return " or ".join(f"({_flow_end('source', one)} and {_flow_end('destination', x)}) or "
                       f"({_flow_end('source', x)} and {_flow_end('destination', one)})" for x in others)


def _left_out_filter(one: str, others: Tuple[str, ...], aside: Tuple[str, ...], ports: Tuple[str, ...] = ()) -> str:
    """The flows to take out of _flow_filter(one, others): with other ends asked for as well, only the ones between them."""
    ends = [(_flow_end("source", one), *(_flow_end("destination", x) for x in far)) for far in ([(y,) for y in aside] if not others else [(x, y) for x in others for y in aside])]
    ends += [(*(_flow_end("source", x) for x in far), _flow_end("destination", one)) for far in ([(y,) for y in aside] if not others else [(x, y) for x in others for y in aside])]
    return " or ".join("(" + " and ".join([*clause, *([f"port = {p}"] if p else [])]) + ")" for clause in ends for p in (ports or ("",)))


# "포트 N" before "N 포트", and no digits glued to a name: "web-01 포트 번호 80" read port 01 (#893 review P1-1).
# A count is no port: "통신 포트 2개", "상위 10 포트" (#893 r2 P3).
_PORT_AFTER = re.compile(r"(?:포트|port)\s*(?:번호\s*)?:?\s*(\d{1,5})(?![\d.])(?!\s*(?:개|가지|종류))", re.I)
_PORT_BEFORE = re.compile(r"(?<!상위\s)(?<!top\s)(?<![\w.-])(\d{1,5})\s*(?:번\s*)?포트", re.I)


def said_unless_negated(rx: "re.Pattern[str]", text: str) -> "re.Match[str] | None":
    """The first match of `rx` that is not negated around it ("BGP 빼고", "except BGP")."""
    for m in rx.finditer(text):
        if not _NOT_AFTER.search(text[m.end():m.end() + 20]) and not _NOT_BEFORE.search(text[max(0, m.start() - 12):m.start()]):
            return m
    return None


def port_of(text: str, *names: str) -> str:
    """The port the sentence asks for, the VM names taken out first ("ks-dsm-01 포트 443" is 443)."""
    for n in names:
        if n:
            text = text.replace(n, " ")
    for rx in (_PORT_AFTER, _PORT_BEFORE):
        m = said_unless_negated(rx, text)
        if m:
            return m.group(1)
    return ""


def ports_of(text: str, *names: str) -> List[str]:
    """Every port asked for. Of "443 포트와 80 포트" the first alone was shown, and "443 포트 통신 app-01 빼고" lost it: a leaving out stood near."""
    for n in names:
        if n:
            text = text.replace(n, " , ")
    text = re.sub(r"[A-Za-z][\w\-]*\d+(?:/\d+)+", " ", text)          # "Ethernet1/1 포트" is an interface
    text = _PORT_BESIDE.sub(" , ", _PORT_ASIDE.sub(" , ", text))
    return list(dict.fromkeys(m.group(1) for m in sorted([*_PORT_AFTER.finditer(text), *_PORT_BEFORE.finditer(text)], key=lambda m: m.start())))


_FIXED_ZONES = {"Asia/Seoul": _dt.timezone(_dt.timedelta(hours=9), "KST"),
                "Asia/Tokyo": _dt.timezone(_dt.timedelta(hours=9), "JST"), "UTC": _dt.timezone.utc}


def _zone() -> Any:
    """The user's calendar for "오늘/어제": NI_TZ, default Asia/Seoul like VC_TZ/NSX_TZ -- 159 runs on UTC, where
    "오늘" began at 09:00 KST (#893 review P2-2). An unknown name falls back to the appliance's zone."""
    name = os.getenv("NI_TZ", "Asia/Seoul").strip() or "Asia/Seoul"
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 -- a bad zone name is a setting, not a failure of the answer
        # No tzdata on the VM (deploy/photon/install.sh does not install it): Asia/Seoul silently became UTC on NSX
        # once (nsx_mcp/routes.py _FIXED_ZONES) -- the fixed offset keeps the user's day (#893 review round 2 P2-C).
        if name in _FIXED_ZONES:
            return _FIXED_ZONES[name]
        log.warning("NI_TZ %r unknown here (no tzdata?); the appliance's zone is used", name)
        return None
_MINUTES = re.compile(r"(?:최근|지난|last)\s*(\d{1,3})\s*(?:분|minutes?|min\b)", re.I)
_HOURS = re.compile(r"(?:최근|지난|last)\s*(\d{1,3})\s*(?:시간|hours?|h\b)", re.I)
_DAYS = re.compile(r"(?:최근|지난|last)\s*(\d{1,2})\s*(?:일|days?|d\b)", re.I)
# Only with 최근/지난/last before it: "web-01 주고받는" ends a name in 1 and goes on with 주 (#881 round 2 N1).
_WEEK = re.compile(r"(?:최근|지난)\s*(?:(?:1|한)\s*주일?|주일)(?!말)|최근\s*주(?!말)|past\s*week(?!end)", re.I)
# The same said with no 최근/지난: "7일 동안", "24시간 이내", "24시간 문제". "3일 전" and "20일 문제"
# are a day, not the days up to now.
_SPAN = re.compile(r"(?<![\w.\-])(?:(?:최근|지난|last|past)\s*)?(\d{1,3})\s*(분|시간|일|주일?|개월|달)"
                   r"(?:\s*(?:동안|간(?![가-힣])|이내|안에|내에)|(?<!\d일)(?<!\d\s일)(?=\s*(?:문제|이슈|이벤트|알림|통신|트래픽)))", re.I)
_WEEKS_MONTHS = re.compile(r"(?:최근|지난|last|past)\s*(\d{1,2}|한)\s*(주일?|개월|달|weeks?|months?)", re.I)
_SPAN_WORD = re.compile(r"(?:(?:최근|지난)\s*)?(?:(하루)|(이틀)|(사흘)|(일주일))\s*(?:동안|간(?![가-힣])|사이)|(?:최근|지난)\s*(?:(하루)|(이틀)|(사흘)|(일주일))", re.I)
_THIS_WEEK = re.compile(r"이번\s*주(?!말)|금주|this\s*week(?!end)", re.I)
# Monday to Sunday, as in Ops and Logs (admin 12-22); "지난 7일" and "최근 일주일" are the seven days up to now.
_LAST_WEEK = re.compile(r"(?:(?<!지)지난|저번)\s*주(?![말일])(\s*(?:부터|이후))?|(since\s*)?last\s*week(?!end)", re.I)
_THIS_MONTH = re.compile(r"이번\s*달|금월|this\s*month", re.I)
_LAST_MONTH = re.compile(r"(?<!지)(?:지난|저번)\s*달|last\s*month", re.I)
_TWO_DAYS_AGO = re.compile(r"(?<!엊)(?:그제|그저께)(\s*(?:부터|이후))?", re.I)
# "…부터": from the first day of it to now, or to the end that is said ("지난달부터 이번 주까지"). "지난달부터 web-01 통신" read November alone.
_DAY_SAID = r"오늘|어제|그제|그저께|(?:이번|지난|저번)\s*(?:주(?![말일])|달)|금주|금월"
_DAY_SAID_EN = r"today|yesterday|(?:this|last)\s+(?:week(?!end)|month)"
_SINCE = re.compile(rf"(?<![가-힣])(?P<ko>{_DAY_SAID})(?:\s*(?:초|에?\s*생긴\s*(?:거|것|문제)))?\s*(?:부터|이후)(?:로|의|에)?"
                    rf"(?:(?P<more>[^,.?!]{{0,24}}?)(?P<till>{_DAY_SAID}|지금|현재)\s*까지)?"
                    rf"|(?<![a-z])(?:since\s+(?P<en>{_DAY_SAID_EN})(?:\s+(?:to|until|till|through)\s+(?P<till_en>{_DAY_SAID_EN}|now))?"
                    rf"|from\s+(?P<from>{_DAY_SAID_EN})\s+(?:to|until|till|through)\s+(?P<to>{_DAY_SAID_EN}|now))(?![a-z])", re.I)
_UNIT_SECONDS = {"분": 60, "시간": 3600, "일": 86400, "주": 7 * 86400, "주일": 7 * 86400, "개월": 30 * 86400, "달": 30 * 86400}
# "어제 말고 오늘": the day put aside is not the one asked for.
_PERIOD_ASIDE = re.compile(r"(?:오늘|어제|그제|그저께|(?:이번|지난|저번)\s*(?:주|달)|(?:최근|지난)\s*\d+\s*(?:분|시간|일|주일?|개월|달))\s*(?:에\s*생긴\s*)?(?:문제|이벤트|거|것|건)?\s*(?:은|는)?\s*"
                           r"(?:말고|빼고|제외하고|제외한|외에)(?!\s*도)는?")
# What says a time and was not read: named in the first line, so a list of everything does not pass for that day's.
_PERIOD_WORD = re.compile(
    r"\d{4}\s*(?:-\s*\d{1,2}\s*-\s*\d{1,2}|년(?:\s*\d{1,2}\s*월)?(?:\s*\d{1,2}\s*일)?)|\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?|(?:지난|지지난|저번|이번|다음)?\s*[월화수목금토일]요일"
    r"|(?:오전|오후|새벽|저녁|밤|아침)?\s*\d{1,2}\s*시(?![간가-힣]*간)(?:\s*\d{1,2}\s*분)?|\d+\s*(?:분|시간|일|주일?|개월|달|년)\s*(?:전|이상|넘[게은는]?)"
    r"|(?:지지난|지난|저번|이번)\s*(?:주말?|달|분기|해|\d+\s*(?:분|시간|일|주일?|개월|달|년))|(?:오전|오후|새벽|저녁|아침)(?=에|\s|$)|주말|작년|올해|엊그제|그제|그저께|어제|오늘(?!\s*까지)"
    r"|(?<![\d.])\d{1,2}\s*일(?=부터|까지|에|\s|$)|(?<![a-z])(?:last|this|past)\s+(?:weekend|quarter|year)|(?<![a-z])(?:mon|tues|wednes|thurs|fri|satur|sun)day(?![a-z])", re.I)
# Characters an object name can have go into the search filter; a quote would end the filter's string.
_SAFE_NAME = re.compile(r"[^\w.\-: ()]")

_SEVERITY_KO = {"CRITICAL": "심각", "MODERATE": "중간", "WARNING": "경고", "INFO": "정보"}
_SEVERITY_ORDER = {"CRITICAL": 0, "MODERATE": 1, "WARNING": 2, "INFO": 3}
# The open problems. 159 (12-01, NI on ks-vropsni) refused "status = 'OPEN'" with "Unknown property 'status' for entity
# type 'ProblemEvent'" (HTTP 400) and took "archived = false" and "severity = 'CRITICAL'": a problem that has cleared is
# archived.
OPEN_FILTER = "archived = false"
# One read per entity when /entities/fetch answers with the ids only (159, 12-01: results[] held entity_id and
# entity_type and nothing else). Bounded by the rows a table shows.
ONE_PATH = {"ProblemEvent": "/api/ni/entities/problems/{}", "Flow": "/api/ni/entities/flows/{}",
            "VirtualMachine": "/api/ni/entities/vms/{}"}
_BARE_KEYS = {"entity_id", "entity_type", "time"}
_ID_ONLY = re.compile(r"\d+:\d+:-?\d+|-")
SCOPE = "Operations for Networks 서버는 열린 문제 이벤트(NI 알림 포함), VM 사이 통신(flow), VM 의 IP 만 답합니다"
PAGE = 100
# The problems are read to the end up to here: alike rows are one row now, so the table does not grow with them, and a count or "뺀 것 N건" is
# of all of them (159, 12-24: "104건 중 30건만"). Where the appliance gives no bodies in bulk they are read one by one, some at a time, and
# the time is what stops it.
READ_PROBLEMS = 500
READ_SECONDS = 20.0
READ_AT_ONCE = 8
# Of that time, what the pages may take (8 seconds): ids alone are no answer, and six hundred of them left none for the bodies.
PAGES_SHARE = 0.4


_NI_SAID = r"(?:(?:NI|vRNI|네트워크\s*인사이트|Operations\s*for\s*Networks)(?:\s*(?:에서|의))?\s*[,:]?\s*)?"
_BARE_LEAVE = r"(?:말고|빼고|빼줘|제외(?:하고|한|해\s*줘)?|exclud(?:e|ing)|except(?:\s+for)?|without)"
_ASK_ONLY = r"(?:\s*(?:나머지|다른\s*(?:거|것))?\s*(?:만|도)?\s*(?:다시\s*)?(?:보여\s*(?:줘|주세요)|알려\s*(?:줘|주세요)|조회(?:해\s*줘)?|확인(?:해\s*줘)?|show(?:\s+me)?|please))?\s*[.?!]*"


def whole_again(request: str, name: str) -> str:
    """A leaving out as the model hands it over, made a sentence again. Of "NI ks-nsx9-mgr-01 빼고 문제" it may keep "NI ks-nsx9-mgr-01 빼고" --
    refused, as it says no "문제" -- or "빼고 문제 보여줘" with the name beside it, which showed that object alone (159, 12-24). Only when nothing
    else is said: what is asked for is then the list of problems."""
    text = (request or "").strip()
    nouns = r"(?:열린\s*)?(?:문제|이슈|이벤트|problems?|issues?|events?|problem\s+events?)?"
    if name and not doubt.places(text, name):
        m = re.fullmatch(rf"(?P<ni>{_NI_SAID})(?P<noun>{nouns})\s*,?\s*{_BARE_LEAVE}\s*(?P<noun2>{nouns}){_ASK_ONLY}", text, re.I)
        return f"{m.group('ni')}문제, {name} 빼고 보여줘" if m else request
    names = [n for n in dict.fromkeys([name, *names_said(text)]) if n]
    if names:
        one = "(?:" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + ")"
        some = rf"{one}(?:(?:\s*,\s*|{_JOIN}|\s+){one}){{0,9}}"
        m = re.fullmatch(rf"(?P<ni>{_NI_SAID})(?:(?P<ko>{some})\s*(?:은|는|을|를|만)?\s*{_BARE_LEAVE}|(?:show\s+)?{_BARE_LEAVE}\s+(?P<en>{some})){_ASK_ONLY}", text, re.I)
        if m:
            return f"{m.group('ni')}문제, {m.group('ko') or m.group('en')} 빼고 보여줘"
    return request


def kind_of(request: str, name: str = "", peer: str = "") -> str:
    text = request or ""
    if _OUT_OF_SCOPE.search(text):
        return "out_of_scope"
    # NI reads NSX and vCenter, so their names come with NI questions ("NSX 세그먼트 사이 web-01 트래픽"): another
    # product's name rules the sentence out only when nothing in it is a flow, a VM or an object name (N2).
    # Only a name or a flow word lifts it: a VM word alone let "vCenter 이벤트 보여줘" through (R3-2).
    flow = bool(_FLOW.search(_unconnected_problem(text, name, peer)))
    others = text
    for n in [n for n in (name, peer) if n] + names_said(text):
        others = others.replace(n, " , ")                  # "ks-nsx9-mgr-01 빼고 문제" names an object, not NSX
    if _OTHER_PRODUCT.search(others) and not _OURS.search(text) and not (name or flow):
        return "out_of_scope"
    if flow or (name and peer):
        return "flow"
    if _PROBLEM.search(text) or asks_ni_alerts(text):
        return "problem"
    if name and not _OTHER_TOPIC.search(text) and (_VM_WORD.search(text) or _VM_WEAK.search(text)
                                                   or text.strip().lower() in ("", name.strip().lower())):
        return "vm"
    return "out_of_scope"


_TWO_ENDS = re.compile(r"두\s*(?:VM|대|서버|호스트|가상)|(?:VM|서버|호스트)\s*(?:들)?\s*(?:사이|간|끼리)|서로", re.I)


_UNCONNECTED = re.compile(r"(?P<with>(?:과의|와의|과|와|이랑|랑|하고)\s*)?연결\s*(?:이|가|은|는|도)?\s*되지\s*(?:않|못)")


def _unconnected_problem(text: str, name: str, peer: str) -> str:
    """"esx08 연결되지 않는 문제" asks for problems; with another end or a port ("web-01 이 db-01 과 …") it is that connection's flows."""
    said = [n for n in names_said(text) if not (name and _names_match(n, name))] + ([name] if name else [])
    if (peer or len(said) > 1 or not (_PROBLEM.search(text) or asks_ni_alerts(text)) or _TWO_ENDS.search(text)
            or _PORT_AFTER.search(text) or _PORT_BEFORE.search(text) or _NETWORK.search(text)):
        return text
    return _UNCONNECTED.sub(lambda m: m.group(0) if m.group("with") else " , ", text)


def asks_ni_alerts(text: str) -> bool:
    """"NI 알림 보여줘", "Operations for Networks alerts": NI's alerts, which it shows as problem events."""
    return bool(_ALERT.search(text or "") and _OURS.search(text or ""))


def _g(obj: Any, *path: str, default: Any = None) -> Any:
    for key in path:
        if not isinstance(obj, dict):
            return default
        obj = obj.get(key)
    return default if obj is None else obj


def _safe(name: str) -> str:
    return _SAFE_NAME.sub("", name or "").strip()[:80]


def window_of(request: str, default_hours: int) -> Tuple[int, int, str, bool]:
    """(start, end, label, named): `named` says the sentence gave the period itself."""
    return _period(request, default_hours)[:4]


def _calendar(said: str, day: _dt.datetime) -> Tuple[_dt.datetime, _dt.datetime, str]:
    """(the first midnight, the midnight after, the label) of a day, week or month said, seen from the day `day`."""
    said, one = said.lower(), _dt.timedelta(days=1)
    monday, first = day - _dt.timedelta(days=day.weekday()), day.replace(day=1)
    before = (first - one).replace(day=1)
    if re.search(r"그제|그저께", said):
        return day - 2 * one, day - one, "그제"
    if re.search(r"어제|yesterday", said):
        return day - one, day, "어제"
    if re.search(r"달|금월|month", said):
        return (before, first, f"지난달 {before:%m-%d}") if re.search(r"지난|저번|last", said) else (first, day + one, "이번 달 1일")
    if re.search(r"주|week", said):
        return (monday - 7 * one, monday, f"지난주 {monday - 7 * one:%m-%d}(월)") if re.search(r"지난|저번|last", said) else (monday, day + one, "이번 주 월요일")
    return day, day + one, "오늘"                          # "지금까지" too


def _period(request: str, default_hours: int) -> Tuple[int, int, str, bool, str]:
    """window_of, and the words of a time in the sentence that were not used."""
    now = int(time.time())
    text = _PERIOD_ASIDE.sub(" , ", request or "")

    def read(m: Any, start: int, end: int, label: str) -> Tuple[int, int, str, bool, str]:
        return start, end, label, True, _unused_period(text[:m.start()] + " , " + text[m.end():])

    for pattern, unit, word in ((_MINUTES, 60, "분"), (_HOURS, 3600, "시간"), (_DAYS, 86400, "일")):
        m = pattern.search(text)
        if m:
            n = max(1, int(m.group(1)))
            return read(m, now - n * unit, now, f"최근 {n}{word}")
    m = _SPAN.search(text)
    if m:
        n = max(1, int(m.group(1)))
        return read(m, now - n * _UNIT_SECONDS[m.group(2)], now, f"최근 {n}{m.group(2)}")
    m = _SPAN_WORD.search(text)
    if m:
        n = (1, 2, 3, 7)[next(i for i, g in enumerate(m.groups()) if g) % 4]
        return read(m, now - n * 86400, now, f"최근 {n}일")
    m = _WEEK.search(text)
    if m:
        return read(m, now - 7 * 86400, now, "최근 7일")
    m = _WEEKS_MONTHS.search(text)
    if m:
        n = 1 if m.group(1) == "한" else max(1, int(m.group(1)))
        n *= 7 if m.group(2)[0] in "주wW" else 30
        return read(m, now - n * 86400, now, f"최근 {n}일")
    # Calendar days in the appliance's local time, as the table's times are shown ("오늘 생긴 문제" fell to the
    # default and listed every open problem -- 159, 12-02 round 2).
    zone = _zone()
    local = _dt.datetime.fromtimestamp(now, zone) if zone else _dt.datetime.fromtimestamp(now).astimezone()
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    midnight = int(day.timestamp())
    tz = local.strftime("%Z")
    m = _SINCE.search(text)
    if m:
        first_day, last_day = m.group("ko") or m.group("en") or m.group("from"), m.group("till") or m.group("till_en") or m.group("to") or ""
        began, _over, label = _calendar(first_day, day)
        over = _calendar(last_day, day)[1] if last_day else day + _dt.timedelta(days=1)
        for en, ko in (("yesterday", "어제"), ("today", "오늘"), ("this", "이번 "), ("last", "지난 "), ("week", "주"), ("month", "달"), ("now", "지금")):
            last_day = re.sub(rf"{en}\s*", ko, last_day, flags=re.I)
        used = m.span()
        if over <= began:                                  # "이번 주부터 어제까지" on a Monday: no such days
            last_day, over = "", day + _dt.timedelta(days=1)
            used = m.span("ko") if m.group("ko") else m.span()
        end = min(now, int(over.timestamp()))
        rest = text[:used[0]] + " , " + (m.group("more") or "") + " , " + text[used[1]:]
        return (int(began.timestamp()), end, f"{label}부터" + (f" {re.sub(' +', ' ', last_day)}까지" if last_day else "") + f"({tz})", True, _unused_period(rest))
    m = _SINCE_YESTERDAY.search(text)
    if m:
        return read(m, midnight - 86400, now, f"어제부터({tz})")
    m = _YESTERDAY.search(text)
    if m:
        return read(m, midnight - 86400, midnight, f"어제({tz})")
    m = _TODAY.search(text)
    if m:
        return read(m, midnight, now, f"오늘({tz})")
    m = _TWO_DAYS_AGO.search(text)
    if m:
        start = midnight - 2 * 86400
        return read(m, start, now if m.group(1) else start + 86400, f"그제부터({tz})" if m.group(1) else f"그제({tz})")
    m = _LAST_WEEK.search(text)
    if m:
        monday = day - _dt.timedelta(days=day.weekday())
        began = monday - _dt.timedelta(days=7)
        if m.group(1) or m.group(2):
            return read(m, int(began.timestamp()), now, f"지난주 {began:%m-%d}(월)부터({tz})")
        return read(m, int(began.timestamp()), int(monday.timestamp()),
                    f"지난주 {began:%m-%d}(월)~{monday - _dt.timedelta(days=1):%m-%d}(일)({tz})")
    # From Monday 00:00, as in Ops and Logs (admin 12-22).
    m = _THIS_WEEK.search(text)
    if m:
        return read(m, midnight - day.weekday() * 86400, now, f"이번 주 월요일부터({tz})")
    first = day.replace(day=1)
    m = _THIS_MONTH.search(text)
    if m:
        return read(m, int(first.timestamp()), now, f"이번 달 1일부터({tz})")
    m = _LAST_MONTH.search(text)
    if m:
        return read(m, int((first - _dt.timedelta(days=1)).replace(day=1).timestamp()), int(first.timestamp()), f"지난달({tz})")
    return now - default_hours * 3600, now, f"최근 {default_hours}시간(기본)", False, _unused_period(text)


def _without_periods(text: str) -> str:
    for rx in (_SINCE, _MINUTES, _HOURS, _DAYS, _SPAN, _SPAN_WORD, _WEEK, _WEEKS_MONTHS, _LAST_WEEK, _THIS_WEEK, _THIS_MONTH, _LAST_MONTH, _TWO_DAYS_AGO, _PERIOD_WORD):
        text = rx.sub(" ", text)
    return re.sub(r"(?<![A-Za-z])last\s+\d+\s+\w+", " ", text, flags=re.I)


_READ_HERE = (_BOTH_STATES, _LEVELS_TOGETHER, *(asked for asked, _n, _l in _TOPICS), _WARNING_ONLY, re.compile(rf"{_GRADED}만?", re.I), re.compile(r"(?:포트|port)\s*\d+|\d+\s*(?:번\s*)?포트", re.I))


def _unread(text: str, names: List[str], taken_out: bool) -> List[str]:
    """reading.unread of what is left once the topics, severities, ports and periods this server reads are out of it. "다른" and "나머지"
    are read when something was taken out: beside a name alone they are about the others."""
    odd = reading.unread(_without_periods(text), names, _READ_HERE)
    return [w for w in odd if not re.match(r"다른|나머지|딴|other|rest", w, re.I)] if taken_out else odd


def _periods_kept(text: str, start: int, end: int, named: bool) -> List[str]:
    """The periods it asks to leave out that are still in the answer: "이번 주 문제, 오늘 말고", or no other period at all. "어제 말고 오늘" is none."""
    out = []
    for m in _PERIOD_ASIDE.finditer(text):
        what = re.sub(r"\s*(?:에\s*생긴\s*)?(?:문제|이벤트|거|것|건)?\s*(?:은|는)?\s*(?:말고|빼고|제외하고|제외한|외에)는?$", "", m.group(0)).strip()
        a, b, _label, read, _odd = _period(what, 24)
        if not named or not read or (a < end and start < b):
            out.append(what)
    return out


def _unused_period(text: str) -> str:
    m = _PERIOD_WORD.search(text)
    return m.group(0).strip() if m else ""


def _epoch(v: Any) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    return f / 1000.0 if f > 1e11 else f        # epoch milliseconds -> seconds


def _when(v: Any) -> str:
    s = _epoch(v)
    if not s:
        return "-"
    try:
        # The zone "오늘" and "어제" are counted in: 159 runs on UTC and showed UTC beside a period in KST.
        zone = _zone()
        return (_dt.datetime.fromtimestamp(s, zone) if zone else _dt.datetime.fromtimestamp(s).astimezone()).strftime("%m-%d %H:%M %Z").strip()
    except (OSError, OverflowError, ValueError):
        return "-"


def _year(v: Any) -> str:
    try:
        return str(_dt.datetime.fromtimestamp(_epoch(v), _zone()).year) if _epoch(v) else ""
    except (OSError, OverflowError, ValueError):
        return ""


async def _by(until: Optional[float], call: Any) -> Any:
    """The answer of the appliance while the time of the question lasts, and a second at the least."""
    if until is None:
        return await call
    try:
        return await asyncio.wait_for(call, max(1.0, until - time.monotonic()))
    except asyncio.TimeoutError as exc:
        raise NiError("time", f"질문 하나에 쓰는 {READ_SECONDS:.0f}초가 지남") from exc


# "Time range is past the configured data retention period of 7 days. Please select a different time range" (159, 12-24, HTTP 400). Only this one: any
# other refusal stays the refusal it is.
_RETENTION = re.compile(r"data\s+retention\s+period(?:\s+of\s+(\d+)\s+days?)?", re.I)


def _retention_days(exc: NiError) -> int:
    m = _RETENTION.search(str(exc.detail)) if exc.status == 400 else None
    return int(m.group(1) or 7) if m else 0


class NotKept(Exception):
    """No day of the period is kept any more."""


@dataclass
class Kept:
    """The time range of a question, begun later when the appliance no longer keeps its first days."""
    range: Dict[str, int]
    note: str = ""
    tries: int = 0

    def later(self, exc: NiError) -> None:
        """Begin at the first kept moment, or raise what it is; the second time at the midnight after: the appliance's own count of days may be whole ones."""
        days = _retention_days(exc)
        if not days or self.tries >= 2:
            raise exc
        zone = _zone()
        first = _dt.datetime.fromtimestamp(int(time.time()) - days * 86400 + 300, zone)
        if self.tries:
            first = first.replace(hour=0, minute=0, second=0) + _dt.timedelta(days=1)
        self.tries += 1
        if first.timestamp() >= self.range["end_time"]:
            raise NotKept(f"NI 는 {days}일만 보관해", f"{first:%m-%d}") from exc
        if first.timestamp() <= self.range["start_time"]:
            if self.tries >= 2:
                raise exc
            return self.later(exc)
        self.range["start_time"] = int(first.timestamp())
        self.note = f"NI 는 {days}일만 보관해 {first:%m-%d} 부터 읽었습니다"


def _names(refs: Any, known: Optional[Dict[str, str]] = None) -> str:
    out = []
    for r in refs if isinstance(refs, list) else ([refs] if isinstance(refs, dict) else []):
        if isinstance(r, dict):
            eid = str(r.get("entity_id") or "")
            out.append(str(r.get("entity_name") or r.get("name") or (known or {}).get(eid) or eid))
    return ", ".join(o for o in out if o) or "-"


def _refs(e: Dict[str, Any]) -> List[Dict[str, Any]]:
    refs = e.get("anchor_entities")
    return [r for r in (refs if isinstance(refs, list) else [refs]) if isinstance(r, dict)]


def _anchor_ids(entities: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The anchor objects that came without a name (159: "12475:801:8560…"), once each, as NameRequestParam has them: the id and the time,
    here the event's -- an object that is gone since had its name then."""
    out: Dict[str, Dict[str, Any]] = {}
    for e in entities:
        when = int(_epoch(e.get("event_time_epoch_ms")))
        for r in _refs(e):
            if r.get("entity_id") and not (r.get("entity_name") or r.get("name")):
                out.setdefault(str(r["entity_id"]), {"entity_id": str(r["entity_id"]), **({"time": when} if when else {})})
    return list(out.values())


def _name_map(answer: Any) -> Dict[str, str]:
    """NamesResponse {"entities": [{"entity_id", "name"}]} (a "results" list is read the same way)."""
    items = (answer.get("entities") or answer.get("results") or []) if isinstance(answer, dict) else []
    out = {}
    for it in items if isinstance(items, list) else []:
        if isinstance(it, dict) and it.get("entity_id") and (it.get("name") or it.get("entity_name")):
            out[str(it["entity_id"])] = str(it.get("name") or it.get("entity_name"))
    return out


_CUT_NAME = re.compile(r"(?<=[A-Za-z0-9_\-.])…(?=[A-Za-z0-9_\-.])")


def _names_match(asked: str, objects: str) -> bool:
    want = asked.strip().lower()
    head, cut, end = want.partition("...")
    if cut and len(head + end) >= 4 and end:
        # "seg-1a2b...9f0e", as a person or a model shortens a long name.
        return any(len(o) >= len(head + end) and o.startswith(head) and o.endswith(end) for o in (x.strip().lower() for x in objects.split(",")))
    for o in (x.strip().lower() for x in objects.split(",")):
        if o == want or o.split(".")[0] == want or want.split(".")[0] == o:
            return True
    return False


def problem_row(e: Dict[str, Any], known: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    t = e.get("event_time_epoch_ms") or e.get("last_updated_timestamp") or e.get("time")
    return {"time": _when(t), "epoch": _epoch(t), "year": _year(t),
            "severity": _SEVERITY_KO.get(str(e.get("severity") or "").upper(), e.get("severity") or "-"),
            "raw_severity": str(e.get("severity") or "").upper(),
            "name": str(e.get("name") or e.get("event_type") or "-")[:120],
            "object": _names(e.get("anchor_entities"), known),
            "kinds": {str(x.get("entity_id")): x.get("entity_type") for x in _refs(e)},
            "status": str(e.get("status") or ("CLOSED" if e.get("archived") else "OPEN" if "archived" in e else "-")).upper()}


def flow_row(e: Dict[str, Any]) -> Dict[str, Any]:
    port = e.get("port")
    if isinstance(port, dict):
        port = port.get("display") or port.get("start") or port.get("iana_name")
    return {"flow": str(e.get("name") or "-")[:120],
            "port": port if port not in (None, "") else "-",
            "protocol": e.get("protocol") or "-",
            "action": str(e.get("firewall_action") or "-").upper(),
            "traffic": str(e.get("traffic_type") or "-").replace("_", " ").lower()}


def vm_row(e: Dict[str, Any]) -> Dict[str, Any]:
    ips = [_g(i, "ip_address") or _g(i, "ip_address", "ip_address") for i in e.get("ip_addresses") or []]
    return {"name": e.get("name") or "-", "ip": ", ".join(str(i) for i in ips if i) or "-",
            "groups": len(e.get("security_groups") or []), "os": e.get("os") or e.get("guest_os") or "-"}


COLS = {
    "problem": [("time", "시각"), ("severity", "심각도"), ("name", "문제"), ("object", "대상"), ("status", "상태")],
    "flow": [("flow", "통신(출발→도착)"), ("port", "포트"), ("protocol", "프로토콜"), ("action", "방화벽"), ("traffic", "종류")],
    "rank": [("rank", "순위"), ("vm", "VM"), ("total", "통신량 합계"), ("sent", "출발인 통신"), ("got", "도착인 통신")],
    "vm": [("name", "VM"), ("ip", "IP"), ("groups", "보안 그룹 수"), ("os", "OS")],
}


def _cell(v: Any) -> str:
    return "-" if v is None else str(v).replace("|", "/").replace("\n", " ")


def _table(rows: List[Dict[str, Any]], cols: List[Tuple[str, str]]) -> str:
    head = "| " + " | ".join(t for _k, t in cols) + " |"
    sep = "|" + "|".join("---" for _ in cols) + "|"
    return "\n".join([head, sep] + ["| " + " | ".join(_cell(r.get(k)) for k, _t in cols) + " |" for r in rows])


def _entities(fetched: Any) -> List[Dict[str, Any]]:
    """The entity bodies of /entities/fetch: {"results": [{"entity_id", "entity_type", "entity": {...}}]}; a flat item is
    taken as the entity itself."""
    out = []
    for item in (fetched.get("results") if isinstance(fetched, dict) else fetched) or []:
        if isinstance(item, dict):
            out.append(item.get("entity") if isinstance(item.get("entity"), dict) else item)
    return out


def _hits(found: Any) -> Tuple[List[Dict[str, Any]], int]:
    hits = [r for r in (found.get("results") if isinstance(found, dict) else []) or []
            if isinstance(r, dict) and r.get("entity_id")]
    total = int((found.get("total_count") if isinstance(found, dict) else 0) or len(hits))
    return hits, max(total, len(hits))


def next_questions(kind: str, severe_only: bool, named: bool = False) -> List[str]:
    """Follow-up questions an operator asks next (none came with any NI answer on 159's 12-02 operator run). Each names NI,
    so the agent sends it back here, and each is one this server answers."""
    if kind == "problem":
        # The question just answered is not offered back (#892 P3-1).
        return ((["NI 열린 문제 보여줘"] if severe_only or named else ["NI 심각한 문제만 보여줘"])
                + ([] if named else ["NI 최근 24시간에 생긴 문제 보여줘"]) + (["NI 심각한 문제만 보여줘"] if named and not severe_only else []))
    return ["NI 열린 문제 보여줘", "NI 심각한 문제만 보여줘"]


class NiService:
    def __init__(self, config: Config, client: NiClient):
        self.config = config
        self.client = client

    async def query(self, request: str, name: str = "", peer: str = "") -> Dict[str, Any]:
        request = whole_again(request, name) if not peer else request
        kind = kind_of(request, name, peer)
        if kind == "out_of_scope":
            return {"reply": SCOPE + ". 이 질문(방화벽 경로 분석·마이크로 세그먼트·애플리케이션 발견·설정 방법, 다른 제품의 알림·객체 등)은 "
                             "이 서버가 읽지 않습니다 — 지어내지 않습니다.", "kind": kind, "source": "ni", "used": {},
                    "next": next_questions(kind, False)}
        request, name, peer = (_CUT_NAME.sub("...", x or "") for x in (request, name, peer))
        a, b = _safe(name), _safe(peer)
        # One space each: the optional parts of the patterns below try every split of a long run of them (2,000 took minutes).
        text = re.sub(r"\s+", " ", request or "")
        plain = text                                       # the digits of a name are no time: "web-3 일..."
        for n in [x for x in (name, peer) if x] + names_said(text):
            plain = plain.replace(n, " , ")
        start, end, period, named, unused_period = _period(plain, self.config.default_hours)
        body: Dict[str, Any] = {"size": PAGE, "time_range": {"start_time": start, "end_time": end}}
        notes: List[str] = []
        levels: Tuple[str, ...] = ()
        still_in = _periods_kept(plain, start, end, named)
        severe_only = False
        open_only = False
        topic: "Tuple[Any, str] | None" = None
        aside: Tuple[LeaveOut, ...] = ()
        names: List[str] = []
        names_aside: List[str] = []
        ports_asked: List[str] = []
        warning_only = False
        flow = FlowAsked()
        if kind == "problem":
            body["entity_type"] = "ProblemEvent"
            names = names_said(text)
            names_aside, names_kept, asked = names_put_aside(text, names + ([name] if name else []))
            if named:
                asked = _PERIOD_ASIDE.sub(" , ", asked)    # "어제 말고 오늘": the other day was read instead
            read = topics_asked(asked)
            aside = read.aside
            names_only = doubt.after_known(asked, names_said)
            if any(_names_match(n, a) for n in names_aside + names_kept):
                a = ""                                     # named to be left out, not to be shown
            # What the sentence still asks for once the things put aside are out of it: "심각한 거 빼고" gave the critical ones only.
            rest = read.rest
            things = _things(rest, (name,) if name else ())
            if a and not doubt.places(rest, name):
                things += [Thing(name, m.span()) for m in _THIS_ONE.finditer(rest)]
            off = {things[i].label for i in _denied(rest, things)}
            names = [] if a and name not in off else [n for n in names if n not in names_aside + names_kept and doubt.places(names_only, n)]
            severity = "CRITICAL" if _SEVERE.search(rest) else "WARNING" if _WARNING_ONLY.search(rest) else ""
            # The topics among them are in read.not_left_out already, and the closed ones are left out by the search ("not resolved").
            lost = [x for x in dict.fromkeys(x.label for x in things) if x in off and not any(x == label for _a, _n, label in _TOPICS)
                    and not _joined(x) and x != "닫힌 것" and (x != "경고" or severity == "WARNING")]
            # A name cuts the list, or is left out of it, when all of the sentence is read. A name sent beside a sentence that does not say it
            # is the caller's filter.
            in_it = [n for n in names if not _joined(n)] + ([a] if a and (doubt.places(rest, name) or _THIS_ONE.search(rest)) else [])
            odd: List[str] = []
            if in_it or names_aside:
                odd = _unread(_THIS_ONE.sub(" ", names_only if names_only != asked else rest), [*names, name] if name else names, bool(names_aside or aside or read.objects))
            if a and a in in_it and not reading.against(odd) or name and set(names_aside) == {name} and not reading.against(odd):
                odd = []                                   # the caller's own name, and nothing unread that can be against it
            free = [n for n in dict.fromkeys(in_it + names_aside) if odd and n not in off]
            if free:
                notes.append(f"{'·'.join(free)} (으)로 거르지 않았습니다 — {reading.said(odd)}")
                names_aside = []
            # A second name beside the one sent: "esx08 이랑 esx09 문제" with name=esx08 was esx08's alone.
            more = [n for n in names_said(names_only) if a and doubt.places(rest, name) and n not in names_aside + names_kept and n not in off and not _names_match(n, a)
                    and not _joined(n) and not _INTERFACE.match(n) and not re.match(r"\d", n)]
            if more and not odd and not _unread(rest, [name, *names_said(rest)], bool(names_aside or aside or read.objects)):
                names, a = [name, *more], ""
            elif more:
                notes.append(f"{'·'.join(more)} (으)로는 거르지 않았습니다")
            levels = levels_asked(rest)
            if levels and not any(_SEVERITY_KO[x] in off for x in levels):
                severity = ""
            else:
                levels = ()
            unread_asides = _filters_what_it_leaves_out(_PERIOD_ASIDE.sub(" , ", text), read.only[1] if read.only else "", [x for x in (severity, *levels) if x], in_it, [x.label for m in _LEFT_OUT.finditer(asked) for x in _left_out_in(m.group('ko') or m.group('en') or m.group('non'))]) if not _NOT_TAKEN.get() else []
            if unread_asides:
                # Nothing of it filters, the name in it included: everything else of the sentence, and what was not left out.
                plain_text = _PERIOD_ASIDE.sub(" , ", text)
                said_so = tuple(_BLANK_NOUN.sub("", plain_text[a:b]).strip(" ,") or plain_text[a:b].strip(" ,") for a, b, _s, _e in unread_asides)
                said_so = tuple(re.sub(rf"^{_NI_SAID}|\s*,\s*(?:NI|vRNI)$", "", x, flags=re.I) for x in said_so)
                of_it = any(doubt.places(x, name) for x in said_so) if name else False
                token = _NOT_TAKEN.set(said_so)
                try:
                    return await self.query(_blank(plain_text, [(s, e) for _a, _b, s, e in unread_asides]) + " , 문제", "" if of_it else name, peer)
                finally:
                    _NOT_TAKEN.reset(token)
            wanted = Wanted(() if odd else tuple(names), "" if odd and a in in_it else a, read.only, severity, tuple(off))
            cut = [x for x in (*wanted.names, wanted.name, wanted.topic[1] if wanted.topic else "", _SEVERITY_KO.get(wanted.severity, "")) if x]
            in_words = [x for x in still_in if named and x not in read.objects]
            if in_words:
                notes.insert(0, _objects_said(in_words))
            ports = ports_of(text, *[x for x in (name, *names_said(text)) if x])
            if ports:
                notes.append(f"포트 {'·'.join(ports)} 조건은 쓰지 않았습니다")
            if read.objects:
                notes.insert(0, _objects_said(read.objects) + (f" · {'·'.join(cut)}만 보임" if cut else ""))
            for said in (read.not_left_out, _not_left_out([(None, "·".join(lost))]) if lost else ""):
                if said:
                    notes.insert(0, said)
            if _NOT_TAKEN.get():
                notes.insert(0, " · ".join(f"'{x}' 을(를) 빼지 못했습니다" for x in _NOT_TAKEN.get()) + " — 아래에 섞여 있을 수 있습니다")
            names, a, topic = list(wanted.names), wanted.name, wanted.topic
            no_open = any(x.state == "OPEN" and not x.name_rx for x in aside) or "열린 것" in off
            both_states = bool(_BOTH_STATES.search(rest)) and not {"열린 것", "닫힌 것"} & off
            open_only = not no_open and not both_states and (bool(_OPEN.search(rest)) or "닫힌 것" in off or not _CLOSED.search(rest))
            if open_only:
                body["filter"] = OPEN_FILTER
                no_closed = "닫힌 것" in off or any(x.state == "CLOSED" and not x.name_rx for x in aside)
                notes.append("열린 것만" + (" — 닫힌 것 제외" if no_closed else ""))
                aside = tuple(x for x in aside if x.state != "CLOSED" or x.name_rx)      # the search's filter does it
                if not named:
                    # An open problem raised a week ago is still open: no default window on the open ones (P2).
                    body.pop("time_range")
                    period = "지금 열린 것(기간 없음)"
            if wanted.severity:
                severe_only, warning_only = wanted.severity == "CRITICAL", wanted.severity == "WARNING"
                body["filter"] = " and ".join(x for x in (body.get("filter"), f"severity = '{wanted.severity}'") if x)
                notes.append("심각만" if severe_only else "경고만")
                # "경고 말고 심각한 문제만": the one level asked for already leaves the others out.
                aside = tuple(x for x in aside if not x.severity or x.name_rx)
            if both_states:
                notes.append("열린 것과 닫힌 것")
            elif not open_only and not no_open:
                notes.append("닫힌 것 포함 — 열린 것도 함께 보임")
            if levels:
                notes.append(f"{'·'.join(_SEVERITY_KO[x] for x in levels)}만")
                aside = tuple(x for x in aside if not x.severity or x.name_rx)
            if topic:
                notes.append(f"문제 이름이 {topic[1]} 인 것만")
            if a:
                notes.append(f"대상 이름에 '{a}' 가 든 것만")
            if asks_ni_alerts(text):
                # Said, so the user knows the alerts list is the problem list (NI raises its alerts as problem events).
                notes.append("NI 알림은 문제 이벤트로 올라오므로 해당 문제 전체를 보임 — 알림을 걸지 않은 문제도 포함")
        elif kind == "flow":
            flow = flow_asked(text, name, peer)
            a, b = _safe(flow.one), ""
            others = tuple(_safe(x) for x in flow.others)
            left_out = tuple(_safe(x) for x in flow.aside)
            ports_said = ports_of(text, *[x for x in (name, peer, *names_said(text)) if x])
            if still_in:
                notes.append(_objects_said(still_in))
            if flowrank.asked(plain, bool(a)):
                if unused_period:
                    notes.append(f"말씀하신 '{unused_period}' 은(는) 기간으로 쓰지 않았습니다")
                return await self._rank(text, a, flow, ports_said, body["time_range"], period, notes)
            if not a and any("빼지 못했습니다" in n for n in flow.notes):
                return {"reply": f"{flow.notes[-1]} — 무엇과 통신하지 않은 것은 이 서버가 읽지 못합니다. 통신이 없다는 뜻이 아닙니다. {flowrank.READS}",
                        "kind": kind, "error": "name_needed", "source": "ni", "used": {}}
            if not a and flow.both:
                a = _safe(flow.both[0])
            if not a:
                return {"reply": (f"{flow.notes[-1]}. " if flow.notes else f"{'·'.join(flow.aside)} 을(를) 제외하면 남는 VM 이름이 없습니다. " if flow.aside else "") + "어느 VM 의 통신인지 이름(name)이 필요합니다 — 두 VM 사이면 name 과 peer 를 함께 주세요.",
                        "kind": kind, "error": "name_needed", "source": "ni", "used": {}}
            body["entity_type"] = "Flow"
            body["filter"] = " or ".join(_flow_filter(_safe(x)) for x in flow.both) if flow.both else _flow_filter(a, others)
            notes += [*flow.notes, f"{'·'.join(flow.both)} 각각의 송수신" if flow.both else f"{a} ↔ {'·'.join(others)}" if others else f"{a} 의 송수신"]
            unused = flowrank.not_used(text, in_a_list=True)
            if unused:
                notes.append(f"{'·'.join(unused)} 조건은 쓰지 않았습니다")
            # Matched on the rows read: "443 포트만" showed the NTP flow on 123 (159, 12-02 round 2).
            ports_asked = ports_said
            if ports_asked:
                notes.append(f"포트 {'·'.join(ports_asked)} 만")
        else:
            body["entity_type"] = "VirtualMachine"
            body["filter"] = f"name = '{a}'"
            body.pop("time_range", None)
        if unused_period and kind != "vm":
            notes.insert(0, f"말씀하신 '{unused_period}' 은(는) 기간으로 쓰지 않았습니다")
        # Rows cut here after the read (a period, a name, a topic) need every hit read, not the first 30: the 30 read were
        # the critical ones, all older than the day, and "최근 24시간" said 0 of 63 (159, 12-02 round 2).
        # Oldest-first too: sorting the 30 critical ones read is not "the oldest" (#893 review P3-1). These read in the
        # search's own order -- critical-first would again leave a recent warning past the cap (P3-3).
        cut_here = kind == "problem" and bool(named or a or names or names_aside or topic or aside or levels or _OLDEST.search(text))
        read_cap = READ_PROBLEMS if kind == "problem" else self.config.max_rows
        # A level asked for is already the search's filter: the critical-first read would add "and CRITICAL" to a
        # warnings-only filter and then claim the critical ones were read first (#893 review P2-5a).
        crit_first = kind == "problem" and not (severe_only or warning_only or cut_here)
        no_names = False
        period_cut = False
        cut_note = ""
        again = _AGAIN.get()
        if again and again.kind == kind and again.period == period and again.filter == body.get("filter"):
            got = again                                    # the same problems, asked with a name now
        else:
            kept = Kept(body.get("time_range") or {})
            said_before = list(notes)
            while True:
                try:
                    got = await self._read(kind, body, crit_first, read_cap, again.until if again else time.monotonic() + READ_SECONDS,
                                           lambda: self._flow_hits(body, a, others, left_out, flow.guessed, ports_asked, notes))
                    break
                except NiError as e:
                    try:
                        kept.later(e)
                    except NotKept as none:
                        return self._not_kept(none, kind, period)
                    except NiError as other:
                        return self._failed(other)
                    notes[:] = said_before
            got.period, got.kept = period, kept.note
        if got.kept:
            # The rows are cut by the period asked, not by the day the search could start: an open problem that began on 12-15 comes
            # back from a search of 12-17 on, and "지난주" left it out as outside the week (QA on #1191).
            notes.insert(0, got.kept)
        hits, total, entities, crit_total, crit_done = got.hits, got.total, got.entities, got.crit_total, got.crit_done
        dropped, unread, bare_reads, last_err = got.dropped, got.unread, got.bare_reads, got.last_err
        if hits and not entities:
            # The search found them and the fetch said nothing: a read failure, never "none" (P2).
            return {"error": "ni_fetch", "reply": f"Operations for Networks 가 {total}건을 찾았지만 내용을 읽지 못했습니다(entities/fetch 와 "
                                                  "개별 조회 모두 id 만 돌려줌). 답을 지어내지 않고 여기서 멈춥니다.", "kind": kind, "source": "ni", "used": {}}
        if kind == "problem" and got.known is None:
            got.known, got.no_names_why = await self._object_names(_anchor_ids(entities), got.until)
        known, no_names_why = got.known or {}, got.no_names_why
        rows = [problem_row(e, known) for e in entities] if kind == "problem" else \
            [{"flow": flow_row, "vm": vm_row}[kind](e) for e in entities]
        if kind == "problem" and not again:
            # Only the answer tells that "prodweb" is a name: the sentence is read once more knowing it, and nothing is asked twice.
            objects_here = _objects_in(text, rows, name)
            if objects_here:
                set_names, set_read = _READ_NAMES.set(objects_here), _AGAIN.set(got)
                try:
                    return await self.query(request, name, peer)
                finally:
                    _READ_NAMES.reset(set_names)
                    _AGAIN.reset(set_read)
        partial = total > len(hits)
        by_name = False
        for cut_name in dict.fromkeys(x for x in ([a, *names, *names_aside] if kind == "problem" else []) if "..." in x):
            fits = list(dict.fromkeys(o.strip() for r in rows for o in r["object"].split(",") if _names_match(cut_name, o)))
            if len(fits) > 1:
                notes.append(f"'{cut_name}' 에 맞는 대상이 {len(fits)}개")
        nameless = [r for r in rows if kind == "problem" and any(_ID_ONLY.fullmatch(o.strip()) and o.strip() != "-" for o in r["object"].split(","))]
        if nameless and any(not _ID_ONLY.fullmatch(o.strip()) for r in rows for o in r["object"].split(",")) and (a or names or names_aside):
            # Some objects have names and some only ids: what those are is not known either way.
            doubtful = [f"{'·'.join(dict.fromkeys(names_aside))} 이(가) 남아"] if names_aside else []
            doubtful += [f"{'·'.join([a] if a else names)} 의 것이 빠져"] if a or names else []
            notes.insert(0, f"대상 이름을 읽지 못한 문제 {len(nameless)}건이 있어 {', '.join(doubtful)} 있을 수 있습니다")
        if kind == "problem" and (names or names_aside):
            # Before the period cut: a host with no problem this week is still known here.
            objects = [o.strip() for r in rows for o in r["object"].split(",") if o.strip() not in ("", "-")]
            ids_only = bool(objects) and all(_ID_ONLY.fullmatch(o) for o in objects)
            here = [n for n in names if any(_names_match(n, r["object"]) for r in rows)]
            missing = [n for n in names if n not in here and not _joined(n)]
            if names_aside and ids_only:
                notes.insert(0, f"{'·'.join(names_aside)} 을(를) 빼지 못했습니다 — 대상이 이름 없이 id 로만 옴")
                topic = None                               # the same rule as in Wanted
                notes = [n for n in notes if not n.startswith("문제 이름이 ")]
            else:
                gone = [n for n in dict.fromkeys(names_aside) if not rows or any(_names_match(n, r["object"]) for r in rows)]
                aside += tuple(LeaveOut(f"대상 {n}", object=n) for n in gone)
                absent = [n for n in dict.fromkeys(names_aside) if n not in gone and not _joined(n)]
                if absent:
                    # "뺀 것 0건" reads as done; a name mistyped was never there to leave out.
                    notes.append(f"뺄 대상이 없습니다 — 읽은 문제의 대상에 '{'·'.join(absent)}' 은(는) 없음")
            if missing and rows:
                said = "·".join(missing)
                notes.insert(0, f"'{said}' (으)로 거르지 못했습니다 — 대상이 이름 없이 id 로만 옴" if ids_only else
                             f"읽은 문제의 대상에 '{said}' 은(는) 없습니다" + ("" if here else " — 거르지 않고 모두 보임"))
            if here:
                by_name = True
                notes.append(f"대상이 '{'·'.join(here)}' 인 것만")
        if kind == "problem" and named:
            # NI's time_range picks the problems that existed in the window, not the ones that began in it: "최근 24시간"
            # listed problems raised on 10-30 (159, 12-02 operator run). The rows are cut to the ones that began in it.
            # A row with no time is kept and counted apart: "not in the window" is not known of it (#892 P2-2).
            began = [r for r in rows if not r.get("epoch") or start <= r.get("epoch", 0) < end + 1]
            if len(began) != len(rows):
                left_out = [r for r in rows if r not in began]
                notes.append(f"{period} 안에 생긴 것만 — 읽은 {len(rows)}건 중")
                where = "기간 밖에" if period.startswith(("어제(", "그제(", "지난달(")) or "(일)(" in period or "까지(" in period else "기간 전에"      # "어제" also leaves out today's
                cut_note = (f"{where} 생겨 아직 열려 있는 {len(left_out)}건" if open_only else f"{where} 생긴 {len(left_out)}건")
                cut_note = (cut_note
                            + (f"(심각 {sum(1 for r in left_out if r.get('raw_severity') == 'CRITICAL')}건)"
                               if any(r.get("raw_severity") == "CRITICAL" for r in left_out) else "")
                            + ("은 뺐습니다 — 기간 없이 \"NI 열린 문제 보여줘\" 로 보입니다." if open_only else "은 뺐습니다."))
                rows = began
                period_cut = True
            unknown_time = sum(1 for r in rows if not r.get("epoch"))
            if unknown_time:
                notes.append(f"생긴 시각을 모르는 {unknown_time}건 포함")
        if kind == "problem":
            if by_name:
                rows = [r for r in rows if any(_names_match(n, r["object"]) for n in here)]
            if a:
                # NI's filter on anchor names is not confirmed on a real appliance, so the name is matched here; the
                # header says it was matched among the problems read (P1-2). Whole names only: esx1 must not take
                # esx10..esx19 (N4); an FQDN matches by its first label.
                objects = [o.strip() for r in rows for o in r["object"].split(",")]
                unnamed = bool(objects) and all(_ID_ONLY.fullmatch(o) for o in objects)
                some_ids = any(_ID_ONLY.fullmatch(o) and o != "-" for o in objects)
                rows = [r for r in rows if _names_match(a, r["object"])]
                if some_ids and not unnamed and not rows:
                    # Some objects named, some ids: the ones with ids cannot be ruled out either (#893 review P3-4).
                    cut_note = ((cut_note + "\n") if cut_note else "") + "일부 대상은 이름 없이 id 로만 와서 그 안은 찾지 못했습니다."
                no_names = unnamed and not rows
                if no_names:
                    # Every object came back as an id (159: "12475:801:8560…", entities/names gave nothing): no name can
                    # match, and "0건" would read as "nothing about it" (159, 12-02 round 2).
                    cut_note = ((cut_note + "\n") if cut_note else "") + (f"Operations for Networks 가 대상 이름을 주지 않아(id 만) '{a}' 로 거를 수 없습니다 — "
                                "이 문제들에 그 대상이 없다는 뜻이 아닙니다. 이름 없이 \"NI 열린 문제 보여줘\" 로 보세요.")
            if levels:
                rows = [r for r in rows if r.get("raw_severity") in levels]
            if topic:
                rows = [r for r in rows if topic[0].search(r["name"])]
            if aside:
                left = [r for r in rows if not any(x.hits(r) for x in aside)]
                labels = "·".join(x.label for x in aside)
                notes.append(f"{labels} 제외 — 뺀 것 {len(rows) - len(left)}건")
                if not left and rows:
                    cut_note = ((cut_note + "\n") if cut_note else "") + (
                        f"{'읽은 것 가운데 ' if partial else ''}{labels} 을(를) 빼면 남는 문제가 없습니다.")
                rows = left
            if _OLDEST.search(text):
                rows.sort(key=lambda r: r.get("epoch") or float("inf"))
                notes.append("오래된 순")
            else:
                rows.sort(key=lambda r: (_SEVERITY_ORDER.get(r.get("raw_severity"), 9), -r.get("epoch", 0)))
        elif kind == "flow" and ports_asked:
            rows = [r for r in rows if str(r.get("port")) in ports_asked]
        subject = {"problem": "문제 이벤트", "flow": "통신(flow)", "vm": "VM"}[kind]
        unit = "건" if kind != "vm" else "대"
        count = len(rows) if ((kind == "problem" and (a or by_name or period_cut or topic or aside or levels)) or ports_asked) else total
        no_name = sum(1 for r in rows if kind == "problem" and shorten.unnamed(r["object"]))
        if no_name and not any("이름을 읽지 못한" in n for n in notes):
            notes.append(f"대상 이름 못 읽음 {no_name}건")
        head = f"Operations for Networks {subject} {count}{unit}" + (f" — {period}" if kind != "vm" else "")
        if notes:
            head += f" ({', '.join(notes)})"
        tail: List[str] = []
        if partial:
            # How many critical ones were read is counted from what was read, not from the page size (#891 P1-1).
            crit_read = sum(1 for r in rows if r.get("raw_severity") == "CRITICAL") if kind == "problem" else 0
            crit_note = ""
            if kind == "problem" and not severe_only and not period_cut and not topic and not aside and not by_name and not levels:
                # After the period cut the critical count of the search is "existed in the window", the read one "began in
                # it": the two do not compare (#892 P2-1); what was cut is said on its own line below.
                crit_note = (" — 심각한 것은 따로 모두 읽어 먼저 보입니다" if crit_done and crit_read >= crit_total and not a
                             else f" — 심각한 것 {crit_total}건 중 {crit_read}건을 먼저 보입니다" if crit_done and not a
                             else " — 읽지 못한 것 가운데 심각한 것이 있을 수 있습니다" if dropped and not a else "")
            tail.append(f"전체 {total}{unit} 중 {len(hits)}{unit}만 읽었습니다" + crit_note
                        + (f"; '{a}' 는 읽은 것 안에서만 찾았습니다" if kind == "problem" and a else "")
                        + ("; 이름·포트는 읽은 것 안에서만 거렀습니다" if (topic or aside or by_name or levels or ports_asked) and not a else "") + ".")
        if cut_note:
            tail.append(cut_note)
        if no_name and no_names_why:
            tail.append(no_names_why)
        if unread:
            # The appliance's own reason is said: 16 of 30 warnings went unread on 159 (12-02 round 2) with no way to see why.
            # Both causes when both happened: one HTTP 500 must not read as the reason for the bare ones (#894 review P2-5).
            parts = ([f"{unread - bare_reads}건 오류(마지막: {str(last_err)[:120]})"] if last_err is not None else []) \
                + ([f"{bare_reads}건은 내용 없이 id 만 돌아옴"] if bare_reads else [])
            why = (" — " + ", ".join(parts)) if parts else ""
            tail.append(f"읽으려던 {len(hits)}{unit} 중 {unread}{unit}은 내용을 읽지 못했습니다(그사이 닫혔거나 조회 실패{why}) — 표에 없습니다.")
        reply = ""
        if kind == "problem" and a and no_names:
            # Not "0건 / 없습니다" first and the reason last: the head a model quotes says it could not filter (#893 P2-6a).
            head = f"Operations for Networks 문제 이벤트 — '{a}' 로 거를 수 없음(대상이 이름 없이 id 로만 옴)"
            reply = head + "\n\n" + "\n".join(tail)
        elif not rows and kind == "flow":
            # The flows it saw, not the traffic there was: a wrong name, or a source not collected, has none either.
            reply = head + "\n\n" + (f"읽은 {len(hits)}건 가운데에는 없습니다." if partial and hits else "이 조건으로 읽은 통신은 없습니다." if partial else
                                    "Operations for Networks 의 통신 기록에 이 조건의 것이 없습니다 — 통신이 없었다는 뜻은 아닙니다"
                                    "(이름이 다르거나 flow 를 수집하지 않는 구간이면 보이지 않습니다).")
            if tail:
                reply += "\n\n" + "\n".join(tail)
        elif not rows:
            reply = head + "\n\n" + ("조건에 맞는 것이 없습니다." if kind != "vm" else f"'{a}' 이름의 VM 을 찾지 못했습니다.")
            if tail:
                reply += "\n\n" + "\n".join(tail)
        out = {"reply": reply, "kind": kind, "count": count, "read": len(hits), "shown": 0,
               "source": "ni", "used": {"path": "/api/ni/search", "entity_type": body["entity_type"],
                                        "filter": body.get("filter", ""), "period": period if kind != "vm" else ""},
               "next": next_questions(kind, severe_only, named and kind == "problem")}
        if rows and kind == "problem":
            rows = shorten.table_rows(rows)
            tail.append(shorten.codes(rows[:shorten.LIST_ROWS]))
            tail = [x for x in tail if x]
        if rows:
            out["reply"], out["shown"] = self._fit(head, rows, COLS[kind], tail, unit, out)
        return out

    async def _read(self, kind: str, body: Dict[str, Any], crit_first: bool, read_cap: int, until: float, flow_hits: Any) -> Read:
        """The search and the bodies of its hits."""
        pages_until = until - READ_SECONDS * (1 - PAGES_SHARE)
        crit_total, crit_done, dropped, unread, bare_reads = 0, False, False, 0, 0
        last_err: "NiError | None" = None
        if kind == "flow":
            hits, total = await flow_hits()
        elif kind == "problem":
            hits, total = await self._all_hits(body, pages_until)
        else:
            hits, total = _hits(await self.client.search(body))
        if crit_first and total > len(hits):
            # Only a page came back: read the critical ones on their own too, so a page of warnings cannot hide
            # them (P1-3).
            crit = dict(body, filter=" and ".join(x for x in (body.get("filter"), "severity = 'CRITICAL'") if x))
            crit_hits, crit_total = await self._all_hits(crit, pages_until)
            crit_done = True
            seen = {h["entity_id"] for h in crit_hits}
            hits = (crit_hits + [h for h in hits if h["entity_id"] not in seen])[:max(read_cap, len(crit_hits))]
        # Only the problems are read by the hundred; the few flows or VMs are one call.
        entities, got = await self._bodies(self.client.fetch, hits, body["entity_type"], until, PAGE if kind == "problem" else max(1, len(hits)))
        if entities and all(set(e) <= _BARE_KEYS for e in entities) and body["entity_type"] == "ProblemEvent":
            # The problem events' own bulk read first: one call, where the one-by-one reads below are up to 30.
            try:
                bulk, of_bulk = await self._bodies(self.client.fetch_problems, hits, "ProblemEvent", until, PAGE)
            except NiError as exc:
                log.info("ni: problems/fetch refused (%s) -- reading one by one", exc)
                bulk = []
            if bulk and not all(set(e) <= _BARE_KEYS for e in bulk):
                entities, got = bulk, of_bulk
        if entities and not all(set(e) <= _BARE_KEYS for e in entities):
            dropped, hits = len(got) < len(hits), got
        if entities and all(set(e) <= _BARE_KEYS for e in entities):
            # The ids came back without their bodies: read each one. It may be stopped by the time, so with more than a few
            # the critical ones are searched first whatever the page -- else 30 warnings hid a critical one in the
            # 35th place while the tail said "the critical ones were all read" (#891 review P1-1).
            if crit_first and not crit_done and len(hits) > self.config.max_rows:
                crit = dict(body, filter=" and ".join(x for x in (body.get("filter"), "severity = 'CRITICAL'") if x))
                crit_hits, crit_total = await self._all_hits(crit, pages_until)
                crit_done = True
                seen = {h["entity_id"] for h in crit_hits}
                hits = crit_hits + [h for h in hits if h["entity_id"] not in seen]
            hits = hits[:read_cap]
            log.info("ni: entities/fetch gave ids only -- reading %d %s one by one", len(hits), body["entity_type"])
            entities = []
            tried: List[Dict[str, Any]] = []
            for at in range(0, len(hits), READ_AT_ONCE):
                if tried and time.monotonic() > until:
                    break
                some = hits[at:at + READ_AT_ONCE]
                # The first ones are waited for: an answer late is better than none.
                read = await asyncio.gather(*(_by(until if at else None, self._read_one(body["entity_type"], h)) for h in some), return_exceptions=True)
                for hit, one in zip(some, read):
                    if isinstance(one, NiError) and one.kind == "time":
                        continue                       # not read for the time: said as such, not as a failure
                    tried.append(hit)
                    if isinstance(one, NiError):
                        # A problem may close between the search and the read: one 404 does not cost the answer (P1-2).
                        unread += 1
                        last_err = one
                    elif isinstance(one, BaseException):
                        raise one
                    elif isinstance(one, dict) and not set(one) <= _BARE_KEYS:
                        entities.append(one.get("entity") if isinstance(one.get("entity"), dict) else one)
                    else:
                        unread += 1
                        bare_reads += 1
            dropped, hits = len(tried) < len(hits), tried
            if entities:
                log.info("ni: %s fields: %s", body["entity_type"], sorted(entities[0])[:40])
            elif last_err is not None:
                raise last_err
        return Read(kind, body.get("filter"), until, hits, total, entities, crit_total, crit_done, dropped, unread, bare_reads, last_err)

    async def _all_hits(self, body: Dict[str, Any], until: float) -> Tuple[List[Dict[str, Any]], int]:
        """The hits of a search page after page, by its cursor, up to READ_PROBLEMS and the time. A later page that fails leaves what was read."""
        answer = await self.client.search(body)
        hits, total = _hits(answer)
        seen, followed = {h["entity_id"] for h in hits}, {""}
        while len(hits) < min(total, READ_PROBLEMS) and time.monotonic() < until:
            cursor = str((answer.get("cursor") if isinstance(answer, dict) else "") or "")
            if cursor in followed:
                break
            followed.add(cursor)
            try:
                answer = await _by(until, self.client.search(dict(body, cursor=cursor)))
            except NiError as exc:
                log.info("ni: page %d of the search not read (%s)", len(followed), exc)
                break
            new = [h for h in _hits(answer)[0] if h["entity_id"] not in seen]
            if not new:
                break
            seen |= {h["entity_id"] for h in new}
            hits += new
        return hits[:READ_PROBLEMS], total

    async def _bodies(self, read: Any, hits: List[Dict[str, Any]], entity_type: str, until: float, size: int) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """(the bodies, the hits they are of). The first part is waited for as long as the client waits; the others together, in the time
        left, and one that does not come leaves the rest standing."""
        def refs(some: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            return [{k: v for k, v in (("entity_id", h["entity_id"]), ("entity_type", h.get("entity_type") or entity_type), ("time", h.get("time"))) if v is not None}
                    for h in some]
        if not hits:
            return [], []
        got = hits[:size]
        entities = _entities(await read(refs(got)))
        if not entities or all(set(e) <= _BARE_KEYS for e in entities):
            return entities, got                           # no bodies this way: not asked four times more
        parts = [hits[at:at + size] for at in range(size, len(hits), size)]
        for part, one in zip(parts, await asyncio.gather(*(_by(until, read(refs(p))) for p in parts), return_exceptions=True)):
            if isinstance(one, NiError):
                log.info("ni: %d bodies not read (%s)", len(part), one)
            elif isinstance(one, BaseException):
                raise one
            else:
                entities, got = entities + _entities(one), got + part
        return entities, got

    async def _flow_hits(self, body: Dict[str, Any], one: str, others: Tuple[str, ...], aside: Tuple[str, ...], guessed: bool,
                         ports: List[str], notes: List[str]) -> Tuple[List[Dict[str, Any]], int]:
        """The flows asked for, without the ones to leave out. What the appliance would not filter by goes to the notes."""
        try:
            hits, total = _hits(await self.client.search(body))
        except NiError as exc:
            if exc.status != 400 or not others or _IP.fullmatch(one) or _retention_days(exc):
                raise
            log.info("ni: flow filter refused (%s) -- read without the other end", exc)
            hits, total = await self._all_of(body, one, notes, f"{'·'.join(others)} (으)로 거르지 못했습니다(장비가 그 조건을 받지 않음) — {one} 의 모든 통신")
            others = ()
        else:
            if not total and guessed:
                # "ks-mgmt-cl01 의 web-01 통신": the word was no VM, and "0건" would hide web-01's flows.
                hits, total = await self._all_of(body, one, notes, f"{one} 와 {'·'.join(others)} 사이로 읽은 것은 0건 — 거르지 않은 {one} 의 모든 통신")
                others = ()
        if aside:
            said = "·".join(aside)
            try:
                gone, gone_total = _hits(await self.client.search(dict(body, filter=_left_out_filter(one, others, aside))))
            except NiError as exc:
                log.info("ni: flows to leave out not read (%s)", exc)
                notes.insert(0, f"{said} 을(를) 빼지 못했습니다 — 아래에 섞여 있을 수 있습니다")
            else:
                ids = {h["entity_id"] for h in gone}
                hits = [h for h in hits if h["entity_id"] not in ids]
                total = max(len(hits), total - gone_total)
                counted = str(gone_total)
                if ports and gone_total:
                    # Of the port asked for, as many as were taken out of what is shown.
                    try:
                        counted = str(_hits(await self.client.search(dict(body, filter=_left_out_filter(one, others, aside, tuple(ports)))))[1])
                    except NiError as exc:
                        log.info("ni: flows left out not counted by port (%s)", exc)
                        counted = f"모든 포트에서 {gone_total}"
                notes.append(f"{said} 제외 — 뺀 것 {counted}건")
                if gone_total > len(gone):
                    notes.insert(0, f"{said} 와의 통신 {gone_total}건 중 {len(gone)}건만 확인해 뺐습니다 — 아래에 섞여 있을 수 있습니다")
        return hits, total

    async def _all_of(self, body: Dict[str, Any], one: str, notes: List[str], why: str) -> Tuple[List[Dict[str, Any]], int]:
        body["filter"] = _flow_filter(one)
        found = _hits(await self.client.search(body))
        notes[:] = [why] + [n for n in notes if not n.startswith(f"{one} ↔ ")]
        return found

    async def _rank(self, text: str, one: str, flow: FlowAsked, ports: List[str], time_range: Dict[str, int], period: str,
                    notes: List[str]) -> Dict[str, Any]:
        """The VMs with the most traffic, or the ones `one` talked with the most."""
        out = {"reply": "", "kind": "flow", "source": "ni", "used": {"path": "/api/ni/search/groupby", "entity_type": "Flow", "filter": "", "period": period},
               "next": next_questions("flow", False)}
        why = flowrank.not_read(text, bool(one))
        if why:
            return dict(out, reply=f"{why} 이 서버가 읽지 못합니다 — 통신이 없다는 뜻이 아닙니다. {flowrank.READS}", used={})
        # The end grouped by is the other one: web-01's peers are the destinations of its flows and the sources of the flows to it.
        filters = (_flow_end("destination", one), _flow_end("source", one)) if one else ("", "")
        sides: List[Any] = []
        refused: "NiError | None" = None
        port = ports[0] if len(ports) == 1 else ""         # one value: the documented form
        # "port = 443" as in the SDK's example of this search. A port the appliance does not take is given up last, and said.
        ways = [(g, p) for p in ([port, ""] if port else [""]) for g in flowrank.GROUPS]
        kept = Kept(time_range)
        while ways:
            groups, on_port = ways[0]
            with_port = [" and ".join(x for x in (f, f"port = {on_port}" if on_port else "") if x) for f in filters]
            try:
                sides = [await self._rank_side(flowrank.body(g, f, time_range)) for g, f in zip(groups, with_port)]
                refused = None
                break
            except NiError as exc:
                if _retention_days(exc):
                    try:
                        kept.later(exc)
                    except NotKept as none:
                        return self._not_kept(none, "flow", period)
                    except NiError as other:
                        refused = other
                        break
                    continue
                refused = exc
                if exc.status not in (400, 404):
                    break
                ways.pop(0)
        if refused is not None and refused.status not in (400, 404):
            return self._failed(refused)
        if refused is not None or any(side is None for side in sides):
            reason = f"장비의 답: {refused.detail[:160]}" if refused is not None else "돌아온 답에서 통신량을 읽을 수 없음"
            return dict(out, error="ni_flow_rank", reply=f"통신량 순위를 읽지 못했습니다({reason}) — 통신이 없다는 뜻이 아닙니다. {flowrank.READS}")
        aside = [n for n in flow.aside if not _IP.fullmatch(n)]
        by_ip = [n for n in flow.aside if n not in aside]
        rows = flowrank.merged(*sides)
        wanted = flowrank.how_many(text, self.config.max_rows)
        # Names are asked for as far down the list as it is shown: with the ones left out taken from it, that can be further than the first page.
        top: List[Dict[str, Any]] = []
        gone = at = nameless = 0
        while at < len(rows) and len(top) < wanted:
            page, at = rows[at:at + 100], at + 100
            names = await self._vm_names([r["id"] for r in page])
            for r in page:
                r["vm"] = names.get(r["id"], r["vm"])
                nameless += bool(_ID_ONLY.fullmatch(r["vm"]))
                if any(_names_match(n, r["vm"]) for n in aside):
                    gone += 1
                elif len(top) < wanted:
                    top.append(r)
        flowrank.tell_apart(top)
        cut = max((side.read for side in sides if side.cut), default=0)
        unread = len(set().union(*(side.unread for side in sides)))
        count = len(rows) - gone
        head = f"Operations for Networks {one + ' 와 통신한 ' if one else ''}VM 통신량 {'목록' if cut or unread else '순위'} — {period}"
        unused = flowrank.not_used(text) + ([f"포트 {'·'.join(ports)}"] if ports and not on_port else [])
        notes = ([f"{'·'.join(unused)} 조건은 쓰지 않았습니다"] if unused else []) + list(flow.notes) + notes + ([f"포트 {port} 만"] if on_port else []) + ([f"{'·'.join(aside)} 제외 — 뺀 것 {gone}대"] if aside else [])
        if by_ip:
            notes.insert(0, f"{'·'.join(by_ip)} 을(를) 빼지 못했습니다 — 순위에서는 VM 이름으로만 뺍니다")
        if aside and nameless:
            notes.insert(0, f"이름을 읽지 못한 VM {nameless}대가 있어 {'·'.join(aside)} 이(가) 남아 있을 수 있습니다")
        if flow.others:
            notes.insert(0, f"{'·'.join(flow.others)} 은(는) 쓰지 않았습니다")
        if cut:
            notes.insert(0, f"순위가 확정이 아닙니다 — 방향별 상위 {cut}개만 읽어 빠진 VM 이 있을 수 있음")
        if unread:
            notes.insert(0, f"순위가 확정이 아닙니다 — VM {unread}대는 통신량 값을 읽지 못함")
        if kept.note:
            notes.insert(0, kept.note)
        head += f" ({', '.join(notes)})" if notes else ""
        if not top:
            reply = head + "\n\n" + ("뺀 것 말고는 순위에 남는 VM 이 없습니다." if rows else
                                     "순위를 낼 VM 통신 기록을 받지 못했습니다 — 통신이 없었다는 뜻은 아닙니다(flow 를 수집하지 않는 구간이면 보이지 않습니다).")
            return dict(out, reply=reply, count=0, shown=0)
        for n, r in enumerate(top, 1):
            r["rank"] = n
        tail = [f"통신량은 flow 의 바이트 합(양방향)입니다. {'읽은' if cut or unread else '순위에 든'} VM {count}대 중 {len(top)}대."]
        if cut:
            tail.append(f"\"{cut}개 밖\" 은 0 이 아니라 읽은 것보다 적다는 뜻입니다." if len({s.read for s in sides if s.cut}) == 1 else "\"… 밖\" 은 0 이 아니라 읽은 것보다 적다는 뜻입니다.")
        if any(r.get("same") for r in top):
            tail.append("이름이 같은 VM 은 id 를 붙여 나누었습니다.")
        if any(side.by_name_twice for side in sides):
            tail.append("장비가 id 없이 이름만 준 VM 은 같은 이름끼리 합쳤습니다.")
        if any(_ID_ONLY.fullmatch(r["vm"]) for r in top):
            tail.append("이름 대신 id 로 온 VM 은 그대로 적었습니다.")
        out["count"] = count
        out["reply"], out["shown"] = self._fit(head, top, COLS["rank"][1:] if cut or unread else COLS["rank"], tail, "대", out)
        return out

    async def _rank_side(self, body: Dict[str, Any]) -> "flowrank.Side | None":
        """One direction, page after page by its cursor (SearchGroupByRequest.cursor, as the SDK's examples page a search)."""
        side = flowrank.Side()
        while True:
            try:
                answer = await self.client.group_by(body)
            except NiError:
                if not side.read:
                    raise
                side.cut = True                            # what was read stands, and is said to be a part
                return side
            if not side.add(answer):
                return None if not side.read else side
            if not side.more or side.pages >= flowrank.PAGES:
                side.cut = side.cut or bool(side.more)
                return side
            body = dict(body, cursor=side.more)

    async def _object_names(self, wanted: List[Dict[str, Any]], until: float) -> Tuple[Dict[str, str], str]:
        """(names by id, what to say when it did not give them). At the time of the event first, then as of now for the rest. One request
        takes up to 1,000 (the SDK's get_names)."""
        known: Dict[str, str] = {}
        why = ""
        for now in (False, True):
            ask = [{"entity_id": w["entity_id"]} if now else w for w in wanted if w["entity_id"] not in known][:1000]
            if not ask or now and not any("time" in w for w in wanted):
                break
            try:
                answer = _name_map(await _by(until, self.client.names(ask)))
                known.update({i: shorten.object_name(n) for i, n in answer.items() if not _ID_ONLY.fullmatch(n)})
                why = ""
            except NiError as exc:
                log.info("ni: entities/names refused (%s) -- ids stay", exc)
                why = ("대상 이름을 묻는 호출을 장비가 받지 않았습니다" if exc.status else "대상 이름을 묻는 호출의 답을 읽지 못했습니다"
                       if "not JSON" in exc.detail else "대상 이름을 묻는 호출에 장비가 답하지 않았습니다") + f"({str(exc.detail)[:120]})."
                if exc.status not in (400, 404):
                    break
        log.info("ni: names for %d of %d objects", len(known), len(wanted))
        return known, why

    async def _vm_names(self, said: List[str]) -> Dict[str, str]:
        """Names for the groups that came as ids; a refusal leaves the ids."""
        ids = list(dict.fromkeys(w for w in said if _ID_ONLY.fullmatch(w)))[:100]
        if not ids:
            return {}
        try:
            return _name_map(await self.client.names([{"entity_id": i} for i in ids]))
        except NiError as exc:
            log.info("ni: entities/names refused (%s) -- ids stay", exc)
            return {}

    async def _read_one(self, entity_type: str, hit: Dict[str, Any]) -> Any:
        """One entity, at the time the search saw it. The read takes `time` (epoch seconds, VCF Operations for Networks 9.0
        API "Get Problem Event"); without it 17 of 30 warnings answered 404 on 159 (12-02, ids 12475:80203:…), so the
        hit's own time is sent, and a 404 at that time is tried once more without it."""
        path = ONE_PATH[entity_type].format(hit["entity_id"])
        # Problem events only: that is what 159 showed needing it; a flow or VM read with `time` is not confirmed on a real
        # appliance, and a 400 there would drop rows that read fine today (#895 review P3).
        when = int(_epoch(hit.get("time"))) if hit.get("time") and entity_type == "ProblemEvent" else 0
        if not when:
            return await self.client.get(path)
        try:
            return await self.client.get(path, params={"time": when})
        except NiError as exc:
            if exc.status != 404:
                raise
            return await self.client.get(path)

    def _fit(self, head: str, rows: List[Dict[str, Any]], cols, tail: List[str], unit: str,
             envelope: Dict[str, Any]) -> Tuple[str, int]:
        """The largest table that fits the response cap with its notes kept: a cut table must still say it was cut
        (P1-3). The rows are not repeated as JSON beside the table -- the cap is for the whole answer."""
        # The cap is for the whole answer on the wire, measured as such: quotes and backslashes in a name grow in JSON
        # (#881 round 3 R3-4).
        cap = self.config.max_response_chars
        n = min(len(rows), self.config.max_rows, self.config.max_rows if cols[0][0] in ("rank", "vm") else shorten.LIST_ROWS)
        events = [r.get("count", 1) for r in rows]
        while n > 0:
            notes = list(tail)
            if len(rows) > n:
                notes.append(f"…{sum(events)}{unit} 중 {sum(events[:n])}{unit}만 표에 보였습니다.")
            text = head + "\n\n" + _table(rows[:n], cols) + ("\n\n" + "\n".join(notes) if notes else "")
            wire = len(json.dumps(dict(envelope, reply=text, shown=sum(events[:n])), ensure_ascii=False, indent=2))
            if wire <= cap or n == 1:
                return text, sum(events[:n])             # the problems shown, not the rows: alike ones are one
            n -= 1
        return head, 0

    def _not_kept(self, none: NotKept, kind: str, period: str) -> Dict[str, Any]:
        why, first = none.args
        return {"error": "ni_retention", "kind": kind, "source": "ni", "used": {},
                "reply": f"{why} {period} 은(는) 읽을 수 없습니다 — 그때 {'통신' if kind == 'flow' else '문제'}이(가) 없었다는 뜻이 아닙니다. {first} 부터는 물을 수 있습니다.".replace("통신이(가)", "통신이").replace("문제이(가)", "문제가")}

    def _failed(self, e: NiError) -> Dict[str, Any]:
        if e.kind == "login":
            why = ("Operations for Networks 에 로그인하지 못했습니다 (계정·암호·도메인 확인 — NI_USER/NI_PASSWORD/NI_DOMAIN_TYPE)"
                   if e.status in (401, 403) else f"Operations for Networks 에 닿지 못했습니다 ({e.detail})")
        elif e.status in (401, 403):
            why = f"이 계정으로는 읽을 권한이 없습니다 (HTTP {e.status}) — 인증 방식이 다르면 NI_AUTH_SCHEME 확인"
        else:
            why = f"Operations for Networks 조회 실패 ({e.detail})"
        log.warning("ni failed: %s", e)
        return {"error": "ni_" + e.kind, "reply": why + ". 답을 지어내지 않고 여기서 멈춥니다.", "source": "ni", "used": {}}

    async def server_info(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"host": self.config.host, "auth_scheme": self.config.auth_scheme}
        try:
            await self.client.login()
            out["signed_in"] = True
            for label, body in (("VirtualMachine_count", {"entity_type": "VirtualMachine", "size": 1}),
                                ("ProblemEvent_count", {"entity_type": "ProblemEvent", "size": 1}),
                                # The filter value the problem question uses: 0 here with problems above means the value
                                # or field differs on this appliance (P2).
                                ("ProblemEvent_open_count", {"entity_type": "ProblemEvent", "size": 1, "filter": OPEN_FILTER})):
                r = await self.client.search(body)
                out[label] = r.get("total_count") if isinstance(r, dict) else None
        except NiError as e:
            out["error"] = str(e)
        return out
