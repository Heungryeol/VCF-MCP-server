"""Physical topology: host -> vmnic -> switch port, and why a neighbour is missing.

159, 2026-10-21: "물리 스위치 토폴로지 상태 보여줘" was refused ("직접 그려내는
기능은 지원하지 않습니다") and "물리 토폴로지" drew vCenter -> cluster -> host
-> VM. The admin also asked that an empty neighbour say WHY -- from the vDS /
vSwitch Discovery Protocol setting -- never a generic line, never a switch
made up.
"""
import asyncio
import inspect
import os
import re
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import demo_dryrun                                              # noqa: E402
from vcenter_mcp import host_info, physical, vim_client          # noqa: E402
from vcenter_mcp.tools import slim_result, wire_len             # noqa: E402

NS = types.SimpleNamespace
VDS = "ks-mgmt-vds01"


def ask(svc, q, **kw):
    return asyncio.run(svc.query(request=q, limit=15, **kw))


def lldp(switch, port, label=None):
    return NS(device="", connectedSwitchPort=None, lldpInfo=NS(
        chassisId="00:1c:73:aa:bb:01", portId=port,
        parameter=[NS(key="System Name", value=switch),
                   NS(key="Port Description", value=label or port),
                   NS(key="System Description",
                      value="Arista Networks EOS version 4.32.1F running on an Arista Networks DCS-7050SX3-48YC8")]))


def cdp(switch, port):
    return NS(device="", lldpInfo=None, connectedSwitchPort=NS(
        devId=switch, portId=port, hardwarePlatform="cisco WS-C3850", softwareVersion="16.12.4"))


def use(kind="vds", switch=VDS, uplink="uplink1", protocol="lldp", operation="listen", readable=True):
    return {"kind": kind, "switch": switch, "uplink": uplink, "protocol": protocol,
            "operation": operation, "readable": readable}


def nic(host, dev, hint=None, uses=None, speed=25000, error=""):
    return {"host": host, "pnic": NS(device=dev, linkSpeed=NS(speedMb=speed, duplex=True) if speed else None,
                                     driver="icen", mac="00:50:56:00:00:01"),
            "hint": hint, "hint_error": error, "uses": [use()] if uses is None else uses}


def reason(rows, host, dev):
    r = next(x for x in physical.shape(rows) if x["host"] == host and x["vmnic"] == dev)
    return r["reason"]


class TestNeighbours(unittest.TestCase):
    def test_lldp_neighbour_with_port_and_vds_uplink(self):
        r = physical.shape([nic("esx08.rainbow.lab", "vmnic2", lldp("ks-tor-01", "Ethernet1/12"),
                                [use(uplink="uplink1")])])[0]
        self.assertEqual((r["switch"], r["switch_port"], r["protocol"]), ("ks-tor-01", "Ethernet1/12", "LLDP"))
        self.assertIsNone(r["reason"])
        self.assertEqual(physical._nic_line(r),
                         f"- esx08 vmnic2 (25 Gb/s) → ks-tor-01 Ethernet1/12 (LLDP) · vDS {VDS} uplink1")

    def test_cdp_neighbour(self):
        r = physical.shape([nic("h", "vmnic0", cdp("sw-core", "Gi1/0/9"), [use(protocol="cdp")])])[0]
        self.assertEqual((r["switch"], r["protocol"]), ("sw-core", "CDP"))

    def test_two_switches_are_grouped_in_the_chart(self):
        rows = physical.shape([nic("esx08", "vmnic0", lldp("ks-tor-01", "Et8/1")),
                               nic("esx08", "vmnic1", lldp("ks-tor-02", "Et8/1"), [use(uplink="uplink2")]),
                               nic("esx09", "vmnic0", lldp("ks-tor-01", "Et9/1")),
                               nic("esx09", "vmnic1", lldp("ks-tor-02", "Et9/1"), [use(uplink="uplink2")])])
        chart = physical._mermaid(rows, pairs=False, plain=False)
        self.assertEqual(chart.count("[[스위치: ks-tor-0"), 2)          # one box per switch
        self.assertEqual(len(re.findall(r"^s1 ---", chart, re.M)), 2)   # ks-tor-01: two hosts
        self.assertIn("s2 ---|Et9/1 ↔ vmnic1 25 Gb/s| h2", chart)
        self.assertIn("물리 NIC 4개, 이웃 스위치 ks-tor-01, ks-tor-02", physical.headline(rows))


