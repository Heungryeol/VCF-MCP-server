"""컴퓨트 클러스터의 알림 답은 그 클러스터의 vSAN 객체에 알림이 따로 있으면 그렇다고 알린다(관리자 결정 2026-11-14).

159 실측(11-14): "ks-mgmt-cl01 알림 현황 알려줘"(name=ks-mgmt-cl01) -> "지금 진행 중(ACTIVE now) 대상(object) 'ks-mgmt-cl01' 알람
0건입니다." 같은 클러스터의 vSAN 을 나타내는 다른 객체 "vSAN Cluster(ks-mgmt-cl01)" 에는 알람 4건(CRITICAL 2 -- vMotion ping,
WARNING 2)이 있었다. #447 뒤로 알림은 그 대상의 것만 세므로 0건이 규칙상 맞지만 운영자는 "이 클러스터는 깨끗하다" 로 읽는다.
두 객체를 합쳐 세지는 않는다(#579 QA F2/F3) -- 첫 줄에 한 문장을 붙이고, 그 객체를 묻는 칩을 맨 앞에 둔다. 그 칩은 `name` 없이
문장으로 돌아오므로, 문장 길도 "<낱말>(<이름>)" 꼴을 `name` 이 올 때(#617 A-2)와 같은 판정으로 읽는다.

A compute cluster's alert answer says so when the cluster's vSAN object has alerts of its own (admin decision,
2026-11-14). On 159 "ks-mgmt-cl01 알림 현황 알려줘" answered "0 alerts" while the other object that stands for the same
cluster's vSAN, "vSAN Cluster(ks-mgmt-cl01)", had four (CRITICAL 2, vMotion ping; WARNING 2). Since #447 only the target's
own alerts are counted, so 0 is right by the rule, yet the operator reads it as "this cluster is clean". The two objects
are not counted together (#579 QA F2/F3): one sentence joins the first line and a chip asking about that object leads.
The chip comes back as a sentence without `name`, so the sentence path reads "<words>(<name>)" by the judgement used
when `name` comes (#617 A-2).
"""
import asyncio
import os
import re
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp.config import Config  # noqa: E402
from product_mcp.spec_index import ApiIndex  # noqa: E402
from product_mcp.tools import ToolService, wire_len  # noqa: E402
import test_smoke as T  # noqa: E402

NOW = int(time.time() * 1000)
HOUR = 3_600_000
VSAN = "vSAN Cluster(ks-mgmt-cl01)"
CHIP = f"{VSAN} 알림 보여줘"


def _res(rid, name, kind):
    return {"identifier": rid, "resourceKey": {"name": name, "resourceKindKey": kind}}


RESOURCES = [
    _res("c1", "ks-mgmt-cl01", "ClusterComputeResource"), _res("vs1", VSAN, "VirtualSANDCCluster"),
    _res("c2", "ks-wld-cl01", "ClusterComputeResource"), _res("vs2", "vSAN Cluster(ks-wld-cl01)", "VirtualSANDCCluster"),
    _res("c3", "ks-edge-cl01", "ClusterComputeResource"),                       # no vSAN object
    _res("c4", "ks-quiet-cl01", "ClusterComputeResource"),                      # a vSAN object with no alert
    _res("vs4", "vSAN Cluster(ks-quiet-cl01)", "VirtualSANDCCluster"),
    _res("h8", "esx08.rainbow.lab", "HostSystem"), _res("vm1", "edge01", "VirtualMachine"),
    _res("ds1", "nfs-datastore", "Datastore"),
]


def _alert(name, level, rid, ago_h=48.0, status="ACTIVE"):
    return {"alertDefinitionName": name, "alertLevel": level, "status": status, "resourceId": rid,
            "startTimeUTC": NOW - int(ago_h * HOUR)}


# 159 의 모양: 컴퓨트 클러스터 ks-mgmt-cl01 은 0건, 그 vSAN 객체는 4건(CRITICAL 2, WARNING 2). 하나는 30일 전에 시작했다.
# The shape seen on 159: compute cluster ks-mgmt-cl01 has none, its vSAN object four; one of them began 30 days ago.
ALERTS = [
    _alert("vMotion: Ping test with small packet size has issues", "CRITICAL", "vs1"),
    _alert("vMotion: Ping test with large packet size has issues", "CRITICAL", "vs1"),
    _alert("vSAN health alarm", "WARNING", "vs1"),
    _alert("vSAN disk balance", "WARNING", "vs1", ago_h=30 * 24),
    _alert("Cluster has unbalanced workload", "WARNING", "c2"),
    _alert("vSAN cluster partition detected", "CRITICAL", "vs2"),
    _alert("vSAN performance service is off", "WARNING", "vs2"),
    _alert("vSAN capacity warning", "WARNING", "vs2"),
    _alert("Cluster HA admission control failure", "CRITICAL", "c3"),
    _alert("NTP Servers are not reachable", "WARNING", "h8"),
    _alert("Host has lost redundant uplinks", "CRITICAL", "h8"),
    _alert("Guest file system is full", "WARNING", "vm1"),
    _alert("Datastore latency high", "WARNING", "ds1"),
]


