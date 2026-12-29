"""charts.py -- mermaid gantt/pie beside the products' tables, and the follow-up sentences that draw them alone
(admin, 2026-10-29). Each product's real code behind the handover middleware, as test_incident's lab."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first (#659 G-33, R677-2)
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import test_issues as TI                                                          # noqa: E402

from brcm_mcp import charts                                                       # noqa: E402
from brcm_mcp.handover import pre_route                                           # noqa: E402

KST = charts.KST
NOW = dt.datetime(2026, 10, 29, 21, 0, tzinfo=KST)
THREE = {"vcenter_query", "ops_query", "logs_query"}


def pinned(fn):
    def run(*a, **kw):
        with mock.patch.object(charts, "now", return_value=NOW):
            return fn(*a, **kw)
    return run


class TestMermaidText(unittest.TestCase):
    def test_labels_lose_what_mermaid_reads_as_syntax(self):
        self.assertEqual(charts.safe('Ping test: "large" packet; #1 [x]'), "Ping test large packet 1 x")
        self.assertEqual(charts.safe(""), "-")

    def test_stamps_of_every_product_read_as_kst(self):
        self.assertEqual(charts.when("2026-10-29 16:00 KST"), dt.datetime(2026, 10, 29, 16, 0, tzinfo=KST))
        base = charts.when("10-27 17:03")
        self.assertEqual((base.month, base.day, base.hour), (10, 27, 17))
        self.assertEqual(charts.when("17:08", base=base), base.replace(minute=8))
        self.assertIsNone(charts.when("17:08"))                         # a bare clock needs a day
        self.assertIsNone(charts.when("-"))

    def test_gantt_rows_and_pie_slices(self):
        a = dt.datetime(2026, 10, 23, 22, 14, tzinfo=KST)
        g = charts.gantt("t", [("CRITICAL", "Datastore: running out", a, NOW, "crit, active"),
                               ("WARNING", "x", NOW, NOW, "active")])
        self.assertIn("  section CRITICAL\n  Datastore running out :crit, active, 2026-10-23 22:14, 2026-10-29 21:00", g)
        self.assertTrue(g.startswith("%%{init: "))
        # QA round 2 F8: a 12-second bar compared before stamping came out "22:59, 22:59" and vanished.
        t = dt.datetime(2026, 10, 29, 22, 59, 0, tzinfo=KST)
        self.assertIn(" :2026-10-29 22:59, 2026-10-29 23:00", charts.gantt("t", [("s", "x", t, t + dt.timedelta(seconds=12), "")]))
        self.assertIn("  x :active, 2026-10-29 21:00, 2026-10-29 21:01", g)   # a zero-length bar is widened to draw
        self.assertIn("axisFormat %m-%d\n  tickInterval 1day\n", g)                    # a six-day span: one tick a day
        # 159 10-29: a one-minute span drew dozens of overlapping "10-28 00:00" labels -- ticks follow the span.
        short = charts.gantt("t", [("h", "x", a, a + dt.timedelta(minutes=1), "crit")])
        self.assertIn("axisFormat %H:%M\n  tickInterval 5minute\n", short)
        month = charts.gantt("t", [("h", "x", a - dt.timedelta(days=40), NOW, "")])
        self.assertIn("tickInterval 1week", month)
        p = charts.pie("sev", [("WARNING", 14), ("CRITICAL", 3), ("INFO", 0)])
        self.assertEqual(p, charts.PIE_INIT + '\npie showData\n  title 『 sev 』\n  "WARNING" : 14\n  "CRITICAL" : 3')
        # The title is wrapped in corner brackets like the Operations line charts', at their 16px.
        self.assertIn("\n  title 『 t 』\n", g)
        self.assertIn('"themeCSS":".titleText{font-size:16px!important}', g)
        folded = charts.pie("p", [(f"p{i}", 10 - i) for i in range(10)])
        self.assertIn('"기타 2종" : 3', folded)
        # QA F5: 1e+06 is a syntax error to mermaid; two names cut to the same 40 chars kept only the first slice.
        big = charts.pie("b", [("syslog", 1364964.0), ("x", 2.5)])
        self.assertIn('"syslog" : 1364964\n  "x" : 2.5', big)
        same = charts.pie("s", [("가" * 45, 3), ("가" * 44 + "나", 2)])
        self.assertIn(f'"{"가" * 36} (2)" : 2', same)

    def test_every_chart_block_has_a_blank_line_above_and_the_gantt_a_reading_line_under_it(self):
        """dev-A 2026-11-04: a blank line above every graph to set it off; a line under the gantt telling how to read it -- not under the pie."""
        with mock.patch.object(charts, "now", return_value=NOW):
            g = charts.fence(charts.gantt("t", [("s", "x", NOW, NOW, "")]))
        p = charts.fence(charts.pie("t", [("a", 1)]))
        self.assertTrue(g.startswith(charts.SPACER + "\n\n```mermaid\n"))
        self.assertTrue(p.startswith(charts.SPACER + "\n\n```mermaid\n"))
        with mock.patch.object(charts, "now", return_value=NOW):
            reading = charts.gantt_reading()
            self.assertTrue(g.endswith("\n```\n" + charts.CAPTION_MARK + reading))
            self.assertEqual(charts.reading_of(charts.gantt("t", [("s", "x", NOW, NOW, "")])), charts.CAPTION_MARK + reading)
        # dev-A 11-05: 붉은 선이 어느 시각인지 줄이 말한다 (상수는 숫자가 없어야 하므로 시각은 그릴 때 채운다).
        self.assertIn("붉은 선은 지금(10-29 21:00 KST 기준)입니다.", reading)
        # 원형은 기본적으로 읽는 법이 없다(dev-A 11-04). BRCM_PIE_READING=on 이면 되살아나므로
        # (#271 데모 보험), 하드코딩 대신 READING 이 말하는 것과 같은지 본다.
        if "pie" in charts.READING:
            self.assertTrue(p.endswith("\n```\n" + charts.CAPTION_MARK + charts.READING["pie"]))
            self.assertIn("읽는 법", p)
            self.assertEqual(charts.reading_of(charts.pie("t", [("a", 1)])), charts.CAPTION_MARK + charts.READING["pie"])
        else:
            self.assertTrue(p.endswith("\n```"))
            self.assertNotIn("읽는 법", p)
            self.assertEqual(charts.reading_of(charts.pie("t", [("a", 1)])), "")
            self.assertEqual(charts.reading_of(charts.pie("t", [("a", 1)], colors=charts.SEVERITY_COLORS)), "")
        self.assertTrue(charts.GANTT_READING.startswith("읽는 법: "))
        # No numbers in the line: the model would read a value off the picture and get it wrong (#153).
        self.assertFalse(re.search(r"\d", charts.GANTT_READING))
        # Any other diagram (a topology) has no such line here.
        self.assertEqual(charts.reading_of("flowchart TB\n  a --> b"), "")
        self.assertEqual(charts.fence("flowchart TB\n  a --> b"), charts.SPACER + "\n\n```mermaid\nflowchart TB\n  a --> b\n```")

    def test_the_gantt_is_the_line_charts_canvas_and_the_pie_is_drawn_at_70_percent(self):
        init = json.loads(charts.gantt("t", [("s", "x", NOW, NOW, "")]).split("\n", 1)[0][len("%%{init: "):-len("}%%")])
        self.assertEqual(init["gantt"]["useWidth"], 800)                      # the line charts' canvas: one font size on screen
        self.assertGreaterEqual(init["gantt"]["barHeight"], 30)
        self.assertGreaterEqual(init["gantt"]["fontSize"], 16)
        pie = json.loads(charts.pie("t", [("a", 1)]).split("\n", 1)[0][len("%%{init: "):-len("}%%")])
        self.assertIn("scale(0.7)", pie["themeCSS"])
        # The scaled group is mermaid's outer group, "translate(225,225)"; its title grows by 1/0.7 to come out at 16px.
        self.assertIn('g[transform="translate(225,225)"]', pie["themeCSS"])
        self.assertEqual(pie["themeVariables"]["pieTitleTextSize"], "23px")
        # mermaid turns every ' in an init directive into ", which would break the JSON string: none may be used.
        self.assertNotIn("'", charts.PIE_INIT + charts.GANTT_INIT)

    def test_the_severity_pie_pins_one_colour_to_each_level_whatever_the_order(self):
        """dev-A 11-04: Critical red, Immediate orange, Warning yellow, Information grey -- mermaid colours by slice order, so by name here."""
        def colours(slices):
            p = charts.pie("sev", slices, colors=charts.SEVERITY_COLORS)
            theme = json.loads(re.search(r"%%\{init: (.*)\}%%", p).group(1))["themeVariables"]
            names = re.findall(r'^  "([^"]+)" : ', p, re.M)
            return {n: theme.get(f"pie{i}") for i, n in enumerate(names, 1)}, names
        want = {"CRITICAL": "#e53935", "IMMEDIATE": "#fb8c00", "WARNING": "#fdd835", "INFORMATION": "#9e9e9e"}
        for slices in ([("CRITICAL", 3), ("IMMEDIATE", 1), ("WARNING", 14), ("INFORMATION", 8)],
                       [("CRITICAL", 20), ("IMMEDIATE", 9), ("WARNING", 5), ("INFORMATION", 1)],
                       [("INFORMATION", 30), ("IMMEDIATE", 9), ("CRITICAL", 5), ("WARNING", 1)]):
            got, names = colours(slices)
            self.assertEqual(got, want, names)
        self.assertEqual(colours([("INFO", 2), ("CRITICAL", 1)])[0], {"INFO": "#9e9e9e", "CRITICAL": "#e53935"})   # the short spelling is grey too
        # A level that is not there leaves the others' colours alone; a slice the map does not name keeps mermaid's own.
        got, _ = colours([("WARNING", 4), ("CRITICAL", 2)])
        self.assertEqual(got, {"WARNING": "#fdd835", "CRITICAL": "#e53935"})
        self.assertNotIn("'", charts.pie("sev", [("CRITICAL", 1)], colors=charts.SEVERITY_COLORS))
        self.assertNotIn("pie2", charts.pie("x", [("a", 2), ("b", 1)], colors={"a": "#111111"}))

    def test_the_severity_pie_is_written_in_one_fixed_order_not_by_size(self):
        """dev-A 11-04 (159 screenshot: WARNING 16, CRITICAL 4, INFORMATION 4, IMMEDIATE 2 -- the legend ran by count): Critical, Immediate,
        Warning, Information, whatever the counts. Other pies keep the largest-first order."""
        def names(slices, **kw):
            return re.findall(r'^  "([^"]+)" : (\d+)', charts.pie("sev", slices, colors=charts.SEVERITY_COLORS, **kw), re.M)
        self.assertEqual(names([("CRITICAL", 4), ("IMMEDIATE", 2), ("WARNING", 16), ("INFORMATION", 4)]),
                         [("CRITICAL", "4"), ("IMMEDIATE", "2"), ("WARNING", "16"), ("INFORMATION", "4")])
        self.assertEqual([n for n, _ in names([("INFORMATION", 30), ("WARNING", 9), ("IMMEDIATE", 5), ("CRITICAL", 1)])],
                         ["CRITICAL", "IMMEDIATE", "WARNING", "INFORMATION"])
        self.assertEqual([n for n, _ in names([("WARNING", 4), ("CRITICAL", 2)])], ["CRITICAL", "WARNING"])         # a missing level leaves a gap-free list
        self.assertEqual([n for n, _ in names([("INFO", 2), ("CRITICAL", 1)])], ["CRITICAL", "INFO"])
        # The colours follow the slices: the palette is written in the same order.
        p = charts.pie("sev", [("CRITICAL", 4), ("IMMEDIATE", 2), ("WARNING", 16), ("INFORMATION", 4)], colors=charts.SEVERITY_COLORS)
        theme = json.loads(re.search(r"%%\{init: (.*)\}%%", p).group(1))["themeVariables"]
        self.assertEqual([theme[f"pie{i}"] for i in (1, 2, 3, 4)], ["#e53935", "#fb8c00", "#fdd835", "#9e9e9e"])
        # A pie without colours is still largest first.
        plain = re.findall(r'^  "([^"]+)" : ', charts.pie("x", [("a", 1), ("b", 5), ("c", 3)]), re.M)
        self.assertEqual(plain, ["b", "c", "a"])

    def test_the_alert_gantt_runs_critical_immediate_warning_information_in_the_pies_colours(self):
        """dev-A 11-04: the gantt's sections and colours as the pie's -- Critical red, Immediate orange, Warning yellow, Information grey,
        in that order whatever the start times (mermaid classes a plain bar task<n> and its band section<n> by the section's place)."""
        rows = [{"alert": f"a{i}", "object": f"obj{i}", "severity": sev, "start": f"2026-11-0{i} 08:00 KST"}
                for i, sev in enumerate(["INFORMATION", "WARNING", "IMMEDIATE", "WARNING", "CRITICAL"], 1)]
        made = charts.ops_alert_charts("알림(Alerts) 진행 중(ACTIVE) 5건 -- CRITICAL 1, IMMEDIATE 1, WARNING 2, INFORMATION 1.", rows)
        code = next(c for c in made if c.kind == "gantt").render()
        # Each band carries its level's count from the head, as the pie's slice does (dev-A, 159 11-05).
        self.assertEqual(re.findall(r"^  section (.+)$", code, re.M), ["CRITICAL 1건", "IMMEDIATE 1건", "WARNING 2건", "INFORMATION 1건"])
        css = json.loads(re.search(r"%%\{init: (.*)\}%%", code).group(1))["themeCSS"]
        for i, (fill, text) in enumerate([("#e53935", "#ffffff"), ("#fb8c00", "#ffffff"), ("#fdd835", "#212121"), ("#9e9e9e", "#ffffff")]):
            self.assertIn(f".task{i}{{fill:{fill}!important", css)
            self.assertIn(f".section{i}{{fill:{fill}!important;opacity:.14!important}}", css)
            self.assertIn(f".taskText{i}{{fill:{text}!important}}", css)
        self.assertNotIn(":crit", code)
        self.assertNotIn(":active", code)
        self.assertNotIn("'", code.split("\n", 1)[0])                                              # mermaid turns every ' in an init into "
        # A missing level shifts the later sections up: the CSS is for the sections as drawn.
        no_imm = [r for r in rows if r["severity"] != "IMMEDIATE"]
        code = next(c for c in charts.ops_alert_charts("CRITICAL 1, WARNING 2, INFORMATION 1", no_imm) if c.kind == "gantt").render()
        css = json.loads(re.search(r"%%\{init: (.*)\}%%", code).group(1))["themeCSS"]
        self.assertIn(".task1{fill:#fdd835!important", css)                                        # WARNING is the second section now
        self.assertIn(".task2{fill:#9e9e9e!important", css)
        # Other gantts (log patterns, vCenter alarms) keep their tags and colours.
        self.assertNotIn(".task0{fill", charts.gantt("t", [("esx11", "x", NOW, NOW, "crit")]))

    def test_other_pies_keep_mermaids_own_colours(self):
        self.assertNotIn("pie1", charts.PIE_INIT)
        self.assertEqual(charts.pie("p", [("a", 2), ("b", 1)]).split("\n", 1)[0], charts.PIE_INIT)
        self.assertEqual(charts.pie_init(), charts.PIE_INIT)

    def test_the_operations_alert_pie_is_the_one_that_carries_the_severity_colours(self):
        made = charts.ops_alert_charts("VCF Operations 진행 중 알림 26건 (CRITICAL 3, IMMEDIATE 1, WARNING 14, INFORMATION 8)", [], total=26)
        pie = next(c for c in made if c.kind == "pie")
        code = pie.render()
        self.assertIn('"pie1":"#e53935","pie2":"#fb8c00","pie3":"#fdd835","pie4":"#9e9e9e"', code)      # CRITICAL, IMMEDIATE, WARNING, INFORMATION
        self.assertIn('  "CRITICAL" : 3\n  "IMMEDIATE" : 1\n  "WARNING" : 14\n  "INFORMATION" : 8', code)

    def test_a_december_stamp_read_in_january_is_last_years(self):
        with mock.patch.object(charts, "now", return_value=dt.datetime(2027, 1, 2, 9, 0, tzinfo=KST)):
            self.assertEqual(charts.when("12-30 23:50").year, 2026)                 # QA F6
            self.assertEqual(charts.when("01-01 00:10").year, 2027)


class TestSeverityCounts(unittest.TestCase):
    def test_the_information_level_is_a_slice_too(self):
        # 159 11-02: "CRITICAL 3, IMMEDIATE 3, WARNING 16, INFORMATION 4" drew a 22-of-26 pie.
        head = "알림(Alerts) 진행 중(ACTIVE) 26건 -- CRITICAL 3, IMMEDIATE 3, WARNING 16, INFORMATION 4. CRITICAL 3건 중 3건 표시(showing 3 of 3)."
        pie = [c for c in charts.ops_alert_charts(head, [], 26) if c.kind == "pie"][0]
        self.assertEqual(pie.slices, [("CRITICAL", 3), ("IMMEDIATE", 3), ("WARNING", 16), ("INFORMATION", 4)])


class TestTheFollowUpSentence(unittest.TestCase):
    def test_which_kind_and_which_base_question(self):
        self.assertEqual(charts.kind_of("진행 중 알림 간트 차트로 그려줘"), "gantt")
        self.assertEqual(charts.kind_of("알림 심각도 원형 그래프로 그려줘"), "pie")
        self.assertEqual(charts.kind_of("지난 7일 로그 패턴 파이 차트"), "pie")
        self.assertEqual(charts.kind_of("db-01 CPU 추이 그래프"), "")           # a line chart is Operations' own
        self.assertEqual(charts.kind_of("원형 알림"), "")                       # no drawing word
        self.assertEqual(charts.base_question("진행 중 알림 간트 차트로 그려줘", THREE), ("ops_query", "현재 인프라 주요 이슈"))
        self.assertEqual(charts.base_question("지난 3일 로그 패턴 간트 차트로 그려줘", THREE), ("logs_query", "지난 3일 오류 로그 보여줘"))
        self.assertEqual(charts.base_question("vCenter 알람 원형 그래프로 그려줘", THREE), ("vcenter_query", "vCenter 트리거된 알람 보여줘"))
        self.assertIsNone(charts.base_question("데이터스토어 사용 공간 원형 그래프로 그려줘", THREE))   # the fleet's shares: no chart (admin 10-31 02:16)
        self.assertEqual(charts.base_question("sc-nfs01-ds 사용 공간 원형 그래프로 그려줘", THREE),
                         ("vcenter_query", "sc-nfs01-ds 사용률이 높은 이유"))                # one datastore's composition
        self.assertIsNone(charts.base_question("알림 간트 차트로 그려줘", {"vcenter_query"}))   # Operations not mounted
        # QA F4: a named object's chart would be the fleet's; NSX's alarms are not Operations'; 파이프라인 is no pie;
        # a datastore list has no time axis.
        self.assertIsNone(charts.base_question("esx11 로그 타임라인 그려줘", THREE))
        self.assertIsNone(charts.base_question("ks-gpu-vm01 알림 간트 차트로 그려줘", THREE))
        self.assertIsNone(charts.base_question("NSX 알람 원형 그래프로 그려줘", THREE))
        self.assertEqual(charts.kind_of("CI 파이프라인 로그 그림 그려줘"), "")
        self.assertIsNone(charts.base_question("데이터스토어 용량 타임라인 그려줘", THREE))
        # Two names are names too (refactor review (c)): not the fleet's chart either.
        self.assertIsNone(charts.base_question("esx11 esx08 로그 타임라인 그려줘", THREE))
        self.assertIsNone(charts.base_question("esx11 하고 esx08 알림 간트 차트로 그려줘", THREE))

    def test_pre_route_sends_it_to_the_chart_route_from_any_tool(self):
        for tool in ("ops_query", "vcenter_query", "logs_query"):
            self.assertEqual(pre_route(tool, "진행 중 알림 간트 차트로 그려줘", {}, None, THREE), [(charts.ROUTE, "chart follow-up")])
        self.assertNotEqual(pre_route("ops_query", "db-01 CPU 히트맵", {}, None, THREE), [(charts.ROUTE, "chart follow-up")])
        with mock.patch.dict(os.environ, {"BRCM_CHARTS": "off"}):
            self.assertNotEqual(pre_route("ops_query", "진행 중 알림 간트 차트로 그려줘", {}, None, THREE),
                                [(charts.ROUTE, "chart follow-up")])


class TestBesideTheTable(unittest.TestCase):
    """The admin's rule: table and charts together when they fit, otherwise chips that draw each alone."""

    @pinned
    def test_operations_alert_list_gets_the_pie_and_the_gantt_under_its_cap(self):
        out = TI.Lab().ask("ops_query", "진행 중 알림 보여줘")
        reply = out["reply"]
        self.assertIn("| 알림(Alert) |", reply)                                              # the table stays
        # The severities run Critical, Immediate, Warning whatever the sizes (dev-A 11-04): red is slice 1, orange 2, yellow 3.
        self.assertIn("```mermaid\n" + charts.pie_init(["#e53935", "#fb8c00", "#fdd835"]) + "\npie showData\n  title 『 진행 중 알림 10건 심각도 』\n  \"CRITICAL\" : 3\n  \"IMMEDIATE\" : 3\n  \"WARNING\" : 4\n```", reply)
        self.assertIn("%%\ngantt\n  title 『 진행 중 알림 3/10건 -- 10-15 08:00 ~ 10-29 21:00 』", reply)   # the page's rows of the whole list (QA F8); the range is the bars', the colon kept
        # The bar is named by its object too (Operations' 대상(Object) column, 11-02): the short host name first.
        self.assertIn("  section CRITICAL 3건\n  ks-mgmt-cl01 - vSAN cluster health is red :2026-10-15 08:00, 2026-10-29 21:00", reply)   # coloured by section, no tag
        self.assertIn("  esx11 - Host has lost connection to vCenter Ser… :2026-10-15", reply)   # 48-char label cap
        self.assertIn(".task0{fill:#e53935!important", reply)                                    # CRITICAL's red, as the pie's
        self.assertIn("exactly as they are", out["note"])
        self.assertNotIn("간트 차트로 그려줘", " ".join(out.get("next") or []))           # drawn, so no chip
        self.assertLessEqual(charts.wire_len(out), 2800)

    @pinned
    def test_past_the_cap_the_charts_become_chips_in_order(self):
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1100"}):          # the table fits, no chart does
            out = TI.Lab().ask("ops_query", "진행 중 알림 보여줘")
        self.assertNotIn("```mermaid", out["reply"])
        self.assertEqual(out["next"][-2:], ["알림 심각도 원형 그래프로 그려줘", "진행 중 알림 간트 차트로 그려줘"])
        # Operations' own chips first. This lab has no alert definitions, so no fix question is offered (#413, QA 612-1)
        # and the alert question leads; the capacity chip that used to pad the list is gone.
        self.assertTrue(out["next"][0].startswith("지난 7일 알람 요약"))
        self.assertFalse([c for c in out["next"] if "용량" in c or "개선 항목" in c])

    @pinned
    def test_the_logs_pattern_table_gets_what_fits_and_a_chip_for_the_rest(self):
        # The frame (init line, 읽는 법) costs a chart ~240 chars: at 2,700 neither chart fits any more
        # (the pie did before), at 3,000 the pie does and the gantt is a chip. (2,800 until the `&nbsp;` line went, 11-04.)
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "3000"}):
            out = TI.Lab().ask("logs_query", "지난 7일 오류 로그 보여줘")
        self.assertIn("```mermaid\n" + charts.PIE_INIT + "\npie showData\n  title 『 지난 7일 로그 패턴 건수", out["reply"])
        self.assertIn('"원격 syslog 전송 끊김(Logs 로 못 보냄)" : 6', out["reply"])
        self.assertEqual(out["next"], ["지난 7일 로그 패턴 간트 차트로 그려줘"])               # the gantt did not fit at 3,000
        self.assertLessEqual(charts.wire_len(out), 3000)
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "2700"}):
            plain = TI.Lab().ask("logs_query", "지난 7일 오류 로그 보여줘")
        self.assertNotIn("```mermaid", plain["reply"])
        self.assertEqual(plain["next"], ["지난 7일 로그 패턴 간트 차트로 그려줘", "지난 7일 로그 패턴 원형 그래프로 그려줘"])

    @pinned
    def test_vcenter_alarms_carry_their_charts_beside_the_table(self):
        out = TI.Lab().ask("vcenter_query", "vCenter 트리거된 알람 보여줘")
        self.assertIn("table", out["data"])
        self.assertEqual(len(out["charts"]), 2)
        # One section per severity, red = CRITICAL, yellow = WARNING, the colours of Operations' alerts (dev-A, 2026-11-05).
        self.assertIn("  section CRITICAL\n  esx11 - Host connection and power state :2026-10-27 10:12, 2026-10-29 21:00", out["charts"][0])
        self.assertIn("  section WARNING\n", out["charts"][0])
        self.assertIn(".task0{fill:#e53935!important", out["charts"][0])
        self.assertTrue(out["charts"][0].startswith(charts.SPACER + '\n\n```mermaid\n%%{init: {"gantt":{"useWidth":800'))
        self.assertTrue(out["charts"][0].endswith(charts.CAPTION_MARK + charts.gantt_reading()))
        self.assertIn('"CRITICAL" : 1\n  "WARNING" : 1', out["charts"][1])
        self.assertIn('"pie1":"#e53935","pie2":"#fdd835"', out["charts"][1])

    @pinned
    def test_a_named_datastore_gets_its_space_composition_pie_and_the_list_stays_a_table(self):
        # Admin 10-31 02:16: the fleet's used-space pie says nothing; what matters is one datastore's split --
        # its VMs, the files no VM owns, the free space -- drawn from vCenter's "사용률이 높은 이유" answer.
        out = TI.Lab().ask("vcenter_query", "데이터스토어 목록이랑 용량 보여줘")
        self.assertIn("table", out["data"])
        self.assertNotIn("charts", out)
        # The dryrun's vCenter gives whole-disk VM sizes ("VM 전체 디스크 기준"), which exceed the datastore's
        # used space: no pie, no chip -- slices past the total would be a lie (QA F2 on #159).
        users = TI.Lab().ask("vcenter_query", "rainbow-sr01-ds-01 사용률이 높은 이유", name="rainbow-sr01-ds-01")
        self.assertNotIn("charts", users)
        self.assertNotIn("원형 그래프", " ".join(users["next"]))
        alone = TI.Lab().ask("ops_query", "rainbow-sr01-ds-01 사용 공간 원형 그래프로 그려줘")
        self.assertEqual(alone["used"], {"source": "gateway-chart", "from": "vcenter_query", "base": "rainbow-sr01-ds-01 사용률이 높은 이유"})
        self.assertEqual(alone["error"], "no_chart")
        # A real per-datastore answer (159's sc-nfs01-ds): the VM, the files no VM owns, the free space.
        table = "| vm | used_GB | provisioned_GB | power_state |\n|---|---|---|---|\n| sc-fill01 | 15.6 | 22.0 | poweredOn |"
        [c] = charts.vc_datastore_space_charts({"headline": "sc-nfs01-ds: 전체 19.5 GB 중 18.5 GB 사용(94.8%), 남은 1.01 GB. VM 1대 중 상위 1대입니다.",
                                               "data": {"table": table}})
        self.assertEqual(c.slices, [("sc-fill01", 15.6), ("VM 외 파일(ISO·로그 등)", 2.9), ("여유", 1.0)])
        self.assertEqual(c.title, "sc-nfs01-ds 공간 구성(GB) -- 전체 20 GB")
        # The "assumed" line before the figures and a "<0.01" free space still parse (QA F5).
        [c] = charts.vc_datastore_space_charts({"headline": "직전 목록에서 사용률이 가장 높은 sc-nfs01-ds 기준입니다. sc-nfs01-ds: 전체 19.5 GB 중 19.5 GB 사용(100.0%), 남은 <0.01 GB. VM 1대 중 상위 1대입니다.",
                                               "data": {"table": table}})
        self.assertEqual(c.slices[-1], ("여유", 0.0))
        # A format or scope word is not a datastore name (QA F3).
        for q in ("VMFS 데이터스토어 사용 공간 원형 그래프", "vSAN 데이터스토어 사용 공간 파이 차트", "esx11 데이터스토어 사용 공간 원형 그래프"):
            self.assertIsNone(charts.base_question(q, THREE), q)
        self.assertEqual(charts.base_question("sc-nfs01-ds 사용 공간을 원형 그래프로 보여줘", THREE),
                         ("vcenter_query", "sc-nfs01-ds 사용률이 높은 이유"))

    @pinned          # The caps below were measured inside 2026: from 2027 the title says both years, ten characters more.
    def test_the_table_has_exactly_as_many_rows_as_the_gantt_has_bars(self):
        # dev-A (11-05): 상한 안에 간트와 표가 함께 들어가야 하므로 줄 수(rows_n)가 양쪽을 **같이**
        # 자른다 -- 같은 정렬, 같은 [:rows_n]. 따로 자르면 제목의 n/m건과 표가 다른 알림을 말한다.
        # (이 픽스처의 티어 페이지는 CRITICAL 3건이라 막대가 늘 3개다. 실측: 표가 드는 최소 상한은 2,156자이고 시험은 2,160 으로 건다(여유 4자) -- 붉은 선의 시각이 읽는 법 줄에 들어와 20자 늘어 문턱이 2,100 -> 2,110 으로 옮겼고, 제목이 "시작부터 지금까지"(9자) 대신 시각 구간("10-15 08:00 ~ 11-06 16:34", 25자)을 말해 16자 늘어 2,110 -> 2,125 로 옮겼다. 구역 이름을 띠의 왼쪽 위로 올리는 CSS 가 지시문에 35자를 더해 2,125 -> 2,160 으로 옮겼다.)
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "2160"}):
            out = TI.Lab().ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
        reply = out["reply"]
        bars = len([ln for ln in reply.splitlines() if ln.startswith("  ") and " :" in ln and "section" not in ln])
        rows = len([ln for ln in reply.splitlines() if ln.startswith("| ") and "알림(Alert)" not in ln])
        self.assertEqual((bars, rows), (3, 3), reply)
        self.assertIn("알림 3/10건", reply)                          # 제목도 같은 수를 말한다

    @pinned
    def test_a_tight_cap_drops_the_table_before_the_gantt(self):
        # 표까지는 안 들어가는 상한(실측 1,700~2,000): 차트가 질문받은 것이므로 표를 먼저 버린다.
        # 이 구간의 답은 표를 넣기 전(11-04~05)의 답과 글자까지 같아야 한다 -- 바닥이 밀리면 안 된다.
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1800"}):
            out = TI.Lab().ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
        self.assertFalse(out.get("error"), out)
        self.assertIn("%%\ngantt\n", out["reply"])
        self.assertNotIn("| 알림(Alert) |", out["reply"])
        self.assertNotIn("the table under them included", out["note"])   # note 는 함께 가는 reply 를 설명한다 (#271)
        # 바닥: 1,720 에서 그려지고(표 없이), 1,600 이하는 전처럼 거절된다. (구역 이름을 띠의 왼쪽 위로 올리는 CSS 가 지시문에
        # 35자를 더해 바닥이 1,685 -> 1,720 으로 옮겼다 -- dev-A 11-18. 상한이 모자라면 줄 수 사다리가 먼저 줄인다.)
        charts.forget()
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1720"}):
            self.assertFalse(TI.Lab().ask("ops_query", "진행 중 알림 간트 차트로 그려줘").get("error"))
        charts.forget()
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1600"}):
            self.assertEqual(TI.Lab().ask("ops_query", "진행 중 알림 간트 차트로 그려줘").get("error"), "no_chart")

    def test_the_pie_answer_gets_no_table(self):
        # dev-A 는 간트만 말했다. 원형의 범례는 이미 글로 읽힌다.
        out = TI.Lab().ask("ops_query", "알림 심각도 원형 그래프로 그려줘")
        self.assertIn("pie showData", out["reply"])
        self.assertNotIn("| 알림(Alert) |", out["reply"])
        self.assertNotIn("the table under them included", out["note"])

    @pinned
    def test_a_chart_that_fits_no_size_is_refused_not_sent(self):
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "400"}):             # QA F9
            out = TI.Lab().ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
        self.assertEqual(out["error"], "no_chart")
        self.assertIn("응답 상한(400자)을 넘어", out["suggested_reply"])

    def test_one_hosts_log_answer_sections_its_gantt_by_that_host(self):
        # 159 10-29: "어제 esx11 로그" has no hosts column, and the gantt said "section -".
        pats = [{"pattern": "호스트-매니저 제어 채널 끊김", "severity": "ERROR", "count": "2", "span": "10-28 00:00 ~ 00:00", "hosts": ""}]
        code = charts.logs_pattern_charts("어제", pats, host="esx11")[0].render()
        self.assertIn("  section esx11\n", code)
        self.assertNotIn("  section -\n", code)

    @pinned
    def test_a_shrunk_gantt_says_how_many_rows_it_shows_and_keeps_no_empty_section(self):
        # Refactor review (b): cut as text, the title still said 6/6 and the empty sections stayed.
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1500"}):
            out = TI.Lab().ask("ops_query", "지난 7일 로그 패턴 간트 차트로 그려줘")
        reply = out["reply"]
        self.assertIn("title 『 지난 7일 로그 패턴 3/6종", reply)
        self.assertEqual(reply.count(" :"), 3)
        self.assertEqual(reply.count("  section "), len({ln for ln in reply.split("\n") if ln.startswith("  section ")}))
        for ln in reply.split("\n"):
            if ln.startswith("  section "):
                self.assertIn(" :", reply.split(ln, 1)[1].split("  section ", 1)[0])   # every section has a bar
        self.assertLessEqual(charts.wire_len(out), 1500)

    def test_the_cap_reads_the_gateways_ops_spelling_first(self):
        with mock.patch.dict(os.environ, {"OPS_MAX_RESPONSE_CHARS": "1500", "BRCM_CHART_CHARS": ""}):
            self.assertEqual(charts.cap("ops_query"), 1500)                 # 159's env file spells it OPS_
        with mock.patch.dict(os.environ, {"OPS_MAX_RESPONSE_CHARS": "", "API_MAX_RESPONSE_CHARS": "1700", "BRCM_CHART_CHARS": ""}):
            self.assertEqual(charts.cap("ops_top_n"), 1700)
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "2000", "OPS_MAX_RESPONSE_CHARS": "1500"}):
            self.assertEqual(charts.cap("ops_query"), 2000)

    def test_the_summarys_own_words_reach_the_chart_route(self):
        """"주요 이슈 원형 그래프로 그려줘" 는 칩 문장이 아니지만 차트여야 한다.

        세 제품 요약의 머리줄이 "VCF 인프라 주요 이슈 -- …" 이므로 화면을 보고 이어 묻는 사람은
        칩("알림 심각도 원형 그래프로 그려줘")이 아니라 답의 제목을 친다. 그 문장이 base_question 에서
        None 이 되어 원래 문장이 ops_query 로 가 같은 요약표가 다시 나왔고, 159 에서 모델이 그 표의
        숫자로 파이를 제 손으로 그렸다 -- 제목도 범례도 크기도 게이트웨이가 낸 것과 달랐다(2026-11-04).
        The summary's own first line is what people type back; it has to reach the chart route.
        """
        from brcm_mcp import issues
        for q in ("주요 이슈 원형 그래프로 그려줘", "주요 이슈 간트 차트로 그려줘",
                  "이슈 원형 그래프로 그려줘", "현재 인프라 주요 이슈 간트 차트로 그려줘",
                  "오늘 주요 이슈 원형 그래프로 그려줘"):
            with self.subTest(q=q):
                self.assertEqual(charts.base_question(q, THREE), ("ops_query", issues.OPS_LIST_REQUEST))
        # 앞선 가지들이 이긴다: 로그·패턴은 Logs 가, 이름이 붙은 문장은 그 대상의 질문이라 차트가 아니다.
        self.assertEqual(charts.base_question("주요 이슈 로그 패턴 간트 차트로 그려줘", THREE),
                         ("logs_query", issues.logs_request("지난 7일")))
        self.assertIsNone(charts.base_question("esx11 주요 이슈 간트 차트로 그려줘", THREE))
        self.assertIsNone(charts.base_question("NSX 주요 이슈 원형 그래프로 그려줘", THREE))
        self.assertIsNone(charts.base_question("주요 이슈 원형 그래프로 그려줘", {"vcenter_query"}))   # Operations not mounted
        # 그리기 낱말이 없으면 차트가 아니다 -- 요약 질문 자체는 그대로 issues 로 간다.
        self.assertEqual(charts.kind_of("주요 이슈 정리해줘"), "")

    def test_a_note_never_names_a_line_its_reply_does_not_carry(self):
        """note 가 답에 없는 줄을 출력하라고 말하면 안 된다.

        #255 가 원형에서 읽는 법 줄을 뺐는데(범례의 [16]과 조각의 62%가 이미 말한다) 두 note 는
        "the `※ 읽는 법` line under each" 를 계속 요구했다. 원형 단독 답에는 그 줄이 하나도 없으니
        모델은 `reply` 에 없는 것을 찾게 된다 -- 그리고 159 에서 터진 것이 바로 그 답이다(6회 중 3회,
        머리줄 한 문장을 587회 반복, 78초 뒤 연결 끊김, #271). READING 이 어느 그림이 그 줄을 다는지에
        대한 유일한 사실이므로, note 는 그것과 어긋나면 안 된다.
        A note must not name a line its own reply has no copy of; READING is the one truth about which charts carry it.
        """
        # 단독 차트 답(chart_only)은 `reply` 를 통째로 옮기라고만 한다 -- 없는 줄을 집어 말하지 않는다.
        self.assertNotIn("읽는 법", charts.ALONE_NOTE)
        # 표와 함께 나가는 답에는 읽는 법이 있는 그림과 없는 그림이 섞이므로 조건부로만 말한다.
        self.assertIn("where the block has one", charts.NOTE)
        # READING 이 말하는 것과 그림이 실제로 다는 것이 BRCM_PIE_READING 어느 쪽에서도 같아야 한다.
        import datetime as dt
        now = dt.datetime.now(charts.KST)
        drawn = {"pie": charts.fence(charts.pie("t", [("A", 2), ("B", 1)])),
                 "gantt": charts.fence(charts.gantt("t", [("S", "a", now - dt.timedelta(hours=2), now, "crit")]))}
        for kind, body in drawn.items():
            with self.subTest(kind=kind):
                self.assertEqual(kind in charts.READING, "읽는 법" in body)
        for kind in charts.READING:
            self.assertIn("읽는 법", charts.READING[kind])

    def test_the_pies_reading_line_comes_back_with_the_switch(self):
        """BRCM_PIE_READING=on 이면 #255 이전 모양으로 돌아간다 -- 루프(#271)가 데모 전까지 안 가려질 때의 보험.

        그 상태가 159 에서 루프 0/4 로 측정된 유일한 구성이다(11-04 17:48). 코드를 다시 고치지 않고
        159 에서 켜고 끄며 재는 것이 목적이므로, 켠 쪽도 note 와 어긋나지 않아야 한다.
        """
        import importlib
        for value, want in (("", False), ("on", True), ("1", True), ("off", False)):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"BRCM_PIE_READING": value}):
                mod = importlib.reload(charts)
                try:
                    self.assertEqual(("pie" in mod.READING), want)
                    self.assertEqual(("읽는 법" in mod.fence(mod.pie("t", [("A", 2)]))), want)
                    self.assertNotIn("읽는 법", mod.ALONE_NOTE)      # 어느 쪽이든 note 는 집어 말하지 않는다
                finally:
                    pass
        importlib.reload(charts)

    def test_days_with_their_hours_are_handed_over_whole(self):
        """The default week was drawn for "월요일 9시부터 수요일 18시까지", and the hour around 22시 for "어제 22시부터 오늘 6시까지" (2026-12-24)."""
        from brcm_mcp import issues
        for said in ("월요일 9시부터 수요일 18시까지", "이번 주 월요일 9시부터 금요일 18시까지", "지난주 금요일 18시부터 월요일 9시까지", "어제 22시부터 오늘 6시까지",
                     "12/20 9시~12/22 18시", "월요일부터 수요일까지", "금요일 저녁부터 월요일 아침까지", "월요일부터 수요일까지 매일 9시~18시",
                     "월요일 9시부터 18시까지", "12월 21일 9시부터 18시까지", "월 9시부터 수 18시까지", "지난주 금요일 18시부터", "어제 저녁 7시부터 10시까지", "어제 9시부터 18시까지",
                     "어제 9시부터 지금까지", "어제 9시부터 오늘까지", "그제 9시부터 어제까지", "오늘 9시부터 지금까지", "어제 9시부터", "작년 12월 20일 9시부터 18시까지", "Monday 9am to Wednesday 6pm", "12월 20일부터 22일까지", "3일 전부터 어제까지"):
            for asked in ("로그 패턴 차트 그려줘", "주요 이슈 정리해줘"):
                with self.subTest(said, asked=asked):
                    self.assertEqual(issues.period_of(f"{said} {asked}"), said)
        # Sunday: a day of this week that is over is no due date (weekuntil), so "금요일까지" failed on every Saturday.
        for asked, period in (("어제 로그 차트", "어제"), ("지난 7일 로그 차트", "지난 7일"), ("지난 3일 로그 차트", "지난 3일"), ("VLAN 10-20 ~ 10-22 로그 차트", issues.DEFAULT_PERIOD), ("이번 주 일요일까지 보고할 어제 로그 차트", "어제"), ("어젯밤 2시~3시 사이 이슈", "어젯밤 2시~3시 사이"), ("esx01에서 esx02로 로그 차트", issues.DEFAULT_PERIOD)):
            self.assertEqual(issues.period_of(asked), period)

    def test_hours_with_no_day_are_handed_over_too(self):
        """"9시부터 18시까지 주요 이슈" was the default week with no word of the hours (2026-12-25). Which day's they were is on the first line."""
        from brcm_mcp import issues
        for said in ("9시부터 18시까지", "22시부터 6시까지", "9~18시", "오전 9시부터 오후 6시까지", "매일 9시부터 18시까지", "11월 9시부터 18시까지", "평일 9시~18시", "지난 분기 9시부터 18시까지", "내일 9시부터 18시까지",
                     "9시부터 18시까지 빼고", "9시부터 12시까지와 14시부터 18시까지", "지난달 9시부터 18시까지", "지난주 9시부터 18시까지"):
            for asked in ("로그 패턴 차트 그려줘", "주요 이슈 정리해줘"):
                with self.subTest(said, asked=asked):
                    self.assertEqual(issues.period_of(f"{said} {asked}"), said)
        self.assertEqual(issues.period_of("어제 주요 이슈 9시부터 18시까지"), "어제 9시부터 18시까지")
        for asked in ("주요 이슈 정리해줘", "포트 9-18 주요 이슈", "esx08-10 주요 이슈", "10.0.0.1:22 주요 이슈"):
            self.assertEqual(issues.period_of(asked), issues.DEFAULT_PERIOD, asked)
        logs = {"window": "12-23 09:00 ~ 12-23 18:00", "how": "그 시간대"}
        self.assertEqual(issues.period_read("9시부터 18시까지", logs), "12-23 09:00 ~ 12-23 18:00")
        self.assertEqual(issues.period_read("어제 9시부터 18시까지", logs), "어제 9시부터 18시까지")

    def test_a_night_that_began_this_evening_points_to_the_one_before(self):
        """At 18:17 "18시부터 9시까지 주요 이슈" was of seventeen minutes (159, 2026-12-25)."""
        from brcm_mcp import issues
        cut = "그 시간대; 끝은 아직 오지 않아 지금까지만 읽음"
        logs = {"window": "12-25 18:00 ~ 12-25 18:17", "how": cut}
        line = issues.night_begun("18시부터 9시까지", logs)
        self.assertIn("'어제 18시부터 9시까지 주요 이슈 정리해줘'", line)
        self.assertIn(line, issues.compose("18시부터 9시까지 주요 이슈", "12-25 18:00 ~ 12-25 18:17", {}, {}, {}, dict(logs, night_begun=line), {}, {}, []))
        for said, window, how in (("18시부터 9시까지", "12-24 18:00 ~ 12-25 00:15", cut), ("18시부터 9시까지", "12-24 18:00 ~ 12-25 09:00", "그 시간대"),
                                  ("오늘 18시부터 9시까지", "12-25 18:00 ~ 12-25 18:17", cut), ("9시부터 18시까지", "12-25 09:00 ~ 12-25 14:20", cut), ("어제", "12-24 00:00 ~ 12-25 00:00", "어제 하루")):
            self.assertEqual(issues.night_begun(said, {"window": window, "how": how}), "", (said, window))

    def test_the_window_read_is_the_one_shown(self):
        """The last 24 hours of logs were headed "12/20~12/22" (QA of 1224b, P2-3)."""
        from brcm_mcp import issues
        for how, shown in (("기본 24시간(default)", "12-23 13:00 ~ 12-24 13:00"), ("지난 7일; '12/20~12/22' 의 끝은 읽지 못함", "12-23 13:00 ~ 12-24 13:00"), ("그 기간", "12/20~12/22")):
            logs = issues.read_logs_fleet({"ok": True, "reply": f"로그(Logs) 전체 호스트(all hosts) 12-23 13:00 ~ 12-24 13:00 KST ({how}): 전체 7줄 중 오류 후보 6줄, 알려진 패턴 4종."})
            with self.subTest(how):
                self.assertEqual(issues.period_read("12/20~12/22", logs), shown)

    def test_the_ask_back_of_logs_is_no_finding_of_a_cause(self):
        """In the merged cause answer nothing searched was "로그에 알려진 오류 패턴 없음" (2026-12-25)."""
        from brcm_mcp import incident
        said = "로그(Logs) '매일 9시부터 18시까지': 날마다의 시각으로 거르는 조회는 지원하지 않음(hours of each day). 하루씩 '이번 주 월요일 9시부터 18시까지'처럼 다시 물어보세요."
        logs = incident.read_logs({"ok": True, "reply": said, "used": {"query": "period not read"}})
        self.assertEqual(list(logs), ["error"])
        self.assertTrue(logs["error"].startswith("'매일 9시부터 18시까지': 날마다의 시각으로"))
        # Nor is it set beside the alert as "오류 패턴 없음".
        _seen, cause, missing = incident.verdict("esx08", False, {}, {}, {"rows": [{"alert": "Host has lost redundant uplinks", "severity": "IMMEDIATE"}]}, logs, None)
        self.assertEqual(cause[0], "Operations 의 가장 심한 알림 'Host has lost redundant uplinks' 부터 볼 것(로그는 읽지 못함).")
        self.assertEqual(len(missing), 1)
        self.assertNotIn("오류 패턴 없음", " ".join(cause))
        # Nor are logs that never came: "받은 로그 0줄" was concluded as "로그에 알려진 오류 패턴 없음" (#1195).
        none = {"coverage": "로그(Logs) esx08 12-24 00:00 ~ 12-25 00:00 KST (어제 하루): 전체 0줄 중 오류 후보 0줄 (받은 로그 0줄 = 판단할 로그 없음, no logs received), 알려진 패턴 0종.", "patterns": []}
        alerts = {"rows": [{"alert": "Host has lost redundant uplinks", "severity": "IMMEDIATE"}]}
        seen, cause, missing = incident.verdict("esx08", False, {}, {}, alerts, none, None)
        self.assertNotIn("오류 패턴 없음", " ".join(seen + cause))
        self.assertIn("받은 로그 0줄", missing[0])
        self.assertEqual(cause[0], "Operations 의 가장 심한 알림 'Host has lost redundant uplinks' 부터 볼 것(받은 로그 0줄).")
        reply = incident.compose("esx08", "esx08 장애 원인", {"logs": object()}, False, {}, {}, alerts, none, None)
        self.assertIn("받은 로그가 없어 오류 패턴을 판단하지 못함", reply)
        self.assertNotIn("오류 패턴 없음", reply)
        some = dict(none, coverage=none["coverage"].replace("전체 0줄", "전체 9줄").replace(" (받은 로그 0줄 = 판단할 로그 없음, no logs received)", ""))
        self.assertIn("로그에 알려진 오류 패턴 없음", incident.verdict("esx08", False, {}, {}, alerts, some, None)[0])
        self.assertIn("  - 알려진 오류 패턴 없음.", incident.compose("esx08", "esx08 장애 원인", {"logs": object()}, False, {}, {}, alerts, some, None))

    def test_the_ask_back_of_logs_is_no_count(self):
        """Its line is said once, and the first line does not say that the logs were read."""
        from brcm_mcp import issues
        said = "로그(Logs) '지난 7일 9시부터 18시까지': 날마다의 시각으로 거르는 조회는 지원하지 않음(hours of each day). 하루씩 '이번 주 월요일 9시부터 18시까지'처럼 다시 물어보세요."
        logs = issues.read_logs_fleet({"ok": True, "reply": said, "used": {"query": "period not read"}})
        self.assertNotIn("patterns", logs)
        mounted = {"ops": True, "logs": True, "vcenter": True}
        text = issues.compose("", "지난 7일 9시부터 18시까지", mounted, {"error": "x"}, {}, logs, {}, {"error": "x"}, [])
        first = text.split("\n")[0]
        self.assertNotIn("18시까지 로그 +", first)
        self.assertIn("로그(Logs)는 말한 기간을 읽지 못해 빠졌습니다", first)
        self.assertIn("- Logs 가 '지난 7일 9시부터 18시까지': 날마다의", text)
        self.assertNotIn("Logs 가 로그(Logs)", text)
        self.assertNotIn("물어보세요..", text)

    def test_the_chart_answers_tell_the_model_to_call_again_for_the_next_chart(self):
        self.assertIn("NEW tool call", charts.NOTE)
        self.assertIn("never draw it yourself", charts.ALONE_NOTE)
        from brcm_mcp import issues
        self.assertEqual(issues.period_of("최근 일주일 에러 로그 패턴을 간트로 그려줘"), "최근 일주일")   # not a bare 일주일

    @pinned
    def test_an_issue_sentence_naming_vcenter_vsan_or_a_vm_is_not_the_operations_pie(self):
        """PR #257 리뷰(2026-11-04): "이슈" 를 Ops 가지에 넣은 뒤 "vCenter 이슈 원형 그래프로 그려줘" 가 Operations 알림 파이로 갔다 --
        vCenter 를 물은 사람이 제목을 읽지 않으면 모르는 다른 그림. "이슈" 하나로만 걸리고 vCenter·vSAN·VM 낱말이 있으면 차트 경로가 아니다.
        알림·알람·심각도가 함께 있으면 전과 같고, 요약 제목 문장도 그대로다. An issue-only sentence naming a product is no Operations chart."""
        from brcm_mcp import issues
        for q in ("vCenter 이슈 원형 그래프로 그려줘", "vCenter 주요 이슈 원형 그래프로 그려줘", "VM 이슈 원형 그래프로 그려줘",
                  "vSAN 이슈 원형 그래프로 그려줘", "지난 7일 vsan issue 간트 차트로 그려줘", "가상머신 이슈 원형 그래프로 그려줘"):
            with self.subTest(q=q):
                self.assertIsNone(charts.base_question(q, THREE))
        for q in ("주요 이슈 원형 그래프로 그려줘", "지난 7일 이슈 간트 차트로 그려줘", "현재 인프라 주요 이슈 간트 차트로 그려줘",
                  "vCenter 이슈 알림 원형 그래프로 그려줘", "VM 알림 심각도 원형 그래프로 그려줘"):
            with self.subTest(q=q):
                self.assertEqual(charts.base_question(q, THREE), ("ops_query", issues.OPS_LIST_REQUEST), q)
        # vCenter 알람은 앞선 가지가 그대로 보낸다.
        self.assertEqual(charts.base_question("vCenter 알람 원형 그래프로 그려줘", THREE), ("vcenter_query", issues.VC_ALARM_REQUEST))

    def test_an_answer_of_another_shape_is_left_alone(self):
        out = TI.Lab().ask("ops_query", "진행 중 알림 대상별로 보여줘")
        self.assertNotIn("mermaid", out["reply"])
        self.assertNotIn("charts", out)


