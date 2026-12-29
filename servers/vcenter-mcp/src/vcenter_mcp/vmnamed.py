"""The VM a sentence names, told by the inventory and not by the look of a word (#1170 Q-1).

"bvx-mcp VM 상태 알려줘" with no `name` listed fifteen of 134 VMs, bvx-mcp not among them: the word VM reads as the
collection, so no name was lifted beside it. Lifting every hyphenated token there would take "non-prod VM 상태" for a VM,
and a VM called "web" has no shape at all. So the names are the inventory's own, looked for in the sentence.

An allow-list (docs/KOREAN-PHRASING-CHECKLIST.md, principle 1): beside the names, only words that ask for the state or for
what a VM's own page shows (_ASKED). Any other word -- a condition, a negation, another object -- keeps the answer the
sentence had.
"""
from __future__ import annotations

import re
from typing import List, NamedTuple, Optional, Sequence, Set, Tuple

from .turn_memory import _NAME_TOKEN, _NOT_A_NAME, _POLICY_TOKEN

_VM_WORD = re.compile(r"(?<![A-Za-z0-9_.-])vms?(?![A-Za-z0-9_-])|가상\s*머신|virtual\s+machines?", re.I)
_PARTICLE = r"(?:은|는|이|가|을|를|의|도|만|과|와|랑|이랑|하고)"
# What a VM's own page shows and the table of several VMs (name, power, CPU, memory) does not.
_ATTRIBUTE = re.compile(r"(?:디스크|disks?|ip|아이피|주소|os|운영\s*체제|네트워크|network|데이터스토어|datastore|tools|툴즈?|개수|크기|용량|address)"
                        + _PARTICLE + r"?", re.I)
# Not 켜진/꺼진: "꺼진 web VM 있어?" asks which of the VMs are off, and a VM called web that is on was the answer.
_ASKED = re.compile(
    r"(?:상태|현황|정보|상세|전원|살아|켜져|꺼져|정상|cpu|씨피유|메모리|memory|ram|vmware|status|state|info|details?|power)" + _PARTICLE + r"?"
    r"|" + _ATTRIBUTE.pattern +
    r"|(?:어때|어떤|어떻|알려|알고|보여|확인|조회|말해|체크|봐|켜졌|꺼졌|있|정상|괜찮|살아|돌고|궁금|뭐|무엇|몇|싶)[가-힣]*"
    r"|좀|지금|현재|그럼|혹시|우리|저희|해당|요|거|것|및|그리고|랑|이랑|과|와|하고|의|은|는|이|가|을|를|도"
    r"|what|is|are|the|of|show|me|get|check|for|and|on|off|up|down|running|please|its|how|tell|about", re.I)
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*|[가-힣]+")

# Letters and digits that name an operating system, a version or a rule, not a machine: "RHEL9 VM 상태" asks for a kind of
# VM. For the claim "there is none" only -- a VM of that very name is still found.
_A_KIND = re.compile(r"(?:rhel|centos|ubuntu|debian|rocky|alma|suse|sles|ol|photon|win(?:dows|server)?|server|esxi?|vsphere|vcf|nsx|vcenter|vmx|hw"
                     r"|gen|ipv|sql|mssql|oracle|java|k8s|python|tls|ssl|raid|nfs|vmfs|vsan|office|m|q|p|v|sr|kb|cve|inc|vlan|vmnic|vmk|x|u|r|a|h"
                     r"|t|l|gpu|cpu|top)[-_.]?\d[\w.-]*"
                     r"|(?:non|high|low|pre|post|re|self|multi|out|up|over|under|all|in|on|off|end)-[a-z-]+", re.I)


class Named(NamedTuple):
    """`found`: the inventory's names the sentence carries, in order. `absent`: words shaped like a name that no VM has.
    `known`: False when some other word is left, so the sentence is no plain question about them. `attribute`: it asks for
    something only a VM's own page shows."""
    found: List[str]
    absent: List[str]
    known: bool
    attribute: bool = False


def _left(text: str) -> List[str]:
    """The tokens that are none of the question's words."""
    out = []
    for raw in _TOKEN.findall(_VM_WORD.sub(" ", text)):
        token = raw.rstrip(".-_")
        if token and not _ASKED.fullmatch(token):
            out.append(token)
    return out


