"""#1170 Q-6: "NI 포트 다운 말고 다른 문제" listed the port-down events it asked to leave out (159, 12-22).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_put_aside_1170
"""
import datetime
import re
import time
import unittest
import unittest.mock

import test_ni as T
from ni_mcp import service as S

NAMES = {"p1": ("NSXTLogicalPortOperationalStatusDownEvent", "CRITICAL"), "p2": ("NSXTLogicalPortOperationalStatusDownEvent", "WARNING"),
         "b1": ("BGPNeighborDownEvent", "CRITICAL"), "s1": ("NSXTSystemEvent", "WARNING")}


HOSTS = {"s1": "esx09.lab"}


def ents(ids, hosts=False):
    now = int(time.time() * 1000)
    return {i: {"name": NAMES[i][0], "severity": NAMES[i][1], "status": "OPEN", "event_time_epoch_ms": now - 3600_000,
                "anchor_entities": [{"entity_id": "x", "entity_type": "Host", "entity_name": HOSTS.get(i, "esx08.lab") if hosts else "esx08"}]} for i in ids}


def ask(question, ids=("p1", "p2", "b1", "s1"), total=0, cap=0, bodies=None, name=""):
    def search(body):
        critical = "CRITICAL" in (body.get("filter") or "")
        got = [i for i in ids if not critical or NAMES[i][1] == "CRITICAL"]
        return got, total or len(got)
    config = T.Config(host="ni.example", user="u", password="pw", **({"max_response_chars": cap} if cap else {}))
    client = T.NiClient(config, transport=T.appliance([], search=search, ents=bodies or ents(ids)))
    return T.run(S.NiService(config, client).query(question, name=name))


class AtNoonOnAWednesday(unittest.TestCase):
    """The problems of an hour ago are in this week, whenever the tests run."""
    def setUp(self):
        self.now = int(datetime.datetime(2026, 12, 23, 3, 0, tzinfo=datetime.timezone.utc).timestamp())        # Wednesday 12:00 KST
        patch = unittest.mock.patch("time.time", return_value=float(self.now))
        patch.start()
        self.addCleanup(patch.stop)