class TestTheGanttNamesSitAtTheTopLeftOfTheirBands(unittest.TestCase):
    """dev-A, 159 11-18: the band's name ("CRITICAL 4건") is at the top left of its band, level with its first bar -- mermaid
    centres it, so on a tall band it floated in the middle. The name is moved up by half of what the band is taller than one row."""

    PITCH = charts.GANTT_BAR + charts.GANTT_GAP

    def rows(self, *sizes):
        names = ("CRITICAL", "IMMEDIATE", "WARNING", "INFORMATION", "INFO")
        return [(names[i], f"a{i}{j}", NOW, NOW + dt.timedelta(hours=2), "")
                for i, n in enumerate(sizes) for j in range(n)]

    def theme(self, rows, **kw):
        return json.loads(re.search(r"%%\{init: (.*)\}%%", charts.gantt("t", rows, **kw)).group(1))["themeCSS"]

    def test_each_name_is_moved_up_by_half_of_the_rest_of_its_band(self):
        css = self.theme(self.rows(4, 2, 3, 1), colors=charts.SEVERITY_COLORS)
        half = self.PITCH / 2
        for i, n in enumerate((4, 2, 3)):
            self.assertIn(f".sectionTitle{i}{{translate:0 {-(n - 1) * half:g}px}}", css)
        self.assertNotIn(".sectionTitle3", css)                       # one row: the name is already level with its bar

    def test_the_colours_stay_and_a_plain_gantt_gets_it_too(self):
        css = self.theme(self.rows(4, 2), colors=charts.SEVERITY_COLORS)
        self.assertIn(".task0{fill:#e53935", css)
        self.assertIn(".sectionTitle0{", css)
        self.assertIn(".sectionTitle0{", self.theme(self.rows(3, 2)))

    def test_one_row_per_band_adds_nothing(self):
        self.assertNotIn("sectionTitle", self.theme(self.rows(1, 1, 1, 1), colors=charts.SEVERITY_COLORS))
        self.assertEqual(charts.gantt("t", self.rows(1)), charts.gantt("t", self.rows(1)))

    def test_more_than_four_sections_keep_their_names_centred(self):
        """Mermaid classes the fifth name like the first: one transform would be two bands' name."""
        self.assertNotIn("sectionTitle", self.theme(self.rows(2, 2, 2, 2, 2)))

    def test_the_directive_stays_json_without_a_quote(self):
        text = charts.gantt("t", self.rows(4, 2, 3, 1), colors=charts.SEVERITY_COLORS)
        self.assertNotIn("'", text.split("\n", 1)[0])


