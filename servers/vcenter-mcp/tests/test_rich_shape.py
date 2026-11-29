"""VC_KB_SHAPE=rich: 평평한 "- " 목록을 읽기 쉽게, 내용은 그대로.

16K 화면에서 "주의:" 가 한 줄, 내용이 다음 줄, 입력 항목 여섯 개가 문장과
같은 깊이에 섞여 읽기 힘들다는 피드백(2026-10-02). 4K 는 flat 그대로다.
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import enrich_lines                       # noqa: E402

FLAT = "\n".join([
    "- Note:",
    "- Your existing components can be used.",
    "- Enter the following details for the external vCenter:",
    "- vCenter FQDN",
    "- CAUTION:",
    "- Do not use capital letters in the vCenter FQDN.",
    "- vCenter Root Password",
    "- SSO user name",
    "- If the vCenter is connected to an NSX Manager instance, enter the following details:",
    "- NSX Manager VIP FQDN CAUTION:",
    "- Do not use capital letters in the NSX Manager FQDN.",
    "- NSX Root Password",
    "- During the import process, the passwords are reset.",
    "",
    "6. Confirm the certificate thumbprints and click Next.",
])


class TestRichShape(unittest.TestCase):
    def setUp(self):
        self.out = enrich_lines(FLAT)
        self.lines = self.out.split("\n")

    def test_a_note_label_and_its_text_become_one_bold_line(self):
        self.assertIn("- **Note:** Your existing components can be used.", self.lines)

    def test_field_names_nest_under_the_line_that_introduces_them(self):
        self.assertIn("  - vCenter FQDN", self.lines)
        self.assertIn("  - SSO user name", self.lines)
        self.assertIn("  - **CAUTION:** Do not use capital letters in the vCenter FQDN.",
                      self.lines)

    def test_a_caution_glued_to_a_label_is_split_off(self):
        self.assertIn("  - NSX Manager VIP FQDN", self.lines)
        self.assertIn("  - **CAUTION:** Do not use capital letters in the NSX Manager FQDN.",
                      self.lines)

    def test_a_sentence_ends_the_nesting(self):
        self.assertIn("- During the import process, the passwords are reset.", self.lines)

    def test_numbered_steps_and_blank_lines_are_untouched(self):
        self.assertIn("6. Confirm the certificate thumbprints and click Next.", self.lines)
        self.assertIn("", self.lines)

    def test_not_a_word_is_added_or_lost(self):
        words = lambda t: re.findall(r"[A-Za-z가-힣0-9]+", t)
        before = words(FLAT)
        after = [w for w in words(self.out)]
        self.assertEqual(sorted(before), sorted(after))

    def test_flat_is_the_default(self):
        from vcenter_mcp.kb import KnowledgeBase
        os.environ.pop("VC_KB_SHAPE", None)
        self.assertFalse(KnowledgeBase().rich)
        os.environ["VC_KB_SHAPE"] = "rich"
        try:
            self.assertTrue(KnowledgeBase().rich)
        finally:
            os.environ.pop("VC_KB_SHAPE", None)


if __name__ == "__main__":
    unittest.main()


class TestProseShape(unittest.TestCase):
    """VC_KB_SHAPE=prose: 원문 모양대로. 번호는 번호, 글머리는 원문이 목록이던
    곳만, 설명 문장은 문단."""

    PAGE = "\n".join([
        "You shut down the components in a specific order to keep services "
        "running as long as possible. After the workload domains, you shut "
        "down the management domain.",
        "Shutdown Order for the Management Domain",
        "Note:",
        "If your instance has no workload domains, shut down customer VMs first.",
        "• Select an existing vCenter from the table. If it is connected to NSX, "
        "enter the following details:",
        "NSX Manager VIP FQDN CAUTION:",
        "Do not use capital letters in the NSX Manager FQDN.",
        "NSX Root Password",
        "NSX Audit Password",
        "– If the imported vCenter is hosted on the management domain, the "
        "NSX Manager appliances are deployed there.",
        "4. On the General information page, enter a name and click Next.",
        "The virtual machine stops responding.",
        "If the VM is running on a snapshot, the consolidation fails.",
        "Storage vMotion fails with a pending question.",
    ])

    def setUp(self):
        from vcenter_mcp.kb import shape_excerpt, enrich_lines
        self.flat = shape_excerpt(self.PAGE)
        self.out = enrich_lines(shape_excerpt(self.PAGE, prose=True))
        self.lines = self.out.split("\n")

    def test_explanatory_sentences_stay_one_paragraph(self):
        self.assertIn("You shut down the components in a specific order to keep "
                      "services running as long as possible. After the workload "
                      "domains, you shut down the management domain.", self.lines)
        self.assertIn("- You shut down the components in a specific order to keep "
                      "services running as long as possible.", self.flat.split("\n"))

    def test_a_lone_label_is_a_bold_heading(self):
        self.assertIn("**Shutdown Order for the Management Domain**", self.lines)

    def test_a_note_joins_its_text(self):
        self.assertIn("**Note:** If your instance has no workload domains, shut "
                      "down customer VMs first.", self.lines)

    def test_page_bullets_stay_bullets_and_fields_nest(self):
        self.assertTrue(any(l.startswith("- Select an existing vCenter") for l in self.lines))
        self.assertIn("  - NSX Manager VIP FQDN", self.lines)
        self.assertIn("  - **CAUTION:** Do not use capital letters in the NSX Manager FQDN.",
                      self.lines)
        self.assertIn("  - NSX Root Password", self.lines)

    def test_a_dash_sub_bullet_nests(self):
        self.assertTrue(any(l.startswith("  - If the imported vCenter") for l in self.lines))

    def test_numbered_steps_keep_their_number(self):
        self.assertIn("4. On the General information page, enter a name and click Next.",
                      self.lines)

    def test_a_run_of_short_lines_is_a_list(self):
        self.assertIn("- The virtual machine stops responding.", self.lines)
        self.assertIn("- Storage vMotion fails with a pending question.", self.lines)

    def test_no_words_lost(self):
        words = lambda t: sorted(re.findall(r"[A-Za-z0-9]+", t))
        self.assertEqual(words(self.PAGE), words(self.out))

    def test_a_korean_sidecar_row_stays_flat(self):
        import json, tarfile, io, tempfile, shutil
        from vcenter_mcp.kb import KnowledgeBase
        directory = tempfile.mkdtemp()
        try:
            path = os.path.join(directory, "kb.tar")
            paragraph = " ".join(f"Delete old log bundles and ISO images number {n}."
                                 for n in range(12))
            html = ("<html><body><h1>KB 900005 datastore full</h1>"
                    f"<h2>Resolution</h2><p>{paragraph}</p></body></html>").encode()
            ko = json.dumps({"Resolution": "오래된 로그 번들을 삭제합니다.\n"
                                           "스냅샷을 통합하거나 삭제합니다. 여유 공간은 20% 이상 권장합니다.\n"
                                           "Storage vMotion 합니다."},
                            ensure_ascii=False).encode()
            with tarfile.open(path, "w") as a:
                for name, blob in (("kb-900005.html", html), ("ko/kb-900005.json", ko)):
                    info = tarfile.TarInfo(name); info.size = len(blob)
                    a.addfile(info, io.BytesIO(blob))
            os.environ["VC_KB_SHAPE"] = "prose"
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            out = kb.answer("KB 900005 해결 방법", max_chars=2400, lean=True)
            body = out["data"][0]["excerpt"]
            self.assertIn("- 스냅샷을 통합하거나 삭제합니다.", body)
            self.assertNotIn("\n\n스냅샷", body)
        finally:
            os.environ.pop("VC_KB_SHAPE", None)
            shutil.rmtree(directory, ignore_errors=True)


class TestCodeListings(unittest.TestCase):
    """PDF 가 한 줄로 뭉갠 프로그램 코드는 코드 블록으로, 한 문장(statement)에
    한 줄. 설명 문장과 섞이지 않는다 (vSAN API 예제 페이지, 2026-10-02)."""

    PAGE = "\n".join([
        "The next step is to define the eligible disks for the witness host.",
        'msg = "ERROR: cluster %s is not a robo cluster" % cluster.name sys.exit(msg) '
        'print("Replacing the old witness(es) with shared witness %s" \\ " for clusters: %s" % '
        '(witness.name, [cluster.name for cluster in clusterRefs])) '
        'replaceWitnessTask = vscs.ReplaceWitnessHostForClusters(spec) '
        'vsanapiutils.WaitForTasks([replaceWitnessTask], si) '
        'def removeWitnessForClusters(si, vscs, witness, clusterRefs):',
        "totalTasks = []",
        "for cluster in clusterRefs:",
        "After adding the host to the fault domain arrays, configure the stretched cluster.",
        "context = None",
        "if sys.version_info[:3] > (2,7,8):",
        "Set VC_KB_SHAPE = prose in the env file and restart the service.",
    ])

    def setUp(self):
        from vcenter_mcp.kb import shape_excerpt
        self.prose = shape_excerpt(self.PAGE, prose=True)
        self.flat = shape_excerpt(self.PAGE)

    def test_the_listing_is_fenced_one_statement_per_line(self):
        for text in (self.prose, self.flat):
            block = text.split("```")[1]
            lines = [l for l in block.split("\n") if l]
            self.assertIn('msg = "ERROR: cluster %s is not a robo cluster" % cluster.name', lines)
            self.assertIn("sys.exit(msg)", lines)
            self.assertIn("replaceWitnessTask = vscs.ReplaceWitnessHostForClusters(spec)", lines)
            self.assertIn("vsanapiutils.WaitForTasks([replaceWitnessTask], si)", lines)
            self.assertIn("def removeWitnessForClusters(si, vscs, witness, clusterRefs):", lines)

    def test_a_string_or_a_comprehension_is_not_split(self):
        self.assertIn('print("Replacing the old witness(es) with shared witness %s" \\ '
                      '" for clusters: %s" % (witness.name, [cluster.name for cluster in '
                      'clusterRefs]))', self.prose)

    def test_short_statements_beside_the_block_join_it(self):
        block = self.prose.split("```")[1]
        self.assertIn("totalTasks = []", block)
        self.assertIn("for cluster in clusterRefs:", block)

    def test_two_code_lines_alone_are_a_block(self):
        self.assertIn("```\ncontext = None\nif sys.version_info[:3] > (2,7,8):\n```", self.prose)

    def test_prose_stays_prose(self):
        self.assertIn("The next step is to define the eligible disks for the witness host.",
                      self.prose.split("```")[0])
        self.assertIn("Set VC_KB_SHAPE = prose in the env file and restart the service.",
                      self.prose.split("```")[-1])
        self.assertNotIn("```\nSet VC_KB_SHAPE", self.prose)
