"""용량 질문: 데이터스토어가 언제 꽉 차나, 이 클러스터에 VM 을 몇 대 더 올릴 수 있나,
클러스터 자원이 언제 부족해지나(남은 기간), 클러스터에 얼마나 남았나(남은 용량).

2026-10-19 개발자 A(BVX-Agent): "esx08-datastore-bay9 데이터스토어 여유 공간이 언제쯤 소진될 것으로
예측돼?" 가 여유 공간(GB) 24시간 요약으로 나갔고, "이 클러스터에 지금 사양으로 VM 을 몇 대 더 올릴 수
있어?" 는 CPU 사용률 한 줄과 "구체적 수치는 제공되지 않는다" 로 끝났다. Operations 용량 분석
(OnlineCapacityAnalytics)이 남은 기간·남은 용량을 이미 계산해 둔다(화면의 Capacity 탭) -- 그 값을 읽는다.

tools.py 의 query() 와 _shared_routes 가 _capacity_routes 로 부른다(vks.py 와 같은 꼴: 함수가 svc 를 받는다).
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Any, Dict, List, Optional

from . import suggest

KST = _dt.timezone(_dt.timedelta(hours=9))

# ---- 데이터스토어 소진 예측 -----------------------------------------------------------------------
_DS_WORDS = re.compile(r"데이터\s*스토어|datastore|\bds\b|볼륨|vsan\s*datastore")
# "데이터스토어 용량 예측" is the same forecast (200-question run, 2026-10-29).
_RUNOUT = re.compile(r"소진|고갈|꽉\s*차|가득\s*차|다\s*차|언제\s*(?:쯤)?\s*(?:부족|찰|차)|남은\s*기간|"
                     r"몇\s*(?:일|주|달|개월)\s*(?:더\s*)?남|run\s*out|time\s*remaining|버틸|버텨|용량\s*예측|forecast")
# 후보 키는 앞에서부터. 9.1 랩의 데이터스토어에서 "소진까지"(…|diskspace|total|timeRemaining)는
# ops_get_metric 의 지표 표에 이미 있던 키다.
DS_DAYS = ("OnlineCapacityAnalytics|diskspace|total|timeRemaining", "OnlineCapacityAnalytics|timeRemaining")
DS_LEFT = ("OnlineCapacityAnalytics|diskspace|total|capacityRemaining",)
DS_PCT = ("OnlineCapacityAnalytics|capacityRemainingPercentage",)


def asks_datastore_runout(svc, request: str) -> bool:
    low = request.lower()
    return bool(_RUNOUT.search(low)) and (bool(_DS_WORDS.search(low))
                                          or svc._detect_resource_kind(request) == "Datastore")


async def _first_key(svc, rids, keys, current: bool = False):
    """후보 키를 앞에서부터 물어 값이 온 첫 키와 그 값(대상별 최근값). 없으면 (None, {}).

    키 이름이 버전·랩마다 달라(demand 키와 옛 키) 하나만 물으면 "값 없음" 이 된다 -- 최근값은
    _latest_values 가 읽고, 여기는 어느 키에서 값이 왔는지만 고른다."""
    for key in keys:
        got = await svc._latest_values(rids, key, current=current)
        if got:
            return key, got
    return None, {}


# Operations 는 먼 예측을 큰 값으로 준다. 365일을 넘으면 날짜처럼 읽히지 않게 "1년 이상"(QA, 화면과 같은 말).
LONG = 365


def days_text(d, months: bool = False) -> str:
    if d is None:
        return "-"
    if d >= LONG:
        return "1년 이상(1 year+)"
    return f"{d:g}일" + (f" (약 {d / 30:.1f}개월)" if months else "")


def _fit_rows(svc, head, info, rows, cap, order, used):
    """상한(wire_len) 안에 들도록 뒤 행부터 뺀다. 뺀 것은 표시 k/n 으로 적는다(QA 7c5bad6 H3: 1,500 초과)."""
    from .tools import wire_len
    k = len(rows)
    while True:
        more = [("표시(shown)", f"{k}/{len(rows)} ({order})")] if k < len(rows) else []
        out = {"status": "ok", "ok": True, "reply": svc._reply_with_info(head, info + more, rows[:k]), "used": used}
        if wire_len(out) <= cap - 200 or k <= 1:
            return out
        k -= 1


def _when(days: float) -> str:
    return (_dt.datetime.now(KST).date() + _dt.timedelta(days=int(days))).isoformat()


async def datastore_runout(svc, request: str, name: str, budget) -> Optional[Dict[str, Any]]:
    """데이터스토어마다 남은 기간(일)·예상 날짜·남은 용량·남은 비율. 이름이 있으면 그것만."""
    out = await svc.invoke_api("getResources", query={"resourceKind": "Datastore"}, limit=500, budget=500000)
    from .tools import _as_records                      # 순환 import 를 피하려고 함수 안에서
    stores = {(r.get("id") or r.get("identifier")): r.get("name")
              for r in _as_records(out.get("data")) if r.get("id") or r.get("identifier")}
    if not stores:
        return {"error": "not_found", "detail": "Datastore 0개."}
    # 이름: name, 그다음 문장의 낱말 중 데이터스토어 이름과 똑같은 것, 그다음 "datastore" 가 든 낱말 또는
    # "데이터스토어" 앞 낱말. "esx08-datastore-bay9 언제 꽉 차?" 가 "esx08-" 로 잘려 bay3 로 답했다(QA H2).
    lower = {str(v).lower(): k for k, v in stores.items()}
    words = [w.strip("'\"()[],.?!") for w in re.split(r"\s+", request)]
    asked = name or next((w for w in words if w.lower() in lower), "")
    if not asked:
        m = (re.search(r"([\w.\-]*datastore[\w.\-]*)", request, re.I)
             or re.search(r"([A-Za-z0-9][\w.\-]*)\s*(?:의\s*)?데이터\s*스토어", request))
        asked = m.group(1) if m and m.group(1).lower() not in ("datastore", "datastores") else ""
    picked = stores
    partial = 0
    if asked:
        hit = {k: v for k, v in stores.items() if str(v).lower() == asked.lower()}
        if not hit:
            hit = {k: v for k, v in stores.items() if asked.lower() in str(v).lower()}
            partial = len(hit) if len(hit) > 1 else 0
        if not hit:
            return {"error": "not_found",
                    "detail": f"'{asked}' 이름의 데이터스토어 0개(0 match).",
                    "next_step": "데이터스토어 목록에서 정확한 이름으로 물어봐 달라고 안내."}
        picked = hit
    dkey, days = await _first_key(svc, picked, DS_DAYS)
    lkey, left = await _first_key(svc, picked, DS_LEFT)
    pkey, pct = await _first_key(svc, picked, DS_PCT)
    months = bool(re.search(r"개월|달", request))
    rows = []
    for rid in sorted(picked, key=lambda r: (days.get(r, 1e9), str(picked[r]))):
        d = days.get(rid)
        rows.append({"데이터스토어(Datastore)": picked[rid],
                     "남은 기간(time remaining)": days_text(d, months),
                     "예상 날짜(est. date)": _when(d) if d is not None and d < LONG else "-",
                     "남은 용량(capacity remaining)": f"{left[rid]:,.1f} GB" if rid in left else "-",
                     "남은 비율(remaining %)": f"{pct[rid]:.1f}%" if rid in pct else "-"})
    have = [r for r in rows if r["남은 기간(time remaining)"] != "-"]
    if have:
        top = have[0]
        when = f"(~{top['예상 날짜(est. date)']})" if top["예상 날짜(est. date)"] != "-" else ""
        head = (f"{top['데이터스토어(Datastore)']} 는 {top['남은 기간(time remaining)']} 후{when} "
                f"소진 예상입니다(Operations 용량 예측).")
        if top["남은 기간(time remaining)"].startswith("1년 이상"):
            head = f"{top['데이터스토어(Datastore)']} 는 1년 이상 남았습니다(Operations 용량 예측, 1 year or more)."
    else:
        head = "Operations 용량 예측의 남은 기간 값 0개입니다(no forecast collected)."
    if partial:
        head += f" '{asked}' 가 이름에 든 데이터스토어 {partial}개."
    info = [("기준(Basis)", "Operations 용량 분석(Capacity forecast) 최근값 -- 화면 Capacity 탭의 Time Remaining 과 같은 값")]
    missing = [label for label, key in (("남은 기간", dkey), ("남은 용량", lkey), ("남은 비율", pkey)) if key is None]
    if missing:
        info.append(("값 없음(no value for)", ", ".join(missing)))
    cap = budget or svc.config.max_response_chars
    return _fit_rows(svc, head, info, rows, cap, "남은 기간 짧은 순",
                     {"statKeys": [k for k in (dkey, lkey, pkey) if k], "basis": "OnlineCapacityAnalytics"})


# ---- 클러스터에 VM 몇 대 더 ------------------------------------------------------------------------
_FIT = re.compile(r"몇\s*(?:대|개)\s*(?:더|추가)|더\s*(?:올릴|만들|넣을|배치할|띄울)|추가로\s*몇|"
                  r"수용\s*(?:가능|할\s*수)|how\s+many\s+more\s+vms?|vms?\s+can\s+(?:i|we)\s+(?:add|fit)")
# VM 크기: 클러스터 남은 용량이 demand 기준이라 VM 도 demand 로 잰다. 없으면 사용량(usage)으로.
VM_CPU = ("cpu|demandmhz", "cpu|usagemhz_average")                    # MHz
VM_MEM = ("mem|host_demand", "mem|guest_demand", "mem|consumed_average")   # KB


def asks_vm_fit(request: str) -> bool:
    """VM 을 말해야 한다. "Critical 알림 몇 개 더 있어?", "GPU 몇 개 더 할당" 이 여기로 왔다(QA 7c5bad6 H1)."""
    low = request.lower()
    return (bool(_FIT.search(low)) and bool(re.search(r"(?<![a-z])vms?(?![a-z])|가상\s*머신|가상머신|워크로드|workload", low))
            and not re.search(r"알림|알람|경보|alert|alarm|gpu|vgpu", low))


async def vm_fit(svc, request: str, name: str, budget) -> Optional[Dict[str, Any]]:
    """클러스터마다 (남은 CPU ÷ VM 평균 CPU, 남은 메모리 ÷ VM 평균 메모리) 중 작은 쪽. 어림이라고 적는다."""
    found = await svc._pick_clusters(request, name)
    if found is None:
        return {"error": "not_found", "detail": "ClusterComputeResource 0개."}
    clusters, picked, asked, miss = found
    if miss:
        return no_such_cluster(asked, clusters)
    cpu_label, cpu_keys = HEADROOM_KEYS[0][0], HEADROOM_KEYS[0][1]
    mem_label, mem_keys = HEADROOM_KEYS[1][0], HEADROOM_KEYS[1][1]
    ckey, cpu_left = await _first_key(svc, picked, cpu_keys)
    mkey, mem_left = await _first_key(svc, picked, mem_keys)
    rows, notes = [], []
    for rid in sorted(picked, key=lambda r: str(picked[r])):
        vms = await _vms_of(svc, rid)
        # VM 크기는 지금 값만(currentOnly). 없으면 오래전 꺼진 VM 의 마지막 demand 가 와서 평균이 작아졌다 --
        # 159 4ce259c 에서 CPU 35대, crosscheck(currentOnly) 33대(2026-10-19).
        vcpu_key, vcpu = await _first_key(svc, vms, VM_CPU, current=True) if vms else (None, {})
        vmem_key, vmem = await _first_key(svc, vms, VM_MEM, current=True) if vms else (None, {})
        # 0 은 꺼진 VM 이다 -- 평균에 넣으면 VM 이 작게 잡혀 대수가 부풀었다(QA M1).
        cs = [x for x in vcpu.values() if x > 0]
        ms = [x for x in vmem.values() if x > 0]
        avg_c = sum(cs) / len(cs) if cs else None
        avg_m = sum(ms) / len(ms) if ms else None
        fit_c = max(0, int(cpu_left[rid] // avg_c)) if rid in cpu_left and avg_c else None
        fit_m = max(0, int(mem_left[rid] // avg_m)) if rid in mem_left and avg_m else None
        both = [x for x in (fit_c, fit_m) if x is not None]
        rows.append({"클러스터(Cluster)": picked[rid],
                     "더 올릴 수 있는 VM(estimate)": f"약 {min(both)}대" if both else "-",
                     "CPU 기준(by CPU)": f"{fit_c}대" if fit_c is not None else "-",
                     "메모리 기준(by memory)": f"{fit_m}대" if fit_m is not None else "-",
                     "VM 평균 CPU(avg)": f"{avg_c / 1000:.2f} GHz" if avg_c else "-",
                     "VM 평균 메모리(avg)": f"{avg_m / 1024 / 1024:.1f} GB" if avg_m else "-",
                     "VM 수(VMs, 켜진 것 기준)": f"{len(vms)} ({max(len(cs), len(ms))})"})
        if vms:
            notes.append(f"{picked[rid]}: VM {len(vms)}대의 {vcpu_key or '-'}·{vmem_key or '-'} 최근값 평균")
    first = [r for r in rows if r["더 올릴 수 있는 VM(estimate)"] != "-"]
    head = ("; ".join(f"{r['클러스터(Cluster)']} 에 지금 VM 평균 실사용량(demand) 기준으로 {r['더 올릴 수 있는 VM(estimate)']} 더 "
                      f"올릴 수 있는 것으로 어림됩니다(CPU {r['CPU 기준(by CPU)']}, 메모리 {r['메모리 기준(by memory)']} 중 작은 쪽"
                      + (", 이미 부족" if r["더 올릴 수 있는 VM(estimate)"] == "약 0대" else "") + ")"
                      for r in first) + ".") if first else "어림에 쓸 남은 용량 또는 VM 크기 값 0개입니다."
    info = [("계산(Method)", f"남은 용량(Operations 용량 분석 demand, {cpu_label}·{mem_label}) ÷ 켜진 VM 의 평균 실사용량 -- "
                           "VM 구성 사양(할당 vCPU·메모리) 기준과는 다름, HA 예약·정책 버퍼는 Operations 값에 반영, 어림(estimate)")]
    if notes:
        info.append(("VM 크기(VM size)", "; ".join(notes)))
    missing = [label for label, key in ((cpu_label, ckey), (mem_label, mkey)) if key is None]
    if missing:
        info.append(("값 없음(no value for)", ", ".join(missing) + " 남은 용량"))
    return _fit_rows(svc, head, info, rows, budget or svc.config.max_response_chars, "클러스터 이름 순",
                     {"statKeys": [k for k in (ckey, mkey) if k], "basis": "OnlineCapacityAnalytics"})


async def _vms_of(svc, cluster_id) -> List[str]:
    """클러스터 -> 호스트 -> VM. Operations 관계에서 VM 은 호스트의 자식이다."""
    from .tools import _as_records
    hosts = await svc._children(cluster_id, ("HostSystem",))
    vms: List[str] = []
    for hid in hosts:
        # 없어진 VM(NOT_EXISTING)은 뺀다. 지운 VM 12개의 마지막 값이 평균에 들어가 159 에서 CPU 36대·메모리 22대로
        # 나갔고, crosscheck 가 지금 있는 VM 으로 센 33대·20대와 어긋났다(2026-10-19).
        out = await svc.invoke_api("getRelationship", path_params={"id": hid, "relationshipType": "children"},
                                   budget=500000)
        vms += [r.get("id") or r.get("identifier") for r in _as_records(out.get("data"))
                if r.get("kind") == "VirtualMachine" and (r.get("id") or r.get("identifier"))
                and str(r.get("state") or "").upper() != "NOT_EXISTING"]
    return sorted(set(vms))


# ---- 클러스터 남은 기간·남은 용량 ------------------------------------------------------------------
# tools.py 의 ToolService 에서 옮겼다(2026-10-19 리팩토링). ToolService 의 같은 이름(_RUNWAY_KEYS,
# _asks_for_runway, _runway_query …)은 이 함수들을 부르는 얇은 위임으로 남는다 -- 테스트와 다른 경로가
# 그 이름을 부르고, 추천 붙이기(@_offers("runway"))가 그 메서드에 걸려 있기 때문이다.
# 여기서는 서로를 svc 를 거쳐 부른다(svc._pick_clusters, svc._latest_values, svc._runway_query …):
# 테스트가 인스턴스에 대역을 넣으면 그대로 먹고, routes() 가 부르는 남은 기간·남은 용량은 추천이 붙은 쪽이다.

# "현재 증가 추세라면 Prod 클러스터 메모리는 언제 부족해져?" (2026-10-12 질문 20) --
# "증가" 낱말로 7일 변화량 순위가 나갔고, ops_get_metric 은 "Prod" 를 이름에 Prod 가 든
# 라이선스 객체로 잡아 빈 값을 정상처럼 냈다. Operations 용량 분석(OnlineCapacityAnalytics)
# 이 추세로 남은 기간을 이미 계산해 둔다(ks-mgmt-cl01 메모리 13일, CPU 33일, 디스크 221일).
RUNWAY_WORDS = ("언제 부족", "부족해", "부족해질", "언제 꽉", "꽉 차", "소진", "고갈",
                "모자라", "남은 기간", "며칠 남", "몇 일 남", "몇일 남", "time remaining",
                "run out", "runway", "언제 다 차", "여유가 언제",
                # "지난 3개월 추세로 보면 CPU 용량은 몇 개월 남았어?" 가 답 없이 끝났다(2026-10-19 A 10번).
                "몇 개월 남", "몇개월 남", "몇 달 남", "몇달 남", "몇 주 남", "얼마나 버틸", "언제까지 버틸",
                "소진될", "고갈될",
                # "남은 메모리 용량으로 며칠 버텨?" (200-question run, 2026-10-29)
                "며칠 버텨", "며칠 버티", "몇 일 버텨", "얼마나 버텨", "언제까지 버텨",
                # "ks-mgmt-cl01 얼마나 더 버틸 수 있어?" -- the gateway hands the sentence over by these words
                # (backends.ops_capacity_words) and "더" sat between (A's L1 on #152, 2026-10-31).
                "더 버틸", "더 버텨", "버틸 수 있", "버틸수 있")
# 표시 이름은 한국어 + 괄호 영어(2026-10-12 사용자 선택). gemma 가 한국어를 틀려도
# 괄호 안 영어와 숫자로 뜻이 남는다.
RUNWAY_KEYS = (("메모리(Memory)", "OnlineCapacityAnalytics|mem|demand|timeRemaining",
                ("메모리", "memory", "mem", "램", "ram")),
               ("CPU", "OnlineCapacityAnalytics|cpu|demand|timeRemaining", ("cpu", "씨피유")),
               ("디스크(Disk)", "OnlineCapacityAnalytics|diskspace|demand|timeRemaining",
                ("디스크", "disk", "스토리지", "storage", "저장")))


def asks_for_runway(svc, request: str) -> bool:
    """클러스터 용량이 언제 부족해지는지 묻는지. 데이터스토어를 말하면 기존 지표
    경로(diskspace timeRemaining, "소진까지" 등)로 둔다."""
    low = request.lower()
    # "인증서 몇 달 남았어?", "라이선스 몇 달 남았어?" 는 만료 질문이다(QA 7c5bad6 H1).
    if re.search(r"인증서|certificate|cert\b|라이선스|라이센스|license|비밀번호|password|만료|expir|gpu|vsan", low):
        return False
    return (any(w in low for w in RUNWAY_WORDS)
            and svc._detect_resource_kind(request) in (None, "ClusterComputeResource"))


def asks_host_runway(svc, request: str) -> bool:
    """호스트의 자원이 언제 부족해지는지 묻는지(#346). 클러스터·데이터스토어·인증서 질문은 기존 경로가 맡는다.
    Whether the sentence asks when a HOST runs short (#346); cluster, datastore and expiry questions keep their routes."""
    low = request.lower()
    if re.search(r"인증서|certificate|cert\b|라이선스|라이센스|license|비밀번호|password|만료|expir|gpu|vsan", low):
        return False
    # 알림·원인·설정을 묻는 문장은 예측이 아니다 -- "호스트 메모리 부족해지면 알림 와?" 가 알림 목록 대신
    # 용량 예측으로 갔다(#359 QA F7). 게이트웨이 asks_ops_capacity 의 _CAPACITY_NOT·_CAUSE 와 같은 쪽으로 막는다.
    # Alert, cause and setup questions are not forecasts (#359 QA F7) -- the same side the gateway's
    # asks_ops_capacity keeps out with _CAPACITY_NOT and _CAUSE.
    if re.search(r"알림|알람|경보|alert|alarm|원인|이유|왜|설정|방법", low):
        return False
    return (any(w in low for w in RUNWAY_WORDS)
            and svc._detect_resource_kind(request) == "HostSystem")


# "VCF 9.1 호스트"·"ESXi 호스트" 의 제품 낱말은 숫자·구두점이 없어 scope._named 가 애초에 후보로 주지 않는다 -- 여기서 또 거르지 않는다.
# Product words ("VCF", "ESXi") carry no digit or punctuation, so scope._named never offers them; no second filter here.


async def host_runway(svc, request: str, name: str, budget):
    """호스트마다 Operations 가 계산한 자원별 남은 기간(일), 짧은 호스트가 첫 줄.

    "메모리 용량이 가장 먼저 부족해지는 호스트는?" 이 호스트 지표 카탈로그의 `Memory|Total Capacity`(KB 원값 표)로
    갔다(#346, 규칙 1). 호스트의 남은 기간 값을 못 읽으면 그렇다고 말하고, 클러스터 단위 값을 대신 보인다 --
    "없음" 과 "못 읽음" 을 가리지 않는 것을 피하려고 문구는 '읽지 못함(not read)' 이다.
    Memory capacity KB went out for a host runway question (#346, rule 1). Hosts with no readable forecast say so
    ('not read') and the cluster-level forecast is shown instead.
    """
    from . import scope
    from .tools import wire_len                         # 순환 import 를 피하려고 함수 안에서 / avoids a cycle
    # 쪽을 넘겨 호스트를 다 읽는다 -- limit=200 한 번이면 200대가 넘는 랩에서 "호스트 N개 중" 의 N 이 전체가 아니었다
    # (#362 F13). 읽기 실패는 0개가 아니다(#359 QA F10): invoke_api 는 HTTP 오류를 error 키가 아니라 ok=False·status 로
    # 주는데 scope.list_kind 가 그것까지 이유로 돌려준다.
    # Read every page (#362 F13: one limit=200 read made "N hosts" not the whole fleet); a failed read is not zero hosts
    # (#359 QA F10).
    hosts, why = await scope._existing(svc, "HostSystem")
    if why and not hosts:
        return {"error": "read_failed",
                "detail": f"호스트 목록을 읽지 못했습니다(read failed: {why}) -- 0개라는 뜻이 아닙니다."}
    partial = why                                       # 앞 쪽만 읽고 멈췄으면 그렇다고 적는다 / said below when set
    dropped, unknown_note = {}, ""
    out_names = scope.excluded(request)
    # name 이 제외한 호스트를 가리키면 지목이 아니다 -- 모델이 "esx10 제외하고" 의 esx10 을 name 에 넣는다(A 리뷰 #365).
    # A `name` that is the excluded host is no pick: the model puts the X of "X 제외하고" in name (A's review on #365).
    if name and any(name.lower().split(".")[0] == t.lower().split(".")[0] for t in out_names):
        name = ""
    if name:
        short = name.lower().split(".")[0]
        hosts = {rid: nm for rid, nm in hosts.items() if str(nm).lower().split(".")[0] == short}
        if not hosts:
            # 없는 이름을 다른 호스트로 바꿔 답했다 -- "esx99" 에 esx09 의 예측이 나갔다(#359 QA F1, 규칙 1).
            # An unknown name was answered with another host's forecast (#359 QA F1, rule 1): say 0 match.
            return {"error": "not_found",
                    "detail": f"'{name}' 호스트 0개(0 match) -- 이름을 확인해 주세요.",
                    "next_step": "호스트 목록에서 정확한 이름을 고르세요."}
    else:
        # name 인자 없이 문장에만 호스트 이름이 있으면 그 호스트만 -- "esx08 호스트 메모리 언제 부족해져?" 의 첫 줄이
        # 가장 짧은 esx10 이었고 물은 esx08 은 둘째 행이었다(#362 F2). 이름처럼 생긴 낱말(scope.candidates)이
        # 호스트 이름에 맞으면 그것만, "<이름> 호스트" 꼴인데 어떤 호스트에도 안 맞으면 0 match(name 인자와 같은 규칙).
        # With no name argument, a host named in the sentence narrows the answer to that host (#362 F2); a
        # "<name> 호스트" that matches no host is 0 match, as with the name argument.
        # "X 제외하고" 의 X 는 지목이 아니라 제외다 -- candidates 가 그것도 돌려주어 뺀 호스트 하나만 답했다(#364 QA F-1).
        # 뺀 호스트는 순위에서 빼고 첫 줄에 적는다.
        # The X of "X 제외하고" is excluded, not named (#364 QA F-1): it leaves the ranking and the head line says so.
        strong, loose = scope.candidates(request)
        tokens = [t for t in strong + loose if t not in out_names]
        for tok in out_names:
            got = scope._match(hosts, tok)
            if got:
                dropped.update(got)
            else:
                # 없는 이름·클러스터 이름을 뺀 "전체 순위" 는 뺀 것처럼 읽힌다(A 리뷰 #365): 클러스터면 사용률 쪽과 같은 거절, 그 밖은 0 match.
                # An unknown or cluster name silently "excluded" reads as if excluded (A's review): refuse or 0 match.
                clusters, cwhy = await scope._existing(svc, "ClusterComputeResource")
                if scope._match(clusters, tok):
                    return {"error": "no_match",
                            "detail": f"'{tok}' 를 뺀 호스트 순위는 이 서버가 아직 계산하지 못합니다 -- 호스트 이름으로 말해 주세요."}
                if not cwhy:
                    return {"error": "not_found",
                            "detail": f"'{tok}' 호스트 0개(0 match) -- 제외할 호스트를 찾지 못했습니다. 이름을 확인해 주세요."}
        if dropped:
            hosts = {rid: nm for rid, nm in hosts.items() if rid not in dropped}
            if not hosts:
                return {"error": "not_found",
                        "detail": f"{', '.join(sorted(dropped.values()))} 을 빼면 남는 호스트 0개입니다."}
        named, unknown = {}, []
        for tok in tokens:
            hit = scope._match(hosts, tok)
            if hit:
                named.update(hit)
            else:
                unknown.append(tok)
        if named:
            hosts = named
        # 이름처럼 생긴 낱말이 어느 호스트에도 안 맞으면 다른 호스트를 첫 줄로 내지 않는다 -- "esx8 호스트"(오타),
        # "esx99의 호스트" 가 esx10 4일을 답했다(#364 QA F-2). 클러스터 이름이면 그 범위다(아래).
        # A name-like token matching no host must not put another host first (#364 QA F-2): a cluster name is a scope,
        # anything else is 0 match.
        if unknown and not partial:
            clusters, cwhy = await scope._existing(svc, "ClusterComputeResource")
            really = [t for t in unknown if not scope._match(clusters, t)]
            if really and not cwhy:
                if not named:
                    return {"error": "not_found",
                            "detail": f"'{', '.join(really)}' 호스트 0개(0 match) -- 이름을 확인해 주세요.",
                            "next_step": "호스트 목록에서 정확한 이름을 고르세요."}
                unknown_note = f"'{', '.join(really)}' 호스트 0개(0 match)"
    low = request.lower()
    asked_res = [k for k in RUNWAY_KEYS if any(w in low for w in k[2])]
    wanted = asked_res or list(RUNWAY_KEYS)
    values: Dict[str, Dict[str, float]] = {}
    for label, key, _ in wanted:
        if hosts:
            for rid, x in (await svc._latest_values(hosts, key)).items():
                # Operations 는 계산 못 한 예측을 음수(-1)로 준다. 그대로 두면 min() 이 그 호스트를 1위로 올려
                # "-1일 후 (~어제) 부족 예상" 이 첫 줄이 된다(#388). 음수는 값 없음, 0 은 아래에서 "이미 부족".
                # A forecast Operations could not compute comes back negative (-1); left in, min() put that host first
                # as "-1 days (~yesterday)" (#388). Negative = no value; zero is said as "already short" below.
                if x is None or x < 0:
                    continue
                values.setdefault(rid, {})[label] = x
    today = _dt.datetime.now(KST).date()

    # 자원을 말하면 그 자원으로, 말하지 않으면 자원마다 가장 짧은 값으로 줄 세운다 -- "가장 먼저 부족해지는
    # 호스트" 를 메모리로만 세워 CPU 3일 호스트가 표에서 빠졌다(#359 QA F3).
    # Rank by the resource named, else by each host's shortest resource: ranking by memory alone dropped a
    # host whose CPU ran out in 3 days (#359 QA F3).
    def soonest(rid):
        got = values.get(rid, {})
        if asked_res:
            lab = wanted[0][0]
            return (got[lab], lab) if lab in got else None
        pairs = [(got[lab], lab) for lab, _, _ in wanted if lab in got]
        return min(pairs) if pairs else None
    keyed = {rid: soonest(rid) for rid in hosts}
    ranked = sorted((rid for rid, k in keyed.items() if k is not None), key=lambda r: keyed[r][0])
    asked_names = "·".join(k[0] for k in wanted)
    cap = budget or svc.config.max_response_chars
    if not ranked:
        note = (f"호스트별 {asked_names} 남은 기간은 읽지 못했습니다(not read) -- 호스트 {len(hosts)}개에서 "
                f"Operations 용량 예측 값 0개.")
        # 안내를 붙인 뒤 다시 재지 않아 클러스터 6개·상한 1,500 에서 1,625자가 나갔다(#359 QA F6). 클러스터 답은
        # _fit_items 로 서버 상한에 맞춰 오므로(넘긴 예산은 쓰지 않는다) 줄여 받을 수 없다 -- 붙여서 넘으면 안내만
        # 내고, 클러스터 값은 칩으로 넘긴다(한 질문 한 호출, 규칙 2).
        # The note was added after the cluster answer had been fitted (1,625 over 1,500, #359 QA F6). That answer
        # is fitted to the server cap by _fit_items (a passed budget is not used), so it cannot be asked smaller:
        # when the two do not fit together, answer with the note and leave the cluster forecast as a chip.
        cl = await svc._runway_query(request, "", budget)
        if isinstance(cl, dict) and cl.get("ok") and isinstance(cl.get("reply"), str):
            joined = dict(cl, reply=note + " 아래는 클러스터 단위 남은 기간입니다.\n\n" + cl["reply"])
            joined["used"] = dict(cl.get("used") or {}, host_runway="not read -> cluster runway")
            if wire_len(joined) <= cap:
                return joined
        chip = "클러스터별 남은 기간 보여줘"
        return {"status": "ok", "ok": True,
                "reply": note + f" 클러스터 단위 남은 기간은 '{chip}' 로 볼 수 있습니다.",
                "next": [chip],
                "used": {"host_runway": "not read", "basis": "OnlineCapacityAnalytics"}}

    def when(d):
        if d <= 0:
            return "이미 부족(already short)"
        return f"{d:g}일 (~{(today + _dt.timedelta(days=int(d))).isoformat()})" if d < LONG else days_text(d)
    rows = [dict({"호스트(Host)": hosts[rid]},
                 **{f"{label} 남은 기간": (when(values[rid][label]) if label in values[rid] else "-")
                    for label, _, _ in wanted}) for rid in ranked]
    top = ranked[0]
    days, label = keyed[top]
    # 1년 이상은 날짜가 아니라 "1년 이상" -- 표는 그렇게 쓰는데 첫 줄은 366일 후(~날짜)였다(#359 QA F9).
    # A year or more reads "1 year+" in the head too, as the table already does (#359 QA F9).
    # 대상이 하나면 "1개 중 가장 짧습니다" 는 뜻 없는 절이다(#364 QA F-3). / One host: no "shortest of 1" clause.
    among = f", 호스트 {len(ranked)}개 중 가장 짧습니다." if len(ranked) > 1 else "."
    among_long = f" -- 호스트 {len(ranked)}개 모두 1년 이상입니다." if len(ranked) > 1 else "."
    if days <= 0:
        # 0일은 "0일 후 (~오늘) 부족 예상" 이 아니라 이미 넘은 것이다(#388). / Zero days is already short, not "in 0 days" (#388).
        head = f"{hosts[top]} {label}는 이미 부족합니다(already short, 남은 기간 0일){among}"
    else:
        head = (f"{hosts[top]} {label}는 {days:g}일 후 (~{(today + _dt.timedelta(days=int(days))).isoformat()}) "
                f"부족 예상{among}"
                if days < LONG else f"{hosts[top]} {label}는 {days_text(days)}{among_long}")
    unread = len(hosts) - len(ranked)
    info = [("기준(Basis)", "Operations 용량 예측(Capacity forecast, demand 추세)")]
    if dropped:
        info.append(("값 없음(no value for)", f"제외(excluded): {', '.join(sorted(dropped.values()))}"))
    if unknown_note:
        info.append(("값 없음(no value for)", unknown_note))
    if partial:
        info.append(("일부만 읽음(partial)", f"호스트 목록을 끝까지 읽지 못했습니다({partial}) -- 순위는 읽은 {len(hosts)}개 기준"))
    if unread > 0:
        # "값 없음(" 은 _INFO_KEEP 에 있어 첫 줄 끝에 남는다 -- "읽지 못함(" 은 빠져 버려졌다(#359 QA F3).
        # "값 없음(" is kept on the head line by _INFO_KEEP; "읽지 못함(" was dropped (#359 QA F3).
        info.append(("값 없음(no value for)", f"{unread}개 호스트의 {asked_names} 예측 값 0개 -- 순위에서 빠짐"))

    def build(kept, dropped):
        more = [("표시(shown)", f"{len(kept)}/{len(rows)}")] if dropped else []
        return {"status": "ok", "ok": True, "reply": svc._reply_with_info(head, info + more, kept),
                "used": {"statKeys": [k for _, k, _ in wanted], "basis": "OnlineCapacityAnalytics"}}
    return svc._fit_items(rows, build)


# "VCF 클러스터 남은 용량" 의 VCF 처럼 클러스터 앞에 와도 이름이 아닌 낱말.
# Words that come before 클러스터 without naming one ("VCF 클러스터 남은 용량").
# 기능·제품 낱말("HA 클러스터", "VKS 클러스터")도 이름이 아니다 -- 0 match 로 답했다(A 리뷰 #368). Prod 같은 평범한 낱말은
# 모양으로 가를 수 없어 목록으로 둔다. / Feature or product words before 클러스터 are not names either (A's review on #368).
_ALL_CLUSTERS = frozenset(("vcf", "vsphere", "vcenter", "esxi", "esx", "all", "each", "every", "the", "my", "our",
                           "ha", "drs", "vsan", "vks", "nsx", "tanzu", "k8s", "kubernetes", "vm", "vms", "host", "hosts"))


def no_such_cluster(asked: str, clusters: Dict[str, Any]) -> Dict[str, Any]:
    """물은 클러스터가 없을 때의 답 -- 다른 클러스터의 값을 첫 줄에 두지 않는다(#353).

    "Prod 클러스터 메모리는 언제 부족해져?" 가 "ks-mgmt-cl01 메모리는 9일 후 부족 예상" 으로 시작했다(158, 11-06).
    안내를 표 밑에 두어도 4K 모델은 첫 줄만 옮긴다(2026-10-12 엔 첫 줄에 두었더니 "가장 유사한 ks-mgmt-cl01" 로
    지어 썼다) -- 값 없이 0 match 와 있는 이름만 준다. "Prod 메모리 사용률 추이" 의 not_found 와 같은 꼴이다.
    The answer when the asked cluster does not exist: no other cluster's figures on the head line (#353, 158) --
    only 0 match and the clusters that exist, as the metric path's not_found does."""
    names = sorted(map(str, clusters.values()))
    shown = ", ".join(names[:10]) + (f" 외 {len(names) - 10}개" if len(names) > 10 else "")
    return {"error": "not_found",
            "detail": f"'{asked}' 이름의 클러스터 0개(0 match) -- 있는 클러스터: {shown}.",
            "next_step": "있는 클러스터 이름으로 다시 묻거나, 이름 없이 '클러스터별 …' 로 물어봐 주세요. "
                         "호스트·데이터스토어 이름이면 종류를 함께 말해 주세요(예: 'esx08 호스트 …')."}


async def pick_clusters(svc, request: str, name: str):
    """(전체 클러스터, 고른 클러스터, 물은 이름, 못 찾은 안내) -- 클러스터가 없으면 None.

    질문이나 name 이 특정 클러스터를 가리키면 그것만. 없는 이름이면 miss 에 적고, 부르는 쪽은 그 클러스터 대신
    전체를 답하지 않고 0 match 로 답한다(no_such_cluster, #353).
    The named cluster only; for a name that matches none, miss says so and the callers answer 0 match (#353)."""
    from .tools import _as_records                      # 순환 import 를 피하려고 함수 안에서
    from . import scope
    out = await svc.invoke_api("getResources", query={"resourceKind": "ClusterComputeResource"},
                               limit=200, budget=200000)
    clusters = {(r.get("id") or r.get("identifier")): r.get("name")
                for r in _as_records(out.get("data")) if r.get("id") or r.get("identifier")}
    if not clusters:
        return None
    asked = name or ""
    if not asked:
        # 이름 안에는 한글이 없다(scope._C 와 같은 까닭) -- \w 는 "VCF의" 처럼 조사까지 이름으로 먹는다. 제품·범위
        # 낱말("VCF 클러스터", "vSphere 클러스터")은 클러스터 이름이 아니라 "클러스터 전체" 다.
        # Names hold no Hangul (as scope._C): \w ate the particle in "VCF의". A product or scope word before
        # 클러스터 ("VCF 클러스터") means the clusters in general, not a cluster named so.
        m = re.search(r"(?<![A-Za-z0-9_.\-])([A-Za-z0-9][A-Za-z0-9_.\-]*)\s*클러스터", request)
        asked = m.group(1) if m and m.group(1).lower() not in _ALL_CLUSTERS else ""
    picked, miss = clusters, ""
    if not asked and not name:
        # 종류 낱말 없이 이름만 말한 문장 -- "ks-prod-cl77 남은 용량" 이 ks-mgmt-cl01 값으로 답했다(11-09 점검). "ks-prod-cl77 클러스터 ..."
        # 와 같은 말인데 0 match 가 아니었다. 클러스터에 맞는 이름만 그 클러스터로, 어느 클러스터에도 안 맞는 이름은 0 match.
        # A name with no kind word: "ks-prod-cl77 남은 용량" answered ks-mgmt-cl01's figures (11-09 check) where the same
        # sentence with 클러스터 was 0 match. A name matching a cluster picks it; one matching none is 0 match.
        gone = set(scope.excluded(request))
        toks = [t for t in sum(scope.candidates(request), []) if t not in gone]
        hits: Dict[str, str] = {}
        for tok in toks:
            got = scope._match(clusters, tok)
            if got:
                hits.update(got)
            elif not asked:
                asked = tok
        if hits and not asked:
            picked = hits
    if asked:
        hit = {rid: nm for rid, nm in clusters.items() if asked.lower() in str(nm).lower()}
        if hit:
            picked = hit
        else:
            miss = (f"'{asked}' 이름의 클러스터 0개(0 match). "
                    f"전체 클러스터({', '.join(sorted(map(str, clusters.values())))}) 기준. ")
    return clusters, picked, asked, miss


async def latest_values(svc, rids, key: str, budget: int = 200000, current: bool = False) -> Dict[str, float]:
    """대상마다 key 의 최근값 하나(대상의 마지막 숫자). 한 번에 키 하나만 묻는다 -- 응답의 statKey.key 가
    가려질 때가 있어 여러 키를 한 번에 물으면 어느 값이 어느 키인지 못 가른다.

    최근값 읽기는 이것 하나다(우선순위·남은 기간이 같은 루프를 따로 갖고 있었다). budget 은 부르는 곳이
    정한다 -- 우선순위는 클러스터·데이터스토어 전체(최대 500개)를 한 번에 물어 500000 을 쓴다."""
    res = await svc.invoke_api("post_suite_api_api_resources_stats_latest_query",
                               body=dict({"resourceId": list(rids), "statKey": [key]},
                                         **({"currentOnly": True} if current else {})), budget=budget)
    data, got = res.get("data"), {}
    for v in (data.get("values") or []) if isinstance(data, dict) else []:
        for st in ((v.get("stat-list") or {}).get("stat") or []):
            xs = [x for x in (st.get("data") or []) if isinstance(x, (int, float))]
            if xs:
                got[v.get("resourceId")] = xs[-1]
    return got


# "ks-mgmt-cl01 클러스터의 남은 용량(CPU·메모리·스토리지)은?" (2026-10-19 BVX-Agent): "남은 용량" 이
# 디스크 키 하나로 풀려 스토리지만 나왔고, 모델이 CPU·메모리 키(OnlineCapacityAnalytics|cpu|
# capacityRemaining)로 따로 물어 "데이터 없음" 이 됐다. 남은 기간(RUNWAY_KEYS)은 랩에서 demand
# 키로 값이 왔다 -- 남은 용량도 demand 키를 먼저, 옛 키를 다음으로 본다. 한 번의 호출로 세 자원을 함께.
HEADROOM_WORDS = ("남은 용량", "여유 용량", "잔여 용량", "남은 자원", "여유 자원", "잔여 자원",
                  "capacity remaining", "remaining capacity", "headroom")
# (표시 이름, 남은 용량 후보 키, Operations 단위 -> 표시 단위 나눔수, 표시 단위, 남은 기간 키, 낱말)
HEADROOM_KEYS = (
    ("CPU", ("OnlineCapacityAnalytics|cpu|demand|capacityRemaining",
             "OnlineCapacityAnalytics|cpu|capacityRemaining"), 1000, "GHz",
     "OnlineCapacityAnalytics|cpu|demand|timeRemaining", ("cpu", "씨피유")),
    ("메모리(Memory)", ("OnlineCapacityAnalytics|mem|demand|capacityRemaining",
                       "OnlineCapacityAnalytics|mem|capacityRemaining"), 1024 * 1024, "GB",
     "OnlineCapacityAnalytics|mem|demand|timeRemaining", ("메모리", "memory", "mem", "램", "ram")),
    # 랩(9.1.1, ops-probe 2026-10-19)의 클러스터에는 diskspace|demand 만 있고 total 은 없다 -- 남은 기간(demand)과 짝을 맞춘다.
    ("스토리지(Storage)", ("OnlineCapacityAnalytics|diskspace|demand|capacityRemaining",
                          "OnlineCapacityAnalytics|diskspace|total|capacityRemaining"), 1, "GB",
     "OnlineCapacityAnalytics|diskspace|demand|timeRemaining",
     ("디스크", "disk", "스토리지", "storage", "저장")))


def asks_for_headroom(svc, request: str) -> bool:
    """클러스터의 남은(여유) 용량을 묻는지. 데이터스토어·VM·호스트를 말하면 기존 지표 경로로."""
    low = request.lower()
    # "클러스터의 남은 용량(CPU·메모리·스토리지)" 의 "스토리지" 가 종류를 Datastore 로 만들었다 --
    # 클러스터를 말했으면 클러스터 질문이다.
    # GPU·vSAN 의 남은 용량은 그 경로가, 호스트 이름이 있으면 그 호스트의 지표가 답한다(QA 7c5bad6 H1).
    if re.search(r"gpu|vgpu|vsan|(?<![a-z0-9])esx\w*\d", low):
        return False
    return (any(w in low for w in HEADROOM_WORDS)
            and ("클러스터" in low or "cluster" in low
                 or svc._detect_resource_kind(request) in (None, "ClusterComputeResource")))


async def headroom(svc, request: str, name: str, budget):
    """클러스터마다 CPU·메모리·스토리지의 남은 용량과 남은 기간(Operations 용량 분석)."""
    found = await svc._pick_clusters(request, name)
    if found is None:
        return {"error": "not_found", "detail": "ClusterComputeResource 0개."}
    clusters, picked, asked, miss = found
    # ops_get_metric(name="vsanDatastore", metric="남은 용량"): 이름이 클러스터가 아니면 지표 경로로.
    if name and miss:
        return None
    if miss:
        return no_such_cluster(asked, clusters)
    low = request.lower()
    asked_res = [k for k in HEADROOM_KEYS if any(w in low for w in k[5])]
    wanted = asked_res + [k for k in HEADROOM_KEYS if k not in asked_res]
    left, days, used_keys, missing = {}, {}, [], []
    for label, keys, div, unit, tkey, _ in wanted:
        key, got = await _first_key(svc, picked, keys)
        if key:
            used_keys.append(key)
        else:
            missing.append(f"{label}: {', '.join(keys)}")
        for rid, x in got.items():
            left.setdefault(rid, {})[label] = f"{x / div:,.1f} {unit}"
        for rid, d in (await svc._latest_values(picked, tkey)).items():
            days.setdefault(rid, {})[label] = d
    pct = await svc._latest_values(picked, "OnlineCapacityAnalytics|capacityRemainingPercentage")
    rows = []
    for rid in sorted(picked, key=lambda r: str(picked[r])):
        row = {"클러스터(Cluster)": picked[rid]}
        for label, *_ in wanted:
            row[f"{label} 남은 용량"] = left.get(rid, {}).get(label, "-")
            d = days.get(rid, {}).get(label)
            row[f"{label} 남은 기간"] = f"{d:g}일" if d is not None else "-"
        if rid in pct:
            row["전체 남은 비율(capacity remaining %)"] = f"{pct[rid]:.1f}%"
        rows.append(row)
    first = []
    for rid in picked:
        parts = [f"{label} {left[rid][label]}" for label, *_ in wanted if label in left.get(rid, {})]
        if parts:
            first.append(f"{picked[rid]} 남은 용량: " + ", ".join(parts))
    head = ("; ".join(first) + ".") if first else "남은 용량 값 0개입니다."
    info = [("기준(Basis)", "Operations 용량 분석(Capacity analytics, demand 기준 최근값)")]
    # 값이 없는 자원은 물어본 키까지 적는다 -- "데이터 없음" 만으로는 수집이 없는지 키가 틀렸는지 모른다.
    if missing:
        info.append(("값 없음(no value for)", "; ".join(missing)))

    def build(kept, dropped):
        more = [("표시(shown)", f"{len(kept)}/{len(rows)}")] if dropped else []
        return {"status": "ok", "ok": True, "reply": svc._reply_with_info(head, info + more, kept),
                "used": {"statKeys": used_keys, "basis": "OnlineCapacityAnalytics"}}
    return svc._fit_items(rows, build)


async def _names_a_host(svc, request: str, name: str) -> bool:
    """문장(또는 name 인자)의 이름처럼 생긴 낱말이 호스트 이름에 맞는지(#388). 이름 후보가 없으면 목록을 읽지 않는다.
    Whether a name-like token in the sentence (or `name`) matches a host (#388); no candidate, no list read."""
    from . import scope
    out_names = scope.excluded(request)
    strong, loose = scope.candidates(request)
    tokens = [t for t in strong + loose if t not in out_names] + ([name] if name else [])
    if not tokens:
        return False
    hosts, _why = await scope._existing(svc, "HostSystem")
    return any(scope._match(hosts, t) for t in tokens)


async def routes(svc, request: str, name: str, budget):
    """용량 질문 묶음: 데이터스토어 소진 -> 클러스터 남은 기간 -> VM 몇 대 더 -> 남은 용량. 해당 없으면 None."""
    from .tools import wire_len                          # 순환 import 를 피하려고 함수 안에서
    out = None
    if asks_datastore_runout(svc, request):
        out = await datastore_runout(svc, request, name, budget)
    elif svc._asks_for_runway(request):
        # 종류 낱말 없는 "esx08 메모리 언제 부족해져?" 는 클러스터 판정이 먼저 잡아 ks-mgmt-cl01 의 8일을 답했다 --
        # esx08 은 어디에도 없었다(#388, 158 11-09). 종류 낱말이 없고 문장(또는 name)의 이름이 호스트에 맞으면 호스트 쪽.
        # "esx08 메모리 언제 부족해져?" with no kind word reached the cluster forecast and answered ks-mgmt-cl01's 8 days,
        # esx08 nowhere (#388). No kind word and a name that is a host: the host forecast.
        if svc._detect_resource_kind(request) is None and await _names_a_host(svc, request, name):
            return await host_runway(svc, request, name, budget)
        return await svc._runway_query(request, name, budget)
    elif asks_host_runway(svc, request):
        return await host_runway(svc, request, name, budget)
    elif asks_vm_fit(request):
        out = await vm_fit(svc, request, name, budget)
    if out is not None:
        if out.get("ok") and "next" not in out:
            suggest.offer(out, [suggest.NEXT_TEXT[k] for k in ("runway", "ds_disk", "rightsizing")],
                          budget or svc.config.max_response_chars, wire_len, asked=request)
        return out
    if svc._asks_for_headroom(request):
        return await svc._headroom_query(request, name, budget)
    return None


async def runway(svc, request: str, name: str, budget):
    """클러스터마다 Operations 가 계산한 자원별 남은 기간(일)과 예상 날짜."""
    found = await svc._pick_clusters(request, name)
    if found is None:
        return {"error": "not_found", "detail": "ClusterComputeResource 0개."}
    clusters, picked, asked, miss = found
    if miss:
        return no_such_cluster(asked, clusters)
    low = request.lower()
    # 물은 자원을 앞에(첫 줄의 결론), 나머지 자원도 표에 함께.
    asked_res = [k for k in RUNWAY_KEYS if any(w in low for w in k[2])]
    wanted = asked_res + [k for k in RUNWAY_KEYS if k not in asked_res]
    today = _dt.datetime.now(KST).date()
    values = {}
    for label, key, _ in wanted:
        for rid, x in (await svc._latest_values(picked, key)).items():
            # 음수(계산 못 함)는 값 없음 -- 호스트 쪽과 같은 규칙(#388). / Negative = not computed, as for hosts (#388).
            if x is None or x < 0:
                continue
            values.setdefault(rid, {})[label] = x

    months = bool(re.search(r"개월|달", request))

    def show(d):
        if d is None:
            return "-"
        if d <= 0:
            return "이미 부족(already short)"
        if d >= LONG:
            return days_text(d)
        when = today + _dt.timedelta(days=int(d))
        return f"{d:g}일" + (f"(약 {d / 30:.1f}개월)" if months else "") + f" (~{when.isoformat()})"
    rows = [dict({"클러스터(Cluster)": picked[rid]},
                 **{f"{label} 남은 기간": show(values.get(rid, {}).get(label))
                    for label, _, _ in wanted})
            for rid in sorted(picked, key=lambda r: str(picked[r]))]
    # "지난 3개월 추세로 보면 언제 부족해?" (2026-10-19 사용자): Operations 예측은 자체 기간으로 계산하고
    # 질문의 기간을 받지 않는다. 기간을 말했으면 그 기간의 일별 사용률로 직선 추세를 따로 계산해 붙인다.
    span = svc._parse_time_range(request)
    trend = {}
    if span and span[1] - span[0] >= 7 * 24 * 3600 * 1000:
        trend = await svc._usage_trend(picked, span)
        for row, rid in zip(rows, sorted(picked, key=lambda r: str(picked[r]))):
            for label, _, _ in wanted:
                if label in trend.get(rid, {}):
                    row[f"{label} 기간 추세(trend)"] = trend[rid][label]
    first = [(f"{picked[rid]} {label}는 이미 부족합니다(already short, 남은 기간 0일)" if values[rid][label] <= 0
              else f"{picked[rid]} {label}는 {values[rid][label]:g}일 후 "
                   f"(~{(today + _dt.timedelta(days=int(values[rid][label]))).isoformat()}) 부족 예상")
             for rid in picked for label, _, _ in wanted[:1] if label in values.get(rid, {})]
    # "이미 부족합니다 -- 예상됩니다" 처럼 한 줄에서 부딪히지 않게(A 리뷰 #399 P3): 0일 항목이 있으면 "됩니다" 를 안 붙인다.
    # No "already short -- expected" clash (A's review on #399): with a zero-day item the head ends without "됩니다".
    already = any("이미 부족" in f for f in first)
    # 첫 줄은 결론만. 없는 이름("Prod") 안내를 첫 줄에 두었더니 gemma 가 "가장 유사한 ks-mgmt-cl01" 로
    # 지어 썼다(2026-10-12·13) -- 안내는 세부 표에, 실제 이유(클러스터가 그것뿐)를 적는다.
    head = ("; ".join(first) + ("." if already else "됩니다.")) if first else "용량 예측값 0개입니다."
    info = [("기준(Basis)", "Operations 용량 예측(Capacity forecast, demand 추세)")]
    if span and trend:
        info.append(("기간 추세(Trend basis)",
                     f"{svc._kst(span[0])[:10]} ~ {svc._kst(span[1])[:10]} 일별 평균 사용률(cpu·mem usage %)의 "
                     f"직선 추세, 100% 까지 남은 일수. Operations 예측(남은 기간)과 계산 방법이 다름"))
    elif span:
        info.append(("기간 추세(Trend basis)", "질문의 기간으로 계산할 사용률 값 0개 -- Operations 예측만 표시"))

    # headroom() 과 같은 방식으로 상한에 맞춘다: 클러스터가 많을 때 크기 검사가 없어 1,000 상한에
    # 1,009 자로 나갔다(QA #66 E5h).
    # Fit the cap the way headroom() does: with many clusters this answer had no size check and went out
    # at 1,009 against the 1,000 cap (QA #66 E5h).
    def build(kept, dropped):
        more = [("표시(shown)", f"{len(kept)}/{len(rows)}")] if dropped else []
        return {"status": "ok", "ok": True, "reply": svc._reply_with_info(head, info + more, kept),
                "used": {"statKeys": [k for _, k, _ in wanted], "basis": "OnlineCapacityAnalytics"}}
    return svc._fit_items(rows, build)


# 기간 추세에 쓰는 클러스터 사용률(%) 키, 자원마다 후보를 앞에서부터. 디스크는 클러스터 사용률 % 키가 없어
# Operations 예측만 쓴다. 클러스터 CPU 사용률은 cpu|capacity_usagepct_average 다(종류 기본값과 같은 키) --
# cpu|usage_average 로만 물어 "지난 3개월 추세로 보면 CPU" 의 CPU 추세 칸이 비었다(2026-10-19 159).
TREND_USAGE = (("메모리(Memory)", ("mem|usage_average",)),
               ("CPU", ("cpu|capacity_usagepct_average", "cpu|usage_average")))


async def usage_trend(svc, picked, span) -> Dict[str, Dict[str, str]]:
    """클러스터마다 기간의 일별 평균 사용률 직선 추세: "41.0→48.5% (하루 +0.08%p), 100% 약 640일".
    자원마다 값이 온 첫 키를 쓴다."""
    out: Dict[str, Dict[str, str]] = {}
    for label, keys in TREND_USAGE:
        for key in keys:
            got = await _daily_trend(svc, picked, span, key)
            for rid, text in got.items():
                out.setdefault(rid, {})[label] = text
            if got:
                break
    return out


async def _daily_trend(svc, picked, span, key) -> Dict[str, str]:
    res = await svc.invoke_api(
        "post_suite_api_api_resources_stats_query",
        body={"resourceId": list(picked), "statKey": [key], "begin": span[0], "end": span[1],
              "rollUpType": "AVG", "intervalType": "DAYS", "intervalQuantifier": 1},
        budget=500000)
    data, out = res.get("data"), {}
    for v in (data.get("values") or []) if isinstance(data, dict) else []:
        for st in ((v.get("stat-list") or {}).get("stat") or []):
            pts = [(t, x) for t, x in zip(st.get("timestamps") or [], st.get("data") or [])
                   if isinstance(t, (int, float)) and isinstance(x, (int, float))]
            if len(pts) < 7:            # 일주일 미만이면 추세라 부르지 않는다
                continue
            t0 = pts[0][0]
            xs = [(t - t0) / 86_400_000 for t, _ in pts]
            ys = [y for _, y in pts]
            n = len(xs)
            mx, my = sum(xs) / n, sum(ys) / n
            var = sum((x - mx) ** 2 for x in xs)
            slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var if var else 0.0
            now_fit = my + slope * (xs[-1] - mx)
            text = f"{my + slope * (xs[0] - mx):.1f}→{now_fit:.1f}% (하루 {slope:+.2f}%p, {n}일)"
            if slope > 0.001 and now_fit < 100:
                text += f", 100% 약 {(100 - now_fit) / slope:,.0f}일"
            elif slope <= 0.001:
                text += ", 늘지 않음(not growing)"
            out[v.get("resourceId")] = text
            break
    return out
