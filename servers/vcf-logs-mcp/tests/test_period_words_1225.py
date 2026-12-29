"""Times that were dropped, with the last 24 hours read in their place (#1195, 2026-12-25).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_period_words_1225
"""
import asyncio
import re
import time
import unittest
from unittest import mock

import test_logs as T
from logs_mcp import service as logs_service
from logs_mcp import timewin
from test_hours_of_a_day_1225 import ask, at

NOW = at("2026-12-24T14:20")          # a Thursday


class TestPeriodWords(unittest.TestCase):
    def test_a_weekday_is_its_day(self):
        for said, window in (("월요일", "12-21 00:00 ~ 12-22 00:00"), ("지난주 월요일", "12-14 00:00 ~ 12-15 00:00"), ("지난 월요일", "12-21 00:00 ~ 12-22 00:00"), ("금요일", "12-18 00:00 ~ 12-19 00:00"),
                             ("월요일 9시", "12-21 08:00 ~ 12-21 10:00"), ("월요일 18시까지", "12-21 00:00 ~ 12-21 18:00"), ("Monday", "12-21 00:00 ~ 12-22 00:00"),
                             ("Monday 9 to 18", "12-21 09:00 ~ 12-21 18:00"), ("Monday to Wednesday", "12-21 00:00 ~ 12-24 00:00"), ("엿새 전", "12-18 14:20 ~ 12-24 14:20")):
            self.assertIn(f"{window} KST (", ask(f"{said} 에러 로그", NOW), said)

    def test_a_name_between_the_day_and_its_hours(self):
        for day, date in (("이틀 전", "12-22"), ("어제", "12-23"), ("월요일", "12-21"), ("11월 20일", "11-20")):
            self.assertIn(f"{date} 09:00 ~ {date} 18:00 KST (", ask(f"{day} esx08 9시부터 18시까지 에러 로그", NOW), day)
        for said in ("지난 7일", "매일"):
            self.assertIn("지원하지 않음", ask(f"{said} esx08 9시부터 18시까지 에러 로그", NOW, read=False), said)
        self.assertIn("지원하지 않음", ask("어제 esx08 업무 시간 이후 에러 로그", NOW, read=False))
        self.assertIn("아직 오지 않았음", ask("내일 esx08 9시부터 18시까지 에러 로그", NOW, read=False))

    def test_last_night_by_either_word(self):
        for said in ("지난밤", "간밤"):
            for now, day in (("2026-12-24T00:15", "12-23"), ("2026-12-24T01:00", "12-23"), ("2026-12-24T05:30", "12-24"), ("2026-12-23T23:50", "12-23")):
                self.assertIn(f"{day} 01:00 ~ {day} 03:00 KST (", ask(f"{said} 1시부터 3시까지 로그", at(now)), (said, now))
        for said in ("어젯밤", "간밤"):                          # its end has not come: said, not promised as read
            answer = ask(f"{said} 10시부터 2시까지 로그", at("2026-12-24T00:15"))
            self.assertIn("12-23 22:00 ~ 12-24 00:15 KST (", answer, said)
            self.assertIn("끝은 아직 오지 않아 지금까지만 읽음", answer, said)

    def test_what_is_no_one_past_day_is_asked_back(self):
        for said, words in (("월요일 화요일", "period not read"), ("월요일마다", "지원하지 않음"), ("이번 주 금요일", "아직 오지 않았음"), ("이번 주 금요일 9시", "아직 오지 않았음"), ("어제 9시~12시, 13시~18시", "period not read"), ("어제 9시~18시 이후", "period not read"), ("어제 9시~18시 전", "period not read"), ("내일", "아직 오지 않았음"), ("다음 주", "아직 오지 않았음"),
                            ("야간", "지원하지 않음"), ("어제 야간", "지원하지 않음"), ("2/29~3/1", "period not read"),
                            ("어제 9시~10시 EST", "time zone not read"), ("어제 UTC", "time zone not read")):
            self.assertIn(words, ask(f"{said} 에러 로그", NOW, read=False), said)

    def test_a_cause_is_not_asked_back_for_the_hours_named(self):
        """The cause is in the lines around an alert, so the last day is read as it was, and the word said not to be filtered by."""
        for said in ("야간", "심야", "업무 외 시간"):
            answer = ask(f"{said} esx08 장애 원인", NOW)
            self.assertIn("12-23 14:20 ~ 12-24 14:20 KST (", answer, said)
            self.assertIn(f"'{said}' 은(는) 거르지 않음", answer, said)

    def test_a_word_that_is_of_the_thing_asked_for_moves_no_hours(self):
        """"전 호스트" is every host and "이전 작업" a migration; "CST 클러스터" is a cluster's name (sentence QA of 679a0864)."""
        for said in ("전 호스트", "전 VM", "전 서버", "전 데이터스토어", "이전 작업", "이전 중 발생한", "뒤 랙 서버"):
            for hours in ("9시부터 18시까지", "9시~18시"):
                self.assertIn("12-23 09:00 ~ 12-23 18:00 KST (", ask(f"어제 {hours} {said} 에러 로그", NOW), said)
        for q in ("어제 CST 클러스터 에러 로그", "어제 UTC 시간 오차 로그", "어제 Ethernet 2/30 ~ 3/1 에러 로그"):
            self.assertIn("12-23 00:00 ~ 12-24 00:00 KST (", ask(q, NOW), q)
        self.assertIn("12-21 23:00 ~ 12-22 01:00 KST (", ask("월요일 24시 에러 로그", NOW))              # the midnight that ends it

    def test_a_pasted_line_is_read_in_korean_time(self):
        """Its "Z" was refused as a zone not read, and before that taken for Korea's nine o'clock."""
        for q in ("2026-12-23T09:00Z 에러 로그", "2026-12-23T09:00:00.123Z esx08 vmkernel: cpu12 WARNING: NMP 이 로그 뭐야?"):
            self.assertIn("12-23 17:00 ~ 12-23 19:00 KST (", ask(q, NOW), q)
        self.assertIn("12-23 18:00 ~ 12-23 19:00 KST (", ask("2026-12-23T09:00:00Z ~ 2026-12-23T10:00:00Z 에러 로그", NOW))

    def test_a_sentence_about_something_else_is_read_as_before(self):
        """By the time word alone each was that day, or refused; what is not read is said."""
        for q, said in (("월요일 빼고 에러 로그", "월요일"), ("월요일 9시 전 에러 로그", "월요일 9시"), ("월요일 패치 이후 에러 로그", "월요일"), ("error logs since Monday", "Monday"), 
                        ("다음 주 월요일 에러 로그", "월요일"), ("매주 월요일 에러 로그", "월요일")):
            head = ask(q, NOW).split("\n")[0]
            self.assertIn("12-23 14:20 ~ 12-24 14:20 KST (기본 24시간", head, q)
            self.assertIn(f"'{said}' 은(는) 읽지 못함", head, q)
        for q in ("야간 말고 에러 로그",):
            self.assertIn("'야간' 은(는) 거르지 않음", ask(q, NOW).split("\n")[0], q)
        self.assertIn("'평일' 은(는) 거르지 않음", ask("지난 7일 평일 에러 로그", NOW).split("\n")[0])
        for q, window in (("월요일 점검한 esx08 지금 에러 로그", "12-24 13:20 ~ 12-24 14:20"), ("다음 주 장애 보고서용 지난 7일 에러 로그", "12-17 14:20 ~ 12-24 14:20"), ("내일 이벤트 대비 어제 에러 로그", "12-23 00:00 ~ 12-24 00:00"),
                          ("error logs last week Monday", "12-14 00:00 ~ 12-21 00:00"), ("Sunday backup errors last 7 days", "12-17 14:20 ~ 12-24 14:20"), ("야간 22시부터 6시까지 에러 로그", "12-23 22:00 ~ 12-24 06:00"),
                          ("어제 22시부터 오늘 6시까지 야간 에러 로그", "12-23 22:00 ~ 12-24 06:00")):
            self.assertIn(f"{window} KST (", ask(q, NOW), q)

    def test_hours_moved_past_or_two_ranges_are_asked_back(self):
        for said in ("어제 9시~18시 이후", "9시~18시 이전", "월요일 9시~18시 끝난 뒤", "어제 9시~12시와 13시~18시"):
            self.assertIn("period not read", ask(f"{said} 에러 로그", NOW, read=False), said)

    def test_hours_beside_a_length_are_of_each_day(self):
        """They were today's: a length before a range of hours was not seen."""
        for said in ("2주 전부터 9시부터 18시까지", "이틀 전부터 9~18시", "2주 9~18시", "2주 esx08 9시부터 18시까지", "3개월 9~18시", "2주 전부터 업무 시간", "업무 외 시간", "어제 업무 외 시간", "업무 시간 외", "어제 비업무 시간"):
            self.assertIn("지원하지 않음", ask(f"{said} 에러 로그", NOW, read=False), said)
        for said in ("몇 달 전", "한 달 전 9시부터 18시까지"):
            self.assertIn("period not read", ask(f"{said} 에러 로그", NOW, read=False), said)
        # The last so many months, as Operations reads it; asked back on the way to this release.
        for said, day in (("3개월 전", "09-25"), ("한 달 전", "11-24"), ("두 달 전 esx08", "10-25")):
            self.assertIn(f"{day} 14:20 ~ 12-24 14:20 KST (지난 ", ask(f"{said} 에러 로그", NOW), said)
        self.assertIn("12-10 09:00 ~ 12-10 18:00 KST (", ask("2주 전 9시부터 18시까지 에러 로그", NOW))
        self.assertIn("11-24 14:20 ~ 12-24 14:20 KST (", ask("1개월 전부터 에러 로그", NOW))

    def test_the_day_turned_down_is_not_a_second_one(self):
        self.assertIn("12-23 09:00 ~ 12-23 18:00 KST (", ask("오늘 말고 어제 업무 시간 에러 로그", NOW))

    def test_late_night_has_no_hours_of_its_own(self):
        for said in ("심야", "어제 심야"):
            self.assertIn("'심야': 몇 시부터 몇 시까지인지 정해져 있지 않아", ask(f"{said} 에러 로그", NOW, read=False), said)
        self.assertIn("12-23 23:00 ~ 12-24 04:00 KST (", ask("심야 23시부터 4시까지 에러 로그", NOW))

    def test_a_word_that_begins_with_si_is_no_hour(self):
        self.assertIn("(기본 24시간", ask("VLAN 9~18 시작 로그", NOW))
        for days in ("어제랑 오늘", "월요일부터 수요일까지", "지난 7일"):              # business hours of more than one day
            self.assertIn("지원하지 않음", ask(f"{days} 업무 시간 에러 로그", NOW, read=False), days)

    def test_what_says_no_time_is_read_as_before(self):
        for q in ("야간 배치 실패 로그", "심야 배치 실패 로그", "월요일 9시 회의인데 에러 로그", "한 달 전에 업그레이드한 esx08 에러 로그", "내일 점검인데 에러 로그 보여줘", "금요일까지 보고할 에러 로그", "UTC 시간 동기화 오류 로그", "error log by Friday"):
            self.assertIn("12-23 14:20 ~ 12-24 14:20 KST (기본 24시간", ask(q, NOW), q)

    def test_an_offset_is_no_host(self):
        self.assertIn("12-23 23:00 ~ 12-24 00:00 KST (", ask("어제 9시~10시 GMT-5 에러 로그", NOW))
        for q, name in (("어제 9시~10시 GMT-5 에러 로그", ""), ("어제 utc 에러 로그", ""), ("utc-3 에러 로그", "utc-3"), ("어제 esx08 에러 로그", "esx08")):
            self.assertEqual(timewin.object_name(q), name, q)                 # a host may be named so

    def test_the_29th_of_february_of_the_year_before(self):
        self.assertEqual(timewin.no_such_date("2/29~3/1 에러 로그", 2025), "")            # 2024 had one
        self.assertEqual(timewin.no_such_date("2/29~3/1 에러 로그", 2026), "2/29~3/1")
        self.assertEqual(timewin.no_such_date("2025년 2월 29일부터 3월 1일까지 에러 로그", 2024), "2025년 2월 29일부터 3월 1일")        # of the year said, no other
        self.assertEqual(timewin.no_such_date("13/40~14/2 에러 로그", 2026), "")                           # no month: slots, not dates

    def test_a_line_of_the_last_day_there_is(self):
        for q in ("9999-12-31T23:59:59Z 만료 인증서 에러 로그", "9999-12-31T23:59Z esx08 장애 원인"):
            self.assertNotIn("time zone not read", ask(q, NOW), q)          # an OverflowError was the answer; nor does the "Z" ask for a zone


    def test_a_length_after_a_start_and_the_end_of_a_day(self):
        for said, window in (("어제 9시부터 2시간", "12-23 09:00 ~ 12-23 11:00"), ("어제 14:30부터 30분간", "12-23 14:30 ~ 12-23 15:00"), ("오늘 13시부터 3시간 동안", "12-24 13:00 ~ 12-24 14:20"),
                             ("어제 9시부터 1시간 간격", "12-23 09:00 ~ 12-24 14:20"), ("월요일 24시까지", "12-21 00:00 ~ 12-22 00:00"), ("어제 24시까지", "12-23 00:00 ~ 12-24 00:00"), ("오늘 24시까지", "12-24 00:00 ~ 12-24 14:20")):
            self.assertIn(f"{window} KST (", ask(f"{said} 에러 로그", NOW), said)
        self.assertIn("끝은 아직 오지 않아 지금까지만 읽음", ask("오늘 13시부터 3시간 동안 에러 로그", NOW))
        self.assertIn("'이번 주 목요일 15시': 아직 오지 않았음", ask("이번 주 목요일 15시 에러 로그", NOW, read=False))
        self.assertIn("12-24 09:00 ~", ask("이번 주 목요일 10시 에러 로그", NOW))

    def test_every_one_of_a_kind_and_a_zone(self):
        for said in ("전 GPU 서버", "전 사용자 VM", "전 K8s 노드", "전 사용자", "전 주요 시스템", "이전한 VM"):
            self.assertIn("12-23 09:00 ~ 12-23 18:00 KST (", ask(f"어제 9시~18시 {said} 에러 로그", NOW), said)
        for said in ("전 로그 서버", "전 장애 서버", "전 CPU 높은 VM", "전 H100 서버", "전 로그인 서버", "전 도메인 컨트롤러", "이전 실패", "이전 작업", "이전 이벤트", "이전 결과"):
            self.assertIn("12-23 09:00 ~ 12-23 18:00 KST (", ask(f"어제 9시~18시 {said} 로그", NOW), said)
        for said in ("전", "이전", "전 esx08", "전에 난", "전까지", "이전 esx08", "전 심각한", "이전에 생긴"):
            self.assertIn("period not read", ask(f"어제 9시~18시 {said} 에러 로그", NOW, read=False), said)
        for said in ("9시 EST에", "9시 PST로", "9시~10시 EST 호스트"):
            self.assertIn("time zone not read", ask(f"어제 {said} 에러 로그", NOW, read=False), said)
        for name in ("CST 클러스터", "CST prod 클러스터", "CST에서 난"):
            self.assertIn("12-23 00:00 ~ 12-24 00:00 KST (", ask(f"어제 {name} 에러 로그", NOW), name)

    def test_a_long_sentence_is_read_in_no_time(self):
        """Eighteen names after "전" took two seconds, and each one more twice that."""
        for word in ("esx08 ", "있어요", "어나요지", "에러 로그 ", "사용률은 ", "보여줘"):
            begun = time.process_time()
            timewin._TURNED_DOWN.search("9시~18시 전 " + word * 60 + "쀍")
            self.assertLess(time.process_time() - begun, 1, word)

    def test_a_length_is_read_whatever_follows_it(self):
        """By a list of the words that may follow, "어제 9시부터 2시간 발생한 에러 로그" ran up to now."""
        for long, end in (("2시간 발생한", "11:00"), ("2시간 vobd", "11:00"), ("2시간 로그인 실패", "11:00"), ("2시간 내내", "11:00"), ("30분", "09:30"), ("30분 esx08", "09:30"), ("30분 심각한", "09:30"), ("5분간", "09:05"), ("1시간 30분 동안", "10:30"), ("한 시간 반 동안", "10:30"), ("90분간", "10:30")):
            self.assertIn(f"12-23 09:00 ~ 12-23 {end} KST (", ask(f"어제 9시부터 {long} 에러 로그", NOW), long)
        self.assertIn("17:00 ~ 12-24 19:00 KST 는 아직 오지 않았음", ask("오늘 18시부터 2시간 에러 로그", NOW))                    # to come: no length of it is past
        for long in ("2시간마다", "2시간 간격", "30분 단위", "2시간 이상 이어진", "1시간 30분 간격", "2시간에 한 번 나는", "2시간대", "5분 데이터로", "1시간 롤업으로", "5분 주기"):
            self.assertIn("12-23 09:00 ~ 12-24 14:20 KST (", ask(f"어제 9시부터 {long} 에러 로그", NOW), long)

    def test_the_example_names_the_day_already_said(self):
        """"어제 야간" was told to name one day."""
        for said, example in (("어제 야간", "어제 22시부터 다음 날 6시까지"), ("월요일 야간", "월요일 22시부터 다음 날 6시까지"), ("어제 업무 외 시간", "어제 18시부터 다음 날 9시까지"), ("12월 22일 야간", "12월 22일 22시부터 다음 날 6시까지"), ("2026년 12월 22일 야간", "2026년 12월 22일 22시부터 다음 날 6시까지"), ("2025년 12월 22일 야간", "2025년 12월 22일 22시부터 다음 날 6시까지"), ("9월 21일 야간", "9월 21일 22시부터 다음 날 6시까지"), ("13일 전 야간", "13일 전 22시부터 다음 날 6시까지"), ("사흘 전 야간", "사흘 전 22시부터 다음 날 6시까지"), ("그제 야간", "그제 22시부터 다음 날 6시까지"), ("12/22 야간", "이번 주 월요일 9시부터 18시까지"), ("지난 7일 야간", "이번 주 월요일 9시부터 18시까지"), ("지난주 월요일 야간", "이번 주 월요일 9시부터 18시까지"), ("오늘 야간", "이번 주 월요일 9시부터 18시까지"), ("어제랑 오늘 업무 시간", "이번 주 월요일 9시부터 18시까지")):
            self.assertIn(f"'{example}'처럼", ask(f"{said} 에러 로그", NOW, read=False), said)
            self.assertNotIn("not read", ask(f"{example} 에러 로그", NOW), example)

    def test_a_time_said_on_the_way(self):
        """"간밤에 재부팅한 esx08 오늘 에러 로그" was read as last night: a word learnt lately took the place of the period that was read before it. With two phrases of
        time the one read before comes first; the learnt words count where they belong to it, or where nothing else is read."""
        today, yesterday, last_hour, night = ("2026-12-24T00:00", "2026-12-24T14:20"), ("2026-12-23T00:00", "2026-12-24T00:00"), ("2026-12-24T13:20", "2026-12-24T14:20"), ("2026-12-23T18:00", "2026-12-24T09:00")
        aside = ("간밤에 재부팅한 esx08", "간밤에 장애가 있었다는데", "간밤에는 조용했는데", "간밤은 빼고", "간밤이 아니라", "간밤 말고", "한 달 전 장애가 있었다는데 esx08", "닷새 전에는 정상이던 esx08",
                 "몇 달 전 장애가 있었다는데", "야간에 장애 난 esx08", "심야에 알림 뜬 esx08", "Monday에 교체한 esx08", "간밤 간밤 간밤 간밤")
        for wanted, said in ((today, "오늘"), (yesterday, "어제"), (last_hour, "최근 1시간"), (("2026-12-23T09:00", "2026-12-23T18:00"), "어제 9시부터 18시까지"), (("2026-12-23T18:00", "2026-12-24T09:00"), "어제 18시부터 9시까지")):
            for words in aside:
                q = f"{words} {said} 에러 로그"
                if words.startswith("간밤 간밤") and "시" in said:
                    continue                                # as before: two hours, the first is read
                with self.subTest(q):
                    self.assertEqual(timewin.unread_stretch(q, NOW)[0], "")
                    self.assertEqual(timewin.parse_window(q, NOW)[:2], tuple(at(x) for x in wanted))
        for wanted, sentences in (
                (night, ("간밤 에러 로그", "간밤에 발생한 에러 로그", "어제 말고 간밤 에러 로그", "오늘은 빼고 간밤 esx08 에러 로그", "어제 18시부터 다음 날 9시까지 에러 로그", "간밤부터 오늘 9시까지 에러 로그", "어젯밤부터 오늘 9시까지 에러 로그",
                         "3일 전에 패치한 esx08 어제 18시부터 다음 날 9시까지 에러 로그")),
                (("2026-12-23T18:00", "2026-12-24T14:20"), ("간밤부터 지금까지 에러 로그",)),
                (("2026-12-23T22:00", "2026-12-24T06:00"), ("간밤 22시부터 6시까지 에러 로그", "간밤 22시부터 오늘 6시까지 에러 로그", "간밤 esx08 22시부터 6시까지 에러 로그")),
                (("2026-12-23T21:00", "2026-12-23T23:00"), ("간밤 22시 에러 로그",)),
                (("2026-12-23T09:00", "2026-12-23T11:00"), ("어제 9시부터 2시간 에러 로그", "어제 9시부터 2시간 에러 로그 지금 보여줘")),
                (("2026-12-23T09:00", "2026-12-24T14:20"), ("3일 전에 패치한 esx08 어제 9시부터 2시간 에러 로그", "어제 9시부터 2시간 점검한 esx08 오늘 에러 로그")),         # two times: as before
                (today, ("간밤부터 오늘까지 에러 로그", "간밤부터 오늘 오전까지 에러 로그")),                  # no end that is read: as before
                (night, ("간밤에 발생한 esx08 에러 로그", "간밤에 모든 서버 에러 로그", "간밤 esx08 에러 로그 지금 보여줘")),
                (("2026-12-21T00:00", "2026-12-22T00:00"), ("어제 제외하고 월요일 에러 로그",)),
                (("2026-12-24T00:00", "2026-12-24T06:00"), ("간밤 자정부터 6시까지 에러 로그",)),
                (night, ("간밤부터 아침 9시까지 에러 로그", "간밤부터 9시까지 에러 로그", "간밤~오늘 9시 에러 로그", "어젯밤부터 오늘 아침까지 에러 로그", "어젯밤 ~ 오늘까지 에러 로그", "어젯밤에서 오늘 오전까지 에러 로그", "지난밤부터 오늘 새벽까지 에러 로그")),
                (("2026-12-23T18:00", "2026-12-24T14:20"), ("어젯밤에서 지금까지 에러 로그", "지난 밤부터 현재까지 에러 로그")),
                (("2026-12-21T18:00", "2026-12-22T09:00"), ("12/21(월) 18시부터 다음 날 9시까지 에러 로그", "12월 21일(월) 18시부터 다음 날 9시까지 에러 로그")),
                (("2026-12-23T14:20", "2026-12-24T14:20"), ("간밤만 빼고 에러 로그", "간밤 이외 에러 로그", "간밤 시간은 빼고 에러 로그", "간밤에 재부팅한 esx08 에러 로그", "닷새 전에 만든 VM 에러 로그")),
                (("2026-12-23T00:00", "2026-12-24T14:20"), ("어제부터 간밤에 재부팅한 esx08 에러 로그",)),
                (("2026-12-23T14:20", "2026-12-24T14:20"), ("간밤 말고 에러 로그",)),
                (today, ("간밤 에러 로그 오늘 보고할 거야", "오늘 말고 이틀 전 에러 로그"))):             # "이틀 전" is not read here: as before
            for q in sentences:
                with self.subTest(q):
                    self.assertEqual(timewin.unread_stretch(q, NOW)[0], "")
                    self.assertEqual(timewin.parse_window(q, NOW)[:2], tuple(at(x) for x in wanted))
        for q in ("3개월 전 9시부터 18시까지 에러 로그", "야간 에러 로그", "어제 9시~12시, 14시~18시 에러 로그"):
            self.assertTrue(timewin.unread_stretch(q, NOW)[0], q)

    def test_the_time_to_read_a_sentence_is_in_proportion(self):
        """The two readers called each other: "간밤 " five times took eleven seconds, and ten hosts six."""
        for q in ("간밤 " * 8 + "에러 로그", "간밤에 재부팅한 " + "esx08 " * 30 + "오늘 에러 로그", ", ".join(f"{n}개월 전" for n in range(1, 13)) + " 에러 로그 오늘과 비교", "어제 말고 " * 20 + "에러 로그",
                  "어제 9시부터 " * 20 + "18시까지 에러 로그", "간밤에 교체한 서버의 에러 로그를 오늘 회의 전에 정리해서 보고해야 하니 " * 6):
            begun = time.process_time()
            ask(q, NOW)
            self.assertLess(time.process_time() - begun, 0.3, q[:40])

    def test_the_clock_that_goes_while_a_sentence_is_read(self):
        """An answer that reads the clock twice may hold two moments against each other: a millisecond between any two readings changes nothing."""
        def answer(question, how, late):
            calls = [0]

            def clock():
                calls[0] += 1
                return NOW + 20_000 + (calls[0] > late)
            with mock.patch.object(timewin, "now_ms", clock), mock.patch.object(logs_service, "now_ms", clock), mock.patch.object(T, "ALERTS", [alert("ON", "CRITICAL", "ACTIVE", "2026-12-01T10:00"), alert("THEN", "IMMEDIATE", "CANCELED", "2026-12-23T10:00")]):
                return asyncio.run(getattr(T.service(), how)(question))["reply"].split("\n")[0], calls[0]
        for how, words in (("query", "에러 로그"), ("incident", "esx08 장애 원인")):
            for said in ("오늘", "어제", "최근 24시간", "간밤에 재부팅한 서버 오늘", "어제 9시부터 2시간", "9시부터 지금까지"):
                whole, calls = answer(f"{said} {words}", how, 10 ** 6)
                for late in range(min(calls, 12)):
                    self.assertEqual(answer(f"{said} {words}", how, late)[0], whole, (said, how, late))

    def test_so_many_hours_together_are_no_stretch(self):
        for behind in ("집계 에러 로그", "롤업 에러 로그", "통계로 에러 보여줘", "뒤에 난 에러 로그", "뒤 에러 로그", "후 에러 로그"):
            self.assertEqual(timewin.length_from(f"부터 2시간 {behind}"), 0, behind)
        self.assertEqual(timewin.length_from("부터 2시간 후보 서버 에러 로그"), 2 * 3_600_000)

    def test_words_the_mutants_passed(self):
        self.assertIn("'한 달 전'", ask("한 달 전 9시부터 18시까지 에러 로그", NOW, read=False))
        self.assertIn("12-21 00:00 ~ 12-22 00:00 KST (", ask("월요일 에러로그조회해줘", NOW))
        for q in ("2주 9시~18시 빼고 esx08 장애 원인", "월요일 화요일 비교 esx08 장애 원인", "월요일 9시 EST에 화요일 esx08 장애 원인"):
            self.assertEqual(timewin.aside_in_a_cause(q)[1], "", q)


