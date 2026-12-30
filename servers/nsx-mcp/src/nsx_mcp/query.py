"""One read question, one call: the NSX answer path.

Order of the gates, each in its place:

1. "나머지 보여줘" -- the next page of whatever was shown last (a document
   or a list), nothing else.
2. A documentation question -- the knowledge base, when one is loaded.
3. A pinned route (routes.py) -- read, shape, narrow, page, table.
4. Everything else -- the generic search-and-invoke path of tools.py.

The result shapes are the ones the vCenter server's agent instructions
already describe: `headline`, `data._format: "markdown"`, `note`, `next`,
`more`, `used`.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx

from . import asked_short, leftout, rulesweep, ruleuse, turn_context, uplinks
from .api_client import failure_text, scrub_text
from .config import Config
from .invoker import PreparedRequest
from .kb import (DOC_NEXT_TURN_ROOM, NOT_FOUND as KB_NOT_FOUND, asks_edge_deploy_failure, asks_edge_deploy_history, fresh, NOTE_NEAR, NOTE_DOC_END,
                 names_edge_deploy_records,
                 EXTERNAL as KB_EXTERNAL, KnowledgeBase, asks_document_inventory, asks_for_more, sweep_beats_kb,
                 wants_kb)
from .routes import (ENFORCEMENT, LICENSE_CHANGE, MANAGER, UNSURE_SEGMENT, _user_tz, untagged, POLICY, ROUTE_BY_KEY, Route, Row, alarm_row, auth_policy_headline,
                     backup_headline, backup_rows,
                     edge_cluster_row, gateway_blamed, gateway_fine, ha_label, host_switch_rows, lb_pool_summary, lb_rows, licence_question, match_route, two_vms_ask_rules, two_vms_talk,
                     EDGE_NTP_MAX, edge_ntp_headline, edge_ntp_row,
                     health_alarm_row, health_cluster_row, health_headline, health_node_rows, nsx_health_lookup,
                     read_failure, fit_tunnels, tunnel_headline, tunnel_order, tunnel_row, tunnel_status_lookup, tunnel_node_lookup, TUNNEL_BAD, TUNNEL_KEEP, TUNNEL_SHORT_NOTE, TUNNEL_UP,
                     nat_asked, next_route, node_os_row, ntp_headline, ntp_left_out, ntp_other_side, ntp_row, pick_segment, refine_alarms, refine_node_users, rule_row, segment_paths, service_turned_down,
                     segment_row, squash, edge_state_asked, tep_ip_asked, tep_row, tier0_bgp_asked, tier0_row, tier1_row, _HOST_SHAPED)
from .topics import topic_result, unsupported_topic
from .shape import (is_kind_not_name, path_id, _NAME_TOKEN, _NOT_A_NAME, PageMemory, apply_sort_top, asks_for_rest, filter_by_name,
                    korean_headline, markdown_table, name_in_sentence, table_result, leaf, wire_len)
from .topology import chart_result, CIRCLED_INDEX as _CIRCLED_INDEX, _SEGMENT_KIND

log = logging.getLogger("nsx_mcp.query")

# How many pages of a collection are followed before giving up. NSX pages
# at 1,000 by default; twenty pages is 20,000 objects, far past any lab.
MAX_PAGES = 20

# "이어서 물어볼 만한 것" per route: a subject-carrying sentence each, so
# the platform's fresh session on the next turn still knows what is meant.
FOLLOW_UPS: Dict[str, List[str]] = {
    "licenses": ["열린 알람 보여줘", "NSX 매니저 클러스터 상태 보여줘"],
    "segments": ["Tier-1 게이트웨이 목록 보여줘", "트랜스포트 존 목록 보여줘"],
    "tier0s": ["Tier-1 게이트웨이 목록 보여줘", "엣지 클러스터 목록 보여줘"],
    "tier1s": ["세그먼트 목록 보여줘", "Tier-0 게이트웨이 목록 보여줘"],
    "gateways": ["세그먼트 목록 보여줘", "게이트웨이 방화벽 정책 보여줘"],
    "topology": ["게이트웨이와 세그먼트 목록 보여줘", "Tier-1 게이트웨이 목록 보여줘"],
    "transport_zones": ["세그먼트 목록 보여줘", "트랜스포트 노드 상태 보여줘"],
    "edge_clusters": ["엣지 클러스터 멤버 노드 보여줘", "엣지 노드 상태 보여줘"],
    "edge_cluster_members": ["엣지 노드 상태 보여줘", "엣지 클러스터 목록 보여줘"],
    "transport_nodes": ["열린 알람 보여줘", "엣지 클러스터 목록 보여줘"],
    "ip_pools": ["세그먼트 목록 보여줘", "트랜스포트 존 목록 보여줘"],
    "security_policies": ["보안 그룹 목록 보여줘", "게이트웨이 방화벽 정책 보여줘"],
    "security_rules": ["분산 방화벽 정책 목록 보여줘", "보안 그룹 목록 보여줘"],
    "gateway_policies": ["분산 방화벽 정책 목록 보여줘", "Tier-1 게이트웨이 목록 보여줘"],
    "groups": ["분산 방화벽 정책 목록 보여줘", "서비스 목록 보여줘"],
    "group_members": ["보안 그룹 목록 보여줘", "분산 방화벽 정책 목록 보여줘"],
    "services": ["분산 방화벽 정책 목록 보여줘", "보안 그룹 목록 보여줘"],
    "alarms": ["트랜스포트 노드 상태 보여줘", "NSX 매니저 클러스터 상태 알려줘"],
    "alarm_definitions": ["열린 알람 보여줘", "NSX 매니저 클러스터 상태 알려줘"],
    "cluster_status": ["열린 알람 보여줘", "트랜스포트 노드 상태 보여줘"],
    "edge_status": ["BGP 피어 상태 보여줘", "열린 알람 보여줘"],
    "bgp_neighbors": ["Tier-0 게이트웨이 보여줘", "엣지 노드 CPU 사용률 보여줘"],
    "tier0_uplinks": ["BGP 피어 상태 보여줘", "Tier-0 게이트웨이 보여줘"],
    "edge_drops": ["엣지 노드 CPU 사용률 보여줘", "BGP 피어 상태 보여줘"],
    "dfw_between": ["분산 방화벽 정책 목록 보여줘", "보안 그룹 목록 보여줘"],
    "lb_config": ["Tier-1 게이트웨이 목록 보여줘", "열린 알람 보여줘"],
    "node_password_policy": ["NSX 매니저 클러스터 상태 보여줘", "열린 알람 보여줘"],
    "host_switch_mode": ["트랜스포트 노드 상태 보여줘", "트랜스포트 존 목록 보여줘"],
    "node_os": ["NSX 매니저 클러스터 상태 보여줘", "NSX 라이선스 알려줘"],
    "nsx_backup": ["NSX 매니저 클러스터 상태 보여줘", "열린 알람 보여줘"],
    "nsx_ntp": ["NSX 매니저 클러스터 상태 보여줘", "열린 알람 보여줘"],
    "edge_ntp": ["엣지 노드 상태 보여줘", "NSX 매니저 NTP 서버 보여줘"],
    # The health summary's own chips are chosen by what it found (_health_chips); these are the fallback.
    "nsx_health": ["열린 알람 보여줘", "터널 상태 보여줘"],
    "nsx_tunnels": ["트랜스포트 노드 상태 보여줘", "열린 알람 보여줘"],
    "edge_ha": ["엣지 노드 상태 보여줘", "Tier-0 게이트웨이 목록 보여줘", "열린 알람 보여줘"],
}

NOTE_LIST = ("Live data from NSX Manager. Paste `headline`, then `table` "
             "exactly as given; add nothing.")



# "<name> 에 연결된/붙은 세그먼트": the name is what the segments hang off.
# "web 세그먼트에 연결된 ..." names the segment itself, so not after 세그먼트.
_ON_GATEWAY = re.compile(r"(?<!세그먼트)(?<!세그먼트 )에\s*(?:연결|붙)|connected\s+to|attached\s+to",
                         re.IGNORECASE)
# A `name` that is only the topic ("Edge HA", "HA", "NSX Edge 이중화"), packed: no object was named (R713-2).
_HA_TOPIC_NAME = re.compile(r"(?:nsx)?(?:edge|엣지|에지)?(?:ha|이중화|고가용성?|failover|페일오버|standby|스탠바이|activestandby|"
                            r"activeactive|active|액티브)?(?:상태|구성|모드|status|state|mode)?")
# A name that reads as an edge cluster's: its miss is "no such cluster", not a narrowing of something else.
_CLUSTERISH = re.compile(r"cluster|클러스터|(?:^|[-_])ec(?:$|[-_\d])", re.IGNORECASE)
_LOW_FIRST = re.compile(r"낮은\s*(?:순|것부터|거부터)|오름차순|ascending|lowest\s+first")
# Not "요약/내용": "알람 요약해줘" wants the whole list, not 8 rows (QA 2026-10-15).
# "BGP 피어 플래핑" (#1170 QA D-8): the peers said to flap and nothing else. Their table has the drop counts and how long each has been up;
# the flap words now find KB 322408, whose title took the sentence from it, so the table is kept here and the article is its chip.
# A symptom told ("BGP 세션이 계속 flap 해"), a cause or a how-to still opens the article, as "BGP flap" does: those had a page, not the table.
_BGP_PEER_FLAP = re.compile(r"^\s*(?:nsx\s*(?:의\s*)?)?bgp\s*(?:피어|네이버|이웃|세션)?\s*(?:이|가|은|는)?\s*(?:계속|자꾸|자주|또)?\s*(?:flapping|플랩|플래핑)"
                            r"\s*(?:돼요?|됨|중|되네)?\s*[?.!~？]*\s*$", re.I)
BGP_FLAP_ARTICLE = "kb-322408"
_WHY = re.compile(r"원인|이유|왜|무슨\s*문제|설명|cause|why|reason", re.IGNORECASE)


_CAUSE_ROWS = 8
# "… 알람 정보 상세 보여줘", "자세히", "설명", "권장 조치" (#656 N-23, from #222): the alarm's own description and
# recommended action are asked for, which the six-column table never carried.
_ALARM_DETAIL = re.compile(r"상세|자세|디테일|설명|description|(?<![a-z])details?(?![a-z])", re.IGNORECASE)
# "조치 방법" alone is a how-to about anything: without the documents "ESXi 호스트 접속 장애 조치 방법" lands on the alarm
# list by its "장애", and cards of unrelated alarms would answer it. An action word asks for THE alarm's recommended
# action only when the sentence (or `name`) points at an alarm.
_ALARM_ACTION = re.compile(r"권장\s*조치|조치\s*(?:방법|사항|내용)|recommended\s*actions?", re.IGNORECASE)
# Cards for this many alarms at most; more stay a table (three real alarms' texts are ~2,000 characters).
_DETAIL_ALARMS = 3
_CUT_MARK = " …(이하 생략 — 전문은 NSX Manager 의 Alarm 창)"
NOTE_ALARM_DETAIL = ("NSX's own alarm text from GET /api/v1/alarms (description, recommended_action). Output `headline`, then "
                     "`reply` exactly as given -- keep the English text as written, add no step or cause of your own -- "
                     "then the `next` lines. A line that says the API gave no text means exactly that: do not fill it in.")
NAT_NOT_IN_TABLE = "NAT 설정·규칙은 이 답에 없습니다(이 도구는 NAT 규칙을 읽지 않음) — 아래는 {subject} 목록일 뿐입니다. "
# "LB 상태", "로드밸런서 status", "LB 다운": the runtime status is wanted, not only the flag.
_LB_MEMBERS_ASKED = re.compile(r"멤버|member", re.I)
# The columns of the member table that are cut after the rows (shape.table_result keep=).
LB_MEMBER_KEEP = ("pool", "member", "member_state", "used_by")
# The rule count and where a policy applies are cut after the rows: fifteen default gateway policies left the name and the category.
POLICY_KEEP = ("name", "category", "rules", "applied_to")
# A pool with no member of its own is still a row of the member table.
_NO_MEMBER = ("그룹", "(")
NOTE_LB_MEMBERS = ("NSX load balancer pool members, one row each. `member_admin(설정)` is the setting, not the runtime state; "
                   "`member_state` is the runtime UP/DOWN, read only when asked; `used_by` is the virtual servers. "
                   "Paste `headline`, then `table`.")
# The virtual-server columns a sentence asks for by name: cut after the rows, as the member table's are. "로드밸런서 서비스
# 상태" came back with a name and a vip and no status (158, 12-28).
_LB_COLUMNS_ASKED = (("pool", re.compile(r"풀|\bpools?\b", re.I)), ("monitor", re.compile(r"모니터(?!링)|\bmonitors?\b", re.I)),
                     ("profile", re.compile(r"프로파일|프로필|\bprofiles?\b", re.I)))
# "LB 세션테이블 보여줘", "ip가 10.1.0.11인 서버 세션테이블 보여줘", "web-01 서버 세션 현황": the session table of the LB.
_LB_SESSIONS_ASKED = re.compile(r"세션\s*(?:테이블|표|현황|수|목록|개수|카운트)|sessions?\s*(?:table|count|stat)|lb\s*세션(?!\s*유지)|세션테이블", re.I)
# The session table keeps the member and its current sessions when the cap cuts columns.
LB_SESSION_KEEP = ("member", "sessions(현재)")
NOTE_LB_SESSIONS = ("The load balancer's session table by backend server: one row a pool member, from "
                    "GET /policy/api/v1/infra/lb-services/{id}/statistics (current / max / total sessions and the current "
                    "session rate, as NSX counts them per pool member). It is a count per server, not the list of "
                    "individual connections: NSX's API does not serve that list (the Edge CLI does), so say so if it is "
                    "asked for. Output `headline`, then `table`, then `guide` as the last line, unchanged.")
# "서버 10.1.0.11. 세션테이블": a full stop may follow the address; a fifth number may not.
_IPV4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?!\.?\d)")
_LB_STATUS_ASKED = re.compile(r"상태|status|다운|\bdown\b|\bup\b|살아|죽|헬스|health", re.I)


def _lb_keep(request: str, columns: Sequence[str]) -> Tuple[str, ...]:
    """The virtual-server columns the sentence asks for, with the two every page has always shown; () when none is."""
    asked = (["status"] if _LB_STATUS_ASKED.search(request or "") else []) \
        + [c for c, said in _LB_COLUMNS_ASKED if said.search(request or "")]
    asked = [c for c in asked if c in columns]
    return ("name", "vip", *asked) if asked else ()

_SEGMENT_TYPE_KO = {"overlay": "오버레이", "VLAN": "VLAN", UNSURE_SEGMENT: "종류를 확인하지 못한"}
# The gateway's lookup marker (a copy lives in gateway/src/brcm_mcp/vmtopo.py;
# gateway/tests/test_vm_topology checks they are equal).
SEGMENT_PATH_MARK = "[segment-path]"
_SEGMENT_WORD = re.compile(r"세그먼트|segments?|논리\s*스위치|logical\s*switch", re.I)

# "NSX 세그먼트 서브넷 변경 이력", "T1 게이트웨이 IP 변경 이력": this server reads
# current objects, never NSX's audit trail, and the segment/T1 routes answered
# today's table as if it were the history (QA #66 E5c, 2026-10-24).
_CHANGE_LOG = re.compile(
    r"(?:변경|수정|바뀐|바꾼|변화)\s*(?:이력|기록|내역|히스토리|로그)"
    r"|누가\s*(?:바꿨|바꾼|바꾸|변경|수정|고쳤)|언제\s*(?:바뀌|바뀐|바꿨|바꾼|변경|수정)"
    r"|감사\s*(?:로그|기록|이력)|(?<![a-z])(?:change|audit)\s*(?:history|logs?|trail)(?![a-z])"
    r"|who\s+(?:changed|modified)", re.I)
# Still a document question: how to read the audit log, or a release's changes
# ("NSX 9.1 변경 내역").
_CHANGE_LOG_DOC = re.compile(r"방법|절차|how\s*to|릴리[스즈]|release|버전|version"
                             r"|(?<![\d.])\d{1,2}\.\d{1,2}(?:\.\d{1,2})?(?![\d./])", re.I)
# "esx08 vmk IP 누가 바꿨어?" is an ESXi host's change, not NSX's: the old
# "not an NSX question" answer stays truer than an NSX audit-log pointer.
_NOT_NSX_OBJECT = re.compile(r"(?<![a-z])esxi?\d|vmk|vmkernel|vcenter|(?<![a-z])vms?(?![a-z])|가상\s*머신", re.I)
CHANGE_LOG_REPLY = ("NSX 의 변경 이력(감사 기록)은 이 도구가 읽지 않습니다. 지금의 값은 이 도구로 볼 수 있고, "
                    "누가 언제 바꿨는지는 VCF Operations for Logs 의 NSX 감사 로그에서 확인하세요.")


def asks_change_log(request: str) -> bool:
    """Is this a question about who changed what, and when, in NSX?

    Args:
        request: The user's sentence.

    Returns:
        True for a change-history question this server cannot read; False
        for a how-to or a release's changes, which the documents answer.
    """
    text = request or ""
    return (bool(_CHANGE_LOG.search(text)) and not _CHANGE_LOG_DOC.search(text)
            and not _NOT_NSX_OBJECT.search(text))


def _list_subject(envelope: Dict[str, Any], columns: Sequence[str]) -> str:
    """What the remembered rows are ("세그먼트"), for the first line of a later page (#953 C-08). Read off the route the
    envelope already names, not carried as a key of its own: a private key counts against the wire cap when the first
    page is fitted, and a row would go for a word that page does not say. The load balancer's route has two tables, told
    apart by the `member` column: its subject is the virtual servers', and "LB 가상 서버 이어서" headed pool members."""
    route = ROUTE_BY_KEY.get(str((envelope.get("used") or {}).get("query") or ""))
    if route is None:
        return ""
    return "LB 풀 멤버" if route.key == "lb_config" and "member" in columns else route.subject


def _segment_detail(seg: Row) -> str:
    """The table's detail cell: "overlay", "VLAN 121"; a non-VLAN type that still has a VLAN id keeps both ("overlay VLAN 5").

    The type of a VLAN segment is already "VLAN", so the id is not prefixed again (159 11-09: "VLAN VLAN 121")."""
    kind = str(seg.get("type") or "")
    vlan = seg.get("vlan")
    if not vlan or (kind == "overlay" and str(vlan) == "0"):
        return kind                       # the picture counts and colours by the word VLAN here (topology._is_vlan, counts_line)
    return f"{kind} {vlan}" if kind.upper() == "VLAN" else f"{kind} VLAN {vlan}".strip()


def segment_path_line(row: Row) -> str:
    """One segment's way out as a sentence; an end that is not there is said."""
    kind = _SEGMENT_TYPE_KO.get(str(row.get("type")), str(row.get("type") or ""))
    extra = [x for x in (row.get("subnet"), f"VLAN {row['vlan']}" if row.get("vlan") else "") if x]
    head = f"{row.get('name')}" + (f" ({kind} 세그먼트" + "".join(f", {x}" for x in extra) + ")" if kind else "")
    if row.get("attached") == "tier1":
        tail = f"Tier-1 {row.get('tier1')} → " + (f"Tier-0 {row['tier0']}" if row.get("tier0")
                                                  else "Tier-0 에 연결되지 않음")
    elif row.get("attached") == "tier0":
        tail = f"Tier-0 {row.get('tier0')} (Tier-1 없이 Tier-0 에 직접 연결)"
    elif str(row.get("type")) in ("VLAN", UNSURE_SEGMENT):
        # A VLAN segment without a gateway is the normal case, not an
        # isolated network: NSX simply routes nothing for it.
        tail = "NSX 게이트웨이에 연결되지 않음"
    else:
        tail = "게이트웨이에 연결되지 않음 (격리된 세그먼트)"
    return f"{head} → {tail}"


def _alarm_key(text: Any) -> str:
    # "Certificate Expiration Approaching" and certificate_expiration_approaching
    # are the same event: display names and ids differ only in spaces/case.
    return re.sub(r"[\s_]+", "_", str(text or "").strip().lower())


def _alarms_named(rows: Sequence[Row], name: str) -> List[Row]:
    """Alarms whose node, event or feature (display name or id) is the name.

    Alarms have no name column, so "edge-03 알람" was always "없습니다".
    Exact first, then the name as a whole part ("esx-01" in
    "esx-01.rainbow.lab", not in "esx-010...", and "edge1" not in "edge10")
    (QA 2026-10-15).
    """
    wanted = _alarm_key(name)
    cols = ("node", "event", "event_id", "feature", "feature_id")
    exact = [r for r in rows if any(_alarm_key(r.get(c)) == wanted for c in cols)]
    if exact:
        return exact
    whole = re.compile(rf"(?<![a-z0-9]){re.escape(wanted)}(?![a-z0-9])")
    return [r for r in rows if any(whole.search(_alarm_key(r.get(c))) for c in cols)]


def _alarm_events_said(rows: Sequence[Row], request: str) -> Tuple[List[str], str]:
    """The event names of these alarms that the sentence carries, and the sentence without them.

    #656 N-23: "Manager CPU Usage Very High 알람 정보 상세 보여줘" read the alarm's own name as the severity HIGH and
    answered "조건에 맞는 열린 알람 0개" over the CRITICAL alarm it names; and without the model's `name` the event in
    the sentence narrowed nothing ("전체 3개 중 2개"). Only names of two words or more, whole, longest first:
    one-word events ("Edge") are too close to ordinary words to be read as a name.

    Returns:
        (the matched event keys as _alarm_key gives them, the request with those names blanked).
    """
    keys = sorted({k for r in rows for k in (_alarm_key(r.get("event")), _alarm_key(r.get("event_id")))
                   if k.count("_") >= 1}, key=len, reverse=True)
    said: List[str] = []
    rest = request or ""
    for key in keys:
        pattern = re.compile(r"(?<![A-Za-z0-9])" + r"[\s_]+".join(re.escape(w) for w in key.split("_"))
                             + r"(?![A-Za-z0-9])", re.I)
        if pattern.search(rest):
            said.append(key)
            rest = pattern.sub(" ", rest)
    return said, rest


def _vc_object_headline(name: str, subject: str) -> str:
    """"'dvportgroup-4544' 는 vCenter 의 개체 번호…" when the name is a vCenter managed-object id, else "".

    #656 N-07 (from #538): the id check lived in the two-VM firewall path only (#485), so the same id asked as a
    policy or a group answered "'dvportgroup-4544' 이름의 정책(은)는 없습니다" -- true, and no way on. "datastore1" and
    "network-01" are not ids (see _VC_OBJECT_ID) and keep the plain answer.
    """
    if not _VC_OBJECT_ID.match((name or "").strip()):
        return ""
    kind = _VC_OBJECT_KIND.get(_vc_kind(name.strip()), "")
    head = f"'{name}' 는 vCenter 의 개체 번호{f'({kind})' if kind else ''}이지 NSX {subject} 이름이 아닙니다."
    if kind in ("분산 포트그룹", "네트워크"):
        head += " NSX 세그먼트는 vCenter 에 같은 이름의 포트그룹으로 보입니다 — 세그먼트 이름으로 다시 물어봐 주세요."
    return head


_OF_A_POLICY = re.compile(r"(?:정책|섹션|policy|section)\s*(?:의|에\s*있는|안의)?\s*(?:방화벽\s*)?(?:규칙|룰|rules?)", re.I)


def _vm_rules_headline(request: str, name: str, key: str) -> str:
    """"bvx-mcp 에 적용되는 방화벽 규칙": the name was looked for among the policies alone, and "없습니다" read as "no rule
    covers it" (159, 12-29). What it is -- a VM, a policy misspelt -- is not known here, so both are said. "" when the
    sentence itself calls the name a policy's."""
    if key not in ("security_rules", "security_policies") or _OF_A_POLICY.search(request or "") or re.match(r"esxi?-?\d", name, re.I):
        return ""
    return (f"'{name}' 이름의 분산 방화벽 정책은 없습니다. VM 이름이라면 그 VM 에 걸리는 규칙이 없다는 뜻이 아닙니다 — VM 하나에 걸리는 "
            f"규칙은 이 도구가 따로 뽑지 않습니다. 상대 VM 과 함께 \"{name} 와 <다른 VM> 사이 방화벽 규칙\" 으로 물으면 두 VM 에 걸리는 규칙을 "
            "평가 순서대로 보여 줍니다.")


_HOST_PAIR_WORD = re.compile(r"사이|간(?![\w가-힣])|끼리|↔|<->|<=>")
_HOST_PAIR_RULE = re.compile(r"방화벽|(?<![A-Za-z])firewall|(?<![A-Za-z])dfw(?![A-Za-z])|규칙|룰|(?<![A-Za-z])rules?(?![A-Za-z])", re.I)
_HOST_PAIR_TOKEN = re.compile(r"(?<![\w.-])[A-Za-z][A-Za-z0-9_.-]*\d[A-Za-z0-9_.-]*")


def _host_pair_headline(request: str, name: str) -> str:
    """"esx08 과 esx09 사이 방화벽 규칙" -- two names shaped like ESXi hosts (or other infrastructure), asked as a pair:
    the guidance, not "'esx08' 이름의 정책(은)는 없습니다" (159, 11-24). A distributed firewall rule is enforced at a VM's
    vNIC; there is no rule between hosts, and the pair check (dfw_between) reads VM names. "" for any other sentence."""
    text = request or ""
    if not (_HOST_PAIR_WORD.search(text) and _HOST_PAIR_RULE.search(text)):
        return ""
    hosts: List[str] = []
    for token in _HOST_PAIR_TOKEN.findall(text):
        token = token.rstrip(".,;")
        if _HOST_SHAPED.search(token) and token.lower() not in [h.lower() for h in hosts]:
            hosts.append(token)
    # `name` is what the model lifted out of the sentence, or "" when it lifted none: either way it is one of the two.
    if len(hosts) < 2 or ((name or "") and name.lower() not in [h.lower() for h in hosts]):
        return ""
    return (f"'{hosts[0]}' 와 '{hosts[1]}' 는 호스트(인프라) 이름 꼴이라 정책 이름으로 읽지 않았습니다. 분산 방화벽 규칙은 VM 의 "
            "네트워크 어댑터에 걸리므로 호스트 사이의 규칙은 없습니다 — 그 호스트 위의 VM 이름 둘로 \"A 와 B 사이 방화벽 규칙\" 을 "
            "묻거나, 정책 이름으로 \"<정책> 정책의 규칙 보여줘\" 를 물어 주세요.")


def _gateways_segments_headline(rows: Sequence[Row], shown: int) -> str:
    t0 = sum(1 for r in rows if r.get("kind") == "Tier-0")
    t1 = sum(1 for r in rows if r.get("kind") == "Tier-1")
    segs = len(rows) - t0 - t1
    head = f"게이트웨이 {t0 + t1}개(Tier-0 {t0}, Tier-1 {t1})와 세그먼트 {segs}개."
    if shown < len(rows):
        head += f" {len(rows)}개 중 {shown}개 표시."
    return head


def _alarms_zero_headline(every: Sequence[Row], request: str) -> str:
    """Zero alarms under a hidden default: only open ones are shown.

    "조건을 빼고 다시 물어보면" told the user to drop a condition they never
    gave; the same question got the same zero (QA 2026-10-15).
    """
    open_ = [r for r in every
             if str(r.get("status", "")).upper() in ("OPEN", "ACKNOWLEDGED", "")]
    resolved = len(every) - len(open_)
    if re.search(r"해결된|resolved|전체|모든|\ball\b", (request or "").lower()):
        return f"조건에 맞는 알람 0개 (해결된 것 포함 전체 {len(every)}개)."
    if not open_:
        return (f"열린 NSX 알람 0개 (해결된 것 포함 전체 {len(every)}개). "
                "해결된 알람까지 보려면: '해결된 알람 포함 전체 알람 보여줘'.")
    if not resolved:
        return (f"조건에 맞는 알람 0개 (열린 알람 전체 {len(open_)}개). "
                "조건을 빼고 다시 물어보면 전체를 볼 수 있습니다.")
    return (f"조건에 맞는 열린 알람 0개 (열린 알람 전체 {len(open_)}개, "
            f"해결된 것 포함 전체 {len(every)}개). "
            "해결된 알람까지 보려면: '해결된 알람 포함 전체 알람 보여줘'.")


# Below this response cap the gateway line drops its pointer to the other questions (R749-8).
GLANCE_FULL_CAP = 1500


# 문서 기억 세 값이 원장 슬롯에 실리는 꼴(turn_context.FOLLOW_GROUPS["doc"]).
# The three values of the document memory as the ledger's slot carries them.
_FOLLOW_PLAIN = {"kb_article": lambda value: str(value or ""), "kb_page": lambda value: dict(value or {}),
                 "last_was_kb": bool}


def _told(name: str) -> property:
    """An attribute of NsxQuery's document memory whose every write is told to the call it happens in
    (turn_context.note_write).

    문서 기억 세 값(_kb_article·_kb_page·_last_was_kb)은 열네 곳에서 쓰인다. 대화 원장(W-779, turn_context)은 "이 호출이
    기억을 건드렸는가, 무엇을 썼는가" 를 알아야 하는데, 쓰는 자리마다 표시를 달면 새로 생기는 자리 하나가 빠질 때 말없이
    틀린다. 그래서 쓰기 자체가 알린다 -- 같은 값을 다시 써도 쓴 것이다(vCenter 의 TurnMemory._publish 와 같은 뜻). 프로세스
    전체로 세지 않고 그 맥락의 호출에 알린다: 같은 때 도는 다른 호출의 쓰기는 이 호출의 것이 아니다(#1080 QA P2-1).
    The three values are written in fourteen places. The conversation ledger needs to know whether a call touched the
    memory and what it wrote; a mark at every place would be silently wrong the day a new place forgets it, so the write
    itself tells -- the same value written again is still a write, as vCenter's TurnMemory._publish has it. Told to the
    call of its own context, not counted for the process: what a call running at the same time writes is not this
    call's (#1080 QA P2-1)."""
    held = "_held" + name
    field = name.lstrip("_")

    def read(self):
        try:
            value = self.__dict__[held]
        except KeyError:
            raise AttributeError(name) from None
        if turn_context.unread("doc"):
            # 그림자(W-779 NSX 2단계): 이 호출이 문서 기억을 처음 읽는 자리. 읽는 값은 그대로 돌려준다.
            # The call's first read of the document memory: compared with the ledger's, returned as it is.
            self._compare_doc(name.lstrip("_"))
        return value

    def write(self, value) -> None:
        self.__dict__[held] = value
        turn_context.note_write({field: _FOLLOW_PLAIN[field](value)})

    return property(read, write)


# "엣지 노드 사양 요건 알려줘" was the node table, which has no specification: "알려줘" made it a live question, where "엣지 노드 사양
# 요건" alone was the page (#1195 N-11). The whole sentence, and only with a word of what is required.
# "NSX Edge 노드 요구 사양" is left as it was (_EDGE_SPEC_READ): it opens the same page, with more behind it.
_EDGE_SPEC = re.compile(
    r"\s*(?:nsx\s*)?(?:엣지|에지|edge)\s*(?:노드|nodes?|vm)?\s*(?:의\s*)?(?:하드웨어\s*)?"
    r"(?:(?:최소|권장|요구|필요한?)\s*(?:사양|스펙)(?:\s*(?:요건|기준|조건))?|(?:사양|스펙)\s*(?:요건|요구\s*(?:사항|조건)|조건|기준))"
    r"\s*(?:은|는|이|가|을|를)?\s*(?:좀\s*)?(?:(?:알려|보여|설명해)\s*(?:줘(?:요)?|주세요|줄래)|뭐(?:야|예요|죠)?|무엇(?:이야|인가요?)?|어떻게\s*돼(?:요)?)?\s*[?？.!]*\s*", re.I)
_EDGE_SPEC_READ = re.compile(r".*요구\s*(?:사양|스펙)\s*[?？.!]*\s*", re.I)


class NsxQuery:
    """The read path. Built once by the ToolService and called per question."""

    _kb_article = _told("_kb_article")
    _kb_page = _told("_kb_page")
    _last_was_kb = _told("_last_was_kb")

    def __init__(self, config: Config, client: Any, kb: Optional[KnowledgeBase] = None) -> None:
        self.config = config
        self.client = client
        self.kb = kb
        self.pages = PageMemory(ttl=config.turn_memory_ttl)
        # The document being read: article id and where its last page
        # stopped. One thing is continued at a time, a list or a document.
        self._kb_article = ""
        self._kb_page: Dict[str, Any] = {}
        self._last_was_kb = False
        self._ops_offer = ""
        # ([(node, event) of each row], when): the table of alarms that is the answer on screen, for "1번 원인이 뭐야?" (asked_short).
        self.alarms_shown: Tuple[List[Tuple[str, str]], float] = ([], 0.0)
        # The two VMs the last dfw_between read, for a bare "DFW 룰 확인해줘" that follows (#417): the VMs, when
        # they were read, and the pair a bare question is being answered with (said in the headline).
        self._pair: List[Dict[str, str]] = []
        self._pair_at = 0.0
        self._inherited: List[Dict[str, str]] = []
        # The numbered objects of the last topology chart, for "2번 토폴로지"
        # (kind, name) per node, with the time it was drawn.
        self._chart_legend: List[Tuple[str, str]] = []
        self._chart_at = 0.0
        # "9번 펼쳐줘" on a "세그먼트 ×N" box: (gateway, the segments the chart
        # already drew by name) -- the list leaves those out, so N is N.
        self._unfold: Optional[Tuple[str, Tuple[str, ...]]] = None
        self._chart_is_last = False       # the previous answer was the chart itself
        # Next questions a reader chose from what it found, by route key; taken once by _route (#765 N-24).
        self._chips: Dict[str, List[str]] = {}
        self._no_rule_count = False            # the manager refused include_rule_count for this answer's list
        self._read_aside = ""                  # what a read of this answer could not get, said after its count sentence

    # ------------------------------------------------------------ reads
    async def get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        """One GET against the manager; the decoded payload or an error dict.

        Args:
            path: Absolute API path ("/policy/api/v1/infra/segments").
            params: Query parameters.

        Returns:
            The JSON payload, or {"error": ..., "status": ...}.
        """
        prepared = PreparedRequest(method="GET", url=f"{self.config.base_url}{path}",
                                   query=dict(params or {}))
        # A manager that cannot be reached must come back as a result the
        # model can relay, not as an exception: a raised httpx error reaches
        # the model as "Error calling tool" and the user sees "오류가
        # 발생했습니다" with nothing to act on.
        try:
            status, payload, _ = await self.client.send(prepared)
        except httpx.HTTPError as exc:
            log.warning("nsx unreachable: %s", failure_text(exc, self.config.nsx_user, self.config.nsx_password))     # the log too
            return {"error": "nsx_unreachable", "status": 0, "path": path,
                    "detail": failure_text(exc, self.config.nsx_user, self.config.nsx_password),             # #764 K-57: scrubbed, clipped as before
                    "suggested_reply": ("NSX 매니저에 연결할 수 없습니다. 서버의 "
                                        "NSX_HOST 설정, 인증서, 네트워크 경로를 "
                                        "확인해 주세요.")}
        except RuntimeError as exc:                     # session login failed
            log.warning("nsx authentication failed: %s", scrub_text(exc, self.config.nsx_user, self.config.nsx_password))
            return {"error": "nsx_auth_failed", "status": 0, "path": path,
                    "detail": scrub_text(exc, self.config.nsx_user, self.config.nsx_password),
                    "suggested_reply": ("NSX 매니저 인증에 실패했습니다. 서비스 "
                                        "계정과 비밀번호를 확인해 주세요.")}
        if status >= 400:
            detail = payload
            if isinstance(payload, dict):
                detail = payload.get("error_message") or payload.get("message") or payload
            failed = {"error": "nsx_request_failed", "status": status,
                      "detail": scrub_text(detail, self.config.nsx_user, self.config.nsx_password), "path": path}
            if status in (401, 403):
                failed["suggested_reply"] = (
                    f"NSX 매니저가 요청을 거부했습니다 (HTTP {status}). 서비스 "
                    "계정의 비밀번호와 권한을 확인해 주세요.")
            return failed
        return payload

    async def get_all(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        """Every record of a paged collection, cursor followed to the end.

        Returns:
            A list of records, or the error dict of the first failing page.
        """
        query = dict(params or {})
        records: List[Dict[str, Any]] = []
        for _ in range(MAX_PAGES):
            payload = await self.get(path, query)
            if isinstance(payload, dict) and payload.get("error"):
                return payload
            if isinstance(payload, list):
                records.extend(payload)
                break
            if not isinstance(payload, dict):
                break
            records.extend(payload.get("results") or [])
            cursor = payload.get("cursor")
            if not cursor:
                break
            query["cursor"] = cursor
        return records

    # ------------------------------------------------------------ entry
    async def answer(self, request: str, name: str = "", select: str = "",
                     sort: str = "", top: int = 0, limit: int = 0) -> Optional[Dict[str, Any]]:
        """Answer the question, or None when no pinned path applies.

        Args:
            request: The user's sentence.
            name: One object the user named (optional; found in the sentence
                when absent).
            select: Comma-separated columns to keep.
            sort: "<field> [asc|desc]".
            top: Keep only the first N rows after sorting.
            limit: Rows per page; 0 = config.page_rows.

        Returns:
            A finished result dict, or None to fall through to the search.
        """
        page_rows = max(1, min(int(limit or self.config.page_rows), 50))
        # A `name` that only names a KIND ("보안 그룹", "Tier-0 게이트웨이") is no name -- from here on, not only in _route():
        # the route choice below read name="보안 그룹" as a group, kept "보안 그룹 멤버 VM 보여줘" on group_members, and
        # _route() then dropped the name and asked "어느 그룹의 VM인지 이름을 알려 주세요." instead of the groups table the
        # same sentence gets without it (#474; rule 2, one question one call). _route() keeps its guard for direct callers.
        if name and is_kind_not_name(name):
            name = ""
        if name and name.strip().lower() in (request or "").lower() and rulesweep.read(request) is not None:
            name = ""                            # every word of the sentence is known there, so "DROP" or "DFW" is no policy's name
        if SEGMENT_PATH_MARK in (request or ""):
            # The gateway's lookup for a VM picture: straight to the segment's
            # path, no sentence matching -- "seg-nat-01", "dhcp-seg01",
            # "seg-showroom" ("how") sent the lookup to other routes (A's review #4).
            route = ROUTE_BY_KEY["segment_path"]
            clean = request.replace(SEGMENT_PATH_MARK, " ").strip()
            return await self._segment_path(route, clean, (name or name_in_sentence(clean) or "").strip(),
                                            {"source": "nsx", "query": route.key, "path": route.path},
                                            page_rows, machine=True)
        chart_was_last, self._chart_is_last = self._chart_is_last, False
        if not name and asks_for_rest(request) and leftout.read(request) is None:
            # Right after a chart, "나머지 보여줘" (Gemma's rewrite of "9번
            # 펼쳐줘", 157 2026-10-20) means the folded boxes: one unfolds,
            # several are named by number.
            folds = self._chart_folds() if chart_was_last else []
            if len(folds) == 1:
                pointed = self._chart_pick(f"{folds[0][0]}번 펼쳐줘")
                if pointed is not None:
                    return await self.answer(pointed[0], "", select, sort, top, limit)
            if folds:
                numbers = "·".join(str(i) for i, _ in folds)
                return {"ok": True, "status": 200, "data": [],
                        "headline": (f"그림에는 이어 볼 목록이 없습니다. 접힌 칸은 {numbers}번 — "
                                     f"\"{folds[0][0]}번 펼쳐줘\" 로 그 칸의 세그먼트를 펼칩니다."),
                        "note": "Reply with `headline` only.",
                        "next": [f"{i}번 펼쳐줘" for i, _ in folds[:2]],
                        "used": {"source": "paging"}}
            return await self._rest(page_rows)
        if name and re.fullmatch(r"\s*(?:\d{1,2}\s*번?|[①-⑳])\s*", name):
            # The model lifted the number into `name` ("9번"): a number is
            # never an object name, so it is the pointer.
            request, name = (f"{name.strip()} {request}".strip() if not self._NUMBERED.search(request or "")
                             else request), ""
        if not name:
            pointed = self._chart_pick(request)
            if pointed is not None:
                request, name = pointed
            elif self._POINTS_AT_CHART.search(request or "") and not self._chart_folds() \
                    and not self._chart_legend:
                # "3번 펼쳐줘" with no chart drawn: say so, not no_match (QA #14 L1).
                return {"ok": True, "status": 200, "data": [],
                        "headline": "그림의 번호로 물으려면 먼저 토폴로지를 그려 주세요 — \"NSX 토폴로지 그려줘\" "
                                    "또는 \"<게이트웨이> 토폴로지\". 번호는 마지막 그림 기준으로 10분 동안 기억합니다.",
                        "note": "Reply with `headline` only.",
                        "next": ["NSX 토폴로지 그려줘"],
                        "used": {"source": "nsx", "query": "topology"}}
        if name and _IPV4_NAME.fullmatch(name.strip()):
            asked = match_route(request)
            if asked is not None and asked.key in ("groups", "group_members"):
                # No group is called that: "이름의 그룹(은)는 없습니다" would deny the groups the address is in. One that is keeps its name.
                groups = await self.get_all(f"{POLICY}/infra/domains/default/groups")
                if isinstance(groups, list) and not any(name.strip() in str(g.get(k) or "") for g in groups for k in ("display_name", "id")):
                    request, name = (request if name.strip() in request else f"{name.strip()} {request}"), ""
        # vCenter's / ESXi's / Operations' licences are their servers' (QA on #52 M2).
        # The name counts too: request="라이선스 알려줘", name="esx08" is
        # esx08's licence, vCenter's (review on #52 M2).
        other = licence_question(f"{request} {name}".strip() if name else request)
        if other in ("vcenter_query", "ops_query"):
            owner = "vCenter 서버(vcenter_query)" if other == "vcenter_query" else "VCF Operations 서버(ops_query)"
            return {"ok": True, "status": 200, "data": [],
                    "error": "not_available_yet", "topic": "license",
                    "redirect": "other_tool", "other_tool": other,
                    "fallback_reply": f"그 라이선스는 {owner}가 답합니다. NSX 라이선스는 \"NSX 라이선스 알려줘\" 로 물어 주세요.",
                    "note": (f"This is NOT the answer: these licences are {other}'s. Call {other} with the "
                             "user's sentence unchanged and answer from that; only if that tool does not "
                             "exist in this agent, reply with `fallback_reply`."),
                    "used": {"source": "nsx", "query": "licenses"}}
        if asks_change_log(request):
            # Before the routes and the documents: either would answer a
            # current table or a page for a history this server never reads.
            # No owner/redirect on purpose -- the gateway would hand an
            # "Operations for Logs" owner to logs_query, whose change topic
            # is ESXi host networking (design decision M3).
            return {"ok": True, "status": 200, "data": [],
                    "error": "not_available_yet", "topic": "change-history",
                    "suggested_reply": CHANGE_LOG_REPLY,
                    "next_step": ("Reply with `suggested_reply`. Do not present a current list or "
                                  "state as the change history, and do not invent who changed what."),
                    "next": ["세그먼트 목록 보여줘", "Tier-1 게이트웨이 목록 보여줘"],
                    "used": {"source": "nsx", "query": "change-history"}}
        if leftout.next_hop(request):
            return {"ok": True, "status": 200, "data": [], "headline": leftout.NEXT_HOP_REPLY,
                    "note": "Reply with `headline` only; do not name a next hop.",
                    "next": ["BGP 피어 상태 보여줘", "Tier-0 게이트웨이 목록 보여줘"], "used": {"source": "nsx", "query": "next-hop"}}
        # A product's security certification (CC, 보안기능확인서) is Broadcom's to publish, not the
        # documents' or the API's: before the documents, which answer it with the nearest article
        # about TLS certificates (159, 2026-11-02; review of #192).
        cert = unsupported_topic(request)
        if cert is not None and cert.key == "security-certification":
            return topic_result(cert)
        # "NSX 상태가 어때?", "BFD 터널 상태" (#765 N-24): an allow-list admits only the bare health / tunnel question, and
        # its answer is read here. The documents answered "BFD 터널 상태" with KB 379112 before any route was asked.
        health_asked = not name and (nsx_health_lookup(request) or tunnel_status_lookup(request))
        self._tunnel_node, self._tunnel_read, self._tunnel_ask, self._tunnel_picked = "", None, (), False
        self._tunnel_asked = False
        said, named = tunnel_node_lookup(request), tunnel_node_lookup(request, name)
        # A `name` that is not the node the sentence names (an IP, "esx10 호스트", another node) is main's route
        # (review R840-1). With both, the longer is the more specific and is tried first (R840r2-1).
        wanted = (name or "").strip()
        if said and wanted:
            ok = re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", wanted) and _same_node(said, wanted)
            # Only the more specific of the two: when it is no node, the shorter one picked another node
            # ("esx10.zzz.lab 터널 상태" + name esx10 read esx10.rainbow.lab, review R846-P2-1).
            asked = sorted({said, wanted}, key=len, reverse=True)[:1] if ok else []
        else:
            asked = [w for w in (said, named) if w]
        if asked:
            # "esx10.rainbow.lab 터널 상태" (#830 N-31): that node's row of the tunnel table -- only when the name is
            # exactly one node of the node list. Several nodes under one short name are asked back, not answered
            # with some of them (review R840r3-1/2); no node keeps main's route ("t0-mgmt 터널 상태" is the Tier-0
            # table, "vpn-01 터널 상태" the IPsec article). The read is kept for the table: one read, not two.
            statuses = await self.get_all(ROUTE_BY_KEY["nsx_tunnels"].path)
            if isinstance(statuses, list):
                for word in asked:
                    labels = _node_labels(statuses, word)
                    if len(labels) == 1:
                        self._tunnel_node, self._tunnel_read = labels[0], statuses
                    elif labels:
                        self._tunnel_ask, self._tunnel_read = (word, tuple(labels)), statuses
                    if labels:
                        health_asked = True
                        break
        # The Tier-0 uplinks and the Edge drops (#1170 Q-2/Q-3): before the documents, as the tunnels are.
        picked = await self._uplinks_or_drops(request, name)
        lone = "" if picked is not None else await self._edge_or_tep(request, name)
        health_asked = health_asked or picked is not None or bool(lone)
        if self.kb is not None and self.kb.available() and not name and not health_asked:
            # "어떤 NSX 문서를 가지고 있어?": about the documents, not one.
            if asks_document_inventory(request):
                return self.kb.inventory_result(
                    ["NSX 인증서 교체는 어떻게 해?", "KB 456648 보여줘", "NSX 업그레이드 사전 작업"])
            doc = await self._document(request)
            if doc is not None:
                return doc
        # NSX_KB_MODE=external: a documentation question is handed to the
        # platform's knowledge base. Before the routes, as the documents are
        # in builtin mode: "NSX Manager 인증서를 교체하려면?" otherwise lands
        # on the cluster-status route because it names the manager. wants_kb
        # is narrow on purpose -- a live signal in the sentence keeps it out.
        if (not name and getattr(self.config, "kb_mode", "builtin") == "external"
                and wants_kb(request) and not health_asked):
            log.info("kb: external mode; %r handed to the platform knowledge base", request)
            return fresh(KB_EXTERNAL)
        route = match_route(request)
        if route is not None and route.key == "edge_ntp" and name:
            # A call with `name` is about one object; edge_ntp reads no object by name (R811-1/2), so the sentence goes
            # where it went before the route existed.
            route = next_route(request, without="edge_ntp")
        if getattr(self, "_tunnel_node", "") or getattr(self, "_tunnel_ask", ()):
            route = ROUTE_BY_KEY["nsx_tunnels"]
        elif picked is not None:
            route = ROUTE_BY_KEY[picked]
        elif lone:
            route = ROUTE_BY_KEY[lone]
        elif route is not None and route.key in ("tier0_uplinks", "edge_drops"):
            # The sentence's shape is right but the name in it is no Tier-0 / Edge node: what it was before.
            route = next_route(request, without=route.key)
        elif route is not None and route.key in ("nsx_health", "nsx_tunnels") and name:
            # The same for the health summary and the tunnel table (#765 N-24): neither reads one object by name.
            route = next_route(request, without=route.key)
        if route is not None and route.key == "segment_path" and not _SEGMENT_WORD.search(request or ""):
            # "Tier-0 게이트웨이 HA 경로", "t1-prod 는 어느 T0 를 통해?" are not a
            # segment's way out (A's review of #43): without the word 세그먼트
            # the route needs a name that IS a segment, else the next route.
            wanted = (name or name_in_sentence(request) or "").strip()
            if wanted:
                drawn = await self._segment_path(route, request, wanted, {"source": "nsx", "query": route.key,
                                                                          "path": route.path},
                                                 page_rows, confirm=True)
                if drawn is not None:
                    return drawn
            route = next_route(request, without="segment_path")
        if route is None:
            return None
        pair = self._pair_for_bare_rules(route, request, name)
        if pair:
            # "DFW 룰 확인해줘" right after two VMs were asked about is about the same two (#417).
            self._inherited = pair
            return await self._route(ROUTE_BY_KEY["dfw_between"], request, ", ".join(v["name"] for v in pair),
                                     select, sort, top, page_rows)
        if route.key == "security_rules" and not name:
            sweep = rulesweep.read(request)
            if sweep is not None and sweep.per_policy:
                route = ROUTE_BY_KEY["security_policies"]     # its table has the count, a row a policy
        if route.key == "group_members" and not (name or name_in_sentence(request)):
            # "보안 그룹 상세와 그 그룹을 사용하는 VM 의 갯수" names no group:
            # every group with its member count, not a question back.
            route = ROUTE_BY_KEY["groups"]
        return await self._route(route, request, name, select, sort, top, page_rows)

    async def _edge_or_tep(self, request: str, name: str) -> str:
        """The route of "edge-01 상태" and "TEP IP" where no other takes the sentence, "" otherwise.

        "edge-01 상태" only when an Edge node really has the name: an appliance VM of another product is not NSX's to say."""
        said = edge_state_asked(request)
        taken = match_route(request) if said or tep_ip_asked(request) else None
        if not said:
            # "엣지 노드 TEP IP" was the node table, whose `ip` is the management address.
            return "tep_ips" if tep_ip_asked(request) and (taken is None or taken.key == "transport_nodes") else ""
        if taken is not None:
            return ""
        if name and not _same_node(said, name):
            return ""
        nodes = await self._edge_nodes()
        same = [n for n in nodes if _same_node(said, str(n.get("display_name") or n.get("id")))] if isinstance(nodes, list) else []
        return "transport_nodes" if len(same) == 1 else ""

    async def _tep_ips(self, route: Route, name: str):
        states = await self.get_all(route.path)
        if isinstance(states, dict):
            states.setdefault("suggested_reply", f"TEP IP 를 읽지 못했습니다 — {read_failure(states)} (GET {route.path}).")
            return states, "", ""
        nodes = await self.get_all(f"{MANAGER}/transport-nodes")
        if isinstance(nodes, dict):
            return nodes, "", ""
        by_id = {str(s.get("transport_node_id", "")): s for s in states}
        rows = [tep_row(n, by_id.get(str(n.get("id", "")), {})) for n in nodes]
        if any(r["tep_ip"] == "-" for r in filter_by_name(rows, name)):
            self._read_aside = " \"-\" 는 NSX 가 준 노드 상태에 TEP 주소가 없는 노드입니다(TEP 를 쓰지 않거나 아직 적용되지 않음)."
        return rows, route.note, ""

    async def _uplinks_or_drops(self, request: str, name: str) -> Optional[str]:
        """The key of the Tier-0 uplink or Edge drop route when the sentence is that question, else None (#1170).

        The object is a name that is really there -- a Tier-0's, an Edge node's -- not one that looks like it: "esx10 업링크
        상태" and a segment called "vlan-t0-uplink" keep their route. The list read here is kept for the table. A failed
        list is the route's to say only when the sentence itself says T0 / Edge.
        """
        self._narrowed = []
        for key, asked, read in (("tier0_uplinks", uplinks.tier0_uplinks_asked(request, name),
                                  lambda: self.get_all(f"{POLICY}/infra/tier-0s")),
                                 ("edge_drops", uplinks.edge_drops_asked(request, name), self._edge_nodes)):
            if asked is None:
                continue
            wanted = list(dict.fromkeys(w for w in (asked.name, (name or "").strip().lower()) if w))
            if not asked.kind and not wanted:
                return None
            records = await read()
            if isinstance(records, dict):
                self._narrowed = records
                return key if asked.kind else None
            for word in wanted:
                records = uplinks.named(records, word)
            if wanted and not records:
                return None
            self._narrowed = records
            return key
        return None

    def _pair_for_bare_rules(self, route: Route, request: str, name: str) -> List[Dict[str, str]]:
        """The two VMs of the last dfw_between when the sentence is only "DFW 룰 확인해줘" and they are still fresh, else [].

        Only a sentence that is nothing but the rules question counts: a policy name, a group, a list word ("정책 목록",
        "전체") or any VM name keeps the route the sentence picked."""
        if route.key not in ("security_policies", "security_rules") or (name or "").strip():
            return []
        if not self._pair or time.time() - self._pair_at > float(self.config.turn_memory_ttl):
            return []
        if not _BARE_RULES_ASK.fullmatch((request or "").strip()):
            return []
        return list(self._pair)

    # ------------------------------------------------------------ paging
    async def _rest(self, page_rows: int) -> Dict[str, Any]:
        """The next page of the last answer."""
        if self._last_was_kb and self.kb is not None and self._kb_page:
            continued = self.kb.continue_from(self._kb_page, max_chars=self._kb_budget(),
                                              lean=True)
            if continued is not None:
                self._kb_page = continued.pop("_continue", None) or {}
                # 이어 본 개요 쪽은 `_article` 을 달고 온다 -- 떼지 않아 답에 실려 나갔다(#1055 QA P3-1, vCenter 와 같은 자리).
                # A continued outline page comes with `_article`: left on, it went out with the answer (as in vCenter).
                continued.pop("_article", None)
                return continued
        if self._last_was_kb and self.kb is not None and not self._kb_page and self._kb_article:
            return {"ok": True, "status": 200, "source": "kb", "data": [],
                    "headline": "문서의 끝입니다. 더 볼 내용이 없습니다.",
                    "note": NOTE_DOC_END,
                    "used": {"source": "knowledge-base"}}
        # A cause answer pages by its own smaller size: at the default 20 rows
        # the summary column fell off the second page unsaid (QA 2026-10-15).
        self._compare_list("next_page")
        cap = self.pages.envelope().get("_page_rows")
        nxt = self.pages.next_page(min(page_rows, cap) if cap else page_rows)
        if nxt is None:
            # Two servers on one agent: the previous answer may be the
            # other server's. Hand "나머지 보여줘" over before giving up.
            return {"ok": True, "status": 200, "data": [],
                    "redirect": "other_tool",
                    "note": ("This server has nothing to continue. If another "
                             "tool (vcenter_query) answered the previous question, "
                             "call that tool ONCE with request=\"나머지 보여줘\" and "
                             "answer from it. Only if it also has nothing, reply "
                             "with `suggested_reply`. Never show this note."),
                    "suggested_reply": ("이어서 보여줄 내용이 없습니다. 이전 답이 "
                                        "완결됐거나 세션이 바뀌었습니다. 질문을 "
                                        "다시 해 주세요."),
                    "used": {"source": "paging"}}
        columns, page, start, total, envelope = nxt
        keep = self.pages.keep()
        if not page:
            return {"ok": True, "status": 200, "data": [],
                    "headline": "목록의 끝입니다. 더 보여줄 행이 없습니다.",
                    "note": "The list ended. Reply with `headline` only.",
                    "used": envelope.get("used", {"source": "paging"})}
        shown = start + len(page)
        envelope = dict(envelope)
        envelope["headline"] = korean_headline(total, envelope.get("_matched"), len(page),
                                               envelope.get("_unit", "개"), start=start,
                                               subject=_list_subject(envelope, columns))
        if (envelope.get("used") or {}).get("query") == "gateway_policies":
            # The rows are the remembered ones, filled in place: each page reads its own.
            envelope["headline"] += await self._gateways_of_policies(ROUTE_BY_KEY["gateway_policies"], page)
        # `more` only when there is more: a live answer that said
        # more:"no" made the model end it with "문서의 끝입니다", the
        # document rule (2026-10-07).
        if shown < total:
            envelope["more"] = "yes"
        else:
            envelope.pop("more", None)
        envelope["next"] = (["나머지 보여줘"] if shown < total else []) + envelope.get("_follow", [])[:2]
        out = self._table_keeping_summary(columns, page, total, envelope, keep=keep)
        # The table is cut to the wire cap after the page was chosen: the next page starts after the rows it shows, and
        # the headline counts them (#745 Q745-2, Q745-3).
        self._rest_starts_after_the_rows_shown(out, columns, None, len(page), envelope, total=total, start=start)
        return self._strip(out)

    # ------------------------------------------------------------ documents
    def _kb_budget(self) -> int:
        # 게이트웨이가 문서 답의 note 끝에 다음 턴 문장(짧은 꼴 41자, wire)을 붙인다. 상한에 꽉 찬 쪽은 그 자리가 없어 문장이
        # 빠졌다 -- 배포값(2000/2400)에서 "물리 NIC 드롭 카운터 확인 방법" 의 15쪽째(2,381자)처럼 다음 말이 "나머지 보여줘" 인
        # 가운데 쪽이다(#1060 QA P3-2). vCenter 는 #1048 부터 이렇게 한다(ToolService._kb_budget).
        # The gateway closes a document answer's note with its next-turn sentence (the short form is 41 wire characters).
        # A page fitted right up to the cap had no room for it and went without -- a middle page, where the next message
        # is "나머지 보여줘". As the vCenter server has done since #1048.
        cap = int(self.config.kb_response_chars or self.config.max_response_chars)
        return max(1, cap - DOC_NEXT_TURN_ROOM)

    async def _document(self, request: str) -> Optional[Dict[str, Any]]:
        """The knowledge-base gates, in the vCenter server's order."""
        kb = self.kb
        assert kb is not None
        if _EDGE_SPEC.fullmatch(leftout.one_blank(request)) and not _EDGE_SPEC_READ.fullmatch(leftout.one_blank(request)):
            request = "엣지 노드 사양 요건"                 # the sentence the glossary finds the page by (kb.KB_TERMS)
        budget = self._kb_budget()
        # A sentence a pinned route answers is about this environment, even
        # when it says "상세" or quotes a word of the open document: "보안
        # 그룹 상세와 … VM 의 갯수" read on from the Edge Cluster page.
        # A sentence that asks for rows of this environment keeps its route even when a document word
        # is in it: with the NSX KB loaded, "NSX-T 4.2.2 및 4.2.3 업그레이드 시 기반 OS인 Ubuntu 버전
        # 문의" (the customer's own wording, sweep K) read as a document on 업그레이드 and came back
        # empty instead of the node OS table (#185, 2026-11-02). A how-to still wins -- "…변경
        # 주기/설정 방법 문의" (sweep I) is the document it asks for.
        # Two different questions were both called `pinned`, which is how #185's nsx half came to do
        # nothing: the name said "a route answers this", the use at the document gate wanted "this
        # asks for rows", and only the first was ever wired up. Named apart so the next reader cannot
        # make that mistake. `asks_for_rows` is exactly the old `pinned and sweep_beats_kb(request)`
        # -- sweep_beats_kb already satisfies the second half of keeps_its_route.
        route_answers = match_route(request) is not None
        if route_answers and _BGP_PEER_FLAP.search(request or ""):
            if kb.first_section(BGP_FLAP_ARTICLE) is not None:
                self._chips["bgp_neighbors"] = [f"KB {BGP_FLAP_ARTICLE[3:]} 보여줘"] + FOLLOW_UPS["bgp_neighbors"]
            return None
        # A gateway said to work and two VMs that do not talk is the two VMs' firewall read whatever the ending: "… 통신
        # 불가 원인 알려줘" read as a document question and, with the bundle loaded, answered p.2109 vSAN Host Network Models
        # (#505 admin re-QA; the unit tests have no bundle, so only kb-line shows it).
        two_vms = (two_vms_ask_rules(request) or ((gateway_fine(request) or gateway_blamed(request)) and two_vms_talk(request))
                   ) and route_answers
        keeps_its_route = route_answers and (not wants_kb(request) or sweep_beats_kb(request) or two_vms)
        asks_for_rows = route_answers and (sweep_beats_kb(request) or two_vms)
        # "KB 84200" names an article that is not loaded: a miss, never a
        # line of the open page that happens to mention it (2026-10-13).
        names_other = bool(kb.article_number_in(request)) and not kb.article_id_in(request)
        # "더 자세히": read on from the article answered last.
        if (not keeps_its_route and not names_other and asks_for_more(request)
                and not kb.article_id_in(request) and self._kb_article):
            more = kb.article(self._kb_article, request, max_chars=budget, lean=True)
            if more is not None:
                self._remember_kb(self._kb_article, more.pop("_continue", None))
                return more
        # A section name or a line of the document being read. Not a sentence that names a page by its number: its title words
        # picked the open document's own section -- the neighbouring release notes, the page being read -- instead of the page
        # (#482 admin QA, F2).
        names_a_page = bool(kb.page_ref_in(request, self._kb_article))
        if self._kb_article and not keeps_its_route and not names_other and not names_a_page:
            at = kb.section_named(self._kb_article, request)
            if at is None:
                at = kb.within_document(self._kb_article, request)
            if at is not None:
                opened = kb.continue_from({"kb_id": self._kb_article, "pos": at, "offset": 0},
                                          max_chars=budget, lean=True, opening=True,
                                          request=request)
                if opened is not None:
                    self._remember_kb(self._kb_article, opened.pop("_continue", None))
                    opened.pop("_article", None)
                    return opened
        quoted = bool(self._kb_article) and not names_other and kb.quotes_previous(request, self._kb_article)
        # A route answers a sentence that asks for rows of this environment, even when a document
        # word is in it. The old `pinned` governed reading on inside an open article; the document
        # answer below was reached on wants_kb alone, so #185's nsx half never took effect and the
        # customer's "NSX-T 4.2.2 및 4.2.3 업그레이드 시 기반 OS인 Ubuntu 버전 문의" (sweep K) still came
        # back as "문서에서 찾지 못했습니다" instead of the node OS table (found by the KB-loaded
        # baseline, scripts/routing-regress/kb_line.py, 2026-11-02). A sentence that names a document
        # outright -- by number, by page, by title -- still gets it.
        # The Edge deploy history is not a node or a cluster row: "Edge 노드 배포 실패 이력 알려줘" got the transport node table
        # ("6대 중 2대가 해당", read as two failures) with KB 414456 as its chip (#656 N-20, R684-5). Only where the history
        # answer is given (the Edge articles loaded), and only when the records are named: "최근 배포 실패한 Edge 노드 보여줘"
        # asks for the nodes (#762 review). Elsewhere the route answers as before.
        edge_history = (asks_for_rows and asks_edge_deploy_history(request) and names_edge_deploy_records(request)
                        and kb.edge_deploy_history(request) is not None)
        if asks_for_rows and not quoted and not kb.names_a_document(request) and not edge_history:
            log.info("kb: %r asks for rows; its route answers instead of the documents", request)
            return None
        # "Edge 배포 불가" / "Edge 재배포가 안 됩니다" carry no document word, but the Edge deploy-failure catalog is
        # their answer as much as "Edge 배포 실패"'s: without this they fell to no_match (R671-1).
        if not (quoted or wants_kb(request) or kb.names_a_document(request) or asks_edge_deploy_failure(request)
                or asks_edge_deploy_history(request)):
            # No document signal. When no pinned route answers the sentence
            # either, the alternative is "이 질문은 NSX 서버가 답하는 항목에
            # 없습니다" -- so a document that matches it clearly is the
            # better answer ("VCF 9 새로 배포했는데 엣지와 호스트 사이 터널이
            # 안 떠", 2026-10-12). Clearly: three times the floor, so a
            # marginal hit still yields to the list of askable things.
            if match_route(request) is not None:
                return None
            hits = kb.search(request, limit=1)
            if not hits or hits[0][1] < 3 * float(getattr(self.config, "kb_min_score", 12.0)):
                return None
            log.info("kb: no route for %r; strong document match (%.1f) answers it",
                     request, hits[0][1])
        # An article asked for by number that is not loaded is a miss, never
        # the nearest other article (2026-10-12).
        named = kb.article_number_in(request)
        if named and not kb.article_id_in(request):
            answered = None
        else:
            answered = kb.answer(request, limit=1, max_chars=budget, lean=True,
                                 must_carry=request if quoted else "", near=self._kb_article)
        if answered is not None and not named \
                and getattr(self.config, "kb_first", "full") == "digest":
            # The digest first page (NSX_KB_FIRST=digest; admin, 10-26): not for an
            # article asked for by number, which is a request for its content.
            digested = kb.digest(request, answered)
            if digested is not None:
                answered = digested
        if answered is not None:
            rows = answered.get("data") or []
            page = answered.pop("_continue", None)
            article = answered.pop("_article", "") or (rows[0].get("kb_id", "") if rows else "")
            if answered.pop("_forget_article", False):
                # A list of articles (the Edge deploy-failure catalog) is no article being read: "더 자세히" after it
                # opened the KB read before the list (R671-7), the unrelated one the list was there to replace.
                self._kb_article = ""
            self._remember_kb(article, page)
            return answered
        # A how/why question no document answers is still not an inventory
        # question; say so rather than listing something unrelated. A page withheld
        # for never naming the subject asked (kb.withheld) is the same miss: routed
        # on, "NSX Edge syslog 서버 위치 설정 방법" became a transport-node count.
        if match_route(request) is None or kb.withheld:
            # The miss is the last answer: "나머지 보여줘" after it continued the document from before
            # it (QA #66 E5a). No page left, so the rest says the document ended.
            self._remember_kb("", None)
            missed = fresh(KB_NOT_FOUND)
            near = kb.nearest(request)
            if near:
                missed["next"] = near
                missed["note"] = NOTE_NEAR
            return missed
        return None

    def _remember_kb(self, article: str, page: Optional[Dict[str, Any]]) -> None:
        self._kb_article = article or self._kb_article
        self._kb_page = dict(page) if page else {}
        self._last_was_kb = True

    # ------------------------------------------------------------ the conversation ledger (W-779)
    def follow_slot(self) -> Dict[str, Any]:
        """The continuation memory as plain data (turn_context.FOLLOW_FIELDS): what the next "나머지 보여줘" would
        continue. The list's rows are not in it -- its mark, the rows shown and the rows it has. Read past the told
        properties: looking at the memory for the ledger is no read of the call's."""
        held = self.__dict__
        mark, shown, total = self.pages.follow()
        return {"kb_article": _FOLLOW_PLAIN["kb_article"](held.get("_held_kb_article")),
                "kb_page": _FOLLOW_PLAIN["kb_page"](held.get("_held_kb_page")),
                "last_was_kb": _FOLLOW_PLAIN["last_was_kb"](held.get("_held_last_was_kb")),
                "list_id": mark, "list_shown": shown, "list_total": total}

    def follow_read(self) -> None:
        """Read (step 3), at the start of a call: the groups the gateway's box says to read from the ledger are set to
        what the user last saw (turn_context.reading) -- the document being read and where its next page starts; which
        list, and how far. Past the told properties: this is no write of the call's. With no box, or none of this
        server's groups asked for, the memory is left as it is."""
        groups, slot = turn_context.reading()
        if not groups:
            return
        slot = slot or {}
        try:
            if "doc" in groups:
                page = slot.get("kb_page")
                read = {"kb_article": slot.get("kb_article"), "kb_page": page if isinstance(page, dict) else {},
                        "last_was_kb": slot.get("last_was_kb")}
                for name in turn_context.FOLLOW_GROUPS["doc"]:
                    self.__dict__["_held_" + name] = _FOLLOW_PLAIN[name](read[name])
            if "rest" in groups:
                try:
                    shown = int(slot.get("list_shown") or 0)
                except (TypeError, ValueError):
                    shown = 0
                self.pages.read_from(str(slot.get("list_id") or ""), shown)
        except Exception:                       # noqa: BLE001 - the product answers from what it has
            log.debug("turn context: the ledger's values were not read", exc_info=True)

    def _compare_doc(self, method: str) -> None:
        turn_context.compare("doc", method, lambda: turn_context.group_value("doc", self.follow_slot()))

    def _compare_list(self, method: str) -> None:
        """The shadow's line for the remembered list, where "나머지 보여줘" is about to read it. A list older than the
        TTL is no list -- next_page gives nothing for it -- and a ledger row that old is none either. The value is made
        only when the read is one to compare, and inside the comparison's guard: it never fails the answer."""
        turn_context.compare("rest", method,
                             lambda: turn_context.group_value("rest", self.follow_slot()) if self.pages.live() else None,
                             expires_after=self.pages.ttl)

    # ------------------------------------------------------------ routes
    async def _route(self, route: Route, request: str, name: str, select: str,
                     sort: str, top: int, page_rows: int) -> Dict[str, Any]:
        """Read, shape, narrow, page and table one pinned question."""
        given = (name or "").strip()
        # A `name` that only names a KIND is not a name. The model sent
        # name="Tier-0 게이트웨이" for "Tier-0 게이트웨이 상태 보여줘" and the answer became
        # "'Tier-0 게이트웨이' 이름의 Tier-0 게이트웨이(은)는 없습니다" over an environment that
        # has one (159 demo rehearsal, 2026-11-03) -- the false "없음" rule 1 forbids.
        # The severity guard below is the same idea, found first for alarms.
        if given and is_kind_not_name(given):
            given = ""
        name = given or name_in_sentence(request)
        unfold, self._unfold = self._unfold, None
        skipped = ""                      # "(구성도에 그린 5개 제외)" when unfolding a box
        # "non-critical 알람" is a severity, not a node -- also when the model
        # put "critical" in `name` (QA 2026-10-15).
        if route.key == "alarms" and re.fullmatch(
                r"(?:non-)?(?:critical|high|medium|low)(?:-(?:severity|priority|level))?", name.lower()):
            name = ""
        if name and leftout.condition_word(route.key, request, name):
            given = name = ""                # name="DHCP" of "DHCP 설정된 세그먼트": "'DHCP' 이름의 세그먼트는 없습니다"
        secure = asked_short.security_alarms(request) if route.key == "alarms" else None
        if secure is not None and secure.word.fullmatch(name):
            given = name = ""
        of_rules = route.key == "security_rules" and bool(ruleuse.asks_hits(request) or ruleuse.asks_port(request))
        if of_rules:
            name = "" if re.fullmatch(r"(?:(?:tcp|udp)\W*)?\d+\W*(?:번|포트|port|tcp|udp|\s)*", name, re.I) else name
            name = name or ruleuse.policy_said(request)
        if route.key != "dfw_between":
            self._pair = []                  # another subject: a later bare "DFW 룰" is not about those two
        used = {"source": "nsx", "query": route.key, "path": route.path}
        if route.key == "segment_path":
            return await self._segment_path(route, request, name, used, page_rows)
        if route.key == "nsx_overview":
            return await self._overview(route, request, used)
        if route.key == "edge_ha":
            return await self._edge_ha(route, request, name, used)
        # "seg-web 빼고 세그먼트 목록": the one name of the sentence is what is NOT asked for (leftout.py).
        out_of = leftout.read(request) if route.key in leftout.ROUTES else None
        if out_of is not None and given and given.lower() not in [n.lower() for n in out_of.names]:
            out_of = None                                  # the model asks for another object by name
        too, rest = leftout.also(request) if route.key in leftout.ROUTES and route.key not in ("security_rules", "group_members") else ([], "")
        if given and given.lower() not in [n.lower() for n in too]:
            too = []
        if too:
            name = ""
        rest = out_of.rest if out_of is not None else rest if too else ""
        if rest and route.key in ("tier0s", "tier1s", "gateways") and re.search(r"정책|방화벽|polic|firewall", rest, re.I):
            # "Policy_Default_Infra-tier1-t1-avi 빼고 게이트웨이 방화벽 정책": every default policy has a tier in its name.
            route = ROUTE_BY_KEY["gateway_policies"]
            used = {"source": "nsx", "query": route.key, "path": route.path}
        elif rest and route.key in ("tier0s", "tier1s") and not re.search(r"t[01](?![a-z0-9])|tier", rest, re.I):
            # "t0-mgmt 빼고 게이트웨이 목록": the tier was read off the very name that is left out.
            route = ROUTE_BY_KEY["gateways"]
            used = {"source": "nsx", "query": route.key, "path": route.path}
        # "any-any allow 규칙" holds what looks like a name, and names no policy.
        sweep = rulesweep.read(request) if route.key == "security_rules" and not given else None
        if sweep is not None:
            name = ""
        self._read_aside, self._no_rule_count = "", False
        try:
            # Edge CPU picks its nodes from the sentence itself; the rules, the members of the one left out are not asked for,
            # so whose they are is asked back as it is with no name.
            rows, note, headline_extra = await self._rows_for(route, rest if rest and route.key == "edge_status" else request,
                                                              "" if out_of else name)
        except _RouteError as exc:
            return exc.result
        if isinstance(rows, dict):                     # an error from the read
            rows["note"] = ("The NSX request failed. Answer with `suggested_reply` "
                            "when it is there, otherwise tell the user what "
                            "`detail` says; do not try another tool.")
            rows.setdefault("used", used)
            return rows
        total = len(rows)
        unrefined = rows
        matched: Optional[int] = None
        events_said: List[str] = []
        refine_request = request
        kept: Optional[List[Row]] = None
        if out_of is not None and not isinstance(rows, dict):
            kept = await self._without(route, rows, out_of)
        if kept is not None:
            # The conditions are read from the rest: "seg-vlan100 빼고 …" asks for no VLAN segments.
            rows, matched, refine_request, name = kept, len(kept), out_of.rest, ""
            skipped = "" if not out_of.names else f" {', '.join(out_of.names)} {'에 연결된 것은' if out_of.off_gateway else '은(는)'} 뺐습니다."
            if out_of.missing:
                skipped += f" '{', '.join(out_of.missing)}' 이름의 {route.subject}(은)는 없어 빼지 않았습니다."
        if too:
            refine_request = rest
            there = leftout.named(rows, too, route.name_field, short=route.key in ("transport_nodes", "edge_status"))
            still = leftout.named(route.refine(rows, rest) if route.refine else rows, there, route.name_field,
                                  short=route.key in ("transport_nodes", "edge_status"))
            skipped = f" {', '.join(still)} 도 포함한 목록입니다." if still else ""      # not when "VLAN 세그먼트" leaves it out
            if len(there) < len(too):
                skipped += f" '{', '.join(n for n in too if n not in there)}' 이름의 {route.subject}(은)는 없습니다."
        unapplied = ""
        if not name or route.key == "groups" and leftout.address(request) and not _IPV4_NAME.fullmatch(name):
            unapplied = leftout.not_applied(route.key, request)
            skipped += unapplied
        if route.key == "segments" and kept is None and not name:
            if leftout.both_kinds(leftout.one_blank(request)):
                skipped += leftout.kinds_line(rows)
            unsure = [str(r["name"]) for r in rows if r.get("type") == UNSURE_SEGMENT]
            if unsure and re.search(r"vlan|overlay|오버레이", request or "", re.I):
                skipped += (f" 트랜스포트 존의 종류를 읽지 못해 VLAN 인지 오버레이인지 가리지 못한 세그먼트 {len(unsure)}개: "
                            f"{', '.join(unsure[:5])}{' 등' if len(unsure) > 5 else ''}.")
        elif route.key == "tier1s" and kept is None and leftout.no_advertising(request):
            rows = [r for r in rows if not r.get("route_advertisement")]
            matched = len(rows)
            skipped += " 광고하는 경로 종류가 하나도 없는 것만 골랐습니다."
        elif route.key == "ip_pools" and leftout.POOL_USE.search(request or ""):
            if not any("available" in r or "allocated" in r for r in rows):
                skipped += " NSX 가 이 목록에 사용량(남은·할당된 IP 수)을 주지 않아 답하지 못합니다."
        if secure is not None and kept is None and not too:
            of = [r for r in rows if secure.features.search(f"{r.get('feature_id')} {r.get('feature')}")]
            if not of:
                closed_too = asked_short.closed_too(request)
                others = len(rows) if closed_too else len(route.refine(rows, "")) if route.refine else len(rows)
                return {"ok": True, "status": 200, "data": [], "used": used,
                        "headline": asked_short.alarms_of(request) + asked_short.no_security_alarm(secure, others, closed_too),
                        "note": "Reply with `headline` only. Do not say that no intrusion was detected: that is not read.",
                        "next": ["열린 알람 보여줘"]}
            rows = unrefined = of
            matched = len(of)
            skipped = f" {secure.label} 기능의 알람만 골랐습니다."
        if route.key == "alarms":
            certs, without_certs = leftout.certificate_alarms(request)
            if certs:
                of = [r for r in rows if leftout.of_certificates(r) == (certs == "only")]
                refine_request, matched = without_certs, len(of) if len(of) < len(rows) else None
                rows = of
                skipped = " 인증서 알람만 골랐습니다." if certs == "only" else " 인증서 알람은 뺐습니다."
                if re.fullmatch(r"\s*(?:인증서|certificates?)(?:\s*(?:알람|alarms?))?\s*", name, re.I):
                    name = ""
            # The alarm's own name is not a severity word ("… Very High 알람"), #656 N-23.
            events_said, refine_request = _alarm_events_said(rows, refine_request)
        if route.refine is not None and not (route.key == "segments" and name and _VLAN_OF.search(request)
                                             and sum(str(r.get("name", "")).lower() == name.lower() for r in rows) == 1) and not (
                route.key == "services" and name and not service_turned_down(request)):        # a named one may be a built-in
            narrowed = route.refine(rows, refine_request)
            if len(narrowed) != len(rows):
                if route.key == "services" and not any(r.get("default") for r in narrowed):
                    skipped = (f" NSX 기본 제공 {sum(1 for r in rows if r.get('default'))}개는 뺐습니다"
                               "(\"전체 서비스 목록\" 으로 물으면 함께 보여 줍니다).")
                matched = len(narrowed)
                rows = narrowed
        if route.key == "segments" and kept is None:
            said = leftout.address(request)
            if said and (not name or name == said):
                # "10.1.0.5 는 어느 세그먼트야?" was the whole list, the address not mentioned.
                rows, blank = leftout.holding(rows, said)
                name, matched = "", len(rows)
                skipped = (f" {said} 이(가) 속하는 서브넷으로 골랐습니다."
                           + (f" 서브넷이 NSX 에 없는 세그먼트 {blank}개(VLAN 등)는 판단할 수 없습니다." if blank else ""))
                if not rows:
                    return {"ok": True, "status": 200, "data": [], "used": used,
                            "headline": f"{said} 이(가) 속하는 서브넷의 세그먼트를 찾지 못했습니다(전체 {total}개를 봄)."
                                        + (f" 서브넷이 NSX 에 없는 세그먼트 {blank}개(VLAN 등)는 판단할 수 없습니다." if blank else ""),
                            "note": "Reply with `headline` only and offer the items in `next`.",
                            "next": ["세그먼트 목록 보여줘"]}
        # licenses: one licence set for the whole manager cluster and no name
        # column -- a name filtered every row out (QA on #52 H1).
        # lb_config: a name can be a pool's as well as a virtual server's, so
        # the reader matches it against both (sweep H).
        # nsx_backup: the rows are the settings of the one manager cluster, with no name column; "ks-nsx9-mgr 백업 주기"
        # named the manager and answered "'ks-nsx9-mgr' 이름의 백업 항목(은)는 없습니다" over a backup that is there (QA, #453).
        # nsx_ntp: "ks-nsx9-mgr NTP 서버" names the manager cluster, not one node of it ("ks-nsx9-mgr-01"), #553.
        if name and route.key not in ("security_rules", "group_members", "edge_cluster_members", "dfw_between",
                                      "licenses", "lb_config", "nsx_backup", "nsx_ntp", "edge_ntp",
                                      "tier0_uplinks", "edge_drops", "bgp_neighbors") \
                and not (route.key == "nsx_tunnels" and getattr(self, "_tunnel_picked", False)):
            # nsx_tunnels with a node picked by its label (#830 N-31): the rows are that node's; filtering them again by
            # `name` by another rule left the first line over rows it did not describe (review R840r3-2).
            # dfw_between consumes the names itself (the two VMs); filtering
            # its RULE rows by a VM name answered "'bvx-mcp' 이름의 규칙은
            # 없습니다" whenever the model lifted a VM into `name` (157, 2026-10-20).
            field = route.name_field
            picked: List[Row] = []
            if route.key == "segments" and _ON_GATEWAY.search(request or ""):
                # "<gateway> 에 연결된 세그먼트" names the gateway, not a
                # segment: matched on `name` it answered with no segments.
                picked = await self._segments_on_gateway(rows, name, request)
                field = "gateway" if picked else field
                if picked and unfold and unfold[1] and str(name).lower() == unfold[0].lower():
                    drawn = {d.lower() for d in unfold[1]}
                    picked = [r for r in picked if str(r.get("name", "")).lower() not in drawn]
                    skipped = f" (구성도에 그린 {len(drawn)}개 제외)"
            elif route.key in ("alarms", "alarm_definitions"):
                # Alarms have no name column; "edge-03 알람", "edge_tunnel_down
                # 알람" are the node or the event (always "없습니다" before).
                picked = _alarms_named(rows, name)
            if not picked:
                picked = filter_by_name(rows, name, field)
            if picked and route.path == "GATEWAYS_SEGMENTS":
                # A named gateway in "X 게이트웨이와 세그먼트" means what hangs
                # off it, all the way down (Tier-0 -> Tier-1 -> segments);
                # "세그먼트 0개" read as "it has none" (QA 2026-10-15).
                gws = {str(r.get("name", "")).lower() for r in picked if r.get("kind") != "세그먼트"}
                while True:
                    more = [r for r in rows if r not in picked
                            and str(r.get("connected_to", "")).lower() in gws]
                    if not more:
                        break
                    picked += more
                    gws |= {str(r.get("name", "")).lower() for r in more if r.get("kind") != "세그먼트"}
                if route.key == "topology":
                    # A picture of one object shows where it hangs: the
                    # named Tier-1's Tier-0, the named segment's gateway and
                    # its Tier-0 (BACKLOG #103).
                    by_name = {str(r.get("name", "")).lower(): r for r in rows}
                    parents = [str(r.get("connected_to", "") or "").lower() for r in picked]
                    while parents:
                        up = by_name.get(parents.pop())
                        if up is not None and up not in picked:
                            picked.append(up)
                            parents.append(str(up.get("connected_to", "") or "").lower())
            if not picked:
                # The name can exist and still fail the sentence's condition
                # ("VLAN 세그먼트 web" where web is overlay); "없습니다" there
                # denied an object that is there (QA 2026-10-15).
                # Alarms have no name column: look where the alarm name filter looks.
                there = ([] if unrefined is rows else _alarms_named(unrefined, name)
                         if route.key == "alarms" else filter_by_name(unrefined, name, field))
                as_node = ""
                if route.key == "cluster_status" and asked_short.state_of_node(request, name):
                    # "esx08 nsx 상태": the host's own state is in the transport nodes, by the question that asks for it.
                    out = await self._route(ROUTE_BY_KEY["transport_nodes"], f"{name} 트랜스포트 노드 상태", name, select, sort, top, page_rows)
                    if out.get("ok") and out.get("data"):
                        out["headline"] = f"'{name}' 은(는) NSX 매니저가 아니라 트랜스포트 노드라 그 상태로 답합니다. {out.get('headline', '')}"
                        return out
                    as_node = (" 같은 이름의 트랜스포트 노드(호스트·엣지)도 없습니다." if out.get("ok") else
                               f" 트랜스포트 노드(호스트·엣지)인지는 읽지 못했습니다 — '{name} 트랜스포트 노드 상태' 로 다시 물어보세요.")
                vm_asked = "" if there else _vm_rules_headline(request, name, route.key)
                headline = vm_asked or (f"'{name}' {route.subject}(은)는 있지만 질문의 조건에 맞지 않습니다 "
                            f"(조건 없이 {len(there)}{route.unit})." if there
                            else f"'{name}' 이름의 {route.subject}(은)는 없습니다.{as_node}")
                if route.key == "alarms":
                    headline = asked_short.alarms_of(request) + headline
                # Not the topology route: a vCenter object asked for a picture is handed to vcenter_query just below.
                vc_object = "" if there or route.key == "topology" else _vc_object_headline(name, route.subject)
                if vc_object:
                    listing = f"{route.subject} 목록 보여줘"
                    return {"ok": True, "status": 200, "data": [], "used": used, "resolved_name": name,
                            "headline": vc_object,
                            "note": ("The name is a vCenter managed-object id, not an NSX object's name. Reply with "
                                     "`headline` only and offer the items in `next`; do not try the id again as a name."),
                            "next": ["세그먼트 목록 보여줘"] + ([listing] if listing != "세그먼트 목록 보여줘" else [])}
                if route.key == "topology" and not there and not _NSX_NAME.search(f"{name} {request}".lower()):
                    # A name no gateway or segment carries, asked for a
                    # picture: most likely a cluster, host or VM -- the
                    # vSphere chart (QA #14 M1, "이중 안전", 2026-10-20).
                    return {
                        "ok": True, "status": 200, "data": [], "used": used,
                        "error": "not_available_yet", "topic": "vsphere-topology",
                        "redirect": "other_tool", "other_tool": "vcenter_query",
                        "fallback_reply": headline + " vSphere 의 클러스터·호스트·VM 이면 vcenter_query 가 구성도를 그립니다.",
                        "note": ("This is NOT the answer: no NSX gateway or segment has this name. "
                                 "If vcenter_query exists in this agent, call it with the user's "
                                 "sentence unchanged (a cluster, host or VM chart) and answer from "
                                 "that; only if it does not, reply with `fallback_reply`."),
                    }
                return {
                    "ok": True, "status": 200, "data": [], "used": used,
                    "resolved_name": name,
                    "headline": headline,
                    "note": (("The object exists but fails the question's condition. "
                              if there else "No object by that name. ")
                             + "Reply with `headline` only and offer the items in `next`."),
                    "next": [f"{route.subject} 목록 보여줘"],
                }
            rows = picked
            matched = len(rows)
        if events_said and rows:
            # The event the sentence names narrows as a `name` would -- the model does not always lift it into `name`
            # (#656 N-23). On top of a node name: "nsx-mgr-01 에서 발생한 <event> 알람" is that event on that node.
            of_event = [r for r in rows if _alarm_key(r.get("event")) in events_said
                        or _alarm_key(r.get("event_id")) in events_said]
            if len(of_event) != len(rows):
                rows = of_event
                matched = len(rows)
        if route.key == "topology" and rows:
            drawn = self._topology(route, request, name, rows, used, matched)
            if drawn is not None:
                return drawn
            # Even the bare chart is over the cap: the table says so and
            # answers instead.
            headline_extra = _gateways_segments_headline(rows, len(rows)) + " 그림은 응답 상한을 넘어 표로 답합니다."
        default = route.sort_default
        if route.key == "alarms" and _LOW_FIRST.search(request or ""):
            default = "severity desc"          # rank order: LOW last -> reversed
        by = ((sort or default).split() or [""])[0]
        all_read = route.key == "gateway_policies" and (
            by == "applied_to" or (by == "rules" and any(r["rules"] == "-" for r in rows)))
        if all_read:
            # The order itself needs what is on the rules of every policy.
            self._read_aside = await self._gateways_of_policies(route, rows)
        rows = apply_sort_top(rows, sort or default, top)
        columns = self._columns(route, select, rows)
        if route.key == "ip_pools" and not select and not leftout.POOL_USE.search(request or ""):
            columns = [c for c in columns if c not in ("available", "allocated", "total")]
        detail_chip = detail_said = ""
        if route.key == "alarms" and not select and rows and (
                _ALARM_DETAIL.search(request or "") or ((events_said or name) and _ALARM_ACTION.search(request or ""))):
            if not any(r.get("description") or r.get("recommended_action") for r in rows):
                # An older manager, or an alarm type with no text: the table as before, and the reason -- an empty
                # card would look like a description that says nothing.
                detail_said = " NSX API 가 이 알람의 설명·권장 조치 문구를 주지 않아 표만 보여줍니다."
            else:
                card = self._alarm_detail(rows, columns, used, name) if len(rows) <= _DETAIL_ALARMS else None
                if card is not None:
                    return card
                # Too many (or too long) for cards: the table as before, and one question that does narrow to cards --
                # offered only when it would (a chip that returns this same table is a loop).
                detail_said = f" 설명·권장 조치는 알람을 {_DETAIL_ALARMS}건 이하로 좁혀 물으면 나옵니다."
                # The chip must come back to this route: "edge-02 에서 발생한 Edge Datapath CPU Very High 알람 상세"
                # went to edge_status on the CPU word (R713-3). The first alarm, in severity order, whose chip does.
                seen = set()
                for first in rows:
                    pair = (first.get("node"), first.get("event"))
                    if pair in seen:
                        continue
                    seen.add(pair)
                    same = [r for r in rows if (r.get("node"), r.get("event")) == pair]
                    chip = f"{first.get('node')} 에서 발생한 {first.get('event')} 알람 상세 보여줘"
                    picked = match_route(chip)
                    if (len(same) <= _DETAIL_ALARMS and len(same) < len(rows) and first.get("node")
                            and _alarm_key(first.get("event")).count("_") >= 1
                            and picked is not None and picked.key == "alarms"):
                        detail_chip = chip
                        break
        # A cause question needs the alarm's own words; the event name alone
        # does not say why (QA 2026-10-15).
        if (route.key == "alarms" and not select and "summary" not in columns
                and _WHY.search(request or "")):
            # Next to the event, not last: the table drops columns from the
            # right, and a long summary went first (QA 2026-10-15).
            # After the node: "which edge" matters as much as "why".
            after = "node" if "node" in columns else "event"
            columns.insert(columns.index(after) + 1 if after in columns else len(columns), "summary")
            # Fewer rows, each with its cause; "나머지 보여줘" pages on. An
            # example question to narrow by went in loops on real display
            # names (QA 2026-10-15).
            page_rows = min(page_rows, _CAUSE_ROWS)
        page = rows[:page_rows]
        if route.key in ("edge_ntp", "nsx_health", "nsx_tunnels"):
            # At most EDGE_NTP_MAX rows, all of them on the one page: a second page would count the read rows as all the
            # Edges ("전체 8대 중 6~8번째" with 10 Edges, R811-8). The health summary is one table of its parts, and the
            # tunnel table's headline counts every node read: a page of it would sit under totals of all (#765 N-24).
            page = rows
        if route.key == "gateway_policies" and not all_read:
            self._read_aside = await self._gateways_of_policies(route, page)
        if self._no_rule_count and "rules" in columns and any(r.get("rules") == "-" for r in page):
            self._read_aside += " 이 NSX 는 정책 목록에 규칙 수를 함께 주지 않아(HTTP 400) rules 를 \"-\" 로 적었습니다."
        if route.path == "GATEWAYS_SEGMENTS":
            # Counted from the rows actually answered: with a name filter the
            # table had 1 row under "게이트웨이 3개 ... 세그먼트 62개" (QA 2026-10-15).
            headline_extra = _gateways_segments_headline(rows, len(page))
        envelope: Dict[str, Any] = {
            "ok": True, "status": 200, "used": used,
            "note": note or NOTE_LIST,
            "_matched": matched, "_unit": route.unit,
            "_follow": FOLLOW_UPS.get(route.key, []),
        }
        if "summary" in columns:
            envelope["_page_rows"] = page_rows
        if name:
            envelope["resolved_name"] = name
        # First in the headline: a small model copies the first sentence, and "전체 1개입니다" alone answered
        # "Reflexive-NAT 설정된 T0 있어?" as yes (#656 N-12).
        lead = (NAT_NOT_IN_TABLE.format(subject=route.subject)
                if route.key in ("tier0s", "tier1s", "gateways", "gateways_segments") and nat_asked(request) else "")
        if route.key == "alarms":
            lead = asked_short.alarms_of(request) + (f"{secure.not_read} 아래는 NSX 알람입니다. " if secure is not None and secure.not_read else "")
        if headline_extra:
            envelope["headline"] = headline_extra + (" ·" + skipped if kept is not None and skipped
                                                     else " ·" + unapplied if route.key == "groups" and unapplied else "")
            if (route.key == "licenses" or sweep is not None or of_rules) and len(page) < len(rows):
                # 40 licences, 15 rows and the headline said "40개" only (review on #52 M3).
                envelope["headline"] = headline_extra.rstrip() + f" 표에는 1~{len(page)}번째."
        else:
            envelope["headline"] = korean_headline(total, matched, len(page), route.unit) + skipped
        envelope["headline"] = lead + envelope["headline"]
        envelope["headline"] += detail_said + self._read_aside
        if route.key == "alarms":
            self.alarms_shown = ([(str(r.get("node") or ""), str(r.get("event") or "")) for r in page], time.time())
        if route.key == "segments" and not name:
            envelope["headline"] += asked_short.there_note(request)
        if len(page) < len(rows):
            envelope["more"] = "yes"
        else:
            envelope.pop("more", None)
        follow = list(self._chips.pop(route.key, None) or FOLLOW_UPS.get(route.key, []))
        ops_offer = getattr(self, "_ops_offer", "")
        if ops_offer:
            follow.insert(0, ops_offer)
            self._ops_offer = ""
        lb_guide = getattr(self, "_lb_guide", "")
        if lb_guide:
            # The session table's last line (the narrower question to ask); said once, for this answer only.
            envelope["guide"] = lb_guide
            self._lb_guide = ""
        envelope["next"] = (["나머지 보여줘"] if len(page) < len(rows) else []) \
            + ([detail_chip] if detail_chip else []) \
            + [q for q in follow if (q != request.strip() if getattr(self, "_tunnel_asked", False)
                                     else q.lower() != request.strip().lower())][:4 if getattr(self, "_tunnel_asked", False) else 2]
        if getattr(self, "_tunnel_asked", False):
            self._tunnel_asked = False
            # The ask-back of several nodes (#830 N-31): the chips are the answer, one per node.
            envelope["note"] = ("Several transport nodes match the name. Write `headline`, then offer `next` as the "
                                "choices; no tunnel state is given here, so do not say any node is up or down.")
            # A question back: its chips are the choices, kept even when one differs from the sentence only in case.
            envelope["used"] = dict(envelope.get("used") or {}, view="question")
        # A symptom sentence ("트랜스포트 노드 상태가 Unknown 이고 터널이 안 떠")
        # reads as a live check because of "상태", and the live table is a
        # fair first answer -- but the troubleshooting article is what the
        # user came for. Offer it as the next question when the documents
        # hold one; the line carries the KB number, so asking it routes to
        # the documents. Only for sentences that describe a problem: a plain
        # list question must not drag in a document.
        # Not under a firewall check: its next questions are the policy and
        # group lists; the nearest document was "Export and Apply Kubernetes
        # Network Policies" (159, issue #33).
        if (self.kb is not None and self.kb.available() and _PROBLEM.search(request or "")
                and route.key != "dfw_between"):
            for line in self.kb.nearest(request, limit=1):
                if line not in envelope["next"]:
                    envelope["next"] = (envelope["next"] + [line])[:3]
        # The member table of an LB (one row a pool member): the pool, the member, its state and the virtual servers
        # that use it are the answer; the rows are cut before those columns are (A, #739 follow-up). Remembered, so
        # "나머지 보여줘" cuts the next pages the same way (#745 Q745-1).
        keep = (LB_SESSION_KEEP if "sessions(현재)" in columns else LB_MEMBER_KEEP) \
            if route.key == "lb_config" and "member" in columns else \
            _lb_keep(request, columns) if route.key == "lb_config" and not select else \
            {"tier0_uplinks": uplinks.UPLINK_KEEP, "edge_drops": uplinks.DROP_KEEP,
             "security_policies": () if select else POLICY_KEEP,
             "gateway_policies": () if select else POLICY_KEEP}.get(route.key, ())
        if len(page) < len(rows):
            self.pages.remember(columns, rows, len(page), envelope, keep=keep)
        else:
            self.pages.remember(columns, rows, len(rows), envelope, keep=keep)
        self._last_was_kb = False
        if not rows:
            out = dict(envelope)
            out["data"] = []
            if headline_extra:
                out["headline"] = headline_extra
            elif total and route.key == "alarms":
                out["headline"] = _alarms_zero_headline(unrefined, request)
            elif total and route.key == "tier1s" and leftout.no_advertising(request):
                out["headline"] = f"라우트 광고가 모두 꺼진 Tier-1 게이트웨이는 0개입니다 — 전체 {total}개가 경로 종류를 하나 이상 광고합니다."
            elif total:
                # The sentence's condition removed every row; "없습니다" read as
                # "there are none" while the list itself had rows (lab QA).
                out["headline"] = (f"조건에 맞는 {route.subject} 0{route.unit} "
                                   f"(조건 없이 전체 {total}{route.unit}). "
                                   "조건을 빼고 다시 물어보면 전체를 볼 수 있습니다.")
            else:
                out["headline"] = f"해당하는 {route.subject}(이)가 없습니다."
            if lead:
                out["headline"] = lead + out["headline"]
            out["note"] = "No rows matched. Reply with `headline` only."
            return self._strip(out)
        if route.key == "nsx_tunnels":
            # Fitted by the tunnel table's own ladder (R818-1): the generic cut sheds the value columns from the right.
            # Every row read is remembered, so "나머지 보여줘" is the end of the list, never a page under totals of all.
            out = fit_tunnels(columns, rows, envelope, self.config.max_response_chars, wire_len)
            shown = self._table_rows(out) or 0
            if shown < sum(1 for r in rows if r["_kind"] != TUNNEL_UP):
                # Abnormal or unread nodes the cap left out of the table (a TEP VLAN or MTU fault puts every host's
                # tunnels down at once): "나머지 보여줘" goes on from the first one left out, with the tunnel values kept
                # as the first page kept them. Remembering the list as read to its end made "나머지" say "목록의 끝"
                # with 17 abnormal nodes never named (R818b-2). The shown rows are a prefix of the ordered rows:
                # fit_tunnels folds every UP row before it drops an unread or abnormal one, and drops from the end.
                cap = self.config.max_response_chars
                others = [q for q in (out.get("next") or []) if q != "나머지 보여줘"]

                def sized(o: Dict[str, Any]) -> int:
                    # Measured as it goes out: the private keys _strip takes off are not on the wire.
                    return wire_len(self._strip(dict(o)))
                for chips in (["나머지 보여줘"] + others, ["나머지 보여줘"], others):
                    # The chip is offered only where it fits; the memory is right either way ("나머지 보여줘" typed).
                    out["next"] = chips
                    if sized(out) <= cap:
                        break
                # The later pages read the envelope: at a narrow cap the short column guide the first page needed goes
                # with it, or a later page at the same cap sheds up/down/bfd (#849 N-30 at 1000).
                # Only at the narrow caps that need it: at 1500 and 2800 a later page has room for the column guide
                # (review R927 P3-1).
                kept = (dict(envelope, note=out["note"])
                        if str(out.get("note") or "").startswith(TUNNEL_SHORT_NOTE) and cap < 1500 else envelope)
                self.pages.remember(columns, rows, shown, kept, keep=TUNNEL_KEEP)
            elif "나머지 보여줘" in (out.get("next") or []):
                out["next"] = [q for q in out["next"] if q != "나머지 보여줘"]
            return self._strip(out)
        out = self._table_keeping_summary(columns, page, len(rows), envelope, keep=keep)
        self._rest_starts_after_the_rows_shown(out, columns, rows, len(page), envelope, keep=keep, total=total)
        return self._strip(out)

    @staticmethod
    def _table_rows(out: Dict[str, Any]) -> Optional[int]:
        """The rows the answer's table shows, or None when it has no table. Split on "\n" alone, the way markdown_table
        joins them: splitlines() also cuts at "\r" and the like, which a cell may hold (#745 Q745-6)."""
        data = out.get("data") if isinstance(out.get("data"), dict) else {}
        table = str(data.get("table") or "")
        return max(0, len(table.split("\n")) - 2) if table else None

    def _rest_starts_after_the_rows_shown(self, out: Dict[str, Any], columns: List[str], rows: Optional[List[Row]],
                                          paged: int, envelope: Dict[str, Any], keep: Sequence[str] = (),
                                          total: int = 0, start: int = 0) -> None:
        """The table is cut to the wire cap after the page was chosen; "나머지 보여줘" starts after the rows the
        table really shows, not after the page, so no row falls between the two. `rows`: the whole answer on a first
        page (remembered again from the new offset), None on a later page (the memory only moves back)."""
        shown = self._table_rows(out)
        if shown is None or shown >= paged:
            return
        if (envelope.get("used") or {}).get("query") == "edge_ntp":
            # The rows are the first EDGE_NTP_MAX Edges only, so a next page would count them as the whole ("전체 8대 중
            # 6~8번째" with 10 Edges, R811-8). No continuation is offered and the headline names the nodes read but cut.
            # The rows stay remembered as read to their end: "나머지 보여줘" is then the ordinary end of the list, as after
            # an uncut table. Remembering nothing made it a hand-over, and the gateway continued an older vCenter list
            # ("전체 188대 중 16~30번째", R811b-1).
            self.pages.remember(columns, rows or [], len(rows or []), envelope, keep=keep)
            cut = [str(r.get("node", "")) for r in (rows or [])[shown:]]
            head = str(out.get("headline") or "") + f" 응답 상한 때문에 표에는 읽은 {paged}대 중 {shown}대만 적음"
            named = head + (" — 표에 없는 읽은 노드: " + ", ".join(cut[:3]) + (f" 외 {len(cut) - 3}대" if len(cut) > 3 else "")
                            if cut else "") + "."
            out.pop("more", None)
            out["headline"] = named
            if wire_len(out) > self.config.max_response_chars:
                # The names do not fit beside the rows the cap left: the count is said, the names are not.
                out["headline"] = head + "."
            if wire_len(out) > self.config.max_response_chars:
                # One row of long server names at a small cap (1200, R811 fakes): the offset sentence goes last.
                out["headline"] = out["headline"].replace(" 시각 오차는 이 API 에 없습니다(추정하지 않음).", "")
            return
        if rows is None:
            self.pages.move_to(start + shown)
        else:
            self.pages.remember(columns, rows, start + shown, envelope, keep=keep)
        # The headline said the page; it says the rows the table shows ("전체 60개 중 12~26번째" over 11 rows, Q745-3).
        unit, matched = envelope.get("_unit", "개"), envelope.get("_matched")
        subject = _list_subject(envelope, columns)
        old = korean_headline(total, matched, paged, unit, start=start, subject=subject) if total else ""
        head = str(out.get("headline") or "")
        if old and head.startswith(old):
            out["headline"] = korean_headline(total, matched, shown, unit, start=start, subject=subject) + head[len(old):]
        out["more"] = "yes"
        if "나머지 보여줘" not in (out.get("next") or []):
            out["next"] = ["나머지 보여줘"] + list(out.get("next") or [])[:1]

    _NUMBERED = re.compile(r"(?<![0-9])(\d{1,2})\s*번(?:째)?(?![0-9])|([①-⑳])")
    _BARE_POINT = re.compile(r"^\s*(?:(?:\d{1,2}\s*번(?:째)?|[①-⑳])\s*(?:은|는|이|가|의|을|를)?\s*"
                             r"(?:정보|상세|내용|뭐야|뭐지|알려줘|보여줘|설명해줘|은뭐야|는뭐야)?\s*\??\s*)$")

    _POINTS_AT_CHART = re.compile(r"(?<![0-9A-Za-z-])\d{1,2}\s*번(?:째)?\s*(?:은|는|이|가|을|를|의)?\s*(?:펼쳐|펼치|토폴로지|구성도|정보|상세)")

    def _chart_folds(self) -> List[Tuple[int, str]]:
        """The folded "세그먼트 ×N" boxes of the live chart as (number, gateway)."""
        if not self._chart_legend or time.time() - self._chart_at > float(self.config.turn_memory_ttl):
            return []
        return [(i, name) for i, (k, name) in enumerate(self._chart_legend, start=1) if k == "fold"]

    def _chart_pick(self, request: str) -> Optional[Tuple[str, str]]:
        """"2번 토폴로지" after a chart: the sentence with ② replaced by its
        name, and that name. A bare "2번" / "3번 정보" becomes the object's
        own question: a gateway's topology, a segment's row.

        Returns:
            (request, name) or None when no chart is remembered (10 minutes),
            the sentence points at nothing, or the number is not on it.
        """
        if not self._chart_legend or time.time() - self._chart_at > float(self.config.turn_memory_ttl):
            return None
        m = self._NUMBERED.search(request or "")
        if not m:
            folds = [i for i, (k, _) in enumerate(self._chart_legend, start=1) if k == "fold"]
            if len(folds) == 1 and re.search(r"접힌|접은|숨[겨은]|펼쳐|나머지\s*세그먼트|세그먼트\s*×", (request or "").lower()):
                index = folds[0]
            else:
                return None
        else:
            index = int(m.group(1)) if m.group(1) else (_CIRCLED_INDEX.get(m.group(2)) or 0)
        if not 0 < index <= len(self._chart_legend):
            return None
        kind, name = self._chart_legend[index - 1]
        unfold = bool(re.search(r"펼[쳐치]|접힌|숨[겨은]", request or ""))
        if kind == "fold" or (unfold and kind in ("Tier-0", "Tier-1")):
            # "9번 펼쳐줘" on a "세그먼트 ×N" box: the segments on that gateway
            # without the ones the chart drew by name -- they sit just above
            # the box in reading order -- so "×4" unfolds to 4 (a group with
            # no gateway is the whole segment list). "2번 펼쳐줘" on a
            # gateway: every segment of it.
            drawn: List[str] = []
            if kind == "fold" and name:
                i = index - 2
                while i >= 0 and self._chart_legend[i][0] == _SEGMENT_KIND:
                    drawn.append(self._chart_legend[i][1])
                    i -= 1
            self._unfold = (name, tuple(drawn)) if name else None
            rewritten = f"{name} 에 연결된 세그먼트 보여줘" if name else "세그먼트 목록 보여줘"
            log.info("topology: %r -> %r (node %d = folded segments of %s)", request, rewritten, index, name or "-")
            return rewritten, ""
        if not name:
            return None
        if self._BARE_POINT.match(request) or unfold:
            # "3번 펼쳐줘" on a segment has nothing folded: its own row,
            # never "<segment> 펼쳐줘" (a no_match).
            rewritten = f"{name} 토폴로지" if kind in ("Tier-0", "Tier-1") else f"{name} 세그먼트 정보"
        else:
            rewritten = (request[:m.start()] + name + request[m.end():]).strip()
        log.info("topology: %r -> %r (node %d = %s %s)", request, rewritten, index, kind, name)
        return rewritten, name

    def _topology(self, route: Route, request: str, name: str, rows: List[Row],
                  used: Dict[str, Any], matched: Optional[int]) -> Optional[Dict[str, Any]]:
        """The topology chart for the rows, or None when it cannot fit the cap
        (or charts are off: NSX_TOPOLOGY_CHART=false answers with the table)."""
        mode = getattr(self.config, "topology_chart", "mermaid")
        if mode is True:
            mode = "mermaid"
        if not mode or mode in (False, "off"):
            return None
        cap = int(self.config.max_response_chars)
        rows = sorted(rows, key=lambda r: ({"Tier-0": 0, "Tier-1": 1}.get(str(r.get("kind")), 2),
                                           str(r.get("name", "")).lower()))
        envelope: Dict[str, Any] = {
            "ok": True, "status": 200, "used": used,
            "headline": (f"NSX 토폴로지 — {name} 가 걸린 자리 (Tier-0 → Tier-1 → 세그먼트)." if name
                         else "NSX 네트워크 토폴로지 (Tier-0 → Tier-1 → 세그먼트)."),
        }
        if name:
            envelope["resolved_name"] = name
        follow = list(FOLLOW_UPS.get(route.key, []))
        envelope["next"] = [q for q in follow if q.lower() != request.strip().lower()][:2]
        table = markdown_table(route.columns, rows)
        out = chart_result(rows, envelope, lambda r: wire_len(r) <= cap, table=table, target=name,
                           mode=mode)
        if out is not None:
            self._chart_legend = list(out.pop("_legend", []) or [])
            self._chart_at = time.time()
            self._chart_is_last = True
            self.pages.remember(route.columns, rows, len(rows), dict(envelope))
            self._last_was_kb = False
        return out

    async def _without(self, route: Route, rows: List[Row], out_of: "leftout.LeftOut") -> Optional[List[Row]]:
        """The rows but for what the sentence leaves out, or None when a name of it is no object's: read as before."""
        if not out_of.off_gateway:
            there = leftout.named(rows, out_of.names, route.name_field, short=route.key in ("transport_nodes", "edge_status"))
            if there or route.key != "segments":
                out_of.missing = [n for n in out_of.names if n not in there]
                out_of.names = there
                return leftout.without(rows, there, route.name_field, short=route.key in ("transport_nodes", "edge_status"))
        gone: List[Any] = []
        for gateway in out_of.names:                       # "t1-prod 빼고 세그먼트 목록": the segments that hang off it
            on_it = await self._segments_on_gateway(rows, gateway, "", exactly=True)
            if not on_it:
                return None
            gone += [r.get("name") for r in on_it]
        out_of.off_gateway = True
        return [r for r in rows if r.get("name") not in gone]

    async def _segments_on_gateway(self, rows: List[Row], name: str, request: str, exactly: bool = False) -> List[Row]:
        """Segments hanging off the named gateway; [] when it names no gateway.

        A segment's `gateway` is the gateway id. Ids made by automation are
        UUIDs, so "T1-Prod 에 연결된 세그먼트" must also match display names.
        A part of a name counts only when the sentence does not call the name
        a segment: "web 세그먼트는 어느 게이트웨이에" is about segment web,
        and "web" is inside "t1-web" (QA 2026-10-15).
        """
        shown: Dict[str, str] = {}
        for path in (f"{POLICY}/infra/tier-0s", f"{POLICY}/infra/tier-1s"):
            got = await self.get_all(path)
            if isinstance(got, list):
                shown.update({str(g.get("id", "")): str(g.get("display_name") or g.get("id", ""))
                              for g in got})
        wanted = name.lower()

        def labels(r):
            gid = str(r.get("gateway", ""))
            return {gid.lower(), shown.get(gid, gid).lower()} - {""}
        # The table shows the gateway's display name, not a UUID id.
        def shown_row(r):
            return dict(r, gateway=shown.get(str(r.get("gateway", "")), r.get("gateway", "")))
        exact = [r for r in rows if wanted in labels(r)]
        if exact:
            return [shown_row(r) for r in exact]
        if exactly:
            return []
        names_segment = re.search(rf"{re.escape(wanted)}\s*(?:세그먼트|segment)", (request or "").lower())
        if names_segment or any(str(r.get("name", "")).lower() == wanted for r in rows):
            return []
        return [shown_row(r) for r in rows if any(wanted in label for label in labels(r))]

    @staticmethod
    def _columns(route: Route, select: str, rows: Sequence[Row]) -> List[str]:
        wanted = [c.strip() for c in (select or "").split(",") if c.strip()]
        have = set().union(*(r.keys() for r in rows)) if rows else set(route.columns)
        chosen = [c for c in wanted if c in have] if wanted else []
        if chosen:
            if route.name_field in have and route.name_field not in chosen:
                chosen.insert(0, route.name_field)
            return chosen
        return [c for c in route.columns if c in have] or list(route.columns)

    def _alarm_detail(self, rows: List[Row], columns: List[str], used: Dict[str, Any],
                      name: str) -> Optional[Dict[str, Any]]:
        """One card per alarm with NSX's own description and recommended action (#656 N-23), or None over the cap.

        The texts are the API's, pasted: nothing is added, and a field the API left empty is said to be empty.
        One alarm over the cap loses the end of its description first and of its recommended action last -- the
        operator acts on the latter (#222) -- each cut marked. Two or three that do not fit whole are not cut:
        the caller answers with the table and the way to narrow.
        """
        cap = int(self.config.max_response_chars)

        def card(r: Row, description: str, action: str) -> str:
            where = str(r.get("node") or "") + (f" ({r.get('node_ip')})" if r.get("node_ip") else "")
            facts = " · ".join(x for x in (str(r.get("severity") or ""), where, str(r.get("last_reported") or ""),
                                           str(r.get("status") or "")) if x)
            lines = [f"### {r.get('event') or r.get('event_id') or '알람'}" + (f" — {facts}" if facts else "")]
            if description:
                lines.append(f"**설명(Description):** {description}")
            elif r.get("summary"):
                # The alarm's one-line summary is another field: shown under its own label, not as the description.
                lines.append(f"**설명(Description):** (NSX API 가 준 설명 없음) · 요약(Summary): {r.get('summary')}")
            else:
                lines.append("**설명(Description):** (NSX API 가 준 설명 없음)")
            lines.append(f"**권장 조치(Recommended Action):** {action or '(NSX API 가 준 권장 조치 없음)'}")
            if r.get("kb_article"):
                lines.append(f"**KB:** {r.get('kb_article')}")
            return "\n\n".join(lines)

        def result(texts: List[Tuple[str, str]], cut: str = "") -> Dict[str, Any]:
            one = rows[0]
            if len(rows) == 1:
                headline = (f"알람 1건의 상세 — {one.get('event') or one.get('event_id')}"
                            f" ({', '.join(x for x in (str(one.get('severity') or ''), str(one.get('node') or '')) if x)})."
                            " 설명과 권장 조치는 NSX 가 준 문구 그대로입니다.")
            else:
                headline = f"알람 {len(rows)}건의 상세. 설명과 권장 조치는 NSX 가 준 문구 그대로입니다."
            out: Dict[str, Any] = {"ok": True, "status": 200, "used": used, "data": [], "note": NOTE_ALARM_DETAIL,
                                   "headline": headline + cut,
                                   "reply": "\n\n".join(card(r, d, a) for r, (d, a) in zip(rows, texts)),
                                   "next": ["열린 알람 보여줘", "트랜스포트 노드 상태 보여줘"]}
            if name:
                out["resolved_name"] = name
            return out

        texts = [(str(r.get("description") or ""), str(r.get("recommended_action") or "")) for r in rows]
        out = result(texts)
        if wire_len(out) > cap:
            if len(rows) > 1:
                return None
            description, action = texts[0]
            for which in ("description", "action"):
                # Shorten by what is over, until it fits or the text is gone; the mark is part of what must fit.
                while wire_len(out) > cap and (description if which == "description" else action):
                    over = wire_len(out) - cap + len(_CUT_MARK)
                    if which == "description":
                        description = description[:max(0, len(description.removesuffix(_CUT_MARK)) - over)].rstrip()
                        description = description + _CUT_MARK if description else ""
                    else:
                        action = action[:max(0, len(action.removesuffix(_CUT_MARK)) - over)].rstrip()
                        action = action + _CUT_MARK if action else ""
                    said = (" 설명은 응답 상한에 맞춰 줄였습니다." if action == texts[0][1]
                            else " 설명과 권장 조치는 응답 상한에 맞춰 줄였습니다.")
                    out = result([(description, action)], said)
            if wire_len(out) > cap:
                return None
        # "나머지 보여줘" after the cards is the end of this list, not the page of the list before it.
        self.pages.remember(columns, rows, len(rows),
                            {"ok": True, "status": 200, "used": used, "note": NOTE_LIST, "_unit": "개",
                             "_follow": FOLLOW_UPS.get("alarms", [])})
        self._last_was_kb = False
        return out

    async def _edge_ha(self, route: Route, request: str, name: str, used: Dict[str, Any]) -> Dict[str, Any]:
        """Edge HA as configured (#656 N-25): cluster members with their state, Tier-0 HA modes, Tier-1 by mode.

        Five reads the overview already makes, one answer. What is NOT read is in the headline: which node is
        Active or Standby now, and whether a failover happened -- the member order and the HA mode say neither.
        A read that fails leaves its part as "읽지 못함"; a refused login or an unreachable manager ends the
        answer like any route's. Over the cap the member rows go first, then the Tier-0 rows, each cut said.
        """
        def fatal(part: Any) -> bool:
            return isinstance(part, dict) and part.get("error") in ("nsx_auth_failed", "nsx_unreachable")

        def failed(part: Any) -> str:
            return f"읽지 못함 (HTTP {part.get('status')})" if isinstance(part, dict) else ""

        reads: List[Any] = []
        for path in (f"{MANAGER}/edge-clusters", f"{MANAGER}/transport-nodes", f"{MANAGER}/transport-nodes/state",
                     f"{POLICY}/infra/tier-0s", f"{POLICY}/infra/tier-1s"):
            part = await self.get_all(path)
            if fatal(part) or (isinstance(part, dict) and path.endswith("/edge-clusters")):
                # Without the edge clusters there is no HA answer at all: the failure is the answer.
                part["note"] = ("The NSX request failed. Answer with `suggested_reply` when it is there, "
                                "otherwise tell the user what `detail` says; do not try another tool.")
                part.setdefault("used", used)
                return part
            reads.append(part)
        clusters, nodes, states, t0s, t1s = reads
        wanted = (name or "").strip().lower()
        if wanted and _HA_TOPIC_NAME.fullmatch(squash(wanted)):
            # The model put the topic ("Edge HA", "HA") into `name`: no object was named (R713-2).
            wanted = ""
        other_name = ""      # a name that is a Tier-0 or a member node, not a cluster: narrowed below (R713-2)
        if wanted:
            # A name narrows the clusters; a name no cluster carries is said, not ignored (rule 1).
            picked = [c for c in clusters if wanted in (str(c.get("display_name", "")).lower(), str(c.get("id", "")).lower())]
            picked = picked or [c for c in clusters if wanted in str(c.get("display_name", "")).lower()]
            if not picked:
                # "t0-mgmt Edge HA 상태", name=edge-01, "sfo-m01-ec01-t0-gw01": a gateway's or a node's HA, read below --
                # looked up by exact name in what was read before "no such cluster" (R713-2, R713b-1: a VCF Tier-0 named
                # after its edge cluster read as a cluster's name). A miss that reads as a cluster's is said not found.
                exact = {str(x).lower() for x in
                         [g.get("display_name") or g.get("id") for g in (t0s if isinstance(t0s, list) else [])]
                         + [g.get("display_name") or g.get("id") for g in (t1s if isinstance(t1s, list) else [])]
                         + [n.get("display_name") for n in (nodes if isinstance(nodes, list) else [])]
                         + [n.get("id") for n in (nodes if isinstance(nodes, list) else [])] if x}
                unread = any(failed(x) for x in (t0s, t1s, nodes))
                if wanted in exact or unread or not _CLUSTERISH.search(wanted):
                    other_name = wanted
                    picked = clusters
            if not picked:
                return {"ok": True, "status": 200, "data": [], "used": used, "resolved_name": name,
                        "headline": f"'{name}' 이름의 엣지 클러스터는 없습니다.",
                        "note": "No edge cluster by that name. Reply with `headline` and list `candidates`.",
                        "candidates": [c.get("display_name") or c.get("id") for c in clusters][:12],
                        "next": ["Edge HA 상태 보여줘", "엣지 클러스터 목록 보여줘"]}
            clusters = picked
        by_id = {str(n.get("id", "")): n for n in nodes} if isinstance(nodes, list) else {}
        state_of = {str(s.get("transport_node_id", "")): s for s in states} if isinstance(states, list) else {}
        members: List[Row] = []
        for c in clusters:
            for m in c.get("members") or []:
                node_id = str(m.get("transport_node_id", ""))
                st = state_of.get(node_id, {})
                held = st.get("maintenance_mode_state") or st.get("maintenance_mode") or ""
                members.append({
                    "cluster": c.get("display_name") or c.get("id"),
                    "node": by_id.get(node_id, {}).get("display_name") or node_id,
                    # "-" is a state this answer could not read, never "success" (159, 2026-10-30).
                    "state": st.get("state") or "-",
                    "maintenance": held if held not in ("DISABLED", "") else "",
                })
        t0_rows = [{"name": g["name"], "ha_mode": g.get("ha_mode") or "-", "failover_mode": g.get("failover_mode") or "-"}
                   for g in map(tier0_row, t0s)] if isinstance(t0s, list) else []
        t1_list = [{"name": g["name"], "ha_mode": g.get("ha_mode") or "-", "failover_mode": g.get("failover_mode") or "-"}
                   for g in map(tier1_row, t1s)] if isinstance(t1s, list) else []
        name_said = ""
        t1_only: List[Row] = []
        if other_name:
            t0_hit = [r for r in t0_rows if str(r["name"]).lower() == other_name]
            t1_hit = [r for r in t1_list if str(r["name"]).lower() == other_name]
            node_ids = {str(n.get("id", "")).lower(): str(n.get("display_name") or "").lower()
                        for n in (nodes if isinstance(nodes, list) else [])}
            node_hit = [r for r in members if str(r["node"]).lower() in (other_name, node_ids.get(other_name, "\x00"))]
            unread = [w for w, x in (("Tier-0", t0s), ("Tier-1", t1s), ("엣지 노드", nodes)) if failed(x)]
            if t0_hit:
                t0_rows = t0_hit
                name_said = f"'{name}' 은 Tier-0 게이트웨이라 그 게이트웨이의 HA 만 보여 줍니다(엣지 클러스터는 전체). "
            elif t1_hit:
                t1_only = t1_hit
                name_said = f"'{name}' 은 Tier-1 게이트웨이라 그 게이트웨이의 HA 모드를 Tier-1 표에 보여 줍니다(엣지 클러스터는 전체). "
            elif node_hit:
                members = node_hit
                name_said = f"'{name}' 은 엣지 노드라 그 노드의 줄만 보여 줍니다. "
            elif unread:
                # Not "not in the names": the table to look it up in was not read (R713b-2, rule 1).
                name_said = f"'{name}' 이 무엇인지 확인하지 못해({'·'.join(unread)} 읽지 못함) 전체를 보여 줍니다. "
            else:
                name_said = f"'{name}' 은 엣지 클러스터·Tier-0·Tier-1·엣지 노드 이름에 없어 전체를 보여 줍니다. "
        # The members' states are said of the rows shown: narrowed to one node, another node's pending was its (R713b-2).
        bad: Dict[str, int] = {}
        for r in members:
            if str(r["state"]).lower() not in ("success", "up"):
                key = "상태 미확인" if r["state"] == "-" else str(r["state"])
                bad[key] = bad.get(key, 0) + 1
        said = [f"{k} {v}" for k, v in bad.items()]
        held_count = sum(1 for r in members if r["maintenance"])
        if held_count:
            said.append(f"유지보수 {held_count}")
        if failed(states) or failed(nodes):
            member_said = f" (노드 상태 {failed(states) or failed(nodes)})"
        else:
            member_said = f" ({', '.join(said)})" if said else " (구성 적용 모두 success)" if members else ""
        t1_modes: Dict[str, int] = {}
        for g in t1_list:
            key = f"{g['ha_mode']} · {g['failover_mode']}"
            t1_modes[key] = t1_modes.get(key, 0) + 1
        t0_said = failed(t0s) or (f"{len(t0_rows)}개" + (" [" + ", ".join(sorted({f"{r['ha_mode']} · {r['failover_mode']}"
                                                                                for r in t0_rows})) + "]"
                                                        if t0_rows else ""))
        t1_said = failed(t1s) or f"{sum(t1_modes.values())}개"
        headline = name_said + (f"Edge HA 구성 — 엣지 클러스터 {len(clusters)}개 · 멤버 노드 {len(members)}대{member_said} · "
                    f"Tier-0 {t0_said} · Tier-1 {t1_said}. 지금 어느 노드가 Active·Standby 인지와 페일오버 이력은 "
                    "이 답에 없습니다(읽지 않음 — 추정하지 않음).")
        t1_block = "### Tier-1 게이트웨이 HA 모드 (ha_mode · failover_mode 별 개수)\n" + (
            failed(t1s) or "\n".join(f"- {k}: {v}개" for k, v in sorted(t1_modes.items())) or "(없음)")
        if t1_only:
            t1_block += "\n" + "\n".join(f"- {r['name']}: {r['ha_mode']} · {r['failover_mode']}" for r in t1_only)

        def compose(member_rows: Optional[int], t0_shown: Optional[int]) -> str:
            blocks = []
            for title, rows, limit, cols, failure in (
                    ("엣지 클러스터 멤버 (state = 노드 구성 적용 상태)", members, member_rows,
                     ["cluster", "node", "state", "maintenance"], ""),
                    ("Tier-0 게이트웨이 HA", t0_rows, t0_shown, ["name", "ha_mode", "failover_mode"], failed(t0s))):
                shown = rows if limit is None else rows[:limit]
                head = f"### {title}" + (f" ({len(shown)}/{len(rows)} 표시)" if len(shown) < len(rows) else "")
                body = failure or (markdown_table(cols, shown) if shown
                                   else f"(표 생략: {len(rows)}개 — 아래 질문으로)" if rows else "(없음)")
                blocks.append(head + "\n" + body)
            blocks.append(t1_block)
            return "\n\n".join(blocks)

        follow = [q for q in FOLLOW_UPS.get(route.key, []) if q.lower() != (request or "").strip().lower()]
        envelope: Dict[str, Any] = {"ok": True, "status": 200, "used": used, "data": [], "note": route.note,
                                    "headline": headline, "next": follow[:3]}
        if name:
            envelope["resolved_name"] = name
        out = dict(envelope)
        for member_rows, t0_shown in ((None, None), (10, None), (5, None), (5, 5), (3, 3), (0, 3), (0, 0)):
            out = dict(envelope, reply=compose(member_rows, t0_shown))
            if wire_len(out) <= self.config.max_response_chars:
                break
        else:
            # Even the Tier-1 counts do not fit: the headline alone still carries every count and the limit.
            out = dict(envelope)
        # A composed answer has no list to continue: "나머지 보여줘" after it must not page the list before it.
        self.pages.remember(["cluster", "node", "state", "maintenance"], members, len(members),
                            {"ok": True, "status": 200, "used": used, "note": NOTE_LIST, "_unit": "대",
                             "_follow": follow})
        self._last_was_kb = False
        return out

    def _table_keeping_summary(self, columns: List[str], page: List[Row], total: int,
                               envelope: Dict[str, Any], keep: Sequence[str] = ()) -> Dict[str, Any]:
        """table_result, but a cause column is shortened before it is dropped."""
        def dropped(result):
            data = result.get("data") if isinstance(result.get("data"), dict) else {}
            return "summary" in str(data.get("_dropped", "")).split(", ")
        out = table_result(columns, page, total, self.config.max_response_chars, envelope, keep=keep)
        # Shorter causes before no causes: the right-hand columns go first,
        # and dropping summary answered a cause question without causes.
        for cut in (80, 50, 30):
            if "summary" not in columns or not dropped(out):
                break
            short = [dict(r, summary=str(r.get("summary", ""))[:cut]) for r in page]
            out = table_result(columns, short, total, self.config.max_response_chars, dict(envelope))
        if "summary" in columns and dropped(out):
            # A cause question must not come back as a table without causes
            # and no word about it (QA 2026-10-15).
            out["headline"] = (str(out.get("headline", "")) + " 원인(summary) 열은 길어서 생략.").strip()
        return out

    async def _segment_path(self, route: Route, request: str, name: str, used: Dict[str, Any],
                            page_rows: int, confirm: bool = False,
                            machine: bool = False) -> Optional[Dict[str, Any]]:
        """Segment -> Tier-1 -> Tier-0 for one named segment, or for every segment.

        `machine` (the gateway's marked lookup): the answer also carries
        `segment_path`, the rows as data -- the gateway composes a VM's
        picture from it and a markdown table is no contract. Only then: a
        person's answer carried 15 such rows outside the cap (6,389 characters
        at 2,800, A's review #5). A machine lookup leaves paging alone. The name may
        be the display name, the id, the policy path or the unique id --
        vCenter's NSX port group knows the segment by the last two.
        """
        t0 = await self.get_all(f"{POLICY}/infra/tier-0s")
        t1 = await self.get_all(f"{POLICY}/infra/tier-1s")
        segs = await self._segments()
        for part in (t0, t1, segs):
            if isinstance(part, dict):
                part["note"] = ("The NSX request failed. Answer with `suggested_reply` "
                                "when it is there, otherwise tell the user what "
                                "`detail` says; do not try another tool.")
                part.setdefault("used", used)
                return part
        rows = segment_paths(list(t0), list(t1), list(segs))
        picked = pick_segment(rows, name) if name else rows
        if confirm and not any(r.get("_match") in ("id", "name") for r in picked):
            return None                     # not a segment's name: the caller takes the next route
        if name and not picked:
            missing = {"ok": True, "status": 200, "data": [], "used": used, "resolved_name": name,
                    # Project and VPC subnets live under /orgs/.../projects/..., not
                    # /infra/segments: "없습니다" would deny a segment that exists (QA on #43).
                    "headline": (f"기본 세그먼트 목록(/infra/segments)에 '{name}' 이(가) 없습니다 "
                                 "(프로젝트·VPC 서브넷은 이 목록에 없습니다)."),
                    "note": "No object by that name. Reply with `headline` only and offer the items in `next`.",
                    "next": ["세그먼트 목록 보여줘"]}
            if machine:
                missing["segment_path"] = []
            return missing
        page = picked[:page_rows]
        envelope: Dict[str, Any] = {
            "ok": True, "status": 200, "used": used, "note": route.note + " " + NOTE_LIST,
            "next": [q for q in ("NSX 토폴로지 그려줘", "Tier-1 게이트웨이 목록 보여줘")
                     if q.lower() != (request or "").strip().lower()][:2],
        }
        if name and machine:
            # A handful of rows is all a lookup by id or name can mean.
            page = picked[:5]
            envelope["resolved_name"] = name
            # The ids stay: two segments can share a display name, and the
            # gateway matches vCenter's segment id against them (QA on #43).
            envelope["segment_path"] = [
                {**{k: v for k, v in r.items() if not k.startswith("_")},
                 "id": r.get("_id", ""), "path": r.get("_path", ""), "unique_id": r.get("_unique_id", ""),
                 "match": r.get("_match", "")} for r in page]
            same = [r for r in page if r.get("_match") == "name"]
            envelope["headline"] = " / ".join(segment_path_line(r) for r in page[:3])
            if len(same) > 1:
                envelope["headline"] = (f"이름이 '{name}' 인 세그먼트가 {len(same)}개 있습니다 — "
                                        + envelope["headline"])
        elif name:
            envelope["resolved_name"] = name
            envelope["headline"] = " / ".join(segment_path_line(r) for r in page[:3])
            same = [r for r in picked if r.get("_match") == "name"]
            if len(same) > 1:
                envelope["headline"] = (f"이름이 '{name}' 인 세그먼트가 {len(same)}개 있습니다 — "
                                        + envelope["headline"])
        else:
            envelope["headline"] = korean_headline(len(picked), None, len(page), route.unit)
        if len(page) < len(picked):
            envelope["more"] = "yes"
            envelope["next"] = ["나머지 보여줘"] + envelope["next"][:1]
        columns = list(route.columns)
        # Empty cells said as words: a blank Tier-0 read as "unknown" where
        # NSX says "not attached".
        display = [dict(r, type=_SEGMENT_TYPE_KO.get(str(r.get("type")), r.get("type")),
                        tier1=r.get("tier1") or ("-" if r.get("attached") == "tier0" else "없음"),
                        tier0=r.get("tier0") or "없음") for r in picked]
        if not machine:
            self.pages.remember(columns, display, len(page), envelope)
            self._last_was_kb = False
        return self._strip(table_result(columns, display[:page_rows], len(picked),
                                        self.config.max_response_chars, envelope))

    @staticmethod
    def _strip(out: Dict[str, Any]) -> Dict[str, Any]:
        for key in ("_matched", "_unit", "_follow", "_page_rows"):
            out.pop(key, None)
        if isinstance(out.get("data"), dict):
            # For _table_keeping_summary only: the model wrote "_dropped: ..." under the table (158, 12-28).
            out["data"].pop("_dropped", None)
        return out

    async def _rows_for(self, route: Route, request: str, name: str):
        """The shaped rows for a route, plus a note and an optional headline."""
        if route.path == "GATEWAYS_SEGMENTS":
            t0 = await self.get_all(f"{POLICY}/infra/tier-0s")
            t1 = await self.get_all(f"{POLICY}/infra/tier-1s")
            segs = await self._segments()
            for part in (t0, t1, segs):
                if isinstance(part, dict):
                    return part, "", ""
            # Paths carry ids; automation-made gateways have UUID ids, so the
            # table and the name expansion use display names.
            shown = {str(g.get("id", "")): str(g.get("display_name") or g.get("id", ""))
                     for g in list(t0) + list(t1)}
            rows = ([{"kind": "Tier-0", "name": g["name"], "connected_to": "", "subnet": "",
                      "detail": g.get("ha_mode", "")} for g in map(tier0_row, t0)]
                    + [{"kind": "Tier-1", "name": g["name"],
                        "connected_to": shown.get(g.get("tier0", ""), g.get("tier0", "")),
                        "subnet": "", "detail": g.get("ha_mode", "")} for g in map(tier1_row, t1)]
                    + [{"kind": "세그먼트", "name": s["name"],
                        "connected_to": shown.get(s.get("gateway", ""), s.get("gateway", "")),
                        "subnet": s.get("subnet", ""),
                        "detail": _segment_detail(s)}
                       for s in map(segment_row, segs)])
            return rows, route.note, _gateways_segments_headline(rows, len(rows))
        if route.path == "GATEWAYS":
            t0 = await self.get_all(f"{POLICY}/infra/tier-0s")
            t1 = await self.get_all(f"{POLICY}/infra/tier-1s")
            for part in (t0, t1):
                if isinstance(part, dict):
                    return part, "", ""
            rows = [tier0_row(r) for r in t0] + [tier1_row(r) for r in t1]
            return rows, route.note, ""
        if route.key == "transport_nodes":
            return await self._transport_nodes(route)
        if route.key == "tep_ips":
            return await self._tep_ips(route, name)
        if route.key == "edge_status":
            return await self._edge_status(route, request)
        if route.key == "edge_cluster_members":
            return await self._edge_cluster_members(route, request, name)
        if route.key in ("tier0_uplinks", "edge_drops"):
            records, self._narrowed = self._narrowed, []
            if isinstance(records, dict):
                # The manager's own word ("unavailable") told the user nothing: what was not read, why, and what else is there.
                records.setdefault("suggested_reply", f"{route.subject}의 값을 읽지 못했습니다 — {read_failure(records)} (GET {route.path})."
                                   + (" ESXi 호스트의 물리 업링크는 \"호스트 업링크 상태 보여줘\" 로 볼 수 있습니다."
                                      if route.key == "tier0_uplinks" else ""))
                return records, "", ""
            if route.key == "tier0_uplinks":
                rows, head = await uplinks.tier0_uplinks(self.get, self.get_all, POLICY, records,
                                                         await self._edge_nodes() if records else [], read_failure)
            else:
                rows, head = await uplinks.edge_drops(self.get, self.get_all, MANAGER, records, read_failure)
            return rows, route.note, head
        if route.key == "bgp_neighbors":
            return await self._bgp_neighbors(route, request, name)
        if route.key == "dfw_between":
            return await self._dfw_between(route, request, name)
        if route.key == "cluster_status":
            return await self._cluster_status(route)
        if route.key == "nsx_backup":
            return await self._nsx_backup(route)
        if route.key == "nsx_ntp":
            return await self._nsx_ntp(route, request)
        if route.key == "edge_ntp":
            return await self._edge_ntp(route, request)
        if route.key == "nsx_health":
            return await self._nsx_health(route)
        if route.key == "nsx_tunnels":
            return await self._nsx_tunnels(route, request, name)
        if route.key == "licenses":
            return await self._licenses(route, request)
        if route.key == "lb_config":
            return await self._lb_config(route, request, name)
        if route.key == "node_password_policy":
            return await self._node_password_policy(route, request)
        if route.key == "host_switch_mode":
            return await self._host_switch_mode(route, request)
        if route.key == "node_os":
            return await self._node_os(route, request)
        if route.key in ("security_policies", "gateway_policies"):
            return await self._policies(route)
        if "{id}" in route.path:
            return await self._sub_collection(route, request, name)
        if route.key == "groups" and (_COUNT_WORDS.search(request or "") or leftout.no_member_groups(request)):
            rows, note, head = await self._groups_with_counts(route, name)
            if isinstance(rows, list) and head and leftout.no_member_groups(request):
                rows, head = leftout.empty_groups(rows, head)
            return rows, note, head
        records = await (self._segments() if route.key == "segments" else self.get_all(route.path, route.params))
        if isinstance(records, dict):
            return records, "", ""
        return [route.shape(r) for r in records], route.note, ""

    async def _licenses(self, route: Route, request: str = ""):
        """NSX licences with a headline that counts what matters (issue #45):
        evaluation, expiring within 30 days, expired."""
        records = await self.get_all(route.path, route.params)
        if isinstance(records, dict):
            return records, "", ""
        rows = [route.shape(r) for r in records]
        # A VCF 9 licence has no product name (157): a column that is "-" on
        # every row says nothing.
        for col in ("product", "capacity", "vcenters"):
            if rows and all(r.get(col) == "-" for r in rows):
                for r in rows:
                    r.pop(col, None)
        expiry = re.compile(r"만료|expir|언제\s*(?:끝|까지)|남은\s*(?:기간|날)", re.I)
        asked = bool(expiry.search(request or ""))
        if asked:
            # Asked about expiry: the nearest first, undated last (review on #52 M3).
            rows.sort(key=lambda r: (r.get("_left") is None, r.get("_left") if r.get("_left") is not None else 0))
        lefts = [r.get("_left") for r in rows]
        parts = ([f"평가판 {sum(1 for r in rows if r.get('_eval'))}"] if any(r.get("_eval") for r in rows) else [])
        soon = sum(1 for x in lefts if x is not None and 0 <= x <= 30)
        gone = sum(1 for x in lefts if x is not None and x < 0)
        # Asked about expiry and none is near: say so instead of nothing (QA on #52 L2).
        parts += (([f"30일 안에 만료 {soon}"] if soon or asked else [])
                  + ([f"만료됨 {gone}"] if gone or asked else []))
        # The user reads the headline: no tool names there (157). The note
        # tells the model where the other licences are.
        others = "vCenter·ESXi·VCF Operations 라이선스는 이 목록에 없음."
        note = route.note + " vCenter/ESXi licences are vcenter_query's, Operations' are ops_query's."
        # A change request: this server only reads (review on #52 M1).
        ro = ("이 서버는 읽기 전용이라 라이선스를 추가·변경·삭제하지 않습니다 — NSX Manager 의 "
              "시스템 ▸ 라이선스(System ▸ Licenses)에서 하세요. 현재 상태: "
              if LICENSE_CHANGE.search(request or "") else "")
        # "NSX 라이선스 사용량": the licence list carries capacity, not use (L2).
        usage = (" 사용량은 이 목록에 없음(NSX 라이선스 API 는 용량만 줌)."
                 if re.search(r"사용량|사용\s*현황|얼마나\s*쓰|usage|consum", request or "", re.I) else "")
        undated = (" 만료일이 없는 라이선스는 VCF Operations 라이선스에서 확인."
                   if any(str(r.get("expires", "")).startswith("만료일 정보 없음") for r in rows) else "")
        if not rows:
            return rows, note, f"{ro}NSX 에 등록된 라이선스가 없습니다 (0개). {others}"
        headline = (ro + f"NSX 라이선스 {len(rows)}개" + (" — " + ", ".join(parts) if parts else "")
                    + f". 키는 끝 묶음만 가림. {others}{usage}{undated}")
        return rows, note, headline

    # ------------------------------------------------------------ sweep 2026-11-02 (H..K)
    async def _lb_config(self, route: Route, request: str, name: str):
        """Virtual servers with their pools and monitors (sweep H). Two reads:
        the virtual servers and the pools; the monitor, profile and service
        columns are the leaves of paths the virtual server and pool carry."""
        vservers = await self.get_all(route.path)
        if isinstance(vservers, dict):
            return vservers, "", ""
        pools = await self.get_all(f"{POLICY}/infra/lb-pools")
        pools_failed = isinstance(pools, dict)
        pool_list = [] if pools_failed else list(pools)
        rows = lb_rows(vservers, pool_list)
        if _LB_SESSIONS_ASKED.search(request or ""):
            return await self._lb_sessions(route, request, name, rows, pool_list, pools_failed)
        if _LB_MEMBERS_ASKED.search(request or ""):
            # "lb pool 멤버": one row a member. As the last column of the virtual-server table the members were the first
            # thing shed, so a customer's "which members are up" never got them (159 lab, 2026-11-19).
            return await self._lb_members(route, request, name, rows, pool_list, pools_failed)
        used = {str(r.get("_pool", "")).lower() for r in rows}
        summaries = [lb_pool_summary(p) for p in pool_list]
        orphans = [s["name"] for s in summaries if s["name"].lower() not in used]
        wanted = (name or "").strip().lower()
        note = route.note + (" The pool read failed, so pool member counts and monitors are missing." if pools_failed else "")
        if wanted:
            picked = filter_by_name(rows, wanted, "name")
            if not picked:
                picked = [r for r in rows if wanted == str(r.get("_pool", "")).lower()] or \
                         [r for r in rows if wanted in str(r.get("_pool", "")).lower()]
                if picked:
                    return picked, note, f"'{name}' 풀을 쓰는 LB 가상 서버 {len(picked)}개."
                alone = [s for s in summaries if wanted == s["name"].lower() or wanted in s["name"].lower()]
                if alone:
                    s = alone[0]
                    detail = ", ".join(x for x in (f"멤버 {s['members']}" if s["members"] else "", s["algorithm"],
                                                   f"모니터 {s['monitor']}" if s["monitor"] else "") if x)
                    return [], note, f"'{s['name']}' 풀은 있지만 어느 LB 가상 서버도 쓰지 않습니다 ({detail})."
                names = [r["name"] for r in rows][:12]
                raise _RouteError({
                    "ok": True, "status": 200, "data": [],
                    "used": {"source": "nsx", "query": route.key, "path": route.path},
                    "headline": f"'{name}' 이름의 LB 가상 서버나 풀은 없습니다.",
                    "note": "No virtual server or pool by that name. Reply with `headline` and list `candidates`.",
                    "candidates": names + [s["name"] for s in summaries][:12 - len(names)],
                    "next": ["LB 구성 보여줘"],
                })
            return picked, note, f"'{name}' LB 가상 서버 {len(picked)}개."
        if not rows:
            head = "NSX 에 LB 가상 서버가 없습니다 (0개)."
            if pool_list:
                head += f" 풀은 {len(pool_list)}개: " + ", ".join(orphans[:6]) + (" …" if len(orphans) > 6 else "") + "."
            elif pools_failed:
                head += " 풀 목록은 읽지 못했습니다."
            return rows, note, head + " Avi(NSX Advanced Load Balancer)의 가상 서비스는 이 목록에 없음."
        on = sum(1 for r in rows if r.get("enabled(설정)") == "예")
        off = sum(1 for r in rows if r.get("enabled(설정)") == "아니오")
        services = {str(r.get("lb_service", "")) for r in rows if r.get("lb_service")}
        head = f"LB 가상 서버 {len(rows)}개" + (f"(enabled 설정 예 {on}, 아니오 {off})" if on or off else "")
        if _LB_STATUS_ASKED.search(request or ""):
            # "로드밸런서 상태": the admin flag read as the runtime state (sweep QA).
            # The runtime status lives under the LB service's detailed-status
            # (LBVirtualServerStatus.status UP/DOWN/...); one read per service.
            head += " · " + await self._lb_runtime_status(rows, services)
        else:
            head += " · enabled 는 설정값, 런타임 UP/DOWN 은 \"LB 상태\" 로 물으면 따로 읽음"
        head += f" · 풀 {'읽기 실패' if pools_failed else f'{len(pool_list)}개'}"
        if orphans:
            head += f"(가상 서버에 안 붙은 풀 {len(orphans)}: " + ", ".join(orphans[:4]) + (" …" if len(orphans) > 4 else "") + ")"
        head += f" · LB 서비스 {len(services)}개. 모니터는 풀의 active monitor."
        return rows, note, head

    async def _lb_sessions(self, route: Route, request: str, name: str, rows: List[Row],
                           pool_list: List[Dict[str, Any]], pools_failed: bool):
        """The session table by backend server: one row a pool member with its current, max and total sessions.

        Read per LB service from /infra/lb-services/{id}/statistics (results[].pools[].members[].statistics, the
        LBStatisticsCounter). The API has no list of individual connections; this is the count per server. The sentence
        can narrow it to one server by IP ("ip가 10.1.0.11인 서버 세션테이블"), by VM name ("web-01 서버 세션테이블": the
        pool member's own name, else the IPs NSX holds for that VM) or to one LB service, virtual server or pool.
        """
        if pools_failed:
            return [], NOTE_LB_SESSIONS, "LB 풀 목록을 읽지 못해 서버별 세션을 정리할 수 없습니다."
        # service -> pool -> the virtual servers that use it
        users: Dict[Any, List[str]] = {}
        services: List[str] = []
        for r in rows:
            svc = str(r.get("lb_service") or "")
            if not svc:
                continue
            if svc not in services:
                services.append(svc)
            users.setdefault((svc, str(r.get("_pool") or "")), []).append(str(r.get("name") or ""))
        if not services:
            return [], NOTE_LB_SESSIONS, "LB 서비스에 붙은 가상 서버가 없어 읽을 세션이 없습니다."
        members_of = {str(p.get("display_name") or p.get("id") or ""): p.get("members") or [] for p in pool_list}
        # The statistics name a pool by its path (the id); the rows above by display_name. They differ for every pool
        # renamed after creation and every UI-made pool (a UUID id): without this every member read "(안 쓰임)" (QA #883 P1).
        label_of = _pool_labels(pool_list)
        names_of: Dict[Any, str] = {}
        for pname, members in members_of.items():
            for m in members:
                names_of[(pname, str(m.get("ip_address") or ""), str(m.get("port") or ""))] = str(m.get("display_name") or "")
        stats: Dict[Any, Dict[str, Any]] = {}
        vs_stats: Dict[str, Dict[str, Any]] = {}
        read, failed = await self._lb_read(services, "statistics")
        for svc, got in read.items():
            for per_ep in got.get("results") or []:
                for vs in per_ep.get("virtual_servers") or []:
                    vs_stats[leaf(str(vs.get("virtual_server_path") or ""))] = vs.get("statistics") or {}
                for pool in per_ep.get("pools") or []:
                    pid = leaf(str(pool.get("pool_path") or ""))
                    pname = label_of.get(pid, pid)
                    for m in pool.get("members") or []:
                        stats[(svc, pname, str(m.get("ip_address") or ""), str(m.get("port") or ""))] = m.get("statistics") or {}
        out: List[Row] = []
        for (svc, pname, ip, port), st in stats.items():
            out.append({"lb_service": svc, "virtual_server": ", ".join(users.get((svc, pname), [])) or "(안 쓰임)",
                        "pool": pname, "member": f"{ip}:{port}" if port else ip,
                        "member_name": names_of.get((pname, ip, port)) or names_of.get((pname, ip, "")) or "",
                        "sessions(현재)": _count(st.get("current_sessions")), "max_sessions": _count(st.get("max_sessions")),
                        "total_sessions": _count(st.get("total_sessions")),
                        "session_rate": _count(st.get("current_session_rate")),
                        "_ip": ip})
        by_vs = sorted(((n, k) for k, v in vs_stats.items() if isinstance(n := v.get("current_sessions"), int)), reverse=True)
        if not out and by_vs:                              # the counters of the virtual servers and none of the members, as with their state
            label = {leaf(str(r.get("_path") or "")): str(r.get("name") or "") for r in rows}
            text = f"{name or ''} {request or ''}"
            known = [n for k in {*vs_stats, *label} for n in (k, label.get(k)) if n]
            asked = _named_in(known, text)
            known += self._own_names()
            down, every = _turned_down(text, asked)
            asked = [] if every else asked                 # "vs-3 제외하지 말고", "vs-3만 말고 전체": all of them
            wanted = [a for a in asked if a not in down]   # "vs-3 말고 vs-5": vs-5 (QA of #1220)
            named = {k for k in {*vs_stats, *label} if {k, label.get(k)} & set(wanted or asked)}
            its = [(n, k) for n, k in by_vs if k in named]
            if its and len(its) == len(named):             # "vs-3 LB 세션테이블": its own count, which is there
                head = "서버(풀 멤버)별 세션은 NSX 의 응답에 없습니다. "
                rest = [(n, k) for n, k in by_vs if k not in named]
                if wanted:
                    head += ", ".join(f"가상 서버 {label.get(k) or k} 의 현재 세션 {n}" for n, k in its) + "."
                elif rest:                                 # "vs-3 말고": the others'
                    head += (f"{', '.join(asked)} 을(를) 뺀 가상 서버 {len(rest)}개의 현재 세션 합 {sum(n for n, _ in rest)} — 많은 순: "
                             + ", ".join(f"{k} {n}" for n, k in rest[:5]) + ".")
                else:
                    head += f"{', '.join(asked)} 을(를) 빼면 값이 있는 가상 서버가 남지 않습니다."
                # What else the sentence names is said, and not left out without a word (third QA of #1212). Only a word that begins as a
                # known name does: "top-5", "NSX-T" and the second word of "web vip-1" are no virtual servers that are missing.
                others = _unknown_names(text, known, asked)
                if others:
                    head += f" '{', '.join(others[:3])}' 은(는) 응답의 가상 서버 중에 없습니다."
                ips = sorted(set(_IPV4.findall(text)))
                if ips:
                    head += f" 서버별 값이 없어 '{', '.join(ips)}' 으로는 좁히지 못했습니다."
                if failed:
                    head += f" 통계를 읽지 못한 LB 서비스: {_unread(failed, self.config.max_response_chars)}"
                return [], NOTE_LB_SESSIONS, head
            head = (f"서버(풀 멤버)별 세션은 NSX 의 응답에 없습니다. 가상 서버 {len(by_vs)}개의 현재 세션 합 {sum(n for n, _ in by_vs)} — 많은 순: "
                    + ", ".join(f"{k} {n}" for n, k in by_vs[:5]) + ".")
            narrowed = "" if every else ", ".join(sorted(set(_IPV4.findall(text)))) or ", ".join(asked) or (name or "").strip() or _named_server(request) or ", ".join(_unknown_names(text, known, [])[:3])
            if narrowed:
                head += f" '{narrowed}' 으로 좁히지 못한 전체의 값입니다."
            if failed:
                head += f" 통계를 읽지 못한 LB 서비스: {_unread(failed, self.config.max_response_chars)}"
            return [], NOTE_LB_SESSIONS, head
        if not out:
            tried = {svc: a for svc, a in failed.items() if not _not_asked(a)}
            head = ("LB 서비스 " + ", ".join(list(tried)[:4]) + (f" 외 {len(tried) - 4}개" if len(tried) > 4 else "") + " 의 통계(statistics)를 읽지 못했습니다("
                    + ", ".join(dict.fromkeys(_why(a) for a in tried.values())) + ")."
                    + (f" 거기서 멈춰 나머지 {len(failed) - len(tried)}개는 묻지 않았습니다." if len(failed) > len(tried) else "")
                    + _nsx_words(tried, self.config.max_response_chars) if failed
                    else "LB 서비스의 풀 멤버 세션 통계가 비어 있습니다 (멤버가 없거나 아직 통계가 쌓이지 않음).")
            return [], NOTE_LB_SESSIONS, head
        total_rows = len(out)
        filtered, label = await self._lb_sessions_narrowed(out, request, name, set(services), users, vs_stats)
        if filtered is None:
            if failed:                                     # what was not read is said: it may be where the name's servers are (QA of #1250)
                label += f" 통계를 읽지 못한 LB 서비스: {_unread(failed, self.config.max_response_chars)}"
            raise _RouteError({
                "ok": True, "status": 200, "data": [],
                "used": {"source": "nsx", "query": route.key, "path": route.path},
                "headline": label,
                "note": "No pool member matched. Reply with `headline` and list `candidates`.",
                "candidates": [f"{r['member']}" + (f" ({r['member_name']})" if r["member_name"] else "") for r in out][:12],
                "next": ["LB 세션테이블 보여줘"],
            })
        shown = filtered
        head = f"LB 세션테이블 {label}: 서버(풀 멤버) {len(shown)}개"
        if len(shown) < total_rows:
            head += f"(전체 {total_rows}개 중)"
        counted = [r["sessions(현재)"] for r in shown if isinstance(r["sessions(현재)"], (int, float))]
        # A sum over no number is not 0: the field may be named otherwise on this NSX (QA #883 P2).
        head += f" · 현재 세션 합 {sum(counted)}" if counted else " · 멤버의 현재 세션 수를 NSX 가 주지 않음(statistics 에 current_sessions 없음)"
        busy = [(k, v) for k, v in vs_stats.items() if isinstance(v.get("current_sessions"), int)]
        if busy and not label.startswith(("ip", "VM")) and not label.endswith(" 제외"):
            head += " · 가상 서버별 현재 세션: " + ", ".join(f"{k} {v['current_sessions']}" for k, v in busy[:4]) \
                    + (" …" if len(busy) > 4 else "")
        head += " · 접속 한 건씩의 목록은 NSX API 에 없어 서버별 세션 수로 정리함"
        if label != "전체":
            table = [n for row in out for n in (row["lb_service"], row["pool"], row["member_name"], *row["virtual_server"].split(", ")) if n]
            # What is configured and was not read is no missing name, nor is the manager's own (QA of #1250).
            table += [*services, *(k[1] for k in users if k[1]), *(v for vs in users.values() for v in vs), *self._own_names()]
            missing = _unknown_names(f"{name or ''} {request or ''}", table, [label])          # the label has the VM that was read
            if missing:
                head += f" · '{', '.join(missing[:3])}' 은(는) LB 서비스·가상 서버·풀·멤버 이름 중에 없음"
            if getattr(self, "_lb_absent", None):
                head += f" · {', '.join(self._lb_absent[:3])} 은(는) 이 표에 없어 빼지 못함"
            if getattr(self, "_lb_apart", None):
                head += f" · {' · '.join(self._lb_apart[:2])} 에 함께 해당하는 서버는 없어 각각을 보임"
            if getattr(self, "_lb_no_value", None):
                head += f" · {', '.join(self._lb_no_value[:3])} 은(는) 세션 값을 받지 못함"
        if getattr(self, "_lb_vms_unread", ""):
            head += f" · {self._lb_vms_unread}"
        if failed:
            head += f" · 통계를 읽지 못한 LB 서비스: {_unread(failed, self.config.max_response_chars)}"
        # The last line of the answer teaches the narrower question with a real server of this table.
        first = out[0]
        # "LB" in the chips: the bare "세션테이블" is IPsec's, BFD's or NAT's as well, so it does not route alone (QA #883 P2).
        ask_ip = f"ip가 {first['_ip']}인 LB 서버 세션테이블 보여줘" if first["_ip"] else ""
        named = next((r for r in out if r["member_name"] and r["member_name"] != r["_ip"]), None)
        ask_vm = f"{named['member_name']} LB 서버 세션테이블 보여줘" if named else ""
        asks = [q for q in (ask_ip, ask_vm) if q]
        if label == "전체":
            self._lb_guide = ("서버별 세션테이블이 필요하면 " + " 또는 ".join(f'"{q}"' for q in asks) + " 라고 물어보세요.") if asks else ""
            self._chips["lb_config"] = asks
        else:
            self._lb_guide = '전체 표는 "LB 세션테이블 보여줘" 라고 물어보세요.'
            self._chips["lb_config"] = ["LB 세션테이블 보여줘"]
        return shown, NOTE_LB_SESSIONS, head

    def _own_names(self) -> List[str]:
        """This NSX manager's own name, whole and its first label: in a sentence it is where, and no LB object that is missing."""
        host = str(getattr(self.config, "nsx_host", "") or "").strip().lower()
        return [n for n in dict.fromkeys((host, host.split(".", 1)[0])) if len(n) >= 3 and not _IPV4.fullmatch(host)]

    async def _lb_sessions_narrowed(self, rows: List[Row], request: str, name: str, services: set,
                                    users: Dict[Any, List[str]], vs_stats: Dict[str, Any]):
        """(rows, label) for what the sentence names: an IPv4, an LB service / virtual server / pool, or a VM. All rows
        and "전체" when it names none. (None, headline) when it names one server that is not a pool member."""
        text = f"{name or ''} {request or ''}"
        objects: Dict[str, str] = {}
        for r in rows:
            for kind, value in (("lb_service", r["lb_service"]), ("pool", r["pool"])):
                objects[value.lower()] = kind
        # What is configured and has no row: a service whose statistics were not read, a pool with no member counted. Named, it was "no
        # such name" (QA of #1250).
        for svc in services:
            objects.setdefault(str(svc).lower(), "lb_service")
        for key in users:
            if isinstance(key, tuple) and len(key) == 2 and key[1]:
                objects.setdefault(str(key[1]).lower(), "pool")
        for vs_name in {v for vs in users.values() for v in vs}:
            objects.setdefault(vs_name.lower(), "virtual_server")
        members = {r["member_name"].lower() for r in rows if len(r["member_name"]) >= 3}
        self._lb_absent, self._lb_no_value, self._lb_apart, self._lb_vms_unread = [], [], [], ""

        def whole(n: str) -> str:
            return r"(?<![a-z0-9_.-])" + re.escape(n) + r"(?![a-z0-9_-]|\.[a-z0-9])"

        def of_all(names: Sequence[str], said: str) -> Tuple[List[Row], List[str], List[str]]:
            """(the rows of the names, the names whose values did not come, the names that have nothing together).

            Names joined by "과", "와", a comma or "/" are each of them: "vs-1 과 pool-2" is the servers of either. Any others are said
            together, whatever stands between: "lb-b 의 pool-5", "lb-b 서비스의 pool-5", "pool-5 풀(lb-b)" are pool-5 where it is of
            lb-b, and not all of lb-b (QA of #1250, three rounds: which words tie two names is not a list to keep). Where nothing is
            of both they are each of them after all, and said to be."""
            at = sorted((min(m.start() for m in re.finditer(whole(n), said, re.I)), n) for n in names if re.search(whole(n), said, re.I))
            groups: List[List[str]] = []
            end = None
            for start, n in at:
                if end is None or _EACH.fullmatch(said[end:start]):
                    groups.append([n])
                else:
                    groups[-1].append(n)
                end = start + len(n)
            picked: List[Row] = []
            unread: List[str] = []
            apart: List[str] = []
            for group in groups:
                no_value = [n for n in group if not any(its(r, n) for r in rows)]
                if no_value:                               # not read: neither none of it, nor the rest of the group in its place
                    unread += no_value
                    continue
                part = rows
                for kind in ("lb_service", "pool", "virtual_server"):
                    of_kind = [n for n in group if objects.get(n) == kind]
                    if of_kind:
                        part = [r for r in part if any(its(r, n) for n in of_kind)]
                if not part:
                    part = [r for r in rows if any(its(r, n) for n in group)]
                    apart.append(quoted(group))
                picked += part
            return [r for r in rows if r in picked], unread, apart

        def quoted(names: Sequence[str]) -> str:
            return ", ".join(f"'{n}'" for n in names)

        def its(r: Row, said: str) -> bool:
            """Whether a row is of what `said` names: an address, a service, a pool, a virtual server or a member."""
            kind = objects.get(said)
            return (r["_ip"] == said or r["member_name"].lower() == said or kind in ("lb_service", "pool") and r[kind].lower() == said
                    or kind == "virtual_server" and said in [x.strip().lower() for x in r["virtual_server"].split(",")])
        # "vs-web 말고": the others'. Where the servers' own counts come (159) the name was read as the one asked for (#1195 N-31).
        known = [*objects, *members, *sorted(set(_IPV4.findall(text)))]
        down, every = _turned_down(text, known)
        if every:
            return rows, "전체"
        if down:
            # "lb-a vs-3 말고": the service right in front of what is turned down is where, not turned down with it.
            for svc in [n for n in down if objects.get(n) == "lb_service"]:
                beside = "|".join(re.escape(n) for n in sorted(down, key=len, reverse=True) if objects.get(n) != "lb_service")
                if beside and re.search(whole(svc) + rf"\s+(?:{beside})(?![a-z0-9_-]|\.[a-z0-9])", text, re.I):
                    down = [n for n in down if n != svc]
            one = "|".join(re.escape(n) for n in sorted(down, key=len, reverse=True))
            def without(part: str) -> str:
                return re.sub(rf"(?<![a-z0-9_.-])(?:{one})(?![a-z0-9_-]|\.[a-z0-9])", " ", part or "", flags=re.I)
            first = min(m.start() for m in re.finditer(rf"(?<![a-z0-9_.-])(?:{one})(?![a-z0-9_-]|\.[a-z0-9])", text, re.I))
            others = _named_in(known, without(text))
            # In front of it, an object is where the rest is taken from ("lb-a 의 vs-3 말고"); after it, what is asked for ("vs-3 말고 vs-5").
            within = [n for n in others if objects.get(n) and all(m.start() < first for m in re.finditer(whole(n), text, re.I))]
            if len(within) == len(others):
                base = of_all(within, text)[0] if within else rows         # what was not read has no row to take from
                there = [n for n in down if any(its(r, n) for r in base)]
                gone = [n for n in down if n not in there]
                if not there and within:
                    if not base:
                        return None, f"{quoted(within)} 의 서버(풀 멤버) 세션 값을 받지 못했습니다."
                    return base, quoted(within)            # "vs-1 LB 세션테이블, vs-3 말고": vs-3 is none of vs-1's
                if not there:
                    addresses = [n for n in gone if _IPV4.fullmatch(n)]
                    if len(addresses) == len(gone):
                        # A VIP, or an address of no pool: "제외: 서버 12개" said it was taken out (QA of #1250).
                        return None, f"IP {', '.join(addresses)} 를 멤버로 가진 LB 풀이 없어 뺄 서버가 없습니다."
                    return None, f"{', '.join(gone)} 의 서버(풀 멤버) 세션 값을 받지 못해 뺄 것이 없습니다."
                left = [r for r in base if not any(its(r, n) for n in there)]
                where = f"{quoted(within)} 에서 " if within else ""
                if not left:
                    return None, f"{where}{', '.join(there)} 을(를) 빼면 남는 서버(풀 멤버)가 없습니다."
                self._lb_absent = gone
                return left, f"{where}{', '.join(there)} 제외"
            request, name = without(request), without(name)          # "vs-3 말고 vs-5": vs-5
            text = f"{name or ''} {request or ''}"
        low = text.lower()
        ips = set(_IPV4.findall(text))
        if ips:
            picked = [r for r in rows if r["_ip"] in ips]
            if picked:
                return picked, "ip " + ", ".join(sorted(ips))
            return None, f"IP {', '.join(sorted(ips))} 를 멤버로 가진 LB 풀이 없습니다."
        said = [key for key in _named_in(list(objects), low)]
        if said:                                           # each of them: "vs-5 와 vs-6" was the first one found alone
            picked, unread, apart = of_all(said, low)
            if picked:
                self._lb_no_value, self._lb_apart = unread, apart
                return picked, quoted(said)
            return None, f"{quoted(unread or said)} 의 서버(풀 멤버) 세션 값을 받지 못했습니다."
        # Members named like the sentence's own words (pool member display names), then the VM's IPs from NSX.
        by_name = [r for r in rows if r["member_name"] and len(r["member_name"]) >= 3 and re.search(
            r"(?<![a-z0-9_-])" + re.escape(r["member_name"].lower()) + r"(?![a-z0-9_-])", low)]
        if by_name:
            return by_name, "VM " + ", ".join(sorted({r["member_name"] for r in by_name}))
        asked = (name or "").strip() or _named_server(request)
        if asked.lower() in self._own_names():
            asked = ""                                     # the manager it is asked of: the whole table
        # "ks-web-vip-01 과 ks-db-vip-01 LB 세션테이블": names of nothing here, and the whole table was the answer (#1195 N-32).
        unknown = [] if asked else _unknown_names(text, [*objects, *members, *self._own_names()], [])
        if asked or unknown or re.search(r"\bvms?\b|가상\s*머신", low):
            vms = await self.get_all(f"{MANAGER}/fabric/virtual-machines")
            named = _vms_named(request, name, vms) if isinstance(vms, list) else []
            if not isinstance(vms, list):
                # Not read, the names may be VMs': "no such VM" said they were none (QA of #1250). The whole table, and why it is whole.
                self._lb_vms_unread = f"NSX 의 VM 목록을 읽지 못해({_why(vms)}) '{asked or ', '.join(unknown[:3]) or 'VM'}' (으)로는 좁히지 못함"
                return rows, "전체"
            if named:
                vm = named[0]
                found: set = set()
                vifs = await self.get_all(f"{MANAGER}/fabric/vifs", {"owner_vm_id": vm["external_id"]}) if vm["external_id"] else []
                for vif in vifs if isinstance(vifs, list) else []:
                    if vif.get("owner_vm_id") not in (None, "", vm["external_id"]):
                        continue
                    for info in vif.get("ip_address_info") or []:
                        found |= {str(x) for x in info.get("ip_addresses") or []}
                picked = [r for r in rows if r["_ip"] in found]
                if picked and _turned_down(text, [vm["name"]])[0]:           # "web-01 말고": a VM that only NSX's inventory names
                    left = [r for r in rows if r["_ip"] not in found]
                    return (left, f"VM {vm['name']} 제외") if left else (None, f"VM {vm['name']} 을(를) 빼면 남는 서버(풀 멤버)가 없습니다.")
                if picked:
                    return picked, f"VM {vm['name']}"
                if found:
                    return None, (f"VM '{vm['name']}'(IP {', '.join(sorted(found)[:4])}) 는 어느 LB 풀의 멤버도 아닙니다.")
                return None, (f"VM '{vm['name']}' 의 IP 를 NSX 가 알지 못해(VM Tools 정보 없음) 풀 멤버와 맞출 수 없습니다. "
                              "\"ip가 <IP>인 LB 서버 세션테이블 보여줘\" 로 IP 를 직접 지정하세요.")
            if asked:
                # "db-07 서버 세션테이블": the whole table would read as if db-07 were somewhere in it (QA #883 P2).
                return None, f"'{asked}' 라는 풀 멤버나 VM 을 찾지 못했습니다."
            if unknown:
                return None, f"'{', '.join(unknown[:3])}' 라는 LB 서비스·가상 서버·풀·멤버나 VM 을 찾지 못했습니다."
        return rows, "전체"

    async def _lb_members(self, route: Route, request: str, name: str, rows: List[Row],
                          pool_list: List[Dict[str, Any]], pools_failed: bool):
        """Pool members, one row each: pool, ip:port, the admin state, the runtime state (when asked) and the
        virtual servers that use the pool. The runtime state is the LB service's detailed-status
        (results[].pools[].members[].status UP/DOWN/..., LBPoolMemberStatus); one read per service."""
        note = NOTE_LB_MEMBERS
        if pools_failed:
            return [], note, "LB 풀 목록을 읽지 못해 멤버를 알 수 없습니다."
        summaries = {str(p.get("display_name") or p.get("id") or ""): p for p in pool_list}
        wanted = (name or "").strip().lower()
        picked = list(summaries)
        if wanted:
            via_vs = {str(r.get("_pool", "")) for r in rows if wanted == str(r.get("name", "")).lower()}
            picked = ([n for n in summaries if n in via_vs]
                      or [n for n in summaries if wanted == n.lower()]
                      or [n for n in summaries if wanted in n.lower()])
            if not picked:
                raise _RouteError({
                    "ok": True, "status": 200, "data": [],
                    "used": {"source": "nsx", "query": route.key, "path": route.path},
                    "headline": f"'{name}' 이름의 LB 풀이나 가상 서버는 없습니다.",
                    "note": "No pool or virtual server by that name. Reply with `headline` and list `candidates`.",
                    "candidates": list(summaries)[:12],
                    "next": ["LB 풀 멤버 보여줘"],
                })
        users: Dict[str, List[str]] = {}
        services: set = set()
        served_by: Dict[str, set] = {}
        for r in rows:
            users.setdefault(str(r.get("_pool", "")), []).append(str(r.get("name", "")))
            served_by.setdefault(str(r.get("_pool", "")), set()).add(str(r.get("lb_service") or ""))
            if r.get("lb_service") and str(r.get("_pool", "")) in picked:
                services.add(str(r["lb_service"]))
        asked_status = bool(_LB_STATUS_ASKED.search(request or ""))
        states: Dict[Any, str] = {}
        whole: Dict[str, str] = {}
        failed: Dict[str, Any] = {}
        if asked_status:
            states, whole, failed = await self._lb_member_status(services, _pool_labels(pool_list))
        out: List[Row] = []
        for pname in picked:
            pool = summaries[pname]
            used_by = ", ".join(users.get(pname, [])) or "(안 쓰임)"
            members = pool.get("members") if isinstance(pool.get("members"), list) else []
            if not members:
                group = leaf((pool.get("member_group") or {}).get("group_path") or "")
                out.append({"pool": pname, "member": f"그룹 {group}" if group else "(멤버 없음)",
                            "member_admin(설정)": "", "used_by": used_by})
                continue
            for m in members:
                ip, port = str(m.get("ip_address") or m.get("display_name") or ""), str(m.get("port") or "")
                out.append({"pool": pname, "member": f"{ip}:{port}" if port else ip,
                            "member_admin(설정)": str(m.get("admin_state") or ""),
                            "member_state": states.get((pname, ip, port)) or states.get((pname, ip, "")) or "",
                            "used_by": used_by})
        counted = sum(1 for r in out if r["member"] and not r["member"].startswith(_NO_MEMBER))
        if not asked_status:
            for r in out:
                r.pop("member_state", None)
        head = f"LB 풀 {len(picked)}개 · 멤버 {counted}개"
        # The later pages count the rows: "멤버 165개", then "전체 166개 중 4~6번째" (158, 12-28).
        rows_said = (f" · 표는 {len(out)}행(멤버를 따로 적지 않은 풀 {len(out) - counted}개 포함)" if counted < len(out) else "")
        if asked_status:
            head += rows_said
            tally: Dict[str, int] = {}
            for r in out:
                if r["member"] and not r["member"].startswith(_NO_MEMBER):
                    its = [failed[s] for s in served_by.get(r["pool"], set()) if s in failed]       # its own services', not any
                    state = (r.get("member_state") or ("상태 없음" if not its else "묻지 않음" if all(map(_not_asked, its)) else "읽지 못함")).split("(")[0]          # DOWN(Connection refused) counts as DOWN
                    tally[state] = tally.get(state, 0) + 1
            head += " · 런타임 상태(detailed-status): " + (", ".join(f"{k} {v}" for k, v in tally.items()) or "읽을 멤버 없음")
            # A distributed load balancer's answer has the state of each pool and none of its members (159, 12-24; Broadcom's sample too).
            told = {r["pool"] for r in out if r.get("member_state")}
            by_group = {r["pool"] for r in out if r["member"].startswith("그룹")}
            listed = {r["pool"] for r in out if r["member"] and not r["member"].startswith(_NO_MEMBER)}
            for pools, what in ((listed - told, "NSX 가 멤버 상태를 주지 않은"), (by_group, "멤버를 그룹으로 정한")):
                of_pools: Dict[str, int] = {}
                for state in (whole.get(p) for p in sorted(pools)):
                    if state:
                        of_pools[state] = of_pools.get(state, 0) + 1
                if of_pools:
                    head += f" · {what} 풀 {sum(of_pools.values())}개의 상태: " + ", ".join(f"{k} {v}" for k, v in of_pools.items())
            if failed:
                head += f" · 상태를 읽지 못한 LB 서비스: {_unread(failed, self.config.max_response_chars)}"
        else:
            head += " · member_admin 은 설정값, 런타임 UP/DOWN 은 \"LB 풀 멤버 상태\" 로 물으면 따로 읽음"
            head += rows_said
        return out, note, head

    async def _lb_read(self, services: Sequence[str], what: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """({service: its payload}, {service: the error}) of /lb-services/{id}/`what`.

        NSX refuses this read for all enforcement points at once for some services (HTTP 400, 159 12-24: "... because there is no
        support to get the s…"), and takes `enforcement_point_path` for one (spec): one of NSX's own (_nsx_points). Up to three services of
        each kind are asked again that way, and the others of that kind only when one was answered. An answer for one point that holds nothing is no state: the first
        refusal stays, which says why.

        These go out one at a time. A point that does not answer is not asked again, the second time-out with no answer between the two ends them
        all (_nsx_health's bound), and so does the sixth in any order: each is a wait of up to a minute. So does a refused account, a busy manager or a lost connection: eighteen waits of a minute otherwise (QA of #1209).

        HTTP 500 is the service's own: 159 gave it for the statistics of a distributed one whose status it had just told (12-24). That one is
        asked again as Broadcom's page on the statistics of a distributed load balancer asks, with `source=realtime`; a second 500 so ends
        its kind, not the other.

        The reads side by side stop as well: one goes out first, and none after a refused account, a lost connection or the second time-out. A
        hundred sign-ins with a password that has changed keep an account locked (QA of #1212). A service that was not asked for that says so
        (`not_asked`): one HTTP 403 read as the trouble of 75 services (its second QA).
        """
        def path(svc: str) -> str:
            return f"{POLICY}/infra/lb-services/{path_id(svc)}/{what}"
        stopped, slow, waits = False, 0, 0

        def wait(got: Any) -> None:
            nonlocal stopped, slow, waits
            late = _no_answer(got)
            waits += late
            if late:
                slow += 1
            elif not _turned_away(got):
                slow = 0                                   # it answers: two that are slow among a hundred are those two
            stopped = stopped or slow > 1 or waits >= _WAITS

        def judge(got: Any) -> None:
            nonlocal stopped
            wait(got)
            stopped = stopped or _turned_away(got) and not _no_answer(got) and got.get("status") != 500

        async def side_by_side(some: Sequence[str], params: Dict[str, str]) -> Dict[str, Any]:
            last: Any = None

            async def one(svc: str) -> Any:
                nonlocal last
                if stopped:
                    return dict(last or {"error": "stopped"}, not_asked=True)
                got = await self.get(path(svc), params)
                was = stopped
                judge(got)
                last = got if failed_read(got) and stopped else last
                return dict(got, ended=True) if stopped and not was and failed_read(got) else got
            first = [await one(s) for s in some[:1]]
            return dict(zip(some, first + await uplinks._together([one(s) for s in some[1:]])))
        names = sorted(services)
        answers = await side_by_side(names, {})
        refused = [s for s in names if isinstance(answers[s], dict) and answers[s].get("status") in (400, 500)]
        if refused and not stopped:
            listed = await self.get_all(f"{POLICY}/infra/lb-services")
            spread = {str(s.get("id")) for s in listed if s.get("size") == "DLB"} if isinstance(listed, list) else set()
            points = await self.get_all(f"{POLICY}/infra/sites/default/enforcement-points")
            own, silent = _nsx_points(points), set()
            for a in (listed, points):
                wait(a)                                    # one that is refused has a default to go on with
            first = {s: answers[s] for s in refused}
            ender: Dict[str, Any] = {}                     # the read that ended them all, by its service
            for kind in ([s for s in refused if s in spread], [s for s in refused if s not in spread]):
                chosen, asked, live, broken = "", {}, {}, 0
                for s, point in ((s, p) for s in kind[:3] for p in own):
                    if stopped or point in silent or broken > 1:
                        continue
                    got = await self.get(path(s), {"enforcement_point_path": point, **live})
                    if failed_read(got) and got.get("status") == 500 and not live:
                        now = await self.get(path(s), {"enforcement_point_path": point, "source": "realtime"})
                        if not failed_read(now):
                            live = {"source": "realtime"}
                        got = now if not failed_read(now) or _turned_away(now) else got
                    asked[s, point] = got
                    if failed_read(got):
                        answers[s] = got                   # what that point says is nearer than "for all of them"
                        broken += got.get("status") == 500
                        if _no_answer(got):
                            silent.add(point)
                        was = stopped
                        judge(got)
                        if stopped and not was:
                            ender[s] = dict(got, ended=True)
                        continue
                    chosen = point if not chosen or got.get("results") else chosen
                    if got.get("results"):
                        break
                if chosen:
                    left = [s for s in kind if (s, chosen) not in asked and not stopped]
                    answers.update({s: got for (s, point), got in asked.items() if point == chosen})
                    answers.update(await side_by_side(left, {"enforcement_point_path": chosen, **live}))
            by_a_service = bool(ender) or any(isinstance(a, dict) and a.get("ended") for a in answers.values())
            for s in refused:
                if stopped and answers[s] is first[s] and by_a_service:
                    # Asked for all the points at once and for no one point: not asked, as the rest of its kind is, whichever kind the
                    # reads ended in (third QA of #1212). Ended by the two lists and no service, there is none to say they stopped at:
                    # each keeps the refusal it was given (QA of #1220).
                    answers[s] = dict(first[s], not_asked=True)
                if not failed_read(answers[s]) and not answers[s].get("results"):
                    answers[s] = first[s]
                if s in ender and failed_read(answers[s]):
                    answers[s] = ender[s]                  # and not the empty answer of a point before it, which read as HTTP 400
                if s in spread and failed_read(answers[s]) and isinstance(answers[s], dict):
                    answers[s] = dict(answers[s], distributed=True)
        # What ended the reads is said first: at the end it read as the trouble of one service (QA of #1212). The very one, and not
        # a service that was slow once before it (its third QA).
        failed = sorted((s for s in answers if failed_read(answers[s])),
                        key=lambda s: (not answers[s].get("ended"), not _turned_away(answers[s]) or answers[s].get("status") == 500))
        return {s: a for s, a in answers.items() if not failed_read(a)}, {s: answers[s] for s in failed}

    async def _manager_nodes(self) -> Any:
        """The manager nodes of the cluster, or the error. A record of /cluster/nodes has `manager_role` or `controller_role`
        (ClusterNodeConfig): counted together, a cluster of one node was "매니저 노드 2대" (159, 12-24)."""
        nodes = await self.get_all(f"{MANAGER}/cluster/nodes")
        if not isinstance(nodes, list):
            return nodes
        return [n for n in nodes if n.get("manager_role") or not n.get("controller_role")] or nodes

    async def _lb_member_status(self, services: set,
                                label_of: Optional[Dict[str, str]] = None) -> Tuple[Dict[Any, str], Dict[str, str], Dict[str, Any]]:
        """(pool, ip, port) -> status and pool -> status from each LB service's detailed-status; the services that could not be read."""
        states: Dict[Any, str] = {}
        whole: Dict[str, str] = {}
        read, failed = await self._lb_read(services, "detailed-status")
        for got in read.values():
            for per_ep in got.get("results") or []:
                for pool in per_ep.get("pools") or []:
                    pid = leaf(str(pool.get("pool_path") or ""))
                    pname = (label_of or {}).get(pid, pid)        # keyed like the member rows: by display name
                    whole[pname] = _worse(whole.get(pname, ""), str(pool.get("status") or ""))          # one pool may serve two services
                    for m in pool.get("members") or []:
                        ip, port = str(m.get("ip_address") or ""), str(m.get("port") or "")
                        status = str(m.get("status") or "")
                        if m.get("failure_cause") and status not in ("UP", ""):
                            status += f"({m['failure_cause']})"
                        states[(pname, ip, port)] = _worse(states.get((pname, ip, port), ""), status)
        return states, whole, failed

    async def _lb_runtime_status(self, rows: List[Row], services: set) -> str:
        """Fill `status` on each virtual-server row from the LB services'
        detailed status; the headline fragment says what was read."""
        by_path: Dict[str, str] = {}
        read, failed = await self._lb_read(services, "detailed-status")
        for got in read.values():
            for per_ep in got.get("results") or []:
                for vs in per_ep.get("virtual_servers") or []:
                    path = str(vs.get("virtual_server_path") or "")
                    if path:
                        by_path[path] = str(vs.get("status") or "")
                        by_path[leaf(path)] = by_path[path]
        for r in rows:
            r["status"] = by_path.get(r.get("_path", "")) or by_path.get(leaf(r.get("_path", ""))) or ""
        counts: Dict[str, int] = {}
        for r in rows:
            svc = str(r.get("lb_service", ""))
            state = r["status"] or ("상태 없음" if svc not in failed else "묻지 않음" if _not_asked(failed[svc]) else "읽지 못함")
            counts[state] = counts.get(state, 0) + 1
        said = "런타임 상태(detailed-status): " + ", ".join(f"{k} {v}" for k, v in counts.items())
        if failed:
            said += f" · 상태를 읽지 못한 LB 서비스: {_unread(failed, self.config.max_response_chars)}"
        if not services:
            said = "런타임 상태: LB 서비스에 붙은 가상 서버가 없어 읽을 곳이 없음"
        return said

    async def _node_password_policy(self, route: Route, request: str):
        """Node users' expiry settings plus the auth policy in the headline
        (sweep I). Read from the manager node the API is connected to: the
        other managers are not assumed to be the same."""
        users = await self.get_all(route.path)
        if isinstance(users, dict):
            return users, "", ""
        policy = await self.get(f"{MANAGER}/node/aaa/auth-policy")
        rows = [route.shape(u) for u in users]
        named = refine_node_users(rows, request)
        who = ""
        if len(named) != len(rows):
            who = ", ".join(r["name"] for r in named) + " 계정 — "
            rows = named
        expired = sum(1 for r in rows if r.get("status") == "PASSWORD_EXPIRED")
        head = who + f"노드 사용자 {len(rows)}명" + (f"(비밀번호 만료 {expired})" if expired else "")
        if isinstance(policy, dict) and policy.get("error"):
            head += f" · 인증 정책은 읽지 못함(HTTP {policy.get('status')})"
        else:
            line = auth_policy_headline(policy if isinstance(policy, dict) else {})
            head += (" · " + line) if line else " · 인증 정책 응답에 잠금·복잡성 필드 없음"
        head += ". 읽은 노드: API 가 붙은 매니저. 비밀번호 값은 읽지 않음."
        note = route.note
        if any(w in (request or "") for w in ("변경", "바꾸", "설정해")):
            # The sentence may still want the change; the route only reads.
            note += " The server is read-only: it shows the policy and never changes it."
        return rows, note, head

    async def _host_switch_mode(self, route: Route, request: str):
        """Host switches of every transport node profile and host transport
        node, with the NSX-on-DVPG verdict (sweep J)."""
        profiles = await self.get_all(route.path)
        nodes = await self.get_all(f"{MANAGER}/transport-nodes")
        if isinstance(profiles, dict) and isinstance(nodes, dict):
            return profiles, "", ""
        rows: List[Row] = []
        note = route.note
        if isinstance(profiles, dict):
            note += " The profile read failed; hosts only."
        else:
            for p in profiles:
                rows += host_switch_rows(str(p.get("display_name") or p.get("id") or ""), "프로파일",
                                         p.get("host_switch_spec") or {})
        hosts = 0
        if isinstance(nodes, dict):
            note += " The transport-node read failed; profiles only."
        else:
            for n in nodes:
                info = n.get("node_deployment_info") or {}
                if info.get("resource_type") != "HostNode":
                    continue
                hosts += 1
                rows += host_switch_rows(str(n.get("display_name") or info.get("display_name") or n.get("id") or ""),
                                         "호스트", n.get("host_switch_spec") or {})
        if not rows:
            return rows, note, ("전송 노드 프로파일과 호스트 트랜스포트 노드에 호스트 스위치가 없습니다 (0개)"
                                + ("; 호스트 트랜스포트 노드 0대" if not hosts else "") + ".")
        marked = sum(1 for r in rows if r.get("_security_only"))
        undecided = sum(1 for r in rows if str(r.get("verdict", "")).startswith("판정 불가"))
        kinds = (f"프로파일 {sum(1 for r in rows if r.get('kind') == '프로파일')}, "
                 f"호스트 {sum(1 for r in rows if r.get('kind') == '호스트')}")
        if marked:
            verdict = f"NSX on DVPG(security-only) 표식 있는 스위치 {marked}개"
        elif undecided:
            verdict = f"NSX on DVPG 표식 있는 스위치 0개, 판정 불가 {undecided}개(읽은 값은 표의 verdict)"
        else:
            verdict = "NSX on DVPG(security-only) 표식 있는 스위치 0개 — 읽은 스위치는 모두 전송 영역이 붙은 일반 VDS/N-VDS"
        head = f"호스트 스위치 {len(rows)}개({kinds}) — {verdict}. 근거: portgroup_transport_zone_id."
        return rows, note, head

    _TARGET_VERSION = re.compile(r"(?<![\d.])(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)(?![\d.])")

    async def _node_os(self, route: Route, request: str):
        """Product and kernel version of each manager node (sweep K): the
        cluster node list, then each node's /node; the connected node alone
        when the list is refused."""
        rows: List[Row] = []
        missing: List[str] = []
        edges_asked = bool(re.search(r"엣지|에지|\bedge", request or "", re.I))
        if edges_asked:
            # "엣지 노드 OS 버전" answered the manager nodes without saying so (sweep
            # QA). EdgeNode's node_deployment_info carries no version field in
            # the spec; /transport-nodes/{id}/node (NodeProperties) does.
            edges = await self._edge_nodes()
            if isinstance(edges, dict):
                return edges, "", ""
            for e in edges:
                shown = str(e.get("display_name") or e.get("id") or "")
                node = await self.get(f"{MANAGER}/transport-nodes/{path_id(e.get('id'))}/node")
                if not isinstance(node, dict) or node.get("error"):
                    rows.append(node_os_row({}, shown))
                    missing.append(shown)
                    continue
                rows.append(node_os_row(node, shown))
            if not rows:
                return rows, route.note, "엣지 트랜스포트 노드가 없습니다 (0대). 매니저 노드의 OS 는 \"NSX 매니저 커널 버전\" 으로."
        cluster = [] if edges_asked else await self._manager_nodes()
        if isinstance(cluster, list) and cluster:
            for c in cluster:
                shown = str(c.get("display_name") or c.get("id") or "")
                node = await self.get(f"{MANAGER}/cluster/{path_id(c.get('id'))}/node")
                if not isinstance(node, dict) or node.get("error"):
                    rows.append(node_os_row({}, shown))
                    missing.append(shown)
                    continue
                rows.append(node_os_row(node, shown if not node.get("hostname") else ""))
        elif not edges_asked:
            node = await self.get(route.path)
            if isinstance(node, dict) and node.get("error"):
                return node, "", ""
            rows.append(node_os_row(node if isinstance(node, dict) else {}))
        if rows and all(r.get("node_version") in ("", r.get("product_version")) for r in rows):
            # node_version repeats product_version on every node: one column says it.
            for r in rows:
                r.pop("node_version", None)
        products = sorted({r["product_version"] for r in rows if r.get("product_version")})
        kernels = sorted({r["kernel_version"] for r in rows if r.get("kernel_version")})
        head = f"NSX {'엣지' if edges_asked else '매니저'} 노드 {len(rows)}대"
        head += f" · 제품 버전 {', '.join(products)}" if products else " · 제품 버전 응답 없음"
        head += f" · 커널 {', '.join(kernels)}" if kernels else " · 커널 버전 응답 없음"
        if missing:
            head += f" · 읽지 못한 노드 {len(missing)}: " + ", ".join(missing)
        head += ". Ubuntu 버전은 API 에 없음(커널 버전으로 추정하지 않음)."
        if not edges_asked:
            head += " 엣지 노드는 \"엣지 노드 OS 버전\" 으로."
        asked = [v for v in self._TARGET_VERSION.findall(request or "")
                 if not any(p.startswith(v) for p in products)]
        if asked:
            # "4.2.2 의 Ubuntu 버전": a target release, not this environment --
            # only a loaded release note can say, so it is offered as the next chip.
            head += f" {', '.join(asked)} 의 OS 는 적재된 릴리스 노트가 있을 때만 답할 수 있음."
            self._ops_offer = f"NSX {asked[0]} 릴리스 노트 보여줘"
        return rows, route.note, head
    # ------------------------------------------------------------ overview
    # The chips under the overview: each is a sentence its own route takes as
    # it is (test_overview checks that with match_route).
    OVERVIEW_NEXT = ["엣지 노드 상태 보여줘", "NSX 네트워크 토폴로지 보여줘", "NSX 알람 보여줘",
                     "Tier-0 게이트웨이 목록", "Tier-1 게이트웨이 목록", "세그먼트 목록 보여줘"]
    OVERVIEW_SEGMENTS = 10
    OVERVIEW_NOTE = ("Output `headline`, then `reply` exactly as given (its headings and tables), then the `next` "
                     "lines. The topology chart and the alarm table are the `next` chips, not part of this answer.")

    async def _overview(self, route: Route, request: str, used: Dict[str, Any]) -> Dict[str, Any]:
        """NSX at a glance (159, 2026-11-02): one call, six reads, one reply.

        A read that fails leaves its section as "읽지 못함" and the others
        still answer. Over the cap, the tables are cut in the order the
        admin set -- segments (10, 5, 3), then Tier-1 rows, then edge node
        rows -- and the alarm line is kept; every cut table says "(n/m 표시)".
        """
        def fatal(part: Any) -> bool:
            # A manager that refuses the login or cannot be reached fails every
            # read the same way: six "읽지 못함 (HTTP 0)" sections and six timeouts
            # (QA F3). The first such read ends the answer like any route's.
            return isinstance(part, dict) and part.get("error") in ("nsx_auth_failed", "nsx_unreachable")

        def failed(part: Any) -> str:
            return f"읽지 못함 (HTTP {part.get('status')})" if isinstance(part, dict) else ""

        reads: List[Any] = []
        for path, params in ((f"{MANAGER}/edge-clusters", None), (f"{MANAGER}/transport-nodes", None),
                             (f"{MANAGER}/transport-nodes/state", None), (f"{POLICY}/infra/tier-0s", None),
                             (f"{POLICY}/infra/tier-1s", None), (f"{POLICY}/infra/segments", None),
                             (f"{MANAGER}/alarms", {"page_size": 1000})):
            part = await self.get_all(path, params)
            if fatal(part):
                part["note"] = ("The NSX request failed. Answer with `suggested_reply` when it is there, "
                                "otherwise tell the user what `detail` says; do not try another tool.")
                part.setdefault("used", used)
                return part
            reads.append(part)
        clusters, nodes, states, t0s, t1s, segs, alarms = reads
        await self._mark_segments(segs)
        # VPC transit gateways and VPCs (admin, 11-02 15:21): NSX 9 project-level objects. A 404 says the
        # API has none (3.x/4.x) -- said as such, not as a failure. Fatal failures end the answer as above.
        tgws = await self.get_all(f"{POLICY}/orgs/default/projects/default/transit-gateways")
        vpcs = await self.get_all(f"{POLICY}/orgs/default/projects/default/vpcs")
        for part in (tgws, vpcs):
            if fatal(part):
                part["note"] = ("The NSX request failed. Answer with `suggested_reply` when it is there, "
                                "otherwise tell the user what `detail` says; do not try another tool.")
                part.setdefault("used", used)
                return part

        # Edge clusters and their member nodes.
        cluster_of: Dict[str, str] = {}
        cluster_name: Dict[str, str] = {}        # id -> display name: a locale service names the cluster by id
        cluster_rows: List[Row] = []
        if isinstance(clusters, list):
            for c in clusters:
                cluster_rows.append(edge_cluster_row(c))
                shown = str(c.get("display_name") or c.get("id") or "")
                cluster_name[str(c.get("id", ""))] = shown
                for m in c.get("members") or []:
                    cluster_of[str(m.get("transport_node_id", ""))] = shown
        edge_rows: List[Row] = []
        if isinstance(nodes, list):
            state_of = ({str(x.get("transport_node_id", "")): x for x in states} if isinstance(states, list) else {})
            for n in nodes:
                info = n.get("node_deployment_info") or {}
                if info.get("resource_type") != "EdgeNode":
                    continue
                st = state_of.get(str(n.get("id", "")), {})
                mm = st.get("maintenance_mode_state") or st.get("maintenance_mode") or ""
                edge_rows.append({
                    "name": n.get("display_name") or n.get("id"),
                    # "-" keeps the doubt visible: an empty cell read as success (159, 2026-10-30).
                    "state": st.get("state", "") or "-",
                    "maintenance": mm if mm not in ("DISABLED", "") else "",
                    "cluster": cluster_of.get(str(n.get("id", "")), ""),
                })
        # Tier-0 with its edge cluster (locale services), Tier-1 with its Tier-0.
        t0_rows: List[Row] = []
        t0_name: Dict[str, str] = {}
        if isinstance(t0s, list):
            for g in t0s[:MAX_T0S]:
                shown = str(g.get("display_name") or g.get("id") or "")
                for key in (g.get("id"), g.get("path")):
                    if key:
                        t0_name[str(key)] = shown
                services = await self.get_all(f"{POLICY}/infra/tier-0s/{path_id(g.get('id'))}/locale-services")
                if fatal(services):
                    services["note"] = "The NSX request failed. Answer with `suggested_reply`; do not try another tool."
                    services.setdefault("used", used)
                    return services
                ecs = sorted({cluster_name.get(leaf(ls.get("edge_cluster_path")), leaf(ls.get("edge_cluster_path")))
                              for ls in services if ls.get("edge_cluster_path")}) \
                    if isinstance(services, list) else ["읽지 못함"]
                t0_rows.append({"name": shown, "ha_mode": ha_label(g.get("ha_mode")), "edge_cluster": ", ".join(ecs),
                                "failover_mode": str(g.get("failover_mode") or "")})
        t1_rows: List[Row] = []
        if isinstance(t1s, list):
            for g in t1s:
                path = str(g.get("tier0_path") or "")
                t1_rows.append({"name": str(g.get("display_name") or g.get("id") or ""), "ha_mode": ha_label(g.get("ha_mode")),
                                "tier0": t0_name.get(path) or t0_name.get(leaf(path)) or leaf(path),
                                "failover_mode": str(g.get("failover_mode") or "")})
        # The links the NSX topology draws (159 11-02 16:24: both columns came back empty): a transit
        # gateway reaches its Tier-0 through an attachment whose connection_path is a gateway connection
        # (tier0_path); a VPC reaches its transit gateway through an attachment whose
        # vpc_connectivity_profile holds transit_gateway_path. `span` is an object, not a name: dropped.
        MAX_LINKS = 6
        tgw_rows: List[Row] = []
        tgw_name: Dict[str, str] = {}
        if isinstance(tgws, list):
            connections = await self.get_all(f"{POLICY}/infra/gateway-connections") if tgws else []
            t0_of_connection = ({str(c.get("path", "")): leaf(str(c.get("tier0_path") or "")) for c in connections}
                                if isinstance(connections, list) else {})
            for g in tgws:
                shown = str(g.get("display_name") or g.get("id") or "")
                for key in (g.get("id"), g.get("path")):
                    if key:
                        tgw_name[str(key)] = shown
                tier0 = ""
                if len(tgw_rows) < MAX_LINKS:
                    atts = await self.get_all(f"{POLICY}/orgs/default/projects/default/transit-gateways/{path_id(g.get('id'))}/attachments")
                    if isinstance(atts, list):
                        found = sorted({t0_of_connection.get(str(a.get("connection_path") or ""), "")
                                        or leaf(str(a.get("connection_path") or "")) for a in atts if a.get("connection_path")})
                        tier0 = ", ".join(found)
                    else:
                        tier0 = "읽지 못함"
                tgw_rows.append({"name": shown, "transit_subnets": ", ".join(g.get("transit_subnets") or []),
                                 "default": "예" if g.get("is_default") else "", "tier0": tier0})
        vpc_rows: List[Row] = []
        if isinstance(vpcs, list):
            profiles = await self.get_all(f"{POLICY}/orgs/default/projects/default/vpc-connectivity-profiles") if vpcs else []
            tgw_of_profile = ({str(c.get("path", "")): str(c.get("transit_gateway_path") or "") for c in profiles}
                              if isinstance(profiles, list) else {})
            for v in vpcs:
                blocks = v.get("private_ipv4_blocks") or []
                tgw = leaf(str(v.get("default_gateway_path") or ""))
                if not tgw and len(vpc_rows) < MAX_LINKS:
                    atts = await self.get_all(f"{POLICY}/orgs/default/projects/default/vpcs/{path_id(v.get('id'))}/attachments")
                    if isinstance(atts, list):
                        paths = {tgw_of_profile.get(str(a.get("vpc_connectivity_profile") or ""), "") for a in atts}
                        tgw = ", ".join(sorted(tgw_name.get(x) or leaf(x) for x in paths if x))
                    else:
                        tgw = "읽지 못함"
                vpc_rows.append({"name": str(v.get("display_name") or v.get("id") or ""), "transit_gateway": tgw,
                                 "private_ips": ", ".join(v.get("private_ips") or []) or (f"블록 {len(blocks)}개" if blocks else ""),
                                 "ip_type": str(v.get("ip_address_type") or "")})

        def absent(part: Any, what: str) -> str:
            # 404: the project API is not there (NSX 3.x/4.x) -- not a read failure.
            if isinstance(part, dict) and part.get("status") == 404:
                return f"{what} 없음 (이 NSX 버전 API 에 없음)"
            return failed(part)

        seg_rows: List[Row] = []
        if isinstance(segs, list):
            for r in map(segment_row, segs):
                # The subnet too (admin, 11-02 15:20): the network of the segment, else its gateway IP.
                seg_rows.append({"name": r["name"], "gateway": r.get("gateway", ""), "subnet": r.get("subnet", ""),
                                 "type": _SEGMENT_TYPE_KO.get(r.get("type", ""), r.get("type", ""))})
        # Alarms: OPEN ones by severity, one line; the table is a chip. Acknowledged
        # ones are counted apart -- mixed into "OPEN n건" they overstated it (QA F6).
        if isinstance(alarms, list):
            live = refine_alarms([alarm_row(a) for a in alarms], "")
            open_alarms = [a for a in live if str(a.get("status", "")).upper() != "ACKNOWLEDGED"]
            acked = len(live) - len(open_alarms)
            by_sev: Dict[str, int] = {}
            for a in open_alarms:
                sev = str(a.get("severity") or "").upper() or "?"
                by_sev[sev] = by_sev.get(sev, 0) + 1
            order = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
            parts = [f"{sv} {by_sev[sv]}" for sv in order if sv in by_sev] + \
                    [f"{sv} {n}" for sv, n in by_sev.items() if sv not in order]
            alarm_line = (f"알람 OPEN {len(open_alarms)}건" + (f" ({', '.join(parts)})" if parts else "")
                          + (f" · 확인됨(ACKNOWLEDGED) {acked}건" if acked else ""))
        else:
            alarm_line = f"알람 {failed(alarms)}"
        # Tier-0 HA at a glance: the admin's "엑티브 엑티브인지 엑티브 스텐바이인지".
        ha_counts: Dict[str, int] = {}
        for r in t0_rows:
            ha_counts[r["ha_mode"] or "?"] = ha_counts.get(r["ha_mode"] or "?", 0) + 1
        ha_said = ", ".join(f"{k} {v}" for k, v in ha_counts.items())

        # Tier-0 rows stop at MAX_T0S (one locale-services read each); the count
        # and the title say how many there are (QA F2).
        t0_total = len(t0s) if isinstance(t0s, list) else 0
        sections = [
            # (title, rows, total, columns, failure text, cut rank)
            ["엣지 클러스터", cluster_rows, len(cluster_rows), ["name", "members", "deployment_type"], failed(clusters), 5],
            ["엣지 노드", edge_rows, len(edge_rows), ["name", "state", "maintenance", "cluster"], failed(nodes), 3],
            ["Tier-0 게이트웨이", t0_rows, t0_total, ["name", "ha_mode", "edge_cluster", "failover_mode"], failed(t0s), 4],
            ["Tier-1 게이트웨이", t1_rows, len(t1_rows), ["name", "ha_mode", "tier0"], failed(t1s), 2],
            ["VPC 전송 게이트웨이(Transit Gateway)", tgw_rows, len(tgw_rows), ["name", "transit_subnets", "default", "tier0"],
             absent(tgws, "전송 게이트웨이"), 6],
            ["VPC", vpc_rows, len(vpc_rows), ["name", "transit_gateway", "private_ips", "ip_type"], absent(vpcs, "VPC"), 6],
            ["세그먼트", seg_rows, len(seg_rows), ["name", "gateway", "subnet", "type"], failed(segs), 1],
        ]
        keep: Dict[int, Optional[int]] = {1: self.OVERVIEW_SEGMENTS, 2: None, 3: None, 4: None, 5: None, 6: None}

        def count(label: str, total: int, part: Any, extra: str = "") -> str:
            # An unread collection is not "0": the failure text takes the count's place.
            return f"{label} {failed(part)}" if failed(part) else f"{label} {total}{extra}"

        def node_state_said(rows: List[Row]) -> str:
            """Edge node state for the headline, or "" when every node is fine.

            QA 2026-11-03: with tn-edge1 in state "failed", the headline said "엣지 노드 2" and the
            only table that said otherwise was cut for the cap -- at 1,000 (the demo server's value)
            every table goes and the answer is the alarm line alone, so an operator read a healthy
            fabric off a broken one. The headline already counts alarms; node state belongs there
            too. "success" is a transport node's healthy deployment state; "-" is a state this
            answer could not read, which is not the same as fine (rule 1).
            """
            bad: Dict[str, int] = {}
            for r in rows:
                st = str(r.get("state") or "").strip()
                if st.lower() in ("success", "up"):
                    continue
                key = "상태 미확인" if st in ("", "-") else st
                bad[key] = bad.get(key, 0) + 1
            said = [f"{k} {v}" for k, v in bad.items()]
            held = sum(1 for r in rows if str(r.get("maintenance") or "").strip())
            if held:
                said.append(f"유지보수 {held}")
            return f" ({', '.join(said)})" if said else ""

        head_counts = ("NSX 현황 — " + ", ".join([
            count("엣지 클러스터", len(cluster_rows), clusters),
            count("엣지 노드", len(edge_rows), nodes, node_state_said(edge_rows)),
            count("Tier-0", t0_total, t0s, f" [{ha_said}]" if ha_said else ""),
            count("Tier-1", len(t1_rows), t1s),
            *([f"전송 게이트웨이 {len(tgw_rows)}", f"VPC {len(vpc_rows)}"] if isinstance(tgws, list) or isinstance(vpcs, list) else []),
            count("세그먼트", len(seg_rows), segs)]) + f" · {alarm_line}.")
        alarm_block = f"### 알람\n{alarm_line} — 표는 \"NSX 알람 보여줘\" 로."

        def compose(limits: Dict[int, Optional[int]]) -> Tuple[str, str]:
            blocks = []
            cut_said = []
            for title, rows, total, columns, failure, rank in sections:
                shown = rows if limits.get(rank) is None else rows[:limits[rank]]
                head = f"### {title}"
                if failure:
                    blocks.append(f"{head}\n{failure}")
                    continue
                if len(shown) < total:
                    head += f" ({len(shown)}/{total} 표시)"
                    cut_said.append(f"{title} {len(shown)}/{total}")
                elif title == "세그먼트":
                    head += f" (전체 {total}개)"
                if shown:
                    body = markdown_table(columns, shown)
                elif rows:
                    # Cut to nothing for the cap: say so, "(없음)" would read as none exist.
                    body = f"(표 생략: {total}개 — 아래 질문으로)"
                else:
                    body = "(없음)"
                    if title.startswith("VPC") and not failure:
                        body = "(없음 — 이 프로젝트에 정의된 것이 없음)"
                blocks.append(head + "\n" + body)
            blocks.append(alarm_block)
            headline = head_counts
            if cut_said:
                headline += " 표는 " + ", ".join(cut_said) + " 표시 — 나머지는 아래 질문으로."
            return headline, "\n\n".join(blocks)

        envelope = {"ok": True, "status": 200, "used": used, "data": [], "note": self.OVERVIEW_NOTE,
                    "next": list(self.OVERVIEW_NEXT)}
        # The cut order the admin set: segments, Tier-1, edge nodes, segments to 0;
        # then, as a last resort (12 edge clusters and 8 Tier-0 went to 1,876 at a
        # 1,000 cap, QA F4), Tier-0 and edge cluster rows, and finally the
        # headline with the alarm line alone.
        steps = [dict(keep)]
        for rank, n in ((1, 5), (1, 3), (6, 5), (6, 3), (2, 5), (2, 3), (6, 0), (2, 0), (3, 5), (3, 3), (3, 0), (1, 0),
                        (4, 5), (4, 3), (5, 5), (5, 3), (4, 0), (5, 0)):
            steps.append({**steps[-1], rank: n})
        out = dict(envelope)
        seg_shown = 0
        for limits in steps:
            headline, reply = compose(limits)
            out = dict(envelope, headline=headline, reply=reply)
            seg_shown = min(len(seg_rows), limits[1] or 0)
            if wire_len(out) <= self.config.max_response_chars:
                break
        else:
            out = dict(envelope, headline=head_counts + " 표는 응답 상한을 넘어 생략 — 아래 질문으로.", reply=alarm_block)
            seg_shown = 0
        # "나머지 보여줘" after the overview pages on from the segment actually shown
        # last -- a table cut to 5 or 3 still continued from the 11th (QA F1).
        if seg_rows:
            self.pages.remember(["name", "gateway", "type"], seg_rows, seg_shown,
                                {"ok": True, "status": 200, "used": {"source": "nsx", "query": "segments"},
                                 "note": NOTE_LIST, "_unit": "개", "_follow": ["Tier-1 게이트웨이 목록 보여줘"]})
        self._last_was_kb = False
        return out

    async def _segments(self) -> Any:
        """The segment list, each record that does not say its own kind marked with its transport zone's."""
        records = await self.get_all(f"{POLICY}/infra/segments")
        await self._mark_segments(records)
        return records

    async def _mark_segments(self, records: Any) -> None:
        """An overlay segment can carry vlan_ids ["0"], and was a VLAN one for it (159, 12-29: seg-avi-data on the overlay
        zone and a Tier-1, "오버레이 세그먼트 3개" of 4). The transport zone says which it is. Read only when a segment needs it;
        unread, the segment's kind is not guessed (routes.segment_row)."""
        unsure = [r for r in records if untagged(r)] if isinstance(records, list) else []
        if not unsure:
            return
        zones = await self.get_all(f"{POLICY}{ENFORCEMENT}/transport-zones")
        kinds = {}
        for z in zones if isinstance(zones, list) else []:
            kind = str(z.get("tz_type") or "").upper()
            for key in (z.get("path"), z.get("id")):
                if key:
                    kinds[str(key)] = "overlay" if kind.startswith("OVERLAY") else "VLAN" if kind.startswith("VLAN") else ""
        for r in unsure:
            at = str(r.get("transport_zone_path") or "")
            r["_zone_kind"] = kinds.get(at) or kinds.get(leaf(at)) or ""

    async def _policies(self, route: Route):
        """A firewall policy list with its rule counts. A manager that does not take include_rule_count refuses the whole read
        (HTTP 400): the list is read as before, and the counts are said to be missing."""
        records = await self.get_all(route.path, route.params)
        if isinstance(records, dict) and records.get("status") == 400:
            records = await self.get_all(route.path)
            self._no_rule_count = not isinstance(records, dict)
        if isinstance(records, dict):
            return records, "", ""
        return [route.shape(r) for r in records], route.note, ""

    async def _rules_of_policies(self, path: str, ids: Sequence[str]) -> Dict[str, Any]:
        """The rules of each policy, or why not. One read goes first, and none after a refused account, a lost connection or the
        second time-out in a row (_lb_read's bound): each is a wait of up to a minute, or one more sign-in that is refused."""
        stopped, slow, waits = False, 0, 0

        async def one(pid: str) -> Any:
            nonlocal stopped, slow, waits
            if stopped:
                return {"error": "stopped", "not_asked": True}
            got = await self.get_all(f"{path}/{path_id(pid)}/rules")
            if isinstance(got, list):
                slow = 0
                return got
            late = _no_answer(got)
            slow, waits = (slow + 1 if late else 0), waits + late
            was = stopped
            stopped = stopped or slow > 1 or waits >= _WAITS or (_turned_away(got) and not late and got.get("status") != 500)
            return dict(got, ended=True) if stopped and not was else got
        first = [await one(p) for p in ids[:1]]
        return dict(zip(ids, first + await uplinks._together([one(p) for p in ids[1:]])))

    async def _gateways_of_policies(self, route: Route, rows: Sequence[Row]) -> str:
        """Fill `applied_to` of these gateway policies, the ones an answer shows, and return what could not be read. NSX keeps
        the gateway on the rules, not on the policy: a read a policy, so 150 policies are not read for the 15 of a page (QA
        of 1da00f90). The gateways' display names come from the two gateway lists."""
        todo = [r for r in rows if r.get("_rules_of")]
        answers = await self._rules_of_policies(route.path, [r["_rules_of"] for r in todo[:MAX_GATEWAY_POLICIES]])
        failed: Dict[str, Any] = {}
        for r in todo:
            got = answers.get(r["_rules_of"], {"error": "stopped", "not_asked": True})
            if isinstance(got, list):
                r["_scope"] = list(dict.fromkeys(str(s) for rule in got for s in (rule.get("scope") or [])))
                r["_rules_of"] = ""
                if r["rules"] == "-":
                    r["rules"] = len(got)
            else:
                r["applied_to"] = "읽지 않음" if _not_asked(got) else "읽지 못함"
                failed[str(r["name"])] = got
        named = [r for r in rows if r.get("_scope")]
        shown: Dict[str, str] = {}
        if any(_GATEWAY_PATH.match(s) for r in named for s in r["_scope"]):
            for tier in await uplinks._together([self.get_all(f"{POLICY}/infra/tier-0s"), self.get_all(f"{POLICY}/infra/tier-1s")]):
                # Unread, the id in the path stands: it is the gateway's own, only not its display name.
                shown.update({str(g.get("id", "")): str(g.get("display_name") or g.get("id", ""))
                              for g in (tier if isinstance(tier, list) else [])})
        for r in named:
            names = list(dict.fromkeys(_gateway_scope(s, shown) for s in r["_scope"]))
            r["applied_to"] = ", ".join(names[:4]) + (f" 외 {len(names) - 4}" if len(names) > 4 else "")
        if not failed:
            return ""
        # The one that ended the reads is said first (_unread).
        first = dict(sorted(failed.items(), key=lambda kv: not kv[1].get("ended")))
        return f" 규칙을 읽지 못해 적용 게이트웨이를 모르는 정책: {_unread(first, self.config.max_response_chars)}."

    async def _groups_with_counts(self, route: Route, name: str = ""):
        """Every group with how many VMs are its effective members."""
        groups = await self.get_all(route.path)
        if isinstance(groups, dict):
            return groups, "", ""
        rows = []
        # Every group is a row, read or not: the first 80 alone came back as "보안 그룹 80개" of 464, and a group after
        # them "없습니다" by its name (159, #1135). The one that was named is among the read.
        low = str(name or "").strip().lower()
        first = sorted(range(len(groups)), key=lambda i: not (low and low in str(route.shape(groups[i])["name"]).lower()))
        wanted = first[:MAX_COUNTED_GROUPS]
        answers: Dict[int, Any] = {}
        for at in range(0, len(wanted), COUNTED_AT_A_TIME):
            some = wanted[at:at + COUNTED_AT_A_TIME]
            got = await uplinks._together([
                self.get_all(f"{POLICY}/infra/domains/default/groups/{path_id(groups[i].get('id'))}/members/virtual-machines")
                for i in some])
            answers.update(zip(some, got))
            # None read, and at least half of them refused so: a group's own 404 among the 403s let all 464 go out.
            if not any(isinstance(a, list) for a in got) and 2 * sum(map(_turned_away, got)) >= len(got):
                break                                      # a refused account or a busy manager: not 464 times (with a sign-in each)
        failed: Dict[str, Any] = {}
        seen: set = set()
        for i, g in enumerate(groups):
            row = route.shape(g)
            members = answers.get(i)
            if isinstance(members, list):
                row["vms"] = len(members)
                seen.update(str(m.get("external_id") or m.get("display_name") or "") for m in members if isinstance(m, dict))
            else:
                row["vms"] = "읽지 않음" if members is None else "읽지 못함"
                if members is not None:
                    failed[str(row["name"])] = members
            rows.append(row)
        counted = [r["vms"] for r in rows if isinstance(r["vms"], int)]
        if not rows:
            return rows, route.note, ""
        said = f"멤버 VM 합계 {sum(counted)}대" if counted else "멤버 VM 수를 읽지 못했습니다"
        aside = [f"멤버를 읽은 {len(counted)}개 그룹"] if 0 < len(counted) < len(rows) else []
        if len(seen) < sum(counted):                       # one VM in two groups counts in both
            aside.append(f"그룹별 합이고 겹치는 VM 을 한 번만 세면 {len(seen)}대")
        said += f"({', '.join(aside)})" if aside else ""
        head = f"보안 그룹 {len(rows)}개 · {said}"
        if len(answers) < len(wanted):
            head += f" · 이어진 {len(got)}개를 모두 읽지 못해 멈췄고, 나머지 {len(rows) - len(answers)}개 그룹은 멤버를 읽지 않음"
        elif len(wanted) < len(rows):
            head += f" · {len(rows) - len(wanted)}개 그룹은 한 번에 읽는 수({MAX_COUNTED_GROUPS}개)를 넘어 멤버를 읽지 않음"
        if failed:
            head += f" · 멤버를 읽지 못한 그룹: {_unread(failed, self.config.max_response_chars)}"
        return rows, route.note, head

    async def _sub_collection(self, route: Route, request: str, name: str):
        """Rules of a named policy, members of a named group."""
        parent_path = route.path.split("/{id}")[0]
        parents = await self.get_all(parent_path)
        if isinstance(parents, dict):
            return parents, "", ""
        sweep = rulesweep.read(request) if route.key == "security_rules" and not name else None
        if sweep is not None and 0 < len(parents) <= rulesweep.MAX_SWEPT:
            return await self._every_rule(route, parent_path, parents, sweep)
        if route.key == "security_rules":
            special = await self._hits_or_port(route, parent_path, parents, request, name)
            if special is not None:
                return special
        subject = "정책" if route.key == "security_rules" else "그룹"
        if not name and route.key == "security_rules" and nat_asked(request):
            # "No-SNAT 규칙 있어?" asked which DFW policy (#656 N-12): a NAT rule is no firewall rule, and this server
            # reads none. Said as not read -- never as "none" -- with the firewall question kept open.
            raise _RouteError({
                "ok": True, "status": 200, "data": [],
                "used": {"source": "nsx", "query": route.key},
                "headline": ("NAT 규칙(SNAT·DNAT·No-SNAT·Reflexive NAT)은 이 도구가 읽지 않습니다 — 있는지 없는지 답할 수 "
                             "없습니다. NAT 규칙은 분산 방화벽 규칙과 다른 것으로, NSX Manager 의 각 Tier-0/Tier-1 게이트웨이 "
                             "NAT 화면에서 확인하세요. 분산 방화벽 규칙을 보려면 정책 이름으로 물어 주세요."),
                "note": ("NAT rules are not read by this server. Reply with `headline` only; do not say whether a NAT "
                         "rule exists and do not list firewall rules as NAT rules."),
                "next": ["Tier-0 게이트웨이 목록 보여줘", "분산 방화벽 정책 목록 보여줘"],
            })
        if not name and route.key == "security_rules" and _host_pair_headline(request, ""):
            # "esx08 과 esx09 사이 방화벽 규칙": no name was lifted; the question is not "which policy" (159, 11-24).
            raise _RouteError({
                "ok": True, "status": 200, "data": [],
                "used": {"source": "nsx", "query": route.key},
                "headline": _host_pair_headline(request, ""),
                "note": ("The names are hosts, and a firewall rule is a VM's, not a host pair's; do not look for a policy "
                         "of that name. Reply with `headline` only."),
                "next": ["분산 방화벽 정책 목록 보여줘"],
            })
        if not name:
            # Which one? Offer the parents by name rather than guessing.
            names = [p.get("display_name") or p.get("id") for p in parents][:12]
            raise _RouteError({
                "ok": True, "status": 200, "data": [],
                "used": {"source": "nsx", "query": route.key},
                "headline": (f"어느 {subject}의 {route.subject}인지 이름을 알려 주세요."
                             + (f" 정책이 {len(parents)}개라 한 번에 모두 읽지 않았습니다({rulesweep.MAX_SWEPT}개까지 읽음)." if sweep is not None and parents else "")),
                "note": ("The question names no parent object. Reply with "
                         "`headline` and list `candidates` as the choices."),
                "candidates": names,
                # One chip that lists them, never the first three names NSX happens to hold: "DFW 룰 확인해줘" offered
                # "sc-showcase 규칙 보여줘" (159, 2026-11-10, #420). A name is a chip only when the user said it or the
                # answer's table shows it; the names stay in `candidates`, which the model reads.
                "next": [f"{'분산 방화벽 정책' if subject == '정책' else '보안 그룹'} 목록 보여줘"],
            })
        wanted = name.lower()
        picked = [p for p in parents
                  if str(p.get("display_name", "")).lower() == wanted or str(p.get("id", "")).lower() == wanted]
        if not picked:
            picked = [p for p in parents
                      if wanted in str(p.get("display_name", "")).lower() or wanted in str(p.get("id", "")).lower()]
        if not picked:
            listing = f"{'분산 방화벽 정책' if subject == '정책' else '보안 그룹'} 목록 보여줘"
            vc_object = _vc_object_headline(name, subject)
            host_pair = _host_pair_headline(request, name) if route.key == "security_rules" and not vc_object else ""
            read_too = ""
            if route.key == "security_rules" and not vc_object and not host_pair and 0 < len(parents) <= rulesweep.MAX_SWEPT:
                found, read_too = await self._rules_called(route, parent_path, parents, name)
                if found is not None:
                    return found
            raise _RouteError({
                "ok": True, "status": 200, "data": [],
                "used": {"source": "nsx", "query": route.key}, "resolved_name": name,
                "headline": (vc_object or host_pair or _vm_rules_headline(request, name, route.key)
                             or f"'{name}' 이름의 {subject}(은)는 없습니다.") + read_too,
                "note": (("The name is a vCenter managed-object id, not an NSX object's name; do not try it again as a "
                          "name. " if vc_object else
                          "The names are hosts, and a firewall rule is a VM's, not a host pair's; do not look for a policy "
                          "of that name. " if host_pair else "No parent object by that name. ") + "Reply with `headline` only."),
                "next": (["세그먼트 목록 보여줘"] if vc_object else []) + [listing],
            })
        parent = picked[0]
        path = route.path.replace("{id}", path_id(parent.get("id")))
        records = await self.get_all(path)
        if isinstance(records, dict):
            return records, "", ""
        rows = [route.shape(r) for r in records]
        label = parent.get("display_name") or parent.get("id")
        head = f"{label}: {route.subject} {len(rows)}{route.unit}"
        if route.key == "security_rules":
            rows.sort(key=lambda r: (r.get("seq") is None, r.get("seq") or 0))
            head = f"{label} 정책의 규칙 {len(rows)}개 (평가 순서대로)"
        return rows, route.note, head

    async def _hits_or_port(self, route: Route, path: str, policies: List[Dict[str, Any]], request: str, name: str):
        """The answer of "안 쓰는 규칙", "히트 카운트" and "22번 포트 여는 규칙" (ruleuse.py), None for another sentence or a policy that
        is not there."""
        hits, port = ruleuse.asks_hits(request), ruleuse.asks_port(request)
        if not hits and port is None:
            return None
        if hits == "hits":
            raise _RouteError({"ok": True, "status": 200, "data": [], "used": {"source": "nsx", "query": route.key},
                               "headline": ruleuse.hits_line("분산 방화벽"),
                               "note": "Hit counts are not read by this server. Reply with `headline` only; do not call any rule used or unused.",
                               "next": ["비활성화된 방화벽 규칙 보여줘", "분산 방화벽 정책 목록 보여줘"]})
        wanted = name.strip().lower()
        if not wanted and ruleuse.policy_unknown(request):
            return None
        if wanted:
            def called(p: Dict[str, Any]) -> List[str]:
                return [str(p.get("display_name") or "").lower(), str(p.get("id") or "").lower()]
            policies = ([p for p in policies if wanted in called(p)] or [p for p in policies if any(wanted in c for c in called(p))])
            if not policies:
                return None
        names = [str(p.get("display_name") or p.get("id")) for p in policies]
        # "web 정책" of web-front and web-back: both are read and both are said; the first one alone answered "0개".
        where = (f"분산 방화벽 정책 {len(policies)}개" if not wanted else f"{names[0]} 정책" if len(names) == 1 else
                 f"이름에 '{name.strip()}' 이(가) 든 정책 {len(names)}개({', '.join(names[:4])}{' 등' if len(names) > 4 else ''})")
        if len(policies) > rulesweep.MAX_SWEPT:
            raise _RouteError({"ok": True, "status": 200, "data": [], "used": {"source": "nsx", "query": route.key},
                               "headline": ((ruleuse.NOT_READ + ". ") if hits else "") + f"어느 정책의 규칙인지 이름을 알려 주세요. {'이름에 그 말이 든 ' if wanted else ''}정책이 {len(policies)}개라 "
                                           f"한 번에 모두 읽지 않았습니다({rulesweep.MAX_SWEPT}개까지 읽음).",
                               "note": "The question names no single policy. Reply with `headline` and list `candidates` as the choices.",
                               "candidates": names[:12], "next": ["분산 방화벽 정책 목록 보여줘"]})
        if not policies:
            return None
        policies = sorted(policies, key=_policy_order)
        answers = await self._rules_of_policies(path, [str(p.get("id")) for p in policies])
        failed = {str(p.get("display_name") or p.get("id")) if len(policies) == 1 else f"{p.get('display_name') or p.get('id')}[{p.get('id')}]": answers[str(p.get("id"))]
                  for p in policies if not isinstance(answers.get(str(p.get("id"))), list)}
        if len(failed) == len(policies):
            return next(a for a in failed.values() if not _not_asked(a)), "", ""
        if failed:
            where = f"{'분산 방화벽 ' if not wanted else ''}정책 {len(policies)}개 중 읽은 {len(policies) - len(failed)}개"
        if hits:
            rows, read, _ = rulesweep.rows(ruleuse.OFF, policies, answers, route.shape, _user_tz())
            head = ruleuse.unused_line(len(rows), read, where)
        else:
            services = await self.get_all(f"{POLICY}/infra/services")
            known = {str(s.get("path") or f"/infra/services/{s.get('id')}"): s for s in services} if isinstance(services, list) else {}
            rows, seen = ruleuse.port_rows(port, policies, answers, known, route.shape)
            head = ruleuse.port_line(port, len(rows), seen, where)
            if not isinstance(services, list):
                head += " 서비스 정의 목록을 읽지 못했습니다."
        if failed:
            first = dict(sorted(failed.items(), key=lambda kv: not kv[1].get("ended")))
            head += f" 규칙을 읽지 못한 정책: {_unread(first, self.config.max_response_chars)}."
        return rows, "Rules of the distributed firewall; `policy` is the one each is in. Reply with `headline` first and keep the order.", head

    async def _rules_called(self, route: Route, path: str, policies: List[Dict[str, Any]], name: str):
        """(the answer with the rules of that name, of whichever policy; None and what to say of the reading where there is none): "sc-deny-http
        규칙 보여줘" was "그 이름의 정책은 없습니다" over the rule of that name (158, 12-29)."""
        policies = sorted(policies, key=_policy_order)
        answers = await self._rules_of_policies(path, [str(p.get("id")) for p in policies])
        failed = {str(p.get("display_name") or p.get("id")): answers.get(str(p.get("id"))) for p in policies if not isinstance(answers.get(str(p.get("id"))), list)}
        wanted = name.strip().lower()
        rows = [{"policy": p.get("display_name") or p.get("id"), **route.shape(r)} for p in policies for r in (answers.get(str(p.get("id"))) or []) if str(p.get("display_name") or p.get("id")) not in failed
                and wanted in (str(r.get("display_name") or "").lower(), str(r.get("id") or "").lower())]
        aside = f" 규칙을 읽지 못한 정책이 있습니다({', '.join(list(failed)[:3])}{f' 외 {len(failed) - 3}개' if len(failed) > 3 else ''})." if failed else ""
        if not rows:
            return None, aside                             # not "그 이름의 규칙도 없습니다": under a VM's name it reads as a VM no rule is on
        where = ", ".join(dict.fromkeys(str(r["policy"]) for r in rows))
        return (rows, "The firewall rules of that name; `policy` is the one each is in.", f"'{name}' 은(는) 정책이 아니라 {where} 정책의 규칙 이름입니다 — {len(rows)}개.{aside}"), ""

    async def _every_rule(self, route: Route, path: str, policies: List[Dict[str, Any]], ask: "rulesweep.Ask"):
        """The rules of every policy that hold what the sentence asks (rulesweep.py)."""
        policies = sorted(policies, key=_policy_order)
        answers = await self._rules_of_policies(path, [str(p.get("id")) for p in policies])
        names = [str(p.get("display_name") or p.get("id")) for p in policies]
        # Two policies can share a display name: by the name alone the second hid the first, and one too many counted as read.
        failed = {n if names.count(n) == 1 else f"{n}[{p.get('id')}]": answers[str(p.get("id"))] for n, p in zip(names, policies)
                  if not isinstance(answers.get(str(p.get("id"))), list)}
        if len(failed) == len(policies):
            return next(a for a in failed.values() if not _not_asked(a)), "", ""
        rows, read, undated = rulesweep.rows(ask, policies, answers, route.shape, _user_tz())
        head = rulesweep.headline(ask, len(rows), read, len(policies), len(failed), undated)
        if failed:
            first = dict(sorted(failed.items(), key=lambda kv: not kv[1].get("ended")))
            head += f" 규칙을 읽지 못한 정책: {_unread(first, self.config.max_response_chars)}."
        return rows, "The rules of every distributed firewall policy; `policy` is the one each is in. Keep the order.", head

    async def _transport_nodes(self, route: Route):
        nodes = await self.get_all(f"{MANAGER}/transport-nodes")
        if isinstance(nodes, dict):
            return nodes, "", ""
        states = await self.get_all(f"{MANAGER}/transport-nodes/state")
        by_id: Dict[str, Dict[str, Any]] = {}
        if isinstance(states, list):
            for s in states:
                by_id[str(s.get("transport_node_id", ""))] = s
        rows = []
        for n in nodes:
            row = route.shape(n)
            s = by_id.get(str(n.get("id", "")), {})
            row["state"] = s.get("state", "") or s.get("node_deployment_state", {}).get("state", "") \
                if isinstance(s.get("node_deployment_state"), dict) else s.get("state", "")
            # An empty cell was dropped by the model's rewrite and the three hosts without a state
            # record read as "success" (159, 2026-10-30). A visible "-" keeps the column and the doubt.
            row["state"] = row["state"] or "-"
            mm = s.get("maintenance_mode_state") or s.get("maintenance_mode") or ""
            row["maintenance"] = mm if mm not in ("DISABLED", "") else ""
            rows.append(row)
        missing = sum(1 for r in rows if r["state"] == "-")
        note = route.note + (f" {missing} node(s) have no state record ('-'): say their state is unknown, "
                             "not success." if missing else "")
        return rows, note, ""

    # ------------------------------------------------------------ edges
    async def _edge_nodes(self) -> Any:
        """Edge transport nodes (id, name) or an error dict."""
        nodes = await self.get_all(f"{MANAGER}/transport-nodes")
        if isinstance(nodes, dict):
            return nodes
        edges = []
        for n in nodes:
            info = n.get("node_deployment_info") or {}
            if info.get("resource_type") == "EdgeNode":
                edges.append(n)
        return edges

    async def _edge_cluster_members(self, route: Route, request: str, name: str):
        """The member edge nodes of a named edge cluster (all clusters when
        none is named), each with its realized state."""
        clusters = await self.get_all(f"{MANAGER}/edge-clusters")
        if isinstance(clusters, dict):
            return clusters, "", ""
        # The cluster named in the sentence. `name_in_sentence` gives up when
        # the sentence holds two name-like tokens ("EC-01 ... VIRTUAL_MACHINE"),
        # so try every token against the cluster names.
        tokens = [name] if name else [m.group(1) for m in _NAME_TOKEN.finditer(request or "")]
        wanted = ""
        for token in tokens:
            t = token.lower()
            if any(t in str(c.get("display_name", "")).lower() or t == str(c.get("id", "")).lower()
                   for c in clusters):
                wanted = t
                break
        if not wanted and len(tokens) == 1:
            wanted = tokens[0].lower()          # named, but no such cluster: say so below
        picked = clusters
        if wanted:
            picked = [c for c in clusters
                      if wanted in str(c.get("display_name", "")).lower()
                      or wanted == str(c.get("id", "")).lower()]
            if not picked:
                names = [c.get("display_name") or c.get("id") for c in clusters][:12]
                raise _RouteError({
                    "ok": True, "status": 200, "data": [],
                    "used": {"source": "nsx", "query": route.key},
                    "headline": f"'{wanted}' 이름의 엣지 클러스터는 없습니다.",
                    "note": "No edge cluster by that name. Reply with `headline` and list `candidates`.",
                    "candidates": names,
                    "next": ["엣지 클러스터 목록 보여줘"],     # the names are in `candidates`, not chips (#420)
                })
        nodes = await self.get_all(f"{MANAGER}/transport-nodes")
        if isinstance(nodes, dict):
            return nodes, "", ""
        states = await self.get_all(f"{MANAGER}/transport-nodes/state")
        by_id = {str(n.get("id", "")): n for n in nodes}
        state_of = {str(s.get("transport_node_id", "")): s for s in states} if isinstance(states, list) else {}
        rows = []
        for c in picked:
            cname = c.get("display_name") or c.get("id")
            for m in c.get("members") or []:
                node_id = str(m.get("transport_node_id", ""))
                n = by_id.get(node_id, {})
                info = n.get("node_deployment_info") or {}
                st = state_of.get(node_id, {})
                rows.append({
                    "name": n.get("display_name") or node_id,
                    "cluster": cname,
                    "ip": ", ".join(info.get("ip_addresses") or []),
                    "state": st.get("state", ""),
                    "maintenance": st.get("maintenance_mode_state", ""),
                })
        head = (f"{picked[0].get('display_name') or picked[0].get('id')} 엣지 클러스터의 멤버 노드 {len(rows)}대"
                if wanted and picked else f"엣지 클러스터 {len(picked)}개 · 멤버 노드 {len(rows)}대")
        return rows, route.note, head

    async def _edge_status(self, route: Route, request: str):
        edges = await self._edge_nodes()
        if isinstance(edges, dict):
            return edges, "", ""
        want_bgp = bool(re.search(r"bgp|피어|peer|neighbor|이웃", request or "", re.I))
        peers: Dict[str, List[Dict[str, Any]]] = {}
        statuses: Any = []
        if want_bgp:
            statuses = await self._bgp_statuses()
            if isinstance(statuses, list):
                for st in statuses:
                    peers.setdefault(_edge_key(st), []).append(st)
        rows = []
        estimated = False
        for n in edges:
            node_id = str(n.get("id", ""))
            name = n.get("display_name") or node_id
            # The cached status (the default) came back without `cpu_usage`
            # on the lab's 9.1 edges -- memory, load and uptime only
            # (2026-10-08); `source=realtime` reads the node. Fall back to
            # the cached copy when realtime is refused.
            live = await self.get(f"{MANAGER}/transport-nodes/{path_id(node_id)}/node/status",
                                  {"source": "realtime"})
            good = lambda d: isinstance(d, dict) and not d.get("error")
            if good(live) and live.get("cpu_usage"):
                st = live
            else:
                cached = await self.get(f"{MANAGER}/transport-nodes/{path_id(node_id)}/node/status")
                if good(cached) and good(live):
                    st = dict(cached, **{k: v for k, v in live.items() if v not in (None, "", [], {})})
                else:
                    st = cached if good(cached) else live
            row: Dict[str, Any] = {"name": name}
            if isinstance(st, dict) and not st.get("error"):
                log.debug("edge status %s: keys %s", name, sorted(st.keys())[:40])
                cpu = st.get("cpu_usage") or {}
                row["cpu_dpdk"] = _pct(cpu.get("avg_cpu_core_usage_dpdk"))
                row["cpu"] = _pct(cpu.get("avg_cpu_core_usage_non_dpdk"))
                total, used = st.get("mem_total"), st.get("mem_used")
                row["mem"] = _pct(100.0 * used / total) if total and used is not None else ""
                load = st.get("load_average") or []
                row["load"] = f"{load[0]:.2f}" if load else ""
                # The 9.1 manager reports no CPU percentage for an edge --
                # node/status carries cpu_cores, load_average, memory and
                # file systems only (lab, 2026-10-08). The 1-minute load
                # per core is the closest honest figure: 0.27 on 4 cores is
                # 7% of the node busy. Named so in `note` and `headline`.
                if not row["cpu"] and load and st.get("cpu_cores"):
                    row["cpu"] = _pct(100.0 * float(load[0]) / float(st["cpu_cores"]))
                    estimated = True
                row["disk"] = _disk_pct(st)
                row["uptime"] = _duration_ms(st.get("uptime"))
            else:
                row["cpu_dpdk"] = row["cpu"] = row["mem"] = row["load"] = row["disk"] = row["uptime"] = ""
                row["error"] = (st or {}).get("detail", "status unavailable") if isinstance(st, dict) else ""
            if want_bgp:
                # edge_path ends with the edge node id on 9.x; fall back to
                # the display name when a build ends it with that instead.
                mine = list(peers.get(node_id, [])) or list(peers.get(name, []))
                up = [p for p in mine if str(p.get("connection_state", "")).upper() == "ESTABLISHED"]
                down = [f"{p.get('neighbor_address', '?')} {p.get('connection_state', '?')}"
                        for p in mine if p not in up]
                row["bgp"] = (f"{len(up)}/{len(mine)} ESTABLISHED" + (f" ({', '.join(down)})" if down else "")) \
                    if mine else "peers: 0"
            rows.append(row)
        head = ""
        if want_bgp and isinstance(statuses, list):
            up_all = sum(1 for st in statuses if str(st.get("connection_state", "")).upper() == "ESTABLISHED")
            head = f"엣지 노드 {len(rows)}대 · BGP 피어 {len(statuses)}개 중 {up_all}개 ESTABLISHED"
        elif rows:
            head = f"엣지 노드 {len(rows)}대"
        columns_note = route.note if want_bgp else route.note.split("; `bgp`")[0] + "."
        if estimated:
            columns_note += (" `cpu` here is the 1-minute load average per core "
                             "(load/cores): this manager reports no CPU percentage for "
                             "edge nodes. Say so in one short phrase when you read the table.")
            if head:
                head += " · CPU 는 코어당 부하(load/cores) 기준"
            if rows:
                # The precise figure lives in VCF Operations, which sits on
                # the same agent: offer it, by the first node's name so the
                # sentence resolves there on its own (2026-10-08).
                self._ops_offer = f"VCF Operations 에서 {rows[0]['name']} CPU 사용률 알려줘"
        if rows:
            # Operations answers the same node with its own metric (a 5-minute series, averaged over the window):
            # CPU 8.9 % there and 4 % here, memory 65.5 % and 59 % (lab, 2026-11-19). Two numbers for one node with
            # no word on which is which read as a fault in one of the tools.
            columns_note += (" These values are what NSX Manager reads from the node now (a snapshot); VCF Operations "
                             "reports its own metric as a 5-minute series, so the two need not match. "
                             "Say so in one short phrase when you read the table.")
            head += (" · " if head else "") + EDGE_BASIS
        # Columns nothing filled (cpu_dpdk, disk ...) are dropped: an empty
        # column is a question the reader cannot answer.
        for col in list(route.columns):
            if rows and all(not r.get(col) for r in rows):
                for r in rows:
                    r.pop(col, None)
        return rows, columns_note, head

    async def _bgp_statuses(self, t0s: Any = None, unread: Optional[Dict[str, str]] = None) -> Any:
        """Every BGP neighbor status under every Tier-0 locale service.

        `unread` takes, by Tier-0 id, why its neighbours could not be read: a refused read is no "no neighbours"."""
        if t0s is None:
            t0s = await self.get_all(f"{POLICY}/infra/tier-0s")
        if isinstance(t0s, dict):
            return t0s
        unread = {} if unread is None else unread
        out: List[Dict[str, Any]] = []
        for t0 in t0s[:MAX_T0S]:
            t0_id = t0.get("id")
            services = await self.get_all(f"{POLICY}/infra/tier-0s/{path_id(t0_id)}/locale-services")
            if isinstance(services, dict):
                unread[str(t0_id)] = read_failure(services)
                continue
            for ls in services:
                statuses = await self.get_all(
                    f"{POLICY}/infra/tier-0s/{path_id(t0_id)}/locale-services/{path_id(ls.get('id'))}/bgp/neighbors/status")
                if isinstance(statuses, dict):
                    unread[str(t0_id)] = read_failure(statuses)
                    continue
                for st in statuses:
                    st = dict(st)
                    st.setdefault("tier0_path", t0.get("path", f"/infra/tier-0s/{t0_id}"))
                    st["_tier0_id"] = str(t0_id)
                    out.append(st)
        return out

    async def _bgp_neighbors(self, route: Route, request: str = "", name: str = ""):
        t0s = await self.get_all(f"{POLICY}/infra/tier-0s")
        if isinstance(t0s, dict):
            return t0s, "", ""
        shown = {str(t.get("id")): str(t.get("display_name") or t.get("id")) for t in t0s}
        # A name is a Tier-0's (only that one is read) or an Edge node's; the rows have no `name` to filter by, so every
        # name was "없습니다" here.
        wanted = (name or "").strip().lower()
        mine = [t for t in t0s if wanted and wanted in (str(t.get("id")).lower(), shown[str(t.get("id"))].lower())]
        edges = await self._edge_nodes()
        if wanted and not mine and isinstance(edges, dict):
            return edges, "", ""                           # whether it is an Edge node's name is not known
        on_edge = [n for n in filter_by_name([{"name": str(n.get("display_name") or n.get("id"))} for n in edges], wanted)] \
            if wanted and not mine else []
        if wanted and not mine and not on_edge:
            mine = [t for t in t0s if wanted in shown[str(t.get("id"))].lower()]
        unread: Dict[str, str] = {}
        statuses = await self._bgp_statuses(mine or t0s, unread)
        names = {str(n.get("id", "")): (n.get("display_name") or n.get("id"))
                 for n in edges} if isinstance(edges, list) else {}
        rows = []
        ages = [st.get("time_since_established") for st in statuses if str(st.get("connection_state") or "").upper() == "ESTABLISHED"]
        ages = [a for a in ages if isinstance(a, (int, float)) and not isinstance(a, bool) and a > 0]
        for st in statuses:
            key = _edge_key(st)
            rows.append({
                "edge": names.get(key, key),
                "neighbor": st.get("neighbor_address", ""),
                "remote_as": st.get("remote_as_number", ""),
                "state": st.get("connection_state", ""),
                "source": st.get("source_address", ""),
                "in_prefix": st.get("total_in_prefix_count", ""),
                "out_prefix": st.get("total_out_prefix_count", ""),
                "since": _duration_ms(st.get("time_since_established")),
                "drops": st.get("connection_drop_count", ""),
                "tier0": leaf(st.get("tier0_path", "")),
                "_tier0_id": st["_tier0_id"],
            })
        not_read = " · ".join(f"{shown.get(i, i)}: {why}" for i, why in list(unread.items())[:3]) \
            + (f" 외 {len(unread) - 3}개" if len(unread) > 3 else "")
        if wanted and not mine:
            of_edges = {n["name"] for n in on_edge}
            rows = [r for r in rows if r["edge"] in of_edges or str(r["neighbor"]).lower() == wanted]
            if not rows and not on_edge:
                kind = "Tier-0 게이트웨이" if re.search(r"(?<![a-z0-9])(?:t0|tier-?0)(?![0-9])", wanted) else route.subject
                raise _RouteError({
                    "ok": True, "status": 200, "data": [], "resolved_name": name,
                    "used": {"source": "nsx", "query": route.key, "path": route.path},
                    "headline": f"'{name}' 이름의 {kind}(은)는 없습니다."
                                + (f" BGP 이웃을 읽지 못한 Tier-0 이 있습니다({not_read})." if unread and kind == route.subject else ""),
                    "note": "No object by that name. Reply with `headline` only and offer the items in `next`.",
                    "next": [f"{kind} 목록 보여줘"]})
        rows.sort(key=lambda r: (r["edge"], r["neighbor"]))

        def up_of(some: List[Row]) -> int:
            return sum(1 for r in some if str(r["state"]).upper() == "ESTABLISHED")
        said = [shown[str(t.get("id"))] for t in mine] or [n["name"] for n in on_edge]
        whose = f"{', '.join(said[:3])}{f' 외 {len(said) - 3}개' if len(said) > 3 else ''} 의 BGP 이웃" if said else "BGP 피어"
        head = f"{whose} {len(rows)}개 중 {up_of(rows)}개 ESTABLISHED" if rows else ""
        if not rows and unread:
            head = f"{whose} 상태를 읽지 못했습니다 — {not_read}. 이웃이 없다는 뜻이 아닙니다."
        elif not rows and said:
            head = f"{whose}이 없습니다(NSX 의 이웃 상태 조회가 0개)."
        elif unread:
            head += f" · 읽지 못한 Tier-0 이 있습니다({not_read})"
        if rows and not wanted and len(t0s) > 1 and tier0_bgp_asked(request):
            each = []
            for t in t0s[:MAX_T0S]:
                own = [r for r in rows if r["_tier0_id"] == str(t.get("id"))]
                each.append(f"{shown[str(t.get('id'))]} " + (f"{up_of(own)}/{len(own)}" if own else
                                                             "읽지 못함" if str(t.get("id")) in unread else "이웃 없음"))
            head += f" ({', '.join(each)})"
        if len(mine or t0s) > MAX_T0S and head:
            head += f" · Tier-0 {len(mine or t0s)}개 중 앞의 {MAX_T0S}개만 읽었습니다"
        for r in rows:
            r.pop("_tier0_id")
        if rows and asked_short.of_the_past(request):
            head = asked_short.past_bgp(head, _duration_ms(min(ages)) if ages and not wanted else "", [r["drops"] for r in rows])
        return rows, route.note, head

    # ------------------------------------------------------------ DFW path
    async def _dfw_between(self, route: Route, request: str, name: str):
        """The DFW rules whose source or destination covers one of two VMs.

        Policies are read in evaluation order -- category (Ethernet,
        Emergency, Infrastructure, Environment, Application) first, then the
        policy's sequence number, then the rule's -- so "first match decides"
        is read in the order the data plane uses. Only the groups a live rule
        refers to are looked up for membership (the others cannot decide
        anything), and when a cap is hit the headline says so instead of
        answering "0 rules" from a partial read (showcase QA, 2026-10-20).
        """
        vms = await self.get_all(f"{MANAGER}/fabric/virtual-machines")
        if isinstance(vms, dict):
            return vms, "", ""
        named = _vms_named(request, name, vms)
        if len(named) < 2:
            missing = _dfw_names_missing(route, request, name, vms, named)
            if gateway_blamed(request) and missing.get("headline"):
                # The gateway the operator blamed is said here too: "DFW 가능성 낮음" alone left it unanswered (review R749-3).
                missing["headline"] = await self._gateway_glance() + " · " + missing["headline"]
            raise _RouteError(missing)
        a, b = named[0], named[1]
        inherited, self._inherited = bool(self._inherited), []
        self._pair, self._pair_at = [a, b], time.time()
        policies = await self.get_all(f"{POLICY}/infra/domains/default/security-policies")
        if isinstance(policies, dict):
            return policies, "", ""
        policies.sort(key=_policy_order)
        cuts: List[str] = []
        if len(policies) > MAX_POLICIES:
            cuts.append(f"정책 {len(policies)}개 중 앞 {MAX_POLICIES}개만 봄")
        # Every live rule of every policy read, with its policy; the group
        # paths those rules name are the only groups worth a membership call.
        live: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        referenced: set = set()
        for pol in policies[:MAX_POLICIES]:
            rules = await self.get_all(
                f"{POLICY}/infra/domains/default/security-policies/{path_id(pol.get('id'))}/rules")
            if isinstance(rules, dict):
                continue
            rules.sort(key=lambda r: (r.get("sequence_number") is None, r.get("sequence_number") or 0))
            for r in rules:
                if r.get("disabled"):
                    continue
                live.append((pol, r))
                for side in (r.get("source_groups"), r.get("destination_groups")):
                    referenced |= {str(x) for x in (side or []) if str(x) != "ANY"}
        groups = await self.get_all(f"{POLICY}/infra/domains/default/groups")
        if isinstance(groups, dict):
            return groups, "", ""
        wanted = [g for g in groups
                  if (g.get("path") or f"/infra/domains/default/groups/{g.get('id')}") in referenced]
        if len(wanted) > MAX_GROUPS:
            cuts.append(f"규칙이 가리키는 그룹 {len(wanted)}개 중 앞 {MAX_GROUPS}개만 봄")
        member_of: Dict[str, List[str]] = {a["name"]: [], b["name"]: []}
        for g in wanted[:MAX_GROUPS]:
            members = await self.get_all(
                f"{POLICY}/infra/domains/default/groups/{path_id(g.get('id'))}/members/virtual-machines")
            if isinstance(members, dict):
                continue
            ids = {str(m.get("external_id", "")) for m in members} | \
                  {str(m.get("display_name", "")).lower() for m in members}
            for vm in (a, b):
                if vm["external_id"] in ids or vm["name"].lower() in ids:
                    member_of[vm["name"]].append(g.get("path") or f"/infra/domains/default/groups/{g.get('id')}")
        # A group is shown by the name the NSX UI shows: a group made as
        # "DFW-test" and renamed "sc-src" keeps the id in its path, and the
        # rule table read "DFW-test" (159, issue #33).
        shown_name = {}
        for g in groups:
            path = g.get("path") or f"/infra/domains/default/groups/{g.get('id')}"
            if g.get("display_name"):
                shown_name[path] = str(g["display_name"])

        def label(paths: Any) -> str:
            items = paths or []
            return ", ".join("ANY" if p == "ANY" else shown_name.get(str(p), leaf(p)) for p in items) or "ANY"

        rows = []
        for pol, r in live:
            src = _side(r.get("source_groups"), member_of, a["name"], b["name"], r.get("sources_excluded"))
            dst = _side(r.get("destination_groups"), member_of, a["name"], b["name"], r.get("destinations_excluded"))
            hit = _hits(src, dst)
            if not hit:
                continue
            base = rule_row(r)
            l2 = str(pol.get("category") or "") == "Ethernet"
            rows.append({
                "category": "Ethernet (L2)" if l2 else (pol.get("category") or ""),
                "policy": pol.get("display_name") or pol.get("id"),
                "seq": base["seq"], "rule": base["name"],
                "source": label(r.get("source_groups")), "destination": label(r.get("destination_groups")),
                "services": base["services"], "action": base["action"],
                "pair": hit,
                "_l2": l2,
            })
        # L2 (Ethernet) and L3 rules are evaluated separately: a Default
        # Layer2 ALLOW on top read as "ALLOW comes first, so allowed" over an
        # L3 REJECT (159, issue #33). L3 rows first, in their order; the L2
        # rows after them, marked; "첫 매치" is said of L3 only.
        l3_rows = [r for r in rows if not r["_l2"]]
        l2_rows = [r for r in rows if r["_l2"]]
        rows = l3_rows + l2_rows
        for r in rows:
            r.pop("_l2", None)
        def _blocking(group: List[Dict[str, Any]]) -> int:
            return sum(1 for r in group if str(r["action"]).upper() in ("DROP", "REJECT"))
        if rows:
            # One line for the count, then one line per kind of rule (the three clauses of the old one-line headline --
            # count, DROP/REJECT, how L3 and L2 are evaluated -- were read as one run-on sentence, 159 11-23).
            lines = [f"'{a['name']}' 와 '{b['name']}' 에 걸리는 분산 방화벽 규칙 {len(rows)}개"]
            if l3_rows:
                lines.append(f"- L3 {len(l3_rows)}개 (DROP/REJECT {_blocking(l3_rows)}개) -- "
                             "평가 순서대로(카테고리 → 정책 → 규칙), 첫 매치가 결정")
            else:
                lines.append("- L3 는 읽은 범위에 걸리는 규칙이 없습니다" if cuts else "- L3 에는 걸리는 규칙이 없습니다")
            if l2_rows:
                lines.append(f"- L2(Ethernet) {len(l2_rows)}개 (DROP/REJECT {_blocking(l2_rows)}개) -- "
                             "L3 와 따로 평가돼 표 아래쪽에")
            if cuts:
                # A partial read is not "none": say what was not looked at.
                lines.append("- " + ", ".join(cuts) + " -- 걸리는 규칙이 더 있을 수 있음")
            head = "\n".join(lines)
        else:
            head = (f"'{a['name']}' 와 '{b['name']}' 에 걸리는 분산 방화벽 규칙이 없습니다 "
                    f"(그룹 소속: {a['name']} {len(member_of[a['name']])}개, {b['name']} {len(member_of[b['name']])}개)")
            if cuts:
                head += " · " + ", ".join(cuts) + " -- 걸리는 규칙이 더 있을 수 있음"
        off = await self._dfw_off(a, b)
        if off:
            # The rules are published, but a DFW switched off where the VMs
            # run enforces none of them: the same table read "this rule is
            # blocking" while HTTP went through (159, issue #33 item 4).
            head = off + " " + head
        if gateway_fine(request):
            # "게이트웨이로는 통신이 되는데 …" (#383): taken as a clue, and said, so that the table is not read as
            # an answer about the gateway either.
            # Neutral words: the fixed "게이트웨이로는 통신이 된다는 말씀은" was put on "게이트웨이 쪽은 정상입니다" and
            # "gateway 는 문제 없어" too, words the operator did not say (admin QA on #505, F3).
            head = ("게이트웨이는 정상이라고 하신 부분은 단서로 보고 두 VM 사이에 걸리는 분산 방화벽 규칙만 봤습니다"
                    "(게이트웨이·라우팅 경로는 이 표에 없음) · " + head)
        elif gateway_blamed(request):
            # #656 N-04 (admin decision 11-19): a gateway that fails or was asked about, beside two VMs that fail with each
            # other: the two VMs are checked, and what NSX says of the gateways and their Edges is the line above.
            head = await self._gateway_glance() + " · " + head
        if inherited:
            head = "직전에 물으신 두 VM 기준입니다 · " + head
        return rows, route.note, head

    async def _gateway_glance(self) -> str:
        """One line on the gateways for a sentence that blamed them: Tier-0/1 counts and the Edge transport nodes' state.
        What was not read is said so, never counted as fine."""
        bits = []
        for label, path in (("Tier-0", f"{POLICY}/infra/tier-0s"), ("Tier-1", f"{POLICY}/infra/tier-1s")):
            got = await self.get_all(path)
            bits.append(f"{label} 읽지 못함" if isinstance(got, dict) else f"{label} {len(got)}개")
        edges = await self._edge_nodes()
        states = await self.get_all(f"{MANAGER}/transport-nodes/state")
        if isinstance(edges, dict) or isinstance(states, dict):
            bits.append("Edge 노드 상태 읽지 못함")
        elif edges:
            by_id = {str(x.get("transport_node_id", "")): str(x.get("state") or "") for x in states}
            seen = [by_id.get(str(e.get("id", "")), "") for e in edges]
            bad = [str(e.get("display_name") or e.get("id")) + f"({st or '상태 없음'})"
                   for e, st in zip(edges, seen) if st.lower() != "success"]
            # transport-nodes/state is the node's configuration state (realization), not its data plane or HA: said as
            # that, so "success" is not read as "the Edge is fine" by someone who said the gateway does not answer (R749-5).
            # Under a small cap the names of the Edges that are not success go too, only their number stays: with the
            # "more" flag #745 added to a cut table this line was 1,014 under a 1,000 cap (merged tree, A's review R749-9).
            small = int(self.config.max_response_chars) < GLANCE_FULL_CAP
            who = (f" -- 그 밖 {len(bad)}개" if small else f" -- 그 밖: {', '.join(bad[:3])}{' 외' if len(bad) > 3 else ''}") if bad else ""
            bits.append(f"Edge 노드 {len(edges)}개 중 구성 상태(realization) success {len(edges) - len(bad)}개"
                        + who + "; 실행·HA 상태는 읽지 않음")
        else:
            bits.append("Edge 노드 0개")
        line = "게이트웨이를 의심하신 부분 -- NSX 가 본 게이트웨이: " + ", ".join(bits)
        # The fitter trims rows, columns and `next`, never the headline: at a small cap the pointer to the other questions
        # goes, the counts and "실행·HA 상태는 읽지 않음" stay (review R749-8: 1,034 at a 1,000 cap).
        if int(self.config.max_response_chars) < GLANCE_FULL_CAP:
            return line
        return line + " (게이트웨이 경로·BGP 는 이 표에 없음; '게이트웨이 목록 보여줘'·'Edge 노드 상태 보여줘'·'BGP 피어 상태 보여줘' 로)"

    async def _dfw_off(self, a: Dict[str, str], b: Dict[str, str]) -> str:
        """The first words of a dfw_between answer when the distributed
        firewall does not run where the two VMs are, or "" when it does or
        it cannot be told. Never a guess: an unreadable setting says nothing.

        Reads the global switch (infra/settings/firewall/security
        enable_firewall), then the per-cluster switch (infra/settings/
        security/cluster-configs, feature DFW), and places each VM in its
        cluster through its host (fabric VM host_id -> discovered node
        node_id -> parent_compute_collection = the cluster's external id).
        """
        try:
            glob = await self.get(f"{POLICY}/infra/settings/firewall/security")
            if isinstance(glob, dict) and glob.get("enable_firewall") is False:
                return "분산 방화벽이 전역으로 꺼져 있어 아래 규칙은 적용되지 않습니다."
            configs = await self.get_all(f"{POLICY}/infra/settings/security/cluster-configs")
            if isinstance(configs, dict) or not configs:
                return ""
            off = set()
            for c in configs:
                cid = str((c.get("cluster") or {}).get("target_id") or "")
                for f in c.get("features") or []:
                    if str(f.get("feature")) == "DFW" and f.get("enabled") is False and cid:
                        off.add(cid)
            if not off:
                return ""
            ccs = await self.get_all(f"{MANAGER}/fabric/compute-collections")
            label = {str(c.get("external_id")): str(c.get("display_name") or c.get("external_id"))
                     for c in (ccs if isinstance(ccs, list) else [])}
            nodes = await self.get_all(f"{MANAGER}/fabric/discovered-nodes")
            cluster_of = {str(n.get("node_id")): str(n.get("parent_compute_collection") or "")
                          for n in (nodes if isinstance(nodes, list) else []) if n.get("node_id")}
            hit = []
            for vm in (a, b):
                cid = cluster_of.get(str(vm.get("host_id") or ""), "")
                if cid in off:
                    hit.append((vm["name"], label.get(cid, cid)))
            if hit:
                where = sorted({c for _, c in hit})
                who = " · ".join(n for n, _ in hit)
                return (f"클러스터 {', '.join(where)} 에서 분산 방화벽이 꺼져 있어 아래 규칙은 "
                        f"{who} 에 적용되지 않습니다.")
            known = all(str(vm.get("host_id") or "") in cluster_of for vm in (a, b))
            if known:
                return ""                    # both VMs placed, neither in a cluster with DFW off
            names = ", ".join(sorted(label.get(c, c) for c in off))
            return (f"분산 방화벽이 꺼진 클러스터가 있습니다({names}) -- 두 VM 이 그 클러스터에 있으면 "
                    f"아래 규칙은 적용되지 않습니다.")
        except Exception:                                # noqa: BLE001
            return ""

    async def _nsx_backup(self, route: Route):
        """The backup settings and how the last backups went (#449)."""
        overview = await self.get(route.path)
        if isinstance(overview, dict) and overview.get("error"):
            return overview, "", ""
        rows = backup_rows(overview if isinstance(overview, dict) else {})
        return rows, route.note, backup_headline(rows)

    async def _nsx_ntp(self, route: Route, request: str = ""):
        """Each manager node's NTP servers and service state (#553): the cluster node list, then each node's
        /node/services/ntp and its /status; the connected node alone when the list is refused."""
        rows: List[Row] = []
        cluster = await self._manager_nodes()
        if isinstance(cluster, list) and cluster:
            for c in cluster:
                shown = str(c.get("display_name") or c.get("id") or "")
                base = f"{MANAGER}/cluster/{path_id(c.get('id'))}/node/services/ntp"
                rows.append(ntp_row(shown, await self.get(base), await self.get(f"{base}/status")))
        else:
            config = await self.get(route.path)
            if isinstance(config, dict) and config.get("error"):
                return config, "", ""
            rows.append(ntp_row("", config, await self.get(f"{route.path}/status")))
        return rows, route.note, ntp_headline(rows) + ntp_left_out(request) + ntp_other_side(request)

    async def _edge_ntp(self, route: Route, request: str = ""):
        """Each Edge transport node's NTP servers and service state (#765 N-08), the first EDGE_NTP_MAX of them.

        The Edges are the transport nodes whose node_deployment_info is an EdgeNode, as node_os reads them. No node is
        picked by name: the route takes only sentences without one (edge_ntp_lookup) and never a `name` call, because
        a partial or FQDN name answered a headline of every node over a table of one, and past the cap a node that is
        there was "없습니다" (R811-1, R811-2).
        """
        edges = await self._edge_nodes()
        if isinstance(edges, dict):
            return edges, "", ""
        if not edges:
            return [], route.note, "Edge 트랜스포트 노드가 없습니다 (0대). NSX 매니저의 NTP 는 \"NSX 매니저 NTP 서버 보여줘\" 로."
        shown = [str(e.get("display_name") or e.get("id") or "") for e in edges]
        rows: List[Row] = []
        for e, label in zip(edges[:EDGE_NTP_MAX], shown):
            base = f"{MANAGER}/transport-nodes/{path_id(e.get('id'))}/node/services/ntp"
            rows.append(edge_ntp_row(label, await self.get(base), await self.get(f"{base}/status")))
        return rows, route.note, edge_ntp_headline(rows, len(edges), shown[EDGE_NTP_MAX:])

    async def _nsx_health(self, route: Route):
        """NSX at a glance as health, not inventory (#765 N-24): the manager cluster, the host and Edge transport nodes'
        configuration state and the open alarms, from the reads cluster_status, transport_nodes and alarms already make.

        Five GETs (cluster status, version, transport nodes, their states, alarms). A part whose read fails is "확인 못 함"
        with the reason and the other parts still answer. A manager that refuses the connection or the login fails every
        read the same way, so after that the remaining reads are not made and are said as not read. One timeout is one
        slow read -- a version read timing out stopped the nodes and alarms (R818-4) -- so the reads go on after it and
        stop at a second, which bounds the wait to two timeouts. Nothing read at all is the error, as cluster_status's is
        on main.
        """
        stop: Optional[Dict[str, Any]] = None
        slow = 0

        async def read(path: str, params: Optional[Dict[str, Any]] = None, paged: bool = False) -> Any:
            nonlocal stop, slow
            if stop is not None:
                return {"error": "not_read", "detail": "앞 읽기가 실패해 읽지 않음"}
            got = await (self.get_all(path, params) if paged else self.get(path, params))
            failed = read_failure(got) if isinstance(got, dict) and got.get("error") else ""
            if failed == "시간 초과":
                slow += 1
                if slow >= 2:
                    stop = got
            elif failed in ("연결 실패", "인증 실패"):
                stop = got
            return got

        status = await read(f"{MANAGER}/cluster/status")
        if stop is not None:
            return status, "", ""
        version = await read(f"{MANAGER}/node/version") if isinstance(status, dict) and not status.get("error") else None
        nodes = await read(f"{MANAGER}/transport-nodes", paged=True)
        states = await read(f"{MANAGER}/transport-nodes/state", paged=True) if isinstance(nodes, list) else None
        alarms = await read(f"{MANAGER}/alarms", {"page_size": 1000}, paged=True)
        parts = [health_cluster_row(status, version)] + health_node_rows(nodes, states) + [health_alarm_row(alarms)]
        if all(fine is None for _, fine, _ in parts):
            # Not one part read (each refused, say): the first failure is the answer, as on main.
            return status, "", ""
        chips: List[str] = []
        for (row, fine, _), chip in zip(parts, ["NSX 매니저 클러스터 상태 보여줘", "트랜스포트 노드 상태 보여줘",
                                              "엣지 노드 상태 보여줘", "열린 알람 보여줘"]):
            if fine is False and chip not in chips:
                chips.append(chip)
        chips.append("터널 상태 보여줘")
        if len(chips) < 2:
            chips.append("트랜스포트 노드 상태 보여줘")
        self._chips[route.key] = chips
        note = route.note
        if any(fine is None for _, fine, _ in parts):
            note += " Some parts were not read (확인 못 함): say so, and do not say NSX is normal."
        return [row for row, _, _ in parts], note, health_headline(parts)

    async def _nsx_tunnels(self, route: Route, request: str = "", name: str = ""):
        """Each transport node's tunnel counts from one paged read of every node's status (#765 N-24).

        GET /api/v1/transport-zones/transport-node-status (TransportNodeStatusListResult, specs/nsx_api.json 9.1.1.0;
        실장비 미검증): no per-node /tunnels fan-out -- one question is one call, and a fabric of 60 hosts would spend the
        turn on 60 reads. The read cannot say which tunnel is down, and the headline does not guess. A failed read is said
        with its reason and the troubleshooting document main answered with is the next question, not lost.
        """
        node, statuses = getattr(self, "_tunnel_node", ""), getattr(self, "_tunnel_read", None)
        ask = getattr(self, "_tunnel_ask", ())
        self._tunnel_node, self._tunnel_read, self._tunnel_ask = "", None, ()
        self._tunnel_picked = bool(node or ask)
        if statuses is None:
            statuses = await self.get_all(route.path)
        nearest = (self.kb.nearest(request, limit=1) if self.kb is not None and self.kb.available() else [])
        if isinstance(statuses, dict):
            why = read_failure(statuses)
            self._chips[route.key] = nearest + ["트랜스포트 노드 상태 보여줘"]
            return ([], route.note, f"터널 상태를 읽지 못했습니다 — {why} (GET {route.path}). 터널이 DOWN 인지 UP 인지는 "
                    "확인하지 못했습니다." + (" 터널 장애 문서는 아래 질문으로 볼 수 있습니다." if nearest else ""))
        rows = tunnel_order([tunnel_row(st) for st in statuses if isinstance(st, dict)])
        if not rows:
            self._chips[route.key] = ["트랜스포트 노드 상태 보여줘"] + nearest
            return [], route.note, (f"트랜스포트 노드 상태 목록이 비어 있습니다 (0대, GET {route.path}) — 터널을 읽을 노드가 "
                                    "없습니다. 노드 목록은 \"트랜스포트 노드 상태 보여줘\" 로.")
        if ask:
            # One short name, several nodes (review R840r3-1/2): which one is the user's to say. Some of them in a table
            # under a line about all of them lost a DOWN node at a cap of 1000.
            word, labels = ask
            self._tunnel_asked = True
            shown = ", ".join(labels[:6]) + (f" 외 {len(labels) - 6}대" if len(labels) > 6 else "")
            self._chips[route.key] = [f"{lb} 터널 상태" for lb in labels[:4]] + ["BFD 터널 상태 보여줘"]
            return [], route.note, (
                f"'{word}' 에 맞는 트랜스포트 노드가 {len(labels)}대입니다: {shown} — 어느 노드의 터널 상태인지 아래에서 "
                "골라 주세요. 모든 노드의 터널은 \"BFD 터널 상태 보여줘\" 로.")
        if node:
            # One node's row (#830 N-31): main answered "esx10.rainbow.lab 터널 상태" with a document miss and "esx10 터널
            # 상태" with the BFD troubleshooting article. query() came here only when exactly one node has the name.
            rows = tunnel_order([tunnel_row(st) for st in statuses if _label_of(st) == node])
        down = any(r["_kind"] == TUNNEL_BAD for r in rows)
        # With a tunnel down the document main gave for these sentences is the next step, offered first.
        self._chips[route.key] = (nearest if down else []) + ["트랜스포트 노드 상태 보여줘", "열린 알람 보여줘"]
        if node:
            # The node by its own name first: with its tunnels UP the count line named no node at all.
            # The node's own label when every row is that one node; the name as said when a short name took several
            # (esx01.site-a and esx01.site-b) -- the first of them is not the subject (review R840 P3-1).
            return rows, route.note, f"{node}: " + tunnel_headline(rows)
        return rows, route.note, tunnel_headline(rows)

    async def _cluster_status(self, route: Route):
        status = await self.get(f"{MANAGER}/cluster/status")
        if isinstance(status, dict) and status.get("error"):
            return status, "", ""
        version = await self.get(f"{MANAGER}/node/version")
        product = version.get("product_version", "") if isinstance(version, dict) and not version.get("error") else ""
        rows: List[Row] = []
        mgmt = status.get("mgmt_cluster_status") or {}
        for n in mgmt.get("online_nodes") or []:
            rows.append({"node": n.get("fqdn") or n.get("ip") or n.get("uuid", ""),
                         "role": "manager", "status": "ONLINE", "ip": n.get("ip", "")})
        for n in mgmt.get("offline_nodes") or []:
            rows.append({"node": n.get("fqdn") or n.get("ip") or n.get("uuid", ""),
                         "role": "manager", "status": "OFFLINE", "ip": n.get("ip", "")})
        detailed = status.get("detailed_cluster_status") or {}
        overall = detailed.get("overall_status") or mgmt.get("status") or ""
        control = (status.get("control_cluster_status") or {}).get("status", "")
        head = f"NSX Manager 클러스터 {overall or '상태 미상'}"
        if product:
            head += f" · 버전 {product}"
        if control:
            head += f" · 컨트롤 클러스터 {control}"
        head += f" · 노드 {len(rows)}대"
        return rows, route.note, head


def _same_node(said: str, name: str) -> bool:
    """The sentence's node and the `name` argument are one node: the same, or one the short name of the other's FQDN."""
    a, b = (said or "").strip().lower(), (name or "").strip().lower()
    return bool(a and b) and (a == b or a.split(".")[0] == b or b.split(".")[0] == a)


def _label_of(status: Any) -> str:
    return str(tunnel_row(status).get("node") or "") if isinstance(status, dict) else ""


_IP_LABEL = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}|[0-9a-f:]*:[0-9a-f:]+", re.I)


def _node_labels(statuses: List[Any], word: str) -> List[str]:
    """The node labels a name means (#830 N-31), or none when the choice cannot be offered whole.

    The label that is the name, case and all; else the one that is it with case aside; else the labels whose first DNS
    label is the name (esx10 for esx10.rainbow.lab) -- never the first octet of an address (review R840r3-3). Two labels
    equal but for case are both offered (review R846-P1-1: the first was taken, the up node's row for the down one).
    Nothing (main's route) when a label is on two nodes -- no chip can tell them apart and the two rows ran over a cap
    of 1000 (R846-P1-3) -- or when several are offered and one cannot be asked back by its chip ("esx90.a.lab (maint)",
    R846-P1-2)."""
    wanted = (word or "").strip()
    seen: Dict[str, int] = {}
    for st in statuses or []:
        lb = _label_of(st)
        if lb:
            seen[lb] = seen.get(lb, 0) + 1
    labels = list(seen)
    picked = [lb for lb in labels if lb == wanted]
    if not picked:
        picked = [lb for lb in labels if lb.lower() == wanted.lower()]
    if not picked and wanted:
        low = wanted.lower()
        picked = [lb for lb in labels if not _IP_LABEL.fullmatch(lb) and lb.lower().split(".")[0] == low]
    if any(seen[lb] > 1 for lb in picked):
        return []
    if len(picked) > 1 and not all(_CHIP_LABEL.fullmatch(lb) for lb in picked):
        return []
    return picked


# What a chip "<label> 터널 상태" is read back as (routes._NODE_FIRST).
_CHIP_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


# Words that make a sentence a problem report rather than a list request.
_PROBLEM = re.compile(
    r"안\s*(떠|돼|되|나와|보여|열려|붙|올라)|실패|오류|에러|장애|문제|끊|느려|높아|높습|"
    r"떨어|unknown|down\b|fail|error|not available|degraded|validation",
    re.IGNORECASE)


# "vl0 세그먼트 VLAN ID 알려줘": the id is asked of the one named, no condition on the list.
_VLAN_OF = re.compile(r"vlan\s*(?:id|아이디|번호|값|태그|tag)|vlan\s*(?:이|은|는|가|을|를)?\s*(?:뭐|몇|얼마|무엇|알려|보여|확인)", re.I)
_IPV4_NAME = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?")
_COUNT_WORDS = re.compile(r"vm|가상\s*머신|멤버|member|갯수|개수|몇\s*대|대수", re.I)
MAX_T0S = 8
MAX_GROUPS = 80
# Member counts are read a few at a time (uplinks._together): 6 at once, so 480 take what 80 took one after another.
MAX_COUNTED_GROUPS = 480
COUNTED_AT_A_TIME = 24
MAX_GATEWAY_POLICIES = 120                    # read at once only for an order by gateway; a page reads its own rows
_GATEWAY_PATH = re.compile(r".*/tier-[01]s/([^/]+)(?:/(.+))?$")


def _gateway_scope(path: str, shown: Dict[str, str]) -> str:
    """Where a gateway rule applies: the gateway's display name, and the interface when it names one."""
    m = _GATEWAY_PATH.match(path)
    if not m:
        return leaf(path)
    return shown.get(m.group(1), m.group(1)) + (f"/{leaf(m.group(2))}" if m.group(2) else "")
# "token:" alone needs a value that looks like one: "Unexpected token: foo" is NSX's own word for a syntax error.
_SECRET_SAID = re.compile(r"(?i)((?:[a-z0-9_-]*(?:password|passwd|secret|session_?id|api[_-]?key|credential)[\"']?\s*[=:]\s*"
                          r"|[a-z0-9_-]*token[\"']?\s*(?:=\s*|:\s*(?=[\"']|[^\s,;&]*\d|[^\s,;&]{12}))))[\"']?[^\s,;&\"']+")


def _nsx_points(points: Any) -> List[str]:
    """The enforcement points to ask for a load balancer's state one at a time: NSX's own, "default" first, three at most. Avi's
    ("alb-endpoint") is registered beside it where NSX ALB was set up, comes first by name, and has none to give: it was the one asked,
    and a hundred services stayed unread (159, 12-24)."""
    out = []
    for p in points if isinstance(points, list) else []:
        info = p.get("connection_info") if isinstance(p.get("connection_info"), dict) else {}
        kind = str(info.get("resource_type") or "")
        if p.get("path") and (kind == "NSXTConnectionInfo" or not kind and not re.match(r"(?:alb|avi)(?![a-z])", leaf(str(p["path"])), re.I)):
            out.append(str(p["path"]))
    return sorted(out, key=lambda path: leaf(path) != "default")[:3] or ["/infra/sites/default/enforcement-points/default"]


def failed_read(answer: Any) -> bool:
    return not isinstance(answer, dict) or bool(answer.get("error"))


def _turned_away(answer: Any) -> bool:
    """A read that failed for the account or the manager, so the next one will too: not one group's own fault, as "The URI is
    invalid" was, which stopped the count of 464 groups at 288 (159, 12-24)."""
    status = answer.get("status") if isinstance(answer, dict) and answer.get("error") else None
    return status is not None and (status in (0, 401, 403, 429) or int(status) >= 500)


def _no_answer(answer: Any) -> bool:
    """A read that timed out or that a server on the way gave up on (502-504): slow or down for this one thing, it may be, and not for the
    next."""
    return _turned_away(answer) and (int(answer["status"]) > 500 or read_failure(answer) == "시간 초과")


_WAITS = 6                    # time-outs of one question's reads, after which no more go out
_FROM_WORST = ("DOWN", "PRIMARY_DOWN", "ERROR", "DETACHED", "PARTIALLY_UP", "NO_STANDBY", "UNKNOWN", "DISABLED", "GRACEFUL_DISABLED", "UNUSED")


def _worse(one: str, other: str) -> str:
    """The worse of two states of one thing: a pool that two services use was "UP" with one of them DOWN (QA of #1212)."""
    def rank(state: str) -> int:
        kind = state.split("(")[0]
        return _FROM_WORST.index(kind) if kind in _FROM_WORST else len(_FROM_WORST) + (1 if kind == "UP" else 0 if kind else 2)
    return other if rank(other) < rank(one) else one


def _why(answer: Any) -> str:
    """Why one read failed, in a few words: "HTTP 404", "연결 실패"."""
    if not isinstance(answer, dict):
        return "응답 형식이 다름"
    status = answer.get("status")
    return f"HTTP {status}" if status else ("인증 실패" if answer.get("error") == "nsx_auth_failed" else "연결 실패")


def _unread(failed: Dict[str, Any], cap: int = 2800) -> str:
    """What could not be read, by reason: "lb-prod(HTTP 404)". NSX's own words for the first one, since the status
    alone did not tell why a hundred services had no state (159, #1135) -- not under a small cap, which they would pass."""
    by_reason: Dict[str, List[str]] = {}
    tried = {what: answer for what, answer in failed.items() if not _not_asked(answer)}
    for what, answer in tried.items():
        by_reason.setdefault(_why(answer), []).append(what)
    each = [", ".join(names[:4]) + (f" 외 {len(names) - 4}개" if len(names) > 4 else "") + f"({reason})" for reason, names in by_reason.items()]
    left = len(failed) - len(tried)
    if left and not each:
        return f"{left}개는 묻지 않음"
    if left and each:                                      # what ended the reads is the first (_lb_read)
        each[0] += f"에서 멈춤, 나머지 {left}개는 묻지 않음"
        each[1:] = [f"그 밖에 {each[1]}", *each[2:]] if each[1:] else []
    said = ", ".join(each)
    spread = sum(1 for a in tried.values() if isinstance(a, dict) and a.get("distributed"))
    if spread and not left:
        said += f", 그중 {spread}개는 분산 로드밸런서(DLB)" if len(tried) > 1 else ", 분산 로드밸런서(DLB)"
    return said + _nsx_words(tried, cap)


def _not_asked(answer: Any) -> bool:
    """A service _lb_read left out, the reads having ended before it."""
    return isinstance(answer, dict) and bool(answer.get("not_asked"))


def _nsx_words(failed: Dict[str, Any], cap: int) -> str:
    words = next((_SECRET_SAID.sub(r"\1****", " ".join(str(a["detail"]).split())) for a in failed.values()
                  if isinstance(a, dict) and a.get("detail") and a.get("status")), "")
    return f" — NSX 의 응답: {words[:240]}{'…' if len(words) > 240 else ''}" if words and cap >= 2000 else ""
MAX_POLICIES = 40
# DFW evaluation order of policy categories (NSX: Ethernet first, then
# Emergency, Infrastructure, Environment, Application; anything else last).
_CATEGORY_ORDER = {c: i for i, c in enumerate(
    ("Ethernet", "Emergency", "Infrastructure", "Environment", "Application"))}


def _policy_order(p: Dict[str, Any]) -> Tuple[int, int, int]:
    """Sort key: category rank, then sequence number (None last)."""
    seq = p.get("sequence_number")
    return (_CATEGORY_ORDER.get(str(p.get("category") or ""), len(_CATEGORY_ORDER)),
            seq is None, seq or 0)


def _edge_key(status: Dict[str, Any]) -> str:
    """The edge node id a BGP neighbor status belongs to."""
    return leaf(status.get("edge_path", "")) or leaf(status.get("transport_node", "")) \
        or str(status.get("neighbor_edge_node", ""))


def _disk_pct(st: Dict[str, Any]) -> str:
    """Disk use in percent: the deprecated totals when present, else the
    fullest file system from `file_systems` (the 9.x shape), named when it
    is not the root."""
    dtotal, dused = st.get("disk_space_total"), st.get("disk_space_used")
    if dtotal and dused is not None:
        return _pct(100.0 * dused / dtotal)
    worst, mount = None, ""
    for fs in st.get("file_systems") or []:
        total, used = fs.get("total"), fs.get("used")
        if not total or used is None:
            continue
        pct = 100.0 * float(used) / float(total)
        if worst is None or pct > worst:
            worst, mount = pct, str(fs.get("mount") or "")
    if worst is None:
        return ""
    text = _pct(worst)
    return text if mount in ("", "/") else f"{text} ({mount})"


# Said under the edge table: the numbers are NSX Manager's reading of the node now, not Operations' series.
EDGE_BASIS = "값은 NSX Manager 가 지금 읽은 한 시점(snapshot) — Operations 의 5분 원본·평균과 기준이 달라 같지 않을 수 있음"


def _pct(value: Any) -> str:
    try:
        return f"{float(value):.0f}%"
    except (TypeError, ValueError):
        return ""


def _duration_ms(value: Any) -> str:
    """Milliseconds -> '12d 3h' / '5h 20m' / '12m'."""
    try:
        seconds = int(value) // 1000
    except (TypeError, ValueError):
        return ""
    if seconds <= 0:
        return ""
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


# "DFW 룰 확인해줘" and nothing else: no policy, group or VM name, no list word.
_BARE_RULES_ASK = re.compile(
    r"(?:(?:그럼|그러면|이제|그럼\s*이제|이어서)\s*)?"
    r"(?:그\s*(?:두\s*)?(?:vm|가상\s*머신)\S{0,2}\s*(?:의|에\s*대한)?\s*)?"
    r"(?:(?:분산\s*)?방화벽|dfw)?\s*(?:룰|규칙|rules?)\s*(?:을|를|도)?\s*(?:좀\s*)?"
    r"(?:확인|조회|보여|봐|알려|살펴|체크|찾아)\S{0,8}\s*[.!?~]*", re.I)


# Arrows between two names ("web-01->db-01", "db-01<-web-01", "a=>b"): the whole-name match below counts "-" as part
# of a name, so without this "web-01->" read as an unknown "web-01-" (#502 QA; main had answered these).
_ARROW = re.compile(r"<?[-=]+>|<[-=]+")


def _pair_text(text: str, vms: List[Dict[str, Any]]) -> str:
    """The sentence lower-cased, arrows made spaces and two listed names joined by one hyphen ("web-01-db-01")
    split, so each name stands as a whole word for the matchers."""
    low = _ARROW.sub(" ", text or "").lower()
    names = sorted({str(v.get("display_name", "")).lower() for v in vms if len(str(v.get("display_name", ""))) >= 3},
                   key=len, reverse=True)
    if names and "-" in low:
        alt = "|".join(re.escape(n) for n in names)
        low = re.sub(rf"(?<![a-z0-9_-])({alt})-({alt})(?![a-z0-9_-])", r"\1 \2", low)
    return low


def _pool_labels(pool_list: List[Dict[str, Any]]) -> Dict[str, str]:
    """Pool id -> the display name the virtual-server rows and the pool list use."""
    return {str(p.get("id")): str(p.get("display_name") or p.get("id")) for p in pool_list if p.get("id")}


# "db-07 서버 세션테이블", "web-09 VM 세션 현황": the server the sentence names, a name with a digit or hyphen before
# 서버/VM. "LB 서버", "NSX 서버" are kinds, not names.
_SERVER_NAME = re.compile(r"(?<![\w.-])([a-z][\w.-]*[0-9][\w.-]*|[a-z][\w]*-[\w.-]+)\s*(?:서버|vms?(?![a-z])|가상\s*머신)", re.I)


# A word shaped like an object's name: letters, then parts joined by - _ or a dot ("vs-9", "web_vs.1"). Not an address.
_NAME_SAID = re.compile(r"(?<![\w.-])[A-Za-z][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)+(?![\w-])")


def _name_head(name: str) -> str:
    """A name up to its last separator, the way a family of them begins: "vs-" of "vs-3"."""
    low = name.lower()
    return low[:max(low.rfind(c) for c in "-_.") + 1]


# Between two names of one chain; with nothing but a blank as well ("vs-3 vs-5 말고"). "vs-3/vs-5 말고" and "vs-3 이나 vs-5 말고" turned
# down the second alone and gave the first (#1195 N-31).
_AND_KO, _AND_EN = r"(?:\s*(?:,|/|·|과|와|랑|이랑|이나|나|하고|및|그리고|또는|혹은)\s*|\s+)", r"\s*(?:,|/|and|or|nor)\s*"
# Between two names that are each asked for ("vs-1 과 pool-2", "vs-1 가상 서버, pool-2"); with anything else between they are said together.
_EACH = re.compile(r"\s*(?:(?:가상\s*서버|서버|풀|서비스|로드\s*밸런서)\s*)?(?:,|/|·|&|\+|과|와|랑|이랑|이나|나|하고|및|그리고|또는|혹은|and|or)\s*", re.I)
# What may stand between the names and the word: "10.1.0.11인 서버 말고", "pool-web 풀은 빼고".
_OF_KIND = r"\s*(?:(?:인\s*)?(?:가상\s*서버|서버|풀|서비스)\s*)?"
# Words shaped like a name that name no object: a version, a protocol, a product, "top-5".
_NO_OBJECT_WORD = re.compile(r"v\d[\w.]*|(?:nsx|vcf|vsphere|vcenter|esxi?|tls|ssl|ipv|https?|tcp|udp|top|kb|cve|vmsa)[-_.]?[\w.-]*|tier[-_]?[01]", re.I)


def _unknown_names(text: str, known: Sequence[str], matched: Sequence[str]) -> List[str]:
    """The words of a sentence that are shaped like a name and are none of `known`: one that begins as a known name does ("vs-9" beside
    "vs-3"), or one with a digit in it ("ks-db-vip-01"). Not a part of a name already read (`matched`: "vip-1" of "web vip-1"), and not
    "top-5", "NSX-T" or "lb-prod", which were said to be missing virtual servers (QA of #1220)."""
    said, heads, have = " ".join(matched).lower(), {_name_head(k) for k in known}, {k.lower() for k in known}
    return [t for t in dict.fromkeys(_NAME_SAID.findall(text[:300]))
            if t.lower() not in have and t.lower() not in said
            and (_name_head(t) in heads or re.search(r"\d", t) and not _NO_OBJECT_WORD.fullmatch(t))]


def _turned_down(text: str, names: Sequence[str]) -> Tuple[List[str], bool]:
    """(the names the sentence turns down, whether it takes that back).

    Turned down are the names that stand right before the word, one or several joined: "vs-3 말고", "vs-3, vs-5 말고", "vs-3 과 vs-5 는
    빼고" -- and right after it in English, "except vs-3 and vs-5". A name elsewhere is asked for: "vs-3 말고 vs-5" took vs-5 out as well
    (QA of #1220). "vs-3 제외하지 말고", "vs-3 빼지 말고" and "vs-3만 말고 전체" turn nothing down: all of them are asked for.
    """
    if not names or len(text) > 300:                       # a chain of a thousand names is read in the square of its length
        return [], False
    one = r"(?<![a-z0-9_.-])(?:" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")(?![a-z0-9_-]|\.[a-z0-9])"
    after = rf"(?:{one}(?:{_AND_KO}{one})*){_OF_KIND}"
    if re.search(rf"{after}(?:(?:은|는|을|를|도)\s*)?(?:(?:제외\s*(?:하|시키)?지|빼지)\s*(?:말|않|마)|만\s*말고"
                 rf"|(?:제외|빼기)\s*(?:는\s*)?안\s*(?:해|하|시켜)|안\s*(?:빼|제외)|(?:제외|뺄)\s*(?:할\s*)?필요\s*(?:는|가)?\s*없)", text, re.I):
        return [], True
    chains = [m.group(1) for m in re.finditer(rf"({one}(?:{_AND_KO}{one})*){_OF_KIND}(?:(?:은|는|을|를|만|이|가)\s*)?"
                                              r"(?:말고|빼고|빼줘|빼서|제외|아닌|아니고|외에|외의|없이)", text, re.I)]
    chains += [m.group(1) for m in re.finditer(rf"(?<![a-z])(?:except|without|not|excluding)\s+(?:the\s+)?({one}(?:{_AND_EN}{one})*)", text, re.I)]
    low = {n.lower(): n for n in names}
    return list(dict.fromkeys(low[f.lower()] for chain in chains for f in re.findall(one, chain, re.I) if f.lower() in low)), False


def _named_in(names: Sequence[str], text: str) -> List[str]:
    """The names that stand whole in the text: "vs-3" is not in "vs-30", nor in "web-vs-3"."""
    return [n for n in sorted(set(names)) if len(n) >= 3 and re.search(r"(?<![a-z0-9_.-])" + re.escape(n) + r"(?![a-z0-9_-]|\.[a-z0-9])", text, re.I)]


def _named_server(request: str) -> str:
    m = _SERVER_NAME.search(request or "")
    return m.group(1) if m else ""


def _count(value: Any) -> Any:
    """A counter as the number NSX gave, or "" when it gave none (never a made-up 0)."""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else ""


def _vms_named(request: str, name: str, vms: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """The VMs (name, external_id) the sentence or `name` mentions, longest
    names first so "web-01" does not also claim "web-010"."""
    text = _pair_text(f"{name or ''} {request or ''}", vms)
    found: List[Dict[str, str]] = []
    taken: List[str] = []
    for vm in sorted(vms, key=lambda v: -len(str(v.get("display_name", "")))):
        label = str(vm.get("display_name", ""))
        low = label.lower()
        # The name as a whole word: "web-011" does not name web-01 (it answered with web-01's rules, #485 review of
        # the same reading). A Korean particle may follow directly ("web-01과"), and so may "VM" ("web-01VM").
        if len(low) < 3 or not re.search(r"(?<![a-z0-9_-])" + re.escape(low) + r"(?:(?=vms?(?![a-z]))|(?![a-z0-9_-]))",
                                         text):
            continue
        if any(low in t for t in taken):
            continue
        taken.append(low)
        found.append({"name": label, "external_id": str(vm.get("external_id", "")),
                      "host_id": str(vm.get("host_id", ""))})
        if len(found) == 2:
            break
    return found


# vCenter's managed-object ids, by the prefixes that cannot be a VM's name: "dvportgroup-4544", "network-12",
# "domain-c8", "datastore-15", "dvs-21", "resgroup-9", "datacenter-3", "group-v3". The agent lifted one from a vCenter
# answer and asked NSX about it, and it was read as a VM NSX does not know (#485). "vm-1017" and "host-42" are left
# out on purpose: VMs are really called vm-01.
# The number never starts with 0 and the hyphen is always there for the plain kinds, so "datastore1" (an ESXi local
# datastore's default name) and a VM really called "network-01" stay names (#502 QA).
_VC_OBJECT_ID = re.compile(r"^(?:(?P<k1>dvportgroup|network|datastore|dvs|datacenter)-[1-9]\d*|(?P<k3>resgroup)-v?[1-9]\d*"
                           r"|(?P<k2>domain-[cs]|group-[a-z])[1-9]\d*)$", re.I)
_VC_OBJECT_KIND = {"dvportgroup": "분산 포트그룹", "network": "네트워크", "domain-c": "클러스터", "domain-s": "호스트",
                   "datastore": "데이터스토어", "dvs": "분산 스위치", "resgroup": "리소스 풀", "datacenter": "데이터센터"}
_PAIR_ASK = "{} 과 {} 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘"
# A port group or segment named in place of a VM ("seg-web 에 연결된 세그먼트와 방화벽 정책"): its name is not a VM NSX
# does not know, and "the firewall is unlikely the cause" would be #485 again under another name (#502 QA F3).
_NOT_VM_KIND = re.compile(r"세그먼트|segments?|포트\s*그룹|port\s*groups?|portgroups?|그룹|(?<![a-z])groups?(?![a-z])", re.I)
# "datastore1" is what ESXi calls a host's local datastore: it has no hyphen, so it is not _VC_OBJECT_ID's, but it is no VM either
# ("datastore1 에 있는 VM 들 통신 안 되는데" said the firewall is unlikely the cause, #502 QA).
_DATASTORE_NAME = re.compile(r"^datastore\d*$", re.I)
_VM_WORD = re.compile(r"(?<![a-z])vms?(?![a-z])|가상\s*머신|virtual\s*machines?", re.I)


def _vc_kind(tok: str) -> str:
    m = _VC_OBJECT_ID.match(tok)
    return (m.group("k1") or m.group("k2") or m.group("k3") or "").lower() if m else ""


def _digits(text: str) -> List[int]:
    return [int(d) for d in re.findall(r"\d+", text)]


def _dfw_names_missing(route: Route, request: str, name: str,
                       vms: List[Dict[str, Any]], named: List[Dict[str, str]]) -> Dict[str, Any]:
    """The result when the sentence names fewer than two VMs NSX knows.

    Names the user DID write but NSX does not list are reported as such —
    "ask for the names again" was wrong when the names were right there. A
    VM absent from the NSX fabric inventory sits on a host NSX has not
    prepared (or is not a VM at all), so the distributed firewall does not
    apply to it; the headline says so, and `next` sends the host question
    to vCenter.
    """
    import difflib
    found = [n["name"] for n in named]
    found_low = {f.lower() for f in found}
    tokens: List[str] = []
    object_ids: List[str] = []
    for m in _NAME_TOKEN.finditer(_ARROW.sub(" ", f"{name or ''} {request or ''}")):
        tok = m.group(1).rstrip("-.")
        if tok.lower() in _NOT_A_NAME or tok.lower() in found_low or tok in tokens or tok in object_ids:
            continue
        if "." in tok and tok.split(".")[0].lower() in found_low:
            continue    # "web-01.lab.local" for the VM web-01 that was found: the same name, not an unknown one (#502 QA)
        if _VC_OBJECT_ID.match(tok):
            object_ids.append(tok)      # a vCenter object id is nobody's VM name
            continue
        tokens.append(tok)
    known = sorted({str(v.get("display_name", "")) for v in vms if v.get("display_name")})
    known_low = {k.lower(): k for k in known}
    unknown: List[str] = []
    near: Dict[str, List[str]] = {}
    for tok in tokens:
        if tok.lower() in known_low:
            continue  # claimed by a longer match already, or a repeat
        unknown.append(tok)
        # Compared lower-cased: customer VM names are often upper case ("WEB-1" for web-01, "sc-fil01" for SC-FILL01),
        # and a case-only difference must not turn a typo into "a VM NSX does not know" (#502 QA F2).
        hits = [known_low[h] for h in difflib.get_close_matches(tok.lower(), list(known_low), n=3, cutoff=0.6)]
        hits += [k for k in known if k.lower().startswith(tok.lower()) and k not in hits][:3]
        if hits:
            near[tok] = hits[:3]
    log.info("dfw_between: found=%s unknown=%s object_ids=%s fabric_vms=%d", found, unknown, object_ids, len(vms))
    if not unknown:
        # A vCenter object id in the sentence is said to be one, so the model does not try it again as a name.
        lead = ""
        nxt = ["보안 그룹 목록 보여줘", "분산 방화벽 정책 목록 보여줘"]
        if object_ids:
            kinds = {_VC_OBJECT_KIND.get(_vc_kind(t), "") for t in object_ids}
            kind = f"({' · '.join(sorted(k for k in kinds if k))})" if any(kinds) else ""
            lead = (" · ".join(f"'{t}'" for t in object_ids)
                    + f" 는 vCenter 의 개체 번호{kind}이지 VM 이름이 아닙니다. ")
            if kinds & {"분산 포트그룹", "네트워크"}:
                # The question was about what hangs off a port group: NSX segments show in vCenter as port groups of
                # the same name, so the segment list is the way on (#502 QA F7).
                lead += "NSX 세그먼트는 vCenter 에 같은 이름의 포트그룹으로 보입니다. "
                nxt = ["세그먼트 목록 보여줘"] + nxt
        if found:
            lead += f"('{found[0]}' 는 NSX 에 있음) "
        return {
            "ok": True, "status": 200, "data": [],
            "used": {"source": "nsx", "query": route.key},
            "headline": (lead + "어느 VM 두 대인지 이름을 알려 주세요. 예: "
                         "\"web-01 과 db-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘\""),
            "note": ("The sentence names fewer than two VMs known to NSX. Reply "
                     "with `headline` only; do not guess names."),
            "next": nxt[:3],
        }
    missing = " · ".join(f"'{t}'" for t in unknown)
    head = f"NSX 인벤토리에 {missing} 가 없습니다"
    if found:
        head += f" ('{found[0]}' 는 있음)"
    hints = [f"{t} 와 비슷한 이름: {', '.join(near[t])}" for t in unknown if t in near]
    if hints:
        head += " · " + " / ".join(hints)
    # "Nearly" is a typo's distance (web-1 for web-01, sc-fil01 for sc-fill01), not a shared "-01": vm-01 is not db-01.
    # The short name of a listed FQDN ("erp-01" for "erp-01.rainbow.lab") is that VM, not a nearly listed one.
    close = {t: [k for k in near.get(t, []) if k.lower().split(".")[0] == t.lower()
                 or difflib.SequenceMatcher(None, t.lower(), k.lower()).ratio() >= 0.8]
             for t in unknown}
    if object_ids:
        kinds = {_VC_OBJECT_KIND.get(_vc_kind(t), "") for t in object_ids}
        kind = f"({' · '.join(sorted(k for k in kinds if k))})" if any(kinds) else ""
        head = " · ".join(f"'{t}'" for t in object_ids) + f" 는 vCenter 의 개체 번호{kind}이지 VM 이름이 아닙니다. " + head
    if all(close[t] for t in unknown):
        # A name NSX does not list but nearly lists is a name to check, not a VM outside NSX: "the firewall is
        # unlikely the cause" said over a typo sends the search the wrong way (#485: that line was wrong on the lab,
        # where a DFW rule did block the two VMs). The claim is kept for names with nothing like them in the inventory.
        head += ". 이름을 확인해 다시 물어봐 주세요."
        # The chip re-asks with a listed name only when it is surely the same VM: one close name with the same
        # numbers (web-1 → web-01, sc-fil01 → sc-fill01). web-08 is not web-07 -- a sibling's rules would answer a
        # question about another VM (#502 QA F4).
        same = {t: [k for k in close[t] if _digits(k) == _digits(t)] for t in unknown}
        pair = (found + [same[t][0] for t in unknown if len(same[t]) == 1])[:2]
        if len(pair) == 2 and pair[0] != pair[1] and all(len(same[t]) == 1 for t in unknown):
            nxt = [_PAIR_ASK.format(*pair)]
        else:
            nxt = [f"{t} 는 어느 호스트에서 돌고 있어?" for t in unknown[:2]]
        nxt.append("보안 그룹 목록 보여줘")
        note = ("The named VM(s) are not in the NSX fabric inventory under that spelling; similar names are listed. "
                "Reply with `headline` only; do not guess names or rules.")
        return {"ok": True, "status": 200, "data": [], "used": {"source": "nsx", "query": route.key},
                "headline": head, "note": note, "next": nxt}
    store = [t for t in unknown if _DATASTORE_NAME.match(t)]
    if store or (_NOT_VM_KIND.search(request or "") and not _VM_WORD.search(request or "")):
        what = "데이터스토어" if store else "세그먼트·포트그룹·그룹"
        head += (f". {what} 이름이면 VM 이름이 아닙니다 -- 분산 방화벽 탓인지는 통신이 안 되는 "
                 "VM 두 대의 이름으로 다시 물어봐 주세요.")
        return {"ok": True, "status": 200, "data": [], "used": {"source": "nsx", "query": route.key},
                "headline": head,
                "note": ("The name may be a segment, port group, group or datastore, not a VM; no DFW conclusion is drawn. "
                         "Reply with `headline` only; do not guess names or rules."),
                "next": ["세그먼트 목록 보여줘", "보안 그룹 목록 보여줘"]}
    head += (". NSX 가 모르는 VM 에는 분산 방화벽이 적용되지 않으므로 통신 문제가 "
             "DFW 규칙 때문일 가능성은 낮습니다. 그 VM 이 NSX 준비된 호스트에 있는지 "
             "vCenter 에서 확인하세요.")
    nxt = [f"{t} 는 어느 호스트에서 돌고 있어?" for t in unknown[:2]]
    nxt.append("보안 그룹 목록 보여줘")
    return {
        "ok": True, "status": 200, "data": [],
        "used": {"source": "nsx", "query": route.key},
        "headline": head,
        "note": ("The named VM(s) are not in the NSX fabric inventory, so no DFW rule "
                 "can apply to them. Reply with `headline` only; do not guess names "
                 "or rules. The host question in `next` is for vcenter_query."),
        "next": nxt,
    }


def _side(paths: Any, member_of: Dict[str, List[str]], a: str, b: str,
          excluded: Any) -> set:
    """Which of the two VMs a rule side (source or destination) covers."""
    items = [str(p) for p in (paths or [])]
    if not items or "ANY" in items:
        covered = {a, b}
    else:
        covered = {vm for vm in (a, b) if any(p in items for p in member_of[vm])}
    if excluded:
        covered = {a, b} - covered
    return covered


def _hits(src: set, dst: set) -> str:
    """'web-01->db-01', 'web-01<->db-01' or '' from which VM each side covers."""
    pairs = {(x, y) for x in src for y in dst if x != y}
    if not pairs:
        return ""
    if len(pairs) == 2:
        x, y = sorted(pairs)[0]
        return f"{x}<->{y}"
    x, y = next(iter(pairs))
    return f"{x}->{y}"


# A name or sentence that is NSX's own: no vCenter redirect for it.
_NSX_NAME = re.compile(r"nsx|tier|\bt[01]\b|\bt[01]-|세그먼트|segment|\bseg-|게이트웨이|gateway|\bgw\b|-gw|edge|엣지|overlay|오버레이|vlan|uplink|업링크")


class _RouteError(Exception):
    """A finished result raised from inside a route (asks the user back)."""

    def __init__(self, result: Dict[str, Any]) -> None:
        super().__init__(result.get("headline", ""))
        self.result = result
