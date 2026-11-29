"""#589: "sc-fill01 지난 7일 디스크 쓰기 지연 추이" 가 쓰기 처리량(virtualDisk|write_average)으로 답했다.

159(11-13)에서 같은 VM 의 느려짐 답은 디스크 쓰기 지연을 1.28 ms 라고 했는데, 추이 답은 24.21 을 이름
"virtualDisk/write_average", 단위 "-" 로 냈다. 물은 것과 다른 지표인데 답은 그 말을 하지 않았다.
The trend question about write latency answered with write throughput, unlabeled and without a unit.
"""
import asyncio
import unittest

import test_slowdown as lab
import test_smoke as smoke
from product_mcp import suggest
from product_mcp.api_client import unit_of
from product_mcp.tools import wire_len

WRITE_LAT = "virtualDisk:Aggregate of all instances|totalWriteLatency_average"
READ_LAT = "virtualDisk:Aggregate of all instances|totalReadLatency_average"


class TestLatencyIsNotThroughput(unittest.TestCase):

    def setUp(self):
        self.svc = lab.lab()

    def test_write_and_read_latency_have_their_own_keys(self):
        for q, want in (("sc-fill01 지난 7일 디스크 쓰기 지연 추이", WRITE_LAT),
                        ("sc-fill01 디스크 읽기 지연 추이", READ_LAT),
                        ("db-01 쓰기지연", WRITE_LAT),
                        ("sc-fill01 disk write latency trend", WRITE_LAT),
                        ("sc-fill01 disk read latency", READ_LAT)):
            with self.subTest(q=q):
                self.assertEqual(self.svc._detect_stat_key(q), want)

    def test_iops_is_not_throughput_either(self):
        self.assertEqual(self.svc._detect_stat_key("sc-fill01 디스크 쓰기 IOPS 추이"),
                         "virtualDisk:Aggregate of all instances|numberWriteAveraged_average")
        self.assertEqual(self.svc._detect_stat_key("sc-fill01 디스크 읽기 iops"),
                         "virtualDisk:Aggregate of all instances|numberReadAveraged_average")

    def test_the_neighbours_keep_their_keys(self):
        # 처리량·합친 지연·호스트 latency 는 전과 같다 / throughput, total latency and the bare word are unchanged
        for q, want in (("sc-fill01 디스크 쓰기 추이", "virtualDisk|write_average"),
                        ("sc-fill01 디스크 읽기 추이", "virtualDisk|read_average"),
                        ("sc-fill01 디스크 지연 추이", "virtualDisk:Aggregate of all instances|totalLatency"),
                        ("esx08 latency 추이", "datastore:Aggregate of all instances|totalLatency_average"),
                        ("esx08 데이터스토어 지연", "datastore:Aggregate of all instances|totalLatency_average")):
            with self.subTest(q=q):
                self.assertEqual(self.svc._detect_stat_key(q), want)

    def test_the_key_follows_the_kind_of_object(self):
        f = self.svc._latency_key_for_kind
        self.assertEqual(f(WRITE_LAT, "VirtualMachine"), WRITE_LAT)
        self.assertEqual(f(WRITE_LAT, "HostSystem"), "datastore:Aggregate of all instances|totalWriteLatency_average")
        self.assertEqual(f(READ_LAT, "HostSystem"), "datastore:Aggregate of all instances|totalReadLatency_average")
        self.assertEqual(f(WRITE_LAT, "Datastore"), "datastore|totalWriteLatency_average")

    def test_name_and_unit_say_what_the_number_is(self):
        self.assertEqual(suggest.metric_word(WRITE_LAT), "디스크 쓰기 지연")
        self.assertEqual(unit_of(WRITE_LAT), "ms")
        self.assertEqual(suggest.metric_word("virtualDisk|write_average"), "디스크 쓰기 처리량")
        self.assertEqual(unit_of("virtualDisk|write_average"), "KBps")
        self.assertEqual(unit_of("virtualDisk:Aggregate of all instances|numberWriteAveraged_average"), "IOPS")
        # QA 593-2: every name a latency answer can open with reads back as the same family, whatever the kind --
        # no kind word ("데이터스토어 …") that would turn the chip's object into a datastore.
        for key in ("datastore:Aggregate of all instances|totalWriteLatency_average", "datastore|totalWriteLatency_average"):
            word = suggest.metric_word(key)
            self.assertEqual(word, "디스크 쓰기 지연")
            self.assertEqual(self.svc._detect_stat_key(f"esx09의 지난 24시간 {word} 추이는?"), WRITE_LAT)
            self.assertIn(word, suggest._METRIC_EN)
        # 다른 usage_average·latency 는 그대로 / the older units did not move
        self.assertEqual(unit_of("cpu|usage_average"), "%")
        self.assertEqual(unit_of("datastore|totalLatency_average"), "ms")


