"""The first ones by an order that was dropped without a word (known gaps of #1195, 12-25)."""
import unittest

import demo_dryrun as D
from labdays import FULL, made
from test_period_scope_1195 import ask, head, many, rows
from vcenter_mcp import vm_scope


class TestTheFirstOnes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.made = {r["name"]: r["created"] for r in rows(ask("VM 생성일 목록"))}

    def days(self, out):
        return [self.made[r["name"]] for r in rows(out)]

    def test_by_the_day_they_were_made(self):
        for q, of, n, newest in (("꺼진 VM 중 가장 오래된 3개", "꺼진 VM 목록", 3, False), ("켜진 가장 오래된 VM 3대", "켜진 VM 목록", 3, False), ("VM 중 가장 오래된 7개", "VM 목록", 7, False),
                                 ("esx08 의 VM 중 가장 최근에 만든 5개", "esx08 의 VM 목록", 5, True), ("esx09 에 있는 꺼진 VM 중 가장 오래된 7개", "esx09 의 꺼진 VM 목록", 7, False),
                                 ("디스크 500GB 이상 꺼진 VM 중 가장 오래된 5개", "디스크 500GB 이상 꺼진 VM 목록", 5, False), ("latest 5 VMs", "VM 목록", 5, True), ("oldest 3 VMs", "VM 목록", 3, False),
                                 (f"esx10 에서 {FULL} 만든 VM 중 가장 오래된 3개", f"esx10 의 {FULL} 만든 VM", 3, False),
                                 ("오래된 VM 상위 5개", "VM 목록", 5, False), ("최신 켜진 VM top 3", "켜진 VM 목록", 3, True), ("esx08 의 오래된 꺼진 VM 상위 5개", "esx08 의 꺼진 VM 목록", 5, False),
                                 ("esx08 의 최신 VM 상위 5개", "esx08 의 VM 목록", 5, True), ("가장 최근에 만든 VM 상위 5개", "VM 목록", 5, True), ("가장 최근에 만든 VM 3개", "VM 목록", 3, True),
                                 ("가장 오래된 VM 중 3개만", "VM 목록", 3, False), ("오래된 켜진 VM 처음 3개만", "켜진 VM 목록", 3, False), ("esx08 호스트에 있는 오래된 VM 중 3개만", "esx08 의 VM 목록", 3, False),
                                 ("esx08 가장 오래된 VM 3개", "esx08 의 VM 목록", 3, False), ("esx08 최신 VM 3대", "esx08 의 VM 목록", 3, True)):
            out = ask(q)
            with self.subTest(q):
                self.assertEqual(self.days(out), sorted(self.days(ask(of)), reverse=newest)[:n])
                self.assertIn("생성일이 최근인 순" if newest else "생성일이 오래된 순", head(out))

    def test_the_newest_of_all_are_the_creation_tables(self):
        # It has that order and the age of each, which this list has not.
        for q, of, n in (("최신 VM 5개 보여줘", "VM 목록", 5), ("최신 VM 중 3개", "VM 목록", 3), ("newest 3 VMs", "VM 목록", 3), ("꺼진 최신 VM 3개", "꺼진 VM 목록", 3)):
            out = ask(q)
            self.assertIn("age_days", rows(out)[0], q)
            self.assertEqual(self.days(out), sorted(self.days(ask(of)), reverse=True)[:n], q)
        for q in ("VM 최신순으로 5개", "꺼진 VM 최신순 5개", "최신 VM 상위 5개"):                         # an order said in full, and a number that table does not read
            self.assertIn("그중 5대" if "꺼진" in q else "5대를", head(ask(q)), q)
            self.assertIn("생성일이 최근인 순입니다", head(ask(q)), q)

    def test_by_a_size(self):
        for q, column, n in (("꺼진 VM 메모리 top3", "memory_GiB", 3), ("CPU top 5 VM", "cpu_count", 5), ("메모리 상위 5 VM", "memory_GiB", 5)):
            of = [float(r[column]) for r in rows(ask("꺼진 VM 메모리 큰 순" if "꺼진" in q else f"VM {'CPU 많은' if 'cpu' in column else '메모리 큰'} 순"))]
            self.assertEqual([float(r[column]) for r in rows(ask(q))], of[:n], q)
        self.assertEqual(len(rows(ask("디스크 top 5 VM"))), 5)
        self.assertIn("디스크 사용량이 큰 순입니다", head(ask("디스크 top 5 VM")))

    def test_what_is_on_goes_on_from_an_order_in_english(self):
        # It is no order that is read here, and "꺼진 것만" was refused once the word was not taken for a name either.
        for of in ("memory 큰 순", "disk 큰 순", "CPU 많은 순"):
            self.assertEqual(many(ask(f"{of} VM", "꺼진 것만")), 63, of)

    def test_by_nothing_said_is_by_name(self):
        for q, n in (("esx08 의 VM 상위 5개", 5), ("디스크 500GB 이상 VM 상위 5개", 5), ("디스크 500GB 이상 꺼진 VM 상위 5개", 5), ("rainbow-sr01-ds-01 의 VM 상위 3개", 3), ("rainbow-cluster 의 켜진 VM 상위 5개", 5)):
            out = ask(q)
            names = [r["name"].lower() for r in rows(out)]
            self.assertEqual((len(names), names), (n, sorted(names)), q)
            self.assertIn("이름순입니다", head(out))
        self.assertIn("최근인 순", head(ask(f"{FULL} 만든 VM 상위 5개")))
        self.assertEqual(vm_scope._written_as_order("VM 상위 5개"), "VM 상위 5개")              # by memory, as the REST list has it

    def test_what_is_of_something_else(self):
        for q in ("가장 최근 재부팅된 VM 3개", "가장 오래된 스냅샷 5개", "가장 오래된 클러스터의 VM 5개", "메모리 top 5 호스트", "가장 최근 알람 5개", "가장 최근 재부팅된 VM 상위 5개", "오래된 스냅샷 상위 5개", "오래된 VM 중 3개월 넘은 것"):
            self.assertEqual(vm_scope._written_as_order(q), q)

    def test_only_the_whole_sentence_is_written_anew(self):
        # Of the words around it each was made something else: the days it has been on the day it was made, a disk's size the memory's, a column asked for the order (review of 19f8f86b).
        for q in ("켜진 지 가장 오래된 VM 3개", "꺼진 지 오래된 VM 상위 5개", "켜진 VM 중 켜진 지 가장 오래된 3개", "esx08 에서 켜진 지 가장 오래된 VM 3개", "가장 최근 켜진 VM 상위 5개", "가장 최근 꺼진 VM top 3", "가장 최근에 만든 VM 3개 메모리",
                  "가장 오래된 VM 3개 어느 호스트에 있어?", "가장 오래된 VM Tools 버전 3개", "Tools 버전이 가장 오래된 VM 3개", "메모리 사용량 상위 5개 VM", "VM 상위 5개", "VM 상위 5개 보여줘", "VM top 5 목록 알려줘", "꺼진 VM 상위 5개", "메모리 16GB 이상 VM 상위 5개",
                  "CPU 4개 이상인 VM top 5", "이름에 test 들어간 VM 상위 5개", "호스트별 VM 상위 3개", "oldest 3 VMs on esx08", "latest 5 VMs powered on"):
            self.assertFalse(vm_scope._the_first(q), q)
        for q, said in (("디스크 용량 상위 5개 VM", "VM 디스크 큰 순 5개"), ("꺼진 VM 메모리 용량 상위 5개 보여줘", "꺼진 VM 메모리 큰 순 5개"), ("CPU 개수 하위 3개 VM", "VM CPU 적은 순 3개"), ("esx08 의 꺼진 VM 중 가장 오래된 것 3개 보여줘", "esx08 의 꺼진 VM 오래된 순 3개"),
                        ("10.0.0.21 의 가장 최근에 만든 VM 3개", "10.0.0.21 의 VM 최신순 3개"), ("prod 리소스 풀의 VM 상위 5개만", "prod 리소스 풀의 VM 이름순 5개")):
            self.assertEqual(vm_scope._the_first(q), said, q)

    def test_the_largest_of_all_are_by_memory_still(self):
        largest = [float(r["memory_GiB"]) for r in rows(ask("VM 메모리 큰 순"))]
        for q, of in (("VM 상위 5개 보여줘", 0), ("메모리 16GB 이상 VM 상위 5개", 16)):
            self.assertEqual([float(r["memory_GiB"]) for r in rows(ask(q))], [m for m in largest if m >= of][:5], q)

    def test_a_disk_by_what_it_was_given(self):
        given = many(ask("디스크 할당량 500GB 넘는 VM 어느 데이터스토어에 있어?"))
        self.assertNotIn("지금 차지한 용량", head(ask("디스크 할당량 500GB 넘는 VM 어느 데이터스토어에 있어?")))
        self.assertIn("지금 차지한 용량", head(ask("디스크 500GB 넘는 VM 어느 데이터스토어에 있어?")))
        self.assertNotEqual(given, many(ask("디스크 500GB 넘는 VM 어느 데이터스토어에 있어?")))

    def test_a_column_is_no_place(self):
        out = ask("CPU 많은 순 VM 5개", "꺼진 것만")
        self.assertNotIn("찾지 못해", head(out))
        self.assertEqual(len(rows(out)), 5)


