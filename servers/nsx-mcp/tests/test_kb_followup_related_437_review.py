"""#437 review (NSX side; the vCenter test of the same name has the story): "관련 kb 찾아줘" must not open an article that has nothing to do with the one on screen.

"KB 322249 보여줘" then "관련 kb 찾아줘" opened KB 323107, an NFS article: the sentence has no topic, so the follow-up
searched "... troubleshooting" and took the next hit. A candidate must now also be among the articles the shown
article's own title finds; if none is, the answer says there is no more related document and offers the nearest ones
as questions to ask.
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

import demo_dryrun                                            # noqa: E402
from nsx_mcp.config import Config                             # noqa: E402
from nsx_mcp.spec_index import ApiIndex                       # noqa: E402
from nsx_mcp.tools import ToolService, slim_result            # noqa: E402

def _page(title, heading, body):
    return f"<html><head><title>{title}</title></head><body><h2>{heading}</h2><p>{body}</p></body></html>"


DOCS = {
    "kb-345403.html": _page("vAPI Endpoint service alarm", "Resolution",
                            "When the vAPI Endpoint service alarm is red, restart the vAPI Endpoint service with "
                            "service-control on the vCenter appliance."),
    "kb-402954.html": _page("vAPI Endpoint service fails to start", "Issue",
                            "The vAPI Endpoint service does not start after an upgrade and the alarm stays red. "
                            "Check the vAPI Endpoint service logs."),
    "kb-323107.html": _page("Troubleshooting NFS datastore connectivity issues", "Symptoms",
                            "Troubleshooting NFS datastore connectivity: troubleshooting steps for an NFS mount. "
                            "Troubleshooting resolution for the NFS server. Troubleshooting."),
}


def _service(docs, directory):
    with tarfile.open(os.path.join(directory, "nsx-kb-test.tar"), "w") as tar:
        for name, text in docs.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                 lean_tools=True, read_only=True, spec_source="/nonexistent",
                 kb_source=directory, kb_min_score=0.5)
    return ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())


class TestRelated(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.svc = _service(DOCS, self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=20)))

    def test_the_nearest_articles_are_found_by_the_shown_title(self):
        near = self.svc.kb.related_ids("kb-345403")
        self.assertIn("kb-402954", near)
        self.assertNotIn("kb-323107", near)
        self.assertNotIn("kb-345403", near)
        self.assertEqual(self.svc.kb.related_ids("kb-000000"), [])

    def test_an_unrelated_article_is_not_another_ref(self):
        self.assertEqual(self.svc.kb.another_ref("troubleshooting NFS", "kb-345403", "KB 345403 보여줘"), "")
        self.assertEqual(self.svc.kb.another_ref("vAPI Endpoint service", "kb-345403", "KB 345403 보여줘"), "KB 402954")

    def test_a_sentence_with_a_subject_keeps_its_own_hits(self):
        # The title filter is for a sentence with no topic of its own; "NFS 연결 문제" is about NFS whatever KB 345403 says.
        self.assertEqual(self.svc.kb.another_ref("troubleshooting NFS", "kb-345403", "NFS 연결 문제 해결 방법"), "KB 323107")
        # An unknown sentence ("") leaves the search as it was.
        self.assertEqual(self.svc.kb.another_ref("troubleshooting NFS", "kb-345403"), "KB 323107")

    def test_which_sentences_name_no_topic(self):
        from nsx_mcp.kb import is_topicless
        for text in ("KB 345403 보여줘", "KB 345403 에 대해 알려줘", "그 문서 알려줘", "관련 kb 찾아줘", "show me the article KB 345403"):
            self.assertTrue(is_topicless(text), text)
        for text in ("NFS 연결 문제 해결 방법", "VM 전원이 안 켜져", "KB 345403 인증서 교체 보여줘", ""):
            self.assertFalse(is_topicless(text), text)

    def test_a_topic_less_follow_up_does_not_open_the_unrelated_article(self):
        first = self._ask("KB 345403 보여줘")
        self.assertIn("KB 345403", first["headline"], first)
        second = self._ask("관련 kb 찾아줘")
        self.assertNotIn("KB 323107", second["headline"], second)
        self.assertIn("더 찾지 못했습니다", second["headline"], second)
        self.assertIn("앞서 본 KB 345403 외", second["headline"], second)

    def test_the_nearest_ones_are_offered_as_questions_to_ask(self):
        self._ask("KB 345403 보여줘")
        second = self._ask("관련 kb 찾아줘")
        chips = second.get("next") or []
        self.assertTrue(any(c.startswith("KB 402954") for c in chips), second)
        self.assertFalse(any("323107" in c for c in chips), second)
        self.assertFalse(any(c.startswith("KB 345403") for c in chips), second)

    def test_a_related_article_is_still_opened(self):
        self._ask("vAPI Endpoint service 관련 kb 찾아줘")
        second = self._ask("관련 kb 찾아줘")
        self.assertTrue("KB 402954" in second["headline"] or "KB 345403" in second["headline"], second)
        self.assertNotIn("KB 323107", second["headline"], second)


if __name__ == "__main__":
    unittest.main()
