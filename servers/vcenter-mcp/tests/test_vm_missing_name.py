"""#321: a VM name that is nobody's must not be answered with a manual or with the whole VM list.

"no-such-vm01 상세 사양" with the KB loaded came back as "vSphere customization specifications in VCF
Automation templates" (p.7632), and "no-such-vm01 VM 상세 사양 보여줘" -- with or without the KB -- as
"전체 188대 중 15대를 표시합니다" with no word that the name is none. The same two sentences with the name
lifted into `name` by the model were already "no such VM"; the unit tests ran with `kb_source=""` and
`name` set, so none of this showed (the #182 kind of leak).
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

DOCS = {
    "kb-7632.md": ("# vSphere customization specifications in VCF Automation templates\n\n"
                   "## Customization specification\nA customization specification holds the guest "
                   "operating system settings applied when a virtual machine is cloned from a template.\n"),
    "kb-9001.md": ("# Arista 7050SX2-72Q power specifications\n\n## Power\nThe 7050SX2-72Q switch "
                   "power supply draws 400 W.\n"),
}
SENTENCES = ("no-such-vm01 상세 사양", "no-such-vm01 VM 상세 사양 보여줘", "no-such-vm01 사양",
             "no-such-vm01 스펙 알려줘", "show no-such-vm01 specs", "no-such-vm01 상세 정보")


def ask(svc, q, **kw):
    return slim_result(asyncio.run(svc.query(request=q, limit=15, **kw)))


def archive(directory):
    with tarfile.open(os.path.join(directory, "kb-public.tar"), "w") as tar:
        for name, text in DOCS.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


class TestWithTheKbLoaded(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        archive(self.dir)
        self.svc = demo_dryrun.build(cap=2800)
        self.svc.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()
        self.assertTrue(self.svc.kb.available())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_name_that_is_no_vm_is_not_found_not_a_manual(self):
        for q in SENTENCES:
            out = ask(self.svc, q)
            self.assertEqual(out.get("error"), "not_found", (q, out))
            self.assertNotEqual(out.get("source"), "kb", q)
            self.assertIn("'no-such-vm01'", out["headline"], q)

    def test_the_sentence_alone_answers_as_the_sentence_with_the_name_lifted(self):
        for q in SENTENCES:
            alone, lifted = ask(self.svc, q), ask(self.svc, q, name="no-such-vm01")
            for key in ("error", "headline"):
                self.assertEqual(alone.get(key), lifted.get(key), (q, key))

    def test_the_whole_vm_list_is_not_the_answer(self):
        out = ask(self.svc, "no-such-vm01 VM 상세 사양 보여줘")
        self.assertNotIn("전체 188대", out.get("headline", ""))
        self.assertNotIn("data", out)

    def test_a_model_name_a_document_carries_still_goes_to_the_documents(self):
        for q in ("7050SX2-72Q 상세 사양", "7050SX2-72Q 사양"):
            out = ask(self.svc, q)
            self.assertEqual(out.get("source"), "kb", (q, out))
            self.assertNotEqual(out.get("error"), "not_found", q)

    def test_a_vm_that_exists_still_gets_its_page(self):
        for q in ("bvx-testvm01 상세 사양", "bvx-testvm01 VM 상세 사양 보여줘"):
            out = ask(self.svc, q)
            self.assertTrue(out["headline"].startswith("bvx-testvm01:"), (q, out["headline"]))
            self.assertNotEqual(out.get("source"), "kb", q)

    def test_a_document_question_without_a_name_is_still_the_documents(self):
        out = ask(self.svc, "customization specification 이 뭐야?")
        self.assertEqual(out.get("source"), "kb", out)

    def test_when_the_documents_are_another_servers_the_sentence_is_left_as_it_was(self):
        self.svc.kb_external = True
        self.assertFalse(self.svc._no_document_names("no-such-vm01"))


class TestWithNoKb(unittest.TestCase):
    def test_the_collection_word_does_not_turn_the_name_into_a_filter(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "no-such-vm01 VM 상세 사양 보여줘")          # the VM list before
        self.assertEqual(out.get("error"), "not_found", out)
        self.assertIn("'no-such-vm01'", out["headline"])
        self.assertNotIn("전체 188대", out["headline"])


if __name__ == "__main__":
    unittest.main()
