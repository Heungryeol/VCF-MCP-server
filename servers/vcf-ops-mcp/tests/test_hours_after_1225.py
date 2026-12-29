"""달·해만 말한 한 대상의 지표, 어젯밤의 시각, 하루의 업무 시간(#1217 의 뒤, 결정 2026-12-25).

"11월 esx08 CPU 사용률" 은 "추이" 를 붙여야만 답이 나왔고, "어젯밤 22시부터 6시까지" 는 하나로 정해진 날을 되물었고, "어제 업무 시간 알림" 은 거절이었다.
One object's metric with only a month or a year said, the hours of last night, and one day's business hours."""
import asyncio
import re
import unittest
from unittest import mock

import test_hours_of_a_day_1225 as H
import test_week_calendar_1222 as W
from product_mcp import phrases, timeofday
from product_mcp.tools import ToolService

NOW = "2026-12-24T09:01"          # a Thursday


def at(text):
    return W.at(text)


class TestOneMetricOverAPeriod(unittest.TestCase):
    def test_the_period_alone_is_enough(self):
        for said, begin, end in (("11월", "2026-11-01T00:00", "2026-12-01T00:00"), ("작년 12월", "2025-12-01T00:00", "2026-01-01T00:00"), ("2025년 11월", "2025-11-01T00:00", "2025-12-01T00:00"),
                                 ("올해", "2026-01-01T00:00", NOW), ("이번 달", "2026-12-01T00:00", NOW), ("상반기", "2026-01-01T00:00", "2026-07-01T00:00"),
                                 ("한달간", "2026-11-24T09:01", NOW), ("과거 한 달", "2026-11-24T09:01", NOW)):
            for rest in ("esx08 CPU 사용률", "esx08 메모리 사용률 현황", "esx08 CPU 사용률 요약"):
                _out, said_, lab = H.ask(f"{said} {rest}", NOW)
                self.assertIn("평균(avg)", said_, (said, rest))
                self.assertEqual((min(a for a, _ in lab.windows), max(b for _, b in lab.windows)), (at(begin), at(end)), (said, rest))

    def test_with_hours_only_those(self):
        for said in ("11월 9시부터 18시까지", "2025년 11월 9~18시", "올해 9시부터 18시까지", "한달간 9시부터 18시까지", "매일 9시부터 18시까지", "11월 업무 시간", "업무 시간"):
            for rest in ("esx08 CPU 사용률", "esx08 CPU 사용률 현황"):
                answer = H.ask(f"{said} {rest}", NOW)[1]
                self.assertTrue(answer.startswith("시간대 조건(time filter)"), (said, rest, answer[:150]))
                numbers = next(line for line in answer.split("\n") if line.startswith("| ") and line[2].isdigit())
                self.assertEqual([float(x) for x in numbers.strip("| ").split(" | ")[1:3]], [9.0, 17.0], (said, rest))
        self.assertTrue(H.ask("평일 esx08 CPU 사용률", NOW)[1].startswith("시간대 조건(time filter): 평일(weekdays)"))

    def test_what_is_no_one_metric_is_left_alone(self):
        for q in ("지난 7일 esx08 요약", "esx08 CPU 사용률", "esx08 CPU 사용률 현황", "esx08 CPU weekdays except friday"):
            self.assertNotIn("평균(avg)", H.ask(q, NOW)[1], q)

    def test_more_than_one_period_is_not_read_as_the_first(self):
        """Taken wherever a period was read, "11월 말고 12월" was November and "… 예측" the values of the past."""
        for q in ("11월과 12월 esx08 CPU 사용률", "esx08 CPU 사용률 11월 말고 12월", "올해 esx08 CPU 사용률 예측", "11월부터 esx08 CPU 사용률", "12월 말까지 esx08 CPU 사용률",
                  "esx08 CPU 사용률 업무 시간 빼고", "업무 시간이랑 야간 esx08 CPU 사용률 비교", "다음 달 esx08 CPU 사용률"):
            self.assertNotIn("평균(avg)", H.ask(q, NOW)[1], q)
        self.assertIn("2026-12-23 22:00 ~ 2026-12-24 00:00 KST", H.ask("어젯밤 11시 esx08 CPU 사용률", NOW)[1])        # its hour is read now, not the night without it
        self.assertIn("기간 비교(comparison)", H.ask("11월 esx08 CPU 사용률 12월과 비교", NOW)[1])          # of esx08, once the table of everything
        self.assertNotIn("업무 시간 esx08 CPU 사용률 추이", H.ask("esx08 CPU 사용률 업무 시간 빼고", NOW)[1])

    def test_how_the_question_ends(self):
        for rest in ("확인해줘", "어땠어?", "좀 보여줘", "몇 %야?", "분석해줘", "얼마였어?", "평균"):
            self.assertIn("평균(avg)", H.ask(f"11월 esx08 CPU 사용률 {rest}", NOW)[1], rest)

    def test_a_refusal_does_not_ask_for_what_was_said(self):
        said = H.ask("지난 7일 9시부터 18시까지 esx08 CPU 가장 높았던 시간", NOW)[1]
        self.assertNotIn("대상 이름과 지표를 함께", said)
        self.assertIn("'지난 7일 9시부터 18시까지 esx08 CPU 사용률 추이' 처럼", said)
        self.assertTrue(H.ask("지난 7일 9시부터 18시까지 esx08 CPU 사용률 추이", NOW)[1].startswith("시간대 조건(time filter)"))       # what is offered is answered
        said = H.ask("지난 7일 9시부터 18시까지 esx08 네트워크 드롭", NOW)[1]
        self.assertNotIn("대상 이름과 지표를 함께", said)
        self.assertIn("적용하지 못하므로", said)
        self.assertIn("대상 이름과 지표를 함께", H.ask("업무 시간 전체 VM CPU 추이", NOW)[1])


