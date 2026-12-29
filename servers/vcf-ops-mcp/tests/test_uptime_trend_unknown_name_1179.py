"""#1179 items 1 and 2 (B, 158 12-23; manager decision 12-23), with the follow-ups of #1180's QA and Codex on #1167.

1. "esx08 업타임 추이" answered the CPU usage trend: the trend word sent the sentence to the metric trend route, where the host
   kind's default metric answered. Uptime is not drawn as a trend -- the value now is answered and the first line says so.
2. "esxi01 업타임" / "without-vm01 업타임": the "esxi" / "vm" inside the name was read as the kind word, so a name Operations does
   not hold was dropped and the whole host / VM table answered as if for it. The kind word is read outside the name; the name
   is said to be absent, and a failed lookup is said to be unread, not absent.
3. Words: "가동 일수", "가동일수", "업 타임"; endings the named-sentence list lacked ("보여줘요", "알려줘요", "되나요", "어때", "정보").

The fake lab answers no name lookup (it lists by kind only), so a name the lab holds is "absent" to it too; the tests below
build their own answer for the lookup where it matters."""
import asyncio
import time
import unittest

import test_uptime_allow_r8_1131 as C
from product_mcp import catalog, uptime

NO_TREND = "추이로 보여 주지 않습니다"


def ask(q, **kw):
    return C.ask(q)


class TestAnUptimeTrendIsTheValueNow(unittest.TestCase):

    def test_the_sentences_of_158_answer_uptime_not_cpu(self):
        for q in ("esx08 호스트 업타임 추이", "호스트 업타임 추이", "호스트 업타임 추세 보여줘", "ESXi uptime trend"):
            with self.subTest(sentence=q):
                out = ask(q)
                reply = str(out.get("reply") or "")
                self.assertIn(NO_TREND, reply.splitlines()[0], out)
                self.assertIn("System Uptime", reply, out)
                self.assertNotIn("CPU", reply, out)

    def test_the_trend_word_is_taken_off_only_from_an_uptime_sentence(self):
        self.assertEqual(uptime.without_trend("esx08 업타임 추이"), "esx08 업타임")
        self.assertEqual(uptime.without_trend("esx08 호스트 업타임 추이를 보여줘"), "esx08 호스트 업타임 보여줘")
        self.assertEqual(uptime.without_trend("host uptime trend"), "host uptime")
        for q in ("esx08 업타임", "esx08 CPU 사용률 추이", "호스트 목록", "트렌드마이크로 VM 목록"):
            with self.subTest(sentence=q):
                self.assertIsNone(uptime.without_trend(q), q)

    def test_a_sentence_naming_a_table_metric_keeps_its_trend(self):
        # "업타임 긴 호스트 CPU 사용률 추이" asks a CPU trend; the uptime word only qualifies the hosts.
        out = ask("esx08 호스트 CPU 사용률 추이 업타임 말고")
        self.assertNotIn(NO_TREND, str(out.get("reply") or out.get("suggested_reply") or ""), out)

    def test_a_plain_uptime_sentence_has_no_such_line(self):
        out = ask("호스트 업타임")
        self.assertNotIn(NO_TREND, str(out.get("reply") or ""), out)

    def test_the_metric_reader_gives_no_default_for_an_uptime_word(self):
        svc = C.ToolService(C.Config(api_host="ops", api_user="u", api_password="p"), C._INDEX[0] if C._INDEX else None, C.CorpusLab())
        for q in ("esx08 업타임 추이", "esx08 가동 시간 추이", "esx08 uptime trend"):
            with self.subTest(sentence=q):
                self.assertIsNone(svc._detect_stat_key(q), q)
        self.assertIsNotNone(svc._detect_stat_key("esx08 지난 24시간 추이"))          # the kind default is untouched


class TestANameOperationsDoesNotHoldIsSaidToBeAbsent(unittest.TestCase):

    def test_the_two_sentences_of_the_decision(self):
        for q, name in (("esxi01 업타임", "esxi01"), ("without-vm01 업타임", "without-vm01"), ("esxi-01 가동 시간", "esxi-01")):
            with self.subTest(sentence=q):
                out = ask(q)
                self.assertEqual(out.get("error"), "not_found", out)
                self.assertIn(name, out.get("suggested_reply", ""), out)
                self.assertIn("없습니다", out.get("suggested_reply", ""), out)
                self.assertFalse(out.get("reply"), out)

    def test_a_kind_word_said_outside_a_name_keeps_mains_table(self):
        for q in ("호스트 업타임", "VM 업타임", "esxi 업타임", "esx08 호스트 업타임", "vm-uptime 보여줘", "vm_uptime 목록"):
            with self.subTest(sentence=q):
                out = ask(q)
                self.assertNotEqual(out.get("error"), "not_found", out)

    def test_a_failed_lookup_is_not_read_rather_than_absent(self):
        class Failing(C.CorpusLab):
            async def send(self, prepared):
                q = prepared.query or {}
                if q.get("name") and not q.get("resourceKind"):
                    return 500, {"message": "internal error"}, {}
                return await super().send(prepared)

        if not C._INDEX:
            C.ask("호스트 업타임")
        svc = C.ToolService(C.Config(api_host="ops", api_user="u", api_password="p", max_response_chars=2800), C._INDEX[0], Failing())
        out = asyncio.run(svc.query(request="esxi01 업타임", name="")) or {}
        said = str(out.get("suggested_reply") or out.get("reply") or "")
        self.assertIn("실패", said, out)
        self.assertNotIn("없습니다(not found)", said, out)
        self.assertNotIn("System Uptime", said, out)


