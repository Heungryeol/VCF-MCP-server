"""#204, the fifth kind: "<feature> 기능 설명해줘" is a document question -- and "<thing> 설명해줘" is not.

"vSAN ESA 압축 기능에 대해서 설명해줘" (#301's original sentence) went to the live route and came back
"문서를 찾을 수 없습니다": no rung of wants_kb() read it as a question about a product's behaviour.

The fix is one narrow alternative in _CONCEPT (rung 6): 기능 right before 설명. The fixtures below are
the point of this file, not the alternative. The tempting fix is a bare "설명해", and it passes the
218-question routing baseline with diff 0 -- because no sentence in that baseline says "설명해" about an
object of this environment. These do, and they are live questions about *this* environment:

    데이터스토어 사용률 설명해줘      VM 목록 설명해줘      지금 걸린 알람 설명해줘

So a baseline diff of 0 is not evidence that a rung change is safe; a sentence missing from the
baseline is invisible to it. The last class pins the broad pattern's failure so that whoever tries it
sees these three flip, not a green run.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_explain_feature
"""
from __future__ import annotations

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import kb   # noqa: E402
from vcenter_mcp.kb import wants_kb   # noqa: E402

# The three admin found (A's review of #204, 2026-11-05): a broad 설명해 flips each to the documents.
MUST_STAY_LIVE = (
    "데이터스토어 사용률 설명해줘",
    "VM 목록 설명해줘",
    "지금 걸린 알람 설명해줘",
)
# Same shape, other objects -- an object of this environment followed by "설명해줘" is a live question.
ALSO_LIVE = (
    "호스트 목록 설명해줘",
    "클러스터 CPU 사용률 설명해줘",
    "esx09 상태 설명해줘",
    "스냅샷 많은 VM 설명해줘",
    "용량 부족한 데이터스토어 설명해줘",
    "지금 켜진 VM 설명해줘",
    "알람 현황 설명해줘",
    "VM 기능 목록 설명해줘",     # 기능 is not right before 설명: a list of VMs, not a feature
    # The six admin kept live in his run of the narrow pattern (#204).
    "esx11 상태 설명해줘",
    "클러스터 구성 설명해줘",
    "esx09 디스크 사용량 설명해줘",
)
MUST_BE_DOCUMENT = (
    "VCF 9.1 vSAN ESA 데이터 축소 기능 설명해줘",
    "vSAN ESA 데이터 축소 기능 설명해줘",
    "vSAN ESA 압축 기능에 대해서 설명해줘",   # #301's original sentence
    "vSAN ESA 압축 기능에 대해 설명해줘",
    "vSAN ESA 압축 기능 설명해줘",
    "DRS 기능을 설명해줘",
    "HA 기능은 설명해줘",
    "vSAN 기능이 설명된 문서",
    # The four admin ran against the 218-question baseline (#204, 11-05 19:47 KST).
    "vSAN ESA 중복제거 기능 설명해줘",
    "NSX 분산 방화벽 기능을 설명해줘",
)


class TestAFeatureNamedThenExplainedIsADocument(unittest.TestCase):
    def test_the_sentences_that_came_back_document_not_found(self):
        for s in MUST_BE_DOCUMENT:
            with self.subTest(s=s):
                self.assertTrue(wants_kb(s), s)

    def test_an_object_of_this_environment_is_still_not_a_feature(self):
        """esx09 is a thing of this environment (_names_a_thing): rung 6 does not take it."""
        self.assertFalse(wants_kb("esx09 기능 설명해줘"))


class TestExplainingAnObjectOfThisEnvironmentStaysLive(unittest.TestCase):
    """The core of the PR. These were live before and must be after."""

    def test_the_three_a_broad_pattern_would_take(self):
        for s in MUST_STAY_LIVE:
            with self.subTest(s=s):
                self.assertFalse(wants_kb(s), f"{s} now wants the documents")

    def test_the_same_shape_with_other_objects(self):
        for s in ALSO_LIVE:
            with self.subTest(s=s):
                self.assertFalse(wants_kb(s), f"{s} now wants the documents")

    def test_the_pattern_itself_never_matches_a_bare_explain(self):
        for s in MUST_STAY_LIVE + ALSO_LIVE:
            with self.subTest(s=s):
                self.assertIsNone(kb._CONCEPT.search(s), s)


class TestWhatDidNotMove(unittest.TestCase):
    def test_the_neighbours_named_in_the_review(self):
        self.assertTrue(wants_kb("vCenter 인증서 교체 방법"))
        self.assertTrue(wants_kb("문서 보여줘"))
        self.assertTrue(wants_kb("인증서 교체하는 방법"))
        self.assertFalse(wants_kb("VM 목록 보여줘"))

    def test_without_the_word_feature_it_is_not_taken(self):
        """Known gap, kept narrow on purpose: "<x>에 대해서 설명해줘" with no 기능 is not claimed here.
        Claiming it is the broad pattern's job and the broad pattern is the one that breaks three
        live sentences. If this ever needs to be True, it needs its own rung and its own fixtures."""
        self.assertFalse(wants_kb("vSAN ESA 데이터 축소에 대해서 설명해줘"))


class TestTheFixturesBiteAgainstABroadPattern(unittest.TestCase):
    """Put the tempting pattern in and show these fixtures fail, while the sentences the 218-question
    baseline holds -- here, the ones from _CONCEPT's own neighbours -- do not."""

    def setUp(self):
        self._saved = kb._CONCEPT
        kb._CONCEPT = re.compile(self._saved.pattern + r"|설명해", re.I)

    def tearDown(self):
        kb._CONCEPT = self._saved

    def test_a_bare_explain_takes_all_three(self):
        flipped = [s for s in MUST_STAY_LIVE if wants_kb(s)]
        self.assertEqual(flipped, list(MUST_STAY_LIVE),
                         "the broad pattern no longer flips them -- re-read this file before relying on it")


if __name__ == "__main__":
    unittest.main()
