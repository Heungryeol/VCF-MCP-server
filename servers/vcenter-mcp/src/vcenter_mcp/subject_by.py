"""A VM said by its address or its name ("10.0.0.5 VM 스냅샷 있어?", "bvx-testvm01 VM 메모리"; #1195).

The address was dropped without a word and every VM's snapshots, or all 188 VMs, came back. The object is looked up first and the question asked again of it
by its name, with a line on whose it is. The host said by the VM on it ("bvx-testvm01 돌고 있는 호스트 버전") is pointing.host_of_asked's first, and read here where
it is not that one's.

Both read the **whole** sentence against an allow-list (docs/KOREAN-PHRASING-CHECKLIST.md): the object, and one thing its own answer has. A role
("NFS 10.0.0.5"), a condition, a period, a negation, an order or a second object leaves the sentence as it was.
"""
from __future__ import annotations

import re
from typing import NamedTuple, Optional, Tuple

from . import ip_owner, plainask, vm_scope

_VM = r"(?:vms?(?![a-z])|가상\s*머신|게스트)"
_JOSA = r"(?:\s*(?:의|은|는|이|가|에|에는|을|를))?"
_TELL = r"(?:좀\s*)?(?:(?:알려|보여)\s*(?:줘요?|주세요|줄래요?)|(?:확인|조회)\s*(?:해\s*(?:줘요?|주세요))?|궁금해요?)"
# Not "어때": "10.0.0.5 VM 네트워크 어때?" asks whether it is well, and what it is connected to is no answer.
_WHAT = r"(?:얼마(?:야|나\s*(?:돼요?|되나요?|있어요?|남았어요?))?|몇\s*(?:개|기가|GB|코어)?(?:야|예요|인가요|있어요?)?|뭐(?:야|예요|지)|무엇인가요)"
_ANY = r"(?:있어요?|있나요?|있는지|있습니까|없어요?)"
_TAIL = rf"(?:\s*(?:은|는|이|가|을|를|도))?(?:\s*(?:{_WHAT}|{_ANY}))?(?:\s*{_TELL})?\s*[?.!~]*\s*"
_LISTED = r"(?:\s*(?:목록|리스트|현황|정보|상세))?"

# What is asked of the VM, and the sentence its own answer comes to, or the attribute its page is read for (vm_detail.SHORT_ASKS). "전원·이름·OS·상태" are the guest table's (tools._GUEST_ASK).
_OF_A_VM: Tuple[Tuple[str, str], ...] = (
    (rf"스냅\s*[샷샵]{_LISTED}|snapshots?", "VM 스냅샷 있어?"),
    (rf"(?:가상\s*)?디스크(?:\s*(?:크기|용량|사이즈|타입|유형|구성))?{_LISTED}", "VM 디스크 정보"),
    (r"(?:어느|어떤|무슨)\s*(?:esxi?\s*)?(?:호스트|서버|클러스터)에\s*(?:있|올라가\s*있|떠\s*있|돌고\s*있)(?:어요?|나요?|는지|지|습니까)|(?:esxi?\s*)?호스트(?:\s*위치)?", "VM 어느 호스트에 있어?"),
    (r"(?:생성\s*(?:일|날짜|시각)|언제\s*(?:만들었|만들어졌|생성됐|생성되었)(?:어요?|나요?|는지|지))", "VM 생성일"),
    (rf"(?:할당(?:된)?\s*)?(?:메모리|memory)(?:\s*(?:크기|용량|할당량))?{_LISTED}", "memory"),
    (rf"(?:할당(?:된)?\s*)?v?cpu(?:\s*(?:개수|수|할당량|코어))?{_LISTED}", "cpu"),
    (rf"(?:vmware\s*)?(?:tools|툴즈?)(?:\s*(?:버전|상태))?{_LISTED}", "tools"),
    (rf"(?:nic|mac(?:\s*주소)?|네트워크\s*(?:어댑터|카드)){_LISTED}", "nic"),
    (rf"(?:네트워크|포트\s*그룹){_LISTED}", "network"),
    (rf"데이터\s*스토어{_LISTED}", "datastore"),
    (rf"하드웨어(?:\s*버전)?{_LISTED}", "hardware"),
    (rf"(?:사양|스펙|구성|상세){_LISTED}", "VM 상세 정보"),
)
_VM_BY_IP = tuple((re.compile(rf"\s*(?:(?:ip\s*(?:가\s*)?)?{ip_owner._ADDRESS}(?:\s*인)?\s*{_VM}|{_VM}\s*{ip_owner._ADDRESS.replace('?P<ip>', '?P<ip2>')}){_JOSA}\s*(?:{what}){_TAIL}", re.I), said)
                  for what, said in _OF_A_VM)

