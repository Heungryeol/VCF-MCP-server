"""날을 말하지 않은 시간대("9시부터 18시까지")와 날마다의 시간대가 묻는 시각에 따라 달라지지 않는다(QA 2026-12-25).

"9시부터 18시까지 esx08 CPU 추이" 는 자정부터 9시까지는 1년 전체, 9시 1분에는 오늘 1분이었다. 가장 가까운 지난 그 시간대로 읽고 읽은 날짜를 첫
줄에 말한다. 그렇게 할 수 없는 길은 거절한다. 시각 넷 × 요일 일곱으로 고정한다.
Hours with no day said, and hours of each day, must not depend on when they are asked. The nearest past stretch is read and its date is on
the first line; a route that cannot do so refuses. Pinned at four clocks on seven days."""
import asyncio
import datetime as dt
import json
import unittest
from unittest import mock

import test_week_calendar_1222 as W
from fastmcp import Client
from product_mcp import timeofday
from product_mcp.server import build_server

KST = W.KST
CLOCKS = ("00:15", "08:59", "09:01", "23:50")
NOWS = [f"2026-12-{day}T{clock}" for day in range(21, 28) for clock in CLOCKS]


class Lab(W.WeekLab):
    """값은 그 시각이다: 평균이 어느 시각을 읽었는지 말한다. / A value is its hour, so an average names the hours read."""

    def value(self, ts, rid):
        return float(dt.datetime.fromtimestamp(ts / 1000, KST).hour)


def kst(ms):
    return dt.datetime.fromtimestamp(ms / 1000, KST)


class Failing(Lab):
    """The `nth` read of the series fails (from it on, for a server error: the client tries again), or comes back empty."""

    def __init__(self, now, nth, how):
        super().__init__(now)
        self.nth, self.how, self.reads = nth, how, 0

    async def send(self, prepared):
        if "/stats" in str(prepared.url):
            self.reads += 1
            if self.how == "http" and self.reads >= self.nth:
                return 500, {"message": "boom"}, {}
            if self.how == "timeout" and self.reads >= self.nth:
                raise TimeoutError("t")
            if self.how == "empty":
                return 200, {"values": []}, {}
        return await super().send(prepared)


def ask(q, now, tool="", lab=None, **more):
    at = W.at(now)
    lab = lab or Lab(at)
    svc = W.lab_service(lab)
    async def direct():
        async with Client(build_server(svc.config, svc.index, svc.client)) as client:
            got = await client.call_tool(tool, dict(more, request=q), raise_on_error=False)
        text = "".join(getattr(part, "text", "") for part in got.content)
        try:
            return json.loads(text)
        except ValueError:
            return {"reply": text}
    with mock.patch("time.time", return_value=at / 1000.0):
        out = asyncio.run(direct() if tool else svc.query(request=q, **more))
    return out, str(out.get("reply") or out.get("suggested_reply") or json.dumps(out, ensure_ascii=False, default=str)), lab


def nearest(now, begin, end):
    """The stretch the answer has to be of, worked out here without the code under test."""
    at = dt.datetime.fromisoformat(now).replace(tzinfo=KST)
    start = at.replace(hour=begin, minute=0)
    start = start if start < at else start - dt.timedelta(days=1)
    stop = start.replace(hour=end) + dt.timedelta(days=int(end <= begin))
    return start, min(stop, at), stop > at