class TestTheDaySaidByItsCount(unittest.TestCase):
    """"이틀 전 9시부터 18시까지" was read as those hours of each of two days, and "사흘 전 … 알림" refused (sentence QA of 725d5b1f, P2-1)."""
    NOW = "2026-12-24T14:20"
    BACK = (("이틀 전", 22), ("이틀전", 22), ("2일 전", 22), ("사흘 전", 21), ("삼일 전", 21), ("나흘 전", 20), ("엿새 전", 18), ("일주일 전", 17), ("1주일 전", 17), ("열흘 전", 14), ("2주 전", 10), ("보름 전", 9))

    def test_so_long_ago_is_one_day(self):
        for said, day in self.BACK:
            for hours, a, b in (("9시부터 18시까지", 9, 18), ("14시~16시", 14, 16)):
                span = (at(f"2026-12-{day:02d}T{a:02d}:00"), at(f"2026-12-{day:02d}T{b}:00"))
                for rest in ("esx08 CPU 사용률 추이", "esx08 CPU 사용률", "알림", "esx08 네트워크 드롭"):
                    _out, answer, lab = H.ask(f"{said} {hours} {rest}", self.NOW)
                    self.assertIn(span, lab.windows + lab.alert_ranges, (said, hours, rest))
                    self.assertNotIn("시간대 조건", answer, (said, hours, rest))
            if said == "엿새 전":
                continue                            # "엿새 전 알림" alone is no period to the reader, on main as here
            lab = H.ask(f"{said} 업무 시간 알림", self.NOW)[2]
            self.assertIn((at(f"2026-12-{day:02d}T09:00"), at(f"2026-12-{day:02d}T18:00")), lab.alert_ranges, said)

    def test_a_length_is_still_many_days(self):
        for said in ("이틀간", "지난 이틀", "지난 3일", "사흘 동안"):
            self.assertTrue(H.ask(f"{said} 9시부터 18시까지 esx08 CPU 사용률 추이", self.NOW)[1].startswith("시간대 조건(time filter): 매일 09~18시"), said)
            self.assertEqual(H.ask(f"{said} 9시부터 18시까지 알림", self.NOW)[2].alert_ranges, [], said)


class TestTheDayThatIsKept(unittest.TestCase):
    def test_the_hours_are_of_that_day(self):
        for said, begin, end in (("어제 말고 오늘 0시부터 8시까지", "24T00:00", "24T08:00"), ("오늘 말고 어제 9시부터 12시까지", "23T09:00", "23T12:00"), ("어제가 아니라 오늘 0시~8시", "24T00:00", "24T08:00")):
            for rest in ("알림", "esx08 CPU 사용률 추이"):
                lab = H.ask(f"{said} {rest}", NOW)[2]
                self.assertIn((at(f"2026-12-{begin}"), at(f"2026-12-{end}")), lab.alert_ranges + lab.windows, (said, rest))


