"""#434 part 2: "관련 kb 찾아줘" after a document answer opens ANOTHER article, not the one just shown.

The follow-up already turns a topic-less "관련 kb 찾아줘" into a document search for the question answered last.
That search finds the article the person has just read first, so the follow-up repeated it with a lower 근거
일치도 and "관련" meant nothing. The server now skips the article on screen and says which one it skipped.
"""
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

import demo_dryrun                                              # noqa: E402
from vcenter_mcp.kb import KnowledgeBase                        # noqa: E402
from vcenter_mcp.tools import slim_result                       # noqa: E402

TWO = {
    "kb-345403.md": ("# vAPI Endpoint service alarm\n\n## Resolution\nWhen the vAPI Endpoint service alarm is "
                     "red, restart the vAPI Endpoint service with service-control --restart vmware-vapi-endpoint "
                     "on the vCenter appliance.\n"),
    "kb-402954.md": ("# vAPI Endpoint service fails to start\n\n## Issue\nThe vAPI Endpoint service does not "
                     "start after an upgrade and the alarm stays red. Check the vAPI Endpoint service logs.\n"),
}
ONE = {"kb-345403.md": TWO["kb-345403.md"]}
ASK = "vAPI Endpoint service 관련 kb 찾아줘"
MORE = "관련 kb 찾아줘"


def _service(docs, directory):
    with tarfile.open(os.path.join(directory, "kb-public.tar"), "w") as tar:
        for name, text in docs.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    svc = demo_dryrun.build(cap=2800)
    svc.kb = KnowledgeBase(source=directory, min_score=0.5).load()
    return svc


class TestAnotherRef(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.svc = _service(TWO, self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_other_article_is_named(self):
        self.assertEqual(self.svc.kb.another_ref("vAPI Endpoint service", "kb-345403"), "KB 402954")
        self.assertEqual(self.svc.kb.another_ref("vAPI Endpoint service", "kb-402954"), "KB 345403")

    def test_no_other_match_is_empty(self):
        self.assertEqual(self.svc.kb.another_ref("zzzz qqqq", "kb-345403"), "")


class TestFollowUp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, svc, sentence):
        return slim_result(asyncio.run(svc.query(request=sentence, limit=20)))

    def test_the_follow_up_skips_the_article_on_screen(self):
        svc = _service(TWO, self.dir)
        first = self._ask(svc, ASK)
        second = self._ask(svc, MORE)
        shown = "KB 345403" if "KB 345403" in first["headline"] else "KB 402954"
        other = "KB 402954" if shown == "KB 345403" else "KB 345403"
        self.assertIn(shown, first["headline"], first)
        self.assertIn(other, second["headline"], second)
        self.assertIn(f"앞서 본 {shown} 외", second["headline"], second)

    def test_with_nothing_else_it_says_so(self):
        # Opening the same article again was the old answer; after the admin QA of #437 it is "no more related ones",
        # naming the article that is on screen.
        svc = _service(ONE, self.dir)
        self._ask(svc, ASK)
        second = self._ask(svc, MORE)
        self.assertIn("더 찾지 못했습니다", second["headline"], second)
        self.assertIn("KB 345403", second["headline"], second)


if __name__ == "__main__":
    unittest.main()
