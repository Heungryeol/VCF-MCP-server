"""Whole sentences that opened the wrong page while the right one is in the bundles (#1195), with the bundles loaded.

The ranking is not touched: a sentence outside the list has to get the very hits it got before."""
from __future__ import annotations

import os
import unittest

from nsx_mcp.kb import NOT_FOUND, KnowledgeBase, page_of_sentence

KBDIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "kb", "nsx"))


class TestPageOfSentence(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.kb = KnowledgeBase(source=KBDIR, min_score=12.0).load()
        if not cls.kb.store.positions("vcf91-configure-bgp"):
            raise unittest.SkipTest("the document bundles are not in this checkout")

    def opened(self, sentence):
        return str((self.kb.answer(sentence, limit=1, max_chars=1500, lean=True) or {}).get("headline"))

    def opens(self, page, *sentences):
        for sentence in sentences:
            with self.subTest(sentence):
                self.assertIn(page, self.opened(sentence))

    def as_before(self, *sentences):
        for sentence in sentences:
            with self.subTest(sentence):
                self.assertEqual(page_of_sentence(sentence), ("", ""))
                self.assertEqual([(s.kb_id, s.heading, score) for s, score in self.kb.search(sentence)],
                                 [(s.kb_id, s.heading, score) for s, score in self.kb._ranked(sentence)])

    def test_tier1_and_bgp_peer(self):
        self.opens("p.3133", "NSX T1 gateway 생성 방법", "T1 gateway 생성 방법 알려줘", "Tier-1 게이트웨이를 만드는 방법")
        self.opens("p.3091 · Configure BGP", "BGP 피어 설정 방법", "BGP 피어 구성 방법", "bgp 피어를 추가하는 방법", "BGP 네이버 설정 방법")
        self.as_before("NSX T1 gateway 생성 방법 말고 삭제 방법", "T1 gateway 생성 방지 방법", "T10 gateway 생성 방법", "NSX T0 gateway 생성 방법",
                       "T1 gateway 생성 실패 해결 방법", "BGP 피어 설정하지 않는 방법", "BGP 피어 설정 확인 방법", "BGP 피어 삭제 방법",
                       "EVPN BGP 네이버 설정 방법", "BGP 피어 상태", "BGP 설정 방법", "", None)

    def test_a_bgp_neighbor_is_added_by_these_steps(self):
        for sentence in ("BGP 네이버 추가 방법", "NSX BGP 피어 설정 방법", "BGP 피어 설정 방법", "BGP 이웃 구성 방법 알려줘"):
            with self.subTest(sentence):
                said = self.kb.answer(sentence, limit=1, max_chars=1500, lean=True)
                text = said["data"][0]["excerpt"]
                self.assertIn("p.3091 · Configure BGP", said["headline"])
                for step in ("Configure BGP Neighbors.", "Click Add BGP Neighbor.", "Remote AS number"):
                    self.assertIn(step, text)
                self.assertNotIn("Graceful", text)
                rest = self.kb.continue_from(said["_continue"], max_chars=1500)
                self.assertIn("For iBGP, enter the same AS number", str(rest["data"]))

    def test_witness_bandwidth(self):
        self.opens("p.2835 · Bandwidth and Latency Requirements", "감시 호스트 대역폭 요구사항", "vSAN 감시 호스트 대역폭 요구 사항은?",
                   "witness host bandwidth requirements")
        self.as_before("감시 호스트 요구사항", "감시 호스트 메모리 요구사항", "감시 호스트 대역폭 부족", "vMotion 대역폭 요구사항",
                       "2노드 클러스터 감시 호스트 대역폭 요구사항")

    def test_local_manager_is_added_as_a_location(self):
        self.opens("p.2771 · Add the First Instance Location", "로컬 매니저 등록 방법", "Local Manager 등록 방법", "글로벌 매니저에 로컬 매니저 등록 방법",
                   "how to register a local manager", "How do I add the NSX Local Manager to the Global Manager?")
        self.as_before("로컬 매니저 등록 해제 방법", "로컬 매니저 등록 확인 방법", "글로벌 매니저 등록 방법", "컴퓨트 매니저 등록 방법",
                       "how to remove a local manager", "how to add a local user")

    def test_log_partition(self):
        self.assertNotIn("KB 313077", self.opened("/storage/log 100% 해결 방법"))       # not in this folder: the ranking as it is
        self.as_before("/storage/seat 100% 해결 방법", "/storage/log 50% 해결 방법", "/storage/log 100% 방지 방법", "/storage/log 확장 방법",
                       "/storage/log postgres 100% 해결 방법", "/var/log 100% 해결 방법")

    def test_the_locked_file_as_vsphere_writes_it(self):
        for path in ("[ds01] web/web.vmdk", "[ds 01] my web/my web 1.vmdk", "[ds01]web/web-flat.vmdk", "<unspecified filename>", "/vmfs/volumes/ds01/web/web.vmdk"):
            for tail in ("", ".", " 해결 방법"):
                with self.subTest(path + tail):
                    self.assertEqual(page_of_sentence(f"Unable to access file {path} since it is locked{tail}")[0], "kb-313833")
        for sentence in ("Unable to access file [ds01] web/web.vmdk since it is locked by a backup", "Unable to access file [ds01] web/web.vmdk",
                         "Unable to access file web 1.vmdk since it is locked", "Unable to access file on [ds01] web.vmdk since it is locked",
                         "Unable to access file [ds01] web/web.vmdk since it is read only"):
            with self.subTest(sentence):
                self.assertEqual(page_of_sentence(sentence), ("", ""))

    def test_errors(self):
        for sentence in ("A general system error occurred", '"A general system error occurred." 해결 방법', "a general system error occurred 오류"):
            with self.subTest(sentence):
                said = self.kb.answer(sentence, limit=1, max_chars=1500, lean=True)
                self.assertEqual(said["data"], [])
                self.assertTrue(said["headline"].startswith(NOT_FOUND["headline"]))
                self.assertIn("뒤에 이어지는 오류 문구", said["headline"])
        self.opens(NOT_FOUND["headline"], "Unable to access file since it is locked", "Unable to access a file since it is locked.",
                   "Unable to access file vm1.vmdk since it is locked 해결 방법")
        for sentence in ("A general system error occurred: Failed to download VIB(s)", "A general system error occurred during vMotion",
                         "Unable to access file since it is locked by a backup", "Failed to lock the file", "NSX svc account is locked"):
            with self.subTest(sentence):
                self.assertEqual(page_of_sentence(sentence), ("", ""))
                self.assertFalse(self.opened(sentence).startswith(NOT_FOUND["headline"]))


if __name__ == "__main__":
    unittest.main()