class TestWordsBesideTheHours(unittest.TestCase):
    def test_the_end_of_the_month_is_a_day_only_before_the_hours(self):
        self.assertIsNotNone(timeofday.nearest_hours("9시부터 18시까지 월말 보고용 esx08 CPU 추이", at(NOW)))
        for q in ("월말 9시부터 18시까지 esx08 CPU 추이", "월말에 9시부터 18시까지 알림", "9시부터 18시까지 크리스마스 알림"):
            self.assertIn("부분을 어제 9시부터 18시까지", H.ask(q, NOW)[1], q)

    def test_a_number_before_a_word_that_begins_with_si_is_no_clock(self):
        self.assertIsNone(timeofday.CLOCKS.search("VLAN 9~18 시작 알림"))

    def test_a_list_says_that_the_hours_were_not_used(self):
        for q, said in (("업무 시간 호스트 목록", "업무 시간"), ("지난주 업무 시간 호스트 목록", "지난주 업무 시간"), ("야간 VM 목록", "야간")):
            self.assertIn(f"요청한 기간('{said}')은 이 답에 쓰지 않았습니다", H.ask(q, NOW)[1], q)

    def test_a_refused_alert_question_is_shown_an_alert_question(self):
        for q in ("업무 시간 알림", "야간 알림"):
            said = H.ask(q, NOW)[1]
            self.assertIn("'어제 9시부터 18시까지 알림'", said, q)
            self.assertNotIn("CPU 사용률", said, q)


