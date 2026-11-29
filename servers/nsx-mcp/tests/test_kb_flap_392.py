"""#392/#397: "BGP 세션이 계속 flap 해" went to the live BGP peer table ("4/4 ESTABLISHED, drops 0") (159, 2026-11-10).

#400 made it a new question instead of "계속" = continue; the symptom ladder of #403 (rung 5'') then did not know
"flap 해" as a verb that tells a symptom, so the NSX server answered with the table. The admin's list: flap, 플랩,
끊겨, 끊기, 다운 돼, 내려가. Like "났어" the new verbs count only with an English term in the sentence, and like
"너무 높아" not with a metric word, not with a word for now, and not as a question. "떨어져" is left out on
purpose ("성능이 떨어져" is Operations's). The vCenter and NSX copies of this file differ only in the package name (this is the NSX one).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from nsx_mcp.kb import _tells_a_symptom, wants_kb   # noqa: E402

SYMPTOMS = (
    "BGP 세션이 계속 flap 해",
    "BGP 세션이 flap 하네",
    "BGP 세션이 flap 해요",
    "BGP neighbor 가 계속 flapping 해",
    "BGP 세션이 플랩 해요",
    "BGP 세션이 flap 하고 있어",
    "uplink 가 끊겼어",
    "Tier-0 BGP 피어가 다운돼",
    "BGP 세션이 다운됐어",
    "LACP 링크가 계속 내려가",
    "vmnic 링크가 내려갔어",
)

# nothing here may become a document question: a named object of this environment, a record, a state now,
# a question, a metric, or a Korean-only sentence (no English term)
STILL_LIVE = (
    "esx08 BGP 세션이 flap 해",
    "BGP 세션 flap 이력 보여줘",
    "최근 flap 한 BGP 세션 알려줘",
    "BGP 세션이 지금 flap 해?",
    "BGP 세션이 현재 flap 해",
    "BGP 세션이 flap 해요?",
    "flap 해?",
    "끊긴 호스트 목록 보여줘",
    "vCenter 연결이 끊겨 있는지 보여줘",
    "CPU 사용률이 떨어져",
    "vSAN 성능이 떨어져",
    "vSAN 디스크가 떨어져",
)


class TestAFlapToldAsItStandsIsADocumentQuestion(unittest.TestCase):

    def test_the_symptom_verbs_tell_a_symptom_and_go_to_the_documents(self):
        for q in SYMPTOMS:
            with self.subTest(q=q):
                self.assertTrue(_tells_a_symptom(q))
                self.assertTrue(wants_kb(q))

    def test_the_sentences_that_ask_for_rows_a_state_or_a_metric_stay_live(self):
        for q in STILL_LIVE:
            with self.subTest(q=q):
                self.assertFalse(wants_kb(q))

    def test_the_verb_needs_an_english_term_to_tell_a_symptom(self):
        # a Korean-only "연결이 끊겨" is as often a question about the hosts that are disconnected now
        for q in ("연결이 끊겼어", "세션이 다운돼", "링크가 내려가"):
            with self.subTest(q=q):
                self.assertFalse(_tells_a_symptom(q))

    def test_the_older_symptom_endings_are_unchanged(self):
        for q in ("ESXi NTP 시간이 안 맞아", "VM 이 orphaned 로 보여", "Tools 업그레이드하다 Windows 가 BSOD 났어"):
            with self.subTest(q=q):
                self.assertTrue(wants_kb(q))
        self.assertFalse(wants_kb("데이터스토어 지연시간이 너무 높아"))


if __name__ == "__main__":
    unittest.main()
