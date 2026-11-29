"""대상을 말하지 않은 "전체 리소스 사용량 추이" -- 클러스터마다 CPU·메모리 사용률 추이(2026-10-21 관리자 요청, B 리뷰 필요).

왜 따로 두나: "전체적인 리소스 사용량(CPU, Memory) 추이를 보여줘" 를 159 bvx-merged 가 "특정 클러스터, 호스트
또는 VM 을 지정해 달라" 로 거절했다(2026-10-21). 세 tool 모두 답할 경로가 없었다 -- ops_get_metric 은 대상 이름이
필요하고, ops_top_n 은 지표("리소스 사용량")·종류를 못 읽어 no_metric 이고, ops_query 는 검색으로 엉뚱한
API(applications/resources)를 불렀다. 환경 전체의 CPU·메모리는 클러스터 단위가 Operations 의 집계이므로
클러스터마다 한 줄(하나면 그래프)로 답한다. 키는 capacity.TREND_USAGE 와 같다(159 ops-probe:
클러스터 CPU 는 cpu|capacity_usagepct_average, 메모리는 mem|usage_average).

ToolService 의 _shared_routes 가 부르므로 세 tool 이 같은 답을 낸다.
"""
from __future__ import annotations

import datetime as _dt
import re
import time
from typing import Any, Dict, Optional, Tuple

from . import trend
from .chartfit import chart_init, lean_init, thin_labels

_KST = _dt.timezone(_dt.timedelta(hours=9))

# 대상이 아니라 "전체" 를 가리키는 name 값. 모델이 ops_get_metric(name="전체") 처럼 이름 칸을 채워 보낼 수 있다.
_GENERIC_NAMES = {"", "전체", "전체 환경", "환경", "인프라", "인프라 전체", "all", "overall", "infra",
                  "infrastructure", "everything", "environment", "전부", "모두"}
