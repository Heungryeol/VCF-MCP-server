"""The fourth round of the 12-29 sweep: the host turned down shown alone, a date and a month read as a length, a holiday not read without a word
of it, and the hosts that send logs asked for and the errors analysed.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_sweep4_1229
"""
import re
import time
import unittest

import test_sweep_1229 as S
from logs_mcp import leftout, service, timewin
from test_hours_of_a_day_1225 import at
from test_months_1229 import DEC, JAN, read

NOT_READ = r"^기본 24시간\(default\); '.+' 은\(는\) 읽지 못함"


class TestTheHostTurnedDown(unittest.TestCase):
    def test_it_is_not_the_one_read(self):
        for q in ("esx08 빼고 하드웨어 오류 로그", "esx08 말고 하드웨어 오류", "esx08 제외하고 하드웨어 장애 로그 보여줘", "하드웨어 오류 로그 esx08 빼고", "esx08 빼고 공간 부족 로그", "esx08 빼고 크리스마스 에러 로그",
                  "esx08 빼고 추석 에러 로그", "esx08 빼고 지난달 20일 에러 로그", "esx08 빼고 11월 한 달 에러 로그"):
            self.assertEqual(leftout.left_out(q)[0], ("esx08",), q)
        for kw in ({}, {"name": "esx08"}):
            out = S.reply("esx08 빼고 하드웨어 오류 로그", **kw)
            self.assertTrue(out.startswith("로그(Logs) esx08 을(를) 뺀 전체 호스트"), out)
            self.assertNotIn("error eight", out)
            self.assertIn("MCE", out)

    def test_more_words_and_the_hosts_that_send(self):
        for q in ("esx08 빼고 전원 오류", "esx08 빼고 격리된 호스트", "esx08 빼고 고장난 디스크 로그", "로그 들어오는 호스트 esx08 빼고 몇 대", "esx08 빼고 로그 안 들어오는 호스트"):
            self.assertEqual(leftout.left_out(q)[0], ("esx08",), q)
        out = S.reply("로그 들어오는 호스트 esx08 빼고 몇 대")
        self.assertRegex(out, r"^esx08 은\(는\) 빼고 셈\(left out\)\. 로그가 들어온 호스트 \d+대")
        self.assertNotIn("| esx08", out)
        self.assertIn("| esx08", S.reply("로그 들어오는 호스트 몇 대"))
        self.assertIn("로그 수집 확인(Collection)", S.reply("esx08 빼고 로그 안 들어오는 호스트"))

    def test_other_sentences_keep_their_reading(self):
        for q in ("esx08 빼고 교체한 하드웨어 오류 로그", "esx08 은 제외 안 해도 돼", "esx08 외 두 대 오류", "esx08 빼고 안 켜진 호스트", "esx08 말고도 하드웨어 오류 로그", "esx08 제외하지 말고 하드웨어 오류 로그", "esx08 하드웨어 오류 로그"):
            self.assertEqual(leftout.left_out(q)[0], (), q)


