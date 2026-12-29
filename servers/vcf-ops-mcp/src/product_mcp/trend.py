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
import time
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


# 전체 이력을 묻는 말. "전체" 한 낱말은 여러 객체를 뜻하기도 해서("전체 VM CPU 추이") 이 꼴로 붙은 것만 기간으로 읽는다(허용 목록).
# "전 기간" 은 "점검 전 기간" 이 따로 있어 문장 첫머리나 지표·이름 뒤에서만, "처음부터 다시 그려줘" 는 기간이 아니다.
# Words that ask for the whole history. A bare "전체" also means every object ("전체 VM CPU 추이"), so only these forms are a
# period (an allow-list). "전 기간" may be "the period before the check": only at the start or after a metric or a name.
_WHOLE_PERIOD = re.compile(
    r"(?<![가-힣a-z0-9])(?:"
    r"(?:지금까지\s*)?(?:수집된\s*)?(?:전체|모든)\s*(?:기간|이력|기록|히스토리|데이터(?=\s*(?:$|추이|추세|그래프|차트|기준|보여|로\s|를\s|의\s)))"
    r"|수집된\s*전체"
    r"|(?:(?<=사용률 )|(?<=사용량 )|(?<=메모리 )|(?<=온도 )|(?<=전력 )|(?<=지연 )|(?<=트래픽 )|(?<=[a-z0-9] )|(?<![^\s])(?<!\S\s))전\s*기간"
    r"|(?:(?<=추이 )|(?<=추이를 )|(?<=추세 )|(?<=그래프 )|(?<=그래프를 ))전체로"
    r"|처음부터(?!\s*(?:다시|새로))"
    r"|all[\s-]time|(?:entire|whole|full)\s+(?:history|period)|(?:since|from)\s+the\s+(?:very\s+)?beginning"
    r")(?![a-z])", re.I)
_SERIES_SAID = re.compile(r"추이|추세|그래프|차트|흐름|변화|trend|history|chart|graph", re.I)
_TURNED_DOWN = re.compile(r"\s*(?:동안)?(?:이|은|는|을|를|만)?\s*(?:말고|빼고|아니|아닌|대신|제외|없이)")


def whole_period(text: str) -> str:
    """문장이 전체 이력을 물었으면 그 말, 아니면 "". / The words that ask for the whole history, or ""."""
    said = " ".join((text or "").split())
    # "나머지 말고 처음부터 보여줘" 는 목록이고 "전체 데이터 이동" 은 유지보수 모드의 선택지다: 이 둘은 추이를 묻는 문장에서만 기간이다.
    # "처음부터" of a list and "전체 데이터" elsewhere are no period: these two only where a trend is asked.
    series = _SERIES_SAID.search(said)
    return next((m.group(0) for m in _WHOLE_PERIOD.finditer(said) if not _TURNED_DOWN.match(said, m.end())
                 and (series or not re.search(r"처음|데이터|beginning", m.group(0)))), "")


def without_whole_period(text: str) -> str:
    """그 말을 뺀 문장(물리친 "전체 기간 말고" 도 여러 객체를 뜻하지 않는다). / The sentence without it, turned down or not."""
    return re.sub(rf"(?:{_WHOLE_PERIOD.pattern})(?:{_TURNED_DOWN.pattern})?", " ", " ".join((text or "").split()), flags=re.I)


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


def pick_step(span: Tuple[int, int], target: int = 12, bucket_ms: int = 0) -> int:
    """칸 길이. 받은 묶음(bucket_ms)보다 짧게 잡지 않는다: 1일 평균 넷이 "한 점은 12시간 평균" 이 됐다. / Never shorter than the roll-up
    read: four daily averages were captioned as 12-hour ones."""
    width = max(1, span[1] - span[0])
    for step in _STEPS:
        if width / step <= target and step >= bucket_ms:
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


def axis_names(starts: Sequence[int], step: int, span_ms: int) -> List[str]:
    """가로축에 보일 이름(솎은 뒤). 해가 바뀌면 새해의 첫 보이는 이름에만 연도를 붙인다 -- "12-28, 01-11" 은 어느 해인지 말하지 않는다. 모든
    칸에 붙이면 글자가 겹친다(chartfit). 시각 칸은 길어서 붙이지 않는다: 기간이 짧고 제목이 연도를 적는다(span_words).
    The x labels shown, thinned. Where the year turns only the first label shown of the new year carries it: every label with a
    year would overlap. Hour labels are too long for one; their span is short and the title has the years."""
    names = thin_labels([_short(ms, step, span_ms) for ms in starts])
    if step < DAY:
        return names
    year = None
    for i, ms in enumerate(starts):
        if not re.match(r"\d", names[i]):
            continue                        # hidden by thin_labels
        y = _dt.datetime.fromtimestamp(ms / 1000, KST).year
        if year is not None and y != year:
            names[i] = f"{y}-{names[i]}"
        year = y
    return names


