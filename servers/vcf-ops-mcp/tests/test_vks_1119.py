"""159, 2026-11-19 (관리자: "VKS 관련 질문도 엉망이야") — 20문 agent 실행에서 틀린 네 가지.

1. 개요의 "파드 140(실행 안 됨 0)" 바로 뒤 "실행 안 되는 파드 있어?" 가 Failed 1개 -- Supervisor 의 집계는 0, 노드의 집계는 1.
   두 수를 출처와 함께 말한다(같으면 전과 같다).
2. "kubernetes-cluster-2zt4 노드 몇 개야?"(name=그 클러스터) 가 Supervisor 노드 7개 -- 그 VKS 클러스터의 행(노드 2)으로.
3. "컨트롤 플레인 노드 상태 보여줘" 가 no_match -- 쿠버네티스 낱말이 없었다. 제어 VM 행만, 전체 수와 함께. NSX·vCenter 의
   컨트롤 플레인은 받지 않는다.
4. name="Supervisor" 가 "'Supervisor' 이름의 객체 없음(no match) -- 전체 기준" 을 붙였다 -- 종류 낱말은 이름이 아니다.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_vks as T  # noqa: E402
from product_mcp import vks  # noqa: E402
from product_mcp.tools import wire_len  # noqa: E402


def reply(sentence, name=""):
    out = T.ask(T.service(), sentence, name)
    return out, str(out.get("reply") or "")


class TestPodsNotRunningBothCounts(unittest.TestCase):
    def test_the_supervisors_count_and_the_nodes_sum_are_both_said_when_they_differ(self):
        _, text = reply("VKS 클러스터 상태 알려줘")
        self.assertIn("실행 안 됨: Supervisor 집계 0, 노드별 합 2", text)

    def test_a_missing_supervisor_count_is_said_missing_not_zero(self):
        stats = {k: dict(v) for k, v in T.STATS.items()}
        del stats["sup"]["Summary|NumberOfPodsNotRunning"]
        with mock.patch.object(T, "STATS", stats):
            _, text = reply("VKS 클러스터 상태 알려줘")
        self.assertIn("실행 안 됨: Supervisor 집계 값 없음, 노드별 합 2", text)

    def test_nodes_without_a_value_are_counted_beside_the_sum(self):
        stats = {k: dict(v) for k, v in T.STATS.items()}
        del stats["n1"]["Summary|NumberOfPodsNotRunning"]
        with mock.patch.object(T, "STATS", stats):
            _, text = reply("VKS 클러스터 상태 알려줘")
        self.assertIn("노드별 합 2(값 없는 노드 1개 빼고)", text)

    def test_a_missing_value_with_one_count_to_say_is_still_missing(self):
        stats = {k: dict(v) for k, v in T.STATS.items()}
        del stats["sup"]["Summary|NumberOfPodsNotRunning"]
        for n in ("n1", "n2"):
            del stats[n]["Summary|NumberOfPodsNotRunning"]
        with mock.patch.object(T, "STATS", stats):
            _, text = reply("VKS 클러스터 상태 알려줘")
        self.assertIn("파드 139(실행 안 됨 값 없음)", text)

    def test_one_count_when_they_agree(self):
        stats = {k: dict(v) for k, v in T.STATS.items()}
        stats["n2"]["Summary|NumberOfPodsNotRunning"] = 0
        with mock.patch.object(T, "STATS", stats):
            _, text = reply("VKS 클러스터 상태 알려줘")
        self.assertIn("파드 139(실행 안 됨 0)", text)
        self.assertNotIn("노드별 합", text)


class TestAClustersNodes(unittest.TestCase):
    def test_a_vks_clusters_nodes_are_its_row_not_the_supervisors(self):
        out, text = reply("kubernetes-cluster-2zt4 노드 몇 개야?", "kubernetes-cluster-2zt4")
        self.assertEqual(out["used"]["view"], "overview")
        self.assertIn("| kubernetes-cluster-2zt4 | ks-vks-ns | 주의(YELLOW) | False | False | 4 (1) |", text)
        self.assertNotIn("Supervisor 노드(nodes)", text)

    def test_a_fragment_or_a_sentence_about_supervisor_nodes_keeps_the_node_table(self):
        # R744-3: "pais"/"cluster" are fragments; "Supervisor 노드" asked the Supervisor's nodes.
        for q, name in (("Supervisor 노드 상태", "pais"), ("Supervisor 노드 상태", "cluster"),
                        ("Supervisor 노드 상태", "kubernetes-cluster-2zt4")):
            out, _ = reply(q, name)
            self.assertEqual(out["used"]["view"], "nodes", (q, name))

    def test_the_clusters_counts_lead_the_first_line_under_a_small_cap(self):
        out = T.ask(T.service(cap=1000), "kubernetes-cluster-2zt4 노드 몇 개야?", "kubernetes-cluster-2zt4")
        self.assertIn("VKS 클러스터 kubernetes-cluster-2zt4: 노드 4(다운 1), 파드 40(실행 안 됨 2).", str(out["reply"])[:260])

    def test_a_name_that_is_the_start_of_another_clusters_is_that_cluster_only(self):
        # R744b-1: "kubernetes-cluster-2" also matched "-20" and "-2zt4"; the worst-first sort put "-20" first.
        objects = T.OBJECTS + [T.obj("g3", "kubernetes-cluster-2", "GuestCluster"),
                               T.obj("g4", "kubernetes-cluster-20", "GuestCluster", health="RED")]
        stats = dict(T.STATS, g3={"Summary|NodeCount": 3, "Summary|PodCount": 9, "Summary|NodesDown": 0,
                                  "Summary|NumberOfPodsNotRunning": 0},
                     g4={"Summary|NodeCount": 6, "Summary|PodCount": 90, "Summary|NumberOfPodsNotRunning": 4})
        with mock.patch.object(T, "OBJECTS", objects), mock.patch.object(T, "STATS", stats):
            out, text = reply("kubernetes-cluster-2 노드 몇 개야?", "kubernetes-cluster-2")
        self.assertIn("VKS 클러스터 kubernetes-cluster-2: 노드 3(다운 0), 파드 9(실행 안 됨 0).", text)
        self.assertNotIn("| kubernetes-cluster-20 |", text)

    def test_the_counts_lead_also_when_the_sentence_was_an_overview(self):
        # R744b-4: "VKS 클러스터 노드 몇 개야?" + name went to the overview first and had no counts in front.
        _, text = reply("VKS 클러스터 노드 몇 개야?", "kubernetes-cluster-2zt4")
        self.assertIn("VKS 클러스터 kubernetes-cluster-2zt4: 노드 4(다운 1)", text[:300])

    def test_a_supervisor_nodes_name_is_still_the_node_table(self):
        out, text = reply("Supervisor 노드 상태", "esx10")
        self.assertEqual(out["used"]["view"], "nodes")
        self.assertIn("| esx10.rainbow.lab |", text)


class TestControlPlane(unittest.TestCase):
    def test_the_control_plane_is_the_control_plane_vms_rows(self):
        for q in ("컨트롤 플레인 노드 상태 보여줘", "control plane nodes status", "Supervisor 컨트롤 플레인 노드 상태"):
            out, text = reply(q)
            self.assertEqual(out["used"]["view"], "nodes", q)
            self.assertIn("Supervisor 컨트롤 플레인 노드(control plane) 1개(Supervisor 노드 전체 2개 중)", text, q)
            self.assertNotIn("| esx10.rainbow.lab |", text, q)

    def test_another_products_control_plane_is_not_this(self):
        for q in ("NSX 컨트롤 플레인 노드 상태", "NSX Manager control plane node status", "vCenter 컨트롤 플레인 노드",
                  "ESXi 호스트 컨트롤 플레인 노드", "컨트롤 플레인 상태",
                  # R744-2: other products and names, by the whole form.
                  "VCF Automation 컨트롤 플레인 노드 상태", "Automation control plane nodes", "vRA control plane nodes",
                  "Avi 컨트롤 플레인 노드", "Harbor 컨트롤 플레인 노드", "esx10 컨트롤 플레인 노드 상태",
                  "ks-esx10 컨트롤 플레인 노드", "트랜스포트 노드 컨트롤 플레인 연결 상태", "VCF Operations 컨트롤 플레인 노드"):
            self.assertFalse(vks.asks(q), q)

    def test_the_neighbours_of_the_form_are_taken(self):
        for q in ("컨트롤 플레인 VM 상태", "제어 플레인 노드 상태", "master node 상태", "컨트롤 플레인 노드 몇 개야?",
                  "control plane nodes ready?",
                  # R744b-2: Korean predicates and English asking words.
                  "컨트롤 플레인 노드 문제 있어?", "컨트롤 플레인 노드 다운된 것 있어?", "컨트롤 플레인 노드 상태 알려주세요",
                  "컨트롤 플레인 노드 정상이야?", "컨트롤 플레인 노드 상태 확인 부탁해", "how many control plane nodes",
                  "what is the control plane node status", "마스터 노드 상태 보여줘"):
            self.assertTrue(vks.asks(q), q)

    def test_other_nodes_beside_the_control_plane_keep_the_whole_table(self):
        # R744-1: "and ESXi", "포함", "아닌 것" asked more than (or other than) the control plane.
        for q in ("Supervisor 컨트롤 플레인과 ESXi 노드 상태", "Supervisor control plane and worker nodes",
                  "Supervisor 노드 상태 (컨트롤 플레인 포함)", "Supervisor 노드 중 컨트롤 플레인 아닌 것",
                  "Supervisor 노드 상태 컨트롤 플레인 빼고"):
            out, text = reply(q)
            self.assertIn("Supervisor 노드(nodes) 2개", text, q)

    def test_not_ready_and_every_control_plane_node_are_still_the_control_plane(self):
        # R744b-3: "아닌"/"not"/"모든"/"과 " anywhere kept the whole table and mixed ESXi nodes' NotReady in.
        for q in ("Ready 아닌 Supervisor 컨트롤 플레인 노드 있어?", "Supervisor control plane nodes not ready",
                  "모든 Supervisor 컨트롤 플레인 노드 보여줘", "Supervisor 컨트롤 플레인 노드 상태와 버전",
                  "Supervisor 컨트롤 플레인 노드 점검 결과 보여줘"):
            _, text = reply(q)
            self.assertIn("Supervisor 컨트롤 플레인 노드(control plane) 1개", text, q)

    def test_control_plane_as_name_is_the_role(self):
        _, text = reply("Supervisor 노드 상태", "Control-Plane")
        self.assertNotIn("이름의 객체 없음", text)
        self.assertIn("Supervisor 컨트롤 플레인 노드(control plane) 1개", text)

    def test_a_usage_question_on_the_node_table_says_it_has_no_usage(self):
        _, text = reply("Supervisor 노드 CPU 사용률")
        self.assertIn("노드 표에는 CPU·메모리 사용률 값이 없음", text)


class TestTheKindIsNotAName(unittest.TestCase):
    def test_supervisor_as_name_is_no_name(self):
        for q, name in (("Supervisor 노드 상태", "Supervisor"), ("Supervisor 서비스 상태", "Supervisor"),
                        ("VKS 클러스터 상태", "VKS"), ("VKS 클러스터 상태", "VKS 클러스터"), ("쿠버네티스 클러스터 상태", "Kubernetes")):
            _, text = reply(q, name)
            self.assertNotIn("이름의 객체 없음", text, (q, name))

    def test_a_real_name_that_is_not_there_is_still_said(self):
        _, text = reply("VKS 클러스터 상태", "nope-cluster")
        self.assertIn("'nope-cluster' 이름의 객체 없음", text)


if __name__ == "__main__":
    unittest.main()


class TestOverviewReadability(unittest.TestCase):
    """159 11-19 (admin): "VKS 관련 질의들 가독성을 높여야해" -- the overview's head was one run-on sentence of ten clauses
    with an English gloss on each. Now a title line and one item per kind of fact, the table under it as before.
    159 11-19(관리자): 개요 머리가 영어 괄호를 단 열 마디짜리 한 문장이었다. 제목 한 줄 + 종류마다 항목 한 줄, 표는 그 아래."""

    def head(self, q="VKS 클러스터 상태 알려줘"):
        from test_vks import ask, service
        out = ask(service(), q)
        self.assertLessEqual(wire_len(out), 2800)
        return out["reply"].split("\n\n")[0]

    def test_the_head_is_a_title_and_items(self):
        lines = self.head().splitlines()
        self.assertTrue(lines[0].startswith("⚠️ 수집 경고"), lines)
        self.assertEqual(lines[1], "**Supervisor ks-sup01 — 상태 정상(GREEN)**")
        self.assertTrue(all(x.startswith("- ") for x in lines[2:]), lines)
        self.assertIn("- CPU 12.3% · 메모리 30%", lines)
        self.assertIn("- VKS 클러스터 2개", lines)
        self.assertTrue(any(x.startswith("- 활성 알림 2건") for x in lines), lines)

    def test_the_head_has_no_english_glosses_on_its_own_words(self):
        head = self.head()
        for gloss in ("(VKS clusters)", "(active alerts)", "(distribution)", "(config/kubernetes)", "(collection warning)"):
            self.assertNotIn(gloss, head)

    def test_the_table_headers_are_short(self):
        from test_vks import ask, service
        table = ask(service(), "VKS 클러스터 상태 알려줘")["reply"].split("\n\n")[1]
        self.assertTrue(table.startswith("| VKS 클러스터 | 네임스페이스 | 상태 | Available | 애드온 | 노드(다운) | 파드(실행 안 됨) | 알림 |"),
                        table.splitlines()[0])

    def test_a_named_cluster_leads_with_its_own_bold_line(self):
        from test_vks import ask, service
        reply = ask(service(), "VKS 클러스터 상태", name="kubernetes-cluster-2zt4")["reply"]
        self.assertIn("**VKS 클러스터 kubernetes-cluster-2zt4: 노드 4(다운 1), 파드 40(실행 안 됨 2).**\n**Supervisor", reply)