def alert(name, level, status, started):
    return {"alertId": name, "alertDefinitionName": name, "alertLevel": level, "status": status, "resourceId": "h8", "startTimeUTC": at(started), "cancelTimeUTC": None if status == "ACTIVE" else at(started) + 300_000}


class TestWhatTheNightIsOf(unittest.TestCase):
    NIGHT = "12-23 18:00 ~ 12-24 09:00 KST (어젯밤"

    def test_a_noun_that_ends_as_a_verb_does(self):
        for q in ("간밤에 로그인 실패 로그", "간밤에 보안 서버 에러 로그", "간밤에 부산 esx08 에러 로그", "간밤에 esx08은 에러 로그 있어?"):
            self.assertIn(self.NIGHT, ask(q, NOW), q)

    def test_what_is_no_verb_beside_the_night_keeps_it(self):
        for q in ("간밤 기준 esx08 에러 로그", "간밤 당진 esx08 에러 로그", "간밤 장애 난 esx08 에러 로그", "간밤 느려진 esx08 에러 로그"):
            self.assertIn(self.NIGHT, ask(q, NOW), q)
        self.assertIn("12-14 00:00 ~ 12-21 00:00 KST", ask("지난주 기준 esx08 에러 로그", NOW))
        for q in ("간밤에 메모리 줄인 esx08 에러 로그", "간밤에 손댄 esx08 에러 로그"):
            self.assertIn("기본 24시간(default)", ask(q, NOW), q)

    def test_what_was_so_with_a_thing_is_read_as_before(self):
        """Alerts of it are those of now in Operations; the logs keep the time that is said."""
        for q, words in (("닷새 전 느렸던 esx08 에러 로그", "12-19 14:20 ~ 12-24 14:20 KST"), ("닷새 전에 느렸던 esx08 에러 로그", "기본 24시간(default)"), ("심야 장애 난 esx08 에러 로그", "'심야': 몇 시부터 몇 시까지인지 정해져 있지 않아")):
            self.assertIn(words, ask(q, NOW), q)

    def test_the_asking_and_a_number_of_lines_are_no_time(self):
        for q in ("간밤 에러 로그 지금 볼 수 있을까", "간밤 에러 로그 지금 줘", "간밤 에러 로그 지금 줘요", "간밤 에러 로그 지금 보여줘요", "간밤 esx08 에러 로그 최근 10건 보여줘"):
            self.assertIn(self.NIGHT, ask(q, NOW), q)

    def test_the_night_that_is_not_over_ends_now(self):
        for q in ("간밤 에러 로그", "어젯밤 에러 로그", "지난밤 에러 로그"):
            self.assertIn("12-23 18:00 ~ 12-24 03:20 KST (어젯밤(전날 18:00 ~ 오늘 09:00); 끝은 아직 오지 않아 지금까지만 읽음", ask(q, at("2026-12-24T03:20")), q)
            self.assertNotIn("아직 오지", ask(q, at("2026-12-24T09:00")), q)


