"""#658 관리자 제안(11-20) -- B 담당 행 가운데 main 에서 아직 재현되는 것: O-08 · O-09 · O-10 · O-11 · O-28 · O-33 · O-34(남은 둘).

행마다 main 에서 받은 답을 재현하고, 이웃 문장이 그대로인지 함께 본다. 대역은 다른 시험의 것을 그대로 쓴다:
알림은 test_alert_vsan_note(159 의 ks-mgmt-cl01 모양), 히트맵은 test_metric_named_638 의 159 꼴 인벤토리 + test_heatmap 의 값.

The admin's proposal for #658 (11-20): the rows owned by B that main still reproduces. Each class reproduces what main
answered and holds the neighbouring sentences where they were; the stand-ins are the other test modules' own.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_admin_proposal_658
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import heatmap                           # noqa: E402
from product_mcp.tools import wire_len                    # noqa: E402
import test_alert_vsan_note as A                          # noqa: E402
import test_heatmap as H                                  # noqa: E402
import test_metric_named_638 as M                         # noqa: E402
import test_slowdown as S                                 # noqa: E402


def first(out):
    return (out.get("reply") or out.get("suggested_reply") or "").splitlines()[0]


class TestAFailedBracketedLookupNamesOnlyTheName(unittest.TestCase):
    """O-08 (R619-10): "지난 7일 vSAN Cluster(ks-mgmt-cl01) 알림 요약은?" 의 조회가 실패하면
    "'7일 vSAN Cluster(ks-mgmt-cl01)' 이름 확인 실패" -- 기간 낱말이 이름에 섞였다."""

    def test_period_and_severity_words_are_not_part_of_the_failed_name(self):
        for q in ("지난 7일 vSAN Cluster(ks-mgmt-cl01) 알림 요약은?", "최근 24h vSAN Cluster(ks-mgmt-cl01) 알림",
                  "critical vSAN Cluster(ks-mgmt-cl01) 알림"):
            with self.subTest(q=q):
                line = first(A._ask(q, client=A.LabClient(fail="ks-mgmt")))
                self.assertTrue(line.startswith("'vSAN Cluster(ks-mgmt-cl01)' 이름 확인 실패(object lookup failed)"), line)

    def test_a_lookup_that_works_is_as_before(self):
        out = A._ask("지난 7일 vSAN Cluster(ks-mgmt-cl01) 알림 요약은?", client=A.LabClient(fail="nothing-matches-this"))
        self.assertIn("대상(object) 'vSAN Cluster(ks-mgmt-cl01)' 알람 3건", first(out))


class TestAFailedLookupThatSaysAllAnswersAll(unittest.TestCase):
    """O-09 (R619-12): "DR Cluster(ks-mgmt-cl01) 알림" 의 조회가 실패하면 첫 줄이 "이름으로 거르지 못해 전체 알림" 이라 하고
    바로 뒤에 "이름에 'ks-mgmt-cl01' 포함된 클러스터 객체의 알람 4건" -- 걸러진 결과를 말했다."""

    def test_the_lead_and_the_count_say_one_thing(self):
        out = A._ask("DR Cluster(ks-mgmt-cl01) 알림", client=A.LabClient(fail="ks-mgmt"))
        line = first(out)
        self.assertTrue(line.startswith("'DR Cluster(ks-mgmt-cl01)' 이름 확인 실패"), line)
        self.assertIn("전체 알림(all objects, unfiltered)", line)
        self.assertNotIn("포함된", line)                         # no name / kind filter after "all"
        self.assertIn("알람 13건", line)                         # every active alert of the lab
        self.assertNotIn("Cluster(ks-mgmt-cl01)' 알람", line)

    def test_the_conditions_besides_the_name_still_apply(self):
        out = A._ask("지난 7일 DR Cluster(ks-mgmt-cl01) 알림 요약은?", client=A.LabClient(fail="ks-mgmt"))
        line = first(out)
        self.assertIn("전체 알림(all objects, unfiltered): ", line)
        self.assertIn("KST 알람 12건", line)                     # the 7-day window still holds (one alert began 30 days ago)


class _Paged(A.LabClient):
    """Operations 처럼 한 번에 1,000건까지만 준다. / Gives at most 1,000 alerts a call, as Operations does."""

    async def send(self, prepared):
        status, body, headers = await super().send(prepared)
        if prepared.method == "POST":
            body = {"alerts": body["alerts"][:1000]}
        return status, body, headers


class TestAFullPageDoesNotSettleTheVsanCount(unittest.TestCase):
    """O-10 (R619-3): 알림이 1,000건을 넘으면 vSAN 객체의 수가 읽은 것 안의 수인데 "알람이 2건 있습니다" 로 단정했다."""

    def test_the_count_is_said_to_be_a_floor_when_the_page_was_full(self):
        filler = [A._alert(f"Filler alert {i}", "WARNING", "h8") for i in range(998)]
        out = A._ask("ks-mgmt-cl01 알림 현황 알려줘", client=_Paged(alerts=A.ALERTS[:2] + filler + A.ALERTS[2:]))
        self.assertIn("에는 알람이 2건 이상(읽은 1,000건 기준) 있습니다", first(out))

    FULL = None     # set below: two of vs1's four alerts, then 998 of another object, then the rest (beyond the page)

    def test_the_targets_own_zero_is_not_asserted_off_a_full_page(self):
        # 리뷰 R806-3: 같은 쪽에서 센 대상 자신의 수는 그대로 단정했다 -- ks-wld-cl01 의 알림은 첫 쪽 밖에 있는데 "알람 0건입니다".
        out = A._ask("ks-wld-cl01 알림 보여줘", client=_Paged(alerts=self.FULL))
        line = first(out)
        self.assertNotRegex(line, r"(?<![\d,])0건")              # no bare zero ("1,000건" is the page)
        self.assertTrue(line.endswith("대상(object) 'ks-wld-cl01' 알람은 읽은 1,000건 안에 없습니다(알림이 1,000건 이상일 수 있어 전체는 확인 못 함)."), line)

    def test_zero_and_the_lower_bound_are_not_mixed_in_one_sentence(self):
        line = first(A._ask("ks-mgmt-cl01 알림 현황 알려줘", client=_Paged(alerts=self.FULL)))
        self.assertNotRegex(line, r"(?<![\d,])0건")              # no bare zero ("1,000건" is the page)
        self.assertIn("'ks-mgmt-cl01' 알람은 읽은 1,000건 안에는 없으나(알림이 1,000건 이상일 수 있어 전체는 확인 못 함), ", line)
        self.assertIn("에는 알람이 2건 이상(읽은 1,000건 기준) 있습니다", line)

    def test_a_count_off_a_full_page_is_said_to_be_within_what_was_read(self):
        for q, head in (("esx08 알림 보여줘", "대상(object) 'esx08' 알람 998건(진행 중 998건, 해소 0건)이 "),
                        ("호스트 알림 보여줘", "호스트(HostSystem) 객체의 알람 998건(진행 중 998건, 해소 0건)이 ")):
            for cap in (2800, 1000):
                with self.subTest(q=q, cap=cap):
                    out = A._ask(q, client=_Paged(alerts=self.FULL), cap=cap)
                    # #767 O-51: 괄호 하나, 까닭은 따로 한 문장("1,000건을 넘어" 는 정확히 1,000건이면 틀린 말이었다).
                    # One bracket, the reason a sentence of its own ("over 1,000" was wrong for exactly 1,000).
                    self.assertTrue(first(out).startswith(head + "읽은 1,000건 안에 있습니다 -- "), first(out))
                    self.assertIn(" 알림이 1,000건 이상일 수 있어 전체는 확인 못 함.", first(out))
                    self.assertLessEqual(wire_len(out), cap)

    def test_under_a_full_page_the_targets_count_is_as_before(self):
        self.assertEqual(first(A._ask("esx08 알림 보여줘", client=_Paged())),
                         "대상(object) 'esx08' 알람 2건(진행 중 2건, 해소 0건)이 있습니다 -- CRITICAL 1, WARNING 1. "
                         "CRITICAL 단계 1건을 표시합니다(showing level). WARNING 1건은 '나머지 보여줘' 로.")
        self.assertTrue(first(A._ask("ks-wld-cl01 알림 보여줘", client=_Paged())).startswith(
            "대상(object) 'ks-wld-cl01' 알람 1건(진행 중 1건, 해소 0건)이 있습니다 -- WARNING 1."))

    def test_under_a_full_page_the_sentence_is_the_one_confirmed_on_159(self):
        out = A._ask("ks-mgmt-cl01 알림 현황 알려줘", client=_Paged())
        self.assertEqual(first(out), "지금 진행 중(ACTIVE now) 대상(object) 'ks-mgmt-cl01' 알람은 0건이나, 이 클러스터의 vSAN 객체 "
                                     f"'{A.VSAN}' 에는 알람이 4건 있습니다(CRITICAL 2, WARNING 2 -- 따로 셉니다, counted separately).")


TestAFullPageDoesNotSettleTheVsanCount.FULL = (A.ALERTS[:2] + [A._alert(f"Filler alert {i}", "WARNING", "h8") for i in range(998)]
                                               + A.ALERTS[2:])


class TestTheRemarkDoesNotCostTheTargetsRows(unittest.TestCase):
    """O-11 (619-4): 상한 1,000 에서 긴 안내 줄이 대상 자신의 알림 표 행을 밀어냈다(13종 중 5종 -> 짧은 안내면 6종)."""

    MANY = [A._alert(f"Cluster check {i} has failed on the cluster", "WARNING", "c2") for i in range(12)] + A.ALERTS

    def ask(self, cap):
        out = A._ask("ks-wld-cl01 알림 보여줘", client=A.LabClient(alerts=self.MANY), cap=cap)
        return out, [ln for ln in out["reply"].splitlines() if ln.startswith("| Cluster check")]

    def test_a_tight_cap_takes_the_short_remark_and_keeps_a_row_more(self):
        out, rows = self.ask(1000)
        self.assertLessEqual(wire_len(out), 1000)
        self.assertEqual(len(rows), 6)                           # main: 5 under the long remark
        self.assertIn("vSAN 객체에 알람 3건 따로 있음.", first(out))
        self.assertEqual(out["next"][0], "vSAN Cluster(ks-wld-cl01) 알림 보여줘")   # the object's name is one press away

    def test_with_room_the_long_remark_stays(self):
        out, rows = self.ask(2800)
        self.assertEqual(len(rows), 12)
        self.assertIn("이 클러스터의 vSAN 객체 'vSAN Cluster(ks-wld-cl01)' 에는 알람이 따로 3건 있습니다", first(out))

    def test_over_the_narrow_cap_619s_decision_stands(self):
        # 1,200·1,500 은 main 과 같다: 긴 안내가 행보다 먼저(#619, test_alert_vsan_note 의 1,500 시험). / As main above 1,000.
        for cap in (1200, 1500):
            with self.subTest(cap=cap):
                out, _ = self.ask(cap)
                self.assertIn("이 클러스터의 vSAN 객체 'vSAN Cluster(ks-wld-cl01)' 에는 알람이 따로 3건 있습니다", first(out))


class TestAnEnglishHowToIsNotSentToTheTopSearchHit(unittest.TestCase):
    """O-28 (650b-4): 점수 기준 0 에서 "how do I configure ntp servers are not reachable threshold" 가 stats/dt/query 를 불렀다."""

    def test_no_call_with_the_floor_off(self):
        client = M.MetricLab()
        svc = S.lab_service(client)
        svc.config.min_search_score = 0
        out = S.run(svc.query("how do I configure ntp servers are not reachable threshold"))
        self.assertEqual(out.get("error"), "no_match", out)
        self.assertEqual(client.calls, [])

    def test_the_opening_alone_decides(self):
        rx = S.lab_service(M.MetricLab())._HOW_DO_I
        for q in ("how do I configure ntp", "How to set alert threshold", "how can we tune it", "  how should I read this"):
            self.assertTrue(rx.match(q), q)
        for q in ("show how many hosts", "esx08 how do I", "howto01 CPU 사용률", "how many alerts"):
            self.assertFalse(rx.match(q), q)


class _HeatLab(M.MetricLab):
    KEYS = H.HeatClient.KEYS


class _EmptyLab(M.MetricLab):
    KEYS = {}


def heat(q, cap=2800, lab=_HeatLab):
    svc = S.lab_service(lab())
    svc.config.max_response_chars = cap
    return S.run(svc.query(q))


class TestTheHeadOnlyRungKeepsTheCap(unittest.TestCase):
    """O-33 (R693-1): 상한 700 에서 히트맵의 끝 단("머리줄만")이 상한을 넘었다(706·709) -- 그 단은 상한을 다시 재지 않았다."""

    def test_the_last_rung_fits(self):
        for q in ("ks-mgmt-cl01 호스트 CPU 히트맵", "ks-mgmt-cl01 VM CPU 히트맵", "esx08 호스트 CPU 히트맵 한 달"):
            with self.subTest(q=q):
                out = heat(q, 700)
                self.assertLessEqual(wire_len(out), 700)
                self.assertIn("가장 높은 칸", out["reply"])         # the peak stays in the head
                self.assertIn("head only", out["used"]["heatmap_mode"])
                self.assertTrue(out.get("next"), out)               # chips go only as far as needed

    def test_the_neighbours_that_fitted_are_byte_for_byte_as_before(self):
        # main 의 값: 693 · 666 · 655 -- 줄이지 않은 답이다. / main's sizes; untouched answers.
        for q, size in (("ks-mgmt-cl01 CPU 히트맵 한 달", 693), ("esx08 CPU 히트맵", 666), ("ks-mgmt-cl01 메모리 히트맵", 655)):
            with self.subTest(q=q):
                out = heat(q, 700)
                self.assertEqual(wire_len(out), size)
                self.assertEqual(out["used"]["heatmap_mode"], "table -> head only (over cap)")


class TestRunTogetherHeatmapWords(unittest.TestCase):
    """O-34 (R693-4): "ks-mgmt-cl01 CPU히트맵"·"ks-mgmt-cl01CPU히트맵" 이 metric_unknown 으로 되물었다(\\b 가 한글을 낱말 글자로 침)."""

    def test_the_metric_is_read_and_the_heatmap_drawn(self):
        for q, name in (("ks-mgmt-cl01 CPU히트맵", "ks-mgmt-cl01"), ("ks-mgmt-cl01CPU히트맵", "ks-mgmt-cl01"),
                        ("esx08CPU히트맵", "esx08.rainbow.lab"), ("esx08 메모리히트맵", "esx08.rainbow.lab")):
            with self.subTest(q=q):
                out = heat(q)
                self.assertNotEqual(out.get("error"), "metric_unknown", out)
                self.assertTrue(first(out).startswith(f"{name} "), first(out))
                self.assertIn("히트맵(heatmap) --", first(out))

    def test_words_that_only_hold_the_letters_are_not_metrics(self):
        for q in ("vcpu-01 히트맵", "app2cpu-01 히트맵", "db-01 히트맵"):
            with self.subTest(q=q):
                self.assertIsNone(heatmap.metric_of(heatmap.unglue(q)), q)
        self.assertEqual(heatmap.unglue("app2cpu-01 히트맵"), "app2cpu-01 히트맵")
        self.assertEqual(heatmap.metric_of("db-01 CPU 히트맵"), "cpu")
        self.assertEqual(heatmap.metric_of("db-01 mem 히트맵"), "mem")


class TestAGluedMetricWordIsReadByAnAllowList(unittest.TestCase):
    """리뷰 R806-1: 붙여 쓴 "CPU<한글>" 을 모두 CPU 로 읽었더니 "esx08 CPU온도 히트맵" 이 묻지 않은 CPU **사용률** 히트맵이 됐다.
    main 은 어떤 지표인지 되물었다(metric_unknown). 붙여 쓴 꼴은 히트맵·사용률 낱말이 바로 뒤일 때만 사용률이다."""

    def test_another_metric_glued_to_cpu_is_asked_back_as_on_main(self):
        for word in ("온도", "전력", "클럭", "지연", "코스탑", "대기", "코어"):
            with self.subTest(word=word):
                out = heat(f"esx08 CPU{word} 히트맵")
                self.assertEqual(out.get("error"), "metric_unknown", out)
                self.assertTrue(out["suggested_reply"].startswith("esx08 의 어떤 지표 히트맵인가요?"), out["suggested_reply"])
                self.assertIsNone(heatmap.metric_of(f"esx08 CPU{word} 히트맵"))

    def test_the_allowed_glued_forms_draw_usage(self):
        for q, label in (("esx08 CPU히트맵", "CPU"), ("esx08 CPU사용률 히트맵", "CPU"), ("esx08 CPU사용량 히트맵", "CPU"),
                         ("esx08 CPUusage heatmap", "CPU"), ("ks-mgmt-cl01CPU히트맵", "CPU"), ("esx08 mem히트맵", "메모리"),
                         ("esx08 RAM사용률 히트맵", "메모리")):
            with self.subTest(q=q):
                out = heat(q)
                self.assertIsNone(out.get("error"), out)
                self.assertIn(f"{label} 사용률 히트맵(heatmap) --", first(out))

    def test_a_glued_metric_this_heatmap_does_not_draw_is_still_said_so(self):
        for word in ("레디", "경합", "수요", "대기시간"):
            with self.subTest(word=word):
                out = heat(f"esx08 CPU{word} 히트맵")
                self.assertEqual(out.get("error"), "metric_not_offered", out)
                self.assertIn(f"'{word}' 지표의 히트맵은 그리지 않습니다", out["suggested_reply"])

    def test_another_word_between_cpu_and_usage_is_not_usage(self):
        self.assertEqual(heat("esx08 CPU온도 사용률 히트맵").get("error"), "metric_unknown")
        self.assertIsNone(heat("esx08 CPU 사용률 히트맵").get("error"))


class TestNoDataOnAKindTheHeatmapIsNotFor(unittest.TestCase):
    """O-34 (R693-5): 데이터스토어의 "CPU 히트맵" 이 "읽지 못했습니다" 뿐이라 지표가 없는 종류인지 수집이 끊긴 것인지 가를 수 없었다."""

    def test_the_kind_is_said_beside_the_zero(self):
        out = heat("esx08-local-ds CPU 히트맵", lab=_EmptyLab)
        self.assertEqual(out.get("error"), "no_data")
        self.assertIn("데이터를 Operations 에서 읽지 못했습니다 -- 데이터스토어 종류에는 이 지표가 없을 수 있습니다", out["suggested_reply"])

    def test_a_host_without_values_is_as_before(self):
        out = heat("esx08 CPU 히트맵", lab=_EmptyLab)
        self.assertEqual(out["suggested_reply"], "esx08.rainbow.lab 의 CPU 사용률 지난 2주 데이터를 Operations 에서 읽지 못했습니다.")


if __name__ == "__main__":
    unittest.main()
