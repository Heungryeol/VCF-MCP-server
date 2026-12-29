"""A short question right after an answer about one VM goes on with that VM (admin, 12-23).

After "bvx-mcp VM 상태", "IP 주소는?" and "툴즈 상태는?" were no_match, and "IP 는?", "네트워크는?" and "스냅샷은?" the list
of every VM. The sentences are an allow-list of whole ones (vm_detail.short_ask); anything more in the sentence keeps the
answer it had. Only with the gateway's context box, which says what the user saw last (ContextBox.last_vm): `talk` plays the
gateway's part here, and its own side is asked in gateway/tests/test_legacy_targets.py.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vm_short_ask
"""
from __future__ import annotations

import asyncio
import copy
import time
import unittest
from unittest import mock

import test_name_fill_1176 as fill
from test_name_fill_1176 import PAGE, STATE, VM, demo_dryrun
from vcenter_mcp import tools
from vcenter_mcp.tools import slim_result, wire_len
from vcenter_mcp.turn_memory import CONTEXT_BOX, SHADOW_GROUPS, ContextBox
from vcenter_mcp.vm_detail import SHORT_ASKS, _scalar_rows, attribute_line, counts_by_value, extract, follows_page, short_ask

SNAPSHOT, POWER, DRAWN = f"{VM} 스냅샷 있어?", f"{VM} VM 전원 상태", f"{VM} VM 토폴로지 보여줘"
FIRST = (STATE, PAGE, SNAPSHOT, POWER, DRAWN)
WHOLE = ("스냅샷 보여줘", "스냅샷 있어?", "스냅샷은 몇 개야?", "IP 목록", "IP 목록은?", "IP 알려줘", "VM 별 IP", "VM별 IP는?", "스냅샷 있는 VM",
         "스냅샷 있는 VM은?", "호스트는 몇 대야?", "데이터스토어 용량은?", "네트워크 목록 보여줘", "전체 VM IP는?", "다른 VM은?",
         "bvx-testvm02 IP는?", "esx09 메모리는?", "호스트 IP는?", "vCenter IP는?", "NSX 네트워크는?", "CPU 사용률은?", "메모리 사용률은?",
         "IP랑 OS는?", "IP 바꾸는 방법은?", "스냅샷은 어떻게 삭제해?", "스냅샷 말고 IP는?", "스냅샷은 없지?", "어제 스냅샷은?", "NIC 상태는?", "IP?", "는?", "")


def talk(*questions, read=tuple(SHADOW_GROUPS), box=True, cap=2800, patch=None):
    """The last answer of one conversation. A question is a sentence or (sentence, name); every answer reaches the user."""
    async def run():
        svc = demo_dryrun.build(cap)
        if patch:
            real = svc.vim.collect_vm_detail

            async def patched(name):
                detail = await real(name)
                patch(detail)
                return detail
            svc.vim.collect_vm_detail = patched
        seed, last, out = {}, None, None
        for q in questions:
            sentence, name = q if isinstance(q, tuple) else (q, "")
            held = ContextBox(seed, read=read) if box else None
            if held is not None:
                held.last_vm = last
            token = CONTEXT_BOX.set(held)
            try:
                out = await svc.query(request=sentence, name=name, limit=15)
            finally:
                CONTEXT_BOX.reset(token)
            if held is not None:
                seed = {**seed, **{t: {"ts": time.time(), "slot": s} for t, s in held.out.items()}}
                if held.one_vm is not None:
                    last = held.one_vm if held.one_vm[1] and not out.get("error") else None
        return out
    with mock.patch.object(demo_dryrun, "SPEC", fill.real_like_spec()):
        return asyncio.run(run())


