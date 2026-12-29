"""Whose address is it, and since when is it up (admin, 159 2026-12-24): "192.168.201.8 업타임" gave every host's uptime, "192.168.201.59 는
어떤 VM이야?" all 129 VMs. The hosts' vmks and the VMs' guest addresses are both looked at (ip_owner.py)."""
import asyncio
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import demo_dryrun
from test_this_host_1223 import WAYS, talk
from vcenter_mcp import ip_owner as O
from vcenter_mcp.tools import slim_result, wire_len

A = "192.168.201.8"
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)

# The whole sentences that ask it (docs/KOREAN-PHRASING-CHECKLIST.md: spacing, particles, endings, synonyms, English, tails).
ASKED = (
    "VM IP {A} 찾아줘", "{A} 는 어느 호스트에 있어?", "지금 {A} 업타임",
    "{A} 장비 업타임", "{A} IP 를 사용하는 호스트는?", "{A} 인 VM 이름이 뭐야?", "{A} 은 어떤 VM 이고 업타임은?",
    "{A} 업타임", "{A} 호스트 업타임", "{A} 업타임 알려줘", "{A} 얼마나 켜져 있었어", "{A} 얼마나 켜져 있어?", "{A} 가동 시간", "{A} 가동시간 얼마나 돼?", "{A} 언제 부팅했어?", "{A} 언제 부팅됐어",
    "{A} 언제 재부팅했어?", "{A} 마지막 재부팅 언제야?", "{A} 마지막 부팅 시각", "{A} 언제 켜졌어?", "{A} 언제부터 켜져 있었어?", "{A} 켜진 지 얼마나 됐어?", "{A} 부팅한 지 며칠 됐어?",
    "{A} 며칠째 켜져 있어?", "호스트 {A} 업타임 알려줘", "서버 {A} 업타임", "{A} 서버 업타임", "ESXi {A} 업타임", "{A} VM 업타임", "VM {A} 업타임", "{A}의 업타임은?", "{A} 의 업타임이 얼마야",
    "{A} 현재 업타임", "IP {A} 업타임", "IP 가 {A} 인 호스트 업타임", "{A} uptime", "uptime of {A}", "what is the uptime of {A}?", "how long has {A} been up?",
    "when was {A} last rebooted?", "{A} 는 어떤 VM이야?", "{A} 뭐야?", "{A} 는 뭐야", "{A} 누구야", "{A} 는 누구 IP야?", "{A} 는 어느 호스트야?", "{A} 어떤 호스트야",
    "{A} 어떤 서버야?", "{A} 누가 써?", "{A} 이 주소인 VM 보여줘", "{A} 쓰는 게 뭐야", "{A} VM 이 뭐야", "어떤 VM이 {A} 이야?", "who is {A}", "which host is {A}?",
    "{A} 업타임 며칠이야?", "{A} 업타임 확인해줘", "그럼 {A} 업타임은?", "그럼, {A} 업타임은?", "{A} 업타임이랑 CPU", "{A} 업타임이랑 CPU 메모리 알려줘", "{A} 업타임, CPU 사용률, 메모리 사용률 보여줘",
    "{A} CPU 랑 메모리, 업타임", "{A} 호스트명 알려줘", "{A} 호스트 이름 뭐야?", "{A} 이름 알려줘", "vmk {A} 어떤 호스트야", "vmk0 {A} 업타임", "{A} 는 VM이야 호스트야?", "{A} 는 호스트야, VM이야?",
    "{A} VM인지 호스트인지 알려줘", "{A} 는 VM이야?", "'{A}' 업타임", '"{A}" 는 어떤 VM이야?', "IP {A} 누구야", "{A} IP 를 가진 VM 찾아줘", "IP 가 {A} 인 VM 찾아줘",
    "IP 가 {A} 인 호스트 알려줘", "아이피 {A} 쓰는 VM 있어?", "IP 가 {A} 인 VM 목록 보여줘", "{A}는 어떤 VM이야", "{A}의 업타임 알려줘", "{A} 가동 일수", "{A} 는 어떤 가상머신인가요?",
    "어느 VM 이 {A} 를 쓰고 있어?",
)
# Another machine's address, a period, a comparison, a trend, a negation, two addresses, a block, another question.
NOT_ASKED = (
    "VIP {A} 업타임", "VIP {A} 는 뭐야", "NFS {A} 는 어떤 VM이 써?", "게이트웨이 {A} 는 뭐야", "vCenter {A} 업타임", "NSX {A} 업타임", "DNS {A} 뭐야", "{A} 말고 호스트 업타임",
    "{A} 빼고 호스트 업타임", "{A} 업타임 말고 상태", "{A} 업타임 추이", "{A} 지난주 업타임", "최근 7일 {A} 업타임", "{A} 업타임 30일 넘었어?", "{A}, 10.0.0.6 업타임",
    "{A} 와 10.0.0.6 은 어떤 VM이야?", "{A}/24 업타임", "{A}~{A} 업타임", "{A}-20 업타임", "{A} 는 어떤 VM 아니야?", "{A} 는 VM 아니야", "{A} 에 있는 VM 보여줘",
    "{A} 는 어떤 VM이 있어?", "{A} 에 있는 VM 업타임", "{A} 호스트의 VM 업타임", "{A} 는 꺼진 VM이야?", "{A} VM 상태", "{A} 호스트 정보", "{A}", "{A} 업타임 확인하는 방법",
    "{A} 업타임이 0이면 정상이야?", "{A} 가 뭐면 어떻게 돼?", "{A} 핑 안 돼", "{A} 에러 뭐야", "{A} 업타임 순위", "{A} 보다 업타임 긴 호스트", "esx08 {A} 업타임", "{A}:443 업타임",
    "ESXi 9.1.1.0 호스트 업타임", "8.0.3.0 은 뭐야", "9:00:00 업타임", "호스트 업타임", "IP 가 {A} 인 VM", "IP 가 {A} 인 VM 상태", "IP 가 {A} 인 VM 전원 꺼줘",
    "IP 가 {A} 인 꺼진 VM 찾아줘", "IP 가 {A} 가 아닌 VM 찾아줘", "vCenter IP {A} 누구야", "{A} CPU 사용률 알려줘", "{A} VM hostname", "IP {A}, 10.0.0.6 인 VM 찾아줘",
    "{A} 업타임이랑 CPU 추이", "{A} 업타임이랑 상태", "{A} 는 어떤 VM 이야? 상태도 알려줘", "{A} 는 어떤 VM 이었어?", "{A} 어제 언제 부팅했어", "{A} 왜 재부팅했어?",
)


