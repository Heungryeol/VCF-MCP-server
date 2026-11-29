"""Document answers laid out in lines, and continued page by page.

Two things the Playground showed on 09-09. A KB answer arrived as one
block -- steps and sentences run together -- and the person could not read
it. And the block stopped mid-list with no way to the rest, so it looked
as if the answer had been lost. A "why" question with no document behind
it fell through to the inventory and came back as a Tools status table.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_pages
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.config import Config                          # noqa: E402
from vcenter_mcp.kb import (KnowledgeBase, _reflow, asks_why,   # noqa: E402
                            is_literal_output, is_procedure,
                            shape_excerpt, wants_kb,
                            products_in, wants_korean, wants_outline)
from vcenter_mcp import kb                                     # noqa: E402
from vcenter_mcp.spec_index import ApiIndex                    # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result         # noqa: E402

SPEC = {"openapi": "3.0.0", "servers": [{"url": "https://vc"}], "paths": {
    "/api/vcenter/vm": {"get": {"operationId": "list_vm", "summary": "list vm",
                                "parameters": [],
                                "responses": {"200": {"description": "ok"}}}},
}}

# A PDF-derived product page: hard-wrapped lines, bullets, numbered steps.
LICENSE_PAGE = """# Add a License to VCF Operations

## Add a License to VCF Operations and License Server (p.2657)

To license your environment, you must first add licenses to the license server and VCF Operations instance that you
registered with the VCF Business Services console. You cannot add one license to more than one license servers.

• Verify that you have a valid subscription for VCF or vSphere Foundation.
• Verify that your VCF Operations instance is registered with the VCF Business Services console.
After you add licenses to your license server, you can assign them to the vCenter instances.
1. In the VCF Business Services console, navigate to Licensing > Licenses.
2. Click Add to VCF Operations.
The Add Licenses to a VCF Operations Instance wizard appears.
3. Select the licenses that you want to add, and click Next.
4. Select the VCF Operations instance to which you want to add the licenses, and click Next.
5. Select the license server to which you want to add the licenses, and click Next.
6. View the summary, and click Save and Next.
7. If your registration is in disconnected mode, download the license file, and click Finish.
Licensing changes are communicated to VCF Operations by downloading a new license file from the VMware
Business Services console into VCF Operations. VCF Operations is unaware of any changes made in the VCF
Business Services console until a new license file is downloaded, and continues to reflect the information in the last
license file it received.
8. To complete the process and have your licenses ready to assign to assets, update your licenses in the VCF
Operations instance.
"""

# A KB article with a table.
PATHS_ARTICLE = """<html><head><title>Upgrade paths to 9.1</title></head><body>
<h2>Issue/Introduction</h2>
<p>A mandatory component upgrade sequence must be followed when upgrading the
environment to version 9.1. Workload domains can be upgraded later.</p>
<h2>Upgrade Paths to VCF 9.1</h2>
<table><tr><th>Existing deployment type</th><th>Option A</th><th>Option B</th></tr>
<tr><td>1 vCenter and ESX only deployment</td><td>Use the Installer workflow</td>
<td>Upgrade vCenter only</td></tr></table>
</body></html>"""


def _tar(directory: str) -> None:
    with tarfile.open(os.path.join(directory, "vcf91-docs.tar"), "w") as archive:
        for name, body in (("vcf91-add-a-license-to-vcf-operations.md", LICENSE_PAGE),
                           ("kb-440630.html", PATHS_ARTICLE)):
            data = body.encode()
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


class FakeClient:
    async def send(self, prepared):
        return 200, [{"vm": "vm-1", "name": "web-01", "power_state": "POWERED_ON"}], {}


class TestShaping(unittest.TestCase):
    def lines(self, shaped):
        """The content lines: blank separators between blocks are markdown."""
        return [line for line in shaped.split("\n") if line.strip()]

    def test_wrapped_lines_are_joined_back_into_sentences(self):
        text = _reflow("instance that you\nregistered with the console.\n"
                       "1. Log in.\n2. Click Add.")
        self.assertEqual(text.split("\n"), [
            "instance that you registered with the console.",
            "1. Log in.", "2. Click Add."])

    def test_table_cells_are_not_glued_into_false_statements(self):
        # "7 days" and "vCenter" are two cells of a backup table; joined as
        # a wrapped sentence they read as "7 days vCenter".
        text = _reflow("Table 1150: File-Based Backup Jobs\nComponent\n"
                       "Recommended Frequency\nSDDC Manager\nDaily\n7 days\n"
                       "vCenter\nDaily\nOn-demand\nRetain last 3 configurations.")
        self.assertEqual(text.split("\n"), [
            "Table 1150: File-Based Backup Jobs", "Component",
            "Recommended Frequency", "SDDC Manager", "Daily", "7 days",
            "vCenter", "Daily", "On-demand", "Retain last 3 configurations."])

    def test_a_word_glued_to_a_product_name_is_separated(self):
        # "after you shut downVMware Live Site Recovery" -- the PDF runs the
        # word into the name that follows it.
        self.assertEqual(
            _reflow("unprotected after you shut downVMware Live Site Recovery."),
            "unprotected after you shut down VMware Live Site Recovery.")

    def test_a_real_camel_case_name_is_left_alone(self):
        self.assertEqual(_reflow("Use PowerCLI with vCenter and vSphere."),
                         "Use PowerCLI with vCenter and vSphere.")

    def test_a_wrapped_sentence_is_still_joined(self):
        self.assertEqual(
            _reflow("instance that you\nregistered with the VCF Business\n"
                    "Services console."),
            "instance that you registered with the VCF Business Services console.")

    def test_steps_and_sentences_get_a_line_each(self):
        shaped = shape_excerpt("Do this first. Then that.\n1. Log in. 2. Click Add.\n"
                               "• Verify the subscription.")
        self.assertEqual(self.lines(shaped), [
            "- Do this first.", "- Then that.",
            "1. Log in.", "2. Click Add.",
            "- Verify the subscription."])

    def test_version_numbers_are_not_steps(self):
        shaped = shape_excerpt("Upgrade to 9.1. Then select 9.1.1.0. Done.")
        self.assertNotIn("\n1. ", shaped)
        self.assertNotIn("\n0. ", shaped)

    def test_table_cells_after_a_caption_go_on_one_line(self):
        # The manual prints one cell per line under "Table 1070:", which
        # came out as a column of one-word bullets.
        shaped = shape_excerpt("Table 1070:\nTask\nFrom the UI\nFrom the CLI\n"
                               "To get the Unified Appliance node ID.\n")
        self.assertEqual(self.lines(shaped)[0],
                         "- Table 1070: Task | From the UI | From the CLI")

    def test_a_run_of_rows_becomes_a_table(self):
        # The shutdown-order table is the answer to "in what order do I shut
        # things down"; as a column of bullets it was unreadable.
        shaped = shape_excerpt("Table 1147: Shutdown Order\n"
                               "Shutdown Order | SDDC Component\n"
                               "1 | VCF Automation\n2 | Cloud proxy\n"
                               "The page continues here.")
        self.assertEqual(self.lines(shaped), [
            "- Table 1147: Shutdown Order",
            "| Shutdown Order | SDDC Component |",
            "| --- | --- |",
            "| 1 | VCF Automation |",
            "| 2 | Cloud proxy |",
            "- The page continues here."])

    def test_one_row_on_its_own_stays_an_item(self):
        shaped = shape_excerpt("Existing deployment | Option A")
        self.assertEqual(shaped, "- Existing deployment | Option A")

    def test_our_table_markup_does_not_make_a_page_literal(self):
        # Pipes we added are not the page's punctuation; counting them as
        # code stopped the answer from being translated.
        table = shape_excerpt("Component | Frequency\nSDDC Manager | Daily\n"
                              "vCenter | Daily")
        self.assertFalse(is_literal_output(table), table)

    def test_a_short_list_that_is_not_a_table_is_left_alone(self):
        shaped = shape_excerpt("You can rotate passwords for these.\n"
                               "ESX\nvCenter Server\nNSX\n")
        self.assertIn("- ESX", shaped.split("\n"))
        self.assertIn("- NSX", shaped.split("\n"))

    def test_sub_steps_past_h_still_get_their_own_line(self):
        # NSX gateway procedures run to k) and l); the letters after h were
        # coming out as one paragraph.
        shaped = shape_excerpt("2. Configure the interface. i) Skip PIM. "
                               "j) Click Save. k) Click Next.")
        self.assertEqual(self.lines(shaped), [
            "2. Configure the interface.",
            "   - i) Skip PIM.", "   - j) Click Save.", "   - k) Click Next."])

    def test_a_step_that_follows_a_sentence_starts_its_own_block(self):
        # Markdown only lets a numbered list interrupt a paragraph when it
        # starts at 1, so "2. Start VCF Operations." was pulled into the
        # sentence above it and the reader saw one run-on paragraph.
        shaped = shape_excerpt("Start the appliances first.\n"
                               "2. Start VCF Operations.\n"
                               "This takes several minutes.")
        self.assertEqual(shaped.split("\n"), [
            "- Start the appliances first.",
            "",
            "2. Start VCF Operations.",
            "",
            "- This takes several minutes."])

    def test_a_sub_step_is_a_list_item_so_it_renders_on_its_own_line(self):
        # A lone newline is only a space to a markdown renderer: a), b), c)
        # came out glued to the sentence above them in the field.
        shaped = shape_excerpt("Power on the guest OS in the order given.\n"
                               "a) Locate the appliance.\nb) Right-click it.")
        self.assertEqual(self.lines(shaped), [
            "- Power on the guest OS in the order given.",
            "   - a) Locate the appliance.",
            "   - b) Right-click it."])

    def test_a_sentence_split_by_stray_bullets_is_put_back(self):
        # The PDF prints the markers of the next list at the end of this
        # line: "the server must • •" / "support TLSv1.2 and TLSv1.3."
        text = _reflow("• Web Server and SSL: A web server serves the depot "
                       "over HTTP/HTTPS. For HTTPS, the server must • •\n"
                       "support TLSv1.2 and TLSv1.3.")
        self.assertIn("the server must support TLSv1.2", shape_excerpt(text))

    def test_a_run_of_commands_with_an_argument_in_between(self):
        # "Username" is an argument to htpasswd, not the start of a sentence.
        shaped = shape_excerpt(
            "htpasswd -c /etc/httpd/conf/.htpasswd Username chown apache "
            "/etc/httpd/conf/.htpasswd chmod 0400 /etc/httpd/conf/.htpasswd")
        self.assertEqual(self.lines(shaped), [
            "```",
            "htpasswd -c /etc/httpd/conf/.htpasswd Username",
            "chown apache /etc/httpd/conf/.htpasswd",
            "chmod 0400 /etc/httpd/conf/.htpasswd",
            "```"])

    def test_a_firewall_file_is_shown_as_a_block(self):
        shaped = shape_excerpt("-A INPUT -p tcp -m tcp --dport 443 -j ACCEPT "
                               "-A INPUT -p tcp -m tcp --dport 22 -j ACCEPT")
        self.assertEqual(self.lines(shaped), [
            "```",
            "-A INPUT -p tcp -m tcp --dport 443 -j ACCEPT",
            "-A INPUT -p tcp -m tcp --dport 22 -j ACCEPT",
            "```"])

    def test_a_bullet_glyph_inside_a_line_is_dropped(self):
        shaped = shape_excerpt("NSX failure domains • guarantee service "
                               "availability • affecting Edge nodes.")
        self.assertEqual(shaped, "- NSX failure domains guarantee service "
                                 "availability affecting Edge nodes.")

    def test_a_chunk_that_opens_on_a_full_stop_drops_it(self):
        shaped = shape_excerpt(". For information about VCF roles, see "
                               "Managing VCF Roles.")
        self.assertEqual(shaped, "- For information about VCF roles, see "
                                 "Managing VCF Roles.")

    def test_what_you_fill_in_survives_the_renderer(self):
        # A markdown renderer reads <vcenter_fqdn> as an HTML tag and eats
        # it: the reader saw "https:///ui", and a line that was only a
        # placeholder came out as a bullet holding one full stop.
        shaped = shape_excerpt("Log in to vCenter at https://<vcenter_fqdn>/ui "
                               "as an administrator.")
        self.assertEqual(shaped,
                         "- Log in to vCenter at https://`<vcenter_fqdn>`/ui "
                         "as an administrator.")

    def test_a_comparison_is_not_a_placeholder(self):
        shaped = shape_excerpt("Set the value where a < b and c > d.")
        self.assertNotIn("`", shaped)

    def test_a_placeholder_inside_a_command_stays_in_the_block(self):
        shaped = shape_excerpt("openssl req -in <path to the CSR file> -noout")
        self.assertEqual(self.lines(shaped), [
            "```", "openssl req -in <path to the CSR file> -noout", "```"])

    def test_a_letter_in_brackets_is_not_a_sub_step(self):
        shaped = shape_excerpt("Specify the gateway (-g) and the network (n) "
                               "you want to reach.")
        self.assertEqual(self.lines(shaped), [
            "- Specify the gateway (-g) and the network (n) you want to reach."])

    def test_a_numbered_list_written_with_brackets_breaks_too(self):
        shaped = shape_excerpt("1) SSH into the ESX host. 2) Navigate to the "
                               "directory. 3) Observe the file name.")
        self.assertEqual(self.lines(shaped), [
            "1. SSH into the ESX host.",
            "2. Navigate to the directory.",
            "3. Observe the file name."])

    def test_a_parenthetical_that_ends_in_a_digit_is_left_alone(self):
        # "(typically 2) Management", "(GMT+06:00) Astana" are not steps.
        for text in ("Each node has an uplink (typically 2) Management ports differ.",
                     "Select the zone (GMT+06:00) Astana from the list."):
            self.assertNotIn("\n", shape_excerpt(text), text)

    def test_a_command_is_shown_as_a_terminal_block(self):
        # She reads the commands off the answer and types them; a bullet in
        # front of one is a character pasted into a shell by mistake.
        shaped = shape_excerpt("To replace all certificates, run the following "
                               "command:\npython fixcerts_3_2.py replace --certType all\n")
        self.assertEqual(self.lines(shaped), [
            "- To replace all certificates, run the following command:",
            "```",
            "python fixcerts_3_2.py replace --certType all",
            "```"])

    def test_commands_printed_on_one_line_get_a_line_each(self):
        shaped = shape_excerpt("#systemctl status web-engine #systemctl stop web-engine\n")
        self.assertEqual(self.lines(shaped), [
            "```",
            "#systemctl status web-engine",
            "#systemctl stop web-engine",
            "```"])

    def test_a_run_of_commands_shares_one_block(self):
        shaped = shape_excerpt("Run these.\nsystemctl stop vmware-vpxd\n"
                               "systemctl start vmware-vpxd\nThe service restarts.")
        self.assertEqual(self.lines(shaped), [
            "- Run these.",
            "```",
            "systemctl stop vmware-vpxd",
            "systemctl start vmware-vpxd",
            "```",
            "- The service restarts."])

    def test_a_command_after_the_sentence_that_introduces_it(self):
        # KB 324980 prints both on one line: "... by running this command:
        # openssl s_client ...".
        shaped = shape_excerpt("Check if the certificate is expired by running "
                               "this command: openssl s_client -connect x:7444 | less")
        self.assertEqual(self.lines(shaped), [
            "- Check if the certificate is expired by running this command:",
            "```",
            "openssl s_client -connect x:7444 | less",
            "```"])

    def test_a_colon_in_ordinary_prose_is_not_a_cut(self):
        shaped = shape_excerpt("Note: the appliance keeps two copies of the file.")
        self.assertEqual(shaped, "- Note: the appliance keeps two copies of the file.")

    def test_the_next_step_caption_does_not_land_in_the_block(self):
        # The PDF prints the caption of the next step on the same line as
        # this step's command.
        shaped = shape_excerpt("#interface port-channel 13 Step 2: Set trunk mode.\n"
                               "#switchport mode trunk")
        self.assertEqual(self.lines(shaped), [
            "```", "#interface port-channel 13", "```",
            "- Step 2: Set trunk mode.",
            "```", "#switchport mode trunk", "```"])

    def test_prose_that_mentions_a_command_stays_prose(self):
        shaped = shape_excerpt("Use the mkdir -p command to create the folder.")
        self.assertNotIn("```", shaped)
        self.assertEqual(shaped, "- Use the mkdir -p command to create the folder.")

    def test_a_table_row_keeps_its_cells_apart(self):
        directory = tempfile.mkdtemp()
        try:
            _tar(directory)
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            section = next(s for s in kb.sections if s.heading.startswith("Upgrade Paths"))
            self.assertIn("Existing deployment type | Option A | Option B", section.text)
            self.assertIn("\n1 vCenter and ESX only deployment | Use the Installer",
                          section.text)
        finally:
            shutil.rmtree(directory, ignore_errors=True)



def _offers_the_rest(out):
    """이 답이 "나머지"를 권하고 있는가?

    꼬리를 하나로 합친 뒤로, 이어보기는 `more` 로 오기도 하고 제안 목록의
    첫 항목으로 오기도 한다. 두 꼬리를 다 내보내면 4K 모델이 블록을 둘 찍다가
    턴이 죽어서, 제안이 붙는 답에서는 `more` 를 빼고 목록에 담는다.
    """
    if out.get("more") == "yes":
        return True
    picked = out.get("next") or []
    return bool(picked) and picked[0] == "나머지 보여줘"


class TestPaging(unittest.TestCase):
    """The 4K deployment: 1,000-character answers, "나머지 보여줘" between them."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")
        config = Config(vc_host="vc", vc_user="u", vc_password="p",
                        max_response_chars=1000, kb_source=self.dir,
                        kb_min_score=0.5, lean_tools=True, turn_memory="global")
        self.svc = ToolService(config, index, FakeClient())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, request):
        return slim_result(asyncio.run(self.svc.query(request=request, limit=15)))

    def test_the_answer_is_lines_and_offers_the_rest(self):
        out = self._ask("VCF Operations 에서 라이선스 추가하는 방법")
        self.assertEqual(out.get("source"), "kb")
        self.assertTrue(out["headline"].startswith("VCF 9.1 문서 p.2657 · Add a License"))
        excerpt = out["data"][0]["excerpt"]
        # The match line leads, bold, then a blank line, then the passage.
        self.assertTrue(excerpt.startswith("**근거 일치도: ★"), excerpt[:60])
        self.assertTrue(excerpt.split("\n\n", 1)[1].startswith("- To license your environment"), excerpt[:120])
        self.assertIn("\n", excerpt)
        self.assertNotIn("that you\n", excerpt)          # reflowed
        self.assertTrue(_offers_the_rest(out), out)
        self.assertNotIn("_continue", out)
        self.assertNotIn("_article", out)
        self.assertLessEqual(len(__import__("json").dumps(out, ensure_ascii=False,
                                                          indent=2)), 1000)

    def test_the_rest_walks_the_whole_page_without_repeats(self):
        first = self._ask("VCF Operations 에서 라이선스 추가하는 방법")
        # 한 페이지가 행을 여럿 실을 수 있다. 첫 행만 모으면 독자가 실제로
        # 본 것을 다 모으지 못한다.
        seen = [row["excerpt"] for row in first["data"]]
        out = first
        for _ in range(12):
            if not _offers_the_rest(out):
                break
            out = self._ask("나머지 보여줘")
            self.assertEqual(out.get("source"), "kb", out)
            self.assertTrue(out["headline"].endswith("(이어서)"), out["headline"])
            seen.extend(row["excerpt"] for row in out["data"])
        # 마지막 쪽은 "더 없다" 를 적어서 말한다. 없음으로 알리면 모델이 앞
        # 턴의 "이어서 보려면" 줄을 그대로 한 번 더 찍는다.
        self.assertEqual(out.get("more"), "no", out.get("headline"))
        joined = "\n".join(seen)
        for step in ("1. In the VCF Business Services console",
                     "7. If your registration is in disconnected mode",
                     "8. To complete the process"):
            self.assertEqual(joined.count(step), 1, step)
        lines = [line for line in joined.split("\n") if line.strip()]
        self.assertEqual(len(lines), len(set(lines)), "a line was shown twice")
        # Every step line starts with its own number, none is a fragment.
        for line in lines:
            self.assertNotRegex(line, r"^- ?\.?$")

    def test_the_end_of_a_document_says_so(self):
        # "이 대화에서 더 이상 보여줄 목록이 없습니다" at the natural end of an
        # article read like a failure; it is the wording for a cut list.
        out = self._ask("VCF Operations 에서 라이선스 추가하는 방법")
        for _ in range(10):
            if not _offers_the_rest(out):
                break
            out = self._ask("나머지 보여줘")
        done = self._ask("나머지 보여줘")
        self.assertEqual(done.get("source"), "kb")
        self.assertEqual(done["headline"], "문서의 끝입니다. 더 볼 내용이 없습니다.")
        self.assertEqual(done["data"], [])

    def test_a_list_that_was_never_cut_still_says_so(self):
        # The document wording must not leak onto an ordinary list question.
        out = self._ask("나머지 보여줘")
        self.assertNotEqual(out.get("source"), "kb")
        self.assertEqual(out.get("redirect"), "other_tool", out)

    def test_no_page_remembered_after_a_whole_answer(self):
        # The article was delivered whole, so "나머지" has nothing to add --
        # and says the document ended rather than repeating it.
        out = self._ask("9.1 업그레이드 순서")
        while _offers_the_rest(out):        # read to the end of the document
            out = self._ask("나머지 보여줘")
        nxt = self._ask("나머지 보여줘")
        self.assertEqual(nxt["headline"], "문서의 끝입니다. 더 볼 내용이 없습니다.")
        self.assertEqual(nxt["data"], [])

    def test_a_document_question_with_no_document_does_not_list_vms(self):
        out = self._ask("NSX 방화벽 규칙은 왜 필요해?")
        self.assertEqual(out.get("source"), "kb")
        self.assertEqual(out.get("data"), [])
        self.assertEqual(out.get("headline"), "문서에서 해당 내용을 찾지 못했습니다.")

    def test_an_inventory_sentence_with_a_document_word_still_lists(self):
        out = self._ask("VM 목록 보여줘")
        self.assertNotEqual(out.get("source"), "kb")
        self.assertTrue(out.get("ok"), out)

    def test_a_missed_article_ends_the_page_before_it(self):
        # QA #66 E5a: "KB 999999 보여줘" answered "못 찾았습니다" and the "나머지 보여줘" right after it
        # continued the document from before the miss. The miss is the last answer: nothing to continue.
        first = self._ask("VCF Operations 에서 라이선스 추가하는 방법")
        self.assertTrue(_offers_the_rest(first), first)
        missed = self._ask("KB 999999 보여줘")
        self.assertEqual(missed.get("data"), [])
        out = self._ask("나머지 보여줘")
        self.assertFalse(str(out.get("headline", "")).endswith("(이어서)"), out)
        self.assertFalse(out.get("data"), out)
        # Without a miss in between the page goes on as before.
        self._ask("VCF Operations 에서 라이선스 추가하는 방법")
        self.assertTrue(self._ask("나머지 보여줘")["headline"].endswith("(이어서)"))


