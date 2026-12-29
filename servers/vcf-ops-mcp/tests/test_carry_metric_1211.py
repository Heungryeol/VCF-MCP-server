"""159 2026-12-11 16:56: "VM 메모리 사용률 상위 5개" 바로 뒤 "esx09-holodeck-911b 사용 추세 지난 24시간동안" 이
CPU 사용률(종류 기본값)로 답했다. 지표 낱말 없이 이어 묻는 추이는 앞 답의 지표를 잇는다(15분, 앞 답에 그 객체가 있을 때).
A trend asked with no metric word right after a memory ranking that showed the VM answered CPU; it carries memory now."""
import asyncio
import time
import unittest

from test_smoke import topn_service

MEM = "mem|usage_average"


def svc_after_memory_top5(names=("esx09-holodeck-911b", "ks-vcs7")):
    svc = topn_service([], {"values": []})
    svc._last_metric = (MEM, list(names), time.monotonic())
    return svc


class TestATrendWithNoMetricWordCarriesTheLastMetric(unittest.TestCase):

    def test_the_vm_from_the_memory_ranking_gets_memory(self):
        svc = svc_after_memory_top5()
        req, word = svc._carried_metric("esx09-holodeck-911b 사용 추세 지난 24시간동안", "")
        self.assertNotIn("사용 추세", req.replace("사용률", ""))
        self.assertEqual(svc._detect_stat_key(req), MEM)
        self.assertIn("메모리", word)
        # Passed as the name argument too.
        req, _ = svc._carried_metric("사용 추세 지난 24시간동안", "esx09-holodeck-911b")
        self.assertEqual(svc._detect_stat_key(req), MEM)

    def test_the_neighbours_qa_r3_found_carry_too(self):
        # #1036 QA r3 P2: "사용량" hit the "용량" block, "지난주" left "주", English periods and common asking words stayed.
        svc = svc_after_memory_top5()
        for q in ("esx09-holodeck-911b 사용량 추이 알려줘", "esx09-holodeck-911b 사용 추세 지난주",
                  "esx09-holodeck-911b usage trend last 24 hours", "esx09-holodeck-911b usage trend last 24h",
                  "esx09-holodeck-911b 사용 추세 지난 24h", "esx09-holodeck-911b 사용 추세 지난 1주일",
                  "esx09-holodeck-911b 사용 추세 지난 하루", "esx09-holodeck-911b 지난 24시간 사용 추세 확인해줘",
                  "esx09-holodeck-911b 사용 추세 조회", "esx09-holodeck-911b 사용 추세 좀 봐줘",
                  "esx09-holodeck-911b 사용 추세 알려줄 수 있어?", "esx09-holodeck-911b 사용 추세 궁금해"):
            got = svc._carried_metric(q, "")
            self.assertIsNotNone(got, q)
            self.assertEqual(svc._detect_stat_key(got[0]), MEM, q)
        for q in ("esx09-holodeck-911b 용량 추이", "esx09-holodeck-911b 스토리지 사용량 추이"):
            self.assertIsNone(svc._carried_metric(q, ""), q)

    def test_what_is_not_carried(self):
        svc = svc_after_memory_top5()
        for q in ("esx09-holodeck-911b CPU 사용률 추세",      # names a metric
                  "ks-cam 사용 추세 지난 24시간",             # not in the last answer
                  "esx09-holodeck-911b 알림 보여줘"):         # no trend word
            with self.subTest(q=q):
                self.assertIsNone(svc._carried_metric(q, ""))
        old = topn_service([], {"values": []})
        old._last_metric = (MEM, ["esx09-holodeck-911b"], time.monotonic() - 1000)   # older than 15 min
        self.assertIsNone(old._carried_metric("esx09-holodeck-911b 사용 추세", ""))
        cpu = topn_service([], {"values": []})
        cpu._last_metric = None
        self.assertIsNone(cpu._carried_metric("esx09-holodeck-911b 사용 추세", ""))

    def test_another_question_clears_it_and_a_named_metric_answer_keeps_it(self):
        svc = svc_after_memory_top5()
        svc._remember_metric("알림 보여줘", {"ok": True, "reply": "x"})
        self.assertIsNone(svc._last_metric)
        svc._remember_metric("VM 메모리 사용률 상위 5개", {"ok": True, "reply": "| 이름 | 현재 |\n|---|---|\n| esx09-holodeck-911b | 96.47 |"})
        self.assertEqual(svc._last_metric[0], MEM)
        self.assertIn("esx09-holodeck-911b", svc._last_metric[1])
        svc._remember_metric("VM CPU 사용률 상위 5개", {"ok": True, "reply": "| ks-cam | 72 |"})   # CPU is the default anyway
        self.assertIsNone(svc._last_metric)
        svc._remember_metric("VM 메모리 사용률 상위 5개", {"ok": False, "error": "read_failed"})
        self.assertIsNone(svc._last_metric)

    def test_the_answer_says_it_carried_the_metric(self):
        svc = svc_after_memory_top5()

        async def routed(**kw):
            return {"ok": True, "status": 200, "reply": "esx09-holodeck-911b 메모리 사용률 …", "asked": kw["request"]}
        svc._query_routed = routed
        out = asyncio.run(svc.query(request="esx09-holodeck-911b 사용 추세 지난 24시간동안"))
        self.assertTrue(out["reply"].startswith("(앞 답의 지표 '"), out["reply"])
        self.assertIn("메모리", out["asked"])