class TestReasons(unittest.TestCase):
    def test_vds_discovery_off(self):
        why = reason([nic("h", "vmnic0", None, [use(operation="none")])], "h", "vmnic0")
        self.assertEqual(why["code"], "off")
        self.assertIn(f"vDS {VDS} 의 Discovery Protocol 이 꺼져 있어(operation=none) 이웃 스위치 정보를 받지 않습니다",
                      why["long"])
        self.assertIn("vDS ▸ 설정 ▸ 고급 ▸ 검색 프로토콜을 LLDP·수신(listen) 이상으로 켜면 나옵니다", why["long"])

    def test_vds_advertise_only_is_off_too(self):
        why = reason([nic("h", "vmnic0", None, [use(operation="advertise")])], "h", "vmnic0")
        self.assertEqual(why["code"], "off")
        self.assertIn("송신만 하고 수신은 꺼져 있어(operation=advertise)", why["long"])

    def test_vds_listening_with_an_empty_hint_points_at_the_switch(self):
        rows = [nic("h", "vmnic0", lldp("ks-tor-01", "Et1")), nic("h", "vmnic1", None, [use(uplink="uplink2")])]
        why = reason(rows, "h", "vmnic1")
        self.assertEqual(why["code"], "no_tx")
        self.assertIn("LLDP 수신(operation=listen) 중이지만 스위치에서 LLDP 를 받지 못했습니다", why["long"])
        self.assertIn("송신(transmit)이 꺼져 있을 가능성(확정 못 함)", why["long"])

    def test_cdp_on_the_vds_while_the_switch_speaks_lldp_is_a_mismatch(self):
        rows = [nic("h", "vmnic0", lldp("ks-tor-01", "Et1"), [use(switch="ks-mgmt-vds02", protocol="lldp")]),
                nic("h", "vmnic1", None, [use(protocol="cdp", operation="both")])]
        why = reason(rows, "h", "vmnic1")
        self.assertEqual(why["code"], "mismatch")
        self.assertIn("CDP 를 수신(operation=both) 중인데", why["long"])
        self.assertIn("프로토콜 불일치가 유력한 원인", why["long"])
        self.assertIn("다른 NIC 는 LLDP 로 이웃을 받고 있습니다", why["long"])

    def test_lldp_on_the_vds_while_the_switches_speak_cdp_is_a_mismatch(self):
        rows = [nic("h", "vmnic0", cdp("sw-core", "Gi1/0/9"), [use(switch="vSwitch0", kind="vss", protocol="cdp")]),
                nic("h", "vmnic1", None, [use(protocol="lldp")])]
        why = reason(rows, "h", "vmnic1")
        self.assertEqual(why["code"], "mismatch")
        self.assertIn("다른 NIC 의 스위치는 CDP 를 보냅니다", why["long"])

    def test_standard_switch_cdp_off(self):
        why = reason([nic("h", "vmnic0", None, [use(kind="vss", switch="vSwitch0", uplink="",
                                                    protocol="cdp", operation="none")])], "h", "vmnic0")
        self.assertEqual(why["code"], "off")
        self.assertIn("표준 스위치 vSwitch0 의 Discovery Protocol 이 꺼져 있어(operation=none)", why["long"])
        self.assertIn("표준 스위치는 CDP 만 지원합니다", why["long"])

    def test_standard_switch_listening_for_cdp_against_an_lldp_switch(self):
        why = reason([nic("h", "vmnic0", None, [use(kind="vss", switch="vSwitch0", uplink="", protocol="cdp")])],
                     "h", "vmnic0")
        self.assertEqual(why["code"], "mismatch")
        self.assertIn("표준 스위치는 LLDP 를 받을 수 없으니", why["long"])

    def test_link_down_is_not_a_protocol_problem(self):
        why = reason([nic("h", "vmnic3", None, [use(operation="none")], speed=0)], "h", "vmnic3")
        self.assertEqual(why["code"], "down")
        self.assertIn("링크 다운이라 이웃 정보가 없습니다", why["long"])
        self.assertIn("Discovery Protocol 문제가 아닙니다", why["long"])

    def test_a_failed_query_is_not_off(self):
        why = reason([nic("h", "vmnic0", None, [use(operation="none")], error="NoPermission")], "h", "vmnic0")
        self.assertEqual(why["code"], "query_failed")
        self.assertIn("조회 실패(NoPermission)", why["long"])
        self.assertIn("꺼져 있다는 뜻이 아니라", why["long"])

    def test_nsx_switch_setting_unreadable(self):
        why = reason([nic("h", "vmnic4", None, [use(kind="nvds", switch="nsx-overlay", uplink="",
                                                    protocol="", operation="", readable=False)])], "h", "vmnic4")
        self.assertEqual(why["code"], "unreadable")
        self.assertIn("NSX 관리 스위치", why["long"])
        self.assertIn("꺼졌다고 단정하지 않습니다", why["long"])

    def test_unused_nic(self):
        why = reason([nic("h", "vmnic5", None, [])], "h", "vmnic5")
        self.assertEqual(why["code"], "unused")


