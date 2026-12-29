"""이슈 #617 A + B: 알림 문장의 `name` 인자는 이름으로 읽고, 못 찾아 종류로 답할 때는 그렇다고 밝힌다.

159 에서 에이전트 대화 30문장을 본 결과(2026-11-14) 모델은 `name` 에 객체 이름만 넣었다(종류·조건·심각도 말 0건).
그런데 인자를 낱말 모양으로 짐작하느라 `name="호스트 상태"` 에 호출이 5회였고(통째 조회 -> 나머지 "상태" 조회 -> 종류),
없는 이름을 말없이 종류 전체로 바꿔 답했다. 어긋남은 하나였다: "vSAN Cluster(ks-mgmt-cl01) 알림 보여줘" 에
name="ks-mgmt-cl01"(괄호 안만) -- 그 이름의 컴퓨트 클러스터가 따로 있어 다른 객체의 알림이 나갔다.

Issue #617 A + B: the `name` argument of an alert sentence is read as a name, and a kind answered in its place is said
so. Thirty agent sentences watched on 159 put object names alone in `name`. Guessing by word shape cost 5 calls for
`name="호스트 상태"` (whole lookup -> remainder "상태" lookup -> kind) and swapped a missing name for the whole kind in
silence. The one mismatch: name="ks-mgmt-cl01" (the bracket's inside only) for "vSAN Cluster(ks-mgmt-cl01) 알림 보여줘",
where a compute cluster of that very name answered with another object's alerts.
"""
import asyncio
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp.config import Config  # noqa: E402
from product_mcp.spec_index import ApiIndex  # noqa: E402
from product_mcp.tools import ToolService, wire_len  # noqa: E402
import test_smoke as T  # noqa: E402


def _res(rid, name, kind):
    return {"identifier": rid, "resourceKey": {"name": name, "resourceKindKey": kind}}


RESOURCES = [
    _res("h8", "esx08.rainbow.lab", "HostSystem"), _res("h11", "esx11.rainbow.lab", "HostSystem"),
    _res("hp", "prod-host-a", "HostSystem"),
    _res("c1", "ks-mgmt-cl01", "ClusterComputeResource"),
    _res("vs1", "vSAN Cluster(ks-mgmt-cl01)", "VirtualSANDCCluster"),
    _res("k1", "Prod Cluster", "ClusterComputeResource"), _res("k2", "Management Cluster", "ClusterComputeResource"),
    _res("kv", "운영DB01", "VirtualMachine"), _res("sp", "SQL Prod 01", "VirtualMachine"),
    _res("vds", "VDS-ESX09/10", "VmwareDistributedVirtualSwitch"),
    _res("ds", "vSAN Datastore", "Datastore"),
]


def _alert(name, level, rid):
    return {"alertDefinitionName": name, "alertLevel": level, "status": "ACTIVE", "resourceId": rid,
            "startTimeUTC": T._kst_ms(10, 14, 21, 0)}


ALERTS = [
    _alert("NTP Servers are not reachable", "WARNING", "h8"),
    _alert("Host has lost redundant uplinks", "CRITICAL", "h8"),
    _alert("Host has lost connection to vCenter", "CRITICAL", "h11"),
    _alert("Host hardware sensor", "WARNING", "hp"),
    _alert("vSAN cluster partition detected", "CRITICAL", "c1"),
    _alert("Ping test between all VMKernel adapters has issues", "CRITICAL", "vs1"),
    _alert("vSAN health alarm", "WARNING", "vs1"),
    _alert("Cluster HA admission control failure", "CRITICAL", "k1"),
    _alert("vSphere HA failover in progress", "CRITICAL", "k2"),
    _alert("가상 머신 CPU 사용률 높음", "WARNING", "kv"),
    _alert("SQL Server deadlock rate high", "IMMEDIATE", "sp"),
    _alert("Uplink redundancy lost", "WARNING", "vds"),
]


class OneMoment(unittest.TestCase):
    """The clock stands still in a test: the first line names the period to the minute, and two answers compared may stand on either side of one."""

    def setUp(self):
        still = mock.patch("time.time", return_value=time.time())
        still.start()
        self.addCleanup(still.stop)


