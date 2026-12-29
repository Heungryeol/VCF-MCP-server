"""One named datastore's room: "sc-nfs01-ds 데이터스토어 여유 공간은?" (admin, 2026-12-23).

It was answered with the VMs on the datastore, "sc-nfs01-ds 용량" with no_match. The answer is the one "왜 공간이 부족해?" has: capacity, used,
free, and who uses it (src/vcenter_mcp/ds_room.py). The sentences follow docs/KOREAN-PHRASING-CHECKLIST.md, its numbers beside them.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ds_room_1224
"""
from __future__ import annotations

import unittest
from unittest import mock

import demo_dryrun as D
import test_datastore_space_users as base
from vcenter_mcp.ds_room import named
from vcenter_mcp.tools import wire_len

DS = "sc-nfs01-ds"
ROOM = f"{DS}: 전체 20000 GB 중 17000 GB 사용(85.0%), 남은 3000 GB."

ASKS = (
    "{} 데이터스토어 여유 공간은?", "{} 데이터스토어 용량은?", "{} 용량", "{} 사용률은?", "{} 데이터스토어 전체 용량", "{} 남은 용량",
    "{} 데이터 스토어 여유공간", "데이터스토어 {} 여유 공간",                                                    # 2
    "{}의 여유 공간", "{} 데이터스토어의 남은 용량이 얼마나 돼?", "{} 용량 좀 알려 주실래요?",                          # 3
    "{} 용량 현황", "{} 데이터스토어 사용률 몇 %야?", "{} 몇 GB 남았어?", "{} 데이터스토어 용량 몇 GB 남았어?",                                                           # 4
    "{} 가용 용량", "{} 잔여 공간", "{} 데이터스토어 사용량", "{} 데이터스토어 얼마나 남았어?",                          # 5
    "{} 용량 충분해?", "{} 데이터스토어 용량 부족해?", "{} 여유 공간이 충분한가요?", "{} 용량 부족하지 않아?",                 # 6: the figures, no verdict
    "지금 {} 여유 공간", "{} 데이터스토어 현재 용량",                                                            # 7
    "vCenter 에서 {} 데이터스토어 용량 보여줘", "vSphere {} 용량",                                              # 9
    "{} datastore free space", "free space on {}", "how much free space is left on {}?", "show me the capacity of datastore {}",  # 10
    "{} 데이터스토어 Capacity", "{} 용량은？",                                                                 # 11
    "{} 데이터스토어 용량이랑 여유 공간 알려줘",                                                                  # 12
)
NOT = (
    "{} 데이터스토어 용량 말고 타입", "{} 여유 공간 빼고 정보",                                                    # 1
    "{} 데이터스토어 여유 공간 늘리는 방법", "{} 용량이 부족한 이유는?", "{} 용량 확인 방법",                             # 4
    "{} 데이터스토어 지연", "{} 상태", "{} IOPS",                                                              # 5
    "{} 지난주 용량", "{} 데이터스토어 어제 용량", "{} 최근 7일 사용률", "{} 용량 언제 가득 차?",                         # 7
    "{} 데이터스토어 용량 예측", "{} 데이터스토어 용량 추이", "{} 데이터스토어 용량 그래프", "{} growing capacity",             # 5, 10
    "{} 용량 그리고 VM 목록", "{} 데이터스토어 용량 KB", "{}를 쓰는 VM", "{}에 있는 VM 용량",                            # 12
    "{} 용량 꽉 찼어 큰일이야", "{} 데이터스토어 용량 부족 알림",                                                   # 13
    "{} 용량 부족하면 어떻게 돼?", "{} 데이터스토어 여유 공간 20% 미만이야?", "{} 용량이 0이면 정상이야?",                   # 14
)
# Of no datastore, or of all of them: what they had.
OTHERS = ("용량 큰 데이터스토어", "데이터스토어 용량 예측", "여유 공간 20% 미만 데이터스토어", "데이터스토어 여유 공간", "데이터스토어 목록이랑 용량 보여줘", "전체 데이터스토어 용량",
          "데이터스토어 총 용량", "esx11 데이터스토어 용량", "bvx-testvm01 용량", "rainbow-cluster 데이터스토어 용량", f"{DS}, esx12-datastore1 데이터스토어 용량")