class TestHeadlineAndChart(unittest.TestCase):
    def all_off(self, hosts=4, per=4):
        return [nic(f"esx{8 + h:02d}.rainbow.lab", f"vmnic{n}", None, [use(uplink=f"uplink{n + 1}", operation="none")])
                for h in range(hosts) for n in range(per)]

    def test_headline_counts_the_blind_nics_and_names_the_dominant_reason(self):
        rows = self.all_off(4, 3) + [nic(f"esx{8 + h:02d}.rainbow.lab", "vmnic9", lldp("ks-tor-01", f"Et{h}/1"))
                                     for h in range(4)]
        line = physical.headline(physical.shape(rows))
        self.assertIn(f"물리 NIC 16개 중 12개는 이웃 정보 없음 — vDS {VDS} Discovery Protocol 꺼짐(operation=none)", line)

    def test_two_reasons_are_both_named(self):
        rows = [nic("h", "vmnic0", None, [use(operation="none")]), nic("h", "vmnic1", None, [use(operation="none")]),
                nic("h", "vmnic2", None, [], speed=0)]
        line = physical.headline(physical.shape(rows))
        self.assertIn(f"vDS {VDS} Discovery Protocol 꺼짐(operation=none) 2개, 링크 다운 1개", line)

    def test_all_off_draws_hosts_and_a_reason_box_never_a_switch(self):
        rows = physical.shape(self.all_off(2, 2))
        chart = physical._mermaid(rows, pairs=False, plain=False)
        self.assertNotIn("스위치: ", chart)
        self.assertIn(f"[스위치 정보 없음 · LLDP 수신 꺼짐 · vDS {VDS}]", chart)
        self.assertIn("-.-|vmnic0 25 Gb/s| h1", chart)
        out = physical.answer(self.all_off(2, 2), "", {"ok": True}, lambda r: True)
        self.assertIn("이웃 정보가 없는 이유:", out["reply"])
        self.assertIn("(4개: esx08 vmnic0, esx08 vmnic1, esx09 vmnic0, esx09 vmnic1)", out["reply"])
        self.assertIn(f"esx08 vmnic0 (25 Gb/s) → 이웃 정보 없음: Discovery 꺼짐(operation=none) · vDS {VDS} uplink1",
                      out["reply"])

    def test_mermaid_labels_are_safe(self):
        rows = physical.shape([nic("esx08", "vmnic0", lldp('sw"[x]|{y}<z>#;', "Et1/1|a(b)"))])
        chart = physical._mermaid(rows, pairs=False, plain=False)
        body = chart.split("\n")
        node = next(line for line in body if line.startswith("s1"))
        self.assertEqual(node.count("[["), 1)
        self.assertEqual(node.count("]]"), 1)
        for ch in '"|{}<>#;()':
            self.assertNotIn(ch, node[4:-2])
        edge = next(line for line in body if line.startswith("s1 ---"))
        self.assertEqual(edge.count("|"), 2)                        # only the label delimiters

    def test_folding_keeps_the_answer_under_the_cap_and_says_what_it_folded(self):
        rows = [nic(f"esx{10 + h:02d}.rainbow.lab", f"vmnic{n}",
                    lldp(f"ks-tor-0{n % 2 + 1}", f"Ethernet{h}/{n}") if n < 3 else None,
                    [use(uplink=f"uplink{n + 1}", operation="listen")])
                for h in range(8) for n in range(5)]
        full = physical.answer(rows, "", {"ok": True}, lambda r: True)
        self.assertNotIn("folded", full)
        for cap in (3000, 2000, 1200):
            with self.subTest(cap=cap):
                out = physical.answer(rows, "", {"ok": True}, lambda r, c=cap: len(r["reply"]) <= c)
                self.assertLessEqual(len(out["reply"]), cap)
                self.assertIn("folded", out)
                self.assertIn("\"<호스트> 물리 연결\"", out["reply"])
                self.assertTrue(out["reply"].startswith("물리 토폴로지 — 호스트 8대, 물리 NIC 40개"))

    def test_text_mode_draws_a_tree(self):
        out = physical.answer([nic("esx08", "vmnic0", lldp("ks-tor-01", "Et8/1"))], "", {"ok": True},
                              lambda r: True, mode="text")
        self.assertIn("```text\n『 물리 토폴로지 -- 호스트 1, 스위치 1, NIC 1 』\n\n스위치: ks-tor-01\n└─ esx08 vmnic0 25 Gb/s ↔ Et8/1\n```\n"
                      "※ 참고: 스위치마다 묶고", out["reply"])
        self.assertNotIn("mermaid", out["reply"])


