"""The VMs of a creation period as one value: whose period, power states, bounds, snapshots, order, how many, a list or a count, the place (#1195).

"꺼진 것만" under "9월에 VM 몇 대 생성됐어?" was put into that sentence's words, and what came out was another question: the power summary of all 188 VMs.
Under "이번 달 VM 생성 현황 > 꺼진 것만" the next "켜진 것만" stood beside "꺼진" and gave those that are off (review of 98b2ec94). A follow-up
now changes the value, and the value is what is listed. It is written out as a sentence only to be remembered -- the ledger and "나머지" keep a
sentence -- and in one form, which `parse` reads back as the same value (tests/test_period_scope_1195.py goes through every shape).
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import FrozenSet, List, NamedTuple, Optional, Tuple

from . import snapshot_ask, subject_by, vm_age, vm_conditions, vm_counts, vm_dropped, vm_scope
from .vm_scope import KINDS, Scope

_VM = snapshot_ask._VM
# "현재 가동 중인 것들만": read by the lists of a place, and dropped without a word once a period was asked for with it.
_RUNNING = re.compile(rf"(?P<of>^\s*|(?:중(?:에서?)?|가운데(?:서)?|{_VM}|만든|만들어진|생성된|생성한|추가된|에서|에\s*있는|의)\s+)(?:(?:현재|지금)\s*)?(?:가동|실행|작동|동작)\s*중인\s*(?=(?:것|거|게|애|{_VM}))", re.I)      # not "백업 실행 중인 VM"
_OF_THEM_LEFT = re.compile(rf"\s*(?:중(?:에서?)?|가운데(?:서)?)\s+(?:것|거|{_VM})(?:들)?(?:만)?\s*$", re.I)
_COUNT = re.compile(r"몇\s*(?:개|대)|개수|대수|건수|(?<=생성)\s+수(?![가-힣])|(?<=vm)\s*수(?![가-힣])|(?<![a-z])how\s+many(?![a-z])", re.I)
# How many to show; "CPU 8개 이상" is a size, which `vm_counts._bounds` takes out first, and what it does not read is no number of rows either.
_FEW = re.compile(r"(?:(?<![가-힣])(?:상위|위에서(?:부터)?)\s*)?(?<![\w.])(\d{1,3})\s*(?:개|대)(?:만)?(?![가-힣])(?!\s*(?:이상|이하|초과|미만|이내|넘|보다|or\s))")
_STATE = re.compile(r"(?:전원\s*(?:이|은)?\s*)?(?:안\s*)?(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는)(?:\s*상태(?:인|의)?)?", re.I)
# "30일 이상 꺼진 VM", "이번 달 꺼진 VM 생성 현황": the time in front of the state is, or may be, the state's.
_TIME_OF_IT = re.compile(rf"(?:{snapshot_ask._TIME_SAID.pattern}|이상|넘게|동안|전에|이후|부터|까지|최근)\s*(?:에|에만|에도|도|간)?\s*$", re.I)
_WORDS = {frozenset(("poweredon",)): "켜진", frozenset(("poweredoff",)): "꺼진", frozenset(("suspended",)): "일시 중지된",
          frozenset(("poweredoff", "suspended")): "안 켜진", frozenset(("poweredon", "suspended")): "안 꺼진"}
_ORDER_WORDS = {"memory_GiB desc": "메모리 큰 순", "memory_GiB asc": "메모리 작은 순", "cpu_count desc": "CPU 많은 순", "cpu_count asc": "CPU 적은 순", "used_GB desc": "디스크 큰 순",
                "used_GB asc": "디스크 작은 순", "name asc": "이름순", "name desc": "이름 역순", "created asc": "오래된 순", "created desc": "최신순"}
_ASK = {want: (vm_conditions.vms_asked(text) or (None, ""))[0] for want, text in ((vm_counts.LIST, "VM 목록"), (vm_counts.COUNT, "VM 몇 대야?"))}


def _state_of(text: str) -> Optional[Tuple[Optional[FrozenSet[str]], str]]:
    """(the power states of the VMs, the text without them), None where they are not read or their time may be the period."""
    said = vm_conditions.power_asked(text)
    if said == vm_conditions.STATE_UNREAD:
        return None
    found = list(_STATE.finditer(text))
    if isinstance(said, frozenset) and not found:          # "일시 중지된"
        return said, vm_conditions._without_read_states(text)
    if len(found) > 1 or any(_TIME_OF_IT.search(text[:m.start()]) for m in found):
        return None
    if not found:
        return None if said is not None else (None, text)
    m = found[0]
    one = "poweredoff" if "꺼" in m.group(0) else "poweredon"
    # "작년에 만든 안 꺼진 VM": power_asked reads the "안" behind some words only.
    states = said if isinstance(said, frozenset) else vm_conditions._EVERY_STATE - {one} if re.search(r"안\s*[꺼켜]", m.group(0)) else frozenset((one,))
    return states, f"{text[:m.start()]} {text[m.end():]}"


_PLACE_BEHIND = re.compile(rf"(?P<vms>[^\s].*?{_VM})\s*(?:들\s*)?(?:(?:중(?:에서?)?|가운데(?:서)?)\s+)?(?P<place>[A-Za-z0-9][\w.-]*)\s*(?P<kind>클러스터|호스트|데이터\s*스토어|폴더|리소스\s*풀)?"
                           rf"(?:\s*(?:에\s*(?:있는|올라간|도는)|에서\s*(?:도는|돌고\s*있는)|의)\s*(?:것|거|{_VM})(?:들)?(?:만)?|\s*만)\s*(?:(?:좀\s*)?(?:보여|알려)\s*(?:줘요?|주세요))?\s*[?.!~]*", re.I)
# "스냅샷 있는 만든 지 6개월 넘은 VM": the period stands beside the VMs, and is theirs. It was read as the snapshots' age, and there was none that old.
_WITH_SNAPSHOTS = re.compile(rf"(?P<snap>스냅샷\s*(?:이|가)?\s*(?:있는|가진|존재하는|없는))\s+(?P<vms>[^스]*{_VM})(?P<rest>.*)", re.I)


def running(request: str) -> str:
    """"현재 가동 중인 것들만" as "켜진 것들만", of a sentence as the user wrote it and only where it names a place: of the whole vCenter another table picks by it. Not of one
    written out here, where "실행 중인" is what of "백업 실행 중인" was not read."""
    return _RUNNING.sub(r"\g<of>켜진 ", request or "")


def parse(request: str, now: datetime, behind: bool = True) -> Optional[Scope]:
    """The value of a sentence about the VMs made in a period, None for any other -- and where a word of time, a state or an order in it is not read."""
    text = vm_age.as_they_are(vm_scope.in_columns(request))
    if not text or len(text) > 200 or "추가된" in text and vm_scope.of_no_value(text):
        return None                                        # "prod 리소스 풀의 올해 추가된 VM": the pools' table reads the pool, and this the period only
    there = _PLACE_BEHIND.fullmatch(text) if behind else None
    there = there if there and vm_scope._is_a_name(there.group("place"), text) else None
    two = there is not None and vm_scope.of_no_value(there.group("vms"))      # "dev 리소스 풀에 있는 … VM 중 rainbow-cluster 에 있는 것": taken by the second, the pool went
    if there:
        text = f"{there.group('place')} {there.group('kind') or ''} 의 {there.group('vms')}"                 # "작년에 만든 VM 중 esx08 에 있는 것"
        text = " ".join(text.replace(f"{there.group('kind')} 의", f"{there.group('kind')}의").split())
    first = _WITH_SNAPSHOTS.fullmatch(text)
    if first and vm_age.read(first.group("vms"), now).ask is not None:
        text = f"{first.group('vms')} 중 {first.group('snap')} 것 {first.group('rest')}".strip()
    body = text
    found, place, kind = vm_scope._PLACE.match(text), "", ""
    if found and not two and not found.group("whole") and (found.group("joint") or any(found.group(k) for k in KINDS)) and vm_scope._is_a_name(found.group("place"), f"{found.group('place')} 의"):        # a second name behind the VMs ("… 중 pg-vlan-101 에 연결된 것") took it away
        place, kind, text = found.group("place"), next((key for key in KINDS if found.group(key)), ""), found.group("rest").strip()
        body = text
    text = vm_scope._written_as_order(" ".join(vm_scope._MANY_OF_THEM.sub(lambda m: f" {m.group('large')} 순", text).split()))
    if len(list(vm_scope._ORDER.finditer(text))) > 1 or vm_scope._AN_ORDER.search(vm_scope._ORDER.sub(" ", text)):
        return None
    by, snaps = vm_scope.order(text), vm_scope._THEN_SNAPSHOTS.search(text)
    text = vm_scope._ORDER.sub(" ", vm_scope._THEN_SNAPSHOTS.sub(r"\g<vms> ", text))
    bounds, text = vm_scope.sizes(text.lower())
    many = _FEW.search(text)
    text = f"{text[:many.start()]} {text[many.end():]}" if many else text
    then = _then_switched(text, now)
    if then:
        text = f"{text[:then.start('when')]}{text[then.end('when'):]}"
    state = _state_of(text)
    if state is None:
        return None
    rest = " ".join(re.sub(r"\s인(?=\s)", " ", state[1]).split())
    read = vm_age.read(rest, now)
    if read.ask is None and state[0] is not None:          # "최근 만든 VM 중 켜져 있는 거": without the state, "… 중 거" is no sentence of the VMs
        rest = _OF_THEM_LEFT.sub("", rest)
        read = vm_age.read(rest, now)
        by = by or "created desc"                          # as `changed` has them, which read "… 중 켜진 것만" before
    if read.ask is None and place:
        read = _lately_among(rest, now) or read
    if read.ask is None or not read.ask.picks or read.elsewhere:
        return None
    unread = [] if read.whole else _not_read(re.sub(rf"({_VM})\s*\d{{1,3}}\s*(?:개|대)(?=\s*(?:중|가운데))", r"\1", body, flags=re.I), Applied(states=state[0] is not None, place=place))
    unread = unread if any(not vm_scope.sizes(w.lower())[0] for w in unread) else []        # a size alone, written back, would be read: it stays the words beside the period
    beside = "" if read.whole else ", ".join(unread) or re.sub(r"^(?:이고|이면서|이며)(?:\s+|$)", "", vm_age.beside(rest, now))     # what joined a size that is read and taken out
    beside = then.group("when") if then else beside or vm_conditions.version_words(body)      # "메모리 16GB 이상 vmx-21": beside a size nothing was said of the version
    ask = _ASK[vm_counts.COUNT if _COUNT.search(rest) else vm_counts.LIST]
    return Scope(place, kind, True, state[0], ask, tuple(bounds.values()), bool(snaps.group("some")) if snaps else None, "", body, joined=bool(place), order=by,
                 made=read.ask._replace(order=""), few=int(many.group(1)) if many else 0, beside=beside, whole_read=read.whole)


def _then_switched(text: str, now: datetime) -> Optional["re.Match[str]"]:
    """"오늘" of "최근 만든 VM 중 오늘 켜진 거": when they were switched on, which no list has."""
    then = vm_age._SWITCHED_THEN.fullmatch(text)
    return then if then and vm_age._TIME_SAID.fullmatch(then.group("when")) and vm_age.asked(then.group("vms"), now) is not None else None


def _lately_among(rest: str, now: datetime) -> Optional[vm_age.Reading]:
    """"최근 만든 VM 중 pg-vlan-101 에 연결된 것" of a place: the thirty days, where nothing but conditions stands behind them. Not read, the place went with them: all 17 of the
    vCenter for the four on esx08, and every VM on it for "… 중 rhel 인 것"."""
    them = _OF_THEM.search(rest)
    vms = rest[:them.start()] + re.match(_VM, rest[them.start():], re.I).group(0) if them and them.group("what") else ""
    if not vm_age.with_no_length(vms):
        return None
    left, pieces = them.group("what"), _not_read(rest, Applied())
    if any(re.search(r"(?<![a-z])tools|툴즈", piece, re.I) for piece in pieces):
        return None                                        # the Tools' own table picks by it, by the host and by the thirty days: one VM, for which these would be four
    for piece in pieces:
        left = left.replace(piece, " ")
    return vm_age.Reading(vm_age._thirty(now)) if vm_age._LATELY_MADE.fullmatch(f"{vms} {re.sub(r'(?<![가-힣])(?:것|거)', ' ', left).strip()}".strip()) else None


def asked(request: str, now: datetime) -> Optional[Scope]:
    """That value where the sweep of creation dates cannot answer it: beside a place, a bound, snapshots, an order by another column, a count by power. The
    rest is that sweep's, with its own table."""
    scope = parse(request, now)
    lost = (scope is None or not scope.place) and vm_scope.of_no_value(request)          # "prod 리소스 풀의 …": the value has no such place, and the pools have a table of their own, which reads them
    if lost and (scope is None or any(b.said.endswith("인") for b in scope.bounds)):
        return None
    if scope is None:
        return in_one(request, now)
    beyond = scope.place or scope.bounds or scope.snapshots is not None or scope.order and not scope.order.startswith("created") \
        or scope.states is not None and len(scope.states) + ("suspended" in scope.states) > 1 or scope.states is not None and scope.ask.want == vm_counts.COUNT or scope.order == "created asc" and not scope.whole_read \
        or scope.few and re.search(r"상위|위에서", request)
    # One reading of one sentence: where the sweep of creation dates reads another period out of it, or none, it is this value's to answer. "이번 달 새로
    # 생긴 꺼진 VM" was read here and thrown away, and the sweep gave all 63 that are off (review of 0b77d1c4).
    if beyond:
        return scope
    if lost or not vm_age._ANY_MAKING.search(request) or re.search(r"이유|원인|왜", request):
        return None                                        # "90일 이상 된 꺼진 VM" may say how long it has been off
    swept = vm_age.read(request, now)
    return scope if swept.ask is None or _span(swept.ask) != _span(scope.made) else None


