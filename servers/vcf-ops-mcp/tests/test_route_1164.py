"""#1164: 부족한 VM 을 물었는데 과다 할당 목록, 클러스터 이름이 붙은 HA 질문의 no_match, Precheck 원인의 첫 줄.
#1164: the oversized list for undersized VMs, no_match for the HA question with a cluster in `name`, the precheck's first line."""
import asyncio
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from test_best_practice_514 import TestBReview523, topn_service                               # noqa: E402
import httpx                                                                                  # noqa: E402
from test_smoke import TestHostDisconnectGivesCircumstancesNotACause as DisconnectTest        # noqa: E402
from test_smoke import TestHaSettingsAreFactsAndTheJudgementGoesToVcenter as HaTest           # noqa: E402

RIGHTSIZE = TestBReview523.RIGHTSIZE
del TestBReview523          # 여기서 다시 돌지 않게 / not collected again here
_svc = HaTest._svc
HA_Q = HaTest.Q
del HaTest


def _disconnect(hosts, _make=DisconnectTest):
    return _make()._leaky([], hosts=hosts)


del DisconnectTest
DETECT = topn_service([], {"values": []})._detect_optimization


def _ha():
    """HaClient 는 종류를 적지 않는데, 이름 경로는 종류를 읽는다. / HaClient leaves out the kind, which the named path reads."""
    svc = _svc(None)
    send = svc.client.send

    async def with_kind(prepared):
        status, body, headers = await send(prepared)
        for r in body.get("resourceList", []) if isinstance(body, dict) else []:
            if r.get("id") == "cl1":
                r["kind"] = "ClusterComputeResource"
        return status, body, headers
    svc.client.send = with_kind
    return svc


class TestWhichSideIsAsked(unittest.TestCase):
    def test_undersized(self):
        for q in ("할당이 부족한(undersized) VM 있어?", "undersized VM rightsizing 권장", "UNDERSIZED VM 목록 (oversized 아님)",
                  "과다 할당 말고 할당이 부족한 VM", "할당이 부족한 VM", "CPU 할당 부족한 VM 목록", "언더사이즈 VM 몇 대야?",
                  "과소 할당된 가상 머신 보여줘", "undersized VMs, not oversized"):
            self.assertEqual(DETECT(q), ("rightsize", "UNDERSIZED"), q)

    def test_oversized_as_before(self):
        for q in ("과다 할당된 VM", "oversized VM 목록", "undersized 말고 oversized VM", "과다 할당(oversized)된 VM 목록 보여줘",
                  "oversized, undersized VM 둘 다 보여줘", "Rightsizing 권장 보여줘"):
            self.assertEqual(DETECT(q), ("rightsize", "OVERSIZED"), q)

    def test_a_shortage_of_something_else_is_not_a_vm_size(self):
        for q in ("라이선스 할당이 부족한 VM", "vGPU 할당이 부족한 VM", "디스크 할당 부족한 VM", "할당이 부족하지 않은 VM", "IP 할당이 부족해", "할당이 부족한 VM 말고"):
            self.assertIsNone(DETECT(q), q)


class TestTheUndersizedTableSaysAdd(unittest.TestCase):
    """부족한 VM 의 양은 더할 양이다. / For an undersized VM the amount is what to add."""

    def _ask(self, q, n=1):
        items = [dict(RIGHTSIZE["reclaimRightsizeResources"][0], id=f"c{i}", name=f"vm-{i:02d}") for i in range(n)]
        data = {"pageInfo": {"totalCount": n, "page": 0, "pageSize": 100}, "reclaimRightsizeResources": items}
        svc = topn_service([{"id": "dc1", "name": "Mgmt01-dc01"}], {"values": []}, optimization=data)
        return svc, asyncio.run(svc.query(q))

    def test_undersized(self):
        _, out = self._ask("undersized VM 목록")
        self.assertIn("추가 권장 vCPU / GB(Add)", out["reply"])
        self.assertIn("| vm-00 | 8->12 | 16->24 | 4 / 8 |", out["reply"])
        self.assertNotRegex(str(out), r"회수|Reclaim")

    def test_the_rest_of_the_undersized_list(self):
        svc, out = self._ask("undersized VM 목록", 80)
        self.assertLess(out["showing"], 80)
        rest = asyncio.run(svc.query("나머지 보여줘"))
        self.assertIn("추가 권장 vCPU / GB(Add)", str(rest))
        self.assertNotRegex(str(rest), r"회수|Reclaim")

    def test_oversized_as_before(self):
        _, out = self._ask("oversized VM 목록")
        self.assertIn("회수 vCPU / GB(Reclaim)", out["reply"])
        self.assertIn("| vm-00 | 8->4 | 16->8 | 4 / 8 |", out["reply"])


