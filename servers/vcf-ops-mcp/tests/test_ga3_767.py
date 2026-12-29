"""#767 O-53: 기간을 잘못 읽던 두 꼴 -- 연도 없는 날짜 범위와 "과거·저번 N일".

(a) "esx08 CPU 사용률 11월 20일부터 25일까지" 는 끝("25일")에 달이 없어 날짜로 읽히지 않았고 11월 20일 하루로 답했다.
    "20일부터 25일까지"(달 없음)·"11-20 부터 11-25 까지" 는 날짜로 전혀 읽히지 않아 말없이 기본 24시간이었다. "11월 20일부터" 도
    그 날 하루, "2025년 11월 20일부터 11월 25일까지" 는 끝이 올해라 1년이 넘는 기간이었다. 연도 없는 범위는 시작이 오늘 이전인
    가장 가까운 해(달)이고 끝 날은 그 날까지 넣는다.
(b) "과거 30일"·"과거 7일간"·"과거 3일 6시간 간격"·"저번 7일" 은 기간 읽기의 앞말에 과거·저번이 없어 말없이 기본 24시간이었다
    ("저번 2주" 는 못 읽은 기간이라는 되묻기). 이제 "지난 N…" 과 같이 읽는다.

Each test states main's answer in a comment. The neighbours (sentences main read right, and words that only contain these
syllables) are pinned to main's reading. The reader-level tests fix the clock with now_ms; the tool-level ones mock time.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import heatmap, timeofday, trend, vks      # noqa: E402
import test_review_rows_767 as R                            # noqa: E402
import test_slowdown as S                                   # noqa: E402

KST = dt.timezone(dt.timedelta(hours=9))
NOV27 = int(dt.datetime(2026, 11, 27, 13, 0, tzinfo=KST).timestamp() * 1000)     # the day the row was filed
OCT27 = S.NOW                                                                      # the suite's own clock
JAN3 = int(dt.datetime(2026, 1, 3, 9, 0, tzinfo=KST).timestamp() * 1000)          # the review's second clock


def at(y, mo, d, h=0, mi=0):
    return int(dt.datetime(y, mo, d, h, mi, tzinfo=KST).timestamp() * 1000)


def days(n, now=NOV27):
    return (now - n * 86_400_000, now)


class Reader(unittest.TestCase):
    svc = S.lab_service()

    def read(self, q, now=NOV27):
        return self.svc._parse_time_range("esx08 CPU 사용률 " + q, now_ms=now)


class TestADateRangeWithoutAYear(Reader):
    def test_the_shortened_end_is_the_same_month_and_the_end_day_is_in(self):
        # main: 11월 20일 하루 (2026-11-20 00:00 ~ 11-21 00:00)
        for q in ("11월 20일부터 25일까지", "11월 20일~25일", "11월 20일 ~ 25일", "11월 20일 - 25일"):
            with self.subTest(q=q):
                self.assertEqual(self.read(q), (at(2026, 11, 20), at(2026, 11, 26)))

    def test_month_day_with_dashes_is_a_range(self):
        # main: None -> the default 24 hours, silently
        for q in ("11-20 부터 11-25 까지", "11-20~11-25", "11-20 ~ 11-25"):
            with self.subTest(q=q):
                self.assertEqual(self.read(q), (at(2026, 11, 20), at(2026, 11, 26)))

    def test_a_range_still_to_come_this_year_is_last_years(self):
        # main: 2025-12-01 one day
        self.assertEqual(self.read("12월 1일부터 5일까지"), (at(2025, 12, 1), at(2025, 12, 6)))
        # main: 2025-11-20 one day (the suite's clock is 27 October)
        self.assertEqual(self.read("11월 20일부터 25일까지", now=OCT27), (at(2025, 11, 20), at(2025, 11, 26)))

    def test_an_end_with_no_year_takes_the_starts(self):
        # main: 2025-11-20 ~ 2026-11-26, more than a year
        self.assertEqual(self.read("2025년 11월 20일부터 11월 25일까지"), (at(2025, 11, 20), at(2025, 11, 26)))
        # main: 2025-11-20 one day
        self.assertEqual(self.read("2025년 11월 20일부터 25일까지"), (at(2025, 11, 20), at(2025, 11, 26)))
        # main: 2026-11-20 one day (the end went a year back, before its start)
        self.assertEqual(self.read("11월 20일부터 12월 5일까지"), (at(2026, 11, 20), NOV27))
        # main: 2026-11-20 one day ("작년" was dropped)
        self.assertEqual(self.read("작년 11월 20일부터 25일까지"), (at(2025, 11, 20), at(2025, 11, 26)))

    def test_from_a_day_runs_to_now(self):
        # main: that day alone
        for q in ("11월 20일부터", "11월 20일 이후", "11월 20일부터 지금까지", "11월 20일부터 오늘까지"):
            with self.subTest(q=q):
                self.assertEqual(self.read(q), (at(2026, 11, 20), NOV27))
        self.assertEqual(self.read("11월 20일부터 3일간"), (at(2026, 11, 20), at(2026, 11, 23)))
        self.assertEqual(self.read("11월 20일부터 CPU 피크"), (at(2026, 11, 20), NOV27))

    def test_what_main_read_right_is_read_the_same(self):
        for q, span in (("11/20~11/25", (at(2026, 11, 20), at(2026, 11, 26))),
                        ("11월 20일부터 11월 25일까지", (at(2026, 11, 20), at(2026, 11, 26))),
                        ("2026-11-20~2026-11-25", (at(2026, 11, 20), at(2026, 11, 26))),
                        ("12월 20일부터 1월 5일까지", (at(2025, 12, 20), at(2026, 1, 6))),
                        ("어제부터 오늘까지", (at(2026, 11, 26), NOV27)),
                        ("11월 20일", (at(2026, 11, 20), at(2026, 11, 21))),
                        # main ran on to now, past the 25th it was given; the end said is the end read since 2026-12-24 (weekuntil.clocked)
                        ("11월 20일 오후 1시부터 25일까지", (at(2026, 11, 20, 13), at(2026, 11, 26))),
                        ("지난달 20일부터 25일까지", (at(2026, 10, 1), at(2026, 11, 1))),
                        ("최근 3일~7일", days(3))):
            with self.subTest(q=q):
                self.assertEqual(self.read(q), span)

    def test_lengths_and_names_are_no_dates(self):
        # main read none of these as a period; neither does the branch
        for q in ("3일~7일 평균", "1일~2일 걸린 작업", "매월 1일~5일", "20일선", "11-20 부터"):
            with self.subTest(q=q):
                self.assertIsNone(self.read(q))
        self.assertIsNone(self.svc._parse_time_range("vm-11-20 CPU 사용률", now_ms=NOV27))
        self.assertIsNone(self.svc._parse_time_range("host-11-20~11-25 CPU 사용률", now_ms=NOV27))
        self.assertEqual(self.svc._parse_time_range("vm-11-20 CPU 사용률 지난 7일", now_ms=NOV27), days(7))


class TestPastAndLastTimeAsLeadWords(Reader):
    def test_they_read_as_jinan(self):
        # main: None (the default 24 hours) for every one but "과거 7일간" (read by its 간)
        for q, span in (("과거 30일", days(30)), ("과거 7일간", days(7)), ("과거 3일 6시간 간격", days(3)),
                        ("저번 7일", days(7)), ("과거 12시간", (NOV27 - 12 * 3_600_000, NOV27)),
                        ("과거 1년", days(365)), ("과거30일", days(30)), ("저번 2주", days(14))):
            with self.subTest(q=q):
                self.assertEqual(self.read(q), span)
                self.assertEqual(self.read(q), self.read(q.replace("과거", "지난").replace("저번", "지난")))

    def test_words_that_only_contain_them_are_left_alone(self):
        for q in ("과거 이력", "과거 버전", "저번에 본", "과거 이력 7일", "저번에 말한 7일"):
            with self.subTest(q=q):
                self.assertIsNone(self.read(q))
        # main asked to rephrase "과거 10분기"; as "지난 10분기" the minute rule would read ten minutes
        self.assertIsNone(self.read("과거 10분기"))
        self.assertIsNotNone(self.svc._unread_time("esx08 CPU 사용률 과거 10분기"))

    def test_a_count_no_calendar_holds_is_refused_not_defaulted(self):
        # main: the default 24 hours
        for q in ("과거 99999999일", "저번 1.5일", "과거 1,000일"):
            with self.subTest(q=q):
                self.assertIsNone(self.read(q))
                self.assertIsNotNone(self.svc._unread_time("esx08 CPU 사용률 " + q))

    def test_the_lists_beside_the_reader_know_them_too(self):
        # main: "과거 7일 대비 지난 7일" put the two weeks the wrong way round; the heatmap drew "저번 7일" as two weeks
        a, pa, b, pb = trend.split_periods("과거 7일 대비 지난 7일 esx08 CPU 사용률",
                                           lambda t: self.svc._parse_time_range(t, now_ms=NOV27))
        self.assertLess(pa[0], pb[0])
        self.assertEqual(heatmap.period_of("esx08 CPU 히트맵 저번 7일", "esx08")[0], 1)
        self.assertTrue(self.svc._SERIES_ASK.search("esx08 cpu 사용률 과거 1년"))
        self.assertFalse(self.svc._SERIES_ASK.search("esx08 cpu 사용률 과거 3개 버전 중"))



class TestRoundOneReview(Reader):
    """리뷰 R813: 새 규칙이 받는 문장을 좁힌다 -- 맞지 않는 문장은 main 이 읽던 그대로. 두 시계(11-27, 01-03) 모두.
    Review R813 narrows the new rules: what they do not match reads exactly as on main, at both review clocks."""

    def main_reads(self, q, now):
        # main 이 읽던 값: 그 날 하루 / what main read: that day alone
        return self.svc._parse_time_range("esx08 CPU 사용률 " + q, now_ms=now)

    def test_a_length_after_from_is_not_up_to_now(self):
        # R813-1: main 과 PR 1회차는 "12월 1일부터 1주일" 을 하루 / 지금까지(거의 1년)로 읽었다
        one_day = {NOV27: (at(2026, 11, 20), at(2026, 11, 21)), JAN3: (at(2025, 11, 20), at(2025, 11, 21))}
        for now in (NOV27, JAN3):
            for q in ("11월 20일부터 48시간", "11월 20일부터 일주일", "11월 20일부터 3일", "11월 20일부터 25일",
                      "11월 20일부터 보름", "11월 20일부터 1년", "11월 20일부터 3주", "11월 20일부터 25일 사이",
                      "11월 20일부터 25일 안에"):
                with self.subTest(q=q, now=now):
                    self.assertEqual(self.read(q, now), one_day[now])
        # 읽는 쪽이 이미 읽는 길이 꼴만 그 날부터 그 길이 / only lengths the reader already reads, from that day
        self.assertEqual(self.read("12월 1일부터 1주일", NOV27), (at(2025, 12, 1), at(2025, 12, 8)))
        self.assertEqual(self.read("11월 20일부터 2주간", JAN3), (at(2025, 11, 20), at(2025, 12, 4)))
        self.assertEqual(self.read("11월 20일부터 12시간 동안", NOV27), (at(2026, 11, 20), at(2026, 11, 20, 12)))
        # 그 길이가 지금을 넘으면 main 그대로 / past now, main's reading
        self.assertEqual(self.read("11월 20일부터 2주간", NOV27), one_day[NOV27])
        self.assertEqual(self.read("11월 20일부터 한 달간", NOV27), one_day[NOV27])

    def test_the_year_rolls_over_with_the_month(self):
        # 돌연변이 M2b·M7: 달이 해를 넘는 끝, month_after
        self.assertEqual(self.read("12월 28일부터 3일까지", JAN3), (at(2025, 12, 28), JAN3))
        self.assertEqual(self.read("12월 28일부터 3일까지"), (at(2025, 12, 28), at(2026, 1, 4)))
        self.assertEqual(self.read("11월 28일부터 3일까지"), (at(2025, 11, 28), at(2025, 12, 4)))
        self.assertEqual(self.read("11월 28일부터 3일까지", JAN3), (at(2025, 11, 28), at(2025, 12, 4)))
        # 끝의 해만 넘는 범위: 끝을 따로 읽으면 작년 1월이라 시작보다 앞섰다 / read alone the end fell in last January
        self.assertEqual(self.read("12월 28일부터 1월 5일까지", JAN3), (at(2025, 12, 28), JAN3))

    def test_an_end_with_its_own_year_keeps_it(self):
        # 돌연변이 M5a: 끝의 연도를 무시하면 6일이 된다 / ignoring the end's own year collapses it to six days
        self.assertEqual(self.read("2025년 11월 20일부터 2026년 11월 25일까지"), (at(2025, 11, 20), at(2026, 11, 26)))
        self.assertEqual(self.read("2025년 11월 20일부터 2026년 11월 25일까지", JAN3), (at(2025, 11, 20), JAN3))

    def test_the_neighbouring_lists_know_the_lead_words_with_a_unit(self):
        # 돌연변이 M3d(timeofday)·M3f(vks)·M3g(_PERIOD_COUNT), R813-6
        self.assertTrue(timeofday.RELATIVE_SPAN.search("esx08 cpu 사용률 과거 7일 오후 2시부터 4시까지"))
        self.assertTrue(timeofday.RELATIVE_SPAN.search("저번 3일 업무 시간"))
        for q in ("VKS 클러스터 상태 저번 7일", "과거 30일 파드 수", "과거1주 파드"):
            with self.subTest(q=q):
                self.assertTrue(vks.unsupported(q))
        for q in ("저번 3개 클러스터 상태", "과거 1.29 버전 VKS 클러스터", "VKS 노드 과거 2개", "저번 2 클러스터", "VKS 클러스터 과거 이력"):
            with self.subTest(q=q):
                self.assertFalse(vks.unsupported(q))
        self.assertEqual(self.svc._off_calendar("esx08 CPU 사용률 과거 99999999일", NOV27, counted_only=True), "과거 99999999일")
        self.assertEqual(self.svc._off_calendar("esx08 CPU 사용률 저번 99999999일", NOV27, counted_only=True), "저번 99999999일")

class TestThroughTheTools(unittest.TestCase):
    def test_a_month_day_range_is_the_window_asked_for(self):
        # main: "2025-11-20 ~ 2025-11-21" (one day; the suite's clock is 27 October)
        for tool, args in (("ops_query", {"request": "esx08 CPU 사용률 11월 20일부터 25일까지"}),
                           ("ops_get_metric", {"name": "esx08", "metric": "CPU 사용률", "request": "11월 20일~25일"})):
            with self.subTest(tool=tool):
                out = R.ask(tool, args, lab=R._Daily)
                self.assertIn("2025-11-26", json.dumps(out, ensure_ascii=False))

    def test_past_thirty_days_is_thirty_days(self):
        # main: "2026-10-26 13:00 ~ 2026-10-27 13:00" (the default 24 hours)
        for tool, args in (("ops_query", {"request": "esx08 CPU 사용률 과거 30일"}),
                           ("ops_get_metric", {"name": "esx08", "metric": "CPU 사용률", "request": "저번 30일"})):
            with self.subTest(tool=tool):
                text = json.dumps(R.ask(tool, args, lab=R._Daily), ensure_ascii=False)
                self.assertIn("2026-09-27 13:00", text)


if __name__ == "__main__":
    unittest.main()



class TestMonthLessRangesAreMains(Reader):
    """달 없는 범위("20일부터 25일까지")는 이 PR 이 읽지 않는다 -- main 그대로(관리자 결정 R813b). 아래 값은 main 2ac8635 이 11-27 에
    읽은 것이다. 이번 달로 읽던 두 판은 앞의 해·분기·주를 버렸고("작년 20일부터 25일까지" 를 2026-11-20~26) 조건을 기간으로 읽었다.
    Month-less ranges are not read by this PR: main's reading (admin decision R813b). The values are what main 2ac8635
    read on 27 November; the two versions that put them in this month dropped the year, quarter or week said before."""

    MAINS = (("작년 20일부터 25일까지", (at(2025, 1, 1), at(2026, 1, 1))),
             ("지난해 20일부터 25일까지", (at(2025, 1, 1), at(2026, 1, 1))),
             ("지난 분기 1일부터 10일까지", (at(2026, 7, 1), at(2026, 10, 1))),
             ("3분기 1일부터 10일까지", (at(2026, 7, 1), at(2026, 10, 1))),
             ("상반기 1일부터 10일까지", (at(2026, 1, 1), at(2026, 7, 1))),
             ("이번 주 1일부터 3일까지", (at(2026, 11, 23), NOV27)))
    NONE = ("2025년 20일부터 25일까지", "20일부터 25일까지", "20일~25일까지", "26일부터 2일까지", "25일부터 20일까지",
            "20일부터 30일까지", "3일부터 5일까지 걸려")

    def test_a_month_less_range_reads_as_on_main(self):
        for q, span in self.MAINS:
            with self.subTest(q=q):
                self.assertEqual(self.read(q), span)
        for q in self.NONE:
            with self.subTest(q=q):
                self.assertIsNone(self.read(q))
        for q in ("알림 발생 후 1일부터 3일까지 미해결", "1일부터 3일까지 지속된 알림", "메모리 7일부터 14일까지 부족할 것 같은 클러스터",
                  "스냅샷이 3일부터 7일까지 지난 VM", "업타임 10일부터 20일까지 넘은 호스트", "용량 소진까지 7일부터 30일 남은 클러스터",
                  "2025년 20일부터 25일까지 알림 보여줘", "esx08 CPU 히트맵 20일부터 30일까지", "VKS 클러스터 상태 20일부터 30일까지",
                  "데이터스토어 공간 언제 꽉 차? 20일부터 30일까지 기준", "ks-mgmt-cl01 클러스터에 VM 몇 대 더 올릴 수 있어? 20일부터 30일까지"):
            with self.subTest(q=q):
                self.assertIsNone(self.svc._parse_time_range(q, now_ms=NOV27))

    def test_a_range_that_names_a_month_is_a_calendar_range_even_with_a_condition(self):
        # 관리자 결정 R813b: 달을 말한 범위는 달력 범위다 / a range naming a month is a calendar range
        self.assertEqual(self.read("알림 발생 후 11월 1일부터 3일까지 미해결"), (at(2026, 11, 1), at(2026, 11, 4)))
        self.assertEqual(self.read("11월 20일부터 25일까지 걸려"), (at(2026, 11, 20), at(2026, 11, 26)))
        # 줄인 끝 뒤가 길이면 main 그대로 / a length after the shortened end keeps main's reading
        self.assertEqual(self.read("11월 20일~3일간"), (at(2026, 11, 20), at(2026, 11, 21)))


class TestNoAddedLine(unittest.TestCase):
    def test_a_window_cut_at_now_adds_no_line(self):
        # 리뷰 R813b-2: 기간을 쓰지 않은 답에도 "끝 날(…)이 아직 오지 않아" 가 붙었다 -- 그 줄은 없앴다(머리줄 날짜가 말한다)
        from product_mcp.tools import ToolService
        self.assertFalse(hasattr(ToolService, "_with_unarrived_end"))
        for tool, args in (("ops_query", {"request": "esx08 CPU 사용률 11월 20일부터 30일까지"}),
                           ("ops_query", {"request": "esx08 CPU 히트맵 20일부터 30일까지"}),
                           ("ops_get_metric", {"name": "esx08", "metric": "CPU 사용률", "request": "11월 20일~30일"})):
            with self.subTest(args=args):
                self.assertNotIn("아직 오지 않아", json.dumps(R.ask(tool, args, lab=R._Daily), ensure_ascii=False))


class TestADateNotYetComeIsMains(Reader):
    """리뷰 R813c-1: 연도 없이 아직 안 온 날은 main 의 규칙으로 작년이 된다 -- "12월 5일부터" 를 그 날부터 지금까지로 읽으니 1년 가까운
    창(알림 1년치)이 됐다. 그런 날은 main 그대로(그 날 하루), 문장이 지금까지라고 말했을 때만 지금까지.
    Review R813c-1: a date with no year that has not come yet is last year's by main's rule; read up to now it became a
    window of nearly a year. Such a date reads as on main (that day) unless the sentence itself says up to now."""

    def test_a_date_moved_to_last_year_is_that_day_alone(self):
        for now, q, span in ((NOV27, "12월 5일부터", (at(2025, 12, 5), at(2025, 12, 6))),
                             (NOV27, "11월 28일부터", (at(2025, 11, 28), at(2025, 11, 29))),
                             (NOV27, "11월 30일 이후", (at(2025, 11, 30), at(2025, 12, 1))),
                             (JAN3, "1월 5일부터", (at(2025, 1, 5), at(2025, 1, 6))),
                             (JAN3, "12월 5일부터", (at(2025, 12, 5), at(2025, 12, 6)))):
            with self.subTest(q=q, now=now):
                self.assertEqual(self.read(q, now), span)
        self.assertEqual(self.svc._parse_time_range("12월 5일부터 알림", now_ms=NOV27), (at(2025, 12, 5), at(2025, 12, 6)))

    def test_a_stated_year_or_a_said_up_to_now_still_runs_to_now(self):
        for q in ("12월 5일부터 지금까지", "12월 5일부터 계속", "2025년 12월 5일부터", "작년 12월 5일부터"):
            with self.subTest(q=q):
                self.assertEqual(self.read(q), (at(2025, 12, 5), NOV27))
        self.assertEqual(self.read("11월 20일부터"), (at(2026, 11, 20), NOV27))
        self.assertEqual(self.read("12월 5일부터 10일까지"), (at(2025, 12, 5), at(2025, 12, 11)))
