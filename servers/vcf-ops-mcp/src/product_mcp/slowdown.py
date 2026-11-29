""""db-01 이 어제 15시부터 느려졌어" -- 한 대상의 지표가 T 전후로 달라졌는지 (관리자, 이슈 #98 1단계, 2026-10-27).
"db-01 has been slow since 15:00 yesterday" -- which of one object's metrics changed around T (admin, #98 stage 1).

세 입구 / three entrances:
  1. 시점이 문장에 있다 ("어제 15시부터", "10월 19일부터", "2시간 전부터") -> T 전후 비교.
     The onset is in the sentence -> compare before/after T.
  2. "언제부터인지 모르겠어" -> 지난 30일에서 변화점을 찾는다(없으면 90일을 권한다).
     Does not know when -> change-point search over 30 days (offer 90 on miss).
  3. 시점이 없다 -> 되묻는다(도구 호출 없음). / No onset -> ask back, no API call.

기준선은 T 이전 14일의 (평일/휴일)×시 프로파일(baseline.py). 지표는 종류마다 고정 목록(VM·호스트) --
이름은 랩 ops-probe 로 확정할 것이며, 없는 키는 "읽지 못함" 으로 남는다. 한 호출: stats/query 에
키 전부를 실어 한 번에 받는다. 원인 판정(어느 층인가)은 게이트웨이 vmslow 몫이고 여기는 Operations 가
아는 것만 말한다.
Baseline: the 14 days before T as a (workday/holiday)×hour profile (baseline.py). The metric list is fixed
per kind (VM, host) -- names to be confirmed with the lab's ops-probe; a missing key stays "not read".
One call: every key in one stats/query. Which layer is at fault is the gateway's (vmslow) job; this
says only what Operations knows.
"""
from __future__ import annotations

import datetime as _dt
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from . import baseline as B
from . import slowchart, suspect
from .timeofday import KST

# (statKey, 표 이름, 단위, 높을수록 나쁨) -- 키 이름은 vROps/VCF Operations 9.x 의 VMware 어댑터 관례.
# (statKey, label, unit, higher-is-worse) -- key names follow the VMware adapter convention; confirm with ops-probe.
VM_KEYS: List[Tuple[str, str, str, bool]] = [
    ("cpu|readyPct", "CPU ready", "%", True),
    ("cpu|costopPct", "CPU co-stop", "%", True),
    ("cpu|usage_average", "CPU 사용률", "%", True),
    ("mem|vmmemctl_average", "메모리 ballooning", "KB", True),
    ("mem|swapped_average", "메모리 swapped", "KB", True),
    ("mem|usage_average", "메모리 사용률", "%", True),
    ("virtualDisk|totalReadLatency_average", "디스크 읽기 지연", "ms", True),
    ("virtualDisk|totalWriteLatency_average", "디스크 쓰기 지연", "ms", True),
    ("virtualDisk|numberReadAveraged_average", "디스크 읽기 IOPS", "IOPS", False),
    ("virtualDisk|numberWriteAveraged_average", "디스크 쓰기 IOPS", "IOPS", False),
    ("net|received_average", "네트워크 수신(rx)", "KBps", False),
    ("net|transmitted_average", "네트워크 송신(tx)", "KBps", False),
    ("net|droppedRx_summation", "네트워크 수신 드롭", "개", True),
    ("net|droppedTx_summation", "네트워크 송신 드롭", "개", True),
]
HOST_KEYS: List[Tuple[str, str, str, bool]] = [
    ("cpu|usage_average", "CPU 사용률", "%", True),
    ("cpu|readyPct", "CPU ready", "%", True),
    ("mem|usage_average", "메모리 사용률", "%", True),
    ("mem|swapused_average", "메모리 swap 사용", "KB", True),
    ("datastore|totalReadLatency_average", "데이터스토어 읽기 지연", "ms", True),
    ("datastore|totalWriteLatency_average", "데이터스토어 쓰기 지연", "ms", True),
    ("net|usage_average", "네트워크 사용", "KBps", False),
    ("net|droppedRx_summation", "네트워크 수신 드롭", "개", True),
    ("net|droppedTx_summation", "네트워크 송신 드롭", "개", True),
]
KEYS_BY_KIND = {"VirtualMachine": VM_KEYS, "HostSystem": HOST_KEYS}
# 단위별 σ 바닥(baseline.sigma_floor). 소수 둘째 자리에서 평평한 메모리 사용률·CPU ready 가 실환경에 흔해, σ=0 이면
# 0.05 %p 차이도 "달라짐" 이 되었다(#389). 이 눈금 아래의 차이는 그 단위에서 변화로 치지 않는다.
# Per-unit sd floor for baseline.sigma_floor: memory % and CPU ready flat to two decimals are common, and with sd 0 a
# 0.05-point difference was "changed" (#389). A difference under this tick is no change in that unit.
UNIT_FLOOR: Dict[str, float] = {"%": 1.0, "ms": 1.0, "IOPS": 1.0, "개": 1.0, "KB": 1024.0, "KBps": 10.0}


def unit_floor(unit: str) -> float:
    return UNIT_FLOOR.get(unit, 0.0)
# 위 키 가운데 158·159(Operations 9.1.1)의 statkeys 에 없는 열 개와, 그 랩에 있는 이름(#336, B 가 statkeys 를 직접 읽음;
# 관리자가 159 로 교차 확인 — VM 6종·호스트 4종). 두 이름을 한 호출의 statKey 목록에 함께 넣고, 돌아온 값은 위 표의
# 이름으로 접는다 — 표·층·그래프 코드는 위 이름만 안다. 다른 Operations 판은 미확인이라 둘 다 묻는다.
# Ten of the keys above are absent from the lab's 9.1.1 statkeys (#336); these are the names it has. Both go in the
# one stats call and the answer is folded onto the primary name, which is all the table/layer/chart code knows.
ALT_KEYS: Dict[str, Tuple[str, ...]] = {
    "mem|vmmemctl_average": ("mem|vmmemctl_average_KB", "mem|balloon_average"),
    "virtualDisk|totalReadLatency_average": ("virtualDisk:Aggregate of all instances|totalReadLatency_average",
                                             "storage|totalReadLatency_average"),
    "virtualDisk|totalWriteLatency_average": ("virtualDisk:Aggregate of all instances|totalWriteLatency_average",
                                              "storage|totalWriteLatency_average"),
    "virtualDisk|numberReadAveraged_average": ("virtualDisk:Aggregate of all instances|numberReadAveraged_average",),
    "virtualDisk|numberWriteAveraged_average": ("virtualDisk:Aggregate of all instances|numberWriteAveraged_average",),
    "net|droppedRx_summation": ("net:Aggregate of all instances|droppedRx_summation", "net|droppedRx"),
    # 같은 단위의 이름만 접는다: cpu|ready_summation(ms)·mem|swapinRate_average(KBps) 는 표의 단위(%·KB)와 달라 라벨이
    # 틀린다(QA 11-07) -- 그 둘은 그대로 "읽지 못함" 으로 남는다(#358 문구).
    # Only same-unit names fold: cpu|ready_summation (ms) and mem|swapinRate_average (KBps) would mislabel the table's
    # % and KB (QA 11-07); those stay "not read" (#358 wording).
    # mem|swapout_average(구간에 스왑아웃된 양)는 swapused(지금 스왑에 있는 양)와 같은 물건이 아니다(A 리뷰 #368) -- 접지 않는다.
    # swapout (amount swapped out in the interval) is not swapused (amount now in swap) (A's review on #368): no fold.
    "datastore|totalReadLatency_average": ("datastore:Aggregate of all instances|totalReadLatency_average",
                                           "disk:Aggregate of all instances|totalReadLatency_average"),
    "datastore|totalWriteLatency_average": ("datastore:Aggregate of all instances|totalWriteLatency_average",
                                            "disk:Aggregate of all instances|totalWriteLatency_average"),
}