class TestTheNameArgument(unittest.TestCase):
    def test_a_verdict_or_kind_word_is_not_an_object(self):
        for name in ("undersized", "VM", "undersized VM"):
            with self.subTest(name=name):
                svc = topn_service([{"id": "dc1", "name": "Mgmt01-dc01"}], {"values": []}, optimization=RIGHTSIZE)
                out = asyncio.run(svc.query("할당이 부족한(undersized) VM 있어?", name=name))
                self.assertTrue(out.get("ok"), out)
                self.assertTrue(any("rightsize/resources" in u for u in svc.client.urls), svc.client.urls)

    def test_the_cluster_in_name_gets_the_ha_evidence(self):
        out = asyncio.run(_ha().query(HA_Q, name="ks-mgmt-cl01"))
        self.assertTrue(out.get("ok"), out)
        self.assertTrue(out["reply"].startswith("ks-mgmt-cl01 HA Admission Control 판단 근거(evidence)"), out)
        self.assertEqual(out["reply"], asyncio.run(_ha().query(HA_Q))["reply"])

    def test_a_cluster_that_is_not_there_gets_no_evidence(self):
        out = asyncio.run(_ha().query(HA_Q, name="ks-none-cl99"))
        self.assertNotIn("판단 근거", str(out))
        out = asyncio.run(_ha().query("legacy7-cl01 HA 슬롯 퍼센트 중 어느 쪽이 맞아?"))
        self.assertEqual(out.get("error"), "not_found")
        self.assertIn("'legacy7-cl01' 클러스터(cluster): Operations 0개(not found). 있는 클러스터(clusters): ks-mgmt-cl01.", out["suggested_reply"])

    def test_only_the_cluster_named(self):
        for q, name in ((HA_Q, "ks-mgmt-cl01"), ("ks-mgmt-cl01 HA 슬롯 퍼센트 중 어느 쪽이 맞아?", "")):
            svc = _ha()
            svc.config.max_response_chars = 4000
            send = svc.client.send

            async def two(prepared, send=send):
                status, body, headers = await send(prepared)
                if [r.get("id") for r in body.get("resourceList", [])] == ["cl1"]:
                    body["resourceList"].append({"id": "cl2", "name": "ks-wld-cl02", "kind": "ClusterComputeResource"})
                return status, body, headers
            svc.client.send = two
            reply = asyncio.run(svc.query(q, name=name))["reply"]
            self.assertIn("ks-mgmt-cl01 HA Admission Control", reply)
            self.assertNotIn("ks-wld-cl02", reply)

    def test_alerts_events_and_usage_are_not_the_ha_settings(self):
        # 거절 낱말이 앞에 와도 / the refusing word first as well
        for q in ("ks-mgmt-cl01 알림 중 admission control 관련된 것 있어?", "지난주 이벤트에서 admission control 관련 보여줘",
                  "오류 원인이 admission control 이야?", "사용률 퍼센트로 메모리 슬롯 보여줘", "위반 알림이 뜬 admission control 확인해줘",
                  "admission control 위반 알림 있어?", "ks-mgmt-cl01 admission control 관련 알림 있어?", "메모리 슬롯 사용률 퍼센트",
                  "ks-mgmt-cl01 지난주 admission control 실패 이벤트", "ks-mgmt-cl01 admission control 정의가 뭐야"):
            self.assertNotIn("판단 근거", str(asyncio.run(_ha().query(q, name="ks-mgmt-cl01"))), q)


