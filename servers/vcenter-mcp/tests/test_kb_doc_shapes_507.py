"""#507 (159, 2026-11-11): four documents-have-it questions answered with this environment's tables.

    vCLS VM 이 없어졌어                                                  -> VM 15 of 108   (KB 376425)
    This feature is not supported with the current applied license ... -> NSX alarms     (KB 446503)
    PAIF 9.1 AI Kubernetes 블루프린트의 GPU Operator 버전 올리기          -> vGPU VMs       (KB 439984)
    EOS 4.22 지원 종료 언제야?                                           -> host uplinks   (Arista "End of Software Support")

None of the four has a live word the ladder reads as rows, except "vm이" in the first and "current" in the second, and
none has a document word, so rung 13 (nothing matched -> live) answered them. The tests hold the shapes that now go to
the documents and the neighbours that must not: a named object, a list, a word for now, the action itself.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_doc_shapes_507
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import kb as kbmod                      # noqa: E402
from vcenter_mcp.kb import KnowledgeBase, asks_gone_raise_or_end_of_support, wants_kb   # noqa: E402


class TestTheFourSentences(unittest.TestCase):
    def test_each_goes_to_the_documents(self):
        for sentence in ("vCLS VM 이 없어졌어",
                         "This feature is not supported with the current applied license 오류 NSX 9.1",
                         "PAIF 9.1 AI Kubernetes 블루프린트의 GPU Operator 버전 올리기",
                         "EOS 4.22 지원 종료 언제야?"):
            with self.subTest(sentence):
                self.assertTrue(wants_kb(sentence))


class TestAThingToldAsGone(unittest.TestCase):
    def test_with_a_term_of_its_own(self):
        for sentence in ("vCLS VM 이 없어졌어", "vCLS VM 이 사라졌어", "TPM 항목이 사라졌어", "vCLS 가 사라졌네"):
            with self.subTest(sentence):
                self.assertTrue(wants_kb(sentence))

    def test_a_bare_vm_may_ask_whether_it_is_still_there(self):
        for sentence in ("VM 이 없어졌어", "NSX 가 사라졌어", "ESXi 호스트가 사라졌어", "vSAN 데이터스토어가 없어졌어요"):     # the last one asks about a row of this environment (#526 admin QA P2-3)
            with self.subTest(sentence):
                self.assertFalse(wants_kb(sentence))

    def test_a_name_a_question_a_count_or_now_stays_live(self):
        for sentence in ("esx08 이 없어졌어", "ks-vro 가 사라졌어", "vCLS VM 이 없어졌어?", "vCLS VM 이 몇 대 없어졌어",
                         "현재 vCLS VM 이 없어졌어", "없어진 vCLS VM 목록"):
            with self.subTest(sentence):
                self.assertFalse(wants_kb(sentence))


class TestAnErrorMessagePastedAsItStands(unittest.TestCase):
    def test_the_products_own_refusals(self):
        for sentence in ("This feature is not supported with the current applied license",
                         "Operation is not allowed for the current user 오류",
                         "The selected cluster is not compatible with the current configuration",
                         "Feature is not licensed in this edition 에러 NSX"):
            with self.subTest(sentence):
                self.assertTrue(wants_kb(sentence))


class TestAVersionToRaise(unittest.TestCase):
    def test_the_how_to_forms(self):
        for sentence in ("PAIF 9.1 AI Kubernetes 블루프린트의 GPU Operator 버전 올리기", "ESXi 버전 올리는 법",
                         "vCenter 버전을 9.1 로 올리려면", "GPU Operator 버전 내리기"):
            with self.subTest(sentence):
                self.assertTrue(wants_kb(sentence))

    def test_a_kind_of_object_here_asks_which_rows(self):
        # #526 admin QA: "…올려야 하는 <객체>" asks which rows need it; they went to Tools p.93, KB 343840, NVIDIA pages
        for sentence in ("Tools 버전 올려야 하는 VM", "ESXi 버전 올려야 하는 호스트", "버전 올려야 할 호스트",
                         "NVIDIA 드라이버 버전 올려야 하는 호스트", "VM 버전 올리기 대상", "Edge 노드 버전 올려야 하는 것"):
            with self.subTest(sentence):
                self.assertFalse(asks_gone_raise_or_end_of_support(sentence))

    def test_the_action_itself_and_the_state_stay_live(self):
        # this server only reads: "올려줘" is neither a how-to nor a table, and the state of a version is the builds'
        for sentence in ("vCenter 버전 올려줘", "vCenter 버전이 어떻게 돼?", "esx08 버전 올리기", "현재 ESXi 버전 올리는 것 목록"):
            with self.subTest(sentence):
                self.assertFalse(wants_kb(sentence))


class TestTheEndOfSupport(unittest.TestCase):
    def test_a_products_support_ending(self):
        for sentence in ("EOS 4.22 지원 종료 언제야?", "ESXi 7.0 지원 종료일", "ESXi 7.0 EoL 언제", "vSphere 7 end of support date",
                         "Windows Server 2012 EOGS"):
            with self.subTest(sentence):
                self.assertTrue(wants_kb(sentence))

    def test_a_kind_of_object_here_asks_which_rows(self):
        # #526 admin QA: these went to KB 323246 (vGPU migration) / KB 343840 (esxcli patching) / NVIDIA pages
        for sentence in ("지원 종료된 ESXi 호스트 있어?", "지원 종료된 ESXi 호스트", "지원 종료된 버전 쓰는 호스트", "지원 종료 예정인 호스트",
                         "지원 종료된 Guest OS 쓰는 VM", "EoL 된 Edge 노드"):
            with self.subTest(sentence):
                self.assertFalse(asks_gone_raise_or_end_of_support(sentence))

    def test_this_environments_rows_and_a_stopped_service_stay_out(self):
        for sentence in ("지원 종료된 호스트 목록", "EOL 지난 VM 목록", "esx08 지원 종료 언제야", "현재 지원 종료된 장비",
                         "지원 종료된 NSX 알람 몇 건"):
            with self.subTest(sentence):
                self.assertFalse(wants_kb(sentence))


class TestAnArticleWhoseTitleIsTheSentence(unittest.TestCase):
    """The lean page opened on KB 439984's Resolution, which names none of the rare words (operator, paif); the steps that do
    are the next sections. `_misses_subject` withheld the page ("문서에서 찾지 못했습니다", the article under `next`)."""
    TITLE = "Updating GPU Operator Version in PAIF 9.1 VCFA AI Kubernetes Cluster Blueprints"

    def rows(self, kb_id="kb-439984", title=None):
        return [{"kb_id": kb_id, "title": title or self.TITLE, "section": "Resolution", "excerpt": "After running the wizard"}]

    def test_every_subject_word_of_the_sentence_is_in_the_title(self):
        kb = KnowledgeBase("")
        self.assertTrue(kb._titled_by("PAIF 9.1 AI Kubernetes 블루프린트의 GPU Operator 버전 올리기", self.rows()))
        self.assertTrue(kb._titled_by("GPU Operator 버전 올리기", self.rows()))

    def test_one_word_is_not_enough(self):
        # KB 317890: "hostd" rides every section of an article about a driver fix
        kb = KnowledgeBase("")
        rows = self.rows("kb-317890", "qedentv driver fix: hostd service entering non-responsive state")
        self.assertFalse(kb._titled_by("hostd 서비스 상태 확인하는 방법", rows))

    def test_with_a_corpus_only_its_rare_words_count(self):
        # #526 admin QA: "esxi" and "service" made the second word, and KB 317890 (qedentv driver fix, "... hostd service
        # entering non-responsive state") answered "ESXi hostd service 상태 확인 방법" with ★★★ -- the 10-26 case again
        kb = KnowledgeBase("")
        kb.sections = [object()]                                       # a loaded corpus: document frequencies exist
        kb._rare_subject = lambda request: {"hostd"}
        rows = self.rows("kb-317890", "ESXi 7.0.3 Qlogic qedentv driver: hostd service entering non-responsive state")
        for sentence in ("ESXi hostd service 상태 확인 방법", "hostd service 상태 확인하는 방법", "ESXi hostd 서비스 상태 확인하는 방법"):
            with self.subTest(sentence):
                self.assertFalse(kb._titled_by(sentence, rows))
        kb._rare_subject = lambda request: {"paif", "operator"}
        self.assertTrue(kb._titled_by("PAIF 9.1 AI Kubernetes 블루프린트의 GPU Operator 버전 올리기", self.rows()))

    def test_a_word_the_title_lacks(self):
        kb = KnowledgeBase("")
        self.assertFalse(kb._titled_by("GPU Operator 로그 위치 syslog", self.rows()))

    def test_a_manual_page_is_not_an_article(self):
        kb = KnowledgeBase("")
        self.assertFalse(kb._titled_by("GPU Operator 버전 올리기", self.rows("vcf91-123", self.TITLE)))


class TestWhatTheEnglishWordInFrontOfAGoneThingSays(unittest.TestCase):
    """#526 admin QA P2-3: about twenty "<English> ... 없어졌어" sentences went to the documents and only the vCLS one was right.
    In "vCLS VM 이 없어졌어" the English word names a component; in "GPU VM 이 없어졌어" it says which of this environment's VMs, and in
    "BGP 이웃이 사라졌어" the thing that is gone is one of this environment's own rows. Those ask whether it is still there."""

    def test_a_component_that_is_gone_goes_to_the_documents(self):
        for sentence in ("vCLS VM 이 없어졌어", "vCLS VM 이 사라졌어", "TPM 항목이 사라졌어"):
            with self.subTest(sentence):
                self.assertTrue(asks_gone_raise_or_end_of_support(sentence))

    def test_the_english_word_only_says_which_vm(self):
        # "GPU Operator 가 사라졌어" is the lookup too since #655 K-15 (admin decision 11-19).
        for sentence in ("GPU VM 이 없어졌어", "인벤토리에서 Windows VM 이 사라졌어", "Linux VM 이 사라졌어", "GPU Operator 가 사라졌어"):
            with self.subTest(sentence):
                self.assertFalse(asks_gone_raise_or_end_of_support(sentence))

    def test_a_row_of_this_environment_stays_live(self):
        for sentence in ("vSAN 데이터스토어가 사라졌어", "DVS 포트그룹이 사라졌어", "BGP 이웃이 사라졌어", "Edge 노드가 사라졌어", "DFW 규칙이 사라졌어",
                         "Critical 알람이 사라졌어", "vSphere Client 에서 메뉴가 없어졌어"):
            with self.subTest(sentence):
                self.assertFalse(asks_gone_raise_or_end_of_support(sentence))

    def test_the_same_sentence_in_other_endings(self):
        for sentence in ("vCLS VM 이 없어졌는데 어떻게 해?", "vCLS VM 이 없어졌어 왜?", "vCLS VM 이 없어졌어 KB 있어?", "vCLS VM 이 사라졌습니다",
                         "vCLS VM 이 안 보여"):
            with self.subTest(sentence):
                self.assertTrue(asks_gone_raise_or_end_of_support(sentence))
        self.assertFalse(asks_gone_raise_or_end_of_support("vCLS VM 이 없어졌어?"))     # asks whether it is