class TestTranslateNote(unittest.TestCase):
    """The note tells the model whether to translate; the manual stays English."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _kb(self, translate):
        return KnowledgeBase(source=self.dir, min_score=0.5, translate=translate).load()

    def test_default_translates_articles_and_pastes_manual_pages(self):
        kb = self._kb("kb")
        page = kb.answer("VCF Operations 에서 라이선스 추가하는 방법", limit=1,
                         max_chars=1000, lean=True)
        self.assertIn("EXACTLY as it is, in English", page["note"])
        article = kb.answer("9.1 업그레이드 순서", limit=1, max_chars=1000, lean=True)
        self.assertTrue(article["headline"].startswith("KB 440630"))
        self.assertIn("translate", article["note"])

    def test_none_and_all(self):
        page = self._kb("none").answer("9.1 업그레이드 순서", limit=1,
                                       max_chars=1000, lean=True)
        self.assertIn("EXACTLY", page["note"])
        page = self._kb("all").answer("VCF Operations 에서 라이선스 추가하는 방법",
                                      limit=1, max_chars=1000, lean=True)
        self.assertIn("translate", page["note"])


class TestPageReference(unittest.TestCase):
    """A "관련" line pasted back opens that page, not an inventory list."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")
        config = Config(vc_host="vc", vc_user="u", vc_password="p",
                        max_response_chars=1000, kb_source=self.dir,
                        kb_min_score=0.5, lean_tools=True, turn_memory="global")
        self.svc = ToolService(config, index, FakeClient())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_cited_page_opens_from_the_top(self):
        out = slim_result(asyncio.run(self.svc.query(
            request="VCF 9.1 문서 p.2657 · Add a License to VCF Operations 보여줘",
            limit=15)))
        self.assertEqual(out.get("source"), "kb", out)
        self.assertEqual(out["headline"],
                         "VCF 9.1 문서 p.2657 · Add a License to VCF Operations and License Server")
        self.assertTrue(out["data"][0]["excerpt"].startswith("- To license your"))
        self.assertTrue(_offers_the_rest(out), out)
        nxt = slim_result(asyncio.run(self.svc.query(request="나머지 보여줘", limit=15)))
        self.assertTrue(nxt["headline"].endswith("(이어서)"))

    def test_an_unknown_page_falls_back_to_search(self):
        self.assertEqual(self.svc.kb.page_ref_in("VCF 9.1 문서 p.99999 보여줘"), {})


class TestAskingForAnArticle(unittest.TestCase):
    """"KB 318352 보여줘" is the article, not whichever section shares a word.

    The token "kb" in the request matched the words "Refer following kb:" at
    the END of the article, so the last two lines came back as the answer.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _headline(self, request):
        return self.kb.answer(request, limit=1, max_chars=1000,
                              lean=True)["headline"]

    def test_show_me_opens_at_the_top(self):
        out = self.kb.answer("KB 440630 보여줘", limit=1, max_chars=1000, lean=True)
        self.assertEqual(out["headline"], "KB 440630 · Issue/Introduction")
        self.assertTrue(out["data"][0]["excerpt"].startswith(
            "- A mandatory component upgrade sequence"))

    def test_an_article_too_big_for_one_answer_pages_on(self):
        out = self.kb.answer("KB 440630 보여줘", limit=1, max_chars=520, lean=True)
        self.assertEqual(out["headline"], "KB 440630 · Issue/Introduction")
        self.assertIn("more", out)
        nxt = self.kb.continue_from(out["_continue"], max_chars=520, lean=True)
        self.assertTrue(nxt["headline"].endswith("(이어서)"))
        self.assertNotEqual(nxt["data"][0]["excerpt"], out["data"][0]["excerpt"])

    def test_naming_a_part_still_reaches_that_part(self):
        # tokenize() drops Korean, so these once read as an empty request.
        self.assertEqual(self._headline("KB 440630 업그레이드 경로"),
                         "KB 440630 · Upgrade Paths to VCF 9.1")

    def test_the_article_number_is_an_address_not_a_word(self):
        # Nothing in the answer may be chosen because the request said "kb".
        out = self.kb.answer("KB 440630 보여줘", limit=1, max_chars=1000, lean=True)
        self.assertNotIn("Refer following kb", out["data"][0]["excerpt"])


class TestAskingForTheResolution(unittest.TestCase):
    """"KB 318352 해결 방법 알려줘" answered past the cap and could not be continued.

    The named-article branch shipped the Resolution section whole -- 1,190
    characters against a 1,000-character cap, with no `more` -- because it
    dropped whole rows to fit and never trimmed the last one. The turn died
    in the Playground rendering it.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        body = ("## Issue/Introduction\n"
                "A virtual machine stops responding when a datastore is full.\n"
                "## Resolution\n"
                + " ".join(f"Step {n} of the resolution, written out at the "
                           f"length these articles run to." for n in range(1, 12))
                + "\n").encode()
        with tarfile.open(os.path.join(self.dir, "kb.tar"), "w") as archive:
            info = tarfile.TarInfo(name="kb-318352.md")
            info.size = len(body)
            archive.addfile(info, io.BytesIO(body))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _wire(self, out):
        import json
        return len(json.dumps({k: v for k, v in out.items()
                               if not k.startswith("_")},
                              ensure_ascii=False, indent=2))

    def test_it_starts_at_the_resolution(self):
        out = self.kb.answer("KB 318352 해결 방법 알려줘", limit=1,
                             max_chars=1000, lean=True)
        self.assertEqual(out["headline"], "KB 318352 · Resolution")

    def test_it_stays_inside_the_cap_and_offers_the_rest(self):
        out = self.kb.answer("KB 318352 해결 방법 알려줘", limit=1,
                             max_chars=1000, lean=True)
        self.assertLessEqual(self._wire(out), 1000)
        self.assertIn("more", out)
        nxt = self.kb.continue_from(out["_continue"], max_chars=1000, lean=True)
        self.assertLessEqual(self._wire(nxt), 1000)
        self.assertNotEqual(nxt["data"][0]["excerpt"], out["data"][0]["excerpt"])


