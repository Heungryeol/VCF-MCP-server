"""159 12-23: ops_top_n(kind="HostSystem", metric="reboot", request="월요일부터 금요일까지 재부팅할 호스트 목록") 이 no_metric 이라 모델이
영어로 "couldn't find a metric" 이라 답했다. 순위를 묻지 않은 목록 문장은 ops_query 의 답을 준다. 모르는 지표의 순위는 no_metric 그대로.
A list question sent to the ranking tool gets ops_query's answer; an unknown metric in a ranking keeps no_metric."""
import asyncio
import json
import re
import unittest
from unittest import mock

import test_alert_check_chip_384 as T
import test_scope_trend as S
from product_mcp import listask, paging
from product_mcp import server as ops_server
from product_mcp.tools import wire_len

ASKED = "월요일부터 금요일까지 재부팅할 호스트 목록"
NOTE = " '%s' 조건으로 거른 목록이 아닙니다(not filtered by it)."
CATALOG = (("cpu|usagemhz_average", "CPU|CPU", "MHz"), ("mem|usage_average", "Memory|Usage", "%"), ("cpu|usage_average", "CPU|Usage", "%"))


class Lab(S.Lab):
    """resourceKind 를 받는 스펙(159 와 같다)에 VM `n` 대와 카탈로그. test_alert_check_chip_384 의 스펙은 resourceKind 를 거절해 원시 목록의
    길로만 갔고, 정리된 목록(_kind_list_answer)에는 "(list only)" 가 없어 조건 안내가 빠진 것을 시험이 몰랐다(QA P2-1).
    A spec that takes resourceKind, as 159's: the other lab refuses it and only ever took the raw path."""

    def __init__(self, n=7):
        super().__init__()
        self.kinds["VirtualMachine"] = self.kinds["VirtualMachine"][:4] + [
            S.res(f"x{i}", f"ks-prod-app-vm-{i:03d}", "VirtualMachine") for i in range(n)]

    async def send(self, prepared):
        path = str(prepared.url).split("?")[0]
        if "/resourcekinds/" in path:
            items = [dict(key=k, name=n, unit=u) for k, n, u in CATALOG] if path.endswith("/statkeys") else []
            return 200, {"resourceTypeAttributes": items}, {}
        if "stats/latest/query" in path:
            b = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else prepared.body
            return 200, {"values": [{"resourceId": r, "stat-list": {"stat": [{"statKey": {"key": k}, "data": [7.0]} for k in b["statKey"]]}}
                                    for r in b["resourceId"]]}, {}
        return await super().send(prepared)


def lab(tool, args, n=7, cap=2800, then=""):
    from fastmcp import Client
    paging.clear()
    svc = S.service(Lab(n), cap)
    mcp = ops_server.build_server(svc.config, svc.index, svc.client)

    async def run():
        async with Client(mcp) as c:
            r = await c.call_tool(tool, args, raise_on_error=False)
            if then:
                r = await c.call_tool("ops_query", {"request": then}, raise_on_error=False)
            return "".join(getattr(x, "text", "") for x in r.content)
    return json.loads(asyncio.run(run()))


def rank(request, metric="reboot", kind="VirtualMachine", **kw):
    return lab("ops_top_n", {"kind": kind, "metric": metric, "request": request}, **kw)