class TestWhichAlertIsExplained(unittest.TestCase):
    """By the period, not by its words: one that reaches now is answered as before there were periods (what is on now first), one that is over with what
    began in it. The words for "still on" were a list, and "오늘 해제 안 된 심각한 알림 원인" was answered with one that was over (review of 9a266d10)."""
    LONG, BEFORE, EVE, TODAY = "2026-12-01T10:00", "2026-12-22T23:50", "2026-12-23T23:50", "2026-12-24T09:00"

    def explained(self, question, alerts):
        rows = [alert(f"N{n}", *row) for n, row in enumerate(alerts)]
        with mock.patch.object(T, "ALERTS", rows), mock.patch.object(timewin, "now_ms", lambda: NOW), mock.patch.object(logs_service, "now_ms", lambda: NOW):
            reply = asyncio.run(T.service().incident(f"{question} 원인", name="esx08"))["reply"]
        return re.search(r"알림\(Alert\) N(\d) · ", reply)[1], reply

    def test_a_period_that_reaches_now(self):
        c, i = "CRITICAL", "IMMEDIATE"
        for alerts in (((c, "ACTIVE", self.EVE), (i, "CANCELED", self.TODAY)), ((c, "ACTIVE", self.EVE), (i, "ACTIVE", self.TODAY)), ((c, "ACTIVE", self.EVE), (c, "CANCELED", self.TODAY)),
                       ((i, "ACTIVE", self.EVE), (c, "CANCELED", self.TODAY)), ((c, "ACTIVE", self.LONG), (i, "CANCELED", self.TODAY)), ((c, "ACTIVE", self.TODAY), (c, "ACTIVE", self.LONG))):
            for said in ("오늘", "최근 6시간", "최근 24시간", "어제부터", "이번 주", "9시부터 지금까지", "오늘 진행 중인", "오늘 해제 안 된", "오늘 작업 진행 중 난"):
                self.assertEqual(self.explained(f"{said} esx08 장애", alerts)[0], "0", (said, alerts))
        self.assertIn("물은 기간에 시작한 알림도 1건 있음: N1 ", self.explained("오늘 esx08 장애", ((c, "ACTIVE", self.EVE), (c, "CANCELED", self.TODAY)))[1])

    def test_a_period_that_is_over(self):
        c, i, then = "CRITICAL", "IMMEDIATE", "2026-12-23T10:00"
        for said in ("어제 esx08 장애", "12월 23일 esx08 장애", "수요일 esx08 장애", "어제 9시~18시 esx08 장애", "어제 9시부터 2시간 esx08 장애", "어제 마이그레이션 진행 중 발생한 esx08 장애", "어제 계속 재부팅된 esx08 장애", "어제 Active Directory 장애"):
            for alerts in (((c, "ACTIVE", self.LONG), (c, "CANCELED", then)), ((c, "ACTIVE", self.BEFORE), (c, "CANCELED", then)), ((c, "ACTIVE", self.BEFORE), (i, "ACTIVE", then)), ((i, "ACTIVE", self.BEFORE), (c, "CANCELED", then)), ((c, "CANCELED", self.BEFORE), (i, "CANCELED", then)), ((c, "ACTIVE", self.LONG), (i, "CANCELED", then)), ((c, "ACTIVE", self.TODAY), (i, "ACTIVE", then)), ((c, "CANCELED", then), (i, "ACTIVE", then))):
                self.assertEqual(self.explained(said, alerts)[0], "1", (said, alerts))
        for said in ("어제 진행 중인 esx08 장애", "어제 미해결 esx08 알림", "어제 해제 안 된 esx08 알림", "어제 아직 해결하지 못한 esx08 알림", "어제 취소되지 않은 esx08 알림", "어제 미조치 esx08 장애", "어제 미처리 esx08 알림", "어제 조치 전인 esx08 알림", "어제부터 어제까지 계속되는 esx08 장애", "어제 지속되는 esx08 알림", "어제 떠 있는 esx08 장애", "어제 열려 있는 esx08 장애"):
            for alerts, want in ((((c, "ACTIVE", self.LONG), (c, "CANCELED", then)), "0"), (((c, "ACTIVE", self.LONG), (i, "ACTIVE", then)), "1")):
                self.assertEqual(self.explained(said, alerts)[0], want, (said, alerts))

    def test_a_worse_one_from_the_day_before_a_period_that_is_over(self):
        """At 09:10 "간밤 esx11 장애 원인" passed over the outage on since 17:30 for ten minutes of 02:00."""
        c, i = "CRITICAL", "IMMEDIATE"
        rows = lambda *more: [alert(*r) for r in more]
        for said, begun, then in (("어제", "2026-12-22T23:50", "2026-12-23T10:00"), ("간밤", "2026-12-23T17:30", "2026-12-24T02:00"), ("어제 9시~18시", "2026-12-22T09:00", "2026-12-23T10:00"), ("수요일", "2026-12-22T00:00", "2026-12-23T10:00")):
            for level, status, start, over, want in ((c, "ACTIVE", begun, i, "OUT"), (c, "ACTIVE", self.LONG, i, "BLIP"), (i, "ACTIVE", begun, i, "BLIP"), (c, "ACTIVE", begun, c, "BLIP"), (c, "CANCELED", begun, i, "BLIP"), (c, "ACTIVE", "2026-12-24T12:00", i, "BLIP")):
                reply = self.cause(f"{said} esx08 장애 원인", rows(("OUT", level, status, start), ("BLIP", over, "CANCELED", then)))
                self.assertIn(f"알림(Alert) {want} · ", reply, (said, level, status, start, over))
                if want == "OUT":
                    self.assertIn("물은 기간에 시작한 알림도 1건 있음: BLIP ", reply)
        self.assertIn("알림(Alert) BLIP · ", self.cause("어제 esx08 장애 원인", rows(("OUT", c, "ACTIVE", "2026-12-21T23:59"), ("BLIP", i, "CANCELED", "2026-12-23T10:00"))))      # a minute more than a day

        def at_clock(clock, said, *alerts):
            now = at(clock)
            with mock.patch.object(T, "ALERTS", rows(*alerts)), mock.patch.object(timewin, "now_ms", lambda: now), mock.patch.object(logs_service, "now_ms", lambda: now):
                return re.search(r"알림\(Alert\) (\w+) · ", asyncio.run(T.service().incident(f"{said} esx08 장애 원인", name="esx08"))["reply"])[1]
        # The answer does not turn over the minute the period ends in.
        night = (("UPLINK", c, "ACTIVE", "2026-12-23T17:50"), ("BLIP", i, "CANCELED", "2026-12-23T20:00"))
        for clock in ("08:59", "09:00", "09:01", "09:05"):
            for said in ("어제 18시부터 오늘 9시까지", "18시부터 9시까지", "어제 18시부터 다음 날 9시까지", "지난밤"):
                self.assertEqual(at_clock(f"2026-12-24T{clock}", said, *night), "UPLINK", (said, clock))
        for clock in ("2026-12-24T12:00", "2026-12-24T12:01"):
            for said in ("오늘 9시~12시", "오늘 오전", "오늘 12시까지"):
                self.assertEqual(at_clock(clock, said, night[0], ("BLIP", i, "CANCELED", "2026-12-24T10:00")), "UPLINK", (said, clock))
        for clock in ("2026-12-25T00:00", "2026-12-25T00:01"):
            self.assertEqual(at_clock(clock, "어제", night[0], ("BLIP", i, "CANCELED", "2026-12-24T10:00")), "UPLINK", clock)
        self.assertEqual(at_clock("2026-12-24T09:05", "지난밤", night[0], ("ON", i, "ACTIVE", "2026-12-23T20:00")), "ON")
        self.assertEqual(at_clock("2026-12-24T14:20", "어제", ("OLD", c, "ACTIVE", self.LONG), ("THEN", c, "CANCELED", "2026-12-23T20:00")), "THEN")
        # Operations sends none that was over before the period; the order holds without that.
        day = at("2026-12-23T00:00"), at("2026-12-24T00:00")
        self.assertEqual([a["alertId"] for a in logs_service.of_the_period(rows(("BLIP", i, "CANCELED", "2026-12-23T10:00"), ("GONE", c, "CANCELED", "2026-12-22T23:50")), *day, False)], ["BLIP", "GONE"])

    def test_a_cause_that_is_not_of_the_period_said(self):
        """"어제 말고 esx08 장애 원인" and "어제 재부팅한 esx08 오늘 장애 원인" were answered with yesterday's, over the one that is on."""
        rows = ("CRITICAL", "ACTIVE", self.LONG), ("IMMEDIATE", "CANCELED", "2026-12-23T19:00")
        for said in ("어제 말고 esx08 장애", "어제는 빼고 esx08 알림", "어제 하루 제외하고 esx08 장애", "어제 말고 지금 esx08 장애", "어제 재부팅한 esx08 지금 장애", "어제 점검한 esx08 현재 알림", "간밤 말고 esx08 장애", "수요일 말고 esx08 장애",
                     "어제 재부팅한 esx08 오늘 장애", "어제 점검한 esx08 최근 24시간 장애", "어제 9시부터 2시간 점검한 esx08 이번 주 알림", "12월 23일에 패치한 esx08 오늘 9시부터 지금까지 장애", "어제 9시 EST에 재부팅한 esx08 오늘 장애", "어제 재부팅한 esx08 장애", "월요일에 패치한 esx08 장애", "어제 발생해서 지금도 떠 있는 esx08 알림",
                     "오늘 말고 어제 esx08 장애"):
            picked, reply = self.explained(said, rows)
            self.assertEqual(picked, "0", said)
            self.assertNotIn("물은 기간", reply, said)                     # none is held against it
        for said in ("어제 esx08 장애", "어제 하루 esx08 장애", "수요일 esx08 장애", "어제 말고 간밤 esx08 장애"):
            self.assertEqual(self.explained(said, rows)[0], "1", said)
        for behind in ("지금 알려줘", "지금 당장 알려줘", "지금 좀 보여주세요"):                    # it hurries
            with mock.patch.object(timewin, "now_ms", lambda: NOW):
                self.assertFalse(timewin.several_times(f"어제 esx08 장애 원인 {behind}"), behind)

    def test_midnight_sharp_is_the_next_day(self):
        last = alert("LAST", "CRITICAL", "ACTIVE", "2026-12-24T00:00")
        self.assertEqual([logs_service.began_in(last, at("2026-12-23T00:00"), at("2026-12-24T00:00"), to_now=now) for now in (False, True)], [False, True])
        rows = [alert("NEXT", "CRITICAL", "ACTIVE", "2026-12-24T00:00"), alert("THAT", "IMMEDIATE", "CANCELED", "2026-12-23T10:00")]
        self.assertIn("알림(Alert) THAT · ", self.cause("어제 esx08 장애 원인", rows))
        self.assertTrue(self.cause("어제 esx08 장애 원인", rows[:1]).startswith("물은 기간 12-23 00:00 ~ 12-24 00:00 KST 에 시작한 알림이 아님"))
        self.assertTrue(self.cause("오늘 esx08 장애 원인", rows[:1]).startswith("알림(Alert) NEXT"))
        self.assertTrue(self.cause("오늘 esx08 장애 원인", [alert("NOW", "CRITICAL", "ACTIVE", "2026-12-24T14:20")]).startswith("알림(Alert) NOW"))             # begun this very minute

    def test_a_day_that_ended_this_minute_is_over(self):
        """The clock is read once: read again after the period, it stood past the end of "오늘" as well."""
        midnight = at("2026-12-24T00:00")
        rows = [alert("LONG", "CRITICAL", "ACTIVE", self.LONG), alert("THEN", "CRITICAL", "CANCELED", "2026-12-23T10:00")]
        for said, want in (("어제", "THEN"), ("오늘", "LONG"), ("최근 24시간", "LONG")):
            ticks = iter(range(midnight + 5, midnight + 10_000))
            with mock.patch.object(T, "ALERTS", rows), mock.patch.object(timewin, "now_ms", lambda: next(ticks)), mock.patch.object(logs_service, "now_ms", lambda: next(ticks)):
                self.assertIn(f"알림(Alert) {want} · ", asyncio.run(T.service().incident(f"{said} esx08 장애 원인", name="esx08"))["reply"], said)

    def test_words_for_an_alert_still_open(self):
        for q in ("진행 중인 알림 원인", "미해결 알림", "아직 해결 안 된 알림", "해소되지 않은 알림", "계속 떠 있는 알림", "활성 알림", "열린 알림", "unresolved critical alerts", "open alerts", "복구 안 된 esx08 장애", "클리어 못 한 심각한 알림", "미조치 알림", "미처리 장애", "조치 전인 알림", "계속되는 장애", "지속되는 esx08 알림", "떠 있는 장애", "남아 있는 장애", "살아 있는 장애", "활성 장애", "유지되고 있는 esx08 장애", "진행되고 있는 이슈", "열려 있는 esx08 장애"):
            self.assertTrue(logs_service.STILL_OPEN.search(q), q)
        for q in ("Active Directory 장애 원인", "VKS 활성화 장애", "계속 재부팅된 원인", "점검 진행 중 난 장애", "마이그레이션 진행 중 발생한 장애", "openstack 장애", "비활성 NIC 알림", "활성 메모리 알림", "active edge 장애", "계속되는 재부팅 원인", "GPU 있는 호스트 장애", "켜져 있는 VM 장애", "꺼져 있는 esx08 장애", "조치 전 백업 장애", "안정화 작업 뒤 장애"):
            self.assertFalse(logs_service.STILL_OPEN.search(q), q)

    def cause(self, question, rows, name="esx08"):
        with mock.patch.object(T, "ALERTS", rows), mock.patch.object(timewin, "now_ms", lambda: NOW), mock.patch.object(logs_service, "now_ms", lambda: NOW):
            return asyncio.run(T.service().incident(question, name=name))["reply"]

    def test_what_stands_beside_the_one_explained(self):
        rows = [alert("PSU", "CRITICAL", "CANCELED", "2026-12-23T10:00"), alert("OLD", "CRITICAL", "ACTIVE", self.LONG), alert("LATER", "IMMEDIATE", "ACTIVE", self.TODAY), alert("OVER", "CRITICAL", "CANCELED", self.TODAY)]
        reply = self.cause("어제 esx08 장애 원인", rows)
        self.assertIn("그 밖에 지금 진행 중인 알림 2건(심각도 CRITICAL/IMMEDIATE, 최근 LATER, 시작 12-24 09:00).", reply)            # the latest, and none that is over
        with mock.patch.object(logs_service.LogsService, "_alerts", mock.AsyncMock(return_value=[rows[0], rows[3]])):          # whatever Operations sends
            self.assertNotIn("그 밖에", self.cause("어제 esx08 장애 원인", []))
        self.assertIn("물은 기간에 시작한 알림도 1건 있음: OVER · esx08.rainbow.lab · 12-24 09:00. 알림(Alert) OLD", self.cause("오늘 진행 중인 esx08 장애 원인", [rows[1], rows[3]]))

    def test_with_no_alert_the_words_not_applied_are_said_too(self):
        for said in ("야간", "월요일 화요일"):
            for rest, name in (("esx08 장애 원인", "esx08"), ("심각한 알림 원인", "")):
                self.assertTrue(self.cause(f"{said} {rest}", [], name).startswith(f"말한 때 중 '{said}' 은(는) "), (said, rest))

    def test_a_window_given_is_the_one_read(self):
        with mock.patch.object(timewin, "now_ms", lambda: NOW), mock.patch.object(logs_service, "now_ms", lambda: NOW):
            reply = asyncio.run(T.service().query("월요일 화요일 esx08 장애 원인", "esx08", window=(NOW - 3_600_000, NOW, "x")))["reply"]
        self.assertNotIn("적용하지 않음", reply)