class TestTheGanttSaysHowManyAndGoesOn(unittest.TestCase):
    """dev-A, 159 11-05: the gantt's bands say the level and its count as the pie does ("CRITICAL 4건"), and "나머지 보여줘" after the gantt
    draws the rest of the alerts on the same kind of chart -- it answered a bare table because a continued page was never charted."""

    HEAD = "알림(Alerts) 이어서(continued): IMMEDIATE 3건 중 1 ~ 3번째(전체 10건). WARNING 4건은 '나머지 보여줘' 로."
    ROWS = [{"alert": f"a{i}", "object": f"obj{i}.lab", "severity": "IMMEDIATE", "start": f"2026-10-1{i} 09:00 KST"} for i in range(1, 4)]

    def test_the_band_carries_the_levels_whole_count_not_the_bars_shown(self):
        rows = [{"alert": "a", "object": "o", "severity": "CRITICAL", "start": "2026-10-20 09:00 KST"}]
        made = charts.ops_alert_charts("알림(Alerts) 진행 중(ACTIVE) 28건 -- CRITICAL 4, IMMEDIATE 2, WARNING 18, INFORMATION 4.", rows, 28)
        code = next(c for c in made if c.kind == "gantt").render()
        self.assertIn("  section CRITICAL 4건\n", code)

    def test_a_level_the_head_does_not_count_keeps_its_plain_name(self):
        rows = [{"alert": "a", "object": "o", "severity": "WARNING", "start": "2026-10-20 09:00 KST"}]
        code = next(c for c in charts.ops_alert_charts("CRITICAL 1", rows) if c.kind == "gantt").render()
        self.assertIn("  section WARNING\n", code)

    def test_other_gantts_keep_their_section_names(self):
        self.assertIn("  section esx11\n", charts.gantt("t", [("esx11", "x", NOW, NOW, "crit")]))

    @pinned
    def test_a_continued_page_is_one_gantt_with_its_level_and_range(self):
        made = charts.ops_page_charts(self.HEAD, self.ROWS)
        self.assertEqual([c.kind for c in made], ["gantt"])                 # no pie: the head counts the page, not the list
        code = made[0].render()
        self.assertIn("  title 『 IMMEDIATE 알림 1~3번째 (전체 10건) -- 10-11 09:00 ~ 10-29 21:00 』", code)
        self.assertIn("  section IMMEDIATE 3건\n", code)
        self.assertEqual(code.count(" :2026-10-1"), 3)
        self.assertIn(".task0{fill:#fb8c00!important", code)                # IMMEDIATE's orange, as the pie's
        self.assertEqual(made[0].followup, "IMMEDIATE 알림 간트 차트로 그려줘")

    def test_the_title_says_the_time_range_of_the_bars_drawn(self):
        # "시작부터 지금까지" said nothing a reader could use (dev-A, 159 11-06): the first start to the last end, to the minute, in KST.
        bars = [("A", "x", dt.datetime(2026, 10, 26, 14, 20, tzinfo=KST), NOW, ""), ("A", "y", dt.datetime(2026, 10, 28, 9, 5, tzinfo=KST), NOW, "")]
        self.assertEqual(charts.span_text(bars), "10-26 14:20 ~ 10-29 21:00")
        self.assertEqual(charts.span_text(bars[1:]), "10-28 09:05 ~ 10-29 21:00")
        self.assertEqual(charts.span_text([]), "")
        chart = charts.Chart("gantt", "t", "f", bars=bars, title_fn=lambda n, m: f"t {n}/{m}건 -- {charts.SPAN}")
        self.assertIn("  title 『 t 2/2건 -- 10-26 14:20 ~ 10-29 21:00 』", chart.render())
        self.assertIn("  title 『 t 1/2건 -- 10-26 14:20 ~ 10-29 21:00 』", chart.render(1))      # a cut gantt: the range of the rows it draws
        self.assertNotIn(charts.SPAN, chart.render())
        self.assertNotIn("부터", chart.render())

    @pinned
    def test_the_longest_title_still_fits_the_cap(self):
        rows = [{"alert": f"a{i}", "object": f"o{i}", "severity": "INFORMATION", "start": "2026-10-01 09:00 KST"} for i in range(3)]
        head = "알림(Alerts) 이어서(continued): INFORMATION 14건 중 11 ~ 13번째(전체 26건)."
        code = charts.ops_page_charts(head, rows)[0].render()
        title = re.search(r"^  title (.+)$", code, re.M).group(1)
        self.assertEqual(title, "『 INFORMATION 알림 11~13번째 (전체 26건) -- 10-01 09:00 ~ 10-29 21:00 』")
        self.assertNotIn("…", title)                                      # not cut by safe()

    @pinned
    def test_the_vcenter_alarm_gantt_says_its_range_too(self):
        rows = [{"status": "red", "entity": "esx11.lab", "alarm": "Host connection and power state", "time": "2026-10-27 10:12 KST"},
                {"status": "yellow", "entity": "vm1", "alarm": "Consolidation Needed", "time": "2026-10-28 08:00 KST"}]
        code = next(c for c in charts.vc_alarm_charts(rows) if c.kind == "gantt").render()
        self.assertIn("  title 『 vCenter 트리거된 알람 -- 10-27 10:12 ~ 10-29 21:00 』", code)

    @pinned
    def test_a_range_across_a_year_says_both_years(self):
        # #355 QA P3-2: an alert open since 2025-10-01 read "10-01 09:00 ~ 10-29 21:00" -- 13 months looked like four weeks.
        old = dt.datetime(2025, 10, 1, 9, 0, tzinfo=KST)
        bars = [("A", "x", old, NOW, "")]
        self.assertEqual(charts.span_text(bars), "2025-10-01 09:00 ~ 2026-10-29 21:00")
        # the usual range keeps its short form, and so does one inside the year the clock now says
        self.assertEqual(charts.span_text([("A", "x", dt.datetime(2026, 1, 2, 3, 4, tzinfo=KST), NOW, "")]), "01-02 03:04 ~ 10-29 21:00")
        # the longest title with both years is 81 chars and the cap (84) does not cut it
        chart = charts.Chart("gantt", "t", "f", bars=[("INFORMATION", "x", old, NOW, "")],
                             title_fn=lambda n, m: f"INFORMATION 알림 11~13번째 (전체 26건) -- {charts.SPAN}")
        title = re.search(r"^  title (.+)$", chart.render(), re.M).group(1)
        self.assertEqual(title, "『 INFORMATION 알림 11~13번째 (전체 26건) -- 2025-10-01 09:00 ~ 2026-10-29 21:00 』")
        self.assertNotIn("…", title)
        self.assertLessEqual(len(title) - len(charts.TITLE_OPEN) - len(charts.TITLE_CLOSE), charts.TITLE_MAX)

    @pinned
    def test_the_logs_gantt_title_is_pinned_to_the_first_and_last_time_of_the_patterns(self):
        # #355 QA P3-3: the merged-answer test matches the digits with a regex (the lab's logs follow the real clock), so the exact
        # title is asserted here, on rows with fixed times.
        patterns = [{"pattern": "NFS write failed", "hosts": "esx09", "span": "10-27 17:03 ~ 17:08", "severity": "ERROR", "count": "12"},
                    {"pattern": "heartbeat lost", "hosts": "esx11", "span": "10-25 14:40 ~ 10-26 09:00", "severity": "WARNING", "count": "3"}]
        code = next(c for c in charts.logs_pattern_charts("지난 7일", patterns) if c.kind == "gantt").render()
        self.assertIn("  title 『 지난 7일 로그 패턴 2/2종 -- 10-25 14:40 ~ 10-27 17:08 』", code)

    @pinned
    def test_the_vcenter_gantt_has_no_open_ended_words_left_in_its_own_title(self):
        # #355 QA P3-1: the static title ("발생부터 지금까지") showed in the remembered answer's head next to a title that names the range.
        rows = [{"status": "red", "entity": "esx11.lab", "alarm": "Host connection and power state", "time": "2026-10-27 10:12 KST"}]
        chart = next(c for c in charts.vc_alarm_charts(rows) if c.kind == "gantt")
        self.assertNotIn("부터", chart.title)
        self.assertNotIn("지금까지", chart.title)

    def test_a_remembered_chart_names_the_time_it_was_made_not_the_time_it_was_asked_again(self):
        # #355 QA P3-1: an alert list at 16:20, "해당 알람 간트 차트로" at 16:27 -- the title ended at 16:20, the 읽는 법 said 16:27.
        made = dt.datetime(2026, 11, 6, 16, 20, tzinfo=KST)
        asked = dt.datetime(2026, 11, 6, 16, 27, tzinfo=KST)
        with mock.patch.object(charts, "now", return_value=made):
            TI.Lab().ask("ops_query", "WARNING 알림 보여줘")
        with mock.patch.object(charts, "now", return_value=asked):
            out = TI.Lab().ask("ops_query", "해당 알람 간트 차트로 나타내줘")
        self.assertEqual(out["used"]["source"], "gateway-chart-memory")
        self.assertIn("붉은 선은 지금(11-06 16:20 KST 기준)입니다.", out["reply"])
        self.assertNotIn("16:27", out["reply"])

    def test_a_fresh_chart_still_names_the_time_of_the_answer(self):
        at = dt.datetime(2026, 11, 6, 16, 27, tzinfo=KST)
        with mock.patch.object(charts, "now", return_value=at):
            out = TI.Lab().ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
        self.assertIn("붉은 선은 지금(11-06 16:27 KST 기준)입니다.", out["reply"])

    def test_a_cut_page_names_the_bars_it_shows(self):
        made = charts.ops_page_charts(self.HEAD, self.ROWS)
        self.assertIn("IMMEDIATE 알림 1~2번째 (전체 10건)", made[0].render(2))

    @pinned
    def test_an_untiered_continued_page(self):
        head = "알림(Alerts) 이어서(continued): 전체 10건 중 4 ~ 6번째."
        made = charts.ops_page_charts(head, self.ROWS)
        code = made[0].render()
        self.assertIn("  title 『 진행 중 알림 4~6번째 (전체 10건) -- 10-11 09:00 ~ 10-29 21:00 』", code)
        self.assertEqual(re.findall(r"^  section (.+)$", code, re.M), ["IMMEDIATE"])      # no level count in the head: none invented

    def test_a_head_this_does_not_read_draws_nothing(self):
        self.assertEqual(charts.ops_page_charts("알림(Alerts) 이어서(continued)", self.ROWS), [])
        self.assertEqual(charts.ops_page_charts(self.HEAD, []), [])

    @pinned
    def test_the_rest_after_the_gantt_carries_the_rest_as_a_gantt(self):
        lab = TI.Lab()
        first = lab.ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
        self.assertIn("  section CRITICAL 3건\n", first["reply"])
        rest = lab.ask("ops_query", "나머지 보여줘")
        reply = rest["reply"]
        self.assertTrue(reply.startswith("알림(Alerts) 이어서(continued): IMMEDIATE 3건 중"), reply)
        self.assertIn("| 알림(Alert) |", reply)                                               # the table stays
        self.assertIn("  title 『 IMMEDIATE 알림 1~3번째 (전체 10건) -- 10-15 09:00 ~ 10-29 21:00 』", reply)
        self.assertIn("  section IMMEDIATE 3건\n", reply)
        self.assertNotIn("pie showData", reply)
        self.assertLessEqual(charts.wire_len(rest), charts.cap("ops_query"))

    @pinned
    def test_the_table_sits_under_the_gantt_like_under_the_pie(self):
        """dev-A 11-05: 이어서 페이지에서 표가 그래프 위에 있었다. 머리줄 -> 간트 -> 읽는 법 -> 표 (원형과 같은 모양)."""
        lab = TI.Lab()
        lab.ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
        for _ in range(2):                                           # IMMEDIATE page, then WARNING page
            reply = lab.ask("ops_query", "나머지 보여줘")["reply"]
            at = {k: reply.find(k) for k in ("이어서(continued)", "```mermaid", "※ 읽는 법", "| 알림(Alert) |")}
            self.assertTrue(all(v >= 0 for v in at.values()), reply)
            self.assertEqual(sorted(at, key=at.get), ["이어서(continued)", "```mermaid", "※ 읽는 법", "| 알림(Alert) |"], reply)
            self.assertEqual(reply.count("```mermaid"), 1)
            self.assertEqual(reply.count("| 알림(Alert) |"), 1)
            self.assertIn("붉은 선은 지금(10-29 21:00 KST 기준)입니다.", reply)
            self.assertEqual(reply.split("\n")[0].count("이어서(continued)"), 1)   # the head line stays one line, as it was

    @pinned
    def test_the_first_gantt_answer_keeps_its_layout(self):
        reply = TI.Lab().ask("ops_query", "진행 중 알림 간트 차트로 그려줘")["reply"]
        self.assertLess(reply.find("```mermaid"), reply.find("| 알림(Alert) |"))
        self.assertLess(reply.find("※ 읽는 법"), reply.find("| 알림(Alert) |"))


