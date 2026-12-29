"""자원 이름만 말한 한 대상의 시계열: "esx08 CPU 지난 7일"·name=esx08 + "CPU 추이" 가 no_match 였고 "esx08 디스크 추이" 는 CPU 사용률이 답이었다.
One object's series that names the resource only: no_match, or, for "esx08 디스크 추이", CPU usage."""
import datetime
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp.tools import ToolService                                                      # noqa: E402
import test_whole_period_1223 as W                                                             # noqa: E402

READ = ToolService.__new__(ToolService)._bare_metric_named
WORDS = {"CPU": "CPU 사용률", "cpu": "CPU 사용률", "씨피유": "CPU 사용률", "프로세서": "CPU 사용률", "memory": "메모리 사용률", "램": "메모리 사용률",
         "디스크": "디스크 사용량", "disk": "디스크 사용량", "네트워크": "네트워크 사용량", "network": "네트워크 사용량"}
SHAPES = (("esx08 {} 지난 7일", ""), ("esx08 {} 전체 기간", ""), ("{} 추이", "esx08"), ("ks-mgmt-cl01 {} 전체 기간 추이", ""), ("{} 보여줘", "esx08"),
          ("esx08 {} 어제 오후 최대", ""), ("esx08 {}의 9월 21일 평균은?", ""))


class TestTheResourceAloneIsItsUsage(unittest.TestCase):
    def test_the_same_answer_as_the_metric_named(self):
        for word, metric in WORDS.items():
            for shape, name in SHAPES:
                with self.subTest(word=word, shape=shape):
                    bare, named = W.ops(shape.format(word), name), W.ops(shape.format(metric), name)
                    self.assertTrue(bare.get("ok"), bare)
                    self.assertEqual(bare["reply"], named["reply"])
                    self.assertIn(f" {metric}, ", W.R.first(bare))             # the first line says which metric

    def test_a_count_over_a_limit(self):
        self.assertIn("90% 초과(over)", W.R.first(W.ops("esx08 CPU 지난 7일 90% 초과 몇 번")))
        for q in ("esx08 디스크 지난 7일 90% 초과 몇 번", "esx08 네트워크 지난 7일 90% 초과 몇 번"):         # GB and KBps: 90% is not 90 GB
            self.assertEqual(READ(q), q)

    def test_the_trend_as_a_whole(self):
        self.assertTrue(W.R.first(W.ops("esx08 CPU 추이 전체로 보여줘")).endswith(W.SAID))


class TestAPartOfTodayAtAnyClock(unittest.TestCase):
    """At 03:30 "오늘 새벽" and "오늘" are one window (00:00-03:30): "새벽" looked unread and the sentence was no_match until 06:00."""
    def test_begun_is_read_and_not_begun_is_not(self):
        kst = datetime.timezone(datetime.timedelta(hours=9))
        for clock in ("00:03", "03:30", "06:30", "14:00", "23:58"):
            at = datetime.datetime(2026, 12, 24, *map(int, clock.split(":")), tzinfo=kst).timestamp()
            with mock.patch("time.time", return_value=at):
                for q in ("esx08 CPU 오늘 새벽", "esx08 CPU 오늘 오전", "esx08 CPU 어제 새벽"):
                    self.assertEqual(READ(q), q.replace("CPU", "CPU 사용률"), (clock, q))
                q = "esx08 CPU 오늘 오후"
                self.assertEqual(READ(q) != q, clock >= "14:00", clock)


class TestAnyOtherWordKeepsTheAnswerItHad(unittest.TestCase):
    def test_not_usage(self):
        for q in ("CPU 코어 수", "CPU 모델", "CPU 소켓 지난 7일", "vCPU 4개로 늘리면", "CPU Ready 추이", "CPU 경합 추이", "CPU 과할당 추이", "CPU 여유 추이",
                  "CPU 많이 쓰는 VM", "CPU 알림", "CPU 지난 7일 알림", "vSAN CPU 추이", "CPU 온도 추이", "CPU 용량 추이", "CPU 상태", "CPU 변경 이력", "CPU 평균 20%",
                  "CPU 히트맵", "CPU 메모리 추이", "CPU 추이 말고 메모리", "CPU 어제부터 느려졌어", "GPU 메모리 지난 7일", "가상디스크 추이", "디스크 지연 추이",
                  "디스크 용량 추이", "네트워크 드롭 지난 7일", "네트워크 문제 지난 7일", "storage 클러스터", "CPU 추이 왜 이래", "전체 CPU 추이", "CPU 사용률 추이", "메모리 추이"):
            for sentence, name in ((q, "esx08"), ("esx08 " + q, "")):
                self.assertEqual(READ(sentence, name), sentence)

    def test_no_one_object(self):
        for q in ("CPU 지난 7일", "호스트 CPU 지난 7일", "esx08 esx09 CPU 지난 7일", "전체 VM CPU 추이", "esx08 CPU", "ks-mgmt-cl01 VM CPU 지난 7일",
                  "지난 7일 9am-6pm CPU"):
            self.assertEqual(READ(q), q)
        for q, name in (("esx09 CPU 지난 7일", "esx08"), ("CPU 추이", "전체"), ("esx08 CPU 추이 " + "a " * 120, "")):
            self.assertEqual(READ(q, name), q)


if __name__ == "__main__":
    unittest.main()
