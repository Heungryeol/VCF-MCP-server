"""dfw_between reads in evaluation order and never says "none" from a partial
read (showcase QA, 2026-10-20): a group past the cap, a policy past the cap,
and Emergency before Application whatever their sequence numbers.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_dfw_between
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp import query as q                            # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402

P = "/policy/api/v1"
G = f"{P}/infra/domains/default/groups"
QUESTION = "web-01 과 db-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘"


def ask(svc, question):
    return slim_result(asyncio.run(svc.query(request=question, limit=50)))


class ManyGroups(demo_dryrun.FakeNsx):
    """85 groups, each named by one ALLOW rule; the two VMs are members of the
    LAST one, whose rule is a DROP -- so a read of the first 80 groups sees
    no membership and no rule."""

    N = 85

    def __init__(self):
        super().__init__()
        self.groups = [{"id": f"g-{i:03d}", "display_name": f"g-{i:03d}", "path": f"{G}/g-{i:03d}"[len(P):]}
                       for i in range(self.N)]
        self.policies = [
            {"id": "p-emerg", "display_name": "quarantine", "category": "Emergency", "sequence_number": 500},
            {"id": "p-app", "display_name": "app", "category": "Application", "sequence_number": 20},
        ]
        last = f"/infra/domains/default/groups/g-{self.N - 1:03d}"
        self.rules = {
            "p-emerg": [{"id": "e1", "display_name": "block-last", "sequence_number": 1,
                         "source_groups": [last], "destination_groups": ["ANY"],
                         "services": ["ANY"], "action": "DROP"}],
            "p-app": [{"id": f"a{i}", "display_name": f"allow-{i:03d}", "sequence_number": i,
                       "source_groups": [f"/infra/domains/default/groups/g-{i:03d}"],
                       "destination_groups": ["ANY"], "services": ["ANY"], "action": "ALLOW"}
                      for i in range(self.N)],
        }
        self.members = {g["id"]: [] for g in self.groups}
        self.members[f"g-{self.N - 1:03d}"] = [{"display_name": "web-01", "external_id": "5000-1"},
                                               {"display_name": "db-01", "external_id": "7000-1"}]

    async def send(self, prepared):
        path = prepared.url.split("https://nsx", 1)[1].split("?")[0]
        if path == G:
            return 200, demo_dryrun._paged(self.groups), {}
        if path == f"{P}/infra/domains/default/security-policies":
            return 200, demo_dryrun._paged(self.policies), {}
        for pid, rules in self.rules.items():
            if path == f"{P}/infra/domains/default/security-policies/{pid}/rules":
                return 200, demo_dryrun._paged(rules), {}
        for gid, vms in self.members.items():
            if path == f"{G}/{gid}/members/virtual-machines":
                return 200, demo_dryrun._paged(vms), {}
        return await super().send(prepared)


def service(fake):
    svc = demo_dryrun.build(cap=2800)
    svc.client = fake
    svc.nsx.client = fake                 # the pinned query paths read through NsxQuery
    return svc


class TestCapsAreSaidNotSwallowed(unittest.TestCase):

    def test_a_group_past_the_cap_is_announced_not_dropped(self):
        old = q.MAX_GROUPS
        q.MAX_GROUPS = 80
        try:
            out = ask(service(ManyGroups()), QUESTION)
        finally:
            q.MAX_GROUPS = old
        self.assertEqual(out["used"]["query"], "dfw_between", out)
        self.assertIn("규칙이 가리키는 그룹 85개 중 앞 80개만 봄", out["headline"])
        self.assertIn("걸리는 규칙이 더 있을 수 있음", out["headline"])
        # The "none" sentence may lead, but never stands alone.
        self.assertIn(" · ", out["headline"])

    def test_with_room_for_every_group_the_drop_is_found_in_category_order(self):
        old = q.MAX_GROUPS
        q.MAX_GROUPS = 200
        try:
            out = ask(service(ManyGroups()), QUESTION)
        finally:
            q.MAX_GROUPS = old
        self.assertIn("규칙 2개\n- L3 2개 (DROP/REJECT 1개)", out["headline"])
        self.assertNotIn("더 있을 수 있음", out["headline"])
        table = out["data"]["table"]
        rows = [line for line in table.split("\n") if line.startswith("| ") and "---" not in line][1:]
        # Emergency (sequence 500) comes before Application (sequence 20).
        self.assertTrue(rows[0].startswith("| Emergency | quarantine | 1 | block-last |"), rows[0])
        self.assertTrue(rows[1].startswith("| Application | app | 84 | allow-084 |"), rows[1])

    def test_a_policy_past_the_cap_is_announced(self):
        fake = ManyGroups()
        fake.policies = fake.policies + [
            {"id": f"p-{i}", "display_name": f"p-{i}", "category": "Application", "sequence_number": 100 + i}
            for i in range(45)]
        old = q.MAX_POLICIES
        q.MAX_POLICIES = 40
        try:
            out = ask(service(fake), QUESTION)
        finally:
            q.MAX_POLICIES = old
        self.assertIn("정책 47개 중 앞 40개만 봄", out["headline"])


class TestTheModelLiftsAName(unittest.TestCase):

    def test_a_vm_name_in_the_name_argument_does_not_filter_the_rules(self):
        # 157, 2026-10-20: with name="bvx-mcp" the rule rows were filtered by
        # that VM name and the answer was "'bvx-mcp' 이름의 규칙(은)는 없습니다".
        svc = demo_dryrun.build(cap=2800)
        for name in ("web-01", "db-01", "web-01, db-01"):
            out = slim_result(asyncio.run(svc.query(request=QUESTION, name=name, limit=50)))
            self.assertIn("규칙 1개\n- L3 1개 (DROP/REJECT 1개)", out["headline"], name)


class TestBultongAndTheArrow(unittest.TestCase):
    """Status deck Q15 (2026-11-23): "web-01↔db-01 불통, 방화벽 때문이야?" listed the policies, because 불통 and the
    arrow were not words for "cannot talk". The same two VMs asked with 통신 were already answered by the rules between them."""

    def route_of(self, question):
        svc = demo_dryrun.build(cap=2800)
        out = slim_result(asyncio.run(svc.query(request=question, limit=50)))
        return (out.get("used") or {}).get("query"), out

    def test_the_deck_sentence_and_its_forms_read_the_rules_between_the_two_vms(self):
        for question in ("web-01↔db-01 불통, 방화벽 때문이야?",
                         "web-01 과 db-01 불통 방화벽 때문이야?",
                         "web-01 <-> db-01 통신 불통 방화벽?",
                         "web-01 db-01 불통"):
            route, out = self.route_of(question)
            self.assertEqual(route, "dfw_between", question)
            self.assertIn("규칙 1개\n- L3 1개 (DROP/REJECT 1개)", out["headline"], question)

    def test_a_gateway_or_hosts_without_vms_are_not_taken_for_it(self):
        self.assertNotEqual(self.route_of("게이트웨이 불통 방화벽 때문이야?")[0], "dfw_between")
        self.assertNotEqual(self.route_of("esx08.rainbow.lab↔esx09.rainbow.lab 불통")[0], "dfw_between")


class TestPolicyOrder(unittest.TestCase):

    def test_category_then_sequence(self):
        pols = [{"category": "Application", "sequence_number": 1},
                {"category": "Emergency", "sequence_number": 900},
                {"category": "Infrastructure", "sequence_number": None},
                {"category": "Infrastructure", "sequence_number": 5},
                {"category": "Ethernet", "sequence_number": 3},
                {"category": "LocalGatewayRules", "sequence_number": 0}]
        order = [(p["category"], p["sequence_number"]) for p in sorted(pols, key=q._policy_order)]
        self.assertEqual(order, [("Ethernet", 3), ("Emergency", 900), ("Infrastructure", 5),
                                 ("Infrastructure", None), ("Application", 1), ("LocalGatewayRules", 0)])


if __name__ == "__main__":
    unittest.main()


class Showcase(ManyGroups):
    """159, issue #33: a group made as "DFW-test" and renamed "sc-src", a
    Default Layer2 ALLOW, and an L3 REJECT between the two VMs."""

    N = 2

    def __init__(self):
        super().__init__()
        self.groups = [{"id": "DFW-test", "display_name": "sc-src", "path": "/infra/domains/default/groups/DFW-test"},
                       {"id": "sc-dst", "display_name": "sc-dst", "path": "/infra/domains/default/groups/sc-dst"}]
        self.policies = [
            {"id": "l2", "display_name": "Default Layer2 Section", "category": "Ethernet", "sequence_number": 1},
            {"id": "show", "display_name": "sc-showcase", "category": "Application", "sequence_number": 10},
        ]
        self.rules = {
            "l2": [{"id": "l2r", "display_name": "Default Layer2 Rule", "sequence_number": 2147483647,
                    "source_groups": ["ANY"], "destination_groups": ["ANY"], "services": ["ANY"], "action": "ALLOW"}],
            "show": [{"id": "deny", "display_name": "sc-deny-http", "sequence_number": 1,
                      "source_groups": ["/infra/domains/default/groups/DFW-test"],
                      "destination_groups": ["/infra/domains/default/groups/sc-dst"],
                      "services": ["/infra/services/HTTP"], "action": "REJECT"}],
        }
        self.members = {"DFW-test": [{"display_name": "web-01", "external_id": "5000-1"}],
                        "sc-dst": [{"display_name": "db-01", "external_id": "7000-1"}]}


class TestIssue33(unittest.TestCase):

    def test_display_names_l2_last_and_no_stray_document(self):
        svc = service(Showcase())
        out = ask(svc, "web-01 과 db-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        table = out["data"]["table"]
        rows = table.split("\n")[2:]
        self.assertIn("| sc-src | sc-dst |", rows[0])             # the UI name, not the id
        self.assertNotIn("DFW-test", table)
        self.assertIn("REJECT", rows[0])                          # the L3 rule first
        self.assertTrue(rows[-1].startswith("| Ethernet (L2) |"), rows[-1])
        self.assertIn("L2(Ethernet) 1개 (DROP/REJECT 0개) -- L3 와 따로 평가", out["headline"])
        self.assertIn("L3 1개 (DROP/REJECT 1개)", out["headline"])
        self.assertEqual(out["next"], ["분산 방화벽 정책 목록 보여줘", "보안 그룹 목록 보여줘"])


class DfwOff(Showcase):
    """159, issue #33 item 4: cluster ks-mgmt-cl01 had the distributed
    firewall off; the rules were published but enforced nothing."""

    def __init__(self, global_on=True, cluster_off=True, placed=True):
        super().__init__()
        self.global_on, self.cluster_off, self.placed = global_on, cluster_off, placed

    async def send(self, prepared):
        path = prepared.url.split("https://nsx", 1)[1].split("?")[0]
        if path == f"{P}/infra/settings/firewall/security":
            return 200, {"enable_firewall": self.global_on}, {}
        if path == f"{P}/infra/settings/security/cluster-configs":
            return 200, demo_dryrun._paged([{"cluster": {"target_id": "vc-1:domain-c8"},
                                              "features": [{"feature": "DFW", "enabled": not self.cluster_off}]}]), {}
        if path.endswith("/fabric/compute-collections"):
            return 200, demo_dryrun._paged([{"external_id": "vc-1:domain-c8", "display_name": "ks-mgmt-cl01"}]), {}
        if path.endswith("/fabric/virtual-machines"):
            vms = [{"display_name": "web-01", "external_id": "5000-1", "host_id": "tn-esx09"},
                   {"display_name": "db-01", "external_id": "7000-1", "host_id": "tn-esx09"}]
            return 200, demo_dryrun._paged(vms), {}
        if path.endswith("/fabric/discovered-nodes"):
            nodes = [{"node_id": "tn-esx09", "parent_compute_collection": "vc-1:domain-c8"}] if self.placed else []
            return 200, demo_dryrun._paged(nodes), {}
        return await super().send(prepared)


class TestDfwSwitchedOff(unittest.TestCase):

    Q = "web-01 과 db-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘"

    def test_cluster_off_with_the_vms_on_it(self):
        out = ask(service(DfwOff()), self.Q)
        self.assertTrue(out["headline"].startswith(
            "클러스터 ks-mgmt-cl01 에서 분산 방화벽이 꺼져 있어 아래 규칙은 web-01 · db-01 에 적용되지 않습니다."),
            out["headline"])
        self.assertIn("REJECT", out["data"]["table"])               # the rules are still listed

    def test_cluster_off_but_the_vms_not_placed(self):
        out = ask(service(DfwOff(placed=False)), self.Q)
        self.assertTrue(out["headline"].startswith("분산 방화벽이 꺼진 클러스터가 있습니다(ks-mgmt-cl01)"),
                        out["headline"])

    def test_global_off(self):
        out = ask(service(DfwOff(global_on=False)), self.Q)
        self.assertTrue(out["headline"].startswith("분산 방화벽이 전역으로 꺼져 있어"), out["headline"])

    def test_on_says_nothing(self):
        out = ask(service(DfwOff(cluster_off=False)), self.Q)
        self.assertTrue(out["headline"].startswith("'web-01' 와 'db-01'"), out["headline"])


class TestTheHeadlineIsOneLinePerKind(unittest.TestCase):
    """159 11-23 (the deck's Q15 sentence): count, DROP/REJECT, how L3 is evaluated and where L2 went were one run-on
    sentence. One line for the count, then a line for each kind of rule, and the pair column is not called "hits"."""

    def test_the_count_then_one_line_for_l3_and_one_for_l2(self):
        out = ask(service(Showcase()), "web-01 과 db-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        self.assertEqual(out["headline"].split("\n"), [
            "'web-01' 와 'db-01' 에 걸리는 분산 방화벽 규칙 2개",
            "- L3 1개 (DROP/REJECT 1개) -- 평가 순서대로(카테고리 → 정책 → 규칙), 첫 매치가 결정",
            "- L2(Ethernet) 1개 (DROP/REJECT 0개) -- L3 와 따로 평가돼 표 아래쪽에"], out["headline"])

    def test_the_pair_column_is_not_called_hits(self):
        out = ask(service(Showcase()), "web-01 과 db-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        header = out["data"]["table"].split("\n")[0].lower()
        self.assertIn("| pair |", header)
        self.assertNotIn("hits", header)
        self.assertIn("web-01->db-01", out["data"]["table"])

    def test_a_cut_is_a_line_of_its_own_and_still_said(self):
        old = q.MAX_POLICIES
        q.MAX_POLICIES = 1
        try:
            out = ask(service(Showcase()), "web-01 과 db-01 이 통신이 안 되는데 방화벽 규칙 때문인지 확인해줘")
        finally:
            q.MAX_POLICIES = old
        lines = out["headline"].split("\n")
        self.assertEqual(lines[0], "'web-01' 와 'db-01' 에 걸리는 분산 방화벽 규칙 1개", out["headline"])
        # Only the L2 policy was read (Ethernet comes first): L3 says what it did not read, not none.
        self.assertEqual(lines[1], "- L3 는 읽은 범위에 걸리는 규칙이 없습니다", out["headline"])
        self.assertTrue(lines[-1].startswith("- 정책 2개 중 앞 1개만 봄"), out["headline"])
        self.assertTrue(lines[-1].endswith("걸리는 규칙이 더 있을 수 있음"), out["headline"])
