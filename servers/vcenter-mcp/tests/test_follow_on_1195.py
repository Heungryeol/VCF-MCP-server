"""What is asked next, in the words people end it with, and after one that was not read (third QA of the bundle before this: 141 of 1,012 wrong, silently)."""
import asyncio
import time
import unittest
from unittest import mock

import demo_dryrun as D
from labdays import FULL, made
from test_period_scope_1195 import NOW, ask, head, many, rows
from vcenter_mcp import vm_dropped, vm_period, vm_scope
from vcenter_mcp.tools import korean_headline
from vcenter_mcp.turn_memory import Boundary, ContextBox
from vcenter_mcp.vim_client import _local_now

F = "작년에 만든 VM"


class TestTheWaysToSayIt(unittest.TestCase):
    def test_the_state(self):
        for q in ("꺼져 있는 것만요", "전원 꺼진 애들만", "꺼진 건요?", "꺼진 거요", "그 중에 꺼진 VM은?", "only powered off", "just the ones that are powered off", "꺼진 것들만 보여주세요"):
            self.assertEqual(vm_period.changed(F, q, NOW).states, frozenset(("poweredoff",)), q)
            self.assertEqual(many(ask(F, q)), made("작년", off=True), q)

    def test_the_order_and_how_many(self):
        for q, order in (("오래된 것부터 보여줘", "created asc"), ("메모리 큰 것부터", "memory_GiB desc"), ("sort by memory", "memory_GiB desc"), ("sorted by cpu", "cpu_count desc"), ("oldest first", "created asc"), ("order by name", "name asc")):
            self.assertEqual(vm_period.changed(F, q, NOW).order, order, q)
        self.assertEqual(vm_period.changed(F, "top 5", NOW).few, 5)
        self.assertEqual(many(ask(F, "how many?")), made("작년"))
        self.assertEqual(many(ask(F, "메모리 16GB 이상인 거요")), made("작년", mem=16))

    def test_what_is_no_such_follow_up(self):
        for q in ("꺼진 게 왜 이렇게 많아?", "sort by memory usage", "이 중 web 만", "하위 5개만", "고마워", "powered off hosts only", "전체 VM 중 꺼진 것만요"):
            self.assertIsNone(vm_period.changed(F, q, NOW), q)


class TestAfterOneNotRead(unittest.TestCase):
    def test_the_period_holds(self):
        for between in ("하위 5개만", "이 중 web 만", "고마워", "뭐라고?"):
            for q, n in (("꺼진 것만", made("작년", off=True)), ("몇 대야?", made("작년"))):
                out = ask(F, between, q)
                with self.subTest(between=between, then=q):
                    self.assertEqual(many(out), n, head(out))
                    self.assertIn("작년(", head(out))

    def test_not_after_an_answer_of_something_else(self):
        for between in (("호스트 목록",), ("rainbow-sr01-ds-01 여유 공간은?",), ("하위 5개만", "호스트 목록"), ("하위 5개만", "VM 목록"), ("하위 5개만", "rainbow-sr01-ds-01 여유 공간은?")):
            self.assertNotIn("작년", head(ask(F, *between, "꺼진 것만")), between)

    def test_after_the_order_that_is_operations(self):
        out = ask(F, "메모리 많이 쓰는 순으로", "꺼진 것만")
        self.assertEqual(many(out), made("작년", off=True))
        self.assertIn("작년(", head(out))

    def test_another_period_said_is_not_forgotten(self):
        for q, n, said in (("올해는?", made("올해", off=True), "올해("), ("그럼 이번 달은?", made("이번 달", off=True), "이번 달(")):
            self.assertIn(said, head(ask(F, q)))
            out = ask(F, q, "꺼진 것만")
            self.assertEqual(many(out), n, q)
            self.assertIn(said, head(out))
        self.assertEqual(many(ask(F, "꺼진 것만", "올해는?")), made("올해", off=True))
        self.assertNotIn("작년(", head(ask(F, "재작년은 어때?", "꺼진 것만")))
        for q in ("esx08은?", "메모리는?", "올해 꺼진 것은?"):
            self.assertIsNone(vm_period.changed(F, q, NOW), q)

    def test_a_table_of_every_vm_says_so(self):
        for q in ("Tools 꺼진 것만", "IP 알려줘", "하위 5개만"):
            self.assertIn("앞에서 보던 '작년' 은(는) 조건으로 적용하지 않았습니다", head(ask(F, q)), q)


