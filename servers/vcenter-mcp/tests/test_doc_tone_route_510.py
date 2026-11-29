"""#510 through the whole service: the two sentences open their articles, against a spec with many operations.

The first fix was a document search at the "no API found" exit and passed with the fourteen-operation test spec; with the
deployed vcenter.yaml (1,354 operations) the same sentences found an operation -- "다운로드 어디서 받아" the foundation
load balancers, "상태 LED" the deployment size status -- and never reached it (admin QA of #515). The spec here carries
operations of that kind besides the fourteen, so a sentence whose words find one still has to go to the documents.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_doc_tone_route_510
"""
import asyncio
import copy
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
from vcenter_mcp.config import Config                         # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                   # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result        # noqa: E402

PAGES = {
    "kb-443240.html": ("<html><head><title>Impact and Monitoring of VCF Operations 9.1 and License Server Downtime</title></head>"
                       "<body><h2>Resolution</h2><p>When the license server is down, vCenter keeps running. Licensed features "
                       "keep working during the grace period, but new licenses cannot be assigned until the license server "
                       "is back.</p></body></html>"),
    "kb-401497.html": ("<html><head><title>VMware VCF 9.0 or VVF 9.0 downloads in the Broadcom Support Portal</title></head>"
                       "<body><h2>Resolution</h2><p>Download the VCF 9.0 binaries from the Broadcom Support Portal: sign in, "
                       "open My Downloads and choose VMware Cloud Foundation.</p></body></html>"),
}


def _wide_spec():
    spec = copy.deepcopy(demo_dryrun.SPEC)
    for path, name in (("/api/vcenter/foundation-load-balancers", "list_foundation_load_balancers"),
                       ("/api/vcenter/deployment/size/status", "get_deployment_size_status"),
                       ("/api/appliance/system/version", "get_system_version"),
                       ("/api/vcenter/license-server/downloads", "list_license_server_downloads")):
        spec["paths"][path] = demo_dryrun.op(name, [])
    return spec


def _kb_dir():
    root = tempfile.mkdtemp()
    files = dict(PAGES)
    for n in range(200):
        files[f"kb-8{n:05d}.html"] = (f"<html><head><title>Datastore capacity note {n}</title></head><body><h2>Resolution</h2>"
                                      f"<p>Review datastore {n} capacity and check the cluster status.</p></body></html>")
    with tarfile.open(os.path.join(root, "kb.tar"), "w") as archive:
        for name, body in files.items():
            data = body.encode()
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return root


class TestTheToneSentencesOpenTheirArticles(unittest.TestCase):

    def setUp(self):
        self.kbdir = _kb_dir()
        demo_dryrun.build(2800)
        index = ApiIndex()
        index.add_spec(_wide_spec(), "vcenter")
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                     lean_tools=True, turn_memory="global", kb_source=self.kbdir, kb_min_score=4.0)
        self.svc = ToolService(cfg, index, demo_dryrun.Rest())
        self.svc.vim = demo_dryrun.Vim()
        self.assertTrue(self.svc.kb.available())

    def tearDown(self):
        shutil.rmtree(self.kbdir, ignore_errors=True)

    def ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_what_the_downtime_does(self):
        out = self.ask("라이선스 서버가 다운되면 vCenter 에 무슨 영향이 있어?")
        self.assertFalse(out.get("error"), out)
        self.assertIn("KB 443240", str(out.get("headline")))

    def test_where_to_download(self):
        for sentence in ("VCF 9.0 다운로드 어디서 받아?", "VCF 9.0 다운로드 링크 알려줘"):
            with self.subTest(sentence):
                out = self.ask(sentence)
                self.assertFalse(out.get("error"), out)
                self.assertIn("KB 401497", str(out.get("headline")))

    def test_a_list_of_this_environment_is_still_a_list(self):
        out = self.ask("VM 목록 보여줘")
        self.assertNotEqual(out.get("source"), "kb")


if __name__ == "__main__":
    unittest.main()
