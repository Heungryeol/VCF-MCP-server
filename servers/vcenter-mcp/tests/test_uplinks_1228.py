"""Which switch each host NIC is cabled to, with the NICs of 158 (2026-12-28, sweep questions 51, 417, 418).

34 NICs on four hosts, 18 without a neighbour. The answer has to keep the host, the vmnic, the switch and the port under
the caps, put the NICs without a neighbour behind, and never call a host that was not read "no neighbour".
"""
from __future__ import annotations

import asyncio
import re
import types
import unittest

import demo_dryrun
from vcenter_mcp import uplinks, vim_client
from vcenter_mcp.tools import slim_result, wire_len

NS = types.SimpleNamespace
ASKED = "호스트들이 어느 상단 스위치에 연결되어 있어?"
NICS = [(host, f"vmnic{n}") for host in (8, 9, 10, 11) for n in range(8)] + [(8, "vusb0"), (10, "vusb0")]
LLDP = {"vmnic2": ("corelab-mainsw.corelab.local", "DCS-7050TX-64"), "vmnic6": ("corelab-dc1", "DCS-7050SX2-72Q"),
        "vmnic7": ("corelab-dc2", "DCS-7050SX2-72Q")}


def raw(unread=()):
    rows = []
    for host, nic in NICS:
        hint = None
        if host in unread:
            pass
        elif nic in LLDP:
            switch, model = LLDP[nic]
            said = {"System Name": switch, "Port Description": "" if nic == "vmnic2" else f"##Lenovo-esx{host} LACP-Port-1",
                    "System Description": f"Arista Networks EOS version 4.22.7M running on an Arista Networks {model}"}
            hint = NS(device=nic, connectedSwitchPort=None, lldpInfo=NS(
                chassisId="x", portId=f"Ethernet{host}", parameter=[NS(key=k, value=v) for k, v in said.items()]))
        elif nic == "vmnic3":
            hint = NS(device=nic, lldpInfo=None, connectedSwitchPort=NS(
                devId="console-sw", portId=f"GigabitEthernet0/{host + 17}", hardwarePlatform="cisco WS-C3560X-48",
                softwareVersion="unknown"))
        rows.append({"host": f"esx{host:02d}.rainbow.lab", "pnic": NS(device=nic, linkSpeed=NS(speedMb=10000)), "hint": hint,
                     "unread": host in unread})
    return rows


def service(cap=1500, unread=()):
    svc = demo_dryrun.build(cap=cap)

    async def hints():
        return raw(unread)
    svc.vim.collect_network_hints = hints
    return svc


def ask(svc, q, **more):
    return slim_result(asyncio.run(svc.query(request=q, limit=15, **more)))


def rows(out):
    head, _, *body = out["data"]["table"].split("\n")
    names = [c.strip() for c in head.strip("|").split("|")]
    return [dict(zip(names, (c.strip() for c in line.strip("|").split("|")))) for line in body]


class TestTheColumns(unittest.TestCase):

    def test_who_is_cabled_where_stays_under_the_caps(self):
        for cap in (1500, 2000, 2800):
            for q in (ASKED, "호스트 업링크 보여줘", "vmnic0 이 어느 스위치에 연결돼 있어?", "esx09 업링크가 어느 스위치 포트에 꽂혀 있어?"):
                with self.subTest(cap=cap, q=q):
                    out = ask(service(cap), q)
                    self.assertLessEqual(set(uplinks.FIRST), set(rows(out)[0]))
                    self.assertGreaterEqual(len(rows(out)), 5)
                    self.assertLessEqual(wire_len(out), cap)

    def test_a_cap_with_no_room_for_four_columns_says_both_in_two(self):
        out = ask(service(1000), ASKED)
        self.assertEqual(rows(out)[0], {"host·vmnic": "esx08.rainbow.lab vmnic2",
                                        "switch·port": "corelab-mainsw.corelab.local · Ethernet8"})
        self.assertLessEqual(wire_len(out), 1000)
        self.assertEqual(rows(ask(service(1000), "물리 NIC 속도 보여줘"))[0]["switch·port"].split(" · ")[-1], "10 Gb")

    def test_the_count_shown_is_of_the_rows_that_are_left(self):
        out = ask(service(1500), "업링크 20개 보여줘", top=20)
        self.assertLess(len(rows(out)), 20)
        self.assertEqual(out["showing"], f"{len(rows(out))} of 34")
        self.assertEqual(ask(service(2800), "업링크 5개 보여줘", top=5)["showing"], "5 of 34")

    def test_what_the_sentence_names_beside_them_stays_too(self):
        for q, column in (("물리 NIC 속도 보여줘", "link"), ("스위치 모델 알려줘", "switch_model"),
                          ("호스트 업링크 스위치 모델이랑 OS 버전", "switch_os"), ("업링크 포트 설명 보여줘", "port_label")):
            with self.subTest(q):
                self.assertIn(column, rows(ask(service(1500), q))[0])


