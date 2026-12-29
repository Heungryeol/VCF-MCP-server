"""#1059 (B, 158 2026-12-13~14; A 의 #1056 리뷰 다섯 항목 포함): 지표 낱말 표(_STAT_KEYS)에 "메모리" 가 한 낱말 키로 있어 "esx08 메모리 경합
추이" 가 메모리 **사용률** 추이로 답했다 -- 묻는 사람은 경합을 물었는데 사용률을 받고 그 사실을 모른다(규칙 1). 표에 없는 지표 낱말
(경합·contention·스왑·swap·벌룬·ballooning·co-stop …)이 있으면 표의 맨 낱말 하나는 자원이지 지표가 아니다. 함께: 칸이 비고 문장만 그런
지표를 말해도 종류 기본값(CPU)으로 가지 않는다(A 1), 종류 낱말이 이름 앞에 온 순위 갈래도 칸을 본다(A 2), 검사는 칸이 붙기 전의 원문으로
(A 3), 사용률의 다른 표기·자리 채움 값은 빈 칸이다(A 4), 아는 statKey 는 이름 있는 길에서도 낱말로 읽는다(A 5), 카운터 이름꼴
(cpu.usage, mem_usage)은 표와 맞춘다(3번), 카탈로그는 한국어 경합·스왑과 약어 net·mem 을 안다(1번).

"esx08 메모리 경합 추이" answered memory *usage*: the table has "메모리" as a one-word key and matched it inside the sentence. With a
metric word the table lacks, a bare table word is the resource, not the metric. Also A's five follow-ups from the #1056 review,
counter-name shapes, and the catalog's Korean contention / swap words and net / mem abbreviations."""
import dataclasses
import json
import unittest

from test_smoke import topn_service
from product_mcp import catalog

MEM = "mem|usage_average"
HOST_CPU = "cpu|capacity_usagepct_average"


class TestATableWordBesideAnUnknownMetricWordIsNotTheMetric(unittest.TestCase):

    def test_the_cause(self):
        svc = topn_service([], {"values": []})
        # 158 (#1056 QA r2 P1-A, r3 P2): the one matched word was "메모리".
        self.assertIsNone(svc._detect_stat_key("esx08 메모리 경합 추이"))
        self.assertIsNone(svc._detect_stat_key("메모리 경합"))

    def test_sentences_about_metrics_the_table_lacks_name_no_key(self):
        svc = topn_service([], {"values": []})
        for s in ("esx08 memory contention 추이 보여줘", "esx08 swap 추이 지난 24시간", "esx08 ballooning 추이",
                  "esx08 CPU contention 추이", "esx08 net usage 추이", "esx08 스왑 사용량 추이", "CPU co-stop 추이",
                  "esx08 메모리 벌룬 추이", "메모리 압축 추이", "esx08 cpu costop 지난 7일", "VM 메모리 스왑 상위 5개"):
            with self.subTest(sentence=s):
                self.assertIsNone(svc._detect_stat_key(s), s)

    def test_a_bare_word_and_a_two_word_phrase_keep_their_keys(self):
        svc = topn_service([], {"values": []})
        for s, key in (("esx08 메모리 추이", MEM), ("esx08 메모리 사용률 추이", MEM), ("메모리 사용량 상위 5개 VM", MEM),
                       ("esx08 cpu ready 추이", "cpu|readyPct"), ("esx08 CPU 사용률 추이", HOST_CPU),
                       ("esx08 지난 24시간 추이", HOST_CPU),                       # the kind default, no metric word at all
                       ("메모리 사용률 히트맵 (스왑 제외)", MEM)):                   # the phrase wins over the excluded word
            with self.subTest(sentence=s):
                self.assertEqual(svc._detect_stat_key(s), key, s)

    def test_a_word_inside_a_name_is_not_read(self):
        svc = topn_service([], {"values": []})
        self.assertEqual(svc._detect_stat_key("swap-01 메모리 추이"), MEM)
        self.assertEqual(svc._detect_stat_key("net-mgmt-01 CPU 사용률 추이"), HOST_CPU)


