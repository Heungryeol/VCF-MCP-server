"""Round 7 of #1191 (12-24): lists that mix kinds and names, "…부터", sums that could not be read, and the days the appliance no longer keeps.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_round7_1224
"""
import datetime
import json
import unittest
import unittest.mock

import httpx
import test_ni as T
from ni_mcp import service as S

KST = datetime.timezone(datetime.timedelta(hours=9))
NOW = int(datetime.datetime(2026, 12, 24, 12, 0, tzinfo=KST).timestamp())
DAY = 86400
PAST = "Time range is past the configured data retention period of 7 days. Please select a different time range"
ROWS = [("BGPNeighborDownEvent", "CRITICAL", "edge-01"), ("BGPNeighborDownEvent", "WARNING", "esx09"), ("MTUMismatchEvent", "WARNING", "esx09"),
        ("NSXTLogicalPortOperationalStatusDownEvent", "WARNING", "esx08"), ("NSXTSystemEvent", "CRITICAL", "esx08"), ("NSXTSystemEvent", "MODERATE", "esx10")]


def ask(question, keeps=0, whole_days=False, refusal=PAST, sums=None, rows=ROWS, log=None, ago=4, **kw):
    log = log if log is not None else []

    def handle(req):
        path, body = req.url.path, json.loads(req.content or b"{}")
        if path.endswith("/auth/token"):
            return httpx.Response(200, json={"token": "t", "expiry": 1})
        if "time_range" in body:
            start = body["time_range"]["start_time"]
            log.append(datetime.datetime.fromtimestamp(start, KST))
            first = NOW - keeps * DAY if not whole_days else int(datetime.datetime(2026, 12, 24, tzinfo=KST).timestamp()) - (keeps - 1) * DAY
            if keeps and start < first:
                return httpx.Response(400, json={"message": refusal})
        if path.endswith("/groupby"):
            return httpx.Response(200, json={"results": [{"bucket": [{"value": n}], "aggregations": [{"value": v}]} for n, v in (sums or [("web-01", 9e9), ("db-01", 5e9)])],
                                             "total_bucket": {"value": len(sums or [1, 2])}})
        if path.endswith("/search"):
            kind = body["entity_type"]
            ids = [i for i, r in enumerate(rows) if all(x not in (body.get("filter") or "") or r[1] == x for x in ("CRITICAL", "WARNING"))]
            return httpx.Response(200, json={"results": [{"entity_id": f"e{i}", "entity_type": kind} for i in ids], "total_count": len(ids)})
        if path.endswith("/fetch"):
            return httpx.Response(200, json={"results": [{"entity_id": x["entity_id"], "entity": {
                "name": rows[int(x["entity_id"][1:])][0], "severity": rows[int(x["entity_id"][1:])][1], "archived": False, "event_time_epoch_ms": (NOW - ago * DAY) * 1000,
                "anchor_entities": [{"entity_id": "1:2:3", "entity_name": rows[int(x["entity_id"][1:])][2]}]}} for x in body["entity_ids"]]})
        return httpx.Response(404, json={})
    config = T.Config(host="ni.example", user="u", password="pw")
    with unittest.mock.patch("time.time", lambda: float(NOW)):
        return T.run(S.NiService(config, T.NiClient(config, transport=httpx.MockTransport(handle))).query(question, **kw))


