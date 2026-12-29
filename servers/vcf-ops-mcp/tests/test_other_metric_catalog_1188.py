"""표에 없는 지표(경합·스왑·벌룬 …)를 카탈로그가 있는 랩에서(#1188 QA 1회차): 종류 낱말로 시작하는 추이도 카탈로그가 먼저, 자원에서 떨어진 낱말은
덧붙임, 스왑의 방향은 그 방향끼리. / Metrics the word table lacks, in a lab with a metric catalogue: catalogue first with a kind word too, a
word apart from its resource is an addition, and swap in is not swap out."""
import asyncio
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import catalog, scope, server                                                       # noqa: E402
from product_mcp.tools import ToolService, _as_records, _CatalogValues, wire_len                                           # noqa: E402
import test_review_rows_767 as R                                                              # noqa: E402

ITEMS = [dict(zip(("key", "name", "unit", "type"), row)) for row in (
    ("cpu|usage_average", "CPU|Usage", "%", "stat"), ("cpu|capacity_contentionPct", "CPU|CPU Contention", "%", "stat"),
    ("cpu|costopPct", "CPU|Co-stop", "%", "stat"),
    ("mem|usage_average", "Memory|Usage", "%", "stat"), ("mem|host_contentionPct", "Memory|Contention", "%", "stat"),
    ("mem|swapped_average", "Memory|Swapped", "KB", "stat"), ("mem|swapused_average", "Memory|Swap Used", "KB", "stat"),
    ("mem|swapinRate_average", "Memory|Swap In Rate", "KBps", "stat"), ("mem|swapoutRate_average", "Memory|Swap Out Rate", "KBps", "stat"),
    ("mem|vmmemctl_average", "Memory|Balloon", "KB", "stat"), ("mem|compressed_average", "Memory|Compressed", "KB", "stat"),
    ("net|usage_average", "Network|Usage Rate", "KBps", "stat"), ("disk|usage_average", "Disk|Total Throughput", "KBps", "stat"),
    ("diskspace|total_usage", "Disk Space|Total Usage", "GB", "stat"),
    ("net|driver", "Network|Driver", "", "prop"))]
CURRENT = "현재 값입니다(current value, not a trend)"


async def _items(self, kind):
    return ITEMS


async def _values(self, objs, picked):
    return {rid: {a["key"]: 7 for a in picked} for rid in objs}


def ask(q, name="", tool="", metric="", cap=2_800):
    lab = R.S.lab_service(R._Daily())
    cfg = R.Config(api_host="product", api_user="u", api_password="p", max_response_chars=cap)
    R.paging.clear()
    with mock.patch("time.time", return_value=R.S.NOW / 1000.0), mock.patch.object(ToolService, "_catalog_for", _items), \
            mock.patch.object(ToolService, "_catalog_values", _values):
        if not tool:
            return asyncio.run(ToolService(cfg, lab.index, lab.client).query(request=q, name=name))
        got = asyncio.run(server.build_server(cfg, lab.index, lab.client).get_tools())[tool]
        out = asyncio.run(got.fn(**{k: v for k, v in (("name", name), ("request", q), ("metric", metric)) if v}))
        return out if isinstance(out, dict) else json.loads(out)


def first(out):
    return str(out.get("reply") or out).splitlines()[0]


class TestTheCatalogueComesBeforeTheRefusal(unittest.TestCase):
    def test_a_trend_with_a_kind_word(self):
        for q, item in (("호스트 CPU contention 추이", "CPU Contention"), ("VM memory swap 추이", "Swap"), ("클러스터 메모리 경합 추이", "Memory Contention"),
                        ("호스트 esx08 swap 추이", "Swap"), ("esx08 호스트 swap 추이", "Swap"), ("호스트 메모리 경합 추이", "Memory Contention"),
                        ("VM co-stop 추이", "Co-stop")):
            line = first(ask(q))
            self.assertIn(item, line, q)
            self.assertIn(CURRENT, line, q)

    def test_no_item_is_no_metric(self):
        for q in ("esx08 iowait 추이", "호스트 iowait 추이", "호스트 CPU iowait 추이", "esx08 디스크 압축 추이"):
            self.assertEqual(ask(q).get("error"), "no_metric", q)

    def test_a_ranking_is_not_passed_off_as_one(self):
        line = first(ask("메모리 경합 높은 호스트 top 5"))
        self.assertIn("Memory Contention", line)                   # never the memory usage ranking
        self.assertIn("값이 큰 순서로 놓은 전체이며, 조건으로 거르지 않았습니다", line)

    def test_a_chart_asked_for_says_current_too(self):
        self.assertIn(CURRENT, first(ask("esx08 스왑 그래프")))


class TestAWordApartFromItsResource(unittest.TestCase):
    def test_the_resources_answer_stays_and_says_so(self):
        for q in ("스왑 때문에 메모리 높은 VM 5개 지난 7일", "메모리 높은 VM 5개 스왑도 같이 지난 7일", "esx08 스왑 때문에 메모리 추이", "esx08 메모리, 스왑 추이",
                  "메모리 부족한 호스트 스왑 때문에"):
            line = first(ask(q))
            self.assertRegex(line, "메모리 사용률|Memory Usage", q)
            self.assertRegex(line, r"스왑(?: 은\(는\)|:) 이 답에 없음", q)
        line = first(ask("esx08 CPU, swap 추이"))
        self.assertIn("CPU 사용률", line)
        self.assertRegex(line, r"swap(?: 은\(는\)|:) 이 답에 없음")

    def test_right_beside_it_the_two_are_one_metric(self):
        for q, item in (("esx08 메모리 경합 추이", "Memory Contention"), ("esx08 메모리 swap 지난 7일", "Swap"), ("VM CPU 경합", "CPU Contention"),
                        ("esx08 메모리의 경합 추이", "Memory Contention"), ("esx08 스왑된 메모리 추이", "Swap")):
            line = first(ask(q))
            self.assertIn(item, line, q)
            self.assertNotIn("이 답에 없음", line, q)

    def test_a_listed_usage_is_the_catalogues(self):
        out = ask("VM CPU, 메모리, 스왑 사용률")
        self.assertNotIn("이 답에 없음", first(out))
        self.assertIn("Swap", first(out))

    def test_a_word_turned_down_is_not_left_out(self):
        line = first(ask("esx08 메모리 추이 스왑 말고"))
        self.assertIn("메모리 사용률", line)
        self.assertNotIn("이 답에 없음", line)

    def test_the_named_tool_says_so_and_the_field_is_the_metric(self):
        self.assertRegex(first(ask("esx08 CPU, swap 추이", "esx08", "ops_get_metric")), r"swap(?: 은\(는\)|:) 이 답에 없음")
        self.assertIn("Swap", first(ask("esx08 메모리 추이", "esx08", "ops_get_metric", "swap")))

    def test_the_cap_holds_with_the_note(self):
        for cap in (1_000, 1_200, 1_500, 2_000):
            out = ask("esx08 메모리, 스왑 추이", cap=cap)
            self.assertIn("이 답에 없음", first(out), cap)
            self.assertLessEqual(wire_len(out), cap)


