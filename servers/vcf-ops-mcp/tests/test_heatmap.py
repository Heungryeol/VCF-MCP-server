"""heatmap.py -- "db-01 CPU 히트맵" (이슈 #98, 2026-10-29). 평일 09~18시만 높은 VM: 그 칸들만 🟧/🟥."""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import sys
import unittest
import unittest.mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import heatmap                                   # noqa: E402
import test_slowdown as S                                         # noqa: E402

KST = dt.timezone(dt.timedelta(hours=9))
HOUR = 3600000


from product_mcp.tools import wire_len  # noqa: E402


class Lab(S.LabClient):
    """Hourly points stamped as Operations stamps them: at the last millisecond of their hour (the first daily point on 158
    reads 23:59 UTC), so the heatmap's cell is the hour the value is of."""
    STAMP = HOUR - 1


class HeatClient(Lab):
    KEYS = {"cpu|usage_average": lambda d, t: (90.0 if d.hour == 14 else 60.0) if (d.weekday() < 5 and 9 <= d.hour < 18) else 12.0,
            "mem|usage_average": lambda d, t: 40.0}


def svc():
    return S.lab_service(HeatClient())


class TestTheCalendarWeek(unittest.TestCase):
    """관리자 결정 2026-12-22: "지난주" 는 지난주 월~일, "이번 주" 는 월요일 0시부터 지금. 히트맵만 최근 7일·말없는 2주였다.
    Admin decision 2026-12-22 (weekspan.py): the heatmap alone drew "지난주" as the last seven days and "이번 주" as two weeks."""

    def ask(self, q, **kw):
        return S.run(svc().query(q, **kw))

    def test_last_week_is_its_monday_to_sunday_with_one_sample_a_cell(self):
        monday = dt.date(2026, 10, 26)                       # the clock is pinned on Tuesday 2026-10-27 13:00
        begin, sunday = monday - dt.timedelta(days=7), monday - dt.timedelta(days=1)
        for q in ("db-01 CPU 히트맵 지난주", "db-01 CPU 히트맵 저번 주", "db-01 CPU heatmap last week", "db-01 CPU 히트맵 이번 주 말고 지난주",
                  "db-01 CPU 히트맵 지난주 html 로"):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertIn(f"히트맵(heatmap) -- 지난주 월~일({begin:%m-%d}~{sunday:%m-%d} KST)", out["reply"])
                self.assertIn("칸당 표본 1~1개.", out["reply"])                  # 168 cells, none of them this week's
                self.assertIn("칸 하나는 지난주 월~일 그 요일·시의", out["reply"])
                self.assertEqual(out["next"][:2], ["db-01 CPU 히트맵 2주", "db-01 CPU 히트맵 한 달"])

    def test_the_last_hour_of_a_closed_week_is_drawn_whichever_way_it_is_stamped(self):
        """A roll-up is stamped at its end: Monday 00:00 is Sunday's 23:00-24:00, the sample a closed week lost (Codex)."""
        real = S.slowdown._series
        for stamp, peak in ((0, "일 23시 999%"), (-1, "일 23시 999%"), (1, "월 14시 90%"), (HOUR - 1, "월 14시 90%")):
            async def with_the_edge(svc_, rid, keys, begin, end, n, stamp=stamp):
                got = await real(svc_, rid, keys, begin, end, n)
                return {k: [p for p in v if p[0] < end - HOUR] + [(end + stamp, 999.0)] for k, v in got.items()}
            with self.subTest(stamp=stamp), unittest.mock.patch("product_mcp.slowdown._series", with_the_edge):
                self.assertIn(f"가장 높은 칸: {peak}", self.ask("db-01 CPU 히트맵 지난주")["reply"])

    def test_this_week_does_not_draw_last_sundays_last_hour(self):
        """An open window keeps its start too: Monday 00:00 is Sunday's 23:00-24:00, not this week's (Codex, #1176)."""
        real = S.slowdown._series
        for stamp, drawn in ((0, False), (-1, False), (1, True), (HOUR - 1, True)):
            async def with_the_edge(svc_, rid, keys, begin, end, n, stamp=stamp):
                got = await real(svc_, rid, keys, begin, end, n)
                return {k: [(begin + stamp, 999.0)] + [p for p in v if p[0] >= begin + HOUR] for k, v in got.items()}
            with self.subTest(stamp=stamp), unittest.mock.patch("product_mcp.slowdown._series", with_the_edge):
                reply = self.ask("db-01 CPU 히트맵 이번 주")["reply"]
                (self.assertIn if drawn else self.assertNotIn)("999%", reply)

    def test_before_monday_one_oclock_this_week_has_no_hour_yet(self):
        """Monday 00:30: "읽지 못했습니다" said a read had failed (QA P3). After 01:00, or for a week that has hours, it still does."""
        async def nothing(svc_, rid, keys, begin, end, n):
            return {}
        monday = dt.datetime(2026, 10, 26, tzinfo=dt.timezone(dt.timedelta(hours=9))).timestamp()
        for minutes, q, early in ((0, "이번 주", True), (30, "이번 주", True), (59, "금주", True), (60, "이번 주", False), (30, "지난주", False), (30, "2주", False),
                                  (30, "지난주부터", False)):
            with self.subTest(q=q, minutes=minutes), unittest.mock.patch("product_mcp.slowdown._series", nothing), \
                    unittest.mock.patch("time.time", return_value=monday + 60 * minutes):
                out = asyncio.run(svc().query(f"db-01 CPU 히트맵 {q}"))       # S.run would pin the clock back to Tuesday
                self.assertEqual(out["error"], "no_data")
                self.assertEqual("이번 주는 아직 끝난 1시간 구간이 없습니다" in out["suggested_reply"], early, out["suggested_reply"])
                self.assertEqual("읽지 못했습니다" in out["suggested_reply"], not early, out["suggested_reply"])

    def test_this_week_runs_from_monday_to_now_and_says_what_a_blank_is(self):
        for q in ("db-01 CPU 히트맵 이번 주", "db-01 CPU heatmap this week", "db-01 CPU 히트맵 금주"):
            with self.subTest(q=q):
                reply = self.ask(q)["reply"]
                self.assertIn("-- 이번 주 월요일부터(", reply)
                self.assertRegex(reply, r"168칸 중 \d+칸에 값\(빈 칸은 아직 안 온 시간이거나 모름, 0 이 아님\)")
        for q in ("db-01 CPU 히트맵 지난주부터", "db-01 CPU 히트맵 지난주와 이번 주"):
            with self.subTest(q=q):
                self.assertIn("-- 지난주 월요일부터(", self.ask(q)["reply"])

    def test_the_end_said_is_the_end_drawn(self):
        """"지난주부터 어제까지" 가 "지난주부터" 로 다시 지어져 오늘 표본이 섞였다(Codex P2). 첫 줄의 기간과 조회한 창을 견준다.
        Rebuilt as "지난주부터" it drew today's samples too: the head's dates are held to the window queried."""
        real, windows = S.slowdown._series, []

        async def seen(svc_, rid, keys, begin, end, n):
            windows.append((begin, end))
            return await real(svc_, rid, keys, begin, end, n)
        kst = dt.timezone(dt.timedelta(hours=9))
        for said, head, end in (("지난주부터 어제까지", "지난주부터 어제까지(10-19~10-26", "2026-10-27"), ("지난주부터 그제까지", "지난주부터 그제까지(10-19~10-25", "2026-10-26"),
                                ("이번 주 월요일까지", "이번 주 월요일까지(10-26~10-26", "2026-10-27"), ("지난주 월요일부터 금요일까지", "지난주 월요일부터 금요일까지(10-19~10-23", "2026-10-24"),
                                ("지난주 월요일부터", "지난주 월요일부터(10-19~10-27", "2026-10-27T13:00"), ("금요일부터 월요일까지", "금요일부터 월요일까지(10-23~10-26", "2026-10-27"),
                                ("지난주부터 이번 주 월요일까지", "지난주부터 이번 주 월요일까지(10-19~10-26", "2026-10-27"),
                                ("since last week until yesterday", "지난주 월요일부터(10-19~10-26", "2026-10-27"), ("지난주부터", "지난주 월요일부터(10-19~10-27", "2026-10-27T13:00"),
                                ("지난주", "지난주 월~일(10-19~10-25", "2026-10-26"), ("이번 주", "이번 주 월요일부터(10-26~10-27", "2026-10-27T13:00")):
            with self.subTest(said=said), unittest.mock.patch("product_mcp.slowdown._series", seen):
                windows.clear()
                self.assertIn(f"히트맵(heatmap) -- {head} KST)", self.ask(f"db-01 CPU 히트맵 {said}")["reply"])
                begin = dt.datetime.fromtimestamp(windows[0][0] / 1000, kst)
                self.assertEqual(f"{begin:%m-%d}", head.split("(")[1][:5])
                self.assertEqual(dt.datetime.fromtimestamp(windows[0][1] / 1000, kst), dt.datetime.fromisoformat(end).replace(tzinfo=kst))

    def test_an_end_not_read_is_asked_back(self):
        for said in ("지난주부터 수요일까지", "지난주부터 10월 20일까지", "지난주 월요일부터 금요일 아침까지", "월요일부터 금요일까지"):
            with self.subTest(said=said):
                out = self.ask(f"db-01 CPU 히트맵 {said}")
                self.assertEqual(out.get("error"), "period_not_offered")
                self.assertIn(f"'{said}' 부분을", out["suggested_reply"])
        self.assertIn("-- 지난 2주(", self.ask("db-01 CPU 히트맵 2주 이번 주 월요일까지")["reply"])          # a length said wins, as before
        chips = self.ask("db-01 히트맵 지난주부터 어제까지")["next"]
        self.assertEqual(chips, ["db-01 CPU 히트맵 지난주부터 어제까지", "db-01 메모리 히트맵 지난주부터 어제까지"])

    def test_a_length_or_a_week_not_read_as_the_calendar_keeps_its_days(self):
        for q, head in (("db-01 CPU 히트맵 1주", "지난 1주"), ("db-01 CPU 히트맵 지난 7일", "지난 1주"), ("db-01 CPU 히트맵 지난 1주", "지난 1주"),
                        ("db-01 CPU 히트맵 지난주 지난 7일", "지난 1주"), ("db-01 CPU 히트맵 이번 주 2주", "지난 2주"),
                        ("db-01 CPU 히트맵 이번 주 말고 한 달", "지난 4주"), ("db-01 CPU 히트맵 이번 주말", "지난 2주"), ("db-01 CPU 히트맵", "지난 2주"),
                        ("db-01 CPU 히트맵 지난주 대비", "최근 7일"), ("db-01 CPU 히트맵 지지난주", "최근 7일")):
            with self.subTest(q=q):
                self.assertIn(f"히트맵(heatmap) -- {head}(", self.ask(q)["reply"])
        for q in ("db-01 CPU 히트맵 지난주 말고 이번 주", "db-01 CPU 히트맵 지난주 한 달"):
            with self.subTest(q=q):
                self.assertEqual(self.ask(q).get("error"), "period_not_offered")

    def test_the_metric_chips_carry_the_week_said(self):
        for said in ("지난주", "이번 주", "지난주부터"):
            with self.subTest(said=said):
                chips = self.ask(f"db-01 히트맵 {said}")["next"]
                self.assertEqual(chips, [f"db-01 CPU 히트맵 {said}", f"db-01 메모리 히트맵 {said}"])

    def test_the_week_heads_fit_every_cap(self):
        for cap in (700, 1000, 1500, 2800):
            for q in ("db-01 CPU 히트맵 지난주", "db-01 CPU 히트맵 이번 주"):
                with self.subTest(cap=cap, q=q):
                    out = self.ask(q, budget=cap)
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertEqual("head only" in out["used"]["heatmap_mode"], cap == 700)