_WHOLE = re.compile(r"전체|전반|인프라|모든|환경\s*전체|overall|whole|entire|(?<![a-z])all(?![a-z])", re.I)
_TREND = re.compile(r"추이|추세|흐름|trend|변화", re.I)
# 허용 목록: 이 낱말들로만 사용량을 말해야 한다. 처음에는 "지표를 못 읽으면 통과" 로 두었더니 "Supervisor 전체 CPU
# 추이", "전체 라이선스 사용량 추이", "전체 리소스 변경 이력" 까지 클러스터 CPU·메모리로 답했다(QA #41 HIGH 1).
_USAGE = re.compile(r"리소스|자원|사용량|사용률|이용률|cpu|씨피유|메모리|memory|(?<![a-z])mem(?![a-z])|usage|utiliz", re.I)
# 다른 대상·다른 지표를 말하는 낱말. 하나라도 있으면 이 경로가 아니다(각자의 경로나 거절이 답).
_ELSEWHERE = re.compile(
    r"gpu|vgpu|vsan|네트워크|network|(?<![a-z])net(?![a-z])"
    r"|알림|알람|alert|alarm|남은\s*기간|runway|부족|대비|비교|(?<![a-z])vs(?![a-z])|versus"
    r"|가장|제일|상위|하위|top|bottom|순위"
    r"|supervisor|슈퍼바이저|vks|tkg|k8s|kubernetes|쿠버네티스|파드|(?<![a-z])pods?(?![a-z])|네임스페이스|namespace|컨테이너|container"
    r"|nsx|edge|엣지|operations|오퍼레이션|vcenter|v센터|sddc|도메인|domain|(?<![a-z])wld(?![a-z])|플릿|fleet"
    r"|라이선스|라이센스|license|전력|power|에너지|energy|온도|이력|history|변경|구성|config"
    r"|경합|contention|balloon|벌룬|스왑|swap|vcpu|ready|레디|지연|latency|iops|throughput|처리량"
    r"|호스트|host|esxi|(?<![a-z])vms?(?![a-z])|가상\s*머신|가상머신|가상\s*시스템|워크로드|workload|리소스\s*풀|resource\s*pool"
    r"|데이터센터|datacenter|노드|node|어플라이언스|appliance"
    # 용량·예측, 증감, 방향·정렬, 이상 징후는 각자의 경로(용량 예측·변화량 순위·알림)가 답한다. 여기로 오면
    # "추이와 남은 용량" 이 추이로, "많이 늘어난 곳" 이 평균 높은 순으로 기준이 바뀌었다(A 리뷰 #41).
    # Dev A re-review #41: bare 순서/순으로/높은/많은/예상/증가 matched anywhere and pushed plain trend questions
    # ("시간 순으로", "높은 구간도", "예상보다 높은지", "추이가 증가하고 있는지") to ops_query's search. Only the
    # ranking / change / forecast phrasings block; time, date and name order never do.
    # "사용 용량" is usage, not capacity, hence the extra look-behinds.
    r"|남은|(?<!사)(?<!사용)(?<!사용 )용량|capacity|remaining|소진|예측|forecast|언제"
    r"|예상\s*(?:추이|값|치|사용|소진|시점)"
    r"|증가한|늘어난|감소한|줄어든|급증|변화량|(?:증가|감소)\s*(?:추이|추세|율|량|폭)"
    # A growth verb modifying 곳/클러스터 ("많이 늘어났던 곳", "오른 클러스터") ranks by change (independent QA #41);
    # the yes/no "추이가 증가하고 있는지" has no such noun and stays here.
    r"|(?:늘어났|늘었|오른|올라|상승|증가했|감소했|줄었)\S*\s*(?:곳|클러스터|cluster)"
    # English: "growth" names the change metric (like 증가 추이); bare increase/decrease only blocks in ranking forms,
    # so "Did the overall CPU usage trend increase this week?" is a trend (independent QA #41).
    r"|growth|increased\s+(?:the\s+)?most|biggest\s+(?:increase|decrease)"
    r"|(?:높은|낮은|많은|적은|큰|작은)\s*(?:순|곳|클러스터|cluster)|오름차순|내림차순"
    r"|이상\s*징후|anomal", re.I)
# 스토리지는 함께 물어도 받되(CPU·메모리를 말했을 때만) 포함하지 않았다고 적는다(QA #41 MED6).
_STORAGE = re.compile(r"디스크|disk|스토리지|storage|데이터스토어|datastore", re.I)
_CPU_MEM = re.compile(r"cpu|씨피유|메모리|memory|(?<![a-z])mem(?![a-z])", re.I)
# 이름처럼 생긴 낱말(ks-mgmt-cl01, esx08.rainbow.lab, esx08) -- 대상이 있으면 그 대상의 질문이다.
_NAMED = re.compile(r"(?<![\w.\-])[a-z][a-z0-9]*(?:[-_.][a-z0-9]+)+|(?<![\w.\-])[a-z]+\d+[a-z0-9]*(?![\w])", re.I)

CPU_KEYS = ("cpu|capacity_usagepct_average", "cpu|usage_average")
MEM_KEYS = ("mem|usage_average",)