class TestAListNotCutByWhatWasBefore(unittest.TestCase):
    """What is not read is answered with every VM: the place and the sizes of the list before are said not to be applied, as its period is."""

    def test_the_place_and_the_sizes(self):
        for first, q, was in (("esx08 의 VM 목록", "하위 5개만", "esx08"), ("esx08 의 VM 목록", "Tools 꺼진 것만", "esx08"), ("esx08 의 VM 목록", "show only the powered on VMs", "esx08"),
                              ("esx08 의 VM 목록", "CPU 많은 순서로 다시", "esx08"), ("rainbow-cluster 의 VM 목록", "show only the powered on VMs", "rainbow-cluster"), ("메모리 32GB 이상 VM 목록", "show only the powered on VMs", "메모리 32GB 이상")):
            self.assertIn(f"앞에서 보던 '{was}' 은(는) 조건으로 적용하지 않았습니다", head(ask(first, q)), (first, q))

    def test_and_again_after_it(self):
        for between in (("하위 5개만",), ("이 중 web 만",), ("하위 5개만", "나머지 보여줘")):
            self.assertIn("앞에서 보던 'esx08' 은(는) 조건으로 적용하지 않았습니다", head(ask("esx08 의 VM 목록", *between, "하위 5개만")), between)
        self.assertNotIn("앞에서 보던", head(ask("esx08 의 VM 목록", "하위 5개만", "VM 목록", "꺼진 것만")))
        self.assertNotIn("앞에서 보던", head(ask("esx08 의 VM 목록", "하위 5개만", "호스트 목록", "10개만")))

    def test_not_in_another_conversation_nor_long_after(self):
        # A question that is answered in any conversation, with every VM: "하위 5개만" is refused in a new one, and so said nothing either way.
        q, note = "show only the powered on VMs", "앞에서 보던 'esx08'"

        async def run(session_after, later, turns=False):
            svc, who = D.build(60000), ["one"]
            svc.turns.session_key = lambda: who[0]
            token = ContextBox.BOUNDARY.set(None)
            try:
                for said in ("esx08 의 VM 목록", "하위 5개만", "하위 5개만"):
                    ContextBox.BOUNDARY.set(Boundary() if turns else None)          # each of them a turn of the gateway's
                    await svc.query(request=said, limit=300)
                ContextBox.BOUNDARY.set(Boundary([(("another",), {})]) if turns else None)      # the last one was answered by something else
                who[0], real = session_after, time.time
                with mock.patch("time.time", lambda: real() + later):
                    out = await svc.query(request=q, limit=300)
            finally:
                ContextBox.BOUNDARY.reset(token)
            self.assertEqual(many(out), 125, head(out))
            return head(out)
        self.assertIn(note, asyncio.run(run("one", 0)))
        self.assertIn(note, asyncio.run(run("one", 0, True)))
        for session, later, turns in (("two", 0, False), ("one", 86400, False), ("two", 0, True)):
            self.assertNotIn("esx08", asyncio.run(run(session, later, turns)), (session, later, turns))

    def test_not_of_a_question_of_its_own(self):
        for first, q in (("esx08 의 VM 목록", "꺼진 VM 목록"), ("esx08 의 VM 목록", "VM 목록"), ("esx08 의 VM 목록", "꺼진 것만"), ("VM 목록", "꺼진 것만"), ("esx08 의 VM 목록", "나머지 보여줘"), ("esx08 의 VM 목록", "호스트 목록"),
                         ("꺼진 VM 목록", "나머지 보여줘"), ("꺼져 있는 VM만 보여줘", "총 63대 맞지?"), ("rainbow-sr01-ds-01 을 쓰는 VM", "IP는?")):
            self.assertNotIn("앞에서 보던", head(ask(first, q)), (first, q))


