"""vSAN Cluster 객체의 지표 그룹(Slack, 공간 효율, 스냅샷, 용량 예측, What If, 컴포넌트 한도,
기본 정책, 성능)을 ops_query 한 번으로 답한다.

따로 있던 vsan-mcp 모듈의 vsan_query 를 여기로 옮겼다(2026-10-15, 관리자). 모델이 vSAN 상태
질문을 어차피 ops_query 로 보냈고(랩 10문항 중 Q9/Q10), 도구가 하나 줄면 16K 모델이 가볍다.
사용률·resync 는 tools.py 의 _vsan_query 가 그대로 맡고, 여기는 그 밖의 그룹만 본다.

키 이름을 고정하지 않는다. 랩(9.1.1) 의 vSAN Cluster(VirtualSANDCCluster) 는 지표를
vsan|<그룹>|<이름> 으로, Operations 자체 그룹은 <그룹>|<이름>(OnlineCapacityAnalytics|
timeRemaining) 으로 가진다. 객체의 statkeys 목록을 읽고 그룹으로 고른다.

호출은 invoke_api 가 아니라 build_request + client.send 로 한다. invoke_api 의 redact 가
"key" 필드를 지워, 응답의 statKey.key 로 어느 값이 어느 지표인지 알 수 없게 된다.
tools.py 에는 import 한 줄과 query() 의 분기 한 줄만 있다.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from .api_client import redact
from .invoker import build_request

log = logging.getLogger("product_mcp.vsan_groups")

VSAN_KIND = "VirtualSANDCCluster"

# 질문 낱말 -> 그룹. 토큰은 키의 그룹 부분(_group_of, 소문자)에 대한 부분 문자열.
GROUPS: Tuple[Tuple[str, Tuple[str, ...], Tuple[str, ...]], ...] = (
    # 리빌드·리밸런싱 여유(sweep 11-02: "사용률 70% 초과 — 리빌드 용량 부족·리밸런싱 제한 리스크") 는 예약 용량(Slack)
    # 과 What If(장애 시 유효 여유)·Disk Space 를 함께 본다(_picked 가 더한다).
    # Rebuild / rebalance headroom (sweep 11-02) reads the reserve (slack), the What If free space and disk space together.
    ("Reserved Capacity (Slack Space)", ("slack", "슬랙", "예약 용량", "reserved", "리빌드", "rebuild", "재구축",
                                         "리밸런", "rebalance", "복구 용량", "복구 공간"), ("reserved", "slack")),
    ("Space Efficiency", ("효율", "압축", "중복 제거", "dedup", "compression", "efficiency"),
     ("efficiency", "dedupcompress")),
    ("Snapshot Usage", ("스냅샷", "snapshot"), ("snapshot",)),
    # "남은 시간" 은 넣지 않는다: "재동기화 남은 시간" 은 resync 이고 timeRemaining 은
    # 용량이 찰 때까지의 일수다(검토 2026-10-15).
    ("Capacity Forecast", ("예측", "용량 소진", "forecast", "권장 크기"), ("onlinecapacityanalytics",)),
    ("What If Analysis", ("what if", "whatif", "가정", "장애 시", "장애나면", "고장 나면"), ("whatif",)),
    ("Component Limit", ("구성요소", "컴포넌트", "component"), ("component",)),
    ("Default Storage Policy", ("정책", "policy", "ftt"), ("whatifdefaultpolicy",)),
    ("Performance", ("성능", "iops", "처리량", "throughput", "performance", "혼잡", "congestion"),
     ("performance", "kpi")),
    # 아래 셋은 다른 그룹과 같이 물었을 때만 여기서 답한다(혼자면 _vsan_query 몫).
    ("Resync", ("재동기화", "리싱크", "resync"), ("resync",)),
    ("Health", ("상태", "health", "헬스"), ("health",)),
    ("Disk Space", ("용량", "공간", "사용률", "사용량", "capacity", "space"), ("diskspace",)),
)
_OWN = {t for t, _, _ in GROUPS[:8]}

# "ks-mgmt-cl01-ds-vsan01 의 성능" 은 데이터스토어 이름 안의 vsan 이다 -- 낱말로 본다.
_VSAN = re.compile(r"(?<![a-z0-9-])vsan(?![a-z0-9])|브이샌")
# 기간을 말하면 현재값이 아니라 추이다: 지표 경로(_metric_query) 몫.
_PERIOD = re.compile(r"추이|지난|최근\s*\d|일주일|하루|동안|기간|trend|history|초과")
# "70% 초과" 는 기간이 아니라 기준선이다(sweep 11-02) -- 기간 검사 전에 지운다.
# "70% 초과" is a threshold, not a period (sweep 11-02): dropped before the period test.
_THRESHOLD = re.compile(r"\d+\s*%\s*(?:초과|이상|넘)")
# "리빌드/재구축 진행 중이야?" is the resync question (tools._vsan_query), not the reserve table (QA F6):
# the rebuild words count only without a progress word.
_REBUILD = re.compile(r"리빌드|rebuild|재구축|리밸런|rebalance|복구\s*(?:용량|공간)")
_PROGRESS = re.compile(r"진행|상태|중이|남은\s*시간|얼마나\s*남|remaining|in\s*progress|status")
# 알림·순위·VM 목록·원인·방법·변경은 다른 경로의 질문이다. 이 분기는 알림·top N 경로보다 앞에
# 있어서, 걸리면 "vSAN 스냅샷 알림 있어?" 가 지표 표로 바뀌었다(QA V2 2026-10-15).
_ELSEWHERE = re.compile(r"알림|알람|경보|alert|alarm|top\s*\d|상위|하위|가장|순위|\brank|목록|리스트|\blist\b"
                        r"|(?<![a-z0-9])vms?(?![a-z0-9])|가상\s*머신|원인|이유|왜|방법|절차|how\s*to|변경|바꾸"
                        r"|위반|준수|compliance")


def _picked(request: str) -> List[Tuple[str, Tuple[str, ...]]]:
    low = _THRESHOLD.sub(" ", (request or "").lower())
    period = bool(_PERIOD.search(low))
    out = []
    if _REBUILD.search(low) and not _PROGRESS.search(low):
        # The rebuild question is the reserve, the What If free space and the disk space in one table.
        low = low + " what if 사용률"
    for title, words, tokens in GROUPS:
        if title == "Performance" and period:
            continue
        hit = [w for w in words if w in low]
        if hit:
            out.append((title, tokens))
            if title in _OWN:
                # "공간 효율" 의 "공간", "slack 용량" 의 "용량" 이 Disk Space 를 또 고르지 않게
                # 앞 그룹이 쓴 낱말과 홀로 선 "공간"·"용량" 을 지운다. 따로 물은 "사용률" 은 남는다.
                for w in sorted(hit, key=len, reverse=True):
                    low = low.replace(w, " ")
                low = re.sub(r"(?<!\S)(?:공간|용량)(?=\s|$|[은는이가을를도])", " ", low)
    return out


def asks(request: str) -> bool:
    """이 문장이 여기서 답할 vSAN 그룹 질문인지(vSAN 낱말 + 여기 그룹 하나 이상)."""
    low = _THRESHOLD.sub(" ", (request or "").lower())
    if not _VSAN.search(low) or _ELSEWHERE.search(low) or _PERIOD.search(low):
        return False
    if _REBUILD.search(low) and _PROGRESS.search(low):
        return False                                   # resync progress: tools._vsan_query answers it
    return any(t in _OWN for t, _ in _picked(request))


def _group_of(key: str) -> str:
    """vsan|<그룹>|이름 이면 그 그룹, Operations 자체 그룹(<그룹>|이름)이면 그것."""
    parts = key.split("|")
    if parts[0] == "vsan":
        group = parts[1].lower() if len(parts) > 2 else ""
        # WhatIf:<정책> 은 관리자가 지은 이름을 품는다("ks-snapshot-policy"). 토큰을 그 이름에
        # 맞추면 행이 엉뚱한 그룹에 들어갔다(QA 2026-10-15).
        return "whatif" if group.startswith("whatif:") else group
    return parts[0].lower() if len(parts) > 1 and parts[0] not in ("badge", "System Attributes") else ""


def _metric_label(key: str) -> str:
    # What If 키는 그룹 안의 정책 이름만 다르다(vsan|WhatIf:<정책>|effectiveFreeSpace).
    # 정책을 안 붙이면 모든 행이 "effectiveFreeSpace" 로 읽힌다.
    parts = key.split("|")
    if len(parts) > 2 and parts[1].lower().startswith("whatif:"):
        return f"{parts[1][7:].strip()}: {parts[-1]}"
    return parts[-1]


def _cluster_token(text: str) -> str:
    """문장에 적힌 클러스터 이름(이름처럼 생긴 첫 토큰)."""
    low = (text or "").lower()
    for m in re.finditer(r"(?<![a-z0-9.-])[a-z][a-z0-9-]*\d[a-z0-9.-]*", low):
        tok = m.group(0).rstrip(".")
        if not re.fullmatch(r"(?:top|bottom|x|pcie|gen|vsphere|vsan|vcf|ftt|raid)\d+[a-z]?", tok):
            return tok
    return ""


class _Fail(RuntimeError):
    pass


# invoke_api 의 정책·승인 게이트를 거치지 않으므로, 부를 수 있는 것을 읽기 넷으로 못박는다(QA V4).
# stats/latest/query 는 POST 지만 조회다.
_ALLOWED = ("getResources", "getStatKeys", "getResourceProperties",
            "post_suite_api_api_resources_stats_latest_query")


async def _send(svc, op_id: str, path_params=None, query=None, body=None) -> Any:
    if op_id not in _ALLOWED:
        raise _Fail(f"{op_id} 는 vSAN 그룹 경로에서 부르지 않음")
    op = svc.index.get(op_id)
    if op is None:
        raise _Fail(f"{op_id} 가 스펙에 없음")
    prepared = build_request(op, svc.config.base_url, path_params=path_params, query=query, body=body,
                             document=svc.index.specs.get(op.spec_name))
    try:
        status, payload, _ = await svc.client.send(prepared)
    except Exception as exc:                    # noqa: BLE001 - 실패는 실패로 답한다
        raise _Fail(f"{op.method.upper()} {op.path}: {type(exc).__name__}") from exc
    if not 200 <= status < 300:
        raise _Fail(f"{op.method.upper()} {op.path} HTTP {status}")
    return payload if isinstance(payload, dict) else {}


async def _clusters(svc) -> List[Dict[str, str]]:
    got = await _send(svc, "getResources", query={"resourceKind": VSAN_KIND, "pageSize": 200})
    return [{"id": r.get("identifier"), "name": (r.get("resourceKey") or {}).get("name") or r.get("name") or ""}
            for r in got.get("resourceList") or [] if r.get("identifier")]


async def _stat_keys(svc, rid: str) -> List[str]:
    got = await _send(svc, "getStatKeys", path_params={"id": rid})
    return [k.get("key") for k in got.get("stat-key") or [] if isinstance(k, dict) and k.get("key")]


async def _latest(svc, rid: str, keys: List[str]) -> Dict[str, float]:
    if not keys:
        return {}
    got = await _send(svc, "post_suite_api_api_resources_stats_latest_query",
                      body={"resourceId": [rid], "statKey": keys, "currentOnly": True})
    out: Dict[str, float] = {}
    for v in got.get("values") or []:
        for s in (v.get("stat-list") or {}).get("stat") or []:
            key = (s.get("statKey") or {}).get("key")
            nums = [x for x in s.get("data") or [] if isinstance(x, (int, float))]
            if key and nums:
                out[key] = nums[-1]
    return out


_SECRET = re.compile(r"password|token|secret|session", re.I)


async def _properties(svc, rid: str) -> Dict[str, Any]:
    got = await _send(svc, "getResourceProperties", path_params={"id": rid})
    # 응답이 invoke_api 의 redact 를 거치지 않으므로: 자격증명처럼 생긴 이름은 버리고 값은 redact 한다
    # (이 응답의 키 이름은 "name" 이라 redact 의 "key" 규칙에 걸리지 않는다).
    return {p.get("name"): redact(p.get("value")) for p in got.get("property") or []
            if isinstance(p, dict) and p.get("name") and not _SECRET.search(p["name"])}


def _fail(detail: str, reply: str) -> Dict[str, Any]:
    return {"error": "query_failed", "detail": detail, "suggested_reply": reply,
            "note": "Reply with `suggested_reply` only.", "used": {"source": "VCF Operations vSAN"}}


async def answer(svc, request: str, name: str = "", budget: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """한 번의 ops_query 로: vSAN 클러스터(최대 3개)마다 물은 그룹(최대 3개)의 현재값 표.

    name 이 vSAN 클러스터가 아니면(호스트·VM) None -- 이름 블록이 그 대상의 지표로 답한다.
    "esx08 vSAN 성능"(name=esx08) 이 "클러스터 없음 + 전체 클러스터 표" 가 되었다(검토 2026-10-15)."""
    from .tools import wire_len                 # tools 가 이 모듈을 import 하므로 여기서
    groups = _picked(request)[:3]
    try:
        clusters = await _clusters(svc)
    except _Fail as exc:
        return _fail(str(exc), f"Operations vSAN 조회 실패(query failed): {exc}.")
    if not clusters:
        return _fail("no VirtualSANDCCluster",
                     "Operations 에 vSAN 클러스터 객체(VirtualSANDCCluster) 0개. vSAN 수집 설정 확인.")
    want = (name or "").strip().lower() or _cluster_token(request)
    note = ""
    if want:
        picked = [c for c in clusters if want in c["name"].lower()]
        if picked:
            clusters = picked
        elif name:
            return None
        else:
            # 그 클러스터의 답이 아니라는 것을 표보다 먼저 말한다(QA 2026-10-15).
            note = f" '{want}' 이름의 vSAN 클러스터 없음(no match) -- 전체 클러스터 기준."
    if len(clusters) > 3:
        note += f" 클러스터 표시(shown) 3/{len(clusters)}, 이름으로 좁혀 물어보기."
    rows, missing = [], []
    try:
        for c in clusters[:3]:
            keys = await _stat_keys(svc, c["id"])
            props = await _properties(svc, c["id"])
            for title, tokens in groups:
                mine = [k for k in keys if any(t in _group_of(k) for t in tokens)][:25]
                values = await _latest(svc, c["id"], mine)
                pmine = {k: v for k, v in props.items() if k.lower().startswith("vsan|")
                         and any(t in k.split("|")[1].lower() for t in tokens)}
                if not values and not pmine:
                    missing.append(title)
                for k in mine:
                    if k in values:
                        rows.append({"클러스터(Cluster)": c["name"], "그룹(Group)": title,
                                     "지표(Metric)": _metric_label(k), "값(Value)": round(values[k], 2)})
                for k, v in list(pmine.items())[:10]:
                    rows.append({"클러스터(Cluster)": c["name"], "그룹(Group)": title,
                                 "지표(Metric)": k.split("|", 2)[-1], "값(Value)": v})
    except _Fail as exc:
        return _fail(str(exc), f"Operations vSAN 조회 실패(query failed): {exc}.")
    names = ", ".join(c["name"] for c in clusters[:3])
    head = (f"vSAN 클러스터(cluster) {names}: {', '.join(t for t, _ in groups)} "
            f"지표 {len(rows)}개(Operations 현재값, current; 단위는 Operations 화면과 같음, units as shown there).")
    if missing:
        head += f" 값 없는 그룹(no data): {', '.join(sorted(set(missing)))}."
    if _REBUILD.search((request or "").lower()) and not _PROGRESS.search((request or "").lower()):
        # The judgement is the operator's, from these three groups; the 70% line is the customer's own threshold.
        head += (" 리빌드 점검(rebuild check): 사용률이 70% 를 넘으면 호스트 1대 장애 시 재구축 공간이 모자랄 수 있음 -- "
                 "예약 용량(Slack)·What If 장애 시 유효 여유·Disk Space 값으로 판단, 리밸런싱은 여유 공간이 있어야 동작.")
    head += note
    used = {"source": "VCF Operations", "op_id": "post_suite_api_api_resources_stats_latest_query",
            "resourceKind": VSAN_KIND, "groups": [t for t, _ in groups]}
    cap = budget or svc.config.max_response_chars

    def build(shown: List[Dict[str, Any]]) -> Dict[str, Any]:
        first = head + (f" 표시(shown) {len(shown)}/{len(rows)}." if len(shown) < len(rows) else "")
        return {"status": "ok", "ok": True, "reply": svc._reply_with_table(first, shown), "used": used,
                "note": "Print `reply` verbatim, all tables. One call answered it."}
    keep = len(rows)
    out = build(rows)
    while keep > 1 and wire_len(out) > cap:
        keep -= 1
        out = build(rows[:keep])
    return out
