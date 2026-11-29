"""VM uptime and last power-on (admin, 159 2026-11-19): "VM 업타임 보여줘", "sc-fill01 언제 켜졌어?",
"VM power on 된 시점" had no answer -- nothing read runtime.bootTime.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vm_uptime
"""
from __future__ import annotations

import os
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from test_sweep_1102 import ask, key_of                     # noqa: E402
from vcenter_mcp.tools import vm_uptime_headline          # noqa: E402
from vcenter_mcp import tools as tools_mod                # noqa: E402
from vcenter_mcp.tools import wire_len                     # noqa: E402
from test_sweep_1102 import table_rows                      # noqa: E402
from vcenter_mcp import vim_client                                                 # noqa: E402
from vcenter_mcp.vim_client import _uptime_refine, human_span                      # noqa: E402

# One fixed clock for the VMs' boot times and for the rows read from them (#764 K-54). NOW was the import time and
# _uptime_rows read its own "now" when each test ran: under `discover` on a busy machine the gap passed
# GUEST_REBOOT_SLACK (600 s) and VM "a" -- guest up exactly as long as the VM -- read as restarted inside.
NOW = datetime(2026, 11, 20, 3, 0, 0, tzinfo=timezone.utc)


def _uptime_rows(rows, host_table=None):
    return vim_client._uptime_rows(rows, host_table, now=NOW)


def vm(name, power="poweredOn", hours=None, guest=None, tools="guestToolsRunning"):
    return {"name": name, "runtime.powerState": power,
            "runtime.bootTime": (NOW - timedelta(hours=hours)) if hours is not None else None,
            "summary.quickStats.uptimeSeconds": guest, "guest.toolsRunningStatus": tools}


class TestTheSentences(unittest.TestCase):

    def test_uptime_and_power_on_time_sentences_reach_the_sweep(self):
        for q in ("VM 업타임 보여줘", "sc-fill01 언제 켜졌어?", "VM power on 된 시점", "VM poweron 시각", "최근 재부팅된 VM",
                  "가장 오래 켜져 있는 VM", "VM 가동 시간", "최근 켜진 VM 5개", "최근 부팅된 VM 알려줘", "VM uptime",
                  "sc-fill01 켜진 지 얼마나 됐어", "sc-fill01 부팅 시각",
                  # Review R1-M4: the neighbours an operator uses.
                  "VM 기동 시간", "bvx-testvm01 언제 기동됐어?", "재기동된 VM 알려줘", "최근 리부트된 VM", "VM 구동 시간",
                  "bvx-testvm01 켜진 시점", "VM 전원 켠 시각", "방금 켜진 VM", "uptime of all VMs", "VM last power on time",
                  "VM boot time", "VM shortest uptime", "재부팅된 VM",
                  # Review R2: the request verbs, and when/how long with a state word.
                  "VM 업타임 조회해줘", "VM 업타임 확인해줘", "bvx-testvm01 업타임 조회해줘", "VM 업타임 정리해줘",
                  "bvx-testvm01 언제 켜졌는지 확인해줘", "VM 업타임 체크해야 하는데", "VM 파워 온 시점",
                  "bvx-testvm01 며칠째 켜져 있어?", "bvx-testvm01 부팅된 지 얼마나 됐어",
                  "VM 재부팅된 시각", "VM 들 중 재부팅된 것", "가상머신 재부팅된 거 있어?",
                  # A's re-review on #741: VM names and the VM word beside db/server/ops words.
                  "db01 언제 켜졌어?", "web-server01 업타임", "web-server01 언제 켜졌어?", "app-server-02 업타임",
                  "vcf-ops01 언제 켜졌어?", "DB VM 업타임", "서버 VM 업타임 보여줘", "DB 서버 VM 업타임",
                  "MSSQL DB VM 최근 재부팅", "vcf-ops VM 업타임", "db-01 언제 켜졌어?", "oradb01 업타임"):
            with self.subTest(q=q):
                self.assertEqual(key_of(q), "vm_uptime")

    def test_power_state_host_event_and_creation_sentences_do_not(self):
        for q in ("켜진 VM 몇 대야", "sc-fill01 켜졌어?", "esx08 업타임", "호스트 업타임", "vCenter 업타임",
                  "VM 파워온 이벤트 이력", "VM 전원 이력", "VM 생성일", "새로 만든 VM", "NSX Manager 업타임",
                  "VM 업타임 늘리는 방법", "VM CPU 사용률 추이", "42 uptime", "appliance system uptime", "uptime",
                  # Review R1-H1: a power state used as a filter for another sweep.
                  "전원 켜진 VM 하드웨어 버전", "전원 켜진 VM 네트워크", "전원 켜진 VM 중 이름에 test 들어간 것",
                  "전원 켜진 VM 생성일", "전원 켜진 VM 리소스 풀", "재부팅된 VM 하드웨어 버전",
                  # R1-M1/M2: Logs' and Operations' questions, an HA restart (an event).
                  "vpxd 재시작된 시점", "재시작된 서비스 있어?", "sc-fill01 재부팅된 원인", "sc-fill01 며칠째 에러",
                  "sc-fill01 며칠째 느려", "HA 재시작된 VM", "HA 로 재시작된 VM",
                  # R1-L1: how long a boot takes, an action, a chart.
                  "VM 부팅 시간이 너무 오래 걸려", "VM 부팅 시간 최적화", "VM 파워온 해줘", "VM 업타임 그래프",
                  "sc-fill01 켜줘", "sc-fill01 재부팅해줘",
                  # A on #741: an Operations metric; a count of powered-on VMs. ("서버 업타임" asked of Operations or
                  # Logs stays there by the gateway's _VM_UPTIME_OWN -- test_gateway; asked of vcenter_query, the model
                  # picked vCenter and the VM table is its answer: A's re-review.)
                  "ops 업타임 지표", "Operations 에서 VM uptime 지표",
                  "power on 된 VM 수",
                  # Review R3-1: a restart without a VM word is a host's or a cluster's -- Logs' question.
                  "ks-mgmt-cl01 재부팅된 시점", "어젯밤 재부팅된 거 있어?", "vSAN 재부팅된 시각", "클러스터 재부팅된 시각",
                  "domain-c8 재부팅된 시점", "워커 노드 재부팅된 시각",
                  "bvx-testvm01 재부팅된 원인 알려줘", "재부팅된 VM 원인", "최근 재부팅된 VM 이유"):
            with self.subTest(q=q):
                self.assertNotEqual(key_of(q), "vm_uptime")