def asks(svc, request: str, name: str = "") -> bool:
    """대상 없이 환경 전체의 CPU·메모리 사용 추이를 묻는지."""
    given = (name or "").strip()
    if given.lower() not in _GENERIC_NAMES:
        # 모델이 직전 턴의 대상 이름을 `name` 에 끼워 넣는다. "esx09 CPU 사용률 추이" 다음 턴의
        # "전체 리소스 사용량 추이 보여줘" 가 name="esx09" 로 와서 이 관문에 걸려 밖으로 나갔고,
        # 앞 턴과 똑같은 esx09 답이 다시 나왔다(159 데모 리허설, 2026-11-03). 문장에 없는 이름은
        # 이 질문의 대상이 아니다 -- 문장이 실제로 그 이름을 말했을 때만 거절한다.
        # The model carries the previous turn's target in `name`; a name the sentence never
        # said is not this question's target.
        if given.lower() in (request or "").lower():
            return False
    low = request.lower()
    if not (_WHOLE.search(low) and _TREND.search(low) and _USAGE.search(low)):
        return False
    if _ELSEWHERE.search(low) or _NAMED.search(request):
        return False
    if _STORAGE.search(low) and not _CPU_MEM.search(low):
        return False
    # "전체 VM CPU 추이" 는 VM 들의 추이(ops_top_n 추이 표)다. 클러스터를 말한 것까지만 여기서.
    if svc._detect_resource_kind(_STORAGE.sub(" ", request)) not in (None, "ClusterComputeResource"):
        return False
    # 스토리지 낱말은 빼고 읽는다 -- "(CPU, 메모리, 스토리지)" 에서 디스크 지표가 잡혀 밖으로 나갔다.
    key = svc._detect_stat_key(_STORAGE.sub(" ", request))
    return key is None or key in CPU_KEYS + MEM_KEYS


def _period(svc, span, assumed: bool) -> str:
    if assumed:
        return f"최근 {svc.TREND_DEFAULT_DAYS}일(기본, last {svc.TREND_DEFAULT_DAYS} days)"
    hours = round((span[1] - span[0]) / 3_600_000)
    if time.time() * 1000 - span[1] > 3_600_000:
        return f"{svc._kst(span[0])[:16]}~{svc._kst(span[1])[:16]}"
    return f"지난 {hours}시간(last {hours} hours)" if hours <= 48 else f"지난 {round(hours / 24)}일(last {round(hours / 24)} days)"


async def _series(svc, rids, keys, span) -> Tuple[Optional[str], Dict[str, list], int, str]:
    """(쓴 키, rid -> [(t, x)], 묶음 길이 ms, 읽기 실패 이유). 키 후보를 앞에서부터, 값이 온 첫 키.
    실패를 "값 0개" 로 바꾸지 않는다(QA #41 MED3) -- 모든 후보가 실패했으면 이유를 돌려준다."""
    itype, iq = svc._pick_interval(span)
    bucket_ms = 0 if itype is None else iq * (3_600_000 if itype == "HOURS" else 86_400_000)
    why = ""
    for key in keys:
        body = {"resourceId": list(rids), "statKey": [key], "begin": span[0], "end": span[1]}
        if itype is not None:
            body.update({"rollUpType": "AVG", "intervalType": itype, "intervalQuantifier": iq})
        out = await svc.invoke_api("post_suite_api_api_resources_stats_query", body=body, budget=500000)
        failed = svc._read_failed(out)
        if failed:
            why = failed
            continue
        why = ""
        data, got = out.get("data"), {}
        for v in (data.get("values") or []) if isinstance(data, dict) else []:
            for st in ((v.get("stat-list") or {}).get("stat") or []):
                pts = [(t, x) for t, x in zip(st.get("timestamps") or [], st.get("data") or [])
                       if isinstance(t, (int, float)) and isinstance(x, (int, float))]
                if pts:
                    got[v.get("resourceId")] = sorted(pts)
                    break
        if got:
            return key, got, bucket_ms, ""
    return None, {}, bucket_ms, why


def _stats(pts) -> Optional[Dict[str, float]]:
    xs = [x for _, x in pts]
    if not xs:
        return None
    return {"avg": sum(xs) / len(xs), "min": min(xs), "max": max(xs), "last": xs[-1]}