class TestTheListOfAKind(unittest.TestCase):
    """The path 159 takes (_kind_list_answer)."""

    def test_a_condition_it_did_not_apply_is_said(self):
        for q, m, kind in ((ASKED, "reboot", "HostSystem"), ("재부팅할 VM 목록", "reboot", "VirtualMachine"),
                           ("오래된 VM 목록", "age", "VirtualMachine")):
            with self.subTest(q):
                first, _, rest = rank(q, m, kind)["reply"].partition("\n")
                was, _, table = lab("ops_query", {"request": q})["reply"].partition("\n")
                self.assertEqual((first, rest), (was + NOTE % m, table))
                self.assertNotIn("list only", first)                          # the tidy list, not the raw one
        self.assertTrue(rank("재부팅할 VM 목록", "")["reply"].partition("\n")[0].endswith(" 질문의 조건으로 거른 목록이 아닙니다(not filtered)."))

    def test_rows_give_way_to_it_and_the_counts_agree(self):
        for cap in (1000, 1200, 2000):
            for n in (7, 40):
                with self.subTest(cap=cap, n=n):
                    out = rank("재부팅할 VM 목록", n=n, cap=cap)
                    first = out["reply"].partition("\n")[0]
                    self.assertIn(NOTE % "reboot", first)
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertEqual(int(re.search(r"중 (\d+)개 표시", first).group(1)), out["reply"].count("\n|") - 2)

    def test_the_next_page_says_it_too(self):
        page = lab("ops_top_n", {"kind": "VirtualMachine", "metric": "reboot", "request": "재부팅할 VM 목록"}, n=40, then="나머지 보여줘")
        self.assertIn("이어서(continued)", page["reply"])
        self.assertIn(NOTE % "reboot", page["reply"].partition("\n")[0])

    def test_a_list_with_no_condition_or_another_answer_is_as_ops_query_gives_it(self):
        for q in ("호스트 목록", "모든 호스트 목록 보여줘", "esx08 의 VM 목록", "esx08에 있는 VM 목록", "알림 있는 호스트 목록", "show me the list of all VMs", "등록된 VM 목록", "우리 환경의 호스트 목록",
                  "호스트 이름 목록", "give me a list of VMs", "ks-prod 로 시작하는 VM 목록", "이름에 ks-prod 가 포함된 VM 목록 보여줘"):
            with self.subTest(q):
                self.assertEqual(rank(q), lab("ops_query", {"request": q}))

    def test_a_name_it_filtered_by_is_not_left_out_and_the_rest_is(self):
        out = rank("ks-prod 로 시작하는 VM 목록", "name")
        self.assertEqual(out["used"]["name_filter"], ["prefix", "ks-prod"])
        self.assertNotIn("거른 목록이 아닙니다", out["reply"])
        self.assertIn(NOTE % "reboot", rank("ks-prod 로 시작하는 재부팅할 VM 목록")["reply"].partition("\n")[0])

    def test_another_metrics_table_is_no_answer(self):
        # The catalog's nearest item is not recorded as a metric read (QA P2-2).
        self.assertEqual(lab("ops_query", {"request": "CPU 재부팅할 VM 목록"})["used"].get("attributes"), ["cpu|usagemhz_average"])
        self.assertEqual(rank("CPU 재부팅할 VM 목록", "reboot").get("error"), "no_metric")
        # A metric the catalog does not hold is refused by name (#1188), no longer answered by its resource's nearest item or by every VM.
        for q, m, word in (("CPU 경합 있는 VM 목록", "contention", "경합"), ("메모리 벌룬 VM 목록", "balloon", "벌룬"), ("스왑 쓰는 VM 목록", "swap", "스왑")):
            out = rank(q, m)
            self.assertEqual(out.get("error"), "no_match", q)
            self.assertIn(f"'{word}' 에 해당하는 항목을 찾지 못했습니다", out["suggested_reply"], q)

    def test_the_catalogs_item_for_the_metric_asked_is_the_answer(self):
        with mock.patch(__name__ + ".CATALOG", CATALOG + (("mem|swapused_average", "Memory|Swap Used", "KB"),)):
            out = rank("스왑 쓰는 VM 목록", "swap")
            self.assertIn("Swap Used (KB)", out["reply"].partition("\n")[0])
            self.assertEqual(out, lab("ops_query", {"request": "스왑 쓰는 VM 목록"}))
            self.assertIn("값이 큰 순서로 놓은 전체이며, 조건으로 거르지 않았습니다", rank("스왑 상위 5개 VM", "swap")["reply"])          # the model gave memory usage for it when refused (159)

    def test_the_tidy_list_says_which_words_it_did_not_filter_by(self):
        """159 12-24: four hosts of four under "재부팅할 호스트 목록" and no word that none was picked for it."""
        for q, word in ((ASKED, "재부팅할"), ("점검 대상 호스트 목록", "점검 대상"), ("새 VM 목록", "새"), ("재부팅할호스트 목록", "재부팅할"), ("이번 주 금요일까지 점검할 호스트 목록", "점검할"),
                        ("윈도우 VM 목록 보여줘", "윈도우"), ("지난주에 만든 VM 목록", "만든"), ("꺼져 있는 VM 목록", "꺼져 있는"), ("교체 안 된 VM 목록", "교체 안 된"),
                        ("list hosts to reboot", "to reboot"), ("list windows VMs", "windows"), ("ks-prod 로 시작하는 재부팅할 VM 목록", "재부팅할")):
            first = lab("ops_query", {"request": q})["reply"].partition("\n")[0]
            self.assertIn("이름 순.", first, q)
            self.assertIn(f"질문의 조건('{word}')은 거르지 않았습니다(filter not applied).", first, q)
        for q in ("호스트 목록 보여줘", "전체 호스트 목록", "호스트 상태 목록", "이름 순 호스트 목록", "이름순 호스트 목록", "호스트 이름과 상태 목록", "esx 호스트들의 목록을 보여주세요", "전체 VM들 목록이 뭐야?",
                  "그 VM 목록 다시 보여줘", "현재 등록된 VM 목록 알려줘", "show me the list of all VMs", "이번 주 VM 목록", "지난 7일 호스트 목록", "ks-prod 로 시작하는 VM 목록", "클러스터 목록",
                  "호스트 목록 확인해줘", "우리 회사 호스트 목록", "호스트 목록 볼 수 있을까?", "관리 중인 호스트 목록", "등록되어 있는 호스트 목록", "보고서에 쓸 VM 목록", "내가 담당하는 VM 목록", "정렬된 VM 목록",
                  "처음부터 VM 목록", "재부팅할 건데 호스트 목록 줘", "can you list the hosts?", "I need a list of hosts", "list hosts for me"):
            first = lab("ops_query", {"request": q})["reply"].partition("\n")[0]
            self.assertIn("이름 순.", first, q)
            self.assertNotIn("거르지 않았습니다", first, q)

    def test_the_period_and_the_condition_are_both_said_and_on_the_next_page(self):
        for tool, args in (("ops_query", {}), ("ops_top_n", {"kind": "HostSystem", "metric": "reboot"})):
            first = lab(tool, dict(args, request=ASKED))["reply"].partition("\n")[0]
            self.assertIn("조건('재부팅할')은 거르지 않았습니다", first, tool)
            self.assertIn("요청한 기간('월요일부터 금요일까지')은 이 답에 쓰지 않았습니다", first, tool)
        page = lab("ops_query", {"request": "재부팅할 VM 목록"}, n=40, then="나머지 보여줘")
        self.assertIn("조건('재부팅할')은 거르지 않았습니다", page["reply"].partition("\n")[0])

    def test_a_metric_it_knows_is_ranked(self):
        out = rank("CPU 사용률 상위 VM 목록", "CPU 사용률")
        self.assertNotIn("not filtered", str(out))
        self.assertNotEqual(out.get("error"), "no_metric")


