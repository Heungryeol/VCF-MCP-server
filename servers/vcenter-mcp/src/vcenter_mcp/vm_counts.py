"""Sentences that ask how many there are, whether a number is right, or for the VMs of one guest OS (#1136, #1137, #1147).

"지금 vcenter 에 vm 몇 개 있어?" was answered with fifteen rows and the number in the line above them; "그래서 총 134대가 있다는
거지?" read 134 as the rows to show; "guest os 가 windows인건 몇개야" gave every VM, unfiltered, and did not say so.

An allow-list, as docs/KOREAN-PHRASING-CHECKLIST.md asks for: a sentence is read here only when it is made of one kind of
object, at most one guest OS, a power state, a number and the words of a question. Any other word in it -- a host's name, a
threshold, "호스트별", "더 올릴 수" -- leaves it to the route it had. What names a guest OS and is not read here is told that the
list was not picked by it (names_a_guest, UNREAD_GUEST).
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

COUNT, LIST, CONFIRM = "count", "list", "confirm"

# kind -> (how it is called, the counting unit, its REST list)
KINDS = {"vm": ("VM", "대", "/api/vcenter/vm"), "host": ("호스트", "대", "/api/vcenter/host"),
         "datastore": ("데이터스토어", "개", "/api/vcenter/datastore"), "cluster": ("클러스터", "개", "/api/vcenter/cluster"),
         "network": ("네트워크", "개", "/api/vcenter/network")}

_A, _Z = r"(?<![a-z0-9_.-])", r"(?![a-z0-9_-])"            # a word of its own, not a piece of a name ("win-vm-01")
_KIND_WORD = (
    ("vm", re.compile(rf"가상\s*(?:머신|서버)|{_A}(?:vms?|virtual\s+machines?){_Z}")),
    ("host", re.compile(rf"(?:{_A}esxi?\s*)?호스트|{_A}esxi?\s*서버|{_A}(?:esxi?\s+)?hosts?{_Z}")),
    ("datastore", re.compile(rf"데이터\s*(?:스토어|저장소)|{_A}datastores?{_Z}")),
    ("cluster", re.compile(rf"클러스터|{_A}clusters?{_Z}")),
    ("network", re.compile(rf"네트워크|{_A}networks?{_Z}")),
)


class _OS(NamedTuple):
    label: str
    said: str                                              # in the sentence
    value: str                                             # in vCenter's name of the guest OS


_OWN = rf"(?:{_A}|(?<=(?<![a-z])non-))"                       # "non-windows" too
_LINUX_TAIL = r"(?:\s*(?:enterprise|엔터프라이즈))?(?:\s*(?:linux|리눅스))?"
_SYSTEMS = (
    _OS("Windows Server", rf"(?:{_OWN}(?:ms\s*|microsoft\s*)?windows\s*(?:server|서버)|윈도우?즈?\s*(?:서버|server))", r"windows server"),
    _OS("Windows", rf"(?:{_OWN}(?:ms\s*|microsoft\s*)?windows(?![a-z_-])|윈도우?즈?(?!\s*(?:서버|server)))", r"windows"),
    _OS("Ubuntu", rf"(?:{_OWN}ubuntu(?![a-z_-])|우분투){_LINUX_TAIL}", r"ubuntu"),
    _OS("CentOS", rf"(?:{_OWN}centos(?![a-z_-])|센트\s*오에스|센토스){_LINUX_TAIL}", r"centos"),
    _OS("Red Hat", rf"(?:{_OWN}(?:rhel|red\s*hat)(?![a-z_-])|레드햇){_LINUX_TAIL}", r"red hat|rhel"),
    _OS("Debian", rf"(?:{_OWN}debian(?![a-z_-])|데비안){_LINUX_TAIL}", r"debian"),
    _OS("SUSE", rf"(?:{_OWN}(?:suse|sles)(?![a-z_-])|수세){_LINUX_TAIL}", r"suse|sles"),
    _OS("Rocky Linux", rf"(?:{_OWN}rocky(?![a-z_-])|록키|로키){_LINUX_TAIL}", r"rocky"),
    _OS("AlmaLinux", rf"(?:{_OWN}alma(?:linux)?(?![a-z_-])|알마){_LINUX_TAIL}", r"alma"),
    _OS("Oracle Linux", r"(?:oracle|오라클)\s*(?:linux|리눅스)", r"oracle linux"),
    _OS("Photon OS", rf"(?:{_OWN}photon(?![a-z_-])|포톤)(?:\s*(?:os(?![a-z])|오에스))?{_LINUX_TAIL}", r"photon"),
    _OS("Linux", rf"(?:{_OWN}linux(?![a-z_-])|리눅스)",
        r"linux|ubuntu|centos|red hat|rhel|debian|suse|sles|rocky|alma|fedora|photon|coreos"),
    # ESXi is a host's word first: a guest OS only where the sentence says nested, or that the OS is ESXi (_ESXI_IS_A_GUEST).
    _OS("ESXi", rf"(?:중첩|(?<![a-z])nested)\s*(?:된\s*)?esxi?(?![a-z0-9_-])|{_OWN}esxi?\s*(?:중첩|nested)|{_OWN}esxi?(?![a-z0-9_-])", r"esx"),
)
_ESXI_IS_A_GUEST = re.compile(r"중첩|nested|(?:게스트|guest|(?<![a-z])os|운영\s*체제)[^,.?]{0,8}esxi?|esxi?\s*(?:인|가\s*아닌|이\s*아닌)(?![가-힣]*\s*호스트)")
# A version behind the system's name; a number that counts VMs is none ("윈도우 5대").
_VERSION = re.compile(r"\s*(?:버전\s*)?(\d+(?:\.\d+)*)(?![\d.]*\s*(?:대|개|건))(?:\s*버전)?")
_OS_WORD = re.compile(r"(?:(?:guest|게스트)\s*(?:os(?![a-z])|오에스|운영\s*체제)?|(?<![a-z])os(?![a-z])|오에스|운영\s*체제)\s*(?:가|는|은|이|로|를|:|=)?(?![가-힣])")
_LEFT_OUT_AFTER = re.compile(r"\s*(?:인|이|가|은|는|을|를)?\s*(?:(?:가상\s*머신|vms?)\s*(?:들)?\s*(?:은|는|을|를)?\s*)?"
                             r"(?:(?:빼고|뺀|제외하고|제외한|제외|말고(?!\s*도)|아닌|아니고|이외의|이외에|외의)(?:\s*(?:다른|나머지))?"
                             # "윈도우 안 깔린 VM": the 안 was read as the filler of "환경 안에", and the Windows VMs were given (QA r1 P2-1).
                             r"|안\s*(?:깔린|쓰는|돌리는|돌아가는|도는|설치된|올라간)|설치\s*안\s*된"
                             r"|(?:깔려\s*있|설치되|설치돼\s*있|쓰|사용하|돌리)지\s*않(?:은|는))")
_LEFT_OUT_BEFORE = re.compile(r"(?:(?<![a-z])non[\s-]*|(?<![a-z])not\s+(?:running\s+)?|(?<![a-z])(?:except|excluding|without)(?:\s+for)?\s+)$")
# "안 꺼진" is on, "안 켜진" off: each before the word it holds.
_POWER = r"(?:전원\s*(?:이|은)?\s*)?"
# "꺼진 것 빼고", "꺼진 VM만 제외하고", "꺼진 거 아닌 것만", "꺼진 서버 외에" (the last three were read as "꺼진", QA r5 of #1186).
# Every space belongs to the word behind it: with one more between any two optional words, the spaces that `sub` leaves for "꺼진 켜진 안 …" were tried
# in every split, and 200 letters held the whole server for 35 seconds.
_BUT = (r"(?:\s*상태(?:인|의)?)?(?:\s*(?:가상\s*머신|가상\s*서버|서버|장비|vms?|것|거|건|게|애|놈|녀석)(?:\s*들)?)?(?:\s*만)?(?:\s*(?:은|는|을|를|이|가))?\s*"
        r"(?:빼고|뺀|제외하고|제외한|제외|말고(?!\s*도)|아닌|아니고|이?외(?:에는|에|의)?(?![가-힣]))")
_ON = re.compile(rf"{_POWER}(?:안\s*꺼(?:진|져\s*있는)(?!{_BUT})|꺼(?:지지|져\s*있지)\s*않은(?!{_BUT})|(?<!안)(?<!안\s)꺼(?:진|져\s*있는){_BUT})"
                 rf"|(?<!안)(?<!안\s){_POWER}켜(?:진|져\s*있는)(?!{_BUT})|(?:실행|가동|작동|동작)\s*중인|(?<![a-z])(?<!not\s)(?:powered|turned)[\s-]*(?:on(?![a-z])(?!{_BUT})|off{_BUT})")
_OFF = re.compile(rf"{_POWER}(?:안\s*켜(?:진|져\s*있는)(?!{_BUT})|켜(?:지지|져\s*있지)\s*않은(?!{_BUT})|(?<!안)(?<!안\s)켜(?:진|져\s*있는){_BUT})"
                  rf"|(?<!안)(?<!안\s){_POWER}꺼(?:진|져\s*있는)(?!{_BUT})|종료된|(?<![a-z])(?<!not\s)(?:powered|turned)[\s-]*(?:off(?![a-z])(?!{_BUT})|on{_BUT})")
_STATE_WORD = re.compile(r"(?:켜|꺼)(?:진|져|지지)|종료된|(?:실행|가동|작동|동작)\s*중인|(?<![a-z])(?:powered|turned)[\s-]*(?:on|off)(?![a-z])")
_NONE_THERE = re.compile(r"없(?:어|나|니|지|는지|을까|습니까)")       # "꺼진 거 없어?" asks for them

_HOW_MANY = re.compile(r"몇\s*(?:대|개)(?:나)?(?!\s*씩)|(?:총\s*)?(?:대수|개수|갯수|숫자)|얼마나|(?<![가-힣])(?:총\s*)?수(?=(?:는|가|를|야|요)?(?:[\s?.!,]|$))"
                       r"|(?<![a-z])(?:how\s+many|number\s+of|total\s+number|counts?(?:\s+of)?)(?![a-z])")
_HOW_MANY_OF_THEM = re.compile(r"몇\s*(?:대|개)|대수|개수|갯수|(?<![a-z])how\s+many(?![a-z])")       # "총 몇 대야?": of the answer before it
_PAGE_OF = re.compile(r"(?<![\w.,/-])\d{1,3}\s*(?:개|대)\s*(?:만|까지만)?(?=\s|$)")

# A number and, right behind it to the end of the sentence, the words that ask whether it is right.
_NUMBER = r"(?<![\w.,/-])(\d{1,3}(?:,\d{3})+|\d{1,6})"
_THING = r"(?:거|것|게|말|얘기|소리|뜻)"
_IS_IT = r"(?:이|인|가|은|는)?\s*(?:(?:맞(?:지|죠|아|나|네|는지|을까|습니까|는\s*거지|는\s*거죠)|지|죠|야|네|나|가|잖아|구나|입니까|예|에)(?:요)?)"
# Not "있어?": "CPU 낮은 VM 5개 있어?" asks for five of them.
_ASKS_IF_RIGHT = re.compile(
    _NUMBER + r"\s*(?:대|개)\s*(?P<about>정도|쯤)?\s*(?:"
    rf"(?:이|가)?\s*(?:있다는|있는|된다는|되는|이라는|라는|이란|란|인)\s*{_THING}\s*(?:{_IS_IT})?"
    r"|(?:이|가)?\s*(?:맞(?:지|죠|아|나|네|는지|을까|습니까)|(?:전부|다)(?:야|지|죠|인가|예|에)|있(?:지|죠|네)|이?(?:야|지|죠|네|나|구나|잖아)|인(?:가|지)|입니까|이?예|이?에)(?:요)?"
    r")\s*(?:확인(?:\s*해)?\s*(?:줘|주세요)?)?[\s?.!~]*$")
_RIGHT_BARE = re.compile(_NUMBER + r"\s*(?:이|가)?\s*맞(?:지|죠|아|나|습니까)(?:요)?[\s?.!~]*$")
# "134대의 VM 이 있는 거지?": the thing counted stands between the number and the ending.
_THEN_KIND = re.compile(_NUMBER + r"\s*(?:대|개)의\s*(?=\S)")
_ENDS_ASKING = re.compile(rf"(?:있는|있다는|라는)?\s*{_THING}\s*(?:{_IS_IT})[\s?.!~]*$|맞(?:지|죠|아|나|습니까)(?:요)?[\s?.!~]*$")
_RIGHT_ENGLISH = re.compile(rf"{_NUMBER}\s+(?=(?:vms?|virtual\s+machines?|(?:esxi?\s+)?hosts?|datastores?|clusters?|networks?)(?![a-z]))")
_ASKS_ENGLISH = re.compile(r"(?:,\s*|\s)(?:right|correct)\s*\?*\s*$|^\s*(?:so\s+)?(?:are\s+there|do\s+(?:we|i)\s+have|is\s+it)(?![a-z])")

_PARTICLE = r"(?:에서는|에서|에는|에|의|은|는|이|가|을|를|도|만|로)?"
_FILL = re.compile(
    rf"(?:우리|저희|회사|인프라|환경|시스템|여기|v\s*center|vcenter|브이센터|현재|지금|전체|전부|모든|모두|총|통틀어|합쳐서|합쳐|합계){_PARTICLE}"
    r"|내가|제가|나는|저는|다|좀|혹시|그래서|그럼|그러면|그러니까|근데|그런데|결국|즉|아|음"
    rf"|(?:들|중|가운데|내){_PARTICLE}|안(?:에서는|에서|에는|에|의)|{_PARTICLE}|인|야"
    r"|이고|이면서|그리고|있는|있는데|있(?:어|나|니|지|죠|어요|나요|습니까|는지|을까|을까요)|없(?:어|나|어요|나요)|존재하는|(?:돼|되|됩)(?:나|나요|요|니까|는지|지)?"
    r"|인지|(?:이|인|일)?(?:야|예요|에요|가요|가|지|지요|죠|까|까요|네)|입니까|이나|나|나요|요"
    r"|뭐|뭐야|뭐가|무엇|어떤|어느|얼마"
    r"|(?:인\s*)?(?:것|거|건|게|걸)(?:은|이|을|만|들|들만|들은)?|인(?:것|거|건|게|걸)(?:은|이|을|만|들)?"
    r"|(?:(?:조회|확인|정리)(?:해)?)?(?:보여|알려|찾아|뽑아|말해)?(?:줘|줘요|주세요|줄래|줄래요|봐|봐줘)?|보여주세요|표로|목록|리스트|현황|이름|(?:전원\s*)?상태"
    r"|쓰는|사용하는|사용중인|사용|돌리는|돌아가는|도는|설치된|깔린|올라간|기반|기반의|계열|계열의"
    r"|what|which|are|is|the|there|do|we|you|have|i|a|all|of|in|our|my|list|show|me|get|give|find|please|now|currently|total|so"
    r"|runs?|running|with|on|using|that|environment|infrastructure|inventory|right|correct|it|tell")
_TOKEN = re.compile(r"[가-힣]+|[a-z0-9_.-]*[a-z0-9]|[^\s가-힣a-z0-9?.!~,·:'\"“”‘’()-]")


class Asked(NamedTuple):
    want: str                                              # COUNT, LIST or CONFIRM
    kind: str = ""                                         # a key of KINDS; "" when the sentence names none ("총 134대라는 거지?", "꺼진 것만")
    system: Optional[_OS] = None
    version: str = ""
    left_out: bool = False                                 # the VMs that are NOT of the system
    power: str = ""                                        # "on" / "off"
    said: int = 0                                          # the number to be confirmed
    about: bool = False                                    # "190대 정도"
    limits: Tuple[str, ...] = ()                           # "메모리 32GB 이상", of a refined guest OS list only


# ---- a bound on a number ("메모리 32GB 이상"), the sentence's own words read by tools.infer_numeric_threshold too ----
LIMIT = re.compile(
    r"(?P<what>cpu|vcpu|코어|core|메모리|memory|ram|디스크|disk)\D{0,6}"
    r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>개|코어|core|vcpu|기가|gb|gib|g|tb|mb)?\s*"
    r"(?P<op>이상|이하|초과|미만|넘는|넘게|이상인|over|above|under|below|"
    r"at\s+least|at\s+most|more\s+than|less\s+than)",
    re.IGNORECASE)
_OF = {"cpu": ("CPU", "개", "cpu_count"), "메모리": ("메모리", "GB", "memory_GiB"), "디스크": ("디스크", "GB", "used_GB")}
_QUANTITY = {"vcpu": "cpu", "코어": "cpu", "core": "cpu", "memory": "메모리", "ram": "메모리", "disk": "디스크"}
_BOUND = (("이상", ("이상", "at least")), ("이하", ("이하", "at most")), ("초과", ("초과", "넘", "over", "above", "more")), ("미만", ("미만", "under", "below", "less")))


_OTHER_WAY = {"이상": "미만", "미만": "이상", "이하": "초과", "초과": "이하"}
# "메모리 32GB 이상 빼고", "이상인 것 말고", "이상이 아닌 VM": the VMs on the other side, not on this one (QA r4 of #1186).
_TURNED_ROUND = re.compile(r"\s*(?:이|인|가)?\s*(?:(?:것|거|건|가상\s*머신|vms?)\s*들?)?\s*(?:만)?\s*(?:은|는|을|를|이|가)?\s*"
                           r"(?:빼고|뺀|제외하고|제외한|제외|말고(?!\s*도)|아닌|이?외(?:에는|에|의)?(?![가-힣])|지\s*않은)(?:\s*(?:것|거|건)(?:만|들만)?)?")
_NEGATED = re.compile(r"빼(?!곡)|뺀|말고|제외|아닌|아니|않|없|못|(?<![가-힣])안\s|(?<![a-z])(?:except|excluding|without|not|non)(?![a-z])|n['’]t(?![a-z])")
_SET_ASIDE = re.compile(r"됐고|상관|무시|숨기|걸러|거르|버리|버려|제쳐|치우|(?<![가-힣])외(?:에|의)?(?![가-힣])|이외")
_NOT_BEFORE = re.compile(r"(?<![a-z])(?:not|non|except(?:\s+for)?|excluding|without|other\s+than|but)[\s-]+(?:the\s+|those\s+|(?:that|which)\s+are\s+)*$")


_EITHER = re.compile(r"거나|또는|혹은|(?<![a-z])or(?![a-z])")                              # both bounds are applied together, never one or the other
_TOGETHER = re.compile(r"\s*(?:인\s*(?:것|거))?\s*(?:과|와|이랑|랑|하고|및)(?![가-힣])")     # "32GB 이상과 꺼진 것 빼고"


def turned_round(text: str, end: int) -> bool:
    """Whether the bound that ends at `end` is one to leave out ("… 이상 빼고")."""
    return bool(_TURNED_ROUND.match(text or "", end))


class Bound(NamedTuple):
    said: str                                              # "메모리 32GB 이상"
    value: float


def _bounds(text: str) -> Tuple[Dict[Tuple[str, str], Bound], str]:
    """({(quantity, "low" or "high"): bound}, the text without them). A bound in a part of the sentence that is turned down in a way not
    read here ("32GB 이상은 필요 없고") is left in the text: its words are left over, and the answer says so."""
    out: Dict[Tuple[str, str], Bound] = {}
    rest = []
    for part in _halves(text):
        mine, left, at = {}, "", 0
        for m in LIMIT.finditer(part):
            what = m.group("what").lower()
            what = _QUANTITY.get(what, what)
            said = " ".join(m.group("op").lower().split())
            bound = next((k for k, words in _BOUND if said.startswith(words)), "")
            unit = (m.group("unit") or "").lower()
            if not bound or (what == "cpu") is (unit in ("기가", "gb", "gib", "g", "tb", "mb")) and unit:
                continue                                   # "디스크 2개 이상" is no size
            end = m.end()
            turned = _TURNED_ROUND.match(part, end)
            if turned:
                bound, end = _OTHER_WAY[bound], turned.end()
            value = float(m.group("num")) * {"tb": 1024, "mb": 1 / 1024}.get(unit, 1)
            mine[(what, "low" if bound in ("이상", "초과") else "high")] = Bound(
                f"{_OF[what][0]} {m.group('num')}{unit.upper() if unit in ('tb', 'mb') else _OF[what][1]} {bound}", value)
            left, at = f"{left}{part[at:m.start()]} ", end
        left += part[at:]
        turned_down = _NEGATED.search(_ON.sub(" ", _OFF.sub(" ", left))) or _EITHER.search(part) \
            or _TOGETHER.match(part, max((m.end() for m in LIMIT.finditer(part)), default=0)) and _NEGATED.search(part)
        if mine and turned_down:
            mine, left = {}, part
        out.update(mine)
        rest.append(left)
    return out, " ".join(rest)


def _halves(text: str) -> List[str]:
    """The list's own condition, then what refines it (refined)."""
    return re.split(r"(?<=vm 중) ", " ".join((text or "").split()))


