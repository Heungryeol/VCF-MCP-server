"""1.1 에 넣는 Ops 묶음(#956 O-58·O-64·O-65·O-70·O-73, #1134 F-3, #1166 뒤 알림): 조건을 말없이 버리거나 다른 대상으로 답하던 문장.

The Ops bundle for 1.1: sentences whose condition was dropped in silence, or that were answered for another object.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_v11_ops_1224
"""
import asyncio
import json
import time
import unittest

from fastmcp import Client

import test_resolved_alerts_only_1165 as R
import test_scope_trend as T
import test_smoke as S
from product_mcp import paging
from product_mcp.server import build_server


def names(reply):
    return [ln.split("|")[1].strip() for ln in str(reply).splitlines() if ln.startswith("| ")][1:]


def ask(q):
    paging.clear()
    return T.ask(T.service(T.Lab()), q) or {}


def call(tool, **args):
    """The real tool call, as the model makes it."""
    paging.clear()
    svc = T.service(T.Lab())

    async def go():
        async with Client(build_server(svc.config, svc.index, T.Lab())) as c:
            got = await c.call_tool(tool, args, raise_on_error=False)
            return "".join(getattr(x, "text", "") for x in got.content)
    return json.loads(asyncio.run(go()))


class TestABareCpuRankingRanks(unittest.TestCase):
    LOW = ["bvx-mcp", "ks-vsp-d229f", "ks-ops", "prod-db"]          # 1.4, 25, 40, 95 %
    IN_CL01 = ["bvx-mcp", "ks-vsp-d229f", "ks-ops"]

    def test_the_wording_our_ask_back_recommends(self):
        for q, want in (("CPU 가장 낮은 VM 5개", self.LOW), ("CPU 제일 낮은 VM", self.LOW), ("CPU 하위 2개 VM", self.LOW[:2]),
                        ("CPU 가장 높은 VM 3개", self.LOW[:0:-1]), ("CPU 제일 높은 VM 3개 보여줘", self.LOW[:0:-1]),
                        ("CPU 높은 VM 5개", self.LOW[::-1]), ("클러스터에서 CPU 하위 5개 VM", self.LOW),
                        ("ks-mgmt-cl01 클러스터에서 CPU 하위 5개 VM", self.IN_CL01),
                        ("ks-mgmt-cl01 클러스터에서 CPU 가장 낮은 VM 2개", self.IN_CL01[:2]),
                        ("ks-mgmt-cl01 CPU 상위 2개 VM", ["ks-ops", "ks-vsp-d229f"])):
            with self.subTest(q=q):
                self.assertEqual(names(ask(q).get("reply")), want)

    def test_a_cluster_name_before_the_low_side(self):
        for q in ("ks-mgmt-cl01 CPU 사용률 낮은 VM 5개", "ks-mgmt-cl01 CPU 낮은 VM 5개"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(names(out.get("reply")), self.IN_CL01)
                self.assertTrue(out["reply"].startswith("ks-mgmt-cl01 의 VM "), out["reply"])

    def test_the_low_side_does_what_the_high_side_does(self):
        for low, high in (("낮은 VM 5개", "높은 VM 5개"), ("이 낮은 VM 2개", "이 높은 VM 2개"), ("은 낮은 VM 알려줘", "은 높은 VM 알려줘"),
                          ("낮은 VM top 2", "높은 VM top 2")):
            for head in ("ks-mgmt-cl01 클러스터에서 CPU 사용률", "esx08 호스트에서 CPU 사용률", "ks-mgmt-cl01 에서 CPU 사용률"):
                with self.subTest(head=head, low=low):
                    down, up = (ask(f"{head}{'' if t[0] in '이은' else ' '}{t}")["reply"].splitlines()[0] for t in (low, high))
                    self.assertIn("하위", down)
                    self.assertEqual(down.replace("하위", "상위"), up)
        for q in ("nosuch-cl77 클러스터에서 CPU 사용률 낮은 VM 5개", "esx08 호스트에서 CPU 사용률 낮은 호스트 5대"):
            self.assertIn("낮은 쪽을 물으신", str(ask(q).get("suggested_reply")), q)

    def test_a_name_that_is_no_scope_is_not_dropped(self):
        # prod-db is a VM: ranking every VM would drop the name in silence.
        for q in ("prod-db CPU 사용률 낮은 VM 5개", "nosuch-cl77 CPU 사용률 낮은 VM 5개"):
            with self.subTest(q=q):
                self.assertFalse(ask(q).get("reply"))

    def test_the_calls_the_model_makes(self):
        for tool, args in (("ops_top_n", {"request": "CPU 가장 낮은 VM 5개", "metric": "CPU"}),
                           ("ops_top_n", {"request": "CPU 가장 낮은 VM 5개", "metric": "cpu", "kind": "VirtualMachine"}),
                           ("ops_top_n", {"request": "클러스터에서 CPU 하위 5개 VM", "metric": "CPU 사용률"}),
                           ("ops_get_metric", {"request": "CPU 가장 낮은 VM 5개", "metric": "CPU"}),
                           ("ops_get_metric", {"request": "CPU 하위 5개 VM"})):
            with self.subTest(tool=tool, args=args):
                self.assertEqual(names(call(tool, **args).get("reply")), self.LOW)
        # With the name argument the cluster word was taken for the kind and the bottom came out as the top.
        for q in ("ks-mgmt-cl01 클러스터에서 CPU 하위 5개 VM", "ks-mgmt-cl01 클러스터에서 CPU 사용률 하위 5개 VM", "CPU 하위 5개 VM"):
            with self.subTest(q=q):
                for tool, more in (("ops_query", {}), ("ops_get_metric", {"metric": "CPU"})):
                    out = call(tool, request=q, name="ks-mgmt-cl01", **more)
                    self.assertEqual(names(out.get("reply")), self.IN_CL01, tool)
        self.assertEqual(names(call("ops_query", request="CPU 높은 VM 5개", name="esx08").get("reply")), ["ks-ops", "bvx-mcp"])

    def test_the_plain_low_side_in_the_calls(self):
        """The model sends metric="CPU" or the cluster as `name` (#1202 QA)."""
        for more in ({"metric": "CPU"}, {"metric": "cpu", "kind": "VirtualMachine"}):
            self.assertEqual(names(call("ops_top_n", request="CPU 낮은 VM 5개", **more).get("reply")), self.LOW, more)
        for tool, more in (("ops_query", {}), ("ops_get_metric", {"metric": "CPU"})):
            for q in ("CPU 낮은 VM 5개", "CPU 사용률 낮은 VM 5개"):
                self.assertEqual(names(call(tool, request=q, name="ks-mgmt-cl01", **more).get("reply")), self.IN_CL01, (tool, q))
        self.assertEqual(names(ask("지금 CPU 가장 높은 VM").get("reply")), self.LOW[::-1])
        self.assertTrue(ask("CPU 낮은 VM 3개 있어?")["reply"].startswith("값이 가장 낮은 3개입니다"))

    def test_other_sentences_are_left_alone(self):
        svc = T.service(T.Lab())
        for q in ("CPU 가장 낮은 VM 말고 높은 VM 3개", "CPU 하위 5개 VM 메모리", "CPU ready 가장 높은 VM 5개", "CPU 적은 VM 5개",
                  "CPU 많은 VM 5개", "vCPU 가장 높은 VM", "ks-mgmt-cl01 클러스터에서 CPU 낮은 VM 5개", "CPU 가장 높은 시간대",
                  "nosuch-cl77 클러스터에서 CPU 사용률 낮은 VM 5개", "esx08 호스트에서 CPU 사용률 낮은 호스트 5대", "CPU 가장 높은 VM 의 메모리 추이"):
            with self.subTest(q=q):
                self.assertEqual(asyncio.run(svc._rank_canonical(q)), q)


class TestADisconnectOfAnotherHostIsNotTheAnswer(unittest.TestCase):

    def lost(self, q):
        d = S.DisconnectClient
        hosts = [{"id": f"h{i}", "name": f"esx{i:02d}.rainbow.lab"} for i in (8, 9, 11)]
        alerts = [d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S - n * 86400_000,
                           d.S - n * 86400_000 + 600_000, rid) for n, rid in enumerate(("h9", "h8", "h11"))]
        svc = S.TestHostDisconnectGivesCircumstancesNotACause()._leaky(alerts, hosts=hosts)
        real = svc.client.send

        async def send(prepared):
            kind = (prepared.query or {}).get("resourceKind")
            if "ClusterComputeResource" in (kind if isinstance(kind, list) else [kind]):
                return 200, {"resourceList": [{"id": "c1", "name": "ks-mgmt-cl01"}]}, {}
            return await real(prepared)
        svc.client.send = send
        paging.clear()
        return asyncio.run(svc.query(request=q)) or {}

    def test_a_name_that_is_no_host_is_said(self):
        for q, name in (("vm-gpu 응답 없음 알림 원인", "vm-gpu"), ("nosuch99 호스트 끊긴 적 있어?", "nosuch99"),
                        ("10.0.0.9 끊긴 적", "10.0.0.9"), ("지난 7일 prod-web-01 서버 언제 끊겼어?", "prod-web-01"),
                        ("prod-web-01 is not responding 원인", "prod-web-01")):
            with self.subTest(q=q):
                out = self.lost(q)
                self.assertEqual(out.get("error"), "not_found", out)
                self.assertIn(f"'{name}'", out["detail"])

    def test_sentences_about_the_hosts_keep_their_table(self):
        for q in ("호스트 끊긴 적 있어?", "ks-mgmt-cl01 호스트 끊긴 적 있어?", "vcenter 와 연결 끊긴 호스트 있어?",
                  "호스트가 vcenter 10.0.0.5 와 연결 끊긴 적 있어?", "vmnic1 연결 끊긴 적 있어?", "8.0u3 업그레이드 후 끊긴 호스트 있어?"):
            with self.subTest(q=q):
                self.assertIn("esx09.rainbow.lab vCenter disconnect", str(self.lost(q).get("reply")))

    def test_the_other_end_of_the_connection_is_no_subject(self):
        """The hosts were lost and the name is what they were lost from: "'ks-vcs9-mgmt' 호스트: 0개" (#1202 QA)."""
        for q in ("ks-vcs9-mgmt vCenter 연결 끊긴 호스트 있어?", "ks-vcs9-mgmt vCenter와 연결 끊긴 호스트", "지난 7일 ks-vcs9-mgmt 연결 끊긴 호스트",
                  "ks-dc01 끊긴 호스트 있어?", "ks-vcs9-mgmt disconnected hosts", "ks-mgmt-cl01 끊긴 호스트",
                  "10.0.0.5 vCenter 연결 끊긴 호스트", "ds-nfs01 연결 끊긴 호스트", "nsx-mgr 연결 끊긴 호스트 있어?"):
            with self.subTest(q=q):
                self.assertTrue(str(self.lost(q).get("reply")).startswith("esx09.rainbow.lab"), q)

    def test_not_to_leave_out_is_no_exclusion(self):
        for q in ("esx08 빼지 말고 끊긴 적", "esx08 빼먹지 말고 호스트 끊긴 적", "esx08 제외 없이 호스트 끊긴 적", "esx08 제외하지 않고 호스트 끊긴 적"):
            with self.subTest(q=q):
                self.assertTrue(str(self.lost(q).get("reply")).startswith("esx08.rainbow.lab"), q)
        for q, host in (("esx08~09 빼고 esx11 끊긴 적", "esx11"), ("esx08~11 빼고 esx09 끊긴 적", "esx09")):
            self.assertTrue(str(self.lost(q).get("reply")).startswith(host), q)
        self.assertEqual(self.lost("esx08 말고도 끊긴 호스트 있어?").get("error"), "no_match")

    def test_a_host_left_out_is_not_the_answer(self):
        for q in ("esx08 빼고 호스트 끊긴 적 있어?", "esx08 은 빼줘 호스트 끊긴 이력", "without esx08 호스트 끊긴 이력",
                  "esx08, esx09 빼고 호스트 끊긴 적 있어?", "esx08 말고 다른 호스트 끊긴 적 있어?", "esx08~11 제외하고 끊긴 적 있어?",
                  "esx08 ~ esx11 빼고 호스트 끊긴 적 있어?", "esx08부터 esx11까지 빼고 끊긴 호스트 있어?", "esx08-11 제외하고 끊긴 적 있어?"):
            with self.subTest(q=q):
                out = self.lost(q)
                self.assertEqual(out.get("error"), "no_match", out)
                self.assertNotIn("vCenter disconnect", str(out))
        for q, host in (("esx09 말고 esx08 끊긴 적 있어?", "esx08"), ("esx09 아니고 esx08 끊긴 적 있어?", "esx08"),
                        ("esx08 끊긴 원인이 네트워크 말고 뭐야?", "esx08"), ("esx08~09 끊긴 적 있어?", "esx09"), ("nosuch99 빼고 호스트 끊긴 적 있어?", "esx09")):
            with self.subTest(q=q):
                self.assertTrue(str(self.lost(q).get("reply")).startswith(host + ".rainbow.lab"), q)

    def test_a_list_with_middle_dots(self):
        for q in ("esx08·09·10 끊긴 적 있어?", "esx08·09·10 응답 없음 알림 원인", "esx08, 09, 10 응답 없음 알림 원인"):
            with self.subTest(q=q):
                line = str(self.lost(q).get("reply")).splitlines()[0]
                self.assertTrue(line.startswith("esx09.rainbow.lab"), line)      # the latest of esx08 and esx09
                self.assertIn("'esx10'", line)
        self.assertTrue(str(self.lost("esx08·30일 끊긴 적 있어?").get("reply")).startswith("esx08.rainbow.lab"))


