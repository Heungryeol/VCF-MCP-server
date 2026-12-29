"""VM·호스트의 네트워크 패킷 드롭 -- "sc-fill01 VM 에서 패킷 드롭 있는지 확인해 봐" (이슈 #418 #410, 2026-11-10 B).

159 에서 이 문장은 로그 도구로 가 "수집된 로그가 없어 확인할 수 없습니다" 였고, Ops 로 보내도 `_UNMAPPED_METRIC` 이
드롭·패킷을 거절해 no_match, "네트워크 송신 드롭 지난 1시간" 은 송신량(transmitted_average)으로 잘못 풀렸다. 드롭 수는
Operations 지표(`net|droppedRx_summation`·`net|droppedTx_summation`)에 있고 느려짐 분석(slowdown.py)은 이미 읽고 있었다 --
여기서는 그 키들을 5분 원본으로 한 호출에 읽어 기간 합계·가장 많은 시간·드롭 있는 시간대를 답한다. 읽지 못한 방향은 0 으로
적지 않는다.

랩(ks-ops.rainbow.lab, Operations 9.1.1, 11-10 statkeys 직접 조회): 호스트는 수신·송신 드롭 수가 다 있고, VM 은
`net|droppedTx_summation` 과 `net:Aggregate of all instances|droppedPct`(드롭 비율 %)만 있다 -- VM 의
`net|droppedRx_summation` 은 statkey 에 없다(slowdown.ALT_KEYS 의 대체 이름 둘도 없음). 그래서 드롭 비율을 셋째 행으로 같이 읽는다.
드롭 비율이 수신을 세는지는 158 의 호스트 4대 7일치(11-10~11-17, 5분 표본 2016개씩)로 확인했다(#462): 송신 드롭은 내내 0 이었고
수신 드롭이 0 을 넘은 148개 표본에서만 드롭 비율이 0 을 넘었다(예외 0; `~/test/pr462-pct-vs-rx-20261117.txt`). 그래서 수신 드롭 수가
없는 VM 은 드롭 비율로 수신까지 판정한다 -- 비율이 0 이면 수신 드롭도 0, 비율이 0 을 넘는데 송신이 0 이면 수신 쪽 드롭이다.

On 159 the sentence went to the log tool ("no logs collected"); sent to Ops it hit `_UNMAPPED_METRIC` (no_match) and
"transmit drops last hour" resolved to transmitted_average. The counts live in the Operations drop stats slowdown.py
already reads; this module reads them as raw 5-minute samples in one call and answers total / peak hour / intervals
with drops. In the lab (9.1.1 statkeys, 2026-11-10) hosts have rx and tx counts; a VM has only the tx count and the
aggregate dropped-percentage, read as a third row. That the ratio counts receive drops was checked on 158 (#462, four
hosts, seven days of 5-minute samples): tx drops stayed 0 and the ratio was above 0 in exactly the 148 samples where rx
drops were -- so a VM without the rx count is judged on the ratio for rx as well. A metric that did not come back at all
is said to be unread, never written as 0.
"""
from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from . import slowdown

RX = "net|droppedRx_summation"
TX = "net|droppedTx_summation"
PCT = "net:Aggregate of all instances|droppedPct"
# (statKey, 표 이름, 세는 것인가) / (statKey, label, is-a-count)
KEYS: List[Tuple[str, str, bool]] = [(RX, "수신(rx)", True), (TX, "송신(tx)", True), (PCT, "드롭 비율(%)", False)]
# 표 이름은 잰 만큼만(관리자 결정 11-17 13:44, #711 F4): 158 이 보인 것은 비율이 수신을 센다는 것뿐이다(송신은 내내 0). VCF 9.1
# 문서는 vSphere·Host 절에서 "received and transmitted" 라고 하지만 VM 절은 "Percentage of packets dropped" 뿐이다(리뷰 R711-3).
# The label says only what was measured (admin decision 11-17 13:44, #711 F4): 158 showed the ratio counts rx, nothing about
# tx (tx stayed 0). The VCF 9.1 docs say "received and transmitted" for vSphere and hosts, only "Percentage of packets
# dropped" for VMs (review R711-3).
# 수신 드롭 수가 없는 객체의 판정 문구(관리자 문구 11-17 13:44). / The wording for an object without the rx count (admin's).
NO_RX_COUNT = "{who} 의 수신 드롭 수는 메트릭에 없는 수치입니다"
RX_BY_PCT = "이 {who} 의 드롭 비율이 {pct} 이기 때문에 수신 드롭이 {verdict}고 판단합니다"
# 다른 Operations 판의 이름일 수 있는 대체 철자 -- 같은 호출에 같이 묻고 표 이름으로 접는다(slowdown.ALT_KEYS 와 같은 방식).
# Alternate spellings another Operations build may use -- asked in the same call and folded onto the table name.
ALT: Dict[str, Tuple[str, ...]] = {
    RX: slowdown.ALT_KEYS.get(RX, ()),
    TX: ("net:Aggregate of all instances|droppedTx_summation", "net|droppedTx"),
    PCT: ("net|droppedPct",),
}
DEFAULT_HOURS = 24
SAMPLE_MS = 5 * 60000
HOUR_MS = 3600000

