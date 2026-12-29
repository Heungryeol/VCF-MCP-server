"""#1195 T-13: "esx08 오늘 CPU 사용률 11월보다 높아?" 는 견줄 달(11월)의 값만 냈다. 그 꼴 전체가 맞을 때만 두 기간을 견준다.
The month it is set against alone was answered; a sentence that is wholly of this shape is read as the comparison it asks for."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_hours_of_a_day_1225 as H  # noqa: E402

NOW = "2026-12-24T14:20"


class TestThanAnEarlierPeriod(unittest.TestCase):
    def test_both_periods_are_read(self):
        for q, more in (("esx08 오늘 CPU 사용률 11월보다 높아?", {}), ("esx08 오늘 CPU 사용률이 11월보다 높은가요?", {}), ("오늘 esx08 메모리 사용률 11월보다 낮아?", {}), ("esx08은 이번 주 CPU 사용률이 10월보다 낮아졌어?", {}),
                        ("esx08 어제 CPU 사용률 지난주보다 높았어?", {}), ("esx08 오늘 CPU 사용률 3분기보다 높아?", {}), ("오늘 CPU 사용률 11월보다 높아?", {"name": "esx08"}),
                        ("esx08 오늘 CPU 사용률 11월보다 높아?", {"tool": "ops_get_metric", "name": "esx08", "metric": "cpu usage"})):
            said = H.ask(q, NOW, **more)[1]
            self.assertIn("기간 비교(comparison): 평균", said.splitlines()[0], (q, said[:200]))
            self.assertNotIn("0개", said.splitlines()[0], q)

    def test_periods_that_overlap_are_as_before(self):
        """The earlier one was pushed back onto days nobody said (QA)."""
        for now, q in (("2027-01-01T10:00", "esx08 이번 주 CPU 사용률 지난달보다 높아?"), ("2027-01-01T10:00", "esx08 이번 주 CPU 사용률 12월보다 높아?"), ("2027-01-01T10:00", "esx08 어제 CPU 사용률 4분기보다 높아?"),
                       ("2026-12-28T10:00", "esx08 어제 CPU 사용률 지난주보다 높았어?"), ("2026-12-01T10:00", "esx08 어제 CPU 사용률 지난달보다 높았어?"), ("2026-12-01T10:00", "esx08 어제 CPU 사용률 11월보다 높았어?")):
            self.assertNotIn("기간 비교(comparison)", H.ask(q, now)[1].splitlines()[0], (now, q))
        for now, q in (("2027-01-01T10:00", "esx08 오늘 CPU 사용률 지난달보다 높아?"), ("2027-01-01T10:00", "esx08 오늘 CPU 사용률 12월보다 높아?"), ("2026-12-28T10:00", "esx08 오늘 CPU 사용률 지난주보다 높아?"), ("2026-12-01T10:00", "esx08 오늘 CPU 사용률 11월보다 높아?")):
            self.assertIn("기간 비교(comparison)", H.ask(q, now)[1].splitlines()[0], (now, q))

    def test_the_neighbours_are_as_before(self):
        said = H.ask("esx08 오늘 CPU 사용률 어제보다 높아?", NOW)[1]
        self.assertIn("2026-12-24 00:00 ~ 2026-12-24 14:20", said)
        self.assertIn("'어제'보다 어떤지는 견주지 않은 답입니다", said)
        for q in ("esx08 오늘 CPU 사용률 12월보다 높아?", "esx08 오늘 CPU 사용률 4분기보다 높아?", "esx08 오늘 CPU 사용률 작년 11월보다 높아?", "esx08 오늘 CPU 사용률 11월 20일보다 높아?", "esx08 오늘 알림 11월보다 많아?",
                  "esx08 오늘 CPU 히트맵 11월보다 높아?", "esx08 오늘 11월보다 느려졌어?", "오늘 CPU 사용률 높은 VM 11월보다 많아?", "esx08 오늘 CPU 사용률 11월보다 높은 이유", "esx08 esx09 오늘 CPU 사용률 11월보다 높아?",
                  "esx08 오늘 CPU ready 11월보다 높아?", "esx08 오늘 CPU 사용률 13월보다 높아?"):
            self.assertNotIn("기간 비교(comparison)", H.ask(q, NOW)[1].splitlines()[0], q)


if __name__ == "__main__":
    unittest.main()
