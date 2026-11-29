"""#658 후속 묶음 2 (관리자, 2026-11-17): O-04·O-05·O-16·O-18(VKS 노드·파드 수 0), O-34 의 둘(히트맵), O-41 의 하나(기간 숫자).

행마다 "그 문장이 main 에서 받은 답" 을 재현하고, 이웃 문장이 그대로인지 함께 본다. 대역은 다른 시험의 것을 그대로 쓴다:
VKS 는 test_vks_zero_497(159 ops-probe 모양), 히트맵·기간은 test_slowdown·test_heatmap 의 db-01, 알림은 test_fix1026.

Second batch of #658 follow-ups. Each class reproduces what main answered for the row's sentence and holds the
neighbouring sentences where they were. The stand-ins are the other test modules' own.
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import heatmap, vks                      # noqa: E402
from product_mcp.tools import wire_len                    # noqa: E402
import test_fix1026 as F                                  # noqa: E402
import test_heatmap as H                                  # noqa: E402
import test_long_input_640 as L                           # noqa: E402
import test_slowdown as S                                 # noqa: E402
import test_vks_zero_497 as Z                             # noqa: E402

TAIL = "…(상한으로 줄임, cut at the size cap)"


def said(out):
    return out.get("reply") or out.get("suggested_reply") or ""


class TestANamedVksClusterWithTheWordCluster(unittest.TestCase):
    """O-04: "pais-c0965260 클러스터 노드 수가 0 인 이유" 가 no_match 였다 -- 개요가 보여 준 이름에 "클러스터" 를 붙였을 뿐인데."""

    def test_the_name_of_a_vks_cluster_followed_by_the_word_cluster_gets_the_zero_answer_for_that_cluster(self):
        for q, row in (("pais-c0965260 클러스터 노드 수가 0 인 이유", "| pais-c0965260 | 0/0 | 찾지 못함(none found) | - | - |"),
                       ("kubernetes-cluster-2zt4 클러스터 파드 수가 0 으로 나오는 이유",
                        "| kubernetes-cluster-2zt4 | 0/0 | openwebui-k8s | 2 | 34 |")):
            with self.subTest(q=q):
                out = Z.ask(Z.lab(), q)
                self.assertTrue(out.get("ok"), out)
                self.assertEqual(out["used"]["view"], "zero")
                self.assertIn("VKS 클러스터 1개 중 1개의 노드·파드 수가 0 으로 나옴", out["reply"])
                self.assertEqual(Z.table(out["reply"]), [row])          # that cluster alone
                self.assertLessEqual(wire_len(out), 2800)

    def test_the_same_sentence_about_a_compute_cluster_is_still_not_answered_with_vks_clusters(self):
        # 이름이 VKS 클러스터인지는 목록이 정한다(_zero_scope) -- 글자로 받은 것은 문만 연 것이다.
        # The listing decides whether the name is a VKS cluster: the letters only let the sentence in.
        out = Z.ask(Z.lab(), "ks-mgmt-cl01 클러스터 노드 수가 0 인 이유")
        self.assertEqual(out.get("error"), "no_match", out)
        self.assertNotIn("VKS 클러스터", said(out))

    def test_the_word_cluster_without_a_name_before_it_is_as_before(self):
        for q in ("클러스터 노드 수가 0 인 이유", "클러스터 노드 수가 0 으로 나오는 이유", "Ops 클러스터 노드가 0 으로 나오는 이유",
                  "클러스터 ks-mgmt-cl01 노드 수가 0 인 이유"):
            with self.subTest(q=q):
                self.assertFalse(vks.asks_zero(q))

    def test_a_plain_word_before_cluster_is_not_a_name(self):
        # "클러스터" 앞이 이름꼴이 아니면 그 "클러스터" 는 컴퓨트 클러스터일 수 있다 -- 전처럼 받지 않는다.
        # A word before "클러스터" that is no name leaves it a possible compute cluster: not taken, as before.
        for q in ("운영 클러스터 노드 수가 0 인 이유", "우리 클러스터 파드 수가 0 으로 나오는 이유", "the cluster why 0 nodes"):
            with self.subTest(q=q):
                self.assertFalse(vks.asks_zero(q))

    def test_the_sentences_test_vks_zero_497_lists_are_where_they_were(self):
        self.assertEqual([q for q in Z.YES if not vks.asks_zero(q)], [])
        self.assertEqual([q for q in Z.NO if vks.asks_zero(q)], [])


class TestAQuestionAboutSingleNodesIsNotAnsweredWithTheClusterTable(unittest.TestCase):
    """O-05: "파드 수가 0 인 노드가 있는 이유"·"노드당 파드 수가 0 인 이유" 에 VKS 클러스터 표가 나갔다 -- 노드별 값은 읽지 않는다."""

    PER_NODE = ("파드 수가 0 인 노드가 있는 이유", "노드당 파드 수가 0 인 이유", "노드별 파드 수가 0 인 이유",
                "파드 수가 0개인 노드가 있는 이유", "노드마다 파드 수가 0 으로 나오는 이유")

    def test_a_per_node_sentence_gets_no_cluster_table_after_the_one_listing(self):
        for q in self.PER_NODE:
            with self.subTest(q=q):
                rest = Z.lab()
                out = Z.ask(rest, q)
                self.assertEqual(out.get("error"), "not_supported", out)
                self.assertNotIn("| VKS 클러스터(cluster) |", said(out))
                self.assertNotEqual((out.get("used") or {}).get("view"), "zero")
                # 목록 한 번: VKS 클러스터가 있는지를 읽은 뒤에 거절한다(리뷰 712 F3). main 은 여섯 번 읽고 표를 냈다.
                # One listing: declined after reading whether VKS clusters exist (review 712 F3); main read six times.
                self.assertEqual(len(rest.sent), 1)

    def test_where_there_is_no_vks_the_per_node_sentence_keeps_mains_no_data(self):
        # VKS 가 없는 환경에서는 "지원 안 함" 이 아니라 main 의 "GuestCluster 객체 0개" -- 게이트웨이가 vCenter 의 Supervisor 수와
        # 함께 말하는 답이다(리뷰 712 F3). / At a site with no VKS: main's no_data, which the gateway completes.
        for q in ("파드 수가 0 인 노드가 있는 이유", "노드당 파드 수가 0 인 이유"):
            with self.subTest(q=q):
                out = Z.ask(Z.site([]), q)
                self.assertEqual(out.get("error"), "no_data", out)
                self.assertIn("GuestCluster 객체 0개", said(out))

    def test_whether_it_is_collected_per_node_is_still_the_zero_answer(self):
        # 꼴 ②(수집이 되는지)는 노드별·노드마다가 있어도 zero 보기다 -- 꼴 ①(0 + 이유)에서만 노드 하나하나를 가린다.
        # Shape (2) stays the zero view with a per-node word in it; single nodes are told apart inside shape (1) only.
        for q in ("VKS 클러스터 노드별 수집 여부", "VKS 클러스터 파드별 수집 되나?", "게스트 클러스터 노드마다 수집 안 되는 이유",
                  "VKS 클러스터 노드당 파드 수집 되나", "VKS 클러스터 노드별 파드 수가 0 인데 수집 안 되는 이유"):
            with self.subTest(q=q):
                out = Z.ask(Z.lab(), q)
                self.assertEqual((out.get("used") or {}).get("view"), "zero", out)

    def test_a_second_count_after_the_zero_is_not_a_single_node(self):
        for q in ("노드 수가 0 인 파드 수도 0 인 이유", "VKS 클러스터 노드 수 0 인 파드 수 0 이유", "노드 수가 0 의 파드 수가 0 인 이유"):
            with self.subTest(q=q):
                out = Z.ask(Z.lab(), q)
                self.assertEqual((out.get("used") or {}).get("view"), "zero", out)

    def test_the_count_questions_beside_them_still_get_the_zero_answer(self):
        for q in ("파드 수가 0 으로 나오는 이유", "노드·파드 수가 0 인 이유", "노드 수가 0 인 이유", "왜 파드 수가 0 으로 보이지",
                  "VKS 노드 수가 0개인 원인"):
            with self.subTest(q=q):
                out = Z.ask(Z.lab(), q)
                self.assertEqual(out["used"]["view"], "zero", out)
                self.assertEqual(len(Z.table(out["reply"])), 2)


class TestACutKubernetesListingLinksNoCluster(unittest.TestCase):
    """O-16: 잘린 Kubernetes 통합 목록에서 보이는 노드가 모두 한 클러스터 것이면 그 계정의 수를 그 클러스터 값으로 이었다."""

    @staticmethod
    def cut(body):
        return dict(body, pageInfo={"totalCount": 9999})

    def test_with_a_cut_listing_the_accounts_counts_are_not_given_as_the_clusters(self):
        for q in (Z.OVERVIEW, Z.CHIP):
            with self.subTest(q=q):
                rest = Z.lab(listing=self.cut)
                reply = Z.ask(rest, q)["reply"]
                self.assertNotIn("Kubernetes 통합 계정 'openwebui-k8s' 의 값", reply)
                self.assertNotIn("| 2 (-) | 34 (0) |", reply)
                self.assertNotIn("| openwebui-k8s | 2 | 34 |", reply)
                self.assertIn("확인 못 함(not confirmed: Kubernetes 통합 목록이 잘림, listing cut)", reply)
                # 그 문장이 첫 줄이 아닐 수 있다(수집 경고·상태 줄이 앞에 올 때, #744): 클러스터 이름과 "확인 못 함" 이 든 줄에서 본다.
                first = next(ln for ln in reply.splitlines() if "확인 못 함(not confirmed" in ln and "kubernetes-cluster-2zt4" in ln)
                at = first.index("확인 못 함(not confirmed")
                self.assertIn("kubernetes-cluster-2zt4", first[:at])        # named among the unconfirmed
                self.assertIn("pais-c0965260", first[:at])
                # 잇지 않으므로 계정 값을 읽을 일도 없다: 목록 한 번뿐. / Nothing linked, so no stats read: the listing only.
                self.assertEqual(len(rest.k8s_calls()), 1)

    def test_the_zero_answer_of_a_cut_listing_marks_both_clusters_not_confirmed(self):
        rows = Z.table(Z.ask(Z.lab(listing=self.cut), Z.CHIP)["reply"])
        self.assertEqual(sorted(rows), ["| kubernetes-cluster-2zt4 | 0/0 | 확인 못 함(not confirmed) | - | - |",
                                        "| pais-c0965260 | 0/0 | 확인 못 함(not confirmed) | - | - |"])

    def test_a_whole_listing_links_as_before(self):
        whole = Z.ask(Z.lab(listing=lambda body: body), Z.CHIP)["reply"]
        self.assertIn("| kubernetes-cluster-2zt4 | 0/0 | openwebui-k8s | 2 | 34 |", whole)
        self.assertIn("| pais-c0965260 | 0/0 | 찾지 못함(none found) | - | - |", whole)


class TestTheCapCutEndsOnAWholeWord(unittest.TestCase):
    """O-18: "…(상한으로 줄임)" 앞이 "Supervi"·"CRITICA"·"구성" 같은 잘린 낱말이었다(상한 600~800)."""

    def test_at_word_drops_the_broken_word_and_keeps_what_is_whole(self):
        self.assertEqual(vks._at_word("VKS 클러스터 2개(Supervi"), "VKS 클러스터")
        self.assertEqual(vks._at_word("활성 알림 2건(CRITICA"), "활성 알림")
        self.assertEqual(vks._at_word("노드 7, 파드 139 "), "노드 7, 파드")      # no way to tell a whole last word: it goes
        # 가까이에 공백이 없으면 그대로 -- 낱말 하나가 답의 전부일 수 있다. / No blank near the end: left as cut.
        long_word = "x" * 200
        self.assertEqual(vks._at_word(long_word), long_word)
        self.assertEqual(vks._at_word("가 " + long_word), "가 " + long_word)
        self.assertEqual(vks._at_word(""), "")

    def test_a_cut_overview_ends_on_a_word_of_the_uncut_answer_and_stays_under_the_cap(self):
        cut_seen = 0
        for q in (Z.OVERVIEW, Z.CHIP, "실행 안 되는 파드 있어?"):
            # 상한마다 첫 줄의 꼴(긴 꼴·짧은 꼴)이 달라, 넉넉한 상한 여러 개의 낱말을 모은다.
            # The first line has a long and a short form by cap, so the words of several roomy caps are pooled.
            whole = set()
            for cap in (2800, 1500, 1200, 1000):
                whole |= set(Z.ask(Z.lab(), q, cap=cap)["reply"].split())
            for cap in (500, 550, 600, 650, 700, 750, 800):
                with self.subTest(q=q, cap=cap):
                    out = Z.ask(Z.lab(), q, cap=cap)
                    self.assertLessEqual(wire_len(out), cap)
                    if not out["reply"].endswith(TAIL):
                        continue
                    cut_seen += 1
                    body = out["reply"][:-len(TAIL)]
                    self.assertTrue(body.strip(), out["reply"])
                    self.assertIn(body.split()[-1], whole, out["reply"][-90:])
        self.assertGreater(cut_seen, 6)          # the caps above do reach the cut


class TestAHeatmapOfAMetricItDoesNotDraw(unittest.TestCase):
    """O-34: "db-01 CPU ready 히트맵" 이 CPU 사용률 히트맵으로 나갔다 -- 물은 지표가 아닌 값을 그 질문의 답으로."""

    def ask(self, q, name=""):
        svc = H.svc()
        return S.run(svc.query(q, name=name)), svc.client

    def test_a_cpu_ready_heatmap_is_asked_back_and_not_drawn_as_usage(self):
        for q, word in (("db-01 CPU ready 히트맵", "ready"), ("db-01 CPU ready heatmap", "ready"),
                        ("db-01 CPU 경합 히트맵", "경합"), ("db-01 메모리 스왑 히트맵 한 달", "스왑"),
                        ("db-01 메모리 벌룬 히트맵", "벌룬"), ("db-01 CPU demand 히트맵", "demand"),
                        ("db-01 CPU co-stop 히트맵", "co-stop")):
            with self.subTest(q=q):
                out, client = self.ask(q)
                self.assertEqual(out.get("error"), "metric_not_offered", out)
                self.assertIn(f"'{word}' 지표의 히트맵은 그리지 않습니다", out["suggested_reply"])
                self.assertIn("CPU 사용률과 메모리 사용률만", out["suggested_reply"])
                self.assertNotIn("히트맵(heatmap) --", said(out))
                self.assertEqual(client.calls, [])                           # asked back without a call
                self.assertEqual(len(out["next"]), 2)
                for chip in out["next"]:
                    # 칩은 그릴 수 있는 문장이어야 한다 -- 눌렀더니 또 되묻기면 안 된다.
                    # A chip must be a sentence that draws: pressed, it must not ask back again.
                    self.assertEqual(heatmap.not_drawn(chip, "db-01"), "")
                    drawn, _ = self.ask(chip)
                    self.assertIn("히트맵(heatmap) --", drawn.get("reply", ""), chip)

    def test_the_chips_keep_the_period_said(self):
        out, _ = self.ask("db-01 메모리 스왑 히트맵 한 달")
        self.assertEqual(out["next"], ["db-01 CPU 히트맵 한 달", "db-01 메모리 히트맵 한 달"])

    def test_the_name_argument_carries_the_target_the_same_way(self):
        out, client = self.ask("CPU ready 히트맵", name="db-01")
        self.assertEqual(out.get("error"), "metric_not_offered", out)
        self.assertEqual(client.calls, [])

    def test_usage_heatmaps_and_words_that_only_look_like_one_are_drawn_as_before(self):
        for q in ("db-01 CPU 히트맵", "db-01 CPU 사용률 히트맵", "db-01 메모리 히트맵 한 달", "db-01 CPU heatmap",
                  "db-01 CPU 히트맵 수요일", "db-01 CPU 히트맵 html 로", "db-01 메모리 사용률 요일별 시간대 히트맵"):
            with self.subTest(q=q):
                out, _ = self.ask(q)
                self.assertIn("히트맵(heatmap) --", out.get("reply", ""), out)

    def test_an_english_swap_heatmap_is_asked_back_too(self):
        for q, word in (("db-01 memory swap heatmap", "swap"), ("db-01 memory swapped heatmap", "swapped")):
            with self.subTest(q=q):
                out, client = self.ask(q)
                self.assertEqual(out.get("error"), "metric_not_offered", out)
                self.assertIn(f"'{word}' 지표의 히트맵은", out["suggested_reply"])
                self.assertEqual(client.calls, [])

    def test_usage_said_or_the_word_turned_down_or_outside_the_phrase_draws(self):
        # 리뷰 712 F4: 낱말이 문장 어디에 있든 되물었다. 히트맵의 지표는 "<CPU·메모리> … 히트맵" 구절이 말한다.
        # Review 712 F4: asked back wherever the word stood. The phrase "<CPU / memory> … heatmap" says the metric.
        for q, head in (("db-01 CPU ready 말고 사용률 히트맵", "CPU 사용률 히트맵"),
                        ("db-01 CPU 사용률 히트맵, ready 는 말고", "CPU 사용률 히트맵"),
                        ("db-01 CPU usage heatmap, not ready time", "CPU 사용률 히트맵"),
                        ("db-01 CPU 사용률 히트맵 demand 아니고 usage", "CPU 사용률 히트맵"),
                        ("db-01 메모리 사용률 히트맵 (스왑 제외)", "메모리 사용률 히트맵"),
                        ("db-01 메모리 사용률(consumed 기준 아님) 히트맵", "메모리 사용률 히트맵"),
                        ("db-01 CPU 히트맵 그려줘 wait 없이 바로", "CPU 사용률 히트맵"),
                        ("db-01 CPU 히트맵 on demand 로 보여줘", "CPU 사용률 히트맵"),
                        ("db-01 CPU 사용률 히트맵으로 수요 패턴 보여줘", "CPU 사용률 히트맵"),
                        ("db-01 CPU 사용률 히트맵 경합 시간대 찾게", "CPU 사용률 히트맵"),
                        ("스왑서버 db-01 메모리 히트맵", "메모리 사용률 히트맵")):
            with self.subTest(q=q):
                out, _ = self.ask(q)
                self.assertIn(f"db-01 {head}(heatmap) --", out.get("reply", ""), out)

    def test_the_metric_left_after_usage_is_turned_down_is_asked_back(self):
        # 사용률을 물리치고 다른 지표를 말한 문장은 그리지 않는다 -- "사용률" 낱말이 있다고 그리면 물리친 것을 그린다.
        # Usage turned down for another metric is not drawn: drawing on the word "사용률" alone draws what was declined.
        self.assertEqual(heatmap.not_drawn("db-01 CPU 사용률 말고 ready 히트맵", "db-01"), "ready")
        self.assertEqual(heatmap.not_drawn("db-01 CPU 사용률 대신 경합 히트맵", "db-01"), "경합")
        self.assertEqual(heatmap.not_drawn("db-01 CPU 히트맵 대신 메모리 스왑 히트맵", "db-01"), "스왑")
        self.assertEqual(heatmap.not_drawn("db-01 CPU ready 말고 사용률 히트맵", "db-01"), "")

    def test_a_target_whose_name_is_a_metric_word_is_not_that_metric(self):
        # `name` 으로 온 대상의 이름이 지표 낱말과 같을 수 있다("demand" VM) -- 이름을 뺀 문장에서 찾는다.
        # A target given by `name` may be called like a metric (a VM named "demand"): looked for with the name removed.
        self.assertEqual(heatmap.not_drawn("CPU demand 히트맵", "demand"), "")
        self.assertEqual(heatmap.not_drawn("CPU demand 히트맵"), "demand")
        self.assertEqual(heatmap.not_drawn("메모리 스왑 히트맵", "스왑"), "")

    def test_a_word_inside_the_objects_name_is_not_a_metric(self):
        self.assertEqual(heatmap.not_drawn("ready-01 CPU 히트맵", "ready-01"), "")
        self.assertEqual(heatmap.not_drawn("swap-test01 메모리 히트맵", "swap-test01"), "")
        self.assertEqual(heatmap.not_drawn("CPU 히트맵", "db-ready"), "")
        self.assertEqual(heatmap.not_drawn("db-01 CPU 히트맵 수요일"), "")           # Wednesday, not "수요" (demand)
        self.assertEqual(heatmap.not_drawn("db-01 CPU ready 히트맵", "db-01"), "ready")


class TestAHeatmapTurnedDownForATrend(unittest.TestCase):
    """O-34: "db-01 CPU 히트맵 말고 추이" 에 히트맵을 다시 그려 줬다."""

    def ask(self, q):
        return S.run(H.svc().query(q))

    def test_heatmap_turned_down_for_a_trend_is_not_drawn_as_a_heatmap(self):
        for q in ("db-01 CPU 히트맵 말고 추이", "db-01 CPU 히트맵 말고 추이 보여줘", "db-01 CPU 히트맵 대신 그래프로",
                  "db-01 메모리 히트맵은 말고 지난 7일 추이", "db-01 CPU 히트맵이 아니라 추세 그래프", "db-01 CPU heatmap 말고 trend"):
            with self.subTest(q=q):
                self.assertFalse(heatmap.asks(q))
                out = self.ask(q)
                self.assertNotIn("히트맵(heatmap) --", said(out), out)
                self.assertNotIn(out.get("error"), ("metric_unknown", "period_not_offered", "metric_not_offered"))

    def test_it_goes_where_the_same_sentence_without_the_heatmap_words_goes(self):
        # 이 대역은 기간을 말한 지표 질문에 "측정값 0개" 로 답한다 -- 히트맵 낱말을 뺀 문장과 같은 길, 같은 대상·지표·기간.
        # The stand-in answers a metric question with a period by "no points": the same route, object, metric and period
        # as the sentence without the heatmap words.
        turned = self.ask("db-01 메모리 히트맵은 말고 지난 7일 추이")
        plain = self.ask("db-01 메모리 지난 7일 추이")
        self.assertEqual(turned.get("error"), plain.get("error"))
        self.assertEqual(turned.get("used"), plain.get("used"))
        self.assertEqual(said(turned), said(plain))
        self.assertIn("db-01(VirtualMachine) 메모리 사용률", said(turned))

    def test_what_the_earlier_decisions_draw_is_still_drawn(self):
        # 611-R5·R6 의 결정과 그 이웃: 물리친 것이 히트맵이 아니거나(그래프 말고 히트맵), 다른 보기를 말하지 않았거나(말고 표로),
        # 추이"도" 달라는 문장. / The 611 decisions and their neighbours.
        for q, n in (("db-01 CPU 그래프 말고 히트맵 1주", 1), ("db-01 CPU 사용률 추이 말고 히트맵", 2), ("db-01 CPU 히트맵 말고 표로", 2),
                     ("db-01 CPU 히트맵 한 달 히트맵 말고 추이도", 4), ("db-01 CPU 히트맵 대신 한 달로", 4),
                     ("db-01 CPU heatmap instead of a trend chart, one month", 4),
                     ("show db-01 CPU heatmap instead of the trend for a month", 4)):
            with self.subTest(q=q):
                self.assertTrue(heatmap.asks(q))
                self.assertIn(f"히트맵(heatmap) -- 지난 {n}주", self.ask(q).get("reply", ""), q)

    def test_another_heatmap_asked_for_after_the_one_turned_down_is_drawn(self):
        # 리뷰 712 F2: "CPU 히트맵 대신 메모리 히트맵 차트로" 에 메모리 히트맵 대신 메모리 추이가 나갔다.
        # Review 712 F2: the memory trend went out where the memory heatmap was asked for.
        for q, head in (("db-01 CPU 히트맵 대신 메모리 히트맵 차트로 보여줘", "메모리 사용률 히트맵"),
                        ("db-01 CPU 히트맵 말고 메모리 히트맵 그래프", "메모리 사용률 히트맵"),
                        ("db-01 CPU 히트맵 말고 mermaid 그래프로 히트맵", "CPU 사용률 히트맵"),
                        ("db-01 CPU 히트맵 대신 볼 차트 없어? 일단 히트맵", "CPU 사용률 히트맵"),
                        ("db-01 CPU 히트맵 말고 추이까지 같이", "CPU 사용률 히트맵")):
            with self.subTest(q=q):
                self.assertTrue(heatmap.asks(q))
                self.assertIn(f"db-01 {head}(heatmap) --", self.ask(q).get("reply", ""), q)

    def test_the_period_ask_backs_are_still_ask_backs(self):
        for q in ("db-01 CPU 2주 히트맵 말고", "db-01 CPU 히트맵 2주 말고 한 달", "db-01 CPU 2주 히트맵 말고 다른 기간"):
            with self.subTest(q=q):
                self.assertEqual(self.ask(q).get("error"), "period_not_offered")


class TestAPeriodNoCalendarHolds(unittest.TestCase):
    """O-41: "db-01 지난 99999999일 CPU 사용률 추이" 가 파이썬 예외(ValueError: year -271764 is out of range)로 끝났다."""

    ASK_AGAIN = "부분을 지난 7일, 지난주, 지난달, 9월 21일, 어제 오후 6시부터 오늘 오전 8시까지 같은 형식으로 바꿔 다시 물어봐 주세요."

    def test_a_period_starting_before_1970_is_said_to_be_unread_and_nothing_is_called(self):
        for q, quoted in (("db-01 지난 99999999일 CPU 사용률 추이", "지난 99999999일"),
                          ("db-01 지난 30000일 CPU 사용률 추이", "지난 30000일"),
                          ("db-01 최근 99999999주 CPU 사용률", "최근 99999999주"),
                          ("db-01 지난 99999999개월 메모리 추이", "지난 99999999개월"),
                          ("db-01 last 99999999 days cpu usage trend", "last 99999999 days")):
            with self.subTest(q=q):
                svc = S.lab_service()
                out = S.run(svc.query(q))
                self.assertEqual(out.get("error"), "no_match", out)
                self.assertIn(f"'{quoted}' {self.ASK_AGAIN}", out["suggested_reply"])
                self.assertEqual(svc.client.calls, [])                 # no default period was read instead

    def test_a_count_of_hundreds_of_digits_is_not_echoed_back_whole(self):
        for digits in (40, 400, 3000, 5000):          # past 4,300 digits int() itself refuses the run
            with self.subTest(digits=digits):
                out = S.run(S.lab_service().query("db-01 지난 " + "9" * digits + "일 CPU 사용률 추이"))
                self.assertEqual(out.get("error"), "no_match", out)
                self.assertIn("'지난 999999999…99999일' " + self.ASK_AGAIN, out["suggested_reply"])
                self.assertLess(len(out["suggested_reply"]), 200)

    def test_the_three_tools_answer_instead_of_raising(self):
        # 실제 도구 셋으로: 예외면 FastMCP 가 JSON 이 아닌 오류 문구를 돌려줘 call() 의 json.loads 가 실패한다.
        # Through the real tools: an exception comes back as non-JSON error text and call()'s json.loads fails.
        for tool, args in (("ops_query", {"request": "db-01 지난 99999999일 CPU 사용률 추이"}),
                           ("ops_get_metric", {"request": "지난 99999999일 CPU 사용률 추이", "name": "db-01"}),
                           ("ops_top_n", {"request": "지난 99999999일 CPU 사용률 상위 5개 VM"}),
                           ("ops_query", {"request": "db-01 지난 " + "9" * 400 + "일 CPU 사용률 추이"})):
            for lean in (True, False):
                with self.subTest(tool=tool, lean=lean):
                    try:
                        out, took, sent = L.call(tool, args, lean=lean)
                    except KeyError:
                        continue          # the lean set does not serve this tool
                    self.assertIn(self.ASK_AGAIN, out.get("suggested_reply", ""), out)
                    self.assertEqual(sent, 0)
                    self.assertLess(took, L.LIMIT)
                    self.assertLessEqual(wire_len(out), 2800)

    def test_an_alert_question_with_such_a_period_is_not_answered_for_all_time(self):
        for q in ("지난 99999999일 알림 요약", "99999999년간 알림"):
            with self.subTest(q=q):
                out = F.ask(q)
                self.assertEqual(out.get("error"), "no_match", out)
                self.assertIn(self.ASK_AGAIN, out["suggested_reply"])
                self.assertNotIn("| 알람(Alert) |", said(out))

    def test_the_second_of_two_periods_is_judged_too(self):
        # "지난 7일 대비 지난 99999999일": 첫 기간만 읽혀 둘째가 말없이 버려졌다(리뷰 712 F5). 인용은 달력 밖인 그 대목이다.
        # Only the first period was read and the second dropped silently (review 712 F5). The quote is the one off the calendar.
        for q in ("db-01 지난 7일 대비 지난 99999999일 CPU 사용률", "db-01 지난 99999999일 대비 지난 7일 CPU 사용률"):
            with self.subTest(q=q):
                svc = S.lab_service()
                out = S.run(svc.query(q))
                self.assertEqual(out.get("error"), "no_match", out)
                self.assertIn(f"'지난 99999999일' {self.ASK_AGAIN}", out["suggested_reply"])
                self.assertEqual(svc.client.calls, [])

    def test_the_quote_is_the_whole_word_the_user_wrote(self):
        svc = S.lab_service()
        for q, quoted in (("지난 99999999분기 알림", "지난 99999999분기"), ("99999999년간 알림", "99999999년간"),
                          ("db-01 99999999일 동안 CPU 사용률", "99999999일 동안"),
                          ("db-01 99999999시간 전 CPU 사용률", "99999999시간 전"),
                          ("db-01 99999999시간 전부터 느려졌어", "99999999시간 전"),
                          ("db-01 지난 99999999일 사이 언제부터 느려졌어", "지난 99999999일"),
                          ("db-01 past 99999999 weeks cpu usage", "past 99999999 weeks")):
            with self.subTest(q=q):
                self.assertEqual(svc._off_calendar(q, S.NOW), quoted)

    def test_a_name_or_an_amount_holding_a_period_word_is_no_period(self):
        # A's required 1 on #712 (R712r2-1): "1000달러", "backup-700달", "tmp-30000일간" were refused at the door.
        svc = S.lab_service()
        for q in ("svc-1000달러 패킷 드롭 있어?", "비용 700달러 알림", "월 비용 1000달러 이상 VM", "backup-700달 상태",
                  "tmp-30000일간 상태"):
            with self.subTest(q=q):
                self.assertIsNone(svc._off_calendar(q, S.NOW))

    def test_a_dotless_i_is_no_unit_and_no_error(self):
        # A's required 2 on #712 (R712r2-3): re.I matched "mınutes"/"MİN" and _UNIT_MS raised KeyError.
        svc = S.lab_service()
        for q in ("db-01 last 5 mınutes CPU usage", "esx 10 MİN 상태"):
            with self.subTest(q=q):
                self.assertIsNone(svc._off_calendar(q, S.NOW))
                svc._parse_time_range(q, S.NOW)                 # no exception
        self.assertEqual(svc._off_calendar("db-01 past 99999999 weeks cpu usage", S.NOW), "past 99999999 weeks")

    def test_date_shaped_digits_in_a_name_or_a_number_are_no_period(self):
        # 리뷰 712 F1: 읽는 쪽이 "1205-03-12"·"1500.5.1"·"1521/1/2" 를 1970년 앞의 날짜로 읽어, 그 이름의 객체는 어떤 질문도
        # 문 앞에서 거절됐다. 수로 말한 기간이 없으면 거절하지 않고, 읽힌 것은 main 그대로다.
        # Review 712 F1: the reader takes these for dates before 1970 and every question naming such an object was
        # refused at the door. With no counted period there is no refusal, and what is read is what main read.
        svc = S.lab_service()
        for q in ("rack-1205-03-12 CPU 히트맵", "rack-1205-03-12 가 YELLOW 인 이유", "rack-1205-03-12 CPU 사용률",
                  "rack-1205-03-12 상태", "rack-1205-03-12 패킷 드롭 있어?", "rack-1205-03-12 지난 7일 CPU 사용률 추이",
                  "vm-clone-20251109-1-2 CPU 사용률", "esx-0101-01-02 CPU 사용률", "host-1101-02-03.corp.local CPU 사용률",
                  "lun-1500-1-1 지연", "db-01 CPU 사용률 1500.5.1 버전", "db-01 포트 1521/1/2 CPU 사용률",
                  "db-01 1969-12-31 CPU 사용률", "1970-01-01 알림", "db-01 2019-05-05 알림", "192.168.10.11 CPU 사용률",
                  "vCenter 8.0.3.00400-24322831 알림"):
            with self.subTest(q=q):
                self.assertIsNone(svc._off_calendar(q, S.NOW))
                self.assertIsNone(svc._unread_time(q))
                self.assertEqual(svc._parse_time_range(q, S.NOW), svc._read_time_range(q, S.NOW))

    def test_an_object_with_such_a_name_is_answered_about(self):
        name = "rack-1205-03-12"

        class Named(S.LabClient):
            async def send(self, prepared):
                if prepared.method == "GET":
                    self.calls.append((prepared.method, str(prepared.url)))
                    asked = (prepared.query or {}).get("name") or []
                    found = [{"identifier": "v1", "resourceKey": {"name": name, "resourceKindKey": "VirtualMachine",
                                                                  "adapterKindKey": "VMWARE"}}]
                    return 200, {"resourceList": found if any(x and x.lower() in name for x in asked) else []}, {}
                return await super().send(prepared)

        for q in (f"{name} CPU 사용률", f"{name} 패킷 드롭 있어?", f"{name} 상태"):
            with self.subTest(q=q):
                svc = S.lab_service(Named())
                out = S.run(svc.query(q))
                self.assertNotIn(self.ASK_AGAIN, said(out), out)
                self.assertTrue(svc.client.calls)                        # it went on to Operations
        svc = S.lab_service(Named())
        svc.client.KEYS = H.HeatClient.KEYS
        svc.client.keys = dict(H.HeatClient.KEYS)
        out = S.run(svc.query(f"{name} CPU 히트맵"))
        self.assertIn(f"{name} CPU 사용률 히트맵(heatmap) --", out.get("reply", ""), out)

    def test_the_judgement_agrees_with_the_reader_on_every_counted_shape(self):
        # 달력 밖 판정은 그 대목을 읽는 쪽에 그대로 물어 정한다 -- 두 곳이 어긋나면 예외가 돌아오거나(읽혔는데 안 걸림)
        # 멀쩡한 문장이 거절된다(안 읽히는데 걸림). 단위·앞말·뒷말의 모든 꼴에서 둘이 같아야 한다.
        # The judgement asks the reader about the phrase itself. Apart, an exception returns (read, not flagged) or a
        # fine sentence is refused (flagged, not read). They must agree on every unit, lead and tail.
        svc = S.lab_service()
        now = S.NOW
        for lead in ("", "지난 ", "최근", "last ", "past "):
            for unit in ("분", "시간", "일", "주", "개월", "달", "년", "주일", "분기", " minutes", " hours", " days", " weeks",
                         " months", " years"):
                for tail in ("", " 동안", "간", " 이상", " 넘게", " 이내", "째", " 내내", " 전", " 사이", " 뒤", " 알림"):
                    for count in ("7", "99999999", "9" * 40):
                        q = f"db-01 {lead}{count}{unit}{tail} CPU 사용률"
                        try:
                            span = svc._read_time_range(q, now)
                            negative = span is not None and span[0] < 0
                        except (OverflowError, ValueError):
                            negative = True
                        with self.subTest(q=q):
                            self.assertEqual(svc._off_calendar(q, now) is not None, negative)
                            got = svc._parse_time_range(q, now)             # never raises
                            self.assertTrue(got is None if negative else got == span)

    def test_the_boundary_is_1970(self):
        svc = S.lab_service()
        day = 86400000
        now = S.NOW                                                         # 2026-10-27: 20,753 days after 1970-01-01
        for q, days in (("지난 20000일 알림", 20000), ("지난 50년 알림", 50 * 365), ("지난 20753일 알림", 20753),
                        ("db-01 지난 56년 CPU 사용률", 56 * 365), ("지난 2964주 알림", 2964 * 7)):
            with self.subTest(q=q):
                self.assertIsNone(svc._off_calendar(q, now))
                self.assertEqual(svc._parse_time_range(q, now), (now - days * day, now))
        for q, quoted in (("지난 20754일 알림", "지난 20754일"), ("지난 20800일 알림", "지난 20800일"), ("지난 57년 알림", "지난 57년"),
                          ("지난 2965주 알림", "지난 2965주")):
            with self.subTest(q=q):
                self.assertEqual(svc._off_calendar(q, now), quoted)
                self.assertIsNone(svc._parse_time_range(q, now))
                self.assertLess(svc._read_time_range(q, now)[0], 0)        # what the wrapper keeps from the callers

    def test_a_calendar_year_with_a_period_word_is_a_year_not_a_count(self):
        # "2024년 동안" 은 읽는 쪽이 달력 연으로 읽는다 -- 2,024년 전이 아니다. / Read as the calendar year, not 2,024 years back.
        svc = S.lab_service()
        for q in ("2024년 동안 알림", "지난 2025년 알림", "db-01 2024년간 CPU 사용률"):
            with self.subTest(q=q):
                self.assertIsNone(svc._off_calendar(q, S.NOW))
                self.assertEqual(svc._parse_time_range(q, S.NOW), svc._read_time_range(q, S.NOW))

    def test_a_heatmap_with_such_a_period_keeps_its_own_period_chips(self):
        # 히트맵은 그리지 않는 기간에 기간 칩 셋으로 되묻는다(main) -- 문 앞에서 거절하면 그 칩이 없어진다(리뷰 712 F5).
        # The heatmap asks back with its three period chips (main); refused at the door, they were lost (review 712 F5).
        out = S.run(H.svc().query("db-01 지난 99999999일 CPU 히트맵"))
        self.assertEqual(out.get("error"), "period_not_offered", out)
        self.assertEqual(out["next"], ["db-01 CPU 히트맵 1주", "db-01 CPU 히트맵 2주", "db-01 CPU 히트맵 한 달"])
        self.assertIn("'지난 99999999일' 은(는) 그리지 않습니다", out["suggested_reply"])

    def test_long_but_real_periods_are_read_as_before(self):
        svc = S.lab_service()
        day = 86400000
        now = S.NOW
        for q, days in (("db-01 지난 7일 CPU 사용률 추이", 7), ("db-01 지난 365일 CPU 사용률 추이", 365),
                        ("db-01 지난 4000일 CPU 사용률 추이", 4000), ("지난 10년 알림", 3650)):
            with self.subTest(q=q):
                self.assertIsNone(svc._off_calendar(q))
                self.assertEqual(svc._parse_time_range(q, now), (now - days * day, now))
                self.assertEqual(svc._parse_time_range(q, now), svc._read_time_range(q, now))
        for q in ("db-01 CPU 사용률", "어제 알림", "지난달 알림 요약", "2026-10-01부터 2026-10-07까지 알림", "db-01 어제 15시부터 느려졌어"):
            with self.subTest(q=q):
                self.assertIsNone(svc._off_calendar(q))
                self.assertEqual(svc._parse_time_range(q, now), svc._read_time_range(q, now))
        out = S.run(svc.query("db-01 지난 4000일 CPU 사용률 추이"))
        self.assertEqual(out.get("error"), "no_data", out)                  # read and asked for, as on main
        self.assertIn("2015-11-14", out["suggested_reply"])


if __name__ == "__main__":
    unittest.main()
