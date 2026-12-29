"""What "이 호스트", "이 클러스터", "이 데이터스토어", "이 네트워크" point at: the one object of that kind just shown, else it is asked back.

QA of #1178: "bvx-testvm02 VM 정보" -> "esx08 호스트 정보" -> "이 호스트 상태" was answered with bvx-testvm02 -- a pointer took the last object
the REST lookup had found, which is a VM, whatever kind it said. For these four kinds an answer is read for the objects it shows: one
of a kind is what that kind's pointer means from here on, several leave it nothing, and so does a question about another one. Where that
is strict it costs a question back; main had the wrong object or a question back there, so nothing is lost.
"이 VM" is not read here: its memory is TurnMemory.recall, as it always was (admin's QA of qa/this-host-1223, second round).
"""
from __future__ import annotations

import contextvars
import re
from typing import Any, Dict, Iterable, List, Optional, Set

from .objname import first_label
from .tabledeco import column_of
from .turn_memory import _NAME_TOKEN, _NOT_A_NAME, _POINTERS, _POLICY_TOKEN, _THINGS, _pointer_tokens, is_pointer

POINTED = ("host", "cluster", "datastore", "network")
KINDS = ("vm",) + POINTED
# The kind the word after a pointer says; the words for a VM and the ones that say no kind ("장비", "서버") are not this module's.
_THING_KINDS = {"호스트": "host", "host": "host", "hosts": "host",
                "esxi": "host", "cluster": "cluster", "클러스터": "cluster", "datastore": "datastore", "데이터스토어": "datastore",
                "네트워크": "network", "network": "network"}
KIND_WORD = {"host": "호스트", "cluster": "클러스터", "datastore": "데이터스토어", "network": "네트워크"}

# {kind: names} a route that draws or folds its objects says itself (a chart, the VM's page); None outside a question.
SHOWN: "contextvars.ContextVar[Optional[Dict[str, Set[str]]]]" = contextvars.ContextVar("vcenter_shown", default=None)


def show(kind: str, names: Iterable[Any]) -> None:
    """The answer being made shows these."""
    held = SHOWN.get()
    if held is not None:
        held.setdefault(kind, set()).update(str(n).strip() for n in names if n and str(n).strip())


# ---- the pointer ------------------------------------------------------------------------------------------------------

def _word(tokens: List[str]) -> str:
    """The thing-word of the pointer the sentence opens with. Not one it explains itself ("메모리 큰 VM 5개와 그 호스트"): nothing
    before the pointer is a thing or a number."""
    for index, token in enumerate(tokens[:-1]):
        if token in _POINTERS and tokens[index + 1] in _THINGS:
            return tokens[index + 1]
        if token in _THINGS or token[0].isdigit():
            return ""
    return ""


def pointed(name: str, request: str) -> str:
    """The kind (one of POINTED) that the pointer in `name`, or the one the sentence opens with, says; "" for any other sentence."""
    if name and not is_pointer(name):
        return ""
    return _THING_KINDS.get(_word(_pointer_tokens(name or request)), "")


def _phrase(kind: str) -> "re.Pattern[str]":
    words = "|".join(w for w, k in _THING_KINDS.items() if k == kind)
    pointers = "|".join(sorted(map(re.escape, _POINTERS), key=len, reverse=True))
    return re.compile(rf"(?<![0-9A-Za-z가-힣])(?:{pointers})\s*(?:(?:{pointers})\s*)?({words})", re.I)


def without_it(request: str, kind: str) -> str:
    """The sentence without the pointer."""
    return _phrase(kind).sub(" ", request, count=1)


def with_name(request: str, kind: str, named: str) -> str:
    """The sentence with the object's name in the pointer's place: "이 데이터스토어 쓰는 VM" -> "<name> 데이터스토어 쓰는 VM". The sentence is
    what "나머지 보여줘" goes on from, so the name has to be in it."""
    said, count = _phrase(kind).subn(lambda m: f"{named} {m.group(1)}", request, count=1)
    return said if count else f"{named} {KIND_WORD[kind]} {request}"


# "이 호스트랑 esx10", "그 호스트 말고 …": right after the pointer only -- "이 호스트 CPU 와 메모리" is all about the one host.
_BESIDE = re.compile(r"^\s*(?:들|이랑|랑|와|과|하고|말고|빼고|제외|외에|(?:and|or|vs|versus|except)(?![a-z]))", re.I)
# "이 클러스터 호스트 말고 다른 호스트 목록" was the hosts of that cluster.
_BUT_ITS_HOSTS = re.compile(r"\s*(?:의\s*)?(?:esxi?\s*)?호스트(?:들)?(?:을|를|은|는|이|가)?\s*(?:말고|빼고|제외|이?외(?:에|의)?(?=\s)|아닌)|\s*에\s*(?:속하지\s*않은|없는\s+(?:esxi?\s*)?호스트)", re.I)
_HOST_NAME = re.compile(r"(?<![A-Za-z0-9_.-])esxi?\d+[a-z0-9]*(?:\.[A-Za-z0-9-]+)*(?![A-Za-z0-9_-])", re.I)
# Words with a separator that name no object of the inventory's: hardware versions, port groups, adapters, devices, products.
_NO_OBJECT = re.compile(r"vsan[-_]?(?:esa|osa|max)|(?:pg|dvpg|dvportgroup|dvs|vds|vswitch|vlan|vmk|vmnic|vmx|vmxnet|vmware|esxi|naa|t10|mpx|kb|vmsa|cve|tcp|udp)[-_.\d].*", re.I)


