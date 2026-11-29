"""Issue #632 (159, main 5fe0fef, 11-14): "NSX Edge 노드 재배포" came back as "'NSX Edge 노드 재배포' 이름의 트랜스포트 노드(은)는
없습니다" -- the model called nsx_query with the sentence, once with the same sentence in `name` as well.

Two things:
  1. 재배포 is a task named as a noun, like 교체·갱신·업그레이드, and was not in _DOC_WORDS: the sentence fell to the
     transport-node table (without `name`) or to a node of that name (with it). It is a document word now, and
     KB_TERMS reads it as redeploy, so the page is "Redeploy an NSX Edge Node" (배포 alone opened "Deploy an NSX
     Edge Cluster"). A live word still wins: "재배포된 엣지 노드 목록" stays the table.
  2. `name` that is the whole sentence (two words or more, a Korean word in it) is no name: query drops it at the door.
     "esx01" or "Windows Server 2019" typed alone with the same `name` keeps it.

Narrowed after the admin QA of #637 (637-1/2/3/6), back to main where the PR had changed a sentence for the worse:
  - the sentence in `name` goes only when the sentence asks a document or names an object of its own ("esx08 정보
    알려줘"); an object's own Korean name ("웹 세그먼트", "운영망") in both places stays a name;
  - 재배포 asks a document only at the end of the sentence or before a how-to tail (방법·절차·하는·하려·해줘·해주·순서·
    어떻게); a word that says it is done, under way or on record ("됐어", "중이야", "이력", "결과", "끝?") makes it a
    question about this one's state, as on main. Nor is redeploy inside a name ("vm-redeploy") a document word.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_task_noun_632
"""
from __future__ import annotations

import asyncio
import re
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                     # noqa: E402
from vcenter_mcp import kb                             # noqa: E402
from vcenter_mcp.config import Config                  # noqa: E402
from vcenter_mcp.spec_index import ApiIndex            # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result  # noqa: E402

PAGES = {
    "vcf91-redeploy-an-nsx-edge-node.html": (
        "Redeploy an NSX Edge Node",
        "You can redeploy an NSX Edge node to replace a failed or corrupted edge node VM. The redeployment keeps the "
        "node identity and its configuration."),
    "vcf91-deploy-an-nsx-edge-cluster.html": (
        "Deploy an NSX Edge Cluster",
        "Deploy an NSX Edge cluster to provide routing and network services. Each edge node of the cluster is deployed "
        "as a virtual machine."),
    # "deploy" is in thousands of pages of the real set and vCenter also reads 배포 as deploy (spec_index KO_TERMS), so
    # with the two pages above alone it outweighed redeploy and the cluster page led (#637 admin QA, 637-6). Three more
    # deploy pages give it the weight it has in the real set, where the answer is "Redeploy an NSX Edge Node" (kb-line).
    "vcf91-deploy-a-supervisor.html": (
        "Deploy a Supervisor",
        "Deploy a Supervisor on a vSphere cluster to run Kubernetes workloads. The deployment creates the control plane "
        "VMs."),
    "vcf91-deploy-an-ovf-template.html": (
        "Deploy an OVF or OVA Template",
        "Deploy a virtual machine from an OVF or OVA template stored on a local file system or a URL."),
    "vcf91-deploy-a-vm-from-a-template.html": (
        "Deploy a Virtual Machine from a Template",
        "Deploying a virtual machine from a template creates a virtual machine that is a copy of the template."),
}


def _tar(directory):
    with tarfile.open(os.path.join(directory, "vcf91.tar"), "w") as archive:
        for name, (title, text) in PAGES.items():
            data = f"<html><head><title>{title}</title></head><body><h2>{title}</h2><p>{text}</p></body></html>".encode()
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


