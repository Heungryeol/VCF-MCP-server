"""#623 -- "esx08 어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아" → "'esx08' 이름의 VM·호스트 0개(closest: esx08-holodeck-911)".

159 의 Operations 는 이름 "esx08" 로 물으면 호스트(FQDN `esx08.rainbow.lab`)와 이름이 esx08 로 시작하는 VM, 같은 호스트의
NSX·vSAN 객체를 함께 돌려준다. 짐작을 붙이지 않은 문장은 호스트를 골랐고, 붙인 문장은 "VMkernel" 안의 "vm" 이 종류 힌트가 되어
VM 을 골랐다 -- 호출부(slowdown.name_fits)가 그 VM 을 거절해, 있는 호스트를 "0개" 라고 답했다.
The 159-shaped inventory: asking for "esx08" returns the host under its FQDN, VMs whose names start with esx08, and the
same host's NSX / vSAN objects. Without the hunch the host was picked; with it the "vm" inside "VMkernel" became the
kind hint, a VM was picked, slowdown.name_fits rejected it, and the existing host was reported as "0 found".
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from test_slowdown import DROP_RX, LabClient, lab_service, run        # noqa: E402
from product_mcp.tools import wire_len                                 # noqa: E402

# (id, name, kind, adapter) -- the order is the one that failed: the VMs come before the host.
INVENTORY = [
    ("v911", "esx08-holodeck-911", "VirtualMachine", "VMWARE"),
    ("v912", "esx08-holodeck-912", "VirtualMachine", "VMWARE"),
    ("tn8", "esx08.rainbow.lab", "TransportNode", "NSXTAdapter"),
    ("d8", "esx08.rainbow.lab_EUI.3", "Vsan2Disk", "VirtualAndPhysicalSANAdapter"),
    ("ds8", "esx08-local-ds", "Datastore", "VMWARE"),
    ("h8", "esx08.rainbow.lab", "HostSystem", "VMWARE"),
    # one short name carried by a host (FQDN) and a VM (bare)
    ("hw", "web01.rainbow.lab", "HostSystem", "VMWARE"),
    ("vw", "web01", "VirtualMachine", "VMWARE"),
    # a name only non-performance kinds carry, beside a VM that merely starts with it
    ("tn7", "edge07.rainbow.lab", "TransportNode", "NSXTAdapter"),
    ("v7", "edge07-test", "VirtualMachine", "VMWARE"),
    # review 636-1: a portgroup and a VM under one name, beside a VM that starts with it
    ("pg", "prod-web", "DistributedVirtualPortgroup", "VMWARE"),
    ("vp", "prod-web", "VirtualMachine", "VMWARE"),
    ("vp1", "prod-web-01", "VirtualMachine", "VMWARE"),
    # review 636-2: a host Operations holds under its short name
    ("h20", "esx20", "HostSystem", "VMWARE"),
    ("v20", "esx20-nested", "VirtualMachine", "VMWARE"),
    # review 636b-2: a cluster, and datastores, under names a sentence may call a host / a VM
    ("cl1", "ks-mgmt-cl01", "ClusterComputeResource", "VMWARE"),
    ("dsc", "ks-mgmt-cl01-ds-vsan01", "Datastore", "VMWARE"),
    ("dss", "ds-shared01", "Datastore", "VMWARE"),
    ("vds", "ds-shared01-backup", "VirtualMachine", "VMWARE"),
]


class Lab159(LabClient):
    """Operations' name filter as 159 showed it: every resource whose name contains the asked text; with a
    resourceKind, those of that kind only. `fail_kind_lookup` makes the lookup by kind answer HTTP 500."""

    inventory = INVENTORY
    fail_kind_lookup = False

    async def send(self, prepared):
        if prepared.method != "GET":
            return await super().send(prepared)
        self.calls.append((prepared.method, str(prepared.url)))
        query = prepared.query or {}
        asked = (query.get("name") or [""])[0].lower()
        kind_asked = query.get("resourceKind")
        kind_asked = kind_asked[0] if isinstance(kind_asked, list) else kind_asked
        self.lookups.append(kind_asked or "")
        if kind_asked and self.fail_kind_lookup:
            return 500, {"message": "internal"}, {}
        rows = [{"identifier": rid, "resourceKey": {"name": name, "resourceKindKey": kind, "adapterKindKey": adapter}}
                for rid, name, kind, adapter in self.inventory
                if asked and asked in name.lower() and kind_asked in (None, kind)]
        return 200, {"resourceList": rows}, {}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.lookups = []


def ask(question, name="", cap=None, extra=None, client=None):
    client = client or Lab159(extra=extra)
    svc = lab_service(client)
    if cap:
        svc.config.max_response_chars = cap
    out = run(svc.query(question, name=name))
    read = [body["resourceId"] for body in client.bodies]      # whose metrics the stats call asked for
    return out, read


SHORT = "esx08 어제 15시부터 느려졌어"
LONG = "esx08 어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아"


class TestTheHunchDoesNotChangeTheObject(unittest.TestCase):
    def test_the_reported_sentence_compares_the_host(self):
        out, read = ask(LONG)
        self.assertIsNone(out.get("error"), out)
        self.assertIn("esx08.rainbow.lab", out["reply"])
        self.assertIn("전후 비교", out["reply"])
        self.assertTrue(read and all(ids == ["h8"] for ids in read), read)

    def test_it_is_the_answer_of_the_sentence_without_the_hunch(self):
        short, short_read = ask(SHORT)
        long_, long_read = ask(LONG)
        self.assertEqual(short_read, long_read)
        self.assertEqual(short["next"], long_["next"])
        self.assertEqual(short["reply"], long_["reply"])        # "VMkernel MTU" names no layer: the same table

    def test_the_name_argument_and_other_hunches_go_the_same_way(self):
        for question, name in [("어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아", "esx08"),
                               ("ESX08 어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아", ""),
                               ("esx08 어제 15시부터 느려졌어 vMotion 때문인 것 같아", ""),
                               ("esx08 어제 15시부터 느려졌어 vmk0 문제 같아", ""),
                               ("esx08 어제 15시부터 느려졌어 네트워크 문제인가", ""),
                               # "스토리지" is the datastore kind word, and esx08-local-ds is a datastore
                               ("esx08 어제 15시부터 느려졌어 스토리지 지연 같아", ""),
                               ("esx08 언제부터 느려졌는지 모르겠어 VMkernel MTU 문제인 것 같아", "")]:
            with self.subTest(question=question):
                out, read = ask(question, name)
                self.assertIsNone(out.get("error"), out)
                self.assertIn("esx08.rainbow.lab", out["reply"])
                self.assertTrue(read and all(ids == ["h8"] for ids in read), read)
                self.assertTrue(all(chip.startswith("esx08.rainbow.lab ") for chip in out["next"]), out["next"])

    def test_the_heatmap_and_the_drop_count_use_the_same_pick(self):
        out, read = ask("esx08 CPU 히트맵 vMotion 시간대 보려고")
        self.assertIsNone(out.get("error"), out)
        self.assertTrue(read and all(ids == ["h8"] for ids in read), read)
        out, read = ask("esx08 VMkernel 패킷 드롭 있어?")
        self.assertNotEqual(out.get("error"), "not_found", out)   # the lab client has no drop keys: no_data, of the host
        self.assertTrue(read and all(ids == ["h8"] for ids in read), read)


class TestWhatStaysAsItWas(unittest.TestCase):
    def test_a_name_nothing_carries_is_still_not_found(self):
        out, read = ask("esx99 어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아")
        self.assertEqual(out["error"], "not_found")
        self.assertEqual(read, [])

    def test_a_prefix_is_not_a_name_and_no_object_is_compared(self):
        # #638 되묻기: 이름 조각은 not_found 대신 후보를 보여 고르게 한다 -- 여전히 어느 객체의 값도 읽지 않는다.
        # #638 ask-back: a piece of a name now lists the candidates instead of not_found; still no object's values are read.
        out, read = ask("esx08-holodeck 어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아")
        self.assertEqual(out["error"], "name_ambiguous", out)
        self.assertIn("'esx08-holodeck' 로 시작하는 객체가", out["suggested_reply"])
        self.assertEqual(read, [])
        # "esx0" + another digit: sibling numbers are offered, never answered for (650-5, 650b-1)
        out, read = ask("esx0 어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아")
        self.assertIn(out["error"], ("name_ambiguous", "name_too_short"), out)
        self.assertEqual(read, [])

    def test_a_vm_named_exactly_is_the_vm(self):
        out, read = ask("esx08-holodeck-911 어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아")
        self.assertIsNone(out.get("error"), out)
        self.assertTrue(read and all(ids == ["v911"] for ids in read), read)

    def test_between_two_objects_of_the_name_the_kind_word_still_decides(self):
        out, read = ask("web01 어제 15시부터 느려졌어")
        # no kind word: asked back since #638 (it was the host, whichever Operations listed first among equals)
        self.assertEqual(out.get("error"), "name_ambiguous", out)
        self.assertEqual(read, [])
        _, read = ask("web01 VM 어제 15시부터 느려졌어")
        self.assertTrue(read and all(ids == ["vw"] for ids in read), read)
        _, read = ask("web01 호스트 어제 15시부터 느려졌어")
        self.assertTrue(read and all(ids == ["hw"] for ids in read), read)

    def test_a_name_only_non_performance_kinds_carry_is_not_narrowed_to_them(self):
        # edge07.rainbow.lab is an NSX transport node only: the answer stays "not found, closest …", not
        # "no metric set for kind TransportNode".
        out, read = ask("edge07 어제 15시부터 느려졌어")
        self.assertEqual(out["error"], "not_found")
        # since #638 650-7: says what edge07 is and offers the VM that starts with the name as a chip
        self.assertIn("'edge07' 은(는) NSX 전송 노드(TransportNode) 객체라", out["detail"])
        self.assertEqual(out["next"], ["edge07-test VM 어제 15시부터 느려졌어"])
        self.assertEqual(read, [])

    def test_the_metric_path_keeps_its_own_pick(self):
        # _perf_resource without named_only is the metric path's choice (test_slowdown.TestPerfResourceKindHint):
        # there "esx08 VM …" still means the VM whose name overlaps.
        svc = lab_service(Lab159())
        picked = run(svc._perf_resource("esx08", "esx08 VM CPU 사용률 추이"))
        self.assertEqual(picked["kind"], "VirtualMachine")
        picked = run(svc._perf_resource("esx08", "esx08 VM CPU 사용률 추이", named_only=True))
        self.assertEqual((picked["id"], picked["kind"]), ("h8", "HostSystem"))


class TestAKindWordThatNamesAnExistingObjectIsKept(unittest.TestCase):
    """Review 636-1: narrowing to performance kinds dropped the portgroup the sentence named, and the VM of the
    same name answered where main had said that a portgroup has no such metric."""

    def test_a_named_portgroup_is_not_answered_with_the_vm_of_the_same_name(self):
        for question in ("prod-web 포트그룹 패킷 드롭 있어?", "prod-web 포트그룹 어제 15시부터 느려졌어"):
            with self.subTest(question=question):
                out, read = ask(question)
                self.assertEqual(read, [], out)
                self.assertIn("DistributedVirtualPortgroup", str(out.get("detail")) + str(out.get("suggested_reply")))
        # the heatmap has no kind gate: main read the portgroup itself, and so does this
        out, read = ask("prod-web 포트그룹 CPU 히트맵")
        self.assertTrue(read and all(ids == ["pg"] for ids in read), read)
        self.assertEqual(out["used"]["resolved_kind"], "DistributedVirtualPortgroup")

    def test_without_the_kind_word_the_vm_of_that_name_answers(self):
        _, read = ask("prod-web 어제 15시부터 느려졌어")
        self.assertTrue(read and all(ids == ["vp"] for ids in read), read)


NOTE = "'esx08' 이름의 VM 은 없어 호스트 esx08.rainbow.lab 의 값입니다."


class TestAnotherKindThanTheOneSaidIsSaidOnLineOne(unittest.TestCase):
    """Review 636-2: "esx08 VM …" with no VM of that name got the host's values and the text never said host."""

    def test_the_comparison_opens_with_the_line_and_is_otherwise_the_hosts_answer(self):
        plain, _ = ask(SHORT)
        out, read = ask("esx08 VM 어제 15시부터 느려졌어")
        self.assertTrue(read and all(ids == ["h8"] for ids in read), read)
        self.assertEqual(out["reply"], NOTE + "\n\n" + plain["reply"])
        self.assertEqual(out["next"], plain["next"])
        self.assertLessEqual(wire_len(out), 2_800)

    def test_korean_kind_words_the_name_argument_and_a_short_named_host(self):
        for question, name, line in [
                ("esx08 가상머신 어제 15시부터 느려졌어", "", NOTE),
                ("VM 이 어제 15시부터 느려졌어", "esx08", NOTE),
                ("esx20 VM 어제 15시부터 느려졌어", "", "'esx20' 이름의 VM 은 없어 호스트 esx20 의 값입니다."),
                ("esx08-holodeck-911 호스트 어제 15시부터 느려졌어", "",
                 "'esx08-holodeck-911' 이름의 호스트는 없어 VM esx08-holodeck-911 의 값입니다.")]:
            with self.subTest(question=question):
                out, _ = ask(question, name)
                self.assertTrue(out["reply"].startswith(line + "\n\n"), out["reply"][:120])

    def test_the_heatmap_and_the_drop_count_open_with_it_too(self):
        out, read = ask("esx08 VM CPU 히트맵")
        self.assertTrue(out["reply"].startswith(NOTE + "\n\nesx08.rainbow.lab CPU 사용률 히트맵"), out["reply"][:120])
        self.assertTrue(read and all(ids == ["h8"] for ids in read), read)
        plain, _ = ask("esx08 CPU 히트맵")
        self.assertEqual(out["next"], plain["next"])
        # the lab client has no drop keys: the "could not read" reply carries the line as well
        out, _ = ask("esx08 VM 패킷 드롭 있어?")
        self.assertTrue(out["suggested_reply"].startswith(NOTE), out)
        # with drop counts: line one of `reply` and the `verdict` the model is told to copy first
        drops = {DROP_RX: lambda d, t: 3.0}
        out, read = ask("esx08 VM 패킷 드롭 있어?", extra=drops)
        plain, _ = ask("esx08 패킷 드롭 있어?", extra=drops)
        self.assertIsNone(out.get("error"), out)
        # review 636b-3: the line and the verdict are one line, and line one of `reply` is `verdict` again
        self.assertEqual(out["verdict"], NOTE + " " + plain["verdict"])
        self.assertEqual(out["reply"], NOTE + " " + plain["reply"])
        self.assertEqual(out["reply"].split("\n")[0], out["verdict"])
        self.assertEqual(out["reply"].count(NOTE), 1)
        self.assertEqual(out["next"], plain["next"])

    def test_under_a_tight_cap_line_one_of_the_drop_answer_still_holds_the_verdict(self):
        # 636b-3: at 1,000 `verdict` is dropped and the note says "copy line one of `reply`" -- that line was the
        # kind remark alone, so #462's guard sat on the wrong sentence.
        out, _ = ask("esx08 VM 패킷 드롭 있어?", cap=1_000, extra={DROP_RX: lambda d, t: 3.0})
        self.assertNotIn("verdict", out)
        first = out["reply"].split("\n")[0]
        self.assertTrue(first.startswith(NOTE + " esx08.rainbow.lab 판정(Verdict): "), first)
        self.assertLessEqual(wire_len(out), 1_000)

    def test_the_line_is_inside_the_cap(self):
        for cap in (2_800, 1_500, 1_000):
            for question in ("esx08 VM 어제 15시부터 느려졌어", "esx08 VM CPU 히트맵",
                             "esx08 VM 어제 15시부터 느려졌어 네트워크 문제인 것 같아"):
                with self.subTest(cap=cap, question=question):
                    out, _ = ask(question, cap=cap)
                    plain, _ = ask(question.replace(" VM", ""), cap=cap)
                    self.assertIn(NOTE, out["reply"])
                    # never past the cap where the answer without the line was inside it
                    if wire_len(plain) <= cap:
                        self.assertLessEqual(wire_len(out), cap)
            # a VM's answer with a changed metric: its table does not shrink, and at 1,500 the answer that fitted at
            # 1,481 went out at 1,547 with the line on
            out, _ = ask("esx08-holodeck-911 호스트 어제 15시부터 느려졌어", cap=cap)
            plain, _ = ask("esx08-holodeck-911 어제 15시부터 느려졌어", cap=cap)
            self.assertTrue(out["reply"].startswith("'esx08-holodeck-911' 이름의 호스트는 없어 VM esx08-holodeck-911 의 값입니다."))
            # 좁은 상한에서는 칩을 뒤에서부터 던다(slowdown.tighten, #658 후속) -- 줄이 붙은 답의 칩은 줄 없는 답의 칩의 앞부분이고,
            # 1,500 이상에서는 그대로다. 줄 없는 답이 상한을 넘던 때(1,000)에도 이제 상한 안이다.
            # Under a narrow cap the chips go from the end (slowdown.tighten): the chips of the answer with the line are
            # the head of the plain answer's, all of them from 1,500 up; and the cap holds even where the plain answer
            # used to be over it (1,000).
            chips, plain_chips = out.get("next") or [], plain.get("next") or []
            self.assertEqual(chips, plain_chips[:len(chips)])
            if cap >= 1_500:
                self.assertEqual(chips, plain_chips)
            self.assertLessEqual(wire_len(plain), cap)
            self.assertLessEqual(wire_len(out), cap)
        for cap in (2_800, 1_500, 1_000):
            out, _ = ask("esx08 VM 패킷 드롭 있어?", cap=cap, extra={DROP_RX: lambda d, t: 3.0})
            self.assertLessEqual(wire_len(out), cap)
            self.assertIn(NOTE, out["reply"])

    def test_a_kind_word_inside_another_word_or_a_layer_word_adds_nothing(self):
        for question in (LONG,
                         "esx08 어제 15시부터 느려졌어 vMotion 때문인 것 같아",
                         "esx08 어제 15시부터 느려졌어 vmk0 문제 같아",
                         "esx08 어제 15시부터 느려졌어 스토리지 지연 같아",
                         "esx08 어제 15시부터 느려졌어 VMs 전부 그런가 봐",
                         "esx08 CPU 히트맵 vMotion 시간대 보려고",
                         "esx08 호스트 어제 15시부터 느려졌어",          # the kind said is the kind picked
                         "web01 VM 어제 15시부터 느려졌어",              # a VM of that name exists
                         # 636b-7: both kinds said -- which one was asked is unknown
                         "esx08 ESXi host 의 VM 들이 어제 15시부터 느려졌어",
                         # 636b-7: VM web01 exists; the hint goes to the longer word "네트워크" -- since #638 the VM said
                         # answers (the ask-back narrows to the stated kind), before that the host did
                         "web01 VM 어제 15시부터 느려졌어 네트워크 문제인 것 같아"):
            with self.subTest(question=question):
                out, _ = ask(question)
                self.assertIsNone(out.get("error"), out)
                self.assertNotIn("이름의", out["reply"])
                # the kind line would be line one (slowdown.noted); a chart caption may say "지표의 값입니다" further down
                self.assertNotIn("의 값입니다", out["reply"].split("\n")[0])