# "드롭·드랍·drop(s/ped)", "패킷 손실/유실/로스", "packet loss", "네트워크 … 손실". 맨 "손실·유실" 은 데이터 손실과 겹쳐
# 패킷·네트워크 낱말과 함께일 때만 -- 관리자 제안(#418)의 "손실|유실" 을 그만큼 좁힌 것.
# "드롭" and "drop" alone, "손실/유실" only next to 패킷/네트워크 (data loss is not ours) -- admin's "손실|유실" narrowed.
_DROP = re.compile(r"드롭|드랍|(?<![\w-])drop(?:s|ped)?(?![\w-])|(?:패킷|packet|네트워크|network)\s*(?:손실|유실|로스|loss)"
                   r"|packet\s*loss", re.I)


# 드롭 낱말이 있어도 알림·로그·방화벽 규칙 질문은 각자의 경로다 -- "sc-fill01 드롭 알림 있어?" 는 알림 조회, "패킷 드롭
# 로그" 는 로그, "방화벽 drop 규칙" 은 NSX 몫인데 지표로 답했다(관리자 QA #430, 11-10). "드롭다운 메뉴" 도 우리 것이 아니다.
# Alert, log and firewall-rule questions keep their own routes even with a drop word (admin QA on #430); "dropdown" is not ours.
# "드롭 이벤트 보여줘" 도 main 에서 알림이던 것이라 그대로 둔다(재QA, 낮음). / "drop events" was an alert sentence on main; keep it so.
_NOT_OURS = re.compile(r"알림|알람|경보|경고|이벤트|(?<![\w-])events?(?![\w-])|(?<![\w-])alerts?(?![\w-])|(?<![\w-])alarms?(?![\w-])|로그|(?<![\w-])logs?(?![\w-])"
                       r"|방화벽|firewall|규칙|(?<![\w-])rules?(?![\w-])|(?<![\w-])dfw(?![\w-])|드롭\s*다운|drop-?down", re.I)


def asks(request: str, name: str = "") -> bool:
    """드롭 낱말 + 순위·알림·로그·방화벽 문장이 아님. 대상이 없어도 True -- answer() 가 호출 없이 이름을 되묻는다(#410 제안 1).
    A drop word and not a ranking/alert/log/firewall sentence. True without a target too: answer() asks for the name."""
    text = request or ""
    if not _DROP.search(text):
        return False
    if slowdown._RANKED.search(text) or _NOT_OURS.search(text):
        return False
    return True


def period_of(svc, request: str, now_ms: int) -> Tuple[int, int, str]:
    """(begin, end, 표시 문구). 기간 낱말은 _parse_time_range 가 풀고(못 풀면 query() 가 먼저 _unread_time 으로 답한다),
    없으면 지난 24시간. / (begin, end, label): the sentence's period via _parse_time_range, else the last 24 hours."""
    m = slowdown._AGO.search(request or "")
    if m:
        n, unit = int(m.group(1)), m.group(2)
        begin = now_ms - n * {"일": 86400000, "시간": 3600000, "분": 60000}[unit]
        return begin, now_ms, f"{n}{unit} 전부터"
    span = svc._parse_time_range(request, now_ms=now_ms)
    if span:
        return span[0], span[1], "요청한 기간"
    return now_ms - DEFAULT_HOURS * HOUR_MS, now_ms, f"지난 {DEFAULT_HOURS}시간(기본)"


def _n(x: float) -> str:
    """드롭 수: 정수면 그대로, 아니면 소수 한 자리(랩의 호스트 값은 0.3 처럼 온다 -- 20초 표본의 평균이라).
    A count: integers as such, otherwise one decimal (lab host values arrive as 0.3 -- averaged 20-second samples)."""
    if 0 < x < 0.05:
        # 0 이 아닌 작은 값은 "0개" 로 적지 않는다(리뷰 R711b-2). / A small non-zero count is not written "0" (R711b-2).
        return "<0.1"
    return f"{x:,.0f}" if abs(x - round(x)) < 0.05 else f"{x:,.1f}"


def _pct(x: float) -> str:
    """드롭 비율: 0.01% 이상은 둘째 자리, 그 아래 0 아닌 값은 유효숫자 둘(158 esx08 이 "최대 0.00%" 인데 0 넘는 표본 10개였다).
    Dropped %: two decimals from 0.01% up; a smaller non-zero value keeps two significant digits (esx08 on 158 read
    "max 0.00%" while ten samples were above zero)."""
    if x <= 0:
        return "0%"
    if x >= 0.01:
        return f"{x:.2f}%"
    # 유효숫자 둘을 고정 소수로: "4e-06%" 가 관리자 문장 안에 나갔다(리뷰 R711b-7). / Two significant digits, fixed (R711b-7).
    digits = -math.floor(math.log10(x)) + 1
    return f"{x:.{digits}f}%"


