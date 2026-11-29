"""dev-A, 2026-11-15: KB 345792 answered with "admin> get core-dumpsDirectory:
/var/log/core####### May 18 2023 ..." on one line. The page marks the line ends
of a listing with <br>; the converter dropped them with the other tags."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from vcenter_mcp.kb import (CODE_LINE, INDEX_FORMAT, NOTE_LEAN, NOTE_LEAN_LITERAL, NOTE_LEAN_MIXED,   # noqa: E402
                       _strip_html)

PRE_BR = ("<html><head><title>Core dump alarm</title></head><body><h1>Resolution</h1>"
          "<p>Delete the files one by one.</p>"
          "<pre>admin&gt; get core-dumps<br>Directory: /var/log/core<br>"
          "20762624 May 18 2023 11:44:13 UTC core.nginx.1559278043.gz<br>"
          "admin&gt; del core-dump /var/log/core/core.nginx.1559278043.gz</pre>"
          "<p>Then check the node.</p></body></html>")


def _code_lines(text: str) -> list:
    return [line[len(CODE_LINE):] for line in text.split("\n") if line.startswith(CODE_LINE)]


class TestBreakInAListing(unittest.TestCase):

    def test_each_br_ends_a_line(self):
        _, text = _strip_html(PRE_BR)
        self.assertEqual(_code_lines(text), [
            "admin> get core-dumps",
            "Directory: /var/log/core",
            "20762624 May 18 2023 11:44:13 UTC core.nginx.1559278043.gz",
            "admin> del core-dump /var/log/core/core.nginx.1559278043.gz",
        ])

    def test_br_with_attributes_or_slash_counts_too(self):
        page = PRE_BR.replace("<br>", '<br class="x"/>', 1).replace("<br>", "<BR />")
        _, text = _strip_html(page)
        self.assertEqual(len(_code_lines(text)), 4)

    def test_newlines_alone_still_work(self):
        page = PRE_BR.replace("<br>", "\n")
        self.assertEqual(_code_lines(_strip_html(page)[1]), _code_lines(_strip_html(PRE_BR)[1]))

    def test_br_and_newline_together_make_no_blank_line(self):
        page = PRE_BR.replace("<br>", "<br>\n")
        self.assertEqual(len(_code_lines(_strip_html(page)[1])), 4)

    def test_a_code_paragraph_with_br_is_lines_too(self):
        page = ("<html><head><title>t</title></head><body><h1>Resolution</h1>"
                "<p><code>esxcli system syslog config get<br>esxcli system syslog reload</code></p>"
                "</body></html>")
        self.assertEqual(_code_lines(_strip_html(page)[1]),
                         ["esxcli system syslog config get", "esxcli system syslog reload"])

    def test_prose_br_is_unchanged(self):
        page = ("<html><head><title>t</title></head><body><h1>Resolution</h1>"
                "<p>First line<br>second line</p></body></html>")
        text = _strip_html(page)[1]
        self.assertEqual(_code_lines(text), [])
        self.assertIn("First line", text)
        self.assertIn("second line", text)

    def test_the_index_is_rebuilt(self):
        self.assertGreaterEqual(INDEX_FORMAT, 16)           # text laid out (or tokenized, #825) by the old build is not restored


class TestNoSummaryAfterAPastedAnswer(unittest.TestCase):
    """159, 2026-11-15: the model pasted KB 345792 translated and then added a "요약:"
    paragraph; the note said "add nothing" and the model read it as "add nothing to the
    translation"."""

    def test_the_notes_that_translate_forbid_a_summary(self):
        for note in (NOTE_LEAN, NOTE_LEAN_LITERAL, NOTE_LEAN_MIXED):
            self.assertIn("no 요약", note)

    def test_the_short_note_stays_short(self):
        self.assertLessEqual(len(NOTE_LEAN), 100, NOTE_LEAN)


if __name__ == "__main__":
    unittest.main()