class LabClient:
    """알림 질의의 본문(진행 중·심각도·기간)과 name 조회(부분 일치)를 Operations 처럼 거르는 가짜. 호출과 name 조회를 센다.
    fail: 이 글자가 든 name 조회는 500. / A fake that applies the alert query's body (active, severity, period) and the
    substring name query as Operations does, counting calls and name lookups. fail: a name lookup holding it gets 500."""

    def __init__(self, alerts=ALERTS, resources=RESOURCES, fail=""):
        self.alerts, self.resources, self.fail = alerts, resources, fail
        self.calls = 0
        self.name_lookups = []

    async def send(self, prepared):
        self.calls += 1
        if prepared.method == "POST":
            body = getattr(prepared, "body", None) or {}
            got = self.alerts
            if body.get("activeOnly"):
                got = [a for a in got if a["status"] == "ACTIVE"]
            if body.get("alertCriticality"):
                got = [a for a in got if a["alertLevel"] in body["alertCriticality"]]
            rng = body.get("startTimeRange")
            if rng:
                got = [a for a in got if rng["startTime"] <= a["startTimeUTC"] <= rng["endTime"]]
            return 200, {"alerts": got}, {}
        asked = (prepared.query or {}).get("name")
        if asked:
            asked = asked if isinstance(asked, str) else list(asked)[0]
            self.name_lookups.append(asked)
            if self.fail and self.fail in asked:
                return 500, {"message": "boom"}, {}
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


def _without_vsan_objects():
    """vSAN 객체가 하나도 없는 같은 환경 -- 안내가 없던 때의 답과 호출 수를 여기서 얻는다.
    The same lab with no vSAN object at all: the answer and the call count there are those before the remark."""
    gone = {r["identifier"] for r in RESOURCES if r["resourceKey"]["resourceKindKey"] == "VirtualSANDCCluster"}
    return LabClient(alerts=[a for a in ALERTS if a["resourceId"] not in gone],
                     resources=[r for r in RESOURCES if r["identifier"] not in gone])


class TestAClusterWithNoAlertSaysItsVsanObjectHasSome(unittest.TestCase):

    def test_zero_and_the_vsan_count_share_one_sentence(self):
        # 159 에서는 "… 'ks-mgmt-cl01' 알람 0건입니다." 로 끝났다 / on 159 the line ended at "0건입니다."
        for request, kw in (("ks-mgmt-cl01 알림 현황 알려줘", {"name": "ks-mgmt-cl01"}), ("ks-mgmt-cl01 알림 현황 알려줘", {}),
                            ("알림 있어?", {"name": "ks-mgmt-cl01"})):
            with self.subTest(request=request, **kw):
                first = _first(_ask(request, **kw))
                self.assertEqual(first, "지금 진행 중(ACTIVE now) 대상(object) 'ks-mgmt-cl01' 알람은 0건이나, 이 클러스터의 vSAN 객체 "
                                        f"'{VSAN}' 에는 알람이 4건 있습니다(CRITICAL 2, WARNING 2 -- 따로 셉니다, counted separately).")
                self.assertNotIn(".", first.split("vSAN 객체")[0])      # one sentence: no full stop between 0 and the vSAN count

    def test_the_two_objects_are_not_counted_together(self):
        out = _ask("ks-mgmt-cl01 알림 현황 알려줘", name="ks-mgmt-cl01")
        before = _ask("ks-mgmt-cl01 알림 현황 알려줘", _without_vsan_objects(), name="ks-mgmt-cl01")
        self.assertIn("| 진행 중(ACTIVE) 대상(object) 'ks-mgmt-cl01' 알람(alerts) | 0 |", out["reply"])
        self.assertNotIn("Ping test", out["reply"])
        self.assertEqual(out["used"], before["used"])
        # 표는 그대로다: 첫 줄만 다르다 / the table is untouched; only the first line differs
        self.assertEqual(out["reply"].splitlines()[1:3], before["reply"].splitlines()[1:3])

    def test_it_costs_no_call_because_the_name_lookup_already_returned_the_vsan_object(self):
        client, before = LabClient(), _without_vsan_objects()
        _ask("ks-mgmt-cl01 알림 현황 알려줘", client, name="ks-mgmt-cl01")
        _ask("ks-mgmt-cl01 알림 현황 알려줘", before, name="ks-mgmt-cl01")
        self.assertEqual(client.name_lookups, ["ks-mgmt-cl01"])
        self.assertEqual(client.calls, before.calls)


class TestAClusterWithAlertsSaysTheVsanObjectHasOthers(unittest.TestCase):

    def test_the_sentence_follows_the_clusters_own_and_the_table_stays_the_clusters(self):
        out = _ask("ks-wld-cl01 알림 보여줘", name="ks-wld-cl01")
        self.assertEqual(_first(out), "대상(object) 'ks-wld-cl01' 알람 1건(진행 중 1건, 해소 0건)이 있습니다 -- WARNING 1. 이 클러스터의 "
                                      "vSAN 객체 'vSAN Cluster(ks-wld-cl01)' 에는 알람이 따로 3건 있습니다(CRITICAL 1, WARNING 2 -- "
                                      "위 건수에 넣지 않음, not in the count above).")
        self.assertIn("Cluster has unbalanced workload", out["reply"])
        for theirs in ("partition", "performance service", "capacity warning"):
            self.assertNotIn(theirs, out["reply"])
        before = _ask("ks-wld-cl01 알림 보여줘", _without_vsan_objects(), name="ks-wld-cl01")
        self.assertEqual(out["used"], before["used"])
        self.assertEqual(out["reply"].splitlines()[1:], before["reply"].splitlines()[1:])


