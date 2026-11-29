"""#830 K-13 (#764, after #805): "지원 종료된 ESXi 호스트 있어?" listed every host and said it was not filtered.

That whole sentence (and its few plain forms) is now the host build table with one line first that holds each host's release
against the loaded end-of-support schedule (end of general support; 9.0's ESXi day). The line counts every host the sweep
read, not the page the cap leaves in the table, a host with no version read is "확인 못 함", and the answer stays under the
cap (review R843-1~3). Any other sentence -- a version, a name, a set-aside word -- is main's answer.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_eos_hosts_k13
"""
from __future__ import annotations

import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from test_sweep_1102 import ask                             # noqa: E402
from vcenter_mcp import tools as T                        # noqa: E402

TAKEN = ("지원 종료된 ESXi 호스트 있어?", "지원 종료된 호스트 있어?", "지원이 종료된 호스트 목록 보여줘", "지원 끝난 ESXi 호스트 보여줘",
         "지원 종료된 esxi 호스트 있나요", "지원이 끝난 호스트 알려줘", "지원 종료된 ESXi 호스트들 있어", "지원 종료된ESXi호스트 있어?")
MAINS = ("지원 종료된 ESXi 7 호스트 있어?", "지원 종료된 호스트 말고 정상 호스트", "esx08 지원 종료된 호스트 있어?",
         "지원 종료된 VM 있어?", "지원 종료된 ESXi 호스트 업그레이드 방법", "지원 종료된 ESXi 호스트 몇 대야?",
         "곧 지원 종료되는 호스트 있어?", "지원 종료된 호스트의 꺼진 VM", "인증서 수명 만료된 호스트")


def rows(out):
    data = out.get("data")
    table = data.get("table", "") if isinstance(data, dict) else ""
    return [ln for ln in table.split("\n") if ln.startswith("| ")][1:]      # the header row is not a host


def fleet(spec):
    """A sweep of (name, version) hosts and its vCenter row, as collect_host_builds gives it."""
    async def builds(self):
        rows = [{"name": n, "product": f"VMware ESXi {v} build-1" if v else "", "version": v, "build": "1" if v else "",
                 "connection_state": "connected" if v else "notResponding", "cluster": "cl01"} for n, v in spec]
        rows.append({"_vcenter": True, "name": "vc01", "product": "VMware vCenter Server 8.0.3", "version": "8.0.3",
                     "build": "9", "connection_state": "", "cluster": ""})
        return rows
    return builds


def with_fleet(spec, cap, q="지원 종료된 ESXi 호스트 있어?", then=()):
    real = demo_dryrun.Vim.collect_host_builds
    demo_dryrun.Vim.collect_host_builds = fleet(spec)
    try:
        svc = demo_dryrun.build(cap=cap)
        return [ask(svc, q)] + [ask(svc, f) for f in then]
    finally:
        demo_dryrun.Vim.collect_host_builds = real