def _span(ask: snapshot_ask.Asked) -> Tuple[Optional[datetime], Optional[datetime], Optional[int]]:
    return (ask.start.replace(second=0, microsecond=0) if ask.start else None), ask.end, ask.min_days


def written(scope: Scope) -> str:
    """The value in the one form `parse` reads back."""
    made = scope.made
    period = re.sub(r"[(][^()]*[)]$", "", made.said).strip()
    then = f"중 {scope.beside} {_WORDS[scope.states]} 것" if scope.states is not None and vm_age._TIME_SAID.fullmatch(scope.beside) else ""
    if then:                                               # "오늘 켜진", which is no word of the period
        return f"{written(scope._replace(beside='', states=None, order='', few=0, ask=_ASK[vm_counts.LIST]))} {then}" + "".join(f" {w}" for w in (
            _ORDER_WORDS.get(scope.order, ""), f"{scope.few}개" if scope.few else "", "몇 대야?" if scope.ask.want == vm_counts.COUNT else "") if w)
    behind = bool(scope.beside) and ", ".join(_not_read(f"VM 중 {scope.beside} 것", Applied())) == scope.beside       # said back in the same letters: in front of the VMs the readers there took "에" and the capitals off
    sized = behind or re.search(r"(?:이상|이하|초과|미만|넘는)$", scope.beside)         # "100gb 이상 꺼진": right before the state it is a time of the state
    return " ".join(filter(None, (
        f"{scope.place} {KINDS[scope.kind][1]}의" if scope.kind else f"{scope.place} 의" if scope.place else "",
        " ".join(b.said for b in scope.bounds), scope.beside if sized and not behind else "", period if made.aged else f"{period} 만든", scope.beside if not sized else "", _WORDS.get(scope.states, "") if scope.states is not None else "", "VM",
        "" if scope.snapshots is None else f"중 스냅샷 {'있는' if scope.snapshots else '없는'} 것", f"중 {scope.beside} 것" if behind else "", _ORDER_WORDS.get(scope.order, ""), f"{scope.few}개" if scope.few else "",
        "몇 대야?" if scope.ask.want == vm_counts.COUNT else "")))


