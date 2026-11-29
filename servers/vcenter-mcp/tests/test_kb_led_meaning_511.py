"""Issue #511 (B, 11-11; 159 11-12): "Arista 7050 상태 LED 의미" opened the wrong page of the right appendix.

The meanings are Table A-1 Switch Indicators LED States (Front) on p.29 A.1 Front Indicators (System Status LED: blinking
green = powering up, green = normal, blue = locator, amber = two or more fans failed). The screen showed p.37 Appendix C,
the front panel drawn as labels and port numbers; main showed p.30 on its DC power supply table (rear).

  - kb.asks_led_meaning_511: an LED or indicator word with a meaning or state word (의미 · 뜻 · 색 · 상태 · 깜빡 · amber …).
  - search(): such a sentence searches state/status too -- what an LED means is its states ("LED 뜻" had neither word
    and the labelled drawing won).
  - _answer's fit(): the section shown has an "LED State(s)" table and is on the side asked -- the front unless the
    rear (뒷면 · 후면 · rear · PSU · 팬 모듈) is named. The p.30 sections are headed "A.2 Rear Status Indicators" and that
    heading's "Status" outweighed p.29.
  - KB_TERMS: 앞면 -> front, 뒷면 -> rear (전면 · 후면 already were).
  - _misses_subject: a hardware manual the sentence names says its own name words on every page. "Arista 7050 상태
    표시등 의미" withheld p.29, whose table never repeats "Arista".

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_led_meaning_511
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp.kb import KnowledgeBase, asks_led_meaning_511, expand_kb_terms, led_side_511   # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
KBDIR = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "vcenter"))
HAS_BUNDLE = os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR))
FRONT = "p.29 · A.1 Front Indicators"
REAR = "p.30 · A.2 Rear Status Indicators"


class TestTheSentence(unittest.TestCase):

    def test_what_an_led_means(self):
        for q in ("Arista 7050 상태 LED 의미", "Arista 7050 LED 뜻", "Arista 7050 상태 표시등 의미", "LED 가 주황색이면 무슨 뜻이야?",
                  "SR650 V4 시스템 오류 LED 의미", "status LED meaning", "포트 LED 노란색 깜빡임"):
            with self.subTest(q=q):
                self.assertTrue(asks_led_meaning_511(q))

    def test_not_an_led_meaning(self):
        for q in ("Arista 7050 LED", "Arista 7050 앞면 포트", "vSAN 상태", "LED 교체 방법", "VM 상태 의미", "ledger 뜻"):
            with self.subTest(q=q):
                self.assertFalse(asks_led_meaning_511(q))

    def test_the_side(self):
        self.assertEqual(led_side_511("Arista 7050 상태 LED 의미"), "front")
        self.assertEqual(led_side_511("Arista 7050 앞면 LED 의미"), "front")
        for q in ("Arista 7050 뒷면 LED 의미", "후면 LED 뜻", "rear LED meaning", "전원 공급 장치 LED 의미", "팬 모듈 LED 빨간색"):
            with self.subTest(q=q):
                self.assertEqual(led_side_511(q), "rear")

    def test_everyday_side_words(self):
        self.assertIn("front", expand_kb_terms("앞면 LED"))
        self.assertIn("rear", expand_kb_terms("뒷면 LED"))


@unittest.skipUnless(HAS_BUNDLE, "KB bundle not in the checkout")
class TestOnTheBundle(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.kb = KnowledgeBase(KBDIR, translate="kb").load()
        if not cls.kb.has("arista7050-appendix-a-status-indicators"):
            raise unittest.SkipTest("no Arista 7050 manual in this bundle")

    def head(self, q):
        return str((self.kb.answer(q, limit=1, max_chars=2400, lean=True) or {}).get("headline", ""))

    def test_the_issue_sentence_and_its_neighbours_open_the_front_table(self):
        for q in ("Arista 7050 상태 LED 의미", "Arista 7050 LED 뜻", "Arista 7050 앞면 LED 의미", "Arista 7050 상태 표시등 의미",
                  "Arista 7050 status LED meaning"):
            with self.subTest(q=q):
                self.assertIn(FRONT, self.head(q))

    def test_the_meanings_are_on_the_page(self):
        out = self.kb.answer("Arista 7050 상태 LED 의미", limit=1, max_chars=2400, lean=True)
        text = " ".join(row.get("excerpt", "") for row in out["data"])
        for said in ("System is powering up", "The locater function is active", "graceful shutdown"):
            self.assertIn(said, text)

    def test_the_rear_when_asked(self):
        self.assertIn(REAR, self.head("Arista 7050 뒷면 LED 의미"))

    def test_the_server_manual_too(self):
        self.assertIn("p.35 · Buttons and LEDs on the front view", self.head("SR650 V4 앞면 LED 의미"))
        self.assertIn("p.39 · LEDs on the rear view", self.head("SR650 V4 뒷면 LED 의미"))
        # A page already right stays (2026-10-19: this sentence opened the Arista switch's front indicators).
        self.assertIn("p.430 · Front-operator-panel LEDs and buttons", self.head("SR650 전면 패널 LED 가 주황색으로 깜박이면"))


if __name__ == "__main__":
    unittest.main()