class TestNothingIsSaidWhenThereIsNothingToSay(unittest.TestCase):

    def _quiet(self, out):
        self.assertTrue(out.get("ok"))
        self.assertNotIn("vSAN 객체", out["reply"])
        self.assertFalse([c for c in out.get("next") or [] if c.startswith("vSAN Cluster(")])

    def test_a_vsan_object_with_no_alert_adds_nothing(self):
        out = _ask("ks-quiet-cl01 알림 있어?", name="ks-quiet-cl01")
        self.assertIn("대상(object) 'ks-quiet-cl01' 알람 0건입니다.", _first(out))
        self._quiet(out)

    def test_a_cluster_without_a_vsan_object_adds_nothing_and_costs_no_call(self):
        client, before = LabClient(), _without_vsan_objects()
        out = _ask("ks-edge-cl01 알림 있어?", client, name="ks-edge-cl01")
        self.assertIn("대상(object) 'ks-edge-cl01' 알람 1건", _first(out))
        self._quiet(out)
        _ask("ks-edge-cl01 알림 있어?", before, name="ks-edge-cl01")
        self.assertEqual((client.name_lookups, client.calls), (["ks-edge-cl01"], before.calls))

    def test_the_vsan_object_itself_gets_no_remark(self):
        out = _ask("알림 보여줘", name=VSAN)
        self.assertIn(f"대상(object) '{VSAN}' 알람 4건", _first(out))
        self._quiet(out)

    def test_two_targets_get_no_remark(self):
        out = _ask("ks-mgmt-cl01 과 esx08 알림 보여줘")
        self.assertIn("대상(object) 'ks-mgmt-cl01·esx08' 알람 2건", _first(out))
        self._quiet(out)

    def test_a_cluster_whose_name_starts_the_same_does_not_lend_its_vsan_object(self):
        # name 조회는 부분 일치라 "ks-mgmt-cl01" 에 ks-mgmt-cl010 과 그 vSAN 객체도 돌아온다 -- 이름이 정확히 같은 것만 센다.
        # The name query matches substrings, so "ks-mgmt-cl01" brings back ks-mgmt-cl010 and its vSAN object as well:
        # only the exactly named one counts.
        res = RESOURCES + [_res("c10", "ks-mgmt-cl010", "ClusterComputeResource"),
                           _res("vs10", "vSAN Cluster(ks-mgmt-cl010)", "VirtualSANDCCluster")]
        alerts = ALERTS + [_alert("vSAN object health", "WARNING", "vs10")]
        for name, count, detail in (("ks-mgmt-cl01", 4, "CRITICAL 2, WARNING 2"), ("ks-mgmt-cl010", 1, "WARNING 1")):
            with self.subTest(name=name):
                out = _ask("알림 있어?", LabClient(alerts=alerts, resources=res), name=name)
                self.assertIn(f"vSAN 객체 'vSAN Cluster({name})' 에는 알람이 {count}건 있습니다({detail} -- ", _first(out))
                self.assertEqual(out["next"][0], f"vSAN Cluster({name}) 알림 보여줘")

    def test_a_vm_named_like_a_vsan_object_gets_no_remark(self):
        # 안내는 컴퓨트 클러스터의 것이다 -- 이름이 같다고 VM 의 답에 "이 클러스터의 vSAN 객체" 를 붙이지 않는다.
        # The remark is a compute cluster's: a VM by the same name does not get "this cluster's vSAN object".
        res = RESOURCES + [_res("va", "ks-app01", "VirtualMachine"), _res("vsa", "vSAN Cluster(ks-app01)", "VirtualSANDCCluster")]
        out = _ask("알림 있어?", LabClient(alerts=ALERTS + [_alert("vSAN object health", "WARNING", "vsa")], resources=res),
                   name="ks-app01")
        self.assertIn("대상(object) 'ks-app01' 알람 0건입니다.", _first(out))
        self._quiet(out)

    # 이름 조회가 50개에서 잘리면 vSAN 객체가 목록에 없을 수 있다 -- 그때만 정확한 이름으로 한 번 더 묻는다.
    # A name lookup cut at 50 may lack the vSAN object: only then is the exact name asked, once.
    MANY = ([RESOURCES[0]] + [_res(f"x{i}", f"ks-mgmt-cl01-vm-{i:02d}", "VirtualMachine") for i in range(60)]
            + RESOURCES[1:])

    def test_a_cut_lookup_is_asked_again_by_the_exact_name(self):
        client = LabClient(resources=self.MANY)
        first = _first(_ask("알림 있어?", client, name="ks-mgmt-cl01"))
        self.assertIn("알람은 0건이나", first)
        self.assertIn("알람이 4건", first)
        self.assertEqual(client.name_lookups, ["ks-mgmt-cl01", VSAN])

    def test_a_failed_lookup_of_the_vsan_object_is_not_called_none_and_adds_nothing(self):
        client = LabClient(resources=self.MANY, fail="vSAN Cluster(")
        out = _ask("알림 있어?", client, name="ks-mgmt-cl01")
        self.assertEqual(_first(out), "지금 진행 중(ACTIVE now) 대상(object) 'ks-mgmt-cl01' 알람 0건입니다.")
        self._quiet(out)
        self.assertNotIn("없", _first(out))


