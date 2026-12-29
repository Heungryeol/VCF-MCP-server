"""The VMs of a place the sentence names: "mgmt-cluster 에서 꺼진 VM 목록".

A host was read there, and a datastore; a cluster, a resource pool, a folder or a datacenter was dropped without a word, and every
VM of the vCenter was the answer (12-24). So was a name nothing has. With a host or a datastore the place held and the other
condition went ("esx08 의 윈도우 VM": all 47 of esx08).

An allow-list, as docs/KOREAN-PHRASING-CHECKLIST.md asks for: a name, the word that makes it a place, conditions each read here (the
power state, the guest OS, a bound on CPU/memory/disk, snapshots or none) and nothing else. Any other word leaves the sentence the
reading it had, and place_beside_vms then only lets the answer say that the place was not applied.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, FrozenSet, List, NamedTuple, Optional, Sequence, Tuple

from . import ip_owner, plainask, snapshot_ask, vm_conditions, vm_counts
from .turn_memory import name_in_sentence
from .vm_detail import _local_date

# key -> (managed object type, what it is called, how a sentence says it)
KINDS = {"cluster": ("ClusterComputeResource", "클러스터", r"클러스터|clusters?"), "host": ("HostSystem", "호스트", r"(?:esxi?\s*)?호스트|(?:esxi?\s*)?서버|hosts?"),
         "datastore": ("Datastore", "데이터스토어", r"데이터\s*스토어|datastores?"), "network": ("Network", "네트워크", r"네트워크|포트\s*그룹|networks?"),
         "pool": ("ResourcePool", "리소스 풀", r"리소스\s*풀|resource\s*pools?"), "folder": ("Folder", "폴더", r"폴더|folders?"),
         "datacenter": ("Datacenter", "데이터센터", r"데이터\s*센터|datacenters?")}
_ONLY_A_POOL = re.compile(rf"(?P<name>\S.*?)\s*(?:{KINDS['pool'][2]}|풀|pools?)(?:\s*(?:안|내))?|(?:{KINDS['pool'][2]})\s*(?P<behind>\S.*?)(?:\s*(?:안|내))?", re.I)
_KIND_SAID = "|".join(f"(?P<{key}>{said})" for key, (_type, _label, said) in KINDS.items())
_PLACE = re.compile(rf"^\s*(?:(?:현재|지금)\s+)?['\"]?(?P<place>[A-Za-z0-9][A-Za-z0-9_.-]*(?![A-Za-z0-9_-])|[가-힣][\w.-]*?(?=['\"]?\s*(?:{re.sub(r'[?]P<[a-z]+>', '?:', _KIND_SAID)})))['\"]?\s*(?:(?:{_KIND_SAID})(?![a-z])|(?P<whole>도메인|인프라|환경|(?<![a-z])vcenter(?![a-z])))?\s*"
                    r"(?:(?P<joint>에서\s*(?:도는|돌고\s*있는)|에\s*(?:있는|올라간|속한|들어\s*있는)|에서|안에\s*있는|안의|내의|의|내|에)\s+|\s+)(?P<rest>\S.*)$", re.I)
_SNAPSHOTS = re.compile(r"스냅샷\s*(?:이|가)?\s*(?:(?P<some>있는|가진|존재하는)|(?P<none>없는))")
_CREATED = r"(?:생성\s*(?:일(?:자|시)?|날짜|시각|순서)?|만든\s*(?:날짜|날)?|만들어진\s*(?:날짜|날)?)"
_ORDER_WAY = r"(?:큰|작은|많은|적은|높은|낮은|최근|최신|오래된)"
_ORDER = re.compile(rf"(?:^|(?<=\s))(?:(?:(?:이름|가나다|(?:메모리|v?cpu|코어|디스크)(?:\s*(?:크기|용량|할당량|개수|수))?|용량|{_CREATED})\s*(?:이|가|은|는)?\s*{_ORDER_WAY}?|{_ORDER_WAY})\s*(?:역순|내림\s*차순|오름\s*차순|순서|순)(?:으로|대로|로)?(?:\s*정렬\s*(?:해서|해\s*(?:줘요?|주세요)|해|된)?(?![가-힣]))?"
                    r"|(?:sorted\s+|ordered\s+)?by\s+(?:memory|v?cpus?|name|disk|size|capacity)(?:\s+size)?(?:\s+(?:in\s+)?(?:desc(?:ending)?|asc(?:ending)?)(?:\s+order)?)?)(?=\s|$|[?.!,])", re.I)
_VM = re.compile(r"가상\s*머신|(?<![a-z0-9_.-])vms?(?![a-z0-9_-])", re.I)
_EVERY = frozenset(("poweredon", "poweredoff", "suspended"))


# "메모리 큰 꺼진 VM 5개", "꺼진 VM 중 메모리 가장 큰 것 3개", "꺼진 VM 메모리 상위 3개": the order said in front of the VMs, with how many. Without a
# count it is no list to put in order ("메모리 큰 VM"). CPU only by its number: "CPU 높은" is its load.
_LARGE_ONES = re.compile(r"(?:(?:가장|제일)\s*)?(?:(?P<of>메모리|디스크|용량)\s*(?:이|가)?\s*(?:가장\s*|제일\s*)?(?P<way>큰|많은|작은|적은)|(?P<cpu>v?cpu|코어)\s*(?:수\s*)?(?:이|가)?\s*(?:가장\s*|제일\s*)?(?P<much>많은|적은))(?=\s)", re.I)
_TOP_OF = re.compile(r"(?P<of>메모리|디스크|용량|v?cpu|코어)\s*(?:기준\s*)?(?P<end>상위|하위)\s*(?=\d)", re.I)
# The first few of the VMs, or of a place's: the whole sentence, and only these words of it. Looked for inside a longer one, the words behind and in front went to the
# order: "켜진 지 가장 오래된 VM 3개" was by the day they were made, "가장 최근에 만든 VM 3개 메모리" by the memory (review of 19f8f86b).
_MADE_SO = r"(?:만든|만들어진|생성된|생성한|추가된)"
_ON_OFF = r"(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는)"
_WHERE = (rf"(?P<where>[A-Za-z0-9][\w.-]*\s*(?:(?:{'|'.join(said for _t, _l, said in KINDS.values())})\s*(?:의|에서|에\s*(?:있는|올라간|도는))?|(?:의|에서|에\s*(?:있는|올라간|도는)))\s+"
          r"|(?=\S*[\d._-])[A-Za-z][\w.-]*\s+)")
_THEM = rf"(?P<vm>{_VM.pattern})(?:\s*들)?"
_N = r"(?P<n>\d{1,3})(?:\s*(?:개|대))?(?![\d.])"
_SHOWN = r"(?:\s*만)?(?:\s*(?:목록|리스트))?(?:\s*(?:좀\s*)?(?:보여|알려)\s*(?:줘요?|주세요))?\s*[?.!~]*"
_OF_DISK = r"디스크\s*\d+(?:\.\d+)?\s*(?:gb|tb|기가|테라)(?:바이트)?\s*(?:이상|이하|초과|미만|넘는)\s+"
_OF_SIZE = rf"(?:{_OF_DISK}|메모리\s*\d+\s*(?:gb|기가)(?:바이트)?\s*(?:이상|이하|초과|미만|넘는)\s+|(?:v?cpu|코어)\s*\d+\s*(?:개|코어)\s*(?:이상|이하|초과|미만|넘는)\s+)"
_OF_A_TIME = rf"(?:{snapshot_ask._TIME_SAID.pattern})(?:에)?\s*{_MADE_SO}\s+"
_BY_AGE = rf"(?:(?:(?:가장|제일)\s*)?(?P<old>오래된)|최신|(?:가장|제일)\s*최근(?:에)?\s*{_MADE_SO}?)"
_THE_FIRST = tuple(re.compile(rf"\s*{form}{_SHOWN}", re.I) for form in (
    rf"{_WHERE}?(?P<of_them>(?:{_OF_SIZE})?(?:{_OF_A_TIME})?)(?:(?P<on>{_ON_OFF})\s*)?{_THEM}\s*(?:중(?:에서?)?\s*|가운데(?:서)?\s*)?{_BY_AGE}\s*(?:(?:것|거)(?:들)?\s*)?{_N}",
    # "가장 최근 켜진 VM": when it was switched on, which is no day it was made.
    rf"{_WHERE}?(?:(?P<on>{_ON_OFF})\s*)?(?!(?:가장|제일)\s*최근(?:에)?\s*(?:꺼|켜)){_BY_AGE}\s*(?:(?P<on2>{_ON_OFF})\s*)?{_THEM}\s*(?:중(?:에서?)?\s*|가운데(?:서)?\s*|상위\s*|top\s*|처음\s*|먼저\s*)?{_N}",
    rf"(?:the\s+)?(?:(?P<old>oldest)|latest|newest)\s+{_N}\s+{_THEM}"))
_FIRST_BY = tuple(re.compile(rf"\s*{form}{_SHOWN}", re.I) for form in (
    rf"{_WHERE}?(?:(?P<on>{_ON_OFF})\s*)?{_THEM}\s*(?:(?:중(?:에서?)?|의)\s*)?{{of}}\s*{_N}".replace("{of}", r"(?P<of>메모리|디스크|v?cpu|코어)(?:\s*(?:용량|크기|수|개수))?\s*(?:기준\s*)?(?P<end>상위|하위|top|bottom)"),
    rf"{_WHERE}?(?P<of>메모리|디스크|v?cpu|코어)(?:\s*(?:용량|크기|수|개수))?\s*(?:기준\s*)?(?P<end>상위|하위|top|bottom)\s*{_N}\s*(?:의\s*)?(?:(?P<on>{_ON_OFF})\s*)?{_THEM}"))
# "esx08 의 VM 상위 5개": the first by what is not said. All 47 came. Of the whole vCenter it is the REST list's, by memory, which has no disks.
_FIRST_OF_A_PLACE = re.compile(rf"\s*(?:{_WHERE}|(?P<of_them>{_OF_DISK}))(?:(?P<on>{_ON_OFF})\s*)?{_THEM}\s*(?:상위|top)\s*{_N}{_SHOWN}", re.I)
_HOW_MANY = re.compile(r"(?<![\w.])\d{1,3}\s*(?:개|대)(?![가-힣])")


# The same order and the same sizes in the other words people have for them. Not read, each was dropped without a word and the list came in its own
# order, or whole ("작년에 만든 VM 중 메모리 제일 큰 거", "… 중 8코어 이상"; review of 0b77d1c4).
_QUANTITY_SAID = r"(?P<of>메모리|디스크|용량|v?cpu|코어)\s*(?:수\s*|용량\s*)?(?:이|가|를|을)?\s*"
_WAY_SAID = r"(?P<way>큰|많은|작은|적은)"
_LAST_OF_THEM = rf"\s*(?:것|거|건|{_VM.pattern})(?:들)?(?=\s|$|[?.!,])"
_OTHER_WORDS = (
    (re.compile(rf"(?<=중)(?P<from>에서?)?\s+(?:(?:가장|제일)\s*{_QUANTITY_SAID}{_WAY_SAID}|{_QUANTITY_SAID.replace('?P<of>', '?P<of2>')}(?:가장|제일)\s*{_WAY_SAID.replace('?P<way>', '?P<way2>')}){_LAST_OF_THEM}", re.I), ""),
    (re.compile(rf"{_QUANTITY_SAID}(?:(?:가장|제일)\s*)?{_WAY_SAID}\s*(?:것|거|순|순서)(?:들)?\s*(?:부터|먼저)", re.I), ""),
    (re.compile(r"(?P<of>디스크)\s*(?:를|을)?\s*(?:(?:가장|제일)\s*)?(?P<much>많이|적게)\s*(?:차지하는|차지한|쓰는|사용하는)\s*(?:순서|순)(?:으로|대로)?(?![가-힣])", re.I), ""),
    (re.compile(rf"(?<=중)(?P<from>에서?)?\s+(?:가장|제일)\s*오래된{_LAST_OF_THEM}|오래된\s*(?:것|거|순)(?:들)?\s*(?:부터|먼저)", re.I), " 오래된 순"),
    (re.compile(r"(?<![\w.])(?P<n>\d{1,3})\s*(?:v?cpus?|코어|cores?)\s*(?=이상|이하|초과|미만|넘는|인(?=\s))", re.I), r"CPU \g<n>개 "),
)


def in_columns(request: str) -> str:
    """The sentence with those written the one way the readers below know."""
    text = " ".join((request or "").split())
    if len(text) > 200 or not _VM.search(text):
        return text

    def as_order(m: "re.Match[str]") -> str:
        g = m.groupdict()
        of, way = g.get("of") or g.get("of2") or "", g.get("way") or g.get("way2") or {"많이": "큰", "적게": "작은"}.get(g.get("much") or "", "")
        counted = bool(re.search(r"cpu|코어", of, re.I))
        much = ("많은" if counted else "큰") if way in ("큰", "많은") else ("적은" if counted else "작은")
        return f"{g.get('from') or ''} {of} {much} 순"
    for rx, said in _OTHER_WORDS:
        text = " ".join(rx.sub(said or as_order, text).split())
    return text


_EXACTLY = re.compile(r"(?:(?P<cpu>v?cpu|코어)\s*(?:수\s*)?(?:가|이)?\s*(?P<n>\d{1,3})\s*(?:개|코어)|(?P<memory>메모리)\s*(?:가|이)?\s*(?P<gb>\d{1,4})\s*(?:gb|gib|기가)(?:바이트)?)\s*(?:인|짜리)(?=\s|$)", re.I)


def sizes(text: str) -> Tuple[Dict[Tuple[str, str], "vm_counts.Bound"], str]:
    """vm_counts._bounds, and "CPU 8개인": just so many."""
    bounds, text = vm_counts._bounds(text)
    exact = list(_EXACTLY.finditer(text))
    if len(exact) != 1 or re.search(r"아닌|아니|말고|빼고|제외", text):
        return bounds, text
    m = exact[0]
    what, many = ("CPU", f"{m.group('n')}개") if m.group("cpu") else ("메모리", f"{m.group('gb')}GB")
    return dict(bounds, **{f"{what} =": vm_counts.Bound(f"{what} {many}인", float(m.group("n") or m.group("gb")))}), f"{text[:m.start()]} {text[m.end():]}"


def _the_first(text: str) -> str:
    """"esx08 의 꺼진 VM 오래된 순 3개" for "esx08 의 꺼진 VM 중 가장 오래된 3개", "" for any sentence that has another word in it."""
    def said(m: "re.Match[str]", order: str) -> str:
        g = m.groupdict()
        return " ".join(f"{g.get('where') or ''} {g.get('of_them') or ''} {g.get('on') or g.get('on2') or ''} {g['vm']} {order} {g['n']}개".split())
    for m in filter(None, (rx.fullmatch(text) for rx in _THE_FIRST)):
        return said(m, "오래된 순" if m.group("old") else "최신순")
    for m in filter(None, (rx.fullmatch(text) for rx in _FIRST_BY)):
        many, large = re.search(r"cpu|코어", m.group("of"), re.I), m.group("end").lower() in ("상위", "top")
        return said(m, f"{m.group('of')} {('많은' if many else '큰') if large else ('적은' if many else '작은')} 순")
    m = _FIRST_OF_A_PLACE.fullmatch(text)
    return said(m, "이름순") if m else ""


def _written_as_order(request: str) -> str:
    """The sentence with such an order written as "메모리 큰 순"; any other as it is."""
    text = in_columns(request)
    if _ORDER.search(text):
        return re.sub(r"(?:상위|top)\s*(?=\d)", "", text, flags=re.I)
    first = _the_first(text)
    if first:
        return first
    if not _HOW_MANY.search(text) or not _VM.search(text):
        return text
    top = _TOP_OF.search(text)
    if top:
        many = re.search(r"cpu|코어", top.group("of"), re.I)
        way = ("많은" if many else "큰") if top.group("end") == "상위" else ("적은" if many else "작은")
        return f"{text[:top.start()]}{top.group('of')} {way} 순 {text[top.end():]}"
    large = list(_LARGE_ONES.finditer(text))
    if len(large) != 1:
        return text
    m = large[0]
    rest = re.sub(r"(?<=\s)(?:것|거)(?:들)?\s*(?=\d)", "", f"{text[:m.start()]} {text[m.end():]}")
    return " ".join(f"{rest} {m.group('of') or m.group('cpu')} {m.group('way') or m.group('much')} 순".split())


# "디스크를 가장 많이 할당받은 VM 5개" was the first VMs with "조건으로 적용하지 않았습니다". What a VM was given is a column of the table with the datastores
# alone, so that table is asked for -- used_GB, which "디스크 큰 순" sorts by, is what it takes up now. The whole sentence; a place, a power state or a
# period beside it is read as before.
_GIVEN_DISK = re.compile(rf"\s*(?:디스크\s*(?:를|을|가)?\s*(?:가장|제일)\s*많이\s*할당\s*(?:받은|된|한)\s*(?:{_VM.pattern})(?:\s*들)?(?:\s*(?:상위|top)?\s*(?P<n>\d{{1,2}})\s*(?:개|대)?)?"
                         rf"|디스크\s*할당량\s*(?:이|은)?\s*(?:가장|제일)\s*(?:큰|많은)\s*(?:{_VM.pattern})(?:\s*들)?(?:\s*(?P<n2>\d{{1,2}})\s*(?:개|대)?)?)"
                         r"(?:\s*(?:은|는|을|를|이|가|만))?(?:\s*(?:목록|리스트|순위))?(?:\s*(?:뭐야|뭐예요|무엇인가요|(?:좀\s*)?(?:보여|알려|찾아)\s*(?:줘요?|주세요|줄래요?)))?\s*[?.!~]*\s*", re.I)


def by_given_disk(request: str) -> str:
    """The sentence whose answer has them in that order, "" for any other."""
    m = _GIVEN_DISK.fullmatch(request or "") if len(request or "") <= 100 else None
    return f"디스크를 가장 많이 할당받은 VM {m.group('n') or m.group('n2') or 5}개와 그 VM들이 쓰는 데이터스토어" if m else ""


_ONLY_SO_MANY = re.compile(r"(?:(?:그럼|그러면|상위|top)\s*)*(?P<n>\d{1,2})\s*(?:개|대)\s*(?:만)?(?:\s*(?:좀\s*)?(?:보여|알려)\s*(?:줘요?|주세요|줄래요?))?\s*[?.!~]*", re.I)


def so_many_given_disk(last: str, request: str) -> str:
    """"3개만" under that ranking: its first three. By itself it was three VMs of the table in no order."""
    n = _ONLY_SO_MANY.fullmatch((request or "").strip()) if len(request or "") <= 40 else None
    ranked = re.match(r"\s*디스크를 가장 많이 할당받은 VM \d{1,2}개와 그 VM\s*들이 쓰는 데이터스토어", last or "")
    return by_given_disk(f"디스크를 가장 많이 할당받은 VM {n.group('n')}개") if n and ranked and int(n.group("n")) else ""


_BY_USE = re.compile(r"(?:(?<![a-z])v?cpu(?![a-z])|메모리|(?<![a-z])memory(?![a-z]))\s*(?:을|를)?\s*(?:사용량|실사용량?|(?:많이|적게)\s*(?:쓰는|쓴|사용하는|사용한|먹는))\s*(?:이|가)?\s*(?:큰|작은|많은|적은|높은|낮은)?\s*(?:순서|순)(?:으로|대로)?(?![가-힣])", re.I)


def by_use(request: str) -> bool:
    """"켜진 VM 메모리 사용량 높은 순": what the VMs use now is Operations'. "사용량" took it to the disk sweep, and "많이 쓰는 순" to a list in no order."""
    return bool(_VM.search(request or "") and _BY_USE.search(request or "") and not re.search(r"디스크|스토리지|(?<!사)용량|공간|disk|storage", request or "", re.I))


