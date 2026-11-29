"""Short-lived, per-conversation memory of the object just discussed.

Isolation rule: nothing is stored unless the request carries a key
that differs per conversation. With no such key nothing is remembered
and nothing is recalled, because one shared slot would leak user A's
VM name into user B's "this VM". VC_TURN_MEMORY=global relaxes this
for single-tenant demos only, and server_info then says so outright.

직전에 다룬 객체를 대화 단위로 짧게 기억한다.

MCP 서버는 무상태로 설계돼 있고 그 원칙은 그대로 둔다. 여기서 다루는 것은
"이 VM", "그 장비", "this one" 처럼 이름 없이 가리키는 말 하나뿐이다.
원래 이 해석은 Agent 가 대화 기록을 보고 해야 하는 일이고, Instructions 에
규칙을 넣어두기도 했다. 실제 Playground 에서 두 턴을 이어 물었을 때 모델이
이름을 다시 물어보는 것이 확인돼, 서버가 마지막 수단으로 받쳐준다.

격리 원칙: 요청마다 달라지는 키가 있을 때만 기억한다. 그런 키가 없으면
기억하지 않는다. 전역 슬롯 하나를 두면 A 사용자의 VM 이름이 B 사용자의
"이 VM" 으로 새어 나가기 때문이다. 단일 사용자 데모용으로 굳이 필요하면
VC_TURN_MEMORY=global 로 켤 수 있고, 그때는 server_info 가 그 사실을
그대로 드러낸다.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("vcenter_mcp.turn_memory")

# 플랫폼이 붙여 보내는 대화 식별자 후보. 위에서부터 먼저 잡힌 것을 쓴다.
SESSION_HEADER_CANDIDATES = (
    "mcp-session-id",
    "x-conversation-id",
    "x-session-id",
    "x-chat-id",
    "x-request-session",
)

# 이름 대신 가리키는 말. name 에 이것만 들어오면 이름이 아니라 지시어로 본다.
# 좁게 유지한다. "list the VMs that are powered off" 의 the 까지 지시어로 보면
# 멀쩡한 목록 질의가 "어떤 VM 말씀이신가요" 로 되돌아온다.
_POINTERS = (
    # 한국어
    "이", "그", "저", "해당", "위", "방금", "아까", "앞서", "동일", "동일한",
    "같은", "말씀하신", "조회한", "확인한",
    # 영어
    "this", "that", "same", "above", "previous", "prior",
)
# 지시어 뒤에 붙는 사물 이름. "이 VM", "해당 호스트", "that datastore"
_THINGS = (
    "vm", "vms", "가상머신", "머신", "장비", "서버", "호스트",
    "host", "hosts", "esxi", "cluster", "클러스터", "datastore", "데이터스토어",
    "네트워크", "network", "object", "객체", "것", "거", "얘", "one",
)
# 판정에서 무시하는 군더더기.
_FILLERS = ("the", "a", "an", "of", "for", "s")

_WORD = re.compile(r"[0-9A-Za-z가-힣_.-]+")

# 문장에 이미 이름이 들어 있다는 신호. bvx-testvm01, vm-web-01,
# esxi-01.lab.local 처럼 생긴 토큰. 하나라도 있으면 직전 객체를 끌어오지
# 않는다. 사용자가 방금 다른 대상을 지목한 것일 수 있다.
_LOOKS_LIKE_A_NAME = re.compile(
    r"(?:[A-Za-z][A-Za-z0-9]*[-_][A-Za-z0-9-_]*\d"
    r"|[A-Za-z0-9-]+\.[A-Za-z][A-Za-z0-9-]*\.[A-Za-z]{2,}"
    # "esx08 하드웨어 정보": a short host name with no hyphen or dot. After
    # "bvx-mcp …" questions it was answered for bvx-mcp (2026-10-19).
    r"|(?<![A-Za-z0-9])esxi?\d+[a-z0-9]*(?![A-Za-z0-9]))", re.IGNORECASE)

# 전수 질의 신호. "전체 VM 디스크" 는 직전 한 대의 이야기가 아니다.
_FLEET_WORDS = ("전체", "모든", "모두", "전부", "각각", "all", "every", "each",
                "fleet", "across")


def _tokens(text: str) -> list:
    """Lowercased word tokens of a string. None is treated as empty."""
    return [t.lower() for t in _WORD.findall(text or "")]


# 한국어는 조사가 붙어 한 덩어리로 온다. "vm들이", "호스트를" 은 사물 이름과
# 같은 말인데 토큰으로는 달라 보인다. 이것을 떼어내지 않으면 판정이 통째로
# 어긋난다. 실환경에서 "...VM 5개와 그 VM들이 쓰는 데이터스토어" 가
# no_previous_object 로 떨어진 원인이 이것이었다.
_THINGS_BY_LENGTH = tuple(sorted(_THINGS, key=len, reverse=True))
_ONLY_HANGUL = re.compile(r"^[가-힣]+$")
# 붙어서 오는 지시어: "이vm의". 띄어 써 준 뒤 아래 규칙을 똑같이 태운다.
_GLUED_POINTER = re.compile(
    r"(이|그|저|해당|동일한|같은)(vm|vms|가상머신|머신|장비|서버|호스트|"
    r"클러스터|데이터스토어|네트워크)", re.IGNORECASE)


def _stem(token: str) -> str:
    """Strip a Korean particle so a token matches its bare thing-word.

    조사를 떼어 사물 이름으로 되돌린다. 아니면 그대로.

    Args:
        token: One lowercased token, e.g. 'vm들이'.

    Returns:
        The thing-word when the token is one carrying a Hangul tail,
        otherwise the token unchanged.
    """
    for thing in _THINGS_BY_LENGTH:
        if token != thing and token.startswith(thing):
            rest = token[len(thing):]
            if _ONLY_HANGUL.match(rest):
                return thing
    return token


def _pointer_tokens(text: str) -> list:
    """Tokenise for pointer detection: unglue, stem, then drop fillers.

    Args:
        text: The user's sentence.

    Returns:
        Stemmed tokens with fillers removed, ready for pointer matching.
    """
    spaced = _GLUED_POINTER.sub(r"\1 \2", text or "")
    return [_stem(t) for t in _tokens(spaced) if t not in _FILLERS]


def is_pointer(text: str) -> bool:
    """Is this string a pointer such as "this VM" rather than a name?

    이 문자열이 이름이 아니라 '이 VM' 류의 지시어인가.

    이름을 지시어로 잘못 보면 진짜 조회가 깨지므로 판정은 좁게 한다.
    토큰이 넷 이하이고, 지시어가 하나 이상 있고, 나머지가 전부 사물 이름이나
    군더더기일 때만 참이다. bvx-testvm01, esxi-01.lab.local 처럼 이름다운
    토큰이 하나라도 섞이면 거짓이다.

    Args:
        text: The value that arrived in the name argument.

    Returns:
        True only for a short phrase, four tokens or fewer, built
        entirely of pointers, thing-words and fillers. Judged narrowly:
        a real name read as a pointer breaks a genuine lookup.
    """
    tokens = _tokens(text)
    if not tokens or len(tokens) > 4:
        return False
    if not any(t in _POINTERS for t in tokens):
        return False
    return all(t in _POINTERS or t in _THINGS or t in _FILLERS for t in tokens)


def points_back(request: str) -> bool:
    """Does the sentence point at the previous object without naming it?

    문장이 이름 없이 직전 객체를 가리키고 있는가.

    '이 VM 디스크 목록', '그 호스트 버전' 처럼 지시어 바로 뒤에 사물 이름이
    올 때만 참. 'list the VMs' 같은 일반 질의는 걸리지 않는다.

    Args:
        request: The user's sentence.

    Returns:
        True when a pointer is immediately followed by a thing-word
        near the start of the sentence. A one-character 이/그 straight
        after a thing-word is a particle, not a pointer, and a pointer
        late in a long sentence refers back within that same sentence
        rather than to the previous turn.
    """
    tokens = _pointer_tokens(request)
    for index, token in enumerate(tokens[:-1]):
        if token not in _POINTERS or tokens[index + 1] not in _THINGS:
            continue
        # "VM 이 올라간 호스트" 의 '이' 는 지시어가 아니라 앞 낱말에 붙은
        # 조사다. 사물 이름 바로 뒤에 온 한 글자짜리는 지시어로 보지 않는다.
        if index > 0 and token in ("이", "그") and tokens[index - 1] in _THINGS:
            continue
        # 문장 안에서 앞말을 받는 경우와 구분한다. "메모리 큰 VM 5개와 그
        # 호스트" 의 '그 호스트' 는 직전 턴이 아니라 같은 문장의 VM 을 가리킨다.
        # 이전 턴을 가리키는 말은 문장 첫머리에 온다.
        if index <= 2 or len(tokens) <= 6:
            return True
        return False
    return False


_COMPARE_WORDS = ("비교", "나란히", "차이", "vs", "versus", "compare", "둘 중",
                  "둘중", "어느 쪽", "어느쪽", "뭐가 더", "무엇이 더")


def names_to_compare(text: str) -> List[str]:
    """The object names in a "compare A and B" sentence, in order.

    Args:
        text: The user's sentence.

    Returns:
        Two or more distinct name-shaped tokens when the sentence also
        asks for a comparison; [] otherwise. Korean particles glued to a
        name (bvx-testvm01과, ks-llmtest3win을) are stripped.
    """
    lowered = (text or "").lower()
    if not any(w in lowered for w in _COMPARE_WORDS):
        return []
    # In a Korean sentence a hyphenated ASCII token is a name even without
    # a digit: "bvx-mcp과 ks-dsm를 나란히 비교해줘" named two VMs and got
    # "확인되지 않습니다" because both lacked a digit (2026-10-16). Same
    # rule as name_in_sentence.
    korean = bool(re.search(r"[가-힣]", text or ""))
    found: List[str] = []
    for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9_.-]*", text or ""):
        bare = token.rstrip(".")
        if (bare.lower() in _NOT_A_NAME or bare in found or _POLICY_TOKEN.match(bare)
                or _is_a_version(bare, text)):
            continue
        if _LOOKS_LIKE_A_NAME.match(bare) or (korean and _NAME_TOKEN.match(bare)):
            found.append(bare)
    return found if len(found) >= 2 else []


# 이름처럼 생긴 토큰 하나. _LOOKS_LIKE_A_NAME 보다 느슨하다 -- "bvx-dev" 처럼
# 숫자 없는 하이픈 이름도 받는다. 한국어 문장 속의 ASCII 하이픈 토큰은
# 거의 언제나 객체 이름이다. 제품·버전 표기만 뺀다.
# A name carries a separator (bvx-dev, vm_web_01, esx09.rainbow.lab) -- or is
# a host's short name, "esx09" for esx09.rainbow.lab, the way people type
# it (2026-10-16: "'esx09' 라는 이름의 호스트를 찾을 수 없습니다").
# A name may also start with digits -- the lab's Holodeck VMs are "261018-esx09-vcf911-esx-04a", and
# "261018-… VM의 토폴로지" drew the whole vSphere chart because no name was seen (demo chat, 2026-10-29).
# Two letters in a row keep dates (2026-10-28), versions (9.1.1-25714478) and IPs out.
_NAME_TOKEN = re.compile(r"^(?:[A-Za-z][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)+|esxi?\d+[a-z0-9]*"
                         r"|(?=.*[A-Za-z]{2})[0-9][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)+)$",
                         re.IGNORECASE)
# A storage policy token ("RAID1-FTT2", "RAID-6", "FTT=2") is shaped like a VM
# name and sent "RAID1-FTT2 vs RAID6-FTT2 장애 영향도" to the VM comparison, which
# answered "이 이름의 VM이 없습니다" (sweep QA F1, 2026-11-02).
_POLICY_TOKEN = re.compile(r"^(?:raid|ftt)", re.IGNORECASE)
# A product version ("v25.3.1", "v25.3.1-rc1") is shaped like a dotted name and sent
# "GPU Operator 를 v25.3.1 버전으로 올리기" to the host route, which answered
# "'v25.3.1' 이라는 이름의 호스트가 없습니다" (#764 K-12). It is a version only where the
# sentence talks about versions: "v1.2.3 상태 알려줘" or "v9.1-test 정보 알려줘" name a VM, and the
# inventory is the only thing that could tell the two apart without the words around it
# (#819 QA Q819-1). The suffix is a release tag (-rc1, -beta2, -1), not a word: "-test", "-web" are a name's.
_VERSION_TOKEN = re.compile(r"^v\d+(?:\.\d+)+(?:-(?:rc|alpha|beta|b)?\d+)?$", re.IGNORECASE)
_VERSION_SAID = re.compile(r"버전|version|릴리[스즈]|release|업그레이드|upgrade|올리|올려|패치|patch|업데이트|update", re.IGNORECASE)


def _is_a_version(token: str, text: str) -> bool:
    return bool(_VERSION_TOKEN.match(token) and _VERSION_SAID.search(text or ""))


_NOT_A_NAME = {"read-only", "vmware-tools", "vsphere-client", "vcf-ops", "vcf-automation",
               "vcenter-server", "vcenter-mcp", "x86-64", "utf-8", "vm-hardware",
               "power-off", "power-on", "powered-off", "powered-on", "up-to-date",
               "out-of-date", "non-root", "self-signed", "re-run", "pre-check",
               "nvidia-smi", "open-vm-tools", "port-channel", "top-of-rack", "pass-through"}


# The VM chips under a datastore space answer, sent back as they are (#524, #557): "<vm> VM 상세 사양 보여줘", "<vm> VM
# 토폴로지 보여줘". A plain VM name -- web01, app01, Win2022 -- has no separator, so it is no name token and the chip was
# dropped rather than offered and failed. In exactly that sentence the word before "VM" is the VM. A digit is required:
# "Windows VM 상세 사양 보여줘" names an OS, not a VM.
_VM_CHIP = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_]*\d[A-Za-z0-9_]*)\s+VM\s+(?:상세\s*사양|토폴로지)\s*보여\s*줘\s*$")


def name_in_sentence(text: str) -> str:
    """The one object name the sentence carries, or "".

    "bvx-dev 정보 전부 알려줘" names its target in the sentence. When the
    model does not lift it into `name`, the search sees only "정보 알려줘"
    and lands on whatever list op ties first (2026-10-02: the cluster list,
    under a headline the model then made up). Lifting the name here lets the
    name route answer it.

    Args:
        text: The user's sentence.

    Returns:
        The first token that looks like a hostname, VM name or FQDN
        (bvx-dev, vm_web_01, esx09.rainbow.lab), unless two or more such
        tokens appear (a comparison) or none does.
    """
    chip = _VM_CHIP.match(text or "")
    if chip and chip.group(1).lower() not in _NOT_A_NAME:
        return chip.group(1)
    korean = bool(re.search(r"[가-힣]", text or ""))
    found: List[str] = []
    for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9_.-]*", text or ""):
        bare = token.rstrip(".")
        if (bare.lower() in _NOT_A_NAME or not _NAME_TOKEN.match(bare) or _POLICY_TOKEN.match(bare)
                or _is_a_version(bare, text)):
            continue
        # In an English sentence a hyphenated word is usually a word
        # ("power-off"); a name there carries a digit or a dot. In a Korean
        # sentence an ASCII hyphenated token is a name ("bvx-dev").
        if not korean and not re.search(r"[0-9.]", bare):
            continue
        if bare not in found:
            found.append(bare)
    return found[0] if len(found) == 1 else ""


def mentions_a_name(text: str) -> bool:
    """Does the sentence already name a target explicitly?

    문장이 이미 어떤 대상을 이름으로 지목하고 있는가.

    Args:
        text: The user's sentence.

    Returns:
        True when a token looks like an object name (vm-web-01,
        esxi-01.lab.local), which means the previously remembered
        object must not be pulled in.
    """
    return bool(_LOOKS_LIKE_A_NAME.search(text or ""))


# 컬렉션 자기 이름. 문장이 컬렉션을 직접 부르면 그건 후속 질문이 아니라
# 목록 질문이다. "전원이 꺼진 VM 목록" 은 전원이라는 하위 항목 단어를 갖고
# 있지만 VM 한 대의 이야기가 아니다.
_COLLECTION_WORDS = {
    "vm": ("vm", "vms", "machine", "machines", "virtual", "가상머신", "가상"),
    "host": ("host", "hosts", "esxi", "호스트"),
    "datastore": ("datastore", "datastores", "데이터스토어"),
    "cluster": ("cluster", "clusters", "클러스터"),
    "network": ("network", "networks", "네트워크"),
    "folder": ("folder", "folders", "폴더"),
    "resource-pool": ("pool", "pools", "리소스풀"),
}


# 문장이 어느 컬렉션을 부르는지 볼 때 훑는 순서. 좁은 것부터 본다.
COLLECTION_LEAVES = ("vm", "host", "cluster", "datastore", "network",
                     "folder", "resource-pool")


def names_the_collection(text: str, leaf: str) -> bool:
    """Does the sentence name the collection itself?

    문장이 컬렉션 자체를 부르고 있는가.

    Args:
        text: The user's sentence.
        leaf: Collection key such as 'vm' or 'host'. An unknown key
            falls back to the key itself and its plural.

    Returns:
        True when a word for that collection appears. ASCII words match
        on word boundaries, so 'VM만' counts and 'VMware' does not;
        Hangul words match once separators are stripped.
    """
    words = _COLLECTION_WORDS.get(leaf, (leaf, leaf + "s"))
    lowered = (text or "").lower()
    for word in words:
        if word.isascii():
            # "VM만", "VM의" 처럼 조사가 붙어도 잡되 "VMware" 는 잡지 않는다.
            if re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", lowered):
                return True
        elif word in re.sub(r"[^0-9a-z가-힣]+", "", lowered):
            return True
    return False


def names_any_collection(text: str) -> bool:
    """Does the sentence name any collection at all?

    "호스트별 BIOS 버전" after "bvx-mcp …" is about hosts, not the VM the
    last turn remembered, even though BIOS is a VM sub-resource word too
    (2026-10-19).
    """
    return any(names_the_collection(text, leaf) for leaf in _COLLECTION_WORDS)


# 앞 턴이 내놓은 목록을 다듬는 말. "정렬해서 20개만", "큰 것부터".
# 이 문장들에는 무엇에 대한 이야기인지가 안 들어 있다.
_REFINING = (
    "정렬", "순으로", "순서", "상위", "하위", "큰 것", "작은 것", "많은 것",
    "적은 것", "우선", "먼저", "개만", "개 만", "개까지", "위에서", "다시",
    "sort", "order", "top", "first", "largest", "biggest", "smallest",
)


# "Show me the rest." No subject in the sentence; the list is on screen.
_PAGING = ("나머지", "다음 ", "그다음", "그 다음", "더 보여", "더 알려",
           "the rest", "remaining", "next ", "more rows", "continue")
# "계속"/"이어서" count only when they ARE the sentence: "BGP 세션이 계속 flap 해" and "경고가 계속 떠"
# describe a symptom, and reading them as "continue the last answer" served another question's KB
# page (#392, 159 2026-11-09). A bare "계속", "계속 보여줘", "이어서 15개" still continues.
_BARE_CONTINUE = re.compile(
    r"^\s*(?:(?:네|예|응|그럼|그래서|자|좋아)[,\s]*)?"                      # "네 계속", "그럼 계속" (A's review of #400)
    r"(?:계속|이어서)(?:\s*(?:이어서|계속))?"                                # "계속 이어서 보여줘"
    r"(?:\s*(?:해서|해|서))?(?:\s*(?:좀|더))?"
    r"(?:\s*\d+\s*(?:개|건|대|줄|행|페이지|쪽))?"
    r"(?:\s*(?:(?:보여|알려|말해|설명해|읽어)\s*(?:줘|주세요|줄래|볼래)?"
    r"|해\s*(?:줘|주세요|봐|주실래요)|진행(?:\s*해\s*(?:줘|주세요))?|부탁(?:해|해요|드려요|합니다)?))?"   # "계속해줘", "계속 진행해줘", "계속 부탁해"
    r"\s*[.!?~]*\s*$")
# A bare "다음" · "더" · "next" · "more" (#764 K-53): the gateway's _PAGING reads them as "go on" and sends them to the product
# that answered last, which said no_match. Only as the whole sentence -- "것/거/꺼", a particle ("다음은?", "다음요", "더요",
# "다음으로"), a count and a polite ending may follow (review R805-6). This pattern never matches inside a longer sentence
# ("다음으로 큰 데이터스토어", "next hop 이 뭐야"); what such a sentence is read as is left to the older word lists beside it,
# unchanged here (vCenter's _PAGING still takes "다음 …" after a list, as on main -- review R805-2).
_BARE_NEXT = re.compile(
    r"^\s*(?:(?:네|예|응|그럼|그래서|자|좋아)[,\s]*)?"
    r"(?:다음|더|next|more)(?:\s*(?:것|거|꺼|페이지|쪽|page))?(?:은|는|도|요|으로)?(?:\s*\d+\s*(?:개|건|대|줄|행|페이지|쪽))?"
    r"(?:\s*(?:(?:보여|알려)\s*(?:줘|주세요|줄래|볼래)?|줘|주세요|부탁(?:해|해요|드려요|합니다)?|please))?"
    r"\s*[.!?~]*\s*$", re.I)
# "다음 주 패치 일정", "다음 달에 만료되는 인증서", "그다음 분기 용량" (#764 K-62): here "다음" names a time, not the next page,
# yet _PAGING's "다음 " took them for "show rows 21~40" after a list. Three wider rules (PR #810) broke real continuations
# ("다음 화면", "다음 단계", "다음 알람"), so only these four calendar words count, and only as a whole word: a space, end of
# sentence or one particle must follow. "주의" is left out on purpose -- "다음 주의 사항" / "다음 주의 깊게 볼 것" read as
# "caution", and main pages them. "다음 주소" · "다음 주요" · "다음 달라진" · "다음 분기점" are not whole words and still page.
# The span is blanked rather than the sentence refused, so "다음 20개, 다음 주 일정은 나중에" still pages on its other "다음 ".
_CALENDAR_NEXT = re.compile(
    r"(?:그\s*)?다음\s*(?:(?:주말|달|분기)(?:에는|까지|부터|에|의|은|는|도)?|주(?:에는|까지|부터|에|은|는|도)?)"
    r"(?=[\s.,!?~]|$)")
# What may be left of a sentence once the calendar span is blanked and it is still main's paging request (review R817-1):
# "다음 주", "다음 주?", "다음 주 세요", "다음 주 줘", "다음 주 10개", "다음 달은?" carry no subject of their own, so they
# are as likely a mistyped "다음 줘" / "다음 주세요" as a date, and a bare date is no question either. Only a content word
# ("패치 일정", "인증서 만료", "호스트") makes the sentence a new question. Closed on purpose: an unknown word is content.
_TAIL_WORDS = frozenset((
    "세요", "세여", "세", "요", "여", "줘", "줘요", "주세요", "주라", "보여줘", "보여주세요", "알려줘", "알려주세요", "줄래",
    "줄래요", "부탁", "부탁해", "부탁해요", "부탁드려요", "거", "거요", "것", "것도", "꺼", "좀", "더", "네", "예", "응",
    "의", "에", "은", "는", "도", "까지", "부터", "에는", "please"))
_TAIL_TOKEN = re.compile(r"[ㄱ-ㅎㅏ-ㅣ]+|\d+\s*(?:개|건|대|줄|행|페이지|쪽)?")
# The ask endings the list above has no room for (#764 K-72, R817b-2): "다음 주 보여 줘"·"다음 주 보여줘요"·"다음 주 해줘"·
# "다음 주 주실래요"·"다음 주 부탁합니다" are the same mistyped "다음 줘" as the listed ones, but a token outside a closed list
# reads as a content word and the sentence stopped paging. A token is an ending only when it is made of a request stem and
# 줘/주세요 … or of 부탁…: "알려진"·"해결"·"주문"·"주소"·"보여지는" start with the same syllables and are not.
_ASK_ENDING = re.compile(
    r"(?:(?:보여|알려|말해|설명해|읽어|해)?(?:줘|주세요|주세여|주시겠어요|주시겠습니까|주십시오|주실래요?|주라|줄래요?|줄까요?"
    r"|봐|드려|달라)요?|(?:보여|알려|말해|설명해|읽어)|부탁(?:해|드려|합니다|드립니다|할게|이야)요?)")


def _only_a_tail(rest: str) -> bool:
    """Is nothing but punctuation, particles, counts and ask/polite endings left?"""
    return all(not tok or tok in _TAIL_WORDS or _TAIL_TOKEN.fullmatch(tok) or _ASK_ENDING.fullmatch(tok)
               for tok in re.split(r"[\s.,!?~…]+", rest))


def coming_date(request: str) -> str:
    """The calendar word of a question about a time ahead -- "다음 주 패치 일정" -> "다음 주" -- else "".

    This is the sentence `asks_for_rest` stopped reading as "show rows 21~40" (#764 K-62), so it is answered as a new
    question; the server reads what is there now and has no schedule ahead (K-71), and the answer should say so.

    Args:
        request: The user's sentence.

    Returns:
        The calendar words as written (spaces kept to one), or "" when there is none or the sentence still pages.
    """
    text = request or ""
    found = _CALENDAR_NEXT.search(text.lower())
    if not found or asks_for_rest(text):
        return ""
    word = re.search(r"주말|달|분기|주", found.group(0))
    return f"다음 {word.group(0)}" if word else ""


def asks_for_rest(request: str) -> bool:
    """Is this "show me the rest of that list"?

    Args:
        request: The user's sentence.

    Returns:
        True when it asks to continue a list without naming a new subject.
    """
    lowered = (request or "").lower()
    blanked = _CALENDAR_NEXT.sub(" ", lowered)
    if blanked != lowered and not _only_a_tail(blanked):
        lowered = blanked
    if any(word in lowered for word in _PAGING):
        return True
    return bool(_BARE_CONTINUE.match(request or "") or _BARE_NEXT.match(request or ""))


def refines_a_list(request: str, sort: str = "", top: int = 0) -> bool:
    """Is this sentence refining the list the previous turn returned?

    앞 턴의 목록을 다듬는 문장인가.

    "사용 공간이 큰 것부터 정렬해서 20개만" 에는 무엇의 목록인지가 없다.
    실환경에서 이 문장이 앞 턴의 SDK 조회를 잃고 평범한 VM 목록으로 떨어졌고,
    정렬할 열이 없는 채로 스무 줄이 잘려 나갔다.

    Args:
        request: The user's sentence.
        sort: The sort spec that arrived with the call.
        top: The row limit that arrived with the call.

    Returns:
        True when the sentence carries a refining word, or when it
        carries none but both sort and top were given -- the shape of
        a follow-up that only adjusts a list already on screen.
    """
    lowered = (request or "").lower()
    if not any(word in lowered for word in _REFINING):
        # sort+top alone count only for a subject-less sentence. "CPU 8개
        # 이상인 VM 중 메모리가 가장 큰 3개" names its subject; taking it
        # for a refinement of the previous sweep answered from the wrong
        # table.
        glued = re.sub(r"\s+", "", lowered)
        names_subject = any(w in glued for w in (
            "vm", "가상머신", "호스트", "host", "데이터스토어", "datastore",
            "클러스터", "cluster", "네트워크", "network", "스냅샷", "tools"))
        return bool(sort) and bool(top) and not names_subject
    return True


def asks_about_everything(text: str) -> bool:
    """Does the sentence read as a fleet-wide question?

    전수 질의처럼 읽히는가.

    Args:
        text: The user's sentence.

    Returns:
        True when a fleet word (전체, 모든, all, every...) appears,
        meaning the question is not about the single object just
        discussed.
    """
    lowered = (text or "").lower()
    return any(word in lowered for word in _FLEET_WORDS)


@dataclass
class Remembered:
    """One object from the previous turn, with this conversation's counters.

    직전 턴에서 실제로 해석에 성공한 객체 하나.

    Attributes:
        name: The object's name as vCenter reports it.
        collection: The API path it was found under.
        identifier: Its managed object id, when one was resolved.
        at: Unix time of the last write. Drives TTL expiry.
        said: Tags of notes already sent in this conversation.
        sent_chars: Characters returned across this conversation.
        turns: How many turns have been accounted for.
        last_fleet: Key of the most recent fleet query answered.
    """
    name: str
    collection: str          # 어느 컬렉션에서 찾았는지 (/api/vcenter/vm 등)
    identifier: str = ""
    # 직전에 답한 목록의 오퍼레이션. 주어 없는 조건 질문("여유 공간이 80%
    # 미만인 게 있어?")을 같은 컬렉션에 다시 물어보기 위한 것이다. 잘린
    # 목록만 기억하는 rest_page 와 달리, 통째로 답한 목록도 기억한다.
    last_list: str = ""
    at: float = 0.0
    # 이 대화에서 이미 한 번 내보낸 안내 문구들. 매 턴 다시 실어 보내면
    # 대화 기록만 불린다.
    said: set = field(default_factory=set)
    # 이 대화에서 지금까지 내보낸 응답의 누적 크기와 턴 수.
    sent_chars: int = 0
    turns: int = 0
    # 직전에 답한 KB 문서. "더 자세히" 가 이어졌을 때 그 문서를 이어 읽는다.
    last_kb: str = ""
    # True when the most recent answer came from a document. "나머지 보여줘"
    # at the end of an article should say the document ended, not that
    # there is no list to continue.
    last_was_kb: bool = False
    # Where the document answer stopped (kb_id, section index, offset), so
    # "나머지 보여줘" reads on from there. {} when it was delivered whole.
    kb_page: dict = field(default_factory=dict)
    # 직전에 답한 전수 조회의 이름. 목록을 내놓은 다음 턴에 "정렬해서 20개만"
    # 같은 문장이 오면, 그 문장만으로는 어떤 조회였는지 알 수 없다.
    last_fleet: str = ""
    # How many rows of that fleet query the previous answer already showed,
    # so "나머지 보여줘" can start where the last page stopped.
    fleet_shown: int = 0
    # The sentence that produced the list, so the next page applies the same
    # refine ("Tools 가 안 도는") instead of re-reading "나머지 보여줘".
    fleet_request: str = ""
    # The sort, select and top the list was produced with, so the next
    # page is the same table continued, not a different one.
    fleet_args: dict = field(default_factory=dict)
    # The REST list the previous answer cut, with everything needed to run
    # it again from the row it stopped at: op_id, query, select, sort, top,
    # limit, request, shown. Empty when the last list was delivered whole.
    rest_page: dict = field(default_factory=dict)
    # A live answer that cannot be paged (vCenter alarms, consolidation):
    # what to say to "나머지 보여줘" after it -- "narrow it down" for a cut
    # alarm table -- instead of continuing the document two questions back
    # (QA3 on #27). "" otherwise.
    no_more_hint: str = ""

    @property
    def leaf(self) -> str:
        """Last path segment of the collection, e.g. 'vm' for /api/vcenter/vm."""
        return self.collection.rstrip("/").rsplit("/", 1)[-1]


class TurnMemory:
    """One remembered object per conversation key, expiring after the TTL.

    대화 키 하나당 마지막 객체 하나. TTL 이 지나면 사라진다.

    Isolation rule: a slot exists only under a key taken from a
    per-request header. When the request carries no such key, nothing
    is stored and nothing is recalled -- one shared slot would hand
    user A's VM name to user B as "this VM". Mode 'global' breaks that
    deliberately and is for single-tenant demos only; 'off' disables
    the memory entirely.
    """

    def __init__(self, mode: str = "session", ttl: float = 600.0,
                 header: str = "") -> None:
        """Set up the empty slot table.

        Args:
            mode: 'session' to key on a per-request header, 'global' for one
                shared slot (single-tenant demos only), 'off' to disable.
            ttl: Seconds a slot survives without being written.
            header: Header name to try before SESSION_HEADER_CANDIDATES.
        """
        self.mode = (mode or "session").strip().lower()
        self.ttl = float(ttl)
        self.header = (header or "").strip().lower()
        self._slots: Dict[str, Remembered] = {}
        self._lock = threading.Lock()
        self._key_source: str = "unknown"
        self._logged_headers = False

    # ---- 키 -----------------------------------------------------------------
    def _headers(self) -> Dict[str, str]:
        """The HTTP headers of the current request, or an empty dict.

        이번 요청의 HTTP 헤더. 못 얻으면 빈 dict.

        FastMCP 의 get_http_headers() 는 기본값에서 일부 헤더를 걸러낸다.
        Mcp-Session-Id 가 그 목록에 들어 있는 버전이 있어, 헤더가 분명히
        왔는데도 여기서는 안 보이는 일이 생긴다. 그래서 세 갈래로 시도하고,
        무엇이 실제로 도착했는지 한 번 로그에 남긴다.

        Returns:
            Lowercased header names merged across the sources tried, the
            earliest source winning. Empty when there is no HTTP request
            context, which is what leaves the memory inactive.
        """
        attempts = []

        try:
            from fastmcp.server.dependencies import get_http_headers
        except Exception:                       # noqa: BLE001
            get_http_headers = None             # type: ignore
        if get_http_headers is not None:
            for kwargs in ({"include_all": True}, {}):
                try:
                    raw = get_http_headers(**kwargs)
                except TypeError:
                    continue
                except Exception:               # noqa: BLE001
                    break
                if raw:
                    attempts.append(("get_http_headers"
                                     + (" include_all" if kwargs else ""),
                                     {k.lower(): v for k, v in raw.items()}))
                    break

        # 걸러진 헤더까지 보려면 요청 객체를 직접 본다.
        try:
            from fastmcp.server.dependencies import get_http_request
            request = get_http_request()
            raw = dict(request.headers) if request is not None else {}
            if raw:
                attempts.append(("get_http_request",
                                 {k.lower(): v for k, v in raw.items()}))
        except Exception:                       # noqa: BLE001
            pass

        merged: Dict[str, str] = {}
        for _source, headers in attempts:
            for key, value in headers.items():
                merged.setdefault(key, value)

        if merged and not self._logged_headers:
            self._logged_headers = True
            for source, headers in attempts:
                log.info("turn memory: %s -> %s", source,
                         ", ".join(sorted(headers)))
        return merged

    def session_key(self) -> Optional[str]:
        """The key identifying this request's conversation, or None.

        이번 요청이 속한 대화를 식별하는 값. 없으면 None.

        Returns:
            '<header>:<value>' for the first candidate header present, or
            'global' in global mode. None when the mode is 'off' or no
            per-conversation header arrived -- and None means store
            nothing, since a shared slot would leak one user's object to
            another. Records why in _key_source for status().
        """
        if self.mode == "off":
            return None
        if self.mode == "global":
            # One conversation for the whole server, whatever headers came.
            # Falling back to global only when NO header arrived left PAIS
            # keyed on mcp-session-id -- which it renews every turn -- and
            # the log read "turn memory global, key mcp-session-id" while
            # "나머지 보여줘" found nothing to continue.
            self._key_source = "global (shared - single-tenant only)"
            return "global"
        headers = self._headers()
        names = ((self.header,) if self.header else ()) + SESSION_HEADER_CANDIDATES
        for candidate in names:
            value = headers.get(candidate)
            if value:
                self._key_source = candidate
                return f"{candidate}:{value}"
        self._key_source = ("none (no per-conversation header; seen: "
                            + ", ".join(sorted(headers)[:8]) + ")"
                            if headers else "none (no HTTP request context)")
        return None

    def status(self) -> Dict[str, object]:
        """Whether the memory is actually working for this request.

        지금 이 요청 기준으로 기억이 동작하는지. 진단용이라 실제로 찾아본다.

        Returns:
            mode, ttl_seconds, active (a conversation key was found),
            key_source (which header, or why there is none) and
            remembered_conversations.
        """
        key = self.session_key()
        return {"mode": self.mode, "ttl_seconds": self.ttl,
                "active": key is not None,
                "key_source": self._key_source,
                "remembered_conversations": len(self._slots)}

    # ---- 읽기/쓰기 ----------------------------------------------------------
    def _expire(self, now: float) -> None:
        """Drop the slots untouched for longer than the TTL.

        Args:
            now: Current Unix time, compared against each slot's 'at'.
                The caller holds the lock.
        """
        stale = [k for k, v in self._slots.items() if now - v.at > self.ttl]
        for key in stale:
            self._slots.pop(key, None)

    def remember(self, name: str, collection: str, identifier: str = "") -> None:
        """Store the object this turn resolved, replacing any earlier one.

        Does nothing without a name, in 'off' mode, or when the request has
        no per-conversation key: storing under a shared slot would leak the
        name into another user's conversation.

        Args:
            name: The resolved object name.
            collection: The API path it was found under.
            identifier: Its managed object id, when known.
        """
        if not name or self.mode == "off":
            return
        key = self.session_key()
        if key is None:
            return
        now = time.time()
        with self._lock:
            self._expire(now)
            self._slots[key] = Remembered(name=name, collection=collection,
                                          identifier=identifier, at=now)

    def said_before(self, tag: str) -> bool:
        """Has this note already been sent in this conversation?

        이 대화에서 이 안내를 이미 내보냈는가. 처음이면 표시하고 False.

        플랫폼이 세션 전체를 매 턴 다시 실어 보내므로, 같은 안내 문장이 턴마다
        붙으면 대화가 그만큼 빨리 불어난다. 모델은 한 번 본 것을 기억한다.

        Args:
            tag: Identifier of the note. Marked as sent on the first call.

        Returns:
            True if it was already sent. False the first time, and False
            every time when there is no conversation key -- an
            unidentifiable conversation gets the note each turn rather
            than losing it.
        """
        key = self.session_key()
        if key is None:
            return False                        # 대화를 구분할 수 없으면 매번 준다
        now = time.time()
        with self._lock:
            self._expire(now)
            slot = self._slots.get(key)
            if slot is None:
                slot = Remembered(name="", collection="", at=now)
                self._slots[key] = slot
            if tag in slot.said:
                return True
            slot.said.add(tag)
            return False

    def remember_fleet(self, key: str, shown: int = 0) -> None:
        """Record the fleet query just answered, for the next turn to reuse.

        방금 답한 전수 조회를 기억한다. 다음 턴의 다듬는 질문이 쓴다.

        Args:
            key: Name of the fleet query. Ignored when empty, in 'off'
                mode, or when the request has no conversation key.
            shown: Rows delivered so far across pages; the next page starts
                here. 0 resets the paging.
        """
        if not key or self.mode == "off":
            return
        session = self.session_key()
        if session is None:
            return
        now = time.time()
        with self._lock:
            self._expire(now)
            slot = self._slots.get(session)
            if slot is None:
                slot = Remembered(name="", collection="", at=now)
                self._slots[session] = slot
            slot.last_fleet = key
            slot.last_was_kb = False
            slot.no_more_hint = ""
            slot.fleet_shown = int(shown or 0)
            # One list is paged at a time; a fleet answer supersedes a REST one.
            slot.rest_page = {}
            slot.kb_page = {}
            slot.at = now

    def remember_unpaged(self, hint: str = "") -> None:
        """A live answer that has no next page (alarms, consolidation).

        Forgets the cut list and the document page so "나머지 보여줘" does
        not continue an answer from before this one, and keeps `hint` --
        what to say instead ("좁혀 물어 주세요" under a cut alarm table).
        """
        if self.mode == "off":
            return
        session = self.session_key()
        if session is None:
            return
        now = time.time()
        with self._lock:
            self._expire(now)
            slot = self._slots.get(session)
            if slot is None:
                slot = Remembered(name="", collection="", at=now)
                self._slots[session] = slot
            slot.kb_page = {}
            slot.rest_page = {}
            slot.fleet_shown = 0
            slot.last_was_kb = False
            slot.no_more_hint = hint or ""
            slot.at = now

    def forget_kb(self) -> None:
        """No document is being read: a list of documents (the end-of-support notices, the best-practices pages) left
        "더 자세히" opening the article read before it (#679 review R679-6)."""
        if self.mode == "off":
            return
        session = self.session_key()
        if session is None:
            return
        with self._lock:
            slot = self._slots.get(session)
            if slot is not None:
                slot.last_kb = ""

    def forget_kb_page(self, hint: str = "") -> None:
        """The document page being read is over, the rest of the conversation is not (#830 K-42): an answer that opens no
        page -- the ask-back for a redeploy that names nothing -- left "나머지 보여줘" reading on from the page before it.
        A cut list before it is still continued and "더 자세히" still names the article before it, as on main; with no
        list, "나머지" says `hint` instead of "문서의 끝" (the page before it had not ended)."""
        if self.mode == "off":
            return
        session = self.session_key()
        if session is None:
            return
        now = time.time()
        with self._lock:
            self._expire(now)
            slot = self._slots.get(session)
            if slot is None:
                # No slot when the page was another product's (the gateway's nsx_query opened the Edge page): without
                # one the hint was not kept, "나머지" redirected and NSX read on from it (review R837 P2-1).
                slot = Remembered(name="", collection="", at=now)
                self._slots[session] = slot
            slot.kb_page = {}
            slot.last_was_kb = False
            slot.no_more_hint = hint or ""
            slot.at = now

    def recall_no_more_hint(self) -> str:
        """What remember_unpaged left for "나머지 보여줘", or ""."""
        if self.mode == "off":
            return ""
        session = self.session_key()
        if session is None:
            return ""
        with self._lock:
            slot = self._slots.get(session)
            return slot.no_more_hint if slot is not None else ""

    def remember_kb(self, kb_id: str, page: Optional[Dict[str, Any]] = None) -> None:
        """방금 답한 KB 문서를 기억한다. 다음 턴의 "더 자세히" 가 쓴다.

        Args:
            kb_id: The article answered.
            page: Where the answer stopped, for "나머지 보여줘"; None or {}
                when it was delivered whole. A document page supersedes a
                cut list -- one thing is continued at a time.
        """
        if not kb_id or self.mode == "off":
            return
        session = self.session_key()
        if session is None:
            return
        now = time.time()
        with self._lock:
            self._expire(now)
            slot = self._slots.get(session)
            if slot is None:
                slot = Remembered(name="", collection="", at=now)
                self._slots[session] = slot
            slot.last_kb = kb_id
            slot.last_was_kb = True
            slot.no_more_hint = ""
            slot.kb_page = dict(page) if page else {}
            if page:
                slot.rest_page = {}
                slot.fleet_shown = 0
            slot.at = now

    def finished_document(self) -> str:
        """The document just read to its end, or "" when that is not the case.

        Returns:
            The article id when the previous answer was the last page of a
            document. Empty while a list is being paged, or when the
            previous answer was not a document at all.
        """
        if self.mode == "off":
            return ""
        session = self.session_key()
        if session is None:
            return ""
        with self._lock:
            slot = self._slots.get(session)
            if slot is None or not slot.last_was_kb or slot.kb_page:
                return ""
            return slot.last_kb

    def recall_kb_page(self) -> Dict[str, Any]:
        """Where the previous document answer stopped, or {} when whole."""
        if self.mode == "off":
            return {}
        session = self.session_key()
        if session is None:
            return {}
        with self._lock:
            slot = self._slots.get(session)
            return dict(slot.kb_page) if slot is not None else {}

    def recall_kb(self) -> str:
        if self.mode == "off":
            return ""
        session = self.session_key()
        if session is None:
            return ""
        now = time.time()
        with self._lock:
            self._expire(now)
            slot = self._slots.get(session)
            return slot.last_kb if slot is not None else ""

    def recall_fleet(self) -> str:
        """The fleet query answered earlier in this conversation.

        Returns:
            The stored key, or '' when the memory is off, the request has no
            conversation key, the slot expired, or none was stored.
        """
        if self.mode == "off":
            return ""
        session = self.session_key()
        if session is None:
            return ""
        now = time.time()
        with self._lock:
            self._expire(now)
            slot = self._slots.get(session)
            return slot.last_fleet if slot is not None else ""

    def remember_fleet_request(self, request: str,
                               args: Optional[Dict[str, Any]] = None) -> None:
        """Keep the sentence the fleet list answered, for paging, and the
        sort/select/top it was produced with."""
        if self.mode == "off":
            return
        session = self.session_key()
        if session is None:
            return
        with self._lock:
            slot = self._slots.get(session)
            if slot is not None:
                slot.fleet_request = request or ""
                slot.fleet_args = dict(args or {})

    def recall_fleet_args(self) -> Dict[str, Any]:
        """The sort/select/top the remembered fleet list was produced with."""
        if self.mode == "off":
            return {}
        session = self.session_key()
        if session is None:
            return {}
        with self._lock:
            slot = self._slots.get(session)
            return dict(slot.fleet_args) if slot is not None else {}

    def recall_fleet_request(self) -> str:
        """The sentence the remembered fleet list answered."""
        if self.mode == "off":
            return ""
        session = self.session_key()
        if session is None:
            return ""
        with self._lock:
            slot = self._slots.get(session)
            return slot.fleet_request if slot is not None else ""

    def remember_rest_page(self, page: Optional[Dict[str, Any]]) -> None:
        """Keep the REST list just cut, so "나머지 보여줘" can continue it.

        Args:
            page: op_id, query, select, sort, top, limit, request and shown
                (rows delivered so far). None or {} forgets the page: the
                list was delivered whole, or another list replaced it.
        """
        if self.mode == "off":
            return
        session = self.session_key()
        if session is None:
            return
        now = time.time()
        with self._lock:
            self._expire(now)
            slot = self._slots.get(session)
            if slot is None:
                if not page:
                    return
                slot = Remembered(name="", collection="", at=now)
                self._slots[session] = slot
            slot.rest_page = dict(page) if page else {}
            slot.last_was_kb = False
            slot.no_more_hint = ""
            if page:
                # A REST page supersedes a fleet one; see remember_fleet.
                slot.fleet_shown = 0
                slot.kb_page = {}
            slot.at = now

    def remember_last_list(self, op_id: str) -> None:
        """직전에 답한 목록의 오퍼레이션을 기억한다.

        주어 없이 조건만 말하는 후속 질문이 흔하다 -- "여유 공간이 80%
        미만인 게 있어?" 에는 무엇을 볼지가 없다. 아무 데도 안 걸려
        no_match 로 끝났고, 모델은 앞 턴의 표를 보고 제 마음대로 "없습니다"
        라고 답했다. 어느 상한을 말해도 0개였다.

        Args:
            op_id: 그 목록을 만든 오퍼레이션 id. 빈 값이면 잊는다.
        """
        if self.mode == "off":
            return
        session = self.session_key()
        if session is None:
            return
        now = time.time()
        with self._lock:
            self._expire(now)
            slot = self._slots.get(session)
            if slot is None:
                if not op_id:
                    return
                slot = Remembered(name="", collection="", at=now)
                self._slots[session] = slot
            slot.last_list = op_id or ""
            slot.at = now

    def recall_last_list(self) -> str:
        """직전에 답한 목록의 오퍼레이션 id, 없으면 빈 문자열."""
        if self.mode == "off":
            return ""
        session = self.session_key()
        if session is None:
            return ""
        with self._lock:
            slot = self._slots.get(session)
            return slot.last_list if slot is not None else ""

    def recall_rest_page(self) -> Dict[str, Any]:
        """The cut REST list from the previous answer, or {} when none."""
        if self.mode == "off":
            return {}
        session = self.session_key()
        if session is None:
            return {}
        with self._lock:
            slot = self._slots.get(session)
            return dict(slot.rest_page) if slot is not None else {}

    def recall_fleet_shown(self) -> int:
        """How many rows of the remembered fleet query were already shown."""
        if self.mode == "off":
            return 0
        session = self.session_key()
        if session is None:
            return 0
        with self._lock:
            slot = self._slots.get(session)
            return slot.fleet_shown if slot is not None else 0

    def turns_so_far(self) -> int:
        """How many turns this conversation has been accounted for.

        Returns:
            The turn count, or 0 when there is no conversation key or no
            slot yet.
        """
        key = self.session_key()
        if key is None:
            return 0
        with self._lock:
            slot = self._slots.get(key)
            return slot.turns if slot is not None else 0

    def account(self, chars: int) -> int:
        """Add this response's size to the conversation total, and return it.

        이번 응답 크기를 대화 누적에 더하고 누적값을 돌려준다.

        플랫폼은 매 턴 세션 전체를 다시 실어 보낸다. 그래서 한 턴이 작아도
        열 턴이 쌓이면 무거워지고, 어느 지점을 넘으면 턴이 통째로 죽는다.
        실환경에서 다섯 턴 만에 겪었다. 우리가 정확한 한도는 모르지만, 우리가
        보낸 양은 정확히 안다.

        Args:
            chars: Size of this response. Negative values count as 0.

        Returns:
            Characters sent across this conversation so far, or 0 when
            there is no conversation key to accumulate against.
        """
        key = self.session_key()
        if key is None:
            return 0
        now = time.time()
        with self._lock:
            self._expire(now)
            slot = self._slots.get(key)
            if slot is None:
                slot = Remembered(name="", collection="", at=now)
                self._slots[key] = slot
            slot.sent_chars += max(0, int(chars))
            slot.turns += 1
            slot.at = now
            return slot.sent_chars

    def recall(self) -> Optional[Remembered]:
        """The object remembered for this conversation, or None.

        Returns:
            The stored record, or None when the memory is off, the request
            has no conversation key, the slot expired, or the slot holds only
            note and accounting state and never held an object.
        """
        if self.mode == "off":
            return None
        key = self.session_key()
        if key is None:
            return None
        now = time.time()
        with self._lock:
            self._expire(now)
            slot = self._slots.get(key)
            # 안내 문구 표시만 있고 실제 객체는 없는 자리는 기억이 아니다.
            return slot if slot is not None and slot.name else None


def resolve_pointer(memory: TurnMemory, name: str,
                    request: str) -> Tuple[str, Optional[str], bool]:
    """Resolve "this VM" to the object the previous turn established.

    (사용할 이름, 사용자에게 알릴 문구, 지시어였는지) 를 돌려준다.

    이름이 지시어이거나, 이름이 비었는데 문장이 직전 객체를 가리킬 때만
    기억을 꺼낸다. 그 외에는 받은 이름을 그대로 돌려준다. 세 번째 값이
    참인데 이름이 비어 있으면, 가리키는 대상을 찾지 못한 것이다.

    Args:
        memory: The conversation's TurnMemory.
        name: The name argument as it arrived. May be a pointer, or
            empty when the sentence carries the reference instead.
        request: The user's sentence, consulted when name is empty.

    Returns:
        (name, note, was_pointer). The note is Korean text telling the
        user which object was assumed, and is None when nothing was
        substituted. A true was_pointer with an empty name means the
        sentence pointed back but nothing was remembered: ask which
        object is meant rather than guessing one.
    """
    pointer = bool(name) and is_pointer(name)
    if name and not pointer:
        return name, None, False
    if not pointer and not points_back(request):
        return name, None, False
    last = memory.recall()
    if last is None:
        return "", None, True
    note = (f"직전에 다룬 {last.name} 를 가리키는 것으로 보고 답했습니다. "
            "다른 대상이면 이름을 알려주세요.")
    return last.name, note, True
