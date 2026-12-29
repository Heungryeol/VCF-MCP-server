"""#1195 T-20: "esx08 빼고 esx09 알림" 은 둘 다의 알림, "ks-mgmt-cl01에서 esx08 빼고 알림" 은 바로 그 esx08 의 알림만이었다(정반대).
The alerts of the very host to leave out were given."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_alert_scope_447 as S  # noqa: E402
import test_period_words_1225 as P  # noqa: E402


def lead(names):
    return f"'{names}' 을(를) 빼는 조건은 적용하지 않았습니다(exclusion not applied) -- "


def first(q, **kw):
    return S._ask(S.WideLabClient(), q, **kw)["reply"].splitlines()[0]


class TestLeftOutBesideAnother(unittest.TestCase):
    def test_the_one_kept_is_the_only_one(self):
        for q in ("esx08 빼고 esx09 알림", "esx08 제외하고 esx09 알림", "esx08을 빼고 esx09만 알림 보여줘"):
            for kw in ({}, {"name": "esx08"}, {"name": "esx09"}):
                self.assertTrue(first(q, **kw).startswith("대상(object) 'esx09' 알람 1건"), (q, kw, first(q, **kw)))
        self.assertTrue(first("esx08 빼고 esx09랑 esx10 알림").startswith("대상(object) 'esx09·esx10' "))

    def test_of_a_scope_it_is_said_that_nothing_was_left_out(self):
        for q in ("esx09에서 esx08 빼고 알림", "esx09 호스트에서 esx08 제외하고 알림", "esx08 빼고 esx09에서 난 알림"):
            for kw in ({}, {"name": "esx08"}, {"name": "esx09"}):
                self.assertTrue(first(q, **kw).startswith(lead("esx08")), (q, kw, first(q, **kw)))
                self.assertIn("대상(object) 'esx09' 알람 1건", first(q, **kw))
        for q in ("ks-mgmt-cl01에서 esx08 빼고 알림", "esx08 빼고 ks-mgmt-cl01 알림", "esx08 말고 ks-mgmt-cl01 알림"):         # no such object in this lab: all alerts, esx08's among them
            self.assertTrue(first(q).startswith(lead("esx08") + "'ks-mgmt-cl01' 이름의 객체 0개"), first(q))
            self.assertIn("알람 7건", first(q))
        self.assertTrue(first("ks-mgmt-cl01에서 esx08이랑 esx09 빼고 알림").startswith(lead("esx08·esx09")))

    def test_a_lookup_that_failed_still_says_so(self):
        for q in ("esx08 빼고 esx09 알림", "esx08 말고 esx09 알림", "esx09에서 esx08 빼고 알림"):
            head = S._ask(S.WideLabClient(fail_name="esx09"), q)["reply"].splitlines()[0]
            self.assertTrue(head.startswith(lead("esx08") + "'esx09' 이름 확인 실패(object lookup failed)"), (q, head))

    def test_the_licence_is_said_too(self):
        for kw in ({}, {"name": "esx09"}):
            self.assertTrue(first("esx09 빼고 라이선스 알림", **kw).startswith(lead("esx09") + "라이선스로도 거르지 않음(license filter not applied) -- 알람 7건"))
        said = next(x for x in P.TestWhoseAnswerItIs().ask("esx09 빼고 라이선스 알림") if isinstance(x, dict))["reply"]
        self.assertIn("'esx09' 을(를) 빼지 않음(exclusion not applied)", said)

    def test_the_cap_holds(self):
        for q in ("ks-mgmt-cl01에서 esx08 빼고 알림", "esx08 빼고 ks-mgmt-cl01 알림", "esx09 빼고 라이선스 알림"):
            for budget in (700, 1500):
                self.assertLessEqual(len(S._ask(S.WideLabClient(), q, budget=budget)["reply"]), budget, (q, budget))

    def test_the_neighbours_are_as_before(self):
        for q in ("esx08 빼고 esx09도 알림", "esx08 외에도 esx09 알림", "esx08 제외 없이 esx09 알림", "esx08이랑 esx09 중 esx08 빼고 알림", "esx08 esx09 빼고 알림"):
            self.assertTrue(first(q).startswith("대상(object) 'esx08·esx09' 알람 3건"), (q, first(q)))
        self.assertTrue(first("esx09에서 esx08 빼지 말고 알림").startswith("대상(object) 'esx09·esx08' 알람 3건"))
        self.assertTrue(first("esx08 빼고 알림").startswith(lead("esx08") + "알람 7건"))


if __name__ == "__main__":
    unittest.main()
