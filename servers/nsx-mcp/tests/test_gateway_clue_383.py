"""#383: "DB01 VM 이 통신이 안돼. 게이트웨이(G/W)로는 통신이 되는데 DB01 과 WEB01 VM 끼리 서로 통신이 안되고 있어. 점검해줘"
answered with the gateway list.

The sentence names the gateway as the thing that works: where the fault is not. The word "게이트웨이" kept it out of the
two-VM check (the gateway questions are another route's) and the gateway route took it: three Tier-0/Tier-1 rows that
answer nothing (159, 2026-11-11, with the proposer's own sentence). A gateway said to be fine is now a clue and not the
subject; a gateway that fails, or one asked about, is still the gateway's question.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_gateway_clue_383
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from nsx_mcp.routes import gateway_blamed, gateway_fine, match_route, two_vms_talk   # noqa: E402
import test_dfw_between as T                                         # noqa: E402

ISSUE = ("web-01 VM 이 통신이 안돼. 게이트웨이(G/W)로는 통신이 되는데 web-01 과 db-01 VM 끼리 서로 통신이 안되고 있어. 점검해줘")
PROPOSED = ("DB01 VM 이 통신이 안돼. 게이트웨이 (G/W) 로는 통신이 되는데 DB01 과 WEB01 VM 끼리 서로 통시이 안되고 있어. 점검해줘")

GATEWAY_IS_FINE = (
    ISSUE,
    "web-01 과 db-01 VM 이 G/W 는 통신이 되는데 서로는 안 돼",
    "게이트웨이는 정상인데 web-01 과 db-01 VM 서로 ping 이 안 돼",
    "게이트웨이까지는 통신이 되는데 web-01 VM 과 db-01 VM 은 통신이 안 돼",
    "web-01 VM 과 db-01 VM 통신이 안 돼. 게이트웨이로는 ping 이 되고",
    "web-01 과 db-01 이 gateway 는 통신 되는데 서로 접속이 막혀",
)

STILL_THE_GATEWAYS = (
    # not about two VMs talking
    ("게이트웨이 목록 보여줘", "gateways"),
    ("게이트웨이 방화벽 정책 보여줘", "gateway_policies"),
    ("Tier-1 게이트웨이 통신이 되는지 보여줘", "tier1s"),
    # a gateway that fails, or one asked about
    ("web-01 VM 과 db-01 VM 이 게이트웨이로 통신이 안 돼", "gateways"),
    ("web-01 VM 과 db-01 VM 이 t1-gw01 게이트웨이로 통신해?", "tier1s"),
    ("web-01 VM 과 db-01 VM 이 게이트웨이로 통신이 돼?", "gateways"),
    # one name: the single-VM check is #486's
    ("web-01 VM 이 통신이 안돼. 게이트웨이로는 통신이 되는데 점검해줘", "gateways"),
    # two VMs asked for something else, the gateway fine or not
    ("게이트웨이 통신이 되는 VM 두 대 web-01 db-01 알람 보여줘", "gateways"),
)


def key(sentence):
    route = match_route(sentence)
    return route.key if route else None


class TestAGatewayThatWorksIsAClue(unittest.TestCase):

    def test_the_sentences_go_to_the_two_vm_firewall_read(self):
        for s in GATEWAY_IS_FINE + (PROPOSED,):
            with self.subTest(s=s):
                self.assertTrue(gateway_fine(s))
                self.assertTrue(two_vms_talk(s))
                self.assertEqual(key(s), "dfw_between")

    def test_without_the_gateway_clause_the_route_was_already_this_one(self):
        # the sentence with the clause cut out takes the route the same way: the clause only used to veto it
        self.assertEqual(key("web-01 VM 이 통신이 안돼. web-01 과 db-01 VM 끼리 서로 통신이 안되고 있어. 점검해줘"), "dfw_between")

    def test_the_gateways_questions_keep_their_routes(self):
        for s, want in STILL_THE_GATEWAYS:
            with self.subTest(s=s):
                self.assertEqual(key(s), want)

    def test_only_a_gateway_that_works_counts(self):
        for s in ("게이트웨이로는 통신이 안 되는데", "게이트웨이로 못 가는데 정상", "게이트웨이 정상 여부 확인해줘?",
                  "게이트웨이로 통신이 돼?", "gw01 통신 정상"):
            with self.subTest(s=s):
                self.assertFalse(gateway_fine(s))
        for s in ("게이트웨이는 정상인데", "G/W 로는 통신이 되는데", "게이트웨이 (G/W) 로는 ping 이 되고", "gateway 는 문제 없고"):
            with self.subTest(s=s):
                self.assertTrue(gateway_fine(s))


class FewGroups(T.ManyGroups):
    """Five groups: the two VMs are in the last one, whose rule is a DROP -- read whole, so the rule is in the table."""
    N = 5


def rules(out):
    return [r["rule"] for r in out["data"]["rows"]] if isinstance(out.get("data"), dict) and "rows" in out["data"] else out["data"]


class TestTheAnswerReadsTheTwoVms(unittest.TestCase):

    def test_the_issue_sentence_is_answered_with_the_rules_between_the_two(self):
        out = T.ask(T.service(FewGroups()), ISSUE)
        self.assertEqual(out["used"]["query"], "dfw_between", out)
        self.assertTrue(out["headline"].startswith(
            "게이트웨이는 정상이라고 하신 부분은 단서로 보고 두 VM 사이에 걸리는 분산 방화벽 규칙만 봤습니다"
            "(게이트웨이·라우팅 경로는 이 표에 없음) · "), out["headline"])
        self.assertIn("'web-01' 와 'db-01' 에 걸리는 분산 방화벽 규칙", out["headline"])
        self.assertIn("block-last", str(out["data"]))
        self.assertNotIn("Tier-0", str(out))

    def test_the_note_is_said_only_when_the_sentence_has_the_clue(self):
        out = T.ask(T.service(FewGroups()), "web-01 과 db-01 VM 이 서로 통신이 안 돼. 점검해줘")
        self.assertEqual(out["used"]["query"], "dfw_between", out)
        self.assertNotIn("단서로 보고", out["headline"])
        self.assertIn("block-last", str(out["data"]))

    def test_the_gateway_list_is_still_the_answer_to_its_own_question(self):
        out = T.ask(T.service(FewGroups()), "게이트웨이 목록 보여줘")
        self.assertEqual(out["used"]["query"], "gateways", out)


class TestAdminQaFixes505(unittest.TestCase):
    """관리자 QA #505 의 1차 수정 / first-pass fixes for the admin's QA on #505."""

    # F1: a gateway asked about, blamed or merely named -- not a gateway said to work (each went to dfw_between and was
    # quoted back as "게이트웨이로는 통신이 된다는 말씀은"). Each keeps the route main gave it.
    NOT_A_CLUE = (
        ("web-01 VM 과 db-01 VM 이 게이트웨이로 통신이 되는지 확인해줘", "gateways"),
        ("web-01 VM 과 db-01 VM 이 게이트웨이로 통신이 돼요?", "gateways"),
        ("게이트웨이 장애 때문인지 되는 게 없어 web-01 VM 과 db-01 VM 통신 안 돼", "gateways"),
        ("게이트웨이 방화벽 정책이 적용되는데 web-01 VM 과 db-01 VM 통신이 안 돼", "gateway_policies"),
    )
    # F2: the same scene said the common ways -- the two VMs' firewall read.
    A_CLUE = (
        "게이트웨이는 문제가 없는데 web-01 VM 과 db-01 VM 이 서로 통신이 안돼",
        "기본 게이트웨이(10.10.0.1)까지는 핑 되는데 web-01 VM 하고 db-01 VM 은 서로 핑이 안 돼",
        "G/W(게이트웨이)로는 통신이 되는데 web-01 과 db-01 VM 끼리 통신이 안돼",
        "T1 게이트웨이까지는 통신이 되는데 web-01 VM 과 db-01 VM 끼리 통신이 안 돼",
        "Tier-1 까지는 핑 되는데 web-01 VM 과 db-01 VM 은 서로 안 돼",
        "게이트웨이 핑은 됨, web-01 VM ↔ db-01 VM 핑 안 됨",
        "게이트웨이는 살아있는데 web-01 VM 과 db-01 VM 이 서로 통신이 안 돼",
    )

    def test_a_gateway_asked_about_or_blamed_is_no_clue(self):
        for s, want in self.NOT_A_CLUE:
            with self.subTest(s=s):
                self.assertFalse(gateway_fine(s))
                self.assertEqual(key(s), want)

    def test_the_common_ways_to_say_the_gateway_works_reach_the_two_vm_read(self):
        for s in self.A_CLUE:
            with self.subTest(s=s):
                self.assertTrue(gateway_fine(s))
                self.assertEqual(key(s), "dfw_between")