class TestACutLevelIsNotLost(unittest.TestCase):
    """dev-A, 159 11-18: "진행 중 Information 알림 간트 차트로 그려줘" drew five of INFORMATION's six (the shrink ladder, the cap), and "나머지 보여줘"
    answered "모두 표시되었습니다": Operations had shown the whole level and dropped its paging, so the sixth was in nobody's memory. Now the answer says
    how many were left out, and "나머지 보여줘" asks that level by name."""

    ASK = "진행 중 Information 알림 간트 차트로 그려줘"

    def lab(self, cap):
        import test_incident as TINC
        extra = [("Component configuration has failed to apply.", "INFORMATION", "h11", "ACTIVE", TINC.OPS_T._ms(15 - i, 9)) for i in range(6)]
        stack = unittest.mock.patch.object(TINC, "OPS_ALERTS", list(TINC.OPS_ALERTS) + extra)
        stack.start()
        self.addCleanup(stack.stop)
        env = mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": str(cap)})
        env.start()
        self.addCleanup(env.stop)
        return TI.Lab()

    def bars(self, reply):
        return len([ln for ln in reply.splitlines() if ln.startswith("  ") and " :" in ln and "section" not in ln])

    def test_a_cut_level_says_what_was_left_out_and_the_rest_asks_that_level_by_name(self):
        lab = self.lab(1850)
        first = lab.ask("ops_query", self.ASK)
        drawn = self.bars(first["reply"])
        self.assertLess(drawn, 6)
        self.assertIn(f"INFORMATION 6건 중 {drawn}건을 그렸습니다. 나머지 {6 - drawn}건은 '나머지 보여줘' 로", first["reply"])
        self.assertEqual(first["used"]["gantt_cut"], "INFORMATION")
        rest = lab.ask("ops_query", "나머지 보여줘")
        self.assertNotIn("목록이 없습니다", rest["reply"])
        self.assertIn("INFORMATION 6건 중 6건 표시", rest["reply"])
        self.assertEqual([c[1] for c in lab.calls if c[1] == "INFORMATION 알림 보여줘"], ["INFORMATION 알림 보여줘"] * 2)

    def test_a_level_longer_than_the_page_operations_showed_is_counted_whole_and_its_rest_is_not_skipped(self):
        """159 11-18 (screenshot): "진행 중 알림 간트" drew CRITICAL 5 of 7 and "나머지 보여줘" went on to IMMEDIATE -- Operations had shown all seven and
        moved on, so the two the ladder cut were skipped. A level longer than Operations' page (15) is worse: its next page starts after the
        fifteen it showed, so the rows between what was drawn and the fifteenth were never shown."""
        import test_incident as TINC
        extra = [("Warn %d" % i, "WARNING", "w%d" % i, "ACTIVE", TINC.OPS_T._ms(1 + i, 9)) for i in range(16)]
        stack = unittest.mock.patch.object(TINC, "OPS_ALERTS", list(TINC.OPS_ALERTS) + extra)
        stack.start()
        self.addCleanup(stack.stop)
        env = mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1850"})
        env.start()
        self.addCleanup(env.stop)
        lab = TI.Lab()
        first = lab.ask("ops_query", "진행 중 Warning 알림 간트 차트로 그려줘")
        said = re.search(r"WARNING (\d+)건 중 (\d+)건을 그렸습니다\. 나머지 (\d+)건은", first["reply"])
        self.assertTrue(said, first["reply"][-300:])
        whole, drawn, left = (int(x) for x in said.groups())
        self.assertGreater(whole, 15)                                # the level's own count, not the page Operations showed
        self.assertEqual(whole - drawn, left)
        rest = lab.ask("ops_query", "나머지 보여줘")
        self.assertNotIn("이어서(continued)", rest["reply"])         # not Operations' next page, which skips the rows in between
        self.assertIn(f"WARNING {whole}건 중 15건 표시", rest["reply"])

    def test_the_rest_of_a_gantt_is_a_gantt_of_the_rows_left_out_and_the_levels_below_follow(self):
        """dev-A, 159 11-18 (screenshot): "나머지 보여줘" under a gantt came back as a one-slice pie ("진행 중 알림 7건 심각도"), and a second one found
        nothing -- the levels Operations had promised below were forgotten. Now: the level's table, a gantt of the rows not yet drawn (no pie),
        and the next "나머지 보여줘" goes on to the next level, also as a gantt."""
        import test_incident as TINC
        extra = [("Crit %d" % i, "CRITICAL", "c%d" % i, "ACTIVE", TINC.OPS_T._ms(1 + i, 9)) for i in range(6)]
        with mock.patch.object(TINC, "OPS_ALERTS", list(TINC.OPS_ALERTS) + extra):
            lab = TI.Lab()
            with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1850"}):
                first = lab.ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
            drawn = self.bars(first["reply"])
            self.assertLess(drawn, 9)
            rest = lab.ask("ops_query", "나머지 보여줘")
            self.assertRegex(rest["reply"], rf"title 『 CRITICAL 알림 {drawn + 1}~9번째 \(전체 9건\) ")
            self.assertEqual(self.bars(rest["reply"]), 9 - drawn)
            self.assertNotIn("pie", rest["reply"])
            self.assertNotIn("_rest_gantt", str(rest))
            more = lab.ask("ops_query", "나머지 보여줘")
            self.assertRegex(more["reply"], r"title 『 IMMEDIATE 알림 1~3번째 \(전체 3건\) ")
            self.assertNotIn("pie", more["reply"])

    def crit(self, n=6):
        import test_incident as TINC
        extra = [("Crit %d" % i, "CRITICAL", "c%d" % i, "ACTIVE", TINC.OPS_T._ms(1 + i, 9)) for i in range(n)]
        alerts = list(TINC.OPS_ALERTS) + extra
        stack = mock.patch.object(TINC, "OPS_ALERTS", alerts)
        stack.start()
        self.addCleanup(stack.stop)
        return TI.Lab(), alerts

    def test_another_alert_question_in_between_is_what_the_rest_continues(self):
        """Independent review (#728, mutation): forgetting the cut on another Operations alert answer was untested -- without it "나머지 보여줘"
        after "esx11 알림 보여줘" asked CRITICAL by name instead of going on with esx11's alerts."""
        lab, _ = self.crit()
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1850"}):
            self.assertIn("gantt_cut", lab.ask("ops_query", "진행 중 알림 간트 차트로 그려줘")["used"])
        lab.ask("ops_query", "h11 알림 보여줘")
        lab.calls.clear()
        lab.ask("ops_query", "나머지 보여줘")
        self.assertNotIn("CRITICAL 알림 보여줘", [c[1] for c in lab.calls])

    def test_a_remembered_later_page_is_not_a_cut_level(self):
        """Independent review R728b-1: "나머지 보여줘" then "해당 알림 간트" draws the remembered page (rows 16~), and its rows left out are not the
        level's first ones -- the count was wrong and the next "나머지" went back to page one."""
        import test_incident as TINC
        extra = [("Warn %d" % i, "WARNING", "w%d" % i, "ACTIVE", TINC.OPS_T._ms(1 + i, 9)) for i in range(30)]
        with mock.patch.object(TINC, "OPS_ALERTS", list(TINC.OPS_ALERTS) + extra):
            lab = TI.Lab()
            lab.ask("ops_query", "진행 중 Warning 알림 보여줘")
            lab.ask("ops_query", "나머지 보여줘")
            with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1850"}):
                drawn = lab.ask("ops_query", "해당 알림 간트 차트로 그려줘")
        self.assertNotIn("gantt_cut", drawn.get("used") or {})
        self.assertNotIn("건을 그렸습니다", drawn.get("reply") or "")

    def test_a_rest_with_nothing_left_to_draw_sends_no_internal_key(self):
        """Independent review R728b-2: the cut level's alerts cleared before "나머지 보여줘" -- the answer carried "_rest_gantt"."""
        lab, alerts = self.crit()
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1850"}):
            lab.ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
        alerts[:] = [a for a in alerts if not str(a[0]).startswith("Crit ")]
        for tool in ("ops_query", "vcenter_query"):
            self.assertNotIn("_rest_gantt", lab.text(tool, "나머지 보여줘"), tool)

    def test_a_rest_gantt_that_does_not_fit_leaves_no_chip_that_redraws_page_one(self):
        """Independent review R728b-3: the chip under a rest that did not fit drew the level's first rows again and cut it again."""
        lab, _ = self.crit()
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1850"}):
            lab.ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1500"}):
            rest = lab.ask("ops_query", "나머지 보여줘")
        self.assertNotIn("mermaid", rest.get("reply") or "")         # the rest gantt did not fit at this cap (round-2 review: at 600 no chip ever came)
        self.assertFalse([c for c in rest.get("next") or [] if "간트" in c or not str(c).strip()], rest.get("next"))   # nor an empty chip (round 3)

    def test_the_agents_second_rest_right_after_the_first_gets_the_same_answer(self):
        """159 #728, 11-18 (run 44266347199): the agent sent the second "나머지 보여줘" the moment the first came back (0.4 s apart, the first
        already done), so the in-flight guard missed it and the model showed rows 16~17 instead of the rest of the gantt. From the agent, a
        second one within BRCM_REST_AGAIN_SECONDS of the last answer, with nothing asked between, gets that answer again."""
        import types
        import brcm_mcp.handover as H
        clock = [1000.0]
        fake = types.SimpleNamespace(**{k: getattr(H.time, k) for k in dir(H.time) if not k.startswith("_")})
        fake.monotonic = lambda: clock[0]
        lab, _ = self.crit()
        with mock.patch.object(H, "time", fake), mock.patch.object(H, "from_agent", lambda: True):
            with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1850"}):
                lab.ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
            first = lab.text("vcenter_query", "나머지 보여줘")
            clock[0] += 0.4
            self.assertEqual(lab.text("vcenter_query", "Q7 나머지 보여줘"), first)
            clock[0] += 5                                  # a person's next "나머지" goes on
            self.assertIn("IMMEDIATE", lab.ask("ops_query", "나머지 보여줘")["reply"])
            lab.ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
            held = lab.text("ops_query", "나머지 보여줘")
            lab.ask("vcenter_query", "VM 목록 보여줘")       # something asked between: the next one is a new question
            clock[0] += 0.4
            self.assertNotEqual(lab.text("vcenter_query", "나머지 보여줘"), held)
        with mock.patch.dict(os.environ, {"BRCM_REST_AGAIN_SECONDS": "0"}), mock.patch.object(H, "from_agent", lambda: True):
            lab.ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
            a = lab.text("ops_query", "나머지 보여줘")
            self.assertNotEqual(lab.text("ops_query", "나머지 보여줘"), a)   # off: as before

    def test_only_the_agents_calls_are_held(self):
        # An in-memory call (these tests, stdio) has no HTTP headers, and the raw scripted client (brcm-setup ask's tool mode) says so:
        # both ask in a row on purpose.
        import brcm_mcp.handover as H
        self.assertFalse(H.from_agent())
        with mock.patch("fastmcp.server.dependencies.get_http_headers", lambda include_all=False: {"mcp-session-id": "a"}):
            self.assertTrue(H.from_agent())
        with mock.patch("fastmcp.server.dependencies.get_http_headers",
                        lambda include_all=False: {"mcp-session-id": "a", "X-BRCM-Raw": "1"}):
            self.assertFalse(H.from_agent())

    def test_the_levels_below_last_from_the_rest_of_the_cut_level(self):
        """Independent review R728b-4: after the cut level's rest, the levels promised below ran out fifteen minutes after the GANTT, not after
        the last answer. A clock that moves: the gantt at 0, its rest at 14 min, the next "나머지" at 20 min still goes on to IMMEDIATE."""
        import types
        import brcm_mcp.handover as H
        clock = [1000.0]
        fake = types.SimpleNamespace(**{k: getattr(H.time, k) for k in dir(H.time) if not k.startswith("_")})
        fake.monotonic = lambda: clock[0]
        lab, _ = self.crit()
        with mock.patch.object(H, "time", fake):
            with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1850"}):
                lab.ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
            clock[0] += 14 * 60
            self.assertIn("CRITICAL", lab.ask("ops_query", "나머지 보여줘")["reply"])
            clock[0] += 6 * 60
            self.assertIn("IMMEDIATE", lab.ask("ops_query", "나머지 보여줘")["reply"])

    def test_two_rest_calls_at_once_get_one_answer(self):
        """159 #728, 11-18: the agent called "나머지 보여줘" twice in one turn, 0.4 s apart. The first answered the gantt's rows left out, the
        second moved the list on, and the model showed the second -- the rows in between were never shown. The second now waits for the first."""
        import asyncio
        from fastmcp import Client
        lab, _ = self.crit()
        with mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "1850"}):
            drawn = self.bars(lab.ask("ops_query", "진행 중 알림 간트 차트로 그려줘")["reply"])
        lab.calls.clear()

        async def one(tool, said="나머지 보여줘"):
            async with Client(lab.parent) as client:
                got = await client.call_tool(tool, {"request": said}, raise_on_error=False)
                return "".join(getattr(c, "text", "") for c in got.content)

        async def both():
            # The second with the sheet's question number, as 159 asks (round-2 review: the guard read the sentence unlabelled).
            return await asyncio.gather(one("vcenter_query"), one("vcenter_query", "Q4 나머지 보여줘"))
        import test_incident as TINC
        real = TINC.OpsFake.send

        async def slow(fake, prepared):             # Operations answers over a network: the first call is still running
            await asyncio.sleep(0.05)
            return await real(fake, prepared)
        with mock.patch.object(TINC.OpsFake, "send", slow):
            first, second = asyncio.run(both())
        self.assertEqual(first, second)
        self.assertIn(f"CRITICAL 알림 {drawn + 1}~", first)
        self.assertEqual([c[1] for c in lab.calls].count("CRITICAL 알림 보여줘"), 1)
        # Asked again after the answer came back, it goes on as before.
        self.assertIn("IMMEDIATE", lab.ask("ops_query", "나머지 보여줘")["reply"])

    def test_a_whole_level_says_nothing_and_the_product_answers_for_itself(self):
        lab = self.lab(2800)
        first = lab.ask("ops_query", self.ASK)
        self.assertEqual(self.bars(first["reply"]), 6)
        self.assertNotIn("그렸습니다", first["reply"])
        self.assertNotIn("gantt_cut", first["used"])
        self.assertIn("목록이 없습니다", lab.ask("ops_query", "나머지 보여줘")["reply"])

    def test_a_gantt_of_several_levels_promises_nothing_it_says_n_of_m_in_its_title(self):
        lab = self.lab(1850)
        out = lab.ask("ops_query", "진행 중 알림 간트 차트로 그려줘")
        self.assertNotIn("그렸습니다", out["reply"])
        self.assertNotIn("gantt_cut", out["used"])