class TestTheRealToolsDoNotAnswerUsageForContention(unittest.TestCase):
    """실제 세 도구로: "메모리 경합" 은 어느 길에서도 메모리 사용률이 아니다. 가짜 lab 에는 카탈로그가 없어 no_metric 으로 끝난다.
    Through the real tools: "메모리 경합" is memory usage on no path. The fake lab has no catalog, so the answer is no_metric."""

    def _not_memory_usage(self, out):
        self.assertIsInstance(out, dict)
        used = out.get("used") if isinstance(out.get("used"), dict) else {}
        self.assertNotEqual(used.get("statKey"), MEM, out)
        self.assertNotIn("메모리 사용률", str(out.get("reply", "")), out)
        self.assertTrue(out.get("error") or not out.get("ok"), out)

    def test_ops_get_metric_with_the_korean_field(self):
        import test_alert_check_chip_384 as T
        out, _ = T.call("ops_get_metric", {"name": "esx08", "request": "esx08 지난 24시간 추이", "metric": "메모리 경합"})
        self._not_memory_usage(out)
        self.assertEqual(out.get("error"), "no_metric", out)

    def test_ops_get_metric_with_the_sentence_only(self):
        import test_alert_check_chip_384 as T
        for req in ("esx08 메모리 경합 추이", "esx08 memory contention 추이 보여줘", "esx08 swap 추이 지난 24시간",
                    "esx08 스왑 사용량 추이", "esx08 net usage 추이"):
            for metric in ("", "usage"):
                with self.subTest(request=req, metric=metric):
                    out, _ = T.call("ops_get_metric", {"name": "esx08", "request": req, "metric": metric})
                    self._not_memory_usage(out)
                    self.assertNotEqual((out.get("used") or {}).get("statKey"), HOST_CPU, out)   # A item 1: not the kind default

    def test_ops_query_with_the_sentence(self):
        import test_alert_check_chip_384 as T
        out, _ = T.call("ops_query", {"request": "esx08 메모리 경합 추이"})
        self._not_memory_usage(out)

    def test_ops_top_n_with_the_korean_words(self):
        import test_alert_check_chip_384 as T
        out, _ = T.call("ops_top_n", {"request": "메모리 경합 상위 5개 VM", "kind": "VirtualMachine", "top": 5})
        self._not_memory_usage(out)

    def test_the_nameless_path_with_the_kind_word_before_the_name(self):
        # A item 2: "호스트 esx08 …" took the ranking branch past the field check and answered a host CPU top-5.
        import test_alert_check_chip_384 as T
        for req in ("호스트 esx08 사용 추세 지난 24시간동안", "클러스터 ks-mgmt-cl01 사용 추세 지난 24시간동안"):
            with self.subTest(request=req):
                out, _ = T.call("ops_get_metric", {"request": req, "metric": "memory contention"})
                self.assertEqual(out.get("error"), "no_metric", out)
                self.assertIn("memory contention", out.get("detail", ""))

    def test_the_nameless_path_reads_the_original_request(self):
        # A item 3: the appended sentence always "has" the field, so a digit-shaped field ("p95") passed as a name echo.
        import test_alert_check_chip_384 as T
        out, _ = T.call("ops_get_metric", {"request": "esx08 사용 추세 지난 24시간동안", "metric": "p95"})
        self.assertEqual(out.get("error"), "no_metric", out)
        # The field repeating a name the request has is still a name (QA r4 P2 shape), on the name-less path too.
        out, _ = T.call("ops_get_metric", {"request": "esx08 사용 추세 지난 24시간동안", "metric": "esx08"})
        self.assertNotEqual(out.get("error"), "no_metric", out)
        from product_mcp.tools import METRIC_FIELD, METRIC_REQUEST
        self.assertEqual(METRIC_FIELD.get(), "")
        self.assertEqual(METRIC_REQUEST.get(), "")

    def test_a_known_stat_key_in_the_field_answers_on_the_named_path(self):
        # A item 5: metric="mem|usage_average" + name was CPU usage on main and no_metric after #1056.
        import test_alert_check_chip_384 as T
        svc = topn_service([], {"values": []})
        for key, want in (("mem|usage_average", MEM), ("cpu|readyPct", "cpu|readyPct"), ("net|usage_average", "net|usage_average")):
            with self.subTest(key=key):
                # the fake lab knows the cluster ks-mgmt-cl01 (no esx08 host): the word the key becomes must be the table's
                from product_mcp import suggest
                self.assertEqual(svc._detect_stat_key(f"ks-mgmt-cl01 지난 24시간 추이 {suggest._METRIC_WORD[key]}"), want)
                out, _ = T.call("ops_get_metric", {"name": "ks-mgmt-cl01", "request": "ks-mgmt-cl01 지난 24시간 추이", "metric": key})
                self.assertNotIn(out.get("error"), ("no_metric", "not_found", "no_match"), out)
        out, _ = T.call("ops_get_metric", {"name": "ks-mgmt-cl01", "request": "ks-mgmt-cl01 지난 24시간 추이", "metric": "disk|usage_average"})
        self.assertNotEqual((out.get("used") or {}).get("statKey"), HOST_CPU, out)    # unknown key: never the kind default
        self.assertTrue(out.get("error") or not out.get("ok"), out)

    def test_an_unknown_stat_key_without_a_name_asks_for_words(self):
        import test_alert_check_chip_384 as T
        out, _ = T.call("ops_get_metric", {"request": "esx08 지난 24시간 추이", "metric": "disk|usage_average"})
        self.assertEqual(out.get("error"), "not_available_yet", out)
        self.assertNotIn("name", out.get("detail", ""))          # name does not help (A item 5): the text no longer says so


