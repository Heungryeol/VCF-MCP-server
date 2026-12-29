"""The VMs of a creation period and what is asked next: [first sentence] x [then] x [then], against the truth of the demo's VMs (review of 98b2ec94)."""
import asyncio
import json
import os
import re
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone

import demo_dryrun as D
from vcenter_mcp import vm_age, vm_counts, vm_period, vm_scope
from vcenter_mcp.handoff import Handoff
from vcenter_mcp.tools import korean_headline

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 25, 10, 0, tzinfo=KST)
PERIODS = ("이번 달", "지난달", "9월", "작년", "올해", "작년 9월", "지난주", "어제", "오늘", "최근 7일", "최근 3개월", "3일 전", "1~3월", "지지난달", "지난 주말", "상반기", "12월 1일 이전", "12/1 이후", "2025년",
           "5월 이후 9월 이전", "11월 15일부터 12월 1일까지")
AGES = ("만든 지 90일 넘은 VM", "3개월 된 VM", "만든 지 7일 이상 14일 이하인 VM", "만든 지 36시간 이상 지난 VM", "만든 지 3일 안 된 VM")
SHAPES = ("{p}에 만든 VM", "{p} 생성된 VM 목록", "{p} VM 생성 현황", "{p}에 VM 몇 대 생성됐어?", "{p}에 만든 VM 개수", "{p} VM 생성 수", "{p} 신규 VM", "{p} 생성 VM", "esx08 에 있는 {p}에 만든 VM", "{p}에 만든 web VM")
OFF, ON = frozenset(("poweredoff",)), frozenset(("poweredon",))


def ask(*turns, **last):
    async def run():
        svc, out = D.build(60000), None
        for i, q in enumerate(turns):
            out = await svc.query(request=q, limit=300, **(last if i == len(turns) - 1 else {}))
        return out
    return asyncio.run(run())


def head(out):
    return str(out.get("headline") or korean_headline(out) or out.get("error"))


def rows(out):
    data = out.get("data")
    lines = str(data.get("table", "")).splitlines() if isinstance(data, dict) else []
    names = [c.strip() for c in lines[0].strip("| ").split("|")] if lines else []
    return [dict(zip(names, [c.strip() for c in line.strip("| ").split("|")])) for line in lines[2:]]


def many(out):
    said = head(out)
    found = re.search(r"중 (\d+)대(?:가 해당|입니다|를 표시)", said)
    return 0 if "없습니다" in said else int(found.group(1)) if found else said