class TestTheCountFollowsTheQuestionsScope(unittest.TestCase):

    # 조건이 수를 줄였으면 줄에 그 조건을 적는다 -- "알람이 2건" 만으로는 vSAN 객체의 알림이 모두 2건으로 읽혔다(QA 619-7).
    # A condition that narrowed the count is named on the line: "2 alerts" alone read as all the object has (QA 619-7).
    def test_critical_only_counts_the_critical_ones_and_says_so(self):
        first = _first(_ask("ks-mgmt-cl01 critical 알림", name="ks-mgmt-cl01"))
        self.assertIn("'ks-mgmt-cl01' CRITICAL 알람은 0건이나", first)
        self.assertIn("에는 CRITICAL 알람이 2건 있습니다(CRITICAL 2 -- 따로 셉니다, counted separately).", first)

    def test_the_last_seven_days_leave_out_the_alert_that_began_a_month_ago_and_say_so(self):
        first = _first(_ask("지난 7일 ks-mgmt-cl01 알림 요약은?", name="ks-mgmt-cl01"))
        self.assertIn("KST 대상(object) 'ks-mgmt-cl01' 알람은 0건이나", first)
        self.assertIn("에는 같은 기간 알람이 3건 있습니다(CRITICAL 2, WARNING 1 -- 따로 셉니다, counted separately).", first)

    def test_a_period_and_a_severity_are_both_named(self):
        first = _first(_ask("지난 7일 ks-mgmt-cl01 critical 알림", name="ks-mgmt-cl01"))
        self.assertIn("에는 같은 기간 CRITICAL 알람이 2건 있습니다(CRITICAL 2 -- 따로 셉니다", first)

    def test_a_cluster_with_alerts_names_the_condition_too(self):
        alerts = ALERTS + [_alert("Cluster HA admission control failure", "CRITICAL", "c2")]
        first = _first(_ask("ks-wld-cl01 critical 알림", LabClient(alerts=alerts), name="ks-wld-cl01"))
        self.assertIn("'ks-wld-cl01' 알람 1건", first)
        self.assertIn("에는 CRITICAL 알람이 따로 1건 있습니다(CRITICAL 1 -- 위 건수에 넣지 않음, not in the count above).", first)

    # 문장의 낱말 조건은 vSAN 객체의 수에 쓰지 않는다(QA 619-1). 쓰던 때: "ks-mgmt-cl01 vSAN 알림 보여줘" 가 이름에 vSAN 이 든
    # 2건만 세어 "알람이 2건(WARNING 2)" -- CRITICAL 2건(vMotion ping)이 다시 가려졌다. 조건을 쓰지 않았다는 것은 줄에 적는다.
    # The sentence's word filter is not applied to the vSAN object's count (QA 619-1). When it was, "ks-mgmt-cl01 vSAN
    # 알림 보여줘" counted the two alerts named "vSAN …" only, "2 (WARNING 2)", and the two CRITICAL vMotion ping
    # alerts were hidden again. The line says the filter was left out.
    def test_a_word_that_filters_the_clusters_alerts_does_not_filter_the_vsan_count(self):
        for request, kw, word in (("ks-mgmt-cl01 vSAN 알림 보여줘", {}, "vsan"), ("ks-mgmt-cl01 vsan 알림", {}, "vsan"),
                                  ("ks-mgmt-cl01 ping 알림 있어?", {"name": "ks-mgmt-cl01"}, "ping")):
            with self.subTest(request=request):
                client, before = LabClient(), _without_vsan_objects()
                out = _ask(request, client, **kw)
                self.assertEqual(
                    _first(out),
                    f"지금 진행 중(ACTIVE now) 대상(object) 'ks-mgmt-cl01' 알람 이름에 '{word}' 포함된 알람은 0건이나, 이 클러스터의 "
                    f"vSAN 객체 '{VSAN}' 에는 알람이 모두 4건 있습니다(CRITICAL 2, WARNING 2 -- '{word}' 조건 없이 따로 셉니다, "
                    "counted separately without the name filter).")
                self.assertEqual(out["next"][0], CHIP)
                _ask(request, before, **kw)
                self.assertEqual(client.calls, before.calls)

    def test_a_cluster_with_matching_alerts_says_the_vsan_count_is_without_the_word(self):
        alerts = ALERTS + [_alert("vSAN cluster partition detected", "CRITICAL", "c1")]
        first = _first(_ask("ks-mgmt-cl01 vSAN 알림 보여줘", LabClient(alerts=alerts)))
        self.assertIn("'ks-mgmt-cl01' 알람 이름에 'vsan' 포함된 알람 1건", first)
        self.assertIn("에는 알람이 따로 모두 4건 있습니다(CRITICAL 2, WARNING 2 -- 'vsan' 조건 없이 셈, 위 건수에 넣지 않음; "
                      "no name filter, not in the count above).", first)

    # 낱말을 낱말로 맞출지 부분 문자열로 맞출지는 클러스터의 알림 이름으로 정한다. 그 판정을 vSAN 객체에 쓰면 같은 "part" 가
    # 클러스터 쪽 꼴에 따라 vSAN 객체의 1건·3건으로 갈렸다(QA 619-2) -- 조건을 쓰지 않으므로 이제 꼴과 무관하다.
    # Whether a word matches as a word or a substring is decided on the cluster's alert names. Used on the vSAN object,
    # the same "part" gave 1 or 3 of its alerts depending on the cluster's side (QA 619-2); unfiltered, it no longer does.
    def test_the_vsan_count_does_not_depend_on_how_the_word_matched_the_clusters_alerts(self):
        theirs = [_alert("Part failure", "WARNING", "vs1"), _alert("Partition lost", "CRITICAL", "vs1"),
                  _alert("Spare parts low", "WARNING", "vs1")]
        for mine in ("vSAN cluster partition detected", "Part of the cluster is isolated"):      # substring / whole word
            with self.subTest(cluster_alert=mine):
                first = _first(_ask("ks-mgmt-cl01 part 알림", LabClient(alerts=theirs + [_alert(mine, "CRITICAL", "c1")])))
                self.assertIn("'ks-mgmt-cl01' 알람 이름에 'part' 포함된 알람 1건", first)
                self.assertIn("에는 알람이 따로 모두 3건 있습니다(CRITICAL 1, WARNING 2 -- 'part' 조건 없이 셈", first)

    def test_a_short_form_says_the_condition_and_the_missing_filter_too(self):
        out = _ask("ks-mgmt-cl01 ping critical 알림", cap=560, name="ks-mgmt-cl01")
        self.assertLessEqual(wire_len(out), 560)
        self.assertTrue(_first(out).endswith("알람은 0건이나 vSAN 객체에 CRITICAL 알람 2건 따로 있음(이름 조건 없이)."), _first(out))

    def test_no_critical_alert_on_the_vsan_object_adds_nothing(self):
        only_warnings = [a for a in ALERTS if not (a["resourceId"] == "vs1" and a["alertLevel"] == "CRITICAL")]
        out = _ask("ks-mgmt-cl01 critical 알림", LabClient(alerts=only_warnings), name="ks-mgmt-cl01")
        self.assertIn("'ks-mgmt-cl01' CRITICAL 알람 0건입니다.", _first(out))
        self.assertNotIn("vSAN 객체", out["reply"])