class TestKindsAndNamesInOneList(unittest.TestCase):
    def test_all_of_the_list_is_left_out(self):
        for question, count in (("NI BGP 랑 esx09 빼고 문제", 3), ("NI BGP 와 esx09 빼고 문제 보여줘", 3), ("NI BGP, esx09 빼고 문제", 3), ("NI esx09, BGP 빼고 문제", 3), ("NI esx09 랑 BGP 빼고 문제", 3),
                                ("NI 포트 다운하고 esx09 제외한 문제", 3), ("NI 경고랑 esx09 말고 문제", 3), ("NI 심각한 거랑 esx09 빼고 문제", 2), ("NI 심각한 문제랑 esx09 문제 빼고 보여줘", 2),
                                ("NI problems except BGP and esx09", 3), ("NI problems except esx09 and BGP", 3), ("NI BGP 랑 MTU 랑 esx08, esx09 빼고 문제", 1)):
            out = ask(question)
            head = out["reply"].split("\n")[0]
            self.assertEqual(out["count"], count, head)
            self.assertRegex(head, r"대상 esx09 제외 — 뺀 것 \d건")
            self.assertNotIn("인 것만", head)

    def test_a_list_that_is_none(self):
        for question, count, said in (("NI BGP 랑 esx09 문제", 1, "대상이 'esx09' 인 것만"), ("NI esx08 포트 다운 말고 다른 문제", 1, "대상이 'esx08' 인 것만"), ("NI 심각한 문제, 포트 다운 빼고", 2, "심각만"),
                                      ("NI 심각한 문제, esx08 빼고", 1, "심각만")):
            out = ask(question)
            self.assertEqual(out["count"], count, out["reply"])
            self.assertIn(said, out["reply"].split("\n")[0])

    def test_one_that_is_not_there(self):
        head = ask("NI nohost-01 빼고 문제")["reply"].split("\n")[0]
        self.assertIn("뺄 대상이 없습니다", head)
        self.assertNotIn("뺀 것 0건", head)


class TestWhatIsNotReadToTheEnd(unittest.TestCase):
    def test_nothing_of_it_filters(self):
        # Shown before: BGP alone, esx09 alone, the critical ones alone -- what was to be left out.
        for question in ("NI BGP esx09 빼고 문제", "NI 심각 esx09 빼고 문제", "NI BGP 세션 끊긴 거랑 esx09 빼고 문제", "NI BGP 그리고 esx09 빼고 문제", "NI esx09 그리고 BGP 빼고 문제", "NI 심각한 거, esx09 관련된 건 빼고 문제",
                         "NI 심각 또는 경고 빼고 문제", "NI excluding BGP esx09 problems", "NI BGP 아니면 esx09 문제 빼고 보여줘"):
            out = ask(question)
            head = out["reply"].split("\n")[0]
            self.assertEqual(out["count"], len(ROWS), head)
            self.assertIn("빼지 못했습니다", head)
            self.assertNotIn("인 것만", head)
            self.assertNotIn("심각만", head)

    def test_the_words_of_the_table_and_other_joints(self):
        for question, count in (("NI BGP/esx09 빼고 문제", 3), ("NI BGP 또는 esx09 빼고 문제", 3), ("NI BGP 이웃 다운이랑 esx09 빼고 문제", 3), ("NI MTU 불일치랑 esx08 빼고 문제", 3), ("NI 논리 포트 운영 상태 다운 빼고 문제", 5),
                                ("NI NSX 시스템 이벤트랑 esx09 빼고 문제", 2), ("NI esx09 랑 BGP 이웃 다운 빼고 문제", 3), ("NI BGP 이웃 다운 문제", 2)):
            self.assertEqual(ask(question)["count"], count, question)
        for code, words in S.shorten.EVENT_WORDS:                                             # whatever the table says can be asked for
            if words == "인증서 만료":
                continue                                                                      # the ones about to expire too, below
            self.assertEqual(S.topics_asked(f"NI {words} 문제").only, (code, words))
            self.assertEqual([x.label for x in S.topics_asked(f"NI {words} 빼고 문제").aside], [words])

    def test_a_grade_of_a_kind(self):
        head = ask("NI 경고 BGP 말고 심각한 BGP 문제")["reply"].split("\n")[0]
        self.assertIn("문제 이벤트 1건", head)
        self.assertIn("문제 이름이 BGP 인 것만", head)
        self.assertNotIn("못했습니다", head)
        self.assertEqual(ask("NI 경고 BGP 말고 BGP 문제")["count"], 1)
        self.assertEqual(ask("NI 경고 BGP 말고 문제")["count"], 5)

    def test_expiring_certificates_are_asked_for_with_the_expired_one(self):
        rows = [*ROWS, ("CertificateExpiredEvent", "CRITICAL", "vc01"), ("NSXTCertificateExpirationApproachingEvent", "WARNING", "nsx01"), ("CertificateExpiringSoonEvent", "WARNING", "nsx02"),
                ("VCenterCertificateIsAboutToExpireEvent", "CRITICAL", "vc02")]
        for question in ("NI 인증서 만료 문제 있어?", "NI 인증서 만료 임박 문제 있어?", "NI 인증서 만료 예정 문제"):
            out = ask(question, rows=rows)
            self.assertEqual(out["count"], 4, out["reply"])
            self.assertIn("문제 이름이 인증서 인 것만", out["reply"])

    def test_the_warnings_of_a_kind(self):
        rows = [*ROWS, ("NSXTLogicalPortOperationalStatusDownEvent", "CRITICAL", "esx11")]
        # ROWS: BGP critical and warning, MTU warning, port down warning, two others; here a critical port down too.
        for question, count, not_in in (("NI BGP 경고 말고 심각한 BGP 문제", 1, "MTU"), ("NI 포트 다운 경고 말고 포트 다운 심각 문제", 1, "BGP"), ("NI 경고 BGP 말고 심각한 BGP 문제", 1, "MTU")):
            out = ask(question, rows=rows)
            table = [x for x in out["reply"].split("\n") if x.startswith("|")][2:]
            self.assertEqual((out["count"], len(table)), (count, 1), out["reply"])
            self.assertIn("| 심각 |", table[0])
            self.assertNotIn(not_in, table[0])

    def test_warnings_left_out_beside_a_kind(self):
        for question, count, head_has in (("NI BGP 경고 빼고 문제", len(ROWS), "'BGP 경고' 을(를) 빼지 못했습니다"), ("NI BGP 문제에서 경고 빼고", 1, "경고 제외 — 뺀 것 1건")):
            out = ask(question)
            self.assertEqual(out["count"], count, out["reply"])
            self.assertIn(head_has, out["reply"].split("\n")[0])

    def test_what_the_model_keeps_of_the_sentence(self):
        rows = [*ROWS, ("NSXTSystemEvent", "CRITICAL", "ks-nsx9-mgr-01")]
        who = "ks-nsx9-mgr-01"
        for question, name in ((f"NI {who} 빼고 문제", ""), (f"{who} 빼고 문제", ""), (f"NI {who} 빼고", who), (f"{who} 제외한 문제", who), (f"exclude {who}", who), (f"exclude {who}", ""), ("빼고 보여줘", who),
                               ("NI 빼고 문제 보여줘", who), (f"{who} 빼고 보여줘", who)):
            out = ask(question, rows=rows, name=name)
            self.assertEqual(out.get("count"), len(ROWS), (question, name, out["reply"][:120]))
            self.assertIn(f"대상 {who} 제외 — 뺀 것 1건", out["reply"])
        self.assertEqual(S.kind_of("NSX 문제 보여줘"), "out_of_scope")
        self.assertEqual(S.whole_again("web-01 통신 db-01 빼고", "web-01"), "web-01 통신 db-01 빼고")
        self.assertEqual(S.whole_again("web-01 IP", "web-01"), "web-01 IP")