class TestAListAsAValue(unittest.TestCase):
    """A place's or a size's list goes on as a period's does: put together out of words, its next question lost one of them (review of 8ddda46f)."""

    def test_each_holds(self):
        for turns, said, n in ((("esx08 의 메모리 16GB 이상 VM 목록", "몇 대야?", "메모리 큰 순으로 5개만"), "47대 중 23대", 5), (("esx08 의 VM 목록", "켜진 것만 메모리 큰 순으로"), "47대 중 31대", 31), (("esx08 의 VM 5개", "최신순으로 7개만"), "47대 중 7대", 7),
                               (("디스크 500GB 넘는 꺼진 VM 목록", "켜진 것만 메모리 큰 순으로"), "188대 중 78대", 78), (("esx08 의 VM 몇 대야?", "꺼진 것만 보여줘"), "47대 중 16대", 16), (("esx08 의 VM 목록", "top 5"), "47대 중 5대", 5)):
            out = ask(*turns)
            self.assertIn(said, head(out), turns)
            self.assertEqual(len(rows(out)), n, turns)
            if "메모리 큰" in turns[-1]:
                self.assertIn("메모리가 큰 순입니다", head(out), turns)
        self.assertIn("188대 중 77대입니다", head(ask("메모리 16GB 이상 켜진 VM 목록", "몇 대야?")))

    def test_written_and_read_back(self):
        for q in ("esx08 의 VM 목록", "rainbow-cluster 클러스터의 메모리 16GB 이상 꺼진 VM 5개", "디스크 1TB 이상 VM 메모리 작은 순으로 5개", "켜진 VM 목록", "CPU 8개인 VM", "esx08 의 스냅샷 있는 VM"):
            for more in ("꺼진 것만", "이름순으로", "몇 대야?", "7개만"):
                again = vm_period.rewritten(q, more, NOW)
                self.assertTrue(again, (q, more))
                self.assertIsNotNone(vm_period.value(again, NOW), again)
        for q, more in (("윈도우 VM 목록", "꺼진 것만"), ("esx08 의 VM 목록", "이 중 web 만"), ("esx08 의 VM 목록", "데이터스토어 큰 순으로"), ("작년에 만든 VM", "꺼진 것만")):
            self.assertEqual(vm_period.rewritten(q, more, NOW), "", (q, more))

    def test_a_period_with_no_order_is_the_newest_first_by_every_way_to_it(self):
        made = {r["name"]: r["created"] for r in rows(ask("VM 생성일 목록"))}
        for turns, more in ((("작년에 만든 VM 5개", "올해는?"), {}), (("esx08 의 최근 만든 VM 3개",), {}), (("최근 만든 VM 3개",), {"name": "esx08"}), ((f"192.168.110.10 의 {FULL} 만든 VM 5개",), {}), ((f"esx10 에서 {FULL} 만든 VM 5개",), {}),
                            (("작년에 만든 VM 중 rainbow-cluster 에 있는 거",), {}), ((f"{FULL} 만든 메모리 16GB 이상 VM 5개",), {}), ((f"esx08 의 {FULL} 만든 VM 상위 5개",), {}), ((f"{FULL} 만든 VM 중 스냅샷 있는 것",), {})):
            out = ask(*turns, **more)
            days = [made[r["name"]] for r in rows(out)]
            with self.subTest(turns):
                self.assertEqual(days, sorted(days, reverse=True))
                self.assertIn("생성일이 최근인 순입니다", head(out))
        self.assertNotIn("순입니다", head(ask(f"esx08 의 {FULL} 만든 VM 몇 대야?")))
        of_esx08 = sorted((made[r["name"]] for r in rows(ask(f"esx08 의 {FULL} 만든 VM"))), reverse=True)
        self.assertEqual([made[r["name"]] for r in rows(ask(f"esx08 의 {FULL} 만든 VM 5개"))], of_esx08[:5])

    def test_the_second_order_and_not_the_first(self):
        # "VM 메모리 상위 5개", then "CPU 적은 순으로 5개만": the five with the most CPU.
        cpu = lambda out: [int(r["cpu_count"]) for r in rows(out)]
        fewest = cpu(ask("VM CPU 적은 순 5개"))
        for first in ("VM 메모리 상위 5개", "메모리 큰 VM 5개", "VM 메모리 큰 순 5개", "VM 디스크 상위 5개"):
            out = ask(first, "CPU 적은 순으로 5개만")
            self.assertEqual(cpu(out), fewest, first)
            self.assertIn("CPU 가 적은 순입니다", head(out))
        self.assertIn("이름순입니다", head(ask("메모리 큰 꺼진 VM 5개", "이름순으로")))
        self.assertEqual(vm_scope.refined("VM 목록 메모리 큰 순", "CPU 적은 순으로"), "")          # what cannot be read is not put together with two orders
        for first in ("VM 메모리 상위 5개", "메모리 큰 꺼진 VM 5개"):
            self.assertEqual(len(rows(ask(first, "꺼진 거 3개만"))), 3, first)
        self.assertEqual(len(rows(ask("esx08 의 우분투 VM", "꺼진 거 3개만"))), 3)                # by words still: a guest OS is no part of the value
        self.assertEqual(many(ask("메모리 16GB 이상 VM 메모리 큰 순 5개", "몇 대야?")), 116)
        self.assertNotRegex(vm_period.rewritten("esx08 의 VM 메모리 큰 순 5개", "몇 대야?", NOW), "순|5개")

    def test_another_time_is_of_a_period_only(self):
        self.assertEqual(ask("esx08 의 VM 목록", "올해는?").get("error"), "no_match")
        self.assertEqual(vm_period.rewritten("esx08 의 VM 목록", "올해는?", NOW), "")

    def test_the_place_in_front_stays(self):
        out = ask("esx08 의 작년에 만든 VM 중 esx09 에 있는 것")
        self.assertEqual(many(out), made("작년", host="esx08"), head(out))
        self.assertRegex(head(out), r"^esx08.*'esx09' 은\(는\) 조건으로 적용하지 않았습니다")

    def test_lately_made_ones_are_the_newest_first(self):
        made = {r["name"]: r["created"] for r in rows(ask("VM 생성일 목록"))}
        for q, n, of in (("최근 만든 VM 3개", 3, "최근 만든 VM"), ("새로 만든 VM 5개만", 5, "최근 만든 VM"), ("최근에 생성된 VM 10개", 10, "최근 만든 VM"), ("최근 만든 켜진 VM 3개", 3, "최근 만든 켜진 VM"), ("최근 만든 꺼진 VM", 6, "최근 만든 꺼진 VM")):
            days = [made[r["name"]] for r in rows(ask(q))]
            self.assertEqual(days, sorted((made[r["name"]] for r in rows(ask(of))), reverse=True)[:n], q)

    def test_the_first_of_a_period_are_its_newest(self):
        newest = sorted((v["created"].astimezone(NOW.tzinfo).strftime("%Y-%m-%d") for v in D.VMS if FULL != "작년" or v["created"].astimezone(NOW.tzinfo).year < _local_now().year), reverse=True)[:5]
        for q in (f"{FULL}에 만든 VM 위에서 5개", f"{FULL}에 만든 VM 상위 5개"):
            self.assertEqual([r["created"] for r in rows(ask(q))], newest, q)


