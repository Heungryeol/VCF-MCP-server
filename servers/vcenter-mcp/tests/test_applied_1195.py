"""What a list of VMs was cut and put in order by, against what was asked (review of 0b77d1c4): 185 of 731 sentences got a list that left out a condition
without a word. Each answer here is held against the lab's own VMs."""
import asyncio
import itertools
import re
import time
import unittest

import demo_dryrun as D
from labdays import FULL, made
from test_period_scope_1195 import NOW, ask, head, many, rows
from vcenter_mcp import vm_age, vm_period, vm_scope
from vcenter_mcp.tools import korean_headline
from vcenter_mcp.vm_period import Applied

NOT = "적용하지 않았습니다"


def column(out, name):
    table = (out["data"]["table"] if isinstance(out["data"], dict) else out["data"]).splitlines()
    at = [c.strip() for c in table[0].strip("| ").split("|")].index(name)
    return [r.strip("| ").split(" | ")[at].strip() for r in table[2:]]


def second_page(n):
    """What the page after the first fifteen of `n` says: it ends where the rows do, and how many a year holds moves with the day."""
    return f"해당 {n}대의 16~{min(30, n)}번째"


def page(*turns):
    """What the user gets of a long list: its first fifteen."""
    async def run():
        svc, out = D.build(2800), None
        for q in turns:
            out = await svc.query(request=q, limit=15)
        return head(out)
    return asyncio.run(run())


class TestANextPageIsCutAsItsList(unittest.TestCase):
    def test_no_period_is_said_to_be_left_out(self):
        for q in [f"{p} 만든 VM" for p in (FULL, "지난달") if made(p) > 15] + ["최근 3개월 만든 VM", "최근 만든 VM"]:
            out = page(q, "나머지 보여줘")
            self.assertIn("이어서", out, q)
            self.assertNotIn(NOT, out, q)

    def test_what_was_left_out_still_is_said(self):
        self.assertIn("'작년' 은(는) 조건으로 " + NOT, head(ask("작년에 만든 VM", "하위 5개만")))
        self.assertIn(NOT, page("백업 안 된 VM", "나머지 보여줘"))


class TestOneReadingOfAPeriod(unittest.TestCase):
    def test_the_state_beside_vms_newly_made(self):
        for q, n in (("지난달 새로 생긴 VM 중 꺼져 있는 VM 목록", made("지난달", off=True)), ("이번 달 새로 생긴 꺼진 VM", made("이번 달", off=True)), ("올해 새로 생긴 켜진 VM", made("올해", off=False)), ("지난달 신규 생성 VM 중 켜진 VM", made("지난달", off=False)), ("이번 주 새로 생긴 VM 지워도 돼?", made("이번 주")),
                     ("올해 추가된 VM", made("올해")), ("3개월 이상 된 VM 중 꺼진 것", 48)):
            self.assertEqual(many(ask(q)), n, q)

    def test_recently_of_something_else_is_no_creation(self):
        for q in ("최근 재부팅된 VM", "최근 30일 VM", "이번 달 VM 생성 현황 전원 꺼진 이유"):
            self.assertIsNone(vm_period.asked(q, NOW), q)


class TestTheOrder(unittest.TestCase):
    def test_beside_a_size(self):
        for turns, way in ((("디스크 1TB 이상 VM 메모리 작은 순으로 5개",), 1), (("디스크 500GB 넘는 VM 메모리 큰 순으로",), -1), (("디스크 500GB 넘는 VM", "메모리 큰 순으로"), -1), (("CPU 8개 이상인 VM 메모리 큰 순으로",), -1),
                           (("꺼진 VM 중 메모리 제일 큰 거",), -1), (("작년에 만든 VM 중 메모리 제일 큰 거",), -1), (("작년에 만든 VM 메모리 큰 것부터",), -1), (("esx08 의 VM 목록", "메모리 작은 순으로 5개"), 1),
                           (("작년에 만든 VM 중 메모리가 가장 큰 것 3개",), -1)):
            out = ask(*turns)
            memory = [float(v) * way for v in column(out, "memory_GiB")]
            self.assertEqual(memory, sorted(memory), turns)
            self.assertIn("메모리가 " + ("작은" if way > 0 else "큰") + " 순입니다", head(out), turns)
        self.assertEqual(len(rows(ask("esx08 의 VM 목록", "메모리 작은 순으로 5개"))), 5)

    def test_by_the_day_they_were_made(self):
        for q in ("최근 생성 순 VM 목록", "최근 만든 순으로 VM 보여줘"):              # not turned round
            days = column(ask(q), "created")
            self.assertEqual(days, sorted(days, reverse=True), q)
            self.assertNotIn("오래된 순", head(ask(q)))
        days = column(ask("VM 생성일 알려줘", "오래된 순으로"), "created")
        self.assertEqual(days, sorted(days))