class TestTheSentences(unittest.TestCase):
    def test_only_an_attribute_and_its_ending(self):
        for attribute, asked in {"ip": ("IP는?", "IP 는?", "IP 주소는?", "IP는 뭐야?", "ip도 알려줘", "아이피는?"), "network": ("네트워크는?",),
                                 "nic": ("NIC는?", "네트워크 어댑터는?"), "tools": ("툴즈 상태는?", "Tools는?", "VMware Tools 버전은?"),
                                 "os": ("OS는?", "게스트 OS도 알려주세요"), "memory": ("메모리는?",), "cpu": ("CPU 수는?",),
                                 "datastore": ("데이터스토어는?",), "host": ("호스트는?",), "hardware": ("하드웨어 버전은?",),
                                 "snapshot": ("스냅샷은?",), "topology": ("토폴로지는?",)}.items():
            self.assertIn(attribute, SHORT_ASKS)
            for q in asked:
                self.assertEqual(short_ask(q), attribute, q)
        for q in WHOLE:
            self.assertEqual(short_ask(q), "", q)

    def test_counted_by_a_value(self):
        for q in ("하드웨어 버전별 VM 수", "하드웨어 버전별로 보여줘", "tools 버전별 VM 수", "VM 별 IP", "OS별로 보여줘", "호스트별 메모리", "데이터스토어별 용량",
                  "디스크 용량별로 VM 보여줘", "네트워크별 VM 수", "디스크 크기별 VM", "VM 개수"):
            self.assertTrue(counts_by_value(q) and not follows_page(q), q)
        for q in ("개별 디스크 타입은?", "특별한 디스크 타입은?", "하드웨어 버전은?", "디스크별 용량은?", "네트워크 어댑터별 IP", "NIC별 MAC 주소", "VM 디스크별 용량", "전원 상태별로 보여줘", "리소스 풀별 메모리",
                  "이 VM 디스크별 용량", "디스크별 데이터스토어", "CPU별 코어 수"):
            self.assertFalse(counts_by_value(q), q)


class TestTheVmGoesOn(unittest.TestCase):
    def test_after_each_answer_about_one_vm(self):
        for first in FIRST:
            for q, holds in (("IP는?", "10.0.0.5"), ("IP 주소는?", "10.0.0.5"), ("네트워크는?", "pg-vlan-101"), ("NIC는?", "vmxnet3"),
                             ("툴즈 상태는?", "실행 중"), ("OS는?", "Ubuntu"), ("CPU는?", "vCPU"), ("데이터스토어는?", "rainbow-sr01-ds-01"),
                             ("호스트는?", "esx09"), ("스냅샷은?", "스냅샷이 없습니다"), ("토폴로지는?", "토폴로지"), ("디스크는?", "디스크 1개"),
                             ("전원은?", "POWERED_ON")):
                out = talk(first, q)
                self.assertIsNone(out.get("error"), (first, q))
                self.assertEqual(out.get("resolved_name"), VM, (first, q))
                self.assertIn(holds, str(out.get("headline")) + str(out.get("data")), (first, q))
                self.assertIn(VM, out.get("assumed", ""), (first, q))        # said, so another VM can be named

    def test_one_after_another(self):
        self.assertEqual(talk(STATE, "IP는?", "스냅샷은?", "호스트는?", "OS도 알려줘").get("resolved_name"), VM)

    def test_by_the_parts_of_the_vm(self):
        # T1 of the second QA: every "별" was read as all of the VMs, and "디스크별 용량" after a VM lost it, in a box or not.
        for how in ({}, {"box": False}):
            for first in (STATE, PAGE):
                for q in ("디스크별 용량은?", "디스크별 용량 알려줘", "디스크별로 보여줘", "디스크별 크기", "하드디스크별 용량", "디스크별 컨트롤러는?", "이 VM 디스크별 용량",
                          "개별 디스크 타입은?", "전원 상태별로 보여줘") + (("네트워크 어댑터별 IP",) if first == PAGE else ()):
                    out = talk(first, q, **how)
                    self.assertEqual((out.get("error"), out.get("resolved_name")), (None, VM), (how, first, q))

    def test_the_name_the_model_put_in(self):
        self.assertEqual(talk(STATE, ("IP 주소는?", VM)).get("resolved_name"), VM)
        self.assertNotEqual(talk(STATE, ("IP 주소는?", "bvx-testvm02")).get("resolved_name"), VM)

    def test_a_snapshot_answer_is_what_this_vm_means(self):
        self.assertEqual(talk("bvx-testvm02 VM 상태", SNAPSHOT, "이 VM NIC 상태").get("resolved_name"), VM)
        rest = talk("VM 목록 보여줘", SNAPSHOT, "VM 나머지 보여줘")          # and the list before it still goes on
        self.assertIn("16~30", rest["headline"])


