"""The VMs on the host with an address ("10.0.0.21 에 있는 VM 보여줘"), and one named host's maintenance mode ("esx08 유지보수 모드야?"), 2026-12-24.
The first dropped the address and listed every VM; the second dropped the name: "전체 4대 중 0대가 해당합니다"."""
import asyncio
import unittest
from unittest import mock

import demo_dryrun
from test_this_host_1223 import WAYS, talk
from test_vm_by_ip import names
from vcenter_mcp import ip_owner as O
from vcenter_mcp import maintenance_state as M
from vcenter_mcp.tools import slim_result, wire_len

A, I = "192.168.201.8", "192.168.110.10"                 # I: esx08's vmk0 in the demo
ON_IT = (
    "{A} VM 목록", "지금 {A} 에 있는 VM 보여줘", "{A} 에 있는 VM 다 보여줘", "관리 IP {A} 인 호스트의 VM", "호스트 IP 가 {A} 인 서버의 VM 목록", "{A} 에 있는 안 켜진 VM",
    "{A} 에 있는 VM 보여줘", "{A}에 있는 VM", "{A} 에서 도는 VM", "{A} 에서 돌고 있는 VM 알려줘", "{A} 에서 돌아가는 VM 목록", "{A} 에 올라간 VM 목록", "{A} 에 올라가 있는 VM은 뭐야?",
    "{A} 위의 VM", "{A} 위에 있는 VM 목록", "{A} 의 VM", "{A} 호스트의 VM", "{A} 호스트의 VM 목록 좀 보여줘", "{A} 호스트에 있는 VM들 목록 알려주세요", "{A} 호스트 VM 목록",
    "{A} 서버에 있는 가상머신 보여줘", "{A} 에서 실행 중인 VM", "{A} 에 배치된 VM", "{A} 에 속한 VM", "{A} 에 있는 꺼진 VM 보여줘", "{A} 에 있는 전원 꺼진 VM", "{A} 에서 켜진 VM 보여줘",
    "{A} 에 있는 VM 상태", "{A} 에 VM 몇 대 있어?", "{A} 에 있는 VM 몇 대야?", "{A} 에는 VM이 몇 개 있어?", "{A} 의 VM 개수", "{A} 에 VM 있어?", "{A} 에 있는 VM 뭐 있어?",
    "{A} 에 어떤 VM이 있어?", "{A} 는 어떤 VM이 돌고 있어?", "{A} 에 있는 모든 VM", "호스트 {A} 에 있는 VM 목록", "ESXi {A} 의 VM 상태", "ESXi 호스트 {A} 의 VM",
    "which VMs are on {A}?", "list VMs on host {A}", "VMs running on {A}",
)
NOT_ON_IT = (
    "vCenter {A} 의 VM 상태", "VIP {A} 에 있는 VM", "NFS {A} 에 있는 VM", "DNS {A} 의 VM 상태", "게이트웨이 {A} 의 VM", "NSX 매니저 {A} 의 VM", "{A} NFS 에 있는 VM",
    "{A} 말고 다른 호스트의 VM", "{A} 에 있는 VM 말고 호스트", "{A} 에 없는 VM", "{A} 에 있지 않은 VM", "{A} 빼고 VM 목록", "{A} 에 있는 VM 아이피 목록", "{A} 에 있는 VM 메모리 큰 순",
    "{A} 에 있는 VM 스냅샷", "{A} 에 있는 VM 업타임", "{A} 에 있는 VM 5대만", "{A} 에 있던 VM", "{A} 에 어제 있던 VM", "{A} 에 있는 VM 이랑 호스트 상태", "{A} 에 있는 VM 보여줘 상태도",
    "{A}, 10.0.0.6 에 있는 VM", "{A}/24 에 있는 VM", "{A}~{A} 에 있는 VM", "{A}-20 에 있는 VM", "{A} VM 상태", "{A} VM", "호스트 {A} VM 상태", "{A} 에 있는 VM 왜 느려?",
    "{A} 에 있는 VM 옮기는 방법", "{A} 에 있는 VM 지워줘", "{A} 에 있는 VM 꺼줘", "{A} 에 있으면 안 되는 VM", "{A} 에 연결된 VM", "{A} 마운트한 VM", "{A} 쓰는 VM", "esx-{A} 의 VM 상태",
    "호스트: {A}, VM 상태", "9.1.1.0 에 있는 VM", "버전 {A} 의 VM", "esx08({A}) 의 VM", "{A} 에 있는 호스트", "VM 목록",
)
IN_MODE = (
    "{H} 유지보수 모드", "{H} 유지보수 모드 아닌가요?", "{H} 유지보수 모드 해제됐어?", "{H} 유지보수 모드 풀렸어?", "{H} 유지보수 모드 끝났어?", "{H} 유지보수 모드에서 나왔어?", "호스트 {H} 유지보수 모드야?",
    "{H} 유지보수 모드 확인해줘", "{H} 유지보수 모드 알려줘", "{H} 호스트 유지보수 모드 확인해줘",
    "{H} 유지보수 모드야?", "{H} 유지보수모드야", "{H} 유지보수 모드인가요?", "{H} 는 유지보수 중이야?", "{H} 지금 유지보수 모드야?", "{H} 호스트 유지보수 모드야?", "호스트 {H} 유지보수 모드인지 알려줘",
    "{H} 유지보수 모드 상태", "{H} 유지보수 모드 상태 알려줘", "{H} 유지보수 상태 확인해줘", "{H} 유지보수 모드 여부", "{H} 유지보수 모드 맞아?", "{H} 유지보수 모드에 들어가 있어?", "{H} 유지보수 모드 아니야?",
    "{H} 유지관리 모드야?", "{H} maintenance mode 야?", "is {H} in maintenance mode?",
)
NOT_IN_MODE = (
    "유지보수 모드인 호스트 있어?", "호스트 유지보수 모드야?", "유지보수 모드 상태", "{H} 유지보수 모드로 바꿔줘", "{H} 유지보수 모드 해제해줘", "{H} 유지보수 모드 들어가도 돼?", "{H} 유지보수 모드 가능해?",
    "{H} 유지보수 모드 방법", "{H} 유지보수 모드였어?", "{H} 어제 유지보수 모드야?", "{H} 유지보수 모드 언제 들어갔어?", "{H} 유지보수 모드 왜 안 돼?", "{H} 빼고 유지보수 모드인 호스트",
    "{H}, esx09 유지보수 모드야?", "{H} 유지보수 모드야? 연결 상태도", "{H} 유지보수 모드 진입이 안 돼", "{H} 유지보수 모드면 VM 은 어떻게 돼?", "{H} 유지보수 모드인 VM", "vSAN 유지보수 모드 상태",
    "{H} 상태",
)


