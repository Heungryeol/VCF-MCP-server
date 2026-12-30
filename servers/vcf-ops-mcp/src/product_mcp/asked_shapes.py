"""문장 전체의 꼴로 읽는 물음들(159 스위프 12-29). / Questions read by the shape of the whole sentence (159 sweep, 12-29).

"CPU ready 높은 VM 5개" 가 이름 순 54대, "VM 알림 빼고" 가 VM 알림만, "NSX 알림" 이 전체 알림, "지난달 VM 개수 변화" 가 CPU 사용률이었다. 여기 있는 것은
모두 허용 목록이다: 아는 낱말만으로 된 문장만 받고, 낱말이 하나라도 남으면 None(전의 길 그대로).
All of these are allow-lists: a sentence made of known words only. With any word left over the function gives None, and the answer is the one before.
"""
from __future__ import annotations

import re
from typing import NamedTuple, Optional

LONGEST = 120           # 이 꼴들은 짧은 물음이다 / these are short questions


def _whole(shape: "re.Pattern", text: str) -> Optional["re.Match"]:
    """문장 전체가 이 꼴인가. 공백은 하나로 접고 긴 문장은 보지 않는다: 빈칸 꼴 여럿이 공백 140칸에서 7.6초를 되짚었다(QA).
    Whether the whole sentence is of the shape. Blanks are folded to one and a long sentence is not looked at: several blank patterns in a row went back over 140 blanks for 7.6 s."""
    text = re.sub(r"\s+", " ", text or "").strip()
    return shape.fullmatch(text) if len(text) <= LONGEST else None


PERIOD = (r"(?:(?:지난|최근|과거)\s*(?:\d{1,3}\s*(?:시간|일|주일?|개월|달)|한\s*달|주(?!요)|달)(?:\s*(?:동안|간))?|이번\s*(?:주|달)|오늘|어제)"
          r"(?:\s*(?:의|에))?")
_TAIL = (r"(?:\s*(?:은|는|을|를|만|이|가))?(?:\s*(?:목록|리스트|순위))?(?:\s*(?:뭐야|뭐지|뭐예요|무엇인가요|누구야|(?:좀\s*)?(?:보여|알려|찾아|뽑아)\s*(?:줘요?|주세요|줄래요?)))?"
         r"\s*[?？.!~]*\s*")
_VM = r"(?:vms?|가상\s*머신)(?:들)?"
_HOST = r"(?:esxi\s*)?(?:호스트|서버)(?:들)?|esxi"
_KIND = rf"(?P<kind>{_VM}|{_HOST})"
_N = r"(?:\s*(?:상위|top)?\s*(?P<n>\d{1,2})\s*(?:개|대)(?!\s*(?:이상|이하|초과|미만|넘|월)))"
_READY = r"cpu\s*(?:ready|레디|준비)(?:\s*(?:시간|타임|time|%|비율))?"
_LATENCY = r"(?:(?:디스크|스토리지)\s*)?(?:(?:읽기|쓰기)\s*)?(?:지연(?:\s*시간)?|latency|레이턴시)"
_RW_IOPS = r"(?:디스크\s*)?(?:읽기|쓰기)\s*iops"
_IOPS = r"(?:(?:디스크|스토리지|총|전체)\s*)?iops"
_ADJ = r"(?:높은|심한|많은|큰|긴)"

_RANK = re.compile(rf"\s*(?:(?P<when>{PERIOD})\s*)?(?:(?:{_VM}|{_HOST})\s*중(?:에서?|에)?\s*)?(?P<metric>{_READY}|{_LATENCY}|{_RW_IOPS})\s*(?:이|가|은|는)?\s*(?:가장\s*|제일\s*)?"
                   rf"{_ADJ}\s*{_KIND}{_N}{_TAIL}", re.I)
_IOPS_RANK = re.compile(
    rf"\s*(?:{PERIOD}\s*)?(?:(?:{_VM}|{_HOST})\s*중(?:에서?|에)?\s*)?(?:{_IOPS}\s*(?:이|가|은|는)?\s*(?:가장\s*|제일\s*)?{_ADJ}\s*(?P<a>{_VM}|{_HOST})(?:\s*(?:상위|top)?\s*(?P<n1>\d{{1,2}})\s*(?:개|대))"
    rf"|{_IOPS}\s*(?:상위|top)\s*(?P<n2>\d{{1,2}})\s*(?:개|대)?\s*(?:의\s*)?(?P<b>{_VM}|{_HOST})"
    rf"|(?P<c>{_VM}|{_HOST})\s*(?:의\s*)?{_IOPS}\s*(?:상위|top)\s*(?P<n3>\d{{1,2}})\s*(?:개|대)?){_TAIL}", re.I)


def ranking(request: str) -> str:
    """"CPU ready 높은 VM 5개" -> "CPU ready 상위 5개 VM", 아니면 그대로. / The sentence with its rank said, or as it was."""
    m = _whole(_RANK, request or "")
    if not m:
        return request
    metric, host = m["metric"], not re.fullmatch(_VM, m["kind"], re.I)
    if re.search("iops", metric, re.I):
        if host:
            return request                      # the key is a VM's
        metric = ("디스크 읽기" if "읽기" in metric else "디스크 쓰기") + " IOPS"
    elif re.fullmatch(_LATENCY, metric, re.I):
        side = next((w for w in ("읽기", "쓰기") if w in metric), "")
        if host and side:
            return request
        metric = "지연 시간" if host else f"디스크 {side + ' ' if side else ''}지연"
    elif host:
        return request                          # a host's ready is another key: its table stays
    else:
        metric = "CPU ready"
    return f"{m['when'].strip() + ' ' if m['when'] else ''}{metric} 상위 {m['n']}개 {'호스트' if host else 'VM'}"


def iops_rank(request: str) -> int:
    """읽기·쓰기를 말하지 않은 IOPS 순위의 개수, 아니면 0. / How many a ranking by IOPS (read or write not said) asks for, else 0."""
    m = _whole(_IOPS_RANK, request or "")
    return max(1, min(int(m["n1"] or m["n2"] or m["n3"]), 20)) if m else 0


