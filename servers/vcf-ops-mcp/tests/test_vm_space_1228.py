"""158, 12-28 (WebUI): "bvx-mcp 실사용 용량" 이 CPU 용량(MHz), "여유 공간이 20% 미만인 데이터스토어" 가 20 GB 미만, "유지보수 모드인 호스트 있어?" 가 "0건".
A VM's used capacity was its CPU's MHz, a free-space bound in percent was compared with gigabytes, and what was not read was given as zero."""
import asyncio
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_capacity_trend as lab  # noqa: E402
import test_ds_followups as F  # noqa: E402
from product_mcp import paging, server, vm_space  # noqa: E402
from product_mcp.tools import ToolService  # noqa: E402

VM = "bvx-mcp"
DAY = 86_400_000


class Lab(F.PctClient):
    """vsan01 has 14.5% free, which is 17,000 GB; sc-nfs01-ds 95% free of 20 GB."""
    KINDS = dict(F.PctClient.KINDS, VirtualMachine=[lab.res("v2", VM, "VirtualMachine"), lab.res("v3", "ks-ops", "VirtualMachine")])
    LATEST = dict(F.PctClient.LATEST, **{"capacity|usedSpacePct": {"d1": 0.36, "d2": 85.5, "d3": 5.0, "d4": 87.37}, "cpu|capacity_provisioned": {"v2": 9600.0, "v3": 20000.0, "c1": 400000.0},
                                         "diskspace|used": {"v2": 101.5, "v3": 300.0}, "cpu|usage_average": {"v2": 4.0, "v3": 5.0}})
    DOWN = False

    async def send(self, prepared):
        if prepared.method == "GET":
            named = (prepared.query or {}).get("name")
            if named and "/relationships/" not in str(prepared.url):
                named = named if isinstance(named, list) else [named]
                kind = (prepared.query or {}).get("resourceKind")
                kind = kind[0] if isinstance(kind, list) else kind
                return 200, {"resourceList": [r for k, rows in self.KINDS.items() if kind in (None, k) for r in rows
                                              if any(n.lower() in r["resourceKey"]["name"].lower() for n in named)]}, {}
            return await super().send(prepared)
        if self.DOWN:
            return 503, {"message": "unavailable"}, {}
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else prepared.body
        if body.get("begin"):
            vals, ends = self.LATEST.get(body["statKey"][0], {}), [body["end"] - DAY * i for i in range(6, -1, -1)]
            return 200, {"values": [{"resourceId": r, "stat-list": {"stat": [{"statKey": {"key": body["statKey"][0]}, "timestamps": ends, "data": [vals[r]] * 7}]}}
                                    for r in body["resourceId"] if r in vals]}, {}
        return await super().send(prepared)


async def _items(self, kind):
    return [{"key": "cpu|capacity_provisioned", "name": "CPU|Total Capacity", "unit": "MHz", "type": "stat"}]


def ask(q, name="", tool="", client=Lab, **args):
    svc = F.dv.service()
    svc.client = client()
    paging.clear()
    with mock.patch.object(ToolService, "_catalog_for", _items):
        if not tool:
            return asyncio.run(svc.query(request=q, name=name))
        out = asyncio.run(asyncio.run(server.build_server(svc.config, svc.index, svc.client).get_tools())[tool].fn(request=q, **args))
    return out if isinstance(out, dict) else json.loads(out)


def said(out):
    return str(out.get("reply") or out.get("suggested_reply") or out)