class TheLine(unittest.TestCase):

    def test_each_release_is_held_against_the_schedule(self):
        today = datetime.date(2026, 11, 28)
        line = T.eos_hosts_line([("a", "7.0.3"), ("b", "7.0.3"), ("c", "8.0.2"), ("d", "9.1.0"), ("e", "6.0.0"),
                                 ("f", "5.5.0")], today=today)
        self.assertTrue(line.startswith("일반 지원(EoGS)이 끝난 ESXi 호스트 3대(ESXi 호스트 6대 기준"), line)
        self.assertIn("끝남: ESXi 6.0 ×1(2020-03-12 종료: e), ESXi 7.0 ×2(2025-10-02 종료: a, b)", line)
        self.assertIn("일정 표에 없음: ESXi 5.5 ×1: f", line)
        self.assertIn("지원 중: ESXi 8.0 ×1(2027-10-11 까지), ESXi 9.1 ×1(2028-08-12 까지)", line)

    def test_nine_zero_is_held_against_its_esxi_day(self):
        # Review R843-4: the line said "9.x 일정은 적재된 표에서 확인되지 않음" under a schedule that gives the days.
        line = T.eos_hosts_line(["9.0.0", "9.1.0"], today=datetime.date(2026, 11, 28))
        self.assertTrue(line.startswith("일반 지원(EoGS)이 끝난 ESXi 호스트는 없습니다("), line)
        self.assertIn("ESXi 9.0 ×1(2027-11-12 까지)", line)
        self.assertIn("끝남: ESXi 9.0", T.eos_hosts_line(["9.0.0"], today=datetime.date(2027, 11, 13)))

    def test_a_version_not_read_is_counted_and_never_none(self):
        # Review R843-1: an empty version cell was dropped and the line said "없습니다" over that host.
        line = T.eos_hosts_line([("esx01", "8.0.3"), ("esx02", "")], today=datetime.date(2026, 11, 28))
        self.assertTrue(line.startswith("일반 지원이 끝난 것으로 확인된 ESXi 호스트는 없습니다 — 다만"), line)
        self.assertIn("확인 못 함: 버전 읽지 못함 ×1: esx02", line)
        self.assertIn("ESXi 호스트 2대 기준", line)

    def test_hosts_not_read_at_all_are_no_none(self):
        line = T.eos_hosts_line(["8.0.3"], unseen=9, today=datetime.date(2026, 11, 28))
        self.assertTrue(line.startswith("일반 지원이 끝난 것으로 확인된 ESXi 호스트는 없습니다 — 다만"), line)
        self.assertIn("나머지 9대는 확인하지 못함", line)

    def test_the_date_decides(self):
        self.assertIn("끝남: ESXi 8.0", T.eos_hosts_line(["8.0.1"], today=datetime.date(2027, 10, 12)))
        self.assertIn("지원 중: ESXi 8.0", T.eos_hosts_line(["8.0.1"], today=datetime.date(2027, 10, 11)))

    def test_many_names_are_cut_and_the_line_keeps_its_room(self):
        hosts = [(f"ks-vcf-wld01-esx-host-{i:03d}.rainbow.lab", "7.0.3") for i in range(60)]
        line = T.eos_hosts_line(hosts, today=datetime.date(2026, 11, 28))
        self.assertIn("외 56대", line)
        self.assertLessEqual(len(line), T.EOS_LINE_ROOM)


class TheWholeFleet(unittest.TestCase):

    def test_a_cut_table_still_counts_every_host(self):
        # Review R843-2: 30 hosts, the last ten 7.0, cap 1000 -- the line said "없습니다(표에 보인 호스트 9대 기준)".
        spec = [(f"esx{i:02d}.lab.local", "8.0.3" if i <= 20 else "7.0.3") for i in range(1, 31)]
        for cap in (1000, 1500, 2800):
            with self.subTest(cap=cap):
                out = with_fleet(spec, cap)[0]
                self.assertTrue(out["headline"].startswith("일반 지원(EoGS)이 끝난 ESXi 호스트 10대(ESXi 호스트 30대 기준"),
                                out["headline"])
                self.assertIn("ESXi 7.0 ×10", out["headline"])
                self.assertLessEqual(T.wire_len(out), cap)

    def test_an_unread_version_is_said_in_the_answer(self):
        out = with_fleet([("esx01", "8.0.3"), ("esx02", "")], 2800)[0]
        self.assertIn("확인 못 함: 버전 읽지 못함 ×1: esx02", out["headline"])
        self.assertNotIn("일반 지원(EoGS)이 끝난 ESXi 호스트는 없습니다", out["headline"])

    def test_the_answer_stays_under_every_cap(self):
        # Review R843-3: 1123 of 1000 for six mixed hosts, 717 of 600 for the demo.
        mixed = [("esx01", "6.0.0"), ("esx02", "6.5.0"), ("esx03", ""), ("esx04", "7.0.3"), ("esx05", "8.0.3"),
                 ("esx06", "9.0.0"), ("esx07", "5.5.0"), ("esx08", "6.7.0")]
        for cap in (600, 800, 1000, 1500, 2800):
            for spec in (mixed, [(f"esx{i:02d}", "7.0.3") for i in range(60)]):
                with self.subTest(cap=cap, hosts=len(spec)):
                    out = with_fleet(spec, cap)[0]
                    self.assertLessEqual(T.wire_len(out), cap)
                    self.assertTrue(out["headline"].startswith("일반 지원"), out["headline"])