class Scope(NamedTuple):
    place: str
    kind: str                                              # a key of KINDS, "" when the sentence does not say it
    sure: bool                                             # a name by its shape, in the place's own form: nothing else it could be
    states: Optional[FrozenSet[str]]                       # the power states asked for, None for any
    ask: "vm_counts.Asked"                                 # the guest OS, and whether it is a list or a count
    bounds: Tuple["vm_counts.Bound", ...]
    snapshots: Optional[bool]
    said: str                                              # the conditions in the sentence's own words, for a later one that refines it
    rest: str = ""                                         # the sentence without the place
    whole: bool = False                                    # "ks-mgmt 도메인의": said to be a whole environment, no object of this inventory
    joined: bool = False                                   # "의", "에서" … behind it
    order: str = ""                                        # "memory_GiB desc", "" when none is asked for
    # Of the VMs of a creation period (vm_period):
    made: Optional["snapshot_ask.Asked"] = None            # the period
    few: int = 0                                           # "5개"
    beside: str = ""                                       # words of the sentence that are not applied ("web")
    whole_read: bool = True                                # vm_age read every word of the sentence
    places: Tuple[str, ...] = ()                           # beside a hardware version: "esx08 과 esx09 의", "esx08 말고"
    out: bool = False                                      # and whether they are left out
    pool: str = ""                                         # the resource pool beside a host ("esx08 의 dev 리소스 풀 VM"), both of which are to hold

    @property
    def version(self) -> str:
        """The hardware version where the words beside the period and a size are that and nothing else ("최근 7일 만든 VM 메모리 16GB 이상 vmx-21"): it went without a word there, and
        the rows are cut by it. Without a size the line says that it was not applied, as it did."""
        return vm_conditions.only_a_hardware_version(self.beside) if self.beside and self.bounds and self.made is not None else ""

    @property
    def beside_said(self) -> str:
        return f"하드웨어 버전 {self.version} 조건도 적용했습니다." if self.version else f"문장의 '{self.beside}' 은(는) 조건으로 적용하지 않았습니다." if self.beside else ""

    @property
    def beyond_power(self) -> bool:
        return bool(self.ask.system or self.bounds or self.snapshots is not None)


