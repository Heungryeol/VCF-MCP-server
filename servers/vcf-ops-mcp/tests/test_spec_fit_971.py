"""#971 (B, 159 12-08): "esx08 호스트에 4cpu, 8memory, 100gb storage 기준으로 vm 몇 개 생성 가능해?" answered the
catalogue's "CPU (MHz), Memory Consumed (KB), Storage Path Name" table. Admin 12-08: compute it -- three resources,
at 100 % and 80 %, by what is used and by what is allocated, per datastore, ending on the smallest count."""
import unittest

import test_scope_trend as T
from product_mcp import specfit
from product_mcp.tools import wire_len

ASKED = "esx08 호스트에 4cpu, 8memory, 100gb storage 기준으로 vm 몇 개 생성 가능해?"


def lab158():
    """The figures B read on 158 for esx08 and ks-mgmt-cl01 (probe_971.out, 12-08)."""
    lab = T.Lab()

    def put(key, **v):
        lab.latest.setdefault(key, {}).update(v)
    put("cpu|capacity_provisioned", h1=115199.98, c1=460799.95)
    put("cpu|usagemhz_average", h1=43085.5, c1=189185.3)
    put("cpu|mhz_per_core", h1=2399.9997)
    put("cpu|max_mhz_per_core", c1=2399.9999)
    put("mem|host_provisioned", h1=1073550140, c1=3488894556)
    put("mem|consumed_average", h1=664354936, c1=2270323562)
    for v in ("v1", "v2", "v3", "v4"):
        put("mem|guest_provisioned", **{v: 8388608 * 16})          # 128 GB each
    for d, (tot, used, given) in {"d1": (121615.14, 21880.20, 41375.66), "d2": (19.52, 18.50, 22.0),
                                  "d3": (3500.0, 10.0, 0.0)}.items():
        put("diskspace|capacity", **{d: tot})
        put("capacity|used_space", **{d: used})
        put("capacity|consumer_provisioned", **{d: given})
    stores = [T.res("d1", "ks-mgmt-cl01-ds-vsan01", "Datastore"), T.res("d2", "sc-nfs01-ds", "Datastore"),
              T.res("d3", "esx08-datastore1", "Datastore")]
    lab.children["h1"] = list(lab.children.get("h1", [])) + stores
    lab.children["h2"] = list(lab.children.get("h2", [])) + stores[:2]      # the shared two
    lab.kinds["Datastore"] = stores
    return lab


def ask(q, cap=2800, lab=None):
    svc = T.service(lab or lab158())
    svc.config.max_response_chars = cap
    return T.ask(svc, q)


class TestTheSizeIsRead(unittest.TestCase):
    def test_a_number_beside_its_resource_word_either_way_round(self):
        for q, want in (("4cpu, 8memory, 100gb storage", {"cpu": 4, "mem": 8, "disk": 100}),
                        ("4 vCPU 16GB 메모리 200GB 디스크", {"cpu": 4, "mem": 16, "disk": 200}),
                        ("cpu 2개 메모리 4기가 스토리지 1tb", {"cpu": 2, "mem": 4, "disk": 1024}),
                        ("8코어 ram 32g", {"cpu": 8, "mem": 32}),
                        ("메모리 512mb", {"mem": 0.5}),
                        ("2 cores, 4 GB RAM, 50 GB disk", {"cpu": 2, "mem": 4, "disk": 50})):
            self.assertEqual(specfit.spec_of(q), want, q)

    def test_what_is_not_one_size_is_not_read(self):
        # No number beside the word, a resource said twice, half a vCPU, zero.
        for q in ("cpu 메모리 스토리지 기준", "4cpu 또는 8cpu", "8gb 메모리 아니면 16gb 메모리", "2.5 vcpu", "0 cpu",
                  "esx08 호스트 CPU 사용률", "지난 7일 메모리 사용률"):
            self.assertIsNone(specfit.spec_of(q), q)

    def test_only_a_question_about_vms_that_could_be_made_is_taken(self):
        for q in (ASKED, "ks-mgmt-cl01 에 4 vCPU 16GB 메모리 VM 몇 대 만들 수 있어?", "4cpu 8gb 메모리 가상 머신 몇 개 더 올릴 수 있어",
                  "how many VMs with 4 vCPU and 8 GB memory can we create on esx08"):
            self.assertTrue(specfit.asks(q), q)
        for q in ("8GB 메모리 VM 몇 개 있어?",                       # counts the VMs that exist
                  "4cpu 8gb 메모리 서버 몇 대 생성 가능해",            # no VM said
                  "esx08 에 4cpu VM 생성 가능해?",                    # no count asked
                  "4 vGPU VM 몇 대 생성 가능해",                      # GPU is not computed here
                  "ks-mgmt-cl01 에 VM 몇 대 더 만들 수 있어?",          # no size: the average-VM estimate (capacity.vm_fit)
                  "CPU 4개 이상 알림 몇 개 생성됐어"):
            self.assertFalse(specfit.asks(q), q)

    def test_the_division(self):
        self.assertEqual(specfit.count(100.0, 40.0, 10.0, 100), 6)
        self.assertEqual(specfit.count(100.0, 40.0, 10.0, 80), 4)
        self.assertEqual(specfit.count(100.0, 95.0, 10.0, 80), 0)       # already over the level: 0, not negative
        self.assertEqual(specfit.count(100.0, 41.0, 10.0, 100), 5)      # rounded down
        self.assertIsNone(specfit.count(None, 40.0, 10.0, 100))
        self.assertIsNone(specfit.count(100.0, None, 10.0, 100))


class TestAHostIsComputed(unittest.TestCase):
    def test_the_sentence_of_the_issue(self):
        out = ask(ASKED)
        said = out["reply"]
        first = said.split("\n")[0]
        # CPU: (115,200 x 1.0 - 43,085.5) / (4 x 2,400) = 7.5 -> 7; at 80 %: 5.1 -> 5. It is the smallest.
        self.assertIn("esx08.rainbow.lab(호스트)에 VM(4 vCPU · 메모리 8 GB · 스토리지 100 GB)", first)
        self.assertIn("100% 기준 가장 적은 값인 CPU 용량의 한계로 7대", first)
        self.assertIn("80% 기준 가장 적은 값인 CPU 용량의 한계로 5대입니다.", first)
        self.assertIn("| CPU | 9.6 GHz (4 vCPU × 2.40 GHz) | 115.2 GHz | 43.1 GHz | 7대 | 5대 |", said)
        # Memory: 1,023.8 GB total, 633.6 used -> 48 / 23; allocated = the two powered-on VMs' 128 GB each -> 95 / 70.
        self.assertIn("| 메모리 | 8 GB | 1,023.8 GB | 633.6 GB | 48대 | 23대 | 256.0 GB | 95대 | 70대 |", said)
        # Storage: the three datastores summed, and each one apart.
        self.assertIn("| 스토리지(데이터스토어 3개 합) | 100 GB | 125,134.7 GB | 21,908.7 GB | 1,032대 | 781대 | 41,397.7 GB | 837대 | 587대 |", said)
        self.assertIn("| ks-mgmt-cl01-ds-vsan01 | 121,615.1 GB | 21,880.2 GB | 997대 | 754대 | 41,375.7 GB | 802대 | 559대 |", said)
        self.assertIn("| sc-nfs01-ds | 19.5 GB | 18.5 GB | 0대 | 0대 | 22.0 GB | 0대 | 0대 |", said)
        self.assertIn("공유 데이터스토어는 클러스터가 함께 씀", said)
        # The basis is said.
        for word in ("계산 기준", "총용량 × 기준", "vCPU 수 × 코어당 MHz", "실사용 =", "할당 =", "HA 예약·오버헤드는 빼지 않은"):
            self.assertIn(word, said)
        self.assertEqual(out["used"]["basis"], "spec_fit")
        self.assertNotIn("Storage Path Name", said)

    def test_the_smallest_count_names_its_resource_and_the_two_bases_may_differ(self):
        lab = lab158()
        lab.latest["cpu|usagemhz_average"]["h1"] = 1000.0                 # CPU: plenty left
        lab.latest["mem|consumed_average"]["h1"] = 1073550140 * 0.5       # used half: 63 / 38
        for v in ("v1", "v2", "v3", "v4"):
            lab.latest["mem|guest_provisioned"][v] = 8388608 * 60         # allocated 2 x 480 GB = 960: 7 / 0
        first = ask(ASKED, lab=lab)["reply"].split("\n")[0]
        self.assertIn("실사용 기준: 100% 기준 가장 적은 값인 CPU 용량의 한계로 11대", first)
        self.assertIn("할당 기준: 100% 기준 가장 적은 값인 메모리 용량의 한계로 7대, 80% 기준 가장 적은 값인 메모리 용량의 한계로 0대입니다.", first)

    def test_a_resource_that_is_not_read_is_not_counted_as_the_limit_and_is_said(self):
        lab = lab158()
        del lab.latest["cpu|mhz_per_core"]
        out = ask(ASKED, lab=lab)
        first = out["reply"].split("\n")[0]
        self.assertIn("가장 적은 값인 메모리 용량의 한계로 48대(CPU 은(는) 읽지 못해 뺌)", first)
        self.assertIn("| CPU | - |", out["reply"])
        self.assertIn("확인 못 함", out["reply"])

    def test_only_what_was_said_is_computed(self):
        out = ask("esx08 에 4 vCPU 16GB 메모리 VM 몇 대 만들 수 있어?")
        self.assertIn("VM(4 vCPU · 메모리 16 GB)", out["reply"])
        self.assertNotIn("| 스토리지", out["reply"])
        self.assertNotIn("데이터스토어별", out["reply"])
        self.assertIn("말하지 않은 사양(스토리지)은 계산하지 않음", out["reply"])