class TestRedeployIsADocumentWord(unittest.TestCase):

    def test_a_task_noun_asks_a_document(self):
        for sentence in ("NSX Edge 노드 재배포", "엣지 노드 재배포", "Edge 노드 재배포", "edge-01 재배포"):  # English reads as on main (R637-G3; it still opens p.3859)
            with self.subTest(sentence):
                self.assertTrue(kb.wants_kb(sentence))

    def test_a_live_word_still_wins(self):
        self.assertFalse(kb.wants_kb("재배포된 엣지 노드 목록"))

    def test_the_task_asked_for_stays_a_document(self):
        # The how-to tails the PR fixed (#637 admin QA): these keep p.3859.
        for sentence in ("Edge 노드 재배포 방법", "Edge 노드 재배포 하는 법", "Edge 노드 재배포 하려면", "Edge 노드 재배포 해줘",
                         "Edge VM 재배포 절차"):
            with self.subTest(sentence):
                self.assertTrue(kb.wants_kb(sentence))

    def test_redeploy_said_done_or_under_way_is_no_document_word(self):
        # 637-2: "재배포" was a substring, so whether it happened -- by a node's name, or the Edge table -- went to the
        # page. Main answered these from the node; they read as if 재배포 were not a document word.
        for sentence in ("edge-node-01 재배포 됐어?", "edge-node-01 재배포 완료됐어?", "edge-node-01 노드 재배포 끝났어?",
                         "엣지 노드 재배포 중이야?", "edge-01 재배포 이력", "재배포 중인 Edge 노드 있어?", "재배포 진행 중인 엣지",
                         "edge-01 재배포 했어?", "edge-01 재배포 되었어?", "edge-01 재배포 여부", "재배포된 엣지 노드 있어?"):
            with self.subTest(sentence):
                self.assertFalse(kb.wants_kb(sentence))

    def test_redeploy_asks_a_document_only_at_the_end_or_before_a_how_to_tail(self):
        # 637R-1: the tails that say "done" were a list (#644) and the next state questions got through. It is the other way
        # round now: any word after 재배포 that is not a how-to tail makes it a question about this one's state.
        for sentence in ("edge-01 재배포됨?", "재배포 결과", "재배포 성공했어?", "재배포 언제 했어?", "재배포 다 됐어?",
                         "재배포 하고 있어?", "재배포 끝?", "엣지 노드 재배포 진행상황", "edge-01 재배포 진행상황",
                         "Edge 노드 재배포 언제 끝나?", "Edge 노드 재배포 담당자"):
            with self.subTest(sentence):
                self.assertFalse(kb.wants_kb(sentence))
        for sentence in ("NSX Edge 노드 재배포", "NSX Edge 노드 재배포?", "Edge 재배포 순서", "Edge 재배포 어떻게 해", "Edge 재배포 해주세요"):
            with self.subTest(sentence):
                self.assertTrue(kb.wants_kb(sentence))

    def test_a_progress_question_is_not_a_how_to(self):
        # 637R2-2: the tail "하는" took "재배포하는 중이야?" too. Only 하는 + 법·방법·절차·순서 is a how-to.
        for sentence in ("edge-01 재배포하는 중이야?", "재배포 하는 중인 엣지", "재배포하는 엣지 노드 있어?"):
            with self.subTest(sentence):
                self.assertFalse(kb.wants_kb(sentence))
        for sentence in ("Edge 노드 재배포 하는 법", "Edge 노드 재배포하는 방법", "Edge 노드 재배포 하는 절차"):
            with self.subTest(sentence):
                self.assertTrue(kb.wants_kb(sentence))

    def test_the_glossary_reads_redeploy_only_where_it_is_asked(self):
        # 637R2-1: a state question never reached wants_kb, but its glossary term "redeploy" lifted the search score over the floor
        # for a clear match (29.3 -> 42.7, floor 36) and the strong-match path opened KB 435668. Not asked, the term is held back and
        # the sentence expands as on main; asked (the end of the sentence, a how-to tail), it is the page's word.
        for sentence in ("어제 재배포한 엣지", "재배포 진행 중인 엣지", "재배포 대기 중인 엣지", "edge-01 재배포 상태", "edge-01 재배포 로그",
                         "edge-01 재배포하는 중이야?"):
            with self.subTest(sentence):
                self.assertNotIn("redeploy", kb.expand_kb_terms(sentence))
                self.assertFalse(kb.redeploy_asked(sentence))
        for sentence in ("NSX Edge 노드 재배포", "Edge 노드 재배포 방법", "Edge 노드 재배포 하는 법", "엣지 노드 재배포 어떻게 해?"):
            with self.subTest(sentence):
                self.assertIn("redeploy", kb.expand_kb_terms(sentence))
                self.assertTrue(kb.redeploy_asked(sentence))

    def test_a_document_question_by_another_word_keeps_the_term(self):
        # Admin fix to 637R2: these ask for a page with another word (wants_kb) while 재배포 itself is not at the end or before a
        # how-to tail. Holding the term back on redeploy_asked alone sent them back to main's "Deploy an NSX Edge Cluster".
        for sentence in ("NSX Edge 노드 재배포 가이드", "Edge 노드 재배포는 어떻게 해?", "Edge 노드 재배포를 하는 방법", "Edge 노드 재배포 문서",
                         "Edge 노드 재배포 명령어", "Edge 노드 재배포 요구사항"):
            with self.subTest(sentence):
                self.assertTrue(kb.wants_kb(sentence))
                self.assertFalse(kb.redeploy_asked(sentence))
                self.assertIn("redeploy", kb.expand_kb_terms(sentence))

    def test_a_cause_or_a_symptom_does_not_get_the_term(self):
        # #667 review R667R-1: the words that must not get the term cannot be listed (실패 and 안 돼 were, 오류·에러·문제·이유 got through);
        # the term goes to a sentence that has a word asking for a page, and cause or symptom wording is not one.
        for sentence in ("재배포 오류 원인", "재배포 에러 원인", "재배포 문제 원인", "재배포 오류 이유", "Edge 노드 재배포 오류",
                         "Edge 노드 재배포 에러 원인", "edge-01 재배포 실패했어?", "Edge 노드 재배포 실패 원인", "재배포가 안 돼",
                         "엣지 재배포가 계속 실패해"):
            with self.subTest(sentence):
                self.assertNotIn("redeploy", kb.expand_kb_terms(sentence))

    def test_failure_domain_and_failover_are_no_trouble_words(self):
        # R667 note 1: "fail" inside failure domain / failover is not a failed redeploy; the term is still not given (no page asked for).
        for sentence in ("Edge 노드 재배포 failure domain", "Edge 노드 재배포 failover"):
            with self.subTest(sentence):
                self.assertNotIn("redeploy", kb.expand_kb_terms(sentence))

    def test_redeploy_inside_a_name_is_no_document_word(self):
        # 637-3: "vm-redeploy" is a VM's name; "redeploy" counts only as a word of its own.
        for sentence in ("vm-redeploy", "vm-redeploy 어디 있어?", "edge-redeploy-01 정보", "redeploy01 정보"):
            with self.subTest(sentence):
                self.assertFalse(kb.wants_kb(sentence))

    def test_said_of_something_else_it_is_no_document_word_and_not_read_as_redeploy(self):
        # (#637 independent QA R637-G1) 재배포 at the end of any sentence was a document word and read "redeploy": "Tier-0 재배포"
        # left the Tier-0 table for p.2539 Redeploy VCF Identity Broker, "OVA 재배포 방법" p.6686 Deploy the OVA for p.3943.
        others = ("Tier-0 재배포", "인증서 재배포", "로드밸런서 재배포", "VDS 재배포", "도메인 재배포", "esx-01.corp.local 재배포",
                  "웹 서버 VM 재배포", "Avi 컨트롤러 재배포", "vCLS VM 재배포", "knowledge 재배포")
        for sentence in others:
            with self.subTest(sentence):
                self.assertFalse(kb.wants_kb(sentence))
        for sentence in others + ("OVA 재배포 방법", "Witness 재배포 방법", "esx01 재배포 방법", "Supervisor 재배포 방법",
                                  "vCenter Server 어플라이언스 재배포 방법"):
            with self.subTest(sentence):
                self.assertNotIn("redeploy", kb.expand_kb_terms(sentence))
        # The things measured to have a page for it: Edge and transport nodes, an NSX Manager node, a virtual machine written out.
        for sentence in ("NSX Edge 노드 재배포", "엣지 노드 재배포", "Edge 전송 노드 재배포", "NSX Manager 노드 재배포", "가상머신 재배포",
                         "edge-01 재배포"):
            with self.subTest(sentence):
                self.assertTrue(kb.wants_kb(sentence))
                self.assertIn("redeploy", kb.expand_kb_terms(sentence))

    def test_read_as_redeploy(self):
        self.assertIn("redeploy", kb.KB_TERMS["재배포"])


