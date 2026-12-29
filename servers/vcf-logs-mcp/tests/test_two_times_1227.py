"""Sentences that say more than one time are answered as they were on main f4ad7f77, before the words of time learnt lately (#1227, review 7).

two_times_1227.tsv holds the sentences, the moment they are asked at and main's answer; it was made by running this file on main's own tree:

    cd tests && PYTHONPATH=<main>/servers/vcf-logs-mcp/src:. python3 test_two_times_1227.py --write

(한국어: 때를 둘 이상 말한 문장의 답을 main 의 것으로 고정한 표. 새 말을 배워도 이 문장들의 답은 바뀌지 않는다.)
"""
import datetime as dt
import os
import sys
import unittest

from logs_mcp import timewin

TABLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "two_times_1227.tsv")


def read(question, clock):
    """What is answered: the window as it is said, or the words that are asked back about."""
    now = int(dt.datetime.fromisoformat(clock).replace(tzinfo=timewin.KST).timestamp() * 1000)
    unread = timewin.unread_stretch(question, now)
    if unread[0]:
        return f"asked back: {unread[0]} {unread[1]}"
    start, end, how = timewin.parse_window(question, now)
    return f"{timewin.kst(start)} ~ {timewin.kst(end)} {how}"


class TestTwoTimes(unittest.TestCase):
    def test_each_is_read_as_on_main(self):
        with open(TABLE, encoding="utf-8") as f:
            rows = [line.rstrip("\n").split("\t") for line in f if line.strip()]
        self.assertGreater(len(rows), 300)
        for clock, question, answer in rows:
            with self.subTest(question):
                self.assertEqual(read(question, clock), answer)


if __name__ == "__main__":
    if sys.argv[1:] == ["--write"]:
        with open(TABLE, encoding="utf-8") as f:
            rows = [line.rstrip("\n").split("\t")[:2] for line in f if line.strip()]
        with open(TABLE, "w", encoding="utf-8") as f:
            f.writelines(f"{clock}\t{question}\t{read(question, clock)}\n" for clock, question in rows)
    else:
        unittest.main()
