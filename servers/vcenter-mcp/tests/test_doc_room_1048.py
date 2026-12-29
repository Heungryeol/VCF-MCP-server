"""A document answer leaves the gateway's next-turn sentence its room (#1040 QA P2, admin 12-12; #1048 QA)."""
import unittest
from types import SimpleNamespace

from vcenter_mcp.kb import DOC_NEXT_TURN_ROOM, KnowledgeBase
from vcenter_mcp.tools import ToolService


def service(max_chars, kb_chars):
    return SimpleNamespace(config=SimpleNamespace(max_response_chars=max_chars, kb_response_chars=kb_chars))


class TestTheDocumentBudgetLeavesTheRoom(unittest.TestCase):

    def test_the_budget_is_the_cap_less_the_room(self):
        # #1048 QA P3-3: the gateway test mirrors server.py and did not fail with this half undone.
        for max_chars, kb_chars, cap in ((2000, 2400, 2400), (2000, 0, 2000), (1000, 800, 800)):
            self.assertEqual(ToolService._kb_budget(service(max_chars, kb_chars)), cap - DOC_NEXT_TURN_ROOM)

    def test_a_document_answer_is_measured_by_the_smaller_cap(self):
        # #1048 QA P3-1: with VC_KB_RESPONSE_CHARS unset, the lines added after the fit took the room back.
        from vcenter_mcp.tools import doc_cap
        self.assertEqual(doc_cap(service(2000, 0).config, {"source": "kb"}), 2000 - DOC_NEXT_TURN_ROOM)
        self.assertEqual(doc_cap(service(2000, 0).config, {"source": "rest"}), 2000)
        # The document cap set apart: the larger of the answer's cap and the document's less the room. It was the answer's
        # alone -- 2,000 under the deployed 2,000/2,400, and a page fitted to 2,359 lost "나머지 보여줘" past 2,000
        # characters (#1048 post-merge review P2, admin 12-13; test_doc_middle_page_chip counts them).
        self.assertEqual(doc_cap(service(2000, 2400).config, {"source": "kb"}), 2400 - DOC_NEXT_TURN_ROOM)
        self.assertEqual(doc_cap(service(2000, 2400).config, {"source": "rest"}), 2000)
        self.assertEqual(doc_cap(service(2800, 2400).config, {"source": "kb"}), 2800)      # as before #1038: unchanged
        self.assertEqual(doc_cap(service(2400, 2400).config, {"source": "kb"}), 2400)

    def test_the_document_continues_line_is_switched_by_the_cap_before_the_room(self):
        # #1048 QA r2 P2: at 2,000 with the document cap unset the fit is 1,959, and the "Document continues" line
        # (2026-10-16: "나머지 0개는 '나머지 보여줘' 로" under a release note) went from every middle page.
        from vcenter_mcp.tools import _CONTINUE_PROMPTS, note_doc_continues
        page = {"source": "kb", "note": "Docs.", "next": [sorted(_CONTINUE_PROMPTS)[0]], "data": [{"excerpt": "x" * 400}]}
        on = dict(page)
        note_doc_continues(on, 2000 - DOC_NEXT_TURN_ROOM, gate=2000)
        self.assertIn("only continuation offer", on["note"])
        off = dict(page)
        note_doc_continues(off, 1500 - DOC_NEXT_TURN_ROOM, gate=1500)
        self.assertNotIn("only continuation offer", off["note"])

    def test_the_rich_shape_is_judged_before_the_room(self):
        # #1048 QA P2-1: at 2,000 with the document cap unset, the Broadcom link and summary left every KB page -- the
        # budget handed to the knowledge base was 1,959, under the 2,000 line. The line is read with the room put back.
        import inspect
        src = inspect.getsource(KnowledgeBase)
        self.assertIn("cap + DOC_NEXT_TURN_ROOM >= self._RICH_CAP", src)
        self.assertNotIn("rich = cap >= self._RICH_CAP", src)

if __name__ == "__main__":
    unittest.main()