# The ones of these that are a network's name: beside a pointer they are a filter ("이 호스트 포트그룹 pg-vlan-101"), asked by themselves
# they are another network than the one "이 네트워크" meant.
_NETWORK_NAME = re.compile(r"(?:pg|dvpg|dvportgroup|vlan)[-_.\d].*", re.I)


def names_in(text: str, networks: bool = False) -> List[str]:
    """The objects a sentence names, by their shape (turn_memory's: a separator between ASCII parts, or a host's short name);
    `networks`: port groups' names too."""
    out: List[str] = []
    for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9_.-]*", text or ""):
        bare = token.rstrip(".-")
        if (_HOST_NAME.fullmatch(bare) or (networks and _NETWORK_NAME.fullmatch(bare))
                or (_NAME_TOKEN.match(bare) and not _NO_OBJECT.fullmatch(bare))) \
                and bare.lower() not in _NOT_A_NAME and not _POLICY_TOKEN.match(bare) and bare not in out:
            out.append(bare)
    return out


# One word of letters and a number ("mgmt01", "datastore1" -- ESXi's own default name): read as a name only to end what a pointer
# meant, where taking a word too many costs a question back. Not beside a pointer, where it would refuse a good question.
_NUMBERED = re.compile(r"[a-z]{2,}\d+[a-z]?", re.I)
# Those that are a product's version, a standard, a part of a host, or a count, and no object.
_NOT_NUMBERED = re.compile(
    r"(?:vcf|vvf|vsphere|vcenter|vmware|nsxt?|vsan|aria|hcx|avi|vks|tkgs?|vm(?:tools|hw)|hw|win(?:dows)?|rhel|centos|ubuntu|debian|sles|photon|sql)"
    r"[1-9]\d?(?:u\d+)?|(?:win(?:dows)?|sql)20\d\d|vmfs[3-6]|nfs[34]|smb[1-3]|(?:ip)?v[46]|ipv[46]|raid\d+|(?:tls|ssl)v?\d+|sha\d+|md5|aes\d+|rsa\d+"
    r"|utf\d+|base64|oauth2|log4j|cat\d[a-z]?|ddr\d|gen\d+|(?:utc|gmt)\d+|(?:top|bottom|best|worst)\d+|kb\d+|cve\d+|vmsa\d+|(?:day|week|step|page|part|phase)\d+"
    # "esxi10" is a host; its versions so far are one digit.
    r"|esxi[5-9]|fy\d+|(?:vmnic|vmk|vmhba|nic|eth|ens|cpu|gpu|numa|port|lun|vmx|vmxnet)\d+[a-z]?|(?:sr|dl|ml)\d{3}", re.I)


def _names_asked(text: str) -> List[str]:
    """What a question may have named, read widely: names_in's with port groups, and the numbered words."""
    words = [w for w in re.findall(r"(?<![A-Za-z0-9_.-])[A-Za-z0-9]+(?![A-Za-z0-9_-]|\.[A-Za-z0-9])", text) if _NUMBERED.fullmatch(w)]
    return [n for n in dict.fromkeys(names_in(text, networks=True) + words) if not _NOT_NUMBERED.fullmatch(n) and n.lower() not in _NOT_A_NAME]


# A name in front of the pointer is whose it is when a word joins the two: "bvx-testvm01 이 있는 그 호스트", "… 과 같은 데이터스토어",
# "… 의 이 호스트". Not one standing free ("Xeon6 이 호스트에 맞아?", "rainbow-cluster 이 호스트 버전").
_OWNS = re.compile(r"\s*(?:(?:가상\s*머신|vms?|호스트|클러스터|데이터\s*스토어|네트워크)(?![a-z]))?\s*(?:(?:의|이|가|은|는|과|와|이랑|랑|하고|에|에서)(?![가-힣])|(?:말고|빼고|있는|돌고\s*있는|돌아가는|떠\s*있는|올라가\s*있는|실행\s*중인|올라간|도는|쓰는|사용하는|같은|속한)(?![가-힣])|,)", re.I)