class TestTheSizes(unittest.TestCase):
    def test_in_other_words(self):
        for q in ("작년에 만든 VM 중 CPU 8개인 것", "작년에 만든 VM 중 8코어 이상"):
            self.assertEqual(many(ask(q)), made("작년", cpu=8), q)
        self.assertEqual(set(column(ask("CPU 8개인 VM"), "cpu_count")), {"8"})
        self.assertEqual(len(rows(ask(f"{FULL}에 만든 VM 중 CPU 8개인 것"))), made(FULL, cpu=8))          # its 8 is no number of rows

    def test_how_many(self):
        for turns, n in ((("메모리 16GB 이상 꺼진 VM 몇 대야?",), 39), (("CPU 8개 이상인 켜져 있는 VM 몇 대야?",), 31), (("메모리 16GB 이상 VM 목록", "몇 대야?"), 116),
                         (("rainbow-sr01-ds-01 의 켜져 있는 VM 몇 대야?",), 32)):
            self.assertIn(f"중 {n}대입니다", head(ask(*turns)), turns)
        self.assertEqual(head(ask("rainbow-sr01-ds-01 의 꺼진 VM 몇 대야?")), "rainbow-sr01-ds-01: 꺼진 VM 이 없습니다(VM 188대 확인).")          # not the 63 of them all


