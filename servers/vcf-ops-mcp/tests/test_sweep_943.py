"""#943 (B, 158 sweep 12-07): small Ops answers that were quietly not the one asked for."""
import json
import unittest

import test_scope_trend as T


def first(q):
    out = T.ask(T.service(T.Lab()), q)
    return str(out.get("reply") or ""), json.dumps(out, ensure_ascii=False)


class TestRankingWordsOf943(unittest.TestCase):
    def test_the_past_tense_is_left_as_main_reads_it(self):
        # #952 r5·r6: the past tense in the metric table beat the other metric a sentence asked ("CPU 많이 쓴 VM 메모리
        # 사용률 top 5" -> CPU, "... storage usage top 5" -> CPU). It was taken out of this change; these keep it out.
        svc = T.service(T.Lab())
        self.assertFalse([w for w in svc._STAT_KEYS if "많이" in w and ("쓴" in w or "썼" in w)])
        self.assertFalse(svc._asks_high_usage("CPU 많이 쓴 VM"))
        self.assertEqual(svc._detect_stat_key("CPU 많이 쓴 VM 메모리 사용률 top 5"), "mem|usage_average")
        self.assertNotEqual(svc._detect_stat_key("CPU 많이 쓴 VM storage usage top 5"), "cpu|capacity_usagepct_average")

    def test_a_ranking_said_in_the_past_tense_is_the_same_ranking_956(self):
        # #956 O-58 (#943 item 1): "CPU 많이 쓴 VM 상위 5개" fell to the catalogue's current-value table.
        # Re-read in the present form only after the rank route left it; the metric table stays as pinned above.
        for q in ("CPU 많이 쓴 VM 상위 5개", "CPU 많이 썼던 VM top 5", "CPU 많이 쓴 VM", "CPU를 많이 사용한 VM 5개"):
            reply, _ = first(q)
            self.assertIn("VM CPU 사용률 현재(current) 상위", reply, q)
        svc = T.service(T.Lab())
        for past, now in (("지난 24시간 CPU 많이 쓴 VM 상위 5개", "지난 24시간 CPU 많이 쓰는 VM 상위 5개"),
                          ("메모리 많이 쓴 호스트 3대", "메모리 많이 쓰는 호스트 3대"),
                          ("메모리 많이 먹은 VM 3개", "메모리 많이 먹는 VM 3개"),
                          ("CPU 많이 쓴 클러스터", "CPU 많이 쓰는 클러스터")):
            with self.subTest(q=past):
                a, b = T.ask(svc, past), T.ask(svc, now)
                self.assertEqual({k: v for k, v in a.items() if k not in ("used", "detail")},
                                 {k: v for k, v in b.items() if k not in ("used", "detail")})
        # Not the ranking: another metric named stays with that metric; "많이 쓴 적/거" says something else.
        self.assertIsNone(svc._present_heavy("CPU 많이 쓴 적 있는 VM"))
        self.assertIsNone(svc._present_heavy("db-01 CPU 많이 쓴 거 맞아?"))
        # R996 P3-1: the user's count (not the default 5), and a second metric reached this block -- not a CPU ranking.
        self.assertIn("상위 3개", first("CPU 많이 쓴 VM 3개")[0])
        self.assertNotIn("VM CPU 사용률", first("CPU 많이 쓴 VM 들의 메모리는?")[0])
        self.assertEqual(svc._present_heavy("VM 중에 CPU 많이 쓴 거 5개"), "VM 중에 CPU 많이 쓰는 거 5개")   # R996 P3-2
        # R996 P2-1: an allow-list -- with the shape's words out nothing may be left; the rest keeps main's route.
        taken = ("CPU 많이 쓴 VM 상위 5개", "지난 24시간 CPU 많이 쓴 VM 상위 5개", "메모리 많이 쓴 호스트 3대", "CPU 많이 쓴 VM",
                 "CPU를 많이 사용한 VM 5개", "어제 CPU 많이 쓴 호스트", "메모리 많이 먹은 VM 3개", "VM 중에 CPU 많이 쓴 거 5개",
                 "CPU 많이 쓴 거 3개 보여줘", "ks-mgmt-cl01 에서 CPU 많이 쓴 VM top 5 알려줘", "지난주 CPU 가장 많이 쓴 VM 5개",
                 "CPU 많이 쓴 순으로 VM 5개", "최근 7일 동안 CPU 많이 쓴 VM 목록 좀", "CPU 많이 쓴 VM들 알려줘",
                 # R996b P3: common endings and times; one kind family said twice ("ESXi 호스트")
                 "이번주 CPU 많이 썼던 호스트 알려줄래?", "어제 하루 CPU 많이 쓴 VM", "CPU 많이 쓴 VM 상위 5개 보여줄래?",
                 "지난 한 달 CPU 많이 쓴 VM", "CPU 많이 쓴 VM 5개 표로", "ESXi 호스트 중 CPU 많이 쓴 거 3개")
        left = ("CPU 많이 쓴 VM 의 vMotion 이력", "CPU 많이 쓴 VM 이 있다면 원인", "메모리 많이 쓴 VM 의 vSAN 정책",
                "CPU 많이 쓴 VM 말고 나머지", "CPU 많이 쓴 VM 꺼도 돼?", "CPU 많이 쓴 VM 을 다른 호스트로 옮기려면?",
                "CPU 많이 쓴 VM 때문에 호스트 CPU 경합", "CPU 많이 쓴 VM 의 CPU Ready", "CPU 많이 쓴 VM 의 라이트사이징",
                "CPU 많이 쓴 VM 의 로그", "CPU 많이 쓴 VM 이 어느 호스트에 있어?", "CPU 많이 쓴 VM 비교 지난달",
                "지난주 CPU 많이 쓴 VM 이번주는?", "db-01 은 CPU 많이 쓴 VM 이야?", "CPU 많이 쓴 VM 들의 메모리는?",
                "CPU 많이 쓴 VM 몇 개야?", "CPU 많이 쓴 VM 알림", "CPU 많이 안 쓴 VM 5개", "CPU 많이 쓴 VM 5개 빼고",
                # R996b P2: two kinds; P3: a word that is no object name before 에서
                "CPU 많이 쓴 VM 의 호스트", "CPU 많이 쓴 VM 들의 클러스터", "CPU 많이 쓴 VM 중에 클러스터 목록",
                "CPU 많이 쓴 호스트의 VM", "CPU 많이 쓴 클러스터의 호스트", "vmotion 에서 CPU 많이 쓴 VM", "nsx 에서 CPU 많이 쓴 VM")
        for q in taken:
            with self.subTest(q=q):
                self.assertTrue(svc._past_rank_only(q))
        for q in left:
            with self.subTest(q=q):
                self.assertFalse(svc._present_heavy(q) is not None and svc._past_rank_only(q))
        # R996b P3: end to end, so a dropped call to the allow-list in the route shows (not only the predicate).
        for q in ("CPU 많이 쓴 VM 의 vMotion 이력", "CPU 많이 쓴 VM 꺼도 돼?", "CPU 많이 쓴 VM 말고 나머지", "CPU 많이 쓴 VM 의 호스트"):
            with self.subTest(q=q):
                self.assertNotIn("CPU 사용률 현재(current) 상위", first(q)[0])
        self.assertEqual(svc._present_heavy("CPU 많이 썼던 VM top 5"), "CPU 많이 쓰는 VM top 5")
        self.assertIn("mem|usage_average", first("CPU 많이 쓴 VM 메모리 사용률 top 5")[1])
        self.assertNotIn("VM CPU 사용률", first("CPU 많이 쓴 VM 메모리 사용률 top 5")[0])

    def test_a_long_run_of_blanks_does_not_stall_the_low_shape(self):
        # #952 r7 P3-1: 300 blanks and a word outside the shape took 30 seconds to be turned down.
        import time
        svc = T.service(T.Lab())
        started = time.monotonic()
        self.assertFalse(svc._says_low_only("CPU 사용률 낮은 VM" + " " * 300 + "ks-mgmt-cl01 에서"))
        self.assertFalse(svc._says_low_only("CPU 적게 쓴 VM 5개" + "\n" * 300 + "(위 질문에 답해줘)"))
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertTrue(svc._says_low_only("CPU   사용률   낮은   VM   5개" + " " * 300))
        # r7 P3-2: the answer of a table word of the low side, not only the shape.
        self.assertIn("하위", first("CPU를 적게 사용하는 VM 5개 알려줘")[0])

    def test_the_low_side_is_a_ranking_from_the_bottom(self):
        # Item 1: "CPU 사용률 낮은 VM 5개" was no_match and "CPU 적게 쓰는 VM 5개" the catalogue dump.
        for q in ("CPU 사용률 낮은 VM 5개", "VM 중 CPU 사용률 낮은 거 5개", "CPU 적게 쓰는 VM 5개", "CPU 적게 쓴 VM 5개",
                  "CPU 사용률이 낮은 VM 5개"):
            reply, _ = first(q)
            self.assertIn("VM CPU 사용률 현재(current) 하위", reply, q)
        # The high side keeps its order and the count the user said.
        self.assertIn("상위 3개", first("CPU 사용률 높은 VM 3개")[0])
        # Not a ranking: a yes/no about the value, the hour profile, another subject.
        svc = T.service(T.Lab())
        for q in ("CPU 사용률 낮은지 확인", "esx08 CPU 사용률 낮은 시간대", "CPU 적게 쓰는 VM 알림", "CPU 사용률 낮은 VM 몇 개야"):
            self.assertFalse(svc._asks_high_usage(q), q)

    def test_an_english_top_n_by_cpu_or_memory_names_its_metric(self):
        # Item 2: "top 5 vms by memory" was a resource list with no `reply` -- nothing on the screen.
        svc = T.service(T.Lab())
        self.assertEqual(svc._detect_stat_key("top 5 vms by memory"), "mem|usage_average")
        self.assertEqual(svc._detect_stat_key("top 5 vms by cpu"), "cpu|capacity_usagepct_average")
        self.assertEqual(svc._detect_stat_key("top 3 hosts by cpu ready"), "cpu|readyPct")
        self.assertIn("VM CPU 사용률 현재(current) 상위", first("top 5 vms by cpu")[0])
        self.assertIn("하위", first("bottom 5 vms by cpu")[0])

    def test_by_cpu_and_by_memory_are_read_only_as_a_whole_ranking_sentence(self):
        # #952 r1 P1-1·P1-2: as table words they matched inside "standby member" and before any tail ("by cpu count",
        # "by memory reservation") -- another subject became a usage ranking or a usage series.
        svc = T.service(T.Lab())
        usage = ("mem|usage_average", "cpu|capacity_usagepct_average")
        for q in ("standby member 상태", "uplink standby member", "standby members", "sorted by member count",
                  "alarms triggered by memory", "VMs affected by memory ballooning", "vms grouped by cpu model",
                  "top 5 vms by cpu count", "top 5 hosts by cpu cores", "top 5 hosts by memory capacity",
                  "top 5 vms by memory size", "top 5 vms by memory reservation", "top 5 vms by cpu wait",
                  "top 5 vms by cpu and memory", "vm count by memory size"):
            self.assertFalse(svc._EN_RANK_BY.fullmatch(q.lower()), q)
        for q in ("standby member 상태", "uplink standby member", "sorted by member count", "top 5 vms by cpu count",
                  "top 5 hosts by cpu cores", "vms grouped by cpu model"):
            self.assertNotIn(svc._detect_stat_key(q), usage, q)
        for q, key in (("top 5 vms by memory", "mem|usage_average"), ("Top 10 hosts by CPU usage", "cpu|capacity_usagepct_average"),
                       ("show me the top 3 clusters by cpu?", "cpu|capacity_usagepct_average"),
                       ("bottom 5 vms by mem", "mem|usage_average")):
            self.assertEqual(svc._detect_stat_key(q), key, q)

    def test_top_and_rank_words_say_no_direction_when_the_low_side_is_said(self):
        # #952 r1 P1-3: "CPU 적게 쓰는 VM top 5" was the five using the most.
        for q in ("CPU 적게 쓰는 VM top 5", "CPU 적게 쓰는 VM 상위 5개", "CPU 적게 쓴 VM 순위", "CPU 사용률 낮은 VM top 3"):
            self.assertIn("하위", first(q)[0], q)
        svc = T.service(T.Lab())
        self.assertEqual(svc._ranking_count("CPU 사용률 높은 VM top 3"), (3, True))
        self.assertEqual(svc._ranking_count("CPU 사용률 가장 낮은 VM 3개"), (3, False))

    def test_both_directions_or_a_turned_down_one_are_left_as_main_reads_them(self):
        # #952 r1 P2-1·P2-2: "낮은 VM 말고 높은 VM 3개" was the bottom three; a bare "메모리 적은 VM" may be configured memory.
        svc = T.service(T.Lab())
        for q in ("CPU 사용률 낮은 VM 말고 높은 VM 3개", "CPU 사용률 낮은 VM 5개 높은 VM 5개", "메모리 적은 VM", "메모리 적은 호스트",
                  "메모리가 낮은 VM"):
            self.assertFalse(svc._says_low_only(q), q)
        self.assertNotIn("하위", first("CPU 사용률 낮은 VM 말고 높은 VM 3개")[0])

    def test_the_low_side_with_a_name_argument_and_with_an_exclusion(self):
        # #952 r2 N1: with the cluster as `name` the direction was read elsewhere and the top came out.
        import asyncio
        for q in ("CPU 적게 쓰는 VM top 5", "CPU 적게 쓴 VM 순위"):
            out = asyncio.run(T.service(T.Lab()).query(request=q, name="ks-mgmt-cl01"))
            self.assertIn("하위", str(out.get("reply")), q)
        out = asyncio.run(T.service(T.Lab()).query(request="CPU 많이 쓰는 VM top 3", name="ks-mgmt-cl01"))
        self.assertIn("상위", str(out.get("reply")))
        # r2 N2: a low-side sentence not read as the low side alone is not answered with the top (main did not answer).
        svc = T.service(T.Lab())
        for q in ("vCLS 제외하고 CPU 적게 쓰는 VM 5개", "템플릿 빼고 CPU 적게 쓰는 VM 5개", "CPU 적게 쓰는 VM 순위 (템플릿 제외)",
                  "대신 CPU 적게 쓰는 VM 5개", "CPU 적게 쓰는 VM 5개 알려줘 많이 쓰는 건 필요 없어"):
            self.assertFalse(svc._says_low_only(q), q)
            self.assertNotIn("상위", first(q)[0], q)
            self.assertNotIn("하위", first(q)[0], q)
        self.assertIn("상위", first("vCLS 제외하고 CPU 많이 쓰는 VM 5개")[0])
        # r2 N3: ops_top_n appends its `metric` argument to the sentence.
        self.assertEqual(svc._detect_stat_key("top 5 vms by cpu cpu"), "cpu|capacity_usagepct_average")
        self.assertEqual(svc._detect_stat_key("top 10 hosts by mem mem"), "mem|usage_average")
        self.assertNotEqual(svc._detect_stat_key("top 5 vms by cpu memory"), "cpu|capacity_usagepct_average")

    def test_the_low_side_is_read_only_as_a_whole_sentence(self):
        # #952 r3 R3-B: a low word found anywhere made "… 은 봤으니 이제 CPU 사용률 상위 5개 VM" the bottom five (21
        # sentences; main had the top). Three rounds of blocking the opposite words leaked, so the shape is the whole sentence.
        svc = T.service(T.Lab())
        for q in ("CPU 적게 쓰는 VM 은 봤으니 이제 CPU 사용률 상위 5개 VM", "CPU 사용률 낮은 VM 은 됐고 CPU 사용률 상위 5개 VM",
                  "사용률 낮은 VM 말고 CPU 사용률 상위 3개 VM"):
            self.assertFalse(svc._says_low_only(q), q)
            self.assertNotIn("하위", first(q)[0], q)
        self.assertIn("상위", first("CPU 적게 쓰는 VM 은 봤으니 이제 CPU 사용률 상위 5개 VM")[0])
        for q in ("CPU 사용률 낮은 VM 5개", "CPU 사용률이 낮은 VM 5개 보여줘", "VM 중 CPU 사용률 낮은 거 5개", "CPU 적게 쓰는 VM top 5",
                  "메모리 사용률 낮은 호스트 3대", "CPU를 적게 사용하는 VM 5개 알려줘", "CPU 사용률 낮은 VM 5개 cpu"):
            self.assertTrue(svc._says_low_only(q), q)
        for q in ("ks-mgmt-cl01 에서 CPU 적게 쓰는 VM 5개", "CPU 사용률 낮은 VM 5개 알림",
                  "CPU 사용률 낮은 VM 이 왜 느려", "CPU 사용률 낮은 VM 5개와 높은 VM 5개", "CPU 사용률 낮은 VM 5개 memory"):
            self.assertFalse(svc._says_low_only(q), q)
        # Manager decision 12-22 (#956 O-58): a period head is part of the shape now -- the window's average, ascending.
        # It was on the list above until then.
        self.assertTrue(svc._says_low_only("어제 CPU 사용률 낮은 VM 5개"))
        # r3 R3-A: a low word outside the shape is skipped, not the end of the metric -- the sentence keeps main's metric.
        self.assertEqual(svc._detect_stat_key("esx08 cpu 적게 쓰는 시간대 메모리 사용률"), "mem|usage_average")

    def test_english_memory_is_not_the_low_shape_and_a_rank_word_may_be_followed_by_the_ask(self):
        # #952 r4 P1-1: "memory" in the shape with no "memory 사용률" in the metric table answered the bottom by CPU where
        # main had the memory table.
        svc = T.service(T.Lab())
        for q in ("Memory 사용률이 낮은 클러스터", "memory 사용률 낮은 호스트 3대", "memory 사용률 낮은 VM 5개",
                  "VM 중 memory 사용률 낮은 거 3개", "memory 사용량 적은 VM 5개"):
            self.assertFalse(svc._says_low_only(q), q)
            self.assertNotIn("CPU 사용률 현재(current) 하위", first(q)[0], q)
        # The Korean word names its metric, and so do "적은"·"사용량".
        for q, key, n in (("메모리 사용률 낮은 호스트 3대", "mem|usage_average", 3), ("메모리 사용률 적은 VM 5개", "mem|usage_average", 5),
                          ("CPU 사용량이 적은 호스트 2대", None, 2)):
            self.assertTrue(svc._says_low_only(q), q)
            self.assertEqual(svc._ranking_count(q), (n, False), q)
            if key:
                self.assertEqual(svc._detect_stat_key(q), key, q)
        # r4 P3-2: the sentence next to "… VM 순위" was the opposite ranking.
        for q in ("CPU 사용률 낮은 VM 순위", "CPU 사용률 낮은 VM 순위 알려줘", "CPU 사용률 낮은 VM 순위 보여줘",
                  "CPU 사용률 낮은 VM 목록 좀 보여줘"):
            self.assertIn("하위", first(q)[0], q)
        # r4 P3-1: a low word outside the shape is skipped before the other-subject check -- main's own route stays.
        self.assertNotEqual(svc._detect_stat_key("CPU 적게 쓰는 VM 의 메모리 사용률 알림"), None)

    def test_an_english_ranking_with_a_cluster_as_name_is_not_the_clusters_own_series(self):
        # #952 r4 P2-1: "top 5 hosts by memory" with name=<cluster> answered the cluster's own memory series (main: no_match).
        import asyncio
        import test_metric_named_638 as M
        for q in ("top 5 hosts by memory", "top 3 hosts by cpu", "bottom 3 hosts by cpu"):
            out = asyncio.run(M.lab_service(M.MetricLab()).query(request=q, name="ks-mgmt-cl01"))
            self.assertNotIn("기간(period)", str(out.get("reply")), q)