class TestCounterNamesAndVagueValues(unittest.TestCase):

    def test_counter_names_of_known_metrics_are_known(self):
        svc = topn_service([], {"values": []})
        for m in ("cpu.usage", "cpu_usage", "mem.usage", "mem_usage", "mem.usage.average", "cpu.ready", "CPU.Usage"):
            with self.subTest(metric=m):
                self.assertFalse(svc.unknown_metric_field(m, "esx08 지난 24시간 추이", HOST_CPU, "esx08"), m)
        for m in ("mem_contention", "mem.contention", "memory-contention", "cpu.costop", "mem.swapped"):
            with self.subTest(metric=m):
                self.assertTrue(svc.unknown_metric_field(m, "esx08 지난 24시간 추이", HOST_CPU, "esx08"), m)

    def test_counter_names_pick_their_key_in_the_sentence(self):
        svc = topn_service([], {"values": []})
        self.assertEqual(svc._detect_stat_key("esx08 지난 24시간 추이 mem.usage"), MEM)
        self.assertEqual(svc._detect_stat_key("esx08 지난 24시간 추이 cpu_usage"), HOST_CPU)
        self.assertEqual(svc._detect_stat_key("esx08 지난 24시간 추이 cpu.ready"), "cpu|readyPct")
        # the dot after a digit is a name's, not a counter's
        self.assertEqual(svc._detect_stat_key("esx08.rainbow.lab 메모리 추이"), MEM)

    def test_counter_like_object_names_do_not_pick_the_metric(self):
        svc = topn_service([], {"values": []})
        for sentence, key in (("cpu_usage_vm01 메모리 추이", MEM),
                              ("cpu.usage.lab 메모리 추이", MEM),
                              ("db-cpu_usage 메모리 추이", MEM),
                              ("mem.usage.lab CPU 사용률 추이", HOST_CPU),
                              ("disk_usage_srv 메모리 사용률 추이", MEM),
                              ("esx08.rainbow.lab 메모리 추이", MEM),
                              ("cpu-usage-01 메모리 추이", MEM)):
            with self.subTest(sentence=sentence):
                self.assertEqual(svc._detect_stat_key(sentence), key)

    def test_whole_counter_names_still_pick_their_key(self):
        svc = topn_service([], {"values": []})
        for counter, key in (("cpu.usage", HOST_CPU), ("mem_usage", MEM),
                             ("mem.usage.average", MEM)):
            with self.subTest(counter=counter):
                self.assertEqual(svc._detect_stat_key(counter), key)

    # The field check and the key lookup read counter names with one helper (#1068 QA r5): the field passed on a part of the
    # word and the key needed the whole, so "mem_usage_pct" passed the check and the kind default, CPU, answered.
    def test_a_field_that_is_part_of_a_counter_name_stays_unknown(self):
        svc = topn_service([], {"values": []})
        for m in ("mem_usage_pct", "mem_usage_percent", "mem.usage.maximum", "node_memory_usage", "disk_usage_percent",
                  "memory_usage_percent", "db-cpu_usage"):
            with self.subTest(metric=m):
                self.assertTrue(svc.unknown_metric_field(m, "VM 상위 5개"), m)
                self.assertIsNone(svc._detect_stat_key(m), m)
        self.assertTrue(svc.unknown_metric_field("cpu_usage_vm01", "VM 상위 5개"))          # its key is the "vm" default, so the check matters

    def test_a_particle_or_brackets_do_not_hide_the_counter_name(self):
        svc = topn_service([], {"values": []})
        for m, key in (("mem_usage를", MEM), ("(mem_usage)", MEM), ("mem.usage.average는", MEM), ("cpu_usage를", HOST_CPU), ("mem_usage.", MEM)):
            with self.subTest(metric=m):
                self.assertFalse(svc.unknown_metric_field(m, "VM 상위 5개"), m)
                self.assertEqual(svc._detect_stat_key(m), key, m)

    def test_a_ranking_on_the_field_answers_it_or_stops(self):
        import test_alert_check_chip_384 as T
        for m in ("mem_usage_pct", "mem_usage_percent", "mem.usage.maximum", "node_memory_usage", "disk_usage_percent"):
            out, _ = T.call("ops_top_n", {"request": "VM 상위 5개", "metric": m})
            self.assertEqual(out.get("error"), "no_metric", (m, out))
        for m in ("mem_usage를", "(mem_usage)", "mem_usage"):
            out, _ = T.call("ops_top_n", {"request": "VM 상위 5개", "metric": m})
            self.assertNotEqual(out.get("error"), "no_metric", (m, out))
            self.assertNotIn("CPU", str(out.get("reply", "")), (m, out))

    # #1185's deny-list for trend words and this file's _OTHER_METRIC shared one name; the later one silently won.
    def test_both_lists_of_other_metrics_are_read(self):
        svc = topn_service([], {"values": []})
        for w in ("fan", "rx", "tx", "nic", "queue", "io", "svmotion", "health", "팬", "swap", "벌룬", "contention", "경합"):
            with self.subTest(word=w):
                self.assertIsNone(svc._detect_stat_key(f"esx08 {w} 추이"), w)
        # Apart from its resource the word is an addition: the CPU answer stays and says swap is not in it (#1188 QA P2-2).
        self.assertEqual(svc._detect_stat_key("esx08 CPU, swap 추이"), HOST_CPU)

    def test_other_spellings_of_usage_and_placeholders_are_empty(self):
        svc = topn_service([], {"values": []})
        # "usage rate"·"ratio"·"비율" are not spellings of usage (QA r1 P3-4): they stay unknown and stop.
        for m in ("사용율", "이용률", "점유율", "리소스 사용률", "자원 사용률", "resource usage",
                  "None", "null", "N/A", "-", "auto", "any", "기본", "없음", "?", "*", "default"):
            with self.subTest(metric=m):
                self.assertFalse(svc.unknown_metric_field(m, "esx08 사용 추세 지난 24시간동안", HOST_CPU, "esx08"), m)

    def test_real_tool_with_a_placeholder_field(self):
        import test_alert_check_chip_384 as T
        for m in ("None", "?", "사용율"):
            with self.subTest(metric=m):
                out, _ = T.call("ops_get_metric", {"name": "esx08", "request": "esx08 사용 추세 지난 24시간동안", "metric": m})
                self.assertNotEqual(out.get("error"), "no_metric", out)


