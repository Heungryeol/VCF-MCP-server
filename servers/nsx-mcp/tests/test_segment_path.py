"""A segment's way out: segment -> Tier-1 -> Tier-0 (2026-10-21).

"seg-test 는 어느 T1, T0 를 통해?" and the gateway's VM picture both need the
two hops the segment list does not hold in one row. The end that is not
there (a segment on a Tier-0 directly, a Tier-1 with no Tier-0, no gateway)
is said, never filled in.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_segment_path
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp.routes import match_route, segment_paths     # noqa: E402
from nsx_mcp.shape import wire_len                        # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402

from lab_segments import LAB_SEGMENTS, LAB_T0, LAB_T1, seg     # noqa: E402


def ask(svc, question, **kw):
    return slim_result(asyncio.run(svc.query(request=question, limit=15, **kw)))


def lookup(svc, name):
    """The gateway's marked lookup (vmtopo.nsx_request): rows as data."""
    return ask(svc, f"{name} 세그먼트의 Tier-1 Tier-0 경로 [segment-path]", name=name)


class LabNsx(unittest.TestCase):

    def setUp(self):
        self._saved = (list(demo_dryrun.T0), list(demo_dryrun.T1), list(demo_dryrun.SEGMENTS))
        demo_dryrun.T0[:], demo_dryrun.T1[:], demo_dryrun.SEGMENTS[:] = LAB_T0, LAB_T1, LAB_SEGMENTS
        self.svc = demo_dryrun.build(cap=2800)

    def tearDown(self):
        demo_dryrun.T0[:], demo_dryrun.T1[:], demo_dryrun.SEGMENTS[:] = self._saved


class TestWhichSentences(unittest.TestCase):

    def test_path_sentences_take_the_route(self):
        for q in ("seg-test 는 어느 T1, T0 를 통해?", "seg-test 세그먼트의 Tier-1 Tier-0 경로",
                  "seg-test 의 T1 T0 경로", "segment seg-test path to tier-0", "세그먼트별 T1 T0 경로"):
            self.assertEqual(match_route(q).key, "segment_path", q)

    def test_other_questions_keep_their_routes(self):
        for q, key in (("seg-web 세그먼트는 어느 게이트웨이에 붙어 있어?", "segments"),
                       ("seg-web01 토폴로지", "topology"), ("T0 BGP 경로 보여줘", None),
                       ("T0, T1 게이트웨이 정보와 세그먼트 보여줘", "gateways_segments"),
                       ("Tier-1 게이트웨이 목록 보여줘", "tier1s"), ("게이트웨이 방화벽 경로 정책", "gateway_policies")):
            route = match_route(q)
            self.assertNotEqual(route.key if route else None, "segment_path", q)


class TestOtherNsxQuestionsStay(LabNsx):
    """A's review of #43: these went to segment_path; main's answers are kept."""

    def test_they_keep_mains_answer(self):
        for q, key in (("Tier-0 게이트웨이 HA 경로", "tier0s"), ("T0 업링크 경로", "tier0s"),
                       ("Tier-1 게이트웨이를 통해 연결된 세그먼트", "gateways_segments")):
            with self.subTest(q=q):
                self.assertEqual(ask(self.svc, q)["used"]["query"], key)
        for q in ("Avi LB VIP 경로가 T1 에서 분리한 뒤에도 T0 에서 안 빠져", "t1-vks-data 는 어느 T0 를 통해?"):
            with self.subTest(q=q):
                out = ask(self.svc, q)
                self.assertNotEqual((out.get("used") or {}).get("query"), "segment_path", out)
                self.assertNotIn("기본 세그먼트 목록", str(out.get("headline", "")))

    def test_a_name_that_is_a_segment_still_takes_it_without_the_word(self):
        self.assertEqual(ask(self.svc, "seg-test 는 어느 T1, T0 를 통해?")["used"]["query"], "segment_path")


