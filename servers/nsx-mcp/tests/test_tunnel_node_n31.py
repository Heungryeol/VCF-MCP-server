"""#830 N-31 (#765, R818c-5): "<host FQDN> 터널 상태" had no tunnel answer.

main answered "esx10.rainbow.lab 터널 상태" with a document miss (or the Tier-0 route on 159) and "esx10 터널 상태" with the
BFD troubleshooting article. Now a name first and the bare tunnel question after it read that node's row of the tunnel
table -- only when the node list has a node of that name; any other name, or a failed read, keeps main's route.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_tunnel_node_n31
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from test_ga4_765 import STATUS, TIMEOUT, Nsx, ask, paged                           # noqa: E402
from nsx_mcp.routes import match_route, tunnel_node_lookup                   # noqa: E402
from nsx_mcp.tools import wire_len                                          # noqa: E402


class TheNodeIsReadFromTheSentence(unittest.TestCase):

    def test_a_name_then_the_bare_tunnel_question(self):
        for q, node in (("esx10.rainbow.lab 터널 상태", "esx10.rainbow.lab"), ("esx10 터널 상태", "esx10"),
                        ("esx10의 TEP 터널 상태 보여줘", "esx10"), ("esx10.rainbow.lab 의 터널 상태", "esx10.rainbow.lab"),
                        ("'esx10' BFD 터널 상태 알려줘", "esx10"), ("esx10 터널 다운된 거 있어?", "esx10"),
                        ("esx10 tunnel status", "esx10"), ("edge-01 터널 상태", "edge-01")):
            with self.subTest(q=q):
                self.assertEqual(tunnel_node_lookup(q), node)

    def test_anything_else_is_no_node(self):
        for q in ("BFD 터널 상태", "esx10 터널 다운 해결 방법", "esx10 터널 상태 원인", "esx10 터널 다운됐어", "esx10 IPsec 터널 상태",
                  "esx10 과 esx11 터널 상태", "esx10 터널 목록", "esx10 TEP 상태", "esx10 상태", "esx10 터널", "nsx 터널 상태",
                  "esx 터널 상태", "esx10 터널 상태 어제", "터널 상태 esx10", "esx10 말고 터널 상태"):
            with self.subTest(q=q):
                self.assertEqual(tunnel_node_lookup(q), "")

    def test_the_gateways_routes_are_mains(self):
        # match_route is read by the gateway (nsx_sweep_key): it does not know node sentences.
        for q in ("esx10.rainbow.lab 터널 상태", "esx10 터널 상태", "edge-01 터널 상태"):
            with self.subTest(q=q):
                route = match_route(q)
                self.assertNotEqual(getattr(route, "key", None), "nsx_tunnels")


class TheNodesRow(unittest.TestCase):

    def test_the_node_of_the_list_is_its_one_row(self):
        for q, name in (("esx10.rainbow.lab 터널 상태", ""), ("esx10 터널 상태", ""), ("ESX10 터널 상태", ""),
                        ("터널 상태", "esx10.rainbow.lab"), ("BFD 터널 상태 보여줘", "esx10")):
            with self.subTest(q=q, name=name):
                fake = Nsx()
                out = ask(q, fake, name=name)
                self.assertEqual(out["used"]["query"], "nsx_tunnels")
                self.assertTrue(out["headline"].startswith("esx10.rainbow.lab: 트랜스포트 노드 1대의 터널 상태"), out["headline"])
                rows = [ln for ln in out["data"]["table"].split("\n")[2:] if ln.startswith("|")]
                self.assertEqual(len(rows), 1)
                self.assertTrue(rows[0].startswith("| esx10.rainbow.lab | DOWN |"), rows[0])
                self.assertEqual(fake.calls.count(STATUS), 1)        # one read, kept for the table

    def test_the_node_answer_keeps_a_cap_of_800_and_1000(self):
        # Review R840-2: with the node's name in front the headline was read as foreign and skipped the ladder (1052 > 1000).
        from nsx_mcp.tools import wire_len
        for cap in (800, 1000):
            for q, name in (("esx10 터널 상태", ""), ("esx12 터널 상태", ""), ("BFD 터널 상태 보여줘", "esx10.rainbow.lab"),
                            ("esx10.rainbow.lab 터널 상태", ""), ("edge-01 터널 상태", "")):
                with self.subTest(cap=cap, q=q):
                    out = ask(q, Nsx(), name=name, cap=cap)
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertEqual(out["used"]["query"], "nsx_tunnels")
                    self.assertRegex(out["headline"], r"^(esx1[02]\.rainbow\.lab|edge-01): ")

    def test_a_name_more_specific_than_the_sentences_short_name_is_the_node(self):
        # Review R840r2-1: "esx01 터널 상태" + name esx01.site-a.lab took both esx01 nodes; the headline spoke of two nodes
        # over the one row `name` left, and at 1000 the answer ran over the cap.
        from nsx_mcp.tools import wire_len
        def node(label, status):
            return {"node_uuid": label, "node_display_name": label, "node_type": "HostNode", "status": "UP",
                    "tunnel_status": {"status": status, "up_count": 4, "down_count": 0 if status == "UP" else 2}}
        two = {STATUS: paged([node("esx01.site-a.lab", "DOWN"), node("esx01.site-b.lab", "UP")])}
        for name, status in (("esx01.site-a.lab", "DOWN"), ("esx01.site-b.lab", "UP")):
            for cap in (800, 1000, 2800):
                with self.subTest(name=name, cap=cap):
                    out = ask("esx01 터널 상태", Nsx(two), name=name, cap=cap)
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertEqual(out["used"]["query"], "nsx_tunnels")
                    self.assertTrue(out["headline"].startswith(f"{name}: 트랜스포트 노드 1대") or
                                    out["headline"].startswith(f"{name}: 터널 상태는") or
                                    out["headline"].startswith(f"{name}: 터널에 이상"), out["headline"])
                    self.assertNotIn("2대", out["headline"])
        # With no `name` the short name is both esx01: which one is asked back (review R840r3-1/2).
        out = ask("esx01 터널 상태", Nsx(two))
        self.assertTrue(out["headline"].startswith("'esx01' 에 맞는 트랜스포트 노드가 2대입니다: esx01.site-a.lab, "
                                                   "esx01.site-b.lab"), out["headline"])

    def test_an_all_up_node_with_no_table_is_not_pointed_at_a_table(self):
        # Review R840r2 P2-2: at cap 600 an all-UP node's final headline said "아래 표" over `data: []`.
        for cap in (500, 600, 700, 800):
            with self.subTest(cap=cap):
                out = ask("edge-01 터널 상태", Nsx(), cap=cap)
                if not out.get("data"):
                    self.assertNotIn("아래 표", out["headline"])
                    self.assertIn("no table", str(out.get("note") or ""))

    def test_a_node_whose_tunnels_are_up_is_named_too(self):
        out = ask("edge-01 터널 상태", Nsx())
        self.assertTrue(out["headline"].startswith("edge-01: 트랜스포트 노드 1대의 터널 상태 — 이상 있는 노드 0대"), out["headline"])


class AnyOtherNameIsMains(unittest.TestCase):

    def _main(self, q, answers=None):
        # main: the same sentence with the node read never taken (the route and answer before #830 N-31).
        import nsx_mcp.query as query
        real = query.tunnel_node_lookup
        query.tunnel_node_lookup = lambda request, name="": ""
        try:
            return ask(q, Nsx(answers))
        finally:
            query.tunnel_node_lookup = real

    def test_a_name_that_is_no_transport_node_keeps_mains_route(self):
        for q in ("t0-mgmt 터널 상태", "t1-web 터널 상태", "edge-cluster-01 터널 상태", "vpn-01 터널 상태", "esx99.rainbow.lab 터널 상태",
                  "192.168.10.11 터널 상태"):
            with self.subTest(q=q):
                got, want = ask(q, Nsx()), self._main(q)
                self.assertEqual({k: got.get(k) for k in ("headline", "error", "used")},
                                 {k: want.get(k) for k in ("headline", "error", "used")})

    def test_a_name_argument_that_is_not_the_sentences_node_keeps_mains_route(self):
        # Review R840-1: the sentence's row under another name read "'esx11' 이름의 트랜스포트 노드(은)는 없습니다" of a real node.
        for name in ("esx11", "192.168.110.10", "esx10 호스트", "edge-01", "tn-esx10", "esx-10", "t0-mgmt"):
            with self.subTest(name=name):
                import nsx_mcp.query as query
                got = ask("esx10 터널 상태", Nsx(), name=name)
                real = query.tunnel_node_lookup
                query.tunnel_node_lookup = lambda request, name="": ""
                try:
                    want = ask("esx10 터널 상태", Nsx(), name=name)
                finally:
                    query.tunnel_node_lookup = real
                self.assertEqual({k: got.get(k) for k in ("headline", "error", "used")},
                                 {k: want.get(k) for k in ("headline", "error", "used")})
                self.assertNotIn("없습니다", str(got.get("headline") or ""))
        # The same node either way round (short name and FQDN) is that node's row.
        for q, name in (("esx10 터널 상태", "esx10.rainbow.lab"), ("esx10.rainbow.lab 터널 상태", "esx10"), ("esx10 터널 상태", "esx10")):
            with self.subTest(q=q, name=name):
                self.assertTrue(ask(q, Nsx(), name=name)["headline"].startswith("esx10.rainbow.lab: "))

    def test_a_number_beginning_is_not_a_node(self):
        # "esx1" is not esx10/esx11/esx12 (partial match mutant M1), and a particle the shape does not take is main's.
        for q in ("esx1 터널 상태", "esx1.rainbow.lab 터널 상태", "esx10이 터널 상태", "esx10가 터널 상태", "esx10을 터널 상태"):
            with self.subTest(q=q):
                got, want = ask(q, Nsx()), self._main(q)
                self.assertEqual({k: got.get(k) for k in ("headline", "error", "used")},
                                 {k: want.get(k) for k in ("headline", "error", "used")})

    def test_a_failed_read_keeps_mains_route(self):
        q = "esx10 터널 상태"
        got, want = ask(q, Nsx({STATUS: TIMEOUT})), self._main(q, {STATUS: TIMEOUT})
        self.assertEqual(got.get("used"), want.get("used"))
        self.assertEqual(got.get("headline"), want.get("headline"))



def _node(label, status, down=2):
    return {"node_display_name": label, "node_uuid": label, "node_type": "HostNode", "status": "UP",
            "tunnel_status": {"status": status, "up_count": 4, "down_count": 0 if status == "UP" else down}}


class OneNodeOrAskBack(unittest.TestCase):
    """The node row only when the name is exactly one node; several are asked back; none is main (review R840r3)."""

    def test_a_short_name_of_several_nodes_is_asked_back_with_their_chips(self):
        three = {STATUS: paged([_node("esx41.a", "DOWN"), _node("esx41.b", "DOWN"), _node("esx41.c", "UP")])}
        for cap in (800, 1000, 1500, 2800):
            with self.subTest(cap=cap):
                out = ask("esx41 터널 상태", Nsx(three), cap=cap)
                self.assertLessEqual(wire_len(out), cap)
                self.assertTrue(out["headline"].startswith("'esx41' 에 맞는 트랜스포트 노드가 3대입니다: esx41.a, esx41.b, "
                                                           "esx41.c — 어느 노드"), out["headline"])
                self.assertFalse(out.get("data"))
                self.assertNotIn("UP", out["headline"])
                self.assertEqual(out["next"][:3], ["esx41.a 터널 상태", "esx41.b 터널 상태", "esx41.c 터널 상태"])
        # Each chip is that node's row.
        for label, status in (("esx41.a", "DOWN"), ("esx41.c", "UP")):
            out = ask(f"{label} 터널 상태", Nsx(three))
            self.assertTrue(out["headline"].startswith(f"{label}: 트랜스포트 노드 1대"), out["headline"])

    def test_a_label_that_is_the_name_is_the_node_even_beside_a_longer_one(self):
        # Review R840r3-2: esx40 and esx40.a.lab -- "esx40" is the node named esx40, and the table is its one row.
        two = {STATUS: paged([_node("esx40", "DOWN"), _node("esx40.a.lab", "DOWN")])}
        for cap in (1000, 2800):
            for kw in ({}, {"name": "esx40"}):
                with self.subTest(cap=cap, kw=kw):
                    out = ask("esx40 터널 상태", Nsx(two), cap=cap, **kw)
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertTrue(out["headline"].startswith("esx40: 트랜스포트 노드 1대"), out["headline"])
                    rows = [ln for ln in out["data"]["table"].split("\n")[2:] if ln.startswith("|")]
                    self.assertEqual(len(rows), 1)
                    self.assertTrue(rows[0].startswith("| esx40 |"), rows[0])

    def test_a_name_that_is_no_nodes_label_is_mains(self):
        # A partial FQDN is no node's label nor a first DNS label: main's route (review R840r3-2).
        two = {STATUS: paged([_node("esx01.site-a.lab", "DOWN"), _node("esx01.site-b.lab", "UP")])}
        out = ask("BFD 터널 상태", Nsx(two), name="esx01.site-a")
        self.assertNotEqual((out.get("used") or {}).get("query"), "nsx_tunnels")
        self.assertNotIn("에 맞는 트랜스포트 노드가", str(out.get("headline") or ""))

    def test_the_first_octet_of_an_address_is_no_node(self):
        # Review R840r3-3: "192 터널 상태" over a node labelled by its address.
        ips = {STATUS: paged([_node("192.168.110.10", "DOWN"), _node("192.168.110.11", "UP")])}
        out = ask("192 터널 상태", Nsx(ips))
        self.assertNotEqual((out.get("used") or {}).get("query"), "nsx_tunnels")
        out = ask("192.168.110.10 터널 상태", Nsx(ips))
        self.assertTrue(out["headline"].startswith("192.168.110.10: 트랜스포트 노드 1대"), out["headline"])



class TheReviewRound1(unittest.TestCase):
    """Review R846 round 1: nodes equal but for case, labels a chip cannot be read back as, one label on two nodes, and a
    FQDN that is no node beside a short name that is one."""

    def test_two_labels_equal_but_for_case_are_each_their_own(self):
        cased = {STATUS: paged([_node("ESX80.lab", "UP"), _node("esx80.lab", "DOWN")])}
        out = ask("esx80.lab 터널 상태", Nsx(cased))
        self.assertTrue(out["headline"].startswith("esx80.lab: 트랜스포트 노드 1대"), out["headline"])
        self.assertIn("| esx80.lab | DOWN |", out["data"]["table"])
        out = ask("ESX80.lab 터널 상태", Nsx(cased))
        self.assertIn("| ESX80.lab | UP |", out["data"]["table"])
        # With the case of neither, both are offered, and each chip is its node.
        out = ask("Esx80.lab 터널 상태", Nsx(cased))
        self.assertTrue(out["headline"].startswith("'Esx80.lab' 에 맞는 트랜스포트 노드가 2대입니다"), out["headline"])
        for chip, row in (("ESX80.lab 터널 상태", "| ESX80.lab | UP |"), ("esx80.lab 터널 상태", "| esx80.lab | DOWN |")):
            self.assertIn(chip, out["next"])
            self.assertIn(row, ask(chip, Nsx(cased))["data"]["table"])
        out = ask("터널 상태", Nsx(cased), name="esx80.lab")
        self.assertIn("| esx80.lab | DOWN |", out["data"]["table"])

    def test_a_choice_whose_chip_cannot_be_read_back_is_mains(self):
        space = {STATUS: paged([_node("esx90.a.lab (maint)", "DOWN"), _node("esx90.b.lab", "UP")])}
        main = ask("esx90 터널 상태", Nsx({STATUS: paged([])}))
        out = ask("esx90 터널 상태", Nsx(space))
        self.assertNotIn("에 맞는 트랜스포트 노드가", str(out.get("headline") or ""))
        self.assertEqual((out.get("used") or {}).get("query"), (main.get("used") or {}).get("query"))

    def test_one_label_on_two_nodes_is_mains(self):
        dup = {STATUS: paged([_node("esx30.lab", "UP"), _node("esx30.lab", "DOWN")])}
        for q, kw in (("esx30.lab 터널 상태", {}), ("esx30 터널 상태", {}), ("터널 상태", {"name": "esx30.lab"})):
            with self.subTest(q=q):
                out = ask(q, Nsx(dup), **kw)
                self.assertFalse(str(out.get("headline") or "").startswith("esx30.lab:"), out.get("headline"))
                self.assertNotIn("에 맞는 트랜스포트 노드가", str(out.get("headline") or ""))

    def test_a_fqdn_that_is_no_node_does_not_fall_back_to_the_short_name(self):
        for q, name in (("esx10.zzz.lab 터널 상태", "esx10"), ("esx10 터널 상태", "esx10.zzz.lab")):
            with self.subTest(q=q, name=name):
                out = ask(q, Nsx(), name=name)
                self.assertNotEqual((out.get("used") or {}).get("query"), "nsx_tunnels")

    def test_a_down_node_says_so_at_the_last_step(self):
        from nsx_mcp.routes import fit_tunnels, tunnel_row, tunnel_headline, TUNNEL_BAD
        row = tunnel_row(_node("esx10.rainbow.lab", "DOWN"))
        self.assertEqual(row["_kind"], TUNNEL_BAD)


if __name__ == "__main__":
    unittest.main()
