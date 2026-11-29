"""#395 (B's ranking cases): two sentences whose right article was 5th and 6th.

  VM 파일 잠금 걸린 호스트 찾는 방법  -> KB 314365 "Investigating Virtual Machine file locks on ESXi Host(s)" (was 5th):
      파일 잠금 had no English side.
  vCenter 7.0 에서 8.0 으로 업그레이드하는 방법  -> KB 372863 "Upgrade vCenter Server 7.0 to 8.0" (was 6th): the pair of releases
      counted for nothing, so a page about one upgrade ERROR on 8.0 won.
(EVC 모드 켜는 방법 -> KB 324552 was the third case of #395; its answer-side fix, the runner-up chip, is its own PR.)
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
from vcenter_mcp.kb import KnowledgeBase, RERANK, title_has_versions, version_pair  # noqa: E402


def _kb(docs, directory):
    with tarfile.open(os.path.join(directory, "kb-public.tar"), "w") as tar:
        for name, (title, body) in docs.items():
            data = (f"<html><head><title>{title}</title></head><body><h2>Resolution</h2>"
                    f"<p>{body}</p></body></html>").encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return KnowledgeBase(source=directory, min_score=0.5).load()


class _Tmp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _top(self, kb, sentence):
        found = kb.search(sentence, limit=3)
        return found[0][0].kb_id if found else ""


class TestFileLock(_Tmp):
    def test_the_glossary(self):
        for key in ("파일 잠금", "파일잠금"):
            self.assertEqual(K.KB_TERMS[key], "file lock locks locked", key)
        self.assertIn("locked", K.expand_kb_terms("VM 파일 잠금 걸린 호스트 찾는 방법"))

    def test_other_locks_are_left_alone(self):
        for text in ("SSO 계정 잠금 해제 방법", "계정 잠금 임계값 기본값 알려줘", "ESX 잠금 모드 설정 방법"):
            self.assertNotIn("locked", K.expand_kb_terms(text), text)

    def test_the_lock_page_wins(self):
        docs = {"kb-314365.html": ("Investigating Virtual Machine file locks on ESXi Host(s)",
                                   "Find the host that holds the lock on the virtual machine file."),
                "kb-388555.html": ("ESXi host fails with PSOD in world NetWorld-VM",
                                   "The host fails. Find the virtual machine and the host that crashed.")}
        kb = _kb(docs, self.dir)
        self.assertEqual(self._top(kb, "VM 파일 잠금 걸린 호스트 찾는 방법"), "kb-314365")


class TestVersionPair(_Tmp):
    def test_two_short_versions(self):
        self.assertEqual(version_pair("vCenter 7.0 에서 8.0 으로 업그레이드하는 방법"), ["7.0", "8.0"])
        self.assertEqual(version_pair("vCenter 7.0 7.0 업그레이드"), [])
        self.assertEqual(version_pair("VCF 9.1.1 업그레이드"), [])
        self.assertEqual(version_pair("ESXi 8.0 업그레이드"), [])

    def test_a_title_that_opens_with_the_move(self):
        pair = ["7.0", "8.0"]
        self.assertTrue(title_has_versions("Upgrade vCenter Server 7.0 to 8.0", pair))
        self.assertFalse(title_has_versions('Pre-Check error: upgrading from 7.0 to 8.0 fails', pair))
        self.assertFalse(title_has_versions("Upgrade vCenter Server 7.0 to 8.0.3", pair))
        self.assertFalse(title_has_versions("Upgrade vCenter Server 7.0", pair))

    def test_only_the_move_page_is_lifted(self):
        # The ranking itself is brittle on a four-line corpus; what is checked is the lift: x1.5 for the page titled for the
        # move, x1.0 for the error page that merely mentions both releases (the real bundle: KB 372863 6th -> 1st).
        docs = {"kb-372863.html": ("Upgrade vCenter Server 7.0 to 8.0",
                                   "Use the installer to upgrade the appliance."),
                "kb-313460.html": ("Upgrading vCenter Server or ESXi 8.0 fails during precheck",
                                   "Upgrading the vCenter Server from 7.0 to 8.0 fails. The upgrade method for vCenter "
                                   "upgrade fails during precheck.")}
        kb = _kb(docs, self.dir)
        ask = "vCenter 7.0 에서 8.0 으로 업그레이드하는 방법"

        def scores():
            return dict((s.kb_id, sc) for s, sc in reversed(kb.search(ask, limit=8)))
        lifted = scores()
        RERANK["version_pair"] = 1.0
        try:
            plain = scores()
        finally:
            RERANK["version_pair"] = 1.5
        self.assertAlmostEqual(lifted["kb-372863"] / plain["kb-372863"], 1.5, places=3)
        self.assertAlmostEqual(lifted["kb-313460"] / plain["kb-313460"], 1.0, places=3)


if __name__ == "__main__":
    unittest.main()