class TestWhatKeepsItsAnswer(unittest.TestCase):
    def same_as_first(self, before, q):
        out, alone = talk(*before, q), talk(q)
        self.assertEqual([out.get(k) for k in ("error", "resolved_name", "headline", "data")],
                         [alone.get(k) for k in ("error", "resolved_name", "headline", "data")], (before, q))

    def test_the_last_answer_was_not_one_vm(self):
        for before in ((), ("VM 목록 보여줘",), (f"{VM}, bvx-testvm02 VM 상태 알려줘",), ("esx10 호스트 정보 알려줘",),
                       ("rainbow-sr01-ds-01 을 쓰는 VM",), (STATE, "호스트 목록 보여줘"), (STATE, "esx99 상태 보여줘")):
            for q in ("IP는?", "스냅샷은?", "호스트는?"):
                self.same_as_first(before, q)

    def test_a_question_about_all_of_them(self):
        for first in FIRST:
            for q in ("디스크 용량별로 VM 보여줘", "VM 별 IP", "tools 버전별 VM 수", "스냅샷 보여줘", "IP 목록", "스냅샷 있는 VM", "하드웨어 버전별 VM 수", "하드웨어 버전별로 보여줘", "물리 NIC 링크 상태 보여줘"):
                self.same_as_first((first,), q)

    def test_a_hosts_sockets_are_not_the_vms(self):
        for first in (STATE, SNAPSHOT):
            self.assertIsNone(talk(first, "물리 CPU 소켓 수").get("resolved_name"), first)

    def test_the_gateways_look_up_in_between_is_no_turn(self):
        out = talk(STATE, f"{tools.vmtopology.PROBE_MARK} bvx-testvm02 토폴로지", "IP는?")
        self.assertEqual(out.get("resolved_name"), VM)

    def test_with_no_context_it_is_as_it_was(self):
        # CLAUDE.md, the ledger's context, condition 2: a server of its own, the follow off, and the follow only watched.
        for how in ({"box": False}, {"read": ()}, {"read": ("doc", "rest")}):
            for q in ("IP는?", "스냅샷은?"):
                out = talk(STATE, q, **how)
                self.assertEqual((out.get("resolved_name"), out["headline"]), (None, talk(q)["headline"]), (how, q))
            self.assertEqual(talk(SNAPSHOT, "이 VM NIC 상태", **how).get("error"), "no_previous_object", how)