class TestAdminQaFixes505Second(unittest.TestCase):
    """관리자 재QA #505 의 1차 수정(505-1) / first-pass fix for the admin's second QA on #505 (505-1)."""

    # A gateway that fails, is asked about or has just changed: none of these says it works, and each was read as the clue
    # (dfw_between, "게이트웨이는 정상이라고 하신 부분은 단서로 보고 …", the gateway left out of the table). Each keeps
    # the route main gave it. After a reboot or a swap the gateway is the likeliest cause.
    NOT_A_CLUE = (
        "게이트웨이가 응답이 없는데 web-01 과 db-01 VM 끼리 통신이 안돼",
        "게이트웨이 상태가 정상이 아닌데 web-01 과 db-01 VM 끼리 통신이 안돼",
        "게이트웨이 정상 아님. web-01 과 db-01 VM 끼리 통신도 안 돼",
        "게이트웨이도 문제가 없는지 보고 web-01 과 db-01 VM 끼리 통신 안 되는 원인 봐줘",
        "게이트웨이로 나가지 않아서 web-01 과 db-01 VM 끼리 통신이 안돼",
        "게이트웨이로 통하지 않고 web-01 과 db-01 VM 끼리도 통신이 안 돼",
        "게이트웨이가 살아있지 않은 것 같은데 web-01 과 db-01 VM 통신이 안돼",
        "게이트웨이로 통신하는 게 안 되고 web-01 과 db-01 VM 끼리도 안 돼",
        "게이트웨이 ping 응답 없음, web-01 과 db-01 VM 끼리도 통신 안 됨",
        "게이트웨이 응답이 느린데 web-01 과 db-01 VM 끼리도 통신이 안 돼",
        "게이트웨이 재부팅되고 나서 web-01 과 db-01 VM 끼리 통신이 안 돼",
        "게이트웨이 재시작되고 나서 web-01 과 db-01 VM 통신이 안 돼",
        "게이트웨이 교체되고 나서 web-01 과 db-01 VM 끼리 통신 안 됨",
        "게이트웨이 업그레이드되고 web-01 과 db-01 VM 통신이 안 돼",
        "게이트웨이로 나가는 트래픽이 막혀서 web-01 과 db-01 VM 끼리 통신이 안 돼",
    )
    # The ways an operator says it works, kept: "나가는데", "OK 인데", "통신은 정상이고", "다 살아있고", "까지 되는데".
    STILL_A_CLUE = (
        "게이트웨이까지는 핑이 나가는데 web-01 하고 db-01 VM 끼리는 핑이 안 가요",
        "web-01, db-01 VM 둘 다 게이트웨이 ping 은 OK 인데 서로 ping 안 됨",
        "게이트웨이 통신은 정상이고 web-01 VM 에서 db-01 VM 으로만 접속이 안 돼요",
        "게이트웨이는 다 살아있고 web-01 db-01 VM 끼리만 통신이 안 됩니다",
        "게이트웨이랑은 통신 잘 되는데 web-01 과 db-01 VM 끼리 안돼",
        "web-01 과 db-01 VM 서로 통신 안 됨 (게이트웨이는 정상)",
    )

    def test_a_gateway_that_fails_or_changed_is_no_clue(self):
        # Still no clue. Since the admin's decision of 11-19 (#656 N-03·N-04) the ones that also say the two VMs fail with
        # each other (끼리·서로) are the two VMs' check with the gateway's state above it (TestABlamedGateway); the rest keep
        # main's route.
        for s in self.NOT_A_CLUE:
            with self.subTest(s=s):
                self.assertFalse(gateway_fine(s))
                if "끼리" in s or "서로" in s:
                    self.assertEqual(key(s), "dfw_between")
                else:
                    self.assertNotEqual(key(s), "dfw_between")

    def test_a_gateway_said_to_work_is_still_the_clue(self):
        for s in self.STILL_A_CLUE:
            with self.subTest(s=s):
                self.assertTrue(gateway_fine(s))
                self.assertEqual(key(s), "dfw_between")


