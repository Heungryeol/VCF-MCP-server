"""#638 되묻기 -- 이름 하나로 객체를 고르는 네 경로(지표·느려짐·히트맵·패킷 드롭)가 고를 수 없을 때 고르게 한다(관리자 승인안, 2026-11-15).

안 A·B 뒤에 남은 것: 정확히 맞는 후보 둘(dup01.a.lab·dup01.b.lab, 같은 이름의 호스트와 VM)은 Operations 가 먼저 준 쪽이 답했고(순서에
따라 다른 객체의 값), 이름 일부만 친 문장은 후보가 둘뿐이어도 not_found 였다. 이제 값을 내지 않고 후보와 칩을 준다(호출 없음).
After plans A and B two exact fits tied and the first one listed answered, and a typed part of a name was not_found
even with two candidates. Now the candidates and chips are given instead of a value, with no further call.
"""
from __future__ import annotations

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from test_slowdown import run, lab_service                        # noqa: E402
from test_metric_named_638 import MetricLab                        # noqa: E402
from product_mcp import namepick, paging, slowchart                # noqa: E402
from product_mcp.tools import wire_len                             # noqa: E402

INV = [
    ("v911", "esx08-holodeck-911", "VirtualMachine", "VMWARE"),
    ("v912", "esx08-holodeck-912", "VirtualMachine", "VMWARE"),
    ("tn8", "esx08.rainbow.lab", "TransportNode", "NSXTAdapter"),
    ("d8", "esx08.rainbow.lab_EUI.3", "Vsan2Disk", "VirtualAndPhysicalSANAdapter"),
    ("h8", "esx08.rainbow.lab", "HostSystem", "VMWARE"),
    ("hda", "dup01.a.lab", "HostSystem", "VMWARE"),
    ("hdb", "dup01.b.lab", "HostSystem", "VMWARE"),
    ("hw", "web01.rainbow.lab", "HostSystem", "VMWARE"),
    ("vw", "web01", "VirtualMachine", "VMWARE"),
    ("vsc", "sc-fill01", "VirtualMachine", "VMWARE"),
    ("cl1", "ks-mgmt-cl01", "ClusterComputeResource", "VMWARE"),
    ("dsc", "ks-mgmt-cl01-ds-vsan01", "Datastore", "VMWARE"),
    ("pg", "prod-web", "DistributedVirtualPortgroup", "VMWARE"),
    ("vp", "prod-web", "VirtualMachine", "VMWARE"),
] + [(f"q{i}", f"qa-node-{i}", "VirtualMachine", "VMWARE") for i in range(1, 7)]   # six that start with "qa-node"

# 네 경로의 같은 질문 꼴 -- {n} 에 이름 / The same question on each of the four paths; {n} takes the name.
PATHS = {"metric": "{n} 지난 24시간 CPU 사용률 추이", "slowdown": "{n} 어제 15시부터 느려졌어",
         "heatmap": "{n} CPU 히트맵 보여줘", "drop": "{n} 패킷 드롭 있어?"}


def ask(question, name="", cap=None, inventory=None):
    paging.clear()
    slowchart.forget_aside()
    client = MetricLab()
    client.inventory = INV if inventory is None else inventory
    svc = lab_service(client)
    if cap:
        svc.config.max_response_chars = cap
    out = run(svc.query(question, name=name))
    read = sorted(set(client.read) | {r for b in client.bodies for r in b.get("resourceId", [])})
    return out, read


def text(out):
    return out.get("reply") or out.get("suggested_reply") or ""