class TestTheRows(unittest.TestCase):

    def test_the_span_reads_at_two_units(self):
        self.assertEqual([human_span(s) for s in (59, 3600, 3660, 86400, 86400 * 3 + 7200, None, -5)],
                         ["0분", "1시간", "1시간 1분", "1일", "3일 2시간", "", ""])

    def test_power_on_time_and_guest_uptime_and_a_guest_reboot(self):
        rows = _uptime_rows([vm("a", hours=50, guest=50 * 3600), vm("b", hours=50, guest=2 * 3600),
                             vm("c", power="poweredOff"), vm("d", hours=None, guest=100)])
        by = {r["name"]: r for r in rows}
        self.assertEqual((by["a"]["on_for"], by["a"]["guest_uptime"], by["a"]["guest_restarted"]), ("2일 2시간", "2일 2시간", ""))
        self.assertEqual((by["b"]["guest_uptime"], by["b"]["guest_restarted"]), ("2시간", "예"))
        self.assertEqual((by["c"]["on_for"], by["c"]["powered_on"], by["c"]["guest_uptime"]), ("꺼짐", "", ""))
        # Powered on without a bootTime: said, not made up.
        self.assertEqual((by["d"]["on_for"], by["d"]["powered_on"]), ("읽지 못함", ""))
        self.assertTrue(by["a"]["powered_on"].endswith(("KST", "UTC")) or ":" in by["a"]["powered_on"])

    def test_the_rows_are_measured_against_the_clock_they_are_given(self):
        """#764 K-54: the same VM read 11 minutes later is 11 minutes older -- past GUEST_REBOOT_SLACK its guest, up
        exactly as long at NOW, reads as restarted. That is what the suite saw when it ran slowly with two clocks."""
        a = vm("a", hours=50, guest=50 * 3600)
        self.assertEqual(vim_client._uptime_rows([a], now=NOW)[0]["guest_restarted"], "")
        self.assertEqual(vim_client._uptime_rows([a], now=NOW + timedelta(seconds=vim_client.GUEST_REBOOT_SLACK - 1))[0]
                         ["guest_restarted"], "")
        self.assertEqual(vim_client._uptime_rows([a], now=NOW + timedelta(seconds=vim_client.GUEST_REBOOT_SLACK + 60))[0]
                         ["guest_restarted"], "예")
        # Without a clock it is the present: a VM booted an hour before the fixed NOW has been on for days by now.
        self.assertIn("일", vim_client._uptime_rows([vm("p", hours=1)])[0]["on_for"])

    def test_a_boot_time_on_a_powered_off_vm_is_not_shown(self):
        rows = _uptime_rows([vm("x", power="poweredOff", hours=10, guest=36000)])
        self.assertEqual((rows[0]["powered_on"], rows[0]["on_for"], rows[0]["guest_uptime"]), ("", "꺼짐", ""))

    def test_longest_first_or_newest_first_and_reboots_by_the_guest_uptime(self):
        rows = _uptime_rows([vm("old", hours=100, guest=100 * 3600), vm("new", hours=5, guest=5 * 3600),
                             vm("rb", hours=60, guest=600), vm("off", power="poweredOff"), vm("unk")])
        self.assertEqual([r["name"] for r in _uptime_refine([dict(r) for r in rows], "VM 업타임")],
                         ["old", "rb", "new", "unk", "off"])
        self.assertEqual([r["name"] for r in _uptime_refine([dict(r) for r in rows], "최근 켜진 VM")],
                         ["new", "rb", "old", "unk", "off"])
        self.assertEqual([r["name"] for r in _uptime_refine([dict(r) for r in rows], "최근 재부팅된 VM")],
                         ["rb", "new", "old", "unk", "off"])
        self.assertNotIn("_on_seconds", _uptime_refine([dict(r) for r in rows], "VM 업타임")[0])


