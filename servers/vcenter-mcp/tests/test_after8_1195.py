"""What was still dropped without a word after the bundle of 12-25: an order beside one address, an order or a later refinement beside a creation
period, the next page of a list that was not cut, and dates written "12/1" (#1195)."""
import asyncio
import dataclasses
import re
import unittest
from datetime import datetime, timedelta, timezone

import demo_dryrun as D
from vcenter_mcp import vm_age, vm_dropped, vm_period, vm_scope
from vcenter_mcp.tools import korean_headline
from vcenter_mcp.vim_client import _local_now

PERIOD = "만든 지 90일 이상 지난 VM만 골랐습니다."


def ask(*turns, **last):
    async def run():
        svc, out = D.build(6000), None
        for i, q in enumerate(turns):
            out = await svc.query(request=q, **(last if i == len(turns) - 1 else {}))
        return out
    return asyncio.run(run())


def head(out):
    return str(out.get("headline") or korean_headline(out) or out.get("error"))


def rows(out):
    data = out.get("data")
    lines = str((data or {}).get("table", "")).splitlines() if isinstance(data, dict) else []
    names = [c.strip() for c in lines[0].strip("| ").split("|")] if lines else []
    return [dict(zip(names, [c.strip() for c in line.strip("| ").split("|")])) for line in lines[2:]] if lines else list(data or [])


def on_esx08(vm):
    return vm["host"] == "host-0"


class TestOneVmByItsAddress(unittest.TestCase):
    def test_an_order_beside_it_is_that_vms_answer(self):
        for q, has in (("10.50.0.1 VM 메모리 큰 순으로", "메모리: 8 GiB"), ("10.50.0.1 VM CPU 많은 순", "vCPU: 4"), ("IP 10.50.0.1 인 VM 메모리 큰 순", "메모리: 8 GiB"),
                       ("10.50.0.1 VM 이름순으로 보여줘", "켜짐"), ("10.50.0.1 VM 꺼진 것만", "켜짐")):
            with self.subTest(sentence=q):
                said = head(ask(q))
                self.assertIn("IP 10.50.0.1 는 VM bvx-testvm01 의 주소입니다. VM 한 대라", said)
                self.assertIn("적용하지 않았습니다", said)
                self.assertIn(has, said)
        self.assertIn("메모리: 8 GiB", head(ask("VM 메모리 큰 순으로", name="10.50.0.1")))

    def test_an_address_of_no_vm(self):
        self.assertIn("찾을 수 없습니다", head(ask("10.99.9.9 VM 메모리 큰 순으로")))
        self.assertIn("호스트의 주소입니다", head(ask("192.168.110.10 VM 메모리 큰 순으로")))

    def test_several(self):
        self.assertRegex(head(ask("10.50.0.1, 10.50.0.2 VM 메모리 큰 순")), r"인 VM 2대입니다\. 물은 순서로는 정렬하지 못했습니다")

    def test_a_whole_list_says_the_address_was_not_applied(self):
        for q in ("10.50.0.1 VM 5개만", "10.50.0.1 VM 말고 메모리 큰 순", "메모리 큰 순으로 10.50.0.1 VM"):
            with self.subTest(sentence=q):
                self.assertEqual(head(ask(q)).count("'10.50.0.1' 은(는) 조건으로 적용하지 않았습니다"), 1)
        for q in ("VM 메모리 큰 순으로", "vCenter 10.0.0.10 의 VM 목록"):
            self.assertNotIn("적용하지", head(ask(q)))


