"""Axis labels and the init line shared by every Ops line chart (trend, overall, onset).

159's Open WebUI draws chart text larger than mermaid measures it, so a chart with a label on every point
had its x labels overlap and its last label cut off, and the y title sat on the tick numbers (2026-11-03).
Every xychart goes through `thin_labels` and `chart_init`; a new chart that does not will clip the same way.
"""
from __future__ import annotations

import json as _json
import re
from typing import List


# 가로축 눈금 글자는 9개까지만 보인다. 159 의 Open WebUI 는 글자를 mermaid 가 잰 것보다 크게 그려서, 3시간 평균
# 17점의 `12일01시 12일04시 …` 가 서로 겹쳐 읽을 수 없었고 맨 끝 글자는 그림 밖으로 잘렸다(2026-11-03, 캡처).
# 눈금 자리는 그대로 두고 글자만 한 칸 건너 보인다 -- 숨긴 칸은 서로 다른 폭 없는 공백(U+200B)이어야 한다:
# mermaid 의 가로축은 같은 글자를 한 칸으로 합쳐 버려 점이 밀린다. 마지막 칸은 항상 숨겨 오른쪽 가장자리에서
# 잘리지 않게 한다. 중앙(T)은 짝수 칸이라 17점·9점 그림에서 보인다.
# At most 9 axis labels show: the WebUI draws text larger than mermaid measured, so 17 labels overlapped and
# the last was cut off. Every k-th label stays, the rest are distinct zero-width spaces (a repeated string would
# collapse two categories into one), and the last is always hidden so it is not cut at the right edge.
MAX_AXIS_LABELS = 9


_BLANKS = "\u200b\u200c\u200d\u2060\u2061\u2062\u2063\u2064"


def _blank(i: int) -> str:
    """i 번째 안 보이는 이름. 같은 글자가 겹치면 mermaid 가 칸을 합치니 서로 달라야 한다(폭 0 글자 8종, 모자라면 두 글자 조합).
    The i-th invisible label -- distinct, or mermaid merges the slots (eight zero-width marks, pairs when those run out)."""
    out = ""
    i += 1
    while i:
        i, r = divmod(i - 1, len(_BLANKS))
        out += _BLANKS[r]
    return out


