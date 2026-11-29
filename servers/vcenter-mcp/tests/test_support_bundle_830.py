"""#768 G-02 (#830): "vCenter 로그 번들 어디서 받아?" opened KB 326327 (suspending a VM) and "… 다운로드는 어디서 해?" the VCF Operations
support bundle page -- no loaded page is about a vCenter support bundle. The operations memo's vCenter log section now says the
three places, and its title is added to the search for this whole sentence only.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_support_bundle_830
"""
import asyncio
import io
import json
import logging
import os
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                    # noqa: E402
from vcenter_mcp import kb                            # noqa: E402
from vcenter_mcp.config import Config                 # noqa: E402
from vcenter_mcp.spec_index import ApiIndex           # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result, wire_len, next_into_note   # noqa: E402
from vcenter_mcp import suggest                       # noqa: E402

REAL = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "kb", "vcenter"))
THREE = ("Export System Logs", "Create Support Bundle", "vc-support")

TAKEN = ("vCenter 로그 번들 어디서 받아?", "vCenter 로그 번들 다운로드는 어디서 해?", "vCenter 지원 번들 받는 방법",
         "vCenter support bundle 어디서 받아", "vCenter 로그 번들 수집 방법", "vcenter 지원 번들 어떻게 받아?",
         "VCSA 로그 번들 생성 방법 알려줘", "vCenter Server 진단 번들 어디서 받아요?", "vCenter 의 지원 번들 받는 법",
         "vCenter log bundle 수집 방법", "vCenter 로그번들 어디서 받아?", "vCenter 로그 번들 생성 방법이 뭐야?",
         "vCenter 로그 번들 어디서 받아야 해?", "vCenter Server Appliance 로그 번들 어디서 받아?", "vCenter 로그 번들 어디서 받아？")
# A failure, a size, a refusal, a place it is kept, another product or host, no product, English how-to: main's.
LEFT = ("vCenter 로그 번들 다운로드 실패", "vCenter 로그 번들 크기가 너무 커", "vCenter 로그 번들 말고 vpxd 로그만 보여줘",
        "vCenter 로그 번들 수집 중 오류 나", "vCenter 로그 번들 어디에 저장돼?", "vCenter 로그 번들 안 받아져",
        "esx08 로그 번들 어디서 받아?", "ESXi 지원 번들 받는 방법", "NSX 지원 번들 받는 방법", "VCF Operations 지원 번들 받는 방법",
        "지원 번들 어디에서 받아?", "로그 번들 수집 방법", "how to collect vCenter support bundle", "vCenter support bundle",
        "vCenter 로그 위치", "vc-support 어떻게 실행해", "지금 vCenter 로그 번들 어디서 받아?", "vCenter 로그 번들 어디서 받아? 그리고 hostd 로그",
        "vCenter 로그 번들 어디서 받아서분석해", "vCenter 로그 번들 어디서 못 받아?", "vCenter 로그 번들 어디서 받는지 모르겠어",
        # Who got one and when (#831 review R831b P2-1): the logs'.
        "vCenter 로그 번들 어디서 받았는지 알려줘", "vCenter 로그 번들 어떻게 수집됐어?", "vCenter 지원 번들 어떻게 생성했어?", "vCenter 로그 번들 어디서 받았어?", "vCenter 로그 번들 어떻게 받았지?", "vCenter 로그 번들 어떻게 수집했는지 알려줘", "vCenter 지원 번들 어떻게 만들어졌어?")


class TheSentenceIsTheWholeQuestion(unittest.TestCase):

    def test_these_get_the_memo_title(self):
        for text in TAKEN:
            with self.subTest(text=text):
                self.assertEqual(kb.support_bundle_hint(text), kb.SUPPORT_BUNDLE_HINT)

    def test_these_are_mains(self):
        for text in LEFT:
            with self.subTest(text=text):
                self.assertEqual(kb.support_bundle_hint(text), "")


