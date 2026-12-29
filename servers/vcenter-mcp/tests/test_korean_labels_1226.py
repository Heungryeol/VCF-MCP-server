"""What reads a finished table again, with VC_TABLE_LABELS=ko as on 159 and without it (159 run on f0103584, 12-25): the tests ran without the labels alone,
and the first line that names the host, and "그 호스트" after it, were there only without them."""
import asyncio
import unittest

import demo_dryrun as D
from vcenter_mcp import pointing, tabledeco, vm_scope
from vcenter_mcp.tools import korean_headline

VM, STORE, HOST = "bvx-testvm01", "rainbow-sr01-ds-01", "esx08.rainbow.lab"


def ask(ko, *turns):
    """The last answer; a turn is the sentence, or (sentence, name)."""
    async def run():
        svc, out = D.build(2800), {}
        svc.config.table_labels = svc.config.table_units = svc.config.table_marks = ko
        for turn in turns:
            request, name = turn if isinstance(turn, tuple) else (turn, "")
            out = await svc.query(request=request, name=name, limit=15)
        return out
    return asyncio.run(run())


def head(out):
    return str(out.get("headline") or korean_headline(out) or out.get("suggested_reply") or out.get("error"))


class TestWithTheLabelsAndWithout(unittest.TestCase):
    def test_the_host_a_vm_is_on(self):
        for ko in (False, True):
            for q in (f"{VM} 이 떠 있는 호스트 뭐야?", f"{VM} 가 떠 있는 호스트 뭐야?", f"{VM} 돌고 있는 호스트", f"{VM} 이 있는 호스트", f"{VM} 이 위치한 호스트 알려줘"):
                with self.subTest(ko=ko, q=q):
                    self.assertIn("은(는) esx09.rainbow.lab 에 있습니다", head(ask(ko, q)))

    def test_a_thing_of_the_vm_is_not_where_it_is(self):
        self.assertTrue(pointing.which_host(f"{VM} VM 이 있는 호스트", VM))
        for q in (f"{VM} 스냅샷이 있는 호스트", f"{VM} 이 없는 호스트", f"{VM} 이 있는 호스트 재부팅해줘", f"{VM} 이 있던 호스트"):
            self.assertFalse(pointing.which_host(q, VM), q)

    def test_that_host(self):
        for ko in (False, True):
            for first in (f"{VM} 이 떠 있는 호스트 뭐야?", f"{VM} 어느 호스트에 있어?", f"{VM} VM 배치 호스트"):
                with self.subTest(ko=ko, first=first):
                    out = ask(ko, first, "그 호스트 업타임은?")
                    self.assertFalse(out.get("error"), out)
                    self.assertIn("esx09.rainbow.lab 업타임", head(out))

    def test_that_cluster_and_its_vms(self):
        for ko in (False, True):
            for first in (f"{VM} 돌고 있는 호스트 버전", f"{VM} 이 떠 있는 호스트 뭐야?"):
                with self.subTest(ko=ko, first=first):
                    self.assertIn("rainbow-cluster 클러스터의 VM 188대", head(ask(ko, first, "이 클러스터 VM 목록")))

    def test_the_host_of_one_that_was_asked_for_alone(self):
        self.assertNotIn("에 있습니다", head(ask(False, "esx08 의 VM 목록")))
        self.assertNotIn("에 있습니다", head(ask(False, f"{VM} VM 배치 표")))
        svc = D.build(2800)
        for head_, rows in (("| name | host |", ("| {} | h1 |", "| {} | h2 |")), ("| name | host |", ("| {} |  |",)), ("| name | power_state |", ("| {} | poweredOn |",))):      # two of the name, a host not read, no host column
            out = {"ok": True, "used": {"query": "vm_placement"}, "headline": "표", "data": {"table": "\n".join([head_, "|---|---|", *(r.format(VM) for r in rows)])}}
            svc._say_which_host(out, f"{VM} 이 떠 있는 호스트 뭐야?")
            self.assertEqual(out["headline"], "표", rows)
        for q in (f"{VM} 이 떠 있는 호스트 VM 목록", f"{VM} 과 떠 있는 호스트 목록 비교", f"어제 {VM} 이 떠 있는 호스트"):
            self.assertFalse(pointing.which_host(q, VM), q)

    def test_a_header_is_its_column(self):
        for column in tabledeco.LABELS:
            label = tabledeco.label_of(column, True)
            self.assertEqual(tabledeco.label_of(tabledeco.column_of(label), True), label)
            self.assertEqual(tabledeco.column_of(column), column)
        self.assertEqual([tabledeco.column_of(x) for x in ("이름", "호스트", "데이터스토어", "처음 보는 열")], ["name", "host", "datastore", "처음 보는 열"])
        self.assertEqual(pointing._table("| 이름 | 호스트 |\n|---|---|\n| a | b |"), [{"name": "a", "host": "b"}])


class TestTheVmsOfAKindWithItsName(unittest.TestCase):
    """The model reads the table itself and sends "1번 데이터스토어 VM 목록" with name="sc-nfs01-ds": all 145 VMs came."""

    def test_of_the_name(self):
        for ko in (False, True):
            for of, name, sentences in (("데이터스토어", STORE, ("1번 데이터스토어 VM 목록", "데이터스토어 VM 목록", "데이터스토어의 VM 목록", "3번 데이터 스토어의 VM 목록")), ("호스트", HOST, ("1번 호스트 VM 목록", "호스트 VM 목록"))):
                want = ask(ko, f"{name} {of}의 VM 목록")
                for q in sentences:
                    out = ask(ko, (q, name))
                    with self.subTest(ko=ko, q=q):
                        self.assertEqual((head(out), out["data"]["table"]), (head(want), want["data"]["table"]))
                        self.assertNotIn("전체 188대 중 15대", head(out))

    def test_it_goes_on_as_that_list(self):
        self.assertEqual(head(ask(False, ("1번 호스트 VM 목록", HOST), "꺼진 것만")), head(ask(False, f"{HOST} 호스트의 VM 목록", "꺼진 것만")))
        self.assertIn("16대", head(ask(False, ("1번 호스트 VM 목록", HOST), "꺼진 것만")))

    def test_nothing_else_is(self):
        self.assertEqual([vm_scope.vms_of_a_kind(q) for q in ("1번 데이터스토어 VM 목록", "호스트의 VM 목록")], ["datastore", "host"])
        for q in ("1번 데이터스토어 VM 목록 말고", "1번 클러스터 VM 목록", "데이터스토어 목록", "1번 데이터스토어 꺼진 VM 목록", "데이터스토어별 VM 목록", "1번 데이터스토어 VM 목록 엑셀로", "VM 목록", ""):
            self.assertEqual(vm_scope.vms_of_a_kind(q), "", q)
        self.assertNotIn("esx08", head(ask(False, ("데이터스토어 VM 목록", HOST))))                    # a name of another kind: as it was
        self.assertEqual(ask(False, ("1번 데이터스토어 VM 목록", "no-such-ds")).get("error"), "not_found")


if __name__ == "__main__":
    unittest.main()
