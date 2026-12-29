"""Wave 6 of 12-28 (#1195): a host whose power state vCenter did not give, the ranking by the given disk, and the documents asked for beside "multipath" and "NIC 드롭"."""
import asyncio
import os
import unittest
from unittest import mock

import demo_dryrun as D
from test_vc_negate_1213 import KB_DIR, ask_with_kb
from vcenter_mcp import manual_ask, vim_client, vm_scope
from vcenter_mcp.tools import slim_result


def ask(*turns, **more):
    async def go():
        svc = D.build(8000)
        for q in turns:
            out = await svc.query(request=q, limit=15, **more)
        return slim_result(out)
    return asyncio.run(go())


class TestAPowerStateThatWasNotRead(unittest.TestCase):
    """"대기 모드 호스트 있어?" said 0 of 4 with one host's power state not given."""

    @staticmethod
    def ask(question, power, rest):
        service = D.build(8000)
        collect, send = service.vim.collect, D.Rest.send

        async def read(kind, properties):
            rows = [dict(r) for r in await collect(kind, properties)]
            if "runtime.powerState" in properties and kind == "HostSystem":
                rows[1]["runtime.powerState"] = power
            return rows

        async def sent(self, prepared):
            status, rows, headers = await send(self, prepared)
            if prepared.url.split("?")[0].endswith("/vcenter/host"):
                rows = [dict(r) for r in rows]
                rows[1] = {k: v for k, v in dict(rows[1], power_state=rest).items() if v is not None}
            return status, rows, headers
        service.vim.collect = read
        with mock.patch.object(D.Rest, "send", sent):
            return slim_result(asyncio.run(service.query(request=question, limit=15)))["headline"]

    def test_it_is_said(self):
        mode = "대기 모드인지 확인하지 못한 1대는 넣지 않았습니다(값을 읽지 못함)."
        power = "전원 상태를 확인하지 못한 1대는 넣지 않았습니다(값을 읽지 못함)."
        for sdk, rest in ((None, None), ("unknown", "UNKNOWN")):
            for q, line in (("대기 모드 호스트 있어?", f"전체 4대 중 0대가 해당합니다. {mode}"), ("대기 모드 아닌 호스트", f"전체 4대 중 3대가 해당합니다. {mode}"),
                            ("꺼진 호스트 있어?", f"전체 4대 중 0대가 해당합니다. {power}"), ("켜진 호스트 목록", f"전체 4대 중 3대가 해당합니다. {power}"),
                            # The power state does not decide these.
                            ("유지보수 모드인 호스트 있어?", "전체 4대 중 0대가 해당합니다."), ("호스트 전원 상태", "호스트 4대를 표시합니다.")):
                with self.subTest(q=q, sdk=sdk):
                    self.assertEqual(self.ask(q, sdk, rest), line)
        for q, line in (("대기 모드 호스트 있어?", "전체 4대 중 0대가 해당합니다."), ("꺼진 호스트 있어?", "전체 4대 중 0대가 해당합니다."), ("켜진 호스트 목록", "호스트 4대를 표시합니다.")):
            self.assertEqual(self.ask(q, "poweredOn", "POWERED_ON"), line, q)

    def test_which_state_is_missing(self):
        rows = [{"name": "a", "power_state": "", "maintenance_mode": None}, {"name": "b", "power_state": "standBy", "maintenance_mode": False}]
        for q, kept, said in (("유지보수 모드이거나 대기 모드인 호스트", ["b"], "유지보수·대기 모드인지 확인하지 못한 1대"), ("유지보수 모드 호스트", [], "유지보수 모드인지 확인하지 못한 1대"),
                              ("대기 모드 호스트", ["b"], "대기 모드인지 확인하지 못한 1대"), ("호스트 상태", ["a", "b"], "")):
            with self.subTest(q):
                self.assertEqual([r["name"] for r in vim_client._host_state_refine(rows, q)], kept)
                line = vim_client.host_state_unread(rows, q)
                self.assertTrue(line.startswith(said) and bool(line) == bool(said), line)


