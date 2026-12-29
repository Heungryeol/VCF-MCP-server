"""What a VM list was asked to be narrowed by, and was not (#1135: the 159 run of 12-23 and the sentences beside it).

"하드웨어 버전 11인 VM", "일시 중지된 VM 있어?", "<a datastore no VM uses> 를 쓰는 VM" and "bvx-testvm01 데이터스토어 알려줘" were each
answered with every VM, and nothing said that the condition had not been read. The readers of those conditions are here;
each takes finished forms only (docs/KOREAN-PHRASING-CHECKLIST.md) and leaves any other sentence the reading it had.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, NamedTuple, Optional, Tuple, Union

from . import vm_counts

# ---- the virtual hardware version ----
_VERSION = r"v?0?(\d{1,2})(?![\d.])"
_HW = (r"(?:(?:가상\s*)?하드웨어(?:\s*(?:버전|version))?\s*(?:이|가|은|는|:|=)?\s*(?:vmx\s*-?\s*)?|(?<![a-z0-9])(?:virtual\s+)?(?:hardware|hw)\s*(?:version|버전)?\s*(?:is\s+|of\s+|:|=)?\s*(?:vmx\s*-?\s*)?"
       r"|(?<![a-z0-9_.-])vmx\s*-?\s*)")
_ENGLISH = (r"(?:(?P<lt>older\s+than|earlier\s+than|below|under|lower\s+than|less\s+than)|(?P<gt>newer\s+than|later\s+than|above|over|higher\s+than|greater\s+than)"
                   r"|(?P<le>at\s+most|up\s+to)|(?P<ge>at\s+least))")
_ENGLISH_BEFORE = _ENGLISH + r"\s*(?:vmx\s*-?\s*)?"
_ENGLISH_JUST_BEFORE = re.compile(_ENGLISH + r"\s*$", re.I)                # "below vmx-15"
_HW_ASKED = re.compile(rf"(?:{_HW}(?:{_ENGLISH_BEFORE})?|(?P<bare>(?<![a-z0-9_.-])v?(?=\d{{1,2}}\s*(?:이하|이상|미만|초과)?\s*(?:인\s*)?하드웨어\s*버전)))"
                       rf"{_VERSION}(?!\s*(?:대|개|건|번|gb|gib|%|시|분|일|월)(?![가-힣]*\s*버전))", re.I)
_HW_MORE = re.compile(rf"\s*(?:,|/|·|와|과|이랑|랑|및|또는|이나|나|or|and)\s*(?:vmx\s*-?\s*)?{_VERSION}(?!\s*(?:대|개|건|gb))", re.I)
_HW_RANGE = re.compile(rf"\s*(?:버전\s*)?(?:~|∼|부터|에서|to|through)\s*(?:vmx\s*-?\s*)?{_VERSION}\s*(?:버전\s*)?(?:까지)?", re.I)
_HW_TAIL = re.compile(
    r"\s*(?:버전\s*)?(?:이(?![하상전후])|가|인)?\s*(?:"
    r"(?P<le>이하|or\s+(?:older|lower|below|earlier|less))|(?P<ge>이상|or\s+(?:newer|higher|above|later|greater))|(?P<lt>미만|이전)|(?P<gt>초과|이후)"
    r"|보다\s*(?:더\s*)?(?:(?P<lt2>낮은|오래된|작은|이전|구버전|아래)|(?P<gt2>높은|최신|새로운|큰|이후|위))(?!\s*지\s*않))?"
    r"\s*(?:버전)?\s*(?:인|의|이|가|을|를|은|는)?\s*(?:(?:(?:쓰는|사용하는)\s*)?(?:(?:가상\s*머신|vms?|것|거|건)\s*(?:들)?)?\s*(?:만)?\s*(?:은|는|을|를|이|가)?\s*"
    r"(?P<no>아닌|말고(?!\s*도)|빼고|빼\s*(?:줘|주세요)|뺀|제외한|제외하고|제외|이?\s*외(?:에는|에|의)?(?![가-힣])|(?:(?:are|is)\s+)?(?:excluded|left\s+out)|except(?=\s*[?.!]*\s*$)))?", re.I)
_HW_NOT_A_CONDITION = re.compile(r"\s*(?:버전\s*)?(?:으로|로|까지|에서|보다|지\s*않|미만이\s*아|이하가\s*아|이상이\s*아)", re.I)
# About the version itself: "하드웨어 버전 21 이 지원하는 최대 CPU", "vmx-15 가 뭐야", "버전 21로 업그레이드하는 방법".
_HW_ABOUT = re.compile(r"뭐야|뭔가|무엇|의미|뜻|차이|지원하는|지원되는|방법|절차|어떻게|(?<![a-z])(?:what\s+is|how\s+to|difference|supports?)(?![a-z])", re.I)
_HW_NUMBER_SAID = re.compile(rf"(?:{_HW})(?:\S+\s+){{0,2}}?\d{{1,2}}(?!\d|\s*(?:대|개|건))", re.I)


def one_space(text: str) -> str:
    """The text with each run of white space as one space. The forms here allow it between any two words, and a run of seventy was split
    in every way there is: five seconds in which the server answers no one (review of #1207)."""
    return " ".join((text or "").split())


class HwAsked(NamedTuple):
    fits: Callable[[int], bool]
    said: str                                              # "15 이하", "15 아닌"


def hardware_version_asked(request: str) -> Optional[HwAsked]:
    """The hardware version a sentence picks VMs by, or None when it names none, the form is not one read here, or the sentence turns
    something down that was not read as the version ("21 안 쓰는 VM", "VMs without hardware version 21" gave those of 21)."""
    request = one_space(request)
    ask, end = _hardware_version(request)
    if ask is None:
        return None
    # In front only an English word can turn it down ("Tools 안 깔린 …" is about the Tools); behind, up to "… 중 스냅샷 없는 것".
    before = re.sub(r"[가-힣]+", " ", request[:_HW_ASKED.search(request).start()])
    return None if vm_counts.turned_down(_AMONG.split(_without_read_states(f"{before} , {request[end:]}"), maxsplit=1)[0]) else ask


def _hardware_version(request: str) -> Tuple[Optional[HwAsked], int]:
    """(the version asked for, where its words end)."""
    text = request or ""
    found = _HW_ASKED.search(text)
    if not found or _HW_ABOUT.search(text):
        return None, 0
    first, after = int(found.group(found.lastindex or 0) if (found.lastindex or 0) else 0), found.end()
    span = _HW_RANGE.match(text, after)
    if span:
        low, high = sorted((first, int(span.group(1))))
        tail = _HW_TAIL.match(text, span.end())
        no = tail.group("no")
        said = f"{low}~{high}" + (" 아닌" if no else "")
        return HwAsked(lambda v: (low <= v <= high) != bool(no), said), tail.end()
    numbers = [first]
    more = _HW_MORE.match(text, after)
    while more:
        numbers.append(int(more.group(1)))
        after = more.end()
        more = _HW_MORE.match(text, after)
    tail = _HW_TAIL.match(text, after)
    before = _ENGLISH_JUST_BEFORE.search(text[:found.start()])
    kind = next((k for k in ("le", "ge", "lt", "gt") if found.group(k) or (before and before.group(k))), "") or \
        next((k.rstrip("2") for k in ("le", "ge", "lt", "gt", "lt2", "gt2") if tail.group(k)), "")
    if (not kind and _HW_NOT_A_CONDITION.match(text, after)) or (kind and (len(numbers) > 1 or re.match(r"\s*(?:지|가|이)?\s*않", text[tail.end():]))):
        return None, 0                                     # "21로 업그레이드할 VM", "15보다 낮지 않은": not one of these forms
    tests: Dict[str, Tuple[Callable[[int], bool], str]] = {
        "le": (lambda v: v <= first, f"{first} 이하"), "ge": (lambda v: v >= first, f"{first} 이상"),
        "lt": (lambda v: v < first, f"{first} 미만"), "gt": (lambda v: v > first, f"{first} 초과"),
        "": (lambda v: v in numbers, "·".join(str(n) for n in numbers))}
    fits, said = tests[kind]
    if tail.group("no"):
        return HwAsked(lambda v: not fits(v), f"{said} 아닌"), tail.end()
    return HwAsked(fits, said), tail.end()


def only_a_hardware_version(words: str) -> str:
    """What `words` ask of the hardware version (HwAsked.said) where they are nothing else, "" otherwise."""
    words = one_space(words).strip()
    ask, end = _hardware_version(words)
    found = _HW_ASKED.search(words)
    return ask.said if ask is not None and found and not words[:found.start()].strip() and not words[end:].strip() else ""


def hardware_version_unread(request: str) -> bool:
    """Whether a version stands in the sentence that hardware_version_asked does not read: the list has to say so."""
    request = one_space(request)
    return bool(_HW_NUMBER_SAID.search(request or "")) and not _HW_ABOUT.search(request or "") and hardware_version_asked(request) is None


def without_hardware_version(request: str) -> str:
    """The sentence without the version: "하드웨어 버전 21 VM" asks for no twenty-one rows."""
    return _HW_ASKED.sub(" ", one_space(request)) if hardware_version_asked(request) else request


def _hw_number(row: Dict[str, Any]) -> Optional[int]:
    found = re.search(r"(\d+)", str(row.get("hardware_version") or ""))
    return int(found.group(1)) if found else None


def not_read(key: str, rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], str, str]:
    """(the VMs whose value the table `key` cuts by was not read, what that is with its particle, what the table says of them) for "0대이고, 템플릿 12개": one of them may be there,
    and the VMs of one table are said not to be read in the words it has for a list with some of them in it (#1235 r7)."""
    if key == "vm_created":
        return [r for r in rows if r.get("age_days") is None], "생성일을", "생성일을 모르는 {n}대는 확인하지 못했습니다."
    if key == "vm_hardware_version":
        return [r for r in rows if _hw_number(r) is None], "하드웨어 버전을", "버전을 읽지 못한 VM {n}대는 넣지 않았습니다."
    if key == "vm_tools":
        return [r for r in rows if r.get("version_status") in (None, "", "알 수 없음") and r.get("tools_status") not in ("toolsOld", "toolsNotInstalled")], "Tools 상태를", \
            "Tools 상태를 읽지 못한 VM {n}대는 넣지 않았습니다."
    return [], "", ""


def by_hardware_version(rows: List[Dict[str, Any]], request: str) -> Optional[List[Dict[str, Any]]]:
    """The VMs of the version asked for, None when the sentence asks for none. One whose version was not read is in neither."""
    ask = hardware_version_asked(request)
    if ask is None:
        return None
    return [r for r in rows if (v := _hw_number(r)) is not None and ask.fits(v)]


def hardware_not_read(rows: List[Dict[str, Any]], request: str) -> str:
    """What a list picked by its hardware version says of the VMs whose version was not read; "" when there are none."""
    unread = sum(_hw_number(r) is None for r in rows) if hardware_version_asked(request) else 0
    return f"버전을 읽지 못한 VM {unread}대는 넣지 않았습니다." if unread else ""


def no_such_hardware(rows: List[Dict[str, Any]], request: str) -> str:
    """ "하드웨어 버전 11 인 VM 은 없습니다(전체 146대). 있는 버전: vmx-15 21대, vmx-21 125대." """
    ask = hardware_version_asked(request)
    if ask is None:
        return ""
    tally: Dict[int, int] = {}
    for r in rows:
        v = _hw_number(r)
        if v is not None:
            tally[v] = tally.get(v, 0) + 1
    have = ", ".join(f"vmx-{v:02d} {n}대" for v, n in sorted(tally.items())[:8])
    unread = len(rows) - sum(tally.values())
    return (f"하드웨어 버전 {ask.said}인 VM 은 없습니다(전체 {len(rows)}대)." + (f" 있는 버전: {have}." if have else "")
            + (f" 버전을 읽지 못한 VM {unread}대." if unread else "")).replace("아닌인", "아닌")


UNREAD_HARDWARE = "물은 하드웨어 버전으로 고른 목록이 아닙니다."