class TestTheValue(unittest.TestCase):
    def test_what_is_written_reads_back(self):
        for first in [s.format(p=p) for p in PERIODS for s in SHAPES] + list(AGES):
            base = vm_period.parse(first, NOW)
            self.assertIsNotNone(base, first)
            for then in (None, "꺼진 것만", "안 꺼진 것만", "일시 중지된 것만", "메모리 큰 순으로", "이름 역순으로", "CPU 적은 순으로 5개만", "메모리 16GB 이상인 것만", "CPU 8개 이상만", "CPU 4개 이하 3개만", "상위 5개만", "몇 대야?"):
                scope = vm_period.changed(first, then, NOW) if then else base
                self.assertIsNotNone(scope, (first, then))
                again = vm_period.parse(vm_period.written(scope), NOW)
                with self.subTest(first=first, then=then, written=vm_period.written(scope)):
                    self.assertIsNotNone(again)
                    for part in ("place", "kind", "states", "ask", "bounds", "snapshots", "order", "few", "beside"):
                        if (part, bool(scope.kind)) != ("kind", False):        # "esx08 의" gets the kind from the inventory
                            self.assertEqual(getattr(again, part), getattr(scope, part), part)
                    self.assertEqual((again.made.start, again.made.end, again.made.min_days), (scope.made.start, scope.made.end, scope.made.min_days))

    def test_a_follow_up_changes_what_it_says_and_nothing_else(self):
        first = "작년에 만든 꺼진 VM 메모리 큰 순"
        base = vm_period.parse(first, NOW)
        self.assertEqual((base.states, base.order), (OFF, "memory_GiB desc"))
        self.assertEqual(vm_period.changed(first, "켜진 것만", NOW)._replace(rest=""), base._replace(states=ON, rest=""))
        self.assertEqual(vm_period.changed(first, "오래된 순으로", NOW)._replace(rest=""), base._replace(order="created asc", rest=""))
        got = vm_period.changed("작년에 만든 VM", "CPU 많은 순으로 5개만", NOW)
        self.assertEqual((got.order, got.few, got.made.said[:2]), ("cpu_count desc", 5, "작년"))
        self.assertEqual(vm_period.changed("작년에 만든 VM", "꺼진 것 빼고", NOW).states, ON)
        self.assertEqual(vm_period.changed(first, "꺼진 것 몇 대야?", NOW).ask.want, vm_counts.COUNT)

    def test_what_is_a_question_of_its_own(self):
        for then in ("전체 VM 메모리 큰 순으로", "모든 꺼진 VM 만", "꺼진 VM 목록", "VM 목록", "esx08 꺼진 것만", "데이터스토어 목록", "꺼진 것만 재부팅해줘", "메모리 사용률은?", ""):
            self.assertIsNone(vm_period.changed("작년에 만든 VM", then, NOW), then)
        for before in ("VM 목록", "작년에 만든 VM 말고", "스냅샷 목록", "이번 달 꺼진 VM 생성 현황", "30일 이상 꺼진 VM 중 최근 만든 VM", "올해 만든 VM 중 30일 넘은 것"):
            self.assertIsNone(vm_period.changed(before, "꺼진 것만", NOW), before)

    def test_only_an_order_leaves_the_rest(self):
        self.assertEqual(vm_scope.without_order("작년에 만든 VM 메모리 큰 순"), "작년에 만든 VM")
        self.assertEqual(vm_period.parse("작년에 만든 VM", NOW).order, "")

    def test_the_edges_of_a_period(self):
        scope = vm_period.parse("9월에 만든 VM", NOW)
        for at, inside in ((datetime(2026, 8, 31, 23, 59, 59, tzinfo=KST), False), (datetime(2026, 9, 1, tzinfo=KST), True), (datetime(2026, 9, 30, 23, 59, 59, tzinfo=KST), True), (datetime(2026, 10, 1, tzinfo=KST), False)):
            got = vm_scope.pick([{"name": "a", "runtime.powerState": "poweredOn", "config.createDate": at}], scope, vm_scope.EVERYWHERE)
            self.assertEqual(len(got.rows), int(inside), at)

    def test_words_not_read(self):
        for q, said in (("작년에 만든 VM 중 16GB 이상", "16gb 이상"), ("올해 만든 4cpu VM", "4cpu"), ("올해 만든 web VM", "web"), ("올해 만든 VM 중 메모리 16GB 이상", ""), ("올해 만든 VM 5개", "")):
            self.assertEqual(vm_period.parse(q, NOW).beside, said, q)
            self.assertEqual(vm_age.beside(vm_counts._bounds(q.lower())[1], NOW), said, q)