class TestTheTable(unittest.TestCase):
    def test_one_exact_fit_answers_as_before(self):
        for path, q in PATHS.items():
            with self.subTest(path=path):
                out, read = ask(q.format(n="esx08"))
                self.assertNotIn(out.get("error"), namepick.ASK_CODES, out)
                self.assertEqual(read, ["h8"], out)

    def test_two_exact_fits_ask_back_on_every_path_and_read_nothing(self):
        for path, q in PATHS.items():
            with self.subTest(path=path):
                out, read = ask(q.format(n="dup01"))
                self.assertEqual(out.get("error"), "name_ambiguous", out)
                self.assertEqual(read, [])
                self.assertEqual(text(out).split("\n")[0],
                                 "'dup01' 이름의 객체가 2개입니다: dup01.a.lab(호스트), dup01.b.lab(호스트). 어느 것인지 골라 주세요.")
                # 지표 문장에서 "호스트" 는 문장을 호스트 전체의 현재 사용률 표(#347)로 보낸다 -- 온전한 이름만으로 정해지면 빼고 싣는다.
                # On a metric sentence "호스트" sends it to every host's usage table (#347): left out when the name settles it.
                word = "" if path == "metric" else " 호스트"
                self.assertEqual(out["next"], [q.format(n="dup01.a.lab" + word), q.format(n="dup01.b.lab" + word)])
                self.assertEqual(out["used"]["source"], "follow-up")

    def test_the_answer_does_not_depend_on_the_order_operations_lists_them(self):
        for path, q in PATHS.items():
            with self.subTest(path=path):
                seen = set()
                for seed in range(5):
                    inv = INV[:]
                    random.Random(seed).shuffle(inv)
                    out, read = ask(q.format(n="dup01"), inventory=inv)
                    seen.add((out.get("error"), text(out), tuple(out.get("next") or ()), tuple(read)))
                self.assertEqual(len(seen), 1, seen)

    def test_a_host_and_a_vm_of_one_name_ask_back_unless_the_kind_is_said(self):
        for path, q in PATHS.items():
            with self.subTest(path=path):
                out, read = ask(q.format(n="web01"))
                self.assertEqual(out.get("error"), "name_ambiguous", out)
                self.assertIn("web01(VM), web01.rainbow.lab(호스트)", text(out).split("\n")[0])
                self.assertEqual(read, [])
                _, read = ask(q.format(n="web01 VM"))
                self.assertEqual(read, ["vw"])
                if path != "metric":             # "web01 호스트 … CPU 사용률" is the #347 host usage table, not this path
                    _, read = ask(q.format(n="web01 호스트"))
                    self.assertEqual(read, ["hw"])

    def test_vmkernel_is_not_a_kind_and_does_not_settle_it(self):
        out, read = ask("web01 지난 24시간 CPU 사용률 추이 VMkernel")
        self.assertEqual(out.get("error"), "name_ambiguous", out)
        self.assertEqual(read, [])

    def test_one_candidate_starting_with_the_piece_answers_and_says_so_on_line_one(self):
        for path, q in PATHS.items():
            with self.subTest(path=path):
                out, read = ask(q.format(n="sc-fill"))
                self.assertEqual(read, ["vsc"], out)
                self.assertNotIn(out.get("error"), ("not_found",) + namepick.ASK_CODES, out)
                first = (out.get("verdict") if path == "drop" and out.get("verdict") else text(out)).split("\n")[0]
                self.assertTrue(first.startswith("'sc-fill' 과 정확히 같은 이름은 없어 sc-fill01(VM) 의 값입니다."), first)

    def test_the_metric_answer_of_a_piece_names_the_object_and_its_chips_carry_the_full_name(self):
        out, _ = ask("sc-fill 지난 24시간 CPU 사용률 추이")
        self.assertTrue(text(out).split("\n")[2].startswith("sc-fill01 CPU 사용률"), text(out)[:200])
        self.assertTrue(any(c.startswith("sc-fill01의 ") for c in out.get("next") or []), out.get("next"))
        self.assertEqual(out["used"]["resource"], "sc-fill")

    def test_two_to_five_starting_candidates_ask_back(self):
        for path, q in PATHS.items():
            with self.subTest(path=path):
                out, read = ask(q.format(n="esx08-holodeck"))
                self.assertEqual(out.get("error"), "name_ambiguous", out)
                self.assertEqual(text(out).split("\n")[0],
                                 "'esx08-holodeck' 로 시작하는 객체가 2개입니다. 어느 것인지 골라 주세요: "
                                 "esx08-holodeck-911(VM), esx08-holodeck-912(VM).")
                self.assertEqual(out["next"], [q.format(n="esx08-holodeck-911 VM"), q.format(n="esx08-holodeck-912 VM")])
                self.assertEqual(read, [])

    def test_five_is_still_an_ask_back_and_six_asks_for_more_of_the_name(self):
        five = INV[:-1]
        out, _ = ask("qa-node 지난 24시간 CPU 사용률 추이", inventory=five)
        self.assertEqual(out.get("error"), "name_ambiguous", out)
        self.assertEqual(len(out["next"]), 5)
        out, read = ask("qa-node 지난 24시간 CPU 사용률 추이")
        self.assertEqual(out.get("error"), "name_too_short", out)
        self.assertTrue(text(out).startswith("'qa-node' 로 시작하는 객체가 6개입니다. 구체적인 객체 이름을 알려 주세요. 가까운 이름 5개: "),
                        text(out))
        self.assertEqual(len(out["next"]), 5)
        self.assertEqual(read, [])

    def test_a_name_that_fits_nothing_and_starts_nothing_is_still_not_found(self):
        for path, q in PATHS.items():
            with self.subTest(path=path):
                out, read = ask(q.format(n="esx99"))
                self.assertEqual(out.get("error"), "not_found", out)
                self.assertEqual(read, [])

    def test_a_named_portgroup_keeps_its_own_refusal(self):
        out, read = ask("prod-web 포트그룹 패킷 드롭 있어?")
        self.assertIn("DistributedVirtualPortgroup 종류라", text(out) or str(out))
        self.assertEqual(read, [])

    def test_the_name_argument_takes_the_same_rule(self):
        out, _ = ask("지난 24시간 CPU 사용률 추이", name="esx08-holodeck")
        self.assertEqual(out.get("error"), "name_ambiguous", out)
        self.assertEqual(out["next"][0], "esx08-holodeck-911 VM 지난 24시간 CPU 사용률 추이")

    def test_the_model_is_told_to_ask_the_person(self):
        out, _ = ask("dup01 지난 24시간 CPU 사용률 추이")
        self.assertIn("Do not pick one yourself", out["note"])
        self.assertIn("guessed name", out["note"])