class TestTheGanttAxisAndTitle(unittest.TestCase):
    """dev-A, 159 11-18 (two screenshots): the day ticks of a 19-day span ran into each other ("10-3111-0111-02") and the title of the INFORMATION
    gantt said 5/36건 (36 is every level)."""

    def tick(self, days):
        t0 = NOW
        text = charts.gantt("t", [("s", "a", t0, t0 + dt.timedelta(days=days), "")])
        return re.search(r"tickInterval (\S+)", text).group(1)

    def test_the_ticks_are_few_enough_for_their_labels(self):
        """Fourteen ticks at most at any length (R729b-2): the plot is ~540px and a "11-18" label ~40px, so past a year the
        month ticks go to every second, third ... month. Never "2day": it counts from the first of each month, so "10-31" and
        "11-01" would stand side by side."""
        for days, want in ((2, "12hour"), (5, "1day"), (10, "1day"), (11, "1week"), (19, "1week"), (26, "1week"), (40, "1week"),
                           (84, "1week"), (85, "1month"), (395, "1month"), (396, "2month"), (800, "3month"), (1185, "3month"),
                           (1186, "4month"), (1580, "4month"), (1581, "6month"), (2370, "6month"), (2371, "12month"), (3199, "12month")):
            self.assertEqual(self.tick(days), want, days)
        for days in range(4, 3200):
            got = self.tick(days)
            n = int(re.match(r"\d+", got).group(0))
            per = {"day": 1, "week": 7, "month": 30.4}.get(re.sub(r"^\d+", "", got))
            if per:
                self.assertLessEqual(days / (per * n), 14, (days, got))

    def test_a_month_interval_is_a_divisor_of_twelve(self):
        """#729 review (low): d3 puts "Nmonth" ticks on the months whose number is a multiple of N -- 5 gave January, June, November, January
        (gaps of 5, 5 and 2 months) and 7 gave January, August, January. A divisor of 12 puts every gap the same, the year's first month
        among the ticks."""
        seen = set()
        for days in range(85, 4700):
            got = self.tick(days)
            self.assertRegex(got, r"^\d+month$", days)
            seen.add(int(got[:-5]))
        self.assertEqual(seen, {1, 2, 3, 4, 6, 12})

    def test_a_gantt_of_several_levels_counts_all_of_them(self):
        """R729b-1 (independent review): "WARNING 알림 12/9건" -- the page had WARNING and INFORMATION rows, the denominator only the
        first level's count. The denominator is the sum of the levels the page shows, and the title names them all (#729 review, low)."""
        rows = [{"alert": f"a{i}", "object": "o", "severity": sev, "status": "ACTIVE", "start": "2026-11-10 09:00 KST"}
                for i, sev in enumerate(["IMMEDIATE"] + ["WARNING"] * 4)]
        head = ("알림(Alerts) 진행 중(ACTIVE) 10건 -- IMMEDIATE 1, WARNING 4. IMMEDIATE/WARNING 5건 중 5건 표시(showing 5 of 5). "
                "심각도 IMMEDIATE/WARNING 만(severity filter).")
        gantt = next(c for c in charts.ops_alert_charts(head, rows) if c.kind == "gantt")
        self.assertRegex(gantt.render(12), r"title 『 IMMEDIATE/WARNING 알림 5/5건 ")
        one = ("알림(Alerts) 진행 중(ACTIVE) 5건 -- WARNING 4, INFORMATION 1. WARNING 4건 중 4건 표시(showing 4 of 4).")
        gantt = next(c for c in charts.ops_alert_charts(one, rows[1:]) if c.kind == "gantt")
        self.assertRegex(gantt.render(12), r"title 『 WARNING 알림 4/4건 ")

    def test_the_lab_answer_for_two_levels_says_n_of_all_of_them(self):
        import test_incident as TINC
        extra = [("Info %d" % i, "INFORMATION", "i%d" % i, "ACTIVE", TINC.OPS_T._ms(1 + i, 9)) for i in range(4)]
        with mock.patch.object(TINC, "OPS_ALERTS", list(TINC.OPS_ALERTS) + extra), mock.patch.dict(os.environ, {"BRCM_CHART_CHARS": "9000"}):
            out = TI.Lab().ask("ops_query", "진행 중 알림 중 warning 이랑 information 보여줘")
        self.assertRegex(out["reply"], r"title 『 WARNING/INFORMATION 알림 (\d+)/\1건 ")        # every bar drawn: n/n, never 8/4, both levels named

    def test_a_level_gantt_counts_its_own_level_not_every_alert(self):
        import test_incident as TINC
        extra = [("Component configuration has failed to apply.", "INFORMATION", "h11", "ACTIVE", TINC.OPS_T._ms(15 - i, 9)) for i in range(6)]
        with mock.patch.object(TINC, "OPS_ALERTS", list(TINC.OPS_ALERTS) + extra):
            out = TI.Lab().ask("ops_query", "진행 중 Information 알림 간트 차트로 그려줘")
        self.assertRegex(out["reply"], r"title 『 INFORMATION 알림 6/6건 ")
        self.assertNotRegex(out["reply"], r"INFORMATION 알림 \d+/16건")


