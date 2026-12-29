"""VMs by guest address, what #1076 left (#1077, #953 C-01..C-04).

- #1077 / C-05: the digits of an address were a row count -- "꺼진 VM 중 IP 10.0.0.0/24 대역 … 이름순 상위 5개" said "상위
  24대를 요청하셨지만", "… 꺼진 것 5개만" showed 24 rows, "IP 10.0.0.5 VM 3대" showed 5.
- C-04: "전원 on 인 VM 중 IP 10.9.0.0/16 대역" kept the powered-off VMs ("on" was no power word).
- C-01: "10.9.9.9 VM 상태" with name=10.9.9.9 answered "'10.9.9.9' 이라는 이름의 객체가 없습니다".
- C-02: "vCenter 의 VM IP 목록" with name=10.0.0.10 answered "no VM has 10.0.0.10".
- C-03: under a block's answer, "꺼져 있는 VM만 보여줘" listed every powered-off VM of the vCenter.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vm_address_953
"""
import asyncio
import os
import re
import types
import unittest

import demo_dryrun
from test_vm_by_ip import Addresses, names
from vcenter_mcp import followup
from vcenter_mcp import vim_client as VC
from vcenter_mcp import tools as T
from vcenter_mcp.tools import row_count


def ask(text, name="", cap=2800):
    return asyncio.run(demo_dryrun.build(cap).query(request=text, name=name, limit=20))


class TestTheCountIsNotTheAddress(unittest.TestCase):
    """#1077: the form is digits glued to an address -- a prefix after "/", an octet after ".", and 대 of 대역."""

    NOT_A_COUNT = ("꺼진 VM 중 IP 10.0.0.0/24 대역 VM 게스트", "IP 10.0.0.0/24 대역 VM", "IP 10.0.0.0/24대역 VM",
                   "IP 10.0.0.0/24 VM 게스트", "10.9.0.0/16 대역 IP 쓰는 VM", "IP 10.0.0.5 VM 게스트", "IP 10.0.0.5대 VM",
                   "IP 10.9.9.5-7 VM", "192.168.50.0/24 에 있는 VM 아이피 목록", "VM 대역 24 대역폭")
    COUNTS = (("VM 목록 10개", 10), ("VM 24대 보여줘", 24), ("IP 10.0.0.5 VM 3대 게스트", 3),
              ("IP 10.0.0.0/24 대역 VM 게스트 5개만", 5), ("IP 10.0.0.0/24 대역 VM 중 꺼진 것 5개만", 5),
              ("호스트 3 hosts", 3), ("VM 7 vms", 7))

    def test_the_page_size(self):
        for text in self.NOT_A_COUNT:
            with self.subTest(text):
                self.assertEqual(T.infer_sort_top(text, "", 0), ("", 0))
        for text, n in self.COUNTS:
            with self.subTest(text):
                self.assertEqual(T.infer_sort_top(text, "", 0)[1], n)
        self.assertEqual(T.infer_sort_top("esx09 VM 목록", "", 0), ("", 0))           # a name's digits, as before

    def test_the_top_n(self):
        for text, n in (("꺼진 VM 중 IP 10.0.0.0/24 대역 VM 이름순 상위 5개", 5), ("IP 10.0.0.0/24 대역 VM 중 메모리 가장 큰 3대", 3),
                        ("IP 10.0.0.5 VM 중 메모리 가장 큰 2대", 2), ("메모리 가장 큰 VM 24대", 24)):
            with self.subTest(text):
                self.assertEqual(T.infer_sort_top(text, "", 0)[1], n)
                self.assertEqual(followup.asked_top(text), n)
        for text in ("IP 10.0.0.0/24 대역 VM 중 가장 큰 것", "IP 10.0.0.0/24 대역 최대 메모리 VM"):
            with self.subTest(text):
                self.assertEqual(followup.asked_top(text), 0)
        self.assertEqual(followup.asked_top("가장 큰 VM 상위 5개"), 5)
        self.assertEqual(followup.asked_top("top 24 VMs"), 24)

    def test_the_answer(self):
        out = ask("꺼진 VM 중 IP 10.0.0.0/24 대역 VM 게스트 이름순 상위 5개")
        self.assertNotIn("24대", out["headline"])
        self.assertNotIn("요청하셨지만", out["headline"])
        self.assertIn("그중 5대를 표시합니다", out["headline"])
        self.assertEqual(len(names(out)), 5)
        out = ask("IP 10.0.0.0/24 대역 VM 중 꺼진 것 5개만")
        self.assertEqual(len(names(out)), 5)
        self.assertEqual(len(names(ask("IP 10.0.0.0/24 대역 VM 게스트"))), 20)                   # the default page
        self.assertEqual(len(names(ask("IP 10.0.0.5 VM 3대 게스트"))), 3)


