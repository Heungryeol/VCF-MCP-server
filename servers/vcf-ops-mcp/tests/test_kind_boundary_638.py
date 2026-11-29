"""#638 (안 B) -- 영문 종류 낱말은 낱말로 서 있을 때만 종류다.

`_detect_resource_kind` 가 `_RESOURCE_KINDS` 의 낱말을 부분 문자열로 찾아 "VMkernel"·"vMotion"·"vmk0"·"VMware" 의 "vm" 이 VM,
"hostd"·"hostname" 의 "host" 가 호스트, "DCUI"·"dc01"·"SDDC" 의 "dc" 가 데이터센터, 이름 조각 "esxi-01" 이 호스트였다. 지표 경로는
그 힌트로 이름이 겹친 다른 종류의 객체를 골라 "esx08 지난 24시간 CPU 사용률 추이 VMkernel" 이 VM esx08-holodeck-911 의 값을
"esx08 CPU 사용률" 로 냈고(리뷰 636-3), 목록 경로는 "VMkernel 어댑터 목록"·"SDDC Manager 상태" 에 VM·데이터센터 전체 목록을 냈다.
#638 (option B): an English kind word is a kind only when it stands as a word. Matched as substrings, "VMkernel",
"vMotion", "vmk0", "VMware" were VM, "hostd"/"hostname" host, "DCUI"/"dc01"/"SDDC" datacenter and the name piece
"esxi-01" host; the metric path then read another kind's object sharing the name (review 636-3), and the list path
answered "VMkernel 어댑터 목록" / "SDDC Manager 상태" with every VM / datacenter.
"""
from __future__ import annotations

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from test_slowdown import lab_service, run                 # noqa: E402
from test_slowdown_name_623 import Lab159                  # noqa: E402
from product_mcp.tools import ToolService                  # noqa: E402

VM, HOST, DC = "VirtualMachine", "HostSystem", "Datacenter"
DS, CL, PG, RP = "Datastore", "ClusterComputeResource", "DistributedVirtualPortgroup", "ResourcePool"


def svc():
    return ToolService.__new__(ToolService)


class TestAWordInsideAnotherIsNoKind(unittest.TestCase):
    def test_product_words_and_name_pieces_name_no_kind(self):
        for sentence in ("vMotion 실패", "esx08 vMotion 실패 원인", "VMkernel 어댑터 목록", "vmk0 MTU",
                         "esx08 vmk1 MTU 바뀐 기록", "VMware Tools 상태", "VMware 인프라 보여줘", "VMFS 용량",
                         "hostd 로그", "esx08 hostname 바꿨어", "DCUI 접속 안돼", "vdc 목록", "SDDC Manager 상태",
                         "dc01 CPU 사용률", "esxi-01 CPU 사용률", "esxi-01.rainbow.lab CPU 사용률 추이",
                         "bvx-testvm01 정보 전부 알려줘", "vmk-jump01 CPU 사용률 추이", "kubernetes-cluster-2zt4 상태",
                         "esx10-datastore-bay9 사용률 추이", "vsanDatastore 사용률", "OPS_HOST is not set",
                         "esx08 지난 24시간 CPU 사용률 추이 VMkernel", "web01 지난 24시간 CPU 사용률 추이 VMkernel"):
            with self.subTest(sentence=sentence):
                self.assertIsNone(svc()._detect_resource_kind(sentence))
                self.assertIsNone(svc()._stated_kind(sentence))

    def test_a_kind_word_beside_a_product_word_still_counts(self):
        self.assertEqual(svc()._detect_resource_kind("VMware Tools 버전 낮은 VM 목록"), VM)
        self.assertEqual(svc()._detect_resource_kind("esx08 VM 지난 24시간 CPU 사용률 추이 VMkernel"), VM)
        self.assertEqual(svc()._detect_resource_kind("vMotion VMkernel 쓰는 호스트 목록"), HOST)
        self.assertEqual(svc()._detect_resource_kind("host profile 상태"), HOST)
        self.assertEqual(svc()._detect_resource_kind("VMFS 데이터스토어 목록"), DS)
        # 이름 조각에서 종류를 빌려 오지 않으니 문장이 말한 종류가 이긴다 / the stated kind wins over a name piece
        self.assertEqual(svc()._detect_resource_kind("esx10-datastore-bay9 에 있는 VM"), VM)


