"""#969 (B, 158 12-08): "호스트 업타임 알려줘" answered "System Uptime (Second(s)) | 6737079.0"."""
import json
import unittest

import test_scope_trend as T
import test_sweep_1106 as S
from product_mcp import uptime
from product_mcp.tools import wire_len

UPTIME = {"key": "sys|uptime_latest", "name": "System|Uptime", "unit": "Second(s)", "type": "stat"}
HOSTS = {"h8": "esx08.rainbow.lab", "h9": "esx09.rainbow.lab"}


def reply(values, attr=UPTIME, extra=()):
    svc = T.service(T.Lab())
    picked = [attr, *extra]
    return svc._catalog_reply("호스트", dict(HOSTS), picked, values, None, "호스트 업타임 알려줘")["reply"]


class TestUptimeIsWrittenAsDaysAndHours(unittest.TestCase):
    def test_seconds_become_the_two_largest_units_with_the_raw_value_kept(self):
        said = reply({"h8": {UPTIME["key"]: 6737079.0}, "h9": {UPTIME["key"]: 7161065.0}})
        self.assertIn("| esx08.rainbow.lab | 77일 23시간 (6,737,079초) |", said)
        self.assertIn("| esx09.rainbow.lab | 82일 21시간 (7,161,065초) |", said)
        self.assertNotIn("6737079.0", said)
        # The header no longer says seconds; the source line still names the Operations attribute.
        self.assertIn("System Uptime |", said)
        self.assertNotIn("Second(s)", said)
        self.assertIn("Operations 화면 이름: System|Uptime", said)

    def test_under_a_day_under_an_hour_and_under_a_minute(self):
        said = reply({"h8": {UPTIME["key"]: 18720}, "h9": {UPTIME["key"]: 2280}})
        self.assertIn("| 5시간 12분 (18,720초) |", said)
        self.assertIn("| 38분 (2,280초) |", said)
        said = reply({"h8": {UPTIME["key"]: 45}, "h9": {UPTIME["key"]: 0}})
        self.assertIn("| esx08.rainbow.lab | 45초 |", said)
        self.assertIn("| esx09.rainbow.lab | 0초 |", said)

    def test_what_is_not_a_count_of_seconds_is_left_as_it_came(self):
        said = reply({"h8": {UPTIME["key"]: "n/a"}, "h9": {}})
        self.assertIn("| esx08.rainbow.lab | n/a |", said)
        self.assertIn("| esx09.rainbow.lab | - |", said)
        self.assertIn("| -5 |", reply({"h8": {UPTIME["key"]: -5}, "h9": {UPTIME["key"]: float("nan")}}))

    def test_an_uptime_with_no_unit_or_another_unit_is_not_guessed_to_be_seconds(self):
        for unit in ("", "ms", "Hour(s)"):
            attr = dict(UPTIME, unit=unit)
            said = reply({"h8": {attr["key"]: 6737079.0}, "h9": {attr["key"]: 1}}, attr)
            self.assertIn("| esx08.rainbow.lab | 6737079.0 |", said, unit)

    def test_other_attributes_in_seconds_keep_their_value_and_header(self):
        latency = {"key": "net|latency", "name": "Network|Round Trip Latency", "unit": "Second(s)", "type": "stat"}
        said = reply({"h8": {latency["key"]: 0.25}, "h9": {latency["key"]: 3}}, latency)
        self.assertIn("Round Trip Latency (Second(s))", said)
        self.assertIn("| esx08.rainbow.lab | 0.25 |", said)
        # Beside an uptime column each keeps its own form.
        said = reply({"h8": {UPTIME["key"]: 90000, latency["key"]: 0.25}, "h9": {}}, UPTIME, (latency,))
        self.assertIn("| esx08.rainbow.lab | 1일 1시간 (90,000초) | 0.25 |", said)

    def test_a_date_attribute_is_still_a_date(self):
        boot = {"key": "sys|boot", "name": "System|Boot Time", "unit": "ms", "type": "prop"}
        said = reply({"h8": {boot["key"]: 1790000000000}, "h9": {}}, boot)
        self.assertRegex(said, r"\| esx08\.rainbow\.lab \| 20\d\d-\d\d-\d\d \|")