class TestTheChipAsksAboutTheVsanObject(unittest.TestCase):

    def test_it_leads_and_the_chips_stay_within_three(self):
        for request, name in (("ks-mgmt-cl01 알림 현황 알려줘", "ks-mgmt-cl01"), ("ks-wld-cl01 알림 보여줘", "ks-wld-cl01"),
                              ("지난 7일 ks-mgmt-cl01 알림 요약은?", "ks-mgmt-cl01"), ("ks-mgmt-cl01 critical 알림", "ks-mgmt-cl01")):
            with self.subTest(request=request):
                chips = _ask(request, name=name)["next"]
                self.assertEqual(chips[0], f"vSAN Cluster({name}) 알림 보여줘")
                self.assertLessEqual(len(chips), 3)

    def test_the_general_chip_makes_room_not_the_targets_own(self):
        # 넘치면 뒤의 일반 칩부터 뺀다 -- 대상의 이름 칩이 이 칩과 "같은 질문" 으로 빠지고 일반 칩이 남았었다.
        # The last, general chip gives way; the target's own chip was once dropped as "the same question" instead.
        before = _ask("ks-mgmt-cl01 critical 알림", _without_vsan_objects(), name="ks-mgmt-cl01")["next"]
        chips = _ask("ks-mgmt-cl01 critical 알림", name="ks-mgmt-cl01")["next"]
        self.assertEqual(before, ["지난 7일 ks-mgmt-cl01 알림 요약은?", "ks-mgmt-cl01 진행 중 알림 보여줘", "진행 중 알림 보여줘"])
        self.assertEqual(chips, [CHIP] + before[:2])

    def test_no_chip_when_the_sentence_path_would_not_read_it_as_that_object(self):
        # 칩은 `name` 없이 문장으로 돌아온다. "vSAN Cluster(Management) 알림 보여줘" 의 Management 는 이름꼴 낱말이 아니라 문장
        # 길이 그 객체를 못 읽는다 -- 안내는 하되, 누르면 다른 답이 나올 칩은 내지 않는다(616-3 과 같은 규칙).
        # A chip comes back as a sentence without `name`. "Management" in "vSAN Cluster(Management) 알림 보여줘" is not
        # a name-like word, so the sentence path cannot read that object: the remark stays, the chip that would answer
        # something else is not offered (the rule of 616-3).
        res = RESOURCES + [_res("cm", "Management", "ClusterComputeResource"),
                           _res("vsm", "vSAN Cluster(Management)", "VirtualSANDCCluster")]
        out = _ask("알림 있어?", LabClient(alerts=ALERTS + [_alert("vSAN object health", "WARNING", "vsm")], resources=res),
                   name="Management")
        self.assertIn("vSAN 객체 'vSAN Cluster(Management)' 에는 알람이 1건 있습니다", _first(out))
        self.assertFalse([c for c in out.get("next") or [] if "vSAN Cluster(" in c], out.get("next"))

    def test_pressed_without_name_and_with_the_name_the_model_sends_it_answers_the_vsan_object(self):
        for kw in ({}, {"name": "ks-mgmt-cl01"}, {"name": VSAN}):
            with self.subTest(**kw):
                out = _ask(CHIP, **kw)
                self.assertIn(f"대상(object) '{VSAN}' 알람 4건(진행 중 4건, 해소 0건)이 있습니다 -- CRITICAL 2, WARNING 2.",
                              _first(out))
                self.assertIn("Ping test", out["reply"])

    def test_every_chip_of_an_answer_with_the_remark_answers_no_other_target(self):
        for request, name in (("ks-mgmt-cl01 알림 현황 알려줘", "ks-mgmt-cl01"), ("ks-wld-cl01 알림 보여줘", "ks-wld-cl01"),
                              ("지난 7일 ks-mgmt-cl01 알림 요약은?", "ks-mgmt-cl01")):
            for chip in _ask(request, name=name)["next"]:
                for kw in ({}, {"name": name}):
                    with self.subTest(request=request, chip=chip, **kw):
                        first = _first(_ask(chip, **kw))
                        want = f"vSAN Cluster({name})" if chip.startswith("vSAN Cluster(") else name
                        if "대상(object)" in first:
                            self.assertIn(f"대상(object) '{want}' ", first)
                        else:
                            self.assertNotIn(name, chip)      # a general chip names no target and answers none


