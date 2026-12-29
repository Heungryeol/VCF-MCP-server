"""Flows with an end to leave out or an address on the other end, and the VMs that talked the most (12-24).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_flow_1224
The groupby answer is the documented shape (API guide "Group By", KB 398236); no real appliance has been asked yet.
"""
import json
import unittest

import httpx
import test_ni as T
from ni_mcp import flowrank
from ni_mcp import service as S

FLOWS = {"f1": ("web-01", "10.0.0.11", "db-01", "10.0.0.21", "3306"), "f2": ("web-01", "10.0.0.11", "", "10.0.0.5", "443"),
         "f3": ("app-01", "10.0.0.31", "web-01", "10.0.0.11", "8080"), "f4": ("db-01", "10.0.0.21", "web-01", "10.0.0.11", "22")}
ENTS = {i: {"name": f"{si}({s}) -> {di}({d}) [port:{p}]", "port": {"display": p}, "protocol": "TCP"} for i, (s, si, d, di, p) in FLOWS.items()}


def matches(flow, flt):
    """The filter forms the server sends: "(a and b) or (c and d)" and "a or b"."""
    s, si, d, di, p = flow
    have = {"source_vm.name": s, "source_ip.ip_address": si, "destination_vm.name": d, "destination_ip.ip_address": di, "port": p}
    return any(all(have[c.split(" = ")[0].strip("( ")] == c.split(" = ")[1].strip("') ") for c in part.split(" and ")) for part in flt.split(" or "))


def ask(question, name="", peer="", refuse=lambda flt: False, total=None, groups=None, status=400, log=None, names=None):
    log = log if log is not None else []

    def search(body):
        got = [i for i, f in FLOWS.items() if matches(f, body["filter"])]
        return got, (total or {}).get(body["filter"], len(got))
    inner = T.appliance(log, search=search, ents=ENTS)

    def handle(req):
        body = json.loads(req.content or b"{}")
        if req.url.path == "/api/ni/search" and refuse(body["filter"]):
            return httpx.Response(400, json={"message": "Search request validation failed."})
        if req.url.path == "/api/ni/search/groupby":
            log.append((req.method, req.url.path, {}, body))
            answer = (groups or {}).get(body["group_by"][0])
            if callable(answer):
                answer = answer(body)
            return httpx.Response(200, json=answer) if answer else httpx.Response(status, json={"message": "Unknown property"})
        if req.url.path == "/api/ni/entities/names" and names:
            return httpx.Response(200, json={"entities": [{"entity_id": x["entity_id"], "name": names[x["entity_id"]]} for x in body["entities"] if x["entity_id"] in names]})
        return inner.handler(req)
    config = T.Config(host="ni.example", user="u", password="pw")
    return T.run(S.NiService(config, T.NiClient(config, transport=httpx.MockTransport(handle))).query(question, name=name, peer=peer))


def grouped(pairs, **more):
    return dict({"results": [{"bucket": [{"value": w}], "count": 1, "aggregations": [{"field": flowrank.BYTES, "aggregation_type": "SUM", "value": n}]}
                             for w, n in pairs], "total_bucket": {"value": len(pairs), "is_approx": False}}, **more)


GROUPS = {"source_vm": grouped([("web-01", 5e9), ("db-01", 1e9), (None, 9e9)]), "destination_vm": grouped([("db-01", 7e9), ("app-01", 2e6)])}