class TestAVmsUsedCapacity(unittest.TestCase):
    def test_is_its_disk(self):
        for rest in (" 실사용 용량", " 실사용 용량 알려줘", "의 실사용 용량은?", " 사용 용량", " 사용용량은?", " 디스크 용량", " 디스크 용량 알려줘", " 디스크 사용 용량", " VM 실사용 용량", " 실제 사용 용량이 얼마야?"):
            for name in ("", VM):
                out = ask(VM + rest, name)
                self.assertTrue(said(out).startswith(f"{VM} 의 디스크 사용량(실사용, disk space used)은 101.5 GB 입니다. 현재(current) 기준."), (rest, name, said(out)[:120]))
        self.assertIn("101.5", said(ask("실사용 용량", VM)))

    def test_another_word_or_kind_keeps_its_answer(self):
        for q in ("CPU 용량", "용량", "용량 남은 기간", "남은 용량", "메모리 사용 용량", "디스크 용량 추이", "디스크 용량 늘려줘", "디스크 용량이 부족해?", "디스크 용량 얼마 남았어?", "스냅샷 용량", "CPU 실사용 용량",
                  "디스크 용량 말고 사용 용량"):
            self.assertEqual(vm_space.asks(f"{VM} {q}", VM), "", q)
        for who in ("ks-mgmt-cl01", "esx08", "sc-nfs01-ds", "nosuch-vm01"):
            for q in (f"{who} 실사용 용량", f"{who} 디스크 용량"):
                with mock.patch.object(vm_space, "answer", mock.AsyncMock(return_value=None)):
                    before = ask(q)
                self.assertEqual(said(ask(q)), said(before), q)
        self.assertIn("Total Capacity (MHz)", said(ask("ks-mgmt-cl01 클러스터 용량")))

    def test_a_name_a_host_has_too(self):
        # Which of the two "used capacity" is asked of is not said: the sentence keeps the answer it had. The same VM alone is answered.
        for kind in ("HostSystem", "Datastore"):
            both = type("Both", (Lab,), {"KINDS": dict(Lab.KINDS, **{kind: [*Lab.KINDS.get(kind, []), lab.res("x9", VM, kind)]})})
            with mock.patch.object(vm_space, "answer", mock.AsyncMock(return_value=None)):
                before = ask(f"{VM} 실사용 용량", client=both)
            out = ask(f"{VM} 실사용 용량", client=both)
            self.assertEqual(said(out), said(before), kind)
            self.assertNotIn("disk space used", said(out), kind)

    def test_not_read_is_not_none(self):
        down = ask(f"{VM} 실사용 용량", VM, client=type("Down", (Lab,), {"DOWN": True}))
        self.assertEqual(down["error"], "read_failed")
        self.assertIn("없다는 뜻이 아닙니다", said(down))
        none = ask(f"{VM} 실사용 용량", VM, client=type("NoData", (Lab,), {"LATEST": {}}))
        self.assertEqual(none["error"], "no_data")

    def test_a_vm_that_is_off(self):
        off = type("Off", (Lab,), {"LATEST": {}, "STALE": {"diskspace|used": {"v2": 90.0}}})
        self.assertIn("90.0 GB 입니다. 마지막 수집값(last collected) 기준.", said(ask(f"{VM} 실사용 용량", VM, client=off)))

    def test_the_vms_ranked_by_it(self):
        q = "실사용 용량이 가장 큰 VM 5개는?"
        for out in (ask(q), ask(q, tool="ops_top_n"), ask(q, tool="ops_top_n", kind="VirtualMachine", metric="실사용 용량")):
            self.assertTrue(said(out).startswith("VM 디스크 사용량 현재(current) 상위 2개입니다."), said(out)[:120])
        for q in ("메모리 사용 용량이 큰 VM 5개", "실사용 용량이 큰 데이터스토어", "VM 디스크 용량", "호스트별 사용 용량"):
            self.assertEqual(vm_space.as_disk_usage(q), q)

    def test_a_percentage_is_not_gigabytes(self):
        for q in ("사용 용량이 80% 넘는 VM", "실사용 용량이 80퍼센트 이상인 VM", "사용 용량이 80프로가 넘는 VM", "사용 용량 80 ％ 초과 VM 목록", "실사용 용량 비율이 높은 VM 5개", "VMs with 사용 용량 over 80 percent"):
            self.assertEqual(vm_space.as_disk_usage(q), q)
        for tool in ("", "ops_top_n"):
            self.assertNotIn("GB", said(ask("사용 용량이 80% 넘는 VM", tool=tool)))
        self.assertEqual(vm_space.as_disk_usage("실사용 용량이 큰 VM 5개 프로젝트별"), "디스크 사용량이 큰 VM 5개 프로젝트별")


