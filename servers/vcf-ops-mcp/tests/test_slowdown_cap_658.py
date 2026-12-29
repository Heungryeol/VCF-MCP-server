"""느려짐 답이 좁은 상한을 넘던 것(#699 QA 1회차, #658 후속). 상한 1,000(4k 프로파일)에서 "db-01 어제 15시부터 느려졌어" 가
1,174~1,249자, "db-01 어제 15시부터 네트워크 때문에 느려졌어" 는 상한 1,500(16k 프로파일)에서도 1,547자로 나갔다 -- 사다리가
data 를 빼는 데서 끝났고 안내(note)를 줄이는 단은 앞에 붙일 줄이 있을 때만 돌았다.

slowdown.tighten 이 마지막 단들이다: data → 긴 안내 → 칩(뒤에서부터). 그 앞에 shed_rows 가 "평소 범위" 행을 더 줄여 첫 칩을
남긴다. 답 글은 자르지 않는다 -- 그래서 이름이 아주 긴 답은 상한 1,000 에서 칩 없이 나가거나 몇십 자 넘을 수 있다(알려진 한계:
실제 길이 이름 144답 중 초과 70 → 6).

A slowdown answer went over a narrow cap: the ladder ended at dropping `data`. slowdown.tighten is the last rungs --
`data`, the long note, the chips from the end; the text is never cut.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_slowdown_cap_658
"""
from __future__ import annotations

import copy
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import paging, slowchart, slowdown         # noqa: E402
from product_mcp.tools import wire_len                      # noqa: E402
import test_slowdown as S                                   # noqa: E402

H = 3600000
LABS = {"plain": lambda cap: S.lab(cap=cap), "drop": lambda cap: S.lab(extra=S.drop_from(S.ONSET + 72 * H), cap=cap),
        "early": lambda cap: S.lab(onset=S.ONSET - 200 * H, cap=cap)}
SAID = ("db-01 어제 15시부터 느려졌어", "db-01 네트워크 문제로 느려진 거 같아", "db-01 어제 15시부터 네트워크 때문에 느려졌어",
        "db-01 어제 15시부터 디스크 때문에 느려졌어", "db-01 어제 15시부터 CPU 때문에 느려졌어", "db-01 지난주 월요일부터 느려졌어",
        "db-01 지난 3개월 사이 언제부터 느려졌어", "db-01 에 문제가 있는 것 같아", "db-01 왜 느려졌어")



def ordered_subset(small, big):
    """small 의 칩이 big 에 같은 순서로 모두 있다. / Every chip of small is in big, in the same order."""
    it = iter(big)
    return all(any(c == b for b in it) for c in small)


class Named(S.LabClient):
    """db-01 랩의 VM 을 실제 길이 이름으로 부른다. / The lab VM under a real-length name."""
    name = "db-01"

    async def send(self, prepared):
        if prepared.method == "GET":
            self.calls.append((prepared.method, str(prepared.url)))
            names = (prepared.query or {}).get("name") or []
            if any(x and x.lower() in self.name.lower() for x in names):
                return 200, {"resourceList": [{"identifier": "v1", "resourceKey": {
                    "name": self.name, "resourceKindKey": "VirtualMachine", "adapterKindKey": "VMWARE"}}]}, {}
            return 200, {"resourceList": []}, {}
        return await super().send(prepared)


def ask_named(name, cap, said):
    client = Named(S.ONSET, None)
    client.name = name
    svc = S.lab_service(client)
    svc.config.max_response_chars = cap
    paging.clear()
    slowchart.clear()
    return S.run(svc.query(request=said))


def ask(lab, cap, said):
    paging.clear()
    slowchart.clear()
    return S.run(LABS[lab](cap).query(request=said))


