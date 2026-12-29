"""#943 6번 (B, 158 스위프 12-07): "ks-mgmt-cl01 vMotion 횟수 지난 주 대비" 가 기간 비교 표(데이터스토어 사용량·호스트 CPU·알람 건수)로
나갔고 vMotion 횟수는 없었다. 그 표는 vMotion 을 세지 않는다 -- 거절하고 날짜별 vMotion 추이를 권한다. 표가 세는 것(CPU·용량·알림 …)을
같이 말한 문장은 그 비교로 본다(main 그대로).

#943 item 6: the period comparison table counts no vMotions, so a vMotion comparison is refused with the vMotion trend
offered; a sentence also naming what the table counts stays as on main.
"""
import unittest

import test_scope_trend as T
from product_mcp import vmotion


def ask(q):
    return T.ask(T.service(T.Lab()), q)


class TestAVmotionComparisonIsNotThePeriodTable(unittest.TestCase):
    def test_the_vmotion_comparison_is_refused_with_the_trend_offered(self):
        out = ask("ks-mgmt-cl01 vMotion 횟수 지난 주 대비")
        self.assertEqual(out.get("error"), "no_match")
        self.assertIn("vMotion 횟수를 세지 않아", out["suggested_reply"])
        self.assertEqual(out.get("next"), ["ks-mgmt-cl01 vMotion 지난 14일 추이", "ks-mgmt-cl01 vMotion 횟수 지난주"])
        for chip in out["next"]:
            self.assertTrue(vmotion.asks(chip), chip)          # each chip is taken by the vMotion route

    def test_without_a_name_the_offer_names_the_shape(self):
        for q in ("vMotion 횟수 지난달 대비", "브이모션 횟수 지난달 대비 어때"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertIn("'<클러스터 이름> vMotion 지난 14일 추이'", out["suggested_reply"])
                self.assertNotIn("next", out)

    def test_a_bare_vmotion_comparison_is_refused_too(self):
        out = ask("ks-mgmt-cl01 vMotion 지난주 대비")
        self.assertIn("vMotion 횟수를 세지 않아", out["suggested_reply"])

    def test_comparison_predicates_and_words_are_refused_too(self):
        # R980b P2·P3-2: "대비 늘었어?"·"줄었어"·"증가"·"차이"·"몇 번 더 했어"·"랑 비교하면", "와 비교해줘"·"compared with"·"vs."·"전월 대비".
        for q in ("ks-mgmt-cl01 vMotion 지난주 대비 늘었어?", "ks-mgmt-cl01 vMotion 지난주 대비 줄었어?",
                  "ks-mgmt-cl01 vMotion 지난주 대비 증가했어?", "ks-mgmt-cl01 vMotion 지난주 대비 차이",
                  "ks-mgmt-cl01 vMotion 횟수 지난주랑 비교하면?", "ks-mgmt-cl01 vMotion 지난주 대비 몇 번 더 했어",
                  "ks-mgmt-cl01 vMotion 지난주 대비 너무 많아졌어", "ks-mgmt-cl01 vMotion 지난주와 비교해줘",
                  "ks-mgmt-cl01 vMotion count compared with last week", "ks-mgmt-cl01 vMotion count vs. last week",
                  "ks-mgmt-cl01 vMotion 횟수 지난달 비교", "vMotion 지난주 대비 결과 알려줘",
                  "ks-mgmt-cl01 vMotion 오늘은 어제 대비", "ks-datastore01 vMotion 지난주 대비", "ks-mgmt-cl01 vMotion 지난주랑 이번주 비교"):
            with self.subTest(q=q):
                self.assertIn("vMotion 횟수를 세지 않아", ask(q).get("suggested_reply") or "")

    def test_two_names_offer_no_chip(self):
        # R980 P3-1: 이름이 둘이면 어느 것인지 모른다 -- 첫 이름("W49")을 칩에 싣지 않는다. / No chip for two names.
        for q in ("W49 ks-mgmt-cl01 vMotion 횟수 지난주 대비", "ks-mgmt-cl01 ks-mgmt-cl01 ks-prod-cl02 vMotion 지난주 대비"):
            with self.subTest(q=q):
                self.assertNotIn("next", ask(q))
        # 같은 이름을 두 번 말한 것은 하나다. / The same name said twice is one.
        self.assertEqual(ask("ks-mgmt-cl01 ks-mgmt-cl01 vMotion 지난주 대비").get("next", [""])[0], "ks-mgmt-cl01 vMotion 지난 14일 추이")

    def test_what_the_table_counts_keeps_the_comparison(self):
        # R980 P2-1·2: 허용 목록 밖 낱말(부정·경고·사용률·부하·이슈·IOPS …)이 있으면 main 의 비교 표 그대로.
        # Any word outside the allow-list keeps main's table (negation, 경고, 사용률, 부하, 이슈, IOPS …).
        for q in ("vmotion 지난주 대비 CPU 비교", "지난주 대비 용량 성능 비교", "vMotion 말고 지난주 대비 전체 비교",
                  "vMotion 제외하고 지난달 대비 비교", "vMotion 지난달 대비 경고 비교", "vMotion 지난주 대비 사용률 비교",
                  "DRS vMotion 지난주 대비 부하 비교", "vMotion 지난주 대비 이슈 비교", "vMotion 지난주 대비 IOPS 비교",
                  "지난주 대비 비교 그리고 vMotion 몇 번", "vMotion 지난주 대비 vSAN 비교"):
            with self.subTest(q=q):
                self.assertIn("비교 결과입니다", ask(q).get("reply") or "")


if __name__ == "__main__":
    unittest.main()
