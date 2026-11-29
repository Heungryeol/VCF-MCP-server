"""A calendar "다음 주" is said not to be read (K-71) and a mistyped ask ending still pages (K-72) -- #764.

    VM 목록 보여줘 -> 다음 달 인증서 만료   main: the certificate table, as if next month were read
                                            now:  the same table under "요청 다음 달 → 미래 시점은 읽지 못함, 지금 상태입니다."
    VM 목록 보여줘 -> 다음 주 보여 줘       main: no_match ("보여 줘" read as a content word)   now: rows 21~40

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_next_future_764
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

import demo_dryrun                                                  # noqa: E402

from vcenter_mcp.tools import slim_result, wire_len, next_into_note, NEXT_HEAD   # noqa: E402
from vcenter_mcp.followup import note_coming_date                   # noqa: E402
from vcenter_mcp import suggest                                     # noqa: E402
from vcenter_mcp.turn_memory import asks_for_rest, coming_date      # noqa: E402

NOTE = "미래 시점은 읽지 못함"

# Ask endings the closed tail list had no room for: the same mistyped "다음 줘" as "다음 주 줘" (R817b-2).
ENDINGS = ("보여 줘", "보여줘요", "보여주실래요", "해줘", "해주세요", "해줄래요", "주실래요", "주시겠어요", "알려 줘", "알려줄래",
           "알려주십시오", "말해줘", "말해 봐", "부탁합니다", "부탁드립니다", "읽어줘", "드려요")
# A content word is not an ending although it starts with the same syllables: these stay a new question.
CONTENT = ("다음 주 해결 방법", "다음 주 알려진 이슈", "다음 주 주문 현황", "다음 주 주소 목록", "다음 주 달라진 점", "다음 주 보여지는 목록",
           "다음 주 알려지지 않은 것", "다음 주 읽어야 할 로그", "다음 주 부탁 사항", "다음 주 설명해줘 패치", "다음 주 패치 일정 알려줘")


class AMistypedAskEndingStillPages(unittest.TestCase):

    def test_endings_outside_the_list_are_still_a_tail(self):
        for cal in ("다음 주", "다음 달", "다음 분기", "다음 주말", "그다음 주", "다음 주는", "다음 달에"):
            for tail in ENDINGS:
                with self.subTest(q=f"{cal} {tail}"):
                    self.assertTrue(asks_for_rest(f"{cal} {tail}"))

    def test_a_word_that_only_starts_like_one_is_content(self):
        for q in CONTENT:
            with self.subTest(q=q):
                self.assertFalse(asks_for_rest(q))

    def test_after_a_vm_list_the_mistyped_ask_is_rows_21_to_40(self):
        for q in ("다음 주 보여 줘", "다음 주 보여줘요", "다음 달 해줘", "다음 주 부탁합니다"):
            with self.subTest(q=q):
                svc = demo_dryrun.build(cap=2800)
                asyncio.run(svc.query(request="VM 목록 보여줘", limit=20))
                out = slim_result(asyncio.run(svc.query(request=q)))
                self.assertIn("21~40", str(out.get("headline") or out.get("reply") or ""))


class AComingDateIsSaidNotToBeRead(unittest.TestCase):

    def test_the_calendar_word_of_a_question_about_a_time_ahead(self):
        self.assertEqual(coming_date("다음 주 패치 일정"), "다음 주")
        self.assertEqual(coming_date("다음 달에 만료되는 인증서"), "다음 달")
        self.assertEqual(coming_date("그 다음 분기 용량 계획"), "다음 분기")
        self.assertEqual(coming_date("다음 주말 점검 일정"), "다음 주말")

    def test_what_pages_or_names_no_time_has_none(self):
        for q in ("다음 주", "다음 주 보여 줘", "다음 20개 보여줘", "다음 주소 목록", "다음 단계 보여줘", "next week patch schedule",
                  "인증서 만료", "", "다음 20개, 다음 주 일정은 나중에"):
            with self.subTest(q=q):
                self.assertEqual(coming_date(q), "")

    def _ask(self, q, after_list=True):
        svc = demo_dryrun.build(cap=2800)
        if after_list:
            asyncio.run(svc.query(request="VM 목록 보여줘", limit=20))
        return slim_result(asyncio.run(svc.query(request=q)))

    def test_a_table_answer_to_a_calendar_question_says_it_is_now(self):
        for q in ("다음 달 인증서 만료", "다음 주 호스트 목록"):
            for after_list in (True, False):
                with self.subTest(q=q, after_list=after_list):
                    out = self._ask(q, after_list)
                    text = str(out.get("reply") or out.get("headline") or "")
                    self.assertTrue(text.startswith("요청 다음 "), text[:80])
                    self.assertIn(NOTE, text.splitlines()[0])

    def test_the_same_question_without_a_calendar_word_has_no_note(self):
        for q in ("인증서 만료", "호스트 목록", "다음 주소 목록"):
            with self.subTest(q=q):
                out = self._ask(q)
                self.assertNotIn(NOTE, str(out.get("reply") or "") + str(out.get("headline") or ""))

    def test_an_answer_that_is_an_error_gets_no_note(self):
        out = self._ask("다음 분기 용량 계획")
        self.assertTrue(out.get("error"))
        self.assertNotIn(NOTE, str(out))

    def test_the_note_is_said_once(self):
        out = self._ask("다음 달 인증서 만료")
        self.assertEqual(str(out.get("reply")).count(NOTE), 1)



class TheLineCostsTheAnswerNothing(unittest.TestCase):
    """#823 QA F1-F3: the line went on before the suggestion passes, pushed answers over the cap at 600/800 and took
    '나머지 보여줘' and other chips at 800-1500."""

    QUESTIONS = ("VM 목록 보여줘", "데이터스토어 목록 보여줘", "호스트 목록", "vCenter 와 ESXi 호스트 버전 빌드 보여줘",
                 "스냅샷 있는 VM 목록", "esx09 사양")

    @staticmethod
    def _answer(cap, q):
        return slim_result(asyncio.run(demo_dryrun.build(cap=cap).query(request=q)))

    def test_at_every_cap_the_table_chips_and_size_are_those_of_the_same_question_without_the_calendar(self):
        for cap in (600, 800, 1000, 1500, 2800):
            for q in self.QUESTIONS:
                with self.subTest(cap=cap, q=q):
                    # The baseline is the same calendar question with the line switched off: the chips depend on
                    # the question's words, so the question without "다음 주" is not the same answer.
                    with mock.patch("vcenter_mcp.tools.note_coming_date", lambda result, request: None):
                        plain = self._answer(cap, "다음 주 " + q)
                    noted = self._answer(cap, "다음 주 " + q)
                    self.assertLessEqual(wire_len(noted), max(cap, wire_len(plain)))
                    if NOTE in str(noted):
                        self.assertLessEqual(wire_len(noted), cap)
                    self.assertEqual(noted.get("next"), plain.get("next"))
                    self.assertEqual(suggest.columns_of(noted.get("data")), suggest.columns_of(plain.get("data")))
                    self.assertEqual(bool(noted.get("truncated")), bool(plain.get("truncated")))

    def test_where_it_fits_the_line_is_the_first_sentence(self):
        out = self._answer(2800, "다음 주 VM 목록 보여줘")
        self.assertTrue(str(out.get("headline") or "").startswith("요청 다음 주 → "), out.get("headline"))

    def test_a_word_that_only_begins_like_an_ending_is_not_one(self):
        # A prefix match of _ASK_ENDING took these as tails (mutation M1 survived the first tests).
        for q in ("다음 주 보여지는?", "다음 달 알려진", "다음 주 해달라는"):
            with self.subTest(q=q):
                self.assertFalse(asks_for_rest(q))

    def test_a_document_answer_gets_no_line(self):
        result = {"ok": True, "source": "kb", "headline": "KB 318191 · vCLS", "data": [{"a": 1}]}
        note_coming_date(result, "다음 주 vCLS 재배포 방법")
        self.assertNotIn(NOTE, str(result))

class TheLeanFinishKeepsItsChipLines(unittest.TestCase):
    """#826 review R826-1: the lean server finishes once more (starter, then the chip lines in `note` the model copies);
    the line took that room at 800-2000 though `next` was kept."""

    CASES = ((1500, "VM 목록 보여줘"), (1000, "호스트 목록"), (800, "네트워크 목록 보여줘"), (2000, "호스트 VMkernel 목록 보여줘"),
             (1500, "list virtual machines"), (1200, "데이터스토어 목록 보여줘"), (2800, "VM 목록 보여줘"))

    @staticmethod
    def _lean(cap, q):
        svc = demo_dryrun.build(cap=cap)
        out = slim_result(asyncio.run(svc.query(request=q, limit=15)))
        suggest.starter(out, q, cap, wire_len, svc.config.starter_chips)
        return next_into_note(out, cap, svc.config.next_in_note)

    def test_the_note_keeps_the_chip_lines_of_the_answer_without_the_line(self):
        for cap, q in self.CASES:
            for cal in ("다음 주 ", "다음 달 "):
                with self.subTest(cap=cap, q=cal + q):
                    with mock.patch("vcenter_mcp.tools.note_coming_date", lambda result, request: None):
                        plain = self._lean(cap, cal + q)
                    noted = self._lean(cap, cal + q)
                    self.assertEqual(NEXT_HEAD in str(plain.get("note") or ""), NEXT_HEAD in str(noted.get("note") or ""))
                    self.assertEqual(noted.get("next"), plain.get("next"))
                    self.assertLessEqual(wire_len(noted), cap)


class TheLineIsMeasuredHowTheServerAnswers(unittest.TestCase):
    """#826 review round 2: P3-1 (a table with no follow-ups gets starter chips; the line must not cost one) and P3-2
    (the full server returns the answer unslimmed, so there the unslimmed answer must fit)."""

    @staticmethod
    def _svc(cap, lean):
        svc = demo_dryrun.build(cap=cap)
        svc.config.lean_tools = lean
        return svc

    def test_a_table_without_follow_ups_keeps_its_starter_chips(self):
        q = "다음 주 라이선스 사용 현황 보여줘"
        for cap in (800, 1000, 1500):
            with self.subTest(cap=cap):
                svc = self._svc(cap, True)
                # Sized so that the line costs one of the three starter chips (measured: filler cap - 210).
                plain = {"ok": True, "headline": "라이선스 사용 현황", "data": [{"name": "vcf", "note": "x" * (cap - 210)}]}
                noted = copy.deepcopy(plain)
                note_coming_date(noted, q)

                def chips(answer):
                    out = slim_result(copy.deepcopy(answer))
                    suggest.starter(out, q, cap, wire_len, True)
                    return len(out.get("next") or [])
                self.assertLess(chips(noted), chips(plain))        # the case this test is about
                self.assertFalse(svc._line_is_free(plain, noted, q, cap))

    def test_the_full_server_never_goes_over_for_the_line(self):
        for cap, q in ((800, "list virtual machines"), (1500, "powered off virtual machines"),
                       (2000, "하드웨어 버전이 오래된 VM 찾아줘"), (600, "호스트 목록"), (1200, "데이터스토어 목록 보여줘")):
            with self.subTest(cap=cap, q=q):
                svc = self._svc(cap, False)
                with mock.patch("vcenter_mcp.tools.note_coming_date", lambda result, request: None):
                    plain = asyncio.run(self._svc(cap, False).query(request="다음 주 " + q))
                noted = asyncio.run(svc.query(request="다음 주 " + q))
                size = lambda r: wire_len({k: v for k, v in r.items() if not str(k).startswith("_")})
                if NOTE in str(noted):
                    self.assertLessEqual(size(noted), cap)
                else:
                    self.assertEqual(size(noted), size(plain))


if __name__ == "__main__":
    unittest.main()