class TestOneSegment(LabNsx):

    def test_an_overlay_segment_through_a_tier1_to_the_tier0(self):
        out = ask(self.svc, "seg-test 는 어느 T1, T0 를 통해?")
        self.assertNotIn("segment_path", out)          # a person's answer: the table, within the cap
        self.assertEqual(lookup(self.svc, "seg-test")["segment_path"], [{"name": "seg-test", "subnet": "192.168.202.1/24", "type": "overlay",
                                                "vlan": "", "tier1": "t1-vks-data", "tier0": "ks-vcf9-external-gw",
                                                "attached": "tier1", "id": "seg-test",
                                                "path": "/infra/segments/seg-test", "unique_id": "uuid-seg-test",
                                                "match": "id"}])         # the id is "seg-test" too
        self.assertEqual(out["headline"], "seg-test (오버레이 세그먼트, 192.168.202.1/24) → Tier-1 t1-vks-data → "
                                          "Tier-0 ks-vcf9-external-gw")
        self.assertIn("| seg-test | 오버레이 | 192.168.202.1/24 | t1-vks-data | ks-vcf9-external-gw |",
                      out["data"]["table"])

    def test_the_segment_is_found_by_policy_path_and_unique_id(self):
        for name in ("/infra/segments/seg-test", "uuid-seg-test", "seg-test"):
            out = lookup(self.svc, name)
            self.assertEqual([r["name"] for r in out["segment_path"]], ["seg-test"], name)

    def test_a_vlan_segment_on_a_tier1_is_said_as_vlan(self):
        out = lookup(self.svc, "seg-avi-data")
        row = out["segment_path"][0]
        self.assertEqual((row["type"], row["vlan"], row["tier1"]), ("VLAN", "130", "t1-vks-data"))
        self.assertIn("VLAN 세그먼트, 192.168.130.1/24, VLAN 130", out["headline"])

    def test_the_ends_that_are_not_there_are_said(self):
        cases = {"seg-iso": ("none", "게이트웨이에 연결되지 않음 (격리된 세그먼트)"),
                 "VLAN121-Edge-Uplink": ("none", "NSX 게이트웨이에 연결되지 않음"),
                 "seg-t0-direct": ("tier0", "Tier-0 ks-vcf9-external-gw (Tier-1 없이 Tier-0 에 직접 연결)"),
                 "seg-orphan": ("tier1", "Tier-1 t1-orphan → Tier-0 에 연결되지 않음")}
        for name, (attached, words) in cases.items():
            out = lookup(self.svc, name)
            self.assertEqual(out["segment_path"][0]["attached"], attached, name)
            self.assertIn(words, out["headline"], name)
            self.assertNotIn("isolated", out["headline"])
        self.assertNotIn("격리", ask(self.svc, "VLAN121-Edge-Uplink 경로 T0", name="VLAN121-Edge-Uplink")["headline"])

    def test_an_unknown_segment_is_none_not_another_one(self):
        out = lookup(self.svc, "no-such-seg")
        self.assertEqual(out["segment_path"], [])
        # Not "없습니다": project and VPC subnets are not in this list (QA on #43).
        self.assertIn("기본 세그먼트 목록(/infra/segments)에 'no-such-seg' 이(가) 없습니다", out["headline"])
        self.assertIn("프로젝트·VPC", out["headline"])

    def test_two_segments_with_one_name_are_told_apart_by_id(self):
        # QA on #43: seg-dup on t1-avi-mgmt and seg-dup on t1-vks-data; by name both, by id one.
        extra = [dict(seg("seg-dup", "/infra/tier-1s/t1-avi-mgmt", "10.70.0.1/24"), id="seg-dup-a",
                      path="/infra/segments/seg-dup-a"),
                 dict(seg("seg-dup", "/infra/tier-1s/6c1f0e9a-uuid", "10.71.0.1/24"), id="seg-dup-b",
                      path="/infra/segments/seg-dup-b")]
        demo_dryrun.SEGMENTS[:] = LAB_SEGMENTS + extra
        out = lookup(self.svc, "seg-dup")
        self.assertEqual([(r["tier1"], r["match"]) for r in out["segment_path"]],
                         [("t1-avi-mgmt", "name"), ("t1-vks-data", "name")])
        self.assertIn("이름이 'seg-dup' 인 세그먼트가 2개", out["headline"])
        out = lookup(self.svc, "/infra/segments/seg-dup-b")
        self.assertEqual([(r["tier1"], r["match"], r["path"]) for r in out["segment_path"]],
                         [("t1-vks-data", "id", "/infra/segments/seg-dup-b")])

    def test_a_partial_name_is_marked_partial(self):
        out = lookup(self.svc, "seg-te")
        self.assertEqual([(r["name"], r["match"]) for r in out["segment_path"]], [("seg-test", "partial")])


class TestTheGatewaysLookup(LabNsx):
    """A's review #4/#5: the marked lookup skips sentence matching; a person's answer keeps the cap."""

    def test_names_holding_other_routes_words_are_looked_up(self):
        extra = [seg(n, "/infra/tier-1s/t1-avi-mgmt", f"10.9{i}.0.1/24")
                 for i, n in enumerate(("seg-nat-01", "dhcp-seg01", "vpn-transit", "seg-firewall", "seg-showroom"))]
        demo_dryrun.SEGMENTS[:] = LAB_SEGMENTS + extra
        for s_ in extra:
            with self.subTest(name=s_["display_name"]):
                out = lookup(self.svc, s_["display_name"])
                self.assertEqual(out["segment_path"][0]["tier1"], "t1-avi-mgmt")

    def test_a_lookup_does_not_move_paging(self):
        ask(self.svc, "세그먼트 목록 보여줘")
        lookup(self.svc, "seg-test")
        out = ask(self.svc, "나머지 보여줘")
        self.assertNotIn("segment_path", str(out.get("used")))

    def test_a_persons_answer_stays_within_the_cap(self):
        extra = [seg(f"seg-app{k}", "/infra/tier-1s/t1-avi-mgmt", f"10.{k}.0.1/24") for k in range(41, 56)]
        demo_dryrun.SEGMENTS[:] = LAB_SEGMENTS + extra
        for cap in (1000, 2800):
            svc = demo_dryrun.build(cap=cap)
            for q in ("seg-app 세그먼트의 Tier-1 Tier-0 경로", "seg-app41 세그먼트의 Tier-1 Tier-0 경로"):
                with self.subTest(cap=cap, q=q):
                    self.assertLessEqual(wire_len(ask(svc, q, name=q.split()[0])), cap)


class TestAllSegments(LabNsx):

    def test_every_segment_in_one_table_within_the_cap(self):
        out = ask(self.svc, "세그먼트별 T1 T0 경로")
        self.assertNotIn("segment_path", out)            # the machine field is for one named segment
        table = out["data"]["table"]
        self.assertIn("| seg-iso | 오버레이 | 10.99.0.1/24 | 없음 | 없음 |", table)
        self.assertIn("| seg-t0-direct | 오버레이 | 10.50.0.1/24 | - | ks-vcf9-external-gw |", table)
        self.assertLessEqual(wire_len(out), 2800)

    def test_the_pure_builder_maps_uuid_ids_to_display_names(self):
        rows = {r["name"]: r for r in segment_paths(LAB_T0, LAB_T1, LAB_SEGMENTS)}
        self.assertEqual(rows["seg-test"]["tier1"], "t1-vks-data")
        self.assertEqual(rows["seg-avi-mgmt"]["tier0"], "ks-vcf9-external-gw")


if __name__ == "__main__":
    unittest.main()
