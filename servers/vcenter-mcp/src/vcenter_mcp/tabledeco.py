"""Korean column labels with units, units in cells, and usage marks on a finished table.

Why (admin, 2026-10-26 21:20, the night before the show): the datastore table came back with
`used_pct | used_GB | capacity_GB` headers and bare numbers. The admin wants every table to read
"사용률(%) | 사용량(GB)" -- the item with its unit -- with a switch for units inside the cells, and
usage percentages coloured: 95% and over red, 80% to under 95% yellow.

This runs once, at the end of query(), on the markdown table every list answer already carries
(`data.table`), so the paths that build tables stay as they are and the switches are env:

  VC_TABLE_LABELS  off | ko     column names as 이름 · 종류 · 사용률(%) · 사용량(GB) ... (unknown names stay)
  VC_TABLE_UNITS   off | cell   the unit after each value too ("3426 GB", "95.8 %")
  VC_TABLE_MARKS   off | on     🔴 at 95% and over, ⚠️ from 80% on a usage column
                                (a free-space column the other way round: 🔴 under 5%, ⚠️ under 20%)

Marks are emoji, not colour markup: Open WebUI strips inline HTML and the model copies emoji
as they are. All three default to off so a deployment reads as before until it turns them on.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

# column name -> (Korean label, unit). The label already carries the unit in parentheses.
LABELS: Dict[str, Tuple[str, str]] = {
    "name": ("이름", ""), "vm": ("VM", ""), "host": ("호스트", ""), "cluster": ("클러스터", ""),
    "type": ("종류", ""), "datastore": ("데이터스토어", ""), "datastores": ("데이터스토어", ""),
    "used_pct": ("사용률", "%"), "free_pct": ("여유율", "%"),
    "used_GB": ("사용량", "GB"), "capacity_GB": ("전체 용량", "GB"), "free_GB": ("남은 용량", "GB"),
    "provisioned_GB": ("할당 용량", "GB"), "used_space_GB": ("사용 공간", "GB"), "disk_GB": ("디스크", "GB"),
    "memory_GiB": ("메모리", "GiB"), "memory_size_MiB": ("메모리", "MiB"),
    "cpu_count": ("CPU", "개"), "cores": ("코어", "개"), "sockets": ("소켓", "개"),
    "power_state": ("전원", ""), "connection_state": ("연결 상태", ""), "guest_OS": ("게스트 OS", ""),
    "version": ("버전", ""), "mtu": ("MTU", ""),
    "portgroups": ("포트그룹 수", "개"), "ports": ("포트 수", "개"), "snapshots": ("스냅샷", "개"),
    "uuid": ("UUID", ""), "host_uuid": ("호스트 UUID", ""), "ip": ("IP", ""), "vlan": ("VLAN", ""),
    "status": ("상태", ""), "alarm": ("알람", ""), "time": ("시각", ""), "acknowledged": ("확인", ""),
    "vmk": ("vmk", ""), "portgroup": ("포트그룹", ""), "switch": ("스위치", ""), "netstack": ("넷스택", ""),
    # The one table whose header still read English on 159 while its neighbours
    # read Korean (11-05): "seg-test 에 붙은 VM" prints `networks`. overview.py
    # already calls the same thing 네트워크.
    "networks": ("네트워크", ""),
    "services": ("서비스", ""), "vds_mtu": ("VDS MTU", ""),
    # Clusters (clusters, issue #94 item 2). hosts/vms/memory_GB were declared twice
    # (ruff F601): these later keys silently overrode the earlier ("호스트 수", "대") and
    # ("메모리", "GB") forms, so the effective answers have had no 대/GB cell unit since
    # 10-30. The earlier duplicates are deleted and THESE values kept -- byte-identical
    # answers. Whether 대 should come back is a post-demo question, noted in PR #308.
    "hosts": ("호스트 수", ""), "vms": ("VM 수", ""), "cpu_GHz": ("CPU(GHz)", ""), "memory_GB": ("메모리(GB)", ""),
    "drs": ("DRS", ""), "ha": ("HA", ""), "evc": ("EVC", ""),
    # Host certificates (host_certs, 2026-10-30).
    "subject": ("주체(CN)", ""), "issuer": ("발급자", ""), "expires": ("만료일", ""), "days_left": ("남은 일", ""),
    # sweep 2026-11-02: fault domains (A), Tools (C), builds (D), login events (F).
    "fault_domain": ("폴트 도메인", ""), "host_names": ("호스트 이름", ""), "arch": ("아키텍처", ""),
    "tools_status": ("Tools 상태", ""), "running": ("실행", ""), "version_status": ("버전 상태", ""),
    "product": ("제품", ""), "build": ("빌드", ""),
    "user": ("사용자", ""), "kind": ("종류", ""), "message": ("메시지", ""), "event_type": ("이벤트 ID", ""),
    # Storage paths (host_storage_paths, 2026-11-21). "status"/"datastore" keep the labels they have.
    "device": ("장치", ""), "paths": ("경로 수", ""), "active": ("활성", ""), "standby": ("대기", ""),
    "dead": ("끊김", ""),
    # VM uptime (2026-11-19).
    "powered_on": ("전원 켜진 시각", ""), "on_for": ("켜진 지", ""), "guest_uptime": ("게스트 OS 가동", ""),
    "guest_restarted": ("게스트 재시작(전원 유지)", ""),
    # Physical NIC health (host_pnics, 2026-11-21). "link" keeps the header the uplink table has.
    "vswitch": ("가상 스위치", ""), "driver": ("드라이버", ""),
    "rx_errors": ("수신 오류", ""), "tx_errors": ("송신 오류", ""), "rx_drops": ("수신 드롭", ""), "tx_drops": ("송신 드롭", ""),
    # vSAN CMMDS roles (2026-11-19): own column names, so no other table's "role"/"health" changes.
    "cmmds_role": ("CMMDS 역할", ""), "members_seen": ("마스터가 보는 멤버", ""), "vsan_health": ("vSAN 상태", ""),
    # The snapshot table and the VM creation table (B, Open WebUI 12-24): "3일이 지난 스냅샷이 있는 vm" read
    # `VM | snapshot | created | age_days | 전원` -- three English headers between two Korean ones.
    "snapshot": ("스냅샷", ""), "created": ("생성일", ""), "age_days": ("경과", "일"),
    "oldest_snapshot_days": ("가장 오래된 스냅샷", "일"), "consolidation_needed": ("디스크 통합 필요", ""),
}

# A usage percentage: high is bad. A free percentage: low is bad.
_USAGE_COL = re.compile(r"used_pct|usage|utili|사용률|사용율|(?:cpu|memory|mem|메모리)\s*%|_pct$|%$", re.I)
_FREE_COL = re.compile(r"free|여유|남은|avail", re.I)
_NUMBER = re.compile(r"^\s*(-?\d+(?:[.,]\d+)?)\s*%?\s*$")

# ⚠️ rather than 🟡 by default: the yellow circle is Emoji 12 (2019) and the operators' Windows PCs drew it as a
# black box in Open WebUI (159 10-31 02:12); the warning sign and the red circle are old enough to render
# everywhere. BRCM_EMOJI=modern (admin, 11-02) brings 🟡 back for PCs whose emoji font has it -- the same flag
# picks the Ops heatmap's set (product_mcp.heatmap.glyphs).
RED = "🔴"
_YELLOW = {"legacy": "⚠️", "modern": "🟡"}


def yellow() -> str:
    return _YELLOW["modern" if os.getenv("BRCM_EMOJI", "").strip().lower() == "modern" else "legacy"]
RED_AT, YELLOW_AT = 95.0, 80.0
FREE_RED_AT, FREE_YELLOW_AT = 5.0, 20.0


def label_of(column: str, labels: bool) -> str:
    """The header cell for a column: "사용률(%)" with labels on, the name itself otherwise."""
    if not labels:
        return column
    found = LABELS.get(column) or LABELS.get(column.lower())
    if not found:
        return column
    text, unit = found
    return f"{text}({unit})" if unit else text


_COLUMN_OF: Dict[str, str] = {}
for _column in LABELS:
    _COLUMN_OF.setdefault(label_of(_column, True), _column)            # two columns of one label: the first, as "데이터스토어" is of one


def column_of(head: str) -> str:
    """The column under a header cell, its Korean label or its own name. A finished table is read by its columns again -- for what "그 호스트" means, for
    the host in the first line -- and with VC_TABLE_LABELS=ko, which 159 runs with, those readers found no `name` in it."""
    return _COLUMN_OF.get(head, head)


def mark_for(column: str, value: str) -> str:
    """🔴 / ⚠️ / "" for a percentage cell of a usage or free-space column."""
    match = _NUMBER.match(value or "")
    if not match:
        return ""
    number = float(match.group(1).replace(",", "."))
    if _FREE_COL.search(column) and ("pct" in column.lower() or "%" in column or "율" in column):
        return RED if number < FREE_RED_AT else yellow() if number < FREE_YELLOW_AT else ""
    if _USAGE_COL.search(column) and not _FREE_COL.search(column):
        return RED if number >= RED_AT else yellow() if number >= YELLOW_AT else ""
    return ""


def _split(line: str) -> List[str]:
    cells = line.strip()
    if cells.startswith("|"):
        cells = cells[1:]
    if cells.endswith("|"):
        cells = cells[:-1]
    return [c.strip() for c in cells.split("|")]


def decorate_table(table: str, labels: bool = False, units: bool = False, marks: bool = False) -> str:
    """The markdown table with labels, units and marks applied; unchanged when nothing is on."""
    if not table or not (labels or units or marks):
        return table
    lines = table.splitlines()
    if len(lines) < 2 or "|" not in lines[0]:
        return table
    columns = _split(lines[0])
    head = "| " + " | ".join(label_of(c, labels) for c in columns) + " |"
    out = [head, lines[1]]
    for line in lines[2:]:
        if not line.strip().startswith("|"):
            out.append(line)
            continue
        cells = _split(line)
        shaped = []
        for i, cell in enumerate(cells):
            column = columns[i] if i < len(columns) else ""
            value = cell
            unit = (LABELS.get(column) or LABELS.get(column.lower()) or ("", ""))[1]
            # The admin's call (159, 11-05): a unit stays in the cells even when the
            # header already says it -- on a long table the header has scrolled away,
            # and "1.0 GiB" reads on its own. The one exception is the counting word
            # 개: "| CPU(개) |" over "| 1 개 |" reads as a stutter and the bare number
            # says it all, so 개 is left to the header (cores, sockets, ports and the
            # other 개 columns behave the same). With labels off the header is the
            # English column name, so even 개 stays in the cell -- it is said nowhere
            # else. Each cell unit costs ~6 chars a row against the demo cap
            # (VC_MAX_RESPONSE_CHARS=1000); the admin took that trade knowingly.
            if units and unit and not (labels and unit == "개") \
                    and _NUMBER.match(value) and not value.rstrip().endswith("%"):
                value = f"{value} {unit}"
            if marks:
                mark = mark_for(column, cell)
                if mark:
                    value = f"{value} {mark}"
            shaped.append(value)
        out.append("| " + " | ".join(shaped) + " |")
    return "\n".join(out)


def decorate_result(result: Any, labels: bool = False, units: bool = False, marks: bool = False) -> Any:
    """Apply decorate_table to a tool result's `data.table` and its `columns`, in place."""
    if not isinstance(result, dict) or not (labels or units or marks):
        return result
    for key in ("reply", "suggested_reply"):
        if isinstance(result.get(key), str):
            result[key] = decorate_text(result[key], labels=labels, units=units, marks=marks)
    data = result.get("data")
    if not isinstance(data, dict) or data.get("_format") != "markdown":
        return result
    table = data.get("table")
    if isinstance(table, str):
        data["table"] = decorate_table(table, labels=labels, units=units, marks=marks)
    columns: Optional[List[str]] = data.get("columns") if isinstance(data.get("columns"), list) else None
    if labels and columns:
        data["columns"] = [label_of(str(c), True) for c in columns]
    return result


def decorate_text(text: str, labels: bool = False, units: bool = False, marks: bool = False) -> str:
    """Every markdown table inside a finished reply (host_info, the fleet picture) decorated."""
    if not text or not (labels or units or marks):
        return text
    lines = text.splitlines()
    out: List[str] = []
    i = 0
    while i < len(lines):
        if (lines[i].lstrip().startswith("|") and i + 1 < len(lines)
                and re.match(r"^\s*\|?\s*:?-{3,}", lines[i + 1])):
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                j += 1
            out.extend(decorate_table("\n".join(lines[i:j]), labels=labels, units=units, marks=marks).splitlines())
            i = j
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)