class TestKindWordsStillCount(unittest.TestCase):
    def test_korean_particles_after_an_english_word_are_an_edge(self):
        for sentence, kind in (("VM별 CPU 사용률", VM), ("VM들 목록", VM), ("VM이 몇 대야?", VM),
                               ("VM의 CPU 사용률 top 5", VM), ("VM 3대 CPU 사용률 top", VM), ("vm 목록", VM),
                               ("ESXi 목록", HOST), ("esxi 호스트 목록", HOST), ("ESXi 호스트들 메모리 사용률", HOST),
                               ("dc 목록", DC), ("DC 목록", DC), ("datacenter 목록", DC), ("datastore 사용률", DS)):
            with self.subTest(sentence=sentence):
                self.assertEqual(svc()._detect_resource_kind(sentence), kind)

    def test_korean_kind_words_match_as_before(self):
        for sentence, kind in (("가상머신 목록", VM), ("가상 머신 목록", VM), ("가상머신별 디스크 사용량", VM),
                               ("호스트의 CPU 사용률 top 5", HOST), ("호스트별 메모리 사용률", HOST),
                               ("데이터센터 목록", DC), ("데이터스토어 사용률", DS), ("포트그룹 목록", PG),
                               ("네트워크 포트그룹 목록", PG), ("리소스풀 목록", RP), ("클러스터 목록", CL)):
            with self.subTest(sentence=sentence):
                self.assertEqual(svc()._detect_resource_kind(sentence), kind)

    def test_the_longest_word_still_goes_first_and_network_usage_is_still_a_metric(self):
        self.assertEqual(svc()._detect_resource_kind("네트워크 사용량이 가장 많은 VM 5대는?"), VM)
        self.assertEqual(svc()._detect_resource_kind("network usage top 5 VM"), VM)
        self.assertEqual(svc()._detect_resource_kind("VM 과 호스트 목록"), HOST)          # 호스트(3) before vm(2)
        # 636b-4: "네트워크"(4) still takes the hint before "vm" -- the slowdown path drops a non-performance hint
        self.assertEqual(svc()._detect_resource_kind("web01 VM 어제 15시부터 느려졌어 네트워크 문제인 것 같아"), PG)
        self.assertEqual(svc()._detect_resource_kind("virtual machine 목록"), VM)
        self.assertEqual(svc()._detect_resource_kind("resource pool 목록"), RP)


class TestPlurals(unittest.TestCase):
    """복수형은 목록·순위·ops_top_n 의 kind 칸이 기대는 종류다(부분 문자열 시절에도 그랬다) -- _stated_kind 만 받지 않는다.
    Plurals are a kind for lists, rankings and ops_top_n's kind field (as substrings always made them); only
    _stated_kind turns them down."""

    def test_an_english_plural_is_the_kind_on_the_list_path(self):
        for sentence, kind in (("VMs 목록", VM), ("vms 목록", VM), ("hosts 목록", HOST), ("list hosts", HOST),
                               ("list virtual machines", VM), ("top 5 datastores by capacity", DS),
                               ("datastores 목록", DS), ("clusters 목록", CL), ("list datacenters", DC),
                               ("resource pools 목록", RP), ("list networks", PG),
                               ("Datastores", DS), ("VirtualMachines", VM)):
            with self.subTest(sentence=sentence):
                self.assertEqual(svc()._detect_resource_kind(sentence), kind)

    def test_a_plural_is_still_not_a_stated_kind(self):
        for sentence in ("VMs 목록", "hosts 목록", "esx08 어제 15시부터 느려졌어 VMs 전부 그런가 봐"):
            with self.subTest(sentence=sentence):
                self.assertIsNone(svc()._stated_kind(sentence))

    def test_stated_kind_keeps_its_rules(self):
        self.assertEqual(svc()._stated_kind("esx08 VM 어제 15시부터 느려졌어"), VM)
        self.assertEqual(svc()._stated_kind("esx08 호스트 어제 15시부터 느려졌어"), HOST)
        self.assertIsNone(svc()._stated_kind("esx08 호스트의 VM 들"))                   # both said
        self.assertIsNone(svc()._stated_kind("esx08 데이터스토어 지연 같아"))           # datastore words are not read
        self.assertIsNone(svc()._stated_kind("vm-01 어제 15시부터 느려졌어"))


