"""#440 review (NSX side; the vCenter test of the same name has the story): particles on "ESXi", the VCSA's own certificate tool, and VCF.

"ESXi의 인증서 교체 방법" and "ESXi호스트 인증서 갱신" missed the rule: Python's \\b counts Hangul as a word character,
so there is no boundary between "ESXi" and "의". KB 318946 "Using vSphere Certificate Manager to Replace SSL Certificate"
is the VCSA's tool but its title never says vCenter, so it was not lowered. "VCF 에서 ESXi 인증서 교체" was left out of
the rule by the word VCF, which does not make the host's certificate a vCenter question.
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
    "kb-318946.html": ("<html><head><title>Using vSphere Certificate Manager to Replace SSL Certificate</title></head>"
                       "<body><h2>Resolution</h2><p>Replace the expired certificate. Replace the SSL certificate. "
                       "Replacing an expired certificate: replace SSL certificate with the tool. Expired certificate "
                       "replacement.</p></body></html>"),
    "kb-317244.html": ("<html><head><title>Replacing an expired certificate on ESXi hosts through CLI</title></head>"
                       "<body><h2>Resolution</h2><p>Replace the expired certificate on the host and restart the "
                       "management agents.</p><p>Replace the expired certificate on the host and restart the management agents."
                       "</p><p>Replace the expired certificate on the host.</p></body></html>"),
}


class TestParticles(unittest.TestCase):
    def test_a_particle_or_a_word_glued_to_esxi_still_says_esxi(self):
        for text in ("ESXi의 인증서 교체 방법", "ESXi호스트 인증서 갱신", "ESXi는 인증서 만료되면 어떻게 해", "ESXi 호스트의 SSL을 교체",
                     "ESXi cert expired"):
            self.assertTrue(asks_esxi_only(text), text)

    def test_the_same_particles_on_vcenter_still_leave_the_sentence_alone(self):
        for text in ("vCenter의 인증서 교체 방법", "ESXi 인증서를 vCenter에서 교체", "VC의 인증서와 ESXi 인증서", "ESXi 인증서 vCenter에서"):
            self.assertFalse(asks_esxi_only(text), text)

    def test_a_longer_word_is_not_esxi(self):
        self.assertFalse(asks_esxi_only("ESXiabc 인증서 교체"))


class TestVcf(unittest.TestCase):
    def test_vcf_or_sddc_does_not_make_the_hosts_certificate_a_vcenter_question(self):
        for text in ("VCF 에서 ESXi 인증서 교체", "SDDC Manager 에서 ESXi 인증서 교체"):
            self.assertTrue(asks_esxi_only(text), text)

    def test_nsx_and_vcenter_still_do(self):
        for text in ("NSX 와 ESXi 인증서 교체", "VCF 의 vCenter 와 ESXi 인증서 교체"):
            self.assertFalse(asks_esxi_only(text), text)


class TestTitles(unittest.TestCase):
    def test_the_vcsas_certificate_tools_are_vcenter_articles(self):
        for title in ("Using vSphere Certificate Manager to Replace SSL Certificate", "Replacing certificates with certificate-manager",
                      "Fixcerts script replaces expired certificates", "vCert tool: scripted replacement"):
            self.assertTrue(title_is_vcenter_only(title), title)

    def test_but_not_when_the_title_or_heading_names_the_host(self):
        for title in ("Certificate Manager on ESXi hosts", "Using vSphere Certificate Manager ESXi certificate operations",
                      "Adding Custom Certificate on ESXi hosts through CLI"):
            self.assertFalse(title_is_vcenter_only(title), title)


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
        return found[0][0].kb_id if found else ""

    def test_the_esxi_sentences_open_the_host_article_not_the_certificate_manager(self):
        for sentence in ("ESXi 인증서 교체 방법", "ESXi의 인증서 교체 방법", "VCF 에서 ESXi 인증서 교체"):
            self.assertEqual(self._top(sentence), "kb-317244", sentence)

    def test_the_vcenter_sentence_still_opens_the_certificate_manager(self):
        self.assertEqual(self._top("vCenter 인증서 교체 방법"), "kb-318946")


if __name__ == "__main__":
    unittest.main()
