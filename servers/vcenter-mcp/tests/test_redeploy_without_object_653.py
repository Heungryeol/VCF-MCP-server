"""#653 (159, 2026-11-15): "vCenter 재배포", "재배포", "재배포 어떻게 해?" name nothing that is redeployed. They opened p.6913
"Deploy a Supervisor with VPC Networking" -- the first page whose title says "Deploy". A sentence about nothing but the
action asks what is redeployed; one that names a subject goes on as before."""

from __future__ import annotations

import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from vcenter_mcp.kb import (REDEPLOY_ASK, REDEPLOY_ASK_CHIPS, REDEPLOY_ASK_OF, KnowledgeBase,   # noqa: E402
                        redeploy_named_product, redeploy_without_object)

NO_OBJECT = (
    "재배포", "vCenter 재배포", "NSX 재배포", "재배포 어떻게 해?", "재배포 방법 알려줘", "vCenter 재배포 방법",
    "재배포하는 법", "재배포 하려면?", "ESXi 호스트 재배포 절차 보여줘", "vCenter를 재배포하려면 어떻게 해?",
    "다시 배포하는 방법",
    # R667-2: a kind of page or a symptom is not a thing that is redeployed
    "재배포 오류", "재배포 가이드", "재배포 에러 코드", "재배포가 안 돼", "재배포 안 돼", "재배포 해야 하나요?", "재배포 문서",
    "재배포 매뉴얼", "재배포 실패 원인", "vCenter 재배포 오류",
    # 661-2 (second round): the other words of the same meaning (#667 QA R667R-1: 원인·이유·문제 for 오류)
    "재배포 오류 원인", "재배포 에러 원인", "재배포 문제 원인", "재배포 오류 이유", "재배포 에러 해결", "재배포 증상",
)
HAS_OBJECT = (
    "NSX Edge 재배포", "Edge 노드 재배포 왜 해야 돼?", "vCLS VM 재배포", "edge-01 재배포",
    "재배포 이력 보여줘", "Edge VM 재배포 절차", "엣지 재배포가 안돼", "TEP 재배포", "vCenter 인증서 교체 방법",
    "NSX 매니저 백업 설정 방법", "Edge 노드 재배포 방법", "재배포 후 TEP 터널이 안 떠",
    "edge-01 재배포가 안 돼", "Edge 노드 재배포 오류", "재배포 오류 난 노드 있어?", "재배포 가이드 TEP", "Edge 재배포 실패 원인",
)


def _page(title: str, body: str) -> bytes:
    return (f"<html><head><title>{title}</title></head><body><h1>{title}</h1><h2>Procedure</h2><p>{body}</p>"
            "</body></html>").encode()


PAGES = {
    "kb-100001.html": _page("Deploy a Supervisor with VPC Networking",
                            "Deploy the Supervisor: choose the network, then deploy the control plane VMs."),
    "kb-100002.html": _page("Redeploy an NSX Edge Node",
                            "To redeploy an NSX Edge node, open NSX Manager, select the node and choose Redeploy."),
}


class TestTheSentenceNamesNothingRedeployed(unittest.TestCase):

    def test_an_action_and_asking_words_only(self):
        for text in NO_OBJECT:
            self.assertTrue(redeploy_without_object(text), text)

    def test_any_subject_word_keeps_the_sentence_as_it_was(self):
        for text in HAS_OBJECT:
            self.assertFalse(redeploy_without_object(text), text)

    def test_no_redeploy_no_change(self):
        for text in ("", "NSX 알람 보여줘", "배포 방법", "vCenter 업그레이드 절차"):
            self.assertFalse(redeploy_without_object(text), text)