class TestTheNeighboursAreNotCarried(unittest.TestCase):
    """#1036 QA: vMotion, drawings, capacity, lists and "사용 중인" took the memory metric; a substring took vm1 for vm10."""

    def test_other_routes_and_words_stay(self):
        svc = svc_after_memory_top5(("esx08.rainbow.lab", "ks-mgmt-cl01", "ks-vcs7", "vm10", "web-01"))
        for q in ("esx08 vMotion 추이", "ks-mgmt-cl01 vMotion 추이", "esx08 vMotion 이후 추이", "ks-mgmt-cl01 vMotion 사용 추이",
                  "esx08 관계 그래프 그려줘", "esx08 토폴로지 그래프", "ks-vcs7 그래프 그려줘",
                  "esx08 사용 중인 데이터스토어", "ks-mgmt-cl01 사용하지 않는 VM", "ks-mgmt-cl01 용량 사용 추이",
                  "esx08 사용자 목록", "esx08 구성 변화", "esx08 알림 추이", "ks-mgmt-cl01 사용 가능한 용량",
                  "vm1 사용 추이", "web-0 사용 추이", "esx1 사용 추이",
                  # #1036 QA r2: a resource or another measure is said -- not carried.
                  "esx08 스토리지 사용률 추이", "esx08 vCPU 사용 추이", "esx08 씨피유 사용 추이", "esx08 프로세서 사용 추이",
                  "esx08 NIC 사용률 추이", "esx08 storage usage trend", "esx08 상태 추이", "esx08 health 추이", "esx08 온도 추이",
                  "esx08 패킷 추이", "esx08 경합 추이", "esx08 co-stop 추이", "esx08 워크로드 추이"):
            with self.subTest(q=q):
                self.assertIsNone(svc._carried_metric(q, ""))
        self.assertIsNone(svc._carried_metric("사용 추이", "vm"))

    def test_a_bare_usage_rate_is_carried_and_an_fqdn_host_part_matches(self):
        svc = svc_after_memory_top5(("esx08.rainbow.lab", "ks-vcs7"))
        for q in ("esx08 사용률 추이", "ks-vcs7 사용률 추이 있어?", "esx08 추세", "ESX08 사용 추이", "esx08.rainbow.lab 사용 추이",
                  "esx08 사용률 추세", "esx08 usage trend", "esx08 추이 지난 7일", "esx08 사용 추세 지난 24시간동안 보여줘"):
            with self.subTest(q=q):
                req, _ = svc._carried_metric(q, "")
                self.assertEqual(svc._detect_stat_key(req), MEM, req)



class TestASecondTrendOfTheSameObjectCarriesToo(unittest.TestCase):
    """#1037 QA r2 P2-A: after the carried memory trend, "esx09-holodeck-911b 사용량 추이 알려줘" answered CPU --
    the trend table's first cells are periods, so the object was not among the remembered rows."""

    def test_the_answered_object_is_remembered_by_name(self):
        svc = svc_after_memory_top5()
        trend = {"ok": True, "reply": "esx09-holodeck-911b 메모리 사용률 ...\n| 구간(KST) | 평균(avg) |\n|---|---|\n| 12-10 18:15 ~ 20:00 | 93.5 |",
                 "used": {"resource": "esx09-holodeck-911b", "statKey": MEM}}
        svc._remember_metric("esx09-holodeck-911b 메모리 사용률 추세 지난 24시간동안", trend)
        self.assertIn("esx09-holodeck-911b", svc._last_metric[1])
        for q in ("esx09-holodeck-911b 사용량 추이 알려줘", "esx09-holodeck-911b usage trend last 24h"):
            got = svc._carried_metric(q, "")
            self.assertIsNotNone(got, q)
            self.assertEqual(svc._detect_stat_key(got[0]), MEM, q)
        # Another object still does not carry.
        self.assertIsNone(svc._carried_metric("ks-cam 사용량 추이", ""))