class TestWhatIsNotRead(unittest.TestCase):
    def test_it_is_said(self):
        for q, words in (("작년에 만든 VM 중 Tools 안 깔린 거", "작년"), ("올해 만든 VM 중 IP 없는 것", "IP 없는"), ("올해 새로 생긴 rainbow VM", "rainbow")):
            self.assertIn(f"문장의 '{words}' 은(는) 조건으로 {NOT}", head(ask(q)), q)

    def test_a_place_behind_them_is_applied(self):
        for q, n in ((f"{FULL} 추가된 VM esx08 만", made(FULL, host="esx08")), ("작년에 만든 VM 중 esx08 에 있는 것", made("작년", host="esx08")), ("작년에 만든 VM 중 rainbow-cluster 클러스터에 있는 VM", made("작년"))):
            self.assertIn(f"중 {n}대", head(ask(q)), q)
            self.assertNotIn(NOT, head(ask(q)), q)

    def test_a_place_behind_the_ones_lately_made(self):
        for q, n in (("최근 만든 VM 중 esx08 에 있는 거", 4), ("새로 만든 VM 중 rainbow-cluster 에 있는 것", 17)):
            self.assertEqual(many(ask(q)), n, q)
            self.assertIn("최근 30일", head(ask(q)))
            self.assertNotIn(NOT, head(ask(q)))

    def test_and_nothing_of_what_was(self):
        for q in ("작년에 만든 VM", "작년에 만든 VM 5개만", "작년에 만든 VM 중 꺼진 것만 보여줘", "작년에 만든 VM 목록만 보여줘", "VM 중에 만든 지 90일 넘은 것", "최근 재부팅된 VM", "메모리 8gb 짜리 VM 몇 대 생성 가능?", "작년에 만든 VM 중 스냅샷 있는 것",
                  "이번 달 신규 VM 중 꺼진 거", "작년에 만든 VM 중 실행 중인 거", "작년에 만든 VM 중 가동 중인 것", "작년에 만든 VM 중 종료된 거", "작년에 만든 VM 중 이름에 test 들어간 거",
                  "올해 만든 VM 중 이름에 test 들어간 거", "작년에 만든 VM 중 처음 5개", "작년에 만든 VM 중 아무거나 3개", "작년에 만든 VM 중 가장 최근 것", "지난달 신규 생성 VM 중 켜진 VM", "지난달 새로 생긴 VM 중 꺼져 있는 VM 목록", "디스크 500GB 넘는 VM 어느 데이터스토어에 있어?"):
            self.assertNotIn(NOT, head(ask(q)), q)

    PERIODS = ("올해 만든", "작년에 만든", "이번 달에 만든", "지난달 생성된", "만든 지 90일 넘은", "최근 만든")

    def test_whatever_way_it_is_put_there_is_no_note(self):
        # Only a known kind of condition is said to be left out: by the words that are none it came back three reviews in a row.
        for period, said in itertools.product(self.PERIODS, (
                "지금 켜져 있는 거", "켜진 건 뭐야?", "꺼진 것만 골라줘", "꺼진 것만 정리해줘", "꺼진 VM 이름", "가장 오래된 7개", "네트워크가 pg-vlan-101 인 거", "켜진 게 있나요?", "어느 것이 켜져 있나요?", "뭐가 꺼져 있어?", "꺼져 있는 애들",
                "메모리 16GB 이상인 애들", "어떤 게 꺼져 있어?", "켜진 상태인 VM 5개", "현재 꺼진 것 3개", "꺼진 것 전부", "꺼진 것만 다 보여줘", "꺼진 VM 이름만", "꺼진 것 최대 5개", "꺼진 것 5개 정도", "작동 중인 거", "동작 중인 VM", "가장 최근 것")):
            q = f"{period} VM 중 {said}"
            self.assertNotIn(NOT, head(ask(q)), q)

    def test_the_word_that_joins_a_size_is_none(self):
        for q in (f"메모리 16GB 이상이면서 {FULL}에 만든 VM", f"메모리 16GB 이상이고 {FULL}에 만든 VM"):
            self.assertEqual(many(ask(q)), made(FULL, mem=16), q)
            self.assertNotIn(NOT, head(ask(q)), q)

    def test_and_a_known_kind_is_named_whole(self):
        for period, (said, named) in itertools.product(self.PERIODS, (
                ("IP 없는 것", "IP 없는"), ("백업용", "백업용"), ("정지된 VM", "정지된"), ("test 들어간 VM", "test 들어간"), ("우분투인 것", "우분투인"), ("템플릿인 거", "템플릿인"),
                ("이름이 bvx 로 시작하는 것", "이름이 bvx 로 시작하는"), ("꺼진 것 중 IP 없는 것", "IP 없는"))):
            q = f"{period} VM 중 {said}"
            self.assertRegex(head(ask(q)), rf"'(?:[^']*, )?{named}' 은\(는\) 조건으로 {NOT}", q)

    PIECES = (("Tools 안 깔린", ""), ("IP 없는", ""), ("백업 안 된", ""), ("템플릿 아닌", ""), ("rhel", " 인"), ("Ubuntu", " 인"), ("윈도우 아닌", ""), ("rainbow-cluster", " 의"), ("esx09", " 의"), ("test 들어간", ""), ("web 서버인", ""),
              ("이름이 bvx 로 시작하는", ""), ("pg-vlan-101 에 연결된", ""), ("USB 달린", ""), ("Tools 버전이 낮은", ""), ("HA 보호 안 되는", ""))
    AROUND = (("", " 것"), ("", " 꺼진 것"), ("", " 꺼진 VM 5개"), ("", " 켜진 것 3개만"), ("꺼진 것 중 ", " 것"), ("켜져 있고 ", " 것 5개"), ("꺼진 VM 중 ", " 것 메모리 큰 순"), ("", " 것 메모리 큰 순 3개"), ("", " 켜진 VM 이름순"), ("가장 최근 5개 중 ", " 것"))
    ASKED = ("", " IP 알려줘", " IP 목록", " Tools 버전 알려줘", " 게스트 OS", " csv 로 뽑아줘", " vCenter 에서", " 보여줘")

    def test_what_is_quoted_is_the_condition_to_the_letter(self):
        # Three reviews: the power, the number and the columns that were shown stood in the quote with it.
        for where in ("", "esx08 에서 "):
            place = "esx08" if where else ""
            for (piece, joint), (before, after), asked in itertools.product(self.PIECES, self.AROUND, self.ASKED):
                q = f"작년에 만든 VM 중 {before}{piece}{joint}{after}{asked}"
                self.assertEqual(vm_period._not_read(q, Applied(states=True, place=place)), [piece], q)
        for (piece, joint), (before, after) in itertools.product(self.PIECES[:9], self.AROUND[1:6]):
            q = f"작년에 만든 VM 중 {before}{piece}{joint}{after}"
            for said in re.findall(r"문장의 '([^']+)'", head(ask(q))):
                self.assertIn(said, (piece, "작년", f"작년, {piece}"), q)

    def test_no_condition_is_quoted_where_there_is_none(self):
        for where, (before, after), asked in itertools.product(("작년에 만든", "이번 달 만든", "esx08 의 작년에 만든"), (("", "꺼진 것"), ("", "켜진 VM 5개"), ("", "켜진 것들"), ("", "꺼진 것 메모리 큰 순"), ("가장 최근 ", "3개")),
                                                              (*self.ASKED, " IP 랑 OS", " IP 주소", " MAC 주소", " VMware Tools 상태", " UUID", " folder", " owner", " datastore 어디야", " OS 별로", " 엑셀로", " vCenter 에 있는 것")):
            q = f"{where} VM 중 {before}{after}{asked}"
            self.assertEqual(vm_period._not_read(q, Applied(states=True, place="esx08")), [], q)
        for q in ("작년에 만든 VM 중 꺼진 것 IP 알려줘", "올해 만든 VM 중 켜진 것 IP 목록", "이번 달 만든 VM 중 꺼진 것 Tools 버전 알려줘", "이번 달 만든 VM 중 켜진 것 게스트 OS", "이번 달 만든 VM 중 꺼진 것만 csv 로 뽑아줘", "이번 달 만든 VM 중 꺼진 것 vCenter 에서",
                  "작년에 만든 VM 중 가장 최근 5개 IP"):
            self.assertNotIn(NOT, head(ask(q)), q)

    def test_a_size_that_was_not_read_beside_one(self):
        self.assertIn("문장의 '메모리 16GB 이상, IP 없는' 은(는)", head(ask("작년에 만든 VM 중 메모리 16GB 이상인 IP 없는 것")))
        self.assertNotIn(NOT, head(ask("작년에 만든 VM 중 메모리 16GB 이상인 것 IP")))

    def test_a_size_and_another_beside_a_place(self):
        q = "esx08 의 작년에 만든 VM 중 메모리 16GB 이상인 IP 없는 것"
        for turns in ((q,), (q, "켜진 것만")):
            self.assertIn("문장의 '메모리 16GB 이상, IP 없는' 은(는)", head(ask(*turns)))
        base = vm_period.parse(q, NOW)
        self.assertEqual(vm_period.parse(vm_period.written(base), NOW).beside, base.beside)

    def test_beside_a_table_that_reads_its_own_nothing_is_said(self):
        # Which of its conditions a joined table was cut by it does not say: "'vmx-21' 은(는) 조건으로 적용하지 않았습니다" stood over rows that all are (QA and review of 5b96a776).
        for q in ("작년에 만든 VM 중 Tools 없는 거", "작년에 만든 VM 중 Tools 미설치된 것", "작년에 만든 VM 중 dev 리소스 풀에 있는 거", "작년에 만든 VM 중 vmx-21 인 거", "최근 만든 VM 중 tools 안 도는 거"):
            self.assertNotIn(NOT, head(ask(q)), q)
        for q, said in (("작년에 만든 VM 중 IP 있는 거", "IP 있는"), ("작년에 만든 VM 중 USB 달린 거", "USB 달린"), ("esx08 에서 올해 만든 VM 중 Tools 없는 거", "Tools 없는"), ("esx08 에서 작년에 만든 VM 중 Tools 꺼진 거", "Tools 꺼진")):
            self.assertIn(f"문장의 '{said}' 은(는) 조건으로 {NOT}", head(ask(q)), q)

    def test_the_very_value_a_joined_table_took_its_rows_by(self):
        # The creation dates' line is written before the other table cuts the rows: over 56 of the pool stood that the pool was not applied.
        for of in ("prod 리소스 풀", "prod 풀", "dev resource pool", "PROD 리소스 풀", "vmx-15", "vmx-21", "하드웨어 버전 15"):
            for q in (f"{of}{'인' if of[-1] in '15' else '의'} {FULL} 만든 VM", f"{FULL} 만든 {of}{' 인' if of[-1] in '15' else '의'} VM"):
                self.assertLess(many(ask(q)), made(FULL), q)
                # Which rows a year holds moves with the day this runs on: there is a next page only past the fifteen shown.
                for out in [head(ask(q))] + ([page(q, "나머지")] if many(ask(q)) > 15 else []):
                    self.assertIn("만든 VM만 골랐습니다", out)
                    self.assertNotIn(NOT, out, q)

    def test_and_nothing_but_that_value(self):
        # Rows of prod came for each of the first ones, and for the others only a part of what is noted is what the rows were taken by (review of c4d6fb32).
        for said in ("production 리소스 풀의", "prod2 리소스 풀의", "nonprod 리소스 풀의", "prod/web 리소스 풀의", "prod 리소스 풀에 없는", "prod 리소스 풀이 아닌", "prod 리소스 풀 외의", "prod 리소스 풀 빼고", "prod 리소스 풀 제외한",
                     "prod 리소스 풀의 web", "web prod 리소스 풀의", "prod 리소스 풀의 백업용", "prod 와 dev 리소스 풀의", "prod 리소스 풀의 vmx-21", "web vmx-21", "vmx-15 인 web", "prod 폴더의"):
            self.assertIn(NOT, head(ask(f"{said} {FULL} 만든 VM")), said)

    def test_two_of_them_are_not_said_to_be_left_out(self):
        for q in ("작년에 만든 VM 중 vmx-15 또는 vmx-21 인 것", "작년에 만든 VM 중 prod 리소스 풀이나 dev 리소스 풀에 있는 것"):
            self.assertNotIn(NOT, head(ask(q)), q)

    def test_the_word_the_gpu_table_was_chosen_by_is_no_name(self):
        n = len(rows(ask("GPU VM 목록")))
        for first in ("GPU VM 목록", "vGPU VM"):
            for then in ("메모리 큰 순으로", "메모리 큰 순으로 5개만"):
                out = ask(first, then)
                self.assertEqual(len(rows(out)), n, head(out))
                self.assertNotIn(NOT, head(out), (first, then))
        for first in ("gpu-node VM", "gpu-cluster VM", "snapshot-srv VM"):
            self.assertIn(f"'{first.split()[0]}' 은(는) 이름을 찾지 못해 조건으로 {NOT}", head(ask(first, "메모리 큰 순으로 5개만")), first)

    def test_no_piece_is_cut_out_of_a_word(self):
        self.assertEqual([vm_period._not_read(f"올해 만든 VM 중 {q}", Applied(states=True)) for q in ("꺼진 VM 포함한 목록", "꺼진 것도 포함한 목록", "이름 포함된 목록", "켜진 것은 포함한 것")], [[]] * 4)
        self.assertEqual(vm_period._not_read("올해 만든 VM 중 미설치된 것", Applied()), [])
        self.assertEqual(vm_period._not_read("올해 만든 VM 중 IP 미할당 것 Tools 미설치인 것", Applied()), ["Tools 미설치인"])

    def test_a_long_word_costs_nothing(self):
        for word in ("가", "가b", "이름", "x-", "a1"):
            q = "올해 만든 VM 중 " + word * 2000
            start = time.monotonic()
            vm_period._not_read(q, Applied())
            vm_period.not_among(q, Applied(), NOW)
            self.assertLess(time.monotonic() - start, 1, word)

    def test_not_of_the_place_it_was_cut_by(self):
        for said, place in itertools.product(("esx08 에 없는", "esx08 아닌"), ("esx08", "esx08.rainbow.lab")):
            self.assertEqual(vm_period._not_read(f"작년에 만든 VM 중 {said} 것", Applied(place=place)), [said])
        self.assertEqual(vm_period._not_read("작년에 만든 VM 중 esx08 에 있는 것", Applied(place="esx08.rainbow.lab")), [])

    def test_a_size_is_named_once(self):
        self.assertEqual(len(re.findall("100gb 이상", head(ask("만든 지 3개월 안 넘은 꺼진 가상머신 중 디스크 100GB 이상 5개")).lower())), 1)

    def test_in_its_own_letters_beside_a_place(self):
        for q, said in (("esx08 에서 작년에 만든 VM 중 중지된 거", "중지된"), ("esx08 의 작년에 만든 VM 중 Tools 없는 켜진 VM 2개", "Tools 없는"), ("esx08 에서 작년에 만든 VM 중 pg-vlan-101 에 연결된 거", "pg-vlan-101 에 연결된"),
                        ("esx08 의 작년에 만든 VM 중 IP 없는 RHEL 인 것 5개", "IP 없는, RHEL")):
            self.assertIn(f"문장의 '{said}' 은(는) 조건으로 {NOT}", head(ask(q)), q)

    def test_set_up_is_made(self):
        # "배포한" beside another condition left the period out, and nothing said so.
        for q, n in (("작년에 배포한 VM 중 IP 없는 것", made("작년")), ("작년에 배포한 VM 중 꺼진 것", made("작년", off=True))):
            self.assertEqual(many(ask(q)), n, q)
        self.assertIn("'IP 없는' 은(는) 조건으로 " + NOT, head(ask("작년에 배포한 VM 중 IP 없는 것")))
        self.assertEqual(vm_age.as_made("작년에 설치한 VM Tools 버전", NOW), "")

    def test_off_in_letters_and_an_order_by_name(self):
        # Both lists are what was asked for: cut to those that are off, and by name with no word on it.
        for q, n in (("작년에 만든 VM 중 전원 off 인 거", made("작년", off=True)), ("작년에 만든 VM 중 power off 인 거", made("작년", off=True)), ("작년에 만든 VM 중 전원 on 인 것", made("작년", off=False)), ("rainbow-sr01-ds-01 데이터스토어 이름순", 32)):
            out = ask(q)
            self.assertEqual(many(out), n, q)
            self.assertNotRegex(head(out), f"{NOT}|정렬하지 못했습니다", q)
        self.assertIn(NOT, head(ask("작년에 만든 VM 중 off 상태인 VM")))         # all 19, which are not that
        # The model's own sort put them by what they were given of the datastore, the size that table has.
        q = "rainbow-sr01-ds-01 데이터스토어 용량 큰 순"
        self.assertEqual(vm_period.not_among(q, Applied(None, "provisioned_GB desc", ()), NOW), "")
        self.assertEqual(vm_period.not_among(q, Applied(None, "provisioned_GB asc", ()), NOW), vm_scope.UNSORTED)
        for q in ("rainbow-sr01-ds-01 데이터스토어 메모리 많은 순", "rainbow-sr01-ds-01 데이터스토어 이름 역순"):
            self.assertIn("정렬하지 못했습니다", head(ask(q)), q)

    def test_the_creation_dates_own_word_for_a_size_is_enough(self):
        self.assertEqual(head(ask("작년에 만든 VM 중 16GB 이상")).count(NOT), 1)

    def test_both_of_two_sizes_that_were_not_read(self):
        # Eight rows came for the 8 of "CPU 8개", and only the memory was named.
        self.assertIn("'CPU 8개, 메모리 32GB인' 은(는) 조건으로 " + NOT, head(ask("CPU 8개 메모리 32GB짜리 VM")))

    def test_the_order_the_table_says_it_is_in(self):
        for q in ("VM 만든 날짜 순으로", "이번 달 만든 VM 생성일 순으로", "작년에 만든 VM 생성일순"):
            self.assertIn("생성일이 오래된 순입니다", head(ask(q)), q)
            self.assertNotIn(vm_scope.UNSORTED, head(ask(q)), q)

    def test_once(self):
        for q in ("이번 달에 만들지 않은 VM", "90일 이상 된 꺼진 VM"):
            self.assertEqual(head(ask(q)).count(NOT), 1, head(ask(q)))

    def test_by_the_value(self):
        year = vm_age.read("작년에 만든 VM", NOW).ask
        q = "작년에 만든 VM 중 8코어 이상 메모리 큰 순"
        self.assertEqual(vm_period.not_among(q, Applied(year, "memory_GiB desc", ("CPU 8개 이상",)), NOW), "")
        self.assertEqual(vm_period.not_among(q, Applied(year, "", ("CPU 8개 이상",)), NOW), vm_scope.UNSORTED)
        self.assertIn("'작년, CPU 8개 이상'", vm_period.not_among(q, Applied(None, "memory_GiB desc", ()), NOW))

    def test_a_place_with_none_is_named(self):
        # Not esx08: its newest VM was made as this module was imported, "yesterday" for a run that began before midnight (the 159 deploy of 12-27).
        self.assertIn("esx09.rainbow.lab 호스트에 어제", head(ask("esx09 에 어제 만든 VM 있어?")))

    def test_spaces_cost_nothing(self):
        for q in ("이번 달에 만든" + " " * 2000 + "VM", "메모리" + " " * 2000 + "VM 큰", "VM 중" + " " * 2000 + "x", "작년 VM " + "메모리 큰 " * 300, "CPU " * 800 + "VM"):
            start = time.monotonic()
            for read in (vm_scope.in_columns, lambda q: vm_scope.refined("esx08 의 VM 목록", q), lambda q: vm_scope.refined(q, "꺼진 것만"), lambda q: vm_period.not_among(q, Applied(), NOW), lambda q: vm_period.asked(q, NOW)):
                read(q)
            self.assertLess(time.monotonic() - start, 0.5, q[:20])