def _chart(step: int, cpu_rows, mem_rows, span_ms: int, name: str = "", period: str = "",
           lean: bool = False) -> str:
    """CPU·메모리 두 선. xychart-beta 는 범례가 없어 제목에 색을 적는다(값이 온 선만)."""
    series = [(label, color, {r["start"]: r for r in rows})
              for label, color, rows in (("CPU", "#2563eb", cpu_rows), ("메모리", "#dc2626", mem_rows)) if rows]
    if not series:
        return ""
    starts = sorted(set.intersection(*[set(rows) for _, _, rows in series]))
    if len(starts) < 3:
        return ""
    names = {"#2563eb": "파랑", "#dc2626": "빨강"}
    # 제목에 대상과 기간을 적는다 -- 그림만 떼어 봐도 무엇을 언제 잰 것인지 알 수 있어야 한다(#229).
    # The title names the subject and the period: a chart on its own must say what it measured.
    what = " · ".join(f"{label}({names[color]})" for label, color, _ in series) + " 사용률"
    title = " ".join(p for p in (name, what + " 추이", f"({period})" if period else "") if p)
    labels = ", ".join(f'"{x}"' for x in thin_labels([trend._short(s, step, span_ms) for s in starts]))
    lines = ["  line [" + ", ".join(f"{rows[s]['avg']:.2f}" for s in starts) + "]" for _, _, rows in series]
    lo = min(rows[s]["min"] for _, _, rows in series for s in starts)
    hi = max(rows[s]["max"] for _, _, rows in series for s in starts)
    pad = max((hi - lo) * 0.1, 0.5)
    # 100 을 넘는 값이 있으면 위를 100 에서 끊지 않는다(trend.mermaid 와 같은 이유: 축이 뒤집힌다).
    # Do not cap the top at 100 when a value exceeds it (same reason as trend.mermaid: the axis flips).
    top = min(100.0, hi + pad) if hi <= 100.0 else hi + pad
    palette = ", ".join(color for _, color, _ in series)
    # 크기·눈금 글자·축 이름 여백은 trend.mermaid 와 같다(chartfit) -- 159 에서 가로축 이름이 잘리고 세로축 이름이
    # 눈금과 겹쳤다(2026-11-03). Same canvas and label thinning as trend.mermaid.
    init = chart_init(palette)
    if lean:
        init = lean_init("```mermaid\n" + init)[len("```mermaid\n"):]
    return ("```mermaid\n" + init
            + "xychart-beta\n"
            f'  title "{trend.TITLE_OPEN}{title}{trend.TITLE_CLOSE}"\n'
            f'  x-axis "{trend.x_title(step)}" [{labels}]\n'
            f'  y-axis "사용률 (%)" {max(0.0, lo - pad):.1f} --> {top:.1f}\n'
            + "\n".join(lines) + "\n```")


def _asked(request: str):
    """물은 지표: CPU 만·메모리만 물으면 그것만, 둘 다거나 "리소스·사용량" 이면 둘 다(A 리뷰 #41: 메모리만 물어도
    CPU·메모리를 냈고 정렬도 둘 중 큰 값이었다)."""
    low = request.lower()
    cpu = bool(re.search(r"cpu|씨피유", low))
    mem = bool(re.search(r"메모리|memory|(?<![a-z])mem(?![a-z])|램|(?<![a-z])ram(?![a-z])", low))
    if cpu and not mem:
        return ("CPU",)
    if mem and not cpu:
        return ("메모리",)
    return ("CPU", "메모리")


def _inside(svc, request: str, span, mask) -> bool:
    """True when every hour of the parsed period already lies inside the time-of-day mask.

    "어제 새벽" / "오늘 새벽" are read by _parse_time_range as that day's 00-06 (QA 7c5bad6 H5), so the filter is
    already applied by the period itself; refusing them was a regression from 8513a03 (independent QA #41).
    "어제 야간" (00-24 vs 22-06) and "오늘 업무시간" (00-now vs 09-18) are not inside and stay refused.
    """
    # "지난 7일 매일 14시~16시" asks for many days; _parse_time_range reads only today's 14-16, which would look
    # "inside" -- a daily word or a relative span means the period is not what the user asked for.
    low = request.lower()
    if span is None or svc._DAILY.search(low) or svc._RELATIVE_SPAN.search(low):
        return False
    hours, days = mask[1], mask[2]
    # Hour-by-hour walk; anything longer than two days cannot sit inside a daily window anyway.
    if span[1] - span[0] > 2 * 86_400_000:
        return False
    t = span[0] - span[0] % 3_600_000
    while t < span[1]:
        kst = _dt.datetime.fromtimestamp(t / 1000, _KST)
        if (hours is not None and kst.hour not in hours) or (days is not None and kst.weekday() not in days):
            return False
        t += 3_600_000
    return True


