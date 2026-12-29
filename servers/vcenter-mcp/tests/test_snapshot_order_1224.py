"""The snapshots a question picks by time and the order it asks them in (QA of #1206), and the vCenter whose name is a VM's (159, 12-24).

"가장 오래된 스냅샷 3개" gave the first three by name, "어제 만든 스냅샷" every snapshot, and neither said so. "ks-vcs9-mgmt vCenter 연결 끊긴
호스트 있어?" gave the VM vCenter runs in: "전체 146대 중 1대가 해당합니다".

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_snapshot_order_1224
"""
from __future__ import annotations

import asyncio
import dataclasses
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

from test_name_fill_1176 import demo_dryrun as D
from vcenter_mcp import host_connection, snapshot_ask, vim_client
from vcenter_mcp.tabledeco import decorate_table
from vcenter_mcp.tools import slim_result, wire_len

SEOUL = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 12, 24, 15, 48, 30, tzinfo=SEOUL)                 # a Thursday


def at(*when):
    return datetime(*when, tzinfo=SEOUL)


# By name the newest comes first and the oldest last. Two are of one minute; one is of the 23rd in Seoul and the 22nd in UTC.
MADE = {"a-today": at(2026, 12, 24, 9, 0), "b-yday": at(2026, 12, 23, 0, 30), "c-unknown": None, "d-late": at(2026, 11, 5, 10, 0, 50),
        "e-early": at(2026, 11, 5, 10, 0, 10), "f-sept": at(2026, 9, 30, 23, 59), "g-oct": at(2026, 10, 1, 0, 0), "h-old": at(2025, 9, 9, 9, 9)}


def ask(*questions, made=None, unread=None, cap=8000, name="", vc_host="", **kw):
    """The last answer of a conversation with a vCenter whose VMs have the snapshots of `made`."""
    service = D.build(cap)
    if vc_host:
        service.config = dataclasses.replace(service.config, vc_host=vc_host)
    collect = service.vim.collect

    async def with_snapshots(kind, properties, *args, **kwargs):
        if "snapshot" not in properties or "runtime.consolidationNeeded" not in properties:
            return await collect(kind, properties, *args, **kwargs)
        rows = [{"name": "z-none", "runtime.powerState": "poweredOn", "config.version": "vmx-21"}, *(unread or [])]
        for vm, when in (made or MADE).items():
            nodes = [types.SimpleNamespace(name="s-" + vm, createTime=t and t.astimezone(timezone.utc), description="", childSnapshotList=[])
                     for t in (when if isinstance(when, list) else [when])]
            rows.append({"name": vm, "runtime.powerState": "poweredOff" if vm in ("d-late", "h-old") else "poweredOn", "config.version": "vmx-21",
                         "snapshot": types.SimpleNamespace(rootSnapshotList=nodes)})
        return rows
    service.vim.collect = with_snapshots

    async def run():
        out = {}
        for q in questions:
            out = await service.query(request=q, name=name, limit=kw.pop("limit", 15), **kw)
        return out

    with mock.patch.object(vim_client, "_local_now", lambda: NOW):
        return slim_result(asyncio.run(run()))


def vms(out):
    data = out.get("data")
    return [line.split("|")[1].strip() for line in data["table"].splitlines()[2:]] if isinstance(data, dict) and data.get("table") else []


OLDEST = ["h-old", "f-sept", "g-oct", "e-early", "d-late", "b-yday", "a-today", "c-unknown"]
NEWEST = OLDEST[-2::-1] + ["c-unknown"]