class TestAPlaceAPeriodAndASecondName(unittest.TestCase):
    """"esx08 의 올해 만든 VM 중 pg-vlan-101 에 연결된 것", then "켜진 것만": of all 188 VMs, with no word on esx08 (review of 5b96a776)."""

    def test_what_comes_next_is_of_the_place(self):
        of = {"esx08 의": "esx08", "esx09 호스트의": "esx09", "192.168.110.10 의": "esx08", "rainbow-cluster 의": ""}
        second = ("pg-vlan-101 에 연결된 것", "rainbow-sr01-ds-01 에 있는 것", "esx10 에 있는 것", "네트워크가 pg-vlan-101 인 것", "ks-test-01 폴더에 있는 것", "rhel 인 것", "IP 없는 것")
        for (place, host), behind in itertools.product(of.items(), second):
            first, there = f"{place} {FULL} 만든 VM 중 {behind}", f"{host}.rainbow.lab 호스트" if host else "rainbow-cluster 클러스터"
            for then, n in (("켜진 것만", made(FULL, off=False, host=host)), ("꺼진 것만", made(FULL, off=True, host=host)), ("몇 대야?", made(FULL, host=host)), ("메모리 16GB 이상만", made(FULL, host=host, mem=16)), ("5개만", made(FULL, host=host))):
                out = ask(first, then)
                with self.subTest(first=first, then=then):
                    self.assertEqual(many(out), n, head(out))
                    self.assertIn(there, head(out))
        for behind in ("vmx-21 인 것", "k8s-node 인 것", "Tools 없는 것", "esx09 에 있는 것", "IP 없는 것"):              # a word of another table's, or of Kubernetes'
            for place, host in (("esx08 의", "esx08"), ("rainbow-cluster 의", "")):
                self.assertIn(second_page(made(FULL, host=host)), page(f"{place} {FULL} 만든 VM 중 {behind}", "나머지 보여줘"), (place, behind))
        self.assertIn(second_page(made(FULL, host="esx08")), page(f"esx08 의 {FULL} 만든 VM 중 pg-vlan-101 에 연결된 것", "나머지 보여줘"))

    def test_the_neighbours_are_as_they_were(self):
        for first, host in ((f"esx08 의 {FULL} 만든 VM 중 esx08 에 있는 것", "esx08"), (f"{FULL} 만든 VM 중 esx08 에 있는 것", "esx08"), (f"{FULL} 만든 VM 중 pg-vlan-101 에 연결된 것", "")):
            self.assertEqual(many(ask(first, "꺼진 것만")), made(FULL, off=True, host=host), first)

    def test_another_year_is_of_the_place_still(self):
        self.assertEqual(many(ask("esx08 의 작년에 만든 VM", "올해는?")), made("올해", host="esx08"))
        # Said of the new period, and not of the one before it: the words that were beside the old one go with it.
        self.assertEqual(vm_period.changed("작년에 만든 web VM", "올해는?", NOW).beside, "")