class TestADayOfThatMonth(unittest.TestCase):
    def test_it_is_that_day(self):
        for q in ("지난달 20일 로그", "지난 달 20일 오류 로그", "저번달 20일 esx08 오류", "전월 20일 에러 로그 보여줘", "지난달 20일에 난 오류", "지난달 20일자 로그"):
            self.assertEqual(read(q), ("2026-11-20 00:00", "2026-11-21 00:00", "그날 하루"), q)
        self.assertEqual(read("이번 달 20일 오류 로그")[:2], ("2026-12-20 00:00", "2026-12-21 00:00"))
        self.assertEqual(read("지지난달 5일 오류 로그")[:2], ("2026-10-05 00:00", "2026-10-06 00:00"))
        self.assertEqual(read("지난달 20일 오류 로그", JAN)[:2], ("2026-12-20 00:00", "2026-12-21 00:00"))
        self.assertEqual(read("11월 18일부터 지난달 20일까지 오류")[:2], ("2026-11-18 00:00", "2026-11-21 00:00"))
        self.assertEqual(read("지난달 20일부터 25일까지 오류")[:2], ("2026-11-20 00:00", "2026-11-26 00:00"))
        self.assertEqual(read("지난달 20일 9시부터 12시까지 오류")[:2], read("11월 20일 9시부터 12시까지 오류")[:2])
        self.assertEqual(read("지난달 28일부터 이번 달 3일까지 오류")[:2], ("2026-11-28 00:00", "2026-12-04 00:00"))

    def test_a_day_that_is_not_there_or_to_come_is_said(self):
        for q in ("지난달 31일 오류 로그", "이번 달 30일 로그", "다음 달 5일 로그"):
            a, b, how = read(q)
            self.assertEqual((a, b), ("2026-12-27 12:00", "2026-12-28 12:00"), q)
            self.assertRegex(how, NOT_READ + ".*$", q)
            self.assertIn("일'", how, q)

    def test_a_day_turned_down_or_only_an_end_is_said(self):
        for q in ("지난달 20일 빼고 오류 로그", "지난달 20일 말고 21일 오류 로그", "지난달 20일 제외하고 오류", "11월 20일 빼고 오류 로그", "11월 20일 말고 11월 21일 오류", "지난달 20일 이전 오류", "지난달 20일까지 오류",
                  "지난달 20일 전 오류", "지난달 20일이랑 21일 오류", "지난달 20일 어제 오류 비교", "재작년 12월 25일 오류", "내년 1월 1일 오류"):
            a, b, how = read(q)
            self.assertEqual((a, b), ("2026-12-27 12:00", "2026-12-28 12:00"), q)
            self.assertRegex(how, NOT_READ, q)
        for q in ("지난달 20일 로그 말고 오류", "지난달 20일 것 말고 오류 로그", "지난달 20일 로그는 제외하고 오류", "지난달 20일 로그는 제외", "지난달 20일에 난 오류 빼고 로그", "지난달 20일이 아닌 날 오류", "지난달 20일 되기 전 오류",
                  "지난달 20일 다음날 오류", "지난달 20일 다음 날 오류", "지난달 20일 전후 오류", "크리스마스 전후 오류", "크리스마스 로그 말고 오류", "크리스마스 되기 전 오류"):
            a, b, how = read(q)
            self.assertEqual((a, b), ("2026-12-27 12:00", "2026-12-28 12:00"), q)
            self.assertRegex(how, NOT_READ, q)
        for q in ("지난달 20일 오류 로그", "지난달 20일 로그 전체", "지난달 20일 전체 오류 로그", "지난달 20일 이벤트", "지난달 20일 로그 esx08 빼고"):
            self.assertEqual(read(q)[:2], ("2026-11-20 00:00", "2026-11-21 00:00"), q)
        self.assertEqual(read("어제 말고 11월 20일 오류")[0], "2026-11-20 00:00")
        self.assertEqual(read("11월 20일 esx08 빼고 오류")[0], "2026-11-20 00:00")

    def test_only_an_end_of_a_date(self):
        for q in ("11월 20일 이전 오류 로그", "11월 20일까지 오류 로그", "11월 20일 전 오류", "11월 20일 전후 오류 로그", "11월 20일 되기 전 오류", "2026-11-20 이전 오류", "11월 20일 이전에 난 오류", "2026-11-20까지 오류", "2026-11-20이전 오류", "esx08 에서 11월 20일까지 난 오류", "vCenter 에서 난 11월 20일 이전 오류",
                  "esx08 에서 지난달 20일까지 오류", "배포부터 11월 20일까지 오류", "11월 20일 이전 하드웨어 오류"):
            a, b, how = read(q)
            self.assertEqual((a, b), ("2026-12-27 12:00", "2026-12-28 12:00"), q)
            self.assertRegex(how, NOT_READ, q)
        for q in ("11월 20일 오류 로그", "11월 20일 전체 오류", "11월 20일 전 호스트 오류", "11월 20일 이전 작업 오류", "2026-11-20 오류", "11월 20일 이전한 VM 오류", "11월 20일 이전된 VM 오류", "11월 20일 이전 완료 로그", "11월 20일 이전 실패 로그", "11월 20일 이전 vMotion 오류", "11월 20일 이전 중 오류"):
            self.assertEqual(read(q)[:2], ("2026-11-20 00:00", "2026-11-21 00:00"), q)
        self.assertEqual(read("11월 20일부터 11월 25일까지 오류")[:2], ("2026-11-20 00:00", "2026-11-26 00:00"))
        self.assertEqual(read("11월 20일에서 11월 25일까지 오류")[:2], ("2026-11-20 00:00", "2026-11-26 00:00"))
        self.assertEqual(read("11월 20일 9시까지 오류")[:2], ("2026-11-20 00:00", "2026-11-20 09:00"))

    def test_what_was_read_already_is_left(self):
        for q, a, b in (("11월 20일부터 이번 달 30일까지 오류", "2026-11-20 00:00", "2026-12-28 12:00"), ("지난달 20일부터 이번 달 3일까지 오류", "2026-11-20 00:00", "2026-12-04 00:00"), ("지난달 20일 이후 오류", "2026-11-20 00:00", "2026-12-28 12:00")):
            self.assertEqual(read(q)[:2], (a, b), q)
            self.assertEqual(timewin.dated(q, DEC), q)
        self.assertEqual(read("지난달 30일부터 오류", JAN)[:2], ("2026-12-30 00:00", "2027-01-05 10:00"))
        self.assertEqual(timewin.dated("지난달 20일 오류", JAN), "2026년 12월 20일 오류")

    def test_no_such_minute(self):
        for q in ("어제 9시 99분부터 지금까지 오류", "어제 9시부터 10시 75분까지 오류 로그", "9시 60분 오류 로그"):
            self.assertRegex(read(q)[2], NOT_READ, q)
            self.assertIn("기간을 읽지 못해 로그를 조회하지 않았음", S.reply(q), q)
        self.assertNotIn("읽지 못", read("어제 9시 59분 오류")[2])

    def test_a_length_is_as_it_was(self):
        for q in ("지난 20일 로그", "최근 20일 오류", "지난 20일간 오류 로그", "지난달 20일간 오류 로그", "지난달 20일 이상 난 오류", "20일 오류 로그"):
            self.assertEqual(timewin.dated(q, DEC), q)
        self.assertEqual(read("지난 20일 로그")[2], "지난 20일")