def ask(question):
    client = Lab159()
    out = run(lab_service(client).query(question))
    # 지표 경로는 GET /resources/{id}/stats, 느려짐·히트맵은 POST stats/query 의 resourceId.
    # The metric path reads GET /resources/{id}/stats; slowdown / heatmap the POST stats/query resourceId.
    read = {part.split("/")[0] for _, url in client.calls if "/resources/" in url and "/stats" in url
            for part in [url.split("/resources/", 1)[1]] if not part.startswith("stats")}
    read |= {rid for body in client.bodies for rid in body.get("resourceId", [])}
    return out, read


class TestTheMetricPathReadsTheObjectAsked(unittest.TestCase):
    def test_the_reported_sentence_reads_the_host(self):
        out, read = ask("esx08 지난 24시간 CPU 사용률 추이 VMkernel")
        self.assertEqual(read, {"h8"}, out)                    # not VM v911 (esx08-holodeck-911)
        self.assertEqual(out.get("used", {}).get("resolved_kind"), HOST, out)

    def test_it_reads_what_the_sentence_without_the_product_word_reads(self):
        for suffix in (" VMkernel", " vMotion 이후", " vmk 쪽"):
            with self.subTest(suffix=suffix):
                _, plain = ask("esx08 지난 24시간 CPU 사용률 추이")
                _, long_ = ask("esx08 지난 24시간 CPU 사용률 추이" + suffix)
                self.assertEqual(plain, long_)

    def test_a_short_name_both_kinds_carry_follows_the_sentence_without_the_hunch(self):
        # #638 2절: 짐작 낱말이 대상을 바꿨다 / the hunch word used to switch the object (web01 host vs VM web01)
        # 그 뒤 #638 되묻기: 종류를 말하지 않았으니 둘 다 되묻는다(어느 객체의 값도 읽지 않음).
        # Then #638's ask-back: no kind said, so both ask back and no object's values are read.
        p_out, plain = ask("web01 어제 15시부터 느려졌어")
        h_out, hunch = ask("web01 어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아")
        self.assertEqual(plain, set())
        self.assertEqual(hunch, plain)
        self.assertEqual((p_out.get("error"), h_out.get("error")), ("name_ambiguous", "name_ambiguous"))

    def test_a_stated_vm_still_picks_the_vm(self):
        _, read = ask("web01 VM 지난 24시간 CPU 사용률 추이")
        self.assertEqual(read, {"vw"})


class TestNoWholeKindListForAProductWord(unittest.TestCase):
    def test_no_kind_listing_is_asked(self):
        for sentence in ("VMkernel 어댑터 목록", "SDDC Manager 상태", "esx08 hostd 로그", "DCUI 접속 안돼"):
            with self.subTest(sentence=sentence):
                client = Lab159()
                run(lab_service(client).query(sentence))
                self.assertEqual(client.lookups, [s for s in client.lookups if not s], client.lookups)


class TestCost(unittest.TestCase):
    def test_a_long_input_stays_quick(self):
        # 정규식은 낱말마다 한 번 컴파일하고 중첩 수량자가 없다 / one compile per word, no nested quantifier
        for text in ("vm" * 10_000, "a" * 20_000, "v m" * 6_667, "호스트" * 6_667, "vms." * 5_000):
            with self.subTest(text=text[:8]):
                start = time.perf_counter()
                svc()._detect_resource_kind(text)
                svc()._stated_kind(text)
                self.assertLess(time.perf_counter() - start, 1.0)


if __name__ == "__main__":
    unittest.main()