def _conditions(rest: str) -> Optional[Tuple[Optional[FrozenSet[str]], "vm_counts.Asked", Tuple["vm_counts.Bound", ...], Optional[bool]]]:
    """(power states, guest OS and list or count, bounds, snapshots) of "꺼진 VM 목록", None when a word of it is not read."""
    text = _ORDER.sub(" ", rest)
    snaps = list(_SNAPSHOTS.finditer(text))
    if len(list(_ORDER.finditer(rest))) > 1 or len(snaps) > 1 or vm_counts._EITHER.search(text):
        return None
    text = _SNAPSHOTS.sub(" ", text)
    if "스냅샷" in text:
        return None
    bounds, text = sizes(text.lower())
    text = re.sub(r"(?<=\s)(?:이고|이면서|인데|인)(?=\s)", " ", f" {text} ")
    states = vm_conditions.power_asked(text)
    if states == vm_conditions.STATE_UNREAD:
        return None
    ask, _ = vm_conditions.vms_asked(text) or (None, "")
    if ask is None or ask.kind != "vm" or ask.want == vm_counts.CONFIRM or ask.limits:
        return None
    if states is None and ask.power:
        states = frozenset(("powered" + ask.power,))
    return states, ask, tuple(bounds.values()), (bool(snaps[0].group("some")) if snaps else None)


def _is_a_name(place: str, request: str) -> bool:
    return bool(re.search(r"[-_.\d]", place)) and name_in_sentence(request).lower() == place.lower() and not plainask.is_no_name(place)


def asked(request: str) -> Optional[Scope]:
    """The place and the conditions of a sentence that is nothing but those, else None."""
    text = _written_as_order(request)
    found = _PLACE.match(text) if len(text) <= 160 else None
    if not found or vm_conditions.left_out(text) is not None:
        return None
    place = found.group("place")
    kind = next((key for key in KINDS if found.group(key)), "")
    if _VM.fullmatch(place) or re.fullmatch(r"v?cpus?", place, re.I) or not kind and not re.search(r"[A-Za-z]", place) or vm_counts.is_a_system(place) and not kind:
        return None
    read = _conditions(found.group("rest"))
    if read is None:
        return None
    states, ask, bounds, snapshots = read
    return Scope(place, kind, bool(found.group("joint") or kind) and _is_a_name(place, text), states, ask, bounds, snapshots, _ORDER.sub(" ", found.group("rest")).strip(), found.group("rest").strip(),
                 bool(found.group("whole")), bool(found.group("joint")), order(text))


_ON_AN_ADDRESS = re.compile(rf"^\s*(?:(?:그럼|그러면)\s+)?(?:(?:esxi?\s*)?(?:호스트|서버)\s*)?{ip_owner._ADDRESS}\s*(?P<host>(?:인\s*)?(?:esxi?\s*)?(?:호스트|서버)\s*)?(?:에\s*(?:있는|올라간|올라가\s*있는)|에서\s*(?:도는|돌고\s*있는)?|의)\s*(?P<rest>\S.*)$", re.I)


