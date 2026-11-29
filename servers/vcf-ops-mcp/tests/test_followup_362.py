"""#362 (#361 뒤 Ops 후속 묶음) -- F2·F5·F13 와 응답 상한 초과 답.

F2  "esx08 호스트 메모리 언제 부족해져?" (name 인자 없음) 의 첫 줄이 가장 짧은 다른 호스트였다 -> 문장의 호스트만.
F5  클러스터 12개에서 "ks-wld-cl12 클러스터 CPU 사용률" 의 상위 10 표에 ks-wld-cl12 가 없었다 -> 지목한 것만.
F13 호스트 목록을 limit=200 한 번만 읽어 "호스트 N개 중" 의 N 이 전체가 아니었다 -> 쪽을 넘겨 읽고, 중간에 멈추면 적는다.
상한 사용률(%) 표가 3개로 줄여도 상한을 넘으면 넘는 답 대신 이름을 넣어 물으라고 한다.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_followup_362
"""
from __future__ import annotations

import asyncio
import unittest

import test_capacity_trend as T
import test_usage_runway_346 as U

DAYS = "OnlineCapacityAnalytics|mem|demand|timeRemaining"
CPU = "cpu|capacity_usagepct_average"


class PagedClient(U.CatClient):
    """호스트 목록을 쪽으로 준다(PAGE=500). FAIL_PAGE 쪽은 503."""
    HOSTS: list = []
    FAIL_PAGE = -1

    async def send(self, prepared):
        url = str(prepared.url)
        q = prepared.query or {}
        if (prepared.method == "GET" and url.endswith("/resources")
                and "HostSystem" in str(q.get("resourceKind")) and self.HOSTS):
            page = int((q.get("page") or [0])[0] if isinstance(q.get("page"), list) else q.get("page") or 0)
            size = int((q.get("pageSize") or [500])[0] if isinstance(q.get("pageSize"), list) else q.get("pageSize") or 500)
            if page == self.FAIL_PAGE:
                return 503, {"message": "service unavailable"}, {}
            return 200, {"resourceList": self.HOSTS[page * size:(page + 1) * size]}, {}
        return await super().send(prepared)


def with_hosts(n):
    T.LabClient.KINDS["HostSystem"] = [T.res(f"h{i}", f"esx{i:02d}", "HostSystem") for i in range(1, n + 1)]