class TestRankingWordsThroughTheTools(unittest.TestCase):
    """#952 r5 F3: the two server.py guards through the tool functions, without the fastmcp Client (its initialize
    fails once test_smoke has run -- test_vmotion_mtu_contract_704, test_sweep_1106._tool)."""

    def tools(self, lab):
        import sys, types
        from product_mcp.config import Config
        fns = {}

        class KeepFns:
            def __init__(self, *a, **k):
                pass

            def tool(self, name=None, description=None, **_):
                def wrap(fn):
                    fns[name or fn.__name__] = fn
                    return fn
                return wrap
        if lab == "metric":
            import test_metric_named_638 as M
            client = M.MetricLab(); index = M.lab_service(client).index
        else:
            client = T.Lab(); index = T.service(T.Lab()).index
        saved = sys.modules.get("fastmcp")
        mod = types.ModuleType("fastmcp"); mod.FastMCP = KeepFns
        sys.modules["fastmcp"] = mod
        try:
            from product_mcp import server
            server.build_server(Config(api_host="ops", api_user="u", api_password="p", max_response_chars=2800,
                                       lean_tools=True), index, client)
        finally:
            sys.modules.pop("fastmcp", None)
            if saved is not None:
                sys.modules["fastmcp"] = saved
        return fns

    def test_the_models_sort_does_not_beat_a_low_sentence(self):
        import asyncio
        for q in ("CPU 사용률 낮은 VM 5개", "CPU 적게 쓰는 VM 5개"):
            out = asyncio.run(self.tools("scope")["ops_top_n"](kind="VirtualMachine", metric="", request=q, sort="usage desc"))
            self.assertIn("하위", str(out.get("reply")), q)

    def test_ops_get_metric_does_not_answer_a_clusters_series_for_an_english_ranking(self):
        import asyncio
        out = asyncio.run(self.tools("metric")["ops_get_metric"](name="ks-mgmt-cl01", metric="cpu", request="top 3 hosts by cpu"))
        self.assertNotIn("기간(period)", str(out.get("reply")))
        self.assertEqual(out.get("error"), "no_metric")

    def test_the_korean_memory_word_with_a_metric_argument_is_the_bottom_by_memory(self):
        svc = T.service(T.Lab())
        for q in ("메모리 사용률 낮은 호스트 3대 memory", "메모리 사용률 낮은 VM 5개 memory usage", "메모리 사용량이 적은 VM 5개 메모리"):
            self.assertTrue(svc._says_low_only(q), q)
        self.assertFalse(svc._says_low_only("메모리 사용률 낮은 VM 5개 cpu"))