class TestTheSentenceShapesTheUptimeTable956(unittest.TestCase):
    """#956 O-59 (#970 리뷰): "업타임 긴 호스트 3대"·"업타임 30일 넘은 호스트"·"지난 7일 호스트 업타임" 이 조건 없이 이름순 전체 표였다.
    #956 O-59: those three were the whole table in name order, the condition silently dropped."""

    HOSTS = {f"h{i}": f"esx{i:02d}.lab" for i in range(1, 9)}

    def values(self):
        v = {f"h{i}": {UPTIME["key"]: i * 7 * 86400.0} for i in range(1, 9)}
        v["h3"] = {UPTIME["key"]: "n/a"}
        v["h4"] = {UPTIME["key"]: True}
        v["h5"] = {UPTIME["key"]: 1e12}           # past a century: a collection error
        return v

    def ask(self, q):
        svc = T.service(T.Lab())
        return svc._catalog_reply("호스트", dict(self.HOSTS), [UPTIME], self.values(), None, q)

    def names(self, out):
        return [ln.split(" | ")[0].lstrip("| ") for ln in out["reply"].splitlines() if ln.startswith("| esx")]

    def test_a_plain_question_stays_in_name_order_with_nothing_added(self):
        out = self.ask("호스트 업타임 알려줘")
        self.assertEqual(self.names(out), [f"esx{i:02d}.lab" for i in range(1, 9)])
        self.assertTrue(out["reply"].splitlines()[0].endswith("System Uptime입니다."), out["reply"])

    def test_longest_with_a_count_is_the_longest_n(self):
        for q in ("업타임 긴 호스트 3대", "업타임이 가장 긴 호스트 3개", "업타임 오래된 호스트 상위 3", "가동시간 긴 호스트 3대",
                  "uptime longest top 3 hosts"):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertEqual(self.names(out), ["esx08.lab", "esx07.lab", "esx06.lab"])
                self.assertIn("업타임 긴 순(longest first), 읽은 5개 중 3개(top 3), 업타임을 읽지 못한 3개는 순위에서 뺌", out["reply"].splitlines()[0])
                self.assertEqual(out["used"]["uptime_order"], "long")

    def test_shortest_orders_the_other_way_and_unread_rows_go_last(self):
        out = self.ask("업타임 짧은 호스트")
        self.assertEqual(self.names(out)[:5], ["esx01.lab", "esx02.lab", "esx06.lab", "esx07.lab", "esx08.lab"])
        self.assertEqual(self.names(out)[5:], ["esx03.lab", "esx04.lab", "esx05.lab"])
        self.assertIn("업타임을 읽지 못한 3개는 맨 뒤(not read, unknown)", out["reply"])

    def test_a_threshold_keeps_only_those_and_says_how_many(self):
        out = self.ask("업타임 30일 넘은 호스트")
        self.assertEqual(self.names(out)[:3], ["esx06.lab", "esx07.lab", "esx08.lab"])
        self.assertIn("업타임 '30일 넘은' 조건에 맞는 것만 3개(uptime filter)", out["reply"])
        self.assertTrue(out["reply"].startswith("호스트 3개(업타임 모름 3개 함께 표시)의"), out["reply"])
        self.assertNotIn("esx01.lab", out["reply"])
        out = self.ask("업타임 10일 미만 호스트")
        self.assertEqual(self.names(out)[0], "esx01.lab")
        self.assertIn("업타임 '10일 미만' 조건에 맞는 것만 1개", out["reply"])
        self.assertIn("esx01.lab", self.names(self.ask("업타임 7일 이상 호스트")))
        self.assertNotIn("esx01.lab", self.names(self.ask("업타임 7일 초과 호스트")))

    def test_a_period_is_said_to_be_unused(self):
        out = self.ask("지난 7일 호스트 업타임")
        self.assertIn("업타임은 지금 값이라 '지난 7일' 기간은 쓰지 않음", out["reply"].splitlines()[0])
        self.assertEqual(len(self.names(out)), 8)

    def test_a_negation_or_a_bare_count_cuts_nothing_and_says_so(self):
        for q, said in (("업타임 안 긴 호스트", "'안 긴' 은(는) 순서로 읽지 않음"),
                        ("업타임 길지 않은 호스트", "'길지 않은' 은(는) 순서로 읽지 않음"),
                        ("호스트 업타임 3대", "'3대' 은(는) 긴·짧은 순서를 읽지 못해 자르지 않음")):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertEqual(len(self.names(out)), 8)
                self.assertIn(said, out["reply"].splitlines()[0])

    def test_words_that_only_look_alike_take_nothing(self):
        # 띄어쓰기·여러 뜻: "긴급"·"길어" 는 긴 순서가 아니다; 업타임 낱말과 떨어진 "긴" 도 아니다.
        # Look-alikes: "긴급" and "길어" are no order; nor is a "긴" away from the uptime word.
        for q in ("업타임 긴급 점검 호스트", "호스트 이름이 긴 것 업타임", "업타임 표가 너무 길어"):
            with self.subTest(q=q):
                out = self.ask(q)
                self.assertNotIn("uptime_order", out["used"])
                self.assertEqual(self.names(out), [f"esx{i:02d}.lab" for i in range(1, 9)])

    def test_the_review_r993_shapes(self):
        # P2-1: 기준의 흔한 꼴과 다른 단위. / The common threshold shapes and other units.
        for q, kept in (("업타임 30일 이상인 호스트 보여줘", 3), ("업타임 30일 이상된 호스트", 3), ("업타임 30일이 넘은 호스트", 3),
                        ("업타임 30일 초과한 호스트", 3), ("업타임 10일 미만인 호스트", 1), ("업타임 14일 이하인 호스트", 2),
                        ("업타임 4주 넘은 호스트", 3), ("업타임 한 달 이상 호스트", None), ("업타임 1년 넘은 호스트", 0)):
            with self.subTest(q=q):
                out = self.ask(q)
                if kept is None:          # "한 달" has no digit: not read, said so
                    self.assertIn("기준은 읽지 못해 거르지 않음", out["reply"].splitlines()[0])
                else:
                    self.assertIn(f"조건에 맞는 것만 {kept}개", out["reply"].splitlines()[0])
        # P2-4: order said away from the uptime word, after a threshold.
        out = self.ask("업타임 30일 넘은 호스트 중 긴 순 2대")
        self.assertEqual(self.names(out), ["esx08.lab", "esx07.lab"])
        self.assertEqual(self.names(self.ask("업타임 30일 넘은 호스트 중에 가장 긴 거"))[0], "esx08.lab")
        # P3-1: "보안 긴급" is no negation; P3-2: "2대 중" is no top N.
        out = self.ask("보안 긴급 패치 후 호스트 업타임 긴 순")
        self.assertEqual(out["used"].get("uptime_order"), "long")
        self.assertNotIn("순서로 읽지 않음", out["reply"])
        self.assertNotIn("uptime_top", self.ask("호스트 2대 중 업타임 긴 것")["used"])

    def test_the_review_r993b_shapes(self):
        # P2-A: filter + top N -- the subject is the table's rows, the unread are "뺌" not "함께 표시".
        out = self.ask("업타임 30일 넘은 호스트 중 긴 순 2대")
        line = out["reply"].splitlines()[0]
        self.assertTrue(line.startswith("호스트 2개의"), line)
        self.assertNotIn("함께 표시", line)
        self.assertIn("업타임을 읽지 못한 3개는 순위에서 뺌", line)
        # P2-B: both bounds of a range apply.
        out = self.ask("업타임 10일 이상 30일 미만 호스트")
        self.assertEqual([n for n in self.names(out) if n in ("esx02.lab", "esx06.lab")], ["esx02.lab"])
        self.assertIn("'10일 이상' + '30일 미만'", out["reply"].splitlines()[0])
        # P2-C: "이상"(abnormal) and "안 된" with no number are no threshold.
        for q in ("업타임 이상한 호스트", "호스트 업타임 이상 없는지 봐줘", "업타임 수집 안 된 호스트"):
            with self.subTest(q=q):
                self.assertNotIn("기준", self.ask(q)["reply"].splitlines()[0])
        # P3-1: "이름 긴 순" orders no uptime; P3-2: months say their day count.
        self.assertNotIn("uptime_order", self.ask("호스트 업타임 이름 긴 순")["used"])
        self.assertIn("1달=30일", self.ask("업타임 3개월 넘은 호스트")["reply"].splitlines()[0])
        self.assertIn("'over 30 days' 기준은 읽지 못해", self.ask("hosts uptime over 30 days")["reply"].splitlines()[0])

    def test_the_review_r993c_range_bounds(self):
        # R993 3회차 P2-1: 한쪽 경계가 "한 달" 이거나 "넘고" 꼴이면 그 경계가 말없이 버려졌다.
        out = self.ask("업타임 10일 이상 한 달 미만 호스트")
        line = out["reply"].splitlines()[0]
        self.assertIn("'10일 이상'", line)
        self.assertIn("'한 달 미만' 기준은 읽지 못해 적용하지 않음", line)
        out = self.ask("업타임 30일 넘고 100일 안 된 호스트")
        self.assertEqual(out["used"]["uptime_hits"], 3)
        self.assertIn("'30일 넘고' + '100일 안 된'", out["reply"].splitlines()[0])
        self.assertNotIn("esx01.lab", self.names(out))
        self.assertIn("'1주 이상'", self.ask("업타임 1주 이상 이 호스트")["reply"].splitlines()[0])
        # P3-2: "30일 이상한" is no threshold read.
        self.assertNotIn("uptime_hits", self.ask("호스트 업타임 30일 이상한 거")["used"])

    def test_a_count_past_what_was_read_cuts_nothing_and_keeps_the_unread(self):
        out = self.ask("업타임 긴 호스트 20대")
        self.assertEqual(len(self.names(out)), 8)
        self.assertNotIn("uptime_top", out["used"])
        self.assertIn("업타임을 읽지 못한 3개는 맨 뒤", out["reply"])

    def test_at_most_keeps_the_day_itself_and_ties_go_by_name(self):
        v = self.values()
        v["h1"] = {UPTIME["key"]: 14 * 86400.0}            # ties with h2 at exactly 14 days
        svc = T.service(T.Lab())
        out = svc._catalog_reply("호스트", dict(self.HOSTS), [UPTIME], v, None, "업타임 14일 이하 호스트")
        self.assertEqual(self.names(out)[:2], ["esx01.lab", "esx02.lab"])
        out = svc._catalog_reply("호스트", dict(self.HOSTS), [UPTIME], v, None, "업타임 긴 순")
        self.assertEqual(self.names(out)[3:5], ["esx01.lab", "esx02.lab"])

    def test_true_false_and_a_century_are_left_as_they_came(self):
        out = self.ask("호스트 업타임 알려줘")
        self.assertIn("| esx04.lab | True |", out["reply"])
        self.assertIn("| esx05.lab | 1000000000000.0 |", out["reply"])