class TestTheChipsGoBackToOneObject(unittest.TestCase):
    """칩을 다시 물으면 그 객체 하나의 답이어야 한다 -- 다시 되묻기면 실패.
    A chip asked again must answer for that one object; another ask-back is a failure."""

    def test_every_chip_of_every_ask_back_reads_its_object(self):
        by_name = {n.lower(): rid for rid, n, k, a in INV if k in namepick.PERF_KINDS}
        for path, q in PATHS.items():
            for piece in ("dup01", "web01", "esx08-holodeck", "qa-node"):
                out, _ = ask(q.format(n=piece))
                self.assertIn(out.get("error"), namepick.ASK_CODES, (path, piece, out))
                for chip, label in zip(out["next"], out["used"]["candidates"]):
                    with self.subTest(path=path, chip=chip):
                        again, read = ask(chip)
                        self.assertNotIn(again.get("error"), namepick.ASK_CODES + ("not_found",), again)
                        wanted = by_name[label.rsplit("(", 1)[0].lower()]
                        self.assertEqual(read, [wanted], again)

    def test_a_kind_word_that_would_send_the_chip_elsewhere_is_left_out_only_when_the_name_settles_it(self):
        out, _ = ask("web01 지난 24시간 CPU 사용률 추이")
        self.assertEqual(out["next"], ["web01 VM 지난 24시간 CPU 사용률 추이", "web01.rainbow.lab 지난 24시간 CPU 사용률 추이"])
        out, _ = ask("web01 어제 15시부터 느려졌어")
        self.assertEqual(out["next"], ["web01 VM 어제 15시부터 느려졌어", "web01.rainbow.lab 호스트 어제 15시부터 느려졌어"])

    def test_a_datastore_chip_on_a_metric_sentence_carries_no_kind_word_and_reads_that_datastore(self):
        inv = INV + [("ds1", "esx09-datastore-bay8", "Datastore", "VMWARE"), ("ds2", "esx09-datastore-bay9", "Datastore", "VMWARE")]
        out, _ = ask("esx09-datastore 지난 7일 지연 추이", inventory=inv)
        self.assertEqual(out["next"], ["esx09-datastore-bay8 지난 7일 지연 추이", "esx09-datastore-bay9 지난 7일 지연 추이"])
        again, read = ask(out["next"][0], inventory=inv)
        self.assertEqual(read, ["ds1"], again)

    def test_a_stated_vm_word_is_not_kept_in_a_chip_for_another_kind(self):
        inv = INV + [("rp40", "esx40", "ResourcePool", "VMWARE"), ("h40", "esx40.rainbow.lab", "HostSystem", "VMWARE")]
        out, _ = ask("esx40 VM 지난 24시간 CPU 사용률 추이", inventory=inv)
        self.assertEqual(out.get("error"), "name_ambiguous", out)
        self.assertEqual(out["next"], ["esx40 리소스풀 지난 24시간 CPU 사용률 추이", "esx40.rainbow.lab 지난 24시간 CPU 사용률 추이"])
        for chip, rid in zip(out["next"], ("rp40", "h40")):
            again, read = ask(chip, inventory=inv)
            self.assertEqual(read, [rid], again)

    def test_a_vm_word_that_would_make_a_topic_of_the_name_is_left_out(self):
        inv = INV + [("vcl", "web01-clone", "VirtualMachine", "VMWARE")]
        out, _ = ask("web01-cl 지난 24시간 CPU 사용률 추이", inventory=inv + [("vcl2", "web01-clone2", "VirtualMachine", "VMWARE")])
        self.assertEqual(out["next"][0], "web01-clone 지난 24시간 CPU 사용률 추이")     # not "web01-clone VM …" (VM clone topic)
        again, read = ask(out["next"][0], inventory=inv + [("vcl2", "web01-clone2", "VirtualMachine", "VMWARE")])
        self.assertEqual(read, ["vcl"], again)

    def test_a_kind_word_already_in_the_sentence_is_not_doubled(self):
        out, _ = ask("esx08-holodeck VM 지난 24시간 CPU 사용률 추이")
        self.assertEqual(out["next"][0], "esx08-holodeck-911 VM 지난 24시간 CPU 사용률 추이")

    def test_the_chip_kind_word_is_what_splits_a_host_and_a_vm(self):
        out, _ = ask("web01 CPU 히트맵 보여줘")
        self.assertEqual(out["next"], ["web01 VM CPU 히트맵 보여줘", "web01.rainbow.lab 호스트 CPU 히트맵 보여줘"])
        bare = [c.replace(" VM", "").replace(" 호스트", "") for c in out["next"]]
        again, _ = ask(bare[0])
        self.assertEqual(again.get("error"), "name_ambiguous")     # without the word "web01" is both again