class TestTheSentencePathReadsTheBracketedObject(unittest.TestCase):
    """`name` 없이 온 문장 -- 전에는 괄호 안 낱말(컴퓨트 클러스터)에 'vsan' 조건으로 읽혔다(R447-5, #581).
    A sentence without `name`: it used to read as the word in the brackets plus a 'vsan' filter."""

    def test_the_object_named_with_brackets_is_the_target_after_one_lookup_for_it(self):
        for request, count in ((CHIP, 4), (f"{VSAN} 알림 있어?", 4), (f"지금 {VSAN} 알림 현황 알려줘", 4),
                               (f"지난 7일 {VSAN} 알림 요약은?", 3), ("vSAN Cluster（ks-mgmt-cl01） 알림 보여줘", 4)):
            with self.subTest(request=request):
                client = LabClient()
                first = _first(_ask(request, client))
                self.assertIn(f"대상(object) '{VSAN}' 알람 {count}건", first)
                self.assertNotIn("포함된", first)
                self.assertEqual(client.name_lookups, ["Cluster(ks-mgmt-cl01)"])

    def test_a_name_written_outside_the_brackets_too_stays_a_target(self):
        first = _first(_ask(f"ks-wld-cl01 과 {VSAN} 알림 보여줘"))
        self.assertIn(f"대상(object) 'ks-wld-cl01·{VSAN}' 알람 5건", first)

    def test_the_same_name_outside_the_brackets_keeps_the_cluster_as_a_second_target(self):
        # 괄호 안과 같은 이름이 밖에도 따로 있으면 컴퓨트 클러스터도 대상이다 -- vSAN 객체 하나로 읽으면 클러스터가 말없이 빠진다.
        # The name inside the brackets written outside as well names the compute cluster too; read as the vSAN object
        # alone, the cluster drops out without a word.
        first = _first(_ask(f"ks-mgmt-cl01 과 {VSAN} 알림"))
        self.assertIn(f"대상(object) '{VSAN}·ks-mgmt-cl01' 알람 4건", first)

    def test_brackets_that_describe_are_read_as_before_with_no_lookup_for_them(self):
        # (문장, 첫 줄에 있어야 하는 것) -- 괄호가 이름 뒤에 오거나, 괄호 앞이 종류 낱말뿐이다
        # (sentence, what the first line holds): the bracket follows the name, or only a kind word precedes it
        for request, head in (("esx08(운영) 알림", "대상(object) 'esx08' 알람 2건"),
                              ("ks-mgmt-cl01(vSAN) 알림", "대상(object) 'ks-mgmt-cl01' 알람 이름에 'vsan' 포함된 알람"),
                              ("알림(critical) esx08", "대상(object) 'esx08' 알람 1건"),
                              ("호스트(esx08) 알림", "대상(object) 'esx08' 알람 2건"),
                              ("클러스터(ks-edge-cl01) 알림 보여줘", "대상(object) 'ks-edge-cl01' 알람 1건")):
            with self.subTest(request=request):
                client = LabClient()
                self.assertIn(head, _first(_ask(request, client)))
                self.assertFalse([n for n in client.name_lookups if "(" in n])

    # 괄호 꼴 조회가 실패하면 "그런 객체 없음" 으로 넘어가지 않는다 -- 실패를 말하지 않고 괄호 안 클러스터에 'vsan' 조건으로
    # 답했다(QA 619-3). 이 꼴을 읽기 전(c04f16d)처럼 이름 확인 실패를 첫 줄에 적고, 실패한 이름을 다시 묻지 않는다.
    # A failed lookup of the bracketed form is not "no such object": the answer was for the cluster in the brackets with
    # a 'vsan' filter and no word of the failure (QA 619-3). As before this shape was read (c04f16d), the first line
    # reports the failed check, and the failed name is not asked again.
    def test_a_failed_lookup_of_the_bracketed_name_is_reported_not_answered_as_the_cluster(self):
        for request in (CHIP, f"{VSAN} 알림 있어?"):
            with self.subTest(request=request):
                client = LabClient(fail="Cluster(")
                out = _ask(request, client)
                first = _first(out)
                # 실패한 조회의 이름(괄호 꼴)을 적는다 -- 괄호 안 낱말만 적으면 컴퓨트 클러스터의 조회가 실패한 것으로 읽힌다.
                # The name whose lookup failed, brackets and all: the inner word alone reads as the compute cluster's.
                self.assertTrue(first.startswith(f"'{VSAN}' 이름 확인 실패(object lookup failed) -- 이름으로 거르지 못해 전체 알림"),
                                first)
                self.assertNotIn("대상(object)", first)
                self.assertNotIn("포함된", first)
                self.assertEqual(client.name_lookups, ["Cluster(ks-mgmt-cl01)"])
                self.assertFalse([c for c in out.get("next") or [] if "ks-mgmt-cl01" in c])

    def test_the_failed_bracketed_name_is_reported_without_the_filler_before_it(self):
        first = _first(_ask(f"지금 {VSAN} 알림 현황 알려줘", LabClient(fail="Cluster(")))
        self.assertTrue(first.startswith(f"'{VSAN}' 이름 확인 실패(object lookup failed)"), first)

    def test_a_failed_bracketed_lookup_beside_a_confirmed_name_is_named_as_failed(self):
        for request in (f"ks-wld-cl01 과 {VSAN} 알림 보여줘", f"ks-wld-cl01 그리고 지금 {VSAN} 알림 보여줘"):
            with self.subTest(request=request):
                first = _first(_ask(request, LabClient(fail="Cluster(")))
                self.assertIn(f"'{VSAN}' 이름 확인 실패(object lookup failed) -- 아래는 'ks-wld-cl01' 의 알림만", first)

    def test_words_before_the_bracket_that_name_no_object_cost_one_lookup_and_change_nothing(self):
        client = LabClient()
        first = _first(_ask("운영 클러스터(ks-edge-cl01) 알림 보여줘", client))
        self.assertIn("대상(object) 'ks-edge-cl01' 알람 1건", first)
        self.assertEqual(client.name_lookups, ["클러스터(ks-edge-cl01)", "ks-edge-cl01"])


