"""#797 (159 11-24 00:42): 칩 "알림 보여줘" 에 모델이 앞 대화의 인프라 이름을 "ks-sdd09-mgr…" 로 틀려 `name` 에 붙였고, 답
첫 줄이 "대상 'ks-sdd09-mgr…' 알람 0건입니다" 로 진행 중 32건 옆에 나갔다 -- 알림이 32건인 인프라에 알림이 없다고 들린다.

158 에서 같은 인자는 객체 조회가 성공해 "'…' 이름의 객체 0개 -- 전체 알림" 이었다. "0건" 은 그 이름의 객체 조회가 실패했을 때의
경로다: _alert_scoped 가 `name` 인자의 조회 실패를 _alert_summary(name=…) 에 넘겼고(#447 관리자 1차 수정 2번, "전처럼
실패로 답한다" 고 믿었다), _alert_summary 는 이름 조회의 실패를 모른 채 그 이름으로 걸러 0건을 냈다. 조회 실패는 "없음" 도
"0건" 도 아니다(규칙 1) -- 문장 속 이름과 같이 첫 줄에 "이름 확인 실패" 를 적고 전체 알림을 보인다.

#797 (159, 2026-11-24 00:42): on the chip "알림 보여줘" the model put a misspelt infrastructure name from the talk before
("ks-sdd09-mgr…") into `name`, and the first line read "target '…' 0 alerts" beside 32 active. On 158 the same argument
looked up fine and answered "no such object -- all alerts"; "0" is the path of a failed lookup of that name, which
_alert_scoped handed to _alert_summary(name=…) believing it reports the failure -- it filtered by the name instead.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_alert_scope_447 as S  # noqa: E402

TYPO = "ks-sdd09-mgr.rainbow.lab"


class TestAFailedLookupOfTheNameArgumentIsNotZeroAlerts(unittest.TestCase):
    """`name` 인자의 객체 조회가 실패하면 "0건" 이 아니라 "이름 확인 실패" + 전체 알림.
    A failed object lookup of the `name` argument is "lookup failed" + all alerts, never "0 alerts"."""

    def test_a_name_whose_lookup_failed_is_said_on_the_first_line_and_all_alerts_follow(self):
        out = S._ask(S.WideLabClient(fail_name=TYPO), "알림 보여줘", name=TYPO)
        first = out["reply"].splitlines()[0]
        # 머리말이 첫 줄의 맨 앞이어야 한다 -- 모델은 첫 줄을 옮긴다. / The lead must open the first line: the model copies it.
        self.assertTrue(first.startswith(f"'{TYPO}' 이름 확인 실패(object lookup failed)"), first)
        self.assertIn("전체 알림(all objects, unfiltered)", first)
        self.assertNotIn("알람 0건", first)                                # 159 11-24: "대상 '…' 알람 0건입니다"
        self.assertIn("알람 7건", first)                                # WideLabClient 의 ACTIVE 7건 / its 7 active alerts
        self.assertIn("Host has lost redundant uplinks", out["reply"])  # the CRITICAL one is in the table

    def test_the_same_name_that_looks_up_fine_but_is_no_object_still_says_no_such_object(self):
        # 조회가 성공하고 객체가 없으면 전처럼 "객체 0개" -- 158 11-25 의 답. / A lookup that works and finds nothing: as before.
        out = S._ask(S.WideLabClient(), "알림 보여줘", name=TYPO)
        first = out["reply"].splitlines()[0]
        self.assertIn(f"'{TYPO}' 이름의 객체 0개(no such object in Operations)", first)
        self.assertNotIn("알람 0건", first)

    def test_a_confirmed_name_with_no_alert_is_still_zero(self):
        # 있는 객체의 0건은 그대로 0건이다(esx10 은 알림이 없다) -- 이 고침이 "0건" 을 통째로 없애는 것이 아니다.
        # A confirmed object with no alert is still 0 (esx10 has none): the fix does not remove "0" as such.
        out = S._ask(S.WideLabClient(), "알림 보여줘", name="esx10")
        self.assertIn("대상(object) 'esx10' 알람 0건입니다", out["reply"].splitlines()[0])

    def test_the_sentence_name_path_is_unchanged(self):
        # 문장 속 이름의 조회 실패는 전부터 첫 줄에 적었다(#447 F1) -- 인자와 같은 문장이 됐는지.
        # The sentence's failed name was already said on the first line (#447 F1): the argument now reads the same.
        out = S._ask(S.WideLabClient(fail_name=TYPO), f"{TYPO} 알림 보여줘")
        self.assertIn(f"'{TYPO}' 이름 확인 실패(object lookup failed)", out["reply"].splitlines()[0])


if __name__ == "__main__":
    unittest.main()