def on_an_address(request: str, name: str = "") -> Optional[Tuple[str, str]]:
    """(the address, the rest) of "10.0.0.21 에 있는 VM 메모리 큰 순으로", "… VM 중 꺼진 것만": what ip_owner.on_a_host_asked, which takes the list
    alone, does not read. Only where the rest is conditions read here -- the address went without a word (159, 12-25)."""
    m = _ON_AN_ADDRESS.match(" ".join((request or "").split())) if len(request or "") <= 160 else None
    if not m or name.strip() and name.strip().lower() not in (m.group("ip").lower(), (request or "").strip().lower()) or ip_owner.on_a_host_asked(request, name) is not None:
        return None
    if not m.group("host") and re.fullmatch(r"\d\.\d\.\d\.\d{1,3}", m.group("ip")):
        return None                                        # a version sooner than an address (ip_owner)
    rest = m.group("rest")
    scope = asked(f"host-0 호스트의 {rest}")
    few = _HOW_MANY.search(re.sub(r"(?<=[개대])만", "", rest))
    if scope is None and few:
        # "… 에 있는 VM 5개만": how many to show (tools.infer_sort_top reads the number off the sentence) of a list read whole.
        scope = asked(f"host-0 호스트의 {re.sub(r'(?<=[개대])만', '', rest)}")
        rest = re.sub(r"(?<=[개대])만", "", rest)
    return (m.group("ip"), rest) if scope is not None and scope.place == "host-0" \
        and (scope.states is not None or scope.order or scope.beyond_power or few and scope.ask.want == vm_counts.LIST) else None


def ordered(request: str) -> Optional[Scope]:
    """"꺼진 VM 메모리 큰 순" of the whole vCenter: conditions read here and an order. The REST list has neither beside the other -- the
    order went without a word (12-24) -- and "VM 이름순", "VM CPU 많은 순" went the same way."""
    text = _written_as_order(request)
    if len(text) > 160 or not order(text) or vm_conditions.left_out(text) is not None:
        return None
    read = _conditions(text)
    if read is None or read[1].want != vm_counts.LIST or read[3] is not None:
        return None                                        # the snapshot sweep says which words it did not read
    states, ask, bounds, _ = read
    if ask.system or order(text).startswith("memory") and states is None and not bounds and (_ORDER.search(" ".join((request or "").split())) or re.search(r"(?:가장|제일)\s*(?:큰|많은|작은|적은)", request)):
        return None                                        # the guest OS list answers its own; the REST list has that order ("메모리가 가장 큰 VM 3개" too), with no bound beside it
    if states is None and not bounds and re.search(r"(?<!sorted )(?<!ordered )by name\b", text, re.I):
        return None                                        # "VM by name" may as well ask for one VM: no order is said
    if order(text) == "created desc" and not bounds and re.search(_CREATED, text):
        return None                                        # the creation sweep has that order, and only that one
    return Scope("", "", True, states, ask, bounds, None, " ".join(_ORDER.sub(" ", text).split()), order=order(text))


# What a disk was given, or what is left, and not what it takes up now.
GIVEN = re.compile(r"할당|프로비저닝|여유|남은|provision|free", re.I)


def by_disk(request: str) -> Optional[Scope]:
    """"디스크 500GB 넘는 VM", "디스크 1TB 이상인 꺼진 VM 목록": the bound with nothing beside it but power, CPU, memory and an order. The REST list has
    no disk column. Not "디스크 할당 …": the column is what they take now. Nor has it "CPU 8개인", and "메모리 16GB 이상 꺼진 VM 몇 대야?" was the count of
    all that are off; of two bounds it went by the first."""
    text = _written_as_order(request)
    if len(text) > 160 or not _VM.search(text) or GIVEN.search(text) or vm_conditions.left_out(text) is not None:
        return None
    text = re.sub(r"(초과|미만|이상|이하)\s*하는(?=\s)", r"\1", text)
    text = re.sub(r"(디스크|disk)\s*(?:용량|크기|사이즈|사용량)(?=\s*(?:이|가)?\s*\d)", r"\1", text, flags=re.I)
    read = _conditions(text)
    if read is None or read[1].system or read[3] is not None or not read[2] or read[1].want != vm_counts.COUNT and len(read[2]) < 2 and not any(b.said.startswith("디스크") or b.said.endswith("인") for b in read[2]):
        return None
    return Scope("", "", True, read[0], read[1], read[2], None, " ".join(_ORDER.sub(" ", text).split()), order=order(text))


_MANY_OF_THEM = re.compile(rf"(?<=중)(?:에서?)?\s*(?P<large>{_LARGE_ONES.pattern})\s*(?:것|거)(?:들|부터)?", re.I)
_THEN_SNAPSHOTS = re.compile(rf"(?P<vms>{snapshot_ask._VM}\s*중(?:에서?)?)\s*(?P<snap>{_SNAPSHOTS.pattern})\s*(?=것|거|{snapshot_ask._VM})", re.I)


def without_order(request: str) -> str:
    return " ".join(_ORDER.sub(" ", request or "").split()) if order(request) else request


def disk_line(scope: Scope) -> str:
    """Which size it is: what a thin disk takes is less than what it was given."""
    said = ", ".join(b.said for b in scope.bounds if b.said.startswith("디스크"))
    return f"{said} — 디스크는 지금 차지한 용량(used_GB)으로 골랐습니다." if said else ""


def order(request: str) -> str:
    """"memory_GiB desc" of "… 메모리 큰 순으로", "" when no column of the list is asked for."""
    text = _written_as_order(request)
    said = _ORDER.search(text)
    if said and re.search(r"[가-힣]\s*(?:지|때(?:가|부터)?|시각(?:이)?|날짜(?:가)?)\s*$", text[:said.start()]) and re.match(r"(?:최근|최신|오래된)", said.group().strip()):
        return ""                                          # "꺼진 지 오래된 순": since when they are off, which no column says
    if said and (re.search(_CREATED, said.group()) or re.match(r"(?:최근|최신|오래된)", said.group().strip())):
        return "created asc" if re.search(r"오래된|오름", said.group()) else "created desc"
    asked_for = vm_counts.order_asked(re.sub(r"\s*정렬.*$", "", said.group()).strip()) if said else ""
    return "" if asked_for == vm_counts.UNREAD_ORDER else asked_for


_OF_IT = r"(?:에\s*(?:있는|속한|올라간)|에서\s*(?:도는|돌고\s*있는)?|안의|의|에)"
_POOL_SAID = rf"(?P<pool>{vm_conditions._A_POOL})\s*(?:리소스\s*풀|resource\s*pool|풀)"
_ONE_PLACE = rf"(?P<at>{vm_conditions._PLACE_NAME})(?:\s*(?:호스트|클러스터))?"
_TWO_AT_ONCE = tuple(re.compile(rf"(?P<front>{shape}\s*(?:{_OF_IT}\s*)?)(?P<rest>\S.*)", re.I) for shape in (
    rf"{_ONE_PLACE}\s*(?:{_OF_IT}\s*)?{_POOL_SAID}", rf"{_POOL_SAID}\s*(?:{_OF_IT}\s*)?{_ONE_PLACE}"))
_ONE_THEN_THE_OTHER = tuple(re.compile(rf"(?P<front>{first}\s*(?:{_OF_IT}\s*)?(?P<rest>{_VM.pattern})(?:\s*들)?\s*중(?:에서?|에)?\s*{then}\s*에\s*(?:있는|속한)\s*(?:것|거)(?:들)?(?:만)?)(?P<more>.*)", re.I)
                            for first, then in ((_ONE_PLACE, _POOL_SAID), (_POOL_SAID, _ONE_PLACE)))
# Not "esx08, esx09 VM": with no particle the names may as well be those of the VMs. An ESXi host's is no VM's.
_HOSTS_AND_VMS = re.compile(rf"(?P<front>(?P<names>esxi?-?\d[\w.-]*(?:\s*(?:,|와|과|이랑|랑|하고|및|또는|(?<=\s)(?:and|or)(?=\s))\s*esxi?-?\d[\w.-]*)+)\s+)(?P<rest>(?:(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는)\s+)?(?:{_VM.pattern}).*)", re.I)


