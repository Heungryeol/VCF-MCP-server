"""이 vCenter 가 얼마나 큰지 한 번에 답한다.

"이 vCenter 규모를 한눈에 알려줘" 는 데모의 첫 질문이 되기 쉬운 문장이다.
그런데 호스트 수, 클러스터 수, VM 수, 데이터스토어 여유가 각각 다른 컬렉션에
있어서, 모델은 이것을 네 번에 나눠 부른다. 실제로 그렇게 부르다가 턴이 죽었다.
네 번의 왕복을 한 번의 도구 호출 안에 넣는다. 응답은 숫자 몇 개라 작다.

세는 방식은 정직하게 둔다. 목록을 읽어 길이를 세는 것이지 vCenter 가 알려주는
집계가 아니다. 목록이 잘렸다면 센 값도 그만큼만이므로, 그 사실을 함께 적는다.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple, Union

# 규모를 묻는 말과, 무엇의 규모인지 가리키는 말. 둘 다 있어야 한다.
_SCALE = ("규모", "한눈에", "현황", "개요", "얼마나커", "얼마나크",
          "overview", "ataglance", "glance", "howbig", "howmany")
_SCOPE = ("vcenter", "전체", "인벤토리", "환경", "inventory", "센터")

# 세어볼 컬렉션. 이름과 경로만 적는다. 스펙에 없으면 조용히 건너뛴다.
COUNTED: Tuple[Tuple[str, str], ...] = (
    ("datacenters", "/api/vcenter/datacenter"),
    ("clusters", "/api/vcenter/cluster"),
    ("hosts", "/api/vcenter/host"),
    ("datastores", "/api/vcenter/datastore"),
    ("networks", "/api/vcenter/network"),
)

_GIB = 1024 ** 3


def wants_overview(request: str) -> bool:
    """True when the request asks how big this vCenter is.

    Args:
        request: The user's sentence. It is lowercased and stripped of
            everything but letters, digits and Hangul, and must carry
            both a scale word and a scope word.

    Returns:
        True when both kinds of word are present, False otherwise.
    """
    glued = re.sub(r"[^a-z0-9가-힣]+", "", (request or "").lower())
    if not glued:
        return False
    if any(word in glued for word in _SCALE) and any(word in glued for word in _SCOPE):
        return True
    # "호스트 대수, VM 대수, 데이터스토어 여유를 한 장으로 요약해줘": no scale
    # word, no scope word, but a summary of three collections at once is
    # the overview. Went to the datastore-pressure path on "데이터스토어"
    # + "여유" + "VM" and answered a question nobody asked.
    # "호스트별 VM 수" is a breakdown of one collection by another, not
    # the overview; the fleet query answers that.
    if "별" in glued or " per " in f" {(request or '').lower()} " or "each" in glued:
        return False
    # "vmkernel", "vmk1", "vmnic0", "vMotion" are not the word VM: "ks-mgmt-cl01 클러스터에서 vMotion 담당하는 Vmkernel NIC
    # MTU 값 정리해서 보여줘" was the inventory overview, a cluster and a "VM" and "정리" (159, 2026-11-10, #414).
    plain = re.sub(r"vmkernel|vmk\d*|vmnic\d*|vmotion|vmware|vmfs|vmdk|vmx|vmtools", "", glued)
    kinds = sum(1 for group in _KINDS if any(w in plain for w in group))
    return kinds >= 2 and any(w in glued for w in _SUMMARY)


_KINDS = (("호스트", "host", "esxi"), ("vm", "가상머신", "머신"),
          ("데이터스토어", "datastore", "스토리지"), ("클러스터", "cluster"),
          ("데이터센터", "datacenter"), ("네트워크", "network", "포트그룹"))
_SUMMARY = ("요약", "한장", "한번에", "정리", "summary", "summar", "총괄",
            "대수", "개수", "count")


def as_records(data: Any) -> Optional[List[Dict[str, Any]]]:
    """응답 본문을 레코드 목록으로 편다.

    목록은 자리를 아끼려고 columns+rows 로 다시 인코딩돼 나온다. 그 모양을
    모르고 길이를 세면 언제나 0 이 나온다.

    Args:
        data: A response body: a list of dicts, a "columns+rows"
            envelope, or a dict holding an "items" list.

    Returns:
        The records as a list of dicts, or None when the body is none
        of those shapes.
    """
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if isinstance(data, dict):
        if data.get("_format") == "columns+rows":
            columns = data.get("columns") or []
            return [dict(zip(columns, row)) for row in data.get("rows") or []]
        if isinstance(data.get("items"), list):
            return [r for r in data["items"] if isinstance(r, dict)]
    return None


def gb_figure(size: float) -> Union[float, str]:
    """Round a GB figure so that a small one still says something.

    One decimal turns 271 MB into 0.3 and 4 MB into 0.0; under 10 GB two
    decimals keep the difference a person is looking at. Exactly zero is
    0, not 0.0, because a full datastore should read as plainly full --
    so a figure above zero that two decimals round to 0.0 is "<0.01"
    (QA L5, 10-22: 4 MB left read as full). sort_rows orders that string
    as the smallest figure; nothing sums these companion columns.

    Args:
        size: The value in GB (GiB).

    Returns:
        The rounded value, or "<0.01".
    """
    if size == 0:
        return 0
    if 0 < size < 0.01:
        return "<0.01"
    if size < 10:
        return round(size, 2)
    return round(size, 1) if size < 100 else round(size)


def _round(value: float) -> Union[float, str]:
    """Round a GB figure: two decimals under 10, one under 100, else whole.

    Args:
        value: The number to round.

    Returns:
        The rounded value.
    """
    # Same rule as the datastore list, so the overview and the list agree
    # on a nearly full datastore (0.26, not 0.3 here and blank there).
    return gb_figure(value)


def summarize_vms(rows: Any) -> Dict[str, Any]:
    """VM 목록에서 대수와 전원 상태별 내역을 뽑는다.

    Args:
        rows: The VM records; anything but a list gives an empty dict.

    Returns:
        {"total": ...}, plus "by_power_state" mapping each power state
        to its count when any row carried one.
    """
    if not isinstance(rows, list):
        return {}
    states: Dict[str, int] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        state = str(row.get("power_state") or "UNKNOWN")
        states[state] = states.get(state, 0) + 1
    out: Dict[str, Any] = {"total": len(rows)}
    if states:
        out["by_power_state"] = states
    return out


def summarize_datastores(rows: Any) -> Dict[str, Any]:
    """데이터스토어 목록에서 개수와 용량 합계를 뽑는다.

    Args:
        rows: The datastore records; anything but a list gives an empty
            dict.

    Returns:
        {"count": ...}, plus capacity_GB, free_GB and free_pct when at
        least one row carried both capacity and free_space.
    """
    if not isinstance(rows, list):
        return {}
    capacity = free = 0
    counted = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        total = row.get("capacity")
        spare = row.get("free_space")
        if isinstance(total, (int, float)) and isinstance(spare, (int, float)):
            capacity += total
            free += spare
            counted += 1
    out: Dict[str, Any] = {"count": len(rows)}
    if counted and capacity:
        out["capacity_GB"] = _round(capacity / _GIB)
        out["free_GB"] = _round(free / _GIB)
        out["free_pct"] = round(free / capacity * 100, 1)
    return out


_KO_LABELS = {"datacenters": "데이터센터", "clusters": "클러스터", "hosts": "호스트",
              "datastores": "데이터스토어", "networks": "네트워크"}
_KO_POWER = {"POWERED_ON": "켜짐", "POWERED_OFF": "꺼짐", "SUSPENDED": "일시중지"}


def overview_table(counts: Dict[str, Any]) -> Tuple[str, str]:
    """The overview as one Korean line and one finished markdown table.

    Given the counts as a nested dict, a 4K model answered "이 vCenter
    규모를 한눈에" by pasting the VM table from the turn before, because
    the instructions say to paste `table` and this result had none.

    Args:
        counts: The _inventory_overview data: "vms" ({"total",
            "by_power_state"}), "datastores" ({"count", "capacity_GB",
            "free_GB", "free_pct"}) and a bare count per other collection.

    Returns:
        (headline, table) -- "VM 122대(켜짐 80, 꺼짐 42), 호스트 10대,
        …" and "| 항목 | 수 | 비고 |" rows in the same order.
    """
    parts: List[str] = []
    rows: List[Tuple[str, str, str]] = []
    vms = counts.get("vms") or {}
    if vms:
        states = vms.get("by_power_state") or {}
        detail = ", ".join(f"{_KO_POWER.get(k, k)} {v}"
                           for k, v in sorted(states.items(),
                                              key=lambda kv: -kv[1]))
        parts.append(f"VM {vms.get('total', 0)}대"
                     + (f"({detail})" if detail else ""))
        rows.append(("VM", f"{vms.get('total', 0)}대", detail))
    for key, label in _KO_LABELS.items():
        value = counts.get(key)
        if value is None:
            continue
        if isinstance(value, dict):
            n = value.get("count", 0)
            note = ""
            if "capacity_GB" in value:
                note = (f"총 {value['capacity_GB']:g} GB, 여유 "
                        f"{value['free_GB']:g} GB ({value['free_pct']:g}%)")
            unit = "대" if key == "hosts" else "개"
            parts.append(f"{label} {n}{unit}")
            rows.append((label, f"{n}{unit}", note))
        else:
            unit = "대" if key == "hosts" else "개"
            parts.append(f"{label} {value}{unit}")
            rows.append((label, f"{value}{unit}", ""))
    headline = ", ".join(parts) + "." if parts else ""
    table = "\n".join(["| 항목 | 수 | 비고 |", "|---|---|---|"]
                      + [f"| {a} | {b} | {c} |" for a, b, c in rows])
    return headline, table


# ---------------------------------------------------------------- 식별자 필터
# vCenter 의 목록 필터 중 일부는 이름이 아니라 관리 객체 식별자를 받는다.
# `datastores=rainbow-sr04-ds-04` 는 통하지 않고 `datastores=datastore-42` 라야
# 한다. 모델은 사람이 부르는 이름을 그대로 넣고, 필터는 조용히 아무 일도 하지
# 않는다. 실환경에서 같은 질문을 세 번 반복하다 턴이 죽었다.
IDENTIFIER_FILTERS: Dict[str, str] = {
    "datastores": "/api/vcenter/datastore",
    "hosts": "/api/vcenter/host",
    "clusters": "/api/vcenter/cluster",
    "datacenters": "/api/vcenter/datacenter",
    "folders": "/api/vcenter/folder",
    "networks": "/api/vcenter/network",
    "resource_pools": "/api/vcenter/resource-pool",
    "vms": "/api/vcenter/vm",
}

# vm-101, datastore-12, domain-c7, group-v4, resgroup-8 처럼 생긴 것.
_MOID = re.compile(r"^[a-z]+-[a-z]?[0-9]+$")


def looks_like_identifier(value: Any) -> bool:
    """True when a value looks like a managed object id, not a name.

    Args:
        value: The candidate filter value, e.g. "vm-101" or "domain-c7".

    Returns:
        True when it matches the moid pattern, False otherwise.
    """
    return isinstance(value, str) and bool(_MOID.match(value.strip()))



# --------------------------------------------------- 여유 부족 데이터스토어와 VM
# "여유 공간이 20% 미만인 데이터스토어에 할당된 VM 목록" 은 두 컬렉션을 이어야
# 답이 나온다. 모델은 이 조합을 못 찾고 describe 와 search 를 여섯 번 돌다가
# 턴을 태워 먹었다. 새 세션에서도 같았다. 서버가 이어서 준다.
# "여유" alone is not a shortage: "데이터스토어 여유를 요약해줘" is a
# capacity question. A threshold or a lack has to be in the sentence.
_SHORTAGE = ("부족", "미만", "이하", "적은", "낮은", "없는", "모자", "low", "less",
             "under", "below", "running out", "runningout", "shortage")
_STORE = ("데이터스토어", "datastore", "datastores", "스토리지", "storage")
_MACHINE = ("vm", "vms", "가상머신", "머신", "virtualmachine", "virtualmachines")

DEFAULT_FREE_PCT = 20.0


def wants_datastore_pressure(request: str) -> bool:
    """여유가 부족한 데이터스토어와 그 위의 VM 을 함께 묻는 문장인가.

    셋 다 있어야 한다. 데이터스토어를 부르는 말, 부족하다는 말, 그리고 VM.
    "여유 20% 미만 데이터스토어 있어?" 는 VM 이 없으니 걸리지 않는다. 그건
    데이터스토어 목록만으로 답하는 질문이고 이미 잘 되고 있다.

    Args:
        request: The user's sentence. It is lowercased and stripped of
            everything but letters, digits, Hangul and "%", and must
            carry a datastore word, a shortage word and a VM word.

    Returns:
        True when all three kinds of word are present.
    """
    glued = re.sub(r"[^a-z0-9가-힣%]+", "", (request or "").lower())
    if not glued:
        return False
    return (any(w in glued for w in _STORE)
            and any(w in glued for w in _SHORTAGE)
            and any(w in glued for w in _MACHINE))


def free_pct_threshold(request: str) -> float:
    """문장에 적힌 임계값. 없으면 vSphere 기본 경고선인 20%.

    Args:
        request: The user's sentence; the first percentage between 1
            and 100 wins.

    Returns:
        That percentage, or DEFAULT_FREE_PCT (20.0) when none is given.
    """
    found = re.search(r"(\d{1,3})\s*%", request or "")
    if found:
        value = float(found.group(1))
        if 0 < value <= 100:
            return value
    return DEFAULT_FREE_PCT


def under_pressure(rows: Any, threshold: float) -> List[Dict[str, Any]]:
    """여유 비율이 임계 아래인 데이터스토어를, 부족한 순서로.

    Args:
        rows: Datastore records; rows without a usable capacity and
            free_space pair are skipped.
        threshold: Free-space percentage below which a datastore is
            reported.

    Returns:
        One row per datastore under the threshold with columns name,
        _id, type, capacity_GB, free_GB and free_pct, least free first.
    """
    out: List[Dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        capacity = row.get("capacity")
        free = row.get("free_space")
        if not (isinstance(capacity, (int, float)) and capacity
                and isinstance(free, (int, float))):
            continue
        pct = round(free / capacity * 100, 1)
        if pct >= threshold:
            continue
        out.append({
            "name": row.get("name"),
            "_id": row.get("datastore") or row.get("id"),
            "type": row.get("type"),
            "capacity_GB": _round(capacity / _GIB),
            "free_GB": _round(free / _GIB),
            "free_pct": pct,
        })
    return sorted(out, key=lambda r: r["free_pct"])