class TestAClusterAndTheNames(unittest.TestCase):
    def test_a_cluster_sums_its_hosts_datastores_once(self):
        out = ask("ks-mgmt-cl01 에 4cpu, 8memory, 100gb storage 기준으로 vm 몇 개 생성 가능해?")
        said = out["reply"]
        # (460,800 - 189,185.3) / 9,600 = 28.3 -> 28; at 80 %: 18.7 -> 18.
        self.assertIn("ks-mgmt-cl01(클러스터)에 VM(", said)
        self.assertIn("| CPU | 9.6 GHz (4 vCPU × 2.40 GHz) | 460.8 GHz | 189.2 GHz | 28대 | 18대 |", said)
        self.assertIn("| 스토리지(데이터스토어 3개 합) | 100 GB | 125,134.7 GB |", said)     # the shared two are not doubled
        self.assertNotIn("공유 데이터스토어는 클러스터가 함께 씀", said)

    def test_a_name_that_is_no_cluster_or_host_and_no_name_among_two_clusters_are_asked_back(self):
        for q, word in (("esx99 에 4cpu 8gb 메모리 VM 몇 대 생성 가능?", "'esx99' 이름의 클러스터·호스트를 찾지 못했습니다"),
                        ("4 vCPU 16GB 메모리 VM 몇 대 만들 수 있어?", "어느 클러스터(또는 호스트)에 만들지 이름을 알려 주세요"),
                        ("esx08 이랑 ks-mgmt-cl01 에 4cpu VM 몇 대 생성 가능?", "한 번에 한 대상만 계산합니다")):
            out = ask(q)
            self.assertEqual(out.get("error"), "no_match", q)
            self.assertIn(word, out["suggested_reply"], q)
            self.assertFalse(out.get("reply"), q)

    def test_with_one_cluster_and_no_name_that_cluster_is_computed(self):
        lab = lab158()
        only = T.Lab(clusters=("c1",))
        only.latest, only.children = lab.latest, {k: v for k, v in lab.children.items() if k != "c2"}
        out = ask("4cpu VM 몇 대 생성 가능해?", lab=only)
        self.assertIn("ks-mgmt-cl01(클러스터)에 VM(4 vCPU)", out["reply"])
        self.assertIn("가장 적은 값인 CPU 용량의 한계로 28대", out["reply"])

    def test_a_name_that_does_not_resolve_is_never_swapped_for_the_only_cluster(self):
        # r1 P1-2: with one cluster, "core01 에 8gb 메모리 VM 몇 대" read the host's name as "1 core" and answered the
        # cluster's 113. A name glued to a resource word is a name; unresolved, it is asked back.
        lab = lab158()
        only = T.Lab(clusters=("c1",))
        only.latest, only.children = lab.latest, {k: v for k, v in lab.children.items() if k != "c2"}
        for q, tok in (("core01 에 8gb 메모리 VM 몇 대 생성 가능?", "core01"), ("ram64-esx01 에 4cpu VM 몇 대 생성 가능?", "ram64-esx01"),
                       ("esx-mem01 에 4cpu 8gb 메모리 VM 몇 대 생성 가능?", "esx-mem01"), ("cpu4-esx08 에 4cpu VM 몇 대 생성 가능?", "cpu4-esx08"),
                       ("Production 클러스터에 4cpu 8gb 메모리 VM 몇 대 생성 가능?", "Production")):
            self.assertNotIn(tok.lower(), str(specfit.spec_of(q)), q)
            out = ask(q, lab=only)
            self.assertEqual(out.get("error"), "no_match", q)
            self.assertIn(f"'{tok}' 이름의 클러스터·호스트를 찾지 못했습니다", out["suggested_reply"], q)
        self.assertEqual(specfit.spec_of("core01 에 8gb 메모리 VM 몇 대 생성 가능?"), {"mem": 8})

    def test_a_datastore_named_as_the_target_is_asked_back_not_an_exception(self):
        # r1 P1-1: scope.find_all returns datastores too, and KIND_KO["Datastore"] raised.
        # With the kind word "데이터스토어" the sentence is not this route's at all.
        self.assertFalse(specfit.asks("sc-nfs01-ds 데이터스토어에 4cpu 100gb 디스크 VM 몇 대 생성 가능?"))
        for q in ("sc-nfs01-ds 에 100gb 디스크 VM 몇 대 생성 가능?", "ks-mgmt-cl01-ds-vsan01 에 100gb 디스크 VM 몇 대 생성 가능?"):
            out = ask(q)
            self.assertEqual(out.get("error"), "no_match", q)
            self.assertIn("은(는) 데이터스토어입니다", out["suggested_reply"], q)
        out = ask("esx08 의 sc-nfs01-ds 에 100gb 디스크 VM 몇 대 생성 가능?")
        self.assertIn("'sc-nfs01-ds' 은(는) 데이터스토어입니다", out["suggested_reply"])

    def test_the_name_argument_names_the_target(self):
        out = ask("4cpu 8gb 메모리 VM 몇 대 생성 가능해?", lab=lab158(), )
        self.assertIn("이름을 알려 주세요", out["suggested_reply"])
        svc = T.service(lab158())
        import asyncio
        out = asyncio.run(svc.query(request="4cpu 8gb 메모리 VM 몇 대 생성 가능해?", name="esx08"))
        self.assertIn("esx08.rainbow.lab(호스트)에 VM(4 vCPU · 메모리 8 GB)", out["reply"])


class TestWhatIsNotReadIsNotCounted(unittest.TestCase):
    def test_a_powered_on_vm_with_no_configured_memory_makes_the_allocated_basis_unread(self):
        # r1 P2-2: the missing VM was added as 0 -- 256 GB became 128 and 95 VMs became 111.
        lab = lab158()
        del lab.latest["mem|guest_provisioned"]["v2"]
        said = ask(ASKED, lab=lab)["reply"]
        self.assertIn("| 메모리 | 8 GB | 1,023.8 GB | 633.6 GB | 48대 | 23대 | - | 확인 못 함 | 확인 못 함 |", said)
        self.assertIn("대의 구성 메모리를 읽지 못해 할당 기준 메모리는 확인 못 함", said)
        self.assertNotIn("111대", said)

    def test_a_vm_read_as_off_is_left_out_and_one_gone_is_not_counted(self):
        said = ask(ASKED)["reply"]
        self.assertIn("할당 메모리 = 켜진 VM 2대에 구성된 메모리 합", said)        # v1·v2 on, v4 off, v9 gone

    def test_a_datastore_with_no_value_is_left_out_of_the_sum_and_named(self):
        lab = lab158()
        del lab.latest["capacity|used_space"]["d3"]
        said = ask(ASKED, lab=lab)["reply"]
        self.assertIn("| 스토리지(데이터스토어 2개 합) |", said)
        self.assertIn("값을 읽지 못해 뺀 데이터스토어: esx08-datastore1", said)
        lab = lab158()
        del lab.latest["capacity|consumer_provisioned"]["d2"]
        said = ask(ASKED, lab=lab)["reply"]
        self.assertIn("| 스토리지(데이터스토어 3개 합) | 100 GB | 125,134.7 GB | 21,908.7 GB | 1,032대 | 781대 | - | 확인 못 함 | 확인 못 함 |", said)

    def test_a_failed_relationship_read_is_said_and_nothing_is_summed_from_it(self):
        lab = lab158()
        send = lab.send

        async def failing(prepared):
            if "/relationships/" in str(prepared.url):
                return 500, {"message": "internal error"}, {}
            return await send(prepared)
        lab.send = failing
        out = ask(ASKED, lab=lab)
        said = out["reply"]
        self.assertIn("관계 조회 실패", said)
        self.assertIn("| CPU | 9.6 GHz (4 vCPU × 2.40 GHz) | 115.2 GHz | 43.1 GHz | 7대 | 5대 |", said)
        self.assertIn("스토리지", said)
        self.assertIn("가장 적은 값인 CPU 용량의 한계로 7대(스토리지 은(는) 읽지 못해 뺌)", said.split("\n")[0])


class TestOnlyTheCanBeMadeQuestionIsTaken(unittest.TestCase):
    def test_the_past_a_state_a_condition_and_a_stray_number_keep_mains_route(self):
        # r1 P1-3 / P2-1: a make-word alone took all of these.
        for q in ("지난주에 4cpu VM 몇 대 생성됐어?", "8gb 메모리 VM 몇 대 더 있어?", "메모리 8gb VM 몇 개가 배치돼 있어?",
                  "4cpu VM 몇 대가 esx08 에 들어가 있어?", "how many VMs with 4 vcpu have an IP address",
                  "how many VMs with 4 vcpu benefit from rightsizing", "how many VMs with 4 vcpu in the workplace cluster",
                  "esx08 을 유지보수 모드로 넣으면 4cpu VM 몇 대 더 올릴 수 있어?", "esx08 이 죽으면 4cpu 8gb 메모리 VM 몇 대 더 수용 가능해?",
                  "esx08 빼고 4cpu VM 몇 대 생성 가능?", "HA 고려하면 ks-mgmt-cl01 에 4cpu VM 몇 대 생성 가능?",
                  "4cpu VM 몇 대 더 필요해", "esx08 에 4cpu VM 이랑 파드 몇 개 생성 가능?",
                  "esx08 에 Windows Server 2022 CPU 4개 메모리 16GB VM 몇 대 만들 수 있어?", "esx08 에 Ubuntu 22.04 메모리 8gb VM 몇 대 만들 수 있어?",
                  "esx08 에 메모리 90% 기준으로 8gb 메모리 VM 몇 대 생성 가능?", "cpu 80% 까지 쓰면 4cpu VM 몇 대 생성 가능?",
                  "4cpu 1,500gb 디스크 VM 몇 대 생성 가능?", "vCPU 3:1 과할당이면 4cpu VM 몇 대 생성 가능?", "4 소켓 2 코어 VM 몇 대 생성 가능?",
                  "4 CPU 8 GB VM 몇 대 생성 가능?", "메모리 64gb 호스트 esx08 에 4cpu VM 몇 대 생성 가능?"):
            self.assertFalse(specfit.asks(q), q)
            self.assertNotEqual((ask(q).get("used") or {}).get("basis"), "spec_fit", q)

    def test_the_ways_of_asking_whether_they_can_be_made(self):
        for q in ("esx08 에 4cpu 8gb 메모리 100gb 디스크 VM 최대 몇 대까지 생성할 수 있나요?", "esx08 호스트에 4cpu 8gb 메모리 VM 몇 개 더 만들 수 있는지 알려줘",
                  "ks-mgmt-cl01 클러스터에 cpu 4개 메모리 8기가 디스크 100기가 짜리 가상 머신 몇 대 배치 가능한가요", "esx08 에 4 vCPU, 8 GB RAM VM 몇 대 추가 가능?",
                  "how many VMs with 4 vCPU and 8 GB memory can we create on esx08", "esx08 에 8코어 ram 32g VM 몇 대 올릴 수 있어"):
            self.assertTrue(specfit.asks(q), q)