class TestTitleAndReadingLine(unittest.TestCase):
    def test_the_chart_has_a_title_with_the_counts_and_a_reading_line_under_it(self):
        rows = [nic("esx08", "vmnic0", lldp("ks-tor-01", "Et8/1")), nic("esx08", "vmnic1", lldp("ks-tor-02", "Et8/1"))]
        out = physical.answer(rows, "", {"ok": True}, lambda r: True, mode="mermaid")
        reply = out["reply"]
        self.assertIn('```mermaid\n---\ntitle: "『 물리 토폴로지 -- 호스트 1, 스위치 2, NIC 2 』"\n---\nflowchart TB\n', reply)
        self.assertIn("\n```\n※ 참고: 위쪽은 스위치, 아래쪽은 호스트이고 선 하나는 물리 NIC 하나이며", reply)
        self.assertIn("- esx08 vmnic0", reply)                      # the per-NIC lines stay under the reading line


class TestCollect(unittest.TestCase):
    def test_switch_use_from_vswitch_vds_and_nsx(self):
        pnics = [NS(key=f"key-vim.host.PhysicalNic-vmnic{i}", device=f"vmnic{i}") for i in range(5)]
        vss = NS(name="vSwitch0", pnic=["key-vim.host.PhysicalNic-vmnic0"],
                 spec=NS(bridge=NS(linkDiscoveryProtocolConfig=NS(protocol="cdp", operation="listen"))))
        proxy = NS(dvsName=VDS, dvsUuid="u-1", pnic=["key-vim.host.PhysicalNic-vmnic1",
                                                    "key-vim.host.PhysicalNic-vmnic2"],
                   uplinkPort=[NS(key="10", value="uplink1"), NS(key="11", value="uplink2")],
                   spec=NS(backing=NS(pnicSpec=[NS(pnicDevice="vmnic1", uplinkPortKey="10"),
                                                NS(pnicDevice="vmnic2", uplinkPortKey="11")])))
        opaque = NS(name="nsx-overlay", pnic=["key-vim.host.PhysicalNic-vmnic3"])
        uses = physical.host_uses(pnics, [vss], [proxy], [opaque],
                                  {"u-1": {"name": VDS, "protocol": "lldp", "operation": "none"}})
        self.assertEqual(uses["vmnic0"][0]["kind"], "vss")
        self.assertEqual((uses["vmnic0"][0]["protocol"], uses["vmnic0"][0]["operation"]), ("cdp", "listen"))
        self.assertEqual(uses["vmnic2"][0]["uplink"], "uplink2")
        self.assertEqual(uses["vmnic1"][0]["operation"], "none")
        self.assertFalse(uses["vmnic3"][0]["readable"])
        self.assertEqual(uses["vmnic4"], [])
        # A vDS whose settings could not be read is "unreadable", not "off".
        unread = physical.host_uses(pnics, [], [proxy], [], {})
        self.assertFalse(unread["vmnic1"][0]["readable"])

    def test_collect_reads_properties_and_only_queries_network_hints(self):
        calls = []

        class NetworkSystem:
            def QueryNetworkHint(self, device=None):
                calls.append(("QueryNetworkHint", tuple(device or ())))
                return [NS(device="vmnic0", lldpInfo=None, connectedSwitchPort=None)]

            def __getattr__(self, name):                # any other method would be a change
                calls.append((name,))
                raise AssertionError(f"unexpected call {name}")

        class Client:
            # Like a real PropertyCollector: a path that exists only on a
            # subtype (VMwareDVSConfigInfo.linkDiscoveryProtocolConfig, maxMtu)
            # is an InvalidProperty on the base DistributedVirtualSwitch (QA H1).
            BASE = {"DVS": {"name", "uuid", "config", "summary"}, "CL": {"name", "host"}}

            def _collect_blocking(self, si, kind, props):
                calls.append(("collect", kind, tuple(props)))
                for p in props:
                    if kind in self.BASE and p not in self.BASE[kind]:
                        raise RuntimeError(f"InvalidProperty: {p}")
                if kind == "DVS":
                    return [{"name": VDS, "uuid": "u-1",
                             "config": NS(linkDiscoveryProtocolConfig=NS(protocol="lldp", operation="none"))}]
                if kind == "CL":
                    return [{"name": "ks-mgmt-cl01", "host": [NS(_moId="host-8")]}]
                return [{"name": "esx08", "_moid": "host-8", "runtime.connectionState": "connected",
                         "config.network.pnic": [NS(key="k0", device="vmnic0", linkSpeed=None)],
                         "config.network.vswitch": [], "config.network.proxySwitch": [],
                         "config.network.opaqueSwitch": [], "configManager.networkSystem": NetworkSystem()},
                        {"name": "esx09", "runtime.connectionState": "notResponding",
                         "config.network.pnic": [NS(key="k0", device="vmnic0", linkSpeed=None)],
                         "configManager.networkSystem": NetworkSystem()}]
        rows = physical.collect_blocking(Client(), None, NS(DistributedVirtualSwitch="DVS", HostSystem="Host",
                                                            ClusterComputeResource="CL"))
        self.assertEqual([c[0] for c in calls], ["collect", "collect", "collect", "QueryNetworkHint"])
        self.assertEqual(calls[3], ("QueryNetworkHint", ("vmnic0",)))
        self.assertEqual(rows[1]["hint_error"], "호스트 응답 없음")
        self.assertEqual(rows[0]["cluster"], "ks-mgmt-cl01")

    def test_discovery_off_is_read_from_the_dvs_config_on_a_real_collector(self):
        # H1: with "config.linkDiscoveryProtocolConfig" the DVS sweep failed, every
        # NIC read as "unreadable" and "Discovery Protocol 꺼짐" never appeared.
        class NetworkSystem:
            def QueryNetworkHint(self, device=None):
                return []

        class Client:
            def _collect_blocking(self, si, kind, props):
                if kind == "DVS":
                    if any(p not in ("name", "uuid", "config") for p in props):
                        raise RuntimeError("InvalidProperty")
                    return [{"name": VDS, "uuid": "u-1",
                             "config": NS(linkDiscoveryProtocolConfig=NS(protocol="lldp", operation="none"))}]
                if kind == "CL":
                    return []
                pn = NS(key="k0", device="vmnic0", linkSpeed=NS(speedMb=25000, duplex=True))
                proxy = NS(dvsName=VDS, dvsUuid="u-1", pnic=["k0"], uplinkPort=[NS(key="1", value="uplink1")],
                           spec=NS(backing=NS(pnicSpec=[NS(pnicDevice="vmnic0", uplinkPortKey="1")])))
                return [{"name": "esx08", "runtime.connectionState": "connected", "config.network.pnic": [pn],
                         "config.network.proxySwitch": [proxy], "configManager.networkSystem": NetworkSystem()}]
        raw = physical.collect_blocking(Client(), None, NS(DistributedVirtualSwitch="DVS", HostSystem="Host",
                                                           ClusterComputeResource="CL"))
        why = physical.shape(raw)[0]["reason"]
        self.assertEqual(why["code"], "off")
        self.assertIn(f"vDS {VDS} Discovery Protocol 꺼짐(operation=none)", physical.headline(physical.shape(raw)))
        self.assertIn(f"Discovery 설정: vDS {VDS} LLDP none",
                      physical.answer(raw, "", {"ok": True}, lambda r: True)["reply"])


