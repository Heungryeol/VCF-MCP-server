"""#204 item 2: "<failure> 조치 알려줘" asks what to DO -- the manual's, not a table of this environment.

    VMware Tools 업그레이드 실패 조치 알려줘       -> "VM 188대 중 32대" (a table)
    스냅샷 통합 실패 조치 알려줘                   -> the 18 VMs that have snapshots
    세그먼트 삭제 실패 조치 알려줘                 -> the 19 segments
    방화벽 규칙 적용 실패 조치 알려줘              -> "어느 정책의 규칙인지 이름을 알려 주세요" (twice)
    폴트 도메인 설정 오류 해결 알려줘              -> the fault-domain verdict table

wants_kb() already reads all five as a document (rung 12: 실패, 오류, 업그레이드). A live route matched anyway,
and sweep_beats_kb() -- 알려줘 is a rows word and `_ASKS_HOW` had no word for 조치 or 해결 -- let it take the
sentence back. The boundary was one word wide: "스냅샷 통합이 실패하는 원인 알려줘" (원인 is in `_ASKS_HOW`) was the
document, "스냅샷 통합 실패 조치 알려줘" the table. Someone who asks what to do about a failed Tools upgrade and gets
the inventory of 32 VMs takes the inventory for the answer and never opens the manual.

The fix adds 조치, 해결, 트러블 and 워크어라운드 to `_ASKS_HOW`, with 조치/해결 NOT taken when what follows makes them
a status or a record of this environment (필요, 대상, 완료, 이력, 현황 ...). Two of the candidate words are
deliberately absent and pinned below:

  * 대응   "취약점 대응을 위한 최신 버전 업그레이드 검토" is the customer's own sentence for a table (#185):
           adding 대응 sends both originals to the manual. Issue #204 listed it; measured, it cannot go in.
  * 대처 / 처리  not asked for, and 처리 is the environment's own word ("처리 중인 작업").

Classes:
  * ActionAsks    the sentences that stop being taken by a live route
  * StatusOfRows  the neighbours that share the word and keep the rows
  * Originals     the #185 originals, and a test that 대응 would flip them
  * LeftOpen      two #204 sentences this does not move (wants_kb() is False for them; each is another word)

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kb_action_ask
"""
from __future__ import annotations

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import kb, vim_client   # noqa: E402
from vcenter_mcp.kb import sweep_beats_kb, wants_kb   # noqa: E402

# admin's five (#204 item 2, measured on dev/1103) and their siblings.
ACTION_ASKS = (
    "VMware Tools 업그레이드 실패 조치 알려줘",
    "스냅샷 통합 실패 조치 알려줘",
    "세그먼트 삭제 실패 조치 알려줘",
    "방화벽 규칙 적용 실패 조치 알려줘",
    "폴트 도메인 설정 오류 해결 알려줘",
    "Tools 업그레이드 실패 해결 알려줘",
    "vSAN 디스크 오류 트러블슈팅 알려줘",
)
# 조치 / 해결 as a status or a record: rows of this environment, whatever else is in the sentence.
STATUS_OF_ROWS = (
    "조치 필요한 알람 보여줘",
    "조치가 필요한 호스트 알려줘",
    "조치 대상 VM 목록",
    "해결되지 않은 알람 보여줘",
    "미해결 알람 목록",
    "해결 안 된 알람 알려줘",
    "해결된 알람 몇 개야",
    "해결 완료된 알람 보여줘",
    "조치 완료된 알람 알려줘",
    "미조치 알람 목록",
    "해결이 필요한 알람 알려줘",
    "조치 이력 보여줘",
    "해결 현황 알려줘",
    "esx11 연결 끊김 알림 조치 이력 보여줘",
    "이번 주 인프라 전체 이슈와 조치 현황을 요약해줘",
    # The rows sentences next door, which never had the word.
    "스냅샷 통합 실패한 VM 있어?",
    "VMware Tools 설치 안 된 VM 알려줘",
)
# The customer's own sentences (#185): 대응 in them asks for a table.
ORIGINALS = (
    "게스트 VM 내 VMware Tools 취약점 대응을 위한 최신 버전 업그레이드 필요성",
    "ESXi 및 vCenter의 보안 취약점(VMSA) 대응을 위한 최신 버전 업그레이드 검토",
    "VMware Tools 취약점 대응 대상 VM 알려줘",
)
# Not moved: wants_kb() is False for both (the ladder has no word for them) and no live route matches them, so
# they were and are answered the same way. Each is another word for admin to decide.
LEFT_OPEN = (
    "인증서 만료 워크어라운드 알려줘",
    "ESXi 접속 불가 조치 보여줘",
)


class ActionAsks(unittest.TestCase):

    def test_a_live_route_no_longer_takes_back_what_to_do_about_a_failure(self):
        for q in ACTION_ASKS:
            with self.subTest(q):
                self.assertTrue(wants_kb(q), "the ladder already reads it as a document")
                self.assertFalse(sweep_beats_kb(q), "a live sweep must not win over the document")

    def test_three_of_them_do_match_a_live_route_which_is_why_it_mattered(self):
        # tools.py: live_sweep = fleet is not None and sweep_beats_kb(request). The route still matches, so
        # sweep_beats_kb is the only thing between the sentence and the table.
        for q in ("VMware Tools 업그레이드 실패 조치 알려줘", "스냅샷 통합 실패 조치 알려줘",
                  "폴트 도메인 설정 오류 해결 알려줘"):
            with self.subTest(q):
                self.assertIsNotNone(vim_client.match_fleet_query(q))
                self.assertFalse(sweep_beats_kb(q))

    def test_the_sentence_one_word_away_was_already_the_document(self):
        self.assertFalse(sweep_beats_kb("스냅샷 통합이 실패하는 원인 알려줘"))


class StatusOfRows(unittest.TestCase):

    def test_a_status_or_record_of_this_environment_keeps_its_rows(self):
        for q in STATUS_OF_ROWS:
            with self.subTest(q):
                self.assertTrue(sweep_beats_kb(q))

    def test_the_word_on_its_own_would_have_flipped_two_of_them(self):
        # The first cut was a bare 조치|해결: it moved "조치 이력 보여줘" and "조치 현황을 요약해줘" (3,708 sentences
        # of the repo's fixtures, 2 changed). This is the proof that the lookahead is doing work.
        bare = re.compile(kb._ASKS_HOW.pattern + r"|조치|해결", re.I)
        moved = [q for q in STATUS_OF_ROWS if kb._ASKS_ROWS.search(q) and bare.search(q)]
        self.assertIn("esx11 연결 끊김 알림 조치 이력 보여줘", moved)
        self.assertIn("이번 주 인프라 전체 이슈와 조치 현황을 요약해줘", moved)


class Originals(unittest.TestCase):

    def test_the_customer_originals_stay_a_table(self):
        for q in ORIGINALS:
            with self.subTest(q):
                self.assertTrue(sweep_beats_kb(q))

    def test_adding_the_word_the_issue_listed_would_send_them_to_the_manual(self):
        with_daeung = re.compile(kb._ASKS_HOW.pattern + r"|대응", re.I)
        for q in ORIGINALS:
            with self.subTest(q):
                self.assertTrue(with_daeung.search(q))


class LeftOpen(unittest.TestCase):

    def test_these_are_not_moved(self):
        for q in LEFT_OPEN:
            with self.subTest(q):
                self.assertFalse(wants_kb(q))
                self.assertIsNone(vim_client.match_fleet_query(q))


if __name__ == "__main__":
    unittest.main()