class TestAnEndLeftOut(unittest.TestCase):
    def test_left_out_and_counted(self):
        for q, name, peer in (("web-01 통신 db-01 빼고", "web-01", ""), ("web-01 통신 db-01 빼고 보여줘", "", ""), ("web-01 통신 db-01 빼고", "web-01", "db-01"),
                              ("web-01 통신 중에 db-01 이랑 한 거 빼고", "web-01", ""), ("web-01 flows except db-01", "web-01", ""),
                              ("db-01 말고 web-01 통신", "", "")):
            out = ask(q, name, peer)
            self.assertIn("db-01 제외 — 뺀 것 2건", out["reply"].split("\n")[0], q)
            self.assertNotIn("(db-01)", out["reply"], q)
            self.assertEqual(out["count"], 2, q)
        out = ask("web-01 통신 10.0.0.5 말고", "web-01")
        self.assertIn("10.0.0.5 제외 — 뺀 것 1건", out["reply"])
        self.assertNotIn("[port:443]", out["reply"])

    def test_kept_beside_the_others(self):
        for q in ("web-01 통신 db-01 말고도 보여줘", "web-01 통신 db-01 빼지 말고 보여줘"):
            self.assertEqual(ask(q, "web-01")["count"], 4, q)

    def test_between_two_vms(self):
        # Codex P2: with another end asked for, what was to be left out was dropped without a word.
        out = ask("web-01 과 db-01 통신 10.0.0.21 빼고", "web-01", "db-01")
        self.assertIn("web-01 ↔ db-01, 10.0.0.21 제외 — 뺀 것 2건", out["reply"].split("\n")[0])
        self.assertEqual(out["count"], 0)
        out = ask("web-01 과 db-01 통신 app-01 빼고", "web-01", "db-01")
        self.assertIn("app-01 제외 — 뺀 것 0건", out["reply"].split("\n")[0])                      # counted between the two
        self.assertEqual(out["count"], 2)
        head = ask("web-01 과 db-01 통신 10.0.0.21 빼고", "web-01", "db-01", refuse=lambda flt: "ip_address" in flt)["reply"].split("\n")[0]
        self.assertIn("10.0.0.21 을(를) 빼지 못했습니다", head)

    def test_beside_a_port(self):
        for q, said, count in (("web-01 3306 포트 통신 db-01 빼고", "db-01 제외 — 뺀 것 1건", 0), ("web-01 443 포트 통신 app-01 빼고", "포트 443 만", 1),
                               ("web-01 443 포트와 8080 포트 통신", "포트 443·8080 만", 2), ("web-01 443 포트 통신 3306 포트 빼고", "포트 443 만", 1)):
            out = ask(q, "web-01")
            self.assertIn(said, out["reply"].split("\n")[0], q)
            self.assertEqual(out["count"], count, q)
        head = ask("web-01 3306 포트 통신 db-01 빼고", "web-01", refuse=lambda flt: "port" in flt)["reply"].split("\n")[0]
        self.assertIn("db-01 제외 — 뺀 것 모든 포트에서 2건", head)

    def test_what_could_not_be_left_out_is_said(self):
        out = ask("web-01 통신 db-01 빼고", "web-01", refuse=lambda flt: "db-01" in flt)
        self.assertIn("db-01 을(를) 빼지 못했습니다", out["reply"].split("\n")[0])
        self.assertEqual(out["count"], 4)
        pair = S._flow_filter("web-01", ("db-01",))
        out = ask("web-01 통신 db-01 빼고", "web-01", total={pair: 150, S._flow_filter("web-01"): 400})
        self.assertIn("150건 중 2건만 확인해 뺐습니다", out["reply"].split("\n")[0])
        self.assertIn("포트 3306 을(를) 빼지 못했습니다", ask("web-01 통신 3306 포트 말고", "web-01")["reply"].split("\n")[0])
        self.assertIn("db-01 을(를) 빼지 못했습니다", ask("web-01 통신 db-01 관련 백업은 빼고", "web-01")["reply"])