class TestATopicPutAside(AtNoonOnAWednesday):
    def test_the_159_sentence_and_its_forms(self):
        for q in ("NI 포트 다운 말고 다른 문제", "NI 문제 중 포트 다운 빼고 보여줘", "NI problems except port down", "NI 포트 다운이 아닌 문제",
                  "포트 다운 제외하고 최근 24시간 NI 문제", "NI 포트 다운 제외한 문제 있어?"):
            out = ask(q)
            self.assertNotIn("PortOperationalStatusDown", out["reply"], q)
            self.assertIn("BGPNeighborDownEvent", out["reply"], q)
            self.assertIn("NSXTSystemEvent", out["reply"], q)
            head = out["reply"].split("\n")[0]
            self.assertTrue(re.match(r"Operations for Networks 문제 이벤트 2건 .*포트 다운 제외 — 뺀 것 2건", head), (q, head))
            self.assertEqual(out["count"], 2, q)

    def test_two_topics_and_a_severity(self):
        reply = ask("NI 포트 다운이랑 BGP 빼고 다른 문제")["reply"]
        self.assertIn("포트 다운·BGP 제외 — 뺀 것 3건", reply)
        self.assertNotIn("BGPNeighborDownEvent", reply)
        reply = ask("NI 포트 다운 말고 심각한 문제만")["reply"]
        self.assertIn("BGPNeighborDownEvent", reply)
        self.assertNotIn("NSXTSystemEvent", reply)

    def test_a_list_put_aside_shows_none_of_it(self):
        # QA D-5: of a list only the last topic stands next to the "leave out"; the first was read as the one wanted.
        for q, out in (("NI 포트 다운, BGP 빼고 문제 보여줘", "포트 다운·BGP"), ("NI problems excluding BGP and port down", "포트 다운·BGP"),
                       ("NI problems without port down", "포트 다운")):
            reply = ask(q)["reply"]
            self.assertIn(f"{out} 제외 — 뺀 것", reply, q)
            self.assertNotIn("인 것만", reply, q)
            self.assertNotIn("PortOperationalStatusDown", reply, q)
            self.assertIn("NSXTSystemEvent", reply, q)

    def test_asked_whether_there_is_none_or_with_a_period(self):
        for q in ("NI 포트 다운 말고 다른 문제 없어?", "NI 포트 다운 말고 다른 문제는 없나요?", "지난 24시간 포트 다운 말고 다른 문제"):   # QA D-10
            reply = ask(q)["reply"]
            self.assertIn("포트 다운 제외 — 뺀 것 2건", reply, q)
            self.assertNotIn("PortOperationalStatusDown", reply, q)

    def test_every_problem_is_read_before_the_topic_is_taken_out(self):
        # 63 problems whose bodies come one by one: with the usual 30 read, the rest would be counted out as if put aside.
        svc, _seen = T.TestOperatorRound2.appliance(None)
        out = T.run(svc.query("NI 포트 다운 말고 다른 문제"))
        self.assertEqual((out["read"], out["count"]), (63, 61))

    def test_nothing_left_is_said(self):
        reply = ask("NI 포트 다운 말고 다른 문제", ids=("p1", "p2"))["reply"]
        self.assertIn("문제 이벤트 0건", reply)
        self.assertIn("\n포트 다운 을(를) 빼면 남는 문제가 없습니다.", reply)
        reply = ask("NI 포트 다운 말고 다른 문제", ids=("p1", "p2"), total=108)["reply"]
        self.assertIn("읽은 것 가운데 포트 다운 을(를) 빼면", reply)              # 106 more were not read: no claim about them
        self.assertIn("전체 108건 중 2건만 읽었습니다", reply)
        self.assertNotIn("남는 문제가", ask("NI 포트 다운 말고 다른 문제", ids=())["reply"])

    def test_kept_added_or_anything_else_is_answered_as_before(self):
        for q in ("NI 포트 다운 빼지 말고 보여줘", "NI 포트 다운 제외하지 말고 문제 보여줘", "NI 포트 다운 말고도 다른 문제 있어?",
                  "NI 포트 다운 빼고도 문제 있어?", "NI 포트 다운 문제 아닌지 봐줘", "NI 포트 다운 빼면 안 돼", "NI 다른 거 말고 포트 다운만",
                  "NI 포트 다운 문제", "포트 다운 아닌 게 아니라 문제 있어?", "NI 포트 다운뿐 아니라 다른 문제도 보여줘",
                  "NI 다른 호스트에도 포트 다운 있어?", "NI 포트 다운 문제 아닌가?"):
            read = S.topics_asked(q)
            self.assertEqual((read.aside, read.not_left_out), ((), ""), q)
            if "문제" in q:                                        # the others are not read as a problem question at all
                self.assertIn("PortOperationalStatusDown", ask(q)["reply"], q)
        self.assertIn("PortOperationalStatusDown", ask("NI 포트 다운 말고도 다른 문제 있어?")["reply"])
        self.assertIn("BGP 인 것만", ask("NI 포트 다운 말고 BGP 문제")["reply"])

    def test_the_rest_of_the_sentence_does_not_undo_it(self):
        # #1185 review P2-4: "외에", "말고는", a week or a host's name in the sentence, and the port-down events were back without a word.
        for q in ("NI 포트 다운 외에 다른 문제", "NI 포트 다운 말고는 문제 없어?", "이번 주 NI 포트 다운 말고 다른 문제", "지난 7일 NI 포트 다운 말고 다른 문제",
                  "NI esx08 포트 다운 말고 다른 문제", "NI issues besides port down", "NI 포트 다운 말고 다른 문제 원인", "NI 포트 다운 없는 문제 보여줘",
                  "NI 포트 다운은 됐고 다른 문제", "NI 포트 다운은 알고 있고 다른 문제 보여줘", "NI 포트 다운 때문인 건 말고 문제 보여줘"):
            out = ask(q)
            self.assertIn("포트 다운 제외 — 뺀 것 2건", out["reply"].split("\n")[0], q)
            self.assertNotIn("PortOperationalStatusDown", out["reply"], q)
            self.assertIn("BGPNeighborDownEvent", out["reply"], q)
        reply = ask("NI 포트 다운 말고 BGP 말고 다른 문제")["reply"]
        self.assertIn("포트 다운·BGP 제외 — 뺀 것 3건", reply)
        reply = ask("NI 포트 다운 빼지 말고 BGP 빼고 문제 보여줘")["reply"]
        self.assertIn("BGP 제외 — 뺀 것 1건", reply)
        self.assertIn("PortOperationalStatusDown", reply)

    def test_what_could_not_be_left_out_is_said_and_never_shown_alone(self):
        for q, said in (("NI port down is known, other problems", "포트 다운을 빼지 못했습니다"),
                        ("NI 호스트 다운 빼고 문제 보여줘", "'호스트 다운' 은(는) 빼지 못했습니다"), ("NI 호스트 다운 말고는 문제 없어?", "'호스트 다운' 은(는) 빼지 못했습니다"),
                        ("NI 호스트 다운 문제 말고 다른 문제", "'호스트 다운 문제' 은(는) 빼지 못했습니다"), ("NI issues besides host down", "'host down' 은(는) 빼지 못했습니다"),
                        ("NI 호스트 다운 말고 다른 문제", "'호스트 다운' 은(는) 빼지 못했습니다")):
            reply = ask(q)["reply"]
            self.assertIn(said, reply.split("\n")[0], q)
            self.assertNotIn("인 것만", reply, q)
            self.assertIn("BGPNeighborDownEvent", reply, q)

        reply = ask("NI 포트 다운 빼고 호스트 다운도 빼고 문제 보여줘")["reply"].split("\n")[0]
        self.assertRegex(reply, "'호스트 다운' 은\\(는\\) 빼지 못했습니다.*포트 다운 제외 — 뺀 것 2건")

    def test_nothing_is_said_where_nothing_was_put_aside(self):
        for q in ("NI 문제 보여줘", "NI 문제 놓치지 말고 보여줘", "NI 다른 거 말고 문제만 보여줘", "NI 문제 요약 말고 표로 보여줘", "NI 문제 말고 알림 보여줘",
                  "NI 호스트 다운 말고도 문제 있어?", "NI 경고 말고 심각한 문제만", "NI 해외에 있는 문제", "NI 포트 다운 말고 다른 문제"):
            self.assertNotIn("빼지 못했습니다", ask(q)["reply"], q)

    def test_the_answer_keeps_the_cap(self):
        for cap in (1000, 1500):
            out = ask("NI 포트 다운 말고 다른 문제", cap=cap)
            self.assertLessEqual(len(T.json.dumps(out, ensure_ascii=False, indent=2)), cap)


