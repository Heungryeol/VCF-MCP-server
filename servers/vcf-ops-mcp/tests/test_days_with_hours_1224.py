"""여러 날에 걸친 시각 기간("월요일 9시부터 수요일 18시까지")은 그 시각부터 그 시각까지다 -- 월요일 하루로 읽고 그 말을 하지 않았다(#1190 사후 리뷰).
A stretch of days with its hours is read from the one hour to the other; Monday alone was read, with no word of it.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_days_with_hours_1224
"""
import asyncio
import unittest
from unittest import mock

from test_slowdown import lab_service
from test_week_calendar_1222 import DAY, HOUR, WeekLab, ask, at, read

NOW = "2026-12-24T13:00"                                           # a Thursday
MON, TUE, WED, THU = (at(f"2026-12-{d}T00:00") for d in (21, 22, 23, 24))
FRI = MON - 3 * DAY


class TestDaysWithTheirHours(unittest.TestCase):

    def test_from_the_hour_to_the_hour(self):
        for said, span in (("월요일 9시부터 수요일 18시까지", (MON + 9 * HOUR, WED + 18 * HOUR)), ("월요일 09:30~수요일 18:30", (MON + 19 * HOUR // 2, WED + 37 * HOUR // 2)),
                           ("이번 주 월요일 오전 9시부터 수요일 오후 6시까지", (MON + 9 * HOUR, WED + 18 * HOUR)),
                           ("지난주 월요일 9시부터 수요일 18시까지", (MON - 7 * DAY + 9 * HOUR, WED - 7 * DAY + 18 * HOUR)),
                           ("지난주 금요일 18시부터 월요일 9시까지", (FRI + 18 * HOUR, MON + 9 * HOUR)), ("금요일 18시부터 월요일 9시까지", (FRI + 18 * HOUR, MON + 9 * HOUR)),
                           ("지난주 금요일 18시부터 어제 9시까지", (FRI + 18 * HOUR, WED + 9 * HOUR)), ("지난주부터 이번 주 수요일 18시까지", (MON - 7 * DAY, WED + 18 * HOUR)),
                           ("어제 22시부터 오늘 6시까지", (WED + 22 * HOUR, THU + 6 * HOUR)), ("12/20 9시~12/22 18시", (MON - DAY + 9 * HOUR, TUE + 18 * HOUR)),
                           ("12월 20일 9시부터 22일 18시까지", (MON - DAY + 9 * HOUR, TUE + 18 * HOUR)), ("12-20 09:00부터 12-22 18:00까지", (MON - DAY + 9 * HOUR, TUE + 18 * HOUR)),
                           ("월요일 9시부터 수요일까지", (MON + 9 * HOUR, THU)), ("월요일부터 수요일 18시까지", (MON, WED + 18 * HOUR)),
                           ("지난주 금요일 18시부터", (FRI + 18 * HOUR, at(NOW))), ("이번 주 수요일 18시까지", (MON, WED + 18 * HOUR)),
                           ("월요일부터 수요일까지", (MON, THU)), ("월요일부터 수요일까지 매일", (MON, THU))):
            with self.subTest(said):
                self.assertEqual(read(f"{said} 알림", NOW), span)
                self.assertEqual(ask(f"{said} 알림", at(NOW))[1].alert_ranges[0], span)

    def test_every_route_queries_those_hours(self):
        span = (MON + 9 * HOUR, WED + 18 * HOUR)
        for q in ("esx08 CPU 사용률 추이", "CPU 사용률 높은 VM 5개", "전체 VM CPU 추이"):
            with self.subTest(q):
                self.assertEqual(set(ask(f"월요일 9시부터 수요일 18시까지 {q}", at(NOW))[1].windows), {span})

    def test_an_end_to_come_is_cut_to_now_and_said(self):
        for said, start in (("이번 주 월요일 9시부터 금요일 18시까지", MON + 9 * HOUR), ("월요일 9시부터 목요일 18시까지", MON + 9 * HOUR),
                            ("월요일 9시부터 오늘 18시까지", MON + 9 * HOUR), ("어제 9시부터 오늘 18시까지", WED + 9 * HOUR), ("12/20 9시~12/25 18시", MON - DAY + 9 * HOUR)):
            with self.subTest(said):
                out, client = ask(f"{said} 알림", at(NOW))
                self.assertEqual(client.alert_ranges[0], (start, at(NOW)))
                self.assertIn(f"'{said}' 의 끝은 아직 오지 않아 지금까지만 읽었습니다", out.splitlines()[0])
        self.assertNotIn("아직 오지 않아", ask("월요일 9시부터 수요일 18시까지 알림", at(NOW))[0])

    def test_what_cannot_be_told_is_asked_back(self):
        for said in ("금요일 저녁부터 월요일 아침까지", "금요일 18시부터 월요일 아침까지", "어제 저녁부터 오늘 아침까지", "월요일 9시부터 금요일 18시까지", "월요일 18시부터 월요일 9시까지",
                     "다음 주 월요일 9시부터 수요일 18시까지", "지지난주 월요일 9시부터 수요일 18시까지", "매주 월요일 9시부터 수요일 18시까지", "지난주부터 수요일 18시까지",
                     "12월 22일 18시부터 12월 20일 9시까지", "2월 30일 9시부터 3월 2일 18시까지", "월요일 25시부터 수요일 18시까지", "월요일 출근 후 9시부터 수요일 18시까지",
                     "월요일 9am부터 수요일 6pm까지"):
            for q in (f"{said} 알림", f"{said} esx08 CPU 사용률 추이"):
                with self.subTest(q):
                    out, client = ask(q, at(NOW))
                    self.assertIn(f"'{said}' 부분을", out)
                    self.assertEqual((client.windows, client.alert_ranges), ([], []))
        for q in ("월요일 9시부터 수요일 18시까지 지난주와 비교 알림", "월요일 9시부터 수요일 18시까지 9시부터 10시 사이 알림"):
            self.assertIn("'월요일 9시부터 수요일 18시까지' 부분을", ask(q, at(NOW))[0])

    def test_hours_of_each_day_are_no_one_stretch(self):
        for said in ("월요일부터 수요일까지 매일 9시~18시", "월요일부터 수요일까지 9시~18시", "12월 20일부터 12월 22일까지 매일 9시부터 18시까지", "매일 9시~18시 월요일부터 수요일까지"):
            with self.subTest(said):
                out, client = ask(f"{said} 알림", at(NOW))
                self.assertIn(f"'{said}' 부분을 하루씩", out)
                self.assertEqual(client.alert_ranges, [])
        # The one route that keeps to those hours answers as it did. / 그 시각만 거르는 경로는 그대로 답한다.
        out, client = ask("월요일부터 수요일까지 매일 9시~18시 esx08 CPU 사용률 추이", at(NOW))
        self.assertIn("매일 09~18시", out)
        self.assertEqual(client.windows, [(MON, THU)])

    def test_the_hours_of_one_day(self):
        for said, a, b in (("월요일 9시부터 18시까지", MON + 9 * HOUR, MON + 18 * HOUR), ("월요일 9~18시", MON + 9 * HOUR, MON + 18 * HOUR), ("월요일 오후 2시부터 4시까지", MON + 14 * HOUR, MON + 16 * HOUR),
                           ("월요일 22시부터 6시까지", MON + 22 * HOUR, MON + 30 * HOUR), ("월요일 9시부터 6시까지", MON + 9 * HOUR, MON + 18 * HOUR),
                           ("지난주 월요일 9시부터 18시까지", MON - 7 * DAY + 9 * HOUR, MON - 7 * DAY + 18 * HOUR), ("금요일 9시부터 18시까지", FRI + 9 * HOUR, FRI + 18 * HOUR),
                           ("어제 9시~18시", WED + 9 * HOUR, WED + 18 * HOUR), ("어제 9:30~18:30", WED + 19 * HOUR // 2, WED + 37 * HOUR // 2),
                           ("어제 밤 11시부터 2시까지", WED + 23 * HOUR, WED + 26 * HOUR), ("어제 낮 2시부터 4시까지", WED + 14 * HOUR, WED + 16 * HOUR), ("월요일 밤 10시부터 12시까지", MON + 22 * HOUR, TUE), ("12/20 9시부터 18시까지", MON - 15 * HOUR, MON - 6 * HOUR),
                           ("12월 20일 9시~18시", MON - 15 * HOUR, MON - 6 * HOUR), ("2026-12-20 09:00~18:00", MON - 15 * HOUR, MON - 6 * HOUR)):
            with self.subTest(said):
                self.assertEqual(ask(f"{said} 알림", at(NOW))[1].alert_ranges[0], (a, b))
        out, client = ask("목요일 9시부터 18시까지 알림", at(NOW))
        self.assertEqual(client.alert_ranges[0], (THU + 9 * HOUR, at(NOW)))
        self.assertIn("끝은 아직 오지 않아", out)

    def test_letters_and_english(self):
        for said, a, b in (("월 9시부터 수 18시까지", MON + 9 * HOUR, WED + 18 * HOUR), ("Monday 9am to Wednesday 6pm", MON + 9 * HOUR, WED + 18 * HOUR),
                           ("last Friday 6pm to Monday 9am", FRI + 18 * HOUR, MON + 9 * HOUR), ("yesterday 9am to 6pm", WED + 9 * HOUR, WED + 18 * HOUR),
                           ("Monday 9:00 - 18:00", MON + 9 * HOUR, MON + 18 * HOUR), ("last week Monday 9am to Friday 12pm", MON - 7 * DAY + 9 * HOUR, FRI + 12 * HOUR)):
            with self.subTest(said):
                self.assertEqual(read(f"{said} alerts", NOW), (a, b))
        self.assertEqual(read("VM 수 9시부터 18시까지 추이", NOW), (THU + 9 * HOUR, at(NOW)))           # a count, no Wednesday

    def test_hours_of_a_day_not_told_are_asked_back(self):
        for said in ("월요일과 수요일 9시부터 18시까지", "월요일, 수요일 9시부터 18시까지", "20일 9시부터 22일 18시까지", "20일 9시부터 18시까지", "월~수 9시~18시", "월-금 9시~18시", "월요일~수요일 9시~18시",
                     "월요일 저녁부터 밤까지", "매주 월요일 9시부터 18시까지", "이번 주 9시부터 18시까지", "어제와 오늘 9시부터 18시까지",
                     "monday and wednesday 9am to 6pm", "next monday 9am to 6pm"):
            with self.subTest(said):
                out, client = ask(f"{said} 알림", at(NOW))
                self.assertIn(f"'{said}' 부분을", out)
                self.assertEqual(client.alert_ranges, [])
        self.assertIn((at("2026-12-21T18:00"), at("2026-12-22T09:00")), ask("월요일 18시부터 9시까지 알림", at(NOW))[1].alert_ranges)           # asked back until 12-25: the end is the next morning's

    def test_hours_of_the_days_of_a_length_or_a_week(self):
        """"지난 7일 9시부터 18시까지" is those hours of the last seven days, and its "7일" no 7th; "지난주 업무시간 9시~18시" is that week and not the
        default seven days (QA of 1224b, P2-1 and P2-2)."""
        for said, a, b, hours in (("지난 7일 9시부터 18시까지", at(NOW) - 7 * DAY, at(NOW), "09~18시"), ("최근 3일 9시~18시", at(NOW) - 3 * DAY, at(NOW), "09~18시"),
                                  ("최근 30일 오전 9시부터 오후 6시까지", at(NOW) - 30 * DAY, at(NOW), "09~18시"), ("지난 7일 새벽 2시~4시", at(NOW) - 7 * DAY, at(NOW), "02~04시"),
                                  ("지난주 업무시간 9시~18시", MON - 7 * DAY, MON, "09~18시"), ("이번 주 업무 시간 9시부터 18시까지", MON, at(NOW), "09~18시"),
                                  ("월요일부터 수요일까지 업무시간 9시~18시", MON, THU, "09~18시"), ("지난주 매일 9시부터 18시까지", MON - 7 * DAY, MON, "09~18시")):
            with self.subTest(said):
                out, client = ask(f"{said} esx08 CPU 사용률 추이", at(NOW))
                self.assertIn("시간대 조건(time filter)", out)
                self.assertIn(hours, out)
                self.assertEqual(client.windows, [(a, b)])
        out, client = ask("20일 9시부터 18시까지 esx08 CPU 사용률 추이", at(NOW))
        self.assertIn("'20일 9시부터 18시까지' 부분을", out)
        self.assertEqual(client.windows, [])
        # A week is filtered by its hours as a month is (decided 2026-12-25); asked back until then.
        for said, a, b in (("지난주 9시부터 18시까지", MON - 7 * DAY, MON), ("이번 주 9~18시", MON, at(NOW)), ("금주 9시부터 18시까지", MON, at(NOW))):
            out, client = ask(f"{said} esx08 CPU 사용률 추이", at(NOW))
            self.assertTrue(out.startswith("시간대 조건(time filter): 매일 09~18시"), said)
            self.assertEqual(client.windows, [(a, b)])
        for said in ("지난주 매일 9시부터 18시까지", "지난 7일 매일 9시~18시", "지난주 업무시간 9시~18시"):              # no alert route filters by the hour
            out, client = ask(f"{said} 알림", at(NOW))
            self.assertIn(f"'{said}' 부분을 하루씩", out)
            self.assertEqual(client.alert_ranges, [])
        self.assertEqual(read("이번 달 20일 9시부터 18시까지 알림", NOW), (MON - 15 * HOUR, MON - 6 * HOUR))

    def test_the_hours_are_filtered_at_any_hour_of_the_day(self):
        """Refused from midnight to nine only: "9시부터 18시" was read as today's, still to come (159, 12-25 00:15)."""
        for hour in (0, 3, 8, 9, 17, 23):
            now = MON + 3 * DAY + hour * HOUR + 15 * 60_000
            with self.subTest(hour):
                out, client = ask("지난 7일 9시부터 18시까지 esx08 CPU 사용률 추이", now)
                self.assertIn("시간대 조건(time filter)", out)
                self.assertIn("09~18시", out)
                self.assertEqual(client.windows, [(now - 7 * DAY, now)])
        for asked in ("네트워크 드롭", "느려졌어?", "상태", "CPU 가장 높았던 시간", "CPU 임계치 넘은 적 있어?"):      # routes that filter by no hour
            with self.subTest(asked):
                out, client = ask(f"지난 7일 9시부터 18시까지 esx08 {asked}", MON + 3 * DAY + 15 * 60_000)
                self.assertIn("시간대 조건(매일 09~18시(daily))은 대상 하나의 지표 질문에서 적용합니다", out)
                # Whether the route filtered is known when it has answered (12-25), so it may read; none of it is shown.
                self.assertNotIn("| ", out)
                self.assertNotIn("time filter", out)

    def test_days_ago_midnight_and_the_years_said(self):
        for said, a, b in (("3일 전 9시부터 18시까지", MON + 9 * HOUR, MON + 18 * HOUR), ("사흘 전 9시부터 18시까지", MON + 9 * HOUR, MON + 18 * HOUR),
                           ("어제 밤 12시부터 오늘 새벽 1시까지", THU, THU + HOUR), ("어제부터 오늘 9시까지", WED, THU + 9 * HOUR),
                           ("작년 12월 31일 22시부터 올해 1월 1일 2시까지", at("2025-12-31T22:00"), at("2026-01-01T02:00")),
                           ("어젯밤", WED + 18 * HOUR, THU + 9 * HOUR), ("어젯밤 2시~3시", WED + 18 * HOUR, THU + 9 * HOUR)):
            with self.subTest(said):
                self.assertEqual(read(f"{said} 알림", NOW), (a, b))

    def test_around_the_new_year(self):
        """A date with no year is the last one that has come, and an end follows its start into the next month and year."""
        for now, said, a, b in (("2026-12-27T23:30", "12월 28일 9시부터 1월 2일 18시까지", "2025-12-28T09:00", "2026-01-02T18:00"),
                                ("2027-01-01T00:10", "12월 28일 9시부터 1월 2일 18시까지", "2026-12-28T09:00", "2027-01-01T00:10"),
                                ("2027-01-03T10:00", "12월 28일 9시부터 1월 2일 18시까지", "2026-12-28T09:00", "2027-01-02T18:00"),
                                ("2027-01-01T00:10", "12월 31일 9시부터 18시까지", "2026-12-31T09:00", "2026-12-31T18:00"), ("2026-12-31T08:00", "12월 31일 9시부터 18시까지", None, None),
                                ("2026-12-30T10:00", "12월 31일 9시부터 18시까지", "2025-12-31T09:00", "2025-12-31T18:00"),
                                ("2027-02-02T10:00", "1월 31일 9시부터 1일 18시까지", "2027-01-31T09:00", "2027-02-01T18:00"),
                                ("2027-01-02T10:00", "12월 31일 22시부터 1일 2시까지", "2026-12-31T22:00", "2027-01-01T02:00"),
                                ("2027-01-01T13:00", "작년 12월 31일 22시부터 올해 1월 1일 2시까지", "2026-12-31T22:00", "2027-01-01T02:00"),
                                ("2027-01-01T13:00", "수요일 9시부터 금요일 12시까지", "2026-12-30T09:00", "2027-01-01T12:00"),
                                ("2027-01-01T13:00", "지난주 월요일 9시부터 이번 주 수요일 18시까지", "2026-12-21T09:00", "2026-12-30T18:00"),
                                ("2027-01-01T13:00", "어제 22시부터 오늘 6시까지", "2026-12-31T22:00", "2027-01-01T06:00"), ("2027-01-01T13:00", "3일 전 9시부터 18시까지", "2026-12-29T09:00", "2026-12-29T18:00"),
                                ("2027-01-01T13:00", "지난달 31일 9시부터 이번 달 1일 9시까지", "2026-12-31T09:00", "2027-01-01T09:00")):
            with self.subTest(said, now=now):
                self.assertEqual(read(f"{said} 알림", now), a and (at(a), at(b)))

    def test_utc_and_a_date_no_calendar_holds(self):
        self.assertEqual(read("월요일 9시부터 18시까지 UTC 알림", NOW), (MON + 18 * HOUR, MON + 27 * HOUR))
        self.assertEqual(read("어제 0시부터 9시까지 UTC 알림", NOW), (WED + 9 * HOUR, WED + 18 * HOUR))
        for zone in ("KST", "(UTC+9)"):
            self.assertEqual(read(f"월요일 9시부터 18시까지 {zone} 알림", NOW), (MON + 9 * HOUR, MON + 18 * HOUR))
        self.assertIn("'9999년 12월 31일 9시부터 24시까지' 부분을", ask("9999년 12월 31일 9시부터 24시까지 알림", at(NOW))[0])

    def test_the_heatmap_says_the_hours_it_does_not_keep_to(self):
        self.assertIn("시간대 '매일 09~18시(daily)' 은(는) 거르지 않음", ask("esx08 지난 2주 매일 9시~18시 CPU 히트맵", at(NOW))[0])
        self.assertNotIn("거르지 않음", ask("esx08 지난 2주 CPU 히트맵", at(NOW))[0])

    def test_the_direct_tools_say_the_cut_too(self):
        svc = lab_service(WeekLab(at(NOW)))

        @svc.says_the_cut
        async def tool(name="", metric="", request=""):
            return {"ok": True, "reply": "esx08 CPU 40%\n| a |"}
        with mock.patch("time.time", return_value=at(NOW) / 1000):
            cut = asyncio.run(tool(name="esx08", request="이번 주 월요일 9시부터 금요일 18시까지 CPU"))
            whole = asyncio.run(tool(name="esx08", request="월요일 9시부터 수요일 18시까지 CPU"))
        self.assertIn("끝은 아직 오지 않아 지금까지만 읽었습니다", cut["reply"].splitlines()[0])
        self.assertEqual(whole["reply"], "esx08 CPU 40%\n| a |")

    def test_a_due_time_and_a_turned_down_stretch(self):
        self.assertEqual(read("이번 주 금요일 18시까지 보고할 어제 알림", NOW), (WED, THU))
        self.assertEqual(read("월요일 9시부터 수요일 18시까지 말고 어제 알림", NOW), (WED, THU))


if __name__ == "__main__":
    unittest.main()
