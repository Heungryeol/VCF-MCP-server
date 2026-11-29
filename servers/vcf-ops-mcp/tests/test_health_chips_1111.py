"""159, 2026-11-11 (관리자): 플릿 현황에서 RED 인 vSAN 객체가 칩에서 빠지고 YELLOW 만 추천됐다, 그리고 "vSAN 클러스터
(ks-mgmt-cl01) 이거 왜 Red야?" 가 vSAN 객체가 아니라 같은 이름의 컴퓨트 클러스터를 봤다.

- 칩: 상태 주의 객체는 모두, 심각도 순으로. 공백·괄호가 든 이름("vSAN Cluster(ks-mgmt-cl01)")은 따옴표로 묻는다.
- 상태 이유: 따옴표 속 이름은 통째로, "vSAN" 을 말한 문장은 Operations 에 있으면 vSAN 클러스터 객체로.
- 칩은 눌러서 확인한다: 각 칩 문장이 그 객체의 알림으로 답해야 한다.

159 (11-11, admin): the fleet summary offered only the YELLOW objects (the RED vSAN object has spaces in its name), and
"vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?" read the compute cluster of the same name. Every not-GREEN object is offered,
worst first; a quoted name is taken whole; a sentence saying vSAN reads the vSAN cluster object. Each chip is pressed.
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp.config import Config  # noqa: E402
from product_mcp.spec_index import ApiIndex  # noqa: E402
from product_mcp.tools import ToolService  # noqa: E402
from product_mcp import paging  # noqa: E402
import test_smoke as T  # noqa: E402

VSAN = "vSAN Cluster(ks-mgmt-cl01)"
RESOURCES = [
    {"identifier": "vs1", "resourceKey": {"name": VSAN, "resourceKindKey": "VirtualSANDCCluster"}},
    {"identifier": "cl1", "resourceKey": {"name": "ks-mgmt-cl01", "resourceKindKey": "ClusterComputeResource"}},
    {"identifier": "vc1", "resourceKey": {"name": "ks-vcs9-mgmt.rainbow.lab", "resourceKindKey": "VMwareAdapter Instance"}},
    {"identifier": "nx1", "resourceKey": {"name": "ks-nsx9-mgr-01.rainbow.lab", "resourceKindKey": "ManagementNode"}},
]


def _alert(name, level, rid):
    return {"alertDefinitionName": name, "alertLevel": level, "status": "ACTIVE", "resourceId": rid,
            "startTimeUTC": T._kst_ms(11, 9, 10, 54)}


class LabClient:
    """vSAN 객체에 CRITICAL 둘(vMotion ping), 컴퓨트 클러스터 0, vCenter·NSX 노드에 WARNING 하나씩 / the 159 shape."""

    async def send(self, prepared):
        if prepared.method == "POST":
            return 200, {"alerts": [
                _alert("Ping test with small packet size between all VMKernel adapters with vMotion traffic enabled has issues.",
                       "CRITICAL", "vs1"),
                _alert("Ping test with large packet size between all VMKernel adapters with vMotion traffic enabled has issues.",
                       "CRITICAL", "vs1"),
                _alert("Notification event-VCF Roles definition updated", "WARNING", "vc1"),
                _alert("Notification event-NSX node", "WARNING", "nx1")]}, {}
        return 200, {"resourceList": RESOURCES}, {}


def _svc():
    index = ApiIndex()
    index.add_spec(T.TARGET_SPEC, "product")
    return ToolService(Config(api_host="product", api_user="u", api_password="p", max_response_chars=2800),
                       index, LabClient())


def _ask(request, **kw):
    paging.clear()
    return asyncio.run(_svc().query(request=request, **kw))


BAD = [(VSAN, "VirtualSANDCCluster", "RED"), ("ks-vcs9-mgmt.rainbow.lab", "VMwareAdapter Instance", "YELLOW"),
       ("ks-nsx9-mgr-01.rainbow.lab", "ManagementNode", "YELLOW")]


class TestFleetHealthChips1111(unittest.TestCase):

    def test_every_object_that_is_not_green_is_offered_worst_first(self):
        chips = _svc()._health_followups(BAD)
        self.assertEqual(chips[:3], [f"'{VSAN}' 이 왜 RED 상태야?", "ks-vcs9-mgmt.rainbow.lab 이 왜 YELLOW 상태야?",
                                     "ks-nsx9-mgr-01.rainbow.lab 이 왜 YELLOW 상태야?"])
        # 로그 칩은 이름 낱말로 찾을 수 있는 가장 심한 개체(따옴표 이름은 로그 도구가 다른 객체로 읽었다)
        # The log chip names the worst object the logs can find by its name word.
        self.assertEqual(chips[3], "ks-vcs9-mgmt.rainbow.lab 알림 원인 로그 분석")

    def test_the_fleet_answer_carries_every_health_chip_not_only_three(self):
        # 셋에서 잘라 넷째(로그 분석 칩)가 빠졌다 -- 자리가 있으면 모두. / Cut at three, the fourth fell off; all when room allows.
        svc = _svc()
        out = svc._offer_health_followups({"ok": True, "reply": "fleet"}, BAD, "VCF 전체 인프라 현황 보여줘", 2800)
        self.assertEqual(out["next"], svc._health_followups(BAD))
        six = BAD + [(f"ks-esx{i}.rainbow.lab", "HostSystem", "YELLOW") for i in range(4)]
        out = svc._offer_health_followups({"ok": True, "reply": "fleet"}, six, "VCF 전체 인프라 현황 보여줘", 2800)
        self.assertEqual(len(out["next"]), 6)                     # five colour chips (the builder's cap) + the log chip
        self.assertEqual(out["next"][0], f"'{VSAN}' 이 왜 RED 상태야?")
        # 자리가 모자라면 뒤(덜 심한 것)부터 빠진다 / with too little room the least severe go first
        tight = svc._offer_health_followups({"ok": True, "reply": "x" * 2500}, six, "VCF 전체 인프라 현황 보여줘", 2800)
        self.assertEqual(tight["next"][0], f"'{VSAN}' 이 왜 RED 상태야?")
        self.assertLess(len(tight["next"]), 6)

    def test_each_colour_chip_answers_with_that_objects_alerts(self):
        # 칩을 눌러 본다 / each chip is pressed
        want = {f"'{VSAN}' 이 왜 RED 상태야?": "vMotion traffic enabled has issues",
                "ks-vcs9-mgmt.rainbow.lab 이 왜 YELLOW 상태야?": "VCF Roles definition updated",
                "ks-nsx9-mgr-01.rainbow.lab 이 왜 YELLOW 상태야?": "Notification event-NSX node"}
        for chip in _svc()._health_followups(BAD)[:3]:
            with self.subTest(chip=chip):
                out = _ask(chip)
                self.assertTrue(out.get("ok"), out)
                self.assertIn(want[chip], out["reply"])
                self.assertNotIn("알람 0건", out["reply"].splitlines()[0])

    def test_a_sentence_saying_vsan_reads_the_vsan_cluster_object(self):
        # 159: 컴퓨트 클러스터 ks-mgmt-cl01 을 봐 "심각한 알람 없음" -- vSAN 객체의 CRITICAL 둘을 놓쳤다
        # 159: the compute cluster was read ("no severe alert") and the vSAN object's two CRITICAL alerts were missed
        for q in ("vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?", "vSAN 클러스터 ks-mgmt-cl01 왜 빨간색이야?"):
            with self.subTest(q=q):
                out = _ask(q)
                self.assertIn(f"'{VSAN}' 상태 색의 근거", out["reply"])
                self.assertIn("-- CRITICAL 2.", out["reply"].splitlines()[0])

    def test_the_alert_fix_chips_of_the_colour_answer_answer_with_the_recommendation(self):
        # 상태 색 답의 칩("<알림> 알림 조치 방법은?")도 눌러 본다 -- 그 알림 정의의 권고가 답이어야 한다.
        # The colour answer's "<alert> 알림 조치 방법은?" chips are pressed too: the definition's recommendation answers.
        small, large = (f"Ping test with {k} packet size between all VMKernel adapters with vMotion traffic enabled has issues."
                        for k in ("small", "large"))
        defs = [{"name": n, "resourceKindKey": "VirtualSANDCCluster", "description": n,
                 "states": [{"severity": "CRITICAL", "recommendationPriorityMap": {f"r-{i}": 1}}]}
                for i, n in enumerate((small, large))]
        recs = {"r-0": "Check the MTU of the vMotion VMkernel adapters and the physical switch ports",
                "r-1": "Check jumbo frame settings end to end on the vMotion network"}
        def with_defs():
            # 조치 칩은 알림 정의에 그 이름이 있을 때만 권한다(#413 독립 재QA 612-R2-2) -- 묻는 쪽도 정의가 있는 랩이다.
            # A fix chip is offered only for a name a definition carries (#413 re-QA 612-R2-2): ask a lab that has them.
            svc = _svc()
            real_get, real_invoke = svc.index.get, svc.invoke_api
            svc.index.get = lambda op_id, _g=real_get: (type("Op", (), {"op_id": op_id})()
                                                        if op_id == "getAlertDefinitions" else _g(op_id))

            async def invoke(op_id, query=None, path_params=None, body=None, **kw):
                if op_id == "getAlertDefinitions":
                    return {"data": {"pageInfo": {"totalCount": len(defs)}, "alertDefinitions": defs}}
                if op_id == "getRecommendationById":
                    return {"data": {"id": path_params["id"], "description": recs.get(path_params["id"], "")}}
                return await real_invoke(op_id, query=query, path_params=path_params, body=body, **kw)
            svc.invoke_api = invoke
            return svc
        paging.clear()
        out = asyncio.run(with_defs().query(request="vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?"))
        # #384: 핑 시험 알림의 첫 칩은 VMkernel MTU 확인이고 조치 칩은 하나다 -- 두 알림의 조치 질문은 아래에서 그대로 눌러 본다.
        # #384: the ping-test alerts lead with the VMkernel MTU check and keep one fix chip; both fix questions are
        # still pressed below.
        self.assertEqual(out["next"][0], "ks-mgmt-cl01 vMotion VMkernel MTU 보여줘")
        self.assertEqual([c for c in out["next"] if c.endswith("알림 조치 방법은?")], [f"{small} 알림 조치 방법은?"])
        chips = [f"{small} 알림 조치 방법은?", f"{large} 알림 조치 방법은?"]
        for chip, rid in zip(chips, ("r-0", "r-1")):
            with self.subTest(chip=chip):
                svc = with_defs()
                paging.clear()
                got = asyncio.run(svc.query(request=chip))
                self.assertTrue(got.get("ok"), got)
                self.assertIn(recs[rid], got["reply"])
                self.assertIn(chip[:-len(" 알림 조치 방법은?")], got["reply"])

    def test_without_the_vsan_word_the_compute_cluster_is_read_as_before(self):
        out = _ask("ks-mgmt-cl01 이 왜 RED 상태야?")
        self.assertIn("'ks-mgmt-cl01' 상태 색의 근거", out["reply"])


class TestQuotedAlertNameAndVsanWord524(unittest.TestCase):
    """#524 B 리뷰(11-12): 따옴표가 있기만 하면 그 안을 대상 이름으로, 문장에 "vSAN" 이 있기만 하면 vSAN 객체로 바꾸던 것.
    #524 B review (11-12): any quoted text became the target name, any "vSAN" in the sentence switched to the vSAN object."""

    def test_a_quoted_alert_name_does_not_replace_the_name_outside_the_quotes(self):
        # P2-1: 운영자는 알림 이름을 따옴표로 붙여 묻는다 / operators quote the alert name
        svc = _svc()
        self.assertEqual(svc._health_reason_target("esx08 이 'Host has lost connectivity' 때문에 왜 RED야?", ""),
                         ("name", "esx08"))
        out = _ask("ks-vcs9-mgmt.rainbow.lab 이 'VCF Roles definition updated' 때문에 왜 YELLOW야?")
        self.assertIn("'ks-vcs9-mgmt.rainbow.lab' 상태 색의 근거", out["reply"])
        self.assertIn("VCF Roles definition updated", out["reply"])

    def test_a_quoted_name_is_still_taken_whole_when_nothing_outside_names_an_object(self):
        # 칩 문장과 숫자 없는 이름 / the chip sentence and a name without a digit
        svc = _svc()
        self.assertEqual(svc._health_reason_target(f"'{VSAN}' 이 왜 RED 상태야?", ""), ("name", VSAN))
        self.assertEqual(svc._health_reason_target("'ks-nsx-mgr.rainbow.lab' 이 왜 YELLOW 상태야?", ""),
                         ("name", "ks-nsx-mgr.rainbow.lab"))
        self.assertEqual(svc._health_followups([("ks-nsx-mgr.rainbow.lab", "ManagementNode", "YELLOW")])[0],
                         "'ks-nsx-mgr.rainbow.lab' 이 왜 YELLOW 상태야?")

    def _ask_counting_vsan_lookups(self, q):
        svc = _svc()
        real = svc.invoke_api
        seen = []

        async def invoke(op_id, query=None, **kw):
            names = (query or {}).get("name") or []
            seen.extend(n for n in names if n.lower().startswith("vsan cluster("))
            return await real(op_id, query=query, **kw)
        svc.invoke_api = invoke
        paging.clear()
        return asyncio.run(svc.query(request=q)), seen

    def test_vsan_said_elsewhere_in_the_sentence_leaves_the_named_object(self):
        # P2-2: 정상이라고 한 vSAN, 원인으로 말한 vSAN / a vSAN said to be fine, or named as the cause
        for q in ("ks-mgmt-cl01 왜 RED야? vSAN 은 정상인데", "ks-mgmt-cl01 vSAN 은 정상인데 왜 RED야?",
                  "ks-mgmt-cl01 vSAN 때문에 왜 RED야?"):
            with self.subTest(q=q):
                out, seen = self._ask_counting_vsan_lookups(q)
                self.assertIn("'ks-mgmt-cl01' 상태 색의 근거", out["reply"])
                self.assertEqual(seen, [])
        _out, seen = self._ask_counting_vsan_lookups("esx08 vSAN 때문에 왜 RED야?")
        self.assertEqual(seen, [])                                # no vSAN Cluster(esx08) lookup

    def test_vsan_attached_to_the_name_reads_the_vsan_object(self):
        for q in ("vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?", "vSAN ks-mgmt-cl01 왜 RED야?",
                  "ks-mgmt-cl01 vSAN 이 왜 RED야?", "ks-mgmt-cl01 의 vSAN 왜 빨간색이야?", "ks-mgmt-cl01 vSAN 클러스터 왜 RED야?",
                  "ks-mgmt-cl01(vSAN) 왜 RED?"):
            with self.subTest(q=q):
                out, seen = self._ask_counting_vsan_lookups(q)
                self.assertIn(f"'{VSAN}' 상태 색의 근거", out["reply"])
                self.assertEqual(set(seen), {VSAN})          # the switch lookup, then the existence check