def ask(text, name="", cap=2800, svc=None):
    return asyncio.run((svc or demo_dryrun.build(cap)).query(request=text, name=name, limit=20))


class TestTheVmsOnAnAddress(unittest.TestCase):
    def test_which_sentences(self):
        for shape in ON_IT:
            text = shape.replace("{A}", A)
            for name in ("", A, text, f"{A} 호스트"):
                self.assertEqual((O.on_a_host_asked(text, name) or ("",))[0], A, (text, name))
            self.assertEqual(O.asked(text), "", text)                      # one of the two questions, never both
        for shape in NOT_ON_IT:
            text = shape.replace("{A}", A)
            self.assertIsNone(O.on_a_host_asked(text), text)
        for name in ("esx08", "10.0.0.6", "VIP 192.168.201.8"):
            self.assertIsNone(O.on_a_host_asked(f"{A} 에 있는 VM", name), name)
        self.assertIsNone(O.on_a_host_asked("VM 목록", A))

    def test_the_list_the_hosts_name_gets_and_whose_address_it_is(self):
        for text, by_name in ((f"{I} 에 있는 VM 보여줘", "esx08 에 있는 VM 보여줘"), (f"{I} 호스트에 있는 꺼진 VM 목록", "esx08 에 있는 꺼진 VM 목록"),
                              (f"{I} 에서 켜진 VM 보여줘", "esx08 에서 켜진 VM 보여줘")):
            out, want = ask(text), ask(by_name)
            self.assertEqual(names(out), names(want), text)
            self.assertTrue(names(out))
            self.assertEqual(out["headline"], f"{want['headline']} {I} 은(는) 이 호스트의 vmk0 주소입니다.")
        for cap in range(1000, 2850, 50):
            for text in (f"{I} 에 있는 VM 보여줘", f"{I} 에 있는 꺼진 VM 목록"):
                self.assertLessEqual(wire_len(slim_result(ask(text, cap=cap))), cap, (text, cap))

    def test_the_number(self):
        self.assertTrue(ask(f"{I} 에 있는 VM 몇 대야?")["headline"].startswith("esx08.rainbow.lab 의 VM 47대입니다."))
        self.assertTrue(ask(f"{I} 에 있는 꺼진 VM 몇 대야?")["headline"].startswith("esx08.rainbow.lab 의 꺼진 VM 16대(VM 47대 중)입니다."))

    def test_an_order_or_a_state_right_under_the_list_is_of_that_host(self):
        """"메모리 큰 순으로" under an address's list went over all 188 VMs, unsorted and with no word of it (QA of #1218)."""
        orders = (("메모리 큰 순으로", "메모리가 큰 순입니다"), ("CPU 많은 순으로 보여줘", "CPU 가 많은 순입니다"))
        for named, asked in (("esx08.rainbow.lab", (*orders, ("10개만", "10대를 표시"), ("꺼진 것만", "대가 해당합니다"))), ("ks-host-07", orders), ("10.10.10.8", orders)):
            with mock.patch.dict(demo_dryrun.HOSTS[0], {"name": named}):
                for more, want in asked:
                    svc = demo_dryrun.build(2800)
                    ask(f"{I} 에 있는 VM 보여줘", svc=svc)
                    head = ask(more, svc=svc)["headline"]
                    with self.subTest(named=named, more=more):
                        self.assertIn(named, head)
                        self.assertIn(want, head)
        svc = demo_dryrun.build(2800)
        ask(f"{I} 에 있는 VM 보여줘", svc=svc)
        self.assertIn("전체 188대", ask("전체 꺼진 VM 만 보여줘", svc=svc)["headline"])

    def test_the_rest_is_the_same_hosts_whatever_its_name(self):
        for named in ("esx08.rainbow.lab", "ks-host-07", "10.10.10.8", "Host07"):
            with mock.patch.dict(demo_dryrun.HOSTS[0], {"name": named}):
                svc = demo_dryrun.build(2800)
                first, rest = ask(f"{I} 에 있는 VM 보여줘", svc=svc), ask("나머지 보여줘", svc=svc)
            self.assertTrue(first["headline"].startswith(f"{named} 의 VM 47대"), first["headline"])
            self.assertTrue(rest["headline"].startswith(f"{named} 의 VM 47대 — 47대 중 21~40번째"), rest["headline"])
            self.assertFalse(set(names(first)) & set(names(rest)))

    def test_an_address_that_is_no_hosts(self):
        for text, want in (("10.50.0.1 에 있는 VM", "10.50.0.1 은(는) 호스트의 주소가 아니라 VM bvx-testvm01(호스트 esx09.rainbow.lab 에 있음) 의 게스트 주소입니다."),
                           ("10.9.9.9 에서 도는 VM 보여줘", "이 주소(10.9.9.9)의 호스트를 찾지 못했습니다. vCenter vc 의 호스트 4대의 vmk 주소를 확인했고,"),
                           ("999.1.1.1 에 있는 VM", "'999.1.1.1' 은(는) IP 주소·대역이 아닙니다.")):
            out = ask(text)
            self.assertTrue(out["headline"].startswith(want), out["headline"])
            self.assertEqual(out["data"], [], text)

    def test_what_was_not_read_is_said(self):
        svc = demo_dryrun.build(2800)
        raw = asyncio.run(svc.vim.collect_ip_owners())
        raw["hosts"][3]["config.network.vnic"] = None
        with mock.patch.object(svc.vim, "collect_ip_owners", mock.AsyncMock(return_value=raw)):
            line = ask("10.9.9.9 에 있는 VM", svc=svc)["headline"]
        self.assertIn("호스트 3대의 vmk 주소를 확인했고, VM 86대의 게스트 주소에도 없습니다. vmk 를 읽지 못한 호스트 1대의 주소인지는 알 수 없습니다.", line)
        with mock.patch.object(svc.vim, "collect_ip_owners", mock.AsyncMock(return_value={"hosts": [], "vms": raw["vms"]})):
            self.assertIn("호스트를 하나도 읽지 못했습니다", ask("10.9.9.9 에 있는 VM", svc=svc)["headline"])
        with mock.patch.object(svc.vim, "collect_ip_owners", mock.AsyncMock(side_effect=OSError("down"))):
            self.assertIn("확인하지 못했습니다", ask("10.9.9.9 에 있는 VM", svc=svc)["headline"])
        svc.vim = None
        self.assertIn("vSphere SDK 조회를 쓸 수 없어", ask("10.9.9.9 에 있는 VM", svc=svc)["headline"])

    def test_a_host_with_no_vm_and_an_address_two_hosts_have(self):
        svc = demo_dryrun.build(2800)
        raw = asyncio.run(svc.vim.collect_ip_owners())
        none = {"hosts": raw["hosts"], "vms": [v for v in raw["vms"] if v["runtime.host"]._moId != "host-0"]}
        with mock.patch.object(svc.vim, "collect_ip_owners", mock.AsyncMock(return_value=none)):
            self.assertTrue(ask(f"{I} 에 있는 VM", svc=svc)["headline"].startswith("esx08.rainbow.lab 에 VM 이 없습니다(이 호스트의 VM 0대 확인)."))
        raw["hosts"][1]["config.network.vnic"] = raw["hosts"][0]["config.network.vnic"]
        with mock.patch.object(svc.vim, "collect_ip_owners", mock.AsyncMock(return_value=raw)):
            out = ask(f"{I} 에 있는 VM", svc=svc)
        self.assertIn("호스트 2대(esx08.rainbow.lab, esx09.rainbow.lab)의 vmk 주소입니다", out["headline"])

    def test_this_vcenters_own_address_keeps_the_whole_list(self):
        import dataclasses

        def of(host):
            svc = demo_dryrun.build(2800)                      # one each: the second list of a conversation is laid out otherwise
            svc.config = dataclasses.replace(svc.config, vc_host=host)
            return svc
        with mock.patch.object(O, "on_a_host_asked", return_value=None):
            whole = ask("10.9.9.9 에 있는 VM", svc=of("vc9.lab"))["data"]      # every VM, as it was
        self.assertTrue(asyncio.run(of("https://10.9.9.9/ui")._own_address("10.9.9.9")))      # the fake's REST has no such base URL
        for host in ("10.9.9.9", "10.9.9.9:443"):
            self.assertEqual(ask("10.9.9.9 에 있는 VM", svc=of(host))["data"], whole, host)

        async def run(address):
            with mock.patch.object(asyncio.get_running_loop(), "getaddrinfo", mock.AsyncMock(return_value=[(2, 1, 6, "", (address, 0))])):
                return await of("vc9.lab").query(request="10.9.9.9 에 있는 VM", limit=20)
        self.assertEqual(asyncio.run(run("10.9.9.9"))["data"], whole)
        self.assertEqual(asyncio.run(run("10.9.9.8"))["data"], [])

    def test_the_vcenters_name_is_looked_up_once(self):
        import dataclasses
        svc = demo_dryrun.build(2800)
        svc.config = dataclasses.replace(svc.config, vc_host="vc9.lab")

        async def run(**look):
            with mock.patch.object(asyncio.get_running_loop(), "getaddrinfo", mock.AsyncMock(**look)) as asked:
                got = [await svc._own_address(ip) for ip in ("10.9.9.9", "10.9.9.8", "10.9.9.9")]
                return got, asked.call_count
        self.assertEqual(asyncio.run(run(side_effect=OSError("no such name"))), ([False] * 3, 1))
        self.assertEqual(asyncio.run(run(return_value=[(2, 1, 6, "", ("10.9.9.9", 0))])), ([False] * 3, 0))       # the failure is kept as well
        svc._own_ips = None
        self.assertEqual(asyncio.run(run(return_value=[(2, 1, 6, "", ("10.9.9.9", 0))])), ([True, False, True], 1))

    def test_how_long_the_look_up_is_kept(self):
        import dataclasses
        from vcenter_mcp import tools as T
        up, down = {"return_value": [(2, 1, 6, "", ("10.9.9.9", 0))]}, {"side_effect": OSError("no such name")}
        for first, then, kept in ((up, down, T.OWN_ADDRESS_TTL), (down, up, T.OWN_ADDRESS_RETRY)):
            svc, clock = demo_dryrun.build(2800), [1000.0]
            svc.config = dataclasses.replace(svc.config, vc_host="vc9.lab")

            async def run(look, at):
                clock[0] = at
                with mock.patch.object(asyncio.get_running_loop(), "getaddrinfo", mock.AsyncMock(**look)) as asked, \
                        mock.patch.object(T, "time", mock.Mock(monotonic=lambda: clock[0])):
                    return await svc._own_address("10.9.9.9"), asked.call_count
            self.assertEqual(asyncio.run(run(first, 1000.0)), (first is up, 1))
            self.assertEqual(asyncio.run(run(then, 1000.0 + kept - 1)), (first is up, 0), kept)
            self.assertEqual(asyncio.run(run(then, 1000.0 + kept + 1)), (then is up, 1), kept)
        self.assertLessEqual(T.OWN_ADDRESS_RETRY, 60)

    def test_two_questions_at_once_and_one_given_up(self):
        import dataclasses
        svc = demo_dryrun.build(2800)
        svc.config = dataclasses.replace(svc.config, vc_host="vc9.lab")

        async def slow(*_a, **_k):
            await asyncio.sleep(0.05)
            return [(2, 1, 6, "", ("10.9.9.9", 0))]

        async def run():
            with mock.patch.object(asyncio.get_running_loop(), "getaddrinfo", slow):
                first = asyncio.ensure_future(svc._own_address("10.9.9.9"))
                await asyncio.sleep(0.01)
                first.cancel()
                await asyncio.gather(first, return_exceptions=True)
                return await asyncio.gather(svc._own_address("10.9.9.9"), svc._own_address("10.9.9.9"))
        self.assertEqual(asyncio.run(run()), [True, True])

    def test_an_address_the_table_has_is_not_read_again(self):
        svc = demo_dryrun.build(2800)
        with mock.patch.object(svc.vim, "collect_ip_owners", wraps=svc.vim.collect_ip_owners) as read:
            ask("IP 가 10.0.0.5 인 VM", svc=svc)
            self.assertEqual(read.call_count, 0)
            ask("IP 가 10.60.0.1 인 VM", svc=svc)
            self.assertEqual(read.call_count, 1)

    def test_a_state_turned_round(self):
        self.assertIn("47대 중 16대가 해당합니다", ask(f"{I} 에 있는 안 켜진 VM")["headline"])
        self.assertIn("47대 중 31대가 해당합니다", ask(f"{I} 에 있는 안 꺼진 VM")["headline"])

    def test_what_the_pointers_mean_after_it(self):
        for way in WAYS:
            for q in (f"{I} 에 있는 VM 보여줘", f"{I} 에 있는 VM 몇 대야?", "esx08 유지보수 모드야?"):
                self.assertEqual(talk("bvx-testvm02 VM 정보", q, "이 VM 상태", **way).get("resolved_name"), "bvx-testvm02", (way, q))
                self.assertEqual(talk("esx10 호스트 정보", q, "이 호스트 정보", **way).get("resolved_name"), "esx08.rainbow.lab", (way, q))


    def test_this_host_after_a_vms_address(self):
        # The line says which host the VM is on.
        for way in WAYS:
            self.assertEqual(talk("esx10 호스트 정보", "10.50.0.1 에 있는 VM", "이 호스트 정보", **way).get("resolved_name"), "esx09.rainbow.lab", way)

    def test_the_rest_after_them(self):
        for text, want in ((f"{I} 에 있는 VM 몇 대야?", O.NO_MORE), ("10.9.9.9 에 있는 VM", O.NO_MORE), ("esx08 유지보수 모드야?", M.NO_MORE)):
            svc = demo_dryrun.build(2800)
            ask("VM 목록 보여줘", svc=svc)
            ask(text, svc=svc)
            self.assertIn(want, str(ask("나머지 보여줘", svc=svc)), text)

    def test_no_password_in_the_log(self):
        import dataclasses
        for text in (f"{I} 에 있는 VM", "esx08 유지보수 모드야?", f"{I} 호스트 유지보수 모드야?"):
            svc = demo_dryrun.build(2800)
            svc.config = dataclasses.replace(svc.config, vc_password="s3cret-word")
            down = mock.AsyncMock(side_effect=OSError("login with s3cret-word failed"))
            svc.vim.collect_ip_owners = down
            if not text.startswith(I):
                svc.vim.collect = down
            with self.assertLogs(None, "WARNING") as seen:
                ask(text, svc=svc)
            self.assertNotIn("s3cret-word", "\n".join(seen.output), text)

    def test_a_resolver_that_does_not_answer(self):
        import dataclasses
        import time
        svc = demo_dryrun.build(2800)
        svc.config = dataclasses.replace(svc.config, vc_host="vc9.lab")

        async def run():
            async def never(*_a, **_k):
                await asyncio.sleep(30)
            with mock.patch.object(asyncio.get_running_loop(), "getaddrinfo", never):
                return await svc._own_address("10.9.9.9")
        began = time.monotonic()
        self.assertFalse(asyncio.run(run()))
        self.assertLess(time.monotonic() - began, 5)

    def test_the_host_after_its_mode_whatever_its_name(self):
        with mock.patch.dict(demo_dryrun.HOSTS[0], {"name": "ks-host-07"}):
            for way in WAYS:
                self.assertIn("ks-host-07", str(talk("esx10 호스트 정보", "ks-host-07 유지보수 모드야?", "이 호스트 정보", **way)), way)