class TestTheNotesOwnWords(unittest.TestCase):
    def test_what_the_list_before_was_cut_by(self):
        for q, said in (("esx08 의 VM 목록", "esx08"), ("메모리 32GB 이상 꺼진 VM 목록", "메모리 32GB 이상 꺼진"), ("작년에 만든 VM", "작년"), ("VM 목록", "")):
            self.assertEqual(vm_period.was_cut_by(q, NOW), said, q)

    def test_the_way_of_an_order(self):
        self.assertTrue(vm_period._as_asked("created desc", "created asc"))
        self.assertTrue(vm_period._as_asked("created desc", ""))
        for by, put in (("created asc", "created desc"), ("memory_GiB desc", "memory_GiB asc"), ("memory_GiB desc", ""), ("name asc", "created desc")):
            self.assertFalse(vm_period._as_asked(by, put), (by, put))

    def test_a_size_that_is_just_so_many(self):
        self.assertEqual([b.value for b in vm_scope.sizes("cpu 8개인 vm")[0].values()], [8.0])
        for q in ("cpu 8개인 것 말고 vm", "cpu 8개인 게 아닌 vm", "cpu 8개인 vm 빼고", "cpu 8개인 메모리 16gb인 vm"):
            self.assertEqual(vm_scope.sizes(q)[0], {}, q)
        self.assertEqual({r["cpu_count"] for r in rows(ask("CPU 8개인 VM"))}, {"8"})

    def test_a_word_that_is_no_place(self):
        for q in ("CPU 8개 메모리 32GB인 VM 목록", "web 메모리 8GB인 VM"):
            self.assertIn("적용하지 않았습니다", head(ask(q)), q)


