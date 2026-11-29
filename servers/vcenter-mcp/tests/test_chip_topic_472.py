"""#472: the offers under an answer name pages of the same topic.

  VCF 재부팅 절차 알려줘  -> p.4241 Shutdown and Startup, with the offer "p.4444 요약해줘": the disaster-recovery task list, a
      different chapter that shares "VMware Cloud Foundation" with the title the offer was searched by, and with no title
      for the reader to see that.
  스토리지 정책 생성 방법 -> p.2710, with the offer "Create vSAN Fault Domains (p.2710) 보여줘": another section of the page.
  스토리지 정책 목록      -> the policy list, with the offer "데이터스토어 목록 보여줘".

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_chip_topic_472
"""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import KnowledgeBase, _manual_name   # noqa: E402
from vcenter_mcp.tools import ToolService, fold_related   # noqa: E402

SHUTDOWN = "vcf91-shutdown-and-startup-of-vmware-cloud-foundation"
STARTUP = "vcf91-starting-up-vmware-cloud-foundation"
RECOVERY = "vcf91-disaster-recovery-task-library"


def _section(kb_id, heading):
    return types.SimpleNamespace(kb_id=kb_id, heading=heading)


class TestOffersKeepToTheChapter(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()
        self.here = "VCF 9.1 문서 p.4241"

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_page_of_another_chapter_is_not_a_neighbour(self):
        far = _section(RECOVERY, "Customize the Recovery Plan for VMware Cloud Foundation Operations (p.4444)")
        self.assertEqual(self.kb.neighbour(self.here, far), "")

    def test_the_page_itself_is_not_offered_twice(self):
        self.assertEqual(self.kb.neighbour(self.here, _section(SHUTDOWN, "Shutting Down VMware Cloud Foundation (p.4241)")), "")

    def test_a_page_of_the_chapter_comes_with_its_title(self):
        near = _section(STARTUP, "Starting Up VMware Cloud Foundation (p.4250)")
        self.assertEqual(self.kb.neighbour(self.here, near), "VCF 9.1 문서 p.4250 · Starting Up VMware Cloud Foundation")

    def test_an_article_has_no_page_to_measure(self):
        self.assertEqual(self.kb.neighbour(self.here, _section("kb-800000", "Resolution")), "KB 800000")

    def test_a_manual_without_page_numbers_comes_with_its_title(self):
        # Main (#458) gave the summary chip of a vSphere 9.0 page its title: that manual cites only "vSphere 9.0 문서", and
        # "vSphere 9.0 문서 요약해줘" summarised whatever the phrase searched to. The neighbour offer keeps that.
        page = _section("vsphere90-enable-jumbo-frames-for-a-vmkernel-adapter", "Enable Jumbo Frames for a VMkernel Adapter")
        got = self.kb.neighbour("vSphere 9.0 문서", page)
        self.assertEqual(got, "vSphere 9.0 문서 · Enable Jumbo Frames for a VMkernel Adapter")
        self.assertEqual(self.kb.neighbour_offer(got, page, True),
                         "vSphere 9.0 문서 · Enable Jumbo Frames for a VMkernel Adapter 요약해줘")
        self.assertEqual(self.kb.neighbour_offer(got, page, False),
                         "summarize vSphere 9.0 문서 · Enable Jumbo Frames for a VMkernel Adapter")


class TestTopicWords(unittest.TestCase):

    def test_the_product_family_and_the_actions_name_no_topic(self):
        words = KnowledgeBase._topic_words("스토리지 정책 생성 방법 VMware Cloud Foundation")
        self.assertIn("storage", words)
        self.assertIn("policy", words)
        for word in ("create", "vmware", "cloud", "foundation"):
            self.assertNotIn(word, words)

    def test_the_plural_is_the_singular(self):
        self.assertIn("backup", KnowledgeBase._topic_words("Start or Schedule Backups"))
        self.assertIn("backup", KnowledgeBase._topic_words("NSX 매니저 백업을 하려면 어떻게 해"))


class TestTheNeighbourOfferOpensThatPage(unittest.TestCase):
    """#482 admin QA (159, 2026-11-11): the offer "VCF 9.1 문서 p.4254 · Start VCF Management Services 요약해줘" answered
    "VCF 9.1 문서 p.4250 · 개요 · 절 23개" -- a page reference with 요약해줘 summarizes the document the page sits in, so the
    reader who chose one page got the outline. The offer names the page's title and number, which opens that section."""

    STARTUP = ("<html><head><title>Starting Up</title></head><body>"
               "<h2>Starting Up VMware Cloud Foundation (p.4250)</h2><p>Start the management components in this order after a shutdown.</p>"
               "<h2>Start the vCenter Instance (p.4252)</h2><p>Power on the vCenter appliance of the management domain first.</p>"
               "<h2>Start VCF Management Services (p.4254)</h2><p>Start the VCF management services from the fleet management "
               "appliance after vCenter.</p></body></html>")

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        files = {STARTUP + ".html": self.STARTUP}
        for n in range(200):   # filler, so the words are not all rare
            files[f"kb-8{n:05d}.html"] = (f"<html><head><title>Datastore note {n}</title></head><body><h2>Datastore note {n}"
                                          f"</h2><p>Review datastore {n} capacity.</p></body></html>")
        with tarfile.open(os.path.join(self.dir, "kb.tar"), "w") as archive:
            for name, body in files.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()
        self.page = next(s for s in self.kb.sections if "(p.4254)" in s.heading)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_manual_page_is_offered_by_its_title_and_number(self):
        other = self.kb.neighbour("VCF 9.1 문서 p.4250", self.page)
        self.assertEqual(self.kb.neighbour_offer(other, self.page, True), "Start VCF Management Services (p.4254) 보여줘")
        self.assertEqual(self.kb.neighbour_offer(other, self.page, False), "show Start VCF Management Services (p.4254)")

    def test_the_offer_opens_that_page_and_not_the_outline(self):
        other = self.kb.neighbour("VCF 9.1 문서 p.4250", self.page)
        out = self.kb.answer(self.kb.neighbour_offer(other, self.page, True), limit=1, max_chars=2800)
        self.assertEqual([row.get("section") for row in out.get("data") or []][:1], ["Start VCF Management Services (p.4254)"])
        # what the old offer did: the document's outline
        old = self.kb.answer(f"{other} 요약해줘", limit=1, max_chars=2800)
        self.assertIn("개요", str(old.get("headline")))

    def test_an_article_keeps_its_summary(self):
        article = _section("kb-800000", "Resolution")
        self.assertEqual(self.kb.neighbour_offer("KB 800000", article, True), "KB 800000 요약해줘")
        self.assertEqual(self.kb.neighbour_offer("KB 800000", article, False), "summarize KB 800000")


class TestAnotherManualIsNoNeighbour(unittest.TestCase):
    """#482 admin QA (third): a manual without page numbers has no distance to measure, so the pages of another manual came as its
    neighbours -- "MTU 변경 방법" on a vSphere 9.0 page offered p.2097 "Edge Node" of the VCF 9.1 documentation."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_page_of_another_manual_is_not_offered_under_a_page_without_numbers(self):
        other = _section("vcf91-nsx-edge-node-requirements", "Edge Node Requirements (p.2097)")
        self.assertEqual(self.kb.neighbour("vSphere 9.0 문서", other), "")

    def test_nor_under_a_numbered_page_of_another_manual(self):
        other = _section("vsphere90-enable-jumbo-frames-for-a-vmkernel-adapter", "Enable Jumbo Frames for a VMkernel Adapter")
        self.assertEqual(self.kb.neighbour("VCF 9.1 문서 p.4241", other), "")

    def test_a_page_of_the_same_manual_stays(self):
        other = _section("vsphere90-enable-jumbo-frames-for-a-vmkernel-adapter", "Enable Jumbo Frames for a VMkernel Adapter")
        self.assertEqual(self.kb.neighbour("vSphere 9.0 문서", other), "vSphere 9.0 문서 · Enable Jumbo Frames for a VMkernel Adapter")

    def test_an_article_stays_under_any_page_and_a_page_under_an_article(self):
        self.assertEqual(self.kb.neighbour("vSphere 9.0 문서", _section("kb-800000", "Resolution")), "KB 800000")
        near = _section(STARTUP, "Starting Up VMware Cloud Foundation (p.4250)")
        self.assertEqual(self.kb.neighbour("KB 800000", near), "VCF 9.1 문서 p.4250 · Starting Up VMware Cloud Foundation")

    def test_the_manual_a_reference_cites(self):
        self.assertEqual(_manual_name("VCF 9.1 문서 p.4241"), "VCF 9.1 문서")
        self.assertEqual(_manual_name("VCF 9.1 문서"), "VCF 9.1 문서")
        self.assertEqual(_manual_name("vSphere 9.0 문서 · Enable Jumbo Frames"), "vSphere 9.0 문서 · Enable Jumbo Frames")
        self.assertEqual(_manual_name("KB 391932"), "")
        self.assertEqual(_manual_name(""), "")


class TestTheOffersOfAPage(unittest.TestCase):
    """#482 admin QA (third): the outline of a page offers the sections on it, and the policy question offers no vSAN fault domains."""

    def _kb(self, files):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        for n in range(200):   # filler, so the words are not all rare
            files[f"kb-8{n:05d}.html"] = (f"<html><head><title>Datastore note {n}</title></head><body><h2>Datastore note {n}"
                                          f"</h2><p>Review datastore {n} capacity.</p></body></html>")
        with tarfile.open(os.path.join(root, "kb.tar"), "w") as archive:
            for name, body in files.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        return KnowledgeBase(source=root, min_score=0.5).load()

    def _offers(self, kb, kb_id, headline, request):
        out = kb._offer_next({"ok": True, "_article": kb_id, "headline": headline, "data": []}, request, 0)
        return out.get("next") or []

    def test_the_first_step_of_a_shutdown_comes_with_its_outline(self):
        kb = self._kb({SHUTDOWN + ".html": (
            "<html><head><title>Shutdown</title></head><body>"
            "<h2>Shut Down a Workload Domain (p.4241)</h2><p>Shut down the workload domains before the management domain.</p>"
            "<h2>Shut Down the Management Domain (p.4244)</h2><p>Shut down the management domain after the workload domains.</p>"
            "<h2>Shut Down VCF Automation (p.4245)</h2><p>Shut down VCF Automation first.</p></body></html>")})
        offers = self._offers(kb, SHUTDOWN, "VCF 9.1 문서 p.4241 · 개요 · 절 3개", "VCF 종료 절차 목차 보여줘")
        # "종료" is shutdown, the title says "Shut Down": on the page being mapped that is no reason to leave it out
        self.assertIn("Shut Down a Workload Domain (p.4241) 보여줘", offers)

    def test_a_section_about_something_else_is_still_not_the_next_question_of_a_page(self):
        kb = self._kb({"vcf91-vsan-storage-policy.html": (
            "<html><head><title>Policy</title></head><body>"
            "<h2>Create and Assign a New Default Storage Policy for vSAN ESA (p.2710)</h2><p>Create the storage policy.</p>"
            "<h2>Create vSAN Fault Domains (p.2710)</h2><p>Create fault domains for the vSAN cluster.</p></body></html>")})
        head = "VCF 9.1 문서 p.2710 · Create and Assign a New Default Storage Policy for vSAN ESA"
        for request in ("스토리지 정책 생성 방법", "vSAN 스토리지 정책 만드는 법"):
            with self.subTest(request=request):
                self.assertNotIn("Create vSAN Fault Domains (p.2710) 보여줘", self._offers(kb, "vcf91-vsan-storage-policy", head, request))

    def test_vsan_names_no_topic_of_its_own(self):
        self.assertNotIn("vsan", KnowledgeBase._topic_words("vSAN 스토리지 정책 만드는 법"))
        self.assertIn("policy", KnowledgeBase._topic_words("vSAN 스토리지 정책 만드는 법"))


class TestTheRelatedOffersOpenTheirPage(unittest.TestCase):
    """#482 admin QA (second): "VCF 9.1 문서 p.9058 · <제목> 요약해줘" summarizes the document the page sits in -- 3 of 53 such
    chips opened their page. The title with its number opens it (`<제목> (p.N) 보여줘`)."""

    RELATED = ["VCF 9.1 문서 p.9058 · Create the Storage Policy Server Connection", "KB 318352 · Resolution",
               "vSphere 9.0 문서 · Enable Jumbo Frames for a VMkernel Adapter"]

    def test_a_numbered_manual_page_is_offered_by_title_and_number(self):
        result = {"related": list(self.RELATED)}
        fold_related(result, "스토리지 정책 생성 방법", 0)
        self.assertEqual(result["next"], ["Create the Storage Policy Server Connection (p.9058) 보여줘", "KB 318352 요약해줘",
                                         "vSphere 9.0 문서 · Enable Jumbo Frames for a VMkernel Adapter 요약해줘"])
        self.assertNotIn("related", result)

    def test_in_english(self):
        result = {"related": list(self.RELATED)}
        fold_related(result, "how do I create a storage policy", 0)
        self.assertEqual(result["next"][0], "show Create the Storage Policy Server Connection (p.9058)")
        self.assertEqual(result["next"][1], "summarize KB 318352")

    def test_the_offer_is_not_made_twice(self):
        result = {"related": list(self.RELATED[:1]), "next": ["Create the Storage Policy Server Connection (p.9058) 보여줘"]}
        fold_related(result, "스토리지 정책 생성 방법", 0)
        self.assertEqual(result["next"], ["Create the Storage Policy Server Connection (p.9058) 보여줘"])


class TestTheSummaryChipNamesThePage(unittest.TestCase):
    """#482 admin QA (third): "vSphere 9.0 문서 요약해줘" opened KB 401497's outline -- that manual cites only its name. The chip
    carries the title (`_summary_target`), the same as the offers under the answer itself."""

    def _offers(self, headline):
        kb = types.SimpleNamespace(available=lambda: True, search=lambda *a, **k: [])
        fake = types.SimpleNamespace(kb=kb, config=types.SimpleNamespace(max_response_chars=0), _answer_gist=None)
        result = {"ok": True, "source": "kb", "headline": headline, "more": "no"}
        ToolService._at_least_two(fake, result, "MTU 변경 방법")
        return result.get("next") or []

    def test_a_manual_without_page_numbers_comes_with_its_title(self):
        self.assertIn("vSphere 9.0 문서 · Enable Jumbo Frames for a VMkernel Adapter 요약해줘",
                      self._offers("vSphere 9.0 문서 · Enable Jumbo Frames for a VMkernel Adapter"))

    def test_the_label_of_the_continued_page_is_not_part_of_the_title(self):
        self.assertIn("vSphere 9.0 문서 · Enable Jumbo Frames for a VMkernel Adapter 요약해줘",
                      self._offers("vSphere 9.0 문서 · Enable Jumbo Frames for a VMkernel Adapter (이어서)"))

    def test_a_numbered_page_and_an_article_keep_their_reference(self):
        self.assertIn("VCF 9.1 문서 p.4250 요약해줘", self._offers("VCF 9.1 문서 p.4250 · Starting Up VMware Cloud Foundation"))
        self.assertIn("KB 318352 요약해줘", self._offers("KB 318352 · Resolution"))


if __name__ == "__main__":
    unittest.main()