class TestSince(unittest.TestCase):
    def test_the_days(self):
        def day(month, date):
            return int(datetime.datetime(2026, month, date, tzinfo=KST).timestamp())
        with unittest.mock.patch("time.time", lambda: float(NOW)):
            for said, start, end in (("지난달부터", day(11, 1), NOW), ("지난주부터", day(12, 14), NOW), ("이번 달부터", day(12, 1), NOW), ("어제부터", day(12, 23), NOW), ("그제부터", day(12, 22), NOW),
                                     ("지난달부터 이번 주까지", day(11, 1), NOW), ("지난달부터 지난주까지", day(11, 1), day(12, 21)), ("지난주부터 어제까지", day(12, 14), day(12, 24)),
                                     ("지난달", day(11, 1), day(12, 1)), ("지난주", day(12, 14), day(12, 21))):
                self.assertEqual(S.window_of(f"NI {said} web-01 통신", 24)[:2], (start, end), said)
            self.assertEqual(S.window_of("flows since last month", 24)[:2], (day(11, 1), NOW))
            self.assertEqual(S._period("지난달부터 12일까지 문제", 24)[4], "12일")               # an end not read is said


class TestTheRanking(unittest.TestCase):
    def test_a_sum_that_could_not_be_read(self):
        out = ask("NI 많이 통신한 VM", sums=[("web-01", 9e9), ("db-01", 5e9), ("app-01", "n/a")])
        self.assertIn("순위가 확정이 아닙니다 — VM 1대는 통신량 값을 읽지 못함", out["reply"])
        self.assertNotIn("| 순위 |", out["reply"])
        self.assertNotIn("확정이 아닙니다", ask("NI 많이 통신한 VM")["reply"])