class TestAReadingThatIsNotWritten(unittest.TestCase):
    def test_two_sizes_of_the_same_column(self):
        # Written out as one sentence only one of the two is read back: a list by the 8 with no word of the 4.
        self.assertEqual(vm_period.rewritten("CPU 8개인 VM", "CPU 4개인 것만", NOW), "")
        self.assertNotRegex(head(ask("CPU 8개인 VM", "CPU 4개인 것만")), r"중 \d+대")

    def test_the_word_vm_in_name_is_no_place(self):
        for q in ("꺼진 VM 목록", "VM 목록"):
            self.assertEqual(ask(q, name="VM").get("error"), "not_found", q)          # and not every VM of the vCenter


class TestLatelyOfSomethingElse(unittest.TestCase):
    """"최근" goes with anything: these were all "VMs created in {D._today().year - 1}the last thirty days" (QA of 8ddda46f)."""

    def test_it_is_no_list_of_new_vms(self):
        for q in ("esx08 호스트 최근 알람", "esx08 호스트 최근 VM 알람", "rainbow-cluster 클러스터 최근 VM 성능", "최근 추가된 호스트", "최근 추가된 데이터스토어", "esx08 호스트 최근 이벤트", "esx08 호스트 최근 재부팅",
                  "esx08 호스트 최근 작업", "esx08 호스트 최근 vMotion", "esx08 호스트에 새로 추가된 NIC", "esx08 호스트 최근 꺼진 VM", "esx08 호스트 지난주 알람", "최근 재부팅된 VM", "새로 추가된 VM 디스크 오류", "rainbow-cluster 새로 고침"):
            self.assertIsNone(vm_period.asked(q, NOW), q)
            self.assertEqual(vm_period.of_a_place(q, NOW)[1], "", q)
            if q != "새로 추가된 VM 디스크 오류":
                self.assertFalse(vm_age.with_no_length(q), q)
                self.assertNotIn("만든 VM", head(ask(q)), q)

    def test_these_are(self):
        for turns, n in ((("최근 만든 VM", "꺼진 것만"), 6), (("최근에 만들어진 VM",), 17), (("recently created VMs",), 17), (("esx08 의 최근 만든 VM",), 4)):
            self.assertEqual(many(ask(*turns)), n, turns)