class TestTheOrder(unittest.TestCase):
    def test_oldest_first(self):
        for q in ("스냅샷 오래된 순으로", "스냅샷오래된순으로보여줘", "오래된 스냅샷 보여줘", "스냅샷을 오래된 순서대로 정렬해서 보여줘", "VM 스냅샷 오래된 순으로",
                  "오래된 스냅샷부터 보여줘", "가장 오래된 스냅샷 있는 VM", "스냅샷 생성일 순으로 보여줘", "oldest snapshots"):
            out = ask(q)
            self.assertEqual(vms(out), OLDEST, q)
            self.assertIn("생성 시각이 오래된 순입니다(시각을 모르는 1개는 맨 끝).", out["headline"], q)

    def test_newest_first_and_the_unknown_still_last(self):
        for q in ("스냅샷 최신순으로 보여줘", "최근 만든 스냅샷 보여줘", "가장 최근 스냅샷 뭐야?", "최신 스냅샷 목록", "latest snapshots"):
            out = ask(q)
            self.assertEqual(vms(out), NEWEST, q)
            self.assertIn("생성 시각이 최근인 순입니다", out["headline"], q)

    def test_the_count_is_of_the_ordered_list(self):
        self.assertEqual(vms(ask("가장 오래된 스냅샷 3개")), OLDEST[:3])
        self.assertEqual(vms(ask("최근 만든 스냅샷 2개")), NEWEST[:2])
        self.assertEqual(vms(ask("스냅샷이 가장 오래된 VM 3대")), OLDEST[:3])

    def test_what_the_model_filled_in(self):
        for kw in ({"name": "가장 오래된 스냅샷"}, {"name": "스냅샷"}, {"sort": "created desc", "top": 3}, {"sort": "age_days asc", "top": 3}, {"sort": "name", "top": 3}):
            self.assertEqual(vms(ask("가장 오래된 스냅샷 3개", **kw)), OLDEST[:3], kw)
        for sort, wanted in (("created desc", NEWEST), ("created asc", OLDEST), ("age_days desc", OLDEST), ("age_days asc", NEWEST)):
            out = ask("스냅샷 목록 보여줘", sort=sort)
            self.assertEqual(vms(out), wanted, sort)
            self.assertIn("순입니다", out["headline"])

    def test_the_rest_goes_on_in_the_order(self):
        self.assertEqual(vms(ask("스냅샷 오래된 순으로", "나머지 보여줘", limit=5)), OLDEST[5:])
        self.assertEqual(vms(ask("스냅샷 목록 보여줘", "오래된 순으로 정렬해줘")), OLDEST)

    def test_an_order_of_something_else_is_said_not_to_be_applied(self):
        for q in ("오래된 VM 의 스냅샷", "오래된 VM 스냅샷", "VM별 가장 오래된 스냅샷", "가장 오래된 스냅샷 말고 보여줘", "오래되지 않은 스냅샷 보여줘"):
            out = ask(q)
            self.assertEqual(vms(out)[0], "a-today", q)
            self.assertRegex(out["headline"], "문장의 '오래.*적용하지 않았습니다", q)

    def test_a_plain_list_is_as_it_was(self):
        out = ask("스냅샷 있는 VM 목록")
        self.assertEqual(vms(out), list(MADE))
        self.assertNotIn("순입니다", out["headline"])
        self.assertNotIn("적용", out["headline"])


