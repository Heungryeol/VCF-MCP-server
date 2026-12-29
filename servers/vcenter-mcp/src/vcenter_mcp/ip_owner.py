"""Whose address is it: "192.168.201.8 업타임", "192.168.201.59 는 어떤 VM이야?" (admin, 2026-12-24).

The address was dropped without a word: the first gave every host's uptime, the second all 129 VMs. The admin's words for the answer:
look at the hosts' vmk addresses and the VMs' alike; a host with its name, the vmk, the address, the uptime, then CPU and memory; a VM
with its name, the address, the uptime, then CPU and memory; and when nothing has it, that no host and no VM was found.

- `asked` is an allow-list of the **whole** sentence (docs/KOREAN-PHRASING-CHECKLIST.md): one address and one of the two questions. A word it
  does not know -- a role ("VIP", "NFS", "게이트웨이"), a period, a comparison, "말고", a second address, a block -- leaves the sentence as it was.
  The gateway asks the same function, so both read a sentence alike.
- Hosts and VMs come in one PropertyCollector call. **Every** address is read, not the one Tools calls primary: a second NIC's was "not
  found" in the guest table.
- What was not read is counted and said beside "not found": a VM whose Tools reports nothing may well have the address.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .vm_conditions import keeps_templates

Row = Dict[str, Any]

HOST_PROPS = ["name", "config.network.vnic", "summary.quickStats", "summary.hardware", "runtime.connectionState", "runtime.powerState",
              "runtime.bootTime"]
VM_PROPS = ["name", "guest.net", "guest.ipAddress", "guest.hostName", "guest.toolsRunningStatus", "summary.quickStats", "summary.config.memorySizeMB",
            "runtime.powerState", "runtime.connectionState", "runtime.bootTime", "runtime.maxCpuUsage", "runtime.host", "config.template"]

# ------------------------------------------------------------------ the sentence
_V4 = r"(?:\d{1,3}\.){3}\d{1,3}"
_V6 = r"(?=[0-9a-f:.]*:[0-9a-f.]*:)[0-9a-f:]+(?:\d{1,3}(?:\.\d{1,3}){3})?"
_ADDRESS = rf"(?P<ip>(?<![a-z0-9_.:/-])(?:{_V4}|{_V6})(?![a-z0-9_:/~-]|\.\w))"
_END = r"\s*[?.!~]*\s*"
_HOST_WORD = r"(?:(?:esxi?\s*)?(?:호스트|서버)|esxi?|hosts?)"
_VM_WORD = r"(?:vms?|가상\s*머신)"
_KIND = rf"(?:{_HOST_WORD}|{_VM_WORD}|장비)"
_IP_WORD = r"(?:ip(?:\s*주소)?|아이피(?:\s*주소)?|주소)"
_JOSA = r"(?:\s*(?:은|는|이|가|의|을|를))?"
_NOW = r"(?:\s*(?:현재|지금))?"
_TELL = r"(?:좀\s*)?(?:(?:알려|보여|찾아)\s*(?:줘요?|주세요|줄래요?)|(?:확인|조회)\s*(?:해\s*(?:줘요?|주세요|줄래요?))?|궁금해요?)"
_IS_IT = r"(?:이?(?:야|에요|예요|지요?|죠|니|냐)|인가요?|입니까|일까요?|인지(?:\s*" + _TELL + r")?)"
_THIS = rf"(?:\s*(?:이\s*)?{_IP_WORD})?"
# An address in front, its kind on either side of it, and where the call's `name` had it, the pointer it came in for.
_VMK = r"(?:vmk\d*|vmkernel)"
_WHO = rf"(?:(?:{_KIND}|{_VMK})\s*)?(?:{_IP_WORD}\s*(?:가|이)?\s*)?{_ADDRESS}(?:\s*(?:이\s*)?{_IP_WORD})?{_JOSA}(?:\s*인)?(?:\s*{_KIND}{_JOSA})?{_NOW}"
_UPTIME = r"(?:업\s*타임|up\s*time|가동\s*(?:시간|기간|일수)|(?:켜진|구동)\s*(?:시간|기간))"
_HOW_LONG = r"(?:얼마나?|며칠|몇\s*(?:일|시간))"
_AMOUNT = rf"{_HOW_LONG}(?:\s*(?:째|동안|이나|정도))?"
_RUNNING = (r"(?:(?:켜져|떠|살아)\s*있(?:었어요?|어요?|는지|나요?|었나요?|었지|지|습니까|었습니까)|켜(?:진|졌)\s*(?:거야|건가요?|어요?|나요?)"
            r"|(?:가동|구동|동작|실행)\s*(?:중(?:이야|인가요?|인지)|됐어요?|되고\s*있어요?|했어요?|하고\s*있어요?)|돌고\s*있(?:어요?|나요?|는지)|돌았어요?)")
_BOOTED = r"(?:(?:재?부팅|리부팅|재시작|리부트)\s*(?:(?:했|됐|되었|하였|한\s*거|된\s*거)(?:어요?|나요?|지요?|는지|습니까|니|야)?|한\s*건가요?|된\s*건가요?)?|켜졌(?:어요?|나요?|지요?|는지|습니까|니)|켜진\s*(?:거야|건가요?|건지))"
# What the answer has: several of them in one sentence are one question. The name alone is asked too ("<IP> 호스트명 알려줘"); CPU or memory
# alone is Operations' metric. "<IP> VM hostname" is the guest table's column.
_USAGE = r"(?:(?:v?cpu|씨피유|메모리|memory|mem)(?:\s*(?:사용(?:량|률)|usage))?)"
_ITS_NAME = r"(?:호스트\s*(?:명|이름|네임)|host\s*name|vm\s*이름|이름)"
_AND = r"\s*(?:이?랑|하고|및|와|과|,|/|·|그리고)?\s*"
_ASK_FOR = rf"(?:\s*(?:은|는|이|가|을|를|도|좀))?(?:\s*(?:{_TELL}|뭐{_IS_IT}|어때|얼마(?:야|나\s*돼)))?"
_UPTIME_ASKED = tuple(re.compile(shape + _END, re.I) for shape in (
    rf"{_WHO}\s*(?:(?:{_USAGE}|{_ITS_NAME}){_AND}){{0,3}}{_UPTIME}(?:{_AND}(?:{_USAGE}|{_ITS_NAME})){{1,3}}{_ASK_FOR}",
    rf"{_WHO}\s*(?:(?:{_USAGE}|{_ITS_NAME}){_AND}){{1,3}}{_UPTIME}{_ASK_FOR}",
    rf"{_ADDRESS}{_THIS}{_JOSA}\s*(?:(?:{_HOST_WORD}|{_VMK})\s*(?:의\s*)?)?{_ITS_NAME}(?:(?:이|가|은|는|을|를))?\s*(?:{_TELL}|뭐{_IS_IT}|무엇{_IS_IT})?",
    rf"{_WHO}\s*{_UPTIME}(?:\s*시간)?(?:\s*(?:은|는|이|가|을|를|좀))?(?:\s*(?:{_TELL}|{_AMOUNT}\s*(?:야|이야|예요|인가요?|인지|돼요?|됐어요?|되나요?|됐나요?|되었어요?)?|"
    rf"어떻게\s*(?:돼요?|되나요?)|뭐야|어때))?(?:\s*{_TELL})?",
    rf"{_WHO}\s*(?:{_AMOUNT}\s*(?:오래\s*)?{_RUNNING}|(?:언제\s*(?:부터\s*{_RUNNING}|(?:마지막(?:으로)?\s*)?{_BOOTED})|마지막(?:으로)?\s*(?:언제\s*)?{_BOOTED}(?:\s*(?:은|이)?\s*언제\s*{_IS_IT})?))(?:\s*{_TELL})?",
    rf"{_WHO}\s*(?:켜진|(?:재?부팅|재시작)\s*(?:한|된))\s*지\s*{_AMOUNT}(?:\s*(?:돼요?|됐어요?|되나요?|됐나요?|되었어요?|됐지|됐는지|야|이야))?(?:\s*{_TELL})?",
    rf"{_WHO}\s*(?:마지막\s*)?(?:재?부팅|재시작|켜진)\s*(?:한|된)?\s*(?:시각|시점|일시|날짜)(?:\s*(?:은|는|이|을|를))?(?:\s*(?:{_TELL}|언제{_IS_IT}|뭐야))?",
    rf"(?:(?:show|tell)\s+(?:me\s+)?|what(?:'s|\s+is)\s+)?(?:the\s+)?uptime\s+(?:of|for)\s+(?:(?:the\s+)?(?:host|vm|server)\s+)?{_ADDRESS}",
    rf"(?:(?:show|tell)\s+(?:me\s+)?|what(?:'s|\s+is)\s+)(?:the\s+)?{_ADDRESS}(?:'s)?\s+uptime",
    rf"how\s+long\s+has\s+(?:(?:the\s+)?(?:host|vm|server)\s+)?{_ADDRESS}\s+been\s+(?:up|on|running)",
    rf"when\s+(?:was|did)\s+(?:(?:the\s+)?(?:host|vm|server)\s+)?{_ADDRESS}\s+(?:last\s+)?(?:boot(?:ed)?|reboot(?:ed)?|restart(?:ed)?)",
))
_WHICH = r"(?:어떤|무슨|어느)"
_USE_IT = (r"(?:써요?|쓰(?:나요?|니|는지|고\s*있(?:어요?|나요?|는지|습니까))|사용\s*(?:해요?|하나요?|하는지|중(?:이야|인가요?|인지)|하고\s*있(?:어요?|나요?|는지)))")
_SAID_AS = rf"(?:(?:{_IP_WORD}|{_VMK})\s*(?:가|이|는)?\s*)?"
_FIND = rf"(?:(?:{_TELL}|(?:뭐|누구){_IS_IT}|있(?:어요?|나요?|는지(?:\s*{_TELL})?|습니까)|누구(?:의\s*것)?{_IS_IT}))"
_ONE = rf"(?:{_KIND}|장비|것|거|게|건)"
_OWNER_ASKED = tuple(re.compile(shape + _END, re.I) for shape in (
    # "IP 가 10.9.9.9 인 VM 찾아줘": the guest table has the one address Tools calls primary, and said "찾지 못했습니다" of a host's vmk. Only with
    # a word that asks: "IP 가 10.2.0.2 인 VM" alone is the gateway's own question for the table (the members of an Avi pool).
    rf"{_IP_WORD}\s*(?:가|이|는|은|:)?\s*{_ADDRESS}\s*(?:인|을\s*(?:쓰는|가진)|를\s*(?:쓰는|가진)|쓰는|가진|사용\s*(?:하는|중인))\s*{_ONE}(?:\s*(?:목록|리스트))?(?:\s*(?:을|를|이|은|는))?\s*{_FIND}",
    rf"{_ADDRESS}\s*{_IP_WORD}?\s*(?:을|를)?\s*(?:쓰는|가진|사용\s*(?:하는|중인))\s*{_ONE}(?:\s*(?:목록|리스트))?(?:\s*(?:을|를|이|은|는))?\s*{_FIND}",
    rf"{_ADDRESS}\s*{_IP_WORD}?\s*(?:을|를)?\s*(?:쓰는|가진|사용\s*(?:하는|중인))\s*{_HOST_WORD}\s*(?:는|은)?",
    rf"(?:{_IP_WORD}\s*(?:가|이)?\s*)?{_ADDRESS}\s*인\s*{_KIND}\s*(?:의\s*)?이름(?:\s*(?:이|은|을|를))?\s*{_FIND}",
    rf"{_ADDRESS}{_THIS}{_JOSA}\s*{_WHICH}\s*{_KIND}\s*(?:이고|이며|이랑)\s*,?\s*{_UPTIME}{_ASK_FOR}",
    rf"{_ADDRESS}{_THIS}{_JOSA}\s*{_KIND}\s*{_IS_IT}(?:\s*[?,]?\s*(?:아니면\s*|또는\s*)?{_KIND}\s*{_IS_IT})?",
    rf"{_VM_WORD}\s*(?:의\s*)?{_IP_WORD}\s*(?:가|이)?\s*{_ADDRESS}\s*(?:인\s*(?:것|거))?\s*{_FIND}",
    rf"{_ADDRESS}{_THIS}{_JOSA}\s*{_WHICH}\s*{_HOST_WORD}\s*(?:에|에서|위에)\s*(?:있|돌고\s*있|돌아가고\s*있|떠\s*있|올라가\s*있)(?:어요?|나요?|지|는지(?:\s*{_TELL})?|습니까)",
    rf"{_ADDRESS}{_THIS}{_JOSA}\s*{_KIND}\s*(?:인지|이냐)\s*{_KIND}\s*(?:인지|이냐)(?:\s*{_TELL})?",
    rf"{_SAID_AS}{_ADDRESS}{_THIS}{_JOSA}\s*{_WHICH}\s*(?:{_KIND}|장비|{_KIND}\s*의\s*{_IP_WORD}|{_IP_WORD})\s*(?:{_IS_IT}|{_TELL})?",
    rf"{_SAID_AS}{_ADDRESS}{_THIS}{_JOSA}\s*(?:뭐|무엇|누구(?:\s*(?:꺼|거|{_IP_WORD}))?)\s*{_IS_IT}",
    rf"{_ADDRESS}{_THIS}\s*(?:을|를|은|는)?\s*(?:{_WHICH}\s*{_KIND}\s*(?:이|가)|누가)\s*{_USE_IT}(?:\s*{_TELL})?",
    rf"{_ADDRESS}\s*(?:이|가)?\s*{_IP_WORD}인\s*{_KIND}(?:\s*(?:을|를|이|은))?\s*(?:{_TELL}|(?:뭐|누구){_IS_IT})?",
    rf"{_ADDRESS}{_THIS}\s*(?:을|를)?\s*(?:쓰는|사용\s*하는|사용\s*중인|가진)\s*(?:거|게|것|건|{_KIND})\s*(?:이|은|가)?\s*(?:뭐|누구|무엇|{_WHICH}\s*(?:거|{_KIND}))\s*{_IS_IT}",
    rf"{_ADDRESS}\s*{_VM_WORD}\s*(?:이|은|는)?\s*(?:뭐|누구)\s*{_IS_IT}",
    rf"{_WHICH}\s*{_KIND}\s*(?:이|가)?\s*{_ADDRESS}{_THIS}\s*(?:(?:을|를)?\s*{_USE_IT}|{_IS_IT})",
    rf"(?:which|what)\s+(?:vm|host)\s+(?:is|has|uses|is\s+using|owns)\s+(?:(?:the\s+)?ip\s+(?:address\s+)?)?{_ADDRESS}",
    rf"(?:who|what)\s+is\s+{_ADDRESS}",
))
# "10.0.0.21 에 있는 VM 보여줘": the VMs on the host with that address (12-24). Asked by a host's name the sentence had its answer; by the
# address it listed every VM. A role in front ("vCenter", "VIP", "NFS", "DNS") is outside the list, a host's is in it. Columns ("VM 아이피 목록",
# "VM 메모리 큰 순") are not: by the host's name they are not narrowed either.
_ON_IT = (r"(?:에(?:는|서)?|(?:의\s*)?위(?:의|에)?|의)?(?:\s*(?:(?:올라가?|배치(?:되어|돼)?|떠|들어)\s*)?(?:있는|간|된)|\s*(?:올라간|올라가\s*있는|배치된|속한|실린)"
          r"|\s*(?:돌고\s*있는|도는|돌아가는|(?:실행|가동|구동|동작)(?:되는|\s*중인|되고\s*있는)))?")
_ON_A_HOST = tuple(re.compile(shape + _END, re.I) for shape in (
    rf"{_ADDRESS}\s*{_VM_WORD}\s*(?:들)?\s*(?:목록|리스트)(?:\s*(?:을|를))?(?:\s*(?:전부|모두|다))?(?:\s*{_TELL})?",
    rf"(?:(?:관리|mgmt|management|{_VMK}|호스트)\s*(?:용\s*)?)?{_IP_WORD}\s*(?:가|이)?\s*{_ADDRESS}\s*인\s*{_HOST_WORD}\s*(?:에\s*있는|에서\s*(?:도는|돌고\s*있는)|에\s*올라간|위의|의)?\s*{_VM_WORD}\s*(?:들)?(?:\s*(?:목록|리스트))?"
    rf"(?:\s*(?:을|를|은|는))?(?:\s*(?:전부|모두|다))?(?:\s*(?:{_TELL}|뭐{_IS_IT}|뭐\s*있어요?))?",
    rf"(?:{_HOST_WORD}\s*)?{_ADDRESS}(?:\s*{_IP_WORD})?(?:\s*(?:인\s*)?{_HOST_WORD})?\s*(?P<on>{_ON_IT})\s*(?:(?:모든|전체)\s*)?(?:(?:전원\s*(?:이\s*)?)?(?P<power>안\s*(?:켜진|꺼진)|꺼진|켜진|꺼져\s*있는|켜져\s*있는)\s*)?"
    rf"{_VM_WORD}\s*(?:들)?(?:\s*(?:목록|리스트|이름|상태|현황))?(?:\s*(?:을|를|은|는|이|가))?(?:\s*(?:전부|모두|다|싹))?(?:\s*(?:{_TELL}|(?:뭐|무엇|누구){_IS_IT}|(?:뭐|뭐가|어떤\s*게)?\s*있(?:어요?|나요?|지|는지(?:\s*{_TELL})?|습니까)|"
    rf"(?P<count>(?:몇\s*(?:대|개)|개수|대수|수)(?:\s*(?:가|는|를|나|이나))?(?:\s*(?:{_IS_IT}|있(?:어요?|나요?|지|는지(?:\s*{_TELL})?|습니까)|{_TELL}|돼요?|얼마(?:야|나\s*돼))?)?)))?",
    rf"(?:{_HOST_WORD}\s*)?{_ADDRESS}(?:\s*{_HOST_WORD})?\s*(?:에|에는|에서|에서는|은|는|위에)\s*(?:{_WHICH}|무엇|뭔)\s*{_VM_WORD}\s*(?:들)?\s*(?:이|가)?\s*(?:있|돌고\s*있|돌아가고\s*있|떠\s*있|올라가\s*있|실행\s*중이)"
    r"(?:어요?|나요?|지|는지|습니까|야)",
    rf"(?:(?:show|list)\s+(?:me\s+)?(?:all\s+)?(?:the\s+)?|(?:which|what)\s+)?vms\s+(?:(?:are\s+)?(?:running\s+)?on|of)\s+(?:(?:the\s+)?host\s+)?{_ADDRESS}",
))
_POINTED = re.compile(rf"(?:이|그|해당)\s*(?={_KIND}|{_IP_WORD})", re.I)
_LEAD = re.compile(r"\s*(?:(?:그럼|그러면|그리고|혹시|근데|그런데|그래서|지금|현재|아|음|자)\s*,?\s+){0,2}", re.I)
_QUOTED = re.compile(rf"([\"'`‘’“”])({_V4}|{_V6})[\"'`‘’“”]", re.I)
_BARE = re.compile(rf"(?:{_KIND}\s*)?{_ADDRESS}(?:\s*{_KIND})?", re.I)


def _plain(text: str) -> str:
    # "10.9.8.07" is 10.9.8.7 to the person who wrote it; ipaddress refuses a leading zero (#1076).
    return text if ":" in text else re.sub(r"(?<!\d)0+(?=\d)", "", text)


def address(text: str) -> Optional[Any]:
    """The address as an ipaddress object, or None for one that is none ("999.1.1.1"). "::ffff:10.1.1.2" is 10.1.1.2 written for IPv6."""
    try:
        found = ipaddress.ip_address(_plain((text or "").strip()))
    except ValueError:
        return None
    return getattr(found, "ipv4_mapped", None) or found


def asked(request: str, name: str = "") -> str:
    """The one address whose owner or uptime the whole sentence asks for, as written, or "".

    `name`: nothing, the address (with or without a kind word: "192.168.201.8 호스트"), or a sentence of the same address. An address only in `name`
    is put in front of the sentence ("이 호스트 업타임은?" + name=10.0.0.8). Any other name is another object."""
    text, sent = (_QUOTED.sub(r"\2", _LEAD.sub("", x or "", count=1)).strip() for x in (request, name))
    if not text or len(text) > 200 or len(sent) > 200:
        return ""
    if sent and sent != text:
        only = _BARE.fullmatch(sent)
        given = only.group("ip") if only else asked(sent)      # "192.168.201.8 업타임" beside "192.168.201.8 업타임 알려줘"
        if not given:
            return ""
        if given.lower() not in text.lower():
            text = f"{given} {_POINTED.sub('', text, count=1)}"
        sent = given
    m = next((found for rx in _UPTIME_ASKED + _OWNER_ASKED if (found := rx.fullmatch(text))), None)
    if not m:
        return ""
    said = m.group("ip")
    if sent and sent != text and sent.lower() != said.lower():
        return ""
    if ":" in said:
        return said if address(said) is not None else ""      # "9:00:00" is a time
    # "ESXi 9.1.1.0 호스트 업타임", "8.0.3.0 은 뭐야": a version sooner than an address (Operations reads it so too, uptime.is_version).
    return "" if re.fullmatch(r"\d\.\d\.\d\.\d{1,3}", said) else said


def on_a_host_asked(request: str, name: str = "") -> Optional[Tuple[str, str, bool]]:
    """(the address, "꺼진" / "켜진" / "", whether only the number is asked) of a sentence that asks for the VMs on the host with the
    address, or None. `name` as for `asked`; the address must be in the sentence -- "VM 목록" + name=10.0.0.8 says nothing of a host."""
    text, sent = (_QUOTED.sub(r"\2", _LEAD.sub("", x or "", count=1)).strip() for x in (request, name))
    if not text or len(text) > 200 or len(sent) > 200:
        return None
    m = next((found for rx in _ON_A_HOST if (found := rx.fullmatch(text))), None)
    if not m:
        return None
    said, parts = m.group("ip"), m.groupdict()
    # "10.0.0.5 VM 상태" side by side is the VM's own (tools.vm_address_sentence): a place or a host word must stand between.
    if "on" in parts and not parts["on"].strip() and not re.search(_HOST_WORD, text[:m.start("on")], re.I):
        return None
    if "on" in parts and not parts["on"].strip() and re.match(rf"\s*{_HOST_WORD}", text, re.I):
        return None                                            # "호스트 10.0.0.21 VM 상태": which of the two is not said
    if sent and sent != text:
        only = _BARE.fullmatch(sent)
        given = only.group("ip") if only else other[0] if (other := on_a_host_asked(sent)) else ""
        if given.lower() != said.lower():
            return None
    if (":" in said and address(said) is None) or re.fullmatch(r"\d\.\d\.\d\.\d{1,3}", said):
        return None
    power = str(parts.get("power") or "")
    off = ("꺼" in power) != power.startswith("안")            # "안 켜진" is off
    return said, "" if not power else "꺼진" if off else "켜진", bool(parts.get("count"))


# ------------------------------------------------------------------ the read
def collect_blocking(si, vim) -> Dict[str, List[Row]]:
    """{"hosts": [...], "vms": [...]}: both kinds in ONE RetrievePropertiesEx. Blocking; run it in a worker thread."""
    content = si.RetrieveContent()
    view = content.viewManager.CreateContainerView(content.rootFolder, [vim.HostSystem, vim.VirtualMachine], True)
    try:
        spec = vim.PropertyCollector
        obj_spec = spec.ObjectSpec(obj=view, skip=True, selectSet=[
            spec.TraversalSpec(name="toView", path="view", skip=False, type=vim.view.ContainerView)])
        filter_spec = spec.FilterSpec(objectSet=[obj_spec], propSet=[
            spec.PropertySpec(type=vim.HostSystem, all=False, pathSet=HOST_PROPS),
            spec.PropertySpec(type=vim.VirtualMachine, all=False, pathSet=VM_PROPS)])
        out: Dict[str, List[Row]] = {"hosts": [], "vms": []}
        result = content.propertyCollector.RetrievePropertiesEx(specSet=[filter_spec], options=spec.RetrieveOptions())
        while result is not None:
            for obj in result.objects:
                row = {p.name: p.val for p in (obj.propSet or [])}
                row["_moid"] = obj.obj._moId
                out["hosts" if isinstance(obj.obj, vim.HostSystem) else "vms"].append(row)
            token = getattr(result, "token", None)
            if not token:
                break
            result = content.propertyCollector.ContinueRetrievePropertiesEx(token=token)
        return out
    finally:
        try:
            view.Destroy()
        except Exception:                       # noqa: BLE001
            pass


def _get(obj: Any, *path: str) -> Any:
    for part in path:
        if obj is None:
            return None
        obj = obj.get(part) if isinstance(obj, dict) else getattr(obj, part, None)
    return obj


def _num(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _vmk_addresses(vnic: Any) -> List[str]:
    found = [str(_get(vnic, "spec", "ip", "ipAddress") or "")]
    found += [str(_get(a, "ipAddress") or "") for a in _get(vnic, "spec", "ip", "ipV6Config", "ipV6Address") or []]
    return [a for a in found if a]


def _guest_addresses(vm: Row) -> List[str]:
    found = [str(vm.get("guest.ipAddress") or "")]
    for nic in vm.get("guest.net") or []:
        found += [str(a or "") for a in _get(nic, "ipAddress") or []]
        found += [str(_get(a, "ipAddress") or "") for a in _get(nic, "ipConfig", "ipAddress") or []]
    return [a for a in found if a]


NONE = "값 없음"
# "나머지 보여줘" after it: without this the generic line sends the question on to another product.
NO_MORE = "이어서 보여줄 내용이 없습니다 — 그 주소에 대한 답은 앞의 것이 전부입니다."


def _used(used: Optional[float], of: Optional[float], unit: str, digits: int) -> str:
    if used is None:
        return NONE
    if not of:
        return f"{used:.{digits}f} {unit}"
    pct = used / of * 100
    return f"{used:.{digits}f} / {of:.{digits}f} {unit}({'<1' if 0 < pct < 1 else format(pct, '.0f')}%)"


def _host_row(h: Row, vmk: str, ip: str, now: Any) -> Row:
    from .host_info import shape
    from .vim_client import _uptime_rows, human_span
    r = shape({"hosts": [h]})[0]                      # CPU and memory as "호스트 정보" has them; none of a host that does not report
    up = _num(_get(h.get("summary.quickStats"), "uptime"))
    boot = _uptime_rows([{"runtime.powerState": "poweredOn", "runtime.bootTime": h.get("runtime.bootTime")}], now=now)[0]
    reports = r["state"] in ("연결됨", "유지보수 모드")
    lasted = human_span(up) if up else (boot["on_for"] if boot["powered_on"] else "")
    uptime = f"{lasted}" + (f"({boot['powered_on']} 부팅)" if boot["powered_on"] else "") if reports and lasted else NONE
    # The connection state only where it is why a value is missing.
    why = "" if reports else "(연결 상태를 읽지 못함)" if r["state"] == "—" else f"({r['state']})"
    return {"kind": "호스트", "name": r["host"], "vmk": vmk, "ip": ip, "uptime": uptime + why,
            "cpu": _used(r["cpu_used_ghz"], r["cpu_total_ghz"], "GHz", 1), "mem": _used(r["mem_used_gib"], r["mem_gib"], "GiB", 0)}


def _vm_row(v: Row, ip: str, now: Any, hosts: Dict[str, str]) -> Row:
    from .vim_client import POWER_KO, _uptime_rows
    stats = v.get("summary.quickStats")
    up = _uptime_rows([{**v, "summary.quickStats.uptimeSeconds": _get(stats, "uptimeSeconds")}], now=now)[0]
    power, conn = str(v.get("runtime.powerState") or ""), str(v.get("runtime.connectionState") or "connected").lower()
    # Off, or on a host vCenter cannot reach: quickStats keeps a zero or its last value, which is not "idle" (host_info QA M5).
    on = power == "poweredOn" and conn == "connected"
    if not on:
        uptime = f"{NONE}({POWER_KO.get(power) or ('연결 끊김' if conn != 'connected' else '전원 상태를 읽지 못함')})"
    elif up["guest_uptime"]:
        # quickStats.uptimeSeconds; the power-on time beside it, which a restart inside the guest leaves behind.
        uptime = f"{up['guest_uptime']}(게스트 OS 기준" + (f", 전원은 {up['powered_on']} 켜짐" if up["powered_on"] else "") + ")"
    elif up["powered_on"]:
        uptime = f"{up['on_for']}(전원 켜진 뒤, {up['powered_on']} 켜짐)"
    else:
        uptime = NONE

    def ghz(value: Any) -> Optional[float]:
        n = _num(value)
        return None if n is None else n / 1000
    size, active, consumed = (_num(x) for x in (v.get("summary.config.memorySizeMB"), _get(stats, "guestMemoryUsage"), _get(stats, "hostMemoryUsage")))
    mem = NONE
    if on and active is not None:
        # The guest's active memory of its size, as vCenter's own usage percentage (and Operations' mem|usage_average) counts it; what it takes
        # of the host is another number, said as that.
        mem = _used(active / 1024, size / 1024 if size else None, "GiB", 1)
        mem += f", 호스트에서 차지한 양 {consumed / 1024:.1f} GiB" if consumed is not None else ""
    ref = v.get("runtime.host")
    return {"kind": "VM", "guest": str(v.get("guest.hostName") or ""), "name": str(v.get("name") or ""), "vmk": "", "ip": ip, "uptime": uptime,
            "cpu": _used(ghz(_get(stats, "overallCpuUsage")), ghz(v.get("runtime.maxCpuUsage")), "GHz", 1) if on else NONE, "mem": mem,
            "on": hosts.get(getattr(ref, "_moId", None) or "", "")}


def find(raw: Dict[str, List[Row]], ip: str, now: Any = None) -> Tuple[List[Row], Dict[str, int]]:
    """(the hosts' vmks and the VMs with the address, what was looked at and what had no value)."""
    want = address(ip)

    def is_it(found: Sequence[str]) -> bool:
        return any(address(a.split("%")[0].split("/")[0]) == want for a in found)
    hosts, vms = raw.get("hosts") or [], [v for v in raw.get("vms") or [] if not v.get("config.template")]
    rows: List[Row] = []
    for h in sorted(hosts, key=lambda h: str(h.get("name") or "").lower()):
        its = [str(_get(v, "device") or "vmk?") for v in h.get("config.network.vnic") or [] if is_it(_vmk_addresses(v))]
        if not its and is_it([str(h.get("name") or "")]):
            its = [""]                                         # registered by an address none of its vmks has (NAT, or vmks not read)
        rows += [_host_row(h, vmk, ip, now) for vmk in its]
    names = {str(h.get("_moid") or ""): str(h.get("name") or "") for h in hosts}
    rows += [_vm_row(v, ip, now, names) for v in sorted(vms, key=lambda v: str(v.get("name") or "").lower()) if is_it(_guest_addresses(v))]
    return rows, {"hosts": len(hosts), "vms": len(vms),
                  "hosts_unread": sum(1 for h in hosts if not h.get("config.network.vnic")),
                  "vms_unread": sum(1 for v in vms if not _guest_addresses(v))}


# ------------------------------------------------------------------ the answer
def host_uptime(raw: Dict[str, List[Row]], name: str, now: Any = None) -> str:
    """"bvx-testvm01 있는 호스트 업타임": the host by its name, in the words of the address's answer; "" when the read has none by that name."""
    host = next((h for h in raw.get("hosts") or [] if str(h.get("name") or "") == name), None)
    if host is None:
        return ""
    r = _host_row(host, "", "", now)
    return f"{r['name']} 업타임 {r['uptime']}, CPU 사용량 {r['cpu']}, 메모리 사용량 {r['mem']}."


def line(r: Row) -> str:
    who = f"호스트 {r['name']} — {r['vmk'] or 'vCenter 에 이 주소로 등록됨'}, " if r["kind"] == "호스트" else f"VM {r['name']} — "
    mem = "메모리 사용량" if r["kind"] == "호스트" else "메모리 사용량(게스트 활성)"
    return f"{who}IP {r['ip']}, 업타임 {r['uptime']}, CPU 사용량 {r['cpu']}, {mem} {r['mem']}"


def not_found(ip: str, seen: Dict[str, int], vcenter: str) -> str:
    where = f"vCenter {vcenter} 의 " if vcenter else ""
    if not seen["hosts"] or not seen["vms"]:
        # A kind of which nothing came back was not looked at: no permission on it, most often.
        gone, looked = ("호스트", f"VM {seen['vms']}대의 게스트 주소") if not seen["hosts"] else ("VM", f"호스트 {seen['hosts']}대의 vmk 주소")
        some = seen["vms_unread"] if not seen["hosts"] else seen["hosts_unread"]
        return (f"IP {ip} 를 다 확인하지 못했습니다. {where}{looked}에는 없고{f'(주소를 읽지 못한 {some}대 제외)' if some else ''}, {gone}{'는' if gone == '호스트' else '은'} "
                "하나도 읽지 못했습니다(권한 확인 필요).")
    said = (f"해당 IP({ip})에 해당하는 호스트 및 VM 을 찾을 수 없습니다. {where}호스트 {seen['hosts']}대의 vmk 주소와 VM {seen['vms']}대의 게스트 주소를 "
            "확인했습니다.")
    unread = [f"VMware Tools 값이 없어 주소를 모르는 VM {seen['vms_unread']}대(꺼진 VM 포함)"] if seen["vms_unread"] else []
    unread += [f"vmk 를 읽지 못한 호스트 {seen['hosts_unread']}대"] if seen["hosts_unread"] else []
    return said + (f" 이 가운데 {', '.join(unread)}는 이 주소를 쓰는지 알 수 없습니다." if unread else "")


def answer(raw: Dict[str, List[Row]], ip: str, vcenter: str, request: str, fits: Any, now: Any = None) -> Row:
    """The reply. One owner: one line in the admin's order. More (a duplicate address, two vmks): the count and a line for each."""
    out: Row = {"ok": True, "status": 200, "data": [], "used": {"source": "vsphere-sdk", "query": "ip_owner"},
                "note": "Reply with `headline` only, every value of it as written."}
    rows, seen = find(raw, ip, now)
    if not seen["hosts"] and not seen["vms"]:
        out["headline"] = f"IP {ip} 를 확인하지 못했습니다. vCenter{' ' + vcenter if vcenter else ''} 에서 호스트와 VM 을 하나도 읽지 못했습니다(권한 확인 필요)."
        return out
    if not rows:
        out["headline"] = not_found(ip, seen, vcenter)
        return out
    out["used"]["owner"] = "host" if rows[0]["kind"] == "호스트" else "vm"
    out["_shown"] = {k: [r["name"] for r in rows if r["kind"] == w] for k, w in (("host", "호스트"), ("vm", "VM"))}     # pointing.show, by the caller
    if len({(r["kind"], r["name"]) for r in rows}) == 1:
        out["resolved_name"] = rows[0]["name"]
    of_a_host = re.search(r"호스트(?!\s*(?:명|이름|네임))|(?<![a-z])(?:esxi?|hosts?)(?![a-z])", request or "", re.I)
    if len(rows) == 1:
        out["headline"] = line(rows[0]) + "."
        if rows[0]["kind"] == "호스트" and re.search(rf"(?<![a-z]){_VM_WORD}(?![a-z])", request or "", re.I) and not of_a_host:
            out["headline"] = "VM 이 아니라 호스트의 주소입니다. " + out["headline"]
        if rows[0].get("guest") and re.search(r"호스트\s*(?:명|이름|네임)|host\s*name", request or "", re.I):
            out["headline"] += f" 게스트 OS 의 호스트명은 {rows[0]['guest']} 입니다."
        if rows[0].get("on") and of_a_host:
            out["headline"] += f" 이 VM 은 호스트 {rows[0]['on']} 에 있습니다."      # "… 는 어느 호스트야?" of a VM's address
            out["_shown"]["host"] = [rows[0]["on"]]
        return out
    hosts, vms = (len({r["name"] for r in rows if r["kind"] == k}) for k in ("호스트", "VM"))
    head = f"IP {ip} 를 가진 대상이 {len(rows)}개입니다(" + ", ".join(f"{k} {n}대" for k, n in (("호스트", hosts), ("VM", vms)) if n) + ")."
    for shown in range(len(rows), -1, -1):
        left = f"\n응답 상한 때문에 {len(rows) - shown}개는 뺐습니다." if shown < len(rows) else ""
        out["headline"] = head + "".join(f"\n- {line(r)}" for r in rows[:shown]) + left
        if fits({k: v for k, v in out.items() if k != "_shown"}):       # the names for the pointers are taken out before it is sent
            break
    return out


def by_any_address(raw: Dict[str, List[Row]], wanted: Sequence[Any]) -> Dict[str, str]:
    """{VM's managed object id or name: the asked address it has}, of every guest address and not the one Tools calls primary."""
    out: Dict[str, str] = {}
    for v in raw.get("vms") or []:
        its = {address(a.split("%")[0].split("/")[0]) for a in _guest_addresses(v)}
        hit = next((w for w in wanted if w in its), None)
        if hit is not None:
            out[str(v.get("name") or "")] = str(hit)
    return out


def hosts_with(raw: Dict[str, List[Row]], wanted: Sequence[Any]) -> str:
    """"10.1.1.1 은(는) 호스트 esx01 의 vmk0 주소입니다.", for the asked addresses that are a host's; "" for none."""
    said = []
    for w in wanted:
        its = [(str(h.get("name") or ""), str(_get(v, "device") or "vmk?")) for h in raw.get("hosts") or [] for v in h.get("config.network.vnic") or []
               if any(address(a.split("%")[0].split("/")[0]) == w for a in _vmk_addresses(v))]
        said += [f"{w} 은(는) 호스트 {', '.join(f'{h} 의 {vmk}' for h, vmk in its[:3])} 주소입니다."] if its else []
    return " ".join(said[:3])


def on_host(raw: Dict[str, List[Row]], host: str, power: str = "", request: str = "") -> Tuple[int, int, List[str]]:
    """(the VMs on the host, those of them in the asked power state, the names of the templates that would be among those), of the VMs and not the templates, as the
    list counts them; with them where the sentence keeps them (vm_conditions.keeps_templates)."""
    ids = {str(h.get("_moid") or "") for h in raw.get("hosts") or [] if str(h.get("name") or "") == host}
    its = [v for v in raw.get("vms") or [] if getattr(v.get("runtime.host"), "_moId", None) in ids]
    templates = [v for v in its if v.get("config.template") is True]
    if keeps_templates(request, [str(v.get("name") or "") for v in templates]):
        templates = []
    vms = [v for v in its if not any(v is t for t in templates)]
    wanted = {"꺼진": "poweredOff", "켜진": "poweredOn"}.get(power, "")
    vms_asked, templates = ([v for v in some if not wanted or str(v.get("runtime.powerState") or "") == wanted] for some in (vms, templates))
    return len(vms), len(vms_asked), [str(v.get("name") or "") for v in templates]


def no_host(ip: str, rows: List[Row], seen: Dict[str, int], vcenter: str) -> str:
    """The first line where the address is no host's: a VM's, said as that, or nothing's that was read."""
    where = f"vCenter {vcenter} 의 " if vcenter else ""
    unread = f" vmk 를 읽지 못한 호스트 {seen['hosts_unread']}대의 주소인지는 알 수 없습니다." if seen["hosts_unread"] else ""
    vms = list(dict.fromkeys((r["name"], r.get("on") or "") for r in rows if r["kind"] == "VM"))
    if vms:
        named = ", ".join(n + (f"(호스트 {h} 에 있음)" if h else "") for n, h in vms[:3]) + (f" 외 {len(vms) - 3}대" if len(vms) > 3 else "")
        return f"{ip} 은(는) 호스트의 주소가 아니라 VM {named} 의 게스트 주소입니다.{unread}"
    tools = f" VMware Tools 값이 없어 주소를 모르는 VM 은 {seen['vms_unread']}대입니다." if seen["vms_unread"] else ""
    looked = seen["hosts"] - seen["hosts_unread"]
    return (f"이 주소({ip})의 호스트를 찾지 못했습니다. {where}"
            + (f"호스트 {looked}대의 vmk 주소를 확인했고, " if looked else "") + f"VM {seen['vms'] - seen['vms_unread']}대의 게스트 주소{'에도' if looked else '에는'} 없습니다."
            f"{unread}{tools}")