class TestTheRestSurvivesAnotherQuestion(unittest.TestCase):
    """dev-A, 159 11-05: after the CRITICAL page and the IMMEDIATE page, "나머지 보여줘" said "이어서 보여줄 Operations 목록이 없습니다" with WARNING 18건 and
    INFORMATION 4건 unseen. Operations keeps one list for every chat and drops it at the next question it gets (paging.clear()), so another chat's
    alert question in between is enough. The gateway keeps what the last answer promised and asks for the next level by name."""

    def setUp(self):
        from product_mcp import paging
        self.paging = paging
        paging.clear()

    def tearDown(self):
        self.paging.clear()

    def test_what_an_alert_answer_promises_next(self):
        from brcm_mcp.handover import ops_promised_levels as promised
        first = {"reply": "알림(Alerts) 진행 중(ACTIVE) 10건 -- CRITICAL 3, IMMEDIATE 3, WARNING 4. CRITICAL 3건 중 3건 표시(showing 3 of 3). "
                          "IMMEDIATE 3건, WARNING 4건은 '나머지 보여줘' 로.\n\n| a |"}
        self.assertEqual(promised(first), ["IMMEDIATE", "WARNING"])
        page = {"reply": "알림(Alerts) 이어서(continued): IMMEDIATE 2건 중 1 ~ 2번째(전체 28건). WARNING 18건, INFORMATION 4건은 '나머지 보여줘' 로."}
        self.assertEqual(promised(page), ["WARNING", "INFORMATION"])
        cut = {"reply": "알림(Alerts) 진행 중(ACTIVE) 28건 -- CRITICAL 4. CRITICAL 4건 중 3건 표시(showing 3 of 4). 나머지 1건은 '나머지 보여줘' 로."}
        self.assertEqual(promised(cut), [])                          # the rest of a cut level has no name to ask by
        self.assertEqual(promised({"reply": "VCF 인프라 주요 이슈 -- IMMEDIATE 3건은 '나머지 보여줘' 로."}), [])
        self.assertEqual(promised(None), [])

    def test_the_rest_after_the_list_was_dropped_asks_the_next_level_by_name(self):
        lab = TI.Lab()
        lab.ask("ops_query", "진행 중 알림 보여줘")
        self.paging.clear()                                          # another chat's question to Operations
        second = lab.ask("ops_query", "나머지 보여줘")
        self.assertNotIn("목록이 없습니다", second["reply"])
        self.assertIn("IMMEDIATE 3건 중 3건 표시", second["reply"])
        self.assertIn(("ops_query", "IMMEDIATE 알림 보여줘", ""), lab.calls)
        third = lab.ask("ops_query", "나머지 보여줘")                 # the level below the one just asked: still promised
        self.assertIn("WARNING 4건 중 4건 표시", third["reply"])
        self.assertIn(("ops_query", "WARNING 알림 보여줘", ""), lab.calls)
        last = lab.ask("ops_query", "나머지 보여줘")                  # nothing left: the product's own sentence is true
        self.assertIn("목록이 없습니다", last["reply"])

    def test_the_rest_with_the_list_alive_is_not_asked_again(self):
        lab = TI.Lab()
        lab.ask("ops_query", "진행 중 알림 보여줘")
        lab.ask("ops_query", "나머지 보여줘")
        self.assertEqual([c for c in lab.calls if c[1].endswith("알림 보여줘") and not c[1].startswith("진행")], [])

    def test_nothing_promised_nothing_resumed(self):
        lab = TI.Lab()
        out = lab.ask("ops_query", "나머지 보여줘")                   # no list was ever shown
        self.assertIn("목록이 없습니다", out["reply"])
        self.assertEqual(len([c for c in lab.calls if c[0] == "ops_query"]), 1)

    def test_a_promise_older_than_operations_own_memory_is_not_used(self):
        from brcm_mcp import handover
        lab = TI.Lab()
        lab.ask("ops_query", "진행 중 알림 보여줘")
        self.paging.clear()
        with mock.patch.object(handover, "OPS_NEXT_TTL", -1):
            out = lab.ask("ops_query", "나머지 보여줘")
        self.assertIn("목록이 없습니다", out["reply"])