def topn(request, metric="reboot", kind="HostSystem"):
    return T.call("ops_top_n", {"kind": kind, "metric": metric, "request": request})[0]


class TestAListQuestionInTheRankingTool(unittest.TestCase):
    def test_the_159_call_is_ops_querys_answer_and_says_it_is_not_filtered(self):
        out, asked = topn(ASKED), T.call("ops_query", {"request": ASKED})[0]
        self.assertNotIn("error", out)
        first, _, rest = out["reply"].partition("\n")
        was, _, table = asked["reply"].partition("\n")
        self.assertEqual(first, was + " 'reboot' 조건으로 거른 목록이 아닙니다(not filtered by it).")
        self.assertEqual(rest, table)

    def test_the_raw_list_says_it_too(self):
        first = T.call("ops_query", {"request": ASKED})[0]["reply"].partition("\n")[0]
        self.assertIn("목록입니다 --", first)
        self.assertIn("질문의 조건('재부팅할')은 거르지 않았습니다(filter not applied).", first)
        self.assertIn("(period not used)", first)
        for day in range(7):                                # on a Friday, Saturday and Sunday the week is read and its line was lost
            with mock.patch("time.time", return_value=1797778800 + day * 86400 + 3600):
                self.assertIn("(period not used)", T.call("ops_query", {"request": ASKED})[0]["reply"].partition("\n")[0], day)
        for q in ("호스트 목록 보여줘", "호스트 상태 목록", "esx08에 있는 VM 목록", "호스트 목록 10개만"):
            self.assertNotIn("질문의 조건", T.call("ops_query", {"request": q})[0]["reply"].partition("\n")[0], q)

    def test_a_list_ops_query_cannot_make_is_refused_in_its_words(self):
        out = topn("스냅샷 있는 VM 목록", "snapshot", "VirtualMachine")
        self.assertEqual(out, T.call("ops_query", {"request": "스냅샷 있는 VM 목록"})[0])
        self.assertIn("스냅샷", out["suggested_reply"])

    def test_a_ranking_by_an_unknown_metric_is_still_no_metric(self):
        for q, m in (("스왑 상위 5개", "swap"), ("스왑 많이 쓰는 VM 목록", "swap"), ("스왑 높은 호스트 리스트", "swap"), ("재부팅 가장 많은 호스트 목록", "reboot"),
                     ("swap 50% 이상 VM 목록", "swap"), ("list the top 5 hosts by swap", "swap"), ("재부팅한 호스트", "reboot"), ("", "reboot"),
                     ("IOPS 많은 VM 리스트", "IOPS"), ("스왑 순 VM 목록", "swap"), ("IOPS 톱 VM 목록", "IOPS"), ("경합 심한 VM 목록", "contention"),
                     ("list the busiest VMs", "iops"), ("list of the worst hosts", "swap"), ("list VMs by iops", "iops")):
            with self.subTest(q):
                self.assertEqual(topn(q, m).get("error"), "no_metric")

    def test_another_metric_is_never_the_answer(self):
        # "esx" calls the host default (CPU) in the sentence alone: the answer to swap is not a CPU table.
        class Service:
            async def query(self, request):
                from product_mcp.tools import METRICS_READ
                METRICS_READ.set({"cpu|usage_average"})
                return {"ok": True, "reply": "esx08 CPU 사용률"}
        self.assertIsNone(asyncio.run(listask.answer(Service(), "esx 스왑 목록", "swap")))

    def test_a_metric_it_knows_ranks_as_before(self):
        self.assertNotIn("not filtered", str(topn("CPU 사용률 호스트 목록", "CPU 사용률")))


if __name__ == "__main__":
    unittest.main()
