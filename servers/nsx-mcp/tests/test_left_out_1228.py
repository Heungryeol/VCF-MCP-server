"""What a list question leaves out (12-28 sweep of 180 sentences over the fake manager).

"seg-web 빼고 세그먼트 목록" answered with seg-web alone, "t1-prod 에 연결 안 된 세그먼트" with the segments on it, "VLAN 세그먼트 빼고" with the VLAN
ones; "VLAN 200 세그먼트 있어?" with VLAN 100's, "10.1.0.5 는 어느 세그먼트야?" and "게이트웨이에 연결 안 된 세그먼트" with the whole list.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_left_out_1228
"""
import asyncio
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun as D                                   # noqa: E402
from nsx_mcp import leftout                               # noqa: E402
from nsx_mcp.query import _EDGE_SPEC                      # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402

SEGMENTS = [s["display_name"] for s in D.SEGMENTS]
PROD = [s["display_name"] for s in D.SEGMENTS if s.get("connectivity_path", "").endswith("t1-prod")]


def ask(q, **kw):
    svc = D.build(9000)
    return slim_result(asyncio.run(svc.query(request=q, limit=50, **kw)))


def names(out, column="name"):
    table = (out.get("data") or {}).get("table", "") if isinstance(out.get("data"), dict) else ""
    lines = [[c.strip() for c in line.strip("|").split("|")] for line in table.split("\n") if line.startswith("|")]
    if not lines:
        return []
    at = lines[0].index(column)
    return [r[at] for r in lines[2:]]


def less(all_of, *gone):
    return [n for n in all_of if n not in gone]


class TestANameLeftOut(unittest.TestCase):
    def test_segments(self):
        for q in ("seg-web 빼고 세그먼트 목록", "seg-web 세그먼트만 빼고 다 보여줘", "seg-web 말고 다른 세그먼트 보여줘", "seg-web 을 제외한 세그먼트 목록",
                  "seg-web 외의 세그먼트", "seg-web 빼고 나머지 세그먼트 보여줘", "list segments except seg-web", "show all segments excluding seg-web"):
            out = ask(q)
            self.assertCountEqual(names(out), less(SEGMENTS, "seg-web"), q)
            self.assertIn("seg-web 은(는) 뺐습니다", out["headline"], q)
        self.assertCountEqual(names(ask("seg-web, seg-app 빼고 세그먼트 목록")), less(SEGMENTS, "seg-web", "seg-app"))
        self.assertCountEqual(names(ask("seg-vlan100 빼고 세그먼트 목록")), less(SEGMENTS, "seg-vlan100"))
        self.assertCountEqual(names(ask("seg-web 빼고 세그먼트 목록", name="seg-web")), less(SEGMENTS, "seg-web"))

    def test_the_other_lists(self):
        for q, want in (("t1-dev 빼고 T1 목록", ["t1-prod", "t1-lab"]), ("t0-mgmt 빼고 게이트웨이 목록", ["t1-prod", "t1-dev", "t1-lab"]),
                        ("edge-01 빼고 엣지 노드 상태", ["edge-02"]), ("esx10 빼고 호스트 노드 상태", ["esx09.rainbow.lab", "esx11.rainbow.lab", "esx12.rainbow.lab"]),
                        ("g-web 빼고 그룹 목록", less([g["display_name"] for g in D.GROUPS], "g-web")),
                        ("app-3tier 정책 빼고 방화벽 정책", less([p["display_name"] for p in D.POLICIES], "app-3tier"))):
            self.assertCountEqual(names(ask(q)), want, q)
        self.assertIn("edge-01 은(는) 뺐습니다", ask("edge-01 빼고 엣지 노드 CPU")["headline"])
        self.assertIn("어느 정책의 규칙인지", ask("app-3tier 빼고 방화벽 규칙")["headline"])       # its own rules were shown

    def test_a_page_is_no_object(self):
        for q in ("p.529 말고 나머지 보여줘", "440685 말고 나머지 보여줘", "KB 440685 말고 나머지만 보여줘"):
            self.assertIsNone(leftout.read(q), q)

    def test_a_policy_named_for_its_tier(self):
        # Every default gateway policy has tier0 or tier1 in its name: the gateways were listed (QA 12-28).
        for q in ("Policy_Default_Infra-tier1-t1-avi 빼고 게이트웨이 방화벽 정책 보여줘", "Policy_Default_Infra-tier0-t0 제외한 게이트웨이 방화벽 정책 목록"):
            self.assertEqual(ask(q)["used"]["query"], "gateway_policies", q)

    def test_a_name_that_is_none_is_said(self):
        out = ask("esx1 빼고 트랜스포트 노드 상태")                                                # took esx10, esx11 and esx12 for it
        self.assertEqual(len(names(out)), len(D.NODES))
        self.assertIn("'esx1' 이름의 트랜스포트 노드(은)는 없어 빼지 않았습니다", out["headline"])

    def test_a_gateway(self):
        for q in ("t1-prod 에 연결 안 된 세그먼트", "t1-prod 에 연결되지 않은 세그먼트 보여줘", "t1-prod 빼고 세그먼트 목록", "t1-prod 에 안 붙은 세그먼트"):
            out = ask(q)
            self.assertCountEqual(names(out), less(SEGMENTS, *PROD), q)
            self.assertIn("t1-prod 에 연결된 것은 뺐습니다", out["headline"], q)
        self.assertCountEqual(names(ask("t1-prod 에 연결된 세그먼트")), PROD)

    def test_other_sentences_are_not_read_here(self):
        for q in ("seg-web 외에도 세그먼트 있어?", "seg-web 말고도 세그먼트 있어?", "seg-web 제외하지 말고 세그먼트 목록", "seg-web 빼는 방법", "seg-web 세그먼트",
                  "seg-web 빼고 삭제하면 어떻게 돼?", "seg-web 빼고 제일 큰 세그먼트", "web-01 빼고 g-web 그룹 멤버", "critical 빼고 알람", "vs-3 말고 LB 세션",
                  "seg-web 빼고 seg-app 빼고 목록", "VLAN 세그먼트 빼고", ""):
            self.assertIsNone(leftout.read(q), q)

    def test_a_failed_read_stays_the_failure(self):
        real = D.FakeNsx.send

        async def send(this, prepared):
            return (403, {"error_message": "Forbidden"}, {}) if prepared.url.split("?")[0].endswith("/infra/segments") else await real(this, prepared)
        with mock.patch.object(D.FakeNsx, "send", send):
            for q in ("seg-web 빼고 세그먼트 목록", "10.1.0.5 는 어느 세그먼트야?", "게이트웨이에 연결 안 된 세그먼트"):
                out = ask(q)
                self.assertTrue(out.get("error"), q)
                self.assertNotIn("뺐습니다", str(out))


