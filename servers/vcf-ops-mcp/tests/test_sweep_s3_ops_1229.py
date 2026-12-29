"""159 세 번째 스위프(12-29, #1195) 의 짧고 평범한 Ops 문장: 순위·문턱을 물었는데 할당된 클럭이나 이름 순의 표가 나가던 것.
The third sweep's short plain Ops sentences (159, 12-29): a ranking or a threshold answered with the clock given, or with a table in name order."""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_sweep_s1_ops_1229 as S  # noqa: E402
import test_sweep_s2_ops_1229 as S2  # noqa: E402
from product_mcp import asked_shapes as shapes  # noqa: E402

# 159 의 카탈로그 꼴: 이름이 가장 짧은 CPU|CPU 가 할당된 클럭이고, 사용률 옆에 MHz 의 Usage 가 있다. / 159's catalog: the shortest name is the clock given.
STATS = [("cpu|speed", "CPU|CPU", "Hz"), ("cpu|usagemhz_average", "CPU|Usage", "MHz"), ("cpu|usage_average", "CPU|(DEP) Usage", "%"), ("cpu|readyPct", "CPU|Ready", "%"),
         ("mem|usage_average", "Memory|Usage", "%"), ("diskspace|workload", "Disk Space|Workload", "%")]
USED = (100.0, 900.0, 20.0, 30.0, 500.0, 40.0, 50.0)
CLOCK = "9599998644"
BY_CPU = ["ks-cam", "0.jump", "nested-esx-04a", "nested-esx-02a", "bvx-mcp"]


class Lab(S2.Lab):
    LATEST = dict(S2.Lab.LATEST, **{"diskspace|used": {f"v{i}": v for i, v in enumerate(USED)}, "diskspace|workload": {f"v{i}": 10.0 for i in range(7)},
                                    "cpu|usagemhz_average": {f"v{i}": 100.0 + i for i in range(7)}})


def ask(q, name="", client=Lab, **kw):
    with mock.patch.object(S2, "STATS", STATS):
        return S2.run(q, name, client=client, **kw)[0]


class TestRankings(unittest.TestCase):
    def test_a_count_said_in_korean(self):
        for q in ("CPU 사용률 탑5 VM", "CPU 사용률 탑 5 VM", "CPU 톱5 VM", "VM CPU TOP 5", "VM CPU 탑5", "지금 CPU 탑5 VM"):
            self.assertEqual(S.column(ask(q)), BY_CPU, q)
            self.assertEqual(S.column(ask(q, "VM")), BY_CPU, q)
        self.assertEqual(S.column(ask("CPU 사용률 높은 VM 다섯개")), BY_CPU)
        self.assertEqual(S.column(ask("CPU 사용률 높은 VM 세 대")), BY_CPU[:3])
        self.assertEqual(len(S.column(ask("CPU 사용률 높은 VM 열 대"))), 7)
        self.assertEqual(S.column(ask("CPU 적게 쓰는 VM 두 대")), ["0.Bastion", "BVX-runner"])
        for q in ("메모리 사용률 탑5 VM", "VM 메모리 탑 5"):
            self.assertEqual(S.column(ask(q)), ["0.jump", "bvx-mcp"], q)
        self.assertEqual(S.column(ask("CPU ready 탑3 VM")), ["nested-esx-04a", "nested-esx-02a", "ks-cam"])

    def test_the_kind_said_first(self):
        for q in ("호스트 CPU 제일 높은 거", "호스트 CPU 제일 높은 곳", "호스트 중에 CPU 가장 많이 쓰는 거 뭐야?"):
            self.assertEqual(S.column(ask(q)), S.column(ask("CPU 제일 높은 호스트")), q)
            self.assertEqual(S.column(ask(q))[0], "esx10.lab.example", q)
        self.assertEqual(S.column(ask("VM CPU 제일 낮은 거"))[0], "0.Bastion")

    def test_a_threshold_is_the_usage_one(self):
        for q, same in (("CPU 90% 넘는 VM", "CPU 사용률 90% 넘는 VM"), ("CPU 40% 이상인 VM", "CPU 사용률 40% 이상 VM"), ("VM CPU 40% 넘는 거", "CPU 사용률 40% 넘는 VM"), ("CPU 5% 미만 VM", "CPU 사용률 5% 미만 VM"),
                        ("CPU 40% 넘는 호스트", "CPU 사용률 40% 넘는 호스트"), ("지난 3일 CPU 40% 넘는 VM", "지난 3일 CPU 사용률 40% 넘는 VM"), ("CPU 40% 넘는 VM 몇 대야?", "CPU 사용률 40% 넘는 VM 몇 대야?")):
            self.assertEqual(S.said(ask(q)).split("\n\n")[0], S.said(ask(same)).split("\n\n")[0], q)
            self.assertIn("CPU 사용률", S.first(ask(q)), q)
        # Which side, and whether the edge counts. / 방향과 경계값.
        self.assertEqual(S.column(ask("지금 CPU 42% 초과 VM")), BY_CPU[:3])
        self.assertEqual(S.column(ask("지금 CPU 42% 이상 VM")), BY_CPU[:4])
        self.assertEqual(sorted(S.column(ask("지금 CPU 2% 이하 VM"))), ["0.Bastion", "BVX-runner"])
        self.assertEqual(S.column(ask("지금 CPU 2% 미만 VM")), ["0.Bastion"])

    def test_disk_used_and_not_io(self):
        for q, n in (("디스크 많이 쓰는 VM 다섯개", 5), ("디스크 많이 쓰는 VM", 5), ("디스크 제일 많이 쓰는 VM 3개", 3)):
            out = ask(q)
            self.assertEqual(S.column(out), ["0.jump", "ks-cam", "0.Bastion", "nested-esx-04a", "nested-esx-02a"][:n], q)
            self.assertIn("I/O)의 순서가 아닙니다", S.first(out))
        self.assertEqual(len(S.column(ask("디스크 많이 쓰는 VM", tool="ops_top_n", metric="disk usage", top=2))), 2)
        # No value under the ranked key: the table there was. / 순위의 키에 값이 없으면 보이던 표.
        bare = type("Bare", (Lab,), {"LATEST": {k: v for k, v in Lab.LATEST.items() if k != "diskspace|used"}})
        self.assertIn("Disk Space Workload", S.first(ask("디스크 많이 쓰는 VM", client=bare)))

    def test_the_metric_field_wins(self):
        self.assertIn("CPU ready", S.first(ask("CPU top 5 VM", tool="ops_top_n", metric="CPU ready")))

    def test_another_sentence_is_not_taken(self):
        for q in ("CPU 90% 넘는 VM 빼고", "CPU 90% 넘는 VM 말고 전체", "CPU 90% 넘지 않는 VM", "CPU 90% 넘는 VM 포함 전체 VM", "CPU 곧 90% 넘을 VM", "CPU 90% 넘는 VM 알림", "CPU 90% 넘는 이유", "CPU 40% 이상 60% 이하 VM", "CPU 90% 넘거나 메모리 90% 넘는 VM",
                  "esx08 에서 CPU 탑5 VM", "CPU 메모리 탑5 VM", "CPU 탑5 VM 추이", "CPU 탑5 VM 재부팅해줘", "CPU 4개 넘는 VM", "CPU ready 5% 넘는 VM", "호스트 CPU 제일 높은 VM", "호스트 CPU 클럭 제일 높은 거", "호스트 CPU 제일 높은 이유",
                  "디스크 많이 쓰는 VM 말고", "디스크 적게 쓰는 VM", "디스크 I/O 많이 쓰는 VM", "디스크 많이 쓰는 호스트", "디스크 많이 쓰는 VM 5개 이상", "디스크 많이 쓰는 VM 전체", "디스크 많이 쓰는 VM 방법"):
            self.assertIsNone(shapes.short_rank(q), q)
        for q in ("CPU 사용률 탑5 VM 빼고", "데스크탑5 CPU", "CPU 메모리 탑5 VM", "호스트 두 대에서 CPU 높은 VM", "상위 3개 VM 의 호스트 두 대", "세 대의 VM"):
            self.assertEqual(shapes.counts_in_digits(q), q)


