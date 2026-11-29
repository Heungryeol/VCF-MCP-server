"""157 QA on #19 (2026-10-22, KB 326186 "vCenter SSO 계정이 잠겼어 해결 방법"):

1. A section offered next is a request ("KB n Cause 보여줘"), not a bare name.
2. With no `related`, the note says every `next` goes under "이어서 물어볼 만한 것:"
   (Gemma had put them under "관련:").
3. "나머지 보여줘" asked again is still offered while the document goes on
   (page 2 said more=yes and offered no way on).
4. Cloudflare-hidden addresses ("[email protected]") in saved pages are decoded.
5. A short page reads on into the part of the article before the answer
   (page 2 was one line of Additional Information, Issue + Cause waited for a page 3).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_157_1022
"""
from __future__ import annotations

import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                         # noqa: E402
from test_kb_summary_link import _one_article, _walk       # noqa: E402
from vcenter_mcp import kb as kbmod                        # noqa: E402
from vcenter_mcp.kb import KnowledgeBase                   # noqa: E402
from vcenter_mcp.tools import fold_related, fold_source_url, note_doc_continues   # noqa: E402

ADMIN = "administrator@vsphere.local"


def _cf(address: str, key: int = 0xCE) -> str:
    return bytes([key] + [ord(c) ^ key for c in address]).hex()


HIDDEN = (f'<a href="/cdn-cgi/l/email-protection" class="__cf_email__" '
          f'data-cfemail="{_cf(ADMIN)}">[email&#160;protected]</a>')

ARTICLE = ("<html><head><title>Resetting the vCenter SSO password</title></head><body>"
           "<h2>Issue/Introduction</h2><p>This article outlines how to reset a locked SSO password "
           f"( {HIDDEN} ).</p><p>Login to vSphere Client fails with: User account is locked.</p>"
           f"<h2>Cause</h2><p>The {HIDDEN} account is locked after three failed login attempts.</p>"
           "<h2>Resolution</h2>"
           + "".join(f"<p>{n}. Step {n}: run the vdcadmintool option and confirm the account is unlocked "
                     "before you log in to the vSphere Client again with the new password.</p>"
                     for n in range(1, 31))
           + "<h2>Additional Information</h2><p>In an Enhanced Linked Mode setup the password is "
             "changed on a single vCenter Server and replicates.</p></body></html>")


QUESTION = "vCenter SSO 계정이 잠겼어 해결 방법"


class TestCloudflareAddress(unittest.TestCase):

    def test_hidden_address_is_decoded(self):
        _title, text = kbmod._strip_html(f"<p>Log in as {HIDDEN} now.</p>")
        self.assertIn(f"Log in as {ADMIN} now.", " ".join(text.split()))
        self.assertNotIn("protected", text)

    def test_a_broken_attribute_is_left_alone(self):
        _title, text = kbmod._strip_html(
            '<p><a class="__cf_email__" data-cfemail="zz12">[email&#160;protected]</a></p>')
        self.assertIn("protected", text)


class TestPages(unittest.TestCase):

    def setUp(self):
        self.dir = _one_article("kb-326186.html", ARTICLE)
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_section_offers_are_requests(self):
        self.kb.translate_cap = 2400
        self.kb.suggest = True
        out = self.kb.answer(QUESTION, max_chars=2400, lean=True)
        offers = [n for n in out.get("next") or [] if n.startswith("KB 326186 ")]
        self.assertTrue(offers, out.get("next"))
        for offer in offers:
            self.assertTrue(offer.endswith(" 보여줘"), offer)

    def test_the_part_before_the_answer_joins_a_short_page(self):
        last, pages = _walk(self.kb, QUESTION, 2400)
        text = "\n".join(pages)
        self.assertIn("Enhanced Linked Mode", text)
        self.assertIn("three failed login attempts", text)
        self.assertIn(ADMIN, text)
        self.assertEqual(text.count("Step 30:"), 1)
        # The page with the one-line Additional Information carries Issue and Cause too.
        tail = [p for p in pages if "Enhanced Linked Mode" in p][0]
        self.assertIn("This article outlines", tail)
        self.assertIn("three failed login attempts", tail)
        self.assertIs(tail, pages[-1])
        self.assertEqual(last.get("more"), "no")