_GIVEN = r"(?:디스크\s*)?(?:할당|프로비저닝)(?:된|한|받은)?\s*(?:디스크\s*)?(?:용량|크기|량)?"
_M = _N.replace("?P<n>", "?:")
_DISK_ALLOC = re.compile(rf"\s*(?:{_VM}\s*(?:의|중(?:에서?|에)?)?\s*)?(?:(?:{_GIVEN}|디스크\s*(?:용량|크기))\s*(?:이|가)?\s*(?:가장\s*|제일\s*)?(?:큰|많은|높은)\s*{_VM}{_M}?|디스크\s*(?:가)?\s*(?:가장\s*|제일\s*)?큰\s*{_VM}{_M}?"
                         rf"|(?:{_GIVEN}|디스크\s*(?:용량|크기))\s*(?:상위|top)\s*\d{{1,2}}\s*(?:개|대)?(?:\s*(?:의\s*)?{_VM})?){_TAIL}", re.I)


def disk_allocation(request: str) -> bool:
    """VM 을 할당된 디스크 크기로 줄 세우는 문장. 그 크기는 vCenter 의 것이다. / VMs ranked by the disk they were given: vCenter's."""
    text = request or ""
    m = _whole(_DISK_ALLOC, text)
    return bool(m and re.search(_VM, text, re.I) and re.search(r"디스크|프로비저닝", text))


_COUNT = r"(?:개수|대수|숫자|(?<!cp)수)"
_MOVED = r"(?:늘었|늘어났|줄었|줄어들었|증가했|감소했|변했|바뀌었)(?:어|나|나요|어요|니|는지|습니까)"
_VM_COUNT = re.compile(
    rf"\s*(?:{PERIOD}\s*)?(?:전체\s*)?{_VM}\s*(?:의\s*)?(?:{_COUNT}\s*(?:의|가|이|는|은)?\s*(?:(?:증감\s*|증가\s*|감소\s*|변화\s*)?(?:추이|추세|그래프)|변화(?:량)?|증감|얼마나\s*{_MOVED}|{_MOVED})"
    rf"|(?:가|이|는|은)?\s*(?:몇\s*(?:대|개)(?:나|가)?|얼마나)\s*{_MOVED}){_TAIL}", re.I)


def vm_count_over_time(request: str) -> bool:
    """"지난달 VM 개수 변화 추이"·"지난달 VM 몇 대 늘었어?". 지표를 읽지 못해 CPU 사용률이 답이었다. / It was answered with CPU usage."""
    text = request or ""
    return bool(_whole(_VM_COUNT, text) and re.search(PERIOD + r"|추이|추세|변화|늘|줄|증", text))


# ---- alerts ------------------------------------------------------------------------------------------------------------------------------
_ALERT = r"(?:알림|알람|경보|경고|얼럿|alerts?|alarms?)(?:들)?"
_LEVEL = r"(?:critical|크리티컬|immediate|warning)"
_OBJ = r"(?:데이터\s*스토어|datastores?|esxi\s*호스트|호스트|esxi|hosts?|vms?|가상\s*머신|클러스터|clusters?)"
_JOSA = r"(?:은|는|을|를|만|이|가|의)?"
_OUT = r"(?:빼고|빼\s*줘|빼|제외하고|제외한|제외|말고|아닌|이외(?:의|에)?|외의|외에|외(?=\s))(?!도)(?:\s*(?:나머지는?|다른|전체|모든|전부))?"
_SHOWN = (r"(?:\s*(?:은|는|을|를|만|이|가|도))?(?:\s*(?:목록|리스트|현황|요약|건수|몇\s*건|몇\s*개))?(?:\s*(?:만|은|는|이|가|을|를))?(?:\s*(?:전부|모두|다|좀))?"
          r"(?:\s*(?:뭐\s*있어|있어요?|있나요?|있니|있는지|이?야|뭐야|요약해\s*(?:줘|주세요)|(?:좀\s*)?(?:보여|알려|확인해|조회해)\s*(?:줘요?|주세요|줄래요?)))?\s*[?？.!~]*\s*")
_OBJS = rf"(?:nsx(?:-t)?|{_OBJ})(?:\s*(?:,|/|와|과|이랑|랑|하고|및)\s*(?:nsx(?:-t)?|{_OBJ}))*"
_BUT = re.compile(rf"\s*(?:(?P<when>{PERIOD})\s*)?(?:"
                  rf"(?P<k1>{_OBJS})\s*(?:관련|쪽)?\s*{_ALERT}\s*{_JOSA}\s*{_OUT}\s*(?:(?P<l1>{_LEVEL})\s*)?(?:(?P<other>{_OBJ})\s*)?(?:{_ALERT})?"
                  rf"|(?P<k2>{_OBJS})\s*{_JOSA}\s*{_OUT}\s*(?:(?P<l2>{_LEVEL})\s*)?(?:(?P<other2>{_OBJ})\s*)?{_ALERT}"
                  rf"|(?P<l3>{_LEVEL}\s*)?{_ALERT}\s*(?:중(?:에서?|에)?|에서)?\s*(?P<k3>{_OBJS})\s*{_JOSA}\s*{_OUT}){_SHOWN}", re.I)
_NSX = re.compile(rf"\s*(?:(?P<when>{PERIOD})\s*)?(?:(?P<l1>{_LEVEL})\s*)?nsx(?:-t)?(?:\s*(?:관련(?:된)?|쪽|의))?\s*(?:(?P<l2>{_LEVEL})\s*)?{_ALERT}{_SHOWN}", re.I)
# "VM 포함 전체 알림": VM 알림만 나왔다. / The VMs' alone came out.
_WITH_ALL = re.compile(rf"\s*(?:(?P<when>{PERIOD})\s*)?(?:{_OBJS}\s*(?:도|을|를)?\s*포함(?:한|해서|하여|하고|된)?\s*(?:전체|모든|전부)\s*{_ALERT}|(?:전체|모든)\s*{_ALERT}\s*{_OBJS}\s*(?:도|을|를)?\s*포함(?:해서|하여|한)?){_SHOWN}", re.I)
_KINDS = ((r"데이터|datastore", "Datastore", "데이터스토어"), (r"호스트|esxi|host", "HostSystem", "호스트"), (r"vm|가상", "VirtualMachine", "VM"),
          (r"클러스터|cluster", "ClusterComputeResource", "클러스터"))


