"""Which hosts a sentence asks for by their connection to vCenter ("연결 끊긴 호스트 있어?").

The REST host list carries connection_state, but no sentence was read against it: "연결 끊긴 호스트 있어?" got every host,
"호스트 4대를 표시합니다.", and nothing said that the condition had not been applied (QA of #1158, P3) -- four rows under a
question that asks whether there is one read as four disconnected hosts.

An allow-list, as docs/KOREAN-PHRASING-CHECKLIST.md asks for: the condition is applied only when the sentence is made of
that condition, the hosts and the words of a list question. Anything else in it -- an object, another part ("NIC 연결 끊긴
호스트"), a time ("어제 연결 끊긴 호스트"), a cause, a fix -- leaves the list as it was, and the answer says that the hosts were not picked by it.
"""
from __future__ import annotations

import re
from typing import Any, List, Tuple

# The states vCenter gives a host: CONNECTED, DISCONNECTED (taken out by hand), NOT_RESPONDING (vCenter lost it). A user who
# asks for "끊긴" or "응답 없는" hosts means every one vCenter cannot manage now; the column tells the two apart.
APART, CONNECTED, UNREAD = "apart", "connected", "unread"
SAID = {APART: "연결되지 않은 호스트", CONNECTED: "연결된 호스트"}
UNFILTERED = "연결이 끊긴 호스트만 고른 목록이 아닙니다(연결 상태는 지금의 값)."

_HOST = re.compile(r"호스트(?:들)?|(?<![a-z])(?:hosts?|esxi?)(?![a-z0-9])", re.I)
_LINK = r"(?:(?:연결|접속|통신)\s*(?:상태)?\s*(?:이|가|은|는|도)?\s*)"
# "안 끊긴", "끊기지 않은" first: they hold the words of the other one.
_STILL_CONNECTED = re.compile(_LINK + r"?(?:안\s*끊(?:긴|어진)|끊(?:기|어지)지\s*않은)"
                              r"|(?:연결|접속)\s*(?:된|돼\s*있는|되어\s*있는|되는)|(?<![a-z])(?<!not )(?<!not-)connected(?![a-z])", re.I)
_CUT_OFF = re.compile(_LINK + r"?끊(?:긴|어진|김|어짐|겨\s*있는|어져\s*있는)(?:\s*상태(?:인|의)?)?"
                      r"|" + _LINK + r"(?:해제된|안\s*(?:된|되는|돼\s*있는|되어\s*있는)|되(?:지|어\s*있지)\s*(?:않은|않는|못한)|못\s*(?:한|하는)|없는)"
                      r"|응답\s*(?:이|을|은)?\s*(?:없는|없음|안\s*하는|하지\s*않는|못\s*하는)(?:\s*상태(?:인|의)?)?"
                      r"|(?<![a-z])(?:disconnected|not[\s-]connected|not[\s-]*responding|unresponsive)(?![a-z])", re.I)
# The same said in a form the list above does not have ("호스트 연결이 왜 끊겨?", "연결 끊겼던 호스트"): not read, and said so.
_SOMEHOW = re.compile(r"끊(?:기|겨|겼|어지|어져|어졌)|응답\s*(?:이|을)?\s*(?:없|안\s*하|하지\s*않)", re.I)
_LEFT_OUT = re.compile(r"빼(?:고|줘)?|제외(?:하고|한)?|말고(?!\s*도)|(?<![a-z])(?:except|excluding|without)(?![a-z])", re.I)
_LIST_WORDS = re.compile(
    r"목록|리스트|현황|(?:몇\s*대|몇\s*개)(?:야|예요|인가요|인지|나)?|상태|있(?:어요?|나요?|는지|습니까|을까요?)|없(?:어요?|나요?|지요?|는지|습니까)"
    r"|(?:(?:조회|확인|정리)(?:\s*해)?\s*)?(?:보여\s*|알려\s*|뽑아\s*|찾아\s*)?(?:줘요?|주세요|줄래요?)|조회|확인"
    r"|뭐(?:야|예요)?|어(?:느|떤)|(?<![가-힣])(?:것|거|게|건)|중(?:에서?)?|가운데|혹시|하나라도|vcenter|(?<![a-z])esxi?(?![a-z])"
    r"|(?<![a-z])(?:list|show|get|which|how\s+many|are\s+there|any|me|the|all|of|is|are|now)(?![a-z])", re.I)