class TestAListedUsage(unittest.TestCase):
    def test_a_word_with_a_column_is_not_called_missing(self):
        for q in ("VM CPU, 메모리, 스왑 사용률", "VM 메모리, 스왑 사용률", "VM CPU, 메모리, 디스크, 스왑 사용률", "VM 메모리와 swap 사용률"):
            line = first(ask(q))
            self.assertIn("Swap", line, q)
            self.assertNotIn("찾지 못했습니다", line, q)

    def test_one_without_a_column_still_is(self):
        line = first(ask("VM CPU, 램, 스토리지 사용률"))
        self.assertIn("'스토리지' 에 해당하는 항목은 찾지 못했습니다", line)
        with mock.patch(__name__ + ".ITEMS", [a for a in ITEMS if "swap" not in a["key"]]):
            line = first(ask("VM CPU, 메모리, 스왑 사용률"))
        self.assertIn("Memory Usage", line)
        self.assertIn("'스왑' 에 해당하는 항목은 찾지 못했습니다", line)

    def test_memory_joined_to_swap_is_not_memory_itself(self):
        self.assertIn("메모리 사용률 은(는) 이 답에 없음", first(ask("esx08 CPU 메모리 스왑 추이")))


class TestANameThatIsAScope(unittest.TestCase):
    """"ks-mgmt-cl01 호스트 CPU contention 추이": the name is a cluster, looked up as a host it was not_found."""
    ASKED = ("ks-mgmt-cl01 호스트 CPU contention 추이", "ks-mgmt-cl01의 호스트 CPU contention 추이", "ks-mgmt-cl01 호스트들 메모리 경합 추이")

    def test_filtered_by_its_members(self):
        async def members(svc, where, kind):
            ids = (await svc.invoke_api("getResources", query={"resourceKind": kind}, limit=1000, budget=5_000_000))["data"]
            self.assertEqual(where["label"], "ks-mgmt-cl01")
            return {"label": where["label"], "members": {(r.get("id") or r.get("identifier")): r["name"] for r in ids}, "gone": 0}
        for q in self.ASKED:
            with mock.patch.object(scope, "members", members):
                line = first(ask(q))
            self.assertIn("범위(scope): ks-mgmt-cl01.", line, q)

    def test_a_plain_question_is_filtered_too(self):
        """Every cluster's VMs came out with no word about the name (#1188 QA r8)."""
        async def members(svc, where, kind):
            ids = _as_records((await svc.invoke_api("getResources", query={"resourceKind": kind}, limit=1000, budget=5_000_000))["data"])[:2]
            return {"label": where["label"], "members": {(r.get("id") or r.get("identifier")): r["name"] for r in ids}, "gone": 0}
        for q in ("ks-mgmt-cl01 VM 스왑 보여줘", "esx08 VM 스왑", "ks-mgmt-cl01 VM 벌룬", "ks-mgmt-cl01 VM 스왑 현황", "ks-mgmt-cl01 VM들 스왑", "ks-mgmt-cl01 VM co-stop"):
            with mock.patch.object(scope, "members", members):
                out = ask(q)
            self.assertIn("범위(scope): ", first(out), q)
            self.assertIn("그 밖의 조건으로 거르지 않았습니다", first(out), q)
            self.assertEqual(len([x for x in out["reply"].splitlines() if x.startswith("| ")]), 3, q)      # the head row and two VMs
            self.assertIn("범위로 거르지 않았습니다", first(ask(q)), q)      # members not read

    def test_members_not_read_says_not_filtered(self):
        for q in self.ASKED + ("esx08 VM memory balloon 추이",):
            line = first(ask(q))
            self.assertIn("범위로 거르지 않았습니다", line, q)
            self.assertIn(CURRENT, line, q)

    def test_an_object_of_the_kind_and_no_object(self):
        for q in ("esx08 호스트 swap 추이", "ks-mgmt-cl01 swap 추이"):
            self.assertNotIn("범위", first(ask(q)), q)
        self.assertEqual(ask("esx99 VM swap 추이").get("error"), "not_found")


class _BigOps:
    """n VMs on four hosts, two of them in each cluster; a VM's swap is its number. Lists come in pages, as Operations gives them."""

    def __init__(self, n, page_fails=0, name_fails=False):
        self.n, self.page_fails, self.name_fails = n, page_fails, name_fails

    @staticmethod
    def rec(rid, name, kind):
        return {"identifier": rid, "resourceKey": {"name": name, "resourceKindKey": kind, "adapterKindKey": "VMWARE"}}

    async def send(self, prepared):
        url, q = str(prepared.url), prepared.query or {}
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) and prepared.body else prepared.body

        def one(k):
            v = q.get(k)
            return v[0] if isinstance(v, list) else v
        vms = [self.rec(f"v{i}", f"vm-{i:04d}", "VirtualMachine") for i in range(self.n)]
        hosts = [self.rec(f"h{i}", f"esx{i + 1:02d}.lab", "HostSystem") for i in range(4)]
        if "relationships" in url:
            rid = url.split("/resources/")[1].split("/")[0]
            kids = {"c1": hosts[:2], "c2": hosts[2:]}.get(rid) or [v for i, v in enumerate(vms) if rid[0] == "h" and i % 4 == int(rid[1:])]
            return 200, {"resourceList": kids}, {}
        if "stats/latest" in url:
            return 200, {"values": [{"resourceId": r, "stat-list": {"stat": [{"statKey": {"key": body["statKey"][0]}, "timestamps": [1],
                                                                          "data": [float(r[1:])]}]}} for r in body["resourceId"]]}, {}
        names, kind, page, size = [x.lower() for x in q.get("name") or []], one("resourceKind"), int(one("page") or 0), int(one("pageSize") or 1000)
        if names and self.name_fails or self.page_fails and page >= self.page_fails:
            return 503, {"message": "busy"}, {}
        got = [r for r in vms + hosts + [self.rec("c1", "ks-mgmt-cl01", "ClusterComputeResource"), self.rec("c2", "ks-wld-cl02", "ClusterComputeResource")]
               if kind in (None, r["resourceKey"]["resourceKindKey"]) and (not names or any(x in r["resourceKey"]["name"].lower() for x in names))]
        return 200, {"resourceList": got[page * size:(page + 1) * size]}, {}


