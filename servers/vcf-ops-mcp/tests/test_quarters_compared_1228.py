"""#1195 T-12 의 나머지: "작년 3분기 대비 올해 3분기"·"작년 상반기 대비 하반기" 의 뒤 기간이 앞 기간의 끝부터 오늘까지였다.
The second of two quarters or halves ran from the end of the first up to now."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_hours_of_a_day_1225 as H  # noqa: E402
import test_week_calendar_1222 as W  # noqa: E402

NOW = "2026-12-24T14:20"


def windows(q, now=NOW):
    return set(H.ask(q, now)[2].windows)


def at(text):
    return W.at(text if "T" in text else f"{text}T00:00")


class TestTwoPartsOfAYear(unittest.TestCase):
    def test_each_is_its_own(self):
        for q, a, b, c, d in (("작년 3분기 대비 올해 3분기", "2025-07-01", "2025-10-01", "2026-07-01", "2026-10-01"), ("올해 3분기 대비 작년 3분기", "2025-07-01", "2025-10-01", "2026-07-01", "2026-10-01"),
                              ("작년 3분기와 올해 3분기 비교", "2025-07-01", "2025-10-01", "2026-07-01", "2026-10-01"), ("2025년 3분기 대비 2026년 3분기 CPU 사용률", "2025-07-01", "2025-10-01", "2026-07-01", "2026-10-01"),
                              ("작년 상반기 대비 하반기", "2025-01-01", "2025-07-01", "2025-07-01", "2026-01-01"), ("작년 상반기와 하반기 비교", "2025-01-01", "2025-07-01", "2025-07-01", "2026-01-01"),
                              ("작년 3분기 대비 4분기", "2025-07-01", "2025-10-01", "2025-10-01", "2026-01-01"), ("작년 4분기 대비 올해 1분기", "2025-10-01", "2026-01-01", "2026-01-01", "2026-04-01"),
                              ("1분기 대비 2분기", "2026-01-01", "2026-04-01", "2026-04-01", "2026-07-01"), ("작년 3분기 대비 3분기", "2025-07-01", "2025-10-01", "2026-07-01", "2026-10-01"),
                              ("3분기 대비 작년 3분기", "2025-07-01", "2025-10-01", "2026-07-01", "2026-10-01"), ("재작년 3분기 대비 작년 3분기", "2024-07-01", "2024-10-01", "2025-07-01", "2025-10-01"),
                              ("작년 4분기 대비 올해 4분기", "2025-10-01", "2026-01-01", "2026-10-01", NOW)):
            self.assertEqual(windows(q), {(at(a), at(b)), (at(c), at(d))}, q)
        self.assertEqual(windows("1분기 대비 2분기", "2026-05-10T14:20"), {(at("2026-01-01"), at("2026-04-01")), (at("2026-04-01"), at("2026-05-10T14:20"))})

    def test_the_clusters_of_two_halves(self):
        said = H.ask("작년 상반기 대비 하반기 클러스터 CPU 사용률", NOW)[1]
        self.assertIn("뒤 기간 07-01(화)~12-31(수)", said.splitlines()[0])                       # of 2025; 2026-07-01 is a Wednesday
        self.assertIn("뒤 기간 07-01(수)", H.ask("작년 상반기 대비 올해 하반기 클러스터 CPU 사용률", NOW)[1].splitlines()[0])

    def test_what_is_not_two_such_parts_is_as_before(self):
        last = (at("2026-01-01"), at(NOW))
        self.assertEqual(windows("작년 하반기 대비 상반기"), {(at("2025-07-01"), at("2026-01-01")), last})
        self.assertEqual(windows("작년 대비 올해"), {(at("2025-01-01"), at("2026-01-01")), last})
        self.assertEqual(windows("지난 분기 대비 이번 분기"), {(at("2026-07-01"), at("2026-10-01")), (at("2026-10-01"), at(NOW))})
        self.assertEqual(windows("작년 3분기부터 올해 3분기까지 비교"), {(at("2025-07-01"), at("2025-10-01")), (at("2025-10-01"), at(NOW))})
        self.assertEqual(windows("작년 1분기 2분기 3분기 비교"), {(at("2025-01-01"), at("2025-04-01")), (at("2025-04-01"), at(NOW))})
        early = "2026-05-10T14:20"                          # the third quarter is still to come
        self.assertEqual(windows("작년 3분기 대비 올해 3분기", early), {(at("2025-07-01"), at("2025-10-01")), (at("2025-10-01"), at(early))})


if __name__ == "__main__":
    unittest.main()
