"""추이(trend) 답의 재료: 구간 묶음 표, 글자 스파크라인, Mermaid 선 그래프, 두 기간 비교.

tools.py 의 지표 경로(_metric_core)가 부른다. 시계열을 받아 표 행을 만드는 순수 함수만 둔다 --
REST 를 부르지 않으므로 대역 없이 시험한다.

왜 따로 두나: "ks-mgmt-cl01 지난 24시간 메모리 사용률 추이" 가 평균·최소·최대 한 줄로 나갔다
(2026-10-19 개발자 A, BVX-Agent). 288개 점을 한 줄로 접으면 흐름이 사라진다 -- 추이는 시간에 따른
변화이므로 구간마다 한 줄, 그리고 그릴 수 있는 곳(Open WebUI 는 mermaid 코드 블록을 그림으로 보인다)
에서는 그래프로.
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Dict, List, Optional, Sequence, Tuple

from .chartfit import chart_init, lean_init, thin_labels

KST = _dt.timezone(_dt.timedelta(hours=9))
HOUR = 3600 * 1000
DAY = 24 * HOUR
# 구간 길이 후보. 12칸 안팎이 되도록 가장 짧은 것을 고른다(24시간 -> 2시간 x 12).
_STEPS = (HOUR, 2 * HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR, DAY, 2 * DAY, 7 * DAY, 30 * DAY)
_BARS = "▁▂▃▄▅▆▇█"


# 축 제목: X "시간 (KST, 2시간 평균)", Y "CPU 사용률 (%)". 제목이 세로 여백을 잡아 주므로 이것이 없으면
# Open WebUI 에서 아래 라벨 줄이 잘린다(159 화면, 2026-11-03, #229).
# Axis titles: X "시간 (KST, 2시간 평균)", Y "CPU 사용률 (%)" -- the title is what reserves the label row.
_STEP_WORD = {HOUR: "1시간", 2 * HOUR: "2시간", 3 * HOUR: "3시간", 6 * HOUR: "6시간", 12 * HOUR: "12시간",
              DAY: "1일", 2 * DAY: "2일", 7 * DAY: "1주", 30 * DAY: "30일"}


def _step_word(step_ms: int) -> str:
    return _STEP_WORD.get(step_ms) or (f"{step_ms // 60000}분" if step_ms % 60000 == 0 else f"{step_ms // 1000}초")


def x_title(step_ms: int) -> str:
    return f"{'날짜' if step_ms >= DAY else '시간'} (KST, {_step_word(step_ms)} 평균)"


# 제목 앞뒤의 겹낫표(책 제목 표기) -- 선그래프 제목이 눈에 띄게. / Corner brackets round the title so it stands out.
TITLE_OPEN = "『 "
TITLE_CLOSE = " 』"


# 읽는 법은 평문 한 줄이고 앞에 ※ 를 붙인다. 가운데 정렬은 159 의 Open WebUI 에서 되지 않았다: HTML 은 태그가 글자로 보였고,
# 앞에 채운 보이지 않는 공백은 모델이 옮겨 쓰며 지웠고, 한 칸짜리 표(`:---:`)는 머리글이 굵은 글씨로 왼쪽에 붙었다(2026-11-04).
# The line is plain text led by ※. Centring did not work in the 159 WebUI: HTML tags printed as text, invisible padding was dropped by the
# model, and a one-cell table rendered as a bold left-aligned header.
CAPTION_MARK = "※ "

# 그래프 위·아래 빈 줄(2026-11-04 사용자: 위 아래 답변과 구분되게). 마크다운은 빈 줄을 여럿 두어도 하나로 접으므로, 보이는 한 줄은
# `&nbsp;` 만 있는 문단이다 -- HTML 태그가 아니라 글자 참조라 159 의 Open WebUI 에서도 태그처럼 찍히지 않는다.
# 보이는 대로 되는지는 159 에서 본다. 안 되면 이 값을 "" 로 바꾸면 된다(앞뒤가 평범한 문단 사이 빈 줄로 돌아간다).
# One visible blank line above and below the chart. Markdown folds repeated blank lines into one, so the line is a paragraph
# holding only a character reference (not an HTML tag). Set to "" to go back to plain paragraph breaks.
# 159 11-04 (dev-A): Open WebUI printed the `&nbsp;` as text on the screen, and an invisible character is dropped by the model: now "".
SPACER = ""


def above(text: str) -> str:
    """그래프 앞에 둘 위쪽 빈 줄. / The blank line that opens the chart's block."""
    return (SPACER + "\n\n" if SPACER else "") + text


