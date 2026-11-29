"""159 Open WebUI 2026-10-23 (14:15~14:25 KST, bvx-merged) -- two Ops answers that drifted from the question:

- "ks-mgmt-cl01-ds-vsan01 데이터스토어에서 가장 많은 용량을 차지하고 있는 VM" -> "범위를 찾지 못해 전체 VM … 상위 5개":
  the ranking scope knew only clusters and hosts. A datastore's VMs are its parents in Operations.
- "사용률이 높은 데이터스토어 top 5", "… 지난 1달간 사용률 추이" -> used GB, where the biggest datastore (vSAN, 16%) wins.
  A datastore's "사용률" is capacity|usedSpacePct.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ds_followups
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import paging, scope                     # noqa: E402

import test_scope_trend as st                             # noqa: E402
from test_scope_trend import res                          # noqa: E402
import test_ds_vms as dv                                  # noqa: E402


class DatastoreLab(st.Lab):
    """The two-cluster lab plus datastores. The vSAN datastore holds v1·v3 (and its hosts as parents too);
    esx10's local datastore holds v7. VM disk usage in GB."""

    def __init__(self):
        super().__init__()
        self.kinds["Datastore"] = [res("d1", "ks-mgmt-cl01-ds-vsan01", "Datastore"),
                                   res("d2", "esx10-datastore-bay8", "Datastore")]
        self.parents = {"d1": [res("v1", "ks-ops", "VirtualMachine"), res("v3", "ks-vsp-d229f", "VirtualMachine"),
                               res("v9", "brcm-mcp-photon5-build", "VirtualMachine", gone=True),
                               res("h1", "esx08.rainbow.lab", "HostSystem")],
                        "d2": [res("v7", "prod-db", "VirtualMachine")]}
        self.latest["diskspace|used"] = {"v1": 300.0, "v2": 900.0, "v3": 120.0, "v7": 1800.0}

    async def send(self, prepared):
        url = str(prepared.url)
        if url.endswith("/relationships/parents"):
            rid = url.split("/resources/")[1].split("/")[0]
            return 200, {"resourceList": self.parents.get(rid, [])}, {}
        return await super().send(prepared)


