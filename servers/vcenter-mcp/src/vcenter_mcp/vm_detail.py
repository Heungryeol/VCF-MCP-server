"""One named VM, every fact a person asks for, from one vSphere SDK read.

159 lab, 2026-10-21: "ks-translate의 상세 사양을 알려줘" came back as one wide
row (power, vCPU, memory, disk, Tools, guest OS). The person then asked three
more times -- Tools version, disk type, VMX version -- and said "from now on,
show it all the first time". The REST profile (profile.py) cannot: the REST VM
detail carries no thin/thick flag, no host, no cluster, no creation date and no
snapshot count, and "Thin" in that conversation was not in any tool output.

This module decides when a sentence asks for that page (`asks_vm_detail`),
turns the SDK properties of one VM into plain values (`extract`, run in the
worker thread because reading a reference's name is a round trip), and lays
them out under the response cap (`render`).
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

# Everything the page shows, read in one RetrievePropertiesEx on one VM.
# config.hardware carries the device list (disks, NICs, controllers) and the
# CPU/memory sizing; the rest are single values or references.
DETAIL_PROPS = [
    "name", "runtime.powerState", "runtime.host", "runtime.consolidationNeeded",
    "resourcePool", "parent", "network", "snapshot",
    "config.version", "config.guestFullName", "config.createDate", "config.firmware",
    "config.hardware", "config.cpuAllocation", "config.memoryAllocation",
    "guest.guestFullName", "guest.toolsRunningStatus", "guest.toolsVersionStatus2",
    "guest.toolsVersion", "guest.ipAddress", "guest.net",
    # Cheap scalars that change how the VM is read: a template is not a VM
    # anyone runs, and hot add decides whether a resize needs a power cycle.
    "config.template", "config.cpuHotAddEnabled", "config.memoryHotAddEnabled",
]

# --------------------------------------------------------------- routing
# Words that ask for the whole page. "정보" alone is too common ("네트워크
# 정보", "호스트 정보"), so it counts only with 전부/모두/전체 or when the
# sentence is nothing but the name and "정보" (`_BARE_INFO`).
_DETAIL_WORD = re.compile(
    r"사양|스펙|상세|자세|specs?\b|specifications?|details?\b"
    r"|정보\s*(?:를|을)?\s*(?:전부|모두|전체|다\s|다$|싹)|(?:모든|전체)\s*정보"
    r"|everything\s+about|all\s+(?:the\s+)?info",
    re.I)
_BARE_INFO = re.compile(
    r"^\s*(?:(?:vm|가상\s*머신)\s*)?(?:(?:의|은|는)\s*)?정보\s*(?:좀\s*)?"
    r"(?:(?:알려\s*줘|보여\s*줘|알려\s*주세요|보여\s*주세요|줘)\s*)?(?:[?.!]+\s*)?$", re.I)
# A disk's provisioning type and the hardware version: narrow questions about
# one VM that neither the REST disk list nor the REST search could answer
# ("가상 머신 디스크 파일의 type", "VMX 버전은?" came back without a type and
# as no_match). The page carries both.
_DISK_TYPE = re.compile(r"(?:디스크|disk|vmdk).*(?:type|타입|유형|프로비저닝|provision|thin|thick|씬|씩)"
                        r"|(?:thin|thick|씬|씩)\s*(?:프로비저닝|provision)", re.I)
_HW_VERSION = re.compile(r"vmx|하드웨어\s*버전|hardware\s*version|가상\s*하드웨어|compatibility", re.I)
# Not this page: a ranking or a list ("가장 사용률이 높은 VM들의 상세 사양" is an
# Operations ranking first), a relationship chart (the topology route), a
# document question, a change, or a performance metric.
_NOT_DETAIL = re.compile(
    r"가장|제일|top\s*\d|상위|하위|들의|들\s|들$|목록|\blist\b|비교|\bvs\b"
    r"|모든\s*(?:vm|가상)|전체\s*vm|각\s*vm"
    r"|사용률|사용량|usage|성능|performance|추이|지표|metric"
    r"|구성도|토폴로지|topology|관계|다이어그램|diagram|그려"
    r"|로그|\blogs?\b|이벤트|event|알람|alarm|경고|alert"
    # A fault is Operations' or the manual's, not the page: "메모리 알림",
    # "IP 충돌 원인" after a page (QA3 on #42).
    r"|알림|원인|충돌|장애|오류|에러|error|문제|해결|troubleshoot"
    # Metrics and "should I / can I" questions (A's review of #42): CPU ready,
    # IOPS, latency, swap are Operations'; upgrading or converting is the
    # manual's. The page has none of them and would read as the answer.
    r"|ready|iops|latency|지연|경합|contention|balloon|벌룬|스왑|swap|throughput|처리량|\bio\b"
    r"|가능해|가능한가|가능할까|해야\s*(?:해|하나|할까|돼)|바꿀\s*수|바꿔도|달라졌|업그레이드|upgrade"
    # "사양이 어떻게 돼?" asks for the state, not a procedure (QA on #42).
    r"|문서|\bkb\b|가이드|매뉴얼|방법|어떻게(?!\s*(?:돼|되|됩))|\bhow\b|\bwhy\b|왜"
    # A product requirement is a document answer, not this VM (QA on #42).
    r"|권장|최소|요구|requirement|recommend|minimum"
    # "추가로 ... 보여줘" continues; "추가해" is a change.
    r"|변경|바꿔|늘려|줄여|추가(?!\s*로)|삭제|만들|생성해|설정해|resize|change"
    r"|전원\s*사양|포트|트랜시버|transceiver"
    # Sub-topics with routes of their own that answer more than the page
    # (QA on #42): the vGPU profile, the snapshot list with ages, the guest's
    # own identity (hostname, IP, distro), HA/DRS, permissions, boot options,
    # vMotion, resource reservations in depth.
    r"|vgpu|gpu|그래픽|\bpci|스냅샷|스냅|snapshot|게스트|guest\s*os|권한|permission|\bha\b|\bdrs\b"
    r"|부팅|\bboot|vmotion|예약|reservation|affinity|어피니티"
    # Another collection is not this VM: "vSAN 디스크 type 까지 보여줘" after
    # a VM page is a vSAN question (QA on #42).
    r"|vsan|데이터스토어|datastore|클러스터|cluster|호스트|\bhosts?\b|esxi",
    re.I)
# A follow-up that adds to the page just shown: "더 자세한 사양 ... 포함해서",
# "디스크 파일의 type 도 포함해서". Only these carry the remembered VM forward;
# "VM 디스크 type 보여줘" on its own is about every VM.
_CONTINUES = re.compile(r"포함|까지|더\s*자세|더\s*상세|추가로|also|include", re.I)


def _without(text: str, name: str) -> str:
    return text.replace(name, " ") if name else text


def asks_vm_detail(request: str, name: str = "") -> bool:
    """Does this sentence about one named VM ask for its detail page?

    Args:
        request: The user's sentence.
        name: The VM name, removed before judging so a name like
            "spec-vm01" cannot ask for itself.

    Returns:
        True for "<VM> 상세 사양", "<VM> 사양/스펙/정보 전부/정보", "<VM> details",
        and for the disk-type and hardware-version questions about it; False
        for rankings, lists, charts, documents, changes and metrics.
    """
    text = _without(request or "", name)
    if _NOT_DETAIL.search(text):
        return False
    return bool(_DETAIL_WORD.search(text) or _BARE_INFO.match(text)
                or _DISK_TYPE.search(text) or _HW_VERSION.search(text))


def continues_detail(request: str) -> bool:
    """A sentence with no name that adds to the VM page just shown."""
    text = request or ""
    return bool(_CONTINUES.search(text)) and asks_vm_detail(text)


# A narrow attribute of one VM -- what a nameless follow-up may ask of the
# VM just shown. Bare 사양/스펙 is not one: right after a VM page "NSX Edge
# 사양" or "H100 사양" is a document question (QA2 on #42).
_VM_ATTRIBUTE = re.compile(
    _DISK_TYPE.pattern + "|" + _HW_VERSION.pattern
    + r"|(?:tools|툴즈|툴)\s*(?:의\s*)?(?:버전|version)|\bnics?\b|네트워크\s*어댑터|\bip\b|아이피"
    + r"|vcpu|cpu\s*(?:개수|수|코어)|코어\s*수|소켓|메모리",
    re.I)
_FLEET_WORDS = re.compile(r"목록|전체|모든|\blist\b|\ball\b|들\s|들$|들의", re.I)
_OTHER_OBJECT = re.compile(r"nsx|edge|manager|vcenter|supervisor|vcf|도메인|esxi|호스트|클러스터|스위치", re.I)
# ASCII words a follow-up about the VM may hold; any other one ("H100",
# "SR650", "7050SX2-72Q", "Edge") names something that is not this VM.
_VM_WORDS = {"vm", "vms", "vmx", "vmware", "tools", "tool", "nic", "nics", "ip", "cpu", "vcpu",
             "type", "thin", "thick", "disk", "disks", "vmdk", "gib", "gb", "mb", "version",
             "hardware", "os", "also", "include", "more", "detail", "details", "spec", "specs",
             "show", "the", "of", "and", "what", "is", "its", "provisioning", "memory"}


def names_something_else(request: str) -> bool:
    """Does the sentence name a product, model or object other than a VM?"""
    text = request or ""
    if _OTHER_OBJECT.search(text):
        return True
    return any(tok.lower() not in _VM_WORDS
               for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9_.-]*", text)
               if re.search(r"[A-Za-z]", tok))


# "하드웨어 버전별 VM 수", "tools 버전별로": the VMs grouped by a value, never the one VM just shown. An allow-list: a value one
# VM has one of, or the VMs themselves counted or listed in the sentence ("디스크 용량별로 VM 보여줘"). Any other "별" is by the
# parts of the VM ("디스크별 용량", "네트워크 어댑터별 IP") or no grouping at all ("개별", "특별").
_BY_VALUE = re.compile(
    r"(?:버전|(?<![a-z])os|운영\s*체제|호스트|데이터\s*스토어|클러스터|(?<![a-z])vms?|가상\s*머신)\s*별(?=로|[은는의]|[^가-힣]|$)"
    r"|별(?:로)?\s(?:.*\s)?(?:vms?|가상\s*머신)\s*(?:목록|현황|분포|보여|알려|[?.!]*$)"
    r"|(?:(?<![a-z])vms?|가상\s*머신)\s*(?:대\s*)?(?:수|대수|개수)(?![가-힣])", re.I)


def counts_by_value(request: str) -> bool:
    return bool(_BY_VALUE.search(request or ""))


# What is asked right after an answer about one VM with nothing else in the sentence: "IP 주소는?", "툴즈 상태는?", "스냅샷은?",
# "OS도 알려줘". An allow-list of whole sentences: a verb of its own ("스냅샷 보여줘"), a second word ("VM 별 IP", "CPU 사용률은?",
# "호스트는 몇 대야?") or a name makes it a question that can be about all of them, or another product's.
_SHORT_ASK = re.compile(
    r"\s*(?:(?P<ip>(?:ip|아이피)(?:\s*주소)?)|(?P<network>네트워크)|(?P<nic>nics?|네트워크\s*어댑터)"
    r"|(?P<tools>(?:vmware\s*)?(?:tools|툴즈|툴)(?:\s*(?:상태|버전))?)|(?P<os>(?:게스트\s*)?(?:os|운영\s*체제))"
    r"|(?P<cpu>v?cpu(?:\s*(?:개수|수))?)|(?P<memory>메모리(?:\s*(?:용량|크기))?)|(?P<datastore>데이터\s*스토어)|(?P<host>호스트)"
    r"|(?P<hardware>하드웨어\s*버전)|(?P<snapshot>스냅샷)|(?P<topology>토폴로지))"
    r"\s*(?:[은는]\s*(?:요|뭐야|뭐지|뭐예요|뭔가요|무엇인가요)?|도\s*(?:좀\s*)?알려\s*(?:줘|줘요|주세요))\s*[?.!]*\s*", re.I)
# The question asked of that VM for each. Disk and power are not here: those sentences already take the remembered VM
# (ToolService._query_body).
SHORT_ASKS = {**{a: "VM 정보" for a in ("ip", "network", "nic", "tools", "os", "cpu", "memory", "datastore", "host", "hardware", "mac")},
              "snapshot": "스냅샷은?", "topology": "토폴로지는?"}


def short_ask(request: str) -> str:
    """The attribute (a key of SHORT_ASKS) such a sentence asks of the VM just answered, "" for any other sentence."""
    found = _SHORT_ASK.fullmatch(request or "")
    return str(found.lastgroup) if found else ""


def follows_page(request: str) -> bool:
    """A nameless sentence asking one narrow attribute of the VM just shown:
    "VMX 버전은?", "tools 버전까지 포함해서", "디스크 type 도 포함해서"."""
    text = request or ""
    if _MORE_INFO.match(text):
        return True
    return (bool(_VM_ATTRIBUTE.search(text)) and not _NOT_DETAIL.search(text)
            and not _FLEET_WORDS.search(text) and not counts_by_value(text) and not names_something_else(text)
            and not _ASKS_WHICH.search(text))


# "thin 프로비저닝 VM", "thin 디스크 쓰는 VM 있어?" right after the page ask
# which VMs; "가상 머신 디스크 파일의 type 도 포함해서" (159, turn 3) does not.
_ASKS_WHICH = re.compile(r"어떤|무슨|어느|있어|있나|있는지|(?<![a-z])vms?\s*[?.!]*\s*$|vm\s*들|머신\s*들", re.I)


# "상세 정보 알려줘" with nothing else, right after the page: more of the same
# VM (QA3 on #42). A bare "사양" stays a document question (QA2).
_MORE_INFO = re.compile(r"^\s*(?:더\s*)?(?:상세|자세한)\s*정보\s*(?:좀\s*)?(?:알려|보여)?\s*(?:줘|주세요)?"
                        r"\s*[?.!]*\s*$")
# "VM 디스크 type 보여줘", "thin 프로비저닝 VM", "thin 디스크 쓰는 VM 있어?":
# VMs are the subject or the sentence asks which ones -- a fleet question,
# never the remembered VM (QA3 on #42).
_WHICH_VMS = re.compile(r"(?<![a-z])vms?(?![a-z])|가상\s*머신|어떤|무슨|어느|있어|있나|있는지|목록", re.I)


def asks_disk_type(request: str) -> bool:
    """"디스크 type/프로비저닝" with nothing else named: only the SDK knows it,
    and a disk list without the column is how "Thin" was made up on 159."""
    text = request or ""
    return (bool(_DISK_TYPE.search(text)) and asks_vm_detail(text)
            and not _FLEET_WORDS.search(text) and not names_something_else(text)
            and not _WHICH_VMS.search(text))


_EN_DETAIL = re.compile(r"\b(?:details?|specs?|specifications?)\b", re.I)
_HYPHEN_NAME = re.compile(r"(?<![\w.-])([A-Za-z][A-Za-z0-9_]*(?:-[A-Za-z0-9_]+)+)(?![\w.-])")


def english_name(request: str) -> str:
    """The VM name in "show ks-translate specs" / "ks-translate details".

    name_in_sentence() takes a hyphenated English token for a word unless it
    carries a digit ("power-off"), so "ks-translate" was never lifted. Here
    the sentence asks for details, so the one hyphenated token is taken as a
    candidate; the SDK read decides whether a VM has that name.
    """
    text = request or ""
    if re.search(r"[가-힣]", text) or not _EN_DETAIL.search(text):
        return ""
    found = {m.group(1) for m in _HYPHEN_NAME.finditer(text)}
    return found.pop() if len(found) == 1 else ""


# --------------------------------------------------------------- extract
def _leaf(obj: Any) -> str:
    """"vim.vm.device.VirtualVmxnet3" -> "VirtualVmxnet3" (also for test fakes)."""
    return type(obj).__name__.rsplit(".", 1)[-1]


def _name(ref: Any) -> str:
    # Reading .name on a pyVmomi reference is a server round trip; a deleted
    # or inaccessible object raises. Neither may cost the page.
    try:
        value = getattr(ref, "name", None) if ref is not None else None
    except Exception:                                   # noqa: BLE001
        return ""
    return str(value) if value else ""


def _attr(obj: Any, *path: str) -> Any:
    for part in path:
        if obj is None:
            return None
        try:
            obj = getattr(obj, part, None)
        except Exception:                               # noqa: BLE001
            return None
    return obj


_NIC_TYPES = {"vmxnet3": "vmxnet3", "vmxnet2": "vmxnet2", "vmxnet": "vmxnet",
              "e1000": "e1000", "e1000e": "e1000e", "pcnet32": "pcnet32",
              "vmxnet3vrdma": "vmxnet3 vRDMA", "sriovethernetcard": "SR-IOV"}
_CONTROLLERS = {"ParaVirtualSCSIController": "PVSCSI",
                "VirtualLsiLogicSASController": "LSI Logic SAS",
                "VirtualLsiLogicController": "LSI Logic",
                "VirtualBusLogicController": "BusLogic",
                "VirtualNVMEController": "NVMe", "VirtualAHCIController": "SATA",
                "VirtualIDEController": "IDE"}
_DATASTORE = re.compile(r"^\[([^\]]+)\]")


def _base_kind(backing: Any) -> str:
    """thin / thick eager zeroed / thick lazy zeroed / RDM / sparse of one
    backing, from the vSphere API's own flags: thinProvisioned, and for a
    thick disk eagerlyScrub (unset means lazy). Unknown is said, never
    defaulted to thick."""
    thin = _attr(backing, "thinProvisioned")
    if thin is True:
        return "thin"
    if thin is False:
        return "thick eager zeroed" if _attr(backing, "eagerlyScrub") else "thick lazy zeroed"
    leaf = _leaf(backing)
    if "RawDiskMapping" in leaf:
        mode = _attr(backing, "compatibilityMode")
        return f"RDM ({mode})" if mode else "RDM"
    # SE sparse and sparse backings allocate as they grow; they carry no
    # thinProvisioned flag because they are never anything else.
    if "SeSparse" in leaf:
        return "thin (SE sparse)"
    if "Sparse" in leaf:
        return "thin (sparse)"
    return "알 수 없음"


def provisioning(backing: Any, snapshots: int = 0) -> str:
    """The disk's provisioning, read from the base of its chain.

    With a snapshot the VM's current backing is the delta (-000001.vmdk)
    and `parent` points at the disk that was provisioned; reading the delta
    called every disk of a snapshotted VM "linked clone" with the delta's
    flags (A's review of #42). The chain is followed to its root; the root
    decides thin/thick. A chain on a VM with snapshots is "스냅샷 델타 위";
    with no snapshot it can only be a linked clone.
    """
    root, depth = backing, 0
    while _attr(root, "parent") is not None and depth < 64:
        root, depth = _attr(root, "parent"), depth + 1
    kind = _base_kind(root)
    if root is backing:
        return kind
    return kind + (" · 스냅샷 델타 위" if snapshots else " · linked clone")


def _is_vsan(backing: Any, store: str) -> bool:
    kind = str(_attr(backing, "datastore", "summary", "type") or "")
    return kind.lower() == "vsan" or (not kind and "vsan" in store.lower())


def _gib(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    gib = value / 1024 ** 3
    return round(gib) if gib >= 100 or float(gib).is_integer() else round(gib, 1)


def _count_snapshots(tree: Any) -> int:
    nodes = list(_attr(tree, "rootSnapshotList") or [])
    count = 0
    while nodes:
        node = nodes.pop()
        count += 1
        nodes.extend(_attr(node, "childSnapshotList") or [])
    return count


def _local_date(value: Any) -> str:
    if not isinstance(value, datetime):
        return ""
    name = os.getenv("VC_TZ", "Asia/Seoul").strip() or "Asia/Seoul"
    try:
        tz = ZoneInfo(name)
    except Exception:                                   # noqa: BLE001
        tz = timezone.utc
    when = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return when.astimezone(tz).date().isoformat()


def _portgroup_names(networks: Any) -> Dict[str, str]:
    """Port group key -> name, and opaque network id -> name.

    A NIC on a distributed port group names it by key only
    (backing.port.portgroupKey); the VM's `network` list holds the port
    group objects, whose `key` matches.
    """
    out: Dict[str, str] = {}
    for net in networks or []:
        name = _name(net)
        key = _attr(net, "key")
        if key and name:
            out[str(key)] = name
        opaque = _attr(net, "summary", "opaqueNetworkId")
        if opaque and name:
            out[str(opaque)] = name
    return out


def extract(props: Dict[str, Any]) -> Dict[str, Any]:
    """Plain values for the page, from one VM's SDK properties.

    Runs in the worker thread: reading a reference's name (host, cluster,
    datastore, port group) is a round trip to vCenter.

    Args:
        props: Property path -> value, as RetrievePropertiesEx returns them
            for DETAIL_PROPS (unset properties are simply absent).

    Returns:
        A dict of plain strings, numbers and lists; a value vCenter did not
        report is absent or empty, never guessed.
    """
    hw = props.get("config.hardware")
    snapshots = _count_snapshots(props.get("snapshot"))
    devices = list(_attr(hw, "device") or [])
    by_key = {_attr(d, "key"): d for d in devices}

    host = props.get("runtime.host")
    cluster = ""
    parent = _attr(host, "parent")
    # A standalone host's parent is a ComputeResource named after the host;
    # only a cluster is worth a line.
    if parent is not None and _leaf(parent).endswith("ClusterComputeResource"):
        cluster = _name(parent)

    disks: List[Dict[str, Any]] = []
    nics: List[Dict[str, Any]] = []
    gpus: List[str] = []
    cdroms: List[bool] = []
    names = _portgroup_names(props.get("network"))
    for dev in devices:
        leaf = _leaf(dev)
        backing = _attr(dev, "backing")
        if leaf.endswith("VirtualDisk"):
            size = _attr(dev, "capacityInBytes")
            if not size and isinstance(_attr(dev, "capacityInKB"), (int, float)):
                size = _attr(dev, "capacityInKB") * 1024
            store = _name(_attr(backing, "datastore"))
            if not store:
                found = _DATASTORE.match(str(_attr(backing, "fileName") or "").strip())
                store = found.group(1) if found else ""
            controller = by_key.get(_attr(dev, "controllerKey"))
            disks.append({
                "label": str(_attr(dev, "deviceInfo", "label") or ""),
                "size_GiB": _gib(size),
                "provisioning": provisioning(backing, snapshots),
                "datastore": store,
                "mode": str(_attr(backing, "diskMode") or "").replace("_", " "),
                "controller": _CONTROLLERS.get(_leaf(controller), "") if controller is not None else "",
                "vsan": _is_vsan(backing, store),
            })
        elif _attr(backing, "vgpu"):
            # The vGPU profile route answers more (host GPU, others on it);
            # the page only must not read as "no GPU" (QA on #42).
            gpus.append(f"vGPU {_attr(backing, 'vgpu')}")
        elif leaf.endswith("PCIPassthrough"):
            gpus.append("PCI passthrough " + str(_attr(backing, "deviceName") or _attr(backing, "id") or ""))
        elif leaf.endswith("Cdrom"):
            cdroms.append(bool(_attr(dev, "connectable", "connected")))
        elif _attr(dev, "macAddress") is not None or "Ethernet" in leaf or leaf.lower().startswith("virtualvmxnet"):
            kind = leaf[len("Virtual"):] if leaf.startswith("Virtual") else leaf
            port_key = _attr(backing, "port", "portgroupKey")
            opaque = _attr(backing, "opaqueNetworkId")
            network = (names.get(str(port_key)) if port_key else "") \
                or (names.get(str(opaque)) if opaque else "") \
                or _name(_attr(backing, "network")) \
                or str(_attr(backing, "deviceName") or "") \
                or (f"(port group {port_key})" if port_key else "") \
                or (f"(opaque {opaque})" if opaque else "")
            nics.append({
                "label": str(_attr(dev, "deviceInfo", "label") or ""),
                "type": _NIC_TYPES.get(kind.lower(), kind),
                "network": network,
                "connected": _attr(dev, "connectable", "connected"),
                "mac": str(_attr(dev, "macAddress") or ""),
                "ips": [],
            })

    # Guest-reported addresses, matched to the NIC by MAC. Only while Tools
    # runs; an empty list is "not reported", not "no address".
    link_local = False
    for gnic in props.get("guest.net") or []:
        link_local = link_local or any(str(ip).lower().startswith("fe80") for ip in _attr(gnic, "ipAddress") or [])
        mac = str(_attr(gnic, "macAddress") or "").lower()
        ips = [str(ip) for ip in (_attr(gnic, "ipAddress") or [])
               if ip and not str(ip).lower().startswith("fe80")]
        for nic in nics:
            if mac and nic["mac"].lower() == mac:
                nic["ips"] = sorted(ips, key=lambda ip: (":" in ip, ip))

    cpu_alloc = props.get("config.cpuAllocation")
    mem_alloc = props.get("config.memoryAllocation")
    pool = _name(props.get("resourcePool"))
    folder = _name(props.get("parent"))
    return {
        "name": str(props.get("name") or ""),
        "power": str(props.get("runtime.powerState") or ""),
        "host": _name(host),
        "cluster": cluster,
        # "Resources" is the cluster's hidden root pool and "vm" the
        # datacenter's root VM folder: every VM has them, so they say nothing.
        "resource_pool": "" if pool == "Resources" else pool,
        "folder": "" if folder == "vm" else folder,
        "guest_configured": str(props.get("config.guestFullName") or ""),
        "guest_running": str(props.get("guest.guestFullName") or ""),
        "hardware_version": str(props.get("config.version") or ""),
        "firmware": str(props.get("config.firmware") or ""),
        "created": _local_date(props.get("config.createDate")),
        "vcpu": _attr(hw, "numCPU"),
        "cores_per_socket": _attr(hw, "numCoresPerSocket"),
        "memory_MB": _attr(hw, "memoryMB"),
        "cpu_reservation_MHz": _attr(cpu_alloc, "reservation"),
        "cpu_limit_MHz": _attr(cpu_alloc, "limit"),
        "mem_reservation_MB": _attr(mem_alloc, "reservation"),
        "mem_limit_MB": _attr(mem_alloc, "limit"),
        "disks": disks,
        "nics": nics,
        "ip": str(props.get("guest.ipAddress") or ""),
        "tools_running": str(props.get("guest.toolsRunningStatus") or ""),
        "tools_version_status": str(props.get("guest.toolsVersionStatus2") or ""),
        "tools_version": str(props.get("guest.toolsVersion") or ""),
        "snapshots": snapshots if hw is not None or props.get("snapshot") is not None else None,
        "consolidation_needed": props.get("runtime.consolidationNeeded"),
        "gpus": [g.strip() for g in gpus],
        "cdroms": cdroms,
        # Unset (no privilege on the VM, or it is inaccessible): no device was read, which is not a VM without devices.
        "hardware_read": hw is not None,
        "link_local_only": link_local and not any(n["ips"] for n in nics),
        "template": props.get("config.template") is True,
        "cpu_hot_add": props.get("config.cpuHotAddEnabled"),
        "memory_hot_add": props.get("config.memoryHotAddEnabled"),
    }


# ---------------------------------------------------------------- render
_POWER = {"poweredOn": "켜짐", "poweredOff": "꺼짐", "suspended": "일시중지"}
_TOOLS_RUNNING = {"guestToolsRunning": "실행 중", "guestToolsNotRunning": "실행 안 함",
                  "guestToolsExecutingScripts": "스크립트 실행 중"}
# VirtualMachineToolsVersionStatus, the API's own enum, in Korean.
_TOOLS_STATUS = {"guestToolsCurrent": "최신", "guestToolsNeedUpgrade": "업그레이드 필요",
                 "guestToolsNotInstalled": "미설치",
                 "guestToolsUnmanaged": "게스트 OS 가 관리(open-vm-tools 등)",
                 "guestToolsSupportedOld": "지원됨(구버전)", "guestToolsSupportedNew": "지원됨(신버전)",
                 "guestToolsTooOld": "너무 오래됨", "guestToolsTooNew": "너무 새 버전",
                 "guestToolsBlacklisted": "차단된 버전"}


def tools_version_text(raw: str) -> str:
    """"12416" -> "12416 (12.4.0)".

    guest.toolsVersion is the packed number Tools reports. The packing is
    open-vm-tools' own (lib/include/vm_tools_version.h,
    TOOLS_VERSION_TO_UINT: major << 10 | minor << 5 | base), so 12352 is
    12.2.0 and 11365 is 11.3.5. Tools' build number is not in this field;
    nothing here reports it. 2147483647 is the "unmanaged" marker, not a
    version, and anything else outside the 16-bit range is shown as given.
    """
    text = str(raw or "").strip()
    if not text.isdigit():
        return text
    value = int(text)
    if value == 0:
        # Reported when Tools is not installed; "미설치" already says it.
        return ""
    if value == 2147483647:
        return "게스트 OS 관리(guest managed)"
    if not 0 < value < 1 << 16:
        return text
    return f"{text} ({value >> 10}.{(value >> 5) & 31}.{value & 31})"


def _num(value: Any) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value)


def _alloc(reservation: Any, limit: Any, unit: str) -> str:
    """"예약 2000 MHz · 제한 4000 MHz", or "" when neither is set (0 / -1)."""
    bits = []
    if isinstance(reservation, int) and reservation > 0:
        bits.append(f"예약 {reservation} {unit}")
    if isinstance(limit, int) and limit >= 0:
        bits.append(f"제한 {limit} {unit}")
    return " · ".join(bits)


def _cell(value: Any) -> str:
    return str(value if value not in (None, "") else "—").replace("|", "/")


def headline(d: Dict[str, Any]) -> str:
    """"ks-translate: 켜짐, esx08 · ks-mgmt-cl01, Ubuntu Linux (64-bit), 하드웨어 vmx-21"."""
    bits = [_POWER.get(d.get("power", ""), d.get("power", "")) or "전원 상태 미확인"]
    where = " · ".join(x for x in (d.get("host"), d.get("cluster")) if x)
    if where:
        bits.append(where)
    guest = d.get("guest_running") or d.get("guest_configured")
    if guest:
        bits.append(guest)
    if d.get("hardware_version"):
        bits.append(f"하드웨어 {d['hardware_version']}")
    return f"{d.get('name')}: " + ", ".join(bits)


def _scalar_rows(d: Dict[str, Any], short: bool, ip_row: bool) -> List[Tuple[str, str]]:
    # `short`: the cap is tight. Power, host and guest OS are in the headline
    # already, and pool, folder and creation date are the least asked for.
    conf, run = d.get("guest_configured"), d.get("guest_running")
    rows: List[Tuple[str, str]] = []
    if not short:
        rows.append(("전원", _POWER.get(d["power"], d["power"]) or "—"))
        if d.get("host"):
            rows.append(("호스트", d["host"] + (f" (클러스터 {d['cluster']})" if d.get("cluster") else "")))
        if d.get("resource_pool"):
            rows.append(("리소스 풀", d["resource_pool"]))
        if d.get("folder"):
            rows.append(("폴더", d["folder"]))
    if conf and run and conf != run:
        # The headline shows one of the two; the difference is the point.
        rows.append(("게스트 OS", f"설정 {conf} / 실행 중 {run}"))
    elif (conf or run) and not short:
        rows.append(("게스트 OS", conf or run))
    hwv = d.get("hardware_version") or "—"
    rows.append(("하드웨어 버전", hwv + (f" · 펌웨어 {d['firmware'].upper()}" if d.get("firmware") else "")))
    if not short and d.get("created"):
        rows.append(("생성일", d["created"]))
    if d.get("template"):
        rows.append(("템플릿", "예 (켜서 쓰는 VM 이 아님)"))
    vcpu, cps = d.get("vcpu"), d.get("cores_per_socket")
    if isinstance(vcpu, int):
        layout = (f" ({vcpu // cps}소켓 × {cps}코어)"
                  if isinstance(cps, int) and cps > 0 and vcpu % cps == 0 else "")
        rows.append(("vCPU", f"{vcpu}{layout}"))
    if isinstance(d.get("memory_MB"), (int, float)):
        rows.append(("메모리", f"{_num(round(d['memory_MB'] / 1024, 1))} GiB"))
    cpu = _alloc(d.get("cpu_reservation_MHz"), d.get("cpu_limit_MHz"), "MHz")
    if cpu:
        rows.append(("CPU 예약/제한", cpu))
    mem = _alloc(d.get("mem_reservation_MB"), d.get("mem_limit_MB"), "MB")
    if mem:
        rows.append(("메모리 예약/제한", mem))
    hot = [w for w, on in (("CPU", d.get("cpu_hot_add")), ("메모리", d.get("memory_hot_add"))) if on is True]
    if hot and not short:
        rows.append(("핫 애드", " · ".join(hot)))
    if d.get("gpus"):
        # Always shown: on a GPU VM a page without it reads as "no GPU".
        rows.append(("GPU/PCI", ", ".join(d["gpus"])))
    if d.get("cdroms") and not short:
        on = sum(1 for c in d["cdroms"] if c)
        rows.append(("CD/DVD", f"{len(d['cdroms'])}개 (연결 {on})"))
    sizes = [x["size_GiB"] for x in d["disks"] if isinstance(x.get("size_GiB"), (int, float))]
    if d["disks"]:
        total = sum(sizes)
        rows.append(("디스크", f"{len(d['disks'])}개, 합계 {_num(round(total, 1))} GiB"))
    if ip_row and d.get("ip"):
        rows.append(("IP (게스트 보고)", d["ip"]))
    tools = [x for x in (_TOOLS_RUNNING.get(d["tools_running"], d["tools_running"]),
                         _TOOLS_STATUS.get(d["tools_version_status"], d["tools_version_status"]),
                         tools_version_text(d["tools_version"])) if x]
    rows.append(("VMware Tools", " · ".join(tools) or "—"))
    if not d.get("hardware_read", True):
        rows.append(("디스크·NIC", "— (vCenter 가 구성 정보를 주지 않음)"))
    snap = "—" if d["snapshots"] is None else f"{d['snapshots']}개"
    if d.get("consolidation_needed") is True:
        snap += " · 디스크 통합 필요"
    rows.append(("스냅샷", snap))
    return rows


_DISK_COLS = [("디스크", "label"), ("GiB", "size_GiB"), ("프로비저닝", "provisioning"),
              ("데이터스토어", "datastore"), ("모드", "mode"), ("컨트롤러", "controller")]
_NIC_COLS = [("NIC", "label"), ("유형", "type"), ("네트워크", "network"), ("연결", "connected"),
             ("MAC", "mac"), ("IP", "ips")]


def _table(cols: List[Tuple[str, str]], rows: List[Dict[str, Any]], more: int) -> str:
    def value(row, key):
        v = row.get(key)
        if key == "connected":
            return "예" if v is True else "아니오" if v is False else "—"
        if key == "ips":
            return ", ".join(v[:2]) if v else "—"
        if key == "size_GiB" and isinstance(v, (int, float)):
            return _num(v)
        return _cell(v)
    lines = ["| " + " | ".join(h for h, _ in cols) + " |",
             "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(value(r, k) for _, k in cols) + " |" for r in rows]
    if more:
        lines.append("| " + " | ".join([f"외 {more}개"] + ["…"] * (len(cols) - 1)) + " |")
    return "\n".join(lines)


_LINE_ITEMS = 3                # names in one attribute line; the tables have them all
_NOT_GIVEN = "vCenter 가 준 값 없음"


def _some(items: List[str]) -> str:
    unique = list(dict.fromkeys(x for x in items if x))
    more = len(unique) - _LINE_ITEMS
    return ", ".join(unique[:_LINE_ITEMS]) + (f" 외 {more}개" if more > 0 else "")


def _why_no_ip(d: Dict[str, Any]) -> str:
    """The guest's address comes from VMware Tools, so the likeliest reason is one the page already knows."""
    if d.get("power") == "poweredOff":
        return "VM 꺼짐"
    if d.get("tools_version_status") == "guestToolsNotInstalled":
        return "VMware Tools 미설치"
    if d.get("tools_running") == "guestToolsNotRunning":
        return "VMware Tools 실행 안 함"
    if d.get("link_local_only"):
        return "링크 로컬(fe80) 주소만 보고"
    return "게스트가 보고하지 않음" if d.get("tools_running") else "VMware Tools 상태 미확인"