class TestACutListSaysAmongTheRead(unittest.TestCase):
    def test_the_ask_back_says_it_counted_only_the_rows_read(self):
        crowd = [INV[0], INV[1]] + [(f"x{i}", f"esx08-holodeck-x_EUI.{i}", "Vsan2Disk", "SAN") for i in range(230)]
        for path, q in PATHS.items():
            with self.subTest(path=path):
                out, read = ask(q.format(n="esx08-holodeck"), inventory=crowd)
                self.assertTrue(text(out).startswith("읽은 후보 200개(전체 232개) 안에서 'esx08-holodeck' 를 하나로 정하지 못했습니다. "
                                                     "구체적인 객체 이름을 알려 주세요."), text(out))
                self.assertIn("esx08-holodeck-911(VM), esx08-holodeck-912(VM)", text(out))
                self.assertEqual(out["used"]["showing"], "200 of 232")
                self.assertEqual(read, [])

    def test_the_one_starting_candidate_of_a_cut_list_says_so_too(self):
        crowd = [INV[0]] + [(f"x{i}", f"esx08-holodeck-x_EUI.{i}", "Vsan2Disk", "SAN") for i in range(230)]
        out, read = ask("esx08-holodeck 어제 15시부터 느려졌어", inventory=crowd)
        # one starting candidate of a cut list is offered, never answered for: a better fit may be past the cut (650-1)
        self.assertEqual(read, [])
        self.assertTrue(text(out).startswith("읽은 후보 200개(전체 231개) 안에서 'esx08-holodeck' 를 하나로 정하지 못했습니다. "
                                             "구체적인 객체 이름을 알려 주세요. 읽은 것 가운데 'esx08-holodeck' 로 시작하는 객체 1개: "
                                             "esx08-holodeck-911(VM)."), text(out)[:200])
        self.assertEqual(out["next"], ["esx08-holodeck-911 VM 어제 15시부터 느려졌어"])