# "켜진 VM 상태" sorts the VMs by power, and "power off web-01 vm" is an order: neither asks about one VM's state, whatever the
# inventory holds, and the second must reach the answer that says nothing was switched.
_NOT_ABOUT_ONE = re.compile(r"(?<![가-힣])(?:켜진|꺼진)(?![가-힣])|(?<![A-Za-z])power\s+(?:off|on)(?![A-Za-z])", re.I)


def may_name_one(request: str) -> bool:
    """Whether the inventory is worth reading for this sentence: the VM word, and one to six words nobody knows."""
    text = request or ""
    return not _NOT_ABOUT_ONE.search(text) and len(text) <= 200 and bool(_VM_WORD.search(text)) and 1 <= len(_left(text)) <= 6


def _aliases(name: str) -> List[str]:
    """What a user types for `name`: itself, without its folder tag ("[260905] esx09a-esx-06a"), its first DNS label."""
    out = [name]
    bare = re.sub(r"^\[[^\]]*\]\s*", "", name)
    if bare and bare != name:
        out.append(bare)
    label = bare.split(".", 1)[0]
    if label != bare and re.search(r"[A-Za-z]", label):
        out.append(label)
    return out


def _answering(names: Sequence[str], wanted: str) -> Set[str]:
    """Every inventory name `wanted` may stand for: as written, else in another case, else by an alias or as an FQDN whose first
    label is the name."""
    want = (wanted or "").strip()
    if not want:
        return set()
    if want in names:
        return {want}
    low = want.lower()
    for hit in ({n for n in names if n.lower() == low},
                {n for n in names if low in (a.lower() for a in _aliases(n)[1:])},
                {n for n in names if "." in low and low.split(".", 1)[0] == n.lower()}):
        if hit:
            return hit
    return set()


def resolve(names: Sequence[str], wanted: str) -> str:
    """The one inventory name `wanted` stands for; "" when none, or when two different names answer to it."""
    hit = _answering(names, wanted)
    return next(iter(hit)) if len(hit) == 1 else ""


def _spans(names: Sequence[str], text: str) -> List[Tuple[int, int, str]]:
    """Where the sentence writes a name whole: "vm-01" not inside "vm-010", "web" not inside "web-01"; a Korean particle
    may follow. The longest of two that overlap."""
    low = text.lower()
    hits = []
    for name in set(names):
        key = name.strip().lower()
        if len(key) < 2 or _ASKED.fullmatch(key) or _VM_WORD.fullmatch(key):
            continue
        at = low.find(key)
        while at >= 0:
            end = at + len(key)
            before, after = low[at - 1:at], low[end:]
            glued = (re.match(r"[a-z0-9_.\-가-힣]" if re.match(r"[가-힣]", key) else r"[a-z0-9_.-]", before)
                     or re.match(rf"(?!{_PARTICLE}(?![가-힣]))[가-힣]" if re.search(r"[가-힣]$", key) else r"[a-z0-9_-]|\.[a-z0-9]", after))
            if not glued:
                hits.append((at, end, name))
            at = low.find(key, at + 1)
    # App-1 and app-1 are two VMs: "APP-1" is neither's spelling, and taking the first of a set answered with either one. The
    # name as written wins; with none, the word is left for read(), which does not say that it is missing either.
    exact = {h[:2] for h in hits if h[2] == text[h[0]:h[1]]}
    several = {at for at in {h[:2] for h in hits} if len({h[2] for h in hits if h[:2] == at}) > 1}
    hits = [h for h in hits if (h[2] == text[h[0]:h[1]] if h[:2] in exact else h[:2] not in several)]
    hits.sort(key=lambda h: h[0] - h[1])
    kept: List[Tuple[int, int, str]] = []
    for h in hits:
        if all(h[1] <= k[0] or h[0] >= k[1] for k in kept):
            kept.append(h)
    return sorted(kept)


def _head(name: str) -> str:
    """The name up to its first separator, lowered: "bvx" of "bvx-testvm01"; "" when it has none."""
    found = re.match(r"([A-Za-z0-9]+)[-_.]", re.sub(r"^\[[^\]]*\]\s*", "", name))
    return found.group(1).lower() if found else ""


