"""#1054 (B 의 #1043 사후 리뷰, 158 2026-12-12): ops_get_metric(name=esx09-holodeck-911b, metric="memory contention",
request="사용 추세 지난 24시간동안") 이 CPU 사용률로 답했다 -- 지표 표에 contention 낱말이 없고, 이름 속 "esx" 가 종류 기본값을
불렀다. 표에 없는 metric 칸 값은 no_metric 으로 멈추고, 맨 CPU/memory 낱말은 사용률로, 무엇을 재는지 말하지 않는 낱말(usage·
performance)만의 칸은 빈 칸과 같다. 함께: 나란히 돈 CPU 순위가 이은 추이가 적은 기억을 비우지 않는다(#1043 B P3-1).

ops_get_metric with metric="memory contention" answered CPU usage: the table knows no contention word and the "esx" in the
name called the kind default. An unknown metric field value now stops with no_metric; bare CPU/memory read as usage; a field
of vague words only counts as empty. Also, a CPU ranking finishing beside a carried trend keeps what the trend wrote (P3-1)."""
import time
import unittest

from test_smoke import topn_service
from product_mcp.tools import CARRY_SEEN

MEM = "mem|usage_average"
VM = "esx09-holodeck-911b"


class TestAnUnknownMetricFieldIsNotTheKindDefault(unittest.TestCase):

    def test_the_cause_the_name_calls_the_host_default(self):
        svc = topn_service([], {"values": []})
        # 158: the appended field did not change the key; the "esx" in the name did. Since #1059 the contention word itself
        # clears the key (the host default no longer answers a contention sentence), so the sentence has no key at all.
        self.assertIsNone(svc._detect_stat_key(f"{VM} 사용 추세 지난 24시간동안 memory contention"))
        self.assertIsNone(svc._detect_stat_key("memory contention"))

    def test_values_the_table_does_not_know(self):
        svc = topn_service([], {"values": []})
        for m in ("memory contention", "Memory  Contention", "swap", "net usage", "ballooning", "memory balloon", "iops",
                  "MTU", "temperature", "cpu|usage_average"):
            with self.subTest(metric=m):
                self.assertTrue(svc.unknown_metric_field(m))

    def test_values_it_knows_and_fields_that_say_nothing(self):
        svc = topn_service([], {"values": []})
        for m in ("", None, "   ", "CPU 사용률", "cpu usage", "memory usage", "메모리 사용률", "disk latency", "cpu ready",
                  "network usage", "지연 추이", "CPU  사용률",                  # table words, any spacing
                  "usage", "performance", "사용률", "usage %", "metric value",   # vague: as empty, the kind default stays
                  "top 5 vms by cpu"):                                          # the English ranking shape
            with self.subTest(metric=m):
                self.assertFalse(svc.unknown_metric_field(m))

    def test_bare_cpu_and_memory_words_read_as_usage_unless_the_sentence_names_a_metric(self):
        svc = topn_service([], {"values": []})
        q = f"{VM} 사용 추세 지난 24시간동안"
        self.assertEqual(svc.bare_memory_metric(q, "CPU"), "cpu usage")
        self.assertEqual(svc.bare_memory_metric(q, "memory"), "memory usage")
        self.assertEqual(svc.bare_memory_metric(f"{VM} CPU ready 추이", "memory"), "memory")      # the sentence wins (#1043)
        self.assertEqual(svc.bare_memory_metric(q, "CPU 사용률"), "CPU 사용률")
        self.assertEqual(svc.bare_memory_metric(q, "memory contention"), "memory contention")
        self.assertFalse(svc.unknown_metric_field(svc.bare_memory_metric(q, "CPU")))