class TestACauseInTheHoursSaid(unittest.TestCase):
    def ask(self, question, started, **more):
        alerts = [{"alertId": "a1", "alertDefinitionName": "Host has lost redundant uplinks", "alertLevel": "CRITICAL", "status": "ACTIVE", "resourceId": "h8", "startTimeUTC": at(started)}]
        with mock.patch.object(T, "ALERTS", alerts), mock.patch.object(timewin, "now_ms", lambda: NOW), mock.patch.object(logs_service, "now_ms", lambda: NOW):
            return asyncio.run(T.service(**more).incident(question, name="esx08"))["reply"]

    def test_an_alert_of_another_time_is_said_to_be_one(self):
        q = "어제 9시부터 18시까지 esx08 장애 원인"
        reply = self.ask(q, "2026-12-24T10:00")
        self.assertTrue(reply.startswith("물은 기간 12-23 09:00 ~ 12-23 18:00 KST 에 시작한 알림이 아님"), reply[:200])
        self.assertIn("12-24 09:00 ~ 12-24 10:30 KST (알림 1시간 전부터)", reply)

    def test_the_period_asked_is_read_where_the_start_of_an_old_alert_says_nothing(self):
        """An alert of 1 December, still active: the last hour was read, and the night asked for was gone without a word (159, 2026-12-25)."""
        reply = self.ask("esx08 어제 18시부터 9시까지 장애 원인 분석해줘", "2026-12-01T10:00")
        self.assertTrue(reply.startswith("물은 기간 12-23 18:00 ~ 12-24 09:00 KST 에 시작한 알림이 아님"), reply[:200])
        self.assertIn("그 시작 시점에서는 찾지 못해 물은 기간의 것을 읽음", reply)
        self.assertIn("12-23 18:00 ~ 12-24 09:00 KST (시작 시점(12-01 10:00) 로그에 0줄, 물은 기간)", reply)
        # A day said without hours as well; a week is not read in place of the last hour, and that is said.
        self.assertIn("12-23 00:00 ~ 12-24 00:00 KST (시작 시점", self.ask("어제 esx08 장애 원인", "2026-12-01T10:00"))
        reply = self.ask("지난 7일 esx08 장애 원인", "2026-12-01T10:00")
        self.assertIn("로그도 최근 1시간의 것임", reply)
        self.assertIn("12-24 13:20 ~ 12-24 14:20 KST", reply)

    def test_one_of_the_period_that_is_over_is_spoken_of(self):
        alerts = [{"alertId": f"a{n}", "alertDefinitionName": name, "alertLevel": "CRITICAL", "status": status, "resourceId": "h8", "startTimeUTC": at(started), "cancelTimeUTC": at(started) + 60_000}
                  for n, (name, status, started) in enumerate((("GPU is not responding", "ACTIVE", "2026-12-24T10:00"), ("Host uplink lost", "CANCELED", "2026-12-23T11:00")))]
        with mock.patch.object(T, "ALERTS", alerts), mock.patch.object(timewin, "now_ms", lambda: NOW), mock.patch.object(logs_service, "now_ms", lambda: NOW):
            reply = asyncio.run(T.service().incident("어제 esx08 장애 원인", name="esx08"))["reply"]
            other = asyncio.run(T.service().incident("그제 esx08 장애 원인", name="esx08"))["reply"]
        # The one of yesterday is the one asked about, over as it is; the one still open is named beside it.
        self.assertTrue(reply.startswith("알림(Alert) Host uplink lost"), reply[:200])
        self.assertIn(" 그 밖에 지금 진행 중인 알림 1건(심각도 CRITICAL/IMMEDIATE, 최근 GPU is not responding, 시작 12-24 10:00).", reply)
        self.assertIn("12-23 10:00 ~ 12-23 11:30 KST (알림 1시간 전부터)", reply)
        self.assertTrue(other.startswith("물은 기간 12-22 00:00 ~ 12-23 00:00 KST 에 시작한 알림이 아님"), other[:120])

    def test_an_object_with_no_logs_says_nothing_of_its_logs(self):
        kinds = mock.AsyncMock(return_value=("pool-a", "ResourcePool"))
        with mock.patch.object(logs_service.LogsService, "_kind_of", kinds):
            alerts = [{"alertId": "a1", "alertDefinitionName": "Pool is short of memory", "alertLevel": "CRITICAL", "status": "ACTIVE", "resourceId": "p1", "startTimeUTC": at("2026-12-24T10:00")}]
            with mock.patch.object(T, "ALERTS", alerts), mock.patch.object(timewin, "now_ms", lambda: NOW), mock.patch.object(logs_service, "now_ms", lambda: NOW):
                reply = asyncio.run(T.service().incident("어제 심각한 알림 원인"))["reply"]
        self.assertTrue(reply.startswith("물은 기간 12-23 00:00 ~ 12-24 00:00 KST 에 시작한 알림이 아님(started outside the period asked) -- 지금 진행 중이라 고른 것임. 알림(Alert) Pool"), reply[:220])
        self.assertIn("로그 분석 대상 밖", reply)

    def test_no_more_searches_than_without_a_period(self):
        """The gateway waits ten seconds for this answer: the period was read besides the last hour, one after another."""
        def searches(question):
            read = []
            real = logs_service.LogsService._lines

            async def lines(service, a, b, *rest, **more):
                read.append((a, b))
                return await real(service, a, b, *rest, **more)
            with mock.patch.object(logs_service.LogsService, "_lines", lines):
                self.ask(question, "2026-12-01T10:00")
            return read
        plain, night = searches("esx08 장애 원인"), searches("esx08 어제 18시부터 9시까지 장애 원인")
        self.assertEqual(len(night), len(plain))
        self.assertIn((at("2026-12-23T18:00"), at("2026-12-24T09:00")), night)
        # An end still to come is not searched for.
        self.assertEqual(searches("12월 24일 esx08 장애 원인")[-1], (at("2026-12-24T00:00"), NOW))

    def test_days_that_are_no_one_period_are_analysed_and_said(self):
        for q, said in (("월요일 화요일 esx08 장애 원인", "월요일 화요일"), ("월요일 9시와 화요일 9시 esx08 장애 원인", "월요일 9시와 화요일 9시"), ("2주 9시~18시 esx08 장애 원인", "2주 9시~18시")):
            self.assertTrue(self.ask(q, "2026-12-24T10:00").startswith(f"말한 때 중 '{said}' 은(는) 적용하지 않음(not applied). 알림(Alert) "), q)
            self.assertIn(f"'{said}' 은(는) 적용하지 않음(not applied)", ask(q, NOW), q)                      # logs_query, asked the same
        for reply in (self.ask("월요일 esx08 장애와 화요일 esx09 장애 원인", "2026-12-24T10:00"), ask("월요일 esx08 장애와 화요일 esx09 장애 원인", NOW)):
            self.assertNotIn("적용하지 않음", reply)                     # apart, and answered as before
        for q in ("내일 esx08 장애 원인", "어제 9시 EST esx08 장애 원인", "지난 7일 9시~18시 esx08 장애 원인", "월요일과 수요일 9시부터 18시까지 esx08 장애 원인"):
            self.assertIn("로그를 조회하지 않았음" if "지난" not in q else "지원하지 않음", self.ask(q, "2026-12-24T10:00"), q)

    def test_no_period_said_is_answered_as_before(self):
        for q in ("esx08 장애 원인", "최근 esx08 심각한 알림 원인", "지금 esx08 장애 원인"):
            reply = self.ask(q, "2026-12-01T10:00")
            self.assertTrue(reply.startswith("알림(Alert) "), (q, reply[:120]))
            self.assertIn("최근 1시간)", reply, q)

    def test_so_many_months_ago_is_the_months_for_a_cause_too(self):
        for word in ("장애", "에러"):
            reply = self.ask(f"한 달 전 esx08 {word} 원인", "2026-12-01T10:00")
            self.assertTrue(reply.startswith("알림(Alert) "), reply[:120])                 # started within the last month
        self.assertIn("물은 기간 11-24 14:20 ~ ", self.ask("한 달 전 esx08 장애 원인", "2026-11-01T10:00"))

    def test_the_words_not_applied_are_said(self):
        for q, word in (("야간 esx08 장애 원인", "'야간' 은(는) 거르지 않음"), ("업무 시간 esx08 장애 원인", "'업무 시간' 은(는) 거르지 않음"), ("월요일 재부팅 이후 esx08 장애 원인", "'월요일' 은(는) 읽지 못함"), ("업무 시간 외 esx08 장애 원인", "'업무 시간 외' 은(는) 거르지 않음")):
            reply = self.ask(q, "2026-12-24T10:00")
            self.assertTrue(reply.startswith(f"말한 때 중 {word}(not applied). 알림(Alert) "), (q, reply[:160]))

    def test_an_alert_in_the_hours_is_read_from_an_hour_before(self):
        """Its cause may be before the hours that were asked: an alert at 09:10, and the link went down at 08:50."""
        reply = self.ask("오늘 9시부터 12시까지 esx08 장애 원인", "2026-12-24T09:10")
        self.assertNotIn("시작한 알림이 아님", reply)
        self.assertIn("12-24 08:10 ~ 12-24 09:40 KST (알림 1시간 전부터)", reply)
        self.assertNotIn("시작한 알림이 아님", self.ask("esx08 장애 원인", "2026-12-24T10:00"))


if __name__ == "__main__":
    unittest.main()