class TestTheTrendAnswer(unittest.TestCase):
    """대역(test_smoke.RoutedClient): VM db-01, (대상, 키)가 맞을 때만 값을 준다 -- 쓰기 지연 4 ms 안팎, 처리량 24.2.
    The stand-in answers only the exact (object, key): write latency about 4 ms, throughput 24.2."""

    VM = {"identifier": "v1", "resourceKey": {"name": "db-01", "resourceKindKey": "VirtualMachine",
                                              "adapterKindKey": "VMWARE"}}

    def ask(self, q, cap=None):
        svc = smoke.metric_service([self.VM], [], {("v1", WRITE_LAT): [4.0, 4.5, 3.5, 4.0] * 7,
                                                   ("v1", "virtualDisk|write_average"): [24.2] * 28})
        if cap:
            svc.config.max_response_chars = cap
        return asyncio.run(svc.query(q)), svc

    def test_the_write_latency_trend_reads_latency(self):
        out, svc = self.ask("db-01 지난 7일 디스크 쓰기 지연 추이")
        reply = out["reply"]
        self.assertIn("db-01 디스크 쓰기 지연", reply.splitlines()[0])
        self.assertIn("| ms |", reply)
        self.assertNotIn("write_average", reply)
        self.assertNotIn("24.2", reply)

    def test_the_throughput_question_still_reads_throughput_and_says_so(self):
        out, _ = self.ask("db-01 지난 7일 디스크 쓰기 추이")
        self.assertIn("db-01 디스크 쓰기 처리량", out["reply"].splitlines()[0])
        self.assertIn("KBps", out["reply"])

    def test_the_chips_stay_on_the_object(self):
        out, _ = self.ask("db-01 지난 7일 디스크 쓰기 지연 추이")
        chips = [str(c) for c in (out.get("next") or [])]
        self.assertTrue(any("db-01" in c and "디스크 읽기 지연" in c for c in chips), chips)
        self.assertFalse(any("CPU ready" in c for c in chips), chips)             # QA 593-3: no VM-only pair
        self.assertFalse(any("( trend" in c for c in chips), chips)               # an empty English half

    def test_the_answer_fits_the_operating_cap(self):
        out, _ = self.ask("db-01 지난 7일 디스크 쓰기 지연 추이", cap=1500)
        self.assertLessEqual(wire_len(out), 1500)


class TestAVsanDatastoreStillClimbs(unittest.TestCase):
    """독립 QA 593-1: 이름에 "vsan" 이 없는 vSAN 데이터스토어의 "write latency 추이" 는 부모 vSAN Cluster 의 값이다.
    새 낱말이 먼저 맞아 데이터스토어 객체에 물었고 "측정값 0개" 가 됐다(main 은 부모로 올라가 답했다).
    A vSAN datastore's latency lives on its parent vSAN Cluster; the new words skipped that climb."""

    DS = {"identifier": "d1", "resourceKey": {"name": "ds-shared01", "resourceKindKey": "Datastore",
                                              "adapterKindKey": "VMWARE"}}
    PARENT = {"identifier": "vs1", "resourceKey": {"name": "vSAN Cluster(ks-mgmt-cl01)",
                                                   "resourceKindKey": "VirtualSANDCCluster", "adapterKindKey": "VirtualAndPhysicalSANAdapter"}}

    def ask(self, q):
        svc = smoke.metric_service([self.DS], [self.PARENT], {
            ("vs1", "vsan|performance|latencyAvgWrite"): [2.0, 2.5] * 14,
            ("vs1", "vsan|performance|latencyAvgRead"): [1.0, 1.5] * 14})
        return asyncio.run(svc.query(q))

    def test_write_and_read_latency_come_from_the_vsan_cluster(self):
        for q, lo in (("ds-shared01 write latency 지난 7일", "2.0"), ("ds-shared01 디스크 쓰기 지연 지난 7일", "2.0"),
                      ("ds-shared01 read latency 지난 7일", "1.0"), ("ds-shared01 읽기 지연 지난 7일", "1.0")):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertNotIn("error", out, str(out)[:200])
                self.assertIn("vSAN Cluster(ks-mgmt-cl01)", out["reply"] + str(out.get("note")))
                self.assertIn(lo, out["reply"])


if __name__ == "__main__":
    unittest.main()
