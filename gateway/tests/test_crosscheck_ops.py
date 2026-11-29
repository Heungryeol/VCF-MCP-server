"""brcm-setup crosscheck --only ops against the real Ops tool code (2026-10-19).

The same lab-shaped data feeds two sides: the tools (product_mcp.ToolService over a REST double) and
crosscheck's own plain reads (an Ops double). Every check must PASS -- a wording change in the tools'
replies that the crosscheck regexes no longer read fails here, not first on the lab.
Numbers are the 159 lab's (ops-probe of ks-mgmt-cl01, 2026-10-19).

Run with:  cd gateway/tests && python -m unittest test_crosscheck_ops
"""
from __future__ import annotations

import asyncio
import json
import os
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first (#659 G-33, R677-2)
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
for p in (os.path.join(ROOT, "gateway", "src"), os.path.join(ROOT, "servers", "vcf-ops-mcp", "src")):
    if p not in sys.path:
        sys.path.insert(0, p)

NOW = int(time.time() * 1000)
H, D = 3_600_000, 86_400_000


def res(i, name, kind, gone=False):
    return {"identifier": i, "resourceKey": {"name": name, "resourceKindKey": kind, "adapterKindKey": "VMWARE"},
            "resourceHealth": "GREY" if gone else "GREEN",
            "resourceStatusStates": [{"resourceState": "NOT_EXISTING" if gone else "STARTED"}]}


KINDS = {"ClusterComputeResource": [res("c1", "ks-mgmt-cl01", "ClusterComputeResource")],
         "HostSystem": [res("h1", "esx08.rainbow.lab", "HostSystem"), res("h2", "esx09.rainbow.lab", "HostSystem")],
         "VirtualMachine": [res("v1", "ks-ops", "VirtualMachine"), res("v2", "bvx-mcp", "VirtualMachine"),
                            res("v3", "ks-vsp-d229f", "VirtualMachine"),
                            res("v9", "brcm-mcp-photon5-build", "VirtualMachine", gone=True)],
         "Datastore": [res("d1", "esx08-datastore-bay9", "Datastore"), res("d2", "ks-mgmt-cl01-ds-vsan01", "Datastore")]}
# h2 also holds the deleted VM v9 (its last values stay in the latest query): neither side may count it.
CHILDREN = {"c1": KINDS["HostSystem"], "h1": KINDS["VirtualMachine"][:2], "h2": KINDS["VirtualMachine"][2:]}
LATEST = {"OnlineCapacityAnalytics|cpu|demand|capacityRemaining": {"c1": 103454.1015625},
          "OnlineCapacityAnalytics|mem|demand|capacityRemaining": {"c1": 448564128.0},
          "OnlineCapacityAnalytics|diskspace|demand|capacityRemaining": {"c1": 77520.6875},
          "OnlineCapacityAnalytics|cpu|demand|timeRemaining": {"c1": 31.0},
          "OnlineCapacityAnalytics|mem|demand|timeRemaining": {"c1": 14.0},
          "OnlineCapacityAnalytics|diskspace|demand|timeRemaining": {"c1": 291.0},
          "OnlineCapacityAnalytics|capacityRemainingPercentage": {"c1": 18.633207321166992, "d1": 99.5, "d2": 40.0},
          "OnlineCapacityAnalytics|diskspace|total|timeRemaining": {"d1": 400.0, "d2": 55.0},
          "OnlineCapacityAnalytics|diskspace|total|capacityRemaining": {"d1": 3558.3, "d2": 9000.0},
          "cpu|demandmhz": {"v1": 4000.0, "v2": 501.4, "v3": 3000.0, "v9": 9999.0},
          "mem|host_demand": {"v1": 30_000_000.0, "v2": 688029.0, "v3": 20_000_000.0, "v9": 1.0},
          "net|usage_average": {"v1": 120.0, "v2": 15.0, "v3": 300.0, "v9": 9000.0}}
# 24 h of 5-minute memory samples for the cluster; 31 daily CPU averages per VM (v9 is the deleted VM
# that rose most -- it must not win).
SERIES = {("c1", "mem|usage_average"): [(NOW - (287 - i) * 300_000, 58.5 + i * 0.0025) for i in range(288)]}
for vid, (a, b) in {"v1": (40.0, 42.0), "v2": (1.0, 1.4), "v3": (10.0, 25.0), "v9": (0.0, 43.94)}.items():
    SERIES[(vid, "cpu|usage_average")] = [(NOW - (30 - i) * D, a + (b - a) * i / 30) for i in range(31)]
ALERTS = ([{"alertId": f"n{i}", "resourceId": "h1", "alertDefinitionName": "NTP Servers are not reachable",
            "alertLevel": "WARNING", "status": "ACTIVE" if i == 0 else "CANCELED", "controlState": "OPEN",
            "startTimeUTC": NOW - i * H} for i in range(20)]
          + [{"alertId": "x", "resourceId": "c1", "alertDefinitionName": "Objects are not receiving data from adapter instance",
              "alertLevel": "IMMEDIATE", "status": "ACTIVE", "controlState": "OPEN", "startTimeUTC": NOW - 10 * D}])


def series_of(rids, key, begin, end):
    out = []
    for rid in rids:
        pts = [(t, x) for t, x in SERIES.get((rid, key), []) if begin <= t <= end]
        if pts:
            out.append({"resourceId": rid, "stat-list": {"stat": [{"statKey": {"key": key},
                        "timestamps": [t for t, _ in pts], "data": [x for _, x in pts]}]}})
    return {"values": out}


def latest_of(rids, keys):
    return {"values": [{"resourceId": rid, "stat-list": {"stat": [{"statKey": {"key": k}, "data": [LATEST[k][rid]]}
                                                                    for k in keys if rid in LATEST.get(k, {})]}}
                       for rid in rids if any(rid in LATEST.get(k, {}) for k in keys)]}


def alerts_of(body):
    rng = body.get("startTimeRange")
    crit = body.get("alertCriticality")
    return {"alerts": [a for a in ALERTS if (not body.get("activeOnly") or a["status"] == "ACTIVE")
                       and (not crit or a["alertLevel"] in crit)
                       and (not rng or rng["startTime"] <= a["startTimeUTC"] <= rng["endTime"])]}


def all_resources():
    return [r for rs in KINDS.values() for r in rs]


class ToolRest:
    """The REST double the tools see."""

    async def send(self, prepared):
        url, q = str(prepared.url), prepared.query or {}
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else (prepared.body or {})
        if "/relationships/" in url:
            rid = url.split("/resources/")[1].split("/")[0]
            return 200, {"resourceList": CHILDREN.get(rid, [])}, {}
        if "alerts/query" in url:
            return 200, alerts_of(body), {}
        if "stats/latest/query" in url:
            return 200, latest_of(body["resourceId"], body["statKey"]), {}
        if "stats/query" in url:
            return 200, series_of(body["resourceId"], body["statKey"][0], body["begin"], body["end"]), {}
        if "/stats" in url:
            rid = url.split("/resources/")[1].split("/")[0]
            key = (q.get("statKey") or [""])
            key = key[0] if isinstance(key, list) else key
            return 200, series_of([rid], key, int(q.get("begin")), int(q.get("end"))), {}
        kind = q.get("resourceKind")
        kind = kind[0] if isinstance(kind, list) else kind
        if kind:
            return 200, {"resourceList": KINDS.get(kind, [])}, {}
        names = q.get("name") or []
        ids = q.get("resourceId") or []
        names = [names] if isinstance(names, str) else names
        rows = [r for r in all_resources()
                if (names and any(n.lower() in r["resourceKey"]["name"].lower() for n in names))
                or (ids and r["identifier"] in ids)]
        return 200, {"resourceList": rows}, {}

    async def health(self):
        return {"reachable": True}


class ApiDouble:
    """crosscheck's own plain reads."""

    async def existing(self, kind, adapter="VMWARE"):
        return [r for r in KINDS.get(kind, []) if r["resourceStatusStates"][0]["resourceState"] != "NOT_EXISTING"]

    async def stat(self, ids, key):
        return {rid: LATEST[key][rid] for rid in ids if rid in LATEST.get(key, {})}

    async def get(self, path, **params):
        if "/relationships/children" in path:
            return {"resourceList": CHILDREN.get(path.split("/resources/")[1].split("/")[0], [])}
        rid = path.split("/resources/")[1].split("/")[0]
        return series_of([rid], params["statKey"], params["begin"], params["end"])

    async def post(self, path, body):
        if "alerts/query" in path:
            return alerts_of(body)
        return series_of(body["resourceId"], body["statKey"][0], body["begin"], body["end"])


class McpDouble:
    def __init__(self, svc):
        self.svc = svc

    def ask(self, tool, request, name=""):
        box = {}

        def run():
            loop = asyncio.new_event_loop()
            try:
                svc = self.svc
                if tool == "ops_get_metric":
                    coro = svc._metric_query(request, name, svc._detect_stat_key(request), None)
                else:
                    coro = svc.query(request, name=name)
                box["out"] = loop.run_until_complete(coro)
            finally:
                loop.close()
        t = threading.Thread(target=run)
        t.start()
        t.join()
        return box["out"]


class TestOpsCrosscheck(unittest.TestCase):
    def test_every_ops_check_passes_against_the_real_tool_code(self):
        from brcm_mcp import crosscheck as cc
        from product_mcp.config import Config
        from product_mcp.spec_index import ApiIndex
        from product_mcp.tools import ToolService
        index = ApiIndex()
        with open(os.path.join(ROOT, "servers", "vcf-ops-mcp", "specs", "vcf-ops.json"), encoding="utf-8") as fh:
            index.add_spec(json.load(fh), "vcf-ops")
        svc = ToolService(Config(api_host="ops", api_user="u", api_password="p", max_response_chars=1500),
                          index, ToolRest())
        lines = []
        rep = cc.Report(out=lines.append)
        asyncio.run(cc.ops_checks(ApiDouble(), McpDouble(svc), rep))
        text = "\n".join(lines)
        self.assertEqual(rep.fails, 0, text)
        self.assertGreaterEqual(rep.passes, 17, text)
        self.assertIn("VM whose CPU usage rose most in 30 days (existing VMs): API=ks-vsp-d229f  tool=ks-vsp-d229f", text)
        # 103454 MHz / avg(4000, 501.4, 3000) -- v9 (9999 MHz, deleted) left out on both sides.
        self.assertIn("VMs that fit by CPU: API=41  tool=41", text)

    def test_table_reader(self):
        from brcm_mcp import crosscheck as cc
        rows = cc.md_tables("head\n\n| A | B(x) |\n|---|---|\n| kr | 1,234.5 GB |\n\nfoot")[0]
        self.assertEqual(cc.num(cc.cell(rows, "B", "kr")), 1234.5)


if __name__ == "__main__":
    unittest.main()