class TestAnotherHostIsNotTheAnswer(unittest.TestCase):
    def _hosts(self, q, name=""):
        svc = _disconnect([{"id": "h8", "name": "esx08.rainbow.lab"}])
        return asyncio.run(svc.query(request=q, name=name))

    def test_a_longer_name_is_another_host(self):
        for q, name in (("어제 vc7-esx08 끊긴 원인", ""), ("어제 호스트 끊긴 원인", "vc7-esx08")):
            out = self._hosts(q, name)
            self.assertEqual(out.get("error"), "not_found", q)
            self.assertIn("'vc7-esx08' 호스트(host): Operations 0개", out["detail"])

    def test_the_name_or_its_fqdn(self):
        for q in ("어제 esx08 끊긴 원인", "어제 esx08.rainbow.lab 끊긴 원인", "어제 esx08-vmk0 끊긴 원인",
                  "어제 esx08.vmnic1 끊긴 원인", "어제 ESX08.Rainbow.Lab에서 끊긴 원인"):
            self.assertIn("esx08.rainbow.lab vCenter disconnect 알람 0건", self._hosts(q)["reply"], q)

    def test_another_domain_is_another_host(self):
        for q, name in (("어제 esx08.kr7.lab 끊긴 원인", ""), ("어제 esx08.lab 끊긴 원인", ""), ("어제 호스트 끊긴 원인", "esx08.kr7.lab"),
                        ("어제 dc2-esx08.kr7.lab 끊긴 원인", "")):
            out = self._hosts(q, name)
            self.assertEqual(out.get("error"), "not_found", q)
            self.assertIn(name or q.split()[1], out["detail"])
        self.assertIn("esx08.kr7.lab", self._hosts("어제 esx08.rainbow.lab, esx08.kr7.lab 끊긴 원인")["reply"])
        twins = [{"id": "h8", "name": "esx08.rainbow.lab"}, {"id": "k8", "name": "esx08.kr7.lab"}]
        out = asyncio.run(_disconnect(twins).query(request="어제 esx08.kr7.lab 끊긴 원인"))
        self.assertTrue(out["reply"].startswith("esx08.kr7.lab"), out["reply"][:120])

    def test_a_host_registered_without_a_domain(self):
        out = asyncio.run(_disconnect([{"id": "h8", "name": "esx08"}]).query(request="어제 esx08.rainbow.lab 끊긴 원인"))
        self.assertIn("알람 0건", out["reply"])

    def test_the_other_name_beside_a_known_one_is_said(self):
        self.assertIn("vc7-esx08", self._hosts("어제 esx08, vc7-esx08 끊긴 원인")["reply"])


class TestAFailedReadIsNotZero(unittest.TestCase):
    """연결 실패·401·403·500 을 "0개" 로 말하지 않는다. / A failed list read is not "0 found"."""

    CASES = (("어젯밤 ESX08 호스트가 Not Responding 상태가 된 원인이 뭐야?", ""), (HA_Q, ""), ("undersized VM 있어?", ""),
             ("GPU 호스트별 vGPU 프로파일 할당 현황을 보여줘", ""), ("어젯밤 호스트 끊긴 원인", "esx08"))

    def test_every_list(self):
        def raises(_):
            raise httpx.ConnectError("refused")
        for q, name in self.CASES:
            for said, answer in (("ConnectError", raises), ("HTTP 401", lambda _: (401, {"message": "x"}, {})),
                                 ("HTTP 403", lambda _: (403, {"message": "x"}, {})), ("HTTP 500", lambda _: (500, {"message": "x"}, {}))):
                with self.subTest(q=q, said=said):
                    svc = _ha()

                    async def send(prepared, answer=answer):
                        return answer(prepared)
                    svc.client.send = send
                    svc.index = topn_service([], {"values": []}, optimization=RIGHTSIZE).index
                    out = asyncio.run(svc.query(q, name=name))
                    self.assertIn("read failed", out["suggested_reply"], out)
                    self.assertIn(said, out["detail"])
                    self.assertNotRegex(str(out), r"0개|0대|찾지 못했습니다")