class TestQuotedLine(unittest.TestCase):
    """A line copied out of the previous answer is about that document."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_line_from_the_answered_document_is_recognised(self):
        self.assertTrue(self.kb.quotes_previous(
            "Workload domains can be upgraded later.", "kb-440630"))
        self.assertFalse(self.kb.quotes_previous(
            "Workload domains can be upgraded later.", "vcf91-add-a-license-to-vcf-operations"))
        self.assertFalse(self.kb.quotes_previous("VM 목록", "kb-440630"))

    def test_a_title_we_do_not_hold_is_not_answered_by_a_stranger(self):
        # 낱말 하나 겹치지 않는 문서로 답하면 물어보지도 않은 질문에 자신
        # 있게 답하는 꼴이다. 이 코퍼스의 유일한 후보는 라이선스 문서이고
        # 인용문과 겹치는 낱말이 0개다.
        quoted = "Performing a rescan of the storage on an ESXi host"
        self.assertIsNone(self.kb.answer(quoted, limit=1, max_chars=1000,
                                         lean=True, must_carry=quoted))

    def test_a_title_we_do_hold_still_answers(self):
        quoted = "Add a License to VCF Operations and License Server"
        out = self.kb.answer(quoted, limit=1, max_chars=1000, lean=True,
                             must_carry=quoted)
        self.assertIsNotNone(out)
        self.assertTrue(out["headline"].startswith("VCF 9.1 문서 p.2657"))


class TestLiteralOutput(unittest.TestCase):
    """Console output is shown, never translated.

    Paging through KB 318352 reached a vmkernel.log line and the turn died
    -- a 507-character answer, the shortest of the article, while the prose
    pages either side went through. Nobody wants a log line in Korean
    anyway: it is a string to match against their own screen.
    """

    def test_log_lines_and_paths_are_literal(self):
        for text in (
                "Log Entries ( vmkernel.log ): cpu24:887###3)Fil6: 4094: "
                "'Datastore_Name': Fil6 file IO () : No space left on device",
                "kernel:[.......] blk_update_request: I/O error, dev sda, "
                "sector 1213223233",
                "There is no more space for virtual disk "
                "'/vmfs/volumes/DATASTORE/VM/VM_DISK.vmdk'."):
            self.assertTrue(is_literal_output(text), text[:40])

    def test_prose_is_not(self):
        for text in (
                "- The virtual machine stops responding.\n- If the VM is running "
                "on a snapshot, the consolidation fails.",
                "- Clear unwanted data, such as old log bundles and ISO images, "
                "to immediately free up space.",
                "- You can rotate passwords for the core components in your VCF "
                "Instance by using the SDDC Manager UI."):
            self.assertFalse(is_literal_output(text), text[:40])

    def test_the_note_asks_for_no_translation_of_a_log_page(self):
        directory = tempfile.mkdtemp()
        try:
            body = ("## Symptoms\n"
                    "Log Entries ( vmkernel.log ): cpu24:887###3)Fil6: 4094: "
                    "'Datastore_Name': Fil6 file IO () : No space left on device. "
                    "kernel:[.......] blk_update_request: I/O error, dev sda, "
                    "sector 1213223233.\n").encode()
            with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
                info = tarfile.TarInfo(name="kb-318352.md")
                info.size = len(body)
                archive.addfile(info, io.BytesIO(body))
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            out = kb.answer("KB 318352 보여줘", limit=1, max_chars=1000, lean=True)
            self.assertIn("EXACTLY as it is", out["note"])
            self.assertNotIn("\xa0", out["data"][0]["excerpt"])
        finally:
            shutil.rmtree(directory, ignore_errors=True)


class TestWhyQuestions(unittest.TestCase):
    """A procedure is not an answer to "why".

    "VMware Tools 를 왜 올려야 해?" was answered with a PowerCLI script for
    upgrading VM hardware. The corpus holds no page saying why, so the
    honest answer is that there is none -- a how-to that mentions the words
    is not a reason.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        body = ("## Upgrade Virtual Machine Hardware (p.9189)\n"
                "You can upgrade virtual machine hardware and VMware Tools for all "
                "virtual machines in a data center. Verify that you are connected "
                "to a vCenter system.\n"
                "1. Retrieve all virtual machines in the Datacenter data center.\n"
                "$vms = Get-VM -Location Datacenter\n"
                "2. Retrieve all virtual machine upgrade baselines.\n"
                "$upgradeBaselines = Get-Baseline -TargetType VM\n").encode()
        with tarfile.open(os.path.join(self.dir, "vcf91-docs.tar"), "w") as archive:
            info = tarfile.TarInfo(name="vcf91-upgrade-virtual-machine-hardware.md")
            info.size = len(body)
            archive.addfile(info, io.BytesIO(body))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_why_words(self):
        self.assertTrue(asks_why("VMware Tools 를 왜 올려야 해?"))
        self.assertTrue(asks_why("Why upgrade VMware Tools?"))
        self.assertFalse(asks_why("VMware Tools 업그레이드 방법"))
        self.assertFalse(asks_why("데이터스토어가 꽉 차면 어떻게 해?"))

    def test_a_procedure_page_is_recognised(self):
        kb = KnowledgeBase(source=self.dir, min_score=0.5).load()
        section = kb.sections[0]
        self.assertTrue(is_procedure(section))

    # BM25 scores are relative to the corpus, and this one holds a single
    # page: the same passage scores 1.6 here and 22 in the field. What the
    # two tests below check is the gap the rules open between how and why
    # -- the procedure penalty halves the score and the why-question has to
    # clear 1.5x the floor, so one passes and the other cannot.
    def test_a_how_to_does_not_answer_a_why(self):
        kb = KnowledgeBase(source=self.dir, min_score=1.0).load()
        self.assertIsNone(kb.answer("VMware Tools 를 왜 올려야 해?", limit=1,
                                    max_chars=1000, lean=True))

    def test_the_same_page_still_answers_the_how(self):
        kb = KnowledgeBase(source=self.dir, min_score=1.0).load()
        out = kb.answer("VMware Tools 업그레이드하는 방법", limit=1,
                        max_chars=1000, lean=True)
        self.assertIsNotNone(out)
        self.assertTrue(out["headline"].startswith("VCF 9.1 문서 p.9189"))


class TestOutline(unittest.TestCase):
    """"요약해줘" gives the document's map, so the reader jumps instead of paging.

    Paging costs a turn per page and the 4K window holds two or three of
    them. Nothing in the map is written by the model: every line is a
    heading the document carries and the first sentence under it.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        # A manual page that quotes a config block, the way the offline
        # depot page does: the caption becomes a section of its own.
        body = ("## Set Up an Offline Depot (p.3968)\n"
                "To use software depot with an offline depot, you must configure "
                "an internal web server. See https://packages.broadcom.com/photon/.\n"
                "## Allow local-only connections\n"
                "-A INPUT -i lo -j ACCEPT -A INPUT -m conntrack --ctstate "
                "RELATED,ESTABLISHED -j ACCEPT\n"
                "## Download Binaries to an Offline Depot (p.3970)\n"
                "Run the VCF Download Tool against the Broadcom depot.\n").encode()
        with tarfile.open(os.path.join(self.dir, "depot.tar"), "w") as archive:
            info = tarfile.TarInfo(name="vcf91-set-up-an-offline-depot.md")
            info.size = len(body)
            archive.addfile(info, io.BytesIO(body))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _wire(self, out):
        import json
        return len(json.dumps({k: v for k, v in out.items()
                               if not k.startswith("_")},
                              ensure_ascii=False, indent=2))

    def test_the_words_that_ask_for_a_map(self):
        for text in ("KB 318352 요약해줘", "오프라인 디포 개요", "목차 보여줘",
                     "summarize KB 318352"):
            self.assertTrue(wants_outline(text), text)
        for text in ("KB 318352 해결 방법 알려줘", "데이터스토어가 꽉 차면 어떻게 해?"):
            self.assertFalse(wants_outline(text), text)

    def test_every_line_comes_from_the_document(self):
        out = self.kb.answer("KB 440630 요약해줘", limit=1, max_chars=1000, lean=True)
        self.assertTrue(out["headline"].startswith("KB 440630 · 개요 · 절 "))
        lines = out["data"][0]["excerpt"].split("\n")
        self.assertTrue(all(line.startswith("- ") for line in lines), lines)
        self.assertTrue(any("Issue/Introduction" in line for line in lines))
        self.assertTrue(any("Upgrade Paths to VCF 9.1" in line for line in lines))
        for line in lines:
            heading = line[2:].split(":")[0]
            self.assertIn(heading[:20], " ".join(
                s.heading for s in self.kb.sections))

    def test_a_config_block_quoted_in_a_page_is_not_a_section(self):
        out = self.kb.answer("오프라인 디포 요약해줘", limit=1, max_chars=1000, lean=True)
        body = out["data"][0]["excerpt"]
        self.assertIn("Set Up an Offline Depot", body)
        self.assertIn("Download Binaries to an Offline Depot", body)
        self.assertNotIn("Allow local-only connections", body)
        self.assertNotIn("-A INPUT", body)

    def test_it_fits_the_cap_and_keeps_the_names(self):
        out = self.kb.answer("오프라인 디포 요약해줘", limit=1, max_chars=400, lean=True)
        self.assertLessEqual(self._wire(out), 400)
        self.assertIn("Set Up an Offline Depot", out["data"][0]["excerpt"])

    def test_the_outline_is_never_translated(self):
        out = self.kb.answer("KB 440630 요약해줘", limit=1, max_chars=1000, lean=True)
        self.assertIn("EXACTLY as it is", out["note"])

    def test_naming_a_section_afterwards_opens_it(self):
        self.kb.answer("KB 440630 요약해줘", limit=1, max_chars=1000, lean=True)
        out = self.kb.answer("KB 440630 Upgrade Paths", limit=1,
                             max_chars=1000, lean=True)
        self.assertEqual(out["headline"], "KB 440630 · Upgrade Paths to VCF 9.1")


class TestAskingForKorean(unittest.TestCase):
    """"한국어로 알려줘" translates this one answer, whatever the default is.

    VC_KB_TRANSLATE is the deployment's default -- set to none because long
    Korean output kills turns at 4K. A person asking for their own language
    on one passage should not be overridden by it, and the answer is capped
    smaller so the translation still fits.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5,
                                translate="none").load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_words_that_ask_for_korean(self):
        for text in ("KB 440630 한국어로 알려줘", "번역해줘", "translate this",
                     "우리말로 보여줘"):
            self.assertTrue(wants_korean(text), text)
        for text in ("KB 440630 해결 방법", "나머지 보여줘"):
            self.assertFalse(wants_korean(text), text)

    def test_one_answer_is_translated_on_request(self):
        plain = self.kb.answer("KB 440630 업그레이드 경로", limit=1,
                               max_chars=1000, lean=True)
        self.assertIn("EXACTLY as it is", plain["note"])
        korean = self.kb.answer("KB 440630 업그레이드 경로 한국어로 알려줘", limit=1,
                                max_chars=1000, lean=True)
        self.assertIn("translate", korean["note"])

    def test_the_translated_answer_is_capped_smaller(self):
        korean = self.kb.answer("VCF Operations 라이선스 추가 방법 한국어로", limit=1,
                                max_chars=2000, lean=True)
        import json
        self.assertLessEqual(len(json.dumps(
            {k: v for k, v in korean.items() if not k.startswith("_")},
            ensure_ascii=False, indent=2)), self.kb.translate_cap)

    def test_the_next_page_stays_in_korean(self):
        first = self.kb.answer("VCF Operations 라이선스 추가 방법 한국어로 알려줘",
                               limit=1, max_chars=1000, lean=True)
        self.assertIn("translate", first["note"])
        self.assertTrue(first["_continue"].get("ko"))
        # "나머지 보여줘" says nothing about language; the page carries it.
        nxt = self.kb.continue_from(first["_continue"], max_chars=1000, lean=True)
        self.assertIn("translate", nxt["note"])
        self.assertTrue(nxt["_continue"].get("ko"))


class TestTheTranslatedAnswerIsSmaller(unittest.TestCase):
    """Korean output is where the 4K turn dies.

    The server answered a translation request in 716 characters and the
    Playground turn failed; the same page in English at 908 went through.
    A passage the model has to render in Korean gets a tighter budget.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")
        config = Config(vc_host="vc", vc_user="u", vc_password="p",
                        max_response_chars=1000, kb_source=self.dir,
                        kb_min_score=0.5, lean_tools=True, turn_memory="global",
                        kb_translate="none")
        self.svc = ToolService(config, index, FakeClient())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_tight_budget_cuts_instead_of_shipping_the_lot(self):
        # With VC_KB_TRANSLATE_CHARS=400 the arithmetic left "no room", and
        # the passage then shipped WHOLE: 1,427 characters against a 400 cap.
        self.svc.kb.translate_cap = 400
        out = slim_result(asyncio.run(
            self.svc.query(request="9.1 업그레이드 경로 한국어로 알려줘", limit=15)))
        self.assertEqual(out.get("source"), "kb", out)
        self.assertLessEqual(len(json.dumps(out, ensure_ascii=False)), 500, out)
        self.assertTrue(out["data"][0]["excerpt"].strip())

    def test_the_budget_is_tighter_than_the_english_one(self):
        self.assertLessEqual(self.svc.kb.translate_cap, 650)
        self.assertLess(self.svc.kb._cap_for("kb-440630", 1000, True, "한국어"),
                        self.svc.kb._cap_for("kb-440630", 1000, True, ""))


class TestNamingASectionFromTheOutline(unittest.TestCase):
    """The map is only useful if typing a name off it opens that section.

    After an outline of KB 322249 the reader typed "Replacing certificates
    script" -- a shortened section name -- and got a list of eight VMs. The
    sentence carries no question word, so the routing read it as inventory.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")
        config = Config(vc_host="vc", vc_user="u", vc_password="p",
                        max_response_chars=1000, kb_source=self.dir,
                        kb_min_score=0.5, lean_tools=True, turn_memory="global")
        self.svc = ToolService(config, index, FakeClient())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, request):
        return slim_result(asyncio.run(self.svc.query(request=request, limit=15)))

    def test_a_shortened_section_name_opens_that_section(self):
        self._ask("KB 440630 요약해줘")
        out = self._ask("Upgrade Paths VCF")
        self.assertEqual(out.get("source"), "kb", out)
        self.assertEqual(out["headline"], "KB 440630 · Upgrade Paths to VCF 9.1")

    def test_a_new_inventory_question_is_still_inventory(self):
        self._ask("KB 440630 요약해줘")
        out = self._ask("VM 목록 보여줘")
        self.assertNotEqual(out.get("source"), "kb")

    def test_one_shared_word_is_not_a_section_name(self):
        self._ask("KB 440630 요약해줘")
        self.assertIsNone(self.svc.kb.section_named("kb-440630", "upgrade"))
        self.assertIsNone(self.svc.kb.section_named("kb-440630", "네트워크 상태"))

    def test_a_long_paragraph_heading_is_cut_to_one_line(self):
        long_one = "x" * 200 + " (p.4241)"
        short = self.svc.kb._short_heading(long_one)
        self.assertLessEqual(len(short), 60)
        self.assertTrue(short.endswith("(p.4241)"))


