"""#433 (NSX side): the NSX twin of the vCenter rule (the vCenter test of the same name has the story).

The two kb.py files are kept identical, so a sentence that names ESXi and a certificate and never names vCenter
ranks an article whose title and section heading are about vCenter alone below the rest here too.
"""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from nsx_mcp.kb import KnowledgeBase, asks_esxi_only, title_is_vcenter_only  # noqa: E402

DOCS = {
    "kb-322249.html": ("<html><head><title>Replace expired certificates on vCenter server using the Fixcerts script"
                       "</title></head><body><h2>Resolution</h2><p>Replace the expired certificate. Replacing an "
                       "expired certificate: run the script with replace --certType expired_only. Expired "
                       "certificate replacement.</p></body></html>"),
    "kb-317244.html": ("<html><head><title>Replacing an expired certificate on ESXi hosts through CLI</title></head>"
                       "<body><h2>Resolution</h2><p>Replace the expired certificate on the host and restart the "
                       "management agents.</p><p>Replace the expired certificate on the host and restart the "
                       "management agents.</p></body></html>"),
}
ASK = "ESXi 인증서 만료된다는데 교체 방법 알려줘"


class TestWhoIsAsking(unittest.TestCase):
    def test_esxi_with_a_certificate_and_no_vcenter(self):
        for text in (ASK, "ESXi 호스트 인증서 교체 방법", "ESXi certificate expired how to replace"):
            self.assertTrue(asks_esxi_only(text), text)

    def test_everything_else_is_left_alone(self):
        for text in ("vCenter 인증서 교체하는 방법 알려줘", "ESXi 인증서 vCenter 에서 교체",
                     "esx08 인증서 만료일", "ESXi 호스트 라이선스 만료", "ESXi NTP 시간이 안 맞아"):
            self.assertFalse(asks_esxi_only(text), text)

    def test_a_title_about_vcenter_alone(self):
        self.assertTrue(title_is_vcenter_only("Replace certificates on vCenter server using the Fixcerts script"))
        self.assertFalse(title_is_vcenter_only("vCert - vCenter certificate replacement ESXi certificate operations"))
        self.assertFalse(title_is_vcenter_only("Adding Custom Certificate on ESXi hosts through CLI"))
        self.assertFalse(title_is_vcenter_only("Checking the STS certificate expiration"))


class TestRanking(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with tarfile.open(os.path.join(self.dir, "kb-public.tar"), "w") as tar:
            for name, text in DOCS.items():
                data = text.encode()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _top(self, sentence):
        found = self.kb.search(sentence, limit=3)
        return (found[0][0].kb_id, found[0][0].heading) if found else ("", "")

    def test_the_esxi_sentence_opens_the_esxi_article(self):
        # Without the rule the vCenter script wins, 6.4 to 5.6.
        self.assertEqual(self._top(ASK)[0], "kb-317244")

    def test_the_vcenter_sentence_still_opens_the_vcenter_article(self):
        self.assertEqual(self._top("vCenter 인증서 만료된다는데 교체 방법 알려줘")[0], "kb-322249")


if __name__ == "__main__":
    unittest.main()