def only_so_many(request: str) -> Optional[Tuple[str, int]]:
    """(the order, how many) of "메모리 큰 순으로 5개만", "상위 3개": a follow-up that is nothing but those, else None."""
    text = vm_scope._written_as_order(_as_said(request))
    by, many = vm_scope.order(text), _FEW.search(text)
    rest = vm_scope._ORDER.sub(" ", f"{text[:many.start()]} {text[many.end():]}" if many else text)
    return (by, int(many.group(1)) if many else 0) if (by or many) and not re.search(_VM, text, re.I) and vm_scope._ORDER_ALONE.fullmatch(re.sub(r"(?<![가-힣])(?:만|으로|대로)(?![가-힣])", " ", rest)) else None


def of_any_number(sentence: str) -> str:
    """"vmx-21 인 올해 만든 VM 5개" without its "5개": the number right behind the VMs at the end, and none of "CPU 8개 이상"."""
    return re.sub(rf"({_VM}(?:\s*중(?:에서?)?)?)\s*(?:상위\s*)?\d{{1,3}}\s*(?:개|대)(?:만)?\s*$", r"\1", " ".join((sentence or "").split()), flags=re.I)


def subject(sentence: str, now: datetime) -> str:
    """What such a list is of, without the order and the number it was shown in: they are no words of a problem, and turned the search for its documents."""
    scope = parse(sentence, now)
    return written(scope._replace(order="", few=0)) if scope is not None else sentence


# "신규 VM", "VM 생성 현황", "오래된 VM 5개", "최근 만든 VM": no period, or no length of it. Of the whole vCenter another table has them; of a place none did,
# and what came was the whole vCenter's list, or the place's in no order.
_NEWEST = re.compile(rf"(?:신규\s*{_VM}|{_VM}\s*(?:신규\s*)?생성\s*(?:현황|목록|이력|내역|일(?:자)?|날짜))(?P<rest>{vm_dropped._LISTED})", re.I)
_OF_A_PLACE = re.compile(rf"\s*(?:{subject_by._ONE_IP}|['\"]?[A-Za-z0-9][\w.-]*['\"]?)\s*(?:(?:클러스터|호스트|서버|폴더|리소스\s*풀|데이터\s*센터|데이터\s*스토어)\s*)?(?:에\s*(?:있는|올라간)|에서|의)\s*", re.I)


