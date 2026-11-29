"""서버 안에 넣어 둔 Broadcom KB 를 읽어 답하는 경로.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb
"""
from __future__ import annotations

import asyncio
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.config import Config                    # noqa: E402
from vcenter_mcp.kb import KnowledgeBase, wants_kb       # noqa: E402
from vcenter_mcp.spec_index import ApiIndex              # noqa: E402
from vcenter_mcp.tools import ToolService, wire_len      # noqa: E402
from vcenter_mcp.turn_memory import TurnMemory           # noqa: E402

SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
    "/api/vcenter/vm": {"get": {"operationId": "list_vm", "summary": "list vm",
                                "parameters": [],
                                "responses": {"200": {"description": "ok"}}}},
}}

ARTICLE = """<html><head><title>Snapshot retention guidance</title></head>
<body>
<h1>Snapshot retention guidance</h1>
<p>Intro paragraph that is long enough to be indexed as a real section.</p>
<h2>How long to keep a snapshot</h2>
<p>A snapshot should not be kept longer than 72 hours. Delta files grow with
every write and a long-lived snapshot slows the virtual machine down and can
fill the datastore. Consolidate the snapshot after the change is verified.</p>
<h2>Removing an old snapshot</h2>
<p>Delete the snapshot from the vSphere Client and wait for consolidation to
finish before starting another operation on that virtual machine.</p>
</body></html>"""

UPGRADE = """# ESXi upgrade requirements

## Supported upgrade paths
An ESXi host must be running version 7.0 or later before it can be upgraded in
place. Check the interoperability matrix for the exact build combination.
"""


def build_tar(directory: str) -> None:
    """두 편짜리 KB 묶음을 만든다. 경로 탈출 멤버도 하나 섞어 둔다."""
    path = os.path.join(directory, "kb-public-2026-08.tar")
    with tarfile.open(path, "w") as archive:
        for name, body in (("kb-2150152.html", ARTICLE),
                           ("kb-78193.md", UPGRADE),
                           # 이 둘은 색인되면 안 되는 것들이다.
                           ("../escape.html", ARTICLE),
                           ("logo.png", "not text")):
            data = body.encode()
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


class TestLoading(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_archive_is_read_without_unpacking_it(self):
        self.assertTrue(self.kb.available())
        self.assertEqual(self.kb.documents, 2)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "kb-2150152.html")))

    def test_a_path_escape_member_is_refused(self):
        # '../escape.html' 이 색인되면 아카이브가 서버 밖을 가리킬 수 있다는 뜻이다.
        self.assertNotIn("escape", " ".join(s.kb_id for s in self.kb.sections))
        self.assertGreaterEqual(self.kb.skipped, 2)      # 경로 탈출 + png

    def test_headings_become_sections(self):
        headings = {s.heading for s in self.kb.sections}
        self.assertIn("How long to keep a snapshot", headings)

    def test_no_source_means_the_feature_is_simply_off(self):
        empty = KnowledgeBase(source="").load()
        self.assertFalse(empty.available())
        self.assertEqual(empty.status(), {"enabled": False})


