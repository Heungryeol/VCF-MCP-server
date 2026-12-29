"""The condition in front of "VM" that a list was not cut by ("백업 안 된 VM", "30일 이상 꺼져 있는 VM", "어제 삭제된 VM"; #1195).

Each came back as every VM, or as every VM that is off, with no word on what was left out: a reader takes the rows for the answer. Here is the
one place that looks at such a sentence after the readers that know their own conditions (vm_scope, vm_age, vm_counts):

- `no_address`, `oldest`: answered, from what the sweeps have already ("디스크 500GB 넘는 VM" is vm_scope.by_disk).
- `history`: a list of the VMs there are now is no answer to which were deleted or changed. Said, without a list.
- `since_when`, `unread`: the list stays and the words it was not cut by are quoted behind the first line.

`unread` takes only a **finished modifier right before the VMs and nothing but a list's words after them** (docs/KOREAN-PHRASING-CHECKLIST.md):
measured on 2,043 sentences the plain list answered, a note on every word left over would stand on questions, orders and how-tos as well.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import snapshot_ask, vm_conditions, vm_counts, vm_scope

Row = Dict[str, Any]

_VM = r"(?:vms?(?![a-z0-9_-])|가상\s*머신)(?:\s*들)?"
_TELL = r"(?:좀\s*)?(?:(?:알려|보여|찾아|뽑아)\s*(?:줘요?|주세요|줄래요?)|(?:확인|조회)\s*(?:해\s*(?:줘요?|주세요))?)"
_HAVE = r"(?:있(?:어요?|나요?|는지|습니까)|없(?:어요?|나요?))"
# What may follow the VMs: a list, a count, "있어?" and a word that asks. Not a verb of their own ("VM 삭제해줘", "VM 이 느려요").
_LISTED = (rf"\s*(?:만|은|는|이|가|을|를|도)?(?:\s*(?:전체|모든|모두|전부|다))?(?:\s*(?:목록|리스트|현황|이름)(?:을|를|만|은|는)?)?(?:\s*\d{{1,3}}\s*(?:개|대)(?:만)?)?"
           rf"(?:\s*(?:몇\s*(?:대|개)(?:야|예요|인가요|나\s*{_HAVE}|이나\s*{_HAVE}|\s*{_HAVE})?|{_HAVE}|뭐(?:야|가\s*{_HAVE})|어떤\s*(?:게|것이)\s*{_HAVE}))?(?:\s*{_TELL})?\s*[?.!~]*\s*")
_LEAD = re.compile(r"^\s*(?:(?:우리|지금|현재|혹시|그럼|그러면|전체|모든|여기|(?:이\s*)?(?:vsphere|vcenter|vmware|환경))(?:의|에서|에)?\s+)+", re.I)
_ON_OFF = r"(?:전원\s*(?:이\s*)?)?(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는)"


_NO_ADDRESS = re.compile(rf"\s*(?:{_LEAD.pattern[1:]})?(?:ip(?:\s*(?:주소|address))?|아이피(?:\s*주소)?)\s*(?:이|가|은|는)?\s*(?:아직\s*)?"
                         rf"(?:없는(?!\s*지)|(?:할당\s*|못\s*)?(?:안\s*(?:된|받은|잡힌|나오는|보이는)|받지\s*(?:못한|않은))|할당되지\s*않은|못\s*받은|안\s*잡히는)\s*(?:{_ON_OFF}\s*)?{_VM}{_LISTED}", re.I)


def _line(request: str) -> str:
    """The sentence with one space between its words, "" for one too long to be such a question: 2,000 spaces took 0.8 seconds."""
    text = " ".join((request or "").split())
    return text if len(text) <= 200 else ""


def no_address(request: str) -> bool:
    """"IP 없는 VM 목록": whole, or not at all ("IP 없는 VM 원인")."""
    return bool(_NO_ADDRESS.fullmatch(_line(request)))


def without_address(rows: List[Row]) -> List[Row]:
    return [r for r in rows if not str(r.get("ip") or "").strip()]


NO_ADDRESS_LINE = "VMware Tools 가 알려 준 IP 가 없는 VM 입니다 — 꺼졌거나 Tools 가 돌지 않는 VM 도 들어 있고, 게스트 안에 주소가 설정돼 있는지는 알 수 없습니다."

_OLDEST = re.compile(rf"\s*(?:(?:가장|제일)\s*)?오래된\s*(?P<state>{_ON_OFF})?\s*{_VM}(?P<rest>{_LISTED})", re.I)


_OLDEST_ENGLISH = re.compile(rf"(?:(?:show|list|give)\s+(?:me\s+)?)?(?:the\s+)?(?:(?P<n>\d{{1,3}})\s+)?oldest\s+(?:(?P<m>\d{{1,3}})\s+)?{_VM}\s*[?.!]*", re.I)


def oldest(request: str) -> str:
    """"가장 오래된 VM 5개" written as the order by creation date the list has (vm_scope.order), "" for any other sentence."""
    english = _OLDEST_ENGLISH.fullmatch(_line(request))
    if english:
        return " ".join(filter(None, ("VM 생성일 오래된 순", f"{english.group('n') or english.group('m')}개" if english.group("n") or english.group("m") else "")))
    m = _OLDEST.fullmatch(_line(request))
    if not m or re.search(r"몇\s*(?:대|개)", m.group("rest")):
        return ""
    many = re.search(r"\d{1,3}\s*(?:개|대)", m.group("rest"))
    return " ".join(filter(None, (m.group("state"), "VM 생성일 오래된 순", many.group() if many else "")))


_NEVER = re.compile(rf"\s*(?:{_LEAD.pattern[1:]})?한\s*번도\s*(?:전원\s*(?:이|을)?\s*)?(?:(?P<on>켜진|켜지|켠|켜|부팅(?:된|한|하)|시작(?:된|한|하))|(?P<off>꺼진|꺼지|끈|꺼|종료(?:된|한|하)))\s*(?:적\s*(?:이|도)?\s*없(?:는|었던)|지\s*않은)\s*{_VM}(?P<rest>{_LISTED})", re.I)


def never(request: str) -> Tuple[str, str]:
    """"한 번도 켜진 적 없는 VM": (the list there is, what is not known of it); ("", "") for any other. The word "켜진" in it picked the 125 VMs that are on."""
    m = _NEVER.fullmatch(_line(request))
    if not m:
        return "", ""
    now, was = ("꺼진", "켜진") if m.group("on") else ("켜진", "꺼진")
    return (f"{now} VM{m.group('rest')}", f"한 번이라도 {was} 적이 있는지는 vCenter 의 목록에 없어 고르지 못했습니다" + ("." if re.search(r"몇\s*(?:대|개)", m.group("rest")) else f" — 지금 {now} VM 전부입니다."))


_WHEN = (r"(?:(?:오늘|금일|어제|그제|엊그제|그저께|최근(?:에)?|방금|요즘|(?:이번|지난|저번)\s*(?:주|달|주말)|올해|작년|\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?"
         r"|(?:최근|지난)?\s*\d{1,3}\s*(?:시간|일|주|개월|달)(?:\s*(?:간|동안|이내|안|내|사이|전))?)(?:에|에\s*만)?\s*)")
_CHANGED = re.compile(rf"\s*(?:{_LEAD.pattern[1:]})?{_WHEN}?(?:(?P<gone>삭제|제거)(?:된|한|했던|됐던)|(?P<gone2>지운|지워진|없어진|사라진)"
                      rf"|(?:(?:구성|설정|사양|스펙)\s*(?:이|가|을|를)?\s*)?(?P<changed>변경|수정)(?:된|한|했던|됐던)|(?:(?:구성|설정|사양|스펙)\s*(?:이|가|을|를)?\s*)?(?P<changed2>바뀐|바꾼))\s*{_VM}{_LISTED}", re.I)


_VM_FIRST = re.compile(rf"^\s*(?P<when>{_WHEN})?(?P<vm>{_VM})(?:들)?\s*(?:중(?:에서?)?\s*)?(?P<what>\S.*?(?:된|한|던|운|진|뀐|꾼))\s*(?:거|것|게)(?:들)?(?=\s|$)", re.I)


def history(request: str) -> str:
    """The answer to "어제 삭제된 VM", "최근 변경된 VM 목록", "" for any other sentence."""
    # "어제 VM 삭제된 거 있어?" is "어제 삭제된 VM 있어?".
    m = _CHANGED.fullmatch(_VM_FIRST.sub(lambda f: f"{f.group('when') or ''}{f.group('what')} {f.group('vm')}", _line(request), count=1))
    if not m:
        return ""
    if m.group("gone") or m.group("gone2"):
        return ("삭제된 VM 은 vCenter 의 지금 목록에 남지 않아 이 서버가 보여 드릴 수 없습니다(삭제된 VM 이 없다는 뜻은 아닙니다). "
                "언제 누가 지웠는지는 vSphere Client 의 모니터 > 이벤트에서 확인해 주세요.")
    return ("어느 VM 의 구성이 언제 바뀌었는지는 이 서버가 읽지 않아 골라 드릴 수 없습니다(바뀐 VM 이 없다는 뜻은 아닙니다). "
            "변경 기록은 vSphere Client 에서 그 VM 의 모니터 > 이벤트에서 확인해 주세요.")


_EVENTS = re.compile(rf"\s*(?:{_LEAD.pattern[1:]})?{_WHEN}?(?:(?P<vm>[A-Za-z0-9][\w.-]*)\s*)?(?<![A-Za-z0-9_.-]){_VM}\s*(?:의\s*)?(?:최근\s*)?이벤트(?:\s*(?:로그|기록|이력|내역))?{_LISTED}", re.I | re.A)


def events(request: str) -> str:
    """The answer to "bvx-testvm01 VM 이벤트", which was the list of every VM; "" for any other sentence."""
    m = _EVENTS.fullmatch(_line(request))
    of = f"VM {m.group('vm')} 의" if m and m.group("vm") else "그 VM 의"
    return (f"VM 의 이벤트 목록은 이 서버가 읽지 않아 보여 드릴 수 없습니다(이벤트가 없다는 뜻은 아닙니다). vSphere Client 에서 {of} 모니터 > 이벤트에서 확인해 주세요.") if m else ""


_SWITCHED = re.compile(r"(?P<off>꺼(?:진|져\s*있(?:는|던)))|(?P<on>켜(?:진|져\s*있(?:는|던)))", re.I)


def _modifier(request: str) -> Optional[str]:
    """What stands before the VMs of a list, without the words that only lead in; None where the sentence is no such list."""
    m = re.fullmatch(rf"(?P<mod>.+?)\s*(?<![A-Za-z0-9_.-]){_VM}{_LISTED}", " ".join((request or "").split()), re.I)
    if not m or re.search(_VM, m.group("mod"), re.I) or len(m.group("mod")) > 40:
        return None
    return _LEAD.sub("", m.group("mod") + " ").strip()


_NOT_THE_TIME = re.compile(r"(?:전원\s*(?:이|을)?\s*)?(?:꺼|켜)(?:진|져\s*있(?:는|던))(?:\s*지)?|(?<=\s)(?:상태(?:인|의)|계속|쭉|이후로)(?=\s|$)", re.I)


def since_when(request: str, placed: bool = False) -> str:
    """The note on "30일 이상 꺼져 있는 VM", "어제 꺼진 VM", "" where no time is said of the power state. `placed`: the list is of the place in the
    sentence ("esx08 에서 어제 꺼진 VM"), which is applied."""
    mod = _modifier(request) or ""
    mod = re.sub(r"안\s*켜(?=진|져\s*있)", "꺼", _AT.sub("", mod) if placed else mod)           # "3개월 동안 안 켜진 VM"
    state = _SWITCHED.search(mod)
    if not state or vm_counts._NEGATED.search(mod) or snapshot_ask._MADE.search(mod):
        return ""
    said = " ".join(_NOT_THE_TIME.sub(" ", f" {mod} ").split())
    if not re.search(snapshot_ask._LENGTH, said, re.I) and not snapshot_ask._TIME_SAID.search(said):
        return ""
    where = ("이 목록에는 VM 이 언제 꺼졌는지가 없습니다. 전원을 끈 기록은 vSphere Client 의 모니터 > 이벤트에 있습니다." if state.group("off") else
             "이 목록에는 VM 이 언제 켜졌는지가 없습니다. 켜진 때는 \"VM 업타임 보여줘\" 로 볼 수 있습니다.")
    return f"문장의 '{said}' 은(는) 조건으로 적용하지 않았습니다 — {where}"


# A modifier that picks nothing: how the list is asked for, or what kind of thing it is; and a VM's own name.
_PICKS_NOTHING = re.compile(r"(?:(?:등록|생성|배포)(?:된|되어\s*있는|돼\s*있는)|만들어(?:진|져\s*있는)|있는|존재하는|보유(?:한|\s*중인)|(?:운영|관리|사용)\s*(?:하는|되는|중인)|남은|나머지|다른|또\s*다른|이런|그런|해당|.*(?:이라는|라는|라고\s*하는))", re.I)
_ENDS = re.compile(r"(?:[가-힣]*(?:된|한|은|는|인|던|진|운|린|난|긴|온|쓴|큰|찬|단|든|뜬|준|둔|용|이상|이하|초과|미만))$")
# The words power_filter reads and vm_counts does not ("정지된", "전원 off 인"), where the list was cut by one.
_STATE_WORDS = re.compile(r"(?:전원\s*)?(?:상태\s*)?(?:이|가)?\s*(?<![a-z])(?:power(?:ed)?[\s-]*)?(?:on|off)(?![a-z])\s*(?:상태)?(?:인)?|(?:강제\s*)?(?:정지|중지|종료)된|(?:실행|가동|작동|동작)\s*중인|전원\s*(?:이\s*|을\s*)?(?:꺼|켜)[가-힣]+", re.I)
# "ks-mgmt-cl01 에서 CPU 낮은 VM": the place is vm_scope's to speak of -- and the gateway's, which knows this vCenter's own names. An address is neither's.
_AT = re.compile(r"^(?!\d+(?:\.\d+){3})['\"]?[A-Za-z0-9][\w.-]*?['\"]?\s*(?:(?:클러스터|호스트|데이터\s*스토어|네트워크|포트\s*그룹|폴더|리소스\s*풀|데이터\s*센터|vcenter)\s*)?(?:에\s*(?:있는|올라간|올라가\s*있는)|에서\s*(?:도는|돌고\s*있는)|에서|의)(?:\s+|$)", re.I)


_ONLY_A_TIME = re.compile(rf"(?!(?:오늘|금일|today)$|다음)(?:{snapshot_ask._LENGTH}\s*(?:전|ago)|{snapshot_ask._TIME_SAID.pattern})(?:\s*(?:에|의))?", re.I)


def only_a_time(request: str, placed: bool = False) -> str:
    """The note on "3일 전 VM", "지난주 VM 목록": made then, or there then? The list is of now, and the words went without one on them."""
    said = _modifier(request) or ""
    said = _AT.sub("", said) if placed else said
    if not _ONLY_A_TIME.fullmatch(said):
        return ""
    said = re.sub(r"\s*(?:에|의)$", "", said)
    return f"문장의 '{said}' 은(는) 조건으로 적용하지 않았습니다 — 지금 있는 VM 의 목록입니다. 그때 만든 VM 은 \"{said}{'' if re.search('어제|그제|그저께|올해|방금|작년', said) else '에'} 만든 VM\" 처럼 물어 주세요."


def unread(request: str, filtered: bool = False) -> str:
    """The note that a list of VMs was not cut by what its sentence says of them, "" where every word was read or it is no such list.
    `filtered`: the list was cut by a power state."""
    mod = _modifier(request)
    if not mod or vm_conditions.left_out(request) is not None:
        return ""
    # The list has no disk column: "디스크 할당 500GB 이상", which vm_scope.by_disk leaves alone, is a bound read by nobody.
    disk = any(what == "디스크" for what, _ in vm_counts._bounds(mod.lower())[0])
    if not disk and (vm_conditions.vms_asked(request) is not None or vm_scope.plain_list(request)):
        return ""
    if vm_counts._NEGATED.search(re.sub(r"(?<![가-힣])(?:안|못)\s|않은|없는", " ", mod)) or not disk and not _ENDS.search(mod):
        return ""                                          # "… 빼고", "… 아닌": the readers of a negation say their own
    said = _AT.sub("", mod)
    said = re.sub(rf"(?:^|(?<=\s))(?:안\s*)?{_ON_OFF}(?=\s|$)", " ", said)
    said = _STATE_WORDS.sub(" ", said) if filtered else said
    said = re.sub(r"(?:^|(?<=\s))(?:상태(?:인|의)|(?:전원\s*(?:이|은|을)?))(?=\s|$)", " ", said) if filtered else said          # "전원이 꺼진 상태인"
    said = " ".join(re.sub(r"\s*(?:이고|이면서|인데|중에서?|중)\s*$", "", said).split())
    # A name alone ("ks-vcs7 꺼져 있는 VM") may be a vCenter's, which the gateway speaks of.
    if not said or re.fullmatch(r"[\w.-]*[A-Za-z][\w.-]*", said, re.A) or _PICKS_NOTHING.fullmatch(said) \
            or not disk and not vm_counts._left_over(vm_counts._bounds(said.lower())[1]):
        return ""
    return f"문장의 '{said}' 은(는) 조건으로 적용하지 않았습니다."


def of_a_place(request: str) -> bool:
    """"esx08 의 느린 VM": the sweep of the hosts' VMs read the place, and nothing behind it but a power state."""
    return bool(_AT.match(_modifier(request) or ""))


def note(request: str, filtered: bool = False) -> str:
    return since_when(request) or only_a_time(request) or unread(request, filtered)