class TestThePeriod(unittest.TestCase):
    def test_the_periods_read(self):
        for q, wanted in (("어제 만든 스냅샷", ["b-yday"]), ("어제만든스냅샷 있어?", ["b-yday"]), ("오늘 만든 스냅샷", ["a-today"]),
                          ("어제부터 만든 스냅샷", ["a-today", "b-yday"]), ("9월에 만든 스냅샷", ["f-sept"]), ("작년 9월에 만든 스냅샷", ["h-old"]),
                          ("10월에 생성된 스냅샷 목록", ["g-oct"]), ("9월부터 10월까지 만든 스냅샷", ["f-sept", "g-oct"]),
                          ("10월 이전에 만든 스냅샷", ["f-sept", "h-old"]), ("9월 30일에 찍은 스냅샷", ["f-sept"]),
                          ("이번 주에 만든 스냅샷", ["a-today", "b-yday"]), ("지난달에 만든 스냅샷", ["d-late", "e-early"]),
                          ("최근 3일 스냅샷", ["a-today", "b-yday"]), ("30일 이내에 만든 스냅샷", ["a-today", "b-yday"]),
                          ("30일 안 된 스냅샷", ["a-today", "b-yday"]), ("최근 2개월 스냅샷", ["a-today", "b-yday", "d-late", "e-early"]),
                          ("snapshots created yesterday", ["b-yday"]), ("snapshots created in the last 7 days", ["a-today", "b-yday"])):
            out = ask(q)
            self.assertEqual(vms(out), wanted, q)
            self.assertIn("만 골랐습니다. 생성 시각을 모르는 1개는 넣지 않았습니다.", out["headline"], q)

    def test_the_day_is_seouls(self):
        self.assertIn("어제(2026-12-23)에 만든", ask("어제 만든 스냅샷")["headline"])
        self.assertEqual(MADE["b-yday"].astimezone(timezone.utc).day, 22)

    def test_with_an_order(self):
        self.assertEqual(vms(ask("지난달에 만든 스냅샷 오래된 순으로")), ["e-early", "d-late"])
        self.assertEqual(vms(ask("지난달에 만든 스냅샷 최신순으로")), ["d-late", "e-early"])

    def test_the_age_is_read_as_before(self):
        for q in ("30일이 지난 스냅샷이 있는 vm", "30일 이상 된 스냅샷", "만든 지 30일 넘은 스냅샷", "한 달 넘은 스냅샷", "snapshots older than 30 days", "30일 넘은 스냅샷 지워도 돼?"):
            out = ask(q)
            self.assertEqual(vms(out), ["d-late", "e-early", "f-sept", "g-oct", "h-old"], q)
            self.assertIn("만든 지 30일 이상 지난 스냅샷만", out["headline"], q)

    def test_none_of_the_period(self):
        out = ask("8월에 만든 스냅샷 있어?")
        self.assertEqual(out["headline"], "8월(2026-08-01~2026-08-31)에 만든 스냅샷은 없습니다(전체 스냅샷 8개). 생성 시각을 모르는 1개는 확인하지 못했습니다.")
        self.assertIn("a-today 에 어제", ask("a-today 어제 만든 스냅샷 있어?")["headline"])

    def test_a_period_not_read_is_said(self):
        for q in ("지난 주말에 만든 스냅샷", "어제 오후에 만든 스냅샷", "3분기에 만든 스냅샷", "9월과 10월에 만든 스냅샷", "9월에 만든 VM 의 스냅샷", "9월에 만든 VM 스냅샷",
                  "어제 만든 스냅샷 말고", "어제 만들지 않은 스냅샷", "어제 안 만든 스냅샷", "어제 삭제한 스냅샷", "9월 31일에 만든 스냅샷", "오늘 스냅샷 있어?", "15일에 만든 스냅샷", "3일 스냅샷", "3일이 지난 스냅샷이 없는 VM", "오래된 스냅샷이 없는 VM", "용량 큰 스냅샷", "스냅샷 이름순",
                  "30일 넘은 스냅샷 빼고 보여줘"):
            out = ask(q)
            self.assertEqual(len(vms(out)), len(MADE), q)
            self.assertIn("적용하지 않았습니다", out["headline"], q)

    def test_three_months_is_not_three_rows(self):
        self.assertEqual(len(vms(ask("최근 4개월 스냅샷"))), 6)

    def test_a_vms_creation_date_is_as_it_was(self):
        out = ask("9월에 만든 VM")
        self.assertRegex(out["headline"], r"^전체 188대 중 \d+대가 해당합니다\.")
        self.assertNotIn("골랐", out["headline"])

    def test_within_the_cap(self):
        many = {f"rainbow-mgmt-vcf-workload-{i:03d}": NOW - timedelta(days=i, minutes=1) for i in range(60)}
        for cap in (1000, 1200, 1600, 2400, 2800):
            for q in ("스냅샷 오래된 순으로", "오래된 VM 의 스냅샷", "최근 30일 스냅샷 최신순으로"):
                out = ask(q, made=many, cap=cap)
                self.assertLessEqual(wire_len(out), cap, (q, cap))
                self.assertTrue(vms(out)[0].startswith("rainbow"), (q, cap))


class TestTheHeaders(unittest.TestCase):
    def test_korean(self):
        table = "| vm | oldest_snapshot_days | consolidation_needed |\n|---|---|---|\n| a | 93 | 예 |"
        self.assertEqual(decorate_table(table, labels=True).splitlines()[0], "| VM | 가장 오래된 스냅샷(일) | 디스크 통합 필요 |")


