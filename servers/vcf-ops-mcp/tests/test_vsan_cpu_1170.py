"""#1170 Q-4: "vSAN CPU 사용률" was the vSAN capacity table with no word on CPU -- its disk usage read as the CPU's."""
import unittest

import test_sweep_1106 as T


def first(question):
    return T.ask(question)["reply"].splitlines()[0]


class TestAResourceTheVsanTableDoesNotHold(unittest.TestCase):
    def test_it_is_said_on_the_first_line(self):
        for q, said in (("vSAN CPU 사용률", "CPU"), ("vSAN 클러스터 메모리 사용률", "메모리"), ("vSAN 네트워크 사용량", "네트워크"),
                        ("vSAN CPU 랑 메모리 사용률", "CPU·메모리"), ("vSAN cpu usage", "CPU")):
            self.assertIn(f" {said} 값은 이 답에 없습니다(not in this answer)", first(q), q)
        self.assertIn('"호스트별 CPU 사용률"', first("vSAN CPU 사용률"))

    def test_the_question_it_points_to_is_answered(self):
        self.assertIn("CPU 사용률", first("호스트별 CPU 사용률"))
        self.assertIn("메모리 사용률", first("호스트별 메모리 사용률"))

    def test_nothing_is_said_when_no_such_resource_was_asked(self):
        for q in ("vSAN 사용률", "vSAN 상태", "vSAN resync 얼마나 남았어?", "vSAN CPU 말고 디스크 사용률", "vSAN CPU 사용률은 빼고 용량 사용률만"):
            self.assertNotIn("이 답에 없습니다", first(q), q)


if __name__ == "__main__":
    unittest.main()