class TestAPickOfAClusterOrADatastoreIsNamedToo(unittest.TestCase):
    """Review 636b-2: with VM and host as the only labels, a cluster or a datastore picked for "… 호스트 …" /
    "… VM …" went out unnamed -- and a datastore's "CPU heatmap" was drawn at all."""

    def test_a_cluster_asked_as_a_host_is_drawn_and_called_a_cluster(self):
        out, read = ask("ks-mgmt-cl01 호스트 CPU 히트맵 보여줘")
        self.assertIsNone(out.get("error"), out)
        self.assertTrue(out["reply"].startswith(
            "'ks-mgmt-cl01' 이름의 호스트는 없어 클러스터 ks-mgmt-cl01 의 값입니다.\n\n"), out["reply"][:120])
        self.assertTrue(read and all(ids == ["cl1"] for ids in read), read)

    def test_with_both_kinds_said_nothing_is_claimed_about_either(self):
        # 636b-7: the object here is neither a host nor a VM, so whichever kind a careless reading settled on would
        # claim "no host / no VM of that name" -- with both said, which one was asked is unknown.
        out, read = ask("ks-mgmt-cl01 호스트의 VM CPU 히트맵")
        self.assertIsNone(out.get("error"), out)
        self.assertTrue(read and all(ids == ["cl1"] for ids in read), read)
        self.assertNotIn("이름의", out["reply"])

    def test_a_datastore_asked_as_a_vm_or_a_host_gets_no_cpu_heatmap(self):
        out, read = ask("ds-shared01 VM CPU 히트맵")
        self.assertEqual(read, [], out)
        self.assertEqual(out["error"], "no_match")
        self.assertIn("'ds-shared01' 이름의 VM 은 없어", out["suggested_reply"])
        self.assertIn("데이터스토어 종류라 이 히트맵", out["suggested_reply"])

    def test_a_heatmap_asked_without_a_kind_word_or_with_the_objects_kind_is_as_it_was(self):
        for question, rid in (("ks-mgmt-cl01 CPU 히트맵", "cl1"), ("ks-mgmt-cl01 클러스터 CPU 히트맵", "cl1"),
                              ("ds-shared01 CPU 히트맵", "dss"), ("prod-web 포트그룹 CPU 히트맵", "pg")):
            with self.subTest(question=question):
                out, read = ask(question)
                self.assertTrue(read and all(ids == [rid] for ids in read), (read, out))
                self.assertNotIn("이름의", out.get("reply") or "")