class TestAdminQaFixes505Third(unittest.TestCase):
    """#544 를 합치고 A 가 본 둘 / two gaps found while reviewing the admin's first-pass fix #544 (505-1)."""

    # "응답 안 하는데" (the gateway does not answer) was kept as the word for "fine": the 안 after 응답 was only checked for
    # 되/돼/됨/가/나, and 하/해/함/오/와/옴 are the ordinary ways to say "does not answer".
    NOT_A_CLUE = (
        "게이트웨이가 응답 안 하는데 web-01 과 db-01 VM 끼리 통신이 안돼",
        "게이트웨이가 응답 안 해서 web-01 과 db-01 VM 끼리 통신이 안 돼",
        "게이트웨이 응답 안 옴, web-01 과 db-01 VM 끼리 통신 안 됨",
        "게이트웨이로 나가는 게 안 되고 web-01 과 db-01 VM 끼리도 안 돼",
    )
    # "나가는 건 되는데" says the way out works; #544 took every "나가는 게/건" for the thing that fails.
    STILL_A_CLUE = (
        "게이트웨이로 나가는 건 되는데 web-01 과 db-01 VM 끼리 통신이 안 돼",
        "게이트웨이로 나가는 게 잘 되는데 web-01 과 db-01 VM 끼리만 통신이 안 돼",
    )

    def test_a_gateway_that_does_not_answer_is_no_clue(self):
        # No clue; with the two VMs failing with each other it is their check under the gateway line (11-19, N-04).
        for s in self.NOT_A_CLUE:
            with self.subTest(s=s):
                self.assertFalse(gateway_fine(s))
                # Each of these has the pair failing (끼리/서로), so each is the two VMs' check (R749-7: the else branch
                # compared key(s) with itself).
                self.assertTrue("끼리" in s or "서로" in s)
                self.assertEqual(key(s), "dfw_between")

    def test_the_way_out_works_is_still_the_clue(self):
        for s in self.STILL_A_CLUE:
            with self.subTest(s=s):
                self.assertTrue(gateway_fine(s))
                self.assertEqual(key(s), "dfw_between")



