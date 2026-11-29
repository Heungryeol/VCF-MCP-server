"""#301's side issue: asking how to turn something OFF must not also ask for the pages about turning it ON.

159 11-05, "vSAN ESA cluster 에서 중복제거를 비활성화 하는 방법" (admin, #301): the page that answers is
"Disable Deduplication and Compression on vSAN Cluster" and it ranked third, 33 points behind two
"Enable Global Deduplication ..." pages. Found by printing what the sentence was expanded to:

    expand_kb_terms("중복제거를 비활성화 하는 방법")
        -> disable deactivate disabling   AND   enable activate activation enabling activating

expand_kb_terms() matches glossary words as substrings, "longest first" -- but it never took the
characters the longer word had matched, so "활성화" (enable) fired inside "비활성화" (disable) and every
"Enable ..." page scored on a word the person had asked NOT to do. Same for 커미션 inside 디커미션.

What this fixes is that, and only that. It does not make Disable first for the exact sentence on
the synthetic corpus below: a typed "vSAN ESA cluster" is a phrase the Enable and Pause titles hold
and the Disable title ("... on vSAN Cluster") does not, and the phrase boost (x1.5) beats the action
boost (x1.35). That is pinned in the last test so the day someone changes the phrase boost they see
this. The real corpus decides how far the expansion alone gets; admin runs it.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_disable_is_not_enable
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import kb as K   # noqa: E402
from vcenter_mcp.kb import KnowledgeBase, expand_kb_terms   # noqa: E402

ENABLE = {"enable", "activate", "activation", "enabling", "activating"}
DISABLE = {"disable", "deactivate", "disabling"}


class TestAWordThatContainsItsOppositeDoesNotFireIt(unittest.TestCase):

    def test_disable_is_not_also_enable(self):
        got = set(expand_kb_terms("중복제거를 비활성화 하는 방법"))
        self.assertTrue(DISABLE <= got, got)
        self.assertFalse(ENABLE & got, f"비활성화 asked for the Enable pages too: {ENABLE & got}")

    def test_enable_still_is_enable_and_only_enable(self):
        got = set(expand_kb_terms("중복제거를 활성화 하는 방법"))
        self.assertTrue(ENABLE <= got, got)
        self.assertFalse(DISABLE & got, got)

    def test_a_sentence_that_names_both_gets_both(self):
        got = set(expand_kb_terms("기능을 활성화 하거나 비활성화 하는 방법"))
        self.assertTrue(ENABLE <= got and DISABLE <= got, got)

    def test_decommission_is_not_also_commission(self):
        got = set(expand_kb_terms("호스트 디커미션 방법"))
        self.assertIn("decommission", got)
        self.assertNotIn("commission", got)
        self.assertIn("commission", set(expand_kb_terms("호스트 커미션 방법")))
        both = set(expand_kb_terms("호스트 커미션과 디커미션"))
        self.assertTrue({"commission", "decommission"} <= both, both)

    def test_the_list_is_two_pairs_and_stays_that_way_until_someone_measures(self):
        """The other 64 glossary words that sit inside a longer one (로그인 holds 로그, 재시작 holds 시작 ...)
        add tokens that help; nothing here measures them. Widening this list moves rankings for every
        sentence that holds those words -- say so in the commit and run kb-line."""
        self.assertEqual(sorted(K._REVERSED_BY), ["커미션", "활성화"])
        self.assertEqual({k: len(v) for k, v in K._REVERSED_BY.items()}, {"커미션": 1, "활성화": 1})

    def test_everything_else_expands_as_before(self):
        for sentence, must in (("로그인 실패 로그", {"login", "log", "logs"}),
                               ("서비스 재시작 방법", {"restart", "start", "starting", "startup"}),
                               ("스냅샷 통합 방법", {"consolidate", "snapshot", "snapshots"})):
            with self.subTest(sentence=sentence):
                self.assertTrue(must <= set(expand_kb_terms(sentence)), sentence)


def _article(title, heading, body):
    return f"<html><head><title>{title}</title></head><body><h2>{heading}</h2><p>{body}</p></body></html>"


_BODY = ("This procedure applies to the vSAN ESA cluster. In the vSphere Client select the cluster, open "
         "Configure, then vSAN, Services and select the data services setting. Wait for the task to finish "
         "and verify the cluster health afterwards.")
_PAGES = {
    "kb-930001.html": _article("Enable Global Deduplication on a New vSAN ESA Cluster (p.3017)", "Procedure (p.3017)",
                               _BODY + " Enable Global Deduplication when you create the cluster."),
    "kb-930002.html": _article("Enable Global Deduplication on an Existing vSAN ESA Cluster (p.3018)",
                               "Procedure (p.3018)", _BODY + " Enable Global Deduplication on the existing cluster."),
    "kb-930003.html": _article("Disable Deduplication and Compression on vSAN Cluster (p.3015)", "Procedure (p.3015)",
                               _BODY + " Disable the deduplication and compression setting. Data is rewritten."),
    "kb-930004.html": _article("Pause Global Deduplication on vSAN ESA Cluster (p.3018)", "Procedure (p.3018)",
                               _BODY + " Pause Global Deduplication without disabling it."),
}


class TestTheRankingOnTheFourPages(unittest.TestCase):
    """Synthetic: four page titles as 159 showed them, plus 300 filler pages so the words are rare."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        files = dict(_PAGES)
        for n in range(300):
            files[f"kb-8{n:05d}.html"] = _article(
                f"Datastore capacity planning note {n}", "Resolution",
                f"Review datastore {n} capacity and check the cluster status in the vSphere Client before "
                "you add virtual machines to the host.")
        with tarfile.open(os.path.join(cls.dir, "kb.tar"), "w") as archive:
            for name, body in files.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        cls.kb = KnowledgeBase(source=cls.dir, min_score=0.5).load()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def _rank(self, sentence):
        return [(s.title.split(" (p")[0], score) for s, score in self.kb.search(sentence, limit=4)]

    def _score(self, sentence, title_start):
        return max(score for title, score in self._rank(sentence) if title.startswith(title_start))

    def test_turning_it_off_ranks_the_disable_page_first(self):
        top = self._rank("vSAN cluster 에서 deduplication 을 비활성화 하는 방법")[0][0]
        self.assertTrue(top.startswith("Disable"), top)

    def test_the_enable_pages_no_longer_score_on_the_word_enable(self):
        sentence = "vSAN ESA cluster 에서 deduplication 을 비활성화 하는 방법"
        off = self._score(sentence, "Enable Global Deduplication on an Existing")
        saved = dict(K._REVERSED_BY)
        K._REVERSED_BY.clear()
        try:
            before = self._score(sentence, "Enable Global Deduplication on an Existing")
        finally:
            K._REVERSED_BY.update(saved)
        self.assertLess(off, before * 0.85, (off, before))

    def test_turning_it_on_is_unchanged(self):
        top = self._rank("vSAN ESA cluster 에서 deduplication 을 활성화 하는 방법")[0][0]
        self.assertTrue(top.startswith("Enable"), top)

    def test_pause_still_finds_pause(self):
        top = self._rank("vSAN ESA deduplication 일시 중지 방법")[0][0]
        self.assertTrue(top.startswith("Pause"), top)

    def test_known_limit_a_typed_vsan_esa_cluster_still_favours_the_pages_that_hold_that_phrase(self):
        """Ledger, not a wish. The Disable title lacks "ESA", so the typed phrase boost (x1.5) outweighs the
        action boost (x1.35) and Disable is not first for the exact 159 sentence on this corpus. If this
        starts failing because Disable IS first, the phrase boost changed: say so in the commit."""
        top = self._rank("vSAN ESA cluster 에서 deduplication 을 비활성화 하는 방법")[0][0]
        self.assertFalse(top.startswith("Disable"), top)


if __name__ == "__main__":
    unittest.main()