class TestVsanLookupAfterMerging447(unittest.TestCase):
    """#447(정확 일치 거르기)과 #524(vSAN 객체로 바꾸기)를 합친 뒤의 병합 QA M1·L1.
    Merge QA M1/L1 after #447 (exact-name filter) met #524 (switch to the vSAN object)."""

    def _svc(self, client):
        index = ApiIndex()
        index.add_spec(T.TARGET_SPEC, "product")
        return ToolService(Config(api_host="product", api_user="u", api_password="p", max_response_chars=2800),
                           index, client)

    def test_a_failed_vsan_lookup_says_so_instead_of_answering_with_the_compute_cluster(self):
        # 조회 실패 때 컴퓨트 클러스터의 WARNING 으로 RED 를 설명하면 조용히 틀린 답이다.
        # Explaining the RED with the compute cluster's alerts after a failed lookup is silently wrong.
        class Fails(LabClient):
            async def send(self, prepared):
                if prepared.method == "GET" and "vSAN" in str(prepared.query):
                    return 500, {"message": "boom"}, {}
                return await super().send(prepared)
        paging.clear()
        out = asyncio.run(self._svc(Fails()).query(request="vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?"))
        self.assertIn("조회 실패", out.get("reply") or out.get("suggested_reply") or "", out)
        self.assertNotIn("WARNING 1", out.get("reply") or "")

    def test_a_missing_vsan_object_is_named_before_reading_the_name_word(self):
        class NoVsan(LabClient):
            async def send(self, prepared):
                if prepared.method == "GET":
                    return 200, {"resourceList": [r for r in RESOURCES if r["identifier"] != "vs1"]}, {}
                return await super().send(prepared)
        paging.clear()
        out = asyncio.run(self._svc(NoVsan()).query(request="vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?"))
        self.assertIn("'vSAN Cluster(ks-mgmt-cl01)' 객체 없음(no vSAN object)", out["reply"].splitlines()[0])