class TestANameThatIsNothing(unittest.TestCase):
    def test_it_is_said(self):
        for q in ("no-such 의 신규 VM", "no-such 의 오래된 VM 5개", "no-such 클러스터의 신규 VM", "no-such 에 있는 작년에 만든 VM"):
            self.assertIn("'no-such' 은(는) 이름을 찾지 못해 조건으로 적용하지 않았습니다", head(ask(q)), q)
        self.assertIn("rainbow-cluster 클러스터의 VM 188대", head(ask("rainbow-cluster 클러스터의 신규 VM")))

    def test_and_looked_up_once(self):
        async def run(q):
            svc, seen = D.build(6000), []
            real = svc._place_read

            async def place_read(*args):
                seen.append(args)
                return await real(*args)
            svc._place_read = place_read
            out = await svc.query(request=q)
            return str(out.get("headline") or korean_headline(out)), seen
        for q in ("no-such 에 있는 작년에 만든 VM", "no-such 의 신규 VM", "esx08 에 있는 작년에 만든 VM"):
            said, seen = asyncio.run(run(q))
            self.assertEqual(len(seen), len(set(seen)), (q, seen))


class TestWrittenAndReadBack(unittest.TestCase):
    def test_words_beside_the_state(self):
        for q in ("만든 지 3개월 안 넘은 꺼진 가상머신 중 디스크 100GB 이상 5개", "만든 지 3개월 안 넘은 일시 중지된 VM 중 디스크 100GB 이상", "작년에 만든 꺼진 VM 중 16GB 이상", "rainbow-cluster 의 만든 지 3개월 안 넘은 켜진 VM 중 메모리 16GB 이상 메모리 큰 순"):
            base = vm_period.parse(q, NOW)
            again = vm_period.parse(vm_period.written(base), NOW)
            self.assertIsNotNone(again, vm_period.written(base))
            self.assertEqual((again.states, again.beside, again.few, again.order), (base.states, base.beside, base.few, base.order), q)