_FILL = re.compile(r"전체|모든|모두|전부|현재|지금|좀|나머지|만|[과와의을를은는이가도에인야]|[\s?.!,~·]+")


def asked(request: str) -> str:
    """APART, CONNECTED, or UNREAD for a sentence with that condition in it and more than the condition; "" without one.

    Args:
        request: The user's sentence.

    Returns:
        The hosts to keep. "연결 끊긴 호스트 빼고" is CONNECTED and "연결된 호스트 말고" is APART.
    """
    text = request or ""
    if not _HOST.search(text):
        return ""
    state, said = CONNECTED, _STILL_CONNECTED.search(text)
    if not said:
        state, said = APART, _CUT_OFF.search(text)
    if not said:
        return UNREAD if _SOMEHOW.search(text) else ""
    rest = f"{text[:said.start()]} {text[said.end():]}"
    rest, left_out = _LEFT_OUT.subn(" ", rest)
    if left_out:
        state = CONNECTED if state == APART else APART
    if _FILL.sub("", _LIST_WORDS.sub(" ", _HOST.sub(" ", rest))):
        # "esx08 에 연결된 스위치", "VM 에 연결된 호스트": connected to something else, no condition on the host's own state.
        return "" if _STILL_CONNECTED.search(text) else UNREAD
    return state


def keep(rows: Any, request: str) -> Tuple[Any, str]:
    """The rows of the hosts asked for and what they are ("연결되지 않은 호스트"), or the rows as they came and "".

    A list with no connection_state at all is left: nothing in it says which hosts are connected."""
    state = asked(request)
    if state not in SAID or not isinstance(rows, list) \
            or not any(isinstance(r, dict) and r.get("connection_state") for r in rows):
        return rows, ""
    kept: List[Any] = [r for r in rows if isinstance(r, dict)
                       and (str(r.get("connection_state") or "").upper() == "CONNECTED") is (state == CONNECTED)]
    return kept, SAID[state]


# "ks-vcs9-mgmt vCenter 연결 끊긴 호스트 있어?" (159, 12-24): vCenter runs in a VM of its own name, so the name picked that VM out of 146 and
# the answer read "one host is disconnected". Beside a question about hosts the name is the vCenter's, whose hosts these all are.
_OF_VCENTER = re.compile(r"(?:vcenter|vcsa|브이센터)(?:\s*(?:server|서버))?\s*(?:의|에서|에)?\s*", re.I)
_HOST_WORDS = r"(?:esxi?\s*)?(?:호스트(?:들)?|hosts?)(?:의|은|는|이|가)?\s*"
_SHOW = r"\s*(?:을|를|은|는)?\s*(?:(?:좀\s*)?(?:조회|확인)?\s*(?:보여|알려)?\s*(?:해\s*)?(?:줘요?|주세요)|조회|확인)?\s*[?.!~]*"
_THE_HOSTS = re.compile(_HOST_WORDS + r"(?:(?:전체\s*)?(?:목록|리스트)|몇\s*대(?:야|예요|인가요|있어요?|\s*있어요?)?|연결\s*상태)" + _SHOW, re.I)
# Said with "vCenter", these are its hosts too; "<name> 호스트 상태" alone may be the host the VM is on.
_THE_HOSTS_OF_IT = re.compile(_HOST_WORDS + r"(?:현황|상태)?" + _SHOW, re.I)
_THE_VM = re.compile(r"(?<![a-z])vms?(?![a-z])|가상\s*머신|(?:^|\s)(?:이|가)\s|올라|도는|돌고|돌아가|구동|실행|떠\s*있|속한", re.I)


