"""#767 의 11-26~27 독립 리뷰 행(O-49 · O-50 · O-51)과 남아 있던 작은 행(O-25 · O-29 · O-36 · O-44).

O-49: 전체 이력 추이 답에 상한 사다리가 없어 배포 상한 1,500 을 넘었다("esx08 메모리 사용률 2주 추이" 1,600자) · "지난 7일 5분 간격" 을
      5분짜리 기간으로 읽음 · "지난 1e999일" 은 말없이 기본 24시간. (히트맵 부분 -- 띄어 쓴 "CPU 온도 히트맵" 이
      사용률, "CPU/메모리 히트맵" 은 메모리만 -- 은 고치지 않았다: 이 PR 은 heatmap.py 를 건드리지 않는다, 열린 채.)
O-50: (조사를 붙여 쓴 "CPU를 히트맵으로" 의 되묻기는 고치지 않았다 -- 열린 채) · 이름인 긴 숫자 줄을 넘침의 원인으로 탓함 · 이름 속 날짜 꼴을 기간으로 읽음 ·
      "5년 전부터 느려졌어" 가 도구마다 다른 답.
O-51: 가득 찬 쪽(1,000건)에서 "1,000건을 넘어" 라는 단정, 잇단 괄호, 단계 목록 머리줄·심각도 표의 정확한 수.
O-25: 기간 없는 추이가 왜 1년치인지 답에 없음. O-29: "esx08 vmk0 … CPU 사용률" 이 no_match. O-36: 그래프 없는 답의 "아래 표와 그래프"
      (첫 칩이 안 들어가면 칩이 전부 빠지는 것은 고치지 않음 -- 기존 약속과 부딪힘). O-44: 이름 있는 알림 답 머리줄에 종류 없음.

Each class reproduces what main answered (the main value is in the comment) and holds the neighbouring sentences where
they were. The stand-ins are the other test modules' own; `_Daily` adds the one thing they lack -- a point per
interval asked, so that a year by day is 365 points as Operations returns it.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_review_rows_767
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from fastmcp import Client                                  # noqa: E402

from product_mcp import door, paging, slowchart             # noqa: E402
from product_mcp import server as ops_server                # noqa: E402
from product_mcp.config import Config                       # noqa: E402
from product_mcp.tools import wire_len                      # noqa: E402
import test_admin_proposal_658 as P                         # noqa: E402
import test_alert_vsan_note as A                            # noqa: E402
import test_metric_named_638 as M                           # noqa: E402
import test_slowdown as S                                   # noqa: E402

CAPS = (1_000, 1_200, 1_500, 2_800)                         # the caps the deployments use


class _Daily(M.MetricLab):
    """MetricLab 인데 stats GET 이 물은 간격마다 한 점을 준다(없으면 5분) -- 1년을 1일로 물으면 365점.
    MetricLab whose stats GET returns one point per interval asked (5 minutes when none): a year by day is 365."""

    async def send(self, prepared):
        url = str(prepared.url)
        m = M._STATS.search(url)
        if prepared.method != "GET" or not m:
            return await super().send(prepared)
        self.calls.append((prepared.method, url))
        q = prepared.query or {}

        def one(v):
            return v[0] if isinstance(v, list) else v
        begin, end = int(one(q.get("begin"))), int(one(q.get("end")))
        kind, n = one(q.get("intervalType")), int(one(q.get("intervalQuantifier") or 1))
        step = {"HOURS": 3_600_000, "DAYS": 86_400_000}.get(kind, 300_000) * (n if kind else 1)
        ts = list(range(begin - begin % step + step, end + 1, step))
        base = 55.5 if one(q.get("rollUpType")) == "MAX" else 31.25
        stats = [{"statKey": {"key": k}, "timestamps": ts, "data": [base + (i * 7 % 23) for i in range(len(ts))]}
                 for k in (q.get("statKey") or [])]
        return 200, {"values": [{"resourceId": m.group(1), "stat-list": {"stat": stats}}]}, {}


class _Gappy(_Daily):
    """_Daily 인데 일곱째 날마다, 그리고 한 달가량(150~185일 전)이 비어 있다 -- 묶은 칸의 끝 날짜와 일수가 달력과 어긋난다.
    _Daily with every seventh day and about a month (150 to 185 days ago) missing: a block's end and day count leave the calendar."""

    @staticmethod
    def series(begin, end, peak=False):
        day = 86_400_000
        ts = list(range(begin - begin % day + day, end + 1, day))
        return [(t, (55.5 if peak else 31.25) + (i * 7 % 23)) for i, t in enumerate(ts)
                if i % 7 != 3 and not S.NOW - 185 * day <= t < S.NOW - 150 * day]

    async def send(self, prepared):
        url = str(prepared.url)
        m = M._STATS.search(url)
        q = prepared.query or {}

        def one(v):
            return v[0] if isinstance(v, list) else v
        if prepared.method != "GET" or not m or one(q.get("intervalType")) != "DAYS":
            return await super().send(prepared)
        self.calls.append((prepared.method, url))
        pts = self.series(int(one(q.get("begin"))), int(one(q.get("end"))), one(q.get("rollUpType")) == "MAX")
        stats = [{"statKey": {"key": k}, "timestamps": [t for t, _ in pts], "data": [x for _, x in pts]}
                 for k in (q.get("statKey") or [])]
        return 200, {"values": [{"resourceId": m.group(1), "stat-list": {"stat": stats}}]}, {}


