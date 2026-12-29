"""Admin decision 2026-12-22: "지난주" is last week, Monday to Sunday, and "이번 주" this Monday 00:00 to now, on VC_TZ's calendar.

"지난주 vMotion 실패 이력" read the last seven days: on a Tuesday it held this week's failures and lost last Monday's.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_week_calendar_1222
"""
import asyncio
import importlib.util
import itertools
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest import mock

import demo_dryrun
from test_vmotion_tasks import VIM, Collector, service_instance, task
from vcenter_mcp import vim_client as VC
from vcenter_mcp import vmotion_tasks as V
from vcenter_mcp import weekspan as W

KST = timezone(timedelta(hours=9))
TUESDAY = datetime(2026, 12, 22, 14, 0, tzinfo=KST)
MONDAY = datetime(2026, 12, 21, tzinfo=KST)
BEFORE = datetime(2026, 12, 14, tzinfo=KST)
MS = timedelta(milliseconds=1)

LAST = ("지난주 vMotion 실패 이력", "지난 주 vMotion 실패 있었어?", "저번주 vMotion 실패 이력", "저번 주에 실패한 vMotion", "지난주에 vMotion 실패한 VM",
        "failed vMotions last week", "이번 주 말고 지난주 vMotion 실패", "이번 주가 아니라 지난주 vMotion 실패",
        "in last week's vMotion failures", "in the last week's vMotion failures")
THIS = ("이번 주 vMotion 실패 이력", "이번주 vMotion 실패 있어?", "금주 vMotion 실패 있어?", "failed migrations this week",
        "지난주 말고 이번 주 vMotion 실패", "지난주가 아니라 이번주 vMotion 실패", "지난주가 아닌 이번 주 vMotion 실패")
OPEN = (("지난주부터 vMotion 실패 이력", MONDAY.replace(day=14), TUESDAY), ("지난주와 이번 주 vMotion 실패", BEFORE, TUESDAY),
        ("지난주 아니면 이번 주 vMotion 실패", BEFORE, TUESDAY), ("vMotion failures since last week", BEFORE, TUESDAY),
        ("지난주부터 어제까지 vMotion 실패", BEFORE, TUESDAY.replace(hour=0) - MS))
# No calendar week: a length, a weekend, a base of a comparison, another word -- as before.
SEVEN = ("지난 7일 vMotion 실패", "최근 일주일 vMotion 실패", "지난 1주 vMotion 실패", "지난주말 vMotion 실패", "이번 주말 vMotion 실패", "last weekend vMotion",
         "지난주 대비 vMotion 실패", "지난주보다 vMotion 실패", "지지난주 vMotion 실패", "지난 주요 vMotion 실패", "지난주 말고 vMotion 실패", "지난달 vMotion 실패",
         "vMotion failures in the last week", "failed vMotions over the last week", "vMotion failures within the last week",
         "vMotion 실패 이력")


def week(text, now=TUESDAY):
    hours, _asked, note = VC.event_window(text)
    return V.said_span(text, hours, note, now)


class TestWhichWeek(unittest.TestCase):

    def test_the_span(self):
        for text in LAST:
            with self.subTest(text):
                self.assertEqual(tuple(week(text)), (BEFORE, MONDAY - MS, "지난주(12-14~12-20, 월~일)"))
        for text in THIS:
            with self.subTest(text):
                self.assertEqual(tuple(week(text)), (MONDAY, TUESDAY, "이번 주(12-21 월요일 0시부터)"))
        for text, start, end in OPEN:
            with self.subTest(text):
                self.assertEqual(tuple(week(text))[:2], (start, end))
        self.assertEqual(week(OPEN[0][0]).said, "지난주부터(12-14 월요일 0시부터)")
        self.assertEqual(week(OPEN[1][0]).said, "지난주~이번 주(12-14 월요일 0시부터)")
        self.assertEqual(week(OPEN[4][0]).said, "지난주부터(12-14 월요일 0시부터 12-21 까지)")
        for text in SEVEN + ("지난주 중 최근 3일 vMotion 실패", "지난주 말고 이번 주 최근 24시간 vMotion 실패", "지난주 12월 15일 vMotion 실패"):
            with self.subTest(text):
                self.assertIsNone(week(text))

    def test_the_edges_of_a_week(self):
        for now, start in ((MONDAY, BEFORE), (MONDAY - MS, BEFORE - timedelta(days=7)),
                           (datetime(2027, 1, 1, 9, tzinfo=KST), datetime(2026, 12, 21, tzinfo=KST))):
            with self.subTest(now):
                self.assertEqual(week("지난주 vMotion 실패", now)[:2], (start, start + timedelta(days=7) - MS))
        self.assertEqual(week("이번 주 vMotion 실패", MONDAY)[:2], (MONDAY, MONDAY))
        self.assertEqual(week("지난주 vMotion 실패", datetime(2027, 1, 1, 9, tzinfo=KST)).said, "지난주(12-21~12-27, 월~일)")

    def test_what_of_the_week_is_not_read_is_said(self):
        self.assertEqual(week("지난주 금요일 vMotion 실패").said, "지난주(12-14~12-20, 월~일; 요청 금요일 → 읽지 못함)")
        self.assertEqual(week("지난주 vMotion 실패 30분").said, "지난주(12-14~12-20, 월~일; 요청 30분 → 읽지 못함)")
        self.assertEqual(week("이번 주 새벽 vMotion 실패").said, "이번 주(12-21 월요일 0시부터; 요청한 시각 범위는 읽지 못함)")
        self.assertEqual(week("이번 주 정오 vMotion 실패").said, "이번 주(12-21 월요일 0시부터; 요청한 시각 범위는 읽지 못함)")
        for text in ("2주 전부터 3일 전까지", "5일 전부터 3일 전까지", "5일 전~3일 전", "닷새 전부터 이틀 전까지", "5시간 전부터 2시간 전까지"):
            hours, _asked, note = VC.event_window(text + " 로그인 실패")
            self.assertEqual(V.window_for(text + " 로그인 실패", hours, note)[1], f"요청 {text} → 읽지 못함")
        self.assertEqual(week("이번 주 수정오류 로그인 실패").said, "이번 주(12-21 월요일 0시부터)")          # no noon in it


