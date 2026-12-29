"""Five kinds of wrong or silently widened answers left on the 1.2 list (#1195), measured on main 4afc3051 (2026-12-25)."""
import asyncio
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import demo_dryrun
from vcenter_mcp import snapshot_ask, subject_by, vim_client, vm_age
from vcenter_mcp.pointing import host_of_asked
from vcenter_mcp.tools import korean_headline

NOW = datetime(2026, 12, 25, 10, 0, tzinfo=timezone(timedelta(hours=9)))
ALL = len(demo_dryrun.VMS)


def ask(*turns, **last):
    service = demo_dryrun.build(4000)
    for i, q in enumerate(turns):
        out = asyncio.run(service.query(request=q, limit=20, **(last if i == len(turns) - 1 else {})))
    return out


def head(out):
    return str(out.get("headline") or korean_headline(out) or "")


def ages(out):
    table = str((out.get("data") or {}).get("table") or "")
    return [int(line.split("|")[3]) for line in table.splitlines()[2:] if line.startswith("|")]


class TestWhenAVmWasMade(unittest.TestCase):
    """"만든 지 90일 이상 된 VM" was the VMs of the last ninety days."""

    setUp = demo_dryrun.wait_out_midnight

    def test_older_than_is_not_younger_than(self):
        old = [a for a in (v["age"] for v in self._raw()) if a >= 90]
        for q in ("만든 지 90일 이상 된 VM", "만든 지 3개월 넘은 VM", "만든지 3개월넘은VM", "생성된 지 90일 지난 가상 머신 보여줘", "3개월 된 VM", "90일 넘은 VM 목록", "90 일 넘은 VM들",
                  "vms older than 90 days", "VMs created more than 90 days ago", "VM 중에 만든 지 90일 넘은 것", "90일 이전에 만든 VM", "만든 지 90일 넘은 web VM"):
            with self.subTest(sentence=q):
                out = ask(q)
                self.assertIn(f"{len(old)}대가 해당", head(out))
                self.assertTrue(ages(out) and min(ages(out)) >= 90, ages(out)[:3])
                self.assertIn("만든 지 90일 이상 지난 VM만 골랐습니다.", head(out))

    def _raw(self):
        rows = vim_client._created_rows([{"name": v["name"], "config.createDate": v["created"]} for v in demo_dryrun.VMS])
        return [{"name": r["name"], "age": r["age_days"]} for r in rows]

    def test_a_year_and_a_day_of_the_calendar(self):
        for q in ("작년에 만든 VM", "만든 지 1년 넘은 VM", "3개월 넘지 않은 VM", "만든 지 3일 안 된 VM"):
            with self.subTest(sentence=q):
                out = ask(q)
                self.assertRegex(head(out), r"VM만 골랐습니다|VM은 없습니다")
                self.assertNotIn(f"전체 {ALL}대 중 20대를 표시", head(out))
        self.assertLess(max(ages(ask("3개월 넘지 않은 VM"))), 91)

    def test_none_is_said_of_the_period(self):
        self.assertIn(f"만든 지 3650일 이상 지난 VM은 없습니다(전체 VM {ALL}대).", head(ask("만든 지 10년 넘은 VM")))

    def test_an_unknown_date_is_counted(self):
        rows, q = [{"name": "a", "age_days": 100}, {"name": "b", "age_days": None}], "만든 지 90일 넘은 VM"
        self.assertEqual([r["name"] for r in vm_age.pick(rows, [2400.0, None], q, NOW)], ["a"])
        self.assertIn("생성일을 모르는 1대는 넣지 않았습니다", vm_age.line(q, NOW, rows, rows[:1]))
        self.assertIn("확인할 수 없습니다", vm_age.line(q, NOW, rows[1:], []))

    def test_every_way_to_say_a_period(self):
        """Against the truth of each, one VM on either side of every edge (sentence QA of 346c8d44)."""
        def day(y, m, d=1):
            return NOW.replace(year=y, month=m, day=d, hour=0)
        edges = [day(2025, 1), day(2025, 9), day(2025, 10), day(2026, 1), day(2026, 7), day(2026, 9), day(2026, 9, 30), day(2026, 10), day(2026, 12), day(2027, 1),
                 *(NOW - timedelta(days=n) for n in (14, 90, 91, 365, 366))]
        made = sorted({e + timedelta(seconds=s) for e in edges for s in (-1, 0, 1)})
        made = [m for m in made if m <= NOW]
        rows = [{"name": str(i), "age_days": (NOW - m).days} for i, m in enumerate(made)]
        hours = [(NOW - m).total_seconds() / 3600 for m in made]

        def aged(n):
            return lambda m: (NOW - m).days >= n

        def between(a=None, b=None):
            return lambda m: (a is None or m >= a) and (b is None or m < b)
        young = between(NOW - timedelta(days=90))
        for fits, sentences in (
                (aged(90), ("만든 지 90일 이상 된 VM", "생성 후 90일 이상 된 VM", "생성 후 90일 지난 VM", "생성된 후 90일 넘은 VM", "생성 90일 이상 VM", "90일 전에 만든 VM", "3개월 전에 만든 VM", "배포한 지 90일 넘은 VM",
                            "VMs over 90 days old", "VMs at least 90 days old", "만든 지 90일 넘은 web VM", "esx08 에 있는 만든 지 90일 넘은 VM")),
                (young, ("만든 지 90일 안 된 VM", "90일 이내에 만든 VM", "최근 90일 동안 만든 VM", "만든 지 90일 이하 된 web VM", "만든 후 90일 안 된 VM", "VMs less than 90 days old", "VMs created within 90 days",
                         "VMs no more than 90 days old", "VMs newer than 90 days")),
                (between(None, day(2026, 12)), ("12월 1일 이전에 만든 VM", "12월 1일 전에 만든 VM", "12월 이전에 만든 VM", "12월 1일 이전에 만든 web VM")),
                (between(None, day(2026, 9, 30)), ("9월 30일 이전 생성된 VM",)), (between(None, day(2025, 9)), ("2025년 9월 1일 이전에 만든 VM", "작년 9월 1일 이전에 만든 VM", "2025-09-01 이전에 만든 VM")),
                (between(day(2026, 12)), ("12월 1일 이후에 만든 VM", "12월 1일부터 만든 VM")), (between(None, day(2026, 10)), ("9월 30일까지 만든 VM",)),
                (between(day(2025, 9), day(2025, 10)), ("작년 9월에 만든 VM", "지난해 9월 생성된 VM", "2025년 9월에 만든 VM")), (between(day(2026, 9), day(2026, 10)), ("9월에 만든 VM", "올해 9월에 만든 VM")),
                (between(day(2025, 9), day(2026, 1)), ("2025년 9월부터 12월까지 만든 VM", "2025년 9월에서 12월 사이에 만든 VM")),
                (between(day(2026, 9), day(2026, 10)), ("9월 1일부터 9월 30일까지 만든 VM", "9월 1일부터 30일까지 만든 VM", "2026-09-01부터 2026-09-30까지 생성된 VM", "9월 1일~9월 30일 만든 VM")),
                (between(day(2026, 12)), ("생성일이 2026-12-01 이후인 VM",)), (between(day(2025, 9), day(2026, 7)), ("작년 9월부터 올해 6월까지 만든 VM", "2025년 9월부터 6월까지 만든 VM")),
                (between(day(2025, 1), day(2026, 1)), ("작년에 만든 VM", "생성일이 작년인 VM", "rainbow-cluster 에서 작년에 만든 VM", "VMs created last year")), (between(day(2026, 1), day(2026, 7)), ("상반기에 만든 VM", "올해 상반기 생성된 VM")),
                (between(None, day(2025, 1)), ("재작년까지 만든 VM", "VMs created before 2025")), (between(day(2025, 9)), ("VMs created after 2025-09-01",))):
            want = {r["name"] for r, m in zip(rows, made) if fits(m)}
            self.assertTrue(want and len(want) < len(rows))
            for q in sentences:
                with self.subTest(sentence=q):
                    self.assertEqual({r["name"] for r in vm_age.pick(rows, hours, q, NOW)}, want)

    def test_a_period_that_is_not_read_picks_nothing(self):
        rows = [{"name": "a", "age_days": 1}, {"name": "b", "age_days": 400}]
        for q in ("13/1 이전에 만든 VM", "월말에 만든 VM", "작년 web 에 만든 VM", "30일 이상 꺼진 VM 중 최근 만든 VM", "만든 지 90일 넘은 VM 말고", "만든 지 90일 넘은 VM 빼고 VM 목록"):
            with self.subTest(sentence=q):
                self.assertIs(vm_age.pick(rows, [24.0, 9600.0], q, NOW), rows)
                self.assertIn("은(는) 생성일 조건으로 적용하지 않았습니다", vm_age.line(q, NOW, rows, rows))

    def test_an_unknown_date_is_last_among_the_oldest(self):
        rows = [{"name": "a", "age_days": 1}, {"name": "b", "age_days": 400}, {"name": "c", "age_days": None}]
        self.assertEqual([r["name"] for r in vm_age.pick(rows, [24.0, 9600.0, None], "만든 지 오래된 VM", NOW)], ["b", "a", "c"])

    def test_the_words_beside_the_period(self):
        self.assertIn("문장의 'web' 은(는) 조건으로 적용하지 않았습니다.", head(ask("만든 지 90일 넘은 web VM")))
        n = len(demo_dryrun.made("작년"))                          # nineteen in the last days of December, most of the lab in January
        shown = f"188대 중 {n}대가 해당합니다. " + "그중 20대를 표시합니다. " * (n > 20)
        self.assertIn(f"rainbow-cluster 클러스터의 VM 188대 — {shown}작년", head(ask("rainbow-cluster 에서 작년에 만든 VM")))
        self.assertIn("47대 중 36대가 해당합니다. 그중 20대를 표시합니다. 만든 지 90일 이상 지난 VM만 골랐습니다. 문장의 'web' 은(는) 조건으로 적용하지 않았습니다.", head(ask("esx08 에 있는 만든 지 90일 넘은 web VM")))
        for q in ("만든 지 90일 넘은 꺼진 VM", "만든 지 90일 넘은 VM 목록 보여줘", "esx08 에 있는 VM"):
            with self.subTest(sentence=q):
                self.assertNotIn("적용하지 않았습니다", head(ask(q)))

        year = demo_dryrun.longer_year()
        for q, said in ((f"{year} 만든 VM 중 30일 넘은 것", "30일"), (f"{year} 만든 VM 중 꺼진 지 30일 넘은 것", "30일")):
            with self.subTest(sentence=q):
                self.assertIn(f"만든 VM만 골랐습니다. 문장의 '{said}' 은(는) 조건으로 적용하지 않았습니다.", head(ask(q)))

    def test_not_switched_on_for_so_long_is_off(self):
        for q in ("90일 이상 안 켜진 VM", "3개월 동안 안 켜진 VM", "한 달 넘게 안 켜진 VM"):
            with self.subTest(sentence=q):
                self.assertIn("63대가 해당", head(ask(q)))                          # the ones that are on came: the other way round

    def test_the_oldest_of_them(self):
        for q in ("만든 지 90일 이상 된 VM 중 가장 오래된 것 3개", "만든 지 오래된 VM 3개"):
            with self.subTest(sentence=q):
                got = ages(ask(q))
                self.assertEqual(got, sorted([r["age"] for r in self._raw()], reverse=True)[:3])
                self.assertIn("생성일이 오래된 순입니다", head(ask(q)))

    def test_time_of_something_else_is_not_the_making(self):
        for q in ("3개월 넘게 꺼진 VM", "꺼진 지 30일 넘은 VM", "3개월 동안 안 켜진 VM", "업타임 3개월 넘은 VM", "백업한 지 3개월 넘은 VM", "어제 변경된 VM", "어제 VM",
                  "최근 30일 VM", "3개월 된 VM 말고 1년 된 VM", "3개월 넘은 VM 빼고 VM 목록", "3개월 넘은 스냅샷 있는 VM", "8코어 넘은 VM",
                  "rainbow-cluster 에서 3개월 넘은 VM"):
            with self.subTest(sentence=q):
                self.assertIsNone(vm_age.asked(q, NOW))
                self.assertEqual(vm_age.as_made(q, NOW), "")
        self.assertIsNone(vm_age.read("30일 이상 꺼진 VM 중 최근 만든 VM", NOW).ask)

    def test_a_stretch_read_before_is_as_it_was(self):
        for q in ("9월에 만든 VM", "지난주 생성된 VM", "이번 달에 만든 VM", "올해 만든 VM", "최근 30일 안에 생성된 VM 있어?", "최근 24시간 안에 생성된 VM", "VMs created in the last 30 days"):
            with self.subTest(sentence=q):
                self.assertNotIn("골랐", head(ask(q)))
                # Midnight into a new month during the run: the lab, dated at its start, has none of that month yet.
                period = {"이번 달에 만든 VM": "이번 달", "올해 만든 VM": "올해"}.get(q)
                self.assertIn("대가 해당" if period is None or demo_dryrun.made(period) else "VM은 없습니다", head(ask(q)))
        self.assertEqual(vm_age.asked("2025년 9월 이후에 만든 VM", NOW).start, NOW.replace(year=2025, month=9, day=1, hour=0))

    def test_a_week_keeps_the_line_that_says_since_when(self):
        # #1218 said it for this sentence; the one reader had dropped it.
        out, said = demo_dryrun.says_since(lambda: ask("최근 일주일에 생성된 VM"), "최근 일주일", days=7)
        self.assertTrue(said and "에 만든 VM만 골랐습니다" in head(out), head(out))

    def test_a_period_not_read_is_said(self):
        self.assertIn("'13/1' 은(는) 생성일 조건으로 적용하지 않았습니다", head(ask("13/1 이전에 만든 VM")))
        self.assertNotIn("적용하지 않았습니다", head(ask("VM 생성일 알려줘")))

    def test_the_next_page_keeps_the_period(self):
        service = demo_dryrun.build(2800)
        asyncio.run(service.query(request="3개월 넘은 VM", limit=20))
        out = asyncio.run(service.query(request="나머지 보여줘", limit=20))
        self.assertTrue(ages(out) and min(ages(out)) >= 90)


