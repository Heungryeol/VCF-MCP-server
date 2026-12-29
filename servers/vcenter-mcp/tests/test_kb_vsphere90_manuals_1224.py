"""Three vSphere 9.0 books in kb/vcenter (2026-12-24): "HA Admission Control 이 뭐야?" opened p.8364 Configuring Remediation
Settings, for the loaded set had no page that says what admission control is.

The books are many short task pages, and unscoped they took questions other documents answer better (measured on 3,168
sentences): "스냅샷 통합이 안 될 때 방법" left KB 321365 for the menu path of Consolidate Snapshots, "ESXi 방화벽 규칙 설정 방법"
opened the firewall rule of a VM's serial port. Their words also moved the statistics every other section is weighed by, enough
to swap near ties between two documents outside the books. Both directions are held here, with the real bundle.
"""
import asyncio
import os
import shutil
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import demo_dryrun                                                       # noqa: E402
from vcenter_mcp import kb as K                                          # noqa: E402
from vcenter_mcp.config import Config                                    # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                              # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result                   # noqa: E402

KBDIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "kb", "vcenter"))
BUNDLE = os.path.join(KBDIR, "addon-vsphere90-manuals-20261224.tar.gz")
BOOKS = ("vsphere90ha", "vsphere90rm", "vsphere90vm")


class TestTheBooksHaveNamesAndSubjects(unittest.TestCase):
    def test_each_book_is_registered(self):
        for prefix in BOOKS:
            with self.subTest(prefix):
                self.assertRegex(K.MANUALS[prefix], r"^vSphere 9\.0 .+ 문서$")
                self.assertEqual(K.INVENTORY_GROUPS[prefix], "제품 문서")
                self.assertEqual(K.manual_prefix(prefix + "-some-page"), prefix)
        self.assertEqual(K.manual_prefix("vsphere90-enabling-jumbo-frames"), "vsphere90")

    def test_a_book_is_in_context_for_its_own_subject_only(self):
        for prefix, sentence in (("vsphere90ha", "HA Admission Control 이 뭐야?"), ("vsphere90ha", "Proactive HA 설정 방법"),
                                 ("vsphere90rm", "VM-호스트 선호도 규칙 만드는 방법"), ("vsphere90vm", "RDM 디스크 추가 방법")):
            with self.subTest(sentence):
                self.assertTrue(K.manual_in_context(prefix, sentence))
        for sentence in ("스냅샷 통합이 안 될 때 방법", "ESXi 방화벽 규칙 설정 방법", "What have we changed?", "Storage DRS 가 뭐야?"):
            for prefix in BOOKS:
                with self.subTest(sentence, prefix=prefix):
                    self.assertFalse(K.manual_in_context(prefix, sentence))

    def test_the_books_do_not_change_what_another_section_weighs(self):
        def weights(sections):
            base = K.KnowledgeBase()
            base.sections = [K.Section(kb_id=i, title=i, heading=h, text=t, source="x") for i, h, t in sections]
            base._index()
            return {(token, base.sections[p].kb_id): w for token, row in base._postings.items() for p, w in row.items()}
        others = [("kb-1", "Resolution", "Free the ramdisk space on the host and restart the time service."),
                  ("kb-2", "Cause", "The datastore of the virtual machine has no space left.")]
        books = [("vsphere90ha-admission-control", "Admission Control", "Admission control reserves host space for a restart."),
                 ("vsphere90vm-disks", "Disks", "A virtual machine disk takes space on the datastore. " * 9)]
        alone, together = weights(others), weights(others + books)
        self.assertEqual({k: w for k, w in together.items() if k[1].startswith("kb-")}, alone)
        self.assertGreater(together[("admission", "vsphere90ha-admission-control")], 0)

    def test_the_settings_are_searched_by_their_own_names(self):
        self.assertIn("automation", K.expand_kb_terms("DRS 자동화 수준 설정 방법"))
        self.assertIn("heartbeat", K.expand_kb_terms("하트비트 데이터스토어 설정 방법"))
        self.assertNotIn("heartbeat", K.expand_kb_terms("BFD 하트비트 간격"))