class CutLab(Lab159):
    """Review 636b-1: host esx08, 230 VMs esx08-nested-NNN, then VM `esx08` -- the 232nd of 232, past limit=200."""
    inventory = ([("h8", "esx08.rainbow.lab", "HostSystem", "VMWARE")]
                 + [(f"n{i}", f"esx08-nested-{i:03d}", "VirtualMachine", "VMWARE") for i in range(230)]
                 + [("vx", "esx08", "VirtualMachine", "VMWARE")])


class CutLabNoVm(CutLab):
    inventory = CutLab.inventory[:-1]


class TestACutCandidateListDoesNotSayNone(unittest.TestCase):
    def test_the_vm_beyond_the_cut_is_found_by_a_lookup_of_that_kind(self):
        client = CutLab()
        out, read = ask("esx08 VM 어제 15시부터 느려졌어", client=client)
        self.assertEqual(client.lookups, ["", "VirtualMachine"])
        # the VM-only list is cut as well (231 > 200) and VM esx08 is its last row: still unread. Since #638 650-1 the
        # host read by its short name is not answered for -- the list was cut, so it is offered, not picked.
        self.assertEqual(out.get("error"), "name_ambiguous", out)
        self.assertEqual(read, [])
        self.assertTrue(out["suggested_reply"].startswith(
            "읽은 VM 후보 200개(전체 231개) 안에서 'esx08' 을 하나로 정하지 못했습니다. 구체적인 객체 이름을 알려 주세요. "
            "읽은 것 가운데 'esx08' 이름이 맞는 객체 1개: esx08.rainbow.lab(호스트)."),
            out["suggested_reply"][:160])
        self.assertEqual(out["next"], ["esx08.rainbow.lab 호스트 어제 15시부터 느려졌어"])

    def test_when_the_lookup_of_that_kind_fits_the_vm_itself_answers(self):
        # By name: host, 199 VMs, then 5 NSX objects and VM esx08 as row 206 of 236 -- past the cut. Among VMs alone it
        # is row 200 of 231: that list is cut too, but the VM is in what was read.
        nested = CutLab.inventory[1:-1]
        client = CutLab()
        client.inventory = (CutLab.inventory[:1] + nested[:199]
                            + [(f"t{i}", f"esx08.rainbow.lab-tn{i}", "TransportNode", "NSXTAdapter") for i in range(5)]
                            + CutLab.inventory[-1:] + nested[199:])
        out, read = ask("esx08 VM 어제 15시부터 느려졌어", client=client)
        self.assertEqual(client.lookups, ["", "VirtualMachine"])
        self.assertIsNone(out.get("error"), out)
        self.assertTrue(read and all(ids == ["vx"] for ids in read), read)
        self.assertNotIn("이름의", out["reply"])

    def test_no_vm_of_the_name_anywhere_is_said_from_what_was_read(self):
        out, read = ask("esx08 VM 어제 15시부터 느려졌어", client=CutLabNoVm())
        self.assertEqual(read, [])                                   # offered, not picked (650-1)
        self.assertIn("읽은 VM 후보 200개(전체 230개) 안에서 'esx08' 을 하나로 정하지 못했습니다", out["suggested_reply"])

    def test_a_failed_lookup_of_that_kind_keeps_the_first_lists_counts(self):
        client = CutLab()
        client.fail_kind_lookup = True
        out, read = ask("esx08 VM 패킷 드롭 있어?", client=client, extra=None)
        self.assertEqual(read, [])                                   # offered, not picked (650-1)
        text = out.get("reply") or out.get("suggested_reply")
        self.assertTrue(text.startswith("읽은 후보 200개(전체 232개) 안에서 'esx08' 을 하나로 정하지 못했습니다. 구체적인 객체 이름을 "
                                        "알려 주세요."), text[:140])

    def test_a_cut_list_without_a_kind_word_makes_no_second_lookup(self):
        client = CutLab()
        out, read = ask("esx08 어제 15시부터 느려졌어", client=client)
        self.assertEqual(client.lookups, [""])
        # VM `esx08` is past the cut: the host read by its short name is offered, not picked (650-1)
        self.assertEqual(out.get("error"), "name_ambiguous", out)
        self.assertEqual(read, [])

    def test_a_list_that_was_not_cut_makes_no_second_lookup_and_says_none(self):
        client = Lab159()
        out, _ = ask("esx08 VM 어제 15시부터 느려졌어", client=client)
        self.assertEqual(client.lookups, [""])
        self.assertTrue(out["reply"].startswith(NOTE), out["reply"][:120])


if __name__ == "__main__":
    unittest.main()