def of_a_place(request: str, now: datetime) -> Tuple[str, str]:
    """(the place "" where only `name` may say it, the list asked of it in the words vm_scope or `parse` reads), ("", "") for any other sentence."""
    text = " ".join(running(request).split())
    head = _OF_A_PLACE.match(text) if len(text) <= 160 else None
    rest = text[head.end():] if head else text
    at = re.sub(r"\s*(?:에\s*(?:있는|올라간)|에서|의)$", "", head.group(0).strip()) if head else ""
    at = re.sub(r"\s*(?:클러스터|호스트|서버|데이터\s*스토어)$", "", at)      # not of a pool or a folder: the value reads no such name back, and the next question was of every VM
    if not head and len(text) <= 160:
        # "esx08 이번 달 VM 생성 현황": no particle, and the whole vCenter's list or every VM of the host came.
        bare = re.match(r"([A-Za-z0-9][\w.-]*)\s+(?=\S)", text)
        said = (parse(text[bare.end():], now) or in_one(text[bare.end():], now)) if bare and vm_scope._is_a_name(bare.group(1), text) and re.search(_VM, text[bare.end():], re.I) else None
        if said is not None and not said.beside or bare and vm_scope._is_a_name(bare.group(1), text) and re.match(r"신규", text[bare.end():]) and _NEWEST.fullmatch(text[bare.end():]):
            at, rest = bare.group(1), text[bare.end():]
    found = newest = _NEWEST.fullmatch(rest)
    oldest = vm_dropped.oldest(rest)
    if found and re.search(r"뭐|어떤", found.group("rest")):          # "VM 생성일이 뭐야?"
        return "", ""
    many = _FEW.search(found.group("rest")) if found else None
    few = f" {many.group(0).strip()}" if many else ""
    if newest:
        return at, "VM 몇 대야?" if _COUNT.search(newest.group("rest")) else f"VM 목록 생성일 최신순{few}"
    if oldest:
        return at, oldest
    period = parse(rest, now, behind=not head) or in_one(rest, now)      # of "esx08 의 작년에 만든 VM 중 esx09 에 있는 것" the esx08 went without a word
    return (at, written(period)) if period is not None and not period.place else ("", "")


def newest(request: str) -> bool:
    """Whether it asks for the VMs, newest first, with no period ("신규 VM", "VM 생성 현황"): a list that "꺼진 것만" goes on from."""
    found = _NEWEST.fullmatch(" ".join((request or "").split()))
    return found is not None and not re.search(r"뭐|어떤|몇", found.group("rest"))


def newest_in_a_state(before: str, request: str) -> str:
    """"꺼진 것만" under it: of those, newest first still; "" for anything else, which asked back and still does."""
    if not newest(before):
        return ""
    if vm_scope.order(request) and vm_scope._ORDER_ALONE.fullmatch(vm_scope._FEW_OF_THEM.sub(" ", vm_scope._ORDER.sub(" ", request))):
        return vm_scope.refined("VM 목록", request)         # "VM 생성일 알려줘", then "오래된 순으로": every VM came, in no order
    more, state = vm_conditions.vms_asked(request) or (None, "")
    if more is None or more.kind or more.system or more.limits or more.want != vm_counts.LIST or not (more.power or state):
        return ""
    return vm_scope.refined("VM 목록 최신순", request)


_COUNT_THEM = re.compile(r"(?:(?:그럼|그러면|총|모두|다)\s*)*몇\s*(?:대|개)(?:야|예요|이야|인가요|지|나\s*(?:돼요?|되나요|있어요?))?")
_ONLY_WORDS = re.compile(r"(?:인|이고)?\s*(?:것|거|건)?(?:들)?\s*(?:만|으로|로|도)?\s*(?:(?:좀\s*)?(?:보여|알려|뽑아|찾아|정렬해)\s*(?:줘요?|주세요))?[\s?.!~]*")


# The same follow-ups as people end them ("꺼진 건요?", "켜져 있는 것만요", "전원 꺼진 애들만", "오래된 것부터") and as English has them. Whole sentences or their ends:
# what is left unread after this is no follow-up still.
_THING = r"(?:것|거|건|애|놈|녀석)"
_AS_ENDED = ((re.compile(r"(?<=[가-힣]\s)(?:애|놈|녀석)들?(?=만|은|는|\s|$)"), "것"),
             (re.compile(rf"(?P<way>오래된|최신|최근|큰|작은|많은|적은|높은|낮은)\s*(?:{_THING}(?:들)?|{_VM})\s*(?:부터|먼저)", re.I), r"\g<way> 순으로"),
             (re.compile(rf"(?<=\s){_THING}(?:들)?(?:만|은|는)?\s*요?\s*[?.!~]*$"), "것만"), (re.compile(rf"(?<=중)(에서?|에)?\s*(?P<which>\S.*?)\s*{_VM}\s*(?:은|는)\s*요?\s*[?.!~]*$", re.I), r"에 \g<which> 것만"),
             (re.compile(r"(?:sort|order)(?:ed)?(?:\s+them)?\s+by\s+(?:memory|ram)(?:\s+size)?\W*", re.I), "메모리 큰 순으로"), (re.compile(r"(?:sort|order)(?:ed)?(?:\s+them)?\s+by\s+v?cpus?\W*", re.I), "CPU 많은 순으로"),
             (re.compile(r"(?:sort|order)(?:ed)?(?:\s+them)?\s+by\s+name\W*", re.I), "이름순으로"), (re.compile(r"oldest\s+first\W*", re.I), "오래된 순으로"), (re.compile(r"newest\s+first\W*", re.I), "최신순으로"),
             (re.compile(r"(?:only|just)\s+(?:the\s+)?(?:ones?\s+)?(?:(?:that|which)\s+are\s+)?(?:powered|turned)[\s-]*off(?:\s+ones?)?\W*", re.I), "꺼진 것만"),
             (re.compile(r"(?:only|just)\s+(?:the\s+)?(?:ones?\s+)?(?:(?:that|which)\s+are\s+)?(?:powered|turned)[\s-]*on(?:\s+ones?)?\W*", re.I), "켜진 것만"),
             (re.compile(r"(?:only\s+)?(?:the\s+)?(?:top|first)\s+(\d{1,3})(?:\s+only)?\W*", re.I), r"상위 \1개만"), (re.compile(r"how\s+many(?:\s+(?:are\s+there|of\s+them))?\W*", re.I), "몇 대야?"))


