"""BGP of a Tier-0, conditions dropped in silence, and one Edge node's state (12-28, fourth batch).

"t0-mgmt BGP 상태" was the Tier-0 table, with no word of BGP; "DHCP 설정된 세그먼트" every segment as if each had DHCP;
"show gateway firewall policies except X" X alone.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_w4_conditions_1228
"""
import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun as D                                   # noqa: E402
from nsx_mcp.routes import match_route                    # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402


def ask(q, **kw):
    return slim_result(asyncio.run(D.build(9000).query(request=q, limit=50, **kw)))


def column(out, name="name"):
    table = (out.get("data") or {}).get("table", "") if isinstance(out.get("data"), dict) else ""
    lines = [[c.strip() for c in line.strip("|").split("|")] for line in table.split("\n") if line.startswith("|")]
    return [r[lines[0].index(name)] for r in lines[2:]] if lines else []


def refusing(*parts):
    """The fake manager with HTTP 403 for the paths that hold one of `parts`."""
    real = D.FakeNsx.send

    async def send(this, prepared):
        if any(p in prepared.url for p in parts):
            return 403, {"error_message": "Forbidden"}, {}
        return await real(this, prepared)
    return mock.patch.object(D.FakeNsx, "send", send)


class TestTheBgpOfATier0(unittest.TestCase):
    MORE = [dict(D.T0[0], id="8f-uuid", display_name="t0-dmz", path="/infra/tier-0s/8f-uuid"),
            dict(D.T0[0], id="t0-bad", display_name="t0-bad", path="/infra/tier-0s/t0-bad")]

    def setUp(self):
        for p in (mock.patch.object(D, "T0", D.T0 + self.MORE), refusing("/t0-bad/locale-services"),
                  mock.patch.dict(D.LOCALE_SERVICES, {"8f-uuid": [{"id": "default", "path": "x"}]})):
            p.start()
            self.addCleanup(p.stop)

    def test_one_tier0(self):
        for q in ("t0-mgmt BGP 상태", "t0-mgmt BGP 이웃", "t0-mgmt BGP 피어 보여줘", "show bgp neighbors of t0-mgmt"):
            out = ask(q)
            self.assertEqual(out["used"]["query"], "bgp_neighbors", q)
            self.assertTrue(out["headline"].startswith("t0-mgmt 의 BGP 이웃 3개 중 2개 ESTABLISHED"), out["headline"])
            self.assertNotIn("t0-bad", out["headline"])
        self.assertIn("t0-mgmt 의 BGP 이웃 3개", ask("BGP 이웃 상태", name="t0-mgmt")["headline"])

    def test_none_and_not_read_are_two_answers(self):
        self.assertIn("t0-dmz 의 BGP 이웃이 없습니다", ask("t0-dmz BGP 상태")["headline"])
        said = ask("t0-bad BGP 상태")["headline"]
        self.assertIn("읽지 못했습니다", said)
        self.assertIn("HTTP 403", said)
        self.assertIn("'t0-none' 이름의 Tier-0 게이트웨이(은)는 없습니다", ask("t0-none BGP 상태")["headline"])
        with refusing("/infra/tier-0s"):
            self.assertTrue(ask("t0-mgmt BGP 상태").get("error"))

    def test_every_tier0(self):
        for q in ("Tier-0 BGP 상태", "T0 BGP 피어 상태", "티어-0 게이트웨이의 BGP 이웃"):
            self.assertIn("(t0-mgmt 2/3, t0-dmz 이웃 없음, t0-bad 읽지 못함)", ask(q)["headline"], q)
        self.assertIn("t0-bad: HTTP 403", ask("BGP 이웃 상태")["headline"])

    def test_an_edge_node_by_name(self):
        self.assertEqual(set(column(ask("BGP 상태", name="edge-01"), "edge")), {"edge-01"})

    def test_other_sentences_keep_their_route(self):
        for q, key in (("t0-mgmt BGP 설정", "tier0s"), ("T0 BGP 설정 방법", "tier0s"), ("T0 BGP AS 번호", "tier0s"), ("t0-mgmt 상태", "tier0s"),
                       ("Tier-0 게이트웨이 당 BGP 피어 최대 개수 알려줘", "tier0s"), ("t1-prod BGP 상태", "tier1s"), ("edge-01 BGP 상태", "edge_status"),
                       ("t0-edge01 BGP 상태", "edge_status"), ("T0 BGP 상태와 업링크 상태", "tier0s"), ("t0-mgmt BGP 이웃 말고 상태", "tier0s"),
                       ("BGP 피어 상태", "bgp_neighbors")):
            self.assertEqual(match_route(q).key, key, q)


