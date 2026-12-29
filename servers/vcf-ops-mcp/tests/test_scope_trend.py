"""2026-10-21 159 bvx-merged 의 두 질문(관리자 요청, B 리뷰 필요) -- overall.py, scope.py.

1. "전체적인 리소스 사용량(CPU, Memory) 추이를 보여줘" 가 "특정 클러스터, 호스트 또는 VM 을 지정해 달라" 로 끝났다.
   세 tool 모두 경로가 없었다(ops_top_n no_metric, ops_get_metric 은 이름 필요, ops_query 는 엉뚱한 API).
2. "ks-mgmt-cl01 에서 작동중인 VM 중에서 가장 사용률이 높은 VM top 5" 가 클러스터·"작동중인" 을 버리고 VM 전부로
   순위를 매겼고, 대상 줄 "대상(Objects) VM 66개 (전체 78개 중 12개 제외, no data) (없어진 객체 11개 제외,
   NOT_EXISTING)" 은 78·11 의 관계가 읽히지 않았다.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_scope_trend
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from product_mcp import overall, scope                    # noqa: E402
from product_mcp.config import Config                     # noqa: E402
from product_mcp.spec_index import ApiIndex               # noqa: E402
from product_mcp.tools import ToolService, wire_len       # noqa: E402
from test_smoke import pin_clock_kst                      # noqa: E402

SPEC_PATH = os.path.join(os.path.dirname(__file__), "..", "specs", "vcf-ops.json")
NOW = int(time.time() * 1000)


def two_weeks(last: float, this: float):
    """Hourly points (stamped at the bucket's end) from last Monday 00:00 KST to now: `last` in last week, `this` since."""
    now = int(time.time() * 1000)
    days = (now + 9 * 3_600_000) // 86_400_000
    monday = (days - (days + 3) % 7) * 86_400_000 - 9 * 3_600_000          # epoch day 0 was a Thursday
    return [(t, this if t > monday else last) for t in range(monday - 7 * 86_400_000 + 3_600_000, now + 1, 3_600_000)]


def res(i, name, kind, gone=False):
    return {"identifier": i, "resourceKey": {"name": name, "resourceKindKey": kind, "adapterKindKey": "VMWARE"},
            "resourceStatusStates": [{"resourceState": "NOT_EXISTING" if gone else "STARTED"}]}


class Lab:
    """두 클러스터. ks-mgmt-cl01(c1) = esx08(h1)·esx09(h2), ks-prod-cl02(c2) = esx10(h3).
    VM: c1 에 켜진 v1·v2·v3, 꺼진 v4, 데이터 없는 v5, 없어진 v9. c2 에 CPU 가 가장 높은 v7."""

    def __init__(self, clusters=("c1", "c2"), power=True):
        cl = {"c1": res("c1", "ks-mgmt-cl01", "ClusterComputeResource"),
              "c2": res("c2", "ks-prod-cl02", "ClusterComputeResource")}
        self.vms = {"h1": [res("v1", "ks-ops", "VirtualMachine"), res("v2", "bvx-mcp", "VirtualMachine"),
                           res("v4", "old-off", "VirtualMachine")],
                    "h2": [res("v3", "ks-vsp-d229f", "VirtualMachine"), res("v5", "no-data", "VirtualMachine"),
                           res("v9", "brcm-mcp-photon5-build", "VirtualMachine", gone=True)],
                    "h3": [res("v7", "prod-db", "VirtualMachine")]}
        hosts = {"c1": [res("h1", "esx08.rainbow.lab", "HostSystem"), res("h2", "esx09.rainbow.lab", "HostSystem")],
                 "c2": [res("h3", "esx10.rainbow.lab", "HostSystem")]}
        self.children = dict({c: hosts[c] for c in clusters}, **{h: v for h, v in self.vms.items()})
        self.kinds = {"ClusterComputeResource": [cl[c] for c in clusters],
                      "HostSystem": [h for c in clusters for h in hosts[c]],
                      "VirtualMachine": [v for c in clusters for h in hosts[c] for v in self.vms[h["identifier"]]]}
        # 현재값: 꺼진 v4 는 currentOnly 로 값이 없고 오래된 값만, v5 는 아무 값도 없다.
        self.latest = {"cpu|usage_average": {"v1": 40.0, "v2": 1.4, "v3": 25.0, "v7": 95.0, "v9": 99.0}}
        self.stale = {"cpu|usage_average": {"v4": 80.0}}
        self.power = ({"v1": "Powered On", "v2": "Powered On", "v3": "Powered On", "v4": "Powered Off",
                       "v5": "Powered On", "v7": "Powered On"} if power else {})
        # 클러스터 사용률 7일(1시간), c2 는 CPU 만 높다.
        self.series = {}
        for c, (cpu, mem) in {"c1": (20.0, 58.0), "c2": (70.0, 40.0)}.items():
            self.series[(c, "cpu|capacity_usagepct_average")] = [(NOW - (167 - i) * 3_600_000, cpu + i * 0.02)
                                                                 for i in range(168)]
            self.series[(c, "mem|usage_average")] = [(NOW - (167 - i) * 3_600_000, mem + i * 0.01) for i in range(168)]
        self.calls = []
        self.fail_kinds = set()       # 이 종류의 목록은 HTTP 500
        self.fail_keys = set()        # 이 키의 stats/query 는 HTTP 500
        self.fail_page = {}           # 종류 -> 이 쪽 번호부터 HTTP 500
        self.kind_reads = {}          # 종류 -> 목록을 읽은 횟수

    async def send(self, prepared):
        url, q = str(prepared.url), prepared.query or {}
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else (prepared.body or {})
        self.calls.append(url)
        if "/relationships/" in url:
            rid = url.split("/resources/")[1].split("/")[0]
            return 200, {"resourceList": self.children.get(rid, [])}, {}
        if "properties/latest/query" in url:
            return 200, {"values": [{"resourceId": r, "property-contents": {"property-content": [
                {"statKey": k, "values": [self.power[r]]} for k in body["propertyKeys"]
                if k == "summary|runtime|powerState"]}} for r in body["resourceIds"] if r in self.power]}, {}
        if "stats/latest/query" in url:
            key = body["statKey"][0]
            vals = dict(self.latest.get(key, {}))
            if not body.get("currentOnly"):
                vals.update(self.stale.get(key, {}))
            return 200, {"values": [{"resourceId": r, "stat-list": {"stat": [{"statKey": {"key": key}, "data": [vals[r]]}]}}
                                    for r in body["resourceId"] if r in vals]}, {}
        if "stats/query" in url:
            key = body["statKey"][0]
            if key in self.fail_keys:
                return 500, {"message": "internal error"}, {}
            out = []
            for r in body["resourceId"]:
                pts = [(t, x) for t, x in self.series.get((r, key), []) if body["begin"] <= t <= body["end"]]
                if pts:
                    out.append({"resourceId": r, "stat-list": {"stat": [{"statKey": {"key": key},
                                "timestamps": [t for t, _ in pts], "data": [x for _, x in pts]}]}})
            return 200, {"values": out}, {}
        def one(k, default=None):
            v = q.get(k, default)
            return v[0] if isinstance(v, list) else v
        kind = one("resourceKind")
        self.kind_reads[kind] = self.kind_reads.get(kind, 0) + 1
        if kind in self.fail_kinds:
            return 500, {"message": "internal error"}, {}
        rows = self.kinds.get(kind, []) if kind else []
        if one("pageSize") is not None:
            size, page = int(one("pageSize")), int(one("page", 0))
            if kind in self.fail_page and page >= self.fail_page[kind]:
                return 500, {"message": "internal error"}, {}
            rows = rows[page * size:(page + 1) * size]
        return 200, {"resourceList": rows}, {}

    async def health(self):
        return {"reachable": True}


def service(lab=None, cap=2800):
    index = ApiIndex()
    with open(SPEC_PATH, encoding="utf-8") as fh:
        index.add_spec(json.load(fh), "vcf-ops")
    return ToolService(Config(api_host="ops", api_user="u", api_password="p", max_response_chars=cap),
                       index, lab or Lab())


def ask(svc, q, name=""):
    return asyncio.run(svc.query(q, name=name))


class TestWholeEnvironmentTrend(unittest.TestCase):
    """1번: 대상 없는 "전체 리소스 사용량 추이" 는 클러스터 전체로 한 번에 답한다."""

    QS = ("전체적인 리소스 사용량(CPU, Memory) 추이를 보여줘", "전체 CPU 메모리 사용률 추이", "인프라 전체 사용량 추이")

    def test_the_three_sentences_are_whole_environment_trend_questions(self):
        svc = service()
        for q in self.QS:
            self.assertTrue(overall.asks(svc, q), q)
            # 모델이 ops_get_metric(name="전체") 로 보내도 같은 질문이다.
            self.assertTrue(overall.asks(svc, q, "전체"), q)

    def test_one_cluster_gets_a_two_line_chart_and_says_the_scope(self):
        svc = service(Lab(clusters=("c1",)))
        for q in self.QS:
            out = ask(svc, q)
            reply = out["reply"]
            # 기본 기간은 클러스터 추이 순위의 기본(TREND_DEFAULT_DAYS, 7일)과 같다(QA #41).
            self.assertTrue(reply.startswith("클러스터 전체 1개(ks-mgmt-cl01) 기준 CPU·메모리 사용률 추이, "
                                             "최근 7일(기본, last 7 days)입니다."), reply)
            self.assertIn("| CPU 사용률(%) | 21.", reply)
            self.assertIn("| 메모리(Memory) 사용률(%) | 58.", reply)
            self.assertIn("xychart-beta", reply)
            self.assertEqual(reply.count("\n  line ["), 2)                 # CPU·메모리 두 선
            # 제목은 대상·지표·기간, 축 이름은 X 시간 / Y 사용률 (질문에서 읽은 것으로).
            self.assertIn('title "『 ks-mgmt-cl01 CPU(파랑) · 메모리(빨강) 사용률 추이 (최근 7일) 』"', reply)
            self.assertIn('x-axis "날짜 (KST, 1일 평균)" [', reply)
            self.assertIn('y-axis "사용률 (%)" ', reply)
            # 그래프 바로 밑 한 줄: 읽는 법(숫자 없음). 색은 제목이 말한다.
            self.assertIn("```\n※ 읽는 법: 가로는 날짜(KST), 한 점은 1일 평균, 세로는 사용률 (%)입니다.", reply)
            self.assertIn("cpu|capacity_usagepct_average", out["used"]["statKeys"])
            self.assertLessEqual(wire_len(out), 2800)

    def test_the_environment_chart_has_a_blank_line_above_and_below(self):
        """그래프 위·아래 빈 줄(trend.SPACER, dev-A 2026-11-04). 읽는 법 줄은 그대로, 끝에 빈 줄은 남지 않는다."""
        from product_mcp import trend
        reply = ask(service(Lab(clusters=("c1",))), self.QS[0])["reply"]
        gap = (trend.SPACER + "\n\n") if trend.SPACER else ""             # SPACER is empty since 11-04 (the WebUI printed `&nbsp;` as text)
        self.assertRegex(reply, r"\n\n" + gap + r"```mermaid\n")
        self.assertRegex(reply, r"```\n※ 읽는 법: ")
        self.assertIn(gap + "구간별(by interval", reply)
        self.assertFalse(bool(trend.SPACER) and reply.rstrip().endswith(trend.SPACER))

    def test_several_clusters_get_one_row_each_busiest_first(self):
        out = ask(service(), "전체적인 리소스 사용량(CPU, Memory) 추이를 보여줘")
        reply = out["reply"]
        self.assertTrue(reply.startswith("클러스터 전체 2개 기준 CPU·메모리 사용률 추이"), reply)
        self.assertNotIn("mermaid", reply)
        self.assertLess(reply.index("ks-prod-cl02"), reply.index("ks-mgmt-cl01"))     # CPU 70% 가 먼저
        self.assertIn("CPU 평균(%)", reply)
        self.assertIn("메모리 평균(%)", reply)

    def test_every_tool_reaches_the_same_answer(self):
        svc = service(Lab(clusters=("c1",)))
        q = self.QS[0]
        # ops_top_n(kind="", metric="리소스 사용량") 과 ops_get_metric(name="전체") 도 _shared_routes 를 먼저 본다.
        for name in ("", "전체"):
            out = asyncio.run(svc._shared_routes(f"{q} 리소스 사용량", name, None))
            self.assertTrue(out["reply"].startswith("클러스터 전체 1개(ks-mgmt-cl01) 기준"), out)

    def test_it_fits_the_deployed_cap(self):
        out = ask(service(Lab(clusters=("c1",)), cap=1500), self.QS[0])
        self.assertLessEqual(wire_len(out), 1500)
        self.assertIn("xychart-beta", out["reply"])                    # 그래프가 구간 표보다 먼저 남는다

    def test_no_values_is_said_as_zero_points_not_as_no_usage(self):
        lab = Lab(clusters=("c1",))
        lab.series = {}
        reply = ask(service(lab), self.QS[1])["reply"]
        self.assertIn("측정값(points) 0개", reply)

    def test_neighbour_questions_keep_their_routes(self):
        svc = service()
        for q in ("전체 VM CPU 사용률 추이",                       # VM 들의 추이 표(ops_top_n)
                  "ks-mgmt-cl01 CPU 사용률 추이",                   # 대상 하나
                  "전체 GPU 사용률 추이", "전체 vSAN 사용률 추이", "전체 데이터스토어 사용량 추이",
                  "지난달 대비 전체 사용량 비교 추이", "전체 VM 목록", "전체 알림 추이",
                  "CPU 사용률이 가장 높은 VM 추이",
                  # A 리뷰 #41: 용량·예측, 증감, 방향·정렬, 이상 징후는 각자의 경로가 답한다.
                  "전체 CPU 사용률 추이와 남은 용량", "전체 메모리 사용률 추이로 본 예상 소진 시점",
                  "전체 CPU 사용률 추이 언제 부족해져", "전체 클러스터 CPU 사용률 증가 추이",
                  "전체 클러스터 메모리 사용률 추이 많이 늘어난 곳", "전체 CPU 사용률 추이 감소한 클러스터",
                  "전체 메모리 사용률 추이 낮은 순서로", "전체 CPU 사용률 추이 높은 순으로",
                  "전체 CPU 사용률 추이 이상 징후", "전체 리소스 사용량 추이 anomaly",
                  "전체 CPU 사용량 변화량 추이", "overall CPU usage growth trend"):
            self.assertFalse(overall.asks(svc, q), q)
        # #41 때는 `name` 이 오면 범위를 좁힌 것으로 보고 이 경로를 떠났다. 그런데 모델은 직전 턴의
        # 대상을 `name` 에 그대로 실어 보낸다 -- "esx09 CPU 사용률 추이" 다음 턴의 "전체 리소스 사용량
        # 추이 보여줘" 가 name="esx09" 로 와서, 앞 턴과 글자까지 같은 esx09 답이 다시 나갔다
        # (159 데모 리허설, 2026-11-03). 문장이 "전체" 라고 말했으면 그것이 사용자의 말이고 `name` 은
        # 모델의 짐작이다. 그래서 **문장이 그 이름을 말했을 때만** 경로를 떠난다.
        # The model carries the previous turn's target in `name`; the sentence is the user's words.
        self.assertTrue(overall.asks(svc, self.QS[0], "ks-mgmt-cl01"))        # 문장에 없는 이름
        self.assertFalse(overall.asks(svc, "ks-mgmt-cl01 리소스 사용량 추이 보여줘", "ks-mgmt-cl01"))


class TestRankingScope(unittest.TestCase):
    """2번: 이름을 말한 클러스터·호스트 안의 VM 만, "작동중인" 은 켜진 VM 만."""

    Q = "ks-mgmt-cl01 에서 작동중인 VM 중에서 가장 사용률이 높은 VM top 5"

    def test_the_cluster_and_powered_on_narrow_the_ranking(self):
        out = ask(service(), self.Q)
        reply = out["reply"]
        head = reply.splitlines()[0]
        # c1 의 있는 VM 5개(v1·v2·v3·v4·v5) 중 켜진 4개, 그 중 데이터 있는 3개. 없어진 v9 는 세지 않는다.
        # 켜진 5개가 아니라 켜진 4개(v1·v2·v3·v5) 중 값 있는 3개에서 골랐다고 적는다(QA #41 LOW).
        self.assertTrue(head.startswith("ks-mgmt-cl01 의 켜진 VM 4개(값 있는 3개) 중 CPU 사용률 현재(current) "
                                        "상위 3개입니다."), head)
        self.assertIn("대상: 있는 5개 중 꺼진 1개·데이터 없는 1개 제외, 없어진 객체 1개는 세지 않음", head)
        self.assertNotIn("prod-db", reply)          # 다른 클러스터의 VM(CPU 95%)
        self.assertNotIn("old-off", reply)          # 꺼진 VM
        self.assertNotIn("brcm-mcp-photon5-build", reply)
        self.assertLess(reply.index("ks-ops"), reply.index("ks-vsp-d229f"))

    def test_a_period_question_keeps_the_scope(self):
        lab = Lab()
        for v, x in {"v1": 40.0, "v2": 1.4, "v3": 25.0, "v7": 95.0}.items():
            lab.series[(v, "cpu|usage_average")] = [(NOW - (23 - i) * 3_600_000, x) for i in range(24)]
        reply = ask(service(lab), "지난 24시간 ks-mgmt-cl01 에서 CPU 사용률 높은 VM Top 5")["reply"]
        self.assertTrue(reply.startswith("ks-mgmt-cl01 의 VM "), reply)
        self.assertIn("지난 24시간", reply.splitlines()[0])
        self.assertNotIn("prod-db", reply)

    def test_a_host_scope_reads_that_hosts_vms(self):
        reply = ask(service(), "esx09 호스트의 VM 중 CPU 사용률 top 3")["reply"]
        self.assertTrue(reply.startswith("esx09.rainbow.lab 의 VM "), reply)
        self.assertIn("ks-vsp-d229f", reply)
        self.assertNotIn("ks-ops", reply)

    def test_a_scope_that_matches_nothing_is_said_not_widened(self):
        out = ask(service(), "ks-dev-cl99 에서 CPU 사용률 높은 VM top 5")
        text = json.dumps(out, ensure_ascii=False)
        # Datastores are a scope too since 10-25 (test_ds_followups), so the 0-match line names them.
        self.assertIn("'ks-dev-cl99' 이름의 클러스터·호스트·데이터스토어·VM 0개", text)
        self.assertNotIn("prod-db", text)
        self.assertNotIn("| 이름(Name)", text)

    def test_powered_on_without_power_state_says_it_was_not_applied(self):
        reply = ask(service(Lab(power=False)), self.Q)["reply"]
        self.assertIn("조건(Filter) 켜짐(powered on) 미적용: 전원 상태 값 0개", reply.splitlines()[0])
        self.assertTrue(reply.startswith("ks-mgmt-cl01 의 VM "), reply)

    def test_the_cluster_passed_as_name_ranks_its_vms(self):
        # 모델이 클러스터 이름을 name 칸으로 보내면 클러스터 자신의 CPU 지표가 나갔을 것이다.
        reply = ask(service(), "작동중인 VM 중 CPU 사용률 top 5", name="ks-mgmt-cl01")["reply"]
        self.assertTrue(reply.startswith("ks-mgmt-cl01 의 켜진 VM 4개(값 있는 3개) 중"), reply)
        self.assertNotIn("prod-db", reply)

    def test_a_name_of_the_ranked_kind_itself_is_not_a_scope(self):
        # eval C1·Q2b: 클러스터 자신의 추이, 데이터스토어 자신의 latency 는 범위 질문이 아니다(원래 경로).
        lab = Lab()
        lab.kinds["Datastore"] = [res("d2", "ks-mgmt-cl01-ds-vsan01", "Datastore")]
        svc = service(lab)
        # #658 O-03 부터: 범위 없음(None)과 가르려고 그 객체의 이름을 돌려준다 -- 범위(members)도 거절(error)도 아니다.
        # Since #658 O-03 the object's own name comes back, to tell it from "no scope" (None): neither members nor an error.
        self.assertEqual(asyncio.run(scope.resolve(svc, "ks-mgmt-cl01 클러스터의 cpu 사용량 추이 보여줘",
                                                   "ClusterComputeResource")), {"itself": "ks-mgmt-cl01"})
        self.assertEqual(asyncio.run(scope.resolve(svc, "ks-mgmt-cl01-ds-vsan01 의 Latency 가 10ms 초과된 기준으로 "
                                                   "지난 일주일간", "Datastore")), {"itself": "ks-mgmt-cl01-ds-vsan01"})
        own = asyncio.run(scope.resolve(svc, "esx09 호스트의 CPU 사용률", "HostSystem"))
        self.assertEqual(list(own), ["itself"])
        self.assertTrue(own["itself"].startswith("esx09"))

    def test_loose_names_without_a_particle_do_not_block_the_ranking(self):
        # "NSX-T" 같은 낱말은 범위가 아니다 -- 전체 순위 그대로.
        reply = ask(service(), "NSX-T 환경 VM CPU 사용률 top 5")["reply"]
        self.assertIn("prod-db", reply)
        self.assertEqual(scope.candidates("ks-mgmt-cl01 에서 작동중인 VM top5")[0], ["ks-mgmt-cl01"])
        self.assertEqual(scope.candidates("지난 24시간 VM top 5")[0], [])


class TestObjectsLine(unittest.TestCase):
    """3번: 대상 줄은 "대상: VM 66개 (있는 78개 중 데이터 없는 12개 제외, 없어진 객체 11개는 세지 않음)" 모양."""

    def test_unscoped_ranking_counts_add_up(self):
        reply = ask(service(), "VM CPU 사용률 top 5")["reply"]
        head = reply.splitlines()[0]
        # 있는 VM 6개(v1~v5, v7 -- 없어진 v9 는 밖) 중 현재값 없는 v4·v5 를 빼면 4개.
        self.assertTrue(head.startswith("VM CPU 사용률 현재(current) 상위 4개입니다."), head)
        self.assertIn(" — 대상: VM 4개 (있는 6개 중 데이터 없는 2개 제외, 없어진 객체 1개는 세지 않음)", head)
        self.assertNotIn("NOT_EXISTING", head)
        self.assertNotIn("(Objects)", head)



class TestQaRound41(unittest.TestCase):
    """PR #41 독립 QA(2026-10-21)가 찾은 것."""

    def test_product_and_metric_words_outside_cpu_and_memory_stay_out(self):
        # HIGH 1: 지표를 못 읽으면 통과시켰더니 이 문장들이 클러스터 CPU·메모리 추이로 나갔다(main: 거절·각자 경로).
        svc = service()
        for q in ("Supervisor 전체 CPU 사용률 추이", "VKS 전체 리소스 사용량 추이", "쿠버네티스 전체 리소스 사용량 추이",
                  "전체 파드 메모리 사용률 추이", "전체 VKS 클러스터 메모리 사용량 추이", "NSX Manager 전체 CPU 사용률 추이",
                  "NSX Edge 전체 CPU 사용률 추이", "Operations 노드 전체 CPU 사용률 추이", "전체 vCenter CPU 추이",
                  "전체 워크로드 도메인 CPU 사용률 추이", "WLD 전체 메모리 사용률 추이", "전체 라이선스 사용량 추이",
                  "전체 전력 사용량 추이", "전체 리소스 변경 이력", "전체 CPU 경합 추이", "전체 메모리 balloon 추이",
                  "전체 스왑 사용량 추이", "전체 vCPU 사용률 추이", "전체 호스트 CPU 추이", "전체 CPU ready 추이"):
            self.assertFalse(overall.asks(svc, q), q)

    def test_storage_asked_with_cpu_and_memory_is_answered_and_said_left_out(self):
        svc = service(Lab(clusters=("c1",)))
        q = "전체 리소스 사용량 추이 알려줘 (CPU, 메모리, 스토리지)"
        self.assertTrue(overall.asks(svc, q))
        self.assertIn("스토리지(디스크)는 포함하지 않았습니다", ask(svc, q)["reply"].splitlines()[0])
        self.assertFalse(overall.asks(svc, "전체 스토리지 사용량 추이"))

    def test_the_unnamed_cluster_trend_uses_the_cluster_trend_default_of_seven_days(self):
        reply = ask(service(Lab(clusters=("c1",))), "전체 클러스터 CPU 추이")["reply"]
        self.assertIn("최근 7일(기본, last 7 days)", reply.splitlines()[0])

    def test_a_failed_usage_read_is_not_zero_points(self):
        # MED 3
        lab = Lab(clusters=("c1",))
        lab.fail_keys = {"mem|usage_average"}
        head = ask(service(lab), "전체 CPU 메모리 사용률 추이")["reply"].splitlines()[0]
        self.assertIn("메모리 읽기 실패(", head)
        self.assertNotIn("값 0개", head)
        lab.fail_keys = {"mem|usage_average", "cpu|capacity_usagepct_average", "cpu|usage_average"}
        text = json.dumps(ask(service(lab), "전체 CPU 메모리 사용률 추이"), ensure_ascii=False)
        self.assertIn("읽지 못했습니다", text)
        self.assertNotIn("측정값(points) 0개", text)

    def test_clusters_without_values_are_counted_and_the_order_is_named(self):
        lab = Lab()
        for k in ("cpu|capacity_usagepct_average", "mem|usage_average"):
            del lab.series[("c2", k)]
        head = ask(service(lab), "전체 CPU 메모리 사용률 추이")["reply"].splitlines()[0]
        self.assertIn("값 없는 클러스터 1개", head)
        self.assertIn("순서: CPU·메모리 평균 중 큰 값이 높은 순", head)

    def test_a_failed_cluster_list_is_said_as_a_read_failure_not_zero_match(self):
        # MED 2
        lab = Lab()
        lab.fail_kinds = {"ClusterComputeResource"}
        text = json.dumps(ask(service(lab), "ks-mgmt-cl01 에서 CPU 사용률 높은 VM top 5"), ensure_ascii=False)
        self.assertIn("클러스터·호스트 목록을 읽지 못했습니다", text)
        self.assertNotIn("0 match", text)
        self.assertNotIn("prod-db", text)

    def test_an_excluded_cluster_is_refused_not_ranked_inside(self):
        # MED 4: "제외하고" 를 범위로 읽어 그 클러스터 안의 순위를 냈다(정반대).
        for q in ("ks-mgmt-cl01 제외하고 VM CPU 사용률 상위 5개", "ks-mgmt-cl01 빼고 VM CPU 사용률 top 5",
                  "ks-mgmt-cl01 클러스터를 제외한 VM CPU 사용률 상위 5개"):
            text = json.dumps(ask(service(), q), ensure_ascii=False)
            self.assertIn("'ks-mgmt-cl01' 를 뺀 VM 순위는", text, q)
            self.assertNotIn("| 이름(Name)", text, q)

    def test_two_named_clusters_are_both_applied(self):
        reply = ask(service(), "ks-mgmt-cl01 과 ks-prod-cl02 의 VM CPU 사용률 top 5")["reply"]
        self.assertTrue(reply.startswith("ks-mgmt-cl01·ks-prod-cl02 의 VM "), reply)
        self.assertIn("prod-db", reply)
        self.assertIn("ks-ops", reply)

    def test_period_and_size_tokens_are_not_names(self):
        for t in ("24h", "1h", "7d", "16GB", "2TB", "3GHz", "30d", "10ms"):
            self.assertFalse(scope._named(t), t)
        for q in ("지난 24h의 VM CPU 사용률 상위 5개", "16GB의 VM 중 CPU 사용률 상위 5개"):
            text = json.dumps(ask(service(), q), ensure_ascii=False)
            self.assertNotIn("0 match", text, q)

    def test_hangul_glued_to_a_name_keeps_the_scope(self):
        # MED 5: "ks-mgmt-cl01은" 이 한 낱말로 읽혀 범위가 조용히 빠졌다.
        for q in ("ks-mgmt-cl01은 VM CPU 사용률 top 5", "ks-mgmt-cl01에 있는 VM CPU 사용률 top 5",
                  "ks-mgmt-cl01만 VM CPU 사용률 top 5"):
            reply = ask(service(), q)["reply"]
            self.assertTrue(reply.startswith("ks-mgmt-cl01 의 VM "), (q, reply))
            self.assertNotIn("prod-db", reply)
        reply = ask(service(), "esx09에 올라가 있는 VM CPU 사용률 상위 3개")["reply"]
        self.assertTrue(reply.startswith("esx09.rainbow.lab 의 VM "), reply)

    def test_a_kind_word_after_the_name_does_not_become_the_ranked_kind(self):
        # MED 6: "ks-mgmt-cl01 클러스터 VM …" 이 클러스터 순위로 갔다.
        reply = ask(service(), "ks-mgmt-cl01 클러스터 VM CPU 사용률 top 5 보여줘")["reply"]
        self.assertTrue(reply.startswith("ks-mgmt-cl01 의 VM "), reply)
        self.assertIn("ks-ops", reply)
        reply = ask(service(), "esx09호스트 VM CPU 사용률 상위 3개")["reply"]
        self.assertTrue(reply.startswith("esx09.rainbow.lab 의 VM "), reply)

    def test_the_compare_headline_carries_the_scope(self):
        # MED 7
        pin_clock_kst(self, weekday=2)
        lab = Lab()
        for v, (a, b) in {"v1": (10.0, 40.0), "v2": (1.0, 1.4), "v3": (20.0, 25.0), "v7": (10.0, 95.0)}.items():
            lab.series[(v, "cpu|usage_average")] = two_weeks(a, b)
        reply = ask(service(lab), "ks-mgmt-cl01 에서 지난주 대비 이번 주 VM CPU 사용률 상위 5개")["reply"]
        self.assertTrue(reply.startswith("ks-mgmt-cl01 의 VM CPU 사용률 평균(avg)"), reply)
        self.assertNotIn("prod-db", reply)

    def test_a_short_host_name_on_two_hosts_is_ambiguous_not_zero_match(self):
        lab = Lab()
        lab.kinds["HostSystem"].append(res("h4", "esx09.other.lab", "HostSystem"))
        text = json.dumps(ask(service(lab), "esx09 호스트의 VM 중 CPU 사용률 top 3"), ensure_ascii=False)
        self.assertIn("'esx09' 이름에 맞는 호스트가 2개", text)
        self.assertNotIn("0 match", text)

    def test_the_list_is_read_page_by_page_and_a_cut_is_said(self):
        # 범위 없는 순위가 getResources limit=200 한 번이라 VM 606개 중 199개를 "있는 199개" 로 적었다.
        old = (scope.PAGE, scope.MAX_PAGES)
        try:
            scope.PAGE = 2
            head = ask(service(), "VM CPU 사용률 top 5")["reply"].splitlines()[0]
            self.assertIn("있는 6개 중", head)
            scope.MAX_PAGES = 2
            head = ask(service(), "VM CPU 사용률 top 5")["reply"].splitlines()[0]
            self.assertIn("목록은 4개까지만 읽음", head)
        finally:
            scope.PAGE, scope.MAX_PAGES = old



class TestQa2Round41(unittest.TestCase):
    """PR #41 재검토(QA2, 2026-10-21)가 찾은 남은 것."""

    def setUp(self):
        self.old = (scope.PAGE, scope.MAX_PAGES)

    def tearDown(self):
        scope.PAGE, scope.MAX_PAGES = self.old

    def test_a_failed_cluster_list_is_a_read_failure_without_the_no_route_prefix(self):
        lab = Lab()
        lab.fail_kinds = {"ClusterComputeResource"}
        text = json.dumps(ask(service(lab), "전체 CPU 메모리 사용률 추이"), ensure_ascii=False)
        self.assertIn("클러스터 목록을 읽지 못했습니다", text)
        self.assertIn("읽기 실패", text)
        self.assertNotIn("0건", text)
        self.assertNotIn("방법을 모르는", text)

    def test_a_page_that_fails_midway_is_said_as_a_failure_not_as_the_cap(self):
        scope.PAGE = 2
        lab = Lab()
        lab.fail_page = {"VirtualMachine": 1}
        head = ask(service(lab), "VM CPU 사용률 top 5")["reply"].splitlines()[0]
        self.assertIn("목록 2개까지 읽고 다음 쪽 읽기 실패(", head)
        self.assertNotIn("까지만 읽음", head)

    def test_a_name_missing_from_a_partial_list_is_unconfirmed_not_zero_match(self):
        scope.PAGE = 2
        lab = Lab()
        lab.fail_page = {"VirtualMachine": 1}
        text = json.dumps(ask(service(lab), "prod-db 의 VM CPU 사용률 상위 3개"), ensure_ascii=False)
        self.assertIn("목록을 다 읽지 못해", text)
        self.assertIn("확인하지 못했습니다", text)
        self.assertNotIn("0 match", text)

    def test_an_unknown_host_like_name_without_a_particle_is_said_in_the_headline(self):
        reply = ask(service(), "ks-dev-cl99 VM CPU 사용률 상위 5개")["reply"]
        self.assertTrue(reply.startswith("'ks-dev-cl99' 범위를 찾지 못해 전체 VM CPU 사용률"), reply)
        self.assertIn("prod-db", reply)
        # 이름 모양이 아닌 낱말(NSX-T)은 그대로 전체 순위, 첫 줄에 아무것도 붙이지 않는다.
        self.assertTrue(ask(service(), "NSX-T 환경 VM CPU 사용률 top 5")["reply"].startswith("VM CPU 사용률"))



class TestDevAReview41(unittest.TestCase):
    """개발자 A 리뷰(PR #41 @5df4ebb, 2026-10-21)."""

    def test_a_time_of_day_condition_is_not_dropped_by_any_tool(self):
        # 2: "업무 시간 동안 전체 CPU 사용률 추이" 를 ops_top_n·ops_get_metric 으로 바로 부르면 하루 전체 7일 추이가 나갔다.
        svc = service(Lab(clusters=("c1",)))
        for q in ("업무 시간 동안 전체 CPU 사용률 추이", "야간 전체 메모리 사용률 추이", "평일 업무시간 전체 리소스 사용량 추이"):
            expected = svc._unread_time(q)
            self.assertIsNotNone(expected, q)
            for name in ("", "전체"):                     # ops_top_n(name 없음) · ops_get_metric(name="전체")
                out = asyncio.run(svc._shared_routes(q, name, None))
                self.assertEqual(out, expected, (q, name))
                self.assertNotIn("xychart", json.dumps(out, ensure_ascii=False))

    def test_gpu_model_version_and_quarter_tokens_are_not_names(self):
        # 3
        for t in ("A100", "H100", "L40S", "L4", "T4", "8.0U3", "Q3", "9.1"):
            self.assertFalse(scope._named(t), t)
        svc = service()
        for q in ("A100 의 VM CPU 사용률 상위 5개", "H100 에서 VM CPU 사용률 top 5", "L40S 에 VM CPU 사용률 top 5",
                  "ESXi 8.0U3 에서 VM CPU 사용률 상위 5개", "VM CPU 사용률 top 5 in Q3"):
            text = json.dumps(ask(svc, q), ensure_ascii=False)
            self.assertNotIn("0 match", text, q)
            self.assertNotIn("범위를 찾지 못해", text, q)

    def test_two_clusters_with_the_same_name_are_ambiguous(self):
        # 4: 같은 이름 클러스터 둘 중 하나를 말없이 골랐다.
        lab = Lab()
        lab.kinds["ClusterComputeResource"].append(res("c3", "ks-mgmt-cl01", "ClusterComputeResource"))
        text = json.dumps(ask(service(lab), "ks-mgmt-cl01 에서 VM CPU 사용률 top 5"), ensure_ascii=False)
        self.assertIn("'ks-mgmt-cl01' 이름에 맞는 클러스터가 2개", text)
        self.assertNotIn("| 이름(Name)", text)
        # Re-review low 3: with identical names the vCenter hint led nowhere and the list repeated one name.
        self.assertNotIn("ks-mgmt-cl01, ks-mgmt-cl01", text)
        self.assertNotIn("함께 물어봐", text)
        self.assertIn("하나를 고를 수 없습니다", text)

    def test_a_list_read_for_the_scope_check_is_reused_by_the_ranking(self):
        # 낮음: 이름처럼 생긴 낱말("Ubuntu-22.04")이 있으면 VM 목록을 두 번 읽었다.
        lab = Lab()
        ask(service(lab), "Ubuntu-22.04 VM 중 CPU 사용률 top 5")
        self.assertEqual(lab.kind_reads.get("VirtualMachine"), 1)

    def test_the_headline_says_middle_once_and_the_gone_note_stays(self):
        # 낮음: "VM 5개 중 값 있는 4개 중 4개의 …" 와, 범위만 준 질문에서 사라진 없어진 객체 안내.
        head = ask(service(), "ks-mgmt-cl01 에서 VM CPU 사용률 top 5")["reply"].splitlines()[0]
        self.assertTrue(head.startswith("ks-mgmt-cl01 의 VM 5개(값 있는 3개) 중 CPU 사용률"), head)
        self.assertEqual(head.count(" 중 "), 2, head)                 # 첫 줄 하나 + 대상 줄 "있는 5개 중"
        self.assertIn("없어진 객체 1개는 세지 않음", head)
        reply = ask(service(Lab()), "esx08 호스트의 VM 중 CPU 사용률 top 5")["reply"]
        self.assertTrue(reply.startswith("esx08.rainbow.lab 의 VM 3개(값 있는 2개) 중"), reply)

    def test_memory_only_is_memory_only(self):
        # 낮음: 메모리만 물어도 CPU·메모리 둘 다였고 정렬도 둘 중 큰 값이었다.
        reply = ask(service(Lab(clusters=("c1",))), "전체 메모리 사용률 추이")["reply"]
        self.assertTrue(reply.startswith("클러스터 전체 1개(ks-mgmt-cl01) 기준 메모리 사용률 추이"), reply)
        self.assertNotIn("CPU", reply)
        self.assertEqual(reply.count("\n  line ["), 1)
        reply = ask(service(), "전체 메모리 사용률 추이")["reply"]
        self.assertIn("순서: 메모리 평균이 높은 순", reply)
        self.assertLess(reply.index("ks-mgmt-cl01"), reply.index("ks-prod-cl02"))     # 메모리 58% > 40%
        self.assertNotIn("CPU", reply)


class TestDevAReReview41(unittest.TestCase):
    """Dev A re-review of PR #41 @e714056 (2026-10-21 09:09). The sentences are A's, verbatim where given."""

    # 1: the blocking words matched anywhere, so these plain whole-environment trend questions fell to
    # ops_query's search (applications/resources, the certificate API).
    STILL_OVERALL = (
        "전체적인 리소스 사용량(CPU, Memory) 추이를 보여줘. 사용률이 높은 구간도 알려줘",
        "전체 CPU 사용률 추이를 시간 순으로 보여줘",
        "전체 CPU 사용률 추이를 보여줘. 최근 7일, 시간순으로",
        "전체 CPU 사용률 추이를 날짜 순서대로 보여줘",
        "전체 메모리 사용률 추이를 일자 순으로 보여줘",
        "전체 CPU 사용률 추이를 이름 순으로 보여줘",
        "전체 CPU 사용률 추이를 보고 높은 편인지 알려줘",
        "전체 CPU 사용률 추이 보여줘 (예상보다 높은지)",
        "전체 CPU 사용률 추이 보여줘, 많은 데이터는 필요 없어",
        "전체 메모리 사용 용량 추이",
        "전체 CPU 사용률 추이가 증가하고 있는지 보여줘",
    )

    def test_time_date_and_name_order_and_plain_adjectives_stay_on_the_overall_trend(self):
        svc = service(Lab(clusters=("c1",)))
        for q in self.STILL_OVERALL:
            self.assertTrue(overall.asks(svc, q), q)
            reply = ask(svc, q)["reply"]
            self.assertTrue(reply.startswith("클러스터 전체 1개(ks-mgmt-cl01) 기준 "), (q, reply))

    def test_ranking_and_change_questions_still_go_elsewhere(self):
        svc = service()
        for q in ("전체 CPU 사용률 추이 사용률이 높은 클러스터", "전체 메모리 사용률 추이 많은 곳",
                  "전체 CPU 사용률 추이 큰 순서", "전체 CPU 사용률 추이 오름차순", "전체 CPU 사용률 추이 내림차순",
                  "전체 메모리 사용률 추이 줄어든 클러스터", "전체 CPU 사용률 증가율 추이",
                  "전체 CPU 사용률 예상 추이"):
            self.assertFalse(overall.asks(svc, q), q)

    def test_a_period_with_a_time_of_day_is_said_not_silently_dropped(self):
        # 2: the period was read, so _unread_time returned None and the time-of-day vanished -- "지난 7일 업무 시간"
        # came back as whole days, "어제 업무 시간 동안" as 00-24.
        pin_clock_kst(self, weekday=2)      # minutes into a Monday the whole of "이번 주" is night, and nothing is dropped
        svc = service(Lab(clusters=("c1",)))
        for q in ("지난 7일 업무 시간 전체 CPU 사용률 추이", "어제 업무 시간 동안 전체 CPU 사용률 추이",
                  "이번 주 야간 전체 메모리 사용률 추이", "지난 분기 업무시간 전체 CPU 사용률 추이",
                  "지난 7일 매일 14시~16시 전체 CPU 사용률 추이", "지난 7일 평일 전체 CPU 사용률 추이"):
            for name in ("", "전체"):                     # ops_query/ops_top_n (no name) and ops_get_metric(name="전체")
                out = asyncio.run(svc._shared_routes(q, name, None))
                text = json.dumps(out, ensure_ascii=False)
                self.assertIn("시간대 조건(", text, (q, name))
                self.assertNotIn("xychart", text, (q, name))
                self.assertNotIn("클러스터 전체 1개", text, (q, name))

    def test_a_weekend_period_is_still_answered(self):
        # "주말 동안" is a period, not a time-of-day; main reads it as such and so does this route.
        svc = service(Lab(clusters=("c1",)))
        self.assertIsNone(svc._unread_time("지난 주말 동안 전체 CPU 사용률 추이"))
        out = ask(svc, "지난 주말 동안 전체 CPU 사용률 추이")
        self.assertNotIn("시간대 조건(", json.dumps(out, ensure_ascii=False))
        # #946 r3 P2-2: the weekend named beside the weekdays turned down is the same period (main answered it).
        for q in ("지난 7일 평일 말고 주말 전체 CPU 사용률 추이", "지난 7일 평일 빼고 주말 포함 전체 CPU 사용률 추이",
                  "지난 7일 주말 제외하지 마세요 전체 CPU 사용률 추이"):
            self.assertNotIn("시간대 조건(", json.dumps(ask(service(Lab(clusters=("c1",))), q), ensure_ascii=False), q)
        # #962 r1 F1: the weekend kept beside the weekdays turned down, with a period word -- the kept "주말은 제외" was
        # taken out with the turning down and the weekend trend became a refusal.
        for q in ("지난 7일 평일 빼고 주말은 제외하지 마 전체 CPU 사용률 추이", "지난 30일 주말은 제외하지 말고 평일 빼고 전체 메모리 사용률 추이",
                  "최근 2주 평일 말고 주말 제외 안 하고 전체 리소스 사용량 추이"):
            self.assertNotIn("시간대 조건(", json.dumps(ask(service(Lab(clusters=("c1",))), q), ensure_ascii=False), q)


    def test_days_turned_down_are_a_filter_this_route_refuses(self):
        # #946 r1 P1-1: "평일 빼고" is a weekend mask with no weekend period to read -- the whole 7 days went out with the
        # condition unsaid. Both ways are refused and point at one object, as "평일만" is.
        for q in ("지난 7일 평일 빼고 전체 CPU 사용률 추이", "지난 30일 평일 말고 전체 CPU 사용률 추이",
                  "지난 7일 주말 빼고 전체 CPU 사용률 추이", "overall CPU usage trend last 7 days excluding weekdays"):
            text = json.dumps(ask(service(Lab(clusters=("c1",))), q), ensure_ascii=False)
            self.assertIn("시간대 조건(", text, q)
            self.assertNotIn("클러스터 전체 1개", text, q)
        # #948 r1 P1-1: the weekend word beside a period that is no weekend (a month, a date range, the English word the
        # period reading does not know) -- judged by the word, the whole period went out with the condition unsaid.
        # A month three back, not "9월"/"11월": when the 1st of the month asked is a weekend day and "now" is in it, the
        # month read so far is all weekend and the weekend period answers (failed on 2029-09-01, 2026-11-01 -- R997).
        import datetime as _dt
        m1, m2 = ((_dt.date.today().month - 4) % 12) + 1, ((_dt.date.today().month - 5) % 12) + 1
        for q in (f"{m1}월 평일 빼고 주말 전체 CPU 사용률 추이", f"{m2}월 평일 말고 주말 전체 CPU 사용률 추이",
                  f"{m1}월 1일부터 {m1}월 14일까지 평일 말고 주말 전체 CPU 사용률 추이", "지난 7일 평일 빼고 weekend 전체 CPU 사용률 추이",
                  "overall CPU usage trend last 7 days weekends, not on weekdays", "지난 분기 평일 말고 주말 전체 CPU 사용률 추이",
                  f"{m1}월 주말 전체 CPU 사용률 추이", "지난 7일 weekend 전체 CPU 사용률 추이",
                  "지난 7일 주말은 제외하지만 금요일은 포함 전체 CPU 사용률 추이",
                  # #948 r2 P3-3: the turned-down "주말" is read as last weekend by the period reading.
                  ):
            self.assertIn("시간대 조건(", json.dumps(ask(service(Lab(clusters=("c1",))), q), ensure_ascii=False), q)
        # The same on the other forms that turn days down (#946 r2 P2-2: they went to the weekend period, the opposite).
        for q in ("지난 7일 주말만 빼고 전체 CPU 사용률 추이", "지난 7일 주말 빼고도 전체 CPU 사용률 추이"):
            self.assertIn("시간대 조건(", json.dumps(ask(service(Lab(clusters=("c1",))), q), ensure_ascii=False), q)


class TestWeekdayWordsO54(unittest.TestCase):
    """#956 O-54: the left-over day-word shapes of #946·#948."""

    def test_both_day_families_turned_down_leave_no_day(self):
        # "평일 빼고 주말 빼고" read the first only (weekend) and the period reader took the turned-down 주말 for last weekend.
        from product_mcp import timeofday
        self.assertEqual(timeofday.time_mask("평일 빼고 주말 빼고 전체 CPU 추이")[2], frozenset(range(7)))
        for q in ("평일 빼고 주말 빼고 전체 CPU 추이", "지난 7일 평일 빼고 주말 빼고 전체 CPU 사용률 추이",
                  "지난 7일 평일 빼고 주말 제외 전체 CPU 사용률 추이"):
            with self.subTest(q=q):
                text = json.dumps(ask(service(Lab(clusters=("c1",))), q), ensure_ascii=False)
                self.assertIn("남는 요일이 없습니다", text)
                self.assertNotIn("클러스터 전체 1개", text)
        # R997 P2-2: the offered sentence is the user's minus the day pieces, and it is answered as is.
        out = ask(service(Lab(clusters=("c1",))), "지난 7일 평일 빼고 주말 제외 전체 CPU 사용률 추이")
        self.assertIn("'지난 7일 전체 CPU 사용률 추이'", out["suggested_reply"])
        self.assertIn("클러스터 전체 1개", json.dumps(ask(service(Lab(clusters=("c1",))), "지난 7일 전체 CPU 사용률 추이"),
                                                 ensure_ascii=False))
        # R997 P3-2: two clauses apart are not "both" -- the first piece is read, as before.
        self.assertNotIn("둘 다", timeofday.time_mask("esx08 cpu 지난번엔 평일 빼고 봤는데 이번엔 주말 빼고")[0])
        self.assertIn("둘 다", timeofday.time_mask("esx08 cpu 지난 7일 주말 빼고, 평일 빼고")[0])
        # R997 round-2 P2: 또·및·다시·/·+ join the two pieces too; P3: the joiner leaves the offered sentence with them.
        for q in ("평일 빼고 또 주말 빼고 전체 CPU 추이", "평일 빼고 및 주말 빼고 전체 CPU 추이", "평일 빼고/주말 빼고 전체 CPU 추이",
                  "평일 빼고 + 주말 빼고 전체 CPU 추이", "평일 빼고 다시 주말 빼고 전체 CPU 추이"):
            with self.subTest(q=q):
                self.assertEqual(timeofday.time_mask(q)[2], frozenset(range(7)))
        for q in ("지난 7일 평일 빼고, 그리고 주말 빼고 전체 CPU 사용률 추이", "지난 7일 평일 빼고 또 주말 빼고 전체 CPU 사용률 추이"):
            with self.subTest(q=q):
                out = ask(service(Lab(clusters=("c1",))), q)
                self.assertIn("'지난 7일 전체 CPU 사용률 추이'", out["suggested_reply"])
        # One family turned down and the other kept stays as it was (#962).
        self.assertNotIn("남는 요일이 없습니다", json.dumps(ask(service(Lab(clusters=("c1",))),
                         "지난 7일 평일 빼고 주말은 제외하지 마 전체 CPU 사용률 추이"), ensure_ascii=False))

    def test_a_double_negation_still_leaves_the_days_out_and_master_is_no_dont(self):
        from product_mcp import timeofday
        weekdays = frozenset(range(5))
        for q in ("esx08 지난 7일 CPU 평균 주말 제외 않고는 안 돼", "esx08 지난 7일 CPU 평균 주말 제외 없이는 안 돼",
                  "esx08 지난 7일 주말 제외하지 마스터 노드만 CPU", "esx08 지난 7일 주말 제외하진 마스터만 CPU",
                  "esx08 지난 7일 CPU 평균 주말 제외 않고 안 돼", "esx08 지난 7일 CPU 평균 주말 제외 않고서는 안 돼",
                  "esx08 지난 7일 CPU 평균 주말 제외 않고선 안 됩니다", "esx08 지난 7일 CPU 평균 주말 제외 없이는 안 됨"):
            with self.subTest(q=q):
                self.assertEqual(timeofday.time_mask(q)[2], weekdays)
        # The plain "don't leave out" forms keep main's reading (the day word alone, labelled).
        for q in ("esx08 지난 7일 주말 제외하지 마세요 CPU", "esx08 지난 7일 주말 제외하지 마 CPU", "esx08 지난 7일 주말 제외하지 마.",
                  "esx08 지난 7일 주말 제외하지 말고 CPU", "esx08 지난 7일 주말 제외 않고 CPU", "esx08 지난 7일 주말 제외 없이 CPU",
                  # R997 P1: the honorific "don't" forms; P2-1: asking whether it can be done without leaving them out
                  "esx08 지난 7일 주말 제외하지 마시고 CPU 보여줘", "esx08 지난 7일 주말 제외하지 마시오 CPU",
                  "esx08 지난 7일 주말 제외하진 마십시오 CPU", "esx08 지난 7일 주말 제외하지 마셔요 CPU", "esx08 지난 7일 주말 제외하지 마십쇼",
                  "esx08 지난 7일 주말 제외하지 마셈", "esx08 지난 7일 주말 제외하지 마렴",
                  "esx08 지난 7일 CPU 평균 주말 제외 없이는 안 돼?", "esx08 지난 7일 CPU 평균 주말 제외 없이는 안 되나요?"):
            with self.subTest(q=q):
                self.assertEqual(timeofday.time_mask(q)[0], "주말(weekend)")


class TestIndependentQA41(unittest.TestCase):
    """Independent QA of PR #41 @8513a03 (2026-10-21)."""

    def test_a_day_word_with_dawn_is_a_period_and_is_answered(self):
        # Medium 1: "어제 새벽" is that day's 00-06 (QA 7c5bad6 H5); 8513a03 refused it as a time-of-day.
        svc = service(Lab(clusters=("c1",)))
        for q in ("오늘 새벽 전체 CPU 사용률 추이", "어제 새벽 전체 CPU 사용률 추이"):
            for name in ("", "전체"):
                text = json.dumps(asyncio.run(svc._shared_routes(q, name, None)), ensure_ascii=False)
                self.assertNotIn("시간대 조건(", text, (q, name))
        for q in ("어제 야간 전체 CPU 사용률 추이", "오늘 업무시간 전체 CPU 사용률 추이"):
            for name in ("", "전체"):
                text = json.dumps(asyncio.run(svc._shared_routes(q, name, None)), ensure_ascii=False)
                self.assertIn("시간대 조건(", text, (q, name))

    def test_ranking_by_increase_is_not_the_overall_trend(self):
        # Medium 2: main answers these with a change ranking.
        svc = service()
        for q in ("전체 클러스터 중 CPU 사용률이 많이 늘어났던 곳 추이",
                  "전체 클러스터 중 CPU 사용률이 제일 많이 오른 곳 추이",
                  "전체 CPU 사용률 추이 상승한 클러스터"):
            self.assertFalse(overall.asks(svc, q), q)
        self.assertTrue(overall.asks(svc, "전체 CPU 사용률 추이가 증가하고 있는지 보여줘"))

    def test_an_english_yes_no_increase_question_is_the_trend(self):
        # Low 1: bare "increase" blocked a plain trend question; only ranking forms go elsewhere.
        svc = service()
        self.assertTrue(overall.asks(svc, "Did the overall CPU usage trend increase this week?"))
        for q in ("overall CPU usage trend, which cluster increased the most",
                  "overall CPU usage trend biggest increase", "overall memory usage trend largest growth"):
            self.assertFalse(overall.asks(svc, q), q)

    def test_hyphen_and_am_pm_hour_ranges_are_a_time_of_day(self):
        # Low 4: "매일 9-18시" / "9am-6pm" were not read and the answer covered whole days without saying so.
        svc = service(Lab(clusters=("c1",)))
        self.assertEqual(svc._time_mask("지난 7일 매일 9-18시 CPU")[1], frozenset(range(9, 18)))
        self.assertEqual(svc._time_mask("지난 7일 9am-6pm CPU")[1], frozenset(range(9, 18)))
        self.assertIsNone(svc._time_mask("지난 7일 CPU 3-4시간 평균"))
        for q in ("지난 7일 매일 9-18시 전체 CPU 사용률 추이", "지난 7일 9am-6pm 전체 CPU 사용률 추이"):
            text = json.dumps(ask(svc, q), ensure_ascii=False)
            self.assertIn("시간대 조건(", text, q)


if __name__ == "__main__":
    unittest.main()
