"""이름으로 부른 객체 하나를 사람이 읽을 수 있는 한 장으로 만든다.

`/api/vcenter/vm/{vm}` 원본은 사람이 보라고 만든 문서가 아니다. 디스크와 랜카드는
`{key, value}` 목록으로 들어오고, 용량은 바이트, 메모리는 MiB, 게스트 OS는 열거형
상수다. 여기에 어댑터 슬롯과 빈 배열이 함께 실려 응답의 절반을 차지한다. 잘라내면
CPU와 메모리가 먼저 떨어져 나가고, 모델은 "vCenter가 할당량을 주지 않는다" 고
답한다. 실제로는 준 것을 우리가 버린 것이다.

그래서 원본을 그대로 흘려보내지 않고 여기서 한 번 정리한다. 결과는 원본보다
작으면서 담긴 사실은 더 많다. 남는 예산으로 VMware Tools 상태와 게스트 정보를
같은 호출 안에서 함께 붙인다.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

GIB = 1024 ** 3
MIB = 1024 ** 2


def _round(value: float) -> float:
    """Round to one decimal below 100, to a whole number above.

    Args:
        value: The number to round.

    Returns:
        The rounded value.
    """
    return round(value, 1) if value < 100 else round(value)


def gb(value: Any) -> Optional[float]:
    """바이트를 GB 로. vCenter 는 용량을 전부 바이트로 준다.

    Args:
        value: A byte count; bools and non-numbers give None.

    Returns:
        The size in GB, or None when the value is not a number.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return _round(value / GIB)