class TestTheOtherEnd(unittest.TestCase):
    def test_an_address(self):
        for q, name, peer in (("web-01 이 10.0.0.5 와 통신했어?", "web-01", ""), ("web-01 이 10.0.0.5와 통신했어?", "", ""), ("통신 확인", "web-01", "10.0.0.5")):
            out = ask(q, name, peer)
            self.assertIn("web-01 ↔ 10.0.0.5", out["reply"].split("\n")[0], q)
            self.assertEqual(out["count"], 1, q)
            self.assertIn("[port:443]", out["reply"], q)
        self.assertEqual(ask("10.0.0.5 통신 보여줘")["count"], 1)
        self.assertEqual(ask("web-01(10.0.0.11) 통신 보여줘", "web-01")["count"], 4)

    def test_none_recorded_is_not_no_traffic(self):
        out = ask("web-01 이 10.0.0.99 와 통신했어?", "web-01")
        self.assertEqual(out["count"], 0)
        self.assertIn("통신이 없었다는 뜻은 아닙니다", out["reply"])

    def test_an_address_the_appliance_does_not_filter_by(self):
        out = ask("web-01 이 10.0.0.5 와 통신했어?", "web-01", refuse=lambda flt: "ip_address" in flt)
        self.assertIn("10.0.0.5 (으)로 거르지 못했습니다", out["reply"].split("\n")[0])
        self.assertNotIn("↔", out["reply"].split("\n")[0])
        self.assertEqual(out["count"], 4)
        self.assertIn("대역 10.0.0.0/24 (으)로 거르지 못했습니다", ask("web-01 이 10.0.0.0/24 와 통신했어?", "web-01")["reply"])

    def test_a_word_that_is_no_vm_hides_nothing(self):
        out = ask("ks-mgmt-cl01 의 web-01 통신", "web-01")
        self.assertIn("거르지 않은 web-01 의 모든 통신", out["reply"].split("\n")[0])
        self.assertEqual(out["count"], 4)
        self.assertIn("web-01 ↔ db-01", ask("web-01 과 db-01 통신 보여줘", "web-01")["reply"])