class TestReadOnly(unittest.TestCase):
    # Every vSphere SDK method these paths call. QueryNetworkHint only returns
    # what the host has heard over CDP/LLDP; nothing here changes anything.
    ALLOWED = {"RetrieveContent", "CreateContainerView", "Destroy", "RetrievePropertiesEx",
               "ContinueRetrievePropertiesEx", "QueryNetworkHint", "TraversalSpec", "ObjectSpec",
               "PropertySpec", "FilterSpec", "RetrieveOptions"}

    def test_the_new_modules_call_no_other_sdk_method(self):
        for module in (physical, host_info):
            with self.subTest(module=module.__name__):
                called = set(re.findall(r"\.([A-Z][A-Za-z]+)\(", inspect.getsource(module)))
                self.assertLessEqual(called, self.ALLOWED, called - self.ALLOWED)
        # vim_client gained no new method call either (the two it had before
        # this change: QueryNetworkHint, FetchSoftwarePackages; CurrentTime is
        # the session probe; QueryAssignedLicenses is the read-only licence
        # assignment list of #51; the login sweep (sweep F 2026-11-02) reads
        # events through a collector -- CreateCollectorForEvents, its page
        # size, ReadPreviousEvents, DestroyCollector -- or QueryEvents as the
        # fallback, with EventFilterSpec / ByTime the data objects that filter
        # it; a collector is a session-scoped read cursor, not a change).
        # QueryHostStatus (2026-11-19) is HostVsanSystem's read of the host's own vSAN cluster status
        # -- the CMMDS role, `esxcli vsan cluster get` -- and changes nothing.
        called = set(re.findall(r"\.([A-Z][A-Za-z]+)\(", inspect.getsource(vim_client)))
        self.assertLessEqual(called, self.ALLOWED | {"FetchSoftwarePackages", "CurrentTime", "Lock", "QueryHostStatus",
                                                 # stdlib threading the CMMDS read asks through (#737), not SDK calls
                                                 "Thread", "BoundedSemaphore",
                                                     "QueryAssignedLicenses", "QueryEvents",
                                                     "EventFilterSpec", "ByTime", "CreateCollectorForEvents",
                                                     "SetCollectorPageSize", "ReadPreviousEvents",
                                                     "DestroyCollector"},
                             called - self.ALLOWED)


