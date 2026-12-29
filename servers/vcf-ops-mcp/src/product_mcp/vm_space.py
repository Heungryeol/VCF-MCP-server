"""VM 의 "실사용 용량"·"사용 용량"·"디스크 용량" 은 디스크 사용량이다(158, 12-28).
A VM's "used capacity" is its disk space used.

"bvx-mcp 실사용 용량 알려줘" 가 카탈로그의 "용량" -> "capacity" 에 맞아 "Total Capacity (MHz) 9600"(CPU 용량)이 됐고, "bvx-mcp 디스크 용량" 은 VM 에 없는
키(diskspace|capacity)라 no_data 였다. 이름이 VM 하나로 확인된 문장만, 그리고 이름·이 말·묻는 말뿐인 문장만 받는다(허용 목록): 남은 기간·추이·CPU·늘려줘 가
있으면 전처럼 답한다. 클러스터·호스트·데이터스토어의 "용량" 은 여기 오지 않는다.
The catalog matched "용량" to the CPU's Total Capacity (MHz), and "디스크 용량" to a key a VM does not have. Only for a name that Operations
holds as a VM, and only when nothing but the name, these words and the asking is left; any other word keeps the answer it had.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from . import scope
from .objname import first_label

USED = "diskspace|used"
_USED = r"(?:실제\s*|실)?사용\s*용량"
_PHRASE = re.compile(rf"디스크\s*(?:의\s*)?(?:{_USED}|용량)|{_USED}")
_VM = re.compile(r"(?<![A-Za-z0-9_.\-])vms?(?![A-Za-z0-9_\-])|가상\s*(?:머신|시스템)", re.I)
_REST = re.compile(r"(?:의|은|는|이|가|을|를|도|좀|지금|현재|얼마|얼마나|얼마야|얼마지|얼마인가요|얼마예요|몇\s*(?:gb|기가)(?:야|지|예요)?|뭐야|돼|되나|되나요|알려\s*(?:줘|줘요|주세요)"
                   r"|보여\s*(?:줘|줘요|주세요)|확인해\s*(?:줘|주세요)|조회해\s*(?:줘|주세요)|궁금해|[?.!~\s])*", re.I)
# 순위 문장에서 이 말이 디스크가 아닌 것의 "사용 용량" 인 꼴. / Words that make it the used capacity of something else.
_NOT_DISK = re.compile(r"cpu|씨피유|프로세서|메모리|(?<![a-z])(?:mem|memory|ram|gpu|vgpu)|네트워크|network|데이터\s*스토어|datastore|스토어|호스트\s*(?:별|들)|클러스터\s*(?:별|들)"
                       r"|스냅\s*샷|snapshot|남은|여유|잔여|할당|프로비저닝|vsan|추이|알림|알람", re.I)

# "사용 용량이 80% 넘는 VM": 디스크 사용량은 GB 라 80% 를 80 GB 와 견줬다(158 12-28). % 로 말한 문장은 전처럼 답한다. / In GB, 80% was compared with 80 GB.
_IN_PERCENT = re.compile(r"[%％]|퍼센트|퍼센티지|percent|비율|\d\s*프로(?!비저닝|세서|세스|그램|젝트|파일)", re.I)


def asks(request: str, name: str = "") -> str:
    """물은 이름, 이 꼴이 아니면 "". / The name asked about, "" for any other sentence."""
    text, who = request or "", (name or "").strip()
    if len(text) > 200 or len(_PHRASE.findall(text)) != 1:
        return ""
    if not who:
        said = list(dict.fromkeys(sum(scope.candidates(text), [])))
        if len(said) != 1:
            return ""
        who = said[0]
    rest = text
    for form in dict.fromkeys((who, first_label(who))):
        rest = re.sub(rf"(?<![A-Za-z0-9_.\-]){re.escape(form)}(?![A-Za-z0-9_\-])", " ", rest, count=1, flags=re.I)
    rest = _VM.sub(" ", _PHRASE.sub(" ", rest))
    return who if _REST.fullmatch(rest) else ""


def as_disk_usage(request: str) -> str:
    """"실사용 용량이 가장 큰 VM 5개": 디스크 사용량 순위다. CPU 사용률 순위였다. / A ranking of VMs by it is by disk used; it was by CPU usage."""
    text = request or ""
    if not _VM.search(text) or _NOT_DISK.search(text) or _IN_PERCENT.search(text):
        return request
    return re.sub(rf"(?:디스크\s*)?{_USED}", "디스크 사용량", text)


async def answer(svc, request: str, name: str, budget: Optional[int]) -> Optional[Dict[str, Any]]:
    """그 VM 의 지금 디스크 사용량. VM 이 아니면 None(전처럼 답한다). / That VM's disk space used now; None when it is no VM."""
    who = asks(request, name)
    if not who:
        return None
    from .tools import _as_records                    # tools imports this module
    found = await svc.invoke_api("getResources", query={"name": [who], "resourceKind": ["VirtualMachine"]}, limit=100, budget=500000)
    vms = {str(r.get("id") or r.get("identifier")): str(r.get("name")) for r in _as_records(found.get("data")) if first_label(r.get("name")) == first_label(who)
           and str(r.get("state") or "").upper() != "NOT_EXISTING" and str(r.get("kind") or "VirtualMachine") == "VirtualMachine"}
    if not vms or await svc._kinds_of(who) - {"VirtualMachine"}:
        return None
    used = {"statKey": USED, "resolved_name": next(iter(vms.values()))}
    values: Dict[str, float] = {}
    latest = True
    for latest in (True, False):                      # 꺼진 VM 은 지금 값이 없다: 마지막 값. / A VM that is off has none now: its last one.
        out = await svc.invoke_api("post_suite_api_api_resources_stats_latest_query",
                                   body=dict({"resourceId": list(vms), "statKey": [USED]}, **({"currentOnly": True} if latest else {})), budget=200000)
        status = out.get("status")
        if out.get("error") or not out.get("ok", True) or (isinstance(status, int) and status >= 400):
            return {"error": "read_failed", "detail": f"{USED} of {who!r} not read: {out.get('error') or status}",
                    "suggested_reply": f"{who} 의 디스크 사용량을 Operations 에서 읽지 못했습니다(not read). 없다는 뜻이 아닙니다. 잠시 뒤 다시 물어봐 주세요.", "used": used}
        data = out.get("data")
        for v in (data.get("values") or []) if isinstance(data, dict) else []:
            for st in (v.get("stat-list") or {}).get("stat") or []:
                xs = [x for x in st.get("data") or [] if isinstance(x, (int, float))]
                if xs and v.get("resourceId") in vms:
                    values[v["resourceId"]] = xs[-1]
        if values:
            break
    if not values:
        return {"error": "no_data", "detail": f"no {USED} value for {who!r}", "used": used,
                "suggested_reply": f"{who} 의 디스크 사용량(disk space used) 값이 Operations 에 없습니다(no data)."}
    when = "현재(current)" if latest else "마지막 수집값(last collected)"
    rows = [{"이름": nm, "디스크 사용량(GB)": round(values[rid], 2) if rid in values else "-"} for rid, nm in vms.items()]
    if len(rows) == 1:
        head = f"{rows[0]['이름']} 의 디스크 사용량(실사용, disk space used)은 {rows[0]['디스크 사용량(GB)']} GB 입니다. {when} 기준."
    else:
        head = f"'{who}' 이름의 VM {len(rows)}개의 디스크 사용량(실사용, disk space used)입니다. {when} 기준."
    return {"status": "ok", "ok": True, "reply": svc._reply_with_table(head, rows[:20]), "used": used}
