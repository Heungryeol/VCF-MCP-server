"""Issue #434 (159 journal, 2026-11-10): "vmware vAPI Endpoint service 상태 경보는 무슨뜻이야?" came back as the model's
own paragraph plus Operations' CRITICAL alert table (five alerts, none about vAPI); the follow-up "관련 kb 찾아줘" then
opened KB 316579, the IPMI "status alarm" article.

Two things in the server:
  1. wants_kb said no. The "상태" in the alert's own name is a live word (rung 9) and beat "무슨 뜻" (rung 12); then the
     roadmap's alerts topic sent the sentence to ops_query. alert_symptom (rung 5', also the gateway's test) now takes an
     alert word + "무슨 뜻 / 의미가 뭐" with no record word and no object of this environment named.
  2. Once a document question, "상태 경보" expanded to "status alarm" and picked the article titled that way over the
     service's own articles. The alert and state words are the wrapper of a meaning ask; they no longer expand.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_alert_meaning_434
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import KnowledgeBase, alert_symptom, expand_kb_terms, wants_kb   # noqa: E402

THE_SCREEN = "vmware vAPI Endpoint service 상태 경보는 무슨뜻이야?"


class TestWhatAnAlertMeansIsADocumentQuestion(unittest.TestCase):

    def test_the_sentence_from_the_screen_and_its_shapes(self):
        for q in (THE_SCREEN,
                  "vmware vAPI Endpoint service 상태 경보는 무슨 뜻이야?",
                  "vAPI Endpoint 상태 알람 의미가 뭐야",
                  "vAPI Endpoint 서비스 상태 알람 무슨 의미야"):
            with self.subTest(q=q):
                self.assertTrue(alert_symptom(q), q)
                self.assertTrue(wants_kb(q), q)

    def test_a_record_a_moment_or_an_object_of_this_environment_stays_live(self):
        for q in ("esx08 상태 경보는 무슨 뜻이야",                # this host's alert: Operations'
                  "지금 떠 있는 상태 경보 무슨 뜻이야",             # a moment
                  "상태 경보 몇 건이야",                           # a count
                  "vSAN 상태 알림 목록 보여줘",                     # a list
                  "vCenter 상태 알람 보여줘",                       # the live alarm table
                  "vmware vAPI Endpoint service 상태 경보 알려줘"):  # no meaning ask
            with self.subTest(q=q):
                self.assertFalse(alert_symptom(q), q)
                self.assertFalse(wants_kb(q), q)

    def test_the_alarm_name_told_as_a_symptom_is_unchanged(self):
        self.assertTrue(alert_symptom("TRUSTED_ROOTS 인증서 만료 alarm 이 떠"))
        self.assertFalse(alert_symptom("TRUSTED_ROOTS 알람 지금 떠 있어?"))


class TestTheWrapperWordsDoNotPickTheArticle(unittest.TestCase):

    def test_status_and_alarm_do_not_expand_in_a_meaning_ask(self):
        self.assertNotIn("alarm", expand_kb_terms(THE_SCREEN))
        # Everywhere else they do, as before -- the same words without the meaning ask.
        self.assertIn("alarm", expand_kb_terms("vmware vAPI Endpoint service 상태 경보 알려줘"))
        self.assertIn("alarm", expand_kb_terms("vCenter 알람 인증서 문제"))
        self.assertIn("alarm", expand_kb_terms("TRUSTED_ROOTS 알람이 떠"))

    def test_the_service_articles_win_over_the_article_titled_status_alarm(self):
        directory = tempfile.mkdtemp()
        try:
            ipmi = ("# Host IPMI system event log status alarm in vSphere Client\n"
                    "## Resolution\n"
                    + " ".join("To resolve this issue, clear the IPMI System Event Log and reset the sensors "
                              "when the status alarm is triggered on the host." for _ in range(8)) + "\n").encode()
            vapi = ("# vCenter vapi-endpoint service will not start\n"
                    "## Resolution\n"
                    + " ".join("Restart the vapi-endpoint service after the SSO admin exception, then check that the "
                              "vAPI Endpoint service reports healthy." for _ in range(8)) + "\n").encode()
            with tarfile.open(os.path.join(directory, "kb.tar"), "w") as archive:
                for name, blob in (("kb-316579.md", ipmi), ("kb-345403.md", vapi)):
                    info = tarfile.TarInfo(name)
                    info.size = len(blob)
                    archive.addfile(info, io.BytesIO(blob))
            kb = KnowledgeBase(source=directory, min_score=0.5).load()
            out = kb.answer(THE_SCREEN, max_chars=2400, lean=True)
            self.assertTrue(str(out.get("headline", "")).startswith("KB 345403"), out.get("headline"))
        finally:
            shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