def big(q, **kw):
    client = _BigOps(**kw)
    cfg = R.Config(api_host="product", api_user="u", api_password="p", max_response_chars=2_800)
    R.paging.clear()
    with mock.patch.object(ToolService, "_catalog_for", _items):
        return asyncio.run(ToolService(cfg, R.S.lab_service(client).index, client).query(request=q))


class TestThousandsOfVms(unittest.TestCase):
    """The list was read to 1,000 and the scope matched against it: 1,500 VMs of a cluster read "전체 500개" (#1188 review)."""

    def test_a_scope_is_its_own_members(self):
        out = big("ks-wld-cl02 VM 스왑 많은 5개", n=3_000)
        self.assertIn("가상 머신 1500개의", first(out))
        self.assertIn("범위(scope): ks-wld-cl02.", first(out))
        self.assertIn("| vm-2999 | 2999.0 |", out["reply"])

    def test_every_page_is_read(self):
        out = big("VM 스왑", n=1_200)
        self.assertIn("가상 머신 1200개의", first(out))
        self.assertIn("값이 큰 순서로 놓은 전체", first(out))
        self.assertIn("| vm-1199 | 1199.0 |", out["reply"])

    def test_a_list_not_read_whole_says_so_and_claims_no_order(self):
        line = first(big("VM 스왑", n=1_200, page_fails=1))
        self.assertIn("목록을 500개까지만 읽었습니다(list not read whole)", line)
        self.assertNotIn("큰 순서", line)

    def test_a_name_not_filtered_by_is_said(self):
        for q, name, kw in (("ks-mgmt-cl01 VM 스왑", "ks-mgmt-cl01", {"name_fails": True}), ("ks-nosuch-cl9 VM 스왑", "ks-nosuch-cl9", {}),
                            ("ks-mgmt-cl01 과 ks-wld-cl02 VM 스왑", "ks-mgmt-cl01, ks-wld-cl02", {})):
            self.assertIn(f"'{name}' 범위로 거르지 않았습니다", first(big(q, n=40, **kw)), q)
        self.assertNotIn("거르지 않았습니다(not filtered by it)", first(big("이름에 vm-00 들어가는 VM 스왑", n=40)))


class TestTheSentenceAndTheField(unittest.TestCase):
    """The metric field and the sentence: as on main where the sentence has a metric, the field's exact key where it has none."""

    def line(self, q, metric, tool="ops_get_metric", name="esx08"):
        return first(ask(q, name, tool, metric))

    def test_the_sentences_metric_is_kept(self):
        for q, metric, word in (("esx08 CPU ready 추이", "mem|usage_average", "CPU ready"), ("esx08 CPU 사용률", "mem|usage_average", "CPU 사용률"), ("esx08 메모리 사용률 추이", "cpu|usage_average", "메모리 사용률"),
                                ("esx08 스왑 추이", "mem|usage_average", "Memory Swapped"), ("esx08 메모리 경합 추이", "mem|usage_average", "Memory Contention"), ("esx08 CPU ready 추이", "mem|consumed_average", "CPU ready")):
            self.assertIn(word, self.line(q, metric), q)
        for q in ("esx08 CPU 얼마야", "esx08 메모리 말고 CPU 추이", "esx08 CPU 추이"):
            self.assertIn("CPU", self.line(q, "mem|usage_average"), q)
            self.assertNotIn("esx08.rainbow.lab 메모리", self.line(q, "mem|usage_average"), q)

    def test_the_fields_exact_key(self):
        for q, metric, word in (("esx08 추이", "mem|usage_average", "메모리 사용률"), ("esx08 지난 7일", "cpu|readyPct", "CPU ready"), ("esx08 CPU 추이", "cpu|readyPct", "CPU ready"),
                                ("esx08 메모리 추이", "mem|consumed_average", "메모리 사용량(호스트 점유)"), ("esx08 메모리 사용량 추이", "mem|consumed_average", "메모리 사용량(호스트 점유)"),
                                ("esx08 지난 7일 히트맵", "mem|usage_average", "메모리 사용률 히트맵"), ("esx08 추이", "memory", "메모리 사용률")):
            self.assertIn(word, self.line(q, metric), (q, metric))

    def test_a_ranking_inside_the_named_scope_says_its_unit(self):
        for metric, word in (("mem|usage_average", "사용률"), ("mem|consumed_average", "top 5")):
            seen = {}

            async def topn(svc, request, stat_key, *_a, **_k):
                seen.update(request=request, key=stat_key)
                return {"ok": True, "reply": "ranked"}
            with mock.patch.object(ToolService, "_topn_query", topn):
                ask("VM top 5 지난 7일", "ks-mgmt-cl01", "ops_get_metric", metric)
            self.assertEqual(seen["key"], metric)
            self.assertIn(word, seen["request"])                       # without it a VM memory ranking is in KB

    def test_quotes_are_no_names(self):
        for q, word in (("'esx08 메모리 추이' 보여줘", "메모리"), ('esx08 "메모리 평균" 추이', "메모리"), ('"esx08 메모리 경합 추이" 알려줘', "Memory Contention")):
            self.assertIn(word, first(ask(q)), q)