def _as_said(request: str) -> str:
    text = " ".join((request or "").split())
    if len(text) > 60:
        return text
    for rx, said in _AS_ENDED:
        text = rx.sub(said, text) if re.search(r"[가-힣]", rx.pattern) else re.sub(rf"\A(?:{rx.pattern})\Z", said, text, flags=re.I)
    return text


_ANOTHER_TIME = re.compile(r"(?:(?:그럼|그러면)\s+)?(?P<time>\S(?:.{0,18}\S)?)\s*(?:에)?(?:은|는)\s*(?:요)?\s*[?.!~]*")


def says_a_time(request: str) -> bool:
    return bool(re.search(snapshot_ask._TIME_SAID.pattern, request or "", re.I))


def another_time(request: str) -> bool:
    """"올해는?"."""
    return _ANOTHER_TIME.fullmatch(_as_said(request)) is not None


def changed(before: str, request: str, now: datetime) -> Optional[Scope]:
    """The value after "꺼진 것만", "오래된 순으로", "CPU 많은 순으로 5개만", "메모리 16GB 이상인 것만", "몇 대야?" under those VMs; None where a word of it is not read, or it
    is a question of its own ("꺼진 VM 목록", "전체 VM …")."""
    base = parse(before, now)
    return _changed(base, request, now) if base is not None else None


def value(before: str, now: datetime) -> Optional[Scope]:
    """The same value of a list with no period: "esx08 의 메모리 16GB 이상 VM 목록", "디스크 500GB 넘는 꺼진 VM 5개", "켜진 VM 목록"."""
    text = vm_scope._written_as_order(" ".join((before or "").split()))     # first: "메모리 상위 5개" is an order, and with the "5개" taken out no words of one
    many = _FEW.search(text)
    bare = " ".join(f"{text[:many.start()]} {text[many.end():]}".split()) if many else text
    scope = vm_scope.asked(bare) or vm_scope.ordered(bare) or vm_scope.by_disk(bare)
    if scope is None and vm_conditions.left_out(bare) is None and re.search(_VM, bare, re.I):
        read = vm_scope._conditions(vm_scope._written_as_order(bare))
        scope = Scope("", "", True, *read, bare, order=vm_scope.order(bare)) if read is not None else None
    if scope is None or scope.ask.system or scope.ask.want == vm_counts.CONFIRM or scope.whole or scope.states is not None and scope.states not in _WORDS:
        return None
    return scope._replace(ask=_ASK[scope.ask.want], few=int(many.group(1)) if many else 0, said="", rest="")


def rewritten(before: str, request: str, now: datetime) -> str:
    """The sentence of that list changed by "꺼진 것만", "메모리 큰 순으로 5개만", "몇 대야?"; "" where a word of either is not read. Put together out of the words of
    the two, "… 몇 대야?" and then "메모리 큰 순으로 5개만" was a count still, and "켜진 것만 메모리 큰 순으로" lost its order (review of 8ddda46f)."""
    base = value(before, now)
    if base is not None and re.search(_VM, request or "", re.I) and not (base.place or base.bounds or base.snapshots is not None or base.states is not None or base.order or base.few):
        return ""                                          # "꺼져 있는 VM만 보여줘" under "VM 목록" is whole by itself; written anew it was offered as the next question to its own answer
    after = _changed(base, request, now) if base is not None else None
    if after is None or after.made is not None:
        return ""
    if after.ask.want == vm_counts.COUNT:
        after = after._replace(order="", few=0)            # how many there are, not how many are shown
    said = " ".join(filter(None, (
        f"{after.place} {KINDS[after.kind][1]}의" if after.kind else f"{after.place} 의" if after.place else "", " ".join(b.said for b in after.bounds),
        _WORDS.get(after.states, "") if after.states is not None else "", "VM", "" if after.snapshots is None else f"중 스냅샷 {'있는' if after.snapshots else '없는'} 것",
        _ORDER_WORDS.get(after.order, ""), f"{after.few}개" if after.few else "", "몇 대야?" if after.ask.want == vm_counts.COUNT else "" if after.order or after.few or after.snapshots is not None else "목록")))
    again = value(said, now)
    same = again is not None and (again.place, again.kind, again.states, {(b.said, b.value) for b in again.bounds}, again.snapshots, again.order, again.few, again.ask.want) == \
        (after.place, after.kind, after.states, {(b.said, b.value) for b in after.bounds}, after.snapshots, after.order, after.few, after.ask.want)
    return said if same else ""