def claimable(names: Sequence[str], token: str) -> bool:
    """Whether "no VM has this name" may be said of `token`: it has a separator and a digit, and starts as a VM here does.

    An allow-list, since a wrong "없습니다" is worse than the list main gives: by its look alone, "prod-pool", "turned-off",
    "postgres16" and "web-tier" were all VMs that are not there. A managed object id ("vm-1001") is no name.
    """
    return (bool(re.search(r"[-_.]", token) and re.search(r"\d", token)) and shaped(token)
            and not re.fullmatch(r"vm-\d+", token, re.I) and _head(token) in {_head(n) for n in names} - {""})


def lone(request: str) -> str:
    """The one word shaped like a name in a sentence of known words, or "": what to look up when no inventory was read."""
    left = _left(request or "")
    return left[0] if len(left) == 1 and shaped(left[0]) else ""


def shaped(token: str) -> bool:
    """Shaped like a machine's name: a separator between ASCII parts, or letters with digits. Not a kind of VM."""
    if token.lower() in _NOT_A_NAME or _POLICY_TOKEN.match(token) or _A_KIND.fullmatch(token):
        return False
    return bool(_NAME_TOKEN.match(token) or re.fullmatch(r"(?=.*\d)[A-Za-z]{2}[A-Za-z0-9_]*", token))


def read(names: Sequence[str], request: str) -> Named:
    text = request or ""
    found: List[Tuple[int, str]] = []
    rest = text
    for start, end, name in _spans(names, text):
        found.append((start, name))
        rest = rest[:start] + " " * (end - start) + rest[end:]
    absent, known = [], True
    for token in _left(rest):
        hit = resolve(names, token)
        if hit:
            found.append((text.find(token), hit))
        elif not _answering(names, token) and claimable(names, token):
            absent.append(token)
        else:
            known = False
    ordered = list(dict.fromkeys(name for _at, name in sorted(found)))
    asked = any(_ATTRIBUTE.fullmatch(t) for t in _TOKEN.findall(_VM_WORD.sub(" ", rest)))
    return Named(ordered, list(dict.fromkeys(absent)), known, asked)


def near(names: Sequence[str], wanted: str) -> Optional[int]:
    """How many VMs carry `wanted` inside their name."""
    low = (wanted or "").lower()
    return sum(1 for n in names if low and low in n.lower())


# ---- the VM of a sentence no read was found for ----
# What an attribute is called there, by its key of vm_detail.SHORT_ASKS. Taken out before the words are judged: "vCPU 수", "MAC 주소".
_PAGE_ATTRIBUTE = {
    "mac": r"(?<![a-z])mac(?:\s*(?:address|주소))?(?![a-z])|맥\s*주소", "ip": r"(?<![a-z])ip(?:\s*(?:address|주소))?(?![a-z])|아이피(?:\s*주소)?",
    "os": r"(?:게스트\s*|guest\s*)?(?:(?<![a-z])os(?![a-z])|운영\s*체제)", "tools": r"(?:vmware\s*)?(?:(?<![a-z])tools|툴즈|툴)(?:\s*(?:상태|버전))?",
    "nic": r"(?<![a-z])nics?(?![a-z])|네트워크\s*어댑터", "cpu": r"(?<![a-z])v?cpu(?:\s*(?:개수|수))?(?![a-z가-힣])", "memory": r"메모리(?:\s*(?:용량|크기))?",
    "hardware": r"하드웨어\s*버전"}


# "bvx-testvm01 off", "IP down": an order or a report of trouble, which the page's "켜짐" does not answer. _ASKED lets them by for "is it on".
_SWITCHED = re.compile(r"(?<![A-Za-z0-9_.-])(?:on|off|down|power\s+up)(?![A-Za-z0-9_-])", re.I)