class TestTheReviewRound1(unittest.TestCase):

    def test_the_order_and_the_first_line_read_the_sentence_alike(self):
        """R1-H2: "짧은" sorted newest first while the first line said "가장 오래 켜진", and "마지막" was "recent"."""
        rows = _uptime_rows([vm("old", hours=100, guest=100 * 3600), vm("new", hours=5, guest=5 * 3600)])
        for q, first, says in (("VM 업타임 짧은 순", "new", "가장 최근 켜진 VM new("),
                               ("가동 시간 짧은 VM", "new", "가장 최근 켜진 VM new("),
                               ("VM 마지막으로 켜진 시간", "old", "가장 오래 켜진 VM old("),
                               ("VM 마지막 전원 켜진 시각 보여줘", "old", "가장 오래 켜진 VM old(")):
            with self.subTest(q=q):
                ordered = _uptime_refine([dict(r) for r in rows], q)
                self.assertEqual(ordered[0]["name"], first)
                self.assertIn(says, vm_uptime_headline(ordered, "", q))

    def test_the_reboot_line_names_a_vm_whose_guest_uptime_was_read(self):
        rows = _uptime_refine(_uptime_rows([vm("b", hours=0.1, guest=600, tools="guestToolsNotRunning"),
                                            vm("r", hours=50, guest=1200)]), "최근 재부팅된 VM")
        self.assertEqual(rows[0]["name"], "b")
        head = vm_uptime_headline(rows, "", "최근 재부팅된 VM")
        self.assertIn("게스트 OS 가동이 가장 짧은 VM r(게스트 OS 가동 20분", head)
        self.assertNotIn("확인 못 함, VM 전원", head)

    def test_a_restart_is_judged_only_while_tools_runs(self):
        """R1-M3: a stopped Tools leaves its last uptime behind; that read as a reboot."""
        rows = _uptime_rows([vm("t", hours=50, guest=600, tools="guestToolsNotRunning"),
                             vm("z", hours=50, guest=0)])
        self.assertEqual([r["guest_restarted"] for r in rows], ["", ""])
        self.assertEqual([r["guest_uptime"] for r in rows], ["", ""])

    def test_a_suspended_vm_is_said_as_suspended(self):
        """R1-L2: "지금 suspended — 꺼진 VM 은 …" called it off, and the fleet line left it out of the counts."""
        rows = _uptime_rows([vm("s", power="suspended", hours=10), vm("a", hours=10, guest=36000)])
        self.assertEqual(vm_uptime_headline([rows[0]], "s"), "s: 지금 일시 중지(suspended) 상태입니다 — 켜진 시간을 세지 않습니다.")
        self.assertTrue(vm_uptime_headline(_uptime_refine(rows, ""), "").startswith("켜진 VM 1대 · 꺼진 VM 0대 · 일시 중지 1대"))

    def test_an_unread_boot_time_is_never_written_as_a_time(self):
        head = vm_uptime_headline(_uptime_rows([vm("u")]), "u")
        self.assertEqual(head, "u: 켜져 있지만 vCenter 가 마지막 전원 켜진 시각(bootTime)을 주지 않았습니다 — 시각은 확인 못 함.")
        self.assertNotIn("째", head)

    def test_the_fleet_line_counts_unread_and_names_at_most_three_restarted(self):
        rows = _uptime_refine(_uptime_rows([vm(f"r{i}", hours=50, guest=600) for i in range(5)] + [vm("u")]), "")
        head = vm_uptime_headline(rows, "")
        self.assertIn("게스트 OS 가 다시 시작된 VM 5대(r0, r1, r2 외 2대)", head)
        self.assertIn("켜진 시각을 읽지 못한 VM 1대", head)


