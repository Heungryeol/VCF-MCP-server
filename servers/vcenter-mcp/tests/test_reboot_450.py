"""Issue #450 (159, 2026-11-10): "VCF 재부팅 절차 알려줘" opened KB 323617, the ESXi root password reset by Host Profile.

Two causes in the documents' search:
  1. The API index reads 재부팅 as "reset reboot" (a VM's reset operation). "reset" + "procedure" is what the password
     article says, so a reboot sentence found it. A reboot is not a reset unless a reset is asked for.
  2. For the platform as a whole -- VCF, the infrastructure, a domain -- the pages that answer are the shutdown and
     startup ones ("Shutdown and Startup of VMware Cloud Foundation", p.4241), and no page says "reboot".

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_reboot_450
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import KnowledgeBase, expand_kb_terms, expand_korean_kb, reboots_the_platform   # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
KBDIR = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "vcenter"))

PLATFORM = ("VCF 재부팅 절차 알려줘", "VCF 전체 재부팅하는 방법", "VCF 인프라 재시작 방법",
            "인프라 전체 리부팅 어떻게 해")
A_PART = ("ESXi 호스트 재부팅 절차", "esx08 재부팅 방법", "vCenter 재시작 방법", "SDDC Manager 서비스 재시작", "NSX Manager 재부팅",
          "VM 재부팅 방법", "ESXi 관리 에이전트 재시작 방법")


class TestARebootIsNotAReset(unittest.TestCase):

    def test_reset_is_dropped_from_a_reboot_sentence(self):
        for q in PLATFORM + A_PART:
            with self.subTest(q=q):
                self.assertNotIn("reset", expand_korean_kb(q))

    def test_a_reset_asked_for_is_left_as_the_index_reads_it(self):
        from vcenter_mcp.spec_index import expand_korean
        for q in ("ESXi root 비밀번호 재설정 절차", "호스트 초기화 후 재부팅", "VM 리셋 후 재부팅"):
            with self.subTest(q=q):
                self.assertEqual(expand_korean_kb(q), expand_korean(q))

    def test_a_sentence_without_a_reboot_word_is_unchanged(self):
        from vcenter_mcp.spec_index import expand_korean
        for q in ("VM 전원 켜는 방법", "인증서 교체 방법", "VCF 종료 순서"):
            with self.subTest(q=q):
                self.assertEqual(expand_korean_kb(q), expand_korean(q))


class TestThePlatformIsShutdownAndStartup(unittest.TestCase):

    def test_which_sentences_are_the_platform(self):
        for q in PLATFORM:
            with self.subTest(q=q):
                self.assertTrue(reboots_the_platform(q), q)
                self.assertIn("startup", expand_kb_terms(q))
        for q in A_PART + ("VCF 비밀번호 재설정 후 재부팅", "VCF 종료 순서", "재부팅 방법"):
            with self.subTest(q=q):
                self.assertFalse(reboots_the_platform(q), q)


@unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)),
                     "kb/vcenter bundle not in this checkout")
class TestWithTheLoadedDocuments(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._saved = os.environ.get("VC_KB_CACHE")
        os.environ["VC_KB_CACHE"] = os.path.join(cls._tmp.name, "kb.json")
        cls.kb = KnowledgeBase(source=KBDIR, min_score=0.5).load()

    @classmethod
    def tearDownClass(cls):
        if cls._saved is None:
            os.environ.pop("VC_KB_CACHE", None)
        else:
            os.environ["VC_KB_CACHE"] = cls._saved
        cls._tmp.cleanup()

    def first(self, q):
        hits = self.kb.search(q, limit=3)
        return hits[0][0].kb_id if hits else ""

    def test_the_password_article_no_longer_answers_a_reboot(self):
        for q in ("VCF 재부팅 절차 알려줘", "VCF 전체 재부팅하는 방법"):
            with self.subTest(q=q):
                self.assertNotEqual(self.first(q), "kb-323617", q)

    def test_the_shutdown_and_startup_pages_answer_it(self):
        for q in ("VCF 재부팅 절차 알려줘", "VCF 재부팅 절차", "VCF 전체 재부팅하는 방법"):
            with self.subTest(q=q):
                self.assertTrue(self.first(q).startswith("vcf91-shutdown-and-startup"), (q, self.first(q)))

    def test_a_domain_keeps_its_own_pages(self):
        # Not widened to a domain: main already opens the start pages of the domain asked for, and the added words
        # would have put the Supervisor page ("Shut Down and Start Up the vSphere Supervisor Workload Domain") first.
        for q in ("워크로드 도메인 재부팅 방법", "관리 도메인 재부팅 절차"):
            with self.subTest(q=q):
                hits = self.kb.search(q, limit=3)
                self.assertTrue(hits and hits[0][0].kb_id.startswith("vcf91-"), q)
                self.assertNotIn("supervisor", hits[0][0].kb_id, q)

    def test_a_reset_asked_for_still_finds_the_password_article(self):
        self.assertEqual(self.first("ESXi root 비밀번호 재설정 절차"), "kb-323617")


if __name__ == "__main__":
    unittest.main()