class TestTheVcentersOwnName(unittest.TestCase):
    VM, HOST = "bvx-testvm01", "bvx-testvm01.rainbow.lab"               # a VM of the demo, as vCenter's own VM is of its inventory

    def test_its_hosts_and_not_its_vm(self):
        for q in (f"{self.VM} vCenter 연결 끊긴 호스트 있어?", f"{self.VM} 연결 끊긴 호스트 있어?", f"{self.HOST} 연결 끊긴 호스트 있어?", "연결 끊긴 호스트 있어?"):
            for name in ("", self.VM, f"{self.VM} vCenter", self.HOST):
                self.assertIn("연결되지 않은 호스트 0대입니다", ask(q, name=name, vc_host=self.HOST)["headline"], (q, name))

    def test_its_hosts_listed(self):
        for q in (f"{self.VM} vCenter 호스트 목록", f"{self.VM} 호스트 연결 상태 보여줘", f"{self.VM} vCenter 의 호스트 보여줘"):
            self.assertIn("호스트 4대", ask(q, name=self.VM, vc_host=self.HOST)["headline"], q)
        self.assertIn(host_connection.UNFILTERED, ask(f"{self.VM} vCenter 어제 연결 끊긴 호스트 있어?", vc_host=self.HOST)["headline"])

    def test_the_vm_itself(self):
        self.assertTrue(ask(f"{self.VM} VM 상태", name=self.VM, vc_host=self.HOST)["headline"].startswith(f"{self.VM}: POWERED_ON"))
        for q in (f"{self.VM} 어느 호스트에 있어?", f"{self.VM} vCenter 는 어느 호스트에 있어?", f"{self.VM} VM 이 있는 호스트 연결 끊겼어?",
                  f"{self.VM} 가 올라간 호스트 연결이 끊겼어?", f"{self.VM} 스냅샷 있어?", f"{self.VM} 호스트 알려줘"):
            self.assertEqual(host_connection.without_own_vcenter(q, self.VM, self.HOST), "", q)

    def test_another_name_is_not_the_vcenters(self):
        for q, name, host in (("esx08 연결 끊긴 호스트", "esx08", self.HOST), ("bvx-testvm012 연결 끊긴 호스트 있어?", "", self.HOST),
                              (f"{self.VM}.other.lab 연결 끊긴 호스트", "", self.HOST), ("10 연결 끊긴 호스트", "", "10.0.0.5"), (f"{self.VM} 연결 끊긴 호스트", "", "")):
            self.assertEqual(host_connection.without_own_vcenter(q, name, host), "", q)


class TestWhatWasLeft(unittest.TestCase):
    """Beside the snapshots: the months read as rows, the snapshots counted as VMs, a VM's name beside a question about hosts."""

    def test_months_are_not_rows(self):
        for q in ("최근 3개월 생성된 VM", "최근 3 개월 생성된 VM", "최근 6개월 동안 만든 VM", "3개월 된 VM"):
            for kw in ({}, {"top": 3}) if "생성된" in q else ({},):
                self.assertEqual(len(vms(ask(q, **kw))), 15, (q, kw))
        self.assertEqual(len(vms(ask("최근 만든 VM 3개"))), 3)
        self.assertEqual(len(vms(ask("최근 3개월 생성된 VM 5개"))), 5)
        self.assertEqual(len(vms(ask("최근 3개월 생성된 VM 3대", top=3))), 3)

    def test_snapshots_are_counted_as_snapshots(self):
        self.assertEqual(ask("스냅샷 있는 VM 목록")["headline"], "VM 의 스냅샷 8개를 표시합니다.")
        self.assertEqual(ask("스냅샷 있는 VM 목록", limit=5)["headline"], "전체 스냅샷 8개 중 5개를 표시합니다.")
        self.assertTrue(ask("지난달에 만든 스냅샷")["headline"].startswith("전체 스냅샷 8개 중 2개가 해당합니다."))
        self.assertEqual(ask("스냅샷 있는 VM 목록", "나머지 보여줘", limit=5)["headline"], "스냅샷 있는 VM 이어서: 전체 스냅샷 8개 중 6~8번째를 표시합니다.")
        self.assertEqual(ask("스냅샷 몇 개야?")["headline"], "스냅샷 8개(VM 8대)입니다. 표는 그 일부입니다.")
        self.assertRegex(ask("VM 목록 보여줘")["headline"], r"^전체 188대 중 15대")

    def test_a_vms_name_beside_a_question_about_hosts(self):
        for q in ("bvx-testvm02 연결 끊긴 호스트 있어?", "bvx-testvm02 가 있는 호스트 연결 상태", "연결 끊긴 호스트 있어?"):
            out = ask(q, name="bvx-testvm02")
            self.assertIn("bvx-testvm02 은(는) VM 이름입니다. 이 VM 이 있는 호스트 esx10.rainbow.lab 의 연결 상태는 지금 연결됨(connected)입니다.", out["headline"], q)
            self.assertNotIn("해당합니다", out["headline"], q)
        self.assertNotIn("연결 상태", ask("bvx-testvm02 어느 호스트에 있어?")["headline"])

    def test_the_state_of_that_host(self):
        for state, said in (("notResponding", "지금 응답 없음(notResponding)입니다"), ("disconnected", "지금 연결 끊김(disconnected)입니다"), ("", "읽지 못했습니다")):
            self.assertIn(said, host_connection.host_of_vm_line("a", "esx01", state))
        self.assertIn("답하지 못했습니다", host_connection.host_of_vm_line("a", "", ""))