class TestTheCatalogKnowsTheKoreanWordsAndTheAbbreviations(unittest.TestCase):

    VOCAB = frozenset({"memory", "contention", "usage", "swapped", "balloon", "network", "rate", "cpu", "mhz"})

    def test_korean_contention_and_swap(self):
        groups = catalog.query_groups("esx08 메모리 경합", self.VOCAB, strip=["esx08"])
        self.assertEqual({w for g in groups for w in g[1]}, {"memory", "contention"})
        groups = catalog.query_groups("esx08 메모리 스왑", self.VOCAB, strip=["esx08"])
        self.assertIn(frozenset({"swapped", "swap"}), [g[1] for g in groups])

    def test_transliterations_reach_the_catalog_too(self):
        # 158 QA r1 P3-1: "esx08 메모리 컨텐션 추이" answered Memory Balloon and "CPU 코스탑 추이" CPU (MHz) -- the Korean word
        # was not translated, so the catalog matched on "memory" / "cpu" alone.
        vocab = frozenset({"memory", "contention", "balloon", "cpu", "co", "stop", "swapped", "compressed"})
        for word, want in (("컨텐션", {"contention"}), ("코스탑", {"co", "stop"}), ("벌루닝", {"balloon"}), ("스와핑", {"swapped"}),
                           ("압축", {"compressed"})):
            with self.subTest(word=word):
                groups = catalog.query_groups(f"esx08 메모리 {word}", vocab, strip=["esx08"])
                self.assertTrue(any(g[1] & want for g in groups), (word, groups))

    def test_net_and_mem_read_as_the_catalog_word(self):
        # 158: "net.usage" lost its net and "usage" alone picked "CPU Usage (MHz)" (#1059 item 1).
        groups = catalog.query_groups("esx08 net.usage", self.VOCAB, strip=["esx08"])
        self.assertIn(frozenset({"network"}), [g[1] for g in groups])
        groups = catalog.query_groups("esx08 mem contention", self.VOCAB, strip=["esx08"])
        self.assertEqual({w for g in groups for w in g[1]}, {"memory", "contention"})
        # an abbreviation the kind's catalog does not spell out stays dropped, as before
        self.assertEqual([g for g in catalog.query_groups("esx08 net", frozenset({"cpu", "usage"}), strip=["esx08"])], [])

    def test_the_contention_attribute_is_picked_not_usage(self):
        attrs = [{"key": "mem|usage_average", "name": "Memory|Usage (%)", "unit": "%", "type": "stat"},
                 {"key": "mem|host_contentionPct", "name": "Memory|Contention (%)", "unit": "%", "type": "stat"},
                 {"key": "cpu|usagemhz_average", "name": "CPU|Usage (MHz)", "unit": "MHz", "type": "stat"},
                 {"key": "net|usage_average", "name": "Network|Usage Rate (KBps)", "unit": "KBps", "type": "stat"}]
        vocab = frozenset().union(*(catalog.tokens(a["name"]) for a in attrs))
        picked, missing = catalog.match(attrs, catalog.query_groups("esx08 메모리 경합", vocab, strip=["esx08"]))
        self.assertIsNone(missing)
        self.assertEqual([a["key"] for a in picked], ["mem|host_contentionPct"])
        picked, missing = catalog.query_groups("esx08 net.usage", vocab, strip=["esx08"]), None
        picked, missing = catalog.match(attrs, picked)
        self.assertEqual([a["key"] for a in picked], ["net|usage_average"])