class TestAnExclusionNotReadIsNotTheScope(unittest.TestCase):

    def test_capacity_and_runway(self):
        for q in ("ks-mgmt-cl01 은 빼줘 용량 남은 기간", "용량 남은 기간 without ks-mgmt-cl01", "esx08 도 빼고 용량 남은 기간",
                  "esx08 은 빼줘 호스트 용량 남은 기간", "esx08~11 빼고 용량 남은 기간", "esx08~11 제외하고 CPU 사용률 상위 3개 VM", "VM 몇 개 더 만들 수 있어 without ks-mgmt-cl01"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertFalse(out.get("reply"), out)
                self.assertIn("뺄 이름을 읽지 못했습니다", str(out.get("suggested_reply")))

    def test_a_bare_cpu_ranking_is_refused_alike(self):
        for q in ("esx08~09 제외하고 CPU 상위 5개 호스트", "esx08 빼고 CPU 높은 호스트", "esx08 빼고 CPU 상위 5개 VM", "ks-mgmt-cl01 제외하고 CPU 낮은 VM 5개"):
            out = ask(q)
            self.assertFalse(out.get("reply"), q)
            self.assertRegex(str(out.get("suggested_reply")), "아직 계산하지 못합니다|뺄 이름을 읽지 못했습니다", q)
        self.assertIn("아직 계산하지 못합니다", str(call("ops_top_n", request="esx08 빼고 CPU 상위 5개 VM", metric="CPU")))

    def test_not_to_leave_out_is_the_scope(self):
        for q in ("ks-mgmt-cl01 빼지 말고 용량 남은 기간", "ks-mgmt-cl01 도 빼지 말고 용량 남은 기간", "ks-mgmt-cl01 제외 없이 용량 남은 기간"):
            self.assertEqual(names(ask(q).get("reply")), ["ks-mgmt-cl01"], q)
        self.assertTrue(ask("ks-mgmt-cl01 빼지 말고 CPU 사용률 상위 5개 VM")["reply"].startswith("ks-mgmt-cl01 의 VM "))

    def test_what_was_answered_still_is(self):
        self.assertEqual(names(ask("ks-mgmt-cl01 용량 남은 기간").get("reply")), ["ks-mgmt-cl01"])
        self.assertIn("exclusion not applied", ask("ks-mgmt-cl01 빼고 용량 남은 기간")["reply"])


class TestResolvedAlertsLeftOutOfAPeriod(unittest.TestCase):

    def test_the_period_without_the_resolved(self):
        for q in ("해결된 알림은 제외하고 지난 7일 알림", "해결된 알림 말고 지난 7일 알림", "지난 7일 알림 해결된 것 빼고",
                  "지난 7일 알림 excluding resolved alerts", "해결된 알림은 제외하고 지난 7일 가장 오래된 알림",
                  "해결된 알림은 빼고 지난 7일 정보 알림"):
            with self.subTest(q=q):
                client = R.LabClient()
                paging.clear()
                first = R._ask(q, client)["reply"].splitlines()[0]
                self.assertIn("진행 중(ACTIVE) 3건", first)
                self.assertIn("해소된 알림 제외 -- resolved excluded", first)
                # Never activeOnly together with a period: a server may refuse the pair or ignore it.
                self.assertFalse(any(b.get("activeOnly") and b.get("startTimeRange") for b in client.bodies))

    def test_a_full_page_is_said(self):
        client = R.LabClient()
        client.alerts = (client.alerts * 200)[:1000]
        paging.clear()
        first = R._ask("해결된 알림은 제외하고 지난 7일 알림", client)["reply"].splitlines()[0]
        self.assertRegex(first, r"진행 중\(ACTIVE\) 4\d\d건")
        self.assertIn("읽은 1,000건 안에서만 거른 수라 더 있을 수 있습니다", first)
        paging.clear()
        self.assertIn("1,000건", R._ask("해결된 알림은 제외하고 지난 7일 알림 현황", client)["reply"].splitlines()[0])

    def test_the_summary_does_not_count_the_resolved_as_zero(self):
        paging.clear()
        first = R._ask("해소된 알림 빼고 지난 7일 알림 현황")["reply"].splitlines()[0]
        self.assertIn("알람 3건(진행 중 3건, 해소된 알림 제외", first)
        self.assertNotIn("해소 0건", first)

    def test_none_left_says_what_was_left_out(self):
        for q, said in (("해결된 알림 제외하고 지난 7일 알림", True), ("해결된 알림 제외하고 지난 7일 알림 현황", True), ("해결된 알림 제외하고 지난 7일 심각 알림", True),
                        ("지난 7일 해결된 알림", False), ("진행 중인 알림 보여줘", False)):
            with self.subTest(q=q):
                client = R.LabClient()
                client.alerts = [dict(a, status="CANCELED") for a in client.alerts] if q != "지난 7일 해결된 알림" else [a for a in client.alerts if a["status"] == "ACTIVE"]
                paging.clear()
                first = R._ask(q, client)["reply"].splitlines()[0]
                self.assertIn("0건", first)
                self.assertEqual("해소된 알림 제외(resolved excluded" in first, said, first)

    def test_the_opposite_wordings_keep_every_alert(self):
        for q in ("해결된 알림 제외 없는 지난 7일 알림", "해결된 알림 제외 안 해도 돼 지난 7일 알림", "해결된 알림 제외 없이 지난 7일 알림", "해결된 알림 제외 안 하고 지난 7일 알림", "해결된 알림 제외 말고 포함해서 지난 7일 알림",
                  "해결된 알림 제외 하지 않고 지난 7일 알림", "해결된 알림 안 빼고 지난 7일 알림", "지난 7일 알림 without excluding resolved alerts",
                  "지난 7일 알림", "해결된 알림은 제외하지 말고 지난 7일 알림", "해결된 알림 말고도 지난 7일 알림",
                  "해결된 알림도 포함해서 지난 7일 알림", "진행 중인 알림 빼고 지난 7일 알림"):
            with self.subTest(q=q):
                paging.clear()
                self.assertIn("알림(Alerts) 7건 중", R._ask(q)["reply"].splitlines()[0])


class TestTheNextPageIsFound(unittest.TestCase):
    """Taking one row off at a time from all that was left held the gateway 74 s at 10,000 rows (#1188 review)."""

    @staticmethod
    def render(head, rows):
        return {"reply": head + "\n" + "\n".join(f"| {r['n']} |" for r in rows)}

    def pages(self, rows, cap):
        paging.clear()
        paging.remember("t", rows, 1, True)
        out, shown = [], 1
        while shown < len(rows):
            page = paging.next_page(self.render, lambda o: len(o["reply"]) <= cap)
            n = page["reply"].count("| ")
            out.append((shown, n, page["reply"]))
            shown += n
        return out

    def test_it_is_the_page_one_at_a_time_gave(self):
        for width in (1, 7, 40):
            rows = [{"n": "x" * (1 + i * width % 41) + str(i)} for i in range(230)]
            for cap in (60, 300, 1_500, 100_000):
                for start, n, reply in self.pages(rows, cap):
                    k = len(rows) - start           # the old search
                    while k > 1:
                        end = start + k
                        note = paging.rest_note(end, len(rows))
                        head = f"t 이어서(continued): 전체 {len(rows)}건 중 {start + 1}~{end}번째." + (" " + note if note else "")
                        if len(self.render(head, rows[start:end])["reply"]) <= cap:
                            break
                        k -= 1
                    self.assertEqual(n, k, (width, cap, start))

    def test_ten_thousand_rows(self):
        rows = [{"n": f"vm-{i:05d}"} for i in range(10_000)]
        paging.clear()
        paging.remember("t", rows, 90, True)
        t = time.process_time()
        paging.next_page(self.render, lambda o: len(json.dumps(o, ensure_ascii=False)) <= 2_800)
        self.assertLess(time.process_time() - t, 1.0)


class TestADayConditionOverManyObjectsIsSaid(unittest.TestCase):

    def test_it_is_not_dropped(self):
        for q in ("지난 30일 평일 빼고 클러스터 CPU 추이", "지난 30일 주말 빼고 클러스터 CPU 추이", "지난 30일 평일만 클러스터 CPU 추이",
                  "지난 7일 업무 시간 CPU 사용률 상위 5개 VM"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertFalse(out.get("reply"), out)
                self.assertIn("시간대 조건(", str(out.get("suggested_reply")))
        out = call("ops_top_n", request="지난 30일 평일 빼고 클러스터 CPU 추이", metric="CPU 사용률")
        self.assertIn("시간대 조건(", str(out.get("suggested_reply")))

    def test_a_period_that_is_the_condition_is_read(self):
        for q in ("지난 30일 클러스터 CPU 추이", "지난 주말 클러스터 CPU 추이", "어제 새벽 CPU 사용률 상위 5개 VM"):
            with self.subTest(q=q):
                self.assertNotIn("시간대 조건(", str(ask(q).get("suggested_reply")))


class TestARankingWithNoKindIsAskedBack(unittest.TestCase):

    def test_no_internal_error(self):
        for q in ("CPU 많이 쓰는 거 top 5", "메모리 많이 쓰는 거 top 5", "top 5 cpu"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertEqual(out.get("error"), "no_kind", out)
                self.assertIn("대상 종류와 지표를", out["suggested_reply"])
        self.assertEqual(call("ops_get_metric", request="CPU 많이 쓰는 거 top 5", metric="CPU 사용률").get("error"), "no_kind")


class Down(T.Lab):
    """Every read fails: by an exception, or with an HTTP status."""
    status = None

    async def send(self, prepared):
        if self.status is None:
            raise TimeoutError("t")
        return self.status, {"message": "boom"}, {}


class Down500(Down):
    status = 500


class TestAnInternalErrorIsSaidInKorean(unittest.TestCase):
    """#1134 F-3: "TimeoutError: t", the body of an HTTP 500 and "missing required query parameter(s)" were all the user was shown."""

    def test_a_failed_read(self):
        for lab, why in ((Down, "TimeoutError"), (Down500, "HTTP 500")):
            for q in ("인증 소스 목록", "정책 목록", "노드 상태"):
                paging.clear()
                out = T.ask(T.service(lab()), q)
                self.assertEqual(out["suggested_reply"], f"Operations 조회에 실패했습니다({why}). 값이 없다는 뜻이 아닙니다. 잠시 뒤 다시 물어보거나 Operations 연결과 계정을 확인해 주세요.", (q, out))
                self.assertEqual((out.get("error"), out.get("detail")) if lab is Down else out.get("status"), ("request_failed", "TimeoutError: t") if lab is Down else 500)

    def test_what_the_words_are(self):
        said = T.service(T.Lab())._failure_said
        self.assertIn("(no route)", said({"error": "invalid_arguments", "detail": "missing required query parameter(s): resourceId"}))
        self.assertIn("'esx99' 이름의 객체를", said({"error": "not_found", "detail": "no object named 'esx99' in /api/x"}, "esx99"))
        self.assertIn("'esx99' 의 값인지 확인하지 못했습니다", said({"error": "unverified_name", "detail": "/api/x returned rows with no name field"}, "esx99"))
        # Already in Korean, for the model to mend, or no failure: as before.
        for out in ({"error": "no_metric", "detail": "'양자' 에서 지표를 알아내지 못했습니다."}, {"error": "invalid_arguments", "detail": "unknown query parameter 'x'"}, {"error": "blocked_by_policy", "detail": "read only"},
                    {"ok": True, "status": 200}, {"error": "not_found", "detail": "no object named 'x' in /api/x"}):
            self.assertEqual(said(out), "", out)
        guard = T.service(T.Lab())._no_bare_empty
        for out in ({"error": "request_failed", "detail": "t", "suggested_reply": "x"}, {"error": "request_failed", "detail": "t", "redirect": "other_tool"}):
            self.assertEqual(guard("q", dict(out)), out)


if __name__ == "__main__":
    unittest.main()