def _down(text: str) -> bool:
    return bool(_NEGATED.search(text) or _SET_ASIDE.search(text))


def turned_down_before(text: str) -> bool:
    """Whether the text ends in an English word that turns down what comes next ("except the ")."""
    return bool(_NOT_BEFORE.search((text or "").lower()))


def up_to_the_next(text: str) -> str:
    """The text without the English word at its end that turns down what comes next."""
    return _NOT_BEFORE.sub(" ", (text or "").lower())


def turned_down(text: str) -> bool:
    """Whether any word of the text turns something down ("… 말고", "… 은 됐고", "without …"). The one list of such words: a condition that
    stands in a sentence with one its reader did not take is not applied (QA of #1207). "꺼진 거 없어?" only asks."""
    return _down(_NONE_THERE.sub(" ", (text or "").lower()))


def _state_unread(text: str) -> bool:
    """Whether a power state the text names is turned down in a way _ON and _OFF do not read ("꺼진 건 필요 없고", "without the powered
    off ones"): any word of _NEGATED behind it, up to the next state or number, or an English one before it. Then no state is asked for."""
    for part in _halves((text or "").lower()):
        rest = _NONE_THERE.sub(" ", part)
        for words in (_ON, _OFF):                          # "꺼진 것 빼고" is read: on
            rest = words.sub(lambda m: " " if _down(m.group()) else m.group(), rest)
        said = list(_STATE_WORD.finditer(rest))
        ends = sorted([m.start() for m in said] + [m.start() for m in LIMIT.finditer(rest)] + [len(rest)])
        for m in said:
            behind = rest[m.end():next(e for e in ends if e >= m.end())]
            if _down(behind) or _NOT_BEFORE.search(rest[:m.start()]):
                return True
    return False