class TestWhatStandsAfterTheHours(unittest.TestCase):
    """Only a particle, a name, a metric, a period, an asking word or the end may. A list of ways to turn hours down missed "야간 시간은 빼고" and "업무 시간 끝난
    뒤": the values of those very hours went out (QA of ca936adc)."""
    WORDS = ("업무 시간", "근무 시간", "야간", "새벽", "야간 시간", "새벽 시간대", "주말 시간", "평일 시간")
    ORDERS = ("{} esx08 CPU 사용률 추이", "esx08 CPU 사용률 추이 {}", "esx08 {} CPU 사용률 추이")

    def test_what_is_not_read_is_refused(self):
        for word in self.WORDS:
            for after in (" 빼고", " 제외하고", "은 빼고", "만 빼고", " 이후", " 전", " 끝난 뒤", " 지난 뒤", " 직전", " 백업 제외", " 1시간 전", " 대신", "까지"):
                for order in self.ORDERS:
                    q = order.format(word + after)
                    _out, said, lab = H.ask(q, NOW)
                    if after != " 1시간 전":              # another time beside it: as before
                        self.assertEqual(lab.windows, [], q)
                    self.assertNotIn("추이' 처럼", said, q)          # nor is what was turned down offered
                    # With a period said they had been answered with the values of the very hours left out.
                    # Two times that stand apart are answered as before (test_two_times_1227), but where the hours are left out.
                    whole = f"지난 7일 {q}"
                    if phrases.one_time(whole) or phrases.leaves_out_hours(whole):
                        self.assertEqual(H.ask(whole, NOW)[2].windows, [], q)
        for q in ("excluding night hours esx08 CPU usage trend", "esx08 CPU usage trend after business hours", "주말 이후 esx08 CPU 사용률 추이", "야간 시간대 제외 지난 7일 esx08 CPU 추이"):
            self.assertEqual(H.ask(q, NOW)[2].windows, [], q)

    def test_a_word_not_read_is_said_beside_the_values(self):
        """With a period these had been answered: refused by the allow-list, "지난 7일 야간 얼마야?" lost its answer (QA of d67e0990)."""
        said = H.ask("지난 7일 야간 무렵 esx08 CPU 사용률 추이", NOW)[1]
        self.assertTrue(said.startswith("시간대 조건(time filter): 야간 22~06시"), said[:150])
        self.assertIn("'야간 무렵' 에서 시간대 뒤의 말은 읽지 못했습니다", said)
        self.assertEqual(H.ask("야간 무렵 esx08 CPU 사용률 추이", NOW)[2].windows, [])          # refused before as well: no period
        for q in ("esx08 CPU 사용률 지난 7일 야간 얼마야?", "지난 7일 업무 시간 기준 esx08 CPU 사용률 평균", "esx08 CPU 사용률 추이 주말 좀 보여줘", "주말 동안의 esx08 CPU 사용률 추이",
                  "지난 7일 업무 시간으로 esx08 CPU 사용률 추이", "esx08 CPU 사용률 지난달 평일 기준", "지난 7일 [업무 시간] esx08 CPU 추이", '지난 7일 "야간" esx08 CPU 추이', "지난 7일 업무 시간 우리 esx08 CPU 추이",
                  "지난 7일 야간 중 esx08 CPU 추이", "지난 7일 야간대 esx08 CPU 추이", "지난 7일 업무 시간 내내 esx08 CPU 추이", "지난 7일 업무 시간 램 사용률 esx08"):
            said = H.ask(q, NOW)[1]
            self.assertTrue(said.startswith("시간대 조건(time filter)"), (q, said[:150]))
            self.assertNotIn("읽지 못했습니다", said, q)

    def test_a_name_without_a_digit_may_stand_there(self):
        self.assertEqual(timeofday.hours_misplaced("야간 mgmtdb CPU 추이", "mgmtdb.rainbow.lab"), "")
        self.assertEqual(timeofday.hours_misplaced("야간 mgmtdb CPU 추이"), "야간 mgmtdb")

    def test_the_hours_said_beside_the_name_are_the_ones_meant(self):
        now = "2026-12-24T14:20"
        for said, label in (("업무 시간(8~17시)", "평일(weekdays) 업무 시간 08~17시"), ("업무 시간 10시부터 12시까지", "평일(weekdays) 업무 시간 10~12시"), ("야간 23시부터 5시까지", "야간 23~05시"),
                            ("야간 22시부터 6시까지", "야간 22~06시"), ("새벽 2시부터 4시까지", "매일 02~04시")):
            answer = H.ask(f"지난주 {said} esx08 CPU 추이", now)[1]
            self.assertTrue(answer.startswith("시간대 조건(time filter)") and label in answer[:110], (said, answer[:150]))
            self.assertIn("2026-12-14 00:00 ~ 2026-12-21 00:00", answer, said)
        # Of one day they are its stretch, the night's into the next morning.
        for said, begin, end in (("어제 업무 시간(9~18시)", "23T09:00", "23T18:00"), ("12월 21일 업무 시간(9~18시)", "21T09:00", "21T18:00"), ("어제 야간 22시부터 6시까지", "23T22:00", "24T06:00"),
                                 ("어제 새벽 2시부터 4시까지", "23T02:00", "23T04:00")):
            for rest in ("esx08 CPU 추이", "알림"):
                lab = H.ask(f"{said} {rest}", now)[2]
                self.assertIn((at(f"2026-12-{begin}"), at(f"2026-12-{end}")), lab.windows + lab.alert_ranges, (said, rest))

    def test_a_name_and_hours_at_odds_are_asked_back(self):
        for said in ("야간 (09~18시)", "새벽 9시~18시", "업무 시간 22시부터 6시까지"):
            for rest in ("esx08 CPU 추이", "알림"):
                _out, answer, lab = H.ask(f"지난 7일 {said} {rest}", NOW)
                self.assertIn(f"'{said}' 은(는) 이름과 시각이 어긋납니다", answer, rest)
                self.assertEqual(lab.windows + lab.alert_ranges, [], (said, rest))
        # Of one day the clocks are what is asked: refused, "어제 업무 시간 8시부터 9시까지 알림" lost the answer it had.
        for said, begin, end in (("어제 업무 시간 22시부터 6시까지", "2026-12-23T22:00", "2026-12-24T06:00"), ("어제 야간 9시부터 18시까지", "2026-12-23T09:00", "2026-12-23T18:00"),
                                 ("어제 업무 시간 8시부터 9시까지", "2026-12-23T08:00", "2026-12-23T09:00"), ("어제 새벽 6시부터 9시까지", "2026-12-23T06:00", "2026-12-23T09:00")):
            self.assertIn((at(begin), at(end)), H.ask(f"{said} esx08 CPU 추이", NOW)[2].windows, said)
        self.assertEqual(H.ask("제외 야간 esx08 CPU 추이", NOW)[2].windows, [])

    def test_the_name_turned_down_for_the_clocks(self):
        now = "2026-12-24T14:20"
        self.assertIn((at("2026-12-23T09:00"), at("2026-12-23T18:00")), H.ask("어제 야간 말고 9시부터 18시까지 esx08 CPU 추이", now)[2].windows)
        self.assertTrue(H.ask("지난 7일 업무 시간 말고 22시부터 6시까지 esx08 CPU 추이", now)[1].startswith("시간대 조건(time filter): 매일 22~06시"))

    def test_a_word_inside_an_objects_name_says_no_hours(self):
        for name in ("야간배치-01", "주말_db01", "심야정산-02", "db-업무시간-1"):
            q = f"지난 7일 {name} CPU 사용률 추이"
            self.assertEqual(timeofday.hours_misplaced(q, name), "", name)
        # Only the name that is given is set aside: by its shape alone "평일9-18시" and "업무시간_평균" were taken for names and the whole seven days went out.
        for said, label in (("평일9-18시", "평일(weekdays) 매일 09~18시"), ("야간22-06시", "야간 22~06시"), ("업무시간_평균", "업무 시간 09~18시"), ("새벽2-4시", "02~04시")):
            self.assertIn(label, H.ask(f"지난 7일 {said} esx08 CPU 사용률 추이", NOW)[1].split("KST")[0], said)

    def test_what_is_read_still_is(self):
        for word in self.WORDS:
            for after in ("", "에", "에만", "만", " 동안", "의", "에는"):
                for order in self.ORDERS:
                    q = "지난 7일 " + order.format(word + after)      # "새벽" with no period is refused, as before
                    self.assertTrue(H.ask(q, NOW)[1].startswith("시간대 조건(time filter)"), q)
        for q, days in (("주말 빼고 야간 esx08 CPU 추이", "주말 빼고 = 평일"), ("야간 주말 제외 esx08 CPU 추이", "주말 빼고 = 평일"),
                        ("업무시간에 esx08 CPU 추이", "업무 시간 09~18시"), ("지난주 업무 시간 9시~18시 esx08 CPU 추이", "업무 시간 09~18시"), ("야간 지난 7일 esx08 CPU 추이", "야간 22~06시"),
                        ("esx08 CPU 사용률 지난 14일 주말 빼고 평일은 제외하지 마", "주말 빼고 = 평일"), ("esx08 CPU 추이 평일 외", "평일 빼고 = 주말")):
            said = H.ask(q, NOW)[1]
            self.assertTrue(said.startswith("시간대 조건(time filter)") and days in said[:120], (q, said[:120]))