class TestTheMostTraffic(unittest.TestCase):
    def test_the_ranking(self):
        log = []
        out = ask("지난주 많이 통신한 VM", groups=GROUPS, log=log)
        self.assertRegex(out["reply"].split("\n")[0], r"VM 통신량 순위 — 지난주 \d\d-\d\d\(월\)~\d\d-\d\d\(일\)")
        self.assertIn("| 1 | db-01 | 8.0 GB | 1.0 GB | 7.0 GB |\n| 2 | web-01 | 5.0 GB | 5.0 GB | 0 B |\n| 3 | app-01 | 2.0 MB | 0 B | 2.0 MB |", out["reply"])
        bodies = [b for _m, p, _h, b in log if p == "/api/ni/search/groupby"]
        self.assertEqual([b["group_by"] for b in bodies], [["source_vm"], ["destination_vm"]])
        self.assertEqual(bodies[0]["time_range"]["end_time"] - bodies[0]["time_range"]["start_time"], 7 * 86400)
        self.assertEqual(bodies[0]["sort_by"][0]["order"], "DESC")
        for q in ("트래픽 많은 VM", "통신량 순위 보여줘", "top 5 talkers traffic", "트래픽 상위 10개 VM"):
            self.assertIn("| 1 | db-01 |", ask(q, groups=GROUPS)["reply"], q)
        self.assertNotIn("app-01", ask("트래픽 상위 2개 VM", groups=GROUPS)["reply"])

    def test_the_ones_a_vm_talked_with_and_one_left_out(self):
        log = []
        out = ask("web-01 과 가장 많이 통신한 VM", "web-01", groups=GROUPS, log=log)
        self.assertIn("web-01 와 통신한 VM 통신량 순위", out["reply"])
        self.assertEqual([b["filter"] for _m, p, _h, b in log if p.endswith("groupby")], ["destination_vm.name = 'web-01'", "source_vm.name = 'web-01'"])
        reply = ask("db-01 빼고 트래픽 많은 VM", groups=GROUPS)["reply"]
        self.assertIn("db-01 제외 — 뺀 것 1대", reply)
        self.assertIn("| 1 | web-01 |", reply)
        self.assertIn("web-01 의 송수신", ask("web-01 통신 많아?", "web-01", groups=GROUPS)["reply"])

    def test_a_list_that_was_cut_is_no_zero(self):
        cut = dict(GROUPS, destination_vm=grouped([("db-01", 7e9)], total_bucket={"value": 900}))
        reply = ask("트래픽 많은 VM", groups=cut)["reply"]
        self.assertIn("| web-01 | 5.0 GB 이상 | 5.0 GB | 1개 밖 |", reply)
        self.assertIn("은 0 이 아니라", reply)

    def test_two_vms_of_one_name_are_two_rows(self):
        # Codex P2: summed by the name they were shown under, so one's traffic replaced or joined the other's.
        ids = {"12475:1:111": "web-01", "12475:1:222": "web-01", "12475:1:333": "db-01"}
        groups = {"source_vm": grouped([("12475:1:111", 5e9), ("12475:1:222", 3e9)]), "destination_vm": grouped([("12475:1:222", 4e9), ("12475:1:333", 1e9)])}
        reply = ask("트래픽 많은 VM", groups=groups, names=ids)["reply"]
        self.assertIn("| 1 | web-01 (id …222) | 7.0 GB | 3.0 GB | 4.0 GB |\n| 2 | web-01 (id …111) | 5.0 GB | 5.0 GB | 0 B |\n| 3 | db-01 | 1.0 GB |", reply)
        self.assertIn("이름이 같은 VM 은 id 를 붙여", reply)
        reply = ask("web-01 빼고 트래픽 많은 VM", groups=groups, names=ids)["reply"]
        self.assertIn("web-01 제외 — 뺀 것 2대", reply)
        self.assertIn("| 1 | db-01 |", reply)

    def test_a_name_that_was_not_read_may_be_the_one_left_out(self):
        # Codex P2: with /entities/names refused, "db-01 제외 — 뺀 것 0대" stood over a list that had db-01 in it by its id.
        groups = {"source_vm": grouped([("12475:1:111", 5e9), ("12475:1:222", 3e9)]), "destination_vm": grouped([])}
        for names, n in ((None, 2), ({"12475:1:111": "web-01"}, 1)):
            head = ask("db-01 빼고 트래픽 많은 VM", groups=groups, names=names)["reply"].split("\n")[0]
            self.assertIn(f"이름을 읽지 못한 VM {n}대가 있어 db-01 이(가) 남아 있을 수 있습니다", head)
        head = ask("db-01 빼고 트래픽 많은 VM", groups=groups, names={"12475:1:111": "web-01", "12475:1:222": "db-01"})["reply"].split("\n")[0]
        self.assertNotIn("남아 있을", head)
        self.assertIn("db-01 제외 — 뺀 것 1대", head)
        self.assertIn("10.0.0.5 을(를) 빼지 못했습니다", ask("10.0.0.5 빼고 트래픽 많은 VM", groups=GROUPS)["reply"])

    def test_a_direction_that_was_cut_settles_no_ranking(self):
        # Codex P2: a VM just below both lists can have more than one at the top of either.
        def paged(prefix, pages):
            return lambda body: grouped([(f"{prefix}-{int(body.get('cursor') or 0) * 100 + i:04d}", 1e9 - int(body.get("cursor") or 0) * 100 - i) for i in range(100)],
                                        cursor=str(int(body.get("cursor") or 0) + 1) if int(body.get("cursor") or 0) + 1 < pages else "", total_bucket={"value": pages * 100})
        log = []
        reply = ask("트래픽 많은 VM", groups={"source_vm": paged("a", 3), "destination_vm": paged("b", 2)}, log=log)["reply"]
        self.assertEqual(len([1 for _m, p, _h, _b in log if p.endswith("groupby")]), 5)             # to the end of both
        self.assertIn("VM 통신량 순위", reply)
        self.assertNotIn("확정", reply)
        reply = ask("트래픽 많은 VM", groups={"source_vm": paged("a", 30), "destination_vm": paged("b", 2)})["reply"]
        self.assertIn("(순위가 확정이 아닙니다 — 방향별 상위 1000개만 읽어 빠진 VM 이 있을 수 있음", reply.split("\n")[0])
        self.assertIn("| VM | 통신량 합계 |", reply)                                                    # a list, with no numbers
        self.assertIn("| b-0000 | 1.0 GB 이상 | 1000개 밖 | 1.0 GB |", reply)
        self.assertIn("| a-0000 | 1.0 GB | 1.0 GB | 0 B |", reply)

    def test_an_approximate_count_ends_nothing_and_a_cursor_is_followed_once(self):
        # Codex P2: "is_approx" with 100 stopped at the first page of 250.
        def paged(prefix, total, approx, stuck=False):
            def answer(body):
                at = int(body.get("cursor") or 0)
                n = min(100, total - at * 100)
                more = "1" if stuck else str(at + 1) if (at + 1) * 100 < total else ""
                return grouped([(f"{prefix}-{at * 100 + i:04d}", 1e9 - at * 100 - i) for i in range(n)], cursor=more, total_bucket={"value": approx, "is_approx": True})
            return answer
        log = []
        reply = ask("트래픽 많은 VM", groups={"source_vm": paged("a", 250, 100), "destination_vm": paged("b", 50, 20)}, log=log)["reply"]
        self.assertEqual(len([1 for _m, p, _h, _b in log if p.endswith("groupby")]), 4)
        self.assertNotIn("확정", reply)
        self.assertIn("VM 300대 중 10대", reply)
        log = []
        reply = ask("트래픽 많은 VM", groups={"source_vm": paged("a", 250, 9000, stuck=True), "destination_vm": paged("b", 50, 50)}, log=log)["reply"]
        self.assertEqual(len([1 for _m, p, _h, _b in log if p.endswith("groupby")]), 3)             # the page, its cursor once, and the other way
        self.assertIn("순위가 확정이 아닙니다", reply)

    def test_not_read_is_said(self):
        for groups, status in ((None, 400), (None, 404), ({"source_vm": {"results": [{"bucket": [{"value": "x"}], "aggregations": []}]},
                                                          "destination_vm": grouped([])}, 400)):
            reply = ask("트래픽 많은 VM", groups=groups, status=status)["reply"]
            self.assertIn("통신량 순위를 읽지 못했습니다", reply)
            self.assertIn("없다는 뜻이 아닙니다", reply)
            self.assertIn("물을 수 있는 꼴", reply)
        self.assertIn("받지 못했습니다", ask("트래픽 많은 VM", groups={"source_vm": grouped([]), "destination_vm": grouped([])})["reply"])
        for q, said in (("트래픽 많은 포트 보여줘", "포트 별"), ("트래픽 적은 VM", "적은 순서"), ("통신 건수 많은 VM", "건수 순위")):
            reply = ask(q, groups=GROUPS)["reply"]
            self.assertIn(said, reply, q)
            self.assertIn("읽지 못합니다", reply, q)

    def test_the_other_spelling_of_the_group(self):
        named = {"source_vm.name": GROUPS["source_vm"], "destination_vm.name": GROUPS["destination_vm"]}
        self.assertIn("| 1 | db-01 |", ask("트래픽 많은 VM", groups=named)["reply"])


class TestPairs(unittest.TestCase):
    def test_a_ranking_of_pairs_is_not_that_of_vms(self):
        for q in ("가장 많이 통신한 VM 쌍 5개", "통신 많은 VM 쌍", "top talking vm pairs"):
            out = ask(q, groups=GROUPS)
            self.assertTrue(out["reply"].startswith("서로 통신한 VM 쌍의 순위는"), out["reply"][:80])
            self.assertIn("통신이 없다는 뜻이 아닙니다", out["reply"])
        for q, name in (("가장 많이 통신한 VM 5개", ""), ("VM 사이 통신량 많은 순서", ""), ("web-01 과 가장 많이 통신한 VM", "web-01")):
            self.assertNotIn("쌍의 순위는", ask(q, name, groups=GROUPS)["reply"], q)


if __name__ == "__main__":
    unittest.main()