class TestTheSlowdownAnswerFitsTheDeployedCaps(unittest.TestCase):

    def test_every_answer_is_within_1500_and_1000(self):
        for cap in (1_500, 1_000):
            for lab in LABS:
                for said in SAID:
                    with self.subTest(cap=cap, lab=lab, said=said):
                        self.assertLessEqual(wire_len(ask(lab, cap, said)), cap)

    def test_the_two_answers_measured_over_the_cap(self):
        out = ask("plain", 1_000, "db-01 어제 15시부터 느려졌어")
        self.assertTrue(out["ok"])
        self.assertLessEqual(wire_len(out), 1_000)
        self.assertIn("| CPU 사용률 |", out["reply"])                 # the table is whole
        self.assertIn("읽지 못함(not read):", out["reply"])            # and so is what could not be read (rule 1)
        out = ask("plain", 1_500, "db-01 어제 15시부터 네트워크 때문에 느려졌어")
        self.assertLessEqual(wire_len(out), 1_500)
        self.assertEqual(out["note"], slowdown.SHORT_NOTE)
        self.assertEqual(len(out["next"]), 5)                         # for this short name the short note is enough at 1,500

    def test_the_text_loses_only_baseline_rows_and_says_so(self):
        # 마지막 단을 끈 답과 견준다: 글은 같거나, "평소 범위" 행이 줄고 "표시 k/n" 이 그렇게 말한다. 달라진 행·못 읽은 것은 남는다.
        # Against the answer with the last rungs off: the text is the same, or has fewer "within baseline" rows and
        # its "shown k/n" line says so. Changed rows and what could not be read stay.
        shed = 0
        for cap in (1_500, 1_000):
            for lab in LABS:
                for said in SAID:
                    with self.subTest(cap=cap, lab=lab, said=said):
                        with mock.patch("product_mcp.slowdown.tighten", lambda out, cap, chips=True: out), \
                                mock.patch("product_mcp.slowdown.shed_rows", lambda *a: None):
                            loose = ask(lab, cap, said)
                        tight = ask(lab, cap, said)
                        self.assertEqual(tight.get("used"), loose.get("used"))
                        self.assertEqual(tight.get("suggested_reply"), loose.get("suggested_reply"))
                        # 칩은 넓은 답 칩의 순서를 지킨 부분집합(#956 O-36 -- 앞부분이 아니어도 된다: 첫 칩이 넘치면 들어가는 뒤의 칩).
                        # The chips are an ordered subset of the loose answer's (#956 O-36): not necessarily its head.
                        self.assertTrue(ordered_subset(tight.get("next") or [], loose.get("next") or []),
                                        (tight.get("next"), loose.get("next")))
                        if tight.get("reply") == loose.get("reply"):
                            continue
                        shed += 1
                        gone = [ln for ln in loose["reply"].split("\n") if ln not in tight["reply"].split("\n")]
                        for line in gone:
                            # a "within baseline" row, the old "shown k/n" line, or -- when no row is left -- the table's own head
                            self.assertTrue(line.startswith("표시(shown)") or (line.startswith("|") and "평소 범위" in line)
                                            or line in ("지표(Metrics):", "변화점(Change points):") or line.startswith(("| 지표(Metric)", "|---")), line)
                        self.assertRegex(tight["reply"], r"표시\(shown\) \d+/\d+")
                        self.assertEqual("읽지 못함(not read)" in tight["reply"], "읽지 못함(not read)" in loose["reply"])
                        self.assertTrue(tight.get("next"))            # a row went so that the first chip stays
        self.assertGreater(shed, 0)

    def test_a_real_length_name_keeps_the_chip_the_text_points_at(self):
        # 5자 이름(db-01)만 보던 시험은 이것을 못 봤다(QA 2회차 A-1·A-2): 17자 이름은 상한 1,000 에서 칩이 모두 빠졌다.
        # The 5-character name hid this: with 17 characters every chip went at cap 1,000.
        for name in ("ks-prod-ora-rac01", "esx08-holodeck-911"):
            for said in ("{n} 어제 15시부터 느려졌어", "{n} 어제 15시부터 디스크 때문에 느려졌어", "{n} 에 문제가 있는 것 같아"):
                with self.subTest(name=name, said=said):
                    out = ask_named(name, 1_000, said.format(n=name))
                    self.assertTrue(out.get("ok"), out)
                    self.assertLessEqual(wire_len(out), 1_000)
                    self.assertTrue(out.get("next"))

    def test_the_line_before_the_text_sheds_no_chip_of_another_route(self):
        # noted() 는 지표 길(tools._kind_noted)도 쓴다 -- 거기서는 data 와 긴 안내까지만 던다(QA 2회차 A-5).
        # noted() is also the metric route's: there only data and the long note go.
        out = {"ok": True, "reply": "가" * 300, "data": {"p": list(range(40))}, "note": "x" * 120, "next": ["a" * 40, "b" * 40]}
        got = slowdown.noted(out, "앞줄입니다.", cap=200)
        self.assertEqual(got["next"], ["a" * 40, "b" * 40])
        self.assertNotIn("data", got)
        self.assertEqual(got["note"], slowdown.SHORT_NOTE)
        self.assertTrue(got["reply"].startswith("앞줄입니다.\n\n"))

    def test_an_answer_that_fitted_is_untouched(self):
        for said in SAID:
            with self.subTest(said=said):
                out = ask("plain", 2_800, said)
                kept = copy.deepcopy(out)
                self.assertEqual(slowdown.tighten(out, 2_800), kept)
                if out.get("ok") and out.get("reply"):
                    self.assertTrue(out.get("next"))