def attribute_line(d: Dict[str, Any], attribute: str) -> str:
    """"bvx-testvm01 IP: 10.0.0.5": the value a short question asked for, and when vCenter has none, that it has none -- a page
    with no IP row said nothing about the IP that was asked (QA of qa/vm-short-ask, S2). "" for an attribute not of the page."""
    rows = dict(_scalar_rows(d, False, ip_row=True))
    nics, unread = d.get("nics") or [], not d.get("hardware_read", True)
    if attribute == "ip":
        found = _some([d.get("ip") or ""] + [ip for n in nics for ip in n.get("ips") or []])
        label, value = "IP", f"{found} (게스트 보고)" if found else f"vCenter 가 받은 IP 없음({_why_no_ip(d)})"
    elif attribute == "network":
        label, value = "네트워크", ((_some([n.get("network") or "" for n in nics]) or _NOT_GIVEN) if nics or unread else "없음(NIC 0개)")
    elif attribute == "nic":
        each = [f"{_cell(n.get('label'))} {_cell(n.get('type'))} · {_cell(n.get('network'))} · "
                + {True: "연결됨", False: "연결 안 됨"}.get(n.get("connected"), "연결 상태 미확인") for n in nics]
        label, value = "NIC", (f"{len(nics)}개 ({_some(each)})" if nics else _NOT_GIVEN if unread else "없음(0개)")
    elif attribute == "mac":
        found = _some([n.get("mac") or "" for n in nics])
        label, value = "MAC", (found or _NOT_GIVEN) if nics or unread else "없음(NIC 0개)"
    elif attribute == "datastore":
        disks = d.get("disks") or []
        label, value = "데이터스토어", ((_some([x.get("datastore") or "" for x in disks]) or _NOT_GIVEN)
                                       if disks or unread else "없음(디스크 0개)")
    else:
        found = {"tools": ("VMware Tools", "VMware Tools"), "os": ("게스트 OS", "게스트 OS"), "cpu": ("vCPU", "vCPU"),
                 "memory": ("메모리", "메모리"), "host": ("호스트", "호스트"), "hardware": ("하드웨어 버전", "하드웨어 버전")}.get(attribute)
        if found is None:
            return ""
        label, value = found[0], rows.get(found[1]) or ""
        if not value or value.startswith("—"):              # "— · 펌웨어 EFI"
            value = _NOT_GIVEN + value[1:]
    return f"{d.get('name')} {label}: {value}"


