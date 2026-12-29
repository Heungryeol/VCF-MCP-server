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



class TestNotNeededIsLeftOutAndAlsoIsAdded(unittest.TestCase):
    """#848 K-76 (R816c-1·2): "말고도" adds the NIC; "필요 없고"·"안 봐도 돼" leave it out -- and a clause that declines is
    not the first of two questions."""

    def head(self, q):
        service = demo_dryrun.build(cap=2800)
        return str(slim_result(asyncio.run(service.query(request=q, limit=20))).get("headline") or "")

    def test_malgodo_adds_so_the_missing_half_is_said(self):
        head = self.head("vmnic 상태 말고도 스토리지 경로도 같이 보여줘")
        self.assertTrue(head.startswith("스토리지 장치"), head)
        self.assertIn("이 답에 없습니다", head)

    def test_not_needed_said_in_other_words_is_left_out(self):
        for q in ("vmnic 정보는 필요 없고 스토리지 경로 상태 보여줘", "vmnic 상태 안 봐도 돼 스토리지 경로 상태만 보여줘",
                  "스토리지 경로 상태 보여줘 vmnic 은 관심 없어"):
            with self.subTest(q=q):
                head = self.head(q)
                self.assertTrue(head.startswith("스토리지 장치"), head)
                self.assertNotIn("이 답에 없습니다", head)

    def test_a_declining_clause_is_not_answered_as_a_question(self):
        for q in ("vmnic 상태 안 봐도 돼, 스토리지 경로 상태만", "스토리지 경로 상태 보여줘, vmnic 은 필요 없어",
                  "vmnic 말고, 스토리지 경로 상태"):
            with self.subTest(q=q):
                head = self.head(q)
                self.assertTrue(head.startswith("스토리지 장치"), head)
                self.assertNotIn("이 답에 없습니다", head)

    def test_the_declined_subject_is_dropped_and_the_other_clause_is_the_question(self):
        # R921-1: left whole, these went to the route that met the declined subject first (the host list, the snapshot
        # table, the powered-off VMs). Each is now answered exactly as its other clause alone.
        for q, alone in (("데이터스토어 여유 보여줘, 호스트는 필요 없어", "데이터스토어 여유 보여줘"),
                         ("호스트 상태는 안 봐도 돼, 데이터스토어 여유만", "데이터스토어 여유만"),
                         ("스냅샷은 관심 없고, 데이터스토어 사용률", "데이터스토어 사용률"),
                         ("꺼진 VM 말고, 데이터스토어 사용률 알려줘", "데이터스토어 사용률 알려줘"),
                         ("호스트 안 보여줘도 돼, 클러스터 목록", "클러스터 목록"),
                         ("스냅샷 목록 보여줘, 호스트는 궁금하지 않아", "스냅샷 목록 보여줘"),
                         # R921-8: "vmnic" is not the VM subject
                         ("vmnic 은 필요 없고, VM 목록", "VM 목록")):
            with self.subTest(q=q):
                self.assertEqual(self.head(q), self.head(alone))

    def test_filters_additions_and_questions_are_not_declines(self):
        # R921-2/3: a filter inside a longer clause, "말고도", a question and a name with no subject are main's -- the
        # sentence is not rewritten, and the two-question split is main's own.
        from vcenter_mcp.tools import declined_rest, split_compound
        for q, halves in (("VM 목록 보여줘 템플릿 제외, 그리고 데이터스토어 여유", 2),
                          ("호스트 상태 말고도, 데이터스토어 여유도 알려줘", 2),
                          ("스냅샷 오래된 VM 목록, 그리고 호스트 중 유지보수 모드 제외", 2),
                          ("VM 스냅샷 목록 보여줘, 호스트 재부팅 필요 없어?", 2),
                          ("데이터스토어 제외된 호스트, 스냅샷 목록", 2),
                          ("ks-mgmt-cl01 제외, 호스트 목록", 0),
                          # R921-5: the same subject on both sides is a filter of that list, kept for main's routes
                          ("꺼진 VM 제외, VM 목록", 0), ("호스트 목록 보여줘, esx11 호스트는 제외", 0),
                          ("esx09 호스트 말고, 호스트 목록", 0), ("rainbow-sr01-ds-01 데이터스토어 말고, 데이터스토어 여유", 0),
                          # both clauses decline: nothing is left to ask, main's (M7)
                          ("호스트는 필요 없고, 스냅샷도 필요 없어", 2),
                          ("[log-place] vmnic 로그는 필요 없고, hostd 로그 위치", None),
                          ("데이터스토어 3개와, 스냅샷 목록", 2)):
            with self.subTest(q=q):
                self.assertEqual(declined_rest(q) if not q.startswith("[") else "", "")
                if halves is not None:
                    self.assertEqual(len(split_compound(q)), halves)

    def test_a_nic_question_keeps_the_note(self):
        # R921-4: "안 봐도 돼?" asks; the answer still says the NIC table is not in it.
        self.assertIn("이 답에 없습니다", self.head("NIC 안 봐도 돼? 스토리지 경로 상태 알려줘"))


if __name__ == "__main__":
    unittest.main()