class TestDatastoreScope(unittest.TestCase):
    def setUp(self):
        paging.clear()

    def test_vms_on_a_named_datastore_are_ranked_inside_it(self):
        svc = st.service(DatastoreLab())
        out = asyncio.run(svc._topn_query("ks-mgmt-cl01-ds-vsan01 데이터스토어에서 가장 많은 용량을 차지하고 있는 VM 보여줘",
                                          "diskspace|used", "VirtualMachine", 5, True, None, as_reply=True))
        reply = out["reply"]
        self.assertNotIn("범위를 찾지 못해", reply)
        self.assertTrue(reply.startswith("ks-mgmt-cl01-ds-vsan01 의 VM 2개 중"), reply[:120])
        # Only the datastore's VMs: v2 (900 GB) and v7 (1800 GB) are elsewhere, the gone v9 is not counted.
        self.assertLess(reply.index("ks-ops"), reply.index("ks-vsp-d229f"))
        self.assertNotIn("bvx-mcp", reply)
        self.assertNotIn("prod-db", reply)
        self.assertNotIn("esx08", reply)
        # A VM's disk figure is the whole VM, not its share of this datastore: said, not hidden.
        self.assertIn("VM 전체 기준", reply)

    def test_a_datastore_scope_without_a_kind_word_also_works(self):
        svc = st.service(DatastoreLab())
        out = asyncio.run(svc._topn_query("esx10-datastore-bay8 의 VM 디스크 사용량 top 3",
                                          "diskspace|used", "VirtualMachine", 3, True, None, as_reply=True))
        self.assertTrue(out["reply"].startswith("esx10-datastore-bay8 의 VM 1개 중"), out["reply"][:120])

    def test_a_nameless_object_inside_a_datastore_is_its_vm_even_when_the_model_says_datastore(self):
        """"esx09-datastore-bay8 데이터스토어에서 가장 많은 공간을 차지하고 있는 개체는?" -- 모델이 kind=Datastore 로
        보내자 데이터스토어 11개 순위(vsan01 20 TB 1위)가 나갔다(159 10-27 09:59, 158 10-29). 그 안의 VM 순위여야 한다."""
        svc = st.service(DatastoreLab())
        out = asyncio.run(svc._topn_query("esx10-datastore-bay8 데이터스토어에서 가장 많은 공간을 차지하고 있는 개체는?",
                                          "diskspace|used", "Datastore", 5, True, None, as_reply=True))
        reply = out["reply"]
        self.assertTrue(reply.startswith("esx10-datastore-bay8 의 VM 1개 중"), reply[:120])
        self.assertIn("prod-db", reply)
        self.assertNotIn("ks-mgmt-cl01-ds-vsan01", reply)
        # QA 10-29: "안에서/내에서/의/에서는", 종류 낱말 없는 이름도 같은 뜻이다 -- 모두 그 안의 VM.
        for q in ("esx10-datastore-bay8 데이터스토어 안에서 가장 많은 공간을 차지하는 것은 무엇인가요?",
                  "esx10-datastore-bay8 데이터스토어 내에서 공간을 제일 많이 쓰는 객체 알려줘",
                  "esx10-datastore-bay8 데이터스토어의 공간을 가장 많이 차지하는 개체는?",
                  "esx10-datastore-bay8 데이터스토어에서는 무엇이 가장 많은 공간을 차지해?",
                  "esx10-datastore-bay8 에서 가장 많은 공간을 차지하는 개체는?",
                  # 2차 QA: 제품 이름이 앞에 와도, "안의" 조사도.
                  "VCF Operations 에서 esx10-datastore-bay8 데이터스토어에서 가장 많은 공간을 차지하고 있는 개체 보여줘",
                  "esx10-datastore-bay8 데이터스토어 안의 개체 중 가장 큰 것은?"):
            out = asyncio.run(svc._topn_query(q, "diskspace|used", "Datastore", 5, True, None, as_reply=True))
            self.assertTrue(out["reply"].startswith("esx10-datastore-bay8 의 VM 1개 중"), (q, out["reply"][:120]))
        # 데이터스토어 자신의 값은 그대로 데이터스토어 순위(여유 공간·사용률·추이). "것 같아/무엇보다" 는 순위 대상이
        # 아니다 -- 2차 QA: "사용률이 얼마나 되는 것 같아?" 가 VM GB 순위로 바뀌었다(회귀).
        for q in ("esx10-datastore-bay8 데이터스토어에서 여유 공간이 얼마야?",
                  "esx10-datastore-bay8 데이터스토어의 사용률은?",
                  "esx10-datastore-bay8 데이터스토어의 사용률이 얼마나 되는 것 같아?",
                  "esx10-datastore-bay8 데이터스토어에서 여유 공간이 얼마나 되는 것 같아?",
                  "esx10-datastore-bay8 데이터스토어에서 사용률이 높은 것 같은데 맞아?",
                  "esx10-datastore-bay8 데이터스토어에서 남은 공간이 무엇보다 중요한데 얼마야?",
                  # 3차 QA: 제외 목록 밖의 "것/뭐" -- 순위 단서가 없으면 순위 대상이 아니다.
                  "esx10-datastore-bay8 데이터스토어의 사용률이 80% 넘는 것 맞아?",
                  "esx10-datastore-bay8 데이터스토어의 사용률이 80% 넘는 것 아닌가?",
                  "esx10-datastore-bay8 데이터스토어에서 여유 공간이 부족한 것 확인해줘",
                  "esx10-datastore-bay8 데이터스토어의 사용률이 얼마나 되는 것인지 알려줘",
                  "esx10-datastore-bay8 데이터스토어의 사용률이 얼마나 되는지 뭐라도 알려줘",
                  "esx10-datastore-bay8 데이터스토어의 지연시간이 높은 것 같지? 뭐가 문제야?",
                  "esx10-datastore-bay8 데이터스토어에서 여유 공간 얼마나 남은 것으로 보여?",
                  # 4차 QA: 최상급이 들어도 "맞아/언제/최대·최고(피크)" 는 데이터스토어 자신의 질문.
                  "esx10-datastore-bay8 데이터스토어의 사용률이 가장 높은 것 맞아?",
                  "esx10-datastore-bay8 데이터스토어의 사용률이 상위권인 것 맞아?",
                  "esx10-datastore-bay8 데이터스토어의 사용률이 가장 높았던 것은 언제야?",
                  "esx10-datastore-bay8 데이터스토어의 사용률이 최대 몇 % 까지 간 것인지 알려줘",
                  "esx10-datastore-bay8 데이터스토어의 지연시간이 최고 몇 ms 였는지 뭐라도 알려줘",
                  "esx10-datastore-bay8 데이터스토어에서 여유 공간이 가장 적었던 것이 언제인지 확인해줘",
                  "esx10-datastore-bay8 에서 stop 것은?",
                  # 5차 QA: "가장 최근" 은 순위가 아니라 시점.
                  "esx10-datastore-bay8 데이터스토어에서 가장 최근 사용률이 뭐야?",
                  "esx10-datastore-bay8 데이터스토어에서 제일 최근 값이 뭐야? 사용률"):
            out = asyncio.run(svc._topn_query(q, "diskspace|freespace", "Datastore", 5, True, None, as_reply=True))
            self.assertNotIn(" 의 VM ", out.get("reply", "") + str(out.get("error", "")), (q, out))
            self.assertNotIn("VirtualMachine", str(out.get("detail", "")), (q, out))
        # 순위 단서가 있는 "것/뭐" 는 그 안의 VM: "가장 큰 것은?", "제일 많이 쓰는 게 뭐야?" 꼴.
        for q in ("esx10-datastore-bay8 에서 다른 것보다 공간을 많이 쓰는 개체는?",
                  "esx10-datastore-bay8 데이터스토어에서 가장 큰 것은 뭐야?",
                  # 5차 QA: VM 이름을 대고 확인하는 "개체 맞아?" 는 그 안의 순위, 단서~것 사이 7낱말.
                  "esx10-datastore-bay8 에서 prod-db 가 가장 큰 개체 맞아?",
                  "esx10-datastore-bay8 에서 가장 큰 개체 언제 만들어졌어?",
                  "esx10-datastore-bay8 에서 가장 많은 공간을 스냅샷까지 포함해서 실제로 차지하고 있는 것은 무엇인가요?",
                  # 6차 QA: "가장 빨리/제일 먼저" 는 시점이 아니라 순위.
                  "esx10-datastore-bay8 에서 제일 먼저 정리해야 할 것은 뭐야?"):
            out = asyncio.run(svc._topn_query(q, "diskspace|used", "Datastore", 5, True, None, as_reply=True))
            self.assertTrue(out["reply"].startswith("esx10-datastore-bay8 의 VM 1개 중"), (q, out["reply"][:120]))
        # 호스트 이름이 든 데이터스토어(esx08-local): 공간 질문이 CPU 키로 끌려가지 않는다(3차 QA).
        lab = DatastoreLab()
        lab.kinds["Datastore"].append(res("d3", "esx08.rainbow.lab-local", "Datastore"))
        lab.parents["d3"] = [res("v7", "prod-db", "VirtualMachine")]
        svc = st.service(lab)
        for q, kind in (("esx08.rainbow.lab-local 에서 가장 많은 공간을 차지하는 개체는?", "Datastore"),
                        ("esx08.rainbow.lab-local 에서 가장 많은 공간을 차지하는 VM 은?", "VirtualMachine")):
            out = asyncio.run(svc._topn_query(q, "cpu|capacity_usagepct_average", kind, 5, True, None, as_reply=True))
            self.assertTrue(out["reply"].startswith("esx08.rainbow.lab-local 의 VM 1개 중 디스크 사용량"), (q, out["reply"][:120]))
        # 메모리·CPU 를 말한 질문은 그 키 그대로(4차 QA: "용량" 낱말만 보고 디스크로 덮었다).
        # (이 랩의 VM 에는 메모리·CPU 값이 없어 no_data 로 끝난다 -- 어느 키로 갔는지는 detail 에 남는다.)
        out = asyncio.run(svc._topn_query("esx08.rainbow.lab-local 에서 메모리 용량이 가장 큰 개체는?",
                                          "mem|usage_average", "Datastore", 5, True, None, as_reply=True))
        self.assertIn("mem|usage_average", str(out.get("detail")) + str(out.get("used")), out)
        out = asyncio.run(svc._topn_query("esx08.rainbow.lab-local 에서 CPU 를 가장 많이 쓰는 개체는?",
                                          "cpu|capacity_usagepct_average", "Datastore", 5, True, None, as_reply=True))
        self.assertIn("cpu|", str(out.get("detail")) + str(out.get("used")), out)
        self.assertNotIn("diskspace", str(out.get("detail")) + str(out.get("used")), out)
        # 종류 낱말이 있으면 그것이 이긴다: "… 호스트는?" 은 호스트.
        self.assertEqual(scope.ranked_kind(svc, "esx10-datastore-bay8 데이터스토어에서 가장 바쁜 호스트는?", "Datastore"),
                         "HostSystem")
        # 이름 없이 "데이터스토어 중 … 것" 은 데이터스토어 자신의 순위 그대로.
        self.assertEqual(scope.ranked_kind(svc, "데이터스토어 중 가장 많은 공간을 차지하는 것은?", "Datastore"),
                         "Datastore")
        # 데이터스토어 자신의 값을 묻는 문장(eval Q2b)도 그대로.
        self.assertEqual(scope.ranked_kind(svc, "ks-mgmt-cl01-ds-vsan01 의 Latency 10ms 초과", "Datastore"),
                         "Datastore")

    def test_a_failed_relationship_read_is_said_not_ranked_over_everything(self):
        lab = DatastoreLab()

        async def failing(prepared, _orig=lab.send):
            if str(prepared.url).endswith("/relationships/parents"):
                return 500, {"message": "internal error"}, {}
            return await _orig(prepared)
        lab.send = failing
        out = asyncio.run(st.service(lab)._topn_query("ks-mgmt-cl01-ds-vsan01 데이터스토어의 VM 디스크 사용량 top 5",
                                                      "diskspace|used", "VirtualMachine", 5, True, None, as_reply=True))
        text = str(out)
        self.assertIn("읽지 못했습니다", text)
        self.assertNotIn("prod-db", text)

    def test_a_failed_datastore_list_is_unconfirmed_not_zero_match(self):
        # Independent QA 10-25 M1: the 500 was swallowed and the answer said the name does not exist.
        lab = DatastoreLab()
        lab.fail_kinds = {"Datastore"}
        text = str(asyncio.run(st.service(lab)._topn_query(
            "ks-mgmt-cl01-ds-vsan01 데이터스토어의 VM 디스크 사용량 top 5", "diskspace|used", "VirtualMachine", 5, True,
            None, as_reply=True)))
        self.assertIn("확인하지 못했습니다", text)
        self.assertNotIn("0 match", text)

    def test_vsandatastore_is_one_word_not_a_name_plus_a_kind(self):
        # QA L6: "vsanDatastore" split into vsan + Datastore and the ranking kind silently became VM.
        svc = st.service(DatastoreLab())
        self.assertEqual(st.scope.ranked_kind(svc, "vsanDatastore VM 디스크 사용량 top 5", "Datastore"), "Datastore")

    def test_a_cluster_name_that_starts_a_datastore_name_is_still_the_cluster(self):
        # ks-mgmt-cl01 / ks-mgmt-cl01-ds-vsan01: exact names only, the cluster scope is unchanged.
        svc = st.service(DatastoreLab())
        out = asyncio.run(svc._topn_query("ks-mgmt-cl01 에서 CPU 사용률 높은 VM top 5",
                                          "cpu|usage_average", "VirtualMachine", 5, True, None, as_reply=True))
        self.assertTrue(out["reply"].startswith("ks-mgmt-cl01 의 VM"), out["reply"][:80])