class TestTheVmsByCount(unittest.TestCase):
    """"스냅샷 없는 VM" gave the VMs that have one, and "스냅샷 2개 이상인 VM" all of those."""
    MANY = {"one": at(2026, 12, 1), "two": [at(2026, 12, 1), at(2026, 10, 1)], "three": [at(2026, 12, 1)] * 3}
    NOT_READ = [{"name": "y-hidden", "runtime.powerState": "poweredOn"}]

    def test_none(self):
        for q in ("스냅샷이 없는 VM", "스냅샷 없는 VM 목록", "스냅샷없는VM", "스냅샷 안 찍은 VM 보여줘", "켜진 VM 중 스냅샷 없는 VM", "스냅샷이 하나도 없는 VM 몇 대야?", "VMs without snapshots"):
            out = ask(q)
            self.assertEqual(vms(out), ["z-none"], q)
            self.assertTrue(out["headline"].startswith("전체 9대 중 1대가 해당합니다. 스냅샷이 없는 VM 만 골랐습니다."), (q, out["headline"]))

    def test_a_vm_not_read_is_not_one_without(self):
        out = ask("스냅샷 없는 VM", unread=self.NOT_READ)
        self.assertEqual(vms(out), ["z-none"])
        self.assertIn("구성 정보를 읽지 못한 VM 1대(y-hidden)는 스냅샷이 있는지 알 수 없어", out["headline"])
        self.assertIn("스냅샷을 확인한 VM 4대 가운데 스냅샷이 5개 이상인 VM 은 없습니다.", ask("스냅샷 5개 이상인 VM", made=self.MANY, unread=self.NOT_READ)["headline"])

    def test_so_many(self):
        for q, wanted in (("스냅샷 2개 이상인 VM", ["three", "two"]), ("스냅샷이 2개인 VM", ["two"]), ("스냅샷 2개 초과인 VM", ["three"]), ("스냅샷이 여러 개인 VM", ["three", "two"]),
                          ("스냅샷 많은 VM", ["three", "two", "one"]), ("스냅샷 가장 많은 VM 2대", ["three", "two"]), ("VM별 스냅샷 개수", ["three", "two", "one"])):
            self.assertEqual(vms(ask(q, made=self.MANY)), wanted, q)

    def test_the_rest_of_them(self):
        self.assertEqual(vms(ask("스냅샷 많은 VM", "나머지 보여줘", made=self.MANY, limit=2)), ["one"])

    def test_a_question_whether_there_is_one_is_as_it_was(self):
        self.assertEqual(vms(ask("스냅샷 없어?")), list(MADE))
        self.assertIn("30일 이상 지난 스냅샷만", ask("30일 넘은 스냅샷 없는지 확인해줘")["headline"])


class TestBesideTools(unittest.TestCase):
    def test_the_halves(self):
        for q, days, absent in (("30일 넘은 스냅샷 있고 Tools 안 돌고 있는 VM", 30, False), ("Tools 없고 30일 넘은 스냅샷 있는 VM", 30, False), ("스냅샷 있고 Tools 미설치인 VM", None, False),
                                ("스냅샷 있는 VM 의 Tools 상태", None, False), ("스냅샷 없고 Tools 도 없는 VM", None, True), ("30일 넘은 스냅샷과 VMware Tools 버전 같이 보여줘", 30, False),
                                ("Tools 안 도는데 스냅샷 없는 VM", None, True)):
            read, without = snapshot_ask.beside_tools(q, NOW)
            self.assertEqual((read.min_days, without, read.unread), (days, absent, ()), q)
        self.assertEqual(snapshot_ask.beside_tools("오래된 스냅샷과 Tools 상태", NOW)[0].unread, ("오래된",))

    def test_the_answer(self):
        made = {"bvx-testvm00": at(2026, 12, 23), "rainbow-mgmt-vcf-workload-077": at(2026, 10, 1)}           # neither has Tools
        out = ask("30일 넘은 스냅샷 있고 Tools 없는 VM", made=made)
        self.assertEqual(vms(out), ["rainbow-mgmt-vcf-workload-077"])
        self.assertTrue(out["headline"].startswith("만든 지 30일 이상 지난 스냅샷이 있고 Tools 조건에 맞는 VM 1대"))
        out = ask("스냅샷 없고 Tools 없는 VM", made=made, unread=[{"name": "rainbow-mgmt-vcf-workload-035"}])
        self.assertTrue(out["headline"].startswith("스냅샷이 없고 Tools 조건에 맞는 VM"))
        self.assertIn("확인하지 못한 VM 1대", out["headline"])
        self.assertFalse(set(vms(out)) & {*made, "rainbow-mgmt-vcf-workload-035"})


