"""#395: "VM 전원이 안 켜져" opened the Lenovo SR650 page "Power on and power off problems" (a physical server's power
button and cord), with KB 323188 "Failed to Power ON Virtual Machine" behind it (159, 2026-11-09).

The Lenovo manual is put in context by weak hints -- a physical server's symptom phrasings ("안 켜", "켜지지", "부팅이
안", "esx0" ...) -- and a manual in context is boosted x1.6 where one that is not is discounted x0.75. "VM 전원이 안
켜져" says "안 켜", so the server manual won by more than twofold. A sentence about a virtual machine is not about the
server: for a hardware manual the weak hints do not count there; only a word that names the product does (Lenovo, SR650,
"서버", Arista, "스위치").

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_vm_not_server_395
"""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import KnowledgeBase, manual_in_context   # noqa: E402

VM_SENTENCES = ("VM 전원이 안 켜져", "VM 이 부팅이 안 돼", "가상 머신 전원이 안 켜져요", "게스트 OS 가 켜지지 않아",
                "esx08 에서 VM 전원이 안 켜져")
SERVER_SENTENCES = ("서버 전원이 안 켜져", "SR650 전원이 안 켜져", "Lenovo 서버가 부팅이 안 돼", "VM 이 올라간 서버 팬 오류",
                    "전원 공급 장치 교체 절차", "서버가 켜지지 않아")


def _page(title, body):
    return f"<html><head><title>{title}</title></head><body><h2>{title}</h2><p>{body}</p></body></html>"


class TestTheManualIsInContextOnlyForTheServer(unittest.TestCase):

    def test_a_vm_sentence_does_not_put_the_server_manual_in_context(self):
        for q in VM_SENTENCES:
            for prefix in ("sr650v4", "sr650v4msg", "eos422", "arista7050"):
                with self.subTest(q=q, prefix=prefix):
                    self.assertFalse(manual_in_context(prefix, q))

    def test_a_server_sentence_still_does(self):
        for q in SERVER_SENTENCES:
            with self.subTest(q=q):
                self.assertTrue(manual_in_context("sr650v4", q))

    def test_the_other_manuals_are_not_touched(self):
        # a vGPU page is the answer to "VM 에 vGPU 붙이기"; the Tools manuals and the log notes are not hardware
        self.assertTrue(manual_in_context("vgpu19", "VM 에 vGPU 프로파일 붙이는 법"))
        self.assertTrue(manual_in_context("vmtools125", "VM 의 Tools 버전"))
        self.assertTrue(manual_in_context("opsnote", "VM 의 vmkernel 로그 경로"))

    def test_a_name_in_the_vm_sentence_keeps_the_manual(self):
        self.assertTrue(manual_in_context("sr650v4", "Lenovo 서버에 올린 VM 전원이 안 켜져"))
        self.assertTrue(manual_in_context("arista7050", "VM 이 붙은 Arista 스위치 포트 LED"))


class TestTheKbArticleIsFirst(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        files = {
            "sr650v4-power-on-and-power-off-problems.html": _page(
                "Power on and power off problems",
                "Check the power button, the power cord and the power supply unit of the server."),
            "kb-323188.html": ("<html><head><title>Failed to Power ON Virtual Machine</title></head><body>"
                               "<h2>Symptoms</h2><p>A virtual machine fails to power on: the power on task of the virtual "
                               "machine ends with an error.</p>"
                               "<h2>Resolution</h2><p>Check the datastore free space and the lock of the virtual machine "
                               "files, then power on the virtual machine again. A virtual machine that does not power on "
                               "is also seen after a restore.</p></body></html>"),
        }
        for n in range(200):   # filler, so the words are not all rare
            files[f"kb-8{n:05d}.html"] = _page(f"Datastore capacity planning note {n}",
                                               f"Review datastore {n} capacity and check the cluster status.")
        with tarfile.open(os.path.join(self.dir, "kb.tar"), "w") as archive:
            for name, body in files.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def first(self, q):
        hits = self.kb.search(q, limit=3)
        return hits[0][0].kb_id if hits else ""

    def test_a_vm_that_does_not_power_on_is_the_vm_article(self):
        for q in VM_SENTENCES[:3]:
            with self.subTest(q=q):
                self.assertEqual(self.first(q), "kb-323188")

    def test_a_server_that_does_not_power_on_is_the_server_page(self):
        for q in ("서버 전원이 안 켜져", "SR650 전원이 안 켜져"):
            with self.subTest(q=q):
                self.assertTrue(self.first(q).startswith("sr650v4-"), self.first(q))


if __name__ == "__main__":
    unittest.main()
