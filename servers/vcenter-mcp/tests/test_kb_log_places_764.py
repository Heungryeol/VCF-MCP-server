"""Issue #764 K-61: "where is the log of <component>" answered from the operations note's own tables.

  "hostd 로그 위치", "vpxd 로그 경로", "NSX Manager 로그 어디", "vmkernel 로그 위치" went to the search, which opened
  whatever page the word matched. The operations note (opsnote-log-file-locations) already lists the files by product; the
  dictionary is read from its tables when the knowledge base loads (no second copy to keep in step), and a question that names
  a component opens the row of that component -- every product's row when more than one has it (vmkernel: ESXi and the NSX
  transport node). A product named alone ("vCenter 로그 위치") stays the search's: the admin's #782 decision.

  Not this: a fault beside the word ("NSX Edge 배포 실패 로그 위치" is the deploy article's question), a how-to ("hostd 로그
  수집 방법"), a host or VM named for its own log ("esx08 로그 보여줘"), and any knowledge base that does not hold the note.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_log_places_764
"""
from __future__ import annotations

import io
import os
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from vcenter_mcp.kb import KnowledgeBase, asks_log_place, parse_log_places   # noqa: E402

NOTE = """# 로그 파일 위치 — ESXi · vCenter · NSX

## ESXi 호스트 로그 위치 (p.1)

ESXi 호스트의 로그는 `/var/log/` 아래에 있다.

| 파일 | 내용 |
|---|---|
| /var/log/vmkernel.log | VMkernel 핵심 로그 — 드라이버, PSOD 직전 메시지 |
| /var/log/hostd.log | 호스트 관리 에이전트(hostd) — VM 전원·구성 작업 |
| /var/log/vpxa.log | vCenter 에이전트(vpxa) — vCenter 가 호스트에 지시한 작업 |
| /var/log/syslog.log | 관리 서비스 일반 로그 |

## vCenter Server (VCSA) 로그 위치 (p.2)

지원 번들: `vc-support`.

| 파일 | 내용 |
|---|---|
| /var/log/vmware/vpxd/vpxd.log | vCenter 핵심 서비스(vpxd) |
| /var/log/vmware/vsphere-ui/logs/ | vSphere Client(vsphere-ui) |
| /var/log/vmware/sso/ | 인증 서비스(SSO, STS) |

## NSX 로그 위치 (p.3)

NSX 의 지원 번들은 `get support-bundle`.

| 구성 요소 | 파일 |
|---|---|
| NSX Manager | /var/log/syslog, /var/log/proton/nsxapi.log (API·정책 실현) |
| NSX Edge | /var/log/syslog, /var/log/frr/frr.log |
| ESXi 트랜스포트 노드 | /var/log/nsx-syslog.log (NSX 커널 모듈), /var/log/vmkernel.log (오버레이 터널) |
"""

EXTRA_ROW = "| NSX Edge 게이트웨이 | /var/log/envoy/envoy.log (envoy 프록시) |\n"

HERE = os.path.dirname(os.path.abspath(__file__))
REAL = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "vcenter"))


def _kb(note: str = NOTE, name: str = "opsnote-log-file-locations") -> tuple:
    tmp = tempfile.TemporaryDirectory()
    data = note.encode("utf-8")
    with tarfile.open(os.path.join(tmp.name, "opsnote-test.tar.gz"), "w:gz") as tar:
        info = tarfile.TarInfo(name + ".md")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return tmp, KnowledgeBase(source=tmp.name).load()


