"""12-22 Ops 후속 묶음: #956 O-62·O-63, #1151 F4(길이 0 기간), #1134 F-1·F-4·F-5.
The 12-22 Ops follow-ups: #956 O-62 and O-63, #1151 F4 (a zero-length period), #1134 F-1, F-4 and F-5.

O-62. 알림 기간 떼기(_ALERT_PERIOD)가 모르는 기간 꼴("in the last 24 hours", "지난 30분")과 허용 목록 밖 낱말("없어?", "심각")에서
      vSAN·CPU·메모리 조건이 말없이 빠지고 그 기간 알림 전부가 나갔다. 기간 꼴은 읽는 쪽이 읽는 것까지 넓히고, 그래도 걸지 않는
      조건은 첫 줄에 "질문의 vSAN 조건은 거르지 않았습니다(filter not applied)" 로 적는다.
O-63. "Expiration notice raised at <발생 시각>. License expires on …" 의 expir 가 발생 시각을 만료일로 읽게 했다.
F4.   "지난 0시간" 은 시작과 끝이 같은 빈 창으로 읽혀 "14:00 ~ 14:00" 의 목록이 나갔다.
F-1.  제외 꼴이 제품 낱말 바로 뒤만 보아 "Avi 상태 말고 VM 상태" 가 Avi 로 넘어갔다.
F-4.  "web-01 VM 조회" 가 종류 전체 목록이었다.
F-5.  "vCenter 로그 파티션 사용률" 이 CPU Usage 표였다.
2회차(#1153 QA): F-5·O-63 은 열린 집합을 허용 목록으로 막아 정상 질문·유효한 만료일을 깼다 -- 닫힌 쪽(자원 낱말, 발생을 말하는 꼴)만 뺀다.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_ops_1222_followups
"""
from __future__ import annotations

import datetime as _d
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_alert_scope_447 as S        # noqa: E402
import test_alert_topics_943 as A       # noqa: E402
import test_generic_list_1134 as G      # noqa: E402
import test_smoke as SM                 # noqa: E402
from product_mcp import catalog, elsewhere   # noqa: E402
from product_mcp.tools import ToolService, wire_len   # noqa: E402

NOT_APPLIED = "조건은 거르지 않았습니다(filter not applied)"
ALL_NINE = "알림(Alerts) 9건 중 9건"


def first(out):
    return (out.get("reply") or out.get("suggested_reply") or str(out)).splitlines()[0]


def alerts(q, **kw):
    return S._ask(A.Lab158(), q, **kw)


class O62PeriodShapesKeepTheFilter(unittest.TestCase):
    """점검표 7꼴(때 낱말)·10꼴(영어)·3꼴(어미): 읽는 기간 꼴이면 조건이 남는다."""

    def setUp(self):
        SM.pin_clock_kst(self)

    def test_the_issue_sentences_keep_the_vsan_or_cpu_filter(self):
        for q, head in (("vsan alerts in the last 24 hours", "vSAN 객체(vSAN objects)의 알람 4건"),
                        ("지난 30분 CPU 알림", "'cpu' 포함된 알람 2건"),
                        ("오늘 vSAN 알림 없어?", "vSAN 객체(vSAN objects)의 알람 4건"),
                        ("vSAN 알림 없어?", "vSAN 객체(vSAN objects)의 알람 4건"),
                        ("지난 30분 vSAN 알림", "vSAN 객체(vSAN objects)의 알람 4건"),
                        ("지난 30분 메모리 알림", "'memory' 포함된 알람 1건"),
                        ("cpu alerts in the last 24 hours", "'cpu' 포함된 알람 2건"),
                        ("over the past 7 days cpu alerts", "'cpu' 포함된 알람 2건"),
                        ("vsan alarms for the last 2 days", "vSAN 객체(vSAN objects)의 알람 4건"),
                        ("CPU 알림 없나요", "'cpu' 포함된 알람 2건")):
            with self.subTest(q=q):
                self.assertIn(head, first(alerts(q)))

    def test_none_is_an_asking_word_only_at_the_end(self):
        for q, head in (("vSAN 알림 없어", "vSAN 객체"), ("vSAN 알림 없어요?", "vSAN 객체"), ("vSAN 알림 없는지 확인해줘", "vSAN 객체"),
                        ("CPU 알림은 없어? 메모리 알림은?", "'cpu' 또는 'memory' 포함된 알람 3건")):
            with self.subTest(q=q):
                self.assertIn(head, first(alerts(q)))
        for q in ("vSAN 없어 알림 보여줘", "CPU 알림 없어 메모리 알림", "CPU 필요 없어 메모리 알림"):
            with self.subTest(q=q):
                self.assertTrue(first(alerts(q)).startswith("알림(Alerts) 진행 중(ACTIVE) 9건"))
                self.assertIn(NOT_APPLIED, first(alerts(q)))

    def test_during_is_a_period_head(self):
        self.assertIn("vSAN 객체(vSAN objects)의 알람 4건", first(alerts("vsan alerts during the last 3 hours")))

    def test_an_unread_period_word_still_keeps_main(self):
        # 읽는 쪽이 읽지 않는 꼴은 떼지 않는다(본문에 기간이 없는데 조건만 걸면 거짓 기간) -- 남는 낱말이라 조건 없음 + 안내 줄.
        # A shape the reader does not take is not taken off; it is a word left over, so no filter and the remark.
        out = alerts("지난 24시간 vSAN 알림 중 최근 몇 시간")
        self.assertTrue(first(out).startswith(ALL_NINE), first(out))
        self.assertIn("질문의 vSAN " + NOT_APPLIED, first(out))