def _service(source, translate="all"):
    demo_dryrun.build(2800)
    config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, kb_response_chars=2400,
                    kb_translate=translate, enable_vim=True, lean_tools=True, turn_memory="global", kb_source=source)
    index = ApiIndex()
    index.add_spec(demo_dryrun.SPEC, "vcenter")
    svc = ToolService(config, index, demo_dryrun.Rest())
    svc.vim = demo_dryrun.Vim()
    return svc


def _lean(svc, sentence):
    # As the deployed lean server finishes it (server.py): slim, starter, the finished chip lines.
    out = slim_result(asyncio.run(svc.query(request=sentence, limit=15)))
    cap = 2400 if out.get("source") == "kb" else 2800
    suggest.starter(out, sentence, cap, wire_len, True)
    return next_into_note(out, cap, True)


@unittest.skipUnless(os.path.isdir(REAL) and any(n.startswith("opsnote") for n in os.listdir(REAL)), "no opsnote bundle")
class TheFirstAnswerSaysTheThreePlaces(unittest.TestCase):
    """#831 review R831-1: as a search hint the title found the right section but the excerpt was its vpxd.log row."""

    def test_on_the_shipped_bundle_at_the_deployed_caps(self):
        for translate in ("all", "kb", "none"):
            svc = _service(REAL, translate)
            for text in TAKEN:
                with self.subTest(translate=translate, text=text):
                    out = _lean(svc, text)
                    shown = json.dumps(out, ensure_ascii=False)
                    for word in THREE:
                        self.assertIn(word, shown)
                    self.assertLessEqual(wire_len(out), 2400)


class TheHintNeedsTheMemo(unittest.TestCase):

    def test_a_knowledge_base_without_the_memo_searches_the_sentence_as_said(self):
        # #831 review R831-2: the wiring in `answer`, not only the helper -- without the memo (the NSX bundle) nothing is opened.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        page = "<html><head><title>Collect logs</title></head><body><h2>Resolution</h2><p>Use the vSphere Client.</p></body></html>"
        data = page.encode()
        with tarfile.open(os.path.join(tmp.name, "docs.tar"), "w") as tar:
            info = tarfile.TarInfo("kb-100001.html")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        base = kb.KnowledgeBase(source=tmp.name).load()
        with self.assertLogs("vcenter_mcp.kb", level="INFO") as said:
            logging.getLogger("vcenter_mcp.kb").info("marker")
            base.answer("vCenter 로그 번들 어디서 받아?")
        self.assertFalse([m for m in said.output if "opens the memo section" in m], said.output)

    def test_with_the_memo_the_section_is_opened(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        note = ("# 로그 파일 위치\n\n## vCenter 지원 번들 받는 곳 (p.1)\n\n"
                "- vSphere Client: Export System Logs.\n- VAMI: Create Support Bundle.\n- VCSA 셸: `vc-support`.\n").encode("utf-8")
        with tarfile.open(os.path.join(tmp.name, "opsnote-test.tar.gz"), "w:gz") as tar:
            info = tarfile.TarInfo("opsnote-log-file-locations.md")
            info.size = len(note)
            tar.addfile(info, io.BytesIO(note))
        base = kb.KnowledgeBase(source=tmp.name).load()
        with self.assertLogs("vcenter_mcp.kb", level="INFO") as said:
            base.answer("vCenter 로그 번들 어디서 받아?")
        self.assertTrue([m for m in said.output if "opens the memo section" in m], said.output)


    def test_without_the_memo_no_hint_is_added(self):
        class Store:
            def doc_ids(self):
                return ["kb-326327"]

            def positions(self, kb_id):
                return [0]

            def section(self, p):
                return type("S", (), {"heading": "Resolution", "text": ""})()
        base = kb.KnowledgeBase.__new__(kb.KnowledgeBase)
        base.store = Store()
        self.assertFalse(base._has_heading(kb.SUPPORT_BUNDLE_HINT))


if __name__ == "__main__":
    unittest.main()