class TestTheWordsRelate(unittest.TestCase):
    """#973 r2: what is left over says nothing of how the words relate."""

    def test_the_targets_own_size_is_not_the_vms(self):
        # r2 P1-1: "VM(48 vCPU) ... CPU 용량의 한계로 0대" for a question about the host's 48 cores.
        for q in ("esx08 의 48코어로 VM 몇 대 만들 수 있어?", "esx08 의 cpu 48개로 VM 몇 대 생성 가능?",
                  "esx08 호스트의 cpu 48개 메모리 1024gb 로 VM 몇 대 생성 가능?", "ks-mgmt-cl01 의 메모리 3tb 에 VM 몇 대 생성 가능?"):
            self.assertFalse(specfit.asks(q), q)
            self.assertNotEqual((ask(q).get("used") or {}).get("basis"), "spec_fit", q)
        for q in ("esx08 에 cpu 4개 메모리 8gb 로 VM 몇 대 생성 가능?", "esx08 호스트에 4cpu 8gb 메모리 사양의 VM 몇 대 생성 가능?",
                  "esx08 에 4cpu 8gb 메모리 VM 몇 대 생성 가능?"):
            self.assertIn("CPU 용량의 한계로 7대", ask(q)["reply"], q)

    def test_one_vm_as_large_as_the_whole_target_is_asked_back(self):
        # Said with no "의" the sentence reads as a VM's size; the figures say otherwise, so it is asked back, not "0".
        for q, what in (("esx08 에 cpu 48개 메모리 1024gb 로 VM 몇 대 생성 가능?", "CPU·메모리"), ("esx08 에 4cpu 8tb 메모리 VM 몇 대 생성 가능?", "메모리"),
                        ("esx08 에 99999 vcpu VM 몇 대 생성 가능?", "CPU"),
                        # r3 P1: rounded down and decimal, the target's size slipped under "at least the total".
                        ("esx08 메모리 1000gb 기준으로 VM 몇 대 생성 가능?", "메모리"), ("ks-mgmt-cl01 에 스토리지 100tb VM 몇 대 생성 가능?", "가장 큰 데이터스토어 ks-mgmt-cl01-ds-vsan01(121,615 GB)"),
                        ("ks-mgmt-cl01 메모리 3tb 기준으로 VM 몇 대 생성 가능?", "메모리"), ("esx08 cpu 40개로 VM 몇 대 생성 가능?", "CPU"), ("esx08 에 4cpu 200tb 디스크 VM 몇 대 생성 가능?", "가장 큰 데이터스토어 ks-mgmt-cl01-ds-vsan01(121,615 GB)")):
            out = ask(q)
            self.assertEqual(out.get("error"), "no_match", q)
            self.assertIn(f"의 {what}의 80% 이상입니다" if what.startswith("가장") else f"의 {what} 총용량의 80% 이상입니다", out["suggested_reply"], q)
        self.assertIn("한계로 0대", ask("esx08 에 4cpu 600gb 메모리 VM 몇 대 생성 가능?")["reply"])      # fits the host, not what is left
        # r4 P2-1: the largest datastore, not the sum -- another 8 TB NFS must not turn "100tb" into "1대".
        lab = lab158()
        lab.latest["diskspace|capacity"]["d2"] = 8192.0
        out = ask("ks-mgmt-cl01 에 100tb 디스크 VM 몇 대 생성 가능?", lab=lab)
        self.assertIn("의 가장 큰 데이터스토어 ks-mgmt-cl01-ds-vsan01(121,615 GB)의 80% 이상입니다", out["suggested_reply"])
        # r4 P2-2: the used value unread does not skip the check.
        lab = lab158()
        del lab.latest["mem|consumed_average"]["h1"]
        self.assertEqual(ask("esx08 메모리 1000gb 기준으로 VM 몇 대 생성 가능?", lab=lab).get("error"), "no_match")
        # #956 O-60 ③: a cluster's VM runs on one host -- one at or above the largest host's total fits no host and is
        # asked back, though it is well under the cluster's sum (the sum alone answered "1대"). Hosts of two sizes, so the
        # largest one is what is compared (#1029 QA P3-2).
        lab = lab158()
        lab.latest["mem|host_provisioned"]["h2"] = 1073550140 // 2
        lab.latest["cpu|capacity_provisioned"]["h2"] = 57600.0
        for q, what in (("ks-mgmt-cl01 에 4cpu 1100gb 메모리 VM 몇 대 생성 가능?", "esx08.rainbow.lab 의 메모리 총용량(1,024 GB)"),
                        ("ks-mgmt-cl01 에 48 vcpu VM 몇 대 생성 가능?", "esx08.rainbow.lab 의 CPU 총용량(115.2 GHz)")):
            out = ask(q, lab=lab)
            self.assertEqual(out.get("error"), "no_match", q)
            self.assertIn(what, out["suggested_reply"], q)
            self.assertIn("어느 호스트에도 들어가지 않습니다", out["suggested_reply"], q)
        # 80-100 % of the largest host (a large DB VM) is computed with a line saying so (#1029 QA P2-3); under 80 % no line.
        out = ask("ks-mgmt-cl01 에 4cpu 900gb 메모리 VM 몇 대 생성 가능?", lab=lab)
        self.assertEqual(out.get("status"), "ok")
        self.assertIn("가장 큰 호스트 esx08.rainbow.lab 의 메모리 총용량(1,024 GB)의 88%", out["reply"])
        self.assertNotIn("가장 큰 호스트", ask("ks-mgmt-cl01 에 4cpu 600gb 메모리 VM 몇 대 생성 가능?", lab=lab)["reply"])
        # ...and the line stays under 159's caps (#1029 QA P2-4: the short basis dropped it at 1,500 and 1,000).
        for cap in (1500, 1000):
            out = ask("ks-mgmt-cl01 에 40 vcpu 900gb 메모리 100gb 디스크 VM 몇 대 생성 가능?", cap=cap, lab=lab)
            self.assertLessEqual(wire_len(out), cap, cap)
            self.assertIn("가장 큰 호스트 esx08.rainbow.lab 의 메모리 총용량", out["reply"], cap)
            out = ask("ks-mgmt-cl01 에 4cpu 8gb 메모리 100gb 디스크 VM 몇 대 생성 가능?", cap=cap)
            self.assertIn("견주지 못함", out["reply"], cap)
        # An unread host value: computed, and the comparison is said not done (#1029 QA P3-1).
        out = ask("ks-mgmt-cl01 에 4cpu 1100gb 메모리 VM 몇 대 생성 가능?")
        self.assertEqual(out.get("status"), "ok")
        self.assertIn("호스트 한 대에 들어가는지 견주지 못함", out["reply"])
        # O-60 ②: a capacity with no resource word inside the VM's block is asked as memory-or-disk, with that reason.
        for q in ("ks-mgmt-cl01 에 4cpu 8gb VM 몇 대 더 만들 수 있어?", "esx08 에 4cpu 8gb VM 몇 대 생성 가능?"):
            out = ask(q)
            self.assertIn("'8gb' 이(가) 메모리인지 디스크인지 알 수 없습니다", out.get("suggested_reply", ""), q)
        # Outside the block, or with the resource said, it is the old reason: VM size or target size (#1029 QA P2-2).
        for q in ("esx08 에 메모리가 512gb 라면 4cpu VM 몇 대 생성 가능?", "esx08 512gb 에 4cpu 8gb 메모리 VM 몇 대 생성 가능?"):
            out = ask(q)
            self.assertIn("VM 낱말에 붙지 않은 것이 있어", out.get("suggested_reply", ""), q)
        # A comma-listed VM size after "<name> 은/는" stays computed (#1029 QA P2-1 -- O-60 ① left open).
        self.assertEqual(ask("ks-mgmt-cl01 는 4cpu, 8gb 메모리, 100gb 디스크 VM 몇 대 생성 가능?").get("status"), "ok")
        # r3 P2-2: with only the small NFS datastore read, 100 GB is not "as large as the whole storage".
        lab = lab158()
        for d in ("d1", "d3"):
            del lab.latest["capacity|used_space"][d]
        out = ask(ASKED, lab=lab)
        self.assertEqual(out.get("status"), "ok")
        self.assertIn("값을 읽지 못해 뺀 데이터스토어", out["reply"])

    def test_a_bare_number_of_1024_or_more_is_not_read_as_gb(self):
        # r2 P2-3: "메모리 8192" is likely MB; read as GB it answered "메모리 8,192 GB ... 0대".
        for q in ("4cpu 8192 메모리", "cpu 4 메모리 8192", "메모리 4096", "디스크 2048 cpu 4"):
            self.assertIsNone(specfit.spec_of(q), q)
        self.assertEqual(specfit.spec_of("4cpu 8192mb 메모리"), {"cpu": 4, "mem": 8})
        self.assertEqual(specfit.spec_of("메모리 512 cpu 4"), {"cpu": 4, "mem": 512})
        self.assertEqual(specfit.spec_of("4cpu 2048gb 디스크"), {"cpu": 4, "disk": 2048})

    def test_how_many_counts_the_vm_and_there_is_one_vm(self):
        for q in ("ks-mgmt-cl01 클러스터에 호스트 몇 대 추가 가능? 4cpu VM 기준",                   # counts hosts
                  "how many hosts can we add to ks-mgmt-cl01 for VMs with 4 vcpu",
                  "esx08 에 4cpu VM 과 8gb 메모리 VM 몇 대 생성 가능?",                             # two VMs (r2 P2-2)
                  "esx08 에 4cpu VM 이랑 100gb 디스크 VM 몇 대 생성 가능?",
                  "esx08 에 4cpu VM 몇 대 8gb 메모리 VM 몇 대 생성 가능?",
                  "esx08 에 4cpu 8gb 메모리 VM 몇 대 생성 가능 몇 대 생성 가능",
                  "esx08 에 4cpu VM 몇 대 생성 가능? 8gb 메모리 VM 기준",
                  "esx08 에 4cpu VM 몇 대?", "esx08 에 4cpu VM 몇 대야"):                          # no can-be-made ending
            self.assertFalse(specfit.asks(q), q)
            self.assertNotEqual((ask(q).get("used") or {}).get("basis"), "spec_fit", q)

    def test_a_kind_word_stands_beside_its_name(self):
        # r2 P2-1: kind words were taken out anywhere.
        for q in ("esx08 호스트의 클러스터에 4cpu VM 몇 대 생성 가능?", "호스트에 4cpu 8gb 메모리 VM 몇 대 생성 가능?",
                  "esxi 호스트에 4cpu VM 몇 대 생성 가능?", "how many VMs with 4 vcpu can we create per host",
                  "how many VMs with 4 vcpu can we create on each host", "HA 클러스터에 4cpu VM 몇 대 생성 가능?",
                  "vSAN 클러스터에 4cpu VM 몇 대 생성 가능?", "GPU 호스트에 4cpu VM 몇 대 생성 가능?"):
            self.assertFalse(specfit.asks(q), q)
            self.assertNotEqual((ask(q).get("used") or {}).get("basis"), "spec_fit", q)
        for q, said in (("esx08 클러스터에 4cpu VM 몇 대 생성 가능?", "클러스터가 아니라 호스트입니다"),
                        ("ks-mgmt-cl01 호스트에 4cpu VM 몇 대 생성 가능?", "호스트가 아니라 클러스터입니다"),
                        ("how many VMs with 4 vcpu can we create on the esx08 cluster", "클러스터가 아니라 호스트입니다")):
            out = ask(q)
            self.assertEqual(out.get("error"), "no_match", q)
            self.assertIn(said, out["suggested_reply"], q)
        for q in ("esx08 호스트에 4cpu VM 몇 대 생성 가능?", "esx08호스트에 4cpu VM 몇 대 생성 가능?", "ESX08 호스트에 4CPU VM 몇 대 생성 가능?",
                  "esx08 host 에 4cpu VM 몇 대 생성 가능?", "how many VMs with 4 vcpu can we create on host esx08"):
            self.assertIn("esx08.rainbow.lab(호스트)에 VM(4 vCPU)", ask(q)["reply"], q)
        self.assertIn("ks-mgmt-cl01(클러스터)에", ask("ks-mgmt-cl01 클러스터에 4cpu VM 몇 대 생성 가능?")["reply"])
        # r3 P2-1: the issue's sentence with no name -- one cluster is computed, several are asked which.
        bare = ASKED.replace("esx08 호스트에", "클러스터에")
        self.assertIn("어느 클러스터", ask(bare)["suggested_reply"])
        lab = lab158()
        only = T.Lab(clusters=("c1",))
        only.latest, only.children = lab.latest, {k: v for k, v in lab.children.items() if k != "c2"}
        only.kinds["Datastore"] = lab.kinds["Datastore"]
        self.assertIn("ks-mgmt-cl01(클러스터)에 VM(4 vCPU · 메모리 8 GB · 스토리지 100 GB)", ask(bare, lab=only)["reply"])
        # r3 P2-3: "'ESXi' ... 0 match". These stay on main's route (a limit in the PR body) -- the test only says the
        # product word is not asked back as an object's name (r4 P2-4: it does not claim they are computed).
        for q in ("ESXi 호스트 esx08 에 4cpu VM 몇 대 생성 가능?", "vSphere 클러스터 ks-mgmt-cl01 에 4cpu VM 몇 대 생성 가능?"):
            out = ask(q)
            self.assertNotIn("이름의 클러스터·호스트를 찾지 못했습니다", str(out), q)
            self.assertNotEqual((out.get("used") or {}).get("basis"), "spec_fit", q)

    def test_with_one_cluster_a_size_said_of_the_target_or_a_bare_esxi_is_not_the_clusters_count(self):
        # r4 P1-A / P1-B: with one cluster these were computed for it -- "VM(메모리 2,048 GB) ... 0대", "ESXi 에" as 28.
        lab = lab158()
        only = T.Lab(clusters=("c1",))
        only.latest, only.children = lab.latest, {k: v for k, v in lab.children.items() if k != "c2"}
        only.kinds["Datastore"] = lab.kinds["Datastore"]
        for q in ("메모리 2tb 클러스터에 4cpu VM 몇 대 생성 가능?", "메모리 512gb 클러스터에 4cpu VM 몇 대 생성 가능?",
                  "cpu 96개 클러스터에 8gb 메모리 VM 몇 대 생성 가능?", "스토리지 50tb 클러스터에 4cpu VM 몇 대 생성 가능?",
                  "메모리 2tb 짜리 클러스터에 4cpu VM 몇 대 생성 가능?", "메모리 2tb 인 클러스터에 4cpu VM 몇 대 생성 가능?",
                  "클러스터 메모리 2tb 에 4cpu VM 몇 대 생성 가능?", "클러스터의 메모리 2tb 로 VM 몇 대 생성 가능?",
                  "ESXi 에 4cpu 8gb 메모리 VM 몇 대 만들 수 있어?", "esx 에 4cpu 8gb 메모리 VM 몇 대 생성 가능?",
                  "ESXi 에서 4cpu VM 몇 대 생성 가능?", "how many VMs with 4 vcpu can we create on an esxi"):
            self.assertFalse(specfit.asks(q), q)
            out = ask(q, lab=only)
            self.assertNotEqual((out.get("used") or {}).get("basis"), "spec_fit", q)
            # Asked back, not main's catalogue table (r5: "호스트 3개의 Memory Consumed (KB)" is #971's table).
            self.assertEqual(out.get("error"), "no_match", q)
            self.assertRegex(out["suggested_reply"], r"대상\(클러스터·호스트\)의 크기로 읽힙니다|어느 ESXi 호스트에", q)
        for q in ("esx08 호스트 메모리 1tb 기준 VM 몇 대 생성 가능?", "ks-mgmt-cl01 클러스터 cpu 192개 메모리 3tb 로 VM 몇 대 생성 가능?"):
            # Read as the VM's size, then asked back by the 80% check -- either ask-back, never a count (r5 P2-1).
            self.assertRegex(ask(q)["suggested_reply"], r"크기로 읽힙니다|총용량의 80% 이상입니다", q)
        for q in ("8GB 메모리 VM 몇 개 있어?", "ks-mgmt-cl01 에 VM 몇 대 더 만들 수 있어?", "esxi 호스트 CPU 사용률"):
            self.assertIsNone(specfit.refusal(q), q)
        self.assertIn("ks-mgmt-cl01(클러스터)에", ask("ESXi 클러스터에 4cpu VM 몇 대 생성 가능?", lab=only)["reply"])
        self.assertIn("ks-mgmt-cl01(클러스터)에", ask("클러스터에 4cpu 8gb 메모리 VM 몇 대 생성 가능?", lab=only)["reply"])

    def test_r5_a_target_size_with_a_word_between_and_no_size_at_all(self):
        lab = lab158()
        only = T.Lab(clusters=("c1",))
        only.latest, only.children = lab.latest, {k: v for k, v in lab.children.items() if k != "c2"}
        only.kinds["Datastore"] = lab.kinds["Datastore"]
        # r5 P1-2: a word or a bracket between the kind word and the size let "VM(메모리 512 GB)" be computed.
        for q in ("클러스터 총 메모리 512gb 에 4cpu VM 몇 대 생성 가능?", "ks-mgmt-cl01 클러스터 총 메모리 512gb 에 4cpu VM 몇 대 생성 가능?",
                  "esx08 호스트 총 메모리 512gb 에 4cpu VM 몇 대 생성 가능?", "클러스터(메모리 512gb)에 4cpu VM 몇 대 생성 가능?",
                  "클러스터, 메모리 512gb 에 4cpu VM 몇 대 생성 가능?", "클러스터 현재 메모리 512gb 에 4cpu VM 몇 대 생성 가능?",
                  "클러스터 최대 메모리 512gb 로 4cpu VM 몇 대 생성 가능?", "클러스터 총 cpu 48개 로 8gb 메모리 VM 몇 대 생성 가능?",
                  "클러스터 총 스토리지 50tb 에 4cpu VM 몇 대 생성 가능?", "ks-mgmt-cl01 클러스터 메모리 2tb 에 4cpu VM 몇 대 생성 가능?",
                  "클러스터 메모리가 2tb 인데 4cpu VM 몇 대 생성 가능?", "esx08 호스트 메모리가 512gb 일 때 4cpu VM 몇 대 생성 가능?"):
            self.assertFalse(specfit.asks(q), q)
            for l in (only, lab158()):
                out = ask(q, lab=l)
                self.assertNotEqual((out.get("used") or {}).get("basis"), "spec_fit", q)
                self.assertIn("크기로 읽힙니다", out.get("suggested_reply", ""), q)
        # r5 P1-1: no size said -- the average-VM estimate and main's HA answer stay; nothing says "말한 사양".
        for q in ("클러스터 메모리 기준으로 VM 몇 대 더 생성 가능해?", "ks-mgmt-cl01 클러스터 메모리 기준 VM 몇 대 더 배포 가능?",
                  "호스트 cpu 기준으로 VM 몇 대 더 생성 가능?", "남은 클러스터 메모리로 VM 몇 대 더 만들 수 있어?",
                  "HA 클러스터 메모리 기준 4cpu VM 몇 대 생성 가능?", "GPU 호스트 메모리 8gb VM 몇 대 생성 가능?",
                  "esx08 호스트 메모리 80% 기준으로 4cpu VM 몇 대 생성 가능?"):
            self.assertIsNone(specfit.refusal(q), q)
            self.assertNotIn("말한 사양", str(ask(q, lab=only)), q)
        # The refusal needs the can-be-made ending (r5 M8).
        self.assertIsNone(specfit.refusal("메모리 2tb 클러스터에 4cpu VM 몇 대 있어?"))
        # r5 P2-1: a size right after a named kind word, then more sizes or the VM word, is the VM's.
        for q in ("esx08 호스트 cpu 4개 메모리 8gb VM 몇 대 생성 가능?",
                  "esx08 호스트 cpu 4, 메모리 8gb, 디스크 100gb 기준으로 vm 몇 개 생성 가능해?"):
            self.assertIn("esx08.rainbow.lab(호스트)에 VM(4 vCPU · 메모리 8 GB", ask(q)["reply"], q)
        self.assertIn("ks-mgmt-cl01(클러스터)에 VM(4 vCPU · 메모리 8 GB)",
                      ask("ks-mgmt-cl01 클러스터 cpu 4개 메모리 8gb VM 몇 대 생성 가능?")["reply"])

    def test_r6_the_vms_size_is_one_block_attached_to_the_vm_word(self):
        # r6: five rounds of word lists for "the target's size" leaked ("기준으로", "의 총", "인 esx08", "라면" ...). The VM's
        # size has to be one block right before (one joiner at most) or right after the VM word; anything else is asked.
        lab = lab158()
        only = T.Lab(clusters=("c1",))
        only.latest, only.children = lab.latest, {k: v for k, v in lab.children.items() if k != "c2"}
        only.kinds["Datastore"] = lab.kinds["Datastore"]
        for q in ("esx08 호스트 메모리 512gb 기준으로 4cpu VM 몇 대 생성 가능?", "ks-mgmt-cl01 클러스터 메모리 512gb 기준으로 4cpu VM 몇 대 생성 가능?",
                  "esx08 호스트 메모리 512gb 짜리에 4cpu VM 몇 대 생성 가능?", "클러스터 메모리 512gb 기준, 4cpu VM 몇 대 생성 가능?",
                  "ks-mgmt-cl01 총 메모리 2tb 에 4cpu VM 몇 대 생성 가능?", "메모리 512gb 인 esx08 호스트에 4cpu VM 몇 대 생성 가능?",
                  "ks-mgmt-cl01 클러스터의 총 메모리 512gb 에 4cpu VM 몇 대 생성 가능?", "esx08(메모리 512gb)에 4cpu VM 몇 대 생성 가능?",
                  "메모리 512gb 인 ks-mgmt-cl01 에 4cpu VM 몇 대 생성 가능?", "클러스터 메모리가 512gb 라면 4cpu VM 몇 대 생성 가능?",
                  "클러스터 물리 메모리 512gb 에 4cpu VM 몇 대 생성 가능?", "esx08 메모리 512gb 이니까 4cpu VM 몇 대 생성 가능?",
                  # r7 P2-2: these kept the attached-before-VM check alive in the tests
                  "esx08 메모리 512gb 에 VM 몇 대 생성 가능?", "esx08 메모리 512gb 에서 VM 몇 대 생성 가능?",
                  "ks-mgmt-cl01 메모리 2tb 에서 VM 몇 대 생성 가능?"):
            self.assertFalse(specfit.asks(q), q)
            for l in (only, lab158()):
                out = ask(q, lab=l)
                self.assertNotEqual((out.get("used") or {}).get("basis"), "spec_fit", q)
                self.assertEqual(out.get("error"), "no_match", q)
        for q, want in ((ASKED, "esx08.rainbow.lab(호스트)에 VM(4 vCPU · 메모리 8 GB · 스토리지 100 GB)"),
                        ("esx08 호스트에 (4cpu, 8memory, 100gb storage) 기준으로 vm 몇 개 생성 가능해?", "VM(4 vCPU · 메모리 8 GB · 스토리지 100 GB)"),
                        ("esx08 에 4cpu 8gb 메모리 사양의 VM 몇 대 생성 가능?", "VM(4 vCPU · 메모리 8 GB)"),
                        ("esx08 에 cpu 4개 메모리 8gb 로 VM 몇 대 생성 가능?", "VM(4 vCPU · 메모리 8 GB)"),
                        ("esx08 에 VM 4 cpu 몇 대 생성 가능?", "VM(4 vCPU)"),
                        ("how many VMs with 4 vcpu and 8 gb memory can we create on esx08", "VM(4 vCPU · 메모리 8 GB)"),
                        ("esx08 에 4cpu/8gb 메모리/100gb 디스크 VM 몇 대 생성 가능?", "VM(4 vCPU · 메모리 8 GB · 스토리지 100 GB)")):
            self.assertIn(want, ask(q)["reply"], q)
        for q, want in (("host esx08 4 cpu 8gb memory, how many VMs can we create", "VM(4 vCPU · 메모리 8 GB)"),     # r7 M14
                        ("esx08 에 4cpu 8gb 메모리 사양인 VM 몇 대 생성 가능?", "VM(4 vCPU · 메모리 8 GB)")):           # r7 M15
            self.assertIn(want, ask(q)["reply"], q)
        # r7 P1-1: an HA/GPU word keeps main's HA or GPU answer -- the ask-back does not hide it.
        for q in ("esx08 에 4cpu 16gb 메모리 vGPU VM 몇 대 생성 가능?", "esx08 에 4cpu 8gb 메모리 vGPU 1개 VM 몇 대 생성 가능?",
                  "how many 8 vcpu 64gb memory GPU VMs can we create on esx08", "HA 고려하면 ks-mgmt-cl01 에 4cpu 8gb VM 몇 대 생성 가능?"):
            self.assertIsNone(specfit.refusal(q), q)
            self.assertNotEqual((ask(q).get("used") or {}).get("basis"), "spec_fit", q)

    def test_a_cluster_list_that_was_not_read_is_not_none(self):
        # r4 P2-3 (r5 M12): pick_clusters gives None for a failed read too.
        lab = lab158()
        lab.fail_kinds = {"ClusterComputeResource"}
        out = ask("클러스터에 4cpu VM 몇 대 생성 가능?", lab=lab)
        self.assertIn("클러스터 목록을 읽지 못했거나 클러스터가 없습니다", str(out))
        self.assertNotIn("0개", str(out))

    def test_one_token_is_one_joiner_and_a_particle(self):
        # r2 P2-4: syllables strung freely let "수요 기준으로" (demand-based) and "VM 인가" through.
        for q in ("수요 기준으로 esx08 에 4cpu VM 몇 대 생성 가능?", "esx08 에 4cpu VM 인가 몇 대 생성 가능?", "esx08 에 4cpu VM 과도 몇 대 생성 가능?",
                  "esx08 에 4cpu VM 몇 대 생성 가능해도", "esx08 에 4cpu VM 총수 몇 대 생성 가능?", "esx08 에 4cpu VM 의도 몇 대 생성 가능?",
                  "할당 기준으로 esx08 에 4cpu VM 몇 대 생성 가능?"):
            self.assertFalse(specfit.asks(q), q)

    def test_the_issues_sentence_as_the_model_and_a_person_would_resend_it(self):
        # r2 P3: one word more and main's "CPU (MHz), Memory Consumed (KB), Storage Path Name" table came back.
        for q in ("VCF Operations 에서 " + ASKED, "Ops 로 " + ASKED, ASKED + " 확인해줘", ASKED[:-2] + "한지 확인해 주세요",
                  "네 " + ASKED[:-2] + "한지 확인해줘", ASKED.replace(", ", ","), ASKED.replace("몇 개 생성 가능해", "몇개 생성가능해"),
                  "esx08 에 4cpu VM 몇 대 만들 수 있니", "esx08 에 4cpu VM 몇 대 만들 수 있죠", "esx08 에 4cpu VM 몇 대 만들 수 있을지",
                  "how many more VMs with 4 vcpu can we create on esx08", "esx08 에 VM 4 cpu 몇 대 생성 가능?",
                  "esx08 에 4cpu VM 을 최대 몇 대까지 생성 가능?"):
            self.assertTrue(specfit.asks(q), q)
            self.assertIn("esx08.rainbow.lab(호스트)에 VM(", ask(q)["reply"], q)

    def test_a_name_that_resolves_does_not_carry_one_that_does_not(self):
        out = ask("esx08 과 esx99 에 4cpu VM 몇 대 생성 가능?")
        self.assertEqual(out.get("error"), "no_match")
        self.assertIn("'esx99' 이름의 클러스터·호스트를 찾지 못했습니다", out["suggested_reply"])

    def test_a_list_that_was_not_read_is_not_no_such_object(self):
        # r2 P2-5: the host list answered 500 and the reply said "0 match".
        lab = lab158()
        lab.fail_kinds = {"HostSystem"}
        out = ask("ks-mgmt-cl01 의 esx08 에 4cpu VM 몇 대 생성 가능?", lab=lab)
        self.assertIn("'esx08' 이름의 클러스터·호스트를 목록을 끝까지 읽지 못해 확인하지 못했습니다", out["suggested_reply"])
        self.assertNotIn("0 match", str(out))