class TestWhatARefusalOffers(unittest.TestCase):
    def test_the_same_period_and_the_same_hours(self):
        """For "작년 12월 업무 시간" it offered all of last year, for "11월" the last seven days, for "평일 업무 시간" whole weekdays (sentence QA of 9587c046)."""
        for said in ("작년 12월 업무 시간", "11월 업무 시간", "평일 업무 시간", "지난 7일 평일 9시부터 18시까지", "2025년 11월 야간"):
            answer = H.ask(f"{said} esx08 CPU 가장 높았던 시간", NOW)[1]
            period = "지난 7일 " if said == "평일 업무 시간" else ""          # with no period said, the seven days read are said in the offer
            self.assertIn(f"'{period}{said} esx08 CPU 사용률 추이' 처럼", answer, said)
            self.assertTrue(H.ask(f"{said} esx08 CPU 사용률 추이", NOW)[1].startswith("시간대 조건(time filter)"), said)

    def test_nothing_for_another_period_or_other_hours(self):
        for q in ("지난달과 지난 7일 업무 시간 esx08 CPU 가장 높았던 시간", "지난 7일 새벽 esx08 CPU 가장 높았던 시간", "3일 전부터 업무 시간 esx08 CPU 가장 높았던 시간"):
            said = H.ask(q, NOW)[1]
            for offer in re.findall(r"'([^']+추이)' 처럼", said):
                self.assertEqual(timeofday.time_mask(offer)[1:3], timeofday.time_mask(q)[1:3], q)
                self.assertNotIn(q[:4], ("지난달과", "3일 전"), offer)

    def test_not_the_very_hours_left_out(self):
        for out in ("제외", "빼고", "말고"):
            self.assertNotIn("esx08 CPU 사용률 추이'", H.ask(f"야간 {out} esx08 CPU 가장 높았던 시간", NOW)[1], out)
            for said in ("야간", "지난 7일 업무 시간"):
                answer = H.ask(f"{said} {out} esx08 CPU 사용률 추이", NOW)[1]
                self.assertNotIn("평균(avg)", answer, (said, out))
                self.assertIn("시간대 조건(", answer, (said, out))

    def test_nothing_for_what_is_left_out(self):
        for q in ("지난 7일 9시부터 18시까지 esx08 CPU 제외하고 메모리", "esx08 CPU 말고 지난 7일 업무 시간 가장 높았던 시간"):
            self.assertNotIn("추이' 처럼", H.ask(q, NOW)[1], q)

    def test_last_nights_alerts(self):
        self.assertIn("'어제 22시부터 오늘 6시까지 알림' 처럼", H.ask("어제 야간 알림", NOW)[1])
        for q in ("어제 22시부터 오늘 6시까지 알림", "어젯밤 22시부터 오늘 6시까지 알림", "어젯밤 10시부터 오늘 새벽 6시까지 알림"):
            self.assertIn((at("2026-12-23T22:00"), at("2026-12-24T06:00")), H.ask(q, NOW)[2].alert_ranges, q)
        self.assertIn((at("2026-12-23T18:00"), at("2026-12-24T09:00")), H.ask("어젯밤부터 오늘 9시까지 알림", NOW)[2].alert_ranges)


