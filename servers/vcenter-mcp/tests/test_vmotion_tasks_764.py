"""Issue #764 K-58 (#777 QA round 7, P3): three more ways to ask the failed-vMotion record.

  Q777r7-1  A day and a time of day together ("그제 저녁 vMotion 실패 있었어?") named only the time as unread and dropped the day.
  Q777r7-2  "체크해줄래?" and "체크 부탁해" went to the article while "확인해줄래?" got the table: the same ask, one verb.
  Q777r7-3  "어제밤"·"오늘밤" (written together) were a word nobody knew, so the sentence went back to the article.
  Q816-2    "체크 리스트"·"체크 목록" (spaced) read as the record: a checklist is the article's, spaced or not.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vmotion_tasks_764
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from test_vmotion_tasks import ask                        # noqa: E402
from vcenter_mcp import vmotion_tasks as V                # noqa: E402


class TestRound7(unittest.TestCase):

    def first_line(self, question):
        return str(ask(demo_dryrun.build(cap=2800), question).get("reply") or "")

    def test_a_day_beside_a_time_is_said_too(self):
        for q, day in (("그제 저녁 vMotion 실패 있었어?", "그제"), ("그저께 밤 vMotion 실패 있었어?", "그저께"),
                       ("지난 금요일 오후 vMotion 실패 있었어?", "금요일")):
            with self.subTest(q):
                self.assertEqual(V.unread_period(q), f"요청 {day} → 읽지 못함 · 요청한 시각 범위는 읽지 못함")
                # The day before yesterday is read since 12-22 (vmotion_tasks.said_span); only the time is left unread.
                self.assertRegex(self.first_line(q), (
                    rf"^지난 24시간\(요청 {day} → 읽지 못함 · 요청한 시각 범위는 읽지 못함\) 실패한 vMotion" if day == "금요일" else
                    r"^그저께\(\d\d-\d\d; 요청한 시각 범위는 읽지 못함\) 실패한 vMotion"))
        # A day the window reads is not an unread one: only the time is said (the existing reading).
        self.assertEqual(V.unread_period("어제 저녁 vMotion 실패 있었어?"), "요청한 시각 범위는 읽지 못함")

    def test_check_asks_as_confirm_asks(self):
        for q in ("vMotion 실패 체크해줄래?", "vMotion 실패 체크 부탁해", "vMotion 실패 체크 좀", "vMotion 실패 확인해줄래?"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))
        for q in ("vMotion 실패 체크해야 돼?", "vMotion 실패 체크리스트 알려줘", "vMotion 실패 체크해야 할까?",
                  "vMotion 실패 체크해야 하는 것 알려줘"):
            with self.subTest(q):
                self.assertFalse(V.asks(q))

    def test_a_checklist_spaced_apart_is_still_a_checklist(self):
        # #816 QA Q816-2: "체크" is a word of the record and so are "리스트"·"목록", but together they name a document.
        for q in ("vMotion 실패 체크 리스트 보여줘", "vMotion 실패 체크 목록 보여줘", "vMotion 실패 체크리스트 보여줘",
                  "vMotion 실패 체크 리스트 알려줘", "vMotion 실패 이력 체크 목록"):
            with self.subTest(q):
                self.assertFalse(V.asks(q))
        for q in ("vMotion 실패 목록 보여줘", "vMotion 실패 이력 체크 좀"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))

    def test_a_night_written_together_is_a_time(self):
        for q in ("어제밤 vMotion 실패 있었어?", "오늘밤 vMotion 실패 있었어?", "그제밤 vMotion 실패 있었어?"):
            with self.subTest(q):
                self.assertTrue(V.asks(q))
                self.assertIn("시각 범위는 읽지 못함", V.unread_period(q))
                self.assertIn("시각 범위는 읽지 못함)", self.first_line(q)[:90])


if __name__ == "__main__":
    unittest.main()