class TestAPeriodAndMore(unittest.TestCase):
    setUp = D.wait_out_midnight

    def test_an_order_by_a_column(self):
        for q in ("만든 지 90일 넘은 VM 메모리 큰 순", "만든 지 90일 넘은 VM 중 메모리 큰 것", "90일 넘은 VM 메모리 큰 순으로 보여줘"):
            with self.subTest(sentence=q):
                out = ask(q)
                self.assertIn(f"144대가 해당합니다. 그중 20대를 표시합니다. {PERIOD} 메모리가 큰 순입니다.", head(out))
                sizes = [float(r["memory_GiB"]) for r in rows(out)]
                self.assertEqual((len(sizes), sizes), (20, sorted(sizes, reverse=True)))
        out = ask("만든 지 90일 넘은 꺼진 VM CPU 많은 순 5개")
        self.assertEqual({r["power_state"] for r in rows(out)}, {"poweredOff"})
        self.assertIn("48대가 해당합니다. 그중 5대", head(out))

    def test_the_same_vms_as_without_the_order(self):
        for period in ("작년에 만든", "최근 30일 만든", "만든 지 90일 안 넘은", "12월 1일 이전에 만든", "만든 지 1년 넘은"):
            with self.subTest(period=period):
                many = [re.search(r"(\d+)대가 해당", head(ask(f"{period} VM{by}"))).group(1) for by in ("", " 메모리 큰 순")]
                self.assertEqual(*many)

    def test_none_and_an_unknown_date(self):
        self.assertEqual(head(ask("만든 지 10년 넘은 VM 메모리 큰 순")), "만든 지 3650일 이상 지난 VM은 없습니다(전체 VM 188대).")
        scope = vm_period.asked("작년에 만든 VM 메모리 큰 순", _local_now())
        picked = vm_scope.pick([{"name": "a", "runtime.powerState": "poweredOn"}], scope, vm_scope.EVERYWHERE)
        self.assertEqual((picked.rows, picked.unread), ([], 1))               # said, and not "none"

    def test_a_word_beside_it_is_still_said(self):
        said = head(ask("만든 지 90일 넘은 web VM 메모리 큰 순"))
        self.assertIn("'web' 은(는) 조건으로 적용하지 않았습니다. 메모리가 큰 순입니다.", said)
        self.assertIn(f"47대 중 {len(D.made('작년', on_esx08))}대가 해당합니다", head(ask("esx08 에 있는 작년에 만든 VM 메모리 큰 순")))

    def test_snapshots_of_them(self):
        year = D.longer_year()
        n = len(D.made(year, lambda vm: not vm["snap"]))
        out = ask(f"{year} 만든 VM 중 스냅샷 없는 것")
        self.assertRegex(head(out), rf"188대 중 {n}대가 해당합니다.*{year}\S*에 만든 VM만 골랐습니다\. 스냅샷이 없는 VM 만 골랐습니다")
        self.assertRegex(head(ask(f"{year} 만든 VM 중 스냅샷 없는 것 몇 대야?")), rf"^전체 VM 188대 중 {n}대입니다")
        self.assertIsNone(vm_period.asked("올해 만든 스냅샷 없는 VM", _local_now()))        # the snapshots may be this year's

    def test_what_follows_stays_in_the_period(self):
        first = "만든 지 90일 넘은 VM"
        for then, has in (("오래된 순으로", "144대가 해당합니다. 그중 20대를 표시합니다. " + PERIOD + " 생성일이 오래된 순입니다"), ("메모리 큰 순으로", PERIOD + " 메모리가 큰 순입니다"),
                          ("꺼진 것만", "48대가 해당합니다"), ("켜진 것만 보여줘", "96대가 해당합니다"), ("그중에 꺼진 VM만", "48대가 해당합니다"), ("10개만", "144대가 해당합니다. 그중 10대"),
                          ("이름순으로", PERIOD + " 이름순입니다")):
            with self.subTest(then=then):
                said = head(ask(first, then))
                self.assertIn(has, said)
                self.assertIn(PERIOD, said)
        said = head(ask(first, "꺼진 것만", "오래된 순으로"))
        self.assertIn("48대가 해당합니다", said)
        self.assertIn("48대가 해당합니다", head(ask(first, "나머지", "꺼진 것만")))
        year = D.longer_year()
        n = len(D.made(year, lambda vm: not vm["snap"] and vm["power"] == "POWERED_OFF"))
        self.assertIn(f"188대 중 {n}대가 해당합니다", head(ask(f"{year} 만든 VM 중 스냅샷 없는 것", "꺼진 것만")))

    def test_what_is_a_question_of_its_own_does_not(self):
        first = "만든 지 90일 넘은 VM"
        for turns in ((first, "꺼진 VM 목록"), (first, "모든 꺼진 VM 만"), (first, "VM 목록", "오래된 순으로"), (first, "esx08 호스트 정보", "오래된 순으로")):
            with self.subTest(turns=turns):
                self.assertNotIn("90일", head(ask(*turns)))
        for then in ("esx08 꺼진 것만", "데이터스토어 목록", "전체 VM 메모리 큰 순으로"):
            self.assertIsNone(vm_period.changed(first, then, _local_now()), then)