class TestTheSnapshotSentences(unittest.TestCase):

    def test_when_the_oldest_was_made(self):
        for q in ("가장 오래된 스냅샷 언제 만들었어?", "제일 오래된 스냅샷은 언제 찍었어", "가장 오래된 스냅샷 며칠 됐어?", "가장 오래된 스냅샷 만든 지 얼마나 됐어?",
                  "가장 오래된 스냅샷은 며칠 된 거야?"):
            with self.subTest(sentence=q):
                self.assertEqual(snapshot_ask.asked(q, NOW).order, snapshot_ask.OLD)
        self.assertEqual(snapshot_ask.asked("최근 스냅샷 언제 찍었어?", NOW).order, snapshot_ask.NEW)
        for q in ("가장 오래된 스냅샷 언제 지웠어?", "오래된 스냅샷 언제 지워야 해?"):
            with self.subTest(sentence=q):
                self.assertEqual(snapshot_ask.asked(q, NOW).order, "")

    def test_at_most(self):
        for q, days in (("14일 이하 된 스냅샷 목록", 14), ("3일 이내 된 스냅샷", 3), ("snapshots not older than 3 days", 3), ("snapshots no older than 2 weeks", 14),
                        ("snapshots newer than 7 days", 7), ("snapshots no more than 14 days old", 14)):
            with self.subTest(sentence=q):
                read = snapshot_ask.asked(q, NOW)
                self.assertEqual((read.start, read.end, read.min_days), (NOW - timedelta(days=days), None, None))
        self.assertEqual(snapshot_ask.asked("snapshots older than 3 days", NOW).min_days, 3)

    def test_a_date_before_a_length(self):
        self.assertEqual((snapshot_ask.asked("12월 1일 이전에 만든 스냅샷", NOW).end, snapshot_ask.asked("12월 1일 이전에 만든 스냅샷", NOW).min_days), (NOW.replace(day=1, hour=0), None))

    def test_between(self):
        read = snapshot_ask.asked("7일 이상 14일 이하 된 스냅샷", NOW)
        self.assertEqual((read.start, read.end), (NOW - timedelta(days=15), NOW - timedelta(days=7)))
        self.assertEqual(snapshot_ask.asked("14일 이하 안 된 스냅샷", NOW).said, "")
        self.assertEqual(snapshot_ask.asked("snapshots less than 3 GB", NOW).said, "")