class TestPowerSaidInEnglish(unittest.TestCase):
    """C-04: 전원/power + on/off, then only the state of the VMs listed -- an allow-list."""

    ROWS = [{"name": "a", "power_state": "POWERED_ON"}, {"name": "b", "power_state": "POWERED_OFF"},
            {"name": "c", "power_state": "POWERED_ON"}]
    ON = ("전원 on 인 VM 중 IP 10.9.0.0/16 대역", "전원 on 인 VM 목록", "전원 ON 인 VM", "전원이 on 인 VM", "전원 상태 on 인 VM",
          "전원 상태가 on 인 VM", "전원 on 된 것만", "power on VMs", "Power-on VM 목록", "전원 on VM 만", "전원 on 상태인 가상 머신",
          "전원 on 만", "전원 on 만 보여줘")                                           # #1141 QA m4: 만 alone
    OFF = ("전원 off 인 VM 목록", "전원 OFF 상태인 VM", "power off VMs", "전원 off 인 것")
    MAIN = ("전원 on 아닌 VM 목록", "전원 on 인 VM 말고 목록", "전원 off 인 VM 빼고", "VM 전원 on 해줘", "전원 on 해주세요",
            "전원 on 하면 영향 있어?", "전원 online VM", "전원 onboard VM", "power only VMs", "전원 off 가 아닌 VM",
            "전원 on 이유", "전원 정책 on 인 VM",
            "전원 on 인 VM 외", "전원 on 인 VM 이외",                              # #1141 QA m5
            # #1141 QA R3: a negation anywhere in the sentence (checklist rows 1 and 12), before or after
            "not power on VM 목록", "power on VM 아님 목록", "power on VMs except web", "전원 on 인 VM 은 제외하고 목록",
            "전원 on 인 VM 말고 나머지", "VMs that are not power on VMs", "전원 off 인 VM 은 아니고 목록")

    def test_the_filter(self):
        for text in self.ON:
            with self.subTest(text):
                self.assertEqual([r["name"] for r in T.power_filter(self.ROWS, text)], ["a", "c"])
        for text in self.OFF:
            with self.subTest(text):
                self.assertEqual([r["name"] for r in T.power_filter(self.ROWS, text)], ["b"])
        for text in self.MAIN:
            with self.subTest(text):
                self.assertEqual(T.power_filter(self.ROWS, text), self.ROWS)
        # The Korean words read as before, the English on/off beside them changes nothing.
        self.assertEqual([r["name"] for r in T.power_filter(self.ROWS, "꺼진 VM 목록")], ["b"])
        self.assertEqual([r["name"] for r in T.power_filter(self.ROWS, "켜진 VM 목록")], ["a", "c"])

    def test_the_answer(self):
        on = ask("전원 on 인 VM 중 IP 10.0.0.0/16 대역")
        same = ask("켜진 VM 중 IP 10.0.0.0/16 대역")
        self.assertEqual(on["matched"], same["matched"])
        self.assertNotEqual(on["matched"], "188 of 188")
        self.assertEqual(ask("전원 off 인 VM 목록").get("matched"), ask("꺼진 VM 목록").get("matched"))