class Pick(NamedTuple):
    """알림을 고르는 조건. / What the alerts are picked by."""
    request: str                    # the sentence left once the condition is read
    without: tuple = ()             # the resource kinds left out, "NSX" for NSX's own
    label: str = ""
    nsx: bool = False


def _kind_of(word: str):
    return next((kind, ko) for rx, kind, ko in _KINDS if re.search(rx, word, re.I))


def alert_pick(request: str) -> Optional[Pick]:
    """"VM 알림 빼고 보여줘"·"NSX 관련 알림 있어?", 아니면 None. / Alerts without one kind, or NSX's; None for any other sentence."""
    text = request or ""
    m = _whole(_WITH_ALL, text)
    if m:
        return Pick(f"{(m['when'] or '').strip()} 알림 보여줘".strip())
    # "VM 알림 빼고 경고만" 의 "경고" 는 심각도다. / The level, not another word for an alert.
    after = re.split(r"빼고|빼\s*줘|제외|말고|아닌|외", text)[-1]
    warned = "WARNING" if "경고" in after else ""             # as the alert list reads it
    m = _whole(_BUT, text)
    if m:
        when = (m["when"] or "").strip()
        level = next((v.strip() for v in (m["l1"], m["l2"], m["l3"]) if v), "") or warned
        out = m["k1"] or m["k2"] or m["k3"]
        kinds = list(dict.fromkeys(("NSX", "NSX") if w.lower().startswith("nsx") else _kind_of(w) for w in re.findall(rf"nsx|{_OBJ}", out, re.I)))
        other = m["other"] or m["other2"]
        rest = " ".join(w for w in (when, level, "알림 보여줘") if w)
        if other:
            # "VM 알림 말고 호스트 알림": 호스트의 알림이다. / Of the other kind only.
            okind, oko = _kind_of(other)
            return None if okind in [k for k, _ in kinds] else Pick(" ".join(w for w in (when, oko, level, "알림 보여줘") if w))
        return Pick(rest, tuple(k for k, _ in kinds), "·".join(ko for _, ko in kinds))
    m = _whole(_NSX, text)
    if m:
        level = (m["l1"] or m["l2"] or "").strip() or warned
        return Pick(" ".join(w for w in ((m["when"] or "").strip(), level, "알림 보여줘") if w), nsx=True)
    return None


_BY_OBJECT = re.compile(rf"\s*(?:(?P<when>{PERIOD})\s*)?{_ALERT}\s*(?:이|가)?\s*(?:가장\s*|제일\s*)?(?:많은|많이\s*(?:발생한|걸린|뜬|난|있는))\s*(?P<kind>객체|대상|오브젝트|{_OBJ})"
                        rf"(?:\s*(?:상위|top)?\s*(?P<n>\d{{1,2}})\s*(?:개|대))?{_TAIL}", re.I)


class ByObject(NamedTuple):
    request: str
    n: int


def alerts_by_object(request: str) -> Optional[ByObject]:
    """"알림이 가장 많은 객체 5개"·"알림 많은 호스트 상위 3개": 객체별 건수다. 심각도 순 알림 5건이었다. / Counts per object; five alerts were listed."""
    m = _whole(_BY_OBJECT, request or "")
    if not m:
        return None
    ko = "대상" if re.fullmatch(r"객체|대상|오브젝트", m["kind"]) else _kind_of(m["kind"])[1]
    return ByObject(f"{(m['when'] or '').strip()} {ko}별 알림 건수".strip(), int(m["n"] or 5))


_THAN = re.compile(rf"\s*(?P<base>지난\s*주|저번\s*주|지난\s*달|저번\s*달|어제)\s*(?:보다|에\s*비해|대비)\s*(?:(?:이번\s*(?:주|달)|오늘|최근)(?:에|엔|에는)?\s*)?{_ALERT}\s*(?:건수|개수|수)?\s*(?:이|가|은|는)?"
                   r"\s*(?:더\s*|많이\s*|얼마나\s*)?(?:늘었|늘어났|줄었|줄어들었|증가했|감소했|많아졌|적어졌)(?:어|나|나요|어요|니|는지|습니까)(?:\s*알려\s*(?:줘|주세요))?\s*[?？.!~]*\s*")


def alerts_than(request: str) -> int:
    """"지난주보다 알림 늘었어?" 가 견주는 날 수(7·30·1), 아니면 0. / The days of the two periods compared, else 0."""
    m = _whole(_THAN, request or "")
    return 0 if not m else 7 if "주" in m["base"] else 30 if "달" in m["base"] else 1


_NAME = r"(?=[A-Za-z0-9._-]*\d)[A-Za-z][A-Za-z0-9._-]*[A-Za-z0-9]"
_CAUSE = re.compile(rf"\s*(?P<name>{_NAME})\s*(?:호스트|서버|vm)?\s*(?:의|에|에서)?\s*(?:(?P<level>{_LEVEL})\s*)?{_ALERT}\s*(?:이|가|의)?\s*(?:뜬\s*|발생한\s*|난\s*)?(?:원인|이유)(?:은|는|이|가|을|를)?"
                    r"\s*(?:뭐야|뭐지|뭐예요|뭔가요|무엇인가요|무엇이야|(?:좀\s*)?(?:알려|찾아)\s*(?:줘요?|주세요))?\s*[?？.!~]*\s*", re.I)


def alert_cause(request: str) -> str:
    """"esx09 critical 알림 원인이 뭐야?" -> "… 왜 떴어?", 아니면 그대로. 그 알림 대신 문서였다. / A document was given for the alert there."""
    m = _whole(_CAUSE, request or "")
    return f"{m['name']} {m['level'] + ' ' if m['level'] else ''}알림 왜 떴어?" if m else request