class TestTheDirectTool(unittest.TestCase):
    """ops_get_metric dropped the hours and called the whole days "요청한 기간": only ops_query judged it (code review of 725d5b1f)."""

    def test_hours_not_filtered_by_are_refused_there_too(self):
        for q in ("지난 7일 9시부터 18시까지 네트워크 드롭", "지난 7일 업무 시간 네트워크 드롭", "지난 7일 9시부터 18시까지 느려졌어?"):
            said = H.ask(q, NOW, "ops_get_metric", name="esx08")[1]
            self.assertIn("시간대 조건(", said, q)
            self.assertIn("적용하지 못하므로", said, q)

    def test_what_is_filtered_or_says_no_hours_stays(self):
        for q in ("지난 7일 9시부터 18시까지 CPU 사용률 비교", "지난 7일 9시부터 18시까지 CPU 사용률"):
            self.assertTrue(H.ask(q, NOW, "ops_get_metric", name="esx08")[1].startswith("시간대 조건(time filter)"), q)
        self.assertNotIn("시간대 조건", H.ask("지난 7일 네트워크 드롭", NOW, "ops_get_metric", name="esx08")[1])

    def test_one_days_business_hours_are_read(self):
        lab = H.ask("어제 업무 시간 네트워크 드롭", NOW, "ops_get_metric", name="esx08")[2]
        self.assertIn((at("2026-12-23T09:00"), at("2026-12-23T18:00")), lab.windows)


class TestAComparison(unittest.TestCase):
    def test_with_hours_it_is_refused_before_anything_is_read(self):
        for q in ("지난 7일 9시부터 18시까지 esx08 esx09 CPU 사용률 비교", "web-01 db-01 지난 7일 9시부터 18시까지 CPU 비교", "esx08 지난 7일 9시부터 18시까지 CPU 사용률 지난주와 비교",
                  "esx08 CPU 지난주와 이번 주 업무 시간 비교"):
            _out, said, lab = H.ask(q, NOW)
            self.assertIn("시간대 조건(", said, q)
            self.assertNotIn("time filter", said, q)
            self.assertEqual(lab.windows, [], q)
        self.assertIn("비교 결과", H.ask("esx08 esx09 지난 7일 CPU 비교", NOW)[1])


class Pieces(H.Lab):
    """Every end belongs to the piece too, as Operations may send it; `hole` is a span with no points; `slow` seconds a read."""
    hole, slow = None, 0.0

    async def send(self, prepared):
        if "/stats" in str(prepared.url) and self.slow:
            await asyncio.sleep(self.slow)
        return await super().send(prepared)

    def stats(self, rid, keys, begin, end, unit, count):
        out = super().stats(rid, keys, begin, end, unit, count)
        for stat in out["stat-list"]["stat"]:
            times = list(range(begin, min(end, self.now) + 1, W.HOUR)) if begin % W.HOUR == 0 else []
            if self.hole:
                times = [t for t in times if not self.hole[0] <= t <= self.hole[1]]
            stat["timestamps"], stat["data"] = times, [self.value(t - W.HOUR, rid) for t in times]
        return out


