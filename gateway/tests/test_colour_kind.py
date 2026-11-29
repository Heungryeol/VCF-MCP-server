"""#659 G-04 (admin decision 2026-11-19): a colour sentence's host is told by Operations' objects, not by its name's
shape. "esx11 이 왜 RED 상태야?" already went to the merged analysis; "호스트 ks-host-07 이 왜 빨간색이야?" got
Operations' alert table alone because ks-host-07 is not esx-shaped. Runs the real products behind the handover
middleware (test_incident.Lab).
"""
from __future__ import annotations

import contextlib
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_incident as I                                       # noqa: E402
from brcm_mcp import colourkind                                 # noqa: E402

HOSTS = dict(I.OPS_OBJECTS, k7=("ks-host-07", "HostSystem"), k8=("site-a-gw", "VirtualMachine"),
             k9=("dup-01", "HostSystem"), k10=("dup-01", "VirtualMachine"))


def lab(**kw):
    with mock.patch.object(I, "OPS_OBJECTS", HOSTS):
        return I.Lab(**kw)


def marked(calls):
    return [c for c in calls if c[0] == "ops_query" and c[1].startswith(colourkind.KIND_MARK)]


class TestTheMarkIsTheProducts(unittest.TestCase):
    def test_the_two_copies_are_the_same(self):
        from product_mcp import tools
        self.assertEqual(colourkind.KIND_MARK, tools.KIND_MARK)


class TestAHostNamedAnyWay(unittest.TestCase):
    def test_a_host_operations_knows_is_the_merged_analysis(self):
        for tool in ("logs_incident", "logs_query"):
            with self.subTest(tool=tool):
                lb = lab()
                out = lb.ask(tool, "호스트 ks-host-07 이 왜 빨간색이야?")
                self.assertEqual(marked(lb.calls), [("ops_query", f"{colourkind.KIND_MARK} ks-host-07", "")])
                self.assertEqual((out.get("used") or {}).get("source"), "gateway-incident", out)

    def test_the_analysis_reads_the_hosts_connection_state(self):
        # Review R748-1: confirmed a host by Operations, the analysis still skipped vCenter's state for a name not shaped
        # esx<digit> ("ESXi 호스트 이름이 아니어서 읽지 않음") -- the very read that explains a host whose vpxa stopped.
        from brcm_mcp import incident
        lb = lab()
        out = lb.ask("logs_incident", "호스트 ks-host-07 이 왜 빨간색이야?")
        self.assertIn(("vcenter_query", incident.state_request("ks-host-07"), "ks-host-07"), lb.calls)
        self.assertNotIn("ESXi 호스트 이름이 아니어서", out.get("reply", ""))

    def test_another_kind_keeps_operations_colour_answer(self):
        for q in ("ks-vcs9-mgmt.rainbow.lab 이 왜 YELLOW 상태야?",
                  "dup-01 이 왜 RED 상태야?"):            # a host and a VM of one name: Operations shows both
            with self.subTest(q=q):
                lb = lab()
                out = lb.ask("logs_incident", q)
                self.assertLessEqual(len(marked(lb.calls)), 1)
                self.assertNotEqual((out.get("used") or {}).get("source"), "gateway-incident", out)
                self.assertIn("상태 색의 근거", out.get("reply", ""), out)

    def test_an_esx_shaped_name_goes_as_before_without_a_check(self):
        lb = lab()
        out = lb.ask("logs_incident", "esx11.rainbow.lab 이 왜 RED 상태야?")
        self.assertEqual(marked(lb.calls), [])
        self.assertEqual((out.get("used") or {}).get("source"), "gateway-incident")

    def test_only_a_read_that_found_a_host_alone_is_a_host(self):
        self.assertTrue(colourkind.is_host({"ok": True, "kinds": ["HostSystem"]}))
        for payload in (None, {"ok": False, "error": "read_failed", "kinds": []}, {"ok": True, "kinds": []},
                        {"ok": True, "kinds": ["HostSystem", "VirtualMachine"]}, {"ok": True, "kinds": ["Datastore"]}):
            with self.subTest(payload=payload):
                self.assertFalse(colourkind.is_host(payload))

    def test_switched_off_it_is_mains_answer(self):
        lb = lab()
        with mock.patch.dict(os.environ, {"BRCM_COLOUR_KIND": "off"}):
            out = lb.ask("logs_incident", "호스트 ks-host-07 이 왜 빨간색이야?")
        self.assertEqual(marked(lb.calls), [])
        self.assertIn("상태 색의 근거", out.get("reply", ""), out)


