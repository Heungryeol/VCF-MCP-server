"""#830 G-02, #831 review R831-4: "vCenter 로그 번들 어디서 받아?" asked of logs_query stayed there (Logs' 24-hour lines or its "내보내기는
하지 않음"); only the "받는 방법" shapes reached the documents. The product's whole-sentence judgement (a guarded import) now sends
it to the documents, where vCenter opens its memo section.

Run with:  cd gateway/tests && python3 -m unittest test_support_bundle_830
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
for product in ("vcenter-mcp", "vcf-logs-mcp", "vcf-ops-mcp", "nsx-mcp"):
    sys.path.insert(0, os.path.join(HERE, "..", "..", "servers", product, "src"))

from brcm_mcp import backends, handover, logsdocs      # noqa: E402

TO_DOCUMENTS = ("vCenter 로그 번들 어디서 받아?", "vCenter 로그 번들 다운로드는 어디서 해?", "vCenter support bundle 어디서 받아",
                "vCenter 로그번들 어디서 받아?", "vCenter 로그 번들 어디서 받는지 알려줘", "vCenter Server support bundles 어디서 받아?",
                "vCenter 로그 번들 수집 방법")
NOT_MOVED_BY_THIS = ("어제 vCenter 로그 번들 어디서 받아?", "esx08 로그 번들 어디서 받아?", "vCenter 로그 번들 어디에 저장돼?",
                     "로그 번들 어디서 받아?", "vCenter 로그 번들 어디서 못 받아?",
                     "vCenter 로그 번들 어디서 받았는지 알려줘", "vCenter 로그 번들 어떻게 수집됐어?", "vCenter 지원 번들 어떻게 생성했어?", "vCenter 로그 번들 어디서 받았어?", "vCenter 로그 번들 어떻게 받았지?", "vCenter 로그 번들 어떻게 수집했는지 알려줘", "vCenter 지원 번들 어떻게 만들어졌어?")


class TheSupportBundleSentenceIsTheDocuments(unittest.TestCase):

    def test_the_whole_sentence_goes_to_the_documents(self):
        for text in TO_DOCUMENTS:
            with self.subTest(text=text):
                self.assertTrue(backends.vcenter_support_bundle(text))
                self.assertEqual(handover.logs_document_shape(text), logsdocs.DOCUMENTS)

    def test_the_others_are_not_moved_by_it(self):
        for text in NOT_MOVED_BY_THIS:
            with self.subTest(text=text):
                self.assertFalse(backends.vcenter_support_bundle(text))
                self.assertNotEqual(handover.logs_document_shape(text), logsdocs.DOCUMENTS)


if __name__ == "__main__":
    unittest.main()