class TestWhatTheModelPutInName(unittest.TestCase):
    def test_a_place(self):
        for q, n in (("꺼진 VM", 16), ("VM 목록", 47), ("메모리 큰 순으로 VM", 47), ("꺼진 VM 몇 대야?", 16)):
            self.assertIn("esx08.rainbow.lab", head(ask(q, name="esx08")), q)
            self.assertIn(f"{n}대", head(ask(q, name="esx08")), q)
        self.assertIn("bvx-testvm01", head(ask("꺼진 VM", name="bvx-testvm01")))


class TestTwoSizesAndEnglish(unittest.TestCase):
    def test_each_is_applied(self):
        n = sum(v["mem_mib"] >= 16384 and v["cpu"] >= 8 for v in D.VMS)
        self.assertEqual(many(ask("메모리 16GB 이상이면서 CPU 8개 이상인 VM")), n)
        self.assertEqual(many(ask(f"VMs created in {D._today().year - 1}")), made("작년"))
        days = column(ask("oldest 3 VMs"), "created")
        self.assertEqual((len(days), days), (3, sorted(days)))
        self.assertEqual(head(ask("만든 지 1년 넘었고 메모리 16gb 이상인 VM")).lower().count("16gb"), 1)

    def test_not_a_vms_name_nor_one_the_sentence_has(self):
        self.assertIn("bvx-testvm01", str(ask("꺼진 VM", name="bvx-testvm01")))
        self.assertNotIn("bvx-testvm01 호스트", head(ask("꺼진 VM", name="bvx-testvm01")))
        out = ask("esx08 의 꺼진 VM", name="esx08")
        self.assertEqual(many(out), 16)

        async def both_a_host_and_a_vm():
            svc = D.build(60000)
            names = svc._vm_names

            async def with_that_one():
                return [*(await names() or []), "esx08"]
            svc._vm_names = with_that_one
            return head(await svc.query(request="꺼진 VM", name="esx08", limit=300))
        self.assertNotIn("esx08", asyncio.run(both_a_host_and_a_vm()))              # which of the two is not known: no host's list

    def test_added_is_of_vms(self):
        for q in ("올해 추가된 호스트의 VM 목록", "올해 추가된 호스트"):
            self.assertNotIn("만든 VM만", head(ask(q)), q)
            self.assertEqual(vm_age.as_made(q, NOW), "", q)
            self.assertIsNone(vm_age._MADE.search(q), q)
        self.assertIsNotNone(vm_age._MADE.search("올해 추가된 꺼진 VM"))

    def test_an_order_of_another_kind_is_theirs(self):
        for first in ("최근 만든 VM", "작년에 만든 VM", "esx08 의 VM 목록"):
            for q in ("데이터스토어 큰 순으로", "데이터스토어 이름순"):
                out = ask(first, q)
                self.assertIn("데이터스토어 6개", head(out), (first, q))
                self.assertNotIn(NOT, head(out), (first, q))


