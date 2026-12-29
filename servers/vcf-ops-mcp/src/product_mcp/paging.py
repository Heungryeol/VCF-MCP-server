"""Operations 목록 답의 "나머지 보여줘".

2026-10-19 개발자 A(BVX-Agent): Rightsizing "35개 중 11개", 알림 "29건 중 12건" 뒤에 "나머지 보여줘" 가
"이어서 보여줄 내용이 없습니다"(vCenter 의 문장)로 끝났다. Operations 는 답을 한 번에 끝낸다고 해 두었고
(게이트웨이 NO_PAGING), 잘린 행을 다시 볼 길이 없었다.

목록을 자른 경로가 남은 행을 여기에 맡기고, "나머지 보여줘" 가 오면 다음 묶음을 낸다. 기억은 서버 하나에
하나(global)이고 15분이 지나면 버린다 -- Open WebUI 는 질문마다 MCP 세션을 새로 열어 세션 단위로 두면
이어지지 않는다(vCenter 의 VC_TURN_MEMORY=global 과 같은 선택). API_PAGING=off 로 끈다.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

TTL = 15 * 60
_LOCK = threading.Lock()
_LAST: Dict[str, Any] = {}

_ASKS = re.compile(r"^\s*(?:나머지|계속|다음|그다음|이어서|더)(?:\s*(?:것|거|도|들))?(?:\s*(?:은|는|도))?"
                   r"\s*(?:보여\s*줘|보여\s*주세요|알려\s*줘|줘|주세요|볼래|보기)?\s*[.?!]*\s*$"
                   r"|^\s*(?:show\s+(?:the\s+)?(?:rest|more)|more|next(?:\s+page)?)\s*[.?!]*\s*$", re.I)


def asks_for_rest(request: str) -> bool:
    return bool(_ASKS.match(request or ""))


def remember(title: str, rows: List[Dict[str, Any]], shown: int, enabled: bool = True,
             tiers: Optional[List[Tuple[str, int]]] = None, tier_counts: Optional[List[Tuple[str, int]]] = None,
             unit: str = "건", caveat: str = "") -> None:
    """잘린 목록을 맡긴다. 다 보였으면 지운다(앞 목록이 엉뚱하게 이어지지 않게).
    tiers: 알림 단계 목록 [(단계, 행 수)] -- 다음 묶음은 단계를 넘지 않는다(alert_tiers.py, 2026-10-26 관리자).
    tier_counts: 단계별 알림 건수(행이 알림 종류 묶음일 때 행 수와 다르다), 없으면 tiers.
    caveat: 첫 페이지 머리줄의 경고 문장 -- 이어보기 머리줄에도 그대로 붙인다(QA 2026-11-03).
    tiers: alert levels [(level, rows)] -- the next page never crosses a level (alert_tiers.py, admin 2026-10-26).
    tier_counts: alerts per level (differs from rows when a row is a group of alerts); defaults to tiers.
    caveat: a warning sentence from the first page's head. What is true of the rows is true of every page
        of them: "대상 이름 조회 실패" was said once and the continuation pages showed the same bare "-"
        cells with nothing said, which is the confusion #200 set out to remove (QA 2026-11-03)."""
    with _LOCK:
        _LAST.clear()
        if enabled and shown < len(rows):
            _LAST.update(title=title, rows=list(rows), shown=shown, at=time.time(),
                         tiers=list(tiers) if tiers else None, tier_counts=list(tier_counts or tiers or []),
                         unit=unit, caveat=caveat or "")


def also_say(text: str) -> None:
    """맡긴 목록의 다음 쪽에도 적을 말을 더한다. / One more warning for the pages of the list held now."""
    with _LOCK:
        if _LAST:
            _LAST["caveat"] = (_LAST.get("caveat") or "") + text


def rest_note(shown: int, total: int, unit: str = "건") -> str:
    """`unit` names what a row is: alert summary rows are kinds ("개"), not alerts -- "나머지 44건"
    read as 44 alerts (admin QA, 2026-10-20)."""
    left = total - shown
    particle = "은" if unit == "건" else "는"
    return f"나머지 {left}{unit}{particle} '나머지 보여줘' 로." if left > 0 else ""


def next_page(render: Callable[[str, List[Dict[str, Any]]], Dict[str, Any]],
              fits: Callable[[Dict[str, Any]], bool]) -> Optional[Dict[str, Any]]:
    """다음 묶음. render(head, rows) 가 답을 만들고 fits(답) 이 상한 안인지 본다. 맡긴 것이 없으면 None."""
    with _LOCK:
        if not _LAST or time.time() - _LAST["at"] > TTL:
            _LAST.clear()
            return None
        title, rows, start = _LAST["title"], _LAST["rows"], _LAST["shown"]
        tiers, unit = _LAST.get("tiers"), _LAST.get("unit", "건")
        caveat = _LAST.get("caveat") or ""
        total = len(rows)
        limit = total
        if tiers:
            # 단계 하나씩: 잘린 단계의 나머지를 먼저, 그다음 아래 단계. / One level at a time: the cut level's rest first.
            from . import alert_tiers
            lv, first, limit = alert_tiers.tier_bounds(tiers, start)
            k_lv = alert_tiers.level_index(tiers, lv)
        def page(k: int) -> Dict[str, Any]:
            end = start + k
            if tiers:
                head = (f"{title} 이어서(continued): {lv} {limit - first}{unit} 중 {start - first + 1}~{end - first}번째"
                        f"(전체 {total}{unit}).")
                note = (rest_note(end - first, limit - first, unit) if end < limit
                        else alert_tiers.below_line(_LAST["tier_counts"], k_lv + 1))
            else:
                head = f"{title} 이어서(continued): 전체 {total}건 중 {start + 1}~{end}번째."
                note = rest_note(end, total)
            return render(head + caveat + (" " + note if note else ""), rows[start:end])
        # 맞는 가장 큰 쪽을 이분 탐색으로 찾는다: 남은 행 전체에서 하나씩 줄이면 10,000대에 74초였고 그동안 게이트웨이가 멈췄다(#1188 리뷰).
        # The largest page that fits, by bisection: taking one row off at a time from all that was left held the gateway 74 s at 10,000 rows.
        k = limit - start
        out = page(k)
        if not fits(out) and k > 1:
            low, high = 1, k                 # low is taken whatever its size, high does not fit
            while high - low > 1:
                mid = (low + high) // 2
                low, high = (mid, high) if fits(page(mid)) else (low, mid)
            k, out = low, page(low)
        end = start + k
        _LAST["shown"] = end
        _LAST["at"] = time.time()
        if end >= total:
            _LAST.clear()
        return out


def clear() -> None:
    with _LOCK:
        _LAST.clear()