def below(text: str) -> str:
    """그래프(와 읽는 법) 뒤에 이어질 것이 있을 때만 붙이는 아래쪽 빈 줄. / The closing blank line, only when more follows."""
    return text + ("\n\n" + SPACER if SPACER else "")


def caption(step_ms: int, metric: str, unit: str) -> str:
    """그래프 바로 아래 한 줄: 가로·세로가 무엇이고 한 점이 무엇인지. 변화 시점 그래프(slowchart)의 "읽는 법:" 과 같은 문형.

    숫자는 싣지 않는다 -- 그림에서 값을 읽어 적으면 모델이 틀린 숫자를 쓴다(#153). 읽는 법만이다.
    선이 여럿일 때의 색은 제목이 이미 적는다(CPU(파랑) · 메모리(빨강)).
    One line under the chart, in the onset chart's "읽는 법:" form: what the axes are and what a point is. No numbers.
    """
    lead = "날짜" if step_ms >= DAY else "시간"
    axis = y_title(metric, unit) if (metric or "").strip() else (f"값({unit})" if unit else "값")
    line = f"읽는 법: 가로는 {lead}(KST), 한 점은 {_step_word(step_ms)} 평균, 세로는 {axis}입니다."
    return CAPTION_MARK + line


def y_title(metric: str, unit: str) -> str:
    metric, unit = (metric or "").strip(), (unit or "").strip()
    if metric and unit:
        return f"{metric} ({unit})"
    return metric or unit or "value"


def _q(text: str) -> str:
    """mermaid 따옴표 안에 넣는 글: 큰따옴표는 작은따옴표로. / Text inside mermaid quotes: ' for ".'"""
    return text.replace('"', "'")


def pick_step(span: Tuple[int, int], target: int = 12) -> int:
    width = max(1, span[1] - span[0])
    for step in _STEPS:
        if width / step <= target:
            return step
    return _STEPS[-1]


def _label(ms: int, step: int) -> str:
    d = _dt.datetime.fromtimestamp(ms / 1000, KST)
    if step < DAY:
        return d.strftime("%m-%d %H:%M")
    return d.strftime("%m-%d")


def _short(ms: int, step: int, span_ms: int) -> str:
    """축·표의 짧은 이름. 하루를 넘는 기간의 시각 칸은 날짜도 -- "00:00" 이 여러 번 나와 mermaid 축이
    한 칸으로 합쳤다(QA 7c5bad6 M6)."""
    full = _label(ms, step)
    if step >= DAY:
        return full
    return full if span_ms > 26 * HOUR else full[-5:]