def _confirmed(text: str) -> Tuple[Optional[int], str]:
    """(the number the sentence asks to be confirmed, the sentence without it and its ending), (None, text) without one."""
    for shape in (_ASKS_IF_RIGHT, _RIGHT_BARE):
        found = shape.search(text)
        if found:
            return int(found.group(1).replace(",", "")), text[:found.start()]
    found, end = _THEN_KIND.search(text), _ENDS_ASKING.search(text)
    if found and end and found.end() <= end.start():
        return int(found.group(1).replace(",", "")), f"{text[:found.start()]} {text[found.end():end.start()]}"
    found = _RIGHT_ENGLISH.search(text)
    if found and _ASKS_ENGLISH.search(text):
        return int(found.group(1).replace(",", "")), f"{text[:found.start()]} {text[found.end():]}"
    return None, text


def asks_if_right(request: str) -> bool:
    """Whether the number in the sentence is one to be confirmed ("VM 이 총 134대 맞아?"), not the rows to show ("VM 5개 보여줘")."""
    return _confirmed((request or "").lower())[0] is not None


def _guest(text: str) -> Tuple[Optional[_OS], str, bool, str, int]:
    """(system, version, left out, the text without the phrase, how many systems it names)."""
    found: List[Tuple[int, int, _OS]] = []
    for system in _SYSTEMS:
        for m in re.finditer(system.said, text):
            if system.label == "ESXi" and not _ESXI_IS_A_GUEST.search(text):
                continue
            if not any(m.start() < end and start < m.end() for start, end, _ in found):
                found.append((m.start(), m.end(), system))
    if len(found) != 1:
        return None, "", False, text, len(found)
    start, end, system = found[0]
    version = _VERSION.match(text, end)
    if version:
        end = version.end()
    before, after = text[:start], text[end:]
    left_out = _LEFT_OUT_AFTER.match(after)
    if left_out:
        after = after[left_out.end():]
    else:
        left_out = _LEFT_OUT_BEFORE.search(before)
        if left_out:
            before = before[:left_out.start()]
    return system, version.group(1) if version else "", bool(left_out), f"{before} {after}", 1