class TestOtherAnswersAreUntouched(unittest.TestCase):

    def test_hosts_vms_datastores_kinds_and_no_target_cost_no_call_and_say_nothing(self):
        for request, kw in (("esx08 알림 있어?", {"name": "esx08"}), ("esx08 알림 있어?", {}), ("edge01 알림 있어?", {}),
                            ("알림 있어?", {"name": "nfs-datastore"}), ("클러스터 알림 보여줘", {}), ("알림 보여줘", {}),
                            ("알림 있어?", {"name": "호스트"}), ("지난 7일 알림 요약은?", {})):
            with self.subTest(request=request, **kw):
                client, before = LabClient(), _without_vsan_objects()
                out = _ask(request, client, **kw)
                _ask(request, before, **kw)
                self.assertNotIn("vSAN 객체", out["reply"])
                self.assertFalse([n for n in client.name_lookups if n.startswith("vSAN Cluster(")])
                self.assertEqual(client.calls, before.calls)

    def test_the_why_red_answer_keeps_its_own_line_and_chip(self):
        out = _ask("ks-mgmt-cl01 이 왜 RED 상태야?", name="ks-mgmt-cl01")
        self.assertNotIn("따로 셉니다", out["reply"])
        self.assertNotIn(CHIP, out.get("next") or [])


class TestTheRemarkFitsTheCap(unittest.TestCase):

    def test_no_answer_is_over_the_cap_and_the_remark_is_whole(self):
        for cap in (2800, 1500, 1000):
            for request, name in (("ks-mgmt-cl01 알림 현황 알려줘", "ks-mgmt-cl01"), ("ks-wld-cl01 알림 보여줘", "ks-wld-cl01"),
                                  ("지난 7일 ks-mgmt-cl01 알림 요약은?", "ks-mgmt-cl01")):
                with self.subTest(cap=cap, request=request):
                    out = _ask(request, cap=cap, name=name)
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertRegex(_first(out), r"vSAN 객체 '[^']+' 에는 (?:같은 기간 )?알람이 (?:따로 )?\d+건 있습니다\([^)]+\)\.")
                    self.assertEqual(out["next"][0], f"vSAN Cluster({name}) 알림 보여줘")

    def test_a_cap_too_small_for_the_sentence_gets_the_short_form_never_a_cut_one(self):
        out = _ask("ks-mgmt-cl01 알림 현황 알려줘", cap=500, name="ks-mgmt-cl01")
        self.assertLessEqual(wire_len(out), 500)
        self.assertEqual(_first(out), "지금 진행 중(ACTIVE now) 대상(object) 'ks-mgmt-cl01' 알람은 0건이나 vSAN 객체에 알람 4건 따로 있음.")

    # 어느 꼴도 못 들어가 문장을 되돌린 답은 vSAN 객체가 없을 때의 답 그대로여야 한다 -- 자리를 내려고 뺀 칩이 빠진 채 나가
    # 안내도 칩도 없는 답이 됐다(QA 619-5).
    # An answer put back because no form fits is the answer there would be without the vSAN object: the chips dropped
    # to make room stayed dropped, leaving neither the remark nor the chips (QA 619-5).
    def test_an_answer_put_back_without_the_remark_keeps_its_chips(self):
        no_object = LabClient(resources=[r for r in RESOURCES if r["identifier"] != "vs1"])
        before = _ask("ks-mgmt-cl01 license 알림 있어?", no_object, cap=500, name="ks-mgmt-cl01")
        out = _ask("ks-mgmt-cl01 license 알림 있어?", cap=500, name="ks-mgmt-cl01")
        self.assertTrue(before.get("next"))
        self.assertNotIn("vSAN 객체", out["reply"])
        self.assertEqual((out["reply"], out.get("next")), (before["reply"], before.get("next")))

    def test_the_short_form_is_fitted_with_the_chips_the_long_form_gave_up(self):
        # 긴 꼴은 칩을 다 빼도 안 들어가는 상한 -- 짧은 꼴은 칩 셋을 그대로 둔 채 들어간다. 긴 꼴이 뺀 칩을 되돌리지 않으면 0개다.
        # Caps the long form misses even with every chip gone: the short form fits with all three chips. Without
        # putting back what the long form dropped there are none.
        for cap in (556, 560):
            with self.subTest(cap=cap):
                out = _ask("ks-mgmt-cl01 알림 현황 알려줘", cap=cap, name="ks-mgmt-cl01")
                self.assertLessEqual(wire_len(out), cap)
                self.assertTrue(_first(out).endswith("알람은 0건이나 vSAN 객체에 알람 4건 따로 있음."), _first(out))
                self.assertEqual(out["next"], [CHIP, "지난 7일 ks-mgmt-cl01 알림 요약은?", "진행 중 알림 보여줘"])

    @staticmethod
    def _without(rid, alerts=ALERTS):
        """vSAN 객체 하나만 없는 같은 환경(알림은 그대로) -- 안내가 없던 때의 답. / The same lab minus one vSAN object, its
        alerts kept: the answer there was before the remark."""
        return LabClient(alerts=alerts, resources=[r for r in RESOURCES if r["identifier"] != rid])

    # 세 경로(0건, 표, 부른 단계 0건) 모두 긴 꼴 -> 짧은 꼴 -> 안내 없음 순으로 맞춘다. 표 경로는 짧은 꼴로도 넘치면 넘긴 채
    # 내보냈다(R619-2: "ks-wld-cl01 알림" 상한 400 에 415 -- 안내가 없던 때는 상한 안).
    # All three paths (zero, table, named level with none) fit the long form, then the short one, then none. The table
    # path sent the short form over the cap (R619-2: 415 for a cap of 400 where the answer without it fitted).
    WITH_C1 = ALERTS + [_alert("Cluster has unbalanced workload", "WARNING", "c1")]
    # (문장, name, 그 vSAN 객체, 알림, 안내 없는 답이 들어가는 가장 작은 상한) / (…, the smallest cap the answer without it fits)
    PATHS = (("ks-wld-cl01 알림 보여줘", "ks-wld-cl01", "vs2", ALERTS, 396),            # table
             ("ks-mgmt-cl01 알림 현황 알려줘", "ks-mgmt-cl01", "vs1", ALERTS, 428),      # zero
             ("ks-mgmt-cl01 정보 알림 보여줘", "ks-mgmt-cl01", "vs1", WITH_C1, 388))     # named level with none

    def test_every_path_goes_long_then_short_then_none_and_never_over_the_answer_without_it(self):
        for request, name, rid, alerts, least in self.PATHS:
            forms = []
            for cap in range(least, 640, 4):
                with self.subTest(request=request, cap=cap):
                    out = _ask(request, LabClient(alerts=alerts), cap=cap, name=name)
                    before = _ask(request, self._without(rid, alerts), cap=cap, name=name)
                    self.assertLessEqual(wire_len(before), cap)
                    self.assertLessEqual(wire_len(out), cap)
                    first = _first(out)
                    form = ("long" if "이 클러스터의 vSAN 객체" in first else
                            "short" if first.endswith("따로 있음.") else "none")
                    if form == "none":
                        self.assertEqual((out["reply"], out.get("next")), (before["reply"], before.get("next")))
                    forms.append(form)
            # 상한이 커지는 순서로 없음 -> 짧은 꼴 -> 긴 꼴, 셋 다 나온다 / with a growing cap: none, short, long, each seen
            self.assertEqual([f for i, f in enumerate(forms) if i == 0 or forms[i - 1] != f], ["none", "short", "long"],
                             request)

    def test_a_table_answer_takes_the_short_form_before_it_gives_the_remark_up(self):
        out = _ask("ks-wld-cl01 알림 보여줘", cap=480, name="ks-wld-cl01")
        self.assertLessEqual(wire_len(out), 480)
        self.assertEqual(_first(out), "대상(object) 'ks-wld-cl01' 알람 1건(진행 중 1건, 해소 0건)이 있습니다 -- WARNING 1. "
                                      "vSAN 객체에 알람 3건 따로 있음.")
        self.assertIn("Cluster has unbalanced workload", out["reply"])

    def test_an_answer_without_room_for_any_form_offers_no_chip_for_the_vsan_object(self):
        out = _ask("ks-wld-cl01 알림 보여줘", cap=400, name="ks-wld-cl01")
        self.assertLessEqual(wire_len(out), 400)
        self.assertNotIn("vSAN 객체", out["reply"])
        self.assertFalse([c for c in out.get("next") or [] if c.startswith("vSAN Cluster(")])