async def answer(svc, request: str, budget) -> Dict[str, Any]:
    from . import scope                                # 순환 import 를 피하려고 함수 안에서
    from .tools import wire_len
    # 시간대 조건(업무 시간·야간·평일 …)은 이 답이 적용하지 못한다. 말없이 하루 전체로 답하지 않고 main 과 같은
    # 안내를 낸다(A 리뷰 #41: ops_top_n·ops_get_metric 으로 바로 오면 앞의 확인을 건너뛰었다).
    unread = svc._unread_time(request)
    if unread is not None:
        return unread
    # _unread_time lets a time-of-day through once the period parses ("지난 7일 업무 시간" -> whole days,
    # "어제 업무 시간 동안" -> 00-24, A re-review #41), so look at the mask itself. Weekend alone is a period
    # ("지난 주말 동안") that _parse_time_range already reads; anything else is a filter this route cannot apply.
    mask = svc._time_mask(request)
    span = svc._parse_time_range(request)
    if (mask is not None and not (mask[1] is None and mask[2] == frozenset({5, 6}))
            and not _inside(svc, request, span, mask)):
        return svc._time_of_day_refusal(mask, request)
    cap = budget or svc.config.max_response_chars
    rows, why, _ = await scope.list_kind(svc, "ClusterComputeResource")
    if why and not rows:
        # "0건" 이 아니라 읽기 실패다. prefix 를 붙이면 "답하는 방법을 모르는 질문" 이 앞에 붙었다(QA2 #41).
        return svc._cannot_answer(f"cluster list failed: {why}",
                                  f"클러스터 목록을 읽지 못했습니다({why}). 전체 사용량 추이: 읽기 실패.", prefix=False)
    clusters = {(r.get("id") or r.get("identifier")): str(r.get("name") or "")
                for r in rows
                if (r.get("id") or r.get("identifier")) and str(r.get("state") or "").upper() != "NOT_EXISTING"}
    if not clusters:
        return svc._cannot_answer("no ClusterComputeResource",
                                  "Operations 의 클러스터(ClusterComputeResource) 0개 -- 전체 사용량 추이를 낼 대상이 없습니다.",
                                  prefix=False)
    assumed = span is None
    if assumed:
        # 기본 기간은 클러스터 추이 순위("전체 클러스터 CPU 추이" 가 main 에서 가던 _topn_query)의 기본과 같은 7일
        # (TREND_DEFAULT_DAYS). 처음에 24시간으로 두어 같은 질문의 기간이 낱말에 따라 달랐다(QA #41).
        end = int(time.time() * 1000)
        span = (end - svc.TREND_DEFAULT_DAYS * 86_400_000, end)
    period = _period(svc, span, assumed)
    asked = _asked(request)
    metrics, keys, bucket_ms = [], [], 0
    for label, cands in (("CPU", CPU_KEYS), ("메모리", MEM_KEYS)):
        if label not in asked:
            continue
        key, series, bucket_ms, failed = await _series(svc, clusters, cands, span)
        metrics.append((label, series, failed))
        if key:
            keys.append(key)
    used = {"op_id": "post_suite_api_api_resources_stats_query", "resourceKind": "ClusterComputeResource",
            "statKeys": keys, "clusters": len(clusters)}
    scope_txt = (f"클러스터 전체 {len(clusters)}개({next(iter(clusters.values()))}) 기준" if len(clusters) == 1
                 else f"클러스터 전체 {len(clusters)}개 기준")
    words = "·".join(asked)
    if all(not s and f for _, s, f in metrics):
        return svc._cannot_answer(f"cluster usage read failed: {metrics[0][2]}",
                                  f"{scope_txt} {words} 사용률을 읽지 못했습니다({metrics[0][2]}). 사용량 추이: 읽기 실패.",
                                  prefix=False)
    if all(not s for _, s, _ in metrics):
        # 빈손을 "사용량 없음" 으로 바꿔 말하지 않는다.
        fails = [f for _, _, f in metrics if f]
        return {"status": "ok", "ok": True, "used": used,
                "reply": f"{scope_txt} {words} 사용률 측정값(points) 0개입니다({period}). "
                         "Operations 가 이 기간에 클러스터 사용률을 수집하지 않았습니다."
                         + (f" (읽기 실패: {fails[0]})" if fails else "")}
    gaps = [f"{w} 읽기 실패({f})" if f else f"{w} 값 0개" for w, s, f in metrics if not s]
    head = f"{scope_txt} {words} 사용률 추이, {period}입니다."
    if gaps:
        head = head[:-1] + f" ({'·'.join(gaps)})."
    if _STORAGE.search(request):
        head += " 스토리지(디스크)는 포함하지 않았습니다 -- 데이터스토어 사용량 추이는 따로 물어봐 주세요."
    if len(clusters) == 1:
        rid = next(iter(clusters))
        # 그래프 제목에 쓸 것은 대상 이름과 기간뿐이다(영어 짝은 뺀다).
        # Chart title: the cluster and the period, without the English pairs.
        return _one(svc, head, rid, metrics, span, bucket_ms, cap, used, wire_len,
                    str(clusters[rid]), re.sub(r"\([^)]*\)", "", period).strip())
    return _many(svc, head, clusters, metrics, span, bucket_ms, cap, used, wire_len)