class TestAnAddressForAName(unittest.TestCase):
    """C-01: the model put the address in `name`, the sentence is no guest query. #1141 QA R1·R2: the whole sentence is the
    address beside the VM word and what the guest table answers -- nothing inserted to make it so."""

    TAKES = (("10.9.9.9 VM 상태", "IP 가 10.9.9.9 인 VM 상태"), ("VM 10.0.0.5 상태 알려줘", "IP 가 10.0.0.5 인 VM 상태 알려줘"),
             ("vm 10.0.0.5 정보", "IP 가 10.0.0.5 인 VM 정보"), ("10.0.0.5 가상머신", "IP 가 10.0.0.5 인 VM"),
             ("10.0.0.5 가상 머신 상태", "IP 가 10.0.0.5 인 VM 상태"), ("10.9.9.9 VM 정보 알려줘", "IP 가 10.9.9.9 인 VM 정보 알려줘"),
             ("10.9.9.9 VM 어디야", "IP 가 10.9.9.9 인 VM 어디야"), ("10.9.9.9 VM 이름 뭐야", "IP 가 10.9.9.9 인 VM 이름 뭐야"),
             ("10.9.9.9 VM 의 IP 주소 알려줘", "IP 가 10.9.9.9 인 VM 의 IP 주소 알려줘"), ("10.9.9.9 VM 찾아줘", "IP 가 10.9.9.9 인 VM 찾아줘"),
             ("10.9.9.9 VM 상태?", "IP 가 10.9.9.9 인 VM 상태?"), ("10.9.9.9 VM OS 알려줘", "IP 가 10.9.9.9 인 VM OS 알려줘"),
             ("10.9.9.9 VM hostname", "IP 가 10.9.9.9 인 VM hostname"), ("10.9.9.9 VM 상태 좀 알려줘", "IP 가 10.9.9.9 인 VM 상태 좀 알려줘"),
             ("10.9.9.9 VM 게스트 정보", "IP 가 10.9.9.9 인 VM 게스트 정보"), ("10.9.0.0/24 VM 상태", "IP 가 10.9.0.0/24 인 VM 상태"),
             ("10.0.0.5 VM 전원 꺼줘", "IP 가 10.0.0.5 인 VM 전원 꺼줘"))
    # R1: another machine's address -- a place, a role the code has no word for, a name glued to it.
    ANOTHER = ("10.0.0.21 에 있는 VM 상태", "10.0.0.21 에서 도는 VM 상태", "10.0.0.21 위의 VM 상태", "10.0.0.21 의 VM 상태",
               "192.168.110.18 에 있는 VM 상태", "VIP 10.0.0.40 VM 상태", "NFS 10.0.0.50 마운트한 VM", "esx-10.0.0.21 의 VM 상태",
               "vCenter 10.0.0.10 의 VM 상태", "esxi 10.0.0.21 의 VM 상태", "DNS 10.0.0.1 의 VM 상태", "Edge 10.0.0.30 VM 상태",
               "NSX 매니저 10.0.0.20 의 VM", "게이트웨이 10.0.0.1 의 VM 상태", "호스트: 10.0.0.21, VM 상태", "vCenter VM 10.0.0.10 상태",
               "로드밸런서 VIP 10.0.0.40 뒤 VM 상태", "AD 10.0.0.2 VM 상태")   # AD: no form tells it from VIP (docstring)
    # R2: a subject the guest table does not answer; a negation or a question about it; a second clause.
    SUBJECT = ("10.9.9.9 VM 이벤트", "10.9.9.9 VM 설정", "10.0.0.5 VM 디스크", "10.9.9.9 VM 스냅샷", "10.9.9.9 VM 성능",
               "10.0.0.5 VM 아니야? 상태", "10.9.9.9 아닌 VM 상태", "10.9.9.9 말고 VM 상태", "10.9.9.9 VM 상태 말고 스냅샷",
               "10.9.9.9 VM 상태 이상해", "10.9.9.9 VM 상태가 왜 이래", "10.9.9.9 VM 상태 그리고 스냅샷", "10.9.9.9 상태", "VM 상태",
               "10.9.9.9 VM 전원 꺼줘 그리고 스냅샷 보여줘", "10.9.9.9 VM 전원 꺼줘 말고 상태")

    def test_the_sentence(self):
        for text, said in self.TAKES:
            name = said.split()[2]
            with self.subTest(text):
                self.assertEqual(T.vm_address_sentence(text, name), said)
        for text in self.ANOTHER + self.SUBJECT:
            name = next((w.strip(",:") for w in text.replace("esx-", "esx- ").split() if w[:1].isdigit()), "10.9.9.9")
            with self.subTest(text, name=name):
                self.assertEqual(T.vm_address_sentence(text, name), "")
        for text, name in (("999.9.9.9 VM 상태", "999.9.9.9"), ("10.9.9.9 VM 상태", "10.9.9"), ("bvx-testvm01 VM 상태", "bvx-testvm01"),
                           ("10.9.9.9 VM 상태", "10.9.9.8")):
            with self.subTest(text, name=name):
                self.assertEqual(T.vm_address_sentence(text, name), "")

    def test_only_when_the_guest_table_answers_it(self):
        # #1141 QA m10: another sweep first for the rewritten sentence answers something else again -- keep main's answer.
        from unittest import mock
        other = types.SimpleNamespace(key="vm_snapshots")
        guest = next(q for q in VC.FLEET_QUERIES if q.key == "vm_guest")
        with mock.patch.object(T, "match_fleet_queries", return_value=[other, guest]):
            self.assertEqual(T.vm_address_sentence("10.9.9.9 VM 상태", "10.9.9.9"), "")
        with mock.patch.object(T, "match_fleet_queries", return_value=[]):
            self.assertEqual(T.vm_address_sentence("10.9.9.9 VM 상태", "10.9.9.9"), "")
        for text, said in self.TAKES:                                 # and the real routing takes every one to it
            with self.subTest(text):
                self.assertEqual(VC.match_fleet_queries(said)[0].key, "vm_guest")

    def test_the_vm_with_it(self):
        with Addresses() as a:
            out = ask("10.9.9.9 VM 상태", name="10.9.9.9")
            self.assertEqual(names(out), [a.names[0]])
            self.assertNotIn("error", out)
            out = ask("10.77.7.7 VM 상태", name="10.77.7.7")
            self.assertEqual(out["data"], [])
            self.assertIn("게스트 대표 주소가 10.77.7.7 인 VM 을 찾지 못했습니다", out["headline"])
            self.assertIn("단정하지 않습니다", out["headline"])
            out = ask("10.9.9.9 VM 전원 꺼줘", name="10.9.9.9")
            self.assertEqual(names(out), [a.names[0]])
            self.assertIn("읽기 전용", out["headline"])

    def test_the_others_keep_the_answer(self):
        # "VIP 10.0.0.40 VM 상태" is looked for by its address since #953 C-13 (test_plain_ask_953).
        with Addresses():
            for text, name in (("vCenter 10.0.0.10 의 VM 상태", "10.0.0.10"), ("DNS 10.0.0.1 의 VM 상태", "10.0.0.1"),
                               ("10.9.9.9 아닌 VM 상태", "10.9.9.9"), ("10.0.0.21 에 있는 VM 상태", "10.0.0.21"),
                               ("로드밸런서 VIP 10.0.0.40 뒤 VM 상태", "10.0.0.40"), ("10.9.9.9 VM 이벤트", "10.9.9.9"),
                               ("10.9.9.9 VM 설정", "10.9.9.9")):
                with self.subTest(text):
                    out = ask(text, name=name)
                    self.assertNotIn("게스트 대표 주소가", str(out.get("headline")))
            # A host's address is looked for among the hosts' vmks since 12-24 (test_vm_addr_1224).
            self.assertIn("이 주소(10.0.0.21)의 호스트를 찾지 못했습니다", ask("10.0.0.21 에 있는 VM 상태", name="10.0.0.21")["headline"])
            for text, name in (("로드밸런서 VIP 10.0.0.40 뒤 VM 상태", "10.0.0.40"),):
                with self.subTest(text):
                    out = ask(text, name=name)
                    self.assertEqual(out.get("error"), "not_found")
                    self.assertIn(f"'{name}' 이라는 이름의 객체가 없습니다", out["headline"])