class TestNextAndNote(unittest.TestCase):

    def test_continue_offer_stays_while_the_document_goes_on(self):
        svc = demo_dryrun.build(2800)
        result = {"ok": True, "status": 200, "source": "kb", "more": "yes",
                  "headline": "KB 326186 · Additional Information (이어서)",
                  "data": [{"excerpt": "x"}], "next": ["나머지 보여줘", "KB 326186 요약해줘"]}
        svc._at_least_two(result, "나머지 보여줘")
        self.assertEqual(result["next"][0], "나머지 보여줘")
        done = dict(result, more="no", next=["나머지 보여줘", "KB 326186 요약해줘"])
        svc._at_least_two(done, "나머지 보여줘")
        self.assertNotIn("나머지 보여줘", done.get("next") or [])

    def test_related_become_offers(self):
        # 157 (2026-10-22): no "관련:" rule any more -- related pages are offers.
        result = {"source": "kb", "data": [{"excerpt": "x"}], "note": "Docs.",
                  "next": ["나머지 보여줘", "KB 326186 요약해줘"],
                  "related": ["KB 390983 · Resolution", "VCF 9.1 문서 p.7084 · Monitor Datastore Capacity"]}
        fold_related(result, "vCenter SSO 계정이 잠겼어 해결 방법", 2400)
        self.assertNotIn("related", result)
        # a numbered manual page is offered by its title and number: "<쪽> 요약해줘" summarizes the document it sits in (#482)
        self.assertEqual(result["next"], ["나머지 보여줘", "KB 326186 요약해줘", "KB 390983 요약해줘",
                                          "Monitor Datastore Capacity (p.7084) 보여줘"])
        same = {"next": ["KB 390983 요약해줘"], "related": ["KB 390983 · Resolution"]}
        fold_related(same, "해결 방법", 2400)
        self.assertEqual(same["next"], ["KB 390983 요약해줘"])            # once
        tight = {"next": ["나머지 보여줘"], "related": ["KB 390983 · Resolution"], "data": "x" * 960}
        fold_related(tight, "해결 방법", 1000)
        self.assertEqual(tight["next"], ["나머지 보여줘"])                # no room
        self.assertNotIn("related", tight)


class TestLinkInHeadline(unittest.TestCase):
    """157 (2026-10-22): told to append `source_url`, Gemma left the first
    answer's headline bare; the link now rides in the headline itself."""

    def test_fold(self):
        url = "https://knowledge.broadcom.com/external/article/326186"
        result = {"headline": "KB 326186 · Resolution", "source_url": url,
                  "note": "Docs. `source_url`: append it to the headline line as ' · <url>'. More."}
        fold_source_url(result)
        self.assertEqual(result["headline"], f"KB 326186 · Resolution · {url}")
        self.assertNotIn("source_url", result)
        self.assertEqual(result["note"], "Docs. More.")
        fold_source_url(result)                                   # twice is once
        self.assertEqual(result["headline"].count(url), 1)
        plain = {"headline": "목록입니다."}
        fold_source_url(plain)
        self.assertEqual(plain, {"headline": "목록입니다."})


class TestMatchLineLeadsTheSummary(unittest.TestCase):
    """157 (2026-10-22): with summary lines Gemma dropped the passage's first
    line, the 근거 일치도 line; it now leads the summary."""

    def setUp(self):
        self.dir = _one_article("kb-326186.html", ARTICLE)
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()
        self.kb.translate_cap = 2400
        self.kb.match_label = True

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_match_line_first_in_summary(self):
        out = self.kb.answer(QUESTION, max_chars=2400, lean=True)
        self.assertTrue(out["summary"].startswith("**근거 일치도: "), out["summary"][:60])
        self.assertNotIn("근거 일치도", out["data"][0]["excerpt"])
        self.assertIn("after the headline line put a blank line", out["note"])


class TestEveryPassageTitled(unittest.TestCase):
    """157 (2026-10-22): on a page of several passages Gemma dropped the
    untitled first one and left the rest in English."""

    def setUp(self):
        self.dir = _one_article("kb-326186.html", ARTICLE)
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_titles_and_note(self):
        last, _pages = _walk(self.kb, QUESTION, 2400)
        rows = last["data"]
        self.assertGreater(len(rows), 1)
        self.assertTrue(all(r.get("title") for r in rows), rows)
        self.assertEqual([r.get("title") for r in rows][-3:], ["Additional Information", "Issue/Introduction", "Cause"])
        self.assertFalse(any("ref" in r for r in rows))
        self.assertIn(f"print all {len(rows)}, in order", last["note"])
        self.assertIn("`title` in bold", last["note"])


class TestLastPageEndLine(unittest.TestCase):
    """157 (2026-10-22): the last "나머지" page lost "문서의 끝입니다."."""

    def test_end_line_in_note(self):
        result = {"source": "kb", "data": [{"title": "Cause", "excerpt": "x"}], "note": "Docs.",
                  "headline": "KB 326186 · Resolution (이어서)", "more": "no", "next": ["KB 326186 요약해줘"]}
        note_doc_continues(result, 2400)
        self.assertIn("문서의 끝입니다.", result["note"])
        first = dict(result, note="Docs.", headline="KB 326186 · Resolution")    # an opening page: no
        note_doc_continues(first, 2400)
        self.assertEqual(first["note"], "Docs.")


if __name__ == "__main__":
    unittest.main()