MAKING = ("{p} VM 생성 현황", "{p} VM 생성 목록", "{p} VM 생성 내역", "{p} VM 생성 수", "{p} VM 생성 건수", "{p} VM 생성일 목록", "{p}에 VM 몇 대 생성됐어?", "{p} VM 몇 대 만들어졌어?",
          "{p}에 VM 몇 대 만들었어?", "{p} 생성 VM", "{p} 생성 VM 목록", "{p} 신규 생성 VM 목록", "{p} 신규 VM", "VM {p} 생성 목록", "VM 생성 현황 {p}", "{p}에 VM 생성했어?", "{p} 생성된 VM 몇 대야?")


class TestAnyWayToSayTheMaking(unittest.TestCase):
    setUp = D.wait_out_midnight

    def test_the_period_is_read_whatever_the_verb(self):
        # QA of c03995a8: the period went without a word behind every one of these but the last, or "최근 7일" became thirty days.
        def many(out):
            said = head(out)
            found = re.search(r"중 (\d+)대가 해당", said)
            return int(found.group(1)) if found else 0 if "은 없습니다" in said else said
        made = {period: {vm["name"] for vm in D.made(period)} for period in D.period_days()}
        for period, want in (*((period, len(those)) for period, those in made.items()), ("최근 7일", 5), ("최근 3개월", 44)):      # a length back from now holds the same VMs on every day
            for how in MAKING:
                q = how.format(p=period).replace("최근 7일에", "최근 7일간").replace("최근 3개월에", "최근 3개월간")
                with self.subTest(sentence=q):
                    out = ask(q)
                    self.assertEqual(many(out), want)
                    if period in made:                     # two periods may hold as many VMs: which ones, and the days said, tell them apart
                        self.assertLessEqual({r["name"] for r in rows(out)}, made[period])
                        if how not in ("{p} VM 생성일 목록", "{p} 생성된 VM 몇 대야?") or not want:       # these two say the days only of none
                            self.assertIn(D.said_days(period), head(out))
        for q, period in (("VMs created last month", "지난달"), ("how many VMs were created this month", "이번 달"), ("VM creation this month", "이번 달"),
                          ("new VMs this week", "이번 주"), ("이번 달 새로 만든 거 VM 몇 대야", "이번 달")):
            out = ask(q)
            self.assertEqual(many(out), len(made[period]), q)
            self.assertLessEqual({r["name"] for r in rows(out)}, made[period], q)

    def test_thirty_days_only_where_no_length_is_said(self):
        self.assertIn("17대가 해당합니다", head(ask("최근 만든 VM")))
        self.assertIn("188대 중 20대를 표시합니다.", head(ask("VM 생성 현황")))

    def test_recently_with_no_length(self):
        said = f"기간을 말하지 않아 최근 30일({_local_now() - timedelta(days=30):%Y-%m-%d}부터)로 읽었습니다."
        for q in ("최근 만든 VM", "새로 만든 VM 목록", "recently created VMs"):
            with self.subTest(sentence=q):
                self.assertIn("17대가 해당합니다.", head(ask(q)))
                self.assertIn(said, head(ask(q)))
        for q in ("최근 7일 만든 VM", "이번 달 새로 만든 VM", "VM 생성 현황", "신규 VM 목록", "최근 신규 VM 이슈", "최근 변경된 VM"):
            self.assertNotIn("기간을 말하지", head(ask(q)), q)

    def test_what_is_not_read_is_said(self):
        for q, word in (("이번 달 말고 지난달 VM 생성 현황", "'이번 달', '지난달'"), ("이번 달 꺼진 VM 생성 현황", "'이번 달'"), ("월말 VM 생성 현황", "'월말'"), ("어제 VM 생성 실패한 작업", "'어제'"), ("9월 VM 생성 현황 15일", "'9월', '15일'")):
            with self.subTest(sentence=q):
                self.assertIn(f"문장의 {word} 은(는) 생성일 조건으로 적용하지 않았습니다", head(ask(q)))

    def test_what_follows(self):
        n = len(D.made("이번 달", lambda vm: vm["power"] == "POWERED_OFF"))
        days = f"이번 달{D.said_days('이번 달')}에 만든 VM"
        # None only when the run came over midnight into a new month: the lab is dated at its start.
        self.assertIn(f"188대 중 {n}대가 해당합니다. {days}만" if n else days, head(ask("이번 달 VM 생성 현황", "꺼진 것만")))

    def test_a_day_some_days_ago(self):
        for q, day in (("3일 전에 만든 VM", 3), ("사흘 전에 만든 VM", 3), ("VMs created 3 days ago", 3), ("2주 전에 만든 VM", 14), ("2일 전 만든 VM", 2)):
            with self.subTest(sentence=q):
                self.assertIn(f"전({_local_now() - timedelta(days=day):%Y-%m-%d})에 만든 VM", head(ask(q)))
        for q, said in (("3일 이상 지난 VM", "만든 지 3일 이상 지난"), ("3일 전 이전에 만든 VM", "만든 지 3일 이상 지난"), ("3일 전부터 만든 VM", "최근 3일("), ("90일 전에 만든 VM", "만든 지 90일 이상 지난"),
                        ("3개월 전에 만든 VM", "만든 지 90일 이상 지난"), ("한 달 전에 만든 VM", "만든 지 30일 이상 지난"), ("3일 전에 만든 스냅샷", "만든 지 3일 이상 지난")):
            with self.subTest(sentence=q):
                self.assertIn(said, head(ask(q)))

    def test_ends_of_the_calendar(self):
        at = datetime(2028, 2, 10, 10, 0, tzinfo=timezone(timedelta(hours=9)))
        for q, end in (("작년 12월 1일부터 2월 28일까지 만든 VM", (2028, 2, 29)), ("2026년 12월 1일부터 2월 28일까지 만든 VM", (2027, 3, 1)), ("작년 12월부터 2월까지 만든 VM", (2028, 3, 1))):
            got = vm_age.read(q, at).ask                   # was a ValueError: 2027 has no 29th
            self.assertEqual((got.end.year, got.end.month, got.end.day), end, q)
        got = vm_age.read("5월 이후 9월 이전에 만든 VM", at.replace(month=12)).ask
        self.assertEqual((got.start.month, got.end.month, got.end.day), (5, 9, 1))

    def test_a_weekend(self):
        sunday = datetime(2026, 12, 27, 10, 0, tzinfo=timezone(timedelta(hours=9)))
        for q, at, first in (("지난 주말에 만든 VM", sunday - timedelta(days=2), 19), ("지난 주말에 만든 VM", sunday, 19), ("이번 주말에 만든 VM", sunday, 26), ("지난 주말에 만든 VM", sunday + timedelta(days=1), 26)):
            got = vm_age.read(q, at).ask
            self.assertEqual((got.start.day, (got.end - got.start).days), (first, 2), (q, at))
        self.assertEqual(vm_age.read("이번 주말에 만든 VM", sunday - timedelta(days=2)).unread, ("'이번 주말'",))      # not begun


