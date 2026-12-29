"""#956 O-54 · #1195 O-71: "주말 제외하지 마세요" 가 주말만의 값이었고, "esx08 제외하지 마세요" 는 빼라는 말로 읽혀 "적용하지 않음" 이 붙거나 거절됐다.
What is not to be left out was the only thing answered, or was taken for an exclusion."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_alert_scope_447 as S  # noqa: E402
import test_hours_of_a_day_1225 as H  # noqa: E402
from product_mcp import scope  # noqa: E402

NOW = "2026-12-24T14:20"


def said(q, **kw):
    return H.ask(q, NOW, **kw)[1].splitlines()[0]


class TestDaysKeptIn(unittest.TestCase):
    def test_every_day_is_read(self):
        for q in ("지난 7일 esx08 CPU 사용률 추이 주말 제외하지 마세요", "주말 제외하지 말고 지난 7일 esx08 CPU 사용률 추이", "지난 7일 esx08 CPU 사용률 추이 주말도 제외하지 말고 보여줘", "지난 7일 주말 제외 없이 esx08 CPU 사용률 추이",
                  "esx08 지난달 CPU 사용률 추이 평일 제외하지 마세요"):
            self.assertTrue(said(q).startswith("esx08.rainbow.lab CPU 사용률, 기간(period)"), (q, said(q)[:120]))
        self.assertNotIn("time filter", said("지난 7일 CPU 사용률 추이 주말 제외하지 마세요", tool="ops_get_metric", name="esx08", metric="cpu usage"))

    def test_every_day_of_a_ranking_and_of_a_night(self):
        for q in ("지난 7일 CPU 높은 VM 주말 제외하지 마세요", "지난 7일 CPU 사용률 높은 VM 주말 제외하지 마세요", "주말 제외하지 말고 지난 7일 CPU 사용률 높은 VM", "지난 7일 CPU 사용률 높은 VM 평일 제외하지 마세요"):
            self.assertTrue(said(q).startswith("VM CPU 사용률 지난 7일(last 7 days) 평균(avg) 상위 2개"), (q, said(q)[:120]))
        self.assertTrue(said("지난 7일 CPU 사용률 높은 VM 주말 제외하지 마세요", tool="ops_top_n").startswith("VM CPU 사용률 지난 7일"))
        for q in ("지난 7일 esx08 CPU 사용률 추이 주말 제외하지 말고 야간만", "esx08 지난 7일 야간 CPU 사용률 주말 제외하지 마세요"):
            self.assertTrue(said(q).startswith("시간대 조건(time filter): 야간 22~06시(night) KST, 56/167개"), (q, said(q)[:120]))
        self.assertTrue(said("지난 7일 CPU 사용률 높은 VM 주말 제외하지 말고 야간만").startswith("시간대 조건(야간 22~06시(night))은 대상 하나의"))
        for q, head in (("지난 7일 CPU 사용률 높은 VM 주말 제외하고", "시간대 조건(주말 빼고 = 평일"), ("지난 7일 CPU 사용률 높은 VM 평일은 빼고 주말은 제외하지 마세요", "시간대 조건(평일 빼고 = 주말"), ("지난 7일 CPU 사용률 높은 VM 주말만", "VM CPU 사용률 2026-12-19 ~ 2026-12-20")):
            self.assertTrue(said(q).startswith(head), (q, said(q)[:120]))

    def test_a_length_that_is_not_read_is_still_refused(self):
        self.assertTrue(said("평일 빼지 말고 2주 esx08 CPU 사용률").startswith("시간대 조건("))

    def test_days_left_out_still_are(self):
        for q, days in (("지난 7일 esx08 CPU 사용률 추이 주말 제외하고", "주말 빼고 = 평일"), ("지난 7일 esx08 CPU 사용률 추이 주말만", "주말(weekend)"), ("지난 7일 주말 빼고 평일은 제외하지 마 esx08 CPU 사용률 추이", "주말 빼고 = 평일")):
            self.assertTrue(said(q).startswith(f"시간대 조건(time filter): {days}"), (q, said(q)[:120]))


class TestNamesKeptIn(unittest.TestCase):
    def test_no_word_of_an_exclusion(self):
        for end in ("제외하지 말고", "제외하지 마세요", "제외하지 마십시오", "빼지 마세요", "빼지 마"):
            self.assertEqual(scope.excluded(f"esx08 {end} 클러스터 남은 기간"), [], end)
            self.assertTrue(said(f"esx08 {end} 클러스터 남은 기간").startswith("용량 예측값"), end)          # of every cluster; this lab has no forecast
            self.assertIn("상위 2개입니다", said(f"어제 esx08 {end} CPU 사용률 높은 호스트"), end)
        for end in ("제외하지 마세요", "제외하지 마십시오", "빼지 마세요"):
            for kw in ({}, {"name": "esx08"}):
                head = S._ask(S.WideLabClient(), f"esx08 {end} 알림", **kw)["reply"].splitlines()[0]
                self.assertTrue(head.startswith("알림(Alerts) 진행 중(ACTIVE) 7건"), (end, kw, head))

    def test_a_list_is_kept_in_whole(self):
        for q in ("esx08이랑 esx09 제외하지 마세요 알림", "esx08, esx09 빼지 마세요 알림", "esx08 호스트와 esx09 호스트는 제외하지 마세요 알림", "esx08이나 esx09 제외하지 마세요 알림"):
            self.assertEqual(scope.kept_in(q, polite=True), {"esx08", "esx09"}, q)
            if "호스트" not in q:                               # with the kind said, of every host
                self.assertIn("진행 중(ACTIVE) 7건", S._ask(S.WideLabClient(), q)["reply"].splitlines()[0], q)
        self.assertEqual(scope.kept_in("ks-mgmt-cl01 esx08 제외하지 마세요"), {"esx08"})               # by a space alone the first may be the scope

    def test_an_exclusion_is_still_one(self):
        self.assertEqual(scope.excluded("esx08 제외하고 클러스터 남은 기간"), ["esx08"])
        self.assertIn("제외 'esx08' 은(는) 클러스터 단위 값에 적용하지 않음", said("esx08 제외하고 클러스터 남은 기간"))
        self.assertIn("'esx08' 이름의 클러스터 0개", said("esx08 클러스터 남은 기간"))
        self.assertIn("esx08", scope.excluded("esx08 제외하지 마스터 노드만"))


if __name__ == "__main__":
    unittest.main()
