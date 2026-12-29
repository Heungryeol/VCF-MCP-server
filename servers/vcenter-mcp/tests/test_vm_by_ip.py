"""VMs by guest address (2026-12-15): "IP 가 10.9.9.9 인 VM 찾아줘" came back as every VM's row -- 188 of them,
none with that address, and nothing said so."""
import asyncio
import ipaddress
import unittest

import demo_dryrun
from vcenter_mcp import vim_client as VC


def fleet():
    return next(q for q in VC.FLEET_QUERIES if q.key == "vm_guest")


class Addresses:
    """The demo gives every running VM 10.0.0.5: give the first three their own."""

    def __init__(self, ips=("10.9.9.9", "10.9.8.7", "192.168.50.20")):
        self.ips, self.q, self.old = ips, fleet(), fleet().shape

    def __enter__(self):
        ips, old = self.ips, self.old

        def shape(rows):
            out = old(rows)
            on = [r for r in out if r["ip"]]
            for r, ip in zip(on, ips):
                r["ip"] = ip
            self.names = [r["name"] for r in on[:len(ips)]]
            on[len(ips)]["ip"] = ""                      # one VM whose Tools reports no address
            return out
        object.__setattr__(self.q, "shape", shape)
        return self

    def __exit__(self, *_exc):
        object.__setattr__(self.q, "shape", self.old)


def ask(text, name=""):
    return asyncio.run(demo_dryrun.build(2800).query(request=text, name=name, limit=20))


def names(out):
    table = out["data"]["table"] if isinstance(out.get("data"), dict) else ""
    return [line.split("|")[1].strip() for line in table.splitlines()[2:]]


