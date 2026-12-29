"""How many there are, whether a number is right, and the VMs of one guest OS (#1136, #1137, #1147).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_vm_counts
"""
import asyncio
import dataclasses
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import demo_dryrun as D                                          # noqa: E402
from vcenter_mcp import tools, vm_counts as V                    # noqa: E402
from vcenter_mcp.turn_memory import CONTEXT_BOX, ContextBox  # noqa: E402
from vcenter_mcp.tools import infer_sort_top, slim_result, wire_len     # noqa: E402

COUNTS = {
    "vm": ("지금 vcenter 에 vm 몇 개 있어?", "VM 몇 대야?", "전체 VM 수 알려줘", "VM 총 몇 대인지 알려줘", "우리 환경에 VM이 총 몇 대나 있어?",
           "가상머신 몇 대 있나요?", "vm수는?", "VM이 얼마나 있어?", "how many VMs are there?", "number of vms"),
    "host": ("호스트 몇 대야?", "ESXi 호스트 몇 대 있어?", "ESXi 서버 몇 대야?", "esxi 몇 대야?", "how many hosts are there?"),
    "datastore": ("데이터스토어 몇 개 있어?", "how many datastores", "how many datastores do we have?"),
    "network": ("네트워크 몇 개야?",), "cluster": ("클러스터 몇 개야?",)}
CONFIRMS = {("vm", 134): ("그래서 내가 vm 총 134대가 있다는거지?", "VM 이 총 134대 맞아?", "그럼 VM 이 134대야?", "그러니까 VM 이 134대라는 거지?",
                          "VM 총 134대 있는 거 맞아?", "134대의 VM 이 있는 거지?", "VM 이 134대인가요?", "VM 134대 맞나요?", "VM 이 총 134대입니까?",
                          "so we have 134 vms, right?", "are there 134 vms?"),
            ("host", 4): ("그럼 호스트가 4대야?",), ("datastore", 6): ("데이터스토어가 6개라는 거죠?",),
            ("", 134): ("그래서 내가 총 134대가 있다는거지?", "총 134대라는 거지?", "총 134대 맞지?", "134대가 전부야?"),
            ("", 1034): ("전체 1,034대라는 거지?",)}
GUESTS = {("Windows", ""): ("우리 인프라에 있는 vm 들 중에 guest os 가 windows인건 몇개야", "윈도우 VM 목록", "윈도우 쓰는 VM 뭐 있어?", "list windows vms",
                            "which vms are running windows?", "게스트 운영체제가 윈도우인 가상머신 개수", "게스트 OS 가 Windows 인 VM 보여줘"),
          ("Linux", ""): ("리눅스 VM 몇 대야?", "게스트 OS가 리눅스인 VM 보여줘", "리눅스 서버 목록 보여줘", "리눅스 VM 5개만 보여줘"),
          ("Ubuntu", ""): ("우분투 VM 보여줘", "ubuntu linux vm 목록"), ("Ubuntu", "22.04"): ("Ubuntu 22.04 VM 몇 대야?",),
          ("Photon OS", ""): ("Photon OS VM 목록",), ("Red Hat", "9"): ("RHEL 9 VM 목록", "RHEL9 VM 상태"),
          ("Windows Server", "2022"): ("윈도우 서버 2022 VM 있어?",), ("ESXi", ""): ("중첩 ESXi VM 목록", "게스트 OS가 ESXi인 VM 몇 대야?")}
LEFT_OUT = {"ESXi": ("ESXi 중첩 VM 빼고 VM 수",),
            "Windows": ("윈도우 아닌 VM 몇 대야", "윈도우 말고 다른 VM 보여줘", "non-windows vms", "윈도우 안 깔린 VM 몇 대야?", "윈도우 안 쓰는 VM 몇 대야?",
                        "윈도우가 설치되지 않은 VM"),
            "Linux": ("리눅스 안 돌리는 VM 목록",)}
# "안" turns the word behind it round (QA r1 P2-1); "환경 안에" does not.
POWERS = {"on": ("켜져 있는 리눅스 VM 몇 대야?", "안 꺼진 리눅스 VM", "꺼지지 않은 윈도우 VM", "실행 중인 윈도우 VM", "꺼진 VM 빼고 윈도우 VM 목록", "linux vms powered on"),
          "off": ("윈도우 VM 중 꺼진 것", "안 켜진 윈도우 VM 목록", "켜져 있지 않은 리눅스 VM", "windows vms turned off", "종료된 윈도우 VM"),
          "": ("우리 환경 안에 윈도우 VM 몇 대야?", "윈도우 VM 목록")}
# Another word in it: the sentence keeps the route it had.
NOT_READ = ("esx08 에 VM 몇 대 있어?", "호스트별 VM 몇 대야?", "스냅샷 있는 VM 몇 대야?", "Tools 안 깔린 VM 몇 대야?", "CPU 8개 이상 VM 몇 대야?",
            "ks-mgmt-cl01 에 VM 몇 대야?", "VM 몇 대 더 올릴 수 있어?", "켜진 VM과 꺼진 VM 대수", "게스트 OS별 VM 수", "VM 게스트 OS 목록",
            "Windows 포함 VM 보여줘", "win-01 VM 상태", "sc-ubuntu-01 VM 상태", "윈도우 서버에 로그 에이전트 설치하려면?", "윈도우랑 리눅스 VM 몇 대야?", "켜진 VM, 꺼진 VM 몇 대야?",
            "어제 VM 이 몇 대였어?", "VM 이 왜 134대야?", "리눅스 VM 에 Tools 설치 방법", "ESXi 에 VM 몇 대야?", "클러스터에 호스트가 몇 대인지",
            "윈도우 못 쓰는 VM", "윈도우 안 VM 몇 대야?", "windows vms not powered on", "VM 이 안 되는 이유", "VM 수가 가장 많은 호스트", "포트그룹 몇 개야?", "리눅스가 뭐야?", "MTU 9000 맞아?", "9000 맞아?", "알림 5개야?", "")
# A number of rows, as before.
ROWS = (("VM 5개 보여줘", 5), ("VM 10대만 보여줘", 10), ("VM 목록 10개", 10), ("CPU 낮은 VM 5개 있어?", 5), ("리눅스 VM 5개만 보여줘", 5),
        ("RHEL 9 VM 목록", 0), ("RHEL 9 VM 5개만 보여줘", 5))


