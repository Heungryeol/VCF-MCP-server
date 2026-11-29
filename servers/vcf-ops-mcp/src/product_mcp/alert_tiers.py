"""진행 중(ACTIVE) 알림 목록의 단계 표시(2026-10-26 관리자 결정, B 의 서버를 관리자가 고침).

159 Open WebUI 에서 "현재 인프라 주요 이슈" 가 18건 중 8건을 시작 시각 순으로 섞어 냈다(CRITICAL·WARNING·IMMEDIATE 뒤섞임).
관리자: "알람을 Critical, Immediate, Warning 순서로 배치하고, 그다음에는 발생한 시간 순서로. Critical 알람이 있으면
Immediate·Warning 은 갯수만 표기하고 더 보고 싶냐고 물어본 뒤에 보여주도록. 가장 큰 영향을 가진 알람 위주로."

- 정렬: CRITICAL -> IMMEDIATE -> WARNING -> INFORMATION, 같은 단계 안에서는 발생 시각 최근 순(지금까지의 Ops 목록 관례
  -- Operations API 가 최근 순으로 주고, 그 순서로 잘라 왔다).
- 표시: 있는 단계 중 가장 높은 단계만 표로, 아래 단계는 개수 한 줄. 서버는 되물을 수 없으므로 "더 보고 싶냐" 는
  이 서버의 이어 보기(paging.py, "나머지 보여줘")다 -- 다음 단계를 같은 규칙으로 보여 주고, 같은 단계가 상한 때문에
  잘렸으면 먼저 그 단계의 나머지.
- 단계 이름을 직접 물은 문장("warning 알림 보여줘")은 그 단계 전체를 보여 준다.
- ACTIVE 목록에만 적용한다. 기간을 말한 질문(해소된 알림 포함)은 전과 같다.

Tiered display of ACTIVE alert lists (admin decision 2026-10-26, applied to developer B's server by the admin).
On 159 "현재 인프라 주요 이슈" showed 8 of 18 alerts in start-time order, CRITICAL, WARNING and IMMEDIATE mixed. The
admin's rule: order by Critical, Immediate, Warning, then by time; with Critical alerts present, show Immediate and
Warning as counts only and ask before showing more; the alerts with the biggest impact come first.
- Order: CRITICAL -> IMMEDIATE -> WARNING -> INFORMATION, newest first within a level (this server's list convention:
  the Operations API returns newest first and the lists were cut in that order).
- Display: only the highest level present as a table, the levels below as one line of counts. The server cannot ask
  back, so "want to see more?" is this server's paging ("나머지 보여줘"): the next page is the next level under the same
  rule, after the rest of a level the cap cut.
- A sentence naming a level ("warning 알림 보여줘") shows that whole level.
- ACTIVE lists only; a question with a period (resolved alerts included) is as before.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ORDER = ("CRITICAL", "IMMEDIATE", "WARNING", "INFORMATION")
RANK = {"CRITICAL": 0, "IMMEDIATE": 1, "WARNING": 2, "INFORMATION": 3, "INFO": 3}
# 문장이 단계 이름을 직접 부른 것. "심각/높은" 은 단계 이름이 아니라 CRITICAL+IMMEDIATE 필터다(_HIGH_CRITICALITY).
# A level named in the sentence. "심각/높은" is the CRITICAL+IMMEDIATE filter, not a level name.
# The Korean standard words the Operations UI uses for the levels were missing, so "경고 알림
# 보여줘" answered with the CRITICAL table -- the filter the operator asked for was dropped while
# "WARNING" and "워닝" both worked (QA 2026-11-03). Each Korean word is narrowed to the shape that
# can only be the level:
#   경고   a level; "경고성" too. Not 경고문.
#   주의   a level. NOT 주의사항, which is a documentation word ("업그레이드 시 주의사항").
#   정보   far too common on its own ("VM 정보", "esx08 정보"), so it counts only as 정보성,
#          "정보 수준/단계/등급/레벨", or 정보 standing immediately before 알림/알람. Word order does the
#          work: "정보 알림" is the level, "알림 정보" is the alert's details.
#   즉시   same: only with 수준/단계/등급/레벨. A bare "즉시" is usually urgency, not the level.
# CRITICAL keeps 치명/크리티컬 only: 심각 is already the CRITICAL+IMMEDIATE filter
# (tools._HIGH_CRITICALITY), and "심각한 알림" meaning both top levels is the better reading.
_LEVEL_WORD = r"(?:수준|단계|등급|레벨)"
_NAMED = (("CRITICAL", re.compile(r"(?<![a-z])critical(?![a-z])|크리티컬|치명", re.I)),
          ("IMMEDIATE", re.compile(r"(?<![a-z])immediate(?![a-z])|이미디어트"
                                   rf"|즉시\s*{_LEVEL_WORD}", re.I)),
          ("WARNING", re.compile(r"(?<![a-z])warnings?(?![a-z])|워닝|경고(?!문)|주의(?!사항)", re.I)),
          ("INFORMATION", re.compile(r"(?<![a-z])info(?:rmation)?(?![a-z])|인포|정보성"
                                     rf"|정보\s*(?:{_LEVEL_WORD}|알림|알람)", re.I)))


def level(sev: Any) -> str:
    s = str(sev or "").upper()
    return "INFORMATION" if s == "INFO" else s


def named(request: str) -> List[str]:
    """문장이 직접 부른 단계들(ORDER 순). / Levels the sentence names, in ORDER."""
    text = request or ""
    return [lv for lv, rx in _NAMED if rx.search(text)]


def arrange(rows: Sequence[Dict[str, Any]], sev_of: Callable[[Dict[str, Any]], Any],
            when_of: Callable[[Dict[str, Any]], Any]) -> Tuple[List[Dict[str, Any]], List[Tuple[str, int]]]:
    """단계 순 + 같은 단계 최근 순으로 늘어놓은 행과, (단계, 그 단계의 행 수) 목록.
    Rows ordered by level then newest first, plus (level, row count) per level present."""
    # 시각이 문자열(KST)이어도 되게 두 번 정렬한다(안정 정렬). / Two stable sorts so a KST string works as a time.
    by_time = sorted(rows, key=lambda r: (when_of(r) is None, when_of(r) if when_of(r) is not None else 0),
                     reverse=True)
    # reverse 는 None(시각 없음)을 앞으로 보낸다 -- 시각 없는 행은 뒤로. / reverse puts None first; send it last.
    by_time = [r for r in by_time if when_of(r) is not None] + [r for r in by_time if when_of(r) is None]
    ordered = sorted(by_time, key=lambda r: RANK.get(level(sev_of(r)), 9))
    tiers: List[Tuple[str, int]] = []
    for r in ordered:
        lv = level(sev_of(r))
        if tiers and tiers[-1][0] == lv:
            tiers[-1] = (lv, tiers[-1][1] + 1)
        else:
            tiers.append((lv, 1))
    return ordered, tiers


def weighted(tiers: List[Tuple[str, int]], rows: Sequence[Dict[str, Any]],
             weight_of: Callable[[Dict[str, Any]], int]) -> List[Tuple[str, int]]:
    """행이 묶음(알림 종류)일 때 단계별 알림 건수. / Alert counts per level when a row is a group of alerts."""
    out, i = [], 0
    for lv, n in tiers:
        out.append((lv, sum(weight_of(r) for r in rows[i:i + n])))
        i += n
    return out


def counts(tiers: Sequence[Tuple[str, int]], unit: str = "") -> str:
    """"CRITICAL 3, IMMEDIATE 1, WARNING 14" / with unit: "IMMEDIATE 1건, WARNING 14건"."""
    return ", ".join(f"{lv} {n}{unit}" for lv, n in tiers)


def absent_named(tiers: Sequence[Tuple[str, int]], request: str) -> List[str]:
    """Levels the sentence named that this answer has NO rows for.

    `pick` filters the named levels down to the ones present and, with none left, falls back to the
    highest level -- so "정보 알림 보여줘" with no INFORMATION alert showed the CRITICAL table and
    said nothing about it (QA 2026-11-03, where the Korean level words were not even recognised
    yet). Asked for one level and given another is rule 1. The caller says "0건" instead.

    Returns the named levels with no rows, in ORDER, or [] when at least one named level is present.
    """
    want = named(request)
    if not want:
        return []
    present = {lv for lv, _ in tiers}
    return [] if any(lv in present for lv in want) else [lv for lv in ORDER if lv in want]


def pick(tiers: List[Tuple[str, int]], request: str) -> Tuple[int, int, List[str]]:
    """보여 줄 단계: 문장이 부른 단계들(있으면 그 전부), 아니면 가장 높은 단계. (시작 행, 행 수, 단계 이름들).
    The levels to show: the ones the sentence names (all of them), else the highest. (first row, rows, names)."""
    want = [lv for lv in named(request) if any(lv == t for t, _ in tiers)]
    start, n, names = 0, 0, []
    i = 0
    for lv, cnt in tiers:
        if (want and lv in want) or (not want and not names):
            if not names:
                start = i
            if names and i != start + n:
                break          # 부른 단계가 이어져 있지 않으면 앞의 것까지 / only contiguous named levels
            n += cnt
            names.append(lv)
        i += cnt
    return start, n, names


def below_line(tiers: Sequence[Tuple[str, int]], after: int, unit: str = "건") -> str:
    """아래 단계 개수 줄. / The counts line for the levels below the ones shown."""
    rest = [(lv, n) for lv, n in tiers[after:]]
    if not rest:
        return ""
    return f"{counts(rest, unit)}은 '나머지 보여줘' 로."


def above_line(tiers: Sequence[Tuple[str, int]], before: int, unit: str = "건") -> str:
    """부른 단계 위의 개수 줄. / The counts line for the levels above a named one."""
    up = [(lv, n) for lv, n in tiers[:before]]
    return f"상위 단계 {counts(up, unit)}." if up else ""


def tier_bounds(tiers: Sequence[Tuple[str, int]], index: int) -> Tuple[str, int, int]:
    """index 번째 행이 속한 단계의 (이름, 시작, 끝). / (level, first, end) of the level holding row `index`."""
    i = 0
    for lv, n in tiers:
        if index < i + n:
            return lv, i, i + n
        i += n
    return "", i, i


def level_index(tiers: Sequence[Tuple[str, int]], lv: str) -> Optional[int]:
    for k, (t, _) in enumerate(tiers):
        if t == lv:
            return k
    return None