class TestRouting(unittest.TestCase):
    def test_heatmap_sentences_with_a_target(self):
        self.assertTrue(heatmap.asks("db-01 CPU 히트맵"))
        self.assertTrue(heatmap.asks("CPU 히트맵", name="db-01"))
        self.assertTrue(heatmap.asks("db-01 메모리 사용률 요일별 시간대 히트맵"))
        self.assertFalse(heatmap.asks("CPU 히트맵"))              # 대상 없음
        self.assertFalse(heatmap.asks("db-01 CPU 추이"))
        self.assertEqual(heatmap.metric_of("db-01 메모리 히트맵"), "mem")
        self.assertEqual(heatmap.metric_of("db-01 CPU heatmap"), "cpu")
        self.assertIsNone(heatmap.metric_of("db-01 히트맵"))
        self.assertEqual(heatmap.weeks_of("지난 4주 db-01 CPU 히트맵"), 4)
        self.assertEqual(heatmap.weeks_of("db-01 CPU 히트맵"), 2)
        self.assertEqual(heatmap.period_of("지난 30주 db-01 CPU 히트맵"), (2, "30주"))     # not one of the three: asked back

    def test_without_a_metric_it_asks_which(self):
        out = S.run(svc().query("db-01 히트맵"))
        self.assertEqual(out["error"], "metric_unknown")
        self.assertIn("db-01 CPU 히트맵", out["next"])


class TestTable(unittest.TestCase):
    def test_24_rows_7_columns_with_colour_and_value_and_the_peak_in_the_head(self):
        out = S.run(svc().query("db-01 CPU 히트맵"))
        self.assertTrue(out["ok"], out)
        reply = out["reply"]
        rows = [ln for ln in reply.split("\n") if ln.startswith("| ") and not ln.startswith("| 시")]
        self.assertEqual(len(rows), 24)
        self.assertEqual(rows[0].count(" | "), 7)
        self.assertIn("| 14 | ⚠️90 | ⚠️90 | ⚠️90 | ⚠️90 | ⚠️90 | ✅12 | ✅12 |", reply)
        self.assertIn("| 03 | ✅12 | ✅12 | ✅12 | ✅12 | ✅12 | ✅12 | ✅12 |", reply)
        self.assertIn("| 10 | 🔶60 |", reply)
        self.assertIn("색: ✅<50 🔶50~80 ⚠️80~95 🔴≥95", reply)
        self.assertIn("가장 높은 칸: 월 14시 90%", reply)
        # BRCM_EMOJI=modern: the 2019 circles for PCs whose emoji font has them (admin, 11-02).
        with unittest.mock.patch.dict(os.environ, {"BRCM_EMOJI": "modern"}):
            modern = S.run(svc().query("db-01 CPU 히트맵"))["reply"]
        self.assertIn("| 14 | 🟠90 | 🟠90 | 🟠90 | 🟠90 | 🟠90 | 🟢12 | 🟢12 |", modern)
        self.assertIn("| 10 | 🟡60 |", modern)
        self.assertIn("색: 🟢<50 🟡50~80 🟠80~95 🔴≥95", modern)
        self.assertNotIn("✅", modern)
        self.assertIn("지난 2주", reply)
        self.assertIn("칸당 표본 2~2개", reply)
        self.assertIn("db-01 메모리 히트맵", out["next"])
        self.assertLess(len(reply), 2400)
        self.assertEqual([m for m, _ in svc().client.calls], [])

    def test_a_reading_line_under_the_grid_in_every_mode(self):
        """dev-A 2026-11-04: every graph and chart gets a "읽는 법" line under it, as the line charts do."""
        mark = heatmap.CAPTION_MARK + "읽는 법: "
        table = S.run(svc().query("db-01 CPU 히트맵"))["reply"]
        self.assertTrue(table.rstrip().endswith("칸 하나는 지난 2주 그 요일·시의 평균(%)이고 색은 위에 적은 구간입니다."), table[-120:])
        self.assertIn("\n\n" + mark + "가로는 요일, 세로는 시(KST)", table)              # hours down, weekdays across
        html = S.run(svc().query("db-01 CPU 히트맵 html 로"))["reply"]
        self.assertIn("\n```\n\n" + mark + "가로는 요일, 세로는 시(KST)", html)
        wide = svc()
        wide.config.max_response_chars = 4000
        grid = S.run(wide.query("db-01 CPU 히트맵 mermaid 로"))["reply"]
        self.assertIn("\n```\n\n" + mark + "가로는 시(KST), 세로는 요일", grid)           # the mermaid grid is the other way round
        # Over the cap the grid falls back to the table, and the line goes with it (with the table's axes).
        over = S.run(svc().query("db-01 CPU 히트맵 mermaid 로"))["reply"]
        self.assertIn(mark + "가로는 요일, 세로는 시(KST)", over)
        self.assertNotIn("가로는 시(KST), 세로는 요일", over)
        # No numbers read off the grid besides the weeks the sentence asked for.
        four = S.run(svc().query("db-01 CPU 지난 4주 히트맵"))["reply"]
        self.assertIn("칸 하나는 지난 4주 그 요일·시의 평균", four)

    def test_one_stats_call_and_four_weeks_when_asked(self):
        s = svc()
        out = S.run(s.query("지난 4주 db-01 CPU 히트맵"))
        self.assertIn("지난 4주", out["reply"])
        self.assertIn("칸당 표본 4~4개", out["reply"])
        self.assertEqual([m for m, _ in s.client.calls], ["GET", "POST"])

    def test_memory_table_is_flat_green(self):
        out = S.run(svc().query("db-01 메모리 히트맵"))
        self.assertIn("메모리 사용률 히트맵", out["reply"])
        self.assertNotIn("🔶", out["reply"].split("\n\n", 1)[1])      # 표에는 없음(범례에는 있음)
        self.assertIn("| 14 | ✅40 |", out["reply"])


class TestTheFilledCellsAreSaid992(unittest.TestCase):
    """#992 item 2 (R989 P3-1): a key with values only on some cells left the rest blank with nothing said."""

    def test_a_sparse_key_says_how_many_of_the_168_cells_hold_a_value(self):
        class Sparse(Lab):
            KEYS = {"cpu|usage_average": lambda d, t: 70.0 if d.weekday() < 5 else None}
        out = S.run(S.lab_service(Sparse()).query("db-01 CPU 히트맵"))
        self.assertTrue(out["ok"], out)
        self.assertIn("168칸 중 120칸에 값(빈 칸은 0 이 아니라 모름)", out["reply"].split("\n")[0])

    def test_a_full_grid_says_nothing_more(self):
        out = S.run(svc().query("db-01 CPU 히트맵"))
        self.assertNotIn("168칸 중", out["reply"])
        # R1000 P3-2: one cell short is the boundary alignment (a 1-week grid asked off the hour).
        class OneShort(Lab):
            KEYS = {"cpu|usage_average": lambda d, t: None if (d.weekday(), d.hour) == (2, 3) else 50.0}
        out = S.run(S.lab_service(OneShort()).query("db-01 CPU 히트맵"))
        self.assertNotIn("168칸 중", out["reply"])
        self.assertNotIn("/168", out["reply"])

    def test_a_folded_rung_keeps_its_table_and_says_the_count_only_when_it_fits(self):
        # R1000 P2: at a 1,000 cap a sparse table lost to the longer head; P3-1: a folded cell shows no blank hour.
        class Sparse(Lab):
            KEYS = {"cpu|usage_average": lambda d, t: 70.0 if d.weekday() < 5 else None}
        for cap in (1000, 1500):
            with self.subTest(cap=cap):
                service = S.lab_service(Sparse())
                service.config.max_response_chars = cap
                out = S.run(service.query("db-01 CPU 히트맵"))
                self.assertLessEqual(wire_len(out), cap)
                self.assertNotIn("head only", out["used"]["heatmap_mode"])
                head = out["reply"].split("\n")[0]
                self.assertNotIn("빈 칸은", head)
                # R1000b P3-a: with room left the short form is there (removing it, or its cap re-check, now fails).
                self.assertRegex(out["used"]["heatmap_mode"], "folded|weekday/weekend")
                self.assertIn("값 있는 1시간 칸 120/168", head)