class SharedState(unittest.TestCase):

    def test_two_overlapping_questions_leave_the_cap_and_each_count_whole(self):
        # Review R843r2-1: the shared config was swapped around an await; two overlapping questions left 2800 at 2340.
        import asyncio
        base = fleet([(f"esx{i:02d}", "8.0.3" if i <= 20 else "7.0.3") for i in range(1, 31)])
        calls = {"n": 0}

        async def slow(self):
            calls["n"] += 1
            await asyncio.sleep(0.01 if calls["n"] == 1 else 0.05)
            return await base(self)

        async def overlap(svc, second):
            first = asyncio.create_task(svc.query(request="지원 종료된 ESXi 호스트 있어?", limit=20))
            await asyncio.sleep(0.001)
            other = asyncio.create_task(svc.query(request=second, limit=20))
            return await asyncio.gather(first, other)

        real = demo_dryrun.Vim.collect_host_builds
        demo_dryrun.Vim.collect_host_builds = slow
        try:
            for second in ("지원 종료된 ESXi 호스트 있어?", "VM 목록 보여줘"):
                with self.subTest(second=second):
                    svc = demo_dryrun.build(cap=2800)
                    calls["n"] = 0
                    first, other = asyncio.run(overlap(svc, second))
                    self.assertEqual(svc.config.max_response_chars, 2800)
                    self.assertIn("ESXi 호스트 30대 기준", first["headline"])
                    if second.startswith("지원"):
                        self.assertIn("ESXi 호스트 30대 기준", other["headline"])
                    self.assertFalse(hasattr(svc, "_eos_hosts") and svc._eos_hosts)
        finally:
            demo_dryrun.Vim.collect_host_builds = real

    def test_the_rest_after_the_answer_continues_the_table_the_user_saw(self):
        spec = [(f"esx{i:02d}.lab.local", "8.0.3" if i <= 20 else "7.0.3") for i in range(1, 31)]
        first, rest = with_fleet(spec, 2800, then=("나머지 보여줘",))
        seen = [r.split("|")[1].strip() for r in rows(first)]
        more = [r.split("|")[1].strip() for r in rows(rest)]
        self.assertTrue(seen and more)
        self.assertEqual(sorted(seen + more), sorted(n for n, _ in spec))

    def test_the_follow_up_memory_is_the_services(self):
        # The inner question runs on a copy of the service; what it records for follow-ups lands on the service itself.
        svc = demo_dryrun.build(cap=2800)
        before = getattr(svc, "_last_question", None)
        ask(svc, "지원 종료된 ESXi 호스트 있어?")
        direct = demo_dryrun.build(cap=2800)
        ask(direct, T.EOS_HOSTS_TABLE)
        self.assertIsNotNone(getattr(svc, "_last_question", None))
        self.assertIsNot(getattr(svc, "_last_question", None), before)
        self.assertEqual(getattr(svc, "_last_question")[0], getattr(direct, "_last_question")[0])    # (question, time)

    def test_a_table_is_shown_at_the_usual_caps(self):
        # Review R843r2-4 (M2): without the lowered inner cap the table went at 1000 and 1500 and the tests stayed green.
        spec = [(f"esx{i:02d}.lab.local", "8.0.3" if i <= 20 else "7.0.3") for i in range(1, 31)]
        for cap in (1000, 1500, 2800):
            with self.subTest(cap=cap):
                self.assertGreaterEqual(len(rows(with_fleet(spec, cap)[0])), 1)

    def test_a_cut_table_from_another_path_says_the_rest_was_not_read(self):
        # R843r2-4 (M4): no capture, a table of 2 of 30 rows -- "나머지 28대는 확인하지 못함", never "없습니다".
        svc = demo_dryrun.build(cap=2800)
        out = {"ok": True, "headline": "전체 30대 중 2대를 표시합니다.",
               "data": {"_format": "markdown", "_note": "2 of 30 rows; paste `table` as-is.",
                        "table": "| name | version |\n|---|---|\n| esx01 | 8.0.3 |\n| esx02 | 8.0.3 |"}}
        got = svc._with_eos_hosts_line(out, None)
        self.assertIn("나머지 28대는 확인하지 못함", got["headline"])
        self.assertFalse(got["headline"].startswith("일반 지원(EoGS)이 끝난 ESXi 호스트는 없습니다"))

    def test_no_schedule_pointer_without_the_schedule(self):
        # R843r2-4 (M8): the demo has no lifecycle notices loaded.
        out = ask(demo_dryrun.build(cap=2800), "지원 종료된 ESXi 호스트 있어?")
        self.assertNotIn("일정 출처", out["headline"])

    def test_a_dropped_table_has_no_showing_and_the_smallest_cap_holds_seven_releases(self):
        # R843r2-2 and R843r2-3: "showing 1 of 40" under "there is no table"; 606 of 600 with seven releases.
        spec = [(f"esx{i:02d}", v) for i, v in enumerate(["6.0.0", "6.5.0", "6.7.0", "7.0.3", "8.0.3", "9.0.0", "9.1.0",
                                                         "5.5.0", ""] * 5)]
        for cap in (600, 800):
            with self.subTest(cap=cap):
                out = with_fleet(spec, cap)[0]
                self.assertLessEqual(T.wire_len(out), cap)
                if not out.get("data"):
                    self.assertNotIn("showing", out)
                    self.assertNotIn("truncated", out)