class TestTheLastRung(unittest.TestCase):
    def test_at_400_a_long_name_and_an_unread_resource_still_fit(self):
        # r2 P1-2: the last rung was not measured -- 406 with a 36-character host name, 444 with CPU unread too.
        lab = lab158()
        for r in lab.kinds["HostSystem"]:
            if r["identifier"] == "h1":
                r["resourceKey"]["name"] = "esx08-rack12-row03.mgmt.rainbow.lab.kr"
        del lab.latest["cpu|mhz_per_core"]["h1"]
        q = "esx08-rack12-row03.mgmt.rainbow.lab.kr 호스트에 4cpu, 8memory, 100gb storage 기준으로 vm 몇 개 생성 가능해?"
        for cap in (400, 300):
            out = ask(q, cap=cap, lab=lab)
            self.assertLessEqual(wire_len(out), cap, cap)
            self.assertIn("용량의 한계로", out["reply"], cap)


class TestWhoIsCounted(unittest.TestCase):
    def test_a_vm_whose_power_is_not_read_counts_as_on_and_one_read_as_off_does_not(self):
        lab = lab158()
        base = ask(ASKED, lab=lab)["reply"]
        self.assertIn("켜진 VM 2대에 구성된 메모리 합", base)
        lab = lab158()
        lab.power.pop("v4", None)                          # v4 was read as off; unread, it counts as on
        said = ask(ASKED, lab=lab)["reply"]
        self.assertIn("켜진 VM 3대에 구성된 메모리 합(전원 상태를 읽지 못한 1대는 켜진 것으로 봄)", said)

    def test_a_cluster_counts_the_vms_of_every_host_and_one_gone_is_not_counted(self):
        # h1 has v1·v2 on (v4 off), h2 has v3·v5 on; v5 has no configured memory in the fixture.
        said = ask("ks-mgmt-cl01 에 8gb 메모리 VM 몇 대 생성 가능?")["reply"]
        self.assertIn("켜진 VM 4대 중 1대의 구성 메모리를 읽지 못해", said)
        lab = lab158()
        lab.latest["mem|guest_provisioned"]["v5"] = 8388608 * 16
        self.assertIn("켜진 VM 4대에 구성된 메모리 합", ask("ks-mgmt-cl01 에 8gb 메모리 VM 몇 대 생성 가능?", lab=lab)["reply"])
        lab = lab158()
        lab.children["h1"] = lab.children["h1"] + [T.res("v8", "gone-vm", "VirtualMachine", gone=True)]
        self.assertIn("켜진 VM 2대에 구성된 메모리 합", ask(ASKED, lab=lab)["reply"])

