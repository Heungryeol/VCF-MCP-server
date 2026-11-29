"""#526 admin re-QA (14a6832), R526-1: a "gone" sentence that names a part is searched by the part's own words.

The sentence went to the documents rightly, but every word of it ranked: "vCLS VM 이 호스트 재부팅 후 사라졌어" opened a host TPM
attestation alarm KB ★★★, "ESXi 호스트에서 vCLS VM 이 사라졌어" a host-disconnect KB -- the host and the reboot outweighed the one
word that says what is gone.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_tale_part_hint_526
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

import demo_dryrun                                    # noqa: E402
from vcenter_mcp.config import Config                  # noqa: E402
from vcenter_mcp.spec_index import ApiIndex            # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result   # noqa: E402

VCLS = ("# Missing vCLS VMs in Cluster\n## Resolution\n"
        + " ".join("When the vCLS VMs are missing from the cluster, re-enable Retreat Mode off and let the EAM agent redeploy the "
                   "vCLS agent VMs." for _ in range(6)) + "\n").encode()
TPM = ("# Host TPM attestation alarm after an ESXi host reboot\n## Resolution\n"
       + " ".join("After the ESXi host reboot the host TPM attestation alarm is raised; the host is restarted and the VM on the "
                  "host is gone from the alarm list once the host attests." for _ in range(6)) + "\n").encode()
DISCONNECT = ("# ESXi host disconnects from vCenter intermittently\n## Resolution\n"
              + " ".join("The ESXi host in vCenter shows as disconnected and the VMs on the host are gone from the inventory until "
                         "the host reconnects." for _ in range(6)) + "\n").encode()


class TestAGonePartIsSearchedByItsName(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with tarfile.open(os.path.join(self.dir, "kb.tar"), "w") as archive:
            for name, blob in (("kb-376425.md", VCLS), ("kb-369525.md", TPM), ("kb-318647.md", DISCONNECT)):
                info = tarfile.TarInfo(name)
                info.size = len(blob)
                archive.addfile(info, io.BytesIO(blob))
        demo_dryrun.build(2800)
        config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True, lean_tools=True,
                        turn_memory="global", kb_source=self.dir, kb_min_score=0.5)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        self.svc = ToolService(config, index, demo_dryrun.Rest())
        self.svc.vim = demo_dryrun.Vim()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _head(self, sentence):
        out = slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))
        return str(out.get("headline", ""))

    def test_the_vcls_article_answers_whatever_else_the_sentence_says(self):
        for sentence in ("vCLS VM 이 호스트 재부팅 후 사라졌어", "ESXi 호스트에서 vCLS VM 이 사라졌어", "vCLS VM 이 없어졌어"):
            with self.subTest(sentence=sentence):
                self.assertTrue(self._head(sentence).startswith("KB 376425"), self._head(sentence))

    def test_a_sentence_about_the_host_itself_still_finds_the_hosts_article(self):
        self.assertTrue(self._head("ESXi 호스트 재부팅 후 TPM attestation 알람 해결 방법").startswith("KB 369525"))


if __name__ == "__main__":
    unittest.main()
