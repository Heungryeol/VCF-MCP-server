"""The pinned demo questions: which route a sentence selects, what the rows
look like, and how paging and names behave.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_routes
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
import unittest.mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp.routes import (match_route, match_routes, segment_row, rule_row,  # noqa: E402
                            group_row, alarm_row, refine_alarms, ROUTES)
from nsx_mcp.shape import (korean_headline, name_in_sentence, table_result,  # noqa: E402
                           filter_by_name, apply_sort_top, wire_len)
from nsx_mcp.tools import slim_result                      # noqa: E402


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=kw.pop("limit", 15), **kw)))


class TestWhichRouteASentenceSelects(unittest.TestCase):

    def test_every_demo_question_reaches_its_route(self):
        for qid, question, expect in demo_dryrun.QUESTIONS:
            if expect in ("", "paging"):
                continue
            route = match_route(question)
            self.assertIsNotNone(route, question)
            self.assertEqual(route.key, expect, question)

    def test_english_phrasings(self):
        self.assertEqual(match_route("list segments").key, "segments")
        self.assertEqual(match_route("show tier-1 gateways").key, "tier1s")
        self.assertEqual(match_route("open alarms").key, "alarms")
        self.assertEqual(match_route("distributed firewall policies").key, "security_policies")
        self.assertEqual(match_route("members of group g-web").key, "group_members")
        self.assertEqual(match_route("transport node status").key, "transport_nodes")

    def test_english_edge_with_korean_status_is_a_live_question_not_a_manual_page(self):
        # Matched nothing, so a strong KB hit ("NSX Edge bridge state is
        # down", manual p.3235) answered a request for the edges' status.
        for q in ("NSX edge 상태 정보 보여줘", "NSX edge 상태 보여줘",
                  "edge 상태 알려줘", "NSX edge 정보 보여줘", "엣지 정보 보여줘"):
            route = match_route(q)
            self.assertIsNotNone(route, q)
            self.assertEqual(route.key, "transport_nodes", q)

    def test_the_english_word_edge_with_the_korean_word_for_status(self):
        # "NSX Edge 상태 알려줘" had no route and the document fallback
        # answered with "NSX Edge bridge state is down" (2026-10-14).
        for sentence in ("NSX Edge 상태 알려줘", "Edge 상태 보여줘", "NSX Edge 노드 상태"):
            self.assertEqual(match_route(sentence).key, "transport_nodes", sentence)
        # A symptom sentence still goes to the documents.
        self.assertIsNone(match_route("NSX Edge bridge 상태가 down 이야"))

    def test_two_group_routes_beat_their_one_group_siblings(self):
        # "그룹" alone is the group list; with "속한 VM" it is the members.
        self.assertEqual(match_route("보안 그룹 목록").key, "groups")
        self.assertEqual(match_route("g-web 그룹에 속한 VM 목록").key, "group_members")
        self.assertEqual(match_route("방화벽 정책 목록").key, "security_policies")
        self.assertEqual(match_route("app-3tier 정책의 규칙").key, "security_rules")

    def test_vcenter_questions_do_not_match(self):
        for q in ("VM 목록 보여줘", "데이터스토어 여유 공간", "ESXi 호스트 목록",
                  "분산 스위치 목록 보여줘", "스냅샷 있는 VM"):
            self.assertIsNone(match_route(q), q)

    def test_every_route_has_a_name_column_first(self):
        for route in ROUTES:
            self.assertTrue(route.columns, route.key)
            self.assertIn(route.name_field, ("name", "node", "severity", "seq"))


class TestRows(unittest.TestCase):

    def test_segment_row_reads_the_gateway_off_the_path(self):
        row = segment_row(demo_dryrun.SEGMENTS[0])
        self.assertEqual(row["gateway"], "t1-prod")
        self.assertEqual(row["subnet"], "10.1.0.0/24")
        self.assertEqual(row["type"], "overlay")
        vlan = segment_row(demo_dryrun.SEGMENTS[-1])
        self.assertEqual(vlan["type"], "VLAN")
        self.assertEqual(vlan["vlan"], "100")

    def test_rule_row_names_groups_and_services(self):
        row = rule_row(demo_dryrun.RULES["p-app"][0])
        self.assertEqual((row["source"], row["destination"]), ("g-web", "g-app"))
        self.assertEqual(row["services"], "HTTP, HTTPS")
        self.assertEqual(rule_row(demo_dryrun.RULES["p-app"][2])["source"], "ANY")

    def test_group_criteria_in_one_line(self):
        self.assertIn("VirtualMachine.Tag EQUALS tier|web", group_row(demo_dryrun.GROUPS[0])["criteria"])
        self.assertIn("paths: seg-03", group_row(demo_dryrun.GROUPS[2])["criteria"])
        self.assertIn("ip: 192.168.110.0/24", group_row(demo_dryrun.GROUPS[3])["criteria"])

    def test_alarms_default_to_open_ones(self):
        rows = [alarm_row(a) for a in demo_dryrun.ALARMS]
        self.assertEqual(len(refine_alarms(rows, "알람 보여줘")), 2)
        self.assertEqual(len(refine_alarms(rows, "전체 알람 보여줘")), 3)
        self.assertEqual([r["severity"] for r in refine_alarms(rows, "critical 알람")], ["CRITICAL"])
        self.assertEqual(rows[0]["last_reported"][:4], "2026")


class TestShaping(unittest.TestCase):

    def test_headlines(self):
        self.assertEqual(korean_headline(19, None, 15), "전체 19개 중 15개를 표시합니다.")
        self.assertEqual(korean_headline(19, 1, 1), "전체 19개 중 1개가 해당합니다.")
        self.assertEqual(korean_headline(6, 2, 2, "대"), "전체 6대 중 2대가 해당합니다.")
        self.assertEqual(korean_headline(19, None, 4, start=15), "전체 19개 중 16~19번째를 표시합니다.")
        self.assertEqual(korean_headline(3, 0, 0), "전체 3개 중 0개가 해당합니다.")
        # What goes on is named on a later page only (#953 C-08).
        self.assertEqual(korean_headline(19, None, 4, start=15, subject="세그먼트"),
                         "세그먼트 이어서: 전체 19개 중 16~19번째를 표시합니다.")
        self.assertEqual(korean_headline(30, 20, 5, start=15, subject="알람"),
                         "알람 이어서: 전체 30개 중 해당 20개의 16~20번째를 표시합니다.")
        self.assertEqual(korean_headline(19, None, 15, subject="세그먼트"), "전체 19개 중 15개를 표시합니다.")

    def test_names_in_sentences(self):
        self.assertEqual(name_in_sentence("seg-web 세그먼트는 어느 게이트웨이에 붙어 있어?"), "seg-web")
        self.assertEqual(name_in_sentence("app-3tier 정책의 규칙 보여줘"), "app-3tier")
        self.assertEqual(name_in_sentence("Tier-1 게이트웨이 목록"), "")
        self.assertEqual(name_in_sentence("세그먼트 목록 보여줘"), "")
        self.assertEqual(name_in_sentence("T1-PROD 게이트웨이 정보"), "T1-PROD")

    def test_name_filter_prefers_exact(self):
        rows = [{"name": "seg-web"}, {"name": "seg-web-02"}]
        self.assertEqual(filter_by_name(rows, "seg-web"), [{"name": "seg-web"}])
        self.assertEqual(len(filter_by_name(rows, "WEB")), 2)
        self.assertEqual(filter_by_name(rows, "nothing"), [])

    def test_sort_and_top(self):
        rows = [{"name": "b", "n": 2}, {"name": "a", "n": 9}, {"name": "c", "n": 5}]
        self.assertEqual([r["name"] for r in apply_sort_top(rows, "n desc", 2)], ["a", "c"])
        self.assertEqual([r["name"] for r in apply_sort_top(rows, "name", 0)], ["a", "b", "c"])

    def test_a_table_fits_the_cap_by_shedding_columns_then_rows(self):
        rows = [{"name": f"seg-{n:03d}", "gateway": "t1-prod", "subnet": f"10.{n}.0.0/24",
                 "transport_zone": "tz-overlay", "type": "overlay", "vlan": ""} for n in range(40)]
        out = table_result(["name", "gateway", "subnet", "transport_zone", "type", "vlan"],
                           rows, 40, 900, {"headline": "x"})
        self.assertLessEqual(wire_len(out), 900)
        self.assertGreaterEqual(len(out["data"]["columns"]), 2)
        self.assertIn("rows; paste `table` as-is.", out["data"]["_note"])


class TestTheWholePath(unittest.TestCase):

    def setUp(self):
        self.svc = demo_dryrun.build()

    def test_a_list_pages_and_the_rest_continues_it(self):
        first = ask(self.svc, "세그먼트 목록 보여줘")
        self.assertEqual(first["headline"], "전체 19개 중 15개를 표시합니다.")
        self.assertEqual(first["next"][0], "나머지 보여줘")
        rest = ask(self.svc, "나머지 보여줘")
        self.assertEqual(rest["headline"], "세그먼트 이어서: 전체 19개 중 16~19번째를 표시합니다.")
        self.assertIn("seg-vlan100", rest["data"]["table"])
        self.assertNotIn("more", rest)      # no `more` key when nothing follows
        end = ask(self.svc, "나머지 보여줘")
        self.assertIn("목록의 끝", end["headline"])

    def test_the_rest_after_a_name_that_is_not_there_says_which_list_goes_on(self):
        # #953 C-08: "esx99 … 없습니다" and then "나머지 보여줘" was a count of nothing named -- the segments from two answers
        # back. The list goes on, as after any question that did not change it, and the first line says which.
        ask(self.svc, "세그먼트 목록 보여줘")
        self.assertIn("없습니다", ask(self.svc, "esx99 트랜스포트 노드 상태")["headline"])
        self.assertEqual(ask(self.svc, "나머지 보여줘")["headline"], "세그먼트 이어서: 전체 19개 중 16~19번째를 표시합니다.")

    def test_a_later_page_names_what_its_rows_are(self):
        # Each list cut after its first row. The load balancer's route has two tables: the members are not virtual servers.
        for question, said in (("Tier-1 게이트웨이 목록 보여줘", "Tier-1 게이트웨이 이어서: 전체 3개 중 2~3번째"),
                               ("트랜스포트 노드 상태 보여줘", "트랜스포트 노드 이어서: 전체 6대 중 2~6번째"),
                               ("전체 알람 보여줘", "알람 이어서: 전체 3개 중 2~3번째"),
                               ("로드밸런서 가상 서버 보여줘", "LB 가상 서버 이어서: 전체 2개 중 2~2번째"),
                               ("로드밸런서 풀 멤버 상태 보여줘", "LB 풀 멤버 이어서: 전체 4개 중 2~4번째")):
            with self.subTest(question):
                svc = demo_dryrun.build()
                ask(svc, question)
                svc.nsx.pages.move_to(1)
                self.assertTrue(ask(svc, "나머지 보여줘")["headline"].startswith(said))

    def test_a_page_cut_to_the_cap_names_its_list_and_counts_the_rows_it_shows(self):
        svc = demo_dryrun.build()
        first = ask(svc, "세그먼트 목록 보여줘")
        self.assertNotIn("이어서", first["headline"])
        svc.nsx.pages.move_to(2)
        svc.nsx.config.max_response_chars = 900
        rest = ask(svc, "나머지 보여줘")
        rows = len(rest["data"]["table"].split("\n")) - 2
        self.assertLess(rows, 15)
        self.assertEqual(rest["headline"], f"세그먼트 이어서: 전체 19개 중 3~{2 + rows}번째를 표시합니다.")

    def test_a_named_segment_is_one_row(self):
        out = ask(self.svc, "seg-web 세그먼트는 어느 게이트웨이에 붙어 있어?")
        self.assertEqual(out["resolved_name"], "seg-web")
        self.assertIn("| seg-web | t1-prod |", out["data"]["table"])
        self.assertNotIn("seg-app", out["data"]["table"])

    def test_an_unknown_name_says_so(self):
        out = ask(self.svc, "seg-xyz 세그먼트 정보")
        self.assertEqual(out["data"], [])
        self.assertIn("없습니다", out["headline"])

    def test_rules_need_a_policy_name(self):
        out = ask(self.svc, "방화벽 규칙 보여줘")
        self.assertIn("어느 정책", out["headline"])
        self.assertIn("app-3tier", out["candidates"])
        rules = ask(self.svc, "app-3tier 정책의 규칙 보여줘")
        self.assertTrue(rules["headline"].startswith("app-3tier 정책의 규칙 4개"))
        self.assertIn("| 10 | web-to-app |", rules["data"]["table"])

    def test_group_members_are_vms(self):
        out = ask(self.svc, "g-web 그룹에 속한 VM 목록")
        self.assertEqual(out["headline"], "g-web: VM 7대")
        self.assertIn("web-01", out["data"]["table"])

    def test_edge_nodes_are_narrowed_from_transport_nodes(self):
        out = ask(self.svc, "엣지 노드 상태 알려줘")
        self.assertEqual(out["headline"], "전체 6대 중 2대가 해당합니다.")
        self.assertIn("edge-01", out["data"]["table"])
        self.assertNotIn("esx09", out["data"]["table"])
        hosts = ask(self.svc, "호스트 트랜스포트 노드 상태")
        self.assertIn("| esx10.rainbow.lab | host | failed |", hosts["data"]["table"])

    def test_a_node_without_a_state_record_shows_a_dash_not_an_empty_cell(self):
        # 159 (2026-10-30): three hosts had no record under /transport-nodes/state; the empty
        # cell vanished in the model's table and all six were reported "success".
        import demo_dryrun
        kept = [s for s in demo_dryrun.STATES if s["transport_node_id"] not in ("tn-esx11", "tn-esx12")]
        with unittest.mock.patch.object(demo_dryrun, "STATES", kept):
            out = ask(demo_dryrun.build(cap=2800), "전송 노드 상태 이상 있어?")
        self.assertIn("| esx11.rainbow.lab | host | - |", out["data"]["table"])
        self.assertIn("2 node(s) have no state record", out["note"])

    def test_an_error_question_with_no_other_subject_is_the_alarm_list(self):
        # "지금 NSX 에 에러가있어?" answered "not a pinned question" on 159 (2026-10-30).
        from nsx_mcp.routes import match_route
        for q in ("지금 NSX 에 에러가있어?", "NSX 에 문제 있어?", "NSX 이상 없어?", "NSX 장애 있어?"):
            self.assertEqual(getattr(match_route(q), "key", None), "alarms", q)
        for q, key in (("전송 노드 상태 이상 있어?", "transport_nodes"), ("세그먼트에 문제가 있어?", "segments"),
                       ("BGP 이웃 상태 이상", "bgp_neighbors")):
            self.assertEqual(getattr(match_route(q), "key", None), key, q)
        out = ask(self.svc, "지금 NSX 에 에러가있어?")
        self.assertIn("| ", out["data"]["table"])
        # A's review of #146 (M1): "오류 난 거 있어?" went to the documents (KB 327765) -- wants_kb now reads it live.
        self.assertEqual(ask(self.svc, "NSX 에 오류 난 거 있어?")["used"]["query"], "alarms")
        # A's L1 on #150: where a live alarm is, even when the alert name reads as an error phrase.
        from nsx_mcp.kb import wants_kb
        self.assertFalse(wants_kb("Edge node is down 알람이 어떤 엣지에서 발생하지?"))
        self.assertTrue(wants_kb("Edge node is down 알람 조치 방법"))
        # A's H1 on #152: a pasted error line with "오류가 났어" stays the article.
        self.assertTrue(wants_kb("Failed to publish configuration 오류가 났어"))
        self.assertTrue(wants_kb("Transport node connectivity lost 에러 있어 해결 방법"))
        # sweep test questions (2026-11-02): how a feature behaves is a document even with live nouns in it.
        self.assertTrue(wants_kb("Tier-0 와 Tier-1 게이트웨이의 역할 차이"))
        self.assertTrue(wants_kb("NSX on DVPG 모드에서 분산 방화벽이 지원돼?"))
        self.assertFalse(wants_kb("너의 역할은?"))
        self.assertFalse(wants_kb("t1-prod 와 t1-dev 차이 보여줘"))

    def test_the_fleet_wide_network_topology_is_nsxs_picture(self):
        # Issue #94 item 3: "VCF 인프라 전체 네트워크 토폴로지 보여줘" was no_match ("vcf"/"인프라" excluded).
        from nsx_mcp.routes import match_route
        for q in ("VCF 인프라 전체 네트워크 토폴로지 보여줘", "인프라 네트워크 구성도", "전체 network topology"):
            self.assertEqual(getattr(match_route(q), "key", None), "topology", q)
        self.assertIsNone(match_route("VCF 인프라 전체 토폴로지 보여줘"))           # no "네트워크": the fleet picture
        out = ask(self.svc, "VCF 인프라 전체 네트워크 토폴로지 보여줘")
        self.assertEqual(out["used"]["query"], "topology")

    def test_cluster_status_headline(self):
        out = ask(self.svc, "NSX 매니저 클러스터 상태 알려줘")
        self.assertIn("STABLE", out["headline"])
        self.assertIn("9.1.1.0", out["headline"])

    def test_every_answer_fits_the_cap(self):
        for _, question, _ in demo_dryrun.QUESTIONS:
            out = ask(self.svc, question)
            self.assertLessEqual(wire_len(out), 2800, question)

    def test_a_vcenter_question_is_handed_to_vcenter(self):
        out = ask(self.svc, "분산 스위치 목록 보여줘")
        self.assertEqual(out.get("error"), "not_available_yet", out)
        self.assertIn("vCenter", out.get("owner", ""))

    def test_a_korean_sentence_off_the_table_never_reaches_the_search(self):
        # "Application 카테고리 정책만 보여줘" went to the index and called
        # /node/services/policy; the model told the user the session had
        # expired. The sentence now routes to the policies; one that still
        # matches nothing gets the list of what can be asked.
        out = ask(self.svc, "Application 카테고리 정책만 보여줘")
        self.assertEqual(out["used"]["query"], "security_policies", out)
        out = ask(self.svc, "브리지 프로파일 목록 보여줘")
        self.assertEqual(out.get("error"), "no_match", out)
        self.assertIn("물어볼 수 있는 것", out["suggested_reply"])
        self.assertTrue(out.get("next"))



class TestLabQA20261015(unittest.TestCase):
    """PAIS lab test, 2026-10-15 (bugs found by the operator, fixed on request)."""

    def test_gateways_and_segments_together_answer_both(self):
        for q in ("T0, T1 게이트웨이 정보와 세그먼트 보여줘", "게이트웨이랑 세그먼트 목록",
                  "show gateways and segments"):
            with self.subTest(q=q):
                self.assertEqual(match_route(q).key, "gateways_segments")
        self.assertEqual(match_route("seg-web 세그먼트는 어느 게이트웨이에 붙어 있어?").key, "segments")
        self.assertEqual(match_route("세그먼트 목록 보여줘").key, "segments")
        self.assertEqual(match_route("Tier-1 게이트웨이 목록").key, "tier1s")

    def test_most_severe_sorts_instead_of_filtering(self):
        from nsx_mcp.routes import refine_alarms
        from nsx_mcp.shape import apply_sort_top
        rows = [{"severity": "MEDIUM", "status": "OPEN"}, {"severity": "CRITICAL", "status": "OPEN"},
                {"severity": "LOW", "status": "OPEN"}, {"severity": "HIGH", "status": "RESOLVED"}]
        worst = refine_alarms(rows, "가장 심각한 NSX 알람 원인이 뭐야?")
        self.assertEqual(len(worst), 3)                          # open ones, every severity
        ordered = apply_sort_top(worst, "severity", 0)
        self.assertEqual([r["severity"] for r in ordered], ["CRITICAL", "MEDIUM", "LOW"])
        self.assertEqual([r["severity"] for r in refine_alarms(rows, "심각한 알람 보여줘")], ["CRITICAL"])
        self.assertEqual([r["severity"] for r in refine_alarms(rows, "high 알람")], [])

    def test_segment_names_and_segment_gateways_stay_with_segments(self):
        # t0/t1 inside a name, or a segment's own gateway column (QA 2026-10-15).
        for q in ("seg-t1-web 세그먼트 상세", "vlan-t0-uplink 세그먼트 보여줘", "edge-t1 세그먼트",
                  "T0 업링크 세그먼트 보여줘", "seg-web 세그먼트의 게이트웨이 알려줘",
                  "세그먼트 게이트웨이 IP 알려줘", "NSX segments and their gateway",
                  "t1-avi-mgmt 에 붙은 세그먼트", "t1-tenant-01 게이트웨이에 연결된 세그먼트"):
            with self.subTest(q=q):
                self.assertEqual(match_route(q).key, "segments")

if __name__ == "__main__":
    unittest.main()


class TestEdgeBgpAndDfwPath(unittest.TestCase):
    """The three questions from the 2026-10-07 demo list that the first
    build sent to VCF Operations or could not answer."""

    def setUp(self):
        self.svc = demo_dryrun.build()

    def test_edge_cpu_and_bgp_in_one_table(self):
        out = ask(self.svc, "NSX Edge 노드별 CPU 사용률과 BGP 피어 상태를 알려줘")
        self.assertEqual(out["used"]["query"], "edge_status", out)
        table = out["data"]["table"]
        self.assertIn("| edge-01 | 3% | 12% | 40% | 0.42 | 30% | 12d 3h | 1/2 ESTABLISHED (192.168.100.2 CONNECT) |", table)
        self.assertIn("BGP 피어 3개 중 2개 ESTABLISHED", out["headline"])

    def test_the_table_says_whose_reading_it_is(self):
        # CPU 8.9 % in Operations and 4 % here for one node (159 lab, 2026-11-19): the headline says which is which.
        for q in ("NSX Edge 노드별 CPU 사용률과 BGP 피어 상태를 알려줘", "엣지 노드 CPU 사용률 보여줘"):
            with self.subTest(q):
                out = ask(self.svc, q)
                self.assertIn("NSX Manager 가 지금 읽은 한 시점(snapshot)", out["headline"])
                self.assertIn("Operations 의 5분 원본·평균과 기준이 달라", out["headline"])
                self.assertIn("a snapshot", out["note"])

    def test_edge_cpu_alone_has_no_bgp_column(self):
        out = ask(self.svc, "엣지 노드 CPU 사용률 보여줘")
        self.assertEqual(out["used"]["query"], "edge_status", out)
        self.assertNotIn("bgp", out["data"]["columns"])

    def test_bgp_peers_name_the_edge_not_its_id(self):
        out = ask(self.svc, "BGP 피어 상태 보여줘")
        self.assertEqual(out["used"]["query"], "bgp_neighbors", out)
        self.assertIn("| edge-01 | 192.168.100.2 | 65000 | CONNECT |", out["data"]["table"])
        self.assertNotIn("tn-edge1", out["data"]["table"])

    def test_two_named_vms_get_the_rules_between_them(self):
        out = ask(self.svc, "web-01 과 db-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        self.assertEqual(out["used"]["query"], "dfw_between", out)
        self.assertIn("DROP/REJECT 1개", out["headline"])
        self.assertIn("| app-3tier | 30 | deny-db-in | ANY | g-db | ANY | DROP | web-01->db-01 |", out["data"]["table"])

    def test_a_policy_named_block_rules_is_still_a_rules_question(self):
        out = ask(self.svc, "Default Malicious IP Block Rules 정책의 규칙 보여줘")
        self.assertEqual(out["used"]["query"], "security_rules", out)

    def test_without_names_it_asks_for_them(self):
        out = ask(self.svc, "VM 두 대가 통신이 안 되는데 분산 방화벽 규칙 때문인지 확인해줘")
        self.assertEqual(out["used"]["query"], "dfw_between", out)
        self.assertEqual(out["data"], [])
        self.assertIn("이름을 알려 주세요", out["headline"])

    def test_names_nsx_does_not_know_are_reported_not_asked_for_again(self):
        # "bvx-dev 과 bvx-mcp 이 통신이 안 되는데 …" named two VMs the NSX
        # fabric does not list and got "이름을 알려 주세요" (2026-10-16).
        out = ask(self.svc, "bvx-dev 과 bvx-mcp 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        self.assertEqual(out["used"]["query"], "dfw_between", out)
        self.assertIn("'bvx-dev' · 'bvx-mcp' 가 없습니다", out["headline"])
        self.assertIn("분산 방화벽이 적용되지 않", out["headline"])
        self.assertIn("bvx-dev 는 어느 호스트에서 돌고 있어?", out["next"])
        self.assertNotIn("이름을 알려 주세요", out["headline"])

    def test_one_known_one_unknown_says_which(self):
        out = ask(self.svc, "web-01 과 bvx-mcp 가 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        self.assertIn("'bvx-mcp' 가 없습니다 ('web-01' 는 있음)", out["headline"])

    def test_a_glued_particle_still_names_the_vms(self):
        out = ask(self.svc, "web-01과 db-01이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        self.assertEqual(out["used"]["query"], "dfw_between", out)
        self.assertIn("DROP/REJECT 1개", out["headline"])


class TestEdgeClusterMembers(unittest.TestCase):
    """"EC-01 엣지 클러스터에는 2개의 가상 머신(VIRTUAL_MACHINE) 보여줘" got the
    cluster's own row (members: 2) instead of the two member edge nodes
    (2026-10-08)."""

    def setUp(self):
        import demo_dryrun
        from nsx_mcp.config import Config
        from nsx_mcp.spec_index import ApiIndex
        from nsx_mcp.tools import ToolService
        self.demo = demo_dryrun
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                     lean_tools=True, read_only=True, spec_source="/nonexistent")
        self.svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())

    def _ask(self, sentence):
        import asyncio
        from nsx_mcp.tools import slim_result
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_a_named_cluster_lists_its_nodes_even_beside_another_name_like_token(self):
        out = self._ask("edge-cluster-01 엣지 클러스터에는 2개의 가상 머신(VIRTUAL_MACHINE) 보여줘")
        self.assertEqual(out["used"]["query"], "edge_cluster_members", out)
        self.assertIn("| edge-01 | edge-cluster-01 |", out["data"]["table"])
        self.assertIn("| edge-02 |", out["data"]["table"])
        self.assertIn("멤버 노드 2대", out["headline"])

    def test_an_unknown_cluster_is_said_so_with_the_real_names(self):
        out = self._ask("EC-99 엣지 클러스터는 어떤 노드로 구성돼 있어?")
        self.assertIn("없습니다", out["headline"])
        self.assertIn("edge-cluster-01", out.get("candidates", []))

    def test_the_cluster_list_still_answers_the_list_question(self):
        out = self._ask("엣지 클러스터 목록 보여줘")
        self.assertEqual(out["used"]["query"], "edge_clusters", out)


class TestOpsOfferUnderEdgeStatus(unittest.TestCase):
    """The edge-status answer offers the precise CPU figure from VCF
    Operations, which sits on the same agent (2026-10-08)."""

    def _svc(self):
        import demo_dryrun
        from nsx_mcp.config import Config
        from nsx_mcp.spec_index import ApiIndex
        from nsx_mcp.tools import ToolService
        demo_dryrun.NODE_STATUS["tn-edge1"] = {"cpu_cores": 4, "mem_total": 32_000_000, "mem_used": 19_000_000,
                                               "load_average": [0.27, 0.3, 0.3], "uptime": 1000 * 86400 * 16,
                                               "file_systems": [{"mount": "/", "total": 19509484, "used": 5084340}]}
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                     lean_tools=True, read_only=True, spec_source="/nonexistent")
        return ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())

    def _ask(self, svc, sentence):
        import asyncio
        from nsx_mcp.tools import slim_result
        return slim_result(asyncio.run(svc.query(request=sentence, limit=15)))

    def test_estimated_cpu_is_named_and_the_ops_figure_offered(self):
        svc = self._svc()
        out = self._ask(svc, "NSX Edge 노드별 CPU 사용률과 BGP 피어 상태를 알려줘")
        self.assertIn("load/cores", out["headline"])
        self.assertIn("| edge-01 | 7% |", out["data"]["table"])
        self.assertNotIn("cpu_dpdk", out["data"]["table"])
        self.assertEqual(out["next"][0], "VCF Operations 에서 edge-01 CPU 사용률 알려줘", out["next"])
        later = self._ask(svc, "세그먼트 목록 보여줘")
        self.assertFalse([n for n in later["next"] if "VCF Operations" in n], later["next"])