class TestThePrecheckSaysTheCauseWasNotRead(unittest.TestCase):
    def test_first_line(self):
        out = asyncio.run(topn_service([], {"values": []}).query("업그레이드 Precheck가 실패했는데 로그를 보고 원인을 알려줘"))
        self.assertEqual(out.get("error"), "not_available_yet")
        line = str(out.get("suggested_reply")).splitlines()[0]
        self.assertIn("SDDC Manager", line)
        self.assertIn("실패 원인은 읽지 못했습니다(cause not read)", line)


NOT_READ = "읽지 못함(not read)"


class TestOneFailedReadOfTheHaAnswer(unittest.TestCase):
    """조회 하나가 실패하면 그 행은 "읽지 못함", 그 값에 기대는 슬롯·권장은 판단 보류. / One read fails at a time."""

    def _ask(self, fails, answer=(500, {"message": "x"}, {})):
        svc = _ha()
        svc.config.max_response_chars = 4000
        send, hit = svc.client.send, []

        async def one_fails(prepared):
            if fails(str(prepared.url), prepared.body or {}):
                hit.append(1)
                return answer
            return await send(prepared)
        svc.client.send = one_fails
        out = asyncio.run(svc.query(HA_Q))
        self.assertTrue(hit)
        return dict(line.strip("| ").split(" | ", 1) for line in out["reply"].splitlines() if line.startswith("| ")), out["reply"]

    def held(self, rows, text, what):
        self.assertIn("판단 보류(N/A)", rows["권장(Recommendation)"])
        self.assertIn(what, rows["권장(Recommendation)"])
        self.assertEqual(rows["슬롯(Slot estimate)"], "판단 보류(N/A)")
        self.assertNotRegex(text, r"PERCENTAGE\)|SLOT|VM ~|0건|예약 VM 0대")

    def test_what_the_recommendation_rests_on(self):
        for what, row, fails in (
                ("호스트 목록(hosts)", "호스트(Hosts)", lambda u, b: "/cl1/relationships" in u),
                ("호스트 1대의 VM 목록", "VM(VMs)", lambda u, b: "/h9/relationships" in u),
                ("VM 전원·예약", "VM(VMs)", lambda u, b: "config|cpuAllocation|reservation" in b.get("propertyKeys", ())),
                ("허용 호스트 장애 수", "현재 설정(Current policy)", lambda u, b: any("dasConfig" in k for k in b.get("propertyKeys", ())))):
            with self.subTest(what):
                rows, text = self._ask(fails)
                self.held(rows, text, what)
                self.assertIn(NOT_READ, rows[row])
        for key in ("cpu|totalCapacity_average", "mem|totalCapacity_average"):
            rows, text = self._ask(lambda u, b, key=key: b.get("statKey") == [key])
            self.held(rows, text, "호스트 용량")

    def test_no_vm_with_a_value_is_not_zero_reservations(self):
        rows, text = self._ask(lambda u, b: "config|cpuAllocation|reservation" in b.get("propertyKeys", ()), (200, {"values": []}, {}))
        self.assertEqual(rows["권장(Recommendation)"], "판단 보류(N/A) -- VM 전원·예약(power, reservation) 값 없음(no value)")
        self.assertNotRegex(text, r"PERCENTAGE\)|예약 VM 0대|not read")

    def test_a_host_without_a_capacity_value(self):
        """조회는 됐고 한 호스트의 값만 없다: 값이 있는 호스트로 권장을 낸다. / Read, one host has none: the others decide."""
        for gone, slots in ((1, "호스트당 3/3/3 슬롯, 장애 후 ~6 슬롯"), (4, "")):
            values = [{"resourceId": f"h{i}", "stat-list": {"stat": [{"data": [x]}]}} for i, x in zip(range(8 + gone, 12), [106463.0] * 4)]
            rows, text = self._ask(lambda u, b: b.get("statKey") == ["cpu|totalCapacity_average"], (200, {"values": values}, {}))
            self.assertTrue(rows["권장(Recommendation)"].startswith("퍼센트 방식(PERCENTAGE)."), rows)
            self.assertIn(f"호스트 4대 중 {gone}대 용량 값 없음(no capacity value).", rows["권장(Recommendation)"])
            self.assertIn(slots, rows.get("슬롯(Slot estimate)", ""))
            self.assertNotRegex(text, "not read|판단 보류")

    def test_no_value_is_not_an_unread_one(self):
        for row, fails in (("장애 후 여유(Failover headroom)", lambda u, b: any("FailoverResourcesPercent" in k for k in b.get("statKey", ()))),
                           ("현재 설정(Current policy)", lambda u, b: any("dasConfig" in k for k in b.get("propertyKeys", ()))),
                           ("호스트(Hosts)", lambda u, b: b.get("propertyKeys") == ["hardware|memorySize"])):
            rows, text = self._ask(fails, (200, {"values": []}, {}))
            self.assertIn("값 없음(no value)", rows[row])
            self.assertIn("퍼센트 방식(PERCENTAGE).", rows["권장(Recommendation)"])
            self.assertNotIn("not read", text)

    def test_the_rows_beside_it(self):
        rows, _ = self._ask(lambda u, b: b.get("propertyKeys") == ["hardware|memorySize"])
        self.assertEqual(rows["호스트(Hosts)"], f"4대 (MEM 4대 {NOT_READ})")
        self.assertIn("PERCENTAGE", rows["권장(Recommendation)"])
        rows, _ = self._ask(lambda u, b: any("FailoverResourcesPercent" in k for k in b.get("statKey", ())))
        self.assertEqual(rows["장애 후 여유(Failover headroom)"], NOT_READ)
        rows, _ = self._ask(lambda u, b: any("currentCpuFailover" in k for k in b.get("statKey", ())))
        self.assertEqual(rows["장애 후 여유(Failover headroom)"], f"CPU {NOT_READ} / MEM 90% 여유(free)")