# "10.50.0.1 VM 켜져 있어?": every VM that is on came. Its page says it first.
_VM_BY_IP += ((re.compile(rf"\s*(?:ip\s*(?:가\s*)?)?{ip_owner._ADDRESS}(?:\s*인)?\s*{_VM}{_JOSA}\s*(?:(?:지금|현재)\s*)?(?:전원\s*(?:이|은)?\s*)?(?:켜져|꺼져)\s*있(?:어요?|나요?|는지|습니까|니)(?:\s*{_TELL})?[\s?.!~]*", re.I), "VM 상세 정보"),)

# "10.50.0.1 스냅샷 있어?": only a VM has snapshots, so the word VM may be missing.
_VM_BY_IP += ((re.compile(rf"\s*(?:ip\s*(?:가\s*)?)?{ip_owner._ADDRESS}{_JOSA}\s*(?:{_OF_A_VM[0][0]}){_TAIL}", re.I), _OF_A_VM[0][1]),)

_NAME = r"(?P<vm>[A-Za-z0-9][A-Za-z0-9_.-]*[A-Za-z0-9])"
# "bvx-testvm01 VM Tools 버전" with no `name`: the word VM read as the collection, and every VM's came. Only what did; the VM's disks, snapshots,
# datastore and network by its name have answers already.
_BY_NAME = ("memory", "cpu", "tools", "nic", "VM 생성일", "VM 상세 정보")
_VM_BY_NAME = tuple((re.compile(rf"\s*{_NAME}{'(?:' if said == 'VM 생성일' else ''}(?:\s*{_VM}|(?<=[A-Za-z0-9])이?라는\s*{_VM}){')?' if said == 'VM 생성일' else ''}{_JOSA}\s*(?:{what}){_TAIL}", re.I), said)
                    for what, said in _OF_A_VM if said in _BY_NAME)

# The host by its VM where pointing.host_of_asked does not read the sentence ("… 메모리 얼마나 남았어?"): taken out, the host was gone from the answer (QA of 09e02bb0).
_ON = r"(?:돌고\s*있는|돌아가는|돌아가고\s*있는|도는|올라가\s*있는|올라간|떠\s*있는|실행\s*(?:중인|되는|되고\s*있는)|구동\s*중인|가동\s*중인|위치한|있는)"
# What is asked of the host. Its connection is host_connection's already ("bvx-testvm01 있는 호스트 연결 끊겼어?").
_OF_A_HOST: Tuple[Tuple[str, str], ...] = (
    (r"(?:esxi?\s*)?(?:버전|빌드)(?:\s*(?:번호|정보))?", "{} 호스트 버전"),
    (r"(?:모델|하드웨어(?:\s*모델)?|제조사|시리얼(?:\s*번호)?)", "{} 호스트 모델"),
    (r"(?:업\s*타임|uptime|가동\s*(?:시간|기간|일수))", "host uptime"),
    (r"(?:cpu|메모리|memory|사양|스펙|상세)?(?:\s*(?:상태(?:\s*(?:어때요?|어떻게\s*돼요?))?|현황|정보))?", "{} 호스트 정보"),
    (r"(?:vmk\d*|vmkernel(?:\s*어댑터)?|vmkernel\s*ip|관리\s*ip(?:\s*주소)?|ip(?:\s*주소)?)(?:\s*(?:정보|목록))?", "{} 호스트 vmk"),
    (r"(?:다른\s*)?vms?(?:\s*(?:목록|리스트))?", "{} 호스트 VM 목록"),
)
_HOST_BY_VM = tuple((re.compile(rf"\s*{_NAME}(?:\s*{_VM})?(?:\s*(?:이|가|은|는))?\s*{_ON}\s*(?P<that>(?:그|저|이)\s*)?(?:esxi?\s*)?호스트(?:\s*(?:의|은|는))?\s*(?:{what}){_TAIL}", re.I), said)
                    for what, said in _OF_A_HOST)