class TestTheAnswer(unittest.TestCase):

    def ask(self, text, now=TUESDAY):
        svc = demo_dryrun.build(cap=2800)
        inner, self.read = svc.vim.collect_failed_tasks, []

        async def spy(hours, **kw):
            self.read.append((hours, kw))
            return await inner(hours, **kw)
        svc.vim.collect_failed_tasks = spy
        with mock.patch.object(VC, "_local_now", lambda: now):
            return asyncio.run(svc.query(request=text))["reply"]

    def test_the_first_line_and_the_window_read(self):
        self.assertTrue(self.ask("지난주 vMotion 실패 이력").startswith("지난주(12-14~12-20, 월~일) 실패한 vMotion·마이그레이션 작업 2건"))
        self.assertEqual(self.read[0][1], {"span": (BEFORE, MONDAY - MS)})
        self.assertTrue(self.ask("이번 주 vMotion 실패 이력").startswith("이번 주(12-21 월요일 0시부터) 실패한 vMotion·마이그레이션 작업"))
        self.assertEqual(self.read[0][1], {"span": (MONDAY, TUESDAY)})
        self.assertTrue(self.ask("지난 7일 vMotion 실패 이력").startswith("지난 7일 실패한 vMotion"))
        self.assertEqual(self.read, [(168, {})])
        self.assertTrue(self.ask("지난주말 vMotion 실패 이력").startswith("지난 7일(요청 지난주말 → 지난 7일로 조회) 실패한"))

    def test_the_task_filter_gets_the_span(self):
        asked = []
        vim = NS(TaskFilterSpec=VIM.TaskFilterSpec, TaskInfo=VIM.TaskInfo)
        by_time = VIM.TaskFilterSpec.ByTime

        def spy(**kw):
            asked.append((kw["beginTime"], kw["endTime"]))
            return by_time(**kw)
        with mock.patch.object(VIM.TaskFilterSpec, "ByTime", spy):
            spy.TimeOption = getattr(by_time, "TimeOption", None)
            V.collect_blocking(service_instance(Collector([[task("t1", minutes=5)]])), vim, 24, now=TUESDAY, span=(BEFORE, MONDAY - MS))
            V.collect_blocking(service_instance(Collector([[task("t1", minutes=5)]])), vim, 24, now=TUESDAY)
        self.assertEqual(asked, [(BEFORE, MONDAY - MS), (TUESDAY - timedelta(hours=24), TUESDAY)])

    def test_the_calendar_is_vc_tz(self):
        # Sunday 20:00 UTC is Monday 05:00 in Seoul: another week there.
        for zone, day in (("Asia/Seoul", 5), ("UTC", 20)):
            with self.subTest(zone), mock.patch.dict(os.environ, {"VC_TZ": zone}):
                self.assertEqual(datetime(2026, 12, 20, 20, tzinfo=timezone.utc).astimezone(VC._local_tz()).hour, day)
                self.assertEqual(VC._local_now().utcoffset(), datetime.now(VC._local_tz()).utcoffset())