class TestPartOfAListWasRead(unittest.TestCase):
    """읽은 행은 내고 못 읽은 것은 첫 줄에. / The rows read are shown, what was not is on the first line."""

    def _ask(self, dcs, q="undersized VM 목록"):
        svc = topn_service([], {"values": []}, optimization=RIGHTSIZE)

        async def invoke(op_id, query=None, path_params=None, **_):
            if query and query.get("resourceKind") == "Datacenter":
                return {"ok": True, "status": 200, "data": [{"id": d, "name": f"dc-{d}"} for d in dcs]}
            pages, total = dcs[path_params["id"]]
            got = pages[query["page"]] if query["page"] < len(pages) else []
            if got is None:
                return {"error": "request_failed", "detail": "ConnectError: refused"}
            rows = [{"id": n, "name": n, "allocatedCpu": 2, "reclaimableCpu": 1, "allocatedMemory": 4, "reclaimableMemory": 1.0} for n in got]
            return {"ok": True, "status": 200, "data": {"pageInfo": {"totalCount": total}, "reclaimRightsizeResources": rows}}
        svc.invoke_api = invoke
        return asyncio.run(svc._optimization_query(q, "rightsize", "UNDERSIZED"))

    def test_one_datacenter_of_two(self):
        for dcs in ({"a": ([["vm-1"]], 1), "b": ([None], 0)}, {"b": ([None], 0), "a": ([["vm-1"]], 1)}):
            out = self._ask(dcs)
            first = out["reply"].splitlines()[0]
            self.assertIn("UNDERSIZED VM 1개입니다. Datacenter 2개 중 1개 읽지 못함(not read): dc-b.", first)
            self.assertIn("| vm-1 |", out["reply"])

    def test_no_row_in_the_one_that_was_read(self):
        first = self._ask({"a": ([[]], 0), "b": ([None], 0)})["reply"].splitlines()[0]
        self.assertIn("Datacenter 2개 중 1개 읽지 못함", first)

    def test_a_later_page(self):
        out = self._ask({"a": ([["vm-1", "vm-2"], None], 4)})
        self.assertIn("dc-a 목록의 뒤쪽 읽지 못함(later pages not read): 전체 4개 중 2개만.", out["reply"].splitlines()[0])
        self.assertIn("| vm-2 |", out["reply"])

    def test_none(self):
        out = self._ask({"a": ([None], 0), "b": ([None], 0)})
        self.assertEqual(out["error"], "no_match")
        self.assertIn("read failed", out["suggested_reply"])

    def test_the_rest_says_it_too(self):
        many = [f"vm-{i:03d}" for i in range(90)]
        svc_out = self._ask({"a": ([many], 90), "b": ([None], 0)})
        self.assertLess(svc_out["showing"], 90)
        rest = asyncio.run(topn_service([], {"values": []}).query("나머지 보여줘"))
        self.assertIn("Datacenter 2개 중 1개 읽지 못함", str(rest))


