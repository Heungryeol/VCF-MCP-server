"""Issue #764 K-60 (#785 QA Q785-1): one sentence for the storage paths and the physical NICs.

  "스토리지 경로랑 vmnic 상태 보여줘" is answered with the storage path table alone (the sweep that decides, #785), and said nothing of
  the half it did not give. The first line now says the vmnic table is not in this answer and how to ask for it.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_storage_paths_and_nic_764
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from unittest import mock                                 # noqa: E402
from vcenter_mcp import suggest, tools                    # noqa: E402
from vcenter_mcp.tools import slim_result                 # noqa: E402
from vcenter_mcp.vim_client import PATH_NO_NIC_NOTE, storage_path_headline   # noqa: E402


class TestTheHalfNotGivenIsSaid(unittest.TestCase):

    def head(self, question):
        service = demo_dryrun.build(cap=2800)
        return str(slim_result(asyncio.run(service.query(request=question, limit=20))).get("headline") or "")

    def test_both_asked_says_the_nic_table_is_not_here(self):
        for q in ("스토리지 경로랑 vmnic 상태 보여줘", "스토리지 경로와 물리 NIC 상태 같이 보여줘"):
            with self.subTest(q):
                head = self.head(q)
                self.assertTrue(head.startswith("스토리지 장치"), head)
                self.assertIn("vmnic(물리 NIC) 상태는 이 답에 없습니다", head)

    def test_either_alone_is_as_before(self):
        self.assertNotIn("이 답에 없습니다", self.head("스토리지 경로 상태 보여줘"))
        self.assertTrue(self.head("vmnic 상태 보여줘").startswith("물리 NIC"))

    def test_the_note_gives_way_to_a_small_cap(self):
        rows = [{"host": "esx01.lab", "device": "naa.1", "datastore": "ds1", "status": "정상"}]
        long_room = len(storage_path_headline(rows, "", "스토리지 경로 보여줘"))
        small = storage_path_headline(rows, "", "스토리지 경로랑 vmnic 상태 보여줘", room=long_room)
        self.assertNotIn(PATH_NO_NIC_NOTE, small)
        self.assertIn(PATH_NO_NIC_NOTE, storage_path_headline(rows, "", "스토리지 경로랑 vmnic 상태 보여줘"))

    def test_a_left_out_nic_is_not_announced(self):
        for q in ("vmnic 제외하고 스토리지 경로 상태 보여줘", "스토리지 경로 상태 vmnic 말고 보여줘",
                  "스토리지 경로 상태 보여줘 without vmnic"):
            with self.subTest(q):
                self.assertNotIn("이 답에 없습니다", self.head(q))


class TestTheNoteNeverCostsTheTable(unittest.TestCase):
    """#816 QA Q816-1: the line is given up whenever it costs rows, the cut note or a follow-up -- at every cap."""

    def answer(self, question, cap, plain):
        service = demo_dryrun.build(cap=cap)
        if plain:
            # The same sweep, the same first line, without the sentence's second half: what the answer is without the note.
            real = tools.storage_path_headline
            with mock.patch.object(tools, "storage_path_headline",
                                   side_effect=lambda rows, name="", request="", room=None: real(rows, name, "스토리지 경로 보여줘", room)):
                return slim_result(asyncio.run(service.query(request=question, limit=20)))
        return slim_result(asyncio.run(service.query(request=question, limit=20)))

    @staticmethod
    def shape(result):
        return (tools.row_count(result.get("data")), bool(result.get("truncated")), len(result.get("next") or []),
                tuple(suggest.columns_of(result.get("data"))))

    def test_the_table_is_what_it_is_without_the_note(self):
        question = "스토리지 경로랑 vmnic 상태 보여줘"
        said = 0
        for cap in (800, 900, 1000, 1200, 1500, 2000, 2800):
            with self.subTest(cap=cap):
                real = self.answer(question, cap, plain=False)
                bare = self.answer(question, cap, plain=True)
                self.assertEqual(self.shape(real), self.shape(bare), (real.get("headline"), bare.get("headline")))
                said += "이 답에 없습니다" in str(real.get("headline"))
        # The note is not always given up: with room it is still said.
        self.assertGreater(said, 0)

    # #816 QA 2: a sampled answer is down to one row, so the line alone can push it over the cap (Q816b-1), and a cut that
    # keeps the same rows can still drop a column (Q816b-2). Said for every sentence QA named, at the caps it named.
    QUESTIONS = ("스토리지 경로랑 vmnic 상태 보여줘", "스토리지 경로 몇 개 죽었고 vmnic 은 어때?", "스토리지 경로 개수랑 vmnic 상태",
                 "스토리지 경로 끊긴 거 몇 개랑 vmnic 상태", "스토리지 경로 몇 개 죽었어? vmnic 도",
                 "스토리지 경로 dead 몇 개고 vmnic 상태는?", "esx11 스토리지 경로랑 vmnic 상태")

    def test_the_note_keeps_the_columns_and_the_cap(self):
        for question in self.QUESTIONS:
            for cap in (900, 1000, 1050, 1100, 1250, 1500):
                with self.subTest(q=question, cap=cap):
                    real = self.answer(question, cap, plain=False)
                    bare = self.answer(question, cap, plain=True)
                    self.assertEqual(self.shape(real), self.shape(bare), (real.get("headline"), bare.get("headline")))
                    if tools.wire_len(bare) <= cap:
                        self.assertLessEqual(tools.wire_len(real), cap)


class TestALeftOutNicWithAWordBetween(unittest.TestCase):

    def test_vmnic_state_left_out_is_not_announced(self):
        service = demo_dryrun.build(cap=2800)
        for q in ("vmnic 상태 말고 스토리지 경로", "vmnic 상태는 빼고 스토리지 경로 상태 보여줘", "물리 NIC 정보 제외하고 스토리지 경로"):
            with self.subTest(q=q):
                head = str(slim_result(asyncio.run(service.query(request=q, limit=20))).get("headline") or "")
                self.assertNotIn("이 답에 없습니다", head)


if __name__ == "__main__":
    unittest.main()
