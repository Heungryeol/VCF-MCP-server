"""#328: three sentences whose first place was a page that has nothing to do with them.

"세그먼트 삭제 실패 조치" opened NSX's Actions page ("Troubleshooting Failed Delete Unused Snapshots Action
Status"): 조치 added the word "action". "Tools 업그레이드 실패 workaround" opened the vCenter upgrade errors: a bare
"Tools" was not the VMware Tools it means (with "VMware" in front it was). "폴트 도메인 설정 오류 해결" opened a backup
article, then (once 폴트 도메인 was in the glossary) the REST API's "Set Up a Newly Deployed vCenter": the trouble and
setting words outvoted the subject, and the floor leaves trouble questions alone.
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


class TestTheGlossary(unittest.TestCase):
    def test_a_bare_tools_is_vmware_tools(self):
        self.assertEqual(K.KB_TERMS["tools"], "vmware tools")
        self.assertIn("vmware", K.expand_kb_terms("Tools 업그레이드 실패"))
        self.assertIn("vmware", K.expand_kb_terms("open-vm-tools 설치"))

    def test_nothing_is_added_without_the_word(self):
        self.assertNotIn("vmware", K.expand_kb_terms("스냅샷 통합 안 됨"))

    def test_jochi_is_a_workaround_not_the_word_action(self):
        self.assertEqual(K.KB_TERMS["조치"], "workaround")
        self.assertNotIn("action", K.expand_kb_terms("세그먼트 삭제 실패 조치"))
        self.assertIn("workaround", K.expand_kb_terms("세그먼트 삭제 실패 조치"))

    def test_no_other_term_says_action(self):
        self.assertEqual([k for k, v in K.KB_TERMS.items() if "action" in v.split()], [])

    def test_fault_domain_has_its_korean_spellings(self):
        for word in ("폴트 도메인", "폴트도메인", "장애 도메인", "장애도메인"):
            self.assertEqual(K.KB_TERMS[word], "fault domain", word)
            self.assertIn("fault domain", K.phrases_in(f"vSAN {word} 설정"), word)

    def test_the_list_of_named_subjects_is_the_evidence_one(self):
        self.assertEqual(K._NAMED_SUBJECTS, ("fault domain",))
        for phrase in K._NAMED_SUBJECTS:
            self.assertIn(phrase, {v for v in K.KB_TERMS.values()}, phrase)   # the glossary can say it


def archive(directory, docs):
    with tarfile.open(os.path.join(directory, "kb-public.tar"), "w") as tar:
        for name, text in docs.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


NO_FAULT_DOMAIN = {
    "rest-api.md": ("# Use HTTP Requests to Set Up a Newly Deployed vCenter Instance\n\n## Set up\nSet up the "
                    "configuration and settings of the new vCenter instance; the setup resolves the error "
                    "state. Set up the domain name, then fix the settings.\n"),
    "backup-key.md": ("# Facing error to get the list of recovery key for backup\n\n## Resolution\nThe error "
                      "is resolved by the fix below; the workaround is to configure the domain again.\n"),
}
WITH_FAULT_DOMAIN = dict(NO_FAULT_DOMAIN, **{
    "fd-error.md": ("# Fault domain error in a vSAN cluster\n\n## Resolution\nWhen a fault domain shows an error, "
                    "move the host out of the fault domain and fix the fault domain settings.\n"),
})


class TestTheFloorForANamedSubject(unittest.TestCase):
    def kb(self, docs):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        archive(self.dir, docs)
        return KnowledgeBase(source=self.dir, min_score=0.5).load()

    def test_a_trouble_question_about_a_fault_domain_is_not_answered_by_a_page_that_never_says_it(self):
        kb = self.kb(NO_FAULT_DOMAIN)
        for q in ("폴트 도메인 설정 오류 해결 알려줘", "폴트 도메인 오류 해결", "fault domain 설정 오류 해결"):
            self.assertIsNone(kb.answer(q, limit=1, max_chars=2500, lean=True), q)
            self.assertTrue(kb.withheld, q)

    def test_the_page_that_says_it_still_answers(self):
        kb = self.kb(WITH_FAULT_DOMAIN)
        answered = kb.answer("폴트 도메인 오류 해결", limit=1, max_chars=2500, lean=True)
        self.assertIsNotNone(answered)
        self.assertIn("fd-error", str(answered))

    def test_a_trouble_question_without_the_phrase_is_left_to_the_ranking_as_before(self):
        kb = self.kb(NO_FAULT_DOMAIN)
        answered = kb.answer("도메인 설정 오류 해결", limit=1, max_chars=2500, lean=True)
        self.assertIsNotNone(answered)                       # the floor is not for every trouble sentence


RESCUE = dict(NO_FAULT_DOMAIN, **{
    "fd-create.md": ("# Fault domains\n\n## Create vSAN Fault Domains\nOpen the cluster and create the vSAN "
                     "fault domains, then add the hosts.\n"),
})


class TestTheRescueOfANearTie(unittest.TestCase):
    """The floor withholds a page that never says the phrase; a page whose HEADING says it, ranked within a hair
    of the top, answers instead (like the rare words: a near-tie, not any page that says it)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        archive(self.dir, RESCUE)
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()
        self.top = next(s for s in self.kb.sections if s.kb_id == "rest-api")
        self.fd = next(s for s in self.kb.sections if (s.heading or "").startswith("Create vSAN Fault"))
        self.shipped = [{"kb_id": self.top.kb_id, "section": self.top.heading or "(intro)"}]

    def at(self, request, fd_score):
        self.kb._last_found = [(self.top, 50.0), (self.fd, fd_score)]
        return self.kb._next_naming(request, self.shipped)

    def test_a_heading_that_names_it_within_a_hair_of_the_top_is_the_page(self):
        index = self.at("폴트 도메인 설정 방법", 48.0)
        self.assertIsNotNone(index)
        self.assertIs(self.kb.sections[index], self.fd)

    def test_the_same_page_far_below_the_top_is_not(self):
        self.assertIsNone(self.at("폴트 도메인 설정 방법", 30.0))

    def test_a_sentence_without_the_phrase_is_not_touched(self):
        self.assertIsNone(self.at("도메인 설정 방법", 49.9))


if __name__ == "__main__":
    unittest.main()