class TestATurnedDownMetricWordIsNotTheMetric(unittest.TestCase):
    """#1068 QA r1 P1 (checklist shape 1): "(스왑 제외)", "경합 말고 사용률", "경합이 없는데", "스왑 없는 VM 중" turned right answers into
    a resource list or no_metric because the word cleared the key wherever it stood. A turned-down word is no metric."""

    def test_the_six_sentences_of_the_qa_keep_their_keys(self):
        svc = topn_service([], {"values": []})
        self.assertEqual(svc._detect_stat_key("메모리 많이 쓰는 VM top 5 (스왑 제외)"), MEM)
        self.assertEqual(svc._detect_stat_key("스왑 없는 VM 중 메모리 많이 쓰는 VM 5개"), MEM)
        self.assertEqual(svc._detect_stat_key("esx08 메모리 경합 말고 사용률 추이 보여줘"), MEM)
        self.assertEqual(svc._detect_stat_key("esx08 메모리 경합이 없는데 사용률 추이"), MEM)
        self.assertEqual(svc._detect_stat_key("esx08 latency 추이 (swap 제외)"), svc._detect_stat_key("esx08 latency 추이"))
        self.assertIsNotNone(svc._detect_stat_key("esx08 latency 추이 (swap 제외)"))
        self.assertEqual(svc._detect_stat_key("esx08 레디 추이 스왑 말고"), "cpu|readyPct")
        for s in ("esx08 memory usage without swap", "esx08 메모리 사용률 추이, 경합 빼고", "esx08 memory usage trend not contention",
                  "스왑 아니라 메모리 사용률 추이", "esx08 메모리 추이 경합은 제외"):
            with self.subTest(sentence=s):
                self.assertEqual(svc._detect_stat_key(s), MEM, s)

    def test_the_word_said_as_the_metric_still_clears_the_key(self):
        svc = topn_service([], {"values": []})
        for s in ("esx08 메모리 경합 추이", "esx08 스왑 추이 보여줘", "esx08 메모리 경합은 어때", "VM 메모리 스왑 상위 5개",
                  "esx08 사용률 말고 메모리 경합 추이"):                        # the turned-down word is usage, not contention
            with self.subTest(sentence=s):
                self.assertIsNone(svc._detect_stat_key(s), s)

    def test_the_real_ranking_keeps_its_table(self):
        import test_alert_check_chip_384 as T
        out, _ = T.call("ops_query", {"request": "메모리 많이 쓰는 VM top 5 (스왑 제외)"})
        self.assertNotEqual(out.get("error"), "no_metric", out)
        self.assertNotEqual((out.get("used") or {}).get("op_id"), "get_api_resources", out)


class TestTheOpsQueryRankingStopsOnANonTableMetric(unittest.TestCase):
    """#1068 QA r1 P2: "메모리 경합 높은 호스트 top 5" was the host memory usage ranking on base (silently wrong) and, once the
    key was cleared, the kind's resource list with ok:true. Like the trend branch it stops with no_metric."""

    def test_rankings_on_contention_and_swap(self):
        import test_alert_check_chip_384 as T
        for s in ("메모리 경합 높은 호스트 top 5", "CPU 경합 높은 VM 상위 10개", "스왑 많이 쓰는 VM top 5", "메모리 경합 5% 넘는 VM"):
            with self.subTest(sentence=s):
                out, _ = T.call("ops_query", {"request": s})
                self.assertEqual(out.get("error"), "no_metric", out)
                self.assertIn(s, out.get("detail", ""))

    def test_a_usage_ranking_and_a_kind_list_are_untouched(self):
        import test_alert_check_chip_384 as T
        out, _ = T.call("ops_query", {"request": "메모리 사용률 높은 호스트 top 5"})
        self.assertNotEqual(out.get("error"), "no_metric", out)
        out, _ = T.call("ops_query", {"request": "호스트 목록"})
        self.assertNotEqual(out.get("error"), "no_metric", out)


class TestSpellingsAndKoreanNames(unittest.TestCase):

    def test_transliterations_are_the_same_words(self):
        # QA r1 P3-1 (checklist shape 5): base and head both answered usage for these.
        svc = topn_service([], {"values": []})
        for s in ("esx08 메모리 벌루닝 추이", "esx08 메모리 스와핑 추이", "esx08 메모리 컨텐션 추이", "esx08 메모리 오버헤드 추이",
                  "esx08 CPU 코스탑 추이", "esx08 메모리 스왑인 추이"):
            with self.subTest(sentence=s):
                self.assertIsNone(svc._detect_stat_key(s), s)

    def test_a_korean_name_containing_the_word_is_a_name(self):
        # QA r1 P3-3: Korean has no word boundary, so "스왑테스트" must not read as swap.
        svc = topn_service([], {"values": []})
        self.assertEqual(svc._detect_stat_key("스왑테스트 VM 메모리 추이"), MEM)
        self.assertEqual(svc._detect_stat_key("경합서버 CPU 사용률 추이"), HOST_CPU)
        # The word with one particle is the word, but apart from 메모리 it does not take its key (#1188 QA P2-2).
        self.assertEqual(svc._aside_words("스왑이 많은 VM 메모리 추이"), "스왑")
        self.assertEqual(svc._detect_stat_key("스왑이 많은 VM 메모리 추이"), MEM)


class TestACatalogValueOfZeroIsAValue(unittest.TestCase):
    """158 12-14: "esx08 메모리 경합" reached the catalog's Memory|Contention (%) but the host sits at 0 %, and a truth test on the
    values called that "0건(no data)". Zero is data; only None / empty is missing."""

    def test_zero_is_answered_not_reported_as_no_data(self):
        import asyncio
        attr = {"key": "mem|host_contentionPct", "name": "Memory|Contention (%)", "unit": "%", "type": "stat"}
        svc = topn_service([], {"values": []})

        async def catalog_for(kind):
            return [attr]

        async def invoke_api(op_id, **kw):
            return {"data": [{"identifier": "r1", "name": "esx08.rainbow.lab", "kind": "HostSystem"}]}

        async def values(objs, picked):
            return {rid: {a["key"]: 0.0 for a in picked} for rid in objs}

        svc._catalog_for, svc.invoke_api, svc._catalog_values = catalog_for, invoke_api, values
        out = asyncio.run(svc._catalog_query("esx08 메모리 경합", "HostSystem", "esx08", 1500))
        self.assertIsInstance(out, dict)
        self.assertNotIn("0건", json.dumps(out, ensure_ascii=False), out)
        self.assertIn("Contention", json.dumps(out, ensure_ascii=False), out)

        async def no_values(objs, picked):
            return {rid: {} for rid in objs}
        svc._catalog_values = no_values
        out = asyncio.run(svc._catalog_query("esx08 메모리 경합", "HostSystem", "esx08", 1500))
        self.assertIn("0건", json.dumps(out, ensure_ascii=False), out)


