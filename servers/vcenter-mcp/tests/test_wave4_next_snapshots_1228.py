"""스냅샷 목록 뒤 "다음 스냅샷" 이 첫 쪽을 다시 내던 것 (K-70) (wave 4 of 12-28)."""
import asyncio
import unittest
from unittest import mock

import demo_dryrun as D
from test_period_scope_1195 import head
from vcenter_mcp import snapshot_ask


def talk(*turns, limit=5):
    async def go():
        svc = D.build(60000)
        return [await svc.query(request=q, limit=limit) for q in turns]
    return asyncio.run(go())


def table(out):
    return str(out["data"]["table"])


class TestTheNextSnapshots(unittest.TestCase):
    """K-70."""
    def test_the_next_page(self):
        for then in ("다음 스냅샷", "다음 스냅샷 보여줘"):
            for first in ("스냅샷 목록", "30일 넘은 스냅샷"):
                self.assertEqual(table(talk(first, then)[1]), table(talk(first, "나머지")[1]), (first, then))
        self.assertIn("11~15번째", head(talk("스냅샷 목록", "다음 스냅샷", "다음 스냅샷")[2]))

    def test_not_after_another_list(self):
        self.assertNotIn("번째", head(talk("스냅샷 목록", "호스트 목록", "다음 스냅샷")[2]))
        for q in ("다음 스냅샷 언제 만들어?", "다음 스냅샷 만드는 방법", "다음 주 스냅샷", "다음 버전", "next hop"):
            self.assertFalse(snapshot_ask.next_ones(q), q)
    def test_only_under_the_snapshots(self):
        # Under another table that has a next page the sentence is as it was, and not that page.
        for first in ("업링크 보여줘", "vmx-21 인 VM", "GPU 없는 VM"):
            with mock.patch.object(snapshot_ask, "next_ones", return_value=False):
                want = talk(first, "다음 스냅샷")[1]
            self.assertEqual((head(talk(first, "다음 스냅샷")[1])), head(want), first)


if __name__ == "__main__":
    unittest.main()