_SLOW = re.compile(r"느려|느림|느린|성능\s*(저하|이슈|문제)|응답이?\s*(늦|느|없)|지연이?\s*(심|커|늘)|slow|sluggish|lag", re.I)
_CHANGED = re.compile(r"달라진|바뀐|변한|변화한|변화된|뭐가\s*변|what\s+changed", re.I)
_RANKED = re.compile(r"가장|제일|상위|하위|top|bottom|순위|rank|목록|리스트|\d+\s*(개|대)\b", re.I)
_FIND_WHEN = re.compile(r"(언제부터|시점|변화점|언제\s*느려|언제\s*달라)", re.I)
_AGO = re.compile(r"(\d+)\s*(일|시간|분)\s*전\s*(부터|이후)")
# 이 길도 기간 읽기도 못 읽는 시점: "N년 전부터". ops_query 는 문 앞에서 거절하고 ops_get_metric 은 말한 시점을 버리고 30일을
# 찾았다(#767 O-50). 이 꼴만 같은 거절로 맞춘다 -- 처음에는 못 읽은 기간 말 전부에 그 판정을 걸었더니 main 이 30일 탐색으로 답하던
# "1주 전부터"·"2주 전부터"·"2주전부터" 까지 거절이 됐다(리뷰 R809-4: main 보다 나쁜 답).
# An onset neither this route nor the period reader reads: "N년 전부터". ops_query refuses at its door and ops_get_metric
# dropped the onset and searched 30 days (#767 O-50). Only this shape is given the same refusal: applied to every unread
# period phrase, it also refused "1주 전부터", "2주 전부터" and "2주전부터", which main answers with the 30-day search
# (review R809-4: a worse answer than main's).
_YEARS_AGO = re.compile(r"\d+\s*년\s*전\s*(?:부터|이후)")
# An object name has a digit, a hyphen or a dot ("db-01", "esx08", "ks-vcs9-mgmt.rainbow.lab"); a bare word
# ("GPU", "vMotion") is a subject, not a target -- "GPU 사용률은 낮은데 작업이 느린 이유" is the GPU route's.
_TOKEN = re.compile(r"(?<![A-Za-z0-9_.\-])[A-Za-z0-9][A-Za-z0-9_.\-]{2,}")


def _object_tokens(text: str) -> List[str]:
    """이름처럼 보이는 토큰: 글자가 있고 숫자·하이픈·점이 있다("261018-esx09-vcf911-esx-02a" 도).
    Tokens that look like object names: a letter plus a digit, hyphen or dot (also "261018-esx09-…")."""
    out = []
    for m in _TOKEN.finditer(text or ""):
        tok = m.group(0)
        if re.search(r"[A-Za-z]", tok) and re.search(r"[0-9.\-]", tok) \
                and not re.fullmatch(r"(am|pm|kst|utc|vm|cpu|iops|top|slow)", tok, re.I):
            out.append(tok)
    return out
MONTH_MS = 30 * 86400000
QUARTER_MS = 90 * 86400000


def asks(request: str, name: str = "") -> bool:
    """대상 하나 + "느려졌어"(또는 "T 이후로 달라진 지표")인가. 순위·목록 문장은 아니다.
    One target + "is slow" (or "what changed since T"); never a ranking or list sentence."""
    text = request or ""
    if _RANKED.search(text):
        return False
    if not (name or _object_tokens(text)):
        return False
    if _SLOW.search(text):
        return True
    # "db-01 에 문제가 있는 것 같아": 짐작도 느려짐 분석(suspect.py, 2026-10-30) -- 시점이 없으면 30일 탐색.
    # A hunch is a slowdown question too (suspect.py): with no onset it goes to the 30-day search.
    if suspect.asks_trouble(text):
        return True
    # "db-01 변화 시점 그래프 보여줘": 그래프 칩(slowchart.py, 2026-10-30) -- 변화점 탐색을 다시 해 그래프만 낸다.
    # The chart chip (slowchart.py): redo the onset search and answer with the chart only.
    if slowchart.asks_chart_only(text):
        return True
    return bool(_CHANGED.search(text) and (B.onset_in(text) or _FIND_WHEN.search(text)))


def name_fits(target: str, name: str) -> bool:
    """물은 이름이 고른 객체의 이름인가: 같거나, 객체 이름의 첫 라벨(FQDN 의 호스트 부분)과 같을 때만. 부분 문자열은 아니다 --
    "esx1" 이 esx10.rainbow.lab 에 붙어 다른 호스트의 값으로 답했다(관리자 QA #430, 11-10; 느려짐·히트맵도 같은 검사).
    Does the asked name denote the picked object: equal, or equal to the object's first label (the host part of an
    FQDN). Never a substring: "esx1" matched esx10.rainbow.lab and answered with another host (admin QA on #430)."""
    t, n = (target or "").strip().lower(), (name or "").strip().lower()
    if not t or not n:
        return False
    return t == n or n.startswith(t + ".")


def not_named(target: str, picked: Dict[str, Any], kinds: str = "VM·호스트") -> Dict[str, Any]:
    """고른 것이 물은 이름이 아닐 때 네 호출부가 같이 내는 not_found. 이름 조회가 잘렸으면(`lookup_cut`) "0개" 라고 하지 않고 읽은 것
    안에서라고 한다 -- 지표 경로만 그렇게 말하고 느려짐·히트맵·드롭은 잘린 목록에서도 "0개" 라고 했다(리뷰 650-1).
    The not_found the four callers give when the pick is not the asked name. A cut lookup (`lookup_cut`) is never "0";
    only the metric path said so, slowdown / heatmap / drops said "0" on a cut list too (review 650-1)."""
    cut = picked.get("lookup_cut")
    m = re.fullmatch(r"(\d+) of (\d+)", str((cut or {}).get("showing") or ""))
    none = (f"읽은 후보 {m.group(1)}개(전체 {m.group(2)}개) 안에는 '{target}' 이름의 {kinds} 없음" if m
            else f"읽은 후보 일부(목록이 잘림) 안에는 '{target}' 이름의 {kinds} 없음" if cut
            else f"'{target}' 이름의 {kinds} 0개")
    return {"error": "not_found",
            "detail": f"{none}(closest: {picked.get('name')}, {picked.get('kind')}).",
            "next_step": "정확한 대상 이름으로 다시 물어봐 달라고 안내."}


def named(target: str, picked: Dict[str, Any]) -> bool:
    """고른 객체를 물은 이름의 답으로 내도 되는가: 이름이 맞거나(name_fits), 친 조각으로 시작하는 후보가 하나뿐이라
    _perf_resource 가 그것을 골랐을 때(`start_of`, #638 되묻기 -- 답 첫 줄이 그렇다고 밝힌다).
    May the pick answer for the asked name: it fits (name_fits), or it was the one candidate starting with what was
    typed (`start_of`, #638 ask-back), which line one of the answer then states."""
    if name_fits(target, picked.get("name") or ""):
        return True
    start = str(picked.get("start_of") or "").strip().lower()
    return bool(start) and start == (target or "").strip().lower() \
        and str(picked.get("name") or "").lower().startswith(start)


# 종류 -> (이름, "은/는" 붙인 이름, "이/가" 붙인 이름) -- 답 첫 줄의 종류 안내에 쓴다. 고른 쪽은 넷 다, 말한 쪽은 VM·호스트만
# (tools._stated_kind). 클러스터·데이터스토어가 없을 때 "ks-mgmt-cl01 호스트 CPU 히트맵" 은 클러스터의 표를 클러스터라는 말
# 없이 냈다(리뷰 636b-2).
# kind -> (label, label + topic particle, label + subject particle) for the kind remark. All four can be the picked
# side; only VM / host the stated side. Without cluster and datastore here, "ks-mgmt-cl01 호스트 CPU 히트맵" gave the
# cluster's table with the word cluster nowhere (review 636b-2).
_KIND_KO = {"VirtualMachine": ("VM", "VM 은", "VM 이"), "HostSystem": ("호스트", "호스트는", "호스트가"),
            "ClusterComputeResource": ("클러스터", "클러스터는", "클러스터가"),
            "Datastore": ("데이터스토어", "데이터스토어는", "데이터스토어가")}
_STATED = ("VirtualMachine", "HostSystem")


def kind_label(kind: Optional[str]) -> str:
    return _KIND_KO[kind][0] if kind in _KIND_KO else str(kind or "")


def none_of_kind(target: str, picked: Dict[str, Any]) -> str:
    """"'esx08' 이름의 VM 은 없어" -- 후보 목록이 잘렸으면 "읽은 [VM ]후보 100개(전체 132개) 안에는 'esx08' 이름의 VM 이 없어".
    잘린 목록에서 "없다" 고 단정하지 않는다(리뷰 636b-1); 수는 Operations 답의 `showing` 그대로이고, 읽지 못하면 수 없이 말한다.
    "no VM named esx08", or, when the candidate list was cut, "none among the 100 (of 132) read": no flat "none" from a
    cut list (review 636b-1). The counts are the `showing` of the lookup as it came; unparsable, they are left out."""
    stated = picked.get("stated_kind")
    cut = picked.get("candidates_cut")
    if not cut:
        return f"'{target}' 이름의 {_KIND_KO[stated][1]} 없어"
    of_kind = f"{_KIND_KO[cut['kind']][0]} " if cut.get("kind") in _KIND_KO else ""
    m = re.fullmatch(r"(\d+) of (\d+)", str(cut.get("showing") or ""))
    read = f"읽은 {of_kind}후보 {m.group(1)}개(전체 {m.group(2)}개)" if m else f"읽은 {of_kind}후보 일부(목록이 잘림)"
    return f"{read} 안에는 '{target}' 이름의 {_KIND_KO[stated][2]} 없어"


