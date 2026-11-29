"""#395 (B's 11-10 case): "VCF 보안취약점 패치 방법 알려줘" opened "About VCF Automation Applications".

The only word of the sentence that reached the index was VCF (47% of the sections), so the page that says VCF the most won.
취약점 had no English side: it is vulnerability (0.15% of the sections) and VMSA (0.10%), the advisory id the KBs are named by
("Procedure to remediate VMSA-2024-0019"). "security" (8.4%) is left out, as the words above the 5% line are (#397).
"""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import kb as K                                 # noqa: E402
from vcenter_mcp.kb import KnowledgeBase                        # noqa: E402

DOCS = {
    "kb-377430.html": ("<html><head><title>Procedure to remediate VMSA-2024-0019 on vCenter Server</title></head>"
                       "<body><h2>Resolution</h2><p>Patch the vCenter Server to remediate the vulnerability "
                       "described in VMSA-2024-0019.</p></body></html>"),
    "vcf91-about.html": ("<html><head><title>About VCF Automation Applications</title></head><body>"
                         "<h2>Overview</h2><p>VCF Automation applications run on VCF. VCF Automation lets VCF "
                         "administrators manage VCF resources, and the VCF applications use a VCF method to "
                         "patch.</p></body></html>"),
}
# VCF is on nearly every page of the real bundle (47% of the sections), so it tells nothing there; neither does it here.
for n, topic in enumerate(("backup", "storage", "network", "license", "monitoring", "workload domain"), 1):
    DOCS[f"vcf91-filler{n}.html"] = (f"<html><head><title>VCF {topic} overview</title></head><body><h2>Overview</h2>"
                                     f"<p>The VCF {topic} feature runs in VCF and uses the VCF {topic} service.</p>"
                                     "</body></html>")
ASK = "VCF 보안취약점 패치 방법 알려줘"


class TestTheGlossary(unittest.TestCase):
    def test_a_vulnerability_says_vulnerability_and_vmsa(self):
        self.assertEqual(K.KB_TERMS["취약점"], "vulnerability vulnerabilities vmsa")
        for text in (ASK, "취약점 패치 방법", "vCenter 취약점 패치 어떻게 해"):
            got = K.expand_kb_terms(text)
            for english in ("vulnerability", "vmsa"):
                self.assertIn(english, got, f"{english}: {text}")

    def test_security_is_not_the_answer_word(self):
        self.assertNotIn("security", K.KB_TERMS["취약점"].split())

    def test_nothing_is_added_without_the_word(self):
        for text in ("보안 그룹 보여줘", "VCF 패치 방법 알려줘", "데이터스토어 여유 공간 보여줘"):
            self.assertNotIn("vmsa", K.expand_kb_terms(text), text)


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

    def test_the_advisory_article_beats_the_page_that_says_vcf_most(self):
        found = self.kb.search(ASK, limit=3)
        self.assertEqual(found[0][0].kb_id, "kb-377430", found)


NO_ADVISORY_DOCS = {
    "vcf91-patching.html": ("<html><head><title>Distributed Virtual Patching</title></head><body><h2>Implementation</h2>"
                            "<p>Virtual patching shields workloads from vulnerabilities until the vulnerabilities are "
                            "patched; the policy lists the vulnerabilities by signature.</p></body></html>"),
}
for n, topic in enumerate(("backup", "storage", "network", "license", "monitoring", "workload domain"), 1):
    NO_ADVISORY_DOCS[f"vcf91-filler{n}.html"] = DOCS[f"vcf91-filler{n}.html"]


class TestWithoutAdvisoryArticles(unittest.TestCase):
    """(#442, admin QA) The NSX bundle holds no VMSA article: "NSX 취약점 패치 방법" was "찾지 못했습니다" and became the
    vDefend "Distributed Virtual Patching" page, which only says "vulnerabilities". The glossary words are left out there."""

    def build(self, docs):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, True)
        with tarfile.open(os.path.join(directory, "kb-public.tar"), "w") as tar:
            for name, text in docs.items():
                data = text.encode()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return KnowledgeBase(source=directory, min_score=0.5).load()

    def test_the_index_knows_whether_it_holds_advisories(self):
        self.assertTrue(self.build(DOCS).holds_advisories())
        self.assertFalse(self.build(NO_ADVISORY_DOCS).holds_advisories())

    def test_without_advisories_the_korean_word_adds_nothing(self):
        kb = self.build(NO_ADVISORY_DOCS)
        self.assertEqual([s.kb_id for s, _ in kb.search("취약점 패치 방법", limit=3)], [])

    def test_the_english_word_the_person_typed_still_counts(self):
        kb = self.build(NO_ADVISORY_DOCS)
        found = kb.search("vulnerabilities patch", limit=3)
        self.assertEqual(found[0][0].kb_id, "vcf91-patching", found)

    def test_with_advisories_the_korean_word_still_finds_them(self):
        found = self.build(DOCS).search("취약점 패치 방법", limit=3)
        self.assertEqual(found[0][0].kb_id, "kb-377430", found)


if __name__ == "__main__":
    unittest.main()
