"""158, 12-28: every firewall policy said 0 rules (the list was read without include_rule_count) and every gateway policy
said "DFW" (NSX keeps the gateway on the policy's rules, not on the policy).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_policy_rule_count_1228
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                        # noqa: E402
from nsx_mcp.shape import apply_sort_top                  # noqa: E402
from nsx_mcp.tools import slim_result                     # noqa: E402

P = "/policy/api/v1/infra"
DFW = f"{P}/domains/default/security-policies"
GW = f"{P}/domains/default/gateway-policies"
# The lab's shapes: no scope on a default gateway policy, the gateway's path on its one rule.
GATEWAY_POLICIES = [
    {"id": "Policy_Default_Infra-tier1-t1-avi-mgmt", "display_name": "Policy_Default_Infra-tier1-t1-avi-mgmt",
     "category": "Default", "sequence_number": 90999999, "rule_count": 1},
    {"id": "Policy_Default_Infra-tier0-gw", "display_name": "Policy_Default_Infra-tier0-gw",
     "category": "Default", "sequence_number": 90999999, "rule_count": 2},
    {"id": "empty", "display_name": "empty", "category": "LocalGatewayRules", "sequence_number": 5, "rule_count": 0}]
GATEWAY_RULES = {
    "Policy_Default_Infra-tier1-t1-avi-mgmt": [{"id": "r", "scope": ["/infra/tier-1s/8f1c-uuid"]}],
    "Policy_Default_Infra-tier0-gw": [{"id": "r1", "scope": ["/infra/tier-0s/gw"]},
                                      {"id": "r2", "scope": ["/infra/tier-0s/gw/locale-services/default/interfaces/up-1"]}]}


def many(count, rules, told=1):
    """`count` default gateway policies; `rules(i)` answers the rules of the i-th."""
    policies = [{"id": f"Policy_Default_Infra-tier1-t1-{i:03}", "display_name": f"Policy_Default_Infra-tier1-t1-{i:03}",
                 "category": "Default", "sequence_number": 90999999, "rule_count": told} for i in range(count)]
    return {GW: (200, {"results": policies}), **{f"{GW}/{p['id']}/rules": rules(i) for i, p in enumerate(policies)}}


def on_its_own(i):
    return 200, {"results": [{"id": "r", "scope": [f"/infra/tier-1s/t1-{i:03}"]}]}


def talk(questions, answers, cap=1500, refuse_count=False, **kw):
    """(the answers, the rule reads each question cost)."""
    svc = demo_dryrun.build(cap)
    real = demo_dryrun.FakeNsx.send
    outs, reads = [], []

    async def send(this, prepared):
        path = prepared.url.split("https://nsx", 1)[1].split("?")[0]
        reads[-1] += [path] if path.startswith(GW + "/") else []
        if refuse_count and "include_rule_count" in (prepared.query or {}):
            return 400, {"error_message": "Unrecognized request parameter"}, {}
        if path in answers:
            return (*answers[path], {})
        return await real(this, prepared)
    demo_dryrun.FakeNsx.send = send
    try:
        for q in questions:
            reads.append([])
            outs.append(slim_result(asyncio.run(svc.query(request=q, limit=15, **kw))))
    finally:
        demo_dryrun.FakeNsx.send = real
    return outs, [len(r) for r in reads]


def table(out):
    return [[c.strip() for c in line.strip("| ").split(" | ")] for line in out["data"]["table"].split("\n")[2:]]


def asked(question, answers=None, counts=True, **kw):
    """The answer over the lab's policies; `answers` replaces what a path gives, `counts` False is a manager that never
    fills rule_count."""
    svc = demo_dryrun.build(1500)
    real = demo_dryrun.FakeNsx.send
    sent = []

    async def send(this, prepared):
        path = prepared.url.split("https://nsx", 1)[1].split("?")[0]
        sent.append((path, dict(prepared.query or {})))
        if path in (answers or {}):
            return (*answers[path], {})
        if path == GW:
            told = counts and (prepared.query or {}).get("include_rule_count") == "true"
            return 200, {"results": [dict(r) if told else {k: v for k, v in r.items() if k != "rule_count"}
                                     for r in GATEWAY_POLICIES]}, {}
        if path == f"{P}/tier-1s":
            return 200, {"results": [{"id": "8f1c-uuid", "display_name": "t1-avi-mgmt"}]}, {}
        for pid, rules in GATEWAY_RULES.items():
            if path == f"{GW}/{pid}/rules":
                return 200, {"results": rules}, {}
        if path == f"{GW}/empty/rules":
            return 200, {"results": []}, {}
        if path == DFW and not counts:
            return 200, {"results": [{"id": "p", "display_name": "p", "category": "Application", "scope": ["ANY"]}]}, {}
        return await real(this, prepared)
    demo_dryrun.FakeNsx.send = send
    try:
        return slim_result(asyncio.run(svc.query(request=question, limit=15, **kw))), sent
    finally:
        demo_dryrun.FakeNsx.send = real


class TestRuleCount(unittest.TestCase):

    def test_the_lists_are_read_with_the_rule_count(self):
        for q, path in (("분산 방화벽 정책 목록 보여줘", DFW), ("Application 카테고리 정책만 보여줘", DFW),
                        ("게이트웨이 방화벽 정책 보여줘", GW)):
            _, sent = asked(q)
            self.assertIn((path, {"include_rule_count": "true"}), sent, q)

    def test_the_count_is_shown(self):
        out, _ = asked("분산 방화벽 정책 목록 보여줘")
        self.assertIn("| app-3tier | Application | 4 |", out["data"]["table"])

    def test_a_count_nsx_did_not_give_is_not_zero(self):
        out, _ = asked("분산 방화벽 정책 목록 보여줘", counts=False)
        self.assertIn("| p | Application | - |", out["data"]["table"])

    def test_the_most_rules_first_leaves_the_untold_last(self):
        rows = [{"rules": "-"}, {"rules": 2}, {"rules": 0}, {"rules": 9}]
        self.assertEqual([r["rules"] for r in apply_sort_top(rows, "rules desc", 0)], [9, 2, 0, "-"])
        self.assertEqual([r["rules"] for r in apply_sort_top(rows, "rules asc", 0)], [0, 2, 9, "-"])


class TestGatewayPolicyScope(unittest.TestCase):

    def test_the_gateway_of_its_rules_is_named(self):
        out, sent = asked("게이트웨이 방화벽 정책 보여줘")
        table = out["data"]["table"]
        self.assertIn("| Policy_Default_Infra-tier1-t1-avi-mgmt | Default | 1 | 90999999 | t1-avi-mgmt |", table)
        self.assertIn("| Policy_Default_Infra-tier0-gw | Default | 2 | 90999999 | gw, gw/up-1 |", table)
        self.assertIn("| empty | LocalGatewayRules | 0 | 5 | - |", table)
        self.assertNotIn("DFW", table)
        self.assertNotIn(f"{GW}/empty/rules", [p for p, _ in sent])
        self.assertIn("전체 3개입니다.", out["headline"])

    def test_without_rule_count_the_rules_read_are_counted(self):
        out, _ = asked("게이트웨이 방화벽 정책 보여줘", counts=False)
        self.assertIn("| Policy_Default_Infra-tier0-gw | Default | 2 |", out["data"]["table"])
        self.assertIn("| empty | LocalGatewayRules | 0 |", out["data"]["table"])

    def test_rules_that_cannot_be_read_are_said(self):
        bad = f"{GW}/Policy_Default_Infra-tier0-gw/rules"
        out, _ = asked("게이트웨이 방화벽 정책 보여줘", {bad: (500, {"error_message": "busy"})})
        self.assertIn("| Policy_Default_Infra-tier0-gw | Default | 2 | 90999999 | 읽지 못함 |", out["data"]["table"])
        self.assertIn("적용 게이트웨이를 모르는 정책: Policy_Default_Infra-tier0-gw", out["headline"])
        self.assertIn("| t1-avi-mgmt |", out["data"]["table"])

    def test_gateway_names_that_cannot_be_read_leave_the_id(self):
        out, _ = asked("게이트웨이 방화벽 정책 보여줘", {f"{P}/tier-1s": (403, {})})
        self.assertIn("| 8f1c-uuid |", out["data"]["table"])

    def test_a_named_policy_keeps_its_count_sentence(self):
        out, _ = asked("게이트웨이 방화벽 정책 보여줘", name="Policy_Default_Infra-tier1-t1-avi-mgmt")
        self.assertIn("전체 3개 중 1개가 해당합니다.", out["headline"])
        self.assertIn("| t1-avi-mgmt |", out["data"]["table"])


class TestWhatIsRead(unittest.TestCase):
    Q = "게이트웨이 방화벽 정책 보여줘"

    def test_a_manager_that_refuses_the_flag_still_lists(self):
        (dfw,), _ = talk(["분산 방화벽 정책 목록 보여줘"], {}, refuse_count=True)
        self.assertIn("전체 3개입니다.", dfw["headline"])
        self.assertIn("HTTP 400", dfw["headline"])
        self.assertTrue(all(r[2] == "-" for r in table(dfw)))
        (gw,), _ = talk([self.Q], many(3, on_its_own, told=None), refuse_count=True)
        self.assertEqual([(r[2], r[4]) for r in table(gw)], [("1", "t1-000"), ("1", "t1-001"), ("1", "t1-002")])
        self.assertNotIn("HTTP 400", gw["headline"])              # counted from the rules: nothing is missing

    def test_a_list_that_is_refused_twice_is_the_refusal(self):
        (out,), _ = talk([self.Q], {GW: (400, {"error_message": "bad"})})
        self.assertEqual(out["error"], "nsx_request_failed")

    def test_only_the_rows_shown_are_read(self):
        (first, rest), reads = talk([self.Q, "나머지 보여줘"], many(150, on_its_own))
        self.assertLessEqual(max(reads), 15)
        for out, start in ((first, 0), (rest, len(table(first)))):
            self.assertEqual(out["data"]["columns"][:3], ["name", "category", "rules"])
            for i, r in enumerate(table(out), start):
                self.assertEqual((r[0][-3:], r[2], r[-1]), (f"{i:03}", "1", f"t1-{i:03}"))
        _, reads = talk([self.Q], many(150, on_its_own), name="Policy_Default_Infra-tier1-t1-140")
        self.assertEqual(reads, [1])
        _, reads = talk([self.Q], many(150, on_its_own), top=3)
        self.assertEqual(reads, [3])

    def test_an_order_by_gateway_reads_them_first(self):
        (out,), reads = talk([self.Q], many(20, on_its_own), sort="applied_to desc")
        self.assertEqual((reads, table(out)[0][-1]), ([20], "t1-019"))

    def test_an_order_by_a_count_nsx_did_not_give_reads_them_first(self):
        (out,), reads = talk([self.Q], many(20, lambda i: (200, {"results": [{"scope": ["/infra/tier-1s/t"]}] * (i + 1)}), told=None),
                             sort="rules desc")
        self.assertEqual((reads, table(out)[0][2]), ([20], "20"))

    def test_the_reads_stop(self):
        for status, most in ((403, 1), (504, 7)):
            (out,), reads = talk([self.Q], many(30, lambda i: (status, {})))
            self.assertLessEqual(reads[0], most, status)
            self.assertIn(f"(HTTP {status})", out["headline"])
            self.assertIn("개는 묻지 않음", out["headline"])
            self.assertIn("읽지 못함", {r[-1] for r in table(out)})

    def test_slow_ones_apart_do_not_stop_the_rest(self):
        (out,), reads = talk([self.Q], many(15, lambda i: (504, {}) if i in (0, 8) else on_its_own(i)))
        self.assertEqual(reads, [15])
        self.assertNotIn("묻지 않음", out["headline"])

    def test_a_policys_own_fault_does_not_stop_the_rest(self):
        for status in (404, 500):
            (out,), reads = talk([self.Q], many(15, lambda i: (status, {}) if i < 3 else on_its_own(i)))
            self.assertEqual(reads, [15], status)

    def test_a_later_page_says_what_it_could_not_read(self):
        (first, rest), _ = talk([self.Q, "나머지 보여줘"], many(30, lambda i: (404, {}) if i == 16 else on_its_own(i)), cap=2800)
        self.assertNotIn("읽지 못해", first["headline"])
        self.assertIn("Policy_Default_Infra-tier1-t1-016(HTTP 404)", rest["headline"])

    def test_the_second_time_out_in_a_row_ends_the_reads(self):
        # The first goes alone; of the six side by side the one after it is the second in a row, and what had not gone out stays in.
        (out,), reads = talk([self.Q], many(15, lambda i: (504, {})))
        self.assertLessEqual(reads[0], 7)
        (out,), reads = talk([self.Q], many(15, lambda i: (504, {}) if i < 2 else on_its_own(i)))
        self.assertLess(reads[0], 15)
        self.assertTrue(table(out)[0][-1] == "읽지 못함" and table(out)[-1][-1] == "읽지 않음", table(out))

    def test_the_sixth_time_out_in_any_order_ends_them(self):
        (_,), reads = talk([self.Q], many(20, lambda i: (504, {}) if i % 2 == 0 else on_its_own(i)), sort="applied_to")
        self.assertLess(reads[0], 20)

    def test_what_ended_the_reads_is_said_first(self):
        (out,), _ = talk([self.Q], many(15, lambda i: (404, {}) if i == 0 else (403, {}) if i == 1 else on_its_own(i)))
        self.assertIn("정책: Policy_Default_Infra-tier1-t1-001(HTTP 403)에서 멈춤", out["headline"])

    def test_an_order_by_gateway_has_a_bound(self):
        (out,), reads = talk([self.Q], many(130, on_its_own), sort="applied_to")
        self.assertEqual(reads, [120])
        self.assertIn("10개는 묻지 않음", out["headline"])

    def test_rows_read_and_not_shown_are_not_read_again(self):
        (first, _), reads = talk([self.Q, "나머지 보여줘"], many(30, on_its_own))
        self.assertLess(len(table(first)), 15)
        self.assertEqual(sum(reads), 15 + len(table(first)))          # the second page's fifteen, less those read before

    def test_a_policy_that_names_its_gateway_is_not_read(self):
        one = {"id": "p", "display_name": "p", "category": "C", "rule_count": 2, "scope": ["/infra/tier-1s/t1-x", "/infra/tier-1s/t1-x"]}
        (out,), reads = talk([self.Q], {GW: (200, {"results": [one]})})
        self.assertEqual((reads, table(out)[0][-1]), ([0], "t1-x"))

    def test_one_gateway_under_two_paths_is_said_once(self):
        paths = ["/infra/tier-1s/t1-x", "/global-infra/tier-1s/t1-x"]
        (out,), _ = talk([self.Q], many(1, lambda i: (200, {"results": [{"scope": paths}]})))
        self.assertEqual(table(out)[0][-1], "t1-x")

    def test_rules_in_the_record_are_counted(self):
        one = {"id": "p", "display_name": "p", "category": "Application", "rules": [{}, {}]}
        (out,), _ = talk(["분산 방화벽 정책 목록 보여줘"], {DFW: (200, {"results": [one]})})
        self.assertEqual(table(out)[0][2], "2")

    def test_a_long_dfw_list_keeps_the_count_and_a_chosen_column_list_is_kept(self):
        long = {DFW: (200, {"results": [{"id": f"p{i}", "display_name": f"policy-of-a-long-name-for-team-{i:03}", "category": "Application",
                                         "rule_count": i, "sequence_number": 10, "scope": ["/infra/domains/default/groups/a-long-group"]}
                                        for i in range(40)]})}
        (out,), _ = talk(["분산 방화벽 정책 목록 보여줘"], long)
        self.assertEqual(out["data"]["columns"], ["name", "category", "rules", "applied_to"])
        (out,), _ = talk([self.Q], many(40, on_its_own), select="name,sequence,category,rules,applied_to")
        self.assertEqual(out["data"]["columns"][:2], ["name", "sequence"])

    def test_the_next_answer_does_not_carry_it(self):
        (_, other), _ = talk([self.Q, "분산 방화벽 정책 목록 보여줘"], many(3, lambda i: (404, {})))
        self.assertNotIn("읽지 못해", other["headline"])

    def test_many_places_are_cut_with_their_number(self):
        ups = [f"/infra/tier-0s/gw/locale-services/default/interfaces/up-{j}" for j in range(9)]
        (out,), _ = talk([self.Q], many(1, lambda i: (200, {"results": [{"scope": ups}]})))
        self.assertEqual(table(out)[0][-1], "gw/up-0, gw/up-1, gw/up-2, gw/up-3 외 5")


if __name__ == "__main__":
    unittest.main()