class TestTheAxisWordIsNotAPeriod(unittest.TestCase):
    """#590: CLAUDE.md 가 예문으로 든 "db-01 메모리 사용률 요일별 시간대 히트맵" 이 no_match
    ("time phrase '요일' was not understood")로 끝났다 -- "요일별" 은 히트맵의 축인데 못 읽은 기간으로 봤다.
    The documented example sentence was refused: the axis word "요일별" was taken for an unread period."""

    def ask(self, q):
        return S.run(svc().query(q))

    def test_the_documented_sentence_gets_the_table(self):
        for q in ("db-01 메모리 사용률 요일별 시간대 히트맵", "db-01 메모리 요일별 히트맵",
                  "db-01 CPU 요일별 시간대 히트맵", "db-01 CPU 요일×시 히트맵", "db-01 CPU weekday by hour heatmap"):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertNotIn("error", out)
                self.assertIn("히트맵(heatmap) -- 지난 2주", out["reply"])

    def test_a_real_period_beside_the_axis_word_is_still_refused_when_unread(self):
        self.assertIn("지난 4주", self.ask("지난 4주 db-01 CPU 요일별 히트맵")["reply"])
        out = self.ask("db-01 CPU 요일별 히트맵 2일 전")                    # the axis word is gone, the unread period is not
        self.assertEqual(out.get("error"), "no_match")
        self.assertIn("2일 전", str(out.get("detail")))

    def test_a_sentence_the_heatmap_does_not_take_is_refused_as_before(self):
        # 독립 QA 594-1: 대상 이름이 없는 "… 요일별 히트맵" 은 히트맵 경로가 받지 않는다. 축 낱말만 빠지고 나면
        # 현재값 순위·클러스터 7일 추이·"진행 중 알람 0건" 으로 샜다 -- 요일과 무관한 답이 거절보다 나쁘다.
        # QA 594-1: with no object the heatmap route does not take the sentence; with only the axis word removed it
        # leaked into a current ranking, the 7-day cluster trend and "0 active alerts".
        for q in ("VM CPU 사용률 요일별 히트맵 상위 5개", "요일별 시간대 CPU 사용률 높은 VM 5대",
                  "호스트 메모리 사용률 요일별 히트맵", "전체 리소스 사용량 추이 요일별 히트맵",
                  "전체 리소스 사용량(CPU, Memory) 추이 요일별 시간대", "알림 요일별 히트맵",
                  "요일별 시간대 알림 추이", "클러스터 CPU 요일별 히트맵", "CPU 요일별 히트맵"):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertEqual(out.get("error"), "no_match", str(out)[:200])
                self.assertIn("요일", str(out.get("detail")))
        self.assertEqual(heatmap.without_axis_words("VM CPU 사용률 요일별 히트맵 상위 5개"),
                         "VM CPU 사용률 요일별 히트맵 상위 5개")
        self.assertNotIn("요일", heatmap.without_axis_words("CPU 요일별 히트맵", name="db-01"))   # the name in its own slot

    def test_without_a_heatmap_the_word_is_still_an_unread_period(self):
        # 히트맵이 아닌 지표 질문의 "요일별" 은 전과 같이 거절한다 -- 기본 기간으로 바꿔 답하지 않는다.
        out = self.ask("db-01 요일별 CPU 사용률")
        self.assertEqual(out.get("error"), "no_match")

    def test_only_the_axis_words_are_removed(self):
        self.assertEqual(heatmap.without_axis_words("db-01 지난주 수요일 CPU 사용률"), "db-01 지난주 수요일 CPU 사용률")
        self.assertNotIn("요일", heatmap.without_axis_words("db-01 메모리 사용률 요일별 시간대 히트맵"))
        self.assertIn("수요일", heatmap.without_axis_words("db-01 지난주 수요일 요일별 히트맵"))


class TestFoldKeepsThePeak391(unittest.TestCase):
    """#391 M7: 접기가 2시간 평균이라 96·12 가 54(🔶)가 되어 🔴 칸이 사라지고, 머리줄 "가장 높은 칸: 14시 96%" 와 표가
    다른 말을 했다. 접은 칸은 그 시간들 중 가장 높은 칸이다.
    #391 M7: folding by two-hour means turned 96 and 12 into 54 and contradicted the head line's peak."""

    class Spike(Lab):
        KEYS = {"cpu|usage_average": lambda d, t: 96.0 if (d.weekday() < 5 and d.hour == 14) else 12.0,
                "mem|usage_average": lambda d, t: 40.0}

    def test_every_folded_rung_shows_the_head_lines_peak_in_its_colour(self):
        from product_mcp.tools import wire_len
        for cap in (1_500, 1_200, 1_000):
            with self.subTest(cap=cap):
                out = S.run(S.lab_service(self.Spike()).query("db-01 CPU 히트맵", budget=cap))
                self.assertLessEqual(wire_len(out), cap)
                self.assertIn("가장 높은 칸: 월 14시 96%", out["reply"])
                self.assertIn("folded" if cap > 1_000 else "weekday/weekend", out["used"]["heatmap_mode"])
                self.assertIn(f"{heatmap.glyphs()[3]}96", out["reply"])
                self.assertNotIn("54", out["reply"].split("\n\n")[1])

    def test_a_cell_is_coloured_by_the_number_it_prints(self):
        # M7 QA L3: 94.6 은 "95" 로 찍히는데 색은 ⚠️ 였다 -- 범례는 🔴≥95.
        self.assertIn(f"{heatmap.glyphs()[3]}95", heatmap.table({(0, 0): (94.6, 2)}))
        self.assertIn(f"{heatmap.glyphs()[2]}94", heatmap.table({(0, 0): (94.4, 2)}))

    def test_fold_keeps_the_highest_hour_and_adds_the_samples(self):
        grid = {(0, 14): (96.0, 2), (0, 15): (12.0, 2), (5, 14): (12.0, 2)}
        self.assertEqual(heatmap.fold(grid)[(0, 14)], (96.0, 4))
        self.assertEqual(heatmap.fold(grid, 4)[(0, 12)], (96.0, 4))
        self.assertEqual(heatmap.fold_week(grid)[(0, 14)], (96.0, 2))
        self.assertEqual(heatmap.fold_week(grid)[(1, 14)], (12.0, 2))