class TestHostNamedInSentence362F2(unittest.TestCase):
    def setUp(self):
        self.saved = T.LabClient.KINDS["HostSystem"]
        T.LabClient.KINDS["HostSystem"] = [T.res("h1", "esx08", "HostSystem"), T.res("h2", "esx09", "HostSystem"),
                                           T.res("h3", "esx10.rainbow.lab", "HostSystem")]
        U.CatClient.HOST_DAYS = {DAYS: {"h1": 40.0, "h2": 9.0, "h3": 3.0}}

    def tearDown(self):
        T.LabClient.KINDS["HostSystem"] = self.saved
        U.CatClient.HOST_DAYS = {}

    def test_the_host_in_the_sentence_is_the_answer_without_a_name_argument(self):
        reply = U.ask("esx08 호스트 메모리 언제 부족해져?")["reply"]
        self.assertIn("esx08 메모리(Memory)는 40일 후", reply)
        self.assertNotIn("esx10", reply)
        self.assertNotIn("esx09", reply)

    # --- 관리자 QA(#364) 지적 ---
    def test_an_excluded_host_leaves_the_ranking_instead_of_becoming_the_pick(self):
        # F-1: "esx10 제외하고" 가 esx10 하나만 답했다 -- 뺀 호스트는 순위에서 빠지고 첫 줄에 적힌다.
        for q in ("esx10 제외하고 호스트 메모리 언제 부족해져?", "esx10 빼고 메모리 먼저 부족해지는 호스트는?"):
            with self.subTest(q=q):
                reply = U.ask(q)["reply"]
                self.assertTrue(reply.startswith("esx09 메모리(Memory)는 9일 후"), reply)
                self.assertIn("호스트 2개 중 가장 짧습니다", reply)
                self.assertIn("제외(excluded): esx10.rainbow.lab", reply)
                self.assertNotIn("| esx10", reply)

    def test_a_typo_or_an_unknown_name_in_any_position_is_zero_match(self):
        # F-2: "esx8 호스트"(_HOSTLIKE 밖), "esx99의 호스트", "호스트 esx99" 가 다른 호스트를 첫 줄로 냈다.
        for q in ("esx8 호스트 메모리 언제 부족해져?", "esx99의 호스트 메모리 언제 부족해져?", "호스트 esx99 메모리 언제 부족해져?"):
            with self.subTest(q=q):
                out = U.ask(q)
                self.assertEqual(out.get("error"), "not_found", out)
                self.assertIn("호스트 0개(0 match)", out["detail"])

    def test_one_known_and_one_unknown_name_says_which_was_not_found(self):
        reply = U.ask("esx08 호스트와 esx99 호스트 메모리 언제 부족해져?")["reply"]
        self.assertTrue(reply.startswith("esx08 메모리(Memory)는 40일 후 "), reply)
        self.assertIn("'esx99' 호스트 0개(0 match)", reply)

    def test_the_excluded_host_in_the_name_argument_is_not_the_pick(self):
        # A 리뷰(#365): 모델이 "esx10 제외하고" 의 esx10 을 name 에 넣는다.
        reply = U.ask("esx10 제외하고 호스트 메모리 언제 부족해져?", name="esx10")["reply"]
        self.assertTrue(reply.startswith("esx09 메모리(Memory)는 9일 후"), reply)
        self.assertIn("제외(excluded): esx10.rainbow.lab", reply)

    def test_an_unknown_or_cluster_name_cannot_be_excluded_silently(self):
        out = U.ask("esx99 제외하고 호스트 메모리 언제 부족해져?")
        self.assertEqual(out.get("error"), "not_found", out)
        out = U.ask("ks-mgmt-cl01 제외하고 호스트 메모리 언제 부족해져?")
        self.assertEqual(out.get("error"), "no_match", out)
        self.assertIn("뺀 호스트 순위는", out["detail"])

    def test_one_host_has_no_shortest_of_one_clause(self):
        # F-3
        reply = U.ask("esx08 호스트 메모리 언제 부족해져?")["reply"]
        self.assertNotIn("1개 중 가장 짧습니다", reply)
        self.assertIn("부족 예상.", reply.splitlines()[0])

    def test_a_short_name_finds_the_fqdn_host(self):
        reply = U.ask("esx10 호스트 메모리 언제 부족해져?")["reply"]
        self.assertIn("esx10.rainbow.lab 메모리(Memory)는 3일 후", reply)
        self.assertNotIn("esx08", reply)

    def test_an_unknown_host_in_the_sentence_is_zero_match(self):
        out = U.ask("esx99 호스트 메모리 언제 부족해져?")
        self.assertEqual(out.get("error"), "not_found")
        self.assertIn("'esx99' 호스트 0개(0 match)", out["detail"])

    def test_a_kind_word_is_not_taken_for_a_name(self):
        # "ESXi 호스트" 는 이름이 아니다 -- 전체 순위 그대로(가장 짧은 esx10 이 첫 줄).
        reply = U.ask("ESXi 호스트 메모리 언제 부족해져?")["reply"]
        self.assertIn("esx10.rainbow.lab 메모리(Memory)는 3일 후", reply)
        self.assertIn("호스트 3개 중 가장 짧습니다", reply)


class TestHostListIsPaged362F13(unittest.TestCase):
    N = 503

    def setUp(self):
        self.saved = T.LabClient.KINDS["HostSystem"]
        PagedClient.HOSTS = [T.res(f"h{i}", f"esx{i:03d}", "HostSystem") for i in range(1, self.N + 1)]
        U.CatClient.HOST_DAYS = {DAYS: {"h1": 40.0, "h503": 2.0}}

    def tearDown(self):
        T.LabClient.KINDS["HostSystem"] = self.saved
        PagedClient.HOSTS, PagedClient.FAIL_PAGE = [], -1
        U.CatClient.HOST_DAYS = {}

    def ask(self, q):
        s = T.lab_service()
        s.client = PagedClient()
        return asyncio.run(s.query(q))

    def test_every_page_is_read_so_the_second_page_host_can_be_first(self):
        reply = self.ask("메모리 용량이 가장 먼저 부족해지는 호스트는?")["reply"]
        self.assertIn("esx503 메모리(Memory)는 2일 후", reply)
        self.assertIn("호스트 2개 중 가장 짧습니다", reply)                 # 값 있는 2개
        self.assertIn(f"값 없음(no value for) {self.N - 2}개 호스트", reply)   # 503 = 2 + 501: 두 쪽 다 읽었다
        self.assertNotIn("일부만 읽음", reply)

    def test_a_failed_later_page_is_said_not_hidden(self):
        PagedClient.FAIL_PAGE = 1
        reply = self.ask("메모리 용량이 가장 먼저 부족해지는 호스트는?")["reply"]
        self.assertIn("esx001 메모리(Memory)는 40일 후", reply)
        self.assertIn("값 없음(no value for) 499개 호스트", reply)         # 첫 쪽 500개만
        self.assertIn("일부만 읽음(partial)", reply)
        self.assertIn("순위는 읽은 500개 기준", reply)


