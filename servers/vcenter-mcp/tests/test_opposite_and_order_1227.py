"""Two findings of the review of 2026-12-27: the host a VM is on, for a sentence that asks where it is not; and an order and a number that went with the next follow-up."""
import asyncio
import itertools
import unittest
from unittest import mock

import demo_dryrun as D
from labdays import FULL
from test_period_scope_1195 import head, rows
from vcenter_mcp import pointing, tools, vm_counts, vm_period
from vcenter_mcp.vim_client import _local_now


def ask(*turns, limit=200):
    async def run():
        svc, out = D.build(60000), None
        for q in turns:
            out = await svc.query(request=q, limit=limit)
        return out
    return asyncio.run(run())


class TestWhereItIsNot(unittest.TestCase):
    def test_a_verb_turned_down_is_not_answered_with_its_host(self):
        for said in ("돌지 않는", "실행 안 하는", "이 실행되지 않는", "못 도는", "돌고 있지 않은", "이 안 떠 있는", "떠 있지 않던", "올라가지 않은", "배치 안 된", "말고 떠 있는", "빼고 실행 중인", "제외한", "외에 켜진", "이 없는", "이 아닌", "돌던", "만든",
                     "실행 불가능한", "올라간 적 없는", "올려둘", "옮겨야 하는", "처음 배치된", "처음 올라간", "원래 있는", "원래 돌고 있는", "이전하는", "이동 중인"):
            q = f"bvx-testvm01 {said} 호스트"
            self.assertEqual(pointing.host_of_asked(f"{q} 버전"), ("", "", False), q)
        for said in ("돌지 않는", "실행 안 하는", "이 실행되지 않는", "떠 있지 않던"):
            self.assertEqual(ask(f"bvx-testvm01 {said} 호스트 버전").get("error"), "not_found", said)
        for said in ("이 없는", "말고 떠 있는"):
            self.assertIn("빼지 못한 이름: bvx-testvm01", head(ask(f"bvx-testvm01 {said} 호스트 버전")), said)

    def test_where_it_is(self):
        for said in ("돌고 있는", "지금 실행 중인", "이 있는", "배치된", "이 배치되어 있는", "떠 있는", "이 현재 떠 있는", "올라간", "올라가 있는", "실행되고 있는", "구동 중인", "돌아가는", "위치한", "켜져 있는", "켜진", "속한", "옮긴",
                     "돌리고 있는", "올려둔", "올려 둔", "배치해 둔", "얹어 둔", "옮겨 온", "옮겨 간", "이동해 온", "이동해 간", "사는", "실행이 되고 있는", "실행시키고 있는", "실행 중에 있는", "켜 있는"):
            self.assertEqual(pointing.host_of_asked(f"bvx-testvm01 {said} 호스트 버전")[:2], ("bvx-testvm01", "버전"), said)
        self.assertIn("bvx-testvm01 은(는) esx09.rainbow.lab 에 있습니다", head(ask("bvx-testvm01 지금 실행 중인 호스트 버전")))
        self.assertIn("bvx-testvm01 은(는) esx09.rainbow.lab 에 있습니다", head(ask("bvx-testvm01 이 있는 호스트는?")))

    def test_the_hosts_of_a_cluster(self):
        for q in ("PROD 에 없는 호스트 목록", "PROD 에 속하지 않은 호스트 목록", "PROD 에서 실행 안 하는 호스트 버전", "PROD 말고 다른 호스트 목록", "PROD 호스트 말고 목록"):
            self.assertEqual(pointing.cluster_hosts_asked(q), ("", ""), q)