class TestTheNeighboursOfAnAge(unittest.TestCase):
    def test_up_to_now(self):
        for q in ("3일 전부터 만든 스냅샷", "3일 전 이후 스냅샷", "3일간 만든 스냅샷", "3일 동안 만든 스냅샷", "3일이 안 지난 스냅샷"):
            out = ask(q)
            self.assertEqual(vms(out), ["a-today", "b-yday"], q)
            self.assertIn("최근 3일(2026-12-21 15:48부터)에 만든 스냅샷만", out["headline"], q)

    def test_older(self):
        for q in ("30일보다 오래된 스냅샷", "한 달보다 오래된 스냅샷", "30일 이상 안 지운 스냅샷", "한 달 넘게 방치된 스냅샷 있어?", "30일 동안 유지된 스냅샷", "스냅샷 30일 이상 보관한 VM"):
            out = ask(q)
            self.assertEqual(len(vms(out)), 5, q)
            self.assertIn("만든 지 30일 이상 지난 스냅샷만", out["headline"], q)
            self.assertNotIn("적용하지", out["headline"], q)

    def test_the_orders(self):
        for q in ("스냅샷 만든 순서대로", "스냅샷 나이순", "스냅샷 날짜순"):
            self.assertEqual(vms(ask(q)), OLDEST, q)
        self.assertEqual(vms(ask("스냅샷 생성일 역순")), NEWEST)

    def test_no_time_known_and_no_snapshot(self):
        self.assertIn("확인할 수 없습니다", ask("어제 만든 스냅샷 있어?", made={"u": None})["headline"])
        self.assertEqual(ask("어제 만든 스냅샷 있어?", made={"z": []})["headline"], "스냅샷 0개입니다.")

    def test_a_past_of_the_host(self):
        self.assertIn("전에 끊긴 적이 있는지는 읽지 않았습니다", ask("bvx-testvm01 호스트 끊긴 적 있어?")["headline"])
        self.assertNotIn("전에 끊긴", ask("bvx-testvm01 연결 끊긴 호스트 있어?")["headline"])