class TestEveryWayOfAskingGivesOneAnswer(unittest.TestCase):
    """The model asks "VM 스왑 추이" as ops_get_metric(metric="swap") with no name; that was no_metric while ops_query answered (159, 12-24)."""
    # said, the field in English, in Korean, as a statKey, the item
    METRICS = (("스왑", "VM swap", "스왑", "mem|swapped_average", "mem|swapped_average"), ("벌룬", "balloon", "벌룬", "mem|vmmemctl_average", "mem|vmmemctl_average"),
               ("메모리 경합", "memory contention", "메모리 경합", "mem|host_contentionPct", "mem|host_contentionPct"),
               ("CPU 경합", "CPU contention", "경합", "cpu|capacity_contentionPct", "cpu|capacity_contentionPct"), ("co-stop", "co-stop", "코스톱", "cpu|costopPct", "cpu|costopPct"),
               ("메모리 압축", "memory compression", "압축", "mem|compressed_average", "mem|compressed_average"))
    KINDS = {"VM": "가상 머신", "호스트": "호스트", "클러스터": "클러스터"}
    ASKED = ("VM {} 추이", "호스트 {} 추이", "클러스터 {} 추이", "{} 추이 VM", "월요일부터 어제까지 VM {} 추이", "VM {} 지난 7일", "VM별 {}", "이 클러스터 {} 추이", "ks-mgmt-cl01 호스트 {} 추이", "esx08 VM {} 추이",
             "esx08 {} 추이", "esx08 {}", "esx08 {} 얼마야")

    @classmethod
    def setUpClass(cls):
        lab = R.S.lab_service(R._Daily())                          # one server for the whole grid
        cfg = R.Config(api_host="product", api_user="u", api_password="p", max_response_chars=2_800)
        cls.service = ToolService(cfg, lab.index, lab.client)
        cls.tools = asyncio.run(server.build_server(cfg, lab.index, lab.client).get_tools())

    def ask(self, tool, q, **more):
        R.paging.clear()
        with mock.patch("time.time", return_value=R.S.NOW / 1000.0), mock.patch.object(ToolService, "_catalog_for", _items), \
                mock.patch.object(ToolService, "_catalog_values", _values):
            out = asyncio.run(self.service.query(request=q) if tool == "ops_query" else self.tools[tool].fn(request=q, **more))
        return out if isinstance(out, dict) else json.loads(out)

    def test_the_grid(self):
        for said, english, korean, key, item in self.METRICS:
            for shape in self.ASKED:
                q = shape.format(said)
                whole = self.ask("ops_query", q)
                self.assertEqual((whole.get("used") or {}).get("attributes"), [item], q)
                kind = next((ko for w, ko in self.KINDS.items() if w in q), "호스트")
                self.assertIn(kind, first(whole), q)
                for field in (english, korean, key, "CPU 사용률", "mem|usage_average"):
                    for tool, more in (("ops_get_metric", {}), ("ops_top_n", {"kind": "HostSystem" if kind == "호스트" else "VirtualMachine"})):
                        if tool == "ops_top_n" and field in ("CPU 사용률", "mem|usage_average"):
                            continue                               # a ranking by a metric it knows is ranked, as on main
                        self.assertEqual(self.ask(tool, q, metric=field, **more).get("reply"), whole["reply"], (tool, q, field))
                    if q.startswith("esx08") and "VM" not in q:
                        self.assertEqual(self.ask("ops_get_metric", q, metric=field, name="esx08").get("reply"), whole["reply"], ("name", q, field))

    def test_the_field_alone_names_it(self):
        for field, item in (("swap", "Swap"), ("VM swap", "Swap"), ("스왑", "Swap"), ("balloon", "Balloon"), ("메모리 경합", "Memory Contention"), ("CPU contention", "CPU Contention")):
            for tool, more in (("ops_get_metric", {}), ("ops_top_n", {"kind": "VirtualMachine"})):
                line = first(self.ask(tool, "VM 추이", metric=field, **more))
                self.assertIn("가상 머신", line, (tool, field))
                self.assertIn(item, line, (tool, field))

    def test_a_ranking_is_every_value_largest_first(self):
        """Every value, largest first (manager 12-24): no count, no condition, no name left out and no low side, and the line says so."""
        async def values(svc, objs, picked):                       # one with no value, the rest 10, 20, ... in name order
            names = sorted(objs, key=lambda rid: objs[rid])
            return {rid: {} if i == 0 else {a["key"]: 10 * i for a in picked} for i, rid in enumerate(names)}
        with mock.patch(__name__ + "._values", values):
            for q in ("VM 스왑 상위 2개", "VM 스왑 하위 2개", "스왑 많이 쓰는 VM", "메모리 경합 높은 VM 2개", "메모리 부족으로 스왑 많은 VM 2개",
                      "prod-web-01 빼고 VM 스왑", "prod-web-01 빼고 스왑 상위 1개 VM", "prod-web-01 은 빼줘 VM 스왑"):
                whole = self.ask("ops_query", q)
                self.assertEqual([x.split("|")[2].strip() for x in whole["reply"].splitlines()[4:] if x.startswith("|")], ["30", "20", "10", "-"], q)
                self.assertIn("값이 큰 순서로 놓은 전체이며, 조건으로 거르지 않았습니다(largest first, not filtered)", first(whole), q)
                self.assertNotIn("순위: 현재 값", first(whole), q)
                # the calls 159's model makes: the metric in words, then memory usage when that was refused
                for tool, more in (("ops_get_metric", {"metric": "swap usage"}), ("ops_top_n", {"metric": "swap usage", "kind": "VirtualMachine"}),
                                   ("ops_top_n", {"metric": "memory", "kind": "VirtualMachine", "top": 5}), ("ops_top_n", {"metric": "메모리 사용률", "kind": "VirtualMachine"})):
                    self.assertEqual(self.ask(tool, q, **more).get("reply"), whole["reply"], (tool, q, more))

    def test_two_metrics_under_one_degree_are_two_columns(self):
        for q, keys in (("CPU 와 스왑 높은 VM 5개", ["cpu", "swap"]), ("VM CPU, 스왑 상위 5개", ["cpu", "swap"]), ("디스크와 스왑 높은 VM", ["disk", "swap"]),
                        ("CPU 사용률과 스왑 높은 VM 5개", ["cpu", "swap"]), ("CPU 사용률, 스왑 상위 5개 VM", ["cpu", "swap"]), ("CPU 스왑 높은 VM 5개", ["cpu", "swap"]),
                        ("스왑과 CPU 높은 VM 5개", ["swap", "cpu"]), ("CPU, 메모리, 스왑 높은 VM 5개", ["cpu", "mem|usage", "swap"]),
                        ("메모리와 스왑 높은 VM 5개", ["mem|usage", "swap"]), ("CPU 와 벌룬 많은 VM", ["cpu", "vmmemctl"]), ("CPU 높고 스왑 높은 VM 5개", ["cpu", "swap"])):
            for tool, more in (("ops_query", {}), ("ops_get_metric", {"metric": "swap"}), ("ops_get_metric", {"metric": "CPU"}),
                               ("ops_top_n", {"metric": "swap"}), ("ops_top_n", {"metric": "CPU usage", "kind": "VirtualMachine"})):
                out = self.ask(tool, q, **more)
                got = (out.get("used") or {}).get("attributes") or []
                self.assertEqual(len(got), len(keys), (tool, q, out.get("error")))
                self.assertTrue(all(k in g for k, g in zip(keys, got)), (tool, q, got))
                self.assertIn("조건으로 거르지 않았습니다", first(out), (tool, q))

    def table(self, items, value, request, n=125, cap=2_000, unread=(), unread_keys=(), **more):
        lab = R.S.lab_service(R._Daily())
        svc = ToolService(R.Config(api_host="product", api_user="u", api_password="p", max_response_chars=cap), lab.index, lab.client)
        picked = [a for key in items for a in ITEMS if a["key"] == key]
        objs = {f"v{i}": f"vm-{i:04d}" for i in range(n)}
        values = _CatalogValues((rid, {a["key"]: v for a in picked for v in [value(int(rid[1:]), a["key"])] if v is not None}) for rid in objs)
        values.failed.update((rid, key) for rid in unread for key in (unread_keys or items))
        R.paging.clear()
        return svc, svc._catalog_reply("가상 머신", objs, picked, values, None, request=request, **more)

    @staticmethod
    def rows(out):
        return [[c.strip() for c in x.strip("|").split("|")] for x in out["reply"].splitlines() if x.startswith("| vm-")]

    def test_a_cut_table_is_the_head_of_the_whole_order(self):
        """159 12-24: shown 54 of 125 VMs in name order, the model named its own "top 5" out of those."""
        svc, out = self.table(["mem|swapused_average"], lambda i, _key: float(i * 37 % 125), "VM 스왑 상위 5개 보여줘")
        got, pages = self.rows(out), 1
        self.assertLess(len(got), 125)
        self.assertLessEqual(wire_len(out), 2_000)
        self.assertNotIn("일부", first(out))
        self.assertIn("가장 작은 값은 이어보기의 끝쪽에 있습니다", first(out))
        while len(got) < 125:
            out = asyncio.run(svc.query(request="나머지 보여줘"))
            self.assertIn("값이 큰 순서", first(out))
            got, pages = got + self.rows(out), pages + 1
            self.assertLess(pages, 9)
        self.assertEqual([float(r[1]) for r in got], [float(v) for v in range(124, -1, -1)])

    def test_the_order_of_ties_missing_and_unread(self):
        def value(i, _key):
            return {0: None, 1: 5.0, 2: 9.0, 3: 5.0, 4: None, 5: 0.0}[i]
        _svc, out = self.table(["mem|swapused_average"], value, "스왑 적은 VM 3개", n=6, unread={"v4"})
        self.assertEqual([r[0][-1] for r in self.rows(out)], ["2", "1", "3", "5", "0", "4"])
        self.assertIn("1개는 값을 읽지 못했습니다(not read)", first(out))
        self.assertIn("순서에서 빠져", first(out))
        self.assertIn("값이 큰 순서로 놓은 전체", first(out))      # the low side is not applied, and the line says which way it is

    def test_the_other_column_unread_leaves_the_order(self):
        """Only the column it is ordered by takes a VM out of the order (#1188 QA)."""
        both = ["cpu|usage_average", "mem|swapused_average"]
        for key, said in (("cpu|usage_average", False), ("mem|swapused_average", True)):
            _svc, out = self.table(both, lambda i, k, key=key: None if i == 5 and k == key else float(i), "CPU 와 스왑 높은 VM", n=6, unread={"v5"}, unread_keys=[key])
            self.assertIn("1개는 값을 읽지 못했습니다(not read)", first(out), key)
            self.assertEqual("순서에서 빠져" in first(out), said, key)
            self.assertEqual([r[0] for r in self.rows(out)].index("vm-0005"), 5 if said else 0, key)
            self.assertEqual(out["reply"].count("| 읽지 못함 |"), 1, key)
            self.assertNotIn("끝쪽에", first(out), key)                # not cut

    def test_the_column_it_is_ordered_by(self):
        def value(i, key):
            return float(i if key.startswith("mem|swap") else 100 - i if "contention" in key else 50 - i)
        for items, q, want, top in ((["cpu|usage_average", "mem|swapused_average"], "CPU 와 스왑 높은 VM", "Swap Used (KB)", "vm-0009"),
                                    (["mem|host_contentionPct", "mem|swapused_average"], "메모리 경합과 스왑 높은 VM", "Memory Contention (%)", "vm-0000"),
                                    (["mem|host_contentionPct", "mem|swapused_average"], "스왑과 메모리 경합 높은 VM", "Swap Used (KB)", "vm-0009"),
                                    (["mem|host_contentionPct", "cpu|capacity_contentionPct"], "CPU 와 메모리 경합 높은 VM", "CPU Contention (%)", "vm-0000")):
            _svc, out = self.table(items, value, q, n=10)
            self.assertIn(f"{want} 값이 큰 순서로 놓은 전체", first(out), q)
            self.assertEqual(self.rows(out)[0][0], top, q)

    def test_not_ordered_is_not_called_ordered(self):
        for more, items, q in (({"whole": False}, ["mem|swapused_average"], "VM 스왑 상위 5개"), ({}, ["cpu|usage_average"], "CPU 높은 VM top 5 경합 있어?")):
            _svc, out = self.table(items, lambda i, _key: float(i), q, **more)
            self.assertNotIn("큰 순서", first(out), q)
            self.assertIn(f"일부({len(self.rows(out))}/125)라 상위·하위를 여기서 고를 수 없습니다", first(out), q)
            self.assertEqual(self.rows(out)[0][0], "vm-0000", q)

    def test_a_value_not_read_is_not_a_missing_one(self):
        """A failed batch was counted as "no value" (#1188 QA P2-2)."""
        real = ToolService.invoke_api

        def failing(from_batch):
            seen = []

            async def invoke(svc, op_id, *args, **kw):
                if "stats_latest" not in op_id:
                    return await real(svc, op_id, *args, **kw)
                seen.append(op_id)
                if len(seen) > from_batch:
                    return {"ok": False, "status": 500, "error": "http_error", "data": {"message": "internal"}}
                return {"ok": True, "status": 200, "data": {"values": [
                    {"resourceId": rid, "stat-list": {"stat": [{"data": [5.0]}]}} for rid in kw["body"]["resourceId"]]}}
            return invoke
        lab = R.S.lab_service(R._Daily())
        svc = ToolService(R.Config(api_host="product", api_user="u", api_password="p", max_response_chars=9_000), lab.index, lab.client)
        swap = [a for a in ITEMS if a["key"] == "mem|swapused_average"]
        objs = {f"v{i}": f"vm-{i:03d}" for i in range(105)}
        with mock.patch.object(ToolService, "invoke_api", failing(1)):
            values = asyncio.run(svc._catalog_values(objs, swap))
        self.assertEqual(values.unread, {f"v{i}" for i in range(100, 105)})
        out = svc._catalog_reply("가상 머신", objs, swap, values, None, request="스왑 높은 VM 5개")
        self.assertIn("5개는 값을 읽지 못했습니다(not read)", first(out))
        with mock.patch.object(ToolService, "invoke_api", failing(0)), mock.patch.object(ToolService, "_catalog_for", _items):
            R.paging.clear()
            out = asyncio.run(svc.query(request="VM 스왑"))
        self.assertEqual(out.get("error"), "read_failed", out)
        self.assertIn("값이 없다는 뜻이 아닙니다", out["suggested_reply"])

    def test_a_contention_beside_another_resource_is_not_a_pair(self):
        """The CPU of "CPU 경합" was lost and memory contention answered (#1188 QA r8)."""
        seen = []

        async def topn(svc, request, stat_key, kind, *_a, **_k):
            seen.append(stat_key)
            return {"ok": True, "reply": "ranked"}
        with mock.patch.object(ToolService, "_topn_query", topn):
            for tool, q, more in (("ops_query", "CPU 경합과 메모리 사용률 높은 호스트 top 5", {}), ("ops_query", "CPU 경합과 메모리 높은 VM", {}),
                                  ("ops_get_metric", "CPU 경합과 메모리 높은 VM", {"metric": "cpu contention"}),
                                  ("ops_top_n", "CPU 경합과 메모리 사용률 높은 호스트 5대", {"metric": "cpu contention"})):
                seen.clear()
                self.ask(tool, q, **more)
                self.assertEqual([k.split("|")[0] for k in seen], ["mem"], (tool, q))      # main's ranking by memory usage
        out = self.ask("ops_query", "CPU 경합과 디스크 많이 쓰는 VM")
        self.assertFalse([k for k in out["used"]["attributes"] if "contention" in k], out["used"])
        self.assertIn("경합 은(는) 이 답에 없음", first(out))
        for q, keys in (("메모리 경합과 스왑 높은 호스트", ("mem|host_contention", "swap")), ("CPU 경합과 스왑 높은 VM", ("cpu|capacity_contention", "swap")),
                        ("CPU 코스톱과 메모리 높은 VM", ("costop", "mem|usage"))):
            got = self.ask("ops_query", q)["used"]["attributes"]
            self.assertTrue(len(got) == 2 and all(k in g for k, g in zip(keys, got)), (q, got))

    def test_a_degree_of_its_own_is_the_usage(self):
        for q in ("메모리 높고 CPU 경합 높은 VM 5개", "CPU 높고 메모리 경합 높은 VM"):
            out = self.ask("ops_query", q)
            self.assertFalse([k for k in out["used"]["attributes"] if "contention" in k], (q, out["used"]))      # main's two usages
            self.assertIn("경합 은(는) 이 답에 없음", first(out), q)
        self.assertEqual(self.ask("ops_query", "메모리와 CPU 경합 높은 VM 5개")["used"]["attributes"], ["mem|host_contentionPct", "cpu|capacity_contentionPct"])

    def test_a_long_list_does_not_hold_the_gateway(self):
        svc, words = R.S.lab_service(R._Daily()), ["cpu", "메모리", "디스크", "네트워크"]
        for sep in (", ", " 와 ", " / ", ",", ", 그리고 "):
            q = sep.join(words[i % 4] for i in range(40)) + " 보여줘"
            t = time.perf_counter()
            svc._joint_metrics(q)
            svc._contention_beside(q)
            self.assertLess(time.perf_counter() - t, 1.0, sep)
        self.assertEqual(svc._joint_metrics("cpu, 및 스왑 높은 vm"), ["cpu", "스왑"])

    def test_a_name_with_nothing_before_its_dot(self):
        svc = R.S.lab_service(R._Daily())
        self.assertEqual(svc._without_own_name("CPU 추이", ".swap-01"), "CPU 추이")

    def test_what_is_no_pair_stays(self):
        self.assertEqual(self.ask("ops_query", "CPU 와 메모리 경합 높은 호스트")["used"]["attributes"], ["mem|host_contentionPct", "cpu|capacity_contentionPct"])
        self.assertEqual(len(self.ask("ops_query", "메모리 부족으로 스왑 많은 VM 5개")["used"]["attributes"]), 1)
        svc = R.S.lab_service(R._Daily())
        for q in ("스왑이 많은 vm 메모리 추이", "cpu, 스왑 추이", "cpu 와 메모리 높은 vm 5개", "디스크 압축 높은 vm", "스왑 때문에 메모리 높은 vm 5개", "cpu 와 스왑 높은 vm 의 메모리 추이"):
            self.assertEqual(svc._joint_metrics(q), [], q)

    def test_every_table_of_many_says_how_it_is_ordered(self):
        """No word list decides it (#1188 QA r8): "내림차순", "1등" and "스왑 쓰는 VM 있어?" were missed by one."""
        said = "값이 큰 순서로 놓은 전체이며, 조건으로 거르지 않았습니다(largest first, not filtered)"
        for q in ("VM 스왑 1GB 넘는 거 보여줘", "스왑 0 초과 VM", "호스트 cpu contention 5% 초과", "VM 스왑 내림차순", "스왑 정렬해서 보여줘 VM", "스왑 1등 VM",
                  "스왑 있는 VM만", "스왑 쓰는 VM 있어?", "호스트별 스왑", "VM 스왑", "스왑 높은 VM 지난 7일", "VM 스왑 추이", "호스트 메모리 경합 추이"):
            self.assertIn(said, first(self.ask("ops_query", q)), q)
        for q in ("esx08 스왑 추이", "esx08 스왑", "VM CPU", "호스트 상태"):
            line = first(self.ask("ops_query", q))
            self.assertNotIn(said, line, q)
            self.assertNotIn("큰 순서", line, q)

    def test_the_other_resources_ranking_stays(self):
        for q, metric in (("스왑 때문에 메모리 높은 VM 5개", "swap"), ("메모리 많이 쓰는 VM 5개 스왑 말고", "swap"), ("VM 메모리 상위 5개", "memory")):
            seen = {}

            async def topn(svc, request, stat_key, kind, *_a, **_k):
                seen["key"] = stat_key
                return {"ok": True, "reply": "ranked"}
            for tool, more in (("ops_get_metric", {}), ("ops_top_n", {"kind": "VirtualMachine"})):
                seen.clear()
                with mock.patch.object(ToolService, "_topn_query", topn):
                    self.ask(tool, q, metric=metric, **more)
                self.assertTrue(seen.get("key", "").startswith("mem|"), (tool, q, seen))

    def test_the_field_beside_another_resource(self):
        for q in ("esx08 메모리, 스왑 추이", "esx08 메모리 부족 때문에 스왑 추이", "esx08 CPU, swap 추이", "esx08 memory trend with swap", "호스트 스왑, 메모리 지난 7일"):
            out = self.ask("ops_get_metric", q, metric="swap")
            self.assertTrue(any("swap" in k for k in out["used"]["attributes"]), q)
            self.assertNotIn("이 답에 없음", first(out), q)
            if q.startswith("esx08"):
                self.assertEqual(self.ask("ops_get_metric", q, metric="swap", name="esx08")["reply"], out["reply"], q)
        listed = self.ask("ops_get_metric", "VM CPU, 메모리, 스왑 사용률", metric="swap")["used"]["attributes"]
        self.assertEqual({k.split("|")[0] for k in listed}, {"cpu", "mem"})
        self.assertEqual(len(listed), 3)                              # each resource listed keeps its column
        self.assertIn("네트워크 사용량", first(self.ask("ops_get_metric", "esx08 네트워크 추이", metric="net")))
        out = self.ask("ops_get_metric", "esx08 메모리, 스왑 추이", metric="memory")
        self.assertIn("메모리 사용률", first(out))
        self.assertIn("스왑", first(out))                             # said to be left out
        self.assertIn("메모리 사용률", first(self.ask("ops_get_metric", "esx08 메모리 추이 스왑 말고", metric="swap")))

    def test_a_named_clusters_ranking_says_so_too(self):
        line = first(self.ask("ops_get_metric", "VM 스왑 상위 5개", metric="swap", name="ks-mgmt-cl01"))
        self.assertIn("조건으로 거르지 않았습니다", line)
        self.assertIn("조건으로 거르지 않았습니다", first(self.ask("ops_get_metric", "VM 스왑 1GB 넘는 거", metric="swap", name="ks-mgmt-cl01")))

    def test_other_fields_keep_mains_routes(self):
        """The nameless field stopped 101 sentences main answers before their route or the catalogue (#1188 QA)."""
        for q, metric in (("VM 목록", "name"), ("호스트 상태", "status"), ("VM CPU", "cpu"), ("호스트 네트워크 드라이버", "driver"), ("VM 메모리", "memory")):
            out = self.ask("ops_get_metric", q, metric=metric)
            self.assertNotIn(out.get("error"), ("no_metric", "no_match"), (q, metric))
        self.assertIn("Network Driver", first(self.ask("ops_get_metric", "호스트 네트워크 드라이버", metric="driver")))
        self.assertNotIn("CPU", first(self.ask("ops_get_metric", "호스트 esx08 사용 추세", metric="memory contention")))
        self.assertEqual(self.ask("ops_get_metric", "호스트 esx08 추이", metric="fan speed").get("error"), "no_metric")

    def test_a_column_that_is_there_is_not_called_missing(self):
        self.assertIn("스왑", first(self.ask("ops_get_metric", "esx08 메모리, 스왑 추이", metric="memory", name="esx08")))
        for q in ("esx08 메모리, 스왑 추이", "esx08 CPU 추이"):
            out = self.ask("ops_get_metric", q, metric="swap", name="esx08")
            if any("swap" in k for k in (out.get("used") or {}).get("attributes") or []):
                self.assertNotIn("이 답에 없음", first(out), q)


