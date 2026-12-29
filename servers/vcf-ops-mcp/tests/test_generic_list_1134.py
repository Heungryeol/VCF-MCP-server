"""#1134 -- B 의 12-21 v1.1 스위프: 일반 자원 목록(getResources)으로 떨어진 24문에 reply 가 없어 날 JSON 이 모델에 갔다.
#1134 -- B's 12-21 sweep: 24 sentences fell to the generic resource list and reached the model as raw JSON (no reply).

고친 것 셋(이슈 1번의 1~6 묶음, A·B 의견 순서 -- 거절 먼저, 그 뒤 목록 첫 줄):
  ① 다른 제품의 질문(Avi·NI 흐름·로그·보안 그룹)은 종류 목록 바로 앞에서 그 제품을 댄다(elsewhere.owner_topic).
  ② 대상 없는 지시어("이 VM …")와 "VM 정보" 는 되묻는다(elsewhere.needs_an_object).
  ③ 그래도 목록으로 가는 문장은 무엇을 나열했는지 첫 줄 + 표(_raw_list_reply), 빈 목록만 든 몸체({"values": []})는 빈 답(_no_bare_empty).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_generic_list_1134
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import test_sweep_1106 as S                                          # noqa: E402  the lab-shaped fake
from product_mcp import elsewhere                                    # noqa: E402
from product_mcp.tools import wire_len                               # noqa: E402

# 33 VM(이름이 정렬과 맞지 않게), 포트그룹 하나 -- 158 의 "VM 126개 중 10개" 꼴.
# 33 VMs and a portgroup: the shape of 158's "10 of 126 VMs".
OBJECTS = dict(S.OBJECTS, pg1=("pg-mgmt", "DistributedVirtualPortgroup"),
               **{f"vm{i}": (f"app-{i:02d}", "VirtualMachine") for i in range(30)})


def ask(q, cap=2_800, client=None, **kw):
    return S.ask(q, svc=S.service(client or S.SweepFake(OBJECTS), cap=cap), **kw)


# 이슈 표의 문장(1~5 묶음) -> 기대: 거절의 주제 키 또는 되묻기.
# The issue's sentences (groups 1-5) -> the refusal's topic key, or an ask-back.
ISSUE = {
    "Avi 컨트롤러 클러스터 상태": "avi",
    "any critical problems in Network Insight?": "network_flows",
    "NI 문제 중에 이 호스트 관련": "network_flows",
    "이 VM 통신 중에 443 포트만": "network_flows",
    "이 VM 통신 중에 123 포트만": "network_flows",
    "이 VM 포트 443 이 아닌 통신": "network_flows",
    "이 VM 이 주고받은 통신 오늘": "network_flows",
    "이 VM 이 주고받은 통신 지난 3일": "network_flows",
    "이 VM 이 제일 많이 통신한 상대": "network_flows",
    "이 VM 통신 보여줘": "network_flows",
    "이 VM 하고 연결 돼?": "network_flows",
    "VM 보안 그룹 몇 개야": "security_group",
    "로그를 가장 많이 보내는 호스트": "logs",
    "syslog 수집 안 되는 호스트 있어?": "logs",
    "esx08-datastore-bay9 데이터스토어 관련 로그": "logs",
    "ks-mgmt-cl01 클러스터 관련 객체 로그 비교": "logs",
    "VM 정보": "ask",
    "이 VM 어디 있어?": "ask",
}


class TheIssueSentencesGetNoGreenList(unittest.TestCase):
    def test_each_sentence_names_the_product_or_asks_which_object(self):
        for q, want in ISSUE.items():
            with self.subTest(q=q):
                out = ask(q)
                self.assertNotIn("data", out, out)          # main: the raw kind list
                if want == "ask":
                    self.assertEqual(out.get("error"), "no_match", out)
                    self.assertIn("어느 VM 인지 이름을 붙여", out["suggested_reply"])
                else:
                    self.assertEqual((out.get("error"), out.get("topic")), ("not_available_yet", want), out)
                    self.assertIn("no route in this server", out["suggested_reply"])

    def test_the_owner_texts_hand_over_where_the_gateway_can(self):
        # 게이트웨이의 넘김(handover.owner_tool): 로그 -> logs_query, 보안 그룹 -> nsx_query, NI·Avi -> 넘기지 않음(거절이 답).
        # The gateway's hand-over: logs -> logs_query, security group -> nsx_query, NI and Avi -> none (the refusal answers).
        gw = os.path.join(os.path.dirname(__file__), "..", "..", "..", "gateway", "src")
        sys.path.insert(0, gw)
        try:
            from brcm_mcp.handover import owner_tool
        except Exception as exc:                            # noqa: BLE001 - a lone product checkout has no gateway
            self.skipTest(f"gateway not importable: {exc}")
        finally:
            sys.path.remove(gw)
        self.assertEqual(owner_tool(elsewhere.LOGS.owner), "logs_query")
        self.assertEqual(owner_tool(elsewhere.SECURITY_GROUP.owner), "nsx_query")
        self.assertIsNone(owner_tool(elsewhere.NETWORK_FLOWS.owner))
        self.assertIsNone(owner_tool(elsewhere.AVI.owner))


class TheListThatStaysSaysWhatItIs(unittest.TestCase):
    def test_a_kind_list_carries_a_first_line_and_the_rows(self):
        out = ask("VM 상태")
        self.assertNotIn("data", out)
        reply = out["reply"]
        self.assertTrue(reply.startswith("Operations 의 VM 목록입니다 -- 읽은 33개 중 20개 표시(showing 20 of 33)"), reply)
        self.assertIn("전체는 'VM 목록' 으로", reply)
        self.assertIn("| 이름(Name) | 건강(Health) | 상태(State) |", reply)
        self.assertEqual(sum(1 for line in reply.splitlines() if line.startswith("| ") and "---" not in line) - 1, 20)
        self.assertNotIn("filter not applied", reply)
        self.assertEqual(out["used"]["resourceKind"], "VirtualMachine")

    def test_a_condition_the_table_cannot_apply_is_said_not_applied(self):
        for q in ("네트워크 문제 있어?", "show open network problems", "VM 문제 있어?", "건강 상태 안 좋은 VM 목록"):
            with self.subTest(q=q):
                reply = ask(q)["reply"]
                self.assertIn("질문의 조건은 거르지 않았습니다(filter not applied)", reply)

    def test_the_first_line_and_table_fit_every_cap(self):
        for cap in (600, 1000, 1500, 2800):
            with self.subTest(cap=cap):
                out = ask("호스트 상태 보여줘", cap=cap)
                self.assertLessEqual(wire_len(out), cap)
                self.assertIn("Operations 의 호스트 목록입니다", out["reply"])
                out = ask("VM 상태", cap=cap)
                self.assertLessEqual(wire_len(out), cap)
                self.assertRegex(out["reply"], r"읽은 33개 중 \d+개 표시")

    def test_a_list_sentence_keeps_the_tidy_table(self):
        # 목록 문장은 _kind_list_answer 의 표(쪽 넘김 포함) 그대로 -- 이 PR 은 그 길을 건드리지 않는다.
        # A list sentence keeps _kind_list_answer's table (with paging): this change does not touch that route.
        reply = ask("VM 목록")["reply"]
        self.assertTrue(reply.startswith("VM 33개 중 20개 표시(showing 20 of 33), 이름 순."), reply)
        self.assertTrue(ask("포트그룹 목록")["reply"].startswith("포트그룹 1개 중 1개 표시"))

    def test_columns_the_model_chose_are_kept(self):
        # select·sort 를 준 호출은 모델이 고른 열 그대로 -- 첫 줄의 표는 목록 네 열뿐이라 그 열을 지운다.
        # A call with select or sort keeps the model's columns: the first-line table would drop them.
        out = ask("VM 상태", select="name,resourceId")
        self.assertNotIn("reply", out)
        self.assertIn("data", out)

    def test_the_search_picked_generic_list_says_it_mixes_kinds(self):
        out = ask("ks-mgmt-cl01 리소스 사용량 추이 보여줘")
        self.assertNotIn("data", out)
        self.assertTrue(out["reply"].startswith("Operations 의 객체(모든 종류, all kinds) 목록입니다"), out["reply"])
        self.assertNotIn("전체는", out["reply"].splitlines()[0])


class NeighboursKeepTheirAnswer(unittest.TestCase):
    """Sentences beside the refused ones that Operations answers, or that only look like another product's (checklist)."""

    def test_operations_routes_before_the_list_are_untouched(self):
        for q in ("네트워크 알림 보여줘", "네트워크 이슈 있어?", "통신 장애 알림 있어?"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertTrue(out["reply"].startswith("알림(Alerts) 진행 중(ACTIVE)"), out)
        out = ask("vCenter 로그 파티션 사용률")
        self.assertNotEqual(out.get("topic"), "logs", out)

    def test_words_that_only_look_like_another_product_get_the_list(self):
        # 꼴 1(부정)·2(붙여쓰기)·6(여러 뜻: 흐름=추이, 포트=포트그룹/pNIC, 연결=vCenter 연결)·11(표기) -- 목록 그대로(첫 줄만 붙음).
        # Shapes 1, 2, 6, 11: these keep the list (with its first line).
        for q in ("로그 말고 VM 상태", "syslog 빼고 호스트 상태", "카탈로그 매칭 호스트 상태", "로그인 실패 호스트 상태",
                  "프로그램 깔린 VM 상태", "VM CPU 흐름", "포트그룹 VM 상태", "호스트 포트 상태", "호스트 연결 상태",
                  "audit 로그 호스트", "감사 로그 호스트 상태", "Avionics VM 상태", "nimble 호스트 상태"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertNotEqual(out.get("error"), "not_available_yet", out)

    def test_the_predicates_read_the_shapes(self):
        takes = {
            # 꼴 2·11: 띄어쓰기·대소문자·영어 / spacing, case, English
            "AVI 가상서비스 상태": elsewhere.AVI, "virtual services 상태": elsewhere.AVI, "서비스엔진 목록": elsewhere.AVI,
            "Network  Insight 문제": elsewhere.NETWORK_FLOWS, "VM flows": elsewhere.NETWORK_FLOWS,
            "443번 포트 통신": elsewhere.NETWORK_FLOWS, "port 8080 traffic": elsewhere.NETWORK_FLOWS,
            "web-01 와 연결 되나": elsewhere.NETWORK_FLOWS, "보안그룹 몇 개": elsewhere.SECURITY_GROUP,
            "security groups of VMs": elsewhere.SECURITY_GROUP, "SYSLOG 호스트": elsewhere.LOGS, "Logs 상태": elsewhere.LOGS,
            # 꼴 3: 조사·어미 / particles and endings
            "로그가 많은 호스트": elsewhere.LOGS, "로그는 어디서": elsewhere.LOGS,
        }
        for q, topic in takes.items():
            with self.subTest(q=q):
                self.assertIs(elsewhere.owner_topic(q), topic)
        leaves = ("로그 말고 VM", "로그는 빼고 호스트", "syslog 제외 호스트", "카탈로그", "블로그 VM", "프로그램", "로그인 실패",
                  "로그아웃", "감사 로그", "audit logs", "CPU 사용률 흐름", "포트그룹", "포트 상태", "esx08 연결 상태", "esx08 연결 됐어?",
                  "workflow 상태", "dialogs", "포트 2 개", "nimble", "unicast", "avionics", "ALBUM")
        for q in leaves:
            with self.subTest(q=q):
                self.assertIsNone(elsewhere.owner_topic(q))

    def test_the_ask_back_shapes(self):
        for q in ("이 VM 어디 있어?", "그 호스트 상태", "해당 클러스터 정보", "this vm details", "VM 정보", "호스트 상세 정보 보여줘",
                  "vm info"):
            with self.subTest(q=q):
                self.assertTrue(elsewhere.needs_an_object(q))
        # "VM이"(조사), "이번", 꼬리가 붙은 정보 문장, 이름 앞 "이" 없는 것은 아니다 -- 꼴 3·12.
        for q in ("VM이 몇 대야", "이번 주 VM 상태", "VM 정보 그리고 알림", "VM 상태", "호스트 IP 정보", "이상 VM", "VM 목록 정보"):
            with self.subTest(q=q):
                self.assertFalse(elsewhere.needs_an_object(q))


class AHollowBodyIsAnEmptyAnswer(unittest.TestCase):
    class Stats(S.SweepFake):
        async def send(self, prepared):
            if prepared.method == "GET" and str(prepared.url).split("?")[0].endswith("/resources/stats"):
                return 200, {"values": []}, {}
            return await super().send(prepared)

    def test_values_empty_says_no_data(self):
        out = ask("demand 지표가 무슨 뜻이야", client=self.Stats(OBJECTS))
        self.assertEqual(out.get("error"), "no_match", out)
        self.assertIn("찾지 못했습니다(no data)", out["suggested_reply"])

    def test_a_body_with_a_value_is_untouched(self):
        svc = S.service()
        full = {"status": 200, "ok": True, "data": {"values": [{"resourceId": "h8"}]}, "used": {"op_id": "x"}}
        self.assertIs(svc._no_bare_empty("q", full), full)
        paged = {"status": 200, "ok": True, "data": {"values": [], "pageInfo": {"totalCount": 0}}, "used": {"op_id": "x"}}
        self.assertIs(svc._no_bare_empty("q", paged), paged)
        said = {"status": 200, "ok": True, "data": {"values": []}, "reply": "0건", "used": {"op_id": "x"}}
        self.assertIs(svc._no_bare_empty("q", said), said)


class Round1141(unittest.TestCase):
    """#1141 QA 1회차(R1~R5)와 Codex P2 -- 묶음 PR 의 Ops 부분.
    #1141 QA round 1 (R1-R5) and Codex's P2 on the bundle's Ops part."""

    def test_r1_list_sentences_keep_the_tidy_list(self):
        # 지시어·제품 낱말이 든 목록 문장은 정리된 목록(_kind_list_answer) 그대로 -- 검사가 그 앞에 있을 때 되묻기·거절이었다.
        # List sentences with a pointer or product word keep the tidy list: ahead of it the check asked back or refused.
        for q, head in (("그 VM 목록 다시 보여줘", "VM 33개 중"), ("이 호스트들 목록", "호스트 3개 중"),
                        ("해당 데이터스토어 목록", "데이터스토어 1개 중"), ("이 VM 들 목록", "VM 33개 중"),
                        ("그 호스트 목록 보여줘", "호스트 3개 중"), ("호스트 목록 (로그 확인용)", "호스트 3개 중"),
                        ("VM 목록 보여줘 - 로그 서버 포함", "VM 33개 중"), ("VM 목록 log 포함", "VM 33개 중")):
            with self.subTest(q=q):
                out = ask(q)
                self.assertTrue(out.get("reply", "").startswith(head), out)

    def test_r1_neighbours_still_ask_back_or_refuse(self):
        for q in ("이 VM 어디 있어?", "그 VM 상태 다시 보여줘", "VM 정보"):
            with self.subTest(q=q):
                self.assertIn("이름을 붙여 다시 물어봐", ask(q).get("suggested_reply", ""))
        self.assertEqual(ask("Avi 컨트롤러 클러스터 상태").get("topic"), "avi")
        # "보안 그룹 목록 보여줘" 는 이 대역에서 종류가 없어 검색 경로(빈 답)로 간다 -- 판정과 종류가 있는 문장으로 본다.
        # In this lab "보안 그룹 목록 보여줘" has no kind and takes the search path: the predicate and a kind sentence instead.
        self.assertIs(elsewhere.owner_topic("보안 그룹 목록 보여줘"), elsewhere.SECURITY_GROUP)
        self.assertEqual(ask("VM 보안 그룹 몇 개야").get("topic"), "security_group")
        # 목록 문장은 정리된 목록이 먼저다(R1) -- "VM 보안 그룹 목록 보여줘" 는 base 처럼 VM 목록(알려진 한계, 낱말을 덧대지 않음).
        # A list sentence gets the tidy list first (R1): "VM 보안 그룹 목록 보여줘" is the VM list as on base (known limit).
        self.assertTrue(ask("VM 보안 그룹 목록 보여줘")["reply"].startswith("VM 33개 중"))

    def test_r2_a_spaced_subject_particle_after_a_name_is_no_pointer(self):
        for q in ("esx08 이 VM 몇 개 돌려?", "ks-mgmt-cl01 이 호스트 몇 대야", "web-01 이 VM 맞아?", "esx08.rainbow.lab 이 호스트야?"):
            with self.subTest(q=q):
                self.assertFalse(elsewhere.needs_an_object(q))
        for q in ("이 VM 어디 있어?", "지금 이 VM 상태", "그럼 이 호스트는?", "web-01 말고 이 VM"):
            with self.subTest(q=q):
                self.assertTrue(elsewhere.needs_an_object(q))

    def test_r3_product_words_inside_a_name_and_other_senses(self):
        for q in ("ks-ni-01 VM 상태", "ni-collector-01 VM 상태 알려줘", "avi-se-01 VM 상태", "ks-alb-se-01 VM 상태 알려줘",
                  "ks-logs-01 VM", "web.flow VM", "통신 장비 VM 목록", "통신사 VM", "포트 10개 이상인 포트그룹",
                  "포트 100 개 넘는 vDS", "8080 포트그룹", "100 포트그룹 목록", "10 ports or more"):
            with self.subTest(q=q):
                self.assertIsNone(elsewhere.owner_topic(q))
        for q, topic in (("ALB 상태", elsewhere.AVI), ("alb 컨트롤러", elsewhere.AVI), ("NI 수집 안 되는 VM", elsewhere.NETWORK_FLOWS),
                         ("8080 포트 VM 목록", elsewhere.NETWORK_FLOWS), ("포트 443 통신", elsewhere.NETWORK_FLOWS),
                         ("이 VM 통신 보여줘", elsewhere.NETWORK_FLOWS), ("VM 통신량", elsewhere.NETWORK_FLOWS),
                         ("이 VM 이 주고받은 통신 오늘", elsewhere.NETWORK_FLOWS), ("syslog 호스트", elsewhere.LOGS)):
            with self.subTest(q=q):
                self.assertIs(elsewhere.owner_topic(q), topic)
        for q in ("ks-ni-01 VM 상태", "통신 장비 VM 목록", "포트 10개 이상인 포트그룹"):
            with self.subTest(q=q, path="query"):
                self.assertNotEqual(ask(q).get("error"), "not_available_yet")

    def test_codex_p2_an_excluded_product_is_not_handed_over(self):
        # 점검표 1꼴: 제품 낱말 바로 뒤의 제외 꼴. / Shape 1: an exclusion right after the product word.
        for q in ("Avi 말고 VM 상태", "보안 그룹 말고 VM 상태", "보안 그룹은 빼고 VM 목록", "ALB 제외 VM", "NI 말고 VM 상태",
                  "Network Insight 빼고 VM", "virtual service 아니라 VM 상태", "보안그룹 아닌 VM 상태", "로그 말고 VM 상태"):
            with self.subTest(q=q):
                self.assertIsNone(elsewhere.owner_topic(q))
                self.assertNotEqual(ask(q).get("error"), "not_available_yet")
        # 제외 꼴이 다른 낱말에 붙으면 그대로 넘긴다. / An exclusion on another word keeps the hand-over.
        for q, topic in (("VM 말고 Avi 상태", elsewhere.AVI), ("호스트 빼고 보안 그룹 목록", elsewhere.SECURITY_GROUP),
                         ("Avi 가상 서비스 상태", elsewhere.AVI), ("보안 그룹 몇 개야", elsewhere.SECURITY_GROUP)):
            with self.subTest(q=q):
                self.assertIs(elsewhere.owner_topic(q), topic)

    def test_the_vs_comparison_word_is_not_a_name_piece(self):
        # 956 O-61 의 _COMPARE_VS: 하이픈·점 뒤의 vs 는 이름 조각이다(그 뒤보기에서 .- 를 빼면 아래 둘이 기간 비교가 된다).
        # 956's _COMPARE_VS: a vs after a hyphen or dot is part of a name (drop ".-" from its look-behind and these compare).
        svc = S.service()
        for q in ("지난 24시간 web-vs 알림", "지난 24시간 app.vs 알림"):
            with self.subTest(q=q):
                self.assertFalse(svc._asks_to_compare(q))
        for q in ("지난주 vs 이번 주 알림", "이번달vs지난달 알림"):
            with self.subTest(q=q):
                self.assertTrue(svc._asks_to_compare(q))


if __name__ == "__main__":
    unittest.main()