class TestTheLastRungs(unittest.TestCase):

    def answer(self):
        return {"status": "ok", "ok": True, "reply": "가" * 300, "data": {"points": list(range(60))},
                "note": "Print `reply` as is -- " + "x" * 150, "next": ["첫 칩 " + "a" * 30, "둘째 칩 " + "b" * 30, "셋째 칩 " + "c" * 30]}

    def test_data_goes_first_then_the_note_then_the_chips_from_the_end(self):
        full = wire_len(self.answer())
        no_data = self.answer()
        no_data.pop("data")
        short = dict(no_data, note=slowdown.SHORT_NOTE)
        steps = []
        for cap in (full, wire_len(no_data), wire_len(short), wire_len(short) - 1, wire_len(dict(short, next=short["next"][:1])),
                    wire_len(dict(short, next=short["next"][:1])) - 1):
            out = slowdown.tighten(self.answer(), cap)
            steps.append(("data" in out, out["note"] == slowdown.SHORT_NOTE, len(out.get("next") or [])))
            self.assertEqual(out["reply"], "가" * 300)
            self.assertLessEqual(wire_len(out), cap)
        self.assertEqual(steps, [(True, False, 3), (False, False, 3), (False, True, 3), (False, True, 2), (False, True, 1), (False, True, 0)])
        self.assertEqual(slowdown.tighten(self.answer(), wire_len(short) - 1)["next"][0], "첫 칩 " + "a" * 30)   # the first chip stays

    def test_no_empty_chip_list_is_left_and_the_text_is_never_cut(self):
        out = slowdown.tighten(self.answer(), 100)
        self.assertNotIn("next", out)
        self.assertEqual(out["reply"], "가" * 300)

    def test_a_note_already_short_is_not_made_longer(self):
        out = slowdown.tighten({"ok": True, "reply": "가" * 300, "note": "as is"}, 100)
        self.assertEqual(out["note"], "as is")


class TestAChipThatFitsStays956(unittest.TestCase):
    """#956 O-36 (관리자 12-09 "건너뛰기 허용"): 첫 칩이 1자 차이로 넘치면 뒤의 짧은 칩까지 모두 빠졌다(#701 Q701-2).
    #956 O-36: a first chip one character over took the shorter ones after it along."""

    def _out(self, first, second):
        return {"ok": True, "reply": "가" * 200, "next": [first, second]}

    def test_a_later_chip_that_fits_alone_stays(self):
        from product_mcp.tools import wire_len
        out = self._out("긴 칩 " * 20, "짧은 칩")
        cap = wire_len({"ok": True, "reply": "가" * 200, "next": ["짧은 칩"]})
        got = slowdown.tighten(out, cap)
        self.assertEqual(got["next"], ["짧은 칩"])
        self.assertLessEqual(wire_len(got), cap)

    def test_the_first_chip_is_kept_when_it_fits(self):
        from product_mcp.tools import wire_len
        out = self._out("첫 칩", "둘째 칩")
        cap = wire_len({"ok": True, "reply": "가" * 200, "next": ["첫 칩"]})
        self.assertEqual(slowdown.tighten(out, cap)["next"], ["첫 칩"])

    def test_with_no_chip_that_fits_none_is_left_and_no_empty_list(self):
        from product_mcp.tools import wire_len
        out = self._out("긴 칩 " * 20, "또 긴 칩 " * 20)
        cap = wire_len({"ok": True, "reply": "가" * 200})
        got = slowdown.tighten(out, cap)
        self.assertNotIn("next", got)

    def test_the_first_chip_in_order_that_fits_is_the_one_kept(self):
        # 앞 칩일수록 답 글이 가리키는 다음 걸음이다 -- 들어가는 칩이 여럿이면 순서상 첫 것(R991 P3-1: reversed 로 바꿔도 통과했다).
        # Earlier chips are the step the text points at: of several that fit, the first in order (R991 P3-1).
        from product_mcp.tools import wire_len
        out = {"ok": True, "reply": "가" * 200, "next": ["긴 칩 " * 20, "둘째", "셋째"]}
        cap = wire_len({"ok": True, "reply": "가" * 200, "next": ["둘째"]})
        self.assertEqual(slowdown.tighten(out, cap)["next"], ["둘째"])

    def test_chips_off_keeps_them_untouched(self):
        out = self._out("긴 칩 " * 20, "짧은 칩")
        self.assertEqual(slowdown.tighten(out, 10, chips=False)["next"], ["긴 칩 " * 20, "짧은 칩"])


if __name__ == "__main__":
    unittest.main()
