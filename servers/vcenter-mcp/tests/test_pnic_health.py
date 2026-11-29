"""Physical NIC health per host (2026-11-21, GSS runbooks Nic Down / NIC Errors).

"vmnic 다운된 것 있어?", "물리 NIC 오류 카운터" and "esx08 vmnic2 rx errors" were answered with the uplink neighbour
table, "NIC 에러 카운터 보여줘" with the network list and "호스트 NIC 패킷 드롭 있어?" with not_available_yet. The sweep
reads each host's physical NICs (link, the virtual switch that uses them) and the host's real-time error and drop
counters per vmnic.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_pnic_health
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import unittest
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from vcenter_mcp import pnic_health, tabledeco            # noqa: E402
from vcenter_mcp.tools import slim_result, wire_len       # noqa: E402
from vcenter_mcp.vim_client import match_fleet_queries    # noqa: E402

KEY = "host_pnics"


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=kw.pop("limit", 20), **kw)))


def first_key(question):
    found = match_fleet_queries(question)
    return found[0].key if found else None


def nic(dev="vmnic0", speed=10000, switches=("vds01",), host="esx08.lab", counters=(0, 0, 0, 0), duplex=True, **more):
    return dict({"host": host, "vmnic": dev, "speed_mb": speed, "duplex": duplex if speed else None, "driver": "i40en",
                 "switches": list(switches),
                 "counters": None if counters is None else dict(zip(("rx_errors", "tx_errors", "rx_drops", "tx_drops"),
                                                                    counters)),
                 "window": 60 if counters is not None else None, "counter_error": ""}, **more)


class TestWhichSentences(unittest.TestCase):

    def test_link_state_and_counts_of_physical_nics_reach_the_sweep(self):
        for q in ("물리 NIC 링크 상태 보여줘", "다운된 NIC 있어?", "vmnic 다운된 것 있어?", "링크 다운된 업링크 있어?",
                  "esx08 vmnic 상태", "esx08 업링크 상태", "NIC down 된 호스트 있어?", "업링크 이중화 깨진 호스트 있어?",
                  "pnic link status", "호스트 랜카드 상태 확인", "네트워크 어댑터 링크 끊긴 호스트", "esx10 NIC 정상이야?",
                  "vmnic1 링크 죽었어?", "물리 NIC 문제 있는 호스트",
                  # "상태 어떻게 돼 있어" asks the state, not a how-to.
                  "물리 NIC 상태 어떻게 돼 있어?",
                  # Counts.
                  "NIC 에러 카운터 보여줘", "물리 NIC 오류 카운터", "vmnic CRC 에러 있어?", "호스트 NIC 패킷 드롭 있어?",
                  "esx08 vmnic2 rx errors", "nic errors", "show nic errors on esx09", "물리 NIC 드롭 수 보여줘",
                  "호스트 NIC 누적 에러"):
            with self.subTest(q):
                self.assertTrue(pnic_health.asks(q))
                self.assertEqual(first_key(q), KEY)

    def test_the_neighbour_table_keeps_its_sentences(self):
        # Which switch port a NIC is cabled to, and the plain uplink list, are the neighbour table's as before.
        for q in ("호스트 업링크 보여줘", "vmnic0 이 어느 스위치에 연결돼 있어?", "esx09 업링크가 어느 스위치 포트에 꽂혀 있어",
                  "vmnic0 이 꽂힌 스위치 포트", "물리 NIC 속도 보여줘",
                  # With a link word in it: only "어느 스위치" keeps it out of the state table (Q775-8).
                  "vmnic0 링크가 어느 스위치에 연결돼 있어?"):
            with self.subTest(q):
                self.assertFalse(pnic_health.asks(q))
                self.assertEqual(first_key(q), "host_uplinks")

    def test_logs_documents_causes_virtual_nics_and_other_things_stay_where_they_were(self):
        for q in (
                # Log lines, alarms, charts: other tools' or other routes'.
                "NIC down 로그 보여줘", '"Lost uplink redundancy" 가 들어간 로그 찾아줘', "NIC 다운 알람 있어?",
                "NIC 트래픽 추이 그래프", "vmnic 사용률 보여줘",
                # How to fix it, why, what it means, what it would do: the documents'.
                "vmnic 링크 다운 해결 방법", "물리 NIC 드롭 카운터 확인 방법", "NIC 에러 원인이 뭐야", "CRC 에러가 뭐야",
                "NIC 다운되면 어떻게 해?", "업링크 하나 죽으면 어떤 영향이야", "KB article for Lost uplink redundancy",
                # Settings, not state.
                "업링크 티밍 정책 상태", "업링크 설정 상태 보여줘", "NIC 드라이버 버전 호환 확인", "NIC 펌웨어 상태",
                # A VM's virtual NIC, an NSX Edge's uplink, a vmkernel adapter, a port group.
                "VM NIC 연결 끊긴 것 있어?", "가상 NIC 연결 상태", "vnic 에러", "23 vm nics", "게스트 NIC 드롭",
                "NSX Edge 업링크 상태", "vmk0 상태", "분산 포트그룹 업링크 상태",
                # No NIC word at all.
                "호스트 상태 보여줘", "esx08 상태", "데이터스토어 상태", "물리 토폴로지 상태 보여줘"):
            with self.subTest(q):
                self.assertFalse(pnic_health.asks(q))
                self.assertNotEqual(first_key(q), KEY)

    def test_a_gateway_uplink_an_appliance_nic_and_a_lag_are_not_these_nics(self):
        for q in (
                # An NSX gateway's uplink is an Edge interface and BGP, not an ESXi vmnic (Q775-2).
                "T0 업링크 상태 보여줘", "T1 업링크 다운 있어?", "tier0 uplink down?", "Tier-0 uplink 상태",
                "BGP 업링크 상태 확인", "게이트웨이 업링크 인터페이스 상태", "TEP 업링크 상태",
                # An appliance's or a management controller's NIC (Q775-4).
                "VCSA 네트워크 어댑터 상태", "vCenter 어플라이언스 NIC 상태", "SDDC Manager NIC 상태", "XCC NIC 상태",
                "esx10 BMC NIC 상태", "iDRAC NIC 링크 상태",
                # LACP/LAG state is not read; a build asked beside the state is the build answer's (Q775-7).
                "LACP 업링크 상태", "LAG 업링크 상태 확인", "esx10 NIC 상태랑 빌드 버전"):
            with self.subTest(q):
                self.assertFalse(pnic_health.asks(q))
                self.assertNotEqual(first_key(q), KEY)

    def test_the_host_side_named_beside_a_vcenter_is_the_hosts_nics(self):
        for q in ("vCenter 의 호스트 NIC 상태", "vcenter01 물리 NIC 링크 상태", "sddc 호스트 vmnic 다운된 것 있어?",
                  # "vCenter 에서" says where it is asked, not whose NIC (Q775r2-3).
                  "vCenter 에서 NIC 다운된 거 있어?", "vCenter NIC 오류 있어?", "브이센터 NIC 드롭 있어?",
                  "SDDC 전체 NIC 다운 있어?"):
            with self.subTest(q):
                self.assertTrue(pnic_health.asks(q))

    def test_a_gateway_word_beside_a_vmnic_is_still_the_hosts_nic(self):
        # Q775r2-2: TEP traffic runs over the host's vmnics, and after a BGP session drops the host's vmnic is asked.
        # "물리 업링크" beside T0 is the Edge's uplink; "vCenter 서버" is the appliance (Q775r3-2, r3-3).
        for q in ("T0 물리 업링크 상태 보여줘", "T0 SR 물리 업링크 드롭", "physical router uplink errors", "vCenter 서버 NIC 상태"):
            with self.subTest(q):
                self.assertFalse(pnic_health.asks(q))
        self.assertTrue(pnic_health.asks("vCenter 서버에서 NIC 다운된 거 있어?"))
        for q in ("esx10 TEP 용 vmnic 링크 상태", "TEP vmnic 오류 있어?", "게이트웨이 쪽 물리 NIC 다운",
                  "T0 가 쓰는 호스트 vmnic 상태", "BGP 끊겼는데 vmnic 다운 있어?", "ks-t1-esx01 vmnic 상태"):
            with self.subTest(q):
                self.assertTrue(pnic_health.asks(q))
                self.assertEqual(first_key(q), KEY)

    def test_half_duplex_is_a_state_this_table_marks(self):
        # "설정된 것" asks which are set so, not how to set it (Q775-7); "설정 보여줘" is still the settings'.
        for q in ("물리 NIC 반이중 설정된 것 있어?", "half duplex 인 vmnic 있어?", "물리 NIC 듀플렉스 상태"):
            with self.subTest(q):
                self.assertTrue(pnic_health.asks(q))
                self.assertEqual(first_key(q), KEY)
        self.assertFalse(pnic_health.asks("물리 NIC 반이중 설정 방법"))
        self.assertFalse(pnic_health.asks("물리 NIC 설정 보여줘"))

    def test_a_vm_word_beside_a_physical_one_is_still_the_physical_nic(self):
        self.assertTrue(pnic_health.asks("VM 이 쓰는 업링크 다운됐어?"))
        self.assertTrue(pnic_health.asks("VM 네트워크가 끊겼는데 vmnic 상태 보여줘"))


def counter(key, name, group="net", rollup="summation"):
    return NS(key=key, nameInfo=NS(key=name), groupInfo=NS(key=group), rollupType=rollup)


COUNTER_LIST = [counter(140, "errorsRx"), counter(141, "errorsTx"), counter(142, "droppedRx"), counter(143, "droppedTx"),
                # The same names in another group or rollup, and another net counter: none of them is read.
                counter(150, "errorsRx", group="sys"), counter(151, "droppedRx", rollup="average"),
                counter(152, "packetsRx")]
IDS = {140: "rx_errors", 141: "tx_errors", 142: "rx_drops", 143: "tx_drops"}


def series(counter_id, instance, values):
    return NS(id=NS(counterId=counter_id, instance=instance), value=list(values))


def metric(moid, *lines, samples=180):
    return NS(entity=NS(_moId=moid), sampleInfo=[None] * samples, value=list(lines))


def fake_vim():
    return NS(HostSystem=lambda moid, stub=None: NS(_moId=moid),
              PerformanceManager=NS(QuerySpec=lambda **kw: NS(**kw), MetricId=lambda **kw: NS(**kw)))


class TestTheRead(unittest.TestCase):

    def test_the_four_counters_are_found_by_group_name_and_rollup(self):
        self.assertEqual(pnic_health.counter_ids(NS(perfCounter=COUNTER_LIST)), IDS)
        self.assertEqual(pnic_health.counter_ids(NS(perfCounter=None)), {})

    def test_samples_are_summed_per_vmnic_and_a_missed_sample_is_not_a_count(self):
        found = pnic_health.read_series([metric(
            "host-8",
            series(140, "vmnic0", [0, 3, -1, 2]),          # -1: the host took no sample
            series(142, "vmnic0", [0, 0, 0, 0]),
            series(140, "vmnic1", [0, 0, 0, 0]),
            series(140, "", [9, 9, 9, 9]),                  # the host's total over every NIC: not a NIC
            series(152, "vmnic0", [100, 100]),              # a counter that was not asked for
            samples=180)], IDS)
        per_nic, window = found["host-8"]
        self.assertEqual(per_nic, {"vmnic0": {"rx_errors": 5, "rx_drops": 0}, "vmnic1": {"rx_errors": 0}})
        self.assertEqual(window, 60)
        # A host that kept 15 samples covers five minutes, and says so.
        self.assertEqual(pnic_health.read_series([metric("h", series(140, "vmnic0", [1] * 15), samples=15)], IDS)["h"][1], 5)

    def test_one_host_that_cannot_answer_costs_its_own_row_not_the_batch(self):
        asked, specs = [], []

        def query(querySpec):
            moids = [s.entity._moId for s in querySpec]
            asked.append(moids)
            specs.extend(querySpec)
            if "host-bad" in moids:
                raise RuntimeError("no stats")
            return [metric(m, series(140, "vmnic0", [1, 1])) for m in moids]

        si = NS(RetrieveContent=lambda: NS(perfManager=NS(perfCounter=COUNTER_LIST, QueryPerf=query)), _stub=None)
        found, errors = pnic_health.query_counters(si, fake_vim(), ["host-1", "host-bad", "host-3"])
        self.assertEqual(asked, [["host-1", "host-bad", "host-3"], ["host-1"], ["host-bad"], ["host-3"]])
        self.assertEqual(sorted(found), ["host-1", "host-3"])
        self.assertEqual(errors, {"host-bad": "RuntimeError"})
        # The query asks every instance of the four counters over the real-time hour.
        spec = specs[0]
        self.assertEqual((spec.intervalId, spec.maxSample), (20, 180))
        self.assertEqual(sorted((m.counterId, m.instance) for m in spec.metricId),
                         [(140, "*"), (141, "*"), (142, "*"), (143, "*")])

    def test_a_vcenter_without_the_counters_or_the_manager_reads_the_links_alone(self):
        si = NS(RetrieveContent=lambda: NS(perfManager=NS(perfCounter=[counter(152, "packetsRx")])), _stub=None)
        found, errors = pnic_health.query_counters(si, fake_vim(), ["host-1"])
        self.assertEqual((found, list(errors)), ({}, ["host-1"]))

        def broken():
            raise RuntimeError("session gone")
        found, errors = pnic_health.query_counters(NS(RetrieveContent=broken), fake_vim(), ["host-1"])
        self.assertEqual((found, errors), ({}, {"host-1": "RuntimeError"}))
        # A host that answered with nothing is not a host with zero errors.
        si = NS(RetrieveContent=lambda: NS(perfManager=NS(perfCounter=COUNTER_LIST, QueryPerf=lambda querySpec: [])),
                _stub=None)
        self.assertEqual(pnic_health.query_counters(si, fake_vim(), ["host-1"]), ({}, {"host-1": "no samples returned"}))

    def hosts(self):
        up = NS(speedMb=10000, duplex=True)
        pnics = [NS(key="key-vim.host.PhysicalNic-vmnic0", device="vmnic0", linkSpeed=up, driver="ixgben"),
                 NS(key="key-vim.host.PhysicalNic-vmnic1", device="vmnic1", linkSpeed=None, driver="ixgben"),
                 NS(key="key-vim.host.PhysicalNic-vmnic2", device="vmnic2", linkSpeed=None, driver="igbn"),
                 NS(key="key-vim.host.PhysicalNic-vmnic3", device="vmnic3", linkSpeed=NS(speedMb=100, duplex=False),
                    driver="igbn")]
        proxy = NS(dvsUuid="50 2a", dvsName="vds01", uplinkPort=[], spec=None,
                   pnic=["key-vim.host.PhysicalNic-vmnic0", "key-vim.host.PhysicalNic-vmnic1"])
        vss = NS(name="vSwitch0", pnic=["key-vim.host.PhysicalNic-vmnic3"], spec=None, mtu=1500)
        return [{"_moid": "host-8", "name": "esx08.lab", "runtime.connectionState": "connected",
                 "config.network.pnic": pnics, "config.network.vswitch": [vss], "config.network.proxySwitch": [proxy],
                 "config.network.opaqueSwitch": []},
                # vCenter holds no network configuration for a host it cannot reach.
                {"_moid": "host-11", "name": "esx11.lab", "runtime.connectionState": "notResponding"}]

    def test_the_collector_reads_links_switches_and_counts_and_says_which_host_it_could_not_read(self):
        asked = []

        def query(querySpec):
            asked.extend(s.entity._moId for s in querySpec)
            return [metric("host-8", series(140, "vmnic0", [0, 0, 7]), series(141, "vmnic0", [0]),
                           series(142, "vmnic0", [0]), series(143, "vmnic0", [0]))]

        si = NS(RetrieveContent=lambda: NS(perfManager=NS(perfCounter=COUNTER_LIST, QueryPerf=query)), _stub=None)
        client = NS(_collect_blocking=lambda si_, kind, props: self.hosts())
        rows = pnic_health.collect_blocking(client, si, fake_vim())
        self.assertEqual(asked, ["host-8"])                # the unreachable host is not asked for counters
        by = {r.get("vmnic") or r["host"]: r for r in rows}
        self.assertEqual((by["vmnic0"]["speed_mb"], by["vmnic0"]["switches"], by["vmnic0"]["driver"]),
                         (10000, ["vds01"], "ixgben"))
        self.assertEqual(by["vmnic0"]["counters"], {"rx_errors": 7, "tx_errors": 0, "rx_drops": 0, "tx_drops": 0})
        self.assertEqual(by["vmnic0"]["window"], 60)
        self.assertEqual((by["vmnic1"]["speed_mb"], by["vmnic1"]["switches"]), (None, ["vds01"]))
        self.assertEqual((by["vmnic2"]["speed_mb"], by["vmnic2"]["switches"]), (None, []))
        self.assertEqual((by["vmnic3"]["speed_mb"], by["vmnic3"]["duplex"], by["vmnic3"]["switches"]),
                         (100, False, ["vSwitch0"]))
        # A NIC the host returned no series for has no counts -- not zero.
        self.assertEqual(by["vmnic1"]["counters"], {})
        self.assertEqual(by["esx11.lab"], {"host": "esx11.lab", "error": "호스트 응답 없음"})

        table = {r["vmnic"] or r["host"]: r for r in pnic_health.shape(rows)}
        self.assertEqual(table["vmnic0"]["status"], "❗ 수신 오류 7건")
        self.assertEqual(table["vmnic1"]["status"], "❗ 링크 끊김 · vds01 남은 업링크 1개")
        self.assertEqual((table["vmnic1"]["rx_errors"], table["vmnic1"]["tx_drops"]), ("", ""))
        self.assertEqual(table["vmnic2"]["status"], "링크 없음(미사용)")
        self.assertEqual((table["vmnic3"]["link"], table["vmnic3"]["status"]), ("100 Mb half", "❗ 반이중(half duplex)"))
        self.assertEqual(table["esx11.lab"]["status"], "읽지 못함: 호스트 응답 없음")
        # vmnic1..3 came back without a series; esx08 was still counted (vmnic0), so it is not named as unread.
        line = pnic_health.headline(pnic_health.shape(rows), window=pnic_health.window_of(rows))
        self.assertEqual(line, "esx08.lab: 물리 NIC 4개 — ❗ 링크 끊김 1개(esx08 vmnic1 vds01 남은 업링크 1개)"
                               " · ❗ 반이중 1개(esx08 vmnic3 100 Mb half)"
                               " · ❗ 최근 60분 오류 있는 NIC 1개(esx08 vmnic0 수신 오류 7건)."
                               " 어느 스위치도 쓰지 않는 NIC 1개는 링크 없음(미사용). 읽지 못한 호스트 1대(esx11).")

    def test_counters_not_read_leave_the_links(self):
        si = NS(RetrieveContent=lambda: NS(perfManager=NS(perfCounter=[])), _stub=None)
        client = NS(_collect_blocking=lambda si_, kind, props: self.hosts()[:1])
        rows = pnic_health.collect_blocking(client, si, fake_vim())
        self.assertTrue(all(r["counters"] is None and r["counter_error"] for r in rows))
        shaped = pnic_health.shape(rows)
        self.assertEqual({r["vmnic"]: r["status"] for r in shaped}["vmnic0"], "링크 정상(오류 수 읽지 못함)")
        self.assertIn("오류·드롭 수는 읽지 못함(링크 상태만).", pnic_health.headline(shaped))


class TestTheTable(unittest.TestCase):

    def test_what_each_state_reads_as(self):
        rows = pnic_health.shape([
            nic("vmnic0"),
            nic("vmnic1", speed=None),                                   # the switch's other uplink is up
            nic("vmnic2", speed=None, switches=()),
            nic("vmnic3", speed=25000, switches=("vSwitch1",), counters=(1204, 3, 0, 0)),
            nic("vmnic4", speed=1000, switches=("vSwitch2",), counters=(0, 0, 57, 2)),
            nic("vmnic5", speed=100, switches=("vSwitch2",), duplex=False),
            nic("vmnic6", speed=2500, switches=("vSwitch2",), counters=None),
            nic("vmnic7", speed=10000, switches=("vSwitch2",), counters=()),      # read, but no series for this NIC
            nic("vmnic0", host="esx09.lab", speed=None, switches=("vds01",)),
            nic("vmnic1", host="esx09.lab", speed=None, switches=("vds01",), counters=(4, 0, 0, 0)),
            {"host": "esx11.lab", "error": "호스트 응답 없음"}])
        by = {(r["host"].split(".")[0], r["vmnic"]): r for r in rows}
        self.assertEqual((by["esx08", "vmnic0"]["link"], by["esx08", "vmnic0"]["status"]), ("10 Gb", "정상"))
        self.assertEqual((by["esx08", "vmnic1"]["link"], by["esx08", "vmnic1"]["status"]),
                         ("down", "❗ 링크 끊김 · vds01 남은 업링크 1개"))
        self.assertEqual((by["esx08", "vmnic2"]["vswitch"], by["esx08", "vmnic2"]["status"]), ("-", "링크 없음(미사용)"))
        self.assertEqual(by["esx08", "vmnic3"]["status"], "❗ 수신 오류 1,204건, 송신 오류 3건")
        # Drops are marked too; beside an error they share its mark.
        self.assertEqual(by["esx08", "vmnic4"]["status"], "❗ 수신 드롭 57건, 송신 드롭 2건")
        self.assertEqual((by["esx08", "vmnic5"]["link"], by["esx08", "vmnic5"]["status"]),
                         ("100 Mb half", "❗ 반이중(half duplex)"))
        self.assertEqual((by["esx08", "vmnic6"]["link"], by["esx08", "vmnic6"]["rx_errors"], by["esx08", "vmnic6"]["status"]),
                         ("2.5 Gb", "", "링크 정상(오류 수 읽지 못함)"))
        self.assertEqual(by["esx08", "vmnic7"]["status"], "링크 정상(오류 수 읽지 못함)")
        # Both uplinks of a switch down: nothing is left, and an error count does not get a second mark.
        self.assertEqual(by["esx09", "vmnic0"]["status"], "❗ 링크 끊김 · vds01 남은 업링크 없음")
        self.assertEqual(by["esx09", "vmnic1"]["status"], "❗ 링크 끊김 · vds01 남은 업링크 없음 · 수신 오류 4건")
        self.assertEqual(by["esx11", ""]["status"], "읽지 못함: 호스트 응답 없음")
        # Link trouble, errors and the unread host lead, then the drops alone, then the rest by host and vmnic number.
        order = [(r["host"].split(".")[0], r["vmnic"]) for r in rows]
        self.assertEqual(order, [("esx08", "vmnic1"), ("esx08", "vmnic3"), ("esx08", "vmnic5"), ("esx09", "vmnic0"),
                                 ("esx09", "vmnic1"), ("esx11", ""), ("esx08", "vmnic4"), ("esx08", "vmnic0"),
                                 ("esx08", "vmnic2"), ("esx08", "vmnic6"), ("esx08", "vmnic7")])

    def test_vmnic10_sorts_after_vmnic2(self):
        rows = pnic_health.shape([nic("vmnic10"), nic("vmnic2"), nic("vmnic1")])
        self.assertEqual([r["vmnic"] for r in rows], ["vmnic1", "vmnic2", "vmnic10"])

    def test_the_counts_the_first_line_reads(self):
        rows = pnic_health.shape([nic("vmnic0"), nic("vmnic1", speed=None), nic("vmnic2", speed=None, switches=()),
                                  nic("vmnic3", counters=(5, 0, 2, 0)), {"host": "esx11.lab", "error": "x"}])
        c = pnic_health.counts(rows)
        self.assertEqual((c["nics"], c["hosts"], c["down"], c["unused_down"], c["with_errors"], c["with_drops"],
                          c["unread"]), (4, 1, 1, 1, 1, 1, ["esx11.lab"]))
        self.assertEqual(pnic_health.summary(rows), c)

    def test_the_headers_are_korean(self):
        for col in ("vswitch", "driver", "rx_errors", "tx_errors", "rx_drops", "tx_drops", "status"):
            self.assertIn(col, tabledeco.LABELS)


class TestTheFirstLine(unittest.TestCase):

    def test_all_healthy(self):
        rows = pnic_health.shape([nic("vmnic0"), nic("vmnic1"), nic("vmnic0", host="esx09.lab"),
                                  nic("vmnic1", host="esx09.lab")])
        self.assertEqual(pnic_health.headline(rows, window=60),
                         "물리 NIC 4개(호스트 2대) — 가상 스위치가 쓰는 NIC 링크 지금은 모두 정상(끊겼다 붙은 이력은 이 값에 없음) · 최근 60분 오류·드롭 없음.")

    def test_a_lost_uplink_is_named_with_what_it_leaves_and_an_unused_nic_is_not_an_outage(self):
        rows = pnic_health.shape([nic("vmnic0"), nic("vmnic1", speed=None), nic("vmnic2", speed=None, switches=())])
        self.assertEqual(pnic_health.headline(rows, window=60),
                         "esx08.lab: 물리 NIC 3개 — ❗ 링크 끊김 1개(esx08 vmnic1 vds01 남은 업링크 1개)"
                         " · 최근 60분 오류·드롭 없음. 어느 스위치도 쓰지 않는 NIC 1개는 링크 없음(미사용).")

    def test_errors_and_drops_are_named_with_the_minutes_they_cover(self):
        rows = pnic_health.shape([nic("vmnic0", counters=(312, 0, 18, 0)), nic("vmnic1", counters=(0, 0, 57, 0)),
                                  nic("vmnic0", host="esx09.lab")])
        self.assertEqual(pnic_health.headline(rows, window=58),
                         "물리 NIC 3개(호스트 2대) — 가상 스위치가 쓰는 NIC 링크 지금은 모두 정상(끊겼다 붙은 이력은 이 값에 없음)"
                         " · ❗ 최근 58분 오류 있는 NIC 1개(esx08 vmnic0 수신 오류 312건)"
                         " · ❗ 드롭 있는 NIC 2개(esx08 vmnic0 수신 드롭 18건, esx08 vmnic1 수신 드롭 57건).")
        only_drops = pnic_health.shape([nic("vmnic0", counters=(0, 0, 57, 0)), nic("vmnic1")])
        self.assertIn("최근 60분 오류 없음 · ❗ 드롭 있는 NIC 1개(esx08 vmnic0 수신 드롭 57건).",
                      pnic_health.headline(only_drops, window=60))
        # The minutes are what the hosts answered with; without them the line does not invent a number.
        self.assertIn("최근 약 1시간 오류·드롭 없음", pnic_health.headline(pnic_health.shape([nic()])))

    def test_more_than_three_are_counted_not_listed(self):
        rows = pnic_health.shape([nic(f"vmnic{i}", speed=None, host=f"esx0{i}.lab") for i in range(5)])
        line = pnic_health.headline(rows, window=60)
        self.assertIn("❗ 링크 끊김 5개(esx00 vmnic0 vds01 남은 업링크 없음, esx01 vmnic1 vds01 남은 업링크 없음, "
                      "esx02 vmnic2 vds01 남은 업링크 없음 외 2개)", line)

    def test_what_these_values_cannot_say_is_said_when_asked(self):
        rows = pnic_health.shape([nic("vmnic0", counters=(3, 0, 0, 0)), nic("vmnic1")])
        self.assertNotIn("CRC", pnic_health.headline(rows, request="NIC 에러 카운터 보여줘"))
        self.assertTrue(pnic_health.headline(rows, request="vmnic CRC 에러 있어?", window=60).endswith(
            "CRC 오류만 따로 센 값은 vCenter 성능 통계에 없음(수신 오류 합계만 읽음) — 구분은 호스트에서 "
            "`esxcli network nic stats get -n <vmnic>`."))
        self.assertTrue(pnic_health.headline(rows, request="호스트 NIC 누적 에러", window=60).endswith(
            "부팅 이후 누적값은 이 값에 없음 — 최근 60분 합계."))

    def test_a_longer_period_than_the_counts_cover_is_said_before_anything_else(self):
        rows = pnic_health.shape([nic("vmnic0"), nic("vmnic1")])
        rest = "esx08.lab: 물리 NIC 2개 — 가상 스위치가 쓰는 NIC 링크 지금은 모두 정상(끊겼다 붙은 이력은 이 값에 없음) · 최근 60분 오류·드롭 없음."
        for q, period in (("최근 7일 NIC 오류", "7일"), ("지난 24시간 vmnic 드롭", "24시간"), ("NIC errors last 2 weeks", "2 weeks"),
                          ("어제 NIC 드롭 있었어?", "어제"), ("지난 주 vmnic 오류", "지난 주"), ("NIC 오류 90분", "90분")):
            with self.subTest(q):
                self.assertEqual(pnic_health.headline(rows, request=q, window=60),
                                 f"물은 기간({period})의 값은 vCenter 실시간 통계에 없음 — 링크는 지금 상태, "
                                 f"오류·드롭 수는 최근 60분 합계. {rest}")
        # Inside what the counts cover, or no period at all: nothing is added. A host number is not a period.
        for q in ("최근 60분 NIC 오류", "NIC 오류 1시간", "esx10 일부 NIC 상태", "esx7 일반 NIC 상태", "NIC 에러 카운터 보여줘"):
            with self.subTest(q):
                self.assertEqual(pnic_health.headline(rows, request=q, window=60), rest)
        # Shorter than what the counts cover: the hour's sum is not the half hour's, and the line says so (R786-6).
        self.assertEqual(pnic_health.headline(rows, request="최근 30분 NIC 오류", window=60),
                         f"물은 30분만의 값은 따로 없음 — 링크는 지금 상태, 오류·드롭 수는 최근 60분 합계. {rest}")
        # Counts not read: the line does not promise an hour of them.
        blind = pnic_health.shape([nic("vmnic0", counters=None), nic("vmnic1", counters=None)])
        self.assertTrue(pnic_health.headline(blind, request="최근 7일 NIC 오류").startswith(
            "물은 기간(7일)의 값은 vCenter 실시간 통계에 없음 — 링크는 지금 상태. esx08.lab: 물리 NIC 2개"))

    def test_the_past_of_the_counts(self):
        """The errors or the drops of a time past, with no word of the link: the line is about the counts. It said
        "링크가 끊겼던 이력(1시간 이전)은 …. 끊긴 시각은 호스트 로그에서 확인." to "esx10 vmnic 1시간 이전 오류" (#788 QA)."""
        rows = pnic_health.shape([nic("vmnic0"), nic("vmnic1")])
        have = "링크는 지금 상태, 오류·드롭 수는 최근 60분 합계."
        for q, when in (("esx10 vmnic 1시간 이전 오류", "1시간 이전"), ("esx10 vmnic 1시간 전 오류", "1시간 전"),
                        ("어젯밤 vmnic 드롭 있었어?", "어젯밤"), ("esx10 물리 NIC 드롭 야간", "야간"),
                        ("두 시간 전 NIC 에러 카운터", "두 시간 전"), ("11월 20일 vmnic crc 에러", "11월 20일"),
                        ("this morning vmnic errors", "this morning"), ("점심 시간에 NIC 드롭 있었어?", "점심")):
            with self.subTest(q):
                line = pnic_health.headline(rows, request=q, window=60)
                self.assertTrue(line.startswith(f"물은 때({when})의 오류·드롭 수는 이 값에 없음 — {have} esx08.lab: 물리 NIC 2개"), line[:90])
                self.assertNotIn("끊겼던 이력", line)
                self.assertNotIn("호스트 로그", line)
        # No point said: how often, ever, when.
        for q in ("NIC 에러 난 적 있어?", "vmnic 드롭 자주 발생해?", "vmnic 오류 언제 났어?", "esx10 NIC 오류 있었었어?"):
            with self.subTest(q):
                line = pnic_health.headline(rows, request=q, window=60)
                self.assertTrue(line.startswith(f"지난 오류·드롭 이력은 이 값에 없음 — {have} esx08.lab: 물리 NIC 2개"), line[:90])
                self.assertNotIn("호스트 로그", line)
        # A length with it and no point: the period's own sentence.
        for q, period in (("최근 7일 NIC 오류 자주 발생해?", "7일"), ("esx10 NIC 드롭 2시간 전부터 계속 있어?", "2시간")):
            with self.subTest(q):
                line = pnic_health.headline(rows, request=q, window=60)
                self.assertTrue(line.startswith(f"물은 기간({period})의 값은 vCenter 실시간 통계에 없음 — {have}"), line[:90])
        # A word of the link or the state beside the counts keeps the link's sentence, and its pointer to the host's log.
        for q, when in (("어젯밤 vmnic 링크 오류 있었어?", "어젯밤"), ("어젯밤 vmnic 드롭이랑 링크 다운 있었어?", "어젯밤"),
                        ("esx10 vmnic 상태 어젯밤", "어젯밤"), ("2시간 전 vmnic 다운?", "2시간 전"),
                        # No word of the counts either: as it was.
                        ("esx08 vmnic1 어젯밤", "어젯밤")):
            with self.subTest(q):
                line = pnic_health.headline(rows, request=q, window=60)
                self.assertTrue(line.startswith(f"링크가 끊겼던 이력({when})은 이 값에 없음 — {have} 끊긴 시각은 호스트 로그에서 확인."), line[:90])
        # Counts not read: the line does not promise an hour of them.
        blind = pnic_health.shape([nic("vmnic0", counters=None), nic("vmnic1", counters=None)])
        self.assertTrue(pnic_health.headline(blind, request="어젯밤 vmnic 드롭 있었어?").startswith(
            "물은 때(어젯밤)의 오류·드롭 수는 이 값에 없음 — 링크는 지금 상태. esx08.lab: 물리 NIC 2개"))
        self.assertTrue(pnic_health.headline(blind, request="NIC 에러 난 적 있어?").startswith(
            "지난 오류·드롭 이력은 이 값에 없음 — 링크는 지금 상태. esx08.lab: 물리 NIC 2개"))

    def test_the_past_is_not_what_the_link_reads_now(self):
        rows = pnic_health.shape([nic("vmnic0"), nic("vmnic1")])
        said = "링크가 끊겼던 이력은 이 값에 없음 — 링크는 지금 상태, 오류·드롭 수는 최근 60분 합계. 끊긴 시각은 호스트 로그에서 확인. "
        for q in ("vmnic 다운된 적 있어?", "vmnic 링크 플랩 있어?", "esx08 vmnic1 언제 끊겼어?", "nic link flapping?",
                  "업링크 끊긴 적이 있어?"):
            with self.subTest(q):
                line = pnic_health.headline(rows, request=q, window=60)
                self.assertTrue(line.startswith(said + "esx08.lab: 물리 NIC 2개"), line)
        self.assertTrue(pnic_health.headline(rows, request="어제 vmnic 다운된 적 있어?", window=60).startswith(
            "링크가 끊겼던 이력(어제)은 이 값에 없음 — "))
        # Q775r2-1: a point in the past, a past tense with it, a length said in a word.
        for q, when in (("어젯밤 vmnic 링크 끊겼어?", "어젯밤"), ("새벽 2시에 vmnic 다운됐어?", "새벽 2시"),
                        ("10분 전에 vmnic 다운됐어?", "10분 전"), ("방금 vmnic 다운됐어?", "방금"),
                        ("vmnic0 가 마지막으로 다운된 시각", "")):
            with self.subTest(q):
                line = pnic_health.headline(rows, request=q, window=60)
                self.assertTrue(line.startswith(f"링크가 끊겼던 이력{f'({when})' if when else ''}은 이 값에 없음 — 링크는 지금 상태"), line[:80])
        for q, period in (("이틀간 vmnic 오류 있어?", "이틀"), ("일주일 동안 NIC 에러", "일주일"), ("한 달간 vmnic 드롭", "한 달"),
                          ("주말 동안 vmnic 오류", "주말"), ("24h vmnic drops", "24h"), ("7d NIC errors", "7d")):
            with self.subTest(q):
                line = pnic_health.headline(rows, request=q, window=60)
                self.assertTrue(line.startswith(f"물은 기간({period})의 값은 vCenter 실시간 통계에 없음 — "), line[:80])
        # Q775r3-1: how often, the pluperfect, a weekday, lunch, English points in time.
        for q in ("vmnic 간헐적으로 링크 다운돼?", "월요일에 vmnic 다운됐어?", "점심때 vmnic 링크 다운됐어?", "금요일 밤 vmnic 링크 끊겼어?",
                  "한동안 vmnic 링크 끊겼었어?", "vmnic 계속 다운돼?", "vmnic 자주 끊겨?", "vmnic 링크가 간헐적으로 끊겨",
                  "vmnic link intermittently down", "at 3pm vmnic link down?", "vmnic 링크 끊겼었어?", "물리 NIC 링크 끊겼었나?",
                  "2시간 전 vmnic 다운?", "어제 저녁 vmnic 다운됐어?"):
            with self.subTest(q):
                self.assertTrue(pnic_health.headline(rows, request=q, window=60).startswith("링크가 끊겼던 이력"), q)
        for q in ("over the weekend vmnic errors", "past week vmnic errors", "하룻동안 vmnic 오류"):
            with self.subTest(q):
                self.assertRegex(pnic_health.headline(rows, request=q, window=60), r"^물은 기간")
        # The counts of a point in the past are said as the counts', not as the link's (test_the_past_of_the_counts).
        for q in ("this morning vmnic errors", "점심 시간에 NIC 드롭 있었어?"):
            with self.subTest(q):
                self.assertRegex(pnic_health.headline(rows, request=q, window=60), r"^물은 때\(")
        self.assertTrue(pnic_health.headline(rows, request="2시간 전 vmnic 다운?", window=60).startswith("링크가 끊겼던 이력(2시간 전)"))
        # And whatever a sentence says that this reader does not take for the past, the line itself says "지금은":
        # it is never more than the state now.
        plain = pnic_health.headline(rows, request="vmnic 요새 좀 이상하지 않았어?", window=60)
        self.assertIn("가상 스위치가 쓰는 NIC 링크 지금은 모두 정상(끊겼다 붙은 이력은 이 값에 없음)", plain)
        # What is asked of now stays as it was -- and so does a past tense with no point in time ("is it down").
        for q in ("지금 vmnic 다운된 거 있어?", "현재 물리 NIC 상태", "최근 60분 vmnic 오류", "vmnic1 링크 죽었어?", "vmnic 다운됐어?",
                  "esx 10 down nic 있어?"):
            with self.subTest(q):
                self.assertTrue(pnic_health.headline(rows, request=q, window=60).startswith("esx08.lab: 물리 NIC 2개"), q)
        # "누적 있어?" is the cumulative question, not the past one.
        line = pnic_health.headline(rows, request="NIC 에러 누적 있어?", window=60)
        self.assertTrue(line.startswith("esx08.lab: 물리 NIC 2개"), line)
        self.assertTrue(line.endswith("부팅 이후 누적값은 이 값에 없음 — 최근 60분 합계."))

    def many(self):
        raw = []
        for h in range(40):
            for n in range(4):
                down = (h, n) in ((3, 1), (17, 2), (28, 0))
                raw.append(nic(f"vmnic{n}", host=f"esx{h + 1:02d}.rainbow.lab", speed=None if down else 25000,
                               switches=("ks-mgmt-vds01",) if n < 2 else ("ks-wld-vds02",),
                               counters=None if h == 20 else (100 + h if h % 3 == 0 and n == 1 and not down else 0, 0,
                                                              5 + h if h % 4 == 1 and n == 0 else 0, 0)))
        raw.append({"host": "esx41.rainbow.lab", "error": "호스트 응답 없음"})
        return raw

    def test_the_line_gives_up_names_before_counts_when_it_has_no_room(self):
        rows = pnic_health.shape(self.many())
        ask_ = "vmnic CRC 누적 에러 이중화 깨진 거 있어?"
        full = pnic_health.headline(rows, request=ask_, window=60)
        self.assertGreater(len(full), 500)
        self.assertIn("esx04 vmnic1 ks-mgmt-vds01 남은 업링크 1개, esx18 vmnic2", full)
        one = pnic_health.headline(rows, request=ask_, window=60, room=len(full) - 1)
        self.assertIn("❗ 링크 끊김 3개(esx04 vmnic1 ks-mgmt-vds01 남은 업링크 1개 외 2개)", one)
        self.assertIn("`esxcli network nic stats get -n <vmnic>`", one)
        short = pnic_health.headline(rows, request=ask_, window=60, room=280)
        self.assertEqual(short, "물리 NIC 160개(호스트 40대) — ❗ 링크 끊김 3개 · ❗ 최근 60분 오류 있는 NIC 13개 · ❗ 드롭 있는 NIC 10개."
                                " 오류·드롭 수를 읽지 못한 호스트 1대. 업링크가 하나뿐인 스위치는 없음. 읽지 못한 호스트 1대."
                                " CRC 오류만 따로 센 값은 없음(수신 오류 합계만 읽음). 누적값 아님(최근 60분 합계).")
        self.assertLessEqual(len(short), 280)
        # The room this cap leaves: a third of a small cap, and never what one table row needs.
        self.assertEqual([pnic_health.room_for_headline(c) for c in (800, 1000, 1500, 2800)], [120, 280, 450, 840])

    def test_half_duplex_asked_and_none_is_said(self):
        # Q775r2-4: the first line did not answer the question when there was none.
        rows = pnic_health.shape([nic("vmnic0"), nic("vmnic1"), nic("vmnic2", speed=None, switches=())])
        for q in ("vmnic 반이중 있어?", "물리 NIC 반이중 설정된 것 있어?", "half duplex 인 vmnic 있어?"):
            with self.subTest(q):
                self.assertIn(" · 반이중 NIC 없음(링크가 있는 2개 기준) · ", pnic_health.headline(rows, request=q, window=60))
        self.assertNotIn("반이중", pnic_health.headline(rows, request="물리 NIC 링크 상태", window=60))
        some = pnic_health.shape([nic("vmnic0", duplex=False), nic("vmnic1")])
        self.assertNotIn("반이중 NIC 없음", pnic_health.headline(some, request="vmnic 반이중 있어?", window=60))

    def test_redundancy_asked_names_the_switches_with_one_uplink(self):
        rows = pnic_health.shape([nic("vmnic0"), nic("vmnic1"), nic("vmnic2", switches=("vSwitch1",))])
        self.assertTrue(pnic_health.headline(rows, request="업링크 이중화 깨진 호스트 있어?", window=60).endswith(
            "업링크가 하나뿐인 스위치 1개(esx08 vSwitch1)."))
        self.assertNotIn("하나뿐", pnic_health.headline(rows, request="업링크 상태", window=60))
        pair = pnic_health.shape([nic("vmnic0"), nic("vmnic1")])
        self.assertTrue(pnic_health.headline(pair, request="업링크 이중화 상태", window=60).endswith("업링크가 하나뿐인 스위치는 없음."))

    def test_hosts_not_read_are_named(self):
        rows = pnic_health.shape([nic("vmnic0"), {"host": "esx11.rainbow.lab", "error": "호스트 응답 없음"}])
        self.assertTrue(pnic_health.headline(rows, window=60).endswith("읽지 못한 호스트 1대(esx11)."))
        only = pnic_health.shape([{"host": "esx11.rainbow.lab", "error": "호스트 응답 없음"}])
        self.assertEqual(pnic_health.headline(only), "물리 NIC 을 읽지 못함 — 호스트 1대(esx11).")
        self.assertEqual(pnic_health.headline([]), "물리 NIC 이 없습니다.")
        # Counts read on one host and not on another: the host without them is named.
        mixed = pnic_health.shape([nic("vmnic0"), nic("vmnic0", host="esx09.lab", counters=None)])
        self.assertIn("오류·드롭 수를 읽지 못한 호스트 1대(esx09).", pnic_health.headline(mixed, window=60))

    def test_a_named_vmnic_narrows_the_table_when_the_host_has_it(self):
        rows = pnic_health.shape([nic("vmnic0"), nic("vmnic1", counters=(0, 0, 9, 0))])
        self.assertEqual([r["vmnic"] for r in pnic_health.refine(rows, "esx08 vmnic1 rx errors")], ["vmnic1"])
        self.assertEqual(len(pnic_health.refine(rows, "esx08 vmnic7 rx errors")), 2)
        self.assertEqual(len(pnic_health.refine(rows, "esx08 vmnic 상태")), 2)
        self.assertIn("물은 vmnic7 은 없어 전체 NIC 을 표시.", pnic_health.headline(rows, request="esx08 vmnic7 rx errors"))

    def test_the_window_is_the_shortest_any_host_answered_with(self):
        self.assertEqual(pnic_health.window_of([nic(), dict(nic(), window=12), {"host": "x", "error": "y"}]), 12)
        self.assertIsNone(pnic_health.window_of([nic(counters=None)]))


class TestTheAnswer(unittest.TestCase):

    FLEET = ("물리 NIC 9개(호스트 4대) — 가상 스위치가 쓰는 NIC 링크 지금은 모두 정상(끊겼다 붙은 이력은 이 값에 없음)"
             " · ❗ 최근 60분 오류 있는 NIC 1개(esx10 vmnic1 수신 오류 312건)"
             " · ❗ 드롭 있는 NIC 2개(esx10 vmnic1 수신 드롭 18건, esx08 vmnic0 수신 드롭 57건)."
             " 어느 스위치도 쓰지 않는 NIC 1개는 링크 없음(미사용).")

    def test_the_fleet_table_leads_with_the_nic_that_counted_errors(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "물리 NIC 링크 상태 보여줘")
        self.assertEqual(out["used"]["source"], "vsphere-sdk")
        self.assertEqual(out["headline"], self.FLEET)
        lines = [ln for ln in out["data"]["table"].split("\n") if ln.startswith("| esx")]
        self.assertEqual(len(lines), 9)
        self.assertEqual(lines[0], "| esx10.rainbow.lab | vmnic1 | 25 Gb | ks-mgmt-vds01 | 312 | 0 | 18 | 0 | i40en "
                                   "| ❗ 수신 오류 312건 · 수신 드롭 18건 |")
        self.assertEqual(lines[1], "| esx08.rainbow.lab | vmnic0 | 25 Gb | ks-mgmt-vds01 | 0 | 0 | 57 | 0 | i40en "
                                   "| ❗ 수신 드롭 57건 |")
        self.assertEqual(out["data"]["table"].count("❗"), 2)
        self.assertIn("| esx09.rainbow.lab | vmnic2 | down | - |", out["data"]["table"])

    def test_the_sentences_that_were_answered_with_another_table(self):
        svc = demo_dryrun.build(cap=2800)
        # main: the neighbour table x3, the network list x2, not_available_yet, the host list.
        for q in ("vmnic 다운된 것 있어?", "물리 NIC 오류 카운터", "링크 다운된 업링크 있어?", "NIC 에러 카운터 보여줘",
                  "nic errors", "호스트 NIC 패킷 드롭 있어?", "NIC down 된 호스트 있어?"):
            with self.subTest(q):
                out = ask(svc, q)
                self.assertIsNone(out.get("error"))
                self.assertEqual(out["headline"], self.FLEET)

    def test_one_host_and_one_nic(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "esx09 NIC 상태")
        self.assertEqual(out["headline"], "esx09.rainbow.lab: 물리 NIC 3개 — 가상 스위치가 쓰는 NIC 링크 지금은 모두 정상(끊겼다 붙은 이력은 이 값에 없음)"
                                          " · 최근 60분 오류·드롭 없음. 어느 스위치도 쓰지 않는 NIC 1개는 링크 없음(미사용).")
        lines = [ln for ln in out["data"]["table"].split("\n") if ln.startswith("| esx")]
        self.assertEqual([ln.split(" | ")[1] for ln in lines], ["vmnic0", "vmnic1", "vmnic2"])
        one = ask(svc, "esx08 vmnic0 rx errors")
        self.assertEqual(one["headline"], "esx08.rainbow.lab: 물리 NIC 1개 — 가상 스위치가 쓰는 NIC 링크 지금은 정상(끊겼다 붙은 이력은 이 값에 없음)"
                                          " · 최근 60분 오류 없음 · ❗ 드롭 있는 NIC 1개(esx08 vmnic0 수신 드롭 57건).")
        self.assertEqual(len([ln for ln in one["data"]["table"].split("\n") if ln.startswith("| esx")]), 1)
        # esx08 has no vmnic2: every NIC of the host, and the line says why.
        self.assertIn("물은 vmnic2 은 없어 전체 NIC 을 표시.", ask(svc, "esx08 vmnic2 rx errors")["headline"])

    def test_crc_asked_says_what_is_not_read(self):
        out = ask(demo_dryrun.build(cap=2800), "vmnic CRC 에러 있어?")
        self.assertIn("CRC 오류만 따로 센 값은 vCenter 성능 통계에 없음", out["headline"])

    def test_a_small_cap_keeps_which_nic_and_what_is_wrong(self):
        for cap in (1500, 1000):
            with self.subTest(cap=cap):
                out = ask(demo_dryrun.build(cap=cap), "물리 NIC 링크 상태 보여줘")
                self.assertLessEqual(wire_len(out), cap)
                # At 1000 the generic fit kept host and vmnic and gave up the status: a list of NIC names.
                self.assertEqual(out["data"]["columns"],
                                 ["host", "status"] if cap == 1000 else ["host", "vmnic", "link", "status"])
                first = [ln for ln in out["data"]["table"].split("\n") if ln.startswith("| esx")][0]
                # Host and status alone: the status cell says which vmnic (Q775-5).
                self.assertEqual(first, "| esx10.rainbow.lab | ❗ vmnic1 수신 오류 312건 · 수신 드롭 18건 |" if cap == 1000 else
                                 "| esx10.rainbow.lab | vmnic1 | 25 Gb | ❗ 수신 오류 312건 · 수신 드롭 18건 |")
                # The NIC the table may have dropped is in the first line.
                self.assertIn("esx10 vmnic1 수신 오류 312건", out["headline"])

    def test_forty_hosts_fit_from_a_cap_of_1000_up(self):
        raw = TestTheFirstLine().many()

        async def many(self=None):
            return raw
        kept = demo_dryrun.Vim.collect_pnic_health
        demo_dryrun.Vim.collect_pnic_health = many
        try:
            for q in ("물리 NIC 링크 상태 보여줘", "vmnic CRC 누적 에러 이중화 깨진 거 있어?", "최근 7일 NIC 오류"):
                for cap in (1000, 1100, 1200, 1500, 2000, 2800):
                    with self.subTest(q=q, cap=cap):
                        out = ask(demo_dryrun.build(cap=cap), q, limit=15)
                        self.assertLessEqual(wire_len(out), cap)
                        self.assertIn("❗ 링크 끊김 3개", out["headline"])
                        self.assertIn("오류 있는 NIC 13개", out["headline"])
                        lines = [ln for ln in out["data"]["table"].split("\n") if ln.startswith("| esx")]
                        # Every row says which vmnic, in its own column or in the status cell.
                        self.assertTrue(lines and all("vmnic" in ln for ln in lines), lines[:2])
        finally:
            demo_dryrun.Vim.collect_pnic_health = kept

    def test_what_to_ask_next_is_about_the_marked_nic(self):
        svc = demo_dryrun.build(cap=2800)
        out = ask(svc, "물리 NIC 링크 상태 보여줘")
        self.assertEqual(out["next"], ["esx10 업링크가 어느 스위치 포트에 꽂혀 있어", "esx10 vmnic1 로그 보여줘"])
        # Both are other answers' sentences: the neighbour table and the log lines.
        self.assertEqual(first_key(out["next"][0]), "host_uplinks")
        self.assertFalse(pnic_health.asks(out["next"][1]))
        # Nothing marked: the generic follow-ups stay.
        clean = ask(svc, "esx09 NIC 상태")
        self.assertFalse([n for n in clean.get("next") or [] if "로그" in n or "스위치 포트" in n])
        self.assertEqual(pnic_health.chips(pnic_health.shape([nic("vmnic0"), nic("vmnic1")])), [])
        # A cut table keeps its continuation first.
        cut = ask(demo_dryrun.build(cap=1000), "물리 NIC 링크 상태 보여줘")
        self.assertEqual(cut["next"][0], "나머지 보여줘")
        self.assertLessEqual(wire_len(cut), 1000)

    def test_the_neighbours_keep_their_answers(self):
        svc = demo_dryrun.build(cap=2800)
        uplinks = ("호스트 4대 업링크 8개 — 상단 스위치 ks-tor-01, ks-tor-02 (Arista Networks DCS-7050SX3-48YC8)."
                   " 이웃 정보 없는 포트 1개.")
        for q in ("호스트 업링크 보여줘", "물리 NIC 속도 보여줘", "vmnic0 이 어느 스위치에 연결돼 있어?"):
            with self.subTest(q):
                out = ask(svc, q)
                self.assertEqual(out["headline"], uplinks)
        self.assertNotIn("물리 NIC", str(ask(svc, "VM NIC 연결 끊긴 것 있어?").get("headline") or ""))
        self.assertNotIn("물리 NIC", str(ask(svc, "NIC 다운되면 어떻게 해?").get("headline") or ""))


class TestQaRound4(unittest.TestCase):
    """#775 QA round 4 (all P3)."""

    def rows(self):
        return pnic_health.shape([nic("vmnic0"), nic("vmnic1")])

    def line(self, q, **kw):
        return pnic_health.headline(self.rows(), request=q, window=60, **kw)

    def test_more_ways_to_ask_about_the_past(self):
        # Q775r4-1: the link line says "지금은" either way; what these add is the sentence in front, so that "금주 오류
        # 있었어?" is not answered with the last hour's count alone.
        for q, starts in (("금주 vmnic 오류 있었어?", "물은 기간(금주)의 값은"), ("작년에 vmnic 링크 다운 있었어?", "물은 기간(작년)의 값은"),
                          ("밤사이 vmnic 링크 끊겼어?", "링크가 끊겼던 이력(밤사이)은"), ("did any vmnic ever go down?", "링크가 끊겼던 이력은"),
                          ("11/20 vmnic 링크 다운 있었어?", "링크가 끊겼던 이력(11/20)은"),
                          # Q775r4-2: a date is not twenty days, "earlier today" is not "today", "3일 전부터" is a stretch.
                          ("11월 20일에 vmnic 끊겼어?", "링크가 끊겼던 이력(11월 20일)은"),
                          ("vmnic link down earlier today?", "링크가 끊겼던 이력(earlier today)은"),
                          ("3일 전부터 vmnic 드롭 있어?", "물은 기간(3일)의 값은"), ("3일 전에 vmnic 다운됐어?", "링크가 끊겼던 이력(3일 전)은"),
                          # The label is the point as it was said (Q775r4-4: nothing kept these).
                          ("화요일 새벽 vmnic 다운?", "링크가 끊겼던 이력(화요일 새벽)은"), ("점심때 vmnic 링크 다운됐어?", "링크가 끊겼던 이력(점심)은")):
            with self.subTest(q):
                self.assertTrue(self.line(q).startswith(starts), self.line(q)[:70])
        # Digits with a slash that are no date: a NIC's speeds, a switch port.
        for q in ("10/25G NIC 링크 상태", "Eth1/10 에 꽂힌 vmnic 상태", "vmnic0/1 상태"):
            with self.subTest(q):
                self.assertTrue(self.line(q).startswith("esx08.lab: 물리 NIC 2개"), self.line(q)[:70])

    def test_the_note_beside_now_is_said_once(self):
        # Q775r4-3: the sentence in front already says the history is not here, and a question about now needs no note.
        note = pnic_health.NOW_ONLY
        for q in ("vmnic 간헐적으로 링크 다운돼?", "월요일에 vmnic 다운됐어?", "did any vmnic ever go down?"):
            with self.subTest(q):
                self.assertEqual(self.line(q).count("이력"), 1)
                self.assertIn("NIC 링크 지금은 모두 정상 · ", self.line(q))
        for q in ("지금 vmnic 링크 다운된 거 있어?", "현재 물리 NIC 상태 보여줘", "vmnic status now"):
            with self.subTest(q):
                self.assertEqual(self.line(q), "esx08.lab: 물리 NIC 2개 — 가상 스위치가 쓰는 NIC 링크 지금은 모두 정상 · 최근 60분 오류·드롭 없음.")
        # Any other sentence keeps it -- a period in front says nothing of the history -- and "지금은" is in every one.
        for q in ("vmnic link status", "esx08 vmnic 상태", "최근 7일 NIC 오류", "vmnic 요새 좀 이상하지 않았어?"):
            with self.subTest(q):
                self.assertIn("NIC 링크 지금은 모두 정상" + note, self.line(q))
        # One NIC is not "모두".
        one = pnic_health.headline(pnic_health.shape([nic("vmnic0")]), request="esx08 vmnic0 상태", window=60)
        self.assertEqual(one, "esx08.lab: 물리 NIC 1개 — 가상 스위치가 쓰는 NIC 링크 지금은 정상" + note + " · 최근 60분 오류·드롭 없음.")

    def test_the_short_line_still_says_now(self):
        # Q775r4-4: with no room the note goes and "지금은" stays -- under a small cap this is the line the user reads.
        many = pnic_health.shape([nic(f"vmnic{i}", host=f"esx{h:02d}.lab") for h in range(1, 41) for i in range(2)])
        for q in ("vmnic link status", "vmnic 자주 끊겨?", "물리 NIC 상태 보여줘"):
            with self.subTest(q):
                short = pnic_health.headline(many, request=q, window=60, room=60)
                self.assertIn("가상 스위치가 쓰는 NIC 링크 지금은 모두 정상 · ", short)
                self.assertNotIn(pnic_health.NOW_ONLY, short)


class TestAPeriodSaidInParts(unittest.TestCase):
    """"1시간 30분" is ninety minutes: read part by part it was two periods of an hour at most, and the hour of samples
    answered it with no word that it was less than asked (found reading #786, whose 60-minute boundary is this reader's)."""

    @classmethod
    def setUpClass(cls):
        from test_chip_rest_section_552 import service
        cls.service = staticmethod(service)

    def test_parts_said_one_after_another_are_one_period(self):
        for q, said in (("esx10 NIC 드롭 지난 1시간 30분", "1시간 30분"), ("1 시간 30 분 NIC 오류", "1시간 30분"), ("esx10 NIC 드롭 1시간 반", "1시간 반"),
                        ("esx10 NIC 드롭 1시간반", "1시간 반"), ("esx10 NIC 드롭 한 시간 반", "한 시간 반"), ("esx10 NIC 드롭 1.5시간", "1.5시간"),
                        ("esx10 NIC 드롭 두 시간", "두 시간"), ("nic errors last 1 hour 30 minutes", "1 hour 30 minutes"),
                        ("nic errors last 1h 30m", "1h 30m"), ("nic errors 1.5 hours", "1.5 hours"), ("지난 2일 3시간 NIC 오류", "2일 3시간"),
                        ("세 달 동안 vmnic 오류", "세 달"), ("두 주 vmnic 오류", "두 주"),
                        ("esx10 물리 NIC 드롭 몇 시간 동안", "몇 시간"), ("nic errors over the last several hours", "several hours"),
                        # as before
                        ("esx10 NIC 드롭 90분", "90분"), ("최근 7일 NIC 오류", "7일"), ("24h vmnic drops", "24h"), ("7d NIC errors", "7d"),
                        ("NIC errors last 2 weeks", "2 weeks"), ("최근 3 개월 NIC 오류", "3개월"), ("한 달 vmnic 오류", "한 달")):
            with self.subTest(q):
                self.assertEqual(pnic_health.asked_period(q), said)

    def test_a_word_that_goes_on_is_no_half_and_no_unit(self):
        """"1시간 반드시 확인"·"반복된"·"반영해서": the hour the samples cover, not ninety minutes (Q787-1). "두 주요 업링크"·
        "세 주기": no weeks (Q787-4). The half and the unit are read where the length ends -- "반 동안", "반쯤", "두 시간째"."""
        for q in ("esx10 NIC 오류 최근 1시간 반드시 확인", "지난 1시간 반복된 vmnic 링크 다운 있어?", "esx10 NIC 오류 최근 1시간 반영해서 보여줘",
                  "esx10 NIC 오류 한 시간 반드시 확인", "esx10 NIC 오류 1시간 반응 없음", "esx10 NIC 1시간 반이중 링크",
                  "esx10 NIC 두 주요 업링크 오류", "esx10 NIC 오류 세 주기", "한 시간대별로 vmnic 오류"):
            with self.subTest(q):
                self.assertEqual(pnic_health.asked_period(q), "")
        for q, said in (("esx10 NIC 오류 최근 2시간 반복 발생", "2시간"), ("esx10 NIC 오류 두 시간 반복 발생", "두 시간"),
                        ("esx10 NIC 드롭 지난 1시간 반 동안", "1시간 반"), ("esx10 NIC 드롭 1시간 반동안", "1시간 반"), ("esx10 NIC 드롭 1시간 반쯤", "1시간 반"),
                        ("esx10 NIC 드롭 1시간 반이나 있었어?", "1시간 반"), ("esx10 NIC 드롭 한 시간 반만에", "한 시간 반"),
                        ("esx10 NIC 드롭 한 시간 반 정도", "한 시간 반"), ("esx10 vmnic 두 시간째 끊겨 있어", "두 시간"), ("세 달치 vmnic 오류", "세 달"),
                        ("두 달간 vmnic 오류", "두 달"), ("두 주일 동안 vmnic 오류", "두 주일"), ("두 시간 전부터 vmnic 오류", "두 시간")):
            with self.subTest(q):
                self.assertEqual(pnic_health.asked_period(q), said)
        # Every ending a length is said with, on the half and on the unit, alone and before a particle.
        tails = ("동안", "간", "만", "쯤", "째", "전", "가량", "정도", "남짓", "이상", "이내", "넘게", "여", "내", "안", "치")
        particles = ("에는", "에도", "에", "은", "는", "이나", "이", "가", "을", "를", "의", "도", "까지")
        for end in tails + particles + tuple(t + "에" for t in ("동안", "만", "이내", "안")) + ("간의", "쯤은", "째가"):
            with self.subTest(end):
                self.assertEqual(pnic_health.asked_period(f"esx10 NIC 드롭 1시간 반{end} 있었어"), "1시간 반")
                self.assertEqual(pnic_health.asked_period(f"esx10 NIC 드롭 두 시간{end} 있었어"), "두 시간")
        self.assertFalse(pnic_health.asks_values("esx10 NIC 두 주요 업링크"))
        calm = str(ask(demo_dryrun.build(cap=2800), "esx10 NIC 오류 최근 1시간 반드시 확인").get("headline") or "")
        self.assertTrue(calm.startswith("esx10.rainbow.lab: 물리 NIC 2개"), calm[:60])
        calm = str(ask(demo_dryrun.build(cap=2800), "지난 1시간 반복된 vmnic 링크 다운 있어?").get("headline") or "")
        self.assertTrue(calm.startswith("물리 NIC "), calm[:60])
        self.assertNotIn("물은 기간", calm)

    def test_minutes_after_hours_are_counted_once(self):
        """"1h 30min" is ninety minutes: "30min" was read by two patterns and counted twice (Q787-2)."""
        for q, said in (("esx10 NIC 오류 1h 30min", "1h 30min"), ("esx10 NIC 오류 1h 30 min", "1h 30 min"), ("esx10 NIC 오류 1h 30mins", "1h 30mins"),
                        ("esx10 NIC 오류 1h30m", "1h 30m"), ("esx10 NIC 오류 1h30min", "1h 30min"), ("esx10 NIC 오류 1h30minutes", "1h 30minutes"),
                        ("esx10 NIC 오류 2h 15 minutes", "2h 15 minutes")):
            with self.subTest(q):
                self.assertEqual(pnic_health.asked_period(q), said)
                self.assertEqual([minutes for minutes, _ in pnic_health._periods(q)], [135 if q.startswith("esx10 NIC 오류 2h") else 90])
        for q in ("esx10 NIC 오류 0h 40min", "esx10 NIC 오류 0h 40m", "esx10 NIC 오류 1h 0min", "esx10 vmnic 1h 100M 링크"):
            with self.subTest(q):
                self.assertEqual(pnic_health.asked_period(q), "")
        line = str(ask(demo_dryrun.build(cap=2800), "esx10 NIC 오류 1h 30min").get("headline") or "")
        self.assertTrue(line.startswith("물은 기간(1h 30min)의 값은 vCenter 실시간 통계에 없음 — "), line[:70])

    def test_an_hour_at_most_is_inside_the_samples(self):
        for q in ("esx10 NIC 드롭 1시간", "esx10 NIC 드롭 한 시간", "esx10 NIC 드롭 최근 60분", "esx10 NIC 드롭 최근 30분", "esx10 NIC 드롭 0.5시간",
                  "nic errors last 1 hour", "nic errors last 45 mins", "esx10 NIC 드롭 몇 분 동안", "vmnic 오류 몇 건이야",
                  # no period at all: a link speed, 일반·일부, 최대한
                  "vmnic 100M 링크 상태", "vmnic 10G 링크 다운", "NIC 2 일반 정보 오류", "esx 3일부 NIC 오류", "최대한 시간 내 vmnic 오류"):
            with self.subTest(q):
                self.assertEqual(pnic_health.asked_period(q), "")
        # The window the host answered with decides, not the hour: 90 minutes of samples cover "1시간 30분".
        self.assertEqual(pnic_health.asked_period("esx10 NIC 드롭 1시간 30분", window=90), "")
        self.assertEqual(pnic_health.asked_period("esx10 NIC 드롭 1시간 30분", window=45), "1시간 30분")
        self.assertEqual(pnic_health.asked_period("esx10 NIC 드롭 최근 1시간", window=45), "1시간")
        # Two periods apart are two: the first that the samples do not cover is the one said.
        self.assertEqual(pnic_health.asked_period("최근 30분 그리고 2시간 NIC 오류"), "2시간")

    def test_the_first_line_says_the_whole_period(self):
        for q, said in (("esx10 NIC 드롭 지난 1시간 30분", "1시간 30분"), ("esx10 NIC 드롭 1시간 반", "1시간 반"), ("최근 한 시간 반 NIC 오류", "한 시간 반"),
                        ("nic errors last 1h 30m", "1h 30m"), ("최근 1.5시간 vmnic 오류?", "1.5시간")):
            for svc in (self.service(), demo_dryrun.build(cap=2800)):
                with self.subTest(q):
                    line = str(ask(svc, q).get("headline") or "")
                    self.assertTrue(line.startswith(f"물은 기간({said})의 값은 vCenter 실시간 통계에 없음 — "), line[:70])
        calm = str(ask(demo_dryrun.build(cap=2800), "esx10 NIC 드롭 최근 1시간").get("headline") or "")
        self.assertTrue(calm.startswith("esx10.rainbow.lab: 물리 NIC 2개"), calm[:60])

    def test_a_point_in_the_past_said_in_parts(self):
        rows = ask(demo_dryrun.build(cap=2800), "물리 NIC 링크 상태 보여줘")
        self.assertIn("물리 NIC", rows["headline"])
        for q, said in (("1시간 30분 전 vmnic 다운?", "1시간 30분 전"), ("1시간 반 전 vmnic 링크 끊겼어?", "1시간 반 전"),
                        ("2시간 전 vmnic 다운?", "2시간 전"), ("30분 전 vmnic 다운?", "30분 전"),
                        ("2026-11-20 vmnic 링크 다운 있었어?", "2026-11-20"),
                        # The hours in Korean numerals are the point the digits are: not a length of two hours (Q787-3).
                        ("esx10 vmnic 두 시간 전 다운됐어?", "두 시간 전"), ("esx10 vmnic 세 시간 전에 끊겼어?", "세 시간 전"),
                        ("esx10 vmnic 한 시간 전 다운됐어?", "한 시간 전"), ("esx10 vmnic 1시간 전 다운됐어?", "1시간 전"),
                        ("한 시간 반 전 vmnic 다운?", "한 시간 반 전"), ("두 시간 30분 전 vmnic 다운?", "두 시간 30분 전"),
                        # "About" between the length and "전" is the same point (Q787r2-1), and the line says "전" (Q787r2-2).
                        ("esx10 vmnic 두 시간쯤 전 다운됐어?", "두 시간쯤 전"), ("esx10 vmnic 1시간 반쯤 전 다운됐어?", "1시간 반쯤 전"),
                        ("esx10 vmnic 한 시간 반쯤 전 다운됐어?", "한 시간 반쯤 전"), ("esx10 vmnic 두 시간여 전 다운됐어?", "두 시간여 전"),
                        ("esx10 vmnic 두 시간 정도 전에 끊겼어?", "두 시간 정도 전"), ("esx10 vmnic 세 시간가량 전에 끊겼어?", "세 시간가량 전"),
                        ("esx10 vmnic 1시간 반쯤 전에 끊겼어?", "1시간 반쯤 전"), ("esx10 vmnic 두 시간 남짓 전 다운됐어?", "두 시간 남짓 전"),
                        ("esx10 vmnic 2시간쯤 전 다운됐어?", "2시간쯤 전"), ("esx10 vmnic 2시간여 전 다운됐어?", "2시간여 전"),
                        ("esx10 vmnic 2시간 정도 전에 끊겼어?", "2시간 정도 전"), ("esx10 vmnic 30분쯤 전 다운됐어?", "30분쯤 전"),
                        ("esx10 vmnic 두 시간 전쯤 다운됐어?", "두 시간 전"),
                        # Every unit a length is read in: the weeks and months too, in digits and in Korean numerals.
                        ("esx10 vmnic 두 주 전 다운됐어?", "두 주 전"), ("esx10 vmnic 2주 전 다운됐어?", "2주 전"),
                        ("esx10 vmnic 세 달 전 다운됐어?", "세 달 전"), ("esx10 vmnic 3개월 전 다운됐어?", "3개월 전"),
                        ("esx10 vmnic 2달 전 다운됐어?", "2달 전"), ("esx10 vmnic 1년 전 다운됐어?", "1년 전"),
                        ("esx10 vmnic 한 달 전 다운됐어?", "한 달 전"), ("esx10 vmnic 세 달쯤 전 다운됐어?", "세 달쯤 전"),
                        ("esx10 vmnic 두 주일 전에 끊겼어?", "두 주일 전"),
                        # "이전" is "전" said in full (#787 QA round 3, a note): the line names the point with it.
                        ("esx10 vmnic 두 시간 이전에 다운됐어?", "두 시간 이전"), ("esx10 vmnic 두 시간 이전 다운됐어?", "두 시간 이전"),
                        ("esx10 vmnic 2시간 이전에 끊겼어?", "2시간 이전"), ("esx10 vmnic 1시간 반 이전에 끊겼어?", "1시간 반 이전"),
                        ("esx10 vmnic 두 시간쯤 이전에 끊겼어?", "두 시간쯤 이전"), ("esx10 vmnic 두 주 이전 다운됐어?", "두 주 이전"),
                        ("esx10 vmnic 30분 이전에 끊겼어?", "30분 이전")):
            with self.subTest(q):
                line = str(ask(demo_dryrun.build(cap=2800), q).get("headline") or "")
                self.assertTrue(line.startswith(f"링크가 끊겼던 이력({said})은 이 값에 없음"), line[:60])

    def test_a_word_that_starts_with_jeon_is_no_point_in_the_past(self):
        """"최근 7일 전체 호스트"·"7일 전부"·"두 시간 전혀 없어?": the length, not "7일 전". "전부터" is a length as before."""
        for q, said in (("최근 7일 전체 호스트 NIC 오류", "7일"), ("최근 24시간 전체 vmnic 드롭", "24시간"), ("최근 7일 전부 보여줘 NIC 오류", "7일"),
                        ("esx10 NIC 오류 최근 2시간 전혀 없어?", "2시간"), ("esx10 NIC 오류 두 시간 전혀 없어?", "두 시간"),
                        ("esx10 vmnic 세 시간 전부터 오류", "세 시간"), ("esx10 vmnic 2시간 여전히 끊겨 있어?", "2시간"),
                        ("최근 2주 전체 호스트 NIC 오류", "2주"), ("최근 3개월 전부터 vmnic 오류", "3개월"), ("두 주 전부터 vmnic 오류", "두 주"),
                        ("esx10 vmnic 두 시간 이전부터 오류", "두 시간"), ("esx10 vmnic 2시간 이전부터 오류", "2시간")):
            with self.subTest(q):
                self.assertFalse(pnic_health.asks_history(q))
                line = str(ask(demo_dryrun.build(cap=2800), q).get("headline") or "")
                self.assertTrue(line.startswith(f"물은 기간({said})의 값은 vCenter 실시간 통계에 없음 — "), line[:70])

    def test_a_time_of_day_the_samples_cannot_be_cut_to(self):
        """"야간"·"업무 시간"·a date, asked of the drops: said, not answered with the last hour in silence -- and as the
        drops' time, not the link's."""
        for q, said in (("esx10 물리 NIC 드롭 야간", "야간"), ("esx10 vmnic 드롭 업무 시간", "업무 시간"),
                        ("esx10 물리 NIC 드롭 2026-11-20", "2026-11-20"), ("esx10 물리 NIC 드롭 두 시간 이전", "두 시간 이전")):
            with self.subTest(q):
                line = str(ask(demo_dryrun.build(cap=2800), q).get("headline") or "")
                self.assertTrue(line.startswith(f"물은 때({said})의 오류·드롭 수는 이 값에 없음 — 링크는 지금 상태"), line[:60])

    def test_the_period_in_korean_numerals_asks_for_the_counts(self):
        self.assertTrue(pnic_health.asks_values("최근 한 시간 반 NIC 오류"))
        self.assertTrue(pnic_health.asks_values("두 시간 동안 vmnic 오류"))
        self.assertFalse(pnic_health.asks_values("최대한 시간 내 vmnic 오류"))
        self.assertFalse(pnic_health.asks("한 시간 vmnic 오류 방법"))



class TestWithTheDocumentsLoaded(unittest.TestCase):
    """159 has the KB loaded and the unit tests above do not: "호스트 NIC 누적 에러" and "최근 7일 NIC 오류" answered the
    table here and the hardware-vendor article (KB 341594) there (#775, the 159 run of 11-21)."""

    @classmethod
    def setUpClass(cls):
        from test_chip_rest_section_552 import service
        cls.service = staticmethod(service)

    def source(self, question):
        out = ask(self.service(), question)
        return str(out.get("source") or (out.get("used") or {}).get("source") or out.get("error") or ""), out

    def test_the_counts_asked_for_and_a_question_are_the_table(self):
        for q in ("호스트 NIC 누적 에러", "최근 7일 NIC 오류", "물리 NIC 오류 카운터", "esx08 vmnic1 rx errors",
                  "최근 30분 NIC 오류", "NIC errors last 2 weeks", "vmnic 간헐적으로 링크 다운돼?", "물리 NIC 링크 상태 보여줘",
                  "vmnic 다운된 것 있어?", "vmnic link status",
                  # A question with no count word in it: the same sentence without "?" is a symptom told (below).
                  "vmnic 자주 끊겨?", "물리 NIC 링크 괜찮아?", "vmnic 링크가 간헐적으로 끊겨?", "물리 NIC 오류 많아?",
                  # Q775r6-1: which has the most, where, a time of day, a polite ending. Each was the table at c4f969f
                  # and an article (or "문서에서 해당 내용을 찾지 못했습니다") at 8eb48fd.
                  "가장 오류 많은 vmnic?", "NIC 오류 많은 호스트 어디?", "vmnic 링크 괜찮은가요?", "NIC 에러 제일 많은 데 어디?",
                  "오류 가장 많은 NIC?", "vmnic 오류 많은 곳 어디야?", "top vmnic errors?", "most NIC errors?", "NIC 오류 누적 값",
                  "어제 오후 vmnic 오류", "오늘 오전 NIC 오류", "yesterday afternoon vmnic errors", "over the weekend vmnic errors",
                  "드롭 제일 많은 vmnic?", "새벽에 vmnic 끊겼어?", "주말에 NIC 오류 있었어?", "this morning vmnic errors",
                  "vmnic 드롭 많은 순서대로", "vmnic 링크 정상인가요?", "vmnic 자주 끊겨요?", "물리 NIC 오류 많나요?",
                  "vmnic 다운된 것 있습니까?"):
            with self.subTest(q):
                source, out = self.source(q)
                self.assertEqual(source, "vsphere-sdk", out.get("headline"))
                self.assertRegex(out["headline"], "물리 NIC|링크가 끊겼던 이력|물은 기간")
        week = ask(self.service(), "최근 7일 NIC 오류")
        self.assertTrue(week["headline"].startswith("물은 기간(7일)의 값은 vCenter 실시간 통계에 없음 — "), week["headline"][:80])

    def test_a_symptom_told_and_a_how_to_keep_their_documents(self):
        for q in ("vmnic 링크가 간헐적으로 끊겨", "nic errors", "vmnic 오류 트러블슈팅", "vmnic2 rx errors 트러블슈팅", "NIC 다운되면 어떻게 해?",
                  "vmnic 오류 원인",
                  # An English "show …" is the article's on main (test_followups_655_batch) and stays so.
                  "show hosts NIC errors", "show nic errors on esx09",
                  # Q775r5-1: how to, why and which command in words the how-to list did not have. Each was an article
                  # on main and the NIC table at c4f969f.
                  "vmnic down troubleshooting?", "NIC 카운터 확인 명령어는?", "what causes vmnic rx errors?", "vmnic link state 확인 명령어?",
                  "vmnic 오류 카운터 확인 명령어?", "NIC 카운터 확인 명령어", "NIC errors troubleshooting?", "troubleshoot vmnic link down?",
                  "physical NIC errors troubleshoot?", "what causes CRC errors on a NIC?", "reasons for NIC errors?",
                  "물리 NIC 오류 카운터는 어디서 봐?", "NIC 오류 카운터 어디서 확인해?", "NIC 오류는 언제 생겨?", "vmnic 오류 카운터 통계 수준?",
                  "NIC 오류 기준값?", "vmnic link down troubleshooting", "what causes CRC errors on a NIC"):
            with self.subTest(q):
                source, out = self.source(q)
                self.assertNotEqual(source, "vsphere-sdk", out.get("headline"))
                self.assertNotIn("물리 NIC", str(out.get("headline") or ""))

    def test_which_sentences_ask_for_the_counts(self):
        for q in ("호스트 NIC 누적 에러", "esx08 vmnic2 rx errors", "NIC 오류 카운터", "최근 7일 NIC 오류", "주말 동안 vmnic 오류"):
            with self.subTest(q):
                self.assertTrue(pnic_health.asks_values(q))
        for q in ("nic errors", "vmnic 링크가 간헐적으로 끊겨", "vmnic 다운됐어", "vmnic2 rx errors 트러블슈팅", "NIC 오류 통계 확인 방법",
                  "show hosts NIC errors"):
            with self.subTest(q):
                self.assertFalse(pnic_health.asks_values(q))
        from vcenter_mcp import vim_client
        owning = [f.key for f in vim_client.FLEET_QUERIES if f.owns_sentence]
        self.assertIn("host_pnics", owning)
        self.assertFalse({"host_uplinks", "vm_snapshots", "host_info"} & set(owning))
        # The documents' how-to words keep a sentence out of this table with or without the KB.
        for q in ("vmnic 오류 트러블슈팅 알려줘", "NIC 드롭 권장 조치 알려줘"):
            with self.subTest(q):
                self.assertFalse(pnic_health.asks(q))


class TestQaRound5(unittest.TestCase):
    """#775 QA round 5."""

    @classmethod
    def setUpClass(cls):
        from test_chip_rest_section_552 import service
        cls.service = staticmethod(service)

    @staticmethod
    def own(question):
        from vcenter_mcp import vim_client
        return next(f for f in vim_client.FLEET_QUERIES if f.key == "host_pnics").owns_sentence(question)

    def test_the_how_to_sentences_are_not_this_tables_with_or_without_the_documents(self):
        # Q775r5-1: with no KB these had been the table since round 4.
        for q in ("vmnic down troubleshooting?", "NIC 카운터 확인 명령어는?", "what causes vmnic rx errors?", "vmnic link state 확인 명령어?",
                  "NIC 카운터 확인 명령어", "troubleshoot vmnic link down?", "reasons for NIC errors?", "물리 NIC 오류 카운터는 어디서 봐?",
                  "NIC 오류는 언제 생겨?", "vmnic 오류 카운터 통계 수준?", "NIC 오류 기준값?", "NIC 오류 best practice"):
            with self.subTest(q):
                self.assertFalse(pnic_health.asks(q))
                self.assertFalse(pnic_health.asks_values(q))
                self.assertFalse(self.own(q))
                self.assertNotIn("물리 NIC", str(ask(demo_dryrun.build(cap=2800), q).get("headline") or ""))
        # Where and when it broke are asked of this environment.
        for q in ("vmnic 어디서 끊겼어?", "vmnic 언제 끊겼어?"):
            with self.subTest(q):
                self.assertTrue(pnic_health.asks(q))

    def test_a_word_the_table_does_not_know_leaves_the_sentence_to_the_documents(self):
        # The rule, not a list of how-to words (Q775r5-3: the function by itself).
        from vcenter_mcp.vim_client import says_only, state_ask_beats_kb
        for q in ("vmnic 오류 트러블슈팅?", "vmnic 오류 아무말?", "nic errors whatever?", "vmnic 링크 상태 best-practice?", "NIC 오류 점검 3가지?",
                  "vmnic 링크 상태 체크리스트?", "NIC 다운되면 어떻게 돼?", "vmnic 링크 상태 어떻게 확인해?", "NIC 오류 카운터 기본값은?",
                  "우리 vmnic 왜 자주 끊겨?", "vmnic 링크 상태 어디서 봐?", "vmnic 오류 뭐야?", "vmnic 링크 테스트?", "how do we check nic errors?",
                  "what is the nic error threshold?", "NIC 오류 임계치?"):
            with self.subTest(q):
                self.assertFalse(state_ask_beats_kb(q, pnic_health.knows, pnic_health.asks_values))
                self.assertFalse(self.own(q))
        for q in ("vmnic 오류 많아?", "물리 NIC 링크 상태 어떻게 돼 있어?", "NIC errors last 2 weeks", "esx08 vmnic1 rx errors", "주말 동안 vmnic 오류",
                  "vmnic 다운된 적 있어?", "vmnic3이 자주 끊겨?"):
            with self.subTest(q):
                self.assertTrue(state_ask_beats_kb(q, pnic_health.knows, pnic_health.asks_values))
        # Whose it is, since when and how much put no question of their own into the sentence: these went back to
        # the article (KB 318898) while "vmnic 자주 끊겨?" was the table.
        for q in ("우리 vmnic 자주 끊겨?", "vmnic 요즘 자주 끊겨?", "vmnic 아직도 끊겨?", "호스트들 vmnic 링크 괜찮아?", "do we have any nic errors?"):
            with self.subTest(q):
                self.assertTrue(self.own(q))
                out = ask(self.service(), q)
                self.assertEqual((out.get("used") or {}).get("source"), "vsphere-sdk", out.get("headline"))
                self.assertRegex(str(out.get("headline")), "물리 NIC|링크가 끊겼던 이력은 이 값에 없음")
        # Neither a question, a state word nor the counts: a symptom told.
        self.assertFalse(state_ask_beats_kb("vmnic 링크가 간헐적으로 끊겨", pnic_health.knows, pnic_health.asks_values))
        self.assertFalse(state_ask_beats_kb("vmnic 오류 많아?", lambda word: False))
        none = lambda word: False                                              # noqa: E731
        for q, said in (("esx08 rainbow-sr02-ds-02 esx.rainbow.lab vmnic3 있어?", True), ("7일 24시간 2개가 있어?", True),
                        ("best-practice 있어?", False), ("trouble-shooting 있어?", False), ("3가지 있어?", False)):
            with self.subTest(q):
                self.assertEqual(says_only(q, none), said)

    def test_an_order_or_a_case_asked_of_the_counts_is_the_table(self):
        # Q775r5-2: 순서 · 단계 · 주의 · 사례 are how-to words of the documents' list, not of these sentences.
        for q in ("vmnic 오류 많은 순서로 보여줘", "호스트 순서로 vmnic 오류 보여줘", "vmnic 순서대로 링크 상태 보여줘", "물리 NIC 상태 단계별로 보여줘",
                  "vmnic 링크 상태 주의 필요한 것", "vmnic 오류 사례 보여줘"):
            for svc in (self.service(), demo_dryrun.build(cap=2800)):
                with self.subTest(q):
                    self.assertTrue(pnic_health.asks(q))
                    self.assertTrue(str(ask(svc, q).get("headline") or "").startswith("물리 NIC 9개(호스트 4대)"), q)


class TestQaRound6(unittest.TestCase):
    """#775 QA round 6."""

    @staticmethod
    def own(question):
        from vcenter_mcp import vim_client
        return next(f for f in vim_client.FLEET_QUERIES if f.key == "host_pnics").owns_sentence(question)

    def test_every_ending_a_state_is_asked_in(self):
        # Q775r6-1: the endings are written once (vim_client.said), not verb by verb.
        asked = {"끊기다": ("끊겨", "끊겨요", "끊겼어", "끊겼어요", "끊겼나요", "끊겼습니까", "끊겼었어", "끊기나요", "끊깁니까", "끊어졌어요"),
                 "괜찮다": ("괜찮아", "괜찮아요", "괜찮나요", "괜찮습니까", "괜찮은가요", "괜찮은지", "괜찮죠", "괜찮을까요"),
                 "있다": ("문제 있어", "문제 있어요", "문제 있나요", "문제 있습니까", "문제 있었나요", "문제 없나요", "문제없습니까", "이상 없어요"),
                 "이다": ("정상이야", "정상이에요", "정상인가요", "정상입니까", "정상인지", "정상이죠", "문제야", "문제인가요"),
                 "되다": ("다운됐어", "다운됐어요", "다운됐나요", "다운됐습니까", "다운되나요", "다운됩니까", "죽었어요", "떨어졌나요"),
                 "많다": ("오류 많아", "오류 많아요", "오류 많나요", "오류 많습니까", "오류 많은가요", "오류 많은지")}
        for verb, forms in asked.items():
            for form in forms:
                with self.subTest(verb=verb, form=form):
                    self.assertTrue(self.own(f"vmnic 링크 {form}?"))
        for form in ("끊기면", "끊기려면", "끊겨서", "끊길 때", "끊기는 이유", "괜찮으면", "다운되면", "다운타임", "상태란", "정상화",
                     "정상 범위", "문제점", "문제 해결", "오류 많으면", "오류 많아지면"):
            with self.subTest(form=form):
                self.assertFalse(self.own(f"vmnic 링크 {form}?"))

    def test_a_word_is_known_whole_or_not_at_all(self):
        # Q775r6-3: with search in place of fullmatch these were taken from the documents.
        from vcenter_mcp.vim_client import state_ask_beats_kb
        for q in ("rx errors threshold?", "rx errors 몇 건이면 문제야?", "NIC 오류 몇 건부터 문제야?", "물리 NIC 중 주의할 것 있어?",
                  "vmnic 링크 상태 주의 필요한 것", "vmnic 오류 어디서 확인해?", "vmnic 링크 상태 어디서 확인해?"):
            with self.subTest(q):
                self.assertFalse(state_ask_beats_kb(q, pnic_health.knows, pnic_health.asks_values))
        for word in ("errorsx", "xnic", "vmnics1x", "링크드", "오류율", "드롭률", "카운터값의미"):
            with self.subTest(word):
                self.assertFalse(pnic_health.knows(word))

    def test_what_is_known_of_it_and_how_a_count_is_read_are_not_the_table(self):
        # Q775r6-2: the neighbour table or the network list answered them on main, and this table since round 4.
        for q in ("NIC 드롭 known issue 있어?", "NIC 카운터 리셋 돼?", "vmnic link flapping known issue?", "NIC 드롭 카운터 해석 좀",
                  "NIC 오류 몇 건부터 문제야?", "NIC 드롭 정상이야 아니면 문제야? 판단 기준?", "NIC 드롭 몇 건이 정상이야?", "vmnic 상태 값 종류?",
                  "NIC 오류 카운터 해석?", "NIC 오류 카운터 초기화?", "물리 NIC 오류 줄이는 법?", "rx errors threshold?"):
            with self.subTest(q):
                self.assertFalse(pnic_health.asks(q))
                self.assertNotIn("물리 NIC", str(ask(demo_dryrun.build(cap=2800), q).get("headline") or ""))

    def test_a_ranking_asks_for_the_counts(self):
        for q in ("vmnic 드롭 많은 순서대로", "가장 오류 많은 vmnic", "오류 제일 많은 NIC", "top vmnic errors", "most NIC errors"):
            with self.subTest(q):
                self.assertTrue(pnic_health.asks_values(q))
                self.assertTrue(self.own(q))
        self.assertFalse(pnic_health.asks_values("가장 흔한 NIC 오류 원인"))
        self.assertFalse(self.own("가장 흔한 NIC 오류?"))



class TestBothSweepsInOneSentence(unittest.TestCase):
    """QA of #785 (Q785-1): with both sweeps in one service, a sentence asking the storage paths and the NICs got the
    NIC table alone. It stays the storage sweep's, as on main before the NIC sweep."""

    def test_a_sentence_asking_both_is_the_storage_sweeps(self):
        from vcenter_mcp import vim_client
        for q in ("스토리지 경로랑 vmnic 상태 보여줘", "esx08 스토리지 경로랑 vmnic 상태 보여줘",
                  "vmnic 이랑 스토리지 경로 상태 보여줘"):
            with self.subTest(q=q):
                self.assertEqual(vim_client.match_fleet_query(q).key, "host_storage_paths")
        for q in ("vmnic 상태 보여줘", "물리 NIC 오류 카운터", "esx08 vmnic2 rx errors"):
            with self.subTest(q=q):
                self.assertEqual(vim_client.match_fleet_query(q).key, "host_pnics")


class TestWhichCountsADropSentenceAsks(unittest.TestCase):
    """#768 G-62 (admin decision 2026-11-21 20:30): a host's physical NIC drops with no period or one of an hour at most
    are this table's (the real-time samples), a longer period Operations' counters. Before it the same question split on
    its words -- "esx10 NIC 패킷 드롭" to Operations, "esx10 vmnic 드롭" here. After review R786r2 (admin decision (가),
    11-22) a sentence moves only when its times are the few listed (_TIME_PHRASES) and every other word is known
    (_drop_words): anything else is "", main's route."""

    def test_no_time_or_the_last_hour_is_now(self):
        for q in ("esx10 NIC 패킷 드롭", "esx10 업링크 드롭", "esx10 랜카드 드롭", "esx10 vmnic 드롭", "물리 NIC 드롭",
                  "esx10 pNIC 드롭 있어?", "호스트 NIC 드롭 있어?", "esx10 네트워크 어댑터 rx 드롭 있어?",
                  "esx10 NIC 드롭 상태 확인", "esx10 NIC 드롭 이상 없어?", "esx10 업링크 드롭 문제 있어?",
                  "esx10.rainbow.lab 물리 NIC 드롭 보여줘", "esx10 물리NIC드롭 있나요?", "esx10 vmnic2 rx 드롭 있어?",
                  "are there any physical nic drops on esx10?",
                  # the last hour, in each form taken
                  "최근 30분 esx10 NIC 패킷 드롭 있어?", "지난 1시간 esx10 NIC drop 있어?", "최근 60분 호스트 업링크 드롭 있어?",
                  "esx10 물리 NIC 드롭 최근 1분", "esx10 물리 NIC 드롭 지난 30분간", "esx10 물리 NIC 드롭 최근 한 시간 동안",
                  "esx10 NIC dropped packets in the last 30 minutes", "esx10 nic drops last 60 mins",
                  "esx10 물리 NIC 드롭 지난 한 시간", "esx10 physical nic drops last hour", "esx10 physical nic drops past hour",
                  "esx10 physical nic drops last 1 hour", "esx10 물리 NIC 드롭 방금", "esx10 물리 NIC 드롭 지금은 있어?",
                  "현재 esx10 물리 NIC 드롭", "esx10 physical nic drops right now", "esx10 physical nic drops now",
                  "esx10 physical nic drops last 1 hr",
                  # a noun with its particle is read by its stem (R786r3-4: no sentence turned on that branch)
                  "esx10 업링크에서 드롭 있어?", "esx10 물리 NIC 드롭이 있었어?"):
            with self.subTest(q=q):
                self.assertEqual(pnic_health.drop_window(q), "now")

    def test_a_longer_period_on_the_list_is_longer(self):
        for q, said, minutes in (("최근 2시간 esx10 업링크 drop 있어?", "최근 2시간", 120),
                                 ("esx10 물리 NIC 드롭 지난 24시간", "지난 24시간", 1440),
                                 ("최근 7일 esx10 vmnic dropped 있어?", "최근 7일", 10080),
                                 ("esx10 물리 NIC 드롭 지난 3일간", "지난 3일간", 4320),
                                 ("esx10 vmnic 드롭 최근 2주", "최근 2주", 20160),
                                 ("어제 esx10 물리 NIC 드롭 있어?", "어제", 1440), ("esx10 업링크 드롭 지난주", "지난주", 10080),
                                 ("esx10 물리 NIC 드롭 최근 일주일", "최근 일주일", 10080),
                                 ("esx08 uplink drops last 24 hours", "last 24 hours", 1440),
                                 ("esx08 uplink drops in the last 3 days", "in the last 3 days", 4320),
                                 ("esx08 uplink drops last 2 weeks", "last 2 weeks", 20160),
                                 ("esx08 physical nic drops yesterday", "yesterday", 1440),
                                 ("esx08 physical nic drops last week", "last week", 10080),
                                 ("esx08 physical nic drops past 24 hours", "past 24 hours", 1440),
                                 # a noun with its particle, read by its stem (R786r3-4)
                                 ("esx10 물리 NIC 드롭이 최근 7일 있었어?", "최근 7일", 10080),
                                 ("esx10 호스트의 물리 NIC 드롭 어제", "어제", 1440),
                                 # no particle of a point in time: a period, as the admin's list has it (R786r3-1)
                                 ("esx10 물리 NIC 드롭 지난 20일", "지난 20일", 28800),
                                 ("esx10 물리 NIC 드롭 지난 7일 동안에", "지난 7일 동안", 10080),
                                 ("esx10 물리 NIC 드롭 최근 20일에 있었어?", "최근 20일", 28800)):
            with self.subTest(q=q):
                self.assertEqual(pnic_health.drop_window(q), "longer")
                self.assertEqual(pnic_health.longer_period(q), said)
                self.assertEqual(pnic_health.asked_minutes(q), minutes)

    def test_a_time_off_the_list_is_neither(self):
        # R786r2-1: Operations read these into another span and called it "요청한 기간"; R786r2-2: the last hour answered
        # them with no word that it was not what was asked. Each is a word the lists do not have -- main's route.
        for q in ("esx10 물리 NIC 드롭 오늘 오전", "esx10 물리 NIC 드롭 오늘 오후", "esx10 물리 NIC 드롭 오늘 아침",
                  "esx10 물리 NIC 드롭 어제 야간", "esx10 physical nic drops yesterday afternoon",
                  "esx10 물리 NIC 드롭 지난주 업무 시간", "esx10 물리 NIC 드롭 어젯밤 2시~3시", "esx10 physical nic drops since yesterday",
                  "esx10 물리 NIC 드롭 1시간 넘게", "esx10 물리 NIC 드롭 한 시간 넘게", "esx10 물리 NIC 드롭 1시간 이상",
                  "esx10 물리 NIC 드롭 60분 넘게", "esx10 physical nic drops two hours", "esx10 physical nic drops for two days",
                  "esx10 physical nic drops for a week", "esx10 physical nic drops a day", "esx10 pnic drops couple hours",
                  "esx10 physical nic drops for an hour and a half", "esx10 pnic drops for a few hours",
                  "esx10 물리 NIC 드롭 지난 분기", "esx10 물리 NIC 드롭 올해", "esx10 물리 NIC 드롭 요즘",
                  "esx10 물리 NIC 드롭 최근에 있었어?", "esx10 물리 NIC 드롭 패치 이후", "esx10 물리 NIC 드롭 업그레이드 후",
                  "esx10 물리 NIC 드롭 출근 이후", "퇴근 후 esx10 물리 NIC 드롭 있었어?", "esx10 vmnic 드롭 장애 시간대",
                  "esx10 물리 NIC 드롭 지난번 장애 때",
                  # the first two rounds' (R786-1·2·5)
                  "esx10 물리 NIC 드롭 새벽", "esx10 pnic drops last night", "esx10 물리 NIC 드롭 48시간",
                  "esx10 업링크 드롭 반나절", "esx10 physical nic drops 2h", "esx10 물리 NIC 드롭 61분", "esx10 물리 NIC 드롭 하루",
                  "esx10 물리 NIC 드롭 두 시간 동안", "esx10 물리 NIC 드롭 1시간 반", "esx10 물리 NIC 드롭 1.5시간",
                  "esx10 물리 NIC 드롭 오전 9시부터 10시까지", "esx10 물리 NIC 드롭 2026-11-20", "esx10 물리 NIC 드롭 11/20",
                  "esx10 물리 NIC 드롭 11월 20일", "esx10 물리 NIC 드롭 20일에 있었어?", "esx10 물리 NIC 드롭 2h30m",
                  "esx10 물리 NIC 드롭 오늘", "esx10 물리 NIC 드롭 이틀간", "esx10 물리 NIC 드롭 사흘",
                  "esx10 물리 NIC 드롭 지난달", "esx10 물리 NIC 드롭 이번 주", "esx10 물리 NIC 드롭 3시간 전부터",
                  "esx10 NIC 드롭 10분 전에 있었어?", "esx10 물리 NIC 드롭 아까", "esx10 물리 NIC 드롭 몇 시간째"):
            with self.subTest(q=q):
                self.assertEqual(pnic_health.drop_window(q), "")

    def test_each_phrase_is_taken_within_its_bounds(self):
        # The numbers on the lists' edges (R786r2-8: each branch of the reading has a sentence that turns on it).
        for q, want in (("esx10 물리 NIC 드롭 최근 60분", "now"), ("esx10 물리 NIC 드롭 최근 61분", ""),
                        ("esx10 물리 NIC 드롭 최근 0분", ""), ("esx10 물리 NIC 드롭 최근 0일", ""),
                        ("esx10 물리 NIC 드롭 최근 1시간", "now"), ("esx10 물리 NIC 드롭 최근 2시간", "longer"),
                        ("esx10 물리 NIC 드롭 최근 1일", "longer"), ("esx10 물리 NIC 드롭 최근 1주", "longer"),
                        ("esx10 nic drops last 60 minutes", "now"), ("esx10 nic drops last 61 minutes", ""),
                        ("esx10 nic drops past 30 minutes", ""), ("esx10 nic drops past 1 hour", ""),
                        ("esx10 nic drops past 2 hours", ""), ("esx10 nic drops past 24 hours", "longer"),
                        ("esx10 nic drops past 7 days", ""), ("esx10 nic drops last 1 hours", "now"),
                        ("esx10 nic drops last 0 days", ""), ("esx10 nic drops last 1 day", "longer"),
                        ("esx10 물리 NIC 드롭 지난 주말", ""), ("esx10 물리 NIC 드롭 어젯밤", ""),
                        ("esx10 물리 NIC 드롭 최근 1주일", "")):
            with self.subTest(q=q):
                self.assertEqual(pnic_health.drop_window(q), want)

    def test_two_periods_or_a_period_beside_now_are_neither(self):
        for q in ("esx10 물리 NIC 드롭 어제 최근 7일", "esx10 물리 NIC 드롭 지금 최근 7일", "esx10 물리 NIC 드롭 지난주 어제"):
            with self.subTest(q=q):
                self.assertEqual(pnic_health.drop_window(q), "")
                self.assertEqual(pnic_health.asked_minutes(q), 0)
                self.assertEqual(pnic_health.longer_period(q), "")
        # two of the last hour's are still the last hour
        self.assertEqual(pnic_health.drop_window("지금 esx10 물리 NIC 드롭 최근 30분"), "now")

    def test_a_word_not_known_or_a_number_left_is_neither(self):
        # The walk over what is left: a number left, an English word, a Korean word not known -- each alone.
        for q in ("esx10 물리 NIC 드롭 5개", "esx10 physical nic drops rate", "esx10 물리 NIC 드롭 비교",
                  "esx10 physical nic drops yesterday vs today", "esx10 물리 NIC 드롭 어제 대비", "esx10 물리 NIC 드롭 어제랑 오늘 비교",
                  "esx10 물리 NIC 드롭 어제부터", "esx10 물리 NIC 드롭 최근 7일부터", "site-a-gw 업링크 드롭"):
            with self.subTest(q=q):
                self.assertEqual(pnic_health.drop_window(q), "")

    def test_a_trend_a_total_and_what_the_table_does_not_answer_are_neither(self):
        # R786-8: Operations' drop answer is one period's total, no trend.
        for q in ("호스트 NIC drop 추세 보여줘", "esx10 업링크 패킷 드롭 추이 보여줘", "esx10 nic dropped 늘고 있어?",
                  "esx10 vmnic 드롭 늘어나?", "esx10 NIC drops increasing?", "esx10 NIC 드롭 누적",
                  "esx10 NIC 드롭 원인", "esx10 NIC 드롭 로그 보여줘", "esx10 NIC 드롭 해결 방법", "물리 NIC rx dropped 카운터 의미"):
            with self.subTest(q=q):
                self.assertEqual(pnic_health.drop_window(q), "")

    def test_a_vm_and_no_host_side_are_neither(self):
        for q in ("sc-fill01 VM 에서 패킷드롭이 있는지 확인해 봐.", "sc-mig01 VM 업링크 드롭", "sc-fill01 VM NIC 드롭 있어?",
                  "sc-fill01 가상머신 NIC 드롭 최근 30분", "sc-fill01 VM vmxnet3 드롭",
                  "NIC 드롭 있어?", "sc-fill01 NIC 드롭 있어?", "sc-fill01 드롭 있어?", "패킷 드롭 있어?",
                  "엣지 노드 패킷 드롭 있어?", "T0 업링크 드롭 있어?"):
            with self.subTest(q=q):
                self.assertEqual(pnic_health.drop_window(q), "")

    def test_one_vmnic_over_a_longer_period_keeps_the_table(self):
        # Operations reads a host's drops summed over its NICs, never one vmnic's.
        for q in ("esx10 vmnic2 rx dropped 지난 7일", "esx10 vmnic1 드롭 최근 2시간"):
            with self.subTest(q=q):
                self.assertEqual(pnic_health.drop_window(q), "")

    def test_the_nics_one_by_one_over_a_longer_period_keep_the_table(self):
        # R786r3-2: "vmnic 별" over a week went to Operations' host sum, which answers no vmnic; the table does.
        for q in ("esx10 물리 NIC 드롭 최근 7일 vmnic 별", "esx10 물리 NIC 드롭 최근 7일 vmnic마다", "esx10 물리 NIC 드롭 최근 7일 NIC 별로",
                  "esx10 물리 NIC 드롭 최근 7일 업링크별", "esx10 각 vmnic 드롭 최근 7일", "esx10 physical nic drops last 7 days per nic",
                  "esx10 drops by uplink last 3 days"):
            with self.subTest(q=q):
                self.assertEqual(pnic_health.drop_window(q), "")
        # rx and tx apart Operations does read; the last hour one by one is the table's anyway
        self.assertEqual(pnic_health.drop_window("esx10 물리 NIC 드롭 최근 7일 수신 송신 별"), "longer")
        self.assertEqual(pnic_health.drop_window("esx10 호스트별 물리 NIC 드롭 최근 7일"), "longer")
        self.assertEqual(pnic_health.drop_window("esx10 물리 NIC 드롭 vmnic 별"), "now")

    def test_a_past_period_with_a_particle_of_time_is_a_date(self):
        # R786r3-1 (admin decision 2026-11-22): "지난 20일에 있었어?" is the 20th just past; read as twenty days it went to
        # Operations' twenty-day sum under "요청한 기간". Every unit takes the rule, and "" is main's route.
        for q in ("esx10 물리 NIC 드롭 지난 20일에 있었어?", "esx10 물리 NIC 드롭 지난 3일에 있었어?", "esx10 물리 NIC 드롭 지난 1일에 있었어?",
                  "esx10 물리 NIC 드롭 지난 20일에는", "esx10 물리 NIC 드롭 지난 20일에도 있었어?", "esx10 물리 NIC 드롭 지난 20일의",
                  "esx10 물리 NIC 드롭 지난 31일에", "esx10 물리 NIC 드롭 지난 20일 에 있었어?", "esx10 물리 NIC 드롭 지난 20일에서",
                  "esx10 물리 NIC 드롭 지난 3시간에", "esx10 물리 NIC 드롭 지난 2주에", "esx10 물리 NIC 드롭 지난 30분에",
                  "esx10 물리 NIC 드롭 지난 한 시간에", "지난 7일의 esx10 물리 NIC 드롭"):
            with self.subTest(q=q):
                self.assertEqual(pnic_health.drop_window(q), "")
                self.assertEqual(pnic_health.asked_minutes(q), 0)
                self.assertEqual(pnic_health.longer_period(q), "")
        # a word that starts like a particle is no particle
        self.assertEqual(pnic_health.drop_window("esx10 물리 NIC 드롭 에러 지난 7일 에러"), "longer")

    def test_hrs_is_the_last_hour_only(self):
        # R786r3-3: Operations does not read "hrs" and answered the chip "esx10 패킷 드롭 last 3 hrs" with its 24 hours.
        for q in ("esx10 physical nic drops last 3 hrs", "esx10 physical nic drops last 2 hr", "esx10 physical nic drops past 24 hrs",
                  "esx10 physical nic drops in the last 48 hrs"):
            with self.subTest(q=q):
                self.assertEqual(pnic_health.drop_window(q), "")
                self.assertEqual(pnic_health.longer_period(q), "")

    def test_the_words_it_takes_are_the_tables_own(self):
        # _DROP_THINGS is drop_window's own list so that _OWNED's period words stay out ("한", "주"; "두", "시간" in #787):
        # each of its words is still one the table is asked with.
        for word in ("nic", "nics", "pnic", "vmnic", "물리", "physical", "업링크", "uplinks", "랜카드", "닉", "네트워크", "어댑터",
                     "adapters", "호스트", "hosts", "esx", "esxi", "링크", "link", "패킷", "packets", "rx", "tx", "수신", "송신",
                     "이중화", "duplex", "down", "status", "health", "에러", "오류", "errors", "crc", "드롭", "드랍", "drops",
                     "dropped", "유실", "손실", "폐기", "discards", "카운터", "counters", "overruns", "통계", "stats", "건수", "값"):
            with self.subTest(word=word):
                self.assertTrue(re.fullmatch(pnic_health._DROP_THINGS, word, re.I))
                self.assertTrue(pnic_health.knows(word))
        for word in ("한", "주", "두", "시간", "누적", "지난", "this", "hours", "days"):
            with self.subTest(word=word):
                self.assertFalse(pnic_health._drop_words().fullmatch(word))

    def test_the_reading_does_not_use_the_period_patterns_groups(self):
        # R786r2-3: #787 renames _PERIOD's groups; this reading has its own pattern, and a _PERIOD without the numbered
        # groups leaves drop_window, asked_minutes and the short-period line as they are.
        fake = re.compile(r"(?<![a-z0-9.])(?P<n>\d+)\s*(?P<u>분|시간|일|주|개월|달|년)", re.I)
        with mock.patch.object(pnic_health, "_PERIOD", fake):
            self.assertEqual(pnic_health.drop_window("최근 7일 esx10 물리 NIC 드롭"), "longer")
            self.assertEqual(pnic_health.asked_minutes("최근 7일 esx10 물리 NIC 드롭"), 10080)
            self.assertEqual(pnic_health._shorter_period("최근 30분 NIC 드롭", 60), "30분")

    def test_a_trend_is_still_refused_by_the_table(self):
        # The trend words were named apart (_TREND_SAID) and still refuse the table, as before.
        for q in ("호스트 vmnic 드롭 추세 보여줘", "esx10 NIC 오류 추이", "vmnic error trend"):
            with self.subTest(q=q):
                self.assertFalse(pnic_health.asks(q))

    def test_a_longer_period_unanswered_here_offers_operations(self):
        # Without a host name the gateway keeps this table (Operations would only ask which host): the first chip is
        # the host with drops, asked of Operations for the period that was asked, in the sentence's own words.
        for q, chip in (("최근 7일 호스트 nic 드롭 있어?", "esx10 패킷 드롭 최근 7일"),
                        ("어제 호스트 vmnic 패킷 드롭 있어?", "esx10 패킷 드롭 어제"),
                        ("호스트 물리 NIC 드롭 지난 3일간", "esx10 패킷 드롭 지난 3일간")):
            with self.subTest(q=q):
                out = ask(demo_dryrun.build(cap=2800), q)
                self.assertEqual((out.get("next") or [])[:1], [chip])
        out = ask(demo_dryrun.build(cap=2800), "최근 7일 호스트 nic 드롭 있어?")
        self.assertTrue(str(out.get("headline") or "").startswith("물은 기간(7일)의 값은 vCenter 실시간 통계에 없음"), out)
        # 40 days at most: Operations sums the first 1000 hours of a longer one
        self.assertEqual((ask(demo_dryrun.build(cap=2800), "호스트 물리 NIC 드롭 최근 40일").get("next") or [])[:1],
                         ["esx10 패킷 드롭 최근 40일"])
        self.assertNotIn("패킷 드롭", " ".join(ask(demo_dryrun.build(cap=2800), "호스트 물리 NIC 드롭 최근 41일").get("next") or []))
        # no period asked, or one off the list: no chip -- a length read here passed misreadings on as questions
        # ("20일에" -- a date -- became "최근 20일", "2h30m" became "최근 2시간", R786r2-5)
        for q in ("호스트 NIC 드롭 있어?", "호스트 업링크 드롭 반나절", "호스트 물리 NIC 드롭 11월 20일", "호스트 물리 NIC 드롭 48시간",
                  "호스트 물리 NIC 드롭 20일에 있었어?", "호스트 물리 NIC 드롭 2h30m", "호스트 물리 NIC 드롭 오늘 오전",
                  # R786r3-1·2·3: a date, the NICs one by one, a length Operations does not read
                  "호스트 물리 NIC 드롭 지난 20일에 있었어?", "호스트 물리 NIC 드롭 최근 7일 vmnic 별",
                  "host physical nic drops last 3 hrs", "host physical nic drops past 24 hrs"):
            with self.subTest(q=q):
                out = ask(demo_dryrun.build(cap=2800), q)
                self.assertNotIn("패킷 드롭", " ".join(out.get("next") or []))

    def test_the_operations_chip_is_for_drops_asked(self):
        # R786-9: an error, a CRC count or a link asked over a week is not a drop count; the chips stay as before.
        for q in ("호스트 NIC 에러 최근 7일", "호스트 물리 NIC crc 에러 지난 2시간", "호스트 vmnic 링크 상태 최근 7일"):
            with self.subTest(q=q):
                out = ask(demo_dryrun.build(cap=2800), q)
                self.assertNotIn("패킷 드롭", " ".join(out.get("next") or []))

    def test_a_period_shorter_than_the_samples_is_said(self):
        # R786-6: "최근 30분" is answered with the hour's sum, and the first line says that, not the half hour's.
        for q in ("esx10 NIC 드롭 지난 30분", "esx10 nic drops in the last 30 minutes"):
            with self.subTest(q=q):
                out = ask(demo_dryrun.build(cap=2800), q)
                self.assertTrue(str(out.get("headline") or "").startswith("물은 30분만의 값은 따로 없음 — "), out.get("headline"))
                self.assertIn("최근 60분 합계", str(out.get("headline")))
        out = ask(demo_dryrun.build(cap=2800), "esx10 NIC 드롭 지난 60분")
        self.assertNotIn("물은", str(out.get("headline")))


if __name__ == "__main__":
    unittest.main()