class TestTheCap(unittest.TestCase):
    LONG = [(f"l{i}", f"esx08-holodeck-a-very-long-nested-lab-vm-name-{i:02d}.rainbow.lab", "VirtualMachine", "VMWARE")
            for i in range(5)]

    def test_under_each_cap_every_name_stays_on_line_one(self):
        for path, q in PATHS.items():
            for cap in (2800, 1500, 1000):
                with self.subTest(path=path, cap=cap):
                    out, _ = ask(q.format(n="esx08-holodeck"), cap=cap, inventory=self.LONG)
                    self.assertEqual(out.get("error"), "name_ambiguous", out)
                    self.assertLessEqual(wire_len(out), cap)
                    first = text(out).split("\n")[0]
                    for _, n, _, _ in self.LONG:
                        self.assertIn(n, first)

    def test_a_tight_cap_drops_chips_but_never_candidates(self):
        out, _ = ask("esx08-holodeck 지난 24시간 CPU 사용률 추이", cap=1000, inventory=self.LONG)
        self.assertLess(len(out.get("next") or []), 5)
        self.assertEqual(out["used"]["total"], 5)
        self.assertIn("5개입니다", text(out))


if __name__ == "__main__":
    unittest.main()


class TestReview650(unittest.TestCase):
    """1회차 수정(리뷰 650) -- 잘린 목록, 검색 폴백의 "v", 종류 낱말의 점·줄표, 답할 수 없는 종류, 숫자로 이어지는 이름, 성능 종류가 아닌 객체.
    First fix round (review 650)."""

    @staticmethod
    def disks(host, n):
        return [(f"{host[:5]}d{i}", f"{host}_EUI.{i}", "Vsan2Disk", "VirtualAndPhysicalSANAdapter") for i in range(n)]

    def test_650_1_one_fit_by_a_short_name_in_a_cut_list_is_offered_not_answered(self):
        # dup01.b.lab past the cut: answering dup01.a.lab was a silent pick
        inv = [("hda", "dup01.a.lab", "HostSystem", "VMWARE")] + self.disks("dup01.a.lab", 210) + [
            ("hdb", "dup01.b.lab", "HostSystem", "VMWARE")]
        for path, q in PATHS.items():
            with self.subTest(path=path):
                out, read = ask(q.format(n="dup01"), inventory=inv)
                self.assertEqual(out.get("error"), "name_ambiguous", out)
                self.assertEqual(read, [])
                self.assertTrue(text(out).startswith("읽은 후보 200개(전체 212개) 안에서 'dup01' 을 하나로 정하지 못했습니다. "
                                                     "구체적인 객체 이름을 알려 주세요."), text(out))
                self.assertIn("dup01.a.lab(호스트)", text(out))
        # the full name typed has nothing longer to type: answered
        out, read = ask(PATHS["metric"].format(n="dup01.a.lab"), inventory=inv)
        self.assertEqual(read, ["hda"], out)

    def test_650_1_a_narrowed_list_without_the_stated_object_keeps_the_first_cut(self):
        # esx10 + 210 disks, then host esx1 past the cut: "esx1 VM …" re-reads VMs (none) and must not say "no esx1"
        inv = [("h10", "esx10.rainbow.lab", "HostSystem", "VMWARE")] + self.disks("esx10.rainbow.lab", 210) + [
            ("h1", "esx1.rainbow.lab", "HostSystem", "VMWARE")]
        for path, q in PATHS.items():
            with self.subTest(path=path):
                out, read = ask(q.format(n="esx1 VM"), inventory=inv)
                self.assertEqual(read, [], out)
                said = text(out) or out.get("detail") or ""
                self.assertNotIn("정확히 같은 이름은 없어", said)
                # esx10 (a sibling number) is offered from what was read, and the cut is said (650-1, 650b-1)
                self.assertTrue(said.startswith("읽은 후보 200개(전체 212개) 안에서 'esx1' 을 하나로 정하지 못했습니다."), out)

    def test_650_1_only_non_performance_rows_read_is_not_zero(self):
        inv = self.disks("ks-mgmt-cl01-esx01.rainbow.lab", 210) + [("cl1", "ks-mgmt-cl01", "ClusterComputeResource", "VMWARE")]
        out, _ = ask("ks-mgmt 지난 24시간 CPU 사용률 추이", inventory=inv)
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertIn("읽은 후보 200개(전체 211개) 안에는 'ks-mgmt' 이름의", out["detail"])
        self.assertNotIn("클러스터 0개", out["detail"])

    def test_650_2_a_one_letter_camel_piece_does_not_call_the_vcenter_mapping_api(self):
        for q in ("vMotion 실패", "esx08 vMotion 실패 원인", "ks-mgmt-cl01 vMotion 횟수", "vMotion 이후",
                  "VMkernel MTU 와 vDS MTU 비교", "vMotion VMkernel MTU 지난 7일 추이",
                  "sql 지난 24시간 CPU 사용률 추이 vMotion 때문인 것 같아"):
            with self.subTest(q=q):
                paging.clear()
                client = MetricLab()
                client.inventory = INV
                out = run(lab_service(client).query(q))         # lab_service: the search floor is off (0)
                self.assertFalse(any("vccpmappings" in url for _, url in client.calls), client.calls)
                if q == "ks-mgmt-cl01 vMotion 횟수":
                    # #767 O-48 (2026-11-27 B): vMotion 횟수 문장은 vmotion.py 가 stats/query 로 답한다(이 대역엔 값이 없어 no_data).
                    # 이 시험의 요지(한 글자 "v" 가 매핑 API 를 부르지 않는다)는 위 줄이 그대로 본다.
                    # #767 O-48: the vMotion count sentence is answered by vmotion.py via stats/query (no_data on this fake,
                    # which has no values). The point of this test -- the one-letter "v" never calls the mapping API -- is the line above.
                    self.assertEqual((out.get("used") or {}).get("op_id"), "post_suite_api_api_resources_stats_query", out)
                    continue
                self.assertEqual(out.get("error"), "no_match", out)

    def test_650_3_a_sentence_end_dot_and_a_compound_hyphen_keep_the_kind(self):
        svc = lab_service(MetricLab())
        for q, kind in (("List all VMs.", "VirtualMachine"), ("Show hosts.", "HostSystem"),
                        ("list datastores.", "Datastore"), ("list clusters.", "ClusterComputeResource"),
                        ("per-VM CPU usage top 5", "VirtualMachine"), ("VM-level CPU usage top 5", "VirtualMachine")):
            with self.subTest(q=q):
                self.assertEqual(svc._detect_resource_kind(q), kind)
        for q in ("esxi-01 상태", "bvx-testvm01 정보", "esx10-datastore-bay8 공간", "esx08.rainbow.lab CPU", "VMkernel", "vmk0"):
            with self.subTest(q=q):
                self.assertIsNone(svc._detect_resource_kind(q))

    def test_650_4_starts_are_counted_over_every_kind_and_an_unanswerable_one_is_named_not_chipped(self):
        inv = INV + [("dss", "ds-shared01", "Datastore", "VMWARE"), ("vds", "ds-shared01-backup", "VirtualMachine", "VMWARE")]
        out, read = ask("지난 24시간 CPU 사용률 추이", name="ds-shared", inventory=inv)
        self.assertEqual(out.get("error"), "name_ambiguous", out)
        self.assertEqual(read, [])
        self.assertIn("ds-shared01(데이터스토어, 이 질문의 지표 없음)", text(out))
        self.assertEqual(out["next"], ["ds-shared01-backup VM 지난 24시간 CPU 사용률 추이"])
        self.assertEqual(out["used"]["total"], 2)                     # never "the only one"
        # latency is a datastore metric: both are chipped
        out, _ = ask("지난 7일 디스크 지연 추이", name="ds-shared", inventory=inv)
        self.assertEqual(len(out.get("next") or []), 2, out)

    def test_650b_1_a_sibling_number_is_never_answered_for_but_is_offered(self):
        # #430: "esx1" must not answer with esx10's numbers -- but sibling numbers are counted for an ask-back (650b-1):
        # the first round made "esx0" (esx01, esx02 …) a not_found with no chip
        only = [("h10", "esx10.corp", "HostSystem", "VMWARE")]
        for path, q in PATHS.items():
            with self.subTest(path=path, case="esx10 only"):
                out, read = ask(q.format(n="esx1"), inventory=only)
                self.assertEqual(out.get("error"), "name_ambiguous", out)
                self.assertEqual(read, [])
                self.assertTrue(text(out).startswith("'esx1' 과 정확히 같은 이름은 없습니다. 이 객체인가요: esx10.corp(호스트)?"), text(out))
                self.assertEqual(len(out["next"]), 1)
        pair = [("h1", "esx01.corp", "HostSystem", "VMWARE"), ("h2", "esx02.corp", "HostSystem", "VMWARE")]
        for path, q in PATHS.items():
            with self.subTest(path=path, case="esx01 esx02"):
                out, read = ask(q.format(n="esx0"), inventory=pair)
                self.assertEqual(out.get("error"), "name_ambiguous", out)
                self.assertTrue(text(out).startswith("'esx0' 으로 시작하는 객체가 2개입니다."), text(out))
                self.assertEqual(read, [])
        many = [(f"a{i}", f"app-0{i}", "VirtualMachine", "VMWARE") for i in range(1, 8)]
        out, _ = ask(PATHS["metric"].format(n="app-0"), inventory=many)
        self.assertEqual(out.get("error"), "name_too_short", out)
        self.assertTrue(text(out).startswith("'app-0' 으로 시작하는 객체가 7개입니다. 구체적인 객체 이름을 알려 주세요."))

    def test_650b_3_particles_skip_trailing_punctuation_and_fit_the_last_sound(self):
        from product_mcp.namepick import eul, euro, gwa
        for word, want in (("VM (1)", ("을", "로", "과")), ("vSAN Cluster(ks-mgmt-cl01)", ("을", "로", "과")),
                           ("esx0", ("을", "으로", "과")), ("esx08-holodeck", ("를", "로", "와")), ("웹", ("을", "으로", "과")),
                           ("관리서버", ("를", "로", "와")), ("esx1", ("을", "로", "과")), ("", ("을(를)", "(으)로", "과(와)"))):
            with self.subTest(word=word):
                self.assertEqual((eul(word), euro(word), gwa(word)), want)

    def test_650_7_a_non_performance_object_of_the_name_is_named_and_the_starts_chipped(self):
        inv = [("cl1", "ks-mgmt-cl01", "ClusterComputeResource", "VMWARE"), ("dsc", "ks-mgmt-cl01-ds-vsan01", "Datastore", "VMWARE"),
               ("dom1", "ks-mgmt", "VCFDomain", "VcfAdapter")]
        out, read = ask("ks-mgmt 지난 24시간 CPU 사용률 추이", inventory=inv)
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertTrue(out["suggested_reply"].startswith("'ks-mgmt' 은(는) VCF 도메인(VCFDomain) 객체라"), out["suggested_reply"])
        self.assertEqual(out["next"], ["ks-mgmt-cl01 지난 24시간 CPU 사용률 추이"])      # the datastore has no CPU metric
        self.assertEqual(read, [])
        again, read = ask(out["next"][0], inventory=inv)
        self.assertEqual(read, ["cl1"], again)

    def test_a_not_found_names_the_same_closest_whatever_the_order(self):
        # ties used to fall to the order Operations listed them (review 650 harness: 142 sentences)
        inv = INV + [("h10", "esx10.rainbow.lab", "HostSystem", "VMWARE"), ("h11", "esx11.rainbow.lab", "HostSystem", "VMWARE")]
        for path, q in PATHS.items():
            with self.subTest(path=path):
                seen = set()
                for seed in range(5):
                    shuffled = inv[:]
                    random.Random(seed).shuffle(shuffled)
                    out, _ = ask(q.format(n="esx1"), inventory=shuffled)
                    seen.add(out.get("detail"))
                self.assertEqual(len(seen), 1, seen)

    def test_650_8_a_chip_carries_no_kind_word_of_another_kind(self):
        out, _ = ask("esx08-holodeck 클러스터 지난 7일 지연 추이")
        self.assertEqual(out["next"], ["esx08-holodeck-911 VM 지난 7일 지연 추이", "esx08-holodeck-912 VM 지난 7일 지연 추이"])
        again, read = ask(out["next"][0])
        self.assertEqual(read, ["v911"], again)
        # a slowdown sentence keeps its layer words ("스토리지" is the suspected layer, not a kind)
        out, _ = ask("esx08-holodeck 어제 15시부터 느려졌어 스토리지 지연 같아")
        self.assertIn("스토리지", out["next"][0])

    def test_650_6_a_chip_that_could_only_reach_another_path_is_not_offered(self):
        inv = INV + [("hw2", "web02", "HostSystem", "VMWARE"), ("vw2b", "web02", "VirtualMachine", "VMWARE")]
        out, _ = ask("web02 지난 24시간 CPU 사용률 추이", inventory=inv)
        self.assertEqual(out.get("error"), "name_ambiguous", out)
        self.assertIn("web02(호스트), web02(VM)", text(out))
        self.assertEqual(out["next"], ["web02 VM 지난 24시간 CPU 사용률 추이"])
        self.assertEqual(out["used"]["candidates"], ["web02(VM)"])
        out, _ = ask("web02 어제 15시부터 느려졌어", inventory=inv)       # off the metric path both are chipped
        self.assertEqual(len(out["next"]), 2)