class O62AFilterNotAppliedIsSaid(unittest.TestCase):
    """점검표 1꼴(부정·제외)·5꼴(같은 뜻)·12꼴(꼬리): 걸지 않은 조건은 첫 줄이 말한다."""

    def setUp(self):
        SM.pin_clock_kst(self)

    def test_the_period_list_says_which_filter_it_did_not_apply(self):
        for q, said in (("지난 24시간 심각 vSAN 알림", "vSAN"), ("지난 24시간 vSAN 말고 알림", "vSAN"),
                        ("지난 24시간 vSAN 외 알림", "vSAN"), ("어제 vSAN 알림 빼고", "vSAN"),
                        ("지난 24시간 심각한 CPU 알림", "CPU"), ("last 24 hours non-vsan alerts", "vSAN")):
            with self.subTest(q=q):
                line = first(alerts(q))
                self.assertTrue(line.startswith(ALL_NINE), line)       # the gateway reads this head
                self.assertIn(f"질문의 {said} {NOT_APPLIED}", line)

    def test_the_tiered_and_oldest_lists_and_the_summary_say_it_too(self):
        for q, said, head in (("vSAN CPU 알림", "vSAN·CPU", "알림(Alerts) 진행 중(ACTIVE) 9건"),
                              ("CPU 경합 알림", "CPU", "알림(Alerts) 진행 중(ACTIVE) 9건"),
                              ("vSAN 알림은 필요 없고 메모리 알림", "vSAN·메모리(memory)", "알림(Alerts) 진행 중(ACTIVE) 9건"),
                              ("가장 오래된 vSAN 경합 알림", "vSAN", "알림(Alerts) 진행 중(ACTIVE) 9건 중 가장 오래 열린"),
                              ("호스트 CPU 경합 알림", "CPU", "질문의 CPU 조건은 거르지 않음(filter not applied) -- 호스트(HostSystem)"),
                              ("지난 24시간 심각 vSAN 알림 현황", "vSAN", "질문의 vSAN 조건은 거르지 않음(filter not applied) -- ")):
            with self.subTest(q=q):
                line = first(alerts(q))
                self.assertTrue(line.startswith(head), line)
                self.assertIn(f"질문의 {said} 조건은 거르지 않", line)

    def test_sentences_whose_filter_applies_or_that_say_none_are_untouched(self):
        for q in ("지난 24시간 알림", "알림 보여줘", "vSAN 알림 보여줘", "CPU 알림", "지난 24시간 vSAN 알림", "심각한 알림",
                  "호스트 알림", "GPU 알림 있어?", "가장 오래된 알림"):
            with self.subTest(q=q):
                self.assertNotIn("filter not applied", alerts(q).get("reply") or "")

    def test_a_quoted_name_filter_that_was_applied_is_not_called_unapplied(self):
        # 따옴표 속 낱말은 알림 이름으로 실제 걸렀다(#1153 QA P2-4). / Quoted words did filter by alert name (#1153 QA P2-4).
        for q in ('"CPU usage" 알림 지난 24시간', '"vSAN cluster compliance" 알림', '"VM CPU utilization" 알림 있어?',
                  '"Memory usage" 알림 보여줘', "'Region Quota Memory usage' 알림"):
            with self.subTest(q=q):
                self.assertNotIn("거르지 않", alerts(q).get("reply") or "")
        for q, said in (("심각한 vSAN 알림", "vSAN"), ("CPU 말고 메모리 알림", "CPU·메모리(memory)"), ("메모리 사용량 알림", "메모리(memory)"),
                        ('"VM CPU utilization" 심각한 메모리 알림', "메모리(memory)")):
            with self.subTest(q=q):
                self.assertIn(f"질문의 {said} 조건은 거르지 않", first(alerts(q)))

    def test_the_remark_fits_every_cap(self):
        for cap in (600, 1000, 1500, 2800):
            for q in ("지난 24시간 심각 vSAN 알림", "vSAN CPU 알림", "가장 오래된 vSAN 경합 알림", "호스트 CPU 경합 알림"):
                with self.subTest(cap=cap, q=q):
                    out = alerts(q, budget=cap)
                    self.assertLessEqual(wire_len(out), cap)
                    # 600 에서 행 하나만 남아도 넘치면 짧은 꼴("vSAN 조건 미적용.") / the short form at a tight cap
                    self.assertRegex(first(out), r"filter not applied|조건 미적용")
        self.assertIn(" vSAN 조건 미적용.", first(alerts("지난 24시간 심각 vSAN 알림", budget=600)))