# "10.50.0.1 VM 메모리 큰 순으로", "10.50.0.1 VM 꺼진 것만": one VM, and an order or a pick among many. All 188 came, with no word on the address.
_AS_IF_MANY = re.compile(rf"\s*(?:ip\s*(?:가\s*)?)?{ip_owner._ADDRESS}(?:\s*인)?\s*{_VM}(?:들)?(?:{_JOSA}(?=\s))?\s*(?:중(?:에서?)?\s*)?(?P<how>\S.*?)\s*(?:{_TELL})?[\s?.!~]*", re.I)
_SHOWN_BY = {"memory_GiB": "memory", "cpu_count": "cpu", "used_GB": "VM 디스크 정보", "created": "VM 생성일", "name": "VM 상세 정보"}


def _of_one(text: str, sent: str) -> "Optional[Asked]":
    m = _AS_IF_MANY.fullmatch(text)
    if not m or ip_owner.address(m.group("ip")) is None or sent and sent != m.group("ip"):
        return None
    how = m.group("how")
    column = vm_scope.order(how).partition(" ")[0] if not vm_scope.without_order(how) else ""
    if not column and not re.fullmatch(r"(?:꺼진|켜진|꺼져\s*있는|켜져\s*있는)\s*(?:것|거)(?:들)?(?:만)?", how):
        return None
    return Asked("address", m.group("ip"), _SHOWN_BY.get(column, "VM 상세 정보"), f"VM 한 대라 '{how}' 은(는) 적용하지 않았습니다.")


def creation_date_of(request: str, name: str = "") -> str:
    """The name in "esx09 생성일", "" for any other sentence and for a word that has no shape of a name ("스냅샷 생성일")."""
    text = (request or "").strip()
    text = f"{name.strip()} {text}" if name and name.strip().lower() not in text.lower() else text
    m = next((m for rx, said in _VM_BY_NAME if said == "VM 생성일" for m in [rx.fullmatch(text)] if m), None) if len(text) <= 200 else None
    return m.group("vm") if m and re.search(r"[\d_.-]", m.group("vm")) and ip_owner.address(m.group("vm")) is None else ""


_UPTIME_ONLY = re.compile(rf"\s*(?:(?:의|은|는)\s+)?(?:업\s*타임|uptime|가동\s*(?:시간|기간|일수)){_TAIL}", re.I)


def only_uptime(rest: str) -> bool:
    """What is left of "이 호스트 업타임은?" without its pointer."""
    return bool(_UPTIME_ONLY.fullmatch(rest or ""))


def sizes_of(request: str) -> str:
    """The name in "esx08 VM 메모리", "rainbow-cluster VM CPU": the VMs of a place with those columns, unless a VM has the name; "" for any other sentence."""
    m = next((m for rx, said in _VM_BY_NAME if said in ("memory", "cpu") for m in [rx.fullmatch(request or "")] if m), None) if len(request or "") <= 200 else None
    return beside_vm(request) if m else ""


