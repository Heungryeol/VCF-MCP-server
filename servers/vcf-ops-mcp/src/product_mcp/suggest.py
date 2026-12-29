"""다음에 물어볼 만한 질문 2~3개.

문장은 짧은 "~는?" 로 끝낸다. "… 보여줘" 를 gemma 가 "보려지즘" 으로 옮겼다(2026-10-12
Playground). 제안을 reply 끝에 붙여 보기도 했지만 gemma 가 그 줄을 빼먹었다 -- next 로
따로 주면 목록은 매번 붙인다.

핵심은 **지어내지 않는 것**이다. 모델에게 "연관 질문을 만들어라" 고 시키면
그럴듯한데 답이 안 나오는 문장을 내놓는다 -- 시연에서 눌러 보면 빈손이 된다.

그래서 서버가 방금 답한 것에서만 만든다. 이 파일이 내놓는 문장은 전부
이 서버의 질문 인식(_detect_stat_key / _detect_resource_kind /
_parse_time_range)이 알아듣는 말이다.

    Top-N·지표 답 -> 같은 대상의 다른 지표, 기간 바꿔 보기
    목록 답       -> 그 종류의 지표, 알림
    알림 답       -> 표에 보인 알림의 조치 질문 + 알림 쪽 질문 (tools._offer_alert_chips, #413)
                     VMkernel 핑·MTU 시험 알림이면 맨 앞에 "<클러스터> vMotion VMkernel MTU 보여줘" (alert_checks, #384)
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Sequence

BUDGET = 280          # 제안 전체가 먹는 글자 수 상한(괄호 영어 포함). 최종 상한은 offer 가 응답 크기로 다시 본다.
MAX = 3


def _fit(items: Iterable[str], budget: int = BUDGET) -> List[str]:
    """상한 안에 들어가는 만큼만, 앞에서부터. 중복은 뺀다."""
    out: List[str] = []
    used = 0
    for item in items:
        text = (item or "").strip()
        if not text or text in out:
            continue
        cost = len(text) + 4
        if out and used + cost > budget:
            break
        out.append(text)
        used += cost
        if len(out) >= MAX:
            break
    return out


# 종류 -> 사람이 실제로 쓰는 이름. 질문을 만들 때 이 이름을 쓴다.
_KIND_WORD = {
    "VirtualMachine": "VM", "HostSystem": "호스트", "Datastore": "데이터스토어",
    "ClusterComputeResource": "클러스터",
}
_KIND_EN = {"VirtualMachine": "VMs", "HostSystem": "hosts", "Datastore": "datastores",
            "ClusterComputeResource": "clusters"}

# statKey -> 질문에 쓸 지표 이름(_STAT_KEYS 가 알아듣는 말).
_METRIC_WORD = {
    "cpu|usage_average": "CPU 사용률", "cpu|capacity_usagepct_average": "CPU 사용률",
    "cpu|readyPct": "CPU ready", "mem|usage_average": "메모리 사용률",
    # 첫 줄이 "esx08.rainbow.lab net/usage_average, …" 였다(#372 5, #658 O-03). tools._STAT_KEYS 가 이 말을 같은 키로 읽는다.
    "net|usage_average": "네트워크 사용량",
    # "지연 추이"·"latency" 로 물은 답의 첫 줄이 "… datastore:Aggregate of all instances/totalLatency_average, …" 였다(#658 O-27).
    # "디스크 지연" 은 tools._STAT_KEYS 가 읽고 종류에 맞는 키로 바뀐다(_latency_key_for_kind).
    "datastore:Aggregate of all instances|totalLatency_average": "디스크 지연",
    "virtualDisk:Aggregate of all instances|totalLatency": "디스크 지연",
    # 호스트 범위의 "메모리를 가장 많이 점유하는 VM" (tools._MEM_CONSUMED). 첫 줄이 "메모리 사용률" 이면 % 로 읽힌다.
    "mem|consumed_average": "메모리 사용량(호스트 점유)",
    "diskspace|used": "디스크 사용량", "capacity|used_space": "디스크 사용량",
    # 첫 줄은 "데이터스토어 <지표>" 로 시작한다 -- 지표에 종류를 넣으면 "데이터스토어 데이터스토어 사용률"(158 10-25).
    "capacity|usedSpacePct": "사용률(used %)",
    "diskspace|freespace": "여유 공간", "diskspace|snapshot": "스냅샷 용량",
    "gpu|utilization_average": "GPU 사용률", "gpu|mem.usage_average": "GPU 메모리 사용률",
    # 첫 줄이 "esx08 gpu/power.used_latest, …" 로 나가자 gemma 가 첫 줄을 통째로 "esx08의 GPU 전력
    # 사용량 데이터입니다" 로 새로 써 기간이 빠졌다(2026-10-16).
    "gpu|power.used_latest": "GPU 전력",
    # VM 은 vGPU 지표(tools._VM_GPU). 같은 말로 다시 물으면 같은 키로 간다.
    "vgpu|vgpu_total_compute_utilization": "GPU 사용률",
    "vgpu|vgpu_total_memory_utilization": "GPU 메모리 사용률",
    # 첫 줄이 "virtualDisk/write_average" 로 나가면 그것이 지연인지 처리량인지 읽는 사람이 알 수 없다(#589).
    # A raw "virtualDisk/write_average" head line does not say whether it is latency or throughput (#589).
    "virtualDisk|write_average": "디스크 쓰기 처리량", "virtualDisk|read_average": "디스크 읽기 처리량",
    "virtualDisk:Aggregate of all instances|totalWriteLatency_average": "디스크 쓰기 지연",
    "virtualDisk:Aggregate of all instances|totalReadLatency_average": "디스크 읽기 지연",
    # 호스트·데이터스토어의 키도 같은 이름으로 부른다. "데이터스토어 쓰기 지연" 이라고 하면 칩("esx09의 … 데이터스토어
    # 읽기 지연 추이는?")을 눌렀을 때 대상이 데이터스토어로 읽혀 no_match 이거나 다른 대상으로 답했다(독립 QA 593-2).
    # The host and datastore keys share the name: with the kind word in it the chip read the object as a datastore
    # and ended in no_match or answered for another object (QA 593-2).
    "datastore:Aggregate of all instances|totalWriteLatency_average": "디스크 쓰기 지연",
    "datastore:Aggregate of all instances|totalReadLatency_average": "디스크 읽기 지연",
    "datastore|totalWriteLatency_average": "디스크 쓰기 지연",
    "datastore|totalReadLatency_average": "디스크 읽기 지연",
    "virtualDisk:Aggregate of all instances|numberWriteAveraged_average": "디스크 쓰기 IOPS",
    "virtualDisk:Aggregate of all instances|numberReadAveraged_average": "디스크 읽기 IOPS",
}


def metric_word(stat_key: str) -> str:
    """답 첫 줄에 쓸 지표 이름. 첫 줄에 statKey("cpu|readyPct")를 그대로 두었더니 gemma 가
    "cpu|readyPct 지점" 처럼 옮겼다(2026-10-13 자동 대조) -- 아는 것은 사람 말로, 모르면 "/" 로."""
    return _METRIC_WORD.get(stat_key) or stat_key.replace("|", "/")


# 지표 이름 -> 영어(서버가 영어만으로도 알아듣는 말: cpu usage, memory usage ...).
_METRIC_EN = {"CPU 사용률": "CPU usage", "CPU ready": "CPU ready", "메모리 사용률": "memory usage",
              "디스크 사용량": "disk usage", "여유 공간": "free space", "디스크 지연시간": "disk latency",
              "GPU 사용률": "GPU usage", "GPU 메모리 사용률": "GPU memory usage",
              "스냅샷 용량": "snapshot space",
              # 없으면 이어 물을 문장이 "( trend, last 24 hours)" 로 나갔다(158 dev-b-agent 10-26).
              "사용률(used %)": "datastore used %",
              "디스크 쓰기 지연": "disk write latency", "디스크 읽기 지연": "disk read latency"}

# statKey -> 그 대상에서 같이 물어볼 만한 다른 지표. 전부 _STAT_KEYS 가 알아듣는
# 표현이다("메모리 balloon" 은 알아듣지 못해 뺐다). 호스트에는 CPU ready 지표가 없다.
_OTHER_METRIC = {
    "cpu|usage_average": ("메모리 사용률", "CPU ready"),
    "cpu|capacity_usagepct_average": ("메모리 사용률",),
    "cpu|readyPct": ("메모리 사용률", "CPU 사용률"),
    "mem|usage_average": ("CPU 사용률",),
    "diskspace|used": ("여유 공간", "디스크 지연시간"),
    "capacity|used_space": ("여유 공간", "디스크 지연시간"),
    "capacity|usedSpacePct": ("여유 공간", "디스크 지연시간"),
    "diskspace|freespace": ("디스크 사용량", "디스크 지연시간"),
    # GPU 는 GPU 가 있는 호스트 하나의 추이로만 권한다. "호스트 GPU 메모리 사용률 상위 5개" 는
    # ops_query 에서 GPU 할당 표(_gpu_query)로 가 다른 답이 된다.
    "gpu|utilization_average": ("GPU 메모리 사용률",),
    "gpu|mem.usage_average": ("GPU 사용률",),
    "vgpu|vgpu_total_compute_utilization": ("GPU 메모리 사용률",),
    "vgpu|vgpu_total_memory_utilization": ("GPU 사용률",),
    # 짝이 없으면 칩 셋이 모두 그 대상과 무관한 일반 질문이었다(#589). 짝은 읽기↔쓰기뿐: 이 표는 종류를 맞추기 전의
    # 키로 찾아서, "CPU ready" 를 넣었더니 데이터스토어 답에 붙어 누르면 no_data 였다(독립 QA 593-3).
    # Without a pair all three chips were generic (#589). Read and write only: the table is looked up before the key
    # follows the object's kind, and a "CPU ready" chip on a datastore answer was no_data when pressed (QA 593-3).
    "virtualDisk:Aggregate of all instances|totalWriteLatency_average": ("디스크 읽기 지연",),
    "virtualDisk:Aggregate of all instances|totalReadLatency_average": ("디스크 쓰기 지연",),
}


def _both(ko: str, en: str) -> str:
    """한국어 질문 + 괄호 영어. gemma 가 추천을 옮기며 한국어를 거의 매번 깨뜨렸다
    ("30일 이내 만료되는 인증서는?" -> "무료한 인지서는?", "이번 주 알림 요약은?" -> "이분 주
    알람 요청은?", 2026-10-12 캡처). 영어 부분만으로도 서버가 같은 답을 낸다."""
    return f"{ko} ({en})"


def for_metric(*, stat_key: str = "", kind: str = "", name: str = "",
               spanned: bool = False, korean: bool = True,
               top_name: str = "") -> List[str]:
    """지표·Top-N 답에 붙일 질문. 방금 답의 내용(1위 대상·지표)을 넣어 구체적으로.

    끝은 짧은 "~는?", 뒤에 괄호 영어(_both).

    Args:
        stat_key: 방금 답한 지표.
        kind: 방금 답한 대상 종류(resourceKind). Top-N 일 때.
        name: 방금 답한 대상 이름. 한 대상을 물었을 때.
        spanned: 기간으로 답했는지. 현재값으로 답했으면 추이를 권한다.
        korean: 한국어로 물었는지.
        top_name: Top-N 답의 첫 행 이름. 그 대상 하나의 추이를 권한다.

    Returns:
        질문 0~3개. 영어 질문에는 아직 한국어 제안을 내지 않는다(빈 목록).
    """
    if not korean:
        return []
    metric = _METRIC_WORD.get(stat_key, "")
    metric_en = _METRIC_EN.get(metric, "")
    kind_word, kind_en = _KIND_WORD.get(kind, ""), _KIND_EN.get(kind, "")
    items: List[str] = []
    if top_name and metric:
        items.append(_both(f"{top_name}의 지난 24시간 {metric} 추이는?",
                           f"{metric_en} trend, last 24 hours"))
    if name and metric and not spanned:
        items.append(_both(f"{name}의 지난 24시간 {metric} 추이는?",
                           f"{metric_en} trend, last 24 hours"))
    gpu = stat_key.startswith(("gpu|", "vgpu|"))
    for other in _OTHER_METRIC.get(stat_key, ()):
        if kind_word and not gpu:
            items.append(_both(f"{kind_word} {other} 상위 5개는?",
                               f"top 5 {kind_en} by {_METRIC_EN.get(other, other)}"))
        elif name or (gpu and top_name):
            items.append(_both(f"{name or top_name}의 지난 24시간 {other} 추이는?",
                               f"{_METRIC_EN.get(other, other)} trend, last 24 hours"))
    if kind_word and metric and not spanned:
        items.append(_both(f"{kind_word} {metric} 지난 7일 추이는?",
                           f"{kind_en} {metric_en} trend, last 7 days"))
    return _fit(items)


def for_listing(*, kind: str = "", alerts: bool = False,
                korean: bool = True) -> List[str]:
    """목록·알림 답에 붙일 질문.

    Args:
        kind: 목록의 종류(resourceKind).
        alerts: 알림 조회의 답인지.
        korean: 한국어로 물었는지.

    Returns:
        질문 0~3개.
    """
    if not korean:
        return []
    if alerts:
        return _fit([NEXT_TEXT["critical24"], NEXT_TEXT["alert_week"]])
    subject, subject_en = _KIND_WORD.get(kind, ""), _KIND_EN.get(kind, "")
    if not subject:
        return []
    metric = ("디스크 사용량" if kind == "Datastore" else "CPU 사용률")
    return _fit([_both(f"{subject} {metric} 상위 5개는?", f"top 5 {subject_en} by {_METRIC_EN[metric]}"),
                 _both(f"{subject} {metric} 지난 7일 추이는?",
                       f"{subject_en} {_METRIC_EN[metric]} trend, last 7 days")])


# 고정 추천 문장(한국어 + 괄호 영어). 전부 이 서버가 실제로 답한다(시험지 N 문항).
NEXT_TEXT = {
    "rightsizing": _both("과다 할당된 VM의 Right-sizing 권고안은?", "Right-sizing for oversized VMs"),
    "priority": _both("가장 시급한 개선 항목은?", "most urgent improvements, priority"),
    "host_mem": _both("호스트 메모리 사용률 상위 5개는?", "top 5 hosts by memory usage"),
    "host_cpu": _both("호스트 CPU 사용률 상위 5개는?", "top 5 hosts by CPU usage"),
    "runway": _both("클러스터별 용량 남은 기간은?", "capacity time remaining per cluster"),
    "cert": _both("30일 이내 만료되는 인증서는?", "certificates expiring within 30 days"),
    "password": _both("비밀번호 만료 임박 계정은?", "password accounts expiring soon"),
    "backup": _both("관리 컴포넌트 마지막 백업 시각은?", "last backup time of management components"),
    "alert_week": _both("지난 7일 알람 요약은?", "alert summary last 7 days"),
    "critical24": _both("지난 24시간 심각도 높은 알람은?", "critical alerts in the last 24 hours"),
    "idle": _both("CPU 사용률 5% 미만 유휴 VM은?", "idle VMs with CPU usage under 5%"),
    "ds_disk": _both("데이터스토어 디스크 사용량 상위 5개는?", "top 5 datastores by disk usage"),
    "vsan_usage": _both("vSAN 클러스터별 사용률과 Resync 상황은?", "vSAN usage and resync per cluster"),
    # GPU 답 뒤에 "가장 시급한 개선 항목" 이 붙어 엉뚱했다(2026-10-15 랩).
    "gpu_mem": _both("vGPU VM별 GPU 메모리 사용량은?", "GPU memory used per vGPU VM"),
    "gpu_temp": _both("GPU 온도는?", "GPU temperature"),
    "gpu_util": _both("GPU 사용률이 가장 높은 호스트는?", "hosts with the highest GPU usage"),
}

# 전용 경로(완성된 reply 를 주는 답)마다 붙일 다음 질문. 2026-10-12 사용자: "관련 질문
# 추천이 안 나온다" -- 순위·목록 답에만 붙고 이후에 만든 경로에는 없었다. 자기 자신을
# 다시 권하지 않는다.
_ROUTE_KEYS = {
    "runway": ["rightsizing", "priority", "host_mem"],
    "ha": ["runway", "host_mem"],
    "gpu": ["gpu_mem", "gpu_temp", "gpu_util"],
    "backup": ["cert", "password"],
    "certificate": ["password", "backup"],
    "password": ["cert", "backup"],
    "priority": ["runway", "rightsizing", "alert_week"],
    "compare": ["alert_week", "runway"],
    "alert_summary": ["critical24", "priority"],
    "optimization": ["runway", "idle"],
    "vcf_versions": ["backup", "cert"],
    "vsan": ["runway", "ds_disk"],
    # 지연 지표(데이터스토어 지연)에는 _OTHER_METRIC 짝이 없어 추천이 비었다(2026-10-12 캡처 2번).
    "vsan_latency": ["vsan_usage", "critical24"],
    "disconnect": ["critical24", "priority"],
}
ROUTE_NEXT = {route: [NEXT_TEXT[k] for k in keys] for route, keys in _ROUTE_KEYS.items()}

def wants_korean(text: str) -> bool:
    """질문이 한국어인지. 제안도 같은 말로 낸다."""
    return bool(re.search(r"[가-힣]", text or ""))


# 후보가 셋이 안 될 때 채우는 질문(2026-10-19 사용자: "이어서 물어볼 만한 것" 을 겹치지 않게 3개씩).
# 앞에서부터, 이미 있는 것·방금 물은 것은 건너뛴다. 전부 이 서버가 답하는 질문이다.
PAD = ("critical24", "runway", "priority", "alert_week", "rightsizing", "idle")


def _core(text: str) -> str:
    """비교용: 괄호 영어를 떼고, 공백·물음표·흔한 꼬리("는?", "알려줘")를 뺀 한국어."""
    # 공백을 먼저 하나로 줄인다 -- 끝에 붙는 `\s*…$` 꼴은 공백 덩어리의 자리마다 끝까지 훑어 제곱 시간이라, 공백 1,600칸
    # 문장에 칩 후보 수(약 150)만큼 불려 한 요청이 수십~수백 초 걸렸다(#1004 4회차 QA). 결과는 공백을 모두 지우므로 같다.
    # Whitespace runs are squeezed first: the trailing `\s*…$` patterns are quadratic over a run, and with ~150 chip
    # candidates a 1,600-space request took minutes. All whitespace is removed at the end, so the result is the same.
    text = " ".join((text or "").split())
    ko = re.sub(r"\s*\([^)]*\)\s*$", "", text).lower()
    ko = re.sub(r"(?:은|는|이|가)?\s*\??\s*$|알려\s*줘|보여\s*줘", "", ko)
    return re.sub(r"[\s?.!]", "", ko)


def _same(a: str, b: str) -> bool:
    ca, cb = _core(a), _core(b)
    return bool(ca and cb) and (ca == cb or (len(ca) > 6 and ca in cb) or (len(cb) > 6 and cb in ca))


def offer(out: Dict[str, Any], questions: Sequence[str], cap: int,
          sizer, asked: str = "", most: int = MAX, pad: bool = True) -> Dict[str, Any]:
    """남는 자리만큼만 붙인다. **행보다 뒤다** -- 자리가 모자라면 제안을
    버리지 행을 버리지 않는다.

    Args:
        out: 이미 상한에 맞춰진 답. 제자리에서 고친다.
        questions: 붙일 후보.
        cap: 이 답의 글자 상한.
        sizer: 크기를 재는 함수(서버의 wire_len).
        most: 붙일 질문 수 상한(기본 MAX). / At most this many questions (default MAX).
        pad: 셋이 안 될 때 PAD(용량·개선 항목 …)로 채울지. 알림 답은 채우지 않는다 -- CRITICAL 알림 표 밑에
            "클러스터별 용량 남은 기간은?" 이 붙었다(#413). / Whether to fill up to three from PAD (capacity,
            improvements …). Alert answers do not: a CRITICAL alert table was followed by a capacity question (#413).

    Returns:
        같은 `out`.
    """
    if not cap:
        return out
    if not questions and not wants_korean(asked):
        return out
    # 겹치지 않게: 같은 질문, 방금 물은 질문은 뺀다. 셋이 안 되면 PAD 로 채운다.
    pool: List[str] = []
    for q in list(questions) + ([NEXT_TEXT[k] for k in PAD] if pad else []):
        if q and not _same(q, asked) and not any(_same(q, p) for p in pool):
            pool.append(q)
    questions = pool
    room = cap - sizer(out)
    # 앞에서부터 들어가는 것만 고른다. 예전에는 뒤에서부터 버려, 첫 질문이 길면(1위
    # 대상 이름이 긴 "…의 지난 24시간 … 추이는?") 짧은 둘째 질문도 함께 빠졌다
    # (2026-10-12 캡처 3번, 남은 자리 95자).
    picked: List[str] = []
    for q in questions:
        # most: 보통 MAX(3). 플릿 상태 답은 상태 주의 객체를 모두 권해야 해서 더 받는다(159 11-11, 관리자) -- 자리(room)는 그대로 본다.
        # most: usually MAX (3). The fleet health answer offers every not-GREEN object (159, 11-11; admin); room still applies.
        if len(picked) >= most:
            break
        if sizer({"next": picked + [q]}) - 2 <= room:
            picked.append(q)
    if picked:
        out["next"] = picked
    return out
