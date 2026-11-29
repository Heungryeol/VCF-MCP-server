"""A calendar "다음 주/주말/달/분기" is not "show me the next page" (#764 row K-62).

    VM 목록 보여줘 -> 다음 주 패치 일정 알려줘   main: "전체 188대 중 21~40번째를 표시합니다."  now: a new question

Only those four words, Korean only, as a whole word (space, one particle or end of sentence after it), and only when a
content word is left beside them: "다음 주", "다음 주?", "다음 주 줘" still page (R817-1). Everything else
is main's: three wider rules in PR #810 each answered some continuation worse than main ("다음 화면", "다음 단계",
"다음 알람"), so the syllable traps below must keep paging exactly as before.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ga4_764
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                                  # noqa: E402

from vcenter_mcp.tools import slim_result                           # noqa: E402
from vcenter_mcp.turn_memory import asks_for_rest                   # noqa: E402

CALENDAR = ("다음 주 패치 일정", "다음 주 패치 일정 알려줘", "다음 주에 작업", "다음 주말 점검", "다음 달 인증서 만료",
            "다음 달에 만료되는 인증서", "다음 분기 용량 계획", "그 다음 주 일정", "그다음 달 예산", "다음 주까지 만료되는 인증서",
            "다음 분기에는 증설해야 해?", "다음 달의 패치 일정", "다음 주말까지 끝낼 작업", "다음 달은 어때?", "다음 주 알람")

# Each of these paged on main and must still page: the calendar word is only the first syllables of another word,
# "주의" reads as "caution", or the sentence asks for the next page somewhere else as well.
STILL_PAGING = ("다음 주소", "다음 주소 목록", "다음 주요 항목 보여줘", "다음 주의 깊게 볼 것", "다음 주의 사항 보여줘",
                "다음 주세요", "다음 주시겠어요?", "다음 달라진 거", "다음 달라진 것 없이 계속", "다음 분기점", "다음 주문",
                "다음 주기", "다음 주차별 보여줘", "다음 달러 표시", "다음 주인 목록", "다음 주제 보여줘", "다음 분기별 보기",
                "다음 주가 언제", "다음 20개 다음 주에 볼게 일단 보여줘", "다음 페이지, 다음 주 일정은 나중에",
                "다음 주 일정 더 보여줘", "나머지 보여줘 다음 달 것도", "다음 20개 보여줘", "다음 화면", "다음 단계 보여줘",
                "다음 알람 보여줘", "다음 버전 보여줘", "다음 포트그룹 보여줘", "다음 세대 보여줘", "그 다음 20개", "그다음 거")

# A calendar span with nothing but a tail left is main's paging request (review R817-1): no subject of its own, and as
# likely a mistyped "다음 줘" / "다음 주세요" as a date.
TAIL_ONLY = ("다음 주", "다음 주?", "다음 주.", "다음 주~", "다음 주 세요", "다음 주 요", "다음 주 줘", "다음 주 주세요",
             "다음 주 거", "다음 주 ㄱ", "다음 주 10개", "다음 달", "다음 분기", "다음 주말", "그다음 주", "다음 주는?",
             "다음 달은?", "다음 주도", "다음 주에", "다음 주 보여줘", "그 다음 주", "다음 주 다음 주", "다음 주 까지")

# English is left as main: "next week" pages after a list, as before.
ENGLISH = ("next week patch schedule", "next month certificate expiry", "next quarter capacity plan", "next page")


class TheCalendarWordsAreNotPaging(unittest.TestCase):

    def test_a_calendar_next_is_not_a_request_for_the_rest(self):
        for q in CALENDAR:
            with self.subTest(q=q):
                self.assertFalse(asks_for_rest(q))

    def test_the_syllable_traps_and_real_continuations_still_page(self):
        for q in STILL_PAGING + TAIL_ONLY + ENGLISH:
            with self.subTest(q=q):
                self.assertTrue(asks_for_rest(q))

    def test_after_a_vm_list_the_calendar_question_is_not_rows_21_to_40(self):
        for q in ("다음 주 패치 일정 알려줘", "다음 달 인증서 만료", "다음 분기 용량 계획"):
            with self.subTest(q=q):
                svc = demo_dryrun.build(cap=2800)
                asyncio.run(svc.query(request="VM 목록 보여줘", limit=20))
                out = slim_result(asyncio.run(svc.query(request=q)))
                self.assertNotIn("21~40", str(out.get("headline") or ""))

    def test_after_a_vm_list_the_next_twenty_still_are_rows_21_to_40(self):
        for q in ("다음 20개 보여줘", "다음 주소 목록", "다음 페이지, 다음 주 일정은 나중에", "다음 주", "다음 달은?"):
            with self.subTest(q=q):
                svc = demo_dryrun.build(cap=2800)
                asyncio.run(svc.query(request="VM 목록 보여줘", limit=20))
                out = slim_result(asyncio.run(svc.query(request=q)))
                self.assertIn("21~40", str(out.get("headline") or ""))


if __name__ == "__main__":
    unittest.main()