class TestAnswers(unittest.TestCase):
    def test_the_sentences_from_159(self):
        svc = demo_dryrun.build(cap=2800)
        for q in ("물리 토폴로지 보여줘", "물리 스위치 토폴로지 상태 보여줘", "물리 네트워크 구성도", "physical topology",
                  "LLDP 이웃 보여줘", "CDP 이웃"):
            with self.subTest(q=q):
                r = ask(svc, q)
                self.assertEqual(r["used"]["query"], "physical_topology")
                self.assertTrue(r["headline"].startswith("물리 토폴로지 — 호스트 4대, 물리 NIC 9개, 이웃 스위치 ks-tor-01, ks-tor-02"),
                                r["headline"])
                self.assertIn("```mermaid", r["reply"])
                self.assertIn("esx11 vmnic1 (25 Gb/s) → 이웃 정보 없음: 스위치 LLDP 송신 없음(추정) · vDS ks-mgmt-vds01 uplink2",
                              r["reply"])
                self.assertIn("esx09 vmnic2 (링크 다운) → 이웃 정보 없음: 링크 다운", r["reply"])
                self.assertLessEqual(wire_len(slim_result(dict(r))), 2800)

    def test_one_host(self):
        svc = demo_dryrun.build(cap=2800)
        for q in ("esx08 물리 연결", "esx08 어느 스위치 포트에 연결돼?", "esx08.rainbow.lab 물리 토폴로지"):
            with self.subTest(q=q):
                r = ask(svc, q)
                self.assertEqual(r["used"]["query"], "physical_topology")
                self.assertEqual(r["resolved_name"], "esx08.rainbow.lab")
                self.assertTrue(r["headline"].startswith("esx08.rainbow.lab 물리 연결, 물리 NIC 2개"))
                self.assertNotIn("esx09", r["reply"])
        r = ask(svc, "esx12 물리 연결")
        self.assertEqual(r.get("error"), "not_found")

    def test_the_demo_cap_folds_but_answers(self):
        r = ask(demo_dryrun.build(cap=1000), "물리 토폴로지 보여줘")
        self.assertEqual(r["used"]["query"], "physical_topology")
        self.assertLessEqual(wire_len(slim_result(dict(r))), 1000)
        self.assertIn("folded", r)

    def test_sdk_off_says_so_and_names_no_switch(self):
        svc = demo_dryrun.build(cap=2800)
        svc.vim = None
        r = ask(svc, "물리 토폴로지 보여줘")
        self.assertEqual(r.get("error"), "vim_unavailable")
        self.assertNotIn("ks-tor", str(r))

    def test_other_routes_are_unchanged(self):
        svc = demo_dryrun.build(cap=2800)
        cases = {"esx09 업링크가 어느 스위치 포트에 꽂혀 있어": "host_uplinks",
                 "호스트들이 어느 상단 스위치에 연결되어 있어?": "host_uplinks",
                 "ToR 스위치 모델이랑 EOS 버전 알려줘": "host_uplinks",
                 "vSphere 구성도 그려줘": "topology",
                 "esx08 구성도": "topology",
                 "물리 서버 제조사와 모델 알려줘": "host_hardware",
                 "분산 스위치 구성도 그려줘": "dvs_list"}
        for q, want in cases.items():
            with self.subTest(q=q):
                self.assertEqual((ask(svc, q).get("used") or {}).get("query"), want)
        for q in ("NSX 토폴로지 보여줘", "LLDP 설정 방법", "물리 NIC 트래픽 추이"):
            with self.subTest(q=q):
                self.assertFalse(physical.asks_physical_topology(q))