class TestTheTalkWordInTheGatewaysClause(unittest.TestCase):
    """#656 N-02: the word for traffic was only in the gateway's clause, which the clue cut takes out -- the gateway list."""

    SAID = ("게이트웨이로 나가는 게 잘 되는데 web-01 과 db-01 VM 끼리 안 돼",
            "게이트웨이 응답 잘 와요, web-01 과 db-01 VM 끼리만 안 됨",
            "게이트웨이는 정상인데 web-01 과 db-01 VM 서로 안 돼")

    def test_the_two_vms_failing_with_each_other_are_the_firewall_read(self):
        for s in self.SAID:
            with self.subTest(s=s):
                self.assertEqual(key(s), "dfw_between")

    def test_without_a_gateway_said_to_work_nothing_changes(self):
        # No clue. A gateway blamed with "끼리 안 돼" is the two VMs' check since 11-19 (N-04, TestABlamedGateway); a gateway
        # question with no pair keeps its route.
        self.assertEqual(key("게이트웨이가 응답이 없는데 web-01 과 db-01 VM 끼리 안 돼"), "dfw_between")
        self.assertNotEqual(key("게이트웨이 목록 보여줘"), "dfw_between")

    def test_hosts_edges_and_a_time_are_not_two_vms(self):
        # #681 review R681-1/2: with no word for traffic the pair words alone are less to go on -- host- and Edge-shaped
        # names are not taken, and the 간 of 시간 is not 사이.
        for s in ("게이트웨이 잘 되는데 esx01 과 esx02 의 VM 끼리 안 돼",
                  "게이트웨이는 정상인데 esx01.rainbow.lab 과 esx02.rainbow.lab VM 끼리 안 돼",
                  "게이트웨이 정상인데 edge-01 과 edge-02 VM 끼리 안 돼",
                  "게이트웨이 정상인데 ks-nsx9-edge-01 과 ks-nsx9-edge-02 VM 간 안 돼",
                  "게이트웨이 정상인데 web-01 과 db-01 VM 부팅이 한 시간 안 돼",
                  # #685 review 2 R685r2-1/2
                  "게이트웨이 정상인데 host-07 과 host-08 의 VM 끼리 안 돼", "게이트웨이 정상인데 nsx-edge-01a 와 nsx-edge-02a VM 끼리 안 돼",
                  "게이트웨이 정상인데 ks-esx9-01 과 ks-esx9-02 의 VM 끼리 안 돼",
                  "게이트웨이 정상인데 ks-esxi01-mgmt 와 ks-esxi02-mgmt 의 VM 끼리 안 돼",
                  "게이트웨이 정상인데 web-01 과 db-01 VM 백업이 며칠간 안 돼",
                  "게이트웨이 정상인데 web-01 과 db-01 VM 백업이 한달간 안 돼",
                  # #687 review R687-1/2
                  "게이트웨이 정상인데 esxi-host-01 과 esxi-host-02 의 VM 끼리 안 돼",
                  "게이트웨이 정상인데 edge-node-01 과 edge-node-02 VM 끼리 안 돼",
                  "게이트웨이 정상인데 esx-mgmt-01 과 esx-mgmt-02 의 VM 끼리 안 돼",
                  "게이트웨이 정상인데 web-01 과 db-01 VM 백업이 그간 안 돼"):
            with self.subTest(s=s):
                self.assertNotEqual(key(s), "dfw_between")
        for s in ("게이트웨이 정상인데 web-01 과 db-01 VM 간 안 돼", "게이트웨이 정상인데 web-01 과 db-01 VM간 불가"):
            with self.subTest(s=s):
                self.assertEqual(key(s), "dfw_between")

    def test_vm_names_that_look_like_infrastructure_are_still_the_pair(self):
        # #685 review R685-1/2: the host test of the pair branch takes only ESXi and Edge names, and two other names beside
        # a host are still the pair; "간" written on to a word that is not a time or a place is the pair too.
        for a, b in (("web01.corp.local", "db01.corp.local"), ("app-vc01", "vc-backup01"), ("web-esx-proxy01", "db-cl01"),
                     ("file-ds01", "host-agent01"), ("seg-test01", "app-v1.2"),
                     ("edge-proxy01", "esx-agent.corp.local"),                        # R685r2-3
                     ("hostmon01", "host-db01"), ("edge-vm-01", "esx01vm")):            # R687-1
            s = f"게이트웨이 정상인데 {a} 과 {b} VM 끼리 안 돼"
            with self.subTest(s=s):
                self.assertEqual(key(s), "dfw_between")
        for s in ("게이트웨이 정상인데 esx01 에 있는 web-01 과 db-01 VM 끼리 안 돼",
                  "게이트웨이 정상인데 web-01 과 db-01 VM들간 안 돼", "게이트웨이 정상인데 web-01 과 db-01 가상머신간 안 돼",
                  "게이트웨이 정상인데 web-01 VM 과 db-01 VM 상호간 안 돼", "게이트웨이 정상인데 web-01 과 db-01 VM 서로간 안 돼"):
            with self.subTest(s=s):
                self.assertEqual(key(s), "dfw_between")
        for s in ("게이트웨이 정상인데 web-01 과 db-01 VM 부팅이 한 기간 안 돼", "게이트웨이 정상인데 web-01 과 db-01 VM 구간 안 돼"):
            with self.subTest(s=s):
                self.assertNotEqual(key(s), "dfw_between")