class TestATitleIsAQuestion(unittest.TestCase):
    """A document's own title, typed on its own, opens that document.

    "Automatically Replacing Expiring NSX Certificates" -- a section name
    read off a page -- carries no question word, so the routing read it as
    inventory and answered with a vCenter TLS certificate row while the
    page with that exact title sat in the corpus. It has to work in a new
    session too, where nothing is remembered.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")
        self.config = Config(vc_host="vc", vc_user="u", vc_password="p",
                             max_response_chars=1000, kb_source=self.dir,
                             kb_min_score=0.5, lean_tools=True,
                             turn_memory="global")
        self.svc = ToolService(self.config, index, FakeClient())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, request):
        return slim_result(asyncio.run(self.svc.query(request=request, limit=15)))

    def test_a_title_opens_its_document(self):
        out = slim_result(asyncio.run(self.svc.query(
            request="Add a License to VCF Operations and License Server",
            limit=15)))
        self.assertEqual(out.get("source"), "kb", out)
        self.assertTrue(out["headline"].startswith("VCF 9.1 문서 p.2657"))

    def test_every_word_must_be_in_the_title(self):
        # "all but one" would pull inventory sentences into the documents.
        self.assertTrue(self.svc.kb.titles_a_document("Upgrade Paths to VCF 9.1"))
        self.assertFalse(self.svc.kb.titles_a_document(
            "Upgrade Paths to VCF 9.1 for datastores"))

    def test_an_inventory_sentence_is_not_a_title(self):
        for text in ("list virtual machines", "VM 목록 보여줘",
                     "datastores", "list hosts",
                     # These sit INSIDE a document heading but are not one.
                     "virtual machine details", "virtual machine guest os",
                     "VMware Tools 실행 안 되는 VM 보여줘"):
            self.assertFalse(self.svc.kb.titles_a_document(text), text)

    def test_the_sentence_must_be_the_whole_title(self):
        # A real title match carries two extra words (the page number);
        # a fragment sits inside a heading with a dozen.
        self.assertTrue(self.svc.kb.titles_a_document(
            "Add a License to VCF Operations and License Server"))
        self.assertFalse(self.svc.kb.titles_a_document("License to VCF"))

    def test_a_shortened_topic_reaches_the_document_being_read(self):
        # "NSX certificate auto-renewal" is not a title -- certificate vs
        # certificates, auto vs automatically -- but while that page is
        # being read it names one of its sections.
        opened = self._ask("Add a License to VCF Operations and License Server")
        self.assertEqual(opened.get("source"), "kb")
        at = self.svc.kb.section_named(
            "vcf91-add-a-license-to-vcf-operations", "license servers add")
        self.assertIsNotNone(at)


class TestTheProductScopesTheAnswer(unittest.TestCase):
    """An article that never names the product cannot answer about it.

    "How to renew NSX certificate automatically?" was answered from "How to
    renew an IOFilter Certificate" -- the same words in the same order, on
    ESXi hosts, with NSX nowhere in it.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        body = ("## Issue/Introduction\n"
                "How to renew an IOFilter Certificate on an ESXi host.\n"
                "## Resolution\n"
                "Renew the ESXi host SSL certificate and confirm the new expiry "
                "date. Take a snapshot of vCenter before proceeding.\n").encode()
        page = ("## Automatically Replacing Expiring NSX Certificates (p.3765)\n"
                "NSX Manager replaces some self-signed appliance certificates "
                "before their expiry. A background task in NSX Manager scans "
                "for certificates that are about to expire.\n").encode()
        with tarfile.open(os.path.join(self.dir, "kb.tar"), "w") as archive:
            for filename, data in (("kb-320568.md", body),
                                   ("vcf91-replacing-nsx-certificates.md", page)):
                info = tarfile.TarInfo(name=filename)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_products_a_question_names(self):
        self.assertEqual(products_in("How to renew NSX certificate?"), ["nsx"])
        self.assertEqual(products_in("인증서 교체 방법"), [])
        # vCenter and ESXi are not scoping words here: nearly every page in
        # the corpus is about vSphere, and requiring the word demoted the
        # right page for "vCenter 가 라이선스 서버에 연결이 안 돼".
        self.assertEqual(products_in("vCenter 인증서 교체"), [])

    def test_an_article_without_the_product_loses(self):
        out = self.kb.answer("How to renew NSX certificate automatically?",
                             limit=1, max_chars=1000, lean=True)
        self.assertIn("Automatically Replacing Expiring NSX Certificates",
                      out["headline"])

    def test_the_same_article_still_answers_its_own_question(self):
        out = self.kb.answer("How to renew an IOFilter Certificate?",
                             limit=1, max_chars=1000, lean=True)
        self.assertTrue(out["headline"].startswith("KB 320568"), out["headline"])


class TestGate(unittest.TestCase):
    def test_rows_wanted_beats_a_document_word(self):
        for text in ("Tools 미설치 VM들의 게스트 OS 보여줘",
                     "리소스 풀별로 VM이 어떻게 나뉘어 있어?",
                     "tools 업그레이드 필요한 VM 보여줘",
                     "bvx-testvm01 부팅 옵션 어떻게 되어 있어?"):
            self.assertFalse(wants_kb(text), text)

    def test_document_questions_still_route(self):
        for text in ("VMware Tools 를 왜 올려야 해?",
                     "인증서가 만료됐을 때 어떻게 교체해?",
                     "VCF 9.1 업그레이드 전 사전 점검 항목"):
            self.assertTrue(wants_kb(text), text)