class TestLogPlaces(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp, cls.kb = _kb()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def rows(self, q):
        out = self.kb.log_places(q)
        self.assertIsNotNone(out, q)
        return out

    def test_single_product_rows(self):
        for q, path, other in (("hostd 로그 위치", "/var/log/hostd.log", "/var/log/vpxa.log"),
                               ("vpxa 로그 경로 알려줘", "/var/log/vpxa.log", "/var/log/hostd.log"),
                               ("vpxd 로그 어디에 있어?", "/var/log/vmware/vpxd/vpxd.log", "vsphere-ui"),
                               ("vsphere ui 로그 위치", "vsphere-ui", "vpxd.log"),
                               ("sso 로그 위치", "/var/log/vmware/sso/", "vpxd.log"),
                               ("NSX Manager 로그 어디야", "/var/log/proton/nsxapi.log", "frr.log"),
                               ("hostd.log 어디야", "/var/log/hostd.log", "/var/log/vpxa.log")):
            with self.subTest(q=q):
                out = self.rows(q)
                self.assertIn(path, out["reply"])
                self.assertNotIn(other, out["reply"])
                self.assertEqual(out["used"]["matched_by"], "log-component")
                self.assertIn("opsnote-log-file-locations", out["reply"])
                self.assertEqual(out["source"], "kb")

    def test_a_component_in_two_products_shows_both_rows(self):
        out = self.rows("vmkernel 로그 위치")
        self.assertEqual(len(out["used"]["products"]), 2)
        self.assertIn("/var/log/vmkernel.log | VMkernel", out["reply"])
        self.assertIn("ESXi 트랜스포트 노드", out["reply"])
        out = self.rows("syslog 로그 위치")
        self.assertEqual(len(out["used"]["products"]), 2)
        self.assertIn("NSX Manager", out["reply"])
        self.assertIn("NSX Edge", out["reply"])

    def test_the_nsx_word_in_a_description_is_not_a_name(self):
        # "(NSX 커널 모듈)" sits in the transport node's row; "NSX Manager" must not open it.
        out = self.rows("NSX Manager 로그 어디")
        self.assertNotIn("트랜스포트 노드", out["reply"])
        self.assertNotIn("frr.log", out["reply"])

    def test_the_part_of_a_component_name_in_korean(self):
        self.assertIn("nsx-syslog.log", self.rows("트랜스포트 노드 로그 위치")["reply"])

    def test_a_product_alone_is_the_searchs(self):
        # The admin's #782 decision: "vCenter 로그 위치" is the documents' question (KB 312194), not this table.
        for q in ("ESXi 호스트 로그 위치", "vCenter 로그 위치", "NSX 로그 위치", "vCenter 로그 파일 경로 어디"):
            with self.subTest(q=q):
                self.assertIsNone(self.kb.log_places(q))

    def test_english(self):
        out = self.rows("Where are the hostd logs?")
        self.assertIn("/var/log/hostd.log", out["reply"])
        self.assertTrue(out["reply"].startswith("Where"))

    def test_not_this_question(self):
        for q in ("hostd 로그 수집 방법", "hostd 상태 확인 방법", "vMotion 실패 로그 경로 어디야?", "NSX Edge 배포 실패 로그 위치",
                  "hostd 오류 로그 위치", "vpxd 로그 위치가 가득 찼어", "hostd 로그 공간 부족 위치", "esx08 로그 보여줘", "로그 위치", "vSphere HA 설정 방법", "api 로그 위치"):
            with self.subTest(q=q):
                self.assertIsNone(self.kb.log_places(q))

    def test_the_chips_are_the_headings_the_note_holds(self):
        # Admin QA of #801: "<label> 전체 보여줘" opened a host list (ESXi, vCenter) and a counter-question (NSX). The chip is the
        # heading with its page mark -- the form the search's own answers offer, which the knowledge base opens.
        self.assertEqual(self.rows("hostd 로그 위치")["next"], ["ESXi 호스트 로그 위치 (p.1) 보여줘"])
        self.assertEqual(self.rows("vmkernel 로그 위치")["next"],
                         ["ESXi 호스트 로그 위치 (p.1) 보여줘", "NSX 로그 위치 (p.3) 보여줘"])
        for q in ("hostd 로그 위치", "vmkernel 로그 위치", "vpxd 로그 경로", "NSX Manager 로그 어디"):
            with self.subTest(q=q):
                self.assertFalse([c for c in self.rows(q)["next"] if "전체" in c])

    def test_no_note_no_answer(self):
        tmp, kb = _kb(NOTE, "kb-something-else")
        self.addCleanup(tmp.cleanup)
        self.assertIsNone(kb.log_places("hostd 로그 위치"))

    def test_the_dictionary_is_the_note(self):
        # A row added to the note is found with no code change; nothing about hostd or envoy is written in kb.py.
        note = NOTE.replace("| ESXi 트랜스포트 노드", EXTRA_ROW + "| ESXi 트랜스포트 노드")
        tmp, kb = _kb(note)
        self.addCleanup(tmp.cleanup)
        out = kb.log_places("envoy 로그 위치")
        self.assertIsNotNone(out)
        self.assertIn("/var/log/envoy/envoy.log", out["reply"])
        self.assertIsNone(self.kb.log_places("envoy 로그 위치"))

    def test_answer_takes_it_first(self):
        out = self.kb.answer("hostd 로그 위치")
        self.assertEqual(out["used"]["matched_by"], "log-component")

    def test_asks_log_place_shape(self):
        for q in ("hostd 로그 위치", "hostd log location", "vpxd 로그 어디", "hostd 로그 경로"):
            self.assertTrue(asks_log_place(q), q)
        for q in ("hostd 재시작 방법", "VM 목록 보여줘", "로그 수집 방법"):
            self.assertFalse(asks_log_place(q), q)

    def test_parse_reads_the_tables(self):
        places = parse_log_places([("opsnote-x", s.split("\n", 1)[0], s) for s in NOTE.split("## ")[1:]])
        self.assertEqual([len(p.rows) for p in places], [4, 3, 3])
        self.assertEqual(parse_log_places([("kb-1", "ESXi 호스트 로그 위치", NOTE)]), [])


@unittest.skipUnless(os.path.isdir(REAL) and any(n.startswith("opsnote") for n in os.listdir(REAL)), "no opsnote bundle")
class TestRealNote(unittest.TestCase):

    def test_the_shipped_note(self):
        kb = KnowledgeBase(source=REAL).load()
        for q, path in (("hostd 로그 위치", "/var/log/hostd.log"), ("vpxd 로그 위치", "vpxd"),
                        ("NSX Manager 로그 위치", "/var/log/proton/nsxapi.log")):
            with self.subTest(q=q):
                out = kb.log_places(q)
                self.assertIsNotNone(out)
                self.assertIn(path, out["reply"])


@unittest.skipUnless(os.path.isdir(REAL) and any(n.startswith("opsnote") for n in os.listdir(REAL)), "no opsnote bundle")
class TestTheChipsOpenTheirSection(unittest.TestCase):
    """Pressing the chip under the answer opens that section of the note, not a host list (admin QA of #801)."""

    def test_each_chip_opens_the_section_it_names(self):
        import asyncio
        import shutil
        import demo_dryrun
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService, slim_result
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for name in os.listdir(REAL):
            if name.startswith("opsnote"):
                shutil.copy(os.path.join(REAL, name), tmp)
        demo_dryrun.build(2800)
        config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True, lean_tools=True,
                        turn_memory="global", kb_source=tmp, kb_min_score=0.5)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        svc = ToolService(config, index, demo_dryrun.Rest())
        svc.vim = demo_dryrun.Vim()
        self.assertTrue(svc.kb.available())

        def ask(sentence):
            return slim_result(asyncio.run(svc.query(request=sentence, limit=15)))
        first = ask("vmkernel 로그 위치")
        chips = first.get("next") or []
        self.assertEqual(len(chips), 2, chips)
        for chip in chips:
            with self.subTest(chip=chip):
                got = ask(chip)
                label = chip.rsplit(" (p.", 1)[0]
                self.assertEqual(got.get("source"), "kb", got)
                self.assertIn(label, str(got.get("headline")), got)
                self.assertNotIn("호스트 4대", str(got.get("headline")))