class RoomOfOne(base.SpaceUsers):
    """The inventory of test_datastore_space_users, and its own tests are not run again."""

    def test_what_is_asked(self):
        for form in ASKS:
            self.assertEqual(named(form.format(DS)), DS, form)
        for form in NOT:
            self.assertNotEqual(named(form.format(DS)), DS, form)
        self.assertEqual((named("여유 공간은?", DS), named("데이터스토어 용량", DS), named("데이터스토어 용량")), (DS, DS, ""))
        for q in ("이 VM CPU 사용률", "이VM 용량", "그 호스트의 데이터스토어 여유 공간", "이 VM의 데이터스토어 여유 공간"):
            self.assertEqual(named(q), "", q)                                                              # nor is the inventory read
        self.assertEqual((named("esx08 용량", DS), named("CPU 사용률은?", DS), named("", DS)), ("esx08", "CPU", ""))

    def test_the_answer_is_the_one_why_it_is_full_has(self):
        why = self.ask(f"{DS} 데이터스토어 왜 공간이 부족해?")
        self.assertTrue(why["headline"].startswith(ROOM), why["headline"])
        for form in ASKS:
            out = self.ask(form.format(DS))
            self.assertEqual((out["headline"], base.names(out)), (why["headline"], base.names(why)), form)
        self.assertTrue(self.ask("SC-NFS01-DS 데이터스토어 용량")["headline"].startswith(ROOM))
        self.assertIn("남은 100 GB", self.ask("esx12-datastore1 여유 공간")["headline"])                      # no VM on it

    def test_the_others_are_as_they_were(self):
        for q in [form.format(DS) for form in NOT] + list(OTHERS):
            now = self.ask(q)
            with mock.patch("vcenter_mcp.ds_room.named", return_value=""):
                self.assertEqual(now, self.ask(q), q)
        for q in (f"{DS}를 쓰는 VM", "용량 큰 데이터스토어", "여유 공간 20% 미만 데이터스토어"):
            self.assertNotIn(ROOM, str(self.ask(q).get("headline")), q)

    def test_a_name_there_is_none_of(self):
        for name in ("zz-ds-99", "datastore99"):
            out = self.ask(f"{name} 데이터스토어 여유 공간은?")
            self.assertEqual(out["error"], "not_found", name)
            self.assertIn(f"'{name}' 이라는 이름의 데이터스토어가 없습니다", out["headline"])

    def test_what_cannot_be_read_is_said(self):
        q = f"{DS} 데이터스토어 여유 공간은?"
        with mock.patch.object(D.Vim, "collect_map", side_effect=RuntimeError("x")):
            out = self.ask(q)
        self.assertIn("데이터스토어 목록을 읽지 못해", out["headline"])
        self.assertEqual(out["ok"], False)
        svc = D.build(2800)
        with mock.patch.object(svc, "invoke_api", side_effect=self.nothing):
            self.assertTrue(self.ask(q, svc=svc)["headline"].startswith(f"{DS}: 전체·남은 용량을 읽지 못했습니다."))
        with mock.patch.object(D.Vim, "collect", side_effect=RuntimeError("x")):
            self.assertEqual(self.ask(q)["headline"], f"{ROOM} 이 데이터스토어의 VM 별 사용량은 읽지 못했습니다.")

    def renamed(self, **change):
        """rainbow-sr02-ds-02 under the first one's name, as in another datacenter, and `change` made to it."""
        for store in self.stores:
            if store["name"] == "rainbow-sr02-ds-02":
                store.update(name="rainbow-sr01-ds-01", **change)

    def test_two_of_one_name(self):
        self.renamed()
        for q in ("용량", "데이터스토어 여유 공간은?", "데이터스토어 왜 공간이 부족해?"):
            out = self.ask(f"rainbow-sr01-ds-01 {q}")
            self.assertIn("같은 이름의 데이터스토어가 2개입니다", out["headline"], q)
            self.assertNotIn("resolved_name", out)
            table = out["data"]["table"]
            for row in ("| 읽지 못함 | datastore-1 | 3577 | 508 | 85.8 |", "| 읽지 못함 | datastore-2 | 3577 | 529 | 85.2 |"):
                self.assertIn(row, table, q)
            self.assertNotIn("| vm |", table, q)
        orig = D.Vim.collect

        async def with_centers(vim, kind, properties):
            if kind == "Datacenter":
                return [{"name": f"dc-{n}", "datastore": [D.Ref(f"datastore-{n}")]} for n in (1, 2)]
            return await orig(vim, kind, properties)
        types_of = D.build(2800).vim_type
        with mock.patch.object(D.Vim, "collect", with_centers):
            svc = D.build(2800)
            svc.vim_type = lambda name: "Datacenter" if name == "Datacenter" else types_of(name)
            self.assertIn("| dc-2 | datastore-2 | 3577 | 529 | 85.2 |", self.ask("rainbow-sr01-ds-01 용량", svc=svc)["data"]["table"])
        for cap in (1000, 1500):
            self.assertLessEqual(wire_len(self.ask("rainbow-sr01-ds-01 용량", cap=cap)), cap)

    def test_one_no_host_reaches(self):
        orig = D.Vim.collect_map

        async def closed(vim, kind, properties):
            table = await orig(vim, kind, properties)
            if kind == "Datastore" and "summary.accessible" in properties:
                table = {m: dict(v, **{"summary.accessible": m != "datastore-90"}) for m, v in table.items()}
            return table
        with mock.patch.object(D.Vim, "collect_map", closed):
            for q in (f"{DS} 용량", f"{DS} 데이터스토어 왜 공간이 부족해?"):
                said = self.ask(q)["headline"]
                self.assertTrue(said.startswith(f"{DS}: 지금 접근할 수 없는 데이터스토어입니다"), said)
                self.assertNotIn("% ", said.split("VM ")[0])
            self.assertIn("남은 100 GB", self.ask("esx12-datastore1 용량")["headline"])

    def test_the_kind_in_a_name(self):
        for name in ("vsanDatastore", "esx09-datastore", "local_datastore"):
            for q in (f"{name} 용량", f"{name} 데이터스토어 여유 공간은?", f"free space on {name}"):
                self.assertEqual(named(q), name, q)
        self.stores[-1]["name"] = "vsanDatastore"
        self.assertIn("vsanDatastore: 전체 500 GB", self.ask("vsanDatastore 용량")["headline"])

    @staticmethod
    async def nothing(*args, **kwargs):
        return {"ok": False, "status": 503, "data": None}

    def test_the_cap(self):
        for cap in (1000, 1500, 2800):                                             # below 1000 a table is over it (docs/MANUAL.md)
            out = self.ask(f"{DS} 데이터스토어 여유 공간은?", cap=cap)
            self.assertLessEqual(wire_len(out), cap)
            self.assertIn("남은 3000 GB", out["headline"], cap)


for _name in [n for n in dir(base.SpaceUsers) if n.startswith("test_")]:
    if _name not in RoomOfOne.__dict__:
        setattr(RoomOfOne, _name, None)
del _name


if __name__ == "__main__":
    unittest.main()