# ---- Operations itself -----------------------------------------------------------------------------------------------------------------------
_NOT_COLLECTING = re.compile(r"\s*(?:(?:지금|현재)\s*)?(?:(?:데이터\s*)?수집(?:이|을)?\s*(?:안\s*(?:되는|되고\s*있는|하는|된)|못\s*하는|실패한|멈춘|중단된)\s*(?:어댑터|adapter)(?:들)?"
                             r"|(?:어댑터|adapter)(?:들)?\s*(?:중(?:에서?|에)?\s*)?수집\s*(?:안\s*되는|상태|현황)(?:\s*(?:거|것))?)"
                             r"(?:\s*(?:은|는|이|가|을|를))?(?:\s*(?:있어요?|있나요?|있니|어때|뭐야|(?:보여|알려)\s*(?:줘요?|주세요)))?\s*[?？.!~]*\s*", re.I)
_OWN_VERSION = re.compile(r"\s*(?:vcf\s*|aria\s*|vmware\s*aria\s*)?operations\s*(?:의\s*|자체\s*)?(?:버전|version|빌드|노드\s*상태|버전\s*(?:이랑|랑|과|와|하고|및|,)\s*노드(?:의)?\s*상태|노드\s*상태\s*(?:랑|와|하고|및|,)\s*버전)"
                          r"(?:은|는|이|가|을|를)?(?:\s*(?:뭐야|뭐지|몇이야|어때|어떻게\s*돼|(?:보여|알려)\s*(?:줘요?|주세요)))?\s*[?？.!~]*\s*", re.I)


def adapters(request: str) -> bool:
    return bool(_whole(_NOT_COLLECTING, request or ""))


def own_version(request: str) -> bool:
    return bool(_whole(_OWN_VERSION, request or ""))


def total_asked(request: str) -> bool:
    return bool(re.search(r"합계|총합|합산|(?<![가-힣])합(?:은|이|을)?(?![가-힣])", request or ""))


# ---- a count in words ----------------------------------------------------------------------------------------------------------------------------------
_COUNTED = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
_COUNT_WORDS = "|".join(sorted(_COUNTED, key=len, reverse=True))
_TOP_SAID = re.compile(r"(?<![가-힣a-z0-9])(?:탑|톱)\s?(?=\d{1,2}(?![\d.]))", re.I)
_COUNT_SAID = re.compile(rf"(?<![가-힣a-z0-9])(?P<n>{_COUNT_WORDS})\s?(?P<unit>개|대)(?=(?:만|을|를|은|는)?\s?(?:$|[?？.!~]|vm|가상\s?머신|호스트(?!에)|클러스터(?!에)|데이터\s?스토어(?!에)|보여|알려|찾아|뽑아|뭐|목록))", re.I)
_NOT_COUNTED = re.compile(r"빼고|빼\s?줘|제외|말고|이외|외에|외의|아닌|포함")


def counts_in_digits(request: str) -> str:
    """순위의 개수를 숫자로: "탑5" -> "top 5", "다섯개" -> "5개". 읽지 못해 이름 순의 표나 기본 5개였다(159 12-29). 빼거나 더하는 문장과 개수가 둘인 문장은 그대로.
    The count of a ranking as digits; unread, it was a table in name order or the default five. A sentence that leaves out or adds something, or counts twice, stays."""
    text = request or ""
    if len(text) > 300 or _NOT_COUNTED.search(text):
        return request
    if not re.search(r"cpu.*(?:메모리|디스크|네트워크)|(?:메모리|디스크|네트워크).*cpu", text, re.I):
        text = _TOP_SAID.sub("top ", text)      # 자원이 둘이면 한 자원의 순위가 다른 하나를 말없이 버린다 / with two resources one ranking drops the other in silence
    found = [*_COUNT_SAID.finditer(text)]
    if len(found) != 1 or re.search(r"(?:top|상위|하위)\s*\d|\d\s*(?:개|대|건)", text, re.I):
        return text
    m = found[0]
    return f"{text[:m.start()]}{_COUNTED[m['n']]}{m['unit']}{text[m.end():]}"


# ---- the second sweep (158, 12-29) -----------------------------------------------------------------------------------------------------------------
_ASK = r"(?:\s*(?:이|가))?(?:\s*(?:있어요?|있나요?|있니|있었어요?|있었나요?))?"
_HEAVY = r"(?:많이\s*(?:쓰는|쓰고\s*있는|사용하는|사용\s*중인|잡아먹는|먹는))"
_NOW = r"(?:지금|현재)"
_LOAD = re.compile(rf"\s*(?:(?P<when>{PERIOD}|{_NOW})\s*)?(?:(?:{_VM}|{_HOST})\s*중(?:에서?|에)?\s*)?(?:(?P<r1>cpu|메모리)\s*부하\s*(?:이|가)?\s*(?:가장\s*|제일\s*)?(?:높은|심한|많은|큰)"
                   rf"|(?P<net>네트워크|트래픽|대역폭)\s*(?:을|를)?\s*(?:가장\s*|제일\s*)?{_HEAVY}|(?P<lat>{_LATENCY})\s*(?:이|가)?\s*(?:가장\s*|제일\s*)?(?:높은|심한|많은|큰|긴|있는))"
                   rf"\s*(?P<kind>{_VM}|{_HOST})(?:\s*(?:상위|top)?\s*(?P<n>\d{{1,2}})\s*(?:개|대)(?!\s*(?:이상|이하|초과|미만|넘|월)))?{_ASK}{_TAIL}", re.I)
_JUMPED = r"(?:튀는|튄|튀었던|튀었|급증한|급증하는|급등한|치솟은|치솟는|(?:갑자기\s*)?오른|스파이크\s*(?:가\s*)?(?:있는|있었던|난|발생한|친))"
_SPIKE = re.compile(rf"\s*(?:(?P<when>{PERIOD})\s*)?(?:갑자기\s*)?(?P<res>cpu|메모리)\s*(?:사용률\s*)?(?:이|가)?\s*(?:갑자기\s*)?{_JUMPED}\s*(?P<kind>{_VM}|{_HOST})"
                    rf"(?:\s*(?P<n>\d{{1,2}})\s*(?:개|대)(?!\s*(?:이상|이하|초과|미만|넘|월)))?{_ASK}{_TAIL}", re.I)


