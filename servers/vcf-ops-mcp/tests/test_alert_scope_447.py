"""관리자 2차 QA #447 (11-11) 의 1차 수정: 이름으로 좁힌 알림 답.

1. 종류 낱말이 이름 아닌 다른 객체를 가리키면("esx08 호스트의 데이터스토어 알림") 그 종류로 -- 이름 경로가 종류를 버려
   호스트 자신의 알림을 답했다(QA L11 이 되돌아감).
2. 모델이 넘긴 `name` 인자도 객체인지 확인한다 -- 159 에이전트는 이름 문장마다 `name` 을 넣었고, 없는 esx99 가
   "대상 'esx99' 알람 0건" 으로 있는 객체처럼 읽혔다.
3. 좁힌 답의 칩은 그 대상으로 -- 일반 칩("가장 시급한 개선 항목은?", "클러스터별 용량 남은 기간은?")은 대상을 몰랐다(#413).

First-pass fixes for the admin's 2nd QA on #447: a kind word naming other objects keeps the kind; the `name`
argument is checked as an object too; chips of a narrowed answer are about the target.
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
import test_smoke as T  # noqa: E402

RESOURCES = [
    {"identifier": "h8", "resourceKey": {"name": "esx08.rainbow.lab", "resourceKindKey": "HostSystem"}},
    {"identifier": "h9", "resourceKey": {"name": "esx09.rainbow.lab", "resourceKindKey": "HostSystem"}},
    {"identifier": "h10", "resourceKey": {"name": "esx10.rainbow.lab", "resourceKindKey": "HostSystem"}},
    {"identifier": "d8", "resourceKey": {"name": "esx08-datastore-bay1", "resourceKindKey": "Datastore"}},
]


def _alert(name, level, rid):
    return {"alertDefinitionName": name, "alertLevel": level, "status": "ACTIVE", "resourceId": rid,
            "startTimeUTC": T._kst_ms(10, 14, 21, 0)}


class LabClient:
    """esx08 호스트에 알림 둘(NTP·uplink), esx08 의 데이터스토어에 하나(datastore=False 면 없음), esx09 에 하나, esx10 은 0."""

    def __init__(self, datastore=True):
        self.datastore = datastore

    async def send(self, prepared):
        if prepared.method == "POST":
            alerts = [_alert("NTP Servers are not reachable", "WARNING", "h8"),
                      _alert("Host has lost redundant uplinks", "CRITICAL", "h8"),
                      _alert("License is about to expire", "WARNING", "h9")]
            if self.datastore:
                alerts.append(_alert("Datastore is running out of disk space", "CRITICAL", "d8"))
            return 200, {"alerts": alerts}, {}
        return 200, {"resourceList": RESOURCES}, {}


def _svc(client):
    index = ApiIndex()
    index.add_spec(T.TARGET_SPEC, "product")
    return ToolService(Config(api_host="product", api_user="u", api_password="p", max_response_chars=2800),
                       index, client)


def _ask(client, request, **kw):
    return asyncio.run(_svc(client).query(request=request, **kw))


class TestAKindWordForOtherObjectsKeepsTheKind(unittest.TestCase):
    def test_a_hosts_datastore_alerts_are_the_datastores_not_the_hosts(self):
        for kw in ({}, {"name": "esx08"}):                     # 문장 속 이름 / the model's `name` argument
            with self.subTest(**kw):
                out = _ask(LabClient(), "esx08 호스트의 데이터스토어 알림", **kw)
                self.assertIn("running out of disk space", out["reply"])
                self.assertNotIn("NTP", out["reply"])
                self.assertNotIn("uplinks", out["reply"])

    def test_no_datastore_alert_is_zero_with_the_others_counted(self):
        out = _ask(LabClient(datastore=False), "esx08 호스트의 데이터스토어 알림")
        first = out["reply"].splitlines()[0]
        self.assertIn("0건", first)
        self.assertIn("다른 종류 객체의 알림 2건은 제외", first)

    def test_a_kind_word_for_the_object_itself_still_narrows_by_name(self):
        out = _ask(LabClient(), "esx08 호스트 알림 현황")
        first = out["reply"].splitlines()[0]
        self.assertIn("대상(object) 'esx08' 알람 2건", first)
        self.assertNotIn("running out of disk space", out["reply"])


class TestTheNameArgumentIsCheckedAsAnObject(unittest.TestCase):
    def test_a_name_with_no_object_says_so(self):
        out = _ask(LabClient(), "esx99 알림 있어?", name="esx99")
        first = out["reply"].splitlines()[0]
        self.assertTrue(first.startswith("'esx99' 이름의 객체 0개(no such object in Operations)"), first)
        self.assertNotIn("대상(object) 'esx99'", first)

    def test_an_object_with_no_alert_is_zero(self):
        out = _ask(LabClient(), "esx10 알림 있어?", name="esx10")
        self.assertIn("대상(object) 'esx10' 알람 0건", out["reply"].splitlines()[0])


class TestTheChipsOfANarrowedAnswerAreAboutTheTarget(unittest.TestCase):
    GENERIC = ("가장 시급한 개선 항목", "용량 남은 기간")

    def test_the_chips_carry_the_target_and_each_one_answers_about_it(self):
        for q, kw, who, said in (("esx08 알림 있어?", {}, "esx08", "'esx08'"),
                                 ("esx08 알림 있어?", {"name": "esx08"}, "esx08", "'esx08'"),
                                 ("esx10 알림 있어?", {}, "esx10", "'esx10'"),
                                 ("esx08과 esx09 알림 현황", {}, "esx08과 esx09", "'esx08·esx09'")):
            with self.subTest(q=q, **kw):
                out = _ask(LabClient(), q, **kw)
                chips = out.get("next") or []
                self.assertEqual(chips[0], f"지난 7일 {who} 알림 요약은?", chips)
                self.assertFalse([c for c in chips if any(g in c for g in self.GENERIC)], chips)
                # 칩을 누르면 그 대상의 답이 온다 / the chip, asked, answers about the same target
                again = _ask(LabClient(), chips[0])
                self.assertIn(f"대상(object) {said}", again["reply"].splitlines()[0])

    def test_a_chip_the_path_chose_itself_stays(self):
        # 부른 단계가 0건인 답은 "CRITICAL 알림 보여줘" 같은 자기 칩을 둔다 / a path's own chips are kept
        out = _ask(LabClient(), "esx09 critical 알림 있어?")
        chips = out.get("next") or []
        self.assertFalse([c for c in chips if any(g in c for g in self.GENERIC)], chips)


class VpnLabClient(LabClient):
    """LabClient + 객체 없는 L2-VPN 알림 하나 / LabClient plus one L2-VPN alert whose object is no host."""

    async def send(self, prepared):
        status, body, hdr = await super().send(prepared)
        if prepared.method == "POST":
            body["alerts"].append(_alert("L2 VPN session is down", "WARNING", "nsx1"))   # 띄어 쓴 이름도 / spaced name too
        return status, body, hdr


class TestBsRefinementsAfter480(unittest.TestCase):
    """#480 을 받은 뒤 B 가 다듬은 다섯 가지(관리자 목록 셋 + 가짜 랩에서 찾은 둘).
    B's five refinements after taking #480 (three from the admin's list, two found in the fake lab)."""

    def test_an_fqdn_name_argument_still_finds_the_hosts_datastores(self):
        # 모델이 name="esx08.rainbow.lab" 을 넘기면 통째로는 esx08-datastore-bay1 에 없어 0건이었다.
        out = _ask(LabClient(), "esx08 호스트의 데이터스토어 알림", name="esx08.rainbow.lab")
        self.assertIn("running out of disk space", out["reply"])
        self.assertIn("데이터스토어(Datastore) 객체의 알람 1건", out["reply"].splitlines()[0])

    def test_a_latin_word_beside_the_name_filters_by_alert_name_when_some_alert_holds_it(self):
        # "esx08 NTP 알림 있어?" 가 esx08 의 알림 전부(NTP + uplink)로 나갔다.
        for kw in ({}, {"name": "esx08"}):
            with self.subTest(**kw):
                out = _ask(LabClient(), "esx08 NTP 알림 있어?", **kw)
                first = out["reply"].splitlines()[0]
                self.assertIn("대상(object) 'esx08' 알람 이름에 'ntp' 포함된 알람 1건", first)
                self.assertNotIn("uplinks", out["reply"])
        # 어느 알림 이름에도 없는 낱말은 조건이 아니다(조용히 무시, 머리말 없음) / a word in no alert name is not a filter
        out = _ask(LabClient(), "esx08 foobar 알림 있어?")
        self.assertIn("대상(object) 'esx08' 알람 2건", out["reply"].splitlines()[0])
        self.assertNotIn("객체 0개", out["reply"])

    def test_a_non_object_word_that_alert_names_hold_is_an_alert_name_filter(self):
        # "L2-VPN 알림 현황" 이 "'L2-VPN' 이름의 객체 0개 -- 전체 알림" 이었다(관리자 2차 QA #447 4번).
        out = _ask(VpnLabClient(), "L2-VPN 알림 현황")
        first = out["reply"].splitlines()[0]
        self.assertNotIn("객체 0개", first)
        self.assertIn("알람 이름에 'l2+vpn' 포함된 알람 1건", first)
        self.assertIn("L2 VPN session is down", out["reply"])

    def test_a_kind_word_as_the_name_argument_is_the_kind_not_a_missing_object(self):
        # name="데이터스토어" 가 "'데이터스토어' 이름의 객체 0개 -- 전체 알림: 데이터스토어 객체의 알람 1건" 으로 시작했다.
        out = _ask(LabClient(), "데이터스토어 알림 있어?", name="데이터스토어")
        first = out["reply"].splitlines()[0]
        self.assertTrue(first.startswith("데이터스토어(Datastore) 객체의 알람 1건"), first)
        self.assertNotIn("객체 0개", first)

    def test_the_no_such_object_answer_offers_chips_that_find_a_name(self):
        # "esx99 알림 있어?" 밑에 "가장 시급한 개선 항목은?"·"클러스터별 용량 남은 기간은?" 이 붙었다(관리자 2차 QA #447 3번).
        for kw in ({}, {"name": "esx99"}):
            with self.subTest(**kw):
                out = _ask(LabClient(), "esx99 알림 있어?", **kw)
                chips = out.get("next") or []
                self.assertEqual(chips[:2], ["호스트 목록 보여줘", "VM 목록 보여줘"], chips)
                self.assertFalse([c for c in chips if any(g in c for g in
                                                          TestTheChipsOfANarrowedAnswerAreAboutTheTarget.GENERIC)], chips)

    def test_the_zero_answer_for_a_name_and_a_kind_says_the_kind(self):
        # "대상 'esx08' 알람 0건" 은 호스트 자신을 센 것으로 읽혔다 / "target 'esx08' 0 alerts" read as the host itself
        out = _ask(LabClient(datastore=False), "esx08 호스트의 데이터스토어 알림")
        # 이름 부분 일치로 거른 것이라 그렇게 적는다(관리자 QA #447 F5) / it says the name was matched as a substring
        self.assertIn("이름에 'esx08' 포함된 데이터스토어(Datastore) 객체의 알람 0건", out["reply"].splitlines()[0])


class WideLabClient(LabClient):
    """LabClient + NSX 관리자 노드 셋(ks-nsx9-mgr-01·02·03, 알림 둘), VM rtx-gpu01(알림 하나), 이름 조회 실패를 고를 수 있다.
    LabClient plus three NSX Manager nodes (two alerts), a VM rtx-gpu01 (one alert), and a chosen failing name lookup."""

    EXTRA = [{"identifier": f"m{i}", "resourceKey": {"name": f"ks-nsx9-mgr-0{i}", "resourceKindKey": "ManagementNode"}}
             for i in (1, 2, 3)] + [
        {"identifier": "g1", "resourceKey": {"name": "rtx-gpu01", "resourceKindKey": "VirtualMachine"}}]

    def __init__(self, fail_name=None, **kw):
        super().__init__(**kw)
        self.fail_name = fail_name

    async def send(self, prepared):
        if prepared.method == "POST":
            status, body, hdr = await super().send(prepared)
            body["alerts"] += [_alert("Manager node disk usage high", "CRITICAL", "m1"),
                               _alert("Certificate is about to expire", "WARNING", "m2"),
                               _alert("Virtual machine CPU usage is high", "WARNING", "g1")]
            return status, body, hdr
        if self.fail_name and (prepared.query or {}).get("name") == [self.fail_name]:
            return 503, {"message": "Service Unavailable"}, {}
        return 200, {"resourceList": RESOURCES + self.EXTRA}, {}


class TestAdminQaFixes447(unittest.TestCase):
    """관리자 QA #447 (11-11) 의 1차 수정: 빠진 이름은 첫 줄에, 인자 이름 + 문장 이름, 노드 이름, 이름 속 주제 낱말.
    First-pass fixes for the admin's QA on #447: names left out are said on the first line, the argument plus the
    sentence's names, node names, topic words inside a name."""

    def test_a_fourth_name_is_said_to_be_unchecked(self):
        # F1: "edge01" 이 말없이 빠졌다 / edge01 vanished without a word
        out = _ask(WideLabClient(), "esx08, esx09, esx10, edge01 알림")
        first = out["reply"].splitlines()[0]
        self.assertIn("'edge01' 은 확인 전(not checked)", first)
        self.assertIn("'esx08·esx09·esx10' 알람 3건", first)                 # the first three are still answered

    def test_a_missing_name_beside_a_found_one_is_said(self):
        # F1: "esx08과 esx99 알림 있어?" 가 esx08 의 알림만 내고 esx99 는 말이 없었다
        for kw in ({}, {"name": "esx08"}):
            with self.subTest(**kw):
                out = _ask(WideLabClient(), "esx08과 esx99 알림 있어?", **kw)
                first = out["reply"].splitlines()[0]
                self.assertIn("'esx99' 이름의 객체 0개", first)
                self.assertIn("아래는 'esx08' 의 알림만(only these)", first)
                self.assertNotIn("License", out["reply"])

    def test_a_failed_lookup_beside_a_found_name_is_said(self):
        # F1: 조회 실패한 이름도 / a name whose lookup failed too
        out = _ask(WideLabClient(fail_name="esx09"), "esx08과 esx09 알림 현황")
        first = out["reply"].splitlines()[0]
        self.assertIn("'esx09' 이름 확인 실패(object lookup failed)", first)
        self.assertIn("아래는 'esx08' 의 알림만(only these)", first)

    def test_the_name_argument_keeps_the_sentences_other_names(self):
        # F2: name="esx08" 만 오면 esx09 가 빠졌다 / with name="esx08" only, esx09 was dropped
        out = _ask(WideLabClient(), "esx08과 esx09 알림 현황", name="esx08")
        self.assertIn("'esx08·esx09' 알람 3건", out["reply"].splitlines()[0])   # esx09's License alert is counted

    def test_a_cluster_name_reads_as_its_nodes(self):
        # F3: "ks-nsx9-mgr" 는 객체 0개 -- 전체 알림(문장·인자), 상태 이유는 "알람 0건" 이었다
        for q, kw in (("ks-nsx9-mgr 알림 있어?", {}), ("ks-nsx9-mgr 알림 있어?", {"name": "ks-nsx9-mgr"}),
                      ("ks-nsx9-mgr 이 왜 RED 상태야?", {"name": "ks-nsx9-mgr"})):
            with self.subTest(q=q, **kw):
                out = _ask(WideLabClient(), q, **kw)
                first = out["reply"].splitlines()[0]
                self.assertIn("'ks-nsx9-mgr' 는 노드 이름으로 읽음", first)
                self.assertIn("알람 2건", first)
                self.assertNotIn("객체 0개", first)
                self.assertIn("disk usage high", out["reply"])
                for chip in out.get("next") or []:
                    self.assertNotIn("ks-nsx9-mgr-01과", chip)               # chips use the asked name

    def test_a_prefix_name_is_not_answered_with_zero_alerts(self):
        # F3: "esx1"(esx10 만 있음)의 상태 이유가 "알람 0건" -- 건강하다는 말로 읽혔다 / "0 alerts" read as healthy
        out = _ask(WideLabClient(), "esx1 이 왜 RED 상태야?", name="esx1")
        text = str(out.get("reply") or out.get("detail") or out)
        self.assertNotIn("알람 0건", text)
        self.assertIn("esx10.rainbow.lab", text)                             # the near name is shown
        # 구분자 없는 번호는 노드가 아니다 / a number without a separator is no node
        self.assertNotIn("노드 이름으로 읽음", text)

    def test_a_topic_word_inside_a_name_is_no_alert_name_filter(self):
        # F4: "rtx-gpu01" 의 gpu 가 알림 이름 조건이 되어 "'gpu' 포함된 알람 0건" 이었다
        for kw in ({}, {"name": "rtx-gpu01"}):
            with self.subTest(**kw):
                out = _ask(WideLabClient(), "rtx-gpu01 알림 있어?", **kw)
                first = out["reply"].splitlines()[0]
                self.assertNotIn("'gpu'", first)
                self.assertIn("대상(object) 'rtx-gpu01' 알람 1건", first)
        # 이름 옆에 따로 쓴 낱말은 그대로 조건 / a word written beside the name is still a filter
        out = _ask(WideLabClient(), "esx08 GPU 알림")
        self.assertIn("'gpu'", out["reply"].splitlines()[0])


if __name__ == "__main__":
    unittest.main()