class TestTheCapAndTheNeighbours(unittest.TestCase):
    def test_at_159s_cap_the_counts_the_limit_the_basis_and_every_datastore_fit(self):
        out = ask(ASKED, cap=1500)
        self.assertLessEqual(wire_len(out), 1500)
        said = out["reply"]
        for word in ("가장 적은 값인 CPU 용량의 한계로 7대", "| 메모리 |", "| 스토리지(데이터스토어 3개 합) |",
                     "ks-mgmt-cl01-ds-vsan01", "esx08-datastore1", "sc-nfs01-ds", "계산 기준"):
            self.assertIn(word, said)

    def test_smaller_caps_keep_the_verdict(self):
        for cap in (1000, 600, 400):
            out = ask(ASKED, cap=cap)
            self.assertLessEqual(wire_len(out), cap, cap)
            self.assertIn("가장 적은 값인 CPU 용량의 한계로 7대", out["reply"], cap)

    def test_the_average_vm_estimate_and_the_listing_keep_their_routes(self):
        self.assertNotEqual((ask("ks-mgmt-cl01 에 VM 몇 대 더 만들 수 있어?").get("used") or {}).get("basis"), "spec_fit")
        self.assertNotEqual((ask("8GB 메모리 VM 몇 개 있어?").get("used") or {}).get("basis"), "spec_fit")
        self.assertNotEqual((ask("esx08 호스트 CPU 사용률").get("used") or {}).get("basis"), "spec_fit")