def kind_note(target: str, picked: Dict[str, Any]) -> str:
    """"esx08 VM 어제 15시부터 느려졌어" 인데 esx08 이라는 VM 은 없고 호스트만 있을 때 답 첫 줄에 둘 한 줄, 아니면 "".
    호스트 값을 답하면서 호스트라는 말이 답 글에 없었다(used.resolved_kind 에만) -- VM 이라고 물은 사람은 VM 의 표로 읽는다
    (리뷰 636-2). 느려짐·히트맵·패킷 드롭이 같이 쓴다.
    The line that opens an answer when the sentence said "VM" and only a host carries the name, else "". The host's
    values went out with the word host nowhere in the text (only in used.resolved_kind), so someone who asked about
    a VM read a VM's table (review 636-2). Shared by slowdown, heatmap and packet drops."""
    if picked.get("start_of"):
        # 친 조각으로 시작하는 후보 하나의 값: 그 줄이 온전한 이름과 종류를 밝히므로 종류 줄은 따로 두지 않는다(한 줄).
        # The one candidate starting with what was typed: that line names the full name and kind, so no second line.
        from . import namepick              # namepick imports this module; resolve at call time
        return namepick.start_note(target, picked, picked.get("lookup_cut"))
    stated, kind = picked.get("stated_kind"), picked.get("kind")
    if stated not in _STATED or kind not in _KIND_KO or stated == kind:
        return ""
    return f"{none_of_kind(target, picked)} {_KIND_KO[kind][0]} {picked.get('name')} 의 값입니다."


def note_cost(note: str, fields: int = 1) -> int:
    """그 줄이 답에서 차지하는 길이(wire_len 기준) -- 본문을 그만큼 작은 상한에 맞춘 뒤 줄을 붙인다(규칙 5).
    What the line costs on the wire: the body is fitted to a cap that much smaller before the line goes on (rule 5)."""
    if not note:
        return 0
    from .tools import wire_len              # tools imports this module; resolve at call time
    return fields * (wire_len({"r": note + "\n\n"}) - wire_len({"r": ""}))


def noted(out: Dict[str, Any], note: str, cap: Optional[int] = None) -> Dict[str, Any]:
    """답 글(reply, 없으면 suggested_reply) 앞에 그 줄을 둔다. 글이 없는 답(오류)은 그대로. 패킷 드롭의 판정 답은 이것을
    쓰지 않는다 -- 그 답은 줄을 판정 문장 안에 넣는다(netdrop.answer, 리뷰 636b-3).
    Put the line before the answer text (reply, else suggested_reply); an answer without text (an error) is returned
    as it is. Not used for the packet-drop verdict answer, which carries the line inside its verdict sentence."""
    if not note or not isinstance(out, dict):
        return out
    for field in ("reply", "suggested_reply"):
        if isinstance(out.get(field), str) and out[field]:
            out[field] = note + "\n\n" + out[field]
            break
    # 느려짐 답의 사다리는 data 를 빼는 데서 끝난다 -- 표가 더 줄지 않는 답(달라진 지표 행은 빼지 않는다)은 줄만큼 작은 상한에도
    # 그대로라, 상한 1,500 에 1,481 로 들어가던 답이 줄이 붙어 1,547 이 됐다. 그때는 모델에게 주는 긴 안내(note)를 히트맵의 마지막
    # 단과 같은 짧은 말로 바꾼다: 답 글·칩은 그대로 두고 상한을 지킨다.
    # The slowdown ladder ends at dropping `data`: an answer whose table will not shrink further (changed rows are
    # never dropped) stays as it is under the smaller cap, so one that fitted 1,500 at 1,481 went out at 1,547 with the
    # line on. Then the long instruction to the model (`note`) becomes the short one the heatmap's last rung uses: the
    # text and the chips stay and the cap holds.
    # 칩은 여기서 덜지 않는다 -- 이 함수는 지표 길(tools._kind_noted)도 쓰고, 느려짐 답은 _finish 가 줄만큼 작은 상한으로 이미 맞췄다.
    # No chip is shed here: the metric route calls this too, and a slowdown answer was fitted by _finish already, to a
    # cap smaller by the line.
    if cap is not None:
        tighten(out, cap, chips=False)
    return out


SHORT_NOTE = "Print `reply` as is."


def tighten(out: Dict[str, Any], cap: int, chips: bool = True) -> Dict[str, Any]:
    """느려짐 답의 마지막 단들 -- 상한을 넘는 동안 data, 긴 안내(note), 칩(뒤에서부터) 순으로 덜어 낸다. 답 글은 자르지 않는다
    (그래서 이름이 아주 길어 글만으로 상한을 넘는 답은 칩 없이 상한을 조금 넘을 수 있다 -- 알려진 한계).
    상한 1,000(4k 프로파일)에서 "db-01 어제 15시부터 느려졌어" 가 1,174자, "db-01 네트워크 문제로 느려진 거 같아" 가 1,209자로
    나갔다(#699 QA 1회차): 사다리가 data 를 빼는 데서 끝났고, 안내를 줄이는 단은 앞에 붙일 줄이 있을 때만 돌았다.
    칩은 뒤의 것부터 뺀다 -- 앞의 칩이 답 글이 가리키는 다음 걸음이다("chart did not fit" 의 그래프 칩).
    The last rungs of a slowdown answer: while over the cap, `data`, then the long instruction (`note`), then the
    chips from the end. The text is never cut. At cap 1,000 (the 4k profile) two answers went out at 1,174 and 1,209:
    the ladder ended at dropping `data`, and the note rung ran only when a line was put before the text. The chips go
    from the end -- the first ones are the next step the text points at (the chart chip of "chart did not fit")."""
    from .tools import wire_len              # tools imports this module; resolve at call time
    if wire_len(out) > cap:
        out.pop("data", None)
    if wire_len(out) > cap and out.get("note") and len(out["note"]) > len(SHORT_NOTE):
        out["note"] = SHORT_NOTE
    left = out.get("next") if chips else None
    while wire_len(out) > cap and isinstance(left, list) and left:
        left.pop()
        if not left:
            out.pop("next", None)
    return out


def shed_rows(out: Dict[str, Any], reply, k: int, floor: int, cap: int) -> None:
    """(_finish 가 그래프·칩을 붙인 뒤에 부른다 -- 그 전에 재면 꼬리가 앞에 넣는 칩과 문구를 못 본다.) 가장 가벼운 꼴(data 없음, 짧은 안내, 첫 칩 하나)로도 상한을 넘으면 "평소 범위" 행을 더 줄인다 -- floor 아래로는 안 간다.
    _rows_that_fit 은 글 길이를 상한에서 300자 남기고 재는데, 이름이 길면(글에 두세 번 들어간다) 그 여유로 모자라 칩이 전부 빠지고도
    1,047자가 나갔다(QA 2회차 A-1). 행을 줄이면 "표시 k/n -- 나머지는 평소 범위" 가 그 사실을 말하고, 답 글이 가리키는 첫 칩이
    남는다. 가벼운 꼴이 들어가는 답은 건드리지 않는다.
    When even the lightest shape (no data, the short note, the first chip only) is over the cap, more of the "within
    baseline" rows go, never below floor. _rows_that_fit measures the text with a 300-character margin; a long name
    (it stands in the text two or three times) used that up and the answer left at 1,047 with every chip gone (QA
    round 2). With fewer rows the "shown k/n" line says so and the chip the text points at stays. An answer whose
    lightest shape fits is not touched."""
    from .tools import wire_len              # tools imports this module; resolve at call time

    # 꼬리(_finish)가 글에 한 일은 판정 줄의 "붙입니다" 를 칩 안내로 바꾼 것뿐일 때만 글을 다시 짓는다 -- 그래프가 글에 들어갔으면
    # (그때는 상한 안이다) 건드리지 않는다. / The text is rebuilt only when all the tail did to it was the verdict
    # line's swap to the chip wording; with a chart in it (then it fits) it is left alone.
    swapped = suspect.WEEK_CHIP in (out.get("reply") or "")

    def text(rows_shown: int) -> str:
        made = reply(rows_shown)
        return made.replace(suspect.WEEK_ATTACHED, suspect.WEEK_CHIP) if swapped else made

    def lightest() -> int:
        light = {key: value for key, value in out.items() if key != "data"}
        if len(light.get("note") or "") > len(SHORT_NOTE):
            light["note"] = SHORT_NOTE
        if light.get("next"):
            light["next"] = light["next"][:1]
        return wire_len(light)
    while k > floor and out.get("reply") == text(k) and lightest() > cap:
        k -= 1
        out["reply"] = text(k)


def target_of(request: str, name: str) -> str:
    """name 인자, 아니면 문장의 첫 객체 이름 토큰(날짜·시간은 아님).
    The name argument, else the first object-like token in the sentence (not a date or a clock)."""
    if name:
        return name.strip()
    toks = _object_tokens(request)
    return toks[0] if toks else ""


def onset_ms(svc, request: str, now_ms: int) -> Optional[int]:
    """문장의 시점 T(ms). "N일/시간 전부터" 는 여기서, 나머지는 _parse_time_range 의 시작점.
    The onset T in ms: "N days/hours ago" here, everything else from _parse_time_range's start."""
    m = _AGO.search(request or "")
    if m:
        n, unit = int(m.group(1)), m.group(2)
        return now_ms - n * {"일": 86400000, "시간": 3600000, "분": 60000}[unit]
    if not B.onset_in(request):
        return None
    span = svc._parse_time_range(request, now_ms=now_ms)
    return span[0] if span else None