class TestAgainstTheTruth(unittest.TestCase):
    setUp = D.wait_out_midnight

    @classmethod
    def setUpClass(cls):
        cls.made = {r["name"]: r for r in rows(ask("VM 생성일 목록"))}
        cls.size = {r["name"]: r for r in rows(ask("VM 목록"))}

    def those(self, period, state=None, least=0):
        first, last = map(str, D.period_days()[period])
        return {n for n, r in self.made.items() if first <= r["created"] <= last and (state is None or r["power_state"] == state) and float(self.size[n]["memory_GiB"]) >= least}

    def test_two_follow_ups(self):
        on, off = "poweredOn", "poweredOff"
        for period in ("올해", "작년", "9월"):
            for shape in SHAPES[:8]:
                first = shape.format(p=period)
                for then, want in ((("꺼진 것만",), (off, 0)), (("켜진 것만",), (on, 0)), (("꺼진 것만", "켜진 것만"), (on, 0)), (("켜진 것만", "꺼진 것만"), (off, 0)), (("꺼진 것만", "메모리 16GB 이상인 것만"), (off, 16)),
                                   (("오래된 순으로", "꺼진 것만"), (off, 0)), (("몇 대야?", "꺼진 것만"), (off, 0)), (("꺼진 것만", "몇 대야?"), (off, 0)), (("꺼진 것 빼고",), (on, 0))):
                    with self.subTest(first=first, then=then):
                        out, truth = ask(first, *then), self.those(period, *want)
                        self.assertEqual(many(out), len(truth), head(out))
                        if then[-1] != "몇 대야?":
                            self.assertEqual({r["name"] for r in rows(out)}, truth)

    def test_the_order(self):
        year = D.longer_year()
        for first in (f"{year} VM 생성 현황", f"{year} 신규 VM", f"{year} 만든 VM", f"{year}에 VM 몇 대 생성됐어?"):
            for turns in ((first, "오래된 순으로"), (first, "꺼진 것만", "오래된 순으로"), *([] if "몇" in first else [(f"{first} 오래된 순으로",)])):
                with self.subTest(turns=turns):
                    days = [r["created"] for r in rows(ask(*turns))]
                    self.assertTrue(len(days) > 20 and days == sorted(days), days[:3])
            days = [r["created"] for r in rows(ask(first, "꺼진 것만"))]
            self.assertEqual(days, sorted(days, reverse=True))
        out = ask(f"{year} 만든 VM", "CPU 많은 순으로 5개만")
        cpus = sorted((int(self.size[n]["cpu_count"]) for n in self.those(year)), reverse=True)
        self.assertEqual([int(r["cpu_count"]) for r in rows(out)], cpus[:5])

    def test_asked_at_once(self):
        self.assertIn(f"188대 중 {len(self.those('작년', 'poweredOff'))}대입니다", head(ask("작년에 만든 VM 중 꺼진 것 몇 대야?")))
        self.assertIn("없습니다", head(ask("작년에 만든 일시 중지된 VM")))
        self.assertEqual(many(ask("작년에 만든 안 꺼진 VM")), len(self.those("작년", "poweredOn")))

    def test_the_rest_of_it(self):
        year = D.longer_year()
        n = len(D.made(year, lambda vm: vm["power"] == "POWERED_OFF"))

        async def run():
            svc = D.build(6000)
            for q in (f"{year} VM 생성 현황", "꺼진 것만", "나머지 보여줘"):
                out = await svc.query(request=q)
            return out
        self.assertIn(f"해당 {n}대의 21~{min(40, n)}번째", head(asyncio.run(run())))

    def test_what_is_not_read_says_so(self):
        self.assertIn("물은 순서로는 정렬하지 못했습니다", head(ask("작년에 만든 VM", "중요도 순으로")))
        self.assertIn("'작년' 은(는) 조건으로 적용하지 않았습니다", head(ask("작년에 만든 VM", "사용자 이름 순서대로 보여줘")))
        for q in ("이번 달 VM 생성 계획", "VM 증설 계획 알려줘"):
            out = ask(q)
            self.assertIn("계획은 vCenter 에 없는 정보", head(out))
            self.assertFalse(out.get("data"))
        self.assertRegex(head(ask("지지난달 만든 VM")), r"\d{4}년 \d{1,2}월\(")