class TestTheFirstLine(unittest.TestCase):

    def test_one_vm_says_when_and_how_long_and_a_guest_reboot(self):
        rows = _uptime_refine(_uptime_rows([vm("sc-fill01", hours=26, guest=3 * 3600)]), "")
        head = vm_uptime_headline(rows, "sc-fill01")
        self.assertTrue(head.startswith("sc-fill01: "), head)
        self.assertIn("에 전원이 켜져 1일 2시간째 켜져 있습니다 — 게스트 OS 는 그 뒤 다시 시작돼 3시간째 가동 중"
                      "(VM 전원은 그대로 — 게스트 재부팅 또는 리셋).", head)

    def test_a_powered_off_vm_says_its_time_is_not_in_the_runtime(self):
        head = vm_uptime_headline(_uptime_rows([vm("sc-mig01", power="poweredOff")]), "sc-mig01")
        self.assertEqual(head, "sc-mig01: 지금 꺼짐 — 꺼진 VM 은 마지막으로 켜진 시각이 runtime 에 남지 않습니다"
                               "(전원 이력은 vCenter 이벤트에 있음).")

    def test_the_fleet_line_counts_the_whole_fleet_even_when_the_rows_are_filtered(self):
        every = _uptime_refine(_uptime_rows([vm("a", hours=10, guest=36000), vm("b", power="poweredOff")]), "")
        on_only = [r for r in every if r["power_state"] == "poweredOn"]
        head = vm_uptime_headline(on_only, "", "최근 켜진 VM", every)
        self.assertTrue(head.startswith("켜진 VM 1대 · 꺼진 VM 1대 · 가장 최근 켜진 VM a("), head)


class TestAPeriodIsSaid(unittest.TestCase):

    def test_a_period_in_the_sentence_says_it_is_not_filtered(self):
        rows = _uptime_refine(_uptime_rows([vm("a", hours=10, guest=36000)]), "어제 재부팅된 VM")
        self.assertIn("기간으로 거르지 않고 순서로만 보여 줍니다", vm_uptime_headline(rows, "", "어제 재부팅된 VM"))
        self.assertNotIn("기간으로", vm_uptime_headline(rows, "", "최근 재부팅된 VM"))