# ---- suspended ----
# The state, of a VM or of "the ones": not the act ("VM 을 일시 중지하는 방법"), another thing's ("일시 중지된 작업") or the word's meaning.
_THE_VMS = r"(?:(?<![a-z])vms?(?![a-z])|virtual\s+machines?|가상\s*머신|것|거|건)"
_LISTED = r"(?=\s*(?:들)?\s*(?:$|[?.!~,]|은|는|이|가|을|를|만|도|중|목록|리스트|몇|수|대수|있|없|보여|알려|찾|조회|확인|빼|말고|제외|아닌|외에|이외|전부|모두|다\s|과|와|이랑|랑|하고|및|그리고|또는|혹은|이나|거나|[/·+&]|상관|대신|됐|(?:are\s+)?(?:excluded|left\s+out)|except|excluding|without|but|with|on|in|or|and|please))"
SUSPENDED = re.compile(rf"(?:일시\s*(?:중지|정지|중단)|서스펜드)\s*(?:된|한|되어\s*있는|돼\s*있는|\s*상태(?:인|의)?)\s*{_THE_VMS}{_LISTED}"
                       rf"|(?<![a-z])suspended\s+(?:state\s+)?{_THE_VMS}{_LISTED}|(?:power\s*state|전원\s*상태)\s*(?:is\s+|가\s*|=\s*)?suspended(?![a-z])"
                       rf"|{_THE_VMS}\s+(?:that\s+are\s+|which\s+are\s+|are\s+)?suspended(?![a-z])", re.I)
NOT_SUSPENDED = re.compile(rf"일시\s*(?:중지|정지|중단)\s*(?:되지|(?:돼|되어)\s*있지|하지)\s*않(?:은|는)\s*{_THE_VMS}|일시\s*(?:중지|정지|중단)\s*안\s*된\s*{_THE_VMS}"
                           rf"|(?<![a-z])(?:not|non)[\s-]+suspended\s+{_THE_VMS}|{_THE_VMS}\s+(?:that\s+are\s+|which\s+are\s+|are\s+)?not\s+suspended(?![a-z])", re.I)
# "정지된 VM": switched off. Only the VM's own state: "서비스가 중지된 VM" is another thing.
STOPPED = re.compile(r"^\s*(?:(?:현재|지금|전원이?|우리|전체)\s*)*(?:정지|중지|중단)(?:된|한|돼\s*있는|되어\s*있는|\s*상태(?:인|의)?)\s*"
                     rf"(?:vms?(?![a-z])|가상\s*머신){_LISTED}", re.I)


# ---- a datastore or a network the sentence names ----
def said_names(names: Iterable[str], request: str) -> List[str]:
    """The names written whole in the sentence, the longest first: "VM Network 2" is not "VM Network" as well, "ds-1" is not
    in "ds-10". A Korean particle may follow."""
    text, out = (request or "").lower(), []
    for name in sorted({n for n in names if n and n.strip()}, key=lambda n: (-len(n), n)):
        shape = re.compile(rf"(?<![a-z0-9_.-]){re.escape(name.lower())}(?![a-z0-9_-]|\.[a-z0-9])")
        if shape.search(text):
            out.append(name)
            text = shape.sub(" ", text)
    return out


_NOUN = {"vm_datastore": r"데이터\s*스토어|datastores?", "vm_network": r"네트워크|포트\s*그룹|networks?|port\s*groups?"}
_NAME = r"[A-Za-z0-9](?=[\w.-]*[-_.\d])[A-Za-z0-9_.-]*[A-Za-z0-9]"


# The templates are left out where the sentence says nothing of them, and where all it says is to leave them out. An allow-list: "템플릿도 세서", "템플릿까지 합쳐서",
# "템플릿이 있는 호스트의" and whatever else is not in it keep the table as vCenter gives it, with the templates among the VMs.
_NOT_THEM = re.compile(
    r"템플릿(?:들)?(?:\s*(?:vms?(?![a-z0-9_.-])|가상\s*머신)(?:들)?)?(?:은|는|이|가|을|를|의|도)?\s*(?:(?:목록|생성일|정보|이름|수)(?:은|는|이|을|를)?\s*)?(?:있어도\s*)?(?:(?:다|모두|전부)\s*)?"
    r"(?:빼고|빼\s*(?:줘|주세요)|뺀(?![가-힣])|제외(?:하고|한(?![가-힣])|하여|해서|해\s*(?:줘|주세요))?(?![가-힣])(?!\s*(?:하지|안|없이|말))|말고(?!\s*도)|없이|아닌(?![가-힣])|(?:이외|외)(?:의|에)"
    r"|필요\s*없(?:어|고|이|음)|안\s*포함(?:한|하고)?(?![가-힣])|포함\s*(?:없이|안\s*(?:한|하고|된)(?![가-힣])|하지\s*(?:말고|않고|않은))"
    r"|(?:보여줄|알려줄|표시할|넣을|셀)\s*필요\s*(?:는\s*)?없(?:고|어|이)|(?:보여주|알려주|표시하|넣|세)지\s*(?:말고|않고|않아도\s*(?:돼요?|되고|됩니다)))"
    r"|(?<![a-z])non-?\s?templates?(?![a-z])|(?<![a-z])(?:without|excluding|exclude|except(?:\s+for)?|not\s+including|no)\s+(?:(?:the|any)\s+)?(?:vm\s+)?templates?(?![a-z])"
    r"|(?<![a-z])(?:with\s+)?(?:the\s+)?templates?\s+(?:are\s+)?(?:excluded|left\s+out)(?![a-z])", re.I)
# And what takes it back: "템플릿 빼고 세면 안 돼", "템플릿 빼고 말고 다 넣어서", "do not exclude templates".
_TAKEN_BACK = re.compile(r"안\s*(?:돼|되|된)|넣|포함|말고\s*다(?![가-힣])|(?<![a-z])(?:do\s+not|don'?t|never)(?![a-z])", re.I)
_THEM = re.compile(r"템플릿|(?<![a-z0-9_-])templates?(?![a-z0-9_-])", re.I)
# A part of a name that no table is cut by ("photon-5 로 시작하는 VM", "photon* VM", "golden 들어간 VM"): the user's to see, a template's or not.
_PART_OF_A_NAME = re.compile(r"[A-Za-z0-9]\*|\*[A-Za-z0-9]|(?<![A-Za-z0-9_.-])(?!vms?(?![a-z0-9_.-]))[A-Za-z0-9][A-Za-z0-9_.-]*['\"]?\s*(?:이|가|으로|로)?\s*(?:시작하|시작되|끝나|들어가는|들어간|들어\s*있는)"
                             r"|(?<![a-z])(?:containing|starting\s+with|ending\s+with|named)\s", re.I)
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*[A-Za-z0-9]")


_VMS_SAID = r"(?:vms?|가상\s*머신)"
_TELL = r"(?:\s*(?:좀\s*)?(?:보여|알려)\s*(?:줘요?|주세요|줄래요?)|\s*(?:조회|출력)(?:\s*해\s*(?:줘요?|주세요))?)"
_TEMPLATES_ASKED = re.compile(
    rf"\s*(?:(?:이\s*)?(?:v\s*center|브이센터)\s*(?:의|에|에\s*있는)?\s+)?(?:(?:전체|모든|등록된|어떤)\s+)?(?:{_VMS_SAID}\s*)?템플릿(?:\s*{_VMS_SAID})?(?:들)?(?:은|는|이|가|을|를|만|의)?"
    rf"(?:\s*(?:이름\s*)?(?:목록|리스트|현황|이름|전체|개수)(?:을|를|은|는|이)?(?:{_TELL}|\s*(?:이\s*)?(?:뭐야|어떻게\s*돼))?|{_TELL}|\s*(?:뭐뭐|뭐가?|어떤\s*(?:게|것이|것들이))\s*있(?:어요?|나요?|지)|\s*몇\s*개(?:야|예요|인가요|(?:나)?\s*있(?:어요?|나요?|지))?"
    r"|\s*있(?:어요?|나요?))\s*[?.!~]*"
    r"|\s*(?:(?:list|show(?:\s+me)?|get)\s+)?(?:(?:all|the|all\s+the)\s+)?vm\s+templates?(?:\s+list)?\s*[?.!]*|\s*(?:list|show(?:\s+me)?)\s+(?:(?:all|the|all\s+the)\s+)?templates\s*[?.!]*"
    r"|\s*how\s+many\s+(?:vm\s+)?templates(?:\s+(?:are\s+there|do\s+(?:we|i)\s+have))?\s*[?.!]*", re.I)


def asks_for_templates(request: str) -> bool:
    """"템플릿 목록 보여줘": the VM templates, which "템플릿 12개" of another answer leads to. It was "로컬 계정 1개입니다" (159, 12-27). The whole sentence is in the
    list: "콘텐츠 라이브러리 템플릿", "알림 템플릿" and the templates of a host are others."""
    return len(request or "") <= 80 and _TEMPLATES_ASKED.fullmatch(request or "") is not None


def keeps_templates(request: str, templates: Iterable[str] = ()) -> bool:
    """Whether the table keeps its templates (`templates`: their names): the sentence is of them, or has the name of one, whole or its beginning, or a part of a name.
    A plain word is no name: "ubuntu VM 생성일" is of the guest system, whatever a template is called."""
    text = " ".join((request or "").split())
    if _THEM.search(text):
        rest = _NOT_THEM.sub(" ", text)
        return bool(_THEM.search(rest) or _TAKEN_BACK.search(rest))
    names = [n.lower() for n in templates]
    said = [t.lower() for t in _TOKEN.findall(text) if re.search(r"[A-Za-z]", t) and re.search(r"[-_.\d]", t) and not re.fullmatch(r"esxi?\d+(?:\..*)?", t, re.I)]
    return bool(_PART_OF_A_NAME.search(text)) or any(n == t or n.startswith(t) for t in said for n in names)


# How many VMs a first line says, by what it says of them, with the templates that are not among those ("템플릿 제외 VM N대, 템플릿 M개", the admin, 12-27). Of a table that is
# cut the templates are those the same words leave, so they stand behind the VMs that are left and not beside all of them.
_SHOWN = r"(?:\s그중 \d+대를 표시합니다\.)?"               # of the VMs, and so in front of the templates
_CUT_TOO = " 해당하는 템플릿 {t}개."
_COUNTED = tuple((re.compile(shape), said) for shape, said in (
    (r"전체 (\d+)대가 (?=[^.]{1,40} \d+개에 나뉘어 있습니다\.)", r"템플릿 제외 VM \1대, 템플릿 {t}개 — "),
    (rf"의 VM (\d+)대 — (\d+대 중 \d+대가 해당합니다\.{_SHOWN})", r"의 템플릿 제외 VM \1대 — \2" + _CUT_TOO),
    (rf"(?:^|(?<=의 ))VM (\d+대(?: 중 \d+대 해당)? — 업그레이드 [^.]*\.{_SHOWN})", r"템플릿 제외 VM \1" + _CUT_TOO),       # VMware Tools, by its state
    (r"의 접힌 VM (\d+대 \([^()]*\)) — ", r"의 템플릿 제외 접힌 VM \1, 템플릿 {t}개 — "),             # "5번 펼쳐줘", of a picture
    (r"의 VM (\d+)대 — ", r"의 템플릿 제외 VM \1대, 템플릿 {t}개 — "),
    (rf"(?<=\S) 제외 VM (\d+)대 — (\d+대 중 \d+대가 해당합니다\.{_SHOWN})", r"·템플릿 제외 VM \1대 — \2" + _CUT_TOO),
    (r"(?<=\S) 제외 VM (\d+)대 — ", r"·템플릿 제외 VM \1대, 템플릿 {t}개 — "),
    (r"의 ((?:[가-힣]+(?: 있는| 중지된)? )?)VM (\d+대(?:\(VM \d+대 중\))?)입니다\.", r"의 템플릿 제외 \1VM \2, 템플릿 {t}개입니다."),
    (r"의 VM 은 (\d+)대입니다\.", r"의 템플릿 제외 VM \1대, 템플릿 {t}개입니다."),
    (r"(?:전체|(?<=의)) VM (\d+대 중 \d+대)입니다\.", r" 템플릿 제외 VM \1입니다." + _CUT_TOO),
    (r" VM 은 (\d+대 중 \d+대입니다\." + _SHOWN + ")", r" VM 은 템플릿 제외 \1" + _CUT_TOO),                    # "게스트 OS 가 Linux 인 VM 은 …"
    (r"전체 (\d+대 중 \d+대가 해당합니다(?: \([^()]*\))?\." + _SHOWN + ")", r"템플릿 제외 VM \1" + _CUT_TOO),
    (r"전체 (\d+)대 중 (\d+)대를 표시합니다\.", r"템플릿 제외 VM \1대, 템플릿 {t}개 — VM \2대를 표시합니다."),
    (r"(?:^|(?<=\. ))VM (\d+)대를 표시합니다\.", r"템플릿 제외 VM \1대, 템플릿 {t}개 — VM \1대를 표시합니다."),
    (r"^VM (\d+)대(?= — |: 켜짐)", r"템플릿 제외 VM \1대, 템플릿 {t}개"),
    (r"(?:^|(?<=\. ))(호스트|클러스터|데이터스토어|포트그룹|네트워크|리소스 풀) (\S+): (\d+)대\.", r"\1 \2: 템플릿 제외 VM \3대, 템플릿 {t}개."),
))
_OF_HOSTS = ((re.compile(r"(호스트 \d+대), VM (\d+)대\."), r"\1, 템플릿 제외 VM \2대, 템플릿 {t}개."),)