class SentenceFake(S.SweepFake):
    """The sweep fake with an uptime attribute in the host catalog and uptime values for the three hosts (h9 in fractional
    seconds, as Operations sends them)."""
    UP = {"h8": 6737079.0, "h9": 7161065.6, "h10": 40 * 86400.0}

    async def send(self, prepared):
        path = str(prepared.url).split("?")[0]
        body = prepared.body
        if isinstance(body, (str, bytes)):
            body = json.loads(body)
        if prepared.method == "GET" and "/resourcekinds/" in path and path.endswith("/statkeys"):
            return 200, {"resourceTypeAttributes": [
                {"key": "cpu|usage_average", "name": "CPU|Usage", "unit": "%"},
                {"key": UPTIME["key"], "name": UPTIME["name"], "unit": UPTIME["unit"]},
                {"key": "summary|runtime|powerState", "name": "Power State", "unit": ""}]}, {}
        if prepared.method == "POST" and path.endswith("/stats/latest/query") and (body or {}).get("statKey") == [UPTIME["key"]]:
            return 200, {"values": [{"resourceId": r, "stat-list": {"stat": [{"statKey": {"key": UPTIME["key"]},
                                                                              "timestamps": [S.NOW], "data": [self.UP[r]]}]}}
                                    for r in body["resourceId"] if r in self.UP]}, {}
        return await super().send(prepared)