def ask(tool, args, cap=2_800, lab=M.MetricLab, lean=True):
    """실제 도구 셋(문 포함)으로 한 번. / One call through the real tools, door and all; the answer as a dict."""
    svc = S.lab_service(lab())
    cfg = Config(api_host="product", api_user="u", api_password="p", max_response_chars=cap, lean_tools=lean)
    mcp = ops_server.build_server(cfg, svc.index, svc.client)

    async def run():
        async with Client(mcp) as c:
            r = await c.call_tool(tool, args, raise_on_error=False)
            return "".join(getattr(x, "text", "") for x in r.content)
    paging.clear()
    slowchart.clear()
    with mock.patch("time.time", return_value=S.NOW / 1000.0):
        text = asyncio.run(run())
    assert "Error calling tool" not in text, text[:200]
    return json.loads(text)


def metric(q, cap=2_800, lab=M.MetricLab, name="esx08"):
    return ask("ops_get_metric", {"name": name, "metric": "", "request": q}, cap, lab)


def first(out):
    return (out.get("reply") or out.get("suggested_reply") or "").splitlines()[0]


class TestTheWholeHistoryAnswerKeepsTheCap(unittest.TestCase):
    """O-49 (R806-7): main 은 랩의 24행에 1,600자(상한 1,000·1,200·1,500 모두), 1년치(53행)에는 2,729자였다."""

    SENTENCES = ("esx08 메모리 사용률 2주 추이", "esx08 CPU 히트맵 말고 추이", "esx08 CPU 사용률 추이",
                 "esx08 CPU 사용률 추이 그래프 그려줘")

    def test_every_deployed_cap_holds_for_a_year_of_days(self):
        for q in self.SENTENCES:
            for cap in CAPS:
                for tool, args in (("ops_get_metric", {"name": "esx08", "metric": "", "request": q}),
                                   ("ops_query", {"request": q})):
                    with self.subTest(q=q, cap=cap, tool=tool):
                        out = ask(tool, args, cap, _Daily)
                        self.assertIsNone(out.get("error"), out)
                        self.assertLessEqual(wire_len(out), cap)
                        self.assertIn("전체 데이터(all data)", first(out))
                        self.assertIn("365일(days)", first(out))              # the whole history is still what is summed up

    def test_the_lab_shape_of_the_finding_fits_too(self):
        # 리뷰가 잰 꼴: 24점. / The shape the review measured (24 points): 1,600 characters on main at each of these caps.
        for q in self.SENTENCES[:2]:
            for cap in (1_000, 1_200, 1_500):
                with self.subTest(q=q, cap=cap):
                    self.assertLessEqual(wire_len(ask("ops_query", {"request": q}, cap)), cap)

    def test_the_table_is_folded_before_it_is_dropped_and_no_week_is_lost(self):
        out = metric("esx08 CPU 사용률 추이", 1_500, _Daily)
        self.assertIn("28일 단위(every 28 days):", out["reply"])
        rows = re.findall(r"^\| \d\d-\d\d ~ \d\d-\d\d \| [\d.]+ \| [\d.]+ \| (\d+) \|$", out["reply"], re.M)
        self.assertEqual(sum(map(int, rows)), 365)                         # every day read is in some row
        tight = metric("esx08 CPU 사용률 추이", 1_000, _Daily)
        self.assertIn("91일 단위(every 91 days):", tight["reply"])
        self.assertEqual(sum(map(int, re.findall(r" \| (\d+) \|$", tight["reply"], re.M))), 365)

    def test_a_block_ends_on_its_last_day_read_and_its_average_is_the_mean(self):
        # 리뷰 R809-5: 두 변이(끝 날짜를 a+(일수-1)일로, 평균을 최대로)가 시험을 지나갔다. 빈 날이 있는 이력으로 칸마다 다시 센다.
        # Review R809-5: two mutants (the end date as start + days - 1, the mean as the max) survived. Every block is
        # recomputed here from a history with missing days.
        out = metric("esx08 CPU 사용률 추이", 1_500, _Gappy)
        self.assertIn("28일 단위(every 28 days):", out["reply"])
        got = [(a, b, float(avg), int(n)) for a, b, avg, n in re.findall(
            r"^\| (\d\d-\d\d) ~ (\d\d-\d\d) \| ([\d.]+) \| [\d.]+ \| (\d+) \|$", out["reply"], re.M)]
        day = 86_400_000
        series = _Gappy.series(S.NOW - 365 * day, S.NOW)
        start0 = series[0][0] - day
        blocks = {}
        for t, x in series:
            blocks.setdefault((t - start0 - 1) // (7 * day) // 4, []).append((t, x))

        def label(ms):
            return S.lab_service(M.MetricLab())._kst(ms)[5:10]
        want = [(label(start0 + w * 28 * day), label(pts[-1][0] - day), round(sum(x for _, x in pts) / len(pts), 2), len(pts))
                for w, pts in sorted(blocks.items())]
        self.assertEqual(got, want)
        self.assertTrue(any(n < 28 for _, _, _, n in want[:-1]))                 # some block has missing days
        self.assertTrue(any(avg != round(max(x for _, x in pts), 2) for (_, _, avg, _), (_, pts) in zip(want, sorted(blocks.items()))))

    def test_a_cap_too_small_for_any_table_says_the_table_was_left_out(self):
        out = metric("esx08 CPU 사용률 추이", 700, _Daily)
        self.assertLessEqual(wire_len(out), 700)
        self.assertIn("7일 단위 표는 응답 상한 때문에 뺌", out["reply"])
        self.assertIn("| 평균(avg) | 순간 최대(peak) |", out["reply"])     # the summary row stays

    def test_an_asked_chart_goes_before_the_table(self):
        # main: the chart never fitted beside the 7-day table, so at 1,500 the answer had the table and no chart.
        out = metric("esx08 CPU 사용률 추이 그래프 그려줘", 1_500, _Daily)
        self.assertIn("```mermaid", out["reply"])
        self.assertLessEqual(wire_len(out), 1_500)

    def test_an_answer_that_fitted_keeps_its_weekly_table(self):
        out = metric("esx08 CPU 사용률 추이", 2_800)                        # the lab's 24 points: 24 weekly rows
        self.assertIn("7일 단위(weekly):", out["reply"])
        self.assertEqual(len(re.findall(r"^\| \d\d-\d\d ~ \d\d-\d\d \|", out["reply"], re.M)), 24)
        self.assertIn("| 주(Week) | 평균(avg) | 순간 최대(peak) | 일수(days) |", out["reply"])


class TestATrendWithNoPeriodSaysWhyItIsAYear(unittest.TestCase):
    """O-25: ops_get_metric 의 약속은 "기간이 없으면 지난 24시간" 인데 추이를 물으면 전체(최대 1년)다 -- 답은 왜인지 말하지 않았다."""

    def test_the_head_says_no_period_was_read(self):
        for q in ("esx08 CPU 사용률 추이", "esx08 메모리 사용률 2주 추이"):
            with self.subTest(q=q):
                line = first(metric(q))
                self.assertIn("전체 데이터(all data) ", line)
                self.assertTrue(line.endswith("읽은 기간이 없어 전체(최대 1년)를 봄 -- '지난 7일'·'지난 2주' 처럼 말하면 그 기간."), line)

    def test_a_period_or_no_trend_word_is_as_before(self):
        self.assertNotIn("읽은 기간이 없어", first(metric("esx08 CPU 사용률 지난 7일 추이")))
        plain = first(metric("esx08 CPU 사용률"))
        self.assertIn("기간(period) 2026-10-26 13:00 ~ 2026-10-27 13:00 KST", plain)   # the promised 24 hours
        self.assertNotIn("읽은 기간이 없어", plain)


class TestAnIntervalIsNotAPeriod(unittest.TestCase):
    """O-49 (R806-7): "esx08 CPU 사용률 지난 7일 5분 간격" -> main 은 기간 12:55 ~ 13:00 (5분). 간격을 맞추려고 기간을 줄였다."""

    def svc(self):
        return S.lab_service(M.MetricLab())

    def test_the_period_is_the_period_said(self):
        day = 86_400_000
        for q, days in (("esx08 CPU 사용률 지난 7일 5분 간격", 7), ("esx08 CPU 사용률 5분 간격 지난 7일", 7),
                        ("esx08 CPU 사용률 지난 30일 1일 간격", 30), ("esx08 CPU 사용률 지난 7일 1시간 단위로", 7),
                        ("매 5분마다 esx08 CPU 사용률 지난 3일", 3)):
            with self.subTest(q=q):
                span = self.svc()._parse_time_range(q, now_ms=S.NOW)
                self.assertEqual((span[0], span[1]), (S.NOW - days * day, S.NOW))

    def test_a_count_right_after_a_period_lead_word_is_the_period(self):
        # 리뷰 R809-3: "지난 7일 단위" 를 간격으로 떼어 기간이 사라졌다(24시간, 추이는 1년). main 은 7일.
        # Review R809-3: "지난 7일 단위" was taken for an interval and the period was lost; main reads seven days.
        hour = 3_600_000
        for q, hours in (("esx08 CPU 사용률 지난 7일 단위", 168), ("esx08 CPU 사용률 지난 6시간 단위", 6),
                         ("esx08 CPU 사용률 지난 12시간 단위", 12), ("esx08 CPU 사용률 최근 2시간 단위로", 2),
                         ("esx08 CPU 사용률 지난 1시간마다", 1), ("esx08 CPU 사용률 지난 3일마다", 72),
                         ("esx08 CPU 사용률 지난 7일 단위 추이", 168), ("esx08 메모리 사용률 최근 1주 단위 추이", 168),
                         ("esx08 CPU 사용률 past 7일 단위", 168)):
            with self.subTest(q=q):
                svc = self.svc()
                span = svc._parse_time_range(q, now_ms=S.NOW)
                self.assertEqual((span[0], span[1]), (S.NOW - hours * hour, S.NOW))
                self.assertIsNone(svc._asked_interval(q))
                line = first(metric(q))
                self.assertIn(f"기간(period) {svc._kst(S.NOW - hours * hour)[:16]} ~ ", line)
                self.assertNotIn("적용하지 않음", line)

    def test_the_word_for_the_rollup_takes_the_right_particle(self):
        # 리뷰 R809-6: "6시간 최대으로". / "최대으로" was written for a MAX roll-up.
        line = first(metric("esx08 CPU 사용률 지난 7일 5분 간격 최대"))
        if "적용하지 않음" in line:
            self.assertNotIn("최대으로", line)
            self.assertRegex(line, r"(평균으로|원본으로|최대로) 읽음")

    def test_an_interval_alone_is_no_period_and_no_unread_period(self):
        for q in ("esx08 CPU 사용률 5분 간격", "esx08 CPU 사용률 1시간 간격"):
            with self.subTest(q=q):
                self.assertIsNone(self.svc()._parse_time_range(q, now_ms=S.NOW))
                self.assertIsNone(self.svc()._unread_time(q))
                self.assertIn("기간(period) 2026-10-26 13:00 ~ 2026-10-27 13:00 KST", first(metric(q)))   # main: 12:55 ~ 13:00

    def test_an_interval_that_was_not_used_is_said_so(self):
        line = first(metric("esx08 CPU 사용률 지난 7일 5분 간격"))
        self.assertIn("기간(period) 2026-10-20 13:00 ~ 2026-10-27 13:00 KST", line)
        self.assertIn("'5분 간격' 은(는) 적용하지 않음 -- 이 기간은 6시간 평균으로 읽음", line)
        # 그대로 쓰인 간격에는 말이 없다. / Nothing is said of an interval that is the one used.
        self.assertNotIn("적용하지 않음", first(metric("esx08 CPU 사용률 지난 24시간 5분 간격")))
        self.assertNotIn("적용하지 않음", first(metric("esx08 CPU 사용률 지난 7일 6시간 간격")))

    def test_periods_written_with_the_same_letters_read_as_on_main(self):
        minute = 60_000
        for q, ms in (("esx08 CPU 사용률 10분간", 10 * minute), ("esx08 CPU 사용률 최근 30분", 30 * minute),
                      ("esx08 CPU 사용률 지난 5분", 5 * minute), ("esx08 CPU 사용률 3시간 동안", 180 * minute),
                      ("esx08 CPU 사용률 2주간", 14 * 1440 * minute)):
            with self.subTest(q=q):
                span = self.svc()._parse_time_range(q, now_ms=S.NOW)
                self.assertEqual(span[1] - span[0], ms)

    def test_a_count_no_date_holds_before_the_interval_word_is_still_refused(self):
        # #806 의 시험이 지키는 꼴: 4자리를 넘는 수는 간격으로 받지 않는다. / Past four digits it is no interval (pinned by #806).
        out = metric("esx08 CPU 사용률 " + "9" * 40 + "분 간격")
        self.assertEqual(out.get("error"), "no_match", out)


class TestACountThatIsNotADigitRunIsNotReadAsNoPeriod(unittest.TestCase):
    """O-49 (R806-7): "지난 1e999일"·"지난 9e9일" -> main 의 ops_get_metric 은 말없이 기본 24시간."""

    FORMS = (("esx08 CPU 사용률 지난 1e999일", "지난 1e999일"), ("esx08 CPU 사용률 지난 9e9일", "지난 9e9일"),
             ("esx08 CPU usage last 1e999 days", "last 1e999 days"), ("esx08 CPU 사용률 지난 1.5일", "지난 1.5일"),
             ("esx08 CPU 사용률 최근 1,000일", "최근 1,000일"))

    def test_both_tools_say_the_part_they_could_not_read(self):
        for q, part in self.FORMS:
            for tool, args in (("ops_get_metric", {"name": "esx08", "metric": "CPU 사용률", "request": q}),
                               ("ops_query", {"request": q})):
                with self.subTest(q=q, tool=tool):
                    out = ask(tool, args)
                    self.assertEqual(out.get("error"), "no_match", out)
                    self.assertIn(f"'{part}' 부분을 ", out["suggested_reply"])
                    self.assertNotIn("data", out)

    def test_plain_counts_and_numbers_that_are_no_period_are_untouched(self):
        svc = S.lab_service(M.MetricLab())
        for q in ("esx08 CPU 사용률 지난 7일", "esx08 CPU 사용률 지난 30일 추이", "vcenter 8.0.3 버전 호스트 esx08 CPU 사용률",
                  "esx08 CPU 사용률 1.5 초과 몇 번", "지난 7일, 30일 비교"):
            with self.subTest(q=q):
                self.assertIsNone(svc._off_calendar(q, S.NOW))


class TestTheOverflowWordingLooksAtHowTheRunWasWritten(unittest.TestCase):
    """O-50 (R806b-4): 넘침이 데이터에서 났어도 16자리 숫자 줄이 있으면 "문장의 숫자가 너무 커서 … 숫자를 줄여" 라고 했다."""

    @staticmethod
    def overflowing(request):
        @door.guarded(cap=2_800)
        async def tool(**kwargs):
            return float(10 ** 400)
        return asyncio.run(tool(request=request))

    def test_a_run_that_is_a_name_is_not_blamed(self):
        for request in ("VM 1234567890123456 알림 보여줘", "vm-1234567890123456789 CPU 사용률", "esx08 " + "9" * 30):
            with self.subTest(request=request[:30]), self.assertLogs("product_mcp.door", level="WARNING"):
                out = self.overflowing(request)
                self.assertNotIn("숫자", out["suggested_reply"])
                self.assertIn("계산하다 수가 계산 범위를 넘어", out["suggested_reply"])

    def test_a_run_written_as_a_count_is(self):
        for request in ("esx08 지난 " + "9" * 20 + "일 CPU 사용률", "esx08 CPU 사용률 " + "9" * 16 + "분 간격",
                        "top " + "9" * 16 + " VM CPU"):
            with self.subTest(request=request[:30]), self.assertLogs("product_mcp.door", level="WARNING"):
                self.assertIn("숫자가 너무 커서", self.overflowing(request)["suggested_reply"])


class TestADateShapeInsideANameIsTheName(unittest.TestCase):
    """O-50 (R806b-5): "vm-0001-01-01 CPU 사용률" 은 그 이름을 못 읽은 기간이라며 거절, "vm-0002-01-01" 은 2년의 하루로 읽었다."""

    NAMES = ("vm-0001-01-01", "vm-0002-01-01", "rack-1205-03-12", "vm-2026-11-20", "db2026-10-01-a", "2026-10-01-backup")

    def test_no_period_is_read_from_the_name(self):
        svc = S.lab_service(M.MetricLab())
        for name in self.NAMES:
            with self.subTest(name=name):
                self.assertIsNone(svc._parse_time_range(f"{name} CPU 사용률", now_ms=S.NOW))
                self.assertIsNone(svc._off_calendar(f"{name} CPU 사용률", S.NOW))
                self.assertIsNone(svc._unread_time(f"{name} CPU 사용률"))

    def test_the_object_is_looked_up_by_that_name(self):
        # main: no_match "'vm-0001-01-01' 부분을 지난 7일 … 형식으로" -- the name was never looked up.
        out = metric("vm-0001-01-01 CPU 사용률", name="vm-0001-01-01")
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertIn("'vm-0001-01-01'", out["detail"])

    def test_a_period_beside_such_a_name_is_still_read(self):
        span = S.lab_service(M.MetricLab())._parse_time_range("vm-0002-01-01 CPU 사용률 지난 7일", now_ms=S.NOW)
        self.assertEqual(span[1] - span[0], 7 * 86_400_000)

    def test_dates_standing_as_dates_read_as_on_main(self):
        svc = S.lab_service(M.MetricLab())
        day = 86_400_000
        for q, days in (("esx08 CPU 사용률 2026-10-20", 1), ("2026-10-01부터 2026-10-07까지 esx08 CPU", 7),
                        ("esx08 CPU 사용률 (2026-10-20)", 1), ("esx08 CPU 2026-10-01~2026-10-07", 7),
                        ("esx08 CPU 2026-10-20T09:00", 1)):
            with self.subTest(q=q):
                span = svc._parse_time_range(q, now_ms=S.NOW)
                self.assertEqual(span[1] - span[0], days * day)
        self.assertEqual(svc._off_calendar("esx08 CPU 사용률 0001-01-01", S.NOW), "0001-01-01")   # #806's refusal stands


class TestAnOnsetIsReadTheSameOnBothTools(unittest.TestCase):
    """O-50 (R806b-5): "esx08 5년 전부터 느려졌어" -> ops_query 는 거절, ops_get_metric 은 말한 시점을 버리고 30일 탐색.
    그리고 "esx08 3일 전부터 느려졌어" 는 ops_query 만 거절했다(느려짐 길이 읽는 시점인데 기간 읽기가 몰랐다)."""

    @staticmethod
    def both(q, name="esx08"):
        return (ask("ops_query", {"request": q}), ask("ops_get_metric", {"name": name, "metric": "", "request": q}))

    def test_an_onset_the_route_cannot_read_is_refused_on_both(self):
        for q, part in (("esx08 5년 전부터 느려졌어", "5년 전"), ("esx08 1년 전부터 느려졌어", "1년 전")):
            with self.subTest(q=q):
                a, b = self.both(q)
                self.assertEqual(a.get("error"), "no_match", a)
                self.assertIn(f"'{part}' 부분을 ", a["suggested_reply"])
                self.assertEqual(a["suggested_reply"], b.get("suggested_reply"), b)

    def test_an_onset_the_route_reads_is_compared_on_both(self):
        a, b = self.both("esx08 3일 전부터 느려졌어")
        for out in (a, b):
            self.assertIsNone(out.get("error"), out)
            self.assertIn("esx08.rainbow.lab 10-24 13:00 KST 전후 비교", out["reply"])

    def test_weeks_ago_on_the_metric_tool_is_mains_thirty_day_search(self):
        # 리뷰 R809-4: 못 읽은 기간 말 전부를 거절로 맞췄더니 main 이 30일 탐색으로 답하던 이 문장들이 거절이 됐다.
        # Review R809-4: with every unread period phrase refused, these sentences main answers by the 30-day search were refused.
        for q in ("esx08 1주 전부터 느려졌어", "esx08 2주 전부터 느려졌어", "esx08 3주 전부터 느려졌어", "esx08 2주전부터 느려졌어",
                  "esx08 보름 전부터 느려졌어"):
            with self.subTest(q=q):
                out = ask("ops_get_metric", {"name": "esx08", "metric": "CPU 사용률", "request": q})
                self.assertIsNone(out.get("error"), out)
                self.assertIn("지난 30일(마지막 24시간 제외) 변화 없음", out["reply"])
                # 지표를 짚지 않으면 main 처럼 시점을 되묻는다. / With no layer hinted, main's ask-back for the onset.
                bare = ask("ops_get_metric", {"name": "esx08", "metric": "", "request": q})
                self.assertEqual(bare.get("error"), "onset_unknown", bare)

    def test_the_packet_drop_route_too(self):
        a, b = self.both("sc-fill01 5년 전부터 패킷 드롭 있어?", name="sc-fill01")
        self.assertEqual(a.get("error"), "no_match", a)
        self.assertEqual(a["suggested_reply"], b.get("suggested_reply"), b)        # main: the default 24-hour table on ops_get_metric
        # 리뷰 R809b-4: 그 거절은 "N년 전부터" 뿐이다 -- 다른 못 읽은 시점 말은 ops_get_metric 에서 main 그대로(거절이 아님).
        # Review R809b-4: only "N년 전부터" is refused; any other unread onset stays main's on ops_get_metric (no refusal).
        for q in ("sc-fill01 2주 전부터 패킷 드롭 있어?", "sc-fill01 보름 전부터 패킷 드롭 있어?", "sc-fill01 주말에 패킷 드롭 있어?"):
            with self.subTest(q=q):
                out = ask("ops_get_metric", {"name": "sc-fill01", "metric": "", "request": q})
                self.assertNotEqual(out.get("error"), "no_match", out)
        a, b = self.both("sc-fill01 3일 전부터 패킷 드롭 있어?", name="sc-fill01")
        self.assertNotEqual(a.get("error"), "no_match", a)
        self.assertEqual(a.get("error"), b.get("error"))

    def test_sentences_with_no_onset_or_a_read_one_are_as_before(self):
        for q in ("esx08 어제 15시부터 느려졌어", "esx08 2시간 전부터 느려졌어", "esx08 언제부터 느려졌는지 모르겠어"):
            with self.subTest(q=q):
                a, b = self.both(q)
                self.assertIsNone(a.get("error"), a)
                self.assertIsNone(b.get("error"), b)


def alerts(n):
    """랩의 13건 + 채움, 모두 n건. / The lab's 13 alerts and fillers, n in all (two of the lab's first, as #806's stand-in)."""
    levels = ("WARNING", "CRITICAL", "IMMEDIATE", "INFORMATION")
    rids = [r["identifier"] for r in A.RESOURCES]
    fill = [A._alert(f"Filler alert {i % 37}", levels[i % 4], rids[i % len(rids)], ago_h=1 + i % 200)
            for i in range(n - len(A.ALERTS))]
    return A.ALERTS[:2] + fill + A.ALERTS[2:]


def alert(q, n, cap=2_800, **kw):
    return A._ask(q, client=P._Paged(alerts=alerts(n)), cap=cap, **kw)


# What the gateway reads off these head lines (gateway/src/brcm_mcp -- not imported here: a product test does not depend
# on the gateway). statefine._OPS_TOTAL, issues.read_ops_list's total, infrafleet._TOTAL, statefine._OPS_CRITICAL.
GW_OPS_TOTAL = re.compile(r"진행 중\s*\(ACTIVE(?:\s+now)?\)\s*(?:알[림람]\s*)?(\d+)\s*건")
GW_LIST_TOTAL = re.compile(r"(?:ACTIVE\)|진행 중)\s*(\d+)건")
GW_FLEET_TOTAL = re.compile(r"알람\s*([\d,]+)건\(진행 중\s*([\d,]+)건")
GW_CRITICAL = re.compile(r"(?<![A-Z])CRITICAL\s+(\d+)")


class TestAFullPageIsALowerBoundEverywhere(unittest.TestCase):
    """O-51 (R806b-2·3): 정확히 1,000건인데 "1,000건을 넘어", 잇단 괄호, 단계 목록 "진행 중(ACTIVE) 1000건" 과 심각도 표의 정확한 수."""

    def test_the_wording_does_not_claim_more_than_a_full_page_shows(self):
        for n in (1_000, 1_004):
            for q in ("VM 알림 보여줘", "esx08 알림 보여줘", "알림 요약", "ks-wld-cl01 알림 보여줘", "진행 중 알림 대상별로 보여줘"):
                with self.subTest(q=q, n=n):
                    reply = alert(q, n)["reply"]
                    self.assertNotIn("1,000건을 넘어", reply)
                    self.assertIn("알림이 1,000건 이상일 수 있어 전체는 확인 못 함", reply.splitlines()[0])

    def test_the_count_sentence_has_one_bracket_and_the_reason_is_its_own_sentence(self):
        line = first(alert("VM 알림 보여줘", 1_000))
        # main: "… 알람 99건(진행 중 99건, 해소 0건)이 읽은 1,000건 안(알림이 1,000건을 넘어 전체는 확인 못 함)에 있습니다 -- …"
        self.assertTrue(line.startswith("VM(VirtualMachine) 객체의 알람 99건(진행 중 99건, 해소 0건)이 읽은 1,000건 안에 있습니다 -- "
                                        "IMMEDIATE 49, WARNING 50."), line)
        self.assertNotRegex(line, r"\)[^()]{0,12}\(알림이")
        self.assertIn(" 알림이 1,000건 이상일 수 있어 전체는 확인 못 함.", line)

    def test_the_zero_of_a_name_and_kind_has_one_bracket(self):
        # 리뷰 R809-6: "… 안에 없습니다(알림이 …)(다른 종류 객체의 알림 100건은 제외 …)". / Two brackets ran together.
        line = first(alert("esx08 VM 알림 보여줘", 1_000))
        self.assertNotIn(")(", line)
        self.assertIn("읽은 1,000건 안에 없습니다(알림이 1,000건 이상일 수 있어 전체는 확인 못 함; 다른 종류 객체의 알림 100건은 제외", line)
        self.assertIn("알람 0건입니다(다른 종류 객체의 알림 2건은 제외", first(alert("esx08 VM 알림 보여줘", 13)))   # under a full page: main's

    def test_the_tiered_list_head_says_at_least(self):
        for q in ("현재 인프라 주요 이슈", "진행 중 알림 보여줘"):
            with self.subTest(q=q):
                line = first(alert(q, 1_000))
                self.assertTrue(line.startswith("알림(Alerts) 진행 중(ACTIVE) 1000건 이상(읽은 1,000건 기준) -- CRITICAL 252, "), line)

    def test_the_gateways_readers_still_read_the_same_numbers(self):
        line = first(alert("현재 인프라 주요 이슈", 1_000))
        self.assertEqual(GW_OPS_TOTAL.search(line).group(1), "1000")
        self.assertEqual(GW_LIST_TOTAL.search(line).group(1), "1000")
        levels = line[GW_OPS_TOTAL.search(line).end():].split(".", 1)[0]       # as statefine.ops_count cuts it
        self.assertEqual(GW_CRITICAL.search(levels).group(1), "252")
        by_object = first(alert("진행 중 알림 대상별로 보여줘", 1_000))
        self.assertEqual(GW_FLEET_TOTAL.search(by_object).groups(), ("1000", "1000"))

    ONLY_WARNING = [A._alert(f"Filler alert {i % 37}", "WARNING", "h8", ago_h=1 + i % 200) for i in range(1_000)]

    def test_a_named_level_that_is_not_among_those_read_is_not_called_zero(self):
        # main: "알림(Alerts) 진행 중(ACTIVE) 1000건 중 INFORMATION 0건입니다 -- WARNING 1000."
        out = A._ask("information 알림 보여줘", client=P._Paged(alerts=self.ONLY_WARNING))
        self.assertEqual(first(out), "알림(Alerts) 진행 중(ACTIVE) 1000건 이상(읽은 1,000건 기준) 중 INFORMATION 알림은 "
                                     "읽은 1,000건 안에 없습니다 -- WARNING 1000.")
        self.assertIn("읽은 1,000건 안에 없습니다", out["note"])

    def test_the_severity_row_of_the_zero_answer_is_a_lower_bound(self):
        # main: "| 진행 중(ACTIVE) 전체 알람(all severities) | 1000 (WARNING 1000) |"
        out = A._ask("critical 알림 요약", client=P._Paged(alerts=self.ONLY_WARNING))
        self.assertIn("| 진행 중(ACTIVE) 전체 알람(all severities) | 1000 이상(읽은 1,000건 기준) (WARNING 1000) |", out["reply"])
        under = A._ask("critical 알림 요약", client=P._Paged(alerts=self.ONLY_WARNING[:999]))
        self.assertIn("| 진행 중(ACTIVE) 전체 알람(all severities) | 999 (WARNING 999) |", under["reply"])

    def test_under_a_full_page_every_head_is_main_to_the_byte(self):
        self.assertTrue(first(alert("현재 인프라 주요 이슈", 502)).startswith("알림(Alerts) 진행 중(ACTIVE) 502건 -- CRITICAL "))
        self.assertTrue(first(alert("VM 알림 보여줘", 502)).startswith(
            "VM(VirtualMachine) 객체의 알람 50건(진행 중 50건, 해소 0건)이 있습니다 -- IMMEDIATE 24, WARNING 26. "))
        self.assertEqual(first(alert("알림 요약", 13)),
                         "알람 13건(진행 중 13건, 해소 0건)이 있습니다 -- CRITICAL 5, WARNING 8. CRITICAL 단계 5건을 표시합니다"
                         "(showing level). WARNING 8건은 '나머지 보여줘' 로.")

    def test_the_caps_hold(self):
        for q in ("VM 알림 보여줘", "현재 인프라 주요 이슈", "심각도별 알림 수", "ks-mgmt-cl01 알림 현황 알려줘"):
            for cap in (1_000, 1_500, 2_800):
                with self.subTest(q=q, cap=cap):
                    self.assertLessEqual(wire_len(alert(q, 1_000, cap)), cap)

    def test_the_by_severity_sentence_is_whole(self):
        line = first(alert("심각도별 알림 수", 1_000))
        # main: "… 해소 0건)이 읽은 1,000건 안(…) -- 심각도별(by severity) CRITICAL 252건, …" -- the sentence broke off at "안".
        self.assertTrue(line.startswith("알람 1000건(진행 중 1000건, 해소 0건) -- 심각도별(by severity, 읽은 1,000건 기준) CRITICAL 252건, "), line)


class TestANamedAlertAnswerSaysTheKindItFound(unittest.TestCase):
    """O-44 (G-08 남김): "esx08 호스트 알림 현황" 의 머리줄에 종류가 없었다 -- 이름이 있으면 종류를 읽지 않는다."""

    def test_the_kind_stands_beside_the_name_when_every_alert_left_is_of_it(self):
        self.assertTrue(first(A._ask("esx08 호스트 알림 현황")).startswith(
            "호스트(HostSystem) 대상(object) 'esx08' 알람 2건(진행 중 2건, 해소 0건)이 있습니다 -- CRITICAL 1, WARNING 1."))
        self.assertTrue(first(A._ask("ks-wld-cl01 클러스터 알림 현황")).startswith(
            "클러스터(ClusterComputeResource) 대상(object) 'ks-wld-cl01' 알람 1건(진행 중 1건, 해소 0건)이 있습니다"))

    def test_no_kind_is_said_when_the_sentence_said_none_or_the_objects_are_another_kind(self):
        self.assertTrue(first(A._ask("esx08 알림 현황")).startswith("대상(object) 'esx08' 알람 2건"))
        # The name is a host's; "VM" in the sentence is not what the alerts sit on.
        self.assertNotIn("VM(VirtualMachine) 대상", first(A._ask("esx08 VM 알림 현황", name="esx08")))
        self.assertTrue(first(A._ask("prod-host-a 알림", client=A.LabClient(
            alerts=[A._alert("Host lost", "CRITICAL", "hp")], resources=[A._res("hp", "prod-host-a", "HostSystem")]), name="prod-host-a")).startswith(
            "대상(object) 'prod-host-a' 알람 1건"))                       # "host" inside the name is no kind said

    def test_zero_alerts_say_no_kind(self):
        line = first(A._ask("ks-mgmt-cl01 클러스터 알림 현황"))
        self.assertIn("대상(object) 'ks-mgmt-cl01' 알람은 0건이나", line)      # the sentence confirmed on 159 stays

    def test_the_gateways_by_object_reader_still_finds_the_totals(self):
        line = first(A._ask("esx08 호스트 알림 현황"))
        self.assertEqual(GW_FLEET_TOTAL.search(line).groups(), ("2", "2"))


class TestAHostPartBesideTheNameIsNotASecondObject(unittest.TestCase):
    """O-29 (#650, 159 11-15): "esx08 vmk0 지난 24시간 CPU 사용률 추이" -> main 은 no_match(이름이 둘로 읽혀 검색 폴백)."""

    LINE = "'{part}' 은(는) 장치(부품) 이름이라 따로 읽지 않고 esx08 전체의 값입니다(whole object, not {part})."

    def test_a_cpu_or_memory_sentence_is_the_hosts_and_line_one_says_so(self):
        for q, part, metric in (("esx08 vmk0 지난 24시간 CPU 사용률 추이", "vmk0", "CPU"), ("esx08 vmk0 지난 24시간 CPU 사용률", "vmk0", "CPU"),
                                ("esx08 vmnic1 지난 7일 CPU 사용률 추이", "vmnic1", "CPU"),
                                ("esx08 vmnic0 메모리 사용률 지난 7일", "vmnic0", "메모리"),
                                ("esx08 vmk0 vmk1 지난 24시간 CPU 사용률 추이", "vmk0·vmk1", "CPU")):
            for cap in (1_000, 1_500, 2_800):
                with self.subTest(q=q, cap=cap):
                    out = ask("ops_query", {"request": q}, cap)
                    self.assertIsNone(out.get("error"), out)
                    lines = out["reply"].splitlines()
                    self.assertEqual(lines[0], self.LINE.format(part=part))
                    self.assertTrue(lines[2].startswith(f"esx08.rainbow.lab {metric} 사용률, 기간(period) "), lines[2])
                    self.assertLessEqual(wire_len(out), cap)

    def test_a_network_or_disk_sentence_with_a_part_is_mains_no_match(self):
        # 리뷰 R809-2: 부품을 빼고 호스트 합계(또는 CPU 사용률)를 말없이 답했다 -- 그 부품의 값을 물은 문장이다.
        # Review R809-2: the part was dropped and the host's total (or CPU usage) answered without a word.
        for q in ("esx08 vmnic0 수신 추이 지난 7일", "esx08 vmnic1 송신량 추이 지난 7일", "esx08 vmk0 vmotion 트래픽 지난 24시간",
                  "esx08 vmnic0 네트워크 사용량 지난 24시간", "esx08 vmnic0 네트워크 사용률 지난 24시간",
                  "esx08 vmnic0 지난 7일 네트워크 수신량 추이", "esx08 vmhba1 지난 24시간 디스크 지연 추이",
                  "esx08 vmhba0 지난 7일 읽기 지연 시간", "esx08 vmnic0 CPU 사용률과 네트워크 수신 추이 지난 7일"):
            with self.subTest(q=q):
                self.assertEqual(S.lab_service(M.MetricLab())._sentence_object(q), "")
                self.assertEqual(ask("ops_query", {"request": q}).get("error"), "no_match")

    def test_two_real_names_are_still_two(self):
        svc = S.lab_service(M.MetricLab())
        self.assertEqual(svc._sentence_object("esx08 esx09 지난 24시간 CPU 사용률 추이"), "")
        self.assertEqual(svc._sentence_object("esx08 지난 24시간 CPU 사용률 추이"), "esx08")
        self.assertEqual(svc._sentence_object("vmk0 지난 24시간 CPU 사용률 추이"), "vmk0")       # alone it is the name asked
        self.assertNotIn("부품 이름", metric("esx08 지난 24시간 CPU 사용률 추이")["reply"])


class TestTheSlowdownVerdictLineAndItsChips(unittest.TestCase):
    """O-36 (Q701-3): 그래프가 칩으로 밀리거나 칩도 빠진 답의 판정 줄이 "아래 표와 그래프" 였다."""

    Q = "db-01 어제 15시부터 디스크 문제로 느려졌어"

    def ask(self, cap):
        with mock.patch("product_mcp.slowdown.time.time", return_value=S.NOW / 1000.0), \
                mock.patch("product_mcp.slowchart.time.time", return_value=S.NOW / 1000.0):
            paging.clear()
            slowchart.clear()
            return S.run(S.lab(cap=cap).query(self.Q))

    def test_the_line_says_chart_only_when_a_chart_is_there(self):
        for cap in (880, 904, 1_000, 1_500, 2_800):
            with self.subTest(cap=cap):
                out = self.ask(cap)
                self.assertLessEqual(wire_len(out), cap)
                line = out["reply"].splitlines()[0] if "```" not in out["reply"] else out["reply"]
                if "```" in out["reply"]:
                    self.assertIn("아래 표와 그래프는 이 층이 먼저.", line)
                else:
                    self.assertNotIn("그래프는 이 층이", line)                # main: "아래 표와 그래프는 이 층이 먼저." at 880 … 1,500
                    self.assertTrue(line.endswith("아래 표는 이 층이 먼저."), line)

    def test_chips_are_an_ordered_subset_and_one_that_fits_stays(self):
        # 관리자 결정 12-09(#956 O-36 "건너뛰기 허용"): 좁은 상한의 칩은 넓은 상한 칩의 앞부분이 아니라 순서를 지킨 부분집합이다 --
        # 첫 칩이 넘쳐도 들어가는 뒤의 칩 하나는 남는다(전에는 칩이 모두 빠졌다, #701 Q701-2).
        # Admin 12-09 (#956 O-36 "allow the skip"): the narrow cap's chips are an ordered subset of the wide cap's, not its
        # head -- with the first chip over, a later one that fits stays (all chips used to go, #701 Q701-2).
        wide = self.ask(1_500)["next"]
        for cap in (884, 904, 1_000):
            with self.subTest(cap=cap):
                out = self.ask(cap)
                got = out.get("next") or []
                self.assertLessEqual(wire_len(out), cap)
                it = iter(wide)
                self.assertTrue(all(any(c == w for w in it) for c in got), (got, wide))
                self.assertTrue(got, "a chip that fits on its own stays")

    def test_the_kept_chip_is_the_first_in_order_that_fits(self):
        # R991 P3-1: 들어가는 칩이 여럿이면 순서상 첫 것 -- 904 에서 "알림 보여줘" 가 아니라 "느려진 원인 분석".
        # R991 P3-1: of the chips that fit, the first in order -- at 904 "원인 분석", not "알림 보여줘".
        self.assertEqual(self.ask(904)["next"], ["db-01 느려진 원인 분석"])
        self.assertEqual(self.ask(884)["next"], ["db-01 알림 보여줘"])

    def test_the_first_chip_is_still_the_one_kept_when_it_fits(self):
        self.assertEqual(self.ask(1_000)["next"], ["db-01 10월 26일 15시부터 변화 시점 그래프 보여줘"])


if __name__ == "__main__":
    unittest.main()
