"""The VMs made some hours or minutes ago, those of a place said as `name` or by address, and the states with a time in front (sentence QA of 98b2ec94).

"1시간 전에 만든 VM" gave the 187 VMs at least an hour old and left out the one just made. "신규 VM" with name=esx08 was the whole vCenter's."""
import os
import re
import unittest
from datetime import datetime, timedelta

import demo_dryrun as D
from test_period_scope_1195 import KST, NOW, ask, head, many, rows
from test_vc_negate_1213 import KB_DIR, ask_with_kb, source
from vcenter_mcp import vm_age, vm_dropped, vm_period
from vcenter_mcp.tools import wants_kb


class TestSomeHoursAgo(unittest.TestCase):
    def test_less_than_a_day_is_since_then(self):
        for q, minutes in (("1시간 전에 만든 VM", 60), ("한 시간 전에 만든 VM", 60), ("2시간 전에 생성된 VM", 120), ("12시간 전에 만든 VM 있어?", 720), ("23시간 전 만든 VM", 1380), ("30분 전에 만든 VM", 30), ("1시간 30분 전에 만든 VM", 90),
                           ("VMs created 2 hours ago", 120), ("VMs created 30 minutes ago", 30), ("VMs created within the last 30 minutes", 30), ("2시간 전에 VM 만들었어?", 120), ("최근 30분 만든 VM", 30), ("30분 이내에 만든 VM", 30),
                           ("최근 1시간 만든 VM", 60), ("1시간 이내에 만든 VM", 60), ("2시간 전부터 만든 VM", 120)):
            read = vm_age.read(q, NOW)
            with self.subTest(q):
                self.assertEqual((read.ask.start, read.ask.end, read.ask.min_days, read.unread), (NOW - timedelta(minutes=minutes), None, None, ()))

    def test_a_day_and_more_stay(self):
        day = datetime(2026, 12, 24, tzinfo=KST)
        self.assertEqual(vm_age.read("24시간 전에 만든 VM", NOW).ask[:2], (day, day + timedelta(days=1)))
        self.assertEqual(vm_age.read("3일 전에 만든 VM", NOW).ask.start, datetime(2026, 12, 22, tzinfo=KST))
        for q, hours in (("만든 지 36시간 이상 지난 VM", 36), ("2시간 전 이전에 만든 VM", 2), ("2시간 된 VM", 2)):
            self.assertEqual(vm_age.read(q, NOW).ask[:2], (None, NOW - timedelta(hours=hours)), q)
        self.assertEqual(vm_age.read("30일 전에 만든 VM", NOW).ask.min_days, 30)

    def test_the_vm_just_made_is_in_it_and_the_start_is_said(self):
        for turns, words, ago in ((("1시간 전에 만든 VM",), "최근 1시간", 60), (("VMs created 2 hours ago",), "최근 2시간", 120), (("30분 전에 만든 VM",), "최근 30분", 30),
                                  (("2시간 전에 만든 VM", "꺼진 것만"), "최근 2시간", 120), (("30분 전에 만든 VM", "꺼진 것만", "메모리 큰 순으로"), "최근 30분", 30)):
            out, said = D.says_since(lambda turns=turns: ask(*turns), words, minutes=ago)
            with self.subTest(turns):
                self.assertEqual([r["name"] for r in rows(out)], ["bvx-testvm00"])
                self.assertTrue(said and "부터)에 만든 VM만 골랐습니다" in head(out), head(out))
        self.assertNotIn("순입니다", head(ask("2시간 전에 만든 VM", "꺼진 것만", "몇 대야?")))

    def test_a_time_with_no_verb_is_said_not_applied(self):
        for q, said in (("3일 전 VM", "3일 전"), ("지난주 VM 목록", "지난주"), ("어제 VM", "어제"), ("esx08 의 3일 전 VM", "3일 전")):
            self.assertIn(f"문장의 '{said}' 은(는) 조건으로 적용하지 않았습니다 — 지금 있는 VM 의 목록입니다", head(ask(q)), q)
        for q in ("오늘 VM 목록", "다음 주 VM 목록", "VM 목록", "web VM 목록"):
            self.assertEqual(vm_dropped.only_a_time(q), "", q)

    def test_made_in_english(self):
        self.assertEqual(vm_age.read("VMs made 2 weeks ago", NOW).ask.start, datetime(2026, 12, 11, tzinfo=KST))
        out = ask("VMs made 3 days ago")
        self.assertEqual(many(out), 1, head(out))
        self.assertIn("3일 전(", head(out))