class TestAFragmentOfTheOpenDocument(unittest.TestCase):
    """A phrase copied off the page in front of her belongs to that page.

    "From the CLI" is a table cell of the section just answered. It names no
    section and it is not a title, so it fell through to the inventory and
    came back as a table of VMs.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")
        config = Config(vc_host="vc", vc_user="u", vc_password="p",
                        max_response_chars=1000, kb_source=self.dir,
                        kb_min_score=0.5, lean_tools=True, turn_memory="global")
        self.svc = ToolService(config, index, FakeClient())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, request):
        return slim_result(asyncio.run(self.svc.query(request=request, limit=15)))

    def test_a_phrase_from_the_page_stays_in_the_document(self):
        self._ask("라이선스 추가 방법 알려줘")
        out = self._ask("disconnected mode")
        self.assertEqual(out.get("source"), "kb", out)
        self.assertIn("VCF Operations", out["headline"])

    def test_a_korean_question_is_a_new_question(self):
        # Korean drops out of the tokens, so "VCF 9.1 에서 vCenter 인증서 교체
        # 방법" was left as {vcf, center} -- words any VCF document holds --
        # and two different questions came back with the same page.
        self._ask("라이선스 추가 방법 알려줘")
        kb_id = next(iter(self.svc.kb._by_id))
        self.assertIsNone(self.svc.kb.within_document(
            kb_id, "VCF 9.1 에서 vCenter 인증서 교체 방법"))

    def test_a_whole_sentence_is_not_a_fragment(self):
        kb_id = next(iter(self.svc.kb._by_id))
        self.assertIsNone(self.svc.kb.within_document(
            kb_id, "how do I add a license to the console"))

    def test_a_phrase_the_document_does_not_carry_is_not_its_own(self):
        self._ask("라이선스 추가 방법 알려줘")
        kb_id = next(iter(self.svc.kb._by_id))
        self.assertIsNone(self.svc.kb.within_document(kb_id, "NSX edge cluster"))

    def test_a_sentence_is_too_long_to_be_a_fragment(self):
        kb_id = next(iter(self.svc.kb._by_id))
        self.assertIsNone(self.svc.kb.within_document(
            kb_id, "licenses instance console navigate wizard"))

    def test_an_inventory_question_is_still_inventory(self):
        self._ask("라이선스 추가 방법 알려줘")
        out = self._ask("VM 목록 보여줘")
        self.assertNotEqual(out.get("source"), "kb")


class TestThePageIsFilled(unittest.TestCase):
    """A short section left the page two thirds empty.

    The reader got three lines and "나머지 보여줘" under them, and spent a turn
    on text that would have fitted. Turns are the scarce thing on 4K.
    """

    LONG = "# Restore the Appliance\n\n## Check the Archived Snapshot (p.100)\n\n" \
           "Check that the archived snapshot is reachable before you begin.\n\n" \
           "## Run the Restore (p.101)\n\n" + \
           "\n".join(f"{n}. Step number {n} of the restore procedure, which "
                      f"the operator performs in the appliance UI."
                      for n in range(1, 30)) + \
           "\n\n## After the Restore (p.140)\n\nVerify the services are up.\n"

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with tarfile.open(os.path.join(self.dir, "vcf91-docs.tar"), "w") as archive:
            data = self.LONG.encode()
            info = tarfile.TarInfo(name="vcf91-restore-the-appliance.md")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")
        config = Config(vc_host="vc", vc_user="u", vc_password="p",
                        max_response_chars=1000, kb_source=self.dir,
                        kb_min_score=0.5, lean_tools=True, turn_memory="global")
        self.svc = ToolService(config, index, FakeClient())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, request):
        return slim_result(asyncio.run(self.svc.query(request=request, limit=15)))

    def _pages(self, first):
        out, pages = self._ask(first), []
        for _ in range(12):
            pages.append("\n".join(row.get("excerpt", "")
                                   for row in out.get("data") or []))
            if not _offers_the_rest(out):
                break
            out = self._ask("나머지 보여줘")
        return pages

    def test_a_short_section_reads_on_into_the_next_one(self):
        out = self._ask("Archived Snapshot 확인 방법 알려줘")
        self.assertEqual(out.get("source"), "kb", out)
        body = "\n".join(row.get("excerpt", "") for row in out["data"])
        self.assertIn("snapshot is reachable", body)
        self.assertIn("Step number 1 ", body)      # read on, same page

    def test_every_page_uses_most_of_the_budget(self):
        # Every page but the last carries a real page of text -- three lines
        # and "나머지 보여줘" is what this replaced.
        for page in self._pages("Archived Snapshot 확인 방법 알려줘")[:-1]:
            self.assertGreater(len(page), 300, page)
            self.assertGreater(len(page.splitlines()), 3, page)

    def test_reading_on_does_not_repeat_or_skip_a_step(self):
        body = "\n".join(self._pages("Archived Snapshot 확인 방법 알려줘"))
        for number in range(1, 30):
            self.assertEqual(body.count(f"Step number {number} "), 1, number)

    def test_the_page_still_respects_the_cap(self):
        out = self._ask("Archived Snapshot 확인 방법 알려줘")
        self.assertLessEqual(len(json.dumps(out, ensure_ascii=False)), 1000)


class TestAPageThatOpensInAList(unittest.TestCase):
    """Sub-steps without their step read as if the start had been lost.

    A page began at "c) Click Save." and then jumped to "4. To replace PI
    certificates" -- the manual's own chunk had ended on the step heading.
    """

    DOC = ("# Replace Certificates\n\n## Replace Certificates (p.200)\n\n"
           + "\n".join(f"Background sentence number {n} about the certificate "
                        f"stores the operator has to check first."
                        for n in range(1, 12))
           + "\n1. Log in to the manager with admin privileges.\n"
             "2. Navigate to System > Certificates.\n"
             "3. To replace multiple certificates, perform the following steps:\n"
             "a) Select the certificates you want to replace.\n"
             "b) In the dialog box, choose the required option for each one.\n"
             "c) Click Save.\n"
             "4. To replace PI certificates, perform the following steps:\n"
             "a) Select the PI certificate that you want to replace.\n"
             "b) From the more option, click Replace Certificate.\n")

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with tarfile.open(os.path.join(self.dir, "vcf91-docs.tar"), "w") as archive:
            data = self.DOC.encode()
            info = tarfile.TarInfo(name="vcf91-replace-certificates.md")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        index = ApiIndex()
        index.add_spec(SPEC, "vcenter")
        config = Config(vc_host="vc", vc_user="u", vc_password="p",
                        max_response_chars=700, kb_source=self.dir,
                        kb_min_score=0.5, lean_tools=True, turn_memory="global")
        self.svc = ToolService(config, index, FakeClient())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, request):
        return slim_result(asyncio.run(self.svc.query(request=request, limit=15)))

    def _pages(self):
        out, pages = self._ask("인증서 교체 절차 알려줘"), []
        for _ in range(12):
            pages.append("\n".join(row.get("excerpt", "")
                                   for row in out.get("data") or []))
            if not _offers_the_rest(out):
                break
            out = self._ask("나머지 보여줘")
        return pages

    def test_a_page_of_sub_steps_carries_its_step(self):
        for page in self._pages():
            first = next((line for line in page.split("\n") if line.strip()), "")
            if first.strip().startswith("- a)") or first.strip().startswith("a)"):
                self.fail("page opens on a sub-step with no step: " + page[:120])

    def test_the_carried_step_is_the_right_one(self):
        pages = [p for p in self._pages() if "a) Select the certificates" in p]
        self.assertTrue(pages, "the sub-steps never shipped")
        self.assertIn("3. To replace multiple certificates", pages[0])

    def test_the_page_still_respects_the_cap(self):
        out = self._ask("인증서 교체 절차 알려줘")
        for _ in range(6):
            self.assertLessEqual(len(json.dumps(out, ensure_ascii=False)), 700)
            if not out.get("more"):
                break
            out = self._ask("나머지 보여줘")


class TestACitationAlwaysCarriesAPage(unittest.TestCase):
    """A stray line inside a configuration block became a heading.

    The manual's conversion made "init" and "Needed only if UMDS downloads
    are presented" into sections, and the citation then had no page number
    for the reader to look up.
    """

    PAGE = ("# Set Up an Offline Depot\n\n## Set Up an Offline Depot (p.3968)\n\n"
            "Configure an internal web server to host the binaries.\n\n"
            "## init\n\n"
            "*filter :INPUT DROP [0:0]\n-A INPUT -p tcp --dport 443 -j ACCEPT\n")

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with tarfile.open(os.path.join(self.dir, "vcf91-docs.tar"), "w") as archive:
            data = self.PAGE.encode()
            info = tarfile.TarInfo(name="vcf91-set-up-an-offline-depot.md")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_headless_section_borrows_the_page_above_it(self):
        ref, title = self.kb._ref("vcf91-set-up-an-offline-depot", "init")
        self.assertEqual(ref, "VCF 9.1 문서 p.3968")
        self.assertEqual(title, "Set Up an Offline Depot")

    def test_a_section_with_its_own_page_keeps_it(self):
        ref, title = self.kb._ref("vcf91-set-up-an-offline-depot",
                                  "Set Up an Offline Depot (p.3968)")
        self.assertEqual(ref, "VCF 9.1 문서 p.3968")
        self.assertEqual(title, "Set Up an Offline Depot")


if __name__ == "__main__":
    unittest.main()


class TestConsoleOutputInAKB(unittest.TestCase):
    """콘솔 출력을 그대로 실은 KB. 화면에 나온 그대로를 고정한다."""

    def test_a_banner_of_hashes_is_dropped(self):
        shaped = shape_excerpt(
            "Error #################### Errors Found #################### "
            "ERROR ERROR Support for weak signatures has been removed.")
        self.assertNotIn("####", shaped)
        self.assertIn("Errors Found", shaped)

    def test_a_repeated_log_level_starts_a_new_line(self):
        shaped = shape_excerpt(
            "INFO Verifying VECS store: MACHINE_SSL_CERT "
            "INFO Verifying VECS store: TRUSTED_ROOTS")
        self.assertEqual(len(shaped.splitlines()), 2, shaped)

    def test_a_log_level_with_no_message_is_dropped(self):
        self.assertEqual(shape_excerpt("ERROR"), "")
        self.assertIn("real message", shape_excerpt("ERROR: real message"))

    def test_a_step_number_split_from_its_title_stays_together(self):
        # "2 . Replace ..." 가 "2 ." 한 줄과 제목 한 줄로 갈라져 나왔다.
        shaped = shape_excerpt("2 . Replace the vCenter Machine Certificate")
        self.assertEqual(shaped, "2. Replace the vCenter Machine Certificate")

    def test_a_version_number_is_not_mistaken_for_a_step(self):
        shaped = shape_excerpt("Upgrade to vSphere 8 . 0 is required")
        self.assertIn("8 . 0", shaped)

    def test_a_table_rule_is_not_a_banner(self):
        # "---" 은 표 구분선이다. 세 자라 배너 규칙에 안 걸려야 한다.
        self.assertIn("---", shape_excerpt("| a | b |\n| --- | --- |"))

    def test_a_shell_comment_keeps_its_hash(self):
        self.assertIn("#", shape_excerpt("# set the depot first"))

    def test_a_glued_list_of_kb_titles_is_split(self):
        # KB 의 "관련 문서" 제목들이 한 줄로 붙어 들어온다.
        shaped = shape_excerpt(
            'Storage vMotion fails with error "No space left on device" '
            'Cloning and converting disks with vmkfstools')
        self.assertEqual(len(shaped.splitlines()), 2, shaped)

    def test_a_quote_inside_a_sentence_does_not_split_it(self):
        shaped = shape_excerpt(
            'The error "No space left on device" occurs when the datastore '
            'is full.')
        self.assertEqual(len(shaped.splitlines()), 1, shaped)


CORPUS = ""


class TestTheTranslationCapIsOnlyForTranslation(unittest.TestCase):
    """번역하지 않는 쪽에 번역 상한을 물리면 페이지가 반으로 깎인다."""

    def setUp(self):
        self.kb = KnowledgeBase(source=CORPUS).load() if CORPUS else None

    def test_literal_output_keeps_the_full_cap(self):
        kb = KnowledgeBase()
        kb.translate_cap = 650
        console = ("python /tmp/fixcerts.py replace --certType expired_only\n"
                   "INFO Verifying VECS store: MACHINE_SSL_CERT\n"
                   "ERROR certificate expired\n")
        self.assertEqual(
            kb._cap_for("kb-1", 1000, True, "한국어", console, reserve=False),
            1000)
        # 제안 몫을 떼면 그만큼 작다(답을 맞출 때 쓰는 값).
        self.assertEqual(
            kb._cap_for("kb-1", 1000, True, "한국어", console),
            1000 - kb.suggest_reserve)

    def test_prose_still_gets_the_smaller_cap(self):
        kb = KnowledgeBase()
        kb.translate_cap = 650
        prose = ("Replacing certificates using the script attached to this "
                 "article is deprecated. Use the new tool instead.")
        cap = kb._cap_for("kb-1", 1000, True, "한국어", prose)
        self.assertLessEqual(cap, 1000)


class TestRelatedTitles(unittest.TestCase):
    """관련 문서 제목이 낱말 가운데서 끊기면 글자가 깨진 것처럼 보인다."""

    def test_a_long_title_is_cut_at_a_word(self):
        from vcenter_mcp.kb import _clip_title
        clipped = _clip_title(
            "VCSA CLI - If STS cert has already expired and services are down",
            60)
        self.assertTrue(clipped.endswith("…"), clipped)
        self.assertLessEqual(len(clipped), 60)
        self.assertFalse(clipped[:-1].rstrip().endswith("e"), clipped)

    def test_a_short_title_is_left_alone(self):
        from vcenter_mcp.kb import _clip_title
        self.assertEqual(_clip_title("Short title", 60), "Short title")

    def test_one_very_long_word_is_still_cut(self):
        from vcenter_mcp.kb import _clip_title
        clipped = _clip_title("A" * 80, 20)
        self.assertEqual(len(clipped), 20)


class TestTheOfferDoesNotPointAtItself(unittest.TestCase):
    def test_the_section_being_read_is_not_offered(self):
        from vcenter_mcp import suggest
        picked = suggest.for_document(
            siblings=["Set Up an Offline Depot (p.3968)"], has_more=True)
        # suggest 는 걸러 주지 않는다 -- 거르는 쪽은 kb._offer_next 다.
        self.assertIn("Set Up an Offline Depot (p.3968)", picked)

    def test_a_page_suffix_does_not_hide_a_duplicate(self):
        import re
        bare = lambda n: re.sub(r"\s*\(p\.\d+\)\s*$", "", n).strip().lower()
        self.assertEqual(bare("Set Up an Offline Depot (p.3968)"),
                         bare("Set Up an Offline Depot"))


class TestAStepNumberAtAPageSeam(unittest.TestCase):
    """페이지가 "1." 로 끝나면 1번 단계가 어느 쪽에도 안 나왔다."""

    def test_a_lone_number_joins_its_title(self):
        shaped = shape_excerpt(
            "1.\nIn the VCF Business Services console, navigate to Licensing.\n"
            "2. Click Add.")
        self.assertIn("1. In the VCF Business Services console", shaped)
        self.assertIn("2. Click Add", shaped)

    def test_a_number_with_nothing_after_it_is_still_dropped(self):
        self.assertEqual(shape_excerpt("8."), "")

    def test_a_page_does_not_end_on_a_bare_step_number(self):
        from vcenter_mcp.kb import _no_dangling_step
        self.assertEqual(
            _no_dangling_step("assign them to the vCenter instances.\n1."),
            "assign them to the vCenter instances.")
        self.assertEqual(_no_dangling_step("upgrade to 8.0."),
                         "upgrade to 8.0.")


class TestTheEnvelopeLeavesRoomForTheAnswer(unittest.TestCase):
    """봉투(note·more·headline)가 번역 상한의 절반을 먹으면 본문이 한 줄이 된다."""

    def test_the_more_flag_is_a_marker_not_a_sentence(self):
        from vcenter_mcp.kb import MORE
        # 값은 모델이 읽지 않는다 -- 문구는 Agent Instructions 가 갖고 있다.
        self.assertLessEqual(len(MORE), 8, MORE)

    def test_the_notes_stay_short(self):
        from vcenter_mcp.kb import NOTE_LEAN, NOTE_LEAN_VERBATIM
        # "in English" 는 못 뺀다 -- 빼면 그대로 둘 것을 번역한다.
        # 95 -> 100: ", no 요약." (159, 2026-11-15: the model added a "요약:" paragraph to a pasted KB answer).
        self.assertLessEqual(len(NOTE_LEAN), 100, NOTE_LEAN)
        self.assertLessEqual(len(NOTE_LEAN_VERBATIM), 105, NOTE_LEAN_VERBATIM)

    def test_nothing_is_reserved_up_front_by_default(self):
        # 미리 떼면 문장 경계에서 반올림돼 뗀 것보다 훨씬 많이 잃는다.
        kb = KnowledgeBase()
        self.assertEqual(kb.suggest_reserve, 0)
        self.assertEqual(kb._cap_for("kb-1", 1000, True, "한국어"),
                         kb._cap_for("kb-1", 1000, True, "한국어", reserve=False))


class TestNothingOverTheTranslateCap(unittest.TestCase):
    """번역하라고 적어 보내는 답은 어느 경로로 오든 상한 안이어야 한다."""

    def test_a_long_answer_marked_for_translation_is_trimmed(self):
        from vcenter_mcp.kb import NOTE_LEAN, MORE, _wire
        kb = KnowledgeBase()
        out = {"status": 200, "ok": True, "source": "kb",
               "note": NOTE_LEAN, "headline": "KB 1 · Resolution",
               "data": [{"excerpt": ". ".join(
                   f"Sentence number {n} of the resolution" for n in range(40))}]}
        kb._enforce_translate_cap(out, 600)
        visible = {k: v for k, v in out.items() if not k.startswith("_")}
        self.assertLessEqual(_wire(visible), 600)
        self.assertEqual(out.get("more"), MORE)

    def test_an_answer_pasted_verbatim_is_left_alone(self):
        from vcenter_mcp.kb import NOTE_LEAN_VERBATIM, _wire
        kb = KnowledgeBase()
        body = ". ".join(f"Line {n} of console output" for n in range(40))
        out = {"status": 200, "ok": True, "source": "kb",
               "note": NOTE_LEAN_VERBATIM, "headline": "KB 1 · Resolution",
               "data": [{"excerpt": body}]}
        kb._enforce_translate_cap(out, 600)
        self.assertEqual(out["data"][0]["excerpt"], body)
        self.assertNotIn("more", out)


class TestKoreanSidecars(unittest.TestCase):
    """미리 옮겨 둔 한국어 본문. 모델은 붙여넣기만 한다."""

    def _corpus(self):
        import tarfile, io, tempfile
        directory = tempfile.mkdtemp()
        path = os.path.join(directory, "kb.tar")
        # 절 하나가 만들어지려면 본문이 어느 정도 길어야 한다.
        paragraph = " ".join(
            f"Clear unwanted data number {n} to free space on the datastore."
            for n in range(12))
        html = ("<html><body><h1>KB 900001 datastore full</h1>"
                f"<h2>Resolution</h2><p>{paragraph}</p>"
                "</body></html>").encode("utf-8")
        ko = json.dumps({"Resolution": "필요 없는 데이터를 지워 공간을 확보합니다."},
                        ensure_ascii=False).encode("utf-8")
        with tarfile.open(path, "w") as archive:
            for name, blob in (("kb-900001.html", html),
                               ("ko/kb-900001.json", ko)):
                info = tarfile.TarInfo(name)
                info.size = len(blob)
                archive.addfile(info, io.BytesIO(blob))
        return directory

    def test_the_korean_text_is_served_and_not_translated_again(self):
        from vcenter_mcp.kb import NOTE_LEAN
        directory = self._corpus()
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            self.assertIn("kb-900001", kb.pre_translated)
            out = kb.answer("KB 900001 해결 방법 한국어로 알려줘",
                            max_chars=1000, lean=True)
            body = " ".join(r["excerpt"] for r in out["data"])
            self.assertIn("공간을 확보", body)
            # 이미 한국어다 -- 모델에게 다시 옮기라고 하면 안 된다.
            self.assertNotEqual(out.get("note"), NOTE_LEAN)
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_a_sidecar_section_is_scored_on_its_english(self):
        """"스냅샷 만드는 방법" 이 "Consolidating snapshots" 를 보여 줬다
        (2026-10-02). 한국어로 갈아끼운 절은 영어 토큰이 없어 절 고르기에서
        늘 졌다. 영어 원문으로 점수를 매긴다."""
        import tarfile, io, tempfile
        directory = tempfile.mkdtemp()
        try:
            path = os.path.join(directory, "kb.tar")
            taking = " ".join(
                f"Right-click the virtual machine and select Take Snapshot step {n}."
                for n in range(10))
            consolidating = " ".join(
                f"Consolidate the snapshot disks of the virtual machine in the "
                f"vSphere UI when the Needs Consolidation column says Yes {n}."
                for n in range(16))
            html = ("<html><body><h1>KB 900004 Managing snapshots in the vSphere UI</h1>"
                    f"<h2>Taking a snapshot in the vSphere UI</h2><p>{taking}</p>"
                    f"<h2>Consolidating snapshots in the vSphere UI</h2><p>{consolidating}</p>"
                    "</body></html>").encode("utf-8")
            ko = json.dumps({"Taking a snapshot in the vSphere UI":
                             "가상 머신을 오른쪽 클릭하고 Take Snapshot 을 선택합니다."},
                            ensure_ascii=False).encode("utf-8")
            with tarfile.open(path, "w") as archive:
                for name, blob in (("kb-900004.html", html),
                                   ("ko/kb-900004.json", ko)):
                    info = tarfile.TarInfo(name)
                    info.size = len(blob)
                    archive.addfile(info, io.BytesIO(blob))
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            out = kb.answer("vSphere UI 에서 스냅샷 만드는 방법", max_chars=2400,
                            lean=True)
            self.assertIn("Taking a snapshot", out["headline"], out)
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_an_article_without_a_sidecar_is_untouched(self):
        directory = self._corpus()
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            self.assertEqual(kb.pre_translated, {"kb-900001"})
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_a_broken_sidecar_does_not_stop_the_load(self):
        import tarfile, io, tempfile
        directory = tempfile.mkdtemp()
        try:
            path = os.path.join(directory, "kb.tar")
            paragraph = " ".join(
                f"Free space number {n} on the datastore right now."
                for n in range(12))
            html = ("<html><body><h1>KB 900002 datastore full</h1>"
                    f"<h2>Resolution</h2><p>{paragraph}</p>"
                    "</body></html>").encode("utf-8")
            with tarfile.open(path, "w") as archive:
                for name, blob in (("kb-900002.html", html),
                                   ("ko/kb-900002.json", b"{not json")):
                    info = tarfile.TarInfo(name)
                    info.size = len(blob)
                    archive.addfile(info, io.BytesIO(blob))
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            self.assertTrue(kb.available())
            self.assertEqual(kb.pre_translated, set())
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_the_korean_note_says_it_is_already_korean(self):
        from vcenter_mcp.kb import NOTE_LEAN_KO
        directory = self._corpus()
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            out = kb.answer("KB 900001 해결 방법 알려줘", max_chars=1000, lean=True)
            # "in English" 라고 말하면 모델이 한국어를 고치려 든다.
            self.assertEqual(out["note"], NOTE_LEAN_KO)
            self.assertNotIn("in English", out["note"])
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_ranking_reads_the_english_even_after_the_swap(self):
        # 한국어는 같은 내용이 더 짧다. 그 길이로 순위를 매기면 문서가 밀린다.
        directory = self._corpus()
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            section = next(s for s in kb.sections if s.kb_id == "kb-900001")
            self.assertTrue(section.english)
            self.assertGreater(len(section.english), len(section.text))
            self.assertIn("Clear unwanted data", section.english)
        finally:
            shutil.rmtree(directory, ignore_errors=True)


class TestStepMarkersStayWithTheirText(unittest.TestCase):
    """PDF 는 목록 번호를 제자리에 두지 않는다. 화면에서 번호만 남으면 안 된다."""

    SOURCE = ("1. Upgrade vCenter\n"
              "a.\n"
              "For 8.x to 9.1.x upgrade, see Upgrade the vCenter Appliance b.\n"
              "For 9.0.x to 9.1.x upgrade, see Reduced Downtime Upgrade\n"
              "Upgrade ESXi hosts")

    def test_a_letter_marker_keeps_its_sentence(self):
        shaped = shape_excerpt(self.SOURCE)
        self.assertIn("a. For 8.x to 9.1.x upgrade", shaped)
        self.assertIn("b. For 9.0.x to 9.1.x upgrade", shaped)

    def test_no_line_is_just_a_marker(self):
        for line in shape_excerpt(self.SOURCE).splitlines():
            stripped = line.lstrip("- ").strip()
            with self.subTest(line):
                self.assertNotRegex(stripped, r"^(?:[a-z]|\d{1,2})[.)]$")

    def test_a_sentence_ending_in_a_number_keeps_it(self):
        # "20." 을 단계 번호로 오인해 떼어 내면 내용이 사라진다.
        self.assertIn("20.", shape_excerpt("The recommended buffer is 20."))

    def test_a_version_number_is_not_a_marker(self):
        shaped = shape_excerpt("Upgrade to version 8.0. Then reboot.")
        self.assertIn("version 8.0.", shaped)


class TestSuggestionsNameTheirArticle(unittest.TestCase):
    """절 이름만 내보내면 다른 서버가 채 간다.

    "Symptoms" 는 VCF Operations 의 알림 용어이기도 해서, 그 제안을 누르자
    ops 서버가 증상 1,451개를 내놓았다.
    """

    def _corpus(self):
        import io
        import tarfile
        import tempfile
        directory = tempfile.mkdtemp()
        path = os.path.join(directory, "kb.tar")
        body = " ".join(f"Clear unwanted data number {n} to free space."
                        for n in range(12))
        symptoms = " ".join(f"The datastore shows symptom {n} in the UI."
                            for n in range(12))
        html = ("<html><body><h1>KB 900001 datastore full</h1>"
                f"<h2>Resolution</h2><p>{body}</p>"
                f"<h2>Symptoms</h2><p>{symptoms}</p>"
                "</body></html>").encode("utf-8")
        with tarfile.open(path, "w") as archive:
            info = tarfile.TarInfo("kb-900001.html")
            info.size = len(html)
            archive.addfile(info, io.BytesIO(html))
        return directory

    def test_a_section_suggestion_names_its_article(self):
        directory = self._corpus()
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            out = kb.answer("KB 900001 해결 방법 알려줘", max_chars=1000, lean=True)
            offered = out.get("next") or []
            self.assertTrue(offered, out)
            for question in offered:
                with self.subTest(question):
                    self.assertTrue(
                        question.startswith("KB 900001")
                        or "(p." in question or "요약해줘" in question
                        # 꼬리를 합친 뒤로 이어보기가 목록의 첫 항목이다.
                        or question == "나머지 보여줘",
                        question)
        finally:
            shutil.rmtree(directory, ignore_errors=True)


class TestCondensedKoreanIsLabelled(unittest.TestCase):
    """핵심만 추려 실었으면 원문 전체인 척하면 안 된다."""

    def _corpus(self, condensed):
        import io
        import tarfile
        import tempfile
        directory = tempfile.mkdtemp()
        path = os.path.join(directory, "kb.tar")
        body = " ".join(f"Clear unwanted data number {n} to free space."
                        for n in range(12))
        html = ("<html><body><h1>KB 900003 datastore full</h1>"
                f"<h2>Resolution</h2><p>{body}</p></body></html>").encode("utf-8")
        rows = {"Resolution": "불필요한 데이터를 지워 공간을 확보합니다."}
        if condensed:
            rows["_condensed"] = True
        ko = json.dumps(rows, ensure_ascii=False).encode("utf-8")
        with tarfile.open(path, "w") as archive:
            for name, blob in (("kb-900003.html", html),
                               ("ko/kb-900003.json", ko)):
                info = tarfile.TarInfo(name)
                info.size = len(blob)
                archive.addfile(info, io.BytesIO(blob))
        return directory

    def _headline(self, condensed):
        directory = self._corpus(condensed)
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            out = kb.answer("KB 900003 해결 방법 알려줘", max_chars=1000, lean=True)
            return out.get("headline", "")
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_a_condensed_article_says_so(self):
        self.assertTrue(self._headline(True).endswith("(핵심)"),
                        self._headline(True))

    def test_a_full_translation_does_not(self):
        self.assertNotIn("(핵심)", self._headline(False))

    def test_the_marker_key_is_not_served_as_a_section(self):
        directory = self._corpus(True)
        try:
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            self.assertNotIn("_condensed", kb._korean.get("kb-900003", {}))
        finally:
            shutil.rmtree(directory, ignore_errors=True)


class TestKoreanProseIsNotACommand(unittest.TestCase):
    """한국어 설명 문장이 코드블록에 갇히지 않는다.

    핵심 사이드카의 "vmkfstools 로 VMDK 를 다른 데이터스토어에 복제합니다."
    가 명령으로 잡혀 ``` 안에 들어갔다. 명령 판정은 영어 산문 단어만 보므로
    한국어 문장에는 걸러낼 단어가 없었다. 셸 명령에 한글은 없다.
    """

    def test_a_korean_sentence_opening_with_a_tool_name_is_prose(self):
        line = "vmkfstools 로 VMDK 를 다른 데이터스토어에 복제합니다."
        self.assertFalse(kb._is_command(line), line)

    def test_a_real_command_is_still_a_command(self):
        self.assertTrue(kb._is_command("vmkfstools -i disk.vmdk /vmfs/volumes/ds1/disk.vmdk"))

    def test_korean_prose_survives_shaping_without_a_fence(self):
        text = ("데이터스토어 공간을 확보하는 방법입니다.\n"
                "vmkfstools 로 VMDK 를 다른 데이터스토어에 복제합니다.\n"
                "여유 공간은 20% 이상 권장합니다.")
        self.assertNotIn("```", shape_excerpt(text))