class PctClient(dv.VmsClient):
    LATEST = dict(dv.VmsClient.LATEST, **{"capacity|usedSpacePct": {"d1": 0.36, "d2": 16.46, "d3": 8.2, "d4": 87.37}})


class TestDatastoreUsagePercent(unittest.TestCase):
    def setUp(self):
        paging.clear()

    def svc(self):
        svc = dv.service()
        svc.client = PctClient()
        return svc

    def test_usage_rate_ranks_by_percent_not_gb(self):
        for q in ("사용률이 높은 데이터스토어 top 5", "데이터스토어 사용률 상위 3개"):
            with self.subTest(q=q):
                reply = asyncio.run(self.svc().query(request=q))["reply"]
                rows = [ln for ln in reply.splitlines() if ln.startswith("| ") and "---" not in ln]
                self.assertIn("esx09-datastore-bay8", rows[1])
                self.assertIn("87.37", rows[1])
                self.assertIn("%", rows[1])
                self.assertNotIn("GB", rows[1])
                self.assertTrue(reply.startswith("데이터스토어 사용률(used %) 현재(current)"), reply[:60])

    def test_the_most_used_space_stays_in_gb(self):
        # "사용량이 가장 많은" is space: the biggest datastore first, as before (159 14:20 answer).
        reply = asyncio.run(self.svc().query(request="사용량이 가장 많은 데이터스토어 Top 5"))["reply"]
        rows = [ln for ln in reply.splitlines() if ln.startswith("| ") and "---" not in ln]
        self.assertIn("ks-mgmt-cl01-ds-vsan01", rows[1])
        self.assertIn("GB", rows[1])

    def test_the_follow_up_question_has_its_english_words(self):
        # 158 10-26: the suggestion read "사용률(used %) 추이는? ( trend, last 24 hours)".
        from product_mcp import suggest
        self.assertEqual(suggest._METRIC_EN.get(suggest.metric_word("capacity|usedSpacePct")), "datastore used %")

    def test_the_metric_path_uses_the_same_rule(self):
        svc = self.svc()
        pct = "capacity|usedSpacePct"
        self.assertEqual(svc._ds_pct_key("diskspace|used", "Datastore",
                                         "ks-mgmt-cl01-ds-vsan01 데이터스토어의 지난 1달간 사용률 추이 보여줘"), pct)
        self.assertEqual(svc._ds_pct_key("capacity|used_space", "Datastore", "데이터스토어 디스크 utilization"), pct)
        self.assertEqual(svc._ds_pct_key("diskspace|used", "Datastore", "데이터스토어 사용량 추이"), "diskspace|used")
        # QA M2: an explicit rate wins over 용량/사용량 -- "사용량 80% 이상" compared 80% with 80 GB.
        self.assertEqual(svc._ds_pct_key("diskspace|used", "Datastore", "데이터스토어 용량 사용률 top 5"), pct)
        self.assertEqual(svc._ds_pct_key("diskspace|used", "Datastore", "데이터스토어 사용량 80% 이상"), pct)
        self.assertEqual(svc._ds_pct_key("diskspace|used", "Datastore", "데이터스토어 사용률 GB 기준"), "diskspace|used")
        # Other kinds and keys are untouched.
        self.assertEqual(svc._ds_pct_key("diskspace|used", "VirtualMachine", "VM 사용률"), "diskspace|used")
        self.assertEqual(svc._ds_pct_key("datastore|totalLatency_average", "Datastore", "사용률"),
                         "datastore|totalLatency_average")


if __name__ == "__main__":
    unittest.main()