class TestLowSideOutsideTheShapeIsAskedBack(unittest.TestCase):
    """#963 (B, 158 12-08): with a period or a cluster in front the low side was answered with the top."""

    def test_a_low_word_with_a_descending_ranking_is_asked_back(self):
        # Manager decision 12-22 (#956 O-58): the period-headed sentences that stood here ("어제 CPU 사용률 낮은 VM 5개",
        # "지난 7일 메모리 사용률 낮은 VM 3개", "지난 30일 메모리 사용량 적은 클러스터", "어제 CPU 사용률 낮은 VM top 5",
        # "지난 7일 CPU 사용률이 낮은 호스트") are the window's ascending ranking now (test_low_period_o58_1222). A cluster
        # head is still asked back.
        svc = T.service(T.Lab())
        for q in ("어제 CPU 사용률 낮은 VM 5개", "지난 7일 메모리 사용률 낮은 VM 3개", "지난 30일 메모리 사용량 적은 클러스터",
                  "어제 CPU 사용률 낮은 VM top 5", "지난 7일 CPU 사용률이 낮은 호스트"):
            self.assertFalse(svc._ranking_count(q)[1], q)
            self.assertNotIn("낮은 쪽을 물으신", str(T.ask(T.service(T.Lab()), q).get("suggested_reply") or ""), q)
        # 12-24 (#956 O-58): these three were asked back while the same sentence with "높은" ranked that cluster; now they rank it too.
        for q in ("ks-mgmt-cl01 클러스터에서 CPU 사용률 낮은 VM 5개", "esx08 에서 CPU 사용률 낮은 VM top 5"):
            self.assertRegex(first(q)[0], r"^(?:ks-mgmt-cl01|esx08\.rainbow\.lab) 의 VM .*하위", q)
        self.assertNotIn("낮은 쪽을 물으신", str(T.ask(T.service(T.Lab()), "ks-mgmt-cl01 클러스터에서 메모리 사용률 낮은 호스트 3대")))
        # A name that does not narrow, and the shapes the high side does not rank by the same metric, are still asked back.
        for q in ("nosuch-cl77 클러스터에서 CPU 사용률 낮은 VM 5개", "ks-mgmt-cl01 클러스터에서 메모리 적게 쓰는 호스트 3대",
                  "esx08 에서 CPU 적게 쓰는 VM top 5"):
            out = T.ask(T.service(T.Lab()), q)
            self.assertEqual(out.get("error"), "no_match", q)
            said = out["suggested_reply"]
            self.assertIn("하위", said, q)
            self.assertNotIn("no route", said, q)
            self.assertFalse(out.get("reply"), q)

    def test_the_two_sentences_the_ask_back_offers_are_read(self):
        svc = T.service(T.Lab())
        self.assertEqual(svc._ranking_count("어제 CPU 사용률 하위 5개 VM"), (5, False))
        self.assertEqual(svc._ranking_count("메모리 사용률 가장 낮은 호스트 3대"), (3, False))
        self.assertIn("하위", first("ks-mgmt-cl01 클러스터에서 CPU 사용률 가장 낮은 VM 5개")[0])

    def test_what_main_answers_rightly_stays(self):
        svc = T.service(T.Lab())
        # The high side, both sides, the metric asked again with its own rank word, a threshold, a change, an hour profile.
        for q in ("어제 CPU 사용률 높은 VM 5개", "어제 CPU 사용률 낮은 VM 말고 높은 VM 5개",
                  "지난 7일 CPU 사용률 낮은 VM 은 봤으니 이제 CPU 사용률 상위 5개 VM", "지난주 CPU 사용률 5% 미만 VM",
                  "지난 7일 CPU 사용률이 낮아진 VM 5개", "어제 CPU 사용률 낮은지 확인", "지난 7일 esx08 CPU 사용률 낮은 시간대",
                  "CPU 많이 쓰는 VM 5개", "top 5 vms by cpu"):
            self.assertFalse(svc._low_side_unread(q), q)
        self.assertIn("상위", first("ks-mgmt-cl01 클러스터에서 CPU 사용률 높은 VM 5개")[0])
        # The whole-sentence low shape is ascending already and is not asked back.
        self.assertIn("하위", first("CPU 사용률 낮은 VM 5개")[0])
        self.assertEqual(svc._ranking_count("어제 CPU 사용률 가장 낮은 VM 5개"), (5, False))

    def test_a_value_or_state_question_and_a_change_ranking_keep_mains_answer(self):
        # #966 r1 P2-1: "낮은데 / 낮은 편 / 낮은가 / 낮은 이유" ask the value, and main's % table was the answer (20 sentences).
        svc = T.service(T.Lab())
        for q in ("ks-mgmt-cl01 클러스터 CPU 사용률이 낮은데 정상이야?", "클러스터 CPU 사용률이 낮은 편이야?", "클러스터 메모리 사용률이 낮은가?",
                  "호스트 CPU 사용률이 낮은 것 같은데 확인해줘", "esx08 호스트 메모리 사용률이 낮은 이유가 뭐야",
                  "클러스터 CPU 사용률 낮은데 왜 VM 이 느려?", "지난 7일 클러스터 CPU 사용률 낮은 요일"):
            self.assertFalse(svc._low_side_unread(q), q)
        self.assertNotIn("낮은 쪽을 물으신", first("ks-mgmt-cl01 클러스터 CPU 사용률이 낮은데 정상이야?")[1])
        # r1 P2-2: the low part only qualifies; what is ranked is the change or two periods.
        for q in ("평소 CPU 사용률 낮은 VM 중 어제 급증한 VM 5개", "지난 7일 CPU 사용률이 낮은 VM 중 사용률이 증가한 VM",
                  "지난 7일 CPU 사용률이 낮은 호스트 가운데 감소한 호스트", "지난주 대비 이번 주 CPU 사용률 낮은 호스트"):
            self.assertFalse(svc._low_side_unread(q), q)

    def test_each_part_of_the_guard_is_held_by_a_sentence_that_says_the_low_side(self):
        # r1 P3-3: five mutants lived -- the sentences that kept main's answer said no low side at all.
        svc = T.service(T.Lab())
        for q in ("어제 메모리를 적게 쓰는 VM 5개", "지난 7일 CPU 를 적게 사용하는 호스트 3대 cpu 사용률", "어제 CPU 사용률 낮은 호스트 3대"):
            self.assertTrue(svc._low_side_unread(q), q)
        for q in ("어제 CPU 사용률 낮은 VM 중 10% 이하인 VM",                     # another tail
                  "어제 vCPU 많은 VM 중 CPU 사용률 낮은 VM 5개",                   # "많"
                  "yesterday highest cpu, CPU 사용률 낮은 VM 5개", "most used: CPU 사용률 낮은 VM",   # highest / most
                  "어제 CPU 사용률 낮은 VM 은 봤고 메모리 사용률 top 5"):            # the metric again with "top"
            self.assertFalse(svc._low_side_unread(q), q)

    def test_the_ask_back_names_no_lab_object(self):
        # r1 P3-2: the example named a cluster of the lab (as #364 QA F-5).
        # The sentence asked carries a cluster head (a period head is ranked since 12-22); "ks-" must come from the example.
        said = T.ask(T.service(T.Lab()), "esx08 호스트에서 CPU 적게 쓰는 VM 5개")["suggested_reply"]
        self.assertNotIn("ks-", said)
        self.assertEqual(T.service(T.Lab())._ranking_count("메모리 사용률 가장 낮은 호스트 3대"), (3, False))

    def test_the_tail_after_the_kind_word_is_closed(self):
        # #966 r2 P2-A: the same value/state questions in the other word order were still asked back (23 sentences).
        svc = T.service(T.Lab())
        for q in ("CPU 사용률 낮은 클러스터인데 왜 VM 이 느려?", "esx08 은 CPU 사용률 낮은 호스트야?",
                  "ks-mgmt-cl01 은 메모리 사용률이 낮은 클러스터인가", "메모리 사용률이 낮은 클러스터가 정상이야?",
                  "CPU 사용률 낮은 호스트 esx08 지난 7일 CPU 추이", "CPU 사용률 낮은 호스트네임 규칙 알려줘",
                  "어제 CPU 사용률 낮은 VM 말고 top 5", "어제 CPU 사용률 낮은 VM 5개 있었어?"):
            self.assertFalse(svc._low_side_unread(q), q)
        self.assertNotIn("낮은 쪽을 물으신", first("esx08 은 CPU 사용률 낮은 호스트야?")[1])
        # Manager 12-22 (#956 O-58): "… 5개 있어?" stood on the list above; the yes/no tail is in both copies now, so a
        # headed yes/no is asked back instead of main's top table (the period-headed one is ranked before this guard).
        self.assertTrue(svc._low_side_unread("어제 CPU 사용률 낮은 VM 5개 있어?"))
        # Each kind word, each tail and each of the product's own tests is held by a sentence.
        for q in ("어제 CPU 사용률 낮은 가상 머신 5개", "지난 7일 메모리 사용률 낮은 host 3", "어제 CPU 사용률 낮은 cluster",
                  "어제 CPU 사용률 낮은 서버 3대", "지난 7일 디스크 사용량 적은 데이터스토어 3개", "지난 7일 사용량 적은 datastore 목록",
                  "어제 CPU 사용률 낮은 VM top 5", "어제 CPU 사용률 낮은 VM 5개만 좀 보여줘", "어제   CPU 사용률  낮은   VM   5개 ?"):
            self.assertTrue(svc._low_side_unread(q), q)
        self.assertFalse(svc._low_side_unread("어제 10% 이하로 CPU 사용률 낮은 VM 5개"))        # a threshold in the head
        self.assertFalse(svc._low_side_unread("지난 7일 사용률이 줄어든 VM 중 CPU 사용률 낮은 VM 5개"))   # a change in the head

    def test_every_example_in_the_ask_back_is_read_as_the_low_side(self):
        # r2 P3-c: the examples were written out in the test, so changing the answer's own examples stayed green.
        import re
        svc = T.service(T.Lab())
        said = T.ask(svc, "ks-mgmt-cl01 클러스터에서 CPU 적게 쓰는 VM 5개")["suggested_reply"]   # "사용률 낮은" is ranked (12-24)
        examples = re.findall(r'"([^"]+)"', said)
        self.assertEqual(len(examples), 2, said)
        for q in examples:
            self.assertFalse(svc._ranking_count(q)[1], q)
            self.assertFalse(svc._low_side_unread(q), q)