def kst(ms: int) -> str:
    return _dt.datetime.fromtimestamp(ms / 1000.0, KST).strftime("%m-%d %H:%M")


async def answer(svc, request: str, name: str, budget: Optional[int]) -> Dict[str, Any]:
    cap = budget or svc.config.max_response_chars
    now = int(time.time() * 1000)
    target = target_of(request, name)
    if not target:
        return _ask_back(cap, "", request)
    t_ms = onset_ms(svc, request, now)
    if t_ms is not None and not svc._FIRST_MS <= t_ms <= svc._LAST_MS:
        # "N일 전부터" 는 기간 읽기가 아니라 여기(_AGO)서 읽어 #712 의 달력 밖 검사를 지나지 않았다: "esx08 9999999999999999999일
        # 전부터 느려졌어" 가 OverflowError "timestamp out of range for platform time_t" 로 도구를 빠져나가 그 문구가 답이 됐다
        # (#767 O-41). 날짜가 담지 못하는 시점은 못 읽었다고, 기간 거절과 같은 말로 답한다. 숫자는 통째로 되풀이하지 않는다(#699).
        # "N일 전부터" is read here (_AGO), not by the period reader, so the off-calendar check of #712 never saw
        # it: "esx08 9999999999999999999일 전부터 느려졌어" left the tool as OverflowError "timestamp out of range for
        # platform time_t" and the caller read that as the answer (#767 O-41). An onset no date holds is said to be
        # unread, in the words the period refusal uses; the digits are not echoed back whole (#699).
        ago = _AGO.search(request or "")
        said = ago.group(0) if ago else "시점"
        said = said if len(said) <= 30 else f"{said[:12]}…{said[-8:]}"
        return svc._cannot_answer(
            f"onset {said!r} does not fit a date; refusing to fall back to a default period.",
            f"'{said}' 부분을 3일 전부터, 어제 오후 6시부터, 9월 21일부터 같은 형식으로 바꿔 다시 물어봐 주세요.")
    if t_ms is None:
        # 시점을 못 읽은 까닭이 날짜에 담기지 않는 기간이면("esx08 지난 ９９９９９９９일 느려졌어") 그렇다고 답한다 -- ops_query 는
        # `_unread_time` 이 먼저 막지만 ops_get_metric·ops_top_n 에서는 이 길이 먼저라, 말한 기간을 버리고 30일 탐색으로 답했다
        # (리뷰 R806-2: 못 읽은 기간은 말하지 않은 기간이 아니다).
        # No onset because the period said fits no date ("esx08 지난 ９９９９９９９일 느려졌어"): said so. ops_query is
        # stopped by `_unread_time` first, but on ops_get_metric / ops_top_n this route runs first and answered the
        # 30-day search, dropping the period said (review R806-2: a period not read is not a period not given).
        off = svc._off_calendar(request, now)
        if off is not None:
            return svc._cannot_answer(
                f"period {off!r} starts before 1970 or does not fit a date; refusing to fall back to a default period.",
                f"'{off}' 부분을 3일 전부터, 어제 오후 6시부터, 9월 21일부터 같은 형식으로 바꿔 다시 물어봐 주세요.")
        # "esx08 5년 전부터 느려졌어": 두 도구가 같은 거절(_YEARS_AGO 의 주석). / The same refusal on both tools (see _YEARS_AGO).
        if _YEARS_AGO.search(request or ""):
            unread = svc._unread_time(request, name=name)
            if unread is not None:
                return unread
    chart_only = slowchart.asks_chart_only(request)
    if not chart_only:
        slowchart.forget_aside()          # a new analysis: the previous target's set-aside points are gone (QA A-1)
    # 의심 층("네트워크 문제로 느려진 것 같아")이나 짐작("문제가 있는 것 같아")이 있으면 되묻지 않고 30일을 찾는다.
    # With a suspected layer or a hunch, no asking back: the 30-day search runs (admin, 2026-10-30).
    layer = suspect.layer_of(request)
    if (t_ms is None and not chart_only and not B.knows_not_when(request) and not _FIND_WHEN.search(request or "")
            and not layer and not suspect.asks_trouble(request)):
        return _ask_back(cap, target, request)
    # 되묻기 후보는 이 비교를 할 수 있는 종류(VM·호스트)만 -- 데이터스토어를 고르라고 내놓으면 그 칩은 거절로 끝난다(#638).
    # Ask-back candidates are the kinds this comparison runs for (VM, host): a datastore offered ends in a refusal (#638).
    picked = await svc._perf_resource(target, request, named_only=True, answerable=tuple(KEYS_BY_KIND), cap=cap)
    if picked.get("error"):
        return picked
    if not named(target, picked):
        # _perf_resource accepts a performance-bearing object whose name merely overlaps (the metric
        # path's choice); a 14-day comparison of the wrong object is a quietly wrong table, so here the
        # name has to be what was asked (name_fits: equal or the FQDN's host label, never a substring).
        return not_named(target, picked)
    keys = KEYS_BY_KIND.get(picked["kind"] or "")
    if not keys:
        return svc._cannot_answer(
            f"no metric set for kind {picked['kind']!r}",
            f"'{picked['name']}' 은(는) {picked['kind']} 종류라 이 비교(VM·호스트 지표 세트)를 하지 않습니다.",
            prefix=False)
    note = kind_note(target, picked)
    body_cap = cap - note_cost(note)
    if t_ms is None:
        return noted(await _find_onset(svc, request, picked, keys, now, body_cap, chart_only, layer), note, cap)
    return noted(await _compare_at(svc, request, picked, keys, t_ms, now, body_cap, chart_only, layer), note, cap)


def _ask_back(cap: int, target: str, request: str) -> Dict[str, Any]:
    who = f"{target} 이(가) " if target else ""
    return {"ok": True, "status": 200, "data": [], "error": "onset_unknown",
            "suggested_reply": (f"{who}언제부터 느려졌나요? 그 시점 이전 14일을 기준선으로 비교합니다. "
                                "예: \"어제 15시부터\", \"2시간 전부터\", \"10월 19일부터\". "
                                "모르면 \"언제부터인지 모르겠어\" 라고 해 주세요 -- 지난 30일에서 변화 시점을 찾습니다."),
            "note": "Reply with `suggested_reply` only; the next sentence is a NEW tool call.",
            "next": [f"{target} 1시간 전부터 느려" if target else "1시간 전부터",
                     f"{target} 오늘 아침부터 느려" if target else "오늘 아침부터",
                     f"{target} 언제부터 느려졌는지 모르겠어" if target else "언제부터인지 모르겠어"],
            "used": {"source": "follow-up"}}


