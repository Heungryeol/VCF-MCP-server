"""#1179 (B, 158 12-23): "esx08 가동 기간" was no_match -- the uptime word list knew "가동 시간" but not "가동 기간", which says the
same. On 158 the fixed copy answers it with the host's System Uptime, like "esx08 업타임".

Only the word is added. The other two findings of #1179 ("esx08 업타임 추이" answered as the CPU usage trend, an unknown
name such as "esxi01" dropped for the whole host table) change answers the #1131 corpus pins to main's, so they wait for
the manager's decision on the expected answers."""
import unittest

from product_mcp import catalog, uptime


class TestGadongGiganIsTheUptimeWord(unittest.TestCase):

    def test_the_word_is_read_spaced_or_not(self):
        for q in ("esx08 가동 기간", "esx08 가동기간 알려줘", "호스트 가동 기간 알려줘", "가동 기간 긴 호스트 3대"):
            with self.subTest(sentence=q):
                self.assertTrue(uptime.asked(q), q)

    def test_the_catalog_reads_it_as_uptime(self):
        self.assertEqual(catalog.SYNONYMS["가동 기간"], catalog.SYNONYMS["가동 시간"])
        self.assertEqual(catalog.SYNONYMS["가동기간"], catalog.SYNONYMS["가동시간"])
        groups = catalog.query_groups("esx08 가동 기간", frozenset({"uptime", "system"}), strip=["esx08"])
        self.assertIn(frozenset({"uptime"}), [g[1] for g in groups])

    def test_the_name_beside_it_is_read_like_beside_the_other_words(self):
        self.assertEqual(uptime.named("esx08 가동 기간"), uptime.named("esx08 가동 시간"))
        self.assertEqual(uptime.named("esx08 가동 기간"), uptime.named("esx08 업타임"))

    def test_the_order_words_work_with_it(self):
        rows = [("a", "esx08"), ("b", "esx09"), ("c", "esx10")]
        secs = {"a": 10.0, "b": 30.0, "c": 20.0}
        got, _, used = uptime.shape("가동 기간 긴 호스트 2대", rows, secs.get)
        self.assertEqual([n for _, n in got], ["esx09", "esx10"])
        self.assertEqual(used.get("uptime_order"), "long")

    def test_a_period_word_alone_is_not_uptime(self):
        for q in ("지난 기간 알림", "기간별 CPU 사용률", "보존 기간 알려줘", "가동 중인 VM 목록"):
            with self.subTest(sentence=q):
                self.assertFalse(uptime.asked(q), q)


if __name__ == "__main__":
    unittest.main()