class TestAPlaceAndAPeriod(unittest.TestCase):
    setUp = D.wait_out_midnight

    def test_those_of_the_place(self):
        n = len(D.made("작년", on_esx08))
        shown = f"{n}대가 해당합니다. " + "그중 20대를 표시합니다. " * (n > 20)
        for q, kw in (("esx08 에 있는 작년에 만든 VM", {}), ("작년에 만든 VM 목록", {"name": "esx08"})):
            self.assertTrue(head(ask(q, **kw)).startswith(f"esx08.rainbow.lab 호스트의 VM 47대 — 47대 중 {shown}작년{D.said_days('작년')}에 만든 VM만"))
        self.assertIn(f"rainbow-cluster 클러스터의 VM 188대 — 188대 중 {len(D.made('작년'))}대", head(ask("작년에 만든 VM 목록", name="rainbow-cluster")))
        out = ask("esx08 에 있는 만든 지 90일 넘은 VM", "꺼진 것만")
        self.assertIn("47대 중 12대가 해당합니다", head(out))
        self.assertIn("21~36번째", head(ask("esx08 에 있는 만든 지 90일 넘은 VM", "나머지")))

    def test_one_vm(self):
        self.assertRegex(head(ask("만든 지 90일 넘은 VM", name="bvx-testvm01")), r"^bvx-testvm01 은\(는\) 만든 지 90일 이상 지난 VM이 아닙니다\. 생성일은 20\d\d-\d\d-\d\d입니다")
        its = next(year for year in ("올해", "작년") if D.made(year, lambda vm: vm["name"] == "bvx-testvm01"))      # thirteen days old: last year's in early January
        self.assertRegex(head(ask(f"{its} 만든 VM", name="bvx-testvm01")), rf"^bvx-testvm01 은\(는\) {its}\S*에 만든 VM입니다")
        self.assertEqual(ask("작년에 만든 VM 목록", name="no-such-01").get("error"), "not_found")

    def test_a_bound(self):
        out = ask("작년에 만든 VM 중 메모리 16GB 이상인 것 메모리 큰 순")
        n = len(D.made("작년", lambda vm: vm["mem_mib"] >= 16 * 1024))
        self.assertIn(f"188대 중 {n}대가 해당합니다", head(out))
        self.assertIn("메모리 16GB 이상 조건도 적용했습니다. 메모리가 큰 순입니다.", head(out))
        self.assertTrue(all(float(r["memory_GiB"]) >= 16 for r in rows(out)))