async def _series(svc, rid: str, keys, begin: int, end: int, hours: int, minutes: int = 0) -> Dict[str, List[B.Point]]:
    """한 호출로 키 전부의 시간 롤업; minutes 를 주면 분 롤업(T ±2시간 그래프, slowchart.py).
    Every key's hourly roll-up in one call; with `minutes`, a minute roll-up (the T ±2h chart, slowchart.py)."""
    interval = ({"intervalType": "MINUTES", "intervalQuantifier": minutes} if minutes
                else {"intervalType": "HOURS", "intervalQuantifier": hours})
    primary = [k for k, *_ in keys]
    asked = list(primary)
    for k in primary:
        asked += [alt for alt in ALT_KEYS.get(k, ()) if alt not in asked]
    out = await svc.invoke_api(
        "post_suite_api_api_resources_stats_query",
        body={"resourceId": [rid], "statKey": asked, "begin": begin, "end": end,
              "rollUpType": "AVG", **interval},
        budget=4_000_000)
    # 돌아온 대체 이름은 표의 이름으로 접는다(순서대로 첫 것만 -- 둘이 다 오면 표 이름이 이긴다).
    # Fold an alternate name onto its primary (first one wins; the primary wins over any alternate).
    fold = {alt: k for k in primary for alt in ALT_KEYS.get(k, ())}
    alt_got: Dict[str, List[Tuple[int, float]]] = {}      # 대체 이름의 값 -- 표 이름이 없을 때만 쓴다 / used only without the primary
    alt_name: Dict[str, str] = {}                         # 표 이름 -> 그 값을 준 대체 이름 / primary -> the alternate that answered
    got: Dict[str, List[B.Point]] = {}
    data = out.get("data") if isinstance(out, dict) else None
    if not isinstance(data, dict) or not data.get("values"):
        # An empty roll-up looked like "no change point" / "no chart" with nothing in the journal
        # (159, 2026-10-30): say what the API answered, minutes or hours.
        from .tools import log
        log.info("slowdown stats/query %s %s: no values (%s)", rid,
                 f"{minutes}min" if minutes else f"{hours}h",
                 (out.get("error") or out.get("detail") or out.get("status")) if isinstance(out, dict) else type(out).__name__)
    for v in (data.get("values") or []) if isinstance(data, dict) else []:
        for s in ((v.get("stat-list") or {}).get("stat") or []):
            key = ((s.get("statKey") or {}).get("key")) or ""
            pts = [(int(t), float(x)) for t, x in zip(s.get("timestamps") or [], s.get("data") or [])
                   if isinstance(t, (int, float)) and isinstance(x, (int, float))]
            # 대체 이름은 따로 모은다 -- 표 이름 자리에 먼저 넣어 두면 뒤에 온 표 이름의 값이 이어 붙어 한 계열에 두 이름의
            # 값이 섞인다(A 리뷰 #368: stat 순서는 API 가 정한다). 대체끼리는 먼저 온 것.
            # Alternates are collected apart: put in the primary's slot first, a later primary would be appended onto
            # them and mix two series (A's review on #368). Among alternates the first wins.
            if key in fold:
                if pts and fold[key] not in alt_got:
                    alt_got[fold[key]] = pts
                    alt_name[fold[key]] = key
                continue
            if key and pts:
                got.setdefault(key, []).extend(pts)
    for key in got:
        got[key].sort()
    used_alt = []
    for k, pts in alt_got.items():
        if k not in got:
            got[k] = pts
            used_alt.append(alt_name[k])
    # 대체 이름으로 읽은 흔적이 답에도 로그에도 없었다 -- "statKeys 14" 인데 실제로는 24개를 물었고, 어느 이름이 값을 줬는지
    # 159 에서 알 길이 없었다(#372 7, #658 O-21). 로그에만 남긴다: used 에 수를 넣었더니(23자) 상한 바로 밑의 답이 넘거나 그래프
    # 제목이 줄인 판으로 내려갔다 -- 159 의 VM 답은 거의 다 대체 이름으로 읽고 데모 모양은 상한까지 20자 남짓이다(QA M-1).
    # Nothing said an alternate name had answered: "statKeys 14" while 24 were asked, and on 159 there was no telling
    # which name gave the values. The log only: a count in `used` (23 characters) took an answer just under the cap
    # over it or pushed the chart to its trimmed title, and on 159 nearly every VM answer reads by alternate names.
    if used_alt:
        from .tools import log
        log.info("slowdown stats/query %s: asked %d keys for %d, read by alternate name: %s", rid, len(asked), len(primary),
                 ", ".join(f"{alt} (for {fold[alt]})" for alt in used_alt))
    return got


# `baseline.fmt_ratio` 가 "같음" 이라고 쓰는 띠(양끝 제외). 두 곳이 어긋나면 "같음" 이 "-" 가 되거나 그 반대가 된다.
# The band `baseline.fmt_ratio` writes as "같음" (ends excluded); drifting apart would blank a "같음" or keep a "25배".
SAME_LOW, SAME_HIGH = 0.95, 1.05
# 꼬리 줄: 바닥 규칙이 지운 칸이 **보이는 행**에 있을 때만 붙는다(_compare_at 의 reply). / Only beside a visible blanked cell.
FLOOR_REMARK = "배수 '-' = 두 값 모두 단위 눈금 미만이거나 기준 0."


def ratio_cell(got: Dict[str, object], unit: str) -> Optional[float]:
    """표의 배수 칸에 쓸 비율. 달라지지 않은 지표의 평소·이후 값이 둘 다 단위 바닥(UNIT_FLOOR -- 판정이 쓰는 그 바닥: 1 %, 1 ms,
    1,024 KB …) 아래면 None -- "0.00 % → 0.04 %" 옆의 "25배", "0.00 → 0.00" 옆의 "1.5배" 는 판정이 변화로 치지 않는 크기의 수끼리의
    비율이라 "평소 범위" 옆에서 변화처럼 읽혔다(#372 6, #658 O-20). 표시 눈금이 아니라 판정의 바닥이다: "200 KB → 1,000 KB" 도
    배수를 쓰지 않는다. 달라진 지표는 그대로 비율을 쓴다.
    The ratio for the table's Ratio cell. None when a metric that did not change has both its baseline and its value
    under the unit floor -- the floor the verdict itself uses (1 %, 1 ms, 1,024 KB ...), not the display grain: "25배"
    beside "0.00 % → 0.04 %" is a ratio of numbers too small for the verdict to count, and read as a change beside
    "within baseline". A changed metric keeps its ratio.
    "같음"(0.95 초과 1.05 미만, `baseline.fmt_ratio` 의 띠)은 바닥 아래여도 그대로 둔다 -- 크기를 과장하지 않는 칸이라 지울 까닭이
    없는데, 지웠더니 "8.50 KB → 8.50 KB" 옆의 "같음" 596칸이 "-" 로 바뀌어 꼬리 줄을 끌고 왔다(QA Q703-1).
    "같음" (above 0.95 and below 1.05, `baseline.fmt_ratio`'s band) stays even under the floor: it overstates
    nothing, and blanking it turned 596 "같음" cells beside "8.50 KB → 8.50 KB" into "-" that each pulled in the
    tail remark (QA Q703-1)."""
    ratio = got.get("ratio")
    floor = unit_floor(unit)
    if ratio is None or got.get("changed") or not floor or SAME_LOW < ratio < SAME_HIGH:
        return ratio
    base, now = got.get("base"), got.get("now")
    if isinstance(base, (int, float)) and isinstance(now, (int, float)) and abs(base) < floor and abs(now) < floor:
        return None
    return ratio


def _fmt(x: Optional[float], unit: str) -> str:
    if x is None:
        return "-"
    if unit == "KB" and abs(x) >= 1024:
        return f"{x / 1024:.1f} MB"
    return f"{x:.2f} {unit}" if abs(x) < 100 else f"{x:,.0f} {unit}"


def _gap(ms: int) -> str:
    """끊긴 길이: 이틀 안은 시간으로 -- 47시간을 "1일" 로 내림하면 "어제부터 멈춤" 으로 읽혔다(M9 QA 3회차 L-2).
    How long a series has been silent; under two days in hours, since 47 hours floored to "1일" read as "since yesterday"."""
    h = ms // 3600000
    return f"{h}시간" if h < 48 else f"{h // 24}일"


# T 비교에서 마지막 점이 이보다 오래면 끊긴 계열 -- 1시간 롤업의 수집 지연(1~2시간)에 걸리지 않게 넉넉히.
# In the T comparison a series whose last point is older than this has stopped; wide enough for 1-2 h collection lag.
STALE_H = 6


def _holiday_line(begin: int, end: int, holidays: set) -> str:
    days = []
    d = _dt.datetime.fromtimestamp(begin / 1000.0, KST).date()
    last = _dt.datetime.fromtimestamp(end / 1000.0, KST).date()
    while d <= last:
        if d.weekday() < 5 and d in holidays:
            days.append(d.strftime("%m-%d"))
        d += _dt.timedelta(days=1)
    return "휴일 처리: 토·일" + (", 공휴일 " + ", ".join(days) if days else "")