class TestTheRealToolsStopInsteadOfAnsweringCpu(unittest.TestCase):
    """실제 세 도구로(server.build_server): 이름 속 "esx" 가 있어도 모르는 metric 칸은 no_metric 이다.
    Through the real tools: even with "esx" in the name an unknown metric field ends in no_metric."""

    def test_ops_get_metric_with_an_unknown_field(self):
        import test_alert_check_chip_384 as T
        out, _ = T.call("ops_get_metric", {"name": "esx08", "request": "esx08 사용 추세 지난 24시간동안", "metric": "memory contention"})
        self.assertEqual(out.get("error"), "no_metric", out)
        self.assertIn("memory contention", out.get("detail", ""))
        self.assertIn("CPU 사용률", out.get("next_step", ""))

    def test_the_name_in_the_field_with_no_name_in_the_request_still_answers(self):
        # #1056 QA r4 P2: the 12-11 159 call shape -- the request has no name and the field repeats `name`. The server
        # did not pass `name` to the check, so it stopped with no_metric while base and the unit tests answered.
        import test_alert_check_chip_384 as T
        for name in ("esx08", "esx09-holodeck-911b"):
            with self.subTest(name=name):
                out, _ = T.call("ops_get_metric", {"name": name, "request": "사용 추세 지난 24시간동안", "metric": name})
                self.assertNotEqual(out.get("error"), "no_metric", out)

    def test_ops_top_n_with_an_unknown_field(self):
        import test_alert_check_chip_384 as T
        out, _ = T.call("ops_top_n", {"request": "사용률 상위 5개 VM", "kind": "VirtualMachine", "top": 5, "metric": "memory contention"})
        self.assertEqual(out.get("error"), "no_metric", out)
        self.assertIn("memory contention", out.get("detail", ""))


class TestACpuRankingBesideACarriedTrendKeepsWhatTheTrendWrote(unittest.TestCase):
    """#1043 B P3-1 (158): 메모리 순위 뒤 ops_top_n(CPU) 와 이은 추이를 같은 턴에 부르면, CPU 순위가 뒤에 끝나며 기억을 None 으로
    비웠다 -- 다음 턴의 이어 묻기가 끝나는 차례에 달렸다. / The CPU ranking finishing last emptied the memory the trend wrote."""

    def test_the_siblings_write_survives_and_a_sequential_cpu_answer_still_clears(self):
        svc = topn_service([], {"values": []})
        ranking = (MEM, ["이름(Name)", VM, "ks-vcs7"], time.monotonic())
        svc._last_metric = ranking
        token = CARRY_SEEN.set(ranking)                       # both calls read the ranking at their start
        try:
            trend = {"ok": True, "reply": f"{VM} 메모리 사용률 ...\n| 구간(KST) | 평균(avg) |\n|---|---|\n| 12-12 10:00 ~ 11:00 | 95.1 |",
                     "used": {"resource": VM, "statKey": MEM}}
            svc._remember_metric(f"{VM} 메모리 사용률 추세 지난 24시간동안", trend)   # the carried trend finishes first
            written = svc._last_metric
            self.assertEqual(written[0], MEM)
            svc._remember_metric("VM CPU 사용률 상위 5개", {"ok": True, "reply": "| ks-cam | 72 |"})   # the CPU ranking finishes last
            self.assertIs(svc._last_metric, written)
            # Sequential: the memory is still the one this call read, so the CPU default clears it as before.
            CARRY_SEEN.set(written)
            svc._remember_metric("VM CPU 사용률 상위 5개", {"ok": True, "reply": "| ks-cam | 72 |"})
            self.assertIsNone(svc._last_metric)
        finally:
            CARRY_SEEN.reset(token)

    def test_outside_a_tool_call_another_question_clears_as_before(self):
        svc = topn_service([], {"values": []})
        svc._last_metric = (MEM, [VM], time.monotonic())
        self.assertIsNone(CARRY_SEEN.get())
        svc._remember_metric("알림 보여줘", {"ok": True, "reply": "x"})
        self.assertIsNone(svc._last_metric)


