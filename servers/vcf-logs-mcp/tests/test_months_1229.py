"""A calendar month in a log question (159 sweep of 12-29, third round): "지난달 오류 로그" and "11월 오류 로그" were the last 24 hours, with no word of it.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_months_1229
"""
import time
import unittest

import test_sweep_1229 as S
from logs_mcp import timewin
from test_hours_of_a_day_1225 import at

DEC, JAN = at("2026-12-28T12:00"), at("2027-01-05T10:00")


def read(q, now=DEC):
    a, b, how = timewin.parse_window(q, now)
    return timewin.kst(a)[:16], timewin.kst(b)[:16], how


class TestTheMonth(unittest.TestCase):
    def test_a_whole_month(self):
        for q in ("지난달 오류 로그", "지난 달 esx08 로그", "저번달 에러", "전월 오류 로그", "11월 오류 로그", "지난달 vcenter 에러", "지난달에 esx08 오류", "last month error logs", "올해 11월 오류", "2026년 11월 오류 로그"):
            self.assertEqual(read(q), ("2026-11-01 00:00", "2026-12-01 00:00", "2026년 11월 한 달"), q)

    def test_the_month_that_is_running_ends_now(self):
        for q in ("이번 달 오류 로그", "12월 오류 로그", "이번달 에러 로그"):
            self.assertEqual(read(q), ("2026-12-01 00:00", "2026-12-28 12:00", "2026년 12월 1일부터 지금까지"), q)

    def test_in_january_it_is_last_years(self):
        for q in ("지난달 오류 로그", "12월 오류 로그", "작년 12월 오류 로그"):
            self.assertEqual(read(q, JAN), ("2026-12-01 00:00", "2027-01-01 00:00", "2026년 12월 한 달"), q)
        self.assertEqual(read("11월 오류 로그", JAN)[:2], ("2026-11-01 00:00", "2026-12-01 00:00"))
        self.assertEqual(read("이번 달 오류 로그", JAN)[:2], ("2027-01-01 00:00", "2027-01-05 10:00"))
        self.assertEqual(read("지난달 오류 로그", at("2027-01-01T00:00"))[:2], ("2026-12-01 00:00", "2027-01-01 00:00"))
        self.assertEqual(read("12월 오류 로그", at("2026-12-31T23:59"))[:2], ("2026-12-01 00:00", "2026-12-31 23:59"))
        self.assertEqual(read("2월 오류 로그", at("2028-03-31T09:00"))[:2], ("2028-02-01 00:00", "2028-03-01 00:00"))

    def test_what_is_no_whole_month_is_said_not_to_be_read(self):
        for q in ("지난달 말고 오류 로그", "지난달 빼고 오류", "지난달 대비 오류 로그", "지난달보다 많아진 오류", "11월 초 오류 로그", "11월 말 오류", "지난달 첫째 주 오류", "11월 31일 오류",
                  "내년 1월 오류", "다음 달 오류", "지지난달 오류", "재작년 12월 오류", "작년 오류 로그", "지난달 교체한 esx08 에러 로그"):
            a, b, how = read(q)
            self.assertEqual((a, b), ("2026-12-27 12:00", "2026-12-28 12:00"), q)
            self.assertRegex(how, r"^기본 24시간\(default\); '.+' 은\(는\) 읽지 못함", q)
        self.assertIn("'12월'", read("올해 12월 오류 로그", at("2026-11-10T09:00"))[2])

    def test_other_periods_are_as_they_were(self):
        for q, how in (("오류 로그", "기본 24시간(default)"), ("최근 한 달 오류", "지난 1달"), ("3개월 오류 로그", "지난 3개월"), ("11월 20일 오류 로그", "그날 하루"), ("11월 이후 오류 로그", "11월 이후"),
                       ("10월~11월 오류", "10월~11월"), ("10~11월 오류", "기본 24시간(default); '11월' 은(는) 읽지 못함(not read)"), ("오늘 오류 로그", "오늘 0시부터"), ("월요일 오류", "그날 하루"), ("esx11 월 로그", "기본 24시간(default)")):
            self.assertEqual(read(q)[2], how, q)

    def test_a_long_sentence_is_quick(self):
        for q in ("지난달" + " " * 1000 + "오류", "11월 " * 400, "지난달 " * 400 + "보다"):
            began = time.process_time()
            timewin.parse_window(q, DEC)
            self.assertLess(time.process_time() - began, 0.5)


class TestTheAnswer(unittest.TestCase):
    def test_the_first_line_says_what_was_read(self):
        self.assertIn("12-01 00:00 ~ 12-28 12:00 KST (2026년 12월 1일부터 지금까지)", S.reply("이번 달 오류 로그").split("\n")[0])
        self.assertIn("'작년' 은(는) 읽지 못함", S.reply("작년 오류 로그").split("\n")[0])

    def test_no_line_of_a_month_gone_by_may_be_its_age(self):
        first = S.reply("지난달 오류 로그").split("\n")[0]
        self.assertIn("11-01 00:00 ~ 12-01 00:00 KST (2026년 11월 한 달): 전체 0줄", first)
        self.assertIn("보관 기간이 지나 지워졌을 수도", first)
        self.assertNotIn("보관 기간", S.reply("지난주 오류 로그"))


if __name__ == "__main__":
    unittest.main()
