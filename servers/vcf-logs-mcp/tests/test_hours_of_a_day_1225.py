"""Hours with no day said, and hours of each day, at four clocks (2026-12-25).

"매일 9시부터 18시까지 에러 로그" and "11월 9시~18시" were read as those hours of the nearest day with no word of it; "… 빼고" as the very hours left
out; "9~18시" as the default 24 hours; and "9시부터 18시까지" asked at 09:01 said it had read up to 18:00.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_hours_of_a_day_1225
"""
import asyncio
import datetime as dt
import unittest
from unittest import mock

import test_logs as T
from logs_mcp import service as logs_service
from logs_mcp import timewin

CLOCKS = ("00:15", "08:59", "09:01", "23:50")


def at(text):
    return int(dt.datetime.fromisoformat(text).replace(tzinfo=timewin.KST).timestamp() * 1000)


def ask(question, now, read=True):
    svc = T.service()
    lines = mock.patch.object(svc, "_lines", side_effect=AssertionError("lines of another period were read")) if not read else mock.MagicMock()
    with mock.patch.object(timewin, "now_ms", lambda: now), mock.patch.object(logs_service, "now_ms", lambda: now), lines:
        return asyncio.run(svc.query(question))["reply"]


class TestHoursOfADay(unittest.TestCase):
    def test_the_nearest_ones_and_their_day(self):
        want = {"9시부터 18시까지": ("12-23 09:00 ~ 12-23 18:00", "12-23 09:00 ~ 12-23 18:00", "12-24 09:00 ~ 12-24 09:01", "12-24 09:00 ~ 12-24 18:00"),
                "22시부터 6시까지": ("12-23 22:00 ~ 12-24 00:15", "12-23 22:00 ~ 12-24 06:00", "12-23 22:00 ~ 12-24 06:00", "12-24 22:00 ~ 12-24 23:50")}
        want["9~18시"] = want["09:00~18:00"] = want["9시부터 18시까지"]
        for said, windows in want.items():
            for clock, window in zip(CLOCKS, windows):
                head = ask(f"{said} 에러 로그", at(f"2026-12-24T{clock}")).split("\n")[0]
                self.assertIn(f"{window} KST (", head, (said, clock))
                self.assertEqual("지금까지만 읽음" in head, window.endswith(clock), (said, clock))

    def test_hours_of_each_day_are_not_one_days(self):
        for clock in CLOCKS:
            for said in ("매일 9시부터 18시까지", "지난 7일 9시부터 18시까지", "지난달 9시부터 18시까지", "11월 9시부터 18시까지", "올해 9~18시", "지난 분기 9시~18시", "평일 9시부터 18시까지", "매일 새벽 2시~4시"):
                out = ask(f"{said} 에러 로그", at(f"2026-12-24T{clock}"), read=False)
                self.assertIn(f"로그(Logs) '{said}': 날마다의 시각으로 거르는 조회는 지원하지 않음", out, (said, clock))

    def test_hours_that_are_not_read_are_said(self):
        for said, why in (("9시부터 18시까지 빼고", "기간을 읽지 못해"), ("9시부터 12시까지와 14시부터 18시까지", "기간을 읽지 못해"), ("내일 9시부터 18시까지", "아직 오지 않았음")):
            out = ask(f"{said} 에러 로그", at("2026-12-24T13:00"), read=False)
            self.assertIn(f"로그(Logs) '{said}': {why}", out)

    def test_a_day_that_is_said_is_read(self):
        now = at("2026-12-24T09:01")
        for said, a, b in (("어제 9~18시", "2026-12-23T09:00", "2026-12-23T18:00"), ("어제 9시부터 18시까지", "2026-12-23T09:00", "2026-12-23T18:00"), ("11월 20일 9시부터 18시까지", "2026-11-20T09:00", "2026-11-20T18:00"),
                           ("3일 전 9시부터 18시까지", "2026-12-21T09:00", "2026-12-21T18:00")):
            self.assertEqual(timewin.unread_stretch(f"{said} 에러 로그", now), ("", False), said)
            self.assertEqual(timewin.parse_window(f"{said} 에러 로그", now)[:2], (at(a), at(b)), said)
        self.assertEqual(timewin.unread_stretch("포트 1/1 에러 로그 10.0.0.1:22", now), ("", False))



class TestBusinessHours(unittest.TestCase):
    """"업무 시간" was dropped: the last 24 hours were read, the night with them, and nothing said so."""
    NOW = at("2026-12-24T09:01")          # a Thursday

    def test_one_day_is_read_and_the_hours_are_said(self):
        for said, day in (("어제 업무 시간", "12-23"), ("어제 근무시간", "12-23"), ("지난주 월요일 업무 시간", "12-14"), ("11월 20일 업무 시간", "11-20"), ("yesterday business hours", "12-23")):
            head = ask(f"{said} 에러 로그", self.NOW).split("\n")[0]
            self.assertIn(f"{day} 09:00 ~ {day} 18:00 KST (", head, said)
            self.assertIn("업무 시간은 09~18시로 읽음", head, said)
        self.assertIn("12-24 09:00 ~ 12-24 09:01 KST (", ask("오늘 업무 시간 에러 로그", self.NOW))

    def test_every_day_and_the_hours_left_out_are_asked_back(self):
        for said in ("업무 시간", "지난 7일 업무 시간", "지난주 업무 시간", "월요일부터 수요일까지 업무 시간", "어제랑 오늘 업무 시간", "esx08-10 업무 시간", "업무 시간 외", "어제 업무 시간 외", "어제 업무 시간 이후"):
            answer = ask(f"{said} 에러 로그", self.NOW, read=False)
            self.assertIn("날마다의 시각으로 거르는 조회는 지원하지 않음", answer, said)
            self.assertIn("'업무 시간", answer, said)

    def test_a_range_said_beside_it_stands(self):
        self.assertIn("12-23 09:00 ~ 12-23 12:00 KST (", ask("어제 업무 시간 9시부터 12시까지 에러 로그", self.NOW))