_VMS_ON = re.compile(rf"(?:(?:list|show(?:\s+me)?|all|the)\s+)*(?P<front>\S.*?\s+)??vms\s+(?:on|in)\s+(?:the\s+)?(?:(?:hosts?|clusters?)\s+)?{vm_conditions._PLACE_NAMES}\s*[?.!]*", re.I)
_EACH_ITS_VMS = re.compile(rf"^(?P<one>esxi?-?\d[\w.-]*)\s*(?:의|에\s*있는)\s*(?:{_VM.pattern})\s*(?:과|와|이?랑|하고|및|,)\s*(?P<two>esxi?-?\d[\w.-]*)\s*(?:의|에\s*있는)\s*(?={_VM.pattern})", re.I)


def _joint(request: str) -> Optional[Tuple[Scope, str, str]]:
    """(the value, the words that say where, the rest) of the VMs of more than one place, or of a host and a pool at once."""
    text = _EACH_ITS_VMS.sub(r"\g<one>, \g<two> 의 ", " ".join((request or "").split()))
    if len(text) > 160 or not _VM.search(text) or re.search(r"gpu|그래픽", text, re.I) or vm_conditions.left_out(text) is not None:
        return None
    names: Tuple[str, ...] = ()
    pool = front = rest = ""
    for shape in (*_ONE_THEN_THE_OTHER, *_TWO_AT_ONCE):
        found = shape.fullmatch(text)
        if found:
            pool, names = found.group("pool").strip("'\""), (found.group("at"),)
            front, rest = found.group("front"), found.group("rest") + (found.groupdict().get("more") or "")
            break
    if not names:
        there, found = _VMS_ON.fullmatch(text), _HOSTS_AND_VMS.fullmatch(text)
        if there:
            text = f"{there.group('names')} 의 {there.group('front') or ''}VM"
        names, out, rest = vm_conditions.several_places(text)
        if found and not names:
            names, rest, out = tuple(dict.fromkeys(re.findall(vm_conditions._PLACE_NAME, found.group("names"), re.I))), found.group("rest"), False
        if out or len(names) < 2:
            return None
        front = text[:-len(rest)]
    if pool and re.search(r"중(?:에서?|에)?\s", front):
        front = f"{names[0]} 의 {pool} 리소스 풀의 "         # "… VM 중 dev 리소스 풀에 있는 것": the one form a follow-up is written in
    few = _HOW_MANY.search(sizes(in_columns(rest).lower())[1])
    bare = " ".join(re.sub(rf"(?:상위\s*)?{re.escape(few.group())}만?", " ", rest, count=1).split()) if few and not re.search(r"몇", rest) else rest
    scope = asked(f"host-0 호스트의 {bare}")
    return (scope._replace(places=names, pool=pool), front, rest) if scope is not None and scope.place == "host-0" else None


def joint(request: str) -> Optional[Scope]:
    """"esx08 과 esx09 의 꺼진 VM", "esx08 의 dev 리소스 풀 VM": the first was every VM, and of the second the pool went, each without a word."""
    read = _joint(request)
    return read[0] if read is not None else None


def joint_refined(before: str, request: str) -> str:
    """The sentence for "꺼진 것만", "5개만", "메모리 큰 순으로" under such a list."""
    read = _joint(before)
    if read is None:
        return ""
    few = _FEW_OF_THEM.fullmatch(" ".join((request or "").split()))
    said = f"host-0 호스트의 {_FEW_OF_THEM.sub(' ', read[2]).strip()} {few.group('n')}개" if few else refined(f"host-0 호스트의 {read[2]}", request)
    return re.sub(r"^host-0 호스트의\s*", lambda _m: read[1], said) if said.startswith("host-0 호스트의") else ""


def refined(before: str, request: str, own: bool = True) -> str:
    """The sentence for "꺼진 것만", "메모리 큰 순으로" under such a list: of that place still. "" when it is not read. `own` False: the list was another table's (the VMs
    with a GPU, of a resource pool), and what is read here of the plain list's follow-ups alone would be of every VM: the sentence is written as it always was."""
    before, request = _written_as_order(before), " ".join((request or "").split())
    scope = asked(before) or ordered(before) or by_disk(before)
    if scope is None:
        only, said = vm_conditions.vms_asked(request) or (None, "")
        word = {"on": "켜진", "off": "꺼진"}.get(only.power) or {"꺼진 것만": "꺼진", "켜진 것만": "켜진"}.get(said) if only is not None and not only.kind and not only.system and only.want == vm_counts.LIST else None
        if own and word and plain_list(before):
            # "꺼진 것만" under "VM 목록": it asked for a name ("켜진 것만 보여줘" did not), and under "메모리 32GB 이상 VM 목록" the bound went.
            return f"{word} {' '.join(vm_conditions._without_read_states(before).split())}"
        # "꺼진 VM 목록" and then "메모리 큰 순으로": those, in that order.
        if own and _COUNT_THEM.fullmatch(request) and sizes(before.lower())[0] and plain_list(before):
            return f"{' '.join(re.sub(r'목록|리스트', ' ', before).split())} 몇 대야?"
        if own and _ORDER.search(before) and order(request):
            return ""                                      # with two orders in one sentence the first was taken: "CPU 적은 순" the other way round
        few = _FEW_OF_THEM.search(request) if own else None
        return " ".join(f"{before} {_ORDER.search(request).group().strip()} {few.group('n') + '개' if few else ''}".split()) \
            if order(request) and _ORDER_ALONE.fullmatch((_FEW_OF_THEM.sub(" ", _ORDER.sub(" ", request)) if own else _ORDER.sub(" ", request))) and plain_list(before) else ""
    if _ALL_OF_IT.search(request):
        return ""                                          # "vCenter 전체에서 꺼진 VM 만", "모든 꺼진 VM 만"
    among = _AMONG_THEM.match(request)
    request = request[among.end():] if among else request
    more, state = vm_conditions.vms_asked(_ORDER.sub(" ", request)) or (None, "")
    of = f"{scope.place} {KINDS[scope.kind][1]}의" if scope.kind else f"{scope.place} 의" if scope.place else ""
    few = _FEW_OF_THEM.search(request) if own else None
    if order(request) and _ORDER_ALONE.fullmatch(_FEW_OF_THEM.sub(" ", _ORDER.sub(" ", request)) if own else _ORDER.sub(" ", request)):
        return " ".join(f"{of} {scope.said} {_ORDER.search(request).group().strip()} {few.group('n') + '개' if few else ''}".split())
    if own and _COUNT_THEM.fullmatch(request) and (scope.place or scope.bounds):
        return f"{of} {' '.join(re.sub(r'목록|리스트', ' ', scope.said).split())} 몇 대야?".strip()
    kept = _ORDER.search(" ".join(before.split()))
    by = kept.group().strip() if kept else ""
    if more is not None and (not more.kind or among or re.search(r"(?:머신|vms?)\s*(?:들)?만(?![가-힣])", request, re.I)) and not more.system \
            and more.want == vm_counts.LIST and (more.power or state) and not state.endswith("빼고"):
        word = {"on": "켜진", "off": "꺼진"}.get(more.power) or state.replace(" 것만", "")
        return f"{of} {word} {' '.join((vm_conditions._without_read_states(scope.said) if scope.states is not None else scope.said).split())} {by} {few.group('n') + '개' if few else ''}".strip()
    only = _ONLY.fullmatch(request.strip())                # "메모리 16GB 이상인 것만", "윈도우만", "스냅샷 있는 것만", "10개만"
    narrowed = f"{of} {only.group('what').strip()} {scope.said} {by}".strip() if only else ""
    return narrowed if narrowed and (asked(narrowed) or ordered(narrowed) or by_disk(narrowed)) is not None else ""


_BY_VALUE = {"vm_in_place", "vm_placement", "vm_datastore", "vm_network", "vm_created"}
_OF_NO_VALUE = re.compile(r"리소스\s*풀|폴더|v\s*app|데이터\s*(?:센터|스토어\s*클러스터)|(?<![a-z])(?:resource\s*pools?|folders?|datacenters?)(?![a-z])", re.I)


def of_no_value(request: str) -> bool:
    """Whether it says a pool, a folder, a vApp or a datacenter, which the newer readers do not hold for certain: what they cannot is left to the older ones."""
    return bool(_OF_NO_VALUE.search(request or ""))