async def _compare_at(svc, request, picked, keys, t_ms, now, cap, chart_only: bool = False,
                      layer: Optional[str] = None) -> Dict[str, Any]:
    b0, _ = B.baseline_window(t_ms)
    series = await _series(svc, picked["id"], keys, b0, now, 1)
    years = {_dt.datetime.fromtimestamp(x / 1000.0, KST).year for x in (b0, now)}
    hol = B.holidays_kr(years)
    rows, unread, thin_total = [], [], 0
    # 판정 줄이 "평소 범위" 를 읽은 지표로 한정하려고 모은다(suspect.verdict_lines, #391 M9).
    # Collected so the verdict line scopes "baseline" to what was read (suspect.verdict_lines, #391 M9).
    layer_unread: List[str] = []
    for key, label, unit, worse in keys:
        pts = series.get(key)
        if not pts:
            unread.append(label)
            layer_unread += [label] if suspect.in_layer(key, layer) else []
            continue
        if now - pts[-1][0] > STALE_H * 3600000:
            # T 뒤에 끊긴 계열을 "평소 범위" 로 판정했다 -- 수집이 멈춘 바로 그때다(M9 QA 3회차 M-1, 탐색 경로와 같은 규칙).
            # A series that stopped after T was judged "baseline", right when collection stopped (M9 QA M-1).
            unread.append(f"{label}(최근 {_gap(now - pts[-1][0])} 점 없음)")
            layer_unread += [label] if suspect.in_layer(key, layer) else []
            continue
        before, after = B.split_at(pts, t_ms)
        prof = B.profile(before, hol)
        got = B.compare(after, prof, hol, floor=unit_floor(unit))
        if got is None:
            unread.append(f"{label}(그 시각 이후 점 없음)" if not after else f"{label}(기준선 표본 부족)")
            layer_unread += [label] if suspect.in_layer(key, layer) else []
            continue
        thin_total += int(got["thin"])
        verdict = ("달라짐" if got["changed"] else "평소 범위")
        if got["changed"] and not worse:
            verdict = "달라짐(부하 증가)"
        # 점 하나로 "80% 이상" 을 말하지 않는다 -- "1시간 전부터" 는 1시간 롤업 점 1개다(#389). / One point is said so (#389).
        if got.get("few"):
            verdict += f"(점 {got['n']}개 기준)"
        ratio = ratio_cell(got, unit)
        # 바닥 규칙이 지운 칸인지 행마다 적어 둔다 -- 꼬리 줄은 보이는 행만 보고 붙인다(reply). 기준 0 의 "-" 는 전부터
        # 있던 칸이라 세지 않는다(QA Q703-3 M5).
        # Marked per row so the remark looks at the visible rows only (reply). A zero baseline's "-" predates the
        # floor rule and is not counted (QA Q703-3 M5).
        rows.append({"_ratio": ratio or 0.0, "_changed": got["changed"], "_key": key,
                     "_floor": ratio is None and got["ratio"] is not None,
                     "지표(Metric)": label,
                     "평소, 같은 시간대(Baseline)": _fmt(got["base"], unit),
                     "이후(After)": _fmt(got["now"], unit),
                     "배수(Ratio)": B.fmt_ratio(ratio),
                     "판정(Verdict)": verdict + (f", {got['when']}" if got["changed"] and got["when"] else "")})
    # 달라진 행이 먼저, 그 안에서 의심 층의 행이 먼저(평소 범위 쪽도 같은 순서), 그 안에서 배수 큰 순.
    # Changed rows first; within each half the suspected layer's rows first; within that the larger ratio first.
    rows.sort(key=lambda r: (not r["_changed"], not suspect.in_layer(r["_key"], layer), -r["_ratio"]))
    changed = [r for r in rows if r["_changed"]]
    head = (f"{picked['name']} {kst(t_ms)} KST 전후 비교 -- 평소(baseline) = 그 전 14일 "
            f"{kst(b0)[:5]}~{kst(t_ms)[:5]} 의 같은 시간대 평균. "
            f"{_holiday_line(b0, now, hol)}.")
    layer_lines: List[str] = []
    if layer:
        mine = [r["지표(Metric)"] for r in changed if suspect.in_layer(r["_key"], layer)]
        others = [r["지표(Metric)"] for r in changed if not suspect.in_layer(r["_key"], layer)]
        # 그 층 지표를 하나도 못 읽었으면 "평소 범위" 가 아니라 "못 읽음" 이다(#336 1-2, 규칙 1).
        # A layer with nothing readable gets "not read", never "baseline" (#336 1-2, rule 1).
        blind = not any(suspect.in_layer(r["_key"], layer) for r in rows)
        layer_lines = [ln for ln in suspect.verdict_lines(layer, mine, others, "그 시각 이후", blind=blind,
                                                          unread=layer_unread) if ln]
    if changed:
        summary = ("달라진 지표(changed): " + ", ".join(
            f"{r['지표(Metric)']} {r['평소, 같은 시간대(Baseline)']} → {r['이후(After)']} ({r['배수(Ratio)']})"
            for r in changed[:4]) + ".")
        whens = {r["판정(Verdict)"].split(", ")[-1] for r in changed if ", " in r["판정(Verdict)"]}
        if whens and whens != {"항상"}:
            summary += f" 언제만(when): {', '.join(sorted(whens))}."
    elif not rows:
        # 읽은 지표가 0인데 "평소 범위" 라고 말했다 -- 꼬리의 "읽지 못함 14개" 와 자기모순(#336 1-1, 규칙 1).
        # With nothing readable the old head still said "baseline", contradicting its own tail (#336, rule 1).
        summary = ("지표를 읽지 못해 평소 범위 판정을 할 수 없음(no metric could be read -- no verdict). "
                   "읽지 못한 지표는 아래. Operations 수집 상태부터 볼 것.")
    elif unread:
        summary = ("그 시각 이후 읽은 지표 중 평소 범위를 벗어난 것 없음(no READ metric left its baseline) "
                   "-- 읽지 못한 지표(아래)는 판정 밖. 게스트 OS·앱 층을 볼 것.")
    else:
        summary = "그 시각 이후 Operations 지표 중 평소 범위를 벗어난 것 없음(no metric left its baseline) -- 게스트 OS·앱 층을 볼 것."
    tail = []
    if unread:
        tail.append("읽지 못함(not read): " + ", ".join(unread) + ".")
    if thin_total:
        tail.append(f"기준선 표본 부족으로 뺀 점(thin cells) {thin_total}개.")
    tail.append("달라짐 = 이후 값 80% 이상이 같은 시간대 평소 범위(평균+표준편차×2, 표준편차는 평균의 5%·단위 눈금 이상)를 넘음.")

    def reply(k: int) -> str:
        shown = [{c: r[c] for c in r if not c.startswith("_")} for r in rows[:k]]
        text = "\n\n".join(layer_lines + [head, summary])          # the hunch's verdict first (QA F8)
        if shown:
            text += "\n\n" + svc._reply_with_table("지표(Metrics):", shown)
        if k < len(rows):
            text += f"\n\n표시(shown) {k}/{len(rows)} -- 나머지는 평소 범위."
        # "-" 는 기준이 0 일 때도 쓴다 -- 무슨 뜻인지 한 구절로 적는다(QA L-1). 단 바닥 규칙이 지운 칸이 **보이는 행**에 있을
        # 때만: 표 전체를 보고 붙였더니, 배수 0 으로 정렬돼 가장 먼저 잘리는 그 행은 안 보이는데 꼬리만 남거나(478줄), 꼬리 32자가
        # 행 하나를 밀어내고(256줄) 상한을 넘기고(1,500 에서 11줄) 의심 층 7일 그래프를 칩으로 밀었다(2,800 에서 5줄, QA Q703-1).
        # reply(k) 안에서 정하므로 _rows_that_fit 과 그래프 첨부가 꼬리까지 잰다.
        # "-" also stands for a zero baseline, hence the remark -- but only when a blanked cell is in a VISIBLE row.
        # Decided over the whole table, the remark stood alone when that row (ratio 0, so the first to be cut) was
        # not shown, cost a visible row, broke the cap and pushed the 7-day chart to a chip (QA Q703-1). Decided
        # here, _rows_that_fit and the chart attachment measure it too.
        remark = [FLOOR_REMARK] if any(r["_floor"] for r in rows[:k]) else []
        return text + "\n\n" + " ".join(tail + remark)

    # 달라진 지표가 끌고 오는 T ±2시간 그래프(slowchart.py, 2026-10-30): 표와 함께 들어가면 밑에, 아니면 칩.
    # The T ±2h chart the changed metrics bring: under the table when both fit, else a chip.
    entries = slowchart.entries_for(
        [(t_ms, r["_key"]) for r in changed], keys,
        {(t_ms, r["_key"]): f"{r['지표(Metric)']} {r['평소, 같은 시간대(Baseline)']} → {r['이후(After)']} ({r['배수(Ratio)']})"
         for r in changed})
    if chart_only:
        return await slowchart.chart_only(svc, picked, entries, head.split(" -- ")[0] + ".", cap)
    shown_rows = _rows_that_fit(reply, len(rows), len(changed), cap)
    out = {"status": "ok", "ok": True, "reply": reply(shown_rows),
           "data": {"target": picked["name"], "kind": picked["kind"], "t": t_ms,
                    "baseline": [b0, t_ms], "changed": [r["지표(Metric)"] for r in changed],
                    "unread": unread},
           "note": ("Print `reply` as is -- the table, the 달라진 지표 line, the 읽지 못함 line and any mermaid block "
                    "unchanged. Add no cause: which layer is at fault is a separate analysis. A next chart is a NEW tool call."),
           "used": {"op_id": "post_suite_api_api_resources_stats_query", "resource": picked["name"],
                    "resolved_kind": picked["kind"], "statKeys": len(keys)},
           "next": [f"{picked['name']} 느려진 원인 분석",
                    f"{picked['name']} 지난 24시간 {'디스크 지연' if any('지연' in r['지표(Metric)'] for r in changed) else 'CPU 사용률'} 추이",
                    f"{picked['name']} 알림 보여줘"]}
    return await _finish(svc, picked, keys, layer, now, out, entries, [r["_key"] for r in changed], cap,
                         rows=(reply, shown_rows, len(changed)),
                         chip=f"{picked['name']} {slowchart.onset_ko(t_ms)}부터 변화 시점 그래프 보여줘")


def _rows_that_fit(reply, n: int, floor: int, cap: int) -> int:
    """표 행 수 k: reply(k) 가 상한에서 300자 남기고 들어갈 때까지 줄이되 floor 아래로는 안 간다(달라진 행·첫 행은 늘 보인다).
    그래프·칩이 붙기 전의 본문 길이라 300자 여유를 둔다; 답 전체는 그 뒤 wire_len 으로 다시 잰다(_finish).
    The row count k: shrink until reply(k) fits the cap minus 300 chars, never below floor (changed rows, or the
    first row, always show). Measured before the chart and chips are added, hence the margin; _finish re-measures."""
    k = n
    while k > floor and len(reply(k)) > cap - 300:
        k -= 1
    return k