class TestTheWordsAndEndings(unittest.TestCase):

    def test_three_more_ways_to_say_uptime(self):
        for q in ("esx08 가동 일수", "esx08 가동일수", "호스트 업 타임"):
            with self.subTest(sentence=q):
                self.assertTrue(uptime.asked(q), q)
        self.assertEqual(catalog.SYNONYMS["가동 일수"], catalog.SYNONYMS["가동 시간"])
        self.assertEqual(catalog.SYNONYMS["가동일수"], catalog.SYNONYMS["가동 시간"])
        self.assertNotIn("업 타임", catalog.SYNONYMS)          # read in query_groups, not as a substring key (#1192 QA U-3)

    def test_the_endings_codex_named_read_the_name(self):
        for q in ("esx08 호스트 업타임 보여줘요", "esx08 업타임 알려줘요", "esx08 호스트 업타임 얼마나 되나요", "esx08 업타임 확인해 주세요",
                  "esx08 업타임 어때", "esx08 호스트 업타임 정보", "esx08 업타임 좀 보여줄래", "esx08 업타임 몇 일째야"):
            with self.subTest(sentence=q):
                self.assertEqual(uptime.named(q), "esx08", q)

    def test_sentences_that_say_more_are_still_not_named(self):
        for q in ("esx08 업타임 말고 상태", "esx08 빼고 호스트 업타임", "esx08 업타임 알림 있어?", "esx08 esx09 업타임"):
            with self.subTest(sentence=q):
                self.assertEqual(uptime.named(q), "", q)


def service(lab):
    if not C._INDEX:
        C.ask("호스트 업타임")
    return C.ToolService(C.Config(api_host="ops", api_user="u", api_password="p", max_response_chars=2800), C._INDEX[0], lab)


def said(out):
    return str(out.get("reply") or out.get("suggested_reply") or out.get("detail") or "")


class TestAnotherMetricBesideTheUptimeKeepsItsTrend(unittest.TestCase):
    """QA r1 of #1192, U-1: only a two-word phrase ("CPU 사용률") counted as another metric, so a CPU trend asked beside the
    uptime word was answered with "not shown as a trend" and the uptime now."""

    def test_the_sentences_of_the_qa_are_not_answered_as_uptime(self):
        for q in ("업타임 긴 호스트 CPU 추이", "업타임 긴 호스트 CPU 추이 지난 7일", "호스트 CPU 추이랑 업타임", "esx08 CPU 추이랑 업타임",
                  "esx08 업타임이랑 CPU 추이", "업타임 긴 호스트 메모리 추이", "호스트 업타임과 디스크 추이", "host uptime and cpu trend"):
            with self.subTest(sentence=q):
                self.assertTrue(uptime.other_metric(q), q)
                self.assertNotIn(NO_TREND, said(ask(q)), q)

    def test_the_metric_reader_reads_the_metric_said_beside(self):
        svc = service(C.CorpusLab())
        for q in ("esx08 CPU 추이랑 업타임", "esx08 업타임이랑 CPU 추이", "호스트 CPU 추이랑 업타임"):
            with self.subTest(sentence=q):
                self.assertIsNotNone(svc._detect_stat_key(q), q)                 # it was None: no_match

    def test_an_uptime_trend_alone_is_still_the_value_now(self):
        for q in ("esx08 호스트 업타임 추이", "호스트 업타임 지난 7일 추이", "호스트 업타임 추이", "ESXi uptime trend"):
            with self.subTest(sentence=q):
                self.assertFalse(uptime.other_metric(q), q)
                self.assertIn(NO_TREND, said(ask(q)), q)

    def test_a_word_inside_a_name_is_no_metric(self):
        for q in ("ks-mem-01 업타임 추이", "disk01 업타임 추이", "net-gw.rainbow.lab 업타임 추이", "cpu-test 업타임"):
            with self.subTest(sentence=q):
                self.assertFalse(uptime.other_metric(q), q)