class TestTheNameAndTheWeekendAreNotAPeriod599(unittest.TestCase):
    """#599: "esx08 주말 CPU 히트맵" 이 "지난 8주", "db-01 주말 CPU 히트맵" 이 "지난 1주" 로 답했다 -- 이름 끝 숫자와
    "주말" 의 "주" 를 "N주" 로 이어 읽었다. 기간을 말한 적이 없는데 말없이 바뀌었다.
    The tail of the name and the "주" of "주말" (weekend) were read together as "N weeks": a period nobody asked for."""

    def ask(self, q):
        return S.run(svc().query(q))

    def test_the_tail_of_a_name_is_not_a_number_of_weeks(self):
        for q in ("esx08 주말 CPU 히트맵", "db-01 주말 CPU 히트맵", "esx-1 주 CPU 히트맵", "db-01 CPU 히트맵 2주기",
                  "db-01 CPU 히트맵 이번 주말"):
            with self.subTest(q=q):
                self.assertEqual(heatmap.weeks_of(q), heatmap.DEFAULT_WEEKS)
        self.assertIn("지난 2주", self.ask("db-01 주말 CPU 히트맵")["reply"])

    def test_the_three_periods_are_read_however_they_are_said(self):
        # 관리자 2026-11-13: 기간은 1주·2주·한 달 셋뿐. / Three periods only: one week, two weeks, one month.
        for q, n in (("db-01 CPU 히트맵 1주", 1), ("db-01 CPU 히트맵 일주일", 1), ("db-01 CPU 히트맵 한 주", 1),
                     ("db-01 CPU 히트맵 지난 7일", 1), ("db-01 CPU heatmap last 1 week", 1),
                     ("db-01 CPU 히트맵 2주", 2), ("지난 2주 db-01 CPU 히트맵", 2), ("db-01 CPU 히트맵 지난 14일", 2),
                     ("db-01 CPU 히트맵 for the last 14 days", 2), ("db-01 CPU 히트맵 보름", 2),
                     ("db-01 CPU 히트맵 한 달", 4), ("db-01 CPU 히트맵 최근 한 달", 4), ("db-01 CPU 히트맵 지난달", 4),
                     ("db-01 CPU 히트맵 1개월", 4), ("db-01 CPU 히트맵 지난 4주", 4), ("지난4주 db-01 CPU 히트맵", 4),
                     ("db-01 CPU 히트맵 지난 30일", 4), ("db-01 CPU 히트맵 지난 28일", 4),
                     ("db-01 CPU heatmap last month", 4), ("db-01 주말 CPU 히트맵 4주", 4),
                     ("db-01 CPU 히트맵 지난 4주 어제 포함", 4)):
            with self.subTest(q=q):
                self.assertIn(f"히트맵(heatmap) -- 지난 {n}주", self.ask(q).get("reply", ""), q)

    def test_a_row_of_punctuation_behind_the_period_does_not_stall_the_answer(self):
        # Review R611-1: "+" inside the repeated group backtracked exponentially -- 26 dots took 15.8 s, and this
        # runs on the server's event loop, so one such sentence stalled every other question.
        import time
        for tail in ("." * 200, "-" * 200, "…" * 200, ".-" * 100, "9" * 5000 + "주"):
            with self.subTest(tail=tail[:4]):
                t = time.monotonic()
                heatmap.period_of("db-01 CPU 히트맵 2주" + tail + " 그래프 말고", "db-01")
                self.assertLess(time.monotonic() - t, 1.0)
        self.assertIn("지난 2주", self.ask("db-01 CPU 히트맵 2주... 보여줘")["reply"])

    def test_a_long_number_is_still_another_period_and_asked_back(self):
        # Review R611-15: a three-digit bound read "1000주" as no period at all and drew two weeks unasked.
        for q, said in (("db-01 CPU 히트맵 1000주", "1000주"), ("db-01 CPU 히트맵 지난 1000일", "지난 1000일"),
                        ("db-01 CPU 히트맵 1000-2주", "1000-2주")):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertEqual(out.get("error"), "period_not_offered", str(out)[:200])
                self.assertIn(f"'{said}'", out["suggested_reply"])

    def test_asking_back_costs_no_operations_call(self):
        # Review R611-8: the question back is decided from the sentence alone; nothing is read to ask it.
        for q in ("db-01 CPU 히트맵 3주간", "db-01 CPU 히트맵 2주 말고 한 달", "db-01 CPU 히트맵 2주 말고"):
            with self.subTest(q=q):
                s = svc()
                out = S.run(s.query(q))
                self.assertNotIn("reply", out, str(out)[:200])
                self.assertEqual([m for m, _ in s.client.calls], [])

    def test_another_period_said_as_a_number_is_asked_back_with_the_three_choices(self):
        for q, said in (("db-01 CPU 히트맵 3주간", "3주"), ("db-01 8주 CPU 히트맵", "8주"),
                        ("db-01 CPU heatmap last 6 weeks", "6 weeks"), ("db-01 CPU 히트맵 지난 3일", "지난 3일"),
                        ("db-01 CPU 히트맵 최근 90일", "최근 90일"), ("db-01 CPU 히트맵 지난 3개월", "3개월"),
                        ("db-01 메모리 히트맵 6개월", "6개월")):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertEqual(out.get("error"), "period_not_offered", str(out)[:200])
                self.assertIn(f"'{said}'", out["suggested_reply"])
                self.assertIn("1주·2주·한 달", out["suggested_reply"])
                self.assertNotIn("reply", out)
                self.assertEqual(len(out["next"]), 3)
                for chip, n in zip(out["next"], (1, 2, 4)):               # each choice, pressed, draws that period
                    self.assertIn(f"히트맵(heatmap) -- 지난 {n}주", self.ask(chip).get("reply", ""), chip)

    def test_every_answer_says_the_three_choices_and_offers_the_other_two(self):
        for q, others in (("db-01 CPU 히트맵", (1, 4)), ("db-01 CPU 히트맵 1주", (2, 4)), ("db-01 메모리 히트맵 한 달", (1, 2))):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertIn(heatmap.GUIDE, out["reply"].splitlines()[0])
                word = "메모리" if "메모리" in q else "CPU"
                self.assertEqual(out["next"][:2], [f"db-01 {word} 히트맵 {heatmap.CHOICE_WORDS[n]}" for n in others])
                for chip, n in zip(out["next"][:2], others):
                    self.assertIn(f"히트맵(heatmap) -- 지난 {n}주", self.ask(chip).get("reply", ""), chip)
                self.assertIn("히트맵(heatmap)", self.ask(out["next"][2]).get("reply", ""))

    def test_a_period_word_it_does_not_know_is_drawn_as_the_default_and_never_refused(self):
        # 되묻기 목록이 두 번의 QA 에서 멀쩡한 문장을 거절했다(611-1, 611-R2-1) -- 이제 숫자로 분명한 것만 되묻는다.
        # The ask-back list refused good sentences in two QA rounds; only a plain number is asked back now.
        for q in ("db-01 CPU 히트맵 24시간 전체", "db-01 CPU 히트맵 24시간 전부 보여줘", "db-01 CPU 히트맵 7일간 요일별",
                  "db-01 CPU 히트맵 어제", "db-01 CPU 히트맵 지난 분기", "db-01 CPU 히트맵 10월", "db-01 CPU 히트맵 지난 24시간"):
            with self.subTest(q=q):
                self.assertIn("히트맵(heatmap) -- 지난 2주", self.ask(q).get("reply", ""), q)

    def test_the_axes_and_the_roll_up_said_back_are_not_a_period(self):
        # 독립 QA 611-1: 머리줄이 스스로 "1시간 롤업·요일×시" 라고 한다 -- 그 말을 되받은 문장을 거절했다(main 은 표).
        # QA 611-1: the head line itself says "1시간 롤업, 요일×시"; sentences saying it back were refused.
        for q in ("db-01 CPU 히트맵 1시간 단위", "db-01 CPU 히트맵 1시간 간격으로", "db-01 CPU 히트맵 1시간 평균",
                  "db-01 CPU 히트맵 2시간 단위로 접어서", "db-01 CPU 히트맵 24시간 x 7일", "db-01 CPU 히트맵 7일 x 24시",
                  "db-01 CPU 히트맵 하루 24시간", "db-01 CPU heatmap 24 hours x 7 days", "db-01 CPU 히트맵 1시간 롤업",
                  "db-01 CPU 히트맵 30일 평균", "오늘 db-01 CPU 히트맵 좀 보여줘", "db-01 어제부터 느려 CPU 히트맵"):
            with self.subTest(q=q):
                self.assertIn("히트맵(heatmap) -- 지난 2주", self.ask(q).get("reply", ""), q)

    def test_a_sentence_that_turns_one_period_down_is_asked_to_say_one_plainly(self):
        # 관리자 2026-11-14: "말고·대신" 이 있으면 어느 쪽인지 짐작하지 않고, 그 말을 빼고 세 기간 중 하나를 말해 달라고 한다.
        # 짐작하던 두 회차에서 "4 weeks instead of 2 weeks" 가 2주, "1주일 말고 한 달로" 가 엉뚱한 되묻기였다(611-R4-1·R4-2).
        # Admin 2026-11-14: a "not X but Y" sentence is not guessed; it is asked again without that word.
        for q, word in (("db-01 CPU 히트맵 2주 말고 한 달로", "말고"), ("db-01 CPU 히트맵 1주 대신 한 달", "대신"),
                        ("db-01 CPU 히트맵 3주 말고 한 달로", "말고"), ("db-01 CPU 히트맵 2주가 아니라 일주일", "아니라"),
                        ("db-01 CPU 히트맵 1주일 말고 한 달로", "말고"), ("db-01 CPU 히트맵 2주치 말고 한 달치", "말고"),
                        ("db-01 CPU heatmap 4 weeks instead of 2 weeks", "instead"),
                        ("db-01 CPU heatmap 1 week instead", "instead"), ("db-01 CPU 히트맵 한 달 아닌 1주로", "아닌")):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertEqual(out.get("error"), "period_not_offered", str(out)[:200])
                self.assertIn(f"'{word}' 을(를) 빼고 1주·2주·한 달 가운데 하나만 말해 주세요", out["suggested_reply"])
                self.assertNotIn("reply", out)
                self.assertEqual(out["next"], ["db-01 CPU 히트맵 1주", "db-01 CPU 히트맵 2주", "db-01 CPU 히트맵 한 달"])
        # 기간 말이 없으면 이 낱말은 기간과 상관없다 / without a period the word is about something else
        self.assertIn("히트맵(heatmap) -- 지난 2주", self.ask("db-01 메모리 말고 CPU 히트맵").get("reply", ""))

    def asked_to_drop(self, q, word):
        out = self.ask(q)
        self.assertEqual(out.get("error"), "period_not_offered", str(out)[:200])
        self.assertIn(f"'{word}' 을(를) 빼고 1주·2주·한 달 가운데 하나만 말해 주세요", out["suggested_reply"])
        self.assertNotIn("reply", out)
        self.assertEqual(len(out["next"]), 3)

    def test_a_turning_word_in_a_sentence_with_two_periods_is_asked_back(self):
        # 관리자 2026-11-14 07:45 (가): 기간 말이 둘 이상이면 그 낱말이 어디에 있든 되묻는다 -- R3-1·R4-1·R4-2 의 문장 전부.
        # Case (a): two or more periods and a turning word anywhere -- every sentence of R3-1, R4-1 and R4-2.
        for q, word in (("db-01 CPU 히트맵 2주 말고 한 달", "말고"), ("db-01 CPU 히트맵 한 달 대신 1주로", "대신"),
                        ("db-01 CPU 히트맵 2주일 말고 한 달", "말고"), ("db-01 CPU 히트맵 2주간 말고 한 달", "말고"),
                        ("db-01 CPU 히트맵 2주는 아니고 한 달", "아니고"), ("db-01 메모리 히트맵 보름 빼고 지난달", "빼고"),
                        ("db-01 CPU heatmap 1 week instead of 2 weeks", "instead"),
                        ("db-01 CPU heatmap one month rather than two weeks", "rather than"),
                        ("db-01 CPU 히트맵 6개월 말고 한 달", "말고"), ("지난 2주 대신 지난달 db-01 CPU 히트맵", "대신"),
                        ("db-01 CPU 히트맵 한 달로, 2주 그래프 말고 표로", "말고"),
                        ("db-01 CPU heatmap instead of a graph, 1 week or one month", "instead")):
            with self.subTest(q=q):
                self.asked_to_drop(q, word)

    def test_a_turning_word_right_behind_the_one_period_is_asked_back(self):
        # (나): 기간 말이 하나여도 그 낱말이 바로 뒤(공백·조사·기간 말의 꼬리뿐)면 그 기간을 물리친 것이다.
        # Case (b): one period, and the word right behind it (spaces, a particle, the period's own tail) turns it down.
        for q, word in (("db-01 CPU 히트맵 2주 말고", "말고"), ("db-01 CPU 히트맵 한 달 대신 뭐가 있어?", "대신"),
                        ("db-01 CPU 히트맵 1주 아닌 걸로", "아닌"), ("db-01 CPU 히트맵 2주로 말고", "말고"),
                        ("db-01 CPU 히트맵 2주는 말고", "말고"), ("db-01 CPU 히트맵 2주가 아니라 더 길게", "아니라"),
                        ("db-01 CPU 히트맵 한 달이 아닌 기간으로", "아닌"), ("db-01 CPU 히트맵 한 달은 빼고", "빼고"),
                        ("db-01 CPU 히트맵 2주만 아니고", "아니고"), ("db-01 CPU 히트맵 2주도 말고", "말고"),
                        ("db-01 CPU 히트맵 2주를 빼고", "빼고"), ("db-01 CPU 히트맵 1주일 말고 다른 기간", "말고"),
                        ("db-01 CPU 히트맵 2주치 말고", "말고"), ("db-01 CPU 히트맵 한 달 동안 말고", "말고"),
                        ("db-01 CPU 히트맵 3주 말고", "말고"), ("2주 말고 db-01 메모리 히트맵", "말고"),
                        ("db-01 CPU heatmap 1 week instead", "instead"),
                        ("db-01 CPU heatmap 2 weeks rather than the default", "rather than")):
            with self.subTest(q=q):
                self.asked_to_drop(q, word)

    def test_a_turning_word_about_something_else_draws_the_one_period_said(self):
        # 독립 재QA 611-R5-1: 지표·대상·형식·요약 지시에 붙은 "말고·대신·빼고" 까지 되물어 25문장이 전부 되묻기였다.
        # 기간 말이 하나이고 그 낱말이 바로 뒤가 아니면 고를 것이 없다 -- 그 기간으로 그린다(바로 앞 "기본 말고 한 달" 도).
        # Re-QA 611-R5-1: the word on a metric, an object, a format or "do not summarise" was asked back too, 25 of 25.
        # One period and the word not right behind it leaves nothing to choose: that period is drawn.
        for q, n in (("db-01 CPU 히트맵 한 달, 요약하지 말고 표로", 4), ("db-01 CPU 그래프 말고 히트맵 1주", 1),
                     ("db-01 CPU 히트맵 2주 다른 건 빼고", 2), ("db-01 CPU 히트맵 주말 빼고 2주", 2),
                     ("db-01 CPU 히트맵 html 대신 표로 한 달", 4), ("db-01 CPU 히트맵 기본 말고 한 달", 4),
                     ("db-01 메모리 말고 CPU 히트맵 1주", 1), ("db-01 CPU 히트맵 1주, 그래프가 아니라 표로", 1),
                     ("db-01 CPU 히트맵 한 달 mermaid 아닌 html 로", 4), ("db-01 CPU 히트맵 2주 표로, 요약은 빼고", 2),
                     ("db-01 추이 대신 CPU 히트맵 한 달", 4), ("db-01 CPU 히트맵 한 달, 줄이지 말고 전부", 4),
                     ("db-01 CPU heatmap 1 week, table instead of html", 1),
                     ("db-01 CPU heatmap instead of a trend chart, one month", 4),
                     ("db-01 CPU 히트맵 10일 말고 2주", 2)):
            with self.subTest(q=q):
                self.assertIn(f"히트맵(heatmap) -- 지난 {n}주", self.ask(q).get("reply", ""), q)
        # 대상에 붙은 "대신" (어느 대상인지는 611-R5-4, 여기서는 기간만) / the word on the object; only the period is ours
        self.assertEqual(heatmap.period_of("esx08 대신 db-01 CPU 히트맵 2주", "esx08"), (2, ""))
        # 그리지 않는 기간은 그 낱말이 딴 데 있어도 제 문구로 되묻는다 / an unoffered period keeps its own ask-back
        out = self.ask("db-01 CPU 히트맵 3주, 요약하지 말고 표로")
        self.assertEqual(out.get("error"), "period_not_offered")
        self.assertIn("'3주' 은(는) 그리지 않습니다", out["suggested_reply"])

    def test_not_is_no_turning_word(self):
        # 611-R5-2: "not" 은 결정 목록에 없는데 "do not summarize" 를 되물었다. / "not" is not in the decision.
        for q, n in (("db-01 CPU heatmap 1 week, do not summarize", 1), ("db-01 CPU heatmap 2 weeks not folded", 2),
                     ("db-01 CPU heatmap one month not as html", 4)):
            with self.subTest(q=q):
                self.assertIn(f"히트맵(heatmap) -- 지난 {n}주", self.ask(q).get("reply", ""), q)
        # 기간 둘은 "not" 이 기간 바로 앞이 아니어도 되묻는다 / two periods are still asked back, as two at once
        self.assertIn("한 번에 한 기간만", self.ask("db-01 CPU heatmap 2 weeks or a month, do not fold")["suggested_reply"])

    def test_the_word_behind_the_period_turns_it_down_through_whatever_only_points_at_the_period(self):
        # 611-R6-1: 조사 하나만 받아, 겹조사·의존명사·따옴표가 끼면 물리친 바로 그 기간으로 그렸다("한 달로는 말고" 가 한 달).
        # Re-QA 611-R6-1: only one particle was taken, so a stacked particle, a pointer noun or a quote in between
        # drew the very period that was turned down ("한 달로는 말고" drew a month).
        for q, word in (
                # 겹조사 / stacked particles
                ("db-01 CPU 히트맵 2주로는 말고", "말고"), ("db-01 CPU 히트맵 한 달로는 말고", "말고"),
                ("db-01 CPU 히트맵 2주로만 말고", "말고"), ("db-01 CPU 히트맵 2주만은 빼고", "빼고"),
                ("db-01 CPU 히트맵 2주까지는 말고", "말고"), ("db-01 CPU 히트맵 2주까지 말고", "말고"),
                ("db-01 CPU 히트맵 1주랑은 말고", "말고"), ("db-01 CPU 히트맵 1주는요 말고", "말고"),
                ("db-01 CPU 히트맵 한 달이나 그런 건 말고", "말고"),
                # 기간 말의 꼬리 / the period's own tail
                ("db-01 CPU 히트맵 2주짜리 말고", "말고"), ("db-01 CPU 히트맵 2주분 말고", "말고"),
                ("db-01 CPU 히트맵 2주일치 말고", "말고"), ("db-01 CPU 히트맵 2주간은 말고", "말고"),
                # 기간을 가리키는 말 / words that point at the period
                ("db-01 CPU 히트맵 2주 거 말고", "말고"), ("db-01 CPU 히트맵 1주 것 말고", "말고"),
                ("db-01 CPU 히트맵 2주 그거 말고", "말고"), ("db-01 CPU 히트맵 2주 기준 말고", "말고"),
                ("db-01 CPU 히트맵 2주 단위 말고", "말고"), ("db-01 CPU 히트맵 2주 정도 말고", "말고"),
                ("db-01 메모리 히트맵 지난 30일 기준은 빼고", "빼고"), ("db-01 CPU 히트맵 지난주 것은 빼고", "빼고"),
                ("db-01 CPU 히트맵 2주 동안의 것 말고", "말고"),
                # 따옴표·괄호 / quotes and brackets
                ('db-01 CPU 히트맵 "2주" 말고', "말고"), ("db-01 CPU 히트맵 (2주) 말고", "말고"),
                ("db-01 CPU 히트맵 '한 달' 대신", "대신"),
                # "히트맵"·"표"·쉼표·마침표·줄표: 그 낱말로 끝나거나 "다른 기간" 이 따를 때만
                # "히트맵", "표", a comma, a full stop, a dash: only when the sentence ends there or "다른 기간" follows
                ("db-01 CPU 히트맵 한 달, 빼고", "빼고"), ("db-01 CPU 히트맵 2주 — 말고", "말고"),
                ("db-01 CPU 2주 히트맵 말고", "말고"), ("db-01 CPU 히트맵 한 달 표는 빼고요", "빼고"),
                ("db-01 CPU 히트맵 2주, 말고 다른 기간으로", "말고"), ("db-01 CPU 히트맵 2주. 말고 다른 거", "말고"),
                ("db-01 CPU 히트맵 한 달 ... 대신 다른 기간", "대신"), ("db-01 CPU 2주 히트맵 말고 다른 기간", "말고"),
                # 다른 말이 끼어도 낱말 바로 앞이 지시어이고 거기서 끝남 / a pointer right before the word, at the end
                ("db-01 CPU 히트맵 한 달은 너무 길어 그건 말고", "말고")):
            with self.subTest(q=q):
                self.asked_to_drop(q, word)

    def test_another_period_asked_for_after_the_word_turns_the_period_down(self):
        # (나)②: 사이에 무엇이 끼었든 낱말 뒤에 "다른 기간·다른 걸·something longer" 가 오면 그 기간을 물리친 것이다.
        # Case (b)2: whatever sits between, "another period" right after the word turns the one period down.
        for q, word in (("db-01 CPU 히트맵 1주 표는 말고 다른 기간", "말고"),
                        ("db-01 CPU 히트맵 한 달 히트맵 대신 다른 기간으로", "대신"),
                        ("db-01 CPU 히트맵 한 달 mermaid 말고 다른 걸로", "말고"),
                        ("db-01 CPU heatmap 2 weeks, instead give me something longer", "instead"),
                        ("db-01 CPU heatmap a month, table instead, another period please", "instead")):
            with self.subTest(q=q):
                self.asked_to_drop(q, word)
        # 낱말이 기간 말 앞이면 ②가 아니다 / not when the word is in front of the period
        self.assertIn("-- 지난 1주", self.ask("db-01 CPU 그래프 말고 다른 걸로 히트맵 1주").get("reply", ""))

    def test_the_english_word_in_front_of_the_period_turns_it_down(self):
        # 611-R6-2·R6-3, 관리자 11-14 08:00: 영어는 낱말이 앞에 온다 -- 뒤만 보아 "rather than a month" 가 한 달로 그려졌다.
        # "not" 은 기간 바로 앞일 때만이다. / English puts the word first; looking behind only drew a month for
        # "rather than a month". "not" counts only right before the period.
        for q, word in (("db-01 CPU heatmap instead of 2 weeks", "instead"),
                        ("db-01 CPU heatmap instead of the last 2 weeks", "instead"),
                        ("db-01 CPU heatmap rather than a month", "rather than"),
                        ("db-01 memory heatmap rather than the past 7 days", "rather than"),
                        ("db-01 CPU heatmap not a month", "not"), ("db-01 CPU heatmap not 1 week", "not"),
                        ("db-01 CPU heatmap, no, not last week", "not"), ("db-01 CPU heatmap NOT the last month", "not"),
                        ("db-01 CPU heatmap 2 weeks, not a month", "not"),
                        ("db-01 CPU heatmap not 2 weeks but a month", "not"), ("db-01 CPU heatmap not 3 weeks", "not")):
            with self.subTest(q=q):
                self.asked_to_drop(q, word)
        for q, n in (("db-01 CPU heatmap 2 weeks is not what I want", 2), ("db-01 CPU heatmap 2 weeks, not memory", 2),
                     ("db-01 CPU heatmap not memory 1 week", 1), ("db-01 CPU heatmap not as a table, one month", 4),
                     ("db-01 CPU heatmap instead of the line chart, 1 week", 1),
                     ("db-01 memory heatmap rather than a line chart, 1 week", 1),
                     ("show db-01 CPU heatmap instead of the trend for a month", 4)):
            with self.subTest(q=q):
                self.assertIn(f"히트맵(heatmap) -- 지난 {n}주", self.ask(q).get("reply", ""), q)

    def test_do_not_verb_is_never_a_period_turned_down(self):
        # (나)④: "~지 말고" 는 동사 부정이다 -- 뒤에 무엇이 와도 기간을 물리친 것이 아니다. "까지 말고" 는 조사라 다르다.
        # Case (b)4: "~지 말고" negates a verb, whatever follows; "까지 말고" is a particle and still asks.
        for q, n in (("db-01 CPU 히트맵 한 달 요약하지 말고", 4), ("db-01 CPU 히트맵 한 달 동안 접지 말고", 4),
                     ("db-01 CPU 히트맵 2주 줄이지 말고 다른 것도 다", 2), ("db-01 메모리 히트맵 한 달, 줄이지 말고 전부", 4),
                     ("db-01 CPU 히트맵 1주 그건 접지 말고", 1)):
            with self.subTest(q=q):
                self.assertIn(f"히트맵(heatmap) -- 지난 {n}주", self.ask(q).get("reply", ""), q)
        self.asked_to_drop("db-01 CPU 히트맵 2주까지 말고", "말고")

    def test_one_period_said_twice_is_one_period(self):
        # 611-R6-4: "한 달(4주)" 를 기간 둘로 세어 "요약하지 말고" 를 되물었다. / Counted as two periods and asked back.
        for q, n in (("db-01 CPU 히트맵 한 달(4주) 요약하지 말고 표로", 4), ("db-01 CPU 히트맵 지난 7일 1주 요약 말고 표", 1),
                     ("db-01 CPU 히트맵 지난 한 달 4주 평균 대신 최대", 4), ("db-01 CPU 히트맵 일주일(1주) html 대신 표", 1)):
            with self.subTest(q=q):
                self.assertIn(f"히트맵(heatmap) -- 지난 {n}주", self.ask(q).get("reply", ""), q)
        self.asked_to_drop("db-01 CPU 히트맵 한 달(4주) 말고", "말고")       # ... and is still turned down as one

    def test_a_weekend_word_that_goes_on_with_gu_is_still_a_weekend(self):
        # re-QA 611-R7-1: "말구" is not a turning word, so an exception for it bought nothing and read
        # "지난 주말구간" as last week -- 2 weeks silently became 1.
        for q in ("db-01 지난 주말구간 CPU 히트맵", "db-01 한 주말구간 CPU 히트맵", "db-01 지난 주말구경 시간대 CPU 히트맵"):
            with self.subTest(q=q):
                self.assertEqual(heatmap.period_of(q, "db-01"), (2, ""))

    def test_a_turning_word_written_onto_the_period_is_not_a_weekend(self):
        # 611-R6-5: "2주말고" 의 "주말" 을 주말로 읽어 기간이 사라지고 말없이 2주였다. #599 의 "주말" 은 그대로여야 한다.
        # Re-QA 611-R6-5: "2주말고" lost its period to "주말" (weekend) and silently drew the default.
        for q in ("db-01 CPU 히트맵 2주말고", "db-01 CPU 히트맵 1주말고요", "db-01 CPU 히트맵 1주말고요 다른 걸로",
                  "db-01 CPU 히트맵 지난주말고", "db-01 CPU 히트맵 두 주말고", "db-01 CPU 히트맵 2주말고 1주",
                  "db-01 CPU 히트맵 3주말고"):
            with self.subTest(q=q):
                self.asked_to_drop(q, "말고")
        self.assertEqual(heatmap.period_of("esx08 주말 CPU 히트맵"), (2, ""))
        for q, n in (("db-01 주말 CPU 히트맵", 2), ("db-01 CPU 히트맵 이번 주말", 2), ("db-01 CPU 히트맵 주말 빼고 2주", 2),
                     ("db-01 CPU 히트맵 주말에 높은 시간", 2), ("db-01 CPU 히트맵 주말 동안", 2),
                     ("db-01 CPU 히트맵 1주말 추이 말고", 2), ("db-01 메모리 히트맵 주말은 빼고 한 달", 4)):
            with self.subTest(q=q):
                self.assertIn(f"히트맵(heatmap) -- 지난 {n}주", self.ask(q).get("reply", ""), q)

    def test_a_word_between_that_can_be_what_is_turned_down_draws_the_period(self):
        # 611-R6 의 "그려야 할 것": ①의 사이 낱말을 넓혀도 형식·지표·요일·요약에 붙은 낱말은 되묻지 않는다.
        # Widening what may sit between must not ask back where the word is on a format, a metric, weekdays or a summary.
        for q, n in (("db-01 CPU 히트맵 1주 표 말고 html 로", 1), ("db-01 CPU 히트맵 한 달, 대신 html 로", 4),
                     ("db-01 CPU 히트맵 2주 mermaid 말고 표로", 2), ("db-01 CPU 히트맵 한 달 html 대신 표로", 4),
                     ("db-01 CPU 히트맵 2주 메모리 말고 CPU", 2), ("db-01 CPU 히트맵 한 달 평일만 말고 주말도", 4),
                     ("db-01 CPU 히트맵 1주 휴일 빼고", 1), ("db-01 CPU 히트맵 2주 색 이모지 말고 숫자만", 2),
                     ("db-01 CPU 히트맵 1주, 메모리는 빼고", 1), ("db-01 CPU 히트맵 한 달 보여주되 요약은 빼고", 4),
                     ("db-01 CPU 히트맵 지난 30일 요약 대신 전체 표", 4), ("db-01 CPU 히트맵 대신 한 달로", 4),
                     ("db-01 CPU 히트맵 기본값 아닌 한 달", 4), ("db-01 CPU 히트맵 이번 주 말고 한 달", 4),
                     ("db-01 CPU 그래프 대신 히트맵으로 1주", 1), ("db-01 메모리 아니고 CPU 히트맵 한 달", 4),
                     ("평균 말고 최대값으로 db-01 CPU 히트맵 한 달", 4), ("db-01 CPU 히트맵 표가 아니라 html 로 2주", 2),
                     ("db-01 CPU heatmap 1 week, table instead of mermaid", 1), ("db-01 CPU 히트맵 한 달 히트맵 말고 추이도", 4),
                     ("db-01 CPU 히트맵 2주 그래프는 그거 말고 표로", 2), ("db-01 CPU 히트맵 2주 간격 말고", 2),
                     # 결정의 낱말이 아닌 것은 더하지 않았다 / words outside the decision were not added
                     ("db-01 CPU 히트맵 2주는 됐고", 2), ("db-01 CPU 히트맵 2주 제외", 2), ("db-01 CPU heatmap except 2 weeks", 2)):
            with self.subTest(q=q):
                self.assertIn(f"히트맵(heatmap) -- 지난 {n}주", self.ask(q).get("reply", ""), q)

    def test_two_of_the_three_at_once_is_asked_which_and_not_called_unoffered(self):
        # 611-R4-4: "1주 또는 한 달" 의 되묻기가 "'1주·한 달' 은(는) 그리지 않습니다" 였다 -- 둘 다 그리는 기간이다.
        for q in ("db-01 CPU 히트맵 1주 또는 한 달", "db-01 CPU 히트맵 2주, 한 달 비교"):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertEqual(out.get("error"), "period_not_offered")
                self.assertIn("한 번에 한 기간만 그립니다", out["suggested_reply"])
                self.assertNotIn("그리지 않습니다", out["suggested_reply"])
                self.assertEqual(len(out["next"]), 3)
        self.assertIn("-- 지난 4주", self.ask("db-01 CPU 히트맵 3주 또는 한 달").get("reply", ""))   # one choice beside a number
        self.assertIn("-- 지난 2주", self.ask("db-01 CPU 히트맵 기간 선택: 1주·2주·한 달.").get("reply", ""))
        self.assertEqual(self.ask("db-01 히트맵 1주 또는 한 달")["next"], ["db-01 CPU 히트맵", "db-01 메모리 히트맵"])

    def test_the_sibling_words_of_a_choice_are_read_like_it(self):
        # 611-R3-3: "지난달" 은 한 달인데 "저번 달"·"전월" 은 말없이 2주였다. / Sibling words of a choice read alike.
        for q, n in (("db-01 CPU heatmap one week", 1), ("db-01 CPU 히트맵 두 주", 2), ("db-01 CPU heatmap two weeks", 2),
                     ("db-01 CPU 히트맵 저번 달", 4), ("db-01 CPU 히트맵 전월", 4), ("db-01 CPU heatmap four weeks", 4),
                     ("db-01 CPU 히트맵 네 주", 4)):
            with self.subTest(q=q):
                self.assertIn(f"히트맵(heatmap) -- 지난 {n}주", self.ask(q).get("reply", ""), q)
        for q in ("db-01 CPU 히트맵 2달", "db-01 CPU 히트맵 두 달", "db-01 CPU 히트맵 석 달", "db-01 CPU heatmap three weeks",
                  "db-01 CPU heatmap two months", "db-01 CPU 히트맵 2~3주", "db-01 CPU 히트맵 2-3주", "db-01 CPU 히트맵 1.5주"):
            with self.subTest(q=q):
                self.assertEqual(self.ask(q).get("error"), "period_not_offered", q)

    def test_letters_inside_another_word_and_dates_are_not_a_period(self):
        # 611-R3-4·R3-5: "제한 달성" 이 한 달, "권한 주체" 가 1주, "3주차 패치 이후" 가 되묻기였다.
        for q in ("db-01 CPU 히트맵 CPU 제한 달성 여부", "db-01 CPU 히트맵 권한 주체", "db-01 CPU 히트맵 3주차 패치 이후",
                  "db-01 CPU 히트맵 6개월 된 VM", "db-01 CPU 히트맵 지난 13일 장애 이후",
                  "db-01 CPU 히트맵 일주일에 한 번 재부팅하는 시간"):
            with self.subTest(q=q):
                self.assertIn("히트맵(heatmap) -- 지난 2주", self.ask(q).get("reply", ""), q)

    def test_a_long_name_keeps_its_folded_table_at_a_1000_cap(self):
        # 611-R3-2: 머리줄의 안내 문구만큼 길어져 긴 이름의 6행 표가 상한 1,000 에서 머리줄만으로 내려갔다.
        # Re-QA 611-R3-2: the guide lengthened the head and a long name lost its 6-row table at a 1,000 cap.
        for cap in (1000, 1200, 1500):
            with self.subTest(cap=cap):
                out = S.run(svc().query("db-01 CPU 히트맵 한 달", budget=cap))
                self.assertNotIn("head only", out["used"]["heatmap_mode"], out["used"])
                self.assertLessEqual(wire_len(out), cap)
                folded = "folded" in out["used"]["heatmap_mode"] or "weekday/weekend" in out["used"]["heatmap_mode"]
                self.assertEqual(heatmap.GUIDE in out["reply"], not folded)
                self.assertEqual(len(out["next"]), 3)                     # the chips carry the choices on every rung

    def test_the_metric_question_keeps_the_period_in_its_chips(self):
        # 611-R3-6: "db-01 히트맵 한 달" 의 지표 칩을 누르면 2주가 그려졌다.
        out = self.ask("db-01 히트맵 한 달")
        self.assertEqual(out["next"], ["db-01 CPU 히트맵 한 달", "db-01 메모리 히트맵 한 달"])
        self.assertIn("-- 지난 4주", self.ask(out["next"][0])["reply"])
        self.assertEqual(self.ask("db-01 히트맵")["next"], ["db-01 CPU 히트맵", "db-01 메모리 히트맵"])
        # 611-R5-6: 그리지 않는 기간을 칩에 실었더니 칩을 눌러도 또 되묻기였다. / An unoffered period is not carried.
        for q in ("db-01 히트맵 3주", "db-01 히트맵 6개월", "db-01 히트맵 2주 말고"):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertEqual(out["next"], ["db-01 CPU 히트맵", "db-01 메모리 히트맵"])
                self.assertIn("-- 지난 2주", self.ask(out["next"][0])["reply"])
        self.assertEqual(self.ask("db-01 히트맵 한 달, 요약하지 말고")["next"],
                         ["db-01 CPU 히트맵 한 달", "db-01 메모리 히트맵 한 달"])

    def test_the_sentences_that_worked_still_get_the_table(self):
        for q in ("db-01 CPU 히트맵", "db-01 CPU 요일별 시간대 히트맵", "db-01 CPU 히트맵 html 로", "지난 2주 db-01 CPU 히트맵"):
            with self.subTest(q=q):
                self.assertIn("히트맵(heatmap) -- 지난 2주", self.ask(q)["reply"])
        self.assertEqual(heatmap.period_of("vm-30일 CPU 히트맵", "vm-30일"), (2, ""))    # a name is not a period