class TestTheDayAndTheLength(unittest.TestCase):
    """What fell to 24 hours beside the week: a day, minutes, a counted word."""

    TODAY = datetime(2026, 12, 22, tzinfo=KST)
    READ = (("오늘", TODAY, None, "오늘(12-22 0시부터)"), ("today", TODAY, None, "오늘(12-22 0시부터)"), ("어제 말고 오늘", TODAY, None, "오늘(12-22 0시부터)"),
            ("어제", MONDAY, TODAY - MS, "어제(12-21)"), ("오늘 말고 어제", MONDAY, TODAY - MS, "어제(12-21)"),
            ("어제부터", MONDAY, None, "어제부터(12-21 0시부터)"), ("since yesterday", MONDAY, None, "어제부터(12-21 0시부터)"),
            ("from yesterday", MONDAY, TODAY - MS, "어제(12-21)"), ("from yesterday until now", MONDAY, None, "어제부터(12-21 0시부터)"),
            ("지난주 월요일부터 금요일까지", BEFORE, BEFORE + timedelta(days=5) - MS, "지난주 월요일부터 금요일까지(12-14~12-18)"),
            ("3일 전부터 어제까지 밤 11시", TODAY - timedelta(days=3), TODAY - MS, "3일 전부터 어제까지(12-19~12-21; 요청한 시각 범위는 읽지 못함)"),
            ("지난주 월요일부터 금요일까지 새벽", BEFORE, BEFORE + timedelta(days=5) - MS, "지난주 월요일부터 금요일까지(12-14~12-18; 요청한 시각 범위는 읽지 못함)"),
            ("from yesterday onwards", MONDAY, None, "어제부터(12-21 0시부터)"), ("starting from yesterday", MONDAY, None, "어제부터(12-21 0시부터)"),
            ("이번 주 월요일까지", MONDAY, TODAY - MS, "이번 주 월요일까지(12-21~12-21)"), ("지난주 월요일부터", BEFORE, None, "지난주 월요일부터(12-14~12-22)"),
            ("지난주부터 수요일까지", BEFORE, None, "지난주부터(12-14 월요일 0시부터; 요청 수요일 → 읽지 못함)"),
            ("3일 전부터 어제까지", TODAY - timedelta(days=3), TODAY - MS, "3일 전부터 어제까지(12-19~12-21)"),
            ("열흘 전부터 어제까지", TODAY - timedelta(days=7), TODAY - MS, "어제까지 7일(12-15~12-21; 요청 열흘 전부터 → 최대 7일 전부터 조회)"),
            ("한 달 전부터 그저께까지", TODAY - timedelta(days=7), MONDAY - MS, "그저께까지 6일(12-15~12-20; 요청 한 달 전부터 → 최대 7일 전부터 조회)"),
            ("지난주말부터 어제까지", MONDAY, TODAY - MS, "어제(12-21; 요청 지난주말부터 → 읽지 못함)"),
            ("지난 주말부터 어제까지", MONDAY, TODAY - MS, "어제(12-21; 요청 지난 주말부터 → 읽지 못함)"),
            ("엊그제부터 어제까지", MONDAY, TODAY - MS, "어제(12-21; 요청 엊그제부터 → 읽지 못함)"),
            ("어제까지", MONDAY, TODAY - MS, "어제(12-21)"), ("하루 전부터 어제까지", MONDAY, TODAY - MS, "1일 전부터 어제까지(12-21~12-21)"),
            ("사흘 전부터 오늘까지", TUESDAY - timedelta(days=3), None, "지난 3일"),
            ("열흘 전부터 오늘까지", TUESDAY - timedelta(days=7), None, "지난 7일(요청 열흘 → 최대 7일로 조회)"),
            ("오늘까지 이틀 동안", TUESDAY - timedelta(days=2), None, "지난 2일"), ("오늘 하루 동안", TODAY, None, "오늘(12-22 0시부터)"),
            ("이번 주 월요일부터", MONDAY, None, "이번 주 월요일부터(12-21~12-22)"), ("이번 주 월요일부터 오늘까지", MONDAY, None, "이번 주 월요일부터 오늘까지(12-21~12-22)"),
            ("그제부터 어제 오늘까지", BEFORE + timedelta(days=6), None, "그저께부터(12-20 0시부터)"),
            ("오늘까지", TODAY, None, "오늘(12-22 0시부터)"), ("그저께부터 오늘까지", BEFORE + timedelta(days=6), None, "그저께부터(12-20 0시부터)"),
            ("엊그제부터 오늘까지", TODAY, None, "오늘(12-22 0시부터; 요청 엊그제부터 → 읽지 못함)"),
            ("지난주말~오늘", TODAY, None, "오늘(12-22 0시부터; 요청 지난주말부터 → 읽지 못함)"),
            ("from monday to yesterday", MONDAY, TODAY - MS, "어제(12-21; 요청 from monday → 읽지 못함)"),
            ("사흘 전부터 어제 저녁까지", TODAY - timedelta(days=3), TODAY - MS, "3일 전부터 어제까지(12-19~12-21; 요청한 시각 범위는 읽지 못함)"),
            ("월요일부터 어제 저녁까지", MONDAY, TODAY - MS, "어제(12-21; 요청 월요일부터 → 읽지 못함 · 요청한 시각 범위는 읽지 못함)"),
            ("사흘 전에서 어제까지", TODAY - timedelta(days=3), TODAY - MS, "3일 전부터 어제까지(12-19~12-21)"),
            ("사흘 전 이후 오늘까지", TUESDAY - timedelta(days=3), None, "지난 3일"), ("사흘 전부터 어제", TODAY - timedelta(days=3), TODAY - MS, "3일 전부터 어제까지(12-19~12-21)"),
            ("사흘 전 저녁부터 오늘 9시까지", TUESDAY - timedelta(days=3), None, "지난 3일(요청한 시각 범위는 읽지 못함)"),
            ("지난주에서 어제까지", BEFORE, TODAY - MS, "지난주부터(12-14 월요일 0시부터 12-21 까지)"),
            ("last week to today", BEFORE, None, "지난주부터(12-14 월요일 0시부터)"),
            ("between monday and yesterday", MONDAY, TODAY - MS, "어제(12-21; 요청 from monday → 읽지 못함)"),
            ("12월 18일부터 어제까지", MONDAY, TODAY - MS, "어제(12-21; 요청 12월 18일부터 → 읽지 못함)"),
            ("패치 후부터 오늘까지", TODAY, None, "오늘(12-22 0시부터; 요청 패치 후부터 → 읽지 못함)"),
            ("어제 9시부터 11시까지", MONDAY + timedelta(hours=9), MONDAY + timedelta(hours=11) - MS, "어제 9시부터 11시까지(12-21 09:00~12-21 11:00)"),
            ("어제 9시부터 30분간", MONDAY, TODAY - MS, "어제(12-21; 요청한 시각 범위는 읽지 못함)"),
            ("어제 9시부터 한 시간 동안", MONDAY, TODAY - MS, "어제(12-21; 요청한 시각 범위는 읽지 못함)"),
            ("어제 9시부터 같은 날 11시까지", MONDAY, TODAY - MS, "어제(12-21; 요청한 시각 범위는 읽지 못함)"),
            ("어제 저녁부터", MONDAY, None, "어제부터(12-21 0시부터; 요청한 시각 범위는 읽지 못함)"), ("어제 ~ 어제", MONDAY, TODAY - MS, "어제(12-21)"),
            ("esx01에서 esx02로 어제", MONDAY, TODAY - MS, "어제(12-21)"), ("esx01부터 esx04까지 어제", MONDAY, TODAY - MS, "어제(12-21)"),
            ("어제 이틀 전보다 늘어난", MONDAY, TODAY - MS, "어제(12-21)"), ("이틀 전 말고 어제", MONDAY, TODAY - MS, "어제(12-21)"),
            ("일주일 전부터 어제까지", TODAY - timedelta(days=7), TODAY - MS, "7일 전부터 어제까지(12-15~12-21)"),
            ("지난주부터 그저께까지", BEFORE, MONDAY - MS, "지난주부터 그저께까지(12-14~12-20)"),
            ("이번 주부터 어제 저녁까지", MONDAY, TODAY - MS, "이번 주부터 어제까지(12-21~12-21; 요청한 시각 범위는 읽지 못함)"),
            ("이번 주부터 어제까지", MONDAY, TODAY - MS, "이번 주부터 어제까지(12-21~12-21)"),
            ("사흘 전부터 어제까지", TODAY - timedelta(days=3), TODAY - MS, "3일 전부터 어제까지(12-19~12-21)"),
            ("어제와 오늘", MONDAY, None, "어제부터(12-21 0시부터)"), ("그저께", BEFORE + timedelta(days=6), MONDAY - MS, "그저께(12-20)"),
            ("그제", BEFORE + timedelta(days=6), MONDAY - MS, "그저께(12-20)"), ("그제부터 어제까지", BEFORE + timedelta(days=6), TODAY - MS, "그저께~어제(12-20~12-21)"),
            ("그제부터 오늘까지", BEFORE + timedelta(days=6), None, "그저께부터(12-20 0시부터)"), ("그제랑 어제", BEFORE + timedelta(days=6), TODAY - MS, "그저께~어제(12-20~12-21)"),
            ("어제 저녁", MONDAY, TODAY - MS, "어제(12-21; 요청한 시각 범위는 읽지 못함)"),
            ("지난 30분", TUESDAY - timedelta(minutes=30), None, "지난 30분"), ("한 시간 동안", TUESDAY - timedelta(hours=1), None, "지난 1시간"),
            ("지난 한 시간", TUESDAY - timedelta(hours=1), None, "지난 1시간"), ("past 5 minutes", TUESDAY - timedelta(minutes=5), None, "지난 5분"),
            ("30분간", TUESDAY - timedelta(minutes=30), None, "지난 30분"), ("30분 전부터", TUESDAY - timedelta(minutes=30), None, "지난 30분"),
            ("최근 20분 동안", TUESDAY - timedelta(minutes=20), None, "지난 20분"),
            ("last hour", TUESDAY - timedelta(hours=1), None, "지난 1시간"), ("하루", TUESDAY - timedelta(days=1), None, "지난 24시간"),
            ("이틀", TUESDAY - timedelta(days=2), None, "지난 2일"), ("엿새", TUESDAY - timedelta(days=6), None, "지난 6일"),
            ("지난 이틀 동안 한 번이라도", TUESDAY - timedelta(days=2), None, "지난 2일"), ("최근 이틀에 5번", TUESDAY - timedelta(days=2), None, "지난 2일"),
            ("어제가 아니라 오늘", TODAY, None, "오늘(12-22 0시부터)"), ("어제가 아닌 오늘", TODAY, None, "오늘(12-22 0시부터)"),
            ("어제 아니면 오늘", MONDAY, None, "어제부터(12-21 0시부터)"), ("어제 10분 간격으로", MONDAY, TODAY - MS, "어제(12-21)"),
            ("yesterday every 5 minutes", MONDAY, TODAY - MS, "어제(12-21)"),
            ("오늘이 아니라 어제", MONDAY, TODAY - MS, "어제(12-21)"),
            ("보름", TUESDAY - timedelta(days=7), None, "지난 7일(요청 보름 → 최대 7일로 조회)"),
            ("한 달", TUESDAY - timedelta(days=7), None, "지난 7일(요청 한 달 → 최대 7일로 조회)"),
            ("이번 달", TUESDAY - timedelta(days=7), None, "지난 7일(요청 이번 달 → 최대 7일로 조회)"))
    # Said by the shared reader or by window_for, as before.
    REST = ("이틀에 한 번", "이틀에 한번씩", "사흘에 두 번", "보름에 3회", "한 달에 한 번", "한달에 몇 번", "이틀마다", "한 달 간격으로", "하루에 3번", "10분 간격으로", "10분간격", "최근 10분 간격으로", "10분 간헐적", "5분마다", "every 5 minutes", "한 시간마다", "지난 한 시간마다", "한 시간 간격으로",
            "5분 내 3회", "계정 잠김 5분 후 풀리는데", "세션 타임아웃 30분", "30분", "한 시간", "in the last week", "3일 전부터", "10일 전부터 어제까지", "지난 3일", "최근 7일", "48시간", "오늘 기준 24시간", "지난달", "엊그제", "새벽", "9시 30분", "12월 20일", "지난 2주", "최근", "")

    def test_the_span(self):
        for said, start, end, words in self.READ:
            for what in ("vMotion 실패", "로그인 실패"):
                with self.subTest(said, what=what):
                    self.assertEqual(tuple(week(f"{said} {what}")), (start, end or TUESDAY, words))
        for said in self.REST:
            with self.subTest(said):
                self.assertIsNone(week(f"{said} 로그인 실패"))
        self.assertEqual(week("이번 달 로그인 실패", datetime(2026, 12, 3, 9, tzinfo=KST))[0::2],
                         (datetime(2026, 12, 1, tzinfo=KST), "이번 달(12-01 0시부터)"))
        self.assertEqual(week("오늘 로그인 실패", MONDAY)[:2], (MONDAY, MONDAY))