class TestASeverityAStateOrAnObjectPutAside(unittest.TestCase):
    def test_a_severity_put_aside_is_never_the_one_shown(self):
        # "심각한 거 빼고" was read as "critical only": the opposite list.
        for q in ("NI 심각한 거 빼고 문제 보여줘", "NI 심각한 문제 말고 다른 문제", "NI 심각하지 않은 문제 보여줘", "NI problems except critical ones",
                  "NI non-critical problems", "NI 심각한 문제는 됐고 나머지 문제"):
            reply = ask(q)["reply"]
            self.assertIn("심각 제외 — 뺀 것 2건", reply.split("\n")[0], q)
            self.assertNotIn("BGPNeighborDownEvent", reply, q)
            self.assertIn("NSXTSystemEvent", reply, q)
        reply = ask("NI 경고 빼고 문제 보여줘")["reply"]
        self.assertIn("경고 제외 — 뺀 것 2건", reply)
        self.assertNotIn("NSXTSystemEvent", reply)
        self.assertIn("심각·포트 다운 제외 — 뺀 것 3건", ask("NI 심각한 거랑 포트 다운 빼고 문제 보여줘")["reply"])
        reply = ask("NI 심각한 포트 다운 말고 다른 문제")["reply"]                     # both, not every port down
        self.assertIn("심각한 포트 다운 제외 — 뺀 것 1건", reply)
        self.assertIn("| 경고 | 논리 포트 운영 상태 다운 |", reply)

    def test_a_severity_asked_for_stays_the_one_shown(self):
        for q in ("NI 심각한 문제만 보여줘", "NI 경고 말고 심각한 문제만", "NI 심각한 문제 없는 거 맞아?", "NI 심각한 문제 아닌가?"):
            head = ask(q)["reply"].split("\n")[0]
            self.assertIn("심각만", head, q)
            self.assertNotIn("제외", head, q)
        self.assertIn("심각만, 포트 다운 제외", ask("NI 심각한 문제, 포트 다운 빼고 보여줘")["reply"])
        for q in ("NI 심각한 거 말고도 문제 보여줘", "NI 심각한 문제 빼지 말고 보여줘"):
            self.assertEqual(ask(q)["count"], 4, q)

    def test_closed_and_open_ones(self):
        out = ask("NI 닫힌 거 빼고 문제 보여줘")
        self.assertIn("열린 것만 — 닫힌 것 제외", out["reply"])
        self.assertEqual(out["used"]["filter"], S.OPEN_FILTER)
        bodies = ents(("b1", "s1"))
        bodies["s1"]["status"] = "CLOSED"
        out = ask("NI 열린 거 빼고 문제 보여줘", ids=("b1", "s1"), bodies=bodies)
        self.assertIn("열린 것 제외 — 뺀 것 1건", out["reply"])
        self.assertIn("NSXTSystemEvent", out["reply"])
        self.assertNotIn("BGPNeighborDownEvent", out["reply"])

    def test_a_name_in_the_sentence_is_the_object(self):
        ids = ("p1", "p2", "b1", "s1")
        bodies = ents(ids, hosts=True)
        reply = ask("NI esx08 포트 다운 말고 다른 문제", bodies=bodies)["reply"]
        self.assertIn("대상이 'esx08' 인 것만, 포트 다운 제외 — 뺀 것 2건", reply)
        self.assertIn("BGPNeighborDownEvent", reply)
        self.assertNotIn("NSXTSystemEvent", reply)
        for q, name in (("NI esx08 말고 다른 호스트 문제", ""), ("NI problems except esx08", ""), ("NI esx08 빼고 문제 보여줘", "esx08")):
            reply = ask(q, bodies=bodies, name=name)["reply"]
            self.assertIn("대상 esx08 제외 — 뺀 것 3건", reply, q)
            self.assertIn("NSXTSystemEvent", reply, q)
            self.assertNotIn("BGPNeighborDownEvent", reply, q)
        self.assertEqual(ask("NI esx08 말고도 문제 있어?", bodies=bodies)["count"], 4)
        out = ask("NI esx99 문제 있어?", bodies=bodies)
        self.assertIn("'esx99' 은(는) 없습니다 — 거르지 않고 모두 보임", out["reply"].split("\n")[0])
        self.assertEqual(out["count"], 4)
        for q in ("NI NSX-T 문제 보여줘", "NI port-down 문제 보여줘", "NI IPv6 문제"):
            self.assertNotIn("거르", ask(q, bodies=bodies)["reply"], q)

    def test_objects_that_came_as_ids_cannot_be_filtered_and_it_is_said(self):
        bodies = ents(("p1", "b1"))
        for e in bodies.values():
            e["anchor_entities"] = [{"entity_id": "12475:801:85", "entity_type": "Host"}]
        for q, said in (("NI esx08 문제 보여줘", "'esx08' (으)로 거르지 못했습니다"), ("NI esx08 빼고 문제 보여줘", "esx08 을(를) 빼지 못했습니다")):
            out = ask(q, ids=("p1", "b1"), bodies=bodies)
            self.assertIn(said, out["reply"].split("\n")[0], q)
            self.assertEqual(out["count"], 2, q)