class TestAVersionWithADot(unittest.TestCase):
    def test_the_dot_of_a_version_number_does_not_end_the_phrase(self):
        # the example in the comment above _VERSION_RAISE: the "." of "9.1" cut the phrase off
        for sentence in ("ESXi 버전을 9.1 로 올리기", "GPU Operator 를 25.3.1 버전으로 올리기"):
            with self.subTest(sentence):
                self.assertTrue(asks_gone_raise_or_end_of_support(sentence))

    def test_a_name_with_eol_in_it_is_a_name(self):
        self.assertFalse(asks_gone_raise_or_end_of_support("eol-test 정보"))
        self.assertTrue(asks_gone_raise_or_end_of_support("ESXi 7.0 EoL"))



class TestTheGoneBranchSecondPass(unittest.TestCase):
    """#526 admin QA, second pass: a place the thing was gone from read as the thing ("vCLS VM 이 클러스터에서 사라졌어" -> the VM table
    instead of KB 376425), a product's own tail ("vCenter Server 에서 VM 이 사라졌어" -> KB 411266) read as a component's name, and
    the endings next to the five fixed ones were still the VM table."""

    def test_a_place_is_not_what_is_gone(self):
        for sentence in ("vCLS VM 이 클러스터에서 사라졌어", "클러스터에서 vCLS VM 이 사라졌어", "vCLS VM 이 데이터스토어에서 사라졌어",
                         "vCLS VM 이 클러스터 업그레이드 후 사라졌어", "vSAN 클러스터에서 vCLS VM 이 사라졌어", "ESXi 호스트에서 vCLS VM 이 사라졌어",
                         "vCLS VM 이 호스트 재부팅 후 사라졌어"):
            with self.subTest(sentence):
                self.assertTrue(wants_kb(sentence))

    def test_a_products_tail_is_the_product(self):
        for sentence in ("vCenter Server 에서 VM 이 사라졌어", "vCenter Server Appliance 에서 VM 이 사라졌어", "VCF Operations 에서 VM 이 사라졌어"):
            with self.subTest(sentence):
                self.assertFalse(asks_gone_raise_or_end_of_support(sentence))

    def test_the_endings_that_run_on(self):
        for sentence in ("vCLS VM 이 없어졌어 왜 그래?", "vCLS VM 이 없어졌는데 어떻게 하면 돼?", "vCLS VM 이 없어졌어. 원인이 뭐야?",
                         "vCLS VM 이 사라졌어요 왜 그런가요?", "vCLS VM 이 없어졌는데 관련 KB 있어?", "vCLS VM 이 사라졌는데 복구 방법 알려줘",
                         "vCLS VM 이 없어졌네요", "vCLS VM 이 왜 없어졌어?"):
            with self.subTest(sentence):
                self.assertTrue(wants_kb(sentence))
        self.assertFalse(wants_kb("vCLS VM 이 없어졌어?"))           # still asks whether it is there