class TestTheSentence(unittest.TestCase):
    def test_counts(self):
        for kind, sentences in COUNTS.items():
            for q in sentences:
                self.assertEqual(V.asked(q), V.Asked(V.COUNT, kind), q)

    def test_a_number_to_confirm_is_no_number_of_rows(self):
        for (kind, said), sentences in CONFIRMS.items():
            for q in sentences:
                self.assertEqual(V.asked(q), V.Asked(V.CONFIRM, kind, said=said), q)
                self.assertEqual(infer_sort_top(q, "", 0), ("", 0), q)
        self.assertEqual(infer_sort_top("esx08 에 VM 이 47대 맞지?", "", 0), ("", 0))      # its route stays, without a cut at 47
        for q, rows in ROWS:
            self.assertEqual(infer_sort_top(q, "", 0)[1], rows, q)
            self.assertFalse(V.asks_if_right(q), q)

    def test_the_guest_os(self):
        for (label, version), sentences in GUESTS.items():
            for q in sentences:
                ask = V.asked(q)
                self.assertEqual((ask.system.label, ask.version, ask.left_out, ask.kind), (label, version, False, "vm"), q)
        for label, sentences in LEFT_OUT.items():
            for q in sentences:
                self.assertEqual((V.asked(q).system.label, V.asked(q).left_out), (label, True), q)
        for power, sentences in POWERS.items():
            for q in sentences:
                self.assertEqual((V.asked(q).power, V.asked(q).left_out), (power, False), q)

    def test_a_version(self):
        for name, version, verdict in (
                ("Ubuntu 22.04.4 LTS", "22.04", True), ("Ubuntu 22.04.4 LTS", "24.04", False), ("Ubuntu Linux (64-bit)", "22.04", None),
                ("VMware ESXi 9.0 or later", "9", True), ("CentOS 7 (64-bit)", "7", True), ("CentOS 7 (64-bit)", "8", False),
                # One name for several versions says none of them (QA r1).
                ("CentOS 4/5/6/7 (64-bit)", "5", None), ("CentOS 4/5/6/7 (64-bit)", "8", False), ("CentOS 4/5 or later (64-bit)", "8", None),
                ("Microsoft Windows Server 2019 or later (64-bit)", "2022", None), ("Microsoft Windows Server 2019 or later (64-bit)", "2016", False)):
            self.assertIs(V._of_version(re.sub(r"\(.*", "", name).lower(), version), verdict, (name, version))

    def test_any_other_word_leaves_it(self):
        for q in NOT_READ:
            self.assertIsNone(V.asked(q), q)

    def test_the_sentences_written_here_are_read_back(self):
        for ask in (V.asked(q) for group in (GUESTS, LEFT_OUT) for qs in group.values() for q in qs):
            for power in ("", "on", "off"):
                said = V.asked(f"{V.phrase(ask._replace(power=power))} 보여줘")
                self.assertEqual(said, ask._replace(want=V.LIST, power=power))
                self.assertEqual(V.asked(V.sentence(ask._replace(power=power))), ask._replace(want=V.COUNT, power=power))


# What Tools reports / what the VM is set up with, over and over down the VM list. A VM that is off reports nothing.
SYSTEMS = (("Microsoft Windows Server 2022 (64-bit)",) * 2, ("Microsoft Windows Server 2019 (64-bit)",) * 2,
           ("Ubuntu 22.04.4 LTS", "Ubuntu Linux (64-bit)"), ("Ubuntu Linux (64-bit)",) * 2, ("VMware Photon OS (64-bit)",) * 2,
           ("VMware ESXi 9.0 or later",) * 2, ("Red Hat Enterprise Linux 9 (64-bit)",) * 2, ("", "Other (64-bit)"), ("", ""), ("Microsoft Windows 11 (64-bit)",) * 2)


class Vim(D.Vim):
    async def collect(self, kind, properties):
        rows = await super().collect(kind, properties)
        if any("guestFullName" in p for p in properties):
            for i, r in enumerate(rows):
                told, setting = SYSTEMS[i % len(SYSTEMS)]
                r["guest.guestFullName"] = told if r.get("runtime.powerState") == "poweredOn" else ""
                r["config.guestFullName"] = setting
        return rows


def expected(value, power="", left_out=False):
    """The names of the VMs whose OS (as told, else as set up) matches; and how many of the asked power state have none."""
    names, unknown = [], 0
    for i, v in enumerate(D.VMS):
        on = v["power"] == "POWERED_ON"
        if power and on is not (power == "on"):
            continue
        told, setting = SYSTEMS[i % len(SYSTEMS)]
        name = (told if on else "") or setting
        if name in ("", "Other (64-bit)"):
            unknown += 1
        elif bool(re.search(value, name, re.I)) is not left_out:
            names.append(v["name"])
    return sorted(names, key=str.lower), unknown


def service(cap=20000, **config):
    made = D.build(cap)
    made.vim = Vim()
    made.config = dataclasses.replace(made.config, **config)
    return made


def ask(*questions, cap=20000, limit=200, on=None, **config):
    """The last answer of a conversation."""
    made = on or service(cap, **config)

    async def run():
        out = None
        for q in questions:
            q, more = q if isinstance(q, tuple) else (q, {})
            out = await made.query(request=q, limit=limit, **more)
        return out
    return slim_result(asyncio.run(run()))


def names(answer):
    table = (answer.get("data") or {}).get("table", "") if isinstance(answer.get("data"), dict) else ""
    return [line.split("|")[1].strip() for line in table.split("\n")[2:]]


class TestTheCount(unittest.TestCase):
    def test_the_number_is_the_answer(self):
        for q in COUNTS["vm"] + ("how many vms are powered off?", "꺼진 VM 몇 대야?"):
            answer = ask(q)
            self.assertEqual(answer["headline"], "VM 188대: 켜짐 125, 꺼짐 63.", q)
            self.assertEqual(names(answer), ["POWERED_ON", "POWERED_OFF"], q)
            self.assertNotIn("나머지 보여줘", answer.get("next") or [], q)

    def test_the_other_kinds_say_it_first_and_keep_their_table(self):
        for q in COUNTS["host"]:
            self.assertEqual(ask(q)["headline"], "호스트 4대가 있습니다.", q)
            self.assertEqual(len(names(ask(q))), 4, q)
        for q in COUNTS["datastore"]:
            self.assertEqual(ask(q)["headline"], "데이터스토어 6개가 있습니다.", q)
        self.assertEqual(ask("데이터스토어 몇 개 있어?", limit=2)["headline"], "데이터스토어 6개가 있습니다. 그중 2개를 표시합니다.")
        self.assertEqual(ask("네트워크 몇 개야?")["headline"], "네트워크 5개가 있습니다.")
        self.assertTrue(ask("클러스터 몇 개야?")["headline"].startswith("클러스터 2개 — "))
        self.assertEqual(ask("데이터스토어 목록 보여줘")["headline"], "데이터스토어 6개를 표시합니다.")

    def test_nothing_of_an_older_list_is_read_on(self):
        for before in ("VM 목록 보여줘", "윈도우 VM 목록", "데이터스토어 목록 보여줘"):
            self.assertIn("이어서 보여줄 내용이 없습니다", str(ask(before, "VM 몇 대야?", "나머지 보여줘", limit=2)), before)

    def test_the_ones_that_are_off_of_the_vms_before(self):
        self.assertEqual(ask("VM 목록 보여줘", "꺼진 건 몇 대야?")["headline"], "VM 188대: 켜짐 125, 꺼짐 63.")
        self.assertEqual(ask("VM 목록 보여줘", "꺼진 건 몇 대야?", "총 63대 맞지?")["headline"], "네, 꺼져 있는 VM 63대입니다.")
        self.assertIsNone(re.search("VM", str(ask("호스트 목록 보여줘", "꺼진 것만 보여줘").get("headline"))))


class TestALargeVcenter(unittest.TestCase):
    def test_every_vm_is_counted_and_sorted(self):
        # The answer of a list call was cut at 200 rows before anything was counted.
        def large(count):
            made = service()
            send = made.client.send

            async def sent(prepared):
                status, payload, headers = await send(prepared)
                if isinstance(payload, list) and payload and "cpu_count" in payload[0]:
                    payload = [dict(payload[i % len(payload)], name=f"a-rather-long-virtual-machine-name-{i:05d}", vm=f"vm-{i}",
                                    memory_size_MiB=i + 1) for i in range(count)]
                return status, payload, headers
            made.client.send = sent
            return made
        for count in (200, 201, 1000, 3000):
            self.assertTrue(ask("VM 몇 대야?", on=large(count))["headline"].startswith(f"VM {count}대: 켜짐 "), count)
            self.assertTrue(ask(f"VM 이 {count}대 맞아?", on=large(count))["headline"].startswith(f"네, VM {count}대입니다("), count)
        self.assertEqual(ask("VM 목록 보여줘", on=large(1000), limit=15)["headline"], "전체 1000대 중 15대를 표시합니다.")
        self.assertIn("-00999", names(ask("메모리가 가장 큰 VM 3개 보여줘", on=large(1000)))[0])
        self.assertIn("1000", str(ask("호스트 대수, VM 대수, 데이터스토어 여유를 한 장으로 요약해줘", on=large(1000))))