class TestTheDaysKept(unittest.TestCase):
    def test_from_the_first_day_kept(self):
        for question in ("NI 지난주 문제", "NI 지난주 많이 통신한 VM", "NI 지난주 web-01 통신", "NI 지난주 web-01 과 db-01 통신", "NI 지난달부터 web-01 통신"):
            for whole, first in ((False, "12-17"), (True, "12-18")):
                log = []
                out = ask(question, keeps=7, whole_days=whole, log=log)
                self.assertNotIn("error", out, question)
                self.assertIn(f"NI 는 7일만 보관해 {first} 부터 읽었습니다", out["reply"].split("\n")[0])
                self.assertEqual(f"{log[-1]:%m-%d}", first)
        self.assertIn("web-01 ↔ db-01", ask("NI 지난주 web-01 과 db-01 통신", keeps=7)["reply"])            # the other end is not given up for it
        self.assertNotIn("보관", ask("NI 어제 문제", keeps=7)["reply"])

    def test_an_open_problem_older_than_the_days_kept(self):
        # Began on 12-15 or 12-04, still open: in the period asked, whatever day the search could start on.
        for question, ago, count in (("NI 지난주 문제", 9, 6), ("NI 이번 달 문제", 20, 6), ("NI 이번 달 심각한 문제", 10, 2), ("NI 최근 30일 문제", 20, 6), ("NI 지난 2주 문제", 10, 6),
                                     ("NI 지난주 문제", 20, 0), ("NI 이번 주 문제", 9, 0)):
            out = ask(question, keeps=7, ago=ago)
            self.assertEqual(out["count"], count, (question, out["reply"][:200]))
            self.assertEqual("밖에 생겨" in out["reply"] or "전에 생겨" in out["reply"], not count, out["reply"][:300])

    def test_none_of_it_is_kept(self):
        for question in ("NI 지난달 문제", "NI 지난달 많이 통신한 VM", "NI 지난달 web-01 통신"):
            out = ask(question, keeps=7)
            self.assertEqual(out["error"], "ni_retention")
            self.assertRegex(out["reply"], r"7일만 보관해 지난달.*읽을 수 없습니다 — 그때 .* 없었다는 뜻이 아닙니다")

    def test_another_refusal_stays_one(self):
        for question, error in (("NI 지난주 문제", "ni_post"), ("NI 지난주 많이 통신한 VM", "ni_flow_rank")):
            out = ask(question, keeps=7, refusal="Unknown property 'x'")
            self.assertEqual(out["error"], error)
            self.assertIn("Unknown property", out["reply"])


class TestWordsAndNames(unittest.TestCase):
    def test_an_object_named_like_a_kind_or_a_time(self):
        rows = [("NSXTSystemEvent", "WARNING", n) for n in ("BGP Neighbor", "session", "last", "mismatch", "prodweb")] + [("BGPNeighborDownEvent", "WARNING", "edge-01")]
        for question, count in (("NI BGP Neighbor 문제", 1), ("NI BGP session 문제", 1), ("NI MTU mismatch 문제", 0), ("NI prodweb 문제", 1)):
            self.assertEqual(ask(question, rows=rows)["count"], count, question)
        self.assertNotIn("인 것만", ask("NI last 7 days problems", rows=rows)["reply"])

    def test_shapes_in_a_flow(self):
        for question, one in (("top_app 통신", "top_app"), ("port-db-01 통신", "port-db-01"), ("link_down 통신", ""), ("web-01 link_down 통신", "web-01"), ("top-talkers 통신", ""), ("web-01 port-channel1 통신", "web-01")):
            asked = S.flow_asked(question, "", "")
            self.assertEqual((asked.one, asked.others), (one, ()), question)


if __name__ == "__main__":
    unittest.main()