async def _finish(svc, picked, keys, layer: Optional[str], now: int, out: Dict[str, Any], entries, changed_keys,
                  cap: int, chip: str = "", rows=None) -> Dict[str, Any]:
    """표 답에 그래프를 붙이는 공통 꼬리 -- 의심한 층이 조용하면 그 층의 7일 그래프(+ 다른 층의 T±2h 칩과 기억, QA F3),
    아니면 달라진 지표의 T±2h 그래프(상한 안이면 붙이고 아니면 칩); 그러고도 상한을 넘으면 tighten 이 data·긴 안내·칩 순으로 던다.
    _compare_at 과 _find_onset 이 같은 꼬리를 두 벌 갖고 있어 10-30 에 한쪽만 고친 흔적이 있었다(refactor 2026-10-30).
    The shared tail of a table answer: a quiet suspected layer gets its 7-day chart (plus the other layers' T±2h
    chip and memory, QA F3), otherwise the changed metrics' T±2h chart (attached when it fits, else a chip); over
    the cap after that, tighten sheds `data`, the long note and chips. _compare_at and _find_onset carried two copies of this (refactor 2026-10-30)."""
    if layer and not any(suspect.in_layer(k, layer) for k in changed_keys):
        # 칩을 먼저 -- 그래프 시험본이 칩 없이 길이를 재고 그 뒤에 칩이 붙어 상한을 넘었다(M9 QA 3회차 H-1).
        # The chip first: the chart trial was measured without it, and adding it afterwards broke the cap (M9 QA H-1).
        slowchart.leave_chip(picked, entries, out, chip)
        await _attach_week(svc, picked, keys, layer, now, out, cap)
    else:
        await slowchart.attach(svc, picked, entries, out, cap, chip=chip)
    if rows is not None:
        shed_rows(out, *rows, cap)
    out = tighten(out, cap)
    # 그래프가 답에 없으면(칩이 됐거나 칩도 빠짐) 판정 줄이 "아래 표와 그래프" 라고 하지 않는다(#767 O-36).
    # With no chart in the reply (it went to a chip, or the chips went too) the verdict line does not say "the table and the chart below".
    if isinstance(out.get("reply"), str) and "```" not in out["reply"]:
        out["reply"] = out["reply"].replace(suspect.CHART_BELOW, suspect.TABLE_BELOW)
    return out


async def _attach_week(svc, picked, keys, layer: str, now: int, out: Dict[str, Any], cap: int) -> None:
    """의심한 층에 변화가 없을 때 그 층의 최근 7일 그래프를 답 맨 앞에(상한 안이면), 아니면 추이 칩.
    The suspected layer's last-7-day chart opens the reply when it fits, else a trend chip (suspect.py)."""
    group = suspect.rate_keys(keys, layer)
    chart = await slowchart.draw_week(svc, picked, group, now) if group else ""
    if slowchart.open_with_chart(out, chart, cap)[0]:
        return
    # data 를 빼고 한 번 더 -- 판정 줄을 정직하게(읽은 지표만) 쓰느라 몇십 자 늘어, 상한 바로 밑이던 답(sc-fill01)의
    # 그래프가 칩으로 밀렸다(M9 QA 2회차). _finish 도 상한을 넘으면 data 를 뺀다; 모델은 reply 만 옮긴다.
    # Once more without `data`: the honest verdict line grew by a few dozen characters and pushed a chart that sat
    # just under the cap (sc-fill01) out to a chip (M9 QA round 2). _finish drops data over the cap anyway.
    if "data" in out:
        slim = {k: v for k, v in out.items() if k != "data"}
        if chart and slowchart.open_with_chart(slim, chart, cap)[0]:
            out.clear()
            out.update(slim)
            return
    # 그래도 안 들어가면 칩을 뒤에서부터 뺀다(A 의 #578 의견) -- 그래프 없는 답보다 칩이 적은 답이 낫다.
    # Still over: chips go from the end before the chart does (A on #578).
    if chart and slowchart.fit_without_chips(out, chart, cap)[0]:
        return
    # 안 들어가면 판정 줄의 "붙입니다" 를 칩 안내로 바꾼다(QA F7); 칩 낱말은 지표 사전이 아는 것(QA F4).
    # The verdict line says where the chart is instead (QA F7); the chip word is one the dictionary knows (QA F4).
    out["reply"] = out["reply"].replace(suspect.WEEK_ATTACHED, suspect.WEEK_CHIP)
    out["next"] = [f"{picked['name']} 지난 7일 {suspect.TREND_WORD[layer]} 추이"] + list(out.get("next") or [])


def searched_note(window: str, found: bool) -> str:
    """이 그래프의 T 가 어디서 왔는지 말하는 한 문장.

    "어제 15시부터 느려졌어"(변화 없음) 다음에 맨 "변화 시점 그래프 보여줘" 가 오면 지난 30일에서 찾은
    T 를 그리는데, 바로 앞 답이 그 시점에 대한 것이었으므로 운영자는 그 시점의 그림으로 읽는다(데모
    리허설 2026-11-03, #226). 거짓은 아니지만 맥락이 바뀐 것을 말해야 한다.

    문장이 시점을 말했는지는 여기서 주장하지 않는다. `onset_ms` 는 "부터·이후·이래·부로" 가 붙은
    시점만 읽으므로 "어제 15시 변화 시점 그래프" 처럼 조사 없이 적은 시점은 읽히지 않는데, 그것을
    "문장에 시점이 없어" 라고 말하면 분명히 15시를 말한 운영자에게 거짓이 된다(QA, 2026-11-03).
    말할 수 있는 것은 이 T 를 우리가 찾았다는 것뿐이다.
    One sentence on where this chart's T came from. It never claims the sentence gave no time:
    `onset_ms` only reads a time carrying "부터/이후/이래/부로", so a time written without it would
    be called absent, which is false to the operator who wrote it.
    """
    if not found:
        return f" {window}에서는 평소 범위를 벗어난 지표가 없었습니다(nothing left its baseline)."
    return (f" 이 시점은 {window}에서 찾은 것으로, 문장이 가리킨 시점이 아닐 수 있습니다"
            f"(time searched in {window}, not necessarily the time you meant).")