class TestAfterAnotherServer(unittest.TestCase):
    """The third QA of the bundle: what "몇 개야?" is of, and which number is how many to show."""

    setUp = D.wait_out_midnight

    def after_ops(self, *turns):
        async def run():
            with tempfile.TemporaryDirectory() as place:
                svc = D.build(6000)
                svc.handoff = Handoff(place, "vcenter", "vcenter_query")
                for q in turns:
                    if q is None:
                        with open(os.path.join(place, "last-ops.json"), "w") as handle:
                            json.dump({"tool": "ops_query", "at": svc.handoff.last_at + 0.001}, handle)
                    else:
                        out = await svc.query(request=q)
                return out
        return asyncio.run(run())

    def test_what_another_answered_is_not_these(self):
        for q in ("몇 개야?", "몇 대야?", "꺼진 것만", "3개만", "메모리 큰 순으로", "중요도 순으로", "꺼진 건 몇 대야?"):
            with self.subTest(q):
                self.assertNotIn("작년(", head(self.after_ops("작년에 만든 VM", None, q)))      # "앞에서 보던 '작년' …" is that it is not applied
        said = f"188대 중 {len(D.made('작년'))}대입니다"
        self.assertIn(said, head(self.after_ops("작년에 만든 VM", "몇 대야?")))
        self.assertIn(said, head(self.after_ops(None, "작년에 만든 VM", "몇 대야?")))

    def test_what_they_use_now_is_operations(self):
        for q in ("메모리 사용률 높은 순으로", "CPU 사용률 높은 순으로"):
            self.assertEqual(ask("작년에 만든 VM", q).get("error"), "not_available_yet", q)

    def test_a_number_of_cpus_is_no_number_of_rows(self):
        for turns, cpus, few in ((("작년에 만든 VM 중 CPU 8개 이상",), 8, 0), (("작년에 만든 VM", "CPU 8개 이상만"), 8, 0), (("작년에 만든 VM", "CPU 8개 이상인 것만"), 8, 0), (("올해 만든 VM 중 CPU 4코어 이상",), 4, 0),
                                 (("올해 만든 VM CPU 8개 이상 3개",), 8, 3), (("올해 만든 VM", "CPU 8개 이상 3개만"), 8, 3)):
            with self.subTest(turns=turns):
                scope = vm_period.changed(*turns, NOW) if len(turns) > 1 else vm_period.parse(turns[0], NOW)
                self.assertEqual((scope.few, [b.said for b in scope.bounds]), (few, [f"CPU {cpus}개 이상"]))
        self.assertEqual(many(ask("작년에 만든 VM 중 CPU 8개 이상")), len(D.made("작년", lambda vm: vm["cpu"] >= 8)))
        year = D.longer_year()
        self.assertEqual(many(ask(f"{year} 만든 VM 중 CPU 4코어 이상")), len(D.made(year, lambda vm: vm["cpu"] >= 4)))
        out = ask(f"{year} 만든 VM 중 메모리 32GB 이상 5개")
        self.assertEqual((many(out), len(rows(out))), (len(D.made(year, lambda vm: vm["mem_mib"] >= 32 * 1024)), 5))
        self.assertEqual(len(rows(ask("작년에 만든 VM", "10대만"))), 10)
        for q in ("올해 만든 VM 10개 이상", "올해 만든 VM 10대 넘는"):
            self.assertEqual(getattr(vm_period.parse(q, NOW), "few", 0), 0, q)

    def test_the_first_five_said_with_a_word_more(self):
        for q in ("상위 5개만", "상위 5개만 보여줘", "위에서 5개만", "메모리 큰 순 상위 5개"):
            out = ask("작년에 만든 VM", q)
            with self.subTest(q):
                self.assertEqual((many(out), len(rows(out))), (len(D.made("작년")), 5), head(out))
        self.assertIn("'작년' 은(는) 조건으로 적용하지 않았습니다", head(ask("작년에 만든 VM", "하위 5개만")))

    def test_the_sizes_with_what_stands_beside_them(self):
        big, year = len(D.made("작년", lambda vm: vm["cpu"] >= 8)), D.longer_year()
        off = len(D.made("작년", lambda vm: vm["cpu"] >= 8 and vm["power"] == "POWERED_OFF"))
        small = len(D.made(year, lambda vm: vm["cpu"] <= 4))
        for turns, n in ((("작년에 만든 VM 중 CPU 8개 이상 메모리 큰 순",), big), ((f"{year} 만든 VM 중 CPU 4개 이하 몇 대야?",), small), (("작년에 만든 VM 중 CPU 8개 이상", "꺼진 것만"), off), (("만든 지 90일 넘은 VM 5개",), 144)):
            self.assertEqual(many(ask(*turns)), n, turns)

    def test_only_right_behind_the_list(self):
        # A question that leaves the last one as it was ("… 여유 공간은?") had "꺼진 것만" go on with the VMs before it.
        for q in ("꺼진 것만", "몇 대야?"):
            self.assertNotIn("작년", head(ask("작년에 만든 VM", "rainbow-sr01-ds-01 여유 공간은?", q)), q)

    def test_states_said_over_and_over_cost_nothing(self):
        for text in ("켜진 안 " * 40, "켜진안" * 66, "꺼진 켜진 안 " * 25, "꺼진 " * 66, "작년에 만든 " + "켜진 안 " * 38 + "VM"):
            start = time.monotonic()
            vm_counts._bounds(text)
            vm_period.parse(text[:200], NOW)
            vm_period.changed("작년에 만든 VM", text[:60], NOW)
            self.assertLess(time.monotonic() - start, 0.5, text[:20])      # 0.01 s here; it was 35

    def test_none_of_the_size_is_not_none_made(self):
        self.assertIn("만든 VM 가운데 물으신 조건에 맞는 것은 없습니다", head(ask("작년에 만든 VM", "CPU 8개 넘는 것만")))


class TestTheNameBesideIt(unittest.TestCase):
    setUp = D.wait_out_midnight

    def test_a_vm_is_no_place_and_a_host_is_looked_up_once(self):
        self.assertIn("bvx-testvm01 은(는)", head(ask("작년에 만든 VM 목록", name="bvx-testvm01")))

        async def run():
            svc, seen = D.build(6000), []
            real = svc._place_of

            async def place_of(*args):
                seen.append(args)
                return await real(*args)
            svc._place_of = place_of
            return await svc.query(request="작년에 만든 VM 목록", name="esx08"), seen
        out, seen = asyncio.run(run())
        n = len(D.made("작년", lambda vm: vm["host"] == "host-0"))
        self.assertIn(f"47대 중 {n}대가 해당합니다", head(out))
        self.assertEqual(len(seen), 1)


if __name__ == "__main__":
    unittest.main()