def with_templates(line: str, templates: int, of_vms: bool = True) -> str:
    """The first line with how many templates are not in its count. `of_vms`: whether the rows it counts are VMs; of the hosts' own table "전체 4대" is the hosts."""
    for shape, said in _COUNTED if of_vms else _OF_HOSTS:
        text, hit = shape.subn(said.replace("{t}", str(templates)), line, count=1)
        if hit:
            return text.strip()
    if not re.search(r"\d대", line):
        return line                                        # "… 네트워크 5개 중에는 없습니다": no count of VMs to be without them
    return f"{line} VM 수는 템플릿 제외, 템플릿 {templates}개입니다."


# "'dev' 리소스 풀에 있는 VM 을 찾지 못했습니다" is an answer to one question, and the sentence is read whole for it: a pool to be left out is said in more ways than a list of them
# has ("dev 리소스 풀을 제외한", "… 에 있지 않은", "… 외", "VMs not in the dev pool"), and each was told that nothing is in it (#1241 r4).
_ITS_VMS = r"(?:(?<![a-z0-9_.-])vms?(?![a-z0-9_-])|virtual\s+machines?|가상\s*머신)"
_BESIDE_IT = (r"(?:(?:전원\s*(?:이\s*)?)?(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는)|일시\s*(?:중지|정지)된|(?:vmx-\d+|하드웨어\s*버전\s*\d+)\s*(?:인|짜리)?|(?:vm\s*ware\s*)?tools\s*(?:없는|미설치(?:인|된)?|최신인|안\s*도는)"
              r"|(?:(?:올해|작년|오늘|어제|이번\s*[주달]|지난\s*[주달]|(?:최근|지난)(?:\s*\d+\s*(?:일|주|개월|달|년))?)(?:에)?\s*)?(?:새로\s*)?(?:만든|만들어진|생성된|생성한|추가된)"
              r"|(?:메모리|v?cpu|코어|디스크)\s*\d+(?:\.\d+)?\s*(?:gb|tb|기가|테라|개|코어)?\s*(?:이상|이하|초과|미만|넘는)(?:인)?)")
_WHICH_ONES = r"(?:뭐뭐|뭐가?|무엇이|어떤\s*(?:게|것이|것들이))"
_ONLY_LISTED = (rf"(?:들)?(?:은|는|이|가|을|를|만)?(?:\s*(?:목록|리스트|현황|이름|개수|대수|수))?(?:은|는|이|가|을|를|만)?(?:\s*(?:은|는|이|가)?\s*{_WHICH_ONES}(?=\s*있))?(?:\s*(?:모두|전부|다))?(?:\s*(?:좀\s*)?(?:보여|알려|찾아)\s*(?:줘요?|주세요|줄래요?))?"
                r"(?:\s*(?:총\s*)?몇\s*(?:대|개)(?:야|예요|인가요|인지|(?:나|가)?\s*있(?:어요?|나요?|지))?)?(?:\s*있(?:어요?|나요?))?\s*[?.!~]*")


_POOL_WORD = r"(?:(?:리소스\s*)?풀|(?:resource\s*)?pools?(?![a-z]))"


def _of_a_pool(it: str) -> Tuple[str, ...]:
    """The whole sentences that ask for the VMs of `it`, a pool called one."""
    of_it = r"(?:\s*(?:의|(?:안|내)\s*(?:의|에\s*있는)|에\s*(?:있는|속한|속해\s*있는|들어\s*있는|포함된|할당된)|에))?"
    return (rf"(?:{_BESIDE_IT}\s*)*{it}{of_it}\s*(?:(?:모든|전체|전부)\s*)?(?:{_BESIDE_IT}\s*)*{_ITS_VMS}{_ONLY_LISTED}",
            rf"{_ITS_VMS}(?:들)?\s*중(?:에서?|에)?\s*{it}\s*에\s*(?:있는|속한)\s*(?:것|거){_ONLY_LISTED}",
            rf"(?:(?:list|show(?:\s+me)?|how\s+many)\s+)?(?:all\s+)?(?:the\s+)?{_ITS_VMS}(?:\s*목록)?\s*(?:(?:are\s+)?(?:in|of)\s+(?:the\s+)?)?\(?\s*{it}\s*\)?\s*[?.!]*")


def _whose_pool_is(it: str) -> Tuple[str, str]:
    """ "리소스 풀이 dev 인 VM", "VM 중 리소스 풀이 dev 인 것"."""
    pool = rf"(?:리소스\s*)?풀\s*(?:이|가)?\s*{it}\s*인"
    return rf"(?:{_BESIDE_IT}\s*)*{pool}\s*(?:(?:모든|전체)\s*)?(?:{_BESIDE_IT}\s*)*{_ITS_VMS}{_ONLY_LISTED}", rf"{_ITS_VMS}\s*중(?:에서?|에)?\s*{pool}\s*(?:것|거){_ONLY_LISTED}"


def said_pools(names: Iterable[str], request: str) -> List[str]:
    """Those of `names` that the whole sentence asks the VMs of: "dev 리소스 풀의 VM", "리소스 풀 dev 에 있는 꺼진 VM 몇 대야?". Nor the root of every pool, whose VMs are in those
    below it."""
    text, found = " ".join((request or "").split()), []
    if len(text) > 120:
        return []
    for n in sorted({n for n in names if n and n.lower() != "resources"}):
        it = rf"['\"]?{re.escape(n)}['\"]?"
        if any(re.fullmatch(shape, text, re.I) for shape in (*_of_a_pool(rf"(?:{it}\s*{_POOL_WORD}|(?:리소스\s*풀|resource\s*pools?)\s*{it})"), *_whose_pool_is(it))):
            found.append(n)
    return found


_A_POOL = r"(?<![A-Za-z0-9_.-])['\"]?(?!(?:v?gpus?|vms?|all|every|each|any|the|this|that|which|what|resource|resources|pools?|cpu|memory|disk|vcenter|vsphere|ip|drs|ha|mac|dhcp|storage|address|server|cluster|host|vapp)(?![A-Za-z0-9_.-]))[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?(?![A-Za-z0-9_.-])['\"]?"
_POOLS = rf"(?P<of>{_A_POOL}(?:(?:\s*{_POOL_WORD})?\s*(?:,|/|와|과|이랑|랑|하고|및|(?<=\s)and(?=\s))\s*{_A_POOL})*)"
_POOLS_NAMED = tuple(re.compile(shape, re.I) for shape in (
    *_of_a_pool(rf"{_POOLS}\s*{_POOL_WORD}"), *_of_a_pool(rf"(?:리소스\s*풀|resource\s*pools?)\s*{_POOLS}"), *_whose_pool_is(_POOLS)))


def pools_named(request: str) -> List[str]:
    """What the whole sentence calls a pool, known here or not: "prod2", "dev" of "prod2 와 dev 리소스 풀의 VM"."""
    text = one_space(request)
    if len(text) > 120:
        return []
    found = next(filter(None, (shape.fullmatch(text) for shape in _POOLS_NAMED)), None)
    return list(dict.fromkeys(m.group().strip("'\"") for m in re.finditer(_A_POOL, found.group("of"), re.I))) if found else []


_BESIDE_POOL = re.compile(rf"(?P<front>{_A_POOL})\s*(?:리소스\s*풀|풀(?![가-힣])|풀(?=의|에|은|는|을|를|이|만)|resource\s*pools?(?![a-z]))|(?:리소스\s*풀|resource\s*pool)\s*(?:이|가)?\s*(?P<behind>{_A_POOL})", re.I)


def pools_beside(request: str) -> List[str]:
    """The names right beside the word in any sentence: what a list that is not cut by them has to say so of."""
    return list(dict.fromkeys((m.group("front") or m.group("behind")).strip("'\"") for m in _BESIDE_POOL.finditer(one_space(request)[:300])))


def in_one_word(names: Iterable[str], request: str) -> Tuple[str, Dict[str, str]]:
    """(the sentence with each of these pools' names as one word, {that word: the name}): "Workload RP 풀의 VM" was cut by that pool, and "RP" said not to be applied."""
    text, words = request or "", {}
    for i, name in enumerate(said_names(names, text)):
        words[f"pool-{i}x"] = name
        text = re.sub(rf"(?<![A-Za-z0-9_.-]){re.escape(name)}(?![A-Za-z0-9_-]|\.[A-Za-z0-9])", f"pool-{i}x", text, flags=re.I)
    return text, words


_NOT_OF_IT = (r"(?:(?:\s*(?:의|에\s*(?:있는|속한|속해\s*있는|들어\s*있는|포함된|할당된)))?\s*(?:vms?|가상\s*머신|것|거)?(?:들)?\s*(?:은|는|을|를|만|이|가)?\s*"
              r"(?:제외한|제외하고|제외|빼고|뺀|말고(?!\s*도)|아닌|이?외(?:의|에|에는)?(?![가-힣])|(?:안\s*쓰는|(?:쓰|사용하)지\s*않는))"
              r"|\s*에(?:는|만)?\s*(?:없는|안\s*(?:있는|속한|들어\s*있는)|(?:있|속하|포함되|할당되|들어\s*있)지\s*않은))")
# What the words behind must come to: the VMs, or the end of what is asked. "dev 풀을 제외한 이유" is of no list.
_THEN_THE_VMS = rf"(?=\s*(?:(?:것|거)(?:들)?(?:만|은|는|을)?\s*)?(?:(?:나머지|전부|모두|다)\s*)?(?:(?:좀\s*)?(?:보여|알려|찾아)\s*(?:줘|주)|[?.!~]*$)|\s*.{{0,60}}?{_ITS_VMS})"