class TestTheDaySaidWithTheHours(unittest.TestCase):
    NOW = at("2026-12-24T14:20")

    def test_the_day_that_is_kept(self):
        """"어제 말고 오늘 9시부터 12시까지" was yesterday's hours: the opposite of what was said."""
        for said, window in (("어제 말고 오늘 9시부터 12시까지", "12-24 09:00 ~ 12-24 12:00"), ("어제가 아니라 오늘 9~12시", "12-24 09:00 ~ 12-24 12:00"), ("오늘 말고 어제 9시부터 12시까지", "12-23 09:00 ~ 12-23 12:00")):
            self.assertIn(f"{window} KST (", ask(f"{said} 로그", self.NOW), said)

    def test_so_long_ago_is_one_day_and_a_length_is_not(self):
        for said, day in (("이틀 전", "12-22"), ("이틀전", "12-22"), ("사흘 전", "12-21"), ("삼일 전", "12-21"), ("일주일 전", "12-17"), ("1주일 전", "12-17"), ("2주 전", "12-10")):
            self.assertIn(f"{day} 09:00 ~ {day} 18:00 KST (", ask(f"{said} 9시부터 18시까지 에러 로그", self.NOW), said)
        for said in ("이틀간", "이틀 동안", "사흘간", "삼일간", "3일간"):
            self.assertIn("날마다의 시각으로 거르는 조회는 지원하지 않음", ask(f"{said} 9시부터 18시까지 에러 로그", self.NOW, read=False), said)

    def test_a_month_that_dates_something_else_and_a_number_that_is_no_clock(self):
        self.assertIn("12-24 09:00 ~ 12-24 10:00 KST (", ask("8월 패치 이후 9시부터 10시까지 로그", self.NOW))
        self.assertIn("지원하지 않음", ask("8월 9시부터 10시까지 로그", self.NOW, read=False))
        self.assertIn("기본 24시간", ask("VLAN 9~18 시작 로그", self.NOW))


class TestACauseWithHoursSaidByName(unittest.TestCase):
    def test_it_is_the_analysis_as_before(self):
        """Asked back, "업무 시간 esx08 장애 원인" lost the analysis it had (code review of d67e0990)."""
        now = "2026-12-24T14:20"
        with mock.patch.object(timewin, "now_ms", lambda: at(now)), mock.patch.object(logs_service, "now_ms", lambda: at(now)):
            def cause(question):
                return asyncio.run(T.service().incident(question, name="esx08"))["reply"]
            for said in ("업무 시간", "업무 외 시간", "야간", "심야"):
                note, _, analysis = cause(f"{said} esx08 장애 원인").partition("(not applied). ")           # said not to be filtered by, since 12-25
                self.assertEqual((note, analysis), (f"말한 때 중 '{said}' 은(는) 거르지 않음", cause("esx08 장애 원인")), said)
            for said in ("어제 업무 시간", "어제 업무 시간 외", "어제 업무 시간 이후"):
                note, _, analysis = cause(f"{said} esx08 장애 원인").partition("(not applied). ")
                self.assertEqual((note, analysis), (f"말한 때 중 '{said[3:]}' 은(는) 거르지 않음", cause("어제 esx08 장애 원인")), said)
            self.assertIn("아직 오지 않았음", cause("내일 9시~18시 esx08 장애 원인"))


class TestTheDateSaid(unittest.TestCase):
    def test_a_port_is_no_date(self):
        self.assertIn("지원하지 않음", ask("1/1 포트 업무 시간 로그", at("2026-12-24T14:20"), read=False))
        self.assertIn("12-21 09:00 ~ 12-21 18:00 KST (", ask("12/21 업무 시간 로그", at("2026-12-24T14:20")))

    def test_a_dotted_date_is_that_day(self):
        now = at("2026-12-24T14:20")
        for said in ("2026.12.21 9시~18시", "2026.12.21. 9시부터 18시까지", "2026. 12. 21. 9~18시", "2026-12-21 9시~18시"):
            self.assertIn("12-21 09:00 ~ 12-21 18:00 KST (", ask(f"{said} 에러 로그", now), said)
        for said in ("10.0.0.21 9시~10시 로그", "버전 2026.12.21.4 9시~10시 로그"):
            self.assertIn("12-24 09:00 ~ 12-24 10:00 KST (", ask(said, now), said)

    def test_a_day_to_come_beside_something_else(self):
        now = at("2026-12-24T14:20")
        self.assertIn("12-24 09:00 ~ 12-24 10:00 KST (", ask("내일 점검인데 9시~10시 에러 로그", now))
        for said in ("내일 9시~10시", "모레 9시부터 18시까지", "다음 주 9시부터 18시까지"):
            self.assertIn("아직 오지 않았음", ask(f"{said} 에러 로그", now, read=False), said)
        for said in ("주말 9시부터 18시까지", "평일 9시부터 18시까지"):
            self.assertIn("지원하지 않음", ask(f"{said} 에러 로그", now, read=False), said)
        for said, day in (("월요일", "12-21"), ("그제", "12-22"), ("12월 22일", "12-22")):
            self.assertIn(f"{day} 09:00 ~ {day} 18:00 KST (", ask(f"{said} 9시부터 18시까지 에러 로그", now), said)


if __name__ == "__main__":
    unittest.main()