class TestTheSentenceIsReadBack(unittest.TestCase):
    def test_the_order_and_the_number_stay(self):
        of = f"esx08 의 {FULL} 만든 VM 중 어제 꺼진 것"
        whole, two = ask(of, "메모리 큰 순으로"), ask(of, "메모리 큰 순으로", "2개만")
        self.assertIn("메모리가 큰 순입니다", head(two))
        self.assertEqual([r["name"] for r in rows(two)], [r["name"] for r in rows(whole)][:2])
        self.assertEqual(len(rows(ask(of, "2개만", "메모리 큰 순으로"))), 2)
        for turns, holds in (((of, "메모리 큰 순으로", "2개만", "이름순으로"), "이름순입니다"), ((of, "메모리 큰 순으로", "켜진 것만"), "메모리가 큰 순입니다")):
            self.assertIn(holds, head(ask(*turns)), turns)

    def test_of_the_whole_vcenter_too(self):
        # "2개만" was two of all 188, with no word on the year.
        of = f"{FULL} 만든 VM 중 어제 꺼진 것"
        first, whole = ask(of), ask(of, "메모리 큰 순으로")
        self.assertIn("문장의 '어제' 은(는) 조건으로 적용하지 않았습니다", head(first))
        self.assertEqual(sorted(r["name"] for r in rows(first)), sorted(r["name"] for r in rows(whole)))
        two = ask(of, "메모리 큰 순으로", "2개만")
        self.assertEqual([r["name"] for r in rows(two)], [r["name"] for r in rows(whole)][:2])
        self.assertIn("만든 VM만 골랐습니다", head(two))
        self.assertIn(f"중 {len(rows(first))}대입니다", head(ask(of, "몇 대야?")))

    def test_what_its_documents_are_looked_for_by(self):
        now = _local_now()
        for said, of in (("esx08 호스트의 올해 만든 VM 메모리 큰 순 5개", "esx08 호스트의 올해 만든 VM"), ("esx08 의 올해 만든 VM 중 어제 꺼진 것 메모리 큰 순 2개", "esx08 의 올해 만든 VM 중 어제 꺼진 것"),
                         ("Tools 안 도는 VM 상위 5개", "Tools 안 도는 VM 상위 5개"), ("esx08 이 응답 없음", "esx08 이 응답 없음")):
            self.assertEqual(vm_period.subject(said, now), of)

        async def run():
            svc, asked = D.build(60000), []
            svc.kb.available = lambda: True
            svc.kb.answer = lambda wanted, **_k: asked.append(wanted)
            svc.kb.nearest = lambda *_a, **_k: []
            for q in (f"esx08 의 {FULL} 만든 VM", "메모리 큰 순으로 5개만", "해결 방법 알려줘"):
                await svc.query(request=q)
            return asked
        with mock.patch.object(tools, "solution_query", lambda text: f"<{text}>"):
            self.assertEqual(asyncio.run(run())[-1:], [f"<esx08 호스트의 {FULL} 만든 VM>"])

    def test_every_value_by_every_part_of_it(self):
        now, fields, read = _local_now(), ("place", "kind", "states", "snapshots", "order", "few", "beside", "made"), 0

        def parts(scope):
            return scope and (*(getattr(scope, f) for f in fields), [(b.said, b.value) for b in scope.bounds], scope.ask.want)
        for place, size, period, state, behind in itertools.product(("", "esx08 의 ", "rainbow-sr01-ds-01 데이터스토어의 ", "web-servers 폴더의 "), ("", "메모리 16GB 이상 ", "메모리 16GB 이상 디스크 100GB 이상 "),
                                                                    ("올해 만든", "만든 지 90일 넘은"), ("", "꺼진 ", "안 꺼진 "),
                                                                    ("", " 중 스냅샷 있는 것", " 중 스냅샷 없는 것", " 중 어제 꺼진 것", " 중 오늘 켜진 것", " 중 Tools 안 깔린 것")):
            base = vm_period.parse(f"{place}{size}{period} {state}VM{behind}", now)
            for order, few, want in itertools.product(("", *vm_period._ORDER_WORDS), (0, 5), (vm_counts.LIST, vm_counts.COUNT)) if base is not None else ():
                scope = base._replace(order=order, few=few, ask=vm_period._ASK[want])
                sentence, read = vm_period.written(scope), read + 1
                self.assertEqual(parts(vm_period.parse(sentence, now)), parts(scope), sentence)
        self.assertGreater(read, 10000)


if __name__ == "__main__":
    unittest.main()