class TestAVmOnTwoHosts(unittest.TestCase):
    def test_no_host_is_picked(self):
        # Two VMs of one name on two hosts, or one whose host was not read: neither host's version is "that VM's host's".
        async def run(more):
            svc = D.build(60000)
            real = svc.vim.collect

            async def collect(kind, props):
                found = await real(kind, props)
                return [*found, more] if kind == "VirtualMachine" and props == ["name", "runtime.host"] else found
            svc.vim.collect = collect
            return await svc._host_of_vm("bvx-testvm01 돌고 있는 호스트 버전", "bvx-testvm01", "버전", True, 15)
        self.assertIsNotNone(asyncio.run(run({"name": "another", "runtime.host": D.Ref("host-0")})))
        for host in (D.Ref("host-0"), None):
            self.assertIsNone(asyncio.run(run({"name": "bvx-testvm01", "runtime.host": host})), host)


class TestTwoAtOnce(unittest.TestCase):
    def test_a_note_stays_with_its_own_list(self):
        async def run(first, second):
            svc = D.build(2800)
            for obj, name in ((svc.client, "send"), (svc.vim, "collect")):
                def slowly(real):
                    async def read(*args, **more):
                        await asyncio.sleep(0.01)
                        return await real(*args, **more)
                    return read
                setattr(obj, name, slowly(getattr(obj, name)))
            return [str(o.get("headline") or korean_headline(o)) for o in await asyncio.gather(svc.query(request=first, limit=15), svc.query(request=second, limit=15))]
        for pair in (("백업 안 된 VM", "꺼진 VM 목록"), ("30일 이상 꺼져 있는 VM", "켜진 VM 목록"), ("esx08 에 있는 백업 안 된 VM", "작년에 만든 VM")):
            said = asyncio.run(run(*pair))
            for q, line in zip(pair, said):
                self.assertEqual(NOT in line, NOT in page(q), (q, line))


if __name__ == "__main__":
    unittest.main()
