"""Every datastore's total, used and free space in one ops_query answer.

Why this exists (159 rehearsal F2, issue #57 section 2, 2026-10-22, admin change agreed with developer B):
"데이터스토어 목록이랑 용량 보여줘" reached the attribute catalog, whose "용량" -> "capacity" match picked
one attribute, and the answer was twelve datastores with "Capacity Provisioned" only -- no free space,
which was the point of the question. This answers the same sentence with the three keys this server
already reads for datastores (no new key is guessed):

- diskspace|capacity     total, as _compare_periods reads it
- capacity|used_space    used, vCenter's "사용됨" (capacity - free); diskspace|used counts VM data only
                         and missed vSAN replicas (2026-10-12, see ToolService._latency_key_for_kind)
- diskspace|freespace    free, the metric map's "여유 공간"; used only when used_space is missing

The gateway sends an unnamed space list asked of an Operations tool to vcenter_query (live values);
this path is what a direct ops_query call, or one naming Operations, gets. tools.py holds only the
import and one branch in query().
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from . import paging

TOTAL, USED, FREE = "diskspace|capacity", "capacity|used_space", "diskspace|freespace"

_DS = re.compile(r"데이터\s*스토어|datastores?", re.I)
# "사용량" holds "용량" (QA H1 on f209ac8); English words take boundaries ("namespace").
_SPACE = re.compile(r"(?<!사)용량|사용량|사용\s*공간|사용률|(?<![a-z])usage(?![a-z])|여유|남은\s*공간|빈\s*공간|공간|(?<![a-z])(?:capacity|free|space)(?![a-z])", re.I)
# Questions another path answers better: a period, ranking, trend or forecast (_topn_query,
# _capacity_routes), alerts, thresholds, capacity analytics ("남은/잔여 용량" is capacityRemaining),
# charts (the metric paths), provisioning, vSAN and VMs, Kubernetes storage (vks.py), how-to and causes.
# Usage is this table's "사용" column (2nd QA M-A); formats and scopes get the table with SCOPE_LINE.
_ELSEWHERE = re.compile(
    r"추이|트렌드|trend|예측|forecast|predict|상위|하위|(?<![a-z])(?:top|bottom)(?![a-z])|가장|많이|적은\s*순|순위|rank"
    r"|지난|최근|이번\s*(?:주|달)|어제|오늘|\d+\s*(?:분|시간|일|주|개월|달)|일주일|주간|월간|hours?|days?|weeks?|months?"
    r"|알림|알람|경보|경고|alert|alarm|권장|추천|recommend|용량\s*계획|capacity\s*plan|남은\s*(?:일|기간|시간|용량)|잔여"
    r"|remaining|언제|소진|가득|꽉|부족|증가|늘어|늘었|감소|줄어|변화|시간대|평균|최대|최소|비교|대비|%|퍼센트"
    r"|이상|미만|초과|이하|프로비저닝|provision|오버커밋|overcommit|(?<![a-z])thin(?![a-z])|지연|latency|iops|성능"
    r"|스냅샷|snapshot|회수|reclaim|reclam|확보|what\s*if|상태|health|건강|위험|risk|효율"
    r"|그래프|graph|차트|chart|그려|그림|대시보드|dashboard|분석|analy|합계|총합|합산|(?<![a-z])sum(?![a-z])"
    r"|문서|(?<![a-z])kb(?![a-z])|매뉴얼|manual|가이드|guide"
    r"|vsan|(?<![a-z])vms?(?![a-z])|가상\s*머신"
    r"|namespace|네임스페이스|supervisor|vks|pvc|쿠버네티스|kubernetes|k8s|컨테이너|container"
    r"|방법|절차|how\s*to|원인|이유|왜|why", re.I)
# A format, cluster, host or object name narrows the question, which this table does not: it
# answers with every datastore and says so on top (2nd QA M-A, admin: usage asked of Operations
# directly gets the four columns; the gateway still keeps such sentences with Operations).
_SCOPE = re.compile(r"vmfs|nfs|vvol|클러스터|cluster|호스트|(?<![a-z])host"
                    r"|(?<![\w.\-])[A-Za-z][\w.\-]*[\d\-.][\w.\-]*[\w](?![\w.\-])", re.I)
SCOPE_LINE = "형식·범위 필터 없이 전체 표시(no format/scope filter)."

NOTE = "Operations 값은 수집 주기(약 5분) 기준입니다. 지금 값은 vCenter 에서 확인합니다."


# 지금 용량이 부족한(가득 찬) 데이터스토어(A5, 159 Open WebUI 2026-10-26). "어떤 데이터스토어에서 용량이 부족하지?" 가
# 159 에서 카탈로그의 "Capacity Provisioned (GB)" 한 열 표로(여유·사용률 없음), 오프라인에서는 no_match 로 나갔다.
# 지금 여유 공간은 vCenter 데이터스토어 목록(여유 GB·여유 %)이 답한다 -- vcenter_query 로 넘긴다.
# A datastore short of space now (A5, 159 Open WebUI 2026-10-26): "어떤 데이터스토어에서 용량이 부족하지?" got the
# catalog's lone "Capacity Provisioned (GB)" column on 159 (no free space, no used %) and no_match offline.
# vCenter's datastore list (free GB, free %) answers the current value, so it goes to vcenter_query.
_SHORT = re.compile(r"부족|모자라|모자란|모자르|가득|꽉|running\s+out|out\s+of\s+(?:disk\s+)?space"
                    r"|(?<![a-z])full(?![a-z])", re.I)
# 공간 낱말 없이도 공간을 뜻하는 말. / Words that mean space even without a space word.
_FULLNESS = re.compile(r"가득|꽉|running\s+out|out\s+of\s+(?:disk\s+)?space|(?<![a-z])full(?![a-z])", re.I)
# Operations 에 남는 것: _ELSEWHERE(기간·순위·추이·예측·알림·원인·vSAN·VM …, #78 의 사용률 top 5·추이 포함)에
# 더해 앞으로의 부족("부족해질까", 예측 쪽), Operations 를 직접 말한 문장, 형식·범위·이름(_SCOPE).
# Stays with Operations: _ELSEWHERE (periods, rankings, trends, forecasts, alerts, causes, vSAN, VMs ... and
# #78's usage-% top 5 and trend), a future shortage (a forecast), a sentence naming Operations, and _SCOPE.
# "꽉 차면 어떻게 해?" 같은 대처 질문(QA 10-26 회귀 문장)도 남는다 -- 지금 목록이 답이 아니다.
# A what-to-do question ("데이터스토어가 꽉 차면 어떻게 해?", QA 10-26 set) stays too: the list is no answer to it.
_SHORT_STAYS = re.compile(r"해질|해져|질\s*까|될\s*까|예정|앞으로|operations|오퍼레이션|(?<![a-z])ops(?![a-z])"
                          r"|aria|사용률|usage|어떻게|어떡|차면|되면|하면|대처|대응|조치|해결|(?<![a-z])(?:how|what)(?![a-z])",
                          re.I)

OWNER = "vCenter"
SHORT_REPLY = ("확인할 곳(Where to check): vCenter 데이터스토어 목록의 여유 공간(free GB·free %), 지금 값(live). "
               "VCF Operations 값은 수집 주기(약 5분) 기준입니다.")


def asks_shortage(request: str) -> bool:
    """지금 공간이 부족한 데이터스토어를 묻는 문장. / Which datastore is short of space now."""
    text = request or ""
    if not (_DS.search(text) and _SHORT.search(text)):
        return False
    if not (_SPACE.search(text) or _FULLNESS.search(text)):
        return False
    # 한국어 문장만. 영어 문장("which datastore is running out of space?")은 vcenter_query 가 문서 검색으로 답해
    # 지금보다 낫지 않았다(QA 10-26) -- 게이트웨이 asks_datastore_space_list 도 영어는 목록 낱말이 있을 때만 넘긴다.
    # Korean sentences only: vcenter_query answered the English one from its documents, no better than today
    # (QA 10-26); the gateway's asks_datastore_space_list moves English only with a list word too.
    if not re.search(r"[가-힣]", text):
        return False
    rest = _SHORT.sub(" ", text)
    return not (_ELSEWHERE.search(rest) or _SHORT_STAYS.search(text) or _SCOPE.search(text))


def shortage_redirect() -> Dict[str, Any]:
    """게이트웨이가 읽는 넘김 모양(not_available_yet + owned_by, redirect/other_tool).
    The hand-over the gateway reads: not_available_yet + owned_by, and redirect/other_tool."""
    return {"error": "not_available_yet", "topic": "datastore_free_space_now",
            "owner": OWNER, "owned_by": OWNER, "when": "",
            "redirect": "other_tool", "other_tool": "vcenter_query",
            "suggested_reply": SHORT_REPLY,
            "next_step": ("Ask vcenter_query the same sentence (its datastore list shows free GB and free %). "
                          "Do not guess a number and do not substitute a different metric.")}


def asks(request: str) -> bool:
    text = request or ""
    return bool(_DS.search(text) and _SPACE.search(text) and not _ELSEWHERE.search(text))


def _num(x: Optional[float]) -> str:
    # "<0.01" rather than 0: a full datastore must not read as "no value" (issue #57 section 5).
    if x is None:
        return "-"
    if 0 < abs(x) < 0.01:
        return "<0.01"
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def rows_of(objs: Dict[str, str], values: Dict[str, Dict[str, Any]]) -> List[Dict[str, str]]:
    """Name, total, used, free, free% per datastore, least free first so a full one is never cut off."""
    out = []
    for rid, name in objs.items():
        v = values.get(rid, {})
        total, used, free = v.get(TOTAL), v.get(USED), v.get(FREE)
        if total is not None and used is not None:
            free = max(0.0, total - used)
        elif total is not None and free is not None:
            used = max(0.0, total - free)
        pct = (free / total * 100) if total and free is not None else None
        out.append({"이름": str(name), "총용량(GB)": _num(total), "사용(GB)": _num(used),
                    "여유(GB)": _num(free), "여유(%)": _num(pct),
                    "_pct": pct})
    out.sort(key=lambda r: (r["_pct"] is None, r["_pct"] if r["_pct"] is not None else 0, r["이름"]))
    for r in out:
        r.pop("_pct")
    return out


async def _latest(svc, objs: Dict[str, str]) -> Dict[str, Dict[str, float]]:
    """Latest value of the three keys per datastore, unrounded. ToolService._catalog_values rounds to
    two decimals first, which turned 4 MB free into 0 before "<0.01" could be shown (QA L4)."""
    values: Dict[str, Dict[str, float]] = {rid: {} for rid in objs}
    op = svc.index.get("post_suite_api_api_resources_stats_latest_query")
    if op is None:
        return values
    ids = list(objs)
    # One key per call: the response's statKey.key is redacted, so several keys in one call
    # could not be told apart (same reason as _catalog_values).
    for key in (TOTAL, USED, FREE):
        for i in range(0, len(ids), 100):
            out = await svc.invoke_api(op.op_id, body={"resourceId": ids[i:i + 100], "statKey": [key],
                                                       "currentOnly": True}, budget=5_000_000)
            data = out.get("data")
            for v in (data.get("values") or []) if isinstance(data, dict) else []:
                for st in (v.get("stat-list", {}).get("stat") or []):
                    nums = [x for x in (st.get("data") or []) if isinstance(x, (int, float))]
                    if nums and v.get("resourceId") in values:
                        values[v["resourceId"]][key] = float(nums[-1])
    return values


async def answer(svc, request: str, budget: Optional[int]) -> Optional[Dict[str, Any]]:
    """The space table, or None (no datastores or no value at all) so query() takes its old path."""
    from .tools import _as_records, wire_len
    listing = await svc.invoke_api("getResources", query={"resourceKind": "Datastore"},
                                   limit=1000, budget=5_000_000)
    objs = {(r.get("id") or r.get("identifier")): r.get("name") for r in _as_records(listing.get("data"))
            if (r.get("id") or r.get("identifier")) and r.get("name")}
    if not objs:
        return None
    values = await _latest(svc, objs)
    if not any(values[rid].get(TOTAL) is not None for rid in values):
        return None
    rows = rows_of(objs, values)
    cap = budget or svc.config.max_response_chars

    def render(n: int) -> Dict[str, Any]:
        head = ((SCOPE_LINE + "\n") if _SCOPE.search(request or "") else "") + (
                f"데이터스토어 {len(rows)}개의 총용량·사용·여유입니다(여유 적은 순)."
                + (f" 표시 {n}개 / 전체 {len(rows)}개. {paging.rest_note(n, len(rows), '개')}" if n < len(rows) else ""))
        return {"status": "ok", "ok": True,
                "reply": svc._reply_with_table(head, rows[:n]) + "\n\n" + NOTE,
                "note": NOTE + " 여유 = 총용량 - 사용(capacity/used_space, vCenter '사용됨' 기준).",
                "used": {"attributes": [TOTAL, USED, FREE]}}
    n = len(rows)
    result = render(n)
    while n > 1 and wire_len(result) > cap:
        n = max(1, n - max(1, n // 4))
        result = render(n)
    paging.remember("데이터스토어 총용량·사용·여유", rows, n, svc.config.paging)
    return result