if __name__ == "__main__":
    unittest.main()


class TestAskingWhetherThereIsContentionIsNotTurningItDown(unittest.TestCase):
    """#1068 QA r2 P1: "경합 없는지 추이", "아닌지", "아닌가요?" ask whether there is contention; with no end boundary after 없는·아닌 the
    word was read as turned down and memory usage answered again -- the very shape #1059 is about."""

    def test_the_asking_shapes_name_no_key(self):
        svc = topn_service([], {"values": []})
        for s in ("esx08 메모리 경합 없는지 추이 보여줘", "esx08 메모리 경합 아닌지 추이 확인해줘", "esx08 느린 게 메모리 경합 아닌가요? 추이 보여줘",
                  "esx08 메모리 경합이 없는지 지난 7일 추이", "esx08 스왑 없는지 추이 확인", "esx08 메모리 경합 없는가 추이",
                  "esx08 메모리 경합인지 추이 봐줘", "esx08 메모리 경합에서 문제 있는지 추이", "esx08 메모리 경합이랑 사용률 추이"):
            with self.subTest(sentence=s):
                self.assertIsNone(svc._detect_stat_key(s), s)

    def test_the_turned_down_neighbours_keep_their_keys(self):
        svc = topn_service([], {"values": []})
        self.assertEqual(svc._detect_stat_key("메모리 경합 없는 호스트 top 5"), MEM)        # a condition on the objects, QA r2
        self.assertEqual(svc._detect_stat_key("esx08 메모리 경합 말고 사용률 추이"), MEM)
        self.assertEqual(svc._detect_stat_key("메모리 사용률 히트맵 (스왑 제외)"), MEM)
        self.assertEqual(svc._detect_stat_key("esx08 메모리 경합이 없는데 사용률 추이"), MEM)
        self.assertEqual(svc._detect_stat_key("esx08 메모리 경합 아닌데 사용률 추이"), MEM)
        self.assertEqual(svc._detect_stat_key("esx08 메모리 경합률 말고 사용률 추이"), MEM)

    def test_the_real_tool_does_not_answer_usage_for_the_asking_shape(self):
        import test_alert_check_chip_384 as T
        out, _ = T.call("ops_get_metric", {"name": "ks-mgmt-cl01", "request": "ks-mgmt-cl01 메모리 경합 없는지 추이 보여줘"})
        self.assertNotEqual((out.get("used") or {}).get("statKey"), MEM, out)
        self.assertNotIn("메모리 사용률", str(out.get("reply", "")), out)


class TestDerivedFormsOfTheWordAreTheWord(unittest.TestCase):
    """#1068 QA r2 P2: `_KO_END` blocked 경합률·스왑율·압축률·스왑된, so "CPU 경합률 추이" -- the commonest spelling -- answered usage."""

    def test_suffixes_name_no_key(self):
        svc = topn_service([], {"values": []})
        for s in ("esx08 메모리 경합률 추이", "esx08 CPU 경합률 추이 알려줘", "esx08 메모리 압축률 추이", "esx08 메모리 스왑율 추이",
                  "esx08 스왑된 메모리 추이", "esx08 메모리 경합률은 어때", "esx08 메모리 경합량 추이", "esx08 메모리 경합이란 추이"):
            with self.subTest(sentence=s):
                self.assertIsNone(svc._detect_stat_key(s), s)

    def test_korean_names_containing_the_word_are_still_names(self):
        svc = topn_service([], {"values": []})
        self.assertEqual(svc._detect_stat_key("스왑테스트 VM 메모리 추이"), MEM)
        self.assertEqual(svc._detect_stat_key("경합서버 CPU 사용률 추이"), HOST_CPU)
        self.assertEqual(svc._detect_stat_key("압축기 VM 메모리 사용률 추이"), MEM)


