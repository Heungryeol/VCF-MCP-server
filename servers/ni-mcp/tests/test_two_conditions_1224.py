"""Two conditions in one question: neither is dropped without a word (12-24, after two of Codex's findings of the same kind).

Each condition is cut by or said, and either way it stands in the first line. Every pair is asked of the list of flows, the ranking and the
list of problems.
Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_two_conditions_1224
"""
import itertools
import unittest

import test_flow_1224 as F
import test_put_aside_1170 as P

# what stands in front of the noun, what stands behind it, what the first line has to say
FLOWS = {"peer": ("과 db-01", "", "db-01"), "vm out": ("", "app-01 빼고", r"app-01[^,]*(?:제외|을)"), "ip out": ("", "10.0.0.21 빼고", r"10\.0\.0\.21[^,]*(?:제외|을)"),
         "period": ("지난주", "", "지난주"), "period out": ("", "오늘 말고", r"'오늘' 은\(는\) 빼지|지난주"), "port": ("443 포트", "", "포트 443 만"), "ports": ("443 포트와 80 포트", "", "443·80"),
         "port out": ("", "3306 포트 빼고", "포트 3306 을"), "blocked": ("차단된", "", "차단된 조건|차단된·|·차단된"), "one way": ("나간", "", "방향"), "protocol": ("TCP", "", "TCP")}
RANK = {**{k: v for k, v in FLOWS.items() if k != "peer"}, "with": ("web-01 과", "", "web-01 와"), "port": ("443 포트로", "", "포트 443 만"), "ports": ("443 포트와 80 포트로", "", "443·80")}
PROBLEMS = {"name": ("esx08", "", "esx08"), "names": ("esx08 이랑 esx09", "", "esx08·esx09|esx09' 은|esx09 제외"), "name out": ("", "esx09 빼고", r"esx09[^,]*(?:제외|을|\(으\)|없음)"), "topic": ("BGP", "", "BGP"),
            "topics": ("BGP 와 MTU", "", "BGP·MTU"), "topic out": ("", "포트 다운 빼고", "포트 다운[^,]*(?:제외|을)|인 것만"), "severity": ("심각한", "", "심각만"), "severities": ("심각과 경고", "", "심각·경고만"),
            "severity out": ("", "경고 빼고", "경고[^,]*제외|심각만|심각·경고만|경고를"), "closed": ("닫힌", "", "닫힌 것"), "both states": ("열린 것과 닫힌", "", "열린 것과 닫힌"), "closed out": ("", "닫힌 거 빼고", "닫힌 것"),
            "period": ("이번 주", "", "이번 주"), "period out": ("", "오늘 말고", "오늘' 은"), "port": ("443 포트", "", "포트 443"), "unknown out": ("", "호스트 다운 빼고", "호스트 다운' 은")}
ONE_OF = ({"port", "ports"}, {"topic", "topics"}, {"severity", "severities"}, {"name", "names"}, {"closed", "both states"})


def pairs(conditions):
    for c in [(x,) for x in conditions] + list(itertools.combinations(conditions, 2)):
        if not any(one <= set(c) for one in ONE_OF):
            yield c, [conditions[x][0] for x in c if conditions[x][0]], [conditions[x][1] for x in c if conditions[x][1]]


class TestNoneIsDropped(P.AtNoonOnAWednesday):
    def check(self, conditions, c, q, reply):
        head = reply.split("\n")[0]
        for x in c:
            self.assertRegex(head, conditions[x][2], (q, x))

    def test_flows(self):
        for c, front, behind in pairs(FLOWS):
            front.sort(key=lambda x: not x.startswith("과"))
            q = " ".join(["web-01", *front, "통신", *behind, "보여줘"])
            for name in ("", "web-01"):
                self.check(FLOWS, c, q, F.ask(q, name)["reply"])

    def test_the_ranking(self):
        for c, front, behind in pairs(RANK):
            front.sort(key=lambda x: x != "web-01 과")
            q = " ".join([*behind, *front, "많이 통신한 VM"])
            self.check(RANK, c, q, F.ask(q, groups=F.GROUPS)["reply"])

    def test_problems(self):
        bodies = P.ents(("p1", "p2", "b1", "s1"), hosts=True)
        bodies["s1"]["name"] = "MTUMismatchEvent"
        for c, front, behind in pairs(PROBLEMS):
            q = " ".join(["NI", *behind, *front, "문제 보여줘"])
            for name in ("", "esx08") if {"name", "names"} & set(c) else ("",):
                self.check(PROBLEMS, c, q, P.ask(q, bodies=bodies, name=name)["reply"])


class TestTwoOfOneKind(P.AtNoonOnAWednesday):
    def test_both_are_in_the_list(self):
        bodies = P.ents(("p1", "p2", "b1", "s1"), hosts=True)
        bodies["s1"]["name"] = "MTUMismatchEvent"
        for q, name, count in (("NI BGP 와 MTU 문제", "", 2), ("NI 심각과 경고 문제", "", 4), ("NI esx08 이랑 esx09 문제", "esx08", 4), ("NI esx08 이랑 esx09 문제", "", 4)):
            self.assertEqual(P.ask(q, bodies=bodies, name=name)["count"], count, q)
        bodies["b1"]["severity"] = "MODERATE"
        out = P.ask("NI 심각과 경고 문제", bodies=bodies)
        self.assertEqual(out["count"], 3)

    def test_a_name_that_came_as_an_id_may_be_the_one(self):
        bodies = P.ents(("p1", "p2", "b1", "s1"), hosts=True)
        bodies["b1"]["anchor_entities"] = [{"entity_id": "12475:801:85", "entity_type": "Host"}]
        for q, name, said in (("NI esx08 빼고 문제", "", "esx08 이(가) 남아"), ("NI esx08 문제", "esx08", "esx08 의 것이 빠져"), ("NI esx08 문제", "", "esx08 의 것이 빠져")):
            self.assertIn(f"대상 이름을 읽지 못한 문제 1건이 있어 {said} 있을 수 있습니다", P.ask(q, bodies=bodies, name=name)["reply"].split("\n")[0], q)

    def test_words_against_the_name_and_states_of_it(self):
        bodies = P.ents(("p1", "p2", "b1", "s1"), hosts=True)
        for w in ("은 볼 필요 없어", "은 스킵하고", "은 제끼고", "은 접어두고", "은 논외로", "은 열외"):
            out = P.ask(f"NI esx08 {w} 문제 보여줘", bodies=bodies, name="esx08")
            self.assertIn("못했습니다", out["reply"].split("\n")[0], w)
            self.assertEqual(out["count"], 4, w)
        for w in ("에서 수집되지 않는", "이 안 보이는", "이 안 나오는"):
            for name in ("", "esx08"):
                self.assertRegex(P.ask(f"NI esx08 {w} 문제", bodies=bodies, name=name)["reply"].split("\n")[0], "esx08' (?:인|가 든) 것만", w)

    def test_ports(self):
        for q, want in (("443 포트와 80 포트", ["443", "80"]), ("443 포트 통신 app-01 빼고", ["443"]), ("3306 포트 빼고 443 포트", ["443"]), ("except port 443", []), ("443 포트 말고도", []), ("Ethernet1/1 포트 다운", [])):
            self.assertEqual(F.S.ports_of(q, "app-01"), want, q)


if __name__ == "__main__":
    unittest.main()
