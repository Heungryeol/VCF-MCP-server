"""The host of an Avi service engine, read from vCenter where Avi gives none (#959 A-04; 159 check 12-06).

Avi's one-service check (avi_mcp.check.service_check, kind "check") has a table of the engines the service is placed on
with the ESXi host each runs on. Avi reads that host from ServiceEngine.config.host_ref, which a vCenter cloud fills and
a VCF-integrated engine (NSX cloud) leaves out -- on 159 every engine's host was "-". The engine IS a VM in vCenter, by
the engine's own name ("Avi-se-kqzpr" -- vmlb.py's QA r1 P1-1 met it as a VM name), so the gateway asks vCenter the
host of that VM -- the lookup vmlb's first step makes of a VM by name -- and writes it into the cell Avi left "-".

What it never does:
  - change a host Avi gave (only a "-" cell is asked about);
  - guess: vCenter's "no such VM", two VMs of that name on two hosts, a failure, a timeout or another shape leave the
    cell "-" -- and when no cell was filled, the answer is Avi's, byte for byte;
  - read the sentence: Avi's payload decides (kind "check" with its `engines` field and the engine table in `reply`).

One vCenter call per engine name: vCenter's host of a VM is asked by `name`, one VM a call ("VM 호스트 배치 보여줘",
name=<engine>), and no sentence of vCenter takes several names (measured on the offline harness: a sentence naming two
VMs answers the first page of all 188). The names asked are capped (LOOKUP): a check reads at most three services
(avi_mcp.check.MAX_CHECK) and a service is placed on a pair -- a primary and a standby -- so six covers every engine of
a full check; past it the cell stays "-" and a line says how many were not asked. All share incident.Asker's time.

BRCM_AVI_SE_HOST=off turns it off. The room is Avi's own cap x 1.3, as vmlb.members_cap (BRCM_AVI_SE_HOST_CHARS, when
set, is the room as written): past it Avi's answer as it came, with one line saying why where that line fits.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from . import envswitch, incident
from .vmtopo import wire_len

LOOKUP = 6                                   # MAX_CHECK (3) services x a primary and a standby each
REQUEST = "VM 호스트 배치 보여줘"             # vCenter's vm_placement (name, host, cluster, power state) for `name`
ROOM = 1.3                                   # as vmlb.MEMBERS_ROOM: a few host names on Avi's cap
TOO_BIG = "서비스 엔진의 호스트 칸은 답의 상한 때문에 vCenter 에서 채우지 않았습니다."
UNKNOWN = "-"                                # Avi's own cell for a host it did not read (avi_mcp.check.se_info)
_SE_HEAD = ["가상 서비스", "서비스 엔진", "역할", "상태", "연결", "호스트"]
_SE_AT, _HOST_AT = 1, 5
# The engine list asked with its hosts ("서비스 엔진이 어느 호스트에 떠 있어?", 159 12-29): Avi adds the column and `engines` then.
_LIST_HEAD = ["이름", "상태", "헬스", "연결", "SE 그룹", "관리 IP", "버전", "호스트"]
_SHAPES = {"check": (_SE_HEAD, _SE_AT, _HOST_AT), "serviceengine": (_LIST_HEAD, 0, 7)}
_AVI_NO_HOST = "\n\n호스트 칸의 \"-\" 는 Avi 가 배치 호스트를 주지 않은 서비스 엔진입니다."      # avi_mcp.service.NO_HOST
# vCenter's placement table names its columns `name` and `host`; with VC_TABLE_LABELS=ko (vcenter_mcp.tabledeco, on
# 159) the header reads "이름" and "호스트". The two spellings the source gives, no other is guessed (vmlb's lesson on
# lab159 run 49743004410: one spelling read, every cell unread). Compared lower-cased.
_VC_NAME = frozenset({"name", "이름"})
_VC_HOST = frozenset({"host", "호스트"})


def enabled() -> bool:
    return envswitch.on("BRCM_AVI_SE_HOST")


def cap() -> int:
    raw = (os.getenv("BRCM_AVI_SE_HOST_CHARS") or "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return int(incident._chars("AVI_MAX_RESPONSE_CHARS") * ROOM)


def is_check_answer(payload: Any) -> bool:
    """Avi's one-service check, or its engine list with hosts, with an engine whose host Avi left "-" -- nothing else is touched."""
    return (isinstance(payload, dict) and payload.get("kind") in _SHAPES and not payload.get("error")
            and isinstance(payload.get("reply"), str) and isinstance(payload.get("engines"), list)
            and any(isinstance(e, dict) and str(e.get("host") or "") == UNKNOWN for e in payload["engines"]))


def _cells(line: str) -> List[str]:
    s = line.strip()
    return [c.strip() for c in s[1:-1].split("|")] if s.startswith("|") and s.endswith("|") and len(s) > 1 else []


def _avi_cell(value: Any) -> str:
    # As avi_mcp.check.table writes a cell: "|" to "/", no newline, 80 characters.
    return "-" if value is None else str(value).replace("|", "/").replace("\n", " ")[:80]


def engine_table(reply: str, engines: List[Dict[str, Any]], kind: str = "check") -> Optional[Tuple[List[str], int, int]]:
    """(lines, first row, end) of Avi's engine table when it is the shape read here: the header above, as many rows as
    `engines` (Avi's field carries the rows shown, in the table's order), each row's engine and host those of its
    `engines` entry. None otherwise -- then Avi's answer goes out as it came (a silently wrong cell is worse)."""
    want, se_at, host_at = _SHAPES[kind]
    lines = reply.split("\n")
    for i, line in enumerate(lines):
        if _cells(line) == want:
            break
    else:
        return None
    if i + 1 >= len(lines) or not re.fullmatch(r"\|(?:-{3,}\|)+", lines[i + 1].strip()):
        return None
    start = end = i + 2
    while end < len(lines) and lines[end].strip().startswith("|"):
        end += 1
    if end - start != len(engines) or not engines:
        return None
    for line, e in zip(lines[start:end], engines):
        cells = _cells(line)
        if (len(cells) != len(want) or cells[se_at] != _avi_cell(e.get("se"))
                or cells[host_at] != _avi_cell(e.get("host"))):
            return None
    return lines, start, end


