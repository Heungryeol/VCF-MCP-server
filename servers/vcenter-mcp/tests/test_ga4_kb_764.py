"""#764 K-48 (vCLS part): a vCLS VM that is redeployed or made again is "recreated" (admin decision 11-27).

    vCLS VM 재배포 방법   main: 찾지 못했습니다 (KB 376425 43rd)   ->  KB 376425 Missing vCLS VMs in Cluster
    vCLS VM 재생성        main: 찾지 못했습니다 (KB 376425 16th)   ->  KB 376425

재배포 has no spec_index key, so its 배포 searched deploy create (and KB_TERMS' 배포 deploy deployment); 재생성 searched regenerate
and create. KB 376425 says the vCLS VMs "get created" / are "recreated" and never says deploy, so KB 336094 (WCP fails after a
certificate change -- "to deploy vCLS VMs" is in its Cause) won and was then dropped by the subject floor. The sentences without
vCLS keep main's words: the OVA, Supervisor, vCenter appliance and Edge pages need deploy / redeploy, and the certificate and
token pages need regenerate.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ga4_kb_764
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from vcenter_mcp import kb                             # noqa: E402

KBDIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "kb", "vcenter"))

VCLS_REMADE = ("vCLS VM 재배포 방법", "vCLS 재배포 절차", "vCLS VM 재생성 방법", "vCLS 재생성 방법",
               "vCLS VM 재배포 어떻게 해?", "vCLS를 재배포하는 방법", "vCLS VM 재생성 절차 알려줘",
               "vCLS(vSphere Cluster Service) 재생성 방법")

# #764 K-73: the lower- and upper-case spellings are the same name. They were left to main's words in R821-1 because "vcls" was
# one search token (two pages) while "vCLS" splits into v + cls; spec_index.tokenize now splits all three the same way.
VCLS_OTHER_CASE = ("vcls vm 재배포 방법", "VCLS VM 재배포 방법", "vcls 재생성 방법", "VCLS 재배포 절차", "VCLS VM 재생성 방법",
                   "Vcls vm 재배포 방법")

# Review R821 (#821 round 1): each was "찾지 못했습니다" on main and a wrong page with recreate. They keep main's words.
NOT_READ = {
    "R821-1 one token": ("vcls-01 VM 재배포 방법", "vcls_agent 재생성 방법", "VCLS01 VM 재배포 방법"),
    "R821-2 the opposite": ("vCLS VM 재생성 방지 방법", "vCLS 재배포하지 않게 하려면", "vCLS VM 재생성되지 않게 하려면?",
                            "vCLS VM 재생성 막는 방법", "vCLS VM 재생성 중지 방법", "vCLS VM 재배포 멈추는 법"),
    "R821-3 another question": ("vCLS 재배포 하면 HA 영향 있어?", "vCLS VM 재생성 주기가 어떻게 돼?",
                                "vCLS VM 재배포 및 재생성 차이", "vCenter 업그레이드 후 vCLS VM 재생성"),
    "R821-4 bare": ("vCLS 재배포", "vCLS 재생성", "vCLS 에이전트 VM 재배포", "vCLS VM 이 계속 재생성돼", "vCLS VM 재배포"),
    # R821b-1/3: no space after vCLS, and the shape followed by more (a whole-sentence match, not a prefix).
    "R821b tails": ("vCLSVM 재배포 방법", "vCLS VM 재배포 방법 말고 삭제 방법", "vCLS VM 재배포 방법 그리고 HA 영향",
                    "vCLS VM 재배포 vs 재생성 방법 차이", "vCLS VM 재배포 방법 KB"),
    "R821-5 failure": ("vCLS VM 재배포 안 됨", "vCLS VM 재배포 안 돼", "vCLS 재배포 후 에러", "vCLS 재배포 원인",
                       "vCLS VM 삭제 후 재생성 방법"),
}

# What main searches for these, pinned word for word: the rule must not reach a sentence that does not say vCLS.
MAIN_WORDS = {
    "OVA 재배포 방법": (["deploy", "create"], ["deploy", "deployment"]),
    "Supervisor 재배포 방법": (["deploy", "create"], ["deploy", "deployment"]),
    "vCenter 어플라이언스 재배포 방법": (["appliance", "deploy", "create"], ["appliance", "deploy", "deployment"]),
    "Edge 노드 재배포": (["deploy", "create"], ["redeploy", "redeployment", "deploy", "deployment"]),
    "인증서 재생성": (["certificate", "create"], ["certificate", "certificates", "ssl", "regenerate", "regenerating",
                                                "authentication", "authenticate", "create", "creating", "creation"]),
    "토큰 재생성": (["create"], ["regenerate", "regenerating", "create", "creating", "creation", "token"]),
    "VM 재생성": (["create"], ["regenerate", "regenerating", "create", "creating", "creation"]),
    # vCLS without 재배포·재생성: the plain 배포 keeps deploy (KB 336094 is the vCLS deploy-failure article).
    "vCLS VM 배포 실패": (["deploy", "create"], ["deploy", "deployment", "fail", "failed", "failure", "fails"]),
    "vCLS VM 이 없어졌어": ([], []),
}


class TestTheWords(unittest.TestCase):

    def test_a_vcls_redeploy_or_remake_searches_recreate_only(self):
        for sentence in VCLS_REMADE:
            with self.subTest(sentence):
                terms = kb.expand_korean_kb(sentence) + kb.expand_kb_terms(sentence)
                self.assertIn("recreate", terms)
                for word in ("deploy", "deployment", "redeploy", "create", "creating", "regenerate"):
                    self.assertNotIn(word, terms)

    def test_the_other_spellings_of_the_name_are_read_the_same(self):
        for sentence in VCLS_OTHER_CASE:
            with self.subTest(sentence):
                self.assertTrue(kb.vcls_remade(sentence))
                terms = kb.expand_korean_kb(sentence) + kb.expand_kb_terms(sentence)
                self.assertIn("recreate", terms)
                self.assertNotIn("deploy", terms)

    def test_every_spelling_is_two_search_words(self):
        from vcenter_mcp.spec_index import tokenize
        for spelling in ("vCLS", "vcls", "VCLS", "Vcls"):
            with self.subTest(spelling):
                self.assertEqual(tokenize(spelling), ["v", "cls"])
        self.assertEqual(tokenize("vcls-01"), ["v", "cls", "01"])
        self.assertEqual(tokenize("vclsx"), ["vclsx"])

    def test_regenerate_is_not_a_noun_the_vcls_page_must_say(self):
        groups = kb.subject_groups("vCLS VM 재생성 방법")
        self.assertFalse(any(stem.startswith("regen") for group in groups for stem in group), groups)

    def test_the_other_sentences_search_what_main_searched(self):
        for sentence, (korean, terms) in MAIN_WORDS.items():
            with self.subTest(sentence):
                self.assertEqual(kb.expand_korean_kb(sentence), korean)
                self.assertEqual(kb.expand_kb_terms(sentence), terms)

    def test_any_other_vcls_sentence_searches_what_main_searched(self):
        for why, sentences in NOT_READ.items():
            for sentence in sentences:
                with self.subTest(why=why, sentence=sentence):
                    self.assertFalse(kb.vcls_remade(sentence))
                    self.assertNotIn("recreate", kb.expand_korean_kb(sentence) + kb.expand_kb_terms(sentence))
                    self.assertEqual(kb._without_vcls_remade(sentence.lower(), sentence), sentence.lower())

    def test_only_the_short_name_is_read(self):
        # Measured: with the full name the search opened p.3008 Recreate a Disk Group in vSAN Cluster.
        self.assertFalse(kb.vcls_remade("vSphere Cluster Services VM 재배포 방법"))
        self.assertFalse(kb.vcls_remade("myvclsbox 재배포"))
        self.assertTrue(kb.vcls_remade("vCLS VM 재배포 방법"))


@unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)),
                     "kb/vcenter bundle not in this checkout")
class TestWithTheLoadedDocuments(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._saved = os.environ.get("VC_KB_CACHE")
        os.environ["VC_KB_CACHE"] = os.path.join(cls._tmp.name, "kb.json")
        cls.kb = kb.KnowledgeBase(source=KBDIR, translate="all").load()

    @classmethod
    def tearDownClass(cls):
        if cls._saved is None:
            os.environ.pop("VC_KB_CACHE", None)
        else:
            os.environ["VC_KB_CACHE"] = cls._saved
        cls._tmp.cleanup()

    def _headline(self, sentence):
        out = self.kb.answer(sentence, limit=2, max_chars=2400, lean=True)
        return str((out or {}).get("headline"))

    def test_the_missing_vcls_article_opens(self):
        for sentence in VCLS_REMADE:
            with self.subTest(sentence):
                # With the full name the vCLS overview KB 318191 (how vCLS VMs are deployed) is also the right page.
                pages = ("KB 376425", "KB 318191") if "Cluster Service" in sentence else ("KB 376425",)
                self.assertTrue(any(page in self._headline(sentence) for page in pages), self._headline(sentence))

    def test_the_other_spellings_open_the_same_article(self):
        for sentence in VCLS_OTHER_CASE:
            with self.subTest(sentence):
                self.assertIn("KB 376425", self._headline(sentence))

    def test_a_spelling_without_the_capital_finds_what_vcls_finds(self):
        # "VCLS VM 이 뭐야" opened KB 313928 (vCenter services fail to start: incorrect vCLS configuration in vpxd.cfg) on main; "vcls retreat mode" found nothing.
        for lower, printed in (("VCLS VM 이 뭐야", "vCLS VM 이 뭐야"), ("vcls retreat mode", "vCLS retreat mode"),
                               ("VCLS 가 뭐야", "vCLS 가 뭐야")):
            with self.subTest(lower):
                self.assertEqual(self._headline(lower), self._headline(printed))
        self.assertIn("KB 376425", self._headline("VCLS VM 이 뭐야"))

    def test_the_vcls_sentences_without_the_two_words_are_as_they_were(self):
        self.assertIn("KB 376425", self._headline("vCLS VM 이 없어졌어"))
        self.assertIn("KB 336094", self._headline("vCLS VM 배포 실패"))

    def test_the_other_redeploy_and_regenerate_pages_are_as_they_were(self):
        for sentence, page in (("OVA 재배포 방법", "Deploy the OVA in the vSphere Client"),
                               ("Supervisor 재배포 방법", "Deploy a Supervisor by Cloning an Existing Configuration"),
                               ("vCenter 어플라이언스 재배포 방법", "Deploy a vCenter Appliance from an OVA File"),
                               ("Edge 노드 재배포", "Redeploy an NSX Edge Node"),
                               ("인증서 재생성", "Create a Self-Signed Certificate for NSX"),
                               ("토큰 재생성", "KB 318767")):
            with self.subTest(sentence):
                self.assertIn(page, self._headline(sentence))


if __name__ == "__main__":
    unittest.main()