class TestClusterCpuKey639(unittest.TestCase):
    """#639 (159): "ks-mgmt-cl01 CPU 히트맵 보여줘" 가 no_data -- 클러스터에는 cpu|usage_average 가 없고
    cpu|capacity_usagepct_average 만 있다. 같은 클러스터의 메모리 히트맵과 호스트 CPU 히트맵은 그려졌다.
    #639: a cluster has only cpu|capacity_usagepct_average, so its CPU heatmap answered no_data."""

    class ClusterLike(Lab):
        # 표의 CPU 키가 없는 객체 / an object without the table's CPU key
        KEYS = {"cpu|capacity_usagepct_average": lambda d, t: 71.0 if d.hour == 13 else 20.0,
                "mem|usage_average": lambda d, t: 40.0}

    class Neither(Lab):
        KEYS = {"mem|usage_average": lambda d, t: 40.0}

    def test_an_object_without_the_usage_key_draws_from_the_capacity_usage_key_in_one_call(self):
        posts = []

        class Counting(self.ClusterLike):
            async def send(self, prepared):
                if prepared.method == "POST":
                    posts.append(prepared)
                return await super().send(prepared)
        out = S.run(S.lab_service(Counting()).query("db-01 CPU 히트맵 보여줘"))
        self.assertNotEqual(out.get("error"), "no_data", out)
        self.assertIn("CPU 사용률 히트맵(heatmap)", out["reply"])
        self.assertIn("13시 71%", out["reply"])
        self.assertEqual(out["used"]["statKey"], "cpu|capacity_usagepct_average")
        self.assertEqual(out["data"]["statKey"], "cpu|capacity_usagepct_average")
        self.assertEqual(len(posts), 1)            # both names in the one stats call

    def test_the_tables_key_wins_when_both_answer(self):
        class Both(Lab):
            KEYS = {"cpu|usage_average": lambda d, t: 33.0, "cpu|capacity_usagepct_average": lambda d, t: 99.0,
                    "mem|usage_average": lambda d, t: 40.0}
        out = S.run(S.lab_service(Both()).query("db-01 CPU 히트맵"))
        self.assertEqual(out["used"]["statKey"], "cpu|usage_average")
        self.assertIn("33%", out["reply"])
        self.assertNotIn("99", out["reply"].split("\n\n")[1])

    def test_with_neither_key_the_answer_is_still_no_data_and_names_both(self):
        out = S.run(S.lab_service(self.Neither()).query("db-01 CPU 히트맵"))
        self.assertEqual(out.get("error"), "no_data")
        self.assertIn("cpu|usage_average, cpu|capacity_usagepct_average", out["detail"])
        self.assertEqual(out["used"]["statKey"], "cpu|usage_average, cpu|capacity_usagepct_average")

    def test_the_memory_heatmap_asks_for_its_one_key_as_before(self):
        # 요청 본문을 본다 -- used 만 보던 시험은 메모리 요청에 CPU 대체 키를 섞어도 통과했다(리뷰 F2, M9).
        # The request body is checked: looking at `used` alone let a CPU alternate ride in the memory request.
        import json
        bodies = []

        class Seeing(self.ClusterLike):
            async def send(self, prepared):
                if prepared.method == "POST":
                    bodies.append(json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else prepared.body)
                return await super().send(prepared)
        self.assertNotIn("mem|usage_average", heatmap.FALLBACK_KEYS)
        out = S.run(S.lab_service(Seeing()).query("db-01 메모리 히트맵"))
        self.assertEqual(out["used"]["statKey"], "mem|usage_average")
        self.assertEqual(bodies[-1]["statKey"], ["mem|usage_average"])

    def test_the_cpu_heatmap_asks_for_both_names_in_that_order(self):
        import json
        bodies = []

        class Seeing(self.ClusterLike):
            async def send(self, prepared):
                if prepared.method == "POST":
                    bodies.append(json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else prepared.body)
                return await super().send(prepared)
        S.run(S.lab_service(Seeing()).query("db-01 CPU 히트맵"))
        self.assertEqual(bodies[-1]["statKey"], ["cpu|usage_average", "cpu|capacity_usagepct_average"])


