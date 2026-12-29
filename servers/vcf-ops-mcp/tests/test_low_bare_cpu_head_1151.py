"""#1151 병합 뒤 158 확인(B, 12-22): 클러스터·호스트 머리가 붙은 맨 "CPU 낮은" 은 되묻기도 순위도 아니고 카탈로그로 갔다 --
"ks-mgmt-cl01 클러스터에서 CPU 낮은 VM 5개 있어?" 가 "클러스터 1개의 CPU Demand (MHz)입니다.", "esx08 호스트에서 CPU 낮은 VM 5개 있어?" 가
"호스트 4개의 CPU CPU (MHz)입니다." VM 을 물었는데 머리 객체의 속성이 답이다(규칙 1). _low_canonical 은 문장 전체 꼴만 고쳐 읽으므로
머리가 붙은 문장은 _LOW_SAID(#963 되묻기)가 맨 CPU 와 과거형도 알아야 한다.

After #1151 a cluster or host head before a bare "CPU 낮은" reached neither the ask-back nor the ranking: the catalogue answered with
the head object's attribute. _low_canonical handles whole-sentence matches only, so _LOW_SAID (the #963 ask-back) learns the bare
CPU and its past form (the usage past forms, "사용률 낮았던", take yet another route and stay out of this change)."""
import unittest

import test_scope_trend as T

ASKED_BACK = "낮은 쪽을 물으신"


class TestAHeadedBareCpuLowSideIsAskedBackNotTheCatalogue(unittest.TestCase):

    def test_the_158_sentences(self):
        for q in ("ks-mgmt-cl01 클러스터에서 CPU 낮은 VM 5개 있어?", "ks-mgmt-cl01 클러스터에서 CPU 낮은 VM 5개",
                  "ks-mgmt-cl01 클러스터에서 CPU 낮은 VM 있어?", "esx08 호스트에서 CPU 낮은 VM 5개 있어?",
                  "ks-mgmt-cl01 클러스터에서 CPU 낮았던 VM 5개", "esx08 에서 cpu 가 낮은 vm 3대 있나요?"):
            with self.subTest(sentence=q):
                out = T.ask(T.service(T.Lab()), q)
                self.assertEqual(out.get("error"), "no_match", q)
                self.assertIn(ASKED_BACK, str(out.get("suggested_reply") or ""), q)
                self.assertFalse(out.get("reply"), q)
                self.assertNotIn("attributes", out.get("used") or {}, q)      # not the catalogue

    def test_the_whole_sentence_shape_still_ranks(self):
        # The sentences _low_canonical reads keep the ascending ranking (#1151): nothing here asks them back.
        for q in ("CPU 낮은 VM 5개", "CPU 낮은 VM 5개 있어?", "어제 CPU 낮았던 VM", "CPU 낮은 VM 있어?"):
            with self.subTest(sentence=q):
                out = T.ask(T.service(T.Lab()), q)
                self.assertNotIn(ASKED_BACK, str(out.get("suggested_reply") or ""), q)
                self.assertNotEqual(out.get("error"), "no_match", q)

    def test_other_sentences_with_the_words_keep_their_routes(self):
        svc = T.service(T.Lab())
        # a comparison of two periods, a threshold, a reason: the low word only qualifies (as for "CPU 사용률 낮은")
        for q in ("지난주 대비 이번 주 CPU 낮은 호스트", "CPU 낮은 VM 5개 중 메모리 많이 쓰는 VM", "esx08 CPU 낮은 이유",
                  "vcpu 낮은 VM 5개"):
            with self.subTest(sentence=q):
                self.assertFalse(svc._low_side_unread(q), q)