class TestNamedClusterBeyondTopTen362F5(unittest.TestCase):
    def setUp(self):
        self.saved = T.LabClient.KINDS["ClusterComputeResource"]
        self.saved_val = dict(U.CatClient.VAL)
        T.LabClient.KINDS["ClusterComputeResource"] = (
            [T.res("c1", "ks-mgmt-cl01", "ClusterComputeResource")]
            + [T.res(f"c{i}", f"ks-wld-cl{i:02d}", "ClusterComputeResource") for i in range(2, 13)])
        U.CatClient.VAL = dict(self.saved_val)
        U.CatClient.VAL[CPU] = {f"c{i}": 90.0 - i for i in range(1, 13)}          # c12 가 가장 낮다 -> 상위 10 밖
        U.CatClient.VAL["mem|usage_average"] = {f"c{i}": 80.0 - i for i in range(1, 13)}

    def tearDown(self):
        T.LabClient.KINDS["ClusterComputeResource"] = self.saved
        U.CatClient.VAL = self.saved_val

    def test_an_excluded_cluster_keeps_the_honest_refusal(self):
        # F-1: 지목 경로가 뺀 클러스터의 값만 냈다 -- main 과 같은 거절이어야 한다.
        out = U.ask("ks-mgmt-cl01 제외하고 클러스터 CPU 사용률 알려줘")
        self.assertEqual(out.get("error"), "no_match", out)
        self.assertIn("뺀 클러스터 순위는", out.get("suggested_reply") or out.get("detail") or "")

    def test_the_named_cluster_is_answered_even_when_outside_the_top_ten(self):
        out = U.ask("ks-wld-cl12 클러스터 CPU 사용률")
        reply = out["reply"]
        self.assertIn("| ks-wld-cl12 | 78.0 | % |", reply)
        self.assertIn("지목한 1개", reply)
        self.assertNotIn("ks-wld-cl02", reply)
        self.assertEqual(out["used"]["named"], "ks-wld-cl12")

    def test_two_named_clusters_both_metrics(self):
        reply = U.ask("ks-wld-cl12 와 ks-wld-cl11 클러스터 CPU·메모리 사용률")["reply"]
        self.assertIn("| ks-wld-cl11 | 79.0 | % |", reply)
        self.assertIn("| ks-wld-cl12 | 68.0 | % |", reply)           # 메모리 표
        self.assertIn("메모리(Memory) 사용률 현재(current) -- 지목한 2개", reply)

    def test_an_unnamed_question_keeps_the_ranked_table(self):
        reply = U.ask("클러스터 CPU 사용률")["reply"]
        self.assertIn("ks-mgmt-cl01", reply)
        self.assertNotIn("지목한", reply)

    def test_ten_or_fewer_targets_keep_the_ranked_table_as_before(self):
        T.LabClient.KINDS["ClusterComputeResource"] = self.saved          # 클러스터 1개
        U.CatClient.VAL = self.saved_val
        reply = U.ask("ks-mgmt-cl01 클러스터의 CPU·메모리 사용률 알려줘")["reply"]
        self.assertIn("47.2", reply)
        self.assertNotIn("지목한", reply)


class TestUsageTableOverTheCap362(unittest.TestCase):
    def test_a_table_that_never_fits_is_not_sent_over_the_cap(self):
        saved = T.LabClient.KINDS["HostSystem"]
        saved_val = dict(U.CatClient.VAL)
        with_hosts(12)
        U.CatClient.VAL = dict(saved_val)
        U.CatClient.VAL[CPU] = {f"h{i}": 50.0 + i for i in range(1, 13)}
        try:
            s = U.svc()
            out = asyncio.run(s.query("호스트 CPU 사용률", budget=250))
        finally:
            T.LabClient.KINDS["HostSystem"] = saved
            U.CatClient.VAL = saved_val
        self.assertLessEqual(T.wire_len(out), 250)
        self.assertTrue(out["used"].get("over_cap"), out)
        self.assertIn("이름을 넣어 물어봐 주세요", out["reply"])
        self.assertNotIn("| esx", out["reply"])


if __name__ == "__main__":
    unittest.main()
