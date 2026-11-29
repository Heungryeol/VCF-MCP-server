"""#658 의 느려짐·지표 묶음 O-20 ~ O-23 (#372 덧붙임 6~9; O-24 의 시험은 test_fix1026 의 #341 시험에 있다).

O-20  달라지지 않은 지표의 평소·이후 값이 둘 다 단위 바닥 아래면 배수를 쓰지 않는다 -- "0.00 % → 0.04 %" 옆의 "25배".
O-21  대체 이름(ALT_KEYS)으로 읽은 흔적을 로그에 남긴다(used 에는 넣지 않는다 -- 23자가 상한 바로 밑의 답을 넘겼다, QA M-1).
O-22  히트맵 모드 낱말의 경계에 밑줄·점 -- "kr_html_01", "web.html.lab" 은 이름이다.
O-23  변화점 없음 답에서 의심한 층의 줄("읽지 못한 지표는 아래")이 읽지 못함 목록보다 먼저 온다.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_slowdown_rows_658
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import baseline, heatmap, paging, slowchart, slowdown       # noqa: E402
import test_slowdown as S                                          # noqa: E402

FAR = S.NOW + 400 * 86400000            # an onset that never comes: the read latency stays flat


def ask(said, client):
    paging.clear()
    slowchart.clear()
    return S.run(S.lab_service(client).query(request=said))


def slowdown_log():
    from product_mcp.tools import log
    return log


def table_row(out, label):
    for line in out["reply"].split("\n"):
        if line.startswith(f"| {label} |"):
            return [c.strip() for c in line.strip("|").split("|")]
    raise AssertionError(f"no row for {label}: {out['reply'][:300]}")


class TestNoRatioUnderTheUnitFloor(unittest.TestCase):
    """O-20"""

    def test_a_ratio_of_two_numbers_under_the_floor_is_not_written(self):
        # CPU ready 0.0016 % → 0.04 %: 25배지만 둘 다 1 % 바닥 아래이고 판정은 "평소 범위" 다.
        tiny = {"cpu|readyPct": lambda d, t: 0.04 if t >= S.ONSET else 0.0016}
        out = ask("db-01 어제 15시부터 느려졌어", S.LabClient(S.ONSET, tiny))
        row = table_row(out, "CPU ready")
        self.assertEqual(row[1:], ["0.00 %", "0.04 %", "-", "평소 범위"])
        self.assertIn("배수 '-' = 두 값 모두 단위 눈금 미만이거나 기준 0.", out["reply"])

    def test_the_floor_is_the_verdicts_floor_per_unit(self):
        # 메모리 ballooning 200 KB → 1,000 KB: 5배지만 판정의 바닥은 1,024 KB 다. 1,500 KB 로 오르면 한쪽이 바닥 위라 배수를 쓴다.
        # 200 KB -> 1,000 KB is 5x but under the verdict's floor of 1,024 KB; with 1,500 KB one side is over it.
        for after, cell in ((1000.0, "-"), (1500.0, "7.5배")):
            with self.subTest(after=after):
                balloon = {"mem|vmmemctl_average": lambda d, t, after=after: after if t >= S.ONSET else 200.0}
                out = ask("db-01 어제 15시부터 느려졌어", S.LabClient(FAR, balloon))
                row = table_row(out, "메모리 ballooning")
                self.assertEqual((row[3], row[4].startswith("달라짐")), (cell, False), row)

    def test_the_remark_is_only_on_an_answer_that_has_such_a_cell(self):
        self.assertNotIn("배수 '-'", ask("db-01 어제 15시부터 느려졌어", S.LabClient())["reply"])

    def test_a_changed_metric_keeps_its_ratio(self):
        out = ask("db-01 어제 15시부터 느려졌어", S.LabClient())
        row = table_row(out, "디스크 읽기 지연")
        self.assertRegex(row[3], r"^\d+배$")
        self.assertTrue(row[4].startswith("달라짐"))

    def test_an_unchanged_metric_over_the_floor_keeps_its_cell(self):
        out = ask("db-01 어제 15시부터 느려졌어", S.LabClient())
        self.assertEqual(table_row(out, "메모리 사용률")[3], "같음")          # 40 % → 40 %

    def test_the_rule_by_itself(self):
        cell = slowdown.ratio_cell
        self.assertIsNone(cell({"ratio": 25.0, "changed": False, "base": 0.0016, "now": 0.04}, "%"))
        self.assertIsNone(cell({"ratio": 1.5, "changed": False, "base": 0.002, "now": 0.003}, "ms"))
        self.assertEqual(cell({"ratio": 25.0, "changed": True, "base": 0.0016, "now": 0.04}, "%"), 25.0)    # changed: kept
        self.assertEqual(cell({"ratio": 3.0, "changed": False, "base": 0.5, "now": 1.5}, "%"), 3.0)        # one side over
        self.assertEqual(cell({"ratio": 1.2, "changed": False, "base": 0.5, "now": 0.6}, "배"), 1.2)       # a unit with no floor
        self.assertIsNone(cell({"ratio": None, "changed": False, "base": 0.0, "now": 0.5}, "%"))

    def test_such_a_row_does_not_lead_the_unchanged_rows(self):
        # 배수 큰 순으로 줄 세우는데, 쓰지 않는 배수가 그 행을 맨 위로 올리면 안 된다. / An unwritten ratio must not rank the row.
        tiny = {"cpu|readyPct": lambda d, t: 0.04 if t >= S.ONSET else 0.0016}
        out = ask("db-01 어제 15시부터 느려졌어", S.LabClient(FAR, tiny))
        lines = [ln for ln in out["reply"].split("\n") if ln.startswith("| ") and "평소 범위" in ln]
        self.assertFalse(lines[0].startswith("| CPU ready |"), lines)


FLOOR_REMARK = "배수 '-' = 두 값 모두 단위 눈금 미만이거나 기준 0."


class NamedClient(S.LabClient):
    """이름·종류·키를 정한 대상 하나(관리자 QA Q703 말뭉치의 랩 모양). / One named target with the given keys (the Q703 corpus labs)."""

    def __init__(self, name, kind, keys, onset=S.ONSET):
        super().__init__(onset)
        self.name, self.kind, self.keys = name, kind, dict(keys)

    async def send(self, prepared):
        if prepared.method == "GET":
            self.calls.append((prepared.method, str(prepared.url)))
            names = (prepared.query or {}).get("name") or []
            if any(x and x.lower() in self.name.lower() for x in names):
                return 200, {"resourceList": [{"identifier": "v1", "resourceKey": {
                    "name": self.name, "resourceKindKey": self.kind, "adapterKindKey": "VMWARE"}}]}, {}
            return 200, {"resourceList": []}, {}
        return await super().send(prepared)


def lat(onset):
    return lambda d, t: (3.0 + (d.hour % 2)) * (14 if t >= onset else 1)


def tiny(before, after, onset=S.ONSET):
    return lambda d, t: after if t >= onset else before


def every_key(keys):
    # 키마다 다른 작은 값 -- KB 단위 지표는 5~18 KB 로 바닥(1,024 KB) 아래에서 평평하다("8.50 KB → 8.50 KB").
    # A distinct small value per key: the KB metrics sit flat under the 1,024 KB floor ("8.50 KB → 8.50 KB").
    return {k: (lambda d, t, i=i: 5.0 + i + (d.hour % 2)) for i, (k, *_r) in enumerate(keys)}


def ask_at(client, said, cap):
    paging.clear()
    slowchart.clear()
    svc = S.lab_service(client)
    svc.config.max_response_chars = cap
    return S.run(svc.query(request=said))


def ratio_cells(out):
    """보이는 표 행의 (지표, 배수 칸). / (metric, ratio cell) of the visible table rows."""
    cells = []
    for line in out["reply"].split("\n"):
        if line.startswith("| ") and not line.startswith(("| 지표", "|---")):
            c = [x.strip() for x in line.strip("|").split("|")]
            if len(c) == 5:
                cells.append((c[0], c[3]))
    return cells


# Q703 말뭉치의 랩 셋 -- 이 PR 의 꼬리 줄 회귀가 드러난 모양이다.
# Three labs of the Q703 corpus, the shapes the remark's regression showed in.
TINY_FLAT = ("VirtualMachine", dict(S.LabClient.KEYS, **{S.READ_LATENCY: lat(FAR), "cpu|readyPct": tiny(0.0016, 0.04)}))
VM_ALL = ("VirtualMachine", dict(every_key(slowdown.VM_KEYS), **{S.READ_LATENCY: lat(S.ONSET)}))
HOST_LAT = ("HostSystem", dict(every_key(slowdown.HOST_KEYS),
                               **{"datastore|totalReadLatency_average": lambda d, t: 3.0 * (14 if t >= S.ONSET else 1) + (d.hour % 2) * 0.1}))


class TestTheRemarkFollowsTheRowsShown(unittest.TestCase):
    """관리자 QA Q703-1: 꼬리 줄은 보이는 행(rows[:k])에 바닥 규칙의 '-' 가 있을 때만, 0.95~1.05 배는 바닥 아래여도 "같음".
    처음 판은 표 전체를 보고 꼬리를 붙였고 "같음" 도 '-' 로 지웠다 -- 상한 초과·그래프 탈락·행 손실·외톨이 꼬리.
    Admin QA Q703-1: the remark only beside a visible floor '-'; a ratio within 0.95-1.05 stays "같음" under the floor."""

    def assert_remark_only_beside_a_dash(self, out):
        dashes = [m for m, cell in ratio_cells(out) if cell == "-"]
        self.assertEqual(FLOOR_REMARK in out["reply"], bool(dashes), (dashes, out["reply"][-300:]))

    def test_the_long_name_at_1500_keeps_cpu_ready_and_its_remark(self):
        # "ks-seoul-dc2-prod-oracle-rac-node01 어제 15시부터 느려졌어"(1,500): B 의 뜻(바닥 아래 25배는 '-') 그대로, 꼬리는 그 행 옆.
        # B's intent kept: the 25x under the floor is '-', and the remark stands beside that row.
        name = "ks-seoul-dc2-prod-oracle-rac-node01"
        out = ask_at(NamedClient(name, *TINY_FLAT), f"{name} 어제 15시부터 느려졌어", 1_500)
        self.assertIn(("CPU ready", "-"), ratio_cells(out))
        self.assert_remark_only_beside_a_dash(out)

    def test_a_remark_never_stands_without_its_row(self):
        # 상한 1,000 에서는 배수 0 으로 정렬된 CPU ready 행이 먼저 잘린다 -- 처음 판은 그래도 꼬리를 남겼다(외톨이 꼬리 478줄).
        # At 1,000 the CPU ready row (ranked by ratio 0) is cut first; the first cut kept the remark anyway.
        name = "ks-seoul-dc2-prod-oracle-rac-node01"
        for said in (f"{name} 어제 15시부터 느려졌어", f"{name} 어제 15시부터 디스크 때문에 느려졌어",
                     f"{name} 10월 26일 15시부터 성능 저하"):
            with self.subTest(said=said):
                out = ask_at(NamedClient(name, *TINY_FLAT), said, 1_000)
                self.assertNotIn("CPU ready", [m for m, _c in ratio_cells(out)])
                self.assertNotIn(FLOOR_REMARK, out["reply"])
                self.assert_remark_only_beside_a_dash(out)

    def test_equal_values_stay_equal_and_the_7_day_chart_stays(self):
        # "ks-prod-ora-rac01 어제 15시부터 메모리 때문에 느려졌어"(2,800): 2,794 자에 의심 층 7일 그래프가 들어갔는데, "8.50 KB → 8.50 KB"
        # 의 "같음" 이 '-' 가 되고 꼬리가 붙어 그래프가 칩으로 밀렸다(2,123 자).
        # The "같음" beside "8.50 KB → 8.50 KB" became '-', the remark came and pushed the 7-day chart to a chip.
        from product_mcp.tools import wire_len
        out = ask_at(NamedClient("ks-prod-ora-rac01", *VM_ALL), "ks-prod-ora-rac01 어제 15시부터 메모리 때문에 느려졌어", 2_800)
        self.assertIn("```mermaid", out["reply"])
        self.assertLessEqual(wire_len(out), 2_800)
        cells = dict(ratio_cells(out))
        self.assertEqual(cells.get("메모리 ballooning"), "같음", cells)
        self.assertNotIn("-", cells.values())
        self.assertNotIn(FLOOR_REMARK, out["reply"])

    def test_the_host_at_1500_stays_under_the_cap(self):
        # "esx08.rainbow.lab 어제 15시부터 디스크 때문에 느려졌어"(1,500): 1,474 자가 1,507 자로 넘었다.
        from product_mcp.tools import wire_len
        out = ask_at(NamedClient("esx08.rainbow.lab", *HOST_LAT), "esx08.rainbow.lab 어제 15시부터 디스크 때문에 느려졌어", 1_500)
        self.assertLessEqual(wire_len(out), 1_500)
        self.assertEqual(dict(ratio_cells(out)).get("메모리 swap 사용"), "같음")
        self.assertNotIn(FLOOR_REMARK, out["reply"])

    def test_a_zero_baseline_alone_brings_no_remark(self):
        # 기준 0 의 '-' 는 바닥 규칙 전부터 있던 칸이다 -- 그것만으로는 꼬리를 붙이지 않는다(Q703-3 의 살아남은 변이 M5).
        # A zero baseline's '-' predates the floor rule; alone it brings no remark (surviving mutant M5 of Q703-3).
        out = ask("db-01 어제 15시부터 느려졌어", S.LabClient(FAR, {"cpu|readyPct": tiny(0.0, 0.5)}))
        self.assertEqual(table_row(out, "CPU ready")[3], "-")
        self.assertNotIn(FLOOR_REMARK, out["reply"])

    def test_the_same_band_is_the_formatters_band(self):
        cell = slowdown.ratio_cell
        for ratio in (1.0, 1.04, 0.96):
            with self.subTest(ratio=ratio):
                got = cell({"ratio": ratio, "changed": False, "base": 8.5, "now": 8.5 * ratio}, "KB")
                self.assertEqual(baseline.fmt_ratio(got), "같음")
        for ratio in (1.05, 0.95, 1.5):
            with self.subTest(ratio=ratio):
                self.assertIsNone(cell({"ratio": ratio, "changed": False, "base": 8.5, "now": 8.5 * ratio}, "KB"))


class AltClient(S.LabClient):
    """디스크 읽기 지연을 표 이름으로는 주지 않고 대체 이름으로만 준다. / Read latency under its alternate name only."""
    ALT = "storage|totalReadLatency_average"

    def __init__(self, onset=S.ONSET):
        super().__init__(onset)
        self.keys[self.ALT] = self.keys[S.READ_LATENCY]
        self.keys[S.READ_LATENCY] = None


class TestAnAlternateNameLeavesATrace(unittest.TestCase):
    """O-21"""

    def test_the_log_names_the_alternate_that_answered_and_used_is_as_before(self):
        for said, onset in (("db-01 어제 15시부터 느려졌어", S.ONSET), ("db-01 언제부터 느려졌는지 모르겠어", S.EIGHT_DAYS_AGO)):
            with self.subTest(said=said):
                with self.assertLogs("product_mcp", level="INFO") as logs:
                    out = ask(said, AltClient(onset))
                self.assertEqual(out["used"], ask(said, S.LabClient(onset))["used"])      # not one character more on the wire
                line = next(ln for ln in logs.output if "read by alternate name" in ln)
                self.assertIn(f"{AltClient.ALT} (for {S.READ_LATENCY})", line)
                self.assertRegex(line, r"asked \d+ keys for 14")
                self.assertIn("디스크 읽기 지연", out["reply"])                 # and the answer reads it as that metric

    def test_no_line_when_every_key_came_under_its_own_name(self):
        for said in ("db-01 어제 15시부터 느려졌어", "db-01 언제부터 느려졌는지 모르겠어"):
            with self.subTest(said=said):
                with self.assertLogs("product_mcp", level="INFO") as logs:
                    ask(said, S.LabClient())
                    slowdown_log().info("marker")
                self.assertFalse([ln for ln in logs.output if "read by alternate name" in ln])

    def test_the_line_also_comes_when_no_change_point_is_found(self):
        with self.assertLogs("product_mcp", level="INFO") as logs:
            out = ask("db-01 언제부터 느려졌는지 모르겠어", AltClient(FAR))
        self.assertIn("변화점 없음", out["reply"])
        self.assertTrue([ln for ln in logs.output if "read by alternate name" in ln])

    def test_of_two_alternates_the_one_that_gave_the_values_is_named(self):
        client = AltClient()
        other = "virtualDisk:Aggregate of all instances|totalReadLatency_average"
        self.assertIn(other, slowdown.ALT_KEYS[S.READ_LATENCY])
        with self.assertLogs("product_mcp", level="INFO") as logs:
            ask("db-01 어제 15시부터 느려졌어", client)
        line = next(ln for ln in logs.output if "read by alternate name" in ln)
        self.assertIn(AltClient.ALT, line)
        self.assertNotIn(other, line)                      # asked too, but it gave nothing

    def test_the_table_name_wins_when_both_answer(self):
        client = S.LabClient()
        client.keys[AltClient.ALT] = lambda d, t: 999.0
        with self.assertLogs("product_mcp", level="INFO") as logs:
            out = ask("db-01 어제 15시부터 느려졌어", client)
            slowdown_log().info("marker")
        self.assertFalse([ln for ln in logs.output if "read by alternate name" in ln])
        self.assertNotIn("999", out["reply"])


class TestTheModeWordIsNotInsideAName(unittest.TestCase):
    """O-22"""

    def setUp(self):
        self._env = os.environ.pop("API_HEATMAP", None)

    def tearDown(self):
        if self._env is not None:
            os.environ["API_HEATMAP"] = self._env

    def test_a_name_with_an_underscore_or_a_dot_is_not_a_mode(self):
        for said in ("kr_html_01 CPU 히트맵", "html_web01 CPU 히트맵", "web01_html CPU 히트맵", "web.html.lab CPU 히트맵",
                     "html.lab.local CPU 히트맵", "index.html CPU 히트맵", "mermaid_db CPU 히트맵", "db.mermaid.lab CPU 히트맵",
                     "html-web01 CPU 히트맵"):
            with self.subTest(said=said):
                self.assertEqual(heatmap.mode_of(said), "table")

    def test_the_mode_word_by_itself_still_switches(self):
        for said, mode in (("db-01 CPU 히트맵 html 로", "html"), ("db-01 CPU 히트맵 html로 보여줘", "html"), ("db-01 CPU 히트맵 html.", "html"),
                           ("db-01 CPU 히트맵을 HTML 로.", "html"), ("db-01 CPU 히트맵 mermaid 로", "mermaid"), ("db-01 CPU 히트맵 머메이드로", "mermaid"),
                           ("db-01 CPU 히트맵(html)", "html"), ("kr_html_01 CPU 히트맵 mermaid 로", "mermaid"), ("html 로 db-01 CPU 히트맵", "html")):
            with self.subTest(said=said):
                self.assertEqual(heatmap.mode_of(said), mode)


class TestTheHunchLineComesBeforeTheList(unittest.TestCase):
    """O-23"""

    def blind_network(self):
        client = S.LabClient(FAR)
        for key in ("net|received_average", "net|transmitted_average"):
            client.keys[key] = None
        return client

    def test_below_is_below(self):
        out = ask("db-01 네트워크 문제로 느려진 거 같아", self.blind_network())
        reply = out["reply"]
        self.assertIn("변화점 없음", reply)
        hunch, listed = reply.index("읽지 못한 지표는 아래"), reply.index("읽지 못함(not read):")
        self.assertLess(hunch, listed)
        self.assertTrue(reply.startswith("의심한 네트워크 층(suspected layer):"), reply[:80])

    def test_without_a_hunch_the_answer_opens_as_before(self):
        out = ask("db-01 언제부터 느려졌는지 모르겠어", S.LabClient(FAR))
        self.assertTrue(out["reply"].startswith("db-01 변화 시점 탐색(onset search): 지난 30일에 변화점 없음"), out["reply"][:80])


if __name__ == "__main__":
    unittest.main()