class TestDrawnAlone(unittest.TestCase):
    def setUp(self):
        charts.forget()          # a chart another test drew must not answer this one's chip

    def test_the_logs_gantt_chip_remembers_the_summarys_chart_when_the_re_ask_has_no_rows(self):
        # 159 11-02 02:13: the summary left the gantt as a chip; the chip re-asked Logs the same 7-day
        # question and the second sample had no pattern rows -- "그릴 데이터가 없음" for a chart just drawn.
        TI.Lab().ask("ops_query", TI.THE_SENTENCE)
        out = TI.Lab(logs="down").ask("ops_query", "지난 7일 로그 패턴 간트 차트로 그려줘")
        self.assertEqual(out["used"]["source"], "gateway-chart-memory")
        self.assertIn("%%\ngantt\n", out["reply"])
        self.assertIn("직전 답에서 그린 것", out["reply"])
        # Memory off (or expired): the honest "nothing to draw" as before.
        with mock.patch.object(charts, "MEMORY_SECS", 0):
            self.assertEqual(TI.Lab(logs="down").ask("ops_query", "지난 7일 로그 패턴 간트 차트로 그려줘")["error"], "no_chart")

    def test_a_severity_page_names_its_level_in_the_gantt_chip_and_the_chip_re_asks_that_level(self):
        # 159 11-02 13:05: after "warning 알림 이슈 정리" the gantt chip re-asked the tiered list and drew
        # the CRITICAL page; the WARNING page's chip now names its level and re-asks "WARNING 알림 보여줘".
        out = TI.Lab().ask("ops_query", "WARNING 알림 보여줘")
        chips = charts.charts_of(out, "ops_query")
        self.assertIn("WARNING 알림 간트 차트로 그려줘", [c.followup for c in chips])
        self.assertEqual(charts.base_question("WARNING 알림 간트 차트로 그려줘", {"ops_query"}), ("ops_query", "WARNING 알림 보여줘"))
        self.assertEqual(charts.base_question("알림 심각도 원형 그래프로 그려줘", {"ops_query"}), ("ops_query", "현재 인프라 주요 이슈"))

    def test_the_chart_of_what_was_just_shown_comes_from_memory_without_a_re_ask(self):
        TI.Lab().ask("ops_query", "WARNING 알림 보여줘")
        lab = TI.Lab()
        out = lab.ask("ops_query", "해당 알람 간트 차트로 나타내줘")
        self.assertEqual(out["used"]["source"], "gateway-chart-memory")
        self.assertIn("WARNING 알림 시작 시각 -- 방금 본 답의 차트", out["reply"])
        self.assertEqual([c for c in lab.calls if c[0] == "ops_query"], [])        # nothing re-asked
        # Without a remembered chart the sentence is answered by re-asking as before.
        charts.forget()
        lab = TI.Lab()
        out = lab.ask("ops_query", "해당 알람 간트 차트로 나타내줘")
        self.assertEqual(out["used"]["source"], "gateway-chart")
        self.assertTrue(any(c[0] == "ops_query" for c in lab.calls))

    def test_a_referring_ask_after_the_issues_summary_draws_the_alert_gantt(self):
        # A 리뷰(#366): 주요 이슈 답은 간트를 둘 남긴다(알림 시작 시각, 로그 패턴). "해당/이 알림 간트" 는 알림이다.
        charts.forget()
        TI.Lab().ask("ops_query", "현재 인프라 주요 이슈")
        for q in ("해당 알람 간트 차트로 그려줘", "이 알림 간트 차트로 그려줘"):
            with self.subTest(q=q):
                out = TI.Lab().ask("ops_query", q)
                self.assertEqual(out["used"]["source"], "gateway-chart-memory", out["used"])
                self.assertEqual(out["used"]["from"], "ops_query")
                self.assertIn("진행 중 알림", out["reply"].splitlines()[0])
        charts.forget()

    def test_a_log_pattern_chip_drawn_after_the_issues_summary_does_not_become_the_alert_gantt(self):
        # Review R750-2: chart_only now remembers what it draws, so the log-pattern gantt chip made the patterns the newest
        # gantt and "해당 알람 간트" drew them -- #366 by another road. The subject the sentence names picks the chart; a
        # sentence that names none ("방금 그 간트 차트 다시") is the newest one, the patterns just drawn.
        for chip_tool in ("ops_query", "logs_query"):
            for q, tool in (("해당 알람 간트 차트로 나타내줘", "ops_query"), ("위 알림 간트 차트로 그려줘", "vcenter_query"),
                            ("해당 알림들 간트 차트로 보여줘", "logs_query")):
                with self.subTest(chip_tool=chip_tool, q=q, tool=tool):
                    charts.forget()
                    lab = TI.Lab()
                    lab.ask("ops_query", TI.THE_SENTENCE)
                    lab.ask(chip_tool, "지난 7일 로그 패턴 간트 차트로 그려줘")
                    out = lab.ask(tool, q)
                    self.assertNotEqual((out.get("used") or {}).get("from"), "logs_query", out.get("used"))
                    self.assertIn("알림", out["reply"].splitlines()[0])
                    self.assertNotIn("로그 패턴", out["reply"].splitlines()[0])
        charts.forget()
        lab = TI.Lab()
        lab.ask("ops_query", TI.THE_SENTENCE)
        lab.ask("ops_query", "지난 7일 로그 패턴 간트 차트로 그려줘")
        out = lab.ask("ops_query", "방금 그 간트 차트 다시 보여줘")
        self.assertEqual(out["used"]["from"], "logs_query", out["used"])
        charts.forget()

    def test_the_rest_after_a_remembered_chart_continues_the_product_that_drew_it(self):
        # #659 G-13, review R750-3 (no test held it): a chart from memory names its product as the last answer, so "나머지"
        # continues Operations' alert list the chart was drawn from, not the vCenter host list asked between.
        charts.forget()
        lab = TI.Lab()
        lab.ask("ops_query", "진행 중 알림 보여줘")
        lab.ask("vcenter_query", "호스트 목록 보여줘")
        drawn = lab.ask("vcenter_query", "해당 알람 간트 차트로 보여줘")
        self.assertEqual(drawn["used"]["source"], "gateway-chart-memory")
        self.assertEqual(drawn["used"]["from"], "ops_query")
        out = lab.ask("vcenter_query", "나머지 보여줘")
        self.assertEqual(lab.calls[-1][0], "ops_query", lab.calls[-3:])
        self.assertIn("이어서", out["reply"].splitlines()[0])
        charts.forget()

    def test_a_referring_sentence_names_its_subject(self):
        self.assertEqual(charts.subject_tools("해당 알람 간트"), charts.ALERT_TOOLS)
        self.assertEqual(charts.subject_tools("위 로그 패턴 간트"), ("logs_query",))
        # Review R750r2-1: inside a word is no log subject -- "로그인", "syslog", "login".
        for q in ("해당 로그인 실패 알림 간트", "해당 syslog 알람 간트", "해당 login 실패 alert 간트"):
            with self.subTest(q=q):
                self.assertEqual(charts.subject_tools(q), charts.ALERT_TOOLS)
        for q in ("방금 그 간트 차트 다시 보여줘", "해당 알람 로그 간트"):
            with self.subTest(q=q):
                self.assertIsNone(charts.subject_tools(q))

    def test_a_logs_gantt_remembered_earlier_does_not_outrank_the_issues_alert_gantt(self):
        # 리팩토링 분석(11-07 B-1): 같은 키가 이미 있으면 덮어써도 dict 자리가 그대로라 동률에서 옛 키가 이겼다.
        charts.forget()
        TI.Lab().ask("logs_query", "지난 7일 로그 패턴 보여줘")
        TI.Lab().ask("ops_query", "현재 인프라 주요 이슈")
        out = TI.Lab().ask("ops_query", "해당 알람 간트 차트로 그려줘")
        self.assertEqual(out["used"]["from"], "ops_query", out["used"])
        self.assertIn("진행 중 알림", out["reply"].splitlines()[0])
        charts.forget()

    def test_the_chart_just_shown_may_be_another_products(self):
        # #360: after "vCenter 트리거된 알람 보여줘", "해당 알람 간트 차트로 그려줘" re-asked Operations' default base and drew
        # its ACTIVE list -- the vCenter alarms just seen were the chart meant. The newest chart of that kind, from any product.
        charts.forget()
        TI.Lab().ask("vcenter_query", "vCenter 트리거된 알람 보여줘")
        for tool in ("vcenter_query", "ops_query"):
            with self.subTest(tool=tool):
                lab = TI.Lab()
                out = lab.ask(tool, "해당 알람 간트 차트로 그려줘")
                self.assertEqual(out["used"]["source"], "gateway-chart-memory", out["used"])
                self.assertEqual(out["used"]["from"], "vcenter_query")
                self.assertIn("vCenter 트리거된 알람", out["reply"])
                self.assertNotIn("진행 중 알림", out["reply"].splitlines()[0])
                self.assertEqual([c for c in lab.calls if c[0] in ("ops_query", "vcenter_query")], [])
        # P3: "방금 그 간트 차트 다시 보여줘" is a bare chart ask too.
        self.assertTrue(charts.bare_chart_ask("방금 그 간트 차트 다시 보여줘"))
        out = TI.Lab().ask("vcenter_query", "방금 그 간트 차트 다시 보여줘")
        self.assertEqual(out["used"]["source"], "gateway-chart-memory")
        charts.forget()

    @pinned
    def test_the_gantt_chip_answers_with_the_head_line_the_gantt_and_its_table(self):
        # 11-04 에는 표를 일부러 뺐다(요약 + 상세 질문 칩으로 대신). 11-05 에 dev-A 가 되돌렸다:
        # 막대 이름이 48자에서 "…" 로 잘리므로, 그려진 알림 그대로를 표로 밑에 붙여 전체 이름을 읽게
        # 한다 -- 순서는 요약, 간트, 읽는 법, 표. 간트만이고 원형은 그대로다(범례가 이미 글로 읽힌다).
        lab = TI.Lab()
        out = lab.ask("vcenter_query", "진행 중 알림 간트 차트로 그려줘")
        self.assertEqual(out["used"], {"source": "gateway-chart", "from": "ops_query", "base": "현재 인프라 주요 이슈"})
        self.assertIn(("ops_query", "현재 인프라 주요 이슈", ""), lab.calls)
        self.assertTrue(out["reply"].startswith("진행 중 알림 10건: CRITICAL 3건, IMMEDIATE 3건, WARNING 4건.\n"))       # one line, no glosses (dev-A 11-04)
        self.assertIn("%%\ngantt\n", out["reply"])
        self.assertNotIn("pie showData", out["reply"])
        # 표는 읽는 법 줄 **뒤**에 온다. 그려진 막대와 같은 알림이 같은 순서로, 잘리지 않은 이름으로.
        reading_at = out["reply"].index("※ 읽는 법")
        table_at = out["reply"].index("| 알림(Alert) | 대상(Object) | 심각도(Criticality) | 상태(Status) | 시작(Start) |")
        self.assertGreater(table_at, reading_at)
        self.assertIn("Ser…", out["reply"])                                        # 막대 이름은 잘렸지만
        self.assertIn("| Host has lost connection to vCenter Server | esx11.rainbow.lab |", out["reply"])     # 표는 전체 이름
        # 행 수는 아래에서 고정하고, 막대 수와의 일치는 test_the_table_has_exactly_as_many_rows
        # _as_the_gantt_has_bars 가 잰다 (A 리뷰: 여기 있던 drawn 집계는 읽히지 않았다 -- ruff F841).
        body_rows = [ln for ln in out["reply"].splitlines() if ln.startswith("| ") and "알림(Alert)" not in ln]
        self.assertEqual(len(body_rows), 3)
        # note 가 표를 설명한다 -- #271: note 는 함께 가는 reply 를 설명해야 한다.
        self.assertIn("the table under them included", out["note"])
        # "나머지 보여줘" after the re-asked list starts from its page one again: said with the chip (QA F7).
        # The base question as a chip would be the three-product summary when typed (QA round 2 F6): Operations' own list instead.
        # The three oldest alerts first, as Operations' alert-detail questions (admin, 11-02 13:33).
        self.assertEqual(out["next"][3:], ["알림 심각도 원형 그래프로 그려줘", "진행 중 알림 보여줘", "나머지 보여줘"])
        self.assertEqual(len(out["next"][:3]), 3)
        self.assertTrue(all(c.endswith(" 알림 상세 보여줘") for c in out["next"][:3]), out["next"])
        self.assertIn("as is", out["note"])

    @pinned
    def test_a_chart_answers_head_line_has_no_english_gloss_parentheses(self):
        """#271 (159 11-04 21시): after #260 the pie answer looped on "(showing 4 of 4)." (587 times, 78s, no mermaid block) 3 times in 6. The model
        copies the chart answer's head line, so that line loses its English parentheses -- "(showing …)", "(Alerts)", "(ACTIVE)", "(severity filter)".
        The table answer (진행 중 알림 보여줘) keeps them, and so do parentheses with Korean or only digits."""
        lab = TI.Lab()
        for q in ("알림 심각도 원형 그래프로 그려줘", "진행 중 알림 간트 차트로 그려줘"):
            with self.subTest(q=q):
                first = lab.ask("vcenter_query", q)["reply"].split("\n", 1)[0]
                # #278 replaced Operations' head with one summary line; it must stay free of English parentheses too.
                self.assertEqual(first, "진행 중 알림 10건: CRITICAL 3건, IMMEDIATE 3건, WARNING 4건.")
                self.assertNotRegex(first, r"\([A-Za-z]")
        table = TI.Lab().ask("ops_query", "진행 중 알림 보여줘")["reply"].split("\n", 1)[0]
        self.assertIn("표시(showing 3 of 3)", table)                                  # the table answer is as it was
        self.assertTrue(table.startswith("알림(Alerts) 진행 중(ACTIVE) 10건"))
        self.assertEqual(charts.plain_head("알림(Alerts) 진행 중(ACTIVE) 4건 -- CRITICAL 4. 심각도 CRITICAL 만(severity filter). 4건 중 4건 표시(showing 4 of 4)."),
                         "알림 진행 중 4건 -- CRITICAL 4. 심각도 CRITICAL 만. 4건 중 4건 표시.")
        self.assertEqual(charts.plain_head("알림 2건(마지막 23:38) 중 (12) 표시"), "알림 2건(마지막 23:38) 중 (12) 표시")   # Korean / digits only: kept

    def test_an_alert_answer_is_one_summary_line_and_each_alert_is_a_detail_question(self):
        """dev-A, 159 11-04: the pie answer opened with Operations' whole first line and the model then explained the slices at length. The answer is
        now one line of counts in the fixed severity order, the chart, and under it the alerts as detail questions -- the most severe five for
        the pie, the oldest three for the gantt (a gantt cannot carry a tooltip; the whole "object - alert" is what the chip says)."""
        rows = [
            {"alert": "Disk space low", "severity": "WARNING", "start": "2026-11-01 08:00", "object": "esx01.rainbow.lab"},
            {"alert": "Host NTP out of sync", "severity": "WARNING", "start": "2026-11-01 09:00", "object": "esx02.rainbow.lab"},
            {"alert": "Memory pressure", "severity": "IMMEDIATE", "start": "2026-11-02 10:00", "object": "esx03.rainbow.lab"},
            {"alert": "vSAN cluster health is red", "severity": "CRITICAL", "start": "2026-11-03 11:00", "object": "vSAN Cluster(ks-mgmt-cl01)"},
            {"alert": "Host has lost connection", "severity": "CRITICAL", "start": "2026-11-03 12:00", "object": "esx11.rainbow.lab"},
            {"alert": "Service degraded", "severity": "IMMEDIATE", "start": "2026-11-04 07:00", "object": "ks-vcs9-mgmt"},
            {"alert": "Certificate expires", "severity": "INFORMATION", "start": "2026-10-30 07:00", "object": "esx04.rainbow.lab"},
        ]
        with mock.patch.object(charts, "now", return_value=NOW):
            made = charts.ops_alert_charts("알림(Alerts) 진행 중(ACTIVE) 12건 -- WARNING 5, CRITICAL 2, INFORMATION 3, IMMEDIATE 2.", rows)
        pie = next(c for c in made if c.kind == "pie")
        gantt = next(c for c in made if c.kind == "gantt")
        # counts in the colours' order whatever the head's order; the total is the list's, not the page's
        self.assertEqual(charts.alert_summary(pie), "진행 중 알림 12건: CRITICAL 2건, IMMEDIATE 2건, WARNING 5건, INFORMATION 3건.")
        self.assertEqual(charts.alert_summary(None), "")
        self.assertEqual(charts.alert_summary(gantt), "")
        by_severity = charts.detail_chips(gantt, charts.PIE_DETAILS, by_severity=True)
        self.assertEqual(by_severity, [
            "ks-mgmt-cl01 - vSAN cluster health is red" + charts.DETAIL_ASK,
            "esx11 - Host has lost connection" + charts.DETAIL_ASK,
            "esx03 - Memory pressure" + charts.DETAIL_ASK,
            "ks-vcs9-mgmt - Service degraded" + charts.DETAIL_ASK,
            "esx01 - Disk space low" + charts.DETAIL_ASK])                          # CRITICAL, IMMEDIATE, then the oldest WARNING
        oldest = charts.detail_chips(gantt, charts.GANTT_DETAILS, by_severity=False)
        self.assertEqual([c.split(" - ")[0] for c in oldest], ["esx04", "esx01", "esx02"])
        self.assertEqual(charts.detail_chips(None, 3, True), [])


    def test_the_summary_line_keeps_the_names_not_read_sentence_the_head_carried(self):
        """Repo rule 1: when Operations could not read the object names its head says so, and that sentence is the only thing telling a bare "-" on
        a bar from "no object". The one-line summary replaces the whole head, so it must carry the sentence over -- and only when the head had it."""
        from product_mcp.tools import ToolService as OpsService

        async def unread(self, rows):
            return None
        q = "알림 심각도 원형 그래프로 그려줘"
        ok = TI.Lab().ask("ops_query", q)["reply"].split("\n", 1)[0]
        self.assertNotIn("대상 이름 조회 실패", ok)                                   # names read: the summary alone
        with mock.patch.object(OpsService, "_alert_object_names", unread):
            first = TI.Lab().ask("ops_query", q)["reply"].split("\n", 1)[0]
        self.assertEqual(first, ok + " " + charts.NAMES_UNREAD)
        self.assertEqual(charts.keep_names_unread("요약.", "머리 대상 이름 조회 실패(x)."), "요약. " + charts.NAMES_UNREAD)
        self.assertEqual(charts.keep_names_unread("요약.", "머리"), "요약.")
        self.assertEqual(charts.keep_names_unread("", "대상 이름 조회 실패"), "")

    def test_an_alert_bar_names_its_object_whole_and_the_chip_asks_about_the_whole_alert(self):
        """159 11-04 (#263): the object was cut at 15 characters ("Operations for N", "vSAN Cluster(ks-"), the alert name was cut again, and the
        first detail chip was 97 characters because it took the bar's cut label plus the whole alert. The bar keeps the object's name (clipped
        at a word, never inside a bracket); the chip is the object's whole name and the alert's whole name, one line or the next oldest."""
        self.assertEqual(charts.object_name("vSAN Cluster(ks-mgmt-cl01)"), "ks-mgmt-cl01")      # the name inside the brackets
        self.assertEqual(charts.object_name("esx11.rainbow.lab"), "esx11")
        self.assertEqual(charts.object_name("-"), "")
        self.assertEqual(charts.object_name(None), "")
        self.assertEqual(charts.clip_name("Operations for Networks Alerts"), "Operations for Networks…")   # at a word
        self.assertEqual(charts.clip_name("ks-a-very-long-cluster-name-01"), "ks-a-very-long-cluster…")    # at a hyphen
        self.assertEqual(charts.clip_name("ks-mgmt-cl01"), "ks-mgmt-cl01")
        self.assertNotRegex(charts.clip_name("Cluster(" + "x" * 30 + ")"), r"\(")                          # not inside a bracket
        base = "2026-10-31 03:40"
        rows = [
            {"alert": "Operations for Networks-NSX Logical Port Operational Status is 'Down'.", "severity": "CRITICAL", "start": base,
             "object": "Operations for Networks Alerts"},
            {"alert": "Ping test with small packet loss is high", "severity": "CRITICAL", "start": "2026-11-04 07:07",
             "object": "vSAN Cluster(ks-mgmt-cl01)"},
            {"alert": "Ping test with large packet loss is high", "severity": "CRITICAL", "start": "2026-11-04 07:08",
             "object": "vSAN Cluster(ks-mgmt-cl01)"},
            {"alert": "Host has lost connection to vCenter Server", "severity": "CRITICAL", "start": "2026-11-03 09:00",
             "object": "esx11.rainbow.lab"},
        ]
        with mock.patch.object(charts, "now", return_value=NOW):
            made = charts.ops_alert_charts("알림(Alerts) 진행 중(ACTIVE) 4건 -- CRITICAL 4.", rows)
        gantt = next(c for c in made if c.kind == "gantt")
        labels = [b[1] for b in gantt.bars]
        self.assertIn("Operations for Networks… - Operations for Networks-NSX Logical Port Operational Status is 'Down'.", labels)
        small = [lb for lb in labels if "small" in lb]
        large = [lb for lb in labels if "large" in lb]
        code = gantt.render()
        self.assertIn("ks-mgmt-cl01 - Ping test with small packet loss", code)                 # the two pings still differ in what is drawn
        self.assertIn("ks-mgmt-cl01 - Ping test with large packet loss", code)
        self.assertEqual((len(small), len(large)), (1, 1))
        self.assertNotIn("vSAN Cluster(ks-", code)
        # The chip text is the whole thing: the 97-character one is skipped for the next oldest, and every chip fits one line.
        lab = TI.Lab()
        asked = charts.DETAIL_ASK
        gantt.bars.sort(key=lambda b: b[2])
        texts = [gantt.details[(b[1], b[2])] for b in gantt.bars]
        self.assertIn("Operations for Networks Alerts - Operations for Networks-NSX Logical Port Operational Status is 'Down'.", texts)
        self.assertGreater(len(texts[0]) + len(asked), charts.DETAIL_CHIP)                        # that one is too long for a chip ...
        out = lab.ask("vcenter_query", "진행 중 알림 간트 차트로 그려줘")                           # ... and the lab's own chips all fit
        for chip in out["next"][:3]:
            self.assertLessEqual(len(chip), charts.DETAIL_CHIP, chip)

    def test_a_bare_chart_sentence_draws_the_newest_chart_of_that_kind(self):
        # 159 11-02 13:50: "원형 차트로 보여줘" after a datastore answer had no subject, matched no chart
        # route, and the model said pies are not supported -- the pie it had just drawn was the answer.
        TI.Lab().ask("ops_query", "WARNING 알림 보여줘")          # leaves a pie (severity) and a gantt
        lab = TI.Lab()
        out = lab.ask("ops_query", "원형 차트로 보여줘")
        self.assertEqual(out["used"]["source"], "gateway-chart-memory")
        self.assertIn("pie showData", out["reply"])
        self.assertEqual([c for c in lab.calls if c[0] == "ops_query"], [])
        self.assertFalse(charts.bare_chart_ask("알림 심각도 원형 그래프로 그려줘"))     # a subject: the base question
        self.assertTrue(charts.bare_chart_ask("간트로 그려줘"))
        charts.forget()
        self.assertNotIn(charts.ROUTE, [t for t, _ in pre_route("ops_query", "원형 차트로 보여줘", {}, None, TI.MOUNTED)])

    def test_chart_chips_outlive_the_products_own_chips_at_the_cap(self):
        # 159 11-02 13:31: the WARNING list kept Operations' three chips and lost the gantt chip.
        payload = {"ok": True, "reply": "x" * 2600, "next": ["a 보여줘", "b 보여줘", "나머지 보여줘"]}
        c = charts.Chart("gantt", "t", "WARNING 알림 간트 차트로 그려줘", bars=[("WARNING", "x", charts.now() - dt.timedelta(hours=1), charts.now(), "")])
        c2 = charts.Chart("pie", "t", "알림 심각도 원형 그래프로 그려줘", slices=[("WARNING", 1)])
        charts.attach(payload, [c, c2], cap=2800)
        self.assertIn("WARNING 알림 간트 차트로 그려줘", payload["next"])
        self.assertIn("나머지 보여줘", payload["next"])
        self.assertLessEqual(charts.wire_len(payload), 2800)

    def test_the_logs_gantt_groups_patterns_by_host_in_time_order(self):
        # Not pinned: the lab's log lines are minutes before the real clock, and a pin earlier than
        # them reads "10-30 21:19" as last year's (the January rule) and shuffles the sections.
        out = TI.Lab().ask("ops_query", "지난 7일 로그 패턴 간트 차트로 그려줘")
        self.assertEqual(out["used"]["from"], "logs_query")
        reply = out["reply"]
        # esx11's two patterns under one section, the earliest host first; the lab's log times follow the clock.
        self.assertRegex(reply, r"  section esx11\n  vCenter 와 연결 끊김\(Not Responding\) :crit, \d{4}-\d\d-\d\d \d\d:\d\d, \d{4}-\d\d-\d\d \d\d:\d\d\n"
                                r"  원격 syslog 전송 끊김\(Logs 로 못 보냄\) :crit, [^\n]+\n  section esx08\n")
        self.assertEqual(reply.count("section esx08"), 1)
        self.assertLess(reply.index("section esx11"), reply.index("section ks-gpu-vm01"))
        self.assertLessEqual(charts.wire_len(out), 2800)

    @pinned
    def test_the_pie_of_vcenter_alarms(self):
        out = TI.Lab().ask("ops_query", "vCenter 알람 원형 그래프로 그려줘")
        self.assertEqual(out["used"]["from"], "vcenter_query")
        self.assertIn('pie showData\n  title 『 vCenter 트리거된 알람 2건 심각도 (red=CRITICAL, yellow=WARNING) 』\n  "CRITICAL" : 1\n  "WARNING" : 1', out["reply"])
        self.assertIn('"pie1":"#e53935","pie2":"#fdd835"', out["reply"])               # red is the CRITICAL red, yellow the WARNING yellow
        # The answer's one line says the same in the severity names ("red 1, yellow 1" is the product's), the unacknowledged count kept.
        self.assertEqual(out["reply"].split("\n", 1)[0], "vCenter 트리거된 알람 2건: CRITICAL 1건, WARNING 1건. 미확인 1건.")
        for q in ("vCenter 알람 파이 차트로 보여줘", "vcenter alarm 원형 그래프로 그려줘"):      # 159 11-05: the model drew its own pie of these
            with self.subTest(q=q):
                again = TI.Lab().ask("ops_query", q)
                self.assertEqual(again["used"]["from"], "vcenter_query")
                self.assertIn('"CRITICAL" : 1', again["reply"])

    @pinned
    def test_nothing_to_draw_says_so_and_calls_nothing_else(self):
        lab = TI.Lab(logs="down")
        out = lab.ask("ops_query", "지난 7일 로그 패턴 간트 차트로 그려줘")
        self.assertEqual(out["error"], "no_chart")
        self.assertIn("간트 차트를 그리지 못했습니다", out["suggested_reply"])
        self.assertEqual([c[0] for c in lab.calls], ["logs_query"])


NSX_ALARMS = {"ok": True, "status": 200, "used": {"source": "nsx", "query": "alarms"}, "headline": "전체 90개 중 5개가 해당합니다.",
              "data": {"_format": "markdown", "columns": ["severity", "feature", "event", "node", "last_reported", "status"],
                       "table": "| severity | feature | event | node | last_reported | status |\n|---|---|---|---|---|---|\n"
                                "| CRITICAL | Manager Health | Manager CPU Usage Very High | nsx-mgr-01 | 2026-11-04 13:45 | OPEN |\n"
                                "| MEDIUM | Capacity | Minimum Capacity Threshold | nsx-mgr-01 | 2026-11-04 13:45 | OPEN |\n"
                                "| MEDIUM | IPAM | IP Pool Usage Very High | nsx-mgr-01 | 2026-11-04 13:45 | OPEN |\n"
                                "| HIGH | Licenses | License Is About To Expire | nsx-mgr-01 | 2026-11-04 13:45 | OPEN |\n"
                                "| LOW | Infrastructure | Edge Node Settings | nsx-edge-01 | 2026-11-04 15:50 | OPEN |",
                       "_note": "all 5 rows; paste `table` as-is."}}