class TestTheLastOnes(unittest.TestCase):
    """What the second look at the branch left (12-24)."""

    def test_the_words_of_the_question_as_a_name(self):
        for q in ("스냅샷 없는 VM 목록 보여줘", "스냅샷 없는 VM"):
            self.assertEqual(vms(ask(q, name="스냅샷 없는 VM")), ["z-none"], q)

    def test_a_place_the_list_is_not_narrowed_by(self):
        for q, name, place in (("esx08 의 스냅샷 없는 VM", "", "esx08"), ("esx08의 스냅샷 없는 VM", "esx08", "esx08"), ("스냅샷 없는 VM", "esx08", "esx08"),
                               ("스냅샷 없는 VM", "esx08.rainbow.lab", "esx08.rainbow.lab"), ("스냅샷 없는 VM", "rainbow-cluster", "rainbow-cluster"),
                               ("rainbow-cluster 의 스냅샷 없는 VM", "", "rainbow-cluster")):
            for chat in ((q,), (q, "나머지 보여줘")):
                out = ask(*chat, name=name, unread=[{"name": f"y{i:02d}", "config.version": "vmx-21"} for i in range(20)]) if len(chat) == 1 else self.second(q, name)
                self.assertIn(f"{place} 로 좁히지 않고 이 vCenter 전체에서 찾았습니다.", out["headline"], (chat, name))
        out = ask("esx08 VM 스냅샷 오래된 순으로")
        self.assertEqual(vms(out), OLDEST)
        self.assertIn("esx08 로 좁히지 않고", out["headline"])
        self.assertEqual(ask("스냅샷 목록", name="esx99")["error"], "not_found")
        self.assertIn("esx08 로 좁히지 않고", ask("esx08 스냅샷 있고 Tools 없는 VM")["headline"])

    @staticmethod
    def second(question, name):
        service = D.build(8000)

        async def run():
            await service.query(request=question, name=name, limit=15)
            return await service.query(request="나머지 보여줘", limit=15)
        return slim_result(asyncio.run(run()))

    def test_through_the_last_day(self):
        made = {"in": NOW - timedelta(days=14, hours=5), "out": NOW - timedelta(days=15, minutes=1), "young": NOW - timedelta(days=6)}
        self.assertEqual(vms(ask("7일 이상 14일 이하 스냅샷", made=made)), ["in"])
        self.assertEqual(ask("7일 이상 14일 미만 스냅샷", made=made)["data"], [])

    def test_the_unread_of_the_vms_asked_about(self):
        unread = [{"name": "y-on", "runtime.powerState": "poweredOn"}, {"name": "y-off", "runtime.powerState": "poweredOff"},
                  {"name": "x-off", "runtime.powerState": "poweredOff", "config.version": "vmx-21"}]
        out = ask("스냅샷 없는 꺼진 VM", unread=unread)
        self.assertEqual(vms(out), ["x-off"])
        self.assertIn("읽지 못한 VM 1대(y-off)는", out["headline"])

    def test_other_ways_to_say_none(self):
        for q in ("스냅샷 없음 VM", "스냅샷 미보유 VM"):
            self.assertEqual(vms(ask(q)), ["z-none"], q)
        self.assertIn("'없이' 은(는)", ask("스냅샷 없이 도는 VM")["headline"])
        self.assertNotIn("안 만든", ask("3일 동안 만든 스냅샷 말고")["headline"])

    def test_both_readings_are_offered(self):
        for q in ("30일짜리 스냅샷", "30일 스냅샷"):
            self.assertEqual(ask(q)["next"], ["30일 이상 지난 스냅샷 보여줘", "최근 30일 스냅샷 보여줘"], q)
        self.assertNotIn("최근 30일 스냅샷 보여줘", ask("9월 30일 스냅샷")["next"])

    def test_what_the_sweep_asks_for(self):
        fleet = next(f for f in vim_client.FLEET_QUERIES if f.key == "vm_snapshots")
        self.assertLessEqual({"config.version", "config.template"}, set(fleet.properties))      # was it read, is it a VM

    def test_a_template_is_no_vm_without_one(self):
        template = [{"name": "rainbow-mgmt-vcf-workload-035", "runtime.powerState": "poweredOff", "config.version": "vmx-21", "config.template": True}]
        out = ask("스냅샷 없는 VM", unread=template)
        self.assertEqual(vms(out), ["z-none"])
        self.assertTrue(out["headline"].startswith("전체 9대 중 1대"))
        without = ask("스냅샷 없고 Tools 없는 VM", unread=template)
        self.assertNotIn("rainbow-mgmt-vcf-workload-035", vms(without))
        self.assertIn("rainbow-mgmt-vcf-workload-035", vms(ask("스냅샷 없고 Tools 없는 VM")))
        self.assertIn("전체 187대 중", without["headline"])

    def test_a_domain_beside_a_short_vcenter_name(self):
        for q, name in (("bvx-testvm01.other.lab 연결 끊긴 호스트 있어?", ""), ("연결 끊긴 호스트 있어?", "bvx-testvm01.other.lab")):
            self.assertEqual(ask(q, name=name, vc_host="bvx-testvm01")["headline"], "이 서버의 vCenter(bvx-testvm01) 기준: 전체 4대 중 연결되지 않은 호스트 0대입니다.", q)
        self.assertNotIn("이 서버의", ask("bvx-testvm01 연결 끊긴 호스트 있어?", vc_host="bvx-testvm01")["headline"])
        self.assertLessEqual(wire_len(ask("bvx-testvm01.other.lab 호스트 목록", vc_host="bvx-testvm01", cap=1000)), 1000)