# "bvx-testvm01 돌고 있는 그 호스트", "… 지금 실행 중인", "… VM 배치된": no particle joins the two, the verb that describes the pointer does.
# Of a host or a cluster only the verbs that say where a VM is: "Xeon6 들어간 이 호스트", "TLS-1.3 지원하는 이 호스트" are what the host has,
# and the host shown last is the one meant. "옮길" is not here either: the host a VM is to go to may well be the one shown.
_DESCRIBES = re.compile(r"[가-힣]*(?:는|던|된|한|인|진|긴|간|든|둔|뜬|탄|힌|린|운|온)")
_NO_VERB = re.compile(r"[가-힣]*(?:시간|구간|공간|기간|중간|순간|권한|제한|기한|확인|승인|원인|메인|라인|사인)")
_PLACED = re.compile(r"(?:돌|실행|구동|동작|작동|가동|기동|떠|뜬|올라|올린|올려|켜|배치|배포|위치|옮|이동|이전|살|사는|호스팅|얹|소속|속한|속해|상주|저장|만든|생성|둔)[가-힣]*")
# The same verbs as they say that it is there, whole: an allow-list, because the host the VM is on is the very opposite of "bvx-testvm01 돌지 않는 호스트", "… 실행 안 하는 호스트"
# (#1226), and no list of the ways to turn a verb down is complete. Nor where it was ("돌던"): vCenter has the host it is on now. Not for the pointers: there a verb read too many asks back.
_IS_ON_IT = re.compile(r"(?:있는|(?:돌|돌아가|돌리|살)고\s*있는|돌아가는|사는|(?:떠|올라가|올라|올라와|얹혀|켜져|켜)\s*있는|뜬|올라간|올라온|올린|올려진|올려\s*(?:놓은|둔)|얹힌|얹어\s*둔|켜진|켠|돌린|띄운|둔|옮긴|옮겨진|옮겨\s*(?:간|온)"
                       r"|(?:실행|구동|동작|작동|가동|기동|배치|배포|호스팅|상주|위치|소속|저장)(?:이)?\s*(?:중인|중에\s*있는|(?:되고|하고|시키고)\s*있는|(?:되어|돼|해)\s*있는|되는|하는|된|한|해\s*둔)"
                       r"|(?:이동|이전)\s*(?:(?:되어|돼|해)\s*있는|된|한|해\s*(?:간|온))|속한|속해\s*있는)")
# Of a host it may have left: "처음 배치된 호스트", "원래 있는 호스트".
_AT_FIRST = re.compile(r"처음|원래")
_RUNS = re.compile(r"(?<![가-힣])(?:돌|실행|구동|떠|올라|배치|호스팅)")            # what only a VM does on a host
_WHEN = re.compile(r"지금|현재|아직|원래|방금|계속|같이|함께|주로|처음|이미|잘")


def _described_by(between: str, kind: str) -> bool:
    """Whether the words between a name and the pointer say that the pointer's object is the name's."""
    words = re.sub(r"^\s*(?:가상\s*머신|vms?(?![a-z]))", " ", between, flags=re.I).split()
    if not words or not all(re.fullmatch(r"[가-힣]+", w) for w in words):
        return False
    if not _DESCRIBES.fullmatch(words[-1]) or _NO_VERB.fullmatch(words[-1]):
        return False
    said = [w for w in words if not _WHEN.fullmatch(w)]
    return kind in ("datastore", "network") or bool(said) and (bool(_PLACED.fullmatch(said[0])) or len(said) == 1 and said[0] in ("있는", "있던", "있었던"))


def owner_named(request: str, kind: str, held: str = "", owners: Iterable[str] = (), no_vm: str = "") -> str:
    """The name in front of the pointer that what it means (`held`) is not known to belong to, "" for none. `owners`: whose answers
    showed it. "bvx-testvm01 이 있는 그 호스트" was answered with the host shown last, whoever's (#1190). `no_vm`: a name known to be a cluster's,
    a datastore's …, which the verbs that say where a VM is do not join to a host."""
    found = _phrase(kind).search(request)
    before = request[:found.start()] if found else ""
    for name in _names_asked(before):
        between = before[before.rfind(name) + len(name):]
        joined = _kind_of(name) == kind or _OWNS.match(between) or name != no_vm and _described_by(between, kind)
        if joined and (kind == "network" or not _NETWORK_NAME.fullmatch(name)) and not any(o and same(name, o) for o in (held, *owners)):
            return name
    return ""


