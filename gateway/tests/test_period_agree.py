"""One question about a period names one window in Operations, Logs and vCenter.

The three read it with their own code (a product server imports no other product), and the copies drifted: "지난주 말고 이번 주"
was this week in two of them and seven days in the logs, so alerts and logs set side by side were of different days
(2026-12-22). The products' own tests hold each reading; this one holds them to each other.

Here and not in a product's tests, because only the gateway's have all the products on the path (_checkout).

Run with:  cd gateway/tests && python -m unittest test_period_agree
"""
from __future__ import annotations

import ast
import asyncio
import datetime as dt
import os
import re
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402 - this checkout's sources first (#659 G-33)

from brcm_mcp import incident, infra, issues   # noqa: E402,F401 - this order: issues alone is a circular import
from brcm_mcp import charts                     # noqa: E402
from logs_mcp import timewin, weekuntil         # noqa: E402
from product_mcp import timeofday               # noqa: E402
from product_mcp.tools import ToolService       # noqa: E402
from vcenter_mcp import vim_client              # noqa: E402

KST = dt.timezone(dt.timedelta(hours=9))
# The hours a calendar turns at: a day that ended minutes ago, a week with no day in it yet, a year. The products' clocks are set, never
# read: this file failed or passed by the hour it ran at.
INSTANTS = tuple(dt.datetime.fromisoformat(t).replace(tzinfo=KST) for t in
                 ("2026-12-23T14:00", "2026-12-23T00:20", "2026-12-23T01:00", "2026-12-21T00:10", "2027-01-01T00:10"))


def set_clock(now: dt.datetime) -> None:
    """The windows the sentences name at `now`."""
    global NOW, TODAY, MONDAY, LAST_MONDAY, YESTERDAY, BEFORE, LAST, THIS, OPEN, SEVEN, WINDOWS
    NOW, TODAY = now, now.replace(hour=0, minute=0)
    MONDAY = TODAY - dt.timedelta(days=TODAY.weekday())
    LAST_MONDAY = MONDAY - dt.timedelta(days=7)
    YESTERDAY, BEFORE = TODAY - dt.timedelta(days=1), TODAY - dt.timedelta(days=2)
    LAST, THIS, OPEN = (LAST_MONDAY, MONDAY), (MONDAY, NOW), (LAST_MONDAY, NOW)
    SEVEN = (NOW - dt.timedelta(days=7), NOW)
    WINDOWS = (("지난주 {}", LAST), ("지난 주 {}", LAST), ("저번 주 {}", LAST), ("{} last week", LAST), ("last week's {}", LAST), ("in the last week's {}", LAST),
               ("이번 주 말고 지난주 {}", LAST), ("이번 주가 아니라 지난주 {}", LAST),
               ("이번 주 {}", THIS), ("금주 {}", THIS), ("{} this week", THIS), ("지난주 말고 이번 주 {}", THIS),
               ("지난주가 아니라 이번주 {}", THIS), ("지난주가 아닌 이번 주 {}", THIS),
               ("지난주부터 {}", OPEN), ("{} since last week", OPEN), ("지난주와 이번 주 {}", OPEN), ("지난주 아니면 이번 주 {}", OPEN),
               ("지난 7일 {}", SEVEN), ("최근 일주일 {}", SEVEN), ("{} in the last week", SEVEN), ("{} over the last week", SEVEN),
               ("{} in the past week", SEVEN), ("지난 한 주 {}", SEVEN), ("지난 1주일 {}", SEVEN),
               ("이번 주 금요일까지 보고할 오늘 {}", (TODAY, NOW)), ("이번 주 금요일까지 조치할 어제 {}", (YESTERDAY, TODAY)),
           ("이번 주 금요일까지 보고할 지난 24시간 {}", (NOW - dt.timedelta(hours=24), NOW)), ("이번 주 금요일까지 보고할 지난주 {}", LAST),
           ("그저께부터 어제까지 {}", (YESTERDAY - dt.timedelta(days=1), TODAY)), ("이틀 전부터 {}", (NOW - dt.timedelta(days=2), NOW)),
           ("이번 주 어제까지 말고 오늘 {}", (TODAY, NOW)), ("이틀 전부터 오늘까지 말고 어제 {}", (YESTERDAY, TODAY)), ("3일 전부터 어제 {}", (TODAY - dt.timedelta(days=3), TODAY)), ("3일 전 9시부터 어제까지 말고 오늘 {}", (TODAY, NOW)),
           ("2주 전부터 어제까지 빼고 오늘 {}", (TODAY, NOW)), ("사흘 전부터 어제까지 말고 {}", (TODAY - dt.timedelta(days=3), TODAY)), ("지난주 수요일까지 말고 어제 {}", (YESTERDAY, TODAY)), ("월요일부터 화요일까지 빼고 오늘 {}", (TODAY, NOW)),
           ("지난주 월요일부터 금요일까지 말고 {}", (LAST_MONDAY, LAST_MONDAY + dt.timedelta(days=5))), ("그저께부터 금일까지 {}", (BEFORE, NOW)), ("어제부터 금일까지 {}", (YESTERDAY, NOW)), ("이번 주 월요일부터 {}", THIS),
           ("지난주 대비 {}", SEVEN), ("지지난주 {}", SEVEN), ("지난주 말고 {}", SEVEN),
               ("어제가 아니라 오늘 {}", (TODAY, NOW)), ("어제 말고 오늘 {}", (TODAY, NOW)), ("어제가 아닌 오늘 {}", (TODAY, NOW)),
               ("오늘이 아니라 어제 {}", (YESTERDAY, TODAY)), ("오늘 말고 어제 {}", (YESTERDAY, TODAY)),
               ("어제 아니면 오늘 {}", (YESTERDAY, NOW)), ("오늘 아니면 어제 {}", (YESTERDAY, NOW)),
               ("그제 말고 어제 {}", (YESTERDAY, TODAY)), ("그저께가 아니라 어제 {}", (YESTERDAY, TODAY)), ("그제 말고 오늘 {}", (TODAY, NOW)),
               ("어제부터 오늘까지 {}", (YESTERDAY, NOW)), ("어제부터 지금까지 {}", (YESTERDAY, NOW)), ("어제부터 {}", (YESTERDAY, NOW)),
               ("어제 이후 {}", (YESTERDAY, NOW)), ("{} since yesterday", (YESTERDAY, NOW)), ("{} from yesterday until now", (YESTERDAY, NOW)),
               ("{} from yesterday to today", (YESTERDAY, NOW)), ("{} from yesterday", (YESTERDAY, TODAY)), ("{} from yesterday onwards", (YESTERDAY, NOW)),
           ("{} from yesterday on", (YESTERDAY, NOW)), ("{} starting from yesterday", (YESTERDAY, NOW)),
           ("2일 전부터 그제까지 {}", (BEFORE, YESTERDAY)),
               ("3일 전부터 어제까지 {}", (TODAY - dt.timedelta(days=3), TODAY)), ("사흘 전부터 어제까지 {}", (TODAY - dt.timedelta(days=3), TODAY)),
               ("5일 전부터 그제까지 {}", (TODAY - dt.timedelta(days=5), YESTERDAY)),
               ("3일 전부터 {}", (NOW - dt.timedelta(days=3), NOW)), ("3일 전부터 지금까지 {}", (NOW - dt.timedelta(days=3), NOW)),
               ("어제와 오늘 {}", (YESTERDAY, NOW)), ("어제 오늘 {}", (YESTERDAY, NOW)), ("어제~오늘 {}", (YESTERDAY, NOW)),
               ("그제 {}", (BEFORE, YESTERDAY)), ("그저께 {}", (BEFORE, YESTERDAY)), ("어제 말고 그제 {}", (BEFORE, YESTERDAY)),
               ("그제부터 {}", (BEFORE, NOW)), ("그저께부터 오늘까지 {}", (BEFORE, NOW)), ("그제와 어제 {}", (BEFORE, TODAY)),
               ("이틀 전부터 {}", (NOW - dt.timedelta(days=2), NOW)), ("사흘 전부터 {}", (NOW - dt.timedelta(days=3), NOW)),
               ("지난 이틀 동안 {}", (NOW - dt.timedelta(days=2), NOW)), ("지난 사흘 동안 {}", (NOW - dt.timedelta(days=3), NOW)),
               ("최근 나흘 동안 {}", (NOW - dt.timedelta(days=4), NOW)), ("최근 이틀에 5번 {}", (NOW - dt.timedelta(days=2), NOW)),
               ("일주일에 한 번 {}", SEVEN), ("오늘 {}", (TODAY, NOW)), ("어제 {}", (YESTERDAY, TODAY)), ("지난 30분 {}", (NOW - dt.timedelta(minutes=30), NOW)))


set_clock(INSTANTS[0])


def ms(when: dt.datetime) -> int:
    return int(when.timestamp() * 1000)


def operations(text: str):
    span = ToolService._parse_time_range(object.__new__(ToolService), text.format("알림"), now_ms=ms(NOW))
    return span and tuple(span)


def logs(text: str):
    return timewin.parse_window(text.format("에러 로그"), now=ms(NOW))[:2]


def vcenter(text: str):
    with mock.patch.object(vim_client, "_local_now", lambda: NOW):
        hours, span, _said = vim_client.login_window(text.format("로그인 실패"))
    start, end = span or (NOW - dt.timedelta(hours=hours), NOW)
    return ms(start), ms(end)