class O63TheRaiseTimeIsNotTheExpiry(unittest.TestCase):
    day, at = staticmethod(ToolService._license_msg_day), staticmethod(ToolService._license_msg_at)

    def test_an_expiration_notice_raised_at_is_the_raise_time(self):
        msg = "Expiration notice raised at Dec 10, 2026 1:00:00 AM. License expires on Dec 20, 2026."
        self.assertEqual(self.day(msg), _d.date(2026, 12, 20))
        self.assertIsNone(self.at(msg))
        msg = "Expiration notice raised at Dec 10, 2026 1:00:00 AM. License expires on Dec 20, 2026 11:00:00 PM."
        self.assertEqual(self.at(msg), _d.datetime(2026, 12, 20, 23, tzinfo=_d.timezone.utc))
        msg = "License expiry notice generated on Dec 10, 2026 1:00:00 AM; license expires on Dec 20, 2026"
        self.assertEqual(self.day(msg), _d.date(2026, 12, 20))

    def test_a_raise_time_alone_is_no_expiry_at_all(self):
        # 발생 시각뿐이면 만료 칸은 "-" 다 -- 발생일을 만료일로 적지 않는다(#1153 QA P2-3 에 이어 정함).
        # With only a raise time the expiry cell is "-", never the day the alert came (settled with #1153 QA P2-3).
        for msg in ("Expiration notice raised at Dec 10, 2026 1:00:00 AM", "Raised Dec 10, 2026. License will expire soon.",
                    "라이선스 만료 알림 발생: 2026-12-10", "라이선스 만료 알림이 2026-12-10에 발생했습니다"):
            with self.subTest(msg=msg):
                self.assertIsNone(self.day(msg))
                self.assertIsNone(self.at(msg))

    def test_other_ways_to_say_when_the_alert_came_are_left_out(self):
        for lead in ("Expiration notice at Dec 10, 2026.", "License expiry checked on Dec 10, 2026 1:00:00 AM.",
                     "Expiration warning generated: Dec 10, 2026;", "Expiry alert triggered on Thu Dec 10, 2026.",
                     "만료 알림 발생 시각: 2026-12-10,", "만료 알림 생성일은 2026-12-10,", "만료 알림이 2026-12-10 01:00에 발생,"):
            with self.subTest(lead=lead):
                self.assertEqual(self.day(lead + " License expires on Jan 17, 2027"), _d.date(2027, 1, 17))

    def test_a_check_or_warning_of_the_expiry_itself_is_the_expiry(self):
        for msg in ("라이선스 만료 확인: Jan 5, 2027", "라이선스 만료일 확인 Jan 5, 2027", "라이선스 만료 점검: 2027-01-05",
                    "License expiry warning on Jan 5, 2027", "Raised at Dec 19, 2026. License expiry warning on Tue Jan 5, 2027"):
            with self.subTest(msg=msg):
                self.assertEqual(self.day(msg), _d.date(2027, 1, 5))
        for msg in ("라이선스 확인: Dec 10, 2026", "라이선스 만료 확인 시각: Dec 10, 2026", "License warning on Dec 10, 2026"):
            with self.subTest(msg=msg):
                self.assertIsNone(self.day(msg))

    def test_any_wording_of_the_expiry_after_a_raise_time_is_the_expiry(self):
        for said in ("License will expire in 26 days on Jan 17, 2027.", "License for vCenter Server expires on Sun Jan 17, 2027.",
                     "라이선스가 만료됩니다: Jan 17, 2027", "License expires at midnight on Jan 17, 2027", "License expires after Jan 17, 2027",
                     "License expires no later than Jan 17, 2027", "License expires for host esx08 on Jan 17, 2027",
                     "Expiration date for license 1234 is Jan 17, 2027", "expiry_date = 2027-01-17", 'Expiration date "Jan 17, 2027"',
                     "라이선스 만료까지 26일(2027-01-17)", "License expires Tuesday, Jan 17, 2027"):
            with self.subTest(said=said):
                self.assertEqual(self.day("Raised at Dec 19, 2026 1:00:00 AM. " + said), _d.date(2027, 1, 17))
                self.assertIsNone(self.at("Raised at Dec 19, 2026 1:00:00 AM. " + said))
        self.assertEqual(self.at("License will expire in 26 days on Jan 17, 2027 1:00:00 AM"),
                         _d.datetime(2027, 1, 17, 1, tzinfo=_d.timezone.utc))

    def test_the_words_that_call_a_date_the_expiry_still_do(self):
        for msg, day in (("License will expire soon on Dec 15, 2026. ", _d.date(2026, 12, 15)),
                         ("License on esx08 and ks-nsx9-mgr-01 expires 5 Jan 2027", _d.date(2027, 1, 5)),
                         ("License AB0CD-1234E-56F7G-8H9J0-K1L2M의 만료일은 Dec 15, 2026", _d.date(2026, 12, 15)),
                         ("라이선스 만료 예정일: 2026-12-20", _d.date(2026, 12, 20)),
                         ("License key 1A2B3-4C5D6-7E8F9-0G1H2-3J4K5.Expires Dec 15, 2026", _d.date(2026, 12, 15)),
                         ("Raised at Dec 10, 2026. The expiration date is Dec 20, 2026", _d.date(2026, 12, 20)),
                         ("License for ks-vc01.rainbow.lab (10.10.20.5) expires on 2026-12-20", _d.date(2026, 12, 20))):
            with self.subTest(msg=msg):
                self.assertEqual(self.day(msg), day)
        for msg in ("License valid until Dec 15, 2026 11:00:00 PM", "License expiring at Dec 15, 2026 11:00:00 PM",
                    "The expiration date is Dec 15, 2026 11:00:00 PM"):
            with self.subTest(msg=msg):
                self.assertEqual(self.at(msg), _d.datetime(2026, 12, 15, 23, tzinfo=_d.timezone.utc))


