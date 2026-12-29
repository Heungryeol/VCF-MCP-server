"""Finish a VM's picture with NSX's half: segment -> Tier-1 -> Tier-0.

"특정 VM 토폴로지에 어떤 포트그룹에 맵핑되어 있는지, NSX 오버레이를 쓰면 어떤
T1 T0 를 통하는지" (159 lab, 2026-10-21). vcenter_query draws the VM down to
its port groups and, for an NSX-backed one, the segment -- and stops there,
because vCenter does not know the segment's gateways. It lists those segments
in `vm_topology.nsx`. NSX knows the rest (nsx_query's segment_path route), but
vCenter and NSX are separate products that share no code, so the two halves
meet here: when nsx_query is mounted the gateway asks it for each segment
in-process and writes the answer into the same reply -- one call from the
model's side, one chart, one text.

When NSX is not mounted, or the lookup fails, or NSX does not know the
segment, the line says so; the Tier-1/Tier-0 are never filled in from a
guess. The chart grammar (safe labels, Tier-0 hexagon, Tier-1 rounded box,
their colours) is NSX's topology.py, copied: products share no code and the
gateway imports none of it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("brcm_mcp.vmtopo")

# Same rule as each product's chart: these characters are syntax inside a
# mermaid node and lose the whole picture.
_UNSAFE = re.compile(r"[()\"'<>\[\]{}|@`#;\\]")
_T1_CLASS = "classDef t1 fill:#ccfbf1,stroke:#0f766e,stroke-width:2px,color:#134e4a"
_T0_CLASS = "classDef t0 fill:#dbeafe,stroke:#1d4ed8,stroke-width:2px,color:#1e3a8a,font-weight:bold"
KIND_UNREAD = "확인 못함"                     # nsx_mcp.routes.UNSURE_SEGMENT: VLAN 0 and its transport zone not read
_KIND_KO = {"overlay": "오버레이", "VLAN": "VLAN", KIND_UNREAD: "종류를 확인하지 못한"}
# At most this many segments are looked up for one VM: each lookup reads
# three NSX collections, and a VM with more NSX NICs than this is folded by
# vCenter's chart long before.
MAX_LOOKUPS = 4
# Seconds all NSX lookups for one picture may take together: a hung NSX must
# not hold vCenter's answer (CLAUDE.md rule 3). One budget, not one per
# segment -- six NSX NICs waited 40 s one after another (QA2 on #43).
def _seconds(env: str, default: float) -> float:
    # "10s" in the env file must not stop the gateway at import (A's review, low).
    try:
        return float(os.getenv(env, "") or default)
    except ValueError:
        return default


LOOKUP_TIMEOUT = _seconds("BRCM_VM_NSX_TIMEOUT", 10.0)

NOT_MOUNTED = "NSX 가 이 MCP 에 연결되어 있지 않아 Tier-1·Tier-0 경로는 읽지 못했습니다."
FAILED = "NSX 조회가 실패해 Tier-1·Tier-0 경로는 읽지 못했습니다."
SLOW = "NSX 가 제때 답하지 않아 Tier-1·Tier-0 경로는 읽지 못했습니다."
# Not "NSX 에 없음": project and VPC subnets are not in /infra/segments (QA on #43).
UNKNOWN = ("NSX 기본 세그먼트 목록(/infra/segments)에서 찾지 못해 Tier-1·Tier-0 경로를 알 수 없습니다"
           "(프로젝트·VPC 서브넷일 수 있음).")
AMBIGUOUS = ("NSX 에 이름이 같은 세그먼트가 여럿이고 vCenter 가 준 id 로 가려지지 않아 "
             "Tier-1·Tier-0 를 고르지 않았습니다.")
OVER_LIMIT = "한 번에 세그먼트 {n}개까지만 NSX 에 묻습니다 — \"{seg} 세그먼트의 T1 T0 경로\" 로 따로 물어보세요."
FOLDED = "응답 상한 때문에 그림에는 Tier-1·Tier-0 을 넣지 못했고, 위 줄에만 적었습니다."


def safe(label: str) -> str:
    text = _UNSAFE.sub(" ", str(label or ""))
    text = text.lstrip("/ ").strip()
    return re.sub(r"\s+", " ", text) or "-"


def wire_len(payload: Any) -> int:
    """The size the products measure their cap in: indented JSON, Korean intact."""
    return len(json.dumps(payload, ensure_ascii=False, default=str, indent=2))


def first_fitting(candidates, limit: int):
    """The first candidate payload whose wire size is within `limit`, or None when none is: the chart
    follow-up tries the fullest shape first and settles for less (the merges do too, with their chips:
    fullest_fitting)."""
    for out in candidates:
        if wire_len(out) <= limit:
            return out
    return None


def fitting_or_last(candidates, limit: int, empty=None):
    """The first candidate payload whose wire size is within `limit`, else the LAST one -- not None.

    For the ladders whose last rung is the smallest shape there is and still an answer (the infrastructure
    tables, the versions table): it says what it left out, and sending it a little over the cap beats sending
    nothing. first_fitting's callers have something else to fall back to and need the None. infra.py and
    infraver.py each spelled this loop out; one place, so the two cannot come to disagree about the edge
    (exactly at the cap fits). `candidates` is read once and only as far as the first fit (a generator is fine:
    the shapes after it are never composed). `empty` is what goes out when there is no candidate at all.
    """
    out = empty
    for out in candidates:
        if wire_len(out) <= limit:
            return out
    return out


def fullest_fitting(base: Dict[str, Any], replies: Iterable[str], chips: List[str], limit: int) -> Dict[str, Any]:
    """`base` with the fullest of `replies` (fullest first) that fits `limit`, the follow-up chips with it.

    The one ladder of the merged answers (incident, issues): the reply gives up detail first, WITH the chips
    on; the chips go only when no reply fits beside them, and then the fullest reply that fits alone is sent.
    Past every size the smallest reply goes out without chips -- it still answers. Each build() spelled this
    as its own generator and then built every candidate a second time to find that last one; `replies` is
    read once here (a generator is fine) and each reply is composed once.

    `replies` is never empty: both callers pass a ladder of fixed length (with none, `base` would go out
    with no reply at all).
    """
    # The second pass starts only after the first has read `replies` to the end, so it walks the list.
    made: List[str] = []
    out: Dict[str, Any] = dict(base)
    for reply in replies:
        made.append(reply)
        out = dict(base, reply=reply, next=list(chips))
        if wire_len(out) <= limit:
            return out
    for reply in made:
        out = dict(base, reply=reply)
        if wire_len(out) <= limit:
            return out
    return out


def vcenter_cap() -> int:
    """vCenter's own answer cap: the merged reply is vCenter's answer and keeps its limit -- scaled by the model length
    the way vCenter's own Config reads it (#990)."""
    from .incident import scaled
    try:
        return scaled(int(os.getenv("VC_MAX_RESPONSE_CHARS", "") or 2800))
    except ValueError:
        return scaled(2800)


