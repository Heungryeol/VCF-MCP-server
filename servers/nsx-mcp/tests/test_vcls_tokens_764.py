"""The NSX copy of spec_index.tokenize splits vcls the same way as the vCenter copy (#825 Q825-2).

The shared kb.py is written against the vCenter tokenizer; without this test the NSX copy's rule
could be dropped with every NSX test still green (the review's mutation of _LOWER_NAMES survived).
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from nsx_mcp.spec_index import tokenize  # noqa: E402


class TestVclsIsSplitLikeVCls(unittest.TestCase):
    def test_every_spelling_gives_the_same_two_words(self):
        for spelling in ("vCLS", "vcls", "VCLS", "Vcls"):
            with self.subTest(spelling=spelling):
                self.assertEqual(tokenize(spelling), ["v", "cls"])

    def test_names_that_only_start_with_vcls_are_left_alone(self):
        for word in ("vclsvm", "vcls01"):
            with self.subTest(word=word):
                self.assertNotEqual(tokenize(word), ["v", "cls"])


if __name__ == "__main__":
    unittest.main()