class TestAPointerWithNoObject(unittest.TestCase):
    class Two(R._Daily):
        inventory = [("c1", "ks-mgmt-cl01", "ClusterComputeResource", "VMWARE"), ("c2", "ks-prod-cl02", "ClusterComputeResource", "VMWARE"), ("h8", "esx08.rainbow.lab", "HostSystem", "VMWARE"),
                     ("h9", "esx09.rainbow.lab", "HostSystem", "VMWARE"), ("v1", "prod-web-01", "VirtualMachine", "VMWARE"), ("v2", "prod-db-02", "VirtualMachine", "VMWARE")]

    def test_which_one_is_asked_before_the_catalogue(self):
        """The table of every host was the answer to "이 호스트 스왑 추이" (#1188 QA, third round); main asked which one."""
        with mock.patch.object(R, "_Daily", self.Two):
            for q, kind in (("이 호스트 스왑 추이", "호스트"), ("이 VM net 추이", "VM"), ("이 클러스터 스왑", "클러스터"), ("그 호스트 벌룬", "호스트"), ("이 VM 스왑 추이", "VM"), ("this host swap trend", "호스트")):
                for tool, metric in (("", ""), ("ops_get_metric", "net" if "net" in q else "swap")):
                    out = ask(q, "", tool, metric)
                    self.assertEqual(out.get("error"), "no_match", (tool, q))
                    self.assertIn(f"어느 {kind} 인지 이름을 붙여", out["suggested_reply"], (tool, q))

    def test_the_only_one_of_its_kind_is_not_asked_for(self):
        for q in ("이 클러스터 스왑 추이", "이 호스트 스왑"):
            self.assertIn("1개의 Memory Swapped (KB)", first(ask(q)), q)

    def test_a_named_one_and_all_of_a_kind_are_answered(self):
        for q, name in (("이 호스트 스왑 추이", "esx08"), ("호스트 스왑 추이", ""), ("호스트별 스왑", ""), ("esx08 스왑 추이", "")):
            self.assertIn("Memory Swapped (KB)", first(ask(q, name)), q)