class TestLowSideFollowUp(unittest.TestCase):
    """B on 158 after #966 (12-08): the catalogue path, and an ask-back that fits a question about one object too."""

    def test_cpu_or_memory_used_little_with_a_head_is_asked_back_not_listed(self):
        # Manager decision 12-22 (#956 O-58): "지난 24시간 CPU 적게 쓰는 VM 5개", "지난 7일 CPU를 적게 사용하는 호스트 3대" and
        # "어제 CPU적게쓰는 VM 5개" stood here; a Korean metric word under a period head is the window's ascending ranking
        # now. English "memory" is not in the shape (r4 P1-1) and is still asked back.
        svc = T.service(T.Lab())
        for q in ("지난 24시간 CPU 적게 쓰는 VM 5개", "지난 7일 CPU를 적게 사용하는 호스트 3대", "어제 CPU적게쓰는 VM 5개"):
            self.assertFalse(svc._ranking_count(q)[1], q)
            self.assertNotIn("낮은 쪽을 물으신", str(T.ask(T.service(T.Lab()), q).get("suggested_reply") or ""), q)
        for q in ("ks-mgmt-cl01 CPU 적게 쓰는 VM top 5", "ks-mgmt-cl01 에서 CPU 적게 쓰는 VM 5개", "지난 7일 memory 적게 쓴 VM 3개",
                  # r1 P2-1: Korean "메모리" always reads as a metric, and the first guard left these with the catalogue.
                  "ks-mgmt-cl01 메모리 적게 쓰는 VM 5개", "esx08 에서 메모리 적게 쓰는 VM 5개", "ks-mgmt-cl01 메모리를 적게 쓰는 호스트 3대",
                  "ks-mgmt-cl01 CPU적게쓰는 VM 5개"):
            out = T.ask(T.service(T.Lab()), q)
            self.assertEqual(out.get("error"), "no_match", q)
            self.assertIn("낮은 쪽을 물으신", out["suggested_reply"], q)
            self.assertFalse(out.get("data"), q)

    def test_what_is_not_that_shape_keeps_mains_route(self):
        svc = T.service(T.Lab())
        # No head: the whole-sentence low shape answers the bottom (#952).
        self.assertIn("하위", first("CPU 적게 쓰는 VM 5개")[0])
        # Another subject, a high-side word, another tail, a threshold: not this guard's.
        for q in ("지난 7일 디스크 적게 쓰는 데이터스토어 3개", "지난 7일 전력 적게 쓰는 호스트 3대", "리소스 적게 쓰는 VM 목록",
                  "어제 vCPU 많은 VM 중 CPU 적게 쓰는 VM 5개", "어제 CPU 적게 쓰는 VM 5개 있었어?", "CPU 적게 쓰는 VM 의 스냅샷 크기 top 5",
                  "어제 CPU 적게 쓰는 VM 중 5% 미만인 VM", "vCLS 제외하고 CPU 적게 쓰는 VM 5개 정리해줘",
                  # r1 P3-2: part of another word, and a "적게" of another stretch.
                  "어제 vCPU 적게 쓰는 VM 5개", "vm-cpu 적게 쓰는 VM 5개", "어제 GPU 적게 쓰는 VM 5개",
                  "CPU 적게 쓰는 VM 말고 디스크 적게 쓰는 데이터스토어 3개", "CPU 적게 받은 VM 중 전력 적게 쓰는 호스트 3대"):
            self.assertFalse(svc._little_used_unread(q), q)
        # Through the tool, not only the judgment: the answer is not this ask-back.
        for q in ("어제 vCPU 적게 쓰는 VM 5개", "지난 7일 디스크 적게 쓰는 데이터스토어 3개", "어제 CPU 적게 쓰는 VM 의 메모리"):
            out = T.ask(T.service(T.Lab()), q)
            self.assertNotIn("낮은 쪽을 물으신", str(out.get("suggested_reply") or ""), q)

    def test_the_pieces_of_the_shape_are_each_held(self):
        # r2 P3-3: mutants that lived -- the kind must be one the server reads, blanks are folded, the particle may stand
        # apart, "사용한", and the left edge of the metric word.
        svc = T.service(T.Lab())
        self.assertTrue(svc._little_used_unread("ks-mgmt-cl01  CPU 를  적게 사용한 호스트 3대"))
        self.assertTrue(svc._little_used_unread("ks-mgmt-cl01 메모리을 적게 쓴 VM 3개"))
        for q in ("vm_cpu 적게 쓰는 VM 5개", "esx08cpu 적게 쓰는 VM 5개", "어제 CPU 적게 먹는 VM 5개"):
            self.assertFalse(svc._little_used_unread(q), q)
        # A kind word the server does not read as a kind ("서버"): not this guard's, main's route.
        said = str(T.ask(T.service(T.Lab()), "메모리 적게 쓰는 서버 5대").get("suggested_reply") or "")
        self.assertNotIn("낮은 쪽을 물으신", said)

    def test_joined_to_a_datastore_space_question_mains_table_stays(self):
        # r2 P3-1: the guard stood before the datastore-space table and took the first question's answer away. The lab
        # here holds no datastore space, so the table is stood in for: what matters is that it is asked first.
        from unittest import mock
        from product_mcp import ds_space

        async def table(*_a, **_k):
            return {"ok": True, "reply": "datastore space table"}

        for q in ("데이터스토어 목록이랑 용량 보여주고 메모리 적게 쓰는 호스트 3대", "데이터스토어 여유 공간 그리고 메모리 적게 쓰는 호스트 3대"):
            self.assertTrue(ds_space.asks(q), q)
            with mock.patch.object(ds_space, "answer", table):
                self.assertEqual(T.ask(T.service(T.Lab()), q).get("reply"), "datastore space table", q)

    def test_the_ask_back_says_how_to_ask_for_one_objects_value_too(self):
        # "esx08 은 CPU 사용률 낮은 호스트?" and "CPU 사용률 낮은 클러스터 메모리 사용률?" were told only to ask for the bottom.
        # The third was "어제 CPU 사용률 낮은 VM 5개" until the period head joined the shape (manager 12-22, #956 O-58).
        for q in ("esx08 은 CPU 사용률 낮은 호스트?", "CPU 사용률 낮은 클러스터 메모리 사용률?", "esx08 호스트에서 CPU 적게 쓰는 VM 5개"):
            said = T.ask(T.service(T.Lab()), q)["suggested_reply"]
            self.assertIn("하위", said, q)
            self.assertIn("한 대상의 값은", said, q)
            self.assertIn("지난 24시간", said, q)      # r1 P3-1: without a period "이름 + CPU 사용률" is not read by ops_query alone
            self.assertNotIn("esx", said, q)
            self.assertNotIn("ks-", said, q)

    def test_the_two_copies_of_the_tail_agree(self):
        # #966 r3 P3-5 / P3-6: _LOW_ONLY and _LOW_SAID each write the ranking tail out, and no test held its pieces.
        svc = T.service(T.Lab())
        tails = ("", " 5개", " 3대", " 5", " top 5", " 상위 5개", " 은", " 는", " 을", " 를", " 만", " 5개만", " 목록", " 순위",
                 " 보여줘", " 좀 보여줘", " 알려줘", " 뭐야", " 5개 알려줘", " ?", " .", " !", " 5개 cpu", " 5개 cpu usage",
                 " 5개 cpu 사용률", " 5개 cpu 사용량",
                 # outside the tail
                 " 5개 있어?", " 있는지",
                 " 가", " 이 뭐야", " 5개 있었어?", " 들 5개", " 알려주세요", " 순서대로", " 인데", " 야?", " 5개 정리", " 5개 ready")
        for tail in tails:
            base = "cpu 사용률 낮은 vm" + tail
            # Manager decision 12-22 (#956 O-58): the yes/no tail " 5개 있어?" is in both copies -- the ranking answers it
            # without a head, the ask-back with a cluster or host head (main gave the top there).
            whole = bool(svc._LOW_ONLY.fullmatch(base))
            headed = bool(svc._LOW_SAID.search("ks-mgmt-cl01 " + base))
            self.assertEqual(whole, headed, repr(tail))
            self.assertEqual(headed, tails.index(tail) < 28, repr(tail))     # the first 28 are inside the tail, the rest outside
        self.assertTrue(svc._LOW_ONLY.fullmatch("cpu 사용률 낮은 vm 5개 있어?"))
        self.assertTrue(svc._LOW_SAID.search("어제 cpu 사용률 낮은 vm 5개 memory"))
        self.assertTrue(svc._LOW_SAID.search("어제 메모리 사용량 적은 호스트 3대 mem"))
        self.assertTrue(svc._LOW_SAID.search("어제 메모리 사용량 적은 호스트 3대 메모리 사용량"))
