"""159, 2026-11-15: "NSX 알람 원인 알려줘" opened KB 345792, a core-dump alarm this environment does not have,
while the alarm table (which adds each alarm's own words for a cause question) was one rung away.
"원인" is a document word; a sentence of only NSX, alarm and cause words is this environment's alarms."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from vcenter_mcp.kb import asks_nsx_alarm_cause, wants_kb       # noqa: E402

LIVE = (
    "NSX 알람 원인 알려줘",
    "NSX 알람 원인",
    "NSX 알람 원인이 뭐야?",
    "NSX 알람 왜 발생했어",
    "NSX 알람 이유 알려줘",
    "nsx alarm cause",
    "NSX 알람들 원인 좀 알려줘",
    # The asking verb is any of the usual ones, and "NSX 에서" is the same sentence (#764 K-47, R652-2): main sent these to KB 345792.
    "NSX 알람 원인 말해주세요",
    "NSX 알람 원인 확인해줘",
    "NSX 알람 원인 정리해줘",
    "NSX 알람 원인 보여줘",
    "NSX 에서 발생한 알람 원인 알려줘",
)
DOCUMENT = (
    "Password Expiration Approaching 원인 알려줘",          # an alarm is named: the article's
    "NSX 알람 원인 문서 보여줘",                              # a document is asked for
    "NSX 알람 해결 방법",
    "NSX 알람 원인과 해결 방법 알려줘",
    "NSX Manager 알람 원인 알려줘",                            # a node is named
    "KB 345792 원인 알려줘",
    "알람 원인 요약해줘",                                      # no NSX in the sentence
    "NSX 알람 원인 요약해줘",
    "NSX 알람 원인 확인 방법",                                  # how to check: the article's
    "NSX 알람 원인 설명해줘",
)


class TestAlarmCauseIsTheAlarmTable(unittest.TestCase):

    def test_a_sentence_of_only_nsx_alarm_and_cause_is_live(self):
        for text in LIVE:
            self.assertTrue(asks_nsx_alarm_cause(text), text)
            self.assertFalse(wants_kb(text), text)

    def test_a_named_alarm_node_or_document_is_not(self):
        for text in DOCUMENT:
            self.assertFalse(asks_nsx_alarm_cause(text), text)

    def test_the_document_questions_still_go_to_the_documents(self):
        for text in ("Password Expiration Approaching 원인 알려줘", "NSX 알람 원인 문서 보여줘",
                     "NSX 알람 해결 방법", "NSX 알람 원인과 해결 방법 알려줘", "KB 345792 원인 알려줘"):
            self.assertTrue(wants_kb(text), text)

    def test_no_cause_word_no_change(self):
        for text in ("NSX 알람 알려줘", "NSX 알람 보여줘", "NSX 알람"):
            self.assertFalse(asks_nsx_alarm_cause(text), text)


if __name__ == "__main__":
    unittest.main()