def render(d: Dict[str, Any], cap: int, measure: Callable[[Any], int],
           wrap: Callable[[str, str, List[str]], Dict[str, Any]]) -> Dict[str, Any]:
    """The page, folded until `measure(wrap(...)) <= cap`.

    Folding order -- what is least asked for goes first: the controller
    column; then the rows the headline already carries plus pool, folder
    and creation date; MAC; disk mode; NIC IPs (the guest's primary IP moves
    to a row); then disks and NICs one row at a time (the 디스크 row keeps
    the count and total, an "외 N개" row says what was cut); then the NIC
    table; then the disk table. The provisioning column goes only with the
    disk table: it is what the REST route could not answer. Whatever was
    folded is named in `folded`.

    Args:
        d: `extract` output.
        cap: Character cap for the finished result.
        measure: wire_len of the result as shipped.
        wrap: (headline, table, folded) -> the finished result dict.

    Returns:
        The least folded result that fits; the most folded one when even
        that does not.
    """
    disk_cols = list(_DISK_COLS)
    nic_cols = list(_NIC_COLS)
    if not any(n.get("ips") for n in d["nics"]):
        nic_cols = [c for c in nic_cols if c[1] != "ips"]
    if not any(x.get("controller") for x in d["disks"]):
        disk_cols = [c for c in disk_cols if c[1] != "controller"]
    state = {"short": False, "tight": False, "disks": len(d["disks"]), "nics": len(d["nics"]),
             "nic_table": True, "disk_table": True}
    folded: List[str] = []

    def build() -> Dict[str, Any]:
        ips_shown = state["nic_table"] and any(c[1] == "ips" for c in nic_cols)
        rows = _scalar_rows(d, state["short"], ip_row=not ips_shown)
        if state["tight"]:
            # Last resort before the disk table goes: the sizing, Tools, a
            # template or GPU (which change what the VM is), nothing else.
            rows = [r for r in rows if r[0] in ("템플릿", "vCPU", "메모리", "디스크", "GPU/PCI", "VMware Tools")]
        if d["nics"] and not state["nic_table"]:
            rows.append(("네트워크 어댑터", f"{len(d['nics'])}개 (표 생략)"))
        parts = ["| 항목 | 값 |\n|---|---|\n" + "\n".join(f"| {k} | {_cell(v)} |" for k, v in rows)]
        if state["disk_table"] and d["disks"]:
            shown = d["disks"][:state["disks"]]
            disk_part = _table(disk_cols, shown, len(d["disks"]) - len(shown))
            if any(x.get("vsan") for x in shown):
                # On vSAN the backing flag is not the reservation: the
                # storage policy's object space reservation decides it.
                disk_part += "\n\n※ vSAN: 프로비저닝은 디스크 플래그이고, 실제 공간 예약은 스토리지 정책(OSR) 기준"
            parts.append(disk_part)
        if state["nic_table"] and d["nics"]:
            shown = d["nics"][:state["nics"]]
            parts.append(_table(nic_cols, shown, len(d["nics"]) - len(shown)))
        # Row folds are named from the state, so the note is measured with
        # the table it describes.
        notes = []
        if state["disk_table"] and state["disks"] < len(d["disks"]):
            notes.append(f"디스크 {len(d['disks'])}개 중 {state['disks']}개만 표시")
        if state["nic_table"] and state["nics"] < len(d["nics"]):
            notes.append(f"NIC {len(d['nics'])}개 중 {state['nics']}개만 표시")
        return wrap(headline(d), "\n\n".join(parts), notes + folded)

    def drop(cols, key, why):
        if any(c[1] == key for c in cols):
            cols[:] = [c for c in cols if c[1] != key]
            folded.append(why)
            return True
        return False

    def shorten() -> bool:
        if state["short"]:
            return False
        state["short"] = True
        folded.append("풀·폴더·생성일")
        return True

    steps: List[Callable[[], bool]] = [
        lambda: drop(disk_cols, "controller", "컨트롤러"),
        shorten,
        lambda: drop(nic_cols, "mac", "MAC"),
        lambda: drop(disk_cols, "mode", "디스크 모드"),
        lambda: drop(nic_cols, "ips", "NIC별 IP"),
    ]
    out = build()
    for step in steps:
        if measure(out) <= cap:
            return out
        if step():
            out = build()
    # Rows next, one at a time, from whichever table is longer.
    while measure(out) > cap and (state["disks"] > 1 or state["nics"] > 1):
        if state["disks"] > 1 and (state["disks"] >= state["nics"] or state["nics"] <= 1):
            state["disks"] -= 1
        else:
            state["nics"] -= 1
        out = build()
    if measure(out) > cap and d["nics"]:
        state["nic_table"] = False
        folded.append("NIC 표")
        out = build()
    # The first disk row with its provisioning outlasts everything optional:
    # a page without it is how "Thin" got made up on 159 (QA2 on #42).
    if measure(out) > cap and drop(disk_cols, "datastore", "데이터스토어"):
        out = build()
    if measure(out) > cap and not state["tight"]:
        state["tight"] = True
        folded.append("부가 항목")
        out = build()
    if measure(out) > cap and d["disks"]:
        state["disk_table"] = False
        folded.append("디스크 표")
        out = build()
    return out
