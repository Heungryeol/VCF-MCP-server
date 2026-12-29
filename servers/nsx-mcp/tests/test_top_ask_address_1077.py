"""The count of a top-N question is not the digits of an address (#1077, the vcenter-mcp copy's fix in this copy).

"세그먼트 중 10.0.0.0/24 대역 … 가장 큰 5개" read 24 from "/24 대역" (대역 begins with 대), and the headline said "상위 24개를
요청하셨지만" over the five shown.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_top_ask_address_1077
"""
import unittest

from nsx_mcp import followup


class TestTheTopIsNotTheAddress(unittest.TestCase):
    def test_an_address_beside_the_count(self):
        for text, n in (("10.0.0.0/24 대역 세그먼트 중 가장 큰 5개", 5), ("서브넷 10.0.0.0/24 대역 상위 3개", 3),
                        ("IP 10.0.0.5 VM 중 가장 큰 2대", 2), ("192.168.0.0/16대역 게이트웨이 최대 4개", 4),
                        ("VLAN 100 대역 세그먼트 중 가장 큰 3개", 3)):        # 대역 alone, no address before it
            with self.subTest(text):
                self.assertEqual(followup.asked_top(text), n)
        for text in ("10.0.0.0/24 대역 세그먼트 중 가장 큰 것", "가장 큰 10.0.0.0/24 대역", "최대 10.0.0.5대 VM",
                     "가장 많이 쓰는 1234개"):
            with self.subTest(text):
                self.assertEqual(followup.asked_top(text), 0)

    def test_the_counts_it_read_before(self):
        for text, n in (("가장 큰 세그먼트 5개", 5), ("상위 24개", 24), ("top 10 segments", 10), ("가장 많은 엣지 3대", 3),
                        ("가장 오래된 알람 7건", 7), ("최대 2곳", 2)):
            with self.subTest(text):
                self.assertEqual(followup.asked_top(text), n)
        self.assertEqual(followup.asked_top("세그먼트 5개"), 0)                    # no superlative, as before
        self.assertEqual(followup.asked_top("가장 큰 세그먼트 3개 이상"), 0)       # a threshold, as before

    def test_the_headline(self):
        out = {"ok": True, "headline": "세그먼트 5개입니다."}
        followup.note_short_top(out, "10.0.0.0/24 대역 세그먼트 중 가장 큰 5개", 5)
        self.assertEqual(out["headline"], "세그먼트 5개입니다.")
        out = {"ok": True, "headline": "세그먼트 3개입니다."}
        followup.note_short_top(out, "10.0.0.0/24 대역 세그먼트 중 가장 큰 5개", 3)
        self.assertIn("상위 5개를 요청하셨지만 전체가 3개뿐", out["headline"])


if __name__ == "__main__":
    unittest.main()