class LabClient:
    """Operations 처럼 name 조회를 부분 일치로 거르는 가짜(substring=False 면 전부 돌려준다). 호출과 name 조회를 센다.
    A fake that filters the name query by substring, as Operations does (substring=False returns everything); every
    call and every lookup by name is counted."""

    def __init__(self, substring=True, alerts=ALERTS, resources=RESOURCES):
        self.substring, self.alerts, self.resources = substring, alerts, resources
        self.calls = 0
        self.name_lookups = []

    async def send(self, prepared):
        self.calls += 1
        if prepared.method == "POST":
            return 200, {"alerts": self.alerts}, {}
        asked = (prepared.query or {}).get("name")
        if asked:
            asked = asked if isinstance(asked, str) else list(asked)[0]
            self.name_lookups.append(asked)
            if self.substring:
                return 200, {"resourceList": [r for r in self.resources
                                              if asked.lower() in r["resourceKey"]["name"].lower()]}, {}
        return 200, {"resourceList": self.resources}, {}


def _ask(request, client=None, cap=2800, **kw):
    index = ApiIndex()
    index.add_spec(T.TARGET_SPEC, "product")
    svc = ToolService(Config(api_host="product", api_user="u", api_password="p", max_response_chars=cap),
                      index, client or LabClient())
    return asyncio.run(svc.query(request=request, **kw))


def _first(out):
    return out["reply"].splitlines()[0]


def _said(name, kind_ko, kind):
    return f"'{name}' 이름의 객체는 없어 {kind_ko}({kind}) 전체로 답함(no object by that name; answered for the kind) -- "


HOSTS = "호스트(HostSystem) 객체의 알람 4건"


class TestTheNameArgumentIsReadAsAName(OneMoment):
    """A 1~3"""

    def test_an_object_by_that_name_is_the_target_after_one_lookup(self):
        for name, count in (("esx08", 2), ("esx08.rainbow.lab", 2), ("Management Cluster", 1), ("Prod Cluster", 1),
                            ("prod-host-a", 1), ("운영DB01", 1), ("VDS-ESX09/10", 1), ("vSAN Cluster(ks-mgmt-cl01)", 2),
                            ("SQL Prod 01", 1)):
            with self.subTest(name=name):
                client = LabClient()
                first = _first(_ask("알림 있어?", client, name=name))
                self.assertIn(f"대상(object) '{name}' 알람 {count}건", first)
                self.assertEqual(client.name_lookups, [name])
                self.assertNotIn("이름의 객체는 없어", first)

    def test_what_the_agent_sent_on_159_answers_for_that_object_with_the_calls_it_took_before(self):
        # (문장, name, 첫 줄에 있어야 하는 것, 전체 호출 수 -- 080fcb0 과 같다)
        # (sentence, name, what the first line holds, total calls: the same as 080fcb0)
        for request, name, head, calls in (
                ("esx08 호스트 알림 보여줘", "esx08", "대상(object) 'esx08' 알람 2건", 4),
                ("esx08 NTP 알림 있어?", "esx08", "대상(object) 'esx08' 알람 이름에 'ntp' 포함된 알람 1건", 4),
                ("esx11 critical 알림", "esx11", "대상(object) 'esx11' 알람 1건", 4),
                ("Management Cluster 알림 있어?", "Management Cluster", "대상(object) 'Management Cluster' 알람 1건", 4),
                ("Prod Cluster 알림 보여줘", "Prod Cluster", "대상(object) 'Prod Cluster' 알람 1건", 4),
                ("prod-host-a 알림 있어?", "prod-host-a", "대상(object) 'prod-host-a' 알람 1건", 4),
                ("운영DB01 VM 알림 보여줘", "운영DB01", "대상(object) '운영DB01' 알람 1건", 4)):
            with self.subTest(request=request):
                client = LabClient()
                first = _first(_ask(request, client, name=name))
                self.assertIn(head, first)
                self.assertEqual(client.name_lookups, [name])
                self.assertEqual(client.calls, calls)

    def test_two_calls_for_two_names_each_answer_both_names(self):
        # "esx08과 esx11 알림 현황" 을 모델은 호출 둘로 나눠 보냈다(name 각각) -- 문장의 다른 이름도 같이 답한다(#447 F2)
        for name, target in (("esx08", "esx08·esx11"), ("esx11", "esx11·esx08")):
            with self.subTest(name=name):
                self.assertIn(f"대상(object) '{target}' 알람 3건", _first(_ask("esx08과 esx11 알림 현황", name=name)))

    def test_sentences_the_agent_sent_without_a_name_are_not_looked_up_as_names(self):
        for request, head in (("호스트 알림 보여줘", HOSTS), ("각 호스트 알림", HOSTS), ("호스트별 알림", HOSTS),
                              ("모든 클러스터의 알림", "클러스터(ClusterComputeResource) 객체의 알람 5건"),
                              ("vSAN Datastore 알림 있어?", ""), ("NTP 알림 있어?", "")):
            with self.subTest(request=request):
                client = LabClient()
                first = _first(_ask(request, client))
                self.assertTrue(first.startswith(head), first)
                self.assertEqual(client.name_lookups, [])
                self.assertNotIn("이름의 객체는 없어", first)

    def test_a_remainder_of_filler_only_is_not_looked_up(self):
        # 080fcb0: 통째 조회 -> 나머지("상태", "each", "in") 조회 -> 종류 = 5회. 나머지는 군말이라 늘 빗나갔다.
        # 080fcb0: whole lookup -> remainder lookup -> kind = 5 calls; the remainder is filler and always missed.
        # 군말이 아닌 나머지("Staging Cluster" 의 Staging)는 이름일 수 있어 조회한다 -- 아래 TestARealNameBesideAKindWord (QA 618-1).
        # A remainder that is no filler ("Staging") may be a name and is looked up: TestARealNameBesideAKindWord below.
        for name in ("호스트 상태", "each host", "hosts in cluster", "host status", "클러스터 현황",
                     "호스트 관련", "호스트 | 상태"):
            with self.subTest(name=name):
                client = LabClient()
                _ask("알림 있어?", client, name=name)
                self.assertEqual(client.name_lookups, [name])
                self.assertLessEqual(client.calls, 4)

    def test_a_name_shaped_piece_beside_a_kind_word_is_still_that_object(self):
        for name, target, lookups in (("prod-host-a 호스트", "prod-host-a", ["prod-host-a 호스트", "prod-host-a"]),
                                      ("esx08 호스트", "esx08", ["esx08"]),
                                      ("SQL Prod 01 VM", "SQL Prod 01", ["SQL Prod 01 VM", "SQL Prod 01"])):
            with self.subTest(name=name):
                client = LabClient()
                first = _first(_ask("알림 있어?", client, name=name))
                self.assertIn(f"대상(object) '{target}' 알람", first)
                self.assertEqual(client.name_lookups, lookups)

    def test_an_argument_of_kind_words_only_is_the_kind_without_a_lookup_or_a_remark(self):
        for name, head in (("호스트", HOSTS), ("hosts", HOSTS), ("ESXi 호스트", HOSTS), ("호스트 알림", HOSTS),
                           ("모든 VM", "VM(VirtualMachine) 객체의 알람 2건")):
            with self.subTest(name=name):
                client = LabClient()
                first = _first(_ask("알림 있어?", client, name=name))
                self.assertTrue(first.startswith(head), first)
                self.assertEqual(client.name_lookups, [])