class TestAWholeMonth(unittest.TestCase):
    def test_one_month_beside_its_name_is_that_month(self):
        for q in ("11월 한 달 오류 로그", "11월 한달 에러", "11월 한 달간 오류 로그", "11월 한 달 동안 esx08 오류", "지난달 한 달 오류 로그", "지난 달 한 달 내내 오류 로그"):
            self.assertEqual(read(q), ("2026-11-01 00:00", "2026-12-01 00:00", "2026년 11월 한 달"), q)
        self.assertEqual(read("이번 달 한 달 오류 로그")[2], "2026년 12월 1일부터 지금까지")

    def test_a_length_of_a_month_is_as_it_was(self):
        for q in ("최근 한 달 오류", "지난 한 달 오류 로그", "11월 한 달 전 오류", "한 달 오류 로그", "11월 20일부터 한 달 오류"):
            self.assertEqual(timewin.dated(q, DEC), q)
        self.assertEqual(read("최근 한 달 오류")[2], "지난 1달")


class TestAHoliday(unittest.TestCase):
    def test_the_ones_with_a_date(self):
        for q, day in (("크리스마스 에러 로그", "2026-12-25"), ("크리스마스에 난 오류", "2026-12-25"), ("성탄절 오류 로그", "2026-12-25"), ("크리스마스 이브 에러 로그", "2026-12-24"), ("크리스마스날 esx08 오류", "2026-12-25"),
                       ("작년 크리스마스 오류 로그", "2025-12-25"), ("한글날 오류 로그", "2026-10-09"), ("신정 오류 로그", "2026-01-01"), ("christmas error logs", "2026-12-25")):
            a, _, how = read(q)
            self.assertEqual((a, how), (f"{day} 00:00", how if re.search(r"\((?:\d{4}년 )?\d+월 \d+일\) 하루$", how) else "?"), q)
        self.assertEqual(read("크리스마스 오류 로그", at("2026-12-10T09:00"))[0], "2025-12-25 00:00")
        self.assertEqual(read("크리스마스 이후 오류 로그"), ("2026-12-25 00:00", "2026-12-28 12:00", "크리스마스(12월 25일) 이후"))
        self.assertEqual(read("크리스마스 9시부터 12시까지 오류")[:2], read("12월 25일 9시부터 12시까지 오류")[:2])

    def test_its_year(self):
        for q in ("재작년 크리스마스 오류", "내년 크리스마스 오류", "내년 신정 오류", "다음 크리스마스 오류", "3년 전 크리스마스 오류", "25년 크리스마스 오류", "christmas 2025 errors", "크리스마스 2025 오류", "2025 christmas errors", "errors on christmas in 2025", "이번 신정 오류", "이번 추석 오류"):
            a, b, how = read(q)
            self.assertEqual((a, b), ("2026-12-27 12:00", "2026-12-28 12:00"), q)
            self.assertRegex(how, NOT_READ, q)
        self.assertRegex(read("이번 크리스마스 오류", at("2026-12-10T09:00"))[2], NOT_READ)
        for q, now, a, how in (("이번 크리스마스 오류", DEC, "2026-12-25", "크리스마스(12월 25일) 하루"), ("올해 크리스마스 오류", DEC, "2026-12-25", "크리스마스(12월 25일) 하루"), ("지난 크리스마스 오류", JAN, "2026-12-25", "크리스마스(2026년 12월 25일) 하루"),
                               ("작년 크리스마스 오류", DEC, "2025-12-25", "크리스마스(2025년 12월 25일) 하루"), ("2024년 크리스마스 오류", DEC, "2024-12-25", "크리스마스(2024년 12월 25일) 하루")):
            self.assertEqual((read(q, now)[0], read(q, now)[2]), (f"{a} 00:00", how), q)
        self.assertEqual(read("크리스마스부터 오류", JAN), ("2026-12-25 00:00", "2027-01-05 10:00", "크리스마스(2026년 12월 25일)부터"))

    def test_beside_it_and_up_to_it(self):
        for q in ("크리스마스 이전 오류", "크리스마스 전 오류", "크리스마스 하루 전 오류", "크리스마스 3일 전 오류", "크리스마스까지 오류", "크리스마스 말고 오류", "since christmas errors", "errors before christmas",
                  "크리스마스와 어제 오류 비교", "크리스마스랑 이브 오류"):
            a, b, how = read(q)
            self.assertEqual((a, b), ("2026-12-27 12:00", "2026-12-28 12:00"), q)
            self.assertRegex(how, NOT_READ, q)

    def test_the_time_that_is_left(self):
        for q, a, b, how in (("크리스마스 말고 어제 오류", "2026-12-27 00:00", "2026-12-28 00:00", "어제 하루"), ("크리스마스 빼고 오늘 오류", "2026-12-28 00:00", "2026-12-28 12:00", "오늘 0시부터"),
                             ("크리스마스 대비 오늘 오류", "2026-12-28 00:00", "2026-12-28 12:00", "오늘 0시부터; '크리스마스 대비' 은(는) 비교하지 않음"),
                             ("크리스마스 빼고 지난 7일 오류", "2026-12-21 12:00", "2026-12-28 12:00", "지난 7일; '크리스마스 빼고' 은(는) 적용하지 않음(not left out)")):
            self.assertEqual(read(q), (a, b, how), q)
        for q in ("작년 크리스마스 말고 11월 20일 오류", "크리스마스 말고 크리스마스 이브 오류", "크리스마스 말고 11월 20일 빼고 오류", "크리스마스 말고 esx08 오류"):
            self.assertRegex(read(q)[2], NOT_READ, q)

    def test_a_part_of_it_is_said_not_to_be_read(self):
        for q in ("크리스마스 밤 오류", "크리스마스 새벽 오류 로그", "지난달 20일 밤 오류"):
            self.assertRegex(read(q)[2], r"하루; '(?:밤|새벽)' 은\(는\) 몇 시인지 읽지 못함$", q)

    def test_the_tool_says_which_day(self):
        self.assertIn("12-25 00:00 ~ 12-26 00:00 KST (크리스마스(12월 25일) 하루)", S.reply("크리스마스 에러 로그").split("\n")[0])
        self.assertIn("(크리스마스(2025년 12월 25일) 하루)", S.reply("작년 크리스마스 에러 로그").split("\n")[0])
        self.assertIn("11-20 00:00 ~ 11-21 00:00 KST", S.reply("지난달 20일 에러 로그").split("\n")[0])

    def test_the_ones_without_are_said(self):
        for q in ("추석 오류 로그", "설날 오류 로그", "추석 연휴 오류 로그", "연휴 동안 오류 로그", "크리스마스 연휴 오류 로그", "크리스마스 빼고 오류 로그", "크리스마스 전날 오류", "부처님 오신 날 에러 로그"):
            a, b, how = read(q)
            self.assertEqual((a, b), ("2026-12-27 12:00", "2026-12-28 12:00"), q)
            self.assertRegex(how, NOT_READ, q)
        self.assertIn("'추석' 은(는) 읽지 못함", S.reply("추석 오류 로그").split("\n")[0])

    def test_what_is_no_day(self):
        for q in ("christmas-01 오류 로그", "'크리스마스' 문구가 있는 로그", "설정 오류 로그", "신정보시스템 오류 로그", "오류 로그", "명절선물 서버 오류", "NTP 설 오류"):
            self.assertEqual((timewin.dated(q, DEC), timewin.undated(q)), (q, ""), q)