def ask(text, name="", cap=2800, svc=None):
    return asyncio.run((svc or demo_dryrun.build(cap)).query(request=text, name=name, limit=20))


def ns(**kw):
    return types.SimpleNamespace(**kw)


def host(name="esx01.lab", vmks=(("vmk0", "10.1.1.1"),), v6=(), **more):
    return {"name": name, "_moid": "h-" + name, "runtime.connectionState": "connected", "runtime.powerState": "poweredOn",
            "config.network.vnic": [ns(device=d, spec=ns(ip=ns(ipAddress=a, ipV6Config=ns(ipV6Address=[ns(ipAddress=x) for x in v6]))))
                                    for d, a in vmks],
            "summary.quickStats": ns(overallCpuUsage=10000, overallMemoryUsage=65536, uptime=90000),
            "summary.hardware": ns(cpuMhz=2000, numCpuCores=20, memorySize=128 * 1024 ** 3),
            "runtime.bootTime": NOW - timedelta(seconds=90000), **more}


def vm(name="web01", ips=("10.1.1.2",), **more):
    return {"name": name, "_moid": "vm-" + name, "guest.net": [ns(ipAddress=[a], ipConfig=None) for a in ips], "guest.ipAddress": ips[0] if ips else None,
            "guest.toolsRunningStatus": "guestToolsRunning" if ips else "guestToolsNotRunning",
            "summary.quickStats": ns(uptimeSeconds=7200, overallCpuUsage=500, guestMemoryUsage=1024, hostMemoryUsage=3072),
            "summary.config.memorySizeMB": 4096, "runtime.powerState": "poweredOn", "runtime.connectionState": "connected",
            "runtime.bootTime": NOW - timedelta(days=3), "runtime.maxCpuUsage": 5000, "runtime.host": ns(_moId="h-esx01.lab"), "config.template": False,
            **more}