class TestSearching(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_it_finds_the_section_that_answers_the_question(self):
        out = self.kb.answer("스냅샷은 얼마나 오래 두어도 괜찮아?")
        self.assertIsNotNone(out)
        self.assertEqual(out["data"][0]["kb_id"], "kb-2150152")
        self.assertIn("72 hours", out["data"][0]["excerpt"])

    def test_an_unrelated_question_gets_nothing(self):
        self.assertIsNone(self.kb.answer("배관 수리 방법"))

    def test_the_answer_says_it_came_from_a_document(self):
        out = self.kb.answer("ESXi upgrade requirements")
        self.assertEqual(out["source"], "kb")
        self.assertIn("Documentation held on this server", out["note"])

    def test_a_whole_article_asked_by_number_comes_in_one_answer_when_the_admin_allows(self):
        # Issue #94 item 5: "KB 344682 전문 보여줘" came as the first page and four "나머지 보여줘" presses.
        # With VC_KB_FULL_CHARS the whole article is one page as large as that; 0 (default) pages as before.
        self.kb.full_chars = 0
        paged = self.kb.answer("KB 2150152 전문 보여줘", max_chars=600, lean=True)
        self.assertEqual(paged.get("more"), "yes")
        self.kb.full_chars = 20_000
        whole = self.kb.answer("KB 2150152 전문 보여줘", max_chars=600, lean=True)
        text = "".join(r.get("excerpt", "") for r in whole["data"])
        self.assertIsNone(whole.get("more"))
        self.assertIn("72 hours", text)
        self.assertGreater(len(text), 400)                       # past the 600 cap's page, uncut
        self.assertIn("every `excerpt` exactly as written", whole["note"])
        plain = self.kb.answer("KB 2150152 보여줘", max_chars=600, lean=True)    # not asked whole: pages as before
        self.assertEqual(plain.get("more"), "yes")
        self.assertNotIn("line by line", whole["note"])          # one note, not "as it is" + "translate line by line" (QA F3)
        self.kb.full_chars = 300                                 # too small: it pages, and the note says so
        cut = self.kb.answer("KB 2150152 전문 보여줘", max_chars=600, lean=True)
        self.assertEqual(cut.get("more"), "yes")
        self.assertIn("Longer than", cut["note"])
        # A part, a digest, a translation or "전문가" is not the article whole (QA F4).
        self.kb.full_chars = 20_000
        for q in ("KB 2150152 전체 절차 중 2단계만", "KB 2150152 전문 한국어로 번역해줘", "KB 2150152 전문가 의견",
                  "KB 2150152 처음부터 끝까지 요약"):
            self.assertNotIn("whole article", (self.kb.answer(q, max_chars=600, lean=True) or {}).get("note", ""), q)
        self.assertIn("whole article", self.kb.answer("KB 2150152 원문 보여줘", max_chars=600, lean=True)["note"])

    def test_a_kb_number_the_model_put_in_name_is_not_an_object(self):
        # 159 10-31 02:08: name="344682" sent "KB 344682 전문 보여줘" to the cluster lookup (not_found) and the
        # model re-asked without the 전문 word. The number is dropped from `name` and the article answers.
        import asyncio
        import demo_dryrun
        svc = demo_dryrun.build(cap=2800)
        svc.kb = self.kb
        self.kb.full_chars = 20_000
        out = asyncio.run(svc.query(request="KB 2150152 전문 보여줘", name="2150152"))
        self.assertIsNone(out.get("error"))
        self.assertEqual(out["source"], "kb")
        self.assertIn("72 hours", "".join(r.get("excerpt", "") for r in out["data"]))
        # Only the number itself is dropped: a VM named beside the article keeps its name (QA on #159).
        kept = asyncio.run(svc.query(request="KB 2150152 보고 bvx-testvm01 스냅샷 확인", name="bvx-testvm01"))
        self.assertNotEqual(kept.get("source"), "kb")

    def test_the_excerpt_stays_small_enough_to_send(self):
        out = self.kb.answer("snapshot retention")
        self.assertLess(wire_len(out), 2_800)


class TestRouting(unittest.TestCase):
    """문서 질문과 이 환경의 상태를 묻는 질문을 가르는 자리."""

    def test_document_questions(self):
        for text in ("스냅샷을 며칠까지 두는 게 권장이야?",
                     "vSphere 8 업그레이드 절차 알려줘",
                     "KB 2150152 알려줘",
                     "ESXi 호환성 요구사항이 뭐야?"):
            self.assertTrue(wants_kb(text), text)

    def test_live_questions_never_go_to_the_documents(self):
        # 이쪽이 문서로 새면 고객은 자기 환경의 숫자 대신 일반론을 받는다.
        for text in ("VM 목록 보여줘", "데이터스토어 여유 공간 보여줘",
                     "각 호스트의 CPU 사용량 요약해줘",
                     "스냅샷 있는 VM 이랑 며칠 됐는지 보여줘",
                     "bvx-testvm01 전원 상태 알려줘",
                     # "is there an error right now" is this environment's alarms, not a document
                     # (A's review of #134/#146, 2026-10-30: "NSX 에 오류 난 거 있어?" opened KB 327765).
                     "NSX 에 오류 난 거 있어?", "vCenter 에 에러 있어?", "지금 장애 발생했어?",
                     # the thing named instead of 거 (#253: the KB answered "문서에서 해당 내용을 찾지 못했습니다")
                     "오류 난 VM 있어?", "에러 난 VM 있어?", "문제 있는 가상 머신 있어?",
                     # where a live alarm is, even with an alert name that reads as an error phrase (A's L1 on #150)
                     "Datastore is running out of disk space 이 알람이 어떤 데이터 스토어에서 발생하지?",
                     "알람이 어디서 발생했어?"):
            self.assertFalse(wants_kb(text), text)
        self.assertTrue(wants_kb("Datastore is running out of disk space 알람 조치 방법"))   # its article, still
        for text in ("알람이 어떤 원인으로 발생하는지 설명", "알람이 어떤 KB 에 있어?",
                     "NSX Manager 인증서 만료 알림이 어디서 발생하는지 문서 찾아줘",           # the article (QA on #152)
                     # a pasted error line with "오류가 났어" is its KB, not a live question (A's H1 on #152)
                     "Failed to lock the file 오류가 났어", "Failed to lock the file 오류가 났어 해결 방법",
                     "Unable to connect to the MKS 에러 있어 해결 방법", "FQXSPPW0002L 오류 떴어"):
            self.assertTrue(wants_kb(text), text)
        for text in ("이 오류는 왜 나?", "NSX 오류 해결 방법", "세그먼트 생성이 안 돼",
                     "오류 난 VM 해결 방법", "오류 난 VM 원인 알려줘"):
            self.assertTrue(wants_kb(text), text)                  # a why, a how-to and a symptom stay documents

    def test_a_question_about_how_a_feature_behaves_is_a_document(self):
        # sweep test questions (2026-11-02): a difference, a role, a mechanism, "is it supported", "can the other
        # VMs use it" are documentation even with live nouns in them -- the first went to the VM list, the
        # vGPU one to the GPU hosts.
        for text in ("VM 에 CPU Reservation 을 설정하면 예약된 자원을 다른 VM 이 쓸 수 있어?",
                     "CPU Reservation, Limit, Shares 의 차이는?",
                     "Reservation 은 CPU 사용량을 강제로 유지하는 기능인가, 아니면 최소 자원을 보장하는 기능인가?",
                     "NAT 환경에서 Cross vCenter vMotion 이 지원돼?",
                     "Legacy Cloud Proxy 와 Unified Cloud Proxy 차이",
                     "vSphere Replication 어플라이언스 역할과 복제 데이터 경로",
                     "vGPU 와 DirectPath I/O 드라이버 차이",
                     "vSphere API 로 복제·재해복구 기능 제공돼?"):
            self.assertTrue(wants_kb(text), text)
        # A named object keeps the live comparison; the agent's own role is the instructions', not a document's.
        for text in ("esx09 와 esx10 차이 보여줘", "sc-fill01 VM 이 켜져 있어?", "ks-mgmt-cl01 에 VM 몇 대 더 올릴 수 있어?",
                     "너의 역할은?", "데이터스토어 여유 공간 보여줘"):
            self.assertFalse(wants_kb(text), text)


class FakeClient:
    async def send(self, prepared):
        return 200, [{"vm": "vm-1", "name": "example-01"}], {}

    async def health(self):
        return {"reachable": True}


class TestInsideTheQueryPath(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")
        config = Config(vc_host="vc", vc_user="u", vc_password="p",
                        max_response_chars=2_800, kb_source=self.dir,
                        kb_min_score=0.5)
        self.svc = ToolService(config, index, FakeClient())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_document_question_is_answered_from_the_documents(self):
        out = asyncio.run(self.svc.query(
            request="스냅샷을 며칠까지 두는 것이 권장이야?"))
        self.assertEqual(out.get("source"), "kb")
        self.assertEqual(out["used"]["source"], "knowledge-base")

    def test_an_inventory_question_still_goes_to_the_api(self):
        out = asyncio.run(self.svc.query(request="VM 목록 보여줘"))
        self.assertNotEqual(out.get("source"), "kb")
        self.assertTrue(out.get("ok"))

    def test_a_named_object_never_goes_to_the_documents(self):
        out = asyncio.run(self.svc.query(request="업그레이드 절차",
                                         name="example-01"))
        self.assertNotEqual(out.get("source"), "kb")

    def test_server_info_reports_what_was_loaded(self):
        info = asyncio.run(self.svc.server_info())
        self.assertTrue(info["knowledge_base"]["enabled"])
        self.assertEqual(info["knowledge_base"]["documents"], 2)


class TestTheIndexCache(unittest.TestCase):
    """문서가 수천 편이면 매 기동마다 다시 짓는 값이 비싸다.

    에어갭 고객은 문제가 났을 때 서비스를 자주 재시작한다. 파일이 그대로면
    지난번 색인을 그대로 쓴다.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_second_load_reuses_the_first(self):
        first = KnowledgeBase(source=self.dir, min_score=0.5).load()
        self.assertTrue(os.path.exists(os.path.join(self.dir, ".kb-index.json")))
        second = KnowledgeBase(source=self.dir, min_score=0.5).load()
        self.assertEqual(len(second.sections), len(first.sections))
        self.assertEqual(second.documents, first.documents)
        question = "how long to keep a snapshot"
        self.assertEqual([row["kb_id"] for row in second.answer(question)["data"]],
                         [row["kb_id"] for row in first.answer(question)["data"]])

    def test_the_cache_does_not_invalidate_itself(self):
        # 캐시 파일을 지문에 세면, 캐시를 쓴 다음 지문이 달라져 매번 다시
        # 짓는다. 실제로 그렇게 짜서 한 번 겪었다.
        first = KnowledgeBase(source=self.dir).load()
        second = KnowledgeBase(source=self.dir).load()
        self.assertEqual(first._fingerprint(), second._fingerprint())

    def test_a_new_document_rebuilds_it(self):
        KnowledgeBase(source=self.dir).load()
        with open(os.path.join(self.dir, "kb-99999.md"), "w") as handle:
            handle.write("# New article\n\n## A heading\n"
                         "Text long enough to be indexed as a real section here.\n")
        again = KnowledgeBase(source=self.dir).load()
        self.assertEqual(again.documents, 3)

    def test_a_corrupt_cache_is_ignored_not_fatal(self):
        KnowledgeBase(source=self.dir).load()
        with open(os.path.join(self.dir, ".kb-index.json"), "w") as handle:
            handle.write("{not json")
        again = KnowledgeBase(source=self.dir).load()
        self.assertTrue(again.available())

    def test_the_cache_file_is_never_indexed_as_a_document(self):
        KnowledgeBase(source=self.dir).load()
        again = KnowledgeBase(source=self.dir).load()
        self.assertNotIn("kb-index", " ".join(s.kb_id for s in again.sections))


class TestTheScoreThreshold(unittest.TestCase):
    """문턱값이 없으면 아무 문서나 답이 된다.

    실환경 점검에서 "9.1 에서 Fleet Management Appliance 는 어떻게 되는 거야?"
    가 디스크 확장 문서에 걸렸다. 그 주제를 다루는 문서가 번들에 없었기 때문인데,
    낮은 점수라도 1등이면 답으로 나간다. 없으면 없다고 해야 한다.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_weak_match_is_dropped_by_the_threshold(self):
        loose = KnowledgeBase(source=self.dir, min_score=0.5).load()
        strict = KnowledgeBase(source=self.dir, min_score=1_000).load()
        question = "snapshot retention"
        self.assertIsNotNone(loose.answer(question))
        self.assertIsNone(strict.answer(question))


class TestTheKnowledgeBaseNeverTakesTheServerDown(unittest.TestCase):
    """문서를 못 읽는 것과 서버가 안 뜨는 것은 전혀 다른 크기의 사고다.

    실환경: /opt/kb 를 서비스 계정이 못 읽어 PermissionError 가 기동을 막았고,
    vCenter 조회까지 통째로 멈췄다. 서비스가 8번 재시작을 반복했다.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)

    def tearDown(self):
        os.chmod(self.dir, 0o755)
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_directory_it_cannot_read_disables_the_feature_only(self):
        os.chmod(self.dir, 0o000)
        if os.access(self.dir, os.R_OK):
            self.skipTest("running as root: permissions are not enforced")
        kb = KnowledgeBase(source=self.dir).load()
        self.assertFalse(kb.available())
        self.assertIn("PermissionError", kb.status()["error"])
        self.assertFalse(kb.status()["working"])

    def test_the_server_still_starts_without_its_documents(self):
        os.chmod(self.dir, 0o000)
        if os.access(self.dir, os.R_OK):
            self.skipTest("running as root: permissions are not enforced")
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")
        config = Config(vc_host="vc", vc_user="u", vc_password="p",
                        max_response_chars=2_800, kb_source=self.dir)
        svc = ToolService(config, index, FakeClient())      # 여기서 죽으면 안 된다
        out = asyncio.run(svc.query(request="list virtual machines"))
        self.assertTrue(out.get("ok"), out)

    def test_a_missing_directory_is_not_fatal_either(self):
        kb = KnowledgeBase(source="/nonexistent/kb").load()
        self.assertFalse(kb.available())


class TestAskingForOneArticleByNumber(unittest.TestCase):
    """번호로 콕 집어 부르는 것은 유사도 문제가 아니다.

    실환경: "KB 440630 내용 알려줘" 가 11.08 점으로 문턱값 12.0 에 0.9 모자라
    잘렸다. 그 문서가 손에 있는데 "지식 베이스에 없습니다" 라고 답했다.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)
        # 문턱값을 아무리 높게 잡아도 번호 조회는 통과해야 한다.
        self.kb = KnowledgeBase(source=self.dir, min_score=1_000).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_number_finds_the_article_whatever_the_score(self):
        out = self.kb.answer("KB 2150152 내용 알려줘")
        self.assertIsNotNone(out)
        self.assertEqual(out["data"][0]["kb_id"], "kb-2150152")
        self.assertEqual(out["used"]["matched_by"], "article id")

    def test_a_bare_number_works_too(self):
        self.assertIsNotNone(self.kb.answer("2150152"))

    def test_a_number_we_do_not_have_is_not_invented(self):
        self.assertIsNone(self.kb.answer("KB 9999999 내용 알려줘"))

    def test_the_cache_keeps_the_article_index(self):
        again = KnowledgeBase(source=self.dir, min_score=1_000).load()
        self.assertEqual(again.article_id_in("KB 2150152"), "kb-2150152")


class TestLegacyNumbers(unittest.TestCase):
    """옛 VMware 번호와 지금 Broadcom 번호는 같은 문서다.

    VMware Tools 릴리스 노트는 아직 "KB 2004018" 로 부르고, 받아 둔 파일은
    묻던 번호(kb-2073803)로 저장된다. 어느 번호로 물어도 실려 있는 쪽이 열려야
    하고, 없는 번호는 여전히 없는 것이다 (2026-10-13).
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        path = os.path.join(self.dir, "kb-tools-refs.tar")
        with tarfile.open(path, "w") as archive:
            for name in ("kb-2073803.html", "kb-313371.html"):
                data = ARTICLE.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=1_000).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_new_number_opens_the_file_saved_under_the_old_one(self):
        self.assertEqual(self.kb.article_id_in("KB 313456 보여줘"), "kb-2073803")

    def test_the_old_number_opens_the_file_saved_under_the_new_one(self):
        self.assertEqual(self.kb.article_id_in("KB 90203"), "kb-313371")

    def test_the_number_itself_still_wins(self):
        self.assertEqual(self.kb.article_id_in("KB 2073803"), "kb-2073803")

    def test_the_headline_says_it_opened_under_the_other_number(self):
        out = self.kb.answer("KB 313456 보여줘", lean=True)
        self.assertIn("(KB 313456 과 같은 문서)", out["headline"])
        same = self.kb.answer("KB 2073803 보여줘", lean=True)
        self.assertNotIn("같은 문서", same["headline"])

    def test_an_alias_whose_article_is_not_loaded_is_still_a_miss(self):
        self.assertEqual(self.kb.article_id_in("KB 2004018"), "")
        self.assertIsNone(self.kb.answer("KB 2004018 보여줘"))


class TestAskingForMoreDetail(unittest.TestCase):
    """"더 자세한 해결 절차 알려줘" 는 앞 답의 나머지를 달라는 말이다.

    실환경: 서버가 발췌 450자만 주면서 "더 필요하면 물어보라" 고 해놓고, 정작
    더 달라는 문장에는 줄 방법이 없었다. 문장에 주제가 없어 검색으로는 못 찾고,
    모델은 도구를 부르지 않은 채 턴이 죽었다.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")
        config = Config(vc_host="vc", vc_user="u", vc_password="p",
                        max_response_chars=2_800, kb_source=self.dir,
                        kb_min_score=0.5)
        self.svc = ToolService(config, index, FakeClient())
        self.svc.turns = TurnMemory(mode="global", ttl=60)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_follow_up_reads_on_from_the_same_article(self):
        first = asyncio.run(self.svc.query(
            request="스냅샷을 며칠까지 두는 게 권장이야?"))
        self.assertEqual(first["data"][0]["kb_id"], "kb-2150152")
        more = asyncio.run(self.svc.query(request="더 자세한 절차 알려줘"))
        self.assertEqual(more["used"]["matched_by"], "same article")
        self.assertEqual(more["used"]["article"], "kb-2150152")
        self.assertGreater(len(more["data"]), 1)

    def test_with_no_earlier_article_it_does_not_invent_one(self):
        svc = self.svc
        out = asyncio.run(svc.query(request="더 자세히 알려줘"))
        self.assertNotEqual(out.get("used", {}).get("matched_by"), "same article")

    def test_the_follow_up_still_fits_the_platform_cap(self):
        asyncio.run(self.svc.query(request="스냅샷을 며칠까지 두는 게 권장이야?"))
        more = asyncio.run(self.svc.query(request="전체 내용 보여줘"))
        self.assertLessEqual(wire_len(more), 2_800)


class TestTheAnswerCarriesTheResolution(unittest.TestCase):
    """증상만 돌려주면 답의 반쪽이다.

    실환경: "Licenses could not be assigned to vCenters 에러가 났어" 에 서버가
    증상 한 문장(1051자)만 돌려줬다. 모델은 해결책을 찾으러 한 번 더 부르려
    했고, 그 두 번째 호출에서 턴이 죽었다. 사용자는 답 대신 오류를 봤다.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_symptom_hit_brings_the_resolution_with_it(self):
        out = self.kb.answer("snapshot retention", limit=1, max_chars=2_800)
        sections = [row["section"] for row in out["data"]]
        self.assertGreaterEqual(len(sections), 1)
        # 이 합성 문서에는 Removing 절이 해결에 해당한다.
        self.assertTrue(any("keep" in s.lower() or "remov" in s.lower()
                            for s in sections), sections)

    def test_both_passages_still_fit_the_cap(self):
        out = self.kb.answer("snapshot retention", limit=1, max_chars=2_800)
        self.assertLessEqual(wire_len(out), 2_800)


class TestWhatTheAnswerKeeps(unittest.TestCase):
    """무엇을 싣고 무엇을 버리는가.

    실환경에서 둘 다 겪었다. KB 문서의 "Issue" 절은 절반이 스택 트레이스라
    자리만 차지했고, 크기를 맞추느라 뒤에서부터 버렸더니 정작 Resolution 이
    먼저 사라졌다.
    """

    def test_a_log_dump_is_recognised_even_on_one_line(self):
        from vcenter_mcp.kb import is_log_dump
        # HTML 에서 뽑으면 스택 트레이스가 통째로 한 줄이 된다.
        dump = ("error = InvalidArgument (com.vmware.vapi.std.errors) => { "
                "messages = [LocalizableMessage (com.vmware.vapi.std) => { "
                "id = unused.id, defaultMessage = Task failed., threadName=\"x\" "
                "}], data = <null>, errorType = ERROR } " * 3)
        self.assertTrue(is_log_dump(dump))

    def test_ordinary_prose_naming_a_log_file_is_not_a_dump(self):
        from vcenter_mcp.kb import is_log_dump
        prose = ("Looking at the /var/log/vmware/vpxd/vpxd.log file you can see "
                 "that the service stops shortly after start. This happens when "
                 "the certificate has expired and the service cannot present it "
                 "to the lookup service during registration. " * 2)
        self.assertFalse(is_log_dump(prose))

    def test_the_resolution_survives_the_size_trim(self):
        directory = tempfile.mkdtemp()
        try:
            build_tar(directory)
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            out = kb.answer("snapshot retention", limit=1, max_chars=1_400)
            sections = " ".join(row["section"].lower() for row in out["data"])
            self.assertTrue(out["data"])
            # `_continue` / `_article` 는 호출자가 떼고 보낸다. 상한은
            # 실제로 나가는 모양에 걸린다.
            shipped = {k: v for k, v in out.items() if not k.startswith("_")}
            self.assertLessEqual(wire_len(shipped), 1_400)
            # 해결에 해당하는 절이 남아 있어야 한다.
            self.assertTrue(any(word in sections
                                for word in ("remov", "keep", "resolution")),
                            sections)
        finally:
            shutil.rmtree(directory, ignore_errors=True)


class TestTheStepsThatFollowTheResolution(unittest.TestCase):
    """해결 절 하나로 끝나는 문서는 드물다.

    실환경: KB 318968 은 Resolution 다음에 "From VC vSphere client UI",
    "VCSA CLI - ..." 로 실제 명령과 단계가 이어진다. 그 뒤를 안 실었더니 모델이
    "현재 서버에 저장된 문서에는 상세 단계가 없다" 고 답했다. 문서에는 멀쩡히
    있었고, 서버에도 저장돼 있었다.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        article = """<html><head><title>Replacing an expired certificate</title></head>
<body><h1>Replacing an expired certificate</h1>
<h2>Issue/Introduction</h2><p>The vSphere client is inaccessible after the
certificate on the appliance expires and services fail to start.</p>
<h2>Resolution</h2><p>Replace the certificate with the certificate manager
tool. The steps differ depending on whether the client is still reachable.</p>
<h2>From the vSphere client UI</h2><p>Connect to the client, open
Administration, choose Certificate Management and view the certificate.</p>
<h2>From the appliance CLI</h2><p>Run the certificate manager from the shell
and choose option 8 to replace the signing certificate.</p>
<h2>Additional Information</h2><p>A separate alarm exists for the expiry.</p>
</body></html>"""
        with tarfile.open(os.path.join(self.dir, "kb.tar"), "w") as archive:
            data = article.encode()
            info = tarfile.TarInfo(name="kb-318968.html")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_steps_after_the_resolution_are_included(self):
        out = self.kb.answer("KB 318968 해결 방법", limit=1, max_chars=2_800)
        sections = [row["section"] for row in out["data"]]
        self.assertIn("Resolution", sections)
        self.assertTrue(any("UI" in s or "CLI" in s for s in sections), sections)

    def test_no_section_is_sent_twice(self):
        out = self.kb.answer("certificate replacement steps", limit=1,
                             max_chars=2_800)
        sections = [row["section"] for row in out["data"]]
        self.assertEqual(len(sections), len(set(sections)), sections)

    def test_the_trailing_notes_go_before_the_steps_do(self):
        # 자리가 모자라면 Additional Information 부터 버린다.
        out = self.kb.answer("KB 318968 해결 방법", limit=1, max_chars=1_600)
        sections = " ".join(row["section"] for row in out["data"])
        self.assertNotIn("Additional Information", sections)
        self.assertIn("Resolution", sections)


if __name__ == "__main__":
    unittest.main()


class TestLeanShape(unittest.TestCase):
    """The 4K deployment: one line of note, a citation headline, runners-up."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)
        # A product-doc page beside the two KB articles.
        path = os.path.join(self.dir, "vcf91-docs.tar")
        body = ("## Replace a Certificate with a VMCA Signed Certificate (p.4161)\n"
                "You can replace the certificate of a component with a VMCA-signed "
                "certificate from VCF Operations. Select the component, then "
                "click Generate and Replace.\n").encode()
        with tarfile.open(path, "w") as archive:
            info = tarfile.TarInfo(name="vcf91-replace-a-certificate-with-a-vmca-signed-certificate.md")
            info.size = len(body)
            archive.addfile(info, io.BytesIO(body))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_doc_page_is_cited_by_page_not_slug(self):
        out = self.kb.answer("인증서를 VMCA 서명 인증서로 교체하는 방법", limit=1,
                             max_chars=1000, lean=True)
        # The citation lives in the headline alone; the row is the excerpt.
        self.assertEqual(out["headline"], "VCF 9.1 문서 p.4161 · Replace a "
                         "Certificate with a VMCA Signed Certificate")
        self.assertEqual(set(out["data"][0]), {"excerpt"})
        self.assertLess(len(out["note"]), 140)
        self.assertNotIn("kb_id", out["data"][0])

    def test_a_kb_article_is_cited_by_number(self):
        out = self.kb.answer("ESXi upgrade requirements", limit=1,
                             max_chars=1000, lean=True)
        self.assertTrue(out["headline"].startswith("KB 78193 · "))
        self.assertNotIn("ref", out["data"][0])

    def test_the_full_shape_is_unchanged_without_lean(self):
        out = self.kb.answer("ESXi upgrade requirements", limit=1, max_chars=4000)
        self.assertIn("kb_id", out["data"][0])
        self.assertNotIn("headline", out)


class TestCopiesShareOneIndex(unittest.TestCase):
    """The gateway builds one server copy per workload domain; each copy loaded
    the same documents again, ~250-300 MB apiece against MemoryMax=3G
    (structure review 2026-10-16)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        build_tar(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_second_instance_on_the_same_folder_reuses_the_first_ones_index(self):
        first = KnowledgeBase(source=self.dir, min_score=0.5).load()
        second = KnowledgeBase(source=self.dir, min_score=0.5).load()
        self.assertTrue(first.sections)
        self.assertIs(second.sections, first.sections)
        self.assertIs(second._postings, first._postings)
        self.assertEqual(second.answer("snapshot retention", limit=1)["data"],
                         first.answer("snapshot retention", limit=1)["data"])

    def test_a_changed_folder_is_read_again_not_served_from_the_old_index(self):
        first = KnowledgeBase(source=self.dir, min_score=0.5).load()
        with open(os.path.join(self.dir, "kb-extra.md"), "w", encoding="utf-8") as handle:
            handle.write(UPGRADE.replace("ESXi upgrade", "vCenter patch"))
        second = KnowledgeBase(source=self.dir, min_score=0.5).load()
        self.assertIsNot(second.sections, first.sections)
        self.assertGreater(len(second.sections), len(first.sections))

    def test_settings_stay_per_instance_while_the_index_is_shared(self):
        loose = KnowledgeBase(source=self.dir, min_score=0.5).load()
        strict = KnowledgeBase(source=self.dir, min_score=999.0).load()
        self.assertIs(strict.sections, loose.sections)
        self.assertTrue(loose.answer("snapshot retention", limit=1).get("data"))
        self.assertIsNone(strict.answer("snapshot retention", limit=1))


class TestAHostsConnectionProblemNamesItsConnection(unittest.TestCase):
    """159, 2026-11-02 (developer B): "호스트 연결 문제 해결방법" came back as the KMS connectivity article,
    and with no name in the call it never reached the gateway's KB handover either -- "Diagnosing the
    vSphere Client when it fails to connect" and "Network adapter (vmnic) is down". A host's connection
    problem is its vCenter connection; another kind of connection keeps its own article."""

    def test_a_host_sentence_gets_the_subject_and_others_do_not(self):
        from vcenter_mcp.kb import HOST_CONNECTION_HINT, host_connection_hint
        for q, name in (("호스트 연결 문제 해결방법 알려줘", ""),
                        ("ESXi 호스트 접속 장애 조치 방법 알려줘", ""),
                        ("esx11 연결 문제 해결방법", "esx11"),
                        ("연결 문제 해결 방법 알려줘", "esx11.rainbow.lab"),
                        ("호스트가 Not Responding 인데 복구 절차 알려줘", "")):
            with self.subTest(q=q):
                self.assertEqual(host_connection_hint(q, name), HOST_CONNECTION_HINT)
        for q, name in (("KMS 연결 문제 해결 방법", "esx11"), ("Key Provider 접속 오류 조치 방법", ""),
                        ("스토리지 연결 끊김 해결 방법", "esx11"), ("데이터스토어 연결 장애 해결 방법", ""),
                        ("VM 네트워크 연결 문제 해결 방법", ""), ("연결 문제 해결 방법", ""),
                        ("esx11 NTP 동기화 실패 해결 방법", "esx11"),
                        # A's review of #190: other problems on a host's connection keep their own article
                        # (certificate on connecting, adding a host, slow access, a status check).
                        ("ESXi 호스트 접속 시 인증서 오류 해결 방법", ""),
                        ("vCenter 에 호스트 추가할 때 연결 실패 해결 방법", ""),
                        ("ESXi 호스트 접속이 느려 원인과 해결 방법", ""),
                        ("호스트 연결 상태 확인 방법", "")):
            with self.subTest(q=q):
                self.assertEqual(host_connection_hint(q, name), "")
        for q, name in (("esx11 이 연결 안 되는데 어떻게 고쳐?", ""), ("호스트가 vCenter 에서 연결 끊김으로 표시돼", ""),
                        ("호스트 Disconnected 상태 해결 방법", "")):
            with self.subTest(q=q):
                self.assertEqual(host_connection_hint(q, name), HOST_CONNECTION_HINT)

    def test_the_loaded_kb_then_picks_the_host_article(self):
        import os
        bundle = os.path.join(os.path.dirname(__file__), "..", "..", "..", "kb", "vcenter")
        if not os.path.isdir(bundle):
            self.skipTest("no KB bundle in this checkout")
        from vcenter_mcp.kb import HOST_CONNECTION_HINT, KnowledgeBase
        loaded = KnowledgeBase(source=bundle).load()

        def top(sentence):
            hits = loaded.search(sentence, limit=1)
            return str(getattr(hits[0][0], "title", "")) if hits else ""

        for q in ("호스트 연결 문제 해결방법 알려줘", "ESXi 호스트 접속 장애 조치 방법 알려줘",
                  "esx11 연결 문제 해결방법 알려줘"):
            with self.subTest(q=q):
                self.assertIn("not responding", top(f"{q} ({HOST_CONNECTION_HINT})").lower())
        # Without the subject these three picked three different wrong articles.
        self.assertNotIn("not responding", top("호스트 연결 문제 해결방법 알려줘").lower())
