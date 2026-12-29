"""#1170 Q-2, Q-3: "T0 업링크 상태 보여줘" was the Tier-0 list and "엣지 노드 패킷 드롭 있어?" the transport node list.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_uplinks_drops_1170
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun as D                                   # noqa: E402
from nsx_mcp import uplinks                               # noqa: E402
from nsx_mcp.routes import match_route                    # noqa: E402

M = "/api/v1/transport-nodes"
T0_LS = "/policy/api/v1/infra/tier-0s/t0-mgmt/locale-services"


class Changed(D.FakeNsx):
    """The demo manager with some paths (suffix match) answered otherwise."""

    def __init__(self, **by_end):
        super().__init__()
        self.by_end = by_end.get("paths", {})
        self.intents = by_end.get("intents", {})

    async def send(self, prepared):
        path = prepared.url.split("https://nsx", 1)[1].split("?")[0]
        for end, answer in self.by_end.items():
            if path.endswith(end):
                self.calls.append(path)
                return answer[0], answer[1], {}
        intent = (prepared.query or {}).get("intent_path", "").rsplit("/", 1)[-1]
        if intent in self.intents:
            return 200, self.intents[intent], {}
        return await super().send(prepared)


def ask(question, name="", client=None, cap=2800):
    svc = D.build(cap)
    if client is not None:
        svc.client = client
        for part in vars(svc).values():
            if hasattr(part, "client"):
                part.client = client
    return asyncio.run(svc.query(question, name))


def key(out):
    return (out.get("used") or {}).get("query")


REFUSED = (403, {"error_message": "no permission"})


class TestTier0Uplinks(unittest.TestCase):
    def test_the_159_sentence_and_its_forms(self):
        for q, name in (("T0 업링크 상태 보여줘", ""), ("Tier-0 업링크 상태", ""), ("티어 0 업링크 상태 알려줘", ""),
                        ("Tier-0 게이트웨이의 업링크 인터페이스 상태", ""), ("t0-mgmt 업링크 상태", ""), ("T0-MGMT 업링크 상태", ""),
                        ("T0 업링크 상태", "T0"), ("업링크 상태", "t0-mgmt"), ("T0 업링크 다운된 거 있어?", ""), ("T0 uplink status", "")):
            out = ask(q, name)
            self.assertEqual(key(out), "tier0_uplinks", q)
            self.assertTrue(out["headline"].startswith("Tier-0 업링크 인터페이스 2개 · 관리 상태 모두 UP · NSX 구현 상태 모두 정상."), q)
        table = out["data"]["table"]
        self.assertIn("| t0-uplink-01 | t0-mgmt | edge-01 | 192.168.100.11/24 | UP | SUCCESS | 9000 |", table)
        self.assertIn("| t0-uplink-02 | t0-mgmt | edge-02 | 192.168.100.12/24 | UP(기본값) |", table)
        self.assertNotIn("t0-loopback", table)
        self.assertIn("실측은 아닙니다", out["headline"])

    def test_down_and_not_in_place_are_said_first(self):
        down = [dict(i, admin_state="DOWN") if i["id"] == "up-2" else i for i in D.T0_INTERFACES["t0-mgmt/default"]]
        out = ask("T0 업링크 상태", client=Changed(paths={"/default/interfaces": (200, D._paged(down))},
                                                    intents={"up-1": {"consolidated_status": {"consolidated_status": "ERROR"}}}))
        self.assertIn("관리 상태 DOWN 1개: t0-uplink-02", out["headline"])
        self.assertIn("정상이 아닌 것 1개: t0-uplink-01=ERROR", out["headline"])
        self.assertNotIn("모두", out["headline"])

    def test_what_was_not_read_is_not_said_to_be_fine_or_absent(self):
        out = ask("T0 업링크 상태", client=Changed(paths={"/realized-state/status": REFUSED}))
        self.assertIn("구현 상태를 확인하지 못한 것 2개", out["headline"])
        self.assertNotIn("구현 상태 모두 정상", out["headline"])
        for end in ("/locale-services", "/default/interfaces"):
            out = ask("T0 업링크 상태", client=Changed(paths={end: REFUSED}))
            self.assertIn("업링크를 읽지 못한 Tier-0: t0-mgmt(", out["headline"], end)
            self.assertNotIn("없습니다", out["headline"], end)
        out = ask("T0 업링크 상태", client=Changed(paths={"/infra/tier-0s": REFUSED}))
        self.assertTrue(out.get("error"))
        self.assertIn("거부했습니다 (HTTP 403)", out["suggested_reply"])
        out = ask("T0 업링크 상태", client=Changed(paths={"/infra/tier-0s": (503, {"error_message": "unavailable"})}))
        self.assertIn("Tier-0 업링크 인터페이스의 값을 읽지 못했습니다 — HTTP 503", out["suggested_reply"])
        self.assertIn("호스트 업링크 상태 보여줘", out["suggested_reply"])

    def test_nsx_itself_not_knowing_is_neither_fine_nor_a_fault(self):
        for word in ("UNKNOWN", "UNAVAILABLE"):
            out = ask("T0 업링크 상태", client=Changed(intents={"up-1": {"consolidated_status": {"consolidated_status": word}}}))
            self.assertIn("구현 상태를 확인하지 못한 것 1개", out["headline"])
            self.assertNotIn("정상", out["headline"])

    def test_twelve_uplinks_lose_rows_not_their_address_or_state(self):
        base = D.T0_INTERFACES["t0-mgmt/default"][0]
        many = [dict(base, id=f"u{n}", display_name=f"ks-prod-t0-gw01-uplink-edge{n:02d}-vlan2{n:02d}", path=f"/x/u{n}",
                     subnets=[{"ip_addresses": [f"192.168.1.{n}"], "prefix_len": 24}, {"ip_addresses": [f"2001:db8:1::{n}"], "prefix_len": 64}])
                for n in range(12)]
        ok = {f"u{n}": {"consolidated_status": {"consolidated_status": "ERROR" if n == 11 else "SUCCESS"}} for n in range(12)}
        out = ask("T0 업링크 상태", client=Changed(paths={"/default/interfaces": (200, D._paged(many))}, intents=ok), cap=2000)
        for column in ("ip", "admin", "realized"):
            self.assertIn(column, out["data"]["columns"])
        self.assertLess(out["data"]["table"].count("\n") - 1, 12)
        self.assertIn("edge11", out["data"]["table"].split("\n")[2])                 # the fault is not among the rows cut
        self.assertIn("나머지 보여줘", out["next"])

    def test_none_is_said_as_none(self):
        out = ask("T0 업링크 상태", client=Changed(paths={"/default/interfaces": (200, D._paged([]))}))
        self.assertIn("업링크(EXTERNAL) 인터페이스가 없습니다 (0개)", out["headline"])

    def test_the_neighbours_keep_their_route(self):
        for q, route in (("T0 업링크 경로", "tier0s"), ("T0 업링크 BGP 상태", "tier0s"), ("T0 업링크 구성 방법", "tier0s"),
                         ("T0 업링크 왜 다운됐어?", "tier0s"), ("T0 업링크랑 BGP 상태", "tier0s"), ("T0 인터페이스 상태", "tier0s"),
                         ("T0 상태 보여줘", "tier0s"), ("T1 업링크 상태", "tier1s"), ("BGP 피어 상태", "bgp_neighbors"),
                         ("T0 업링크 말고 T1 상태", None), ("업링크 상태", None), ("업링크 프로파일 목록", None),
                         ("vlan-t0-uplink 세그먼트 상태", "segments")):
            found = match_route(q)
            self.assertEqual(found.key if found else None, route, q)
        for q in ("t0-none 업링크 상태", "esx10 업링크 상태", "t1-prod 업링크 상태"):
            self.assertNotEqual(key(ask(q)), "tier0_uplinks", q)
        self.assertNotEqual(key(ask("T0 업링크 상태", "t0-none")), "tier0_uplinks")


class TestEdgeDrops(unittest.TestCase):
    def test_the_159_sentence_and_its_forms(self):
        for q, name in (("엣지 노드 패킷 드롭 있어?", ""), ("에지 노드 패킷 드랍 확인해줘", ""), ("엣지 노드에서 패킷 손실 발생하고 있어?", ""),
                        ("엣지 노드별 패킷 드롭 수", ""), ("엣지 드롭 카운터 보여줘", ""), ("NSX Edge packet drops", ""),
                        ("엣지 노드 패킷 드롭 있어?", "엣지 노드")):
            out = ask(q, name)
            self.assertEqual(key(out), "edge_drops", q)
            self.assertTrue(out["headline"].startswith("드롭 카운터 최댓값 edge-02 fp-eth0 rx_misses 1532 · "
                                                       "0 이 아닌 Edge 인터페이스 1개: edge-02 fp-eth0 (Edge 노드 2대"), q)
        self.assertIn("누적값", out["headline"])
        rows = out["data"]["table"].split("\n")[2:]
        self.assertTrue(rows[0].startswith("| edge-02 | fp-eth0 | UP | 1532 | 0 |"), rows[0])
        self.assertIn("| edge-01 | eth0 | UP | - | - |", rows)                       # not given is not zero
        self.assertEqual(out["data"]["columns"], ["name", "interface", "link", "rx_misses", "no_match"])
        self.assertIn("0 이거나 값이 없는 열은 뺐습니다(rx_dropped, tx_dropped, rx_nombufs, tx_drops)", out["headline"])
        self.assertNotIn("| lo |", out["data"]["table"])

    def test_one_edge(self):
        for q, name in (("edge-01 패킷 드롭 있어?", ""), ("EDGE-01 드롭 있어?", ""), ("엣지 노드 패킷 드롭 있어?", "edge-01")):
            out = ask(q, name)
            self.assertIn("읽은 드롭 카운터는 모두 0 입니다 (Edge 노드 1대 · 인터페이스 2개 확인)", out["headline"], q)
            self.assertNotIn("edge-02", json.dumps(out, ensure_ascii=False), q)
            # The zeros the headline claims are in the table, not the no_match count alone.
            self.assertEqual(out["data"]["columns"], ["name", "interface", "link", "rx_dropped", "tx_dropped", "no_match"], q)

    def test_what_was_not_read_is_never_zero_drops(self):
        out = ask("엣지 노드 패킷 드롭 있어?", client=Changed(paths={"/network/interfaces": REFUSED}))
        self.assertIn("드롭이 있는지 확인하지 못했습니다. 볼 곳: NSX Manager", out["headline"])
        self.assertNotIn("모두 0", out["headline"])
        out = ask("엣지 노드 패킷 드롭 있어?", client=Changed(paths={"/network/interfaces": (200, D._paged([]))}))
        self.assertIn("edge-01(인터페이스 목록이 비어 있음)", out["headline"])
        self.assertIn("드롭이 있는지 확인하지 못했습니다", out["headline"])
        out = ask("엣지 노드 패킷 드롭 있어?", client=Changed(paths={"tn-edge2/network/interfaces/fp-eth0/stats": REFUSED}))
        self.assertIn("읽은 드롭 카운터는 모두 0 입니다", out["headline"])
        self.assertIn("읽지 못한 곳 1: edge-02 fp-eth0(", out["headline"])

    def test_a_large_fabric_keeps_the_counters_under_the_cap(self):
        edges = [{"id": f"e{n}", "display_name": f"ks-prod-nsx-edge-{n:02d}.rainbow.lab",
                  "node_deployment_info": {"resource_type": "EdgeNode"}} for n in range(4)]
        nics = [{"interface_id": f"fp-eth{n}", "link_status": "UP"} for n in range(5)]
        client = Changed(paths={M: (200, D._paged(edges)), "/network/interfaces": (200, D._paged(nics)),
                                "e2/network/interfaces/fp-eth3/stats": (200, {"rx_dropped": 1, "tx_dropped": 0, "rx_misses": 98765}),
                                "/stats": (200, {"rx_dropped": 1200, "tx_dropped": 0, "rx_misses": 5})})
        out = ask("엣지 노드 패킷 드롭 있어?", client=client, cap=2000)
        self.assertIn("최댓값 ks-prod-nsx-edge-02.rainbow.lab fp-eth3 rx_misses 98765", out["headline"])
        self.assertTrue({"rx_dropped", "rx_misses"} <= set(out["data"]["columns"]), out["data"]["columns"])
        self.assertIn("98765", out["data"]["table"].split("\n")[2])
        self.assertIn("나머지 보여줘", out["next"])

    def test_a_fabric_larger_than_the_caps_says_what_it_left(self):
        many = [{"id": f"e{n}", "display_name": f"edge-{n:02d}", "node_deployment_info": {"resource_type": "EdgeNode"}}
                for n in range(11)]
        nics = [{"interface_id": f"fp-eth{n}", "link_status": "UP"} for n in range(9)]
        client = Changed(paths={M: (200, D._paged(many)), "/network/interfaces": (200, D._paged(nics)),
                                "/stats": (200, {"rx_dropped": 0, "tx_dropped": 0})})
        out = ask("엣지 노드 패킷 드롭 있어?", client=client)
        self.assertIn("읽지 않은 Edge 노드 3대", out["headline"])
        self.assertIn("읽지 않은 인터페이스 8개", out["headline"])
        self.assertLessEqual(len(client.calls), 1 + 8 + 64)

    def test_the_neighbours_keep_their_route(self):
        for q, route in (("엣지 노드 패킷 드롭 원인", "transport_nodes"), ("엣지 노드 패킷 드롭 해결 방법", "transport_nodes"),
                         ("엣지 노드 최근 1시간 패킷 드롭", "transport_nodes"), ("엣지 방화벽 드롭 규칙", "security_rules"),
                         ("엣지 노드 상태 보여줘", "transport_nodes"), ("엣지 노드 CPU 사용률", "edge_status"), ("패킷 드롭 있어?", None)):
            found = match_route(q)
            self.assertEqual(found.key if found else None, route, q)
        for q in ("esx10 패킷 드롭 있어?", "web-01 패킷 드롭 있어?", "edge-99 패킷 드롭 있어?"):
            self.assertNotEqual(key(ask(q)), "edge_drops", q)
        for q in ("edge-01 edge-02 패킷 드롭 있어?", "10.0.0.5 엣지 패킷 드롭"):        # two objects, an address: not read
            self.assertIsNone(uplinks.edge_drops_asked(q), q)


class TestCaps(unittest.TestCase):
    def test_within_the_cap(self):
        for cap in (1000, 1500, 2800):
            for q in ("T0 업링크 상태", "엣지 노드 패킷 드롭 있어?"):
                self.assertLessEqual(len(json.dumps(ask(q, cap=cap), ensure_ascii=False)), cap, (cap, q))


if __name__ == "__main__":
    unittest.main()