class TestJoinersOfTheVmSizeO60(unittest.TestCase):
    """#956 O-60 ④: plain sentences with the size away from the VM word were asked back."""

    def test_the_english_with_clause_after_the_target_is_told_by_its_value(self):
        # #956 O-60 ④: the size after "create on <name> with" was asked back ("8 gb of memory" was not even read). The
        # form cannot tell the VM's size from the target's there (R998 P1: "on the cluster with 2 tb of memory" computed a
        # 2,048 GB VM), so the value does: under a quarter of the host it is the VM's.
        for q in ("how many VMs can we create on esx08 with 4 vcpu and 8 gb of memory",
                  "how many VMs can we create on esx08 with 4 vcpu and 8 gb of memory?",
                  "HOW MANY VMS CAN WE CREATE ON ESX08 WITH 4 VCPU AND 8 GB OF MEMORY",
                  "how many more VMs can we create on esx08 with 4 vcpus and 8gb ram",
                  "how many VMs with 4 vcpu and 8 gb of memory can we create on esx08",
                  "how many more VMs can we add to esx08 with 4 vcpu and 8gb of memory",
                  "how many VMs could you place on esx08 with 4 vcpu and 8 gb of memory",
                  "how many VMs can we spin up on esx08 with 4 vcpu and 8 gb memory",
                  "how many VMs of 4 vcpu and 8 gb of memory fit on esx08"):
            with self.subTest(q=q):
                self.assertTrue(specfit.asks(q))
                self.assertIn("esx08.rainbow.lab(호스트)에 VM(4 vCPU · 메모리 8 GB) --", ask(q)["reply"].split("\n")[0])
        self.assertIn("esx08.rainbow.lab(호스트)에 VM(4 vCPU) --",
                      ask("how many VMs can we create on esx08 with 4 vcpu")["reply"].split("\n")[0])
        self.assertIn("VM(4 vCPU · 메모리 8 GB · 스토리지 100 GB)", ask(
            "how many VMs can we create on esx08 with 4 vcpu, 8 gb of memory and 100 gb of disk")["reply"].split("\n")[0])
        # "create in", "deploy to" and a kind word before "with" join the same way.
        for q, size in (("how many VMs can I create on ks-mgmt-cl01 with 4 vcpu and 8 gb of memory", "VM(4 vCPU · 메모리 8 GB)"),
                        ("how many VMs can we create in ks-mgmt-cl01 with 8 vcpu and 32 gb of memory", "VM(8 vCPU · 메모리 32 GB)"),
                        ("how many VMs can I deploy to ks-mgmt-cl01 with 4 vcpu and 8 gb memory", "VM(4 vCPU · 메모리 8 GB)"),
                        ("how many VMs can we create on ks-mgmt-cl01 cluster with 4 vcpu and 8 gb of memory", "VM(4 vCPU · 메모리 8 GB)")):
            with self.subTest(q=q):
                self.assertIn(f"ks-mgmt-cl01(클러스터)에 {size} --", ask(q)["reply"].split("\n")[0])
        # The target's size: a quarter of the host or more is asked back, with the share said (R998 P1, #1120 QA F-4).
        for q, share in (("how many VMs can we create on esx08 host with 512 gb of memory", "'512 gb of memory'(메모리 총용량(1,024 GB)의 50%)"),
                         ("how many VMs can we create on esx08 with 512 gb of memory", "'512 gb of memory'(메모리 총용량(1,024 GB)의 50%)"),
                         ("how many VMs can we create on esx08 with 24 cores and 512 gb of memory", "'24 cores'(CPU 총용량(115.2 GHz)의 50%)")):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(out.get("error"), "no_match")
                self.assertIn(share, out["suggested_reply"])
                self.assertIn("의 크기로도, VM 한 대의 사양으로도 읽혀", out["suggested_reply"])
        # "the cluster with" is not attached at all; other words left are asked back by form, not sent to main.
        for q in ("how many VMs can we create on the cluster with 2 tb of memory",
                  "how many VMs can we create on esx08 with 4 vcpu and 8 gb of memory each",
                  "how many VMs can we create on esx08 with 4 vcpu and 8 gb of memory in the next week"):
            with self.subTest(q=q):
                self.assertFalse(specfit.asks(q))
                self.assertIn("VM 낱말에 붙지 않은 것이 있어", specfit.refusal(q) or "")
                self.assertNotEqual((ask(q).get("used") or {}).get("basis"), "spec_fit")
        # The target's own size said as the VM's is still caught by the 80 % check first.
        out = ask("how many VMs can we create on esx08 with 48 cores and 1 tb of memory")
        self.assertEqual(out.get("error"), "no_match")
        self.assertIn("CPU·메모리 총용량의 80% 이상", out["suggested_reply"])

    def test_memory_of_the_vm_joins_the_vm_size(self):
        # #973 r8 M15: dropping "의" from the joiners before the VM word survived every test -- "메모리의 VM" was computed
        # through no other path.
        for q, size in (("esx08 에 4cpu 8gb 메모리의 VM 몇 대 생성 가능?", "VM(4 vCPU · 메모리 8 GB)"),
                        ("esx08 에 4cpu 8gb 램의 VM 몇 대 생성 가능?", "VM(4 vCPU · 메모리 8 GB)"),
                        ("esx08 에 4cpu 100gb 디스크의 VM 몇 대 생성 가능?", "VM(4 vCPU · 스토리지 100 GB)"),
                        ("esx08 에 4cpu 8gb 메모리의 가상 머신 몇 대 생성 가능?", "VM(4 vCPU · 메모리 8 GB)"),
                        ("esx08 에 4cpu 8gb 메모리 급의 VM 몇 대 생성 가능?", "VM(4 vCPU · 메모리 8 GB)")):
            with self.subTest(q=q):
                self.assertTrue(specfit.asks(q))
                self.assertIn(f"esx08.rainbow.lab(호스트)에 {size} --", ask(q)["reply"].split("\n")[0])