def asked_of_one(names: Sequence[str], request: str, name: str = "") -> Optional[Tuple[str, str]]:
    """(the VM, the attribute asked of it or "") for a sentence of one VM's own name, whole, and nothing but words that ask for what its page
    shows: "bvx-mcp IP", "bvx-mcp 의 OS 는?", the name alone. None with any other word in it ("IP 바꿔줘", "이벤트", "말고", a second name)."""
    text, sent = request or "", (name or "").strip()
    if len(text) > 200 or _NOT_ABOUT_ONE.search(text):
        return None
    if sent and sent.lower() not in text.lower():
        text = f"{sent} {text}"
    spans = _spans(names, text)
    if len({n for _a, _b, n in spans}) != 1 or sent and sent.lower() != spans[0][2].lower():
        return None
    for start, end, _n in spans:
        text = text[:start] + " " * (end - start) + text[end:]
    if _SWITCHED.search(text):
        return None
    asked = []
    for key, words in _PAGE_ATTRIBUTE.items():
        text, times = re.subn(words, " ", text, flags=re.I)
        asked += [key] * bool(times)
    if _left(text):
        return None
    return spans[0][2], asked[0] if len(asked) == 1 else ""


# ---- a VM that is called like a host ("esx09-holodeck-911b": a nested ESXi runs in it) ----
# Beside _ASKED, what is asked of one VM. An allow-list: "말고", "에 있는", "호스트", an order or a second name leaves the sentence as it was.
_OF_ONE = re.compile(r"(?:스냅\s*샷|스냅|샷|snapshots?|사양|스펙|specs?|자세히|자세한|상세히|세부|상세\s*정보|상세정보|전부|모두|전체|개|개야|vcpu|vm)" + _PARTICLE + r"?", re.I)
_LISTED = re.compile(r"(?:목록|리스트|list)" + _PARTICLE + r"?", re.I)
_NETWORK = re.compile(r"네트워크|network", re.I)
_DATASTORE = re.compile(r"데이터스토어|datastore", re.I)
_PRODUCT = ("esx", "esxi")               # said alone it is the product, whatever a VM is called
_SNAPSHOT = re.compile(r"스냅\s*샷|snapshot", re.I)


def host_like_asked(request: str, name: str = "") -> str:
    """The sentence, with `name` in front where it is not in it, when some word of it looks like a host's and the inventory is worth reading to
    see whose it is; else ""."""
    text, sent = (request or "").strip(), (name or "").strip()
    if sent and sent.lower() not in text.lower():
        text = f"{sent} {text}"
    if len(text) > 200 or "esx" not in text.lower() or _NOT_ABOUT_ONE.search(text):
        return ""
    # A name may be of three words ("[260905] esx09a-esx-07a"); more that nobody knows is another question.
    unknown = unknown_in(text)
    return text if len(unknown) <= 3 and any("esx" in t.lower() and t.lower() not in _PRODUCT for t in unknown) else ""


def unknown_in(text: str) -> List[str]:
    """The words that are not what is asked of a VM: its name, or anything else."""
    return [t for t in _left(text) if not _asks_of_one(t, text)]


def _asks_of_one(token: str, text: str) -> bool:
    return bool(_OF_ONE.fullmatch(token) or _LISTED.fullmatch(token) and _SNAPSHOT.search(text))


def called_like_a_host(names: Sequence[str], text: str, name: str = "") -> str:
    """The one VM whose whole name `text` (host_like_asked) has, with nothing else in it but what is asked of a VM; "" for any other. Whether a
    host has the name as well is the caller's to see."""
    spans = _spans(names, text)
    if len({vm for _start, _end, vm in spans}) != 1:
        return ""
    vm, rest = spans[0][2], text
    for start, end, _vm in spans:
        rest = rest[:start] + " " * (end - start) + rest[end:]
    if "esx" not in vm.lower() or unknown_in(rest):
        return ""
    if list(names).count(vm) > 1:
        return ""                        # two VMs of the one name: a page of either would not say that there is another
    if _DATASTORE.search(rest):
        return ""                        # "… 데이터스토어" with the name sent was that VM's row, and as a VM's name it lists every VM
    if not _TOKEN.fullmatch(vm) and _NETWORK.search(rest):
        return ""                        # the reader of one VM's networks takes a name of one word: "[260905] esx09a-esx-07a VM 네트워크" lost them
    return vm if not name.strip() or resolve(names, name) == vm else ""