class TestAQuotedCrossReferenceStillAnswers(unittest.TestCase):
    """본문에 적힌 다른 KB 참조를 그대로 되물어도 막다른 길이 되지 않는다.

    Playground 에서 KB 318352 를 읽던 사람이 본문의 "Performing a rescan of
    the storage on an ESXi host" 를 그대로 물었다. 그 문장을 담은 절이
    코퍼스에 없어서 `must_carry` 가 답을 통째로 버렸고, 화면에는 "문서에서
    해당 내용을 찾지 못했습니다" 만 떴다. 인용문을 담은 절이 있으면 그쪽을
    쓰고, 없으면 평범한 검색 결과로 답한다.
    """

    def _corpus(self):
        directory = tempfile.mkdtemp()
        page = (
            "<html><body><h1>{title}</h1><h2>Resolution</h2><p>{body}</p>"
            "</body></html>")
        articles = {
            "kb-900010": ("Virtual machine stops with no more space",
                          "Free space on the datastore by deleting old log "
                          "bundles and ISO images. After growing the LUN on "
                          "the backend, run a cluster level scan so the new "
                          "capacity is seen. Storage vMotion moves the disk "
                          "to a datastore with room to spare."),
            "kb-900011": ("Troubleshooting LUNs detected as snapshot LUNs",
                          "Rescan the storage adapters on every ESXi host in "
                          "the cluster so the new LUN capacity is picked up. "
                          "A cluster level rescan of the storage covers every "
                          "host at once and is the supported way to do it."),
        }
        with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
            for kb_id, (title, body) in articles.items():
                raw = page.format(title=title, body=body).encode()
                info = tarfile.TarInfo(f"{kb_id}.html")
                info.size = len(raw)
                archive.addfile(info, io.BytesIO(raw))
        return directory

    def test_an_unheld_cross_reference_falls_back_to_search(self):
        directory = self._corpus()
        try:
            store = KnowledgeBase(source=directory, min_score=0.5).load()
            quote = "Performing a rescan of the storage on an ESXi host"
            out = store.answer(quote, max_chars=1000, lean=True,
                               must_carry=quote)
            self.assertIsNotNone(out, "제안해 놓고 답하지 못했다")
            self.assertIn("900011", out.get("headline", ""))
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_the_article_that_carries_the_sentence_wins(self):
        directory = self._corpus()
        try:
            store = KnowledgeBase(source=directory, min_score=0.5).load()
            quote = "deleting old log bundles and ISO images"
            out = store.answer(quote, max_chars=1000, lean=True,
                               must_carry=quote)
            self.assertIsNotNone(out)
            self.assertIn("900010", out.get("headline", ""))
        finally:
            shutil.rmtree(directory, ignore_errors=True)


class TestCrossReferencesSayWhatIsHeld(unittest.TestCase):
    """다른 KB 로 가는 링크는 되물을 수 있는지 화면에서 드러나야 한다.

    Playground 에서 본문에 적힌 참조 제목을 그대로 물었다가 "찾지 못했습니다"
    로 끝났다. 이 코퍼스의 KB 링크 614개 중 실제로 가진 문서는 188개뿐이다.
    href 에 문서 번호가 있으므로 추측 없이 가를 수 있다.
    """

    def _corpus(self):
        directory = tempfile.mkdtemp()
        link = ('<a href="https://knowledge.broadcom.com/external/article/'
                '{n}">{t}</a>')
        page = ("<html><head><title>{title}</title></head><body>"
                "<h2>Resolution</h2><p>{body}</p>"
                "<h2>Additional Information</h2><ul>"
                "<li>{links}</li></ul></body></html>")
        held = link.format(n="900021", t="Restarting the management agents")
        gone = link.format(n="777777", t="Performing a rescan of the storage")
        files = {
            "kb-900020": page.format(
                title="Virtual machine stops with no more space",
                body="Free space on the datastore by deleting old log "
                     "bundles and ISO images before growing the LUN.",
                links=held + "</li><li>" + gone),
            "kb-900021": page.format(
                title="Restarting the management agents",
                body="Restart the management agents on the ESXi host from "
                     "the direct console or over SSH when services hang.",
                links=""),
        }
        with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
            for kb_id, raw in files.items():
                blob = raw.encode()
                info = tarfile.TarInfo(f"{kb_id}.html")
                info.size = len(blob)
                archive.addfile(info, io.BytesIO(blob))
        return directory

    def setUp(self):
        self.dir = self._corpus()
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _text(self):
        return "\n".join(s.text for s in self.kb.sections)

    def test_a_link_we_hold_carries_its_number(self):
        self.assertIn("Restarting the management agents (KB 900021)",
                      self._text())

    def test_a_link_we_do_not_hold_says_so(self):
        body = self._text()
        # Its Broadcom page, not "(미보유)": the showcase audience could not read the marker and
        # the model rewrote it as "(미보요)" (2026-10-22). The link opens; the marker did not.
        self.assertIn("Performing a rescan of the storage "
                      "(https://knowledge.broadcom.com/external/article/777777)", body)
        self.assertNotIn("(KB 777777)", body)
        self.assertNotIn("미보유", body)

    def test_the_index_reads_a_link_as_before(self):
        # Search scores stay as they were (the routing baseline): the index sees NOT_HELD.
        from vcenter_mcp.kb import NOT_HELD, _index_text
        self.assertEqual(_index_text("rescan (https://knowledge.broadcom.com/external/article/777777)"),
                         f"rescan {NOT_HELD}")

    def test_no_marker_leaks_into_the_text(self):
        self.assertFalse(any(mark in self._text()
                             for mark in ("\x00", "\x01", "\x02")))

    def test_each_link_keeps_its_own_line(self):
        self.assertIn("(KB 900021)\n", self._text())


class TestNothingFoundStillOffersSomething(unittest.TestCase):
    """못 찾았을 때 대화가 끊기지 않게 가까운 문서를 내준다."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_nearest_documents_carry_a_reference(self):
        near = self.kb.nearest("licensing")
        self.assertTrue(near)
        self.assertTrue(all(" · " in line for line in near), near)

    def test_a_question_about_nothing_offers_nothing(self):
        self.assertEqual(self.kb.nearest("zzzqqq 없는주제 xyzzy"), [])


class TestTheLastPageSaysItIsTheLast(unittest.TestCase):
    """마지막 쪽은 "더 없다" 를 적어서 보낸다.

    Playground 에서 KB 442290 의 마지막 쪽에 "이어서 보려면 '나머지 보여줘'"
    가 붙었고, 눌러 보면 "문서의 끝입니다" 가 나왔다. 서버는 그 쪽에 `more`
    를 붙이지 않았다 -- 4K 모델이 앞 턴의 모양을 따라 그 줄을 한 번 더 찍은
    것이다. 없음으로 알리는 신호는 작은 모델에게 약하다.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _walk(self):
        out = self.kb.answer("VCF Operations 에서 라이선스 추가하는 방법",
                             max_chars=1000, lean=True)
        pages, cursor = [out], out.get("_continue")
        for _ in range(12):
            if not cursor:
                break
            nxt = self.kb.continue_from(cursor, max_chars=1000, lean=True,
                                        request="나머지 보여줘")
            if nxt is None:
                break
            pages.append(nxt)
            cursor = nxt.get("_continue")
        return pages

    def test_a_middle_page_offers_the_rest(self):
        pages = self._walk()
        self.assertGreater(len(pages), 1, "쪽이 나뉘지 않아 확인할 수 없다")
        self.assertEqual(pages[-2].get("more"), "yes")

    def test_the_last_page_says_no(self):
        self.assertEqual(self._walk()[-1].get("more"), "no")

    def test_the_last_page_carries_no_cursor(self):
        self.assertIsNone(self._walk()[-1].get("_continue"))