class TestAWordInFrontOfVm(unittest.TestCase):
    def test_no_vm_by_that_name(self):
        self.assertIn("'no-such' 은(는) 이름을 찾지 못해 조건으로 적용하지 않았습니다", head(ask("no-such VM 메모리")))
        self.assertIn("'rainbow-cluster' 은(는) 조건으로 적용하지 않았습니다", head(ask("rainbow-cluster VM Tools 버전")))
        self.assertIn("8 GiB", head(ask("bvx-testvm01 VM 메모리")))
        for q in ("top10 VM CPU", "hot-add VM 메모리", "esx-top VM CPU 확인", "esx08 은 메모리 0.5tb, 4cpu VM 몇 대 생성 가능?"):
            self.assertNotIn("적용하지", head(ask(q)), q)

    def test_this_vm_after_it_is_that_vm(self):
        for first in ("bvx-testvm01 VM 메모리", "10.50.0.1 VM 스냅샷 있어?"):
            self.assertIn("bvx-testvm01", head(ask("bvx-testvm00 상세 정보", first, "이 VM IP 뭐야?")), first)

    def test_deleted_said_behind(self):
        for q in ("VM 삭제된 거 있어?", "VM 중에 어제 삭제된 것 있어?"):
            self.assertIn("삭제된 VM 이 없다는 뜻은 아닙니다", head(ask(q)))

    def test_not_switched_on_with_a_time_in_front_is_off(self):
        for q in ("어제 안 켜진 VM 목록", "최근 일주일 안 켜진 VM 목록", "한 번도 안 켜진 VM 목록", "재부팅 후 안 켜진 VM 있어?", "이번 주 안 켜진 VM"):
            with self.subTest(sentence=q):                 # they were the 125 that are on
                self.assertRegex(head(ask(q)), r"63대가 해당합니다.*적용하지 않았습니다")
        self.assertNotIn("63대", head(ask("Tools 안 켜진 VM")))

    def test_a_state_said_in_full(self):
        said = head(ask("전원이 꺼진 상태인 VM 목록"))
        self.assertIn("63대가 해당합니다", said)
        self.assertNotIn("적용하지", said)


