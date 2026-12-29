"""The outline's second page goes out without the server's own key, and within the document cap (#1055 QA P3-1).

"NSX 업그레이드 절차 요약해줘" is answered with the document's outline ("VCF 9.1 문서 p.2577 · 개요 · 절 30개"), and
"나머지 보여줘" with the sections left ("… p.2583 · 개요 · 절 30개 (이어서)"). That second page went out with `_article`
-- the document's id, which kb.continue_from puts on for its caller and the "나머지" path (NsxQuery._rest) never took off --
and so 2,457 characters under a document cap of 2,400. vCenter's "나머지" path had the same; kb.py is one file for both.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_outline_rest_page_1055
"""
import asyncio
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
KBDIR = os.path.join(REPO, "kb", "nsx")
HAS_BUNDLE = os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR))


def service(max_chars, kb_chars):
    import demo_dryrun
    from nsx_mcp.config import Config
    from nsx_mcp.spec_index import ApiIndex
    from nsx_mcp.tools import ToolService
    config = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=max_chars, lean_tools=True,
                    read_only=True, spec_source="/nonexistent", kb_source=KBDIR, kb_response_chars=kb_chars)
    return ToolService(config, ApiIndex(), demo_dryrun.FakeNsx())


@unittest.skipUnless(HAS_BUNDLE, "kb/nsx bundle not in this checkout")
class TestTheOutlinesSecondPage(unittest.TestCase):

    def test_it_carries_no_key_of_the_servers_own_and_keeps_to_the_document_cap(self):
        from nsx_mcp.tools import slim_result, wire_len
        for max_chars, kb_chars in ((2000, 2400), (2800, 0)):
            with self.subTest(answer_cap=max_chars, document_cap=kb_chars):
                svc = service(max_chars, kb_chars)
                first = slim_result(asyncio.run(svc.query(request="NSX 업그레이드 절차 요약해줘")))
                self.assertEqual(first["headline"], "VCF 9.1 문서 p.2577 · 개요 · 절 30개")
                page = slim_result(asyncio.run(svc.query(request="나머지 보여줘")))
                self.assertEqual(page["headline"], "VCF 9.1 문서 p.2583 · 개요 · 절 30개 (이어서)")
                self.assertEqual([key for key in page if str(key).startswith("_")], [])
                self.assertLessEqual(wire_len(page), kb_chars or max_chars)
                self.assertEqual(page.get("more"), "no")
                # And the outline ended there: the next "나머지 보여줘" says so.
                self.assertIn("문서의 끝", slim_result(asyncio.run(svc.query(request="나머지 보여줘")))["headline"])


if __name__ == "__main__":
    unittest.main()
