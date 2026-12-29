"""The questions the demo asks, each pinned to the NSX endpoint that answers it.

Why a table and not the search: the spec has 5,195 operations and the
sentence "보안 그룹 목록" ranked identity-group associations first, "엣지
클러스터" the Avi controller, "트랜스포트 노드 상태" a segment port's state
(2026-10-07, real 9.1.1 spec). The demo questions are a few dozen; each one
is written down here with its path, the columns a person wants to see, and
the Korean and English words that select it. Everything else still falls
through to the search.

A route reads one or two collections, shapes each record into a flat row,
narrows the rows to a name or a condition found in the sentence, and hands
back rows plus the words for the headline. Paging and the table are done
by the caller (tools.NsxQuery), the same way for every route.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import leftout, uplinks
from .shape import _NAME_TOKEN, _NOT_A_NAME, epoch_ms, leaf, markdown_table

log = logging.getLogger(__name__)

POLICY = "/policy/api/v1"
MANAGER = "/api/v1"
ENFORCEMENT = "/infra/sites/default/enforcement-points/default"

Row = Dict[str, Any]
Shaper = Callable[[Dict[str, Any]], Row]
Refiner = Callable[[List[Row], str], List[Row]]


@dataclass
class Route:
    """One pinned question.

    Attributes:
        key: Stable name, used in `used.query` and tests.
        words: Synonym groups; every group must have one word present in
            the sentence (spaces and punctuation removed, lower-cased). A
            word starting with "=" must stand alone in the sentence.
        path: The collection to read (absolute API path).
        shape: Record -> row.
        columns: Row keys to show, most important first.
        subject: Korean noun for the headline ("세그먼트").
        unit: Counter word for the headline.
        note: One English sentence for the model about what this is.
        refine: Narrow the rows by what the sentence asks (severity, type).
        params: Query parameters for the read.
        detail_path: For a named object, the per-object path with "{id}";
            None means the list row is the detail.
        exclude: Words that veto this route when present.
        rank: Added to the group count when routes compete; a one-group
            route that must beat a two-group sibling carries 2.
    """
    key: str
    words: List[List[str]]
    path: str
    shape: Shaper
    columns: List[str]
    subject: str
    unit: str = "개"
    note: str = ""
    refine: Optional[Refiner] = None
    params: Dict[str, Any] = field(default_factory=dict)
    exclude: List[str] = field(default_factory=list)
    name_field: str = "name"
    sort_default: str = ""
    rank: int = 0
    # Excluded words are looked for with object names taken out: "seg-avi-data 세그먼트의
    # Tier-1 Tier-0 경로" names a segment; "avi" there is no Avi question.
    exclude_outside_names: bool = False


# --------------------------------------------------------------------------
# Shapers: one NSX record -> one flat row. Fields are read defensively; the
# spec says what a record may carry, the lab says what it does.

def _get(record: Dict[str, Any], *keys: str, default: Any = "") -> Any:
    """Nested lookup: _get(r, "a", "b") is r["a"]["b"] or the default."""
    cur: Any = record
    for key in keys:
        if not isinstance(cur, dict) or key not in cur:
            return default
        cur = cur[key]
    return cur if cur is not None else default


def _tags(record: Dict[str, Any]) -> str:
    tags = record.get("tags") or []
    out = []
    for t in tags:
        scope, tag = t.get("scope"), t.get("tag")
        out.append(f"{scope}={tag}" if scope else str(tag))
    return ", ".join(out)


UNSURE_SEGMENT = "확인 못함"


def untagged(r: Dict[str, Any]) -> bool:
    """A segment whose only VLAN id is 0: an untagged VLAN segment and an overlay one can both say so."""
    vlans = r.get("vlan_ids") or []
    return bool(vlans) and all(str(v).strip() == "0" for v in vlans)


def segment_row(r: Dict[str, Any]) -> Row:
    subnets = r.get("subnets") or []
    gateways = [s.get("gateway_address") for s in subnets if s.get("gateway_address")]
    networks = [s.get("network") for s in subnets if s.get("network")]
    vlans = r.get("vlan_ids") or []
    if untagged(r):                                        # `_zone_kind`: NsxQuery._mark_segments, from the transport zone
        kind = r.get("_zone_kind") or UNSURE_SEGMENT
    else:
        kind = "VLAN" if vlans else ("overlay" if r.get("connectivity_path") or r.get("transport_zone_path") else "")
    return {
        "name": r.get("display_name") or r.get("id"),
        "gateway": leaf(r.get("connectivity_path")),
        "subnet": ", ".join(networks) or ", ".join(gateways),
        "gateway_ip": ", ".join(gateways),
        "transport_zone": leaf(r.get("transport_zone_path")),
        "type": kind or r.get("type", ""),
        "vlan": ", ".join(str(v) for v in vlans),
        "admin_state": r.get("admin_state", ""),
        "path": r.get("path", ""),
    }


def tier0_row(r: Dict[str, Any]) -> Row:
    return {
        "name": r.get("display_name") or r.get("id"),
        "tier": "Tier-0",
        "ha_mode": r.get("ha_mode", ""),
        "failover_mode": r.get("failover_mode", ""),
        "transit_subnets": ", ".join(r.get("transit_subnets") or []),
        "path": r.get("path", ""),
    }


def tier1_row(r: Dict[str, Any]) -> Row:
    adv = r.get("route_advertisement_types") or []
    return {
        "name": r.get("display_name") or r.get("id"),
        "tier": "Tier-1",
        "tier0": leaf(r.get("tier0_path")),
        "ha_mode": r.get("ha_mode", ""),
        "failover_mode": r.get("failover_mode", ""),
        "route_advertisement": ", ".join(a.replace("TIER1_", "") for a in adv),
        "path": r.get("path", ""),
    }


def segment_paths(t0s: List[Dict[str, Any]], t1s: List[Dict[str, Any]],
                  segs: List[Dict[str, Any]]) -> List[Row]:
    """Each segment's way out: segment -> Tier-1 -> Tier-0, by display name.

    "seg-test 는 어느 T1, T0 를 통해?" needs two hops the segment list does
    not hold: the segment knows its gateway (connectivity_path), the Tier-1
    knows its Tier-0 (tier0_path). Paths carry ids, and automation-made
    gateways have UUID ids, so both hops are mapped to display names. A
    segment on a Tier-0 directly, a Tier-1 with no Tier-0 and a segment with
    no gateway at all are said as such ("attached"), never filled in.

    Returns:
        Rows with name (the segment), type, subnet, vlan, tier1, tier0, attached
        ("tier1" | "tier0" | "none"), plus _id, _unique_id and _path for
        matching an id the caller got from vCenter.
    """
    t0_name = {}
    for g in t0s:
        shown = str(g.get("display_name") or g.get("id") or "")
        for key in (g.get("id"), g.get("path")):
            if key:
                t0_name[str(key)] = shown
    t1_info = {}
    for g in t1s:
        info = (str(g.get("display_name") or g.get("id") or ""), str(g.get("tier0_path") or ""))
        for key in (g.get("id"), g.get("path")):
            if key:
                t1_info[str(key)] = info
    rows: List[Row] = []
    for s in segs:
        r = segment_row(s)
        conn = str(s.get("connectivity_path") or "")
        tier1 = tier0 = ""
        attached = "none"
        if "/tier-1s/" in conn:
            attached = "tier1"
            name, t0_path = t1_info.get(conn) or t1_info.get(leaf(conn)) or (leaf(conn), "")
            tier1 = name
            if t0_path:
                tier0 = t0_name.get(t0_path) or t0_name.get(leaf(t0_path)) or leaf(t0_path)
        elif "/tier-0s/" in conn:
            attached = "tier0"
            tier0 = t0_name.get(conn) or t0_name.get(leaf(conn)) or leaf(conn)
        rows.append({
            "name": r["name"],
            # gateway_ip first: "192.168.202.1/24" is how the NSX UI and the
            # lab notes name a segment's subnet; the network form is the fallback.
            "subnet": r.get("gateway_ip") or r.get("subnet") or "",
            "type": r.get("type") or "",
            "vlan": r.get("vlan") or "",
            "tier1": tier1, "tier0": tier0, "attached": attached,
            "_id": str(s.get("id") or ""), "_unique_id": str(s.get("unique_id") or ""),
            "_path": str(s.get("path") or ""),
        })
    return rows


def pick_segment(rows: List[Row], name: str) -> List[Row]:
    """The rows for one segment named by display name, id, policy path or
    unique id (vCenter's NSX port group carries the last two), exact first."""
    wanted = (name or "").strip().lower()
    if not wanted:
        return rows
    # An id names one segment; a display name can name several (two "seg-dup"
    # on different Tier-1s, QA on #43). Each row says how it matched ("_match":
    # id | name | partial) so a caller never takes a partial or shared name
    # for the segment it was given.
    by_id = [r for r in rows if any(str(r.get(k, "")).lower() == wanted for k in ("_id", "_unique_id", "_path"))
             or ("/" in wanted and str(r.get("_path", "")).lower().endswith(wanted))]
    if by_id:
        return [dict(r, _match="id") for r in by_id]
    exact = [r for r in rows if str(r.get("name", "")).lower() == wanted]
    if exact:
        return [dict(r, _match="name") for r in exact]
    return [dict(r, _match="partial") for r in rows if wanted in str(r.get("name", "")).lower()]


def transport_zone_row(r: Dict[str, Any]) -> Row:
    return {
        "name": r.get("display_name") or r.get("id"),
        "type": (r.get("tz_type") or "").replace("_STANDARD", ""),
        "default": bool(r.get("is_default")),
        "path": r.get("path", ""),
    }


def edge_cluster_row(r: Dict[str, Any]) -> Row:
    members = r.get("members") or []
    return {
        "name": r.get("display_name") or r.get("id"),
        "members": len(members),
        "deployment_type": r.get("deployment_type", ""),
        "member_node_type": r.get("member_node_type", ""),
        "id": r.get("id", ""),
    }


def transport_node_row(r: Dict[str, Any]) -> Row:
    info = r.get("node_deployment_info") or {}
    kind = info.get("resource_type") or ""
    ips = info.get("ip_addresses") or []
    return {
        "name": r.get("display_name") or info.get("display_name") or r.get("id"),
        "type": {"HostNode": "host", "EdgeNode": "edge"}.get(kind, kind),
        "ip": ", ".join(ips),
        "os": info.get("os_type", "") or _get(info, "os_type"),
        "id": r.get("id", ""),
    }


def tep_row(node: Dict[str, Any], state: Dict[str, Any]) -> Row:
    """One transport node with the TEP addresses its host switches have realized (HostSwitchState.endpoints)."""
    ips: List[str] = []
    switches: List[str] = []
    for sw in state.get("host_switch_states") or []:
        ends = [e for e in (sw.get("endpoints") or []) if isinstance(e, dict)] if isinstance(sw, dict) else []
        got = [str(ip) for e in ends for ip in (e.get("ip"), _get(e, "ipv6", "ipv6")) if ip]
        if got:
            ips += got
            switches.append(str(sw.get("host_switch_name") or "-"))
    row = transport_node_row(node)
    return {"name": row["name"], "type": row["type"], "tep_ip": ", ".join(ips) or "-", "switch": ", ".join(switches) or "-"}


_POOL_USAGE = (("available", "available_ips"), ("allocated", "allocated_ip_allocations"), ("total", "total_ips"))


def ip_pool_row(r: Dict[str, Any]) -> Row:
    usage = r.get("pool_usage") if isinstance(r.get("pool_usage"), dict) else {}      # PolicyPoolUsage, spec 9.1.1; unseen on a lab
    return {
        "name": r.get("display_name") or r.get("id"),
        **{column: usage[key] for column, key in _POOL_USAGE if isinstance(usage.get(key), int)},
        "description": r.get("description", ""),
        "tags": _tags(r),
        "path": r.get("path", ""),
    }


# Without it NSX leaves rule_count out of the policy lists (ListSecurityPoliciesForDomain, ListGatewayPoliciesForDomain).
RULE_COUNT = {"include_rule_count": "true"}


def security_policy_row(r: Dict[str, Any]) -> Row:
    scope = r.get("scope") or []
    # NSX fills rule_count only when the list is read with include_rule_count, and a list never carries the rules: a
    # missing count said "0" for every policy of a manager whose policies all had rules (158, 12-28). Not told is "-".
    count = r.get("rule_count")
    if count is None and isinstance(r.get("rules"), list):
        count = len(r["rules"])
    return {
        "name": r.get("display_name") or r.get("id"),
        "category": r.get("category", ""),
        "rules": "-" if count is None else count,
        "sequence": r.get("sequence_number", ""),
        "applied_to": ", ".join(leaf(s) for s in scope) or "DFW",
        "locked": bool(r.get("locked")),
        "stateful": r.get("stateful", ""),
        "path": r.get("path", ""),
    }


def gateway_policy_row(r: Dict[str, Any]) -> Row:
    """A gateway policy is never on the DFW: with no scope of its own its gateway is on its rules (the 9.1.1 spec keeps a
    policy's own scope to security and redirection policies), which NsxQuery._gateways_of_policies reads."""
    row = security_policy_row(r)
    if not r.get("scope"):
        row["applied_to"] = "-"
    # What NsxQuery._gateways_of_policies fills `applied_to` from, for the rows an answer shows. No rule, no gateway: nothing to read.
    row["_scope"] = list(r.get("scope") or [])
    row["_rules_of"] = "" if r.get("scope") or row["rules"] == 0 else str(r.get("id") or "")
    return row


def rule_row(r: Dict[str, Any]) -> Row:
    def names(paths: Any) -> str:
        items = paths or []
        return ", ".join("ANY" if p == "ANY" else leaf(p) for p in items) or "ANY"
    return {
        "seq": r.get("sequence_number", ""),
        "name": r.get("display_name") or r.get("id"),
        "source": names(r.get("source_groups")),
        "destination": names(r.get("destination_groups")),
        "services": names(r.get("services")),
        "action": r.get("action", ""),
        "direction": r.get("direction", ""),
        "disabled": bool(r.get("disabled")),
        "logged": bool(r.get("logged")),
    }


def _expression_text(expr: Any) -> str:
    """A group's membership criteria in one line."""
    parts: List[str] = []
    for e in expr or []:
        kind = e.get("resource_type", "")
        if kind == "Condition":
            parts.append(f"{e.get('member_type','')}.{e.get('key','')} "
                         f"{e.get('operator','')} {e.get('value','')}".strip())
        elif kind == "PathExpression":
            parts.append(f"paths: {', '.join(leaf(p) for p in e.get('paths') or [])}")
        elif kind == "IPAddressExpression":
            ips = e.get("ip_addresses") or []
            parts.append(f"ip: {', '.join(ips[:4])}" + (" …" if len(ips) > 4 else ""))
        elif kind == "MACAddressExpression":
            parts.append(f"mac: {len(e.get('mac_addresses') or [])}")
        elif kind == "ConjunctionOperator":
            parts.append(e.get("conjunction_operator", ""))
        elif kind == "NestedExpression":
            parts.append("(" + _expression_text(e.get("expressions")) + ")")
        elif kind:
            parts.append(kind)
    return " ".join(p for p in parts if p)


def group_row(r: Dict[str, Any]) -> Row:
    return {
        "name": r.get("display_name") or r.get("id"),
        "criteria": _expression_text(r.get("expression")),
        "type": ", ".join(r.get("group_type") or []) or "generic",
        "tags": _tags(r),
        "path": r.get("path", ""),
    }


def group_vm_row(r: Dict[str, Any]) -> Row:
    return {
        "name": r.get("display_name") or r.get("id"),
        "power_state": (r.get("power_state") or "").replace("VM_", "").lower(),
        "host": r.get("host_id", ""),
        "external_id": r.get("external_id", ""),
    }


def passthrough_row(r: Dict[str, Any]) -> Row:
    """Rows the reader already shaped (edge status, BGP, DFW path)."""
    return dict(r)


def service_row(r: Dict[str, Any]) -> Row:
    entries = r.get("service_entries") or []
    ports: List[str] = []
    for e in entries:
        proto = e.get("l4_protocol") or e.get("resource_type", "").replace("ServiceEntry", "")
        dports = e.get("destination_ports") or []
        ports.append(f"{proto} {', '.join(dports)}".strip())
    return {
        "name": r.get("display_name") or r.get("id"),
        "entries": "; ".join(ports),
        "default": bool(r.get("is_default")),
        "path": r.get("path", ""),
    }


def alarm_row(r: Dict[str, Any]) -> Row:
    return {
        "severity": r.get("severity", ""),
        "feature": r.get("feature_display_name") or r.get("feature_name", ""),
        "event": r.get("event_type_display_name") or r.get("event_type", ""),
        # Ids too: "certificate_expiration_approaching 알람" names the event id
        # while `event` shows the display name.
        "event_id": r.get("event_type", ""),
        "feature_id": r.get("feature_name", ""),
        "node": r.get("node_display_name") or r.get("node_id", ""),
        "status": r.get("status", ""),
        "last_reported": epoch_ms(r.get("last_reported_time")),
        "summary": (r.get("summary") or "")[:120],
        # The Alarm window's own text (#656 N-23, from #222): "… 알람 정보 상세 보여줘" came back as the same six columns
        # with fewer rows, while the operator reads Recommended Action to know what to do. Kept whole here -- the
        # detail answer cuts them to the cap -- and never shown as table columns (not in the route's `columns`).
        "description": str(r.get("description") or "").strip(),
        "recommended_action": str(r.get("recommended_action") or "").strip(),
        "kb_article": str(r.get("kb_article") or "").strip(),
        "node_ip": ", ".join(str(x) for x in (r.get("node_ip_addresses") or []) if x),
        "id": r.get("id", ""),
    }


_THRESHOLD_UNITS = {"PERCENT": "%", "DAYS": "일", "SECONDS": "초", "MILLISECONDS": "ms"}


def alarm_definition_row(r: Dict[str, Any]) -> Row:
    """One event NSX can raise an alarm for (MonitoringEvent of GET /api/v1/events)."""
    limit = r.get("threshold_floating_point") if r.get("is_threshold_floating_point") else r.get("threshold")
    unit = str(r.get("threshold_unit_type") or "")
    off = r.get("is_disabled")
    return {
        "severity": r.get("severity", ""),
        "feature": r.get("feature_display_name") or r.get("feature_name", ""),
        "event": r.get("event_type_display_name") or r.get("event_type", ""),
        "threshold": "" if limit is None else f"{limit}{_THRESHOLD_UNITS.get(unit, ' ' + unit if unit else '')}",
        # Watched and told to raise no alarm is not simply "yes".
        "enabled": "" if off is None else "아니오" if off else "예(알람 억제)" if r.get("suppress_alarm") else "예",
        "nodes": ", ".join(str(n).lower().replace("nsx_", "") for n in (r.get("node_types") or [])),
        "id": r.get("id", ""),
    }


# "NSX 알람 정의 보여줘" listed the three open alarms (158, 12-28). An allow-list over the whole sentence: only the bare
# list of definitions is new here -- how to change one, what one means, a severity or a subject in it stay where they were.
_ALARM_DEFINITIONS = re.compile(
    r"(?:(?:show|list|get)(?:me)?(?:all)?(?:the)?)?"
    r"(?:nsx(?:manager|매니저)?(?:의|에서|에)?)?(?:전체|모든)?"
    r"(?:(?:알람|알림|경보|이벤트)(?:의)?정의(?:들)?|(?:alarm|alert|event)definitions?)"
    r"(?:전체)?(?:목록|리스트|list)?(?:을|를|은|는|이|가)?(?:전체|모두|다)?"
    r"(?:(?:좀)?(?:보여|알려|조회해|확인해|출력해|뽑아)(?:줘|줘요|주세요|줄래|봐)?(?:요)?|조회|확인|몇개(?:야|있어|인가요|예요)?|있어)?")


def alarm_definitions_asked(request: str) -> bool:
    """Is the sentence only "show the NSX alarm definitions"?"""
    return bool(_ALARM_DEFINITIONS.fullmatch(re.sub(r"[\s?.!,~]+", "", (request or "").lower())))


# Zones with no daylight saving, usable without tzdata.
_FIXED_ZONES = {"Asia/Seoul": timezone(timedelta(hours=9), "KST"), "Asia/Tokyo": timezone(timedelta(hours=9), "JST"),
                "UTC": timezone.utc}


def _user_tz():
    """The user's calendar for licence days: NSX_TZ, default Asia/Seoul (the
    vCenter server's VC_TZ); an unknown name falls back to UTC."""
    name = os.getenv("NSX_TZ", "Asia/Seoul").strip() or "Asia/Seoul"
    try:
        return ZoneInfo(name)
    except Exception:                                   # noqa: BLE001
        # A Photon VM without tzdata has no zone files: Asia/Seoul silently
        # became UTC and a day near KST midnight came out one off (QA on #52 L4).
        if name in _FIXED_ZONES:
            return _FIXED_ZONES[name]
        log.warning("NSX_TZ %r unknown here (no tzdata?); licence days in UTC", name)
        return timezone.utc


def mask_license_key(key: Any) -> str:
    """The tail of a licence key hidden -- the Operations (#44) and vCenter
    (#46) rule: after the last '-' all '*'; without '-' the last eight."""
    k = str(key or "").strip()
    if not k:
        return "-"
    cut = k.rfind("-")
    if cut >= 0:
        return k[:cut + 1] + "*" * (len(k) - cut - 1)
    return k[:-8] + "********" if len(k) > 8 else "*" * len(k)


# Which values are keys: the Operations server's rule (product_mcp.api_client
# license_field_mask, 2026-10-21 user decision) -- a dashed 5x5 run, 32 hex or
# a 16+ run is a key; a value with a space is not ("Evaluation Mode" came back
# half starred, QA on #52 M1); a dashed 16+ run without spaces may be either
# and is masked.
_LICENSE_KEY_TOKEN = re.compile(
    r"(?<![0-9A-Za-z*])(?:[0-9A-Za-z*]{5}(?:-[0-9A-Za-z*]{5}){4,}|[0-9a-fA-F]{32}|[0-9A-Za-z*]{16,})(?![0-9A-Za-z*])")
_LICENSE_FIELD_AMBIGUOUS = re.compile(r"^(?=[^-]*-)[0-9A-Za-z*-]{16,}$")


def license_field_mask(value: Any) -> Optional[str]:
    """A licence field as it may be shown: key-shaped parts tail-masked, None
    when nothing in it is key-shaped (show it as it is)."""
    if not isinstance(value, str):
        return None
    v = value.strip()
    if _LICENSE_KEY_TOKEN.search(v):
        return _LICENSE_KEY_TOKEN.sub(lambda m: mask_license_key(m.group(0)), v)
    if _LICENSE_FIELD_AMBIGUOUS.match(v):
        return mask_license_key(v)
    return None


def shown_license_value(value: Any) -> str:
    """A key or description column: masked where key-shaped, else as given."""
    text = str(value or "").strip()
    if not text:
        return "-"
    return license_field_mask(text) or text


def shown_license_key(value: Any) -> str:
    """The key column: masked whatever its shape ("ABCDE-12345", "abcd1234")."""
    text = str(value or "").strip()
    if not text:
        return "-"
    if re.search(r"\s", text) and license_field_mask(text) is None:
        # A label with a space ("Evaluation Mode") is no key (QA M1 on the PR).
        return text
    return license_field_mask(text) or mask_license_key(text)


def license_row(r: Dict[str, Any]) -> Row:
    """One NSX licence (GET /api/v1/licenses, issue #45). `_left` (days to
    expiry) and `_eval` stay out of the table; the headline counts them."""
    # 157 (VCF 9): the licence in evaluation mode came with is_eval false and
    # description "Evaluation Mode" -- the description says what it is.
    evaluation = bool(r.get("is_eval")) or "evaluation" in str(r.get("description") or "").lower()
    left: Optional[int] = None
    day = ""
    expiry = r.get("expiry")
    if isinstance(expiry, (int, float)) and expiry > 0:
        tz = _user_tz()
        when = datetime.fromtimestamp(expiry / 1000.0, tz).date()
        day, left = when.isoformat(), (when - datetime.now(tz).date()).days
    if left is not None and left < 0:
        expires = f"{day} (만료됨, {-left}일 지남)"
    elif r.get("is_expired"):
        expires = f"{day} (만료됨)" if day else "만료됨"
    elif left == 0:
        # The day itself: "0일 남음" read as a rounding; the operator needs "today" (lab evaluation, 2026-12-15).
        expires = f"{day} (오늘 만료)"
    elif left is not None:
        expires = f"{day} ({left}일 남음)"
    elif evaluation:
        # An evaluation always runs out; no date means NSX did not say when
        # (QA on #52 M3).
        expires = "만료일 모름(평가판)"
    else:
        # Not "no expiry": NSX may simply not say (QA on #52 M4).
        expires = "만료일 정보 없음(NSX 가 주지 않음)"
    qty = r.get("quantity")
    capacity = ("무제한" if qty == 0 else f"{qty} {r.get('capacity_type') or ''}".strip()
                if qty is not None else "-")
    return {
        "product": " ".join(str(x) for x in (r.get("product_name"), r.get("product_version")) if x) or "-",
        # A key-shaped token in the description is masked too (QA on #52 L1).
        "edition": shown_license_value(r.get("description")),
        # The key column is always masked, key-shaped or not (QA on #52 L1).
        "key": shown_license_key(r.get("license_key")),
        "expires": expires,
        "evaluation": "예" if evaluation else "아니오",
        "capacity": capacity,
        "vcenters": ", ".join(str(v) for v in (r.get("vc_names") or [])) or "-",
        "_left": -1 if r.get("is_expired") and (left is None or left >= 0) else left,
        "_eval": evaluation,
    }


def cluster_node_row(r: Dict[str, Any]) -> Row:
    return r


# The HA mode as the admin says it: "엑티브 엑티브인지 엑티브 스텐바이인지" is the
# one thing the overview must answer at a glance (159, 2026-11-02). An unknown
# value is shown as sent, an absent one stays "".
_HA_LABEL = {"ACTIVE_ACTIVE": "Active/Active", "ACTIVE_STANDBY": "Active/Standby"}


def ha_label(value: Any) -> str:
    text = str(value or "")
    return _HA_LABEL.get(text, text)


# --------------------------------------------------------------------------
# sweep 2026-11-02 (docs/fleet-sweeps-20261102.md H, I, J, K): four reads for the
# customer questions. Every field below is one the 9.1.1 spec
# (specs/nsx_api.json, nsx_policy_api.json) lists for the object; a value
# the manager does not send stays "" -- never filled in.

def _yes_no(value: Any) -> str:
    """A boolean the spec defines, as the licence table says it; "" when absent."""
    if value is None:
        return ""
    return "예" if bool(value) else "아니오"


def lb_pool_summary(pool: Dict[str, Any]) -> Dict[str, Any]:
    """One LBPool as the virtual-server row cites it: member count, algorithm,
    monitors. A pool built from a group (`member_group`) has no `members`
    list, so its count is said as a group, not as 0."""
    members = pool.get("members")
    if isinstance(members, list):
        count = str(len(members))
    elif pool.get("member_group"):
        count = "그룹"
    else:
        count = ""
    monitors = [leaf(p) for p in (pool.get("active_monitor_paths") or [])]
    if pool.get("passive_monitor_path"):
        monitors.append(leaf(pool.get("passive_monitor_path")) + "(passive)")
    listed = []
    for m in members if isinstance(members, list) else []:
        ip = str(m.get("ip_address") or m.get("display_name") or "")
        port = str(m.get("port") or "")
        state = str(m.get("admin_state") or "")
        listed.append((f"{ip}:{port}" if port else ip) + (f"({state})" if state and state != "ENABLED" else ""))
    return {"name": str(pool.get("display_name") or pool.get("id") or ""),
            "members": count, "algorithm": str(pool.get("algorithm") or ""),
            "monitor": ", ".join(m for m in monitors if m), "path": str(pool.get("path") or ""),
            "member_list": ", ".join(listed)}


def lb_rows(vservers: List[Dict[str, Any]], pools: List[Dict[str, Any]]) -> List[Row]:
    """Virtual servers joined to their pools by `pool_path` (H).

    The Manager API of 3.1.2 (/api/v1/loadbalancer/virtual-servers, pools,
    monitors) and the Policy API read here describe the same objects; the
    policy read is the one 9.1 still serves. The monitor and the member
    count live on the pool, so the pool list is the one extra read, as
    the Tier-1 list is for segment_paths.
    """
    by_path: Dict[str, Dict[str, Any]] = {}
    for p in pools:
        summary = lb_pool_summary(p)
        for key in (p.get("path"), p.get("id")):
            if key:
                by_path[str(key)] = summary
    rows: List[Row] = []
    for v in vservers:
        ports = v.get("ports") or []
        ip = str(v.get("ip_address") or "")
        vip = f"{ip}:{','.join(str(p) for p in ports)}" if ip and ports else ip or ", ".join(str(p) for p in ports)
        pool_path = str(v.get("pool_path") or "")
        pool = (by_path.get(pool_path) or by_path.get(leaf(pool_path))) if pool_path else None
        if pool is not None:
            detail = ", ".join(x for x in (f"멤버 {pool['members']}" if pool["members"] else "", pool["algorithm"]) if x)
            pool_text = pool["name"] + (f" ({detail})" if detail else "")
            monitor = pool["monitor"]
        else:
            # The pool is named but not in the list read (or none is set):
            # the name alone, and no member count made up for it.
            pool_text, monitor = leaf(pool_path), ""
        rows.append({
            "name": str(v.get("display_name") or v.get("id") or ""),
            "vip": vip,
            # The admin flag, not the runtime state: "활성 1" read as "up" (sweep QA).
            "enabled(설정)": _yes_no(v.get("enabled")),
            "pool": pool_text,
            "monitor": monitor,
            "profile": leaf(v.get("application_profile_path")),
            "lb_service": leaf(v.get("lb_service_path")),
            "_pool": pool["name"] if pool is not None else leaf(pool_path),
            "_members": pool["member_list"] if pool is not None else "",
            "_path": str(v.get("path") or ""),
        })
    return rows


# The credential keys of NodeUserProperties ("password", "old_password"), not
# the policy fields that merely contain the word (password_change_frequency).
_CREDENTIAL_KEY = re.compile(r"^(?:old_)?password$|secret|token|passwd", re.I)


def node_user_row(r: Dict[str, Any]) -> Row:
    """One local node user (GET /api/v1/node/users, I). Only policy fields
    are read; a `password`/`old_password` key, should a manager ever send
    one, is never copied (rule 4 of CLAUDE.md -- credentials are stripped)."""
    r = {k: v for k, v in r.items() if not _CREDENTIAL_KEY.search(k)}
    freq = r.get("password_change_frequency")
    last = r.get("last_password_change")
    return {
        "name": str(r.get("username") or ""),
        "type": str(r.get("account_type") or ""),
        # 0 means "no change required" by the spec, which is not the same as unknown.
        "change_days": "없음(0)" if freq == 0 else (f"{freq}일" if isinstance(freq, int) else ""),
        "warning_days": f"{r['password_change_warning']}일" if isinstance(r.get("password_change_warning"), int) else "",
        "status": str(r.get("status") or ""),
        "last_change": f"{last}일 전" if isinstance(last, int) else "",
        "expires": str(r.get("password_expires") or ""),
    }


# The complexity counters of PasswordComplexityProperties: N < 0 is a minimum
# of -N characters, N > 0 a credit cap (not a minimum), 0 not applied.
_COMPLEXITY = (("upper_chars", "대문자"), ("lower_chars", "소문자"), ("digits", "숫자"), ("special_chars", "특수문자"))


def auth_policy_headline(policy: Dict[str, Any]) -> str:
    """The lockout and complexity policy in one line, from the fields the
    manager sent; a field it did not send is left out, not defaulted."""
    parts: List[str] = []
    api_n, api_lock = policy.get("api_max_auth_failures"), policy.get("api_failed_auth_lockout_period")
    if isinstance(api_n, int) and isinstance(api_lock, int):
        reset = policy.get("api_failed_auth_reset_period")
        parts.append(f"API 실패 {api_n}회 → {api_lock}초 잠금" + (f"(집계 {reset}초)" if isinstance(reset, int) else ""))
    cli_n, cli_lock = policy.get("cli_max_auth_failures"), policy.get("cli_failed_auth_lockout_period")
    if isinstance(cli_n, int) and isinstance(cli_lock, int):
        parts.append(f"CLI 실패 {cli_n}회 → {cli_lock}초 잠금")
    if isinstance(policy.get("minimum_password_length"), int):
        parts.append(f"최소 길이 {policy['minimum_password_length']}자")
    if isinstance(policy.get("maximum_password_length"), int):
        parts.append(f"최대 길이 {policy['maximum_password_length']}자")
    complexity = []
    for key, label in _COMPLEXITY:
        n = policy.get(key)
        if not isinstance(n, int):
            continue
        complexity.append(f"{label} 최소 {-n}" if n < 0 else f"{label} 크레딧 상한 {n}" if n > 0 else f"{label} 미적용")
    if complexity:
        parts.append("복잡성: " + ", ".join(complexity))
    elif parts and not isinstance(policy.get("minimum_password_length"), int):
        # The 9.1.1 spec folds PasswordComplexityProperties into the auth policy
        # (allOf); a node that answers lockout fields only is said to, not defaulted.
        parts.append("복잡성 필드는 이 노드 응답에 없음")
    for key, label in (("minimum_unique_chars", "이전과 다른 문자 최소"), ("max_repeats", "같은 문자 연속 최대"),
                       ("max_sequence", "연속 순서열 최대"), ("password_remembrance", "재사용 금지 세대")):
        n = policy.get(key)
        if isinstance(n, int):
            parts.append(f"{label} {n}" + ("(미적용)" if n == 0 and key != "password_remembrance" else ""))
    if policy.get("hash_algorithm"):
        parts.append(f"해시 {policy['hash_algorithm']}")
    return " · ".join(parts)


def host_switch_rows(owner: str, kind: str, spec: Dict[str, Any]) -> List[Row]:
    """The host switches of one transport node or profile (J).

    The verdict rests on one spec field only: `portgroup_transport_zone_id`,
    which StandardHostSwitch says NSX populates for a host switch installed
    for NSX on DVPG. There is no `mode: SECURITY_ONLY` in the 9.1.1 spec, so
    a VDS with no transport zone and no such id is "판정 불가", not "security
    only" -- the values read are shown for the person to judge.
    """
    rows: List[Row] = []
    for hs in (spec or {}).get("host_switches") or []:
        kind_hs = str(hs.get("host_switch_type") or "")
        tzs = hs.get("transport_zone_endpoints")
        tz_count = len(tzs) if isinstance(tzs, list) else None
        pg_tz = str(hs.get("portgroup_transport_zone_id") or "")
        if pg_tz:
            verdict = "NSX on DVPG(security-only): portgroup_transport_zone_id 있음"
        elif kind_hs == "VDS" and tz_count:
            verdict = f"일반 VDS(전송 영역 {tz_count}, DVPG 표식 없음)"
        elif kind_hs == "NVDS":
            verdict = "N-VDS(DVPG 아님)"
        else:
            read = f"type={kind_hs or '-'}, 전송 영역 {tz_count if tz_count is not None else '-'}, DVPG 표식 없음"
            verdict = f"판정 불가, 읽은 값: {read}"
        rows.append({
            "name": owner, "kind": kind,
            "switch": str(hs.get("host_switch_name") or hs.get("host_switch_id") or ""),
            "type": kind_hs,
            # Absent means the GlobalConfig default applies (spec); not guessed here.
            "mode": str(hs.get("host_switch_mode") or ""),
            "transport_zones": tz_count if tz_count is not None else "",
            "verdict": verdict,
            "_security_only": bool(pg_tz),
        })
    return rows


# The server cell when the read answered but carried no server list: a read that failed, never "(없음)" (#830 N-29).
NTP_NO_LIST = "읽지 못함"


def ntp_row(shown: str, config: Any, status: Any) -> Row:
    """One NSX Manager node's NTP setting (GET .../node/services/ntp) and service state (.../ntp/status), #553.

    A read that failed is said as such ("읽지 못함"), never left blank or filled in. The state is the service's
    (running or stopped); how far the clock is off is not in either answer and is not inferred.
    """
    if not isinstance(config, dict) or config.get("error"):
        servers, boot = "읽지 못함", ""
    else:
        props = config.get("service_properties")
        # #830 N-29: a 200 answer without the server list (no service_properties, or no "servers" in it) was read as
        # "(없음)" -- no NTP servers set -- when nothing was read. Only a list that is there and empty is "(없음)".
        if not isinstance(props, dict) or not isinstance(props.get("servers"), list):
            servers = NTP_NO_LIST
            props = props if isinstance(props, dict) else {}
        else:
            listed = [str(x) for x in props["servers"] if str(x).strip()]
            servers = ", ".join(listed) or "(없음)"
        boot = {True: "예", False: "아니오"}.get(props.get("start_on_boot"), "")
    if not isinstance(status, dict) or status.get("error"):
        service = "읽지 못함"
    else:
        state = str(status.get("runtime_state") or "")
        service = {"running": "실행 중", "stopped": "멈춤"}.get(state, state or "응답 없음")
        health = str(status.get("health") or "")
        if health and health != "STABLE":
            service += f" · {health}" + (f" ({status.get('reason')})" if status.get("reason") else "")
    return {"node": shown or "연결된 노드", "servers": servers, "service": service, "start_on_boot": boot}


# Other node settings asked beside NTP (#558 QA): "NSX Manager NTP 와 DNS 설정 보여줘" took the NTP route and the table
# said nothing of DNS -- read as "DNS is fine". The part this route does not read is named instead.
_NTP_OTHER = ((re.compile(r"(?<![a-z])dns(?![a-z])|네임\s*서버|name\s*servers?", re.I), "DNS"),
              (re.compile(r"syslog|시스\s*로그|로그\s*서버", re.I), "syslog"),
              (re.compile(r"(?<![a-z])snmp(?![a-z])", re.I), "SNMP"),
              (re.compile(r"검색\s*도메인|search\s*domains?", re.I), "검색 도메인"),
              # "시간대별" is "by time slot", not the time-zone setting (#656 N-09); "시간대 별도 설정" still is (#666 review R666-1).
              (re.compile(r"타임\s*존|시간대(?!\s*별(?!도))|time\s*zone|timezone", re.I), "시간대"),
              (re.compile(r"(?<![a-z])ssh(?![a-z])", re.I), "SSH"))


def ntp_left_out(request: str) -> str:
    """"DNS·syslog 설정은 이 답에 없습니다(NTP 만 읽음)." when the sentence asks for other settings too, else ""."""
    named = [label for pattern, label in _NTP_OTHER if pattern.search(request or "")]
    return f" {'·'.join(named)} 설정은 이 답에 없습니다(NTP 만 읽음)." if named else ""


# "NSX 매니저 NTP 서버가 vCenter 랑 같은지" (#656 N-10, from #561 2-2): "vcenter" vetoes the NTP route -- vCenter's NTP is not
# this server's -- so the sentence fell to the manager cluster status, with no NTP in it at all. A comparison is still
# a question about NSX's NTP: the half this server reads is answered and the other half is named as not read.
# Only the comparison form, and only vCenter: "vCenter NTP 서버 보여줘" asked here stays vetoed, and an ESXi host's or an
# edge node's NTP beside it is still somebody else's.
_NTP_COMPARED = re.compile(r"같은지|같아|같나|같니|같은가|동일|일치|비교|다른지|다른가|다르|(?<![a-z])same(?![a-z])|compare|match(?:es)?\b|differ",
                           re.I)
_NTP_NSX_SIDE = re.compile(r"nsx|매니저|manager", re.I)
_NTP_VCENTER = re.compile(r"vcenter|v센터|vcsa|브이센터", re.I)


def ntp_compared_with_vcenter(request: str) -> bool:
    """Is the sentence "is NSX's NTP the same as vCenter's" -- NSX's side said, vCenter named, a comparison asked?"""
    text = request or ""
    return bool(_NTP_COMPARED.search(text) and _NTP_NSX_SIDE.search(text) and _NTP_VCENTER.search(text))


def ntp_other_side(request: str) -> str:
    """The line that says vCenter's half of the comparison is not in this answer, else ""."""
    if not ntp_compared_with_vcenter(request):
        return ""
    return " vCenter 의 NTP 는 이 답에 없습니다 — vcenter_query 로 물어 비교하세요."


# NAT asked of a table that has no NAT in it (#656 N-12, from #372 3): "Reflexive-NAT 설정된 T0 있어?" answered the
# Tier-0 table under "전체 1개입니다" -- read as "yes, one" -- and "No-SNAT 규칙 있어?" asked which DFW policy, though a NAT
# rule is no firewall rule. This server reads no NAT rule (/infra/tier-Ns/{id}/nat is not among its routes), so the
# answer says that first. As a word only: "seg-nat-01" and "nat-policy" are names.
_NAT_ASKED = re.compile(r"(?<![a-z0-9_-])(?:reflexive[-\s]?nat|no[-\s]?[sd]nat|[sd]?nat(?:64)?|nat\s*rules?)(?![a-z0-9_-])"
                        r"|(?<![a-z0-9_-])reflexive(?![a-z0-9_-])|리플렉시브|주소\s*변환", re.I)


def nat_asked(request: str) -> bool:
    """Does the sentence ask about NAT (as a word, not inside a name)?"""
    return bool(_NAT_ASKED.search(request or ""))


def ntp_headline(rows: List[Row]) -> str:
    """"NSX 매니저 NTP 서버 a, b · 노드 3대 · NTP 서비스 모두 실행 중" -- the setting first, the state after."""
    read = [r for r in rows if r.get("servers") != "읽지 못함"]
    sets = {r["servers"] for r in read}
    if not read:
        head = "NSX 매니저 NTP 설정을 읽지 못했습니다"
    elif sets == {"(없음)"}:
        head = "NSX 매니저 NTP 서버 설정 없음"
    elif len(sets) == 1:
        head = f"NSX 매니저 NTP 서버 {next(iter(sets))}"
    else:
        head = "NSX 매니저 NTP 서버가 노드마다 다릅니다(표)"
    head += f" · 노드 {len(rows)}대"
    states = [r.get("service", "") for r in rows]
    if states and all(s == "실행 중" for s in states):
        head += " · NTP 서비스 모두 실행 중"
    else:
        running = sum(1 for s in states if s.startswith("실행 중"))
        stopped = sum(1 for s in states if s.startswith("멈춤"))
        parts = [f"실행 중 {running}"] + ([f"멈춤 {stopped}"] if stopped else [])
        unread = len(states) - running - stopped
        if unread:
            parts.append(f"상태 미확인 {unread}")
        head += " · NTP 서비스 " + " · ".join(parts)
    missing = [r["node"] for r in rows if "읽지 못함" in (r.get("servers"), r.get("service"))]
    if missing:
        head += f" · 읽지 못한 노드 {len(missing)}: " + ", ".join(missing)
    return head + ". 시각 오차는 이 API 에 없습니다(추정하지 않음)."


# "Edge NTP 서버 보여줘" and nothing else (#765 N-08, review R811): the sentence is cut into its known pieces and must
# leave nothing over -- an Edge word, an NTP word, a closed set of lookup and asking words, particles. Any other word
# (이슈, 이벤트, 추가해줘, 재기동, 방법, API, 필수, 응답 없음, stratum, OS 버전, 비밀번호 정책, ...), any name, number or address
# leaves a remainder and the sentence goes where it goes on main. A deny-list was tried first and could not be completed.
_EDGE_NTP_JOIN = ((re.compile(r"시간\s*서버"), " ntp "), (re.compile(r"time\s*servers?"), " ntp "),
                  (re.compile(r"ntp\s*servers?"), " ntp 서버 "),
                  (re.compile(r"동기화\s*상태"), " 동기화상태 "),
                  (re.compile(r"(보여|알려|조회해|확인해)\s*(줘|주세요|줄래|줘요|주실래요|주시겠어요)"), r" \1\2 "))
_EDGE_NTP_EDGE = re.compile(r"(?<![a-z0-9_.-])(?:엣지|에지|edges?)(?![a-z0-9_.-])")
_EDGE_NTP_NTP = re.compile(r"(?<![a-z0-9_.-])ntp(?![a-z0-9_.-])")
# The pieces a sentence may be made of, by kind. Longest first inside each alternation, so "동기화상태" is not "동기화".
_EDGE_NTP_KINDS = (
    ("subject", r"nsx|엣지|에지|edges?|노드들|노드|nodes?"),
    ("ntp", r"ntp"),
    ("thing", r"서버|servers?|설정|구성|settings?|configured"),
    # Said of the NTP only: "Edge 노드 상태 … NTP" asks the node's state first (R811b-2), main's node table.
    ("tail", r"동기화상태|동기화|상태|목록|현황|정보|주소|status"),
    ("ask", r"보여주시겠어요|보여주실래요|보여주세요|보여줄래|보여줘요|보여줘|알려주시겠어요|알려주실래요|알려주세요|알려줄래"
            r"|알려줘요|알려줘|조회해주세요|조회해줘요|조회해줘|조회|확인해주세요|확인해줘요|확인해줘|확인"
            r"|뭐예요|뭔가요|뭐야|뭐지|어디예요|어디야|있나요|있어요|있어"),
    ("lead", r"show|list|get|what|which"),
    ("filler", r"are|is|the|of|on|for"),
)
_EDGE_NTP_PIECE = re.compile("|".join(f"(?P<{kind}>{alt})" for kind, alt in _EDGE_NTP_KINDS))
# One particle at most, and not 과·와·랑·이랑: "Edge 노드 주소와 NTP 서버" asks two things (R811b-2).
_EDGE_NTP_PARTICLE = re.compile(r"의|은|는|이|가|을|를|에|에서|에는|들")


def _edge_ntp_pieces(token: str) -> Optional[List[str]]:
    """The kinds of the pieces one spaced token is made of, or None when any part of it is not a piece."""
    kinds: List[str] = []
    at = 0
    while at < len(token):
        m = _EDGE_NTP_PIECE.match(token, at)
        if not m:
            break
        kinds.append(m.lastgroup or "")
        at = m.end()
    if not kinds:
        return None
    rest = token[at:]
    if rest and not _EDGE_NTP_PARTICLE.fullmatch(rest):
        return None
    return kinds


def edge_ntp_lookup(request: str) -> bool:
    """Is the sentence only "show the Edge nodes' NTP" -- an Edge word, an NTP word and known lookup words, nothing else?

    Beyond the pieces themselves (R811b-2): a state/list/info word comes after the NTP word with no Edge or node word
    between them, an English lead word ("show", "which") only opens the sentence, and the asking words close it, once.
    """
    text = (request or "").lower()
    for pattern, put in _EDGE_NTP_JOIN:
        text = pattern.sub(put, text)
    if not (_EDGE_NTP_EDGE.search(text) and _EDGE_NTP_NTP.search(text)):
        return False
    kinds: List[str] = []
    for token in re.sub(r"[?.!,~]", " ", text).split():
        got = _edge_ntp_pieces(token)
        if got is None:
            return False
        kinds += got
    seen_ntp = False
    asked = False
    for i, kind in enumerate(kinds):
        if asked and kind != "ask":
            return False                     # nothing after the asking words
        if kind == "lead" and i != 0:
            return False
        if kind == "ntp":
            seen_ntp = True
        elif kind == "subject" and seen_ntp and "tail" in kinds[i:]:
            return False                     # "NTP … Edge 노드 상태": the state is the node's
        elif kind == "tail" and not seen_ntp:
            return False
        elif kind == "ask":
            asked = True
    return True


# An Edge node read at most this many times per question (two GETs each: the setting and the service state). One question
# is one tool call (rule 2); a fabric with dozens of Edges would otherwise spend the turn on NTP reads. The headline says
# first that the table is the first EDGE_NTP_MAX of N and names the Edges not read; no node is picked by name.
EDGE_NTP_MAX = 8


def _failure_reason(answer: Any) -> str:
    """"HTTP 403 Forbidden" / "연결 실패" -- why a read came back empty, for the row and the headline (#765 N-08)."""
    if not isinstance(answer, dict):
        return "응답 형식이 다름"
    status = answer.get("status") or 0
    detail = str(answer.get("detail") or answer.get("error") or "").replace("\n", " ").strip()
    if len(detail) > 60:
        detail = detail[:57] + "..."
    return (f"HTTP {status} {detail}".strip() if status else (detail or "연결 실패"))


def edge_ntp_row(shown: str, config: Any, status: Any) -> Row:
    """One Edge transport node's NTP (GET /api/v1/transport-nodes/{id}/node/services/ntp and .../status), #765 N-08.

    The same reading as a manager node's (ntp_row), plus why a read failed: "읽지 못함" alone left the user to guess
    between a refused account and a node that is down, and a blank would read as "no NTP".
    """
    row = ntp_row(shown, config, status)
    failed_config = not isinstance(config, dict) or bool(config.get("error"))
    failed_status = not isinstance(status, dict) or bool(status.get("error"))
    if failed_config:
        row["servers"] = f"읽지 못함({_failure_reason(config)})"
    elif row["servers"] == NTP_NO_LIST:
        row["servers"] = "읽지 못함(응답에 NTP 서버 목록 없음)"
    if failed_status:
        row["service"] = f"읽지 못함({_failure_reason(status)})"
    return row


def edge_ntp_headline(rows: List[Row], total: int, left: List[str]) -> str:
    """"Edge 노드 NTP 서버 a, b · 노드 2대 · NTP 서비스 모두 실행 중" -- the manager headline's order, said of the Edges.

    First, what the table is not: past EDGE_NTP_MAX Edges it opens with "표는 Edge 노드 N대 중 앞의 8대" (a small model
    copies the first clause, and "모두 실행 중" before it read as all N, R811b-3); a node whose setting could not be read opens
    the rest ("… 1대의 NTP 를 읽지 못함"), never "설정 없음". A node whose setting was read but whose service state was not is
    counted once, as read, and named as "서비스 상태를 읽지 못함".
    """
    unread = lambda v: str(v or "").startswith("읽지 못함")      # noqa: E731 -- one test, used three times
    no_setting = [r["node"] for r in rows if unread(r.get("servers"))]
    no_state = [r["node"] for r in rows if not unread(r.get("servers")) and unread(r.get("service"))]
    read = [r for r in rows if not unread(r.get("servers"))]
    sets = {r["servers"] for r in read}
    if not read:
        setting = "NTP 설정을 읽지 못했습니다"
    elif sets == {"(없음)"}:
        setting = "NTP 서버 설정 없음"
    elif len(sets) == 1:
        one = next(iter(sets))
        # The servers are the table's; a long list in the headline as well pushed the answer past a 1200 cap (R811 fakes).
        setting = f"NTP 서버 {one}" if len(one) <= 80 else f"NTP 서버 {one.count(',') + 1}개(모든 노드 같음 — 표)"
    else:
        setting = "NTP 서버가 노드마다 다릅니다(표)"
    head = f"표는 Edge 노드 {total}대 중 앞의 {len(rows)}대 — " if left else ""
    if no_setting:
        head += (f"Edge 노드 {len(rows)}대 중 {len(no_setting)}대의 NTP 를 읽지 못함: " + ", ".join(no_setting) + "(이유는 표)"
                 + ("" if not read else f" · 읽은 노드 {len(read)}대: {setting}"))
    else:
        head += f"Edge 노드 {setting} · 노드 {len(rows)}대"
    states = [str(r.get("service", "")) for r in rows]
    if states and all(s == "실행 중" for s in states):
        head += " · NTP 서비스 모두 실행 중"
    else:
        running = sum(1 for s in states if s.startswith("실행 중"))
        stopped = sum(1 for s in states if s.startswith("멈춤"))
        parts = [f"실행 중 {running}"] + ([f"멈춤 {stopped}"] if stopped else [])
        if len(states) - running - stopped:
            parts.append(f"상태 미확인 {len(states) - running - stopped}")
        head += " · NTP 서비스 " + " · ".join(parts)
    if no_state:
        head += " · 서비스 상태를 읽지 못함: " + ", ".join(no_state) + "(이유는 표)"
    if left:
        head += (f" · 읽지 않은 {len(left)}대: " + ", ".join(left[:3]) + (f" 외 {len(left) - 3}대" if len(left) > 3 else ""))
    return head + ". 시각 오차는 이 API 에 없습니다(추정하지 않음)."


# --------------------------------------------------------------- health and tunnels (#765 N-24)
# "NSX 상태가 어때?" was the manager cluster table alone, "NSX 괜찮아?"/"NSX 정상이야?"/"nsx health" a document miss or
# no_match, and "BFD 터널 상태"/"TEP 터널 상태" a troubleshooting article (KB 379112) with nothing read. Two new answers,
# each behind an allow-list in the shape of edge_ntp_lookup (#811): the sentence is cut into known pieces and must leave
# nothing over. Any other word -- how-to, cause, a name, a number, a second subject, an action -- leaves a remainder and the
# sentence keeps main's route, byte for byte.
_ASK_JOIN = re.compile(r"(보여|알려|확인해|점검해|체크해|조회해)\s*(줘요|줘|주세요|줄래)")
_HEALTH_JOIN = ((re.compile(r"헬스\s*체크"), " 헬스체크 "), (re.compile(r"health\s*check"), " healthcheck "),
                (_ASK_JOIN, r" \1\2 "), (re.compile(r"(헬스체크)\s*(해줘|해주세요)"), r"\1 \2"))
# Longest first inside each alternation, so "괜찮아요" is not "괜찮아" + a remainder.
_HEALTH_KINDS = (
    ("lead", r"지금|현재|show|check|get|is"),
    ("subject", r"nsx"),
    ("state", r"헬스체크|healthcheck|상태|헬스|health(?!y)|status"),
    ("fine", r"괜찮은가요|괜찮나요|괜찮아요|괜찮은지|괜찮아|괜찮니|괜찮나|정상인가요|정상이에요|정상이야|정상인가|정상이니"
             r"|정상인지|healthy|okay|ok"),
    ("ask", r"보여주세요|보여줘요|보여줘|알려주세요|알려줘요|알려줄래|알려줘|확인해주세요|확인해줘|점검해주세요|점검해줘"
            r"|체크해줘|조회해주세요|조회해줘|조회|해주세요|해줘|어떤가요|어때요|어떤가|어떠니|어떤지|어때"),
)
_HEALTH_PIECE = re.compile("|".join(f"(?P<{kind}>{alt})" for kind, alt in _HEALTH_KINDS))
_TUNNEL_JOIN = ((re.compile(r"(다운|down)\s*된"), " 다운된 "), (_ASK_JOIN, r" \1\2 "))
_TUNNEL_KINDS = (
    ("lead", r"지금|현재|show|check|list|any"),
    ("subject", r"nsx"),
    ("kind", r"bfd|tep|geneve|오버레이|overlay"),
    ("tunnel", r"터널들|터널|tunnels|tunnel"),
    # Not 목록: "TEP 터널 목록" asks for the tunnels one by one, which this per-node count does not list.
    ("tail", r"상태|현황|status"),
    ("down", r"다운된|다운|down|끊긴|끊어진"),
    ("thing", r"거|것|게"),
    ("node", r"호스트|노드|hosts|host|nodes|node"),
    ("exist", r"있어요|있나요|있는지|있어|있나|있니"),
    ("ask", r"보여주세요|보여줘요|보여줘|알려주세요|알려줘요|알려줄래|알려줘|확인해주세요|확인해줘|조회해주세요|조회해줘"
            r"|점검해줘|어떤가요|어때요|어떤가|어떤지|어때"),
)
_TUNNEL_PIECE = re.compile("|".join(f"(?P<{kind}>{alt})" for kind, alt in _TUNNEL_KINDS))
# One particle in the whole sentence, never 과·와·랑·이랑·및 (two subjects, R811b-2).
_HEALTH_PARTICLE = re.compile(r"의|은|는|이|가|들")


def _pieces(text: str, piece: "re.Pattern[str]") -> Optional[List[Tuple[str, bool]]]:
    """(kind, carries a particle) for every piece of the sentence, or None when any part of a token is not a piece.

    A token is pieces end to end, optionally closed by one particle; "/" and sentence marks separate tokens
    ("BFD/TEP 터널 상태").
    """
    out: List[Tuple[str, bool]] = []
    for token in re.sub(r"[?.!,~/]", " ", text).split():
        kinds: List[str] = []
        at = 0
        while at < len(token):
            m = piece.match(token, at)
            if not m:
                break
            kinds.append(m.lastgroup or "")
            at = m.end()
        rest = token[at:]
        if not kinds or (rest and not _HEALTH_PARTICLE.fullmatch(rest)):
            return None
        out += [(k, False) for k in kinds[:-1]] + [(kinds[-1], bool(rest))]
    return out


def nsx_health_lookup(request: str) -> bool:
    """Is the sentence only "how is NSX" -- NSX, a health/state word or a fine-word, asking words, nothing else?

    "NSX 상태가 어때?", "NSX 괜찮아?", "NSX 정상이야?", "nsx health", "NSX 헬스 체크", "is nsx healthy". Order: a lead word
    ("지금", "show") only first, NSX once and before the rest, at most two state words, a fine-word after them, one asking
    word last; one particle at most. "NSX 상태 점검 방법", "NSX Manager 상태", "NSX 상태와 알람", "NSX 상태 요약",
    "ks-nsx9-mgr 상태 어때" leave a remainder and keep main's route.
    """
    text = (request or "").lower()
    for pattern, put in _HEALTH_JOIN:
        text = pattern.sub(put, text)
    got = _pieces(text, _HEALTH_PIECE)
    if not got or sum(1 for _, p in got if p) > 1:
        return False
    kinds = [k for k, _ in got]
    if kinds.count("subject") != 1 or kinds.count("state") > 2 or kinds.count("fine") > 1 or kinds.count("ask") > 1:
        return False
    if not ("state" in kinds or "fine" in kinds):
        return False
    order = {"lead": 0, "subject": 1, "state": 2, "fine": 3, "ask": 4}
    if any(order[a] > order[b] for a, b in zip(kinds, kinds[1:])):
        return False                         # "상태 NSX", "어때 NSX 상태", "괜찮아 상태"
    if "lead" in kinds and kinds.index("lead") != 0 or kinds.count("lead") > 1:
        return False
    # The English lead "is" asks a yes/no of a fine-word ("is nsx healthy"), not of a noun ("is nsx status").
    lead = re.match(r"\s*(\S+)", text)
    if lead and lead.group(1) == "is" and "fine" not in kinds:
        return False
    return True


def tunnel_status_lookup(request: str) -> bool:
    """Is the sentence only "show the (BFD/TEP) tunnels' state" or "is any tunnel down?"

    "BFD 터널 상태", "TEP 터널 상태 보여줘", "BFD/TEP 터널 상태", "NSX 터널 다운된 거 있어?", "bfd tunnel status". The tunnel
    word once; NSX and BFD/TEP/GENEVE before it; a state word after it; a down word only with an existence question at the
    end ("다운된 거 있어?") -- "TEP 터널 다운됐어" reports a fault and keeps main's article. In English a bare "tunnels down?"
    is the question. "BFD 터널 다운 해결 방법", "TEP 터널 장애 원인", "IPsec 터널 상태", "edge-01 터널 상태", "엣지 터널 상태",
    "터널 상태와 알람" leave a remainder and keep main's route.
    """
    text = (request or "").lower()
    for pattern, put in _TUNNEL_JOIN:
        text = pattern.sub(put, text)
    got = _pieces(text, _TUNNEL_PIECE)
    if not got or sum(1 for _, p in got if p) > 1:
        return False
    kinds = [k for k, _ in got]
    if kinds.count("tunnel") != 1 or kinds.count("subject") > 1 or kinds.count("kind") > 2:
        return False
    if any(kinds.count(k) > 1 for k in ("lead", "tail", "down", "thing", "node", "exist", "ask")):
        return False
    if "node" in kinds:
        # "터널 다운된 호스트 있어?" (159, 12-29: a page of the manual): the same table, which is one row a node. Only as what
        # the down word describes, right after it.
        i = kinds.index("node")
        return ("down" in kinds and kinds.index("down") == i - 1 and kinds.index("tunnel") < i and "tail" not in kinds
                and "thing" not in kinds and kinds[i + 1:] in ([], ["exist"], ["ask"]))
    if "lead" in kinds and kinds.index("lead") != 0:
        return False
    at = kinds.index("tunnel")
    if any(k in ("subject", "kind") for k in kinds[at + 1:]):
        return False                         # "터널 상태 BFD": the second subject
    if "tail" in kinds and kinds.index("tail") < at:
        return False
    if "subject" in kinds and "kind" in kinds and kinds.index("subject") > kinds.index("kind"):
        return False
    if "exist" in kinds or "thing" in kinds:
        # "다운된 거 있어?": existence of a down tunnel. Without the down word "TEP 터널 있어?" asks whether there are
        # tunnels at all, which this table does not answer as such.
        if "down" not in kinds or kinds[-1] != "exist" or "ask" in kinds:
            return False
        if "thing" in kinds and kinds.index("thing") != kinds.index("down") + 1:
            return False
        return True
    if "down" in kinds:
        # Only English asks with the bare word ("tunnels down?", "any tunnels down"); Korean "터널 다운" reports one.
        return kinds[-1] == "down" and not re.search(r"[가-힣]", text) and "tail" not in kinds
    if "tail" not in kinds:
        return False                         # "BFD 터널 보여줘" asks for no state
    if "ask" in kinds and kinds[-1] != "ask":
        return False
    return True


# "esx10.rainbow.lab 터널 상태" (#830 N-31, R818c-5): one transport node's tunnels. The sentence is a name first -- a word with a
# digit or a dot, optionally closed by 의/은/는/에서/에 -- and the rest is the bare tunnel question tunnel_status_lookup admits.
# Anything else keeps main's route. Whether the name IS a transport node is the read's to say, not the words': the query
# reads the node list first and keeps main's route for any other name ("t0-mgmt 터널 상태" is the Tier-0 table on main). Not
# in match_route, which the gateway reads for its own keys.
_NODE_FIRST = re.compile(r"^\s*['\"`]?([a-z0-9][a-z0-9._-]*)['\"`]?(?:\s*(?:의|은|는|에서|에)(?=\s))?\s+(.+)$", re.I)


# "esx08 터널 몇 개 올라와 있어?" (159, 12-29: no_match): the up count of that node's row.
_TUNNELS_UP = re.compile(r"\s*(?:tep|bfd|geneve)?\s*터널\s*(?:이|은|는)?\s*(?:몇\s*개(?:나|가)?\s*(?:올라와|떠|살아|연결돼|연결되어)?\s*있(?:어(?:요)?|나(?:요)?|니|는지)"
                         r"|(?:개수|갯수|수)(?:는|가|를)?\s*(?:(?:알려|보여)\s*(?:줘(?:요)?|주세요))?)\s*[?.!]*\s*", re.I)


def tunnel_node_lookup(request: str, name: str = "") -> str:
    """The node a bare tunnel question names, or "": "esx10.rainbow.lab 터널 상태", "esx10 의 TEP 터널 상태 보여줘", or the
    bare question with `name` ("터널 상태" + name esx10)."""
    if (name or "").strip():
        wanted = name.strip()
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", wanted) and tunnel_status_lookup(request):
            return wanted
        return ""
    m = _NODE_FIRST.match(request or "")
    if not m:
        return ""
    node, rest = m.group(1), m.group(2)
    if not re.search(r"[0-9.]", node) or node.lower() in ("nsx", "bfd", "tep", "geneve"):
        return ""
    return node if tunnel_status_lookup(rest) or _TUNNELS_UP.fullmatch(rest) else ""


def read_failure(answer: Any) -> str:
    """Why one part of the health summary was not read: "HTTP 403 …", "시간 초과", "연결 실패"."""
    if isinstance(answer, dict) and answer.get("error") == "nsx_unreachable":
        detail = str(answer.get("detail") or "")
        return "시간 초과" if re.search(r"timed?\s*out|timeout", detail, re.I) else "연결 실패"
    if isinstance(answer, dict) and answer.get("error") == "nsx_auth_failed":
        return "인증 실패"
    return _failure_reason(answer)


# "name" first as every route's table (test_routes): the part of NSX the row reads.
HEALTH_COLUMNS = ["name", "state", "detail", "source"]


def health_cluster_row(status: Any, version: Any) -> Tuple[Row, Optional[bool], str]:
    """The manager cluster part: (row, fine?, one clause for the headline). fine is None when it was not read."""
    src = "GET /api/v1/cluster/status"
    if not isinstance(status, dict) or status.get("error"):
        why = read_failure(status)
        return ({"name": "NSX Manager 클러스터", "state": "확인 못 함", "detail": why, "source": src}, None,
                f"NSX Manager 클러스터({why})")
    mgmt = status.get("mgmt_cluster_status") or {}
    online = [str(n.get("fqdn") or n.get("ip") or n.get("uuid") or "") for n in mgmt.get("online_nodes") or []]
    offline = [str(n.get("fqdn") or n.get("ip") or n.get("uuid") or "") for n in mgmt.get("offline_nodes") or []]
    # Every roll-up the manager gives counts (R818-5): the detailed overall status, the top-level overall_status of some
    # releases and the management cluster's own status. An all-ONLINE cluster can still be DEGRADED (R818-3), so the
    # offline list alone never makes it fine.
    detailed = str((status.get("detailed_cluster_status") or {}).get("overall_status") or "")
    top = str(status.get("overall_status") or "")
    managed = str(mgmt.get("status") or "")
    overall = detailed or top or managed
    others = [(label, v) for label, v in (("관리 클러스터", managed), ("전체(overall_status)", top))
              if v and v.upper() != "STABLE" and v != overall]
    control = str((status.get("control_cluster_status") or {}).get("status") or "")
    product = (str(version.get("product_version") or "") if isinstance(version, dict) and not version.get("error") else "")
    bits = ([f"컨트롤 클러스터 {control}"] if control else []) + [f"{label} {v}" for label, v in others]
    # The node names as cluster_status's table has them: the summary replaces that table for "NSX 상태 어때" (main).
    bits.append(f"매니저 노드 {len(online) + len(offline)}대 — ONLINE {len(online)}"
                + (": " + ", ".join(online[:3]) + (f" 외 {len(online) - 3}대" if len(online) > 3 else "") if online else "")
                + (f" · OFFLINE {len(offline)}: " + ", ".join(offline[:3]) if offline else ""))
    if product:
        bits.append(f"버전 {product}")
    elif isinstance(version, dict) and version.get("error"):
        # Which read failed, not a silent gap (R818-4): the version is information, not health.
        bits.append(f"버전 읽기 실패 — {read_failure(version)}")
    # An empty overall or control status is not STABLE: said as unknown, and never part of "정상".
    rest = (overall.upper() == "STABLE" and all(v.upper() == "STABLE" for v in (detailed, top, managed) if v)
            and not offline)
    # A missing control cluster status is unread, not abnormal (#849 N-30): with the rest STABLE the part is "확인 못 함"
    # (None), so the headline says it could not tell instead of counting it among the abnormal parts.
    fine: Optional[bool] = None if (rest and not control) else (rest and control.upper() == "STABLE")
    said = f"NSX Manager 클러스터 {overall or '상태 미상'}"
    extra = [f"{label} {v}" for label, v in others]
    if control.upper() != "STABLE":
        # A missing control_cluster_status (not required by ClusterStatus) is unread, never STABLE (R818b-1).
        extra.append(f"컨트롤 클러스터 {control or '상태 미상'}")
    if offline:
        extra.append(f"OFFLINE 노드 {len(offline)}대: {', '.join(offline[:3])}")
    if not product and isinstance(version, dict) and version.get("error"):
        extra.append(f"버전 읽기 실패 — {read_failure(version)}")
    if extra:
        said += "(" + ", ".join(extra) + ")"
    return ({"name": "NSX Manager 클러스터", "state": overall or "상태 미상", "detail": " · ".join(bits), "source": src},
            fine, said)


def health_node_rows(nodes: Any, states: Any) -> List[Tuple[Row, Optional[bool], str]]:
    """The host and Edge transport node parts, from their realized configuration `state` (success = applied).

    That state is whether NSX's configuration is applied to the node, not its tunnels or connectivity -- the row and the
    headline say "구성 상태" so the summary is not read as a liveness check; the tunnels are their own answer.
    """
    src = "GET /api/v1/transport-nodes, /transport-nodes/state"
    if not isinstance(nodes, list):
        why = read_failure(nodes)
        return [({"name": "트랜스포트 노드", "state": "확인 못 함", "detail": why, "source": src}, None,
                 f"트랜스포트 노드({why})")]
    state_of = ({str(s.get("transport_node_id", "")): s for s in states if isinstance(s, dict)}
                if isinstance(states, list) else None)
    groups: Dict[str, List[Tuple[str, str]]] = {"호스트": [], "Edge": []}
    for n in nodes:
        info = n.get("node_deployment_info") or {}
        kind = "Edge" if info.get("resource_type") == "EdgeNode" else "호스트"
        shown = str(n.get("display_name") or n.get("id") or "")
        st = "" if state_of is None else str((state_of.get(str(n.get("id", ""))) or {}).get("state") or "")
        groups[kind].append((shown, st))
    out: List[Tuple[Row, Optional[bool], str]] = []
    for kind, members in groups.items():
        part = f"{kind} 트랜스포트 노드" if kind == "호스트" else "Edge 노드"
        if state_of is None:
            why = read_failure(states)
            out.append(({"name": part, "state": "확인 못 함", "detail": f"{len(members)}대 · 구성 상태를 읽지 못함({why})",
                         "source": src}, None, f"{part} {len(members)}대의 구성 상태({why})"))
            continue
        if not members:
            out.append(({"name": part, "state": "0대", "detail": f"{part}가 없습니다", "source": src}, True,
                        f"{part} 0대"))
            continue
        bad = [(m, s) for m, s in members if s.lower() != "success"]
        unknown = [m for m, s in bad if not s]
        failed = [(m, s) for m, s in bad if s]
        if not bad:
            out.append(({"name": part, "state": "모두 success", "detail": f"{len(members)}대 구성 상태 success",
                         "source": src}, True, f"{part} {len(members)}대 구성 상태 모두 success"))
            continue
        detail = [f"{len(members)}대 중 success {len(members) - len(bad)}"]
        if failed:
            detail.append(", ".join(f"{m}({s})" for m, s in failed[:4]) + (f" 외 {len(failed) - 4}대" if len(failed) > 4 else ""))
        if unknown:
            detail.append(f"상태 기록 없음 {len(unknown)}대: " + ", ".join(unknown[:3])
                          + (f" 외 {len(unknown) - 3}대" if len(unknown) > 3 else ""))
        said = (f"{part} {len(members)}대 중 {len(bad)}대 구성 상태가 success 아님("
                + ", ".join(f"{m} {s or '기록 없음'}" for m, s in bad[:3]) + (f" 외 {len(bad) - 3}대" if len(bad) > 3 else "") + ")")
        out.append(({"name": part, "state": f"success 아님 {len(bad)}대", "detail": " · ".join(detail), "source": src},
                    False, said))
    return out


def health_alarm_row(alarms: Any) -> Tuple[Row, Optional[bool], str]:
    """The alarm part: OPEN and ACKNOWLEDGED alarms (the alarm table's default list), counted by severity."""
    src = "GET /api/v1/alarms"
    if not isinstance(alarms, list):
        why = read_failure(alarms)
        return ({"name": "열린 알람", "state": "확인 못 함", "detail": why, "source": src}, None, f"열린 알람({why})")
    live = refine_alarms([alarm_row(a) for a in alarms if isinstance(a, dict)], "")
    acked = sum(1 for a in live if str(a.get("status", "")).upper() == "ACKNOWLEDGED")
    by_sev: Dict[str, int] = {}
    for a in live:
        # An alarm with no severity is said as such (R818-6 d), not as "?".
        sev = str(a.get("severity") or "").upper() or "심각도 없음"
        by_sev[sev] = by_sev.get(sev, 0) + 1
    order = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
    sevs = [f"{s} {by_sev[s]}" for s in order if s in by_sev] + [f"{s} {n}" for s, n in by_sev.items() if s not in order]
    count = f"{len(live)}건" + (f"({', '.join(sevs)})" if sevs else "")
    detail = (f"OPEN {len(live) - acked} · ACKNOWLEDGED {acked}" + (f" · {', '.join(sevs)}" if sevs else "")
              + " (RESOLVED 제외)")
    return ({"name": "열린 알람", "state": f"{len(live)}건", "detail": detail, "source": src}, not live,
            f"열린 알람 {count}")


def health_headline(parts: List[Tuple[Row, Optional[bool], str]]) -> str:
    """What was read and what was not, first; "모두 정상" only when every part was read and none is abnormal.

    The unread parts open the sentence (a small model copies the first clause, R811b-3), then the abnormal ones, then
    the fine ones. The tunnels and services are not in it and the sentence says so.
    """
    unread = [s for _, f, s in parts if f is None]
    bad = [s for _, f, s in parts if f is False]
    good = [s for _, f, s in parts if f is True]
    n = len(parts)
    if unread:
        head = (f"NSX 상태 — {n}가지 중 {len(unread)}가지를 확인하지 못함: " + ", ".join(unread)
                + f". 읽은 {n - len(unread)}가지 중 정상이 아닌 것 {len(bad)}가지"
                + (": " + " · ".join(bad) if bad else "") + (". 그 밖: " + " · ".join(good) if good else "")
                + ". 확인하지 못한 것이 있어 전체가 정상인지는 말할 수 없습니다")
    elif bad:
        head = (f"NSX 상태 — 읽은 {n}가지 중 정상이 아닌 것 {len(bad)}가지: " + " · ".join(bad)
                + (". 정상: " + " · ".join(good) if good else ""))
    else:
        head = f"NSX 상태 — 읽은 {n}가지 모두 정상: " + " · ".join(good)
    return head + ". 터널(BFD)·서비스 상태는 이 요약에 없습니다."


# The tunnel values first and kept (R818-1): a cap that sheds columns from the right dropped tunnel/up/down/bfd and left
# `node | type` for 32 nodes. type and node_status are shed first (TUNNEL_SHED), by fit_tunnels, never the values.
TUNNEL_COLUMNS = ["node", "tunnel", "up", "down", "bfd", "node_status", "type"]
TUNNEL_SHED = ("type", "node_status")
# The columns a later page of the tunnel table sheds last: the values the first page never sheds (R818-1, R818b-2).
TUNNEL_KEEP = ("node", "tunnel", "up", "down", "bfd")
_NODE_TYPE = {"HostNode": "host", "EdgeNode": "edge", "VirtualNetworkAppliance": "appliance"}
TUNNEL_BAD, TUNNEL_UNREAD, TUNNEL_UP = "bad", "unread", "up"
# The column guide cut to what a reader cannot do without, for the narrowest caps (#849 N-30).
TUNNEL_SHORT_NOTE = "'-' means NSX gave no tunnel data for that node: unknown, not zero. Which tunnel is down is not in this read."


def tunnel_row(st: Dict[str, Any]) -> Row:
    """One transport node's tunnels (TransportNodeStatus.tunnel_status, specs/nsx_api.json 9.1.1.0) and its verdict.

    Shape read from the spec only (실장비 미검증): tunnel_status is a StatusCount (status, up_count, down_count,
    degraded_count) with bfd_status (bfd_up_count, bfd_down_count, bfd_admin_down_count, bfd_init_count). A missing count
    is "-", never 0. The verdict (`_kind`, R818-2) reads every signal, not down_count alone: the tunnel roll-up DOWN or
    DEGRADED, a DOWN or DEGRADED count, a BFD session down, or the node's own status other than UP make the node abnormal
    -- a roll-up DOWN with no counts is a known DOWN, not unread. Nothing read about the tunnels (no tunnel_status, or
    UNKNOWN with no count above 0) is unread, unless the node itself is DOWN/DEGRADED.
    """
    tun = st.get("tunnel_status") if isinstance(st.get("tunnel_status"), dict) else None
    bfd = (tun or {}).get("bfd_status") if isinstance((tun or {}).get("bfd_status"), dict) else {}

    def count(where: Dict[str, Any], key: str) -> Optional[int]:
        v = where.get(key)
        return v if isinstance(v, int) and not isinstance(v, bool) else None

    up, down, degraded = (count(tun or {}, k) for k in ("up_count", "down_count", "degraded_count"))
    bfd_down = count(bfd, "bfd_down_count")
    rollup = str((tun or {}).get("status") or "").upper()
    node_status = str(st.get("status") or "").upper()
    why: List[str] = []
    if rollup in ("DOWN", "DEGRADED"):
        why.append(f"터널 {rollup}")
    if down:
        why.append(f"down {down}")
    if degraded:
        why.append(f"degraded {degraded}")
    if bfd_down:
        why.append(f"BFD down {bfd_down}")
    tunnels_read = tun is not None and (rollup not in ("", "UNKNOWN") or any(c for c in (up, down, degraded) if c))
    if node_status and node_status != "UP" and (node_status != "UNKNOWN" or tunnels_read):
        why.append(f"노드 {node_status}")
    if why:
        kind = TUNNEL_BAD
    elif not tunnels_read:
        kind = TUNNEL_UNREAD
    else:
        kind = TUNNEL_UP
    bfd_parts = [f"{label} {bfd.get(key)}" for key, label in (("bfd_up_count", "UP"), ("bfd_down_count", "DOWN"),
                                                               ("bfd_admin_down_count", "ADMIN_DOWN"),
                                                               ("bfd_init_count", "INIT"))
                 if count(bfd, key) is not None and (bfd.get(key) or key == "bfd_up_count")]
    return {
        "node": str(st.get("node_display_name") or st.get("node_uuid") or ""),
        "type": _NODE_TYPE.get(str(st.get("node_type") or ""), str(st.get("node_type") or "")),
        "node_status": str(st.get("status") or "-"),
        "tunnel": (str((tun or {}).get("status") or "-") + (f" (degraded {degraded})" if degraded else "")),
        "up": "-" if up is None else up,
        "down": "-" if down is None else down,
        "bfd": " · ".join(bfd_parts) or "-",
        "_kind": kind,
        "_why": ", ".join(why),
        "_up": up or 0,
        "_down": down or 0,
    }


def tunnel_order(rows: List[Row]) -> List[Row]:
    """Abnormal nodes first (most DOWN tunnels first), then the unread ones, then the nodes with only UP tunnels, each in
    NSX's order: a table cut to the cap keeps the nodes the question is about. The order is the verdict's, not a guess."""
    rank = {TUNNEL_BAD: 0, TUNNEL_UNREAD: 1, TUNNEL_UP: 2}
    return [r for _, r in sorted(enumerate(rows), key=lambda item: (rank[item[1]["_kind"]], -item[1]["_down"], item[0]))]


def _names(rows: List[Row], shown: int, why: bool = False) -> str:
    named = [f"{r['node']}({r['_why']})" if why and r.get("_why") else str(r["node"]) for r in rows[:shown]]
    return ", ".join(named) + (f" 외 {len(rows) - shown}대" if len(rows) > shown else "")


def tunnel_headline(rows: List[Row], named: int = 4, why: bool = True, source: bool = True) -> str:
    """"트랜스포트 노드 6대의 터널 상태 — 이상 있는 노드 1대: esx10(터널 DOWN, down 2) · …".

    The abnormal nodes are the first clause, before any total (R818-2: "DOWN 터널 0개" opened an answer whose node was
    DOWN). With none abnormal the unread nodes come first; only when every node was read and none is abnormal does it say
    "이상 있는 노드 0대".
    """
    bad = [r for r in rows if r["_kind"] == TUNNEL_BAD]
    unread = [r for r in rows if r["_kind"] == TUNNEL_UNREAD]
    up = [r for r in rows if r["_kind"] == TUNNEL_UP]
    head = f"트랜스포트 노드 {len(rows)}대의 터널 상태 — "
    parts: List[str] = []
    if bad:
        parts.append(f"이상 있는 노드 {len(bad)}대" + (": " + _names(bad, named, why=why) if named else ""))
    if unread:
        parts.append(f"터널 상태를 확인하지 못한 노드 {len(unread)}대" + (": " + _names(unread, min(named, 3)) if named else ""))
    if not bad:
        parts.append(f"이상 있는 노드 0대(터널 상태를 읽은 {len(rows) - len(unread)}대 기준)" if unread
                     else "이상 있는 노드 0대")
    parts.append(f"UP 만 있는 노드 {len(up)}대")
    parts.append(f"터널 UP 합계 {sum(r['_up'] for r in rows)}, DOWN 합계 {sum(r['_down'] for r in rows)}")
    return head + " · ".join(parts) + (". 출처 GET /api/v1/transport-zones/transport-node-status." if source else ".")


def fit_tunnels(columns: List[str], rows: List[Row], envelope: Dict[str, Any], cap: int,
                size: Callable[[Dict[str, Any]], int]) -> Dict[str, Any]:
    """The tunnel table under the cap without losing a tunnel value (R818-1).

    In order, while over the cap: shed type, then node_status; fold the nodes with only UP tunnels into one sentence (their
    names 10 -> 5 -> 3 -> none); the headline's reasons go (they are the table's), then its source sentence (it stays in
    the note); drop unread rows from the end; two names in the headline; drop abnormal rows from the end; no names. The
    tunnel/up/down/bfd columns are never shed. Whatever was shed, folded or dropped is said in the headline, so a cut table
    is never read as the whole (R818-1: at 32 nodes nothing said so).
    """
    head0 = str(envelope.get("headline") or "")
    # Only a headline this module wrote is shortened; anything else is kept as given. One node's answer puts the node's
    # name in front ("esx10: …", #830 N-31) -- still this module's line, and the name stays while the rest is shortened
    # (review R840-2: read as foreign, it skipped the ladder and went over a cap of 1000).
    base = tunnel_headline(rows)
    lead = head0[:-len(base)] if base and head0.endswith(base) else ""
    if lead and not re.fullmatch(r"[^\s:]+: ", lead):
        lead = ""
    own = head0 == base or bool(lead)
    all_bad = [r for r in rows if r["_kind"] == TUNNEL_BAD]
    all_unread = [r for r in rows if r["_kind"] == TUNNEL_UNREAD]

    def build(cols: List[str], shown: List[Row], folded: List[Row], named: int) -> Dict[str, Any]:
        out = dict(envelope)
        said: List[str] = []
        if folded:
            names = (": " + _names(folded, named)) if named else ""
            said.append(f"표 없음 — 모든 노드가 UP 만 있음({len(folded)}대{names})" if not shown
                        else f"표에는 {len(shown)}대만 적음 — 그 밖에 UP 만 있는 노드 {len(folded)}대{names}")
        kept_bad = [r for r in shown if r["_kind"] == TUNNEL_BAD]
        kept_unread = [r for r in shown if r["_kind"] == TUNNEL_UNREAD]
        if len(kept_bad) < len(all_bad):
            said.append(f"응답 상한 때문에 표에는 이상 있는 노드 {len(all_bad)}대 중 {len(kept_bad)}대만 적음")
        if len(kept_unread) < len(all_unread):
            said.append(f"표에서 뺀 확인 못 함 노드 {len(all_unread) - len(kept_unread)}대")
        gone = [c for c in columns if c not in cols]
        if gone and shown:
            said.append("상한 때문에 " + "·".join(gone) + " 열은 뺌")
        out["headline"] = head0 + (" " + ". ".join(said) + "." if said else "")
        if not head0.endswith("transport-node-status."):
            out["note"] = str(envelope.get("note") or "") + " Source: GET /api/v1/transport-zones/transport-node-status."
        out["data"] = {"_format": "markdown", "columns": cols,
                       "table": markdown_table(cols, shown),
                       "_note": (f"all {len(shown)} rows; paste `table` as-is." if len(shown) == len(rows)
                                 else f"{len(shown)} of {len(rows)} nodes in the table; the headline says the rest. "
                                      "Paste `headline`, then `table` as-is.")}
        if not shown:
            # Every node folded (all UP): an empty table under the headline would read as "no nodes".
            out["data"] = []
            out["note"] = str(out.get("note") or "") + " Every node is counted in `headline`; there is no table. Reply with `headline` only."
        out.pop("more", None)
        if short:
            # Kept on every build after the rung that set it (the rows dropped after it rebuild the answer).
            out["note"] = (TUNNEL_SHORT_NOTE + " Paste `headline`, then `table`." if shown
                           else "Every node is counted in `headline`; there is no table. Reply with `headline` only.")
            if isinstance(out.get("data"), dict):
                out["data"] = dict(out["data"], _note="Paste `table` as-is.")
        return out

    short = False
    cols = list(columns)
    shown, folded, named = list(rows), [], 0
    out = build(cols, shown, folded, named)

    def over() -> bool:
        return size(out) > cap

    for drop in TUNNEL_SHED:
        if over() and drop in cols:
            cols.remove(drop)
            out = build(cols, shown, folded, named)
    if over() and any(r["_kind"] == TUNNEL_UP for r in rows):
        # The UP-only rows go from the end, as few as the cap asks (the most UP rows that fit, found by halving), their
        # names said in the headline; the abnormal and unread rows stay.
        others = [r for r in rows if r["_kind"] != TUNNEL_UP]
        ups = [r for r in rows if r["_kind"] == TUNNEL_UP]
        for named in (10, 5, 3, 0):
            lo, hi = 0, len(ups) - 1           # how many UP rows stay in the table
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if size(build(cols, others + ups[:mid], ups[mid:], named)) <= cap:
                    lo = mid
                else:
                    hi = mid - 1
            shown, folded = others + ups[:lo], ups[lo:]
            out = build(cols, shown, folded, named)
            if not over():
                break

    def headline(**how: Any) -> None:
        nonlocal head0, out
        if over() and own:
            head0 = lead + tunnel_headline(rows, **how)
            out = build(cols, shown, folded, named)

    def drop_rows(kind: str) -> None:
        nonlocal shown, out
        while over() and len(shown) > 1 and any(r["_kind"] == kind for r in shown):
            last = max(i for i, r in enumerate(shown) if r["_kind"] == kind)
            shown = shown[:last] + shown[last + 1:]
            out = build(cols, shown, folded, named)

    headline(why=False)
    headline(why=False, source=False)
    drop_rows(TUNNEL_UNREAD)
    headline(named=2, why=False, source=False)
    if over() and not lead:
        short = True
        # Still over with abnormal rows about to go (#849 N-30: 1,097 of 1,000 at 80 nodes, 40 down, one row left): the
        # long column guide goes before an abnormal node does; the two facts the reader needs stay. One node's answer has its
        # own last rung below.
        out = build(cols, shown, folded, named)
    drop_rows(TUNNEL_BAD)
    headline(named=0, why=False, source=False)
    if over() and lead and out.get("data") and len(rows) == 1 and len(shown) == 1:
        # Only with the whole table under it: one node, its one row shown. An all-UP node has none, and "아래 표" over
        # `data: []` pointed the reader at nothing (review R840r2 P2-2); over a cut table it lost "표에는 1대만"
        # (review R840r3-1).
        # One node's answer still over a cap of 1000 (review R840-2: main answered these sentences with a document under
        # the cap): the long column guide goes, its two facts the reader needs stay.
        out["note"] = ("'-' means NSX gave no tunnel data for that node: unknown, not zero. Which tunnel is down is not in "
                       "this read. Paste `headline`, then `table`.")
        if over():
            # The one fact the reader came for stays: a node with a tunnel down says so (review R846-P3-4).
            out["headline"] = lead + ("터널에 이상(DOWN 등)이 있습니다 — 아래 표(열은 상한 때문에 줄임)."
                                      if rows[0]["_kind"] == TUNNEL_BAD else "터널 상태는 아래 표(열은 상한 때문에 줄임).")
    return out


def node_os_row(node: Dict[str, Any], shown: str = "") -> Row:
    """One appliance node (GET /api/v1/node or /cluster/{id}/node, K).
    The OS (Ubuntu) release is not a NodeProperties field; only the kernel
    version is, and it is not turned into an Ubuntu version here."""
    return {
        "node": shown or str(node.get("hostname") or node.get("fully_qualified_domain_name") or ""),
        "node_type": str(node.get("node_type") or ""),
        "product_version": str(node.get("product_version") or ""),
        "node_version": str(node.get("node_version") or ""),
        "kernel_version": str(node.get("kernel_version") or ""),
    }


# --------------------------------------------------------------------------
# Refiners: narrow by what the sentence says.

_ORDER = ("critical", "high", "medium", "low")
# English words match whole tokens ("low" is inside "follow"); Korean ones
# match the start of a token ("치명적인", "치명적이지").
_SEVERITY_WORDS = {"critical": ("critical", "크리티컬", "치명"),
                   "high": ("high", "높음"),
                   "medium": ("medium", "중간"),
                   "low": ("low", "낮음")}
# "가장 심각한 NSX 알람" asks for the worst first, not for one severity: as a
# HIGH filter it answered "no alarms" while a CRITICAL one was open (lab QA
# 2026-10-15). Plain "심각한 알람" means the severe ones: CRITICAL and HIGH.
_WORST = ("가장심각", "제일심각", "가장높은", "mostsevere", "mostcritical", "worst", "highestseverity")
# An order by severity is not a filter ("심각도 낮은 순으로", "심각도별").
# It is cut out before the words are read, so "낮은" there is not LOW. Time
# orders ("어제부터", "시간 순서로") are not touched: they kept the named
# severity from being applied (QA 2026-10-15).
_SEVERITY_ORDER = re.compile(r"(?:심각도|중요도|severity)\S*\s*(?:높은|낮은)\s*(?:순|것부터|거부터)"
                             r"|(?:높은|낮은)\s*(?:것부터|거부터)"
                             r"|(?:심각도|중요도)\s*(?:별|분포|순)|(?:by|order\s+by)\s+severity")
# "높은/낮은" alone is not a severity ("메모리 사용량 높은 알람").
_SEVERITY_HIGH = re.compile(r"(?:심각도|중요도|등급|severity)\S*\s*높")
_SEVERITY_LOW = re.compile(r"(?:심각도|중요도|등급|severity)\S*\s*낮")
# Not "아니면": "critical 알람 아니면 high 알람" is "or" (QA 2026-10-15).
_NEGATION = ("아닌", "아니고", "아니라", "제외", "빼고", "뺀", "말고", "이외", "않")
_NEGATION_WORDS = {"외", "외에", "외의"}
# Particles stuck to the words between a severity and its negation/bound.
_FILLER_PREFIX = ("알람", "알림", "경보")
# Bounds after a severity: "high 이상", "medium 이하", "critical 미만",
# "medium 초과", "low 보다 높은". As plain words they answered with only the
# bound itself, or the opposite (QA 2026-10-15).
_BOUND = {"이상": "ge", "이하": "le", "미만": "lt", "초과": "gt"}
_FILLER = {"알람", "알림", "경보", "alarm", "alarms", "이나", "나", "가", "이", "또는", "or", "and",
           "것", "거", "및", "과", "와", "하고", "은", "는", "들", "등급", "만", "이지", "하지",
           "적", "인", "레벨", "level", "severity", "심각도", "the", "ones",
           "를", "을", "도", "급", "everything", "all"}
# Hyphen/underscore/dot keep a name whole: "edge-high-01", "high_availability"
# and "critical-app" are names, and their "high" filtered the node's other
# alarms away (QA 2026-10-15).
_TOKEN = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*|[가-힣]+")


# What may stand between a severity and its own bound: "high 등급 이상",
# "critical 알람 이하". Not another severity or a conjunction: in
# "critical 하고 medium 이하" the bound is medium's alone, and reading it
# for critical too dropped the CRITICAL alarms (QA 2026-10-15).
_BOUND_SKIP = {"등급", "레벨", "level", "급", "severity", "심각도"}
# "이상" is also "abnormal". Only its abnormal forms are refused, so the
# comparison keeps its particles ("이상은", "이상을", "이상에서"): a closed
# list of allowed tails dropped those to the one severity (QA 2026-10-15).
_ABNORMAL_TAIL = ("해", "한", "하", "함", "치", "없", "징후")
_EN_BOUND = {("or", "higher"): "ge", ("or", "above"): "ge", ("or", "more"): "ge",
             ("and", "above"): "ge", ("or", "lower"): "le", ("or", "below"): "le",
             ("or", "less"): "le", ("and", "below"): "le"}


def _bound_after(tokens: List[str], i: int) -> str:
    j = i + 1
    while j < len(tokens) and (tokens[j] in _BOUND_SKIP or tokens[j].startswith(_FILLER_PREFIX)):
        j += 1
    if tokens[max(0, i - 2):i] == ["at", "least"]:       # "at least high"
        return "ge"
    if tokens[max(0, i - 2):i] == ["at", "most"]:
        return "le"
    if j >= len(tokens):
        return ""
    if tuple(tokens[j:j + 2]) in _EN_BOUND:              # "medium or higher"
        return _EN_BOUND[tuple(tokens[j:j + 2])]
    tok = tokens[j]
    # "high 알람 이상이 있어/없어?" is about something abnormal; "high 이상
    # 있어?" right after the severity is a comparison.
    after_alarm = any(t.startswith(_FILLER_PREFIX) for t in tokens[i + 1:j])
    nxt = tokens[j + 1] if j + 1 < len(tokens) else ""
    for word, bound in _BOUND.items():
        if not tok.startswith(word):
            continue
        tail = tok[len(word):]
        if tail.startswith(_ABNORMAL_TAIL) or nxt.startswith("징후"):
            return ""
        if after_alarm and tail in ("", "이", "가") and nxt.startswith(("있", "없", "여부")):
            return ""
        return bound
    if tok == "보다" and j + 1 < len(tokens):
        if tokens[j + 1].startswith(("높", "심각")):
            return "gt"
        if tokens[j + 1].startswith("낮"):
            return "lt"
    return ""


def _severity_of(token: str) -> str:
    # "high-severity", "critical-level", "sev-high" are severities, unlike
    # names such as "edge-high-01" that keep the whole token.
    token = re.sub(r"^sev-|-(?:severity|priority|level|sev)$", "", token)
    for sev, words in _SEVERITY_WORDS.items():
        for w in words:
            if (token in (w, w + "s") if w.isascii() else token.startswith(w)):
                return sev
    if (token.startswith("심각") and not token.startswith("심각도")) or token == "severe":
        return "severe"
    return ""


def _read_severities(text: str):
    """(named, negated, severe_said, severe_negated, at_least) from the words.

    A negation counts for every severity before it in the same phrase:
    "critical 아닌", "critical 알람 빼고", "critical 이나 high 가 아닌",
    "not critical", "안 심각한". These answered with the very severity the
    sentence excluded (QA 2026-10-15).
    """
    tokens: List[str] = []
    for tok in _TOKEN.findall(text):
        tokens += ["non", tok[4:]] if tok.startswith("non-") else [tok]   # "non-critical"
    named, negated, at_least = [], [], []
    severe = severe_neg = False
    for i, tok in enumerate(tokens):
        sev = _severity_of(tok)
        if not sev:
            continue
        before = tokens[max(0, i - 2):i]
        # "but" negates only after all/everything ("all but low"); in "not
        # critical but high" it starts the wanted part (QA 2026-10-15).
        neg = bool(before) and (before[-1] in ("not", "non", "except", "excluding", "without", "안", "덜")
                                or before == ["other", "than"]
                                or (before[-1] == "but" and any(t in ("all", "everything", "any", "anything")
                                                                 for t in tokens[:i - 1])))
        if not neg:
            for j, nxt in enumerate(tokens[i + 1:], start=i + 1):
                if nxt.startswith(_NEGATION) or nxt in _NEGATION_WORDS:
                    # "high 외에 critical 도": 외 followed by another severity adds.
                    # Only with "도" after it; "critical 외의 high 알람" is HIGH.
                    later = tokens[tokens.index(nxt, i + 1) + 1:]
                    def also(k):             # "critical 도", "critical 알람도"
                        return any(t == "도" or (t.startswith(_FILLER_PREFIX) and t.endswith("도"))
                                   for t in later[k + 1:k + 3])
                    adds = nxt in _NEGATION_WORDS and any(
                        _severity_of(t) and also(k) for k, t in enumerate(later[:3]))
                    neg = not adds
                    break
                if nxt in _FILLER or nxt.startswith(_FILLER_PREFIX) or _severity_of(nxt):
                    continue
                if nxt.startswith(tuple(_BOUND)):    # "medium 이하는 빼고"
                    continue
                break
        bound = _bound_after(tokens, i) if sev != "severe" else ""
        if bound and neg:
            # "medium 이하는 빼고": the whole span goes, not just medium.
            k = _ORDER.index(sev)
            negated += {"ge": _ORDER[:k + 1], "gt": _ORDER[:k],
                        "le": _ORDER[k:], "lt": _ORDER[k + 1:]}[bound]
            continue
        if bound:
            at_least.append((sev, bound))
        if sev == "severe":
            severe, severe_neg = True, severe_neg or neg
        else:
            (negated if neg else named).append(sev)
    return named, negated, severe, severe_neg, at_least


def refine_alarms(rows: List[Row], request: str) -> List[Row]:
    text = (request or "").lower()
    packed = re.sub(r"\s+", "", text)
    wanted: List[str] = []
    if not any(w in packed for w in _WORST):
        text = _SEVERITY_ORDER.sub(" ", text)
        named, negated, severe, severe_neg, at_least = _read_severities(text)
        if named:
            def span(sev, bound):            # _ORDER runs worst first
                k = _ORDER.index(sev)
                return {"ge": _ORDER[:k + 1], "gt": _ORDER[:k],
                        "le": _ORDER[k:], "lt": _ORDER[k + 1:]}[bound]
            bounded = {sev for sev, _ in at_least}
            wanted = [s for s in named if s not in bounded]
            spans = [set(span(sev, b)) for sev, b in at_least]
            if spans:
                # Two bounds are a range ("medium 이상 high 이하" = H+M), not
                # a union of everything (QA 2026-10-15). One bound is just
                # its span, beside any plain severity ("critical 또는 medium 이상").
                inside = set.intersection(*spans) if len(spans) > 1 else spans[0]
                wanted += [s for s in _ORDER if s in inside and s not in wanted]
                if not wanted:
                    return []                # "critical 초과": nothing is above
        elif negated:
            wanted = [s for s in _ORDER if s not in negated]
        elif severe:
            wanted = ["medium", "low"] if severe_neg else ["critical", "high"]
        elif _SEVERITY_HIGH.search(text):
            wanted = ["critical", "high"]
        elif _SEVERITY_LOW.search(text):
            wanted = ["low"]
    if wanted:
        rows = [r for r in rows if str(r.get("severity", "")).lower() in wanted]
    if any(w in text for w in ("해결된", "resolved", "전체", "모든", "all ")):
        return rows
    return [r for r in rows if str(r.get("status", "")).upper() in ("OPEN", "ACKNOWLEDGED", "")]


def refine_nodes(rows: List[Row], request: str) -> List[Row]:
    text = re.sub(r"\s+", "", (request or "").lower())
    if any(w in text for w in ("엣지", "edge")) and not any(w in text for w in ("호스트", "host")):
        return [r for r in rows if r.get("type") == "edge"]
    if any(w in text for w in ("호스트", "host", "esx")) and not any(w in text for w in ("엣지", "edge")):
        return [r for r in rows if r.get("type") == "host"]
    return rows


def refine_segments(rows: List[Row], request: str) -> List[Row]:
    text = leftout.one_blank(request).lower()
    if leftout.NO_GATEWAY.search(text):
        rows, text = [r for r in rows if not r.get("gateway")], leftout.NO_GATEWAY.sub(" ", text)
    vlan_out, overlay_out = leftout.VLAN_OUT.search(text), leftout.OVERLAY_OUT.search(text)
    if vlan_out or overlay_out:
        # "VLAN 세그먼트 빼고" was the VLAN segments alone.
        gone = {t for t, out in (("VLAN", vlan_out), ("overlay", overlay_out)) if out}
        return [r for r in rows if r.get("type") not in gone]
    out = leftout.VLAN_ID_OUT.search(text) if leftout.one_vlan(text) else None
    if out:
        rows = [r for r in rows if not leftout.has_vlan(r, int(out["id"]))]
        text = text[:out.start()] + " " + text[out.end():]     # "VLAN 100 빼고 세그먼트 목록" asks for the overlay ones too
        return [r for r in rows if r.get("type") == "VLAN"] if "vlan" in text and "overlay" not in text else rows
    ids = leftout.VLAN_ID.findall(text)
    if len(ids) == 1 and leftout.one_vlan(text) and not leftout.TURNED.search(text):
        # "VLAN 200 세그먼트 있어?" was every VLAN segment, VLAN 100's as the one that is asked for.
        return [r for r in rows if leftout.has_vlan(r, int(ids[0]))]
    if leftout.both_kinds(text):
        return rows                                        # "VLAN 세그먼트랑 오버레이 세그먼트 개수 비교" was the VLAN ones alone
    if "vlan" in text and "overlay" not in text:
        return [r for r in rows if r.get("type") == "VLAN"]
    if "overlay" in text or "오버레이" in text:
        return [r for r in rows if r.get("type") == "overlay"]
    return rows


# What may stand beside a service's name when the sentence asks for that service: an allow-list, since "HTTP 말고", "HTTP 를 제외한"
# and "직접 만든 HTTP 서비스" name it too and want the others (QA of #1189).
_SERVICE_ASKED = re.compile(
    r"서비스|정의|목록|리스트|상세|정보|내용|포트|프로토콜|번호|(?<![a-z])(?:nsx|services?|definitions?|entries|list|show|me|the|and|or|of|details?|ports?|please)(?![a-z])"
    r"|(?:보여|알려|찾아)\s*(?:줘|주세요|줄래)?요?|(?:확인|조회)\s*(?:해)?\s*(?:줘|주세요|줄래)?요?|표로|어떤|있어|있나|있는지|좀|뭐야|뭐|몇|번|이야|(?:와|과|이랑|랑|하고|및|의|은|는|이|가|을|를|에서|에|도|요)(?![가-힣])|[\s,·/?.!'\"]")
_SERVICE_TURNED_DOWN = re.compile(r"말고|빼|뺀|제외|(?<![가-힣])외(?:에|의)?(?![가-힣])|이외|아닌|아니|직접|내가|제가|우리가|사용자\s*정의|커스텀|(?<![a-z])(?:custom|except|excluding|without|not|non|other\s+than)(?![a-z])")


def service_turned_down(request: str) -> bool:
    """Whether a service named in the sentence is one to leave out, or only one of the user's own is asked for."""
    return bool(_SERVICE_TURNED_DOWN.search((request or "").lower()))


def refine_services(rows: List[Row], request: str) -> List[Row]:
    text = (request or "").lower()
    if any(w in text for w in ("기본", "default", "전체", "모든")):
        return rows
    # "HTTPS 서비스 정의": the one that was named, built in or not (#1135).
    left, named = text, []
    for r in sorted(rows, key=lambda r: -len(str(r.get("name") or ""))):             # "HTTP-ALT" before "HTTP"
        name = str(r.get("name") or "").lower()
        whole = re.compile(r"(?<![a-z0-9_.-])" + re.escape(name) + r"(?![a-z0-9_-])")
        if len(name) >= 3 and whole.search(left):
            left = whole.sub(" ", left)
            named.append(name)
    if named and not _SERVICE_ASKED.sub("", left):
        return [r for r in rows if str(r.get("name") or "").lower() in named]
    custom = [r for r in rows if not r.get("default")]
    return custom or rows


def refine_policies(rows: List[Row], request: str) -> List[Row]:
    text = (request or "").lower()
    for cat in ("Ethernet", "Emergency", "Infrastructure", "Environment", "Application"):
        if cat.lower() in text:
            return [r for r in rows if str(r.get("category", "")).lower() == cat.lower()]
    return rows


def refine_node_users(rows: List[Row], request: str) -> List[Row]:
    """"admin 계정 비밀번호 정책": the users the sentence names, by whole
    token ("admin" is not inside "administrator" here, and "root" not in
    "rootfs"); none named means every user."""
    tokens = set(re.findall(r"[a-z][a-z0-9_-]*", (request or "").lower()))
    named = [r for r in rows if str(r.get("name", "")).lower() in tokens]
    return named or rows


def refine_host_switches(rows: List[Row], request: str) -> List[Row]:
    """Profiles only, or hosts only, when the sentence says which; "NSX on
    DVPG 활성화 돼 있어?" names neither and gets both."""
    text = re.sub(r"\s+", "", (request or "").lower())
    # "호스트 스위치 모드" names the object, not the hosts, and "전송 노드
    # 프로파일" names the profile, not the nodes: both taken out first.
    text = re.sub(r"호스트스위치|hostswitch", "", text)
    profile = any(w in text for w in ("프로파일", "profile", "tnp"))
    text = re.sub(r"(?:전송|트랜스포트)노드프로파일|transportnodeprofile", "", text)
    host = any(w in text for w in ("호스트", "host", "esx", "전송노드", "트랜스포트노드", "transportnode"))
    if profile and not host:
        return [r for r in rows if r.get("kind") == "프로파일"]
    if host and not profile:
        return [r for r in rows if r.get("kind") == "호스트"]
    return rows


# --------------------------------------------------------------------------
# NSX Manager's own backup: the schedule, the file server and how the last backups went (#449).

_WEEKDAYS = ("일", "월", "화", "수", "목", "금", "토")          # NSX: 0 = Sunday


def _stamp_kst(ms: Any) -> str:
    """An NSX millisecond timestamp in the user's calendar: "2026-11-10 02:00 KST"."""
    try:
        moment = datetime.fromtimestamp(int(ms) / 1000.0, _user_tz())
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    return f"{moment.strftime('%Y-%m-%d %H:%M')} {moment.tzname() or ''}".strip()


def _every(seconds: Any) -> str:
    try:
        n = int(seconds)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    for size, word in ((86400, "일"), (3600, "시간"), (60, "분")):
        if n % size == 0:
            return f"{n // size}{word}마다 ({n}초)" if size != 86400 else f"{n // size}일마다 ({n}초)"
    return f"{n}초마다"


def backup_schedule_text(config: Dict[str, Any]) -> str:
    """"매주 월·수 02:00 (NSX Manager 시각)", "1시간마다 (3600초)" or "일정 없음"."""
    schedule = config.get("backup_schedule") or {}
    kind = str(schedule.get("resource_type") or "")
    if kind == "WeeklyBackupSchedule" or "days_of_week" in schedule:
        days = [_WEEKDAYS[d] for d in sorted({d for d in schedule.get("days_of_week") or [] if isinstance(d, int)})
                if 0 <= d <= 6]
        when = f"{int(schedule.get('hour_of_day') or 0):02d}:{int(schedule.get('minute_of_day') or 0):02d}"
        every_day = len(days) == 7
        return f"매일 {when} (NSX Manager 시각)" if every_day else \
            f"매주 {'·'.join(days) if days else '요일 미지정'} {when} (NSX Manager 시각)"
    if kind == "IntervalBackupSchedule" or "seconds_between_backups" in schedule:
        return _every(schedule.get("seconds_between_backups")) or "주기 미지정"
    return "일정 없음"


def _backup_server_text(config: Dict[str, Any]) -> str:
    server = config.get("remote_file_server") or {}
    host = server.get("server") or ""
    if not host:
        return "등록 안 됨"
    protocol = ((server.get("protocol") or {}).get("protocol_name") or "sftp").lower()
    port = f":{server['port']}" if server.get("port") else ""
    return f"{protocol}://{host}{port}{server.get('directory_path') or ''}"


def _last_backup_text(statuses: Any) -> str:
    """The newest of a list of BackupOperationStatus: "성공 · 2026-11-10 02:00 KST" or the failure and its code."""
    records = [r for r in (statuses or []) if isinstance(r, dict)]
    if not records:
        return "기록 없음"
    last = max(records, key=lambda r: r.get("end_time") or r.get("start_time") or 0)
    when = _stamp_kst(last.get("end_time") or last.get("start_time"))
    if last.get("success"):
        return f"성공 · {when}" if when else "성공"
    why = " ".join(x for x in (last.get("error_code") or "", last.get("error_message") or "") if x)
    return "실패" + (f" · {when}" if when else "") + (f" · {why[:120]}" if why else "")


def backup_rows(overview: Dict[str, Any]) -> List[Row]:
    """The backup settings and last results of one NSX Manager (GET /api/v1/cluster/backups/overview).

    The overview never carries the passphrase or the password; neither is shown.
    """
    config = overview.get("backup_config") or {}
    history = overview.get("backup_operation_history") or {}
    current = overview.get("current_backup_operation_status") or {}
    rows: List[Row] = [
        {"항목": "자동 백업", "값": "켜짐" if config.get("backup_enabled") else "꺼짐"},
        {"항목": "일정", "값": backup_schedule_text(config)},
        {"항목": "백업 서버", "값": _backup_server_text(config)},
        {"항목": "마지막 클러스터 백업", "값": _last_backup_text(history.get("cluster_backup_statuses"))},
        {"항목": "마지막 노드 백업", "값": _last_backup_text(history.get("node_backup_statuses"))},
        {"항목": "마지막 인벤토리 백업", "값": _last_backup_text(history.get("inventory_backup_statuses"))},
    ]
    if str(current.get("operation_type") or "NONE").upper() != "NONE":
        rows.append({"항목": "진행 중", "값": " · ".join(x for x in (
            current.get("current_step_message") or current.get("current_step") or "백업 중",
            _stamp_kst(current.get("start_time")) and f"시작 {_stamp_kst(current.get('start_time'))}") if x)})
    return rows


def backup_headline(rows: List[Row]) -> str:
    by = {r["항목"]: r["값"] for r in rows}
    head = f"NSX Manager 백업 {by.get('자동 백업', '')}"
    if by.get("자동 백업") == "켜짐":
        head += f" · {by.get('일정', '')}"
    head += f" · 마지막 클러스터 백업 {by.get('마지막 클러스터 백업', '기록 없음')}"
    return head


# --------------------------------------------------------------------------

ROUTES: List[Route] = [
    Route(
        key="segments",
        words=[["세그먼트", "segment", "논리스위치", "logicalswitch"]],
        exclude=["프로파일", "profile", "포트", "port"],
        path=f"{POLICY}/infra/segments",
        shape=segment_row,
        columns=["name", "gateway", "subnet", "transport_zone", "type", "vlan"],
        subject="세그먼트",
        refine=refine_segments,
        note=("Segments (logical switches). `gateway` is the Tier-1/Tier-0 the "
              "segment connects to, read from connectivity_path -- no second "
              "call needed."),
    ),
    Route(
        key="tier0s",
        words=[["tier0", "t0", "티어0", "티어제로", "tier-0", "티어-0"]],
        exclude=["tier1", "t1", "티어1", "둘다", "모든게이트웨이"],
        path=f"{POLICY}/infra/tier-0s",
        shape=tier0_row,
        columns=["name", "ha_mode", "failover_mode", "transit_subnets"],
        subject="Tier-0 게이트웨이",
        note="Tier-0 gateways: the edge-side routers that connect to the physical network.",
    ),
    Route(
        key="tier1s",
        words=[["tier1", "t1", "티어1", "티어원", "tier-1", "티어-1"]],
        exclude=["tier0", "t0", "티어0"],
        path=f"{POLICY}/infra/tier-1s",
        shape=tier1_row,
        columns=["name", "tier0", "ha_mode", "failover_mode", "route_advertisement"],
        subject="Tier-1 게이트웨이",
        note="Tier-1 gateways and the Tier-0 each one is linked to (tier0_path).",
    ),
    Route(
        key="gateways",
        words=[["게이트웨이", "gateway", "라우터", "router"]],
        exclude=["방화벽", "firewall", "정책", "policy", "세그먼트", "segment"],
        path="GATEWAYS",                       # both tiers; special-cased
        shape=tier1_row,
        columns=["name", "tier", "tier0", "ha_mode", "failover_mode"],
        subject="게이트웨이",
        note="Every gateway, Tier-0 and Tier-1, in one table; `tier0` names the parent of a Tier-1.",
    ),
    Route(
        # "T0, T1 게이트웨이 정보와 세그먼트 보여줘" went to segments alone (the
        # gateway routes veto "세그먼트") and the answer did not say the
        # gateways were left out (lab QA 2026-10-15). Two word groups, so it
        # wins over the one-group routes when both are in the sentence.
        key="gateways_segments",
        # "t0"/"t1" must stand alone: as substrings they pulled segment names
        # ("seg-t1-web", "vlan-t0-uplink") here (QA 2026-10-15).
        words=[["게이트웨이", "gateway", "라우터", "router", "tier0", "=t0", "티어0",
                "tier1", "=t1", "티어1"],
               ["세그먼트", "segment", "논리스위치", "logicalswitch"]],
        # "seg-web 세그먼트는 어느 게이트웨이에 붙어 있어?" is one segment's
        # gateway column (demo N3), not a request for both lists. So are
        # "세그먼트의 게이트웨이", "segments and their gateway", and
        # "<gateway> 에 연결된 세그먼트" (segments filtered by gateway).
        exclude=["방화벽", "firewall", "정책", "policy", "프로파일", "profile", "포트", "port",
                 "어느", "어떤게이트웨이", "붙어", "연결된게이트웨이", "which",
                 "의게이트웨이", "세그먼트게이트웨이", "segmentgateway", "segmentsgateway",
                 "theirgateway", "게이트웨이ip", "gatewayip", "에붙은", "에연결된", "에연결",
                 "connectedto", "attachedto", "업링크세그먼트", "uplinksegment"],
        path="GATEWAYS_SEGMENTS",              # special-cased in query.py
        shape=lambda r: r,
        columns=["kind", "name", "connected_to", "subnet", "detail"],
        subject="게이트웨이와 세그먼트",
        note=("Gateways (Tier-0, Tier-1) and segments in one table: `connected_to` is "
              "a Tier-1's Tier-0 or a segment's gateway."),
    ),
    Route(
        # "NSX 토폴로지 그려줘", "ks-t0-gw01 구성도", "seg-web01 토폴로지": the
        # gateways-and-segments rows drawn as a ```mermaid chart, the NSX
        # Manager UI's Network Topology in text (BACKLOG #103, 2026-10-20).
        # Outranks gateways_segments/tier0s/segments when a drawing word is in
        # the sentence. A BGP, HA, firewall or "which gateway" question keeps
        # its own route; a "how to" is documentation.
        key="topology",
        words=[["토폴로지", "topology", "구성도", "그려줘", "그려", "그림", "diagram",
                "다이어그램", "관계도", "관계"]],
        exclude=["bgp", "이웃", "neighbor", "peer", "=ha", "방화벽", "firewall", "dfw",
                 "규칙", "rule", "그룹", "group", "방법", "how", "절차", "설정", "구성하",
                 "configure", "어느", "어떤", "붙어", "상태", "status", "알람", "alarm",
                 "로그", "=log", "문서", "매뉴얼",     # "=log": "topology" contains "log" (QA #14 L2)
                 # vSphere's own picture is vcenter_query's (topics.py sends
                 # it there); "vSphere 구성도" drew T0/T1 here (QA #14, 2026-10-20).
                 "vsphere", "vcenter", "클러스터", "cluster", "호스트", "=host", "=esx",
                 # "전송 노드 토폴로지" is the transport-node table, as on
                 # main; the T0/T1 picture has no transport nodes (QA 2 on #14).
                 "전송", "transport", "tep",
                 "esx0", "esx1", "인벤토리", "inventory", "vcf", "플릿", "fleet", "인프라"],
        path="GATEWAYS_SEGMENTS",              # special-cased in query.py
        shape=lambda r: r,
        columns=["kind", "name", "connected_to", "subnet", "detail"],
        subject="게이트웨이·세그먼트",
        note=("Gateways (Tier-0, Tier-1) and segments as a mermaid chart in "
              "`reply`; the table follows when it fits."),
        rank=2,
    ),
    Route(
        # "seg-test 는 어느 T1, T0 를 통해?", "seg-test 세그먼트의 Tier-1 Tier-0
        # 경로": one segment's way out (segment -> Tier-1 -> Tier-0), read off
        # connectivity_path and the Tier-1's tier0_path. The gateway asks
        # this for each NSX port group of a VM it draws (VM topology,
        # 2026-10-21); a person can ask it as well. A path word and a gateway
        # word together: "어느 게이트웨이에 붙어 있어?" alone stays the
        # segment list's gateway column (demo N3). Routing, BGP and firewall
        # "paths" are other questions.
        key="segment_path",
        words=[["경로", "path", "통해", "거쳐", "via", "체인", "chain"],
               ["tier0", "=t0", "티어0", "tier1", "=t1", "티어1", "게이트웨이", "gateway"]],
        exclude=["bgp", "ospf", "라우팅", "routing", "라우트", "routetable", "트레이스", "traceflow",
                 "방화벽", "firewall", "dfw", "규칙", "rule", "방법", "how", "절차", "설정", "문서",
                 "매뉴얼", "로그", "=log", "알람", "alarm", "nat", "vpn", "dhcp", "토폴로지", "topology",
                 "구성도", "그려",
                 # A symptom or another object's path, not a segment's way out (A's review of #43):
                 # "Avi LB VIP 경로가 T1 에서 분리한 뒤에도 T0 에서 안 빠져" is KB 372253's,
                 # "Tier-0 게이트웨이 HA 경로" / "T0 업링크 경로" the Tier-0 list's,
                 # "Tier-1 게이트웨이를 통해 연결된 세그먼트" the gateways-and-segments table.
                 "vip", "avi", "로드밸런서", "loadbalancer", "=lb", "=ha", "업링크", "uplink", "분리", "빠져",
                 "빠지지", "안빠", "장애", "문제", "오류", "에러", "error", "실패", "fail", "원인", "왜",
                 "연결된", "연결되어", "붙은", "붙어"],
        path="SEGMENT_PATH",                   # special-cased in query.py
        shape=lambda r: r,
        columns=["name", "type", "subnet", "tier1", "tier0"],
        subject="세그먼트",
        note=("Each segment's path out: its Tier-1 (connectivity_path) and that "
              "Tier-1's Tier-0 (tier0_path); empty means not attached."),
        rank=3,
        exclude_outside_names=True,
    ),
    Route(
        key="transport_zones",
        # "전송 영역" is the vSphere Client's Korean label for a transport zone (200-question run, 2026-10-29).
        words=[["트랜스포트존", "전송존", "전송영역", "transportzone", "tz목록", "transportzones"]],
        path=f"{POLICY}{ENFORCEMENT}/transport-zones",
        shape=transport_zone_row,
        columns=["name", "type", "default"],
        subject="트랜스포트 존",
        note="Transport zones: OVERLAY or VLAN, and which one is the default.",
    ),
    Route(
        # "EC-01 엣지 클러스터에는 2개의 가상 머신(VIRTUAL_MACHINE) 보여줘" got the
        # cluster's own row (members: 2) instead of the two edge nodes
        # (2026-10-08): the member nodes of a named edge cluster, or of every
        # cluster when none is named.
        key="edge_cluster_members",
        # "Edge 클러스터 구성도", "Edge 클러스터 토폴로지 그려줘": the picture
        # people mean is which edge nodes the cluster holds -- they fell to
        # the manual's Edge pages (157, 2026-10-20; QA 2 on #14).
        words=[["엣지클러스터", "edgecluster", "엣지cluster", "edge클러스터", "에지클러스터"],
               ["멤버", "member", "노드", "node", "가상머신", "virtual_machine", "virtualmachine",
                "vm", "구성", "포함", "속한", "소속", "들어있", "들어간", "어떤엣지", "어느엣지",
                "토폴로지", "topology", "그려", "그림", "diagram", "도식"]],
        exclude=["클러스터목록", "엣지클러스터목록", "클러스터수", "몇개의엣지클러스터",
                 # "Edge 클러스터 구성 방법" is the manual's, not this table.
                 "방법", "절차", "how", "구성하", "설정하", "configure", "문서", "매뉴얼"],
        path=f"{MANAGER}/edge-clusters",
        shape=passthrough_row,
        columns=["name", "cluster", "ip", "state", "maintenance"],
        subject="엣지 클러스터 멤버 노드",
        unit="대",
        note=("The edge nodes that are members of the edge cluster (manager API "
              "edge-clusters.members -> transport-nodes), with each node's realized "
              "`state` and maintenance mode."),
    ),
    Route(
        # #656 N-25 (from #224): "NSX Edge HA 상태가 어때?" had no route -- with the bundle loaded it opened one page
        # ("… Maintenance Mode On HA Failover"), without it "no pinned question". The pieces were three questions apart:
        # the edge clusters' member nodes with their state, and each gateway's HA and failover mode. One answer from the
        # reads the overview already makes. Which node is Active right now is NOT in those reads and is said so, not
        # guessed from the member order.
        # rank 1: an HA sentence that also says 클러스터·노드·구성 is still the HA question.
        key="edge_ha",
        rank=1,
        # "=ha", "=standby": as words -- packed, "what"/"change" hold h-a. "=edge" too: "edge-01 HA 관계 상태" names a
        # node, and one node's HA relation is not this answer (test_topology keeps that sentence off every route).
        words=[["엣지", "에지", "=edge"],
               ["=ha", "이중화", "고가용", "failover", "페일오버", "장애조치", "activestandby", "activeactive", "액티브",
                "스탠바이", "=standby"]],
        # A how-to, a concept, a cause, a history, a test procedure and a failed deployment are the documents' (or not
        # read at all); vSphere HA is vCenter's; BFD/TEP tunnels are not read (#656 N-24). Each stays where it fell.
        exclude=["방법", "절차", "어떻게", "하려면", "하는법", "howto", "문서", "kb", "매뉴얼", "왜", "원인", "이유",
                 "뭐야", "무엇", "의미", "개념", "설명", "차이", "권장", "bestpractice", "지원", "가능",
                 "변경", "바꾸", "바꿔", "설정하", "구성하", "configure", "테스트", "test", "검증", "verify",
                 "이력", "history", "언제", "로그", "=log", "=logs", "알람", "알림", "경보", "alarm", "alert",
                 "배포", "deploy", "업그레이드", "upgrade", "실패", "failed", "failure", "오류", "에러", "error", "안돼", "안되",
                 "vsphere", "esx", "호스트", "host", "vcenter", "v센터", "bfd", "터널", "tunnel", "=tep",
                 "유지보수", "maintenance"],
        path=f"{MANAGER}/edge-clusters",
        shape=passthrough_row,
        columns=["cluster", "node", "state", "maintenance"],
        subject="Edge HA 구성",
        note=("Edge HA as configured: each edge cluster's member nodes with the node's realized configuration "
              "`state` and maintenance mode, each Tier-0's HA and failover mode, and the Tier-1 gateways counted by "
              "mode. Which node is Active or Standby right now and whether a failover happened are NOT read: do not "
              "infer them. Output `headline`, then `reply` exactly as given, then the `next` lines."),
    ),
    Route(
        key="edge_clusters",
        words=[["엣지클러스터", "edgecluster", "엣지cluster", "edge클러스터", "에지클러스터"]],
        exclude=["방법", "절차", "how", "구성하", "설정하", "configure", "문서", "매뉴얼"],
        path=f"{MANAGER}/edge-clusters",
        shape=edge_cluster_row,
        columns=["name", "members", "deployment_type", "member_node_type"],
        subject="엣지 클러스터",
        note="Edge clusters from the manager API, with the number of member edge nodes.",
    ),
    Route(
        key="transport_nodes",
        words=[["트랜스포트노드", "전송노드", "transportnode", "엣지노드", "edgenode",
                "호스트노드", "hostnode", "nsx호스트", "nsx노드", "노드목록", "노드상태",
                "엣지목록", "엣지상태", "edge목록", "edges",
                # "NSX edge 상태 정보 보여줘" / "NSX Edge 상태 알려줘" -- English "edge"
                # with Korean "상태"/"정보" matched no route, and the KB fallback
                # answered a live status question with "NSX Edge bridge state is
                # down" from the manual (2026-10-14; fixed on both sides, words merged
                # at dev-a/import-1).
                "edge상태", "edge정보", "엣지정보", "edgestate", "edgeinfo",
                "edge노드", "edgestatus", "edgenodes", "에지상태", "에지노드",
                "엣지의상태", "edge의상태"]],
        exclude=["클러스터", "cluster"],
        path=f"{MANAGER}/transport-nodes",
        shape=transport_node_row,
        columns=["name", "type", "state", "ip", "maintenance"],
        subject="트랜스포트 노드",
        unit="대",
        refine=refine_nodes,
        note=("Transport nodes (ESXi hosts and edge nodes) joined with their "
              "realized state: `state` success/failed/in_progress is whether the "
              "node's NSX configuration is applied."),
    ),
    Route(
        # Decided in NsxQuery.answer, for a sentence no other route takes: match_routes passes it over.
        key="tep_ips",
        words=[["tep"]],
        path=f"{MANAGER}/transport-nodes/state",
        shape=lambda r: r,
        columns=["name", "type", "tep_ip", "switch"],
        subject="트랜스포트 노드",
        unit="대",
        refine=refine_nodes,
        note=("The tunnel endpoint (TEP) addresses of each transport node, read from its realized state. \"-\" is a node whose "
              "state carries no TEP address, not an address of 0."),
    ),
    Route(
        key="ip_pools",
        words=[["ip풀", "아이피풀", "ippool", "ippools", "ip주소풀", "주소풀"]],
        path=f"{POLICY}/infra/ip-pools",
        shape=ip_pool_row,
        columns=["name", "available", "allocated", "total", "description", "tags"],
        subject="IP 풀",
        note="IP address pools (policy). Subnets and allocations are per-pool sub-resources.",
    ),
    Route(
        key="security_policies",
        words=[["방화벽", "firewall", "dfw", "보안정책", "securitypolicy", "securitypolicies",
                "분산방화벽"]],
        exclude=["규칙", "rule", "게이트웨이", "gateway", "그룹", "group"],
        path=f"{POLICY}/infra/domains/default/security-policies",
        shape=security_policy_row,
        params=RULE_COUNT,
        columns=["name", "category", "rules", "sequence", "applied_to", "stateful"],
        subject="분산 방화벽 정책",
        refine=refine_policies,
        note=("Distributed firewall policies (sections) in the default domain, in "
              "evaluation order; `rules` is how many rules each holds."),
    ),
    Route(
        # "Application 카테고리 정책만 보여줘": a DFW category name with
        # "정책" and no "방화벽" in the sentence. Same key, same read; only the
        # spelling differs (2026-10-07, first real-NSX session).
        key="security_policies",
        words=[["카테고리", "category", "ethernet", "emergency", "infrastructure",
                "environment", "application"],
               ["정책", "policy", "policies", "섹션", "section"]],
        exclude=["규칙", "rule", "게이트웨이", "gateway", "그룹", "group"],
        path=f"{POLICY}/infra/domains/default/security-policies",
        shape=security_policy_row,
        params=RULE_COUNT,
        columns=["name", "category", "rules", "sequence", "applied_to", "stateful"],
        subject="분산 방화벽 정책",
        refine=refine_policies,
        note=("Distributed firewall policies (sections) in the default domain, in "
              "evaluation order; `rules` is how many rules each holds."),
    ),
    Route(
        key="security_rules",
        words=[["규칙", "rule", "룰"]],
        exclude=["게이트웨이", "gateway"],
        path=f"{POLICY}/infra/domains/default/security-policies/{{id}}/rules",
        shape=rule_row,
        # policy, logging and modified are only on the rows of a question over every policy (rulesweep.py).
        columns=["policy", "seq", "name", "modified", "source", "destination", "services", "action", "logging", "disabled"],
        subject="규칙",
        note=("The rules of one distributed firewall policy, in evaluation order "
              "(`seq`). Keep that order when you show them."),
    ),
    Route(
        key="gateway_policies",
        words=[["게이트웨이방화벽", "gatewayfirewall", "게이트웨이정책", "gatewaypolicy",
                "gatewaypolicies", "엣지방화벽"]],
        path=f"{POLICY}/infra/domains/default/gateway-policies",
        shape=gateway_policy_row,
        params=RULE_COUNT,
        columns=["name", "category", "rules", "sequence", "applied_to"],
        subject="게이트웨이 방화벽 정책",
        note="Gateway firewall policies in the default domain; `applied_to` names the gateway.",
    ),
    Route(
        key="groups",
        words=[["그룹", "group", "groups"]],
        exclude=["멤버", "member", "속한", "포함된", "vm목록", "transportzone", "포트그룹"],
        path=f"{POLICY}/infra/domains/default/groups",
        shape=group_row,
        columns=["name", "vms", "criteria", "type", "tags"],
        subject="그룹",
        note=("Security groups in the default domain with their membership "
              "criteria (tag conditions, static paths, IP sets); `vms` is how "
              "many virtual machines are effective members right now."),
    ),
    Route(
        key="group_members",
        words=[["그룹", "group"], ["멤버", "member", "속한", "포함된", "들어있", "vm", "가상머신"]],
        path=f"{POLICY}/infra/domains/default/groups/{{id}}/members/virtual-machines",
        shape=group_vm_row,
        columns=["name", "power_state", "host"],
        subject="VM",
        unit="대",
        note="The virtual machines that are effective members of one group right now.",
    ),
    Route(
        key="services",
        words=[["서비스정의", "서비스목록", "servicedefinition", "services목록", "서비스들",
                "service목록"]],
        path=f"{POLICY}/infra/services",
        shape=service_row,
        columns=["name", "entries", "default"],
        subject="서비스",
        refine=refine_services,
        note=("Service definitions (protocol/port sets). Built-in defaults are "
              "left out unless the question asks for them."),
    ),
    Route(
        key="alarms",
        words=[["알람", "알림", "경보", "alarm", "alarms", "이벤트", "event",
                # "지금 NSX 에 에러가 있어?" was "not a pinned question" (159, 2026-10-30): an
                # error/fault/problem asked of NSX with no other subject is its open alarms.
                "에러", "error", "오류", "장애", "이상있", "이상이", "이상없", "문제있", "문제가", "문제없",
                # "NSX 이슈 현황", "NSX 전체 이슈": the open alarms, as "NSX 문제 있어?" is (QA 2026-11-02).
                "이슈", "issue"]],
        # A knowledge question that happens to say "에러"/"오류" is not the alarm
        # list: "에러 페이지 변경 가능 여부", "인증서 체인 순서 오류로 LB 가 다운된
        # 사례 … 검증하는지", "비정상 트래픽 우회(Bypass) 기능 지원 여부" came back
        # as the CPU alarms or "'NSX-V' 이름의 알람 없음" (sweep QA, 2026-11-02).
        # "알려진 이슈" is a release note's list, not this environment's alarms.
        exclude=["지원여부", "가능여부", "가능한지", "지원하는지", "검증", "사례", "bypass", "우회", "리다이렉",
                 "redirect", "에러페이지", "errorpage", "nsxv", "nsx-v", "모의침투", "취약점", "csap", "scp",
                 "알려진이슈", "knownissue", "알려진문제",
                 # "Reflexive NAT 전환 시 서비스 이슈 검토" (고객 문의 8번) is a design question about a
                 # feature, not the alarm list (A's M2 on #174): "이슈" beside a review/impact word is not "이슈 현황".
                 "서비스이슈", "이슈검토", "이슈영향", "이슈리스크"],
        path=f"{MANAGER}/alarms",
        shape=alarm_row,
        columns=["severity", "feature", "event", "node", "last_reported", "status"],
        subject="알람",
        refine=refine_alarms,
        params={"page_size": 1000},
        note=("NSX alarms from the manager. Open and acknowledged ones unless "
              "the question asks for resolved or all."),
        sort_default="severity",
    ),
    Route(
        # Decided by alarm_definitions_asked, not the word lists.
        key="alarm_definitions",
        rank=1,
        words=[["정의", "definition"]],
        path=f"{MANAGER}/events",
        shape=alarm_definition_row,
        # The threshold and the switch are what a definition is: they stay longer than the feature at a narrow cap.
        columns=["severity", "event", "threshold", "enabled", "feature", "nodes"],
        subject="알람 정의",
        name_field="severity",
        note=("The alarm definitions of NSX (GET /api/v1/events): what it can raise an alarm for, NOT alarms that are open. "
              "`threshold` is the value set now, `enabled` whether it is watched. Paste `headline`, then `table`."),
        sort_default="severity",
    ),
    Route(
        # Issue #45: "NSX 라이선스 알려줘", "NSX 라이선스 만료일 언제야?". A licence
        # alarm stays with the alarms; vCenter's and Operations' licences are
        # their servers'.
        key="licenses",
        # A licence sentence about an edge is still a licence question: "엣지
        # 노드 라이선스 확인" went to the transport nodes (QA on #52 L3).
        rank=3,
        words=[["라이선스", "라이센스", "license", "licence", "licenses", "licences"]],
        exclude=["알람", "알림", "경보", "alarm", "alert", "vcenter", "v센터", "esx", "호스트", "host",
                 "operations", "오퍼레이션", "aria",
                 # how / why / trouble is the documents' ("NSX 라이선스 추가하는 방법")
                 "방법", "절차", "어떻게", "왜", "원인", "오류", "에러", "error", "안돼", "안되",
                 "추가하", "등록하", "적용하", "할당하", "howto"],
        path=f"{MANAGER}/licenses",
        shape=license_row,
        columns=["product", "edition", "key", "expires", "evaluation", "capacity", "vcenters"],
        subject="라이선스",
        note=("NSX licences (GET /api/v1/licenses): product, edition, key with its tail hidden "
              "(never print or guess the hidden part), expiry with days left, evaluation or not, "
              "capacity, the vCenters a VCF licence came from. Paste `headline`, then `table`."),
    ),
    Route(
        # Issue #449 (159, 2026-11-10): "NSX Manager 백업 주기/설정 여부" was answered "조회되지 않습니다".
        # How a backup is set up or run is the documents' ("NSX 백업 하려면 어떻게 해?"); this is the manager's
        # own state: on or off, the schedule, the file server, how the last backups went.
        key="nsx_backup",
        # NSX named: "VCF 백업 상태", "관리 컴포넌트 마지막 백업 시각은?" are Operations' backup records.
        words=[["nsx", "엔에스엑스"], ["백업", "backup"],
               ["주기", "스케줄", "스케쥴", "schedule", "일정", "설정", "구성", "여부", "상태", "현황", "마지막", "최근",
                "언제", "서버", "켜져", "켜졌", "꺼져", "활성", "enabled", "성공", "이력", "history", "시각", "status"]],
        exclude=["방법", "절차", "어떻게", "하려면", "하는법", "howto", "복원", "복구", "restore", "recover",
                 "실패", "오류", "에러", "error", "fail", "왜", "원인", "안돼", "안되", "문제", "문서", "kb",
                 "알람", "알림", "경보", "alarm", "alert",
                 "vcenter", "v센터", "esx", "호스트", "host", "sddc", "operations", "오퍼레이션", "aria", "avi",
                 "vsan", "snapshot", "스냅샷", "엣지", "edge"],
        path=f"{MANAGER}/cluster/backups/overview",
        shape=passthrough_row,
        columns=["항목", "값"],
        subject="백업 항목",
        note=("NSX Manager's own backup (GET /api/v1/cluster/backups/overview): automated backup on or off, the "
              "schedule (weekly days and time in the manager's clock, or an interval), the backup file server, and "
              "how the last cluster, node and inventory backups ended (times in KST). Paste `headline`, then `table`; "
              "secrets are never in it. How to set a backup up is the documents' (kb_query)."),
    ),
    Route(
        # Issue #553 (admin, #515 re-QA 5, 11-12): "NSX Manager NTP 서버 설정 보여줘" answered the manager cluster status --
        # the sentence names the manager and no route said NTP -- "NTP 서버 보여줘" had no route at all, and "NSX NTP 설정
        # 보여줘" opened an unrelated DHCP page. The manager says it per node: GET /api/v1/cluster/{node-id}/node/services/ntp
        # (servers, start on boot) and .../ntp/status (running or stopped), both read-only. How to set NTP up and why the
        # time is off are the documents' (the excluded words); vCenter's, ESXi's and an edge node's NTP are not this one.
        # rank 3: it must beat cluster_status, which takes any sentence that says "manager".
        key="nsx_ntp",
        rank=3,
        # "=ntp": as a word -- packed, "Component (p.73)" holds n-t-p; "ntpd" is the daemon's log name.
        words=[["=ntp", "엔티피", "시간서버", "타임서버", "timeserver", "시간동기", "시각동기", "timesync"]],
        exclude=["방법", "절차", "어떻게", "하려면", "하는법", "howto", "바꾸", "바꿔", "변경", "추가하", "설정하는",
                 "문서", "kb", "매뉴얼", "왜", "원인", "오류", "에러", "error", "fail", "실패", "안돼", "안되", "문제",
                 "틀어", "어긋", "알람", "알림", "경보", "경고", "alarm", "alert", "로그", "=log", "=logs",
                 "다운로드", "download", "설치", "install",
                 "vcenter", "v센터", "vcsa", "esx", "호스트", "host", "sddc", "operations", "오퍼레이션", "aria",
                 "엣지", "에지", "edge", "트랜스포트", "transport"],
        path=f"{MANAGER}/node/services/ntp",
        shape=passthrough_row,
        columns=["node", "servers", "service", "start_on_boot"],
        subject="NSX 매니저 노드",
        unit="대",
        name_field="node",
        note=("NSX Manager NTP per manager node (GET /api/v1/cluster/nodes, then /api/v1/cluster/{id}/node/services/ntp "
              "and .../ntp/status; the connected node alone via /api/v1/node/services/ntp when the list is refused): "
              "the NTP servers, whether the service starts on boot, and whether it is running. The clock offset is not "
              "in the API and is not inferred. Paste `headline`, then `table`. How to change NTP is the documents' "
              "(kb_query)."),
    ),
    Route(
        # Issue #765 N-08: "NSX Edge NTP 서버 보여줘" was no_match and "엣지 노드 NTP 서버" the transport-node table ("전체 6대
        # 중 2대가 해당합니다", no NTP in it): nsx_ntp vetoes the Edge words (the manager's NTP is not the Edges'), and nothing
        # else read an Edge's. Each Edge transport node answers GET /api/v1/transport-nodes/{id}/node/services/ntp and
        # .../ntp/status (NodeNtpServiceProperties / NodeServiceStatusProperties, specs/nsx_api.json 9.1.1.0).
        # Not decided by `words`/`exclude`: match_routes asks edge_ntp_lookup, an allow-list (see there). The first cut was
        # a deny-list and review R811 found 116 of 178 neighbour sentences answered by it -- issues, events, writes,
        # how-tos and two-subject sweep sentences the gateway hands to NSX by their other route. `words` stay for the score:
        # two groups + rank 4 beats transport_nodes / edge_status / edge_clusters on the sentences the allow-list admits.
        key="edge_ntp",
        rank=4,
        words=[["=ntp"], ["엣지", "에지", "edge"]],
        path=f"{MANAGER}/transport-nodes",
        shape=passthrough_row,
        columns=["node", "servers", "service", "start_on_boot"],
        subject="Edge 노드",
        unit="대",
        name_field="node",
        note=("NTP of each NSX Edge transport node (GET .../transport-nodes/{id}/node/services/ntp and .../status). "
              "An unread node is said with its reason; it is not a node without NTP. Clock offset is not in the API. "
              "Paste `headline`, then `table`."),
    ),
    Route(
        # Issue #765 N-24: "NSX 상태가 어때?" was the manager cluster alone, "NSX 괜찮아?"/"NSX 정상이야?"/"nsx health" a
        # document miss or no_match. One summary from what the other routes already read -- the manager cluster status,
        # the transport nodes' configuration state (hosts and Edges apart) and the open alarms -- each part with its
        # source and, when its read fails, "확인 못 함" with the reason. Taken only on nsx_health_lookup (an allow-list);
        # `words` and `rank` are for the score against cluster_status / nsx_overview on the sentences it admits.
        key="nsx_health",
        rank=10,
        words=[["nsx"]],
        path=f"{MANAGER}/cluster/status",
        shape=passthrough_row,
        columns=HEALTH_COLUMNS,
        subject="항목",
        unit="가지",
        note=("A summary of NSX health from four reads: manager cluster status, host and Edge transport nodes' "
              "configuration state (success = NSX configuration applied; not tunnels or connectivity) and open "
              "alarms. A part marked 확인 못 함 was not read: do not call it normal. Paste `headline`, then `table`."),
    ),
    Route(
        # Issue #765 N-24: "BFD 터널 상태", "TEP 터널 상태 보여줘" were a troubleshooting article (KB 379112) with nothing
        # read. One paged GET /api/v1/transport-zones/transport-node-status gives every transport node's tunnel counts
        # (TransportNodeStatus.tunnel_status) -- no per-node fan-out. Spec 9.1.1.0 shape, 실장비 미검증.
        key="nsx_tunnels",
        rank=10,
        words=[["터널", "tunnel"]],
        path=f"{MANAGER}/transport-zones/transport-node-status",
        shape=passthrough_row,
        columns=TUNNEL_COLUMNS,
        subject="트랜스포트 노드",
        unit="대",
        name_field="node",
        note=("Tunnel counts per transport node (tunnel_status of GET /api/v1/transport-zones/transport-node-status): "
              "`tunnel` is the node's tunnel roll-up, `up`/`down` the tunnel counts, `bfd` the BFD session counts. "
              "'-' means NSX gave no tunnel data for that node: unknown, not zero. Which tunnel is down is not in this "
              "read. Paste `headline`, then `table`."),
    ),
    Route(
        # Issue #1170 Q-2: "T0 업링크 상태 보여줘" was the Tier-0 list. Taken only on tier0_uplinks_asked (an allow-list).
        key="tier0_uplinks",
        rank=10,
        words=[["업링크", "uplink", "up-link"]],
        path=f"{POLICY}/infra/tier-0s",
        shape=passthrough_row,
        columns=uplinks.UPLINK_COLUMNS,
        subject="Tier-0 업링크 인터페이스",
        note=("Tier-0 uplink (EXTERNAL) interfaces: `admin` is the configured admin state, `realized` whether NSX put the "
              "interface in place. Neither is a link or a peer check: do not say the uplink carries traffic. Paste "
              "`headline`, then `table`."),
    ),
    Route(
        # Issue #1170 Q-3: "엣지 노드 패킷 드롭 있어?" was the transport node list. Taken only on edge_drops_asked.
        key="edge_drops",
        rank=10,
        words=[["드롭", "드랍", "drop", "손실", "유실", "loss"]],
        path=f"{MANAGER}/transport-nodes",
        shape=passthrough_row,
        columns=uplinks.DROP_COLUMNS,
        subject="Edge 인터페이스",
        note=("Drop counters of each Edge node interface, cumulative since the Edge or its data path last started; '-' is "
              "a counter NSX did not give, not zero. `no_match` counts packets no port of the Edge was looking for. Do "
              "not call a non-zero count a current fault. Paste `headline`, then `table`."),
    ),
    Route(
        key="cluster_status",
        words=[["매니저", "manager", "클러스터상태", "clusterstatus", "nsx상태", "nsx버전",
                "매니저상태", "컨트롤러", "controller"]],
        # "SDDC Manager 비밀번호 정책" is SDDC Manager's, not this cluster's (sweep QA).
        exclude=["엣지", "edge", "트랜스포트", "transport", "sddc"],
        path=f"{MANAGER}/cluster/status",
        shape=cluster_node_row,
        columns=["node", "role", "status"],
        subject="매니저 노드",
        unit="대",
        note=("NSX Manager cluster health: overall status and each node's "
              "status, plus the product version."),
    ),
    Route(
        # "NSX Edge 노드별 CPU 사용률과 BGP 피어 상태" -- resources of each
        # edge node (manager node status) with, when asked, its BGP peers.
        key="edge_status",
        words=[["엣지", "edge"],
               ["cpu", "메모리", "memory", "부하", "load", "리소스", "resource",
                "사용률", "사용량", "usage", "디스크", "disk", "bgp", "피어", "peer",
                "업타임", "uptime", "헬스", "health"]],
        exclude=["클러스터목록", "엣지클러스터목록"],
        path=f"{MANAGER}/transport-nodes",
        shape=passthrough_row,
        columns=["name", "cpu_dpdk", "cpu", "mem", "load", "disk", "uptime", "bgp"],
        subject="엣지 노드",
        unit="대",
        note=("Per edge node: CPU in percent (dpdk = data-path cores, cpu = the "
              "other cores), memory and disk in percent, 1-minute load average, "
              "uptime; `bgp` is established/total peers with any non-established "
              "peer named."),
    ),
    Route(
        key="bgp_neighbors",
        words=[["bgp", "피어", "peer", "이웃", "neighbor", "네이버"]],
        exclude=["엣지cpu", "cpu"],
        path=f"{POLICY}/infra/tier-0s",
        shape=passthrough_row,
        columns=["edge", "neighbor", "remote_as", "state", "source", "in_prefix",
                 "out_prefix", "since", "drops"],
        subject="BGP 피어",
        note=("BGP neighbor status per Tier-0 locale service: connection_state "
              "ESTABLISHED is up; prefix counts are received/advertised routes; "
              "`since` is how long the session has been established."),
    ),
    Route(
        # "VM 두 대가 통신이 안 되는데 분산 방화벽 규칙 때문인지 확인해줘"
        key="dfw_between",
        # No "block"/"drop" here: "Default Malicious IP Block Rules 정책의
        # 규칙 보여줘" is a policy name, and it landed on this route
        # (2026-10-07). The sentence has to say the VMs cannot talk.
        words=[["통신", "연결", "접속", "ping", "트래픽", "traffic", "막히", "막혀",
                "차단돼", "차단되", "안돼", "안되", "안 되", "불통"],
               ["방화벽", "firewall", "dfw", "규칙", "rule", "룰"]],
        exclude=["게이트웨이", "gateway", "정책의규칙", "의규칙", "정책규칙"],
        path=f"{POLICY}/infra/domains/default/security-policies",
        shape=passthrough_row,
        columns=["category", "policy", "seq", "rule", "source", "destination", "services",
                 "action", "pair"],
        subject="규칙",
        note=("Distributed firewall rules whose source or destination covers one "
              "of the two VMs (by the groups the VMs are members of, or ANY), in "
              "evaluation order. `pair` says which VM each side matched (A, B, "
              "A->B). The first matching rule decides; this is a candidate list "
              "built from group membership, not a packet trace."),
    ),
    # ---- sweep 2026-11-02 customer questions (docs/fleet-sweeps-20261102.md H..K). The
    # words are narrow on purpose: "노드", "버전", "구성" alone belong to the
    # routes above (transport nodes, cluster status, edge cluster members).
    Route(
        # H. "LB 구성 보여줘", "로드밸런서 가상 서버 목록", "LB 풀이랑 모니터 설정 추출":
        # the 3.1.2 customer asked for the Manager API's virtual servers, pools,
        # profiles and monitors; the Policy API serves the same objects.
        key="lb_config",
        words=[["lb구성", "lb설정", "lb정보", "lb목록", "lb서비스", "lb풀", "lbpool", "lb모니터", "lb프로파일",
                "lbvirtual", "lb가상", "로드밸런서", "로드밸런싱", "loadbalancer", "loadbalancing",
                "가상서버", "virtualserver", "virtualservers", "풀멤버", "poolmember", "풀목록", "lb의",
                "lb상태", "lb현황", "lb추출",
                # "LB API 설정 정보 추출" (the customer table's title line) matched nothing (sweep QA).
                "lbapi", "api설정", "설정정보추출", "lb설정정보", "lb정보추출",
                # "LB 세션테이블 보여줘", "ip가 10.1.0.11인 LB 서버 세션테이블 보여줘" (the LB session table,
                # _lb_sessions). Only with LB: a bare "세션테이블" is IPsec's, BFD's, NAT's or SSH's too (QA #883 P2).
                "lb세션", "lbsession", "lb서버세션"]],
        # Avi is another product (topics.py); a symptom, a how-to and the
        # customer-side terms are not this table.
        exclude=["avi", "=alb", "방법", "절차", "how", "하려면", "설정하", "구성하", "configure", "문서", "매뉴얼",
                 "안빠", "빠져", "장애", "오류", "에러", "error", "실패", "fail", "왜", "원인",
                 "scp", "ingress", "bypass", "리다이렉", "redirect", "인증서", "certificate",
                 # "LB 세션 유지(persistence) 설정" is the persistence profile, "LB 세션테이블 보는 법" a how-to (QA #883 P2).
                 "세션유지", "persistence", "보는법", "는법",
                 # "어떻게 보나요" asks how; "상태 어떻게 보여?" asks the state (QA #883 r2), so not "어떻게보".
                 "어떻게보나", "어떻게봐야"],
        path=f"{POLICY}/infra/lb-virtual-servers",
        shape=passthrough_row,
        # The last four are the member table ("멤버" asked: one row a pool member, _lb_members); the virtual-server
        # rows have none of them, so they never show there.
        columns=["name", "vip", "enabled(설정)", "status", "virtual_server", "pool", "monitor", "profile", "lb_service",
                 "member", "member_admin(설정)", "member_state", "used_by",
                 # The session table (_lb_sessions): one row a pool member, from /infra/lb-services/{id}/statistics.
                 "member_name", "sessions(현재)", "max_sessions", "total_sessions", "session_rate"],
        subject="LB 가상 서버",
        # Short: every page carries it, and at 795 characters it left room for three rows of a 166-row table (158, 12-28).
        note=("NSX load balancer virtual servers (Policy API; the same objects as the 3.1.2 Manager API's "
              "/api/v1/loadbalancer). `enabled(설정)` is the admin flag, not the runtime state; `status` is the runtime UP/DOWN, read "
              "only when asked; `monitor` is the pool's. Paste `headline`, then `table`."),
    ),
    Route(
        # I. "admin 계정 비밀번호 정책", "NSX 비밀번호 복잡성 정책", "audit 계정 비밀번호
        # 만료 주기": the node users' expiry settings and the node's auth policy.
        # Changing them is a how-to (the documents); the values are read here.
        key="node_password_policy",
        # Three groups: a password word, a policy word, and an NSX subject (nsx /
        # the node accounts / node / manager). Without the third, "비밀번호 만료 임박
        # 계정", "SDDC Manager 비밀번호 정책" and "관리 계정 비밀번호 정책" -- VCF
        # Operations' password management -- landed here (sweep QA, 2026-11-02).
        words=[["비밀번호", "패스워드", "password", "passwd", "암호정책", "암호복잡", "암호만료", "암호변경"],
               ["정책", "policy", "복잡", "complexity", "만료", "expir", "주기", "잠금", "lockout", "잠김",
                "길이", "length", "규칙", "rule", "설정", "setting", "요구", "requirement", "기준"],
               ["nsx", "admin", "audit", "root", "노드", "매니저", "manager", "node", "로컬계정", "localuser"]],
        exclude=["방법", "절차", "how", "하려면", "바꾸", "바꿔", "변경해", "재설정", "reset", "초기화", "풀어",
                 "해제", "잠겼", "잠겨", "알람", "알림", "경보", "alarm", "alert", "암호화", "encrypt",
                 "vcenter", "v센터", "esx", "호스트", "=host", "sso", "operations", "오퍼레이션", "aria", "vcf",
                 "sddc", "만료임박", "임박", "fleet", "플릿", "관리계정", "서비스계정"],
        path=f"{MANAGER}/node/users",
        shape=node_user_row,
        columns=["name", "type", "change_days", "warning_days", "status", "last_change", "expires"],
        subject="노드 사용자",
        unit="명",
        # The users named in the sentence are picked by the reader, so the
        # headline can say which account the policy line is for.
        rank=0,
        note=("Local users of the NSX Manager node the API is connected to (GET /api/v1/node/users): "
              "password change frequency in days (0 = no change required), warning days, status "
              "(ACTIVE / PASSWORD_EXPIRED / NOT_ACTIVATED), days since the last change, expiry date. "
              "`headline` carries the node's auth policy (GET /api/v1/node/aaa/auth-policy): API/CLI "
              "lockout, minimum length, complexity. No password value is ever read. How to change "
              "these is a document question. Paste `headline`, then `table`."),
    ),
    Route(
        # J. "NSX on DVPG 활성화 돼 있어?", "호스트 스위치 모드 보여줘", "security only
        # 모드 상태": the host switches of the transport node profiles and host
        # transport nodes, with the one spec field that marks NSX on DVPG.
        key="host_switch_mode",
        words=[["dvpg", "securityonly", "보안전용", "보안모드", "호스트스위치", "hostswitch", "스위치모드",
                "switchmode", "ens모드", "ensmode", "ensinterrupt", "vds모드", "vdsmode", "nvds모드"]],
        exclude=["방법", "절차", "how", "하려면", "적용하", "설정하", "구성하", "configure", "전환", "마이그레이션",
                 "migrat", "문서", "매뉴얼", "정책안", "검토안", "가이드", "장애", "오류", "에러", "error", "왜", "원인",
                 "분산스위치목록", "포트그룹", "portgroup목록"],
        path=f"{MANAGER}/transport-node-profiles",
        shape=passthrough_row,
        columns=["name", "kind", "switch", "type", "mode", "transport_zones", "verdict"],
        subject="호스트 스위치",
        refine=refine_host_switches,
        rank=1,
        note=("Host switches of every transport node profile (GET /api/v1/transport-node-profiles) and "
              "host transport node (GET /api/v1/transport-nodes, HostNode): switch name, type "
              "(VDS/NVDS), mode (STANDARD/ENS/ENS_INTERRUPT; empty = the GlobalConfig default, not "
              "read here), number of transport zones, and the verdict. NSX on DVPG (security-only) is "
              "said only when the spec's marker `portgroup_transport_zone_id` is set on the switch; a "
              "VDS with no transport zone and no marker is '판정 불가' with the values read. How to "
              "enable it is a document question. Paste `headline`, then `table`."),
    ),
    Route(
        # K. "NSX 노드 OS 버전", "NSX 매니저 커널 버전", "업그레이드 전 현재 NSX 버전이랑
        # OS 확인": the appliance nodes' product and kernel versions. "NSX 버전
        # 알려줘" alone stays the cluster-status headline (demo A4).
        key="node_os",
        words=[["os버전", "os정보", "os확인", "os는", "os도", "os랑", "os와", "os알려", "os보여", "osversion",
                "커널", "kernel", "운영체제", "ubuntu", "우분투", "기반os", "기반운영"]],
        exclude=["방법", "절차", "how", "하려면", "문서", "매뉴얼", "릴리스노트", "릴리즈노트", "releasenote",
                 "esxi", "esx0", "esx1", "호스트os", "hostos", "vcenter", "v센터", "vcsa", "photon", "포톤",
                 "게스트", "guest", "=vm", "가상머신", "장애", "오류", "에러", "error", "왜", "원인",
                 "취약", "vulnerab", "cve", "패치방법",
                 # "vmkernel.log 경로" is the log-location note, not the kernel version.
                 "vmkernel", "로그", "=log", "경로"],
        path=f"{MANAGER}/node",
        shape=passthrough_row,
        columns=["node", "node_type", "product_version", "kernel_version", "node_version"],
        subject="NSX 노드",
        unit="대",
        name_field="node",
        rank=2,
        note=("NSX appliance nodes (GET /api/v1/cluster/nodes, then /api/v1/cluster/{id}/node; the "
              "connected node alone via /api/v1/node when the cluster list is refused): product "
              "version, kernel version, node type. The Ubuntu release is not in the API and is not "
              "inferred from the kernel version. The OS of a target release (4.2.2, 4.2.3) is in its "
              "release notes: answer it only from a loaded document, never from memory. Paste "
              "`headline`, then `table`."),
    ),
    Route(
        # "NSX edge 클러스터 현황 정보 보여줘" got the one-line edge cluster table
        # (159, 2026-11-02); the admin wanted the fabric at a glance: edge
        # clusters and nodes, Tier-0/Tier-1 with their HA mode, ten segments,
        # an alarm count -- one call, under the cap. Two groups, so it beats
        # edge_clusters / transport_nodes on a sentence that says 현황/요약.
        key="nsx_overview",
        words=[["nsx", "엣지클러스터", "edge클러스터", "edgecluster", "에지클러스터"],
               ["현황", "요약", "overview", "summary", "구성정보", "전체구성", "전체현황", "한눈에", "=전체"]],
        # The other routes' own sentences keep their route: "NSX edge 상태 정보
        # 보여줘" is the transport nodes, "전체 알람" the alarms, "전체 네트워크
        # 토폴로지" the chart, "NSX 매니저 클러스터 상태" the manager cluster.
        exclude=["알람", "알림", "경보", "alarm", "이벤트", "event", "세그먼트", "segment", "토폴로지", "topology",
                 "구성도", "그려", "diagram", "목록", "list", "라이선스", "license", "방화벽", "firewall", "dfw",
                 "규칙", "rule", "그룹", "group", "tier", "=t0", "=t1", "티어", "게이트웨이", "gateway",
                 "매니저", "manager", "클러스터상태", "컨트롤러", "bgp", "피어", "peer", "cpu", "메모리", "memory",
                 "edge상태", "엣지상태", "에지상태", "노드상태", "edge정보", "엣지정보", "edge노드", "엣지노드",
                 "전송노드", "트랜스포트", "transport", "멤버", "member", "ip풀", "ippool", "서비스", "service",
                 "방법", "절차", "how", "하려면", "문서", "매뉴얼", "로그", "=log", "vcenter", "vsphere", "vcf", "인프라",
                 "플릿", "fleet", "인벤토리", "inventory", "비밀번호", "password", "os", "커널", "kernel", "=lb",
                 "로드밸런서", "버전", "version",
                 # QA on the first cut (2026-11-02): "NSX 호스트 현황"/"NSX 노드 현황" are the transport
                 # nodes, "NSX 상태정보" the manager cluster, "NSX 전체 VM/트래픽/스냅샷" are not NSX's
                 # overview at all, "NSX 이슈 현황" is the alarms.
                 "호스트", "host", "노드", "node", "=vm", "vm현황", "전체vm", "가상머신", "트래픽", "traffic",
                 "스냅샷", "snapshot", "상태정보", "nsx상태", "이슈", "issue", "장애", "문제", "오류", "에러", "error"],
        path="NSX_OVERVIEW",                   # special-cased in query.py
        shape=passthrough_row,
        columns=["name"],
        subject="NSX 현황",
        note=("NSX at a glance: edge clusters, edge nodes with state, Tier-0/Tier-1 with HA mode, "
              "the first segments and an alarm count, as markdown tables in `reply`."),
    ),
]

# Words that mean "the whole list" and must not be taken as a name.
_LIST_WORDS = ("목록", "리스트", "전부", "전체", "모든", "list", "all ")


def squash(text: str) -> str:
    """Lower-case with spaces and punctuation removed, for word matching."""
    return re.sub(r"[^a-z0-9가-힣]+", "", (text or "").lower())


def _present(word: str, request: str, packed: str) -> bool:
    if word.startswith("="):
        # A hyphen on either side makes the word part of a name ("edge-t1").
        return re.search(rf"(?<![a-z0-9-]){re.escape(word[1:])}(?![a-z0-9-])",
                         request.lower()) is not None
    return word in packed


_LICENSE_WORD = re.compile(r"라이[선센]스|(?<![A-Za-z0-9_-])licen[sc]es?(?![A-Za-z0-9_-])", re.I)
# "NSX 평가판 언제 끝나?" names no licence word (QA on #52 M5).
_LICENSE_EVAL_END = re.compile(r"(?:평가판|평가\s*모드|evaluation).*(?:만료|언제|끝|남은|기간)|"
                               r"(?:만료|언제|끝|남은).*(?:평가판|evaluation)", re.I)
# "상태 어떻게 돼?" asks what it is, not how to do something (QA on #52 M5).
_LICENSE_STATUS_HOW = re.compile(r"어떻게\s*(?:돼|되어|되나|된|되는지|되고|되니)")
_LICENSE_ALERT = re.compile(r"알람|알림|경보|경고|alarm|alert", re.I)
# how / why / trouble is the documents' ("NSX 라이선스 추가하는 방법").
_LICENSE_DOCS = re.compile(r"방법|절차|어떻게|왜|원인|오류|에러|error|안\s*돼|안\s*되|추가하|등록하|적용하|"
                           r"할당하|how\s*to", re.I)
_LICENSE_VC = re.compile(r"vcenter|v센터|(?<![a-z])esx|호스트|host|vsphere|vsan|(?<![a-z])vcs?\d*(?![a-z])", re.I)
# "VCF 라이선스" is VCF Operations' licence management (QA on #52 H1).
_LICENSE_OPS = re.compile(r"operations|오퍼레이션|aria|(?<![a-z])ops(?![a-z])|(?<![a-z])vcf(?![a-z])", re.I)
# Products with no licence here and no server of their own in this agent:
# they keep their old answer (documents, or no_match) -- "Avi 라이선스" was an
# NSX table of two licences (QA on #52 H1).
_LICENSE_NOT_OURS = re.compile(r"(?<![a-z])avi(?![a-z])|hcx|tanzu|(?<![a-z])vks(?![a-z])|vgpu|nvidia|엔비디아|"
                               r"(?<![a-z])[dc]ls(?![a-z])", re.I)
# "NSX 라이선스 삭제해줘", "NSX 라이선스 키 변경해줘": answered with the table and
# a read-only notice first (QA on #52 M1; vCenter's #51 M1 the same way).
LICENSE_CHANGE = re.compile(
    r"(?:할당|해제|변경|교체|삭제|제거|추가|등록|적용|입력|연장)\s*(?:을\s*|좀\s*)?"
    r"(?:해\s*(?:줘|주세요|줄래|봐|주라)|하자|해\s*[.?!]*$|실행)"
    r"|(?:바꿔|지워|넣어)\s*(?:줘|주세요|줄래|봐)"
    r"|(?:assign|unassign|remove|delete|change|replace|add|apply)\s+(?:a\s+|the\s+|this\s+)?(?:licen[sc]e|key)", re.I)


def licence_question(request: str) -> str:
    """Whose licence the sentence asks about: "nsx", "vcenter_query",
    "ops_query", or "" when it is no licence listing (an alarm, a how-to).

    Issue #45. vCenter's and Operations' licences went to no_match "Do not call
    another tool" (QA on #52 M2); they are handed over instead."""
    t = request or ""
    if not (_LICENSE_WORD.search(t) or _LICENSE_EVAL_END.search(t)):
        return ""
    if _LICENSE_ALERT.search(t) or _LICENSE_DOCS.search(_LICENSE_STATUS_HOW.sub(" ", t)):
        return ""
    if _LICENSE_NOT_OURS.search(t) and "nsx" not in t.lower():
        return ""
    if "nsx" in t.lower():
        return "nsx"
    if _LICENSE_VC.search(t):
        return "vcenter_query"
    if _LICENSE_OPS.search(t):
        return "ops_query"
    return "nsx"


# An object name (hyphen, underscore, dot or digit inside an ASCII word), Tier words aside.
_NAME_LIKE = re.compile(r"(?<![\w.\-])[A-Za-z][\w.\-]*[\d\-_.][\w.\-]*\w(?![\w.\-])")
_TIER_WORD = re.compile(r"tier-?[01]s?|t[01]", re.I)


_NET_TOPOLOGY = re.compile(r"(?:네트워크|network)\s*(?:전체\s*)?(?:토폴로지|구성도|topology|diagram)", re.I)
_FLEET_SCOPE = re.compile(r"(?<![a-z])vcf(?![a-z])|인프라|플릿|(?<![a-z])fleet(?![a-z])|인벤토리|inventory|전체", re.I)


# "sc-fill01 VM 과 sc-mig01 VM 통신에 문제가 있는지 확인해봐" (159, 11-10, #417): two VMs and a word for talking, and no word
# for the firewall. dfw_between wants both word groups, so the sentence fell to the alarm list ("문제" -> "'sc-fill01'
# 이름의 알람 없음") and the operator was asked which policy to read. Two VM names and "VM" and a traffic word say it as
# plainly as "방화벽" does; the VMs are looked up when the route runs, and a name NSX does not know is said so there.
# "연결된 VM" ("<세그먼트> 와 연결된 VM", #288) is a list of VMs, not two VMs that cannot talk; an alarm, a log, the
# gateway, a segment or a routing word is that question's own.
_VM_WORD = re.compile(r"(?<![A-Za-z])vms?(?![A-Za-z])|가상\s*머신", re.I)
_TALK_WORD = re.compile(r"통신|불통|(?<![A-Za-z])ping(?![A-Za-z])|핑|접속|트래픽|(?<![A-Za-z])traffic(?![A-Za-z])|막히|막혀|차단|통하"
                        r"|연결(?!\s*(?:된|되어|돼|하는))", re.I)
_TWO_VMS_NOT = re.compile(r"알람|알림|경보|alarm|alert|로그|(?<![A-Za-z])logs?(?![A-Za-z])|게이트웨이|gateway|세그먼트|segment"
                          r"|라우팅|routing|(?<![A-Za-z])bgp(?![A-Za-z])|tier|(?<![\w-])t[01](?![\w-])|토폴로지|구성도"
                          r"|방법|절차|문서|kb|지원|성능|느려|cpu|메모리", re.I)


# Without the word "VM" (admin's note on #424: "sc-fill01 과 sc-mig01 ping 이 안 돼" read as a document question): two
# names are two VMs only when nothing says otherwise, because routing does not look at the inventory and "esx08 과
# esx09 연결이 안 돼" is two hosts (A's review of #398). So the talk word is a narrower set (no bare "연결", "트래픽",
# "차단", "통하"), the sentence has no word for the infrastructure, and no name is shaped like a host, a cluster, a
# manager, a switch or a segment (esx, vmk, vmnic, vc, nsx, edge, cl01, ds01, seg-web ...) or has a dot (an FQDN).
_TALK_STRICT = re.compile(r"통신|불통|(?<![A-Za-z])ping(?![A-Za-z])|핑|접속|막히|막혀", re.I)
_INFRA_WORD = re.compile(r"호스트|(?<![A-Za-z])hosts?(?![A-Za-z])|esxi?|vcenter|(?<![A-Za-z])vc(?![A-Za-z])|nsx|엣지|edge|매니저"
                         r"|manager|클러스터|cluster|vmk|vmnic|스위치|switch|서버|server|dns|ntp|vsan|데이터스토어|datastore"
                         r"|포트|(?<![A-Za-z])ip(?![A-Za-z])|아이피|물리|nic\b", re.I)
# The pair branch's narrower host test (R685-1): an ESXi or Edge name, by its head ("esx01", "esxi-02", "edge-01") or
# its tail ("ks-nsx9-edge-01", "site-a-esx03").
# Head "host"·"esxhost" and a letter after the number ("host-07", "nsx-edge-01a", "ks-esx9-01", "ks-esxi01-mgmt") were
# missed and R681-1 came back; a bare separator after the head took VMs ("edge-proxy01", "esx-agent.corp.local") (#685 R685r2).
# An infrastructure word between the head and the number is still a host or an Edge: "esxi-host-01", "esx-mgmt-01",
# "edge-node-01" read as two VMs once the bare separator was dropped (#687 review R687-1). The same three words for both heads
# and the tail: "esx-node-01", "edge-host-01", "ks-esx-mgmt-01" were two VMs while one head took a word the other did not
# (#656 N-22, R687r2-1). A word the shape cannot tell from a VM's ("esxi-gpu-01" against "edge-vm-01") is left to the
# sentence: see _PAIR_OWNER.
_PAIR_HOST = re.compile(r"^(?:esxi?|edge)$|^(?:(?:esxi?|edge)(?:[-_]?(?:host|mgmt|node))?|host)[-_]?\d+[a-z]?(?=[-_.]|$)"
                        r"|[-_](?:esxi?|edge)(?:[-_]?(?:host|mgmt|node))?[-_]?\d+[a-z]?(?=[-_.]|$)", re.I)
# "A 과 B 의 VM 끼리": the VMs OF the two names, so the names hold VMs -- hosts, Edges, clusters -- whatever they are called
# ("esxi-gpu-01 과 esxi-gpu-02 의 VM 끼리 안 돼", "esx-wld-01 …", R687r2-1). Two VMs are said "A 과 B VM 끼리" or "A 과 B 끼리".
# Matched right after a name; "esx02의" is one name to _NAME_LIKE (Hangul is a word letter), hence the look-behind.
_PAIR_OWNER = re.compile(r"(?:(?<=의)|\s*의)\s*(?:vms?|가상\s*머신)\s*(?:들\s*)?(?:끼리|서로|사이|간)", re.I)
_HOST_SHAPED = re.compile(r"\.|(?:^|[-_])(?:esxi?|vmk|vmnic|vc|vcenter|nsx|edge|tn|mgr|cl|cluster|host|vds|dvs|vsan|ds|datastore|sw|switch"
                          r"|seg|segment)"
                          r"\d*(?:[-_]|$)|esx", re.I)


# "게이트웨이(G/W)로는 통신이 되는데 A 와 B VM 끼리 통신이 안되고 있어" (#383, 159 11-11): the gateway is named as the thing that
# works -- a clue to where the fault is not, not the subject of the question. The word kept the sentence out of the two-VM
# check (_TWO_VMS_NOT) and sent it to the gateway list, three Tier-0/1 rows that answer nothing. Only a gateway said to be
# fine is dropped: the connector may not hold 안/못 ("게이트웨이로는 통신이 안 되는데" is a gateway that fails) and the
# clause stops at a stop mark.
# Admin QA on #505 (F1, F2): the ending "되는|돼" also took "되는지", "돼요?", "연결되는", "적용되는" and "되는 게 없어", so
# a gateway asked about or blamed was quoted back as one said to work, and "게이트웨이 방화벽 정책이 적용되는데 …" lost the
# gateway policies main showed. A question mark later in the clause, not only right after the word, makes it a question.
# The common ways an operator says the same scene are taken too: the gateway named as T1/Tier-1 or with its IP in brackets
# ("기본 게이트웨이(10.10.0.1)까지는 핑 되는데"), "문제가 없", "됨", "ok", "나가", "살아", "응답".
_GATEWAY_WORD = (r"(?P<gw>(?:(?:tier-?[01]|t[01])\s*)?(?:게이트웨이|gateway|(?<![\w/-])g\s*/\s*w(?![\w/-])|(?<![\w/-])gw(?![\w/-]))"
                 r"(?:\s*\(\s*(?:g\s*/\s*w|게이트웨이|gateway|[\d./]+)\s*\))?"
                 r"|(?:tier-?1|t1)(?=\s*(?:까지|로는|으로는|쪽)))")
# Second admin QA on #505 (505-1): a gateway that fails was still quoted back as one said to work -- the word for "fine" was
# checked only for a 안/못/않 before it, and "되고/됨/돼" took any verb. "게이트웨이가 응답이 없는데", "정상이 아닌데",
# "정상 아님", "문제가 없는지", "나가지 않아서", "통하지 않고", "살아있지 않은", "통신하는 게 안 되고", "응답이 느린데",
# "나가는 트래픽이 막혀서" and "재부팅되고/교체되고/업그레이드되고 나서" (the gateway just changed: the likeliest cause) all
# read as the clue, the answer opened with "게이트웨이는 정상이라고 하신 부분은 단서로 보고" and left the gateway out of
# the table. So each "fine" word is checked for what follows it too, and a bare "되는데/되고/됨/돼" counts only after a
# word for traffic (통신, 핑, ping, 접속) or right after the gateway and its particle ("게이트웨이까지 되는데").
_BE_FINE = r"(?:되는(?!\s*(?:지|가|게\s*없))|된다|됨|돼|되고|되지만|됩니다)"
_TALK_THEN_FINE = (r"(?:통신|(?<![a-z])ping(?![a-z])|핑|접속)\s*(?:이|은|는|도|까지는?)?\s*(?:잘\s*)?" + _BE_FINE)
_NOT_AFTER = r"\s*(?:이|가|은|는|도|적이)?\s*(?:없|아니|아님|아닌|아냐|않|안\s*(?:되|돼|됨|가|나|하|해|함|오|와|옴)|못|느리|느린|느려|늦|끊|불가|실패|막)"
_FINE_END = (r"(?:" + _TALK_THEN_FINE
             + r"|통하(?!\s*지)|통신\s*하는(?!\s*(?:게|것이|건|지))"
             + r"|정상(?!\s*(?:여부|인지|한지|인가|이야|이니|확인))(?!" + _NOT_AFTER + r")"
             + r"|문제\s*(?:가|는)?\s*없(?!\s*(?:는지|나|니|을까|는가|을지))"
             + r"|(?<![a-z])ok(?![a-z])|나가(?!\s*(?:지|질|진)|\s*는\s*(?:트래픽|패킷|게|건))"
             + r"|나가는\s*(?:게|건|것은?)\s*(?:잘\s*)?" + _BE_FINE
             + r"|살아(?!\s*있\s*(?:지|나|는지))|응답(?!" + _NOT_AFTER + r"))")
_GATEWAY_FINE = re.compile(_GATEWAY_WORD + r"(?:\s*(?:로는|으로는|까지는|까진|에는|는|은|도|까지|로|으로|쪽은|쪽으로는))?\s*(?:잘\s*)?"
                           + _BE_FINE + r"(?![^.,;!\n]{0,12}\?)"
                           + r"|" + _GATEWAY_WORD.replace("?P<gw>", "?P<gw2>") + r"(?:(?!안|못|않)[^.?!,;\n]){0,14}?" + _FINE_END
                           + r"(?![^.,;!\n]{0,12}\?)", re.I)


def _without_gateway(request: str) -> str:
    """The sentence with the word of a gateway that works taken out; the rest of the clause stays (it still says who talks)."""
    def cut(m):
        gw = "gw" if m.group("gw") is not None else "gw2"
        return m.group(0)[:m.start(gw) - m.start()] + " " + m.group(0)[m.end(gw) - m.start():]
    return _GATEWAY_FINE.sub(cut, request or "")


# "간" only after what is a pair: "VM간", "VM들간", "가상머신간", "상호간", "서로간", "두 대 간", "서버들간" (R685-2). A list of the
# letters that end a time word before it (시간·기간·하루간·그간·주말간 …, R681-2 → R685r2-2 → R687-2) came back every round --
# 닷새간·엿새간·몇 해간, "며칠 간"·"한 달 간" written apart, 휴가간·점검간 -- so the words allowed before it are listed instead
# (#656 N-22, R687r2-2). "밤사이" (a time) is still read as "사이".
_PAIR_FAIL_TAIL = r"\s*(?:만|도|에서?|에는)?\s*(?:는|은)?\s*(?:안\s*(?:돼|되|됨|됩)|않|못|불가)"
_PAIR_FAILS = re.compile(r"(?:끼리|서로|사이|(?:(?<![a-z])vms?|머신|들|상호|서로|대|둘|서버|인스턴스|노드|호스트|쪽)\s*간)"
                         + _PAIR_FAIL_TAIL, re.I)
# "db-01간" is one name to _NAME_LIKE (Hangul is a word letter), hence the look-behind, as in _PAIR_OWNER.
_PAIR_FAILS_AFTER_NAME = re.compile(r"(?:(?<=간)|[\s,·]*간)" + _PAIR_FAIL_TAIL, re.I)


def gateway_fine(request: str) -> bool:
    """The sentence says the gateway works ("게이트웨이로는 통신이 되는데")."""
    return bool(_GATEWAY_FINE.search(_drop_gateway_names(request)))


# A gateway word anywhere. Its name in front ("t1-prod 게이트웨이") is not cut: cutting names by their shape lost the second VM
# twice ("web-01, db-01 게이트웨이까지는 …", R749-1; "apigw-01 게이트웨이까지는 …", R749-1r) -- "t1" inside a name is no routing
# word for _TWO_VMS_NOT (#656 N-03), and whether a name is a VM is the inventory's (_vms_named).
_GW_ANY = re.compile(_GATEWAY_WORD.replace("?P<gw>", "?:"), re.I)
# A gateway asked about for its firewall or its policies is that question's own (gateway_policies), blamed or not.
# English words as words: "sc-nat01", "vpn-web01", "bgp-test01" are VM names (review R749-4, as nat_asked does).
_GW_OWN_TOPIC = re.compile(r"방화벽|정책|규칙|룰|라우팅|(?<![\w-])(?:firewall|policy|policies|rules?|nat|bgp|routing|vpn)(?![\w-])", re.I)
# The two VMs said to fail with each other, the pair word and the failure anywhere after it in the clause:
# "A 와 B VM 끼리 통신이 안돼", "서로도 안 돼", "A ↔ B 핑 안 됨" (#656 N-04).
_PAIR_WORD = r"(?:끼리|서로|사이|↔|<->|(?<![시기공구중순야주연년월일초분민인루틀흘칠달름그마말휴절])간)"
# "A 와 B 사이 방화벽 규칙 보여줘": the pair word, then the word for the firewall or its rules, in the clause.
_PAIR_RULES = re.compile(_PAIR_WORD + r"[^.?!;\n]{0,24}?(?:방화벽|(?<![A-Za-z])firewall|(?<![A-Za-z])dfw(?![A-Za-z])|규칙|룰"
                         r"|(?<![A-Za-z])rules?(?![A-Za-z]))", re.I)
_PAIR_THEN_FAILS = re.compile(_PAIR_WORD + r"[^.?!;\n]{0,24}?(?:안\s*(?:돼|되|됨|됩|가)|않|못|불가|막히|막혀|끊)")


def _drop_gateway_names(request: str) -> str:
    """Nothing is cut by its shape any more (review R749-1r: "apigw-01", "pgw-db01" are VMs that sit right before the
    gateway word too). "t1" in a gateway's own name ("t1-prod 게이트웨이") is no routing word -- _TWO_VMS_NOT reads t0/t1
    alone -- and whether a name is a VM is the inventory's (_vms_named)."""
    return request or ""


def gateway_blamed(request: str) -> bool:
    """A gateway named and not said to work -- failing, slow, just changed, or asked about -- in a sentence about two VMs
    that fail with each other (#656 N-03·N-04, admin decision 11-19: the two VMs are checked, and the gateway's state is
    a line above them). A gateway's own topic (its firewall, NAT, BGP) stays that question's."""
    text = request or ""
    return (bool(_GW_ANY.search(text)) and not gateway_fine(text) and not _GW_OWN_TOPIC.search(text)
            and bool(_PAIR_THEN_FAILS.search(_without_gateway_pairs(text))))


# The gateways' own pair: "게이트웨이끼리", "게이트웨이 간", "게이트웨이 사이 링크", "게이트웨이 서로" talk of the link between them
# (T0-T1), not of two VMs. Cut with the gateway word, the pair word was left over and read as the VMs' (review R749-2).
_GW_PAIR = re.compile(r"\u00a4\s*(?:들\s*)?(?:끼리|서로|사이|간)")


def _without_gateway_pairs(request: str) -> str:
    marked = _GW_ANY.sub("\u00a4", _drop_gateway_names(request))
    return _GW_PAIR.sub(" ", marked).replace("\u00a4", " ")


def _cut_gateway(request: str, blamed: bool) -> str:
    """The sentence the two-VM check reads: a gateway said to work cut as a clue (with its name), one blamed cut whole;
    any other gateway word stays and keeps the sentence the gateway's own (_TWO_VMS_NOT)."""
    if blamed:
        return _without_any_gateway(request)
    if gateway_fine(request):
        return _without_gateway(_drop_gateway_names(request))
    return request or ""


def _without_any_gateway(request: str) -> str:
    """Every gateway word and the gateway's name in front of it taken out."""
    return _GW_ANY.sub(" ", _drop_gateway_names(request))


# "brcm-mcp01 과 ks-ops 사이 막혔어?" (159, 12-24, #1196): the talk words above hold "막혀" and "막히", so "막혔어"·"막힌 거야"·"차단됐어"·
# "방화벽에 걸려?" of two names was nobody's question here, and no other tool handed it over -- Operations for Networks said that it has
# no record of the two talking, which is no answer to whether a rule stops them. An allow-list of the whole sentence
# (docs/KOREAN-PHRASING-CHECKLIST.md): a time, a record, a why, a port, an order ("막아줘") or any other word leaves it where it went.
_ASKED_IF = r"(?:어요?|나요?|는지|는가요?|지요?|죠|니|네요?|습니까|을까요?)?"
_THAT_IT_IS = r"(?:\s*(?:거|건|것)?(?:야|예요|에요|가요?|지|지요|죠|인가요?|인지|입니까)?)"
_IS_BLOCKED = re.compile(
    rf"막(?:혔{_ASKED_IF}|혀(?:요|\s*있{_ASKED_IF}|\s*있는{_THAT_IT_IS})?|힌{_THAT_IT_IS}|히(?:나요?|는지|고\s*있{_ASKED_IF}|는{_THAT_IT_IS}))"
    rf"|차단(?:됐{_ASKED_IF}|되(?:었{_ASKED_IF}|나요?|는지|고\s*있{_ASKED_IF}|어\s*있{_ASKED_IF}|는{_THAT_IT_IS})|돼(?:요|\s*있{_ASKED_IF})?|된{_THAT_IT_IS})"
    rf"|(?:방화벽|dfw)(?:\s*(?:규칙|룰|정책))?\s*(?:에|에서|으로|로)?\s*(?:안\s*)?걸(?:려(?:요|\s*있{_ASKED_IF})?|렸{_ASKED_IF}|린{_THAT_IT_IS}|리(?:나요?|는지|는{_THAT_IT_IS}))", re.I)
_BLOCKED_REST = re.compile(
    r"(?:과|와|이랑|랑|하고|에서|으로|로|의|은|는|이|가|을|를|도|사이|간|끼리|서로|둘|두|대|에|에서는|에는|vms?|가상|머신|가상머신"
    r"|통신|연결|가는|오는|게|것|길|쪽|지금|현재|혹시|좀|안|분산|방화벽|dfw|상태|상태야|상태예요|상태인가요|상태인지|확인|확인해|확인해줘|확인해주세요|확인해봐|봐|봐줘|알려|알려줘|알려주세요|줘|주세요|해줘|요){1,6}", re.I)


def _asks_if_blocked(text: str) -> bool:
    """Two names and whether something stops the traffic between them, and no other word."""
    bare = _NAME_LIKE.sub(" ", text)
    if not _IS_BLOCKED.search(bare):
        return False
    return all(_BLOCKED_REST.fullmatch(w) for w in re.findall(r"[^\s?!.,~·/↔→<>-]+", _IS_BLOCKED.sub(" ", bare, count=1)))


def two_vms_talk(request: str) -> bool:
    """Two VMs named, said to talk (or not to), without a word for the firewall: the distributed firewall rules between them."""
    blamed = gateway_blamed(request)
    # The gateway said to work is cut as a clue (#383); one blamed is cut too and said above the two VMs' check (N-04).
    text = _cut_gateway(request, blamed)
    if _TWO_VMS_NOT.search(text):
        return False
    with_word = bool(_VM_WORD.search(text) and _TALK_WORD.search(text))
    pair_only = False
    found = [m for m in _NAME_LIKE.finditer(text) if not _TIER_WORD.fullmatch(m.group(0))]
    # "간" right after a name is the pair ("VM web-01 과 db-01 간 안 돼", "VM app01, db01 간에는 안 됨"): the names are read
    # already, so no word list has to hold them (#762 review R762-2 -- the allowed words before "간" did not).
    pair_fails = bool(_PAIR_FAILS.search(text)) or any(_PAIR_FAILS_AFTER_NAME.match(text, m.end()) for m in found)
    if not with_word and (gateway_fine(request) or blamed) and _VM_WORD.search(text) and pair_fails:
        # (#656 N-02) "게이트웨이로 나가는 게 잘 되는데 web-01 과 db-01 VM 끼리 안 돼": the word for traffic was in the gateway's
        # clause, which the cut above takes out, and what is left says only that the two fail with each other. After a
        # gateway said to work, "끼리·서로·사이·간 + 안 돼" is the two VMs not talking.
        with_word = pair_only = True
    # "sc-fill01 과 sc-mig01 사이 방화벽 규칙 보여줘" (159 11-24, #765): no word for talking, but the pair word and the word for
    # the firewall say the same -- the rules between the two. Without the word "VM" the names must not look like hosts.
    rules_between = (not with_word and bool(_PAIR_RULES.search(text))
                     and (bool(_VM_WORD.search(text)) or not _INFRA_WORD.search(text)))
    if not with_word and not rules_between and not (_asks_if_blocked(text) and len(found) == 2) and not (_TALK_STRICT.search(text) and not _INFRA_WORD.search(text)
                                                    and not _VM_WORD.search(text)):
        return False
    names = {m.group(0).lower() for m in found}
    if len(names) < 2:
        return False
    if pair_only and any(_PAIR_OWNER.match(text, m.end()) for m in found):
        return False
    if pair_only and sum(1 for n in names if not _PAIR_HOST.search(n)) < 2:
        # No word for traffic, so less to go on than the path above: "esx01 과 esx02 의 VM 끼리 안 돼" is the VMs on two
        # hosts, "edge-01 과 edge-02 VM 끼리" two Edges -- not two VMs whose rules dfw_between reads (R681-1). Only an
        # ESXi or Edge name at the head or the tail counts here: _HOST_SHAPED (dots, vc-, -cl, -ds …) also took VM names
        # (web01.corp.local, app-vc01, db-cl01), and two other names beside a host are still the pair (R685-1).
        return False
    return with_word or not any(_HOST_SHAPED.search(n) for n in names)


# Admin QA of #428: "sc-fill01 과 sc-mig01 ping 이 안 돼" still went to the documents with the knowledge base loaded,
# because "안 돼" is a trouble word and the documents win a trouble sentence over a route. Two VMs that do not talk are
# asked for the rules between them, whatever the trouble word; a why or a fix ("왜", "이유", "원인", "해결", "복구") is
# still a document question.
# "원인 파악해줘" (159 11-24, #765: demo 17 "VM sc-fill01 과 sc-mig01이 통신이 안돼 원인 파악해줘" sent whole to nsx_query went to a
# vSAN page): asking for the cause of two named VMs not talking to be found is asking for what this environment says, the
# rules between them -- the firewall is the first thing to read. "원인이 뭐야"·"왜"·"이유" stay a document question.
_FIND_THE_CAUSE = r"(?:을|를)?\s*(?:파악|분석|조사|진단|찾|확인|점검)"
_TWO_VMS_WHY = re.compile(rf"왜|이유|원인(?!\s*{_FIND_THE_CAUSE})|해결|고치|고쳐|복구|조치|why|cause|fix", re.I)


def two_vms_ask_rules(request: str) -> bool:
    """Two VMs said not to talk, with no why or fix asked: the firewall rules between them answer, not a document."""
    return two_vms_talk(request) and not _TWO_VMS_WHY.search(request or "")


# The Edge HA question, by its whole form (R713-1): the HA words were a modifier in "엣지 standby 노드 CPU 사용률",
# "edge failover 후 BGP 피어 상태", "change edge ha mode", and a denylist never caught up with them. A sentence is this
# route's only when nothing is left after the edge, HA, state and asking words (names aside); everything else stays
# where it fell before the route existed.
# Each word of the sentence must be made of these pieces whole, with at most one particle at its end (R713b-4: "구성도"
# was 구성 + 도, and pieces stripped anywhere let a word's tail pass).
_EDGE_HA_PIECE = (
    r"active[/-]?standby|active[/-]?active|고가용성|고가용|장애조치|페일오버|failover|이중화|스탠바이|standby|액티브|active|"
    r"클러스터|cluster|nodes|node|노드|nsx|edge|엣지|에지|ha|"
    r"상태|현황|모드|mode|구성|status|state|요약|정보|전체|현재|지금|"
    r"보여주세요|보여줘|보여|알려줘|알려줄래|알려|주세요|줘|어때요|어때|어떤가요|어떤가|확인해줘|확인|해줘|봐줘|봐|"
    # R713b-3: the asking words operators use.
    r"조회해줘|조회|점검해줘|점검|체크해줘|체크|있어|있나요|부탁해|"
    r"보여줄래|확인해|어떤지|current|now|"
    r"show|me|check|get|display|please|what|is|the|of|"
    r"이에요|인가요|에요")
# A chain of particles at a word's end ("상태는요", "HA 도", "모드도") -- one only broke "…는요?" (R713c-1).
_EDGE_HA_PARTICLE = r"(?:에서|에)?(?:가|이|은|는|의|를|을|도|만|좀)?(?:요)?"
# A particle written apart ("NSX 에서 Edge HA 상태") is a word of its own.
_EDGE_HA_WORD = re.compile(rf"(?:{_EDGE_HA_PIECE})+{_EDGE_HA_PARTICLE}|(?:가|이|은|는|의|를|을|도|좀|요|는요|에서|에)",
                           re.IGNORECASE)
_EDGE_HA_STATE = re.compile(r"상태|현황|모드|구성|status|state|mode|어때|어떤가", re.IGNORECASE)


def edge_ha_asked(request: str) -> bool:
    """Is the sentence the Edge HA state question and nothing else (R713-1)?"""
    low = (request or "").lower()
    # Names go; a tier token ("Tier-1") stays a word, so "Tier-1 엣지 HA 상태" keeps tier1s (R713b-4).
    text = _NAME_LIKE.sub(lambda m: m.group(0) if _TIER_WORD.fullmatch(m.group(0)) else " ", low)
    text = re.sub(r"[?!.,·()]", " ", text)
    words = text.split()
    if not words or not all(_EDGE_HA_WORD.fullmatch(w) for w in words):
        return False
    if re.search(r"구성도", text):
        return False                     # a drawing asked for, not 구성 + 도 (R713b-4)
    # "what is edge ha" stays the documents': an English question word needs a state word beside it.
    if re.search(r"(?<![a-z])(?:what|is)(?![a-z])", text) and not _EDGE_HA_STATE.search(text):
        return False
    return True


# "t0-mgmt BGP 상태", "Tier-0 BGP 이웃": the Tier-0 table took them for the tier in the sentence and says nothing of BGP. An
# allow-list over the whole sentence: how to set BGP up, its AS number, a cause, a second subject keep the route they had.
_T0_BGP_NAME = re.compile(r"(?<![\w.-])(?=[\w.-]*(?<![a-z0-9])(?:t0|tier-?0)(?![0-9]))(?![\w.-]*(?:edge|(?<![a-z0-9])(?:t1|tier-?1)(?![0-9])))"
                          r"(?!(?:t0|tier-?0)s?(?![\w.-]))[a-z0-9][\w.-]*(?<![.-])", re.I | re.A)
_T0_BGP_WORD = re.compile(
    r"(?:nsx|bgp|이웃|피어|네이버|세션|상태|현황|목록|리스트|정보|연결|게이트웨이|라우터|티어-?0|tier-?0s?|t0|neighbou?rs?|peers?|peering|sessions?|status|state|gateways?"
    r"|show|list|get|me|the|of|for|and|좀|지금|현재|전체|모두|다)*(?:들)?(?:의|은|는|이|가|을|를|에|에서|과|와|랑|이랑)?"
    r"|(?:보여|알려)(?:줘|주세요|줄래)?(?:요)?|(?:확인|조회)(?:해)?(?:줘|주세요|줄래|봐)?(?:요)?|줘|주세요|어때(?:요)?|어떄|어떤가(?:요)?|있어(?:요)?|있나(?:요)?|뭐야|요", re.I)
_BGP_PEER_WORD = re.compile(r"이웃|피어|네이버|세션|상태|현황|(?<![a-z])(?:neighbou?rs?|peers?|sessions?|status|state)(?![a-z])", re.I)


_SHOW = (r"(?:\s*(?:좀\s*)?(?:(?:보여|알려)\s*(?:줘|주세요|줄래)(?:요)?|(?:확인|조회)\s*(?:해\s*(?:줘|주세요|줄래|봐))?(?:요)?|어때(?:요)?|어떄|어떤가(?:요)?"
         r"|어떻게\s*(?:돼|되나|되어\s*있어)(?:요)?|뭐야|뭐예요|있어(?:요)?))?\s*[.?!~]*\s*")
_ONE_NAME = r"(?P<name>[A-Za-z][A-Za-z0-9._-]*[A-Za-z0-9])"
_EDGE_STATE = re.compile(rf"\s*(?:nsx\s+)?{_ONE_NAME}\s*(?:엣지|에지|edge)?\s*(?:노드|node)?\s*(?:의|은|는)?\s*(?:현재\s*|지금\s*)?(?:상태|status|state){_SHOW}", re.I)
_TEP_IP = re.compile(rf"\s*(?:(?:nsx|전체|모든)\s*(?:의\s*)?)*(?:(?!(?:nsx|v?tep)(?![A-Za-z0-9._-])){_ONE_NAME}\s*(?:의\s*)?)?"
                     rf"(?:(?:엣지|에지|호스트|트랜스포트|전송)\s*)?(?:노드\s*)?(?:들)?(?:별|의)?\s*(?<![A-Za-z0-9._-])v?tep\s*(?:의\s*)?"
                     rf"(?:ip\s*주소|ip|주소|address(?:es)?)\s*(?:들)?\s*(?:목록|리스트|현황|정보|list)?\s*(?:을|를|은|는|이|가)?{_SHOW}", re.I)


def edge_state_asked(request: str) -> str:
    """The name of "edge-01 상태 보여줘", "" for any other sentence: only a name that says it is an Edge, as each costs a read."""
    m = _EDGE_STATE.fullmatch(leftout.one_blank(request)) if len(request or "") <= 200 else None
    return m["name"] if m and re.search(r"edge.*[\d_-]|[_-]edge", m["name"], re.I) else ""


def tep_ip_asked(request: str) -> bool:
    """"TEP IP", "esx10 TEP IP 알려줘", "호스트 TEP 주소 목록" -- the pool they come from and how to change them are not this."""
    return len(request or "") <= 200 and _TEP_IP.fullmatch(leftout.one_blank(request)) is not None


def tier0_bgp_asked(request: str) -> bool:
    """The BGP neighbours of the Tier-0s, or of the one the sentence names, and nothing else."""
    text = request or ""
    if len(text) > 200 or not re.search(r"(?<![a-z0-9_.-])bgp(?![a-z0-9_.-])", text, re.I) or not _BGP_PEER_WORD.search(text):
        return False
    names = list(_T0_BGP_NAME.finditer(text))
    if len(names) > 1 or not (names or re.search(r"(?<![\w.-])(?:t0|tier-?\s?0)s?(?![a-z0-9_.-])|티어\s*-?\s*0", text, re.I)):
        return False
    rest = re.sub(r"(tier|티어)\s+0", r"\1-0", _T0_BGP_NAME.sub(" ", text), flags=re.I)
    return all(_T0_BGP_WORD.fullmatch(w) for w in re.split(r"[\s,?!.~·\"'()]+", rest) if w)


def match_routes(request: str) -> List[Route]:
    """Every route the sentence selects, in table order."""
    if tier0_bgp_asked(request):
        return [r for r in ROUTES if r.key == "bgp_neighbors"]
    # "VCF 인프라 전체 네트워크 토폴로지 보여줘" (show, 2026-10-27; issue #94 item 3): "vcf"/"인프라" keep
    # the fleet picture at Operations, but with "네트워크" in the sentence the picture asked for is
    # NSX's. Those scope words are dropped before the exclude check, for the topology route only.
    if _NET_TOPOLOGY.search(request or ""):
        request = _FLEET_SCOPE.sub(" ", request or "")
    talk = two_vms_talk(request)      # on the whole sentence: the gateway's clause is part of the evidence (#656 N-02)
    if talk:
        # The gateway that works is a clue, not the subject: without it the gateway list matched first (#383). One blamed
        # with two VMs that fail with each other is the two VMs' check too, the gateway's state said above it (N-04).
        request = _cut_gateway(request, gateway_blamed(request))
    packed = squash(request)
    if not packed:
        return []
    licence = licence_question(request)
    out = []
    bare_request = _NAME_LIKE.sub(lambda m: m.group(0) if _TIER_WORD.fullmatch(m.group(0)) else " ", request or "")
    bare = squash(bare_request)
    for route in ROUTES:
        if route.key == "licenses":
            # Decided by licence_question, not the word lists.
            if licence == "nsx":
                out.append(route)
            continue
        if route.key == "edge_ha" and not edge_ha_asked(request):
            continue
        if route.key == "tep_ips":
            continue
        if route.key == "gateways_segments" and leftout.no_gateway_only(request):
            continue
        if route.key == "alarm_definitions":
            if alarm_definitions_asked(request):
                out.append(route)
            continue
        if route.key == "edge_ntp":
            # An allow-list, not words and vetoes (#765 N-08, R811): a new answer costs nothing against main only where
            # every word of the sentence is known to ask for it.
            if edge_ntp_lookup(request):
                out.append(route)
            continue
        if route.key in ("nsx_health", "nsx_tunnels"):
            # Allow-lists as edge_ntp's (#765 N-24): every word of the sentence is known to ask for this answer.
            if (nsx_health_lookup if route.key == "nsx_health" else tunnel_status_lookup)(request):
                out.append(route)
            continue
        if route.key in ("tier0_uplinks", "edge_drops"):
            # Allow-lists too (#1170). Only where the sentence says the tier / the Edge: a name alone is settled by
            # answer(), which can look whether a Tier-0 or an Edge has it.
            asked = (uplinks.tier0_uplinks_asked if route.key == "tier0_uplinks" else uplinks.edge_drops_asked)(request)
            if asked is not None and asked.kind:
                out.append(route)
            continue
        if route.key == "nsx_overview" and any(m.group(1).lower() not in _NOT_A_NAME
                                               for m in _NAME_TOKEN.finditer(request or "")):
            # "edge-cluster-01 엣지 클러스터 현황": a named object is that object's
            # own route (edge_clusters with its name filter), not the overview (QA F7).
            continue
        text, pack = (bare_request, bare) if route.exclude_outside_names else (request, packed)
        if route.key == "nsx_ntp" and ntp_compared_with_vcenter(request):
            # The vCenter named as the other side of a comparison is no veto (#656 N-10); every other excluded word still is.
            text = _NTP_VCENTER.sub(" ", request)
            pack = squash(text)
        if any(_present(w, text, pack) for w in route.exclude):
            continue
        if all(any(_present(w, request, packed) for w in group) for group in route.words):
            out.append(route)
    if talk and not any(r.key == "dfw_between" for r in out):
        out.append(next(r for r in ROUTES if r.key == "dfw_between"))
    return out


def next_route(request: str, without: str) -> Optional[Route]:
    """match_route without one route: what the sentence was before that route existed."""
    found = [r for r in match_routes(request) if r.key != without]
    return max(found, key=lambda r: len(r.words) + r.rank) if found else None


def match_route(request: str) -> Optional[Route]:
    """The first route the sentence selects, or None.

    The two-group routes (group members, rules) are listed after their
    one-group siblings but must win when both match, so the match with the
    most groups is preferred.
    """
    found = match_routes(request)
    if not found:
        return None
    return max(found, key=lambda r: len(r.words) + r.rank)


ROUTE_BY_KEY: Dict[str, Route] = {}
for _route in ROUTES:
    ROUTE_BY_KEY.setdefault(_route.key, _route)


# What the pinned table answers, for the "not a pinned question" reply.
ASKABLE = ("NSX 현황(엣지·게이트웨이·세그먼트·알람 요약)", "세그먼트", "Tier-0/Tier-1 게이트웨이", "트랜스포트 존", "엣지 클러스터와 멤버 노드",
           "트랜스포트 노드 상태", "IP 풀", "분산 방화벽 정책과 규칙", "게이트웨이 방화벽 정책",
           "보안 그룹과 멤버 VM", "서비스 정의", "알람", "NSX 매니저 클러스터 상태", "NSX 라이선스",
           "LB 가상 서버·풀·모니터", "노드 사용자 비밀번호 정책", "호스트 스위치 모드(NSX on DVPG)", "NSX 노드 OS·커널 버전", "NSX 백업 설정·마지막 백업",
           "NSX 매니저 NTP 서버·서비스 상태")


def not_pinned(request: str) -> Dict[str, Any]:
    """A Korean sentence no pinned route answers.

    The fallback search over 5,195 operations picked /node/services/policy for
    "Application 카테고리 정책만 보여줘" and the model turned that into a
    session-expired story (2026-10-07). A sentence in Korean that names none
    of the pinned subjects is better answered with the list of what can be
    asked than with whichever operation shares a word with it.
    """
    return {
        "error": "no_match",
        "detail": f"no pinned NSX question matches {request!r}",
        "suggested_reply": ("이 질문은 NSX 서버가 답하는 항목에 없습니다. 물어볼 수 "
                            "있는 것: " + ", ".join(ASKABLE) + "."),
        "next": ["세그먼트 목록 보여줘", "트랜스포트 노드 상태 보여줘", "열린 알람 보여줘"],
        "note": ("Answer with `suggested_reply`, then offer `next`. Do not call "
                 "another tool and do not answer from memory."),
    }