class TestNoDaySaid(unittest.TestCase):
    def test_the_nearest_past_stretch_at_any_clock(self):
        for now in NOWS:
            for words, begin, end in (("9시부터 18시까지", 9, 18), ("22시부터 6시까지", 22, 6), ("오후 2시부터 4시까지", 14, 16), ("9~18시", 9, 18), ("09:00~18:00", 9, 18)):
                start, stop, running = nearest(now, begin, end)
                got = timeofday.nearest_hours(f"{words} esx08 CPU 추이", W.at(now))
                self.assertEqual((kst(got.span[0]), kst(got.span[1]), got.running), (start, stop, running), (now, words))

    def test_every_route_reads_it_and_says_the_day(self):
        for now in NOWS:
            for words, begin, end in (("9시부터 18시까지", 9, 18), ("22시부터 6시까지", 22, 6)):
                start, _stop, running = nearest(now, begin, end)
                for q, tool, more in ((f"{words} esx08 CPU 추이", "", {}), (f"{words} 알림", "", {}), (f"{words} 전체 VM CPU 추이", "", {}),
                                      (f"{words} CPU 사용률", "ops_get_metric", {"name": "esx08"})):
                    out, said, lab = ask(q, now, tool, **more)
                    read = [a for a, _ in lab.windows + lab.alert_ranges if a]      # from 0: the alerts still active beside the period's
                    self.assertTrue(read, (now, q))
                    self.assertEqual({kst(a) for a in read}, {start}, (now, q))
                    first = said if said.startswith("{") else said.split("\n")[0]
                    self.assertIn(f"{start:%m-%d %H:%M}", first, (now, q))
                    self.assertIn("지금까지" if running else "가장 가까운 지난", first, (now, q))

    def test_a_list_that_uses_no_period_says_so(self):
        for now in NOWS[:4]:
            self.assertIn("요청한 기간('9시부터 18시까지')은 이 답에 쓰지 않았습니다", ask("9시부터 18시까지 호스트 목록", now)[1])
            self.assertIn("요청한 기간('지난주')은 이 답에 쓰지 않았습니다", ask("지난주 호스트 목록", now)[1])
            self.assertNotIn("쓰지 않았습니다", ask("호스트 목록", now)[1])

    def test_a_day_that_is_said_is_that_day(self):
        for now in NOWS:
            for q in ("어제 9시부터 18시까지 esx08 CPU 사용률 추이", "월요일 9시부터 18시까지 esx08 CPU 사용률 추이", "11월 20일 9시부터 18시까지 esx08 CPU 사용률 추이", "3일 전 9시부터 18시까지 esx08 CPU 사용률 추이"):
                self.assertIsNone(timeofday.nearest_hours(q, W.at(now)), q)
                self.assertNotIn("날을 말하지 않아", ask(q, now)[1], q)

    def test_the_hours_that_are_not_read_are_not_dropped(self):
        for now in NOWS[:4]:
            for q in ("9시부터 18시까지 빼고 esx08 CPU 사용률 추이", "내일 9시부터 18시까지 esx08 CPU 사용률 추이", "9시부터 12시까지와 14시부터 18시까지 esx08 CPU 비교", "esx08 9시부터 18시까지 CPU 사용률 어제와 비교"):
                _out, said, lab = ask(q, now)
                self.assertIn("부분을 어제 9시부터 18시까지", said, (now, q))
                self.assertEqual(lab.windows, [], (now, q))