def pools_aside(names: Iterable[str], request: str) -> Tuple[Tuple[str, ...], str]:
    """(the pools of `names` that the sentence leaves out, the sentence without them): "dev 리소스 풀을 제외한 VM", "dev 풀에 없는 것", "VMs not in the dev pool". Each was answered
    with the VMs of dev, the very ones not wanted. Only where the pool, called one, and the word that turns it down stand side by side."""
    text = one_space(request)
    known = sorted({n for n in names if n}, key=lambda n: (-len(n), n))
    if not known or len(text) > 200:
        return (), text
    one = rf"['\"]?(?:{'|'.join(map(re.escape, known))})['\"]?"
    pool, front = r"(?:(?:리소스\s*)?풀|(?:resource\s*)?pools?(?![a-z]))", r"(?<![A-Za-z0-9_./가-힣-])"
    many = rf"{one}(?:(?:\s*{pool})?\s*(?:,|/|와|과|이랑|랑|하고|및|and)\s*{one})*"
    for shape in (rf"{front}(?P<of>{many})\s*{pool}{_NOT_OF_IT}{_THEN_THE_VMS}", rf"(?:리소스\s*)?풀\s*(?:이|가|은|는)?\s*(?P<of>{many})(?![A-Za-z0-9_-]){_NOT_OF_IT}{_THEN_THE_VMS}",
                  rf"(?<![a-z])(?:not|except(?:\s+for)?|excluding|outside|other\s+than|without)\s+(?:(?:those|the\s+ones)\s+)?(?:(?:in|of|from)\s+)?(?:the\s+)?(?P<of>{many})\s*{pool}\s*[?.!]*$"):
        found = re.search(shape, text, re.I)
        if found:
            said = {m.group().strip("'\"").lower() for m in re.finditer(one, found.group("of"), re.I)}
            return tuple(n for n in known if n.lower() in said), f"{text[:found.start()]} {text[found.end():]}".strip()
    return (), text


def pools_left_out(rows: List[Dict[str, Any]], request: str) -> str:
    """What the list says of the pools it was asked to leave out, "" where it was not."""
    out, _ = pools_aside({str(r.get("resource_pool") or "") for r in rows}, request)
    unread = sum(not r.get("resource_pool") for r in rows)
    return f"{', '.join(out)} 리소스 풀의 VM 은 뺐습니다(하위 풀의 VM 은 빼지 않음)." + (f" 리소스 풀을 읽지 못한 VM {unread}대는 넣지 않았습니다." if unread else "") if out else ""


NO_GPU_LINE = "vGPU·패스스루 GPU 가 붙지 않은 VM 입니다."
_NO_GPU = re.compile(rf"\s*(?:(?:전체|모든|현재|지금)\s+)?(?:v?gpu|그래픽\s*카드)\s*(?:이|가|를|을|도)?\s*(?:없는|안\s*(?:쓰는|붙은|달린)|(?:쓰|사용하)지\s*않는|(?:할당되|붙|연결되)지\s*않은|할당\s*안\s*된|미할당(?:된)?)\s*{_ITS_VMS}{_ONLY_LISTED}"
                     rf"|\s*(?:(?:list|show(?:\s+me)?)\s+)?(?:all\s+)?(?:the\s+)?vms\s+without\s+(?:an?\s+)?v?gpus?\s*[?.!]*", re.I)
_OF_THEM_IN_A_STATE = re.compile(r"\s중(?:에서?)?\s+(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는)\s*(?:것|거)(?:들)?(?:만)?", re.I)


def without_gpu(request: str) -> bool:
    """"GPU 없는 VM": the table of the VMs with one was the answer. The whole sentence, an order and a power state aside."""
    from . import vm_scope
    text = one_space(request)
    if len(text) > 120:
        return False
    text = _OF_THEM_IN_A_STATE.sub(" ", vm_scope.without_order(text))
    text = re.sub(rf"(?:전원\s*(?:이\s*)?)?(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는)\s+(?={_ITS_VMS}|v?gpu)", "", text, flags=re.I)
    return _NO_GPU.fullmatch(re.sub(r"(?<![\w.])\d{1,3}\s*(?:개|대)(?:만)?(?![가-힣])", " ", text).strip()) is not None


# The same question in its other words, each answered with the VMs that have one: "GPU 빼고 VM 목록", "전체 VM 중 GPU 없는 것", "GPU 가 붙어 있지 않은 VM", "VMs that have no GPU". A list of
# what is read, as _NO_GPU: a word more and the sentence is as it was.
_GPU = r"(?:v?gpu|그래픽\s*카드)(?:\s*(?:이|가|를|을|도|은|는))?"
_HAS_NONE = (r"(?:(?:하나도\s*)?(?:없는|미사용(?:인|\s*중인)?|미할당(?:된)?|안\s*(?:쓰는|쓰고\s*있는|사용하는|붙은|붙어\s*있는|달린|달려\s*있는|꽂힌|할당된|연결된|가진)|(?:쓰|쓰고\s*있|사용하|사용하고\s*있|가지고\s*있|할당받)지\s*않(?:는|은)"
             r"|(?:할당되|할당되어\s*있|할당돼\s*있|붙|붙어\s*있|달리|달려\s*있|연결되|연결되어\s*있|연결돼\s*있|있)지\s*않은|(?:할당|연결|사용)\s*안\s*(?:된|한|하는)))")
_WITH_ONE = rf"{_GPU}(?:\s*(?:있는|쓰는|사용하는|사용\s*중인|붙은|붙어\s*있는|달린|할당된|연결된))?(?:\s*{_ITS_VMS})?(?:\s*들)?(?:은|는|을|를|만)?"
_TOLD = r"(?:\s*(?:이\s*)?몇\s*(?:대|개)인지)?(?:\s*(?:좀\s*)?(?:알려|보여)\s*(?:줘요?|주세요)\s*[?.!~]*)?"
_ENDS_ENGLISH = r"(?:\s+(?:attached|assigned))?(?:\s+(?:are\s+there|do\s+(?:we|i)\s+have))?\s*[?.!]*"
_NONE_ENGLISH = r"(?:(?:that\s+|which\s+)?(?:have|has|with|having)\s+no|(?:that\s+|which\s+|who\s+)?(?:do\s+not|don'?t|does\s+not|doesn'?t)\s+(?:have|use)|(?:that\s+are\s+|which\s+are\s+)?not\s+using|without)\s+(?:an?\s+|any\s+)?v?gpus?"
_NO_GPU_TOO = tuple(re.compile(shape, re.I) for shape in (
    rf"(?:(?:전체|모든|현재|지금)\s+)?{_GPU}\s*{_HAS_NONE}\s*(?:(?:전체|모든)\s+)?{_ITS_VMS}(?P<tail>{_ONLY_LISTED}){_TOLD}",
    rf"(?:(?:전체|모든|현재|지금)\s+)?{_ITS_VMS}(?:들)?\s*(?:중(?:에서?|에)?|가운데(?:서|에서)?)\s*{_GPU}\s*{_HAS_NONE}\s*(?:{_ITS_VMS}|것|거|애)(?P<tail>{_ONLY_LISTED}){_TOLD}",
    rf"{_WITH_ONE}\s*(?:빼고|제외하고|제외한|제외|뺀|말고(?!\s*도))\s*(?:(?:나머지|다른|전체|모든)\s+)?{_ITS_VMS}(?P<tail>{_ONLY_LISTED}){_TOLD}",
    rf"(?:(?P<many>how\s+many)\s+|which\s+|(?:(?:list|show(?:\s+me)?|get)\s+)?(?:(?:all|the|all\s+the)\s+)?)vms\s+{_NONE_ENGLISH}{_ENDS_ENGLISH}",
    rf"(?:(?P<many>how\s+many)\s+|(?:(?:list|show(?:\s+me)?|get)\s+)?(?:(?:all|the|all\s+the)\s+)?)non-?\s?v?gpu\s+vms{_ENDS_ENGLISH}"))
_GPU_PLACE = re.compile(r"\s*(?P<place>(?!(?:non-?)?(?:v?gpu|vms?)(?![a-z0-9_.-]))[A-Za-z0-9][A-Za-z0-9_.-]*[A-Za-z0-9])(?P<said>\s*(?:호스트|클러스터|데이터\s*스토어|네트워크|포트\s*그룹)?\s*(?:에\s*(?:있는|올라간)|에서\s*(?:도는|돌고\s*있는)?|의|에)?\s+)(?P<rest>\S.*)", re.I)
_ON_ENGLISH = re.compile(r"(?P<vms>.*?(?<![a-z])vms)\s+(?:on|in)\s+(?:the\s+)?(?:(?:host|cluster)\s+)?(?P<place>(?=[A-Za-z0-9_.-]*[-_.\d])[A-Za-z0-9][A-Za-z0-9_.-]*[A-Za-z0-9])\s+(?P<rest>\S.*)", re.I)
_THEN_ON_ENGLISH = re.compile(r"(?P<rest>.*(?<![a-z])vms\s.*(?<![a-z])v?gpus?)\s+(?:on|in)\s+(?:the\s+)?(?:(?:host|cluster)\s+)?(?P<place>(?=[A-Za-z0-9_.-]*[-_.\d])[A-Za-z0-9][A-Za-z0-9_.-]*[A-Za-z0-9])\s*[?.!]*", re.I)
_STATE_BEFORE = re.compile(rf"(?:전원\s*(?:이\s*)?)?(?P<state>꺼진|켜진|꺼져\s*있는|켜져\s*있는)\s+(?={_ITS_VMS}|v?gpu|그래픽|것|거)", re.I)


def place_of_no_gpu(request: str) -> Tuple[str, str]:
    """("esx08", "GPU 없는 VM") of "esx08 의 GPU 없는 VM", ("", "") where the rest is not that or nothing stands in front."""
    found = _GPU_PLACE.fullmatch(one_space(request)) if len(request or "") <= 160 else None
    return (found.group("place"), found.group("rest")) if found and without_gpu(found.group("rest")) else ("", "")


def places_out_of_no_gpu(request: str) -> Tuple[str, ...]:
    """("esx08",) of "esx08 말고 GPU 없는 VM"."""
    names, out, rest = several_places(request)
    return names if out and without_gpu(rest) else ()


def asks_no_gpu(request: str) -> bool:
    """Whether it asks for the VMs without one, of a place or of the whole vCenter."""
    return without_gpu(request) or bool(place_of_no_gpu(request)[0] or places_out_of_no_gpu(request))


def as_without_gpu(request: str) -> str:
    """"GPU 없는 VM" for the same in other words, with the place, the power state, the order and the number the sentence has; "" for any other sentence, and for one that without_gpu
    reads as it is."""
    from . import vm_scope
    text = one_space(request)
    if len(text) > 120 or not re.search(r"gpu|그래픽", text, re.I) or without_gpu(text) or place_of_no_gpu(text)[0]:
        return ""
    place = ""
    there = _ON_ENGLISH.fullmatch(text)
    if there:
        place, text = f"{there.group('place')} 의 ", f"{there.group('vms')} {there.group('rest')}"
    elif there := _THEN_ON_ENGLISH.fullmatch(text):
        place, text = f"{there.group('place')} 의 ", there.group("rest")
    elif (found := _GPU_PLACE.fullmatch(text)) and re.search(r"[-_.\d]|호스트|클러스터|스토어|네트워크|그룹", found.group("place") + found.group("said")):       # not the "how" of "how many"
        place, text = f"{found.group('place')}{found.group('said')}", found.group("rest")
    order = vm_scope._ORDER.search(text) if vm_scope.order(text) else None
    text = one_space(f"{text[:order.start()]} {text[order.end():]}") if order else text
    few = re.search(r"(?<![\w.])\d{1,3}\s*(?:개|대)(?:만)?(?![가-힣])", text)
    text = one_space(f"{text[:few.start()]} {text[few.end():]}") if few else text
    states = list(_STATE_BEFORE.finditer(text))
    if len(states) > 1:
        return ""
    text = _STATE_BEFORE.sub("", text)
    read = next(filter(None, (shape.fullmatch(text) for shape in _NO_GPU_TOO)), None)
    if read is None:
        return ""
    parts = read.groupdict()
    many = " 몇 대야?" if parts.get("many") or re.search(r"몇|개수|대수|(?<![가-힣])수(?![가-힣])", parts.get("tail") or "") else ""
    return one_space(f"{place}GPU 없는 {states[0].group('state') if states else ''} VM {order.group().strip() if order else ''} {few.group() if few else ''}{many}")


