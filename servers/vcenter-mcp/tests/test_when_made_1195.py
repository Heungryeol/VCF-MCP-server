"""Whether a sentence asks when VMs were made is judged in one place, vm_age.read (review of 8ddda46f): "최근 추가된 호스트" was a list of new VMs."""
import itertools
import unittest

from labdays import FULL, made
from test_applied_1195 import page
from test_period_scope_1195 import NOW, ask, head, many, rows
from vcenter_mcp import vm_age, vm_period

WHEN = ("최근", "최근에", "요즘", "새로", "방금", "조금 전", "오늘 새벽", "어제 새벽에", "신규")
OF_OTHERS = ("알람", "이벤트", "로그", "작업", "로그인", "추가된 호스트", "추가된 데이터스토어", "만든 스냅샷", "만든 클러스터", "생성된 포트그룹", "재부팅된 VM", "꺼진 VM", "켜진 VM", "옮긴 VM", "삭제된 VM", "VM 알람", "VM 성능",
             "VM 이벤트", "VM 오류", "만든 VM 알람", "만든 VM 이 안 켜져", "만든 VM 스냅샷", "만든 VM 지워줘", "추가된 VM 디스크", "만든 VM 의 호스트")
MAKE_ONE = ("VM 새로 만들어줘", "VM 새로 만드는 방법", "신규 VM 생성 방법", "신규 VM 추가해줘", "새로 만들 VM 사양", "최근 만든 VM 말고 다른 VM", "방금 말한 VM 언제 만들었어?", "방금 그 VM", "조금 전 VM 목록 다시")


class TestWhatIsNoSuchQuestion(unittest.TestCase):
    def test_a_word_of_lately_beside_anything_else(self):
        said = [" ".join(p) for p in itertools.product(WHEN, OF_OTHERS)] + [f"{at} {w} {of}" for at in ("esx08 호스트", "rainbow-cluster") for w in ("최근", "방금") for of in OF_OTHERS]
        for q in [*said, *MAKE_ONE]:
            with self.subTest(q):
                self.assertFalse(vm_age.with_no_length(q))
                self.assertEqual(vm_period.of_a_place(q, NOW)[1], "")
                made = vm_period.parse(q, NOW)
                self.assertFalse(made is not None and made.made is not None and "30일" in made.made.said)

    def test_and_its_answer_is_no_list_of_them(self):
        for q in ("esx08 호스트 최근 알람", "최근 추가된 호스트", "최근 추가된 데이터스토어", "esx08 호스트 최근 이벤트", "최근 재부팅된 VM", "esx08 호스트에 새로 추가된 NIC", "최근 VM 알람", "방금 꺼진 VM", "오늘 새벽 재부팅된 VM"):
            self.assertNotRegex(head(ask(q)), "만든 VM|최근 30일", q)