class TestAKnownStatKeyIsUsedAsThatKeyOnTheNamedPath(unittest.TestCase):
    """#1068 Codex P2 (server.py): a known statKey in `metric` became its display word and was read back with `_detect_stat_key`;
    12 of the 28 keys came back as another key -- mem|consumed_average (KB) silently became mem|usage_average (%), capacity|usedSpacePct
    became None, vgpu became gpu. The named path now hands the key as given to `_metric_query`; the word is display only.
    The fake lab has no stats operation, so the key is read where `_metric_query` receives it."""

    def _key_handed_over(self, args):
        import test_alert_check_chip_384 as T
        from product_mcp import tools as tools_mod
        seen = {}

        async def fake(self_, request, name, stat_key, budget):
            seen["key"] = stat_key
            return {"ok": True, "used": {"statKey": stat_key}, "reply": "x"}
        real = tools_mod.ToolService._metric_query
        tools_mod.ToolService._metric_query = fake
        try:
            out, _ = T.call("ops_get_metric", args)
        finally:
            tools_mod.ToolService._metric_query = real
        return seen.get("key"), out

    def test_every_key_of_the_word_table_round_trips(self):
        from product_mcp import suggest
        self.assertGreaterEqual(len(suggest._METRIC_WORD), 28)
        for key in suggest._METRIC_WORD:
            with self.subTest(key=key):
                got, out = self._key_handed_over({"name": "ks-mgmt-cl01", "request": "ks-mgmt-cl01 지난 24시간 추이", "metric": key})
                self.assertEqual(got, key, out)

    def test_the_consumed_key_is_not_usage(self):
        got, out = self._key_handed_over({"name": "ks-mgmt-cl01", "request": "지난 24시간", "metric": "mem|consumed_average"})
        self.assertEqual(got, "mem|consumed_average", out)
        self.assertNotEqual(got, MEM)

    def test_an_unknown_key_with_a_name_still_never_falls_to_the_kind_default(self):
        got, out = self._key_handed_over({"name": "ks-mgmt-cl01", "request": "ks-mgmt-cl01 지난 24시간 추이", "metric": "disk|usage_average"})
        self.assertIsNone(got, out)                                   # no metric query at all
        self.assertNotEqual((out.get("used") or {}).get("statKey"), HOST_CPU, out)
        self.assertTrue(out.get("error") or not out.get("ok"), out)

    def test_the_shared_routes_still_read_the_sentence_beside_a_known_key(self):
        # Codex r2 P2: skipping every shared route for a known key turned "ks-mgmt-cl01 에서 VM CPU 사용률 top 5" (scope.ranking_in_named)
        # into the cluster's own metric. The routes are still asked, with the sentence alone -- the field's word ("GPU 사용률") stays
        # out of them, so the vgpu key is not re-read by the GPU route (the fake lab has no cluster relations, so the route itself
        # is read where it is asked).
        import test_alert_check_chip_384 as T
        from product_mcp import tools as tools_mod
        seen = {}

        async def fake_routes(self_, request, name, budget):
            seen["request"] = request
            return None
        real = tools_mod.ToolService._shared_routes
        tools_mod.ToolService._shared_routes = fake_routes
        try:
            T.call("ops_get_metric", {"name": "ks-mgmt-cl01", "request": "ks-mgmt-cl01 에서 VM CPU 사용률 top 5",
                                      "metric": "cpu|capacity_usagepct_average"})
            self.assertIn("vm cpu 사용률 top 5", seen.get("request", "").lower(), seen)
            T.call("ops_get_metric", {"name": "ks-mgmt-cl01", "request": "ks-mgmt-cl01 지난 24시간 추이",
                                      "metric": "vgpu|vgpu_total_compute_utilization"})
            self.assertNotIn("gpu", seen.get("request", "").lower(), seen)
        finally:
            tools_mod.ToolService._shared_routes = real


class TestTheSecondQaRound(unittest.TestCase):
    """#1068 QA r2. (1) A metric field holding a key or words the table does not know answered usage: the catalog's
    abbreviations dropped the unknown part and kept mem / net. (2) A Korean metric word inside a name ("스왑-01")."""

    VOCAB = frozenset({"memory", "contention", "usage", "swapped", "balloon", "network", "rate", "cpu", "mhz"})
    ATTRS = [{"key": "mem|usage_average", "name": "Memory|Usage (%)", "unit": "%", "type": "stat"},
             {"key": "mem|host_contentionPct", "name": "Memory|Contention (%)", "unit": "%", "type": "stat"},
             {"key": "net|usage_average", "name": "Network|Usage Rate (KBps)", "unit": "KBps", "type": "stat"}]

    def test_an_abbreviation_beside_an_unknown_word_is_not_spelled_out(self):
        for q in ("esx08 net errors", "esx08 지난 24시간 추이 net|droppedpct", "esx08 mem|swapused_average", "esx08 net|errorsrx",
                  "esx08 mem|vmmemctl_average 추이"):
            with self.subTest(sentence=q):
                groups = catalog.query_groups(q, self.VOCAB, strip=["esx08"])
                self.assertNotIn(frozenset({"network"}), [g[1] for g in groups], groups)
                self.assertNotIn(frozenset({"memory"}), [g[1] for g in groups], groups)

    def test_the_abbreviations_the_first_round_fixed_still_read(self):
        for q, want in (("esx08 net.usage", "network"), ("esx08 mem.contention", "memory"), ("esx08 mem contention", "memory"),
                        ("esx08 net usage 추이", "network"), ("esx08 net 사용량", "network")):
            with self.subTest(sentence=q):
                groups = catalog.query_groups(q, self.VOCAB, strip=["esx08"])
                self.assertIn(frozenset({want}), [g[1] for g in groups], groups)

    def _catalog(self, request):
        import asyncio
        svc = topn_service([], {"values": []})
        attrs = self.ATTRS

        async def catalog_for(kind):
            return attrs

        async def invoke_api(op_id, **kw):
            return {"data": [{"identifier": "r1", "name": "esx08.rainbow.lab", "kind": "HostSystem"}]}

        async def values(objs, picked):
            return {rid: {a["key"]: 1.5 for a in picked} for rid in objs}

        svc._catalog_for, svc.invoke_api, svc._catalog_values = catalog_for, invoke_api, values
        return asyncio.run(svc._catalog_query(request, "HostSystem", "esx08", 1500))

    def test_a_stat_key_is_matched_against_the_catalog_keys_as_it_is(self):
        out = self._catalog("esx08 지난 24시간 추이 mem|host_contentionPct")
        said = json.dumps(out, ensure_ascii=False)
        self.assertIn("Contention", said, out)
        self.assertNotIn("Usage", said, out)

    def test_a_stat_key_the_catalog_lacks_is_no_answer(self):
        for key in ("mem|swapused_average", "mem|vmmemctl_average", "net|droppedPct", "net|errorsRx"):
            with self.subTest(key=key):
                self.assertIsNone(self._catalog(f"esx08 지난 24시간 추이 {key}"))

    def test_words_still_find_their_item(self):
        said = json.dumps(self._catalog("esx08 메모리 경합"), ensure_ascii=False)
        self.assertIn("Contention", said)

    def test_a_korean_metric_word_inside_a_name_is_a_name(self):
        svc = topn_service([], {"values": []})
        self.assertEqual(svc._detect_stat_key("스왑-01 메모리 추이"), MEM)
        self.assertEqual(svc._detect_stat_key("스왑01 메모리 추이"), MEM)
        self.assertEqual(svc._detect_stat_key("vm-경합 메모리 사용률 추이"), MEM)
        self.assertEqual(svc._detect_stat_key("swap-01 메모리 추이"), MEM)
        for s in ("esx08 스왑 추이", "esx08 메모리 경합 추이", "esx08 메모리 경합률 추이", "(스왑) 추이"):
            with self.subTest(sentence=s):
                self.assertIsNone(svc._detect_stat_key(s), s)