def buckets(series: Sequence[Tuple[int, float]], span: Tuple[int, int],
            bucket_ms: int = 0, target: int = 12) -> Tuple[int, List[Dict[str, object]]]:
    """(구간 길이, [{start, end, avg, max, min, n}]) -- 점이 없는 구간은 뺀다.

    bucket_ms: 받은 점이 묶음이면 그 길이. 묶음 시각은 구간 끝이라 그만큼 빼서 시작 시각으로 센다."""
    step = pick_step(span, target)
    # 구간 경계는 KST 의 정시·0시에 맞춘다("21:49 ~ 23:49" 보다 "22:00 ~ 00:00" 이 읽힌다).
    off = 9 * HOUR
    base = ((span[0] + off) // step) * step - off if step <= DAY else span[0]
    groups: Dict[int, List[float]] = {}
    for t, x in series:
        at = t - bucket_ms
        if not span[0] - bucket_ms <= at < span[1]:
            continue                    # 기간 밖의 점(묶음 경계에 걸린 것)은 세지 않는다
        groups.setdefault(int((at - base) // step), []).append(x)
    rows = []
    for k in sorted(groups):
        xs = groups[k]
        a = base + k * step
        if a + step <= span[0]:
            continue        # 기간 앞에서 끝난 묶음("22:15 ~ 18:00" 행, QA M6)
        rows.append({"start": max(a, span[0]), "end": min(a + step, span[1]), "avg": sum(xs) / len(xs),
                     "max": max(xs), "min": min(xs), "n": len(xs)})
    return step, rows


def sparkline(values: Sequence[float]) -> str:
    """▁▂▃▅▇ 같은 한 줄 그림. 그래프를 그리지 못하는 화면에서도 흐름이 보인다."""
    if len(values) < 3:
        return ""           # 두 칸은 "▁█" 로 급변처럼 보인다(QA L6)
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        return _BARS[3] * len(values)
    return "".join(_BARS[min(len(_BARS) - 1, int((v - lo) / (hi - lo) * (len(_BARS) - 1) + 0.5))]
                   for v in values)


def table_rows(step: int, rows: List[Dict[str, object]], unit: str, span_ms: int = 0) -> List[Dict[str, object]]:
    u = f", {unit}" if unit else ""
    return [{"구간(KST)": f"{_label(r['start'], step)} ~ {_label(r['end'], step)[-5:] if step < DAY else _label(r['end'], step)}",
             f"평균(avg{u})": round(r["avg"], 2), f"최대(max{u})": round(r["max"], 2)} for r in rows]


_COLOR = "#2563eb"


def mermaid(title: str, step: int, rows: List[Dict[str, object]], unit: str, span_ms: int = 0,
            metric: str = "", lean: bool = False) -> str:
    """Mermaid xychart-beta 선 그래프 한 블록. Open WebUI 는 ```mermaid 를 그림으로 그린다.

    크기·눈금 글자·축 이름 여백은 변화 시점 그래프와 같은 `chartfit` 를 쓴다: 159 에서 CPU·메모리·디스크 추이의
    가로축 이름이 잘리고 세로축 이름이 눈금 숫자와 겹쳤다(2026-11-03). lean=True 는 상한이 빠듯할 때의 짧은 init 줄.
    Same canvas, label thinning and title padding as the onset chart; lean=True is the short init line for a tight cap."""
    if len(rows) < 3:
        return ""
    labels = ", ".join(f'"{x}"' for x in thin_labels([_short(r["start"], step, span_ms) for r in rows]))
    vals = ", ".join(f"{r['avg']:.2f}" for r in rows)
    lo = min(r["min"] for r in rows)
    hi = max(r["max"] for r in rows)
    pad = max((hi - lo) * 0.1, 0.5)
    y0, y1 = max(0.0, lo - pad), hi + pad
    # % 축은 100 에서 자른다 -- 단, 값이 100 을 넘지 않을 때만. 중첩 ESXi VM 의 메모리 사용률 150.9%
    # (over-commit) 에서 축이 "150.4 --> 100.0" 으로 뒤집혀 선이 바닥에 깔렸다(159 화면, 10-27·10-29).
    # The % axis stops at 100 only while the values stay under it; an over-committed VM at 150.9% got
    # an inverted axis that drew no line (159, 2026-10-27 and 2026-10-29). The same fix arrived on both
    # branches (dev/1103 and main #105) with the note written twice; one note, both dates.
    if unit == "%" and hi <= 100.0:
        y1 = min(100.0, y1)
    safe = title.replace('"', "'")
    # 선 색을 정한다: Open WebUI 기본 테마에서 선이 연보라로 거의 안 보였다(159 화면, 2026-10-19).
    init = chart_init(_COLOR)
    if lean:
        init = lean_init("```mermaid\n" + init)[len("```mermaid\n"):]
    return ("```mermaid\n" + init + "xychart-beta\n"
            f'  title "{TITLE_OPEN}{safe}{TITLE_CLOSE}"\n'
            f'  x-axis "{x_title(step)}" [{labels}]\n'
            f'  y-axis "{_q(y_title(metric, unit))}" {y0:.1f} --> {y1:.1f}\n'
            f"  line [{vals}]\n```")


# ---- 두 기간 비교 -----------------------------------------------------------------------------
# "ks-mgmt-cl01 클러스터의 지난주 대비 이번 주 메모리 사용률 변화는?" 가 지난주 한 기간의 평균 한 줄로
# 나갔다(2026-10-19 A) -- "대비/와/vs" 앞뒤를 따로 읽어 두 줄로 놓는다.
_SPLIT = ("대비", "에 비해", "보다", "와 비교", "과 비교", " vs ", " versus ", "하고 비교")
# "과거 7일" 도 지난 기간이다(#767 O-53): "과거 7일 대비 지난 7일" 이 두 기간을 거꾸로 놓았다.
# "과거 7일" is a past period too (#767 O-53): "과거 7일 대비 지난 7일" put the two periods the wrong way round.
_PAST = re.compile(r"지난|저번|전주|전월|last|(?<![가-힣])과거\s*\d", re.I)


def split_periods(request: str, parse) -> Optional[Tuple[str, Tuple[int, int], str, Tuple[int, int]]]:
    """(앞 말, 앞 기간, 뒤 말, 뒤 기간) -- 앞뒤가 모두 기간으로 읽힐 때만."""
    low = request.lower()
    for word in _SPLIT:
        i = low.find(word)
        if i <= 0:
            continue
        a, b = request[:i], request[i + len(word):]
        pa, pb = parse(a), parse(b)
        if pa and pb:
            # 앞 기간이 뒤 기간과 겹치면(같아도) 같은 길이로 뒤 기간 바로 앞에 놓는다. "지난주"·"이번 주" 가
            # 둘 다 지난 7일이 되면서(2026-10-20 사용자 결정) "지난주 대비 이번 주" 가 같은 7일 두 줄이 됐다
            # -- 지난주는 그 앞 7일.
            # 밀어내는 쪽은 "지난/저번" 이 든 기간이다. 늘 앞 기간을 밀었더니 "이번 주 대비 지난주" 에서
            # 지난 7일에 "지난주" 이름표가 붙었다(2026-10-20 QA M1).
            # 겹침은 구간끼리 겹치는지로 본다. "pb[0] <= pa[0]" 로 보았더니 parse(b) 가 1ms 늦게 끝나면
            # 거짓이 되어 앞 기간을 다시 밀었다(QA 재검토, 빠르게 200번 중 약 3%).
            past = _PAST
            if pa[0] < pb[1] and pb[0] < pa[1] and past.search(b) and not past.search(a):
                pb = (pa[0] - (pb[1] - pb[0]), pa[0])
            elif pa[0] < pb[1] and pb[0] < pa[1] and pa[0] <= pb[0] + 60_000:
                pa = (pb[0] - (pa[1] - pa[0]), pb[0])
            if pa != pb:
                return a.strip(), pa, b.strip(), pb
    return None


def stats_of(series: Sequence[Tuple[int, float]], span: Tuple[int, int], bucket_ms: int = 0):
    xs = [x for t, x in series if span[0] <= t - bucket_ms < span[1]]
    if not xs:
        return None
    return {"avg": sum(xs) / len(xs), "min": min(xs), "max": max(xs), "n": len(xs)}