def gib_from_mib(value: Any) -> Optional[float]:
    """Convert a MiB count to GiB.

    Args:
        value: A size in MiB; bools and non-numbers give None.

    Returns:
        The size in GiB, or None when the value is not a number.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return _round(value / 1024)


def entries(value: Any) -> List[Dict[str, Any]]:
    """`{key, value}` 목록과 그냥 목록과 딕셔너리를 같은 모양으로 편다.

    같은 vCenter 안에서도 엔드포인트마다 이 셋이 섞여 나온다. 호출부마다
    분기하면 그 분기 하나를 빠뜨린 날 필드가 통째로 사라진다.

    Args:
        value: A dict of dicts, a list of `{key, value}` pairs, or a
            plain list of dicts.

    Returns:
        A list of dicts; entries that came from a key carry it under
        "_key". Anything else gives an empty list.
    """
    out: List[Dict[str, Any]] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, dict):
                out.append({"_key": key, **item})
        return out
    if not isinstance(value, list):
        return out
    for item in value:
        if not isinstance(item, dict):
            continue
        inner = item.get("value")
        if isinstance(inner, dict):
            out.append({"_key": item.get("key"), **inner})
        else:
            out.append(item)
    return out


_DATASTORE = re.compile(r"^\[([^\]]+)\]")


def datastore_of(vmdk: Any) -> Optional[str]:
    """`[vsanDatastore] a1b2/x.vmdk` 에서 데이터스토어 이름만 꺼낸다.

    전체 경로는 고객 앞에서 읽어줄 것이 아니고 자리만 차지한다. 정작 알고 싶은
    것은 이 디스크가 어느 데이터스토어에 있는가 하나다.

    Args:
        vmdk: A VMDK path such as "[vsanDatastore] a1b2/x.vmdk".

    Returns:
        The datastore name, or None when the path does not start with
        one.
    """
    if not isinstance(vmdk, str):
        return None
    found = _DATASTORE.match(vmdk.strip())
    return found.group(1) if found else None


def _clean(value: Any) -> Any:
    """빈 값을 지운다. 응답에서 빈 배열과 None 은 자리만 차지한다.

    Args:
        value: Any nested structure of dicts, lists and scalars.

    Returns:
        The same structure with None, "", [], {} and "UNSET" dropped
        from dicts, and empty entries dropped from lists.
    """
    if isinstance(value, dict):
        out = {k: _clean(v) for k, v in value.items()}
        return {k: v for k, v in out.items()
                if v not in (None, "", [], {}, "UNSET")}
    if isinstance(value, list):
        return [_clean(v) for v in value if v not in (None, "", {}, [])]
    return value


def vm_profile(detail: Dict[str, Any]) -> Dict[str, Any]:
    """VM 상세 원본에서 사람이 묻는 것들만 골라 편다.

    Args:
        detail: The raw `/api/vcenter/vm/{vm}` body; anything but a
            dict is returned unchanged.

    Returns:
        A cleaned profile carrying name, power_state, guest_OS,
        cpu_count, cores_per_socket, memory_GiB, memory_size_MiB,
        disk_total_GB, disks, networks, hardware_version and firmware,
        plus device_counts when any extra device is present. Each disk
        carries label, capacity_GB, type and datastore; each network
        carries label, network, adapter, mac and connected. Empty
        values are dropped.
    """
    if not isinstance(detail, dict):
        return detail

    cpu = detail.get("cpu") if isinstance(detail.get("cpu"), dict) else {}
    memory = detail.get("memory") if isinstance(detail.get("memory"), dict) else {}
    boot = detail.get("boot") if isinstance(detail.get("boot"), dict) else {}
    hardware = (detail.get("hardware")
                if isinstance(detail.get("hardware"), dict) else {})

    disks = []
    total_gb = 0.0
    for disk in entries(detail.get("disks")):
        backing = disk.get("backing") if isinstance(disk.get("backing"), dict) else {}
        size = gb(disk.get("capacity"))
        if size:
            total_gb += size
        disks.append({
            "label": disk.get("label"),
            "capacity_GB": size,
            "datastore": datastore_of(backing.get("vmdk_file")),
        })

    nics = []
    for nic in entries(detail.get("nics")):
        backing = nic.get("backing") if isinstance(nic.get("backing"), dict) else {}
        # No MAC and no adapter type: nobody asked, and on a 1,000-char
        # cap the profile was twenty characters over.
        nics.append({
            "label": nic.get("label"),
            "network": backing.get("network_name") or backing.get("network"),
            "connected": nic.get("state") == "CONNECTED",
        })

    out: Dict[str, Any] = {
        "name": detail.get("name"),
        "power_state": detail.get("power_state"),
        "guest_OS": detail.get("guest_OS"),
        "cpu_count": cpu.get("count"),
        # MiB next to GiB is the same number twice; a socket layout of 1
        # says nothing.
        "cores_per_socket": (cpu.get("cores_per_socket")
                             if (cpu.get("cores_per_socket") or 1) != 1 else None),
        "memory_GiB": gib_from_mib(memory.get("size_MiB")),
        "memory_size_MiB": (memory.get("size_MiB")
                            if gib_from_mib(memory.get("size_MiB")) is None else None),
        "disk_total_GB": _round(total_gb) if total_gb else None,
        "disks": disks,
        "networks": nics,
        "hardware_version": hardware.get("version"),
        "firmware": boot.get("type"),
    }
    extra_counts = {
        "cdrom": len(entries(detail.get("cdroms"))),
        "scsi_adapter": len(entries(detail.get("scsi_adapters"))),
        "nvme_adapter": len(entries(detail.get("nvme_adapters"))),
        "serial_port": len(entries(detail.get("serial_ports"))),
    }
    devices = {k: v for k, v in extra_counts.items() if v}
    if devices:
        out["device_counts"] = devices
    return _clean(out)


def merge_tools(profile: Dict[str, Any], tools: Any) -> None:
    """VMware Tools 상태를 프로필에 붙인다.

    Args:
        profile: The profile dict, updated in place.
        tools: The raw tools body; anything but a dict is ignored.

    Returns:
        None. On success `profile["vmware_tools"]` carries run_state,
        version_status, version, upgrade_policy and install_type.
    """
    if not isinstance(tools, dict):
        return
    merged = _clean({
        "run_state": tools.get("run_state"),
        "version_status": tools.get("version_status"),
        "version": tools.get("version_number") or tools.get("version"),
        "upgrade_policy": tools.get("upgrade_policy"),
        "install_type": tools.get("install_type"),
    })
    if merged:
        profile["vmware_tools"] = merged


def merge_identity(profile: Dict[str, Any], identity: Any) -> None:
    """게스트가 스스로 보고한 이름과 주소를 붙인다.

    Args:
        profile: The profile dict, updated in place.
        identity: The raw guest identity body; anything but a dict is
            ignored.

    Returns:
        None. On success `profile["guest"]` carries hostname,
        ip_address, os and family.
    """
    if not isinstance(identity, dict):
        return
    ip = identity.get("ip_address")
    name = identity.get("name")
    full = identity.get("full_name")
    if isinstance(full, dict):
        full = full.get("default_message") or full.get("id")
    merged = _clean({
        "hostname": identity.get("host_name"),
        "ip_address": ip,
        "os": full or name,
        "family": identity.get("family"),
    })
    if merged:
        profile["guest"] = merged


# 컬렉션별로 상세와 함께 읽어 붙일 하위 리소스. 경로 꼬리만 적는다. 스펙에
# 그 경로가 없는 배포에서는 그냥 건너뛴다.
PROFILE_EXTRAS = {
    "/api/vcenter/vm": (
        ("tools", "tools", merge_tools),
        ("identity", "guest/identity", merge_identity),
    ),
}

SHAPERS = {
    "/api/vcenter/vm": vm_profile,
}


def has_profile(collection_path: str) -> bool:
    """True when this collection has a profile shaper.

    Args:
        collection_path: Collection path, e.g. "/api/vcenter/vm".

    Returns:
        True when SHAPERS holds an entry for it.
    """
    return collection_path in SHAPERS


def shape(collection_path: str, detail: Any) -> Any:
    """Run the collection's profile shaper, if it has one.

    Args:
        collection_path: Collection path, e.g. "/api/vcenter/vm".
        detail: The raw detail body for one object.

    Returns:
        The shaped profile, or `detail` unchanged when the collection
        has no shaper.
    """
    shaper = SHAPERS.get(collection_path)
    return shaper(detail) if shaper else detail