# ---- the host a VM is on, asked by the VM ("bvx-testvm01 돌고 있는 호스트 버전") ----
# The one reader of such a sentence, "그 호스트" in it or not: with the VM said it can only be the host that VM is on, whichever was shown last
# (decided 12-25; it was asked back). An allow-list: only what a question about the host itself is answered with. "NTP 설정" of a host is its plain
# record, "메모리 사용량" is Operations', and "어디야" is the VM's own row.
_OF_A_HOST = re.compile(
    r"(?:esxi?|버전|빌드|번호|정보|상세|상세정보|상태|하드웨어|사양|모델|제조사|시리얼|바이오스|bios|업링크|물리|nic|vmnic\d*|vmkernel|vmk\d*|어댑터|mtu"
    r"|vms?|가상|머신|목록|스토리지|경로|유지보수|유지|보수|모드(?:야|인가요?|이야)?|ip|아이피|주소|관리|현황|스펙|구성|cpu|메모리|memory|업타임|업|타임|uptime|가동|시간|기간|일수)(?:은|는|이|가|을|를|의|도|랑|이랑|과|와|하고)?", re.I)
_ASK_WORD = re.compile(r"알려|알려줘|알려주세요|보여|보여줘|보여주세요|말해줘|확인해줘|조회해줘|확인|조회|줘|주세요|좀|지금|현재|어때요?|다른|있어요?|있나요?|몇대야?|어떤|어떻게|돼|되나요|뭐야|뭐지|뭔가요|무엇|몇|대|대야|개|개야|이야|야|인가요|수|수는|궁금해")
_THE_HOST = re.compile(r"(?:esxi?\s*)?(?:호스트|host)(?:의|은|는|에는?)?(?=\s|$)", re.I)
# What the host's own routes know by other words: "상태 어때" is its record, "MTU" its adapters.
_IN_ITS_WORDS = ((re.compile(r"(?:업\s*타임|uptime|가동\s*(?:시간|기간|일수)).*", re.I), "uptime"), (re.compile(r"mtu.*", re.I), "VMkernel 어댑터"), (re.compile(r"nic(?:은|는|이|가)?", re.I), "NIC 상태"),
                 (re.compile(r"(?:cpu|메모리|memory|사양|스펙|구성|상세|현황|상태)(?:\s*(?:정보|현황|상태|어때요?|어떻게|돼요?|알려\S*|보여\S*|줘|좀))*", re.I), "정보"),
                 (re.compile(r"(?:다른\s*)?vms?(?:\s*(?:이|가|은|는))?\s*몇.*", re.I), "VM 몇 대야?"))


def host_of_asked(request: str, name: str = "") -> tuple:
    """(the VM as typed, what is asked of the host it is on, whether it can only be a VM), ("", "", False) for any other sentence.
    A verb has to say that the name is on the host: "ks-vcs7 호스트 버전" is of the hosts of that vCenter, which is a VM's name as well.
    Whether it is a VM's name is the caller's to see. `name`: the model's -- the VM's, empty, or a host the sentence does not have: the one
    shown before, which the VM need not be on."""
    text = re.sub(r"[?.!~]+\s*$", "", " ".join((request or "").split()))
    none = ("", "", False)
    found = re.match(r"([A-Za-z0-9][A-Za-z0-9_.-]*)(?![A-Za-z0-9_-])", text)
    who = found.group(1).rstrip(".-") if found else ""
    if name and name.strip().lower() != who.lower() and not (who and _HOST_NAME.fullmatch(name.strip()) and not same(name.strip(), who)
                                                               and not re.search(rf"(?<![A-Za-z0-9_.-]){re.escape(name.strip())}(?![A-Za-z0-9_-])", text, re.I)):
        if who and re.search(rf"(?<![A-Za-z0-9_.-]){re.escape(name.strip())}(?![A-Za-z0-9_-])", text, re.I) or is_pointer(name):
            return none
        who, rest = name.strip(), text                     # the model took the name out: "돌고 있는 호스트 버전"
    else:
        rest = text[len(who):]
    host = _THE_HOST.search(rest)
    if not who or len(text) > 120 or not host or _HOST_NAME.fullmatch(who) or _NETWORK_NAME.fullmatch(who):
        return none
    between = rest[:host.start()]
    bare = re.sub(r"^\s*(?:가상\s*머신|vms?(?![a-z]))?\s*(?:(?:이|가|은|는)(?![가-힣]))?", " ", between, flags=re.I)
    bare = re.sub(rf"(?<![가-힣])(?:{'|'.join(sorted(map(re.escape, _POINTERS), key=len, reverse=True))})\s*$", " ", bare)       # "그 호스트"
    if not _described_by(bare, "host") or any(_AT_FIRST.fullmatch(w) for w in bare.split()) or not _IS_ON_IT.fullmatch(" ".join(w for w in bare.split() if not _WHEN.fullmatch(w))):
        return none
    asked = rest[host.end():].split()
    listed = any(w.startswith("목록") for w in asked) and not re.search(r"(?<![a-z])vms?(?![a-z])|가상\s*머신", " ".join(asked), re.I)
    if listed or not any(_OF_A_HOST.fullmatch(w) for w in asked) or not all(_OF_A_HOST.fullmatch(w) or _ASK_WORD.fullmatch(w) for w in asked):
        return none
    # "TEP 있는 호스트 버전", "vSphere-HA 켜진 호스트" are of what the hosts have: no VM of that name is no answer there.
    said = " ".join(asked)
    if any(re.fullmatch(r"\S*[가-힣a-z](?:이?랑|하고|과|와)", w, re.I) for w in asked[:-1]):
        return none                                        # "버전이랑 메모리": two things, and one answer
    said = next((own for rx, own in _IN_ITS_WORDS if rx.fullmatch(said)), said)
    return who, said, bool(names_in(who)) and bool(_RUNS.search(bare))