class TestOneFailedReadOfTheGpuAnswer(unittest.TestCase):
    def _ask(self, fails=""):
        svc = topn_service([], {"values": []})
        stats = {"gpu|numberOfGPUs": 2, "gpu|numberOfVGpuConfiguredVms": 1, "gpu|total_memory_average": 48 * 1048576,
                 "gpu|mem.reserved_latest": 24 * 1048576}
        hit = []

        async def invoke(op_id, query=None, path_params=None, body=None, **_):
            what = ((query or {}).get("resourceKind") or ((body or {}).get("statKey") or [None])[0]
                    or ("vm props" if body else f"props {path_params['id']}"))
            if what == fails:
                hit.append(what)
                return {"error": "request_failed", "detail": "ConnectError: refused"}
            data = {"HostSystem": [{"id": "h8", "name": "esx08"}], "VirtualMachine": [{"id": "v1", "name": "ai-01"}],
                    "vm props": {"values": [{"resourceId": "v1", "property-contents": {"property-content": [
                        {"statKey": "vgpu|vgpu_total_mem_reserved", "values": [24 * 1048576]}, {"statKey": "summary|parentHost", "values": ["esx08"]}]}}]},
                    "props h8": {"property": [{"name": "gpu:1|device_name", "value": "L40S"}, {"name": "gpu:1|active_type", "value": "Shared"}]},
                    "props v1": {"property": [{"name": "vgpu:0|vgpu_profile_name", "value": "l40s-24q"}]}}.get(what)
            if data is None:
                data = {"values": [{"resourceId": "h8", "stat-list": {"stat": [{"data": [stats[what]]}]}}]}
            return {"ok": True, "status": 200, "data": data}
        svc.invoke_api = invoke
        with mock.patch.object(svc.index, "get", side_effect=lambda n: SimpleNamespace(op_id=n)):
            out = asyncio.run(svc._gpu_query("GPU 호스트별 vGPU 프로파일 할당 현황", 4000))
        self.assertEqual(bool(hit), bool(fails))
        return out.get("reply") or str(out)

    def test_every_read(self):
        whole = self._ask()
        self.assertIn("vGPU VM 1개.", whole)
        self.assertIn("| esx08 | L40S x1 | Shared | 24 / 48 GB (50%) | 1 |", whole)
        self.assertNotIn("not read", whole)
        for fails, said in (("gpu|numberOfVGpuConfiguredVms", f"24 / 48 GB (50%) | {NOT_READ} |"),
                            ("gpu|total_memory_average", f"| Shared | {NOT_READ} | 1 |"),
                            ("gpu|mem.reserved_latest", f"| {NOT_READ} / 48 GB | 1 |"),
                            ("props h8", f"| 2개 | {NOT_READ} |"), ("props v1", f"| ai-01 | {NOT_READ} |"),
                            ("VirtualMachine", f"vGPU VM 목록 {NOT_READ}."), ("vm props", f"vGPU VM 목록 {NOT_READ}."),
                            ("gpu|numberOfGPUs", "read failed")):
            with self.subTest(fails):
                text = self._ask(fails)
                self.assertIn(said, text)
                self.assertNotRegex(text, r"\b0대|VM 0개|\(0%\)")


if __name__ == "__main__":
    unittest.main()