class TestWhatIsSaidOfTheStateBesideAPeriod(unittest.TestCase):
    """Third sentence QA of #1226, 12-25."""

    def test_the_ip_asked_for_is_no_condition(self):
        for q, n in ((f"{FULL} 만든 VM 중 꺼진 VM IP 목록", made(FULL, off=True)), (f"{FULL} 만든 VM 중 꺼진 VM 의 IP 도 보여줘", made(FULL, off=True)), (f"{FULL} 만든 VM 중 켜진 VM 아이피 알려줘", made(FULL, off=False))):
            out = ask(q)
            self.assertEqual(many(out), n, q)
            self.assertNotIn("적용하지 않았습니다", head(out), q)
        for q, said in (("작년에 만든 VM 중 IP 없는 VM", "IP 없는"), ("작년에 만든 VM 중 IP 있는 것만", "IP 있는"), ("작년에 만든 VM 중 IP 를 못 받은 VM", "IP 를 못 받은")):
            self.assertIn(f"'{said}' 은(는) 조건으로 적용하지 않았습니다", head(ask(q)))

    def test_the_time_of_a_state_is_not_the_periods(self):
        for q, n in (("최근 만든 VM 중 오늘도 켜져 있는 거", 11), ("최근 만든 VM 중 아직 꺼져 있는 VM", 6), ("최근 만든 VM 중 여전히 꺼져 있는 VM", 6), ("최근 만들었던 VM 몇 대야?", 17), ("esx08 의 최근 만든 VM 중 오늘도 켜져 있는 거", 2), (f"{FULL} 만든 VM 중 오늘도 켜져 있는 것", made(FULL, off=False))):
            out = ask(q)
            self.assertEqual(many(out), n, (q, head(out)))
            self.assertNotIn("적용하지 않았습니다", head(out), q)
        for q, n, said in (("최근 만든 VM 중 오늘 켜진 거", 11, "오늘"), ("최근 만든 VM 중 어제 꺼진 VM 목록", 6, "어제"), ("최근 만든 VM 중 이번 주에도 켜져 있는 VM", 11, "이번 주")):
            out = ask(q)
            self.assertEqual(many(out), n, (q, head(out)))
            self.assertIn("최근 30일", head(out))
            self.assertIn(f"문장의 '{said}' 은(는) 조건으로 적용하지 않았습니다", head(out))
        self.assertIn("오늘(", head(ask("최근 만든 VM 중 오늘 만든 거")))

    def test_running_is_on(self):
        for q in (f"esx08 에서 {FULL} 만든 VM 중 현재 가동 중인 것들만", f"esx08 에서 {FULL} 만든 VM 중 지금 동작 중인 VM", f"esx08 에서 {FULL} 만든 실행 중인 VM", f"esx08 에서 {FULL} 만든 VM 중 켜진 것만"):
            out = ask(q)
            self.assertEqual((many(out), {r["power_state"] for r in rows(out)}), (made(FULL, off=False, host="esx08"), {"poweredOn"}), (q, head(out)))

    def test_a_place_with_no_particle(self):
        self.assertEqual(many(ask("esx08 최근 신규 VM")), 4)
        with_one, without = ask("esx08 의 신규 VM"), ask("esx08 신규 VM")
        self.assertEqual([r["name"] for r in rows(without)], [r["name"] for r in rows(with_one)])
        self.assertIn("생성일이 최근인 순", head(without))


