"""#397/#395: "MTU 값 변경 절차나 방법 알려줘" answered "문서에서 해당 내용을 찾지 못했습니다" (159, 2026-11-10).

The sentence was a document question and went to the knowledge base, but "변경" is read as "change modify" and the
page that matched those two words best was the one for changing a vCenter host name. It does not say MTU, so the
subject check took it back and nothing was left. The bundle has the page that says where each MTU is set
(VCF 9.1 p.3228 "Guidance to Set Maximum Transmission Unit": uplink profile, vSphere VDS, global tunnel endpoint),
so "mtu 변경" and its neighbours now carry the words that page uses.
"""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import KnowledgeBase, expand_kb_terms   # noqa: E402

CHANGE_MTU = (
    "MTU 값 변경 절차나 방법 알려줘",
    "MTU 변경 방법 알려줘",
    "MTU 값 수정하는 법",
    "vSwitch MTU 변경하는 법",
    "MTU 설정 방법",
    "MTU 값 설정은 어디서 해?",
)


def _page(title, sections):
    return ("<html><head><title>" + title + "</title></head><body>"
            + "".join(f"<h2>{head}</h2><p>{body}</p>" for head, body in sections) + "</body></html>")


class TestMtuChangeWordsReachTheMtuPage(unittest.TestCase):

    def test_the_words_the_mtu_page_uses_are_added(self):
        for q in CHANGE_MTU:
            with self.subTest(q=q):
                terms = expand_kb_terms(q)
                self.assertIn("maximum", terms)
                self.assertIn("transmission", terms)
                self.assertIn("unit", terms)

    def test_the_general_words_are_still_added(self):
        # "변경" stays "change modify" for every other subject; the MTU entry adds to it
        self.assertIn("change", expand_kb_terms("MTU 값 변경 절차나 방법 알려줘"))

    def test_other_changes_do_not_ask_for_mtu(self):
        for q in ("호스트 이름 변경 방법 알려줘", "vCenter 호스트명 변경 절차", "NTP 서버 변경하는 법", "VM 이름 수정하는 법",
                  "DRS 설정 방법", "MTU 권장값이 얼마야?"):
            with self.subTest(q=q):
                self.assertNotIn("vmkernel", expand_kb_terms(q))

    def test_a_term_apart_from_mtu_does_not_match(self):
        # "mtu 변경" must be written together: a sentence that only has both words far apart is not asking for it
        self.assertNotIn("transmission", expand_kb_terms("MTU 가 높은 VM 의 이름을 변경하는 법"))


class TestTheMtuPageBeatsTheHostnamePage(unittest.TestCase):
    """The host-name page wins on "change modify" alone; with the MTU words the MTU page is first and the subject
    check (it says MTU) keeps it."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        files = {
            "vcf91-guidance-to-set-maximum-transmission-unit.html": _page(
                "Guidance to Set Maximum Transmission Unit (p.3228)", [
                    ("Guidance to Set Maximum Transmission Unit",
                     "Get guidance on how to set the Maximum Transmission Unit (MTU) value in the different objects "
                     "or profiles. Uplink Profile MTU: go to System, Profiles, Uplink Profiles. VDS MTU: go to the "
                     "vCenter and modify the VDS directly. Set the Global Tunnel Endpoint MTU to at least 9000.")]),
            "kb-316436.html": _page("Cannot change the vCenter Server hostname on versions prior to 6.7 Update 3", [
                ("Resolution", "To change and modify the vCenter Server hostname, follow this process: change the "
                               "name in the appliance settings, then modify the certificate and process the update.")]),
        }
        for n in range(300):   # filler, so MTU is a rare word as in the real bundle
            files[f"kb-8{n:05d}.html"] = _page(f"Datastore capacity planning note {n}", [
                ("Resolution", f"Review datastore {n} capacity and check the cluster status before you add "
                               "virtual machines to the host.")])
        for n in range(40):    # and change/modify are common ones
            files[f"kb-7{n:05d}.html"] = _page(f"Change note {n}", [
                ("Resolution", f"Change and modify the setting {n}, then check the process and the procedure.")])
        with tarfile.open(os.path.join(self.dir, "kb.tar"), "w") as archive:
            for name, body in files.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_sentence_from_159_finds_the_mtu_page(self):
        for q in CHANGE_MTU[:3]:
            with self.subTest(q=q):
                hits = self.kb.search(q, limit=3)
                self.assertTrue(hits)
                self.assertEqual(hits[0][0].kb_id, "vcf91-guidance-to-set-maximum-transmission-unit")

    def test_the_hostname_page_is_still_first_for_a_hostname_change(self):
        hits = self.kb.search("vCenter 호스트 이름 변경 절차 알려줘", limit=3)
        self.assertTrue(hits)
        self.assertEqual(hits[0][0].kb_id, "kb-316436")


if __name__ == "__main__":
    unittest.main()