class TestOtherNamingRules(unittest.TestCase):
    """650-7 은 이름 꼴이 아니라 Operations 가 준 객체의 종류로만 판정한다(관리자 11-15: 고객사마다 이름 규칙이 다르다). 159 의
    "도메인 → 도메인-cl01" 꼴이 아닌 이름들로 본다.
    650-7 judges by the kind Operations returns, never by a naming pattern (admin 11-15: every customer names things
    differently). Checked with names that do not follow 159's "domain -> domain-cl01" pattern."""

    DOM = "VCFDomain"

    def ask_cpu(self, n, inv):
        return ask(PATHS["metric"].format(n=n), inventory=inv)

    def test_a_domain_whose_cluster_does_not_start_with_its_name(self):
        inv = [("d1", "seoul-prd", self.DOM, "VcfAdapter"), ("c1", "prd-cluster-a", "ClusterComputeResource", "VMWARE")]
        out, read = self.ask_cpu("seoul-prd", inv)
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertTrue(out["detail"].startswith("'seoul-prd' 은(는) VCF 도메인(VCFDomain) 객체라"), out["detail"])
        self.assertNotIn("next", out)
        self.assertEqual(read, [])

    def test_an_upper_case_domain_and_its_upper_case_cluster(self):
        inv = [("d1", "DC1", self.DOM, "VcfAdapter"), ("c1", "DC1-CL01", "ClusterComputeResource", "VMWARE")]
        out, read = self.ask_cpu("DC1", inv)
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertIn("VCF 도메인(VCFDomain) 객체라", out["detail"])
        self.assertIn("DC1-CL01(클러스터)", out["detail"])
        self.assertEqual(len(out["next"]), 1)
        again, read = ask(out["next"][0], inventory=inv)
        self.assertEqual(read, ["c1"], again)

    def test_a_domain_and_a_cluster_of_one_name_answers_the_cluster(self):
        # the performance object of the exact name is what has the metric; the domain is not asked about
        inv = [("d1", "mgmt01", self.DOM, "VcfAdapter"), ("c1", "mgmt01", "ClusterComputeResource", "VMWARE")]
        out, read = self.ask_cpu("mgmt01", inv)
        self.assertEqual(read, ["c1"], out)

    def test_a_domain_no_object_starts_with_is_a_plain_honest_not_found(self):
        inv = [("d1", "wld-east", self.DOM, "VcfAdapter"), ("c1", "cl-a", "ClusterComputeResource", "VMWARE"),
               ("v1", "east-app-01", "VirtualMachine", "VMWARE")]
        out, read = self.ask_cpu("wld-east", inv)
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertIn("VCF 도메인(VCFDomain) 객체라", out["detail"])
        self.assertNotIn("east-app-01", out["detail"])          # a name containing it is not offered as if it started with it
        self.assertEqual(read, [])

    def test_the_rule_reads_the_kind_not_the_name(self):
        # the same names as a cluster (a performance kind) answer as a cluster: nothing keys on how the name looks
        inv = [("c0", "seoul-prd", "ClusterComputeResource", "VMWARE")]
        out, read = self.ask_cpu("seoul-prd", inv)
        self.assertEqual(read, ["c0"], out)
        inv = [("t1", "seoul-prd", "TransportNode", "NSXTAdapter"), ("v1", "seoul-prd-web", "VirtualMachine", "VMWARE")]
        out, _ = self.ask_cpu("seoul-prd", inv)
        self.assertIn("NSX 전송 노드(TransportNode) 객체라", out["detail"])
        self.assertEqual(out["next"], ["seoul-prd-web VM 지난 24시간 CPU 사용률 추이"])