class TestTheAddressesInTheSentence(unittest.TestCase):
    def test_an_address_a_block_a_range(self):
        ip, net = ipaddress.ip_address, ipaddress.ip_network
        self.assertEqual(VC.guest_ips_asked("IP 가 10.9.9.9 인 VM"), [ip("10.9.9.9")])
        self.assertEqual(VC.guest_ips_asked("아이피 10.9.9.9 쓰는 VM"), [ip("10.9.9.9")])
        self.assertEqual(VC.guest_ips_asked("ip: 10.9.9.9"), [ip("10.9.9.9")])
        self.assertEqual(VC.guest_ips_asked("10.9.0.0/16 대역 IP 쓰는 VM"), [net("10.9.0.0/16")])
        self.assertEqual(VC.guest_ips_asked("IP 10.9.9.9 랑 10.9.8.7 인 VM"), [ip("10.9.9.9"), ip("10.9.8.7")])
        self.assertEqual(VC.guest_ips_asked("IP 10.9.9.7/24"), [net("10.9.9.0/24")])                 # a host inside the block
        # A range is every address between, not its two ends (#1076 review P3).
        self.assertEqual(VC.guest_ips_asked("아이피 10.9.9.5~10.9.9.9 인 VM"), list(ipaddress.summarize_address_range(ip("10.9.9.5"), ip("10.9.9.9"))))
        self.assertEqual(VC.guest_ips_asked("IP 10.9.9.5-7 인 VM"), list(ipaddress.summarize_address_range(ip("10.9.9.5"), ip("10.9.9.7"))))
        self.assertEqual(VC.guest_ips_said("IP 10.9.9.9 랑 10.9.8.7 인 VM"), "10.9.9.9, 10.9.8.7 인")
        self.assertEqual(VC.guest_ips_said("IP 10.9.9.5-7 인 VM"), "10.9.9.5-7 안에 있는")
        for text in ("10.9.9.9 아이피 VM 이름", "10.9.9.9 IP 가진 VM 있어?", "ip10.9.9.9 인 vm", "which VM has IP 10.9.9.9",
                     "hostname of VM with ip 10.9.9.9", "게스트 아이피 10.9.9.9 VM 알려줘", "IP 10.9.9.9 인 VM 의 hostname"):
            self.assertEqual(VC.guest_ips_asked(text), [ip("10.9.9.9")], text)
        self.assertEqual(VC.guest_ips_asked("192.168.50.0/24 에 있는 VM 아이피 목록"), [net("192.168.50.0/24")])
        self.assertEqual(VC.guest_ips_asked("10.0.0.10 에 있는 VM 아이피 목록"), [])              # one address: a host's or a vCenter's

    def test_joined_addresses_count_together_in_either_order(self):
        # #1076 review r2-1: "10.9.9.9 랑 10.9.8.7 IP 인 VM" kept the second VM only and said nothing of the first.
        both = [ipaddress.ip_address("10.9.9.9"), ipaddress.ip_address("10.9.8.7")]
        for text in ("10.9.9.9 랑 10.9.8.7 IP 인 VM", "10.9.9.9, 10.9.8.7 아이피 쓰는 VM", "IP 10.9.9.9 랑 10.9.8.7 인 VM",
                     "아이피 10.9.9.9 또는 10.9.8.7 인 VM", "IP address of 10.9.9.9 or 10.9.8.7"):
            self.assertEqual(VC.guest_ips_asked(text), both, text)

    def test_a_join_does_not_make_another_machines_address_a_vms(self):
        # #1076 review r3-1
        for text in ("vCenter IP 10.0.0.10 와 10.9.9.9 IP 인 VM", "DNS 10.0.0.1 랑 10.9.9.9 IP 인 VM", "게이트웨이 10.0.0.1, 10.9.9.9 쓰는 VM 게스트"):
            self.assertEqual(VC.guest_ips_asked(text), [], text)

    def test_all_or_nothing(self):
        # One address that is not said as a VM's keeps the whole list: half an answer is not given.
        for text in ("IP 가 10.9.9.9 인 VM 이랑 서버 10.9.8.7", "IP 10.9.9.9 인 VM, 버전 9.0.0.0", "vCenter 10.0.0.10 에서 IP 가 10.9.9.9 인 VM"):
            self.assertEqual(VC.guest_ips_asked(text), [], text)

    def test_the_address_word_after_whose_it_is(self):
        # #1076 review r2-2: eleven more sentences lost their list -- the address word was there, and so was the owner.
        for text in ("vCenter IP 10.0.0.10 의 VM 게스트 목록", "호스트 IP 가 192.168.110.18 인 서버의 VM 아이피", "게이트웨이 주소 10.0.0.1 인 VM 게스트",
                     "DNS 서버 IP: 8.8.8.8 인 VM 게스트", "관리 IP 10.0.0.10 쓰는 vCenter 의 VM 게스트", "esx08 관리 IP 192.168.110.18 에 올라간 VM 아이피",
                     "NTP 서버 주소 10.0.0.2 쓰는 VM guest", "프록시 IP 10.0.0.3 경유하는 VM 게스트", "vCenter 의 IP 주소가 10.0.0.10 인데 VM IP 목록",
                     "10.0.0.10 IP 의 vCenter 에 있는 VM 게스트", "vmk IP 192.168.110.18 호스트의 VM 아이피", "NSX 매니저 IP 10.0.0.20 VM 게스트"):
            self.assertEqual(VC.guest_ips_asked(text), [], text)
        for text in ("VM IP 가 10.9.9.9 인 것", "게스트 IP 10.9.9.9", "가상 머신 아이피 10.9.9.9"):
            self.assertEqual(VC.guest_ips_asked(text), [ipaddress.ip_address("10.9.9.9")], text)

    def test_what_is_not_an_address(self):
        for text in ("VM 게스트 IP 목록", "IP 999.1.1.1 인 VM", "vCenter 8.0.3.00400 의 VM IP", "IP 1.2.3.4.5", "IP 10.0.0 대역",
                     "IP 10.0.0.5/99", "IP 10.9.9.9~10.9.9.1 인 VM"):
            self.assertEqual(VC.guest_ips_asked(text), [], text)

    def test_one_that_is_no_address_is_part_of_all_or_nothing(self):
        # P3-1: "999.1.1.1, 10.9.8.7 인 VM 1대" named an address nothing was filtered by.
        for text in ("IP 가 999.1.1.1 이나 10.9.8.7 인 VM", "IP 10.9.8.7 랑 10.9.0.0/33 인 VM", "IP 10.9.9.9~10.9.9.1 이나 10.9.8.7 인 VM"):
            self.assertEqual(VC.guest_ips_asked(text), [], text)

    def test_a_version_is_no_address(self):
        # P3-2
        for text in ("버전 8.0.3.0 인 VM IP 목록", "version 8.0.3.0 인 VM IP", "빌드 8.0.3.0 인 VM 게스트 IP", "버전이 8.0.3.0 인 VM IP 목록"):
            self.assertEqual(VC.guest_ips_asked(text), [], text)

    def test_another_machines_address_is_not_the_vms(self):
        # #1076 review P2: ten sentences lost their list to "no VM with that address".
        for text in ("vCenter 10.0.0.10 의 VM IP 목록", "vcenter 192.168.201.10 에서 VM guest IP 목록 알려줘",
                     "VM hostname 과 ip 보여줘 (vCenter 10.0.0.10)", "https://10.0.0.10/ui 에서 보이는 VM IP",
                     "esx08(192.168.110.18) 의 VM IP", "192.168.110.18 호스트에 있는 VM 아이피 보여줘",
                     "10.0.0.1 게이트웨이 쓰는 VM IP", "DNS 8.8.8.8 설정된 VM 게스트", "NTP 서버 10.0.0.2 쓰는 VM guest",
                     "서브넷 마스크 255.255.255.0 인 VM 게스트 IP", "esx08(192.168.110.18) 의 VM Tools 상태와 IP"):
            self.assertEqual(VC.guest_ips_asked(text), [], text)

    def test_an_address_turned_down_keeps_the_whole_list(self):
        for text in ("아이피 10.0.0.5 말고 다른 VM", "IP 가 10.0.0.5 가 아닌 VM", "IP 10.0.0.0/24 대역 제외", "IP 10.0.0.5 빼고 게스트",
                     "IP 10.0.0.5 외 나머지 VM"):
            self.assertEqual(VC.guest_ips_asked(text), [], text)
        # "외부" is not "외": the address still counts when a using word follows it.
        self.assertEqual(VC.guest_ips_asked("IP 10.0.0.5 외부 접속 VM"), [ipaddress.ip_address("10.0.0.5")])