class TestTheSentenceWinsAndStorageWordsStayOnADatastore(unittest.TestCase):
    """#1056 QA r1: P2-1 -- "esx08 네트워크 사용량 추이" + metric="network" ended in no_metric (the sentence names the metric);
    P2-2 -- "vsanDatastore 사용 추세" + metric="용량" lost the datastore default (diskspace|used); P3-1 -- period, trend and
    aggregate words and echoes of the sentence are not a metric field's meaning."""

    def test_a_sentence_that_names_a_metric_wins_over_the_field(self):
        svc = topn_service([], {"values": []})
        for metric, q in (("network", "esx08 네트워크 사용량 추이"), ("네트워크", "esx08 네트워크 사용량 추이"), ("NIC usage", "esx08 네트워크 사용량 추이"),
                          ("지연", "esx08 디스크 지연 추이"), ("memory %", "esx08 메모리 사용률 추이"), ("memory consumed", "esx08 메모리 사용률 추이"),
                          ("CPU%", "esx08 CPU 사용률 추이"), ("processor usage", "esx08 CPU 사용률 추이"),
                          ("CPU wait", "esx08 CPU ready 추이"), ("cpu readiness", "esx08 CPU ready 추이"), ("disk", "esx08 CPU ready 추이"),
                          ("IOPS", "esx08 CPU ready 추이")):
            with self.subTest(metric=metric, q=q):
                self.assertFalse(svc.unknown_metric_field(metric, q))
        # A bare "사용률·사용량" in the sentence names nothing: the unknown field still stops it.
        for q in ("esx08 사용 추세 지난 24시간동안", "esx08 사용률 추이", "esx08 사용량 추이"):
            with self.subTest(q=q):
                self.assertTrue(svc.unknown_metric_field("memory contention", q))

    def test_storage_words_are_known_only_where_the_datastore_default_answers(self):
        svc = topn_service([], {"values": []})
        ds = svc._DATASTORE_DEFAULT
        self.assertEqual(svc._detect_stat_key("vsanDatastore 사용 추세 지난 24시간 용량"), ds)
        for metric in ("용량", "capacity", "storage", "스토리지", "space", "datastore usage", "사용 공간", "디스크 공간"):
            with self.subTest(metric=metric):
                self.assertFalse(svc.unknown_metric_field(metric, "vsanDatastore 사용 추세 지난 24시간", ds))
                self.assertFalse(svc.unknown_metric_field(metric, "데이터스토어 사용량 상위 5개", ds))
                # On a VM the same word fell to the CPU default on main -- that is what #1054 stops.
                self.assertTrue(svc.unknown_metric_field(metric, "web-vm-01 사용 추세 지난 24시간", "cpu|usage_average"))

    def test_period_trend_aggregate_words_and_echoes_say_nothing(self):
        svc = topn_service([], {"values": []})
        q = "esx08 사용 추세 지난 24시간동안"
        for metric in ("추이", "추세", "사용 추세", "사용률 추이", "trend", "history", "지난 24시간", "24h", "avg", "평균", "전체", "esx08",
                       "esx08 사용률", "usage trend last 24 hours"):
            with self.subTest(metric=metric):
                self.assertFalse(svc.unknown_metric_field(metric, q))

    def test_a_bare_cpu_field_is_known_even_when_the_sentence_names_another_metric(self):
        svc = topn_service([], {"values": []})
        self.assertEqual(svc.bare_memory_metric("esx08 CPU ready 추이", "CPU"), "CPU")       # the sentence wins
        self.assertFalse(svc.unknown_metric_field("CPU"))                                     # and the field is not unknown
        self.assertFalse(svc.unknown_metric_field("memory"))
        import test_alert_check_chip_384 as T
        out, _ = T.call("ops_get_metric", {"name": "esx08", "request": "esx08 CPU ready 추이", "metric": "CPU"})
        self.assertNotEqual(out.get("error"), "no_metric", out)