class Events:
    """An event store of (minutes ago, type id), read as vCenter's collector is: the latest page, then older ones."""

    def __init__(self, events, now, refuses=False, stops_after=None):
        self.events, self.now, self.reads, self.refuses, self.stops_after = events, now, [], refuses, stops_after
        self.taskManager, self.eventManager = None, self

    def RetrieveContent(self):
        return self

    def _found(self, spec):
        out = []
        for ago, kind in sorted(self.events):
            when = self.now - timedelta(minutes=ago)
            if spec.time.beginTime <= when <= spec.time.endTime and kind in spec.eventTypeId:
                out.append(NS(eventTypeId=kind, createdTime=when, userName="svc" if "UserLogin" in kind else "bxadm", ipAddress="10.0.0.9"))
        return out

    def CreateCollectorForEvents(self, spec):
        self.reads.append([spec, 0])
        if self.stops_after is not None and len(self.reads) > self.stops_after:
            self.refuses = True
        if self.refuses:
            raise RuntimeError("no collector")
        found, read = self._found(spec), self.reads[-1]

        def older(n):
            read[1] += 1
            page, found[:] = found[:n], found[n:]
            return page
        size = []
        return NS(SetCollectorPageSize=size.append, DestroyCollector=lambda: None, ReadPreviousEvents=older, latestPage=older(1000))

    def QueryEvents(self, spec):
        if self.stops_after is not None:
            raise RuntimeError("refused")
        return self._found(spec)[:spec.maxCount]