class TestWhatGoesOnFromAList(unittest.TestCase):
    """Follow-ups that asked for a name or counted everything (#1195)."""

    def test_only_those_of_a_plain_list(self):
        for first, then, n in (("VM 목록", "꺼진 것만", 63), ("VM 목록 보여줘", "켜진 것만 보여줘", 125), ("꺼진 VM 목록", "켜진 것만", 125)):
            with self.subTest(first=first, then=then):
                self.assertIn(f"{n}대가 해당합니다", head(ask(first, then)))
        self.assertEqual(ask("VM 목록", "호스트 목록", "꺼진 것만").get("error"), "needs_identifiers")

    def test_how_many_of_them(self):
        for turns, said in ((("만든 지 90일 넘은 VM", "몇 대야?"), "188대 중 144대입니다"), (("만든 지 90일 넘은 VM", "꺼진 것만", "총 몇 대야?"), "188대 중 48대입니다"),
                            (("이번 달 VM 생성 현황", "몇 대야?"), f"188대 중 {len(D.made('이번 달'))}대입니다"), (("최근 만든 VM", "몇 대야?"), "188대 중 17대입니다"), (("esx08 의 꺼진 VM 목록", "총 몇 대야?"), "VM 47대 중 16대입니다"),
                            (("esx08 의 VM 목록", "몇 대야?"), "47대"), (("rainbow-cluster 의 꺼진 VM 목록", "몇 대야?"), "188대 중 63대"), (("esx08 의 꺼진 VM 몇 대야?",), "VM 47대 중 16대입니다")):
            with self.subTest(turns=turns):
                self.assertIn(said, head(ask(*turns)))

    def test_a_bound_on_the_vms_of_a_period(self):
        said = head(ask("만든 지 90일 넘은 VM", "메모리 16GB 이상인 것만"))
        self.assertRegex(said, r"90대가 해당합니다.*90일 이상 지난 VM만 골랐습니다\. 메모리 16GB 이상 조건도 적용했습니다")
        self.assertIn("30대가 해당합니다", head(ask("만든 지 90일 넘은 VM", "메모리 16GB 이상인 것만", "꺼진 것만")))

    def test_the_oldest_of_the_recent(self):
        out = ask("최근 만든 VM", "오래된 순으로")
        days = [r["created"] for r in rows(out)]
        self.assertEqual((len(days), days), (17, sorted(days)))
        self.assertIn("생성일이 오래된 순입니다", head(out))


class TestTheObjectSaid(unittest.TestCase):
    def test_whether_the_vm_of_an_address_is_on(self):
        for q in ("10.50.0.1 VM 켜져 있어?", "10.50.0.1 VM 꺼져 있나요?"):
            self.assertIn("의 주소입니다. bvx-testvm01: 켜짐", head(ask(q)), q)

    def test_some_of_a_hosts_vms_by_its_address(self):
        for q in ("192.168.110.10 에 있는 VM 5개만", "192.168.110.10 에 있는 VM 5개만 보여줘"):
            out = ask(q)
            self.assertIn("47대 중 5대를 표시합니다. 192.168.110.10 은(는) 이 호스트의 vmk0 주소입니다", head(out))
            self.assertEqual(len(rows(out)), 5)
        self.assertIn("게스트 주소입니다", head(ask("10.50.0.1 에 있는 VM 5개만")))

    def test_the_sizes_of_a_places_vms(self):
        for q, place in (("esx08 VM 메모리", "esx08.rainbow.lab 호스트"), ("esx08 VM CPU", "esx08.rainbow.lab 호스트"), ("rainbow-cluster VM 메모리", "rainbow-cluster 클러스터")):
            with self.subTest(sentence=q):
                out = ask(q)
                self.assertIn(place, head(out))
                self.assertTrue({"cpu_count", "memory_GiB"} <= set(rows(out)[0]))
        self.assertIn("21~40번째", head(ask("esx08 VM 메모리", "나머지")))
        self.assertIn("bvx-testvm01 메모리: 8 GiB", head(ask("bvx-testvm01 VM 메모리")))

    def test_the_uptime_of_this_host(self):
        for q, kw in (("이 호스트 업타임은?", {}), ("이 호스트 업타임", {"name": "이호스트"}), ("업타임 알려줘", {"name": "이 호스트의"}), ("그 호스트 가동 시간 알려줘", {})):
            with self.subTest(sentence=q, **kw):
                self.assertRegex(head(ask("esx10 호스트 정보", q, **kw)), r"^esx10\.rainbow\.lab 업타임 \d+일")
        self.assertEqual(ask("업타임 알려줘", name="이 호스트의").get("error"), "no_previous_object")

    def test_this_vcenters_own_name_before_the_pointer(self):
        async def run(q):
            svc = D.build(6000)
            svc.config = dataclasses.replace(svc.config, vc_host="ks-vcs9-mgmt.rainbow.lab")
            await svc.query(request="esx10 호스트 정보")
            return await svc.query(request=q)
        self.assertIn("esx10.rainbow.lab", head(asyncio.run(run("ks-vcs9-mgmt 의 이 호스트 버전"))))
        self.assertEqual(asyncio.run(run("ks-vcs7 의 이 호스트 버전")).get("error"), "no_previous_object")


