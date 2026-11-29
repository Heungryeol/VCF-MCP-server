"""#395/#397: Korean document questions whose words the glossary did not know.

Developer B asked 119 document questions by title (2026-11-09). With the loaded KB, "물리 NIC rx dropped 카운터 의미"
and "슈퍼 메트릭 내보내기·가져오기 방법" came back as "문서에서 해당 내용을 찾지 못했습니다" although KB 341594 and the
"Exporting and Importing a Super Metric" page are in the bundles; "ESXi root 비밀번호 분실 시 재설정 방법" opened an Edge
cluster networking page and "ESXi 관리 에이전트 재시작하는 법" a vSAN start-up page. The Korean words 카운터·내보내기·분실·
관리 에이전트 had no English side, so only the words around them were searched. Each English word here was measured
against the loaded vCenter index (the docs tooling scripts/ko_glossary.py propose): the rarest word that names the thing.

The unit tests run with no KB, so what is checked here is the glossary itself; the ranking with the eleven bundles
loaded is in the PR (seven of B's sentences open the article he named, three stay with the ranking: #395).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import kb as K                                 # noqa: E402


class TestTheGlossary(unittest.TestCase):
    def test_a_lost_password_says_forgotten(self):
        for word in ("분실", "잊어버"):
            self.assertEqual(K.KB_TERMS[word], "lost forgotten forgot", word)
        self.assertIn("forgotten", K.expand_kb_terms("ESXi root 비밀번호 분실 시 재설정 방법"))
        self.assertIn("forgotten", K.expand_kb_terms("vCenter root 비밀번호 잊어버렸어"))
        # "reset" is what the article does about it, not what the sentence says (#301): a reset word would also
        # pull every certificate and network reset page.
        self.assertNotIn("reset", K.expand_kb_terms("비밀번호 분실"))

    def test_the_management_agents_are_hostd_and_vpxa(self):
        for word in ("관리 에이전트", "관리에이전트"):
            self.assertEqual(K.KB_TERMS[word], "management agents hostd vpxa", word)
        self.assertIn("hostd", K.expand_kb_terms("ESXi 관리 에이전트 재시작하는 법"))

    def test_counters_export_import_capture_and_super_metrics(self):
        self.assertIn("counter", K.expand_kb_terms("물리 NIC rx dropped 카운터 의미"))
        self.assertNotIn("dropped", K.KB_TERMS["카운터"].split())       # the sentence's own word, not the glossary's
        got = K.expand_kb_terms("슈퍼 메트릭 내보내기·가져오기 방법")
        for english in ("super", "metric", "export", "import"):
            self.assertIn(english, got, english)
        self.assertIn("pktcap", K.expand_kb_terms("NSX 에서 패킷 캡처하는 법"))

    def test_clear_and_mapping_without_their_neighbours(self):
        self.assertEqual(K.KB_TERMS["지우"], "clear")
        self.assertIn("clear", K.expand_kb_terms("Recent Tasks 에 멈춘 작업 지우는 법"))
        for leak in ("stale", "hung", "remove"):
            self.assertNotIn(leak, K.KB_TERMS["지우"].split(), leak)
        self.assertEqual(K.KB_TERMS["매핑"], "mapping")
        self.assertIn("mapping", K.expand_kb_terms("VMware Tools 빌드 번호 매핑표"))

    def test_nothing_is_added_without_the_word(self):
        for english in ("forgotten", "hostd", "counter", "export", "import", "pktcap", "clear", "mapping"):
            self.assertNotIn(english, K.expand_kb_terms("데이터스토어 여유 공간 보여줘"), english)


if __name__ == "__main__":
    unittest.main()