class TestALongSentence(unittest.TestCase):
    def test_it_is_read_in_time(self):
        # A joined list and a run of spaces each had more ways to be split than a minute could try.
        for q in ("NI " + "esx08 , " * 80 + "문제", "NI " + "심각, 경고, " * 80 + "문제", "NI 포트 다운" + " " * 2000 + "문제", "NI " + "심각한 문제 이랑 " * 60 + "문제", "NI " + "esx08 이랑 " * 200 + "문제"):
            began = time.monotonic()
            ask(q)
            ask(q, name="esx08")
            self.assertLess(time.monotonic() - began, 5, q[:30])


class TestThePeriodSaid(AtNoonOnAWednesday):
    def test_read(self):
        kst = datetime.timezone(datetime.timedelta(hours=9))
        at = lambda *d: int(datetime.datetime(*d, tzinfo=kst).timestamp())      # noqa: E731
        day = 86400
        for q, start, end in (("NI 이번 주 문제", at(2026, 12, 21), self.now), ("NI 이번 달 문제", at(2026, 12, 1), self.now),
                              ("NI 지난달 문제", at(2026, 11, 1), at(2026, 12, 1)), ("NI 그제 문제", at(2026, 12, 21), at(2026, 12, 22)),
                              ("NI 지난 7일 문제", self.now - 7 * day, self.now), ("NI 7일 동안 생긴 문제", self.now - 7 * day, self.now),
                              ("NI 지난 2주 문제", self.now - 14 * day, self.now), ("NI 지난주 문제", at(2026, 12, 14), at(2026, 12, 21)), ("NI 저번 주 문제", at(2026, 12, 14), at(2026, 12, 21)),
                              ("NI problems last week", at(2026, 12, 14), at(2026, 12, 21)), ("NI 지난주부터 생긴 문제", at(2026, 12, 14), self.now),
                              ("NI 최근 일주일 문제", self.now - 7 * day, self.now), ("NI 지난 1주일 문제", self.now - 7 * day, self.now),
                              ("NI 어제 말고 오늘 문제", at(2026, 12, 23), self.now)):
            out = S._period(q, 24)
            self.assertEqual((out[0], out[1], out[3], out[4]), (start, end, True, ""), q)

    def test_last_week_is_monday_to_sunday_with_its_dates(self):
        bodies = ents(("p1", "b1", "s1"))                                     # s1 an hour ago, b1 last Thursday, p1 the week before
        bodies["b1"]["event_time_epoch_ms"] = (self.now - 6 * 86400) * 1000
        bodies["p1"]["event_time_epoch_ms"] = (self.now - 12 * 86400) * 1000
        out = ask("NI 지난주 문제", ids=("p1", "b1", "s1"), bodies=bodies)
        self.assertIn("지난주 12-14(월)~12-20(일)(KST)", out["reply"].split("\n")[0])
        self.assertIn("BGPNeighborDownEvent", out["reply"])
        self.assertEqual(out["count"], 1)
        self.assertIn("기간 밖에 생겨 아직 열려 있는 2건", out["reply"])
        bodies["p1"]["event_time_epoch_ms"] = bodies["b1"]["event_time_epoch_ms"]
        out = ask("지난주 NI 포트 다운 말고 다른 문제", ids=("p1", "b1", "s1"), bodies=bodies)
        self.assertIn("포트 다운 제외 — 뺀 것 1건", out["reply"].split("\n")[0])
        self.assertIn("BGPNeighborDownEvent", out["reply"])
        self.assertEqual(out["count"], 1)

    def test_the_problems_that_began_before_it_are_cut_and_counted(self):
        bodies = ents(("b1", "s1"))
        bodies["b1"]["event_time_epoch_ms"] = (self.now - 5 * 86400) * 1000
        reply = ask("NI 이번 주 문제", ids=("b1", "s1"), bodies=bodies)["reply"]
        self.assertIn("이번 주 월요일부터(KST)", reply)
        self.assertNotIn("BGPNeighborDownEvent", reply)
        self.assertIn("기간 전에 생겨 아직 열려 있는 1건", reply)

    def test_what_was_not_read_is_said(self):
        for q, word in (("NI 월요일 문제", "월요일"), ("NI 12월 20일 문제 보여줘", "12월 20일"), ("NI 3일 전 문제", "3일 전"), ("NI 20일 문제", "20일"),
                        ("NI 어제 오후 3시 문제", "오후 3시"), ("NI 지난주 월요일 문제", "월요일"), ("NI 이번 주말 문제", "이번 주말"), ("NI 지난 주말 문제", "지난 주말")):
            self.assertIn(f"말씀하신 '{word}' 은(는) 기간으로 쓰지 않았습니다", ask(q)["reply"].split("\n")[0], q)
        for q in ("NI 문제 보여줘", "NI 최근 문제 보여줘", "NI 어제부터 오늘까지 문제", "NI 이번 주 문제", "NI esx08 문제", "NI 분기별 문제"):
            self.assertNotIn("기간으로 쓰지", ask(q)["reply"], q)
        self.assertIn("'어제' 은(는) 빼지 못했습니다", ask("NI 어제 말고 다른 문제")["reply"])


if __name__ == "__main__":
    unittest.main()