class TestWhatTheyUseNow(unittest.TestCase):
    """"메모리 많이 쓰는 순으로" under the VMs of a period was all 188, in no such order and with no word of it: Operations' question."""

    def test_the_order_is_operations(self):
        for q in ("메모리 많이 쓰는 순으로", "CPU 많이 쓰는 순으로", "디스크 많이 쓰는 순으로", "메모리 적게 쓰는 순으로", "메모리를 많이 쓰는 순으로 5개만", "메모리 사용률 높은 순으로", "메모리 많이 먹는 순으로 보여줘", "디스크 사용량 큰 순으로", "메모리 점유율 높은 순"):
            for first in (F, "VM 목록", "esx08 의 VM 목록"):
                self.assertEqual(ask(first, q).get("error"), "not_available_yet", (first, q))

    def test_what_they_were_given_is_not(self):
        for q, said in (("메모리 많은 순으로", "메모리가 큰 순입니다"), ("디스크 큰 순으로", "디스크 사용량이 큰 순입니다")):
            out = ask(F, q)
            self.assertEqual(many(out), made("작년"))
            self.assertIn(said, head(out))
        for q in ("메모리 많이 쓰는 VM 알려줘", "메모리 많이 쓰는 이유가 뭐야", "메모리 많이 쓰는 것만", "메모리 많은 순으로"):
            self.assertFalse(vm_period.in_order_of_use(q), q)


class TestTheLinesNothingHeld(unittest.TestCase):
    """What the mutation run of the review left alive."""

    def test_two_states_are_not_the_first(self):
        self.assertIsNone(vm_period.parse("작년에 만든 꺼진 VM 중 켜진 VM", NOW))

    def test_the_vms_among_them(self):
        self.assertEqual(vm_period.changed(F, "그 중 꺼진 VM 보여줘", NOW).states, frozenset(("poweredoff",)))
        self.assertIsNone(vm_period.changed(F, "꺼진 VM 보여줘", NOW))

    def test_how_many_and_the_order_hold(self):
        self.assertEqual(vm_period.changed("작년에 만든 VM 5개", "꺼진 것만", NOW).few, 5)
        self.assertEqual(vm_period.same_unsorted("작년에 만든 VM 메모리 큰 순", "중요도 순으로", NOW).order, "memory_GiB desc")

    def test_a_vm_with_the_name_of_a_host_is_the_vm(self):
        async def run():
            svc = D.build(6000)
            names = await svc._vm_names()

            async def vm_names():
                return [*names, "esx08"]
            svc._vm_names = vm_names
            return await svc._made_in_a_place("신규 VM", "esx08", "VM 목록 생성일 최신순", 5)
        self.assertIsNone(asyncio.run(run()))

    def test_spaces_cost_nothing(self):
        for q in (" " * 2000 + "삭제된 VM", "한 번도" + " " * 2000 + "켜진 적 없는 VM", "어제 삭제된" + " " * 2000 + "VM 목록"):
            start = time.monotonic()
            for read in (vm_dropped.history, vm_dropped.never, vm_dropped.events, vm_dropped.oldest, vm_dropped.no_address):
                read(q)
            self.assertLess(time.monotonic() - start, 0.1)
        self.assertTrue(vm_dropped.history("어제  삭제된   VM 목록"))