class TestTheNextPage(unittest.TestCase):
    def test_it_says_again_what_was_not_applied(self):
        for q, said in (("백업 안 된 VM", "'백업 안 된'"), ("esx08 의 느린 VM", "'느린'"), ("30일 이상 꺼져 있는 VM", "'30일 이상'"), ("만든 지 90일 넘은 web VM", "'web'"),
                        ("rainbow-cluster 의 Tools 꺼진 VM", "'rainbow-cluster'")):
            with self.subTest(sentence=q):
                for turns in ((q, "나머지 보여줘"), (q, "나머지", "나머지"), (q, "esx08 호스트 정보", "나머지")):
                    said_now = head(ask(*turns))
                    if "번째" in said_now:                 # a third page there may be none of
                        self.assertEqual(said_now.count(f"{said} 은(는) 조건으로 적용하지 않았습니다"), 1, turns)
                self.assertIn("번째", head(ask(q, "나머지 보여줘")))

    def test_not_of_another_list(self):
        # A name nothing has may be this vCenter's own, which only the gateway knows: it takes the note out of every page (test_legacy_targets).
        self.assertIn("'no-such' 은(는) 이름을 찾지 못해", head(ask("no-such 의 VM 목록", "나머지")))
        for turns in (("백업 안 된 VM", "VM 목록", "나머지"), ("백업 안 된 VM", "esx08 의 VM 목록", "나머지"), ("VM 목록", "나머지")):
            with self.subTest(turns=turns):
                self.assertNotIn("적용하지", head(ask(*turns)))


class TestWhatIsNotRead(unittest.TestCase):
    def test_the_events_of_a_vm(self):
        for q in ("bvx-testvm01 VM 이벤트", "VM 이벤트 보여줘", "어제 VM 이벤트 목록"):
            with self.subTest(sentence=q):
                out = ask(q)
                self.assertIn("이벤트가 없다는 뜻은 아닙니다", head(out))
                self.assertFalse(out.get("data"))
        self.assertIn("없다는 뜻은 아닙니다", head(ask("bvx-testvm01 VM 이벤트", name="bvx-testvm01")))
        for q in ("VM 이벤트 알람", "VM 이벤트 보는 방법", "bvx-testvm01 VM 로그인 실패 이벤트", "VM 전원 이벤트", "이벤트 목록"):
            self.assertEqual(vm_dropped.events(q), "", q)

    def test_the_creation_date_of_no_vm(self):
        for kw in ({}, {"name": "esx09"}):
            self.assertIn("esx09.rainbow.lab 호스트의 생성일은 이 서버가 읽지 않아", head(ask("esx09 생성일", **kw)))
        self.assertIn("rainbow-cluster 클러스터의 생성일은", head(ask("rainbow-cluster 생성일 알려줘")))
        self.assertIn("'foo-01' 인 VM 을 찾지 못했습니다(VM 188대 확인)", head(ask("foo-01 생성일")))
        self.assertIn("1대가 해당합니다", head(ask("bvx-testvm01 생성일")))
        for q in ("스냅샷 생성일", "VM 생성일 목록"):
            self.assertNotIn("읽지 않아", head(ask(q)), q)


class TestDates(unittest.TestCase):
    def test_a_month_and_a_day_with_a_slash(self):
        day = _local_now() - timedelta(days=20)            # the lab has no snapshot older than 90 days: from March there was none before 12/1
        for q, same in (("12/1 이전에 만든 VM", "12월 1일 이전에 만든 VM"), ("12/01 이후에 만든 VM", "12월 1일 이후에 만든 VM"), ("11/15부터 12/1까지 만든 VM", "11월 15일부터 12월 1일까지 만든 VM"),
                        (f"{day.month}/{day.day} 이전 스냅샷", f"{day.month}월 {day.day}일 이전 스냅샷"), ("90일 전 이전에 만든 VM", "90일 이전에 만든 VM"), ("3개월 전 이전에 만든 VM", "3개월 이전에 만든 VM")):
            with self.subTest(sentence=q):
                self.assertEqual(head(ask(q)), head(ask(same)))
                self.assertIn("만 골랐습니다", head(ask(q)))

    def test_what_is_no_date(self):
        self.assertIn("'13/1' 은(는) 생성일 조건으로 적용하지 않았습니다", head(ask("13/1 이전에 만든 VM")))
        self.assertNotIn("1월 2일", head(ask("CPU 1/2 이상 VM")))


if __name__ == "__main__":
    unittest.main()
