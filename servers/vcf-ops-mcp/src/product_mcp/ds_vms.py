"""사용률이 높은 데이터스토어와 그 위의 VM 을 한 답으로.

왜 있는가(159 Open WebUI, 2026-10-23 10:55 KST): "사용률이 높은 데이터스토어에 있는 vm들 알려줘" 가
ops_top_n(kind=Datastore, metric=usage)으로 와서 사용량(GB) 순위로 나갔다 -- 가장 큰 vSAN(사용 16%)이
1위였고 VM 은 하나도 없었다. 모델은 "이름을 지정해 다시 물어보라" 고 썼다. vCenter 의 "데이터스토어 + VM"
경로(overview.wants_datastore_pressure)는 부족·미만 같은 낱말만 받고, "사용률" 문장은 Operations 몫이라며
돌려보낸다(같은 시각 .159 로그: vcenter_query -> ops_query (owner)). 그래서 여기서 답한다.

- 순위는 사용률 % = 사용 / 총용량. ds_space 가 읽는 세 키 그대로다(새 키를 짐작하지 않는다). Operations 의
  capacity|usedSpacePct 와 같은 값이다(.158 ops-probe 10-23: esx09-datastore-bay8 3124.84/3576.75 = 87.37).
- VM 은 1위 데이터스토어의 parents 관계에서. Operations 에서는 VM 이 데이터스토어의 자식이 아니라 부모다
  (같은 probe: children 은 비었고 parents 에 VM 5대·호스트·데이터센터).
- 받는 문장은 허용 목록이다: "꽉 찬 데이터스토어" 꼴의 말 + VM + 조사·"보여줘" 같은 채움말만. 막는 낱말 목록으로
  했더니 독립 QA(10-23)에서 "사용률이 높은 VM 의 데이터스토어", "vSAN 데이터스토어 …", "… VM 옮겨줘", "다음 주에 …"
  가 모두 이 답으로 왔다 -- 다른 것을 물은 문장에 그럴듯한 표로 답하는 것이 가장 나쁘다.

tools.py 에는 import 와 _shared_routes 의 분기 한 줄만 있다. 세 tool 이 같은 답을 낸다.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from . import ds_space, paging, scope

HIGH_LINE = 80     # 이 % 이상을 "사용률이 높다" 고 적는다(vSphere 데이터스토어 기본 경고선)

_DSW = r"데이터\s*스토어(?:들)?"
# 데이터스토어를 꾸미는 "많이 쓴" 말. 사용률 낱말이 데이터스토어 바로 앞에 있어야 한다 -- "사용률이 높은 VM 의
# 데이터스토어" 는 VM 을 꾸민다(QA H1).
_TOP = r"(?:가장|제일)?\s*"
_FULL_DS = re.compile(
    rf"(?:사용률|이용률|사용량)(?:이|가)?\s*{_TOP}(?:높은|많은|큰)\s*{_DSW}"
    rf"|{_TOP}(?:꽉|가득|많이)\s*찬\s*{_DSW}"
    rf"|여유\s*(?:공간)?(?:이|가)?\s*{_TOP}(?:적은|부족한|없는)\s*{_DSW}"
    rf"|{_DSW}\s*중\s*(?:사용률|이용률|사용량)(?:이|가)?\s*{_TOP}(?:높은|많은|큰)\s*(?:곳|것)"
    r"|(?:the\s+)?(?:fullest|most\s+(?:used|full)|highest[-\s]usage)\s+datastores?"
    r"|(?:the\s+)?datastores?\s+with\s+the\s+(?:highest|most)\s+(?:usage|utilization|used\s+space)", re.I)
_VM = re.compile(r"(?<![a-z])vms?(?![a-z])|가상\s*머신|virtual\s*machines?", re.I)
# 위 둘을 지운 뒤 남아도 되는 말. 다른 낱말(CPU·vSAN·NFS·이름·기간·옮겨·삭제 …)이 하나라도 남으면 받지 않는다.
_FILLER = re.compile(
    r"\s+|[.,?!·]|에\s*있는|에\s*올라간|에\s*올라가\s*있는|에\s*들어\s*있는|에\s*저장된|위에?\s*있는|위의|안에?\s*있는|안의"
    r"|top\s*\d+|상위\s*\d+\s*(?:개|곳)?|\d+\s*(?:개|곳)|몇\s*대(?:야|인지)?"
    r"|목록|리스트|전부|모두|들|다"
    r"|알려\s*줘|보여\s*줘|알려\s*주세요|보여\s*주세요|뭐야|어떤\s*거야|있어|있나요?|있니|좀|줘"
    r"|에서|에|의|은|는|이|가|을|를"
    r"|(?<![a-z])(?:which|what|are|is|there|on|in|of|the|show|list|me|all)(?![a-z])", re.I)
# ops_top_n 은 "<문장> <metric>" 을 넘긴다(server.py). 끝에 붙은 지표 칸은 문장이 아니다.
_TRAILING_METRIC = re.compile(r"\s+(?:disk\s*|디스크\s*)?(?:usage|utilization|used\s*space|capacity|space"
                              r"|사용률|사용량|용량)\s*$", re.I)
# 여러 데이터스토어를 말한 문장, 또는 선을 넘은 곳이 둘 이상일 때: VM 은 1위 것만 보인다고 적는다(QA M6, #62 QA M1).
_SEVERAL = re.compile(r"데이터\s*스토어들|상위\s*[2-9]|top\s*[2-9]|[2-9]\s*(?:개|곳)|전부|모두", re.I)


def _takes(text: str) -> bool:
    if not (_FULL_DS.search(text) and _VM.search(text)):
        return False
    rest = _VM.sub(" ", _FULL_DS.sub(" ", text, count=1))
    return not _FILLER.sub("", rest)


def asks(request: str) -> bool:
    # 끝의 지표 칸을 떼고도 본다 -- 영어 문장은 "… highest usage" 처럼 그 낱말로 끝날 수 있다.
    text = request or ""
    return _takes(text) or _takes(_TRAILING_METRIC.sub("", text))


async def _vms_on(svc, rid) -> tuple:
    """(1위 데이터스토어의 VM 이름들, 실패 이유). 없어진 VM 은 세지 않는다."""
    from .tools import _as_records
    out = await svc._relationship(rid, "parents")
    why = svc._read_failed(out)
    if why:
        return [], why
    return sorted(str(r.get("name") or r.get("id")) for r in _as_records(out.get("data"))
                  if r.get("kind") == "VirtualMachine"
                  and str(r.get("state") or "").upper() != "NOT_EXISTING"), ""


async def answer(svc, request: str, budget: Optional[int]) -> Optional[Dict[str, Any]]:
    """VM 표 + 사용률 순위 한 줄. 데이터스토어나 값이 하나도 없으면 None -- 원래 경로로."""
    from .tools import wire_len
    objs, why = await scope._existing(svc, "Datastore")
    if not objs:
        return None
    values = await ds_space._latest(svc, objs)
    ranked = []
    for rid, name in objs.items():
        v = values.get(rid, {})
        total, used, free = v.get(ds_space.TOTAL), v.get(ds_space.USED), v.get(ds_space.FREE)
        if used is None and total is not None and free is not None:
            used = max(0.0, total - free)
        if total and used is not None:
            ranked.append((used / total * 100, name, used, total, rid))
    if not ranked:
        return None
    # "여유가 가장 적은" 을 _detect_top_n 은 오름차순으로 읽는다. 여기서는 늘 많이 쓴 쪽부터다.
    ranked.sort(key=lambda t: (-t[0], t[1]))
    got = svc._detect_top_n(request)
    n = min(len(ranked), got[0] if got else 5)
    first_pct, first, _, _, first_id = ranked[0]
    vms, vm_why = await _vms_on(svc, first_id)
    skipped = len(objs) - len(ranked)
    scope_txt = (f"데이터스토어 {len(objs)}개 기준" + (f", 값 없는 {skipped}개 제외" if skipped else "")
                 + (f", 목록 일부만 읽음({why})" if why else ""))
    cap = budget or svc.config.max_response_chars
    vm_rows = [{"번호": i + 1, "VM": nm} for i, nm in enumerate(vms)]
    over = sum(1 for t in ranked if t[0] >= HIGH_LINE)
    # 표시값이 1위와 같은 데이터스토어: 하나만 1위로 적으면 나머지가 숨는다(QA L7).
    ties = [t[1] for t in ranked[1:] if ds_space._num(t[0]) == ds_space._num(first_pct)]

    def render(k: int, shown: int, with_note: bool = True) -> Dict[str, Any]:
        # 물은 것은 VM 이다. 순위 표를 앞에 두고 VM 을 그 아래 문장에 넣었더니 "데이터스토어 사용률만 알려주고
        # VM 은 안 알려준다" 로 읽혔다(158 dev-b-agent 10-23 11:16). VM 표가 답이고 순위는 근거 한 줄.
        # "높다" 의 기준을 말한다. 1위를 늘 "사용률이 가장 높은" 으로만 적으면 모두 15% 여도 꽉 찬 곳이 있는
        # 것처럼 읽힌다(사용자 결정 2026-10-23). 기준은 vSphere 기본 경고선 80%(vCenter 의 "여유 20% 미만").
        pct_txt = f"{first} ({ds_space._num(first_pct)}%)"
        line = HIGH_LINE
        if over == 0:
            lead = f"사용률 {line}% 이상(vSphere 기본 경고선)인 데이터스토어는 없습니다. 가장 높은 곳은 {pct_txt} 입니다."
        elif over == 1:
            lead = f"사용률이 높은({line}% 이상, vSphere 기본 경고선) 데이터스토어는 {pct_txt} 하나입니다."
        else:
            lead = (f"사용률 {line}% 이상(vSphere 기본 경고선)인 데이터스토어는 {over}개이고, "
                    f"가장 높은 곳은 {pct_txt} 입니다.")
        # 값이 없거나 목록을 다 못 읽었으면 "없습니다·하나입니다" 가 그 밖의 것까지 말하지 않게 첫 줄에 적는다(QA M5).
        if skipped or why:
            lead += f" ({scope_txt}.)"
        if ties:
            lead += f" 같은 사용률: {', '.join(ties)}."
        if vm_why:
            body = (f"{lead} 이 데이터스토어의 VM 목록(관계 조회)을 읽지 못했습니다({vm_why}). "
                    "VM 이 없다는 뜻이 아닙니다.")
        else:
            head = (f"{lead} {first} 에 있는 VM 은 {len(vms)}대입니다(관계 조회 기준)."
                    + (" VM 은 1위 데이터스토어 것만 보입니다." if over >= 2 or _SEVERAL.search(request or "") else "")
                    + (" " + paging.rest_note(shown, len(vms), "대") if shown < len(vms) else ""))
            body = svc._reply_with_table(head, vm_rows[:shown])
        rank = (f"사용률(used %) 현재(current) 상위 {k}개({scope_txt}, 사용률 = 사용 / 총용량): "
                + ", ".join(f"{i + 1}. {nm} {ds_space._num(pct)}%" for i, (pct, nm, _, _, _) in enumerate(ranked[:k]))
                + ".")
        return {"status": "ok", "ok": True,
                "reply": body + (("\n\n" + rank + "\n\n" + ds_space.NOTE) if with_note else ""),
                "note": (ds_space.NOTE + " " if with_note else "") + "VM 은 1위 데이터스토어의 관계(parents)에서 읽음.",
                "used": {"attributes": [ds_space.TOTAL, ds_space.USED, ds_space.FREE],
                         "relationship": "parents"}}

    # 상한에 맞춘다: VM 행을 5개까지 먼저 줄이고, 그다음 순위 줄의 항목, 마지막에 남은 VM 행, 그래도 넘으면 순위 줄과
    # 수집 주기 줄을 뺀다(첫 줄에 1위와 사용률이 이미 있다).
    k, shown = n, len(vms)
    result = render(k, shown)
    while wire_len(result) > cap and (shown > 0 or k > 1):
        if shown > 5:
            shown = max(5, shown - max(1, shown // 4))
        elif k > 1:
            k -= 1
        else:
            shown -= 1
        result = render(k, shown)
    if wire_len(result) > cap:
        result = render(k, shown, with_note=False)
    paging.remember(f"{first} 의 VM", vm_rows, shown, svc.config.paging)
    return result