class TestHoursOfEachDay(unittest.TestCase):
    def test_one_metric_is_filtered_at_any_clock(self):
        for now in NOWS:
            for days in ("지난 7일", "매일", "평일", "지난달", "이번 달", "11월"):
                _out, said, lab = ask(f"{days} 9시부터 18시까지 esx08 CPU 사용률 추이", now)
                self.assertTrue(said.startswith("시간대 조건(time filter)"), (now, days, said[:120]))
                numbers = next(line for line in said.split("\n") if line.startswith("| ") and line[2].isdigit())
                low, high = (float(x) for x in numbers.strip("| ").split(" | ")[1:3])
                self.assertEqual((low, high), (9.0, 17.0), (now, days))

    def test_two_metrics_and_the_largest(self):
        for now in NOWS[:4]:
            self.assertIn("메모리 은(는) 이 답에 없음", ask("지난 7일 9시부터 18시까지 esx08 CPU 사용률이랑 메모리 사용률 추이", now)[1])
            self.assertTrue(ask("지난 7일 9시부터 18시까지 esx08 CPU 사용률 최대값", now)[1].startswith("시간대 조건(time filter)"), now)

    def test_a_route_that_filters_by_no_hour_refuses_at_any_clock(self):
        for now in NOWS:
            for q in ("매일 9시부터 18시까지 알림", "지난 7일 9~18시 esx08 네트워크 드롭", "지난달 9시부터 18시까지 전체 VM CPU 사용률 추이", "지난 7일 업무 시간 알림", "지난 7일 9시부터 18시까지 esx08 느려졌어?"):
                _out, said, lab = ask(q, now)
                self.assertIn("대상 하나의 지표 질문에서 적용합니다", said, (now, q))
                # The route itself says whether it filtered, so it may have read; what it read is not shown.
                self.assertNotIn("| ", said, (now, q))
                self.assertEqual(lab.alert_ranges, [], (now, q))

    def test_a_part_of_one_day_is_still_a_period(self):
        for q in ("어제 새벽 알림", "주말 동안 경보"):
            self.assertTrue(ask(q, "2026-12-24T09:01")[2].alert_ranges, q)

    def test_a_long_period_is_read_to_its_end(self):
        # A list keeps its first 1,000 elements: three months of hours were its first 41 days.
        _out, said, lab = ask("지난 분기 9시부터 18시까지 esx08 CPU 사용률 추이", "2026-12-24T09:01")
        self.assertIn("828/2208개 점", said)
        self.assertEqual((min(a for a, _ in lab.windows), max(b for _, b in lab.windows)), (W.at("2026-07-01T00:00"), W.at("2026-10-01T00:00")))

    def test_how_the_question_ends_does_not_decide(self):
        """The route says that it filtered; a list of the words allowed beside the metric refused these (QA of cbcf48cb, P2-1)."""
        for hours in ("지난 7일 9시부터 18시까지", "과거 7일 오후 2시부터 4시까지", "지난주 9~18시", "이번 주 9~18시"):
            for rest in ("esx08 CPU 사용률 확인해줘", "esx08 CPU 사용률 어때?", "esx08 CPU 사용률 좀 보여줘", "esx08 CPU 사용률 조회해줘", "esx08 CPU 사용률 몇 %야?",
                         "esx08 CPU 사용률 높았어?", "esx08 CPU 사용률 분석해줘", "esx08 서버 CPU 사용률"):
                _out, said, lab = ask(f"{hours} {rest}", "2026-12-24T09:01")
                self.assertTrue(said.startswith("시간대 조건(time filter)"), (hours, rest, said[:120]))
                self.assertEqual(len(lab.windows), 1, (hours, rest))

    def test_a_week_is_its_days(self):
        for now in NOWS:
            for week, days in (("지난주", 7), ("이번 주", None)):
                _out, said, lab = ask(f"{week} 9~18시 esx08 CPU 사용률", now)
                if days is None and kst(W.at(now)).weekday() == 0 and kst(W.at(now)).hour < 9:
                    continue                        # Monday before nine: this week has no such hour yet
                self.assertTrue(said.startswith("시간대 조건(time filter)"), (now, week, said[:120]))
                if days:
                    self.assertIn("63/168개 점", said, (now, week))

    def test_the_word_for_hours_beside_a_day_is_of_that_day(self):
        """"어제 9시부터 18시까지 시간대별 알림" was taken for the hours of each day and refused (P2-2)."""
        for q, begin, end in (("어제 9시부터 18시까지 시간대별 알림", "2026-12-23T09:00", "2026-12-23T18:00"), ("어제 14:00~15:00 시간대 알림", "2026-12-23T14:00", "2026-12-23T15:00"),
                              ("오늘 0시부터 8시까지 시간대별 알림", "2026-12-24T00:00", "2026-12-24T08:00"), ("11월 20일 9시부터 18시까지 시간대 알림", "2026-11-20T09:00", "2026-11-20T18:00")):
            self.assertIn((W.at(begin), W.at(end)), ask(q, "2026-12-24T09:01")[2].alert_ranges, q)
        # "밤" of "어젯밤" is no part of the clock: taken out, the day went with it and seven nights were read.
        self.assertIsNone(timeofday.time_mask("어젯밤 22시부터 6시까지 시간대 esx08 CPU 추이"))

    def test_minutes_of_many_days_are_refused(self):
        """The filter knows whole hours: with minutes the hours were dropped and every hour was read (P2-3)."""
        for hours in ("지난 7일 09:30~18:00", "지난달 9시 30분부터 18시까지", "지난 7일 09:00~18:30", "매일 09:30~18:00", "지난주 9시 반부터 18시까지"):
            for rest in ("esx08 CPU 사용률 추이", "알림", "esx08 네트워크 드롭", "CPU 사용률 높은 VM 5개"):
                _out, said, lab = ask(f"{hours} {rest}", "2026-12-24T09:01")
                self.assertIn("정시로만 거릅니다", said, (hours, rest))
                self.assertEqual(lab.windows + lab.alert_ranges, [], (hours, rest))
        # Of one day they are a period like any other.
        self.assertEqual(ask("어제 09:30~18:00 esx08 CPU 사용률 추이", "2026-12-24T09:01")[2].windows, [(W.at("2026-12-23T09:30"), W.at("2026-12-23T18:00"))])

    def test_a_list_stays_a_list(self):
        said = ask("지난 7일 9~18시 호스트 목록", "2026-12-24T09:01")[1]
        self.assertIn("esx08", said)
        self.assertIn("은 이 답에 쓰지 않았습니다", said.split("\n")[0])

    def test_hours_left_out_or_of_a_day_not_known_are_asked_back(self):
        for q in ("크리스마스 9시부터 18시까지 알림", "크리스마스 9시부터 18시까지 esx08 CPU 사용률 추이", "지난 7일 9시부터 18시까지 빼고 esx08 CPU 사용률"):
            _out, said, lab = ask(q, "2026-12-24T09:01")
            self.assertIn("부분을 어제 9시부터 18시까지", said, q)
            self.assertNotIn("평균(avg)", said, q)
            self.assertEqual(lab.alert_ranges, [], q)

    def test_equal_clocks_are_a_day_round(self):
        for q, begin, end in (("0시부터 0시까지 알림", "2026-12-24T00:00", "2026-12-24T08:59"), ("9시부터 9시까지 알림", "2026-12-23T09:00", "2026-12-24T08:59")):
            self.assertIn((W.at(begin), W.at(end)), ask(q, "2026-12-24T08:59")[2].alert_ranges, q)

    def test_the_hour_on_the_dot(self):
        """At 09:00 sharp today's stretch has not begun: the last whole one is read, not an empty one."""
        got = timeofday.nearest_hours("9시부터 18시까지 esx08 CPU 추이", W.at("2026-12-24T09:00"))
        self.assertEqual((kst(got.span[0]), kst(got.span[1]), got.running), (kst(W.at("2026-12-23T09:00")), kst(W.at("2026-12-23T18:00")), False))