def _kept(x: float, digits: int) -> float:
    """반올림하되 0 이 아닌 값은 0 이 되지 않게(리뷰 R711c-2). / Rounded, but a non-zero value never becomes 0."""
    r = round(x, digits)
    return x if r == 0 and x != 0 else r


def _other_window(span_ms: int, rx_via_pct: bool) -> str:
    """첫 칩의 창: 비율로 수신을 봤으면 비율을 읽는 3일(R711-4), 아니면 7일 -- 지금 답한 창과 같으면 24시간(R711b-6).
    The first chip's window: 3 days when rx went by the ratio (R711-4), else 7 -- 24 hours when that is the window just answered."""
    want, days = ("3일", 3) if rx_via_pct else ("7일", 7)
    return "24시간" if abs(span_ms - days * 86400000) < HOUR_MS else want


def _buckets(pts: List[Tuple[int, float]], width: int) -> List[Tuple[int, float]]:
    """5분 표본을 width(ms) 칸의 합으로. / Fold 5-minute samples into sums per `width` ms bucket."""
    acc: Dict[int, float] = {}
    for t, x in pts:
        acc[t - t % width] = acc.get(t - t % width, 0.0) + x
    return sorted(acc.items())


async def answer(svc, request: str, name: str, budget: Optional[int]) -> Dict[str, Any]:
    cap = budget or svc.config.max_response_chars
    target = slowdown.target_of(request, name)
    if not target:
        # 되묻기 칩은 두지 않는다 -- "드롭 많은 VM 상위 5개" 는 지표 경로가 no_metric 으로 끝난다(158, 11-10). 답 없는 칩 금지.
        # No chip here: "VMs with most drops top 5" ends in no_metric on the metric path (158, 11-10). No dead chips.
        return {"ok": True, "status": 200, "data": [], "error": "target_unknown",
                "suggested_reply": "어느 VM·호스트의 패킷 드롭인지 이름을 말해 주세요. 예: \"sc-fill01 패킷 드롭 있어?\"",
                "note": "Reply with `suggested_reply` only; the next sentence is a NEW tool call.",
                "used": {"source": "follow-up"}}
    # 되묻기 후보는 드롭 지표가 있는 종류(VM·호스트)만(#638). / Ask-back candidates: the kinds with drop counters (#638).
    picked = await svc._perf_resource(target, request, named_only=True, answerable=tuple(slowdown.KEYS_BY_KIND), cap=cap)
    if picked.get("error"):
        return picked
    if not slowdown.named(target, picked):
        # 겹치는 이름의 다른 객체 드롭 수는 조용히 틀린 답 -- slowdown.answer 와 같은 검사. 부분 일치는 안 된다:
        # "esx1 패킷 드롭 있어?" 가 esx10.rainbow.lab 의 값으로 답했다(관리자 QA #430).
        # Another object's count under an overlapping name is a quietly wrong answer -- same check as slowdown.answer;
        # no substring match: "esx1" answered with esx10.rainbow.lab (admin QA on #430).
        return slowdown.not_named(target, picked)
    if picked.get("kind") not in slowdown.KEYS_BY_KIND:
        return svc._cannot_answer(
            f"no drop metric for kind {picked.get('kind')!r}",
            f"'{picked['name']}' 은(는) {picked.get('kind')} 종류라 패킷 드롭 지표(VM·호스트의 net|dropped*)가 없습니다.",
            prefix=False)
    # "esx08 VM 패킷 드롭 있어?" 인데 esx08 은 호스트뿐: 판정 문장 앞에 같은 줄로 밝힌다(리뷰 636-2). 따로 한 줄로 두었을 때는
    # 좁은 상한에서 `verdict` 가 빠지면 "reply 의 첫 줄을 그대로 옮겨라" 가 판정이 아니라 이 줄을 가리켰고(#462 의 보호가 다른
    # 줄에 걸림), 넓은 상한에서는 이 줄이 verdict 와 reply 로 두 번 나갔다(리뷰 636b-3). 길이는 아래 사다리가 함께 잰다.
    # "esx08 VM 패킷 드롭 있어?" where esx08 is a host only: said in front of the verdict, on the same line. As a line of
    # its own, once a tight cap dropped `verdict` the "copy line one of `reply`" instruction pointed at this line and
    # not at the verdict (#462's guard on the wrong line), and under a wide cap it went out twice (review 636b-3).
    # The ladder below measures it with the rest.
    kind_note = slowdown.kind_note(target, picked)
    lead = f"{kind_note} " if kind_note else ""
    now = int(time.time() * 1000)
    # 날짜가 담지 못하는 기간("지난 ９９９９９９９일")을 period_of 는 "기간 없음" 으로 받아 "지난 24시간(기본)" 표를 냈다 -- 이 길은
    # ops_get_metric·ops_top_n 에서 `_unread_time` 보다 먼저라 그 문을 지나지 않는다(리뷰 R806-2). 못 읽은 대목을 말한다.
    # A period no datetime holds ("지난 ９９９９９９９일") reached period_of as "no period" and came back as the default
    # 24-hour table: on ops_get_metric / ops_top_n this route runs before `_unread_time`'s door (review R806-2).
    off = svc._off_calendar(request, now)
    if off is not None:
        return svc._cannot_answer(
            f"period {off!r} starts before 1970, is zero-length or does not fit a date; refusing to fall back to a default period.",
            f"'{off}' 부분을 3일 전부터, 지난 24시간, 지난 7일 같은 형식으로 바꿔 다시 물어봐 주세요.")
    # "지난 7일 평일 esx08 패킷 드롭": 요일을 거르지 않은 온 7일의 수였다. / The count of all seven days, with no word of the weekdays.
    from . import overall, phrases
    mask = None if phrases.LEARNT_OFF.get() else overall.unmet_mask(svc, request)
    if mask is not None:
        return svc._time_of_day_refusal(mask, request, name)
    # "sc-fill01 5년 전부터 패킷 드롭 있어?" 는 "지난 24시간(기본)" 표가 됐다 -- ops_query 는 문 앞에서 거절한다. 이 꼴만 같은
    # 거절로(#767 O-50; 다른 못 읽은 기간 말은 main 그대로 -- slowdown._YEARS_AGO 의 주석, 리뷰 R809-4).
    # "… 5년 전부터 패킷 드롭 있어?" came back as the default 24-hour table where ops_query refuses at its door. Only this
    # shape gets the same refusal (#767 O-50); any other unread period phrase is main's (see slowdown._YEARS_AGO).
    if slowdown._YEARS_AGO.search(request or "") and not slowdown._AGO.search(request or ""):
        unread = svc._unread_time(request, name=name)
        if unread is not None:
            return unread
    begin, end, period_label = period_of(svc, request, now)
    if not svc._FIRST_MS <= begin <= svc._LAST_MS:
        # 느려짐과 같은 "N일 전부터"(_AGO)에 날짜가 담지 못하는 수: "sc-fill01 999…9일 전부터 패킷 드롭 있어?"(3,000자리)가
        # 10^3000 ms 전부터의 창을 Operations 에 묻고, 그 수를 숫자로 두 번 적은 no_data 로 답했다 -- 상한 2,800 에서 3,657자,
        # 그리고 아무도 뜻하지 않은 기간에 "데이터 없음"(#767 O-40·O-41). slowdown.answer 처럼 못 읽었다고 답한다.
        # The same "N일 전부터" slowdown reads (_AGO) with a count no date holds: "sc-fill01 999…9일 전부터 패킷 드롭 있어?"
        # (3,000 digits) asked Operations for a window starting 10^3000 ms ago and answered no_data with the count
        # written out twice as a number -- 3,657 characters under a cap of 2,800, and "no data" for a period nobody
        # can mean (#767 O-40·O-41). Unread is said instead, as slowdown.answer says it.
        said = period_label if len(period_label) <= 30 else f"{period_label[:12]}…{period_label[-8:]}"
        return svc._cannot_answer(
            f"period {said!r} does not fit a date; refusing to fall back to a default period.",
            f"'{said}' 부분을 3일 전부터, 지난 24시간, 지난 7일 같은 형식으로 바꿔 다시 물어봐 주세요.")
    # 3일까지는 5분 원본(최대 864점 -- 응답의 목록은 1000개에서 잘린다, api_client.redact)을 받아 여기서 합치고, 그 위는
    # 서버의 1시간 SUM 롤업으로 수만 받는다(비율은 합이 뜻 없어 안 읽는다). 3시간 이하는 5분 칸 그대로, 그 위는 1시간 칸.
    # Up to three days: raw 5-minute samples (at most 864 -- lists are cut at 1000 by api_client.redact) summed here;
    # longer: the server's hourly SUM roll-up of the counts only (a summed percentage means nothing, so it is not read).
    hourly = end - begin > 3 * 86400000
    series = await _series(svc, picked["id"], begin, end, hourly)
    width = SAMPLE_MS if end - begin <= 3 * HOUR_MS else HOUR_MS
    unit = "5분" if width == SAMPLE_MS else "1시간"
    rows, data, unread = [], {}, []
    # 수신 드롭 수가 없고 비율은 있으면 수신은 비율로 판정한다(모듈 머리말, #462). 표 행은 "수 없음" 이라고 밝히되 판정 밖은 아니다.
    # Without the rx count but with the ratio, rx is judged on the ratio (module docstring, #462): the row says there is no
    # count, but rx is not outside the verdict.
    # VM 만이다(리뷰 R711b-1): 랩 호스트는 수신 수가 있다(머리말) -- 호스트의 수신 수가 안 온 것은 "메트릭에 없음" 이 아니라 이번에
    # 읽지 못한 것이라 규칙 1 대로 판정 밖에 둔다. 관리자 결정(11-17 13:44)도 VM 답의 문구다.
    # VMs only (review R711b-1): lab hosts have the rx count (docstring), so a host's missing rx is an unread metric, not one
    # the metric set lacks -- outside the verdict by rule 1. The admin's decision (11-17 13:44) is wording for VM answers.
    rx_via_pct = (not (series.get(RX) or []) and bool(series.get(PCT) or []) and not hourly
                  and picked.get("kind") == "VirtualMachine")
    raw: Dict[str, float] = {}
    for key, label, is_count in KEYS:
        pts = series.get(key) or []
        if hourly and not is_count:
            unread.append(label)
            rows.append(f"| {label} | 3일 넘는 기간은 읽지 않음(not read over 3 days) | - | - |")
            continue
        if not pts:
            if key == RX and rx_via_pct:
                rows.append(f"| {label} | 수 없음 -- 드롭 비율로 판정(no count; judged by the ratio) | - | - |")
                continue
            unread.append(label)
            rows.append(f"| {label} | 읽지 못함(not read) | - | - |")
            continue
        if is_count:
            total = sum(x for _, x in pts)
            raw[key] = total
            cells = _buckets(pts, width)
            hot = [(t, x) for t, x in cells if x > 0]
            peak_t, peak_x = max(cells, key=lambda p: (p[1], -p[0]))
            # data 의 수도 0 이 아닌 값을 0 으로 적지 않는다(리뷰 R711c-2). / No non-zero count written 0 in data either.
            data[key] = {"total": _kept(total, 1), "samples": len(pts), "intervals_with_drops": len(hot),
                         "peak": {"at": slowdown.kst(peak_t), "count": _kept(peak_x, 1)}}
            when = ", ".join(f"{slowdown.kst(t)[6:]} {_n(x)}" for t, x in sorted(hot, key=lambda p: -p[1])[:4])
            peak_txt = f"{slowdown.kst(peak_t)} {_n(peak_x)}개" if hot else "-"
            rows.append(f"| {label} | {_n(total)}개 | {peak_txt} | {len(hot)}/{len(cells)}" + (f" ({when})" if hot else "") + " |")
        else:
            peak_t, peak_x = max(pts, key=lambda p: (p[1], -p[0]))
            over = [p for p in pts if p[1] > 0]
            raw[key] = peak_x
            data[key] = {"max_pct": _kept(peak_x, 6), "samples": len(pts), "samples_over_zero": len(over),
                         "peak": {"at": slowdown.kst(peak_t), "pct": _kept(peak_x, 6)}}
            peak_txt = f"{slowdown.kst(peak_t)} {_pct(peak_x)}" if over else "-"
            rows.append(f"| {label} | 최대 {_pct(peak_x)} | {peak_txt} | {len(over)}/{len(pts)} 표본 |")
    # 송신 드롭이 있는데 비율이 내내 0 이면 그 비율은 송신도, 수신도 세지 않은 것이다 -- 그 비율로 "수신 없음" 이라고 하지 않는다(리뷰 R711-3).
    # Tx drops with the ratio at 0 throughout: that ratio counted neither, so it cannot say "no rx drops" (review R711-3).
    # 판정은 반올림 전 합으로(리뷰 R711b-2: 송신 0.04 가 round(…, 1) 로 0 이 되어 "수신 드롭이 있다고 판단" 이 나갔다).
    # The decision uses the unrounded sums (review R711b-2: a 0.04 tx sum rounded to 0 and "rx drops" went out).
    tx_seen = raw.get(TX, 0) > 0
    ratio_doubt = rx_via_pct and tx_seen and raw.get(PCT, 0) == 0
    if ratio_doubt:
        rx_via_pct = False
        rows[0] = f"| {KEYS[0][1]} | 수 없음 -- 송신 드롭이 있는데 드롭 비율이 0% 라 비율로 판정하지 않음 | - | - |"
    if not data:
        return slowdown.noted({"ok": True, "status": 200, "data": [], "error": "no_data",
                "detail": f"{picked['name']} 의 {RX}·{TX}·{PCT}(+대체 이름) 가 비어 있음.",
                "suggested_reply": (f"{picked['name']} 의 패킷 드롭 지표(수신·송신·드롭 비율)를 Operations 에서 읽지 못했습니다 -- "
                                    "값이 0 이라는 뜻이 아닙니다. 수집 대상인지(VMWARE 어댑터, 네트워크 지표 사용)를 확인하세요."),
                "used": {"op_id": "post_suite_api_api_resources_stats_query", "resource": picked["name"],
                         "resolved_kind": picked["kind"], "statKey": [k for k, *_ in KEYS], "period": [begin, end]}}, kind_note)
    # 판정은 반올림 전 값으로: 0.0000004% 가 round(…, 6) 로 0 이 되어 표에는 0.00000040% 가 있는데 "수신 드롭이 없다고
    # 판단" 이 나갔다(리뷰 R711c-1). raw 의 PCT 는 최대값이라 수의 합에 넣지 않는다.
    # The decision uses unrounded values: 0.0000004% rounded to 0 and "no rx drops" went out beside a table showing it
    # (review R711c-1). raw's PCT is a maximum, not part of the count sum.
    count_total = sum(v for k, v in raw.items() if k != PCT)
    pct_max = raw.get(PCT) if PCT in data else None
    seen = count_total > 0 or (pct_max or 0) > 0
    basis = [label for key, label, _ in KEYS if key in data]
    # 못 읽은 지표는 판정 문장의 꼬리가 아니라 머리에 둔다. "드롭 없음(0 …). 수신(rx) 은 읽지 못해 판정 밖" 이라고 적었더니
    # 159 의 모델이 첫 문장만 옮겨 "드롭은 발생하지 않았습니다" 로 답했다(#462, 11-10) -- 확인 못 한 것을 "없다" 로 만든 꼴.
    # 드롭이 있을 때는 "있음" 이 먼저(위험한 쪽이 머리), 못 읽은 것은 그 뒤.
    # Unread metrics lead the verdict instead of trailing it: with "no drops (0 …). rx not read" the 159 model copied the first
    # clause only and said "no drops occurred" (#462) -- what was not checked became "none". When drops were seen, "seen" leads
    # (the risky part first) and the unread part follows.
    unread_txt = ""
    if unread:
        unread_txt = f"{'·'.join(unread)} 은 읽지 못해 판정 밖(not read, not zero)"
    # 수신 드롭 수가 없는 VM(랩의 모든 VM): #481 까지는 "비율이 수신을 세는지 확인하지 못함" 이라 수신을 판정 밖에 두었다. 158 의
    # 호스트 자료로 비율이 수신을 세는 것을 확인했으므로(모듈 머리말, #462) 비율 0 은 수신 드롭 0 이고, 비율이 0 을 넘는데 송신이
    # 0 이면 수신 쪽 드롭이다. 그 근거를 판정 문장에 같이 적는다 -- 사용자가 "수신 수는 없는데 왜 없다고 하나" 를 알 수 있게.
    # A VM without the rx count (every lab VM): until #481 rx stayed outside the verdict as "whether the ratio counts rx is
    # unverified". The 158 host data showed it does (module docstring, #462), so ratio 0 means rx drops 0, and a ratio above 0
    # with tx at 0 means drops on the receive side. The reason goes into the verdict so the reader sees why rx counts as judged.
    # 관리자 문구(11-17 13:44): 결론은 판정 줄 머리에 그대로 두고, 근거는 그 뒤에 "<VM> 의 수신 드롭 수는 메트릭에 없는 수치입니다. 이
    # <VM> 의 드롭 비율이 X% 이기 때문에 수신 드롭이 있다/없다고 판단합니다." "있다" 는 송신을 읽었고 0 일 때만이다(F1 과 같은 조건).
    # The admin's wording (11-17 13:44): the conclusion still leads the verdict line, the reason follows; "there are rx drops"
    # only with tx read and at 0 (the F1 condition).
    who = "VM"
    no_count = NO_RX_COUNT.format(who=who)
    tx_read_zero = TX in raw and raw[TX] == 0
    rx_txt = ""
    if rx_via_pct:
        sparse = ""
        expected = max(1, (end - begin) // SAMPLE_MS)
        if data[PCT]["samples"] * 2 < expected:
            # 비율 표본이 기간의 5분 칸 수의 절반도 안 되면 그 수를 적는다(리뷰 R711-2; 송신과 견주면 송신을 못 읽었을 때 빠졌다, R711b-3).
            # 관리자 문장의 마침표는 그대로 두고 그 뒤에 적는다(R711b-3).
            # Fewer ratio samples than half the window's 5-minute slots: the count is said (review R711-2; measured against tx
            # it went missing when tx was unread, R711b-3), after the admin's sentence and its full stop.
            sparse = f". 드롭 비율 표본 {data[PCT]['samples']}개(이 기간 5분 칸 {expected}개 중)"
        if not (pct_max or 0) > 0:
            rx_txt = f"{no_count}. " + RX_BY_PCT.format(who=who, pct=_pct(0), verdict="없다") + sparse
        elif tx_read_zero:
            rx_txt = f"{no_count}. " + RX_BY_PCT.format(who=who, pct=_pct(pct_max), verdict="있다") + sparse
        elif tx_seen:
            rx_txt = f"{no_count}. 송신 드롭도 있어 드롭 비율 {_pct(pct_max)} 가 수신 드롭인지는 가리지 못합니다"
        else:
            rx_txt = no_count
    elif ratio_doubt:
        rx_txt = f"{no_count}. 송신 드롭이 있는데 드롭 비율이 0% 라 수신은 판정 밖(not judged)"
    if seen:
        parts = [f"{label} {_n(raw[key])}개" for key, label, is_count in KEYS if is_count and key in data]
        if pct_max is not None:
            parts.append(f"드롭 비율 최대 {_pct(pct_max)}")
        verdict = "드롭 있음(drops seen) -- " + ", ".join(parts)
        # "수신 드롭이 있다고 판단" 은 송신을 읽었고 그 합이 0 일 때만이다(tx_read_zero). 송신 키가 안 오면 count_total 은 빈 합 0 이라,
        # 못 읽은 송신이 0 으로 읽혀 한 줄에 "송신이 0 이니 수신 쪽 드롭. 송신(tx) 은 읽지 못해 판정 밖" 이 같이 나갔다(관리자 QA #711 F1).
        # 송신을 못 읽었으면 방향을 말하지 않고, 가리지 못한다고 적는다.
        # "there are rx drops" only with tx read and its total 0 (tx_read_zero). Without the tx key count_total is an empty
        # sum, 0, so the unread tx read as zero and one line said both "tx is 0, so rx-side" and "tx not read" (admin QA on
        # #711, F1). With tx unread no direction is named, and the line says it cannot be told.
        if rx_txt:
            verdict += f". {rx_txt}"
        if unread_txt:
            verdict += f". {unread_txt}"
            if rx_via_pct and (pct_max or 0) > 0 and TX not in data:
                verdict += " -- 수신·송신 어느 쪽 드롭인지는 가리지 못함(direction not known)"
    elif unread_txt:
        verdict = f"{unread_txt}; 읽은 {'·'.join(basis)} 기준 드롭 없음(0)" + (f" -- {rx_txt}" if rx_txt else "")
    else:
        verdict = f"드롭 없음(0, {'·'.join(basis)} 기준)" + (f" -- {rx_txt}" if rx_txt else "")
    verdict = f"판정(Verdict): {verdict}."
    # 판정 줄이 첫 줄이다 -- 모델은 첫 줄을 옮기고 둘째 줄부터는 줄여 쓴다(#462). 기간·단위 줄은 그 다음.
    # The verdict is line one: the model carries the first line and condenses from the second on (#462). Period line next.
    head = (f"{lead}{picked['name']} {verdict}\n"
            f"네트워크 패킷 드롭(packet drops) -- {period_label} "
            f"{slowdown.kst(begin)} ~ {slowdown.kst(end)} KST, "
            + ("Operations 5분 값의 1시간 합계(서버 롤업 SUM)" if hourly else f"Operations 5분 값을 {unit} 칸으로 합산")
            + ".")
    table = ("| 지표(Metric) | 합계/최대(Total·Max) | 가장 많은 때(Peak) | 드롭 있는 칸/전체(Intervals with drops) |\n"
             "|---|---|---|---|\n" + "\n".join(rows))
    # 랩의 호스트 값이 0.3개처럼 소수로 온다 -- Operations 가 20초 표본을 평균해 5분 값으로 두면 "합계" 는 실제 패킷 수보다
    # 작다. vCenter 성능 차트와 대조하기 전까지 그렇게 적는다(관리자 QA #430 "확인 못 한 것").
    # Lab host values arrive as 0.3: if Operations averages 20-second samples into the 5-minute value the "total" is
    # below the real packet count. Said as such until checked against the vCenter performance chart (admin QA on #430).
    tail = (("드롭이 0 이 아니면: 수신은 게스트 vNIC 드라이버·링 버퍼와 호스트 물리 NIC, 송신은 업링크·MTU 를 본다. "
             "어느 포트인지는 Operations 가 모른다(포트 통계는 vCenter·NSX). ") if seen else "")
    tail += ("수(개)는 Operations 5분 값을 더한 것 -- 20초 표본의 평균이면 실제 패킷 수보다 작을 수 있음"
             "(vCenter 성능 차트와 미대조, unverified).")
    out = {"status": "ok", "ok": True,
           "reply": head + "\n\n" + table + "\n\n" + tail,
           "data": {"target": picked["name"], "period": [begin, end], "drops": data, "unread": unread, "rx_via_pct": rx_via_pct},
           # #462: "Print `reply` as is" 만으로는 모델이 첫 줄을 제 말로 바꿨다 -- 베낄 문장을 값으로 따로 주고, 그 문장을 첫 줄로
           # 쓰라고 못 박는다. / "Print `reply` as is" alone did not stop the model rewriting line one (#462): hand it the
           # sentence to copy as a value and pin it as the first line.
           "verdict": f"{lead}{picked['name']} {verdict}",
           "note": ("Your FIRST line must be `verdict` copied word for word -- including the '읽지 못해 판정 밖(not read)' "
                    "part when present; never shorten it to '드롭 없음' / 'no drops'. Then print `reply` as is (table and all)."),
           "used": {"op_id": "post_suite_api_api_resources_stats_query", "resource": picked["name"],
                    "resolved_kind": picked["kind"], "statKey": [k for k, *_ in KEYS],
                    "rollUp": "HOURS SUM (server)" if hourly else "5min raw, summed here",
                    "bucket": unit, "period": [begin, end]},
           # 비율로 수신을 본 답의 첫 칩은 비율을 읽는 기간이어야 한다 -- 7일은 비율을 읽지 않아 수신이 판정 밖이 된다(리뷰 R711-4).
           # When rx was judged on the ratio the first chip is a window that reads the ratio: 7 days does not (review R711-4).
           # 지금 창이 그 칩의 창이면 다른 창을 준다(리뷰 R711b-6: "지난 3일" 답의 첫 칩이 같은 질문이었다).
           # A chip for the window just answered becomes another window (review R711b-6).
           "next": [f"{picked['name']} 지난 {_other_window(end - begin, rx_via_pct)} 네트워크 드롭",
                    f"{picked['name']} 네트워크 사용량 지난 24시간 추이",
                    f"{picked['name']} 어제부터 느려졌어"]}
    from .tools import wire_len
    # 사다리: data 제거 -> 표 제거 -> 조언 줄 제거 -> 칩 제거. 판정 줄(합계)은 끝까지 남는다.
    # Ladder: drop data, then the table, then the advice line, then the chips. The verdict line stays.
    if wire_len(out) > cap:
        out.pop("data", None)
    if wire_len(out) > cap:
        out["reply"] = head + "\n\n" + tail
        out["used"]["shrunk"] = "table dropped (over cap)"
    if wire_len(out) > cap:
        out["reply"] = head
        out["used"]["shrunk"] = "table and advice dropped (over cap)"
    if wire_len(out) > cap:
        out.pop("next", None)
    if wire_len(out) > cap:
        # 좁은 상한에서는 `verdict` 값을 빼고 note 만 짧게 -- 답의 첫 줄이 이미 그 문장이다(#462; 종류 안내가 있으면 그것까지
        # 한 줄이다, 636b-3).
        # Under a tight cap drop the `verdict` value and shorten the note: line one of the reply already is that sentence
        # (the kind remark included, on that same line).
        out.pop("verdict", None)
        out["note"] = "Copy the FIRST line of `reply` word for word as your first line (never shorten it to '드롭 없음'), then the rest as is."
    # 마지막 단(리뷰 R711-1): 긴 이름·종류 안내·관리자 문구가 겹치면 위 단을 다 지나도 1000 을 넘었다. note 를 가장 짧게, used 를
    # 이름만, 그다음 기간 줄을 뺀다 -- 판정 줄은 끝까지 남는다.
    # Last rungs (review R711-1): a long name, the kind remark and the admin's wording together stayed over 1000 after every
    # rung above. The shortest note, `used` down to its name, then the period line -- the verdict line stays.
    if wire_len(out) > cap:
        out["note"] = "Copy line 1 of `reply` word for word first."
    if wire_len(out) > cap:
        out["used"] = {"op_id": out["used"]["op_id"], "resource": picked["name"], "shrunk": "over cap"}
    if wire_len(out) > cap:
        out["reply"] = out["reply"].split("\n", 1)[0]
    return out


async def _series(svc, rid: str, begin: int, end: int, hourly: bool = False) -> Dict[str, List[Tuple[int, float]]]:
    """세 키(+대체 이름)의 5분 원본 한 호출. 롤업은 여기서 하지 않는다 -- 수는 합(SUM), 비율은 최대(MAX)라 한 rollUpType 으로
    둘 다 맞게 받을 수 없어 원본을 받아 answer() 가 센다. hourly 면 수 두 키만 서버의 1시간 SUM 으로(3일 초과, 1000점 상한).
    One call for the three keys (+ alternates) at raw 5-minute granularity. No server roll-up: counts need SUM and the
    percentage needs MAX, which one rollUpType cannot give, so answer() folds the raw samples itself. With `hourly`
    (over three days, the 1000-item cap) only the two counts are read, as the server's hourly SUM."""
    asked: List[str] = []
    for key, _, is_count in KEYS:
        if hourly and not is_count:
            continue
        asked.append(key)
        asked += [a for a in ALT.get(key, ()) if a not in asked]
    interval = ({"rollUpType": "SUM", "intervalType": "HOURS", "intervalQuantifier": 1} if hourly
                else {"rollUpType": "AVG", "intervalType": "MINUTES", "intervalQuantifier": 5})
    out = await svc.invoke_api(
        "post_suite_api_api_resources_stats_query",
        body={"resourceId": [rid], "statKey": asked, "begin": begin, "end": end, **interval},
        budget=4_000_000)
    fold = {a: key for key, *_ in KEYS for a in ALT.get(key, ())}
    got: Dict[str, List[Tuple[int, float]]] = {}
    alt_got: Dict[str, List[Tuple[int, float]]] = {}
    payload = out.get("data") if isinstance(out, dict) else None
    if not isinstance(payload, dict) or not payload.get("values"):
        from .tools import log
        log.info("netdrop stats/query %s: no values (%s)", rid,
                 (out.get("error") or out.get("detail") or out.get("status")) if isinstance(out, dict) else type(out).__name__)
        return got
    for v in payload.get("values") or []:
        for s in ((v.get("stat-list") or {}).get("stat") or []):
            key = ((s.get("statKey") or {}).get("key")) or ""
            pts = [(int(t), float(x)) for t, x in zip(s.get("timestamps") or [], s.get("data") or [])
                   if isinstance(t, (int, float)) and isinstance(x, (int, float))]
            if key in fold:
                if pts:
                    alt_got.setdefault(fold[key], pts)
                continue
            if key and pts:
                got.setdefault(key, []).extend(pts)
    for k, pts in alt_got.items():
        if k not in got:
            got[k] = pts
    for k in got:
        got[k].sort()
    return got