class TestTheNamelessPathStopsToo(unittest.TestCase):
    """#1056 QA r1 P2-3: ops_get_metric without `name` went to ops_query and skipped the check -- metric="memory contention"
    with "esx08 사용 추세 지난 24시간동안" was still CPU."""

    def test_an_unknown_field_without_a_name_is_no_metric(self):
        import test_alert_check_chip_384 as T
        for metric in ("memory contention", "swap", "ballooning", "net usage"):
            with self.subTest(metric=metric):
                out, _ = T.call("ops_get_metric", {"request": "esx08 사용 추세 지난 24시간동안", "metric": metric})
                self.assertEqual(out.get("error"), "no_metric", out)
                self.assertIn(metric, out.get("detail", ""))

    def test_what_still_passes_without_a_name(self):
        import test_alert_check_chip_384 as T
        # A bare memory word, a vague word, the sentence naming the metric, and a chip sentence in the field with no request.
        for args in ({"request": "esx08 사용 추세 지난 24시간동안", "metric": "memory"},
                     {"request": "esx08 사용 추세 지난 24시간동안", "metric": "usage"},
                     {"request": "esx08 네트워크 사용량 추이", "metric": "network"},
                     {"request": "", "metric": "esx08 알림 보여줘"}):
            with self.subTest(args=args):
                out, _ = T.call("ops_get_metric", args)
                self.assertNotEqual(out.get("error"), "no_metric", out)


class TestASentenceAboutAnUnknownMetricDoesNotReopenTheHole(unittest.TestCase):
    """#1056 QA r2 P1-A: "esx08 memory contention 추이" + metric="memory contention" answered CPU again -- the bare "memory"
    counted as the sentence naming a metric, and the field's words echoed in the sentence counted as empty. Only a table
    phrase (two words or more) or an unqualified "지연 추이" lets the sentence win; only the object name is an echo."""

    def test_the_agents_most_common_shape_stops(self):
        svc = topn_service([], {"values": []})
        for metric, q in (("memory contention", "esx08 memory contention 추이 지난 24시간"), ("swap", "esx08 swap 추이 지난 24시간"),
                          ("memory contention", "esx08 메모리 경합 추이"), ("swap", "esx08 스왑 추이"), ("ballooning", "esx08 ballooning 추이"),
                          ("memory balloon", "esx08 memory balloon 추이"), ("CPU contention", "esx08 CPU contention 추이"),
                          ("disk queue", "esx08 disk queue 추이"), ("net usage", "esx08 net usage 추이")):
            with self.subTest(metric=metric, q=q):
                self.assertTrue(svc.unknown_metric_field(metric, q, "cpu|capacity_usagepct_average", "esx08"))
        # The sentence still wins with a table phrase, and the object name is still an echo.
        self.assertFalse(svc.unknown_metric_field("network", "esx08 네트워크 사용량 추이"))
        self.assertFalse(svc.unknown_metric_field("esx08", "esx08 사용 추세", "cpu|capacity_usagepct_average", "esx08"))
        self.assertFalse(svc.unknown_metric_field("esx09-holodeck-911b", "esx09-holodeck-911b 사용 추세"))
        self.assertFalse(svc._sentence_names_table_metric("esx08 메모리 경합 추이"))
        self.assertTrue(svc._sentence_names_table_metric("esx08 메모리 사용률 추이"))
        self.assertTrue(svc._sentence_names_table_metric("esx08 지연 추이"))

    def test_more_words_that_say_nothing(self):
        svc = topn_service([], {"values": []})
        for metric in ("time series", "시계열", "all", "overall", "summary", "요약"):
            with self.subTest(metric=metric):
                self.assertFalse(svc.unknown_metric_field(metric, "esx08 사용 추세 지난 24시간"))
        self.assertTrue(svc.unknown_metric_field("CPU,memory", "esx08 사용 추세"))       # two metrics: stop (QA r2 P3)