# ---- the hosts of a cluster, asked by its name alone ("ks-mgmt-cl01 호스트 목록") ----
# The whole sentence or nothing: "PROD 호스트 말고 …", "PROD 호스트 VM 몇 대야?", "ks-mgmt-cl01 호스트 디스크 오류" were answered with the table of that cluster's hosts
# when only the words before "호스트" were read. What the two tables have not (power, memory of a host by itself, NTP) is not in here either: the older routes have it.
_HOSTS_OF = re.compile(
    r"([A-Za-z0-9][A-Za-z0-9_.-]*)(?:\s*(?:클러스터|cluster))?\s*"
    r"(?:의|(?:에서|에)?\s*(?:(?:지금|현재)\s*)?(?:있는|속한|속해\s*있는|포함된|실행\s*중인|구동\s*중인|가동\s*중인|돌고\s*있는|돌아가는|떠\s*있는)|에서)?\s*"
    r"(?:esxi?\s*)?(?:호스트|(?<![A-Za-z0-9_.-])host)(?:들)?(?:의|은|는|이|가)?(?:(?![A-Za-z])\s*(.*))?", re.I)
_OF_HOSTS = re.compile(r"(?:esxi?|목록|리스트|버전|빌드|번호|정보|상세)+(?:은|는|이|가|을|를|의|도|랑|이랑|과|와|하고)?|및", re.I)
_ASKED_TO_SEE = re.compile(r"알려(?:줘|주세요)?|보여(?:줘|주세요)?|(?:말|확인|조회)?해\s*줘|확인|조회|줘|주세요|좀|지금|현재|전체|모두|전부|다|뭐야|뭐지|뭔가요|궁금해|있어요?|있나요?|몇대(?:야|지|예요|인가요|있어요?|있나요?)?|대수|개수|수")


# What the table of a cluster's hosts can be put in, and is by default ("이름순"). Not "메모리 많은 순", which it has no column of, nor "전체 호스트 이름순으로", which is of more.
_ONLY_AN_ORDER = re.compile(r"(?:이름\s*순|버전(?:이|가)?\s*(?:낮은|높은)\s*순)(?:서대로|으로|대로)?(?:\s*정렬(?:해서?)?)?|", re.I)
_ONLY_SO_MANY = re.compile(r"\d{1,3}\s*(?:개|대)만?", re.I)


def only_an_order(request: str) -> bool:
    """Whether the whole sentence is the order or the number of rows to show the table on screen in."""
    text = re.sub(r"\s*(?:좀\s*)?(?:보여|알려)?\s*(?:줘|주세요)?[?.!~\s]*$", "", " ".join((request or "").split()))
    many = _ONLY_SO_MANY.search(text)
    order = text[:many.start()] + text[many.end():] if many else text
    return bool(text) and bool(_ONLY_AN_ORDER.fullmatch(order.strip()))


def cluster_hosts_asked(request: str, name: str = "") -> tuple:
    """(the name whose hosts the whole sentence asks for, "info" or "builds": the table that has what it asks), ("", "") for any other sentence. Whether a cluster has the
    name is the caller's to see. `name`: the model's, which may have taken it out of the sentence ("호스트 목록")."""
    text, given = re.sub(r"[?.!~]+\s*$", "", " ".join((request or "").split())), (name or "").strip()
    if given and not re.search(rf"(?<![A-Za-z0-9_.-]){re.escape(given)}(?![A-Za-z0-9_-])", text, re.I):
        text = f"{given} {text}"
    found = _HOSTS_OF.fullmatch(text) if len(text) <= 120 else None
    who = found.group(1) if found else ""
    if not who or _HOST_NAME.fullmatch(who) or re.fullmatch(r"esxi?", who, re.I):
        return "", ""
    asked = re.sub(r"몇\s+대", "몇대", found.group(2) or "").split()
    if not all(_OF_HOSTS.fullmatch(w) or _ASKED_TO_SEE.fullmatch(w) for w in asked):
        return "", ""
    said = " ".join(w for w in asked if _OF_HOSTS.fullmatch(w))
    return who, "info" if re.search(r"정보|상세", said) and not re.search(r"목록|리스트|버전|빌드|번호", said) else "builds"


_WHAT_IT_IS = re.compile(r"알려줘|알려주세요|보여줘|보여주세요|좀|지금|현재|뭐야|뭐지|뭔가요|무엇|어디야|어디")