def _caption(step: int, cpu_rows, mem_rows) -> str:
    """두 선 그래프 바로 아래 한 줄(읽는 법). 색은 제목이 적는다. / One line under the chart; the title names the colours."""
    return trend.caption(step, "사용률", "%")


def _one(svc, head, rid, metrics, span, bucket_ms, cap, used, wire_len,
         cluster_name: str = "", period: str = ""):
    """클러스터 하나: 요약 표(물은 지표 한 줄씩) + 선 그래프, 자리가 남으면 구간 표."""
    span_ms = span[1] - span[0]
    step = trend.pick_step(span)
    rows_of = {}
    table = []
    for label, series, _ in metrics:
        pts = series.get(rid) or []
        _, rows = trend.buckets(pts, span, bucket_ms)
        rows_of[label] = rows
        s = _stats([(t, x) for t, x in pts if span[0] <= t - bucket_ms < span[1]])
        name = "메모리(Memory)" if label == "메모리" else label
        table.append({"지표": f"{name} 사용률(%)",
                      "평균": round(s["avg"], 2) if s else "-", "최소": round(s["min"], 2) if s else "-",
                      "최대": round(s["max"], 2) if s else "-", "최근": round(s["last"], 2) if s else "-",
                      "흐름": trend.sparkline([r["avg"] for r in rows]) or "-"})
    text = svc._reply_with_table(head, table)
    chart = ""
    if svc.config.trend_chart == "mermaid":
        chart = _chart(step, rows_of.get("CPU", []), rows_of.get("메모리", []), span_ms,
                       cluster_name, period)
    # 구간 표: 지표 평균을 한 줄에. 상한이 모자라면 그래프를 먼저 남기고(그래프가 추이의 답, 2026-10-19
    # 사용자) 구간 표는 오래된 칸부터 뺀다.
    by_start = {label: {r["start"]: r for r in rows} for label, rows in rows_of.items()}
    starts = sorted({s for m in by_start.values() for s in m})
    end_of = {r["start"]: r["end"] for rows in rows_of.values() for r in rows}

    def by_interval(keep):
        out = []
        for s in keep:
            row = {"구간(KST)": f"{trend._label(s, step)} ~ "
                                f"{trend._label(end_of[s], step)[-5:] if step < trend.DAY else trend._label(end_of[s], step)}"}
            for label, m in by_start.items():
                row[f"{label} 평균(%)"] = round(m[s]["avg"], 2) if s in m else "-"
            out.append(row)
        return out

    def out_of(body):
        return {"status": "ok", "ok": True, "reply": body, "used": used}
    # 그래프 밑 한 줄(읽는 법)은 그림 꾸밈(전체 init 줄)보다 먼저 지킨다: 전체+설명 -> 짧은 그림+설명 ->
    # 전체 -> 짧은 그림 -> 그림 없음. The caption is kept before the chart's decoration is: full+caption,
    # lean+caption, full, lean, none (the 1500-char deployed cap).
    base = text
    if chart:
        note = _caption(step, rows_of.get("CPU", []), rows_of.get("메모리", []))
        lean = _chart(step, rows_of.get("CPU", []), rows_of.get("메모리", []), span_ms,
                      cluster_name, period, lean=True)
        for pic, line in ((chart, note), (lean, note), (chart, ""), (lean, "")):
            body = text + "\n\n" + trend.above(pic + ("\n" + line if line else ""))
            if wire_len(out_of(body)) <= cap:
                base = body
                break
    keep = starts
    while keep:
        body = (trend.below(base) if chart and base is not text else base) + "\n\n" + svc._reply_with_table(
            "구간별(by interval):" if len(keep) == len(starts) else f"구간별(by interval, 최근 {len(keep)}칸):",
            by_interval(keep)).strip()
        if wire_len(out_of(body)) <= cap:
            return out_of(body)
        keep = keep[1:]
    return out_of(base)