class TestAStateUnderTheNewest(unittest.TestCase):
    def test_of_those(self):
        for first in ("신규 VM", "신규 VM 목록 보여줘", "VM 생성 현황"):
            for then, n in ((("꺼진 것만",), 63), (("켜진 것만 보여줘",), 125), (("꺼진 것만", "켜진 것만"), 125)):
                out = ask(first, *then)
                with self.subTest(first=first, then=then):
                    self.assertEqual(many(out), n, head(out))
                    days = [r["created"] for r in rows(out)]
                    self.assertEqual(days, sorted(days, reverse=True))

    def test_the_rest_asks_back_still(self):
        for turns in (("신규 VM", "호스트 목록", "꺼진 것만"), ("신규 VM 몇 대야?", "꺼진 것만"), ("신규 VM", "몇 대야?")):
            self.assertIn(ask(*turns).get("error"), ("needs_identifiers", "no_match"), turns)


class TestLatelyWithNoLength(unittest.TestCase):
    def test_the_thirty_days_hold_under_it(self):
        for first in ("최근 만든 VM", "최근에 생성된 VM 목록", "새로 만든 VM"):
            for then, n in ((("꺼진 것만",), 6), (("꺼진 것만", "켜진 것만"), 11), (("몇 대야?",), 17), (("오래된 순으로",), 17)):
                out = ask(first, *then)
                with self.subTest(first=first, then=then):
                    self.assertEqual(many(out), n, head(out))
                    self.assertRegex(head(out), r"최근 30일\(20\d\d-\d\d-\d\d(?: \d\d:\d\d)?부터\)에 만든 VM만 골랐습니다")


class TestOfAPlace(unittest.TestCase):
    setUp = D.wait_out_midnight

    @classmethod
    def setUpClass(cls):
        cls.on_it = {r["name"] for r in rows(ask("esx08 의 VM 목록"))}
        cls.made = {r["name"]: r["created"] for r in rows(ask("VM 생성일 목록"))}

    def test_the_name_and_the_address_hold(self):
        self.assertEqual(len(self.on_it), 47)
        def on_it(vm):
            return vm["host"] == "host-0"
        for q, n in (("신규 VM", 47), ("VM 생성 현황", 47), ("오래된 VM 5개", 5), ("가장 오래된 VM 3개", 3), ("최근 만든 VM", 4), ("작년에 만든 VM", len(D.made("작년", on_it))), ("이번 달 신규 VM", len(D.made("이번 달", on_it))), ("신규 VM 10개", 10),
                     ("최근 신규 VM", 4), ("최근 추가된 VM", 4), ("최근 VM 생성 현황", 4), ("최근 VM 생성 이력 보여줘", 4), ("최근에 신규 VM 목록", 4)):
            whole = [(q, {"name": "esx08"}), (q, {"name": "192.168.110.10"}), (f"esx08 의 {q}", {}), (f"esx08 에 있는 {q}", {}), (f"192.168.110.10 의 {q}", {}), (f"esx08 의 {q}", {"name": "esx08"})]
            for said, more in whole:
                out = ask(said, **more)
                with self.subTest(said=said, **more):
                    got = [r["name"] for r in rows(out)]
                    self.assertEqual(len(got), n, head(out))
                    self.assertLessEqual(set(got), self.on_it)
                    days = [self.made[x] for x in got]
                    if "오래된" in q:
                        self.assertEqual(days, sorted(self.made[x] for x in self.on_it)[:n])
                    elif n in (47, 10):
                        self.assertEqual(days, sorted((self.made[x] for x in self.on_it), reverse=True)[:n])
                    if "192" in f"{said}{more}":
                        self.assertIn("192.168.110.10 은(는) 이 호스트의 vmk0 주소입니다", head(out))

    def test_what_comes_after(self):
        self.assertIn("esx08.rainbow.lab 호스트의 VM 47대", head(ask("esx08 의 신규 VM", "꺼진 것만")))
        self.assertIn("47대 중 2대", head(ask("esx08 의 최근 신규 VM", "꺼진 것만")))
        n = len(D.made("작년", lambda vm: vm["host"] == "host-0" and vm["power"] == "POWERED_OFF"))
        self.assertIn(f"47대 중 {n}대입니다", head(ask("192.168.110.10 에 있는 작년에 만든 VM", "꺼진 것만", "몇 대야?")))

    def test_an_address_of_no_host_and_a_name_of_a_vm(self):
        self.assertIn("VM bvx-testvm01", head(ask("작년에 만든 VM", name="10.50.0.1")))
        self.assertIn("호스트를 찾지 못했습니다", head(ask("신규 VM", name="10.9.9.9")))
        self.assertIn("bvx-testvm01", head(ask("신규 VM", name="bvx-testvm01")))
        self.assertEqual(ask("오래된 VM 5개", name="no-such").get("error"), "not_found")

    def test_what_is_no_such_list(self):
        for q in ("esx08 의 신규 VM 생성 방법", "esx08 의 느린 VM", "신규 VM 추가해줘", "esx08 의 VM 목록", "오래된 스냅샷", "VM 생성일이 뭐야?"):
            self.assertEqual(vm_period.of_a_place(q, NOW), ("", ""), q)