class TestTheThreeBeside(unittest.TestCase):
    def test_the_age_beside_vms_with_snapshots_is_theirs(self):
        for q, n in (("스냅샷 있는 만든 지 6개월 넘은 VM", 8), (f"스냅샷 있는 {FULL} 만든 VM", len(D.made(FULL, lambda v: v["snap"]))), ("스냅샷 없는 만든 지 6개월 넘은 VM", 94)):
            self.assertIn(f"188대 중 {n}대", head(ask(q)), q)
        self.assertIn("스냅샷만 골랐습니다", head(ask("3일 넘은 스냅샷 있는 VM")))

    def test_a_disks_size_is_one_size(self):
        n = sum(v["committed"] > 500 * D.GIB for v in D.VMS)
        for q in ("디스크 500GB 넘는 VM", "디스크 500GB 넘는 VM 어느 데이터스토어에 있어?"):
            self.assertIn(f"188대 중 {n}대", head(ask(q)), q)

    def test_a_piece_of_the_name_was_applied(self):
        q = f"{FULL} 만든 VM 중 이름에 test 들어간 거"
        self.assertIn(f"188대 중 {len(D.made(FULL, lambda v: 'test' in v['name']))}대", head(ask(q)))
        self.assertNotIn("적용하지 않", head(ask(q)))


if __name__ == "__main__":
    unittest.main()