_SPIKE_TIME = re.compile(rf"\s*(?:(?P<when>{PERIOD})\s*)?(?P<res>cpu|메모리)\s*(?:사용률\s*)?(?:이|가)?\s*(?:갑자기\s*)?{_JUMPED}\s*(?:시간|시각|시점|때|게)(?:\s*(?:은|는|이|가|을|를))?"
                         r"(?:\s*(?:언제(?:야|지|예요|였어)?|(?:알려|보여|찾아)\s*(?:줘요?|주세요)))?\s*[?？.!~]*\s*", re.I)
SPIKED = re.compile(r"튀는|튄|튀었|급증|급등|치솟|스파이크|(?<![가-힣])오른|(?<![a-z])spik", re.I)


def spike_time(request: str) -> str:
    """"CPU 튄 시간 알려줘"(이름은 칸에): 그 대상의 추이를 물은 문장, 아니면 "". 할당된 클럭 한 칸이었다. / That object's trend instead; it was the clock given."""
    m = _whole(_SPIKE_TIME, request or "")
    return "" if not m else f"{(m['when'] or '지난 24시간').strip()} {'CPU' if m['res'].lower() == 'cpu' else '메모리'} 사용률 추이"


class Rank(NamedTuple):
    """순위로 다시 읽은 문장과, 물은 말과 다른 것을 말할 한 줄. / The ranking asked instead, and the line on how it differs from what was asked."""
    request: str
    note: str = ""


def load_rank(request: str) -> Optional[Rank]:
    """"CPU 부하 심한 VM"·"네트워크 많이 쓰는 VM"·"디스크 지연 높은 VM"·"CPU 튀는 VM 있어?" 를 순위로, 아니면 None. 할당된 클럭이나 이름 순의 표였다.
    As a ranking, else None: the clock each VM is given, or a table in name order, was the answer."""
    text = counts_in_digits(request or "")
    m, note = _whole(_LOAD, text), ""
    if m:
        host = not re.fullmatch(_VM, m["kind"], re.I)
        if m["r1"]:
            metric = "CPU 사용률" if m["r1"].lower() == "cpu" else "메모리 사용률"
        elif m["net"]:
            metric = "네트워크 사용량"
        else:
            side = next((w for w in ("읽기", "쓰기") if w in m["lat"]), "")
            if host and side:
                return None
            metric = "지연 시간" if host else f"디스크 {side + ' ' if side else ''}지연"
    else:
        m = _whole(_SPIKE, text)
        if not m:
            return None
        grew = re.search(r"급증|치솟|오른", text)
        if grew and (m["res"].lower() != "cpu" or re.search(r"사용률", text)):
            return None                             # 변화량 순위가 이미 답한다 / the ranking by growth answers it already
        host = not re.fullmatch(_VM, m["kind"], re.I)
        metric = "CPU 사용률" if m["res"].lower() == "cpu" else "메모리 사용률"
        if grew:
            # 맨 "CPU 급증한 VM" 도 "CPU 사용률 급증한 VM" 의 변화량 순위로. / A bare "CPU 급증한" is that same ranking by growth.
            return Rank(f"{m['when'].strip() + ' ' if m['when'] else ''}CPU 사용률 급증한 {'호스트' if host else 'VM'} {m['n'] or 5}개")
        note = f"갑자기 튄 것을 찾은 것이 아니라 {metric}이 높은 순서입니다(ranked by usage, spikes not searched)."
    return Rank(f"{m['when'].strip() + ' ' if m['when'] else ''}{metric} 상위 {m['n'] or 5}개 {'호스트' if host else 'VM'}", note)


# ---- the third sweep (159, 12-29): short plain sentences -------------------------------------------------------------------------------------------------
_CLUSTER = r"(?:클러스터|clusters?)(?:들)?"
_ANY = rf"(?:{_VM}|{_HOST}|{_CLUSTER})"
_USED = r"(?:\s*(?:사용률|사용율|사용량|usage))?"
_ONE = r"(?:거|것|곳|데)"                      # "호스트 CPU 제일 높은 거": the kind was said first
_TIMES = r"(?:\s*(?P<n>\d{1,2})\s*(?:개|대)(?!\s*(?:이상|이하|초과|미만|넘|월)))?"
_TOP_N = r"(?:top|상위)\s*(?P<n>\d{1,2})\s*(?:개|대)?"
_FIRST = rf"\s*(?:(?P<when>{PERIOD}|{_NOW})\s*)?"
_TOPPED = (re.compile(rf"{_FIRST}(?P<res>cpu|메모리){_USED}\s*{_TOP_N}\s*(?P<kind>{_ANY}){_TAIL}", re.I),
           re.compile(rf"{_FIRST}(?P<kind>{_ANY})\s*(?:의\s*|중(?:에서?|에)?\s*)?(?P<res>cpu|메모리){_USED}\s*{_TOP_N}{_TAIL}", re.I))
_KIND_FIRST = re.compile(rf"{_FIRST}(?P<kind>{_ANY})\s*(?:의\s*|중(?:에서?|에)?\s*)?(?P<res>cpu){_USED}\s*(?:이|가|을|를)?\s*(?:가장\s*|제일\s*)?"
                         rf"(?:높은|많은|{_HEAVY}|(?P<low>낮은|적은|적게\s*(?:쓰는|사용하는)))\s*{_ONE}{_TIMES}{_ASK}{_TAIL}", re.I)
_LIMIT = r"(?P<pct>\d{1,3}(?:\.\d{1,2})?)\s*(?:%|퍼센트|프로)\s*(?:를|을|이|가)?\s*(?:(?P<over>넘는|넘은|넘어가는|넘고\s*있는|초과(?:인|하는|한|된)?)|(?P<from>이상(?:인|쓰는|사용하는)?)|(?P<under>미만(?:인)?)|(?P<upto>이하(?:인)?))"
_COUNT_ASKED = r"(?P<many>\s*(?:이|은|는)?\s*몇\s*(?:대|개)(?:야|지|예요|인가요|나\s*(?:돼|있어요?))?)?"
_PAST_LIMIT = (re.compile(rf"{_FIRST}(?P<res>cpu)\s*(?:이|가)?\s*{_LIMIT}\s*(?P<kind>{_ANY}){_COUNT_ASKED}{_ASK}{_TAIL}", re.I),
               re.compile(rf"{_FIRST}(?P<kind>{_ANY})\s*(?:의\s*|중(?:에서?|에)?\s*)?(?P<res>cpu){_USED}\s*(?:이|가)?\s*{_LIMIT}\s*{_ONE}{_COUNT_ASKED}{_ASK}{_TAIL}", re.I))