class TestAfterAnotherProduct(unittest.TestCase):
    def after(self, first, said, then):
        async def run():
            svc = D.build(6000)
            log = []

            async def turn(q):
                boundary = ContextBox.Boundary(log)
                token = ContextBox.BOUNDARY.set(boundary)
                try:
                    out = await svc.query(request=q)
                finally:
                    ContextBox.BOUNDARY.reset(token)
                log.append((frozenset(boundary.answered), boundary.digest(out, q)))
                return out
            await turn(first)
            log.append((frozenset(), ContextBox.Boundary.digest(said, "현재 알림")))
            return await turn(then)
        return head(asyncio.run(run()))

    def test_one_that_had_no_answer_ends_nothing(self):
        for said in ({"error": "no_match"}, {"ok": False, "error": "not_found", "headline": "없습니다"}, {"ok": False}):
            self.assertIn("작년(", self.after(F, said, "꺼진 것만"))
            self.assertIn(f"188대 중 {made('작년')}대입니다", self.after(F, said, "몇 대야?"))

    def test_one_that_had_ends_the_period(self):
        said = {"ok": True, "headline": "알림(Alerts) 진행 중 10건"}
        self.assertNotIn("작년(", self.after(F, said, "꺼진 것만"))
        self.assertIn("앞에서 보던 '작년' 은(는) 조건으로 적용하지 않았습니다", self.after(F, said, "10개만"))
        # A place goes on, as it did before there were periods: asking back is worse than its own VMs (QA of bbd0a300).
        self.assertIn("47대 중 16대", self.after("esx08 의 VM 목록", said, "꺼진 것만"))
        self.assertIn("47대 중 10대", self.after("esx08 의 VM 목록", said, "10개만"))
        self.assertIn("47대 중 16대", self.after("esx08 의 VM 목록", {"error": "no_match"}, "꺼진 것만"))


class TestTheTwoInOneSentence(unittest.TestCase):
    """What the agent of 159 sent for "꺼진 것만" (12-25): the question before it and this one together, and the period was not applied."""

    def test_the_list_and_what_is_asked_of_it(self):
        for q, n in (("이번 달 VM 생성 현황 중 꺼진 것만", made("이번 달", off=True)), ("이번 달 VM 생성 현황 켜진 것만", made("이번 달", off=False)), ("이번 달 VM 생성 현황 중에서 꺼진 것만 보여줘", made("이번 달", off=True)), ("올해 신규 VM 목록 중 켜진 것만", made("올해", off=False)), ("올해 신규 VM 중 꺼진 것만", made("올해", off=True)),
                     ("이번 달 VM 생성 현황 중 메모리 큰 순으로 5개만", made("이번 달")), ("이번 달 VM 생성 현황 중 상위 5개만", made("이번 달"))):
            out = ask(q)
            with self.subTest(q):
                self.assertEqual(many(out), n, head(out))
                self.assertRegex(head(out), "에 만든 VM만 골랐습니다" if n else "에 만든 VM (?:가운데 물으신 조건에 맞는 것)?은 없습니다")
                self.assertEqual(len(rows(out)), min(n, 5) if "5개" in q else n)
        self.assertEqual(many(ask("이번 달 VM 생성 현황 중 꺼진 것만", "켜진 것만")), made("이번 달", off=False))
        self.assertEqual(many(ask("이번 달 VM 생성 현황 중 꺼진 것 몇 대야?")), made("이번 달", off=True))

    def test_of_a_place(self):
        for q, name in (("이번 달 VM 생성 현황 꺼진 것만", "esx08"), ("esx08 의 이번 달 VM 생성 현황 중 꺼진 것만", ""), ("esx08 이번 달 VM 생성 현황 중 꺼진 것만", "")):
            self.assertEqual(many(ask(q, name=name)), made("이번 달", off=True, host="esx08"), q)
            self.assertRegex(head(ask(q, name=name)), r"^esx08.*이번 달\(", q)
        self.assertEqual(many(ask("esx08 이번 달 VM 생성 현황")), made("이번 달", host="esx08"))

    def test_what_is_not_read_whole_is_left(self):
        for q in ("이번 달 VM 생성 현황 전원 꺼진 이유", "이번 달 꺼진 VM 현황", "VM 목록 중 꺼진 것만", "이번 달 VM 생성 현황 알려주고 꺼진 호스트도"):
            self.assertIsNone(vm_period.in_one(q, NOW), q)
        self.assertIn("'이번 달' 은(는) 생성일 조건으로 적용하지 않았습니다", head(ask("이번 달 VM 생성 현황 전원 꺼진 이유")))


if __name__ == "__main__":
    unittest.main()
