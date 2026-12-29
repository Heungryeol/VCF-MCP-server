"""What vCenter adds when Operations has collected no VKS object (2026-11-12, admin request).

Operations answers VKS from what its SupervisorAdapter collected (product_mcp/vks.py). Zero objects there can be
"there is no Supervisor" or "the adapter is not collecting", so Operations says neither ("없다고 판단하지 않음"), and a
customer without VKS read that as a setup problem. vCenter's Supervisor list tells the two apart, so on every such
answer the gateway asks vcenter_query for the count (vks_certs.supervisors, under its PRESENCE_MARK so the call
changes nothing in vCenter's conversation, and nothing in the fleet router's: fleet.py sends the marked call to the
default vCenter whatever its words are -- or, when the user's sentence names one other domain, to that domain's vCenter
(request_args, #659 G-20) -- and keeps the domain "나머지 보여줘" continues on) -- a mounted tool call,
like the VM topology -- and says both facts, each with the name of the system it came from (admin, 11-13):

    VCF Operations(<ops>)에서 수집된 VKS 객체(<kind>)가 0개이며, vCenter(<vc>)에도 Supervisor 가 없습니다. 다른
    vCenter 는 이 확인에 들어 있지 않습니다 -- 그쪽에 Supervisor 가 있다면 Operations 의 수집을 확인하세요.

    (in a fleet "다른 vCenter(<names>)는": the router names the vCenters it did not check)

    (a kind inside a Supervisor -- pods, namespaces -- reads "…가 0개이고, vCenter(<vc>)에는 Supervisor 가
    없습니다": Operations may hold another vCenter's Supervisor, so "에도" would say too much)

Two facts, not the verdict "there is no VKS here": the env names one vCenter while Operations sees the fleet, so a
workload domain's Supervisor can be on another vCenter (#577 QA F1). And no rule about which sentences it applies
to: both facts are true whatever was asked, where word rules for "a presence question" kept missing neighbours
(#577 QA F2, F11, R2-1, R2-5).

- vCenter has none: the sentence above.
- vCenter has Supervisors and Operations lacks the Supervisor objects themselves: that, with their names and state
  -- the collection is to blame only when one of them is RUNNING.
- Operations lacks a deeper kind (pods ...) and vCenter has Supervisors, or vCenter was slow: Operations' answer as
  it was.
- vCenter answered that it could not read the list (403 for an account without the privilege, 401, 404 on a vCenter
  older than 8.0 U1, a sign-in failure, a timeout of its own -- the product's VKS_CERT_TIMEOUT, 8 s, is shorter than this
  check's 10 s, so a slow vCenter usually lands here): Operations' answer and one sentence that vCenter was tried and not
  read, with the cause (#852 G-27). Only this call raising or running past BRCM_VKS_PRESENCE_TIMEOUT keeps Operations'
  answer alone.

BRCM_VKS_PRESENCE=off turns it off; BRCM_VKS_PRESENCE_TIMEOUT (seconds, default 10) bounds the vCenter read.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional

from . import envswitch

# A copy of vcenter_mcp.vks_certs.PRESENCE_MARK; gateway/tests/test_vks_presence.py checks the two are the same.
PRESENCE_MARK = "[supervisor-presence-only]"
PRESENCE_REQUEST = f"vCenter 의 Supervisor 수 {PRESENCE_MARK}"
_OPS_SOURCE = "VCF Operations VKS"
# The kinds whose absence says the Supervisor itself is not in Operations (vks.py's overview).
_SUPERVISOR_LEVEL = ("SupervisorCluster",)


def enabled() -> bool:
    return envswitch.on("BRCM_VKS_PRESENCE")


def timeout() -> float:
    try:
        return min(60.0, max(1.0, float(os.getenv("BRCM_VKS_PRESENCE_TIMEOUT", "10"))))
    except ValueError:
        return 10.0


def _host(*names: str) -> str:
    for name in names:
        value = (os.getenv(name) or "").split("://")[-1].strip().split("/", 1)[0]
        if value:
            return value
    return ""


def request_args(targets, request: str, name: str = "") -> Dict[str, str]:
    """The arguments of the marked call: the request, and -- in a fleet, when the user's sentence (or `name`) names one
    domain that is not the default -- that domain's key as `name`, which the fleet router reads to ask that domain's
    vCenter (fleet._presence). The request stays the gateway's own words: they name nothing (R582-8), and a product
    without a fleet answers the mark alone. Outside a fleet nothing is added (#659 G-20, R582-3)."""
    from .fleet import named_targets, same_appliance
    out = {"request": PRESENCE_REQUEST}
    hits = named_targets(list(targets or []), request or "", name or "") if targets else []
    shared = same_appliance(hits, "vcenter")
    hits = [shared] if shared is not None else hits
    if len(hits) == 1 and not hits[0].primary:
        out["name"] = hits[0].domain.key
    return out


def _others(vcenter: Dict[str, Any]) -> str:
    """"다른 vCenter(ks-wld01-vc01, ks-vcs7 외 2대)는" -- the vCenters the fleet router says were not checked -- or the
    plain "다른 vCenter 는" outside a fleet."""
    names = [str(n) for n in vcenter.get("unchecked") or [] if isinstance(n, str) and n.strip()]
    if not names:
        return "다른 vCenter 는"
    shown = names[:3]
    more = f" 외 {len(names) - len(shown)}대" if len(names) > len(shown) else ""
    return f"다른 vCenter({', '.join(shown)}{more})는"


def ops_found_none(payload: Any) -> str:
    """The kind Operations found none of ("SupervisorCluster/GuestCluster", "KubernetesPod" ...), "" otherwise."""
    if not isinstance(payload, dict) or payload.get("error") != "no_data":
        return ""
    if (payload.get("used") or {}).get("source") != _OPS_SOURCE:
        return ""
    detail = str(payload.get("detail") or "")
    return detail[3:] if detail.startswith("no ") else ""


_SUMMARIES_HTTP = re.compile(r"summaries\s+HTTP\s+(\d{3})")
_EXC = re.compile(r"\(([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception|Failed|Timeout))\)")


def _unread_why(vcenter: Dict[str, Any]) -> Optional[str]:
    """Why vCenter's Supervisor list was not read, said for an operator, or None when the failure is not that list's.

    401 is not authenticated and 403 is not allowed in the vSphere Automation API: only a 403 from the list itself
    is a permission hint (R907-P2-1; a LoginFailed carries its own "/api/session: HTTP 401", which is the sign-in, not the
    list). 404 is a vCenter older than 8.0 U1 with no such list (R907-P3-3). Otherwise the product's own cause --
    ConnectError, TimeoutError, an unexpected body -- is kept, not folded into "읽기 실패" (R907-P3-1)."""
    if vcenter.get("error") != "query_failed":
        return None
    detail = str(vcenter.get("detail") or "")
    reply = str(vcenter.get("suggested_reply") or "")
    if "Supervisor" not in reply and "summaries" not in detail:
        return None
    m = _SUMMARIES_HTTP.search(detail) or re.search(r"Supervisor 목록을 읽지 못했습니다\(HTTP (\d{3})\)", reply)
    if m:
        code = m.group(1)
        if code == "403":
            return "HTTP 403 -- 연결 계정에 Supervisor 목록(Namespace Management) 읽기 권한이 없을 수 있습니다"
        if code == "401":
            return "HTTP 401 -- vCenter 가 연결 계정의 인증을 받아들이지 않았습니다"
        if code == "404":
            return "HTTP 404 -- 이 vCenter 에 Supervisor 목록 API 가 없습니다, 8.0 U1 이전일 수 있음"
        return f"HTTP {code}"
    if "LoginFailed" in detail or "login failed" in detail.lower():
        # Only a sign-in the vCenter refused (401/403) is the account's; a sign-in that never reached it (ConnectError,
        # TLS) or a vCenter restarting (503) is not -- telling the operator to change a good password is wrong (R907r2).
        # Both session paths: a vCenter older than 7.0 U2 refuses on /rest/com/vmware/cis/session, and that refusal
        # was said as "연결 안 됨" -- a vCenter that answered (R907-P3).
        sm = re.search(r"(?:/api/session|/rest/com/vmware/cis/session):\s*HTTP\s*(\d{3})", detail)
        if sm and sm.group(1) in ("401", "403"):
            return "vCenter 로그인 실패 -- 연결 계정·비밀번호를 확인하세요"
        if "no session id" in detail:
            # Reached and answered 200 without a session: not a password, not a network fault.
            return "vCenter 로그인 응답에 세션이 없음(no session id)"
        cause = _EXC.search(f"({detail.rsplit('-- ', 1)[-1].split(':', 1)[0].strip()})")
        return f"vCenter 로그인 실패: {cause.group(1) if cause else (f'HTTP {sm.group(1)}' if sm else '연결 안 됨')}"
    if "모양" in reply or "unexpected body" in detail:
        return "응답 모양이 예상과 다름"
    m = _EXC.search(reply) or _EXC.search(detail)
    return m.group(1) if m else "읽기 실패"


def _unread(ops: Dict[str, Any], vcenter: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Operations' answer with one more sentence: vCenter's Supervisor list was asked and could not be read.

    A read-only account that may not list Supervisors (HTTP 403) turned this check off without a word (#852 G-27,
    R582-6): the user saw Operations' "없다고 판단하지 않음" and nothing said the second source was tried. Not a fact
    about Supervisors -- only that it was not checked, and why. The vCenter is named as merge names it: the answer's
    own host first (the fleet router writes the domain it asked, R907-P1), then the env."""
    why = _unread_why(vcenter)
    if why is None:
        return None
    vc_host = str(vcenter.get("vcenter") or "") or _host("VC_HOST")
    vc_name = f"vCenter({vc_host})" if vc_host else "연결된 vCenter"
    note = f"{vc_name}의 Supervisor 목록도 읽어 보았지만 읽지 못해 함께 확인하지 못했습니다({why})"
    base = str(ops.get("suggested_reply") or ops.get("reply") or "").rstrip()
    out = dict(ops)
    out["suggested_reply"] = f"{base} {note}." if base else f"{note}."
    out["used"] = {**(ops.get("used") or {}), "checked": "vCenter Supervisor 목록 (읽지 못함)"}
    return out


def merge(ops: Dict[str, Any], vcenter: Any, kind: str) -> Optional[Dict[str, Any]]:
    """Operations' "0 objects" answer with vCenter's fact written in, or None to keep it as it is."""
    if isinstance(vcenter, dict) and not vcenter.get("ok"):
        return _unread(ops, vcenter)
    if not isinstance(vcenter, dict):
        return None
    count = vcenter.get("supervisor_count")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        return None
    # Each fact with the system it came from; the names are the env's (lean mode strips most of `used`).
    # API_HOST first: it is the one the Operations product connects to when both are set
    # (backends.apply_env_aliases; fleet._ops_env made the same mistake on 10-16).
    ops_host = _host("API_HOST", "OPS_HOST")
    vc_host = str(vcenter.get("vcenter") or "") or _host("VC_HOST")
    ops_name = f"VCF Operations({ops_host})" if ops_host else "VCF Operations"
    vc_name = f"vCenter({vc_host})" if vc_host else "연결된 vCenter"
    collected = f"{ops_name}에서 수집된 VKS 객체({kind})가 0개"
    if count == 0:
        # The last clause keeps Operations' own advice for the case this check cannot see: Operations has a
        # Supervisor of another vCenter and only what is inside it is missing (#582 QA Q1, Q2).
        # "에도" says Operations has no Supervisor either, which only a Supervisor-level kind tells: with pods
        # (or any kind inside a Supervisor) at zero, Operations may well hold the Supervisor of another vCenter,
        # and the sentence read as if it did not (review of #582, R582-2; admin 2026-11-14).
        both = any(k in kind for k in _SUPERVISOR_LEVEL)
        said = (f"{collected}{'이며' if both else '이고'}, {vc_name}{'에도' if both else '에는'} Supervisor 가 없습니다. "
                f"{_others(vcenter)} 이 확인에 들어 있지 않습니다 -- "
                "그쪽에 Supervisor 가 있다면 Operations 의 수집(SupervisorAdapter) 설정·상태를 확인하세요.")
    elif any(k in kind for k in _SUPERVISOR_LEVEL):
        sups = [s for s in vcenter.get("supervisors") or [] if isinstance(s, dict) and s.get("name")]
        shown = sups[:5]
        named = ", ".join(f"{s['name']} {s.get('config_status') or '상태 모름'}" for s in shown)
        # Counted from the names written, not from five: an item without a name is not written, and
        # "외 1개" after three names of six was two short (review of #582, R582-9).
        more = f" 외 {count - len(shown)}개" if count > len(shown) and named else ""
        states = [str(s.get("config_status") or "").upper() for s in sups]
        running = vcenter.get("running")
        if (isinstance(running, int) and running > 0) or "RUNNING" in states:
            why = "Operations 의 수집(vSphere Supervisor 어댑터 SupervisorAdapter)이나 계정의 객체 범위를 확인하세요."
        elif all(states) and states and (running == 0 or count == len(sups)):
            why = "RUNNING 인 것이 없어 Operations 에 아직 객체가 없을 수 있습니다 -- vCenter 에서 Supervisor 상태를 먼저 확인하세요."
        else:
            why = "Operations 의 수집 상태와 vCenter 의 Supervisor 상태를 확인하세요."
        said = (f"{collected}인데, {vc_name}에는 Supervisor 가 {count}개 있습니다"
                f"{f'({named}{more})' if named else ''}. {why}")
    else:
        # Something inside a Supervisor is missing while vCenter has Supervisors: vCenter's count adds nothing.
        return None
    out = dict(ops)
    out["suggested_reply"] = said
    out["used"] = {**(ops.get("used") or {}), "checked": "vCenter Supervisor 목록"}
    return out