def _changed(base: Scope, request: str, now: datetime) -> Optional[Scope]:
    text = _as_said(request)
    if not text or len(text) > 60 or vm_scope._ALL_OF_IT.search(text) or _OF_ANOTHER_KIND.search(text):
        return None
    other = _ANOTHER_TIME.fullmatch(text)
    if other and base.made is not None:
        # "올해는?" under last year's: those of this year, cut the same way. Unread, "꺼진 것만" after it went back to last year.
        of = parse(f"{other.group('time')} 만든 VM", now)
        return base._replace(made=of.made, beside=of.beside, whole_read=of.whole_read, rest="") if of is not None and of.whole_read and of.states is None else None
    among = vm_scope._AMONG_THEM.match(text)
    text = text[among.end():] if among else text
    if len(list(vm_scope._ORDER.finditer(text))) > 1 or vm_scope._AN_ORDER.search(vm_scope._ORDER.sub(" ", text)):
        return None
    by = vm_scope.order(text)
    text = vm_scope._ORDER.sub(" ", text) if by else text
    count, many = _COUNT_THEM.search(text), None
    text = _COUNT_THEM.sub(" ", text, count=1)
    bounds, text = vm_scope.sizes(text.lower())
    many = _FEW.search(text)
    text = f"{text[:many.start()]} 만 {text[many.end():]}" if many else text
    text, states = " ".join(text.split()), base.states
    if not _ONLY_WORDS.fullmatch(text):
        more, _said = vm_conditions.vms_asked(re.sub(r"\s*만\s*$", " 것만", text) if many or bounds else text) or (None, "")
        if more is None or more.system or more.want == vm_counts.CONFIRM or more.kind and not among and not re.search(rf"{_VM}\s*만(?![가-힣])", text, re.I):
            return None
        read = vm_conditions.power_asked(text)
        states = read if isinstance(read, frozenset) else frozenset((f"powered{more.power}",)) if more.power and read is None else None
        if states is None:
            return None
    elif not (by or count or many or bounds):
        return None
    of = {b.said.split()[0] + b.said.split()[-1]: b for b in (*base.bounds, *bounds.values())}
    return base._replace(states=states, order=by or base.order or ("created desc" if base.made is not None else ""), few=int(many.group(1)) if many else base.few, bounds=tuple(of.values()),
                         ask=_ASK[vm_counts.COUNT if count else vm_counts.LIST], rest="")


_BY_USE = re.compile(r"사용률|사용량|점유율|이용률|(?:많이|적게)\s*(?:쓰는|쓴|사용하는|사용한|먹는)|(?<![a-z])(?:usage|utili[sz]ation)(?![a-z])", re.I)


def in_one(request: str, now: datetime) -> Optional[Scope]:
    """"이번 달 VM 생성 현황 중 꺼진 것만", "… 켜진 것만": the list and what is asked next in one sentence, as an agent sends the second question (159, 12-25).
    Read as the two are, one after the other, so only where each of them is read whole."""
    words = " ".join((request or "").split()).split()
    if not 2 <= len(words) <= 16:
        return None
    for at in range(len(words) - 1, 0, -1):
        first, then = " ".join(words[:at]), re.sub(r"^(?:그\s*)?(?:중(?:에서?|에)?|가운데(?:서)?)\s+", "", " ".join(words[at:]))
        first = re.sub(r"\s*(?:에서|중(?:에서?)?)$", "", first)
        if re.search(rf"(?:{_VM}|현황|목록|리스트|이력|내역|생성)$", first, re.I):
            found = changed(first, then, now)
            if found is not None:
                return found
    return None


_GOES_ON = re.compile(r"(?<![a-z])(?:only|just)(?![a-z])", re.I)
_OF_ANOTHER_KIND = re.compile(r"스냅|호스트|클러스터|데이터\s*(?:스토어|센터)|네트워크|포트\s*그룹|스위치|폴더|리소스\s*풀|알람|알림|경보|이벤트|(?<![a-z])(?:hosts?|clusters?|datastores?|networks?|snapshots?|alarms?|alerts?|events?)(?![a-z])", re.I)
_OF_ITS_OWN = re.compile(rf"{_VM}|{_OF_ANOTHER_KIND.pattern}", re.I)


def asks_of_the_last(request: str) -> bool:
    """Whether it names nothing of its own to list ("3개만", "top 5", "show only the powered on VMs"): the list it is of is the one before it."""
    return bool(not _OF_ITS_OWN.search(request or "") or _GOES_ON.search(request or ""))


_CUTS = re.compile(r"만(?![가-힣])|순(?:서)?(?:으?로|대로)?(?![가-힣])|(?<![가-힣])(?:상위|하위)(?![가-힣])|(?<![a-z])(?:top|first|only|just|sort(?:ed)?|order(?:ed)?)(?![a-z])", re.I)


def cuts_the_last(request: str) -> bool:
    """Whether it is to cut or to order the list before it. "IP는?", "총 63대 맞지?" and "나머지 보여줘" are not: the note that the place was not applied stood
    beside answers it said nothing true of."""
    return asks_of_the_last(request) and bool(_CUTS.search(request or ""))


def was_cut_by(last: str, now: datetime) -> str:
    """What the list before was cut by -- its period, else its place, sizes and power -- for the note that the next one is not."""
    was = parse(last, now)
    if was is not None:
        return re.sub(r"[(].*", "", was.made.said)
    scope = vm_scope.asked(last) or vm_scope.ordered(last) or vm_scope.by_disk(last)
    bounds = scope.bounds if scope is not None else tuple(vm_counts._bounds((last or "").lower())[0].values())
    state = _STATE.search(last or "")
    return " ".join(filter(None, (scope.place if scope is not None else "", " ".join(b.said for b in bounds), state.group(0).strip() if state else "")))


class Applied(NamedTuple):
    """What the list of an answer was cut and put in order by, noted where that is done. What was asked and is not among it is said by `not_among` and
    nowhere else: read back out of the answer's own words, "올해 만든 VM > 나머지 보여줘" was told that the year was not applied, over rows that are of the
    year (review of 0b77d1c4)."""
    made: Optional[snapshot_ask.Asked] = None
    order: str = ""
    bounds: Tuple[str, ...] = ()
    states: bool = False                                   # the power state said was filtered by
    by_name: bool = False                                  # a piece of the name was ("이름에 test 들어간")
    place: str = ""
    at: Tuple[str, ...] = ()                               # the networks and datastores that every row is on
    version: str = ""                                      # the hardware version, of the VMs of a period
    joined: bool = False                                   # a table that reads conditions of its own stands with it, and does not say which (known gap, #1195)
    tables: str = ""                                       # those read for an answer that names templates alone, whose `used` is the first of them