class F4AZeroLengthPeriodIsNotRead(unittest.TestCase):
    def setUp(self):
        SM.pin_clock_kst(self)

    def test_a_zero_count_is_refused_like_an_off_calendar_period(self):
        for q, said in (("지난 0시간 알림", "지난 0시간"), ("지난 0일 알림", "지난 0일"), ("last 0 hours alerts", "last 0 hours"),
                        ("최근 0주 알림", "최근 0주"), ("esx08 지난 0시간 CPU 사용률 추이", "지난 0시간"),
                        ("0일간 알림", "0일간"), ("0분 동안 알림", "0분 동안")):
            with self.subTest(q=q):
                out = G.ask(q)
                self.assertEqual(out.get("error"), "no_match", out)
                self.assertIn(f"'{said}' 부분을", out["suggested_reply"])

    def test_a_clock_zero_and_real_periods_are_read(self):
        svc = S._svc(A.Lab158())
        for q in ("오늘 10시 0분부터 알림", "지난 1시간 알림", "지난 30분 알림", "오늘 0시부터 알림", "지난 10시간 알림",
                  "0시간 넘게 켜진 호스트"):
            with self.subTest(q=q):
                self.assertIsNone(svc._off_calendar(q))
                self.assertIsNotNone(svc._parse_time_range(q))