class TestTheNamedGetMetricPathCarriesToo(unittest.TestCase):
    """#1037 QA r3 P1: 12-11 159 called `ops_get_metric name=esx09-holodeck-911b request="… 사용 추세 지난 24시간동안"`;
    only query() carried, so the named path still answered CPU."""

    def test_ops_get_metric_with_a_name_reads_the_last_metric(self):
        import test_alert_check_chip_384 as T
        from product_mcp.tools import ToolService
        keys = []
        real = ToolService._metric_query

        async def spy(self, request, name, stat_key, *a, **k):
            keys.append(stat_key)
            return await real(self, request, name, stat_key, *a, **k)
        ToolService._metric_query = spy
        ToolService._last_metric = (MEM, ["db-01"], time.monotonic())
        try:
            T.call("ops_get_metric", {"name": "db-01", "request": "db-01 사용 추세 지난 24시간동안"})
            self.assertEqual(keys[-1:], [MEM])
            # A metric word in the `metric` field is the metric asked: no carry.
            ToolService._last_metric = (MEM, ["db-01"], time.monotonic())
            T.call("ops_get_metric", {"name": "db-01", "request": "db-01 추세 지난 24시간", "metric": "CPU 사용률"})
            self.assertNotEqual(keys[-1], MEM)
        finally:
            ToolService._metric_query = real
            del ToolService._last_metric


class TestAnEarlyAnswerOnTheNamedPathClearsTheMemory(unittest.TestCase):
    """#1039 QA P2: ops_get_metric(name=db-01, "db-01 느려진 원인") answered early and left the memory, so the next
    "db-01 사용 추이" carried memory under a note that the last answer was memory."""

    def test_a_slowdown_question_on_the_named_path_clears_it(self):
        import test_alert_check_chip_384 as T
        from product_mcp.tools import ToolService
        seen = []
        real = ToolService._carried_metric

        def spy(self, request, name):
            seen.append(self)
            return real(self, request, name)
        ToolService._carried_metric = spy
        ToolService._last_metric = (MEM, ["db-01"], time.monotonic())
        try:
            T.call("ops_get_metric", {"name": "db-01", "request": "db-01 느려진 원인"})
            self.assertTrue(seen)
            self.assertIsNone(seen[-1].__dict__.get("_last_metric", "unset"))
        finally:
            ToolService._carried_metric = real
            del ToolService._last_metric


class TestQaRoundTwoOf1039(unittest.TestCase):
    """#1039 QA: short name and FQDN mixed (P2-1), a `name` not in the earlier answer (P3-2), and the behaviour the
    first tests did not pin (P3-3: the named path's note and its own remembering, a not_found answer remembered)."""

    def test_short_name_and_fqdn_fit_both_ways(self):
        svc = svc_after_memory_top5(("esx08.rainbow.lab",))
        for req, name in (("esx08 사용 추이", "esx08.rainbow.lab"), ("esx08.rainbow.lab 사용 추이", "esx08"),
                          ("esx08 사용 추이", "")):
            got = svc._carried_metric(req, name)
            self.assertIsNotNone(got, (req, name))
            self.assertEqual(svc._detect_stat_key(got[0]), MEM)
        svc = svc_after_memory_top5(("esx08",))
        self.assertIsNotNone(svc._carried_metric("esx08.rainbow.lab 사용 추이", ""))
        # Still no substring: esx1 is not esx10.
        svc = svc_after_memory_top5(("esx10.rainbow.lab",))
        self.assertIsNone(svc._carried_metric("esx1 사용 추이", ""))

    def test_a_name_not_in_the_earlier_answer_does_not_carry(self):
        svc = svc_after_memory_top5()
        self.assertIsNone(svc._carried_metric("esx09-holodeck-911b 사용 추세", "ks-cam"))

    def test_a_not_found_answer_is_not_remembered(self):
        svc = svc_after_memory_top5()
        svc._remember_metric("db-01 메모리 사용률 추이", {"ok": False, "error": "not_found", "used": {"resource": "db-01"}})
        self.assertIsNone(svc._last_metric)

    def test_the_named_path_notes_the_carry_and_remembers_its_own_answer(self):
        import test_alert_check_chip_384 as T
        from product_mcp.tools import ToolService
        seen = []
        real_mq, real_cm = ToolService._metric_query, ToolService._carried_metric

        async def stub(self, request, name, stat_key, *a, **k):
            return {"ok": True, "reply": f"{name} 메모리 사용률 추이", "used": {"resource": name, "statKey": stat_key}}

        def spy(self, request, name):
            seen.append(self)
            return real_cm(self, request, name)
        ToolService._metric_query, ToolService._carried_metric = stub, spy
        ToolService._last_metric = (MEM, ["db-01"], time.monotonic())
        try:
            got, _ = T.call("ops_get_metric", {"name": "db-01", "request": "db-01 사용 추세 지난 24시간동안"})
            self.assertTrue(got["reply"].startswith("(앞 답의 지표 '메모리 사용률' 로 읽음"), got["reply"])
            mem = seen[-1].__dict__.get("_last_metric")
            self.assertIsNotNone(mem)
            self.assertEqual(mem[0], MEM)
            self.assertIn("db-01", mem[1])
        finally:
            ToolService._metric_query, ToolService._carried_metric = real_mq, real_cm
            del ToolService._last_metric