class TestAnotherEndingStillNamesNothing(unittest.TestCase):
    """#661 QA 661-A, #655 K-41: an ending the asking-word list does not hold left a word over, and each of these opened a page
    that only says Deploy (p.6913 / p.2491 / p.2768). Read by the search words instead: none is left once the action, the asking
    words and a product are out."""

    def test_the_endings_the_list_misses_are_asked_back(self):
        for text in ("재배포 어떻게 해요", "재배포는 어떻게 하는 건가요?", "재배포 방법이 궁금합니다", "재배포 하는 법 좀 알려줘",
                     "재배포 관련 문서", "재배포 절차 알려주실 수 있나요", "재배포 순서가 궁금해요", "NSX 재배포 방법이 궁금합니다"):
            with self.subTest(text):
                self.assertTrue(redeploy_without_object(text))

    def test_a_subject_or_a_state_sentence_is_not(self):
        for text in ("Edge 노드 재배포 방법이 궁금합니다", "vCLS 재배포 방법이 궁금합니다", "가상머신 재배포 방법", "OVA 재배포 방법",
                     "인증서 재배포 방법", "Witness 재배포 방법", "재배포 이력", "재배포 시 주의사항", "어제 재배포한 엣지"):
            with self.subTest(text):
                self.assertFalse(redeploy_without_object(text))


class TestTheAnswer(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.mkdtemp()
        with tarfile.open(os.path.join(cls.directory, "kb.tar"), "w") as archive:
            for name, data in PAGES.items():
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        cls.kb = KnowledgeBase(source=cls.directory, min_score=0.5).load()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.directory, ignore_errors=True)

    def test_a_sentence_about_nothing_asks_what_and_opens_no_page(self):
        for text, asked in (("재배포 어떻게 해?", REDEPLOY_ASK),
                            ("재배포", REDEPLOY_ASK),
                            ("vCenter 재배포 방법", REDEPLOY_ASK_OF.format(named="vCenter")),
                            ("NSX Manager 재배포 절차", REDEPLOY_ASK_OF.format(named="NSX Manager")),
                            ("호스트 재배포", REDEPLOY_ASK_OF.format(named="호스트"))):
            out = self.kb.answer(text)
            self.assertEqual(out["headline"], asked, text)
            self.assertEqual(out["data"], [], text)
            self.assertEqual(out["next"], REDEPLOY_ASK_CHIPS, text)
            self.assertIn("headline", out["note"])

    def test_a_product_the_person_named_is_asked_back_not_asked_for_again(self):
        # admin QA 661-1: "NSX Manager 재배포 절차" answered "무엇을 재배포하는지", though NSX Manager is what the person said.
        out = self.kb.answer("NSX Manager 재배포 절차")
        self.assertIn("NSX Manager", out["headline"])
        self.assertNotEqual(out["headline"], REDEPLOY_ASK)

    def test_the_named_product_is_what_was_typed(self):
        for text, named in (("NSX Manager 재배포 절차", "NSX Manager"), ("vCenter 재배포", "vCenter"),
                            ("호스트 재배포", "호스트"), ("ESXi 재배포 왜 해?", "ESXi"), ("재배포 어떻게 해?", ""),
                            ("vCenter VCSA vcenter 재배포", "vCenter VCSA")):
            self.assertEqual(redeploy_named_product(text), named, text)

    def test_the_chip_is_a_sentence_that_has_an_object(self):
        for chip in REDEPLOY_ASK_CHIPS:
            self.assertFalse(redeploy_without_object(chip), chip)

    def test_the_answer_is_a_private_copy(self):
        first = self.kb.answer("재배포 어떻게 해?")
        first["next"].append("x")
        first["used"]["marker"] = 1
        again = self.kb.answer("재배포 어떻게 해?")
        self.assertEqual(again["next"], REDEPLOY_ASK_CHIPS)
        self.assertNotIn("marker", again["used"])

    def test_a_sentence_with_a_subject_still_opens_its_page(self):
        out = self.kb.answer("NSX Edge 노드 재배포 방법")
        self.assertIn("Redeploy an NSX Edge Node", str(out.get("headline")) + str(out.get("data")))

    def test_the_followup_path_is_not_asked(self):
        # A continuation carries the document it continues (must_carry); the guard leaves it alone.
        out = self.kb.answer("재배포 어떻게 해?", must_carry="kb-100002")
        self.assertTrue(out is None or out.get("headline") != REDEPLOY_ASK)


if __name__ == "__main__":
    unittest.main()