def said(ip, hosts=(), vms=(), request="", fits=lambda _r: True):
    return O.answer({"hosts": list(hosts), "vms": list(vms)}, ip, "vc9.lab", request, fits, NOW)["headline"]


class TestWhichSentencesAskIt(unittest.TestCase):
    def test_the_whole_sentence(self):
        for shape in ASKED:
            text = shape.replace("{A}", A)
            self.assertEqual(O.asked(text), A, text)
            self.assertEqual(O.asked(text, A), A, text)             # the model sends the address in `name` as well
            self.assertEqual(O.asked(text, text), A, text)          # ... or the whole sentence

    def test_every_other_sentence_goes_on_as_it_was(self):
        for shape in NOT_ASKED:
            text = shape.replace("{A}", A)
            self.assertEqual(O.asked(text), "", text)

    def test_the_address_only_in_name(self):
        for text in ("업타임", "호스트 업타임", "이 호스트 업타임은?", "그 VM 업타임 알려줘", "어떤 VM이야?", "언제 부팅했어?", "뭐야?"):
            for name in (A, f"{A} 호스트", f"호스트 {A}"):
                self.assertEqual(O.asked(text, name), A, (text, name))
        for name in ("esx08", "10.0.0.6", "VIP 192.168.201.8", "192.168.201.0/24"):
            self.assertEqual(O.asked(f"{A} 업타임", name), "", name)
        self.assertEqual(O.asked("VM 목록", A), "")
        for name in (f"{A} 업타임", f"그럼 {A} 업타임은?", f"'{A}'"):
            self.assertEqual(O.asked(f"{A} 업타임 알려줘", name), A, name)       # two sentences of the model's, one question
            self.assertEqual(O.asked("업타임 알려줘", name), A, name)
        self.assertEqual(O.asked(f"{A} 업타임 알려줘", "10.0.0.6 업타임"), "")

    def test_ipv6_and_a_time(self):
        self.assertEqual(O.asked("fd00::60 업타임"), "fd00::60")
        self.assertEqual(O.asked("fd00::60 는 어떤 VM이야?"), "fd00::60")
        for text in ("9:00:00 업타임", "12:30 업타임", "aa:bb:cc:dd:ee:ff 는 어떤 VM이야?"):
            self.assertEqual(O.asked(text), "", text)