def _many(svc, head, clusters, metrics, span, bucket_ms, cap, used, wire_len):
    """클러스터 여럿: 클러스터마다 물은 지표의 평균·최대·흐름 한 줄. 평균이 높은 순."""
    rows = []
    for rid, nm in clusters.items():
        row: Dict[str, Any] = {"클러스터": nm}
        score = 0.0
        for label, series, _ in metrics:
            pts = [(t, x) for t, x in (series.get(rid) or []) if span[0] <= t - bucket_ms < span[1]]
            s = _stats(pts)
            _, b = trend.buckets(pts, span, bucket_ms)
            row[f"{label} 평균(%)"] = round(s["avg"], 2) if s else "-"
            row[f"{label} 최대(%)"] = round(s["max"], 2) if s else "-"
            row[f"{label} 흐름"] = trend.sparkline([r["avg"] for r in b]) or "-"
            score = max(score, s["avg"] if s else 0.0)
        rows.append((score, nm, row))
    rows.sort(key=lambda x: (-x[0], x[1]))
    table = [r for _, _, r in rows]
    labels = [label for label, _, _ in metrics]
    empty = sum(1 for r in table if all(r[f"{label} 평균(%)"] == "-" for label in labels))
    # 줄 순서를 정확히 적는다(QA #41 LOW): 지표 하나면 그 평균, 둘이면 둘 중 큰 값.
    order = (f"{labels[0]} 평균이 높은 순" if len(labels) == 1 else "CPU·메모리 평균 중 큰 값이 높은 순")
    head = head + f" 순서: {order}." + (f" 값 없는 클러스터 {empty}개." if empty else "")
    k = len(table)
    while k >= 1:
        line = head if k == len(table) else head + f" {len(table)}개 중 {k}개 표시."
        out = {"status": "ok", "ok": True, "reply": svc._reply_with_table(line, table[:k]), "used": used}
        if wire_len(out) <= cap:
            return out
        k -= 1
    return {"status": "ok", "ok": True, "reply": head, "used": used}