class F1AnExclusionAfterAHeadWord(unittest.TestCase):
    def test_a_product_turned_down_after_its_head_word_is_not_handed_over(self):
        for q in ("Avi 상태 말고 VM 상태", "Avi 상태는 말고 VM 상태", "Avi 상태말고 VM", "avi status other than vm",
                  "avi list except VMs", "보안 그룹 목록 말고 VM", "보안 그룹 리스트 말고 VM", "보안 그룹 목록은 빼고 VM 목록",
                  "로그 수집 말고 VM 상태", "로그 수집 상태 말고 호스트 상태", "NI 상태 말고 VM", "로그 상세 정보 말고 VM"):
            with self.subTest(q=q):
                self.assertIsNone(elsewhere.owner_topic(q))
        for q in ("Avi 상태 말고 VM 상태", "로그 수집 말고 VM 상태"):
            with self.subTest(q=q, path="query"):
                self.assertTrue(G.ask(q).get("reply", "").startswith("Operations 의 VM 목록입니다"))

    def test_a_head_word_that_is_itself_excluded_keeps_the_product(self):
        # "수집 제외·수집 없이" 는 수집의 상태를 묻는 말이지 로그를 물리치는 말이 아니다(#1153 QA P2-5).
        # "수집 제외/없이" states the collection's own condition; it does not turn the logs down (#1153 QA P2-5).
        for q, topic in (("로그 수집 제외 호스트", elsewhere.LOGS), ("로그 수집 제외된 호스트 있어?", elsewhere.LOGS),
                         ("syslog 수집 제외 호스트", elsewhere.LOGS), ("로그 수집이 제외된 VM", elsewhere.LOGS),
                         ("로그 수집 없이 운영되는 호스트 있어?", elsewhere.LOGS),
                         ("보안 그룹 정보 없이 만든 VM", elsewhere.SECURITY_GROUP),
                         ("로그 수집 아닌 호스트 상태", elsewhere.LOGS)):
            with self.subTest(q=q):
                self.assertIs(elsewhere.owner_topic(q), topic)
                self.assertEqual(G.ask(q).get("topic"), topic.key)
        for q in ("로그 제외 호스트", "syslog 제외하고 호스트", "보안 그룹 없이 VM"):          # main: right after the word
            with self.subTest(q=q):
                self.assertIsNone(elsewhere.owner_topic(q))

    def test_an_exclusion_on_another_word_keeps_the_product(self):
        for q, topic in (("Avi 가상 서비스 중 비활성 빼고 보여줘", elsewhere.AVI), ("Avi 상태", elsewhere.AVI),
                         ("VM 상태 말고 Avi 상태", elsewhere.AVI), ("로그 수집 안 되는 호스트 빼고", elsewhere.LOGS),
                         ("로그 수집 상태 알려줘 VM 말고", elsewhere.LOGS), ("Avi 상태 그리고 VM 말고", elsewhere.AVI),
                         ("Avi 컨트롤러 상태 말고 VM", elsewhere.AVI), ("보안 그룹 목록 보여줘", elsewhere.SECURITY_GROUP),
                         ("로그 수집 상태", elsewhere.LOGS)):
            with self.subTest(q=q):
                self.assertIs(elsewhere.owner_topic(q), topic)


class F4NamedObjectNarrowsTheList(unittest.TestCase):
    """점검표 8꼴(이름)·1꼴(제외)·3꼴(조사)·12꼴(꼬리)·14꼴: 좁히는 것은 이름 + 종류 + 묻는 말뿐인 문장만."""

    def test_a_name_and_asking_words_only_narrow_the_list(self):
        for q, name in (("app-01 VM 조회", "app-01"), ("app-01 VM 상태", "app-01"), ("ESX08 호스트 조회", "ESX08"),
                        ("esx08.rainbow.lab 호스트 상태", "esx08.rainbow.lab"), ("esx08 호스트", "esx08"),
                        ("web-01 VM 정보 알려줘", "web-01"), ("web-01 VM 의 상태 보여줘", "web-01"), ("show esx08 host status", "esx08")):
            with self.subTest(q=q):
                reply = G.ask(q)["reply"]
                self.assertIn(f"이름 '{name}' 로 좁힌 1개입니다(narrowed to the name", reply.splitlines()[0])
                self.assertEqual(sum(1 for ln in reply.splitlines() if ln.startswith("| ") and "이름" not in ln), 1)
        reply = G.ask("app-01 app-02 VM 조회")["reply"]
        self.assertIn("이름 'app-01·app-02' 로 좁힌 2개", reply)

    def test_any_other_word_beside_the_name_says_the_name_was_not_applied(self):
        for q, name in (("esx08 호스트 얼마나 켜져 있었어", "esx08"), ("esx08 빼고 호스트 상태", "esx08"),
                        ("VM esx08 빼고", "esx08"), ("esx08 말고 호스트 조회", "esx08"), ("esx08 호스트 목록", "esx08"),
                        ("INC-1234 호스트 상태", "INC-1234"), ("CVE-2024-37085 호스트 상태", "CVE-2024-37085"),
                        ("app-01 VM 상태 어제랑 같아?", "app-01"),
                        # 묻는 말은 낱말 전체로만("상태이력" 은 "상태" 가 아니다) / asking words as whole tokens only
                        ("esx08 호스트 상태이력", "esx08")):
            with self.subTest(q=q):
                line = first(G.ask(q))
                self.assertIn(f"'{name}' 로 거르지 않은 전체 목록", line)
                self.assertIn("(not filtered by it)", line)
                self.assertNotIn("이름 '", line)          # INC-1234, A100 are no names (#1153 QA P3-4)
                self.assertNotIn("좁힌", line)

    def test_a_name_not_among_the_rows_says_so(self):
        for q, name, missed in (("ks-mgmt-cl01 VM 상태", "ks-mgmt-cl01", "ks-mgmt-cl01"), ("db-99 VM 조회", "db-99", "db-99"),
                                ("app-01 db-99 VM 조회", "app-01·db-99", "db-99")):
            with self.subTest(q=q):
                line = first(G.ask(q))
                # 33대 중 20대만 읽었다: "없음" 은 읽은 20개의 말이고, 전체 수는 읽은 수라 부르지 않는다(#1153 QA P3-3).
                # Only 20 of 33 were read: "없음" is about those 20, and the whole count is not called read (#1153 QA P3-3).
                self.assertIn(f"'{name}' 로 거르지 않은 전체 목록(읽은 20개에는 '{missed}' 없음)(not filtered by it), "
                              "전체 33개 중 20개 표시", line)
                self.assertNotIn("읽은 33개", line)

    def test_a_sentence_without_a_name_is_as_before(self):
        for q in ("VM 상태", "호스트 조회", "Avi 상태 말고 VM 상태"):
            with self.subTest(q=q):
                line = first(G.ask(q))
                self.assertNotIn("이름 '", line)
                self.assertTrue(line.startswith("Operations 의 "), line)

    def test_a_kind_word_of_another_kind_or_a_generic_list_is_not_narrowed(self):
        # 다른 종류 낱말은 범위다 / another kind word is a scope; the generic (all kinds) list has no kind to match
        for q in ("esx08 호스트의 VM", "esx08 의 VM 상태"):
            with self.subTest(q=q):
                self.assertNotIn("좁힌", first(G.ask(q)))
        svc = G.S.service()
        self.assertFalse(svc._only_names_asked("ks-mgmt-cl01 의 VM", ["ks-mgmt-cl01"], "ClusterComputeResource"))
        self.assertFalse(svc._only_names_asked("esx08 호스트", ["esx08"], ""))
        self.assertTrue(svc._only_names_asked("esx08 호스트", ["esx08"], "HostSystem"))

    def test_the_lines_fit_every_cap(self):
        for cap in (600, 1000, 1500):
            for q in ("ks-mgmt-cl01 VM 상태", "app-01 VM 조회"):
                with self.subTest(cap=cap, q=q):
                    self.assertLessEqual(wire_len(G.ask(q, cap=cap)), cap)