# The clause itself, wherever it stands: "GPU 없는 Windows VM", "dev 리소스 풀의 GPU 없는 VM", "메모리 16GB 이상이고 GPU 없는 VM", "powered off VMs without GPU". A condition beside it made the
# sentence one that without_gpu does not read whole, and the VMs that HAVE one were the answer: the very opposite.
_NO_GPU_MODIFIER = re.compile(rf"(?<![a-z0-9_.-]){_GPU}\s*(?:{_HAS_NONE}|없(?:고|으면서|으며)|안\s*쓰(?:고|면서|며))(?=\s|$)", re.I)
_NO_GPU_BESIDE_ENGLISH = re.compile(rf"(?<![a-z]){_NONE_ENGLISH}(?:\s+(?:attached|assigned))?(?![a-z0-9_-])(?!\s+(?:drivers?|profiles?|licen[cs]es?|operators?|metrics?|alarms?|issues?)(?![a-z]))|(?<![a-z])non-?\s?v?gpu(?=\s)", re.I)
_BUT_GPU = re.compile(rf"(?<![a-z0-9_.-])(?:{_GPU}\s*(?:(?:있는|쓰는|사용하는|사용\s*중인|붙은|붙어\s*있는|달린|할당된|연결된)\s*)?(?:{_ITS_VMS}|것|거)?(?:은|는|을|를)?)\s*(?:빼고|제외하고|제외한|제외|뺀)(?=\s|$)", re.I)
_THOSE = rf"(?:{_ITS_VMS}|것|거|애)"
# Both kinds, those turned down again, or one VM asked about: not a list of those without one.
_NOT_THOSE_ALONE = re.compile(rf"gpu|그래픽|(?:과|와|이?랑|하고|및|,)\s+있는\s*{_THOSE}|{_THOSE}\s*(?:들)?\s*(?:은|는|을|를|이|가)?\s*(?:말고|빼고|제외|아닌|아니)|{_THOSE}\s*(?:이야|이니|인가|인지|맞|이\s*맞|이지)|(?<![가-힣])(?:방법|절차|이유|원인|차이)|(?<![a-z])(?:how\s+to|why)(?![a-z])", re.I)


_A_GPU_HOST = re.compile(rf"{_GPU}\s*(?:있는|달린|꽂힌|장착된)?\s*(?:호스트|서버|클러스터)", re.I)


def gpu_aside(request: str) -> str:
    """What is left of the sentence without "GPU 없는" ("dev 리소스 풀의 VM" of "dev 리소스 풀의 GPU 없는 VM"), "" for one that does not ask for the VMs without one."""
    text = one_space(request)
    if len(text) > 160 or not re.search(r"gpu|그래픽", text, re.I):
        return ""
    for shape in (_NO_GPU_MODIFIER, _NO_GPU_BESIDE_ENGLISH, _BUT_GPU):
        found = list(shape.finditer(text))
        if len(found) != 1:
            continue
        front, back = text[:found[0].start()], text[found[0].end():]
        rest = one_space(f"{front} , {back}")
        if re.match(r"\s*(?:esxi?\s*)?(?:호스트|서버|클러스터)|\s*(?:hosts?|servers?|clusters?)(?![a-z])", back, re.I) or _NOT_THOSE_ALONE.search(_A_GPU_HOST.sub(" ", rest)) or not re.search(_THOSE, rest, re.I):
            return ""
        front = re.sub(r"(?<=[가-힣a-z0-9])(?:이고|이면서|이며|인데)\s*,?\s*$", " ", front, flags=re.I)
        among = re.search(rf"(?P<vms>{_ITS_VMS}(?:\s*들)?)\s*(?:중(?:에서?|에)?|가운데(?:서|에서)?)\s*,?\s*$", front, re.I)
        if among:                                          # "Windows VM 중 GPU 없는 것만"
            back = re.sub(rf"^\s*{_THOSE}(?:\s*들)?\s*(?:만|은|는|을|를|이|가)?", " ", back, flags=re.I)
            front = front if re.search(r"\d\s*\S*\s*(?:이상|이하|초과|미만)|(?:인|는|은|된)\s*(?:것|거)", back) else front[:among.end("vms")]
        elif not re.search(_ITS_VMS, f"{front} {back}", re.I):
            back = re.sub(r"(?<![가-힣])(?:것|거|애)(?:들)?(?=만|은|는|을|를|\s|$)", "VM", back, count=1)
        return one_space(f"{front} {back}")
    return ""


def wants_no_gpu(request: str) -> bool:
    """asks_no_gpu, with other conditions beside it or without."""
    return asks_no_gpu(request) or bool(gpu_aside(request))


_ONLY_NO_GPU = re.compile(rf"(?:(?:그럼|그러면|그|이|저|여기|거기)\s*(?:중(?:에서?|에)?|에서)?\s+)?{_GPU}\s*{_HAS_NONE}\s*(?:것|거|애)(?:들)?(?:만|은|는)?{_TOLD}\s*[?.!~]*", re.I)


def no_gpu_of(last: str, request: str) -> str:
    """"esx08 의 GPU 없는 VM 목록" for "GPU 없는 것만" under "esx08 의 VM 목록"; "" where it is not that, or the VMs of the last sentence are not said once."""
    text = one_space(last)
    said = list(re.finditer(_ITS_VMS, text, re.I))
    if not _ONLY_NO_GPU.fullmatch(one_space(request)) or len(said) != 1 or re.search(r"gpu|그래픽", text, re.I):
        return ""
    # The Windows VMs are kept as "게스트 OS 가 Windows 인 VM 몇 대야?": asked as a count, it was five examples and no next page. "것만" asks for them.
    text = re.sub(r"\s*(?:총\s*)?몇\s*(?:대|개)(?:야|예요|인가요|(?:나)?\s*있(?:어요?|나요?))?\s*[?.!]*$", " 목록", text)
    return f"{text[:said[0].start()]}GPU 없는 {text[said[0].start():]}"


_VMS_BY_TOOLS = re.compile(
    rf"(?:(?:전체|모든|현재|지금)\s+)?(?:vm\s*ware\s*)?tools\s*(?:버전)?\s*(?:을|를|이|가)?\s*(?:"
    r"(?:업그레이드|업데이트|업글)\s*(?:를|을|가|이)?\s*(?:해야\s*(?:하는|할|되는|될)|필요한|필요\s*있는|대상(?:인)?)|(?:올려야|올려\s*줘야)\s*(?:하는|할|되는|될)|(?:오래된|낮은|구버전(?:인)?|옛날\s*버전(?:인)?)"
    rf")\s*{_ITS_VMS}{_ONLY_LISTED}{_TOLD}", re.I)


def by_tools(request: str) -> bool:
    """"Tools 버전 올려야 하는 VM": which VMs, and no line of the page of the Tools that is open, each word of which is on one (K-14). The whole sentence, and in Korean alone: a
    fragment of a page is in its own language."""
    text = one_space(request)
    return len(text) <= 80 and _VMS_BY_TOOLS.fullmatch(text) is not None


def version_words(request: str) -> str:
    """"vmx-21", "하드웨어 버전 19 이상" of a sentence, "" where no version is read in it."""
    text = one_space(request)
    ask, end = _hardware_version(text)
    if ask is None or hardware_version_asked(text) is None:
        return ""
    words = re.sub(r"\s*(?:인|의|이|가|을|를|은|는)$", "", text[_HW_ASKED.search(text).start():end].strip())
    return words if only_a_hardware_version(words) == ask.said else ""


_PLACE_NAME = rf"(?!vmx\s*-?\s*\d){_NAME}(?![A-Za-z0-9_-])"
_PLACE_NAMES = rf"(?P<names>{_PLACE_NAME}(?:\s*(?:,|와|과|이랑|랑|하고|및|또는|혹은|(?<=\s)(?:and|or)(?=\s))\s*{_PLACE_NAME})*)"
_THEIR_VERSION = tuple(re.compile(shape, re.I) for shape in (
    rf"(?:(?:list|show(?:\s+me)?|get)\s+)?(?:(?P<many>how\s+many)\s+)?(?:(?:all|the)\s+)*(?P<version>\S.*?)\s+vms?\s+(?:are\s+)?(?:on|in)\s+(?:the\s+)?(?:(?:hosts?|clusters?)\s+)?{_PLACE_NAMES}\s*[?.!]*",
    rf"(?:(?:list|show(?:\s+me)?|get)\s+)?(?:(?P<many>how\s+many)\s+)?(?:(?:all|the)\s+)*vms?\s+(?:are\s+)?(?:on|in)\s+(?:the\s+)?(?:(?:hosts?|clusters?)\s+)?{_PLACE_NAMES}\s+(?:with|of|at)\s+(?P<version>\S.*?)\s*[?.!]*"))
_VERSION_THEN_OUT = re.compile(rf"(?P<rest>.*(?<![a-z0-9_.-])vms?)\s*중(?:에서?|에)?\s*{_PLACE_NAMES}\s*(?:호스트|클러스터)?\s*(?:은|는|을|를)?\s*(?P<out>빼고|제외하고|말고)(?:\s*(?:보여|알려)\s*(?:줘요?|주세요))?\s*[?.!~]*", re.I)


def _in_short(text: str) -> str:
    """The sentence with its version said "vmx-15": beside a host the words "하드웨어 버전" led to the table of the hosts' VMs, which has no version."""
    found = _HW_ASKED.search(text)
    at = found.start(found.lastindex) if found and found.lastindex and not found.group("bare") else 0
    return f"{text[:found.start()]}vmx-{text[at:]}" if found and at and re.fullmatch(_HW, text[found.start():at], re.I) else text


def as_placed_version(request: str) -> str:
    """"esx08 의 vmx-15 VM" of "vmx-15 VMs on esx08", "VMs on esx08 with hardware version 15", and "esx08 빼고 vmx-15 인 VM" of "vmx-15 인 VM 중 esx08 빼고"; "" for any other
    sentence. The host went without a word, or the version did."""
    text = one_space(request)
    if len(text) > 120:
        return ""
    for shape in _THEIR_VERSION:
        found = shape.fullmatch(text)
        if found and only_a_hardware_version(found.group("version")):
            return f"{found.group('names')} 의 {_in_short(version_words(found.group('version')))} VM{' 몇 대야?' if found.group('many') else ''}"
    found = _VERSION_THEN_OUT.fullmatch(text)
    if found and version_words(found.group("rest")):
        return f"{found.group('names')} {found.group('out')} {_in_short(found.group('rest'))}"
    found = re.fullmatch(rf"(?P<not>vmx-?\d+\s*(?:은|는|을|를)?\s*(?:말고|빼고|제외하고|제외한|제외))\s*나머지\s+"
                         rf"(?P<vms>(?:(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는)\s+)?{_ITS_VMS}{_ONLY_LISTED}(?:\s*\d{{1,3}}\s*(?:개|대)만?)?)", text, re.I)
    if found:
        return f"{found.group('not')} {found.group('vms')}"      # "나머지" alone is the next page's word
    _names, out, rest = several_places(text)
    return f"{text[:-len(rest)]}{_in_short(rest)}" if out and version_words(rest) and _in_short(rest) != rest else ""


_SEVERAL_PLACES = (
    re.compile(rf"{_PLACE_NAMES}\s*(?:호스트|클러스터)?(?:들)?\s*(?:의\s*vms?|에\s*있는\s*(?:것|vms?))?\s*(?:은|는|을|를)?\s*(?P<out>말고(?!\s*도)|빼고|제외하고|제외한|제외|뺀|이?외의|(?:가|이)?\s*아닌)\s*(?:(?:다른|나머지)\s*(?:호스트(?:들)?\s*(?:의|에\s*있는)\s*)?)?(?P<rest>\S.*)", re.I),
    re.compile(rf"{_PLACE_NAMES}\s*(?:호스트|클러스터)?(?:들)?\s*(?:에서\s*(?:도는|돌고\s*있는)?|에\s*(?:있는|올라간)|의|에)\s*(?P<rest>\S.*)", re.I))


def several_places(request: str) -> Tuple[Tuple[str, ...], bool, str]:
    """(the names, whether they are left out, the rest) of "esx08 말고 vmx-15 VM" and "esx08 과 esx09 의 vmx-15 VM"; ((), False, "") for one place, which vm_scope reads, and for any
    other sentence."""
    text = one_space(request)
    for shape in _SEVERAL_PLACES if len(text) <= 160 else ():
        found = shape.fullmatch(text)
        if found:
            names = tuple(dict.fromkeys(re.findall(_PLACE_NAME, found.group("names"), re.I)))
            out = bool(found.groupdict().get("out"))
            return (names, out, found.group("rest")) if out or len(names) > 1 else ((), False, "")
    return (), False, ""