def without_own_vcenter(request: str, name: str, vc_host: str) -> str:
    """The question about hosts without the name of the vCenter it is asked of, or "" when it is not such a question.

    Args:
        request: The user's sentence.
        name: What the model sent as the object's name: "", or this vCenter's own ("ks-vcs9-mgmt", "ks-vcs9-mgmt vCenter").
        vc_host: The address this server reaches its vCenter by.
    """
    host = (vc_host or "").strip().lower()
    host = re.sub(r":\d+$", "", host.split("://", 1)[-1].split("/", 1)[0]).rstrip(".")     # config keeps a port that was given with it
    if not host or not _HOST.search(request or ""):
        return ""
    names = [host] + ([host.split(".", 1)[0]] if "." in host and not re.fullmatch(r"[\d.]+|.*:.*", host) else [])
    # Reached by its short name, the domain is not known here: any after that name is taken for it.
    domain = r"(?:\.[a-z0-9-]+)*" if re.fullmatch(r"[a-z0-9-]+", host) else ""
    own = re.compile(r"(?<![a-z0-9_.-])(?:" + "|".join(re.escape(n) for n in names) + rf"){domain}(?![a-z0-9_-]|\.[a-z0-9])\s*", re.I)
    if name and _OF_VCENTER.sub(" ", own.sub(" ", name)).strip():
        return ""                                          # another object's name
    if not name and not own.search(request):
        return ""
    called = bool(_OF_VCENTER.search(own.sub(" ", name or "")))
    rest = re.sub(own.pattern + r"(?:(?:의|에서|에)(?=\s))?\s*", " ", request, flags=re.I).strip()
    plain = _OF_VCENTER.sub(" ", rest).strip()
    called = called or plain != rest
    if asked(plain) in SAID or _THE_HOSTS.fullmatch(plain) or called and _THE_HOSTS_OF_IT.fullmatch(plain):
        return plain
    return plain if asked(plain) == UNREAD and not _THE_VM.search(rest) else ""


def own_name_with_domain(request: str, name: str, vc_host: str) -> str:
    """This vCenter's short name when it is reached by that alone and the question has it with a domain, "" otherwise."""
    short = re.sub(r":\d+$", "", (vc_host or "").strip().split("://", 1)[-1].split("/", 1)[0]).rstrip(".")
    if not re.fullmatch(r"[a-z0-9-]+", short, re.I):
        return ""
    return short if re.search(rf"(?<![a-z0-9_.-]){re.escape(short)}\.[a-z0-9]", f"{name or ''} {request or ''}", re.I) else ""


_LINK_STATE = re.compile(r"(?:연결|접속|통신)\s*상태|(?<![a-z])connection\s+stat(?:e|us)(?![a-z])", re.I)
_STATE_KO = {"connected": "연결됨", "disconnected": "연결 끊김", "notresponding": "응답 없음"}


def beside_a_vm(request: str, vm: str) -> bool:
    """Whether a question about hosts' connection has this VM's name in it or beside it ("bvx-testvm02 연결 끊긴 호스트 있어?")."""
    rest = re.sub(rf"(?<![\w.-]){re.escape(vm)}(?![a-z0-9_-])", " ", request or "", flags=re.I) if vm else request or ""
    return bool(asked(rest) or _HOST.search(rest) and _LINK_STATE.search(rest))


_BEFORE_NOW = re.compile(r"적\s*(?:이|은|도)?\s*(?:있|없)|이력|내역|기록|끊[겼어].{0,2}(?:던|었)|언제|어제|그제|그저께|오늘|지난|최근|\d\s*(?:분|시간|일|주|개월|월)(?![가-힣]*\s*버전)", re.I)


def host_of_vm_line(vm: str, host: str, state: str, request: str = "") -> str:
    """The connection of the host the VM is on. "전체 188대 중 1대가 해당합니다" over that VM's row read as one disconnected host."""
    if not host:
        return f"{vm} 은(는) VM 이름이고, 이 VM 이 있는 호스트를 vCenter 가 알려 주지 않아 호스트의 연결 상태를 답하지 못했습니다."
    said = f"지금 {_STATE_KO.get(state.lower(), state)}({state})입니다" if state else "읽지 못했습니다"
    return (f"{vm} 은(는) VM 이름입니다. 이 VM 이 있는 호스트 {host} 의 연결 상태는 {said}. "
            + ("지금의 값이고, 전에 끊긴 적이 있는지는 읽지 않았습니다. " if _BEFORE_NOW.search(request) else "")
            + "호스트 전체는 \"연결 끊긴 호스트 있어?\" 로 물어 주세요.")