class TestNameThatIsTheSentence(unittest.TestCase):

    def test_whole_sentence(self):
        self.assertTrue(kb.name_is_the_sentence("NSX Edge 노드 재배포", "NSX Edge 노드 재배포"))
        self.assertTrue(kb.name_is_the_sentence("nsx edge  노드 재배포", "NSX Edge 노드  재배포"))

    def test_a_name_is_kept(self):
        for name, request in (("esx01", "esx01"), ("Windows Server 2019", "Windows Server 2019"), ("edge-01", "edge-01 상태"),
                              ("", "NSX Edge 노드 재배포"), ("NSX Edge 노드", "NSX Edge 노드 재배포")):
            with self.subTest(name=name, request=request):
                self.assertFalse(kb.name_is_the_sentence(name, request))

    def test_an_objects_own_korean_name_is_kept(self):
        # 637-1: an object can be called "웹 세그먼트" or "운영망"; the same in `name` and the sentence is that object, as
        # on main. One word stays a name even when it is a document word ("재배포").
        for name in ("웹 세그먼트", "운영망", "DB 백업 서버 VM 상태", "엣지 노드 02", "재배포"):
            with self.subTest(name=name):
                self.assertFalse(kb.name_is_the_sentence(name, name))

    def test_the_sentence_goes_when_it_asks_a_document_or_names_its_object(self):
        # #632 and the #508/#509 sentences ask a document; "esx08 정보 알려줘" names esx08 in the sentence itself.
        for sentence in ("NSX Edge 노드 재배포", "vCLS VM 이 없어졌어", "vCenter 인증서 갱신", "EOS 4.22 지원 종료 언제야?",
                         "esx08 정보 알려줘"):
            with self.subTest(sentence):
                self.assertTrue(kb.name_is_the_sentence(sentence, sentence))


