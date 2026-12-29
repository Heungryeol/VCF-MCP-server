"""전체 이력을 묻는 말: "esx08 CPU 전체 기간 추이" 가 no_match 였다(159 12-23) -- "전체" 를 여러 객체로 읽었다. 그리고 #1177 QA 의 P3 둘.
Asking for the whole history: "esx08 CPU 전체 기간 추이" was no_match (159, 12-23), its "전체" read as many objects. And #1177's two P3s."""
import asyncio
import dataclasses
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import overall, trend                                                         # noqa: E402
from product_mcp.tools import ToolService, wire_len                                            # noqa: E402
import test_review_rows_767 as R                                                               # noqa: E402
import test_smoke as M                                                                         # noqa: E402

leaky = M.TestHostDisconnectGivesCircumstancesNotACause()._leaky
SVC = ToolService.__new__(ToolService)
SAID = "물은 대로 전체 기간(whole period, 최대 1년)을 봄."
PERIODS = ("전체 기간", "전체기간", "모든 기간", "전 기간", "전체 이력", "전체 기록", "전체 데이터", "수집된 전체", "수집된 전체 기간", "지금까지 수집된 전체 데이터",
           "처음부터", "all time", "all-time", "entire history", "whole period", "since the beginning")


def ops(q, name="", cap=2_800):
    # The service itself, not R.ask's MCP client: run after every module, that client no longer connects (other tests' stand-ins).
    lab = R.S.lab_service(R._Daily())
    svc = ToolService(R.Config(api_host="product", api_user="u", api_password="p", max_response_chars=cap), lab.index, lab.client)
    R.paging.clear()
    with mock.patch("time.time", return_value=R.S.NOW / 1000.0):
        return asyncio.run(svc.query(request=q, name=name))


class TestTheWholePeriodOfOneObject(unittest.TestCase):
    def test_the_same_answer_as_without_a_period(self):
        plain = ops("esx08 CPU 사용률 추이")["reply"]
        for said in PERIODS:
            for q in (f"esx08 CPU 사용률 {said} 추이", f"esx08 CPU 사용률 추이 {said} 보여줘" if said != "전 기간" else "전 기간 esx08 CPU 사용률 추이"):
                with self.subTest(q):
                    reply = ops(q)["reply"]
                    self.assertTrue(reply.splitlines()[0].endswith(SAID), reply.splitlines()[0])
                    self.assertEqual(reply.replace(" " + SAID, ""), plain.replace(ToolService._NO_PERIOD_SAID, ""))

    def test_the_two_sentences_of_159(self):
        self.assertIn("전체 데이터(all data)", ops("esx08 CPU 전체 기간 추이")["reply"])
        self.assertIn("```mermaid", ops("esx08 CPU 전체 기간 추이 차트로 보여줘")["reply"])

    def test_without_a_trend_word(self):
        for q, name in (("esx08 메모리 전체 기간 최대", ""), ("esx08 CPU 사용률 전체 이력", ""), ("CPU 사용률 전체 기간", "esx08")):
            self.assertTrue(R.first(ops(q, name)).endswith(SAID), q)

    def test_the_name_given_is_the_object(self):
        """"전체" 를 환경 전체로 읽어 클러스터들의 7일이 esx08 의 답이었다. / It was the clusters' seven days."""
        self.assertTrue(R.first(ops("CPU 사용률 전체 기간 추이", "esx08")).startswith("esx08"))
        self.assertTrue(overall.asks(SVC, "전체 리소스 사용량 추이 보여줘", "esx08"))        # the earlier turn's name, as before

    def test_a_period_said_beside_it_is_the_period(self):
        for q in ("esx08 CPU 사용률 전체 기간 말고 지난 7일 추이", "esx08 CPU 사용률 지난 7일 전체 기간 추이"):
            self.assertIn("기간(period) 2026-10-20", R.first(ops(q)), q)

    def test_the_caps_hold(self):
        for cap in R.CAPS:
            for q in ("esx08 CPU 전체 기간 추이", "esx08 CPU 전체 기간 추이 차트로 보여줘"):
                self.assertLessEqual(wire_len(ops(q, cap=cap)), cap, (cap, q))


class TestTheWordIsNotAlwaysAPeriod(unittest.TestCase):
    def test_every_object_as_before(self):
        for q in ("전체 VM CPU 추이", "전체 호스트 평균 CPU 추이", "전체 클러스터 CPU 추이", "모든 데이터스토어 사용량 추이", "전체 데이터스토어 사용량 추이",
                  "전체 데이터센터 CPU 추이", "esx08 전체 CPU 추이", "esx08 전체 코어 CPU 추이", "esx08 점검 전 기간 CPU 추이", "3일 전 기간 esx08 CPU 추이",
                  "esx08 CPU 추이 처음부터 다시 그려줘", "esx08 CPU 전체 기간 말고 추이", "esx08 CPU 전체 기간이 아닌 추이", "CPU 전체 추이", "esx08 이전 기간 CPU 추이", "overall time CPU trend",
                  "나머지 말고 처음부터 보여줘", "esx08 전체 데이터 이동으로 유지보수 모드", "전체 데이터 이동 그래프 보여줘", "KB 2150152 처음부터 끝까지 요약"):
            self.assertEqual(trend.whole_period(q), "", q)
        for q in ("esx08 전체 CPU 추이", "전체 호스트 전체 기간 CPU 추이", "esx08 VM 목록 전체 기간 CPU 추이"):
            self.assertFalse(SVC._asks_one_series(q), q)

    def test_an_answer_of_another_range_says_so(self):
        self.assertIn("'전체 기간' 은(는) 적용하지 않음", R.first(ops("CPU 전체 기간 추이")))
        for q in ("전체 기간 알림", "esx08 전체 기간 연결 끊긴 이력"):
            with self.subTest(q):
                out = asyncio.run(leaky([], hosts=[{"id": "h8", "name": "esx08.rainbow.lab"}], cap=2_000).query(request=q))
                self.assertIn("'전체 기간' 은(는) 적용하지 않음", R.first(out))
        self.assertIn("'전체 기간' 은(는) 적용하지 않음", R.first(ops("esx08 메모리 전체 기간 히트맵")))
        for q in ("esx08 CPU 사용률 추이", "esx08 CPU 사용률 전체 기간 추이", "esx08 메모리 전체 기간 90% 초과 몇 번"):
            self.assertNotIn("적용하지 않음", R.first(ops(q)))


