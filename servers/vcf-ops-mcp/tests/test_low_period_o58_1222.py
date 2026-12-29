"""#956 O-58 의 남은 두 꼴 -- 관리자 결정 12-22.

(a) 예/아니오 꼴 "CPU 낮은 VM 5개 있어?"·"메모리 적게 쓰는 호스트 3대 있어?"·"… 있나요?": 낮은 쪽 순위를 보이고 첫 줄이 물음에
    답한다("있습니다(N개)", 물은 수보다 적으면 그렇다고). 읽지 못한 답(no_data 등)은 그대로 -- 못 읽은 것을 "없습니다" 로 말하지 않는다.
(b) 때 머리 "어제 CPU 낮았던 VM"·"어제 메모리 적게 쓴 호스트 3대": 높은 쪽 과거형("어제 CPU 많이 쓴 VM")이 가는 순위 경로 그대로 --
    그 구간(어제 = KST 0~24시)의 평균으로 오름차순, 머리줄에 구간.
그 전에는 (a) 가 no_match·카탈로그의 이름·상태 목록, (b) 가 "낮은 쪽을 물으신 …" 되묻기였다(#963, #966 r3).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_low_period_o58_1222
"""
import asyncio
import datetime as dt
import time
import unittest

import test_scope_trend as T
from test_smoke import set_clock_kst
from product_mcp.tools import ToolService

KST = dt.timezone(dt.timedelta(hours=9))
# The clock is set, not read: "어제" minutes after midnight was headed "지난 24시간", and this file failed in that hour only (2026-12-23).
AFTERNOON = "2026-12-23T14:00"
TURNS = {"JustAfterMidnight": "2026-12-23T00:20", "AtOne": "2026-12-23T01:00", "OnMonday": "2026-12-21T00:10", "OnNewYearsDay": "2027-01-01T00:10"}


def now_kst():
    return dt.datetime.fromtimestamp(time.time(), KST)


class Clock(unittest.TestCase):
    AT = AFTERNOON

    def setUp(self):
        # Standing still, not running on from there: the head expected is read before the answer, and a minute that turned between them failed it.
        set_clock_kst(self, self.AT)