def thin_labels(labels: List[str]) -> List[str]:
    """가로축 이름을 9개 안팎으로 솎는다: 점마다 이름을 달면 글자가 겹쳐 읽을 수 없다.
    Keep about nine x labels -- one per point overlaps into unreadable text."""
    n = len(labels)
    if n <= MAX_AXIS_LABELS:
        # 맨 끝 이름은 점이 몇 개든 그림 오른쪽 가장자리에 걸려 반쯤 잘린다(8점 일별 그림의 "11-02", 2026-11-03).
        # The last label sits on the right edge whatever the point count and is cut off (an 8-day chart's "11-02").
        return list(labels[:-1]) + [_blank(0)] if n else []
    k = -(-n // MAX_AXIS_LABELS)
    out, hidden = [], 0
    for i, label in enumerate(labels):
        if i % k == 0 and i != n - 1:
            out.append(label)
        else:
            out.append(_blank(hidden))
            hidden += 1
    return out


# 글자 크기: 제목 16, 가로·세로 눈금과 축 이름은 모두 13 (가로축 이름만 기본 16 이라 커 보였다, 2026-11-03).
# 세로축 이름 여백 22(30 은 멀었다): 눈금이 소수(7.2)이고 글자가 13 이면 159 에서 이름이 눈금에 겹쳤다(2026-11-04 캡처).
# Text sizes: title 16, every axis label and axis title 13 (only the x title was left at the default 16).
def chart_init(palette: str, uniform: bool = True) -> str:
    """`%%{init}%%` 줄: 캔버스 800x380, 글자 크기와 축 이름 둘레 여유, 색.

    1100x460 은 화면에서 너무 컸고, 글자가 mermaid 가 잰 폭보다 넓게 그려져 가로축 이름이 반쯤 잘리고 세로축
    이름이 눈금 숫자와 겹쳤다(159, 2026-11-03). 작은 캔버스에 글자를 12~13px 로 줄이고 이름 둘레에 여유를 줬다.
    줄 길이는 응답 상한(1500자)에서 그림 몫을 깎으니 짧게 둔다.
    The init line: an 800x380 canvas, smaller text and padding around the axis titles -- 1100x460 was too large
    on screen and the WebUI's wider text clipped the x title and overlapped the y title with the ticks. Kept short:
    it counts against the response cap."""
    # 세로축 이름 여백은 여기도 22: 12 였을 때 눈금이 소수 둘째 자리("0.25")면 "(KB)" 가 그 눈금 위에 그려졌다
    # (159 화면 2026-11-13, 76b6e38). 추이 그래프가 11-04 에 같은 까닭으로 22 로 간 것과 같고, 글자 수는 그대로다.
    # The y title padding is 22 here too: at 12 a two-decimal tick ("0.25") was drawn under "(KB)" on the 159
    # screen. The trend charts moved to 22 for the same reason on 11-04; the line is no longer for it.
    if not uniform:     # 변화 시점 그래프: 예전 크기 그대로(상한 1500 에서 용어 설명 자리를 지키려고) / the onset chart keeps its old sizes
        cfg = {"xyChart": {"width": 800, "height": 380,
                           "xAxis": {"labelFontSize": 12, "titlePadding": 10},
                           "yAxis": {"labelFontSize": 12, "titleFontSize": 13, "titlePadding": 22}},
               "themeVariables": {"xyChart": {"plotColorPalette": palette}}}
        return "%%{init: " + _json.dumps(cfg, ensure_ascii=False, separators=(",", ":")) + "}%%\n"
    cfg = {"xyChart": {"titleFontSize": 16, "width": 800, "height": 380,
                       "xAxis": {"labelFontSize": 13, "titleFontSize": 13, "titlePadding": 10},
                       "yAxis": {"labelFontSize": 13, "titleFontSize": 13, "titlePadding": 22}},
           "themeVariables": {"xyChart": {"plotColorPalette": palette}}}
    return "%%{init: " + _json.dumps(cfg, ensure_ascii=False, separators=(",", ":")) + "}%%\n"


_INIT_LINE = re.compile(r"%%\{init: (.*)\}%%\n")


def lean_init(body: str) -> str:
    """상한이 빠듯할 때의 그림. 추이 그래프(uniform)는 `%%{init}%%` 줄에서 캔버스 크기·축 이름 글자·색만 남긴다.
    변화 시점·7일 그래프는 init 줄을 줄이지 않고(줄인 꼴이 둘 다 159 화면에서 깨졌다, 아래) 가로축 이름만 줄인다.

    전체 줄은 233자라 1500자 상한에서 용어 설명이 들어갈 자리를 먹는다 -- 모자라는 자리는 data·칩에서 낸다(slowchart).
    The picture for a tight cap. Trend charts (uniform) trim the init line to canvas size, axis title size and palette.
    Change and week charts keep the whole init line (both trimmed shapes broke on the 159 screen, below) and only
    shorten the x title; the room comes from data and chips.
    """
    m = _INIT_LINE.search(body)
    if not m:
        return body
    try:
        full = _json.loads(m.group(1))
        palette = full["themeVariables"]["xyChart"]["plotColorPalette"]
        uniform = bool(full["xyChart"].get("titleFontSize"))    # try 안: xyChart 가 없으면 아래 except 로 body 그대로
    except (ValueError, KeyError, TypeError, AttributeError):
        return body
    if uniform:     # 선그래프(추이·전체): 제목·가로축 이름 크기도 남긴다
        cfg = {"xyChart": {"titleFontSize": 16, "width": 800, "height": 380,
                           "xAxis": {"titleFontSize": 13}, "yAxis": {"titleFontSize": 13}},
               "themeVariables": {"xyChart": {"plotColorPalette": palette}}}
    else:
        # 변화 시점·7일 그래프는 init 줄을 줄이지 않는다 -- 전체 줄 그대로다. 줄였던 두 가지 꼴이 모두 159 화면에서 깨졌다:
        # (1) 눈금 글자·여백을 다 뺀 꼴은 세로축 이름이 눈금을 덮고 가로축 이름이 잘렸고(11-13 12:48, #578),
        # (2) 세로축 설정만 되살리고 가로축은 이름 크기 13 만 준 꼴은 세로축은 풀렸지만 가로축 이름이 여전히 반쯤 잘렸다
        #     (11-13 14:07). 잘리지 않은 것은 가로축에 눈금 12·여백 10 을 준 전체 줄뿐이다(선 1개 그래프, 같은 날).
        # 그래서 "간단한 그림" 은 아래의 가로축 이름 줄임(−9자)만 하고, 모자라는 자리는 data·칩에서 낸다(slowchart).
        # The onset and 7-day charts keep the whole init line. Both trimmed shapes broke on the 159 screen: without
        # the tick size and paddings the y title covered the ticks and the x title was clipped; with the y axis
        # restored and only an x title size, the x title was still half clipped. Only the full line (x ticks 12,
        # x padding 10) drew clean. "Lean" is now the shorter x title alone; the room comes from data and chips.
        cfg = {"xyChart": {"width": 800, "height": 380,
                           "xAxis": {"labelFontSize": 12, "titlePadding": 10},
                           "yAxis": {"labelFontSize": 12, "titleFontSize": 13, "titlePadding": 22}},
               "themeVariables": {"xyChart": {"plotColorPalette": palette}}}
    out = (body[:m.start()] + "%%{init: " + _json.dumps(cfg, ensure_ascii=False, separators=(",", ":"))
           + "}%%\n" + body[m.end():])
    if not uniform:
        # 간단한 그림의 가로축 이름: 롤업("12시간 평균")은 늘 남기고, 시간대는 답의 다른 곳에 없을 때만 남긴다.
        #  - 변화 시점 그래프(제목에 "변화 시점": ±2시간 "시간 …", ±24시간 "날짜 …") -> "시간·15분 평균"(−7자). 이 답의
        #    머리줄은 시간대를 말한다("… 15:00 KST 전후 비교", "… KST 무렵부터", "변화 시점 i/n: … KST").
        #  - 7일 그래프 -> "날짜(KST) 12시간 평균"(−2자). 변화점 없는 답은 머리줄에 KST 가 없다.
        # #596 은 롤업을 통째로 뺐다(−9자, "날짜 (KST)"). 그러면 "읽는 법" 줄이 안 들어간 답에는 한 점이 12시간 평균이라는
        # 말이 어디에도 없어, 운영자가 평균을 순간값으로 읽는다(B 리뷰 QA: 간단한 그림이 붙은 답 1,500 에서 28건 전부).
        # 전체 그림은 #229 형식 그대로.
        # Lean x title: the roll-up always stays; the time zone stays only where nothing else in the answer says it.
        # Change charts (title holds "변화 시점"; the ±2 h and the ±24 h one) drop the zone (-7 chars): their head line
        # names it. Week charts keep "(KST)" (-2 chars): an answer with no change point has no KST on its head line.
        # #596 dropped the whole roll-up (-9 chars), which left answers without the reading line saying nowhere
        # that a point is a 12-hour mean (B's review QA: all 28 lean-chart answers at a 1,500 cap). The full chart
        # keeps the #229 form.
        change = bool(re.search(r'title "[^"]*변화 시점', out))
        out = _X_ROLLUP.sub(lambda g: (f'{g.group(1)}·{g.group(2)}"' if change
                                       else f'{g.group(1)}(KST) {g.group(2)}"'), out, count=1)
    return out


_X_ROLLUP = re.compile(r'(x-axis "[^"(]*?) ?\(KST, ([^")]*)\)"')