class TestPiecesOfALongPeriod(unittest.TestCase):
    Q = "지난 분기 9시부터 18시까지 esx08 CPU 사용률 추이"

    def test_a_point_at_the_seam_is_counted_once(self):
        said = H.ask(self.Q, NOW, lab=Pieces(at(NOW)))[1]
        self.assertIn("828/2209개 점", said)            # 92 days x 9 of 92 x 24 hours and the last end

    def test_a_piece_with_no_points_is_said(self):
        lab = Pieces(at(NOW))
        lab.hole = (at("2026-08-01T00:00"), at("2026-09-20T00:00"))
        self.assertIn("값이 없어 빠진 구간(no points): 2026-08-07 12:00 ~ 2026-09-14 00:00", H.ask(self.Q, NOW, lab=lab)[1])
        self.assertNotIn("빠진 구간", H.ask(self.Q, NOW)[1])
        # The first and the last piece as well: the values are not those of the whole quarter.
        for hole, said in ((("2026-06-30T00:00", "2026-08-10T00:00"), "2026-07-01 00:00 ~ 2026-08-07 12:00"), (("2026-09-10T00:00", "2026-10-02T00:00"), "2026-09-14 00:00 ~ 2026-10-01 00:00")):
            lab = Pieces(at(NOW))
            lab.hole = tuple(map(at, hole))
            self.assertIn(f"빠진 구간(no points): {said}", H.ask(self.Q, NOW, lab=lab)[1])

    def test_a_last_hour_with_no_bucket_yet_is_no_hole(self):
        """1801 hours up to now: the last piece is the hour that is still running."""
        lab = Pieces(at(NOW))
        lab.hole = (at("2026-12-24T09:00"), at("2026-12-25T00:00"))
        said = H.ask("10월 10일 8시부터 지금까지 업무 시간 esx08 CPU 사용률 추이", NOW, lab=lab)[1]
        self.assertTrue(said.startswith("시간대 조건(time filter)"), said[:200])
        self.assertGreaterEqual(len(lab.windows), 3)
        self.assertNotIn("빠진 구간", said)

    def test_all_the_pieces_share_one_limit(self):
        lab = Pieces(at(NOW))
        lab.slow = 0.2
        with mock.patch.object(ToolService, "_PIECES_SECONDS", 0.3):
            said = H.ask(self.Q, NOW, lab=lab)[1]
        self.assertIn("조회 실패", said)
        self.assertIn("까지만 읽음", said)
        self.assertNotIn("평균(avg)", said)


class TestADottedDate(unittest.TestCase):
    def test_it_is_that_day(self):
        for said in ("2026.12.21 9시~18시", "2026. 12. 21. 9시부터 18시까지"):
            for rest in ("알림", "esx08 CPU 사용률 추이"):
                lab = H.ask(f"{said} {rest}", NOW)[2]
                self.assertIn((at("2026-12-21T09:00"), at("2026-12-21T18:00")), lab.alert_ranges + lab.windows, (said, rest))
        self.assertEqual(timeofday.as_read("10.0.0.21 버전 2026.12.21.4 알림"), "10.0.0.21 버전 2026.12.21.4 알림")

    def test_hours_left_out_are_of_no_day(self):
        self.assertIsNone(timeofday.nearest_hours("9시부터 18시까지 빼고 esx08 CPU", at(NOW)))


class TestLastNight(unittest.TestCase):
    CASES = (("어젯밤 22시부터 6시까지", "23T22:00", "24T06:00"), ("어젯밤 10시부터 11시까지", "23T22:00", "23T23:00"), ("어젯밤 10시부터 6시까지", "23T22:00", "24T06:00"),
             ("어젯밤 10시부터 12시까지", "23T22:00", "24T00:00"), ("어젯밤 11시~2시", "23T23:00", "24T02:00"), ("지난밤 1시부터 3시까지", "24T01:00", "24T03:00"),
             ("간밤 12시부터 2시까지", "24T00:00", "24T02:00"), ("어젯밤 22:30~23:15", "23T22:30", "23T23:15"), ("어젯밤 밤 10시부터 새벽 2시까지", "23T22:00", "24T02:00"))

    def test_the_night_is_the_one_past(self):
        for said, begin, end in self.CASES:
            for rest in ("알림", "esx08 CPU 사용률 추이", "esx08 CPU 사용률"):
                lab = H.ask(f"{said} {rest}", NOW)[2]
                self.assertIn((at(f"2026-12-{begin}"), at(f"2026-12-{end}")), lab.alert_ranges + lab.windows, (said, rest))

    def test_the_direct_tool_reads_it_too(self):
        lab = H.ask("어젯밤 22시부터 6시까지 CPU 사용률", NOW, "ops_get_metric", name="esx08")[2]
        self.assertEqual(lab.windows, [(at("2026-12-23T22:00"), at("2026-12-24T06:00"))])

    def test_still_running_is_up_to_now(self):
        _out, said, lab = H.ask("어젯밤 22시부터 6시까지 esx08 CPU 사용률 추이", "2026-12-24T00:15")
        self.assertEqual(lab.windows, [(at("2026-12-23T22:00"), at("2026-12-24T00:15"))])
        self.assertIn("지금까지만 읽었습니다", said)

    def test_what_is_no_hour_of_the_night_stays_as_it_was(self):
        for q in ("어젯밤 14시부터 16시까지 알림", "어젯밤 알림", "어젯밤 22시부터 6시까지 빼고 알림", "어제 22시부터 23시까지 알림", "어젯밤 9시부터 10시까지와 11시부터 12시까지 알림"):
            self.assertEqual(timeofday.last_night(q), q)