_STANDS = re.compile(r"\s*(?:(?:가상\s*머신|vms?(?![a-z]))\s*)?(?:이|가|은|는)?\s*(?:(?:지금|현재)\s*)?(?:있는|위치한|위치하는|위치해\s*있는)\s*(?:esxi?\s*)?", re.I)      # whole: not "스냅샷이 있는"


def which_host(request: str, name: str) -> bool:
    """Whether the whole sentence asks which host the VM `name` runs on ("bvx-testvm01 이 떠 있는 호스트 뭐야?"), and nothing more of it."""
    text = " ".join(re.sub(r"[?.!~]+\s*$", "", request or "").split())
    host = _THE_HOST.search(text, len(name))
    return bool(text.lower().startswith(name.lower()) and host and (_RUNS.search(text[len(name):host.start()]) or _STANDS.fullmatch(text[len(name):host.start()])) and not re.search(r"않|없|안\s|던(?![가-힣])", text[len(name):host.start()])
                and all(_WHAT_IT_IS.fullmatch(w) for w in text[host.end():].split()))


def names_another(request: str, kind: str, held: str = "", owners: Iterable[str] = (), no_vm: str = "") -> bool:
    """Whether the sentence is about something beside what its pointer means (`held`)."""
    rest = _phrase(kind).split(request, maxsplit=1)[-1]
    return bool(owner_named(request, kind, held, owners, no_vm) or _BESIDE.search(rest) or kind == "cluster" and _BUT_ITS_HOSTS.match(rest) or names_in(rest))


def _kind_of(name: str) -> str:
    """The kind a name is of by its own shape, "" for any other. The word beside it is not read: it is mostly what is asked of the
    object and not what the object is ("mgmt-cluster VM 목록", "rainbow-sr02-ds-02 호스트 목록", "mgmt-cluster 데이터스토어 알람"), and a kind
    taken from it left the older object of the name's real kind to answer for it."""
    return "host" if _HOST_NAME.fullmatch(name) else "network" if _NETWORK_NAME.fullmatch(name) else ""


# ---- the answer -------------------------------------------------------------------------------------------------------

_COLUMNS = {"vm": "vm", "host": "host", "호스트": "host", "cluster": "cluster", "클러스터": "cluster", "datastore": "datastore",
            "datastores": "datastore", "데이터스토어": "datastore", "network": "network", "networks": "network", "네트워크": "network"}
# What a sweep's `resolved_name` is when it is no row's own name: what the VMs were narrowed by.
_NARROWED_BY = {"vm_placement": "host", "vm_datastore": "datastore", "vm_network": "network", "datastore_space_users": "datastore"}
# A managed object id is no name ("host-0", "domain-c8").
_MOID = re.compile(r"(?:host|vm|datastore|network|dvportgroup|domain-c|group-[a-z]?|resgroup)-?\d+", re.I)


def _table(text: str) -> List[Dict[str, str]]:
    """The rows of the first Markdown table in `text`, by column."""
    lines = [line.strip() for line in text.splitlines()]
    start = next((i for i in range(1, len(lines)) if re.fullmatch(r"\|(?:\s*:?-+:?\s*\|)+", lines[i]) and lines[i - 1].startswith("|")), 0)
    if not start:
        return []
    head = [column_of(c.strip()) for c in lines[start - 1].strip("|").split("|")]
    rows = []
    for line in lines[start + 1:]:
        if not line.startswith("|"):
            break
        rows.append(dict(zip(head, (c.strip() for c in line.strip("|").split("|")))))
    return rows