class TestQaOn50(unittest.TestCase):
    """Independent QA on #50 (5ed140e)."""

    DOCS = ("show lldp neighbors 명령", "물리 스위치 MTU 요구사항", "TEP MTU 물리 스위치 요구사항",
            "물리 네트워크 요구사항", "물리 네트워크 MTU 몇으로 해야 해", "LLDP 이웃 안 보이면 어떻게 해?",
            "LLDP 이웃이 안 보이는 이유", "물리 네트워크 설계 권장", "물리 스위치 설정 예시", "Arista 물리 포트 설정",
            "물리 스위치 포트 VLAN 설정은?", "Arista LLDP 이웃 확인 명령어", "물리 스위치랑 가상 스위치 차이")
    OTHERS = ("물리 스위치 경고 알림", "물리 네트워크 알림 있어?", "물리 네트워크 대역폭", "physical network throughput",
              "물리 네트워크 지연", "물리 스위치 포트 지연시간", "esx08 물리 연결 최근 1시간 이벤트", "T0 업링크 물리 연결",
              "TEP 물리 연결", "Edge 노드 물리 연결", "물리 네트워크 보안", "물리 네트워크 연결 끊김 로그",
              "물리 링크 다운 원인", "vSAN 물리 디스크", "분산 스위치 구성도 그려줘", "LLDP 켜줘", "LLDP 설정 방법")

    def test_h2_m1_documents_alerts_metrics_and_nsx_are_not_the_live_picture(self):
        for q in self.DOCS + self.OTHERS:
            with self.subTest(q=q):
                self.assertFalse(physical.asks_physical_topology(q))

    def test_l7_switch_and_uplink_topology_and_discovery_settings_are(self):
        for q in ("스위치 토폴로지", "업링크 토폴로지", "호스트 네트워크 연결도", "vDS LLDP 설정 확인", "CDP 설정 확인"):
            with self.subTest(q=q):
                self.assertTrue(physical.asks_physical_topology(q))
        r = ask(demo_dryrun.build(cap=2800), "vDS LLDP 설정 확인")
        self.assertIn("Discovery 설정: vDS ks-mgmt-vds01 LLDP listen", r["reply"])

    def test_m2_a_cluster_name_draws_its_hosts(self):
        svc = demo_dryrun.build(cap=2800)
        r = ask(svc, "rainbow-cluster 물리 토폴로지")
        self.assertNotIn("error", r)
        self.assertTrue(r["headline"].startswith("rainbow-cluster 물리 토폴로지 — 호스트 4대"), r["headline"])
        # A name that is no host, cluster or switch goes to the next route
        # (A's re-review, 2: TestReReviewOn50); an esx-shaped one is still not found.
        r = ask(svc, "esx12 물리 구성도")
        self.assertEqual(r.get("error"), "not_found")
        self.assertIn("호스트·클러스터", r["headline"])
        # Membership unread: all hosts, said -- never "없음" for what may be a cluster.
        raw = [nic("esx08", "vmnic0", lldp("ks-tor-01", "Et1"))]
        out = physical.answer(raw, "ks-mgmt-cl01", {"ok": True}, lambda r: True)
        self.assertNotIn("error", out)
        self.assertIn("클러스터 소속을 읽지 못해 전체를 보여 줍니다", out["headline"])

    def lab(self, hosts=4, per=9):
        return [nic(f"esx{8 + h:02d}.rainbow.lab", f"vmnic{n}",
                    lldp(f"ks-tor-0{n % 2 + 1}", f"Ethernet{h + 1}/{n + 1}",
                         label=f"##Lenovo-esx{8 + h:02d} 25G-Service-Port-{n}") if n < 7 else None,
                    [use(uplink=f"uplink{n + 1}")])
                for h in range(hosts) for n in range(per)]

    def test_m6_the_chart_stays_and_text_lines_go_first(self):
        # About the lab's 34 uplinks (README) at the 2800 cap: the pair chart fits,
        # so fewer lines -- not no chart.
        out = physical.answer(self.lab(4, 9), "", {"ok": True},
                              lambda r: wire_len(slim_result(dict(r))) <= 2800)
        self.assertLessEqual(wire_len(slim_result(dict(out))), 2800)
        self.assertIn("```mermaid", out["reply"])

    def test_l1_the_cut_counts_nics_and_names_their_hosts(self):
        out = physical.answer(self.lab(4, 9), "", {"ok": True},
                              lambda r: wire_len(slim_result(dict(r))) <= 2000)
        m = re.search(r"NIC (\d+)개\(호스트 ([^)]*)\)의 줄", out["reply"])
        self.assertIsNotNone(m, out["reply"])
        self.assertIn("esx", m.group(2))