class TestTheFirstLineSaysWhatWasAsked(unittest.TestCase):
    """S2 of the first QA: "IP는?" of a VM with no IP was answered with a page that had no word on the IP."""

    ASKED = {"IP는?": "IP: 10.0.0.5 (게스트 보고)", "네트워크는?": "네트워크: pg-vlan-101", "NIC는?": "NIC: 1개 (Network adapter 1 vmxnet3 · pg-vlan-101 · 연결됨)",
             "툴즈 상태는?": "VMware Tools: 실행 중 · 최신", "OS는?": "게스트 OS: Ubuntu Linux (64-bit)", "CPU는?": "vCPU: 4", "메모리는?": "메모리: 8 GiB",
             "데이터스토어는?": "데이터스토어: rainbow-sr01-ds-01", "호스트는?": "호스트: esx09.rainbow.lab", "하드웨어 버전은?": "하드웨어 버전: vmx-21"}

    def test_the_value(self):
        page = talk(PAGE)
        for q, line in self.ASKED.items():
            out = talk(STATE, q)
            self.assertTrue(out["headline"].startswith(f"{VM} {line}"), (q, out["headline"]))
            self.assertTrue(out["headline"].endswith(page["headline"]), q)            # power, host and OS stay when their rows fold
            self.assertEqual(out["data"], page["data"], q)

    def test_none_is_said_to_be_none(self):
        def nothing(d):
            d.update(ip="", tools_running="guestToolsNotRunning", tools_version_status="guestToolsNotInstalled", tools_version="", guest_running="",
                     guest_configured="", nics=[], disks=[], host="", vcpu=None, memory_MB=None, hardware_version="", firmware="")
        for q, line in {"IP는?": "IP: vCenter 가 받은 IP 없음(VMware Tools 미설치)", "네트워크는?": "네트워크: 없음(NIC 0개)", "NIC는?": "NIC: 없음(0개)",
                        "툴즈 상태는?": "VMware Tools: 실행 안 함 · 미설치", "데이터스토어는?": "데이터스토어: 없음(디스크 0개)",
                        **{q: f"{label}: vCenter 가 준 값 없음" for q, label in (("OS는?", "게스트 OS"), ("CPU는?", "vCPU"), ("메모리는?", "메모리"),
                                                                       ("호스트는?", "호스트"), ("하드웨어 버전은?", "하드웨어 버전"))}}.items():
            self.assertTrue(talk(STATE, q, patch=nothing)["headline"].startswith(f"{VM} {line}. "), q)

    def test_a_configuration_that_was_not_given_is_not_a_vm_without_devices(self):
        # T2 of the second QA: with no privilege on the VM (or the VM inaccessible) config.hardware is unset.
        vm = next(v for v in demo_dryrun.VMS if v["name"] == VM)
        props = demo_dryrun.vm_detail_props(vm)
        unread = extract({k: v for k, v in props.items() if not k.startswith("config")})
        for attribute, label in (("nic", "NIC"), ("network", "네트워크"), ("datastore", "데이터스토어"), ("cpu", "vCPU")):
            self.assertEqual(attribute_line(unread, attribute), f"{VM} {label}: vCenter 가 준 값 없음")
        rows = dict(_scalar_rows(unread, False, True))
        self.assertEqual((rows["디스크·NIC"], rows["스냅샷"]), ("— (vCenter 가 구성 정보를 주지 않음)", "—"))
        hardware = copy.copy(props["config.hardware"])
        hardware.device = []
        empty = extract({**props, "config.hardware": hardware})
        self.assertEqual([attribute_line(empty, a) for a in ("nic", "network", "datastore")],
                         [f"{VM} NIC: 없음(0개)", f"{VM} 네트워크: 없음(NIC 0개)", f"{VM} 데이터스토어: 없음(디스크 0개)"])
        rows = dict(_scalar_rows(empty, False, True))
        self.assertEqual((rows.get("디스크·NIC"), rows["스냅샷"]), (None, "0개"))

    def test_a_link_local_address_alone(self):
        vm = next(v for v in demo_dryrun.VMS if v["name"] == VM)
        props = demo_dryrun.vm_detail_props(vm)
        guest = [copy.copy(g) for g in props["guest.net"]]
        for g in guest:
            g.ipAddress = ["fe80::1"]
        detail = extract({**props, "guest.net": guest, "guest.ipAddress": None})
        self.assertEqual(attribute_line(detail, "ip"), f"{VM} IP: vCenter 가 받은 IP 없음(링크 로컬(fe80) 주소만 보고)")
        self.assertEqual(attribute_line({**detail, "nics": [{"label": "a", "network": ""}]}, "network"), f"{VM} 네트워크: vCenter 가 준 값 없음")

    def test_why_there_is_no_ip(self):
        base = {"name": "a", "power": "poweredOn", "disks": [], "nics": [], "snapshots": 0, "ip": "", "tools_running": "", "tools_version_status": "",
                "tools_version": ""}
        for more, why in (({"power": "poweredOff", "tools_running": "guestToolsNotRunning"}, "VM 꺼짐"), ({"tools_running": "guestToolsNotRunning"}, "VMware Tools 실행 안 함"),
                          ({"tools_running": "guestToolsRunning"}, "게스트가 보고하지 않음"), ({}, "VMware Tools 상태 미확인")):
            self.assertEqual(attribute_line({**base, **more}, "ip"), f"a IP: vCenter 가 받은 IP 없음({why})")
        many = {**base, "nics": [{"ips": [f"10.0.0.{i}"]} for i in range(5)]}
        self.assertEqual(attribute_line(many, "ip"), "a IP: 10.0.0.0, 10.0.0.1, 10.0.0.2 외 2개 (게스트 보고)")

    def test_the_snapshots_have_the_vms_name(self):
        self.assertTrue(talk(STATE, "스냅샷은?")["headline"].startswith(VM))
        name = next(r for r in talk("스냅샷 있는 VM")["data"]["table"].splitlines()[2:]).split("|")[1].strip()
        out = talk((f"{name} VM 정보", name), "스냅샷은?")
        self.assertRegex(out["headline"], "^" + tools.re.escape(name) + r" 스냅샷: \d+개\.")
        self.assertIn(name, out["assumed"])

    def test_the_page_itself_is_as_it_was(self):
        self.assertTrue(talk(PAGE)["headline"].startswith(f"{VM}: 켜짐"))
        self.assertTrue(talk(STATE, PAGE)["headline"].startswith(f"{VM}: 켜짐"))

    def test_the_cap_holds(self):
        def many(disks, nics):
            def grow(d):
                d["disks"] = [dict(d["disks"][0], label=f"Hard disk {i}", datastore=f"ks-prod-vsan-datastore-{i:02d}") for i in range(disks)]
                d["nics"] = [dict(d["nics"][0], label=f"Network adapter {i}", network=f"ks-prod-pg-vlan-{i:03d}", ips=[f"10.0.{i}.5"]) for i in range(nics)]
            return grow
        for cap in (1000, 1500, 2000):
            for disks, nics in ((4, 2), (8, 2), (12, 3), (30, 4)):
                for q in (*self.ASKED, "스냅샷은?", "토폴로지는?"):
                    out = slim_result(talk(STATE, q, cap=cap, patch=many(disks, nics)))
                    self.assertLessEqual(wire_len(out), cap, (cap, disks, nics, q))
                    self.assertIn("assumed", out, (cap, disks, nics, q))


