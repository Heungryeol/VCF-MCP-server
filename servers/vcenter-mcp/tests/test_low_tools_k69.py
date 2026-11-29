"""#830 K-69 (#808 R808b-3·R808c-1~3): "Tools 레벨 낮은 VM"·"Tools 업데이트 안 된 VM" listed the first page of every VM.

Only the whole sentence -- Tools + 버전/레벨/Level/수준 + 낮은, or Tools + 업데이트 안 된/되지 않은/필요한, then VM (+ 보여줘·목록 보여줘·있어?; a bare 목록 is main's) --
is the upgrade-needed subset, the same answer as "Tools 오래된 VM". #808 read the words anywhere and took a negation backwards,
another thing's version as the Tools version and a sort request as a filter; those sentences are main's here.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_low_tools_k69
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from test_sweep_1102 import ask, table_rows as _rows          # noqa: E402
from vcenter_mcp import tools as T, vim_client as V       # noqa: E402

TAKEN = ("Tools 레벨 낮은 VM", "Tools 수준 낮은 VM 보여줘", "VMware Tools 버전 낮은 VM", "Tools Level 낮은 VM 있어?",
         "tools 레벨이 낮은 vm", "Tools 의 버전이 낮은 가상머신", "Tools 업데이트 안 된 VM", "Tools 업데이트 안된 VM 목록 보여줘",
         "Tools 가 업데이트 되지 않은 VM", "VMware Tools 업데이트 필요한 VM", "Tools 레벨 낮은 VM들 알려줘", "Tools 레벨 낮은 VM?")
MAINS = ("Tools 레벨 낮은 VM 말고 최신인 VM", "VM 버전 낮은 VM 의 Tools 상태", "Tools 레벨 낮은 순으로 VM 보여줘",
         "Tools 레벨 낮은 VM 몇 대야?", "esx08 Tools 레벨 낮은 VM", "Tools 레벨 높은 VM", "Tools 레벨 낮은 VM 업데이트 방법",
         "Tools 업데이트 하는 방법", "Tools 업데이트 안 된 VM 이유", "하드웨어 버전 낮은 VM", "Tools 레벨 안 낮은 VM",
         "Tools 업데이트 안 된 VM 말고 미설치 VM", "VMware Tools 상태 보여줘")


def table_rows(out):
    # A count answer (the Tools state breakdown) carries its table at the top level and `data` is a list.
    if isinstance(out.get("data"), dict):
        return _rows(out)
    return [ln for ln in str(out.get("table", "")).split("\n") if ln.startswith("| ")]


class TheSentencesAreTheUpgradeNeededVms(unittest.TestCase):

    # A fresh service per sentence: the turn memory of one question must not shape the next one's answer.
    def test_each_form_is_the_upgrade_needed_table(self):
        want = table_rows(ask(demo_dryrun.build(cap=2800), "Tools 업그레이드 필요한 VM"))
        for q in TAKEN:
            with self.subTest(q=q):
                out = ask(demo_dryrun.build(cap=2800), q)
                self.assertEqual(out["query"], "vm_tools")
                got = table_rows(out)
                # A shorter headline leaves room for one more row; the rows shown are the same subset in the same order.
                n = min(len(got), len(want))
                self.assertGreaterEqual(n, 8)
                self.assertEqual(got[:n], want[:n])
                self.assertIn("중 32대 해당 — 업그레이드 필요 32", out["headline"])

    def test_every_other_sentence_is_mains(self):
        for q in MAINS:
            with self.subTest(q=q):
                got = ask(demo_dryrun.build(cap=2800), q)
                real_v, real_t = V.low_tools_sentence, T.low_tools_sentence
                V.low_tools_sentence = T.low_tools_sentence = lambda request: False
                try:
                    want = ask(demo_dryrun.build(cap=2800), q)
                finally:
                    V.low_tools_sentence, T.low_tools_sentence = real_v, real_t
                self.assertEqual((got.get("query"), got.get("headline"), table_rows(got)),
                                 (want.get("query"), want.get("headline"), table_rows(want)))

    def test_the_sentence_is_read_whole(self):
        for q in TAKEN:
            self.assertTrue(V.low_tools_sentence(q), q)
        for q in MAINS:
            self.assertFalse(V.low_tools_sentence(q), q)


if __name__ == "__main__":
    unittest.main()