class TestWhatTheReviewsMutantsPassed(unittest.TestCase):
    """Conditions no test failed without (code review of 9587c046)."""

    def test_business_hours_and_a_range_are_not_one_filter(self):
        self.assertTrue(H.ask("업무 시간 10시부터 12시까지 esx08 CPU 사용률 추이", NOW)[1].startswith("시간대 조건(time filter): 평일(weekdays) 업무 시간 10~12시"))

    def test_the_profile_is_of_those_hours(self):
        said = H.ask("지난 7일 업무 시간 CPU 사용률 시간대별 평균", NOW, "ops_get_metric", name="esx08")[1]
        self.assertIn("업무 시간 09~18시", said)
        self.assertNotIn("은 대상 하나의 지표 질문에서 적용합니다", said)

    def test_the_ends_of_a_night(self):
        for said, read in (("어젯밤 22시부터 오전 11시까지", "어제 22시부터 오늘 11시까지"), ("어젯밤 22시부터 오후 1시까지", ""), ("어젯밤 오전 8시부터 9시까지", "오늘 8시부터 오늘 9시까지"), ("어젯밤 오전 9시부터 10시까지", "")):
            with mock.patch("time.time", return_value=at(NOW) / 1000):           # before nine the same clock is yesterday's: it failed every night
                self.assertEqual(timeofday.last_night(f"{said} 알림"), f"{read or said} 알림", said)

    def test_a_week_ago_is_rewritten_only_before_hours(self):
        self.assertIn("7일 전", timeofday._spelled("1주일 전 9시부터 18시까지 알림"))
        self.assertEqual(timeofday._spelled("1주일 전 알림"), "1주일 전 알림")

    def test_how_often_is_no_period(self):
        self.assertEqual(" ".join(timeofday.periods_only("이틀에 한 번 esx08 CPU 추이").split()), "esx08 CPU 추이")


class TestBusinessHoursOfADay(unittest.TestCase):
    def test_one_day_is_read_and_the_hours_are_said(self):
        for said, day in (("어제 업무 시간", 23), ("어제 근무시간", 23), ("월요일 업무 시간", 21), ("3일 전 업무 시간", 21), ("12월 22일 업무 시간", 22), ("지난주 월요일 업무 시간", 14), ("토요일 업무 시간", 19)):
            for rest in ("알림", "CPU 사용률 높은 VM", "전체 VM CPU 추이"):
                _out, answer, lab = H.ask(f"{said} {rest}", NOW)
                self.assertIn((at(f"2026-12-{day}T09:00"), at(f"2026-12-{day}T18:00")), lab.alert_ranges + lab.windows, (said, rest))
                self.assertIn("업무 시간은 09~18시로 읽었습니다", answer, (said, rest))
                self.assertEqual("그날은 토요일입니다" in answer, day == 19, (said, rest))

    def test_the_hours_are_the_ones_the_metric_is_filtered_by(self):
        self.assertEqual(timeofday.time_mask("업무 시간 esx08 CPU")[1], frozenset(range(*timeofday.BUSINESS_HOURS)))

    def test_today_is_up_to_now_or_not_yet(self):
        self.assertIn((at("2026-12-24T09:00"), at("2026-12-24T10:30")), H.ask("오늘 업무 시간 알림", "2026-12-24T10:30")[2].alert_ranges)
        _out, said, lab = H.ask("오늘 업무 시간 알림", "2026-12-24T08:59")
        self.assertIn("아직 오지 않은", said)
        self.assertEqual(lab.alert_ranges, [])

    def test_no_day_many_days_and_the_night_are_refused_as_before(self):
        for q in ("업무 시간 알림", "지난주 업무 시간 알림", "어제랑 오늘 업무 시간 알림", "월요일부터 수요일까지 업무 시간 알림", "내일 업무 시간 알림", "어제 업무 시간 외 알림", "어제 야간 알림", "야간 알림"):
            _out, said, lab = H.ask(q, NOW)
            self.assertIn("시간대 조건(", said, q)
            self.assertEqual(lab.alert_ranges, [], q)


if __name__ == "__main__":
    unittest.main()