class TestTheClock(unittest.TestCase):
    def test_a_bare_cpu_is_its_usage(self):
        for q in ("CPU 부하 심한 VM 전체", "CPU 90% 넘지 않는 VM", "CPU 90% 넘는 VM 빼고", "CPU 높은 순 VM"):
            out = ask(q)
            self.assertEqual(S.column(out)[:5], BY_CPU, q)
            self.assertIn("조건으로 거르지 않았습니다", S.first(out), q)
            self.assertNotIn(CLOCK, S.said(out), q)
        self.assertEqual(S.column(ask("지금 CPU 부하 심한 VM")), BY_CPU)
        self.assertEqual(S.column(ask("VM CPU 알려줘"), 2)[:2], ["1.0", "62.0"])
        self.assertIn("지금 값", S.first(ask("esx08 오늘 아침 CPU", "esx08")))
        self.assertIn("요청한 기간('어제')은 이 답에 쓰지 않았습니다", S.first(ask("어제 VM CPU")))

    def test_the_clock_said_stays_the_clock(self):
        for q in ("VM CPU 클럭", "VM CPU MHz", "VM CPU 정보", "VM CPU 개수", "CPU 4개 이상 VM", "VM CPU 예약"):
            self.assertIn(CLOCK, S.said(ask(q)), q)

    def test_with_no_usage_read_the_table_stays(self):
        bare = type("Bare", (Lab,), {"LATEST": {k: v for k, v in Lab.LATEST.items() if k != "cpu|usage_average"}})
        self.assertIn(CLOCK, S.said(ask("VM CPU 알려줘", client=bare)))
        self.assertNotIn("사용률", S.first(ask("VM CPU 알려줘", client=bare)))

    def test_no_pattern_goes_back_over_blanks(self):
        for q in ("CPU 90%" + " " * 1000 + "x", "디스크" + " " * 1000 + "많이 쓰는 VM x", "VM CPU " * 200, "탑5 " * 300, "다섯 " * 300 + "개", "CPU" + "%" * 1000, "가" * 1000):
            for read in (shapes.short_rank, shapes.counts_in_digits, shapes.bare_cpu_is_usage, shapes.load_rank):
                began = time.process_time()
                read(q)
                self.assertLess(time.process_time() - began, 1.0, (read.__name__, q[:12]))


if __name__ == "__main__":
    unittest.main()
