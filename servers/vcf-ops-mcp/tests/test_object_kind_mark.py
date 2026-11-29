"""게이트웨이의 객체 종류 표식 호출(#659 G-04, 관리자 결정 11-19).

"호스트 ks-host-07 이 왜 빨간색이야?" 처럼 esx<숫자> 꼴이 아닌 호스트 이름의 색 질문을 게이트웨이가 이름 꼴로 가리지 않고
Operations 의 객체와 비교해 호스트인지 확인한다 -- 그 확인이 이 표식 호출이다. 사용자 문장으로는 닿지 않고, 버려질 수 있는
답이라 이어보기 기억을 바꾸지 않는다(CLAUDE.md 규칙 1 의 표식 호출 예외).
The gateway's object-kind marked call: whether a colour sentence's name is a host is asked of Operations' objects, not
read off the name's shape. Unreachable from a user's sentence, and it leaves the paging memory alone.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import paging, tools                       # noqa: E402
import test_alert_scope_447 as A                            # noqa: E402

RESOURCES = A.RESOURCES + [
    {"identifier": "k7", "resourceKey": {"name": "ks-host-07", "resourceKindKey": "HostSystem"}},
    {"identifier": "s1", "resourceKey": {"name": "site-a-gw", "resourceKindKey": "VirtualMachine"}},
]


class Lab(A.LabClient):
    def __init__(self, fail=False):
        super().__init__()
        self.fail, self.gets = fail, 0

    async def send(self, prepared):
        if prepared.method == "GET":
            self.gets += 1
            if self.fail:
                return 503, {"message": "unavailable"}, {}
            return 200, {"resourceList": RESOURCES}, {}
        return await super().send(prepared)


def ask(client, request):
    return asyncio.run(A._svc(client).query(request=request))


class TestTheObjectKindMark(unittest.TestCase):
    def test_a_host_named_any_way_is_a_host(self):
        for name, kinds in (("ks-host-07", ["HostSystem"]), ("esx08", ["HostSystem"]), ("site-a-gw", ["VirtualMachine"]),
                            ("esx08-datastore-bay1", ["Datastore"]), ("no-such-thing", [])):
            with self.subTest(name=name):
                out = ask(Lab(), f"{tools.KIND_MARK} {name}")
                self.assertTrue(out["ok"], out)
                self.assertEqual(out["kinds"], kinds)

    def test_an_object_that_no_longer_exists_is_not_counted(self):
        # Review R748-4: NOT_EXISTING could be dropped with every test green.
        gone = RESOURCES + [{"identifier": "g7", "resourceKey": {"name": "ks-host-07", "resourceKindKey": "VirtualMachine"},
                             "resourceStatusStates": [{"resourceState": "NOT_EXISTING"}]}]
        with mock.patch.object(sys.modules[__name__], "RESOURCES", gone):
            out = ask(Lab(), f"{tools.KIND_MARK} ks-host-07")
        self.assertEqual(out["kinds"], ["HostSystem"])

    def test_a_part_of_a_name_is_not_that_object(self):
        # name_fits: "esx1" is not esx10 -- a substring would make another object's kind the answer.
        self.assertEqual(ask(Lab(), f"{tools.KIND_MARK} esx1")["kinds"], [])

    def test_a_failed_read_is_a_failure_not_no_object(self):
        out = ask(Lab(fail=True), f"{tools.KIND_MARK} ks-host-07")
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"], "read_failed")

    def test_the_marked_call_leaves_the_list_being_continued(self):
        paging.clear()
        paging.remember("VM 목록", [{"이름": f"vm{i}"} for i in range(30)], 10, True)
        before = dict(paging._LAST)
        ask(Lab(), f"{tools.KIND_MARK} ks-host-07")
        self.assertEqual(paging._LAST, before)
        paging.clear()

    def test_a_users_sentence_never_reaches_it(self):
        out = ask(Lab(), "ks-host-07 종류 알려줘")
        self.assertNotIn("kinds", out)


if __name__ == "__main__":
    unittest.main()