class TestTheConditions(unittest.TestCase):
    def test_vlan_and_overlay(self):
        overlay = less(SEGMENTS, "seg-vlan100")
        for q in ("VLAN 세그먼트 빼고 세그먼트 목록", "VLAN 세그먼트 말고 오버레이 세그먼트", "VLAN 이 아닌 세그먼트", "segments except vlan", "non-vlan segments"):
            self.assertCountEqual(names(ask(q)), overlay, q)
        for q in ("오버레이 빼고 세그먼트", "overlay 말고 VLAN 세그먼트", "VLAN 세그먼트 목록", "VLAN 100 세그먼트", "VLAN 세그먼트 3개만"):
            self.assertEqual(names(ask(q)), ["seg-vlan100"], q)
        for q in ("VLAN 200 세그먼트 있어?", "VLAN 100 빼고 VLAN 세그먼트"):
            self.assertIn("조건에 맞는 세그먼트 0개", ask(q)["headline"], q)

    def test_more_than_one_vlan_is_every_vlan_segment(self):
        more = [dict(D.SEGMENTS[-1], id=f"v{n}", display_name=f"v{n}", vlan_ids=[str(n)], path=f"/infra/segments/v{n}") for n in (200, 300)]
        with mock.patch.object(D, "SEGMENTS", D.SEGMENTS + more):
            for q in ("VLAN 100, 200 세그먼트", "VLAN 100 이랑 200 세그먼트", "VLAN 100 이상 세그먼트", "VLAN 100~200 세그먼트", "VLAN 100 부터 200 세그먼트", "VLAN 100, VLAN 200 세그먼트",
                      "VLAN 100, 200 세그먼트 빼고 VLAN 세그먼트", "VLAN 100번대 세그먼트", "VLAN 세그먼트"):
                self.assertCountEqual(names(ask(q)), ["seg-vlan100", "v200", "v300"], q)
            self.assertEqual(names(ask("VLAN 200 세그먼트 3개만")), ["v200"])
            self.assertCountEqual(names(ask("VLAN 200 빼고 VLAN 세그먼트")), ["seg-vlan100", "v300"])

    def test_vlan_ranges(self):
        for ids, vlan, want in (("100", 100, True), ("100", 10, False), ("0-4094", 200, True), ("10, 200-210", 205, True), ("10, 200-210", 11, False), ("", 1, False)):
            self.assertEqual(leftout.has_vlan({"vlan": ids}, vlan), want)

    def test_no_gateway(self):
        for q in ("게이트웨이에 연결 안 된 세그먼트", "segments not connected to a gateway"):
            self.assertEqual(names(ask(q)), ["seg-vlan100"], q)
        self.assertIn("조건에 맞는 세그먼트 0개", ask("오버레이 세그먼트 중 게이트웨이에 연결 안 된 세그먼트")["headline"])
        self.assertEqual(len(names(ask("세그먼트 목록 보여줘"))), len(SEGMENTS))

    def test_an_address(self):
        for q in ("10.1.0.5 는 어느 세그먼트야?", "10.1.0.0/24 세그먼트", "10.1.0.0/16 대역 세그먼트"):
            out = ask(q)
            self.assertEqual(names(out), ["seg-web"], q)
            self.assertIn("판단할 수 없습니다", out["headline"], q)
        out = ask("10.99.0.5 는 어느 세그먼트야?")
        self.assertEqual(out["data"], [])
        self.assertIn("10.99.0.5 이(가) 속하는 서브넷의 세그먼트를 찾지 못했습니다(전체 19개를 봄). 서브넷이 NSX 에 없는 세그먼트 1개", out["headline"])
        for q in ("10.1.0.5 와 10.2.0.5 세그먼트", "10.1.0.5 말고 세그먼트", "999.1.0.5 세그먼트", "NSX 9.1.1.0.0 세그먼트", "세그먼트", "10.1.0.0/24 안 쓰는 세그먼트", "10.1.0.0/24 미사용 세그먼트",
                  "10.1.0.5 보다 큰 대역 세그먼트"):
            self.assertEqual(leftout.address(q), "", q)
        for q in ("10.1.0.5 는 어느 세그먼트야?", "IP 10.1.0.5 이 속한 세그먼트 알려줘", "10.1.0.5 가 포함된 세그먼트", "10.1.0.5 대역 세그먼트 목록 보여줘", "which segment is 10.1.0.5 in?"):
            self.assertEqual(leftout.address(q), "10.1.0.5", q)


