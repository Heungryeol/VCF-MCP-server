"""#1195 T-18·T-20: "esx08이랑 esx09 빼고 알림" 이 바로 그 둘의 알림만 냈다 -- 빼라는 것의 반대다.

빼는 말 바로 앞의 이름 하나만 빼라는 것으로 읽어, 이름이 둘이면 둘 다 물은 대상이 됐다. 모델이 뺀 이름을 `name` 에 넣어도 같았다.
#1195 T-18 / T-20: asked to leave out a list of hosts, the answer was the alerts of those very hosts, since only the name
right before the word was read as left out. The same when the model put the name left out in `name`.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_alert_scope_447 as S  # noqa: E402
import test_period_words_1225 as P  # noqa: E402

LEAD = "'esx08·esx09' 을(를) 빼는 조건은 적용하지 않았습니다(exclusion not applied)"


def first(q, **kw):
    return S._ask(S.WideLabClient(), q, **kw)["reply"].splitlines()[0]


def cause(q, **kw):
    """The branch that adds how to fix the alerts (test_period_words_1225's lab has the alert definitions it needs)."""
    return next(x for x in P.TestWhoseAnswerItIs().ask(q, **kw) if isinstance(x, dict))["reply"].splitlines()[0]


class TestNamesToLeaveOutAreNotTheTarget(unittest.TestCase):
    def test_a_list_left_out_is_never_the_only_thing_answered(self):
        for q in ("esx08이랑 esx09 빼고 알림", "esx08, esx09 빼고 알림 보여줘", "esx08과 esx09 제외한 알림", "esx08·esx09 빼면 알림 몇 건이야",
                  "esx08이랑 esx09 외에 다른 알림 있어?", "alerts except esx08 and esx09"):
            for kw in ({}, {"name": "esx08"}):
                with self.subTest(q=q, **kw):
                    head = first(q, **kw)
                    self.assertTrue(head.startswith(LEAD), head)
                    self.assertIn("알람 7건", head)             # the lab's seven, not the three of the two hosts

    def test_the_branch_with_how_to_fix_them_reads_the_list_and_the_argument_too(self):
        for q in ("어제 esx08이랑 esx09 빼고 알림 원인", "어제 esx08이랑 esx09 빼고 알림 해결 방법"):
            for kw in ({}, {"name": "esx08"}):
                with self.subTest(q=q, **kw):
                    self.assertTrue(cause(q, **kw).startswith(LEAD), cause(q, **kw))
        for kw in ({}, {"name": "esx08"}):                    # T-20: "besides esx08" is not esx08 alone
            self.assertNotIn("대상(object) 'esx08'", cause("어제 esx08 외에도 알림 원인", **kw))

    def test_what_is_not_a_list_of_names_left_out_is_answered_as_before(self):
        # QA round 1: "24h 말고" and "vmnic0 제외" took esx08 out with them, and "외에도 esx09" lost one of the two asked for.
        for q in ("esx08 24h 말고 7d 알림", "esx08 vmnic0 제외 알림", "esx08 co-stop 빼고 알림", "esx08 외에 2대 알림", "esx08이랑 esx09 빼지 말고 알림",
                  "esx08 외에도 esx09 알림", "esx08 말고도 esx09 알림", "esx08 알림", "esx08과 esx09 알림"):
            with self.subTest(q=q):
                self.assertIn("대상(object) 'esx08", first(q))
        # An argument that is no name of the sentence, or a sentence that names another object too, is read as before.
        self.assertNotIn("빼는 조건은 적용하지", first("esx08 빼고 알림", name="esx10"))
        self.assertIn("대상(object) 'esx09'", first("esx08 말고 esx09 알림", name="esx08"))         # of esx09 alone since test_when_said_1195
        self.assertIn("대상(object) 'esx08·esx09'", cause("어제 esx08 외에도 esx09 알림 원인"))


if __name__ == "__main__":
    unittest.main()