class TestTheAnswer(unittest.TestCase):
    def test_a_hosts_vmk(self):
        self.assertEqual(said("10.1.1.1", [host()], [vm()]),
                         "호스트 esx01.lab — vmk0, IP 10.1.1.1, 업타임 1일 1시간(" + self.stamp(90000) + " 부팅), CPU 사용량 10.0 / 40.0 GHz(25%), "
                         "메모리 사용량 64 / 128 GiB(50%).")
        self.assertIn("— vmk2, IP 10.2.0.1,", said("10.2.0.1", [host(vmks=(("vmk0", "10.1.1.1"), ("vmk2", "10.2.0.1")))]))

    def test_a_vm_by_any_of_its_addresses(self):
        want = ("VM web01 — IP {}, 업타임 2시간(게스트 OS 기준, 전원은 " + self.stamp(3 * 86400) + " 켜짐), CPU 사용량 0.5 / 5.0 GHz(10%), "
                "메모리 사용량(게스트 활성) 1.0 / 4.0 GiB(25%), 호스트에서 차지한 양 3.0 GiB.")
        for ip in ("10.1.1.2", "172.16.0.9"):
            self.assertEqual(said(ip, [host()], [vm(ips=("10.1.1.2", "172.16.0.9"))]), want.format(ip))
        by_config = vm(ips=(), **{"guest.net": [ns(ipAddress=None, ipConfig=ns(ipAddress=[ns(ipAddress="10.1.1.7")]))]})
        self.assertIn("VM web01 — IP 10.1.1.7", said("10.1.1.7", [host()], [by_config]))

    @staticmethod
    def stamp(ago):
        from vcenter_mcp.vim_client import _local_stamp
        return _local_stamp(NOW - timedelta(seconds=ago))

    def test_ipv6_of_both(self):
        self.assertIn("호스트 esx01.lab — vmk0, IP FD00::1", said("FD00::1", [host(v6=("fe80::1", "fd00:0:0::1"))]))
        self.assertIn("VM web01 — IP fd00::2", said("fd00::2", [host()], [vm(ips=("10.1.1.2", "fd00::2"))]))

    def test_an_address_two_have_names_both(self):
        text = said("10.1.1.1", [host(), host("esx02.lab")], [vm(ips=("10.1.1.1",))])
        self.assertTrue(text.startswith("IP 10.1.1.1 를 가진 대상이 3개입니다(호스트 2대, VM 1대)."), text)
        for who in ("\n- 호스트 esx01.lab", "\n- 호스트 esx02.lab", "\n- VM web01"):
            self.assertIn(who, text)
        cut = said("10.1.1.1", [], [vm(f"v{i}", ("10.1.1.1",)) for i in range(9)], fits=lambda r: len(r["headline"]) < 700)
        self.assertIn("9개입니다(VM 9대)", cut)
        self.assertRegex(cut, r"응답 상한 때문에 \d개는 뺐습니다\.$")

    def test_a_value_that_is_not_there_is_said_as_that(self):
        off = said("10.1.1.2", [host()], [vm(**{"runtime.powerState": "poweredOff"})])
        self.assertIn("업타임 값 없음(꺼짐), CPU 사용량 값 없음, 메모리 사용량(게스트 활성) 값 없음", off)
        self.assertIn("업타임 값 없음(연결 끊김), CPU 사용량 값 없음", said("10.1.1.2", [host()], [vm(**{"runtime.connectionState": "disconnected"})]))
        gone = said("10.1.1.1", [host(**{"runtime.connectionState": "notResponding"})])
        self.assertIn("업타임 값 없음(응답 없음), CPU 사용량 값 없음, 메모리 사용량 값 없음", gone)
        no_tools = said("10.1.1.2", [host()], [vm(**{"guest.toolsRunningStatus": "guestToolsNotRunning"})])
        self.assertIn("업타임 3일(전원 켜진 뒤,", no_tools)
        self.assertIn("업타임 값 없음, CPU", said("10.1.1.1", [host(**{"summary.quickStats": ns(overallCpuUsage=1, overallMemoryUsage=1), "runtime.bootTime": None})]))

    def test_a_host_registered_by_an_address_no_vmk_has(self):
        self.assertIn("호스트 10.10.10.8 — vCenter 에 이 주소로 등록됨, IP 10.10.10.8, 업타임 1일 1시간", said("10.10.10.8", [host("10.10.10.8")]))

    def test_a_vm_asked_of_a_hosts_address(self):
        for text in ("IP 가 10.1.1.1 인 VM 찾아줘", "10.1.1.1 는 어떤 VM이야?"):
            self.assertTrue(said("10.1.1.1", [host()], [vm()], text).startswith("VM 이 아니라 호스트의 주소입니다. 호스트 esx01.lab — vmk0,"), text)
        for text in ("10.1.1.1 업타임", "10.1.1.1 는 VM이야 호스트야?", "10.1.1.1 어떤 호스트야"):
            self.assertTrue(said("10.1.1.1", [host()], [vm()], text).startswith("호스트 esx01.lab — vmk0,"), text)

    def test_the_guests_own_name_where_a_host_name_is_asked(self):
        named = vm(**{"guest.hostName": "web01.corp"})
        self.assertTrue(said("10.1.1.2", [host()], [named], "10.1.1.2 호스트명 알려줘").endswith(" 게스트 OS 의 호스트명은 web01.corp 입니다."))
        self.assertNotIn("web01.corp", said("10.1.1.2", [host()], [named], "10.1.1.2 업타임"))

    def test_which_host_a_vm_is_on_only_where_a_host_is_asked(self):
        self.assertTrue(said("10.1.1.2", [host()], [vm()], "10.1.1.2 는 어느 호스트야?").endswith(" 이 VM 은 호스트 esx01.lab 에 있습니다."))
        self.assertNotIn("에 있습니다", said("10.1.1.2", [host()], [vm()], "10.1.1.2 는 어떤 VM이야?"))

    def test_not_found_says_what_was_looked_at_and_what_was_not_read(self):
        text = said("10.9.9.9", [host(), host("esx02.lab", vmks=())], [vm(), vm("off", ()), vm("tpl", (), **{"config.template": True})])
        self.assertEqual(text, "해당 IP(10.9.9.9)에 해당하는 호스트 및 VM 을 찾을 수 없습니다. vCenter vc9.lab 의 호스트 2대의 vmk 주소와 VM 2대의 게스트 주소를 "
                               "확인했습니다. 이 가운데 VMware Tools 값이 없어 주소를 모르는 VM 1대(꺼진 VM 포함), vmk 를 읽지 못한 호스트 1대는 이 주소를 쓰는지 알 수 "
                               "없습니다.")
        self.assertIn("확인하지 못했습니다", said("10.9.9.9"))            # nothing read at all is not "not found"

    def test_a_kind_of_which_nothing_was_read_is_not_said_to_have_none(self):
        text = said("10.9.9.9", [], [vm(), vm("off", ())])
        self.assertEqual(text, "IP 10.9.9.9 를 다 확인하지 못했습니다. vCenter vc9.lab 의 VM 2대의 게스트 주소에는 없고(주소를 읽지 못한 1대 제외), 호스트는 하나도 읽지 못했습니다(권한 확인 필요).")
        text = said("10.9.9.9", [host()], [])
        self.assertEqual(text, "IP 10.9.9.9 를 다 확인하지 못했습니다. vCenter vc9.lab 의 호스트 1대의 vmk 주소에는 없고, VM은 하나도 읽지 못했습니다(권한 확인 필요).")

    def test_one_address_written_two_ways(self):
        self.assertEqual(O.asked("::ffff:10.1.1.2 업타임"), "::ffff:10.1.1.2")
        self.assertIn("VM web01 — IP ::ffff:10.1.1.2,", said("::ffff:10.1.1.2", [host()], [vm()]))
        self.assertIn("VM web01 — IP 10.1.1.2,", said("10.1.1.2", [host()], [vm(ips=("::ffff:10.1.1.2",))]))
        for written in ("fe80::5%4", "fe80::5/64", "fe80::5%vmk0/64"):
            self.assertIn("VM web01 — IP fe80::5,", said("fe80::5", [host()], [vm(ips=("10.1.1.2", written))]), written)

    def test_a_host_whose_connection_was_not_read(self):
        text = said("10.1.1.1", [host(**{"runtime.connectionState": None})])
        self.assertIn("업타임 값 없음(연결 상태를 읽지 못함), CPU 사용량 값 없음", text)