_DISK_HEAVY = re.compile(rf"\s*(?:{_NOW}\s*)?(?:{_VM}\s*중(?:에서?|에)?\s*)?디스크\s*(?P<space>공간|용량)?\s*(?:을|를)?\s*(?:가장\s*|제일\s*)?{_HEAVY}\s*{_VM}\s*(?:상위|top)?{_TIMES}{_ASK}{_TAIL}", re.I)


_WRITTEN = re.compile(rf"(?:(?:{PERIOD}|{_NOW}) )?(?:CPU 사용률|메모리 사용률|디스크 사용량) (?:상위|하위) \d{{1,2}}개 (?:VM|호스트|클러스터)")
HIGH_OR_LOW = re.compile(r"심한|심하|높|낮|많|적은|적게|바쁜|한가한")


def short_rank(request: str, n: int = 0) -> Optional[Rank]:
    """"CPU 탑5 VM"·"호스트 CPU 제일 높은 거"·"CPU 90% 넘는 VM"·"디스크 많이 쓰는 VM 다섯개" 를 순위·조건으로 읽는 문장으로, 아니면 None. 할당된 클럭이나 이름 순의 표였다(159 12-29).
    n: 문장에 개수가 없을 때 부르는 쪽이 준 개수. / As the ranking or threshold they ask, else None; n is the caller's count when none is said."""
    text = counts_in_digits(request or "")
    if _WRITTEN.fullmatch(text):
        return None                             # 이 함수가 쓴 문장이다 / the sentence this function writes

    def kind(m) -> str:
        return "VM" if re.fullmatch(_VM, m["kind"], re.I) else "클러스터" if re.fullmatch(_CLUSTER, m["kind"], re.I) else "호스트"

    def when(m) -> str:
        return m["when"].strip() + " " if m["when"] else ""
    asked = n if 0 < n <= 20 else 5
    m = next((m for m in (_whole(p, text) for p in _TOPPED) if m), None) or _whole(_KIND_FIRST, text)
    if m:
        metric = "CPU 사용률" if m["res"].lower() == "cpu" else "메모리 사용률"
        return Rank(f"{when(m)}{metric} {'하위' if m.groupdict().get('low') else '상위'} {m['n'] or asked}개 {kind(m)}")
    m = next((m for m in (_whole(p, text) for p in _PAST_LIMIT) if m), None)
    if m:
        side = "초과" if m["over"] else "이상" if m["from"] else "미만" if m["under"] else "이하"
        return Rank(f"{when(m)}CPU 사용률 {m['pct']}% {side} {kind(m)}{' 몇 대' if m['many'] else ''}")
    m = _whole(_DISK_HEAVY, text)
    if m:
        return Rank(f"디스크 사용량 상위 {m['n'] or asked}개 VM", "" if m["space"] else "디스크에 쓰고 있는 용량(GB)의 순서입니다. 읽기·쓰기 양(I/O)의 순서가 아닙니다(by space used, not I/O).")
    return None


_TOPPED_ALONE = re.compile(rf"{_FIRST}(?:cpu|메모리){_USED}\s*{_TOP_N}{_TAIL}", re.I)


def topped_without_kind(request: str) -> bool:
    """"CPU 탑5": 무엇의 순위인지 말하지 않았다. "CPU 사용률 TOP 5" 는 되물었는데 이 꼴은 못 찾았다고 했다(159 12-29). / A ranking of no kind, asked back as "CPU 사용률 TOP 5" is; it was not found."""
    return bool(_whole(_TOPPED_ALONE, counts_in_digits(request or "")))


def usage_field(metric: str, ranked: str = "CPU 사용률") -> bool:
    """metric 칸이 비었거나 순위와 같은 것을 말하는가: "CPU ready" 를 준 부름을 사용률로 답하지 않게. / Whether the metric field is empty or says the ranked usage itself."""
    word = {"C": "cpu", "메": r"메모리|memory|mem", "디": r"디스크|disk"}[re.sub(r"^.*?(?=CPU|메모리|디스크)", "", ranked)[0]]
    return not (metric or "").strip() or bool(re.fullmatch(rf"\s*(?:{word})(?:\s*(?:space\s*)?(?:사용률|사용율|사용량|사용|usage|utili[sz]ation|used))?(?:\s*(?:%|percent))?\s*", metric, re.I))


# 카탈로그의 낱말이 CPU 하나만 남았을 때 사용률로 읽어도 되는 문장의 낱말들. 여기 없는 낱말(예약·제한·클럭·개수·정보 …)이 있으면 전처럼.
# The words of a sentence whose bare "CPU" is its usage. With any other (reservation, limit, clock, count …) the catalog's pick stays.
_JOSA_ANY = r"(?:들)?(?:은|는|이|가|을|를|의|도|만|와|과|랑|이랑|에|에서|으로|로)?"
_USAGE_WORDS = re.compile(
    rf"(?:cpu|메모리|{_ANY}|부하|지금|현재|오늘|어제|아침|오전|오후|저녁|새벽|제일|가장|많이|적게|거의|곧|\d{{1,3}}(?:\.\d+)?(?:%|퍼센트|프로|개|대)|(?:top|상위|하위)(?:\d{{1,2}})?|\d{{1,2}}|중|순|순서|순위|목록|리스트|전체|모든|전부|모두|다|좀|및|나머지|다른"
    rf"|{_ONE}){_JOSA_ANY}"
    r"|(?:높|낮|많|적|심하|심한|심할|심해|크|큰|바쁜|한가한|쓰|쓴|안|사용하|먹|잡아먹|넘|초과|이상|이하|미만|인)(?:은|는|을|지|한|하는|인|거나|게|고|던)?|않는|않은|아닌|없는|있는|있어요?|있나요?"
    r"|빼고|빼|말고|제외|제외하고|제외한|포함|포함한|포함해서|포함하여|알려줘요?|알려주세요|알려|보여줘요?|보여주세요|보여|줘|주세요|얼마야|얼마|어때|뭐야|몇|몇대야?|대야?|[·,/&+?？.!~]+", re.I)