class TestWeDoNotSuggestTheSectionBeingRead(unittest.TestCase):
    """지금 읽는 절을 "이어서 물어볼 것" 으로 다시 권하지 않는다.

    머리말에 "(핵심)" 을 붙이면서 자기 참조 방지가 깨졌다. 비교는 "(p.3968)"
    만 떼고 있었고 "Resolution (핵심)" 은 "Resolution" 과 다른 이름이 되어,
    읽고 있는 절이 제안 목록 맨 앞에 다시 나왔다.
    """

    def test_our_own_labels_are_stripped_before_comparing(self):
        for name in ("Resolution (핵심)", "Resolution (이어서)",
                     "Resolution (p.3968)", "Resolution (p.12) (핵심)"):
            self.assertEqual(kb._OUR_LABEL.sub("", name).strip(), "Resolution",
                             name)

    def test_a_real_parenthesis_in_a_heading_survives(self):
        name = "Permanent Device Loss (PDL)"
        self.assertEqual(kb._OUR_LABEL.sub("", name).strip(), name)


class TestSuggestionsCanBeTurnedOff(unittest.TestCase):
    """VC_KB_SUGGEST=off 면 제안을 붙이지 않는다.

    4K 창에서 턴이 죽을 때, 원인이 답의 꼬리(제안·이어보기 안내)인지 본문인지
    재빌드 없이 가르기 위한 스위치다. 서버가 767자로 정상 응답했는데도 화면이
    죽는 일이 있었고, 그때 추측으로 동작을 바꾸는 대신 이 스위치로 확인한다.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        self.previous = os.environ.get("VC_KB_SUGGEST")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        if self.previous is None:
            os.environ.pop("VC_KB_SUGGEST", None)
        else:
            os.environ["VC_KB_SUGGEST"] = self.previous

    def _answer(self):
        store = KnowledgeBase(source=self.dir, min_score=0.5).load()
        return store.answer("VCF Operations 에서 라이선스 추가하는 방법",
                            max_chars=1000, lean=True)

    def test_off_removes_the_tail(self):
        os.environ["VC_KB_SUGGEST"] = "off"
        self.assertIsNone(self._answer().get("next"))

    def test_on_is_the_default(self):
        os.environ.pop("VC_KB_SUGGEST", None)
        store = KnowledgeBase(source=self.dir, min_score=0.5).load()
        self.assertTrue(store.suggest)


class TestOnlyOneTailGoesOut(unittest.TestCase):
    """꼬리는 하나만 나간다.

    `more` 와 제안 목록을 함께 보내면 모델이 "이어서 보려면 '나머지 보여줘'"
    줄과 "이어서 물어볼 만한 것:" 목록을 따로 찍는다. 4K 창에서는 그 둘을 다
    찍다가 턴이 죽었다 -- 서버는 767자로 정상 응답했는데 화면에는 "An error
    has occurred" 만 떴고, 제안을 끄자(663자) 같은 질문이 살았다. 같은 답이
    781자여도 꼬리가 하나면 살았으므로 크기가 아니라 꼬리 개수가 원인이다.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        _tar(self.dir)
        index = ApiIndex.__new__(ApiIndex)
        index.operations, index.by_id, index.tags = [], {}, {}
        config = Config(vc_host="vc", vc_user="u", vc_password="p",
                        max_response_chars=1000, kb_source=self.dir,
                        kb_min_score=0.5, lean_tools=True, turn_memory="global")
        self.svc = ToolService(config, index, FakeClient())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, request):
        return slim_result(asyncio.run(self.svc.query(request=request, limit=15)))

    def test_a_cut_answer_sends_the_rest_in_the_list_not_as_more(self):
        out = self._ask("VCF Operations 에서 라이선스 추가하는 방법")
        self.assertEqual((out.get("next") or [None])[0], "나머지 보여줘", out)
        self.assertNotIn("more", out)

    def test_the_two_tails_never_ship_together(self):
        out = self._ask("VCF Operations 에서 라이선스 추가하는 방법")
        picked = out.get("next") or []
        self.assertFalse("more" in out and picked
                         and picked[0] == "나머지 보여줘", out)

    def test_reading_on_still_reaches_the_end(self):
        out = self._ask("VCF Operations 에서 라이선스 추가하는 방법")
        for _ in range(12):
            if not _offers_the_rest(out):
                break
            out = self._ask("나머지 보여줘")
        done = self._ask("나머지 보여줘")
        self.assertEqual(done["headline"], "문서의 끝입니다. 더 볼 내용이 없습니다.")


class TestTextPulledOutOfAPdf(unittest.TestCase):
    """PDF 에서 뽑은 본문의 찌꺼기 때문에 문장이 깨지지 않는다.

    매뉴얼(vcf91)은 PDF 에서 뽑은 것이라 원문에 없는 것들이 섞여 있다.
    화면에서 두 가지가 드러났다 -- 참조 제목이 두 항목으로 갈라졌고
    ("See Managing ESX Hosts in VMware Cloud" / "Foundation."), 낱말에
    붙은 숫자가 단계 번호로 읽혀 없던 단계가 생겼다("sfo01." → "sfo" 와
    "01. The name ...").
    """

    def test_a_lone_bullet_does_not_break_a_sentence(self):
        raw = ("• Hosts must be commissioned with the target type. "
               "See Managing ESX Hosts in VMware Cloud\n•\n•\n\nFoundation.\n")
        self.assertIn("VMware Cloud Foundation.", _reflow(raw))

    def test_bullets_with_content_survive(self):
        out = _reflow("• First item\n• Second item\n\n• Third item")
        for item in ("First item", "Second item", "Third item"):
            self.assertIn(item, out)

    def test_a_number_glued_to_a_word_keeps_its_word(self):
        # 이름이 "sfo01" 인데 "sfo" 와 "01." 로 갈라져 없던 단계가 생겼다.
        shaped = shape_excerpt("Type a name, such as sfo01. The name must be short.")
        self.assertIn("sfo01.", shaped)
        self.assertNotIn("\n01.", shaped)

    def test_a_real_step_keeps_its_number(self):
        shaped = shape_excerpt("Click Next. 7. On the General information page, go on.")
        self.assertIn("7. On the General information page", shaped)

    def test_a_version_number_is_not_a_step(self):
        shaped = shape_excerpt("Upgrade to version 9.1. The upgrade runs.")
        self.assertIn("version 9.1.", shaped)
        self.assertNotIn("\n1.", shaped)

    def test_a_reference_with_no_target_is_dropped(self):
        self.assertEqual(kb._no_dangling_step("- Commission the hosts.\n- See"),
                         "- Commission the hosts.")

    def test_a_reference_with_a_target_stays(self):
        kept = "- See the upgrade guide for details"
        self.assertEqual(kb._no_dangling_step(kept), kept)


class TestAnOutlineThatDoesNotFitCanBeContinued(unittest.TestCase):
    """잘린 목차는 이어서 볼 수 있어야 한다.

    화면에 "... 외 절 14개" 와 "이어서 보려면 '나머지 보여줘'" 가 같이 떴는데,
    눌러 보면 "문서의 끝입니다" 가 나왔다. 절 14개가 어디에도 없었다 --
    있다고 해놓고 못 보여준 셈이다.
    """

    def _corpus(self):
        directory = tempfile.mkdtemp()
        parts = ["# Shutting Down VMware Cloud Foundation\n"]
        for n in range(1, 24):
            parts.append(
                f"\n## Shut Down Component Number {n} in the Domain (p.{4240 + n})\n\n"
                f"Shut down component number {n} before moving on to the next "
                f"one so that no data is lost during the maintenance window.\n")
        raw = "".join(parts).encode()
        with tarfile.open(os.path.join(directory, "docs.tar"), "w") as archive:
            info = tarfile.TarInfo("vcf91-shutting-down-vmware-cloud.md")
            info.size = len(raw)
            archive.addfile(info, io.BytesIO(raw))
        return directory

    def setUp(self):
        self.dir = self._corpus()
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _walk(self, cap=800):
        first = self.kb.outline("vcf91-shutting-down-vmware-cloud",
                                max_chars=cap, lean=True)
        pages, cursor = [first], first.get("_continue")
        for _ in range(12):
            if not cursor:
                break
            nxt = self.kb.continue_from(cursor, max_chars=cap, lean=True,
                                        request="나머지 보여줘")
            if nxt is None:
                break
            pages.append(nxt)
            cursor = nxt.get("_continue")
        return pages

    def test_a_cut_outline_offers_the_rest(self):
        first = self._walk()[0]
        self.assertIn("외 절", first["data"][0]["excerpt"])
        self.assertEqual(first.get("more"), "yes")
        self.assertIsNotNone(first.get("_continue"))

    def test_every_section_name_is_shown_in_the_end(self):
        shown = "\n".join(p["data"][0]["excerpt"] for p in self._walk())
        for n in range(1, 24):
            with self.subTest(n):
                self.assertIn(f"Component Number {n} ", shown)

    def test_the_last_outline_page_says_it_is_the_last(self):
        self.assertEqual(self._walk()[-1].get("more"), "no")

    def test_the_headline_keeps_the_real_total(self):
        for page in self._walk():
            self.assertIn("절 23개", page["headline"])


class TestAPageEndsOnSomethingReadable(unittest.TestCase):
    """쪽 끝에 뜻 없는 조각을 남기지 않는다.

    화면에서 세 가지가 보였다 -- 하위 단계 표시만 남은 "- e.", 가리킬 제목을
    잃은 "- See", 문장을 열기만 한 "- For". 셋 다 다음 쪽 첫 줄에 이어지는
    말이 있어서, 이쪽에 남은 조각은 아무 것도 알려주지 않는다.
    """

    def test_a_sub_step_letter_alone_is_dropped(self):
        self.assertEqual(kb._no_dangling_step("- a. Log in first.\n- b."),
                         "- a. Log in first.")

    def test_a_step_number_alone_is_dropped(self):
        self.assertEqual(kb._no_dangling_step("- Do the first thing.\n- 3)"),
                         "- Do the first thing.")

    def test_a_sentence_opener_alone_is_dropped(self):
        self.assertEqual(kb._no_dangling_step("- Note the IP addresses.\n- For"),
                         "- Note the IP addresses.")

    def test_a_word_that_opens_a_real_line_stays(self):
        kept = "- Note the IP addresses.\n- Format the disk before you start."
        self.assertEqual(kb._no_dangling_step(kept), kept)

    def test_short_table_cells_are_not_touched(self):
        kept = "- Option\n- Description"
        self.assertEqual(kb._no_dangling_step(kept), kept)

    def test_no_empty_bullet_is_left_behind(self):
        for text in ("- Step one.\n- 3)", "- a. Log in.\n- b.",
                     "- Verify the account.\n- See"):
            with self.subTest(text):
                self.assertFalse(kb._no_dangling_step(text).endswith("-"))

    def test_a_single_line_answer_survives(self):
        self.assertEqual(kb._no_dangling_step("- Only one item."),
                         "- Only one item.")


class TestStepNumbersReadOutOfATwoColumnPdf(unittest.TestCase):
    """번호와 본문이 따로 읽힌 절차를 되붙인다.

    화면에 "1." 과 "2." 만 뜨고 본문이 없었다. PDF 의 번호 매긴 목록이 두
    단으로 뽑히면 번호가 먼저 다 나오고 본문이 뒤따르기 때문이다. 매뉴얼
    1,328편 중 103편(8%)에 이 모양이 있다.

    번호 개수와 본문 줄 수가 정확히 같을 때만 짝짓는다. 설명 줄이 섞이면
    몇 번째가 어느 줄인지 알 수 없으므로 번호를 버린다 -- 틀린 번호를
    붙이는 것보다 낫다.
    """

    def test_an_exact_run_gets_its_numbers_back(self):
        raw = ("To import a license:\n1.\n2.\n3.\n\n"
               "Click Import License File.\n"
               "In the pop-up window, click Browse.\n"
               "Upload the license file, and click Complete.\n")
        out = kb._rejoin_split_steps(raw)
        self.assertIn("1. Click Import License File.", out)
        self.assertIn("3. Upload the license file, and click Complete.", out)

    def test_an_uncertain_run_keeps_the_text_and_drops_the_numbers(self):
        raw = ("Process:\n1.\n2.\nLog in.\nClick Save.\n"
               "You can also cancel here.\n")
        out = kb._rejoin_split_steps(raw)
        for line in ("Log in.", "Click Save.", "You can also cancel here."):
            self.assertIn(line, out)
        self.assertNotIn("\n1.\n", out)
        self.assertNotIn("1. Log in.", out)

    def test_numbers_already_next_to_their_text_are_left_alone(self):
        raw = "1. Already numbered.\n2. Still fine."
        self.assertEqual(kb._rejoin_split_steps(raw), raw)

    def test_a_single_stray_number_is_not_a_run(self):
        raw = "See section\n4.\nThe rest follows."
        self.assertEqual(kb._rejoin_split_steps(raw), raw)

    def test_numbers_out_of_order_are_not_a_run(self):
        raw = "Versions:\n1.\n5.\nFirst thing.\nSecond thing."
        self.assertEqual(kb._rejoin_split_steps(raw), raw)