def vcenter_host(got: Any, vm: str) -> str:
    """The host vCenter's placement answer gives the VM `vm`, or "" when it gives none for sure: not this shape, a
    refusal, no row of that name, or rows of that name on two hosts (two VMs of one name -- which is the engine is not
    known)."""
    if not isinstance(got, dict) or got.get("error") or got.get("ok") is False:
        return ""
    data = got.get("data")
    rows: List[Tuple[str, str]] = []
    if isinstance(data, list):
        rows = [(str(r.get("name") or ""), str(r.get("host") or "")) for r in data if isinstance(r, dict)]
    elif isinstance(data, dict) and isinstance(data.get("table"), str):
        lines = data["table"].split("\n")
        head = [c.lower() for c in (_cells(lines[0]) if lines else [])]
        n = next((k for k, c in enumerate(head) if c in _VC_NAME), None)
        h = next((k for k, c in enumerate(head) if c in _VC_HOST), None)
        if n is None or h is None:
            return ""
        for line in lines[2:]:
            cells = _cells(line)
            if len(cells) == len(head):
                rows.append((cells[n], cells[h]))
    hosts = {host.strip() for name, host in rows if name.strip().lower() == vm.strip().lower()}
    if len(hosts) != 1:
        return ""
    host = hosts.pop()
    return "" if host in ("", UNKNOWN) else host


def _with_host(line: str, host: str, at: int = _HOST_AT) -> str:
    parts = line.split("|")
    # parts[0] is "" before the first bar.
    parts[at + 1] = f" {host.replace('|', '/')} "
    return "|".join(parts)


async def fill(payload: Dict[str, Any], call: incident.Call,
               limit: Optional[int] = None) -> Tuple[Dict[str, Any], str]:
    """(answer, why). why "" -- the "-" cells vCenter gave a host for are filled; "none" -- none was (the answer is
    `payload` itself, unchanged); "shape" -- Avi's engine table is not the shape read (`payload`, not asked); "room" --
    the filled answer is past the room (`payload`, or `payload` with TOO_BIG at the end of its reply where that fits)."""
    engines = [e for e in payload.get("engines") or [] if isinstance(e, dict)]
    if len(engines) != len(payload.get("engines") or []):
        return payload, "shape"
    kind = str(payload.get("kind"))
    table = engine_table(str(payload.get("reply") or ""), engines, kind)
    if table is None:
        return payload, "shape"
    wanted: List[str] = []
    for e in engines:
        se = str(e.get("se") or "").strip()
        if str(e.get("host") or "") == UNKNOWN and se and se != UNKNOWN and se not in wanted:
            wanted.append(se)
    asked, unasked = wanted[:LOOKUP], wanted[LOOKUP:]
    ask = incident.Asker(call, incident.CALL_TIMEOUT, incident.TOTAL_BUDGET)
    found: Dict[str, str] = {}
    for k, se in enumerate(asked):
        got, why = await ask(f"vcenter_se_host_{k + 1}", "vcenter_query", {"request": REQUEST, "name": se})
        host = "" if why else vcenter_host(got, se)
        if host:
            found[se] = host
    if not found:
        return payload, "none"
    lines, start, end = table
    rows = list(lines[start:end])
    new_engines = []
    filled = 0
    for k, e in enumerate(engines):
        se = str(e.get("se") or "").strip()
        if str(e.get("host") or "") == UNKNOWN and se in found:
            rows[k] = _with_host(rows[k], found[se], _SHAPES[kind][2])
            new_engines.append(dict(e, host=found[se]))
            filled += 1
        else:
            new_engines.append(e)
    left = sum(1 for e in new_engines if str(e.get("host") or "") == UNKNOWN)
    said = [f"서비스 엔진 호스트 칸 {filled}곳은 Avi 가 배치 호스트를 주지 않아(VCF 통합 서비스 엔진) vCenter 에서 같은 이름의 "
            "VM 이 올라 있는 호스트를 읽었습니다."]
    if left:
        said.append(f"'-' 인 {left}곳은 vCenter 에서도 확인 못 함"
                    + (f"(서비스 엔진 {len(unasked)}대는 묻지 않음)" if unasked else "") + ".")
    after = lines[end:]
    # Avi's own "…외 N개는 줄였습니다(상한)." stays right under its table, ours under it; a blank line first so the
    # sentence is not read as one more row of the table.
    keep = 0
    while keep < len(after) and after[keep].startswith("…"):
        keep += 1
    rest = after[keep:]
    reply = "\n".join(lines[:start] + rows + after[:keep] + ["", " ".join(said)]
                      + ([""] if rest and rest[0].strip() else []) + rest)
    if not left:
        reply = reply.replace(_AVI_NO_HOST, "", 1)
    out = dict(payload, reply=reply, engines=new_engines)
    if isinstance(payload.get("used"), dict):
        # Where Avi sent a `used`, what vCenter was asked and how each read went -- no field is added where it sent none.
        out["used"] = dict(payload["used"], se_hosts=dict(ask.read))
    room = limit or cap()
    if wire_len(out) <= room:
        return out, ""
    told = dict(payload, reply=f"{str(payload['reply']).rstrip()}\n\n{TOO_BIG}")
    return (told if wire_len(told) <= room else payload), "room"