class TestNsxAlarmPie(unittest.TestCase):
    """dev-A, 159 11-05: "NSX 알람 원형 그래프로 그려줘" answered the alarm table and drew nothing; the vCenter pie beside it was washed out and named
    its slices red/yellow. NSX's severities take Operations' colours: Critical red, High orange, Medium yellow, Low grey."""

    def test_the_alarm_table_is_a_severity_pie_in_the_operations_colours(self):
        found = charts.charts_of(NSX_ALARMS, "nsx_query", request="NSX 알람 보여줘")
        self.assertEqual([c.kind for c in found], ["pie"])
        pie = found[0]
        self.assertEqual(pie.slices, [("CRITICAL", 1), ("HIGH", 1), ("MEDIUM", 2), ("LOW", 1)])      # the severity order, not the size order
        self.assertEqual(pie.title, "NSX 알람 5건 심각도")
        code = pie.render()
        self.assertIn('"pie1":"#e53935","pie2":"#fb8c00","pie3":"#fdd835","pie4":"#9e9e9e"', code)
        self.assertIn('scale(0.7)', code)                                            # the same size as every other pie
        self.assertIn("『 NSX 알람 5건 심각도 』", code)

    def test_a_page_shorter_than_the_matching_rows_says_so(self):
        paged = dict(NSX_ALARMS, data=dict(NSX_ALARMS["data"], _note="5 of 40 rows; paste `table` as-is."))
        self.assertEqual(charts.charts_of(paged, "nsx_query")[0].title, "NSX 알람 40건 중 표시된 5건 심각도")

    def _answered(self, request="NSX 알람 보여줘"):
        from brcm_mcp.handover import make_middleware
        payload = json.loads(json.dumps(NSX_ALARMS))
        payload["note"] = "NSX alarms from the manager."
        payload["next"] = ["트랜스포트 노드 상태 보여줘"]
        mw = make_middleware({"vcenter_query", "ops_query", "logs_query", "nsx_query"})
        return payload, mw._with_charts(payload, "nsx_query", request)

    def test_the_alarm_table_and_its_pie_travel_as_one_finished_reply(self):
        # 159 11-15: in the separate `charts` field the model retyped the pie and dropped its first line (colours, 70% size, 16px title): a pale
        # full-size pie with a large title. As `reply` it is printed as is, like Operations' alert pie -- the init line is in the text it prints.
        payload, drawn = self._answered()
        self.assertTrue(drawn)
        self.assertNotIn("charts", payload)
        self.assertNotIn("data", payload)
        reply = payload["reply"]
        self.assertTrue(reply.startswith("전체 90개 중 5개가 해당합니다.\n\n| severity | feature |"), reply)
        self.assertLess(reply.index("| CRITICAL |"), reply.index("```mermaid"))                 # the table first, the pie after it
        fenced = reply.split("```mermaid\n", 1)[1].split("\n```", 1)[0]
        self.assertTrue(fenced.startswith("%%{init:"), fenced)                                      # the settings line is the block's first line
        self.assertIn('"pie1":"#e53935","pie2":"#fb8c00","pie3":"#fdd835","pie4":"#9e9e9e"', fenced)
        self.assertIn("scale(0.7)", fenced)
        self.assertIn("『 NSX 알람 5건 심각도 』", fenced)
        self.assertIn("Print `reply` as is", payload["note"])
        self.assertEqual(payload["next"], ["트랜스포트 노드 상태 보여줘"])                           # the product's own chips stay

    def test_only_a_markdown_table_is_made_a_reply(self):
        for payload in (dict(NSX_ALARMS, data={}), dict(NSX_ALARMS, data=dict(NSX_ALARMS["data"], _format="json")),
                        dict(NSX_ALARMS, reply="already")):
            before = json.dumps(payload, sort_keys=True)
            self.assertFalse(charts.table_as_reply(payload))
            self.assertEqual(json.dumps(payload, sort_keys=True), before)

    def test_the_other_products_tables_keep_their_charts_field(self):
        # Only NSX's alarm table is converted here; every other table answer is laid out as before.
        from brcm_mcp.handover import make_middleware
        mw = make_middleware({"vcenter_query", "ops_query", "logs_query", "nsx_query"})
        payload = json.loads(json.dumps(NSX_ALARMS))
        mw._with_charts(payload, "nsx_query", "NSX 알람 보여줘")
        other = dict(NSX_ALARMS, used={"source": "nsx", "query": "transport_nodes"})
        self.assertFalse(mw._with_charts(other, "nsx_query", "엣지 노드 보여줘"))
        self.assertIn("data", other)
        self.assertNotIn("reply", other)

    def test_anything_else_from_nsx_draws_nothing(self):
        other = dict(NSX_ALARMS, used={"source": "nsx", "query": "transport_nodes"})
        self.assertEqual(charts.charts_of(other, "nsx_query"), [])
        self.assertEqual(charts.charts_of(dict(NSX_ALARMS, data={}), "nsx_query"), [])
        self.assertEqual(charts.charts_of(dict(NSX_ALARMS, error="boom"), "nsx_query"), [])

    def test_the_sentences_that_reach_the_nsx_pie(self):
        mounted = ("vcenter_query", "ops_query", "logs_query", "nsx_query")
        want = ("nsx_query", "NSX 알람 보여줘")
        for q in ("NSX 알람 원형 그래프로 그려줘", "NSX 알림 파이 차트로 보여줘", "nsx alarm pie 그려줘"):
            with self.subTest(q=q):
                self.assertEqual(charts.base_question(q, mounted), want)
        # Not the NSX gantt (the table has no start time), not a named object's alarms, not without NSX mounted, not another product's alarms.
        self.assertIsNone(charts.base_question("NSX 알람 간트 차트로 그려줘", mounted))
        self.assertIsNone(charts.base_question("ks-nsx9-mgr-01 알람 원형 그래프로 그려줘", mounted))
        self.assertNotEqual(charts.base_question("NSX 알람 원형 그래프로 그려줘", ("ops_query",)), want)
        self.assertEqual(charts.base_question("알림 심각도 원형 그래프로 그려줘", mounted)[0], "ops_query")
        self.assertEqual(charts.base_question("vCenter 알람 원형 그래프로 그려줘", mounted)[0], "vcenter_query")

    def test_the_pie_sentences_take_the_chart_route_whichever_tool_the_model_asked(self):
        from brcm_mcp.handover import pre_route
        mounted = {"ops_query", "logs_query", "logs_incident", "logs_correlate", "vcenter_query", "nsx_query"}
        for source in ("nsx_query", "ops_query", "vcenter_query"):
            for q in ("NSX 알람 원형 그래프로 그려줘", "vCenter 알람 원형 그래프로 그려줘"):
                with self.subTest(source=source, q=q):
                    self.assertEqual(pre_route(source, q, {}, None, mounted), [(charts.ROUTE, "chart follow-up")])
        # The NSX gantt has nothing to draw from: it keeps going to NSX as before.
        self.assertEqual(pre_route("ops_query", "NSX 알람 간트 차트로 그려줘", {}, None, mounted), [("nsx_query", "nsx subject")])

    def test_the_chart_answer_is_the_pie_alone_under_its_own_head(self):
        out = charts.chart_only(NSX_ALARMS, "nsx_query", "NSX 알람 보여줘", "pie", 2800)
        self.assertEqual(out["used"]["from"], "nsx_query")
        self.assertTrue(out["reply"].startswith("전체 90개 중 5개가 해당합니다."))
        self.assertIn('"CRITICAL" : 1', out["reply"])
        self.assertEqual(out["next"], ["NSX 알람 보여줘"])
        gantt = charts.chart_only(NSX_ALARMS, "nsx_query", "NSX 알람 보여줘", "gantt", 2800)
        self.assertEqual(gantt["error"], "no_chart")



class TestTheMerges(unittest.TestCase):
    @pinned
    def test_the_issues_summary_draws_inline_when_the_cap_allows_and_chips_otherwise(self):
        out = TI.Lab().ask("ops_query", TI.THE_SENTENCE)
        self.assertNotIn("```mermaid", out["reply"])
        self.assertEqual(out["next"][-3:], ["알림 심각도 원형 그래프로 그려줘", "진행 중 알림 간트 차트로 그려줘",
                                             "지난 7일 로그 패턴 간트 차트로 그려줘"])
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": "6000"}):
            out = TI.Lab().ask("ops_query", TI.THE_SENTENCE)
        self.assertEqual(out["reply"].count("```mermaid"), 3)
        self.assertIn("title 『 진행 중 알림 10건 심각도 』", out["reply"])
        # the logs' own first and last times (they follow the real clock here, so the shape is asserted, not the digits)
        # The lab's log lines are hours before the real clock: on January 1st they lie in two years and the title says both.
        day = r"\d\d-\d\d \d\d:\d\d"
        self.assertRegex(out["reply"], rf"title 『 지난 7일 로그 패턴 6/6종 -- (?:{day} ~ {day}|\d{{4}}-{day} ~ \d{{4}}-{day}) 』")
        self.assertNotIn("간트 차트로 그려줘", " ".join(out["next"]))
        self.assertLessEqual(charts.wire_len(out), 6000)

    @pinned
    def test_the_incident_analysis_draws_the_hosts_patterns_when_they_fit_and_leaves_no_chip(self):
        import test_incident as TC
        out = TC.Lab().ask("vcenter_query", TC.THE_SENTENCE)
        self.assertNotIn("차트로 그려줘", " ".join(out.get("next") or []))
        with mock.patch.dict(os.environ, {"BRCM_INCIDENT_CHARS": "6000"}):
            out = TC.Lab().ask("vcenter_query", TC.THE_SENTENCE)
        # The window Logs read, not the sentence's (missing) period word (QA F8).
        self.assertIn("%%\ngantt\n  title 『 로그 패턴(알림 1시간 전부터)", out["reply"])
        self.assertIn("  section esx11\n", out["reply"])                                   # the host, not "-"
        self.assertNotIn("차트로 그려줘", " ".join(out.get("next") or []))



class VsanLabOps:
    """An Operations with compute cluster ks-mgmt-cl01 (WARNING 1 of its own, or none) and the object that stands for
    its vSAN, "vSAN Cluster(ks-mgmt-cl01)" (CRITICAL 2, WARNING 2). The body's filters and the substring name query
    work as Operations' do."""

    RESOURCES = [{"identifier": i, "resourceKey": {"name": n, "resourceKindKey": k}} for i, n, k in (
        ("c1", "ks-mgmt-cl01", "ClusterComputeResource"), ("vs1", "vSAN Cluster(ks-mgmt-cl01)", "VirtualSANDCCluster"),
        ("h8", "esx08.rainbow.lab", "HostSystem"))]

    def __init__(self, cluster_alerts=1):
        start = int(NOW.timestamp() * 1000) - 2 * 86_400_000
        rows = ([("Cluster has unbalanced workload", "WARNING", "c1")] * cluster_alerts + [
            ("vMotion: Ping test with small packet size has issues", "CRITICAL", "vs1"),
            ("vMotion: Ping test with large packet size has issues", "CRITICAL", "vs1"),
            ("vSAN health alarm", "WARNING", "vs1"), ("vSAN disk balance", "WARNING", "vs1")])
        self.alerts = [{"alertDefinitionName": n, "alertLevel": lv, "status": "ACTIVE", "resourceId": rid,
                        "startTimeUTC": start} for n, lv, rid in rows]

    async def send(self, prepared):
        if prepared.method == "POST":
            body = getattr(prepared, "body", None) or {}
            got = self.alerts
            if body.get("alertCriticality"):
                got = [a for a in got if a["alertLevel"] in body["alertCriticality"]]
            return 200, {"alerts": got}, {}
        query = prepared.query or {}
        asked = query.get("name")
        if asked:
            asked = asked if isinstance(asked, str) else list(asked)[0]
            return 200, {"resourceList": [r for r in self.RESOURCES
                                          if asked.lower() in r["resourceKey"]["name"].lower()]}, {}
        ids = query.get("resourceId")
        if ids:
            ids = [ids] if isinstance(ids, str) else list(ids)
            return 200, {"resourceList": [r for r in self.RESOURCES if r["identifier"] in ids]}, {}
        return 200, {"resourceList": self.RESOURCES}, {}


class TestTheVsanRemarkStaysOutOfThePie(unittest.TestCase):
    """Operations' answer for a compute cluster says when the cluster's vSAN object has alerts of its own, and the two
    objects are not counted together (admin decision 2026-11-14). The pie reads severity counts off the first line of
    an "알림(Alerts) …" answer, so a remark carrying "CRITICAL 2, WARNING 2" there put the vSAN object's alerts in the
    cluster's pie: "ks-mgmt-cl01 정보 알림 보여줘" (cluster: WARNING 1) drew CRITICAL 2 + WARNING 1 and the pie-only
    answer said "진행 중 알림 3건" (review R619-1). Real Operations code, so a change of its sentence shows here."""

    Q = "ks-mgmt-cl01 정보 알림 보여줘"

    def _ops(self, request, cluster_alerts=1, name="ks-mgmt-cl01"):
        import asyncio
        from product_mcp import paging
        paging.clear()
        svc = TI.TI.OPS_T.service(VsanLabOps(cluster_alerts))
        return asyncio.run(svc.query(request=request, name=name))

    @pinned
    def test_the_pie_counts_the_target_only(self):
        out = self._ops(self.Q)
        head = out["reply"].split("\n", 1)[0]
        self.assertIn("1건 중 INFORMATION 0건입니다 -- WARNING 1.", head)
        self.assertIn("vSAN 객체 'vSAN Cluster(ks-mgmt-cl01)' 에는 알람이 따로 4건 있습니다", head)     # the remark is there
        pies = [c for c in charts.charts_of(out, "ops_query", self.Q) if c.kind == "pie"]
        self.assertEqual([c.slices for c in pies], [[("INFORMATION", 0), ("WARNING", 1)]])
        self.assertEqual(pies[0].title, "진행 중 알림 1건 심각도")
        charts.forget()
        alone = charts.chart_only(out, "ops_query", self.Q, "pie", 2800)
        text = str(alone.get("reply") or alone.get("suggested_reply"))
        self.assertTrue(text.startswith("진행 중 알림 1건: WARNING 1건, INFORMATION 0건."), text[:80])
        # #659 G-12: a chart drawn alone is the answer just shown too -- only attach() remembered, so "방금 그 원형 차트
        # 다시 보여줘" after a chip's chart found nothing to point at.
        got = charts.recent_any("pie")
        self.assertIsNotNone(got)
        self.assertEqual(got[0], "ops_query")
        charts.forget()
        self.assertNotIn("CRITICAL", text)

    @pinned
    def test_through_the_gateway_the_pie_under_the_answer_has_no_slice_of_the_vsan_object(self):
        with mock.patch.object(TI.TI, "OpsFake", VsanLabOps):
            out = TI.Lab().ask("ops_query", self.Q, name="ks-mgmt-cl01")
        self.assertIn("vSAN 객체 'vSAN Cluster(ks-mgmt-cl01)'", out["reply"])
        self.assertIn("pie showData", out["reply"])
        self.assertIn('"WARNING" : 1', out["reply"])
        self.assertNotIn('"CRITICAL"', out["reply"])

    @pinned
    def test_the_other_answers_that_carry_the_remark_give_the_pie_nothing_to_read(self):
        # (sentence, the cluster's own alerts): the zero answer with its "(CRITICAL 2, WARNING 2 -- 따로 셉니다)", the
        # table answer, a severity-narrowed one. None opens with "알림(Alerts)", so no chart is drawn from them; were
        # one of them to, it would have to count the cluster alone.
        for request, mine in (("ks-mgmt-cl01 알림 현황 알려줘", 0), ("ks-mgmt-cl01 알림 보여줘", 1),
                              ("ks-mgmt-cl01 critical 알림", 0), ("지난 7일 ks-mgmt-cl01 알림 요약은?", 1)):
            with self.subTest(request=request):
                out = self._ops(request, mine)
                self.assertIn("vSAN 객체", out["reply"].split("\n", 1)[0])
                for chart in charts.charts_of(out, "ops_query", request):
                    self.assertLessEqual(sum(n for _, n in chart.slices or []), mine, chart.title)
                for kind in ("pie", "gantt"):
                    alone = charts.chart_only(out, "ops_query", request, kind, 2800)
                    self.assertNotIn("mermaid", str(alone.get("reply") or alone.get("suggested_reply")))


class TestMermaidCli(unittest.TestCase):
    """The blocks the lab produces parse and render in mermaid-cli (mermaid 11, what Open WebUI bundles)."""

    @pinned
    def test_every_block_of_the_lab_renders(self):
        import re
        import shutil
        import subprocess
        import tempfile
        if not shutil.which("mmdc"):
            self.skipTest("mmdc not installed")
        blocks = []
        for tool, q in (("ops_query", "진행 중 알림 보여줘"), ("ops_query", "지난 7일 로그 패턴 간트 차트로 그려줘"),
                        ("vcenter_query", "vCenter 트리거된 알람 보여줘")):
            out = TI.Lab().ask(tool, q)
            text = str(out.get("reply") or "") + "\n".join(out.get("charts") or [])
            blocks += re.findall(r"```mermaid\n(.*?)\n```", text, re.S)
        self.assertGreaterEqual(len(blocks), 4)
        with tempfile.TemporaryDirectory() as tmp:
            for i, code in enumerate(blocks):
                src = os.path.join(tmp, f"b{i}.mmd")
                with open(src, "w", encoding="utf-8") as f:
                    f.write(code)
                run = subprocess.run(["mmdc", "-i", src, "-o", os.path.join(tmp, f"b{i}.svg")],
                                     capture_output=True, text=True, timeout=120)
                self.assertEqual(run.returncode, 0, f"block {i}:\n{code}\n{run.stderr[-400:]}")


if __name__ == "__main__":
    unittest.main()