class TestTheAnswer(unittest.TestCase):
    """The guest table. "IP 가 10.9.9.9 인 VM 찾아줘", one address and a word that asks, is ip_owner's since 12-24 (test_ip_owner_1224): the hosts'
    vmks and every guest address, not the primary one alone. Without such a word it is this table still, which the gateway asks for."""

    def test_only_the_vm_with_that_address(self):
        with Addresses() as a:
            out = ask("IP 가 10.9.9.9 인 VM")
            self.assertEqual(names(out), [a.names[0]])
            self.assertEqual(out["matched"], "1 of 188")
            out = ask("아이피 10.9.8.7 쓰는 VM")
            self.assertEqual(names(out), [a.names[1]])

    def test_a_block_and_two_addresses(self):
        with Addresses() as a:
            self.assertEqual(sorted(names(ask("10.9.0.0/16 대역 IP 쓰는 VM"))), sorted(a.names[:2]))
            self.assertEqual(sorted(names(ask("IP 10.9.9.9 랑 192.168.50.20 인 VM"))), sorted([a.names[0], a.names[2]]))

    def test_a_range(self):
        with Addresses(ips=tuple(f"10.9.9.{i}" for i in range(1, 11))) as a:
            self.assertEqual(sorted(names(ask("아이피 10.9.9.5~10.9.9.9 인 VM"))), sorted(a.names[4:9]))
            self.assertEqual(sorted(names(ask("IP 10.9.9.5-7 인 VM"))), sorted(a.names[4:7]))

    def test_joined_to_another_list_the_answer_is_as_it_was(self):
        # Three rounds of review on #1076: the join is not narrowed by the address (see _merge_fleet). What main said.
        with Addresses():
            for text, matched in (("IP 10.77.7.7 인 VM 들의 Tools 상태", None), ("esx08(192.168.110.18) 의 VM Tools 상태와 IP", "47 of 188"),
                                  ("esx09 의 VM 중 IP 10.9.9.9 Tools 상태", "47 of 188")):
                out = ask(text)
                self.assertEqual(out.get("matched"), matched, text)
                self.assertNotIn("0대가 해당", str(out.get("headline")), text)
                self.assertNotIn("찾지 못했습니다", str(out.get("headline")), text)
                self.assertTrue(names(out), text)

    def test_the_first_line_says_what_the_list_was_narrowed_by(self):
        # #1076 review r4: "esx08 에 있는 VM 중 10.9.0.0/24 대역 IP 쓰는 VM" was narrowed by the address alone and said
        # "전체 188대 중 30대가 해당합니다" -- every condition met, over VMs of three hosts.
        import json
        from vcenter_mcp.tools import wire_len
        with Addresses(ips=tuple(f"10.9.0.{i}" for i in range(1, 31))):
            for text, want in (("IP 가 10.9.0.9 인 VM", "전체 188대 중 게스트 대표 주소가 10.9.0.9 인 VM 1대입니다."),
                               ("아이피 10.9.0.5~10.9.0.9 인 VM", "전체 188대 중 게스트 대표 주소가 10.9.0.5~10.9.0.9 안에 있는 VM 5대입니다."),
                               ("esx08 에 있는 VM 중 10.9.0.0/24 대역 IP 쓰는 VM", "전체 188대 중 게스트 대표 주소가 10.9.0.0/24 안에 있는 VM 30대입니다. 그중")):
                out = ask(text)
                self.assertTrue(out["headline"].startswith(want), out["headline"])
                self.assertNotIn("해당합니다", out["headline"], text)
                self.assertNotIn("matched_by", out, text)
            for cap in (1000, 1500, 2000, 2800):                      # the longer line still fits the cap
                svc = demo_dryrun.build(cap)
                out = asyncio.run(svc.query(request="IP 가 10.9.0.0/24 인 VM 찾아줘", limit=20))
                self.assertLessEqual(wire_len(out), cap, cap)
                self.assertIn("게스트 대표 주소가 10.9.0.0/24 안에 있는 VM 30대", out["headline"], cap)
                rest = asyncio.run(svc.query(request="나머지 보여줘", limit=20))
                self.assertIn("게스트 대표 주소가 10.9.0.0/24 안에 있는 VM 30대의", rest["headline"], cap)
                self.assertLessEqual(wire_len(rest), cap, cap)
            self.assertEqual(ask("VM 게스트 IP 목록")["headline"], "전체 188대 중 20대를 표시합니다.")

    def test_another_condition_that_narrowed_it_too_is_counted_apart(self):
        # #1076 review r5: 30 VMs in the block, the powered-off ones among them -- not "the VMs in the block: 10".
        with Addresses(ips=tuple(f"10.9.0.{i}" for i in range(1, 31))):
            whole = ask("IP 가 10.9.0.0/24 인 VM 찾아줘")
            self.assertIn("안에 있는 VM 30대입니다", whole["headline"])
            for text in ("꺼진 VM 중 IP 10.9.0.0/24 대역 VM 게스트", "켜진 VM 중 IP 10.9.0.0/24 대역 VM 게스트"):
                out = ask(text)
                n = int(out["matched"].split()[0])
                if n == 30:
                    continue                                  # this fake has none of that power state in the block
                self.assertIn(f"게스트 대표 주소가 10.9.0.0/24 안에 있는 VM 30대 가운데 문장의 다른 조건에도 맞는 VM {n}대입니다",
                              out["headline"], text)
            counts = {int(ask(t)["matched"].split()[0]) for t in ("꺼진 VM 중 IP 10.9.0.0/24 대역 VM 게스트", "켜진 VM 중 IP 10.9.0.0/24 대역 VM 게스트")}
            self.assertTrue(counts - {30}, "the fake must narrow by power for this test to mean anything")

    def test_no_vm_with_it_is_said_and_is_not_called_none(self):
        with Addresses():
            out = ask("IP 가 10.77.7.7 인 VM")
        self.assertEqual(out["data"], [])
        self.assertIn("게스트 대표 주소가 10.77.7.7 인 VM 을 찾지 못했습니다(VM 188대 확인", out["headline"])
        with Addresses():
            self.assertIn("게스트 대표 주소가 10.77.0.0/16 안에 있는 VM 을 찾지 못했습니다", ask("IP 10.77.0.0/16 대역인 VM")["headline"])
        self.assertIn(", 그중 주소를 읽지 못한 VM 1대)", out["headline"])
        self.assertIn("없다고 단정하지 않습니다", out["headline"])
        self.assertIn("Do not say no VM uses the address", out["note"])

    def test_the_address_given_as_the_name_is_the_address_to_find(self):
        # A's review of #1076, P2: the model lifts the address into `name`, and the REST name lookup answered "no
        # object named 10.9.8.7" over a VM that has it.
        with Addresses() as a:
            out = ask("IP 가 10.9.8.7 인 VM", name="10.9.8.7")
            self.assertEqual(names(out), [a.names[1]])
            self.assertIn("게스트 대표 주소가 10.9.8.7 인 VM 1대입니다", str(out))
            out = ask("IP 가 10.1.2.3 인 VM", name="10.1.2.3")
            self.assertIn("찾지 못했습니다", str(out))
            self.assertNotIn("이름의 객체가 없습니다", str(out))
            out = ask("IP 대역 VM 찾아줘", name="10.9.0.0/16")           # the sentence left it out
            self.assertEqual(sorted(names(out)), sorted(a.names[:2]))
            # Said as another machine's, the answer is what it was.
            was = ask("vCenter 10.0.0.10 의 VM IP 목록", name="10.0.0.10")
            self.assertIn("이름의 객체가 없습니다", str(was))

    def test_an_order_to_switch_it_shows_it_and_says_read_only(self):
        # P3-3: "꺼줘" was read as "the ones that are off" and the VM that has the address came back as 0.
        with Addresses() as a:
            for text in ("IP 가 10.9.8.7 인 VM 전원 꺼줘", "IP 가 10.9.8.7 인 VM 꺼 주세요", "IP 가 10.9.8.7 인 VM 재부팅 해줘",
                         "IP 가 10.9.8.7 인 VM 종료시켜줘"):
                out = ask(text)
                self.assertEqual(names(out), [a.names[1]], text)
                self.assertIn("읽기 전용이라 VM 전원을 켜거나 끄지 않습니다", str(out), text)
                self.assertIn("10.9.8.7 인 VM 1대입니다", str(out), text)
            out = ask("꺼진 VM 중 IP 10.9.0.0/16 대역")                   # a filter word, not an order
            self.assertNotIn("읽기 전용", str(out))
            self.assertIn("가운데 문장의 다른 조건에도 맞는 VM", str(out))
        self.assertNotIn("읽기 전용이라 VM 전원", str(ask("VM 전원 꺼줘 게스트 IP")))      # no address: main's answer

    def test_one_that_is_no_address_is_said_and_no_list_stands_in(self):
        # QA r7 P2: unfiltered, the digits were read as a row count -- "VM 54대를 표시합니다" over VMs without the address.
        with Addresses():
            for text, bad in (("IP 10.1.1.1 이나 10.1.1.256 VM 있어?", "10.1.1.256"), ("IP 10.9.8.7, 300.1.1.1 VM 찾아줘", "300.1.1.1"),
                              ("IP 10.9.8.7 또는 10.9.8.7/33 VM 찾아줘", "10.9.8.7/33"), ("IP 10.1.1.256 VM 있어?", "10.1.1.256")):
                out = ask(text)
                self.assertIn(f"'{bad}' 은(는) IP 주소·대역이 아닙니다", str(out), text)
                self.assertEqual(names(out), [], text)
            # QA r8 P3-2: given as the name too, in the sentence or not.
            for text in ("IP 가 10.1.1.256 인 VM 찾아줘", "VM 게스트 IP 찾아줘"):
                self.assertIn("'10.1.1.256' 은(는) IP 주소·대역이 아닙니다", str(ask(text, name="10.1.1.256")), text)
            # ...and only beside an address word: a version said without "버전" is not told it is no address.
            for text in ("커널 5.15.0.300 인 VM 게스트 정보", "게스트 OS 가 6.1.0.999 인 VM 게스트", "펌웨어 1.2.3.400 쓰는 VM 게스트 목록"):
                self.assertNotIn("주소·대역이 아닙니다", str(ask(text)), text)
            # ...only where it is said as a VM's own: another machine's keeps the list it had.
            self.assertNotIn("주소·대역이 아닙니다", str(ask("vCenter 10.0.0.300 의 VM IP 목록")))

    def test_the_name_rule_is_the_guest_querys_only_and_a_particle_is_no_version(self):
        with Addresses() as a:
            # QA r8 P3: a leading zero is the same address; "vMotion 해줘" ends in "on" and is no power order.
            self.assertEqual(names(ask("IP 10.9.8.07 인 VM")), [a.names[1]])
            out = ask("IP 가 10.9.8.7 인 VM vMotion 해줘")
            self.assertEqual(names(out), [a.names[1]])
            self.assertNotIn("읽기 전용이라 VM 전원", str(out))
            self.assertIn("읽기 전용이라 VM 전원", str(ask("IP 가 10.9.8.7 인 VM 전원 off 해줘")))
            out = ask("IP 10.9.9.9 인 VM 의 스냅샷", name="10.9.9.9")            # joined to another list: as it was (r3)
            self.assertNotIn("게스트 대표 주소", str(out))
            # QA r7 P3-1: the particle is the version words' alone -- "서버가 10.9.9.9 인 VM" is the VM again.
            self.assertEqual(names(ask("서버가 10.9.9.9 인 VM 게스트")), [a.names[0]])
            for text in ("IP 가 10.9.8.7 인 VM 전원 꺼버려", "IP 가 10.9.8.7 인 VM 전원 꺼 줄 수 있어?", "IP 가 10.9.8.7 인 VM 셧다운 해줘"):
                out = ask(text)
                self.assertEqual(names(out), [a.names[1]], text)
                self.assertIn("읽기 전용이라 VM 전원", str(out), text)

    def test_sentences_without_an_address_are_as_before(self):
        base = ask("VM 게스트 IP 목록")
        self.assertEqual(base["showing"], "20 of 188")
        with Addresses():
            for text in ("VM 게스트 IP 목록", "아이피 10.9.9.9 말고 다른 VM"):
                self.assertEqual(ask(text)["showing"], "20 of 188", text)
            # "IP 999.1.1.1 인 VM" was the whole list here until r7: it is told it is no address (above).
            self.assertIn("'999.1.1.1' 은(는) IP 주소·대역이 아닙니다", str(ask("IP 999.1.1.1 인 VM")))


if __name__ == "__main__":
    unittest.main()