def version_aside(request: str) -> str:
    """The sentence without its hardware version and the words of it ("esx08 의 VM" of "esx08 의 vmx-21 인 VM"), "" where none is read."""
    text = one_space(request)
    ask, end = _hardware_version(text)
    if ask is None or hardware_version_asked(text) is None:
        return ""
    start = _HW_ASKED.search(text).start()
    back = re.match(r"\s*(?:이고|이면서|이며|고|면서|며)(?=\s|,)\s*,?", text[end:])
    front = re.sub(r"(이상|이하|초과|미만|넘는)\s*(?:이고|이면서|이며)\s*,?\s*$", r"\1 ", text[:start])
    return one_space(f"{front} {text[end + (back.end() if back else 0):]}")


def names_beside(key: str, request: str) -> List[str]:
    """The names standing right beside the noun: "ds-99 데이터스토어를 쓰는 VM", "데이터스토어 ds-99 를 쓰는 VM"."""
    noun = _NOUN.get(key)
    if not noun:
        return []
    shape = re.compile(rf"(?<![A-Za-z0-9_.-])({_NAME})\s*(?:라는\s*|이라는\s*)?(?:{noun})(?![a-z])|(?:{noun})(?![a-z])\s*['\"]?({_NAME})(?![A-Za-z0-9_-])", re.I)
    return list(dict.fromkeys(a or b for a, b in shape.findall(request or "")))


def places_unread(raw: List[Dict[str, Any]], prop: str, table: Any, with_power: bool = False) -> int:
    """How many VMs of a sweep did not say which datastores ("datastore") or networks they are on, or named one that was not read -- or,
    `with_power`, whether they are on. A VM may have no network ([]); each has a datastore."""
    named = {str(moid) for moid, v in (table or {}).items() if str((v or {}).get("name") or "").strip()}
    count = 0
    for row in raw:
        refs = row.get(prop)
        refs = list(refs) if isinstance(refs, (list, tuple)) else [] if refs is None else [refs]
        silent = row.get(prop) is None or (prop == "datastore" and not refs)
        count += bool(silent or with_power and not row.get("runtime.powerState") or any(str(getattr(ref, "_moId", "") or "") not in named for ref in refs))
    return count


def distinct_name(name: str, key: str, request: str) -> bool:
    """Whether a name found in the sentence is one, and not a word of it: it has a digit, a dash, a dot or a space in it, or
    stands beside the noun ("Management 네트워크에 붙은 VM")."""
    noun = _NOUN.get(key, "")
    if re.fullmatch(rf"(?:{noun}|vms?)", name.strip(), re.I):
        return False
    return bool(re.search(r"[-_.\d\s]", name.strip()) or re.search(rf"{re.escape(name)}\s*(?:{noun})", request or "", re.I))


# ---- one VM's datastore or network ----
_ATTRIBUTE = {"datastore": r"데이터\s*스토어|datastore", "network": r"네트워크(?!\s*어댑터)|포트\s*그룹|network(?!\s*adapter)"}
_PLAIN = re.compile(
    r"(?:이|가|은|는|을|를|의|에|좀|지금|현재|쓰는|쓰고|써|쓰나|쓰지|쓰는지|사용하는|사용중인|사용해|있는|있어|있나|있지|있나요|있는지|붙어|붙은|붙어있어|붙어있는|연결|연결된|연결돼|연결되어|연결돼있어"
    r"|올라가|올라간|저장된|저장돼|저장되어|들어|들어있는|어디|어디에|어디야|어디지|어디에요|어느|어떤|무슨|뭐|뭐야|뭔지|뭔가요|뭐지|무엇|이름|것|거|거야|곳|요|야"
    r"|알려줘|알려|알려주세요|보여줘|보여|보여주세요|말해줘|확인해줘|조회해줘|줘|주세요)(?:은|는|이|가|을|를|에|의|야|요|지|도)?")


def vm_attribute_asked(request: str, name: str = "") -> Tuple[str, str]:
    """(the VM as typed, "datastore" or "network") when the whole sentence asks which one a named VM is on ("bvx-testvm01
    데이터스토어 알려줘", "bvx-mcp 는 어느 네트워크에 붙어 있어?"), else ("", ""). Whether it is a VM's name is the caller's to see."""
    text = re.sub(r"[?.!~]+\s*$", "", request or "").strip()
    asked = [k for k, noun in _ATTRIBUTE.items() if re.search(rf"(?:{noun})", text, re.I)]
    if len(asked) != 1 or len(text) > 120:
        return "", ""
    who = name.strip()
    if who and re.search(rf"(?<![A-Za-z0-9_.-]){re.escape(who)}(?![A-Za-z0-9_-])", text, re.I):
        rest = re.sub(rf"(?<![A-Za-z0-9_.-]){re.escape(who)}(?![A-Za-z0-9_-])", " ", text, count=1, flags=re.I)
    else:
        found = re.match(rf"\s*({_NAME})(?![A-Za-z0-9_-])", text)
        if not found or who:
            return "", ""
        who, rest = found.group(1), text[found.end():]
    rest = re.sub(r"^\s*(?:vms?(?![a-z])|가상\s*머신)", " ", rest, flags=re.I)         # beside the name; at the end it is the VMs of a datastore
    rest = re.sub(rf"(?:{_ATTRIBUTE[asked[0]]})", " ", rest, count=1, flags=re.I)
    words = re.findall(r"[가-힣]+|[A-Za-z0-9_.-]+|[^\s]", rest)
    return (who, asked[0]) if all(_PLAIN.fullmatch(w.lower()) for w in words) else ("", "")


# ---- not in a power state ----
_NOT_IN = re.compile(r"(?:전원\s*(?:이|은)?\s*)?(?:안\s*(?P<a>켜|꺼)(?:진|져\s*있는)|(?P<b>켜|꺼)(?:지지|져\s*있지)\s*않(?:은|는)|(?:실행|가동|작동|동작)\s*중\s*이?\s*(?:아닌|(?:이|지)\s*않은))")
# What may stand before it: nothing, the VMs, another condition ("스냅샷 있는", "esx08 에서"), a word of time. Not "Tools 안 켜진 VM":
# it is the Tools that do not run there.
_BEFORE_NOT_IN = re.compile(r"(?:^|[,.·]|(?:는|은|인|한|된|의|중|에|에서|이고|고|며|와|과|랑|및|이나|또는|혹은|거나|외에|가운데|이상|동안|넘게|째|어제|그제|오늘|일주일|하루|이틀|사흘|(?:이번|지난|저번)\s*[주달]|올해|최근|요즘|계속|내내|(?<=[가-힣]\s)(?:후|뒤)|번도|(?<=[일주달월])간|부터|(?:vm|가상\s*머신|것)\s*도)|/|(?<![a-z])vms?|가상\s*머신|지금|현재|아직|전혀|모든|전체|\d)\s*$", re.I)
_IS_NOT_NOT = re.compile(r"\s*(?:(?:가상\s*머신|vms?|것|거|건|게)\s*)?(?:이|가)?\s*(?:아닌|아니)", re.I)


# "빼고", "상관없고", "은 됐고" right behind the VMs they turn down.
_TURNED = re.compile(r"\s*(?:상태(?:인|의)?)?\s*(?:(?:가상\s*머신|vms?|것|거|건|게)\s*(?:들)?)?\s*(?:목록|리스트)?\s*(?:만)?\s*(?:은|는|을|를|이|가|도)?\s*(?:다|전부|모두)?\s*"
                     r"(?:빼|뺀|제외|말고(?!\s*도)|아닌|아니|이?외(?:에는|에|의)?(?![가-힣])|없이|대신|필요\s*없|관심\s*없|상관\s*없|됐|무시|숨기|걸러|거르|버리|제쳐"
                     r"|(?:(?:are|is)\s+)?(?:excluded|left\s+out))", re.I)
# "꺼지거나 일시 중지된 VM": a state whose noun stands behind the next one.
_OR_STATE = r"(?=거나\s*(?:안\s*)?(?:일시|서스펜드|켜|꺼|정지|중지|중단|종료|실행|가동))"
_STATE_OR = re.compile(rf"(?:일시\s*(?:중지|정지|중단)(?:되|됐|돼\s*있|되어\s*있)|(?:켜|꺼)(?:지|졌|져\s*있)){_OR_STATE}거나")
_SUSPENDED_OR = re.compile(rf"일시\s*(?:중지|정지|중단)(?:되|됐|돼\s*있|되어\s*있|\s*상태이){_OR_STATE}"
                           r"|(?<![a-z])suspended(?=\s*(?:,|or|and)\s*(?:the\s+)?(?:powered|turned))|(?:(?<=off or )|(?<=off and )|(?<=on or )|(?<=on and ))suspended(?![a-z])", re.I)
_ON_OR_OFF = re.compile(rf"(?P<on>켜(?:진|져\s*있는)|켜(?:지|졌|져\s*있){_OR_STATE}|(?:실행|가동|작동|동작)\s*중인|(?<![a-z])(?:powered|turned)[\s-]*on(?![a-z]))|(?P<off>꺼(?:진|져\s*있는)|꺼(?:지|졌|져\s*있){_OR_STATE}|종료된|(?<![a-z])(?:powered|turned)[\s-]*off(?![a-z]))", re.I)
_AMONG = re.compile(r"(?<![가-힣])중(?:에서|에|인)?(?![가-힣])|가운데(?:에서)?")
_AND_OR = re.compile(r"또는|혹은|이나(?![가-힣])|거나|(?<=[가-힣a-z\s])(?:과|와|이랑|랑|하고|및)(?![가-힣])|[,/·]|(?<![a-z])(?:or|and)(?![a-z])", re.I)
_EVERY_STATE = frozenset(("poweredon", "poweredoff", "suspended"))
STATE_UNREAD = "unread"


# "일시 중지된 VM 과 꺼진 VM 은 빼고": nothing but the word that joins them stands between the two, and what is said of one is said of both.
_JOINED = re.compile(rf"\s*(?:상태(?:인|의)?)?\s*(?P<noun>{_THE_VMS})?\s*(?:들)?\s*(?P<list>목록|리스트)?\s*(?:은|는|이|가|을|를)?\s*"
                     r"(?:(?P<comma>,)|,?\s*(?:과|와|이?랑|하고|및|그리고|또는|혹은|이?거나|이나|도|[/·+&]|(?:or|and)(?![a-z])))\s*(?:the\s+|those\s+)?(?:전원\s*(?:이|은)?\s*)?", re.I)
_NOUN_AT = re.compile(rf"\s*(?:상태(?:인|의)?)?\s*(?P<noun>{_THE_VMS})", re.I)
_ENDS_WITH_NOUN = re.compile(rf"(?P<noun>{_THE_VMS})$", re.I)
_ANOTHER_CLAUSE = re.compile(r"목록|리스트|보여|알려|만(?![가-힣])")


def _said_of_both(text: str, one: Tuple[int, int, FrozenSet[str]], other: Tuple[int, int, FrozenSet[str]]) -> bool:
    """Whether two states are joined, so that the word turning one down turns down the other. Not "켜진 VM, 꺼진 건 빼고": "the ones" are of
    the VMs before the comma."""
    link = _JOINED.fullmatch(text, one[1], other[0])
    if not link:
        return False
    if not link.group("comma"):
        return True
    mine, its = (_ENDS_WITH_NOUN.search(text[start:end]) or _NOUN_AT.match(text, end) for start, end, _ in (one, other))
    the_ones = ("것", "거", "건")
    return not link.group("list") and not (mine and its and its.group("noun") in the_ones and mine.group("noun") not in the_ones)