class TestTheEdgesRequirements(unittest.TestCase):
    def test_the_whole_sentence(self):
        for q in ("엣지 노드 사양 요건 알려줘", "엣지 노드 사양 요건 보여줘", "NSX 엣지 노드의 사양 요건은?", "엣지 노드 최소 사양", "Edge 노드 권장 사양이 뭐야?"):
            self.assertIsNotNone(_EDGE_SPEC.fullmatch(q), q)
        for q in ("엣지 노드 사양 알려줘", "엣지 노드 사양 변경 방법", "엣지 노드 사양 요건 충족하는 노드 알려줘", "edge-01 사양 요건", "엣지 노드 상태 보여줘", "NSX Manager 사양 요건"):
            self.assertIsNone(_EDGE_SPEC.fullmatch(q), q)


class TestLongSentences(unittest.TestCase):
    def test_they_are_read_at_once(self):
        for q in ("seg-web, " * 32 + "빼고", "a-1 " * 70 + "빼고", "a" * 290 + " 빼고", "vlan " * 3000, "vlan" + " " * 20000 + "x", "엣지" + " " * 20000 + "x", "10.1.0.1 " * 3000,
                  "게이트웨이" + " " * 20000 + "x"):
            began, q = time.perf_counter(), leftout.one_blank(q)
            leftout.read(q), leftout.address(q), leftout.NO_GATEWAY.search(q), leftout.VLAN_OUT.search(q), leftout.VLAN_ID_OUT.search(q), leftout.VLAN_ID.findall(q), _EDGE_SPEC.fullmatch(q)
            self.assertLess(time.perf_counter() - began, 1.5, q[:20])


if __name__ == "__main__":
    unittest.main()
