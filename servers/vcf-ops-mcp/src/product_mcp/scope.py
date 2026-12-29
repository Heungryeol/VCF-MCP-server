"""순위 질문의 범위: "ks-mgmt-cl01 에서 작동중인 VM 중 … top 5" (2026-10-21 관리자 요청, B 리뷰 필요).

왜 따로 두나: 159 bvx-merged 에서 이 질문이 "VM CPU 사용률 현재(current) 상위 5개 -- 대상 VM 66개(전체 78개 중
…)" 로 나갔다. 클러스터 이름과 "작동중인" 을 버리고 Operations 의 VM 전부로 순위를 매긴 것이다 -- 클러스터가
하나뿐인 랩에서는 숫자가 우연히 맞아도, 클러스터가 여럿이면 다른 클러스터의 VM 이 답에 섞인다. 조용히 틀린
표다(CLAUDE.md 1번).

- 범위: 문장에 이름처럼 생긴 낱말이 있고 그것이 클러스터·호스트 이름이면 그 안의 객체만. Operations 관계에서
  VM 은 호스트의 자식이고 호스트는 클러스터의 자식이다(capacity._vms_of 와 같은 길, 관계 조회는
  ToolService._relationship 하나). 없어진 객체(NOT_EXISTING)는 세지 않는다.
- 이름 뒤에 "에서/의/안/내/소속" 이 붙었는데(범위를 말한 것) 클러스터·호스트에서 못 찾으면 전체 순위로
  바꾸지 않고 그렇다고 답한다. 조사 없이 지나가는 이름(NSX-T 같은 낱말)은 범위로 보지 않는다.
- 켜진 VM: "작동중/켜진/running" 이면 summary|runtime|powerState 가 "Powered On" 인 VM 만(HA 질문의 슬롯
  계산과 같은 속성). 전원 상태를 하나도 못 읽으면 조건을 적용하지 못했다고 첫 줄에 적는다.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, Optional, Tuple

from .objname import first_label

# 이름 안에는 한글이 없다. \w 를 쓰면 "ks-mgmt-cl01은" 이 한 낱말로 읽혀 범위가 조용히 빠졌다(QA #41 MED5) --
# 경계도 영문·숫자·_.- 로만 본다(한글 조사가 바로 붙어도 이름은 이름).
_C = r"A-Za-z0-9_.\-"
_NAME = rf"[A-Za-z0-9][{_C}]*[A-Za-z0-9]"
# 영어 datastore 는 띄어 쓸 때만 종류 낱말이다 -- "vsanDatastore"(vSAN 기본 데이터스토어 이름)가 vsan + Datastore 로
# 갈려 종류가 VM 으로 바뀌었다(독립 QA 10-25).
_KIND_WORD = r"(?:\s*(?:클러스터|호스트|데이터\s*스토어|cluster|host|esxi)|\s+datastore)?"
# 범위를 말하는 조사. "ks-mgmt-cl01 에서", "ks-mgmt-cl01 클러스터의", "esx08 호스트 안의", "esx08에 올라가 있는",
# "in ks-mgmt-cl01".
_SCOPED = re.compile(rf"(?<![{_C}])({_NAME}){_KIND_WORD}\s*(?:에서|의|안|내|에|소속|위)"
                     rf"|(?<![a-z])(?:in|on|within)\s+({_NAME})(?![{_C}])", re.I)
_LOOSE = re.compile(rf"(?<![{_C}])({_NAME})(?![{_C}])")
# 이름 뒤의 종류 낱말(조사 없이): "ks-mgmt-cl01 클러스터 VM …", "esx08호스트 VM …" (QA #41 MED6).
_NAME_KIND = re.compile(rf"(?<![{_C}])({_NAME})(?:\s*(?:클러스터|호스트|데이터\s*스토어|cluster|host)|\s+datastore)(?:의|에서|에|안|내)?",
                        re.I)
# "ks-mgmt-cl01 제외하고/빼고/말고", "except ks-mgmt-cl01" -- 범위의 반대다. 그 안으로 좁히면 거꾸로 답한다(QA #41 MED4).
# 뺄 것은 이름 하나가 아니라 이름의 나열이다("esx08, esx09 빼고", "esx08 과 esx09 제외하고", "esx08·esx09", "esx08이랑 esx09
# 말고", "esx08 esx09 빼고"). 제외 낱말 바로 앞 이름 하나만 잡던 때 앞 이름이 문장에 남아 업타임 표의 범위·대상으로 읽혔다 --
# 빼라고 한 esx08 한 대만의 표(#1131 QA P2-1). 나열의 항목은 이름 모양(영문 + 숫자·점·하이픈)만: "VM esx08 빼고" 의 VM 은 항목이
# 아니다. 종류 낱말("esx08 호스트, esx09 호스트 빼고")은 뚜렷한 이음(쉼표·가운뎃점·과/와/이랑/랑/하고/및/and) 앞에서만 받는다 --
# 띄어쓰기만으로 이으면 "ks-mgmt-cl01 호스트 esx08 말고" 의 범위까지 뺀 것으로 읽힌다.
# What is excluded is a list of names, not the one name right before the word: the earlier names stayed in the
# sentence and were read as the uptime table's scope or target -- a table of the very host to leave out (#1131 QA
# P2-1). Items are name-shaped only ("VM" in "VM esx08 빼고" is none). A kind word inside the list is taken only
# before an explicit join; with bare spaces "ks-mgmt-cl01 호스트 esx08 말고" would drop its scope too.
_ITEM = rf"(?=[{_C}]*[A-Za-z])(?=[A-Za-z]*[\d._\-]){_NAME}"
_KIND_ONE = r"(?:\s*(?:클러스터|호스트|데이터\s*스토어|cluster|host|esxi)|\s+datastore)"
_JOIN = r"(?:\s*[,·ㆍ/]\s*|\s*(?:이랑|랑|하고|과|와|및)\s*|\s+(?:and|&)\s+)"
# An item may carry an object particle ("esx08을, esx09를 빼고"); 은/는 only before an explicit join -- before a bare space
# it is a topic ("ks-mgmt-cl01은 esx08 말고" = within the cluster).
_LIST = (rf"{_ITEM}(?:{_KIND_ONE}?(?:\s*(?:은|는|을|를|도))?{_JOIN}{_ITEM}"
         rf"|(?:\s*(?:을|를|도))?\s+{_ITEM})*")
# "말고" 는 "말고도"(그것도 함께) 안에서도 맞는다 -- main 그대로 둔다(#1131 QA 10회차 관리자 결정 1). 9회차에 `말고(?!도)` 로 바꾸자 순위
# 경로가 "esx08 말고도 메모리 사용률 높은 VM" 을 main 의 거절 대신 esx08 만의 범위로 읽었다(R10-1). "말고도" 를 제대로 읽는 꼴(뒤에 이름이
# 있으면 합집합, 없으면 거절)은 순위·업타임·추이 세 경로에 함께 거는 후속이다(업타임 표는 이제 제외를 읽지 않는다 -- 12회차 R12-1).
# "말고" also matches inside "말고도" (as well as), as on main (#1131 QA r10 decision 1): r9's `말고(?!도)` let the
# ranking route read "esx08 말고도 … VM" as a scope of esx08 alone instead of main's refusal (R10-1). Reading
# "말고도" properly (a union with a following name, else a refusal) is a follow-up for all three routes at once.
_EXCLUDE = re.compile(rf"(?<![{_C}])({_LIST}){_KIND_WORD}\s*(?:을|를|은|는|만)?\s*(?:제외|빼고|뺀|말고|외에|외의|빼면)"
                      rf"|(?<![a-z])(?:except|excluding|other than|besides)\s+({_LIST})", re.I)
_ONE = re.compile(rf"(?<![{_C}]){_NAME}(?![{_C}])")
_JOINED = re.compile(r"[,·ㆍ/&]|이랑|랑|하고|과|와|및|(?<![a-z])and(?![a-z])", re.I)   # an explicit join, not bare spaces
# 이름이 아닌 낱말: 순위·단위·기간·크기·제품 이름. "24h의 VM", "16GB의 VM" 이 "'24h' 0 match" 로 거절됐다(QA #41 MED4).
_NOT_NAME = re.compile(r"^(?:top|bottom|상위|하위)?\d*$|^(?:top|bottom)\d+$|^p\d+$|^vm\d*$|^vms$|^cpu$|^esxi$"
                       r"|^nsx(?:-t)?$|^vsan$|^vcf\d*$|^\d+(?:\.\d+)*$|^\d[\d\-]*$"
                       r"|^\d+(?:\.\d+)?(?:h|hr|hrs|hour|hours|d|day|days|w|wk|week|weeks|m|mo|min|mins|month|months|y|yr|year|years)$"
                       r"|^\d+(?:\.\d+)?(?:kb|mb|gb|tb|pb|kib|mib|gib|tib|mhz|ghz|ms|us|ns|kbps|mbps|gbps|iops|vcpu|cpu|core|cores)$"
                       # GPU 모델(A100·H100·L40S·L4·T4), 버전(8.0U3), 분기(Q3): "A100 의 GPU 사용률 상위 호스트" 가
                       # "'A100' 이름의 클러스터·호스트 0개" 로 거절됐다(A 리뷰 #41).
                       r"|^[ahlbt]\d{2,3}s?$|^[lt]4$|^\d+(?:\.\d+)+(?:u\d+[a-z]?)?$|^q[1-4]$",
                       re.I)
POWERED_ON = re.compile(r"작동\s*중|동작\s*중|가동\s*중|구동\s*중|실행\s*중|켜진|켜져|켜 진|전원\s*(?:이\s*)?(?:켜|on)"
                        r"|powered[\s_-]*on|(?<![a-z])running(?![a-z])", re.I)
_POWER_KEY = "summary|runtime|powerState"


# 클러스터·호스트 이름 모양: 하이픈·점이 든 5자 이상(ks-dev-cl99, esx08.lab) 또는 영문 2자 이상 + 숫자 2자리 이상(esx08).
_HOSTLIKE = re.compile(r"^(?=.{5,})[A-Za-z][A-Za-z0-9]*(?:[-.][A-Za-z0-9]+)+$|^[A-Za-z]{2,}\d{2,}$")


def _named(text: str) -> bool:
    return bool(re.search(r"[A-Za-z]", text)) and bool(re.search(r"[\d.\-_]", text)) and not _NOT_NAME.match(text)


def candidates(request: str) -> Tuple[list, list]:
    """(조사가 붙은 이름, 그 밖의 이름처럼 생긴 낱말)."""
    strong = [m.group(1) or m.group(2) for m in _SCOPED.finditer(request)]
    strong = [t for t in strong if t and _named(t)]
    loose = [t for t in _LOOSE.findall(request) if _named(t) and t not in strong]
    return strong, loose


# "빼지 말고", "제외 없이", "제외 안 하고", "without excluding": 빼지 말라는 말이다. "제외" 만 보고 반대로 읽었다(#1202 QA) -- 제외를 읽는 자리마다 이
# 대목을 먼저 지운다. / Words that forbid leaving out: read by "제외" alone they meant the opposite. Every reader of an exclusion drops them first.
# "제외하지 마세요" 도 빼지 말라는 말이다: "마" 로만 끝난 것만 받아, 빼라고 읽고 "적용하지 않음" 을 붙이거나 거절했다(#1195 O-71). / With "마" alone taken, "마세요" was read as an exclusion.
_DONT = r"마(?:세요|십시오|시오|라|요)?(?![가-힣])"
_KEPT_IN = re.compile(rf"(?:제외|배제)\s*(?:(?:시키|하)?\s*지\s*(?:는|도|를)?\s*(?:말(?:고|아)?|않(?:고|은|는)?|{_DONT})|(?:하는\s*것\s*)?(?:도|는)?\s*없(?:이|는|음)"
                      r"|안\s*(?:하고|한|해서|해도|하는|하)|말고|금지)"
                      rf"|빼\s*(?:먹|놓|버리|두)?\s*지\s*(?:는|도)?\s*(?:말(?:고|아)?|않(?:고|은|는)?|{_DONT})"
                      r"|(?<![가-힣])안\s*(?:빼(?:고|서)|뺀|제외\s*(?:하고|한|해서))"
                      r"|(?<![a-z])(?:without|not|never|don'?t|do\s+not)\s+(?:exclud(?:e|ing)|leav(?:e|ing)\s+out)(?![a-z])", re.I)


def without_kept_in(request: str) -> str:
    """빼지 말라는 대목을 지운 문장. / The sentence without the words that forbid an exclusion."""
    return _KEPT_IN.sub(" ", request or "")


_POLITE = re.compile(rf"(?:(?:제외|배제)\s*(?:시키|하)?|빼)\s*지\s*(?:는|도)?\s*마(?:세요|십시오|시오|라|요)(?![가-힣])")


def kept_in(request: str, polite: bool = False) -> set:
    """빼지 말라고 한 이름들(소문자): 그것만 묻는 말이 아니다. `polite`: "마세요·마십시오" 로 끝난 것만. / The names not to be left out, lower-cased: not a word for them alone."""
    text, names = _OR.sub(", ", request or ""), set()
    for m in (_POLITE if polite else _KEPT_IN).finditer(text):
        # 뚜렷한 이음으로 이은 나열은 전부: 마지막만 읽어 "esx08이랑 esx09 제외하지 마세요 알림" 이 그 둘만이었다. / A list with explicit joins whole: with its last name alone read, only those two were answered.
        said = re.search(rf"(?<![{_C}]){_ITEM}(?:{_KIND_ONE}?(?:\s*(?:은|는|을|를|도))?{_JOIN}{_ITEM})*{_KIND_WORD}\s*(?:은|는|을|를|도)?\s*$", text[max(0, m.start() - 300):m.start()], re.I)
        names |= {t.group(0).lower() for t in _ONE.finditer(said.group(0)) if _named(t.group(0))} if said else set()
    return names


def _excluded_lists(request: str) -> list:
    """[(뺀 이름들, 띄어쓰기만으로 이었는가)] -- 제외 구절마다. / Per exclusion phrase: (its names, joined by bare spaces)."""
    out = []
    for m in _EXCLUDE.finditer(without_kept_in(request)):
        text = m.group(1) or m.group(2) or ""
        items = [t for t in _ONE.finditer(text) if _named(t.group(0))]
        spaced = any(not _JOINED.search(text[a.end():b.start()]) for a, b in zip(items, items[1:]))
        if items:
            out.append(([t.group(0) for t in items], spaced))
    return out


# "esx08이나 esx09 빼고", "esx08, esx09 빼줘 알림": 이음과 어미만 다른 같은 말이다(#1195). 알림만 쓰는 listed_out 에서만 고쳐 읽는다 -- _EXCLUDE 는 순위·추이도 쓴다.
# The same list with another join or ending. Read so in listed_out alone, which only alerts use: rankings and trends share _EXCLUDE.
_OR = re.compile(rf"(?<=[A-Za-z0-9])(?:\s*이?나|\s+(?:또는|혹은|or))\s+(?={_ITEM})", re.I)
_TAKE_OUT = re.compile(r"(?:빼|제외\s*해)\s*(?:줘요?|주세요|주라)(?![가-힣])")
# "esx08 말고 esx09 알림" 은 esx09 만 묻는다. "esx08 빼고 esx09 알림" 도 같다(12-28); 뒤 이름이 "ks-mgmt-cl01에서" 처럼 범위면 out_of_scope 의 것이다. 뒤 이름에 "도·까지" 가 붙으면 둘 다를 묻는 말일 수 있어 두고 본다.
# "esx09 instead of esx08", said with "빼고" and "제외하고" too; a scope behind it ("ks-mgmt-cl01에서") is out_of_scope's. "도·까지" on the second name may ask for both, and is left.
_INSTEAD = re.compile(rf"(?<![{_C}])(?P<out>{_ITEM}(?:(?:{_JOIN}|\s*이?나\s+|\s+(?:또는|혹은|or)\s+){_ITEM})*)\s*(?:(?:은|는)?\s*말고|(?:은|는|을|를)?\s*(?:빼고|제외하고)(?=\s+{_ITEM}(?:만|의|이?랑|과|와|,)?\s))\s+(?=(?P<kept>{_ITEM})(?![{_C}])(?!\s*(?:에서|에|의)?\s*(?:도|까지)(?![가-힣])))", re.I)


def instead(request: str, names: list) -> Tuple[str, set]:
    """("esx08 말고" 를 뗀 문장, 뗀 이름들(소문자)), 그런 꼴이 아니면 (문장, 빈 집합). / (The sentence without "esx08 말고", the names taken off in lower case), or it as it was and none."""
    found = list(_INSTEAD.finditer(request or ""))
    if len(found) != 1 or len(re.findall(r"말고|빼고|빼줘|빼면|뺀|제외|(?<![가-힣])이?외(?:에|의)?(?![가-힣])|아니라|아닌|없이", request)) != 1 or re.search(r"(?:알림|알람|경보)\s*도(?![가-힣])", request):
        return request, set()
    m, said = found[0], {n.lower() for n in names}
    out = {t.group(0).lower() for t in _ONE.finditer(m["out"]) if not _JOINED.fullmatch(t.group(0)) and t.group(0).lower() != "or"}
    before = _ONE.search(request[:m.start()].rstrip().rpartition(" ")[2])
    if before and _named(before.group(0)) and before.group(0).lower() in said and request[:m.start()].rstrip().endswith(before.group(0)):
        return request, set()                               # "esx08 esx09 말고 esx10": 띄어 쓴 앞 이름도 빼라는 것인지 범위인지 모른다 / the name before it may be left out too, or be the scope
    if not out <= said or m["kept"].lower() not in said - out or not all(_named(n) for n in out | {m["kept"]}):
        return request, set()                               # "24h 말고 7d"
    return request[:m.start()] + request[m.end():], out


_INSIDE = r"\s*(?:에서|안에서|내에서|중에서|중에|중)(?![가-힣])"


def out_of_scope(request: str, names: list) -> Tuple[str, list]:
    """("esx08 빼고" 를 뗀 문장, 뺀 이름들) -- "ks-mgmt-cl01에서 esx08 빼고 알림" 처럼 남는 이름이 모두 범위("에서·중")일 때만, 아니면 (문장, 빈 목록). 범위는 버리고 뺄 esx08 의
    알림만 답했다(#1195 T-20).
    (The sentence without the exclusion, the names left out), only when every other name is said as the scope; the alerts of the very host to leave out were given."""
    text = request or ""
    found = list(_EXCLUDE.finditer(without_kept_in(text)))
    out = listed_out(text, names)
    kept = [n for n in names if n.lower() not in out]
    if (len(found) != 1 or not out or not kept or without_kept_in(text) != text or text[found[0].end():].startswith("도")
            or not all(re.search(rf"(?<![{_C}]){re.escape(n)}{_KIND_WORD}{_INSIDE}", text, re.I) for n in kept)):
        return text, []
    m = found[0]
    rest = f"{text[:m.start()]} {text[m.end():]}"
    return (rest, [n for n in names if n.lower() in out]) if not any(re.search(rf"(?<![{_C}]){re.escape(n)}(?![{_C}])", rest, re.I) for n in out) else (text, [])


def listed_out(request: str, names: list) -> set:
    """`names` 가운데 뚜렷한 이음(쉼표·과/와/이랑 …)만으로 이은 나열로 뺀 이름(소문자). 이름 하나도 나열이다. 나열에 이름 아닌 것이 섞였거나("esx08 24h 말고") 띄어쓰기로만
    이었거나("esx08 vmnic0 제외" -- 앞이 범위일 수 있다) "외에 2대" 면 넣지 않는다. "외에도·말고도" 는 말한 이름이 그것뿐일 때만: "esx08 외에도 esx09" 는 둘 다를 묻는다.
    Those of `names`, lower-cased, left out as a list with explicit joins; one name is a list. Not taken: a list holding what is no name, one joined by bare spaces (the
    first may be the scope), and "외에 2대" (and two more). "외에도" (besides) only when no other name is said: "esx08 외에도 esx09" asks for both."""
    text, out = _TAKE_OUT.sub("빼고", _OR.sub(", ", without_kept_in(request))), set()
    for m in _EXCLUDE.finditer(text):
        said = m.group(1) or m.group(2) or ""
        items = [t for t in _ONE.finditer(said) if not _JOINED.fullmatch(t.group(0))]          # "and" is a word here, not a name
        if not items or not all(_named(t.group(0)) for t in items) or any(not _JOINED.search(said[x.end():y.start()]) for x, y in zip(items, items[1:])):
            continue
        these, tail = {t.group(0).lower() for t in items}, text[m.end():]
        if re.match(r"\s*(?:\d+|한|두|세|네|몇|여러)\s*(?:대|개|곳)", tail) or (tail.startswith("도") and not {n.lower() for n in names} <= these):
            continue
        out |= these
    return out


def excluded(request: str) -> list:
    """"X 제외하고/빼고/말고" 로 뺀 이름들(나열이면 전부). / Every name an exclusion phrase takes out."""
    return [t for names, _spaced in _excluded_lists(request) for t in names]


# 읽지 못한 제외(#1131 QA 2회차 P2-A). _EXCLUDE 는 받는 꼴의 닫힌 목록이라 그 밖의 제외("esx08도 빼고", "esx08 없이", "esx08 이외",
# "esx08 아닌", "esx08 은 빼줘", "without esx08", "esx08 excluded")에서는 이름이 문장에 남고, 범위 판정이 그 이름으로 좁혀 빼라는 것만
# 냈다. 꼴을 하나씩 덧대지 않고 뒤집는다: 읽은 제외 구절을 지운 문장에 이름에 붙은 제외·부정 표지가 남아 있으면 좁히지 않고 거절한다
# -- 좁히기는 그런 표지가 없는 문장에서만. "재부팅 없이"·"작동중이 아닌"·"외부·예외" 는 이름에 붙지 않아 표지가 아니고, "아니면"(또는)·
# "아니야/아닌가/아닌지"(묻는 꼬리)도 표지가 아니다. 종류 낱말을 뺀 것("VM 말고 호스트 업타임")은 이름이 아니라 종류를 고른 말이라 표지에서 지운다. 영어 표지는 이름 글자(영문·숫자·_.-)
# 경계에서만이라 이름 안의 낱말("ks-without01")은 표지가 아니다.
# An exclusion _EXCLUDE does not read (#1131 QA r2 P2-A): its closed list of forms left the name in the sentence, and
# the scope rules narrowed to the very name to leave out. Inverted rather than patched: when the sentence without the
# read exclusion phrases still holds an exclusion/negation marker attached to a name, nothing is narrowed and the
# question is refused. "재부팅 없이", "작동중이 아닌" and "외부" are attached to no name; "아니면" (or) and question
# tails are no marker. A kind word taken out ("VM 말고") chooses a kind, not a name. English markers need
# name-character boundaries, so one inside a name ("ks-without01") is none.
# 표지는 이름에 붙어 있을 때만 표지다(#1131 QA 3회차 P2-B): 문장 어디에 있든 이름과 함께면 거절하던 2회차는 "ks-mgmt-cl01 의 VM 중 CPU 말고
# 메모리"·"…, 템플릿 제외"·"except powered off"·"without templates" 처럼 범위 이름이 있는 순위 문장에서 지표·속성을 가리킨 말까지 거절했다
# (main 은 맞는 순위). 한국어는 "이름 (종류 낱말) (조사) 표지", 영어는 "표지 이름" 만 -- 그 사이에 다른 낱말이 있으면 그 낱말을 뺀 것이다.
# 한국어 표지와 영어 표지를 따로 훑는다: 한 정규식이면 "host uptime without esx08" 에서 "uptime without" 이 먼저 맞아(이름이 아니라 버려짐)
# 뒤의 "without esx08" 을 다시 보지 않았다.
# A marker counts only when it is attached to a name (#1131 QA r3 P2-B): round 2 refused whenever a marker and a name
# were anywhere in the sentence, so "CPU 말고 메모리", "템플릿 제외", "except powered off" and "without templates" in a
# scoped ranking were refused where main ranked. Korean "name (kind) (particle) marker", English "marker name" only --
# a word in between is what was taken out. The two are scanned separately: in one pattern "uptime without" matched
# first in "host uptime without esx08", was dropped as no name, and "without esx08" was never tried.
# 표지 앞은 이름 하나가 아니라 뚜렷한 이음(쉼표·과/와 …)으로 이은 낱말의 나열이다 -- "esx08, gpuhost 빼고" 는 표지 바로 앞이 글자 이름이라
# 이름에 붙지 않은 것으로 읽혀 거절(2회차)이 아니라 빼지 않은 표가 됐다. 나열의 어느 하나가 이름이면 표지다. 띄어쓰기만으로는 잇지 않는다 --
# "esx08 CPU 말고 메모리" 의 esx08 은 CPU 와 나열이 아니다. 조사는 게으르게(??) 본다: "esx08 이외" 의 '이' 를 조사로 먹으면 표지가 '외' 로 적힌다.
# Before the marker is a list joined by explicit joins, not one name: in "esx08, gpuhost 빼고" the word next to the
# marker is a letters-only name, and the list was read as attached to no name -- the unexcluded table instead of
# round 2's refusal. Any name in the list makes it a marker. Bare spaces join nothing ("esx08 CPU 말고 메모리"). The
# particle is lazy so that "esx08 이외" is quoted as 이외, not 외.
_UNREAD_KO = (r"빼|뺀|제외|말고|이외(?:에|의)?|외(?:에|의)?(?![가-힣])|없이|아닌(?![가-힣])|아니고|아니라")
_UNREAD_EN = r"except(?:ing)?|exclu(?:de|des|ded|ding|sion)|without|other\s+than|besides"
_WORD_ANY = rf"(?<![{_C}])[A-Za-z0-9](?:[{_C}]*[A-Za-z0-9])?(?![{_C}])"
_UNREAD_AFTER = re.compile(rf"({_WORD_ANY}(?:{_KIND_ONE}?(?:\s*(?:은|는|을|를|도|이|가))?{_JOIN}{_WORD_ANY})*)"
                           rf"{_KIND_WORD}\s*(?:도|은|는|이|가|을|를|만)??\s*"
                           rf"({_UNREAD_KO}|(?:{_UNREAD_EN})(?![{_C}]))", re.I)
_UNREAD_BEFORE = re.compile(rf"(?<![{_C}])({_UNREAD_EN})\s+({_NAME})(?![{_C}])", re.I)
_KIND_OUT = re.compile(r"(?<![A-Za-z0-9_.\-])(?:vms?|가상\s*머신|호스트|hosts?|클러스터|clusters?|데이터\s*스토어|datastores?|esxi)"
                       r"\s*(?:은|는|을|를|도|만)?\s*(?:말고|빼고|뺀|제외(?:하고|한|시키고)?|이외(?:의|에)?|외에|외의|없이|아닌|아니고|아니라)",
                       re.I)
_KIND_NAME = re.compile(r"^(?:vms?|hosts?|clusters?|datastores?|esxi)$", re.I)
# 나열의 앞 항목이 이름 모양이 아니면(글자만 된 "gpuhost") _LIST 가 거기서 끊겨 뒤 이름만 뺀다 -- 제외 구절 바로 앞에 영문 낱말과 이음이
# 남는다. A list item that is not name-shaped ("gpuhost") cuts the list: a Latin word and a join are left right before it.
_CUT_BEFORE = re.compile(rf"(?<![{_C}])([A-Za-z][{_C}]*){_KIND_ONE}?(?:\s*(?:은|는|을|를|도))?{_JOIN}$", re.I)
_CUT_AFTER = re.compile(rf"^{_JOIN}([A-Za-z][{_C}]*)", re.I)


# "esx08~11 제외하고", "esx08 부터 esx11 까지 빼고": 범위는 뺄 이름으로 읽지 못해 앞 이름(esx08)이 범위·대상이 됐다(12-24).
# A range is not read as names to leave out, so its first name became the scope or the target.
_RANGE_OUT = re.compile(rf"(?<![{_C}])[A-Za-z][{_C}]*\d\s*(?:~|〜|～|–|—|부터|through)\s*(?:[A-Za-z][{_C}]*)?\d+\s*(?:까지)?{_KIND_WORD}"
                        rf"\s*(?:도|은|는|을|를|만)?\s*({_UNREAD_KO}|(?:{_UNREAD_EN})(?![{_C}]))"
                        rf"|(?<![{_C}])({_UNREAD_EN})\s+[A-Za-z][{_C}]*\d\s*(?:~|〜|～|–|—|through)\s*(?:[A-Za-z][{_C}]*)?\d", re.I)


def ranged_out(request: str) -> bool:
    """A range of names is to be left out. / 이름의 범위를 빼라고 했는가."""
    return bool(_RANGE_OUT.search(without_kept_in(request)))


def exclusion_end(request: str) -> int:
    """Where the last exclusion phrase that names something ends, with the rest of its word; 0 when there is none."""
    text = request or ""
    if without_kept_in(text) != text or not (excluded(text) or unread_exclusion(text)[0]):
        return 0
    ends = [m.end() for rx in (_EXCLUDE, _RANGE_OUT, _UNREAD_AFTER) for m in rx.finditer(text)]
    end = max(ends, default=0)
    return end + len(re.match(r"[가-힣]*", text[end:]).group(0))


def without_range_out(request: str) -> str:
    """The sentence without the ranges to be left out. / 빼라는 범위를 지운 문장."""
    return _RANGE_OUT.sub(" ", without_kept_in(request))


def unread_exclusion(request: str) -> Tuple[str, str]:
    """("name", 나열에서 끊긴 낱말) 또는 ("marker", 남은 표지) 또는 ("", "").
    ("name", the word a list was cut at), ("marker", the marker left) or ("", "")."""
    text = without_kept_in(request)
    ranged = _RANGE_OUT.search(text)
    if ranged:
        return "marker", ranged.group(1) or ranged.group(2)
    for m in _EXCLUDE.finditer(text):
        cut = _CUT_BEFORE.search(text[:m.start()]) if m.group(1) else _CUT_AFTER.search(text[m.end():])
        if cut and not _KIND_NAME.match(cut.group(1)) and not _NOT_NAME.match(cut.group(1)):
            return "name", cut.group(1)
    rest = without_excluded(text)
    # A kind word right after a name is that name's kind ("esx08 호스트 없이"), not a kind taken out.
    rest = _KIND_OUT.sub(lambda k: k.group(0) if re.search(r"[A-Za-z0-9]\s*$", k.string[:k.start()]) else " ", rest)
    for m in _UNREAD_AFTER.finditer(rest):
        if any(_named(w) for w in re.findall(_WORD_ANY, m.group(1))):
            return "marker", m.group(2)
    for m in _UNREAD_BEFORE.finditer(rest):
        if _named(m.group(2)):
            return "marker", m.group(1)
    return "", ""


def unread_refusal(svc, request: str) -> Optional[Dict[str, Any]]:
    """읽지 못한 제외가 있으면 거절 답, 없으면 None. / The refusal for an exclusion not read, or None."""
    what, said = unread_exclusion(request)
    if not what:
        return None
    if what == "name":
        return svc._cannot_answer(
            f"exclusion list cut at {said!r}: not name-shaped",
            f"뺄 이름의 나열에서 '{said}' 를 읽지 못했습니다. 일부만 빼거나 빼지 않은 표로 바꿔 답하지 않습니다 -- "
            "이름을 확인해 주세요.", prefix=False)
    return svc._cannot_answer(
        f"exclusion not read: marker {said!r} left with a name in the sentence",
        f"빼라는 말('{said}')은 있는데 뺄 이름을 읽지 못했습니다. 그 이름으로 좁히거나 빼지 않은 표로 바꿔 답하지 않습니다 -- "
        "\"A, B 빼고\" 또는 \"A 제외하고\" 처럼 물어봐 주세요.", prefix=False)


# "<이름> (데이터스토어) 에서/안에서/의 … 개체/것" -- 종류 낱말 없이 그 안의 것을 묻는 문장. 이름 뒤에 안을 말하는 조사
# (에서·안에서·내에서·안·내·의, "에서는" 도)가 있고, 순위 대상이 "개체·객체·것·무엇·뭐·object" 다. 종류 낱말은 있어도
# 없어도 된다("esx09-datastore-bay8 에서 …", QA 10-29 중간) -- 그래서 이름이 정말 데이터스토어인지는 resolve() 가
# 목록에서 확인한 뒤에만 쓴다(vsanDatastore 처럼 범위를 못 잡는 이름이 범위 없는 전체 VM 순위로 새지 않게).
# "<name> (datastore) in/of … object": the ranked thing is nameless; used only once resolve() found the name as a datastore.
# 이름은 호출 때 끼운다(아래 _asks_inside_datastore). 한 정규식을 finditer 로 돌리면 앞의 "VCF Operations 에서 …" 가
# 뒤의 데이터스토어 이름까지 삼켜 못 찾았다(2차 QA 10-29). "것 같아/것 아니야/무엇보다" 의 "것·무엇" 은 순위 대상이
# 아니다 -- "사용률이 얼마나 되는 것 같아?" 가 VM 순위로 바뀌었다(2차 QA, 회귀).
# "것·무엇·뭐" 는 너무 흔한 낱말이라 제외 목록으로는 못 막는다("80% 넘는 것 맞아?", "것 아닌가?", "뭐라도 알려줘" --
# 3차 QA 10-29): 최상급 단서(가장·제일·top N·상위)가 그 낱말과 열 낱말 안에 붙어 있을 때만 순위 대상이다
# ("가장 큰 것은?", "가장 많은 공간을 스냅샷까지 포함해서 실제로 차지하고 있는 것은?", "무엇이 가장 …"). "최대·최고" 는
# 피크 질문 낱말(_PEAK_WORDS)이라 단서가 아니고, "높은·큰" 도 아니며, "가장 최근/최신/마지막/처음" 은 순위가 아니라
# 시점이다("가장 최근 사용률이 뭐야?" -- 5차 QA; "가장 빨리 커지는 것", "제일 먼저 정리할 것" 은 순위라 둔다 -- 6차 QA). 뒤에 "맞아/언제/때" 가 오면 데이터스토어 자신의 질문("사용률이 가장
# 높은 것 맞아?", "가장 높았던 것은 언제야?" -- 4차 QA). "개체·객체·object" 는 조건 없이 그 안의 것이다("prod-db 가 가장
# 큰 개체 맞아?" 는 VM 순위로 답해야 맞다/아니다를 읽는다 -- 5차 QA). 한계: "prod-db 가 가장 큰 것 맞아?" 는 "것 맞아"
# 라 데이터스토어 자신으로 읽힌다 -- "개체" 로 물으면 된다.
# "개체/객체/object" always mean the things inside. "것/무엇/뭐" count only next to a superlative cue (가장, 제일, top N,
# 상위; not 최대/최고 = peak words, not 가장 최근 = latest) within ten words, and not when followed by 같아/아니/맞아/언제/때.
_RANK_CUE = r"(?:(?:가장|제일)(?!\s*(?:최근|최신|마지막|처음))|(?<![a-z])top\s*\d*|상위)"
_NOT_OBJ = r"(?!(?:\S{{0,2}}\s*)?(?:같|아니|아닌|아닐|아냐|보다|처럼|맞|언제|때))"
_GENERIC_IN_DS = (r"(?<![{c}]){name}\s*(?:데이터\s*스토어|datastore)?\s*(?:안에서|내에서|에서|안에|내에|안의|내의|안|내|의)(?:는|도)?\s"
                  r"(?:.*?(?:개체|객체|object)"
                  + r"|.*?" + _RANK_CUE + r"\s*(?:\S+\s+){{0,10}}?(?:것|무엇|뭐)" + _NOT_OBJ
                  + r"|.*?(?:것|무엇|뭐)" + _NOT_OBJ + r"\S{{0,2}}\s+" + _RANK_CUE + r")")


def _asks_inside_datastore(request: str, found) -> bool:
    """문장이 found 의 데이터스토어 하나를 "<이름> 에서 … 개체" 로 묻는가."""
    for w in found:
        if w["what"] != "Datastore":
            continue
        rx = _GENERIC_IN_DS.format(c=_C, name=re.escape(w["label"]))
        if re.search(rx, request, re.I | re.S):
            return True
    return False


def ranked_kind(svc, request: str, kind: str) -> str:
    """순위를 매길 종류. "esx09 호스트의 VM 중 …" 은 앞의 "호스트" 가 먼저 잡혀 호스트 순위로 갔다 -- 범위를 말한
    구절("esx09 호스트의", 조사 없는 "ks-mgmt-cl01 클러스터")을 지우고 다시 읽는다. 지운 문장에서 종류를 못 읽으면
    처음 것 그대로. 모델이 kind=Datastore 로 보낸 "<데이터스토어> 에서 … 개체" 는 resolve() 가 바꾼다."""
    rest = _NAME_KIND.sub(" ", _SCOPED.sub(" ", request))
    if rest == request:
        return kind
    return svc._detect_resource_kind(rest) or kind


def asks_powered_on(request: str) -> bool:
    return bool(POWERED_ON.search(request))


# 이름 조건: "이름에 db 가 들어가는 VM", "db 로 시작하는 VM 목록", "web 으로 끝나는", "이름이 ks-ops 인". 걸러 달라는
# 말이 답 어디에도 반영·언급되지 않아 전체 순위·전체 목록이 그 조건의 답처럼 나갔다(#390, 158·159 11-09, 규칙 1).
# A name condition ("name contains db", "starts with db"): it was silently dropped and the whole ranking or list went
# out as if it were the answer (#390, rule 1).
_NAME_COND = re.compile(
    rf"이름에\s*['\"]?([{_C}]+)['\"]?\s*(?:가|이)?\s*(?:들어가|들어간|포함|붙은|있는|든)"
    rf"|['\"]?([{_C}]+)['\"]?\s*(?:로|으로)\s*시작(?:하는|되는)"
    rf"|['\"]?([{_C}]+)['\"]?\s*(?:로|으로)\s*끝나는"
    rf"|이름이\s*['\"]?([{_C}]+)['\"]?\s*(?:인|이란|라는|짜리)"
    rf"|name\s+(?:contains?|containing|includes?|with)\s+['\"]?([{_C}]+)['\"]?"
    rf"|(?:starting|starts|begins?|beginning)\s+with\s+['\"]?([{_C}]+)['\"]?"
    rf"|(?:ending|ends)\s+with\s+['\"]?([{_C}]+)['\"]?", re.I)
_COND_MODES = ("contains", "prefix", "suffix", "exact", "contains", "prefix", "suffix")


def name_filter(request: str) -> Optional[Tuple[str, str]]:
    """(조건, 낱말) 또는 None. / (mode, token) or None."""
    m = _NAME_COND.search(request or "")
    if not m:
        return None
    for i, tok in enumerate(m.groups()):
        if tok:
            return _COND_MODES[i], tok
    return None


def without_name_filter(request: str) -> str:
    """이름 조건 구절을 뺀 문장. / The sentence without its name condition."""
    m = _NAME_COND.search(request or "")
    return (request[:m.start()] + " " + re.sub(r"^[가-힣]+", " ", request[m.end():])) if m else request or ""


def filter_names(id_to_name: Dict[str, str], cond: Tuple[str, str]) -> Dict[str, str]:
    mode, tok = cond
    low = tok.lower()

    def ok(nm: str) -> bool:
        n = str(nm).lower()
        return (n.startswith(low) if mode == "prefix" else n.endswith(low) if mode == "suffix"
                else n == low if mode == "exact" else low in n)
    return {rid: nm for rid, nm in id_to_name.items() if ok(nm)}


def filter_label(cond: Tuple[str, str]) -> str:
    mode, tok = cond
    return {"prefix": f"이름이 '{tok}' 로 시작(name starts with)", "suffix": f"이름이 '{tok}' 로 끝남(name ends with)",
            "exact": f"이름이 '{tok}'(name is)"}.get(mode, f"이름에 '{tok}' 포함(name contains)")


PAGE = 500          # 한 쪽에 받는 객체 수. 1,000 개짜리 쪽은 응답 크기(500,000자)에 잘릴 수 있다.
MAX_PAGES = 20      # 10,000 개까지. 그 이상은 "몇 개까지만 읽음" 으로 적는다.


async def list_kind(svc, kind: str, cache: Optional[dict] = None) -> Tuple[list, str, bool]:
    """(종류의 객체 레코드 전부, 실패 이유, 끝까지 못 읽었는지). 쪽을 넘겨 읽는다.

    limit=200 으로 한 번만 읽던 순위 경로는 VM 606개 랩에서 "있는 199개" 를 전체처럼 적었다(QA #41) --
    쪽을 넘기고, 다 못 읽었으면 그렇다고 돌려준다. 쪽 번호를 무시하는 서버(같은 쪽이 다시 오면)에서는 멈춘다."""
    # 한 질문 안에서 같은 종류 목록은 한 번만 읽는다(A 리뷰 #41: 범위 확인과 순위가 VM 목록을 두 번 읽었다).
    if cache is not None and kind in cache:
        return cache[kind]
    got = await _list_kind(svc, kind)
    if cache is not None:
        cache[kind] = got
    return got


async def _list_kind(svc, kind: str) -> Tuple[list, str, bool]:
    from .tools import _as_records
    rows, seen = [], set()
    op = svc.index.get("getResources")
    paged = op is not None and {"page", "pageSize"} <= {p["name"] for p in op.query_params()}
    for page in range(MAX_PAGES if paged else 1):
        # 쪽 인자가 없는 스펙(시험용 축소 스펙)에는 쪽 없이 한 번.
        query = dict({"resourceKind": kind}, **({"page": page, "pageSize": PAGE} if paged else {}))
        out = await svc.invoke_api("getResources", query=query, limit=0, budget=2_000_000)
        why = svc._read_failed(out)
        if why:
            return rows, why, bool(rows)
        got = _as_records(out.get("data"))
        new = [r for r in got if (r.get("id") or r.get("identifier")) not in seen]
        seen.update(r.get("id") or r.get("identifier") for r in new)
        rows += new
        if out.get("truncated"):
            return rows, "", True
        if not paged or len(got) < PAGE or not new:
            return rows, "", False
    return rows, "", True


async def _existing(svc, kind: str, cache: Optional[dict] = None) -> Tuple[Dict[str, str], str]:
    """(지금 있는 객체 id -> 이름, 실패 이유). 실패를 빈 목록으로 돌리면 "0 match" 로 읽혔다(QA #41 MED2)."""
    rows, why, _ = await list_kind(svc, kind, cache)
    if why and not rows:
        return {}, why
    return ({(r.get("id") or r.get("identifier")): str(r.get("name") or "")
             for r in rows
             if (r.get("id") or r.get("identifier")) and str(r.get("state") or "").upper() != "NOT_EXISTING"}, why)


def _match(objs: Dict[str, str], token: str) -> Dict[str, str]:
    t = token.lower()
    # 호스트는 짧은 이름으로 부른다("esx08" -> esx08.rainbow.lab). 앞부분 일치는 클러스터 이름이 데이터스토어
    # 이름의 앞부분인 랩(ks-mgmt-cl01 / ks-mgmt-cl01-ds-vsan01)에서 틀리므로 점 앞까지만.
    return {rid: nm for rid, nm in objs.items() if nm.lower() == t or first_label(nm) == t}


def _named_in(objs: Dict[str, str], tokens) -> bool:
    return any(_match(objs, t) for t in tokens)


async def find_all(svc, token_list, cache: Optional[dict] = None) -> Dict[str, Any]:
    """낱말들 중 클러스터·호스트 이름인 것 전부.

    {"found": [{"label", "what", "rid"}, …], "why": 목록 읽기 실패 이유, "ambiguous": [(낱말, 이름들)]}.
    "ks-mgmt-cl01 과 ks-prod-cl02 의 VM" 에서 첫 이름만 쓰고 둘째를 조용히 버렸다(QA #41 MED4) -- 다 모은다.
    짧은 호스트 이름이 둘 이상에 맞으면(같은 esx08 이 다른 도메인에) 고르지 않고 모호하다고 돌려준다."""
    res: Dict[str, Any] = {"found": [], "why": "", "ambiguous": [], "partial": ""}
    if not token_list:
        return res
    clusters, why = await _existing(svc, "ClusterComputeResource", cache)
    if why and not clusters:
        res["why"] = why
        return res
    # 앞 쪽만 읽고 실패했으면 못 찾은 이름을 "없다" 고 말할 수 없다(QA2 #41).
    res["partial"] = why
    hosts = None
    dstores = None
    seen = set()
    for tok in token_list:
        hit = _match(clusters, tok)
        if len(hit) > 1:
            # 같은 이름의 클러스터가 둘(다른 vCenter)이면 하나를 고르지 않는다(A 리뷰 #41).
            res["ambiguous"].append((tok, sorted(hit.values()), "클러스터"))
            continue
        if hit:
            rid, nm = next(iter(hit.items()))
            if rid not in seen:
                seen.add(rid)
                res["found"].append({"label": nm, "what": "ClusterComputeResource", "rid": rid})
            continue
        if hosts is None:
            hosts, why = await _existing(svc, "HostSystem", cache)
            if why and not hosts:
                res["why"] = why
                return res
            res["partial"] = res["partial"] or why
        hit = _match(hosts, tok)
        if len(hit) == 1:
            rid, nm = next(iter(hit.items()))
            if rid not in seen:
                seen.add(rid)
                res["found"].append({"label": nm, "what": "HostSystem", "rid": rid})
            continue
        elif len(hit) > 1:
            res["ambiguous"].append((tok, sorted(hit.values()), "호스트"))
            continue
        # 데이터스토어도 VM 의 범위다. "ks-mgmt-cl01-ds-vsan01 데이터스토어에서 가장 많은 용량을 차지하고 있는 VM" 이
        # "범위를 찾지 못해 전체 VM … 상위 5개" 로 나갔다(159 Open WebUI 2026-10-23 14:21). 이름이 정확히 같을 때만 --
        # 데이터스토어 이름은 클러스터 이름으로 시작한다(ks-mgmt-cl01 / ks-mgmt-cl01-ds-vsan01).
        if dstores is None:
            dstores, why = await _existing(svc, "Datastore", cache)
            # 못 읽은 목록을 "없다" 로 말하지 않는다(QA #41 MED2 와 같은 이유) -- 확인하지 못한 것으로 넘긴다.
            res["partial"] = res["partial"] or why
            if why and not dstores:
                continue
        hit = {rid: nm for rid, nm in dstores.items() if nm.lower() == tok.lower()}
        if len(hit) == 1:
            rid, nm = next(iter(hit.items()))
            if rid not in seen:
                seen.add(rid)
                res["found"].append({"label": nm, "what": "Datastore", "rid": rid})
        elif len(hit) > 1:
            res["ambiguous"].append((tok, sorted(hit.values()), "데이터스토어"))
    return res


async def find(svc, token_list) -> Optional[Dict[str, Any]]:
    """낱말들 중 클러스터 또는 호스트 이름인 첫 것. 없거나 목록을 못 읽으면 None."""
    got = await find_all(svc, token_list)
    return got["found"][0] if got["found"] else None


async def _children(svc, rid, kind: str, rel: str = "children") -> Tuple[Dict[str, str], int, str]:
    """(지금 있는 자식 id -> 이름, 없어진 자식 수, 실패 이유). 데이터스토어의 VM 은 자식이 아니라 부모라
    rel="parents" 로 읽는다(.158 ops-probe 2026-10-23: 데이터스토어의 children 은 비었고 parents 에 VM)."""
    from .tools import _as_records
    out = await svc._relationship(rid, rel)
    why = svc._read_failed(out)
    if why:
        return {}, 0, why
    kids, gone = {}, 0
    for r in _as_records(out.get("data")):
        cid = r.get("id") or r.get("identifier")
        if r.get("kind") != kind or not cid:
            continue
        if str(r.get("state") or "").upper() == "NOT_EXISTING":
            gone += 1
        else:
            kids[cid] = str(r.get("name") or cid)
    return kids, gone, ""


async def members(svc, where: Dict[str, Any], kind: str) -> Dict[str, Any]:
    """범위 안의 kind 객체: {"label", "members": id -> 이름, "gone": n} 또는 {"error": 답}."""
    label = where["label"]
    if kind == "HostSystem" and where["what"] == "ClusterComputeResource":
        hosts, gone, why = await _children(svc, where["rid"], "HostSystem")
        if why:
            return {"error": _failed(svc, label, why)}
        return {"label": label, "members": hosts, "gone": gone}
    if kind == "VirtualMachine" and where["what"] == "Datastore":
        vms, gone, why = await _children(svc, where["rid"], "VirtualMachine", rel="parents")
        if why:
            return {"error": _failed(svc, label, why)}
        return {"label": label, "members": vms, "gone": gone, "datastore": True}
    if kind == "VirtualMachine":
        if where["what"] == "ClusterComputeResource":
            hosts, _, why = await _children(svc, where["rid"], "HostSystem")
            if why:
                return {"error": _failed(svc, label, why)}
        else:
            hosts = {where["rid"]: label}
        vms, gone = {}, 0
        # 호스트마다 차례로 읽으면 16대 클러스터에 관계 조회 16번이 줄줄이 걸렸다(A 리뷰 #41) -- 함께 보낸다.
        for kids, g, why in await asyncio.gather(*(_children(svc, hid, "VirtualMachine") for hid in hosts)):
            if why:
                return {"error": _failed(svc, label, why)}
            vms.update(kids)
            gone += g
        return {"label": label, "members": vms, "gone": gone}
    what = {"ClusterComputeResource": "클러스터", "Datastore": "데이터스토어"}.get(where["what"], "호스트")
    kind_ko = svc._KIND_LABEL.get(kind, kind)
    return {"error": svc._cannot_answer(
        f"scope {label} ({where['what']}) cannot narrow {kind}",
        f"{label}({what}) 안의 {kind_ko} 로 좁히는 방법을 이 서버가 아직 모릅니다. 전체 {kind_ko} 순위로 바꿔 답하지 "
        f"않습니다 -- {kind_ko} 전체 순위를 원하면 이름을 빼고 물어봐 주세요.", prefix=False)}


# 첫 줄이 되풀이하는 이름 나열은 앞의 몇 개와 남은 수만(#1131 QA 5회차 N-2): 이름 60개를 뺀 "… 빼고 남은 기간" 의 "적용하지 않음" 줄이
# 이름을 다 적어 응답이 상한 2,800 을 넘었다(2,855) -- 줄은 표를 상한에 맞춘 뒤에 붙어 아무도 재지 않는다. used 에도 같은 앞부분만 싣는다.
# A list of names repeated on the first line: the first few and the count of the rest (#1131 QA r5 N-2). With 60
# excluded names the "not applied" line quoted them all and the reply went over the 2,800 cap (2,855) -- the line is
# added after the table is fitted, so nothing measures it. `used` carries the same head.
FEW = 3


def few(names, sep: str = ", ") -> str:
    """'a, b, c 외 N개' -- 앞 FEW 개와 남은 수. sep 은 이음(범위 이름은 "·" -- 셋까지는 전과 같은 글).
    The first FEW names and how many more; `sep` joins them ("·" for scope labels, unchanged up to three)."""
    names = list(names)
    return sep.join(names[:FEW]) + (f" 외 {len(names) - FEW}개" if len(names) > FEW else "")


def few_used(key: str, names) -> Dict[str, Any]:
    """used 에 적을 것: 앞 FEW 개, 잘랐으면 전체 수를 `<key>_count` 에. / The head for `used`, and the full count when cut."""
    names = list(names)
    return dict({key: names[:FEW]}, **({f"{key}_count": len(names)} if len(names) > FEW else {}))


def without_excluded(request: str) -> str:
    """"X 제외하고/빼고" 구절을 지운 문장 -- 뺀 이름을 범위로 다시 읽지 않게. / The sentence with its exclusion phrases taken out."""
    return _EXCLUDE.sub(" ", without_kept_in(request))


async def excluded_overlap(svc, request: str, kind: str = "HostSystem", cache: Optional[dict] = None) -> Optional[Dict[str, Any]]:
    """띄어쓰기만으로 이은 제외 나열의 두 이름이 겹치면(클러스터와 그 안의 호스트) 거절 답, 아니면 None. capacity.overlap_refusal 만 쓴다.

    업타임 표에 제외 이름으로 행을 지우던 것은 걷었고(#1131 QA 12회차 R12-1), 그때 함께 있던 모호 이름·못 찾은 이름의 거절 답은 어디에도
    나가지 않아 지웠다(13회차 R13-3). 그 자리에서는 겹침을 더 보지 않고 None 이다 -- 지운 거절이 거기서 멈췄으므로, 뒤 이름의 겹침으로
    거절하면 용량 경로의 답이 그 전과 달라진다(읽지 못한 이름은 그 경로의 원래 판정이 맡는다).
    A refusal when two space-joined names in an exclusion list overlap (a cluster and a host in it), else None; only
    capacity.overlap_refusal uses it. The uptime table's row dropping went in QA r12 (R12-1) and the ambiguous/unfound
    refusals that only it showed went in r13 (R13-3). Where those refusals stopped, this still stops with None: going on
    to a later pair would refuse sentences the capacity routes answered before (their own handling takes unread names)."""
    lists = _excluded_lists(request)
    if unread_exclusion(request)[0] or not lists:
        return None
    same, _why = await _existing(svc, kind, cache)
    for names, spaced in lists:
        taken = []                  # each name's kind objects, to tell a scope from a second exclusion
        for tok in names:
            hit = _match(same, tok)
            got = None if hit else await find_all(svc, [tok], cache)
            # A short name in two domains (Codex P2 on #1131) or no single object for the name: no overlap is read.
            if len(set(hit.values())) > 1 or (got is not None and len(got["found"]) != 1):
                return None
            if hit:
                part = dict(hit)
            else:
                got_members = await members(svc, got["found"][0], kind)
                if "error" in got_members:
                    return None
                part = dict(got_members["members"])
            # 띄어쓰기만으로 이은 두 이름이 겹치면(클러스터와 그 안의 호스트: "ks-mgmt-cl01 esx08 말고") 앞 이름이 범위인지 둘 다
            # 뺄 것인지 문장이 정하지 않는다 -- 하나를 골라 조용히 틀리느니 거절한다(#1131). 쉼표·"과" 로 이었으면 둘 다 뺀다.
            # Two space-joined names that overlap (a cluster and a host in it) leave open whether the first is a scope or
            # a second exclusion: refused rather than guessed (#1131). With a comma or "과" both are excluded.
            if spaced and any(set(part) & set(prev) for prev in taken):
                both = " ".join(names)
                return svc._cannot_answer(
                    f"exclusion list {both!r} overlaps: scope or exclusion is not said",
                    f"'{both}' 의 앞 이름이 범위인지 함께 뺄 이름인지 정하지 못했습니다(한쪽이 다른 쪽 안에 있음). 하나를 골라 답하지 않습니다 -- "
                    "\"A 중 B 말고\" 또는 \"A, B 빼고\" 처럼 물어봐 주세요.", prefix=False)
            taken.append(part)
    return None


def _failed(svc, label: str, why: str) -> Dict[str, Any]:
    return svc._cannot_answer(f"relationship read for {label} failed: {why}",
                              f"{label} 안의 객체 목록(관계 조회)을 읽지 못했습니다({why}). 범위 없이 전체로 바꿔 답하지 "
                              "않습니다.", prefix=False)


# 물은 종류의 한국어 낱말("클러스터"·"호스트") 바로 앞의 맨 영문 낱말은 그 종류 객체의 이름으로 물은 것일 수 있다 -- "prod 클러스터 CPU 사용률" 이
# 하나뿐인 클러스터(ks-mgmt-cl01)의 값을 "상위 1개" 로, 이름에 대한 말 없이 냈다(#943 4번, 158): 'prod' 는 숫자·줄표가 없어 이름 후보(candidates)가
# 아니었다. 그 종류에 그 이름이 없으면 답(전체 순위)은 그대로 두고 첫 줄에 "'prod' 이름의 클러스터 없음 -- 전체 …" 를 적는다. 거절하던 1회차는
# 낱말 목록(역할·제품 낱말)이 새어 "ESA·WLD·EVC·NFS 클러스터"·"Lenovo·Intel 호스트"·"CPU usage 호스트 상위 5" 같은 main 의 맞는 순위를 거절로
# 바꿨다(리뷰 R978-1) -- 표는 바꾸지 않고 한 줄만 더한다. 이름 모양 낱말("ks-prod", candidates)은 전처럼 "범위를 찾지 못해" 줄이다.
# A bare Latin word right before the asked kind's Korean word may name an object of that kind: "prod 클러스터 CPU 사용률"
# answered the only cluster as "top 1" with no word about the name (#943 item 4, 158). With no object of that name the
# answer (the whole ranking) stays and the first line says "'prod' 이름의 클러스터 없음 -- 전체 …". Round 1 refused, and
# its word list leaked, turning main's right rankings ("ESA/WLD/NFS 클러스터", "Lenovo 호스트", "CPU usage 호스트 상위
# 5") into refusals (review R978-1): the table is kept and one line is added. Name-shaped words keep the scope note.
_KIND_SAID = {"ClusterComputeResource": r"클러스터", "HostSystem": r"호스트"}


async def _own_word(svc, request: str, kind: str, cache: Optional[dict] = None) -> Optional[Dict[str, Any]]:
    """물은 종류의 한국어 낱말 바로 앞(따옴표·괄호·"라는" 사이 가능)의 맨 영문 낱말이 그 종류의 객체인지. 그런 낱말이 없거나 이름 모양이면
    None(뒤의 규칙), 맞으면 {"itself": 이름}, 목록에 없으면 {"unmatched": 낱말, "own": True}. 목록을 못 읽으면 None.
    Whether the bare Latin word right before the asked kind's Korean word (quotes, brackets or "라는" may sit between)
    is an object of that kind: None when there is none or it is name-shaped (later rules), {"itself": name} when it
    is one, {"unmatched": word, "own": True} when the list has none. A failed list read gives None."""
    said = _KIND_SAID.get(kind)
    if not said:
        return None
    m = re.search(rf"(?<![{_C}])([A-Za-z][A-Za-z]*)[\"'“”‘’)\]]?\s*(?:라는|이라는)?\s*(?:{said})", request)
    if not m:
        return None
    word = m.group(1)
    # "GPU" 는 입구의 gpu_alias 가 "A100" 을 바꿔 넣은 말일 수 있다(R978b P2-1) -- 이름이 아니라 지표 조건이다.
    # "GPU" may be what the entry gpu_alias put for "A100" (R978b P2-1): a metric condition, not a name.
    if _NOT_NAME.match(word) or word.lower() in ("gpu", "vgpu"):
        return None
    # 이름 모양 낱말이 문장에 따로 있으면 뒤의 범위 규칙이 정한다 -- 목록을 읽기 전에 본다(호출 수, R978b P3-a).
    # A name-shaped word elsewhere leaves it to the scope rules below; checked before any list read (call count).
    if any(candidates(request)):
        return None
    # 앞이 다른 영문 낱말이면 영어 구의 끝이다("CPU usage 호스트", "CPU Ready 호스트") -- 이름으로 읽지 않는다(R978-1).
    # After another Latin word it ends an English phrase ("CPU usage 호스트"), not a name (R978-1).
    if re.search(r"[A-Za-z0-9][\s\"'“‘(\[]*$", request[:m.start(1)]):
        return None
    objs, why = await _existing(svc, kind, cache)
    if why:
        return None
    hit = _match(objs, word)
    if len(hit) == 1:
        return {"itself": next(iter(hit.values()))}
    if hit:
        return None                     # two of the same name: left to the existing ambiguity handling
    # 다른 종류의 이름이면 범위 쪽 규칙 그대로. / A name of another kind keeps the scope rules below.
    other = await find_all(svc, [word], cache)
    if other["found"] or other["ambiguous"] or other["why"] or other["partial"]:
        return None
    return {"unmatched": word, "partial": "", "own": True}


async def resolve(svc, request: str, kind: str, cache: Optional[dict] = None) -> Optional[Dict[str, Any]]:
    """문장이 말한 범위. 범위 없음 -> None, 범위 -> members() 의 결과, 말한 이름을 못 찾음 -> {"error": 답},
    말한 이름이 범위가 아니라 물은 종류의 객체 자신 -> {"itself": 그 이름(하나로 정해지지 않으면 "")}."""
    kind_ko = svc._KIND_LABEL.get(kind, kind)
    refused = unread_refusal(svc, request)
    if refused is not None:
        # 순위 경로도 같은 판정이다 -- "esx08도 빼고 CPU 사용률 높은 VM 5개" 가 esx08 의 VM 순위였다(main 부터, #1131 QA 2회차).
        # The ranking route takes the same check: "esx08도 빼고 … VM 5개" ranked esx08's VMs (since main).
        return {"error": refused}
    out_of = excluded(request)
    if out_of:
        # 뺀 범위는 아직 계산하지 않는다. 그 이름을 범위로 읽어 "그 안의" 순위를 내면 정반대 답이다. 나열이면 이름을 다 적는다
        # (#1131 -- 앞 이름도 이제 뺀 이름이다).
        # An excluded scope is not computed yet; a listed exclusion names every name (#1131).
        said = ", ".join(out_of)
        return {"error": svc._cannot_answer(
            f"exclusion scope {said!r} is not supported",
            f"'{said}' 를 뺀 {kind_ko} 순위는 이 서버가 아직 계산하지 못합니다. '{said}' 안의 순위나 전체 순위로 "
            f"바꿔 답하지 않습니다 -- 범위 없이 전체를 묻거나, 보고 싶은 클러스터·호스트 이름을 말해 주세요.", prefix=False)}
    own = await _own_word(svc, request, kind, cache)
    if own is not None:
        return own
    strong, loose = candidates(request)
    if not strong and not loose:
        return None
    # 문장에 나온 순서대로(이름표 "ks-mgmt-cl01·ks-prod-cl02" 가 질문과 같은 순서로).
    got = await find_all(svc, sorted(strong + loose, key=request.find), cache)
    if got["why"]:
        if not strong:
            return None
        return {"error": svc._cannot_answer(
            f"cluster/host list read failed: {got['why']}",
            f"클러스터·호스트 목록을 읽지 못했습니다({got['why']}). '{strong[0]}' 범위를 확인하지 못해 전체 {kind_ko} "
            "순위로 바꿔 답하지 않습니다.", prefix=False)}
    found = [w for w in got["found"] if w["what"] != kind]
    switched = False
    if got["found"] and not found:
        # "esx09-datastore-bay8 데이터스토어에서 가장 많은 공간을 차지하고 있는 개체는?" 를 모델이 문장의 "데이터스토어" 를
        # 종류로 읽어 kind=Datastore 로 보냈다 -- 이름이 그 종류 자신이라 범위가 아니게 되어 데이터스토어 11개 순위
        # (vsan01 20 TB 1위)가 나갔다(159 10-27 09:59 시연, 158 10-29). 데이터스토어 "에서" 의 이름 없는 "개체" 는
        # 그 안의 VM 이다: 종류를 VM 으로 바꾸고 그 데이터스토어를 범위로 쓴다. 호스트·클러스터의 "개체" 는 VM 일 수도
        # 로컬 데이터스토어일 수도 있어 바꾸지 않는다(QA 10-29).
        # The model sent kind=Datastore for "inside datastore X, which object takes the most space?"; the name was then
        # "the datastore itself", not a scope, and datastores got ranked. A nameless object inside a datastore is a VM.
        if kind == "Datastore" and _asks_inside_datastore(request, got["found"]):
            found, kind, switched = got["found"], "VirtualMachine", True
        else:
            # "ks-mgmt-cl01 클러스터의 cpu 사용량 추이" 를 클러스터 종류로 물으면 그 클러스터 자신의 질문이다 -- 범위가
            # 아니다(eval C1). 범위 없음(None)과 가르려고 그 이름을 돌려준다: 호출부가 한 대상의 추이로 답할 수 있게(#658 O-03).
            # Not a scope but the object itself; told apart from "no scope" (None) by giving its name back.
            return {"itself": got["found"][0]["label"] if len(got["found"]) == 1 else ""}
    if not found:
        if got["ambiguous"]:
            tok, names, what = got["ambiguous"][0]
            hint = "전체 이름(FQDN)" if what == "호스트" else "vCenter·도메인 이름"
            if len(set(names)) == 1:
                # Identical names (two vCenters each with ks-mgmt-cl01): no wording of the question picks one, so a
                # "add the vCenter name" hint was a dead end and "(ks-mgmt-cl01, ks-mgmt-cl01)" said nothing (A re-review #41).
                return {"error": svc._cannot_answer(
                    f"scope {tok!r} is ambiguous: {len(names)} {what} share the name",
                    f"'{tok}' 이름에 맞는 {what}가 {len(names)}개입니다. 이름이 같아 이 질문으로는 하나를 고를 수 없습니다.",
                    prefix=False)}
            return {"error": svc._cannot_answer(
                f"scope {tok!r} is ambiguous: {names}",
                f"'{tok}' 이름에 맞는 {what}가 {len(names)}개입니다({', '.join(names[:4])}). 하나를 고르지 않습니다 -- "
                f"{hint}과 함께 물어봐 주세요.", prefix=False)}
        # "ks-mgmt-cl01-ds-vsan01 의 Latency 10ms 초과" 를 데이터스토어 종류로 물으면 이름은 그 종류의 객체다(eval Q2b).
        partial = got["partial"]
        names = strong or [t for t in loose if _HOSTLIKE.match(t)]
        if names and kind not in ("ClusterComputeResource", "HostSystem"):
            same, why = await _existing(svc, kind, cache)
            if _named_in(same, names):
                own = sorted(set(_match(same, names[0]).values()))
                return {"itself": own[0] if len(names) == 1 and len(own) == 1 else ""}
            partial = partial or why
        if strong and partial:
            # 목록 일부만 읽었다 -- "0 match" 가 아니라 확인하지 못한 것이다(QA2 #41, VM 600개 중 500개 뒤 실패).
            return {"error": svc._cannot_answer(
                f"scope {strong[0]!r} not found in a partial list ({partial})",
                f"목록을 다 읽지 못해(다음 쪽 읽기 실패: {partial}) '{strong[0]}' 이 있는지 확인하지 못했습니다. "
                f"전체 {kind_ko} 순위로 바꿔 답하지 않습니다.", prefix=False)}
        if strong:
            also = "" if kind in ("ClusterComputeResource", "HostSystem") else f"·{kind_ko}"
            return {"error": svc._cannot_answer(
                f"scope {strong[0]!r} matched no cluster, host, datastore or {kind}",
                f"'{strong[0]}' 이름의 클러스터·호스트·데이터스토어{also} 0개(0 match) -- 범위를 좁히지 못했습니다. "
                f"전체 {kind_ko} 순위로 바꿔 답하지 않습니다. 이름을 확인해 주세요.", prefix=False)}
        # 조사 없이 지나간 낱말이 클러스터·호스트 이름 모양인데 어디에도 없으면 거절하지 않고, 범위 없이 전체로
        # 답한다고 첫 줄에 적는다("ks-dev-cl99 VM CPU 상위 5개" 가 아무 말 없이 전체 순위였다, QA2 #41).
        if names:
            return {"unmatched": names[0], "partial": partial}
        return None
    # 여럿이면 합친다("ks-mgmt-cl01 과 ks-prod-cl02 의 VM"). 이름표는 둘 다.
    merged: Dict[str, Any] = {"label": "·".join(w["label"] for w in found), "members": {}, "gone": 0}
    for where in found:
        part = await members(svc, where, kind)
        if "error" in part:
            return part
        merged["members"].update(part["members"])
        merged["gone"] += part["gone"]
        merged["datastore"] = merged.get("datastore") or part.get("datastore", False)
    # 호스트·클러스터 범위 표식 -- _topn_query 가 "그 호스트의 메모리를 가장 많이 점유하는 VM" 을 호스트 점유(GB)로 잰다.
    # A host/cluster scope: _topn_query ranks "the VM taking the most memory on this host" by host memory consumed.
    merged["compute"] = any(w["what"] in ("HostSystem", "ClusterComputeResource") for w in found)
    if switched:
        merged["kind"] = kind          # _topn_query 가 종류와 statKey 를 이 종류로 다시 맞춘다
    return merged


async def powered_on(svc, ids) -> Tuple[Optional[set], int, int]:
    """(켜진 id, 꺼진 수, 전원 상태 모름 수). 전원 상태를 하나도 못 읽으면 (None, 0, 0)."""
    props = await svc._latest_props(list(ids), [_POWER_KEY])
    states = {rid: str(p.get(_POWER_KEY, "")).strip().lower() for rid, p in props.items() if p.get(_POWER_KEY)}
    if not states:
        return None, 0, 0
    on = {rid for rid, s in states.items() if s in ("powered on", "poweredon", "powered_on", "on")}
    off = sum(1 for rid in ids if rid in states and rid not in on)
    unknown = sum(1 for rid in ids if rid not in states)
    return on, off, unknown


async def ranking_in_named(svc, request: str, name: str, budget, stat_key: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """name 칸이 클러스터·호스트이고 문장이 VM 순위를 물으면 그 안의 VM 순위. 아니면 None(원래 경로).

    name 이 VM 자신이면("vm-a 에서 가장 높았던 CPU") 클러스터·호스트에서 못 찾아 None -- 그 VM 의 지표 경로로 간다."""
    if svc._detect_resource_kind(request) != "VirtualMachine" or svc._detect_top_n(request) is None:
        return None
    stat_key = stat_key or svc._detect_stat_key(request)          # the key given in the metric field, if any
    if stat_key is None:
        return None
    where = await find(svc, [name.strip()])
    if where is None:
        return None
    sentence = request if name.strip().lower() in request.lower() else f"{where['label']} 의 {request}"
    # 방향은 한 곳에서 읽는다 -- 여기서 _detect_top_n 을 직접 읽어 name 인자가 있으면 "CPU 적게 쓰는 VM top 5" 가 상위였다
    # (#952 r2 N1). / The direction is read in one place: read here directly, the low side with `name` was the top.
    n, descending = svc._ranking_count(request)
    return await svc._topn_query(sentence, stat_key, "VirtualMachine", n, descending, budget, as_reply=True)
