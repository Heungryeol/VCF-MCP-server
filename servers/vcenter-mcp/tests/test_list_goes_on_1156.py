"""A list's later page says which list it goes on with (QA of #1156).

"VM 목록 보여줘" -> another answer -> "VM 나머지 보여줘" was headed "전체 188대 중 16~30번째를 표시합니다." -- the count alone, under a
document or a "없습니다", does not tell what goes on. NSX's pages say it since #953 C-08 ("세그먼트 이어서: 전체 …") and Operations'
before that; vCenter's say it now: "VM 이어서: 전체 188대 중 16~30번째를 표시합니다."

The name goes on last, on the finished answer, and only where the answer is otherwise the same: no row, chip or chip line is
given up for it, and it takes no answer over the cap (tools._line_is_free).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_list_goes_on_1156
"""
import asyncio
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import demo_dryrun as D                                          # noqa: E402
from vcenter_mcp import tools as T                               # noqa: E402

REST = "나머지 보여줘"


def pages(question, count=2, limit=2, cap=8000, lean=True):
    """The first `count` pages of the question's list, as the server sends them."""
    service = D.build(cap)
    service.config.lean_tools = lean

    async def run():
        out = [await service.query(request=question, limit=limit)]
        for _ in range(count - 1):
            out.append(await service.query(request=REST, limit=limit))
        return out
    return [T.slim_result(r) if lean else r for r in asyncio.run(run())]


class TestALaterPageNamesItsList(unittest.TestCase):
    def test_each_list(self):
        for question, head in (
                ("VM 목록 보여줘", "VM 이어서: 전체 188대 중 3~4번째를 표시합니다."),
                ("꺼진 VM 목록 보여줘", "VM 이어서: 전체 188대 중 해당 63대의 3~4번째를 표시합니다."),
                ("데이터스토어 목록 보여줘", "데이터스토어 이어서: 전체 6개 중 3~4번째를 표시합니다."),
                ("네트워크 목록 보여줘", "네트워크 이어서: 전체 5개 중 3~4번째를 표시합니다."),
                ("호스트 연결 상태", "호스트 이어서: 전체 4대 중 3~4번째를 표시합니다."),
                ("분산 포트그룹 목록", "분산 포트그룹 이어서: 전체 4개 중 해당 3개의 3번째를 표시합니다."),
                ("스냅샷 있는 VM", "스냅샷 있는 VM 이어서: 전체 스냅샷 18개 중 3~4번째를 표시합니다."),
                ("vGPU 붙은 VM", "vGPU 붙은 VM 이어서: 전체 4대 중 3~4번째를 표시합니다."),
                # The rows are the VMs, whatever else the query's key names.
                ("VM별 데이터스토어", "VM 이어서: 전체 188대 중 3~4번째를 표시합니다."),
                ("VM별 네트워크", "VM 이어서: 전체 188대 중 3~4번째를 표시합니다."),
                ("VM Tools 상태", "VM 이어서: 전체 188대 중 3~4번째를 표시합니다."),
                # The line that no VM was switched comes first; the name stands at the count.
                ("전원 on 인 VM 전부 꺼줘", "이 서버는 읽기 전용이라 VM 전원을 켜거나 끄지 않습니다. "
                                      "VM 이어서: 전체 188대 중 해당 125대의 3~4번째를 표시합니다.")):
            with self.subTest(question):
                first, second = pages(question)
                self.assertNotIn("이어서:", first["headline"])                 # the first page is under its own question
                self.assertEqual(second["headline"], head)

    def test_a_page_with_a_name_of_its_own_is_left(self):
        for question, said in (("esx08 에 있는 VM 목록", "esx08.rainbow.lab 의 VM 47대 — 47대 중 3~4번째를 표시합니다."),
                               ("VMkernel 어댑터 MTU 보여줘", "호스트 4대 VMkernel 어댑터 14개"),
                               ("호스트 인증서 만료일", "호스트 4대 인증서")):
            with self.subTest(question):
                second = pages(question)[1]
                self.assertTrue(second["headline"].startswith(said), second["headline"])
                self.assertNotIn("이어서:", second["headline"])

    def test_what_the_rows_are(self):
        def head(line="전체 9개 중 4~6번째를 표시합니다.", page="4-6 of 9", **used):
            out = {"headline": line, "page": page, "used": used}
            T.name_the_list(out)
            return out["headline"].split("전체")[0]
        for query, want in (("clusters", "클러스터"), ("cluster_hosts", "호스트"), ("host_vmk", "VMkernel 어댑터"), ("host_pnics", "vmnic"),
                            ("host_storage_paths", "스토리지 장치"), ("login_failures", "로그인 실패"), ("host_builds", "호스트"),
                            ("vm_datastore", "VM"), ("vm_tools+vm_snapshots", "VM"), ("vm_snapshots+vm_tools", "스냅샷 있는 VM"), ("dvs_list", "분산 스위치")):
            with self.subTest(query):
                self.assertEqual(head(source="vsphere-sdk", query=query), f"{want} 이어서: ")
        self.assertEqual(head(path="/api/vcenter/storage/policies"), "")           # no word of the label table in it
        self.assertEqual(head(path="/api/vcenter/cluster"), "클러스터 이어서: ")
        # One object's parts are not VMs, and a call that names no list gets no name.
        self.assertEqual(head(path="/api/vcenter/vm/{vm}/hardware/disk"), "")
        self.assertEqual(head(), "")
        self.assertEqual(head(query="topology"), "")
        # Only a later page.
        self.assertEqual(head(page="", query="vm_tools"), "")
        self.assertEqual(head(line="전체 9개 중 3개를 표시합니다.", query="vm_tools"), "")

    def test_the_name_costs_the_answer_nothing(self):
        # The same answers with and without it at every cap: rows, chips and the finished chip line are the same, and an
        # answer that fits still fits. Both servers -- the full one sends the answer unslimmed.
        named = 0
        for lean in (True, False):
            for question in ("VM 목록 보여줘", "스냅샷 있는 VM", "VM Tools 상태"):
                for cap in (600, 700, 1000, 1300, 1900, 2000):
                    with self.subTest(question, cap=cap, lean=lean):
                        got = pages(question, count=3, limit=15, cap=cap, lean=lean)
                        with mock.patch.object(T, "name_the_list", lambda result: None):
                            bare = pages(question, count=3, limit=15, cap=cap, lean=lean)
                        for with_name, without in zip(got, bare):
                            said = "이어서: 전체" in str(with_name.get("headline"))
                            named += said
                            if said:
                                self.assertLessEqual(T.wire_len(with_name), cap)
                            self.assertEqual({k: v for k, v in with_name.items() if k != "headline"},
                                             {k: v for k, v in without.items() if k != "headline"})
                            if not said:
                                self.assertEqual(json.dumps(with_name, ensure_ascii=False), json.dumps(without, ensure_ascii=False))
        self.assertGreater(named, 30)


if __name__ == "__main__":
    unittest.main()