class TestTwoColumnTablesFromAPdf(unittest.TestCase):
    """Option/Description 표를 "이름: 설명" 줄로 되붙인다.

    PDF 의 두 단 표는 칸이 빈 줄로 나뉜 채 번갈아 나온다. 그대로 두면
    "- Option", "- Description", "- Workload Domain Name" 이 따로 떠서 어느
    설명이 어느 항목의 것인지 알 수 없다. 매뉴얼 1,328편 중 177편(13%),
    표 675개가 이 모양이다.
    """

    def test_a_table_becomes_name_and_description_lines(self):
        raw = ("Option\n\nDescription\n\nWorkload Domain Name\n\n"
               "Type a name for the domain, such as sfo01.\n\n"
               "Deploy infrastructure only\n\n"
               "Creates a domain without an ESX cluster.\n")
        out = kb._fold_doc_tables(raw)
        self.assertIn("- Workload Domain Name: Type a name for the domain, "
                      "such as sfo01.", out)
        self.assertIn("- Deploy infrastructure only: Creates a domain without "
                      "an ESX cluster.", out)
        self.assertNotIn("\nOption\n", out)

    def test_a_header_glued_to_the_previous_sentence_still_starts_a_table(self):
        raw = ("Deploys a fully provisioned domain.\nOption\n\nDescription\n\n"
               "Domain infrastructure only\n\nCreates a domain without a cluster.\n")
        out = kb._fold_doc_tables(raw)
        self.assertIn("Deploys a fully provisioned domain.", out)
        self.assertIn("- Domain infrastructure only: Creates a domain without "
                      "a cluster.", out)

    def test_a_second_table_is_not_folded_into_the_first(self):
        raw = ("Option\n\nDescription\n\nFirst\n\nThe first one.\n\n"
               "Option\n\nDescription\n\nSecond\n\nThe second one.\n")
        out = kb._fold_doc_tables(raw)
        self.assertIn("- First: The first one.", out)
        self.assertIn("- Second: The second one.", out)
        self.assertNotIn("Description: ", out)

    def test_a_step_ends_the_table(self):
        raw = ("Option\n\nDescription\n\nFirst\n\nThe first one.\n\n"
               "4. On the Upgrades tab, click Configure.\n")
        out = kb._fold_doc_tables(raw)
        self.assertIn("- First: The first one.", out)
        self.assertIn("4. On the Upgrades tab, click Configure.", out)

    def test_text_with_no_table_is_untouched(self):
        raw = "Just a paragraph.\n\nAnd another one."
        self.assertEqual(kb._fold_doc_tables(raw), raw)


class TestACatalogueSentenceDoesNotBecomeTheAnswer(unittest.TestCase):
    """무엇이 있다고 알리기만 하는 문장으로 답을 열지 않는다.

    "VCF 9.1 에서 알려진 이슈가 뭐가 있어?" 에 "The following known issues
    impact the functionality included in the VCF 9.1 Provider Management UI."
    한 줄과 절 이름만 나왔다. 그 문장이 물어본 낱말을 그대로 담고 있어 발췌
    점수에서 늘 이겼기 때문이다. 읽어도 어떤 이슈인지 알 수 없다.
    """

    def _corpus(self):
        directory = tempfile.mkdtemp()
        body = (
            "Provider Management\n"
            "The following known issues impact the functionality included in "
            "the VCF 9.1 Provider Management UI.\n"
            "Deploying a supervisor fails when the storage policy is missing. "
            "The task stops at eighty percent and reports a policy error.\n"
            "Workaround: Create the storage policy before you deploy.\n"
            "The token refresh breaks long running pipelines in Python "
            "runtimes when an external authentication provider is used.\n"
            "Workaround: Restart the pipeline after the token refresh.\n")
        page = f"<html><head><title>Known Issues</title></head><body><h2>VCF Automation</h2><p>{body}</p></body></html>"
        raw = page.encode()
        with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
            info = tarfile.TarInfo("kb-900030.html")
            info.size = len(raw)
            archive.addfile(info, io.BytesIO(raw))
        return directory

    def test_the_answer_carries_a_real_issue(self):
        directory = self._corpus()
        try:
            store = KnowledgeBase(source=directory, min_score=0.5).load()
            out = store.answer("VCF 9.1 에서 알려진 이슈가 뭐가 있어?",
                               max_chars=700, lean=True)
            shown = out["data"][0]["excerpt"]
            self.assertIn("Workaround", shown, shown)
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_the_pointer_sentences_are_recognised(self):
        for sentence in ("The following known issues impact the UI.",
                         "This document contains the following sections",
                         "This section describes the upgrade order.",
                         "For more information, see the upgrade guide.",
                         "Refer to the release notes."):
            with self.subTest(sentence):
                self.assertTrue(kb._POINTS_FORWARD.search(sentence), sentence)

    def test_a_real_sentence_is_not_mistaken_for_a_pointer(self):
        for sentence in ("Deploying a supervisor fails when the policy is missing.",
                         "Workaround: Create the storage policy first.",
                         "The upgrade stops at eighty percent."):
            with self.subTest(sentence):
                self.assertFalse(kb._POINTS_FORWARD.search(sentence), sentence)


class TestLiteralPassagesStillGetTranslatedAt16K(unittest.TestCase):
    """오류문·경로가 많은 절이 첫 절이어도 16K 에서는 문장을 옮기라고 말한다.

    KB 410291 (2026-10-06): Issue 절이 vmdk 경로투성이라 답 전체가 "in English"
    로 나갔고, Cause·Resolution 산문까지 영어로 화면에 떴다.
    """

    ISSUE = ("Consolidation failed for disk node 'scsi0:0': Failed to send "
             "allocated bitmap to VMkernel while copying disks from "
             "'/vmfs/volumes/ds/vm/vm_5-000001.vmdk' to "
             "'/vmfs/volumes/ds/vm/vm_5.vmdk'.")

    def _answer(self, translate):
        kb = KnowledgeBase(translate=translate)
        out = {"status": 200, "ok": True, "source": "kb",
               "data": [{"kb_id": "kb-410291", "section": "Issue/Introduction",
                         "excerpt": self.ISSUE},
                        {"kb_id": "kb-410291", "section": "Cause",
                         "excerpt": "The copy fails due to storage connectivity issues."}]}
        return kb._lean(out)

    def test_all_translates_prose_and_keeps_the_strings(self):
        from vcenter_mcp.kb import NOTE_LEAN_LITERAL
        out = self._answer("all")
        self.assertEqual(out["note"], NOTE_LEAN_LITERAL)
        self.assertIn("into Korean", NOTE_LEAN_LITERAL)
        # 어느 절을 그대로 둘지는 서버가 행에 찍는다 -- 모델이 고르지 않는다.
        self.assertTrue(out["data"][0].get("verbatim"))
        self.assertNotIn("verbatim", out["data"][1])

    def test_a_literal_row_after_a_prose_row_is_also_marked(self):
        from vcenter_mcp.kb import NOTE_LEAN_LITERAL
        kb = KnowledgeBase(translate="all")
        out = {"status": 200, "ok": True, "source": "kb",
               "data": [{"kb_id": "kb-1", "section": "Resolution",
                         "excerpt": "Migrate the virtual machine and retry."},
                        {"kb_id": "kb-1", "section": "Symptoms",
                         "excerpt": self.ISSUE}]}
        out = kb._lean(out)
        self.assertEqual(out["note"], NOTE_LEAN_LITERAL)
        self.assertNotIn("verbatim", out["data"][0])
        self.assertTrue(out["data"][1].get("verbatim"))

    def test_the_4k_deployments_still_paste_verbatim(self):
        from vcenter_mcp.kb import NOTE_LEAN_VERBATIM
        self.assertEqual(self._answer("kb")["note"], NOTE_LEAN_VERBATIM)
        self.assertEqual(self._answer("none")["note"], NOTE_LEAN_VERBATIM)

    def test_prose_first_passages_are_unchanged(self):
        from vcenter_mcp.kb import NOTE_LEAN
        kb = KnowledgeBase(translate="all")
        out = {"status": 200, "ok": True, "source": "kb",
               "data": [{"kb_id": "kb-1", "section": "Resolution",
                         "excerpt": "Migrate the virtual machine and retry."}]}
        self.assertEqual(kb._lean(out)["note"], NOTE_LEAN)


class TestMaskedIdsInsidePathsSurvive(unittest.TestCase):
    """Broadcom 이 '#######' 로 가린 ID 는 경로의 일부다. 구분선이 아니다."""

    def test_a_masked_vmdk_path_keeps_its_hashes(self):
        from vcenter_mcp.kb import shape_excerpt
        path = "/vmfs/volumes/#######-########-####-############/######/######_5-0000##.vmdk"
        out = shape_excerpt(f"copying disks from '{path}' to the base disk.", prose=True)
        self.assertIn(path, out)
        self.assertNotIn(" - - - ", out)

    def test_a_standalone_banner_is_still_removed(self):
        from vcenter_mcp.kb import shape_excerpt
        out = shape_excerpt("#################### Errors Found ####################", prose=True)
        self.assertNotIn("####", out)
        self.assertIn("Errors Found", out)


class TestAProcedureWithCommandsIsNotALog(unittest.TestCase):
    """16K 에서 행 단위로 그대로 둘지는 절 전체가 로그인지로 본다."""

    def test_a_procedure_with_fenced_commands_is_translated(self):
        from vcenter_mcp.kb import is_mostly_literal
        text = ("SSH into the appliance with root privileges.\n\n"
                "Navigate to the /storage/log directory:\n\n```\ncd /storage/log\n```\n\n"
                "- Run the following command to identify the largest files:\n\n"
                "```\nfind . -type f -print0 | xargs -0 du -h | sort -rh | head\n```\n\n"
                "- This command will display the 10 largest files.\n"
                "- Delete or archive the files that are no longer needed.\n"
                "- Restart the service once the space is reclaimed.\n")
        self.assertFalse(is_mostly_literal(text))

    def test_a_single_paragraph_of_paths_is_a_log(self):
        from vcenter_mcp.kb import is_mostly_literal
        text = ("Consolidation failed: copying disks from "
                "'/vmfs/volumes/###-###/vm/vm_5-000001.vmdk' to "
                "'/vmfs/volumes/###-###/vm/vm_5.vmdk'.")
        self.assertTrue(is_mostly_literal(text))

    def test_a_listing_is_a_log(self):
        from vcenter_mcp.kb import is_mostly_literal
        text = "\n".join(f"2026-10-06T03:5{n}:00 cpu{n}: WARNING kernel: sector {n}" for n in range(6))
        self.assertTrue(is_mostly_literal(text))


class TestListingsStayListings(unittest.TestCase):
    """<pre> 블록과 <code> 한 줄짜리 문단은 코드 블록으로, 한 줄씩 (2026-10-06)."""

    HTML = ("<html><body><h1>KB 313077 log full</h1><h2>Resolution</h2>"
            "<ol><li>Run the following command to identify the largest files:<br><br>"
            "<pre class=\"language-markup\"><code>find . -type f -print0 | xargs -0 du -h | sort -rh | head -n 10 </code></pre>"
            "<p>This command will display the 10 largest files in the directory. Example output:<br><br></p>"
            "<pre><code>   3.7G    ./vmware/wcp/stdstream.log-2.stderr\n"
            "   2.5G    ./vmware/wcp/stdstream.log-1.stderr\n"
            "   266M    ./vmware/wcp/stdstream.log.stderr</code></pre></li>"
            "<li>Analyze the output to identify large files.</li></ol>"
            "<p><br>4. Verify valid format of certificate store<br>&nbsp;&nbsp;&nbsp; "
            "<code># openssl verify -CAfile /etc/vmware/ssl/castore.pem -verbose /etc/vmware/ssl/castore.pem</code><br><br>"
            "5. Backup the certificate store<br>&nbsp;&nbsp;&nbsp; "
            "<code># cp -p /etc/vmware/ssl/castore.pem /etc/vmware/ssl/castore.pem.bak</code></p>"
            "<p style=\"padding-left: 80px;\"><code>-----BEGIN CERTIFICATE-----</code></p>"
            "<p style=\"padding-left: 80px;\"><code>&lt;alphanumeric certificate characters&gt; &lt;----- Certificate</code></p>"
            "<p style=\"padding-left: 80px;\"><code>-----END CERTIFICATE-----</code></p>"
            "</body></html>")

    def _shaped(self):
        from vcenter_mcp.kb import _extract_text, shape_excerpt
        _, text = _extract_text("kb-313077.html", self.HTML.encode("utf-8"))
        body = dict(KnowledgeBase._split_sections(text))["Resolution"]
        return shape_excerpt(body, prose=True)

    def test_a_pre_listing_keeps_one_line_per_file(self):
        out = self._shaped()
        self.assertIn("```\n3.7G ./vmware/wcp/stdstream.log-2.stderr\n"
                      "2.5M".replace("2.5M", "2.5G ./vmware/wcp/stdstream.log-1.stderr\n"), out)
        self.assertNotIn("stderr 2.5G", out)          # not joined into one line

    def test_the_sentence_after_a_listing_is_not_glued_to_it(self):
        out = self._shaped()
        self.assertIn("head -n 10\n```", out)
        self.assertIn("This command will display", out)
        self.assertNotIn("head -n 10 This command", out)

    def test_a_command_under_a_step_gets_its_own_fence(self):
        out = self._shaped()
        self.assertIn("4. Verify valid format of certificate store\n\n```\n# openssl verify", out)
        # "# cp" is one command, not a bare "#" and then "cp".
        self.assertIn("```\n# cp -p /etc/vmware/ssl/castore.pem", out)
        self.assertNotIn("\n#\ncp", out)

    def test_code_paragraphs_keep_their_angle_brackets(self):
        out = self._shaped()
        self.assertIn("-----BEGIN CERTIFICATE-----\n<alphanumeric certificate characters> <----- Certificate\n-----END CERTIFICATE-----", out)

    def test_listings_survive_the_full_load_with_links_around(self):
        # The code-line mark must not be one of the link marks: _resolve_links
        # strips leftover link marks and took the listing marks with them,
        # so the server showed bullets where the direct test showed a fence.
        import tarfile, io, tempfile
        from vcenter_mcp.kb import KnowledgeBase, CODE_LINE
        html = self.HTML.replace(
            "<h2>Resolution</h2>",
            "<h2>Resolution</h2><p>See <a href=\"/external/article/318352\">"
            "No space left on device</a> first.</p>")
        directory = tempfile.mkdtemp()
        path = os.path.join(directory, "kb.tar")
        with tarfile.open(path, "w") as archive:
            data = html.encode("utf-8")
            info = tarfile.TarInfo("kb-313077.html"); info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        kb = KnowledgeBase(source=directory).load()
        body = next(s.text for s in kb.sections if s.heading == "Resolution")
        self.assertIn(CODE_LINE + "3.7G", body)
        self.assertNotIn("\x02", body)