def bare_cpu_is_usage(request: str, name: str = "") -> bool:
    """맨 "CPU" 를 사용률로 읽어도 되는 문장인가. / Whether a bare "CPU" here is the usage."""
    text = re.sub(r"\s+", " ", counts_in_digits(request or "")).strip()
    if len(text) > LONGEST or re.search(r"cpu\s*(?:가|이|를)?\s*\d+\s*개", text, re.I):
        return False                            # "CPU 4개 이상 VM": the count given / 구성한 개수다
    for said in sorted({w for w in (name, name.split(".")[0]) if w}, key=len, reverse=True):
        text = re.sub(re.escape(said), " ", text, flags=re.I)
    if name:
        text = re.sub(rf"(?<![가-힣]){_THAT}\s*(?:vm|가상\s*머신|호스트|서버)(?![a-z])", " ", text, flags=re.I)         # "그 VM CPU 어때?" + 이름: 클럭이 나갔다 / the clock was the answer
    text = re.sub(r"(%|퍼센트|[?？.!~,·/]+)(?=[가-힣a-z])", r"\1 ", re.sub(r"(?<=\d)\s+(?=%|퍼센트|프로|개|대)", "", text), flags=re.I)
    return all(_USAGE_WORDS.fullmatch(w.strip("?？.!~,")) for w in text.split() if w.strip("?？.!~,"))


_THAT = r"(?:이|그|저|해당|방금\s*(?:그|본)?)"
_POINTED = re.compile(rf"\s*(?:{PERIOD}\s*)?{_THAT}\s*(?P<kind>vm|가상\s*머신|호스트|서버)(?:\s*(?:의|은|는))?\s*(?:{PERIOD}\s*)?(?:cpu|메모리|디스크|네트워크)\s*(?:사용률|사용량|사용|ready|지연)?(?:\s*(?:은|는|이|가))?"
                      rf"\s*(?:{PERIOD}\s*)?(?:(?:추이|추세|그래프|변화)(?:는|은|를)?)?\s*(?:얼마(?:야|나|예요)?|어때|몇\s*%?\s*야)?{_TAIL}", re.I)


def points_at(request: str) -> str:
    """"이 VM CPU 사용률은?" 의 종류 낱말, 아니면 "". 이름이 없는데 VM 128개의 표였다. "이 VM 들" 은 아니다. / The kind pointed at with no name, else ""."""
    m = _whole(_POINTED, request or "")
    return "" if not m else "VM" if re.fullmatch(_VM, m["kind"], re.I) else "호스트"


_THERE = re.compile(rf"\s*(?:거기|저기|그쪽|그곳)(?:에서?|에는|는|엔)?\s*(?:{_LEVEL}\s*)?{_ALERT}{_SHOWN}", re.I)


POINTER_NAME = re.compile(rf"\s*{_THAT}\s*(?:vm|가상\s*머신|호스트|서버)\s*", re.I)


def names_no_vm(request: str, name: str = "") -> bool:
    """가리키기만 하고 이름은 없는 VM 물음인가: 어느 VM 인지 게이트웨이가 알면 이름을 채운다. / Points at a VM and names none: the gateway fills the name in where it knows which."""
    return (not (name or "").strip() or bool(POINTER_NAME.fullmatch(name))) and points_at(request) == "VM"


def there(request: str) -> bool:
    return bool(_whole(_THERE, request or ""))


_NAMED = r"(?=[A-Za-z0-9._]*-)[A-Za-z][A-Za-z0-9._-]*[A-Za-z0-9]"             # "bvx-mcp": a name with no digit
_AT_HOUR = re.compile(rf"\s*(?:(?P<n1>{_NAME}|{_NAMED})\s*(?:의|에서|은|는)?\s*)?(?P<at>(?:어제|오늘|그제|그저께)\s*(?:오전|오후|아침|저녁|밤|새벽)?\s*\d{{1,2}}\s*시(?:\s*(?:쯤|경|정각))?)(?:\s*(?:에|의|에는))?\s*"
                      rf"(?:(?P<n2>{_NAME}|{_NAMED})\s*(?:의|에서|은|는)?\s*)?(?:(?:cpu|메모리|디스크|네트워크)\s*(?:사용률|사용량|ready|지연)?(?:\s*(?:은|는|이|가|을|를))?)?"
                      r"\s*(?:얼마(?:였어|였나요|였지|였어요|야|나\s*됐어)?|어땠어|몇\s*%?\s*(?:였어|야))?(?:\s*(?:알려|보여)\s*(?:줘요?|주세요))?\s*[?？.!~]*\s*(?:(?:cpu|메모리|memory|디스크|disk|네트워크|network)\s*(?:사용률|사용량|usage|ready|지연)?\s*)?", re.I)        # the metric field, joined


def at_hour(request: str) -> str:
    """"어제 오후 3시에 esx10 CPU 얼마였어?" 의 때 대목, 아니면 "". "부터·이후" 가 있으면 문장이 이 꼴이 아니다. / The words of the hour; none with a "since"."""
    m = _whole(_AT_HOUR, request or "")
    return m["at"] if m and not (m["n1"] and m["n2"]) else ""


_WORDED = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10, "열한": 11, "열두": 12}
_WORD_HOURS = re.compile(rf"(?<![가-힣])(?P<head>지난|최근|과거)\s*(?P<n>{'|'.join(sorted(_WORDED, key=len, reverse=True))})\s*시간(?=$|[\s,.?!]|동안|간(?!격)|의|에)"
                         r"(?!\s*(?:간|동안|의|에)?\s*(?:단위|간격|마다|씩|주기|말고|빼고|빼|제외|이외|외|반|이상|넘|초과|이전|전|대비|보다|비해|비하|비교|포함))")
_EN_WORDED = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_EN_HOURS = re.compile(rf"(?<![a-z-])(?P<head>last|past)\s+(?:(?P<n>{'|'.join(_EN_WORDED)})\s+hours?|hour)(?![a-z-]|\s+(?:of|before)(?![a-z]))", re.I)
_EN_TURNED = re.compile(r"(?<![a-z])(?:except|excluding|without|not|before|until|than|vs|versus|every|each)\s+(?:(?:in|for|from)\s+)?(?:the\s+)?$", re.I)