class TestOneHostsMaintenanceMode(unittest.TestCase):
    def test_which_sentences(self):
        for shape in IN_MODE:
            for who in ("esx08", "esx08.rainbow.lab", "ks-host-07", A):
                text = shape.replace("{H}", who)
                for name in ("", who, text):
                    self.assertEqual(M.asked(text, name), who, (text, name))
        for shape in NOT_IN_MODE:
            text = shape.replace("{H}", "esx08")
            self.assertEqual(M.asked(text), "", text)
        for text in ("유지보수 모드야?", "이 호스트 유지보수 모드야?", "호스트 유지보수 모드 상태"):
            self.assertEqual(M.asked(text, "esx08"), "esx08", text)
        self.assertEqual(M.asked("esx08 유지보수 모드야?", "esx09"), "")

    def test_the_state_of_that_host(self):
        self.assertEqual(ask("esx08 유지보수 모드야?")["headline"], "esx08.rainbow.lab: 지금 유지보수 모드가 아닙니다(연결됨).")
        svc = demo_dryrun.build(2800)

        def host(mode, link="connected"):
            return [{"name": "esx08.rainbow.lab", "runtime.powerState": "poweredOn", "runtime.connectionState": link, "runtime.inMaintenanceMode": mode}]
        for rows, want in ((host(True), "esx08.rainbow.lab: 지금 유지보수 모드입니다(연결됨)."), (host(None), "esx08.rainbow.lab: 지금 유지보수 모드인지 읽지 못했습니다."),
                           (host(False, "notResponding"), "esx08.rainbow.lab: 지금 유지보수 모드가 아닙니다(응답 없음)."), ([], "호스트의 지금 상태는 읽지 못했습니다.")):
            with mock.patch.object(svc.vim, "collect", mock.AsyncMock(return_value=rows)):
                self.assertEqual(ask("esx08 유지보수 모드야?", svc=svc)["headline"], want)
        with mock.patch.object(svc.vim, "collect", mock.AsyncMock(side_effect=OSError("down"))):
            self.assertEqual(ask("esx08 유지보수 모드야?", svc=svc)["headline"], "호스트의 지금 상태는 읽지 못했습니다.")

    def test_a_name_in_front_of_the_hosts_is_not_said_to_be_a_missing_host(self):
        # QA of f5ee8d11: a cluster, a registered domain, the vCenter itself, a product and a model were "라는 이름의 호스트는 찾지 못했습니다".
        for text in ("rainbow-cluster 의 호스트 유지보수 모드 상태", "rainbow-cluster 호스트들 유지보수 모드 상태", "rainbow-cluster 의 호스트들의 유지보수 모드 알려줘"):
            self.assertEqual(ask(text)["headline"], "rainbow-cluster 클러스터의 호스트 4대 중 지금 유지보수 모드인 호스트는 0대입니다.", text)
        self.assertEqual(ask("rainbow-cluster 호스트 유지보수 모드 상태 알려줘")["headline"], "rainbow-cluster 클러스터의 호스트 4대 중 지금 유지보수 모드인 호스트는 0대입니다.")
        for who in ("ks-m01", "VCF9", "vsphere8", "sr650", "ks-host-07"):
            line = ask(f"{who} 호스트 유지보수 모드 상태 알려줘")["headline"]
            self.assertEqual(line, f"전체 4대 중 0대가 해당합니다. '{who}' 은(는) 조건으로 적용하지 않았습니다 — 이 vCenter 의 호스트 전체입니다.")
        import dataclasses
        svc = demo_dryrun.build(2800)
        svc.config = dataclasses.replace(svc.config, vc_host="ks-vcs9-mgmt.lab")
        line = str(slim_result(ask("ks-vcs9-mgmt 호스트 유지보수 모드 상태 알려줘", svc=svc)).get("headline"))
        self.assertIn("전체 4대 중 0대가 해당합니다", line)
        self.assertNotIn("적용하지 않았습니다", line)
        self.assertNotIn("찾지 못했습니다", line)
        with mock.patch.dict(demo_dryrun.HOSTS[0], {"name": "ks-host-07"}):
            self.assertEqual(ask("ks-host-07 호스트 유지보수 모드야?")["headline"], "ks-host-07: 지금 유지보수 모드가 아닙니다(연결됨).")
        self.assertEqual(ask("호스트 ks-host-07 유지보수 모드야?")["headline"], "'ks-host-07' 라는 이름의 호스트는 찾지 못했습니다.")

    def test_a_host_by_its_address(self):
        self.assertEqual(ask(f"{I} 호스트 유지보수 모드야?")["headline"], "esx08.rainbow.lab: 지금 유지보수 모드가 아닙니다(연결됨).")
        self.assertIn("호스트의 주소가 아니라 VM bvx-testvm01", ask("10.50.0.1 유지보수 모드야?")["headline"])
        self.assertIn("이 주소(10.9.9.9)의 호스트를 찾지 못했습니다", ask("10.9.9.9 호스트 유지보수 모드야?")["headline"])

    def test_a_name_is_whole_or_its_first_label(self):
        rows = [{"name": n} for n in ("esx10.rainbow.lab", "esx1.other.lab", "esx10.other.lab")]
        for who, want in (("esx1", ["esx1.other.lab"]), ("esx10", ["esx10.rainbow.lab", "esx10.other.lab"]), ("esx10.rainbow.lab", ["esx10.rainbow.lab"]), ("ESX1", ["esx1.other.lab"]), ("esx", [])):
            self.assertEqual([r["name"] for r in M.named(rows, who)], want, who)
        self.assertEqual(ask("esx1 유지보수 모드야?")["headline"], "'esx1' 라는 이름의 호스트는 찾지 못했습니다.")      # the demo has esx10, esx11

    def test_the_answer_names_its_object(self):
        for text, who in (("esx08 유지보수 모드야?", "esx08.rainbow.lab"), ("rainbow-cluster 호스트 유지보수 모드 상태", "rainbow-cluster")):
            self.assertEqual(ask(text).get("resolved_name"), who)
        self.assertIsNone(ask("esx77 유지보수 모드야?").get("resolved_name"))

    def test_a_name_no_host_has(self):
        self.assertEqual(ask("esx99 유지보수 모드야?")["headline"], "'esx99' 라는 이름의 호스트는 찾지 못했습니다.")
        self.assertNotIn("호스트는 찾지 못했습니다", str(ask("mgmt-cluster 유지보수 모드야?")))        # not said to be a host

    def test_without_a_name_it_is_the_filter(self):
        for text in ("유지보수 모드인 호스트 있어?", "유지보수 모드 아닌 호스트 보여줘"):
            self.assertEqual((ask(text).get("used") or {}).get("query"), "host_state", text)
        self.assertIn("전체 4대 중 0대가 해당합니다", str(slim_result(ask("유지보수 모드인 호스트 있어?"))))


if __name__ == "__main__":
    unittest.main()
