"""#830 K-42: "나머지 보여줘" after the redeploy ask-back read on from the page before it.

"NSX Edge 노드 재배포 방법" opens a long page (p.3859 on 159) and leaves its rest; "재배포 방법" names nothing and is asked
back ("무엇을 재배포하는지 알려 주세요", no page opened); "나머지 보여줘" then printed the Edge page "(이어서)" as if the
ask-back had opened it. Now the ask-back ends the page being read: "나머지" says there is no document to continue. A cut list
before it is still continued and "더 자세히" still names the article before it, as on main.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_redeploy_rest_k42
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
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun  # noqa: E402
from vcenter_mcp.kb import KnowledgeBase  # noqa: E402
from vcenter_mcp.tools import slim_result  # noqa: E402

STEPS = "".join(f"<h2>Step {i}</h2><p>" + ("Open NSX Manager and select the Edge node, then review the settings carefully. " * 6)
                + "</p>" for i in range(1, 30))
PAGE = (f"<html><head><title>Redeploy an NSX Edge Node</title></head><body><h1>Redeploy an NSX Edge Node</h1>{STEPS}"
        "</body></html>").encode()


class TheAskBackEndsThePageBeingRead(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.mkdtemp()
        with tarfile.open(os.path.join(cls.directory, "kb.tar"), "w") as archive:
            info = tarfile.TarInfo("kb-100002.html")
            info.size = len(PAGE)
            archive.addfile(info, io.BytesIO(PAGE))
        cls.kb = KnowledgeBase(source=cls.directory, min_score=0.5).load()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.directory, ignore_errors=True)

    def _run(self, *questions):
        svc = demo_dryrun.build(cap=2800)
        svc.kb = self.kb
        return [slim_result(asyncio.run(svc.query(request=q))) for q in questions]

    def test_the_page_is_long_enough_to_have_a_rest(self):
        first, rest = self._run("NSX Edge 노드 재배포 방법", "나머지 보여줘")
        self.assertIn("나머지 보여줘", first.get("next") or [])
        self.assertIn("(이어서)", rest.get("headline") or "")

    def test_after_the_ask_back_the_rest_is_not_the_page_before_it(self):
        for ask in ("재배포 방법", "재배포 어떻게 해?", "vCenter 재배포 방법", "NSX Manager 재배포 절차"):
            with self.subTest(ask=ask):
                first, asked, rest = self._run("NSX Edge 노드 재배포 방법", ask, "나머지 보여줘")
                self.assertIn("재배포하는지", asked.get("headline") or "")
                self.assertNotIn("(이어서)", rest.get("headline") or "")
                self.assertTrue((rest.get("headline") or "").startswith("이어서 보여줄 문서가 없습니다"), rest)

    def test_a_list_before_the_ask_back_is_still_continued(self):
        _, _, rest = self._run("VM 목록 보여줘", "재배포 방법", "나머지 보여줘")
        self.assertIn("21~40", rest.get("headline") or "")

    def test_more_detail_still_names_the_article_before_it(self):
        _, _, more = self._run("NSX Edge 노드 재배포 방법", "재배포 방법", "더 자세히")
        self.assertIn("KB 100002", more.get("headline") or "")

    def test_with_nothing_asked_of_this_server_before_the_ask_back_still_ends_the_page(self):
        # Review R837 P2-1: the gateway's nsx_query opened the page; this server had no slot, kept no hint, and "나머지"
        # redirected to NSX, which read on from its Edge page.
        asked, rest = self._run("재배포 방법", "나머지 보여줘")
        self.assertIn("재배포하는지", asked.get("headline") or "")
        self.assertTrue((rest.get("headline") or "").startswith("이어서 보여줄 문서가 없습니다"), rest)

    def test_asking_the_page_again_reads_it_again(self):
        _, _, again, rest = self._run("NSX Edge 노드 재배포 방법", "재배포 방법", "NSX Edge 노드 재배포 방법", "나머지 보여줘")
        self.assertIn("(이어서)", rest.get("headline") or "")


if __name__ == "__main__":
    unittest.main()