def of_a_value(used: Dict[str, Any], last: str, request: str = "") -> bool:
    """`last`: the sentence the answer is kept as; `request`: the user's own. Whether the list just given is one that a value (a place, the power, sizes, a period) was cut by, so that "메모리 큰 순으로" may be read off that value. Any other
    table's list is not: "GPU VM", then "상위 3개", was three of all 188, and "prod 리소스 풀의 올해 만든 VM" went on in the VMs of the other pools (QA of 09e02bb0)."""
    if of_no_value(last) or of_no_value(request):
        return False
    if used.get("op_id") == "get_api_vcenter_vm":
        scope = asked(_written_as_order(last))
        return scope is None or not scope.place or bool(re.fullmatch(r"v?cpu", scope.place, re.I))      # with a place in it, that place was not found
    return str(used.get("query") or "") in _BY_VALUE


# "몇 대야?", "총 몇 대야?" under a list: of those.
_COUNT_THEM = re.compile(r"\s*(?:(?:그럼|그러면|총|전부|모두|다)\s*)*몇\s*(?:대|개)(?:야|예요|이야|인가요|지|나\s*(?:돼요?|되나요|있어요?))?[\s?.!~]*")
_FEW_OF_THEM = re.compile(r"(?<![\w.])(?P<n>\d{1,3})\s*(?:개|대)(?:만)?(?![가-힣])")
_ORDER_ALONE = re.compile(r"\s*(?:(?:좀\s*)?(?:보여|정렬해)\s*(?:줘요?|주세요))?[\s.?!]*")


# Said of many: a list, a count, or VMs picked by their state. "VM 상태" + name="ks-vcs9-mgmt" is of the vCenter's own VM, which is in its own
# inventory by the same name (code review of 894f3e42: the whole list came in its place).
_OF_MANY = re.compile(r"목록|리스트|\blist\b|몇\s*(?:대|개)|개수|대수|모든|전체|전부|(?:큰|작은|많은|적은|높은|낮은|이름|최신|오래된)\s*순|(?:가상\s*머신|vms?)\s*들|"
                      r"(?:의|에\s*있는|에서)\s*(?:모든\s*|전체\s*)?(?:가상\s*머신|vms?)\s*(?:을\s*|를\s*)?(?:보여|알려)", re.I)
# A state or a bound picks among many only where nothing asks it of one: "VM 메모리 16GB 이상이야?", "켜진 VM 인지 알려줘" are of the VM named.
_PICKED = re.compile(r"(?:꺼진|꺼져\s*있는|켜진|켜져\s*있는|중지된|켜지지\s*않은|꺼지지\s*않은)\s*(?:가상\s*머신|vms?)|\d\s*\S*\s*(?:이상|이하|초과|미만)", re.I)
_OF_ONE = re.compile(r"(?:이|그|저|해당)\s*(?:가상\s*머신|vm)|(?:이야|인가|인지|이지|이죠|이니|이에요|예요|입니까|인가요|맞|여부)|\?\s*$", re.I)


def lists_all_of(request: str, name: str) -> bool:
    """Whether the sentence is a list or a count of VMs and `name` its whole place ("ks-m01 VM 목록", "ks-m01 의 꺼진 VM", "VM 목록"): the gateway,
    which knows ks-m01 for this vCenter's own domain, then does not send the name as an object's."""
    text = request or ""
    if not _OF_MANY.search(text) and not (_PICKED.search(text) and not _OF_ONE.search(text)):
        return False
    scope = asked(request)
    return scope.place.lower() == name.strip().lower() and not scope.kind if scope is not None else plain_list(request)


_VMS_OF_A_KIND = re.compile(rf"\s*(?:\d{{1,3}}\s*번\s*)?(?:(?P<datastore>데이터\s*스토어)|호스트)\s*(?:의\s*)?(?:{_VM.pattern})\s*목록\s*", re.I)


def vms_of_a_kind(request: str) -> str:
    """The kind in "1번 데이터스토어 VM 목록", whole: a model that has read the table sends that with the row's own name in `name`, and every VM of the
    vCenter came with no word on it (159, 12-25). "" for any other sentence."""
    m = _VMS_OF_A_KIND.fullmatch(request or "")
    return "" if m is None else "datastore" if m.group("datastore") else "host"


def counts_them(request: str) -> bool:
    """"꺼진 VM 몇 대야?": of the VMs, by their power and bounds alone."""
    read = _conditions(" ".join((request or "").split())) if _VM.search(request or "") and len(request) <= 160 else None
    return read is not None and read[1].want == vm_counts.COUNT and read[3] is None and not read[1].system


def plain_list(request: str) -> bool:
    """A list of the whole vCenter's VMs by nothing but power state and bounds: what an order alone can go on from."""
    text = " ".join((request or "").split())
    read = _conditions(text) if len(text) <= 160 and _VM.search(text) and vm_conditions.left_out(text) is None else None
    return read is not None and read[1].want == vm_counts.LIST and read[3] is None and not read[1].system


_ALL_OF_IT = re.compile(r"전체|모든|전부|모두|(?<![a-z])(?:vcenter|all|every)(?![a-z])", re.I)
_AMONG_THEM = re.compile(r"\s*(?:(?:그|이|저)\s*(?:목록\s*)?중(?:에서|에)?|(?:여기|거기)(?:에)?서)\s+")
_ONLY = re.compile(r"(?P<what>.{1,40}?)\s*(?:(?:것|거|건|애)(?:들)?\s*)?만\s*(?:(?:좀\s*)?(?:보여|알려|뽑아|찾아)\s*(?:줘요?|주세요))?[\s.?!]*")


def place_beside_vms(request: str) -> str:
    """The name in front of a list of VMs whose other words are not read here ("mgmt-cluster 의 Tools 꺼진 VM"), else ""."""
    found = _PLACE.match(" ".join((request or "").split()))
    if not found or not (found.group("joint") or any(found.group(k) for k in KINDS)) or not _VM.search(found.group("rest")):
        return ""
    return found.group("place") if _is_a_name(found.group("place"), request) else ""


# ---- the place in the inventory ----
def _ref(value: Any) -> str:
    return str(getattr(value, "_moId", "") or "")


_SAID_ORDER = {"memory_GiB": "메모리가 {} 순", "cpu_count": "CPU 가 {} 순", "used_GB": "디스크 사용량이 {} 순"}


_NOT_READ = {"memory_GiB": "메모리를", "cpu_count": "CPU 수를", "used_GB": "디스크 사용량을", "created": "생성일을"}


def order_line(order_by: str, rows: Sequence[Dict[str, Any]] = ()) -> str:
    """"메모리가 큰 순입니다.": the first line did not say that the rows are in the order asked for. `rows`: those it is said of -- the ones the
    column was not read of are at the end, and said to be."""
    column, _, way = order_by.partition(" ")
    last = sum(1 for r in rows if r.get(column) is None)
    line = _order_said(column, way)
    return f"{line} {last}대는 {_NOT_READ[column]} 읽지 못해 맨 끝에 있습니다." if line and last and column in _NOT_READ else line


def _order_said(column: str, way: str) -> str:
    if column == "name":
        return "이름 역순입니다." if way == "desc" else "이름순입니다."
    if column == "created":
        return "생성일이 오래된 순입니다." if way == "asc" else "생성일이 최근인 순입니다."
    much = ("많은", "적은") if column == "cpu_count" else ("큰", "작은")
    return _SAID_ORDER[column].format(much[way == "asc"]) + "입니다." if column in _SAID_ORDER else ""


_AN_ORDER = re.compile(r"[가-힣]+\s*(?:순서|순)(?:으로|대로|로)?(?=\s|$|[?.!,])|내림\s*차순|오름\s*차순")
UNSORTED = "물은 순서로는 정렬하지 못했습니다."


def unread_order(request: str) -> bool:
    """Whether a list of VMs was asked for in an order no column of it has ("꺼진 VM 중요도 순으로"), or in one the REST list loses beside a
    power state ("꺼진 우분투 VM 메모리 큰 순")."""
    text = (request or "").lower()
    if _AN_ORDER.search(text) and order(text) and vm_counts.says_a_state(text):
        return True
    return bool(_AN_ORDER.search(text) and _VM.search(text) and not order(text) and not any(words.search(text) for _column, words in vm_counts._COLUMNS))


class Placed(NamedTuple):
    name: str                                              # as vCenter has it
    kind: str
    twins: int                                             # how many of that kind have the name
    holds: Callable[[Dict[str, Any]], Optional[bool]]      # whether a raw VM row is in it, None when that could not be read
    unread: Tuple[str, ...] = ()                           # the kinds whose names were not read: one of them may have the name too

    @property
    def said(self) -> str:
        return f"{self.name} {KINDS[self.kind][1]}"