class TestTheVcentersAddress(unittest.TestCase):
    """C-02: "vCenter 의 VM IP 목록" with name=10.0.0.10."""

    def test_the_whole_list_and_why(self):
        with Addresses():
            whole = ask("vCenter 의 VM IP 목록")
            out = ask("vCenter 의 VM IP 목록", name="10.0.0.10")
            self.assertEqual(names(out), names(whole))
            self.assertIn("'10.0.0.10' 은(는) VM 의 게스트 주소로 읽지 않았습니다", out["headline"])
            for text in ("vcenter 전체 VM 아이피", "vCenter 에 있는 VM 게스트 IP", "VCSA 의 가상 머신 IP 목록"):
                with self.subTest(text):
                    self.assertIn("게스트 주소로 읽지 않았습니다", ask(text, name="10.0.0.10")["headline"])

    def test_without_the_vcenter_the_address_is_a_vms(self):
        # Kept as #1076 made it: an address the sentence leaves out is looked for as a VM's.
        with Addresses() as a:
            self.assertIn("게스트 대표 주소가 10.0.0.10 인 VM 을 찾지 못했습니다", ask("VM IP 목록", name="10.0.0.10")["headline"])
            self.assertEqual(names(ask("VM IP 목록", name="10.9.9.9")), [a.names[0]])
            for text in ("vCenter 이름 VM 게스트 IP", "vCenter 버전 VM 게스트 IP", "vCenter 알람 VM IP"):
                with self.subTest(text):
                    self.assertNotIn("게스트 주소로 읽지 않았습니다", str(ask(text, name="10.0.0.10").get("headline")))
            self.assertIn("게스트 대표 주소가 10.0.0.10 인 VM 을 찾지 못했습니다",
                          ask("vCenter 이름 VM 게스트 IP", name="10.0.0.10")["headline"])

    def test_it_fits(self):
        from vcenter_mcp.tools import wire_len
        # With and without a count: a top-N answer has no cut note, and the line must find its room the same way.
        for cap in range(1000, 2900, 100):
            for count in ("", " 10개", " 15개"):
                with self.subTest(cap=cap, count=count):
                    out = ask("vCenter 의 VM IP 목록" + count, name="10.0.0.10", cap=cap)
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertIn("게스트 주소로 읽지 않았습니다", out["headline"])