class TestResolvedAlertsAreReadWhole(unittest.TestCase):
    """bundle 1224 QA: #1166 reads "전체 기간 해결된 알림" with no time limit, and the first line said both "전체 기간" and "적용하지 않음"."""

    def test_the_note_is_not_put_on_an_answer_of_the_whole_period(self):
        from test_resolved_alerts_only_1165 import LabClient, _svc
        for q in ("전체 기간 해결된 알림", "전체 기간 해소된 알림 목록", "전체 기간 해결된 critical 알림", "전 기간 해결된 알림 목록", "전체 이력 해결된 알림",
                  "전체 기간 해결된 알림만 보여줘"):
            with self.subTest(q):
                lab = LabClient()
                out = asyncio.run(_svc(lab).query(request=q))
                self.assertNotIn("적용하지 않음", str(out.get("reply")))
                self.assertNotIn("미적용", str(out.get("reply")))
                sent = [b for b in lab.bodies if "activeOnly" in b]
                self.assertTrue(sent and not sent[0]["activeOnly"] and "startTimeRange" not in sent[0], sent)

    def test_active_alerts_still_say_it(self):
        from test_resolved_alerts_only_1165 import LabClient, _svc
        for q in ("전체 기간 알림", "전체 기간 해결 안 된 알림"):
            with self.subTest(q):
                out = asyncio.run(_svc(LabClient()).query(request=q))
                self.assertIn("진행 중인 알림만 봤고", R.first(out))


class TestTheNoteHasItsRoom(unittest.TestCase):
    """159, 12-23: 179 active alerts filled the cap and the first line lost the note, the short form too."""

    def pages(self, q, cap, name):
        from test_resolved_alerts_only_1165 import LabClient, _alert, _svc
        lab = LabClient()
        lab.alerts = [_alert(name.format(i), "CRITICAL", f"v{i}", "ACTIVE", 10) for i in range(200)]
        R.paging.clear()
        svc = _svc(lab)
        svc.config = dataclasses.replace(svc.config, max_response_chars=cap)
        for ask in [q] + ["나머지 보여줘"] * 40:
            out = asyncio.run(svc.query(request=ask))
            if "이어서 보여줄" in out["reply"]:
                return
            self.assertLessEqual(wire_len(out), cap)
            yield out["reply"]

    def test_two_hundred_active_alerts(self):
        for cap in (2_000, 1_500, 1_200):
            for name in ("<{}>", "<{}> VM experiencing CPU contention", "<{}> ESXi host CPU utilization has reached a critical level"):
                for q in ("전체 기간 알림", "전체 이력 알림 목록"):
                    with self.subTest(cap=cap, name=name, q=q):
                        pages = list(self.pages(q, cap, name))
                        self.assertIn("진행 중인 알림만 봤고 해소된 알림은 세지 않음", pages[0].splitlines()[0])
                        # every alert once and in order: no row lost between the shorter first page and "나머지"
                        self.assertEqual([int(n) for p in pages for n in re.findall(r"<(\d+)>", p)], list(range(200)))

    def test_only_the_note_costs_a_row(self):
        plain, noted = (next(self.pages(q, 2_000, "<{}> VM experiencing CPU contention")).count("<") for q in ("알림 목록", "전체 기간 알림"))
        self.assertTrue(plain - 3 <= noted <= plain, (plain, noted))


class TestTheLadderOfTheChart(unittest.TestCase):
    """#1177 QA P3: 상한 1,200~1,350. / Caps between 1,200 and 1,350."""
    Q = "esx08 GPU 전력 추이 그래프 그려줘"

    def replies(self, caps):
        year = M.TestTheTrendChartOverTheNewYear("days")
        now = M.set_clock_kst(self, "2026-12-28T14:00")
        for cap in caps:
            for ago in (0, 10):
                for n in (20, 40, 60, 80, 120, 160, 200, 260, 320, 350):
                    series = year.days(now, n + ago - 1, ago)
                    yield cap, n, ago, year.ask(self.Q, series, cap=cap), year.ask(self.Q.replace(" 그래프 그려줘", ""), series, cap=cap)

    def test_a_chart_in_place_of_the_table_says_so(self):
        for cap, n, ago, reply, _plain in self.replies((1_200, 1_250, 1_300, 1_350, 1_500)):
            with self.subTest(cap=cap, n=n, ago=ago):
                if "```mermaid" in reply and "단위(weekly)" not in reply and "일 단위(every" not in reply:
                    self.assertIn("table left out", reply)
                if cap >= 1_250:
                    self.assertIn("```mermaid", reply)                        # the line never costs the chart

    def test_no_chart_fits_and_the_table_is_not_folded_for_it(self):
        seen = 0
        for cap, n, ago, reply, plain in self.replies((1_100, 1_200)):
            if "```mermaid" not in reply:
                seen += 1
                self.assertEqual(reply, plain, (cap, n, ago))
        self.assertGreater(seen, 10)


if __name__ == "__main__":
    unittest.main()