class TestThroughTheServer(unittest.TestCase):
    def test_the_two_questions_of_the_admin(self):
        for text, name, start in (("192.168.110.10 업타임", "", "호스트 esx08.rainbow.lab — vmk0, IP 192.168.110.10, 업타임 12일 3시간"),
                                  ("이 호스트 업타임은?", "192.168.120.11", "호스트 esx09.rainbow.lab — vmk1, IP 192.168.120.11, 업타임 "),
                                  ("10.60.0.1 는 어떤 VM이야?", "10.60.0.1", "VM bvx-testvm01 — IP 10.60.0.1, 업타임 "),
                                  ("10.9.9.9 는 어떤 VM이야?", "", "해당 IP(10.9.9.9)에 해당하는 호스트 및 VM 을 찾을 수 없습니다."),
                                  ("IP 가 192.168.110.10 인 VM 찾아줘", "", "VM 이 아니라 호스트의 주소입니다. 호스트 esx08.rainbow.lab — vmk0"),
                                  ("192.168.110.10 IP 를 가진 VM 찾아줘", "192.168.110.10", "VM 이 아니라 호스트의 주소입니다. 호스트 esx08.rainbow.lab — vmk0"),
                                  ("999.1.1.1 은 어떤 VM이야?", "", "'999.1.1.1' 은(는) IP 주소·대역이 아닙니다.")):
            for cap in (2800, 1000):
                self.assertTrue(str(slim_result(ask(text, name, cap)).get("headline")).startswith(start), (text, cap))

    def test_a_failed_read_is_not_not_found(self):
        svc = demo_dryrun.build(2800)
        svc.vim.collect_ip_owners = mock.AsyncMock(side_effect=OSError("down"))
        text = ask("10.9.9.9 업타임", svc=svc)["headline"]
        self.assertIn("확인하지 못했습니다", text)
        self.assertNotIn("찾을 수 없습니다", text)

    def test_one_read(self):
        svc = demo_dryrun.build(2800)
        raw = asyncio.run(svc.vim.collect_ip_owners())
        svc.vim = mock.Mock(collect_ip_owners=mock.AsyncMock(return_value=raw))
        ask("192.168.110.10 업타임", svc=svc)
        self.assertEqual([c[0] for c in svc.vim.mock_calls], ["collect_ip_owners"])

    def test_this_vm_and_this_host_after_it(self):
        # Code review of 437a8b95: the host was put into the memory of "이 VM".
        vm2, by_host, by_vm = "bvx-testvm02 VM 정보", "192.168.110.10 업타임", "10.60.0.1 는 어떤 VM이야?"
        for way in WAYS:
            for q in ("이 VM 상태", "이 VM 네트워크", "이 VM 스냅샷", "이 VM IP"):
                for before, want in (((vm2, by_host), "bvx-testvm02"), ((vm2, "10.9.9.9 업타임"), "bvx-testvm02"), ((vm2, by_vm), "bvx-testvm01")):
                    self.assertEqual(talk(*before, q, **way).get("resolved_name"), want, (way, before, q))
            for before in ((by_host,), (vm2, by_host), ("esx09 호스트 정보", by_host)):
                out = talk(*before, "이 호스트 정보", **way)
                self.assertEqual(out.get("resolved_name"), "esx08.rainbow.lab", (way, before))
            # The host the VM is on was not said: "이 호스트" is the one before.
            self.assertIn("esx10", str(talk("esx10 호스트 정보", "10.60.0.1 업타임", "이 호스트 버전", **way)), way)
            self.assertNotEqual(talk(by_host, "이 VM 상태", **way).get("resolved_name"), "esx08.rainbow.lab", way)
            self.assertEqual(talk("10.60.0.1 는 어느 호스트야?", "이 호스트 정보", **way).get("resolved_name"), "esx09.rainbow.lab", way)

    def test_the_vm_is_the_one_a_short_question_goes_on_with(self):
        svc = demo_dryrun.build(2800)
        self.assertEqual(svc._one_vm_of(ask("10.60.0.1 는 어떤 VM이야?", svc=svc)), "bvx-testvm01")
        self.assertEqual(svc._one_vm_of(ask("192.168.110.10 업타임", svc=svc)), "")

    def test_the_rest_after_it_is_not_the_list_before_it(self):
        svc = demo_dryrun.build(2800)
        self.assertIn("188대", str(ask("VM 목록 보여줘", svc=svc)))
        ask("192.168.110.10 업타임", svc=svc)
        rest = ask("나머지 보여줘", svc=svc)
        self.assertIn(O.NO_MORE, str(rest))
        self.assertNotIn("redirect", rest)

    def test_without_the_sdk_it_says_so(self):
        svc = demo_dryrun.build(2800)
        svc.vim = None
        for text in ("192.168.110.10 업타임", "10.60.0.1 는 어떤 VM이야?"):
            self.assertIn("vSphere SDK 조회를 쓸 수 없어", ask(text, svc=svc)["headline"])

    def test_no_password_in_the_log_and_the_time_in_it(self):
        svc = demo_dryrun.build(2800)
        with self.assertLogs(None, "INFO") as seen:
            ask("192.168.110.10 업타임", svc=svc)
        self.assertRegex("\n".join(seen.output), r"ip owner read: \d+ ms, 4 hosts, 188 VMs")
        import dataclasses
        svc.config = dataclasses.replace(svc.config, vc_password="s3cret-word")
        svc.vim.collect_ip_owners = mock.AsyncMock(side_effect=OSError("login with s3cret-word failed"))
        with self.assertLogs(None, "WARNING") as seen:
            ask("192.168.110.10 업타임", svc=svc)
        self.assertNotIn("s3cret-word", "\n".join(seen.output))

    def test_this_vm_after_it_is_the_vm_just_said(self):
        svc = demo_dryrun.build(2800)
        ask("bvx-testvm02 VM 정보", "bvx-testvm02", svc=svc)
        ask("10.60.0.1 는 어떤 VM이야?", svc=svc)
        self.assertEqual(svc.turns.recall().name, "bvx-testvm01")
        self.assertIn("bvx-testvm01", str(ask("이 VM 상태", svc=svc)))

    def test_the_guest_table_finds_another_nics_address(self):
        # "IP 가 10.2.0.2 인 VM" is what the gateway asks for the Avi members' VM column: the table still.
        out = ask("IP 가 10.60.0.1 인 VM")
        self.assertIn("| bvx-testvm01 |", out["data"]["table"])
        self.assertIn("10.60.0.1", out["data"]["table"])
        self.assertEqual(slim_result(out)["headline"], "전체 188대 중 게스트 주소가 10.60.0.1 인 VM 1대입니다.")
        none = ask("IP 가 10.9.9.9 인 VM")["headline"]
        self.assertTrue(none.startswith("게스트 대표 주소가 10.9.9.9 인 VM 을 찾지 못했습니다("), none)
        self.assertIn("다른 NIC 의 주소도 확인했습니다", none)
        svc = demo_dryrun.build(2800)
        svc.vim.collect_ip_owners = mock.AsyncMock(side_effect=OSError("down"))
        self.assertIn("대표 주소 하나만 읽습니다", ask("IP 가 10.9.9.9 인 VM", svc=svc)["headline"])
        svc.vim.collect_ip_owners.reset_mock()
        ask("IP 가 10.0.0.5 인 VM", svc=svc)                       # a primary address, and a block: no second read
        ask("IP 10.0.0.0/24 대역 VM", svc=svc)
        svc.vim.collect_ip_owners.assert_not_called()

    def test_the_guest_table_says_a_hosts_address(self):
        for text in ("IP 가 192.168.110.10 인 VM", "IP 가 192.168.110.10 인 VM 상태 알려줘", "192.168.110.10 VM 상태"):
            out = ask(text)
            self.assertTrue(out["headline"].startswith("게스트 대표 주소가 192.168.110.10 인 VM 을 찾지 못했습니다("), text)
            self.assertTrue(out["headline"].endswith(" 192.168.110.10 은(는) 호스트 esx08.rainbow.lab 의 vmk0 주소입니다."), out["headline"])
            self.assertEqual(out["data"], [])                       # what the Avi members' VM column reads
        self.assertNotIn("vmk", ask("IP 가 10.9.9.9 인 VM")["headline"])

    def test_the_lines_that_fit_are_shown(self):
        # Measured with the names kept for the pointers in it, 20 VMs of one address had 10 lines for 14 at 2800 and none at 1000.
        for cap in (1000, 2800):
            svc = demo_dryrun.build(cap)
            vms = [vm(f"vm-with-long-name-{i:02d}", ("10.1.1.1",)) for i in range(20)]
            svc.vim.collect_ip_owners = mock.AsyncMock(return_value={"hosts": [], "vms": vms})
            out = slim_result(ask("10.1.1.1 는 어떤 VM이야?", svc=svc))
            shown = out["headline"].count("\n- ")
            self.assertLessEqual(wire_len(out), cap)
            self.assertGreaterEqual(shown, 4 if cap == 1000 else 14)

    def test_the_sentences_that_had_their_answer_keep_it(self):
        svc = demo_dryrun.build(2800)
        svc.vim.collect_ip_owners = mock.AsyncMock(side_effect=AssertionError("not asked"))
        for text in ("IP 가 10.0.0.5 인 VM", "AD 10.0.0.5 VM 찾아줘", "10.9.9.9 에 연결된 VM 보여줘", "10.0.0.5 VM 상태", "VIP 10.0.0.5 VM 정보", "VM 업타임 보여줘"):
            ask(text, svc=svc)
        svc.vim.collect_ip_owners.assert_not_called()


if __name__ == "__main__":
    unittest.main()