class Named(C.CorpusLab):
    """A lab that answers the lookup by name the way Operations does: every object whose name holds the text asked, at
    most 100 of them. (The corpus lab answers no such lookup.)"""

    def __init__(self, names):
        super().__init__()
        self.held = [C.T.res(f"n{i}", n, "VirtualMachine") for i, n in enumerate(names)]

    async def send(self, prepared):
        q = prepared.query or {}
        name = q.get("name")
        name = name[0] if isinstance(name, list) else name
        if name and not q.get("resourceKind"):
            return 200, {"resourceList": [r for r in self.held if name.lower() in r["resourceKey"]["name"].lower()][:100]}, {}
        return await super().send(prepared)


class TestAnObjectOperationsHoldsIsNotCalledAbsent(unittest.TestCase):
    """QA r1 of #1192, U-2: three existing VMs were answered "Operations 에 없습니다"."""

    def answer(self, q, names):
        return asyncio.run(service(Named(names)).query(request=q, name="")) or {}

    def test_a_vm_asked_by_its_fqdn(self):
        out = self.answer("ks-vm-gw01.rainbow.lab 업타임", ["ks-vm-gw01"])
        self.assertNotEqual(out.get("error"), "not_found", out)
        self.assertNotIn("없습니다(not found)", said(out), out)

    def test_a_vm_whose_name_carries_a_tag(self):
        for held in ("web-vm-01 [2026-12-01]", "web-vm-01 (old)"):
            with self.subTest(held=held):
                out = self.answer("web-vm-01 업타임", [held])
                self.assertNotEqual(out.get("error"), "not_found", out)
                self.assertNotIn("없습니다(not found)", said(out), out)

    def test_a_list_cut_at_100_is_not_confirmed_rather_than_absent(self):
        names = [f"big-vm-1{i:02d}" for i in range(120)] + ["big-vm-1"]          # the one asked is the 121st
        out = self.answer("big-vm-1 업타임", names)
        self.assertNotEqual(out.get("error"), "not_found", out)
        self.assertNotIn("없습니다(not found)", said(out), out)
        self.assertIn("일부만 읽었습니다", said(out), out)
        self.assertIn("확인하지 못했습니다", said(out), out)
        self.assertNotIn("System Uptime", said(out), out)

    def test_a_name_no_object_has_is_still_absent(self):
        for q, name, names in (("esxi01 업타임", "esxi01", []), ("without-vm01 업타임", "without-vm01", ["with-vm01", "without-vm011"]),
                               ("web-vm-01 업타임", "web-vm-01", ["web-vm-011 [2026-12-01]"])):
            with self.subTest(sentence=q):
                out = self.answer(q, names)
                self.assertEqual(out.get("error"), "not_found", out)
                self.assertIn(name, out.get("suggested_reply", ""), out)

    def test_the_state_is_returned_not_kept_on_the_service(self):
        svc = service(Named(["web-vm-01 [2026-12-01]"]))
        self.assertEqual(asyncio.run(svc._name_held("web-vm-01")), "found")
        self.assertEqual(asyncio.run(svc._name_held("nothing-vm09")), "absent")
        self.assertFalse(hasattr(svc, "_kinds_unread"))


class TestATimeoutIsNoUptime(unittest.TestCase):
    """QA r1 of #1192, U-3: the spaced "업 타임" also matched inside "작업 타임아웃"."""

    def test_the_word_reader(self):
        for q in ("호스트 작업 타임아웃 보여줘", "VM 작업 타임아웃 있어?", "작업타임아웃", "esx08 작업 타임 아웃"):
            with self.subTest(sentence=q):
                self.assertFalse(uptime.asked(q), q)
        for q in ("호스트 업 타임 알려줘", "esx08 업 타임", "호스트 업타임", "esx08의 업타임", "업 타임 긴 호스트"):
            with self.subTest(sentence=q):
                self.assertTrue(uptime.asked(q), q)

    def test_the_timeout_sentences_are_not_the_uptime_table(self):
        for q in ("호스트 작업 타임아웃 보여줘", "VM 작업 타임아웃 있어?"):
            with self.subTest(sentence=q):
                self.assertNotIn("System Uptime", said(ask(q)), q)

    def test_the_spaced_word_still_answers_uptime(self):
        for q in ("호스트 업 타임 알려줘", "ESXi 호스트 업 타임 보여줘"):
            with self.subTest(sentence=q):
                self.assertIn("System Uptime", said(ask(q)), q)

    def test_the_spaced_word_answers_as_the_word_written_together(self):
        # The lab answers no name lookup, so "esx08 업타임" itself is no_match there: the spaced form is held to the same answer.
        for q in ("호스트 업 타임 알려줘", "esx08 업 타임", "VM 업 타임", "업 타임 긴 호스트 3대"):
            with self.subTest(sentence=q):
                self.assertEqual(said(ask(q)), said(ask(q.replace("업 타임", "업타임"))), q)