class TestDeletedAndNeverOn(unittest.TestCase):
    def test_a_time_in_front_of_the_vm(self):
        for q in ("어제 VM 삭제된 거 있어?", "최근 VM 삭제된 거 있어?", "이번 주에 VM 지워진 거 있나요?", "VM 삭제된 거 있어?"):
            self.assertIn("삭제된 VM 은 vCenter 의 지금 목록에 남지 않아", vm_dropped.history(q), q)
        for q in ("어제 VM 삭제해도 돼?", "VM 삭제된 거 복구하는 방법", "어제 VM 삭제해줘"):
            self.assertEqual(vm_dropped.history(q), "", q)

    def test_never_on(self):
        for q in ("한 번도 켜진 적 없는 VM", "한번도 켠 적 없는 VM 있어?", "한 번도 켜진 적이 없는 VM 목록", "한 번도 켜지지 않은 VM"):
            out = ask(q)
            with self.subTest(q):
                self.assertEqual(many(out), 63)
                self.assertIn("한 번이라도 켜진 적이 있는지는 vCenter 의 목록에 없어 고르지 못했습니다", head(out))
        self.assertEqual(vm_dropped.never("한 번도 켜진 적 없는 VM 원인"), ("", ""))
        self.assertEqual(many(ask("한 번도 꺼진 적 없는 VM")), 125)


LISTED = ("어제 안 켜진 VM 목록", "어제 안 켜진 VM 있어?", "최근 일주일 안 켜진 VM 목록 보여줘", "한 번도 안 켜진 VM 목록", "재부팅 후 안 켜진 VM 목록", "어제부터 안 켜진 VM 목록", "일주일 넘게 안 켜진 VM", "esx08 에서 어제 안 켜진 VM")
SYMPTOM = ("어제 안 켜진 VM 원인", "재부팅 후 안 켜지는 VM", "재부팅 후 VM 이 안 켜져", "어제부터 VM 이 안 켜진다", "정전 후 안 켜진 VM 어떻게 해?", "장애 후 안 켜진 VM 켜는 방법")


class TestATimeInFrontOfTheState(unittest.TestCase):
    def test_the_gate(self):
        self.assertEqual([q for q in LISTED if wants_kb(q)], [])
        self.assertEqual([q for q in SYMPTOM if not wants_kb(q)], [])

    @unittest.skipUnless(os.path.isdir(KB_DIR), "no KB bundles")
    def test_with_the_documents_loaded(self):
        """159 has the documents: without them this passed on 98b2ec94, which opened KB 312675 there."""
        for q in LISTED:
            out = ask_with_kb(q)
            with self.subTest(q):
                self.assertNotEqual(source(out), "kb")
                self.assertRegex(out["headline"], r"47대 중 16대가 해당" if "esx08" in q else r"188대 중 63대가 해당")
                said = re.search(r"문장의 '([^']+)' 은\(는\) 조건으로 적용하지 않았습니다", out["headline"])
                self.assertTrue(said and "esx08" not in said.group(1), out["headline"])
        for q in SYMPTOM:
            self.assertEqual(source(ask_with_kb(q)), "kb", q)


if __name__ == "__main__":
    unittest.main()