class TheSentence(unittest.TestCase):

    def test_the_whole_sentence_is_the_build_table_with_the_line(self):
        for q in TAKEN:
            with self.subTest(q=q):
                self.assertTrue(T.asks_eos_hosts(q))
                for cap in (600, 800, 1000, 2800):
                    out = ask(demo_dryrun.build(cap=cap), q)
                    self.assertEqual(out["query"], "host_builds")
                    self.assertTrue(out["headline"].startswith("일반 지원(EoGS)이 끝난 ESXi 호스트는 없습니다(ESXi 호스트 4대 기준"),
                                    out["headline"])
                    self.assertIn("지원 중: ESXi 9.1 ×4(2028-08-12 까지)", out["headline"])
                    if cap >= 1000:
                        self.assertEqual(len(rows(out)), 4)
                    self.assertLessEqual(T.wire_len(out), cap)

    def test_every_other_sentence_is_mains(self):
        for q in MAINS:
            with self.subTest(q=q):
                self.assertFalse(T.asks_eos_hosts(q))
                got = ask(demo_dryrun.build(cap=2800), q)
                real = T.asks_eos_hosts
                T.asks_eos_hosts = lambda request: False
                try:
                    want = ask(demo_dryrun.build(cap=2800), q)
                finally:
                    T.asks_eos_hosts = real
                self.assertEqual((got.get("query"), got.get("headline"), rows(got)),
                                 (want.get("query"), want.get("headline"), rows(want)))

    def test_a_name_argument_is_mains(self):
        # Review R843-6: the demo is 9.1 only, so "EoGS" was never in the line -- a fleet with a 7.0 host says it.
        spec = [("esx08.lab", "7.0.3"), ("esx09.lab", "8.0.3")]
        self.assertIn("EoGS", with_fleet(spec, 2800)[0]["headline"])
        real = demo_dryrun.Vim.collect_host_builds
        demo_dryrun.Vim.collect_host_builds = fleet(spec)
        try:
            got = ask(demo_dryrun.build(cap=2800), "지원 종료된 ESXi 호스트 있어?", name="esx08")
        finally:
            demo_dryrun.Vim.collect_host_builds = real
        self.assertNotIn("EoGS", str(got.get("headline")))


if __name__ == "__main__":
    unittest.main()
