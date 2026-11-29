"""#655 K-01·K-07 on the NSX bundle: a version raised and an impact question, the copy of vcenter-mcp's kb.py rules.

The pasted error message (kb-line N75: "Operation is not allowed for the current user 오류" opens KB 446503, another message's
article) was taken out of #682 and moved after the demo (#655); the sentences its reviews found answered right on main are
kept so here. Run against the NSX bundle, the way kb_line.py builds the service.
"""
import asyncio
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
KBDIR = os.path.join(REPO, "kb", "nsx")


def service():
    import demo_dryrun
    from nsx_mcp.config import Config
    from nsx_mcp.spec_index import ApiIndex
    from nsx_mcp.tools import ToolService
    config = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                    lean_tools=True, read_only=True, spec_source="/nonexistent", kb_source=KBDIR)
    return ToolService(config, ApiIndex(), demo_dryrun.FakeNsx())


@unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)),
                     "kb/nsx bundle not in this checkout")
class TestWithTheNsxBundle(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.svc = service()

    def headline(self, q):
        return asyncio.run(self.svc.query(request=q, limit=20)).get("headline") or ""

    def test_the_article_that_quotes_the_message_opens(self):
        q = "This feature is not supported with the current applied license 오류 NSX 9.1"
        self.assertTrue(self.headline(q).startswith("KB 446503"), self.headline(q))

    def test_raising_the_nsx_version_opens_the_upgrade_chapter(self):
        self.assertIn("p.2581", self.headline("NSX 매니저 버전 올리기"))

    def test_an_english_question_or_symptom_with_not_in_it_is_searched_as_on_main(self):
        # R682-1: the first one lost KB 322497 "Transport nodes controller connectivity status is UNKNOWN" to "not found";
        # R682r2-1: the second lost KB 397158 "Edge TEP gateway not reachable from Host TEP".
        for q, kb_id in (("Why is the transport node not connected to NSX Manager", "KB 322497"),
                         ("TEP is not reachable from the host", "KB 397158")):
            with self.subTest(q=q):
                self.assertTrue(self.headline(q).startswith(kb_id), self.headline(q))

    def test_a_version_raised_of_something_no_nsx_document_has_is_not_found(self):
        # R682r2-5: with the version taken out, "upgrading" and the shared stem of "operator" and "operations" opened p.2543 "Perform the Upgrade to VCF
        # Operations 9.1"; main said not found, and so does a page that must say each rare word of the thing raised.
        self.assertIn("찾지 못했습니다", self.headline("GPU Operator 버전 올리기"))

    def test_an_edge_node_going_down_does_not_open_the_licence_server_downtime_page(self):
        # R682-4: p.2645 "License Server Downtime Impact" won on "impact" and "downtime" alone.
        self.assertNotIn("p.2645", self.headline("Edge 노드 다운되면 어떤 영향이 있어?"))


if __name__ == "__main__":
    unittest.main()