class TestOnlyAKnownPartGoesToTheDocuments(unittest.TestCase):
    """#526 admin QA, second pass F2 (A chose: a name the documents do not know stays the live answer). The closed list of this
    environment's English object names could not end; the closed list of parts the documents know can."""

    def test_an_english_name_the_list_does_not_know_stays_live(self):
        for sentence in ("Resource Pool 이 사라졌어", "Storage Policy 가 사라졌어", "VMkernel 어댑터가 사라졌어", "vGPU 프로필이 사라졌어",
                         "Transport Zone 이 사라졌어", "Security Group 이 사라졌어", "IP Pool 이 사라졌어", "Load Balancer 가 사라졌어",
                         "Tanzu VM 이 없어졌어", "Photon VM 이 사라졌어", "Oracle DB VM 이 없어졌어", "NSX Manager 에서 Edge 가 사라졌어",
                         "vCenter Server 에서 VM 이 사라졌어"):
            with self.subTest(sentence):
                self.assertFalse(asks_gone_raise_or_end_of_support(sentence))

    def test_a_known_part_still_goes_to_the_documents(self):
        for sentence in ("vCLS VM 이 없어졌어", "vCLS VM 이 클러스터에서 사라졌어", "TPM 항목이 사라졌어", "vTPM 이 사라졌어"):
            with self.subTest(sentence):
                self.assertTrue(asks_gone_raise_or_end_of_support(sentence))



class TestThePartIsSearchedByItsName(unittest.TestCase):
    """#526 admin re-QA, R526-1: the hint a "gone" sentence's part gives the search (tale_part_hint)."""

    def test_vcls_and_vtpm_told_as_gone_get_their_hint(self):
        for sentence in ("vCLS VM 이 호스트 재부팅 후 사라졌어", "ESXi 호스트에서 vCLS VM 이 사라졌어", "vcls vm 이 없어졌어",
                         "vCLS VM 이 사라졌는데 복구 방법 알려줘"):
            with self.subTest(sentence):
                self.assertEqual(kbmod.tale_part_hint(sentence), "Missing vCLS VMs in Cluster")
        self.assertEqual(kbmod.tale_part_hint("vTPM 이 없어졌어"), "virtual Trusted Platform Module vTPM")

    def test_no_hint_for_another_part_or_another_question(self):
        for sentence in ("GPU Operator 가 사라졌어", "GPU VM 이 사라졌어", "Resource Pool 이 사라졌어", "vCLS 가 뭐야",
                         "vCLS VM 상태 보여줘"):
            with self.subTest(sentence):
                self.assertEqual(kbmod.tale_part_hint(sentence), "")


if __name__ == "__main__":
    unittest.main()