class TestATrendWordInsideANameStays(unittest.TestCase):
    """Codex on #1192: "trend-vm01 업타임" became "-vm01 업타임" and lost its name."""

    def test_the_name_is_not_cut(self):
        for q in ("trend-vm01 업타임", "vm-trend 업타임", "vm.trend.lab 업타임", "트렌드마이크로 VM 업타임"):
            with self.subTest(sentence=q):
                self.assertIsNone(uptime.without_trend(q), q)
        self.assertEqual(uptime.without_trend("trend-vm01 업타임 추이"), "trend-vm01 업타임")
        self.assertEqual(uptime.without_trend("호스트 업타임 트렌드를 보여줘"), "호스트 업타임 보여줘")
        self.assertEqual(uptime.without_trend("host uptime trends"), "host uptime")


class TestTheTrendIsUptimesOnlyWhereItStandsBesideIt(unittest.TestCase):
    """QA r2 of #1192: a list of metric words let the words outside it through ("트래픽", "대역폭", "프로비저닝", "부하"), and the trend asked
    was lost to the uptime table. The place of the trend word is read instead."""

    def test_the_trend_of_another_thing_keeps_its_metric(self):
        svc = service(C.CorpusLab())
        cpu, net = "cpu|capacity_usagepct_average", "net|usage_average"
        for q, key in (("업타임 긴 호스트 트래픽 추이", net), ("업타임 긴 호스트 대역폭 추이", net), ("업타임 긴 호스트 bandwidth 추이", net), ("esx08 트래픽 추이랑 업타임", net),
                       ("esx08 대역폭 추이랑 업타임", net), ("esx08 트래픽이랑 업타임 추이", net), ("업타임 긴 호스트 프로비저닝 추이", "diskspace|provisioned"),
                       ("업타임 긴 호스트 부하 추이", cpu), ("업타임 긴 호스트 성능 추이", cpu), ("업타임 긴 호스트 리소스 추이", cpu), ("호스트 부하랑 업타임 추이", cpu),
                       ("호스트 부하, 업타임 추이", cpu), ("호스트 업타임 추이랑 부하", cpu), ("업타임 추이 말고 호스트 부하 추이", cpu), ("호스트 CPU, 업타임 추이", cpu)):
            with self.subTest(sentence=q):
                self.assertEqual(svc._detect_stat_key(q), key)
                self.assertNotIn(NO_TREND, said(ask(q)))
                self.assertNotIn("System Uptime", said(ask(q)))

    def test_a_period_or_a_particle_between_the_two_is_still_uptimes(self):
        svc = service(C.CorpusLab())
        for q in ("호스트 업타임 추이", "호스트 업타임 지난 7일 추이", "VM 업타임 추이", "호스트 가동일수 추이", "호스트 업타임의 추이", "호스트 업타임이 지난 한 달간 추이", "호스트 업타임 일별 추이", "호스트 업타임 변화 추이",
                  "호스트 업타임 12월 1일부터 12월 20일까지 추이", "ESXi uptime trend", "ESXi uptime last 7 days trend", "trend of host uptime", "호스트 업타임 추이와 현재 값"):
            with self.subTest(sentence=q):
                self.assertIsNone(svc._detect_stat_key(q))
                self.assertIn(NO_TREND, said(ask(q)))
                self.assertIn("System Uptime", said(ask(q)))
        self.assertIsNone(svc._detect_stat_key("호스트 업타임 변화"))                  # the default, CPU usage, on main

    def test_an_answer_that_is_not_uptime_is_not_said_to_be(self):
        for q in ("호스트 업타임이랑 알림 추이", "호스트 업타임 추이랑 알림", "호스트 업타임 추이 알림 있어?"):
            with self.subTest(sentence=q):
                self.assertIn("알람", said(ask(q)))
                self.assertNotIn(NO_TREND, said(ask(q)))

    def test_a_version_is_no_name(self):
        for q in ("ESXi-8.0 업타임", "ESXi-8.0U3 업타임", "esxi8.0.3 업타임"):
            with self.subTest(sentence=q):
                self.assertEqual(said(ask(q)), said(ask("ESXi 업타임")))
        for name in ("esxi01", "esxi-01", "esxi-8", "without-vm01", "esxi-8.0.lab"):
            self.assertFalse(uptime.is_product_version(name), name)

    def test_a_long_sentence_is_read_in_time(self):
        for piece in ("업타임 ", "업타임 추이 ", "지난 7일 ", "trend of ", " ", "랑 "):
            began = time.perf_counter()
            uptime.trend_is_uptimes("업타임 " + piece * (4000 // len(piece)) + "쀍")
            self.assertLess(time.perf_counter() - began, 1.0, piece)


if __name__ == "__main__":
    unittest.main()
