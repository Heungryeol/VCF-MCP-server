"""customer questions, 2026-11-02 (docs/fleet-sweeps-20261102.md H, I, J, K): the
load balancer configuration, the node users' password policy, the host switch
mode (NSX on DVPG) and the nodes' OS/kernel version. Which sentences reach
each route, what the table and headline say, what a refused read does, and
that no password value and no guessed Ubuntu version ever leave the server.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_sweep_routes
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp.routes import (auth_policy_headline, host_switch_rows, lb_rows, match_route,   # noqa: E402
                            node_os_row, node_user_row)
from nsx_mcp.query import NsxQuery                         # noqa: E402
from nsx_mcp.shape import wire_len                        # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=15, **kw)))


def refusing(suffixes):
    """A FakeNsx.send that answers 403 for paths ending in any of `suffixes`."""
    real = demo_dryrun.FakeNsx.send

    async def send(this, prepared):
        path = prepared.url.split("?")[0]
        if any(path.endswith(s) for s in suffixes):
            return 403, {"error_code": 403, "error_message": "Forbidden"}, {}
        return await real(this, prepared)
    return real, send


class TestWhichSentences(unittest.TestCase):

    def test_the_sweep_sentences_reach_their_routes(self):
        for q, key in (("LB 구성 보여줘", "lb_config"), ("로드밸런서 가상 서버 목록", "lb_config"),
                       ("LB 풀이랑 모니터 설정 추출", "lb_config"), ("virtual server 목록", "lb_config"),
                       ("lb pool 멤버", "lb_config"), ("NSX 로드 밸런서 설정 정보 추출해줘", "lb_config"),
                       ("admin 계정 비밀번호 정책", "node_password_policy"),
                       ("NSX 비밀번호 복잡성 정책", "node_password_policy"),
                       ("audit 계정 비밀번호 만료 주기", "node_password_policy"),
                       ("NSX 비밀번호 변경 주기 설정 보여줘", "node_password_policy"),
                       ("NSX admin password policy", "node_password_policy"), ("root 계정 비밀번호 만료 주기", "node_password_policy"),
                       ("LB API 설정 정보 추출", "lb_config"), ("로드밸런서 상태", "lb_config"),
                       ("엣지 노드 OS 버전", "node_os"),
                       ("NSX on DVPG 활성화 돼 있어?", "host_switch_mode"), ("호스트 스위치 모드 보여줘", "host_switch_mode"),
                       ("security only 모드 상태", "host_switch_mode"), ("DVPG 보안 모드 적용 여부", "host_switch_mode"),
                       ("NSX 노드 OS 버전", "node_os"), ("NSX 매니저 커널 버전", "node_os"),
                       ("업그레이드 전 현재 NSX 버전이랑 OS 확인", "node_os"), ("NSX manager kernel version", "node_os")):
            with self.subTest(q=q):
                route = match_route(q)
                self.assertIsNotNone(route, q)
                self.assertEqual(route.key, key, q)

    def test_the_older_routes_keep_their_sentences(self):
        # "노드", "버전", "구성" alone must not be pulled to the new routes.
        for q, key in (("NSX 버전 알려줘", "cluster_status"), ("NSX 매니저 클러스터 상태 알려줘", "cluster_status"),
                       ("트랜스포트 노드 상태 보여줘", "transport_nodes"), ("엣지 노드 상태 알려줘", "transport_nodes"),
                       ("edge-cluster-01 엣지 클러스터 구성", "edge_cluster_members"),
                       ("NSX 라이선스 알려줘", "licenses"), ("세그먼트 목록 보여줘", "segments"),
                       ("app-3tier 정책의 규칙 보여줘", "security_rules"), ("열린 알람 보여줘", "alarms")):
            with self.subTest(q=q):
                self.assertEqual(getattr(match_route(q), "key", None), key, q)

    def test_how_to_symptom_and_other_products_stay_out(self):
        for q in ("비밀번호 변경 방법", "admin 비밀번호 설정 방법 알려줘", "admin 비밀번호가 잠겼어",
                  "NSX on DVPG 적용하려면 어떤 절차야?", "NSX on DVPG 전환 가이드", "NSX 4.2.2 업그레이드 방법",
                  "Avi LB VIP 경로가 T1 에서 분리한 뒤에도 T0 에서 안 빠져", "LB 가 왜 안 돼?",
                  "vmkernel.log 경로", "게스트 OS 버전 보여줘", "vCenter 비밀번호 정책", "분산 스위치 목록 보여줘",
                  "SCP ingress LB bypass 설정",
                  # VCF Operations' password management, not the NSX node users (sweep QA):
                  "비밀번호 만료 임박 계정", "SDDC Manager 비밀번호 정책", "관리 계정 비밀번호 정책",
                  "비밀번호 변경 주기 설정 보여줘"):
            with self.subTest(q=q):
                self.assertNotIn(getattr(match_route(q), "key", None),
                                 ("lb_config", "node_password_policy", "host_switch_mode", "node_os"), q)


    def test_knowledge_questions_with_an_error_word_are_not_the_alarm_list(self):
        # Three customer sentences came back as the CPU alarms or "'NSX-V' 이름의 알람 없음" (sweep QA).
        # With no route they reach the documents' strong-match gate, else no_match -- never an alarm
        # table. (kb.py is one file shared with vcenter-mcp, so its document words are not widened here.)
        svc = demo_dryrun.build(2800)
        for q in ("SCP V1 NSX LB에서 비정상 트래픽을 백엔드 웹 서버로 우회(Bypass)하는 기능 지원 여부",
                  "CSAP 인증 모의침투 취약점 대응을 위해 특정 경로 리다이렉션 및 에러 페이지 변경 가능 여부",
                  "NSX-V에서 인증서 체인 순서 오류로 LB가 다운된 사례 관련, NSX-T는 이를 검증하는지 확인"):
            with self.subTest(q=q):
                self.assertIsNone(match_route(q), q)
                self.assertEqual(ask(svc, q).get("error"), "no_match")   # no document here: not an alarm table
        self.assertEqual(match_route("SDDC Manager 비밀번호 정책"), None)
        for q in ("지금 NSX 에 에러가있어?", "NSX 에 오류 난 거 있어?", "NSX 장애 있어?"):
            self.assertEqual(match_route(q).key, "alarms", q)


class TestLbConfig(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(2800)

    def test_rows_join_the_pool_by_path(self):
        rows = lb_rows(demo_dryrun.LB_VSERVERS, demo_dryrun.LB_POOLS)
        self.assertEqual(rows[0]["vip"], "10.10.0.100:443")
        self.assertEqual(rows[0]["pool"], "pool-web (멤버 2, ROUND_ROBIN)")
        self.assertEqual(rows[0]["monitor"], "default-https-lb-monitor")
        self.assertEqual((rows[0]["profile"], rows[0]["lb_service"]), ("default-http-lb-app-profile", "lb-prod"))
        self.assertEqual(rows[1]["pool"], "pool-api (멤버 그룹, LEAST_CONNECTION)")     # a group pool is not "0 members"
        self.assertEqual(rows[1]["enabled(설정)"], "아니오")
        # A pool the list does not hold: its name, no count made up.
        alone = lb_rows([{"display_name": "vs-x", "pool_path": "/infra/lb-pools/pool-gone", "ip_address": "1.1.1.1"}], [])
        self.assertEqual((alone[0]["pool"], alone[0]["monitor"], alone[0]["vip"], alone[0]["enabled(설정)"]), ("pool-gone", "", "1.1.1.1", ""))

    def test_table_and_headline(self):
        out = ask(self.svc, "LB 구성 보여줘")
        self.assertEqual(out["used"]["query"], "lb_config")
        self.assertTrue(out["headline"].startswith("LB 가상 서버 2개(enabled 설정 예 1, 아니오 1) · enabled 는 설정값, 런타임 UP/DOWN 은 "
                                                   "\"LB 상태\" 로 물으면 따로 읽음 · 풀 3개(가상 서버에 안 붙은 풀 1: pool-idle)"),
                        out["headline"])
        self.assertIn("| vs-web | 10.10.0.100:443 | 예 | pool-web (멤버 2, ROUND_ROBIN) | default-https-lb-monitor |", out["data"]["table"])
        self.assertIn("enabled(설정)", out["data"]["columns"])      # the admin flag, named as such (sweep QA)
        self.assertNotIn("status", out["data"]["columns"])          # runtime status only when asked
        self.assertNotIn("members", out["data"]["columns"])
        self.assertNotIn("활성", out["headline"])

    def test_status_is_read_from_the_lb_service_when_asked(self):
        out = ask(self.svc, "로드밸런서 상태")
        self.assertIn("런타임 상태(detailed-status): UP 1, DISABLED 1", out["headline"])
        self.assertIn("| vs-web | 10.10.0.100:443 | 예 | UP |", out["data"]["table"])
        self.assertIn("| vs-api | 10.10.0.101:8443,8444 | 아니오 | DISABLED |", out["data"]["table"])
        real, send = refusing(("/detailed-status",))
        demo_dryrun.FakeNsx.send = send
        try:
            out = ask(demo_dryrun.build(2800), "LB 상태 보여줘")
        finally:
            demo_dryrun.FakeNsx.send = real
        self.assertIn("상태를 읽지 못한 LB 서비스: lb-prod", out["headline"])
        self.assertIn("| vs-web | 10.10.0.100:443 | 예 |  |", out["data"]["table"])
        self.assertIn("3.1.2", out["note"])

    def test_members_are_a_row_each_and_only_when_asked(self):
        # As the last column of the virtual-server table they were the first thing shed (159 lab, 2026-11-19: a
        # 100-virtual-server answer kept 3 columns of 15 rows and `_dropped` named members).
        out = ask(self.svc, "lb pool 멤버")
        self.assertEqual(out["data"]["columns"], ["pool", "member", "member_admin(설정)", "used_by"])
        table = out["data"]["table"]
        self.assertIn("| pool-web | 10.1.0.11:443 | ENABLED | vs-web |", table)
        self.assertIn("| pool-web | 10.1.0.12:443 | DISABLED | vs-web |", table)
        self.assertIn("| pool-api | 그룹 g-app |  | vs-api |", table)            # a group pool: the group, not "0 members"
        self.assertIn("| pool-idle | (멤버 없음) |  | (안 쓰임) |", table)
        self.assertTrue(out["headline"].startswith("LB 풀 3개 · 멤버 2개 · member_admin 은 설정값"), out["headline"])
        self.assertNotIn("member_state", out["data"]["columns"])                 # runtime state only when asked
        self.assertNotIn("members", ask(self.svc, "LB 구성 보여줘")["data"]["columns"])

    def test_member_state_is_read_from_the_lb_service_when_asked(self):
        out = ask(self.svc, "LB 풀 멤버 상태 보여줘")
        self.assertEqual(out["data"]["columns"], ["pool", "member", "member_admin(설정)", "member_state", "used_by"])
        self.assertIn("| pool-web | 10.1.0.11:443 | ENABLED | UP | vs-web |", out["data"]["table"])
        self.assertIn("| pool-web | 10.1.0.12:443 | DISABLED | DISABLED | vs-web |", out["data"]["table"])
        self.assertIn("런타임 상태(detailed-status): UP 1, DISABLED 1", out["headline"])

    def test_a_down_member_says_why(self):
        saved = demo_dryrun.LB_SERVICE_STATUS["lb-prod"]["results"][0]["pools"][0]["members"][0]
        try:
            demo_dryrun.LB_SERVICE_STATUS["lb-prod"]["results"][0]["pools"][0]["members"][0] = {
                "ip_address": "10.1.0.11", "port": "443", "status": "DOWN", "failure_cause": "Connection refused"}
            out = ask(demo_dryrun.build(2800), "LB pool-web 멤버 상태")
        finally:
            demo_dryrun.LB_SERVICE_STATUS["lb-prod"]["results"][0]["pools"][0]["members"][0] = saved
        self.assertIn("| pool-web | 10.1.0.11:443 | ENABLED | DOWN(Connection refused) | vs-web |", out["data"]["table"])
        self.assertIn("DOWN 1", out["headline"])

    def test_a_pool_or_a_virtual_server_name_picks_its_members(self):
        by_pool = ask(self.svc, "LB pool-web 멤버")
        self.assertNotIn("pool-api", by_pool["data"]["table"])
        self.assertIn("10.1.0.12:443", by_pool["data"]["table"])
        by_vs = ask(self.svc, "vs-web 가상 서버의 풀 멤버")
        self.assertIn("| pool-web | 10.1.0.11:443 |", by_vs["data"]["table"])
        self.assertNotIn("pool-api", by_vs["data"]["table"])
        gone = ask(self.svc, "LB pool-nope 멤버")
        self.assertIn("없습니다", gone["headline"])
        self.assertIn("pool-web", gone["candidates"])

    def test_a_member_state_the_service_did_not_give_is_left_blank_and_said(self):
        real, send = refusing(("/detailed-status",))
        demo_dryrun.FakeNsx.send = send
        try:
            out = ask(demo_dryrun.build(2800), "LB 풀 멤버 상태")
        finally:
            demo_dryrun.FakeNsx.send = real
        self.assertIn("상태를 읽지 못한 LB 서비스: lb-prod", out["headline"])
        self.assertIn("| pool-web | 10.1.0.11:443 | ENABLED |  | vs-web |", out["data"]["table"])

    def test_many_virtual_servers_do_not_push_the_members_out(self):
        # 100 virtual servers on 100 pools of one member each: the member table is a row each, cut by rows (paged on),
        # never by columns.
        vs = [{"id": f"vs-{i}", "display_name": f"vs-{i}", "ip_address": f"10.20.0.{i}", "ports": ["80"], "enabled": True,
               "pool_path": f"/infra/lb-pools/p-{i}", "lb_service_path": "/infra/lb-services/lb-prod",
               "path": f"/infra/lb-virtual-servers/vs-{i}"} for i in range(100)]
        pools = [{"id": f"p-{i}", "display_name": f"p-{i}", "algorithm": "ROUND_ROBIN", "path": f"/infra/lb-pools/p-{i}",
                  "members": [{"ip_address": f"10.30.0.{i}", "port": "80", "admin_state": "ENABLED"}]} for i in range(100)]
        saved = (demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:])
        try:
            demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:] = vs, pools
            out = ask(demo_dryrun.build(2800), "로드밸런서 가상 서버와 풀 멤버 목록 보여줘")
        finally:
            demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:] = saved
        self.assertNotIn("_dropped", out["data"], out["data"].get("_dropped"))
        self.assertEqual(out["data"]["columns"], ["pool", "member", "member_admin(설정)", "used_by"])
        self.assertIn("| p-0 | 10.30.0.0:80 | ENABLED | vs-0 |", out["data"]["table"])

    def _long_named_lb(self, pools=100, members=2):
        # Names as long as the 159 Supervisor's ("domain-c9:<uuid>-ns-...-http"): the 15-row page does not fit the wire cap.
        uid = "2b7c4f1e-9a3d-4c55-8e21-7d0f3a6b9c14"
        vs = [{"id": f"vs-{i}", "display_name": f"domain-c9:{uid}-ns-team{i}-svc-frontend-http", "ip_address": f"10.20.0.{i}",
               "ports": ["80"], "enabled": True, "pool_path": f"/infra/lb-pools/p-{i}",
               "lb_service_path": "/infra/lb-services/lb-prod", "path": f"/infra/lb-virtual-servers/vs-{i}"}
              for i in range(pools)]
        ps = [{"id": f"p-{i}", "display_name": f"domain-c9:{uid}-ns-team{i}-svc-frontend-http-pool",
               "algorithm": "ROUND_ROBIN", "path": f"/infra/lb-pools/p-{i}",
               "members": [{"ip_address": f"10.30.{j}.{i}", "port": "8080", "admin_state": "ENABLED"} for j in range(members)]}
              for i in range(pools)]
        return vs, ps

    def test_long_names_cut_rows_not_the_virtual_servers_column(self):
        # 159 (#739 QA, 2026-11-19): 166 members under long names dropped `used_by` -- the virtual server that uses the
        # pool, which is what "가상 서버와 풀 멤버" asks -- and kept 15 rows. Rows go first now, used_by stays.
        vs, ps = self._long_named_lb()
        saved = (demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:])
        try:
            demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:] = vs, ps
            svc = demo_dryrun.build(2800)
            first = ask(svc, "로드밸런서 가상 서버와 풀 멤버 목록 보여줘")
            rest = ask(svc, "나머지 보여줘")
        finally:
            demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:] = saved
        data = first["data"]
        self.assertEqual(data["columns"], ["pool", "member", "used_by"])
        self.assertNotIn("_dropped", data)                    # for the packing only: it was shown under the table (158, 12-28)
        self.assertTrue(data["_note"].endswith("of 200 rows; paste `table` as-is."), data["_note"])
        self.assertIn("나머지 보여줘", first["next"])
        for line in data["table"].splitlines()[2:]:
            self.assertIn("-ns-team", line.split("|")[3], line)       # every shown row says its virtual server
        # "나머지" starts at the first row the table did not show: no row between the two answers is lost.
        shown = len(data["table"].splitlines()) - 2
        self.assertIn(f"10.30.{shown % 2}.{shown // 2}:8080", rest["data"]["table"].splitlines()[2])

    def test_a_table_that_fits_keeps_every_column(self):
        # The same sentence with short names fits: nothing is dropped, the rest has nothing to add.
        out = ask(self.svc, "LB 풀 멤버 보여줘")
        self.assertNotIn("_dropped", out["data"])
        self.assertNotIn("나머지 보여줘", out["next"])

    # ---- "나머지 보여줘" pages the way the first page was cut (#745 admin QA 1: Q745-1, Q745-2, Q745-3, Q745-4, Q745-6)

    @staticmethod
    def _every_page(svc, question, limit=80):
        pages = [ask(svc, question)]
        while "나머지 보여줘" in (pages[-1].get("next") or []) and len(pages) < limit:
            pages.append(ask(svc, "나머지 보여줘"))
        return pages

    def _members_seen(self, pages):
        seen = []
        for page in pages:
            seen += re.findall(r"\| (10\.30\.\d+\.\d+:8080) ", page["data"]["table"])
        return seen

    def _headline_counts_the_rows(self, page):
        """"전체 N개 중 a~b번째" says as many rows as the table has."""
        m = re.search(r"(\d+)~(\d+)번째", page.get("headline", ""))
        if m:
            rows = len(page["data"]["table"].split("\n")) - 2
            self.assertEqual(int(m.group(2)) - int(m.group(1)) + 1, rows, page["headline"])

    def test_the_rest_keeps_used_by_and_shows_every_member_once(self):
        # 159 shape: 100 pools x 2 members under long names, cap 2800. The pages after the first lost used_by (Q745-1)
        # and the rows the table cut off (Q745-2): 176 of 200 members were ever shown.
        vs, ps = self._long_named_lb(100, 2)
        saved = (demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:])
        try:
            demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:] = vs, ps
            for question in ("로드밸런서 가상 서버와 풀 멤버 목록 보여줘", "LB 풀 멤버 보여줘", "lb pool member 알려줘"):
                with self.subTest(question):
                    pages = self._every_page(demo_dryrun.build(2800), question)
                    self.assertGreater(len(pages), 2)
                    for i, page in enumerate(pages):
                        self.assertIn("used_by", page["data"]["columns"], f"page {i}")
                        self.assertLessEqual(wire_len(page), 2800)
                        self._headline_counts_the_rows(page)
                    seen = self._members_seen(pages)
                    self.assertEqual(len(seen), 200, "no member twice")
                    self.assertEqual(len(set(seen)), 200, "no member lost")
                    self.assertNotIn("나머지 보여줘", pages[-1].get("next") or [])
        finally:
            demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:] = saved

    def test_the_last_page_cut_by_the_cap_still_says_there_is_more(self):
        vs, ps = self._long_named_lb(100, 2)
        saved = (demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:])
        try:
            demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:] = vs, ps
            svc = demo_dryrun.build(2800)
            ask(svc, "LB 풀 멤버 보여줘")
            for _ in range(6):
                page = ask(svc, "나머지 보여줘")
                self.assertIn("나머지 보여줘", page["next"])
        finally:
            demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:] = saved

    def test_a_table_cut_to_the_cap_is_not_one_row_of_two_columns_when_more_fits(self):
        # One pool of 5 members used by 30 long-named virtual servers: the held columns do not fit even one row, so the
        # table is cut as without them (5 rows of 3 columns), not 1 row of 2 columns (Q745-4).
        uid = "2b7c4f1e-9a3d-4c55-8e21-7d0f3a6b9c14"
        vs = [{"id": f"vs-{i}", "display_name": f"domain-c9:{uid}-ns-team{i}-svc-frontend-http", "ip_address": f"10.20.0.{i}",
               "ports": ["80"], "enabled": True, "pool_path": "/infra/lb-pools/p-0",
               "lb_service_path": "/infra/lb-services/lb-prod", "path": f"/infra/lb-virtual-servers/vs-{i}"} for i in range(30)]
        ps = [{"id": "p-0", "display_name": f"domain-c9:{uid}-ns-team0-svc-frontend-http-pool", "algorithm": "ROUND_ROBIN",
               "path": "/infra/lb-pools/p-0",
               "members": [{"ip_address": f"10.30.0.{j}", "port": "8080", "admin_state": "ENABLED"} for j in range(5)]}]
        saved = (demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:])
        try:
            demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:] = vs, ps
            out = ask(demo_dryrun.build(2800), "LB 풀 멤버 보여줘")
        finally:
            demo_dryrun.LB_VSERVERS[:], demo_dryrun.LB_POOLS[:] = saved
        self.assertEqual(len(out["data"]["table"].split("\n")) - 2, 5)
        self.assertGreaterEqual(len(out["data"]["columns"]), 3)
        self.assertNotIn("나머지 보여줘", out["next"])

    def test_a_long_segment_list_pages_to_the_end_with_every_row_once_and_counted_headlines(self):
        # Any table, not the LB's: 60 segments under ~150-character names (Q745-2, Q745-3).
        saved = demo_dryrun.SEGMENTS[:]
        try:
            demo_dryrun.SEGMENTS[:] = [dict(saved[0], id=f"s-{i:02d}", path=f"/infra/segments/s-{i:02d}",
                                            display_name=f"segment-{i:02d}-" + "x" * 140) for i in range(60)]
            pages = self._every_page(demo_dryrun.build(2800), "세그먼트 목록 보여줘")
        finally:
            demo_dryrun.SEGMENTS[:] = saved
        self.assertGreater(len(pages), 3)
        names = []
        for page in pages:
            names += re.findall(r"segment-(\d\d)-", page["data"]["table"])
            self._headline_counts_the_rows(page)
            m = re.search(r"전체 60개 중 (\d+)개를 표시", page.get("headline", ""))
            if m:
                self.assertEqual(int(m.group(1)), len(page["data"]["table"].split("\n")) - 2, page["headline"])
        self.assertEqual(sorted(names), [f"{i:02d}" for i in range(60)])

    def test_a_cell_with_a_carriage_return_is_not_two_rows(self):
        # str.splitlines() also cuts at "\r"; the table's rows end at "\n" only (Q745-6).
        out = {"data": {"table": "| a | b |\n|---|---|\n| x\ry | 1 |\n| z | 2 |"}}
        self.assertEqual(NsxQuery._table_rows(out), 2)
        self.assertIsNone(NsxQuery._table_rows({"data": []}))

    def test_a_name_picks_a_virtual_server_or_a_pool(self):
        self.assertIn("| vs-web |", ask(self.svc, "vs-web 가상 서버 정보")["data"]["table"])
        by_pool = ask(self.svc, "pool-api 풀을 쓰는 LB 가상 서버")
        self.assertEqual(by_pool["headline"], "'pool-api' 풀을 쓰는 LB 가상 서버 1개.")
        self.assertIn("| vs-api |", by_pool["data"]["table"])
        idle = ask(self.svc, "pool-idle LB 풀 정보")
        self.assertIn("'pool-idle' 풀은 있지만 어느 LB 가상 서버도 쓰지 않습니다", idle["headline"])
        self.assertEqual(idle["data"], [])
        gone = ask(self.svc, "vs-nope 가상 서버 정보")
        self.assertIn("없습니다", gone["headline"])
        self.assertIn("vs-web", gone["candidates"])
        self.assertIn("pool-idle", gone["candidates"])

    def test_no_virtual_server_and_a_refused_pool_read(self):
        saved = demo_dryrun.LB_VSERVERS[:]
        try:
            demo_dryrun.LB_VSERVERS.clear()
            out = ask(self.svc, "LB 구성 보여줘")
        finally:
            demo_dryrun.LB_VSERVERS[:] = saved
        self.assertTrue(out["headline"].startswith("NSX 에 LB 가상 서버가 없습니다 (0개). 풀은 3개: pool-web, pool-api, pool-idle."), out["headline"])
        real, send = refusing(("/infra/lb-pools",))
        demo_dryrun.FakeNsx.send = send
        try:
            out = ask(demo_dryrun.build(2800), "LB 구성 보여줘")
        finally:
            demo_dryrun.FakeNsx.send = real
        self.assertIn("풀 읽기 실패", out["headline"])
        self.assertIn("| vs-web | 10.10.0.100:443 | 예 | pool-web |  |", out["data"]["table"])
        self.assertIn("pool read failed", out["note"])
        real, send = refusing(("/infra/lb-virtual-servers",))
        demo_dryrun.FakeNsx.send = send
        try:
            out = ask(demo_dryrun.build(2800), "LB 구성 보여줘")
        finally:
            demo_dryrun.FakeNsx.send = real
        self.assertEqual(out.get("error"), "nsx_request_failed", out)


class TestLbSessionTable(unittest.TestCase):
    """The LB session table by backend server (admin's UX): "LB 세션테이블 보여줘" answers the table and its last line
    teaches "ip가 <IP>인 LB 서버 세션테이블 보여줘" / "<VM> LB 서버 세션테이블 보여줘"."""

    def setUp(self):
        self.svc = demo_dryrun.build(2800)

    def test_the_session_sentences_reach_the_lb_route(self):
        for q in ("LB 세션테이블 보여줘", "NSX LB 세션 테이블 보여줘", "로드밸런서 세션 테이블 정리해서 출력해줘",
                  "ip가 10.1.0.11인 LB 서버 세션테이블 보여줘", "web-01 VM LB 서버 세션테이블 보여줘",
                  "lb-prod LB 세션테이블"):
            with self.subTest(q=q):
                self.assertEqual(getattr(match_route(q), "key", None), "lb_config", q)

    def test_plain_question_gives_the_table_and_the_guide_line(self):
        out = ask(self.svc, "LB 세션테이블 보여줘")
        self.assertEqual(out["used"]["query"], "lb_config")
        cols = out["data"]["columns"]
        self.assertEqual(cols, ["virtual_server", "pool", "lb_service", "member", "member_name", "sessions(현재)",
                                "max_sessions", "total_sessions", "session_rate"])
        table = out["data"]["table"]
        self.assertIn("| vs-web | pool-web | lb-prod | 10.1.0.11:443 | web-01 | 11 | 30 | 620 | 2.5 |", table)
        self.assertIn("| vs-web | pool-web | lb-prod | 10.1.0.12:443 | web-02 | 4 | 12 | 290 |  |", table)    # no rate: blank
        self.assertIn("서버(풀 멤버) 2개", out["headline"])
        self.assertIn("현재 세션 합 15", out["headline"])
        self.assertIn("vs-web 15", out["headline"])
        self.assertIn("접속 한 건씩의 목록은 NSX API 에 없어", out["headline"])
        # The last line: a real IP and a real name of this table.
        self.assertEqual(out["guide"], '서버별 세션테이블이 필요하면 "ip가 10.1.0.11인 LB 서버 세션테이블 보여줘" 또는 '
                                       '"web-01 LB 서버 세션테이블 보여줘" 라고 물어보세요.')
        self.assertEqual(out["next"], ["ip가 10.1.0.11인 LB 서버 세션테이블 보여줘", "web-01 LB 서버 세션테이블 보여줘"])
        self.assertIn("`guide`", out["note"])

    def test_other_sessions_and_neighbours_are_not_the_lb_table(self):
        # QA #883 P2: the bare "세션테이블" is IPsec's, BFD's, NAT's or SSH's too; persistence is a profile; how-tos are docs.
        for q in ("IPsec VPN 세션 테이블 보여줘", "VPN 세션표 보여줘", "IPsec 세션 테이블", "BFD 세션테이블", "BFD 세션 표",
                  "NAT 세션테이블 보여줘", "SSH 세션테이블", "Edge 세션테이블 보여줘", "VM 세션 테이블 보여줘",
                  "NSX 세션테이블 보여줘", "세션 테이블 보여줘",
                  "LB 세션 유지(persistence) 설정 보여줘", "LB 세션 persistence 프로파일 보여줘", "LB 세션 유지 설정",
                  "LB 세션테이블은 어떻게 보나요", "LB 세션테이블 확인하는 법", "Edge CLI 로 LB 세션 테이블 보는 법"):
            with self.subTest(q=q):
                self.assertNotEqual(getattr(match_route(q), "key", None), "lb_config", q)
        # "어떻게 보여?" is a state question in speech, not a how-to: it stays main's lb_config (QA #883 round 2).
        for q in ("LB 풀 멤버 상태 어떻게 보여?", "로드밸런서 상태 어떻게 보여요", "로드밸런서 상태 어떻게 보이나요",
                  "LB 풀 어떻게 보여", "LB 상태 어떻게 돼?"):
            with self.subTest(q=q):
                self.assertEqual(getattr(match_route(q), "key", None), "lb_config", q)

    def test_a_pool_whose_id_is_not_its_name_still_meets_its_virtual_server(self):
        # QA #883 P1: statistics name the pool by id (its path), the rows by display_name; a renamed pool differs.
        saved = demo_dryrun.LB_POOLS[0]["display_name"]
        try:
            demo_dryrun.LB_POOLS[0]["display_name"] = "Web Pool (prod)"
            svc = demo_dryrun.build(2800)
            out = ask(svc, "LB 세션테이블 보여줘")
            status = ask(svc, "LB 풀 멤버 상태 보여줘")
        finally:
            demo_dryrun.LB_POOLS[0]["display_name"] = saved
        self.assertIn("| vs-web | Web Pool (prod) | lb-prod | 10.1.0.11:443 | web-01 | 11 |", out["data"]["table"])
        self.assertNotIn("(안 쓰임)", out["data"]["table"])
        self.assertIn("web-01 LB 서버 세션테이블 보여줘", out["next"])
        # The member table's runtime state had the same id/name mismatch (on main): the state is read, not blank.
        row = next(l for l in status["data"]["table"].splitlines() if "10.1.0.11:443" in l)
        self.assertIn("Web Pool (prod)", row)
        self.assertRegex(row, r"\| (UP|DOWN)")

    def test_no_session_number_is_no_sum_of_zero(self):
        # QA #883 P2: blank cells and "현재 세션 합 0" together contradicted each other.
        members = demo_dryrun.LB_SERVICE_STATS["lb-prod"]["results"][0]["pools"][0]["members"]
        saved = [dict(m["statistics"]) for m in members]
        try:
            for m in members:
                m["statistics"].pop("current_sessions", None)
            out = ask(demo_dryrun.build(2800), "LB 세션테이블 보여줘")
        finally:
            for m, st in zip(members, saved):
                m["statistics"].clear()
                m["statistics"].update(st)
        self.assertNotIn("현재 세션 합", out["headline"])
        self.assertIn("현재 세션 수를 NSX 가 주지 않음", out["headline"])

    def test_a_named_server_that_is_not_in_the_table_is_said(self):
        # QA #883 P2: "db-07" was dropped and the whole table answered as if db-07 were in it.
        for q in ("db-07 LB 서버 세션테이블 보여줘", "web-09 LB 서버 세션테이블 보여줘"):
            with self.subTest(q=q):
                out = ask(self.svc, q)
                self.assertIn("찾지 못했습니다", out["headline"])
                self.assertNotIn("table", json.dumps(out.get("data") or {}))

    def test_an_ip_is_read_whole_and_a_full_stop_may_follow(self):
        # 10.1.0.1 is not 10.1.0.11's prefix (the IPv4 boundary).
        self.assertIn("IP 10.1.0.1 를 멤버로 가진 LB 풀이 없습니다", ask(self.svc, "ip가 10.1.0.1인 LB 서버 세션테이블 보여줘")["headline"])
        self.assertIn("ip 10.1.0.11", ask(self.svc, "LB 세션테이블, 서버 10.1.0.11. 보여줘")["headline"])

    def test_the_guide_is_for_one_answer_only(self):
        ask(self.svc, "LB 세션테이블 보여줘")
        self.assertNotIn("guide", ask(self.svc, "LB 구성 보여줘"))

    def test_an_ip_picks_one_server(self):
        out = ask(self.svc, "ip가 10.1.0.12인 LB 서버 세션테이블 보여줘")
        self.assertIn("| 10.1.0.12:443 |", out["data"]["table"])
        self.assertNotIn("10.1.0.11", out["data"]["table"])
        self.assertIn("(전체 2개 중)", out["headline"])
        self.assertEqual(out["guide"], '전체 표는 "LB 세션테이블 보여줘" 라고 물어보세요.')

    def test_an_ip_that_is_no_member_is_said(self):
        out = ask(self.svc, "ip가 10.1.0.99인 LB 서버 세션테이블 보여줘")
        self.assertIn("10.1.0.99 를 멤버로 가진 LB 풀이 없습니다", out["headline"])
        self.assertIn("10.1.0.11:443 (web-01)", out["candidates"])
        self.assertNotIn("table", json.dumps(out.get("data") or {}))

    def test_a_vm_name_picks_its_server_by_the_members_own_name(self):
        out = ask(self.svc, "web-01 VM LB 서버 세션테이블 보여줘")
        self.assertIn("| 10.1.0.11:443 |", out["data"]["table"])
        self.assertNotIn("10.1.0.12", out["data"]["table"])
        self.assertIn("VM web-01", out["headline"])

    def test_a_vm_name_that_is_not_a_member_name_goes_through_the_vm_ips(self):
        # pool-web's members are named web-01/web-02 in the pool; rename the first so only NSX's VM IP can find it.
        saved = demo_dryrun.LB_POOLS[0]["members"][0]["display_name"]
        try:
            demo_dryrun.LB_POOLS[0]["members"][0]["display_name"] = "member-a"
            out = ask(demo_dryrun.build(2800), "web-01 VM LB 서버 세션테이블 보여줘")
        finally:
            demo_dryrun.LB_POOLS[0]["members"][0]["display_name"] = saved
        self.assertIn("| 10.1.0.11:443 |", out["data"]["table"])
        self.assertNotIn("10.1.0.12", out["data"]["table"])
        self.assertIn("VM web-01", out["headline"])

    def test_a_vm_nsx_has_no_ip_for_is_not_guessed(self):
        out = ask(self.svc, "web-03 VM LB 서버 세션테이블 보여줘")
        self.assertIn("IP 를 NSX 가 알지 못해", out["headline"])
        self.assertIn("ip가 <IP>인 LB 서버 세션테이블 보여줘", out["headline"])

    def test_a_vm_that_is_in_no_pool_is_said(self):
        out = ask(self.svc, "app-01 VM LB 서버 세션테이블 보여줘")
        self.assertIn("어느 LB 풀의 멤버도 아닙니다", out["headline"])
        self.assertIn("10.9.9.9", out["headline"])

    def test_an_lb_service_a_virtual_server_or_a_pool_name_narrows_the_table(self):
        for q, label in (("lb-prod LB 세션테이블", "'lb-prod'"), ("vs-web LB 세션테이블 보여줘", "'vs-web'"),
                         ("pool-web LB 세션 테이블", "'pool-web'")):
            with self.subTest(q=q):
                out = ask(self.svc, q)
                self.assertIn(label, out["headline"])
                self.assertIn("| 10.1.0.11:443 |", out["data"]["table"])
        # A virtual server that has no member of its own: its pool has none to count.
        self.assertNotIn("vs-api", ask(self.svc, "vs-web LB 세션테이블")["data"]["table"])

    def test_a_statistics_read_that_is_refused_is_said_and_no_number_is_made_up(self):
        real, send = refusing(("/statistics",))
        demo_dryrun.FakeNsx.send = send
        try:
            out = ask(demo_dryrun.build(2800), "LB 세션테이블 보여줘")
        finally:
            demo_dryrun.FakeNsx.send = real
        self.assertIn("lb-prod 의 통계(statistics)를 읽지 못했습니다", out["headline"])
        self.assertNotIn("| 10.1.0.11", json.dumps(out, ensure_ascii=False))

    def test_a_counter_the_api_did_not_give_stays_blank(self):
        member = demo_dryrun.LB_SERVICE_STATS["lb-prod"]["results"][0]["pools"][0]["members"][1]
        saved = dict(member["statistics"])
        try:
            member["statistics"].pop("max_sessions")
            out = ask(demo_dryrun.build(2800), "ip가 10.1.0.12인 LB 서버 세션테이블 보여줘")
        finally:
            member["statistics"].update(saved)
        self.assertIn("| 4 |  | 290 |", out["data"]["table"])

    def test_the_answer_fits_the_cap(self):
        for q in ("LB 세션테이블 보여줘", "ip가 10.1.0.11인 LB 서버 세션테이블 보여줘"):
            out = asyncio.run(demo_dryrun.build(2800).query(request=q, limit=15))
            self.assertLessEqual(wire_len(slim_result(out)), 2800, q)

    def test_the_member_table_and_the_config_are_as_before(self):
        self.assertEqual(ask(self.svc, "LB 풀 멤버 보여줘")["data"]["columns"], ["pool", "member", "member_admin(설정)", "used_by"])
        self.assertNotIn("sessions(현재)", ask(self.svc, "LB 구성 보여줘")["data"]["columns"])


class TestNodePasswordPolicy(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(2800)

    def test_row_reads_the_policy_fields_and_never_a_password(self):
        row = node_user_row(dict(demo_dryrun.NODE_USERS[1], password="Secret123!", old_password="Old123!"))
        self.assertEqual(row, {"name": "admin", "type": "administrator", "change_days": "90일", "warning_days": "7일",
                               "status": "ACTIVE", "last_change": "40일 전", "expires": "2026-12-22"})
        self.assertNotIn("Secret123!", json.dumps(row))
        self.assertEqual(node_user_row({"username": "audit", "password_change_frequency": 0})["change_days"], "없음(0)")
        self.assertEqual(node_user_row({"username": "x"})["change_days"], "")       # not sent: not guessed

    def test_headline_reads_only_what_the_policy_carries(self):
        line = auth_policy_headline(demo_dryrun.AUTH_POLICY)
        self.assertTrue(line.startswith("API 실패 5회 → 900초 잠금(집계 900초) · CLI 실패 5회 → 900초 잠금 · 최소 길이 12자 · "
                                        "복잡성: 대문자 최소 1, 소문자 최소 1, 숫자 최소 1, 특수문자 최소 1"), line)
        self.assertIn("재사용 금지 세대 5 · 해시 sha512", line)
        # A 3.x-shaped policy without the complexity block says lockout only.
        self.assertEqual(auth_policy_headline({"api_max_auth_failures": 5, "api_failed_auth_lockout_period": 900,
                                               "cli_max_auth_failures": 5, "cli_failed_auth_lockout_period": 900}),
                         "API 실패 5회 → 900초 잠금 · CLI 실패 5회 → 900초 잠금 · 복잡성 필드는 이 노드 응답에 없음")
        self.assertEqual(auth_policy_headline({"upper_chars": 2}), "복잡성: 대문자 크레딧 상한 2")      # N > 0 is a credit, not a minimum
        self.assertEqual(auth_policy_headline({}), "")

    def test_table_headline_and_the_named_account(self):
        out = ask(self.svc, "NSX 비밀번호 복잡성 정책")
        self.assertEqual(out["used"]["query"], "node_password_policy")
        self.assertTrue(out["headline"].startswith("노드 사용자 3명(비밀번호 만료 1) · API 실패 5회 → 900초 잠금"), out["headline"])
        self.assertIn("비밀번호 값은 읽지 않음", out["headline"])
        self.assertIn("| audit | audit | 없음(0) | 7일 | PASSWORD_EXPIRED | 120일 전 |  |", out["data"]["table"])
        admin = ask(self.svc, "admin 계정 비밀번호 정책")
        self.assertTrue(admin["headline"].startswith("admin 계정 — 노드 사용자 1명 · API 실패"), admin["headline"])
        self.assertIn("| admin |", admin["data"]["table"])
        self.assertNotIn("| root |", admin["data"]["table"])
        self.assertIn("| audit |", ask(self.svc, "audit 계정 비밀번호 만료 주기")["data"]["table"])
        # The model lifted the account into `name`.
        self.assertNotIn("| admin |", ask(self.svc, "NSX 비밀번호 정책", name="root")["data"]["table"])

    def test_a_password_sent_by_the_manager_never_reaches_the_answer(self):
        saved = [dict(u) for u in demo_dryrun.NODE_USERS]
        try:
            demo_dryrun.NODE_USERS[1]["password"] = "Secret123!"
            dump = json.dumps(ask(self.svc, "NSX 비밀번호 정책 보여줘"), ensure_ascii=False)
        finally:
            demo_dryrun.NODE_USERS[:] = saved
        self.assertNotIn("Secret123!", dump)

    def test_a_refused_policy_read_still_lists_the_users(self):
        real, send = refusing(("/node/aaa/auth-policy",))
        demo_dryrun.FakeNsx.send = send
        try:
            out = ask(demo_dryrun.build(2800), "admin 계정 비밀번호 정책")
        finally:
            demo_dryrun.FakeNsx.send = real
        self.assertIn("인증 정책은 읽지 못함(HTTP 403)", out["headline"])
        self.assertIn("| admin |", out["data"]["table"])

    def test_a_lockout_only_policy_says_the_complexity_is_missing(self):
        saved = dict(demo_dryrun.AUTH_POLICY)
        try:
            for k in list(demo_dryrun.AUTH_POLICY):
                if not k.startswith(("api_", "cli_")):
                    del demo_dryrun.AUTH_POLICY[k]
            out = ask(self.svc, "NSX 비밀번호 복잡성 정책")
        finally:
            demo_dryrun.AUTH_POLICY.clear()
            demo_dryrun.AUTH_POLICY.update(saved)
        self.assertIn("CLI 실패 5회 → 900초 잠금 · 복잡성 필드는 이 노드 응답에 없음", out["headline"])
        self.assertNotIn("최소 길이", out["headline"])

    def test_a_change_request_is_read_only(self):
        out = ask(self.svc, "NSX 비밀번호 변경 주기 설정 보여줘")
        self.assertEqual(out["used"]["query"], "node_password_policy")
        self.assertIn("read-only", out["note"])


class TestHostSwitchMode(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(2800)

    def test_the_verdict_rests_on_the_spec_marker_only(self):
        rows = host_switch_rows("tnp-dvpg", "프로파일", demo_dryrun.TN_PROFILES[1]["host_switch_spec"])
        self.assertEqual(rows[0]["verdict"], "NSX on DVPG(security-only): portgroup_transport_zone_id 있음")
        self.assertTrue(rows[0]["_security_only"])
        rows = host_switch_rows("esx10", "호스트", demo_dryrun.NODES[1]["host_switch_spec"])
        self.assertEqual(rows[0]["verdict"], "판정 불가, 읽은 값: type=VDS, 전송 영역 0, DVPG 표식 없음")
        self.assertEqual(rows[0]["mode"], "")                      # not sent: the global default, not guessed
        nvds = host_switch_rows("h", "호스트", {"host_switches": [{"host_switch_type": "NVDS", "host_switch_name": "nvds-1",
                                                                  "transport_zone_endpoints": [{"transport_zone_id": "tz"}]}]})
        self.assertEqual(nvds[0]["verdict"], "N-VDS(DVPG 아님)")
        self.assertEqual(host_switch_rows("h", "호스트", {}), [])

    def test_table_and_headline(self):
        out = ask(self.svc, "NSX on DVPG 활성화 돼 있어?")
        self.assertEqual(out["used"]["query"], "host_switch_mode")
        self.assertEqual(out["headline"], "호스트 스위치 4개(프로파일 2, 호스트 2) — NSX on DVPG(security-only) 표식 있는 스위치 1개. "
                                          "근거: portgroup_transport_zone_id.")
        table = out["data"]["table"]
        self.assertIn("| tnp-dvpg | 프로파일 | vds-secure | VDS | STANDARD | 0 | NSX on DVPG(security-only): portgroup_transport_zone_id 있음 |", table)
        self.assertIn("| esx09.rainbow.lab | 호스트 | vds-compute | VDS | ENS | 1 | 일반 VDS(전송 영역 1, DVPG 표식 없음) |", table)
        self.assertIn("| esx10.rainbow.lab | 호스트 | vds-odd | VDS |  | 0 | 판정 불가", table)
        self.assertNotIn("edge-01", table)                          # edges have no host switch verdict

    def test_profiles_or_hosts_only_when_said(self):
        prof = ask(self.svc, "전송 노드 프로파일의 호스트 스위치 모드")
        self.assertIn("| tnp-compute |", prof["data"]["table"])
        self.assertNotIn("esx09", prof["data"]["table"])
        hosts = ask(self.svc, "esx 호스트 스위치 모드 보여줘")
        self.assertIn("esx09", hosts["data"]["table"])
        self.assertNotIn("| tnp-compute |", hosts["data"]["table"])
        both = ask(self.svc, "호스트 스위치 모드 보여줘")          # "호스트 스위치" is the object, not a host filter
        self.assertIn("| tnp-compute |", both["data"]["table"])
        self.assertIn("esx09", both["data"]["table"])

    def test_without_the_marker_the_headline_says_so(self):
        saved = demo_dryrun.TN_PROFILES[:]
        try:
            demo_dryrun.TN_PROFILES[:] = saved[:1]
            out = ask(self.svc, "security only 모드 상태")
        finally:
            demo_dryrun.TN_PROFILES[:] = saved
        self.assertIn("NSX on DVPG 표식 있는 스위치 0개, 판정 불가 1개", out["headline"])
        real, send = refusing(("/transport-node-profiles",))
        demo_dryrun.FakeNsx.send = send
        try:
            out = ask(demo_dryrun.build(2800), "호스트 스위치 모드 보여줘")
        finally:
            demo_dryrun.FakeNsx.send = real
        self.assertIn("프로파일 0, 호스트 2", out["headline"])
        self.assertIn("profile read failed", out["note"])


class TestNodeOs(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build(2800)

    def test_row(self):
        row = node_os_row(demo_dryrun.NODE_PROPERTIES["n1"])
        self.assertEqual((row["node"], row["node_type"], row["kernel_version"]), ("ks-nsx9-mgr-01", "NSX Manager", "5.15.0-118-generic"))
        self.assertNotIn("ubuntu", json.dumps(row).lower())
        self.assertEqual(node_os_row({}, "n2")["kernel_version"], "")

    def test_table_and_headline(self):
        out = ask(self.svc, "NSX 노드 OS 버전")
        self.assertEqual(out["used"]["query"], "node_os")
        self.assertEqual(out["headline"], "NSX 매니저 노드 1대 · 제품 버전 9.1.1.0.0.24681234 · 커널 5.15.0-118-generic. "
                                          "Ubuntu 버전은 API 에 없음(커널 버전으로 추정하지 않음). 엣지 노드는 \"엣지 노드 OS 버전\" 으로.")
        self.assertIn("| ks-nsx9-mgr-01 | NSX Manager | 9.1.1.0.0.24681234 | 5.15.0-118-generic |", out["data"]["table"])
        self.assertNotIn("node_version", out["data"]["columns"])   # equal to product_version on every node
        self.assertNotIn("Ubuntu 2", json.dumps(out, ensure_ascii=False))
        self.assertIn("NSX 매니저 클러스터 상태 보여줘", out["next"])

    def test_edge_nodes_are_read_from_the_transport_nodes(self):
        # "엣지 노드 OS 버전" answered the manager node as if it were the edge (sweep QA).
        out = ask(self.svc, "엣지 노드 OS 버전")
        self.assertEqual(out["used"]["query"], "node_os")
        self.assertTrue(out["headline"].startswith("NSX 엣지 노드 2대 · 제품 버전 9.1.1.0.0.24681234 · 커널 5.15.0-118-generic "
                                                   "· 읽지 못한 노드 1: edge-02."), out["headline"])
        self.assertIn("| edge-01 | NSX Edge | 9.1.1.0.0.24681234 | 5.15.0-118-generic |", out["data"]["table"])
        self.assertIn("| edge-02 |  |  |  |", out["data"]["table"])
        self.assertNotIn("ks-nsx9-mgr-01", out["data"]["table"])
        saved = demo_dryrun.NODES[:]
        try:
            demo_dryrun.NODES[:] = [n for n in saved if n["id"].startswith("tn-esx")]
            out = ask(self.svc, "edge node kernel version")
        finally:
            demo_dryrun.NODES[:] = saved
        self.assertTrue(out["headline"].startswith("엣지 트랜스포트 노드가 없습니다 (0대)"), out["headline"])

    def test_a_target_release_is_only_answered_from_a_document(self):
        out = ask(self.svc, "4.2.2 의 Ubuntu 버전")
        self.assertEqual(out["used"]["query"], "node_os")
        self.assertIn("4.2.2 의 OS 는 적재된 릴리스 노트가 있을 때만 답할 수 있음", out["headline"])
        self.assertEqual(out["next"][0], "NSX 4.2.2 릴리스 노트 보여줘")
        self.assertNotIn("22.04", json.dumps(out))
        later = ask(self.svc, "NSX 노드 OS 버전")
        self.assertNotIn("릴리스 노트", " ".join(later["next"]))     # the chip is for that one answer

    def test_a_refused_cluster_list_falls_back_to_the_connected_node(self):
        real, send = refusing(("/cluster/nodes",))
        demo_dryrun.FakeNsx.send = send
        try:
            out = ask(demo_dryrun.build(2800), "NSX 매니저 커널 버전")
        finally:
            demo_dryrun.FakeNsx.send = real
        self.assertIn("| ks-nsx9-mgr-01 | NSX Manager |", out["data"]["table"])
        real, send = refusing(("/cluster/nodes", "/api/v1/node"))
        demo_dryrun.FakeNsx.send = send
        try:
            out = ask(demo_dryrun.build(2800), "NSX 매니저 커널 버전")
        finally:
            demo_dryrun.FakeNsx.send = real
        self.assertEqual(out.get("error"), "nsx_request_failed", out)

    def test_a_node_that_does_not_answer_is_named_not_filled(self):
        saved = demo_dryrun.CLUSTER_NODES[:]
        try:
            demo_dryrun.CLUSTER_NODES.append({"id": "n2", "display_name": "ks-nsx9-mgr-02"})
            out = ask(self.svc, "NSX 노드 OS 버전")
        finally:
            demo_dryrun.CLUSTER_NODES[:] = saved
        self.assertIn("읽지 못한 노드 1: ks-nsx9-mgr-02", out["headline"])
        self.assertIn("| ks-nsx9-mgr-02 |  |  |  |", out["data"]["table"])


class TestIssueWordIsNotAlwaysTheAlarms(unittest.TestCase):
    """A's M2 on #174: the customer's NAT sentence listed the alarms."""

    def test_a_design_question_with_the_word_issue_is_not_the_alarm_list(self):
        for q in ("Reflexive NAT 전환 시 서비스 이슈 검토", "NAT 전환 서비스 이슈 영향 검토"):
            found = match_route(q)
            self.assertTrue(found is None or found.key != "alarms", q)
        for q in ("NSX 이슈 현황", "NSX 전체 이슈", "NSX 알람 현황"):
            self.assertEqual(match_route(q).key, "alarms", q)


class TestLockoutSymptomIsTheDocument(unittest.TestCase):
    """A's M1 on #165 (the kb.py twin): a lockout told as it happened is the article, not a table."""

    def test_the_symptom_opens_the_article(self):
        from nsx_mcp.kb import wants_kb
        self.assertTrue(wants_kb("NSX 계정이 잠겼어"))
        self.assertTrue(wants_kb("vCenter SSO 계정이 잠겼어"))


class TestEveryAnswerFitsTheCap(unittest.TestCase):

    def test_a_large_lab_pages_and_sheds_under_the_cap(self):
        saved = (demo_dryrun.LB_VSERVERS[:], demo_dryrun.TN_PROFILES[:], demo_dryrun.NODE_USERS[:], demo_dryrun.CLUSTER_NODES[:])
        try:
            demo_dryrun.LB_VSERVERS[:] = [dict(demo_dryrun.LB_VSERVERS[0], id=f"vs-{i:02d}", display_name=f"vs-app-{i:02d}")
                                          for i in range(40)]
            demo_dryrun.TN_PROFILES[:] = [dict(demo_dryrun.TN_PROFILES[0], id=f"tnp-{i:02d}", display_name=f"tnp-cluster-{i:02d}")
                                          for i in range(40)]
            demo_dryrun.NODE_USERS[:] = [dict(demo_dryrun.NODE_USERS[1], username=f"svc-user-{i:02d}") for i in range(40)]
            demo_dryrun.CLUSTER_NODES[:] = [{"id": "n1", "display_name": f"ks-nsx9-mgr-{i:02d}"} for i in range(3)]
            svc = demo_dryrun.build(2800)
            for q in ("lb pool 멤버", "NSX 비밀번호 복잡성 정책", "NSX on DVPG 활성화 돼 있어?", "NSX 노드 OS 버전"):
                with self.subTest(q=q):
                    out = ask(svc, q)
                    self.assertLessEqual(wire_len(out), 2800)
                    self.assertIn("| ", out["data"]["table"])
            self.assertEqual(ask(svc, "LB 구성 보여줘")["next"][0], "나머지 보여줘")
        finally:
            (demo_dryrun.LB_VSERVERS[:], demo_dryrun.TN_PROFILES[:],
             demo_dryrun.NODE_USERS[:], demo_dryrun.CLUSTER_NODES[:]) = saved


if __name__ == "__main__":
    unittest.main()


class TestSecurityCertificationIsNotTheCertificateArticle(unittest.TestCase):
    """159, 2026-11-02: "NSX-T 3.2 버전의 CC 인증서 및 보안기능확인서 발급 현황" came back as KB 369034,
    the article about TLS certificate chain ORDER in a load balancer. A product's Common Criteria or
    보안기능확인서 certification is a compliance fact Broadcom publishes, not anything the API or the
    manuals hold. NSX's own certificate questions keep their route."""

    def test_a_certification_question_says_so_instead_of_a_near_miss_article(self):
        from nsx_mcp.topics import unsupported_topic
        for q in ("NSX-T 3.2 버전의 CC 인증서 및 보안기능확인서 발급 현황",
                  "NSX-T 3.2 의 CC 인증서 발급 상태 알려주세요",
                  "NSX 공통평가기준 인증 받았나요?", "CSAP 취득 현황 알려주세요",
                  "암호모듈검증 받은 버전 알려줘",
                  # QA 2026-11-03: the scheme written without 서. "cc인증서" missed these, so
                  # "nsxcc인증" matched physical-host's "xcc" and the answer was "vCenter has
                  # it"; "현황" then reached the overview route and returned an inventory table.
                  "NSX CC 인증 취득 했나요?", "NSX CC 인증 현황 알려줘", "NSX-T CC 인증 현황",
                  "NSX CC certification 받았나요?"):
            with self.subTest(q=q):
                topic = unsupported_topic(q)
                self.assertIsNotNone(topic, q)
                self.assertEqual(topic.key, "security-certification", q)

    def test_the_answer_is_how_to_check_and_names_no_owner(self):
        """2026-11-03 관리자: 보안기능확인서는 매년 KISA 에 직접 받아 처리하는 일이고 우리 영역이 아니다.
        전에는 "Broadcom 보안 인증 자료가 가지고 있다" 고 소유자를 가리켰는데 어느 제품도 들고 있는 것이
        아니다. 주제는 남긴다 -- 지우면 이 질문이 다시 엉뚱한 인증서 문서로 간다."""
        from nsx_mcp.topics import topic_result, unsupported_topic
        out = topic_result(unsupported_topic("NSX CC 인증 취득 했나요?"))
        self.assertEqual(out.get("error"), "not_available_yet")
        self.assertEqual(out.get("topic"), "security-certification")
        said = out.get("suggested_reply") or ""
        self.assertIn("확인 방법", said)
        self.assertIn("KISA", said)
        # 소유자를 가리키지 않는다 -- 어느 제품도 가지고 있지 않다.
        self.assertNotIn("owner", out)
        self.assertNotIn("가지고 있어", said)
        self.assertIn("Do not name a product as the owner", out.get("next_step", ""))

    def test_a_lenovo_xcc_question_is_still_the_physical_host_topic(self):
        """The boundary added for the sentences above must not cost the Lenovo XCC keyword its
        own question: only "xcc" preceded by "ns" is excluded."""
        from nsx_mcp.topics import unsupported_topic
        for q in ("XCC 이벤트 코드 FQXSFPU4043I 무슨 뜻이야?", "esx08 XCC 이벤트 코드 알려줘",
                  "XCC 에서 본 시리얼 번호", "xcc 로그 위치"):
            with self.subTest(q=q):
                topic = unsupported_topic(q)
                self.assertIsNotNone(topic, q)
                self.assertEqual(topic.key, "physical-host", q)

    def test_an_ecc_certificate_is_the_products_own_certificate_question(self):
        """Review of #208: "cc인증서" was a substring of "ecc인증서", so an elliptic-curve certificate
        question was answered "not available" (and #208's "cc인증" widened it to "ECC 인증 키 길이").
        The certification pattern keeps one boundary: not preceded by "e"."""
        from nsx_mcp.topics import unsupported_topic
        for q in ("NSX ECC 인증서 사용 가능한가요", "ECC 인증서 적용 방법",
                  "NSX Manager 에 ECC 인증서 import 하는 방법", "ECC 인증 키 길이",
                  "RSA 와 ECC 인증서 차이", "ECC certification 키 길이"):
            with self.subTest(q=q):
                topic = unsupported_topic(q)
                self.assertFalse(topic is not None and topic.key == "security-certification", q)

    def test_the_products_own_certificate_questions_are_untouched(self):
        from nsx_mcp.topics import unsupported_topic
        for q in ("인증서 체인 순서 오류로 LB 가 다운된 사례", "NSX-T 는 인증서 체인 순서를 검증하나요?",
                  "NSX 매니저 인증서 교체 방법", "LB 인증서 목록 보여줘",
                  # The scheme named only as the reason for an LB feature question (the customer's own
                  # wording): still the documents' question, not a certification one.
                  "CSAP 인증 모의침투 취약점 대응을 위해 특정 경로 리다이렉션 및 에러 페이지 변경 가능 여부"):
            with self.subTest(q=q):
                topic = unsupported_topic(q)
                self.assertFalse(topic is not None and topic.key == "security-certification", q)


class TestTheCertificationAnswerComesBeforeTheDocuments(unittest.TestCase):
    """The topic above never ran for the customer's sentence once the documents were loaded (review of #192,
    159): the documents answer first, so the certification question still opened the TLS chain-order
    article. The check sits before the documents, and its words name the scheme itself -- a bare
    인증서 발급 / 발급 현황 would take every certificate-issuing question of NSX's own with it."""

    ARTICLE = ("<html><head><title>NSX Load Balancer goes down when the certificate chain order is wrong"
               "</title></head><body><h1>Certificate chain order in a load balancer</h1><p>Article ID: 369034</p>"
               "<h2>Resolution</h2><p>Put the server certificate first, then the intermediate "
               "certificate, then the root CA certificate in the chain file. 인증서 발급 현황 and the "
               "chain order of the certificate.</p></body></html>")

    def setUp(self):
        import asyncio, io, os, tarfile, tempfile
        import demo_dryrun
        from nsx_mcp.config import Config
        from nsx_mcp.spec_index import ApiIndex
        from nsx_mcp.tools import ToolService
        self.dir = tempfile.mkdtemp()
        with tarfile.open(os.path.join(self.dir, "nsx-kb-cert.tar"), "w") as archive:
            data = self.ARTICLE.encode()
            info = tarfile.TarInfo(name="kb-369034.html")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                     lean_tools=True, read_only=True, spec_source="/nonexistent",
                     kb_source=self.dir, kb_min_score=0.1)
        self.svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())
        self.assertTrue(self.svc.kb.available())
        self._run = asyncio.run

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, sentence):
        from nsx_mcp.tools import slim_result
        return slim_result(self._run(self.svc.query(request=sentence, limit=15)))

    def test_the_certification_sentence_is_not_the_article(self):
        for q in ("NSX-T 3.2 버전의 CC 인증서 및 보안기능확인서 발급 현황",
                  "NSX 공통평가기준 인증 받았나요?",
                  # "현황" reached the overview route and answered a certification question with
                  # "NSX 현황 -- 엣지 클러스터 1, 엣지 노드 2, Tier-0 1 ..." (QA 2026-11-03).
                  "NSX CC 인증 취득 했나요?", "NSX CC 인증 현황 알려줘"):
            with self.subTest(q=q):
                out = self._ask(q)
                self.assertEqual(out.get("error"), "not_available_yet", out)
                self.assertEqual(out.get("topic"), "security-certification", out)

    def test_certificate_issuing_of_nsx_itself_is_still_the_documents(self):
        for q in ("NSX 인증서 체인 순서 오류로 LB 가 다운된 사례", "NSX 매니저 인증서 발급 방법",
                  "CA 에서 인증서 발급받은 뒤 NSX 에 적용하는 방법"):
            with self.subTest(q=q):
                out = self._ask(q)
                self.assertNotEqual(out.get("topic"), "security-certification", out)