def in_digits(request: str) -> str:
    """"지난 한 시간" -> "지난 1시간", "last hour" -> "last 1 hour": 숫자로 쓴 것과 같게 읽히게. 하나일 때만, 따옴표 안이 아닐 때만. 버리고 전체를 냈다(158 12-29).
    So that a length in words is read as the digits are; only when one is said and not inside quotes. It was dropped and everything given."""
    text = request or ""
    found = [*_WORD_HOURS.finditer(text), *_EN_HOURS.finditer(text)]
    if len(text) > 300 or len(found) != 1 or len(re.findall(r"['\"“”‘’`]", text[:found[0].start()])) % 2:
        return request
    m = found[0]
    if re.search(r"시간|(?<![a-z])hours?(?![a-z])", text[:m.start()] + " " + text[m.end():], re.I):
        return request                          # two lengths said, or hours of a day / 때가 둘이다
    if m.re is _EN_HOURS:
        if _EN_TURNED.search(text[:m.start()]):
            return request
        said = f"{m['head']} {_EN_WORDED[m['n'].lower()] if m['n'] else 1} hours"
    else:
        said = f"{m['head']} {_WORDED[m['n']]}시간"
    return text[:m.start()] + said + text[m.end():]


_FINE = re.compile(rf"\s*(?P<name>{_NAME}|(?=[A-Za-z0-9._]*-)[A-Za-z][A-Za-z0-9._-]*[A-Za-z0-9])\s*(?:은|는|이|가|의)?\s*(?:지금\s*|현재\s*)?(?:상태(?:는|가)?\s*)?"
                   r"(?:괜찮아요?|괜찮나요?|괜찮은가요|괜찮니|문제\s*없어요?|문제\s*없나요?)\s*[?？.!~]*\s*", re.I)


def fine(request: str) -> str:
    """"esx10 괜찮아?" 의 이름, 아니면 "". / The name, else ""."""
    m = _whole(_FINE, request or "")
    return m["name"] if m else ""


def temperature_asked(request: str) -> bool:
    """GPU 를 말하지 않은 온도. / A temperature, the GPU not said."""
    return bool(re.search(r"온도|(?<![a-z])temperatures?(?![a-z])", request or "", re.I)) and not re.search(r"gpu|지피유|그래픽", request or "", re.I)


# ---- certificates (QA of 8b5bd0b7) -------------------------------------------------------------------------------------------------------------------
_CERT = r"(?:(?:tls|ssl)\s*)?(?:인증서|certificate)"
_CERT_NAMED = re.compile(rf"\s*(?P<name>{_NAME}|(?=[A-Za-z0-9._]*-)[A-Za-z][A-Za-z0-9._-]*[A-Za-z0-9])\s*(?:의)?\s*{_CERT}\s*(?:의|은|는|이|가)?\s*"
                         r"(?:만료일?|만료\s*(?:날짜|기한|시점|예정일)|유효\s*기간|(?:이|가)?\s*언제\s*(?:까지|만료\s*(?:돼|되나요?|되지|됩니까|예정이야))|(?:이|가)?\s*만료\s*(?:됐|되었)(?:어요?|나요?|니|는지|습니까))(?:\s*(?:은|는|이|가|을|를))?"
                         r"\s*(?:언제(?:야|까지야|지|예요|인가요)?|며칠\s*남았(?:어|나|나요|어요)|(?:알려|보여|확인해)\s*(?:줘요?|주세요))?\s*[?？.!~]*\s*", re.I)
_CERT_GONE = re.compile(rf"\s*(?:지금\s*|현재\s*)?(?:이미\s*)?만료(?:된|됐던|되었던)\s*(?:vcenter|nsx|esxi?|sddc)?\s*{_CERT}(?:\s*(?:은|는|이|가|을|를|만))?(?:\s*(?:목록|리스트|개수|수))?"
                        r"(?:\s*(?:있어요?|있나요?|있니|있는지|몇\s*개(?:야|지|나|예요|인가요|\s*있어)?|뭐야|(?:알려|보여|찾아|확인해)\s*(?:줘요?|주세요)))*\s*[?？.!~]*\s*|\s*(?:(?:show|list)\s+(?:me\s+)?)?(?:the\s+)?expired\s+(?:cert(?:ificate)?s?)\s*[?.!]*\s*", re.I)


def certificate_of(request: str) -> str:
    """"ks-vcs9-mgmt 인증서 만료일" 의 이름, 아니면 "". 이름을 빼라는 문장이나 둘을 말한 문장은 이 꼴이 아니다. / The name; no sentence that leaves it out or names two."""
    m = _whole(_CERT_NAMED, request or "")
    return m["name"] if m else ""


def certificates_expired(request: str) -> bool:
    """이미 만료된 것만 물었는가. "만료됐거나 곧 만료될" 은 아니다. / Only those already expired; "expired or soon to" is not."""
    return bool(_whole(_CERT_GONE, request or ""))


# ---- one host's or cluster's objects in a catalogue table ----------------------------------------------------------------------------------------------
_USE = r"(?:cpu|메모리|디스크|네트워크)(?:\s*(?:사용률|사용량|사용|ready|지연))?"
_PLACE = re.compile(rf"\s*(?P<name>{_NAME}|{_NAMED})\s*(?:호스트|클러스터)?\s*(?:의|에서|에\s*(?:있는|올라간|올라가\s*있는|떠\s*있는|속한))?\s*(?:전체\s*|모든\s*)?(?:{_VM}|호스트(?:들)?)\s*(?:의\s*)?"
                    rf"(?:(?:목록|리스트)\s*(?:이랑|랑|과|와|하고|및|,)?\s*)?{_USE}(?:\s*(?:이랑|랑|과|와|하고|및|,)\s*{_USE})*{_TAIL}", re.I)


def place(request: str) -> str:
    """"esx08 (에 있는) VM 목록이랑 메모리 사용률" 의 이름, 아니면 "". "esx10 VM 말고"·"esx10 으로 옮길 VM" 은 그 안의 것이 아니다. / The host or cluster the VMs are of, else ""."""
    m = _whole(_PLACE, request or "")
    return m["name"] if m else ""