class TestTheReview(unittest.TestCase):
    """The code review's sentences."""

    def test_a_year_is_no_length(self):
        for q in ("지난 2025년에 만든 스냅샷", "과거 2025년 스냅샷", "2025년에 만든 스냅샷", "작년에 만든 스냅샷", "지난 2025년 9월 스냅샷"):
            out = ask(q)
            self.assertEqual(vms(out), ["h-old"], q)
            self.assertIn("(2025-", out["headline"], q)
        self.assertEqual(len(vms(ask("최근 3년 스냅샷"))), 7)

    def test_what_no_calendar_has(self):
        for q in ("9999년에 만든 스냅샷", "0000년 스냅샷", "최근 9999년 스냅샷", "9999-12-31 스냅샷", "최근 9999개월 스냅샷 9999년"):
            out = ask(q)
            self.assertEqual(len(vms(out)), len(MADE), q)
            self.assertIn("적용하지 않았습니다", out["headline"], q)

    def test_by_the_hour(self):
        made = {"a30": NOW - timedelta(hours=30), "b40": NOW - timedelta(hours=40)}
        for q in ("36시간 이상 된 스냅샷", "snapshots older than 36 hours"):
            out = ask(q, made=made)
            self.assertEqual(vms(out), ["b40"], q)
            self.assertIn("만든 지 36시간 이상 지난 스냅샷만", out["headline"], q)

    def test_a_date_with_dots(self):
        self.assertEqual(vms(ask("2026.12.23 스냅샷")), ["b-yday"])
        self.assertEqual(vms(ask("2026/12/23에 만든 스냅샷")), ["b-yday"])

    def test_two_ends(self):
        made = {f"d{n:02d}": NOW - timedelta(days=n, minutes=1) for n in (3, 8, 13, 20)}
        for q in ("7일 이상 14일 이하 스냅샷", "7일 이상 지난 14일 이내 스냅샷", "7일에서 14일 사이 스냅샷", "일주일 이상 2주 미만 스냅샷"):
            self.assertEqual(vms(ask(q, made=made)), ["d08", "d13"], q)
        self.assertIn("적용하지 않았습니다", ask("14일 이상 7일 이하 스냅샷", made=made)["headline"])

    def test_the_condition_in_the_name_alone(self):
        self.assertEqual(vms(ask("스냅샷 보여줘", name="가장 오래된 스냅샷")), OLDEST)
        self.assertEqual(vms(ask("스냅샷 보여줘", name="가장 오래된 스냅샷 3개")), OLDEST[:3])
        self.assertEqual(vms(ask("스냅샷", name="어제")), ["b-yday"])
        self.assertEqual(vms(ask("스냅샷 최신순으로 보여줘", name="가장 오래된 스냅샷")), NEWEST)

    def test_how_the_vcenter_is_reached(self):
        q = "ks-vcs9-mgmt 연결 끊긴 호스트 있어?"
        for host in ("https://ks-vcs9-mgmt.rainbow.lab/", "ks-vcs9-mgmt.rainbow.lab:443", "KS-VCS9-MGMT.rainbow.lab.", "ks-vcs9-mgmt"):
            self.assertEqual(host_connection.without_own_vcenter(q, "", host), "연결 끊긴 호스트 있어?", host)
        for host in ("ks-vcs9-mgmt", "KS-VCS9-MGMT"):
            self.assertTrue(host_connection.without_own_vcenter("ks-vcs9-mgmt.rainbow.lab 연결 끊긴 호스트 있어?", "", host), host)


class TestTheReading(unittest.TestCase):
    def test_a_month_in_january(self):
        now = datetime(2027, 1, 3, 0, 30, tzinfo=SEOUL)
        for q, year, month in (("지난달에 만든 스냅샷", 2026, 12), ("12월에 만든 스냅샷", 2026, 12), ("1월에 만든 스냅샷", 2027, 1)):
            start = snapshot_ask.asked(q, now).start
            self.assertEqual((start.year, start.month), (year, month), q)

    def test_a_daylight_saving_hour(self):
        zone = ZoneInfo("America/New_York")
        now = datetime(2026, 11, 2, 12, 0, tzinfo=zone)
        read = snapshot_ask.asked("어제 만든 스냅샷", now)
        rows = [{"created": snapshot_ask.Stamp.of("x", datetime(2026, 11, 2, 4, 30, tzinfo=timezone.utc)), "age_days": 0}]   # 23:30 on the 1st
        self.assertEqual(snapshot_ask.pick(rows, read), rows)


if __name__ == "__main__":
    unittest.main()