class TestLatelyMade(unittest.TestCase):
    def test_the_last_thirty_days(self):
        for q in ("최근 신규 VM", "최근 신규 VM 목록 보여줘", "VM 최근 신규", "최근 VM 몇 대 만들었어?", "요즘 만든 VM", "최근 추가된 VM", "최근에 생긴 VM 있어?", "새로 추가된 VM", "최근 신규 생성된 VM"):
            with self.subTest(q):
                out = ask(q)
                self.assertEqual(many(out), 17, head(out))
                self.assertIn("최근 30일", head(out))
        for turns, n in ((("최근 신규 VM", "꺼진 것만"), 6), (("esx08 의 최근 신규 VM",), 4), (("esx08 최근 만든 VM",), 4), (("최근 추가된 VM", "몇 대야?"), 17)):
            self.assertEqual(many(ask(*turns)), n, turns)

    def test_the_place_stays_with_a_condition_behind_them(self):
        # Of all 17 the vCenter has, and in the next question of all 188; "… 중 rhel 인 것" was every VM on the host.
        for behind, said in (("pg-vlan-101 에 연결된 것", "pg-vlan-101 에 연결된"), ("IP 없는 것 알려줘", "IP 없는"), ("rhel 인 것", "rhel"), ("vmx-21 인 것", "vmx-21")):
            for lately in ("최근 만든", "새로 만든", "최근 신규"):
                first = f"esx08 의 {lately} VM 중 {behind}"
                for turns, n in (((first,), 4), ((first, "켜진 것만"), 2), ((first, "몇 대야?"), 4), ((first, "3개만"), 4)):
                    out = ask(*turns)
                    with self.subTest(turns=turns):
                        self.assertEqual(many(out), n, head(out))
                        self.assertIn("esx08.rainbow.lab 호스트", head(out))
                        self.assertIn(f"문장의 '{said}' 은(는) 조건으로 적용하지 않았습니다", head(out))
        for q in ("esx08 의 최근 만든 VM 중 에러 난 것", "esx08 의 최근 만든 VM 중 CPU 사용률 높은 것", "esx08 의 최근 만든 VM 중 IP 없는 것 지워줘"):
            self.assertIsNone(vm_period.parse(q, NOW), q)

    def test_a_host_that_is_not_there(self):
        for q in ("esx99 최근 만든 VM", "esx99 신규 VM 5개", "esx99.rainbow.lab 새로 만든 VM", "esx99 호스트 최근 추가된 VM", "esx99 의 최근 만든 VM 중 rhel 인 것"):
            self.assertRegex(head(ask(q)), r"^'esx99[^']*' 이라는 이름의 호스트가 없습니다", q)

    def test_a_name_in_front_that_is_no_place(self):
        # With no particle the word may be anything: these are answered as before, and not with every VM or without the thirty days being ours.
        for q in ("ks-host-07 최근 만든 VM", "ks-host-07 신규 VM"):
            self.assertEqual(ask(q).get("error"), "not_found", q)
        for at in ("ks-vcs9-mgmt", "nosuch-01", "web"):
            self.assertIn("188대 중 17대가 해당합니다", head(ask(f"{at} 최근 만든 VM")), at)
            self.assertIn("기간을 말하지 않아 최근 30일", head(ask(f"{at} 최근 만든 VM")), at)
        self.assertIn("'nosuch-01' 은(는) 조건으로 적용하지 않았습니다", head(ask(f"nosuch-01 {FULL} 만든 VM")))
        self.assertIn("'no-such' 은(는) 이름을 찾지 못해", head(ask("no-such 의 신규 VM")))                 # said as a place

    def test_the_rest_of_such_a_sentence_is_kept(self):
        # Its order, its number and the note on the name went, with the whole list by the day they were made (R9, review of a53fc3d7).
        for at in ("ks-vcs9-mgmt", "ranger-cluster"):
            note = f"'{at}' 은(는) 이름을 찾지 못해 조건으로 적용하지 않았습니다"
            out = ask(f"{at} 최근 만든 VM 메모리 큰 순 3개")
            self.assertEqual([r["name"] for r in rows(out)], [r["name"] for r in rows(ask("최근 30일에 만든 VM 메모리 큰 순 3개"))])
            for said in ("그중 3대를 표시합니다", "메모리가 큰 순입니다", note):
                self.assertIn(said, head(out))
            out = ask(f"{at} 최근 만든 VM 3개")
            self.assertEqual((many(out), len(rows(out)), note in head(out)), (17, 3, True), head(out))
            out = ask(f"{at} 최근 만든 VM 중 켜진 것만")
            self.assertEqual((many(out), "최근 30일(" in head(out), note in head(out)), (11, True, True), head(out))
        self.assertRegex(head(ask("esx99 최근 만든 VM 3개")), "^'esx99' 이라는 이름의 호스트가 없습니다")
        out = ask("pg-vlan-101 최근 만든 VM")
        self.assertRegex(head(out), rf"^pg-vlan-101 네트워크의 VM 38대 — 38대 중 {many(out)}대")
        self.assertEqual(many(out), 4)

    def test_what_runs_on_a_vm_is_not_the_vm(self):
        # And stays so in what is asked next, which goes by the sentence written out.
        for what, then in itertools.product(("백업", "서비스", "Tools"), ((), ("3개만",), ("몇 대야?",))):
            out = ask(f"esx08 의 {FULL} 만든 VM 중 {what} 실행 중인 것", *then)
            self.assertEqual(many(out), made(FULL, host="esx08"), (what, then))
            self.assertIn("실행 중인' 은(는) 조건으로 적용하지 않았습니다", head(out))
        self.assertEqual(many(ask(f"esx08 의 {FULL} 만든 VM 중 지금 실행 중인 것")), made(FULL, off=False, host="esx08"))
        every, on = many(ask(f"batch-01 폴더의 {FULL} 만든 VM")), many(ask(f"batch-01 폴더의 {FULL} 만든 VM", "켜진 것만"))
        self.assertEqual([many(ask(f"batch-01 폴더의 {FULL} 만든 VM 중 {what}실행 중인 것", *then)) for what in ("백업 ", "") for then in ((), ("몇 대야?",))], [every, every, on, on])

    def test_the_power_a_table_picked_by_is_not_said_to_be_left_out(self):
        for how in ("정상 가동 중인 VM", "아직 실행 중인 VM", "실행 중인 VM", "잘 동작 중인 것"):
            out = ask(f"{FULL} 만든 VM 중 {how}")
            self.assertEqual(many(out), made(FULL, off=False), how)
            self.assertNotIn("적용하지 않았습니다", head(out), how)
        self.assertNotIn("적용하지 않았습니다", head(ask("만든 지 1년 넘은 VM 중 아직 실행 중인 VM")))

    def test_a_time_of_something_else_leaves_the_table_whole(self):
        out = ask("어제 재부팅한 VM 중 최근 만든 것")
        self.assertIn("문장의 '어제' 은(는) 생성일 조건으로 적용하지 않았습니다", head(out))
        self.assertNotRegex(head(out), r"188대 중 \d+대가 해당")                                      # not the thirty days under a note on "어제"

    def test_the_word_left_once_the_state_is_taken(self):
        for place, host in (("", ""), ("esx08 의 ", "esx08")):
            for thing in ("거", "것들만", "VM"):
                out = ask(f"{place}최근 만든 VM 중 켜져 있는 {thing}")
                self.assertEqual(many(out), 2 if host else 11, (place, thing, head(out)))
                self.assertIn("에 만든 VM만 골랐습니다. 생성일이 최근인 순", head(out))

    def test_a_condition_behind_so_many_of_them(self):
        self.assertIn("문장의 'rhel' 은(는) 조건으로 적용하지 않았습니다", head(ask("esx08 의 최근 만든 VM 3개 중 rhel 인 것")))

    def test_but_not_from_the_table_that_picks_by_all_of_it(self):
        # The Tools' table reads the host, the thirty days and the Tools: the one VM, not the host's four under a note.
        for lately in ("최근 만든", "새로 만든"):
            out = ask(f"esx08 의 {lately} VM 중 Tools 없는 거")
            self.assertEqual([r["name"] for r in rows(out)], ["bvx-testvm00"], head(out))

    def test_the_next_page_of_a_pool_said_by_its_name_alone(self):
        n = many(ask(f"prod 리소스 풀의 {FULL} 만든 VM"))
        for first in (f"prod의 {FULL} 만든 VM", f"prod 의 {FULL} 만든 VM"):
            self.assertEqual(many(ask(first)), n, first)
            for said in (page(first, "나머지"), page(first, "나머지", "나머지")):
                self.assertRegex(said, rf"prod 리소스 풀의 VM .*해당 {n}대의 (?:16~30|31~{min(45, n)})번째", first)
                self.assertNotIn("적용하지 않", said)
        self.assertIn(f"해당 {made(FULL)}대의 16~30번째", page(f"vm 의 {FULL} 만든 VM", "나머지"))
        # What is not read for certain is answered as it was, and says what it is not cut by.
        for then in ("몇 대야?", "켜진 것만"):
            self.assertIn("문장의 'prod 리소스 풀' 은(는) 조건으로 적용하지 않았습니다", head(ask(f"prod의 {FULL} 만든 VM", then)), then)

    def test_the_day_of_the_switching_is_said_and_the_place_kept(self):
        for period, power, when, n in (("최근", "켜진", "오늘", 2), (FULL, "꺼진", "어제", made(FULL, off=True, host="esx08")), (FULL, "켜진", "이번 주에", made(FULL, off=False, host="esx08"))):
            first = f"esx08 의 {period} 만든 VM 중 {when} {power} 것"
            for turns in ((first,), (first, "몇 대야?"), (first, "메모리 큰 순으로"), (first, "2개만")):
                out = ask(*turns)
                with self.subTest(turns=turns):
                    self.assertEqual(many(out), n, head(out))
                    self.assertIn("esx08.rainbow.lab 호스트", head(out))
                    self.assertIn(f"문장의 '{when.rstrip('에')}' 은(는) 조건으로 적용하지 않았습니다", head(out))
            scope = vm_period.parse(first, NOW)
            self.assertEqual(vm_period.parse(vm_period.written(scope), NOW)[:4], scope[:4], first)


if __name__ == "__main__":
    unittest.main()