def _rows(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    data = result.get("data")
    if isinstance(data, list) and data:
        return [r for r in data if isinstance(r, dict)]
    for text in ((data.get("table") if isinstance(data, dict) else None), result.get("table"), result.get("reply")):
        if isinstance(text, str):
            found = _table(text)
            if found:
                return found
    return []


def _same(names: Set[str]) -> Set[str]:
    """The names with "esx08" and "esx08.rainbow.lab" as one: the longer."""
    out: List[str] = []
    for name in sorted(names, key=len, reverse=True):
        if not any(o.lower() == name.lower() or o.lower().startswith(name.lower() + ".") for o in out):
            out.append(name)
    return set(out)


def _cells(value: Any) -> List[str]:
    parts = value if isinstance(value, list) else re.split(r",\s*", str(value or ""))
    return [str(p).strip() for p in parts if isinstance(p, str) and p.strip() not in ("", "—", "-", "None") and not _MOID.fullmatch(p.strip())]


_ENTITY = {"HostSystem": "host", "VirtualMachine": "vm", "ClusterComputeResource": "cluster", "Datastore": "datastore"}


def objects_of(result: Any, request: str, name: str, row_kinds: Dict[str, str], said: Dict[str, Set[str]]) -> Dict[str, Set[str]]:
    """{kind: names} an answer shows, {} for a failure.

    Args:
        result: The answer.
        request, name: The question.
        row_kinds: What one row of a sweep is, by its key (FleetQuery.kind_name's leaf).
        said: What the route said it shows (`show`).
    """
    if not isinstance(result, dict) or result.get("error") or result.get("redirect"):
        return {}
    if said:
        return {k: _same(v) for k, v in said.items() if v}
    used = result.get("used") if isinstance(result.get("used"), dict) else {}
    resolved, op = str(result.get("resolved_name") or ""), str(used.get("op_id") or "")
    key = str(used.get("query") or "").split("+")[0]
    own = row_kinds.get(key) or next((k for k in KINDS if op == f"get_api_vcenter_{k}"), "")
    out: Dict[str, Set[str]] = {}
    for row in _rows(result):
        for column, value in row.items():
            kind = own if column == "name" else _ENTITY.get(str(row.get("entity_type")), "") if column == "entity" \
                else _COLUMNS.get(str(column).lower(), "")
            if kind:
                out.setdefault(kind, set()).update(_cells(value))
    data = result.get("data")
    if resolved and isinstance(data, dict) and "_format" not in data:            # one object's record
        for field, kind in (("disks", "datastore"), ("networks", "network")):
            for item in data.get(field) or []:
                if isinstance(item, dict):
                    out.setdefault(kind, set()).update(_cells(item.get(kind)))
    if resolved and not any(resolved.lower() == v.lower() for names in out.values() for v in names):
        kind = _NARROWED_BY.get(key) or own
        if kind:
            out.setdefault(kind, set()).add(resolved)
    out = {k: _same(v) for k, v in out.items() if v}
    if result.get("truncated") or result.get("more") or result.get("showing"):
        # The rows left out may be on another host: a value all the shown rows share is one only when it was asked for.
        asked = f"{resolved} {result.get('host') or ''} {name} {request}".lower()
        for kind, names in out.items():
            if len(names) == 1 and not any(n.lower() in asked for n in names):
                out[kind] = names | {""}
    return out


def digest(result: Any, request: str, name: str = "", row_kinds: Optional[Dict[str, str]] = None,
           said: Optional[Dict[str, Set[str]]] = None) -> Dict[str, Any]:
    """What an answer -- any product's -- says about the objects a pointer could mean: `shown` {kind: names}, `hosts` the hosts its
    text names, `missing` [[name, kind]] the ones the question names and the answer does not show as an object of some kind: not
    found, left out, or only said to be what the answer is of (`resolved_name` of an alarm list, which tells no kind)."""
    result = result if isinstance(result, dict) else {}
    used = result.get("used") if isinstance(result.get("used"), dict) else {}
    # `failed`: nothing was answered, so what was on screen before it is still what the next question is of (turn_memory.Boundary.answered_since).
    failed = {"failed": True} if result.get("error") or result.get("ok") is False else {}
    if used.get("source") == "gateway-incident" or "alert" in used and "window" in used:
        # A cause analysis is of one object and shows no list: "3개만" after it is of the list before it still.
        failed["no_list"] = True
    if "kb" in (result.get("source"), used.get("source")) or "knowledge-base" in (result.get("source"), used.get("source")):
        return {}                                          # a document is about no object of the inventory
    shown = objects_of(result, request, name, row_kinds or {}, said or {})
    text = " ".join(str(result.get(k) or "") for k in ("headline", "reply", "suggested_reply", "data"))[:TEXT_READ]
    seen = [n for names in shown.values() for n in names]
    question = re.sub(r"\[[^\]]*\]", " ", f"{name} {request}")          # the gateway's own marks ("[vm-topology-draw]") name nothing
    alone = {k: next(iter(v)) for k, v in shown.items() if len(v) == 1 and "" not in v}
    whose = [str(result.get("resolved_name") or ""), *alone.values()]
    vms = shown.get("vm") or set()
    # `vms`: whether a list of several VMs is what is on screen now ("many"), or one VM's own answer ("one"); "" for an answer of neither.
    return {**failed, "vms": "one" if len(vms) == 1 and "" not in vms or resolved_vm(result, used) else "many" if len(vms) > 1 else "", "shown": {k: sorted(v) for k, v in shown.items() if k in POINTED},
            "owners": {k: [o for o in dict.fromkeys(whose) if o and not same(o, name)] for k, name in alone.items() if k in POINTED},
            "hosts": sorted(_same({h for h in _HOST_NAME.findall(text) if not _NOT_NUMBERED.fullmatch(h)})),
            "missing": [[n, _kind_of(n)] for n in _names_asked(question) if not any(same(n, v) for v in seen)]}


def resolved_vm(result: Dict[str, Any], used: Dict[str, Any]) -> bool:
    """Whether the answer is of one VM by its name, with no row to show ("bvx-mcp에는 스냅샷이 없습니다")."""
    return bool(result.get("resolved_name")) and (used.get("op_id") == "get_api_vcenter_vm" or str(used.get("query") or "").startswith("vm_")) and not result.get("host") \
        and not (result.get("showing") or result.get("matched"))


TEXT_READ = 20000             # characters of an answer looked through for hosts


def same(one: str, other: str) -> bool:
    """The same object's name, "esx08" being "esx08.rainbow.lab"."""
    a, b = one.lower(), other.lower()
    return a == b or a.startswith(b + ".") and bool(b) or b.startswith(a + ".") and bool(a)


def after(held: Dict[str, str], said: Dict[str, Any], own: bool, vm: str = "") -> Dict[str, str]:
    """What the pointers mean after an answer, {kind: name}. `own`: this vCenter's answer; another's can only end what is held. `vm`: what "이 VM" means
    then (TurnMemory.recall): a list of several VMs that comes after it is kept beside it as MANY, and the answer to "그 VM" says which it is of (#1195)."""
    kept = held.get(MANY, "")
    if own and said.get("vms"):
        kept = vm if said["vms"] == "many" else ""
    elif any(same(name, kept) for name, _kind in said.get("missing") or []):
        kept = ""                                          # asked about by name since, of whichever product
    out = _after({k: v for k, v in held.items() if k != MANY}, said, own)
    return {**out, MANY: kept} if kept else out


MANY = "many:vm"
_ONE_OF_THEM = re.compile(r"\s*(?:(?:그럼|그러면)\s*)?(?:이|그|저|해당)\s*(?:vm|가상\s*머신)(?!\s*들|[a-z0-9_-])", re.I)


def one_of_the_vms(name: str, request: str) -> bool:
    """Whether the sentence opens with "그 VM", or `name` is that: the pointers that say no kind ("이거", "그 장비") keep what they had, and so
    does one that the sentence explains ("메모리 큰 VM 과 그 VM 의 호스트")."""
    return bool(_ONE_OF_THEM.match(name)) if name else bool(_ONE_OF_THEM.match(request or ""))


def _after(held: Dict[str, str], said: Dict[str, Any], own: bool) -> Dict[str, str]:
    out = dict(held)
    for kind, names in (said.get("shown") or {}).items():
        if own and len(names) == 1:
            older = owners_of(held, kind) if same(names[0], held.get(kind, "")) else []
            out[kind] = names[0]
            out[OWNERS + kind] = "\n".join(list(dict.fromkeys([*((said.get("owners") or {}).get(kind) or []), *older]))[:OWNERS_KEPT])
        elif len(names) != 1 or not same(names[0], held.get(kind, "")):
            out.pop(kind, None)
    if "host" not in (said.get("shown") or {}) and any(not same(h, held.get("host", "")) for h in said.get("hosts") or []):
        out.pop("host", None)
    for name, kind in said.get("missing") or []:
        if any(same(name, v) for k, v in held.items() if not k.startswith(OWNERS)):
            continue                                       # about the object itself: "esx08 CPU 사용률"
        for lost in ((kind,) if kind else POINTED):
            out.pop(lost, None)
    return {k: v for k, v in out.items() if v and (not k.startswith(OWNERS) or k[len(OWNERS):] in out)}


OWNERS, OWNERS_KEPT = "of:", 8           # "of:host" beside "host": the names whose answers showed that host, one a line


def owners_of(held: Dict[str, str], kind: str) -> List[str]:
    return [o for o in str(held.get(OWNERS + kind) or "").split("\n") if o]


NOT_NARROWED = "좁히지 않고 이 vCenter 전체에서"           # snapshot_ask.not_narrowed


def is_about(result: Dict[str, Any], named: str) -> bool:
    """Whether the answer is narrowed to `named` and not a list of everything under its name."""
    if NOT_NARROWED in str(result.get("headline") or ""):
        return False                                       # its name is there to say that the list is not of it
    low, short = named.lower(), first_label(named)
    whole = re.compile(rf"(?<![a-z0-9.-]){re.escape(low)}(?![a-z0-9-]|\.\d)") if short == low and low[:1].isdigit() else None
    held = [str(result.get(k) or "").lower() for k in ("resolved_name", "host", "headline")] + [str(result.get("reply") or "").lower()[:300]]
    if whole:                                                       # 10.10.10.8 is not in "10.10.10.80"
        rows = _rows(result)
        return any(whole.search(h) for h in held) or bool(rows) and all(any(whole.search(str(v).lower()) for v in row.values()) for row in rows)
    if any(low in h or re.search(rf"(?<![a-z0-9-]){re.escape(short)}(?![a-z0-9-])", h) for h in held if h):
        return True
    rows = _rows(result)
    return bool(rows) and all(any(low in str(v).lower() for v in row.values()) for row in rows)