class TestTheLoginEvents(unittest.TestCase):
    """The same words asked of the login failures were 24 hours, and "지난 24시간" did not say that a week had been asked."""

    def ask(self, text, store=None):
        svc = demo_dryrun.build(cap=2800)
        if store is not None:
            client = VC.VimClient.__new__(VC.VimClient)

            async def si():
                return store
            client._service_instance = si
            svc.vim.collect_login_events = client.collect_login_events
        fake = NS(event=NS(EventFilterSpec=type("Spec", (), {"ByTime": staticmethod(lambda **kw: NS(**kw))})))
        with mock.patch.object(VC, "_local_now", lambda: self.now), mock.patch.object(VC, "vim", fake if store else VC.vim):
            return asyncio.run(svc.query(request=text))["headline"]

    def setUp(self):
        self.now = datetime.now(VC._local_tz())

    def test_the_first_line_says_the_window_read(self):
        monday = (self.now - timedelta(days=self.now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        store = Events([(int((self.now - monday).total_seconds() // 60) + 60 * h, "BadUsernameSessionEvent") for h in (1, 100, 167, 169)], self.now)
        before = monday - timedelta(days=7)
        out = self.ask("지난주 로그인 실패 이력", store)
        self.assertTrue(out.startswith(f"지난주({before:%m-%d}~{monday - timedelta(days=1):%m-%d}, 월~일) 로그인 실패 3건"), out)
        self.assertEqual((store.reads[0][0].time.beginTime, store.reads[0][0].time.endTime), (before, monday - MS))
        for text, said in (("이번 주 로그인 실패", f"이번 주({monday:%m-%d} 월요일 0시부터) 로그인 실패"), ("어제 로그인 실패", "어제("), ("오늘 로그인 실패", "오늘("),
                           ("지난 30분 로그인 실패", "지난 30분 로그인 실패"), ("이틀 동안 로그인 실패", "지난 2일 로그인 실패"),
                           ("지난 7일 로그인 실패", "지난 7일 로그인 실패"), ("최근 3일 로그인 실패", "지난 3일 로그인 실패"),
                           ("지난 30일 로그인 실패", "지난 7일(요청 30일 → 최대 7일로 조회) 로그인 실패"), ("로그인 실패 이력", "지난 24시간 로그인 실패"),
                           # Not read, and said so where main said only "지난 24시간".
                           ("지난달 로그인 실패", "지난 24시간(요청 지난달 → 달 단위는 읽지 못함) 로그인 실패"),
                           ("새벽 로그인 실패", "지난 24시간(요청한 시각 범위는 읽지 못함) 로그인 실패"),
                           ("금요일 로그인 실패", "지난 24시간(요청 금요일 → 읽지 못함) 로그인 실패"),
                           ("지난 주말 로그인 실패", "지난 7일(요청 지난 주말 → 지난 7일로 조회) 로그인 실패"),
                           ("12월 20일 로그인 실패", "지난 24시간(날짜 지정은 지원하지 않아 기본 24시간으로 조회) 로그인 실패")):
            with self.subTest(text):
                self.assertTrue(self.ask(text).startswith(said), self.ask(text)[:90])

    def test_a_range_is_never_cut_without_a_word(self):
        """Every start by every end: the window reaches the start, or the first line says the start was not read (QA of #1176)."""
        midnight = TUESDAY.replace(hour=0)
        starts = {"이틀 전": 2, "사흘 전": 3, "3일 전": 3, "나흘 전": 4, "일주일 전": 7, "열흘 전": 10, "보름 전": 15, "14일 전": 14, "한 달 전": 30, "그저께": 2,
                  "지난주": 8, "지난주말": 3, "엊그제": 2, "12월 초": 21, "월요일": 1, "지난 금요일": 4}
        for start, days in starts.items():
            for joint, end in itertools.product(("부터", "에서", " 이후", " ~", " 저녁부터"), ("어제까지", "그저께까지", "오늘까지", "어제 저녁까지", "오늘 아침까지", "지금까지", "어제", "오늘")):
                text = f"{start}{joint} {end} 로그인 실패"
                span, (hours, _, said) = week(text), VC.login_window(text)
                begin = span.start if span else TUESDAY - timedelta(hours=hours)
                with self.subTest(start=start, joint=joint, end=end, said=said):
                    self.assertTrue(begin <= midnight - timedelta(days=days - 1) or "→" in said or start == "12월 초" and end == "지금까지")

    def test_so_many_days_ago_is_no_length(self):
        """"이틀 전 로그인 실패" was the last two days (Codex, #1176); main read 24 hours and said the day was not read. "3일 전" is main's."""
        for said, word in (("이틀 전", "이틀"), ("사흘 전", "사흘"), ("한 달 전", "한 달"), ("이틀전", "이틀"), ("보름 전에", "보름"), ("이틀 전까지", "이틀"),
                           ("사흘 전쯤", "사흘"), ("이틀 전 10분 동안", "이틀"), ("하루 이틀 전", "이틀")):
            with self.subTest(said):
                self.assertEqual(VC.login_window(f"{said} 로그인 실패"), (24, None, f"지난 24시간(요청 {word} → 읽지 못함)"))
                self.assertIsNone(week(f"{said} vMotion 실패 이력"))
        for said in ("이틀 전 9시부터 한 시간 동안", "이틀 전 9시부터 30분 동안", "사흘 전 14시부터 30분간", "보름 전 9시부터 10분간"):
            with self.subTest(said):
                hours, span, words = VC.login_window(f"{said} 로그인 실패")
                self.assertEqual((hours, span), (24, None))                 # not the last hour or minutes up to now
                self.assertIn(f"요청 {said.split()[0]} → 읽지 못함", words)
        for said, words in (("이틀 전부터", "지난 2일"), ("이틀 전 이후", "지난 2일"), ("이틀 전쯤부터", "지난 2일"), ("이틀 동안", "지난 2일"), ("지난 이틀", "지난 2일"), ("최근 사흘", "지난 3일"),
                            ("이틀 전체", "지난 2일"), ("지난 이틀 전부", "지난 2일"), ("한 달 전부터", "지난 7일(요청 한 달 → 최대 7일로 조회)"), ("3일 전", "지난 3일"),
                            ("일주일 전", "지난 7일"), ("하루 전", "지난 24시간"), ("지난 30분, 이틀 전에도", "지난 30분")):
            with self.subTest(said):
                self.assertEqual(VC.login_window(f"{said} 로그인 실패")[2], words)

    def test_a_stretch_turned_down_for_a_day(self):
        with mock.patch.object(VC, "_local_now", lambda: TUESDAY):
            self.assertEqual(VC.login_window("이번 주 어제까지 말고 오늘 로그인 실패"), (24, (TUESDAY.replace(hour=0), TUESDAY), "오늘(12-22 0시부터)"))
            self.assertEqual(VC.login_window("지난주 수요일까지 말고 어제 로그인 실패")[2], "어제(12-21)")

    def test_minutes_that_are_no_period_change_nothing(self):
        for text in ("10분 간격으로 로그인 실패 나는 계정 알려줘", "로그인 실패 5분 내 3회 계정", "계정 잠김 5분 후 풀리는데 로그인 실패 이력",
                     "세션 타임아웃 30분 로그인 실패", "login failures every 5 minutes", "한 시간마다 로그인 실패 나는 계정", "로그인 실패가 5분마다 생기는데",
                     "이틀에 한 번 로그인 실패 나는 계정", "한 달에 한 번 로그인 실패", "하루에 3번 로그인 실패", "보름마다 로그인 실패"):
            with self.subTest(text):
                self.assertEqual(VC.login_window(text), (24, None, "지난 24시간"))
        # A number of days or a week is the shared reader's, and stays as it was.
        self.assertEqual(VC.login_window("login failures every 2 days"), (48, None, "지난 2일"))
        self.assertEqual(VC.login_window("일주일에 한 번 로그인 실패"), (168, None, "지난 7일"))
        self.assertEqual(VC.login_window("새벽 10분 간격으로 로그인 실패")[2], "지난 24시간(요청한 시각 범위는 읽지 못함)")
        for text in ("login failures in the last week", "past week login failures"):
            with self.subTest(text):
                self.assertEqual(VC.login_window(text), (168, None, "지난 7일"))

    def test_the_period_is_no_account(self):
        for text in ("last week 로그인 실패", "today 로그인 실패", "yesterday login failures", "last 3 days 로그인 실패"):
            with self.subTest(text):
                self.assertEqual(VC.account_in_request(text), "")
        self.assertTrue(self.ask("last week 로그인 실패").startswith("지난주("))

    def test_a_login_a_minute_does_not_hide_the_weeks_failures(self):
        busy = [(m, "UserLoginSessionEvent") for m in range(1, 7 * 1440)]
        failures = [(1440 * d + 30, "BadUsernameSessionEvent") for d in range(1, 7)]
        store = Events(busy + failures, self.now)
        out = self.ask("지난 7일 로그인 실패", store)
        self.assertTrue(out.startswith("지난 7일 로그인 실패 6건"), out)
        self.assertNotIn("상한", out)
        self.assertLessEqual(sum(pages for _spec, pages in store.reads), 4)                  # two collectors, two pages each
        # Everything asked for: the cut stays, and says from when.
        store = Events(busy + failures, self.now)
        out = self.ask("지난 7일 로그인 이벤트 전체", store)
        self.assertEqual(len(store.reads), 1)
        self.assertRegex(out, r"❗ 1000건 상한: 최신 1000건만, 더 오래된 이벤트는 빠졌습니다\(읽은 것은 \d{4}-\d\d-\d\d \d\d:\d\d.* 부터\)\.")
        # A quiet store is read once.
        store = Events(failures, self.now)
        self.ask("지난 7일 로그인 실패", store)
        self.assertEqual(len(store.reads), 1)

    def test_more_failures_than_the_cap(self):
        store = Events([(m, "com.vmware.sso.LoginFailure") for m in range(1, 7 * 1440)], self.now)
        out = self.ask("지난 7일 로그인 실패", store)
        self.assertIn("로그인 실패 1000건", out)
        self.assertIn("(읽은 것은 ", out)
        # None of them the account asked about is not "none": the older ones were not read.
        out = self.ask("지난 7일 nobody@x.local 로그인 실패", store)
        self.assertIn("로그인 실패·잠김 이벤트 없음", out)
        self.assertIn("더 오래된 이벤트는 빠졌습니다(읽은 것은 ", out)

    def test_the_second_read_refused_keeps_the_first(self):
        busy = [(m, "UserLoginSessionEvent") for m in range(1, 1200)] + [(5, "BadUsernameSessionEvent")]
        out = self.ask("지난 7일 로그인 실패", Events(busy, self.now, stops_after=1))
        self.assertIn("로그인 실패 1건", out)
        self.assertIn("상한", out)
        self.assertIn("어느 쪽이 빠졌는지는 알 수 없습니다", self.ask("지난 7일 로그인 이벤트 전체", Events(busy, self.now, refuses=True)))


class TestDaysWithTheirHours(unittest.TestCase):
    """"월요일 9시부터 수요일 18시까지" was the last 24 hours, or whole days, with the hours said not to be read."""

    def test_the_window_and_its_words(self):
        now = datetime(2026, 12, 24, 13, tzinfo=TUESDAY.tzinfo)                                  # a Thursday
        with mock.patch.object(VC, "_local_now", lambda: now):
            for said, start, end, words in (
                    ("월요일 9시부터 수요일 18시까지", (21, 9), (23, 18), "(12-21 09:00~12-23 18:00)"),
                    ("지난주 금요일 18시부터 월요일 9시까지", (18, 18), (21, 9), "(12-18 18:00~12-21 09:00)"),
                    ("이번 주 월요일 9시부터 금요일 18시까지", (21, 9), None, "(12-21 09:00~12-24 13:00; 끝은 아직 오지 않아 지금까지)")):
                with self.subTest(said):
                    _hours, span, line = VC.login_window(f"{said} 로그인 실패")
                    self.assertEqual(line, said + words)
                    self.assertEqual(span[0], now.replace(day=start[0], hour=start[1]))
                    self.assertEqual(span[1], now if end is None else now.replace(day=end[0], hour=end[1]) - timedelta(milliseconds=1))
            # Further back than is read here, or an hour that is no hour: as it was, and said.
            self.assertIn("지난주 월요일보다 앞선 기간은 조회하지 않아", VC.login_window("12월 1일 9시부터 12월 3일 18시까지 로그인 실패")[2])
            self.assertIn("지난 24시간(", VC.login_window("9999년 12월 31일 9시부터 24시까지 로그인 실패")[2])                       # an OverflowError was raised
            self.assertIn("읽지 못함", VC.login_window("금요일 저녁부터 월요일 아침까지 로그인 실패")[2])


class TestOneReadingWithOperations(unittest.TestCase):

    def test_the_two_copies(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "vcf-ops-mcp", "src", "product_mcp", "weekspan.py")
        if not os.path.isfile(path):
            self.skipTest("vcf-ops-mcp not in this checkout")
        spec = importlib.util.spec_from_file_location("ops_weekspan", path)
        ops = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ops)
        for name in ("_LAST", "_THIS"):
            self.assertEqual(getattr(W, name), getattr(ops, name))
        for name in ("_SINCE", "_TO_YESTERDAY", "_BASE", "_NOT_A_WEEK", "_TURNED_DOWN"):
            self.assertEqual(getattr(W, name).pattern, getattr(ops, name).pattern, name)
        for text in LAST + THIS + SEVEN + tuple(t for t, _s, _e in OPEN):
            with self.subTest(text):
                self.assertEqual(W.kind(text), ops.kind(text))
                mine = W.span(text, TUESDAY)
                if mine:
                    self.assertEqual(tuple(int(t.timestamp() * 1000) for t in mine), ops.span(text, int(TUESDAY.timestamp() * 1000), KST))


if __name__ == "__main__":
    unittest.main()