class TestTheClusterNamesItsVsanObject(unittest.TestCase):
    """159, 2026-11-12 (admin QA of #447 @ efc3c16): "ks-mgmt-cl01 왜 RED 상태야?" answered "알람 0건" -- the compute
    cluster's own alerts -- while the RED vSAN object of the same name held two CRITICAL alerts. #579 QA F2/F3: merging
    the two objects into one table explained "왜 YELLOW" with the vSAN object's CRITICAL, so the table stays the
    cluster's own and the vSAN object is named, with its colour, beside it."""

    def _svc(self, resources=None, alerts=None, fail_vsan=False, cap=2800):
        lookups = self.lookups = []
        res = resources if resources is not None else [
            dict(r, resourceHealth={"vs1": "RED", "cl1": "GREEN"}.get(r["identifier"], "YELLOW")) for r in RESOURCES]
        extra = alerts or []

        class Client(LabClient):
            async def send(self, prepared):
                if prepared.method == "GET":
                    names = (prepared.query or {}).get("name") or []
                    names = [names] if isinstance(names, str) else names
                    lookups.extend(n for n in names if n.lower().startswith("vsan cluster("))
                    if fail_vsan and any(n.lower().startswith("vsan cluster(") for n in names):
                        return 500, {"message": "boom"}, {}
                    return 200, {"resourceList": res}, {}
                status, body, h = await super().send(prepared)
                return status, {"alerts": body["alerts"] + extra}, h
        index = ApiIndex()
        index.add_spec(T.TARGET_SPEC, "product")
        return ToolService(Config(api_host="product", api_user="u", api_password="p", max_response_chars=cap),
                           index, Client())

    def ask(self, q, **kw):
        paging.clear()
        return asyncio.run(self._svc(**kw).query(request=q))

    def test_a_cluster_without_alerts_of_its_own_names_its_red_vsan_object(self):
        out = self.ask("ks-mgmt-cl01 왜 RED 상태야?")
        first = out["reply"].splitlines()[0]
        self.assertIn(f"같은 이름의 vSAN 객체 '{VSAN}' 는 RED", first)
        self.assertIn("'ks-mgmt-cl01' 알람 0건", first)               # the cluster's own count, not a merged one
        self.assertEqual(out["next"][0], f"'{VSAN}' 이 왜 RED 상태야?")
        self.assertEqual(self.lookups, [VSAN])

    def test_the_chip_answers_with_the_vsan_objects_alerts(self):
        out = self.ask(f"'{VSAN}' 이 왜 RED 상태야?")
        self.assertIn("CRITICAL 2", out["reply"].splitlines()[0])
        self.assertIn(f"| {VSAN} |", out["reply"])

    def test_the_clusters_own_alerts_stay_the_answer_to_its_colour(self):
        # #579 QA F2: a YELLOW cluster with a DRS WARNING beside a RED vSAN object
        res = [dict(r, resourceHealth={"vs1": "RED", "cl1": "YELLOW"}.get(r["identifier"], "GREEN")) for r in RESOURCES]
        drs = [_alert("Cluster DRS imbalance", "WARNING", "cl1")]
        out = self.ask("ks-mgmt-cl01 왜 YELLOW 상태야?", resources=res, alerts=drs)
        reply = out["reply"]
        self.assertIn("Cluster DRS imbalance", reply)
        self.assertNotIn("Ping test", reply)
        self.assertNotIn("CRITICAL", reply.splitlines()[0].split("RED(별도 객체")[-1])
        self.assertIn(f"'{VSAN}' 는 RED(별도 객체", reply.splitlines()[0])

    def test_a_healthy_or_missing_vsan_object_adds_nothing(self):
        green = [dict(r, resourceHealth="GREEN") for r in RESOURCES]
        for res in (green, [r for r in RESOURCES if r["identifier"] != "vs1"]):
            with self.subTest(n=len(res)):
                out = self.ask("ks-mgmt-cl01 왜 RED 상태야?", resources=res)
                self.assertNotIn("vSAN 객체", out["reply"].splitlines()[0])
                self.assertFalse(any(q.startswith("'vSAN Cluster(") for q in out.get("next") or []))

    def test_a_failed_vsan_lookup_is_said(self):
        out = self.ask("ks-mgmt-cl01 왜 RED 상태야?", fail_vsan=True)
        self.assertIn(f"'{VSAN}' 는 조회 실패(not read)", out["reply"].splitlines()[0])

    def test_hosts_nsx_nodes_and_named_vsan_objects_look_nothing_up(self):
        # The quoted vSAN name is looked up once -- its own existence check, not a second vSAN lookup.
        for q, seen in ((f"'{VSAN}' 이 왜 RED 상태야?", [VSAN]), ("ks-nsx9-mgr-01.rainbow.lab 이 왜 YELLOW 상태야?", []),
                        ("ks-vcs9-mgmt.rainbow.lab 이 왜 YELLOW 상태야?", [])):
            with self.subTest(q=q):
                self.ask(q)
                self.assertEqual(self.lookups, seen)

    def test_a_cluster_with_vsan_in_its_own_name_is_still_a_cluster(self):
        # #579 QA F5: the target's own name is not a sentence that says vSAN
        res = [{"identifier": "c2", "resourceKey": {"name": "ks-vsan-cl01", "resourceKindKey": "ClusterComputeResource"},
                "resourceHealth": "GREEN"},
               {"identifier": "v2", "resourceKey": {"name": "vSAN Cluster(ks-vsan-cl01)", "resourceKindKey": "VirtualSANDCCluster"},
                "resourceHealth": "RED"}]
        out = self.ask("ks-vsan-cl01 왜 RED 상태야?", resources=res)
        self.assertEqual(self.lookups, ["vSAN Cluster(ks-vsan-cl01)"])
        self.assertIn("'vSAN Cluster(ks-vsan-cl01)' 는 RED", out["reply"].splitlines()[0])

    def _two(self, cluster, vsan_health, vsan_name=None):
        vsan_name = vsan_name or f"vSAN Cluster({cluster})"
        return [{"identifier": "c9", "resourceKey": {"name": cluster, "resourceKindKey": "ClusterComputeResource"},
                 "resourceHealth": "GREEN"},
                {"identifier": "v9", "resourceKey": {"name": vsan_name, "resourceKindKey": "VirtualSANDCCluster"},
                 "resourceHealth": vsan_health}]

    def test_the_colour_said_and_asked_is_the_vsan_objects_own(self):
        # #579 QA N4: ORANGE/YELLOW, and a lower-case health value
        for health, said in (("YELLOW", "YELLOW"), ("ORANGE", "ORANGE"), ("red", "RED")):
            with self.subTest(health=health):
                out = self.ask("ks-wld01-cl01 왜 RED 상태야?", resources=self._two("ks-wld01-cl01", health))
                self.assertIn(f"'vSAN Cluster(ks-wld01-cl01)' 는 {said}(별도 객체", out["reply"].splitlines()[0])
                self.assertEqual(out["next"][0], f"'vSAN Cluster(ks-wld01-cl01)' 이 왜 {said} 상태야?")

    def test_one_name_in_two_vcenters_takes_the_worst_colour(self):
        # #579 QA N2: the first object in the reply decided the answer
        res = self._two("cl01", "GREEN") + [dict(self._two("cl01", "RED")[1], identifier="v8")]
        out = self.ask("cl01 왜 RED 상태야?", resources=res)
        self.assertIn("'vSAN Cluster(cl01)' 는 RED(같은 이름 2개 중 가장 나쁜 색, 별도 객체", out["reply"].splitlines()[0])

    def test_the_worst_colour_wins_whatever_the_order(self):
        # #579 QA R3-5: "last object's colour" and "reversed ranking" mutants survived
        for colours, worst in ((("RED", "YELLOW"), "RED"), (("YELLOW", "RED"), "RED"), (("YELLOW", "ORANGE"), "ORANGE"),
                               (("ORANGE", "YELLOW"), "ORANGE")):
            with self.subTest(colours=colours):
                res = self._two("cl01", colours[0]) + [dict(self._two("cl01", colours[1])[1], identifier="v8")]
                out = self.ask("cl01 왜 RED 상태야?", resources=res)
                self.assertIn(f"'vSAN Cluster(cl01)' 는 {worst}(같은 이름 2개 중", out["reply"].splitlines()[0])
                self.assertEqual(out["next"][0], f"'vSAN Cluster(cl01)' 이 왜 {worst} 상태야?")

    def test_the_first_line_says_the_vsan_alerts_are_not_in_the_clusters_count(self):
        # #579 QA R3-5 (N3 wording reverted survived)
        first = self.ask("ks-mgmt-cl01 왜 RED 상태야?")["reply"].splitlines()[0]
        self.assertIn("'ks-mgmt-cl01' 건수에는 들지 않음", first)

    def test_a_failed_vsan_lookup_says_whose_count_it_is(self):
        # #579 QA R3-2: "아래는 컴퓨트 클러스터 자체의 알림" disagreed with the fleet-wide row of the zero answer
        first = self.ask("ks-mgmt-cl01 왜 RED 상태야?", fail_vsan=True)["reply"].splitlines()[0]
        self.assertIn("'ks-mgmt-cl01' 건수는 컴퓨트 클러스터 자체의 것", first)
        self.assertNotIn("아래는", first)

    def test_the_vsan_chip_stays_when_the_name_comes_as_an_argument(self):
        # #579 QA R3-1: with name= and a sentence of only "왜 RED 상태야?" offer took the chip for the question asked
        paging.clear()
        out = asyncio.run(self._svc().query(request="왜 RED 상태야?", name="ks-mgmt-cl01"))
        self.assertEqual(out["next"][0], f"'{VSAN}' 이 왜 RED 상태야?")

    def test_a_cluster_whose_name_starts_with_vsan(self):
        # #579 QA N4 (M15) and N6: "vsan-esa-cl01" is a cluster, on both paths
        res = self._two("vsan-esa-cl01", "ORANGE")
        out = self.ask("vsan-esa-cl01 왜 RED 상태야?", resources=res)
        self.assertEqual(self.lookups[:1], ["vSAN Cluster(vsan-esa-cl01)"])
        self.assertIn("는 ORANGE(별도 객체", out["reply"].splitlines()[0])
        out = self.ask("vsan-esa-cl01 vSAN 이 왜 ORANGE 야?", resources=res)
        self.assertIn("'vSAN Cluster(vsan-esa-cl01)' 상태 색의 근거", out["reply"].splitlines()[0])

    def test_the_answer_with_the_chip_stays_inside_the_cap(self):
        # #579 QA N1: the chip was appended after the answer had been fitted -- 1524 of a 1500 cap
        from product_mcp.tools import wire_len
        many = [_alert(f"Cluster compute resource {k} reports a problem that needs attention from the operator team",
                       "CRITICAL", "cl1") for k in ("cpu", "memory", "network", "storage", "ha", "drs", "vmotion", "ft")]
        res = [dict(r, resourceHealth={"vs1": "RED", "cl1": "RED"}.get(r["identifier"], "GREEN")) for r in RESOURCES]
        for cap in (1500, 2800):
            with self.subTest(cap=cap):
                out = self.ask("ks-mgmt-cl01 왜 RED 상태야?", resources=res, alerts=many * (1 if cap == 1500 else 3),
                               cap=cap)
                self.assertLessEqual(wire_len(out), cap)
                self.assertLessEqual(len(out.get("next") or []), 3)

if __name__ == "__main__":
    unittest.main()