class Several(Placed):
    """More than one place, or all but those."""
    __slots__ = ()

    @property
    def where(self) -> str:
        return KINDS[self.kind][1]

    @property
    def said(self) -> str:
        return self.name


class HostAndPool(Several):
    """The VMs of a host that are in a pool: either may be what was not read of one."""
    __slots__ = ()

    @property
    def where(self) -> str:
        return "호스트나 리소스 풀"


def together(places: Sequence[Placed], out: bool) -> Placed:
    def holds(row: Dict[str, Any]) -> Optional[bool]:
        found = [p.holds(row) for p in places]
        inside = True if True in found else None if None in found else False
        return inside if inside is None else inside is not out
    return Several(", ".join(p.said for p in places) + (" 제외" if out else ""), places[0].kind, 1, holds)


def in_both(place: Placed, pool: Placed) -> Placed:
    """The VMs of a host that are in a pool as well."""
    def holds(row: Dict[str, Any]) -> Optional[bool]:
        found = (place.holds(row), pool.holds(row))
        return False if False in found else None if None in found else True
    return HostAndPool(f"{place.said}의 {pool.said}", place.kind, 1, holds)


EVERYWHERE = Placed("", "", 1, lambda row: True)
_PROP = {"cluster": "runtime.host", "host": "runtime.host", "datastore": "datastore", "network": "network", "pool": "resourcePool"}


def placed(name: str, kind: str, tops: FrozenSet[str], above: Dict[str, Tuple[str, str]], twins: int = 0) -> Placed:
    """`tops`: the ids of the objects of that name -- of a cluster, its hosts. `above`: id -> (kind, its parent's id) of everything read on the
    way up; a host's is ("host", its cluster's name). A step that was not read is None and not "elsewhere": "VM 이 없습니다" is what someone
    deletes a cluster on."""
    def where(moid: str) -> Optional[bool]:
        centre = False
        for _ in range(64):
            if moid in tops:
                return True
            of, up = above.get(moid, ("", ""))
            if kind in ("cluster", "host", "datastore", "network"):
                return False if of and (up or kind != "cluster") else None
            if not of:
                # Past a datacenter the only object not read is the inventory's root. A pool's chain ends in the cluster's or the host's own.
                return False if centre or kind == "pool" and moid and not moid.startswith("resgroup") else None
            centre = centre or of == "datacenter"
            if centre and kind == "datacenter" or not up and centre:
                return False
            if not up:
                return None
            moid = up
        return None                                        # it goes round

    def holds(row: Dict[str, Any]) -> Optional[bool]:
        value = row.get(_PROP.get(kind, "parent"))
        if kind == "network" and isinstance(value, (list, tuple)) and not value:
            return False                                   # a VM may have no network; each has a datastore
        found = [where(i) for i in map(_ref, value if isinstance(value, (list, tuple)) else [value]) if i]
        return True if True in found else None if None in found or not found else False
    return Placed(name, kind, twins or max(1, len(tops)), holds)


# ---- the rows ----
PROPERTIES = ["name", "guest.guestFullName", "config.guestFullName", "runtime.powerState", "config.template", "config.hardware.numCPU", "config.hardware.memoryMB",
              "config.createDate", "summary.storage.committed", "config.version", "snapshot", "runtime.host", "datastore", "network", "resourcePool", "parent"]
_COLUMN = {"CPU": "cpu_count", "메모리": "memory_GiB", "디스크": "used_GB"}


class Picked(NamedTuple):
    rows: List[Dict[str, Any]]
    inside: int                                            # the VMs of the place
    unplaced: int                                          # that do not say where they are
    unread: int                                            # in the place, and one of the conditions could not be read


def _meets(row: Dict[str, Any], raw: Dict[str, Any], scope: Scope) -> Optional[bool]:
    said: List[Optional[bool]] = []
    if scope.states is not None:
        state = row["power_state"].lower().replace("_", "")
        said.append(state in scope.states if state else None)
    if scope.ask.system is not None:
        judged = vm_counts._judge(row, scope.ask)
        said.append(None if judged is None else judged is not scope.ask.left_out)
    for bound in scope.bounds:
        value, way = row.get(_COLUMN[bound.said.split()[0]]), bound.said.split()[-1]
        said.append(None if value is None else value >= bound.value if way == "이상" else value > bound.value if way == "초과"
                    else value <= bound.value if way == "이하" else value < bound.value if way == "미만" else value == bound.value)
    if scope.made is not None:
        when = _when(raw)
        low, high = scope.made.start, scope.made.end
        said.append(None if not when else (time.time() - when) // 86400 >= scope.made.min_days if scope.made.min_days is not None else
                    (low is None or low.timestamp() <= when) and (high is None or when < high.timestamp()))
    if scope.version:
        its = vm_conditions.by_hardware_version([{"hardware_version": raw.get("config.version")}], scope.beside)
        said.append(bool(its) if re.search(r"\d", str(raw.get("config.version") or "")) else None)
    if scope.snapshots is not None:
        # vCenter leaves both out for a VM it may not read: not one without snapshots (snapshot_ask.vm_rows).
        said.append(bool(raw.get("snapshot")) is scope.snapshots if raw.get("snapshot") or raw.get("config.version") else None)
    return False if False in said else None if None in said else True


def _when(raw: Dict[str, Any]) -> float:
    when = raw.get("config.createDate")
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp() if isinstance(when, datetime) else 0.0


def beside_a_version(request: str) -> Optional[Scope]:
    """The host, cluster, datastore or network and the sizes beside a hardware version ("esx08 의 vmx-21 인 VM", "하드웨어 버전 21 인 메모리 16GB 이상 VM"), which the table of the
    versions dropped without a word; None where there is none of them, or a word of the rest is not read here. The power state is left to that table, which reads it."""
    names, out, theirs = vm_conditions.several_places(request)
    if names:
        # Read as of the first of them: the other words are to be the ones that are read beside one.
        scope = beside_a_version(f"{names[0]} 의 {theirs}")
        if scope is not None and scope.place.lower() == names[0].lower() and not scope.places:
            return scope._replace(places=names, out=out)
    rest = vm_conditions.version_aside(request) if len(request or "") <= 160 else ""
    if not rest or vm_conditions.left_out(request) is not None:
        return None
    text = re.sub(r"(?<=[대개])만(?![가-힣])", "", rest)
    few = _HOW_MANY.search(sizes(in_columns(text).lower())[1])
    if few:
        text = " ".join(re.sub(rf"(?:상위\s*)?{re.escape(few.group())}(?!\s*(?:이상|이하|초과|미만|넘|인|짜리))", " ", text, flags=re.I).split())
    text = re.sub(rf"({_VM.pattern})\s*중(?:에서?)?\s+(.+?)\s*(?:인\s*)?(?:것|거)(?:들)?(?:만)?(?=\s|[?.!]|$)", r"\2 \1", text, count=1, flags=re.I)
    scope = asked(text)
    if scope is None or scope.whole:
        read = _conditions(_written_as_order(text))
        scope = Scope("", "", True, None, read[1], read[2], read[3], "") if read is not None and read[2] else None
    if scope is None or not scope.place and not scope.bounds or scope.kind in ("pool", "folder", "datacenter"):
        return None
    return scope._replace(states=None)


_A_STATE = re.compile(r"(?:전원\s*(?:이\s*)?)?(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는)(?=\s)|(?<![a-z])(?:powered|turned)[\s-]*(?:on|off)(?![a-z])", re.I)
_LISTING = re.compile(r"(?:목록|리스트|현황|이름|개수|대수)(?:을|를|은|는|만)?(?![가-힣])|(?:몇\s*(?:대|개)\S*)|(?:좀\s*)?(?:보여|알려|찾아|뽑아|조회해|삭제해|지워)\s*(?:줘요?|주세요|줄래요?)|(?<![가-힣])(?:있어요?|있나요?|뭐\S*|전체|모든|전부|모두|다|좀)(?![가-힣])"
                      r"|(?<![a-z])(?:list|show|me|all|the|how\s+many|are\s+there|which|that|get)(?![a-z])|[?.!~,]", re.I)