class TestOneWindow(unittest.TestCase):

    def test_these_are_this_checkouts_products(self):
        for module in (timewin, vim_client, sys.modules[ToolService.__module__]):
            self.assertTrue(os.path.abspath(module.__file__).startswith(_checkout.ROOT + os.sep), module.__file__)

    def setUp(self):
        self.addCleanup(set_clock, INSTANTS[0])

    def one_window(self, text, windows):
        for product, (start, end) in zip((operations, logs, vcenter), windows):
            with self.subTest(text, product=product.__name__, now=str(NOW)):
                got = product(text)
                self.assertEqual(got[0], ms(start))
                # vCenter's filter takes both ends in, so its closed windows stop a millisecond short.
                self.assertIn(ms(end) - got[1], (0, 1))

    def test_every_period_is_one_window(self):
        for now in INSTANTS:
            set_clock(now)
            for text, window in WINDOWS:
                self.one_window(text, (window,) * 3)

    def test_a_week_with_its_end_said(self):
        for now in INSTANTS:
            set_clock(now)

            def of(monday, first, last):
                return monday + dt.timedelta(days=first), min(monday + dt.timedelta(days=last + 1), NOW)
            rows = [("지난주부터 어제까지 {}", (LAST_MONDAY, TODAY)), ("지난주부터 그제까지 {}", (LAST_MONDAY, YESTERDAY)),
                    ("지난주부터 이번 주까지 {}", (LAST_MONDAY, NOW)), ("지난주 월요일부터 {}", (LAST_MONDAY, NOW)), ("이번 주 월요일부터 {}", (MONDAY, NOW)),
                    ("이번 주 일요일까지 {}", (MONDAY, NOW)), ("이번 주 월요일부터 오늘까지 {}", (MONDAY, NOW)), ("지난주 금요일부터 이번 주 월요일까지 {}", of(LAST_MONDAY, 4, 7))]
            for i, first in enumerate("월화수목금토일"):
                rows.append((f"지난주부터 이번 주 {first}요일까지 {{}}", of(LAST_MONDAY, 0, 7 + i)))
                rows.append((f"지난주 {first}요일까지 {{}}", of(LAST_MONDAY, 0, i)))
                rows.append((f"이번 주 {first}요일까지 {{}}", of(MONDAY, 0, i)))
                for j, last in enumerate("월화수목금토일"):
                    if i != j:
                        rows.append((f"지난주 {first}요일부터 {last}요일까지 {{}}", of(LAST_MONDAY, i, j if j > i else j + 7)))
                        rows.append((f"지난주 {first}요일~{last}요일 {{}}", of(LAST_MONDAY, i, j if j > i else j + 7)))
                        rows.append((f"지난주 {first}요일에서 {last}요일까지 {{}}", of(LAST_MONDAY, i, j if j > i else j + 7)))
                        start = TODAY - dt.timedelta(days=(TODAY.weekday() - i) % 7)
                        end = start + dt.timedelta(days=(j - i) % 7 + 1)
                        if end <= TODAY + dt.timedelta(days=1):            # over, or today: the week meant is the nearest one
                            rows.append((f"{first}요일부터 {last}요일까지 {{}}", (start, min(end, NOW))))
            for text, window in rows:
                self.one_window(text, (window,) * 3)

    def deadlines(self):
        """(the week or weekdays said, their window or None when the end is not read, whether that end is today or still to come)."""
        day, wd = dt.timedelta(days=1), TODAY.weekday()
        for i, first in enumerate("월화수목금토일"):
            yield f"지난주 {first}요일까지", (LAST_MONDAY, LAST_MONDAY + (i + 1) * day), False
            yield f"이번 주 {first}요일까지", (MONDAY, min(MONDAY + (i + 1) * day, NOW)), i >= wd
            for j, last in enumerate("월화수목금토일"):
                if i == j:
                    continue
                length = ((j - i) % 7 + 1) * day
                start = LAST_MONDAY + i * day
                yield f"지난주 {first}요일부터 {last}요일까지", (start, min(start + length, NOW)), False
                start = TODAY - ((wd - i) % 7) * day                       # the nearest stretch begun
                yield f"{first}요일부터 {last}요일까지", (start, min(start + length, NOW)) if start + length <= TODAY + day else None, start + length > TODAY

    def test_a_due_date_is_the_period_once_its_end_is_over(self):
        """"이번 주 금요일까지 보고할 오늘 …" asks of today; "오늘 보고할 지난주 수요일까지 …" of last week, for a report today (QA, third round).
        Every week and weekday x every other period x before or after x the end over, today, to come x three products."""
        cells = 0
        for text in ("2026-12-21T14:00", "2026-12-23T14:00", "2026-12-25T14:00", "2026-12-27T14:00"):          # Monday, Wednesday, Friday, Sunday
            set_clock(dt.datetime.fromisoformat(text).replace(tzinfo=KST))
            others = (("오늘", (TODAY, NOW)), ("어제", (YESTERDAY, TODAY)), ("지난 24시간", (NOW - dt.timedelta(hours=24), NOW)),
                      ("지난 3일", (NOW - dt.timedelta(days=3), NOW)))
            for week, window, due in self.deadlines():
                rows = [(week, window)] + [(shape.format(a, b), said if due else window) for b, said in others
                                           for shape, a in (("{0} 보고할 {1}", week), ("{1} 보고할 {0}", week))]
                for sentence, want in rows:
                    cells += 1
                    if want is None:
                        self.assertIsNone(operations(sentence + " {}"), sentence)
                        self.assertIn("의 끝은 읽지 못함", timewin.parse_window(sentence + " 에러 로그", now=ms(NOW))[2], sentence)
                        with mock.patch.object(vim_client, "_local_now", lambda: NOW):
                            self.assertIn("읽지 못함", vim_client.login_window(sentence + " 로그인 실패")[2], sentence)
                    else:
                        self.one_window(sentence + " {}", (want,) * 3)
        self.assertEqual(cells, 4 * 9 * (7 + 7 + 42 + 42))
        set_clock(INSTANTS[0])
        for sentence, want in (("오늘 회의용 지난주 금요일까지 {}", (LAST_MONDAY, LAST_MONDAY + dt.timedelta(days=5))),
                               ("지난주 수요일까지 3일간 {}", (LAST_MONDAY, LAST_MONDAY + dt.timedelta(days=3))),
                               ("월요일부터 금요일까지 휴가인데 어제 {}", (YESTERDAY, TODAY)), ("이번 주 어제까지 보고할 오늘 {}", (MONDAY, TODAY)),
                               ("이번 주 오늘까지 보고할 어제 {}", (YESTERDAY, TODAY))):
            self.one_window(sentence, (want,) * 3)

    def test_an_end_not_read_is_said(self):
        """Operations asks back; the other two answer over a window of their own and say what they did not read."""
        for text in ("사흘 전부터 이번 주 화요일까지", "어제 패치 이후 이번 주 수요일까지", "지난 금요일 ~ 이번 주 화요일까지", "패치 후 ~ 이번 주 화요일까지", "지난주 수요일 저녁부터 이번 주 화요일까지"):
            with self.subTest(text):                                    # the start before it is not Monday, and was dropped with no word
                self.assertIsNone(operations(text + " {}"))
                self.assertIn("까지' 의 끝은 읽지 못함", timewin.parse_window(text + " 에러 로그", now=ms(NOW))[2])
                with mock.patch.object(vim_client, "_local_now", lambda: NOW):
                    self.assertIn("읽지 못함", vim_client.login_window(text + " 로그인 실패")[2])
        for text in ("지난주부터 수요일까지", "지난주 월요일부터 월요일까지", "월요일부터 금요일 18시까지", "수요일부터 금요일까지"):
            with self.subTest(text):
                self.assertIsNone(operations(text + " {}"))
                self.assertIn(f"'{text}' 의 끝은 읽지 못함", timewin.parse_window(text + " 에러 로그", now=ms(NOW))[2])
                with mock.patch.object(vim_client, "_local_now", lambda: NOW):
                    self.assertIn("읽지 못함", vim_client.login_window(text + " 로그인 실패")[2])

    def test_the_four_copies_are_one_file(self):
        copies = set()
        for module in (timewin, vim_client, sys.modules[ToolService.__module__], issues):
            with open(os.path.join(os.path.dirname(module.__file__), "weekuntil.py"), "rb") as f:
                copies.add(f.read())
        self.assertEqual(len(copies), 1)

    # Day x shape, so that a cell nobody thought of is found here and not by a user. What a product reads otherwise is in WHY.
    BACK = {"오늘": 0, "어제": 1, "그제": 2, "그저께": 2}
    # vCenter's event reads take whole days; its first line says the time was not read.
    WHY = {"half": "vCenter: the whole day, and says so",
           "clock": "Operations: from that hour to now (a value's onset); Logs: an hour either side (lines around it); vCenter: the whole day, and says so",
           "since": "vCenter: from that day's midnight, and says so", "until": "vCenter: the whole day, and says so"}

    def cells(self):
        """(sentence, Operations, Logs, vCenter, reason or None) for every cell."""
        hour = dt.timedelta(hours=1)

        def day(back):
            return TODAY - dt.timedelta(days=back)

        def whole(far, near):
            return day(far), min(day(near) + 24 * hour, NOW)
        for name, back in self.BACK.items():
            one = whole(back, back)
            since = (day(back), NOW)
            for shape, want in (("{} {{}}", one), ("{}부터 {{}}", since), ("{}부터 지금까지 {{}}", since), ("{} 이후 {{}}", since), ("{}까지 {{}}", one)):
                yield (shape.format(name), want, want, want, None)
            for half, a in (("오전", 0), ("오후", 12)):
                want = day(back) + a * hour, min(day(back) + (a + 12) * hour, NOW)
                if want[0] >= NOW:
                    want = one                                              # an afternoon still to come: the day so far
                yield (f"{name} {half} {{}}", want, want, one, "half" if want != one else None)
            for said, h in (("9시", 9), ("오전 10시", 10), ("오후 1시", 13)):
                at = day(back) + h * hour
                if at >= NOW:
                    continue                                                # still to come: test_an_hour_still_to_come
                yield (f"{name} {said} {{}}", (at, NOW), (at - hour, at + hour), one, "clock")
                yield (f"{name} {said}부터 {{}}", (at, NOW), (at, NOW), since, "since")
                yield (f"{name} {said}까지 {{}}", (day(back), at), (day(back), at), one, "until")
            for other, second in self.BACK.items():
                if second == back:
                    continue
                both, kept = whole(max(back, second), min(back, second)), whole(second, second)
                last = ord(name[-1]) - 0xAC00
                josa, ga = ("과", "이") if last % 28 else ("와", "가")
                for join in (f"{josa} ", " ", ", ", "~", "하고 ", " 아니면 "):
                    yield (f"{name}{join}{other} {{}}", both, both, both, None)
                for join in (" 말고 ", f"{ga} 아니라 ", f"{ga} 아닌 "):
                    yield (f"{name}{join}{other} {{}}", kept, kept, kept, None)
                if back > second:
                    yield (f"{name}부터 {other}까지 {{}}", both, both, both, None)

    def test_every_day_in_every_shape(self):
        self.assertEqual(len(list(self.cells())), 4 * 16 + 10 * 9 + 5)
        for now in INSTANTS:
            set_clock(now)
            self.every_cell(list(self.cells()))

    def every_cell(self, cells):
        for text, *wants, why in cells:
            self.assertEqual(why is None, wants[0] == wants[1] == wants[2], text)          # a difference has its reason
            self.assertIn(why, (None, *self.WHY))
            self.one_window(text, wants)
            if why:
                with mock.patch.object(vim_client, "_local_now", lambda: NOW):
                    self.assertIn("요청한 시각 범위는 읽지 못함", vim_client.login_window(text.format("로그인 실패"))[2], text)

    def test_an_hour_still_to_come(self):
        """Operations has no window and its answer says so; Logs reads the hour as said, and its answer that it has not come."""
        set_clock(INSTANTS[1])
        self.assertIsNone(operations("오늘 9시 {}"))
        self.assertGreater(logs("오늘 9시 {}")[0], ms(NOW))

    def test_so_many_days_ago_until_a_day(self):
        """Every count x every end. "3일 전부터 오늘까지" was today since midnight in one, "닷새 전부터 그저께까지" that one day in two."""
        day = dt.timedelta(days=1)
        for now in INSTANTS:
            set_clock(now)
            for said, n in (("이틀", 2), ("2일", 2), ("사흘", 3), ("3일", 3), ("나흘", 4), ("닷새", 5), ("엿새", 6), ("6일", 6), ("일주일", 7)):
                for end in ("오늘까지", "금일까지", "오늘 저녁까지"):
                    self.one_window(f"{said} 전부터 {end} {{}}", ((NOW - n * day, NOW),) * 3)
                for end, back in (("어제까지", 1), ("어제 저녁까지", 1), ("그저께까지", 2), ("그제까지", 2)):
                    self.one_window(f"{said} 전부터 {end} {{}}", ((TODAY - n * day, TODAY - (back - 1) * day),) * 3)

    # What is said at either side -> hours from that day's midnight (start, end); None: no hour, the whole day is read and the word said back.
    TIMES = {"": None, "9시": (9, 9), "오후 3시": (15, 15), "저녁 7시": (19, 19), "9시 30분": (9.5, 9.5), "13:30": (13.5, 13.5), "오전": (0, 12), "오후": (12, 24), "저녁": None, "새벽": None}

    def test_so_long_ago_in_every_shape(self):
        """Start x its time x end x its time, in Operations and Logs (vCenter reads whole days: test_a_range_is_never_cut_without_a_word)."""
        hour, day, cells = dt.timedelta(hours=1), dt.timedelta(days=1), 0
        for now in INSTANTS[:1] + (dt.datetime(2026, 12, 21, 21, 40, tzinfo=KST),):
            set_clock(now)
            for count, n in (("하루", 1), ("이틀", 2), ("3일", 3), ("닷새", 5), ("일주일", 7), ("1주", 7), ("2주", 14), ("두 주", 14), ("보름", 15), ("한 달", 30), ("2개월", 60)):
                for a, a_hours in self.TIMES.items():
                    ends = [("", "", 0, None), ("지금", "", 0, None)] + [(day_said, b, back, b_hours) for day_said, back in (("오늘", 0), ("금일", 0), ("어제", 1), ("그저께", 2))
                                                                        for b, b_hours in self.TIMES.items()]
                    for day_said, b, back, b_hours in ends:
                        text = f"{count} 전 {a}".strip() + "부터" + (" " + f"{day_said} {b}".strip() + "까지" if day_said else "")
                        rolling = not (a or b_hours or back)             # "오늘 저녁까지" is to now, and the evening is said not to be read
                        start = NOW - n * day if rolling else TODAY - n * day + (a_hours[0] if a_hours else 0) * hour
                        stop = TODAY - back * day + (b_hours[1] if b_hours else 24) * hour if b or back else NOW
                        if start >= min(stop, NOW):
                            continue                                    # an end before the start
                        cells += 1
                        for product in (operations, logs):
                            with self.subTest(text, product=product.__name__, now=str(now)):
                                self.assertEqual(product(text + " {}"), (ms(start), ms(min(stop, NOW))))
                        unread = [w for w in (a, b) if w in ("저녁", "새벽")]
                        how = timewin.parse_window(text + " 에러 로그", now=ms(NOW))[2]
                        self.assertEqual("몇 시인지 읽지 못함" in how, bool(unread), (text, how))
                        self.assertTrue(all(w in how for w in unread), (text, how))
        self.assertGreater(cells, 7000)
        five = (ms(NOW - dt.timedelta(days=5)), ms(NOW))
        self.assertEqual((operations("닷새 전부터 어제 오늘 {}"), logs("닷새 전부터 어제 오늘 {}")), (five, five))              # yesterday is not its end

    def points(self):
        """(how a start or an end is said, its first moment, its end as an end): Wednesday 2026-12-23 14:00."""
        d = lambda n, h=0: TODAY - dt.timedelta(days=n) + dt.timedelta(hours=h)
        starts = (("월요일", d(2)), ("금요일", d(5)), ("12월 1일", d(22)), ("12월 20일", d(3)), ("2026-12-20", d(3)), ("지난달", d(52)), ("11월", d(52)), ("이번 달", d(22)),
                  ("지난달 25일", d(28)), ("5일 전", d(5)), ("닷새 전", d(5)), ("2주 전", d(14)))
        ends = (("어제", d(1)), ("그저께", d(2)), ("오늘", d(0)), ("지금", d(0)), ("2일 전", d(2)), ("이틀 전", d(2)))
        return starts, ends

    def test_any_start_to_any_end(self):
        """Start x its time x joint x end x its time, in Operations and Logs. vCenter reads days and says what it did not read."""
        cells = 0
        starts, ends = self.points()
        at = {"": None, "9시": 9, "오후 3시": 15, "저녁": None, "자정": 0}
        for a, begin in starts:
            for a_time, a_hour in list(at.items())[:1 if a.endswith(("달", "월")) else None]:          # a month has no hour
                for joint in ("부터 {}까지", "~{}", "에서 {}까지"):
                    for b, day in ends:
                        for b_time, b_hour in (("", None),) if b == "지금" else (("", None), ("18시", 18), ("저녁", None)):
                            if a.endswith("전") and not b.endswith("전"):
                                continue                                    # since_ago: test_so_long_ago_in_every_shape
                            end = min(NOW, day + (dt.timedelta(days=1) if b_hour is None else dt.timedelta(hours=b_hour)))
                            text = f"{a} {a_time}".strip() + joint.format(f"{b} {b_time}".strip()) + " {}"
                            want = (begin + dt.timedelta(hours=a_hour or 0), end)
                            for product in (operations, logs):
                                cells += 1
                                self.assertEqual(product(text), tuple(map(ms, want)), (product.__name__, text))
                            how = timewin.parse_window(text.format("에러 로그"), now=ms(NOW))[2]
                            self.assertEqual("몇 시인지 읽지 못함" in how, "저녁" in text, (text, how))
        self.assertEqual(cells, 2 * 3 * (6 * 5 * 16 + 3 * 16 + 3 * 5 * 6))

    def test_a_start_up_to_now(self):
        for a, begin in self.points()[0]:
            if not a.endswith("전"):
                for text in (f"{a}부터 {{}}", f"{a} 이후 {{}}", f"{{}} {a}부터"):
                    for product in (operations, logs):
                        self.assertEqual(product(text), (ms(begin), ms(NOW)), (product.__name__, text))
        for name, back in zip("월화수목금토일", (2, 1, 0, 6, 5, 4, 3)):               # the nearest one begun, today on its own day
            self.assertEqual(operations(f"{name}요일부터 {{}}"), (ms(TODAY - dt.timedelta(days=back)), ms(NOW)), name)
            self.assertEqual(logs(f"{name}요일부터 {{}}"), (ms(TODAY - dt.timedelta(days=back)), ms(NOW)), name)

    def test_an_end_with_no_month(self):
        for joint in ("부터 {}일까지", "~{}일"):
            for (month, day), last, end in (((12, 20), 22, TODAY), ((12, 20), 25, NOW), ((12, 1), 22, TODAY), ((11, 28), 3, dt.datetime(2026, 12, 4, tzinfo=KST))):
                text = f"{month}월 {day}일" + joint.format(last) + " esx08 {}"
                want = (ms(dt.datetime(2026, month, day, tzinfo=KST)), ms(end))
                self.assertEqual((operations(text), logs(text)), (want, want), text)

    def test_months(self):
        for text, first, last in (("10월부터 11월까지 {}", 10, 12), ("9월부터 지난달까지 {}", 9, 12), ("10월부터 11월 5일까지 {}", 10, None)):
            want = (ms(dt.datetime(2026, first, 1, tzinfo=KST)), ms(dt.datetime(2026, last, 1, tzinfo=KST) if last else dt.datetime(2026, 11, 6, tzinfo=KST)))
            self.assertEqual((operations(text), logs(text)), (want, want), text)

    def test_a_stretch_turned_down(self):
        for text in ("월요일부터 어제까지", "12월 1일부터 어제까지", "5일 전부터 3일 전까지", "지난달부터 어제까지"):
            for no in ("말고", "빼고", "가 아니라"):
                self.one_window(f"{text} {no} 오늘 {{}}", ((TODAY, NOW),) * 3)

    def test_a_start_on_its_own_weekday(self):
        """"월요일부터 어제까지" on a Monday began a week ago; over the new year "12월 30일" is last year's."""
        self.addCleanup(set_clock, INSTANTS[0])
        for now, text, days, end in (("2026-12-21T10:00", "월요일부터 어제까지 {}", 7, 0), ("2026-12-21T10:00", "월요일부터 {}", 0, None), ("2026-12-21T10:00", "지난 월요일부터 {}", 7, None), ("2027-01-02T10:00", "12월 30일부터 어제까지 {}", 3, 0),
                                     ("2027-01-02T10:00", "수요일부터 {}", 3, None), ("2027-01-02T10:00", "지난달 30일부터 {}", 3, None), ("2027-01-02T10:00", "2026-12-30부터 {}", 3, None),
                                     ("2027-01-02T10:00", "지난달부터 어제까지 {}", 32, 0), ("2027-01-02T10:00", "12월부터 어제까지 {}", 32, 0)):
            set_clock(dt.datetime.fromisoformat(now).replace(tzinfo=KST))
            want = (ms(TODAY - dt.timedelta(days=days)), ms(NOW if end is None else TODAY))
            self.assertEqual((operations(text), logs(text)), (want, want), (now, text))

    def test_two_lengths_are_not_added_up(self):
        ago = lambda **k: ms(NOW - dt.timedelta(**k))
        for text, want in (("5시간 전부터 2시간 전까지 {}", (ago(hours=5), ago(hours=2))), ("5일 전부터 2시간 전까지 {}", (ago(days=5), ago(hours=2))),
                           ("2시간 전부터 30분 전까지 {}", (ago(hours=2), ago(minutes=30))), ("어제부터 2시간 전까지 {}", (ms(YESTERDAY), ago(hours=2)))):
            self.assertEqual((operations(text), logs(text)), (want, want), text)
        for text in ("3일 전부터 5일 전까지", "2시간 전부터 5시간 전까지"):                       # an end before its start
            self.assertIsNone(operations(text + " {}"))
            start, end, how = timewin.parse_window(text + " 에러 로그", now=ms(NOW))
            self.assertEqual((end - start, f"'{text}' 의 끝은 읽지 못함" in how), (24 * 3_600_000, True), how)

    def test_what_is_beside_a_start_is_left_as_it_was(self):
        """A length after it, a day of every week, another period: not these stretches."""
        for text in ("월요일부터 3일간", "12월 1일부터 1주일", "월요일부터 18시까지", "매주 월요일부터", "지난 7일 월요일부터", "월요일부터 쓰던 esx08 어제", "작년 12월 1일부터 어제까지", "지난주 대비 월요일부터", "지지난주 월요일부터", "다음 주 월요일부터", "평일 월요일부터 어제까지"):
            self.assertIsNone(weekuntil.points(text + " 알림", NOW), text)

    def test_a_due_time_is_no_period(self):
        """When it is due x what is to be done x the period asked of x before or after, in three products."""
        cells = 0
        others = (("어제", (YESTERDAY, TODAY)), ("지난 7일", SEVEN), ("지난주", LAST), ("지난 24시간", (NOW - dt.timedelta(hours=24), NOW)), ("3일 전부터 어제까지", (TODAY - dt.timedelta(days=3), TODAY)))
        whens = ("금요일", "월요일", "다음 주 월요일", "오늘", "오늘 18시", "오늘 오후 5시", "내일", "내일 오전", "내일 오전 10시", "모레", "12월 25일", "이번 달 말", "이번 주 금요일", "18시")
        shapes = [when + "까지 " + task for when in whens for task in ("보고할", "볼", "제출할", "낼", "공유해야 하는", "팀장님께 보고할", "보고하려는데")]
        shapes += [when + task for when in ("오늘 오후 5시", "오후 5시", "내일", "금요일", "오늘") for task in (" 보고용", " 회의인데", " 회의 자료", " 팀 회의가 있어", " 발표 전에 볼")]
        for due in shapes:
            for other, want in others:
                for text in (f"{due} {other} {{}}", f"{other} {{}} {due} 것"):
                    if text.endswith("것") and due.startswith("이번 주"):
                        continue                                            # test_a_due_date_is_the_period_once_its_end_is_over
                    cells += 1
                    self.one_window(text, (want,) * 3)
        self.assertGreater(cells, 1_000)

    def test_a_due_time_alone_or_no_due_time(self):
        for text in ("금요일까지 {}", "오늘 18시까지 {}", "어제부터 오늘까지 볼 {}", "오늘까지 보고된 어제 {}", "어제 오후 5시 회의인데 어제 {}", "오늘까지 이틀 동안 {}", "금요일까지 보고할 {}"):
            said = text.format("알림")
            self.assertEqual(weekuntil.without_deadline(said, NOW), said)

    def test_a_due_time_beside_a_word_for_now(self):
        """Logs read "최근" as the last hour until the week it is due in was read for it (review of #1185)."""
        for due in ("이번 주 금요일까지 보고할", "금요일까지 볼", "오늘 18시까지 보고할", "오후 5시 회의인데"):
            for word in ("최근", "지금"):
                self.assertIsNone(operations(f"{due} {word} {{}}"), due)
                self.assertEqual(logs(f"{due} {word} {{}}"), (ms(NOW - dt.timedelta(hours=1)), ms(NOW)), due)

    def test_days_with_their_hours(self):
        """"월요일 9시부터 수요일 18시까지" was Monday alone in Operations and 9 to 18 of today in Logs (review of #1190)."""
        hour = dt.timedelta(hours=1)
        set_clock(dt.datetime(2026, 12, 24, 13, tzinfo=KST))                                     # a Thursday
        day = {name: MONDAY + dt.timedelta(days=i) for i, name in enumerate("월화수목")}
        friday = MONDAY - dt.timedelta(days=3)
        for text, window in (("월요일 9시부터 수요일 18시까지 {}", (day["월"] + 9 * hour, day["수"] + 18 * hour)),
                             ("지난주 월요일 9시부터 수요일 18시까지 {}", (LAST_MONDAY + 9 * hour, LAST_MONDAY + dt.timedelta(days=2) + 18 * hour)),
                             ("지난주 금요일 18시부터 월요일 9시까지 {}", (friday + 18 * hour, MONDAY + 9 * hour)),
                             ("어제 22시부터 오늘 6시까지 {}", (YESTERDAY + 22 * hour, TODAY + 6 * hour)),
                             ("12/20 9시~12/22 18시 {}", (MONDAY - 15 * hour, day["화"] + 18 * hour)),
                             ("이번 주 월요일 9시부터 금요일 18시까지 {}", (MONDAY + 9 * hour, NOW)), ("어제 9시부터 오늘 18시까지 {}", (YESTERDAY + 9 * hour, NOW)),
                             ("월요일 9시부터 18시까지 {}", (MONDAY + 9 * hour, MONDAY + 18 * hour)), ("어제 9시~18시 {}", (YESTERDAY + 9 * hour, YESTERDAY + 18 * hour)),
                             ("12/20 9시부터 18시까지 {}", (MONDAY - 15 * hour, MONDAY - 6 * hour)), ("월 9시부터 수 18시까지 {}", (MONDAY + 9 * hour, day["수"] + 18 * hour)),
                             ("Monday 9am to Wednesday 6pm {}", (MONDAY + 9 * hour, day["수"] + 18 * hour)), ("yesterday 9am to 6pm {}", (YESTERDAY + 9 * hour, YESTERDAY + 18 * hour)),
                             ("지난주 금요일 18시부터 {}", (friday + 18 * hour, NOW)), ("월요일부터 수요일까지 {}", (MONDAY, TODAY))):
            self.one_window(text, (window,) * 3)

    def test_hours_with_no_day_said(self):
        """The nearest ones past, in Operations and in Logs, whatever the clock; hours of each day are of no one day in either (2026-12-25)."""
        from logs_mcp import timewin
        from product_mcp import timeofday
        for clock in ((0, 15), (8, 59), (9, 1), (23, 50)):
            set_clock(dt.datetime(2026, 12, 24, *clock, tzinfo=KST))
            for hours in ("9시부터 18시까지", "22시부터 6시까지", "9~18시", "09:00~18:00", "오후 2시부터 4시까지", "밤 11시부터 새벽 2시까지", "0시부터 6시까지"):
                with self.subTest(hours, clock=clock):
                    self.assertIsNotNone(timeofday.nearest_hours(f"{hours} 알림", ms(NOW)))
                    self.assertEqual(operations(f"{hours} {{}}"), logs(f"{hours} {{}}"))
            for said in ("매일 9시부터 18시까지", "지난 7일 9시부터 18시까지", "지난주 9시부터 18시까지", "이번 주 9~18시", "지난달 9시~18시", "11월 9시부터 18시까지", "올해 9시부터 18시까지", "평일 9시부터 18시까지"):
                with self.subTest(said, clock=clock):
                    self.assertTrue(timeofday.each_days_hours(f"{said} 알림"))
                    self.assertEqual(timewin.unread_stretch(f"{said} 에러 로그", ms(NOW))[1], True)

    def test_business_hours(self):
        """Of one day they are that day's 09-18 in both; of none or of many neither reads a stretch (code review of 9587c046)."""
        set_clock(dt.datetime(2026, 12, 24, 14, 20, tzinfo=KST))
        ops = object.__new__(ToolService)                # reading a period needs no Operations behind it
        for said, day in (("어제", 23), ("월요일", 21), ("12월 21일", 21), ("12/21", 21), ("사흘 전", 21), ("3일 전", 21), ("일주일 전", 17), ("오늘 말고 어제", 23), ("지난주 월요일", 14), ("어제 말고 오늘", 24)):
            with self.subTest(said), mock.patch("time.time", return_value=NOW.timestamp()):
                want = (ms(dt.datetime(2026, 12, day, 9, tzinfo=KST)), min(ms(dt.datetime(2026, 12, day, 18, tzinfo=KST)), ms(NOW)))
                asked = ops._business_day(f"{said} 업무 시간 알림")
                self.assertEqual(ops._parse_time_range(asked[0], ms(NOW)), want)
                self.assertEqual(timewin.unread_stretch(f"{said} 업무 시간 에러 로그", ms(NOW)), ("", False))
                start, end, _how = timewin.parse_window(f"{said} 업무 시간 에러 로그", ms(NOW))
                self.assertEqual((start, min(end, ms(NOW))), want)
        for said in ("", "지난 7일", "지난주", "월요일부터 수요일까지", "어제랑 오늘"):
            with self.subTest(said), mock.patch("time.time", return_value=NOW.timestamp()):
                self.assertIsNone(ops._business_day(f"{said} 업무 시간 알림"))
                self.assertTrue(timewin.unread_stretch(f"{said} 업무 시간 에러 로그", ms(NOW))[1])

    # (the hours said, their begin and end as (day back, hour), asked at 14:20)
    OF_A_NIGHT = (("18시부터 9시까지", (1, 18), (0, 9)), ("17시~9시", (1, 17), (0, 9)), ("19:00~08:00", (1, 19), (0, 8)),
                  ("22시부터 6시까지", (1, 22), (0, 6)), ("밤 11시부터 새벽 2시까지", (1, 23), (0, 2)), ("오후 6시부터 9시까지", (1, 18), (1, 21)),
                  ("18시부터 12시까지", (1, 18), (0, 0)), ("18:00~12:00", (1, 18), (0, 0)), ("22시부터 12시까지", (1, 22), (0, 0)), ("밤 10시부터 12시까지", (1, 22), (0, 0)), ("오후 10시부터 밤 12시까지", (1, 22), (0, 0)), ("저녁 7시부터 아침 8시까지", (1, 19), (0, 8)),
                  ("저녁 6시부터 아침 9시까지", (1, 18), (0, 9)), ("오후 6시부터 아침 9시까지", (1, 18), (0, 9)), ("18시부터 다음 날 9시까지", (1, 18), (0, 9)), ("18시부터 익일 12시까지", (1, 18), (0, 12)), ("18시부터 오전 12시까지", (1, 18), (0, 0)))
    OF_A_DAY = (("9시부터 6시까지", 9, 18), ("12시부터 6시까지", 12, 18), ("오후 2시부터 4시까지", 14, 16), ("낮 2시부터 4시까지", 14, 16), ("아침 9시부터 저녁 6시까지", 9, 18), ("9시부터 12시까지", 9, 12), ("13시부터 17시까지", 13, 17))

    def read(self, said, ops):
        """(Operations' window, Logs' window) as each server reads the sentence it is given."""
        with mock.patch("time.time", return_value=NOW.timestamp()):
            begin, end, _how = timewin.parse_window(f"{said} 에러 로그", ms(NOW))
            self.assertEqual(timewin.unread_stretch(f"{said} 에러 로그", ms(NOW)), ("", False), said)
            return ops._parse_time_range(timeofday.as_read(f"{said} 알림"), ms(NOW)), (begin, end)

    def test_the_next_day_is_of_the_day_said(self):
        """"그제 9시부터 다음 날 18시까지": Logs stopped at 18:00 of the same day and Operations ran up to now (2026-12-25)."""
        set_clock(dt.datetime(2026, 12, 24, 14, 20, tzinfo=KST))
        ops = object.__new__(ToolService)
        at = lambda day, hour, minute=0: dt.datetime(2026, 12, day, hour, minute, tzinfo=KST)
        for said, begin, end in (("그제 9시부터 다음 날 18시까지", at(22, 9), at(23, 18)), ("그제 9시부터 익일 9시까지", at(22, 9), at(23, 9)), ("그제 18시부터 다음 날 20시까지", at(22, 18), at(23, 20)),
                                 ("이틀 전 오전 9시부터 다음 날 오후 6시까지", at(22, 9), at(23, 18)), ("사흘 전 9:30~다음 날 18:30", at(21, 9, 30), at(22, 18, 30)), ("3일 전 9시부터 이튿날 18시까지", at(21, 9), at(22, 18)),
                                 ("월요일 9시부터 다음 날 18시까지", at(21, 9), at(22, 18)), ("지난 월요일 9시부터 다음 날 18시까지", at(21, 9), at(22, 18)), ("목요일 9시부터 다음 날 18시까지", at(17, 9), at(18, 18)),
                                 ("12월 21일 9시부터 다음 날 18시까지", at(21, 9), at(22, 18)), ("2026년 11월 30일 9시부터 다음 날 18시까지", dt.datetime(2026, 11, 30, 9, tzinfo=KST), at(1, 18)),
                                 ("12월 31일 9시부터 다음 날 18시까지", dt.datetime(2025, 12, 31, 9, tzinfo=KST), dt.datetime(2026, 1, 1, 18, tzinfo=KST))):
            with self.subTest(said):
                self.assertEqual(self.read(said, ops), ((ms(begin), ms(end)),) * 2)
                if "2026년" not in said:
                    self.assertEqual(issues.period_of(f"{said} 주요 이슈 정리해줘"), said)
                    self.assertEqual(timewin.parse_window(issues.logs_request(said), ms(NOW))[:2], (ms(begin), ms(end)))
        logs = {"how": "그 시간대", "window": "12-23 18:00 ~ 12-24 09:00"}
        self.assertEqual(issues.period_read("18시부터 다음 날 9시까지", logs), logs["window"])                    # which day's hours: the window says it
        self.assertEqual(issues.period_read("그제 18시부터 다음 날 9시까지", dict(logs, how="그제 18시부터 오전 9시까지")), "그제 18시부터 다음 날 9시까지")
        self.assertEqual(timewin._next_day_dated("hostd 월요일 9시부터 다음 날 18시까지", NOW), "hostd 12월 21일 9시부터 12월 22일 18시까지")
        # Of another week, of no calendar day, or two events on two days: not made a stretch.
        for said in ("지난주 월요일 9시부터 다음 날 18시까지", "2025년 11월 31일 9시부터 다음 날 18시까지", "월요일 9시 배포, 다음 날 18시 장애"):
            for product in (timeofday, timewin):
                with self.subTest(said, product=product.__name__):
                    self.assertEqual(product._next_day_dated(said, NOW), said)

    def pressed(self, said, now):
        """(the window Logs reads for the sentence, the one it reads for the pattern chip under that answer, the chip's period)."""
        clock = type("Clock", (dt.datetime,), {"now": classmethod(lambda cls, tz=None: cls.fromtimestamp(now.timestamp(), tz))})
        with mock.patch("time.time", return_value=now.timestamp()), mock.patch.object(issues._dt, "datetime", clock):
            sentence = f"{said} 에러 로그"
            begin, end, how = timewin.parse_window(sentence, ms(now))
            answer = issues.read_logs_fleet({"reply": f"로그(Logs) 전체 호스트(all hosts) {timewin.kst(begin, True)} ~ {timewin.kst(end, True)} KST ({how}): 전체 7줄 중 오류 후보 6줄, 알려진 패턴 4종."})
            shown = issues.period_read(issues.period_of(sentence), answer)
            chip = charts.logs_pattern_charts(shown, [{"pattern": n, "severity": "ERROR", "count": 3, "span": "", "hosts": "esx08"} for n in ("p", "q")])[-1].followup
            self.assertIn("로그 패턴 원형 그래프로 그려줘", chip)
            tool, request = charts.base_question(chip, ("logs_query",))
            self.assertEqual(tool, "logs_query")
            again = timewin.parse_window(request, ms(now))[:2]
            return (begin, end), again, shown

    def test_a_pressed_chip_draws_the_window_of_its_answer(self):
        """"어제 9시부터 2시간 에러 로그" had the chip "어제 9시부터 2시 로그 패턴 …", and pressing it drew nine to two (159, 2026-12-26)."""
        days = ("어제", "오늘", "그제", "그저께", "어젯밤", "간밤", "12월 21일", "2026-12-21")
        lengths = ("9시부터 2시간", "9시부터 2시간 동안", "9시부터 30분간", "9:30부터 30분 동안", "9시 30분부터 1시간 동안", "9시 반부터 두 시간 동안", "9시에서 90분간", "9시부터 1시간 30분 동안", "9시부터 2시간 발생한", "9시부터 2시간 vobd")
        whole = [f"{day} {long}" for day in days for long in lengths]
        others = ("어제", "지난 7일", "최근 24시간", "어제 9시", "어제 9시부터", "어제 9시부터 18시까지", "그제 9시부터 다음 날 18시까지", "18시부터 9시까지", "오늘 9시부터 지금까지", "어제 9시부터 1시간 간격", "어제 9시부터 2시간마다", "월요일", "월요일 9시",
                  "월요일 24시까지", "지난주 수요일", "이틀 전 9시부터 18시까지", "월요일 9시부터 2시간", "이틀 전 9시부터 2시간", "9시부터 2시간", "3개월 전", "한 달 전", "엿새 전", "어제 오전", "어제 업무 시간", "어제 24시까지", "어제 오후 2~4시", "12월 21일", "2026-12-21", "Monday", "간밤")
        for now in (dt.datetime(2026, 12, 24, 14, 20, tzinfo=KST), dt.datetime(2026, 12, 26, 11, 40, tzinfo=KST)):
            for said in whole + list(others):
                with self.subTest(said, now=str(now)):
                    asked, again, shown = self.pressed(said, now)
                    self.assertEqual(again, asked, shown)
                    if said in whole and (said[:2] not in ("12", "20") or "9:30" not in said):          # of a date with "9:30" Logs reads the whole day, and says so
                        self.assertTrue(said.startswith(shown) and re.search(r"(?:시간|분|간|동안|반)$", shown), shown)

    def test_one_rule_for_a_length_in_three_places(self):
        """Operations and Logs read it with the same pattern; the gateway cuts the phrase out by one of its own and asks Logs whether it is a length."""
        lengths = {"2시간": 120, "2시간 동안": 120, "1시간 30분 동안": 90, "한 시간 반 동안": 90, "30분간": 30, "30분": 30, "2시간 발생한": 120, "2시간 vobd": 120, "2시간 이내": 120, "90분 심각한": 90, "30분 esx08": 30}
        none = ("5분 데이터로", "1시간 데이터로", "1시간 롤업으로", "2시간마다", "1시간 간격", "30분 간격", "5분 단위", "5분 주기", "2시간 이상 이어진", "2시간에 한 번 나는", "2시간대", "1시간 평균", "1시간 이동 평균으로", "1시간 30분 간격", "30분 CPU")
        for long, minutes in [*lengths.items(), *((n, 0) for n in none)]:
            tail = f"{long} 에러 로그"
            self.assertEqual((timeofday.length_from(f"부터 {tail}"), timewin.length_from(f"부터 {tail}")), (minutes * 60_000,) * 2, long)
            period = issues.period_of(f"어제 9시부터 {tail} 주요 이슈")
            self.assertEqual(timewin.length_from(f"부터 {period.partition('부터')[2]} 로그"), minutes * 60_000, (long, period))
            if not minutes:
                self.assertEqual(period, "어제 9시부터", long)
        # Another year, another day beside it or a word that leaves it out: not taken alone.
        for said in ("작년 12월 21일 9시부터 2시간", "어제 9시부터 2시간 빼고", "어제 9시부터 2시간 제외하고", "크리스마스 다음 어제 9시부터 2시간"):
            self.assertNotIn("2시간", issues.period_of(f"{said} 주요 이슈 정리해줘"), said)

    def test_a_period_logs_reads_as_said_keeps_its_words(self):
        for said in ("지난주", "지난 7일", "어제", "어제 9시부터 18시까지", "어제 9시부터 2시간"):
            self.assertEqual(self.pressed(said, dt.datetime(2026, 12, 24, 14, 20, tzinfo=KST))[2], said)

    def test_a_length_is_never_named_over_other_hours(self):
        """Logs reads the last two hours for "월요일 9시부터 2시간": the chip says so, not "월요일 9시부터 2시간"."""
        now = dt.datetime(2026, 12, 24, 14, 20, tzinfo=KST)
        self.assertEqual(self.pressed("월요일 9시부터 2시간", now)[2], "지난 2시간")
        self.assertEqual(self.pressed("이틀 전 9시부터 2시간", now)[2], "이틀 전 9시부터")
        self.assertEqual(self.pressed("12월 21일 9:30부터 30분간", now)[2], "12-21 00:00 ~ 12-22 00:00")
        # The chip's sentence alone ("어제 9시부터 1시간 오류 로그 보여줘") is a length; the one asked is of points an hour apart.
        for asked in ("어제 9시부터 1시간 데이터로 로그 패턴 차트 그려줘", "어제 9시부터 5분 롤업으로 주요 이슈 정리해줘"):
            self.assertEqual(issues.period_of(asked), "어제 9시부터", asked)
        self.assertEqual(issues.period_of("어제 9시부터 30분 주요 이슈 정리해줘"), "어제 9시부터 30분")
        # An interval, or how long something lasted, is no length; it is not the end of the stretch either.
        for asked in ("어제 9시부터 2시간마다 에러 로그", "어제 9시부터 2시간 이상 에러 로그", "어제 9시부터 1시간 30분 간격 에러 로그", "어제 9시부터 2시간 간격 에러 로그", "어제 9시부터 30분 단위 에러 로그"):
            self.assertEqual(issues.period_of(asked), "어제 9시부터", asked)

    def test_the_next_day_beside_another_time_is_not_taken_alone(self):
        """A part of the sentence was cut out and another night answered (sentence QA of 679a0864)."""
        for said in ("12/21 18시부터 다음 날 9시까지", "작년 12월 21일 18시부터 다음 날 9시까지", "지지난주 월요일 18시부터 다음 날 9시까지", "매일 18시부터 다음 날 9시까지", "평일 18시부터 다음 날 9시까지",
                     "지난 7일 18시부터 다음 날 9시까지", "내일 18시부터 다음 날 9시까지", "18시부터 다음 날 9시까지 빼고", "어제 18시부터 다음 날 9시까지 제외하고", "18시부터 다음 날 9시까지는 말고", "열흘 전 18시부터 다음 날 9시까지", "일주일 전 18시부터 다음 날 9시까지", "2주 전 18시부터 다음 날 9시까지",
                     "2025년 12월 21일 18시부터 다음 날 9시까지", "지난달 18시부터 다음 날 9시까지", "한 달 전 18시부터 다음 날 9시까지",
                     "크리스마스 18시부터 다음 날 9시까지", "월말 18시부터 다음 날 9시까지", "Monday 18시부터 다음 날 9시까지", "연휴 첫날 18시부터 다음 날 9시까지", "12.21 18시부터 다음 날 9시까지", "21일 18시부터 다음 날 9시까지",
                     "18시부터 다음 날 9시까지 12/21", "18시부터 다음 날 9시까지 사흘 치"):
            self.assertNotIn("다음 날", issues.period_of(f"{said} 주요 이슈 정리해줘"), said)
        for said in ("오늘 18시부터 다음 날 9시까지", "어젯밤 18시부터 다음 날 9시까지"):
            self.assertEqual(issues.period_of(f"{said} 주요 이슈 정리해줘"), said)
            for beside in ("esx08", "esx08의", "ks-mgmt-01", "VCF 9", "10.0.0.1"):
                self.assertEqual(issues.period_of(f"{said} {beside} 주요 이슈"), said, beside)
                self.assertEqual(issues.period_of(f"{beside} {said} 주요 이슈") if beside != "VCF 9" else said, said, beside)
        for before in ("그럼", "그러면", "이번에는", "이번에", "그"):
            self.assertEqual(issues.period_of(f"{before} 18시부터 다음 날 9시까지 주요 이슈"), "18시부터 다음 날 9시까지", before)
        self.assertEqual(issues.period_of("어제 9시부터 2시간 주요 이슈 정리해줘"), "어제 9시부터 2시간")
        self.assertEqual(issues.period_of("당직 중인데 18시부터 다음 날 9시까지 주요 이슈"), "18시부터 다음 날 9시까지")
        self.assertIn("'ks-sddc9-mgr 어제 18시부터 9시까지 주요 이슈 정리해줘'", issues.night_begun("18시부터 9시까지", {"window": "12-25 18:00 ~ 12-25 18:17", "how": "그 시간대; 끝은 아직 오지 않아 지금까지만 읽음"}, "ks-sddc9-mgr"))
        # The name reaches the line through run_one, which only names the infrastructure in the title.
        async def call(tool, args):
            return {"status": "ok", "ok": True, "reply": "로그(Logs) 전체 호스트(all hosts) 12-25 18:00 ~ 12-25 18:17 KST (그 시간대; 끝은 아직 오지 않아 지금까지만 읽음): 전체 0줄 중 오류 후보 0줄" if tool == "logs_query" else ""}
        reply = asyncio.run(issues.run_one(mock.Mock(shown="ks-sddc9-mgr"), call, {"logs": True, "ops": True, "vcenter": True}, "ks-sddc9-mgr 18시부터 9시까지 주요 이슈 정리해줘"))["reply"]
        self.assertIn("'ks-sddc9-mgr 어제 18시부터 9시까지 주요 이슈 정리해줘'", reply)
        line = issues.night_begun("18시부터 다음 날 9시까지", {"window": "12-25 18:00 ~ 12-25 18:17", "how": "그 시간대; 끝은 아직 오지 않아 지금까지만 읽음"})
        self.assertIn("'어제 18시부터 다음 날 9시까지 주요 이슈 정리해줘'", line)

    def test_a_word_of_many_pieces_is_read_in_no_time(self):
        """"해줘해줘…요잉" took a minute: each word could be cut in two ways, and all the ways were tried."""
        for product in (timeofday, timewin):
            for piece in ("해줘", "가상머신", "하루치", "주세요해", "12 ", "1시 ", "12", "지난 "):
                started = time.process_time()
                product.other_words(product.without_periods("월요일 알림 " + piece * 200 + "요잉"))
                self.assertLess(time.process_time() - started, 1, (product.__name__, piece))

    def test_koreas_own_offset_is_no_shift(self):
        """"UTC+09:00" was read nine hours away in Operations, and "GMT+09:00" with it (2026-12-25)."""
        set_clock(dt.datetime(2026, 12, 24, 14, 20, tzinfo=KST))
        ops = object.__new__(ToolService)
        want = tuple(ms(dt.datetime(2026, 12, 23, hour, tzinfo=KST)) for hour in (9, 10))
        for zone in ("UTC+9", "UTC+09:00", "GMT+09:00", "UTC+0900", "GMT+9"):
            with self.subTest(zone):
                self.assertEqual(self.read(f"어제 9시~10시 {zone}", ops), (want,) * 2)

    def test_hours_that_begin_this_minute_are_yesterdays(self):
        """Nothing of them is past yet: Logs read a stretch of no length."""
        ops, now = object.__new__(ToolService), dt.datetime(2026, 12, 24, 14, tzinfo=KST)
        with mock.patch("time.time", return_value=now.timestamp()):
            want = tuple(ms(dt.datetime(2026, 12, 23, hour, tzinfo=KST)) for hour in (14, 16))
            self.assertEqual(timewin.parse_window("14시부터 16시까지 에러 로그", ms(now))[:2], want)
            self.assertEqual(ops._parse_time_range(timeofday.as_read("14시부터 16시까지 알림"), ms(now)), want)

    def test_the_clocks_said_are_the_hours_outside_business(self):
        """"업무 외 시간(20시~8시)" is those clocks in both; Logs asked it back while Operations read it (2026-12-25)."""
        set_clock(dt.datetime(2026, 12, 24, 14, 20, tzinfo=KST))
        ops = object.__new__(ToolService)
        at = lambda day, hour: ms(dt.datetime(2026, 12, day, hour, tzinfo=KST))
        for said, begin, end in (("업무 외 시간(20시~8시)", at(23, 20), at(24, 8)), ("비업무 시간 18시~9시", at(23, 18), at(24, 9)), ("어제 업무 시간 외 18시부터 9시까지", at(23, 18), at(24, 9)),
                                 ("월요일 업무 외 시간(20시~8시)", at(21, 20), at(22, 8)), ("이틀 전 비업무 시간인 18시~9시", at(22, 18), at(23, 9))):
            with self.subTest(said):
                self.assertEqual(self.read(said, ops), ((begin, end),) * 2)
        with mock.patch("time.time", return_value=NOW.timestamp()):
            self.assertTrue(timewin.unread_stretch("지난 7일 업무 외 시간(20시~8시) 에러 로그", ms(NOW))[1])            # of each day: asked back, not one night

    def test_a_start_past_noon_ends_the_next_morning(self):
        """The night shift's "18시부터 9시까지 주요 이슈" was read from 18:00 to 21:00, and "19:00~08:00" for one hour (review of #1221, R4)."""
        set_clock(dt.datetime(2026, 12, 24, 14, 20, tzinfo=KST))
        ops = object.__new__(ToolService)
        for said, (back, hour), (end_back, end_hour) in self.OF_A_NIGHT:
            want = (ms(TODAY - dt.timedelta(days=back) + dt.timedelta(hours=hour)), ms(TODAY - dt.timedelta(days=end_back) + dt.timedelta(hours=end_hour)))
            for day in ("", "어제 "):
                with self.subTest(day + said):
                    self.assertEqual(self.read(day + said, ops), (want, want))
            with self.subTest("the summary", said=said):
                asked = issues.logs_request(issues.period_of(f"{said} 주요 이슈 정리해줘"))
                self.assertEqual(timewin.parse_window(asked, ms(NOW))[:2], want)
        for said, begin, end in (("18시부터 9시까지", 18, 9), ("19:00~08:00", 19, 8), ("22시부터 12시까지", 22, 0), ("18시부터 12시까지", 18, 0), ("10시부터 12시까지", 22, 0)):
            with self.subTest("어젯밤", said=said):
                want = (ms(YESTERDAY + dt.timedelta(hours=begin)), ms(TODAY + dt.timedelta(hours=end)))
                self.assertEqual(self.read("어젯밤 " + said, ops), (want, want))
        want = (ms(YESTERDAY + dt.timedelta(hours=13)), ms(TODAY + dt.timedelta(hours=5)))
        self.assertEqual(self.read("어제 13시부터 5시까지", ops), (want, want))
        for said, begin, end in self.OF_A_DAY:
            with self.subTest("어제", said=said):
                want = tuple(ms(YESTERDAY + dt.timedelta(hours=h)) for h in (begin, end))
                self.assertEqual(self.read("어제 " + said, ops), (want, want))

    def test_an_hour_up_to_now(self):
        """"9시부터 지금까지" was the last hour in Logs, by "지금", and no period at all in Operations (review of #1221, G6)."""
        ops = object.__new__(ToolService)
        for clock in ("2026-12-24T00:10", "2026-12-24T08:10", "2026-12-24T09:00", "2026-12-24T14:20", "2026-12-24T23:50", "2027-01-01T05:30"):
            set_clock(dt.datetime.fromisoformat(clock).replace(tzinfo=KST))
            for said, minutes in (("9시부터 지금까지", 540), ("09:00부터 현재까지", 540), ("9시~지금", 540), ("9시~지금까지", 540), ("14:00~지금까지", 840), ("24시부터 지금까지", 0), ("9시 반부터 지금까지", 570), ("오전 9시 30분부터 지금까지", 570), ("9:30부터 지금까지", 570), ("밤 11시부터 지금까지", 1380), ("22시부터 지금까지", 1320)):
                with self.subTest(said, clock=clock):
                    begin = TODAY + dt.timedelta(minutes=minutes)
                    want = (ms(begin if begin < NOW else begin - dt.timedelta(days=1)), ms(NOW))
                    self.assertEqual(self.read(said, ops), (want, want))
                    self.assertEqual(timewin.parse_window(issues.logs_request(issues.period_of(f"{said} 주요 이슈 정리해줘")), ms(NOW))[:2], want)
            # Last night's is yesterday's, asked at 23:50 too: it was tonight's eleven.
            for night in ("어젯밤", "간밤", "지난밤", "어젯 밤"):
                for said, begin in (("11시부터 지금까지", 23 - 24), ("밤 11시부터 지금까지", 23 - 24), ("22시부터 지금까지", 22 - 24), ("2시부터 지금까지", 2), ("0시부터 지금까지", 0), ("12시부터 지금까지", 0), ("9시~지금까지", 21 - 24)):
                    with self.subTest(f"{night} {said}", clock=clock):
                        at = TODAY + dt.timedelta(hours=begin)
                        want = (ms(at if at < NOW else at - dt.timedelta(days=1)), ms(NOW))
                        self.assertEqual(self.read(f"{night} {said}", ops), (want, want))
        set_clock(dt.datetime(2026, 12, 24, 14, 20, tzinfo=KST))
        for said, begin in (("오늘 9시부터 지금까지", TODAY), ("어제 9시부터 지금까지", YESTERDAY), ("오늘 9시~지금까지", TODAY), ("어제 9시~지금까지", YESTERDAY), ("월요일 9시~지금까지", MONDAY)):
            want = (ms(begin + dt.timedelta(hours=9)), ms(NOW))
            self.assertEqual(self.read(said, ops), (want, want), said)
        for said in ("어제 9:30부터 지금까지", "어제 9시 반부터 지금까지", "어제 9시 30분~지금까지"):
            want = (ms(YESTERDAY + dt.timedelta(minutes=570)), ms(NOW))
            self.assertEqual(self.read(said, ops), (want, want), said)
        self.assertEqual(issues.period_of("간밤 11시부터 지금까지 주요 이슈 정리해줘"), "간밤 11시부터 지금까지")
        self.assertEqual(issues.period_of("이틀 전 9시~지금까지 주요 이슈 정리해줘"), issues.DEFAULT_PERIOD)
        self.assertEqual(issues.period_of("9시부터 지금까지 빼고 주요 이슈 정리해줘"), issues.DEFAULT_PERIOD)
        for many in ("매일", "평일", "올해"):                    # hours of many days are no stretch: Logs read the last hour under a head that said every day
            self.assertNotIn("지금", issues.period_of(f"{many} 9시부터 지금까지 주요 이슈 정리해줘"), many)
        for text in ("포트 9부터 지금까지 알림", "esx9~지금 알림", "3시간부터 지금까지 알림", "지금 알림", "지난 7일 9시부터 지금까지 알림", "9시부터 지금까지 빼고 알림", "9시부터 지금까지 말고 알림", "25시부터 지금까지 알림", "99시부터 지금까지 알림"):
            self.assertEqual(timeofday._hour_to_now(text), text)
            self.assertEqual(timewin._hour_to_now(text, NOW), text)

    def test_one_rule_for_a_weekday(self):
        """The two products had a rule each: on the day itself, with "지난" and beside a date they read other days (reviews of d5457e20)."""
        source, moved = [], []
        for module in (timewin, timeofday):
            with open(module.__file__, encoding="utf-8") as f:
                text = f.read()
            source.append(text[text.index("# The one weekday of a sentence."):text.index("def _weekday_dated(")])
            source.append(text[text.index("_PLAIN_KO = ("):text.index("def without_periods(")])
            moved.append(text[text.index("_ASKED_NEXT = ("):text.index("# End of what the two share.")])
        self.assertEqual(moved[0], moved[1])
        # The rest of the copies, by name: the two modules differ in what stands between them (and in the name datetime has).
        shared = [{getattr(node, "name", None) or node.targets[0].id: ast.dump(ast.parse(re.sub(r"\b_dt\b", "dt", ast.get_source_segment(text, node))))
                   for node in ast.parse(text).body if hasattr(node, "name") or isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}
                  for text in (open(module.__file__, encoding="utf-8").read() for module in (timewin, timeofday))]
        for name in ("_OF_A_PERIOD", "without_periods", "_EN_WD", "_EN_KO", "_EN_FROM_TO", "_EN_HOURS", "_EN_ALONE", "_english_days", "_ZONE_NAME", "_ZONED", "_ISO_UTC", "_utc_as_kst", "zone_unread",
                     "_TWO_DATES", "no_such_date", "_FIRST_SHORT", "_SECOND_SHORT", "_INTO_THE_MORNING", "_into_the_morning", "_LATE_NIGHT", "_TO_THE_END", "_HAPPENS", "_DRAWN_BY", "_FOR_SO_LONG"):
            self.assertEqual(shared[0][name], shared[1][name], name)
        for module in (timewin, timeofday):
            self.assertEqual(module.without_periods("어제 4096 알림").split(), ["4096", "알림"])             # a number of no unit is no time
        self.assertEqual(source[0], source[2])
        self.assertEqual(source[1], source[3])
        # (the sentence, asked at, its day and minute; None where the weekday is not the sentence's one time)
        for said, clock, want in (("월요일 9시", "2026-12-24T14:20", ("12-21", 540)), ("목요일 9시", "2026-12-24T14:20", ("12-24", 540)), ("목요일 15시", "2026-12-24T14:20", ("12-17", 900)), ("목요일 9시", "2026-12-24T09:00", ("12-17", 540)),
                                  ("목요일", "2026-12-24T14:20", ("12-17", None)), ("지난 목요일 9시", "2026-12-24T14:20", ("12-17", 540)), ("지난주 월요일", "2026-12-24T14:20", ("12-14", None)), ("지지난주 월요일 9시", "2026-12-24T14:20", ("12-07", 540)),
                                  ("월요일 23시", "2026-12-28T08:30", ("12-21", 1380)), ("금요일 18시까지", "2027-01-01T08:00", ("12-25", 1080)), ("월요일 9시 30분", "2026-12-24T14:20", ("12-21", 570)),
                                  ("12월 14일 월요일 9시", "2026-12-24T14:20", None), ("다음 주 월요일", "2026-12-24T14:20", None), ("매주 월요일", "2026-12-24T14:20", None), ("지난 7일 월요일", "2026-12-24T14:20", None), ("월요일 9시 전", "2026-12-24T14:20", None),
                                  ("월요일 9시 이후", "2026-12-24T14:20", None), ("월요일 빼고", "2026-12-24T14:20", None), ("월요일부터", "2026-12-24T14:20", None), ("월요일 점검한 esx08", "2026-12-24T14:20", None), ("월요일 밤 12시", "2026-12-24T14:20", None)):
            now = dt.datetime.fromisoformat(clock).replace(tzinfo=KST)
            for module, noun in ((timewin, "에러 로그"), (timeofday, "알림 보여줘")):
                with self.subTest(said, clock=clock, product=module.__name__):
                    got = module.sole_weekday(f"{said} {noun}", now)
                    self.assertEqual(got and (got.day.strftime("%m-%d"), got.minute), want)
        self.assertTrue(timeofday.sole_weekday("이번 주 목요일 15시 알림", dt.datetime(2026, 12, 24, 14, 20, tzinfo=KST)).ahead)

    def test_one_way_to_tell_the_phrases_of_a_sentence(self):
        from logs_mcp import phrases as in_logs
        from product_mcp import phrases as in_operations
        with open(in_logs.__file__, encoding="utf-8") as a, open(in_operations.__file__, encoding="utf-8") as b:
            self.assertEqual(a.read(), b.read())
        for text, want in (("간밤에 재부팅한 esx08 오늘 알림", ["간밤", "오늘"]), ("어제 18시부터 다음 날 9시까지 알림", ["어제 18시부터 다음 날 9시까지"]), ("간밤 22시부터 오늘 6시까지", ["간밤 22시부터 오늘 6시까지"]),
                           ("어제 9시부터 1시간 30분 동안 알림", ["어제 9시부터 1시간 30분 동안"]), ("어제 9시~10시 UTC 기준 알림", ["어제 9시~10시 UTC"]), ("어제 esx08 9시부터 18시까지 CPU", ["어제 esx08 9시부터 18시까지"]),
                           ("어제 9시~12시, 14시~18시 알림", ["어제 9시~12시, 14시~18시"]), ("어제 9시~18시 새벽 2시부터 4시까지 점검한 esx08", ["어제 9시~18시", "새벽 2시부터 4시까지"]), ("어제부터 간밤에 재부팅한", ["어제부터"[:2], "간밤"]),
                           ("월요일 화요일 알림", ["월요일 화요일"]), ("간밤, 오늘 알림", ["간밤", "오늘"]), ("어제 UTC 로 9시부터 10시까지 알림", ["어제 UTC 로 9시부터 10시까지"]), ("어제 야간 말고 9시부터 18시까지", ["어제 야간 말고 9시부터 18시까지"]), ("어제 9시부터 2시간 전체 알림", ["어제 9시부터 2시간"]), ("esx9~18 vlan 100 10.0.0.1 알림", []),
                           ("지난 7일 업무 시간 CPU", ["지난 7일 업무 시간"]), ("12/21(월) 18시부터 다음 날 9시까지", ["12/21(월) 18시부터 다음 날 9시까지"]), ("어제 하루 알림", ["어제 하루"]), ("금요일 저녁부터 월요일 아침까지", ["금요일 저녁부터 월요일 아침까지"])):
            self.assertEqual([text[p.start:p.end] for p in in_logs.phrases(text)], want, text)
        for text, left in (("어제 말고 간밤 알림", "간밤 알림"), ("간밤이 아니라 어제 알림", "어제 알림"), ("간밤만 빼고 알림", "알림"), ("간밤 이외의 알림", "알림"), ("간밤 시간은 빼고 알림", "알림"), ("9시~18시 빼고 알림", "9시~18시 빼고 알림"), ("지난 7일 주말 빼고 알림", "지난 7일 주말 빼고 알림")):
            self.assertEqual(in_logs.set_aside(text), left)

    def test_which_sentences_are_read_with_the_words_learnt_lately(self):
        from logs_mcp import phrases
        for one in ("esx08 알림", "간밤 에러 로그", "어제 9시부터 2시간 알림 지금 보여줘", "어제 장애 원인 지금 당장 알려줘", "간밤 CPU 5분 단위로", "어제 9시부터 2시간 esx08 CPU 사용률 5분 단위로", "어제 CPU 1시간 간격", "하반기 알림", "간밤에 심각한 알림", "esx08 CPU", "어제 야간배치-01 CPU", "esx08 지금 알림", "간밤에 발생한 알림", "어제 계속 재부팅된 esx08 알림"):
            self.assertTrue(phrases.one_time(one), one)
        for several in ("간밤에 재부팅한 esx08 오늘 알림", "닷새 전에 패치한 esx08 지금 알림", "esx08 업무 시간(9~18시) CPU 사용률 어제", "어제 9시부터 2시간 말고 오늘 알림", "간밤, 오늘 알림", "간밤 CPU 24시간 평균", "심야 에러 로그 1시간 집계", "간밤 로그 지금은 괜찮아?", "간밤 알림 지금도 떠 있어?", "어제 장애 원인 지금 급해",
                        "닷새 전에 패치한 esx08 알림", "월요일에 만든 VM 목록", "닷새 전에 느렸던 esx08 알림", "닷새 전에 장애 난 esx08 알림",
                        "업무 시간 이후에 패치한 esx08 알림", "어제 오전 중에 꺼진 vm01 CPU", "간밤 사이에 옮겨진 vm01 CPU", "내일 점검할 esx08 CPU", "야간에 확인할 esx08 CPU"):                                       # one time, of something done to a thing
            self.assertFalse(phrases.one_time(several), several)
        for text, two in (("esx08 지난주 대비 이번 주 CPU", True),
                          ("어제 9시부터 2시간 esx08 CPU 지난주 대비 이번 주", False), ("간밤 esx08 CPU 어제와 오늘 비교", False), ("어제 업무시간 대비 오늘 업무시간 esx08 CPU", True), ("11월 esx08 CPU 10월과 비교", True), ("심야에 교체한 esx08 지난주 대비 이번 주 CPU", False), ("간밤에 재부팅한 esx08 CPU 어제와 비교", False)):
            self.assertEqual(phrases.two_compared(text), two, text)

    def test_what_was_so_with_the_things_asked_for_is_asked_of_that_time(self):
        from logs_mcp import phrases
        for q in ("간밤에 CPU 높은 호스트", "야간에 사용률 높은 VM", "간밤에 무슨 일 있었어?", "월요일 오전에 서울 호스트 알림", "간밤에 생성된 에러 로그", "업무 시간 이후에 발생한 esx08 알림",
                  "간밤 에러 로그 최근 것부터 보여줘", "어제 1:45부터 30분 동안 전 재부팅된 호스트 에러 로그"):
            self.assertTrue(phrases.one_time(q), q)
        for q in ("간밤에 CPU 높은 esx08 알림", "간밤에 생성된 VM", "간밤에 생성된 로그 파티션", "닷새 전에 고친 esx08 알림", "심야에 죽은 esx08 알림"):
            self.assertFalse(phrases.one_time(q), q)
        for q, want in (("esx08 오늘 CPU 어제보다 높아?", True), ("오늘 CPU 어제 같은 시간보다 높아?", True), ("어제 알림 살펴보다가 오늘 알림", False), ("지금 알림이 esx09보다 많아?", False)):
            self.assertEqual(phrases.more_than_then(q), want, q)

    def test_what_counts_as_a_time(self):
        from logs_mcp import phrases
        for q, n in (("esx08 CPU 1시간 평균 어제", 2), ("어제 CPU 1시간마다", 1), ("어제 CPU 1시간씩", 1), ("어제 CPU 1시간 주기", 1), ("상반기 esx08 CPU 하반기", 2), ("작년 12월 esx08 CPU", 1), ("작년 상반기 esx08 CPU 올해 상반기", 2),
                     ("작년 esx08 12월", 2), ("간밤 에러 로그 최근 3개월", 2), ("간밤 에러 로그 최근 3개만", 1), ("간밤 에러 로그 지금 줘", 1), ("간밤 에러 로그 지금 상태 줘", 2)):
            self.assertEqual(len(phrases.times(q)), n, (q, phrases.times(q)))
        for q, one in (("어제 계속 재부팅된 esx08 알림", True), ("어제부터 어제까지 계속되는 esx08 장애", True), ("간밤 심각한 알림", True),
                       ("간밤에 로그인 실패 알림", True), ("간밤 알림은 esx08만 보여줘", True), ("간밤에 서버 알림은 esx08만", True), ("간밤 알림 원인은 esx08 이야?", True), ("간밤에 죽은 esx08 알림", False), ("간밤 에러 많은 esx08 로그", True), ("간밤 심각한 esx08 알림", True), ("간밤 해제된 esx08 알림", True), ("간밤 패치한 esx08 알림", False), ("간밤 느려진 호스트 알림", True), ("간밤에 esx08은 어땠어?", True), ("간밤에 생성된 로그 수집 상태", False), ("간밤에 멈춘 esx08 알림", False), ("간밤에 내려간 esx08 알림", False)):
            self.assertEqual(phrases.one_time(q), one, q)

    def test_an_hour_of_the_night_is_the_same_hour_in_both(self):
        with mock.patch("time.time", lambda: ms(NOW) / 1000):
            for night in ("어젯밤", "간밤", "지난밤"):
                for hour in (*range(0, 13), *range(18, 24)):
                    for q in (f"{night} {hour}시 {{}}", f"{night} {hour}시 30분에 {{}}"):
                        read = timeofday.night_hour(q.format("esx08 알림"))[1]
                        self.assertTrue(read, q)
                        self.assertEqual(operations(read.replace("알림", "{}")), logs(q), (q, read))
                for q in (f"{night} {rest} {{}}" for rest in ("11시부터 2시간", "2시부터", "2시 이후", "11시 이후에", "12시 30분부터", "6시부터 오늘까지")):
                    read = timeofday.night_hour(q.format("esx08 알림"))[1]
                    self.assertTrue(read, q)
                    self.assertEqual(operations(read.replace("알림", "{}")), logs(q), (q, read))

    def test_a_verb_that_is_not_known_is_a_verb(self):
        """The verbs were once listed, and 37 of them were missing (#1243, round 1): the nouns are, and any other word that ends so was done to the thing."""
        from logs_mcp import phrases
        for verb in ("손댄", "뺀", "줄인", "끝낸", "높인", "붙인", "보낸", "나눈", "메모리 줄인", "디스크 늘린", "이름 바뀐", "새로 산", "잠근", "비운", "느려진", "느렸던", "점검할"):
            self.assertFalse(phrases.one_time(f"닷새 전에 {verb} esx08 알림"), verb)
        for noun in ("로그인 실패", "보안 서버", "부산", "당진", "운영", "화면", "커넥션", "네트워크 회선"):
            self.assertTrue(phrases.one_time(f"간밤에 {noun} esx08 에러 로그"), noun)

    def test_alerts_of_a_thing_that_was_so_at_a_time(self):
        from logs_mcp import phrases
        for q in ("닷새 전 느렸던 esx08 알림", "심야 장애 난 esx08 알림", "간밤 죽은 esx08 알림", "간밤 장애 났던 esx08 알림 보여줘", "어제 고친 esx08 알림"):
            self.assertTrue(phrases.so_with_a_thing(q), q)
            self.assertTrue(phrases.one_time(q), q)                                     # Logs reads the time said
        for q in ("월요일 장애 난 esx08 원인 알려줘", "어제 장애 난 esx08 알림 원인 분석해줘", "어제 장애 난 esx08 알림 왜 떴어?", "간밤 기준 esx08 알림", "지난 주말 기준 esx08 알림", "간밤 시간 esx08 알림", "간밤 당진 esx08 알림",
                  "간밤 다운 esx08 알림", "간밤 표준 esx08 알림", "간밤 심각한 esx08 알림", "간밤 해제된 esx08 알림", "간밤 느려진 esx08 알림", "간밤 죽은 호스트 알림", "간밤 장애 난 esx08 에러 로그", "어제 9시부터 2시간 장애 난 esx08 알림", "간밤 esx08 느려진 esx09 알림"):
            self.assertFalse(phrases.so_with_a_thing(q), q)

    def test_a_run_of_blanks_is_one_and_the_places_stay_those_of_the_sentence(self):
        from logs_mcp import phrases
        for text in ("어제\t\t 9시 \n  간밤", "  \n어제  오전   간밤"):
            self.assertEqual([" ".join(text[p.start:p.end].split()) for p in phrases.phrases(text)], ["어제 9시" if "9" in text else "어제 오전", "간밤"])
        self.assertEqual(phrases.set_aside("간밤  에러   로그"), "간밤  에러   로그")
        with mock.patch.object(phrases, "_TO", mock.Mock(fullmatch=mock.Mock(return_value=None))) as to:
            phrases.phrases("어제" + "\t" * 400 + "간밤")
        self.assertEqual([c.args for c in to.fullmatch.call_args_list], [("\t",)])

    def test_a_day_to_come_is_asked_of_only_when_it_is_the_one_time(self):
        for q, want in (("내일 {}", "내일"), ("다음 주 esx08 {} 보여줘", "다음 주"), ("내일 장애 훈련인데 지금 {} 있어?", ""), ("내일 보고용 지난 7일 {}", ""), ("다음 주 점검 대비 어제 {}", "")):
            self.assertEqual([m.asked_ahead(q.format(w)) for m, w in ((timewin, "에러 로그"), (timeofday, "알림"))], [want, want], q)

    def test_ten_days_is_seven_in_vcenter(self):
        """vCenter's events are read seven days back at most, and its first line says so; the other two read the ten."""
        ten = (ms(NOW - dt.timedelta(days=10)), ms(NOW))
        text = "지난 열흘 동안 {}"
        self.assertEqual((operations(text), logs(text), vcenter(text)), (ten, ten, tuple(map(ms, SEVEN))))

    def test_how_often_is_no_period(self):
        day = (ms(NOW - dt.timedelta(hours=24)), ms(NOW))
        for text in ("이틀에 한 번 {}", "사흘에 두 번 {}", "이틀마다 {}", "한 달에 한 번 {}", "하루에 3번 {}"):
            with self.subTest(text):
                self.assertIsNone(operations(text))             # none said: each of its answers has its own default
                self.assertEqual((logs(text), vcenter(text)), (day, day))


if __name__ == "__main__":
    unittest.main()