class UsageFake(G.S.SweepFake):
    """QA #1153 의 넓은 카탈로그: 메모리·GPU·파일 시스템·네트워크·스토리지 항목이 있는 종류.
    QA #1153's wider catalog: a kind that also holds memory, GPU, file-system, network and storage items."""
    ITEMS = (("cpu|usage_average", "CPU|Usage", "%"), ("cpu|coreUtilization", "CPU|Core Utilization", "%"),
             ("mem|usage_average", "Memory|Usage", "%"), ("mem|swapused_average", "Memory|Swap Used", "KB"),
             ("net|usage_average", "Network|Usage Rate", "KBps"), ("gpu|usage", "GPU|Usage", "%"),
             ("guestfilesystem|percentage", "Guest File System|Utilization", "%"),
             ("storage|usage_average", "Storage|Total Usage", "KBps"))

    async def send(self, prepared):
        path = str(prepared.url).split("?")[0]
        if prepared.method == "GET" and "/resourcekinds/" in path and path.endswith("/statkeys"):
            return 200, {"resourceTypeAttributes": [dict(key=k, name=n, unit=u) for k, n, u in self.ITEMS]}, {}
        return await super().send(prepared)


def usage(q):
    return G.ask(q, client=UsageFake(G.OBJECTS))


class F5AResourceWordBeforeUsageIsNotTheCpuTable(unittest.TestCase):
    def test_a_resource_no_item_measures_is_refused(self):
        for q, word in (("vCenter 로그 파티션 사용률", "파티션"), ("vCenter 로그파티션사용률", "파티션"),
                        ("vCenter 파티션의 사용률", "파티션"), ("vCenter 디스크 파티션별 사용률", "파티션"),
                        ("vCenter 스레드 사용률", "스레드"), ("vCenter 스레드 사용률 왜 높아", "스레드"),
                        ("vCenter 데이터베이스 사용률", "데이터베이스"), ("vCenter 디비 사용률", "디비"),
                        ("호스트 스토리지 사용률", "스토리지"), ("호스트 스왑 사용률", "스왑"),
                        ("vcenter log partition usage", "partition"), ("vcenter db usage", "db"), ("vcenter threads usage", "thread")):
            with self.subTest(q=q):
                out = usage(q)
                self.assertEqual(out.get("error"), "no_match", out)
                self.assertIn(f"'{word}' 에 해당하는 항목을 찾지 못했습니다", out["suggested_reply"])

    def test_a_resource_an_item_measures_is_answered_by_it(self):
        for q, item in (("vcenter memory usage", "Memory Usage (%)"), ("host ram usage", "Memory Usage (%)"),
                        ("VM 지피유 사용률", "GPU Usage (%)"), ("VM 파일시스템 사용률", "Guest File System Utilization (%)"),
                        ("VM 파일 시스템 사용률", "Guest File System Utilization (%)"),
                        ("vm guest filesystem usage", "Guest File System Utilization (%)"),
                        ("vm guest file system usage", "Guest File System Utilization (%)"),
                        ("host storage usage", "Total Usage (KBps)"),          # main: the catalog holds the English word
                        ("호스트 네트워크 대역폭 사용률", "Usage Rate (KBps)"), ("호스트 대역폭 사용률", "Usage Rate (KBps)"),
                        ("호스트 스왑 사용량", "Swap Used (KB)")):
            with self.subTest(q=q):
                line = first(usage(q))
                self.assertIn(item, line)
                self.assertNotIn("CPU", line)
        # 메모리 항목이 없는 종류에서는 거절이다 / refused where the kind has no memory item
        self.assertEqual(G.ask("vcenter memory usage").get("error"), "no_match")

    def test_a_list_of_resources_is_answered_without_the_one_no_item_measures(self):
        # 못 맞춘 하나 때문에 답 전체가 거절됐다(#1153 재QA N-1). / One unmatched resource had the whole answer refused.
        for q in ("클러스터 CPU, 메모리, 스토리지 사용률", "vCenter CPU 메모리 스토리지 사용률", "호스트 CPU 메모리 스토리지 사용률",
                  "vCenter CPU 메모리와 파티션 사용률"):
            with self.subTest(q=q):
                line = first(usage(q))
                self.assertIn("CPU Usage (%)", line)
                self.assertIn("Memory Usage (%)", line)
                self.assertRegex(line, "'(?:스토리지|스왑|파티션)' 에 해당하는 항목은 찾지 못했습니다")
        # A listed 스왑 has its own column (Swap Used, KB) since #1068: shown, it is not called missing (#1188 QA r2).
        line = first(usage("vCenter CPU, 메모리, 스왑 사용률"))
        self.assertIn("CPU Usage (%), Memory Usage (%), Swap Used (KB)입니다.", line)
        self.assertNotIn("찾지 못했습니다", line)
        for q in ("vCenter CPU 램 사용률", "vCenter CPU, 램 사용률"):
            with self.subTest(q=q):
                line = first(usage(q))
                self.assertIn("CPU Usage (%)", line)
                self.assertIn("Memory Usage (%)", line)
                self.assertNotIn("찾지 못했습니다", line)
        line = first(usage("vCenter CPU, 스토리지 사용률"))
        self.assertIn("CPU Usage (%)입니다. '스토리지' 에 해당하는 항목은 찾지 못했습니다(not found).", line)
        # 남는 자원이 없거나, 앞 낱말이 꾸밈말이거나, 사용률 항목이 없는 자원이면 거절 그대로
        # Still refused: nothing left to answer, a qualifying word before it, or another resource with no usage item
        for q in ("vCenter 로그 파티션 사용률", "호스트 스토리지 사용률", "VM 디스크 캐시 사용률", "vCenter CPU 스레드 사용률",
                  "vCenter 메모리 스왑 사용률", "호스트 스냅샷, 스토리지 사용률"):
            with self.subTest(q=q):
                out = usage(q)
                self.assertEqual(out.get("error"), "no_match")
                self.assertIn("에 해당하는 항목을 찾지 못했습니다", out["suggested_reply"])

    def test_every_resource_listed_is_answered_or_named(self):
        # D-1: 사용률 바로 앞 하나만 읽어 나머지는 답에도 안내에도 없었다. / Only the word right before was read.
        cpu, mem, gpu = "CPU Usage (%)", "Memory Usage (%)", "GPU Usage (%)"
        for q, items, missing in (
                ("VM CPU, 램, 스토리지 사용률", (cpu, mem), "스토리지"), ("VM 메모리, 지피유, 스토리지 사용률", (mem, gpu), "스토리지"),
                ("호스트 CPU, 스토리지, 디비 사용률", (cpu,), "스토리지·디비"), ("호스트 스토리지, CPU, 메모리 사용률", (cpu, mem), "스토리지"),
                ("VM 램, 스토리지 사용률", (mem,), "스토리지"), ("VM 램과 지피유 사용률", (mem, gpu), ""),
                ("VM CPU 와 램, 그리고 지피유의 사용률", (cpu, mem, gpu), ""), ("VM CPU/램/디비별 사용률", (cpu, mem), "디비"),
                ("vm cpu, ram and db usage", (cpu, mem), "db"), ("VM CPU 사용률, 스토리지 사용률", (cpu,), "스토리지"),
                # 빈칸으로만 이은 셋부터는 나열이다 / three or more joined by blanks alone are a list
                ("vCenter CPU 메모리 스왑 사용률", (cpu, mem), ""), ("VM CPU 램 스토리지 사용률", (cpu, mem), "스토리지"),
                ("VM CPU, 파티션 사용률", (cpu,), "파티션")):
            with self.subTest(q=q):
                line = first(usage(q))
                self.assertEqual({c for c in (cpu, mem, gpu) if c in line}, set(items), line)
                if missing:
                    self.assertIn(f"입니다. '{missing}' 에 해당하는 항목은 찾지 못했습니다(not found)", line)
                else:
                    self.assertNotIn("찾지 못했습니다", line)
        out = usage("VM 스토리지/디비 사용률")
        self.assertEqual(out.get("error"), "no_match")
        self.assertIn("'스토리지·디비' 에 해당하는 항목을", out["suggested_reply"])
        line = first(usage("VM CPU, 디스크 캐시 사용률"))          # beside another item 디스크 캐시 is one of a list
        self.assertIn("'디스크' 에 해당하는 항목을 찾지 못했습니다", line)
        # 나열한 다른 자원에 사용률 항목이 없으면 그 자원의 딴 항목(전원 상태)을 대신 내지 않는다.
        # A listed resource with no usage item does not bring another of its items (power state) into the table.
        attrs = [dict(key=k, name=n, unit="", type="stat") for k, n in
                 (("cpu", "CPU|Usage"), ("mem", "Memory|Usage"), ("pw", "Power State"))]
        vocab = frozenset().union(*(catalog.tokens(a["name"]) for a in attrs))
        for q, missing in (("전원, 램 사용률", "전원"), ("전원, 스토리지, 디비 사용률", "스토리지·디비")):
            with self.subTest(q=q):
                self.assertEqual(catalog.match(attrs, catalog.query_groups(q, vocab)), ([], missing))

    def test_words_that_are_not_listed_beside_the_usage_are_left_alone(self):
        for q in ("VM 스토리지 네트워크 사용률", "VM 지피유 메모리 사용률", "VM 프로그램, CPU 사용률", "스토리지, 디비 서버 VM CPU 사용률",
                  "VM 스토리지 연결된 호스트 CPU 사용률", "호스트 네트워크 대역폭 사용률"):
            with self.subTest(q=q):
                line = first(usage(q))
                self.assertNotIn("찾지 못했습니다", line)
                self.assertNotIn("GPU", line)

    def test_the_unmatched_line_fits_every_cap(self):
        for cap in (600, 1000, 1500, 2800):
            for q in ("VM CPU, 메모리, 스토리지 사용률", "호스트 CPU 스토리지 사용률"):
                with self.subTest(cap=cap, q=q):
                    out = G.ask(q, cap=cap, client=UsageFake(G.OBJECTS))
                    self.assertLessEqual(wire_len(out), cap)
                    self.assertIn("'스토리지' 에 해당하는 항목은 찾지 못했습니다", first(out))

    def test_every_other_word_keeps_main(self):
        for q in ("호스트들의 사용률", "가상머신들의 사용률", "전체 VM들의 사용률 보여줘", "호스트들은 사용률이 어때", "사용 중인 VM 사용률",
                  "관리 클러스터 사용률 알려줘", "운영 vCenter 사용률", "테스트 VM 사용률", "호스트별 사용률", "호스트 전반적인 사용률",
                  "get vcenter usage", "display vcenter usage", "check host usage", "get host usage", "compare host usage",
                  "what about host usage", "host last week usage", "management cluster usage", "vCenter 사용률", "vCenter CPU 사용률",
                  "vCenter 평균 사용률", "vCenter 지난주 사용률", "show vcenter usage", "vCenter 프로그램 사용률",
                  # 자원 낱말이 사용률 바로 앞이 아니면 다른 말을 꾸민다 / a resource word not right before it qualifies something else
                  "로그 디비 서버 호스트 사용률", "앞으로 사용률이 높아질 데이터스토어의 VM"):
            with self.subTest(q=q):
                self.assertIn("CPU Usage (%)", first(usage(q)))
        self.assertIn("Core Utilization", first(usage("호스트 코어별 사용률")))

    def test_the_groups(self):
        vocab = frozenset({"cpu", "usage", "memory", "network"})
        self.assertIn(("파티션", catalog.USAGE_RESOURCES["파티션"], catalog.WHOLE_ONLY),
                      catalog.query_groups("로그 파티션 사용률", vocab))
        for q in ("메모리 사용률", "전체 사용률", "cpu usage", "memory usage", "호스트들의 사용률", "디스크 사용량", "네트워크 대역폭 사용률",
                  "파티션 있는 호스트 사용률", "ks-db usage", "프로그램 사용률"):
            with self.subTest(q=q):
                self.assertFalse(any(g[2] == catalog.WHOLE_ONLY for g in catalog.query_groups(q, vocab)))


if __name__ == "__main__":
    unittest.main()