class TestAModeWordIsNotAnObjectName(unittest.TestCase):
    """Admin QA, 2026-11-02: "security-only 모드인 호스트 있어?" answered "'security-only' 이름의 호스트
    스위치(은)는 없습니다" while the same data says one switch carries the NSX-on-DVPG marker -- a false
    "없음" on a security question (rule 1). The hyphen made the mode read as an identifier; the spaced
    spelling ("security only") already worked. Same shape for Active-Standby, non-preemptive,
    ENS-INTERRUPT and VLAN-backed."""

    def ask(self, sentence):
        import asyncio
        import demo_dryrun
        from nsx_mcp.tools import slim_result
        service = demo_dryrun.build()
        out = slim_result(asyncio.run(service.query(request=sentence, limit=15)))
        return str(out.get("headline") or out.get("error") or "")

    def test_a_mode_word_does_not_become_a_missing_object(self):
        for q in ("security-only 모드인 호스트 있어?", "Active-Standby 인 Tier-0 있어?",
                  "non-preemptive 설정된 T0 있어?", "ENS-INTERRUPT 모드 스위치 있어?",
                  "VLAN-backed 전송 영역 있어?"):
            with self.subTest(q=q):
                self.assertNotIn("이름의", self.ask(q))

    def test_a_real_name_is_still_a_name(self):
        from nsx_mcp.shape import name_in_sentence
        for sentence, want in (("edge-cluster-01 엣지 클러스터 현황", "edge-cluster-01"),
                               ("t1-prod 는 어느 T0 를 통해?", "t1-prod"),
                               ("seg-web 세그먼트 정보", "seg-web"),
                               ("security-only 모드인 호스트 있어?", ""),
                               ("Active-Standby 인 Tier-0 있어?", "")):
            with self.subTest(sentence=sentence):
                self.assertEqual(name_in_sentence(sentence), want)