class TestTheConfirmation(unittest.TestCase):
    def test_right_and_wrong(self):
        for q in CONFIRMS[("vm", 134)]:
            answer = ask(q)
            self.assertEqual(answer["headline"], "아니요, VM 은 188대입니다(켜짐 125, 꺼짐 63). 말씀하신 134대와 다릅니다.", q)
            self.assertEqual(answer["data"], [], q)
            self.assertEqual(ask(q.replace("134", "188"))["headline"], "네, VM 188대입니다(켜짐 125, 꺼짐 63).", q)
        for q, line in (("그럼 호스트가 4대야?", "네, 호스트 4대입니다."), ("클러스터가 3개 맞지?", "아니요, 클러스터는 2개입니다. 말씀하신 3개와 다릅니다."),
                        ("데이터스토어가 6개라는 거죠?", "네, 데이터스토어 6개입니다."), ("꺼진 VM 이 63대 맞지?", "네, 꺼져 있는 VM 63대입니다.")):
            self.assertEqual(ask(q)["headline"], line)

    def test_what_was_asked_before_says_what_is_counted(self):
        said = "그래서 내가 총 188대가 있다는거지?"
        for first in ("지금 vcenter 에 vm 몇 개 있어?", "VM 목록 보여줘", "VM 이 134대 맞아?"):
            self.assertEqual(ask(first, said)["headline"], "네, VM 188대입니다(켜짐 125, 꺼짐 63).", first)
        self.assertEqual(ask("VM 몇 대야?", "총 134대라는 거지?", "그럼 총 188대 맞지?")["headline"], "네, VM 188대입니다(켜짐 125, 꺼짐 63).")
        self.assertEqual(ask("꺼져 있는 VM만 보여줘", "총 63대 맞지?")["headline"], "네, 꺼져 있는 VM 63대입니다.")
        self.assertEqual(ask("호스트 목록 보여줘", "총 4대지?")["headline"], "네, 호스트 4대입니다.")
        # Another product may have answered in between: no flat "아니요".
        self.assertEqual(ask("VM 몇 대야?", "총 19개라는 거지?")["headline"],
                         "직전에 물으신 VM 은 188대입니다(켜짐 125, 꺼짐 63). 다른 것의 수라면 무엇인지 함께 말해 주세요.")

    def test_nothing_to_go_by_is_asked_back(self):
        for before in ((), ("스냅샷 있는 VM 보여줘",)):
            answer = ask(*before, "총 5대 맞지?")
            self.assertEqual(answer["error"], "no_match")
            self.assertIn("무엇의 수인지", answer["suggested_reply"])

    def test_the_list_on_screen_is_still_read_on(self):
        self.assertIn("16~30번째", ask("VM 목록 보여줘", "총 188대 맞지?", "나머지 보여줘", limit=15)["headline"])


    def test_the_number_of_one_vms_own(self):
        # "데이터스토어는?" right after a VM is that VM's (#1185), so "네트워크 1개 맞지?" is not flatly the vCenter's.
        box = CONTEXT_BOX.set(ContextBox({}, read=("object",)))
        try:
            CONTEXT_BOX.get().last_vm = ("", "bvx-testvm01")
            line = ask("네트워크 1개 맞지?")["headline"]
            self.assertEqual(line, "이 vCenter 전체의 네트워크는 5개입니다. bvx-testvm01 의 것은 \"bvx-testvm01 정보 전부 알려줘\" 로 볼 수 있습니다.")
            # A host or a cluster the same (QA r2 of #1186): "호스트 1대 맞지?" was "아니요, 호스트는 4대입니다".
            for q, line in (("호스트 1대 맞지?", "이 vCenter 전체의 호스트는 4대입니다."), ("클러스터 1개 맞지?", "이 vCenter 전체의 클러스터는 2개입니다.")):
                self.assertTrue(ask(q)["headline"].startswith(line), q)
            self.assertTrue(ask("VM 188대 맞지?")["headline"].startswith("네, VM 188대입니다"))
            CONTEXT_BOX.get().last_vm = None
            self.assertEqual(ask("네트워크 5개 맞지?")["headline"], "네, 네트워크 5개입니다.")
        finally:
            CONTEXT_BOX.reset(box)

    def test_about_so_many(self):
        self.assertEqual(ask("VM 190대 정도 맞지?")["headline"], "VM 은 188대입니다(켜짐 125, 꺼짐 63).")
        self.assertEqual(ask("VM 188대쯤이지?")["headline"], "네, VM 188대입니다(켜짐 125, 꺼짐 63).")

    def test_the_negated_state(self):
        self.assertEqual(ask("안 꺼진 VM 60대 맞지?")["headline"], "아니요, 켜져 있는 VM 은 125대입니다. 말씀하신 60대와 다릅니다.")