class TestWhatThePairIs656N22(unittest.TestCase):
    """#656 N-22 (#687 review R687r2-1·2): word lists that grew every round."""

    def test_the_vms_of_two_names_are_on_two_hosts_whatever_the_names(self):
        # "A 과 B 의 VM 끼리": the names hold the VMs. The shape cannot tell esxi-gpu-01 from a VM, the sentence can.
        for a in ("esxi-gpu-01", "esx-wld-01", "esx-comp-01", "esxi-prod-01", "esxi-dmz-01", "edge-vcf-01", "esx-mgmt-a01",
                  "ks-host01", "sfo-m01-host01"):
            b = a.replace("01", "02", 1)
            with self.subTest(a=a):
                self.assertNotEqual(key(f"게이트웨이 정상인데 {a} 과 {b} 의 VM 끼리 안 돼"), "dfw_between")
        self.assertNotEqual(key("게이트웨이 정상인데 esx02의 VM 과 esx03의 VM 끼리 안 돼"), "dfw_between")

    def test_one_set_of_host_words_for_both_heads_and_the_tail(self):
        for a, b in (("esx-node-01", "esx-node-02"), ("edge-host-01", "edge-host-02"), ("edge-mgmt-01", "edge-mgmt-02"),
                     ("ks-esx-mgmt-01", "ks-esx-mgmt-02"), ("sfo-m01-esx-mgmt-01", "sfo-m02-esx-mgmt-01")):
            with self.subTest(a=a):
                self.assertNotEqual(key(f"게이트웨이 정상인데 {a} 과 {b} VM 끼리 안 돼"), "dfw_between")
        # VM names with those words are still VMs.
        for a, b in (("edge-node-exporter01", "edge-node-exporter02"), ("esx-mgmt-proxy01", "esx-mgmt-proxy02"),
                     ("esxmgmt-tool01", "esxmgmt-tool02"), ("hostdb01", "hostdb02"), ("node01", "node02")):
            with self.subTest(a=a):
                self.assertEqual(key(f"게이트웨이 정상인데 {a} 과 {b} VM 끼리 안 돼"), "dfw_between")

    def test_gan_is_the_pair_only_after_what_pairs(self):
        for x in ("닷새간", "엿새간", "몇 해간", "한참간", "며칠 간", "한 달 간", "일주일 간", "그 간", "얼마 간", "몇 시간 간",
                  "휴가간", "출장간", "점검간", "작업간", "업그레이드간", "마이그레이션간", "하루간", "주말간", "반나절간"):
            with self.subTest(x=x):
                self.assertNotEqual(key(f"게이트웨이 정상인데 web-01 과 db-01 VM 백업이 {x} 안 돼"), "dfw_between")
        for x in ("VM들간", "가상머신간", "VM 상호간", "VM 서로간", "VM 둘간", "두 VM 간에", "VM 들 간", "VM 서버들간", "VM 상호 간",
                  "VM 인스턴스 상호간", "각 VM 간", "두 VM간에는", "VM 두 대 간", "VM 간"):
            with self.subTest(x=x):
                self.assertEqual(key(f"게이트웨이 정상인데 web-01 과 db-01 {x} 안 돼"), "dfw_between")
        # #762 review R762-2: "간" right after the second name, with the VM word before the names.
        for s in ("게이트웨이 정상인데 VM web-01 과 db-01 간 안 돼", "게이트웨이는 되는데 VM app01, db01 간에는 안 됨",
                  "게이트웨이 정상인데 VM sc-fill01 과 sc-mig01 간 안 돼요", "게이트웨이 정상인데 VM web01·db01 간 안 됩니다",
                  "게이트웨이 정상인데 VM web01 하고 db01 간 안 됨", "게이트웨이 정상인데 VM web-01 과 db-01간 안 돼"):
            with self.subTest(s=s):
                self.assertEqual(key(s), "dfw_between")