def span_words(begin_ms: int, end_ms: int, begin_len: int = 16) -> str:
    """제목의 기간. 올해 안이면 "10-05 ~ 12-23 14:00", 해를 넘으면 둘 다, 지난해 안이면 앞에만 연도("2026-10-05 ~ 11-04 09:00").
    The period in a title: no year within this one, both when it crosses, the first alone when it lies in another year (the title
    has to fit the response cap)."""
    a, b, now = (_dt.datetime.fromtimestamp(s, KST).strftime("%Y-%m-%d %H:%M") for s in (begin_ms / 1000, end_ms / 1000, time.time()))
    crosses = a[:4] != b[:4]
    return f"{a[0 if crosses or b[:4] != now[:4] else 5:begin_len]} ~ {b[0 if crosses else 5:]}"


def drawn_span(span: Tuple[int, int], stamps: Sequence[int], point_ms: int) -> Tuple[int, int]:
    """전체 이력 그림의 기간: 값이 오래전에 끊겼으면 마지막 값까지. 지금까지로 재면 한 점의 폭이 커져 30일치 값이 두 점이 되고(세 점부터 그린다)
    그림이 사라졌다 -- 끊긴 뒤 84일이 지나는 날부터(2026-12-23 에 시계를 돌려 찾음). 제목도 값이 없는 날까지를 말했다.
    The span a whole-history chart is drawn over: to the last value when the values stopped long ago. Measured to now the points
    grew to 30 days each, a month of values made two (three are needed) and the chart was gone; the title named empty days too."""
    last = max(stamps)
    return (span[0], last + 1) if span[1] - last > 2 * max(point_ms, DAY) else span


def buckets(series: Sequence[Tuple[int, float]], span: Tuple[int, int],
            bucket_ms: int = 0, target: int = 12) -> Tuple[int, List[Dict[str, object]]]:
    """(구간 길이, [{start, end, avg, max, min, n}]) -- 점이 없는 구간은 뺀다.

    bucket_ms: 받은 점이 묶음이면 그 길이. 묶음 시각은 구간 끝이라 그만큼 빼서 시작 시각으로 센다."""
    step = pick_step(span, target, bucket_ms)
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
    labels = ", ".join(f'"{x}"' for x in axis_names([r["start"] for r in rows], step, span_ms))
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


_MONTH_SAID = re.compile(r"(?:(?:재작년|작년|지난\s*해|올해|금년|내년|\d{4}\s*년)\s*)?(?<!\d)(?:1[0-2]|0?[1-9])\s*월(?!\s*\d+(?!\d|\s*월))(?!요일)")
_PART_OF_MONTH = re.compile(r"월\s*(?:첫|둘|셋|넷|다섯|마지막|초(?![가-힣])|중순|말(?![가-힣고])|상순|하순|\d\s*(?:주|일))")
_COMPARES = re.compile(r"비교|대비|에\s*비해|보다|(?<![a-z])(?:vs|versus)(?![a-z])", re.I)


_YEAR_SAID = re.compile(r"(재작년|작년|지난\s*해|\d{4}\s*년)")
_JOINS_MONTHS = r"\s*(?:과|와|이랑|랑|하고|,|·|/|대비|에\s*비해서?|보다|(?<![a-z])(?:vs\.?|versus)(?![a-z]))\s*"


def _month(said: str) -> int:
    return int(re.search(r"(\d{1,2})\s*월", said).group(1))


def months_compared(request: str) -> list:
    """견주는 문장이 말한 두 달("11월 … 10월과 비교"), 둘이 아니거나 한 구간("10월부터 11월까지")이면 빈 목록.
    The two months a comparison names; empty with any other number, or where they are the ends of one stretch."""
    found = list(_MONTH_SAID.finditer(request or ""))
    if len(found) != 2 or _PART_OF_MONTH.search(request) or not _COMPARES.search(request) or re.search(r"부터|까지|에서|[~∼〜]", request):
        return []
    return found