class TestTheHostsThatSend(unittest.TestCase):
    def test_they_are_counted(self):
        for q in ("로그 들어오는 호스트 몇 대", "로그 들어오는 호스트 몇 대야?", "로그 보내는 호스트 몇 대?", "로그가 수집되는 호스트 수 알려줘", "로그 들어오고 있는 서버 목록", "로그 잘 들어오는 호스트 몇 대야?"):
            out = S.reply(q)
            self.assertRegex(out, r"^로그가 들어온 호스트 \d+대 \(ESXi 호스트 \d+대, 제품 장비 \d+대\)", q)
            self.assertIn("로그 수집 확인(Collection)", out)
            self.assertNotIn("오류 후보", out)

    def test_other_sentences_are_not_this(self):
        for q in ("로그 안 들어오는 호스트", "오류 로그 보내는 호스트", "로그 들어오는 호스트 확인 방법", "로그 가장 많이 보내는 호스트", "esx08 로그 들어오는지 확인", "로그 들어오는 호스트 원인", "로그 들어오는 호스트 빼고", "로그 보내는 호스트 추가해줘"):
            self.assertIsNone(service.SENDERS.fullmatch(q), q)
        for q in ("로그 들어오는 호스트 원인", "로그 들어오는 호스트 왜 줄었어?", "로그 보내는 호스트 추가해줘"):
            self.assertNotIn("로그가 들어온 호스트", S.reply(q), q)


class TestLongSentences(unittest.TestCase):
    def test_they_are_quick(self):
        for q in ("지난달 " * 60, "지난달" + " " * 1000 + "20일", "크리스마스 " * 400, "11월 한 달 " * 400, "로그 " * 400 + "호스트", "로그" + " " * 1000 + "들어오는", "연휴 " * 90):
            began = time.process_time()
            timewin.parse_window(q, DEC), service.SENDERS.fullmatch(q), leftout.left_out(q)
            self.assertLess(time.process_time() - began, 0.5, q[:20])


if __name__ == "__main__":
    unittest.main()