class TestARealNameBesideAKindWord(OneMoment):
    """QA 618-1: 숫자·하이픈·밑줄·점이 없는 실제 이름 + 종류 낱말. 나머지 조회를 이름꼴 조각이 있을 때만 했더니
    `name="운영디비 VM"` 이 "대상 '운영디비' 알람 1건"(080fcb0)에서 "'운영디비 VM' 이름의 객체는 없어 VM 전체로 답함 … " 이 됐다.
    QA 618-1: a real name with no digit, hyphen, underscore or dot beside a kind word. With the remainder looked up only
    for a name-shaped piece, `name="운영디비 VM"` went from that VM's alerts (080fcb0) to "no object by that name" and
    every VM's alerts."""

    RES = RESOURCES + [_res("x3", "운영디비", "VirtualMachine"), _res("x9", "조용한서버", "VirtualMachine")]
    ALERTS = ALERTS + [_alert("Guest tools not running", "CRITICAL", "x3")]

    def _client(self):
        return LabClient(alerts=self.ALERTS, resources=self.RES)

    def test_the_object_named_beside_a_kind_word_is_the_target(self):
        for name in ("운영디비 VM", "VM 운영디비", "운영디비 가상머신"):
            with self.subTest(name=name):
                client = self._client()
                first = _first(_ask("알림 있어?", client, name=name))
                self.assertIn("대상(object) '운영디비' 알람 1건", first)
                self.assertNotIn("이름의 객체는 없어", first)
                self.assertEqual(client.name_lookups, [name, "운영디비"])
                self.assertEqual(client.calls, 5)       # 080fcb0 과 같다 / the same as 080fcb0

    def test_an_object_with_no_alert_is_still_that_object_and_not_the_kind(self):
        # 종류 답이 읽는 것은 알림이 걸린 객체뿐이다 -- 거기서 이름을 대조하면 알림 없는 객체가 "없는 객체" 가 된다
        # The kind answer reads only objects that have an alert: matched there, a quiet object would be "no such object"
        first = _first(_ask("알림 있어?", self._client(), name="조용한서버 VM"))
        self.assertIn("'조용한서버'", first)
        self.assertIn("0건", first)
        self.assertNotIn("이름의 객체는 없어", first)
        self.assertNotIn("VM(VirtualMachine)", first)

    def test_no_object_by_the_remainder_keeps_the_remark_and_the_kind_answer(self):
        for name, said, only in (("없는디비 VM", _said("없는디비 VM", "VM", "VirtualMachine"), "VM"),
                                 ("Staging Cluster", _said("Staging Cluster", "클러스터", "ClusterComputeResource"), "클러스터"),
                                 ("물리 호스트", _said("물리 호스트", "호스트", "HostSystem"), "호스트"),
                                 # 나머지 "Management" 는 부분 일치로 돌아와도 같은 이름이 아니다 / a substring hit is not that name
                                 ("the Management Cluster",
                                  _said("the Management Cluster", "클러스터", "ClusterComputeResource"), "클러스터")):
            with self.subTest(name=name):
                client = self._client()
                out, kind = _ask("알림 있어?", client, name=name), _ask("알림 있어?", self._client(), name=only)
                self.assertTrue(out["reply"].startswith(said), _first(out))
                self.assertEqual(out["reply"][len(said):], kind["reply"])
                self.assertEqual(out.get("next"), kind.get("next"))
                self.assertEqual(len(client.name_lookups), 2)
                self.assertEqual(client.calls, 5)       # 조회 한 번이 값이다(080fcb0 과 같다) / one lookup is the price

    def test_a_filler_argument_costs_the_calls_it_did_and_answers_the_same(self):
        for name in ("호스트 상태", "each host", "hosts in cluster"):
            with self.subTest(name=name):
                client = self._client()
                first = _first(_ask("알림 있어?", client, name=name))
                self.assertTrue(first.startswith(_said(name, "호스트", "HostSystem") + HOSTS), first)
                self.assertEqual(client.name_lookups, [name])
                self.assertEqual(client.calls, 4)


