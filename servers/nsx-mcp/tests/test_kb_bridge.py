"""A problem sentence gets the live table AND the article as the next question.

"트랜스포트 노드 상태가 Unknown 이고 터널이 안 떠" reads as a live check
("상태") and the transport-node table is a fair first answer -- all six were
`success` on the lab. But KB 324194 is what the user came for, and nothing
offered it (2026-10-07). With documents loaded, a sentence that describes a
problem now carries the nearest article in `next`; a plain list question
does not.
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

ARTICLE = """<html><head><title>NSX Host or Edge Transport Nodes have a status of
"Unknown" and Tunnels are "Not Available" or "Validation Errors"</title></head>
<body><h1>NSX Host or Edge Transport Nodes have a status of "Unknown" and Tunnels
are "Not Available"</h1>
<p>Article ID: 324194</p>
<h2>Symptoms</h2>
<p>Transport nodes show a status of Unknown in the NSX Manager UI. Tunnels are
listed as Not Available or show Validation Errors. BFD sessions between TEPs
are down.</p>
<h2>Cause</h2>
<p>The transport node cannot reach the NSX Manager cluster on TCP 1234/1235, or
the TEP interfaces cannot reach each other on UDP 6081 (Geneve).</p>
<h2>Resolution</h2>
<ol><li>On the host run <code>esxcli network ip connection list | grep 1234</code>
and confirm the connection to the manager is ESTABLISHED.</li>
<li>Check TEP connectivity with <code>vmkping ++netstack=vxlan -s 1572 -d
&lt;remote TEP&gt;</code>.</li>
<li>Restart the nsx-proxy service if the manager connection stays down:
<code>/etc/init.d/nsx-proxy restart</code>.</li></ol>
</body></html>"""


def _tar(directory: str) -> None:
    with tarfile.open(os.path.join(directory, "nsx-kb-test.tar"), "w") as archive:
        data = ARTICLE.encode()
        info = tarfile.TarInfo(name="kb-324194.html")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))


class TestLiveAnswerOffersTheArticle(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                     lean_tools=True, read_only=True, spec_source="/nonexistent",
                     kb_source=self.dir, kb_min_score=0.5)
        self.svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())
        self.assertTrue(self.svc.kb.available())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_a_problem_sentence_gets_the_table_and_the_article(self):
        out = self._ask("트랜스포트 노드 상태가 Unknown 이고 터널이 안 떠")
        self.assertEqual(out["used"]["query"], "transport_nodes", out)
        offered = [n for n in out.get("next", []) if "324194" in n]
        self.assertTrue(offered, out.get("next"))
        # Asking the offered line routes to the document.
        doc = self._ask(offered[0])
        self.assertEqual(doc.get("source"), "kb", doc)

    def test_a_plain_list_question_does_not_drag_in_a_document(self):
        out = self._ask("트랜스포트 노드 상태 보여줘")
        self.assertEqual(out["used"]["query"], "transport_nodes", out)
        self.assertFalse([n for n in out.get("next", []) if n.startswith("KB ")], out.get("next"))

    def test_a_how_question_still_goes_straight_to_the_document(self):
        out = self._ask("트랜스포트 노드가 Unknown 으로 나오고 터널이 Not Available 일 때 해결 방법")
        self.assertEqual(out.get("source"), "kb", out)

    def test_a_symptom_with_no_route_is_answered_by_a_strong_document(self):
        # "VCF 9 새로 배포했는데 엣지와 호스트 사이 터널이 안 떠" matched no
        # pinned route and came back as "물어볼 수 있는 것" although KB 417250
        # answers it (2026-10-12). No route + a clear document match -> the
        # document. A sentence nothing matches still gets the list.
        out = self._ask("새로 배포했는데 TEP 사이 터널이 안 떠")
        self.assertEqual(out.get("source"), "kb", out)
        self.assertIn("324194", out.get("headline", ""))
        out = self._ask("커피 추천해줘")
        self.assertEqual(out.get("error"), "no_match", out)


if __name__ == "__main__":
    unittest.main()


class TestALiveSentenceNeverReadsOnFromTheDocument(unittest.TestCase):
    """After a document answer, "보안 그룹 상세와 그 그룹을 사용하는 VM 의
    갯수도 알려줘" was taken as "read on" ("상세") from the Edge Cluster
    page and came back as a document fragment (2026-10-07)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800,
                     lean_tools=True, read_only=True, spec_source="/nonexistent",
                     kb_source=self.dir, kb_min_score=0.5)
        self.svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_groups_with_counts_after_a_document(self):
        doc = self._ask("트랜스포트 노드가 Unknown 으로 나오고 터널이 Not Available 일 때 해결 방법")
        self.assertEqual(doc.get("source"), "kb", doc)
        out = self._ask("보안 그룹 상세와 그 그룹을 사용하는 VM 의 갯수도 알려줘")
        self.assertEqual(out["used"]["query"], "groups", out)
        self.assertIn("| g-web | 7 |", out["data"]["table"])
        self.assertIn("멤버 VM 합계 9대", out["headline"])


class TestAMissEndsThePageBeforeIt(unittest.TestCase):
    """QA #66 E5a (mirror of vCenter's): "KB 999999 보여줘" answered "못 찾았습니다" and the "나머지
    보여줘" right after it continued the document from before the miss."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        cfg = Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=700,
                     kb_response_chars=500, lean_tools=True, read_only=True, spec_source="/nonexistent",
                     kb_source=self.dir, kb_min_score=0.5)
        self.svc = ToolService(cfg, ApiIndex(), demo_dryrun.FakeNsx())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_the_rest_after_a_miss_is_not_the_earlier_document(self):
        first = self._ask("KB 324194 보여줘")
        self.assertIn("나머지 보여줘", first.get("next", []), first)
        missed = self._ask("KB 999999 보여줘")
        self.assertEqual(missed.get("data"), [], missed)
        out = self._ask("나머지 보여줘")
        self.assertFalse(str(out.get("headline", "")).endswith("(이어서)"), out)
        self.assertFalse(out.get("data"), out)
        # Without a miss in between the page goes on as before.
        self._ask("KB 324194 보여줘")
        self.assertTrue(self._ask("나머지 보여줘")["headline"].endswith("(이어서)"))