def without_system(request: str) -> str:
    """The sentence without the guest OS it names: the 9 of "RHEL 9 VM 목록" is no number of VMs."""
    system, version, _, rest, _ = _guest((request or "").lower())
    return rest if system and version else request or ""


def asked(request: str) -> Optional[Asked]:
    """What the sentence asks for, or None when any word of it is not one of these questions'.

    Args:
        request: The user's sentence.
    """
    text = re.sub(r"\s+", " ", (request or "").lower()).strip()
    if not text or len(text) > 120 or len(re.findall(r"vm|머신", text)) > 8:
        return None                                        # "VM VM VM …" 36 times over held the whole gateway for seconds in the patterns below
    said, text = _confirmed(text)
    system, version, left_out, text, _ = _guest(text)         # two systems named: none, and their words are left in the text
    if system:
        text = _OS_WORD.sub(" ", text)
        bare = re.sub(r"(?<=\s)서버(?=들|은|는|이|가|을|를|\s|$)", "", text)
        # "리눅스가 뭐야?" asks about no VM: the VMs, "서버" or a number has to be there.
        if said is None and len(bare) == len(text) and not _KIND_WORD[0][1].search(text) and not _HOW_MANY.search(text):
            return None
        text = bare
    kinds = []
    for kind, word in _KIND_WORD:
        text, n = word.subn(" ", text)
        if n:
            kinds.append(kind)
    if system:
        kinds = [k for k in kinds if k != "vm"] or ["vm"]
        if kinds != ["vm"]:
            return None
    if not kinds and re.search(rf"{_A}esxi?{_Z}", text):
        text, kinds = re.sub(rf"{_A}esxi?{_Z}", " ", text), ["host"]
    if len(kinds) > 1:
        return None
    limits: Dict[Tuple[str, str], Bound] = {}
    if system:                                             # "게스트 OS 가 Windows 이고 메모리 32GB 미만인 VM 은 총 몇 대야?" (159, 12-24)
        limits, text = _bounds(text)
    if _state_unread(text):
        return None
    power = ""
    for state, word in (("on", _ON), ("off", _OFF)):
        text, n = word.subn(" ", text)
        if n:
            if power or kinds not in (["vm"], []):
                return None
            power = state
    text, counted = _HOW_MANY.subn(" ", text)
    if said is None and not counted:
        text = _PAGE_OF.sub(" ", text, count=1)
    if any(not _FILL.fullmatch(token) for token in _TOKEN.findall(text)):
        return None
    if not kinds and ((said is None and not power and not (counted and _HOW_MANY_OF_THEM.search(request.lower()))) or (said is not None and _RIGHT_BARE.search(request.lower()))):
        return None                                        # "9000 맞아?": no unit and no object
    want = CONFIRM if said is not None else COUNT if counted else LIST
    rough = _ASKS_IF_RIGHT.search(request.lower())
    return Asked(want, kinds[0] if kinds else "", system, version, left_out, power, said or 0,
                 bool(said is not None and rough and rough.group("about")),
                 tuple(b.said for b in limits.values()))


