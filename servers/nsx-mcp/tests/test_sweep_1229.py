"""The 159 sweep of 12-29 (#1195): an overlay segment with VLAN id 0 counted as a VLAN one, the firewall rules asked for without a
policy, a VM's name read as a policy that is not there, and conditions a table dropped in silence.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_sweep_1229
"""
import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun as D                                   # noqa: E402
from nsx_mcp import leftout, rulesweep                    # noqa: E402
from nsx_mcp.routes import match_route, tunnel_node_lookup, tunnel_status_lookup  # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402

AVI_DATA = dict(D.SEGMENTS[0], id="seg-avi-data", display_name="seg-avi-data", vlan_ids=["0"], path="/infra/segments/seg-avi-data")
UNTAGGED = dict(D.SEGMENTS[-1], id="seg-untagged", display_name="seg-untagged", vlan_ids=["0"], path="/infra/segments/seg-untagged")


def ask(q, cap=9000, limit=50, **kw):
    return slim_result(asyncio.run(D.build(cap).query(request=q, limit=limit, **kw)))


def column(out, name="name"):
    table = (out.get("data") or {}).get("table", "") if isinstance(out.get("data"), dict) else ""
    lines = [[c.strip() for c in line.strip("|").split("|")] for line in table.split("\n") if line.startswith("|")]
    return [r[lines[0].index(name)] for r in lines[2:]] if lines else []


def refusing(*parts, status=403):
    real = D.FakeNsx.send

    async def send(this, prepared):
        if any(prepared.url.split("?")[0].endswith(p) for p in parts):
            return status, {"error_message": "Forbidden"}, {}
        return await real(this, prepared)
    return mock.patch.object(D.FakeNsx, "send", send)


