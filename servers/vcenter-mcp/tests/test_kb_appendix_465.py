"""#465: an answer does not open on the closing list of related articles.

KB 314365 has no Resolution heading, and its "Additional Information" lists the titles of the articles about the
same thing -- every one of them carries "file lock". "VM 파일 잠금 걸린 호스트 찾는 방법" opened there, on a line of titles.
The article's best other section leads instead. An article with a Resolution of its own is left to the code that
already sends the answer there, and an "Additional Information" that is itself steps stays as it was.
"""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import KnowledgeBase    # noqa: E402

_SENTENCE = "VM file lock host find"
_ISSUE = ("<p>Powering on the virtual machine fails because another host holds a lock. The machine cannot start "
          "and nobody knows which one it is. Check the power state of the machine before anything else.</p>")
_QUIET = ("<p>Powering on the virtual machine stays at ninety five percent and the task never ends. The machine "
          "cannot start and the console shows nothing. Check the power state of the machine first.</p>")
_CAUSE = ("<p>A powered-on virtual machine holds a lock on every file it uses. The file lock stays when the host "
          "that owns it stops responding, so another host cannot open the file.</p>")
_TITLES = ("<p>Failed to power on virtual machine file lock error. Virtual machine file lock after host crash. "
           "Host file lock on a datastore file. Find the file lock owner host.</p>")
_STEPS = ("<ol><li>Find the host: log in to the VM host with SSH and run the file lock tool on the VM file.</li>"
          "<li>Read the host that owns the file lock from the output of the file lock tool.</li>"
          "<li>Release the file lock on that host.</li></ol>")


def _kb(sections, directory):
    body = "".join(f"<h2>{head}</h2>{text}" for head, text in sections)
    html = (f"<html><head><title>Investigating virtual machine file locks</title></head><body>{body}</body></html>"
            ).encode()
    with tarfile.open(os.path.join(directory, "kb-public.tar"), "w") as tar:
        info = tarfile.TarInfo("kb-314365.html")
        info.size = len(html)
        tar.addfile(info, io.BytesIO(html))
    return KnowledgeBase(source=directory, min_score=0.5).load()


class TestAppendix(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _headline(self, sections):
        kb = _kb(sections, self.dir)
        return kb.answer(_SENTENCE, limit=1, max_chars=2800, lean=True)["headline"]

    def test_the_list_of_titles_does_not_lead(self):
        headline = self._headline([("Issue/Introduction", _ISSUE), ("Cause", _CAUSE),
                                   ("Additional Information", _TITLES)])
        self.assertIn("KB 314365", headline)
        self.assertNotIn("Additional Information", headline)

    def test_an_article_with_a_resolution_is_left_alone(self):
        headline = self._headline([("Issue/Introduction", _ISSUE), ("Resolution", _STEPS),
                                   ("Additional Information", _TITLES)])
        self.assertIn("Resolution", headline)

    def test_steps_under_that_heading_stay(self):
        headline = self._headline([("Issue/Introduction", _QUIET), ("Additional Information", _STEPS)])
        self.assertIn("Additional Information", headline)


if __name__ == "__main__":
    unittest.main()