def beside_no_gpu(rest: str) -> Tuple[Optional[Scope], str]:
    """(the place and the conditions beside "GPU 없는", the words that are not read) of what vm_conditions.gpu_aside leaves. The power state, the order and the number are left to the
    table, which reads them in the sentence itself. The scope is None where nothing of it is read."""
    text = " ".join(_ORDER.sub(" ", in_columns(rest)).split())
    text = re.sub(r"(?<=\s)(?:것|거)(?:들)?만?(?=\s|$)", " ", re.sub(rf"({_VM.pattern})\s*중(?:에서?)?\s+(.+?)\s*(?:인\s*)?(?:것|거)(?:들)?(?:만)?(?=\s|[?.!]|$)", r"\2 \1", text, count=1, flags=re.I))
    text = re.sub(rf"({_VM.pattern})\s*중(?:에서?)?\s+(.+?(?:이상|이하|초과|미만))\s*$", r"\2 \1", text, count=1, flags=re.I)
    few = _HOW_MANY.search(sizes(text.lower())[1])
    text = " ".join(re.sub(rf"{re.escape(few.group())}만?", " ", text, count=1).split()) if few else text
    bare = " ".join(_A_STATE.sub(" ", f"{text} ").split())
    left = " ".join(_LISTING.sub(" ", _VM.sub(" ", bare)).split())
    there = _VMS_ON.fullmatch(bare)
    if there:                                              # "Windows VMs on esx08"
        bare = f"{there.group('names')} 의 {there.group('front') or ''}VM"
    if re.fullmatch(r"(?:만|들|들만|은|는)?", left):
        return None, ""                                    # the VMs, in a state or an order: all of it is read
    both = joint(bare)
    if both is not None:
        return both._replace(states=None), ""
    names, out, theirs = vm_conditions.several_places(bare)
    scope = asked(f"{names[0]} 의 {theirs}" if names else bare)
    if scope is None and not names:
        from . import vm_period
        from .vim_client import _local_now
        made = vm_period.parse(bare, _local_now())
        scope = made if made is not None and not made.beside and made.whole_read else None
        if scope is None:
            read = _conditions(bare)
            scope = Scope("", "", True, None, read[1], read[2], read[3], "") if read is not None else None
    if scope is None or scope.whole:
        return None, re.sub(r"\s*(?:의|에\s*있는|에서|인)$", "", left)
    return scope._replace(states=None, places=names if names else (), out=out), ""


def place_beside_a_version(request: str) -> str:
    """The name in front of such a list, said as a place ("esx08 의 …", "esx08 호스트 …") and by its shape a name, "" otherwise."""
    found = _PLACE.match(" ".join((request or "").split())) if vm_conditions.hardware_version_asked(request) is not None else None
    if not found or not (found.group("joint") or any(found.group(k) for k in KINDS)) or not _VM.search(found.group("rest")):
        return ""
    place = found.group("place")
    return place if re.search(r"[-_.\d]", place) and not vm_conditions.version_words(place) and not plainask.is_no_name(place) else ""


def fitting(raw: List[Dict[str, Any]], scope: Scope, place: Placed) -> Picked:
    """The raw rows that `pick` would keep, for a table that shapes them itself."""
    held = [(r, place.holds(r)) for r in raw]
    inside = [r for r, there in held if there]
    judged = [(r, _meets(row, r, scope)) for r, row in zip(inside, vm_counts.shape(inside))]
    return Picked([r for r, fits in judged if fits], len(inside), sum(there is None for _, there in held), sum(fits is None for _, fits in judged))


def _made_said(scope: Scope) -> str:
    from . import vm_age
    return vm_age.picked_said(scope.made) if scope.made is not None else ""


def beside_line(scope: Scope, place: Placed) -> str:
    """What such a table was cut by beside the version."""
    said = ", ".join(filter(None, (place.said if place.kind else "", *(b.said for b in scope.bounds), "" if scope.snapshots is None else f"스냅샷 {'있음' if scope.snapshots else '없음'}",
                                   vm_counts.phrase(scope.ask._replace(power="")) if scope.ask.system else "", _made_said(scope))))
    return f"{said} 조건도 함께 적용했습니다."


def beside_open(scope: Scope, place: Placed, picked: Picked, named: bool = True) -> str:
    """That, and what the count leaves open. `named` False: the place is said in front already."""
    cut = scope.bounds or scope.made is not None or scope.snapshots is not None or scope.ask.system
    return " ".join(filter(None, (beside_line(scope, place if named else EVERYWHERE) if cut or named and place.kind else "", disk_line(scope), tail(picked, place))))


def pick(raw: List[Dict[str, Any]], scope: Scope, place: Placed) -> Picked:
    held = [(r, place.holds(r)) for r in raw]
    inside = [r for r, there in held if there]
    judged = [(row, _meets(row, r, scope)) for r, row in zip(inside, vm_counts.shape(inside))]
    keep = ["name", *(["guest_os"] if scope.ask.system else []), "power_state", "cpu_count", "memory_GiB", *(["used_GB"] if scope.order.startswith("used_GB") or any(b.said.startswith("디스크") for b in scope.bounds) else [])]
    if scope.order.startswith("created") or scope.made is not None:
        # The day where the user is (VC_TZ), as every other answer: vCenter's UTC day is the day before for a VM made before 09:00 KST. By the
        # time itself first, so that those of one day stay in its order when the rows are sorted by the day.
        judged = [(dict(row, created=_local_date(r.get("config.createDate")) or None), fits)
                  for r, (row, fits) in sorted(zip(inside, judged), key=lambda x: _when(x[0]), reverse=scope.order.endswith("desc"))]
        keep.insert(1, "created")
    return Picked([{k: row.get(k) for k in keep} for row, fits in judged if fits], len(inside), sum(there is None for _, there in held), sum(fits is None for _, fits in judged))


def unplaced_in(place: Placed) -> str:
    return place.where if isinstance(place, Several) else KINDS[place.kind][1]


def tail(picked: Picked, place: Placed) -> str:
    """What the count leaves open."""
    return " ".join(filter(None, (
        f"이름이 {place.name} 인 {KINDS[place.kind][1]}{'이' if place.kind == 'pool' else '가'} {place.twins}개라 합쳐서 셌습니다." if place.twins > 1 else "",
        f"{picked.unread}대는 물은 조건을 읽지 못해 뺐습니다." if picked.unread else "",
        f"{picked.unplaced}대는 어느 {unplaced_in(place)}에 있는지 읽지 못했습니다." if picked.unplaced else "",
        f"{'·'.join(place.unread)} 이름은 다 읽지 못해, 같은 이름이 더 있는지는 확인하지 못했습니다." if place.unread else "")))


def not_applied(place: str, found: bool = True, unread: Tuple[str, ...] = ()) -> str:
    """The gateway takes this out for the default domain's own names, which only it knows (fleet.without_own_name_note): keep the two alike."""
    why = "" if found else "이름을 찾지 못해 " if not unread else f"{'·'.join(unread)} 이름을 다 읽지 못했고 나머지에서는 찾지 못해 "
    return f"'{place}' 은(는) {why}조건으로 적용하지 않았습니다 — 이 vCenter 전체입니다."


# The vCenter or the product itself, and a kind of object by its bare word: no name to look for ("vCenter 의 꺼진 VM", "Cluster 의 VM 목록").
_NO_PLACE = re.compile(r"(?:vcenter|vcsa|vsphere|vcf|vvf|sddc|esxi?|vmware|broadcom|nsx|aria|vsan|tools|inventory|infra(?:structure)?|clusters?|hosts?|datacenters?|datastores?|networks?|folders?|servers?)\W*[\d.]*|\d+\s*v?(?:cpus?|cores?|gi?b|ti?b)", re.I)


def by_power_alone(scope: Scope) -> bool:
    """Whether nothing but one power state cuts the list: what a sweep with a table of its own (the VMs with a GPU) reads too."""
    return not scope.beyond_power and scope.made is None and not scope.beside and (scope.states is None or len(scope.states) == 1)


def looks_named(scope: Scope) -> bool:
    """Whether the word before "의" is to be spoken of when nothing has it: a name by its shape, or any word that is no product and no kind."""
    return scope.sure or scope.joined and bool(re.search(r"[A-Za-z]", scope.place)) and not _NO_PLACE.fullmatch(scope.place) and not plainask.is_no_name(scope.place)


def only_a_pool(words: str) -> str:
    """The name in "prod 리소스 풀", "리소스 풀 prod" where that is all `words` are, "" otherwise."""
    found = _ONLY_A_POOL.fullmatch(words.strip())
    return (found.group("name") or found.group("behind")) if found else ""