def power_asked(request: str) -> Union[None, str, FrozenSet[str]]:
    """The power states a sentence asks for that says "suspended" or "not on"/"not off", None for any other sentence (power_filter reads
    those), STATE_UNREAD when one is turned down in a way not read here.

    Each state said is taken with what stands behind it: "일시 중지된 VM 말고 꺼진 VM" is off, "꺼진 VM 또는 일시 중지된 VM" either. Read
    one at a time, the first one found decided for the sentence (QA of #1207). Two that are joined are turned down together:
    "일시 중지된 VM 과 꺼진 VM 빼고" gave the suspended ones (its QA r2).
    """
    text = one_space(request)
    said: List[Tuple[int, int, FrozenSet[str]]] = [(m.start(), m.end(), _EVERY_STATE - {"suspended"}) for m in NOT_SUSPENDED.finditer(text)]
    for shape, state in ((SUSPENDED, "suspended"), (_SUSPENDED_OR, "suspended"), (STOPPED, "poweredoff")):
        said += [(m.start(), m.end(), frozenset((state,))) for m in shape.finditer(text) if not any(a < m.end() and m.start() < b for a, b, _ in said)]
    for m in _NOT_IN.finditer(text):
        if not _BEFORE_NOT_IN.search(text[:m.start()]) or (_IS_NOT_NOT.match(text, m.end()) and not said and not _ON_OR_OFF.search(text[:m.start()])):
            return None
        said.append((m.start(), m.end(), _EVERY_STATE - {"poweredoff" if (m.group("a") or m.group("b")) == "꺼" else "poweredon"}))
    if not said:
        return None
    for m in _ON_OR_OFF.finditer(text):
        if not any(a < m.end() and m.start() < b for a, b, _ in said):
            said.append((m.start(), m.end(), frozenset(("poweredon" if m.group("on") else "poweredoff",))))
    said.sort(key=lambda one: one[0])
    ends = [one[0] for one in said[1:]] + [len(text)]
    behind = [bool(_TURNED.match(text, end, stop)) for (_, end, _), stop in zip(said, ends)]
    before = [vm_counts.turned_down_before(text[said[i - 1][1] if i else 0:one[0]]) for i, one in enumerate(said)]
    joined = [_said_of_both(text, one, other) for one, other in zip(said, said[1:])]
    for i in reversed(range(len(joined))):
        if behind[i + 1] and not behind[i] and not before[i]:
            if joined[i]:
                behind[i] = True
            elif not _AMONG.search(text, said[i][1], said[i + 1][0]) and not _ANOTHER_CLAUSE.search(text, said[i][1], said[i + 1][0]) \
                    and "," not in text[said[i][1]:said[i + 1][0]]:
                return STATE_UNREAD                        # "꺼진 VM 은 물론 일시 중지된 VM 도 빼고"
    for i, both in enumerate(joined):                      # "except suspended VMs and powered off VMs"
        before[i + 1] = before[i + 1] or both and before[i]
    wanted: Optional[FrozenSet[str]] = None
    without: FrozenSet[str] = frozenset()
    last = 0
    for i, (start, end, states) in enumerate(said):
        if behind[i] or before[i]:
            without |= states
        elif vm_counts.turned_down(_AMONG.split(vm_counts.up_to_the_next(text[end:ends[i]]), maxsplit=1)[0]):
            return STATE_UNREAD
        elif wanted is None:
            wanted = states
        else:
            between = text[max(last - 1, 0):start]
            both = wanted & states
            wanted = wanted | states if joined[i - 1] or _AND_OR.search(between) and not _AMONG.search(between) or not both else both
        last = end
    return (_EVERY_STATE if wanted is None else wanted) - without or STATE_UNREAD


_IN_WORDS = {frozenset(("poweredon",)): "켜진 것만", frozenset(("poweredoff",)): "꺼진 것만", frozenset(("suspended",)): "일시 중지된 것만",
             _EVERY_STATE - {"poweredon"}: "안 켜진 것만", _EVERY_STATE - {"poweredoff"}: "안 꺼진 것만", _EVERY_STATE - {"suspended"}: "일시 중지된 것 빼고", _EVERY_STATE: ""}
_LINKS = re.compile(r"(?<![가-힣a-z])(?:과|와|이?랑|하고|및|그리고|또는|혹은|이?거나|이나|or|and|,)(?![가-힣a-z])", re.I)


def vms_asked(text: str) -> Optional[Tuple["vm_counts.Asked", str]]:
    """What vm_counts.asked reads, and the power states it does not ("일시 중지된 것만") in words of their own; None for any other sentence."""
    states = power_asked(text)
    if states is None:
        ask = vm_counts.asked(text)
        return (ask, "") if ask is not None else None
    ask = None if isinstance(states, str) else vm_counts.asked(f"켜진 {_LINKS.sub(' ', _without_read_states(text))}")
    return (ask._replace(power=""), _IN_WORDS[states]) if ask is not None and ask.power == "on" else None


# "esx08 의 안 켜진 VM": the host in front of the list. A cluster, a folder or a datastore there is read before this (vm_scope).
_ON_A_HOST = re.compile(r"^\s*(?:esx[\w.-]*?\s*(?:호스트)?|(?=[\w.-]*[-_.\d])[A-Za-z0-9][\w.-]*?\s*호스트)\s*(?:에\s*있는|에서|의|에)\s+", re.I)
# The finished state right before the VMs it picks: not "VM 전원이 안 켜진다", nor "켜지지 않는 VM", which will not go on.
_POWERED_VMS = re.compile(r"(?:안\s*(?:켜|꺼)(?:진|져\s*있는)|(?:켜|꺼)(?:지지|져\s*있지)\s*않은)\s*(?:상태(?:인|의)?\s*)?(?:가상\s*머신|vms?(?![a-z]))", re.I)


# "어제 안 켜진 VM", "한 번도 안 켜진", "재부팅 후 안 켜진": a time in front of the state, which vm_dropped.since_when says was not applied.
_SINCE_WHEN = re.compile(r"^\s*(?:(?:오늘|어제|그제|그저께|방금|요즘|최근(?:에)?|(?:이번|지난|저번)\s*(?:주말?|달)|(?:최근|지난)?\s*(?:\d{1,3}\s*(?:시간|일|주일?|개월|달)|일주일|(?:한|두|세)\s*(?:시간|주|달))(?:\s*(?:이상|넘게|동안|간|째|이내|전부터|전))?)(?:에|에도|부터)?|한\s*번도|"
                         r"(?:재부팅|재시작|재기동|정전|장애|점검|작업)\s*(?:이후|후)(?:에|에도)?)\s+(?:아직\s*(?:도\s*)?|계속\s*)?(?=안\s*(?:켜|꺼))", re.I)


def lists_vms_by_power(request: str) -> bool:
    """"안 켜진 VM 목록": the VMs in a state, not the symptom "VM 이 안 켜져" whose word it carries. With the documents loaded it opened
    KB 312675 (159, 12-24). Only a sentence vms_asked reads whole as a list or a count of VMs; one word more ("안 켜진 VM 원인",
    "안 켜지는 VM") and it is the symptom still."""
    if not _POWERED_VMS.search(request) or re.search(r"뭐\s*(?:야|예요|에요|지|죠|냐|니)|무엇", request):
        return False                                       # "안 켜진 VM이 뭐야?": the documents', as "꺼진 VM이 뭐야?" is
    asked = re.sub(r"(vm|머신)\s*(?:의\s*)?(?:이름\s*만|이름|용량)(?=\s|$)", r"\1 ", _SINCE_WHEN.sub("", _ON_A_HOST.sub("", request, count=1), count=1), flags=re.I)
    # Not "… 메모리 큰 순으로": the list of a power state is not put in that order ("꺼진 VM 메모리 큰 순" is not), and does not say so.
    asked = re.sub(r"(?<=\s)있으면(?=\s|$)", " ", asked)
    ask, _ = vms_asked(asked) or (None, "")
    return ask is not None and ask.kind == "vm"


_STATES_SAID = {frozenset(("poweredon",)): "켜진 VM", frozenset(("poweredoff",)): "꺼진 VM", frozenset(("suspended",)): "일시 중지된 VM",
                _EVERY_STATE - {"poweredon"}: "켜지지 않은 VM", _EVERY_STATE - {"poweredoff"}: "꺼지지 않은 VM", _EVERY_STATE - {"suspended"}: "일시 중지되지 않은 VM"}


def only_a_state(request: str) -> str:
    """"꺼진 VM" when the sentence asks for the VMs in that state and for nothing else ("에 꺼진 VM 있어?"), else "". Not "CBT 꺼진 VM",
    "꺼진 지 30일 넘은 VM": those are filtered by the power alone, and none of that is none of these."""
    states = power_asked(request)
    if states is None:
        said = {m.lastgroup for m in _ON_OR_OFF.finditer(request or "")}
        states = frozenset(("powered" + str(said.pop()),)) if len(said) == 1 else None
    if states is None or states == STATE_UNREAD or not vm_counts.only_filler(_without_read_states(request)):
        return ""
    return _STATES_SAID.get(states, "")          # type: ignore[arg-type]


def nothing_but_a_state(request: str) -> bool:
    """"꺼진 것만", "전원 켜진 것만 알려줘": a power state, and not whose."""
    text = (request or "").lower()
    return not vm_counts._KIND_WORD[0][1].search(text) and (bool(only_a_state(text)) or vm_counts.says_a_state(text) and vm_counts.only_filler(
        re.sub(r"전원(?:이|은|을)?(?![가-힣])", " ", vm_counts._STATE_WORD.sub(" ", text))))


def in_that_state(before: str, request: str) -> str:
    """"vmx-21 인 올해 만든 꺼진 VM": the sentence that asks for those of `before` in the state `request` is nothing but. In front of the VMs, where every reader of a sentence
    looks for it: behind them ("… VM 중 꺼진 것만") a pool that is not known went without a word. "" where `before` has a state of its own, or no VMs to put it in front of, and for "안 꺼진 것만"
    and "일시 중지된 것만", beside which not every condition of `before` is read."""
    state = only_a_state(request) or {"off": "꺼진 VM", "on": "켜진 VM"}.get(vm_counts._state(request), "")
    if state not in ("꺼진 VM", "켜진 VM") or vm_counts.says_a_state(before) or power_asked(before) is not None:
        return ""
    vms = vm_counts._KIND_WORD[0][1].search(before.lower())
    return f"{before[:vms.start()]}{state}{before[vms.end():]}" if vms else ""


UNREAD_STATE = "물은 전원 상태로 고른 목록이 아닙니다."


def _without_read_states(text: str) -> str:
    """The sentence without the power states read in it, turned down or not: "하드웨어 버전 21인 VM 중 꺼진 것 빼고"."""
    text = one_space(text)
    for shape in (_STATE_OR, NOT_SUSPENDED, SUSPENDED, _SUSPENDED_OR, _NOT_IN, _ON_OR_OFF):
        while True:
            m = shape.search(text)
            if not m:
                break
            aside = _TURNED.match(text, m.end())
            vm = re.search(r"(?:vms?|가상\s*머신)$", m.group(), re.I)
            text = one_space(f"{vm_counts.up_to_the_next(text[:m.start()])} {vm.group() if vm else ''} {re.sub(r'^[가-힣]+', '', text[aside.end():]) if aside else text[m.end():]}")
    return text