class TestAnEnglishListButForOne(unittest.TestCase):
    def test_the_one_named_is_left_out(self):
        more = D.GW_POLICIES + [dict(D.GW_POLICIES[0], id="gp-2", display_name="gw-dmz")]
        with mock.patch.object(D, "GW_POLICIES", more):
            for q in ("show gateway firewall policies except t0-edge-policy", "gateway firewall policies excluding t0-edge-policy",
                      "list all gateway firewall policies except t0-edge-policy"):
                out = ask(q)
                self.assertEqual(column(out), ["gw-dmz"], q)
                self.assertIn("t0-edge-policy 은(는) 뺐습니다", out["headline"], q)
        self.assertEqual(column(ask("show firewall policies except app-3tier")), ["infra-policy", "Default Layer3 Section"])
        self.assertIn("어느 정책의 규칙인지", ask("show firewall rules except app-3tier")["headline"])


class TestConditionsAreAppliedOrSaid(unittest.TestCase):
    SEGMENTS = [s["display_name"] for s in D.SEGMENTS]

    def test_what_the_table_cannot_tell_is_said(self):
        for q, said, rows in (("DHCP 설정된 세그먼트", "DHCP 설정된", 19), ("DHCP가 켜진 세그먼트 보여줘", "DHCP가 켜진", 19), ("down 인 세그먼트", "down 인", 19),
                              ("세그먼트 중 다운된 것", "다운된", 19), ("안 쓰는 그룹", "안 쓰는", 4), ("사용하지 않는 보안 그룹 보여줘", "사용하지 않는", 4),
                              ("unused groups", "unused", 4), ("정상인 엣지 노드만", "정상인", 2), ("비정상 호스트 노드 보여줘", "비정상", 4)):
            out = ask(q)
            self.assertEqual(len(column(out)), rows, q)
            self.assertIn(f"'{said}' 조건은 적용하지 않았습니다", out["headline"], q)

    def test_nothing_is_said_where_no_condition_is(self):
        for q in ("세그먼트 목록", "DHCP 세그먼트", "그룹 목록", "엣지 노드 상태", "엣지 노드 정상이야?", "seg-web 세그먼트", "VLAN 세그먼트 목록", "seg-web 빼고 세그먼트 목록",
                  "게이트웨이에 연결 안 된 세그먼트", "10.1.0.5 는 어느 세그먼트야?"):
            self.assertNotIn("적용하지 않았습니다", ask(q)["headline"], q)

    def test_the_certificate_alarms(self):
        for q in ("인증서 알람만", "인증서 관련 알람", "인증서 알람 있어?", "nsx-mgr-01 인증서 알람", "인증서 만료 알람 보여줘"):
            out = ask(q)
            self.assertEqual(column(out, "event"), ["Certificate Expiration Approaching"], q)
            self.assertIn("인증서 알람만 골랐습니다", out["headline"], q)
        for q in ("인증서 알람 빼고", "인증서 알람 빼고 알람 보여줘", "인증서 말고 critical 알람", "critical 알람 중 인증서 관련 빼고", "alarms except certificate"):
            out = ask(q)
            self.assertEqual(column(out, "event"), ["Manager CPU Usage Very High"], q)
            self.assertIn("인증서 알람은 뺐습니다", out["headline"], q)
        for q in ("열린 알람 보여줘", "인증서 알람 말고도 알람 있어?", "인증서 알람 제외하지 말고 알람 보여줘"):
            self.assertEqual(len(column(ask(q), "event")), 2, q)
        with mock.patch.object(D, "ALARMS", D.ALARMS[:1]):
            self.assertIn("조건에 맞는 알람 0개", ask("인증서 알람만")["headline"])

    def test_segments_with_no_gateway(self):
        for q in ("게이트웨이 없는 세그먼트", "게이트웨이가 없는 세그먼트 목록", "게이트웨이 없는 세그먼트 몇 개야?"):
            self.assertEqual(column(ask(q)), ["seg-vlan100"], q)
        for q in ("게이트웨이와 세그먼트 보여줘", "게이트웨이 목록과 게이트웨이 없는 세그먼트"):
            self.assertEqual(match_route(q).key, "gateways_segments", q)

    def test_the_one_named_and_the_others(self):
        for q in ("seg-web 외에도 세그먼트", "seg-web 말고도 세그먼트 있어?", "seg-web 제외하지 말고 세그먼트 목록"):
            for kw in ({}, {"name": "seg-web"}):
                out = ask(q, **kw)
                self.assertCountEqual(column(out), self.SEGMENTS, q)
                self.assertIn("seg-web 도 포함한", out["headline"], q)
        self.assertNotIn("포함한", ask("seg-web 외에도 VLAN 세그먼트 있어?")["headline"])
        self.assertIn("'seg-none' 이름의 세그먼트(은)는 없습니다", ask("seg-none 외에도 세그먼트 있어?")["headline"])
        self.assertEqual(len(column(ask("t0-mgmt 말고도 게이트웨이 있어?"))), 4)
        self.assertEqual(column(ask("edge-01 외에도 엣지 노드 CPU 보여줘")), ["edge-01", "edge-02"])