def ask(q, named=True):
    """The sentence through query() with no `name`. named=False is main's route (no sentence name read) for comparison."""
    real = uptime.named
    if not named:
        uptime.named = lambda request: ""
    try:
        return S.ask(q, svc=S.service(SentenceFake(S.OBJECTS)))
    finally:
        uptime.named = real


def hosts_in(out):
    return [ln.split(" | ")[0].lstrip("| ") for ln in out.get("reply", "").splitlines() if ln.startswith("| esx")]


class TestTheGapsTheReviewNamed956(unittest.TestCase):
    """#956 O-59 의 남은 것: 끝 마디 낱말 판정, 시험 빈틈(소수 초·Uptime|Days·seconds 단위·문장 경로), 잘린 표의 상한, 이름 지목.
    What #956 O-59 left: the last-segment word test, the test gaps, the cut table's cap and a name said in the sentence."""

    def test_fractional_seconds_are_cut_to_whole_seconds_and_still_ordered(self):
        said = reply({"h8": {UPTIME["key"]: 7161065.6}, "h9": {UPTIME["key"]: 59.9}})
        self.assertIn("| esx08.rainbow.lab | 82일 21시간 (7,161,065초) |", said)
        self.assertIn("| esx09.rainbow.lab | 59초 |", said)
        self.assertNotIn(".6", said)
        rows, _, _ = uptime.shape("업타임 긴 호스트", [("a", "a"), ("b", "b")], {"a": 100.4, "b": 100.6}.get)
        self.assertEqual(rows, [("b", "b"), ("a", "a")])

    def test_the_seconds_unit_spellings_are_all_seconds(self):
        for unit in ("seconds", "Seconds", "second", "sec", "s", " Second(s) "):
            with self.subTest(unit=unit):
                attr = dict(UPTIME, unit=unit)
                self.assertIn("| esx08.rainbow.lab | 1일 1시간 (90,000초) |",
                              reply({"h8": {attr["key"]: 90000}, "h9": {}}, attr))

    def test_only_the_last_segment_as_a_word_is_uptime(self):
        # "Uptime|Days": the last segment is Days -- a count of days, not seconds, whatever unit it carries.
        days = {"key": "sys|uptime_days", "name": "System|Uptime|Days", "unit": "Second(s)", "type": "stat"}
        said = reply({"h8": {days["key"]: 77}, "h9": {}}, days)
        self.assertIn("| esx08.rainbow.lab | 77 |", said)
        self.assertIn("(Second(s))", said)
        # A word inside a longer word is not the uptime word: an interval in seconds stays an interval.
        beat = {"key": "ha|beat", "name": "HA|HeartbeatUptimeCheckInterval", "unit": "Second(s)", "type": "stat"}
        said = reply({"h8": {beat["key"]: 90000}, "h9": {}}, beat)
        self.assertIn("| esx08.rainbow.lab | 90000 |", said)
        self.assertIn("HeartbeatUptimeCheckInterval (Second(s))", said)
        for name in ("System|Uptime", "Guest|OS Uptime", "Sys|uptime_latest", "UPTIME"):
            self.assertTrue(uptime.is_attribute(name), name)
        for name in ("System|Uptime|Days", "HA|HeartbeatUptimeCheckInterval", "Sys|Uptimes", "Sys|Downtime"):
            self.assertFalse(uptime.is_attribute(name), name)

    def test_the_sentence_path_reads_order_threshold_and_period(self):
        out = ask("호스트 업타임 알려줘")
        self.assertEqual(hosts_in(out), ["esx08.rainbow.lab", "esx09.rainbow.lab", "esx10.rainbow.lab"])
        self.assertIn("| esx09.rainbow.lab | 82일 21시간 (7,161,065초) |", out["reply"])
        out = ask("업타임 긴 호스트 2대")
        self.assertEqual(hosts_in(out), ["esx09.rainbow.lab", "esx08.rainbow.lab"])
        self.assertEqual(out["used"].get("uptime_top"), 2)
        out = ask("업타임 60일 넘은 호스트")
        self.assertEqual(hosts_in(out), ["esx08.rainbow.lab", "esx09.rainbow.lab"])
        self.assertTrue(out["reply"].startswith("호스트 2개의"), out["reply"])
        out = ask("지난 7일 호스트 업타임")
        self.assertIn("업타임은 지금 값이라 '지난 7일' 기간은 쓰지 않음", out["reply"].splitlines()[0])
        self.assertEqual(len(hosts_in(out)), 3)

    def test_a_name_said_in_the_sentence_is_that_host_only(self):
        # main: "esx08 업타임" no_match, "esx08 호스트 업타임" every host.
        for q in ("esx08 업타임", "esx08 업타임 알려줘", "esx08 호스트 업타임", "esx08.rainbow.lab 의 업타임은?",
                  "esx08의 업타임 얼마야", "ESX08 가동 시간 좀 보여줘", "esx08 host uptime", "esx08 업타임 현재 값"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertTrue(out.get("ok"), out)
                self.assertEqual(hosts_in(out), ["esx08.rainbow.lab"])
                self.assertTrue(out["reply"].startswith("호스트 1개의 System Uptime입니다."), out["reply"])
        out = ask("지난 7일 esx08 업타임")
        self.assertEqual(hosts_in(out), ["esx08.rainbow.lab"])
        self.assertIn("업타임은 지금 값이라 '지난 7일' 기간은 쓰지 않음", out["reply"].splitlines()[0])

    def test_a_short_name_that_is_both_a_host_and_a_vm_is_not_guessed(self):
        # #1127 QA F1: a nested-ESXi VM named "esx10" beside the host esx10.rainbow.lab -- VirtualMachine comes first in
        # the catalog order, so "esx10 업타임" answered with the VM's table. With no kind said it is main's route now.
        objects = dict(S.OBJECTS, nv=("esx10", "VirtualMachine"))

        def ask_with(q, named=True):
            real = uptime.named
            if not named:
                uptime.named = lambda request: ""
            try:
                return S.ask(q, svc=S.service(SentenceFake(objects)))
            finally:
                uptime.named = real
        for q in ("esx10 업타임", "esx10 가동 시간 얼마야", "esx10 업타임 알려줘"):
            with self.subTest(q=q):
                self.assertEqual(ask_with(q), ask_with(q, named=False))
        # A kind said, or the full host name, still picks the one asked.
        out = ask_with("esx10 호스트 업타임")
        self.assertNotIn("가상 머신", out.get("reply", "").splitlines()[0] if out.get("reply") else "")
        self.assertEqual(hosts_in(ask_with("esx08 업타임")), ["esx08.rainbow.lab"])

    def test_a_plural_kind_word_is_not_taken(self):
        # #1127 Codex P2: "esx08 VMs uptime" passed as no kind and gave the host's uptime; plurals keep main's route.
        for q in ("esx08 VMs uptime", "web-01 hosts uptime", "esx08 hosts uptime"):
            with self.subTest(q=q):
                self.assertEqual(uptime.named(q), "")
                self.assertEqual(ask(q), ask(q, named=False))
        self.assertEqual(uptime.named("esx08 host uptime"), "esx08")

    def test_uptime_inside_the_name_is_not_the_uptime_word(self):
        # #1127 QA F2: the uptime word must be said outside the name.
        for q in ("esx08-uptime01 호스트 알려줘", "uptimerobot-01 VM 알려줘"):
            with self.subTest(q=q):
                self.assertEqual(uptime.named(q), "")
        self.assertEqual(uptime.named("esx08-uptime01 업타임"), "esx08-uptime01")

    def test_what_the_name_rule_does_not_take_is_main_to_the_byte(self):
        # Another word, two names, a scope that is a cluster, a name that is no object, a negation or condition: main.
        for q in ("esx08 업타임 긴 순", "esx08 esx09 업타임", "ks-mgmt-cl01 호스트 업타임", "ks-mgmt-cl01 업타임",
                  "esx99 업타임", "esx08 업타임 말고 CPU", "esx08 업타임 0이면 정상이야?", "esx08 업타임 30일 넘었어?",
                  "esx08 제외하고 호스트 업타임", "esx08 VM 업타임", "esx08 업타임 리셋 원인", "esx08 CPU 사용률", "호스트 업타임 긴 순 2대"):
            with self.subTest(q=q):
                self.assertEqual(ask(q), ask(q, named=False))

    def test_the_allow_list_itself(self):
        self.assertEqual(uptime.named("esx08 업타임"), "esx08")
        self.assertEqual(uptime.named("esx08 업 타임은?"), "esx08")
        for q in ("esx08 업타임 긴 순", "esx08 esx09 업타임", "esx08 CPU", "esx08 업타임 이상해", "esx08 업타임 안 나와",
                  "esx08 업타임 짧은 이유", "업타임 알려줘", "esx08 업타임 그리고 CPU"):
            self.assertEqual(uptime.named(q), "", q)

    def test_a_cut_table_with_its_rest_line_stays_under_the_cap(self):
        hosts = {f"h{i}": f"esx{i:02d}.rainbow.lab" for i in range(60)}
        values = {rid: {UPTIME["key"]: 86400.0 * (i + 1)} for i, rid in enumerate(hosts)}
        for cap in (600, 1000, 1500, 2800):
            with self.subTest(cap=cap):
                svc = T.service(T.Lab())
                out = svc._catalog_reply("호스트", dict(hosts), [UPTIME], values, cap, "호스트 업타임 알려줘")
                self.assertIn("'나머지 보여줘' 로.", out["reply"])
                self.assertLessEqual(wire_len(out), cap)


if __name__ == "__main__":
    unittest.main()