if __name__ == "__main__":
    unittest.main()


class TestGridModes(unittest.TestCase):
    """관리자 10-29: 표 대신 mermaid flowchart 격자(classDef 색)나 CSS grid(```html, Open WebUI Artifacts)."""

    def test_the_sentence_or_the_env_picks_the_mode(self):
        self.assertEqual(heatmap.mode_of("db-01 CPU 히트맵"), "table")
        self.assertEqual(heatmap.mode_of("db-01 CPU 히트맵 html 로"), "html")
        self.assertEqual(heatmap.mode_of("db-01 CPU 히트맵 머메이드로"), "mermaid")
        with unittest.mock.patch.dict(os.environ, {"API_HEATMAP": "html"}):
            self.assertEqual(heatmap.mode_of("db-01 CPU 히트맵"), "html")
        with unittest.mock.patch.dict(os.environ, {"API_HEATMAP": "svg"}):
            self.assertEqual(heatmap.mode_of("db-01 CPU 히트맵"), "table")

    def test_html_is_a_css_grid_built_from_the_values_under_the_cap(self):
        out = S.run(svc().query("db-01 CPU 히트맵 html 로"))
        self.assertEqual(out["used"]["heatmap_mode"], "html")
        reply = out["reply"]
        self.assertIn("```html\n<style>.h{display:grid;grid-template-columns:auto repeat(7,1fr)", reply)
        self.assertIn("const d=[[12,12,12,12,12,12,12],", reply)           # hour 00: 12% every day
        # Empty cells are array holes, and a row whose Sunday is empty keeps its seventh comma (JS drops one).
        sparse = heatmap.html({(3, 21): (7.0, 1), (0, 5): (9.0, 1)}, "t")
        self.assertIn("[,,,,,,,],", sparse)
        self.assertIn("[,,,7,,,,]", sparse)
        self.assertIn("[9,,,,,,,]", sparse)
        self.assertLess(len(sparse), 1000)
        # QA round 2 F3: Array.prototype.map skips holes; the script must visit all seven cells of every row.
        import shutil
        import subprocess
        if shutil.which("node"):
            script = sparse.split("<script>", 1)[1].rsplit("</script>", 1)[0]
            probe = ("const document={getElementById:()=>({appendChild(){},insertAdjacentHTML(_,h){this.h=h}}),"
                     "createElement:()=>({})};" + script.replace("g.insertAdjacentHTML('beforeend',s)", "console.log((s.match(/<div/g)||[]).length)"))
            run = subprocess.run(["node", "-e", probe], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.stdout.strip(), str(1 + 7 + 24 * 8), run.stderr[-300:])   # header + 24 rows x (hour + 7)
        self.assertIn("[90,90,90,90,90,12,12]", reply)                       # hour 14: the workday peak
        self.assertIn("[95,'#c62828'],[80,'#ef6c00'],[50,'#f9a825'],[0,'#2e7d32']", reply)
        self.assertIn("가장 높은 칸: 월 14시 90%", reply)
        self.assertNotIn("| 시(Hour) |", reply)
        from product_mcp.tools import wire_len
        self.assertLessEqual(wire_len(out), 2800)

    def test_mermaid_is_a_classdef_grid_that_needs_a_wider_cap(self):
        out = S.run(svc().query("db-01 CPU 히트맵 mermaid 로"))
        # 2,800 자로는 24×7 격자(약 3,400자)가 안 들어가 표로 돌아간다. / Under 2,800 the grid falls back to the table.
        self.assertEqual(out["used"]["heatmap_mode"], "mermaid -> table (over cap)")
        self.assertIn("| 시(Hour) |", out["reply"])
        wide = svc()
        wide.config.max_response_chars = 4000
        out = S.run(wide.query("db-01 CPU 히트맵 mermaid 로"))
        self.assertEqual(out["used"]["heatmap_mode"], "mermaid")
        reply = out["reply"]
        self.assertIn("```mermaid\nflowchart TB\nclassDef default fill:#2e7d32", reply)
        self.assertIn("subgraph w0[월]\ndirection LR\na0[12]~~~a1[12]~~~", reply)        # green needs no class
        # QA F1: a subgraph id equal to a node id (Thursday's d0) made mermaid 11 report a cycle; and without the
        # invisible chain down the first column dagre laid the eight rows side by side.
        ids = set(__import__("re").findall(r"subgraph (\w+)\[", reply))
        self.assertTrue(ids.isdisjoint(__import__("re").findall(r"(?<![\w\[])([a-gH]\d+)\[", reply)), ids)
        self.assertIn("\nH0~~~a0~~~b0~~~c0~~~d0~~~e0~~~f0~~~g0\n```", reply)
        self.assertIn("H0[00]:::h~~~", reply)
        self.assertIn("a14[90]:::o~~~", reply)                                          # orange cell, Monday 14h
        self.assertIn("f14[12]~~~", reply)                                              # Saturday stays green
        self.assertEqual(reply.count("subgraph "), 8)                                   # the hour header + 7 days
        self.assertIn("[-]:::n", heatmap.mermaid({(0, 0): (50.0, 1)}))                   # an empty cell is grey, not green

    def test_mermaid_renders_with_mermaid_cli_when_it_is_installed(self):
        import shutil
        import subprocess
        import tempfile
        if not shutil.which("mmdc"):
            self.skipTest("mmdc not installed")
        code = heatmap.mermaid({(d, h): (90.0 if h == 14 else 20.0, 2) for d in range(7) for h in range(24)})
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "hm.mmd")
            with open(src, "w", encoding="utf-8") as f:
                f.write(code.split("```mermaid\n", 1)[1].rsplit("\n```", 1)[0])
            run = subprocess.run(["mmdc", "-i", src, "-o", os.path.join(tmp, "hm.svg")], capture_output=True, text=True, timeout=120)
            self.assertEqual(run.returncode, 0, run.stderr[-500:])

    def test_html_keeps_a_hostile_vm_name_out_of_the_script(self):
        # QA F3: a quote or a tag in a VM name must not become script; the title is a JSON literal set via textContent.
        code = heatmap.html({(0, 0): (50.0, 1)}, "John's VM</script><script>alert(1)</script> CPU")
        self.assertNotIn("</script><script>", code.split("<script>", 1)[1].rsplit("</script>", 1)[0])
        self.assertIn('b.textContent="John\'s VM<\\/script><script>alert(1)<\\/script> CPU"', code)
        self.assertNotIn("innerHTML", code)