class TestABlamedGateway(unittest.TestCase):
    """#656 N-03·N-04 (admin decision 11-19): a sentence that names the gateway and two VMs that fail with each other is the
    two VMs' check; a gateway said to work is the clue as before, one blamed or asked about is a line above the table on
    what NSX sees of the gateways. Without the pair failing ("VM 이 게이트웨이로 통신이 안 돼") it is the gateway's own."""

    BLAMED = ("게이트웨이가 응답이 없는데 web-01 과 db-01 VM 끼리 통신이 안돼",
              "web-01 VM 과 db-01 VM 이 게이트웨이 통신이 안 되고 서로도 안 돼",
              "게이트웨이 통신은 정상이에요? web-01 VM 하고 db-01 VM 이 서로 안 돼서요")

    def test_a_named_gateway_said_to_work_is_the_clue_and_its_name_no_vm(self):
        # N-03: "t1" in the gateway's own name read as a routing word and the sentence went to the Tier-1 list.
        for s in ("t1-prod 게이트웨이로는 통신이 되는데 web-01 과 db-01 VM 끼리 안 돼",
                  "t1-prod 게이트웨이로는 통신이 되는데 web-01 과 db-01 VM 끼리 통신이 안 돼"):
            with self.subTest(s=s):
                self.assertTrue(gateway_fine(s))
                self.assertEqual(key(s), "dfw_between")
                out = T.ask(T.service(FewGroups()), s)
                self.assertIn("단서로 보고", out["headline"])
                self.assertIn("'web-01' 와 'db-01'", out["headline"])

    def test_a_blamed_gateway_is_a_line_above_the_two_vms(self):
        for s in self.BLAMED:
            with self.subTest(s=s):
                self.assertFalse(gateway_fine(s))
                self.assertEqual(key(s), "dfw_between")
                out = T.ask(T.service(FewGroups()), s)
                self.assertEqual(out["used"]["query"], "dfw_between", out)
                self.assertTrue(out["headline"].startswith("게이트웨이를 의심하신 부분 -- NSX 가 본 게이트웨이: "), out["headline"])
                self.assertNotIn("단서로 보고", out["headline"])
                self.assertIn("'web-01' 와 'db-01' 에 걸리는 분산 방화벽 규칙", out["headline"])

    def test_without_the_pair_failing_it_is_the_gateways_own(self):
        for s, want in (("web-01 VM 과 db-01 VM 이 게이트웨이로 통신이 안 돼", "gateways"),
                        ("게이트웨이 방화벽 정책이 적용되는데 web-01 VM 과 db-01 VM 끼리 통신이 안 돼", "gateway_policies"),
                        ("게이트웨이 재시작되고 나서 web-01 과 db-01 VM 통신이 안 돼", "gateways")):
            with self.subTest(s=s):
                self.assertEqual(key(s), want)

    def test_a_second_vm_right_before_the_gateway_word_is_still_a_vm(self):
        # Review R749-1: every name with a digit in front of the gateway word was cut as the gateway's, so the second VM was
        # lost and #383's gateway list came back. Only a gateway-shaped name (t0/t1/tier/gw in it) is the gateway's.
        for s in ("web-01, db-01 게이트웨이까지는 핑 되는데 서로 핑 안 돼", "web-01 과 db-01 gateway 는 통신 되는데 서로 접속이 막혀",
                  "sc-fill01 과 sc-mig01 게이트웨이까지는 ping 되는데 서로 안 돼", "web-01 과 db-01 G/W 는 통신이 되는데 서로는 안 돼",
                  "web-01 VM 과 db-01 게이트웨이로는 통신이 되는데 서로 안 돼", "web-01 와 db-01 게이트웨이 응답 없는데 서로 통신 안 돼",
                  "t1-prod 게이트웨이로는 통신이 되는데 web-01 과 db-01 VM 끼리 안 돼"):
            with self.subTest(s=s):
                self.assertEqual(key(s), "dfw_between")
        out = T.ask(T.service(FewGroups()), "web-01, db-01 게이트웨이까지는 핑 되는데 서로 핑 안 돼")
        self.assertIn("'web-01' 와 'db-01'", out["headline"])
        self.assertEqual(key("web-01 VM 과 db-01 VM 이 t1-gw01 게이트웨이로 통신해?"), "tier1s")

    def test_the_gateways_own_pair_is_not_the_two_vms(self):
        # Review R749-2: with the gateway word cut, "게이트웨이 간/사이/끼리/서로" left its pair word to the two VMs, and a
        # T0-T1 link sentence became the DFW table.
        for s in ("게이트웨이 간 통신이 안 되고 web-01 VM 과 db-01 VM 도 통신이 안 돼", "게이트웨이 사이 링크가 끊겼고 web-01 VM db-01 VM 통신 안 돼",
                  "게이트웨이끼리 통신이 안 되는데 web-01 VM 과 db-01 VM 도 안 돼", "게이트웨이 서로 연결이 안 돼서 web-01 VM 과 db-01 VM 통신 안 됨",
                  "web-01 VM 과 db-01 VM 통신이 안 되고 게이트웨이끼리도 안 돼", "게이트웨이들 간 통신 안 되고 web-01 VM 과 db-01 VM 도 안 돼"):
            with self.subTest(s=s):
                self.assertFalse(gateway_blamed(s))
                self.assertNotEqual(key(s), "dfw_between")
        for s in ("게이트웨이가 응답이 없는데 web-01 과 db-01 VM 끼리 통신이 안돼",
                  "web-01 VM 과 db-01 VM 이 게이트웨이 통신이 안 되고 서로도 안 돼", "게이트웨이 때문인가요, web-01 VM ↔ db-01 VM 핑 안 됨"):
            with self.subTest(s=s):
                self.assertTrue(gateway_blamed(s))

    def test_vm_names_with_a_gateway_topic_inside_are_names(self):
        # Review R749-4: nat/vpn/bgp were looked for inside names ("sc-nat01"), as nat_asked does not.
        for s in ("게이트웨이가 응답이 없는데 sc-nat01 VM 과 sc-mig01 VM 끼리 통신이 안돼",
                  "게이트웨이가 응답이 없는데 vpn-web01 VM 과 db-01 VM 끼리 통신이 안돼"):
            with self.subTest(s=s):
                self.assertTrue(gateway_blamed(s))
                self.assertEqual(key(s), "dfw_between")
        for s in ("게이트웨이 NAT 규칙 때문에 web-01 VM 과 db-01 VM 끼리 안 되나?", "게이트웨이 방화벽이 막는 것 같은데 web-01 VM 과 db-01 VM 끼리 통신 안 돼"):
            with self.subTest(s=s):
                self.assertFalse(gateway_blamed(s))

    def test_the_gateway_line_is_said_when_a_vm_is_not_found_too(self):
        # Review R749-3: with a VM NSX does not list, the answer said "DFW 가능성 낮음" and nothing of the gateway blamed.
        out = T.ask(T.service(FewGroups()), "게이트웨이 응답 없는데 sc-fill01 VM 과 sc-mig01 VM 서로 통신 안돼")
        self.assertTrue(out["headline"].startswith("게이트웨이를 의심하신 부분 -- NSX 가 본 게이트웨이: "), out["headline"])

    def test_the_edge_state_is_said_as_the_configuration_state(self):
        # Review R749-5: transport-nodes/state is the realization state, not the data plane or HA.
        out = T.ask(T.service(FewGroups()), self.BLAMED[0])
        self.assertIn("구성 상태(realization)", out["headline"])
        self.assertIn("실행·HA 상태는 읽지 않음", out["headline"])
        self.assertIn("'게이트웨이 목록 보여줘'", out["headline"])         # R749-6: the list it did not show is one ask away


    def test_vm_names_with_gw_in_them_are_not_cut_as_the_gateways(self):
        # Review R749-1r: a shape list of gateway names took "apigw-01", "pgw-db01" (an API gateway VM, a telecom VNF) for
        # the gateway's and lost the second VM again. Nothing is cut by shape; t0/t1 alone is the routing word.
        for s in ("web-01 과 pgw-db01 gateway 는 통신 되는데 서로 접속이 막혀", "web-01 과 apigw-01 게이트웨이까지는 핑 되는데 서로 안 돼",
                  "sgw-01 과 pgw-01 게이트웨이까지는 ping 되는데 서로 ping 안 됨", "web-01 VM 과 apigw-01 게이트웨이로는 통신이 되는데 서로 안 돼",
                  "t1-prod 게이트웨이로는 통신이 되는데 web-01 과 db-01 VM 끼리 안 돼",
                  "t1-prod 게이트웨이 뒤의 web-01 VM 과 t1-dev 게이트웨이 뒤의 db-01 VM 끼리 통신이 안 돼"):
            with self.subTest(s=s):
                self.assertEqual(key(s), "dfw_between")
        for s, want in (("web-01 VM 과 db-01 VM 이 t1-gw01 게이트웨이로 통신해?", "tier1s"), ("T1 게이트웨이 상태", "tier1s")):
            with self.subTest(s=s):
                self.assertEqual(key(s), want)

    def test_the_blamed_answer_stays_within_each_cap(self):
        # Review R749-8: the longer gateway line put the answer at 1,034 under a 1,000 cap (1,073 with an Edge's state
        # missing); the fitter does not cut the headline.
        import demo_dryrun
        from nsx_mcp.shape import wire_len

        class StatesMissing(FewGroups):
            async def send(self, prepared):
                path = prepared.url.split("https://nsx", 1)[1].split("?")[0]
                if path == "/api/v1/transport-nodes/state":
                    return 200, demo_dryrun._paged([]), {}
                return await super().send(prepared)
        for cap in (1000, 1500, 2800):
            for fake in (FewGroups(), StatesMissing()):
                for s in (self.BLAMED[0], "web-01 VM 과 db-01 VM 끼리 통신이 안 되는데 게이트웨이 목록도 보여줘"):
                    with self.subTest(cap=cap, fake=type(fake).__name__, s=s):
                        svc = demo_dryrun.build(cap=cap)
                        svc.client = svc.nsx.client = fake
                        out = T.ask(svc, s)
                        self.assertEqual(out["used"]["query"], "dfw_between", out)
                        self.assertLessEqual(wire_len(out), cap)
                        self.assertIn("실행·HA 상태는 읽지 않음", out["headline"])
                        self.assertEqual("'게이트웨이 목록 보여줘'" in out["headline"], cap >= 1500)

if __name__ == "__main__":
    unittest.main()