class TestANameCutOutOfBracketsIsTheLongerObject(OneMoment):
    """A-2"""

    LONG = "vSAN Cluster(ks-mgmt-cl01)"

    def test_the_longer_name_wrapping_the_argument_is_the_target(self):
        # 080fcb0: "대상(object) 'ks-mgmt-cl01' 알람 이름에 'vsan' 포함된 알람 1건" -- 컴퓨트 클러스터의 알림
        for request in ("vSAN Cluster(ks-mgmt-cl01) 알림 보여줘", "vSAN Cluster(ks-mgmt-cl01) 알림 있어?",
                        "지금 vSAN Cluster(ks-mgmt-cl01) 알림 보여줘", "vSAN Cluster(ks-mgmt-cl01) critical 알림",
                        "vSAN Cluster(ks-mgmt-cl01) 지난 7일 알림 요약", "vSAN Cluster(ks-mgmt-cl01)과 esx08 알림 보여줘"):
            for substring in (True, False):
                with self.subTest(request=request, substring=substring):
                    client = LabClient(substring)
                    out = _ask(request, client, name="ks-mgmt-cl01")
                    # 긴 이름을 `name` 으로 준 답과 같다(답·칩·호출 수) / the same as with the long name as `name`
                    named = LabClient(substring)
                    want = _ask(request, named, name=self.LONG)
                    self.assertIn(f"'{self.LONG}", _first(out))
                    self.assertEqual(out["reply"], want["reply"])
                    self.assertEqual(out.get("next"), want.get("next"))
                    self.assertEqual(client.calls, named.calls)
                    self.assertEqual(client.name_lookups[0], "Cluster(ks-mgmt-cl01)")
                    self.assertNotIn("ks-mgmt-cl01", client.name_lookups)

    def test_full_width_brackets_name_the_same_object(self):
        out = _ask("vSAN Cluster（ks-mgmt-cl01） 알림 보여줘", name="ks-mgmt-cl01")
        self.assertEqual(out["reply"], _ask("vSAN Cluster(ks-mgmt-cl01) 알림 보여줘", name=self.LONG)["reply"])

    def test_no_object_by_the_longer_name_keeps_the_argument(self):
        for request, name, head in (("Compute Cluster(ks-mgmt-cl01) 알림 보여줘", "ks-mgmt-cl01", "대상(object) 'ks-mgmt-cl01' 알람 1건"),
                                    ("vSAN Cluster(esx99) 알림 보여줘", "esx99", "'esx99' 이름의 객체 0개")):
            with self.subTest(request=request):
                client = LabClient()
                first = _first(_ask(request, client, name=name))
                self.assertIn(head, first)
                self.assertEqual(len(client.name_lookups), 2)   # the longer name once, then the argument

    def test_a_sentence_without_that_shape_costs_no_lookup_more(self):
        # 괄호 꼴이 없거나, 괄호 앞이 종류 낱말뿐이거나("호스트(esx08)"), 괄호가 낱말에서 떨어져 있으면 조회를 늘리지 않는다
        # No bracket shape, kind words only before the bracket, or a bracket apart from the word: no lookup more.
        for request, name in (("ks-mgmt-cl01 알림 보여줘", "ks-mgmt-cl01"), ("esx08 알림 있어?", "esx08"),
                              ("호스트(esx08) 알림 보여줘", "esx08"), ("esx08(호스트) 알림 보여줘", "esx08"),
                              ("ESXi 호스트(esx08) 알림", "esx08"), ("vSAN Cluster (ks-mgmt-cl01) 알림 보여줘", "ks-mgmt-cl01"),
                              ("ks-mgmt-cl01 클러스터(vSAN) 알림 보여줘", "ks-mgmt-cl01"),
                              ("vSAN Cluster(ks-mgmt-cl01) 알림 보여줘", "vSAN Cluster(ks-mgmt-cl01)")):
            with self.subTest(request=request):
                client = LabClient()
                first = _first(_ask(request, client, name=name))
                self.assertEqual(client.name_lookups, [name])
                self.assertIn(f"대상(object) '{name}' 알람", first)


