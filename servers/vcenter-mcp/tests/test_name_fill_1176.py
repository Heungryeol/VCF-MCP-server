"""The last turn's VM is not put into a sentence that says it is about something else (159, 12-23, run 51067254959).

"bvx-mcp VM 상태 알려줘" and then "물리 NIC 링크 상태 보여줘" was `no host named 'bvx-mcp'`: a VM has a NIC too, so the VM
remembered was filled in, and the sweep of the hosts' NICs looked for a host of that name. The real spec has the VM's
hardware paths and the demo's has not, so they are added here; without them nothing is filled in and nothing fails.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_name_fill_1176
"""
from __future__ import annotations

import asyncio
import copy
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402

VM = "bvx-testvm01"
STATE, PAGE = f"{VM} VM 상태 알려줘", f"{VM} VM 정보"


def real_like_spec():
    spec = copy.deepcopy(demo_dryrun.SPEC)
    paths = spec["paths"]
    one = next(p for p in paths if p.endswith("/vm/{vm}"))
    for tail in ("hardware", "hardware/ethernet", "hardware/cpu", "hardware/memory", "hardware/disk", "hardware/boot",
                 "guest/networking", "power", "tools"):
        if f"{one}/{tail}" not in paths:
            item = copy.deepcopy(paths[one])
            item["get"]["operationId"] = "Vm_" + tail.replace("/", "_")
            item["get"]["summary"] = f"Get the {tail.replace('/', ' ')} of the virtual machine"
            paths[f"{one}/{tail}"] = item
    return spec


def talk(*questions):
    """The last answer of one conversation with one service: its own memory here, the ledger's behind the gateway
    (gateway/tests/test_legacy_targets.py asks the 159 pair there)."""
    with mock.patch.object(demo_dryrun, "SPEC", real_like_spec()):
        svc = demo_dryrun.build(2800)

        async def run():
            out = None
            for q in questions:
                out = await svc.query(request=q, name="", limit=15)
            return out
        return asyncio.run(run())


class TestASentenceAboutAnotherKind(unittest.TestCase):
    def test_the_hosts_nics_after_a_vm(self):
        for first in (STATE, PAGE):
            for q in ("물리 NIC 링크 상태 보여줘", "물리 NIC 상태는?", "NIC 에러 카운터 보여줘", "vmnic 상태", "호스트 업링크 상태 보여줘"):
                out = talk(first, q)
                self.assertIsNone(out.get("error"), (first, q))
                self.assertIsNone(out.get("resolved_name"), (first, q))
                self.assertEqual(out["headline"], talk(q)["headline"], (first, q))

    def test_other_sweeps_and_lists_after_a_vm(self):
        for first in (STATE, PAGE):
            for q in ("물리 메모리 용량 보여줘", "호스트 목록 보여줘", "클러스터 상태 보여줘", "데이터스토어 목록 보여줘"):
                out = talk(first, q)
                self.assertIsNone(out.get("error"), (first, q))
                self.assertEqual(out.get("headline"), talk(q).get("headline"), (first, q))


class TestWhatStaysTheVms(unittest.TestCase):
    def test_follow_ups_of_the_vm(self):
        for first in (STATE, PAGE):
            for q in ("이 VM 스냅샷", "이 VM 상태 알려줘", "디스크 목록 보여줘", "NIC 보여줘", "이 VM NIC 상태", "하드웨어 버전은?"):
                out = talk(first, q)
                self.assertIsNone(out.get("error"), (first, q))
                self.assertEqual(out.get("resolved_name"), VM, (first, q))

    def test_a_bare_nic_right_after_the_page_is_the_pages(self):
        for q in ("NIC 상태는?", "NIC 링크 상태", "네트워크 어댑터 상태 보여줘"):
            self.assertEqual(talk(PAGE, q).get("resolved_name"), VM, q)


if __name__ == "__main__":
    unittest.main()