class TestTheDiskAVmWasGiven(unittest.TestCase):
    """"디스크를 가장 많이 할당받은 VM 5개" was the first VMs, with "조건으로 적용하지 않았습니다"."""
    FIRST = [f"rainbow-mgmt-vcf-workload-{n}" for n in range(187, 180, -1)]

    @staticmethod
    def names(out):
        return [r.split("|")[1].strip() for r in out["data"]["table"].splitlines()[2:]]

    def test_the_ranking(self):
        for q, n in (("디스크를 가장 많이 할당받은 VM 5개", 5), ("디스크 가장 많이 할당된 VM 3개 보여줘", 3), ("디스크 할당량이 가장 큰 VM 7개는?", 7), ("디스크를 제일 많이 할당받은 가상 머신", 5)):
            out = ask(q)
            self.assertEqual(self.names(out), self.FIRST[:n], q)
            self.assertNotIn("적용하지 않았습니다", out["headline"], q)

    def test_so_many_of_it(self):
        for turns, want in ((("디스크를 가장 많이 할당받은 VM 5개", "3개만"), self.FIRST[:3]), (("디스크를 가장 많이 할당받은 VM 5개", "7개 보여줘", "2개만"), self.FIRST[:2]),
                            (("디스크를 가장 많이 할당받은 VM 2개", "나머지 보여줘"), self.FIRST[2:4])):
            self.assertEqual(self.names(ask(*turns)), want, turns)

    def test_other_sentences(self):
        for q in ("esx08 에서 디스크를 가장 많이 할당받은 VM 5개", "꺼진 VM 중 디스크를 가장 많이 할당받은 것 5개", "디스크를 가장 적게 할당받은 VM 5개", "디스크를 가장 많이 쓰는 VM 5개", "디스크 큰 VM 5개", "메모리를 가장 많이 할당받은 VM 5개",
                  "디스크 500GB 이상 할당된 VM", "디스크를 가장 많이 할당받은 호스트", "지난달 디스크를 가장 많이 할당받은 VM", "디스크를 가장 많이 할당받은 VM 말고", "디스크를 가장 많이 할당받은 VM 5개와 그 VM들이 쓰는 데이터스토어"):
            self.assertEqual(vm_scope.by_given_disk(q), "", q)
        for last, q in (("VM 목록", "3개만"), ("VM별 데이터스토어", "3개만"), ("디스크를 가장 많이 할당받은 VM 5개와 그 VM들이 쓰는 데이터스토어", "3개만 삭제해줘"), ("", "3개만")):
            self.assertEqual(vm_scope.so_many_given_disk(last, q), "", (last, q))


class TestInTheManualsWords(unittest.TestCase):
    """K-59: "NIC 드롭 known issue 있어?" was the list of networks, "멀티패스 구성 방법" an article on compliance."""

    def test_the_sentences(self):
        for q, said in (("NIC 드롭 known issue 있어?", "NIC 드롭 원인"), ("NIC 드롭 알려진 이슈 있어?", "NIC 드롭 원인"), ("vmnic 패킷 드롭 알려진 문제 알려줘", "NIC 드롭 원인"), ("nic drop known issues", "NIC 드롭 원인"),
                        ("멀티패스 구성 단계 알려줘", "multipath 구성 단계"), ("스토리지 멀티패싱 정책 변경 방법", "스토리지 multipath 정책 변경 방법")):
            self.assertEqual(manual_ask.in_the_manuals_words(q), said, q)
        for q in ("NIC 드롭 있어?", "NIC 드롭 보여줘", "vMotion known issue 있어?", "NIC known issue 있어?", "esx08 NIC 드롭 known issue 있어?", "most common storage path issues?", "NIC 드롭 해결 방법", "멀티패스 상태 보여줘",
                  "esx08 멀티패스 구성 방법", "멀티패스 구성 보여줘", "멀티패스", "NIC 드롭 알람 있어?", "VCF 9.1 에서 알려진 이슈가 뭐가 있어?"):
            self.assertEqual(manual_ask.in_the_manuals_words(q), "", q)

    @unittest.skipUnless(os.path.isdir(KB_DIR), "no KB bundles")
    def test_with_the_documents_loaded(self):
        self.assertIn("KB 318898", ask_with_kb("NIC 드롭 known issue 있어?")["headline"])
        self.assertIn("찾지 못했습니다", ask_with_kb("멀티패스 구성 방법")["headline"])


if __name__ == "__main__":
    unittest.main()