def segments_of(payload: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The NSX segments a vcenter_query VM picture left for NSX, or []."""
    info = (payload or {}).get("vm_topology")
    if not isinstance(info, dict):
        return []
    return [s for s in info.get("nsx") or [] if isinstance(s, dict) and s.get("segment")]


def is_vm_topology(payload: Optional[Dict[str, Any]]) -> bool:
    return isinstance((payload or {}).get("vm_topology"), dict) and isinstance((payload or {}).get("reply"), str)


# nsx_query's lookup marker (a copy of nsx_mcp.query.SEGMENT_PATH_MARK; the test checks they are
# equal): NSX goes straight to the segment's path, whatever words the segment's name holds.
SEGMENT_PATH_MARK = "[segment-path]"


def nsx_request(segment: str, scope: str = "") -> str:
    """The marked lookup nsx_query answers with the segment's path as data,
    with the VCF domain in front when the picture came from another domain."""
    return f"{scope} {segment} 세그먼트의 Tier-1 Tier-0 경로 {SEGMENT_PATH_MARK}".strip()


def path_row(payload: Optional[Dict[str, Any]], segment: Dict[str, Any]) -> Tuple[str, Optional[Dict[str, Any]]]:
    """("ok", row) | ("unknown", None) | ("ambiguous", None) | ("failed", None) from an nsx_query answer.

    The id vCenter gives (policy path, unique id) decides first; a display
    name only when exactly one segment carries it. Two "seg-dup" on different
    Tier-1s drew the first one's gateways with confidence (QA on #43); a
    partial name match is never the segment.
    """
    if not isinstance(payload, dict) or payload.get("error") or "segment_path" not in payload:
        return "failed", None
    rows = [r for r in payload.get("segment_path") or [] if isinstance(r, dict)]
    if not rows:
        return "unknown", None
    for sid in (str(segment.get("id") or "").strip().lower(), str(segment.get("ls") or "").strip().lower()):
        if not sid:
            continue
        by_id = [r for r in rows if sid in {str(r.get(k) or "").lower() for k in ("id", "path", "unique_id")}]
        if len(by_id) == 1:
            return "ok", by_id[0]
    if str(segment.get("id") or "").startswith("/"):
        # A policy path names exactly one segment. Not found in /infra/segments,
        # it is a project's or a VPC's, and a same-named /infra segment is
        # another one (A's review #2): never fall back to the name.
        return "unknown", None
    want = str(segment.get("segment") or "").lower()
    exact = [r for r in rows if str(r.get("name") or "").lower() == want and r.get("match") != "partial"]
    if len(exact) == 1:
        return "ok", exact[0]
    return ("ambiguous", None) if len(exact) > 1 else ("unknown", None)


def _seg_words(row: Dict[str, Any]) -> str:
    kind = _KIND_KO.get(str(row.get("type")), str(row.get("type") or ""))
    extra = [x for x in (row.get("subnet"), f"VLAN {row['vlan']}" if row.get("vlan") else "") if x]
    return f"NSX {kind} 세그먼트".replace("  ", " ") + "".join(f", {x}" for x in extra)


def resolved_line(head: str, segment: str, row: Dict[str, Any]) -> str:
    """"NIC 2 → seg-test (NSX 오버레이 세그먼트, 192.168.202.1/24) → Tier-1 t1 → Tier-0 t0".

    The segment is named as NSX names it; the port group too when vCenter
    shows it under another name (a suffixed dvPG, QA on #43).
    """
    shown = str(row.get("name") or segment)
    start = f"{head} → {shown} ({_seg_words(row)}" + (f", 포트그룹 {segment}" if shown != segment else "") + ")"
    attached = row.get("attached")
    if attached == "tier1":
        tail = f"Tier-1 {row.get('tier1')} → " + (f"Tier-0 {row['tier0']}" if row.get("tier0")
                                                  else "Tier-0 에 연결되지 않음")
        return f"{start} → {tail}"
    if attached == "tier0":
        return f"{start} → Tier-0 {row.get('tier0')} (Tier-1 없이 Tier-0 에 직접 연결)"
    if str(row.get("type")) in ("VLAN", KIND_UNREAD):
        return f"{start} — NSX 게이트웨이에 연결되지 않음"
    return f"{start} — 게이트웨이에 연결되지 않음 (격리된 세그먼트)"


def _line_index(lines: List[str], nic: int) -> int:
    # "NIC 2 → ..." / "NIC 2 (연결 끊김) → ...", or "네트워크 2 → ..." when vCenter
    # could not read the adapters and listed the VM's networks instead.
    for i, line in enumerate(lines):
        if line.startswith((f"NIC {nic} ", f"네트워크 {nic} ")):
            return i
    return -1


def _patch_text(reply: str, seg: Dict[str, Any], status: str, row: Optional[Dict[str, Any]],
                reason: str) -> str:
    """Rewrite this NIC's line under the chart; the chart block is left alone."""
    # Below the chart's closing fence; the whole reply when vCenter had to answer without a chart.
    fence_end = reply.rfind("```")
    cut = fence_end + 3 if fence_end >= 0 else 0
    head_part, text_part = reply[:cut], reply[cut:]
    lines = text_part.split("\n")
    i = _line_index(lines, int(seg.get("nic") or 0))
    if i < 0:
        return reply
    line = lines[i]
    nic_head = line.split(" → ", 1)[0]
    if status == "ok" and row is not None:
        lines[i] = resolved_line(nic_head, str(seg["segment"]), row)
    else:
        # vCenter's line ends "— <where to ask>"; the reason takes its place.
        lines[i] = (line.rsplit(" — ", 1)[0] if " — " in line else line) + " — " + reason
    return head_part + "\n".join(lines)


def _chart_bounds(reply: str) -> Tuple[int, int, str]:
    """(start, end, kind) of the chart body inside its fences, kind "mermaid"/"text"/""."""
    for kind in ("mermaid", "text"):
        open_ = f"```{kind}\n"
        start = reply.find(open_)
        if start >= 0:
            body = start + len(open_)
            end = reply.find("\n```", body)
            if end > 0:
                return body, end, kind
    return -1, -1, ""


def _seg_label(seg: Dict[str, Any], row: Optional[Dict[str, Any]]) -> str:
    base = ("NSX 네트워크: " if seg.get("kind") == "opaque" else "NSX 세그먼트: ") + str(
        (row or {}).get("name") or seg["segment"])
    if row is None:
        return base
    extra = [x for x in (_KIND_KO.get(str(row.get("type")), ""), row.get("subnet"),
                         f"VLAN {row['vlan']}" if row.get("vlan") else "") if x]
    if row.get("attached") == "none":
        extra.append("NSX 게이트웨이 없음" if str(row.get("type")) in ("VLAN", KIND_UNREAD) else "게이트웨이 없음")
    return base + "".join(f" · {x}" for x in extra)


def _patch_mermaid(body: str, found: List[Tuple[Dict[str, Any], Dict[str, Any]]], styled: bool) -> str:
    lines = body.split("\n")
    plain = not any(line.startswith("classDef ") for line in lines)
    t1_ids: Dict[str, str] = {}
    t0_ids: Dict[str, str] = {}
    nodes: List[str] = []
    edges: List[str] = []
    for seg, row in found:
        sid = f"s{int(seg.get('nic') or 0)}"
        for k, line in enumerate(lines):
            if re.match(rf"^{sid}\[", line):
                lines[k] = f"{sid}[{safe(_seg_label(seg, row))}]"
        t0 = str(row.get("tier0") or "")
        t1 = str(row.get("tier1") or "")
        if t0 and t0 not in t0_ids:
            t0_ids[t0] = f"g0{len(t0_ids) + 1}"
            nodes.append(f"{t0_ids[t0]}" + ("[" if plain else "{{") + safe(f"Tier-0: {t0}")
                         + ("]" if plain else "}}"))
        if row.get("attached") == "tier1" and t1:
            if t1 not in t1_ids:
                t1_ids[t1] = f"g1{len(t1_ids) + 1}"
                label = f"Tier-1: {t1}" + ("" if t0 else " · Tier-0 없음")
                nodes.append(f"{t1_ids[t1]}" + ("[" if plain else "(") + safe(label) + ("]" if plain else ")"))
                if t0:
                    edges.append(f"{t1_ids[t1]}" + ("-->" if plain else "==>") + t0_ids[t0])
            edges.append(f"{sid}-->{t1_ids[t1]}")
        elif row.get("attached") == "tier0" and t0:
            edges.append(f"{sid}-->{t0_ids[t0]}")
    if not nodes:
        return "\n".join(lines)
    at = next((k for k, line in enumerate(lines) if line.startswith(("classDef ", "class "))), len(lines))
    lines[at:at] = nodes + edges
    if styled and not plain:
        if t1_ids:
            lines += [_T1_CLASS, f"class {','.join(t1_ids.values())} t1"]
        if t0_ids:
            lines += [_T0_CLASS, f"class {','.join(t0_ids.values())} t0"]
    return "\n".join(lines)


def _patch_tree(body: str, found: List[Tuple[Dict[str, Any], Dict[str, Any]]]) -> str:
    """Hang Tier-1/Tier-0 under each segment's line in the box-drawing tree."""
    lines = body.split("\n")
    for seg, row in found:
        want = safe(("NSX 네트워크: " if seg.get("kind") == "opaque" else "NSX 세그먼트: ") + str(seg["segment"]))
        for k, line in enumerate(lines):
            m = re.match(r"^(.*?)(├─ |└─ )(.*)$", line)
            if not m or m.group(3) != want:
                continue
            lines[k] = m.group(1) + m.group(2) + safe(_seg_label(seg, row))
            child = m.group(1) + ("│  " if m.group(2) == "├─ " else "   ")
            extra: List[str] = []
            if row.get("attached") == "tier1":
                extra.append(child + "└─ " + safe(f"Tier-1: {row.get('tier1')}"))
                if row.get("tier0"):
                    extra.append(child + "   └─ " + safe(f"Tier-0: {row['tier0']}"))
            elif row.get("attached") == "tier0":
                extra.append(child + "└─ " + safe(f"Tier-0: {row.get('tier0')}"))
            lines[k + 1:k + 1] = extra
            break
    return "\n".join(lines)


def merge(payload: Dict[str, Any], results: List[Tuple[Dict[str, Any], str, Optional[Dict[str, Any]], str]],
          cap: int) -> Dict[str, Any]:
    """vCenter's answer with each segment's outcome written in, within `cap`.

    Args:
        payload: vcenter_query's VM picture.
        results: (segment entry, status "ok"|"unknown"|"failed"|"unmounted",
            NSX row or None, reason sentence) per segment.
        cap: The wire cap the merged answer keeps.

    Returns:
        A new payload. The chart gains the Tier-1/Tier-0 nodes when there is
        room (styled, then plain, then not at all -- said in the text); every
        NIC line says what NSX answered or why it could not.
    """
    reply = str(payload.get("reply") or "")
    text_reply = reply
    for seg, status, row, reason in results:
        text_reply = _patch_text(text_reply, seg, status, row, reason)
    found = [(seg, row) for seg, status, row, _ in results if status == "ok" and row is not None]
    out = dict(payload)
    answered = {f"{seg['segment']} 세그먼트의 T1 T0 경로".lower() for seg, status, _, _ in results
                if status in ("ok", "unmounted", "unknown")}
    out["next"] = [q for q in payload.get("next") or [] if str(q).lower() not in answered]
    if not out["next"]:
        out.pop("next", None)
    start, end, kind = _chart_bounds(text_reply)
    candidates: List[str] = []
    if found and kind == "mermaid":
        body = text_reply[start:end]
        candidates = [text_reply[:start] + _patch_mermaid(body, found, styled) + text_reply[end:]
                      for styled in (True, False)]
    elif found and kind == "text":
        candidates = [text_reply[:start] + _patch_tree(text_reply[start:end], found) + text_reply[end:]]
    for reply_try in candidates:
        out["reply"] = reply_try
        if wire_len(out) <= cap:
            return out
    out["reply"] = text_reply + (("\n\n" + FOLDED) if found and candidates else "")
    if wire_len(out) > cap:
        out.pop("next", None)
    return out


Lookup = Callable[[str, str], Awaitable[Optional[Dict[str, Any]]]]


async def complete(payload: Dict[str, Any], lookup: Optional[Lookup], cap: Optional[int] = None) -> Dict[str, Any]:
    """Ask NSX for each segment of a VM picture and merge the answers.

    Args:
        payload: vcenter_query's answer; returned unchanged when it carries
            no NSX segment.
        lookup: lookup(request, name) -> nsx_query's payload; None when
            nsx_query is not mounted.
        cap: The wire cap; vCenter's (VC_MAX_RESPONSE_CHARS) by default.
    """
    segs = segments_of(payload)
    if not segs:
        return payload
    # An answer from another VCF domain carries its key (fleet.py); naming it
    # sends the NSX lookup to that domain's NSX, not the default one.
    scope = str(payload.get("target") or "").strip()

    loop = asyncio.get_running_loop()
    deadline = loop.time() + LOOKUP_TIMEOUT

    async def ask(key: str) -> Optional[Dict[str, Any]]:
        left = deadline - loop.time()
        if left <= 0:
            raise asyncio.TimeoutError
        return await asyncio.wait_for(lookup(nsx_request(key, scope), key), left)

    timed_out = False

    # One lookup per segment, however many NICs sit on it (QA on #43).
    outcome: Dict[str, Tuple[str, Optional[Dict[str, Any]], str]] = {}
    order: List[str] = []
    def key_of(seg: Dict[str, Any]) -> str:
        return str(seg.get("id") or seg.get("ls") or seg["segment"])

    for seg in segs:
        key = key_of(seg)
        if key not in outcome and key not in order:
            order.append(key)
    for n, key in enumerate(order):
        seg = next(s for s in segs if key_of(s) == key)
        if lookup is None:
            outcome[key] = ("unmounted", None, NOT_MOUNTED)
            continue
        if n >= MAX_LOOKUPS:
            outcome[key] = ("skipped", None, OVER_LIMIT.format(n=MAX_LOOKUPS, seg=seg["segment"]))
            continue
        if timed_out:
            # NSX did not answer the last one in time: the rest are not asked.
            outcome[key] = ("failed", None, SLOW)
            continue
        try:
            status, row = "unknown", None
            policy_path = str(seg.get("id") or "").startswith("/")
            first = str(seg.get("id") or seg.get("ls") or "")
            if first:
                status, row = path_row(await ask(first), seg)
            if status == "unknown" and not policy_path and first != str(seg["segment"]):
                # Only for a logical switch id (or none): NSX may not list it as
                # unique_id, and the port group's name is then the display name.
                # A policy path that is not found stays unknown (A's review #2).
                status, row = path_row(await ask(str(seg["segment"])), seg)
        except asyncio.TimeoutError:
            log.warning("vm topology: NSX gave no answer for %r within %gs", seg.get("segment"), LOOKUP_TIMEOUT)
            timed_out = True
            outcome[key] = ("failed", None, SLOW)
            continue
        except Exception:  # noqa: BLE001 - a failed lookup is said in the line
            log.exception("vm topology: NSX lookup for %r failed", seg.get("segment"))
            status, row = "failed", None
        outcome[key] = (status, row, {"ok": "", "unknown": UNKNOWN, "ambiguous": AMBIGUOUS}.get(status, FAILED))
    results = []
    for seg in segs:
        status, row, reason = outcome[key_of(seg)]
        results.append((seg, status, row, reason))
    return merge(payload, results, cap or vcenter_cap())