class TestTheCarryNoteStaysWithinTheCap(unittest.TestCase):
    """B's post-merge review of #1036 (158, cap 1,500): the note was prepended after the answer had been fitted,
    so the carried answers were 1,548 and 1,527 on the wire."""

    def test_the_note_shortens_then_moves_to_used(self):
        from product_mcp.tools import wire_len
        svc = svc_after_memory_top5()
        svc.config.max_response_chars = 1500
        for room in (200, 60, 5):
            out = {"ok": True, "reply": "x", "used": {"resource": "db-01"}}
            out["reply"] = "x" * (1500 - room - wire_len(out))
            svc._note_carried(out, "메모리 사용률")
            self.assertLessEqual(wire_len(out), 1500, room)
            if room > 40:
                self.assertEqual(out["used"]["carried_metric"], "메모리 사용률")
        out = {"ok": True, "reply": "short", "used": {}}
        svc._note_carried(out, "메모리 사용률")
        self.assertTrue(out["reply"].startswith("(앞 답의 지표 '메모리 사용률' 로 읽음 -- "))


class TestARankingBesideAMetricCallLeavesTheMemory(unittest.TestCase):
    """12-12 159 (run 48890967059): the agent called ops_top_n and ops_get_metric side by side in one turn; ops_top_n
    cleared the carried metric before ranking and the metric call, reading in between, answered CPU."""

    def test_ops_top_n_does_not_clear_while_it_ranks(self):
        import test_alert_check_chip_384 as T
        from product_mcp.tools import ToolService
        seen = []
        real = ToolService._topn_query

        async def spy(self, *a, **k):
            seen.append(getattr(self, "_last_metric", None))
            return await real(self, *a, **k)
        ToolService._topn_query = spy
        ToolService._last_metric = (MEM, ["esx09-holodeck-911b"], time.monotonic())
        try:
            T.call("ops_top_n", {"request": "VM 메모리 사용률 상위 5개"})
            self.assertTrue(seen)
            self.assertIsNotNone(seen[0])
            self.assertEqual(seen[0][0], MEM)
        finally:
            ToolService._topn_query = real
            del ToolService._last_metric


class TestTwoMetricCallsSideBySideBothCarry(unittest.TestCase):
    """#1043 QA P2-1: "esx08 이랑 esx10 사용 추이" as two ops_get_metric calls side by side -- the first cleared the memory
    right after reading it and the second, reading in between, answered CPU with no note."""

    def test_both_read_the_memory(self):
        import asyncio as aio
        from fastmcp import Client
        import test_alert_check_chip_384 as T
        from product_mcp.tools import ToolService
        keys = {}
        real = ToolService._metric_query

        async def stub(self, request, name, stat_key, *a, **k):
            await aio.sleep(0.02)
            keys[name] = stat_key
            return {"ok": True, "reply": f"{name} {stat_key}", "used": {"resource": name, "statKey": stat_key}}
        ToolService._metric_query = stub
        ToolService._last_metric = (MEM, ["esx08", "esx10"], time.monotonic())
        try:
            cfg = T.Config(api_host="product", api_user="u", api_password="p", max_response_chars=2800, lean_tools=True)
            mcp = T.ops_server.build_server(cfg, T.C.lab().index, T.H.LabClient())

            async def go():
                async with Client(mcp) as c:
                    await aio.gather(*(c.call_tool("ops_get_metric", {"name": n, "request": f"{n} 사용 추이"},
                                                   raise_on_error=False) for n in ("esx08", "esx10")))
            aio.run(go())
            self.assertEqual(keys, {"esx08": MEM, "esx10": MEM})
        finally:
            ToolService._metric_query = real
            del ToolService._last_metric


