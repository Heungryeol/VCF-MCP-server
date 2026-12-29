"""A VM whose configuration vCenter did not give is not a VM without snapshots (QA of qa/vm-short-ask, R3-1).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_snapshot_unread_1223
"""
from __future__ import annotations

import asyncio
import unittest
from unittest import mock

from test_name_fill_1176 import demo_dryrun
from test_vm_short_ask import talk

VM = "bvx-testvm01"
NONE = f"{VM}에는 스냅샷이 없습니다."


class TestSnapshotsThatWereNotRead(unittest.TestCase):
    def test_not_read_is_not_none(self):
        def unread(d):
            d.update(hardware_read=False, snapshots=None)
        for chat in ((f"{VM} 스냅샷 있어?",), (f"{VM} 스냅샷 보여줘",), (f"{VM} VM 상태 알려줘", "스냅샷은?")):
            out = talk(*chat, patch=unread)
            self.assertIn("알 수 없습니다", out["headline"], chat)
            self.assertEqual(out["resolved_name"], VM, chat)
        self.assertEqual(talk(f"{VM} 스냅샷 있어?")["headline"], NONE)

    def test_a_read_that_fails_changes_nothing(self):
        async def run():
            svc = demo_dryrun.build(2800)
            with mock.patch.object(svc.vim, "collect_vm_detail", side_effect=RuntimeError("down")):
                return await svc.query(request=f"{VM} 스냅샷 있어?", name="", limit=15)
        self.assertEqual(asyncio.run(run())["headline"], NONE)


if __name__ == "__main__":
    unittest.main()