class TestFreeSpaceInPercent(unittest.TestCase):
    def rows(self, q, **args):
        out = said(ask(q, **args))
        return out, [ln.split("|")[1].strip() for ln in out.splitlines() if ln.startswith("| ") and "---" not in ln][1:]

    def test_is_compared_in_percent(self):
        low = ["esx09-datastore-bay8", "ks-mgmt-cl01-ds-vsan01"]
        field = {"tool": "ops_top_n", "kind": "Datastore", "metric": "free space", "sort": "free % asc", "top": 10}
        for q in ("여유 공간이 20% 미만인 데이터스토어 있어?", "여유 공간 20퍼센트 이하 데이터스토어", "남은 공간이 20 % 미만인 데이터스토어", "datastores with less than 20% free space"):
            for args in ({}, field):
                out, names = self.rows(q, **args)
                self.assertEqual(names, low, (q, args))
                self.assertTrue(out.startswith("데이터스토어 여유 비율(free %) 현재(current) 20.0% "), out[:80])
                self.assertIn("| 12.63 | % |", out)
        self.assertEqual(self.rows("여유 공간이 50% 이상인 데이터스토어")[1], ["esx08-datastore-bay9", "sc-nfs01-ds"])
        self.assertEqual(self.rows("데이터스토어 사용률 80% 초과", **field)[1], low)

    def test_over_a_period(self):
        out, names = self.rows("지난 7일 여유 공간이 20% 미만인 데이터스토어")
        self.assertEqual(len(names), 2)
        self.assertIn("지난 7일", out)
        self.assertIn("최소값(min) 20.0% 미만 2개", self.rows("여유 공간이 20% 미만이었던 적 있는 데이터스토어")[0])

    def test_the_most_free_is_the_least_used(self):
        """Used % of the week, by the roll-up asked for: d1 40-90, d2 85.5 all week, d3 5, d4 45 once and 87.37 now."""
        USED = {"d1": {"MIN": 40.0, "AVG": 70.0, "MAX": 90.0}, "d2": dict.fromkeys(("MIN", "AVG", "MAX"), 85.5), "d3": dict.fromkeys(("MIN", "AVG", "MAX"), 5.0),
                "d4": {"MIN": 45.0, "AVG": 80.0, "MAX": 87.37}}
        asked = []

        class Moving(Lab):
            async def send(self, prepared):
                body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else prepared.body
                if prepared.method == "GET" or not (body or {}).get("begin"):
                    return await super().send(prepared)
                asked.append((body["statKey"][0], body["rollUpType"]))
                ends = [body["end"] - DAY * i for i in range(6, -1, -1)]
                key = body["rollUpType"]
                return 200, {"values": [{"resourceId": r, "stat-list": {"stat": [{"statKey": {"key": body["statKey"][0]}, "timestamps": ends,
                                         "data": [USED[r]["AVG"]] * 6 + [USED[r][key]]}]}} for r in body["resourceId"]]}, {}

        def names(q, **args):
            asked.clear()
            out = said(ask(q, client=Moving, **args))
            return out.splitlines()[0], sorted(ln.split("|")[1].strip() for ln in out.splitlines() if ln.startswith("| ") and " % |" in ln), asked[-1:]

        called = {r["identifier"]: r["resourceKey"]["name"] for r in Lab.KINDS["Datastore"]}
        d1, d2, d3, d4 = (called[i] for i in ("d1", "d2", "d3", "d4"))
        most, least, mean = ("최대값(max)", "MIN"), ("최소값(min)", "MAX"), ("평균(avg)", "AVG")
        for q, (word, rollup), want in (
                ("여유 공간이 50% 이상이었던 적 있는 데이터스토어", most, [d1, d3, d4]), ("지난 7일 최대 여유 공간이 50% 이상인 데이터스토어", most, [d1, d3, d4]),
                ("지난 7일 최대 여유 공간이 50% 미만인 데이터스토어", most, [d2]), ("여유 공간이 50% 넘었던 데이터스토어", most, [d1, d3, d4]),
                ("지금까지 여유 공간이 50% 이상이었던 적이 있는 데이터스토어", most, [d1, d3, d4]),
                ("여유 공간이 12% 미만이었던 적 있는 데이터스토어", least, [d1]), ("지난 7일 최소 여유 공간이 12% 미만인 데이터스토어", least, [d1]),
                ("지난 7일 여유 공간이 최소 25% 이상인 데이터스토어", mean, [d1, d3]), ("지난 7일 여유 공간이 최대 25% 이하인 데이터스토어", mean, [d2, d4]),
                ("지난 7일 여유 공간이 20% 미만인 데이터스토어 최대 3개", mean, [d2]), ("지난 7일 여유 공간이 50% 이상인 데이터스토어", mean, [d3])):
            head, rows, sent = names(q)
            self.assertEqual((rows, sent), (sorted(want), [("capacity|usedSpacePct", rollup)]), (q, head))
            self.assertIn(word, head, q)
        for q in ("여유 공간이 50% 이상인 데이터스토어", "여유 공간이 50% 이상인 데이터스토어 중 여유가 가장 많은 것"):
            head, _rows, sent = names(q)
            self.assertIn("현재(current)", head, q)
            self.assertEqual(sent, [], q)
        svc = F.dv.service()
        q = "여유 공간이 20% 미만이었던 적 없는 데이터스토어"
        self.assertFalse(svc._free_pct_asked("diskspace|freespace", "Datastore", q, svc._detect_threshold(q)))

    def test_the_bound_itself(self):
        near = "esx09-datastore-bay8"
        self.assertNotIn(near, self.rows("여유 공간이 12.63% 미만인 데이터스토어")[1])
        self.assertIn(near, self.rows("여유 공간이 12.63% 이하인 데이터스토어")[1])
        self.assertIn(near, self.rows("여유 공간이 12.63% 이상인 데이터스토어")[1])
        self.assertNotIn(near, self.rows("여유 공간이 12.63% 초과인 데이터스토어")[1])
        self.assertIn(near, self.rows("여유 공간이 12.64% 미만인 데이터스토어")[1])

    def test_gigabytes_stay(self):
        svc = F.dv.service()
        for q in ("여유 공간이 100GB 미만인 데이터스토어", "여유 공간이 20 미만인 데이터스토어", "여유 공간이 1TB 미만인 데이터스토어", "여유 공간이 20% 미만이거나 100GB 미만인 데이터스토어", "여유 공간이 20% 이상 줄어든 데이터스토어"):
            self.assertFalse(svc._free_pct_asked("diskspace|freespace", "Datastore", q, svc._detect_threshold(q)), q)
        q = "여유 공간이 20% 미만인 VM"
        self.assertFalse(svc._free_pct_asked("diskspace|freespace", "VirtualMachine", q, svc._detect_threshold(q)))
        self.assertIn("20.0GB 미만 1개", self.rows("여유 공간이 20 미만인 데이터스토어")[0])


class TestNotReadIsNoNumber(unittest.TestCase):
    def test_maintenance_mode_is_asked_of_vcenter(self):
        out = said(ask("유지보수 모드인 호스트 있어?"))
        self.assertNotIn("0건", out)
        self.assertIn("vCenter 에 물어보세요", out)
        self.assertIn("Data Migration Pre-check", out)


if __name__ == "__main__":
    unittest.main()