class TestAKindAnsweredForAMissingNameSaysSo(OneMoment):
    """B"""

    def test_the_first_line_names_the_missing_object_and_the_kind_then_the_kind_answer_follows_unchanged(self):
        # 080fcb0: 말없이 "호스트(HostSystem) 객체의 알람 4건 …" -- `name` 을 준 쪽은 그 이름의 알림으로 읽는다
        for name, said, only in (("호스트 상태", _said("호스트 상태", "호스트", "HostSystem"), "호스트"),
                                 ("each host", _said("each host", "호스트", "HostSystem"), "호스트"),
                                 ("Staging Cluster", _said("Staging Cluster", "클러스터", "ClusterComputeResource"), "클러스터"),
                                 ("데이터스토어 용량", _said("데이터스토어 용량", "데이터스토어", "Datastore"), "데이터스토어"),
                                 ("guest VMs", _said("guest VMs", "VM", "VirtualMachine"), "VM")):
            for request in ("알림 있어?", "critical 알림 있어?", "지난 7일 알림 요약"):
                with self.subTest(name=name, request=request):
                    out, kind = _ask(request, name=name), _ask(request, name=only)
                    self.assertTrue(out["reply"].startswith(said), _first(out))
                    # 군말 뒤는 종류 낱말만 준 답 그대로, 칩도 그대로 / past the remark: the kind-only answer and its chips
                    self.assertEqual(out["reply"][len(said):], kind["reply"])
                    self.assertEqual(out.get("next"), kind.get("next"))

    def test_the_remark_is_there_when_the_kind_has_no_alert_at_all(self):
        out = _ask("알림 있어?", LabClient(alerts=[]), name="호스트 상태")
        self.assertTrue(out["reply"].startswith(_said("호스트 상태", "호스트", "HostSystem")), _first(out))
        self.assertIn("0건", _first(out))

    def test_no_kind_word_either_keeps_the_no_such_object_line(self):
        for name in ("아무거나", "esx99", "esx99 호스트", "db-cluster 클러스터"):
            with self.subTest(name=name):
                first = _first(_ask("알림 있어?", name=name))
                self.assertIn("이름의 객체 0개(no such object in Operations) -- 이름으로 거르지 않고 전체 알림(all objects)", first)
                self.assertNotIn("이름의 객체는 없어", first)

    def test_the_longer_first_line_stays_inside_every_response_cap(self):
        for cap in (2800, 1500, 1000):
            for name in ("호스트 상태", "the Management Cluster", "hosts in the cluster"):
                for request in ("알림 있어?", "지난 7일 알림 요약"):
                    with self.subTest(cap=cap, name=name, request=request):
                        out = _ask(request, cap=cap, name=name)
                        self.assertTrue(out.get("ok"))
                        self.assertLessEqual(wire_len(out), cap)
                        self.assertIn("이름의 객체는 없어", _first(out))


if __name__ == "__main__":
    unittest.main()