class TestTheDryRunAnswer(unittest.TestCase):

    def test_the_fleet_and_one_vm(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "VM 업타임 보여줘")
        self.assertEqual((out["used"]["source"], out["query"]), ("vsphere-sdk", "vm_uptime"))
        self.assertTrue(out["headline"].startswith("켜진 VM 125대 · 꺼진 VM 63대 · 가장 오래 켜진 VM "), out["headline"])
        self.assertRegex(out["headline"], r"VM 전원은 그대로인데 게스트 OS 가 다시 시작된 VM \d+대")
        one = ask(svc, "bvx-testvm01 언제 켜졌어?", name="bvx-testvm01")
        self.assertTrue(one["headline"].startswith("bvx-testvm01: "), one["headline"])
        self.assertIn("에 전원이 켜져", one["headline"])
        off = ask(svc, "bvx-testvm00 업타임", name="bvx-testvm00")
        self.assertIn("지금 꺼짐", off["headline"])



class TestTheFirstLineFollowsTheTable(unittest.TestCase):
    """#764 K-51: the model's sort reorders the rows after the first line was read from the sentence; the first line
    named "가장 오래 켜진 VM" over a table that began with the newest. Now it says what the table's first VM is."""

    @classmethod
    def setUpClass(cls):
        cls.svc = demo_dryrun.build(cap=2800)

    def first_on(self, out):
        for ln in str(out.get("data", {}).get("table", "")).split("\n"):
            cells = [c.strip() for c in ln.strip("|").split("|")]
            if len(cells) > 2 and cells[1] == "poweredOn" and re.match(r"\d{4}-", cells[2]):
                return cells[0]
        return None

    def test_a_sort_against_the_sentence_is_said_as_the_table_shows_it(self):
        for q, sort, says in (("VM 업타임 적은 순", "powered_on desc", "가장 최근 켜진 VM "),
                              ("가장 오래 켜진 VM", "powered_on desc", "가장 최근 켜진 VM "),
                              ("최근 재부팅된 VM", "powered_on asc", "가장 오래 켜진 VM "),
                              ):
            with self.subTest(q=q, sort=sort):
                out = ask(self.svc, q, sort=sort)
                head = out["headline"]
                self.assertIn(says, head)
                # The order note goes first when room is short (R845-P1); the label still names the table's first VM.
                first = self.first_on(out)
                if first:
                    self.assertIn(f"{says}{first}(", head)
                self.assertNotIn("게스트 OS 가동이 가장 짧은 VM", head)
                self.assertEqual(out["next"][-2:], ["최근 켜진 VM 순으로 보여줘", "오래 켜진 VM 순으로 보여줘"])

    def test_a_sort_that_keeps_the_first_vm_keeps_the_line(self):
        for q, sort in (("최근 켜진 VM", "powered_on desc"), ("VM 업타임 적은 순", "powered_on asc")):
            with self.subTest(q=q):
                with_sort = ask(self.svc, q, sort=sort)
                without = ask(self.svc, q)
                self.assertEqual(with_sort["headline"], without["headline"])
                self.assertIn("최근 켜진 VM 순으로 보여줘", with_sort["next"])

    def test_without_a_sort_nothing_changes(self):
        out = ask(self.svc, "VM 업타임 적은 순")
        self.assertNotIn("표는 요청한 정렬 순서", out["headline"])
        self.assertNotIn("최근 켜진 VM 순으로 보여줘", out.get("next") or [])

    def test_the_chips_ask_the_uptime_table_in_their_order(self):
        recent = ask(self.svc, "최근 켜진 VM 순으로 보여줘")
        oldest = ask(self.svc, "오래 켜진 VM 순으로 보여줘")
        self.assertEqual((recent["query"], oldest["query"]), ("vm_uptime", "vm_uptime"))
        self.assertIn("가장 최근 켜진 VM bvx-testvm01(", recent["headline"])
        self.assertIn("가장 오래 켜진 VM ", oldest["headline"])
        self.assertEqual(self.first_on(recent), "bvx-testvm01")

    def test_the_line_and_the_chips_never_cost_the_table(self):
        """Review R845-P1: fitted with the chips and the longer line, the cut note that followed took rows and columns
        (page 2 at 1500: 5x6 -> 8x2), and at 1000 the answer went over the cap. Main's answer is the measure."""
        from unittest import mock

        def pages(q, sort, cap, off=False):
            svc = demo_dryrun.build(cap=cap)
            with mock.patch.object(tools_mod, "UPTIME_ORDER_CHIPS", ()) if off else mock.patch.object(tools_mod, "_k51", None, create=True), \
                    mock.patch.object(tools_mod, "uptime_first", (lambda rows: (None, None)) if off else tools_mod.uptime_first):
                out = [ask(svc, q, sort=sort)]
                for _ in range(2):
                    out.append(ask(svc, "나머지 보여줘"))
            return out
        for q, sort, cap in (("가장 오래 켜진 VM 은 뭐야?", "powered_on", 1500), ("가장 오래 켜진 VM 은 뭐야?", "powered_on", 2800),
                             ("VM 업타임 보여줘", "name desc", 1000), ("VM 업타임 보여줘", "guest_restarted desc", 1000),
                             ("지난 7일 동안 재부팅된 VM", "powered_on desc", 2800), ("VM 업타임 짧은 순으로 10개", "name", 1500)):
            with self.subTest(q=q, sort=sort, cap=cap):
                main, head = pages(q, sort, cap, off=True), pages(q, sort, cap)
                for m, h in zip(main, head):
                    # The same rows on every page: a page with more starts the next one elsewhere.
                    self.assertEqual(table_rows(h), table_rows(m))
                    self.assertLessEqual(wire_len(h), max(cap, wire_len(m)))

    def test_a_line_is_rebuilt_only_on_the_first_page_and_only_for_the_newest_or_the_oldest(self):
        """Review R845r2-P1-1/P2-1: "표의 첫 켜진 VM X" named page 1's VM over pages 3 and 4, and a VM page 1 did not show
        when powered-off rows led it. Those keep main's line, which is true of the whole list."""
        from unittest import mock

        def pages(q, sort, cap, off=False):
            svc = demo_dryrun.build(cap=cap)
            patches = (mock.patch.object(tools_mod, "UPTIME_ORDER_CHIPS", ()),
                       mock.patch.object(tools_mod, "uptime_first", lambda rows: (None, None))) if off else ()
            for p in patches:
                p.start()
            try:
                out = [ask(svc, q, sort=sort)] + [ask(svc, "나머지 보여줘") for _ in range(3)]
            finally:
                for p in patches:
                    p.stop()
            return out
        for q, sort, cap in (("VM 업타임 보여줘", "name", 2000), ("VM 업타임 보여줘", "on_for desc", 2800),
                             ("최근 재부팅된 VM 보여줘", "on_for desc", 2000), ("VM 업타임 적은 순", "powered_on desc", 2000)):
            with self.subTest(q=q, sort=sort, cap=cap):
                main, head = pages(q, sort, cap, off=True), pages(q, sort, cap)
                for i, (m, h) in enumerate(zip(main, head)):
                    self.assertNotIn("표의 첫 켜진 VM", h["headline"])
                    if i:
                        self.assertEqual(h["headline"], m["headline"])
                        self.assertEqual(h.get("next"), m.get("next"))

    def test_no_chip_is_the_question_itself(self):
        from vcenter_mcp.tools import UPTIME_ORDER_CHIPS
        for cap in (2800, 4000):
            out = ask(demo_dryrun.build(cap=cap), "가장 오래 켜진 VM 순으로 보여줘", sort="powered_on desc")
            self.assertNotIn(UPTIME_ORDER_CHIPS[1], out.get("next") or [])

    def test_the_label_reads_the_times(self):
        on = [{"powered_on": "2026-11-20 09:00 KST"}, {"powered_on": "2026-11-21 09:00 KST"},
              {"powered_on": "2026-11-19 09:00 KST"}]
        self.assertEqual(tools_mod._uptime_table_label(on), "표의 첫 켜진 VM ")
        self.assertEqual(tools_mod._uptime_table_label(on[1:]), "가장 최근 켜진 VM ")
        self.assertEqual(tools_mod._uptime_table_label(on[2:] + on[:1]), "가장 오래 켜진 VM ")
        self.assertEqual(tools_mod._uptime_table_label(on[:1] * 2), "표의 첫 켜진 VM ")


if __name__ == "__main__":
    unittest.main()