class TestTheOrder(unittest.TestCase):

    def test_the_cabled_ones_come_first_and_the_others_say_what_they_are(self):
        svc = service()
        out, seen = ask(svc, ASKED), []
        self.assertIn("이웃 정보 없는 포트 18개.", out["headline"])
        while True:
            seen += rows(out)
            if "나머지 보여줘" not in " ".join(out.get("next") or []) and "나머지" not in str(out.get("note")):
                break
            out = ask(svc, "나머지 보여줘")
        # Every NIC once over the pages, whatever the pages hold.
        self.assertEqual(sorted((r["host"], r["vmnic"]) for r in seen),
                         sorted((f"esx{h:02d}.rainbow.lab", n) for h, n in NICS))
        self.assertTrue(all("이웃 정보 없음" not in r["switch"] for r in seen[:16]))
        self.assertEqual({r["switch"] for r in seen[16:]}, {uplinks.NONE_HEARD})

    def test_the_vmnic_asked_for_is_first_and_answered_in_the_first_line(self):
        out = ask(service(), "vmnic0 이 어느 스위치에 연결돼 있어?")
        self.assertEqual([r["vmnic"] for r in rows(out)[:4]], ["vmnic0"] * 4)
        self.assertIn("vmnic0 은(는) 호스트 4대 모두 이웃 정보(LLDP/CDP)가 없어", out["headline"])
        out = ask(service(2000), "vmnic2 가 어느 스위치에 연결돼 있어?")
        self.assertEqual([r["vmnic"] for r in rows(out)[:4]], ["vmnic2"] * 4)
        self.assertNotIn("은(는)", out["headline"])

    def test_a_sentence_with_a_word_more_keeps_the_order_of_the_hosts(self):
        for q in ("이웃 정보 없는 포트 보여줘", "vmnic0 말고 업링크 보여줘", "LLDP 이웃 없는 업링크", "업링크 끊긴 포트", "esx08 제외한 업링크",
                  "업링크 속도 순으로 정렬", "업링크 하나 죽으면 어떤 영향이야", "uplinks without neighbour", "vmnic0 안 꽂힌 호스트",
                  "vmnic0 이 스위치에 연결되면 어떻게 돼?", "어제 업링크 스위치"):
            with self.subTest(q):
                self.assertFalse(uplinks.plain(q))
                self.assertEqual(uplinks.in_order(raw(), q), raw())
        for q in (ASKED, "호스트 업링크 보여줘", "vmnic0 이 어느 스위치에 연결돼 있어?", "esx09 업링크가 어느 스위치 포트에 꽂혀 있어?",
                  "vmnic0 링크가 어느 스위치에 연결돼 있어?", "show host uplinks", "which switch is vmnic2 connected to",
                  "호스트별 상단스위치 포트 알려주세요", "업링크 목록"):
            with self.subTest(q):
                self.assertTrue(uplinks.plain(q))


class TestNotRead(unittest.TestCase):

    def test_a_host_that_did_not_answer_is_not_without_neighbours(self):
        out = ask(service(2800, unread=(8,)), ASKED)
        self.assertIn("이웃 정보 없는 포트 13개. 이웃 정보를 읽지 못한 포트 9개.", out["headline"])
        out = ask(service(2800, unread=(8,)), "esx08 업링크 보여줘")
        self.assertIn("LLDP/CDP 이웃 정보를 읽지 못했습니다", out["headline"])
        self.assertEqual({r["switch"] for r in rows(out)}, {uplinks.NOT_READ})
        out = ask(service(2800, unread=(8,)), "vmnic0 이 어느 스위치에 연결돼 있어?")
        self.assertNotIn("은(는)", out["headline"])

    def test_the_read_says_that_it_failed(self):
        class Net:
            def QueryNetworkHint(self):
                raise RuntimeError("no answer")
        host = NS(name="esx08", config=NS(network=NS(pnic=[NS(device="vmnic0", linkSpeed=None)])),
                  configManager=NS(networkSystem=Net()))
        view = NS(view=[host], Destroy=lambda: None)
        si = NS(RetrieveContent=lambda: NS(rootFolder=None, viewManager=NS(CreateContainerView=lambda *a: view)))
        was, vim_client.vim = vim_client.vim, NS(HostSystem="HostSystem")
        try:
            got = vim_client.VimClient._network_hints_blocking(None, si)
        finally:
            vim_client.vim = was
        self.assertTrue(got[0]["unread"])
        self.assertTrue(uplinks.unread(vim_client._uplink_rows(got)[0]))


if __name__ == "__main__":
    unittest.main()