@unittest.skipUnless(os.path.isfile(BUNDLE), "kb/vcenter bundle not in this checkout")
class TestTheBooksInASmallFolder(unittest.TestCase):
    """The bundle beside one unrelated article (#1194): the books' own words were counted over the books' sections and weighed
    against a total that leaves the books out, so every such weight was negative and no page was found."""

    def test_the_books_still_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            shutil.copy(BUNDLE, folder)
            with open(os.path.join(folder, "kb-1.md"), "w", encoding="utf-8") as handle:
                handle.write("# Printer tray\n\n## Resolution\n\nOpen the printer tray, remove the jammed paper and close it.\n")
            with mock.patch.dict(os.environ, {"VC_KB_CACHE": os.path.join(folder, ".kb.json")}):
                small = K.KnowledgeBase(source=folder).load()
        self.assertEqual([t for t, row in small._postings.items() if min(row.values()) <= 0], [])
        for sentence, title in (("HA Admission Control 이 뭐야?", "vSphere HA Admission Control"),
                                ("Fault Tolerance 켜는 방법", "Turn On Fault Tolerance")):
            with self.subTest(sentence):
                out = small.answer(sentence, limit=2, max_chars=2400, lean=True) or {}
                self.assertIn(title, str(out.get("headline")))


@unittest.skipUnless(os.path.isfile(BUNDLE), "kb/vcenter bundle not in this checkout")
class TestWithTheLoadedDocuments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._saved = os.environ.get("VC_KB_CACHE")
        os.environ["VC_KB_CACHE"] = os.path.join(cls._tmp.name, "kb.json")
        demo_dryrun.build(2800)
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True, lean_tools=True,
                     turn_memory="none", kb_source=KBDIR, kb_response_chars=2400, kb_translate="all")
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        cls.service = ToolService(cfg, index, demo_dryrun.Rest())
        cls.service.vim = demo_dryrun.Vim()

    @classmethod
    def tearDownClass(cls):
        if cls._saved is None:
            os.environ.pop("VC_KB_CACHE", None)
        else:
            os.environ["VC_KB_CACHE"] = cls._saved
        cls._tmp.cleanup()

    def _headline(self, sentence):
        out = slim_result(asyncio.run(self.service.query(request=sentence, limit=20)))
        self.assertEqual(out.get("source"), "kb", out)
        return str(out.get("headline"))

    def test_the_books_answer_their_subjects(self):
        for sentence, title in (("HA Admission Control 이 뭐야?", "vSphere HA Admission Control"),
                                ("Admission Control 설정 방법", "Configure Admission Control"),
                                ("하트비트 데이터스토어 설정 방법", "Configure Heartbeat Datastores"),
                                ("Fault Tolerance 켜는 방법", "Turn On Fault Tolerance"),
                                ("VM-호스트 선호도 규칙 만드는 방법", "Create a VM-Host Affinity Rule"),
                                ("RDM 디스크 추가 방법", "Add an RDM Disk to a Virtual Machine")):
            with self.subTest(sentence):
                self.assertRegex(self._headline(sentence), rf"^vSphere 9\.0 .+ 문서 · {title}$")

    def test_other_documents_keep_their_questions(self):
        for sentence, ref in (("스냅샷 통합이 안 될 때 방법", "KB 321365"), ("스냅샷 통합 안 됨 조치 알려줘", "KB 410291"),
                              ("스냅샷 통합 방법 알려줘", "KB 344708"), ("ESXi 방화벽 규칙 설정 방법", "KB 318939"),
                              ("Storage DRS 가 뭐야?", "KB 320864"), ("vSphere 9.0 은 어디서 받아", "KB 401497"),
                              ("How to upgrade VMware Tools", "VMware Tools 12.5 문서"),
                              ("vCLS VM 이 없어졌어", "KB 376425"), ("ESXi ramdisk no space left on device 해결 방법", "KB 318352")):
            with self.subTest(sentence):
                self.assertTrue(self._headline(sentence).startswith(ref), self._headline(sentence))

    def test_ha_with_drs_opens_the_page_about_both(self):
        # Whatever word says "together" (#1194 QA M-1, N-2): the affinity-rules page has only "HA" and "DRS" to win on.
        for sentence in ("HA 와 DRS 같이 쓰는 방법", "HA 와 DRS 함께 사용하는 방법", "HA 와 DRS 를 같이 쓰면 어떻게 돼",
                         "HA 와 DRS 동시에 쓰는 방법", "HA 와 DRS 병행하는 방법", "HA 와 DRS 같이 적용하는 방법",
                         "HA 와 DRS 함께 운영하는 방법", "HA 와 DRS 함께 이용하는 방법", "HA 와 DRS 같이 두면 어떻게 돼",
                         "HA 와 DRS 차이가 뭐야", "FT 와 HA, DRS 같이 쓰는 방법"):
            with self.subTest(sentence):
                self.assertRegex(self._headline(sentence), r"HA and DRS Together$")
        self.assertIn("vSphere HA and DRS Affinity Rules", self._headline("HA 와 DRS 선호도 규칙을 함께 사용하는 방법"))

    def test_a_fault_on_a_cluster_with_both_keeps_its_article(self):
        # #1194 QA N-1: a rule on the sentence ("HA", "DRS" and "같이 쓰") took these to the page about using both.
        for sentence, ref in (("HA 와 DRS 같이 쓰는 클러스터에서 vCLS 오류 해결 방법", "KB 318191"),
                              ("HA 와 DRS 함께 쓰는데 vCLS 오류 원인", "KB 318191"),
                              ("HA 와 DRS 함께 사용 중 vCLS unhealthy 해결 방법", "KB 318191"),
                              ("HA 와 DRS 함께 쓰는 클러스터에서 HA 에이전트 오류 해결 방법", "KB 373078"),
                              ("HA 와 DRS 함께 사용하는 클러스터에서 HA 구성 실패 해결 방법", "KB 373078"),
                              ("HA 와 DRS 같이 쓰는데 vSphere HA virtual machine failover failed 해결 방법", "KB 316525"),
                              ("HA 와 DRS 같이 쓰는데 호스트 연결 끊김 해결 방법", "KB 344682"),
                              ("HA 켠 클러스터에서 유지보수 모드가 안 들어가는 원인", "KB 372329")):
            with self.subTest(sentence):
                self.assertTrue(self._headline(sentence).startswith(ref), self._headline(sentence))

    def test_a_page_about_a_side_feature_waits_for_its_name(self):
        # One sentence or more for each pair of MANUAL_OFF_PLATFORM: without the pair the named page opens.
        for sentence, page in (("HA 클러스터 업그레이드 방법", "Upgrading Hosts in a Cluster Using vSAN"),
                               ("DRS 자동화 수준 설정 방법", "Set the Automation Level for Datastore Clusters"),
                               ("DRS 자동화 수준 변경 방법", "Change Storage DRS Automation Level"),
                               ("DRS 마이그레이션 임계값 설정 방법", "Off-Hours Scheduling for Storage DRS"),
                               ("vCLS VM 이 뭐야?", "vCLS VM Anti-Affinity"),
                               ("데이터스토어 마운트 해제 방법", "Remove VMs or VM Templates"),
                               ("데이터스토어에서 마운트 해제하는 방법", "Remove VMs or VM Templates")):
            with self.subTest(sentence):
                self.assertNotIn(page, self._headline(sentence))
        self.assertIn("KB 371391", self._headline("데이터스토어 마운트 해제 방법"))
        # answer() withholds the page here either way, so the order of the search is what shows it.
        first = self.service.kb.search("vSphere HA 와 vSphere DRS 를 같이 쓰면 어떻게 돼")[0][0]
        self.assertEqual(first.heading, "Using vSphere HA and DRS Together")

    def test_every_page_of_the_bundle_is_loaded(self):
        with tarfile.open(BUNDLE) as bundle:
            names = [member.name[:-len(".md")] for member in bundle]
        self.assertEqual(names, sorted(set(names)))
        self.assertEqual([n for n in names if not self.service.kb.has(n)], [])
        self.assertEqual({K.manual_prefix(n) for n in names}, set(BOOKS))


if __name__ == "__main__":
    unittest.main()
