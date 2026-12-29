"""suggest._core keeps its answers and stops being quadratic over whitespace runs (#1004 QA round 4).

A request with a 1,600-space run took minutes: `_core` runs trailing `\\s*...$` patterns over the raw text, once per
chip candidate (~150), and each is quadratic over the run.
"""
import random
import time
import unittest

from product_mcp import suggest


def _old_core(text):
    # The function as it was, to show the squeeze changes no answer.
    import re
    ko = re.sub(r"\s*\([^)]*\)\s*$", "", text or "").lower()
    ko = re.sub(r"(?:은|는|이|가)?\s*\??\s*$|알려\s*줘|보여\s*줘", "", ko)
    return re.sub(r"[\s?.!]", "", ko)


class TestCoreSqueezesWhitespace(unittest.TestCase):
    def test_a_long_whitespace_run_is_answered_in_well_under_a_second(self):
        t0 = time.monotonic()
        for q in ("어제 esx08 끊김 원인" + " " * 1600 + "x", "호스트" + " " * 1600 + "끊김" + " " * 1600 + "상태",
                  "알림 (alerts)" + "\t \n" * 800 + "?"):
            for _ in range(150):
                suggest._core(q)
        self.assertLess(time.monotonic() - t0, 1.0)

    def test_the_answers_are_those_of_the_old_function(self):
        fixed = ["esx08 CPU 사용률은?", "알림 보여줘 (show alerts)", "  남은 용량   알려 줘 ?", "VM 목록이", "",
                 "vSAN 상태 (vSAN health)  ", "데이터스토어\t용량\n보여  줘", "Rightsizing 대상은 ?!", "a (b) (c)"]
        rnd = random.Random(1004)
        parts = ["esx08", "CPU", "은", "는", "이", "가", "?", "!", ".", "(x)", "알려줘", "보여 줘", " ", "  ", "\t", "\n",
                 "용량", "(alerts)", ")", "("]
        fixed += ["".join(rnd.choice(parts) for _ in range(rnd.randint(1, 12))) for _ in range(500)]
        for q in fixed:
            self.assertEqual(suggest._core(q), _old_core(q), repr(q))


if __name__ == "__main__":
    unittest.main()