class TestACurrentValueIsNotCalledATrend(unittest.TestCase):
    """카탈로그는 지금 값만 읽는다: 추이나 기간을 물은 문장에는 그렇다고 첫 줄에 적는다. / The catalogue reads current values only."""
    SAID = "추이·기간이 아니라 현재 값입니다(current value, not a trend)."
    HOSTS = 40

    def ask(self, request, name="", cap=2_800):
        svc = topn_service([], {"values": []})
        svc.config = dataclasses.replace(svc.config, max_response_chars=cap)
        attr = {"key": "mem|swapused_average", "name": "Memory|Swap Used", "unit": "KB", "type": "stat"}
        objs = {f"h{i}": f"esx{i:02d}" for i in range(self.HOSTS)} if not name else {"h8": name}
        values = {rid: {attr["key"]: 1.5} for rid in objs}
        return svc._catalog_reply("호스트", objs, [attr], values, None, request=request)

    def first(self, request, **kw):
        return self.ask(request, **kw)["reply"].splitlines()[0]

    def test_a_trend_or_a_period_says_so(self):
        for q in ("esx08 스왑 추이", "esx08 메모리 swap 지난 7일", "esx08 swap 어제", "esx08 스왑 추이 전체 기간", "esx08 swap trend", "esx08 지난 7일 CPU 말고 스왑"):
            self.assertIn(self.SAID, self.first(q, name="esx08"), q)

    def test_without_either_nothing_is_added(self):
        for q in ("esx08 스왑", "esx08 현재 스왑 값", "esx08 swap 사용량 알려줘", "esx08 스왑 추이 말고 현재 값", "esx08 스왑 지난 7일 말고 지금"):
            self.assertNotIn("not a trend", self.first(q, name="esx08"), q)

    def test_the_whole_period_remark_does_not_say_it_again(self):
        q = "esx08 스왑 추이 전체 기간"
        out = self.ask(q, name="esx08")
        topn_service([], {"values": []})._say_whole_period_not_applied(q, out, None)
        self.assertIn(self.SAID, out["reply"])
        self.assertNotIn("적용하지 않음", out["reply"])

    def test_its_room_is_kept_and_the_cap_holds(self):
        from product_mcp.tools import wire_len
        for cap in (700, 1_000, 1_200, 1_500, 2_800):
            out = self.ask("호스트 스왑 추이", cap=cap)
            self.assertIn(self.SAID, out["reply"].splitlines()[0], cap)
            self.assertLessEqual(wire_len(out), cap)

    def test_an_uptime_keeps_its_own_remark(self):
        svc = topn_service([], {"values": []})
        attr = {"key": "sys|uptime_latest", "name": "System|Uptime", "unit": "Second(s)", "type": "stat"}
        out = svc._catalog_reply("호스트", {"h": "esx08"}, [attr], {"h": {attr["key"]: 90_000}}, None, request="esx08 업타임 지난 7일")
        self.assertEqual(out["reply"].splitlines()[0].count("current value"), 1, out["reply"])
        self.assertNotIn("not a trend", out["reply"])
        out = svc._catalog_reply("호스트", {"h": "esx08"}, [attr], {"h": {attr["key"]: 90_000}}, None, request="esx08 호스트를 한 달째 재부팅 안 했는데 가동 시간")
        self.assertNotIn("not a trend", out["reply"])