class TestTheNameDoesNotChooseTheMetric(unittest.TestCase):
    """The same question of "web-01" and of an object whose name holds a metric word picks the same metric (#1188, Codex four times)."""
    NAMES = ("swap-out-01", "swapin-01", "swap-in", "cpu-ready-01", "cpu-01", "cpu_usage_vm", "balloon-vm", "balloon01", "mem|x", "db|prod", "메모리-db", "메모리백업", "디스크서버", "스왑-01", "백업스왑",
             "디비경합", "로그압축", "net01", "net-usage-01", "network-vm", "gpu-node-1", "contention-test", "co-stop-01", "iowait-7", "latency-01", "bios-01", "ready-vm", "memory-contention-db", "네트워크-1",
             "swap-out-01.rainbow.lab", "백업스왑.rainbow.lab", "swap node 1", "디비 경합 서버", "CPU 서버", "cpu.lab", "cpu.usage.lab", "mem.usage.lab", "swap.lab")
    ASKED = ("BIOS 버전", "CPU 추이", "메모리 추이", "스왑 추이", "메모리 경합", "현재 메모리", "상태", "네트워크 추이", "swap out 추이", "추이")
    MORE = [dict(key="hardware|biosVersion", name="Hardware|BIOS Version", unit="", type="prop"), dict(key="cpu|readyPct", name="CPU|Ready", unit="%", type="stat")]

    @classmethod
    def setUpClass(cls):
        cls.client = R._Daily()                                   # one server for them all: building it is most of the time
        lab = R.S.lab_service(cls.client)
        cfg = R.Config(api_host="product", api_user="u", api_password="p", max_response_chars=2_800)
        cls.service = ToolService(cfg, lab.index, lab.client)
        cls.tool = staticmethod(asyncio.run(server.build_server(cfg, lab.index, lab.client).get_tools())["ops_get_metric"].fn)

    def picked(self, name, q, tool, field=""):
        self.client.inventory = [("n1", name, "VirtualMachine", "VMWARE")]
        R.paging.clear()
        with mock.patch("time.time", return_value=R.S.NOW / 1000.0), mock.patch.object(ToolService, "_catalog_for", _items), \
                mock.patch.object(ToolService, "_catalog_values", _values), mock.patch(__name__ + ".ITEMS", ITEMS + self.MORE):
            self.service._last_metric = None
            out = asyncio.run(self.tool(name=name, request=q, metric=field) if tool else self.service.query(request=q, name=name))
        out = out if isinstance(out, dict) else json.loads(out)
        used = out.get("used") or {}
        line = first(out)
        for said in sorted({name, name.replace("|", "/"), name.split(".")[0]}, key=len, reverse=True):
            if said in line:
                line = line.replace(said, "N", 1)
                break
        return out.get("error") or "ok", used.get("statKey"), used.get("attributes"), "" if out.get("error") else line

    def test_as_for_web_01(self):
        for tool in ("", "ops_get_metric"):
            for q in self.ASKED:
                want = self.picked("web-01", f"web-01 {q}", tool)
                for name in self.NAMES:
                    self.assertEqual(self.picked(name, f"{name} {q}", tool), want, (tool, name, q))

    def test_a_particle_a_short_name_and_a_field_that_is_no_name(self):
        want = self.picked("web-01", "web-01 메모리 추이", "ops_get_metric")
        for name, q in (("백업스왑", "백업스왑의 메모리 추이"), ("백업스왑.rainbow.lab", "백업스왑 메모리 추이"), ("백업스왑", "메모리 추이"), ("메모리", "메모리 추이")):
            self.assertEqual(self.picked(name, q, "ops_get_metric"), want, (name, q))
        for name in ("cpu.lab", "cpu.usage.lab", "mem.usage.lab", "swap.lab", "메모리.lab"):          # the first part is a metric word
            for q in ("CPU 추이", "메모리 추이", "스왑 추이", "메모리 경합"):
                for field in ("", "mem|usage_average", "cpu|usage_average"):
                    self.assertEqual(self.picked(name, q, "ops_get_metric", field), self.picked("web-01.lab", q, "ops_get_metric", field), (name, q, field))
        for q, name, item in (("esx08 메모리스왑 추이", "esx08", "Memory Swapped"), ("가상머신스왑 추이", "", "Memory Swapped"), ("호스트스왑 추이", "", "Memory Swapped")):
            self.assertIn(item, first(ask(q, name)), q)

    def test_the_host_of_a_stat_key_is_no_kind(self):
        self.assertEqual(self.picked("web-01", "web-01 추이", "ops_get_metric", "mem|host_contentionPct")[2], ["mem|host_contentionPct"])
        class Lab(R._Daily):
            inventory = [("n1", "web-01", "VirtualMachine", "VMWARE"), ("h1", "esx08.rainbow.lab", "HostSystem", "VMWARE")]
        with mock.patch.object(R, "_Daily", Lab):
            self.assertIn("가상 머신 1개의", first(ask("web-01 추이", "web-01", "ops_get_metric", "mem|host_contentionPct")))


