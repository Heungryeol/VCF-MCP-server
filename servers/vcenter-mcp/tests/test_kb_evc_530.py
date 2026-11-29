"""Issue #530 (#460 admin QA fourth and fifth passes; 159 re-check 11-12): what stayed after #460.

  F10  "EVC 모드 설정 방법" opened KB 318962's Workaround -- the vMotion-failure article whose fix is to turn EVC off for a
       while -- and "EVC 끄는 방법" opened KB 324552 ("Enable EVC in vCenter Server ..."): the two the wrong way round.
       kb.evc_hint says which way the sentence turns EVC, in the documents' words; vCenter's tools.query adds it to the
       search like host_connection_hint and tale_part_hint.
  F11  "vCenter 업그레이드 절차 요약해줘" mapped the REST API book (p.8313, 205 sections): the outline path searched with
       limit=1, so search() reranked only eight candidates and the general pages were not among them.
  F13  "셧다운된" read as a thing that is down, and "재부팅하지 않을 경우" (a choice not to reboot) as a host that does not boot.
  F14  _TROUBLE's "않아" took "않아도" ("VM 을 재부팅하지 않아도 되는 방법") as trouble.
  F15  "다운되면 · 다운되는 경우 · 다운될 때 · 다운되어 있을 때 · 다운 시" were not read as a thing that is down.

  5    "VM 이 응답하지 않을 때 방법", "VM 이 다운된 경우 방법", "호스트가 다운되어 있을 때 방법", "VM 을 끄지 않아도 되는
       업그레이드 방법" were answered with the VM or host list: "VM"/"호스트" is a live word (rung 9). kb.asks_how_when_trouble_530
       (rung 5'+) reads a how word right after a trouble's condition, or a way that needs no downtime, as a document.

Not here: F8 (Korean nouns with no English in the glossary) -- the issue stays open for it.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_evc_530
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from vcenter_mcp.kb import _PROBLEM_NAMED, _TROUBLE, asks_how_when_trouble_530, evc_hint, wants_kb   # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
KBDIR = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "vcenter"))
HAS_BUNDLE = os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR))

TURN_ON = ("EVC 모드 설정 방법", "vSphere 클러스터 EVC 활성화 절차", "EVC mode enable 방법", "EVC 모드 켜는 방법",
           "EVC 구성 방법", "클러스터 EVC 켜는 법", "EVC 설정하려면 어떻게 해?")
TURN_OFF = ("EVC 끄는 방법", "EVC 모드 비활성화 방법", "EVC 해제 절차", "EVC disable 방법")


class TestWhichWayEvcTurns(unittest.TestCase):

    def test_on(self):
        for q in TURN_ON:
            with self.subTest(q=q):
                self.assertEqual(evc_hint(q), "Enable EVC")

    def test_off(self):
        for q in TURN_OFF:
            with self.subTest(q=q):
                self.assertEqual(evc_hint(q), "disable Enhanced vMotion Compatibility EVC")

    def test_nothing_turned_or_no_evc(self):
        for q in ("EVC 란?", "EVC 모드 확인", "EVC 모드 낮추는 방법", "vMotion 오류 해결", "클러스터 설정 방법", ""):
            with self.subTest(q=q):
                self.assertEqual(evc_hint(q), "")


class TestTheTroubleWords(unittest.TestCase):

    def test_shut_down_and_a_choice_not_to_reboot_are_no_trouble(self):
        for q in ("셧다운된 ESXi 호스트 켜는 방법", "셧 다운된 호스트 켜기", "스케일 다운된 노드", "다운시켜야 해?",
                  "ESXi 호스트를 재부팅하지 않을 경우 영향", "서비스를 재시작하지 않을 경우 영향", "재시작하지 않을 경우 방법"):
            with self.subTest(q=q):
                self.assertIsNone(_PROBLEM_NAMED.search(q), q)

    def test_the_forms_of_being_down_are_trouble(self):
        for q in ("호스트가 다운됐을 때", "다운된 VM", "VM 이 다운되면 어떻게 해", "호스트가 다운되는 경우", "다운될 때 방법",
                  "다운되어 있을 때 확인", "다운 시 조치", "VM 이 부팅하지 않을 때",
                  # (#571 admin QA) the subject is what does not come back, not a choice not to restart it
                  "VM 이 재시작하지 않을 때", "호스트가 재부팅하지 않을 때", "VM이 재시작하지 않는 경우"):
            with self.subTest(q=q):
                self.assertIsNotNone(_PROBLEM_NAMED.search(q), q)

    def test_need_not_is_no_trouble(self):
        for q in ("VM 을 재부팅하지 않아도 되는 방법", "VM 을 끄지 않아도 되는 업그레이드 방법", "중단하지 않아야 하는 서비스"):
            with self.subTest(q=q):
                self.assertIsNone(_TROUBLE.search(q), q)
        self.assertIsNotNone(_TROUBLE.search("VM 이 응답하지 않아"))


HOW_WHEN_TROUBLE = ("VM 이 부팅하지 않을 때 방법", "VM 이 작동하지 않을 때 방법", "VM 이 응답하지 않을 때 방법",
                    "VM 이 시작하지 않을 때 방법", "VM 이 다운됐을 때 방법", "VM 이 다운된 경우 방법", "VM 이 다운될 때 방법",
                    "VM 이 hung 상태일 때 방법", "VM 을 끄지 않아도 되는 업그레이드 방법", "호스트가 다운되어 있을 때 방법",
                    "VM 이 부팅되지 않을 때 어떻게 해?", "VM 이 재시작하지 않을 때 방법")


class TestAHowToUnderATrouble(unittest.TestCase):

    def test_is_a_document(self):
        for q in HOW_WHEN_TROUBLE:
            with self.subTest(q=q):
                self.assertTrue(asks_how_when_trouble_530(q), q)
                self.assertTrue(wants_kb(q), q)

    def test_rows_a_name_or_no_how_stay(self):
        for q in ("VM 이 응답하지 않을 때 몇 대야?", "VM 이 응답하지 않을 때 목록 보여줘", "esx08 이 다운됐을 때 방법",
                  "호스트가 다운된 VM 목록", "다운된 VM 보여줘", "VM 이 응답하지 않아", "서비스를 재시작하지 않을 경우 영향"):
            with self.subTest(q=q):
                self.assertFalse(asks_how_when_trouble_530(q), q)
        for q in ("VM 이 응답하지 않을 때 몇 대야?", "다운된 VM 보여줘"):
            with self.subTest(q=q):
                self.assertFalse(wants_kb(q), q)


@unittest.skipUnless(HAS_BUNDLE, "kb/vcenter bundle not in this checkout")
class TestWithTheLoadedDocuments(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._saved = os.environ.get("VC_KB_CACHE")
        os.environ["VC_KB_CACHE"] = os.path.join(cls._tmp.name, "kb.json")
        import demo_dryrun
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService, slim_result
        demo_dryrun.build(2800)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                        lean_tools=True, turn_memory="none", kb_source=KBDIR, kb_response_chars=2400, kb_translate="all")
        cls.service = ToolService(config, index, demo_dryrun.Rest())
        cls.service.vim = demo_dryrun.Vim()
        cls.slim = staticmethod(slim_result)

    @classmethod
    def tearDownClass(cls):
        if cls._saved is None:
            os.environ.pop("VC_KB_CACHE", None)
        else:
            os.environ["VC_KB_CACHE"] = cls._saved
        cls._tmp.cleanup()

    def head(self, q):
        return str(self.slim(asyncio.run(self.service.query(request=q, limit=15))).get("headline") or "")

    def test_turning_evc_on_opens_the_enable_article(self):
        for q in ("EVC 모드 설정 방법", "vSphere 클러스터 EVC 활성화 절차", "EVC mode enable 방법", "EVC 모드 켜는 방법"):
            with self.subTest(q=q):
                self.assertTrue(self.head(q).startswith("KB 324552"), self.head(q))

    def test_turning_evc_off_opens_the_workaround(self):
        for q in ("EVC 끄는 방법", "EVC 모드 비활성화 방법"):
            with self.subTest(q=q):
                self.assertTrue(self.head(q).startswith("KB 318962 · Workaround"), self.head(q))

    def test_the_upgrade_outline_is_not_the_api_book(self):
        head = self.head("vCenter 업그레이드 절차 요약해줘")
        self.assertIn("개요", head)
        self.assertNotIn("p.8313", head)

    def test_a_how_to_under_a_trouble_is_no_inventory_list(self):
        for q in HOW_WHEN_TROUBLE:
            with self.subTest(q=q):
                out = self.slim(asyncio.run(self.service.query(request=q, limit=15)))
                self.assertEqual(out.get("source"), "kb", out)

    def test_a_shut_down_host_is_not_the_power_off_failure(self):
        self.assertNotIn("KB 320877", self.head("셧다운된 ESXi 호스트 켜는 방법"))


if __name__ == "__main__":
    unittest.main()