def is_a_system(name: str) -> bool:
    """Whether `name` is an OS the model lifted out of the sentence ("windows"), no object's name."""
    text = (name or "").strip().lower()
    return any(re.fullmatch(rf"(?:{s.said})(?:\s*\d+(?:\.\d+)*)?", text) for s in _SYSTEMS if s.label != "ESXi")


def guest_of(request: str) -> Optional[Asked]:
    """The guest OS condition of a sentence already known to have one, whatever else is in it (a later page, a refined list)."""
    system, version, left_out, rest, named = _guest((request or "").lower())
    return Asked(LIST, "vm", system, version, left_out, _state(rest), limits=tuple(b.said for b in _bounds(rest)[0].values())) if named == 1 else None


def only_filler(text: str) -> bool:
    """Whether nothing is left of the text without the VMs, "how many" and the words that ask."""
    text = _HOW_MANY.sub(" ", _KIND_WORD[0][1].sub(" ", (text or "").lower()))
    return all(_FILL.fullmatch(t) for t in _TOKEN.findall(text))


def says_a_state(text: str) -> bool:
    return bool(_STATE_WORD.search((text or "").lower()))


def _state(text: str) -> str:
    """"on", "off", or "": the last part of the sentence that says one, and none from a part where it is turned down unread."""
    for part in reversed(_halves((text or "").lower())):
        if not _state_unread(part) and (_OFF.search(part) or _ON.search(part)):
            return "off" if _OFF.search(part) else "on"
    return ""


_WITHOUT_BOUND = re.compile(r"(?:(?P<what>cpu|vcpu|코어|메모리|memory|ram|디스크|disk)\s*)?조건\s*(?:은|을|는|도)?\s*(?:빼고|빼|없이|말고|풀고|풀어서|지우고|해제하고|무시하고|제외하고)")
_ALL_AGAIN = re.compile(r"\W*(?:다시\s*)?(?:전체|전부|모두)(?:\s*(?:목록|다))?\s*(?:를|을)?\s*(?:다시\s*)?(?:보여\s*(?:줘|주세요)|보기)?\W*")


def refined(before: str, request: str) -> str:
    """The sentence that refines a guest OS list ("꺼진 것만", "이름순으로") with that list's own condition in front of it."""
    ask = guest_of(before)
    if ask is None or guest_of(request) is not None:
        return request
    if _state(request):
        ask = ask._replace(power="")
    if _ALL_AGAIN.fullmatch(request.lower()):
        return f"{phrase(ask._replace(power='', limits=()))} 보여줘"
    dropped = _WITHOUT_BOUND.search(request.lower())
    kept = _bounds(" ".join(ask.limits).lower())[0]
    if dropped:                                            # "메모리 조건 빼고 이름순으로"
        what = (dropped.group("what") or "").strip()
        kept = {k: b for k, b in kept.items() if what and k[0] != _QUANTITY.get(what, what)}
        request = f"{request[:dropped.start()]} {request[dropped.end():]}"
    new, rest = _bounds(request.lower())
    if kept and new:
        # Its own bound instead of the list's on that side; one on another quantity, or on the other side, beside it -- unless no VM
        # could be both ("16GB 이하" under "32GB 이상").
        for (what, side), bound in new.items():
            other = kept.get((what, "high" if side == "low" else "low"))
            if other is not None and (bound.value > other.value if side == "low" else bound.value < other.value):
                kept.pop((what, "high" if side == "low" else "low"))
        kept, request = {**kept, **new}, rest
    ask = ask._replace(limits=tuple(b.said for b in kept.values()))
    return f"{phrase(ask)} 중 {request}"


def only_bounds(request: str) -> Tuple[str, ...]:
    """The bounds of a sentence that is nothing else: "메모리 32GB 이상인 것만", "CPU 8개 이상 빼고", "메모리 32GB 이상은 몇 대야?". Of the list on
    screen, so not one that asks for VMs anew ("메모리 32GB 이상인 VM 보여줘")."""
    text = (request or "").lower().strip()
    bounds, rest = _bounds(text)
    rest = re.sub(r"(?:가상\s*머신|(?<![a-z])vms?)\s*(?:들)?만", " ", rest)
    rest = _HOW_MANY.sub(" ", rest)
    if not bounds or not all(_FILL.fullmatch(t) for t in _TOKEN.findall(rest)):
        return ()
    return tuple(b.said for b in bounds.values())


def sentence(ask: Asked) -> str:
    """The count question whose number `ask` is about, for the next "총 N대 맞지?"."""
    return f"{phrase(ask) if ask.kind == 'vm' else KINDS[ask.kind][0]} 몇 {KINDS[ask.kind][1]}야?"


def phrase(ask: Asked) -> str:
    """"게스트 OS 가 Windows Server 2022 인 VM", "게스트 OS 가 ESXi 아니고 꺼져 있는 VM"."""
    state = {"on": "켜져 있는", "off": "꺼져 있는"}.get(ask.power, "")
    if ask.system is None:
        return f"{state} VM".strip()
    who = f"{ask.system.label} {ask.version}".strip()
    if ask.limits:
        return f"게스트 OS 가 {who} {'아니고' if ask.left_out else '이고'} {', '.join(ask.limits)}인 {state} VM".replace("  ", " ")
    if ask.left_out:
        return f"게스트 OS 가 {who} 아" + (f"니고 {state} VM" if state else "닌 VM")
    return f"게스트 OS 가 {who} 인 " + (f"{state} VM" if state else "VM")