def lab():
    """test_scope_trend.Lab plus yesterday's series (KST 0-24) and one point today that reverses the order -- a ranking
    by the wrong window, or by the current value, comes out in another order."""
    today0 = int(now_kst().replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
    day = 86_400_000
    lab = T.Lab()
    for rid, (yesterday, today) in {"v1": (10.0, 90.0), "v2": (60.0, 1.0), "v3": (30.0, 50.0), "v7": (80.0, 5.0)}.items():
        lab.series[(rid, "cpu|usage_average")] = ([(today0 - day + i * 3_600_000, yesterday) for i in range(24)]
                                                  + [(today0 + 60_000, today)])
    for rid, (yesterday, today) in {"h1": (70.0, 5.0), "h2": (20.0, 90.0), "h3": (40.0, 40.0)}.items():
        lab.series[(rid, "mem|usage_average")] = ([(today0 - day + i * 3_600_000, yesterday) for i in range(24)]
                                                  + [(today0 + 60_000, today)])
    return lab


def long_lab():
    """Hourly values for 100 days back from now (QA's r1151 opsprobe lab), so every window of the shape holds data."""
    now = int(time.time() * 1000)
    lab = T.Lab()
    for rid, b in {"v1": 10.0, "v2": 60.0, "v3": 30.0, "v7": 80.0}.items():
        lab.series[(rid, "cpu|usage_average")] = [(now - i * 3_600_000, b) for i in range(24 * 100)]
    return lab


def ask(q, the_lab=None):
    return T.ask(T.service(the_lab or lab()), q)


def names(reply):
    rows = [ln for ln in reply.splitlines() if ln.startswith("| ") and not ln.startswith("| 이름")]
    return [r.split(" | ")[0][2:] for r in rows]


def period_label(span, q):
    """The window as _topn_query names it (blanks removed): dates for a window not ending now or a calendar one, else
    "지난 N…". / The window's own label, written out here so a head read as another window fails."""
    a, b = ToolService._kst(span[0])[:16], ToolService._kst(span[1])[:16]
    hours = round((span[1] - span[0]) / 3_600_000)
    if time.time() * 1000 - span[1] > 3_600_000 or "이번" in q or (b.endswith("00:00") and "지난 24" not in q):
        if a.endswith("00:00") and b.endswith("00:00"):
            return a[:10] + "~" + ToolService._kst(span[1] - 1)[:10]
        return (a + "~" + b).replace(" ", "")
    if hours < 1:
        return f"지난{round((span[1] - span[0]) / 60_000)}분"
    if hours <= 48:
        return f"지난{hours}시간"
    return f"지난{round(hours / 24)}일"


def yesterday():
    return (now_kst() - dt.timedelta(days=1)).strftime("%Y-%m-%d")


class TestAPeriodHeadedLowRankingIsTheWindowsAverage(Clock):
    # Checklist forms 3 (particles/endings), 5 (same meaning), 7 (period words), 2 (spacing).
    TAKEN = ("어제 CPU 낮았던 VM", "어제 CPU 사용률 낮은 VM 5개", "어제 CPU 사용률이 낮았던 VM 5개", "어제 CPU를 적게 썼던 VM",
             "어제 CPU 적게 사용했던 VM 5개", "어제 하루 CPU 사용률 낮은 VM", "어제는 CPU 낮은 VM 3개", "어제   CPU 낮았던   VM",
             "어제 VM 중 CPU 사용률 낮은 거 5개", "어제 CPU가 낮았던 가상 머신 5개 보여줘")

    def test_yesterday_low_vms_are_ranked_by_yesterdays_average_ascending(self):
        for q in self.TAKEN:
            with self.subTest(q=q):
                reply = str(ask(q).get("reply"))
                self.assertIn("VM CPU 사용률", reply)
                self.assertIn(f"{yesterday()} ~ {yesterday()} 평균(avg) 하위", reply)
                # yesterday's averages 10 < 30 < 60 < 80 -- today's point (90, 50, 1, 5) would give the reverse
                self.assertEqual(names(reply)[:3], ["ks-ops", "ks-vsp-d229f", "bvx-mcp"][:min(3, len(names(reply)))])

    def test_hosts_by_memory_used_little_yesterday(self):
        reply = str(ask("어제 메모리 적게 쓴 호스트 3대").get("reply"))
        self.assertIn(f"ESXi 호스트 메모리 사용률 {yesterday()} ~ {yesterday()} 평균(avg) 하위 3개", reply)
        self.assertEqual(names(reply), ["esx09.rainbow.lab", "esx10.rainbow.lab", "esx08.rainbow.lab"])

    def test_the_high_side_past_takes_the_same_route_and_window(self):
        # The high-side past was already this route (O-58's first shape); the low side mirrors it.
        high, low = str(ask("어제 CPU 많이 쓴 VM").get("reply")), str(ask("어제 CPU 낮았던 VM").get("reply"))
        self.assertIn(f"{yesterday()} ~ {yesterday()} 평균(avg) 상위", high)
        self.assertEqual(names(high), list(reversed(names(low))))
        self.assertEqual(high.split("평균(avg)")[0], low.split("평균(avg)")[0])

    def test_every_period_head_of_the_shape_is_read_by_the_period_reader(self):
        # An unread head would drop the window and rank current values without a word (checklist form 7).
        svc = T.service(T.Lab())
        for head in ("어제", "오늘", "그제", "그저께", "어제 하루", "어제 오후", "어제 오전", "지난 24시간", "지난 7일", "최근 7일",
                     "지난 3시간 동안", "지난 7일간", "지난주", "지난 주", "이번 주", "지난달", "이번 달", "지난 한 달", "지난 3개월",
                     "지난 2주", "지난 1주일", "어제는", "어제에"):
            q = head + " CPU 사용률 낮은 VM 5개"
            with self.subTest(q=q):
                self.assertTrue(svc._says_low_only(q))
                span = svc._parse_time_range(q)
                self.assertIsNotNone(span)
                # #1151 QA F4: not only read -- the window read is the one the answer names (and averages over).
                reply = str(ask(q, long_lab()).get("reply")).replace(" ", "")
                self.assertIn("평균(avg)", reply)
                self.assertNotIn("현재(current)", reply)
                self.assertIn(period_label(span, q), reply)
        # Heads outside the closed list keep main's reading (the ask-back or main's route), not a current-value table.
        for q in ("지난 주말 CPU 사용률 낮은 VM 5개", "어제부터 CPU 사용률 낮은 VM 5개", "어젯밤 CPU 사용률 낮은 VM 5개",
                  "어제 오후 3시 CPU 사용률 낮은 VM 5개", "내일 CPU 사용률 낮은 VM 5개", "어제랑 오늘 CPU 사용률 낮은 VM 5개"):
            with self.subTest(q=q):
                self.assertFalse(svc._says_low_only(q))


def biglab(n=40, low=85.0, step=0.3, name="ks-prod-app-was-vm-{:03d}.corp.example.co.kr"):
    """QA's 40-VM lab (r1151 tools/exists.py, exists2.py): long names, every VM busy from `low` up."""
    lab = T.Lab()
    lab.kinds["VirtualMachine"] = [T.res(f"x{i}", name.format(i), "VirtualMachine") for i in range(n)]
    lab.latest["cpu|usage_average"] = {f"x{i}": low + i * step for i in range(n)}
    lab.power = {f"x{i}": "Powered On" for i in range(n)}
    return lab


class TestTheYesNoFormIsAnsweredWithTheRanking(Clock):
    # Checklist forms 3 (endings 있어·있나요·있니·있습니까, particle 가), 4 (the head of the question is existence), 12 (tails).
    # #1151 QA F1·F2 (manager decision): the first line says what the ranking knows -- the N lowest of M, no threshold
    # for 'low', the lowest value -- never "있습니다", and never a count from the table's rows.
    def test_the_first_line_answers_and_the_ranking_follows(self):
        tail = " — '낮다'의 기준값은 없어 순위로 답합니다(가장 낮은 값 1.4%)."
        for q, n, line in (("CPU 낮은 VM 3개 있어?", 3, "값이 가장 낮은 3개입니다(대상 4개 중)" + tail),
                           ("CPU 사용률 낮은 VM 3개 있나요?", 3, "값이 가장 낮은 3개입니다(대상 4개 중)" + tail),
                           ("CPU 적게 쓰는 VM 2개 있니?", 2, "값이 가장 낮은 2개입니다(대상 4개 중)" + tail),
                           ("CPU 사용률 낮은 VM 3개가 있습니까?", 3, "값이 가장 낮은 3개입니다(대상 4개 중)" + tail),
                           # the lab holds four VMs with a value: more asked than there are is said
                           ("CPU 낮은 VM 5개 있어?", 4, "값이 가장 낮은 4개입니다(대상 4개 중) — 대상이 4개뿐이라 4개입니다" + tail),
                           # no count asked: the default is said
                           ("CPU 낮은 VM 있어?", 4, "값이 가장 낮은 4개입니다(대상 4개 중, 물은 수가 없어 기본 5개)" + tail)):
            with self.subTest(q=q):
                out = ask(q, T.Lab())
                reply = str(out.get("reply"))
                self.assertEqual(reply.splitlines()[0], line)
                self.assertNotIn("있습니다", reply)
                self.assertIn("VM CPU 사용률 현재(current) 하위", reply.splitlines()[1])
                self.assertEqual(names(reply), ["bvx-mcp", "ks-vsp-d229f", "ks-ops", "prod-db"][:n])

    def test_every_vm_busy_is_still_only_the_lowest(self):
        # QA F1: with every VM at 85-97 % the answer was "있습니다(5개)".
        reply = str(ask("CPU 낮은 VM 5개 있어?", biglab()).get("reply"))
        self.assertEqual(reply.splitlines()[0], "값이 가장 낮은 5개입니다(대상 40개 중) — '낮다'의 기준값은 없어 순위로 답합니다"
                                                "(가장 낮은 값 85.0%).")

    def test_a_table_cut_by_the_cap_says_what_it_shows(self):
        # QA F1: "CPU 사용률 낮은 VM 20개 있어?" at cap 1500 said "값이 있는 대상이 16개" of 40.
        out = T.ask(T.service(biglab(low=2.0), cap=1500), "CPU 사용률 낮은 VM 20개 있어?")
        first = out["reply"].splitlines()[0]
        shown = len(names(out["reply"]))
        self.assertLess(shown, 20)
        self.assertEqual(first, f"값이 가장 낮은 20개입니다(대상 40개 중) — 표시 {shown}개(응답 길이 상한) — '낮다'의 기준값은 없어 "
                                "순위로 답합니다(가장 낮은 값 2.0%).")

    def test_the_first_line_fits_under_every_cap(self):
        # QA F2: the line was put on after the table was fitted (1545 > 1500). It is fitted with the table now.
        from product_mcp.tools import wire_len
        for cap in (600, 800, 1000, 1200, 1500, 2000, 2800):
            for q in ("CPU 낮은 VM 있어?", "CPU 낮은 VM 5개 있어?", "CPU 사용률 낮은 VM 20개 있어?", "CPU 사용률 낮은 VM 15개 있나요?"):
                for lab in (biglab(), biglab(low=2.0)):
                    with self.subTest(cap=cap, q=q):
                        out = T.ask(T.service(lab, cap=cap), q)
                        self.assertLessEqual(wire_len(out), cap)
                        self.assertTrue(out["reply"].startswith("값이 가장 낮은 "), out["reply"][:80])

    def test_a_period_in_months_is_no_count(self):
        # QA F3 (corpus 109·147·148): "지난 3개월" was read as "3개" asked, and "fewer than asked" followed.
        for q in ("지난 3개월 CPU 사용률 낮은 VM 있어?", "최근 2개월 CPU 낮은 VM 있어?", "지난 6개월 CPU 사용률 낮은 VM 있나요?"):
            with self.subTest(q=q):
                first = str(ask(q).get("reply")).splitlines()[0]
                self.assertTrue(first.startswith("값이 가장 낮은 4개입니다(대상 4개 중, 물은 수가 없어 기본 5개) — "), first)
        first = str(ask("지난 3개월 CPU 사용률 낮은 VM 3개 있어?").get("reply")).splitlines()[0]
        self.assertTrue(first.startswith("값이 가장 낮은 3개입니다(대상 4개 중) — "), first)

    def test_with_a_period_head_too(self):
        reply = str(ask("어제 CPU 사용률 낮은 VM 2개 있어?").get("reply"))
        self.assertEqual(reply.splitlines()[0], "값이 가장 낮은 2개입니다(대상 4개 중) — '낮다'의 기준값은 없어 순위로 답합니다"
                                                "(가장 낮은 값 10.0%).")
        self.assertIn(f"{yesterday()} ~ {yesterday()} 평균(avg) 하위 2개", reply)
        self.assertEqual(names(reply), ["ks-ops", "ks-vsp-d229f"])
        reply = str(ask("어제 메모리 적게 쓰는 호스트 3대 있어?").get("reply"))
        self.assertTrue(reply.splitlines()[0].startswith("값이 가장 낮은 3개입니다(대상 3개 중)"))
        self.assertEqual(names(reply)[0], "esx09.rainbow.lab")

    def test_a_read_that_failed_is_not_answered(self):
        # T.Lab has no host memory: the read fails and the failure goes out as it is.
        out = ask("메모리 적게 쓰는 호스트 3대 있어?", T.Lab())
        self.assertEqual(out.get("error"), "no_data")
        self.assertNotIn("값이 가장 낮은", str(out))

    def test_outside_the_shape_keeps_mains_reading(self):
        svc = T.service(T.Lab())
        # Checklist forms 1 (negation), 6 (configured memory), 12 (two clauses, tails), 13 (a complaint), 14 (a condition),
        # 8 (a scope name: still asked back, not the yes/no answer).
        for q in ("CPU 사용률 낮은 VM 5개 있었어?", "CPU 사용률 낮은 VM 5개 있어? 왜?", "CPU 사용률 낮은 VM 있어서 느려?",
                  "CPU 사용률 낮은 VM 5개 없어?", "CPU 사용률 낮은 VM 5개 있으면 꺼도 돼?", "CPU 사용률 낮은 VM 5개 있어야 해",
                  "메모리 낮은 VM 5개 있어?", "메모리 적은 VM 5개 있어?", "CPU 적은 VM 5개 있어?", "CPU 낮은 VM 5개 memory",
                  "CPU 사용률 낮은 VM 5개 있다", "CPU 사용률 낮은 VM 말고 높은 VM 5개 있어?",
                  "ks-mgmt-cl01 클러스터에서 CPU 사용률 낮은 VM 5개 있어?", "vCPU 낮은 VM 5개 있어?"):
            with self.subTest(q=q):
                self.assertIsNone(svc._low_exists_asked(q))
                self.assertFalse(svc._says_low_only(q))
        self.assertEqual(svc._low_exists_asked("CPU 낮은 VM 5개 있어?"), ("cpu 낮은 vm 5개 ?", True))
        self.assertEqual(svc._low_exists_asked("CPU 낮은 VM top 3 있어?"), ("cpu 낮은 vm top 3 ?", True))
        self.assertEqual(svc._low_exists_asked("지난 3개월 CPU 낮은 VM 있어?"), ("지난 3개월 cpu 낮은 vm ?", False))


class TestAHeadedYesNoIsAskedBack(Clock):
    """main answered "ks-mgmt-cl01 클러스터에서 CPU 사용률 낮은 VM 5개 있어?" with the top -- the opposite of what was asked
    (rule 1). The ask-back shape (_LOW_SAID) takes the same yes/no tail as _LOW_ONLY, so it goes to #963's ask-back."""

    def test_a_cluster_or_host_head_with_the_yes_no_tail_is_asked_back(self):
        for q in ("ks-mgmt-cl01 클러스터에서 CPU 사용률 낮은 VM 5개 있어?", "esx08 호스트에서 CPU 사용률 낮은 VM 5개 있나요?",
                  "ks-mgmt-cl01 클러스터에서 메모리 적게 쓰는 VM 5개 있어?", "어제 ks-mgmt-cl01 클러스터에서 CPU 사용률 낮은 VM 5개 있어?",
                  "ks-mgmt-cl01 클러스터에서 CPU 사용률 낮은 VM 3개가 있습니까?"):
            with self.subTest(q=q):
                out = ask(q, T.Lab())
                self.assertEqual(out.get("error"), "no_match")
                self.assertIn("낮은 쪽을 물으신", out["suggested_reply"])
                self.assertNotIn("상위", str(out))

    def test_the_neighbours(self):
        # Without the tail: that cluster's bottom, as the high side ranks its top (12-24, #956 O-58; asked back before). The high side, and a tail outside the list (the past "있었어"), keep
        # main's table. A bare yes/no is the ranking with its first line.
        out = ask("ks-mgmt-cl01 클러스터에서 CPU 사용률 낮은 VM 5개", T.Lab())
        self.assertRegex(out["reply"], r"^ks-mgmt-cl01 의 VM .*하위")
        self.assertIn("상위", str(ask("ks-mgmt-cl01 클러스터에서 CPU 사용률 높은 VM 5개 있어?", T.Lab()).get("reply")))
        self.assertIn("상위", str(ask("ks-mgmt-cl01 클러스터에서 CPU 사용률 낮은 VM 5개 있었어?", T.Lab()).get("reply")))
        self.assertTrue(str(ask("CPU 낮은 VM 3개 있어?", T.Lab()).get("reply")).startswith("값이 가장 낮은 3개입니다(대상 4개 중) — "))


class TestThePresentFormIsReadOnlyInTheShape(Clock):
    def test_the_canonical_sentence(self):
        svc = T.service(T.Lab())
        for q, want in (("어제 CPU 낮았던 VM", "어제 cpu 사용률 낮은 vm"), ("CPU 낮은 VM 5개", "cpu 사용률 낮은 vm 5개"),
                        ("어제 CPU를 적게 썼던 VM", "어제 cpu를 적게 쓴 vm"), ("어제 CPU가 낮았던 VM", "어제 cpu 사용률 낮은 vm"),
                        ("어제 메모리 사용량 적었던 호스트 3대", "어제 메모리 사용량 적은 호스트 3대")):
            self.assertEqual(svc._low_canonical(q), want, q)
        # Not the shape, or nothing to re-read: the sentence goes on untouched (case and names kept).
        for q in ("esx08 CPU 낮았던 시간대", "CPU 낮았던 적 있어?", "ks-mgmt-cl01 클러스터에서 CPU 낮은 VM 5개", "CPU 사용률 낮은 VM 5개",
                  "어제 CPU 사용률 낮은 VM 5개", "CPU 낮은 VM 5개 memory", "Web-01 CPU 낮았던 VM"):
            self.assertEqual(svc._low_canonical(q), q, q)

    def test_the_bare_cpu_ranking_was_the_catalogue_list(self):
        # main: "CPU 낮은 VM 5개" was Operations' name/state list -- the bare CPU word named no metric.
        reply = str(ask("CPU 낮은 VM 5개", T.Lab()).get("reply"))
        self.assertIn("VM CPU 사용률 현재(current) 하위 4개", reply)

    def test_through_ops_top_n(self):
        # ops_top_n hands the sentence straight to _topn_query (no query()): the direction, the window and the yes/no line
        # are read there.
        import test_sweep_943 as W
        fns = W.TestRankingWordsThroughTheTools().tools("scope")
        # metric="cpu usage": a bare metric="cpu" beside "CPU 낮은" is server.py's bare_memory_metric (no_metric on main as
        # well) -- not this change's.
        out = asyncio.run(fns["ops_top_n"](kind="VirtualMachine", metric="cpu usage", request="CPU 낮은 VM 3개 있어?",
                                           sort="usage desc"))
        self.assertTrue(str(out.get("reply")).splitlines()[0].startswith("값이 가장 낮은 3개입니다(대상 4개 중) — "))
        self.assertIn("하위", str(out.get("reply")))


for _name, _at in TURNS.items():
    for _base in (TestAPeriodHeadedLowRankingIsTheWindowsAverage, TestTheYesNoFormIsAnsweredWithTheRanking):
        globals()[_base.__name__ + _name] = type(_base.__name__ + _name, (_base,), {"AT": _at, "__module__": __name__})
del _base


if __name__ == "__main__":
    unittest.main()