class TestTheKindOfASegment(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(D, "SEGMENTS", D.SEGMENTS + [AVI_DATA, UNTAGGED])
        p.start()
        self.addCleanup(p.stop)

    def test_vlan_id_0_is_settled_by_the_transport_zone(self):
        overlay, vlan = column(ask("오버레이 세그먼트 몇 개야?")), column(ask("VLAN 세그먼트 목록"))
        self.assertIn("seg-avi-data", overlay)
        self.assertNotIn("seg-untagged", overlay)
        self.assertCountEqual(vlan, ["seg-vlan100", "seg-untagged"])

    def test_the_two_kinds_side_by_side(self):
        for q in ("VLAN 세그먼트랑 오버레이 세그먼트 개수 비교해줘", "오버레이와 VLAN 세그먼트 각각 몇 개야?"):
            out = ask(q)
            self.assertIn("VLAN 2개 · 오버레이 19개입니다", out["headline"], q)
            self.assertEqual(len(column(out)), 21, q)
        for q in ("오버레이 세그먼트 목록", "VLAN 세그먼트 말고 오버레이 세그먼트"):
            self.assertEqual(len(column(ask(q))), 19, q)

    def test_an_unread_zone_is_no_guess(self):
        with refusing("/transport-zones"):
            for q in ("오버레이 세그먼트 몇 개야?", "VLAN 세그먼트 목록"):
                out = ask(q)
                self.assertNotIn("seg-avi-data", column(out), q)
                self.assertIn("가리지 못한 세그먼트 2개: seg-avi-data, seg-untagged", out["headline"], q)
            self.assertIn("확인 못함", column(ask("세그먼트 목록"), "type"))

    def test_no_zone_is_read_when_every_segment_says_its_kind(self):
        asked = []
        real = D.FakeNsx.send

        async def send(this, prepared):
            asked.append(prepared.url)
            return await real(this, prepared)
        with mock.patch.object(D, "SEGMENTS", D.SEGMENTS[:-2]), mock.patch.object(D.FakeNsx, "send", send):
            ask("오버레이 세그먼트 몇 개야?")
        self.assertFalse([u for u in asked if "transport-zones" in u])

    def test_the_vlan_of_the_one_named(self):
        for q in ("seg-avi-data 세그먼트 VLAN ID 알려줘", "seg-avi-data 세그먼트 VLAN 몇 번이야?"):
            self.assertEqual(column(ask(q)), ["seg-avi-data"], q)
        self.assertEqual(column(ask("seg-vlan100 세그먼트 VLAN ID 알려줘")), ["seg-vlan100"])
        self.assertIn("조건에 맞지 않습니다", ask("VLAN 세그먼트 seg-web")["headline"])

    def test_the_id_nsx_gives_stays_in_the_table(self):
        self.assertEqual(column(ask("seg-avi-data 세그먼트 VLAN ID 알려줘"), "vlan"), ["0"])
        said = str(ask("NSX 토폴로지 그려줘"))
        self.assertIn("(VLAN 2)", said)                    # seg-vlan100 and seg-untagged, not seg-avi-data

    def test_the_pictures_say_it_too(self):
        self.assertIn("오버레이", str(ask("seg-avi-data 세그먼트는 어느 T1, T0 를 통해 나가?")))


class TestRulesOfEveryPolicy(unittest.TestCase):
    MORE = {"p-infra": [{"id": "i1", "display_name": "allow-all", "sequence_number": 5, "action": "ALLOW", "source_groups": ["ANY"],
                         "destination_groups": ["ANY"], "services": ["ANY"], "_last_modified_time": 1798300000000}]}

    def setUp(self):
        p = mock.patch.dict(D.RULES, self.MORE)
        p.start()
        self.addCleanup(p.stop)

    def test_the_condition_is_what_is_shown(self):
        for q, want in (("비활성화된 방화벽 규칙 있어?", ["default"]), ("꺼진 DFW 규칙 보여줘", ["default"]), ("로그 켜진 DFW 규칙만", ["web-to-app"]),
                        ("DROP 규칙 몇 개야?", ["deny-db-in"]), ("차단 규칙 목록", ["deny-db-in", "default"]), ("any any allow 규칙 있어?", ["allow-all"]),
                        ("any-any 허용 규칙", ["allow-all"]), ("비활성화된 REJECT 규칙", ["default"]), ("list disabled dfw rules", ["default"]),
                        ("전체 방화벽 규칙 보여줘", ["allow-all", "web-to-app", "app-to-db", "deny-db-in", "default"])):
            out = ask(q)
            self.assertEqual(column(out), want, q)
            self.assertIn("규칙 5개", out["headline"], q)
        self.assertIn("app-3tier", column(ask("비활성화된 방화벽 규칙 있어?"), "policy"))
        self.assertEqual(column(ask("DROP 규칙 몇 개야?", name="DROP")), ["deny-db-in"])

    def test_one_side_any_is_not_any_any(self):
        some = {"p-infra": [dict(self.MORE["p-infra"][0], id=i, display_name=i, source_groups=[s], destination_groups=[d])
                            for i, s, d in (("both", "ANY", "ANY"), ("src", "ANY", "/infra/domains/default/groups/g-db"),
                                            ("dst", "/infra/domains/default/groups/g-db", "ANY"))]}
        with mock.patch.dict(D.RULES, some):
            self.assertEqual(column(ask("any any allow 규칙 있어?")), ["both"])

    def test_the_last_changed_first(self):
        out = ask("최근에 바뀐 방화벽 규칙 있어?")
        self.assertEqual(column(out)[0], "allow-all")
        self.assertTrue(column(out, "modified")[0].startswith("20"))
        self.assertIn("시각을 주지 않은 규칙 4개", out["headline"])

    def test_the_count_a_policy(self):
        for q in ("DFW 섹션별 규칙 수", "정책별 규칙 개수 보여줘", "방화벽 정책별로 규칙 몇 개야?"):
            self.assertEqual(ask(q)["used"]["query"], "security_policies", q)

    def test_a_policy_not_read_is_said(self):
        with refusing("/p-app/rules", status=404):
            out = ask("로그 켜진 DFW 규칙만")
            self.assertIn("로그가 켜진 규칙 0개", out["headline"])
            self.assertIn("중 읽은 2개의", out["headline"])
            self.assertIn("규칙을 읽지 못한 정책: app-3tier(HTTP 404)", out["headline"])
        twins = [dict(p, display_name="same") if p["id"] in ("p-app", "p-infra") else p for p in D.POLICIES]
        with mock.patch.object(D, "POLICIES", twins), refusing("/p-app/rules", "/p-infra/rules", status=404):
            out = ask("비활성화된 방화벽 규칙 있어?")
            self.assertIn(f"정책 {len(twins)}개 중 읽은 {len(twins) - 2}개의", out["headline"])
            self.assertIn("same[p-app]", out["headline"])
        with refusing("/rules"):
            self.assertTrue(ask("비활성화된 방화벽 규칙 있어?").get("error"))

    def test_the_rest_goes_on(self):
        svc = D.build(9000)
        first = slim_result(asyncio.run(svc.query(request="전체 방화벽 규칙 보여줘", limit=2)))
        self.assertIn("표에는 1~2번째", first["headline"])
        self.assertEqual(first["next"][0], "나머지 보여줘")
        self.assertEqual(column(slim_result(asyncio.run(svc.query(request="나머지 보여줘", limit=2)))), ["app-to-db", "deny-db-in"])

    def test_many_policies_and_one_word_more_are_asked_back(self):
        for q in ("방화벽 규칙 보여줘", "22번 포트 허용하는 규칙 있어?", "히트 카운트 0 인 규칙 보여줘", "비활성화 안 된 방화벽 규칙", "DROP 말고 다른 규칙", "어제 바뀐 방화벽 규칙",
                  "비활성화된 규칙 빼고 보여줘", "DROP 규칙 만드는 방법", "비활성화된 규칙 삭제해줘", "ALLOW 랑 DROP 규칙", "알람 규칙 전체", "disabled rule 이 왜 있어?",
                  "규칙이 비활성화되면 어떻게 돼?", "로그 켜진 규칙의 로그", "전체 NAT 규칙", "차단된 VM 규칙"):
            self.assertIsNone(rulesweep.read(q), q)
        with mock.patch.object(rulesweep, "MAX_SWEPT", 2):
            self.assertIn("어느 정책의 규칙인지 이름을 알려 주세요. 정책이 3개라 한 번에 모두 읽지 않았습니다", ask("비활성화된 방화벽 규칙 있어?")["headline"])
        self.assertTrue(ask("방화벽 규칙 보여줘")["headline"].endswith("이름을 알려 주세요."))
        self.assertEqual(column(ask("app-3tier 정책의 규칙 보여줘")), ["web-to-app", "app-to-db", "deny-db-in", "default"])
        self.assertNotIn("logging", str(ask("app-3tier 정책의 규칙 보여줘")["data"]["columns"]))


class TestAVmIsNoPolicy(unittest.TestCase):
    def test_not_read_as_no_rule(self):
        for q in ("bvx-mcp 에 적용되는 방화벽 규칙", "sc-mig01 방화벽 규칙 보여줘", "sc-mig01 에 걸린 DFW 정책"):
            said = ask(q)["headline"]
            self.assertIn("규칙이 없다는 뜻이 아닙니다", said, q)
            self.assertIn("사이 방화벽 규칙", said, q)
        for q in ("zz-pol 정책의 규칙 보여줘", "esx08 방화벽 규칙 보여줘"):
            self.assertNotIn("VM 이름이라면", ask(q)["headline"], q)


class TestConditionsSaid(unittest.TestCase):
    def test_segments_with_no_vm(self):
        for q in ("VM 안 붙은 세그먼트 있어?", "VM 없는 세그먼트", "세그먼트 중 VM 이 하나도 없는 것"):
            self.assertIn("조건은 적용하지 않았습니다(붙은 VM 은 이 표에 없어", ask(q)["headline"], q)
        for q in ("세그먼트 목록", "VLAN 세그먼트 목록"):
            self.assertNotIn("적용하지 않았습니다", ask(q)["headline"], q)

    def test_groups_with_no_member(self):
        geo = dict(D.GROUPS[-1], id="g-geo", display_name="A Country Group", group_type=["IPAddress"])
        with mock.patch.object(D, "GROUPS", [geo] + D.GROUPS):
            for q in ("멤버 없는 보안 그룹 있어?", "빈 그룹 목록", "멤버가 하나도 없는 그룹"):
                out = ask(q)
                self.assertEqual(column(out, "vms"), ["0"] * len(column(out)), q)
                self.assertIn("멤버 VM 이 0대인 보안 그룹", out["headline"], q)
        for q in ("멤버 없는 그룹 빼고", "멤버 없는 그룹 삭제 방법", "멤버 있는 그룹", "그룹 멤버 수", "보안 그룹 목록"):
            self.assertFalse(leftout.no_member_groups(q), q)
        with refusing("/g-web/members/virtual-machines", status=404):
            out = ask("멤버 없는 보안 그룹 있어?")
            self.assertNotIn("g-web", column(out))
            self.assertIn("빈 그룹인지 모름", out["headline"])

    def test_an_address_of_a_group(self):
        for q, name in (("172.30.0.2 가 들어 있는 그룹", ""), ("172.30.0.2 가 들어 있는 그룹", "172.30.0.2"), ("들어 있는 그룹 보여줘", "172.30.0.2")):
            self.assertIn("그 IP(172.30.0.2)로는 거르지 못했습니다", ask(q, name=name)["headline"], q)
        self.assertIn("그 IP(172.30.0.2)로는 거르지 못했습니다", ask("172.30.0.2 가 멤버인 그룹 개수")["headline"])      # the table with the counts

    def test_a_group_called_by_an_address_keeps_its_name(self):
        for called in ("10.0.0.0/24", "10.0.0.7", "web-10.0.0.7"):
            with mock.patch.object(D, "GROUPS", D.GROUPS + [dict(D.GROUPS[0], id="g-ip", display_name=called)]):
                name = called.replace("web-", "")
                for q in ("보안 그룹 보여줘", "그룹 정보", f"{name} 그룹 보여줘"):
                    out = ask(q, name=name)
                    self.assertEqual(column(out), [called], q)
                    self.assertNotIn("거르지 못했습니다", out["headline"], q)

    def test_the_use_of_an_ip_pool(self):
        self.assertIn("사용량(남은·할당된 IP 수)을 주지 않아", ask("IP 풀 남은 IP 몇 개야?")["headline"])
        used = dict(D.IP_POOLS[0], pool_usage={"total_ips": 10, "available_ips": 0, "allocated_ip_allocations": 10})
        with mock.patch.object(D, "IP_POOLS", [used]):
            self.assertEqual(column(ask("IP 풀 남은 IP 몇 개야?"), "available"), ["0"])
            self.assertEqual(ask("IP 풀 목록")["data"]["columns"], ["name", "description", "tags"])

    def test_no_advertising_tier1(self):
        self.assertIn("0개입니다 — 전체 3개", ask("라우트 광고 꺼진 T1 있어?")["headline"])
        with mock.patch.object(D, "T1", D.T1 + [dict(D.T1[0], id="t1-quiet", display_name="t1-quiet", route_advertisement_types=[])]):
            self.assertEqual(column(ask("라우트 광고 꺼진 T1 있어?")), ["t1-quiet"])
            self.assertEqual(len(column(ask("T1 목록"))), 4)

    def test_the_next_hop_is_not_read(self):
        for q in ("0.0.0.0/0 경로 next hop 이 어디야?", "기본 경로 넥스트홉 알려줘", "T0 default route next hop"):
            self.assertIn("next hop 을 답할 수 없습니다", ask(q)["headline"], q)
        for q in ("next hop 설정 방법", "0.0.0.0/0 경로 추가", "기본 경로 next hop 바꾸는 방법"):
            self.assertFalse(leftout.next_hop(q), q)


class TestTheTunnelsOfAHost(unittest.TestCase):
    def test_the_host_after_the_down_word(self):
        for q in ("터널 다운된 호스트 있어?", "터널 끊긴 노드 있나요?", "TEP 터널 다운된 호스트 보여줘"):
            self.assertEqual(match_route(q).key, "nsx_tunnels", q)
        for q in ("터널 다운된 호스트 원인", "호스트 터널 상태", "터널 다운된 호스트 조치 방법", "터널 호스트", "터널 상태 호스트", "터널 다운된 호스트 말고"):
            self.assertFalse(tunnel_status_lookup(q), q)

    def test_how_many_are_up_on_one(self):
        for q in ("esx10 터널 몇 개 올라와 있어?", "esx10 의 터널 개수 알려줘"):
            self.assertEqual(tunnel_node_lookup(q), "esx10", q)
        self.assertEqual(tunnel_node_lookup("esx10 터널 몇 개까지 돼?"), "")
        self.assertIn("터널 UP 합계 3", ask("esx10 터널 몇 개 올라와 있어?")["headline"])


if __name__ == "__main__":
    unittest.main()