@unittest.skipUnless(os.path.isdir(REAL) and any(n.startswith("opsnote") for n in os.listdir(REAL)), "no opsnote bundle")
class TestTheGatewaysMark(unittest.TestCase):
    """The gateway's where-is-the-log sentence under its mark (tools.LOG_PLACE_MARK; reviews R807-2 and R807b-1 of PR
    #807). One step: kb.log_places answers it directly. The rows are the user's answer and are recorded as the unmarked
    sentence's are; anything else is "not a component" and nothing is remembered. No rung of `query` in front of the
    documents takes the marked sentence, so there is no answer to drop. The whole shipped knowledge base: the
    follow-ups need its articles."""

    @classmethod
    def setUpClass(cls):
        cls.KB = KnowledgeBase(source=REAL).load()

    def service(self, kb="real"):
        import demo_dryrun
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        demo_dryrun.build(2800)
        config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True, lean_tools=True,
                        turn_memory="global", kb_min_score=0.5)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        svc = ToolService(config, index, demo_dryrun.Rest())
        svc.vim = demo_dryrun.Vim()
        if kb == "real":
            svc.kb = self.KB
        elif kb is not None:
            svc.kb = kb
        return svc

    @staticmethod
    def ask(svc, sentence, **kw):
        import asyncio
        from vcenter_mcp.tools import slim_result
        return slim_result(asyncio.run(svc.query(request=sentence, limit=15, **kw)))

    def marked(self, svc, sentence, **kw):
        from vcenter_mcp.tools import LOG_PLACE_MARK
        return self.ask(svc, f"{LOG_PLACE_MARK} {sentence}", **kw)

    COMPONENT = ("hostd 로그 위치", "hostd 로그 위치 알려줘", "vpxa 로그 경로", "vpxd.log 경로", "vmkernel.log 위치 어디야",
                 "fdm 로그 어디야", "where do I find the hostd log file", "NSX Manager 로그 어디")
    # Review R807b-1: components of the note that a rung of `query` in front of the documents takes -- the VMkernel
    # adapter table, a not_found for the name "vmkernel.log", no_match for a list request. A yes-or-no check said yes
    # to the first four and the sentence asked next was answered with those, dropped by the gateway and remembered here.
    TAKEN_BY_A_RUNG = ("vmkernel 로그 어디 있어?", "vmkernel.log 어디 있어", "vmkernel.log 어디 있어?", "vmkernel.log 경로 알려줘",
                       "hostd 로그 위치 보여줘")
    # A product named alone, a component the note does not hold, a fault beside the component, not a where question.
    NOT_ONE = ("vCenter 로그 위치", "Operations 로그 위치", "envoy 로그 경로", "vSAN 로그 위치", "ESXi 호스트 로그 위치 알려줘",
               "Where are the vCenter logs stored?", "hostd 배포 실패 로그 위치", "VM 목록 보여줘", "")

    @staticmethod
    def wire(payload):
        import json
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)

    def test_a_declined_clause_does_not_rewrite_a_marked_sentence(self):
        # #921 review R921-6/9: declined_rest runs before the mark is read; a marked sentence keeps its own words.
        for q in ("vmnic 로그는 필요 없고, hostd 로그 위치", "호스트 로그 말고, vpxd.log 경로"):
            with self.subTest(q=q):
                self.assertIs(self.marked(self.service(), q).get("log_component"), True)

    def test_the_marked_sentence_is_answered_with_the_rows_or_with_no(self):
        for q in self.COMPONENT + self.TAKEN_BY_A_RUNG:
            with self.subTest(rows=q):
                out = self.marked(self.service(), q)
                self.assertIs(out.get("log_component"), True)
                self.assertEqual((out.get("ok"), out.get("error"), out.get("source")), (True, None, "kb"))
                self.assertRegex(str(out.get("headline")), r"로그 위치|logs are")
                self.assertIn("/var/log/", out["reply"])
                self.assertRegex(out["next"][0], r"\(p\.\d+\) 보여줘$")
                self.assertNotIn(LOG_MARK(), self.wire(out))
                if q in self.COMPONENT:
                    # The answer of the same words asked without the mark, and one key for the gateway.
                    plain = self.ask(self.service(), q)
                    self.assertEqual(self.wire({k: v for k, v in out.items() if k != "log_component"}), self.wire(plain))
        # The rungs are still there for the sentence asked of this server itself: not the rows.
        for q in self.TAKEN_BY_A_RUNG:
            with self.subTest(unmarked=q):
                self.assertNotIn("/var/log/", str(self.ask(self.service(), q).get("reply")))
        for q in self.NOT_ONE:
            with self.subTest(no=q):
                out = self.marked(self.service(), q)
                from vcenter_mcp.tools import LOG_PLACE_NO
                self.assertEqual(out, {"ok": True, "status": 200, "data": [], "log_component": False,
                                       "headline": LOG_PLACE_NO, "used": {"source": "knowledge-base"}})

    def test_only_a_request_that_starts_with_the_mark_is_the_gateways(self):
        # Review R807b-2: the mark's text inside a user's sentence is not the mark -- answered as the sentence without
        # it would be routed, never with the gateway's yes-or-no.
        from vcenter_mcp import suggest
        mark = LOG_MARK()
        svc = self.service()
        for q in ("hostd 로그 위치", "vCenter 로그 위치", f"hostd 로그 위치 {mark}", f"VM 목록 {mark} hostd 로그 위치",
                  f" {mark[1:]} hostd 로그 위치", "log-place hostd 로그 위치"):
            with self.subTest(q=q):
                self.assertNotIn("log_component", self.ask(svc, q))
                self.assertFalse(suggest._machine_call(q))
        self.assertTrue(suggest._machine_call(f"{mark} vCenter 로그 위치"))
        # The gateway's "no" gets no starting questions: it is read by the gateway, and Logs' answer has its own.
        no = self.marked(self.service(), "vCenter 로그 위치")
        self.assertEqual(suggest.starter(dict(no), f"{mark} vCenter 로그 위치", 2800, lambda r: len(self.wire(r))), no)
        self.assertIn("next", suggest.starter(dict(no), "vCenter 로그 위치", 2800, lambda r: len(self.wire(r))))

    def test_no_knowledge_base_no_note_or_a_named_object_is_no(self):
        self.assertIs(self.marked(self.service(kb=None), "hostd 로그 위치")["log_component"], False)
        tmp, other = _kb(NOTE, "kb-something-else")           # documents loaded, the note not among them
        self.addCleanup(tmp.cleanup)
        self.assertIs(self.marked(self.service(kb=other), "hostd 로그 위치")["log_component"], False)
        # `name` or `query`: the sentence is then about that object, which the note's table is not.
        self.assertIs(self.marked(self.service(), "hostd 로그 위치", name="esx08")["log_component"], False)
        self.assertIs(self.marked(self.service(), "hostd 로그 위치", query={"names": ["esx08"]})["log_component"], False)
        # The lookup itself failing is "no" -- Logs' answer is what the user had before -- and never an error.
        svc = self.service()

        class Broken:
            def available(self):
                raise RuntimeError("store closed")
        svc.kb = Broken()
        import logging
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        out = self.marked(svc, "hostd 로그 위치")
        self.assertEqual((out.get("ok"), out.get("error"), out["log_component"]), (True, None, False))

    # What the user asked before the gateway's call, and what they ask after it.
    BEFORE = ("VM 목록 보여줘", "vCenter 로그 위치", "ESXi 호스트 연결 끊김 해결 방법")
    AFTER = ("나머지 보여줘", "관련 문서 보여줘", "해결 방법", "다음 내용 보여줘", "2번 보여줘")

    def test_a_no_changes_nothing_in_the_conversation(self):
        # Review R807-2: after the question the gateway asked and dropped, "관련 문서 보여줘" answered "… (앞서 본 KB 312194
        # 외)" -- a page the user never saw. Every follow-up after a "no" is the follow-up without it, byte for byte.
        for upto in range(1, len(self.BEFORE) + 1):
            for follow in self.AFTER:
                with self.subTest(before=self.BEFORE[:upto], follow=follow):
                    plain, probed = self.service(), self.service()
                    for q in self.BEFORE[:upto]:
                        self.ask(plain, q)
                        self.ask(probed, q)
                    noted = []
                    note = probed.handoff.note_answer
                    probed.handoff.note_answer = lambda *a, **k: noted.append(1)
                    for q in ("vCenter 로그 위치", "envoy 로그 경로", "Operations 로그 위치"):
                        self.assertIs(self.marked(probed, q)["log_component"], False)
                    self.assertIs(self.marked(probed, "hostd 로그 위치", name="esx08")["log_component"], False)
                    self.assertEqual(noted, [])
                    probed.handoff.note_answer = note
                    self.assertEqual(self.wire(self.ask(probed, follow)), self.wire(self.ask(plain, follow)))

    def test_a_yes_leaves_the_conversation_where_the_unmarked_question_leaves_it(self):
        # The rows are the user's answer: recorded by the code that records them for the unmarked sentence
        # (_begin_question, _document_answered, _finish_query). So what follows is what follows the unmarked sentence.
        for upto in range(0, len(self.BEFORE) + 1):
            for q in ("hostd 로그 위치", "vpxa 로그 경로", "vmkernel.log 위치 어디야", "fdm 로그 어디야"):
                for follow in self.AFTER + ("ESXi 호스트 로그 위치 (p.1) 보여줘", "VM 목록 보여줘"):
                    with self.subTest(before=self.BEFORE[:upto], q=q, follow=follow):
                        plain, marked = self.service(), self.service()
                        for b in self.BEFORE[:upto]:
                            self.ask(plain, b)
                            self.ask(marked, b)
                        self.ask(plain, q)
                        self.assertIs(self.marked(marked, q)["log_component"], True)
                        self.assertEqual(self.wire(self.ask(marked, follow)), self.wire(self.ask(plain, follow)))
        # It is a turn: the hand-off note says this server answered last, as after any answer.
        svc = self.service()
        noted = []
        svc.handoff.note_answer = lambda *a, **k: noted.append(1)
        self.marked(svc, "hostd 로그 위치")
        self.assertEqual(noted, [1])


def LOG_MARK():
    from vcenter_mcp.tools import LOG_PLACE_MARK
    return LOG_PLACE_MARK


def asyncio_query(svc, sentence):
    import asyncio
    return asyncio.run(svc.query(request=sentence, limit=15))


if __name__ == "__main__":
    unittest.main()