class TestTheStateOfAHostNotShapedEsx(unittest.TestCase):
    """Review R748b-1: vCenter's host table took a name by its shape, so for "ks-host-11" it answered not_found while the
    host was in its inventory, and the analysis read "vCenter 가 그 호스트를 찾지 못함" -- false. vCenter now picks the host
    by its inventory (host_info.may_name_a_host), so the state is the host's own; where it still cannot give the table
    (the SDK read failing) the line says what happened and not that the host is absent."""

    NEW = "ks-host-11.rainbow.lab"

    @contextlib.contextmanager
    def _renamed_lab(self, sdk_fails=False):
        new = self.NEW

        class Renamed(I.NotRespondingVim):
            async def collect_host_info(self):
                if sdk_fails:
                    raise RuntimeError("session expired")
                raw = await super().collect_host_info()
                for r in raw["hosts"]:
                    if r["name"] in (I.ESX11, new):
                        r["name"] = new
                        r["runtime.connectionState"] = "notResponding"
                        r["summary.quickStats"] = None
                return raw
        hosts = [dict(h, name=new, state="NOT_RESPONDING") if h["name"] == I.ESX11 else h for h in I.VC_DEMO.HOSTS]
        objs = dict(I.OPS_OBJECTS, h11=(new, "HostSystem"))
        with mock.patch.object(I.VC_DEMO, "HOSTS", hosts), mock.patch.object(I, "OPS_OBJECTS", objs), \
                mock.patch.object(I, "NotRespondingVim", Renamed):
            lb = I.Lab()
            yield lb

    def test_a_host_vcenter_has_is_read_whatever_its_name(self):
        from brcm_mcp import incident
        for q in ("ks-host-11 이 왜 빨간색이야?", f"{self.NEW} 이 왜 빨간색이야?"):
            with self.subTest(q=q):
                with self._renamed_lab() as lb:
                    out = lb.ask("logs_incident", q)
                self.assertEqual((out.get("used") or {}).get("source"), "gateway-incident", out)
                line = next(x for x in out["reply"].splitlines() if "연결 상태" in x)
                self.assertIn("응답 없음", line)
                self.assertNotIn("찾지 못함", line)
                self.assertNotIn(incident.SHAPE_UNREAD, line)

    def test_vcenter_not_giving_the_table_is_not_said_as_not_found(self):
        from brcm_mcp import incident
        for q in ("ks-host-11 이 왜 빨간색이야?", f"{self.NEW} 이 왜 빨간색이야?"):
            with self.subTest(q=q):
                with self._renamed_lab(sdk_fails=True) as lb:
                    out = lb.ask("logs_incident", q)
                    vc = [c for c in lb.calls if c[0] == "vcenter_query"]
                self.assertTrue(vc, lb.calls)
                self.assertEqual((out.get("used") or {}).get("source"), "gateway-incident", out)
                line = next(x for x in out["reply"].splitlines() if "연결 상태" in x)
                self.assertNotIn("찾지 못함", line)
                self.assertIn(incident.SHAPE_UNREAD, line)

    def test_an_esx_shaped_names_not_found_is_still_said_as_not_found(self):
        from brcm_mcp import incident
        for payload in ({"error": "not_found"}, {"error": "no_match"}):
            with self.subTest(payload=payload):
                self.assertEqual(incident.read_state(payload), {"error": "vCenter 가 그 호스트를 찾지 못함"})
                self.assertEqual(incident.read_state(payload, by_shape=False), {"error": incident.SHAPE_UNREAD})
        self.assertEqual(incident.read_state({"ok": True, "reply": "표 없음"}), {"error": "vCenter 가 연결 상태를 돌려주지 않음"})
        self.assertEqual(incident.read_state({"ok": True, "reply": "표 없음"}, by_shape=False), {"error": incident.SHAPE_UNREAD})
        self.assertEqual(incident.read_state({"error": "vim_request_failed"}, by_shape=False),
                         {"error": "vCenter 조회 실패(vim_request_failed)"})


