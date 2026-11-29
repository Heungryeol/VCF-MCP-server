"""VKS answers offer what to ask next, take a container OOM question, and give documents the vCenter shape.

#492: none of the 23 VKS state and document answers carried a question to ask next (159, 2026-11-11, VKS 32).
#493: "OOM 으로 죽은 컨테이너 있어?" named no Kubernetes word and was no_match, though the OOM view exists.
#494: the document answer came out titled with the file name ("vcf91-troubleshooting-vsphere-supervisor") and no
headline, and the model printed the instructions' " · <source_url>" literally after it.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vks_next_docs_492
"""
import importlib.util
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import vks                     # noqa: E402
from test_vks import FakeKB, OpsRest, ask, service   # noqa: E402

# Every offered sentence and the view it must come back to.
WHERE = {
    "실행 안 되는 파드 있어?": "pods", "재시작 많은 파드 보여줘": "pods", "OOM 으로 죽은 컨테이너 있어?": "oom",
    "Supervisor 노드 상태": "nodes", "Supervisor 서비스 상태": "services", "VKS 클러스터 상태 알려줘": "overview",
    "vSphere 네임스페이스 목록": "vsphere_ns", "Supervisor 네임스페이스 목록": "namespaces",
    "Supervisor Deployment 목록 보여줘": "workloads", vks.ALERTS_NEXT: "alerts",
}


class TestEveryOfferIsAnsweredHere(unittest.TestCase):

    def test_each_offered_sentence_comes_back_to_its_view(self):
        offered = {line for lines in vks._NEXT.values() for line in lines} | {vks.ALERTS_NEXT}
        self.assertEqual(offered, set(WHERE))
        for line, view in WHERE.items():
            with self.subTest(line=line):
                out = ask(service(), line)
                self.assertEqual((out.get("used") or {}).get("view"), view, out)

    def test_the_log_offer_is_not_answered_here(self):
        # The gateway sends it to logs_query ("log lines"); here it is the honest "not supported", never a table.
        self.assertTrue(vks.unsupported(vks.LOGS_NEXT))


class TestTheAnswersCarryOffers(unittest.TestCase):

    def test_every_view_offers_something_and_never_the_question_itself(self):
        for line in WHERE:
            with self.subTest(line=line):
                offers = ask(service(), line)["next"]
                self.assertTrue(offers)
                self.assertLessEqual(len(offers), 3)
                self.assertNotIn(line, offers)

    def test_the_alerts_come_first_under_a_health_view_when_there_are_alerts(self):
        self.assertEqual(ask(service(), "VKS 클러스터 상태 알려줘")["next"][0], vks.ALERTS_NEXT)
        self.assertNotIn(vks.ALERTS_NEXT, ask(service(OpsRest(alerts=[])), "VKS 클러스터 상태 알려줘")["next"])
        # a PVC table is not a health view: the alerts offer would not follow on from it
        self.assertNotIn(vks.ALERTS_NEXT, ask(service(), "VKS PVC 사용률")["next"])

    def test_pods_that_do_not_run_offer_their_log_first(self):
        self.assertEqual(ask(service(), "실행 안 되는 파드 있어?")["next"][0], vks.LOGS_NEXT)
        self.assertNotIn(vks.LOGS_NEXT, ask(service(), "재시작 많은 파드 보여줘")["next"])

    def test_the_offers_fit_in_the_cap(self):
        from product_mcp.tools import wire_len
        for line in WHERE:
            with self.subTest(line=line):
                self.assertLessEqual(wire_len(ask(service(cap=1500), line)), 1500)


class TestAContainerOomQuestion(unittest.TestCase):

    def test_oom_with_a_container_is_asked_here(self):
        for q in ("OOM 으로 죽은 컨테이너 있어?", "메모리 부족으로 죽은 컨테이너", "containers killed by OOM"):
            with self.subTest(q=q):
                self.assertTrue(vks.asks(q))
                self.assertEqual(vks.view(q), "oom")

    def test_a_container_alone_is_not(self):
        for q in ("컨테이너 목록 보여줘", "콘텐츠 라이브러리 컨테이너"):
            with self.subTest(q=q):
                self.assertFalse(vks.asks(q))


class TestTheDocumentAnswerIsShapedLikeVcenters(unittest.TestCase):

    def tearDown(self):
        vks._KB_OBJ = None

    def test_the_kb_is_asked_for_the_lean_shape_and_a_kb_link_rides_in_the_headline(self):
        class KB(FakeKB):
            seen = {}

            def answer(self, request, limit=2, max_chars=0, **kw):
                KB.seen.update(kw)
                return {"status": 200, "ok": True, "source": "kb", "headline": "KB 455622 · Resolution",
                        "data": [{"excerpt": "Verify compatibility."}], "related": [["KB 1", "x"]], "used": {}}

            @staticmethod
            def kb_url(kb_id):
                return "https://knowledge.broadcom.com/external/article/" + kb_id[3:]
        vks._KB_OBJ = KB()
        out = vks.docs_answer(service(), "Supervisor 업그레이드 방법")
        self.assertTrue(KB.seen.get("lean"))
        self.assertEqual(out["headline"], "KB 455622 · Resolution · https://knowledge.broadcom.com/external/article/455622")
        self.assertNotIn("related", out)
        self.assertNotIn("source_url", out)

    @unittest.skipUnless(importlib.util.find_spec("vcenter_mcp"), "the real KB lives in vcenter_mcp")
    def test_a_manual_page_is_named_as_the_manual_and_its_page(self):
        from vcenter_mcp.kb import KnowledgeBase
        folder = tempfile.mkdtemp()
        try:
            files = {"vcf91-troubleshooting-vsphere-supervisor.html": (
                "<html><head><title>Troubleshooting</title></head><body><h2>Troubleshooting vSphere Supervisor (p.7070)</h2>"
                "<p>Use the following troubleshooting techniques and best practices for vSphere Supervisor.</p></body></html>")}
            for n in range(200):
                files[f"kb-8{n:05d}.html"] = (f"<html><head><title>Datastore note {n}</title></head><body><h2>Datastore "
                                              f"note {n}</h2><p>Review datastore {n} capacity.</p></body></html>")
            with tarfile.open(os.path.join(folder, "kb.tar"), "w") as archive:
                for name, body in files.items():
                    data = body.encode()
                    info = tarfile.TarInfo(name=name)
                    info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
            vks._KB_OBJ = KnowledgeBase(source=folder, min_score=0.5).load()
            out = vks.docs_answer(service(), "Troubleshooting vSphere Supervisor 문서 보여줘")
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        self.assertEqual(out["headline"], "VCF 9.1 문서 p.7070 · Troubleshooting vSphere Supervisor")
        self.assertNotIn("vcf91-", str(out.get("data")))
        self.assertNotIn("<source_url>", str(out))


if __name__ == "__main__":
    unittest.main()