class TestThroughQuery(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        self.svc = SERVICE(self.dir)
        self.assertTrue(self.svc.kb.available())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, sentence, name=""):
        return slim_result(asyncio.run(self.svc.query(request=sentence, name=name, limit=15)))

    def test_the_redeploy_page_with_or_without_the_sentence_as_name(self):
        for name in ("", "NSX Edge 노드 재배포"):
            with self.subTest(name=name):
                out = self._ask("NSX Edge 노드 재배포", name)
                # A document, not "no_match" / "이름의 객체가 없습니다" -- and the redeploy page, not the cluster one
                # (637-6: "NSX Edge" alone did not tell the two apart).
                self.assertEqual(out.get("source"), "kb", out)
                self.assertIn("Redeploy an NSX Edge Node", str(out.get("headline")), out)

    def test_whether_it_is_being_redeployed_is_not_the_page(self):
        # 637-2/637-3: main had no document for these; the PR opened p.3859.
        for sentence in ("재배포 중인 Edge 노드 있어?", "vm-redeploy 어디 있어?", "vm-redeploy"):
            with self.subTest(sentence):
                self.assertNotEqual(self._ask(sentence).get("source"), "kb")

    def test_a_vm_named_in_korean_is_not_answered_with_every_vm(self):
        # 637-1: "DB 백업 서버 VM 상태" in both `name` and the sentence. The PR dropped the name and showed 20 of 188 VMs,
        # unfiltered -- the kind of list a model reads as an answer (#508). Main looked the name up and said there is none.
        vm = demo_dryrun.VMS[4]
        before = vm["name"]
        vm["name"] = "DB 백업 서버"
        try:
            out = self._ask("DB 백업 서버 VM 상태", "DB 백업 서버 VM 상태")
        finally:
            vm["name"] = before
        self.assertIn("이름의 객체가 없습니다", str(out.get("headline")), out)

    def test_a_sentence_that_names_its_host_answers_the_host(self):
        # The sentence in `name` too, but it names esx08: the host's summary, not "no host called 'esx08 정보 알려줘'".
        out = self._ask("esx08 정보 알려줘", "esx08 정보 알려줘")
        self.assertIn("esx08.rainbow.lab", str(out.get("headline")), out)


def SERVICE(directory):
    demo_dryrun.build(2800)
    config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True, lean_tools=True,
                    turn_memory="global", kb_source=directory, kb_min_score=0.5)
    index = ApiIndex()
    index.add_spec(demo_dryrun.SPEC, "vcenter")
    service = ToolService(config, index, demo_dryrun.Rest())
    service.vim = demo_dryrun.Vim()
    return service


KBDIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "kb", "vcenter"))


@unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)),
                     "kb/vcenter bundle not in this checkout")
class TestWithTheLoadedDocuments(unittest.TestCase):
    """With the real bundles (admin re-QA of #637): the tail "하는" took "재배포하는 중이야?" as a how-to and vCenter
    opened p.3859 where main said no_match (637R2-2); on NSX the same glossary term lifted state questions over the
    strong-match floor (637R2-1). Only the documents show which page a sentence opens."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._saved = os.environ.get("VC_KB_CACHE")
        os.environ["VC_KB_CACHE"] = os.path.join(cls._tmp.name, "kb.json")

    @classmethod
    def tearDownClass(cls):
        if cls._saved is None:
            os.environ.pop("VC_KB_CACHE", None)
        else:
            os.environ["VC_KB_CACHE"] = cls._saved
        cls._tmp.cleanup()

    def _service(self):
        demo_dryrun.build(2800)
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True, lean_tools=True,
                     turn_memory="none", kb_source=KBDIR, kb_response_chars=2400, kb_translate="all")
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        service = ToolService(cfg, index, demo_dryrun.Rest())
        service.vim = demo_dryrun.Vim()
        return service

    def _ask(self, sentence, name=""):
        # A fresh service per sentence, as the model's calls on separate turns: no article left open by the one before.
        return slim_result(asyncio.run(self._service().query(request=sentence, name=name, limit=20)))

    def test_a_state_question_opens_no_document(self):
        for sentence in ("edge-01 재배포하는 중이야?", "재배포 하는 중인 엣지", "재배포하는 엣지 노드 있어?", "엣지 노드 재배포하는 중",
                         "어제 재배포한 엣지", "재배포 진행 중인 엣지", "edge-01 재배포 상태"):
            with self.subTest(sentence):
                self.assertNotEqual(self._ask(sentence).get("source"), "kb")

    def test_a_cause_or_a_symptom_keeps_main_s_page_and_not_the_supervisor_one(self):
        # #667 review R667R-1 and note 2: vCenter has no KB 435668, so these sentences were never a risk here, but the same words lost
        # p.3859 with them -- vCenter answers them as main does, and not with the Supervisor page (p.6913) the term used to open.
        # They name no Edge: an Edge node's failed redeploy is the test below (#655 K-30).
        for sentence in ("재배포 오류 원인", "재배포 에러 원인", "재배포 문제 원인", "재배포 오류 이유"):
            with self.subTest(sentence):
                out = self._ask(sentence)
                self.assertNotIn("Deploy a Supervisor", str(out.get("headline")), out)
                self.assertNotIn("Redeploy an NSX Edge Node", str(out.get("headline")), out)

    def test_an_edge_node_that_failed_or_may_be_redeployed_opens_the_redeploy_page(self):
        # #655 K-30 (#667 R667-1·3): main opened p.3071 An Attempt to Create a Virtual Machine Fails, KB 389239, p.2773 Deploy an NSX
        # Edge Cluster and, for "해도 돼?/해야 돼?", p.1386 Edge Core Service Design. p.3859 carries the prerequisites, when a node can
        # be redeployed (MPA Disconnected) and error 78006.
        for sentence in ("edge-01 재배포 실패했어?", "Edge 노드 재배포 실패 원인", "edge-01 재배포 왜 실패했어?", "엣지 재배포가 계속 실패해",
                         "edge-01 재배포가 안 돼", "Edge 노드 재배포 오류", "Edge 노드 재배포해도 돼?", "edge-01 재배포해야 돼?",
                         "ks-edge01 노드 재배포 실패"):
            with self.subTest(sentence):
                out = self._ask(sentence)
                self.assertEqual(out.get("source"), "kb", out)
                self.assertIn("Redeploy an NSX Edge Node", str(out.get("headline")), out)

    def test_a_failed_edge_redeploy_opens_on_what_to_check_not_on_the_payload_sample(self):
        # Review R804-3 (PR #804): the page was right and the excerpt was one line of its API payload sample,
        # `"is_overridden": false, "failure_domain_id": "4fc1..."` -- "fail" matched inside the JSON key.
        for sentence in ("edge-01 재배포 실패했어?", "Edge 노드 재배포 실패 원인", "Edge 재배포 실패", "오늘 Edge 재배포가 실패했어",
                         "NSX 업그레이드 후 Edge 재배포 실패"):
            with self.subTest(sentence):
                out = self._ask(sentence)
                self.assertIn("Redeploy an NSX Edge Node", str(out.get("headline")), out)
                first = "\n".join(str(row.get("excerpt", "")) for row in (out.get("data") or [])[:1])
                self.assertNotIn("failure_domain_id", first, out)
                self.assertIsNone(re.search(r'"[a-z_]+"\s*:', first), out)
                self.assertIn("node_deployment_state value is MPA Disconnected, you can proceed to redeploy", first, out)

    def test_a_redeploy_of_something_else_does_not_open_a_deploy_page(self):
        # (#637 independent QA R637-G1) These opened whichever page says Deploy or Redeploy in its title.
        for sentence in ("Tier-0 재배포", "인증서 재배포", "로드밸런서 재배포", "도메인 재배포", "웹 서버 VM 재배포", "esx-01.corp.local 재배포",
                         "OVA 재배포 방법", "esx01 재배포 방법", "Witness 재배포 방법", "Supervisor 재배포 방법"):
            with self.subTest(sentence):
                head = str(self._ask(sentence).get("headline"))
                for wrong in ("Identity Broker", "Supervisor with", "Troubleshoot OVA", "Securing VCF Automation"):
                    self.assertNotIn(wrong, head)
        self.assertIn("p.6686 · Deploy the OVA", str(self._ask("OVA 재배포 방법").get("headline")))

    def test_the_document_questions_open_the_redeploy_page(self):
        for sentence, name in (("NSX Edge 노드 재배포", ""), ("NSX Edge 노드 재배포", "NSX Edge 노드 재배포"), ("Edge 노드 재배포 방법", ""),
                               ("Edge 노드 재배포 하는 법", ""), ("엣지 노드 재배포 어떻게 해?", ""), ("Edge 노드 재배포 문서", ""),
                               ("NSX Edge 노드 재배포 가이드", ""), ("Edge 노드 재배포는 어떻게 해?", ""), ("Edge 노드 재배포를 하는 방법", ""),
                               ("Edge 노드 재배포 명령어", ""), ("Edge 노드 재배포 요구사항", "")):
            with self.subTest(sentence, name=name):
                out = self._ask(sentence, name)
                self.assertEqual(out.get("source"), "kb", out)
                self.assertIn("Redeploy an NSX Edge Node", str(out.get("headline")), out)


class TestTheEdgeRedeployHint(unittest.TestCase):
    """#655 K-30: an Edge node's redeploy is searched with p.3859's own title -- only for a document question, and only when
    재배포 is said of one Edge node (not its cluster, a gateway's edge or a redeploy refused)."""

    def test_an_edge_node_s_redeploy_gets_the_page_title(self):
        for sentence in ("edge-01 재배포 실패했어?", "Edge 노드 재배포해도 돼?", "엣지 재배포 매뉴얼", "ks-edge01 노드 재배포 실패",
                         "Edge VM 재배포 절차"):
            with self.subTest(sentence):
                self.assertEqual(kb.edge_redeploy_hint(sentence), kb.EDGE_REDEPLOY_HINT)

    def test_anything_else_gets_no_hint(self):
        for sentence in ("엣지 클러스터 재배포 방법", "T0 게이트웨이 엣지 재배포", "재배포 없이 엣지 복구하는 방법", "Tier-0 재배포",
                         "NSX Manager 노드 재배포 방법", "가상머신 재배포 방법", "재배포 오류 원인", "어제 재배포한 엣지", "Edge 노드 상태"):
            with self.subTest(sentence):
                self.assertEqual(kb.edge_redeploy_hint(sentence), "")


class TestAFailedEdgeRedeployIsNotAPayloadLine(unittest.TestCase):
    """Review R804-3: "실패" is searched as fail/failure and the only "failure" on p.3859 is the JSON key failure_domain_id of its
    payload sample, so the failure sentences opened the right page on `"is_overridden": false, "failure_domain_id": ...`."""

    def test_only_a_hinted_failure_sentence_is_read_so(self):
        hint = kb.EDGE_REDEPLOY_HINT
        for sentence in ("edge-01 재배포 실패했어?", "Edge 노드 재배포 실패 원인", "오늘 Edge 재배포가 실패했어"):
            with self.subTest(sentence):
                self.assertTrue(kb.edge_redeploy_failed(f"{sentence} ({hint})"))
                self.assertFalse(kb.edge_redeploy_failed(sentence))
        for sentence in ("Edge 노드 재배포해도 돼?", "엣지 재배포 매뉴얼"):
            with self.subTest(sentence):
                self.assertFalse(kb.edge_redeploy_failed(f"{sentence} ({hint})"))

    def test_the_check_lines_lead_and_a_payload_line_never_does(self):
        text = ("Redeployment through the API is recommended when an NSX Edge node has been lost due to storage corruption. " * 6
                + "\n" + '"is_overridden": false, "failure_domain_id": "4fc1e3b0", "resource_type": "TransportNode", "id": "9f34"\n'
                + "If the node_deployment_state value is MPA Disconnected, you can proceed to redeploy the NSX Edge node.\n"
                + "If node_deployment_state is Node Ready, NSX Manager displays an error 78006.\n"
                + "Retrieve the placement parameters and management network settings for the node. " * 6)
        section = kb.Section(kb_id="vcf91-redeploy-an-nsx-edge-node", title="vcf91", heading="Redeploy an NSX Edge Node (p.3859)",
                             text=text, source="t")
        shown = kb.KnowledgeBase(source="/nonexistent").excerpt(section, f"edge-01 재배포 실패했어? ({kb.EDGE_REDEPLOY_HINT})", 300)
        self.assertTrue(shown.startswith("If the node_deployment_state value is MPA Disconnected"), shown)
        self.assertNotIn("failure_domain_id", shown)


class TestRedeployIsSaidOfItsObject(unittest.TestCase):
    """#637 independent QA 2, R637-G2: the target words were searched in the whole sentence, so a place or a modifier, another
    product's manager node, letters inside a name and "가상 머신" written apart opened Deploy pages again."""

    def test_the_object_of_the_redeploy_is_the_target(self):
        from vcenter_mcp.kb import redeploy_target
        for q in ("NSX Edge 노드 재배포", "NSX Edge 노드 재배포 방법", "Edge 노드 재배포 해 주세요", "edge-node-01 재배포 방법",
                  "NSX Edge 노드를 재배포하려면", "edge-01 재배포", "Edge VM 재배포 절차", "엣지 클러스터 재배포 방법",
                  "edge01 노드 재배포 방법", "Edge 전송 노드 재배포", "NSX Manager 노드 재배포 방법", "가상머신 재배포"):
            with self.subTest(q):
                self.assertTrue(redeploy_target(q))

    def test_a_word_that_is_not_the_object_is_no_target(self):
        from vcenter_mcp.kb import redeploy_target
        for q in ("SDDC 매니저 노드 재배포 방법", "VCF Operations 매니저 노드 재배포", "가상 머신 재배포 하는 방법", "ks-edge01 재배포",
                  "edge01 재배포 명령어", "Edge 클러스터에 있는 Tier-0 재배포", "T0 게이트웨이 엣지 재배포", "ESXi transport node 재배포",
                  "Edge 업링크 재배포", "NSX Manager 노드의 인증서 재배포", "esx-edge-01 VM 재배포", "transport node profile 재배포",
                  "엣지 노드 TEP 재배포", "엣지 노드 재배포 없이 복구하는 방법", "Edge 노드 재배포 하지 않고 해결 방법",
                  "Tier-0 재배포", "OVA 재배포 방법", "How to redeploy vCenter",
                  # R637-G3: English, and a transport node that is not an Edge's, read as on main.
                  "redeploy edge node", "redeploy vCenter on the edge site", "did the edge node redeploy finish?",
                  "virtual machine redeploy", "ESXi 호스트의 transport node 재배포", "ESX transport node 재배포",
                  "host-01 transport node 재배포", "transport node 재배포 방법"):
            with self.subTest(q):
                self.assertFalse(redeploy_target(q))


if __name__ == "__main__":
    unittest.main()