def beside_vm(request: str) -> str:
    """The name in front of "VM" in "rainbow-cluster VM 메모리", where it is a name by its shape; "" for any other sentence."""
    m = next((m for rx, said in _VM_BY_NAME if said != "VM 생성일" for m in [rx.fullmatch(request or "")] if m), None) if len(request or "") <= 200 else None
    word = m.group("vm") if m else ""
    # "top10 VM CPU", "hot-add VM 메모리": words with the shape of a name.
    return word if re.search(r"[\d_.-]", word) and ip_owner.address(word) is None and not plainask.is_no_name(word) \
        and not re.fullmatch(r"top[-_]?\d+|hot[-_]?(?:add|plug|remove)|esx-?top|\d+(?:v?cpu|[gt]i?b)?", word, re.I) else ""


_ONE_IP = ip_owner._ADDRESS.replace("(?P<ip>", "(?:")
_SEVERAL = re.compile(rf"\s*(?P<ips>{_ONE_IP}(?:\s*(?:,|/|와|과|랑|이랑|하고|및)\s*{_ONE_IP}){{1,9}})\s*(?:인\s*)?{_VM}(?:들)?{_JOSA}(?:\s*(?:전원\s*)?(?:상태|정보|목록|이름))?{_TAIL}", re.I)


def of_several(request: str) -> str:
    """"10.0.0.5, 10.0.0.6 VM 상태": the guest table asked for both, which it reads only behind "IP 가"; "" for any other sentence."""
    m = _SEVERAL.fullmatch(request or "")
    found = re.findall(_ONE_IP, m.group("ips"), re.I) if m else []
    return f"IP 가 {', '.join(found)} 인 VM 상태" if found and all(ip_owner.address(ip) is not None for ip in found) else ""


class Asked(NamedTuple):
    kind: str                                   # "address": the VM with it. "vm": the host it runs on. "name": that VM
    who: str
    again: str                                  # the question, a key of SHORT_ASKS or "host uptime"; "{}" in it is the object's name, without it the name goes beside
    aside: str = ""                             # what of the sentence one VM has no use for


def asked(request: str, name: str = "") -> Optional[Asked]:
    """Whose object the whole sentence means and what it asks of it, or None. `name`: nothing, or the address or the VM of the sentence -- an
    address only in `name` is put in front ("VM 스냅샷 있어?" + name=10.0.0.5)."""
    text, sent = (request or "").strip(), (name or "").strip()
    if not text or len(text) > 200:
        return None
    for rx, again in _HOST_BY_VM:
        m = rx.fullmatch(text)
        if m and m.group("that") and ip_owner.address(m.group("vm")) is None:
            return Asked("vm", m.group("vm"), again)       # whatever host the model put in `name` for "그 호스트"
    if sent and sent.lower() not in text.lower():
        if ip_owner.address(sent) is None:
            return None
        # Only a VM has snapshots; "데이터스토어 목록" beside an address may mean a file server's.
        text = f"{sent} VM {text}" if re.match(r"스냅\s*[샷샵]", text) else f"{sent} {text}"
    for rx, again in _VM_BY_IP:
        m = rx.fullmatch(text)
        if m:
            ip = m.group("ip") or m.groupdict().get("ip2")
            return None if ip_owner.address(ip) is None or sent and sent != ip else Asked("address", ip, again)
    one = _of_one(text, sent)
    if one is not None:
        return one
    for rx, again in _HOST_BY_VM:
        m = rx.fullmatch(text)
        if m:
            vm = m.group("vm")
            return Asked("vm", vm, again) if (not sent or sent.lower() == vm.lower()) and ip_owner.address(vm) is None else None
    for rx, again in _VM_BY_NAME if not sent else ():
        m = rx.fullmatch(text)
        if m:
            return Asked("name", m.group("vm"), again) if ip_owner.address(m.group("vm")) is None else None
    return None