# ---- the rows --------------------------------------------------------------------------------------------------------------
BY_SETTING = " (설정값)"
_NO_SYSTEM = re.compile(r"(?:other|기타)?\s*(?:\((?:32|64)[^)]*\))?", re.I)


def shape(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """name, guest_os, power_state. The OS VMware Tools reports, else the one the VM is set up with (what vCenter's own list
    shows for it), marked as such: a VM that is off or has no Tools is no "OS 모름" while its settings say Windows."""
    out = []
    for r in rows:
        memory = r.get("config.hardware.memoryMB")
        used = r.get("summary.storage.committed")
        told, setting = str(r.get("guest.guestFullName") or "").strip(), str(r.get("config.guestFullName") or "").strip()
        out.append({"name": r.get("name"), "guest_os": told or (setting + BY_SETTING if setting else ""),
                    "power_state": str(r.get("runtime.powerState") or ""), "cpu_count": r.get("config.hardware.numCPU"),
                    "memory_GiB": round(memory / 1024, 1) if isinstance(memory, (int, float)) else None,
                    "used_GB": round(used / 1024 ** 3, 1) if isinstance(used, (int, float)) else None})
    return out


SHOWN = ("name", "guest_os", "power_state")                # and the column the list is sorted by ("메모리 큰 순으로")


NUMBERS = ("cpu_count", "memory_GiB", "used_GB")


def columns(rows: List[Dict[str, Any]], sort: str = "") -> List[Dict[str, Any]]:
    """The rows with the columns of a guest OS list, and the one it is sorted by."""
    keep = SHOWN + tuple(c for c in (sort or "").split()[:1] if c not in SHOWN)
    return [{k: r.get(k) for k in keep if k in r} for r in rows]


def sort_key(sort: str) -> str:
    """"용량 큰 순으로" (capacity_size) is the space the VMs use, the only capacity these rows have. Not a bare
    "size": infer_sort_top writes that for a word it does not know ("중요도 높은 순으로")."""
    key, _, way = sort.partition(" ")
    return f"used_GB {way}".strip() if re.search(r"capacity|storage|용량|디스크|disk", key, re.I) \
        and not re.search(r"memory|메모리|ram", key, re.I) else sort


UNSORTED = "물은 순서로는 정렬하지 못했습니다(이름순)."

# ---- the order asked of a guest OS list ("메모리 큰 것 3개만", "이름 역순으로") ----
UNREAD_ORDER = "asked_order"                # a sort no row has: the list goes by name and says UNSORTED
_COLUMNS = (
    ("memory_GiB", re.compile(r"(?:메모리|memory|(?<![a-z])(?:mem|ram)(?![a-z])|램)(?:\s*(?:크기|용량|할당량|size))?")),
    ("cpu_count", re.compile(r"(?:(?<![a-z])v?cpus?(?![a-z])(?:\s*(?:코어|cores?))?|씨피유|코어)(?:\s*(?:개수|갯수|수|할당량|count))?")),
    ("used_GB", re.compile(r"(?:디스크|스토리지|저장\s*공간|(?<![a-z])(?:disk|storage)(?![a-z]))(?:\s*(?:사용량|사용\s*공간|용량|크기|usage|used|size|space|(?:을|를)?\s*(?:가장\s*|제일\s*)?많이\s*(?:쓰는|쓴|사용하는|사용한|차지하는|차지한)))?|사용\s*공간|용량|(?<![a-z])capacity")),
    ("name", re.compile(r"이름|가나다|알파벳|(?<![a-z])(?:name|alphabetical(?:ly)?)(?![a-z])")),
    ("guest_os", re.compile(r"(?:게스트\s*)?(?:(?<![a-z])os(?![a-z])|운영\s*체제)|(?<![a-z])guest\s*os(?![a-z])")),
    ("power_state", re.compile(r"전원(?:\s*상태)?|(?<![a-z])power(?:\s*state)?(?![a-z])")),
)
_UP = re.compile(r"작은|적은|낮은|오름\s*차순|하위|최소|(?<![a-z])(?:asc(?:ending)?|smallest|lowest|least|fewest|bottom)(?![a-z])")
_DOWN = re.compile(r"큰|많은|높은|내림\s*차순|상위|최대|(?<![a-z])(?:desc(?:ending)?|largest|biggest|highest|most|top)(?![a-z])")
_BACK = re.compile(r"역\s*순|거꾸로|반대로|(?<![a-z])(?:in\s+)?reversed?(?:\s+order)?(?![a-z])")
_IN_ORDER = re.compile(r"(?:순서|순)(?:대로|으로|로)?(?![가-힣])|정렬|부터(?![가-힣])|우선|가장|제일|(?<![a-z])(?:sort(?:ed)?|order(?:ed)?|rank(?:ed)?|by|first|newest|oldest|latest)(?![a-z])"
                       r"|최근|최신|오래\s*된|" + "|".join(p.pattern for p in (_UP, _DOWN, _BACK)))
_ORDER_FILL = re.compile(r"(?:해|하|한|할|해서|하여|된|되게|되도록|시켜|시켜서)(?:서|줘|줘요|주세요|봐|봐줘)?|(?:그|이)(?:중|중에|중에서|것|거|것들|목록|리스트)?|다시|먼저|부탁(?:해|해요|드려요|합니다)?"
                         r"|\d{1,3}|(?:개|대)(?:만|까지만?)?|명|만|only|vms?|가상|머신|and|to|from|again|results?|순|할당(?:된|받은|한)?|으로|로|대로|(?:위|앞|처음|맨\s*위)(?:에서|부터|에)?|까지|이름만|please")


_JUST_SORT = re.compile(r"\W*(?:다시\s*)?(?:정렬|sort)\s*(?:해|해서|해\s*줘|해\s*줘요|해\s*주세요|해서\s*보여\s*줘|it|again)?\W*"
                        r"|\W*(?:show\s+(?:me\s+)?)?(?:the\s+)?first\s+\d+(?:\s+(?:vms?|rows?))?\W*")      # by what the model put in `sort`, if by anything


def _left_over(text: str) -> List[str]:
    """The words of a refining sentence that are no order, power state, count or filler."""
    for words in (_ON, _OFF, _KIND_WORD[0][1], _UP, _DOWN, _BACK, _IN_ORDER, _PAGE_OF):
        text = words.sub(" ", text)
    text = re.sub(r"(?<![\w.])\d{1,3}(?![\w.])", " ", text)
    return [t for t in _TOKEN.findall(text) if not (_FILL.fullmatch(t) or _ORDER_FILL.fullmatch(t))]


# What tells a condition from an order not read ("메모리 경합 높은 순으로") in a sentence that says an order.
_NARROWS = (r"(?:것|거|건|vm|머신)\s*들?만|있는\s*(?:것|거|건|vm|가상)|이상|이하|초과|미만|넘는|빼고|제외|말고|아닌|않은|외에|필요\s*없|[%％]|\d\s*(?:cores?|코어)|(?<![a-z])or\s+(?:more|less|fewer|over)(?![a-z])|\d\s*(?:gb|gib|mb|tb|기가)(?![a-z])"
            r"|(?<![a-z])(?:at\s+(?:least|most)|(?:more|less|greater|fewer)\s+than|over|under|above|below)(?![a-z])")
UNREAD_REST = "물은 조건 가운데 읽지 못한 것이 있어 그것으로는 거르지 않았습니다."


def unread_condition(request: str, unsorted: bool) -> bool:
    """Whether the sentence a guest OS list answers has a condition the list was not cut by: "esx08 에 있는 것만 먼저 보여줘" gave every
    Windows VM as if they were that host's. What stands behind the last "중" may be the order, said by UNSORTED already."""
    if asked(request) is not None:                         # "윈도우 VM 몇 대야?", "작동 중인 리눅스 VM": every word of it was read
        return False
    text = _guest((request or "").lower())[3]
    if _state_unread(text):
        return True
    text = _bounds(text)[1]
    for words in (_ON, _OFF, _HOW_MANY):                   # before the split: "작동 중인"
        text = words.sub(" ", text)
    parts = re.split(r"(?<![가-힣])중(?:에서|에|인)?(?![가-힣])|가운데(?:에서)?", text)
    if unsorted and not re.search(_NARROWS, parts[-1]):
        parts = parts[:-1]
    for part in parts:
        for _column, words in _COLUMNS:
            part = words.sub(" ", part) if _IN_ORDER.search(part) else part
        if _left_over(_OS_WORD.sub(" ", part)):
            return True
    return False


_WHAT_IS_USED = re.compile(r"(?:(?<![a-z])v?cpu(?![a-z])|씨피유|메모리|(?<![a-z])(?:memory|ram)(?![a-z]))\s*(?:을|를|가|이)?\s*(?:가장\s*|제일\s*)?"
                           r"(?:많이\s*(?:쓰는|쓴|사용하는|사용한|사용중인|먹는|잡아먹는|소모하는)|(?:부하|로드|점유율|load)(?![가-힣]*\s*밸런))"
                           r"|(?<![가-힣])(?:가장\s*|제일\s*)?바쁜|(?<![a-z])busiest(?![a-z])")


def asks_what_is_used(request: str) -> bool:
    """"CPU 많이 쓰는 순으로", "메모리 부하 높은 순으로": what the VMs use now, which is Operations' to say, not the vCPUs they have."""
    return bool(_WHAT_IS_USED.search((request or "").lower()))


def order_asked(request: str) -> str:
    """The order a sentence under a guest OS list asks for: "memory_GiB desc", UNREAD_ORDER when it asks for one that is
    not a column of this list, "" when it asks for none ("꺼진 것만", "5개만"). Only a sentence that is a column and an
    order, nothing else, is sorted: "메모리 경합 높은 순" is no size of the memory (QA r2 on #1186)."""
    text = (request or "").lower()
    if not _IN_ORDER.search(text) or _JUST_SORT.fullmatch(text):
        return ""
    if _guest(text)[4] == 1:                               # "리눅스 것만 메모리 큰 순으로"
        text = _guest(text)[3]
    bounds, text = _bounds(_WITHOUT_BOUND.sub(" ", text))
    of = {what for what, _side in bounds}
    said = [(column, m) for column, words in _COLUMNS for m in [words.search(text)] if m]
    if len(said) == 1:
        column, rest = said[0][0], f"{text[:said[0][1].start()]} {text[said[0][1].end():]}"
    elif not said and len(of) == 1:                    # "메모리 32GB 이상인 것만 큰 순으로": the memory
        column, rest = _OF[of.pop()][2], text
    else:
        return UNREAD_ORDER
    up, down, back = (bool(p.search(rest)) for p in (_UP, _DOWN, _BACK))
    left = _left_over(rest)
    letters = column in ("name", "guest_os", "power_state")
    if left or up and down or back and (up or down or not letters):
        return UNREAD_ORDER
    return f"{column} {'desc' if (down or back if letters else not up) else 'asc'}"


def powered(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """The VMs in the power state the sentence asks for; all of them when it asks for none."""
    state = _state(request)
    return [r for r in rows if not state or r["power_state"].lower().replace("_", "") == "powered" + state]


def _system_of(row: Dict[str, Any]) -> str:
    return str(row.get("guest_os") or "").replace(BY_SETTING, "").strip().lower()


def _judge(row: Dict[str, Any], ask: Asked) -> Optional[bool]:
    """Whether the VM is of the system asked for; None when what vCenter has does not tell."""
    value = _system_of(row)
    if _NO_SYSTEM.fullmatch(value):
        return None
    if not re.search(ask.system.value, value):
        return False
    if not ask.version:
        return True
    return _of_version(re.sub(r"\([^)]*bit[^)]*\)", "", value), ask.version)


def _of_version(value: str, version: str) -> Optional[bool]:
    """Whether vCenter's name of the OS is of that version; None when it holds none ("Ubuntu Linux") or several ("CentOS
    4/5/6/7", and "Windows Server 2019 or later" for 2022)."""
    named = re.findall(r"(?<![\d.])\d+(?:\.\d+)*", value)
    if not named:
        return None
    same = [v for v in named if re.match(rf"{re.escape(version)}(?!\d)", v)]
    if re.search(r"\d\s*/\s*\d", value):
        asked_for, last = _parts(version), max(_parts(v) for v in named)
        return None if same or ("or later" in value and asked_for > last) else False
    if same:
        return True
    return None if "or later" in value and _parts(version) > max(_parts(v) for v in named) else False


def _parts(version: str) -> Tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


def refine(rows: List[Dict[str, Any]], request: str) -> List[Dict[str, Any]]:
    """The VMs of the guest OS (and the power state) the sentence asks for -- or, "빼고", those known to be of another OS. Never one
    that is not known. The power words are read here, not by power_filter: "windows vms turned off" counted those that are on too
    (Codex on #1186), and "안 켜진" is no "켜진"."""
    ask = guest_of(request)
    if ask is None:
        return rows
    return [r for r in powered(rows, request) if _judge(r, ask) is (not ask.left_out)]


class Tally(NamedTuple):
    ask: Asked
    total: int                                             # every VM
    unknown: int                                           # not judged, of those the power state leaves
    by_setting: int                                        # of the VMs kept
    seen: int = 0                                          # the VMs the power state leaves


def tally(rows: List[Dict[str, Any]], kept: List[Dict[str, Any]], request: str,
          within: Optional[Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]] = None) -> Optional[Tally]:
    """What the first line says beside the count. `rows`: every VM; `kept`: those of them in the list; `within`: the bounds
    ("메모리 32GB 이상") the list was cut by, for the VMs whose OS is not known as well."""
    ask = guest_of(request)
    if ask is None:
        return None
    total, rows = len(rows), powered(rows, request)
    rows = within(rows) if within else rows
    return Tally(ask, total, sum(1 for r in rows if _judge(r, ask) is None),
                 sum(1 for r in kept if str(r.get("guest_os") or "").endswith(BY_SETTING)), len(rows))


def _untold(t: Tally) -> str:
    """The line when the OS of not one VM is known: no "0대", which reads as none."""
    if not t.seen or t.unknown < t.seen:
        return ""
    what = f"{t.ask.system.label} 버전이나 게스트 OS 를" if t.ask.version else "게스트 OS 를"
    return f"{phrase(t.ask)} 이 몇 대인지 알 수 없습니다 — VM {t.seen}대 모두 {what} 읽지 못했습니다."


def _by_setting(t: Tally, matched: int) -> str:
    if not t.by_setting:
        return ""
    return f"({'모두' if t.by_setting == matched else f'{t.by_setting}대는'} VMware Tools 값이 없어 VM 설정 기준)"


def _unknown(t: Tally) -> str:
    """The VMs whose OS cannot be told are counted neither in nor out, and said."""
    what = f"{t.ask.system.label} 버전이나 게스트 OS 를" if t.ask.version else "게스트 OS 를"
    return f" {what} 알 수 없는 VM {t.unknown}대는 이 수에 넣지 않았습니다." if t.unknown else ""


def guest_line(t: Tally, matched: int, shown: int, offset: int = 0, terse: bool = False) -> str:
    """"게스트 OS 가 Windows 인 VM 은 146대 중 12대입니다. 그중 10대를 표시합니다." `terse`, for a small response cap: what the cells
    say themselves (설정값) is left out; the VMs that cannot be told never are."""
    who = phrase(t.ask)
    if _untold(t):
        return _untold(t)
    if offset:
        span = f"{offset + 1}~{offset + shown}번째" if shown > 1 else f"{offset + 1}번째"
        return f"{who} {matched}대의 {span}를 표시합니다."
    if not matched:
        return f"{who} 은 {t.total}대 중에 없습니다.{_unknown(t)}"
    cut = f" 그중 {shown}대를 표시합니다." if shown < matched else ""
    if terse:
        return f"{who} 은 {t.total}대 중 {matched}대입니다.{cut}" + (f" OS 를 알 수 없는 VM {t.unknown}대는 제외." if t.unknown else "")
    return f"{who} 은 {t.total}대 중 {matched}대입니다{_by_setting(t, matched)}.{cut}{_unknown(t)}"


def whole_line(ask: Asked, real: int, vm: str) -> str:
    """"네트워크 1개 맞지?" right after an answer about one VM: whose number it is cannot be told, so the vCenter's is said as that."""
    label, unit, _ = KINDS[ask.kind]
    return f"이 vCenter 전체의 {label}는 {real}{unit}입니다. {vm} 의 것은 \"{vm} 정보 전부 알려줘\" 로 볼 수 있습니다."


def confirm_line(ask: Asked, real: int, detail: str = "", t: Optional[Tally] = None, assumed: bool = False) -> str:
    """"네, VM 134대입니다." or "아니요, VM 은 188대입니다. 말씀하신 134대와 다릅니다.". `assumed`: the sentence did not say what is
    counted and the question before it was taken -- another product may have answered since, so a different number is no "아니요"."""
    label, unit, _ = KINDS[ask.kind]
    who = phrase(ask) if ask.kind == "vm" else label
    aside = ""
    if t is not None:
        if _untold(t):
            return _untold(t)
        detail, aside = _by_setting(t, real), _unknown(t)
    if ask.about and real != ask.said:
        return f"{who}{' 은' if ask.kind == 'vm' else '는'} {real}{unit}입니다{detail}.{aside}"
    if real == ask.said:
        return f"네, {who} {real}{unit}입니다{detail}.{aside}"
    if assumed:
        return (f"직전에 물으신 {who}{' 은' if ask.kind == 'vm' else '는'} {real}{unit}입니다{detail}. "
                f"다른 것의 수라면 무엇인지 함께 말해 주세요.{aside}")
    return (f"아니요, {who}{' 은' if ask.kind == 'vm' else '는'} {real}{unit}입니다{detail}. "
            f"말씀하신 {ask.said}{unit}와 다릅니다.{aside}")


def count_line(line: str, request: str) -> str:
    """The first line of a list under "호스트 몇 대야?": the number first ("호스트 23대가 있습니다. 그중 15대를 표시합니다."); "" when the
    sentence asks no count or the line is not a whole list's."""
    ask = asked(request)
    if ask is None or ask.want != COUNT or ask.kind in ("", "vm") or ask.power:
        return ""
    label, unit, _ = KINDS[ask.kind]
    whole = re.fullmatch(rf"(?:{label} )?(\d+){unit}를 표시합니다\.", line)
    cut = re.fullmatch(rf"전체 (\d+){unit} 중 (\d+){unit}를 표시합니다\.", line)
    if whole:
        return f"{label} {whole.group(1)}{unit}가 있습니다."
    return f"{label} {cut.group(1)}{unit}가 있습니다. 그중 {cut.group(2)}{unit}를 표시합니다." if cut else ""


def list_path(request: str) -> str:
    """The REST list that answers a bare count ("how many datastores do we have?"), whatever a search makes of its words."""
    ask = asked(request)
    return KINDS[ask.kind][2] if ask and ask.want == COUNT and ask.kind in ("host", "datastore", "network") else ""


UNREAD_GUEST = "게스트 OS 로 고른 목록이 아닙니다."
UNREAD_GUEST_COUNT = "게스트 OS 로 고른 수가 아닙니다."


def names_a_guest(request: str) -> bool:
    """Whether the sentence names a guest OS beside its VMs, read by asked() or not ("윈도우 VM 중 CPU 많은 순")."""
    text = (request or "").lower()
    return bool(_guest(text)[4]) and bool(_KIND_WORD[0][1].search(text))