class TestTheNamelessPathKeepsItsRoutes(unittest.TestCase):
    """#1056 QA r2 P1-B: the name-less check ran before query(), so "심각한 알림 보여줘" + metric="alerts" and "esx08 느려졌어" +
    metric="slowdown" ended in no_metric instead of their routes. The check now sits inside query()'s metric branch."""

    def test_alert_slowdown_and_vmotion_sentences_keep_their_answers(self):
        import test_alert_check_chip_384 as T
        for args in ({"request": "심각한 알림 보여줘", "metric": "alerts"},
                     {"request": "esx08 느려졌어", "metric": "slowdown"},
                     {"request": "esx08 지난 1시간", "metric": "packet drop"},
                     {"request": "ks-mgmt-cl01 지난 7일", "metric": "vMotion 횟수"},
                     {"request": "ks-mgmt-cl01", "metric": "vMotion VMkernel MTU"}):
            with self.subTest(args=args):
                out, _ = T.call("ops_get_metric", args)
                self.assertNotEqual(out.get("error"), "no_metric", out)
        out, _ = T.call("ops_get_metric", {"request": "심각한 알림 보여줘", "metric": "alerts"})
        self.assertTrue(out.get("ok"), out)
        self.assertIn("알", (out.get("reply") or out.get("suggested_reply") or ""))

    def test_the_unknown_field_still_stops_after_the_routes(self):
        import test_alert_check_chip_384 as T
        from product_mcp.tools import METRIC_FIELD
        out, _ = T.call("ops_get_metric", {"request": "esx08 사용 추세 지난 24시간동안", "metric": "memory contention"})
        self.assertEqual(out.get("error"), "no_metric", out)
        self.assertEqual(METRIC_FIELD.get(), "")       # reset after the call


class TestCounterNamesAreNotObjectNames(unittest.TestCase):
    """#1056 QA r3 P1: `_NAME_SHAPED` took any letters-with-dots/hyphens/underscores word for an object name, so vSphere counter
    names in the field (mem.usage.average, mem_contention, memory-contention) read as "says nothing" and the CPU default went out.
    A name shape needs a digit and must appear in the sentence; the `name` argument counts on its own (QA r3 P3 M12)."""

    def test_vsphere_counter_names_stop(self):
        svc = topn_service([], {"values": []})
        q = "esx08 사용 추세 지난 24시간동안"
        # mem.usage.average / mem.usage / mem_usage are the table's "mem usage" since #1059 item 3 (test_partial_metric_word_1059).
        for metric in ("mem.vmmemctl.average", "memory-contention", "mem.swapped.average",
                       "mem_contention", "mem.active", "net.usage", "net-usage", "disk_queue", "swap-in", "vm-swap",
                       "cpu.costop.summation", "co-stop"):
            with self.subTest(metric=metric):
                self.assertTrue(svc.unknown_metric_field(metric, q, "cpu|capacity_usagepct_average", "esx08"))
        self.assertTrue(svc.unknown_metric_field("co-stop", "esx08 cpu co-stop 추이", "cpu|capacity_usagepct_average", "esx08"))

    def test_object_names_still_say_nothing(self):
        svc = topn_service([], {"values": []})
        for metric, q in (("esx08", "esx08 사용 추세"), ("ks-mgmt-cl01", "ks-mgmt-cl01 사용 추세"),
                          ("esx09-holodeck-911b", "esx09-holodeck-911b 사용 추세 지난 24시간동안"), ("esx08 사용률", "esx08 사용 추세")):
            with self.subTest(metric=metric):
                self.assertFalse(svc.unknown_metric_field(metric, q))
        # The name argument alone is an echo even when the sentence does not repeat it (M12), a different name is not.
        self.assertFalse(svc.unknown_metric_field("esx08", "사용 추세 지난 24시간동안", "cpu|capacity_usagepct_average", "esx08"))
        self.assertTrue(svc.unknown_metric_field("esx08", "사용 추세 지난 24시간동안", "cpu|capacity_usagepct_average", "esx10"))
        self.assertTrue(svc.unknown_metric_field("vm-01", "esx08 사용 추세", "cpu|capacity_usagepct_average", "esx08"))


if __name__ == "__main__":
    unittest.main()
