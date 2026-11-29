"""#474: a `name` that only names a KIND is no name from the tool's door on.

"보안 그룹 멤버 VM 보여줘" with name="보안 그룹" answered "어느 그룹의 VM인지 이름을 알려 주세요." -- a question back (rule 2)
-- while the same sentence without a name gives the groups table. The kind guard (`is_kind_not_name`) ran inside
`_route()`, after the route was chosen: `query.answer()` read the kind as a group name and kept group_members, and
`_route()` then dropped it and had no group. The same raw `name` chose the Korean no-match reply and the hand-off of
"나머지" in `tools.query()`. The guard now runs first, in both.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_kind_name_at_the_door_474
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                    # noqa: E402
from nsx_mcp.tools import slim_result                # noqa: E402


def _ask(request, name=None):
    kw = {"request": request, "limit": 50}
    if name is not None:
        kw["name"] = name
    return slim_result(asyncio.run(demo_dryrun.build().query(**kw)))


def _shape(out):
    return ((out.get("used") or {}).get("query"), out.get("headline"), out.get("error"), out.get("suggested_reply"))


class TestTheIssueTable(unittest.TestCase):
    """The three rows of #474."""

    def test_the_groups_table_with_or_without_the_kind(self):
        for name in (None, "보안 그룹", "보안그룹"):
            with self.subTest(name=name):
                out = _ask("보안 그룹 멤버 VM 보여줘", name)
                self.assertEqual((out.get("used") or {}).get("query"), "groups")
                self.assertIn("보안 그룹 4개", str(out.get("headline")))
                self.assertNotIn("이름을 알려 주세요", str(out))


class TestAKindAnswersLikeNoName(unittest.TestCase):

    SENTENCES = ("보안 그룹 멤버 VM 보여줘", "그룹 멤버 보여줘", "보안 그룹 상세와 그 그룹을 사용하는 VM 의 갯수",
                 "VPN 세션 상태", "Tier-0 게이트웨이 상태 보여줘", "세그먼트 목록")
    KINDS = ("보안 그룹", "그룹", "Tier-0 게이트웨이", "세그먼트", "NSX", "엣지 노드")

    def test_every_kind_gives_the_no_name_answer(self):
        for sentence in self.SENTENCES:
            plain = _shape(_ask(sentence))
            for kind in self.KINDS:
                with self.subTest(sentence=sentence, kind=kind):
                    self.assertEqual(_shape(_ask(sentence, kind)), plain)

    def test_the_korean_no_match_reply_survives_a_kind(self):
        # with the raw name the no-match came back in English with no suggested_reply
        out = _ask("VPN 세션 상태", "보안 그룹")
        self.assertIn("물어볼 수 있는 것", str(out.get("suggested_reply")))


class TestARealNameIsStillAName(unittest.TestCase):

    def test_a_group_name_still_narrows(self):
        named = _shape(_ask("보안 그룹 멤버 VM 보여줘", "grp-web"))
        self.assertNotEqual(named, _shape(_ask("보안 그룹 멤버 VM 보여줘")))


if __name__ == "__main__":
    unittest.main()