class TestTheNameBesideIt(unittest.TestCase):
    """158, 12-28: "IP는?" after bvx-mcp's page came with the name put in ("bvx-mcp IP", name=bvx-mcp), and "찾을 수 없습니다" was
    said of a VM that is there. The search knows none of these words."""

    ASKED = {"IP": "IP: 10.0.0.5", "IP는?": "IP: 10.0.0.5", "IP 주소": "IP: 10.0.0.5", "의 IP": "IP: 10.0.0.5", "아이피": "IP: 10.0.0.5", "IP 뭐야": "IP: 10.0.0.5",
             "OS": "게스트 OS: Ubuntu", "의 OS는?": "게스트 OS: Ubuntu", "MAC": "MAC: 00:50:56", "MAC 주소": "MAC: 00:50:56", "vCPU 수": "vCPU: 4",
             "툴즈 상태": "VMware Tools: 실행 중", "": "켜짐", "IP랑 OS": "켜짐"}
    NOT = ("IP 바꿔줘", "IP 충돌", "이벤트", "백업", "말고 IP", "IP 없어?", "IP 이력", "bvx-testvm02 IP", "esx99 IP",
           "off", "off please", "IP down", "on", "down", "Off.", "power up", "IP off?")

    def test_the_page_with_what_was_asked_first(self):
        for rest, line in self.ASKED.items():
            whole = f"{VM}{rest}" if rest.startswith("의") else f"{VM} {rest}".strip()
            for q in (whole, (whole, VM), (whole, VM.upper())) + (((rest, VM),) if rest else ()):
                out = talk(q)
                self.assertEqual((out.get("error"), out.get("resolved_name")), (None, VM), q)
                self.assertTrue(out["headline"].startswith(f"{VM}{':' if line == '켜짐' else ''} {line}"), (q, out["headline"]))
        self.assertEqual(talk(f"{VM} IP", "이 VM NIC 상태").get("resolved_name"), VM)

    def test_another_word_keeps_its_answer(self):
        for rest in self.NOT:
            for q in (f"{VM} {rest}", (f"{VM} {rest}", VM)):
                with mock.patch.object(tools.ToolService, "_page_of_the_named", return_value=None):
                    before = talk(q)
                self.assertEqual([talk(q).get(k) for k in ("error", "headline", "detail")], [before.get(k) for k in ("error", "headline", "detail")], q)

    def test_a_host_of_the_same_name_keeps_its_answer(self):
        # A VM and a host both called esx08: which of them "esx08 OS" is about is not said, so the VM's page is not given.
        host = demo_dryrun.HOSTS[0]["name"]

        def ask(sentence, name, alone):
            svc = demo_dryrun.build(2800)
            real = svc._vm_names

            async def names():
                return [*(await real() or []), host]
            svc._vm_names, svc._vm_detail = names, mock.AsyncMock(return_value={"ok": True, "headline": "VM page"})
            if alone:
                svc._is_a_host = mock.AsyncMock(return_value=False)
            return asyncio.run(svc._page_of_the_named(sentence, name)), svc._vm_detail.await_count
        for q in ((f"{host} OS", ""), (host, host)):
            self.assertEqual(ask(*q, alone=False), (None, 0), q)
            page, read = ask(*q, alone=True)
            self.assertEqual((page or {}).get("headline"), "VM page", q)
            self.assertEqual(read, 1, q)

    def test_no_vm_of_that_name(self):
        for who in ("bvx-testvm0", "rainbow-sr01-ds-01", "esx08", "esx99"):
            for q in (f"{who} OS", (f"{who} OS", who), who):
                self.assertTrue(talk(q).get("error"), q)
        self.assertIn("vmk0", talk("esx08 IP")["headline"])

    def test_the_servers_own_page_says_whose_it_is(self):
        # "vCenter 서비스 상태 보여줘" was answered with vcenter_server_info as if it were the services' state (158, 12-28).
        info = asyncio.run(demo_dryrun.build(1500).server_info())
        self.assertEqual(next(iter(info)), "note")
        self.assertIn("vCenter 서비스 상태가 아닙니다", info["note"])


if __name__ == "__main__":
    unittest.main()
