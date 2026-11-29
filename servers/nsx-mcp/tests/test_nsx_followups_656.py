"""#656 follow-up batch: five rows of the NSX tracker, each a sentence that came back wrong or empty.

N-23 (#222)  "<알람 이름> 알람 정보 상세 보여줘" was the same six columns with fewer rows -- no Description, no
             Recommended Action -- and an alarm whose own name holds "High" was filtered as severity HIGH.
N-25 (#224)  "NSX Edge HA 상태가 어때?" had no route: one document with the bundle, "no pinned question" without.
N-07 (#538)  a vCenter object id asked as a policy or a group: "'dvportgroup-4544' 이름의 정책(은)는 없습니다".
N-10 (#561)  "NSX 매니저 NTP 서버가 vCenter 랑 같은지" answered the manager cluster status, no NTP in it.
N-12 (#372)  "Reflexive-NAT 설정된 T0 있어?" answered "전체 1개입니다"; "No-SNAT 규칙 있어?" asked which DFW policy.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_nsx_followups_656
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp.routes import match_route                    # noqa: E402
from nsx_mcp.shape import wire_len                        # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402

CAPS = (2800, 1500, 1000)          # the default, and the two narrower caps the labs run with


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=kw.pop("limit", 15), **kw)))


def key_of(sentence):
    route = match_route(sentence)
    return route.key if route else None


def alarm(n, event="Certificate Expiration Approaching", node="nsx-mgr-01", **more):
    base = {"id": f"x{n}", "severity": "MEDIUM", "feature_name": "certificates", "feature_display_name": "Certificates",
            "event_type": event.lower().replace(" ", "_"), "event_type_display_name": event,
            "node_display_name": node, "status": "OPEN", "last_reported_time": 1791200000000 + n}
    base.update(more)
    return base


class TestAlarmDetail(unittest.TestCase):
    """N-23."""

    def setUp(self):
        self.svc = demo_dryrun.build()

    def test_an_alarm_named_in_the_sentence_with_상세_answers_its_description_and_recommended_action(self):
        out = ask(self.svc, "Manager CPU Usage Very High 알람 정보 상세 보여줘")
        self.assertEqual(out["used"]["query"], "alarms")
        self.assertIn("알람 1건의 상세", out["headline"])
        wanted = demo_dryrun.ALARMS[0]
        self.assertIn(wanted["description"], out["reply"])
        self.assertIn(wanted["recommended_action"], out["reply"])
        self.assertIn(wanted["kb_article"], out["reply"])
        self.assertIn("192.168.201.11", out["reply"])
        self.assertNotIn("Certificate Expiration", out["reply"])       # the other open alarm is not in this answer

    def test_the_same_question_in_other_words_gets_the_same_card(self):
        for q in ("Manager CPU Usage Very High 알람 자세히 보여줘", "Manager CPU Usage Very High 알람 권장 조치 알려줘",
                  "manager_cpu_usage_very_high 알람 상세", "Manager CPU Usage Very High alarm details",
                  "nsx-mgr-01 에서 발생한 Manager CPU Usage Very High 알람 정보 상세 보여줘"):
            out = ask(demo_dryrun.build(), q)
            self.assertIn(demo_dryrun.ALARMS[0]["recommended_action"], out.get("reply", ""), q)
            self.assertNotIn("Certificate Expiration", out.get("reply", ""), q)

    def test_the_name_the_model_lifted_into_name_gets_the_card_too(self):
        # main: "'Manager CPU Usage Very High' 알람(은)는 있지만 질문의 조건에 맞지 않습니다" -- "High" read as a severity.
        out = ask(self.svc, "Manager CPU Usage Very High 알람 정보 상세 보여줘", name="Manager CPU Usage Very High")
        self.assertIn(demo_dryrun.ALARMS[0]["recommended_action"], out["reply"])

    def test_a_severity_word_inside_the_alarms_own_name_is_not_a_severity_filter(self):
        # main: "조건에 맞는 열린 알람 0개" over the CRITICAL alarm the sentence names.
        out = ask(self.svc, "Manager CPU Usage Very High 알람 보여줘")
        self.assertEqual(out["headline"], "전체 3개 중 1개가 해당합니다.")
        self.assertIn("| CRITICAL |", out["data"]["table"])

    def test_a_severity_word_outside_any_alarm_name_still_filters(self):
        out = ask(self.svc, "high 알람 보여줘")
        self.assertIn("조건에 맞는 열린 알람 0개", out["headline"])      # the only HIGH alarm is resolved
        out = ask(demo_dryrun.build(), "critical 알람만 보여줘")
        self.assertEqual(out["headline"], "전체 3개 중 1개가 해당합니다.")

    def test_a_field_the_api_left_empty_is_said_to_be_empty_and_never_filled_in(self):
        out = ask(self.svc, "Certificate Expiration Approaching 알람 정보 상세 보여줘")
        self.assertIn("Certificate cert-api is approaching expiration.", out["reply"])
        self.assertIn("**권장 조치(Recommended Action):** (NSX API 가 준 권장 조치 없음)", out["reply"])
        self.assertNotIn("KB:", out["reply"])

    def test_alarms_with_no_text_at_all_keep_the_table_and_say_why(self):
        bare = [alarm(1), alarm(2, event="Password Expiration Approaching")]
        with mock.patch.object(demo_dryrun, "ALARMS", bare):
            out = ask(self.svc, "NSX 알람 상세 보여줘")
        self.assertNotIn("reply", out)
        self.assertIn("| MEDIUM |", out["data"]["table"])
        self.assertIn("설명·권장 조치 문구를 주지 않아", out["headline"])

    def test_an_action_word_with_no_alarm_pointed_at_is_not_a_request_for_cards(self):
        # Without the documents these land on the alarm list by "장애"/"오류": cards of unrelated alarms would answer a
        # how-to about something else. They stay what they were on main.
        for q in ("ESXi 호스트 접속 장애 조치 방법 알려줘", "vCenter 업그레이드 오류 조치 방법"):
            out = ask(demo_dryrun.build(), q)
            self.assertNotIn("reply", out, q)
            self.assertEqual(out["headline"], "전체 3개 중 2개가 해당합니다.", q)

    def test_two_or_three_alarms_are_each_a_card(self):
        out = ask(self.svc, "NSX 알람 상세 보여줘")
        self.assertIn("알람 2건의 상세", out["headline"])
        self.assertEqual(out["reply"].count("### "), 2)

    def test_more_than_three_alarms_stay_a_table_with_a_question_that_narrows_to_cards(self):
        many = [alarm(n, description=f"Certificate cert-{n} is approaching expiration.",
                      recommended_action="Replace the certificate.") for n in range(1, 4)]
        many += [alarm(n, event="Password Expiration Approaching", node=f"edge-0{n}",
                       description="The password is about to expire.", recommended_action="Change the password.")
                 for n in range(4, 6)]
        with mock.patch.object(demo_dryrun, "ALARMS", many):
            out = ask(self.svc, "NSX 알람 상세 보여줘")
            self.assertEqual(out["headline"], "전체 5개입니다. 설명·권장 조치는 알람을 3건 이하로 좁혀 물으면 나옵니다.")
            self.assertEqual(out["data"]["columns"], ["severity", "feature", "event", "node", "last_reported", "status"])
            chip = out["next"][0]
            self.assertTrue(chip.endswith("알람 상세 보여줘"), chip)
            narrowed = ask(self.svc, chip)                 # the chip is a question this server answers with cards
            self.assertIn("의 상세", narrowed["headline"], chip)
            self.assertLessEqual(narrowed["reply"].count("### "), 3)

    def test_the_narrowing_chip_is_one_that_comes_back_to_the_alarm_cards(self):
        # R713-3: an alarm named after a CPU went to edge_status; the chip skips it for the next alarm that does narrow.
        many = [alarm(1, event="Edge Datapath CPU Very High", node="edge-02", severity="CRITICAL",
                      description="CPU is very high.", recommended_action="Check the load.")]
        many += [alarm(1, event="Edge Datapath CPU Very High", node="edge-02", severity="CRITICAL", id="x1b")]
        many += [alarm(n, description=f"Certificate cert-{n} is approaching expiration.",
                       recommended_action="Replace the certificate.") for n in range(2, 4)]
        many += [alarm(n, event="Password Expiration Approaching", node="edge-01") for n in range(4, 6)]
        self.assertNotEqual(key_of("edge-02 에서 발생한 Edge Datapath CPU Very High 알람 상세 보여줘"), "alarms")
        with mock.patch.object(demo_dryrun, "ALARMS", many):
            out = ask(self.svc, "NSX 알람 상세 보여줘")
            chips = [c for c in out["next"] if c.endswith("알람 상세 보여줘")]
            self.assertTrue(chips, out["next"])
            for chip in chips:
                self.assertEqual(key_of(chip), "alarms", chip)
                self.assertNotIn("CPU", chip)

    def test_a_chip_that_would_return_the_same_table_is_not_offered(self):
        same = [alarm(n, description=f"Certificate cert-{n} is approaching expiration.") for n in range(1, 6)]
        with mock.patch.object(demo_dryrun, "ALARMS", same):
            out = ask(self.svc, "NSX 알람 상세 보여줘")
        self.assertFalse(any("상세" in chip for chip in out["next"]), out["next"])
        self.assertIn("3건 이하로 좁혀", out["headline"])

    def test_one_long_alarm_fits_every_cap_and_loses_its_description_before_its_recommended_action(self):
        action = "Step: " + "check the account and unlock it. " * 12
        long = [alarm(1, event="Node User Account HTTP Status Locked",
                      description="Node local user account is temporarily locked. " * 60, recommended_action=action.strip())]
        for cap in CAPS:
            with mock.patch.object(demo_dryrun, "ALARMS", long):
                out = ask(demo_dryrun.build(cap), "Node User Account HTTP Status Locked 알람 정보 상세 보여줘")
            self.assertLessEqual(wire_len(out), cap, cap)
            self.assertIn("이하 생략", out["reply"], cap)
            self.assertIn("응답 상한에 맞춰 줄였습니다", out["headline"], cap)
            if cap >= 1500:
                self.assertIn(action.strip(), out["reply"], cap)       # the action is whole; only the description was cut

    def test_three_long_alarms_that_do_not_fit_are_a_table_not_three_cut_cards(self):
        long = [alarm(n, event=f"Long Event {n}", description="x " * 700, recommended_action="y " * 200) for n in range(1, 4)]
        for cap in CAPS:
            with mock.patch.object(demo_dryrun, "ALARMS", long):
                out = ask(demo_dryrun.build(cap), "NSX 알람 상세 보여줘")
            self.assertLessEqual(wire_len(out), cap, cap)
            self.assertNotIn("reply", out, cap)

    def test_the_cards_fit_the_narrower_caps(self):
        for cap in CAPS:
            for q in ("Manager CPU Usage Very High 알람 정보 상세 보여줘", "NSX 알람 상세 보여줘"):
                out = ask(demo_dryrun.build(cap), q)
                self.assertLessEqual(wire_len(out), cap, (cap, q))

    def test_the_rest_after_a_card_is_the_end_not_the_list_before_it(self):
        ask(self.svc, "세그먼트 목록 보여줘")
        ask(self.svc, "Manager CPU Usage Very High 알람 정보 상세 보여줘")
        rest = ask(self.svc, "나머지 보여줘")
        self.assertIn("목록의 끝", rest["headline"])

    def test_the_plain_alarm_list_and_the_cause_table_are_as_before(self):
        out = ask(self.svc, "열린 알람 보여줘")
        self.assertEqual(out["headline"], "전체 3개 중 2개가 해당합니다.")
        self.assertEqual(out["data"]["columns"], ["severity", "feature", "event", "node", "last_reported", "status"])
        self.assertNotIn("threshold", out["data"]["table"])               # the description is no table column
        cause = ask(demo_dryrun.build(), "NSX 알람 원인 알려줘")
        self.assertIn("summary", cause["data"]["columns"])


class TestEdgeHa(unittest.TestCase):
    """N-25."""

    ASKED = ("NSX Edge HA 상태가 어때?", "Edge HA 상태가 어때?", "엣지 HA 상태 보여줘", "엣지 이중화 구성 보여줘",
             "Edge failover 모드 보여줘", "엣지 Active/Standby 구성")
    # A how-to, a concept, a history, another product's HA, one named node, a tunnel: each where it fell on main.
    NOT_THIS = {"Edge HA 구성 방법": None, "Edge HA 가 뭐야?": None, "vSphere HA 상태": None,
                "edge-01 HA 관계 상태": None, "Tier-0 게이트웨이 HA 경로": "tier0s", "Tier-0 HA 모드 보여줘": "tier0s",
                "엣지 노드 failover 이력": "transport_nodes", "엣지 노드 상태 알려줘": "transport_nodes",
                "엣지 클러스터 멤버 노드 보여줘": "edge_cluster_members", "엣지 클러스터 목록 보여줘": "edge_clusters",
                "Edge HA 페일오버 알람 있어?": "alarms"}

    def test_the_ha_question_has_a_route(self):
        for q in self.ASKED:
            self.assertEqual(key_of(q), "edge_ha", q)

    def test_the_neighbours_keep_theirs(self):
        for q, key in self.NOT_THIS.items():
            self.assertEqual(key_of(q), key, q)

    def test_the_answer_is_the_members_with_their_state_and_each_gateways_ha_mode(self):
        out = ask(demo_dryrun.build(), "NSX Edge HA 상태가 어때?")
        self.assertEqual(out["used"]["query"], "edge_ha")
        self.assertIn("엣지 클러스터 1개 · 멤버 노드 2대", out["headline"])
        self.assertIn("Tier-0 1개 [ACTIVE_STANDBY · NON_PREEMPTIVE]", out["headline"])
        self.assertIn("| edge-cluster-01 | edge-01 | success |", out["reply"])
        self.assertIn("| t0-mgmt | ACTIVE_STANDBY | NON_PREEMPTIVE |", out["reply"])
        self.assertIn("- ACTIVE_STANDBY · NON_PREEMPTIVE: 3개", out["reply"])

    def test_which_node_is_active_now_is_said_to_be_not_read(self):
        out = ask(demo_dryrun.build(), "Edge HA 상태가 어때?")
        self.assertIn("지금 어느 노드가 Active·Standby 인지와 페일오버 이력은 이 답에 없습니다", out["headline"])
        self.assertNotRegex(out["reply"], r"(?i)\bactive\b(?!_)")       # no node is called active anywhere in the tables
        self.assertIn("NOT read", out["note"])

    def test_a_member_whose_configuration_failed_is_in_the_headline(self):
        states = [dict(s) for s in demo_dryrun.STATES]
        for s in states:
            if s["transport_node_id"] == "tn-edge1":
                s["state"] = "failed"
            if s["transport_node_id"] == "tn-edge2":
                s["maintenance_mode_state"] = "ENABLED"
        with mock.patch.object(demo_dryrun, "STATES", states):
            out = ask(demo_dryrun.build(), "Edge HA 상태가 어때?")
        self.assertIn("멤버 노드 2대 (failed 1, 유지보수 1)", out["headline"])
        self.assertIn("| edge-cluster-01 | edge-02 | success | ENABLED |", out["reply"])

    def test_a_member_with_no_state_record_is_unknown_not_success(self):
        states = [s for s in demo_dryrun.STATES if s["transport_node_id"] != "tn-edge2"]
        with mock.patch.object(demo_dryrun, "STATES", states):
            out = ask(demo_dryrun.build(), "Edge HA 상태가 어때?")
        self.assertIn("(상태 미확인 1)", out["headline"])
        self.assertIn("| edge-cluster-01 | edge-02 | - |", out["reply"])

    def test_it_is_five_reads_and_no_more(self):
        svc = demo_dryrun.build()
        ask(svc, "Edge HA 상태가 어때?")
        self.assertEqual(sorted(svc.client.calls), sorted([
            "/api/v1/edge-clusters", "/api/v1/transport-nodes", "/api/v1/transport-nodes/state",
            "/policy/api/v1/infra/tier-0s", "/policy/api/v1/infra/tier-1s"]))

    def test_it_fits_every_cap_even_with_many_members_and_gateways(self):
        clusters = [{"id": f"ec-{c}", "display_name": f"edge-cluster-{c:02d}",
                     "members": [{"transport_node_id": f"tn-e{c}-{m}"} for m in range(8)]} for c in range(6)]
        nodes = [{"id": f"tn-e{c}-{m}", "display_name": f"edge-node-{c:02d}-{m:02d}.rainbow.lab",
                  "node_deployment_info": {"resource_type": "EdgeNode"}} for c in range(6) for m in range(8)]
        states = [{"transport_node_id": n["id"], "state": "success"} for n in nodes]
        t0 = [{"id": f"t0-{n}", "display_name": f"tier0-gateway-{n:02d}", "ha_mode": "ACTIVE_ACTIVE"} for n in range(12)]
        for cap in CAPS:
            with mock.patch.object(demo_dryrun, "EDGE_CLUSTERS", clusters), mock.patch.object(demo_dryrun, "NODES", nodes), \
                    mock.patch.object(demo_dryrun, "STATES", states), mock.patch.object(demo_dryrun, "T0", t0):
                out = ask(demo_dryrun.build(cap), "Edge HA 상태가 어때?")
            self.assertLessEqual(wire_len(out), cap, cap)
            self.assertIn("엣지 클러스터 6개 · 멤버 노드 48대", out["headline"], cap)
            self.assertIn("이 답에 없습니다", out["headline"], cap)
            if "| cluster |" in out.get("reply", ""):
                self.assertRegex(out["reply"], r"\(\d+/48 표시\)", cap)       # a cut table says it is cut

    def test_a_cluster_name_no_cluster_carries_is_said_not_ignored(self):
        out = ask(demo_dryrun.build(), "엣지 HA 상태", name="edge-cluster-99")
        self.assertEqual(out["headline"], "'edge-cluster-99' 이름의 엣지 클러스터는 없습니다.")
        self.assertEqual(out["candidates"], ["edge-cluster-01"])

    # R713-1: an HA word that only describes the situation leaves the sentence where it was before the route.
    MODIFIER = {"엣지 standby 노드 CPU 사용률": "edge_status", "edge failover 후 BGP 피어 상태": "edge_status",
                "엣지 이중화 노드 메모리 사용량": "edge_status", "엣지 failover 후 세그먼트 상태": "segments",
                "Edge HA 세그먼트 목록": "segments", "Edge HA 포함 NSX 현황": "nsx_overview",
                "change edge ha mode": None, "what is edge ha": None, "Edge HA heartbeat 간격": None,
                "Edge HA 활성화": None, "엣지 standby 가 down 이야": None, "Edge HA split brain": None,
                "Edge HA failover 얼마나 걸려": None, "Edge active-active 에서 stateful 서비스 되나": None,
                "엣지 HA 인증서 만료": None}

    def test_an_ha_word_used_as_a_modifier_leaves_the_sentence_where_it_was(self):
        for q, key in self.MODIFIER.items():
            self.assertEqual(key_of(q), key, q)

    def test_a_tier0_named_with_the_ha_question_narrows_to_that_gateway(self):
        for kw in ({}, {"name": "t0-mgmt"}):
            out = ask(demo_dryrun.build(), "t0-mgmt Edge HA 상태", **kw)
            self.assertTrue(out["headline"].startswith("'t0-mgmt' 은 Tier-0 게이트웨이라"), (kw, out["headline"]))
            self.assertIn("| t0-mgmt | ACTIVE_STANDBY | NON_PREEMPTIVE |", out["reply"])

    def test_a_member_node_named_narrows_to_its_row(self):
        out = ask(demo_dryrun.build(), "Edge HA 상태", name="edge-01")
        self.assertTrue(out["headline"].startswith("'edge-01' 은 엣지 노드라"), out["headline"])
        self.assertIn("| edge-cluster-01 | edge-01 |", out["reply"])
        self.assertNotIn("| edge-02 |", out["reply"])

    def test_the_topic_lifted_into_name_is_no_name(self):
        for name in ("Edge HA", "HA", "NSX Edge", "Active/Standby", "Edge HA status"):
            out = ask(demo_dryrun.build(), "Edge HA 상태", name=name)
            self.assertTrue(out["headline"].startswith("Edge HA 구성 — 엣지 클러스터 1개"), (name, out["headline"]))

    def test_a_name_that_is_nothing_here_shows_everything_and_says_so(self):
        out = ask(demo_dryrun.build(), "Edge HA 상태", name="foo-01")
        self.assertTrue(out["headline"].startswith("'foo-01' 은 엣지 클러스터·Tier-0·Tier-1·엣지 노드 이름에 없어 전체를"),
                        out["headline"])

    def test_a_vcf_style_tier0_named_after_its_edge_cluster_is_that_gateway(self):
        # R713b-1: "sfo-m01-ec01-t0-gw01" reads as a cluster's name; it is looked up exactly before "no such cluster".
        t0 = [dict(demo_dryrun.T0[0], id="sfo-m01-ec01-t0-gw01", display_name="sfo-m01-ec01-t0-gw01")]
        with mock.patch.object(demo_dryrun, "T0", t0):
            out = ask(demo_dryrun.build(), "sfo-m01-ec01-t0-gw01 Edge HA 상태")
        self.assertTrue(out["headline"].startswith("'sfo-m01-ec01-t0-gw01' 은 Tier-0 게이트웨이라"), out["headline"])

    def test_a_tier1_named_shows_its_own_mode(self):
        out = ask(demo_dryrun.build(), "Edge HA 상태", name="t1-prod")
        self.assertTrue(out["headline"].startswith("'t1-prod' 은 Tier-1 게이트웨이라"), out["headline"])
        self.assertIn("- t1-prod: ACTIVE_STANDBY · NON_PREEMPTIVE", out["reply"])

    def test_a_narrowed_node_states_only_its_own_row(self):
        # R713b-2: edge-02 pending and in maintenance; asked about edge-01, the headline said "(pending 1, 유지보수 1)".
        states = [dict(x) for x in demo_dryrun.STATES]
        for x in states:
            if x["transport_node_id"] == "tn-edge2":
                x["state"] = "pending"
                x["maintenance_mode_state"] = "ENABLED"
        with mock.patch.object(demo_dryrun, "STATES", states):
            out = ask(demo_dryrun.build(), "Edge HA 상태", name="edge-01")
        self.assertIn("멤버 노드 1대 (구성 적용 모두 success)", out["headline"])

    def test_an_unread_table_is_not_a_name_that_is_not_there(self):
        # R713b-2: Tier-0 503 and name=t0-mgmt said "이름에 없어" -- the table was not read (rule 1).
        class Down(demo_dryrun.FakeNsx):
            async def send(self, prepared):
                if prepared.url.split("?")[0].endswith("/infra/tier-0s"):
                    self.calls.append("tier-0s 503")
                    return 503, {"error_message": "unavailable"}, {}
                return await super().send(prepared)
        with mock.patch.object(demo_dryrun, "FakeNsx", Down):
            svc = demo_dryrun.build()
        out = ask(svc, "Edge HA 상태", name="t0-mgmt")
        self.assertIn("'t0-mgmt' 이 무엇인지 확인하지 못해(Tier-0 읽지 못함)", out["headline"])

    def test_the_asking_words_operators_use_are_taken_and_what_is_stays_a_document(self):
        for q in ("엣지 HA 상태 조회해줘", "NSX Edge HA 상태 점검", "엣지 HA 상태 체크해줘", "check edge HA status",
                  "show me the edge HA status", "What is the Edge HA status?", "NSX 에서 Edge HA 상태 보여줘",
                  "엣지 failover 상태 확인",
                  # R713c-1: particle chains and a few more asking words.
                  "엣지 HA 상태는요?", "엣지 HA 도 보여줘", "엣지 HA 상태도 보여줘", "엣지 HA 모드도 알려줘", "엣지 HA 는요?",
                  "NSX Edge HA 상태는요?", "엣지 HA 상태 보여줄래?", "current edge HA status"):
            self.assertEqual(key_of(q), "edge_ha", q)
        for q, key in (("what is edge ha", None), ("Tier-1 엣지 HA 상태", "tier1s"), ("Edge HA 구성도 보여줘", None)):
            self.assertEqual(key_of(q), key, q)

    def test_the_rest_after_it_is_the_end_not_the_list_before_it(self):
        svc = demo_dryrun.build()
        ask(svc, "세그먼트 목록 보여줘")
        ask(svc, "Edge HA 상태가 어때?")
        self.assertIn("목록의 끝", ask(svc, "나머지 보여줘")["headline"])


class TestVcenterObjectIdAsAPolicyOrGroup(unittest.TestCase):
    """N-07."""

    def test_a_port_group_id_asked_as_a_policy_is_said_to_be_vcenters_id(self):
        out = ask(demo_dryrun.build(), "dvportgroup-4544 포트그룹에 걸린 방화벽 규칙")
        self.assertTrue(out["headline"].startswith("'dvportgroup-4544' 는 vCenter 의 개체 번호(분산 포트그룹)이지 NSX 정책 이름이 아닙니다."))
        self.assertEqual(out["next"][0], "세그먼트 목록 보여줘")
        self.assertNotIn("없습니다", out["headline"])

    def test_the_same_id_asked_as_a_group_too(self):
        for q in ("dvportgroup-4544 에 붙은 VM 끼리 통신이 안 돼", "dvportgroup-4544 그룹 멤버 VM", "domain-c8 그룹에 속한 VM 목록"):
            out = ask(demo_dryrun.build(), q)
            self.assertIn("vCenter 의 개체 번호", out["headline"], q)
            self.assertIn("NSX 그룹 이름이 아닙니다", out["headline"], q)

    def test_names_that_only_look_like_an_id_keep_the_plain_answer(self):
        # #502 QA: "datastore1" is a local datastore's name and a VM can be called "network-01".
        for q, name in (("datastore1 정책의 규칙", "datastore1"), ("network-01 정책의 규칙 보여줘", "network-01")):
            out = ask(demo_dryrun.build(), q)
            self.assertEqual(out["headline"], f"'{name}' 이름의 정책(은)는 없습니다.", q)

    def test_a_vcenter_object_asked_for_a_picture_is_still_handed_to_vcenter_query(self):
        out = ask(demo_dryrun.build(), "domain-c8 토폴로지 그려줘")
        self.assertEqual(out.get("other_tool"), "vcenter_query")
        self.assertNotIn("개체 번호", out.get("fallback_reply", ""))

    def test_the_segment_list_chip_is_offered_once(self):
        out = ask(demo_dryrun.build(), "세그먼트 목록", name="dvportgroup-4544")
        self.assertIn("NSX 세그먼트 이름이 아닙니다", out["headline"])
        self.assertEqual(out["next"].count("세그먼트 목록 보여줘"), 1)

    def test_a_real_policy_is_still_its_rules(self):
        out = ask(demo_dryrun.build(), "app-3tier 정책의 규칙 보여줘")
        self.assertEqual(out["headline"], "app-3tier 정책의 규칙 4개 (평가 순서대로)")


class TestNtpComparedWithVcenter(unittest.TestCase):
    """N-10."""

    def test_the_comparison_answers_nsx_ntp_and_names_the_half_it_does_not_read(self):
        for q in ("NSX 매니저 NTP 서버가 vCenter 랑 같은지", "NSX NTP 서버가 vCenter 와 같아?", "NSX NTP 랑 vCenter NTP 비교"):
            out = ask(demo_dryrun.build(), q)
            self.assertEqual(out["used"]["query"], "nsx_ntp", q)
            self.assertIn("NSX 매니저 NTP 서버 ntp1.rainbow.lab", out["headline"], q)
            self.assertIn("vCenter 의 NTP 는 이 답에 없습니다", out["headline"], q)
            self.assertNotIn("같습니다", out["headline"], q)            # no verdict on a comparison half-read

    def test_vcenters_ntp_alone_is_still_not_this_servers(self):
        for q in ("vCenter NTP 서버 보여줘", "vCenter NTP 설정"):
            self.assertIsNone(key_of(q), q)

    def test_the_plain_ntp_question_has_no_such_line(self):
        out = ask(demo_dryrun.build(), "NSX 매니저 NTP 서버 보여줘")
        self.assertNotIn("vCenter", out["headline"])

    def test_a_comparison_with_something_else_named_stays_where_it_was(self):
        # An ESXi host's or an edge node's NTP beside it is another read (N-08): not answered as if it were the manager's.
        self.assertEqual(key_of("NSX 매니저 NTP 서버가 ESXi 호스트랑 같은지"), "cluster_status")
        self.assertNotEqual(key_of("NSX 엣지 노드 NTP 가 vCenter 랑 같은지"), "nsx_ntp")

    def test_a_how_to_with_a_comparison_word_is_still_the_documents(self):
        self.assertNotEqual(key_of("NSX NTP 를 vCenter 와 동일하게 설정하는 방법"), "nsx_ntp")


class TestNatIsNotInTheseTables(unittest.TestCase):
    """N-12."""

    def test_nat_asked_of_the_tier0_table_says_first_that_the_table_has_no_nat(self):
        out = ask(demo_dryrun.build(), "Reflexive-NAT 설정된 T0 있어?")
        self.assertEqual(out["used"]["query"], "tier0s")
        self.assertTrue(out["headline"].startswith("NAT 설정·규칙은 이 답에 없습니다"), out["headline"])
        self.assertTrue(out["headline"].endswith("전체 1개입니다."))

    def test_the_tier1_and_gateway_tables_say_it_too(self):
        for q in ("Tier-1 게이트웨이 NAT 규칙", "T0 NAT 설정 보여줘", "게이트웨이 SNAT 설정"):
            out = ask(demo_dryrun.build(), q)
            self.assertTrue(out["headline"].startswith("NAT 설정·규칙은 이 답에 없습니다"), (q, out["headline"]))

    def test_a_nat_rule_is_not_asked_back_as_a_firewall_policy(self):
        for q in ("No-SNAT 규칙 있어?", "NAT 규칙 보여줘", "SNAT 규칙 목록"):
            out = ask(demo_dryrun.build(), q)
            self.assertIn("이 도구가 읽지 않습니다", out["headline"], q)
            self.assertIn("있는지 없는지 답할 수 없습니다", out["headline"], q)
            self.assertNotIn("어느 정책의 규칙인지", out["headline"], q)
            self.assertEqual(out["data"], [], q)

    def test_no_nat_word_no_change(self):
        self.assertEqual(ask(demo_dryrun.build(), "Tier-0 게이트웨이 보여줘")["headline"], "전체 1개입니다.")
        self.assertEqual(ask(demo_dryrun.build(), "방화벽 규칙 보여줘")["headline"], "어느 정책의 규칙인지 이름을 알려 주세요.")

    def test_nat_inside_a_name_is_a_name(self):
        # "nat-policy 정책의 규칙", "seg-nat-01": a hyphenated name, not a NAT question.
        self.assertNotIn("NAT 규칙", ask(demo_dryrun.build(), "nat-policy 정책의 규칙 보여줘")["headline"])
        out = ask(demo_dryrun.build(), "t0-nat-gw Tier-0 게이트웨이 보여줘")
        self.assertNotIn("NAT 설정·규칙은", out["headline"])

    def test_every_answer_here_fits_the_narrower_caps(self):
        for cap in CAPS:
            for q in ("Reflexive-NAT 설정된 T0 있어?", "No-SNAT 규칙 있어?", "Tier-1 게이트웨이 NAT 규칙",
                      "dvportgroup-4544 포트그룹에 걸린 방화벽 규칙", "NSX 매니저 NTP 서버가 vCenter 랑 같은지"):
                self.assertLessEqual(wire_len(ask(demo_dryrun.build(cap), q)), cap, (cap, q))


if __name__ == "__main__":
    unittest.main()
