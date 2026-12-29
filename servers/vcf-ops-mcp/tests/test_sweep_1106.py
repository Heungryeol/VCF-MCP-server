"""개발자 B 의 11-06 버그 스윕(158, 모델 없이 371문장) 가운데 관리자가 11-07 에 고친 것.
The 11-06 bug sweep (dev B, 158): what the admin fixed on 11-07.

#337 "전원 켜진 VM 중 …" 이 no_match          #348 name 없는 한 대상 추이가 no route
#349 "가장 오래" 를 무시                        #350 "vSAN 상태" no route / 원시 JSON
#351 종류 목록이 원시 JSON + 영문 _note        #352 ops_get_metric 의 name 필수 오류
#353 없는 클러스터를 다른 클러스터로            #354 알림 이름 700자

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_sweep_1106
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import test_fix1026 as F                                             # noqa: E402  the lab-shaped fake
from product_mcp import paging, scope                                # noqa: E402
from product_mcp.config import Config                                # noqa: E402
from product_mcp.spec_index import ApiIndex                          # noqa: E402
from product_mcp.tools import ToolService, wire_len                  # noqa: E402

NOW = int(time.time() * 1000)
HOUR = 3_600_000
LONG = ("Notification event-NSX alarm node_user_account_http_status_locked: Node local user account with username "
        "svc-ks-sddc9-mgr-ks-nsx9-mg-0478 is temporarily locked for VCF Networking web access, due to 5 failed "
        "authentication attempts. " + "Refer KB to understand more details on lockout policy and its impact. " * 8)


class SweepFake(F.Fake):
    """F.Fake plus: a vSAN cluster with health, host/VM latest values, long-named week alerts, stats series."""

    def __init__(self, objects=None, week_alerts=False, **kw):
        super().__init__(objects, **kw)
        self.week_alerts = week_alerts

    def _rows(self, ids):
        rows = super()._rows(ids)
        for r in rows:
            r["resourceHealth"] = "RED" if r["resourceKey"]["resourceKindKey"] == "VirtualSANDCCluster" else "GREEN"
            r["resourceStatusStates"] = [{"resourceState": "STARTED"}]
        return rows

    async def send(self, prepared):
        url = str(prepared.url)
        path = url.split("?")[0]
        body = prepared.body
        if isinstance(body, (str, bytes)):
            body = json.loads(body)
        if prepared.method == "POST" and path.endswith("/alerts/query") and self.week_alerts:
            rows = [{"alertId": f"n{i}", "resourceId": "nsx1", "alertDefinitionName": LONG, "alertLevel": "WARNING",
                     "status": "CANCELED", "alertImpact": "HEALTH", "startTimeUTC": NOW - (i + 1) * HOUR}
                    for i in range(124)]
            rows += [{"alertId": f"c{i}", "resourceId": "h1", "alertDefinitionName": f"Kind {i} alert",
                      "alertLevel": "WARNING", "status": "ACTIVE", "alertImpact": "HEALTH",
                      "startTimeUTC": NOW - 2 * HOUR} for i in range(22)]
            return 200, {"alerts": rows}, {}
        if prepared.method == "GET" and "/resourcekinds/" in path and path.endswith("/statkeys"):
            return 200, {"resourceTypeAttributes": [{"key": "cpu|usage_average", "name": "CPU|Usage", "unit": "%"},
                                                    {"key": "summary|runtime|powerState", "name": "Power State", "unit": ""}]}, {}
        if prepared.method == "POST" and "/stats" in path and body and body.get("statKey"):
            key = body["statKey"][0]
            out = []
            for n, rid in enumerate(body.get("resourceId") or []):
                if "latest" in path:
                    out.append({"resourceId": rid, "stat-list": {"stat": [{"statKey": {"key": key}, "timestamps": [NOW],
                                                                          "data": [40.0 + n]}]}})
                else:
                    b, e = body.get("begin", NOW - 24 * HOUR), body.get("end", NOW)
                    ts = list(range(b + HOUR, e + 1, HOUR))
                    out.append({"resourceId": rid, "stat-list": {"stat": [{"statKey": {"key": key}, "timestamps": ts,
                                                                          "data": [40.0 + (j % 5) for j in range(len(ts))]}]}})
            return 200, {"values": out}, {}
        return await super().send(prepared)


OBJECTS = dict(F.OBJECTS, vsan1=("vSAN Cluster(ks-mgmt-cl01)", "VirtualSANDCCluster"), nsx1=("ks-nsx9-mgr-01", "NSXTManagementNode"),
               w1=("web-01", "VirtualMachine"), w2=("db-01", "VirtualMachine"), w3=("ks-ops", "VirtualMachine"))


def service(client=None, cap=2_800):
    index = ApiIndex()
    with open(F.SPEC_PATH, encoding="utf-8") as fh:
        index.add_spec(json.load(fh), "vcf-ops")
    return ToolService(Config(api_host="product", api_user="u", api_password="p", max_response_chars=cap),
                       index, client or SweepFake(OBJECTS))


def ask(q, name="", svc=None, **kw):
    paging.clear()
    return asyncio.run((svc or service()).query(request=q, name=name, **kw))


class TestPoweredOnIsNotAnotherSubject337(unittest.TestCase):
    def test_the_ranking_runs_with_the_power_word(self):
        for q in ("전원 켜진 VM 중 CPU 많이 쓰는 VM 3대", "전원 켜진 VM 중 CPU 사용률 높은 VM 3대", "전원이 켜진 VM 중 CPU 많이 쓰는 VM 3대"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertTrue(out.get("ok"), out)
                self.assertIn("VM CPU 사용률 현재(current) 상위 3개", out["reply"])

    def test_power_state_and_off_are_still_another_subject(self):
        svc = service()
        for q in ("VM 전원 상태 알려줘", "전원 꺼진 VM 중 CPU 많이 쓰는 VM", "VM 중 CPU 많이 쓰는 VM 전원 끄기"):
            with self.subTest(q=q):
                self.assertTrue(svc._OTHER_SUBJECT.search(q.lower()), q)


class TestASentenceNameReachesTheMetricPath348(unittest.TestCase):
    def test_one_object_series_without_a_name_argument(self):
        for q in ("esx08 CPU 사용률 추이 보여줘", "esx08.rainbow.lab 의 지난 24시간 CPU 사용률 추이 알려줘",
                  "web-01 의 지난 7일 CPU 사용률 추이는?"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(out["used"].get("op_id"), "get_suite_api_api_resources_id_stats", out)
                self.assertNotIn("no route", str(out.get("suggested_reply", "")))

    def test_rankings_lists_and_two_names_keep_their_routes(self):
        svc = service()
        for q in ("CPU 사용률 높은 호스트 3대 지난 7일", "esx08 esx09 CPU 사용률 추이", "esx08 알림 지난 7일",
                  "호스트별 CPU 사용률 추이", "클러스터 전체 CPU 사용률 추이"):
            with self.subTest(q=q):
                self.assertEqual(svc._sentence_object(q), "", q)


class TestOldestOpenFirst349(unittest.TestCase):
    def test_oldest_first_across_levels(self):
        out = ask("가장 오래 열려 있는 경보 5개는?")
        self.assertIn("가장 오래 열린", out["reply"])
        self.assertEqual(out["used"].get("order"), "oldest first")
        starts = F.alert_cells(out["reply"], "시작(Start)")
        self.assertEqual(starts, sorted(starts))
        self.assertLessEqual(len(starts), 5)
        self.assertIn("열린 기간(Open for)", out["reply"])
        # 가장 오래된 것은 CRITICAL 이 아닐 수 있다 -- 단계와 무관하게 첫 행이 가장 이른 시작이다.
        levels = F.alert_cells(out["reply"], "심각도")
        self.assertTrue(len(set(levels)) > 1 or len(levels) == 1, levels)

    def test_the_plain_list_is_still_tiered(self):
        self.assertIn("CRITICAL", ask("진행 중인 알림 보여줘")["reply"].splitlines()[0])


class TestVsanState350(unittest.TestCase):
    def test_vsan_state_is_the_vsan_cluster_table_with_health(self):
        for q in ("vSAN 상태", "vSAN 상태 보여줘", "vSAN 클러스터 상태 보여줘", "vsan 클러스터의 상태는?"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertTrue(out.get("ok"), out)
                self.assertTrue(out["reply"].startswith("vSAN 클러스터 1개 -- 건강(Health) RED 1"), out["reply"])
                self.assertIn("| 건강(Health) |", out["reply"])
                self.assertEqual(out["used"]["resourceKind"], "VirtualSANDCCluster")

    def test_the_state_table_also_comes_with_the_cluster_as_name(self):
        # 모델이 클러스터 이름을 name 으로 넘기면 이름 경로로 떨어져 deployment/node/status 원시 JSON(ONLINE)이 나갔다 --
        # 실제 vSAN Cluster 는 RED(#387, 158 11-09).
        # With the cluster passed as `name` the sentence fell to the named path: raw node status "ONLINE" while vSAN was RED (#387).
        for nm in ("ks-mgmt-cl01", "vSAN Cluster(ks-mgmt-cl01)"):
            with self.subTest(name=nm):
                out = ask("vSAN 클러스터 상태 보여줘", name=nm)
                self.assertTrue(out.get("ok"), out)
                self.assertTrue(out["reply"].startswith("vSAN 클러스터 1개 -- 건강(Health) RED 1"), out)
                self.assertNotIn("deployment", json.dumps(out.get("used", {})), out)

    def test_usage_only_answers_keep_their_head_line(self):
        out = ask("vSAN 클러스터별 사용률과 Resync 진행 상황을 보여줘")
        self.assertTrue(out["reply"].startswith("vSAN 클러스터 1개, Resync"), out["reply"])
        self.assertNotIn("건강(Health)", out["reply"])

    def test_why_red_and_health_check_are_not_the_state_table(self):
        svc = service()
        for q in ("vSAN 상태가 빨간 이유", "vSAN 헬스 체크 결과", "vSAN 디스크 상태"):
            with self.subTest(q=q):
                self.assertFalse(svc._asks_vsan_usage_or_resync(q), q)


class TestKindListIsAPlainTable351(unittest.TestCase):
    def test_vm_list_is_a_head_line_and_a_table(self):
        out = ask("가상 머신 목록")
        self.assertTrue(out["reply"].startswith("VM "), out)
        self.assertIn("| 이름(Name) | 건강(Health) | 상태(State) |", out["reply"])
        self.assertNotIn("_note", json.dumps(out))
        self.assertNotIn("Tell the user", json.dumps(out))
        self.assertNotIn("showing", json.dumps(out.get("used")))
        head = out["reply"].splitlines()[0]
        n_rows = len([ln for ln in out["reply"].splitlines() if ln.startswith("| ") and "---" not in ln]) - 1
        self.assertIn(f"{n_rows}개 표시", head)

    def test_the_rest_is_paged_and_the_count_is_one_number(self):
        objects = dict(OBJECTS, **{f"x{i}": (f"vm-{i:03d}", "VirtualMachine") for i in range(40)})
        out = ask("가상 머신 목록", svc=service(SweepFake(objects), cap=1200))
        self.assertLessEqual(wire_len(out), 1200)
        head = out["reply"].splitlines()[0]
        self.assertIn("'나머지 보여줘' 로", head)
        shown = int(head.split("중 ")[1].split("개")[0])
        self.assertEqual(shown, len([ln for ln in out["reply"].splitlines() if ln.startswith("| ") and "---" not in ln]) - 1)
        svc = service(SweepFake(objects), cap=1200)
        first = ask("가상 머신 목록", svc=svc)
        nxt = asyncio.run(svc.query(request="나머지 보여줘", name=""))
        self.assertIn("이어서", nxt["reply"].splitlines()[0])
        self.assertNotIn(first["reply"].splitlines()[-1], nxt["reply"])

    def test_questions_that_merely_land_on_the_list_keep_the_raw_path(self):
        for q in ("ESX 호스트를 클러스터에 추가하려면?", "VM들이 어느 호스트에 몇 대씩 올라가 있는지 보여줘",
                  "ESXi 호스트 목록이랑 연결 상태 보여줘"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertNotIn("이름 순.", str(out.get("reply", "")), q)


class TestGetMetricWithoutAName352(unittest.TestCase):
    def _tool(self):
        fns = {}

        class KeepFns:
            def __init__(self, *a, **k):
                pass

            def tool(self, name=None, description=None, **_):
                def wrap(fn):
                    fns[name or fn.__name__] = fn
                    return fn
                return wrap
        mod = types.ModuleType("fastmcp")
        mod.FastMCP = KeepFns
        # The real module goes back: popped, a later test's build_server imported a second fastmcp beside the Client already
        # loaded, and every call failed with "Invalid request parameters" (test_v11_ops_1224 in the whole run, 159 12-24).
        real = sys.modules.get("fastmcp")
        sys.modules["fastmcp"] = mod
        try:
            from product_mcp import server
            index = ApiIndex()
            with open(F.SPEC_PATH, encoding="utf-8") as fh:
                index.add_spec(json.load(fh), "vcf-ops")
            server.build_server(Config(api_host="ops", api_user="u", api_password="p", lean_tools=True), index,
                                SweepFake(OBJECTS))
        finally:
            sys.modules.pop("fastmcp", None)
            if real is not None:
                sys.modules["fastmcp"] = real
        return fns["ops_get_metric"]

    def test_name_is_optional_and_the_sentence_is_read(self):
        tool = self._tool()
        import inspect
        self.assertEqual(inspect.signature(tool).parameters["name"].default, "")
        out = asyncio.run(tool(request="esx08.rainbow.lab 의 지난 24시간 CPU 사용률 추이 알려줘"))
        self.assertEqual(out["used"].get("op_id"), "get_suite_api_api_resources_id_stats", out)


class TestAnUnknownClusterIsZeroMatch353(unittest.TestCase):
    def test_runway_headroom_and_fit(self):
        for q in ("현재 증가 추세라면 Prod 클러스터 메모리는 언제 부족해져?", "Prod 클러스터 남은 용량 얼마나 돼?",
                  "Prod 클러스터에 VM 몇 대 더 올릴 수 있어?"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(out.get("error"), "not_found", out)
                self.assertIn("'Prod' 이름의 클러스터 0개(0 match)", out["detail"])
                self.assertIn("ks-mgmt-cl01", out["detail"])
                self.assertNotIn("일 후", out["detail"])

    def test_the_name_argument_too(self):
        out = ask("현재 증가 추세라면 Prod 클러스터 메모리는 언제 부족해져?", name="Prod")
        self.assertEqual(out.get("error"), "not_found", out)

    def test_a_product_word_before_cluster_is_not_a_name(self):
        for q in ("VCF 클러스터 남은 용량 얼마나 돼?", "클러스터별 남은 용량 얼마나 돼?"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertTrue(out.get("ok"), out)
                self.assertIn("ks-mgmt-cl01 남은 용량", out["reply"])


class TestLongAlertNamesAreClipped354(unittest.TestCase):
    def test_the_week_summary_fits_the_cap_and_shows_many_kinds(self):
        out = ask("이번 주 가장 자주 발생한 경보 종류는?", svc=service(SweepFake(OBJECTS, week_alerts=True), cap=1500))
        self.assertTrue(out.get("ok"), out)
        self.assertLessEqual(wire_len(out), 1500)
        self.assertNotIn(LONG, out["reply"])
        self.assertIn("node_user_account_http_status_locked …", out["reply"])
        self.assertIn("124건입니다(most frequent)", out["reply"])
        kinds = [ln for ln in out["reply"].splitlines() if ln.startswith("| ") and "---" not in ln][1:]
        self.assertGreaterEqual(len(kinds), 5)

    def test_short_names_are_untouched(self):
        self.assertEqual(ToolService._alert_label("Host has lost connection to vCenter Server"),
                         "Host has lost connection to vCenter Server")
        self.assertTrue(ToolService._alert_label("x" * 300).endswith("…"))


if __name__ == "__main__":
    unittest.main()


class TestApiTermsNameNoOwner344(unittest.TestCase):
    def test_statkey_list_is_answered_here_without_a_handover_owner(self):
        for q in ("statKey 목록 알려줘", "resourceKind 종류 알려줘", "adapterKind 가 뭐야"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(out.get("error"), "not_available_yet", out)
                self.assertEqual(out.get("topic"), "api_reference")
                self.assertNotIn("owner", out)
                self.assertIn("Suite API", out["suggested_reply"])

    def test_other_term_questions_still_go_to_the_documents(self):
        out = ask("IMMEDIATE 와 CRITICAL 차이 알려줘")
        self.assertEqual(out.get("topic"), "documentation", out)


class TestQaFollowups1107(unittest.TestCase):
    """관리자 QA(11-07, admin-qa) 지적: F1 범위 추이 회귀, F2 목록 행의 긴 이름, F3 건강 조건 목록, F4 기간 없는 ops_get_metric."""

    def test_f1_scope_sentences_keep_the_scope_path(self):
        svc = service()
        for q in ("ks-mgmt-cl01 의 VM CPU 사용률 추이", "ks-mgmt-cl01 클러스터의 호스트 CPU 사용률 추이",
                  "esx08 에 올라간 VM CPU 사용률 지난 7일 추이", "esx08 호스트의 VM 들 CPU 사용률 추이",
                  "ks-mgmt-cl01 데이터스토어 사용률 지난 7일 추이", "esx08 의 VM CPU 사용률 지난 7일 변화"):
            with self.subTest(q=q):
                self.assertEqual(svc._sentence_object(q), "", q)
        self.assertEqual(svc._sentence_object("esx08 호스트 CPU 사용률 추이"), "esx08")

    def test_f2_list_rows_clip_long_names_too(self):
        objects = dict(OBJECTS)
        fake = SweepFake(objects, week_alerts=True)
        out = ask("가장 오래 열려 있는 경보 5개는?", svc=service(fake, cap=2800))
        self.assertNotIn(LONG, out["reply"])
        out = ask("진행 중인 알림 보여줘", svc=service(fake, cap=2800))
        self.assertNotIn(LONG, out["reply"])

    def test_f3_a_health_filtered_list_is_not_the_tidy_whole_table(self):
        for q in ("호스트 목록 상태 RED 인 것만", "건강 상태 안 좋은 VM 목록"):
            with self.subTest(q=q):
                self.assertNotIn("이름 순.", str(ask(q).get("reply", "")), q)

    def test_f4_get_metric_without_a_name_or_a_period(self):
        tool = TestGetMetricWithoutAName352()._tool()
        out = asyncio.run(tool(request="esx08 CPU 사용률 알려줘"))
        self.assertEqual(out["used"].get("op_id"), "get_suite_api_api_resources_id_stats", out)
        out = asyncio.run(tool(request="esx08 메모리 사용률 추이", metric="mem|usage_average"))
        self.assertEqual(out["used"].get("op_id"), "get_suite_api_api_resources_id_stats", out)


class TestAReview368(unittest.TestCase):
    """A 리뷰(#368): 대체 키 순서, 기능 낱말 클러스터, swapout 은 접지 않음."""

    def test_an_alternate_that_arrives_first_does_not_mix_into_the_primary(self):
        from product_mcp import slowdown
        class Svc:
            async def invoke_api(self, op, body=None, budget=0):
                stat = [{"statKey": {"key": "virtualDisk:Aggregate of all instances|totalReadLatency_average"},
                         "timestamps": [1000, 2000], "data": [1.0, 1.0]},
                        {"statKey": {"key": "virtualDisk|totalReadLatency_average"}, "timestamps": [1000, 2000], "data": [9.0, 9.0]}]
                return {"data": {"values": [{"resourceId": "v1", "stat-list": {"stat": stat}}]}}
        got = asyncio.run(slowdown._series(Svc(), "v1", slowdown.VM_KEYS, 0, 10, 1))
        self.assertEqual(got["virtualDisk|totalReadLatency_average"], [(1000, 9.0), (2000, 9.0)])

    def test_an_alternate_alone_fills_the_primary(self):
        from product_mcp import slowdown
        class Svc:
            async def invoke_api(self, op, body=None, budget=0):
                stat = [{"statKey": {"key": "storage|totalReadLatency_average"}, "timestamps": [1000], "data": [2.0]},
                        {"statKey": {"key": "virtualDisk:Aggregate of all instances|totalReadLatency_average"}, "timestamps": [1000], "data": [1.0]}]
                return {"data": {"values": [{"resourceId": "v1", "stat-list": {"stat": stat}}]}}
        got = asyncio.run(slowdown._series(Svc(), "v1", slowdown.VM_KEYS, 0, 10, 1))
        # 대체끼리는 먼저 온 것(storage|… 가 먼저). / Among alternates the first one wins (storage|… came first).
        self.assertEqual(got["virtualDisk|totalReadLatency_average"], [(1000, 2.0)])
        self.assertNotIn("mem|swapused_average", slowdown.ALT_KEYS)

    def test_a_feature_word_before_cluster_is_the_whole_fleet(self):
        for q in ("HA 클러스터 메모리 언제 부족해져?", "VKS 클러스터 CPU 남은 용량"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertTrue(out.get("ok"), out)
                self.assertIn("ks-mgmt-cl01", out["reply"])
        self.assertEqual(ask("Prod 클러스터 메모리는 언제 부족해져?").get("error"), "not_found")


class TestCombinedQa1107(unittest.TestCase):
    """합친 트리 QA(admin-qa 11-07 저녁): oldest 가 부른 단계를 버림(F-1), 모르는 statKey 가 CPU 로(F-3)."""

    def test_oldest_keeps_the_named_level(self):
        out = ask("WARNING 중 가장 오래 열린 알림 2개")
        head = out["reply"].splitlines()[0]
        self.assertIn("심각도 WARNING 만", head, head)
        self.assertTrue(all(lv == "WARNING" for lv in F.alert_cells(out["reply"], "심각도")), out["reply"])
        out = ask("가장 오래 열려 있는 경보 5개는?")
        self.assertIn("단계와 무관하게", out["reply"].splitlines()[0])

    def test_an_unknown_statkey_without_a_name_is_refused_not_cpu(self):
        tool = TestGetMetricWithoutAName352()._tool()
        out = asyncio.run(tool(request="esx08 추이", metric="disk|usage_average"))
        self.assertEqual(out.get("error"), "not_available_yet", out)
        self.assertIn("disk|usage_average", out["detail"])
        out = asyncio.run(tool(request="esx08 추이", metric="mem|usage_average"))
        self.assertEqual(out["used"].get("op_id"), "get_suite_api_api_resources_id_stats", out)


class TestOldestNamedLevelA371(unittest.TestCase):
    """A 리뷰(#371): 0건인 단계는 목록 쪽의 정직한 "0건", 읽지 않은 단계는 라벨에 적지 않는다."""

    def test_a_named_level_with_no_rows_falls_to_the_list_answer(self):
        out = ask("INFORMATION 중 가장 오래 열린 알림")
        self.assertNotIn("oldest first", out["reply"])
        self.assertIn("INFORMATION 0건", out["reply"].splitlines()[0])

    def test_the_label_names_only_the_level_the_body_fetched(self):
        out = ask("WARNING 이나 CRITICAL 중 가장 오래 열린 알림 3개")
        head = out["reply"].splitlines()[0]
        self.assertIn("oldest first", head)
        self.assertNotIn("WARNING", head, head)
        self.assertIn("CRITICAL 만", head)


class TestGetMetricAppendsThePeriodOnlyToOneObjectSentences386(unittest.TestCase):
    """#386 (158, 11-09): name 없는 ops_get_metric 이 문장 끝에 " 지난 24시간 추이" 를 무조건 붙였다. "나머지 보여줘" 는
    이어보기 판정을 못 넘어 no route, "esx08 알림 있어?" 는 기간 조건이 붙어 진행 중 필터가 꺼진 24시간 전체 목록,
    "CPU 많이 쓰는 VM 3대" 는 순위가 아니라 추이표가 되었다. 한 대상 지표 문장일 때만 붙인다."""

    def setUp(self):
        paging.clear()
        self.tool = TestGetMetricWithoutAName352()._tool()

    def test_the_rest_sentence_still_reaches_the_paging_path(self):
        out = asyncio.run(self.tool(request="나머지 보여줘"))
        text = json.dumps(out, ensure_ascii=False)
        self.assertNotIn("no route", text, out)
        self.assertIn("no list to continue", text, out)

    def test_an_alert_sentence_keeps_active_only(self):
        out = asyncio.run(self.tool(request="esx08 알림 있어?"))
        text = json.dumps(out, ensure_ascii=False)
        # #391 M12 뒤로는 esx08 의 알림만(대상 요약, activeOnly) -- 기간이 덧붙어 해소 알림이 섞이지 않는 것이 요점.
        # Since #391 M12 the answer is esx08's own alerts (activeOnly); the point is still that no period gets appended.
        self.assertTrue("진행 중(ACTIVE)" in text or "대상(object) 'esx08'" in text, out)
        self.assertNotIn("해소된 알림 포함", text, out)

    def test_a_ranking_sentence_stays_a_ranking(self):
        out = asyncio.run(self.tool(request="CPU 많이 쓰는 VM 3대"))
        reply = str(out.get("reply", ""))
        self.assertIn("상위 3개", reply, out)
        # 추이표("평균(avg) … 기간(period)")가 아니라 현재값 순위여야 한다 -- 칩(next)에는 추이 제안이 있어도 된다.
        # A current-value ranking, not a trend table; the chips may still offer a trend.
        self.assertNotIn("지난 24시간", reply, out)
        self.assertEqual(out["used"].get("op_id"), "post_suite_api_api_resources_stats_latest_query", out)

    def test_a_one_object_sentence_without_a_period_still_gets_24_hours(self):
        out = asyncio.run(self.tool(request="esx08 CPU 사용률 알려줘"))
        self.assertEqual(out["used"].get("op_id"), "get_suite_api_api_resources_id_stats", out)


class TestANameConditionIsAppliedOrSaid390(unittest.TestCase):
    """#390 (158·159, 11-09): "이름에 db 가 들어가는 VM CPU 사용률 상위 5개" 가 전체 VM 상위 5, "db 로 시작하는 VM 목록" 이
    VM 전체 목록 -- 걸러 달라는 말이 답 어디에도 없었다. 이름으로 거르고 첫 줄에 적으며, 맞는 이름이 없으면 0 match 다.
    A name condition was silently dropped from the ranking and the list (#390): filter, say so, 0 match when none fit."""

    def setUp(self):
        paging.clear()

    def test_the_ranking_keeps_only_matching_names_and_says_the_condition(self):
        out = ask("이름에 db 가 들어가는 VM CPU 사용률 상위 5개")
        reply = out["reply"]
        self.assertIn("이름에 'db' 포함(name contains)", reply.split("\n", 1)[0], reply)
        self.assertIn("| db-01 |", reply)
        self.assertNotIn("| ks-ops |", reply)
        self.assertNotIn("| web-01 |", reply)

    def test_the_list_keeps_only_matching_names_and_says_the_condition(self):
        out = ask("db 로 시작하는 VM 목록")
        reply = out["reply"]
        self.assertTrue(reply.startswith("VM 1개 중 1개 표시"), reply)
        self.assertIn("조건(Filter): 이름이 'db' 로 시작(name starts with)", reply)
        self.assertIn("| db-01 |", reply)
        self.assertNotIn("| web-01 |", reply)

    def test_nothing_matching_is_zero_match_not_the_whole_fleet(self):
        for q in ("이름에 oracle 이 들어가는 VM CPU 사용률 상위 5개", "oracle 로 시작하는 VM 목록"):
            with self.subTest(q=q):
                reply = ask(q)["reply"]
                self.assertIn("0개입니다(0 match", reply)
                self.assertNotIn("| ks-ops |", reply)

    def test_a_name_like_condition_word_is_not_a_scope(self):
        # "ks-nsx 로 시작하는 VM 목록" 이 원시 JSON 으로, 순위는 "'ks-o' 범위를 찾지 못해 전체" 로 갔다(158, A 리뷰 뒤).
        # A name-like condition word was taken for a scope name (158, after A's review).
        reply = ask("ks-ops 로 시작하는 VM 목록")["reply"]
        self.assertTrue(reply.startswith("VM 1개 중 1개 표시"), reply)
        self.assertIn("| ks-ops |", reply)
        reply = ask("ks-o 로 시작하는 VM CPU 사용률 상위 3개")["reply"]
        self.assertTrue(reply.startswith("이름이 'ks-o' 로 시작(name starts with) VM 1개 중"), reply)
        self.assertNotIn("범위를 찾지 못해", reply)

    def test_sentences_without_a_condition_are_untouched(self):
        for q in ("VM CPU 사용률 상위 3개", "가상 머신 목록", "db-01 CPU 사용률 추이"):
            with self.subTest(q=q):
                self.assertIsNone(scope.name_filter(q), q)


class TestNameConditionOnTheCatalogAndVsanName399(unittest.TestCase):
    """A 리뷰(PR #399): P2 1 — "이름에 zzz 가 들어가는 호스트 CPU 상위 3개"(사용률 낱말 없음)는 카탈로그 표로 가서 이름 조건이
    사라졌다; P2 2 — vSAN 판정이 앞으로 가면서 vSAN 클러스터가 아닌 name 이 말없이 버려졌다.
    A's review on #399: the catalog path dropped the name condition (P2 1); a non-vSAN `name` was dropped silently (P2 2)."""

    def test_the_catalog_table_applies_the_name_condition(self):
        reply = ask("이름에 esx08 가 들어가는 호스트 CPU 상위 3개")["reply"]
        self.assertTrue(reply.startswith("호스트 1개의 CPU Usage (%)입니다. 조건(Filter): 이름에 'esx08' 포함"), reply)
        self.assertIn("| esx08.rainbow.lab |", reply)
        self.assertNotIn("| esx09.rainbow.lab |", reply)

    def test_nothing_matching_in_the_catalog_is_zero_match(self):
        reply = ask("이름에 zzz 가 들어가는 호스트 CPU 상위 3개")["reply"]
        self.assertIn("0개입니다(0 match, 있는 3개 중)", reply)
        self.assertNotIn("| esx08.rainbow.lab |", reply)

    def test_a_non_vsan_name_is_said_not_applied(self):
        out = ask("esx08 vSAN 사용률", name="esx08")
        self.assertTrue(out["reply"].startswith("name 'esx08' 은 vSAN 클러스터 이름과 맞지 않아 적용하지 않음"), out)
        self.assertIn("vSAN 클러스터 1개", out["reply"])
        # 맞는 이름이면 그 줄이 없다 / a matching name gets no such line
        self.assertFalse(ask("vSAN 클러스터 상태 보여줘", name="ks-mgmt-cl01")["reply"].startswith("name "))
