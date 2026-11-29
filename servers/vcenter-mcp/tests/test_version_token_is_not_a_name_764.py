"""A product version in a sentence is not an object name (#764 K-12).

"GPU Operator 를 v25.3.1 버전으로 올리기" was lifted as a host called
'v25.3.1' and answered "'v25.3.1' 이라는 이름의 호스트가 없습니다".
"""
import unittest

from vcenter_mcp import kb
from vcenter_mcp.turn_memory import name_in_sentence, names_to_compare


class TestVersionTokenIsNotAName(unittest.TestCase):
    def test_version_is_not_lifted(self):
        for text in ("GPU Operator 를 v25.3.1 버전으로 올리기",
                     "GPU Operator 를 v25.3.1-rc1 버전으로 올리기",
                     "vSphere 를 v8.0.3 으로 올리는 방법"):
            self.assertEqual(name_in_sentence(text), "", text)

    def test_real_names_still_lifted(self):
        self.assertEqual(name_in_sentence("bvx-dev 정보 알려줘"), "bvx-dev")
        self.assertEqual(name_in_sentence("esx09.rainbow.lab 상태 알려줘"), "esx09.rainbow.lab")
        self.assertEqual(name_in_sentence("v25.3.1 버전으로 bvx-dev 올리기"), "bvx-dev")

    def test_compare_skips_versions_only_where_versions_are_the_talk(self):
        self.assertEqual(names_to_compare("bvx-dev 를 v25.3.1 버전과 비교해줘"), [])
        self.assertEqual(names_to_compare("bvx-dev 과 ks-dsm 비교해줘"), ["bvx-dev", "ks-dsm"])

    def test_a_vm_named_like_a_version_is_still_a_name(self):
        # #819 QA Q819-1/2: golden images and app-version VMs are called v2.1-gold, v9.1-test, v1.2.3. Without a word about
        # versions in the sentence the token is the VM's name; "-test"·"-web" are no release tag.
        for text, name in (("v9.1-test 정보 알려줘", "v9.1-test"), ("v8.0.3-web 상태 알려줘", "v8.0.3-web"),
                           ("v1.2.3 상태 알려줘", "v1.2.3"), ("v25.3.1 정보 알려줘", "v25.3.1"),
                           ("v8-web 상태 알려줘", "v8-web"), ("v2.1-gold 업그레이드 상태", "v2.1-gold")):
            with self.subTest(text=text):
                self.assertEqual(name_in_sentence(text), name)
        self.assertEqual(names_to_compare("v1.2.3 과 v1.2.4 VM 비교"), ["v1.2.3", "v1.2.4"])


class TestVersionSentenceIsADocumentQuestion(unittest.TestCase):
    def test_v_prefixed_version_goes_to_documents_like_the_bare_one(self):
        for text in ("GPU Operator 를 v25.3.1 버전으로 올리기",
                     "GPU Operator 를 25.3.1 버전으로 올리기",
                     "GPU Operator 를 v25.3.1-rc1 버전으로 올리기"):
            self.assertTrue(kb.wants_kb(text), text)

    def test_a_named_host_beside_a_version_stays_live(self):
        self.assertFalse(kb.wants_kb("esx09 를 v25.3.1 로 올리기"))
        self.assertFalse(kb.wants_kb("v25 호스트 목록"))

    def test_a_vm_named_like_a_version_is_not_sent_to_the_documents(self):
        for text in ("v9.1-test 정보 알려줘", "v8.0.3-web 상태 알려줘", "v1.2.3 상태 알려줘", "v25.3.1 정보 알려줘"):
            with self.subTest(text=text):
                self.assertFalse(kb.wants_kb(text), text)


if __name__ == "__main__":
    unittest.main()