def _two_months(request: str, parse):
    """앞선 달이 앞이다. 견주는 말이 문장 끝에 있어 앞뒤로 나뉘지 않았고, 첫 달과 그 다음 달(11월·12월)을 견줬다.
    The earlier month comes first. With the comparing word at the end nothing was split, and the first month was set against the one after it."""
    said = [m.group(0) for m in months_compared(request)]
    if not said:
        return None
    # "2025년 10월과 11월", "작년 11월 대비 10월": 바로 이은 달은 앞이든 뒤든 같은 해다. 일곱 달 이상 이르면 해를 넘는다("작년 12월과 2월"). 같은 달이면 그 달의 올해다.
    # A month joined right to it is of the same year, earlier or later in it. Seven or more months earlier it is the nearer one, of the next year ("작년 12월과 2월", asked
    # in March); the very same month is this year's ("작년 11월과 11월"), or there would be nothing to compare.
    year = _YEAR_SAID.match(said[0])
    if year and said[1][0].isdigit() and "년" not in said[1] and re.search(re.escape(said[0]) + _JOINS_MONTHS + re.escape(said[1]), request, re.I):
        back = _month(said[0]) - _month(said[1])
        if back and back < 7:
            said[1] = f"{year.group(1)} {said[1]}"
        elif back and (year.group(1)[0].isdigit() or year.group(1) == "재작년"):
            after = f"{int(year.group(1)[:4]) + 1}년 {said[1]}" if year.group(1)[0].isdigit() else f"작년 {said[1]}"
            that, last = parse(after), parse(said[1])
            said[1] = after if that and last and that[0] <= last[0] else said[1]            # "2024년 12월과 1월"; 아직 오지 않은 달은 아니다 / no month to come
    spans = [parse(x) for x in said]
    if not all(spans) or spans[0] == spans[1]:
        return None
    (a, pa), (b, pb) = sorted(zip(said, spans), key=lambda x: x[1][0])
    return a, pa, b, pb


def month_to_come(request: str, year: int, month: int) -> str:
    """견주는 두 달 가운데 해를 말했고 아직 오지 않은 달("2026년 10월"), 없으면 "". 지금은 `year` 년 `month` 월. 해를 말하지 않은 달은 지난 것으로 읽는다.
    Of two months compared, the one that is said with its year and is still to come, else "". A month with no year is one that is past."""
    said = [m.group(0) for m in months_compared(request)]
    if not said:
        return ""
    years = [re.match(r"재작년|작년|지난\s*해|올해|금년|내년|\d{4}\s*년", x) for x in said]
    years = [y.group(0) if y else "" for y in years]
    if (years[0] and not years[1] and _month(said[0]) < _month(said[1])           # joined right to it, as in _two_months; an earlier month of that year has come if the first has
            and re.search(re.escape(said[0]) + _JOINS_MONTHS + re.escape(said[1]), request, re.I)):
        years[1] = years[0]
    for word, x in zip(years, said):
        if word:
            of = int(word[:4]) if word[0].isdigit() else year - {"재작년": 2, "올해": 0, "금년": 0, "내년": -1}.get(word, 1)
            if (of, _month(x)) > (year, month):
                return f"{word} {_month(x)}월"
    return ""


# "esx08 오늘 CPU 사용률 11월보다 높아?": 견줄 기간(11월)의 값만 나갔다(#1195 T-13). 이 꼴 전체가 맞을 때만 "11월 대비 오늘 …" 으로 읽는다 -- 대상 하나, 지금 쪽의 날이나 주 하나, 지표 하나,
# 견줄 때 하나. "어제보다" 는 오늘 값과 견주지 않았다는 말이 이미 나가 그대로 둔다. "작년 11월"·"11월 20일" 은 비교 표의 묶음 간격으로는 한쪽 값이 0개라 받지 않는다.
# The values of the time it is set against alone were given. Read as a comparison only when the whole sentence is this: one object, one day or week, one metric, one
# time behind it. With "어제보다" today's value and the word that nothing was compared are given already, and that stays.
# "작년 11월" and "11월 20일" are not taken: at the interval the comparison reads by, one of the two has no point.
_THAN_THEN = re.compile(
    r"\s*(?:(?P<name>(?=[\w.-]*\d)[a-z][\w.-]*?)(?:의|은|는|이|가)?\s+)?(?P<now>오늘|어제|이번\s*주|금주)(?:의|은|는)?\s+(?:(?P<name2>(?=[\w.-]*\d)[a-z][\w.-]*?)(?:의|은|는|이|가)?\s+)?"
    r"(?P<metric>(?:cpu|메모리)\s*사용[률율량])(?:이|은|는|가)?\s+"
    r"(?P<then>\d{1,2}\s*월|[1-4]\s*분기|지난\s*달|저번\s*달|지난\s*주|저번\s*주)\s*보다\s*(?:더\s*)?"
    r"(?:높|낮|많|적|늘|줄|올|떨어)[가-힣]*[\s?.!~]*", re.I | re.A)