class TestTheYearBesideAMonth(unittest.TestCase):
    def test_the_year_that_is_said(self):
        """"작년 12월" and "2025년 11월" were read as this year's."""
        for said, begin, end in (("작년 12월", "2025-12-01", "2026-01-01"), ("2025년 11월", "2025-11-01", "2025-12-01"), ("재작년 11월", "2024-11-01", "2024-12-01"),
                                 ("올해 11월", "2026-11-01", "2026-12-01"), ("11월", "2026-11-01", "2026-12-01")):
            for hours in ("", " 9시부터 18시까지"):
                lab = ask(f"{said}{hours} esx08 CPU 사용률 추이", "2026-12-24T09:01")[2]
                self.assertEqual(lab.windows, [(W.at(begin + "T00:00"), W.at(end + "T00:00"))], (said, hours))


class TestAReadThatFails(unittest.TestCase):
    NOW = "2026-12-24T09:01"

    def test_a_failed_read_is_not_an_empty_one(self):
        """One piece of ten failing was "측정값 0개(no data)": nobody measured that."""
        for q, pieces in (("올해 9시부터 18시까지 esx08 CPU 사용률 추이", (1, 2, 5, 10)), ("지난 7일 esx08 CPU 사용률 추이", (1,)), ("지난 7일 9시부터 18시까지 esx08 CPU 사용률", (1,))):
            for how in ("http", "timeout"):
                for nth in pieces:
                    out, said, _lab = ask(q, self.NOW, lab=Failing(W.at(self.NOW), nth, how))
                    self.assertIn("조회 실패", said, (q, how, nth))
                    self.assertNotIn("0개", said, (q, how, nth))
                    self.assertNotIn("평균(avg)", said, (q, how, nth))
        self.assertIn("측정값", ask("지난 7일 esx08 CPU 사용률 추이", self.NOW, lab=Failing(W.at(self.NOW), 1, "empty"))[1])

    def test_the_pieces_meet_on_the_hour_with_none_read_twice(self):
        windows = sorted(ask("올해 9시부터 18시까지 esx08 CPU 사용률 추이", self.NOW)[2].windows)
        self.assertGreater(len(windows), 1)
        for (_a, end), (begin, _b) in zip(windows, windows[1:]):
            self.assertIn(begin - end, (0, 1))
            self.assertEqual(begin % 3600000, 0)


if __name__ == "__main__":
    unittest.main()