class TestTheOffOfferUnderABlock(unittest.TestCase):
    """C-03: under a block or a range, the powered-off offer is kept to it."""

    def test_the_offer(self):
        chips = ["나머지 보여줘", T._OFF_CHIP]
        self.assertEqual(T._guest_block_chips("IP 10.9.0.0/24 대역 VM 게스트", chips),
                         ["나머지 보여줘", "IP 10.9.0.0/24 안에 있는 VM 중 꺼진 VM만 보여줘"])
        self.assertEqual(T._guest_block_chips("아이피 10.9.9.5~10.9.9.9 인 VM", chips)[1],
                         "IP 10.9.9.5~10.9.9.9 안에 있는 VM 중 꺼진 VM만 보여줘")
        for text in ("IP 가 10.9.9.9 인 VM 찾아줘",                                    # one address
                     "꺼진 VM 중 IP 10.9.0.0/24 대역 VM 게스트", "켜진 VM 중 IP 10.9.0.0/24 대역 VM 게스트",
                     "전원 on 인 VM 중 IP 10.9.0.0/24 대역"):                           # narrowed by power already
            with self.subTest(text):
                self.assertEqual(T._guest_block_chips(text, chips), chips)

    def test_pressed_it_stays_in_the_block(self):
        with Addresses(ips=tuple(f"10.9.0.{i}" for i in range(1, 31))):
            out = ask("IP 10.9.0.0/24 대역 VM 게스트")
            chip = next(q for q in out["next"] if "꺼진" in q)
            self.assertEqual(chip, "IP 10.9.0.0/24 안에 있는 VM 중 꺼진 VM만 보여줘")
            pressed = ask(chip)
            same = ask("꺼진 VM 중 IP 10.9.0.0/24 대역 VM 게스트")
            self.assertEqual(pressed["matched"], same["matched"])
            self.assertIn("10.9.0.0/24 안에 있는 VM 30대 가운데", pressed["headline"])
            self.assertNotIn(T._OFF_CHIP, out["next"])

    def test_the_whole_list_keeps_its_offer(self):
        self.assertIn(T._OFF_CHIP, ask("VM 게스트 IP 목록")["next"])