class TestCapLadder20261106(unittest.TestCase):
    """#338 (소유자 리뷰, 2026-11-06): 표 모드에 상한 검사가 없어 배포 상한(env 템플릿 1,500)에서 wire
    2,066 이 그대로 나갔다 — 규칙 5(wire_len 계약) 위반. 사다리: data 제거 -> 2시간 평균 12행으로
    접기(캡션·note 도 줄임) -> 표 없이 머리줄만. 곁들여 #339 2-6(동률 문구)·2-8(_MODE_WORD 가 이름
    안을 봄)도 이 파일 몫이라 여기서 고정한다.
    #338 (owner review): the table mode shipped past the cap unchecked, breaking rule 5. The ladder
    folds to 12 two-hour rows, then to the head line alone; 2-6 and 2-8 are pinned here too."""

    def _ask(self, cap):
        out = S.run(svc().query("db-01 CPU 히트맵", budget=cap))
        from product_mcp.tools import wire_len
        rows = [ln for ln in out["reply"].split("\n") if ln.startswith("| ") and not ln.startswith("| 시")]
        return out, wire_len(out), rows

    def test_the_full_table_stays_under_the_default_cap(self):
        out, wire, rows = self._ask(2_800)
        self.assertLessEqual(wire, 2_800)
        self.assertEqual(len(rows), 24)
        self.assertEqual(out["used"]["heatmap_mode"], "table")

    def test_the_deployed_cap_gets_the_folded_twelve_rows(self):
        out, wire, rows = self._ask(1_500)
        self.assertLessEqual(wire, 1_500, out["reply"][:200])
        self.assertEqual(len(rows), 12)
        self.assertIn("| 14-15 |", out["reply"])            # the folded row still carries the peak pair
        self.assertIn("2시간을 한 칸으로 접음(그중 가장 높은 1시간의 값", out["reply"])
        self.assertIn("folded 12 rows", out["used"]["heatmap_mode"])

    def test_a_1000_cap_still_gets_a_folded_table(self):
        # #391 M6: 1,000(바깥 CLAUDE.md·.env.example 기본)에서 늘 머리줄만 -- 12행(≈1,460)과 머리줄(≈650) 사이에 단이 없었다.
        # #391 M6: at 1,000 the answer was always the head alone; no rung between 12 rows and the head.
        for cap in (1_000, 1_200):
            with self.subTest(cap=cap):
                out, wire, rows = self._ask(cap)
                self.assertLessEqual(wire, cap)
                self.assertEqual(len(rows), 6)
                self.assertNotIn("head only", out["used"]["heatmap_mode"])

    def test_a_tiny_cap_gets_the_head_line_alone(self):
        out, wire, rows = self._ask(700)
        self.assertLessEqual(wire, 700)
        self.assertEqual(rows, [])
        self.assertIn("가장 높은 칸", out["reply"])          # the peak survives in the head
        self.assertIn("head only", out["used"]["heatmap_mode"])

    def test_tied_peak_cells_are_said_to_be_tied(self):
        # 픽스처는 월~금 14시가 전부 90% -- 158 에서 다섯 칸 동률을 한 칸인 듯 단언했다(#339 2-6).
        out = S.run(svc().query("db-01 CPU 히트맵"))
        self.assertIn("가장 높은 칸: 월 14시 90% (동률 5칸 중 첫째)", out["reply"])

    def test_the_mode_word_does_not_match_inside_a_name(self):
        # "html-web01" 은 VM 이름이다(#339 2-8) -- 모드는 기본(table)이어야 한다.
        self.assertEqual(heatmap.mode_of("html-web01 CPU 히트맵"), "table")
        self.assertEqual(heatmap.mode_of("mermaid-01 메모리 히트맵"), "table")
        self.assertEqual(heatmap.mode_of("ks-ops CPU 히트맵 html 로"), "html")
        self.assertEqual(heatmap.mode_of("db-01 CPU 히트맵 머메이드로"), "mermaid")