def _then_reaches(then: str, now: str) -> bool:
    """견줄 기간이 지금 쪽의 첫날까지 이어지는가("지난달" 과 1일의 "어제", "지난주" 와 월요일의 "어제", 12월의 "12월"). / Whether the time behind it runs into the first day of the one asked of."""
    today = _dt.datetime.fromtimestamp(time.time(), KST).date()
    monday = today - _dt.timedelta(days=today.weekday())
    begin = {"오늘": today, "어제": today - _dt.timedelta(days=1)}.get(now, monday)
    if "주" in then:
        return monday > begin
    if "달" in then:
        return today.replace(day=1) > begin
    n = int(re.match(r"\d+", then).group(0))
    last = n if "월" in then else 3 * n
    if not 1 <= last <= 12:
        return True                                         # "13월" 은 견줄 기간이 아니다 / no month to set it against
    first = last if "월" in then else last - 2
    year = today.year - (first > today.month)
    return _dt.date(year + last // 12, last % 12 + 1, 1) > begin


def than_then(request: str, name: str = "") -> str:
    """"11월 대비 오늘 esx08 CPU 사용률" 로 쓴 문장, 그런 꼴이 아니면 그대로. / The sentence written as the comparison it asks for, or as it was."""
    m = _THAN_THEN.fullmatch(request or "")
    if m is None or bool(m["name"]) + bool(m["name2"]) + (not m["name"] and not m["name2"] and bool((name or "").strip())) != 1:
        return request
    if _then_reaches(m["then"], m["now"]):
        return request                                      # 겹치는 앞 기간은 밀려 말하지 않은 날들이 된다 / where they overlap the earlier one is pushed back, onto days nobody said
    return " ".join(w for w in (m["then"], "대비", m["now"], m["name"] or m["name2"], m["metric"]) if w)


def year_unsure(request: str) -> bool:
    """해를 앞의 달에만 말했고 뒤의 다른 달이 떨어져 있는가("작년 11월 CPU 사용률 10월보다 높아?"): 어느 해의 10월인지 문장으로는 알 수 없다.
    Whether the year is said with the first month only and another month stands away from it: which year's it is, the sentence does not tell."""
    said = [m.group(0) for m in months_compared(request)]
    return bool(said and _YEAR_SAID.match(said[0]) and said[1][0].isdigit() and "년" not in said[1] and _month(said[0]) != _month(said[1])
                and not re.search(re.escape(said[0]) + _JOINS_MONTHS + re.escape(said[1]), request, re.I))


_PART_SAID = re.compile(r"(?:(재작년|작년|지난해|(?<!\d)\d{4}\s*년)\s*)?(?:([상하])반기|(?<![\w-])([1-4])\s*분기)")


def _same_year(a: str, b: str) -> str:
    """"작년 상반기 대비 하반기 …" 의 뒤쪽: 앞에 말한 해의, 앞보다 늦은 반기·분기다. 올해의 것을 읽었다(#1195 T-12). / The second half or quarter, later than the first, is of the year said with the first;
    this year's was read."""
    one, two = list(_PART_SAID.finditer(a)), list(_PART_SAID.finditer(b))
    if len(one) != 1 or len(two) != 1 or not one[0][1] or two[0][1] or re.search(r"올해|금년|이번|\d\s*월", b):
        return b
    first, second = ((1 if m[2] == "상" else 7, 6) if m[2] else (3 * int(m[3]) - 2, 3) for m in (one[0], two[0]))
    return f"{b[:two[0].start()]}{one[0][1]} {b[two[0].start():]}" if second[0] >= sum(first) else b


def split_periods(request: str, parse) -> Optional[Tuple[str, Tuple[int, int], str, Tuple[int, int]]]:
    """(앞 말, 앞 기간, 뒤 말, 뒤 기간) -- 앞뒤가 모두 기간으로 읽힐 때만."""
    months = _two_months(request, parse)
    if months is not None:
        return months
    low = request.lower()
    for word in _SPLIT:
        i = low.find(word)
        if i <= 0:
            continue
        a, b = request[:i], request[i + len(word):]
        pa, pb = parse(a), parse(_same_year(a, b))
        if pa and pb:
            # 앞 기간이 뒤 기간과 겹치면(같아도) 같은 길이로 뒤 기간 바로 앞에 놓는다("과거 7일 대비 지난 7일").
            # "지난주"·"이번 주" 는 2026-12-22 부터 달력 주라 서로 겹치지 않는다(weekspan.py) -- 둘 다 지난 7일이던
            # 때(2026-10-20~) 같은 7일 두 줄이 되어 생긴 규칙이다.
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
