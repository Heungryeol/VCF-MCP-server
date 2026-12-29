"""Sentences that say more than one time are answered as they were on main f4ad7f77, before the words of time learnt lately (#1227, review 7).

two_times_1227.tsv holds the sentences, the moment they are asked at and main's answer; it was made by running this file on main's own tree:

    cd tests && PYTHONPATH=<main>/servers/vcf-ops-mcp/src:. python3 test_two_times_1227.py --write

(한국어: 때를 둘 이상 말한 문장의 답을 main 의 것으로 고정한 표. 새 말을 배워도 이 문장들의 답은 바뀌지 않는다.)
"""
import asyncio
import os
import sys
import unittest
from unittest import mock

import test_week_calendar_1222 as W

try:
    from product_mcp import phrases
except ImportError:                       # main, where the table is made
    phrases = None

TABLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "two_times_1227.tsv")


def read(question, clock):
    """The first line of the answer, and the periods that were queried."""
    lab = W.WeekLab(W.at(clock))
    with mock.patch("time.time", lambda: W.at(clock) / 1000):
        out = asyncio.run(W.lab_service(lab).query(request=question))
    said = str(out.get("reply") or out.get("suggested_reply") or out.get("error")).split("\n")[0]
    return f"{said[:300]} | {sorted(set(lab.windows))} {sorted(set(lab.alert_ranges))}"


class TestTwoTimes(unittest.TestCase):
    def test_each_is_answered_as_on_main(self):
        with open(TABLE, encoding="utf-8") as f:
            rows = [line.rstrip("\n").split("\t") for line in f if line.strip()]
        self.assertGreater(len(rows), 250)
        for clock, question, answer in rows:
            with self.subTest(question):
                self.assertEqual(read(question, clock), answer)

    def test_the_direct_tools_are_asked_the_same_way(self):
        """ops_get_metric and ops_top_n have a door of their own (says_the_cut)."""
        now, seen = W.at("2026-12-24T14:20"), []
        svc = W.lab_service(W.WeekLab(now))

        @svc.says_the_cut
        async def tool(request="", name="", metric=""):
            seen.append((request, phrases.LEARNT_OFF.get(), svc._parse_time_range(request, now)))
            return {"ok": True, "reply": "-"}
        with mock.patch("time.time", lambda: now / 1000):
            for request in ("어제 9시부터 2시간 점검한 esx08 오늘 CPU 사용률", "어제 9시부터 2시간 esx08 CPU 사용률", "esx08 업무 시간(9~18시) CPU 사용률 어제"):
                asyncio.run(tool(request=request, name="esx08", metric="CPU 사용률"))
        self.assertEqual([(off, span) for _, off, span in seen], [(True, (W.at("2026-12-23T09:00"), now)), (False, (W.at("2026-12-23T09:00"), W.at("2026-12-23T11:00"))), (True, (W.at("2026-12-23T00:00"), W.at("2026-12-24T00:00")))])
        self.assertFalse(phrases.LEARNT_OFF.get())                       # and the next question starts afresh


if __name__ == "__main__":
    if sys.argv[1:] == ["--write"]:
        with open(TABLE, encoding="utf-8") as f:
            rows = [line.rstrip("\n").split("\t")[:2] for line in f if line.strip()]
        with open(TABLE, "w", encoding="utf-8") as f:
            f.writelines(f"{clock}\t{question}\t{read(question, clock)}\n" for clock, question in rows)
    else:
        unittest.main()
