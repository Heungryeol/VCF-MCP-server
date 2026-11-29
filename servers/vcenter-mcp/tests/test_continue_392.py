"""#392: "계속" inside a symptom sentence is not "continue the last answer".

159 2026-11-09: "BGP 세션이 계속 flap 해" was read as "read on" and served the previous
question's KB page ("KB 379112 · Resolution (이어서)"). The word counts only when it is the
whole sentence (with a verb or a count at most).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_continue_392
"""
import unittest

from vcenter_mcp import kb, turn_memory


SYMPTOMS = [
    "BGP 세션이 계속 flap 해",
    "Operations 에 NSX password expired 경고가 계속 떠",
    "ESXi 호스트가 계속 재부팅돼",
    "VM 이 계속 느려지는데 왜 그래",
    "이어서 하던 vMotion 이 실패해",
]
CONTINUES = ["계속", "계속 보여줘", "계속해서 보여줘", "이어서", "이어서 15개 보여줘", "계속 알려주세요.", "계속 좀 보여줄래",
             # A's review of #400: the first regex took only 보여/알려/… after 해, so the commonest Korean "go on"
             # ("계속해줘") and a leading 네/응/그럼 became new questions.
             "계속해줘", "계속 해줘", "계속해 주세요", "계속 진행해줘", "이어서 해줘", "계속 부탁해", "계속해봐",
             "계속 이어서 보여줘", "네 계속", "응 계속 보여줘", "그럼 계속"]


class TestSymptomSentencesAreNewQuestions(unittest.TestCase):
    def test_a_symptom_with_the_word_is_not_a_list_continuation(self):
        for q in SYMPTOMS:
            self.assertFalse(turn_memory.asks_for_rest(q), q)

    def test_a_symptom_with_the_word_does_not_read_on_in_a_document(self):
        for q in SYMPTOMS:
            self.assertFalse(kb.asks_for_more(q), q)

    def test_a_bare_continuation_still_continues(self):
        for q in CONTINUES:
            self.assertTrue(turn_memory.asks_for_rest(q), q)
            self.assertTrue(kb.asks_for_more(q), q)

    def test_the_other_paging_words_are_unchanged(self):
        self.assertTrue(turn_memory.asks_for_rest("나머지 보여줘"))
        self.assertTrue(turn_memory.asks_for_rest("그 다음 20개"))
        self.assertTrue(kb.asks_for_more("더 자세히 알려줘"))


if __name__ == "__main__":
    unittest.main()