class TestTheGuest(unittest.TestCase):
    def test_the_words_that_turn_it_round(self):
        for q, value, power, left_out in (("윈도우 안 깔린 VM 몇 대야?", "windows", "", True), ("안 켜진 윈도우 VM 목록", "windows", "off", False),
                                          ("windows vms turned off", "windows", "off", False), ("안 꺼진 리눅스 VM", "ubuntu|photon|red hat", "on", False)):
            self.assertEqual(names(ask(q)), expected(value, power, left_out)[0], q)
        for q in ("안 꺼진 것만 보여줘", "꺼진 것 빼고 보여줘"):
            self.assertEqual(names(ask("윈도우 VM 목록", q)), expected("windows", "on")[0], q)

    def test_the_list_in_another_order(self):
        # "메모리 큰 순으로" under it gave the rows as they were and said nothing (QA r1 P2-3).
        linux = set(expected("ubuntu|photon|red hat")[0])
        for q, column, key in (("메모리 큰 순으로", "memory_GiB", lambda v: v["mem_mib"]), ("CPU 많은 순으로", "cpu_count", lambda v: v["cpu"]),
                               ("용량 큰 순으로", "used_GB", lambda v: v["committed"])):
            answer = ask("리눅스 VM 목록", q)
            by_name = {v["name"]: key(v) for v in D.VMS}
            order = [by_name[n] for n in names(answer)]
            self.assertEqual(set(names(answer)), linux, q)
            self.assertEqual(order, sorted(order, reverse=True), q)
            self.assertIn(f"| {column} |", answer["data"]["table"], q)
            self.assertNotIn(V.UNSORTED, answer["headline"], q)
            # "꺼진 것만" and "5개만" under it keep the order (QA r3 of #1186), a later page too; "이름순으로" ends it.
            off = names(ask("리눅스 VM 목록", q, "꺼진 것만"))
            self.assertEqual(set(off), set(expected("ubuntu|photon|red hat", "off")[0]), q)
            self.assertEqual([by_name[n] for n in off], sorted((by_name[n] for n in off), reverse=True), q)
            self.assertEqual(names(ask("리눅스 VM 목록", q, "꺼진 것만", "나머지 보여줘", limit=10)), off[10:20], q)
            self.assertEqual(names(ask("리눅스 VM 목록", q, "5개만 보여줘")), names(answer)[:5], q)
            self.assertEqual(names(ask("리눅스 VM 목록", q, "꺼진 것만 이름순으로")), sorted(off, key=str.lower), q)
            self.assertEqual(names(ask("리눅스 VM 목록", q, "윈도우만 5개만")), expected("windows")[0][:5], q)
        for q in (("정렬해줘", {"sort": "nosuchcolumn desc"}), "중요도 높은 순으로"):
            answer = ask("리눅스 VM 목록", q)
            self.assertIn(V.UNSORTED, answer["headline"], q)
            self.assertEqual(names(answer), sorted(linux, key=str.lower), q)
        self.assertNotIn("memory_GiB", ask("리눅스 VM 목록")["data"]["table"])

    def test_the_order_said_is_the_order_shown(self):
        # QA r2: "메모리 큰 것 3개만" cut the list to three without sorting it, "이름 역순으로" gave it as it was, and neither said so.
        linux = [v for v in D.VMS if v["name"] in set(expected("ubuntu|photon|red hat")[0])]
        size = {"memory_GiB": lambda v: v["mem_mib"], "cpu_count": lambda v: v["cpu"], "used_GB": lambda v: v["committed"]}
        for q, column, down, many in (("메모리 큰 것 3개만", "memory_GiB", True, 3), ("CPU 큰 것 3개만", "cpu_count", True, 3),
                                      ("용량 큰 것 3개만", "used_GB", True, 3), ("메모리 상위 3개", "memory_GiB", True, 3),
                                      ("top 3 by memory", "memory_GiB", True, 3), ("메모리 가장 큰 것만", "memory_GiB", True, 5),
                                      ("sort by memory", "memory_GiB", True, 0), ("메모리 작은 것부터 5개만", "memory_GiB", False, 5),
                                      ("sort by cpu asc", "cpu_count", False, 0), ("디스크 사용량 많은 순으로", "used_GB", True, 0)):
            answer = ask("리눅스 VM 몇 대야?", q)
            shown = [size[column](v) for n in names(answer) for v in linux if v["name"] == n]
            self.assertEqual(shown, sorted((size[column](v) for v in linux), reverse=down)[:many or None], q)
            self.assertNotIn(V.UNSORTED, answer["headline"], q)
        by_name = sorted((v["name"] for v in linux), key=str.lower)
        self.assertEqual(names(ask("리눅스 VM 몇 대야?", "이름 역순으로")), by_name[::-1])
        self.assertEqual(names(ask("리눅스 VM 몇 대야?", "이름순으로")), by_name)
        first = names(ask("리눅스 VM 몇 대야?", "이름 역순으로 5개만"))
        self.assertEqual(first, by_name[::-1][:5])
        self.assertEqual(names(ask("리눅스 VM 몇 대야?", "이름 역순으로", limit=10)) + names(ask("리눅스 VM 몇 대야?", "이름 역순으로", "나머지 보여줘", limit=10)),
                         by_name[::-1][:20])
        power = [r.split("|")[3].strip() for r in ask("리눅스 VM 몇 대야?", "전원 상태순으로")["data"]["table"].split("\n")[2:]]
        self.assertEqual(power, sorted(power))

    def test_an_order_and_a_power_state(self):
        answer = ask("리눅스 VM 몇 대야?", "꺼진 것 중 메모리 큰 순으로")
        off = expected("ubuntu|photon|red hat", "off")[0]
        size = {v["name"]: v["mem_mib"] for v in D.VMS}
        self.assertEqual(sorted(names(answer)), sorted(off))
        self.assertEqual([size[n] for n in names(answer)], sorted((size[n] for n in off), reverse=True))

    def test_an_order_it_has_no_column_for_is_said(self):
        for q in ("최근 생성된 순으로", "오래된 순으로", "버전 높은 순으로", "큰 순으로", "메모리 경합 높은 순으로", "디스크 여유 많은 순으로",
                  "메모리랑 CPU 큰 순으로", "OS 버전 높은 순으로", "메모리 역순으로"):
            answer = ask("리눅스 VM 몇 대야?", q)
            self.assertIn("Linux", answer["headline"], q)
            self.assertIn(V.UNSORTED, answer["headline"], q)
        for q in ("꺼진 것만 보여줘", "5개만 보여줘", "이름순으로"):
            self.assertNotIn(V.UNSORTED, ask("리눅스 VM 몇 대야?", q)["headline"], q)
        # Not sorted by the memory the model put in `sort`, while the sentence says another order.
        self.assertIn(V.UNSORTED, ask("리눅스 VM 몇 대야?", ("오래된 순으로", {"sort": "memory desc"}))["headline"])
        self.assertIn("memory_GiB", ask("리눅스 VM 몇 대야?", ("정렬해줘", {"sort": "memory desc"}))["data"]["table"])

    def test_a_usage_is_not_a_size(self):
        for q in ("CPU 사용률 높은 순으로", "메모리 사용률 높은 순으로", "메모리 사용량 많은 순으로", "sort by cpu usage", "IOPS 높은 순으로"):
            alone, under = ask(q), ask("리눅스 VM 몇 대야?", q)
            self.assertEqual(under.get("redirect"), alone.get("redirect"), q)
            self.assertEqual(under.get("fallback_reply"), alone.get("fallback_reply"), q)
            self.assertNotIn("Linux", str(under.get("headline")), q)

    def test_a_bound_stays_with_the_list(self):
        # Codex on #1186: "Windows 인 VM 은 188대 중 8대", "총 56대 맞지?" -> "네", and "꺼진 것만" under it all 19 that are off.
        windows, off = set(expected("windows")[0]), set(expected("windows", "off")[0])
        big = {v["name"] for v in D.VMS if v["mem_mib"] >= 32 * 1024}
        many = {v["name"] for v in D.VMS if v["cpu"] >= 8}
        off_of_32 = {v["name"] for v in D.VMS if v["mem_mib"] >= 32 * 1024 and v["power"] == "POWERED_OFF"}
        F, q = "윈도우 VM 목록", "메모리 32GB 이상인 것만 큰 순으로 보여줘"
        head = ask(F, q)["headline"]
        self.assertTrue(head.startswith("게스트 OS 가 Windows 이고 메모리 32GB 이상인 VM 은 188대 중 8대입니다"), head)
        by_setting = len(windows & big & off)              # in the demo the Tools value is missing where a VM is off
        self.assertIn(f"({by_setting}대는 VMware Tools 값이 없어", head)
        unknown = [v["name"] for v in D.VMS if v["name"] in big and v["name"] not in windows | set(expected("windows", left_out=True)[0])]
        self.assertIn(f"게스트 OS 를 알 수 없는 VM {len(unknown)}대는", head)
        for flow, want in (((F, q), windows & big), ((F, q, "꺼진 것만 보여줘"), off & big), ((F, q, "이름순으로"), windows & big),
                           ((F, q, "꺼진 것만 보여줘", "메모리 큰 순으로"), off & big), ((F, q, "CPU 8개 이상인 것만 이름순으로"), windows & big & many),
                           ((F, "CPU 8개 이상이고 메모리 32GB 이상인 것만 이름순으로"), windows & big & many),
                           ((F, q, "메모리 16GB 이상인 것만 이름순으로"), windows & {v["name"] for v in D.VMS if v["mem_mib"] >= 16 * 1024})):
            self.assertEqual(set(names(ask(*flow))), want, flow)
        for flow, n in (((F, q), 8), ((F, q, "꺼진 것만 보여줘"), len(off & big))):
            who = "게스트 OS 가 Windows 이고 메모리 32GB 이상인 " + ("VM" if len(flow) == 2 else "꺼져 있는 VM")
            self.assertTrue(ask(*flow, f"총 {n}대 맞지?")["headline"].startswith(f"네, {who} {n}대입니다"), flow)
            self.assertTrue(ask(*flow, "총 56대 맞지?")["headline"].startswith(f"직전에 물으신 {who} 은 {n}대입니다"), flow)
        # Under a list that was not the guest OS's too. This held the 63 that are off, of any size: the bound went without a word (#1195).
        out = ask("메모리 32GB 이상 VM 목록", "꺼진 것만 보여줘")
        self.assertTrue(out["headline"].startswith("전체 188대 중 8대가"), out["headline"])
        self.assertEqual(set(names(out)), off_of_32)
        bound = "메모리 16GB 이상인 것만 이름순으로"
        self.assertEqual(names(ask(F, bound, "나머지 보여줘", limit=15)), names(ask(F, bound))[15:30])

    def test_a_condition_not_read_is_said(self):
        # "esx08 에 있는 것만" gave every Windows VM as that host's.
        for q in ("esx08 에 있는 것만 먼저 보여줘", "esx08 에 있는 것 중 메모리 큰 순으로", "여유 20% 미만인 것만 우선", "메모리 16GB 이상 32GB 이하인 것만 순서대로", "esx08에 있는 거 메모리 큰 순으로"):
            self.assertIn(V.UNREAD_REST, ask("윈도우 VM 목록", q)["headline"], q)
        for q in ("표로 다시 보여줘", "위에서 5개까지", "처음 5개만", "그중 꺼진 것 5개만", "그 중에서 메모리 큰 것 3개만", "꺼진 VM 만 이름순으로", "메모리 큰 것부터 10개만 표로 정리해줘",
                  "메모리 32GB 이상인 것만 큰 순으로", "sort by name please", "오래된 순으로", "메모리 경합 높은 순으로"):
            self.assertNotIn(V.UNREAD_REST, ask("윈도우 VM 목록", q)["headline"], q)
        # Every word of these was read, and the line denied its own right number (QA r4).
        for q in ("윈도우 VM 몇 대야?", "리눅스 VM 몇 대야?", "ESXi 중첩 VM 빼고 VM 수", "윈도우 VM 개수", "how many windows vms", "작동 중인 리눅스 VM", "실행 중인 윈도우 VM 몇 대야?",
                  "우리 인프라에 있는 vm 들 중에 guest os 가 windows인건 몇개야", "윈도우 안 깔린 VM 몇 대야?", "윈도우 서버 2022 VM 있어?"):
            self.assertNotIn(V.UNREAD_REST, ask(q)["headline"], q)
        self.assertNotIn(V.UNREAD_REST, ask("윈도우 VM 목록", "다시 몇 대야?")["headline"])

    def test_a_bound_turned_round(self):
        # "메모리 32GB 이상 빼고" gave those of 32 GB and more (QA r4 of #1186).
        windows = set(expected("windows")[0])
        def kept(fits):
            return windows & {v["name"] for v in D.VMS if fits(v)}
        gb = 1024
        for q, fits in (("메모리 32GB 이상 빼고 이름순으로", lambda v: v["mem_mib"] < 32 * gb), ("메모리 32GB 이상인 것 말고 이름순으로", lambda v: v["mem_mib"] < 32 * gb),
                        ("메모리 32GB 이상이 아닌 VM 이름순으로", lambda v: v["mem_mib"] < 32 * gb), ("메모리 32GB 이상 VM 제외하고 다시 보여줘", lambda v: v["mem_mib"] < 32 * gb),
                        ("메모리 16GB 이하 빼고 이름순으로", lambda v: v["mem_mib"] > 16 * gb), ("메모리 16GB 초과 빼고 이름순으로", lambda v: v["mem_mib"] <= 16 * gb),
                        ("메모리 8GB 미만 빼고 이름순으로", lambda v: v["mem_mib"] >= 8 * gb), ("CPU 8개 이상 빼고 메모리 큰 순으로", lambda v: v["cpu"] < 8),
                        ("메모리 16GB 이상이고 메모리 28GB 이하인 것만 이름순으로", lambda v: 16 * gb <= v["mem_mib"] <= 28 * gb),
                        ("메모리 16384MB 이상인 것만 이름순으로", lambda v: v["mem_mib"] >= 16 * gb),
                        ("꺼진 것 빼고 메모리 32GB 이상 이름순으로", lambda v: v["mem_mib"] >= 32 * gb and v["power"] == "POWERED_ON")):
            out = ask("윈도우 VM 목록", q)
            self.assertEqual(set(names(out)), kept(fits), q)
            self.assertNotIn(V.UNREAD_REST, out["headline"], q)
            self.assertNotIn(V.UNSORTED, out["headline"], q)
        # Turned down, or joined, in a way not read: not cut by it, and said.
        for q in ("메모리 32GB 이상은 필요 없고 이름순으로", "메모리 32GB 이상 안 되는 것만 이름순으로", "메모리 32GB 이상이거나 CPU 8개 이상인 것만 이름순으로", "메모리 32GB 이상과 꺼진 것 빼고 이름순으로",
                  "디스크 2개 이상인 것만 이름순으로", "esx08에 있는 거 메모리 큰 순으로", "at least 32 GB sort by name", "esx08 빼고 이름순으로"):
            out = ask("윈도우 VM 목록", q)
            self.assertNotIn("메모리 32GB", out["headline"], q)
            self.assertIn(V.UNREAD_REST, out["headline"], q)

    def test_a_state_turned_round(self):
        # "꺼진 것만 빼고 이름순으로" gave those that are off (QA r5 of #1186).
        on, off, every = (set(expected("windows", p)[0]) for p in ("on", "off", ""))
        for q, want in (("꺼진 것만 빼고 이름순으로", on), ("꺼진 VM만 제외하고 이름순으로", on), ("켜진 것만 빼고 이름순으로", off), ("꺼진 거 아닌 것만 이름순으로", on), ("꺼진 서버 빼고 이름순으로", on),
                        ("꺼진 것 외에 이름순으로", on), ("꺼진 것 빼고 이름순으로", on), ("꺼진 것들은 빼고 이름순으로", on), ("꺼진 건 말고 이름순으로", on), ("꺼져 있는 가상 서버는 제외하고 이름순으로", on),
                        ("켜진 게 아닌 것만 이름순으로", off), ("꺼진 상태가 아닌 것만 이름순으로", on), ("꺼진 애들 빼고 이름순으로", on), ("꺼진 것 아니고 켜진 것만 이름순으로", on),
                        ("켜진 거 말고 꺼진 것만 이름순으로", off), ("powered off 제외하고 이름순으로", on), ("powered on 제외하고 이름순으로", off), ("안 꺼진 것만 이름순으로", on),
                        ("꺼진 것만 이름순으로", off), ("꺼진 VM만 이름순으로", off)):
            out = ask("윈도우 VM 목록", q)
            self.assertEqual(set(names(out)), want, q)
            for line in (V.UNREAD_REST, V.UNSORTED):
                self.assertNotIn(line, out["headline"], q)
        for q in ("꺼진 건 필요 없고 이름순으로", "꺼진 VM 안 보이게 이름순으로", "꺼진 것 없이 이름순으로", "꺼진 건 됐고 이름순으로", "꺼진 것은 걸러내고 이름순으로", "꺼진 건 거르고 이름순으로", "꺼진 건 버리고 이름순으로", "꺼진 건 제쳐두고 이름순으로", "실행 중이 아닌 것만 이름순으로", "안 꺼진 것 빼고 이름순으로",
                  "종료된 것 빼고 이름순으로", "except powered off sort by name", "without the powered off ones sort by name", "not powered off sort by name"):                    # not cut by a state, and said
            out = ask("윈도우 VM 목록", q)
            self.assertEqual(set(names(out)), every, q)
            self.assertIn(V.UNREAD_REST, out["headline"], q)
        for q in ("켜진 건 필요 없고 이름순으로", "esx08 에 있는 건 빼고 이름순으로"):                                    # the list's own state stays
            out = ask("윈도우 VM 목록", "꺼진 것만", q)
            self.assertEqual(set(names(out)), off, q)
            self.assertIn(V.UNREAD_REST, out["headline"], q)
        self.assertIn(V.UNREAD_GUEST_COUNT, ask("윈도우 VM 중 꺼진 건 필요 없고 몇 대야?")["headline"])
        self.assertNotIn("게스트 OS 로", ask("VM 몇 대야?")["headline"])
        self.assertEqual(set(names(ask("윈도우 VM 중 꺼진 것만 빼고"))), on)
        self.assertEqual(set(names(ask("윈도우 VM 중에 꺼진 거 없어?"))), off)

    def test_the_bound_in_the_first_question(self):
        # 159, 12-24: the model wrote the refined list as one sentence, and every VM came under it.
        windows = set(expected("windows")[0])
        small = windows & {v["name"] for v in D.VMS if v["mem_mib"] < 32 * 1024}
        for q in ("게스트 OS 가 Windows 이고 메모리 32GB 미만인 VM 은 총 몇 대야?", "게스트 OS 가 Windows 이고 메모리 32GB 미만인 VM 목록", "메모리 32GB 미만인 윈도우 VM", "윈도우 VM 중 메모리 32GB 이상 빼고"):
            out = ask(q)
            self.assertEqual(set(names(out)), small, q)
            self.assertTrue(out["headline"].startswith(f"게스트 OS 가 Windows 이고 메모리 32GB 미만인 VM 은 188대 중 {len(small)}대입니다"), q)
            self.assertEqual(set(names(ask(q, "꺼진 것만"))), small & set(expected("windows", "off")[0]), q)
        self.assertTrue(ask(f"게스트 OS 가 Windows 이고 메모리 32GB 미만인 VM 이 {len(small)}대 맞아?")["headline"].startswith("네, "))
        big = {v["name"] for v in D.VMS if v["mem_mib"] >= 32 * 1024}
        self.assertEqual(set(names(ask("메모리 32GB 이상 VM 목록"))), big)                           # with no OS in it: the VM list's
        self.assertEqual(set(names(ask("메모리 32GB 이상 빼고 VM 목록"))), {v["name"] for v in D.VMS} - big)

    def test_how_many_of_them(self):
        for flow, head in ((("윈도우 VM 목록",), "게스트 OS 가 Windows 인 VM 은 188대 중 56대입니다"), (("윈도우 VM 목록", "꺼진 것만"), "게스트 OS 가 Windows 인 꺼져 있는 VM 은 188대 중 19대입니다"),
                           (("윈도우 VM 목록", "메모리 32GB 이상 빼고 이름순으로"), "게스트 OS 가 Windows 이고 메모리 32GB 미만인 VM 은 188대 중 48대입니다"),
                           (("VM 목록",), "VM 188대: 켜짐 125, 꺼짐 63."), (("호스트 목록",), "호스트 4대가 있습니다.")):
            for q in ("총 몇 대야?", "몇 대야?", "모두 몇 대인지 알려줘"):
                self.assertTrue(ask(*flow, q)["headline"].startswith(head), (flow, q))
        for flow in ((), ("esx08 하드웨어 정보",)):
            self.assertIn("무엇의 수인지", ask(*flow, "총 몇 대야?")["suggested_reply"], flow)

    def test_a_bound_with_no_order(self):
        windows, F = set(expected("windows")[0]), "윈도우 VM 목록"
        big, many = {v["name"] for v in D.VMS if v["mem_mib"] >= 32 * 1024}, {v["name"] for v in D.VMS if v["cpu"] >= 8}
        off = {v["name"] for v in D.VMS if v["power"] == "POWERED_OFF"}
        for flow, want in (((F, "메모리 32GB 이상인 것만"), windows & big), ((F, "메모리 32GB 이상만 보여줘"), windows & big), ((F, "메모리 32GB 이상인 VM만"), windows & big), ((F, "메모리 32GB 이상 빼고"), windows - big),
                           ((F, "메모리 32GB 이상은 몇 대야?"), windows & big), ((F, "메모리 32GB 이상인 것만", "CPU 8개 이상인 것만"), windows & big & many), ((F, "꺼진 것만", "메모리 32GB 이상인 것만"), windows & big & off),
                           ((F, "메모리 32GB 이상인 VM 보여줘"), big),                              # asked anew
                           (("VM 목록", "메모리 32GB 이상인 것만"), big), (("꺼진 VM 목록", "메모리 32GB 이상인 것만"), big & off), (("VM 목록", "메모리 32GB 이상 빼고"), {v["name"] for v in D.VMS} - big)):
            self.assertEqual(set(names(ask(*flow))), want, flow)
        self.assertTrue(ask(F, "esx08 빼고 VM 목록", "꺼진 것만 보여줘")["headline"].startswith("esx08 제외 VM 141대 — 141대 중 47대"))
        self.assertTrue(ask("윈도우 VM 중 esx08 빼고")["headline"].endswith(" 빼지 못한 이름: esx08."))
        for flow in (("메모리 32GB 이상인 것만",), ("호스트 목록", "메모리 1TB 이상인 것만"), (F, "호스트 목록", "메모리 32GB 이상인 것만"), (F, "메모리 32GB 이상은 필요 없고")):
            self.assertEqual(ask(*flow).get("error"), "no_match", flow)

    def test_a_list_asked_for_since(self):
        for since in ("VM 목록 보여줘", "VM 목록", "꺼진 VM 목록"):
            for q in ("이름순으로", "메모리 큰 순으로", "메모리 32GB 이상인 것만"):
                self.assertNotIn("Windows", str(ask("윈도우 VM 목록", since, q).get("headline")), (since, q))
        for since in ("이름순으로", "꺼진 것만", "총 몇 대야?"):
            self.assertIn("Windows", ask("윈도우 VM 목록", since, "메모리 큰 순으로")["headline"], since)

    def test_the_words_beside_a_bound(self):
        for q in ("메모리 32GB 이상인 가상머신만 이름순으로", "메모리 32GB 이상 할당된 것만 이름순으로"):
            self.assertNotIn(V.UNREAD_REST, ask("윈도우 VM 목록", q)["headline"], q)
        self.assertIn("메모리 32GB 미만인", ask("윈도우 VM 목록", "메모리 32GB 이상인 VM 외에 이름순으로")["headline"])
        for q in ("cpu 8 cores or more sort by name", "cpu 8 or more sort by name", "esx08 외에 이름순으로"):
            self.assertIn(V.UNREAD_REST, ask("윈도우 VM 목록", q)["headline"], q)

    def test_a_bound_let_go(self):
        windows, F, M = set(expected("windows")[0]), "윈도우 VM 목록", "메모리 32GB 이상인 것만 이름순으로"
        for q in ("메모리 조건 빼고 이름순으로", "조건 없이 이름순으로", "다시 전체 보여줘"):
            out = ask(F, M, q)
            self.assertEqual(set(names(out)), windows, q)
            self.assertNotIn(V.UNREAD_REST, out["headline"], q)
            self.assertNotIn(V.UNSORTED, out["headline"], q)
        self.assertIn("메모리 32GB 이상", ask(F, M, "CPU 조건 빼고 이름순으로")["headline"])
        self.assertIn("메모리 32GB 이상, 메모리 64GB 이하인", ask(F, M, "메모리 64GB 이하인 것만 이름순으로")["headline"])
        self.assertIn("이고 메모리 16GB 이하인", ask(F, M, "메모리 16GB 이하인 것만 이름순으로")["headline"])      # no VM is both
        self.assertIn("이고 메모리 16384MB 이하인", ask(F, M, "메모리 16384MB 이하인 것만 이름순으로")["headline"])
        self.assertIn("이고 메모리 16GB 이상인", ask(F, "메모리 8GB 이하인 것만 이름순으로", "메모리 16GB 이상인 것만 이름순으로")["headline"])
        by_size = ask(F, "리눅스 것만 메모리 큰 순으로")
        self.assertIn("| memory_GiB |", by_size["data"]["table"])
        self.assertNotIn(V.UNSORTED, by_size["headline"])
        none = ask(F, M, "CPU 8개 이상 빼고 이름순으로")["headline"]
        self.assertIn("중에 없습니다", none)
        self.assertNotIn(V.UNSORTED, none)

    def test_the_units_of_a_bound(self):
        for q, columns, spec in (("메모리 16384MB 이상", ("memory_GiB",), ("memory_GiB", ">=", 16.0)), ("메모리 16GB 이상", ("memory_size_MiB",), ("memory_size_MiB", ">=", 16384.0)),
                                 ("메모리 1TB 이상", ("memory_size_MiB",), ("memory_size_MiB", ">=", 1048576.0)), ("메모리 512MB 이하", ("memory_size_MiB",), ("memory_size_MiB", "<=", 512.0)),
                                 ("디스크 1TB 이상", ("used_GB",), ("used_GB", ">=", 1024.0)), ("디스크 2개 이상", ("used_GB",), None), ("CPU 8개 이상", ("cpu_count",), ("cpu_count", ">=", 8.0)),
                                 ("CPU 8 이상", ("cpu_count",), ("cpu_count", ">=", 8.0))):
            self.assertEqual(tools.infer_numeric_threshold(q, columns), spec, q)

    def test_what_is_used_now_is_operations(self):
        for q in ("CPU 많이 쓰는 순으로", "CPU 부하 높은 순으로", "메모리 많이 사용하는 순으로", "CPU 를 가장 많이 쓰는 것 5개만", "바쁜 순으로"):
            out = ask("리눅스 VM 목록", q)
            self.assertEqual((out.get("redirect"), out.get("error")), ("other_tool", "not_available_yet"), q)
        for q in ("디스크 많이 쓰는 순으로", "디스크 많이 차지하는 순으로"):                 # the space a VM takes is in this list
            self.assertIn("| used_GB |", ask("리눅스 VM 목록", q)["data"]["table"], q)
        for q in ("리눅스 것만 메모리 큰 순으로", "윈도우 VM 만 메모리 큰 순으로"):
            out = ask("리눅스 VM 목록", q)
            self.assertIn("| memory_GiB |", out["data"]["table"], q)
            self.assertNotIn(V.UNSORTED, out["headline"], q)

    def test_two_systems_are_a_question_of_their_own(self):
        q = "윈도우랑 리눅스 VM 5개만 보여줘"                        # AttributeError (Codex on #1186)
        for before in ("윈도우 VM 목록", "리눅스 VM 몇 대야?"):
            self.assertEqual(ask(before, q)["headline"], ask(q)["headline"])
        self.assertIn(V.UNREAD_GUEST, ask(q)["headline"])

    def test_which_orders_are_read(self):
        for q, order in (("메모리 할당 많은 순으로", "memory_GiB desc"), ("vCPU 개수 많은 순으로", "cpu_count desc"), ("cpu 코어 많은 순", "cpu_count desc"),
                         ("디스크 큰 것 3대만 보여줘", "used_GB desc"), ("reverse order by name", "name desc"), ("biggest memory first", "memory_GiB desc"),
                         ("정렬해줘", ""), ("first 5", ""), ("5개까지", ""), ("나머지", ""), ("CPU 레디 높은 순", V.UNREAD_ORDER),
                         ("디스크 개수 많은 순", V.UNREAD_ORDER), ("메모리 핫애드 되는 것 우선", V.UNREAD_ORDER), ("스토리지 정책 순으로", V.UNREAD_ORDER),
                         ("메모리 32GB 이상 큰 순으로", "memory_GiB desc"), ("CPU 8개 이상 메모리 큰 순으로", "memory_GiB desc"),
                         ("CPU 8개 이상 메모리 32GB 이상 큰 순으로", V.UNREAD_ORDER), ("이름에 web 들어간 것 우선", V.UNREAD_ORDER)):
            self.assertEqual(V.order_asked(q), order, q)

    def test_the_vms_are_those_of_the_vm_list(self):
        # On 159 "VM 몇 대야?" said 134 and the guest OS 146: the sweep has what the VM list leaves out, the templates.
        class WithTemplates(Vim):
            ids = True

            async def collect(self, kind, properties):
                rows = await super().collect(kind, properties)
                if not any("guestFullName" in p for p in properties):
                    return rows
                rows = [dict(r, **({"_moid": v["moid"]} if self.ids else {})) for r, v in zip(rows, D.VMS)]
                return rows + [{"name": f"tpl-{i}", "config.template": True, "runtime.powerState": "poweredOff", "guest.guestFullName": "",
                                "config.guestFullName": "Microsoft Windows Server 2022 (64-bit)", "_moid": f"vm-9{i}"} for i in range(12)]
        windows = expected("windows")[0]
        for ids in (True, False):
            for q, said in (("윈도우 VM 몇 대야?", f"188대 중 {len(windows)}대입니다"), (f"윈도우 VM 이 {len(windows)}대 맞지?", f"네, 게스트 OS 가 Windows 인 VM {len(windows)}대")):
                made = service()
                made.vim = WithTemplates()
                made.vim.ids = ids
                self.assertIn(said, ask(q, on=made)["headline"], (ids, q))

    def test_when_the_os_of_none_is_known_it_is_no_zero(self):
        class Untold(Vim):
            async def collect(self, kind, properties):
                return [{k: "" if "guestFullName" in k else v for k, v in r.items()} for r in await super().collect(kind, properties)]
        for q in ("윈도우 VM 0대 맞지?", "윈도우 VM 몇 대야?", "윈도우 아닌 VM 몇 대야"):
            made = service()
            made.vim = Untold()
            line = ask(q, on=made)["headline"]
            self.assertIn("몇 대인지 알 수 없습니다 — VM 188대 모두 게스트 OS 를 읽지 못했습니다.", line, q)
            self.assertNotIn("네", line, q)

    def test_the_vms_of_that_system_and_how_many(self):
        for q, value, power, left_out, who in (
                ("우리 인프라에 있는 vm 들 중에 guest os 가 windows인건 몇개야", "windows", "", False, "게스트 OS 가 Windows 인 VM"),
                ("리눅스 VM 몇 대야?", "ubuntu|photon|red hat", "", False, "게스트 OS 가 Linux 인 VM"),
                ("윈도우 서버 2022 VM 있어?", "2022", "", False, "게스트 OS 가 Windows Server 2022 인 VM"),
                ("Photon OS VM 목록", "photon", "", False, "게스트 OS 가 Photon OS 인 VM"),
                ("RHEL 9 VM 목록", "red hat", "", False, "게스트 OS 가 Red Hat 9 인 VM"),
                ("윈도우 VM 중 꺼진 것", "windows", "off", False, "게스트 OS 가 Windows 인 꺼져 있는 VM"),
                ("켜져 있는 리눅스 VM", "ubuntu|photon|red hat", "on", False, "게스트 OS 가 Linux 인 켜져 있는 VM"),
                ("ESXi 중첩 VM 빼고 VM 수", "esxi", "", True, "게스트 OS 가 ESXi 아닌 VM")):
            answer, (kept, unknown) = ask(q), expected(value, power, left_out)
            self.assertEqual(names(answer), kept, q)
            self.assertTrue(answer["headline"].startswith(f"{who} 은 188대 중 {len(kept)}대입니다"), answer["headline"])
            self.assertIn(f"게스트 OS 를 알 수 없는 VM {unknown}대는 이 수에 넣지 않았습니다.", answer["headline"], q)

    def test_the_setting_stands_in_where_tools_say_nothing(self):
        answer = ask("윈도우 VM 목록")
        rows = [line for line in answer["data"]["table"].split("\n")[2:]]
        by_setting = len(expected("windows", "off")[0])
        self.assertEqual(sum("(설정값)" in r for r in rows), by_setting)
        self.assertIn(f"({by_setting}대는 VMware Tools 값이 없어 VM 설정 기준)", answer["headline"])
        self.assertIn("(모두 VMware Tools 값이 없어 VM 설정 기준)", ask("꺼진 윈도우 VM")["headline"])
        self.assertNotIn("설정 기준", ask("켜진 윈도우 VM")["headline"])

    def test_a_version_that_is_not_known_is_said(self):
        # "Ubuntu Linux (64-bit)" is Ubuntu of some version: neither 22.04 nor another.
        kept = expected("22.04", "on")[0]
        versionless = len(expected("^ubuntu linux")[0])
        answer = ask("Ubuntu 22.04 VM 몇 대야?")
        self.assertEqual(names(answer), kept)
        self.assertIn(f"Ubuntu 버전이나 게스트 OS 를 알 수 없는 VM {versionless + expected('x')[1]}대는", answer["headline"])

    def test_none_is_said_as_none(self):
        answer = ask("데비안 VM 있어?")
        self.assertTrue(answer["headline"].startswith("게스트 OS 가 Debian 인 VM 은 188대 중에 없습니다. 게스트 OS 를 알 수 없는 VM"))
        self.assertEqual(answer["data"], [])

    def test_the_rest_and_the_refined_list_stay_inside_it(self):
        windows, off = expected("windows")[0], expected("windows", "off")[0]
        made = service()
        first, second = ask("윈도우 VM 목록", on=made, limit=15), ask("나머지 보여줘", on=made, limit=15)
        self.assertEqual(names(first) + names(second), windows[:30])
        self.assertEqual(second["headline"], f"게스트 OS 가 Windows 인 VM {len(windows)}대의 16~30번째를 표시합니다.")
        self.assertEqual(names(ask("윈도우 VM 목록", "꺼진 것만 보여줘")), off)
        self.assertEqual(names(ask("윈도우 VM 목록", "꺼진 것만 보여줘", "이름순으로 정렬해줘")), off)
        self.assertEqual(ask("윈도우 VM 목록", f"총 {len(windows)}대 맞지?")["headline"].split("(")[0],
                         f"네, 게스트 OS 가 Windows 인 VM {len(windows)}대입니다")
        self.assertEqual(ask("윈도우 VM 목록", "꺼진 것만 보여줘", f"총 {len(off)}대 맞지?")["headline"].split("(")[0],
                         f"네, 게스트 OS 가 Windows 인 꺼져 있는 VM {len(off)}대입니다")
        self.assertEqual(len(names(ask("리눅스 VM 5개만 보여줘"))), 5)

    def test_the_system_is_shown_beside_the_name(self):
        for cap in (1000, 1500, 2000):
            for q in ("윈도우 VM 목록", "ESXi 중첩 VM 빼고 VM 수"):
                self.assertIn("| name | guest_os |", ask(q, cap=cap, limit=15)["data"]["table"], (cap, q))

    def test_the_offers_stay_inside_it(self):
        offers = ask("윈도우 VM 목록", limit=15)["next"]
        self.assertEqual(offers[:2], ["나머지 보여줘", "게스트 OS 가 Windows 인 꺼져 있는 VM 보여줘"])
        self.assertEqual(names(ask(offers[1])), expected("windows", "off")[0])

    def test_the_system_the_model_lifts_into_name(self):
        self.assertEqual(names(ask(("윈도우 VM 목록", {"name": "windows"}))), expected("windows")[0])
        self.assertNotIn("게스트 OS 가", str(ask(("윈도우 VM 목록", {"name": "bvx-testvm01"})).get("headline")))

    def test_what_is_not_read_says_that_it_was_not_picked(self):
        for q in ("윈도우 VM 중 CPU 많은 순", "윈도우랑 리눅스 VM 몇 대야?"):
            self.assertIn(V.UNREAD_GUEST, ask(q, limit=15)["headline"], q)
        with mock.patch.object(tools, "VIM_AVAILABLE", False):
            made = service()
            tools.VIM_AVAILABLE = False
            self.assertIn(V.UNREAD_GUEST, ask("윈도우 VM 목록", on=made, limit=15)["headline"])
        made = service()
        made.vim.collect = mock.AsyncMock(side_effect=RuntimeError("no answer"))
        self.assertIn(V.UNREAD_GUEST, ask("윈도우 VM 목록", on=made, limit=15)["headline"])
        for q in ("Windows 포함 VM 보여줘", "VM 목록 보여줘", "win-01 VM 상태", "이름에 windows 들어간 VM 보여줘", "윈도우 VM 목록"):
            self.assertNotIn(V.UNREAD_GUEST, str(ask(q, limit=15).get("headline")), q)

    def test_the_answer_fits(self):
        for cap in (1000, 1200, 1500, 2000, 2800):
            for lean in (True, False):
                for q in ("guest os 가 windows인건 몇개야", "ESXi 중첩 VM 빼고 VM 수", "윈도우 서버 2022 VM 있어?", "VM 이 134대 맞아?", "VM 몇 대야?"):
                    made = service(cap, lean_tools=lean)
                    answer = asyncio.run(made.query(request=q, limit=15))
                    answer = slim_result(answer) if lean else answer
                    self.assertLessEqual(wire_len({k: v for k, v in answer.items() if not k.startswith("_")}), cap, (cap, lean, q))
                    if "OS" in answer["headline"]:
                        self.assertIn("알 수 없는 VM", answer["headline"], (cap, lean, q))


if __name__ == "__main__":
    unittest.main()