class TestTheNamedLevelWithNoneKeepsSeverityCountsOffItsFirstLine(unittest.TestCase):
    """부른 단계가 0건인 답("알림(Alerts) 진행 중(ACTIVE) 1건 중 INFORMATION 0건입니다 -- WARNING 1.")의 첫 줄은 게이트웨이의
    파이가 심각도별 건수로 읽는다. 안내의 "(CRITICAL 2, WARNING 2 -- …)" 가 거기 있어 클러스터의 WARNING 1 과 vSAN 객체의
    CRITICAL 2 가 한 파이에 들어갔다 -- "진행 중 알림 3건"(R619-1). 이 경로의 안내는 건수만 말한다.
    게이트웨이 쪽 확인은 gateway/tests/test_charts.py::TestTheVsanRemarkStaysOutOfThePie.
    The first line of the "named level has none" answer is read by the gateway's pie as severity counts. The remark's
    "(CRITICAL 2, WARNING 2 -- …)" stood on it, and the cluster's WARNING 1 shared a pie with the vSAN object's
    CRITICAL 2: "3 active alerts" (R619-1). On this path the remark gives the count alone. The gateway's side is checked
    in gateway/tests/test_charts.py::TestTheVsanRemarkStaysOutOfThePie."""

    ALERTS = ALERTS + [_alert("Cluster has unbalanced workload", "WARNING", "c1")]

    def test_the_remark_is_there_without_a_count_per_severity(self):
        out = _ask("ks-mgmt-cl01 정보 알림 보여줘", LabClient(alerts=self.ALERTS), name="ks-mgmt-cl01")
        self.assertEqual(_first(out), "알림(Alerts) 진행 중(ACTIVE) 1건 중 INFORMATION 0건입니다 -- WARNING 1. 이 클러스터의 vSAN 객체 "
                                      f"'{VSAN}' 에는 알람이 따로 4건 있습니다(위 건수에 넣지 않음, not in the count above).")
        self.assertEqual(out["next"], [CHIP, "WARNING 알림 보여줘"])

    def test_no_form_of_it_puts_a_severity_count_on_that_line(self):
        for cap in range(400, 560, 8):
            with self.subTest(cap=cap):
                out = _ask("ks-mgmt-cl01 정보 알림 보여줘", LabClient(alerts=self.ALERTS), cap=cap, name="ks-mgmt-cl01")
                counted = re.findall(r"\b(?:CRITICAL|IMMEDIATE|WARNING|INFORMATION|INFO)\s+\d+", _first(out))
                self.assertEqual(counted, ["INFORMATION 0", "WARNING 1"])      # the cluster's own, nothing of the vSAN object

    def test_a_long_table_gives_up_rows_for_the_sentence(self):
        many = ALERTS + [_alert(f"Cluster rule {i:02d} violated on a member host", "WARNING", "c2") for i in range(30)]
        out = _ask("지난 7일 ks-wld-cl01 알림 요약은?", LabClient(alerts=many), cap=1500, name="ks-wld-cl01")
        self.assertLessEqual(wire_len(out), 1500)
        self.assertIn("알람 31건", _first(out))
        self.assertIn("vSAN 객체 'vSAN Cluster(ks-wld-cl01)' 에는 같은 기간 알람이 따로 3건 있습니다", _first(out))
        self.assertIn("알람 종류(kinds) 31개 중", _first(out))


if __name__ == "__main__":
    unittest.main()
