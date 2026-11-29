"""159 Open WebUI 2026-10-23 10:55 KST: "사용률이 높은 데이터스토어에 있는 vm들 알려줘" went to ops_top_n
(kind=Datastore, metric=usage) and came back as a used-GB ranking -- the biggest datastore (vSAN, 16% used)
first -- with no VM at all. vCenter's own path for "datastore + VMs" takes only shortage words and hands
"사용률" sentences back to Operations, so Operations answers: datastores by used %, and the VMs on the first.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ds_vms
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import ds_vms, paging                    # noqa: E402
from product_mcp.tools import wire_len                    # noqa: E402

import test_capacity_trend as lab                         # noqa: E402
from test_capacity_trend import res                       # noqa: E402


class VmsClient(lab.LabClient):
    """159 on 10-23: the vSAN datastore holds the most GB but is 16% used; esx09-datastore-bay8 is 87% used.
    In Operations the VMs on a datastore are its parents (ops-probe on .158, 10-23), next to its host."""

    KINDS = dict(lab.LabClient.KINDS, Datastore=[
        res("d2", "ks-mgmt-cl01-ds-vsan01", "Datastore"), res("d4", "esx09-datastore-bay8", "Datastore"),
        res("d1", "esx08-datastore-bay9", "Datastore"), res("d3", "sc-nfs01-ds", "Datastore")])
    LATEST = dict(lab.LabClient.LATEST, **{
        "diskspace|capacity": {"d1": 3577.0, "d2": 121615.0, "d3": 19.6, "d4": 3576.75},
        "capacity|used_space": {"d1": 12.7, "d2": 20023.2, "d3": 1.6, "d4": 3124.8447},
        "diskspace|freespace": {"d1": 3564.3, "d2": 101591.9, "d3": 18.0, "d4": 451.9}})
    PARENTS = {"d4": [res("v41", "ks-showroom-esx09", "VirtualMachine"),
                      res("v42", "261018-esx09-vcf911-esx-01a", "VirtualMachine"),
                      res("h9", "esx09", "HostSystem"), res("dc", "ks-dc", "Datacenter")],
               "d2": [res("v21", "bvx-mcp", "VirtualMachine")]}
    FAIL_PARENTS = False

    async def send(self, prepared):
        url = str(prepared.url)
        if prepared.method == "GET" and url.endswith("/relationships/parents"):
            if self.FAIL_PARENTS:
                return 503, {"message": "unavailable"}, {}
            rid = url.split("/resources/")[1].split("/")[0]
            return 200, {"resourceList": self.PARENTS.get(rid, [])}, {}
        return await super().send(prepared)


def service(cap=2_800):
    svc = lab.lab_service()
    svc.client = VmsClient()
    svc.config.max_response_chars = cap
    return svc


class TestDatastoreVms(unittest.TestCase):
    def setUp(self):
        paging.clear()

    def ask(self, q, svc=None):
        return asyncio.run((svc or service()).query(request=q))

    def test_the_159_sentence_ranks_by_used_percent_and_lists_the_vms_on_the_first(self):
        out = self.ask("사용률이 높은 데이터스토어에 있는 vm들 알려줘")
        reply = out["reply"]
        # The VMs are the answer: the first line names the datastore and the count, the table holds the VMs
        # (158 11:16: with the ranking table first and the VMs in a sentence below, it read as "no VMs").
        first = reply.splitlines()[0]
        self.assertIn("사용률이 높은(80% 이상, vSphere 기본 경고선) 데이터스토어는 esx09-datastore-bay8 (87.37%) 하나입니다",
                      first)
        self.assertIn("VM 은 2대", first)
        rows = [ln for ln in reply.splitlines() if ln.startswith("| ") and "---" not in ln]
        self.assertIn("VM", rows[0])
        self.assertEqual(len(rows), 3)
        self.assertIn("261018-esx09-vcf911-esx-01a", rows[1])
        self.assertIn("ks-showroom-esx09", rows[2])
        # Only VMs (not its host or datacenter), only the first datastore's.
        self.assertNotIn("ks-dc", reply)
        self.assertNotIn("bvx-mcp", reply)
        # Used %, not used GB: the 87% one is first, the 16% vSAN with the most GB after it.
        rank = next(ln for ln in reply.splitlines() if ln.startswith("사용률(used %)"))
        self.assertIn("1. esx09-datastore-bay8 87.37%", rank)
        self.assertLess(rank.index("esx09-datastore-bay8"), rank.index("ks-mgmt-cl01-ds-vsan01"))
        # .158 replay: "(데이터스토어 12개 중 사용률 = …)" read as one phrase.
        self.assertIn("(데이터스토어 4개 기준, 사용률 = 사용 / 총용량)", rank)
        self.assertIn("수집 주기(약 5분)", reply)

    def test_none_over_80_percent_says_so_instead_of_calling_the_first_high(self):
        # All at 15~56%: the first is only the highest, not a high one (user decision 2026-10-23).
        svc = service()
        svc.client.LATEST = dict(VmsClient.LATEST, **{"capacity|used_space": dict(
            VmsClient.LATEST["capacity|used_space"], d4=2022.0)})
        first = self.ask("사용률이 높은 데이터스토어에 있는 vm들 알려줘", svc)["reply"].splitlines()[0]
        self.assertTrue(first.startswith("사용률 80% 이상(vSphere 기본 경고선)인 데이터스토어는 없습니다."), first)
        self.assertIn("가장 높은 곳은 esx09-datastore-bay8 (56.53%)", first)
        self.assertNotIn("사용률이 높은", first)

    def test_several_over_80_percent_are_counted(self):
        svc = service()
        svc.client.LATEST = dict(VmsClient.LATEST, **{"capacity|used_space": dict(
            VmsClient.LATEST["capacity|used_space"], d1=3000.0)})
        first = self.ask("사용률이 높은 데이터스토어에 있는 vm들 알려줘", svc)["reply"].splitlines()[0]
        self.assertIn("80% 이상(vSphere 기본 경고선)인 데이터스토어는 2개이고, 가장 높은 곳은 esx09-datastore-bay8", first)
        # Two over the line but only the first one's VMs listed: say so, or "0대" reads as "no VMs on the
        # high datastores" (#62 QA M1; vCenter's shortage path counts the VMs of every one over the line).
        self.assertIn("VM 은 1위 데이터스토어 것만 보입니다.", first)

    def test_the_same_answer_whichever_ops_tool_the_model_picked(self):
        # ops_top_n passes "<request> <metric>" to the shared routes before its own ranking.
        out = asyncio.run(service()._shared_routes("사용률이 높은 데이터스토어에 있는 vm들 알려줘 usage", "", None))
        self.assertIsNotNone(out)
        self.assertIn("ks-showroom-esx09", out["reply"])

    def test_other_wordings_are_taken(self):
        for q in ("사용량이 많은 데이터스토어의 VM 목록", "가장 꽉 찬 데이터스토어에 있는 가상머신",
                  "여유 공간이 가장 적은 데이터스토어의 VM 보여줘", "제일 많이 찬 데이터스토어에 올라간 VM",
                  "VMs on the datastore with the highest usage"):
            with self.subTest(q=q):
                self.assertTrue(ds_vms.asks(q))

    def test_questions_other_paths_answer_are_not_taken(self):
        for q in ("데이터스토어 목록이랑 용량 보여줘", "사용률이 높은 데이터스토어 top 5", "VM 별 데이터스토어 용량",
                  # A threshold or a period is a different question; answering the top one would drop it.
                  "사용률 90% 이상인 데이터스토어의 VM", "지난 7일 사용률이 높은 데이터스토어의 VM",
                  "데이터스토어 사용률 추이와 VM",
                  # A named datastore, causes, how-to, alerts, latency, snapshots, VM counts.
                  "esx09-datastore-bay8 에 있는 VM", "데이터스토어 사용률이 높은 이유와 VM",
                  "데이터스토어 사용률 높을 때 VM 옮기는 방법", "데이터스토어 사용률 알림 VM",
                  "지연이 높은 데이터스토어의 VM", "스냅샷이 많은 데이터스토어의 VM",
                  "VM 이 가장 많은 데이터스토어"):
            with self.subTest(q=q):
                self.assertFalse(ds_vms.asks(q))

    def test_usage_that_describes_the_vm_or_adds_a_subject_is_not_taken(self):
        # Independent QA 10-23: each of these got "esx09-datastore-bay8 87% + its VMs" -- a plausible table for
        # another question. Only "full datastore" words, a VM word and filler may be in the sentence.
        for q in (# H1: the usage word describes the VM, or is a VM metric
                  "CPU 사용률이 높은 VM 이 있는 데이터스토어", "사용률이 높은 VM 의 데이터스토어",
                  "사용량이 많은 VM 의 데이터스토어 알려줘", "디스크 사용량이 많은 VM 과 데이터스토어",
                  "데이터스토어 사용률 높은 VM top 5", "사용률이 높은 데이터스토어의 VM 과 그 VM 의 CPU 사용률",
                  # M2: actions and filters
                  "사용률이 높은 데이터스토어의 VM 을 다른 곳으로 옮겨줘", "사용률이 높은 데이터스토어의 VM 삭제해",
                  "사용률이 높은 데이터스토어의 VM 정리해줘", "사용률이 높은 데이터스토어의 VM 중 회수 가능한 것",
                  "사용률이 높은 데이터스토어의 VM 중 꺼진 것", "사용률이 높은 데이터스토어의 VM 의 호스트",
                  # M3: a format or scope
                  "vSAN 데이터스토어 사용률 높은 VM", "사용률이 높은 NFS 데이터스토어의 VM",
                  "사용률이 높은 로컬 데이터스토어의 VM", "mgmt 클러스터의 사용률 높은 데이터스토어 VM",
                  # M4: periods and forecasts
                  "다음 주에 사용률이 높을 데이터스토어의 VM", "앞으로 사용률이 높아질 데이터스토어의 VM",
                  "한달간 사용률이 높은 데이터스토어의 VM", "평균 사용률이 높은 데이터스토어의 VM"):
            with self.subTest(q=q):
                self.assertFalse(ds_vms.asks(q))

    def test_more_natural_wordings_are_taken(self):
        # QA L9, and ops_top_n's "<request> <metric>".
        for q in ("which VMs are on the fullest datastore", "사용률 높은 데이터스토어에 VM 몇 대",
                  "사용률이 높은 데이터스토어에 있는 vm들 알려줘 disk usage", "데이터스토어 중 사용률이 가장 높은 곳의 VM"):
            with self.subTest(q=q):
                self.assertTrue(ds_vms.asks(q))

    def test_the_first_line_says_when_some_datastores_had_no_value(self):
        # QA M5: with the 87% one unread, "80% 이상은 없습니다" must not stand alone.
        svc = service()
        svc.client.LATEST = dict(VmsClient.LATEST, **{
            "capacity|used_space": {k: v for k, v in VmsClient.LATEST["capacity|used_space"].items() if k != "d4"},
            "diskspace|freespace": {k: v for k, v in VmsClient.LATEST["diskspace|freespace"].items() if k != "d4"}})
        first = self.ask("사용률이 높은 데이터스토어에 있는 vm들 알려줘", svc)["reply"].splitlines()[0]
        self.assertIn("없습니다", first)
        self.assertIn("값 없는 1개 제외", first)

    def test_several_datastores_asked_says_the_vms_are_the_first_ones(self):
        # QA M6: "상위 3개" set the ranking line only, which read as the VMs of all three.
        first = self.ask("사용률 높은 데이터스토어 상위 3개에 있는 VM 보여줘")["reply"].splitlines()[0]
        self.assertIn("VM 은 1위 데이터스토어 것만", first)

    def test_a_tie_with_the_first_is_named(self):
        svc = service()
        svc.client.LATEST = dict(VmsClient.LATEST, **{"capacity|used_space": dict(
            VmsClient.LATEST["capacity|used_space"], d1=3124.8447 * 3577.0 / 3576.75)})
        first = self.ask("사용률이 높은 데이터스토어에 있는 vm들 알려줘", svc)["reply"].splitlines()[0]
        self.assertIn("같은 사용률:", first)

    def test_a_very_small_cap_is_still_met(self):
        # QA L8: at 500 the answer was 624 -- the collection-cycle line goes last.
        for cap in (500, 1_000):
            with self.subTest(cap=cap):
                self.assertLessEqual(wire_len(self.ask("사용률이 높은 데이터스토어에 있는 vm들 알려줘", service(cap))), cap)

    def test_a_long_vm_list_fits_the_cap_and_pages_the_rest(self):
        svc = service(cap=1_000)
        svc.client.PARENTS = {"d4": [res(f"v{i}", f"vm-{i:03d}-long-name", "VirtualMachine") for i in range(60)]}
        out = self.ask("사용률이 높은 데이터스토어에 있는 vm들 알려줘", svc)
        self.assertLessEqual(wire_len(out), 1_000)
        self.assertIn("VM 은 60대", out["reply"])
        self.assertIn("나머지 보여줘", out["reply"])
        self.assertIn("esx09-datastore-bay8", out["reply"])

    def test_a_failed_relationship_read_is_said_not_shown_as_no_vm(self):
        svc = service()
        svc.client.FAIL_PARENTS = True
        reply = self.ask("사용률이 높은 데이터스토어에 있는 vm들 알려줘", svc)["reply"]
        self.assertIn("읽지 못했습니다", reply)
        self.assertNotIn("0대", reply)
        # The ranking still stands.
        self.assertIn("87.37", reply)

    def test_no_vm_on_the_first_is_zero_by_the_relationship_read(self):
        svc = service()
        svc.client.PARENTS = {}
        self.assertIn("VM 은 0대", self.ask("사용률이 높은 데이터스토어에 있는 vm들 알려줘", svc)["reply"])

    def test_no_value_at_all_keeps_the_old_path(self):
        svc = service()
        svc.client.LATEST = dict(lab.LabClient.LATEST)
        self.assertNotIn("사용률(used %)", str(self.ask("사용률이 높은 데이터스토어에 있는 vm들 알려줘", svc)))


if __name__ == "__main__":
    unittest.main()