class TestTheCheckIsBounded(unittest.TestCase):
    def test_a_slow_check_keeps_operations_colour_answer(self):
        # Review R748-4: the time limit could be removed with every test green.
        import asyncio
        lb = lab()
        real = I.OPS_T.service

        async def slow(*a, **k):
            await asyncio.sleep(3)
            return {"ok": True, "kinds": ["HostSystem"]}
        with mock.patch.dict(os.environ, {"BRCM_COLOUR_KIND_TIMEOUT": "1"}), \
                mock.patch("product_mcp.tools.ToolService._object_kinds", side_effect=slow):
            out = lb.ask("logs_incident", "호스트 ks-host-07 이 왜 빨간색이야?")
        self.assertNotEqual((out.get("used") or {}).get("source"), "gateway-incident", out)
        self.assertIn("상태 색의 근거", out.get("reply", ""), out)
        del real



class TestAHostNicsDropsChecksTheName(unittest.TestCase):
    """#768 G-62: a host NIC drop sentence with no period goes to vCenter's physical NIC table. A name that is not
    esx-shaped is checked with the same read-only kind check first: "app-01 업링크 드롭 있어?" may name a VM, and the NIC
    table would say there is no such host where main gave the VM's drop counters."""

    def drops(self, calls):
        return [c for c in calls if not c[1].startswith(colourkind.KIND_MARK)]

    def test_an_esx_shaped_name_is_the_table_without_a_check(self):
        for tool in ("ops_query", "logs_query", "vcenter_query"):       # this lab mounts no NSX
            with self.subTest(tool=tool):
                lb = lab()
                out = lb.ask(tool, "esx10 NIC 패킷 드롭 있어?")
                self.assertEqual(marked(lb.calls), [])
                self.assertEqual([c[0] for c in self.drops(lb.calls)], ["vcenter_query"], lb.calls)
                self.assertIn("물리 NIC", str(out.get("headline") or ""), out)

    def test_a_vm_keeps_mains_route(self):
        with mock.patch.object(I, "OPS_OBJECTS", dict(HOSTS, k11=("app-01", "VirtualMachine"))):
            lb = I.Lab()
        lb.ask("vcenter_query", "app-01 업링크 드롭 있어?")
        self.assertEqual(marked(lb.calls), [("ops_query", f"{colourkind.KIND_MARK} app-01", "")])
        self.assertEqual([c[0] for c in self.drops(lb.calls)], ["ops_query"], lb.calls)

    def test_a_host_vcenter_does_not_know_falls_back_to_mains_route(self):
        # ks-host-07 is a host in Operations but not in this vCenter: its "no such object" is no answer, main's route is.
        lb = lab()
        lb.ask("logs_query", "ks-host-07 업링크 드롭 있어?")
        self.assertEqual(marked(lb.calls), [("ops_query", f"{colourkind.KIND_MARK} ks-host-07", "")])
        self.assertEqual([c[0] for c in self.drops(lb.calls)], ["vcenter_query", "ops_query"], lb.calls)

    def test_a_failed_check_keeps_mains_route(self):
        lb = lab(ops="down")
        lb.ask("vcenter_query", "ks-host-07 업링크 드롭 있어?")
        self.assertNotIn("vcenter_query", [c[0] for c in self.drops(lb.calls)][:1])


if __name__ == "__main__":
    unittest.main()