class TestOneEdgeAndTheTeps(unittest.TestCase):
    def setUp(self):
        states = [dict(s) for s in D.STATES]
        for n, s in enumerate(states):
            if s["transport_node_id"] != "tn-esx12":
                s["host_switch_states"] = [{"host_switch_name": "vds-1", "endpoints": [{"device_name": "vmk10", "ip": f"172.16.0.{n}"},
                                                                                       {"device_name": "vmk11", "ip": f"172.16.1.{n}"}]}]
        p = mock.patch.object(D, "STATES", states)
        p.start()
        self.addCleanup(p.stop)

    def test_the_state_of_one_edge(self):
        for q in ("edge-01 상태", "edge-01 상태 어때?", "edge-01 status", "NSX edge-01 의 상태 알려줘"):
            out = ask(q)
            self.assertEqual((out["used"]["query"], column(out)), ("transport_nodes", ["edge-01"]), q)
        for q in ("edge-09 상태", "edge-01 상태 왜 다운이야?", "edge-01 VM 상태", "web-01 상태", "esx10 상태"):
            self.assertEqual(ask(q).get("error"), "no_match", q)
        with refusing("/transport-nodes"):
            self.assertEqual(ask("edge-01 상태").get("error"), "no_match")

    def test_the_tep_addresses(self):
        for q in ("TEP IP", "TEP IP 목록 보여줘", "전체 노드 TEP 주소"):
            out = ask(q)
            self.assertEqual(column(out, "tep_ip")[:4], ["172.16.0.0, 172.16.1.0", "172.16.0.1, 172.16.1.1", "172.16.0.2, 172.16.1.2", "-"], q)
            self.assertIn("TEP 주소가 없는 노드", out["headline"], q)
        self.assertEqual(column(ask("esx10 TEP IP"), "tep_ip"), ["172.16.0.1, 172.16.1.1"])
        self.assertEqual(column(ask("TEP IP", name="edge-01")), ["edge-01"])
        self.assertEqual(column(ask("엣지 노드 TEP IP")), ["edge-01", "edge-02"])
        for q, key in (("TEP IP 풀", "ip_pools"), ("TEP 터널 상태", "nsx_tunnels")):
            self.assertEqual(ask(q)["used"]["query"], key, q)
        with refusing("/transport-nodes/state"):
            self.assertIn("HTTP 403", ask("TEP IP")["suggested_reply"])


if __name__ == "__main__":
    unittest.main()