async def _find_onset(svc, request, picked, keys, now, cap, chart_only: bool = False,
                      layer: Optional[str] = None) -> Dict[str, Any]:
    """지난 30일에서 변화점. 1시간 롤업 30일 = 키당 720점. / Change points over the last 30 days."""
    months = 3 if re.search(r"3\s*(달|개월)|90\s*일|분기", request or "") else 1
    span_ms = QUARTER_MS if months == 3 else MONTH_MS
    hours = 6 if months == 3 else 1
    begin = now - span_ms
    series = await _series(svc, picked["id"], keys, begin, now, hours)
    hol = B.holidays_kr({_dt.datetime.fromtimestamp(x / 1000.0, KST).year for x in (begin, now)})
    found, unread, read_keys = [], [], []
    for key, label, unit, worse in keys:
        pts = series.get(key)
        if not pts:
            unread.append(label)
            continue
        if now - pts[-1][0] > (B.CP_MIN_AFTER_H + hours) * 3600000:
            # 끝이 끊긴 계열(수집이 멈춤)은 끊긴 뒤를 보지 않는다 -- 읽었다고 세면 Cloud Proxy·어댑터가 멈춘 바로 그때
            # "평소 범위" 라고 했다(M9 QA 2회차).
            # A series that stopped (collection halted) never sees what came after; counted as read it said
            # "baseline" exactly when the cloud proxy or the adapter stopped (M9 QA round 2).
            unread.append(f"{label}(최근 {_gap(now - pts[-1][0])} 점 없음)")
            continue
        if pts[-1][0] - pts[0][0] < (B.CP_MIN_BEFORE_H + B.CP_MIN_AFTER_H) * 3600000:
            # 8일보다 짧은 계열은 change_point 가 보지 않는다 -- 읽었다고 세면 새 VM 의 층이 "평소 범위" 가 됐다(M9 QA M-2).
            # A series shorter than 8 days is never searched; counted as read it made a new VM's layer "baseline".
            unread.append(f"{label}(기준선 표본 부족)")
            continue
        read_keys.append(key)
        # 앞 14일 프로파일로 주기를 뺀 잔차에서 찾는다 / search the residuals after removing the weekly cycle
        prof = B.profile([p for p in pts if p[0] < begin + 14 * 86400000], hol)
        resid = B.residuals(pts, prof, hol)
        cp = B.change_point(resid, floor=unit_floor(unit))
        if cp:
            # The first pass steps a day; the T±2h chart (slowchart.py) then showed the level after
            # the step on both sides (159, 2026-10-30). A second pass puts T within one roll-up.
            cp = B.refine_change_point(resid, cp, hours, floor=unit_floor(unit))
            # 표에는 잔차가 아니라 원래 값의 전·후 평균 / the table shows raw means, not residuals
            before, after = B.split_at(pts, cp["t"])
            cp = dict(cp, before=sum(x for _, x in before) / len(before) if before else 0.0,
                      after=sum(x for _, x in after) / len(after) if after else 0.0)
            found.append((cp["t"], label, unit, cp, key))
    # T 추정·data.t·칩은 가장 이른 변화점(짐작이 결론을 바꾸지 않게, QA F2); 의심 층은 표·그래프 순서에만:
    # 의심 층의 변화점이 먼저, 그 안에서 시간순, 같은 시각이면 점수 큰 순.
    # T, data.t and the chips come from the earliest change point whatever the hunch (QA F2); the
    # suspected layer only orders the table and the charts: its change points first, then by time, then score.
    earliest = min(found, key=lambda f: (f[0], -f[3]["score"])) if found else None
    found.sort(key=lambda f: (not suspect.in_layer(f[4], layer), f[0], -f[3]["score"]))
    window = f"지난 {90 if months == 3 else 30}일"
    layer_lines: List[str] = []
    if layer:
        mine = [lb for _, lb, _, _, key in found if suspect.in_layer(key, layer)]
        others = [lb for _, lb, _, _, key in found if not suspect.in_layer(key, layer)]
        blind = not any(suspect.in_layer(k, layer) for k in read_keys)
        # 일부만 읽혔는데 "평소 범위" 라고 하지 않게(#391 M9, suspect.verdict_lines 참조).
        # So a partly read layer is not called "baseline" (#391 M9, see suspect.verdict_lines).
        layer_unread = [lb for k, lb, _u, _w in keys if suspect.in_layer(k, layer) and k not in read_keys]
        # 마지막 24시간은 change_point 가 보지 않는다 -- 그래프는 그 안의 급증을 보이는데 판정은 "변화 없음" 이었다(M9 QA M-3).
        # The last 24 hours are never searched: the chart showed a jump there while the line said "no change".
        layer_lines = [ln for ln in suspect.verdict_lines(layer, mine, others, f"{window}(마지막 24시간 제외)",
                                                          blind=blind, unread=layer_unread) if ln]
    # 변화점마다 T ±2시간 그래프 묶음; 그리는 것은 가장 이른 것 하나, 나머지는 "다음 변화점 보여줘"(slowchart.py).
    # One chart entry per change point; only the earliest is drawn, the rest wait for "next change point".
    entries = slowchart.entries_for(
        [(t, key) for t, _, _, _, key in found], keys,
        {(t, key): f"{lb} {_fmt(c['before'], u)} → {_fmt(c['after'], u)} "
                   + (f"({B.fmt_ratio(c['after'] / c['before'])})" if c['before'] else "(전 0, 배수 없음)")
         for t, lb, u, c, key in found})
    # 그래프만 내는 답의 T 는 문장이 가리킨 시점이 아닐 수 있다. "어제 15시부터 느려졌어"(변화 없음) 다음에
    # 맨 "변화 시점 그래프 보여줘" 가 오면 여기로 와서 지난 30일에서 찾은 T 를 그리는데, 바로 앞 답이 그
    # 시점에 대한 것이었으므로 운영자는 그 시점의 그림으로 읽는다(데모 리허설 2026-11-03, #226).
    # 이 함수는 `t_ms is None` 일 때만 불리므로 문장이 준 시점과 견줄 것이 없다 -- 찾았다는 사실만 말한다.
    # Reached only when the sentence gave no readable time, so there is nothing to compare T against.
    if not found:
        if chart_only:
            return await slowchart.chart_only(
                svc, picked, [],
                f"{picked['name']} 변화 시점 그래프(onset chart):"
                + searched_note(window, found=False), cap)
        if not read_keys:
            # 전부 못 읽고도 "변화점 없음" 이라고 말했다(#336 1-3, 규칙 1). / Nothing readable is not "no change".
            more = "지표를 읽지 못해 변화점을 찾을 수 없음(no metric could be read -- no verdict)."
        else:
            # 못 읽은 지표가 있으면 "평소 범위" 를 읽은 지표로 한정한다(M9 QA 2회차, 비교 경로와 같은 규칙).
            # With unread metrics "baseline" is scoped to what was read (M9 QA round 2, as the compare path does).
            more = (("지난 90일에도 변화점 없음 -- " + ("읽은 Operations 지표로는 평소 범위(읽지 못한 것은 판정 밖)."
                                                         if unread else "Operations 지표로는 평소 범위.")
                     + " 게스트 OS·앱 층을 볼 것.")
                    if months == 3 else "지난 30일에 변화점 없음(no change point in 30 days).")
            # 창의 처음 7일은 기준선을 만드는 데 쓰여 그 안의 변화는 찾지 못한다(CP_MIN_BEFORE_H, #339 1-6).
            # The first seven days seed the baseline, so a change inside them is invisible (#339 1-6).
            more += " 창의 처음 7일은 비교 기준(baseline seed)이라 그 안의 변화는 찾지 못함."
        out = {"status": "ok", "ok": True,
               # 의심한 층의 줄이 먼저다 -- 그 줄은 "읽지 못한 지표는 아래" 라고 하는데 목록이 위에 있었다(#372 9, #658 O-23).
               # 변화점을 찾은 답·시각을 준 답과 같은 순서(QA F8). / The hunch's line first: it says "not read: below"
               # while the list stood above it. The order the other two answers already use.
               "reply": ("\n\n".join(layer_lines) + "\n\n" if layer_lines else "")
                        + f"{picked['name']} 변화 시점 탐색(onset search): {more}"
                        + (" 읽지 못함(not read): " + ", ".join(unread) + "." if unread else ""),
               "note": "Print `reply` as is.",
               "used": {"op_id": "post_suite_api_api_resources_stats_query", "resource": picked["name"],
                        "window_days": 90 if months == 3 else 30},
               "next": ([f"{picked['name']} 지난 3개월에서 느려진 시점 찾아줘"] if months == 1 else [])
                       + [f"{picked['name']} 어제부터 느려", f"{picked['name']} 알림 보여줘"]}
        return await _finish(svc, picked, keys, layer, now, out, entries, [], cap)
    t0, lead_label, lead_unit, lead, _ = earliest
    rows = [{"지표(Metric)": lb, "변화 시점(Since, KST)": kst(t), "전(Before)": _fmt(c["before"], u),
             "후(After)": _fmt(c["after"], u), "배수(Ratio)": B.fmt_ratio((c["after"] / c["before"]) if c["before"] else None)}
            for t, lb, u, c, _ in found]
    head = (f"{picked['name']} 변화 시점 탐색(onset search): 지난 {90 if months == 3 else 30}일 지표"
            f"({'6시간' if hours == 6 else '1시간'} 평균)를 보면 {kst(t0)} KST 무렵부터 달라진 것으로 보입니다. "
            f"{lead_label}: 평소 {_fmt(lead['before'], lead_unit)} → 그 뒤 {_fmt(lead['after'], lead_unit)}, "
            f"그대로 유지됐습니다(그 뒤 값의 {lead['over'] * 100:.0f}% 가 평소 범위(평균+표준편차×2)의 위쪽을 넘음). "
            f"가장 먼저 달라진 지표가 원인이 있는 층의 힌트입니다(the earliest metric hints at the layer).")

    def reply(k: int) -> str:
        text = "\n\n".join(layer_lines + [head])                  # the hunch's verdict first (QA F8)
        text += "\n\n" + svc._reply_with_table("변화점(Change points):", rows[:k])
        if k < len(rows):
            text += f"\n\n표시(shown) {k}/{len(rows)}."
        if unread:
            text += "\n\n읽지 못함(not read): " + ", ".join(unread) + "."
        return text

    if chart_only:
        return await slowchart.chart_only(
            svc, picked, entries,
            f"{picked['name']} 변화 시점 그래프(onset chart): {kst(t0)} KST 무렵부터 달라진 것으로 추정, {lead_label}."
            + searched_note(window, found=True), cap)
    shown_rows = _rows_that_fit(reply, len(rows), 1, cap)
    out = {"status": "ok", "ok": True, "reply": reply(shown_rows),
           "data": {"target": picked["name"], "t": t0, "points": [(t, lb) for t, lb, *_ in found]},
           "note": ("Print `reply` as is, any mermaid block unchanged. The time is an estimate from the metrics, not a "
                    "confirmed event. A next chart is a NEW tool call."),
           "used": {"op_id": "post_suite_api_api_resources_stats_query", "resource": picked["name"],
                    "window_days": 90 if months == 3 else 30},
           "next": [f"{picked['name']} {kst(t0)} 부터 느려졌어",
                    f"{picked['name']} 느려진 원인 분석",
                    f"{picked['name']} 알림 보여줘"]}
    return await _finish(svc, picked, keys, layer, now, out, entries, [key for *_, key in found], cap,
                         rows=(reply, shown_rows, 1))