class TestQa2On50(unittest.TestCase):
    """Re-QA on #50 (ca270be)."""

    def test_n1_logical_and_virtual_switches_are_not_physical(self):
        for q in ("논리 스위치 토폴로지", "세그먼트 스위치 연결도", "가상 스위치 토폴로지", "vSwitch 토폴로지",
                  "logical switch topology"):
            with self.subTest(q=q):
                self.assertFalse(physical.asks_physical_topology(q))

    def test_vendor_words_and_problem_questions_are_the_live_picture(self):
        for q in ("Arista 물리 토폴로지", "Cisco Nexus 물리 연결", "SR650 물리 포트 연결", "물리 연결 문제 있어?",
                  "esx08 물리 연결 이상 있어?", "esx08 물리 포트 연결 문제", "esx08 물리 연결 MTU",
                  "물리 스위치 VLAN 연결 상태"):
            with self.subTest(q=q):
                self.assertTrue(physical.asks_physical_topology(q))
        r = ask(demo_dryrun.build(cap=2800), "esx08 물리 연결 MTU")
        self.assertEqual(r["used"]["query"], "physical_topology")
        self.assertIn("Discovery 설정: vDS ks-mgmt-vds01 LLDP listen (MTU 9000)", r["reply"])
        r = ask(demo_dryrun.build(cap=2800), "Arista 물리 토폴로지")
        self.assertEqual(r["used"]["query"], "physical_topology")

    def test_a_neighbour_switch_name_keeps_its_nics(self):
        r = ask(demo_dryrun.build(cap=2800), "ks-tor-01 물리 연결")
        self.assertNotIn("error", r)
        self.assertTrue(r["headline"].startswith("스위치 ks-tor-01 에 연결된 물리 NIC — 호스트 4대, 물리 NIC 4개"),
                        r["headline"])
        self.assertNotIn("ks-tor-02 Ethernet", r["reply"])

    def test_an_empty_cluster_has_zero_hosts_not_none(self):
        r = ask(demo_dryrun.build(cap=2800), "mgmt-cluster 물리 연결")
        self.assertNotIn("error", r)
        self.assertEqual(r["headline"], "클러스터 mgmt-cluster 에 호스트 0대 — 그릴 물리 연결이 없습니다.")


class TestReReviewOn50(unittest.TestCase):
    """A's re-review of #50 (ad02eb2). Each sentence answers as main (e993e18) did."""

    def test_1_alarm_state_relation_and_infra_sentences_are_not_the_picture(self):
        # This server reads no switch alarm, CPU or state: the picture would pose as that answer.
        svc = demo_dryrun.build(cap=2800)
        main = {"physical switch alarms": "not_available_yet", "show physical network alarms": "not_available_yet",
                "물리 스위치 CPU": "no_match", "물리 스위치 health": "no_match", "물리 스위치 상태 확인": "no_match",
                "물리 스위치 장애 확인": "no_match", "표준 스위치 토폴로지": "not_available_yet"}
        for q, err in main.items():
            with self.subTest(q=q):
                self.assertFalse(physical.asks_physical_topology(q))
                self.assertEqual(ask(svc, q).get("error"), err)
        for q, key in (("물리 인프라 구성도", "topology"), ("VM 네트워크 스위치 연결도", "vm_network")):
            with self.subTest(q=q):
                self.assertFalse(physical.asks_physical_topology(q))
                self.assertEqual((ask(svc, q).get("used") or {}).get("query"), key)
        r = ask(svc, "물리 네트워크 관계 보여줘")
        self.assertFalse(physical.asks_physical_topology("물리 네트워크 관계 보여줘"))
        self.assertEqual(r["used"].get("op_id"), "get_api_vcenter_network")
        # A connection problem stays on the picture.
        for q in ("esx08 물리 연결 문제 있어?", "esx08 물리 연결 장애"):
            with self.subTest(q=q):
                self.assertTrue(physical.asks_physical_topology(q))
                self.assertEqual(ask(svc, q)["used"]["query"], "physical_topology")

    def test_2_a_name_that_is_no_host_cluster_or_switch_goes_to_the_next_route(self):
        svc = demo_dryrun.build(cap=2800)
        # A VM: not the physical picture. Since #43 (VM topology) is on main too, the VM's own
        # chart (its port groups, host and NSX path) answers instead of the generic vSphere chart
        # #50 expected alone; both name the VM (main ddfe256 CI, 10-24).
        r = ask(svc, "bvx-testvm01 물리 토폴로지")
        self.assertEqual(r["used"]["query"], "vm_topology")
        self.assertIn("bvx-testvm01", r["headline"])
        # A vDS and an unknown cluster-like name: main's answers, not "no host or cluster".
        self.assertEqual(ask(svc, "ks-mgmt-vds01 물리 연결").get("error"), "no_match")
        r = ask(svc, "no-such-cl99 물리 구성도")
        self.assertNotEqual((r.get("used") or {}).get("query"), "physical_topology")
        self.assertNotEqual(r.get("error"), "not_found")
        # An esx-shaped name is a host the full list does not have: still said so.
        self.assertEqual(ask(svc, "esx12 물리 연결").get("error"), "not_found")


if __name__ == "__main__":
    unittest.main()