_AN_AGE = re.compile(rf"(?<![가-힣] 지 )(?P<said>{snapshot_ask._LENGTH}\s*(?:이상|넘게)?\s*(?:된|지난|넘은))(?=\s)", re.I)
# The conditions known to be asked of VMs that no list here is cut by, each in the form of a condition ("IP 없는", "rhel 인") and not by its noun ("IP 목록",
# "게스트 OS"). What is said not to be applied is the piece that has the form and nothing around it: left to quote what the readers did not take, the line
# named "지금", "만 골라줘", then the power and the number the list was cut by, and columns that it showed (four reviews in a row). Another word: nothing.
_NOUN = r"(?<![A-Za-z0-9_.-])(?!(?:v?cpus?|memory|ram|disk|vms?|on|off|top|first|power(?:ed)?|gb|gib|tb|mb|vcenter|vsphere|esxi?|csv|excel|table|json)(?![A-Za-z0-9_-]))[A-Za-z][A-Za-z0-9_.-]*"
_OF_THE_NOUN = r"(?:\s*(?:주소|버전|보호|서버|리소스\s*풀|폴더|네트워크|데이터\s*스토어|포트\s*그룹|상태))?\s*(?:이|가|은|는|을|를|에|에서|로|으로)?"
_SAID_OF_IT = (r"(?:(?:(?:설치|할당|배정|연결)\s*)?(?:(?:안|못)\s*)?(?:된|되는|받은|받는|깔린|도는|돌아가는|잡힌|붙은)|없는|있는|달린|쓰는|모르는|낮은|높은|비어\s*있는|미설치(?:된|인)?|제외된|설치된|할당된|배정된|연결된|저장된"
               r"|(?:설치|할당|배정|연결)?\s*되지\s*않은|이?\s*아닌|(?:한|두|세|네|\d+)\s*개인)(?![가-힣])")
_NAMED = r"(?:(?<![A-Za-z0-9가-힣])이름(?:이|에)?\s*)?(?<![A-Za-z0-9_.가-힣-])(?!(?:것|거|건|이름|꺼진|켜진|vms?)(?:[은는이가을를도만에]|\s|$))[^\s,]{1,60}?\s*(?:이|가|으?로)?\s*"
_PLACED = r"(?<![A-Za-z0-9_.-])(?=[A-Za-z0-9_.-]*[A-Za-z])(?=[A-Za-z0-9_.-]*[-\d])[A-Za-z0-9][A-Za-z0-9_.-]*"
_THE_POWER = (rf"(?:전원\s*(?:이|은)?\s*)?(?:{vm_counts._ON.pattern}|{vm_counts._OFF.pattern}|(?:일시\s*)?(?:정지|중지)\s*(?:된|중인|한|상태인)|멈춘|멈춰\s*있는|(?:가동|실행|작동|동작)\s*중(?:인)?"
              r"|(?<![A-Za-z])(?:power(?:ed)?\s*)?(?:on|off|running|suspended|stopped)(?![A-Za-z])\s*(?:상태)?(?:인|된))")
_CONDITIONS = re.compile("|".join((
    r"(?P<size>(?<![A-Za-z])(?:v?cpu|코어|메모리|memory|ram|디스크|disk)\s*\d+(?:\.\d+)?\s*(?:개|코어|cores?|기가|gi?b|g|tb|mb)?\s*(?:이상|이하|초과|미만|넘는))",
    rf"(?P<name_has>{_NAMED}(?:들어간|들어가는|들어있는|포함된|포함한|포함하는)|이름에\s*[^\s,]{{1,60}}\s*있는)", rf"(?P<name>{_NAMED}(?:시작하는|시작되는|끝나는)|이름이\s*[^\s,]{{1,60}}\s*인(?![가-힣]))",
    r"(?P<tools>(?:(?:vmware\s*)?(?<![A-Za-z])tools|툴즈?)\s*(?:이|가)?\s*(?:안\s*)?(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는))",
    r"(?P<system>(?:" + "|".join(f"(?:{o.said})" for o in vm_counts._SYSTEMS if o.label != "ESXi") + r")(?:\s*\d+(?:\.\d+)*(?!\s*(?:대|개)))?(?:인(?![가-힣])|\s*(?:이|가)?\s*아닌(?![가-힣])|(?=\s*(?:인(?![가-힣])|만(?![가-힣])|vms?|가상|것|거|꺼|켜|,|$))))",
    rf"(?P<place>{_PLACED})(?=\s*(?:만(?![가-힣])|인(?![가-힣])|의(?![가-힣])|에\s*(?:있는|올라간|도는)|에서\s*(?:도는|돌고\s*있는)|것|,))",
    rf"(?P<noun>(?:vmware\s+tools(?![A-Za-z])|{_NOUN}|툴즈?|아이피|주소|백업|템플릿|게스트(?:\s*os)?|운영\s*체제){_OF_THE_NOUN}\s*{_SAID_OF_IT})", r"템플릿인(?![가-힣])",
    r"(?:백업|개발|운영|테스트|[A-Za-z][A-Za-z0-9_-]*)\s*용(?![가-힣])", r"(?:(?<![A-Za-z])(?!vcenter|esxi?)[A-Za-z][A-Za-z0-9_-]*|웹|디비)\s*서버(?:인)?(?![가-힣])", rf"(?P<power>{_THE_POWER})")), re.I)
_OF_THEM = re.compile(rf"{_VM}\s*(?:들\s*)?(?:(?:중(?:에서?)?|가운데(?:서)?)\s+(?P<what>\S.*)|\s(?P<only>\S+\s*만(?![가-힣]).*))$", re.I)


def _not_read(text: str, applied: Applied) -> List[str]:
    """"Tools 안 깔린" of "작년에 만든 VM 중 Tools 안 깔린 꺼진 것 3개": the conditions behind the VMs that the list was not cut by, in the sentence's own letters."""
    behind = _OF_THEM.search(text)
    out, sized = [], bool(vm_scope.sizes(text.lower())[0])      # a size beside "IP 없는" is not read, and one that is read has its own words (not_among)
    for m in _CONDITIONS.finditer((behind.group("what") or behind.group("only"))[:200]) if behind else ():
        said = m.group(0).strip()
        by_place = [n.lower() for n in (applied.place, *applied.at) if n]
        if applied.version and vm_conditions.only_a_hardware_version(said) == applied.version or m.group("size") and sized or m.group("power") and applied.states or m.group("name_has") and applied.by_name \
                or any(said.lower().split(".")[0] == n.split(".")[0] or n in said.lower() for n in by_place) and not re.search(r"아닌|없는|않은", said):
            continue
        out.append(said)
    return list(dict.fromkeys(out))


