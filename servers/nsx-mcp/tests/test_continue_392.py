"""#392: "계속" inside a symptom sentence is not "show me the rest" (shape.asks_for_rest).

"BGP 세션이 계속 flap 해" is 16 characters, so the old "contains 계속 and is short" test
continued the previous answer. Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_continue_392
"""
import unittest

from nsx_mcp import kb, shape


class TestContinueWord(unittest.TestCase):
    def test_a_symptom_sentence_is_a_new_question(self):
        for q in ["BGP 세션이 계속 flap 해", "NSX password expired 경고가 계속 떠", "Edge 가 계속 재시작돼"]:
            self.assertFalse(shape.asks_for_rest(q), q)
            self.assertFalse(kb.asks_for_more(q), q)          # the twin kb.py carries the same pattern (A on #400)

    def test_a_bare_continuation_still_continues(self):
        for q in ["계속", "계속 보여줘", "계속해서 보여줘", "나머지 보여줘", "show the rest",
                  "계속해줘", "계속 해줘", "계속 진행해줘", "이어서 해줘", "계속 부탁해", "네 계속", "그럼 계속"]:
            self.assertTrue(shape.asks_for_rest(q), q)
        for q in ["계속해줘", "네 계속", "이어서 해줘", "계속 이어서 보여줘"]:
            self.assertTrue(kb.asks_for_more(q), q)


if __name__ == "__main__":
    unittest.main()