class TestTheSameMetricMergesOnlyASiblingsWrite(unittest.TestCase):
    """#1043 QA r2 P2-A: merging every same-metric answer into the memory and stamping it now kept a 70-minute-old ranking
    name alive and let an object the last answer never showed carry. Only a sibling's write since this call read is merged,
    and its time is kept."""

    def test_a_sequential_answer_replaces_and_a_siblings_write_merges(self):
        from product_mcp.tools import CARRY_SEEN
        svc = svc_after_memory_top5()
        one = {"ok": True, "reply": "x", "used": {"resource": "db-01"}}
        CARRY_SEEN.set(svc._last_metric)                    # this call read the ranking: a sequential answer
        svc._remember_metric("db-01 메모리 사용률 지난 24시간", one)
        self.assertEqual(svc._last_metric[1], ["db-01"])
        # A sibling wrote since this call read: its names stay, its time stays.
        sibling = (MEM, ["esx08"], time.monotonic() - 100)
        CARRY_SEEN.set(svc._last_metric)
        svc._last_metric = sibling
        svc._remember_metric("esx10 메모리 사용률 지난 24시간", {"ok": True, "reply": "x", "used": {"resource": "esx10"}})
        self.assertEqual(svc._last_metric[1], ["esx08", "esx10"])
        self.assertEqual(svc._last_metric[2], sibling[2])
        # Another metric starts afresh even from a sibling.
        CARRY_SEEN.set(None)
        svc._last_metric = ("cpu|other", ["esx08"], time.monotonic())
        svc._remember_metric("esx10 메모리 사용률 지난 24시간", {"ok": True, "reply": "x", "used": {"resource": "esx10"}})
        self.assertEqual(svc._last_metric[1], ["esx10"])
        # A carried answer read sequentially replaces with now (#1043 QA r3 P2-B): the next follow-up 7 minutes on still
        # carries even when the ranking was 17 minutes ago.
        svc = svc_after_memory_top5()
        old = svc._last_metric
        svc._last_metric = (old[0], old[1], time.monotonic() - 600)          # the ranking, 10 minutes ago
        CARRY_SEEN.set(svc._last_metric)
        got = svc._carried_metric("esx09-holodeck-911b 사용 추세 지난 24시간", "")
        self.assertIsNotNone(got)
        svc._remember_metric(got[0], {"ok": True, "reply": "x", "used": {"resource": "esx09-holodeck-911b"}})
        self.assertGreater(svc._last_metric[2], time.monotonic() - 5)
        mem = svc._last_metric
        svc._last_metric = (mem[0], mem[1], time.monotonic() - 420)          # 7 minutes later; 17 since the ranking
        self.assertIsNotNone(svc._carried_metric("esx09-holodeck-911b 사용량 추이 알려줘", ""))
        CARRY_SEEN.set(None)


class TestABareMemoryInTheMetricFieldIsMemory(unittest.TestCase):
    """12-12 159 (run 48902729234, row 12): the model called ops_get_metric with metric="memory" and the answer was
    "esx09-holodeck-911b CPU 사용률" -- the bare English word is not in the word table, so the kind's default won."""

    def test_the_named_path_reads_memory(self):
        import test_alert_check_chip_384 as T
        from product_mcp.tools import ToolService
        keys = []
        real = ToolService._metric_query

        async def stub(self, request, name, stat_key, *a, **k):
            keys.append(stat_key)
            return {"ok": True, "reply": "x", "used": {"resource": name}}
        ToolService._metric_query = stub
        try:
            for word in ("memory", "Memory", "RAM", "메모리"):
                T.call("ops_get_metric", {"name": "db-01", "request": "db-01 사용 추세 지난 24시간동안", "metric": word})
            self.assertEqual(keys, [MEM] * 4)
            # The sentence's own metric wins over the field (#1043 QA r5 P2-C).
            keys.clear()
            T.call("ops_get_metric", {"name": "db-01", "request": "db-01 CPU ready 추이", "metric": "memory"})
            T.call("ops_get_metric", {"name": "db-01", "request": "db-01 CPU 사용률 추이", "metric": "메모리"})
            self.assertNotIn(MEM, keys)
            # Only the whole field: a longer English memory phrase is left to the table as before.
            keys.clear()
            T.call("ops_get_metric", {"name": "db-01", "request": "db-01 추이", "metric": "memory contention"})
            self.assertNotEqual(keys[-1:], [MEM])
        finally:
            ToolService._metric_query = real


if __name__ == "__main__":
    unittest.main()