class TestTheWayOfASwap(unittest.TestCase):
    VOCAB = frozenset().union(*(catalog.tokens(a["name"]) for a in ITEMS))

    def pick(self, q, items=ITEMS):
        vocab = frozenset().union(*(catalog.tokens(a["name"]) for a in items))
        return [a["name"] for a in catalog.match(items, catalog.query_groups(q, vocab, strip=["esx08"]))[0]]

    def test_in_and_out_find_their_own(self):
        for q in ("esx08 스왑인 추이", "esx08 스왑 인 추이", "esx08 swap in 추이", "esx08 swapin 추이", "esx08 swap-in rate"):
            self.assertEqual(self.pick(q), ["Memory|Swap In Rate"], q)
        for q in ("esx08 스왑아웃 추이", "esx08 swap out 추이", "esx08 스왑아웃률은"):
            self.assertEqual(self.pick(q), ["Memory|Swap Out Rate"], q)

    def test_a_kind_without_it_does_not_answer_swapped(self):
        self.assertEqual(self.pick("esx08 스왑인 추이", [a for a in ITEMS if "Rate" not in a["name"]]), [])

    def test_plain_swap_and_a_preposition_have_no_way(self):
        for q in ("esx08 스왑 추이", "esx08 스왑인지 추이", "show swap in esx08 trend", "esx08 swap in the last 7 days"):
            self.assertNotIn("Rate", " ".join(self.pick(q)), q)
            self.assertTrue(self.pick(q), q)