if __name__ == "__main__":
    unittest.main()


class TestTheCopiesOfTheTopN(unittest.TestCase):
    """#1141 QA: vcenter-mcp's followup._TOP_ASK and nsx-mcp's copy are one rule. Read as text, so this server's tests need
    no nsx_mcp on their path."""

    def test_the_two_patterns_are_the_same(self):
        here = os.path.dirname(os.path.abspath(__file__))
        nsx = os.path.join(here, "..", "..", "nsx-mcp", "src", "nsx_mcp", "followup.py")
        with open(nsx, encoding="utf-8") as handle:
            text = handle.read()
        found = re.search(r"^_TOP_ASK = re\.compile\(\s*(r\"[^\n]*\")", text, re.M)
        self.assertIsNotNone(found, "nsx-mcp's _TOP_ASK is not where it was")
        self.assertEqual(eval(found.group(1)), followup._TOP_ASK.pattern)          # noqa: S307 - a raw string literal
        self.assertEqual(followup._TOP_ASK.flags & re.I, re.I)


class TestNoAnswerGoesOverTheCap(unittest.TestCase):
    """#1141 QA R4: the chips and the cut note were added after the fit and went over the cap (1200~2400). Measured as the
    query's result with its first line (slim_result adds it). Below 1000 the one-row table, its cut note and the envelope
    are already more than the cap on main for every guest answer ("VM 게스트 IP 목록" 794 at 600): that floor is the fit's
    300-character minimum for the data, not this change, and the answers here must not go past main's own floor."""

    SENTENCES = (("IP 10.0.0.0/24 대역 VM 게스트", ""), ("켜진 VM 중 IP 10.0.0.0/24 대역", ""), ("꺼진 VM 중 IP 10.0.0.0/24 대역", ""),
                 ("전원 on 인 VM 중 IP 10.0.0.0/24 대역", ""), ("IP 10.0.0.1~10.0.0.50 VM 보여줘", ""), ("IP 10.0.0.0/16 대역 VM", ""),
                 ("IP 10.0.0.0/24 안에 있는 VM 보여줘", ""), ("vCenter 의 VM IP 목록", "10.0.0.10"), ("10.9.9.9 VM 상태", "10.9.9.9"))

    def test_from_600_to_2800(self):
        from vcenter_mcp.tools import korean_headline, slim_result, wire_len
        import copy
        for cap in range(600, 2801, 100):
            for text, name in self.SENTENCES:
                with self.subTest(cap=cap, text=text):
                    out = ask(text, name=name, cap=cap)
                    raw = wire_len(dict(out, headline=out.get("headline") or korean_headline(out)))
                    sent = wire_len(slim_result(copy.deepcopy(out)))
                    if cap >= 1000:
                        self.assertLessEqual(raw, cap)
                        self.assertLessEqual(sent, cap)
                    else:                                                        # within the cap, or the one-row floor
                        self.assertTrue(raw <= cap or row_count(out.get("data")) <= 1, (raw, row_count(out.get("data"))))