class TestCpuKeyFollowsTheKindRule956(unittest.TestCase):
    """#956 O-33 (관리자 결정 12-09 "Capacity Usage 우선"): 호스트·클러스터의 CPU 히트맵은 추이·용량·overall 과 같이 Capacity Usage 를
    먼저 읽는다 -- 히트맵만 (DEP) Usage 를 먼저 읽어 esx09 가 히트맵 33%, 추이 66% 였다. VM 은 (DEP) Usage 그대로.
    #956 O-33: a host's or cluster's CPU heatmap reads Capacity Usage first like the trend, capacity and overall
    answers; the heatmap alone read (DEP) Usage first (esx09: 33% here, 66% on the trend). A VM keeps (DEP) Usage."""

    @staticmethod
    def _client(kind, keys):
        class Kinded(Lab):
            KEYS = keys

            async def send(self, prepared):
                if prepared.method == "GET" and "esx09" in ((prepared.query or {}).get("name") or []):
                    return 200, {"resourceList": [{"identifier": "h9", "resourceKey": {
                        "name": "esx09", "resourceKindKey": kind, "adapterKindKey": "VMWARE"}}]}, {}
                return await super().send(prepared)
        return Kinded()

    BOTH = {"cpu|usage_average": lambda d, t: 33.0, "cpu|capacity_usagepct_average": lambda d, t: 66.0,
            "mem|usage_average": lambda d, t: 40.0}

    def test_a_host_draws_capacity_usage_when_both_answer(self):
        for kind in ("HostSystem", "ClusterComputeResource"):
            with self.subTest(kind=kind):
                out = S.run(S.lab_service(self._client(kind, self.BOTH)).query("esx09 CPU 히트맵"))
                self.assertEqual(out["used"]["statKey"], "cpu|capacity_usagepct_average", out.get("reply"))
                self.assertIn("66%", out["reply"])
                self.assertNotIn("33%", out["reply"])

    def test_a_cluster_with_a_few_dep_points_is_not_drawn_from_them(self):
        # DEP 3점뿐인 클러스터(O-33)는 3칸 히트맵이었다 -- Capacity Usage 가 먼저라 칸이 찬다.
        # A cluster with 3 DEP points drew 3 cells; Capacity Usage comes first and fills the grid.
        sparse = {"cpu|usage_average": lambda d, t: 33.0 if (t // 3600000) % 100 == 0 else None,
                  "cpu|capacity_usagepct_average": lambda d, t: 66.0, "mem|usage_average": lambda d, t: 40.0}
        out = S.run(S.lab_service(self._client("ClusterComputeResource", sparse)).query("esx09 CPU 히트맵"))
        self.assertEqual(out["used"]["statKey"], "cpu|capacity_usagepct_average")

    def test_a_host_without_capacity_usage_falls_back_to_dep(self):
        only_dep = {"cpu|usage_average": lambda d, t: 33.0, "mem|usage_average": lambda d, t: 40.0}
        out = S.run(S.lab_service(self._client("HostSystem", only_dep)).query("esx09 CPU 히트맵"))
        self.assertEqual(out["used"]["statKey"], "cpu|usage_average")
        self.assertIn("33%", out["reply"])

    def test_a_host_asks_capacity_usage_first_in_the_one_call(self):
        c = self._client("HostSystem", self.BOTH)
        S.run(S.lab_service(c).query("esx09 CPU 히트맵"))
        self.assertEqual(c.bodies[-1]["statKey"], ["cpu|capacity_usagepct_average", "cpu|usage_average"])

    def test_a_vm_keeps_dep_first(self):
        out = S.run(S.lab_service(self._client("VirtualMachine", self.BOTH)).query("esx09 CPU 히트맵"))
        self.assertEqual(out["used"]["statKey"], "cpu|usage_average")
