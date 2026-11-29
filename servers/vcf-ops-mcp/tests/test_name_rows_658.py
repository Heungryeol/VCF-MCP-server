"""#658 의 이름·판정 묶음 O-03 · O-06 · O-07 · O-27 · O-31 · O-32 -- 159 꼴 인벤토리(test_metric_named_638.MetricLab)에서
실제 세 도구로 본다.

O-03  "호스트 esx08 CPU 추이"(종류 낱말이 이름 앞) → 호스트 전체의 추이, esx08 은 답에 없음. "네트워크 사용량" 의 첫 줄이
      "net/usage_average".
O-06  "vMotion MTU 보여줘"·"esx08 MTU 보여줘" → no_match; ops_get_metric 으로 오면 esx08 의 CPU 사용률.
O-07  ops_get_metric(name=…, metric="<칩 문장>") 처럼 request 없이 오면 "지표를 알아내지 못했습니다".
O-27  "<이름> 지난 7일 지연 추이" 칩에서 종류 낱말을 빼면 no_match 이거나, 이름 속 "esx" 때문에 CPU 사용률로 답함.
O-31  "esx08 VMkernel 관계 보여줘" → "'esx08' 이름의 객체 0개"(vSAN 디스크 이름이 같은 첫 라벨로 시작).
O-32  ops_get_metric(name="ks-mgmt-cl01", metric="vSAN 지연 추이") 가 vSAN 지연 길을 지나쳐 클러스터에 호스트 키를 물음.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_name_rows_658
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from fastmcp import Client                                  # noqa: E402

from product_mcp import alert_checks, paging, slowchart     # noqa: E402
from product_mcp import server as ops_server                # noqa: E402
from product_mcp.config import Config                       # noqa: E402
import test_metric_named_638 as M                           # noqa: E402
import test_slowdown as S                                   # noqa: E402


def call(tool, **args):
    """실제 도구 하나를 부른다: (답, 지표를 읽은 객체 id 들, 안 씀). / One real tool call: (answer, ids whose stats were read, unused)."""
    client = M.MetricLab()
    lab = S.lab_service(client)
    cfg = Config(api_host="product", api_user="u", api_password="p", max_response_chars=2_800, lean_tools=True)
    mcp = ops_server.build_server(cfg, lab.index, client)

    async def run():
        async with Client(mcp) as c:
            r = await c.call_tool(tool, args, raise_on_error=False)
            return "".join(getattr(x, "text", "") for x in r.content)
    paging.clear()
    slowchart.clear()
    with mock.patch("product_mcp.slowdown.time.time", return_value=S.NOW / 1000.0), \
            mock.patch("product_mcp.slowchart.time.time", return_value=S.NOW / 1000.0):
        out = json.loads(asyncio.run(run()))
    return out, client.read, None


def text(out):
    return out.get("reply") or out.get("suggested_reply") or out.get("detail") or ""


class TestAKindWordBeforeTheName(unittest.TestCase):
    """O-03"""

    def test_the_named_object_is_read_whichever_side_the_kind_word_stands(self):
        for before, after, rid in (("호스트 esx08 CPU 추이", "esx08 호스트 CPU 추이", "h8"), ("VM sc-fill01 CPU 추이", "sc-fill01 VM CPU 추이", "vsc"),
                                   ("클러스터 ks-mgmt-cl01 CPU 추이", "ks-mgmt-cl01 클러스터 CPU 추이", "cl1"), ("host esx08 CPU 추이", "esx08 host CPU 추이", "h8")):
            with self.subTest(said=before):
                a, read_a, _ = call("ops_query", request=before)
                b, read_b, _ = call("ops_query", request=after)
                self.assertTrue(a.get("ok"), a)
                self.assertEqual(set(read_a), {rid})
                self.assertEqual(text(a).split("\n")[0], text(b).split("\n")[0])
                self.assertEqual(read_a, read_b)

    def test_a_kind_word_before_the_name_of_a_container_is_still_a_scope(self):
        # "호스트 ks-mgmt-cl01 CPU 추이" 는 그 클러스터의 호스트들, "VM esx08 메모리 사용률 추이" 는 esx08 위의 VM 들이다 -- 이름이 물은
        # 종류의 객체가 아니면 범위로 남는다(조회로 가른다). / A name that is not of the asked kind stays a scope.
        for said, scope_of, own in (("호스트 ks-mgmt-cl01 CPU 추이", "ks-mgmt-cl01 의 ESXi 호스트", "cl1"),
                                    ("VM esx08 메모리 사용률 추이", "esx08.rainbow.lab 의 VM", "h8")):
            with self.subTest(said=said):
                out, read, _ = call("ops_query", request=said)
                self.assertIn(scope_of, text(out))
                self.assertNotIn(own, read)                    # not the container's own series

    def test_a_ranking_or_a_list_of_the_kind_is_not_turned_into_one_object(self):
        for said in ("esx08 호스트 CPU 사용률 상위 5", "호스트 esx08 CPU 사용률 높은 순", "호스트 esx08 CPU 사용률"):
            with self.subTest(said=said):
                out, read, _ = call("ops_query", request=said)
                self.assertNotIn("h8", read)                   # no series word, or a ranking: the whole kind as before

    def test_the_usage_tables_of_347_are_as_before(self):
        # % 표(_usage_pct_query)는 지표마다 순위 함수를 부른다 -- 거기서 한 객체의 시계열을 돌려주면 표가 상한을 넘고 호출이
        # 5회에서 26회가 됐다(QA F1). / The % tables call the ranking once per metric; a series there broke the cap.
        for args in ({"request": "ks-mgmt-cl01 클러스터 CPU·메모리 사용률 추이"}, {"request": "esx08 호스트 CPU·메모리 사용률 추이"},
                     {"request": "클러스터 CPU·메모리 사용률 추이", "name": "ks-mgmt-cl01"}):
            with self.subTest(**args):
                out, read, _ = call("ops_query", **args)
                self.assertEqual(read, [])                                    # no one-object series was read
                self.assertIn("사용률 추이, 기본 7일", text(out))
                self.assertNotIn("들어가지 않았습니다", text(out))

    def test_ops_top_n_reads_the_named_object_too_and_the_answer_carries_chips(self):
        out, read, _ = call("ops_top_n", request="호스트 esx08 CPU 추이")
        self.assertEqual(set(read), {"h8"})
        self.assertTrue(out.get("next"), out)                  # the chips of a one-object metric answer
        out, read, _ = call("ops_top_n", request="호스트 esx08 CPU 사용률 상위 5")
        self.assertNotIn("h8", read)                           # a ranking is still ops_top_n's own

    def test_a_ranking_over_a_period_and_two_names_stay_with_the_kind(self):
        for said in ("호스트 esx08 지난 7일 CPU 사용률 상위 5", "호스트 esx08 esx09 지난 7일 CPU 사용률 추이"):
            with self.subTest(said=said):
                self.assertNotIn("h8", call("ops_query", request=said)[1])

    def test_a_threshold_over_a_period_is_counted_for_that_object(self):
        out, read, _ = call("ops_query", request="호스트 esx08 CPU 사용률 90% 넘은 적 있어 지난 7일")
        self.assertEqual(read, ["h8"])
        self.assertTrue(text(out).startswith("esx08.rainbow.lab 90% 초과(over):"), text(out)[:60])

    def test_network_usage_is_called_by_its_name(self):
        out, read, _ = call("ops_query", request="esx08 지난 24시간 네트워크 사용량 추이")
        self.assertEqual(read, ["h8"])
        self.assertTrue(text(out).startswith("esx08.rainbow.lab 네트워크 사용량, 기간(period)"), text(out)[:80])
        self.assertNotIn("net/usage_average", text(out))


class TestAnMtuQuestionWithoutTheVmkernelWord(unittest.TestCase):
    """O-06"""

    def test_a_vmotion_mtu_sentence_is_handed_to_vcenter_on_every_tool(self):
        for said in ("vMotion MTU 보여줘", "esx08 vMotion MTU 보여줘", "ks-mgmt-cl01 vMotion MTU 확인해줘"):
            for tool in ("ops_query", "ops_get_metric", "ops_top_n"):
                with self.subTest(said=said, tool=tool):
                    out, read, _ = call(tool, request=said)
                    self.assertEqual((out.get("error"), out.get("topic"), out.get("other_tool")), ("not_available_yet", "vmkernel_mtu", "vcenter_query"))
                    self.assertEqual(read, [])

    def test_a_bare_mtu_sentence_says_operations_does_not_read_it_and_gives_the_sentence_vcenter_takes(self):
        for said, chip in (("esx08 MTU 보여줘", "esx08 VMkernel MTU 보여줘"), ("vSAN MTU 확인해줘", "vSAN VMkernel MTU 확인해줘"),
                           ("ks-mgmt-cl01 management MTU 보여줘", "ks-mgmt-cl01 management VMkernel MTU 보여줘"), ("MTU 보여줘", "VMkernel MTU 보여줘")):
            for tool in ("ops_query", "ops_get_metric", "ops_top_n"):
                with self.subTest(said=said, tool=tool):
                    out, read, _ = call(tool, request=said)
                    self.assertEqual((out.get("error"), out.get("topic")), ("not_available_yet", "mtu"), out)
                    # not a redirect: vCenter does not take this sentence. No `owner` either -- the gateway reads a
                    # not_available_yet that names an owner as a hand-over (handover.refused_for) and would send it on.
                    self.assertFalse({"other_tool", "redirect", "owner", "owned_by"} & set(out), out)
                    self.assertIn("읽지 않는 값", out["suggested_reply"])
                    self.assertEqual(out["next"], [chip])
                    self.assertTrue(alert_checks.asks_vmk_mtu(chip))    # the chip is one Operations hands over
                    self.assertEqual(read, [])                          # and never the host's CPU usage (ops_get_metric did)

    def test_what_is_not_an_mtu_read_stays(self):
        for said in ("MTU 가 뭐야", "MTU 란 무엇인가", "what is mtu", "MTU 관련 알림 있어?", "분산 스위치 MTU 보여줘", "esx08 MTU 9000 으로 변경해줘",
                     "MTU 설정 방법", "esx08 MTU 지난 7일 추이", "esx08 CPU 사용률", "NSX MTU 보여줘", "TEP MTU 확인해줘", "esx08 nsx MTU 보여줘"):
            with self.subTest(said=said):
                self.assertFalse(alert_checks.asks_mtu_alone(said))
                self.assertNotIn(call("ops_query", request=said)[0].get("topic"), ("mtu", "vmkernel_mtu"))
        # 대상이 있으면 "뭐야" 도 값을 묻는 말이다. / With a target "뭐야" asks for the value.
        self.assertTrue(alert_checks.asks_mtu_alone("esx08 MTU 뭐야"))
        self.assertTrue(alert_checks.asks_mtu_alone("MTU 뭐야", "esx08"))


class TestASentenceInTheMetricArgument(unittest.TestCase):
    """O-07"""

    def test_with_no_request_the_sentence_in_metric_is_read_as_the_question(self):
        out, _, _ = call("ops_get_metric", name="sc-fill01", metric="sc-fill01 알림 보여줘")
        self.assertNotEqual(out.get("error"), "no_metric", out)
        self.assertIn("알림", json.dumps(out, ensure_ascii=False))          # the alert route answered (here: its read failed)
        direct, _, _ = call("ops_query", request="sc-fill01 알림 보여줘", name="sc-fill01")
        self.assertEqual(out, direct)

    def test_a_metric_word_and_a_real_request_are_as_before(self):
        out, read, _ = call("ops_get_metric", name="esx08", metric="CPU 사용률", request="지난 24시간")
        self.assertEqual(read, ["h8"])
        out, _, _ = call("ops_get_metric", name="esx08", metric="가나다")
        self.assertEqual(out.get("error"), "no_metric")                    # one unknown word is still "no metric"
        out, _, _ = call("ops_get_metric", name="esx08", metric="가나다 라마바", request="지난 24시간")
        self.assertEqual(out.get("error"), "no_metric")                    # with a request the metric argument is a metric


class TestTheLatencyTrendChip(unittest.TestCase):
    """O-27"""

    def test_the_chip_reads_latency_with_or_without_the_kind_word(self):
        for said, rid in (("esx08.rainbow.lab 지난 7일 지연 추이", "h8"), ("esx08.rainbow.lab 호스트 지난 7일 지연 추이", "h8"),
                          ("esx08 지난 7일 지연 추이", "h8"), ("sc-fill01 지난 7일 지연 추이", "vsc"), ("ks-mgmt-cl01 지난 7일 지연 추이", "cl1")):
            with self.subTest(said=said):
                out, read, _ = call("ops_query", request=said)
                self.assertTrue(out.get("ok"), out)
                self.assertEqual(read, [rid])
                head = text(out).split("\n")[0]
                self.assertIn("디스크 지연", head)
                self.assertNotIn("CPU", head)                              # "esx" in the name used to call the host default

    def test_a_latency_of_unknown_kind_is_never_answered_with_cpu(self):
        # 규칙이 받지 않는 지연 문장은 호스트 기본값(CPU)으로 떨어지지 않는다 -- 모르면 모른다(QA R2-2).
        # A latency sentence the rule does not take never falls to the host default: unknown stays unknown.
        svc = S.lab_service(M.MetricLab())
        for said in ("esx08 지난 일주일 지연 추이", "esx08 한달 지연 추이", "esx08 지연 변화 추이", "esx08 작업 지연 추이", "esx08 호스트 큐 지연 추이"):
            with self.subTest(said=said):
                self.assertIsNone(svc._detect_stat_key(said))
                out, read, _ = call("ops_query", request=said)
                self.assertNotIn("CPU 사용률", text(out))
                self.assertEqual(read, [])

    def test_the_bare_word_is_still_no_metric(self):
        svc = S.lab_service(M.MetricLab())
        for said in ("sc-fill01 작업 지연", "배포가 지연되는 이유", "sc-fill01 지연"):
            with self.subTest(said=said):
                self.assertIsNone(svc._detect_stat_key(said))

    def test_a_qualified_latency_keeps_its_own_meaning(self):
        # 표에 "지연 추이" 를 넣었을 때 "읽기 지연 추이" 가 총 지연이 되고 "네트워크 지연 추이" 가 디스크 지연이 됐다(QA F2·F3).
        # In the word table "지연 추이" beat "읽기 지연 추이" (total latency) and made "네트워크 지연 추이" disk latency.
        svc = S.lab_service(M.MetricLab())
        read, write = (f"virtualDisk:Aggregate of all instances|total{rw}Latency_average" for rw in ("Read", "Write"))
        for said, key in (("esx08 읽기 지연 추이", read), ("esx08 지난 7일 쓰기 지연 추이", write), ("sc-fill01 디스크 읽기 지연 추이", read)):
            with self.subTest(said=said):
                self.assertEqual(svc._detect_stat_key(said), key)
        for said in ("esx08 네트워크 지연 추이", "sc-fill01 네트워크 지연 추이", "sc-fill01 작업 지연 추이", "sc-fill01 복제 지연 추이",
                     "sc-fill01 큐 지연 추세"):
            with self.subTest(said=said):
                self.assertFalse(svc._bare_latency_trend(said.lower()))
                out, read_ids, _ = call("ops_query", request=said)
                self.assertNotIn("디스크 지연", text(out))
        for said in ("지연 추이", "esx08 지연 추이", "esx08의 지연 추이", "esx08 지난 7일 지연 추이", "esx08.rainbow.lab 호스트 지연 추세",
                     "esx08 에서 지연 추이", "esx08에서 지연 추이", "esx08 호스트에서 지연 추이",
                     "sc-fill01 최근 24시간 지연 추이", "ks-mgmt-cl01 클러스터의 지연 추이"):
            with self.subTest(said=said):
                self.assertTrue(svc._bare_latency_trend(said.lower()))


class TestRelationsByTheShortHostName(unittest.TestCase):
    """O-31"""

    def test_the_short_name_finds_the_host_beside_its_vsan_disk(self):
        for said in ("esx08 VMkernel 관계 보여줘", "esx08 관계 보여줘", "esx08 에 연결된 객체 보여줘"):
            with self.subTest(said=said):
                out, _, _ = call("ops_query", request=said)
                self.assertTrue(out.get("ok"), out)
                self.assertTrue(out["reply"].startswith("esx08.rainbow.lab(호스트) 의 관계입니다"), out["reply"][:60])
                self.assertIn("'esx08' 은 esx08.rainbow.lab 으로 찾았습니다.", out["reply"])

    def test_a_short_name_of_two_main_objects_is_still_not_guessed(self):
        # 같은 첫 라벨의 호스트가 둘이면 고르지 않는다. / Two hosts under one first label: no pick.
        two = M.INVENTORY + [("h8b", "esx08.other.lab", "HostSystem", "VMWARE")]
        client = M.MetricLab()
        client.inventory = two
        out = S.run(S.lab_service(client).query("esx08 관계 보여줘"))
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertIn("이름이 비슷한 것", out["detail"])


class TestVsanLatencyWithANameArgument(unittest.TestCase):
    """O-32"""

    def test_the_cluster_name_leads_to_its_vsan_datastore(self):
        for tool, args in (("ops_get_metric", {"name": "ks-mgmt-cl01", "metric": "vSAN 지연 추이"}),
                           ("ops_query", {"name": "ks-mgmt-cl01", "request": "vSAN 지연 추이"}),
                           ("ops_get_metric", {"name": "ks-mgmt-cl01-ds-vsan01", "metric": "지연 추이"}),
                           ("ops_get_metric", {"name": "ks-mgmt-cl01-ds-vsan01", "metric": "ks-mgmt-cl01-ds-vsan01 지난 7일 지연 추이"}),
                           ("ops_query", {"name": "ks-mgmt-cl01-ds-vsan01", "request": "지난 7일 지연 추이"})):
            with self.subTest(tool=tool, **args):
                out, read, _ = call(tool, **args)
                self.assertTrue(out.get("ok"), out)
                self.assertEqual(set(read), {"vsc1"})                      # the parent vSAN Cluster, not the compute cluster
                self.assertTrue(text(out).startswith("ks-mgmt-cl01-ds-vsan01 (측정 대상(measured on): vSAN Cluster(ks-mgmt-cl01))"), text(out)[:90])

    def test_with_a_name_only_a_series_sentence_takes_this_route(self):
        # name + "vSAN 지연 알림 보여줘" 는 알림 길이다(QA R2-1). / With a name, an alert or status sentence keeps its route.
        for said in ("vSAN 지연 알림 보여줘", "vSAN 지연 관련 알림 있어?", "vSAN latency alerts", "vSAN 재동기화 지연 상태"):
            with self.subTest(said=said):
                out, read, _ = call("ops_query", request=said, name="ks-mgmt-cl01")
                self.assertNotIn("vsc1", read)
                self.assertNotIn("measured on", text(out))

    def test_the_datastores_own_name_in_any_case_is_taken(self):
        for name in ("ks-mgmt-cl01-ds-vsan01", "KS-MGMT-CL01-DS-VSAN01", "KS-MGMT-CL01"):
            with self.subTest(name=name):
                out, read, _ = call("ops_query", request="vSAN 지연 추이", name=name)
                self.assertEqual(set(read), {"vsc1"}, out)

    def test_a_name_with_no_vsan_datastore_keeps_the_named_route(self):
        # 부분 문자열로 고르지 않는다: "kr"·"esx08"·"ks-mgmt-cl0" 은 그 vSAN 데이터스토어의 이름도 클러스터도 아니다(QA F5).
        # Never by substring: none of these is that vSAN datastore's name or its cluster.
        for name in ("esx08", "kr", "vsan", "ks-mgmt-cl0", "ks-mgmt"):
            with self.subTest(name=name):
                out, read, _ = call("ops_get_metric", name=name, metric="vSAN 지연 추이")
                self.assertNotIn("vsc1", read)
                self.assertNotIn("ks-mgmt-cl01-ds-vsan01", text(out))

    def test_another_clusters_vsan_datastore_is_not_taken_for_this_one(self):
        # ks-mgmt-cl01 에 vSAN 데이터스토어가 없고 ks-mgmt-cl010-ds-vsan01 만 있을 때. / Only cl010 has one.
        inventory = [row for row in M.INVENTORY if row[0] != "dsc"] + [("dsx", "ks-mgmt-cl010-ds-vsan01", "Datastore", "VMWARE")]
        client = M.MetricLab()
        client.inventory = inventory
        out = S.run(S.lab_service(client).query("vSAN 지연 추이", name="ks-mgmt-cl01"))
        self.assertNotIn("cl010", text(out))
        # 하나로 정해지지 않으면 고르지 않는다. / Two that fit: no pick.
        client = M.MetricLab()
        client.inventory = M.INVENTORY + [("dsy", "ks-mgmt-cl01-vsan02", "Datastore", "VMWARE")]
        out = S.run(S.lab_service(client).query("vSAN 지연 추이", name="ks-mgmt-cl01"))
        self.assertNotIn("measured on", text(out))


if __name__ == "__main__":
    unittest.main()