class TestAVmByItsAddress(unittest.TestCase):

    def test_the_answer_is_that_vms(self):
        for q, said in (("10.50.0.1 VM 스냅샷 있어?", "스냅샷이 없습니다"), ("10.50.0.1 VM 메모리 얼마야?", "bvx-testvm01 메모리: 8 GiB"),
                        ("VM 10.50.0.1 Tools 버전 알려줘", "bvx-testvm01 VMware Tools:"), ("10.60.0.1 VM 디스크 정보", "bvx-testvm01 디스크 1개"),
                        ("IP가 10.50.0.1인 VM CPU 몇 개야?", "bvx-testvm01 vCPU: 4")):
            with self.subTest(sentence=q):
                self.assertRegex(head(ask(q)), r"^IP 10\.[56]0\.0\.1 는 VM bvx-testvm01 의 주소입니다\.")
                self.assertIn(said, head(ask(q)))
        self.assertIn("esx09", str(ask("10.50.0.1 VM 어느 호스트에 있어?")["data"]))
        self.assertIn("bvx-testvm01에는 스냅샷이 없습니다", head(ask("스냅샷 있어?", name="10.50.0.1")))
        self.assertIn("bvx-testvm01 메모리", head(ask("VM 메모리는?", name="10.50.0.1")))

    def test_a_vm_named_like_a_host(self):
        with mock.patch.dict(demo_dryrun.VMS[1], {"name": "esx09-holodeck-911b"}):
            self.assertRegex(head(ask("10.50.0.1 VM 메모리 얼마야?")), r"VM esx09-holodeck-911b 의 주소입니다\. esx09-holodeck-911b 메모리: ")

    def test_this_vm_after_it_is_that_vm(self):
        self.assertIn("bvx-testvm01 디스크 1개", head(ask("10.50.0.1 VM 스냅샷 있어?", "이 VM 디스크 정보")))

    def test_a_host_or_nobody_is_said(self):
        self.assertIn("VM 이 아니라 호스트의 주소입니다. 호스트 esx09", head(ask("192.168.110.11 VM 스냅샷 있어?")))
        self.assertIn("찾을 수 없습니다", head(ask("10.99.9.9 VM 디스크 정보")))

    def test_two_vms_with_it_are_not_chosen_between(self):
        service = demo_dryrun.build(4000)
        real = service.vim.collect_ip_owners

        async def twice():
            raw = await real()
            on = [v for v in raw["vms"] if v["guest.net"]][:2]
            on[1]["guest.net"], on[1]["guest.ipAddress"] = on[0]["guest.net"], on[0]["guest.ipAddress"]
            return raw
        service.vim.collect_ip_owners = twice
        out = asyncio.run(service.query(request="10.50.0.1 VM 스냅샷 있어?"))
        self.assertIn("VM 을 하나로 정할 수 없어", out["headline"])
        self.assertNotIn("스냅샷이 없습니다", out["headline"])

    def test_the_addresses_are_read_once(self):
        for q in ("10.50.0.1 VM 스냅샷 있어?", "192.168.110.11 VM 스냅샷 있어?", "10.99.9.9 VM 디스크 정보"):
            with self.subTest(sentence=q):
                service = demo_dryrun.build(4000)
                with mock.patch.object(service.vim, "collect_ip_owners", wraps=service.vim.collect_ip_owners) as read:
                    asyncio.run(service.query(request=q))
                self.assertEqual(read.call_count, 1)

    def test_not_read_is_not_none(self):
        service = demo_dryrun.build(4000)

        async def fails():
            raise RuntimeError("no")
        service.vim.collect_ip_owners = fails
        self.assertIn("확인하지 못했습니다", asyncio.run(service.query(request="10.50.0.1 VM 스냅샷 있어?"))["headline"])

    def test_two_addresses_reach_the_guest_table(self):
        self.assertEqual(subject_by.of_several("10.50.0.1, 10.50.0.2 VM 상태"), "IP 가 10.50.0.1, 10.50.0.2 인 VM 상태")
        self.assertIn("게스트 주소가 10.50.0.1, 10.50.0.2 인 VM 2대입니다", head(ask("10.50.0.1 과 10.50.0.2 VM")))
        for q in ("10.50.0.1, 10.50.0.2 VM 스냅샷", "10.50.0.1, 10.50.0.2 말고 VM 목록", "10.50.0.1, 10.50.0.999 VM 상태", "10.50.0.1 VM 상태"):
            with self.subTest(sentence=q):
                self.assertEqual(subject_by.of_several(q), "")

    def test_sentences_left_alone(self):
        for q in ("10.50.0.1 VM 스냅샷 찍어줘", "10.50.0.1 VM 스냅샷 삭제해줘", "10.50.0.1 VM 스냅샷 말고 디스크", "10.50.0.1 VM 3일 넘은 스냅샷", "VIP 10.50.0.1 VM 스냅샷",
                  "NFS 10.50.0.1 데이터스토어", "10.50.0.1/24 VM 스냅샷", "10.50.0.999 VM 스냅샷", "10.50.0.1 에 있는 VM 스냅샷", "10.50.0.1 VM CPU 사용률",
                  "10.50.0.1 VM 메모리 사용량", "10.50.0.1 VM 네트워크 끊겨요", "10.50.0.1 VM 네트워크 어때?", "10.50.0.1 VM 메모리 늘리면?", "10.50.0.1 VM 이벤트", "10.50.0.1 VM 상태"):
            with self.subTest(sentence=q):
                self.assertIsNone(subject_by.asked(q))
        self.assertIsNone(subject_by.asked("10.50.0.1 VM 스냅샷 있어?", name="10.50.0.2"))
        self.assertIsNone(subject_by.asked("데이터스토어 목록", name="10.50.0.1"))
        self.assertEqual(subject_by.asked("10.50.0.1 스냅샷 있어?").who, "10.50.0.1")
        self.assertIsNone(subject_by.asked("10.50.0.11 VM 스냅샷 있어?", name="10.50.0.1"))            # one in the other's text