class TestTheTargetsSizeIsToldByValueO60(unittest.TestCase):
    """#956 O-60 ①: "esx08 은 메모리 512gb, 4cpu VM 몇 대" -- the host's memory said before the VM's size was computed as one
    VM of 512 GB ("0대"): half of the host, under the 80 % check. The form only says a word-first piece before a
    number-first one MAY be the target's; the value decides (#1120 QA F-1: deciding by form stopped "메모리 16gb, 4cpu")."""

    def test_a_piece_of_a_quarter_of_the_target_or_more_is_asked_back(self):
        for q, piece in (("esx08 은 메모리 512gb, 4cpu VM 몇 대 생성 가능?", "'메모리 512gb'(메모리 총용량(1,024 GB)의 50%)"),
                         ("esx08 호스트는 메모리 512gb, 4cpu VM 몇 대 생성 가능?", "'메모리 512gb'("),
                         ("esx08 호스트가 메모리 512gb, 4cpu VM 몇 대 생성 가능?", "'메모리 512gb'("),
                         ("esx08 이 메모리 512gb, 4cpu VM 몇 대 생성 가능?", "'메모리 512gb'("),
                         ("esx08은 메모리 512gb, 4cpu VM 몇 대 생성 가능?", "'메모리 512gb'("),
                         ("esx08 은 메모리 512gb,4cpu VM 몇 대 생성가능?", "'메모리 512gb'("),
                         ("ESX08 은 메모리 512GB, 4CPU VM 몇 대 생성 가능?", "'메모리 512gb'("),
                         ("esx08 는 램 512gb, 4cpu VM 몇 대 만들 수 있어?", "'램 512gb'("),
                         ("esx08 은 메모리 512gb, 4cpu, 100gb 디스크 VM 몇 대 생성 가능?", "'메모리 512gb'("),
                         ("esx08 은 메모리 512gb, 4cpu VM 몇 대 생성 가능해? 알려줘", "'메모리 512gb'("),
                         ("VCF Operations 에서 esx08 은 메모리 512gb, 4cpu VM 몇 대 생성 가능?", "'메모리 512gb'("),
                         # No particle, no comma, other joiners (#1120 QA F-3).
                         ("esx08 메모리 512gb, 4cpu VM 몇 대 생성 가능?", "'메모리 512gb'("),
                         ("esx08 은 메모리 512gb 4cpu VM 몇 대 생성 가능?", "'메모리 512gb'("),
                         ("esx08 은 메모리 512gb · 4cpu VM 몇 대 생성 가능?", "'메모리 512gb'("),
                         ("esx08 은 디스크 50tb, 4cpu VM 몇 대 생성 가능?", "'디스크 50tb'(가장 큰 데이터스토어 ks-mgmt-cl01-ds-vsan01(121,615 GB)의 42%)"),
                         # A cluster whose hosts are not all read: the largest host read (#1120 QA F2-1), said so.
                         ("ks-mgmt-cl01 은 메모리 2tb, 4cpu VM 몇 대 생성 가능?",
                          "'메모리 2tb'(읽은 호스트 1대 가운데 가장 큰 esx08.rainbow.lab 의 메모리 총용량(1,024 GB)의 200%, 1대는 읽지 못함)"),
                         ("ks-mgmt-cl01 클러스터는 cpu 96개, 8gb 메모리 VM 몇 대 생성 가능?",
                          "'cpu 96개'(읽은 호스트 1대 가운데 가장 큰 esx08.rainbow.lab 의 CPU 총용량(115.2 GHz)의 200%, 1대는 읽지 못함)"),
                         # Word-first pieces only, or after a number-first one: still the value decides (#1120 QA F2-4).
                         ("esx08 은 메모리 512gb, cpu 4개 VM 몇 대 생성 가능?", "'메모리 512gb'(메모리 총용량(1,024 GB)의 50%)"),
                         ("esx08 은 메모리 512gb, 디스크 100gb VM 몇 대 생성 가능?", "'메모리 512gb'(메모리 총용량(1,024 GB)의 50%)"),
                         ("esx08 은 4cpu, 메모리 512gb VM 몇 대 생성 가능?", "'메모리 512gb'(메모리 총용량(1,024 GB)의 50%)"),
                         # "cpu" may be the host's (F2-5 contrast below).
                         ("esx08 은 cpu 16개, 64gb 메모리 VM 몇 대 생성 가능?", "'cpu 16개'(CPU 총용량(115.2 GHz)의 33%)")):
            with self.subTest(q=q):
                self.assertTrue(specfit.asks(q))
                out = ask(q)
                self.assertEqual(out.get("error"), "no_match")
                self.assertIn(piece, out["suggested_reply"])
                self.assertIn("의 크기로도, VM 한 대의 사양으로도 읽혀 가르지 않습니다", out["suggested_reply"])

    def test_a_small_piece_in_the_same_place_is_the_vms_size(self):
        # #1120 QA F-1/F-2: the regressions of the form-only round, and the demonstrative "이 클러스터".
        for q, name, want in (("esx08 은 메모리 16gb, 4cpu VM 몇 대 생성 가능?", "", "esx08.rainbow.lab(호스트)에 VM(4 vCPU · 메모리 16 GB) --"),
                              ("esx08 은 메모리 8gb, 4cpu, 100gb 디스크 VM 몇 대 생성 가능?", "", "VM(4 vCPU · 메모리 8 GB · 스토리지 100 GB) --"),
                              ("esx08 은 메모리 32기가, 8코어 VM 몇 대 생성 가능?", "", "VM(8 vCPU · 메모리 32 GB) --"),
                              ("esx08 호스트는 램 8g, 2cpu VM 몇 개 만들 수 있어?", "", "VM(2 vCPU · 메모리 8 GB) --"),
                              ("esx08 은 디스크 100gb, 4cpu 8gb 메모리 VM 몇 대 생성 가능?", "", "VM(4 vCPU · 메모리 8 GB · 스토리지 100 GB) --"),
                              ("esx08.rainbow.lab 은 메모리 16gb, 4cpu VM 몇 대 생성 가능?", "", "VM(4 vCPU · 메모리 16 GB) --"),
                              ("esx08 은 메모리 16gb 4cpu VM 몇 대 생성 가능?", "", "VM(4 vCPU · 메모리 16 GB) --"),
                              ("이 호스트 메모리 16gb, 4cpu VM 몇 대 생성 가능?", "esx08", "VM(4 vCPU · 메모리 16 GB) --"),
                              ("이 메모리 16gb, 4cpu VM 몇 대 생성 가능?", "esx08", "VM(4 vCPU · 메모리 16 GB) --"),
                              ("ks-mgmt-cl01 은 메모리 16gb, 4 vcpu VM 몇 대 생성 가능?", "", "ks-mgmt-cl01(클러스터)에 VM(4 vCPU · 메모리 16 GB) --"),
                              ("이 클러스터 램 32기가, 8코어 VM 몇 대 생성 가능?", "ks-mgmt-cl01", "ks-mgmt-cl01(클러스터)에 VM(8 vCPU · 메모리 32 GB) --"),
                              # One form throughout, or the word-first piece after the number-first one: the VM's list.
                              ("esx08 은 4cpu, 8gb 메모리 VM 몇 대 생성 가능?", "", "VM(4 vCPU · 메모리 8 GB) --"),
                              ("esx08 은 cpu 4개, 메모리 8gb VM 몇 대 생성 가능?", "", "VM(4 vCPU · 메모리 8 GB) --"),
                              ("esx08 은 4cpu, 메모리 16gb VM 몇 대 생성 가능?", "", "VM(4 vCPU · 메모리 16 GB) --"),
                              ("esx08 에 메모리 16gb, 4cpu VM 몇 대 생성 가능?", "", "VM(4 vCPU · 메모리 16 GB) --"),
                              # Word-first only and small (#1120 QA F2-4); "vcpu" is a VM's word only (F2-5).
                              ("esx08 은 메모리 16gb, cpu 4개 VM 몇 대 생성 가능?", "", "VM(4 vCPU · 메모리 16 GB) --"),
                              ("esx08 은 vcpu 16개, 64gb 메모리 VM 몇 대 생성 가능?", "", "VM(16 vCPU · 메모리 64 GB) --"),
                              ("esx08 은 vcpu 16, 메모리 16gb VM 몇 대 생성 가능?", "", "VM(16 vCPU · 메모리 16 GB) --"),
                              # The same meaning, other forms (#1120 QA F3-3, F3-4).
                              ("esx08 은 가상 CPU 16개, 64gb 메모리 VM 몇 대 생성 가능?", "", "VM(16 vCPU · 메모리 64 GB) --"),
                              ("esx08 은 v cpu 16개, 64gb 메모리 VM 몇 대 생성 가능?", "", "VM(16 vCPU · 메모리 64 GB) --"),
                              ("esx08 은 vcpus 16, 64gb 메모리 VM 몇 대 생성 가능?", "", "VM(16 vCPU · 메모리 64 GB) --"),
                              ("esx08 은 vcores 16, 64gb 메모리 VM 몇 대 생성 가능?", "", "VM(16 vCPU · 메모리 64 GB) --"),
                              ("esx08 은 vcore 16, 64gb 메모리 VM 몇 대 생성 가능?", "", "VM(16 vCPU · 메모리 64 GB) --")):
            with self.subTest(q=q):
                svc = T.service(lab158())
                self.assertIn(want, T.ask(svc, q, name)["reply"].split("\n")[0])

    def test_the_quarter_is_the_line_and_a_cluster_is_held_against_its_largest_host(self):
        # 1,023.8 GB x 0.25 = 255.9: 256 GB is asked back, 255 GB computed.
        self.assertEqual(ask("esx08 은 메모리 256gb, 4cpu VM 몇 대 생성 가능?").get("error"), "no_match")
        self.assertEqual(ask("esx08 은 메모리 255gb, 4cpu VM 몇 대 생성 가능?").get("status"), "ok")
        # A cluster with every host read: the largest host (1,024 GB), not the cluster's 3,327 GB.
        lab = lab158()
        lab.latest["mem|host_provisioned"]["h2"] = 1073550140 // 2
        lab.latest["cpu|capacity_provisioned"]["h2"] = 57600.0
        out = ask("ks-mgmt-cl01 은 메모리 300gb, 4cpu VM 몇 대 생성 가능?", lab=lab)
        self.assertEqual(out.get("error"), "no_match")
        self.assertIn("'메모리 300gb'(가장 큰 호스트 esx08.rainbow.lab 의 메모리 총용량(1,024 GB)의 29%)", out["suggested_reply"])
        self.assertEqual(ask("ks-mgmt-cl01 은 메모리 200gb, 4cpu VM 몇 대 생성 가능?", lab=lab).get("status"), "ok")
        self.assertEqual(ask("ks-mgmt-cl01 은 메모리 16gb, 4cpu VM 몇 대 생성 가능?", lab=lab).get("status"), "ok")
        self.assertIn("의 50%)", ask("ks-mgmt-cl01 은 메모리 512gb, 4cpu VM 몇 대 생성 가능?", lab=lab).get("suggested_reply", ""))
        # Exactly a quarter is asked back: a 1,024 GB host and 256 GB.
        lab = lab158()
        lab.latest["mem|host_provisioned"]["h1"] = 1073741824
        out = ask("esx08 은 메모리 256gb, 4cpu VM 몇 대 생성 가능?", lab=lab)
        self.assertEqual(out.get("error"), "no_match")
        self.assertIn("의 25%)", out["suggested_reply"])

    def test_a_cluster_with_a_host_unread_is_held_against_the_largest_host_read(self):
        # #1120 QA F2-1: the read host was dropped for the cluster's sum and the share shrank -- "메모리 512gb" was 2 VMs.
        # The unread count stands outside the host's brackets (#1120 QA F3-5: inside, it read as said of esx08).
        for q, share in (("ks-mgmt-cl01 은 메모리 512gb, 4cpu VM 몇 대 생성 가능?", "메모리 총용량(1,024 GB)의 50%, 1대는 읽지 못함)"),
                         ("ks-mgmt-cl01 은 메모리 800gb, 4cpu VM 몇 대 생성 가능?", "메모리 총용량(1,024 GB)의 78%, 1대는 읽지 못함)"),
                         ("ks-mgmt-cl01 은 cpu 40개, 8gb 메모리 VM 몇 대 생성 가능?", "CPU 총용량(115.2 GHz)의 83%, 1대는 읽지 못함)"),
                         ("how many VMs can we create on ks-mgmt-cl01 with 4 vcpu and 600 gb of memory",
                          "메모리 총용량(1,024 GB)의 59%, 1대는 읽지 못함)")):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(out.get("error"), "no_match")
                self.assertIn("(읽은 호스트 1대 가운데 가장 큰 esx08.rainbow.lab 의 " + share, out["suggested_reply"])
        self.assertEqual(ask("ks-mgmt-cl01 은 메모리 16gb, 4cpu VM 몇 대 생성 가능?").get("status"), "ok")
        # No host read: nothing to hold against -- asked back by form, not held against the cluster's sum.
        lab = lab158()
        del lab.latest["mem|host_provisioned"]["h1"]
        out = ask("ks-mgmt-cl01 은 메모리 16gb, 4cpu VM 몇 대 생성 가능?", lab=lab)
        self.assertEqual(out.get("error"), "no_match")
        self.assertIn("'메모리 16gb'(견줄 메모리 크기를 읽지 못함)", out["suggested_reply"])

    def test_a_lone_piece_can_only_be_the_vms_size(self):
        # #1120 QA F3-1: one piece taken as the target's size leaves no VM size -- the VM reading is the only one.
        for q, name, want in (("esx08 에 메모리 512gb VM 몇 대 생성 가능?", "", "esx08.rainbow.lab(호스트)에 VM(메모리 512 GB) --"),
                              ("esx08 에 cpu 12개 VM 몇 대 생성 가능?", "", "esx08.rainbow.lab(호스트)에 VM(12 vCPU) --"),
                              ("esx08 에서 cpu 16개짜리 VM 몇 대 만들 수 있어?", "", "esx08.rainbow.lab(호스트)에 VM(16 vCPU) --"),
                              ("esx08 에 메모리 256gb VM 몇 대 생성 가능?", "", "esx08.rainbow.lab(호스트)에 VM(메모리 256 GB) --"),
                              ("esx08 에 Memory 512GB VM 몇 대 생성 가능?", "", "esx08.rainbow.lab(호스트)에 VM(메모리 512 GB) --"),
                              ("esx08 에 디스크 50tb VM 몇 대 생성 가능?", "", "esx08.rainbow.lab(호스트)에 VM(스토리지 51,200 GB) --"),
                              ("ks-mgmt-cl01 에 cpu 32개 VM 몇 대 생성 가능?", "", "ks-mgmt-cl01(클러스터)에 VM(32 vCPU) --"),
                              ("esx08 에 가상 cpu 16개 VM 몇 대 생성 가능?", "", "esx08.rainbow.lab(호스트)에 VM(16 vCPU) --")):
            with self.subTest(q=q):
                self.assertEqual(specfit.doubts(q), [])
                self.assertIn(want, T.ask(T.service(lab158()), q, name)["reply"].split("\n")[0])
        # With another piece left it still may be the target's (asked back above); after "의" it is the target's to asks,
        # and the one piece is asked back by form, not sent to main's table -- a number-first one is not.
        q = "esx08 의 cpu 48개로 VM 몇 대 생성 가능?"
        self.assertFalse(specfit.asks(q))
        self.assertIn("'cpu 48개' 은(는) 대상(클러스터·호스트)의 크기로도", specfit.refusal(q) or "")
        self.assertIsNone(specfit.refusal("esx08 의 4cpu VM 몇 대 생성 가능?"))

    def test_an_unread_total_is_asked_back_by_form(self):
        # Nothing unread is taken as "small".
        lab = lab158()
        del lab.latest["mem|host_provisioned"]["h1"]
        out = ask("esx08 은 메모리 16gb, 4cpu VM 몇 대 생성 가능?", lab=lab)
        self.assertEqual(out.get("error"), "no_match")
        self.assertIn("'메모리 16gb'(견줄 메모리 크기를 읽지 못함)", out["suggested_reply"])
        lab = lab158()
        del lab.latest["cpu|capacity_provisioned"]["h1"]
        out = ask("ks-mgmt-cl01 은 cpu 8개, 16gb 메모리 VM 몇 대 생성 가능?", lab=lab)
        self.assertEqual(out.get("error"), "no_match")
        self.assertIn("'cpu 8개'(견줄 CPU 크기를 읽지 못함)", out["suggested_reply"])

    def test_a_total_of_zero_is_not_read(self):
        # #1120 Codex P2: latest_values keeps a 0; held against a host total of 0 the share divided by zero.
        q = "ks-mgmt-cl01 에 cpu 4개 8gb 메모리 VM 몇 대 생성 가능?"
        for h1, h2, want in ((0.0, None, "'cpu 4개'(견줄 CPU 크기를 읽지 못함)"),      # one host 0, the other unread
                             (0.0, 0.0, "'cpu 4개'(견줄 CPU 크기를 읽지 못함)")):      # every host 0
            with self.subTest(h1=h1, h2=h2):
                lab = lab158()
                lab.latest["cpu|capacity_provisioned"]["h1"] = h1
                if h2 is not None:
                    lab.latest["cpu|capacity_provisioned"]["h2"] = h2
                out = ask(q, lab=lab)
                self.assertEqual(out.get("error"), "no_match")
                self.assertIn(want, out["suggested_reply"])
        # A 0 host beside a read one: the read one is held against (9.6 of 57.6 GHz, 17 %) and it is computed.
        lab = lab158()
        lab.latest["cpu|capacity_provisioned"]["h1"] = 0.0
        lab.latest["cpu|capacity_provisioned"]["h2"] = 57600.0
        self.assertEqual(ask(q, lab=lab).get("status"), "ok")
        # A host target whose memory total is 0: asked back, no exception.
        lab = lab158()
        lab.latest["mem|host_provisioned"]["h1"] = 0.0
        self.assertEqual(ask("esx08 은 메모리 16gb, 4cpu VM 몇 대 생성 가능?", lab=lab).get("error"), "no_match")

    def test_a_sentence_that_is_not_computed_is_asked_back_by_form(self):
        # Words left over: no value can be read, so the form asks ("만약 …" went to main's catalogue table).
        for q in ("만약 esx08 은 메모리 512gb, 4cpu VM 몇 대 생성 가능?", "그럼 esx08 은 메모리 16gb, 4cpu VM 몇 대 생성 가능?"):
            with self.subTest(q=q):
                self.assertFalse(specfit.asks(q))
                self.assertIn("은(는) 대상(클러스터·호스트)의 크기로도", specfit.refusal(q) or "")
        # A loose size, or a size outside the VM's block, left too: the old reason, not the form's.
        for q in ("만약 esx08 은 메모리 512gb, 4cpu VM 몇 대 생성 가능? 100gb 기준",
                  "esx08 은 메모리 16gb 에 디스크 100gb, 4cpu VM 몇 대 생성 가능?"):
            with self.subTest(q=q):
                self.assertIn("VM 낱말에 붙지 않은 것이 있어", specfit.refusal(q) or "")
        # A joiner other than a comma or a blank is not the VM's block (main's reason); a past tense is not taken.
        for q in ("esx08 은 메모리 512gb 이고, 4cpu VM 몇 대 생성 가능?", "esx08 은 메모리 512gb 인데 4cpu VM 몇 대 생성 가능?"):
            with self.subTest(q=q):
                self.assertIn("VM 낱말에 붙지 않은 것이 있어", specfit.refusal(q) or "")
        self.assertIsNone(specfit.refusal("지난주에 esx08 은 메모리 512gb, 4cpu VM 몇 대 생성됐어?"))


if __name__ == "__main__":
    unittest.main()