# ---- everything but what the sentence names ----
_KIND = r"(?:호스트|서버|클러스터|데이터\s*스토어|네트워크|포트\s*그룹|가상\s*머신|vms?(?![a-z])|hosts?(?![a-z])|clusters?(?![a-z])|datastores?(?![a-z])|networks?(?![a-z]))"
_NAMES = rf"(?P<names>{_NAME}(?:\s*(?:,|와|과|이랑|랑|하고|및|and)\s*{_NAME})*)(?![A-Za-z0-9_-])"
_HELD = rf"\s*(?:의\s*)?(?:{_KIND}\s*(?:들)?)?\s*(?:목록|리스트)?\s*(?:만)?\s*(?:은|는|을|를|이|가)?\s*"
_ASIDE = r"(?P<but>말고(?!\s*도))|빼고|뺀|제외하고|제외한|제외|아닌|이?외(?:에는|에|의)?(?![가-힣])|(?:에|에서)?\s*(?:없는|있지\s*않은|안\s*(?:있는|도는|올라간))|안\s*쓰는|(?:쓰|사용하)지\s*않는"
_LEFT_OUT = (
    re.compile(rf"^\s*(?:(?:현재|지금|우리)\s+)?{_NAMES}{_HELD}(?:{_ASIDE})\s*(?P<rest>\S.*)$", re.I),
    re.compile(rf"^\s*(?P<rest>.*{_KIND}\s*(?:들)?\s*(?:목록|리스트)?)\s*(?:에서|중에서|중에|중)\s*{_NAMES}{_HELD}"
               r"(?:빼고|빼|제외하고|제외해|제외|말고)\s*(?:줘|주세요)?(?P<more>\s*(?:보여|알려|나머지|전부|모두).*)?\s*[?.!~]*\s*$", re.I),
    re.compile(rf"^\s*(?P<rest>.*{_KIND}(?:\s*list)?)\s+(?:that\s+are\s+|which\s+are\s+)?(?:except(?:\s+for)?|excluding|other\s+than|apart\s+from|without|but\s+not|not)\s+(?:those\s+)?(?:on\s+)?"
               rf"(?:the\s+)?(?:hosts?\s+|clusters?\s+)?{_NAMES}\s*[?.!]*\s*$", re.I),
    re.compile(rf"^\s*{_NAMES}\s*(?:호스트|클러스터)?\s*(?:의|에\s*있는)?\s*(?P<rest>가상\s*머신|vms?)\s*(?:들)?\s*(?:만)?\s*(?:은|는|을|를)?\s*(?:빼고|제외하고|말고)(?P<more>\s*(?:보여|알려|나머지|전부|모두).*)?\s*[?.!~]*\s*$", re.I))
_OTHER_PLACES = re.compile(r"^\s*(?:(?:그\s*)?(?:다른|나머지|밖의)\s*)(?:(?:호스트|서버|클러스터)\s*(?:들)?\s*(?:의|에\s*있는|에서\s*도는|에|위의)?\s*(?=.*(?:가상\s*머신|vm)))?|^\s*(?:호스트|서버|클러스터)\s*(?:들)?\s*(?:의|에\s*있는|에서\s*도는|에|위의)\s*(?=.*(?:가상\s*머신|vm))", re.I)


class LeftOut(NamedTuple):
    names: Tuple[str, ...]
    rest: str                                              # the sentence without them
    instead: bool                                          # "esx08 말고 esx09 VM 목록": another one is named in their place


def _read_beside_a_version(rest: str) -> bool:
    """Whether the table of the hardware versions reads all that stands behind "vmx-15 말고": the VMs, by their power, their sizes, a host or another version. In any other sentence
    ("… 스냅샷 있는 VM", "… 올해 만든 VM") the version was taken for a VM's name, or the other condition went."""
    from . import vm_scope
    text = version_aside(rest) or rest
    if vm_scope.order(text):
        return False                                       # that table has no such order
    text = one_space(re.sub(r"(?<![\w.])\d{1,3}\s*(?:개|대)만?(?=\s*[?.!]*$)", "", re.sub(r"^\s*(?:다른|전체|모든)\s+", "", text)))
    read = vm_scope._conditions(text)
    if read is not None:
        return read[3] is None and not read[1].system
    scope = vm_scope.asked(text)
    return scope is not None and scope.snapshots is None and not scope.ask.system and scope.kind not in ("pool", "folder", "datacenter")


def left_out(request: str) -> Optional[LeftOut]:
    """What "esx08 빼고 VM 목록" leaves out: main gave the VMs of esx08, the ones not wanted (#1186). Only where the names and the word
    that turns them down stand side by side, and what is left asks for a kind of object; None for any other sentence."""
    text = one_space(request)
    if len(text) > 120:
        return None
    for shape in _LEFT_OUT:
        found = shape.match(text)
        if not found:
            continue
        parts = found.groupdict()
        names = tuple(dict.fromkeys(re.findall(_NAME, parts["names"])))
        versions = all(re.fullmatch(r"vmx-?\d+", n, re.I) for n in names)
        if versions and _read_beside_a_version(parts["rest"]):
            return None                                    # a hardware version, which its own reader turns down
        rest = _OTHER_PLACES.sub("", " ".join(f"{parts['rest']} {parts.get('more') or ''}".split()))
        if re.search(_KIND, rest, re.I):
            another = _NAME if versions else rf"(?![vV][mM][xX]-?\d){_NAME}"
            return LeftOut(names, rest, bool(parts.get("but")) and bool(re.search(rf"(?<![A-Za-z0-9_.-]){another}", rest)))
    return None


def not_left_out(names: Iterable[str]) -> str:
    return f"빼지 못한 이름: {', '.join(names)}."


# ---- one kind of object turned down for another ----
_THINGS = (("snapshot", r"(?:(?:가상\s*머신|vms?)\s*)?스냅샷|(?:vm\s+)?snapshots?"), ("template", r"(?:(?:가상\s*머신|vms?)\s*)?템플릿|(?:vm\s+)?templates?"), ("policy", r"(?:스토리지|저장소)\s*정책|storage\s+polic(?:y|ies)"),
           ("pool", r"리소스\s*풀|resource\s+pools?"), ("folder", r"폴더|folders?"), ("portgroup", r"(?:분산\s*)?포트\s*그룹|port\s*groups?"), ("dvs", r"분산\s*스위치"), ("vss", r"표준\s*스위치"),
           ("datacenter", r"데이터\s*센터|data\s*centers?"), ("alarm", r"(?:vcenter\s+)?(?:알람|경보)|alarms?"), ("datastore", r"데이터\s*(?:스토어|저장소)|datastores?"), ("cluster", r"클러스터|clusters?"),
           ("network", r"네트워크|networks?"), ("host", r"(?:esxi?\s*)?호스트|(?:esxi?\s+)?hosts?"), ("vm", r"가상\s*머신|vms?|virtual\s+machines?"))
_THING = "(?:" + "|".join(shape for _, shape in _THINGS) + r")(?![a-z0-9_.-])"
_FACE = r"(?:\s*(?:목록|리스트|용량|여유\s*공간|현황|정보|상태|이름|버전|개수|대수)|\s+(?:lists?|status|capacity|versions?|names?)(?![a-z]))"
_ONE_THING = rf"{_THING}\s*(?:들)?(?:\s*의)?{_FACE}{{0,2}}"
_OPENING = r"^\s*(?:(?:아니요?|그냥|이번에는?|지금|현재|그럼|나는|난)\s*,?\s+)*"
_NOT_IT = (r"(?:(?:은|는|을|를)?\s*(?:말(?:고|구)(?:는|요)?(?!\s*도)|(?P<but>빼고|제외하고)|대신에?)|(?:이|가)?\s*(?:아니라|아니고)"
           r"|(?:은|는)?\s*(?:됐고|필요\s*없고|안\s*봐도\s*되고))")
_TURNED_DOWN = re.compile(rf"{_OPENING}(?P<first>{_ONE_THING}(?:\s*(?:,|와|과|이랑|랑|하고|및)\s*{_ONE_THING})*)\s*{_NOT_IT}\s*,?\s*(?P<second>\S.*)$", re.I)
_IN_ORDER = r"(?:\s*(?:(?:큰|작은|많은|적은|높은|낮은|이름)\s*)순(?:서)?(?:으로|대로)?)?"
_ASKED_TO_SEE = r"(?:(?:보여|알려|찾아|뽑아|말해)\s*|(?:조회|확인|정리)\s*해\s*)(?:줘요?|주세요|주십시오|줄래요?|봐)"
# "이 호스트 버전 보여줘": what the pointer means is read after this (pointing.py), the sentence being the second kind's by then.
_SHOW_IT = re.compile(rf"(?P<of>(?:이|그)\s*{_THING}\s*(?:의\s*)?)?(?P<what>{_ONE_THING}|(?<=\s){_FACE}){_IN_ORDER}\s*(?:을|를|은|는|이|가|만|좀)?\s*(?:좀\s*)?"
                      rf"(?:{_ASKED_TO_SEE}|보고\s*싶어요?|있어요?)?\s*[?.!~]*\s*", re.I)
# "데이터스토어 용량 보여줘, 클러스터 목록 말고": the first one is asked for in full, the other is a list or a figure of its own.
_AFTERWARDS = re.compile(rf"(?P<second>{_ONE_THING}{_IN_ORDER}\s*(?:을|를|만|좀)?\s*(?:좀\s*)?{_ASKED_TO_SEE})\s*[,.]?\s*(?P<first>{_THING}\s*(?:들)?(?:\s*의)?{_FACE}{{1,2}})\s*(?:은|는|을|를|이|가)?\s*"
                         r"(?:말(?:고|구)(?:요)?|빼고(?:요)?|아니고(?:요)?|제외하고|대신(?:에)?)\s*[?.!~]*\s*", re.I)
_SHOW_ENGLISH = rf"(?:please\s+)?(?:show|list|give|get|display)(?:\s+me)?\s+(?:(?:the|all|all\s+the)\s+)?{_THING}{_FACE}?"
_INSTEAD_ENGLISH = re.compile(rf"(?P<second>{_SHOW_ENGLISH})\s*(?:,\s*|\s+)(?:and\s+)?(?:instead\s+of|rather\s+than|not)\s+(?:the\s+)?(?P<first>{_THING}{_FACE}?)\s*(?:please\s*)?[?.!]*"
                              rf"|(?:instead\s+of|not)\s+(?:the\s+)?(?P<first2>{_THING}{_FACE}?)\s*(?:,\s*(?:but\s+)?|\s+but\s+)(?P<second2>{_SHOW_ENGLISH})\s*(?:please\s*)?[?.!]*", re.I)


def _kind_of(said: str) -> str:
    return next((key for key, shape in _THINGS if re.match(rf"\s*(?:{shape})(?![a-z0-9_.-])", said, re.I)), "")


def _kind_in(said: str) -> str:
    """The kind a request in English or one with a pointer is of: the last one it names."""
    found = [m.group() for m in re.finditer(_THING, said, re.I)]
    return _kind_of(found[-1]) if found else ""


def instead_of(request: str) -> str:
    """"데이터스토어 용량 보여줘" of "클러스터 목록 말고 데이터스토어 용량 보여줘", "" for any other sentence. The first kind named was the one
    listed: the one not wanted (#1213). Only where nothing but kinds of object stand on both sides, and the two are not the same:
    a name turned down is left_out's, "꺼진 VM 말고 켜진 VM" the power words', "방법 말고 삭제 방법" a page's.

    "빼고" needs the first to be a list or a figure: "네트워크 빼고 VM 정보" leaves a part of the VM out."""
    text = one_space(request)
    if len(text) > 120:
        return ""
    after = _AFTERWARDS.fullmatch(text)
    if after:
        return after.group("second") if _kind_of(after.group("first")) != _kind_of(after.group("second")) else ""
    english = _INSTEAD_ENGLISH.fullmatch(text)
    if english:
        first, second = english.group("first") or english.group("first2"), (english.group("second") or english.group("second2")).strip()
        return second if _kind_of(first) != _kind_in(second) else ""
    turned: set = set()
    rest = text
    for _ in range(3):                                     # "VM 목록 말고 호스트 목록 말고 클러스터 목록"
        found = _TURNED_DOWN.match(rest)
        if not found:
            break
        first = found.group("first")
        if found.group("but") and not re.search(_FACE, first):
            return ""
        turned |= {_kind_of(m.group()) for m in re.finditer(_ONE_THING, first, re.I)}
        rest = found.group("second")
    if not turned:
        return ""
    show = _SHOW_IT.fullmatch(rest)
    if show and show.group("of"):
        return rest                                        # "VM 목록 말고 이 호스트 VM 목록": of that one, not every one
    if show:
        return "" if _kind_of(rest) in turned else rest
    ask, _state = vms_asked(rest) or (None, "")            # "호스트 말고 꺼진 VM 보여줘", "클러스터 말고 호스트 몇 대야?"
    return rest if ask is not None and ask.kind and ask.kind not in turned and ask.want != vm_counts.CONFIRM else ""