class TestTheHostAVmRunsOn(unittest.TestCase):

    def test_it_is_that_vms_host_and_not_the_last_one(self):
        for q in ("bvx-testvm01 돌고 있는 호스트 버전", "bvx-testvm01 이 있는 호스트 버전", "bvx-testvm01 VM이 올라가 있는 esxi 호스트의 빌드 번호는?"):
            with self.subTest(sentence=q):
                self.assertRegex(head(ask("esx10 호스트 정보", q)), r"^bvx-testvm01 은\(는\) esx09\.rainbow\.lab 에 있습니다\. esx09\.rainbow\.lab: VMware ESXi")
        self.assertIn("메모리 30%", head(ask("bvx-testvm01 이 돌고 있는 호스트 상태 어때?")))
        self.assertIn("esx09.rainbow.lab 의 VM 47대", head(ask("bvx-testvm01 있는 호스트 VM 목록")))

    def test_that_host_beside_a_vm_is_that_vms(self):
        # esx10's version was given for "bvx-testvm01 돌고 있는 그 호스트 버전", and "이 있는 그 호스트" was asked back (#1190).
        for q in ("bvx-testvm01 돌고 있는 그 호스트 버전", "bvx-testvm01 떠 있는 그 호스트 버전"):
            with self.subTest(sentence=q):
                self.assertIn("esx09.rainbow.lab: VMware ESXi", head(ask("esx10 호스트 정보", q)))
        self.assertEqual(ask("esx10 호스트 정보", "bvx-testvm01 돌고 있는 그 호스트 CPU 사용률").get("error"), "not_available_yet")

    def test_its_uptime(self):
        out = ask("bvx-testvm01 있는 호스트 업타임")
        self.assertRegex(head(out), r"^bvx-testvm01 은\(는\) esx09\.rainbow\.lab 에 있습니다\. esx09\.rainbow\.lab 업타임 12일 3시간\(.+ 부팅\), CPU 사용량 .+, 메모리 사용량 ")
        self.assertIn("esx09.rainbow.lab 의 VM 47대", head(ask("bvx-testvm01 있는 호스트 업타임", "이 호스트 VM 목록")))

    def test_this_host_after_it_is_that_host(self):
        self.assertIn("esx09.rainbow.lab 의 VM 47대", head(ask("bvx-testvm01 돌고 있는 호스트 버전", "이 호스트 VM 목록")))

    def test_sentences_left_alone(self):
        for q in ("bvx-testvm01 없는 호스트 버전", "bvx-testvm01 이 돌고 있지 않은 호스트", "bvx-testvm01 있는 호스트 재부팅해줘", "bvx-testvm01 있는 호스트 유지보수 모드로 넣어줘",
                  "bvx-testvm01 있는 호스트 CPU 사용률", "bvx-testvm01 있는 호스트 알람", "bvx-testvm01 있는 호스트 연결 끊겼어?", "bvx-testvm01 있는 데이터스토어 여유 공간",
                  "bvx-testvm01 있는 호스트가 죽으면?", "bvx-testvm01 있는 호스트 버전이랑 메모리"):
            with self.subTest(sentence=q):
                self.assertEqual(host_of_asked(q)[0], "")
        # The model filled in the host shown last: the VM's is meant still (#1219).
        self.assertIn("esx09.rainbow.lab: VMware ESXi", head(ask("esx10 호스트 정보", "bvx-testvm01 있는 호스트 버전", name="esx10")))

    def test_where_it_was_is_not_where_it_is(self):
        for q in ("bvx-testvm01 돌던 호스트 버전", "bvx-testvm01 이 있었던 그 호스트 버전", "bvx-testvm01 만든 그 호스트 버전", "bvx-testvm01 옮길 호스트 버전"):
            self.assertEqual(host_of_asked(q)[0], "", q)

    def test_what_is_asked_of_it_in_other_words(self):
        for q, said in (("bvx-testvm01 이 있는 호스트 관리 IP", "esx09.rainbow.lab 의 관리 IP"), ("bvx-testvm01 이 있는 호스트 MTU", "VMkernel 어댑터 3개"), ("bvx-testvm01 이 있는 호스트 메모리", "메모리 30%"),
                        ("bvx-testvm01 이 있는 호스트에 VM 몇 대야?", "호스트 esx09.rainbow.lab: 47대"), ("bvx-testvm01 이 있는 호스트 가동 시간 알려줘", "업타임 12일")):
            self.assertIn(said, head(ask(q)), q)

    def test_a_word_that_is_no_vm_changes_nothing(self):
        self.assertRegex(head(ask("GPU 있는 호스트 모델")), "GPU 장착")
        self.assertIn("rainbow-cluster 클러스터의 ESXi 호스트", head(ask("rainbow-cluster 있는 호스트 버전")))
        self.assertIsNone(re.search("esx10", head(ask("esx10 호스트 정보", "nope-vm-01 있는 그 호스트 버전"))))

    def test_two_vms_of_one_name_on_two_hosts_are_not_one(self):
        service = demo_dryrun.build(4000)
        real = service.vim.collect

        async def twins(kind, props, *a, **k):
            rows = await real(kind, props, *a, **k)
            if props == ["name", "runtime.host"]:
                other = next(r for r in rows if r["runtime.host"]._moId != next(x for x in rows if x["name"] == "bvx-testvm01")["runtime.host"]._moId)
                return rows + [dict(other, name="bvx-testvm01")]
            return rows
        service.vim.collect = twins
        self.assertNotIn("은(는) 호스트", head(asyncio.run(service.query(request="bvx-testvm01 있는 호스트 버전"))))


if __name__ == "__main__":
    unittest.main()