_SIZE_BESIDE = re.compile(r"(?P<said>(?:v?cpu|코어|메모리)\s*\d{1,4}\s*(?:개|코어|gb|기가))\s+(?:v?cpu|코어|메모리)\s*\d{1,4}\s*(?:개|코어|gb|기가)\s*(?:인|짜리)", re.I)


def not_among(request: str, applied: Applied, now: datetime, line: str = "") -> str:
    """Of the period, the sizes and the order a sentence asks for, those its list was not cut by; "" for none. `line`: the first line, which may have named one already."""
    if re.search(r"가능|수\s*(?:있|없)", request or ""):
        return ""                                          # "메모리 512GB 인 호스트에 VM 몇 대 생성 가능?": no list is asked for
    read, scope = vm_age.read(request, now), parse(request, now)
    made = scope.made if scope is not None else read.ask if read.ask is not None and read.ask.picks and not read.elsewhere else None
    lost = [re.sub(r"[(].*", "", made.said).strip()] if made is not None and applied.made is None else [w.strip("'") for w in read.unread] if applied.made is None else []
    named = line.lower().replace(" ", "")                  # "'16gb 이상' 은(는) …" of the creation dates' own line
    lost += [b.said for b in vm_scope.sizes(vm_scope.in_columns(request).lower())[0].values() if b.said not in applied.bounds and f"'{re.sub(r'^(?:메모리|CPU|디스크) ', '', b.said).lower().replace(' ', '')}" not in named]
    text = vm_scope.in_columns(request)
    beside = _SIZE_BESIDE.search(text)
    if beside and any(b.endswith("인") for b in lost):     # "CPU 8개 메모리 32GB짜리": eight rows came, and only the memory was said to be left out
        lost.insert(0, beside.group("said"))
    by, age = vm_scope.order(text), _AN_AGE.search(text) if made is None and applied.made is None and not lost else None
    lost += [age.group("said")] if age else [w for w in ([] if applied.joined else _not_read(text, applied)) if not any(f"'{x.lower().replace(' ', '')}" in named for x in (w, re.sub(r"^(?:메모리|CPU|디스크) ", "", w))) and (made is not None or read.unread or applied.made is not None and applied.made.picks) and not any(b in w for b in lost)]
    return " ".join(filter(None, (f"문장의 '{', '.join(dict.fromkeys(lost))}' 은(는) 조건으로 적용하지 않았습니다." if lost else "",
                                  vm_scope.UNSORTED if by and not _as_asked(by, applied.order) else "")))


def _as_asked(by: str, put: str) -> bool:
    """Whether a list put in the order `put` is in the order `by`. "생성일 순" says no way, and its table says which it is in. The VMs of a datastore have what
    they were given of it (provisioned_GB) for the size of their disk."""
    return by == put.replace("provisioned_GB", "used_GB") or by == "created desc" and put in ("", "created asc")


def by_use(request: str) -> bool:
    """"메모리 사용률 높은 순으로": what the VMs use now is Operations'."""
    return bool(_BY_USE.search(request or ""))


_IN_THAT_ORDER = re.compile(rf"(?:v?cpu|메모리|memory|ram|디스크|disk|스토리지|네트워크)?\s*(?:을|를)?\s*(?:{_BY_USE.pattern})\s*(?:이|가)?\s*(?:큰|작은|많은|적은|높은|낮은)?\s*(?:순서|순)(?:으로|대로)?(?:\s*정렬)?"
                            r"(?:\s*(?:상위\s*)?\d{1,3}\s*(?:개|대)(?:만)?)?(?:\s*(?:좀\s*)?(?:보여|알려|정렬해|해)\s*(?:줘요?|주세요))?[\s.?!~]*", re.I)


def in_order_of_use(request: str) -> bool:
    """"메모리 많이 쓰는 순으로 5개만" under a list of VMs: all 188 came, in no such order."""
    return len(request or "") <= 60 and bool(_IN_THAT_ORDER.fullmatch(" ".join((request or "").split())))


def same_unsorted(before: str, request: str, now: datetime) -> Optional[Scope]:
    """Those VMs still, under an order no column has ("중요도 순으로"): the whole vCenter's came, with no word of it."""
    text = " ".join((request or "").split())
    if _OF_ANOTHER_KIND.search(text):
        return None                                        # "데이터스토어 큰 순으로" under them is of the datastores
    if len(text) > 40 or vm_scope.order(text) or not vm_scope._AN_ORDER.search(text) or not _ONLY_WORDS.fullmatch(re.sub(rf"^\s*(?:[가-힣A-Za-z]+\s+){{0,2}}?(?:{vm_scope._AN_ORDER.pattern})", "", text).strip()):
        return None
    base = parse(before, now)
    return base._replace(order=base.order or "created desc") if base is not None else None


_PLANNED = re.compile(rf"\s*(?:\S+\s+){{0,3}}?{_VM}\s*(?:생성|추가|증설|배포)\s*(?:계획|예정)(?:은|는|이|을|를)?(?:\s*(?:있어요?|있나요?|뭐야|어떻게\s*돼요?|목록|현황))?(?:\s*(?:좀\s*)?(?:알려|보여)\s*(?:줘요?|주세요))?\s*[?.!~]*", re.I)


def planned(request: str) -> str:
    """The answer to "이번 달 VM 생성 계획", which was the VMs already made; "" for any other sentence."""
    return ("앞으로 만들 VM 의 계획은 vCenter 에 없는 정보라 답할 수 없습니다. 이미 만든 VM 은 \"이번 달 VM 생성 현황\" 처럼 물어 주세요." if _PLANNED.fullmatch(request or "") else "")