class TestTheMetricFieldOnTheSentencesRoute(unittest.TestCase):
    def test_a_heatmap_is_drawn_for_the_field(self):
        self.assertIn("메모리 사용률 히트맵", first(ask("esx08 지난 7일 히트맵", "esx08", "ops_get_metric", "mem|usage_average")))

    def test_a_ranking_inside_the_named_scope(self):
        """name=<cluster> + "VM top 5": with the known key hidden from the routes the cluster's own trend was the answer (Codex)."""
        for key in ("mem|usage_average", "mem|consumed_average", "cpu|usage_average"):
            seen = {}

            async def topn(svc, request, stat_key, kind, *_a, **_k):
                seen.update(key=stat_key, kind=kind, request=request)
                return {"ok": True, "reply": "ranked"}
            with mock.patch.object(ToolService, "_topn_query", topn):
                out = ask("VM top 5", "ks-mgmt-cl01", "ops_get_metric", key)
            self.assertEqual((out.get("reply"), seen["kind"]), ("ranked", "VirtualMachine"), key)
            self.assertEqual(seen["key"].split("|")[0], key.split("|")[0])
            self.assertIn("ks-mgmt-cl01", seen["request"])
            if key == "mem|consumed_average":
                self.assertEqual(seen["key"], key)

    def test_a_key_that_reads_as_another_is_asked_back(self):
        self.assertEqual(ask("esx08 지난 7일 히트맵", "esx08", "ops_get_metric", "mem|consumed_average").get("error"), "metric_unknown")


if __name__ == "__main__":
    unittest.main()
