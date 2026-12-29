"""#956 남은 항목 (12-21 묶음): O-61 과 #1079 후속.

O-61. "지난 24시간 vSAN 알림" 이 알림이 아니라 기간 비교 표("… 대비 … 비교 결과입니다")로 갔다 -- 비교 낱말 " vs" 가
      "vsan" 의 머리에 걸렸다(vSphere·VSS 도 같은 꼴). 비교 낱말이 아니게 되면 알림 경로로 오는데, 거기서도 기간 낱말이
      허용 목록 밖이라 vSAN·CPU·메모리 조건이 빠지고 그 기간의 알림 전부가 나갔다 -- 기간은 본문(startTimeRange)이 이미
      싣고 요약표가 기간 줄로 말하므로 거르는 말이 아니다.
#1079 후속 1. 발생 시각이 앞에 오는 알림("Raised at Dec 10 … expires on Dec 20")을 발생일로 읽어 "만료됨, N일 지남".
#1079 후속 3. 전체 월 이름·24시간제 시각("December 15, 2026 23:00:00")은 날짜만 읽어 KST 로 하루 이르게 셌다.
O-15b. VKS 개요의 묶음 문장(이어진 클러스터 셋 이상)·짧은 꼴에 옛 노드 경고가 빠졌다(숫자는 맞음).

#956 leftovers: O-61 (" vs" matched inside "vsan", and a period word dropped the vSAN/CPU/memory alert filter) and
#1079 follow-ups 1 and 3 (the raise date read as the expiry; full month names / 24-hour stamps read as a bare date),
O-15b (the stale-node warning dropped from the VKS overview's shared sentence and short form).
"""
import asyncio
import datetime as _d
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import test_alert_scope_447 as S  # noqa: E402
import test_alert_topics_943 as A  # noqa: E402
import test_smoke as SM  # noqa: E402
from product_mcp.tools import ToolService  # noqa: E402


def first(out):
    return (out.get("reply") or str(out)).splitlines()[0]


class TestAVsanWordIsNoComparison(unittest.TestCase):
    def setUp(self):
        SM.pin_clock_kst(self)

    def test_a_period_and_vsan_alerts_are_the_vsan_alerts_of_that_period(self):
        for q in ("지난 24시간 vSAN 알림", "지난 24시간 동안 vSAN 알림", "최근 24시간 vSAN 알림", "지난 7일 vSAN 알림",
                  "오늘 vSAN 알림", "어제 vSAN 알림 보여줘", "지난 24시간 vSAN 경보", "last 24 hours vsan alerts"):
            with self.subTest(q=q):
                out = S._ask(A.Lab158(), q)
                self.assertNotIn("비교 결과입니다", out.get("reply") or "")
                self.assertIn("vSAN 객체(vSAN objects)의 알람 4건", first(out))
                self.assertNotIn("Region Quota", out["reply"])

    def test_a_period_and_a_cpu_or_memory_word_keep_that_filter(self):
        out = S._ask(A.Lab158(), "지난 24시간 CPU 알림")
        self.assertIn("'cpu' 포함된 알람 2건", first(out))
        out = S._ask(A.Lab158(), "지난 24시간 메모리 알림 있어?")
        self.assertIn("'memory' 포함된 알람 1건", first(out))

    def test_other_vs_words_are_no_comparison_either(self):
        for q in ("지난 24시간 vsphere 알림", "지난 24시간 vSAN 성능"):
            with self.subTest(q=q):
                self.assertFalse(ToolService._COMPARE_VS.search(q.lower()))
                self.assertNotIn("비교 결과입니다", str(S._ask(A.Lab158(), q)))

    def test_a_real_vs_or_comparison_word_is_still_the_comparison_table(self):
        for q in ("지난주 vs 이번주 비교", "지난주 vs. 이번주", "지난 7일 vs 그 전 7일", "지난 24시간 vSAN 알림 vs 그 전",
                  "지난 24시간 vSAN 비교", "지난달 대비 용량 성능 장애 비교"):
            with self.subTest(q=q):
                self.assertIn("비교 결과입니다", first(S._ask(A.Lab158(), q)))

    def test_a_turned_down_vsan_or_another_left_word_keeps_the_period_list(self):
        # The allow-list still holds with a period in front (R977-1): anything else left keeps main's period list.
        for q in ("지난 24시간 vSAN 말고 알림", "지난 24시간 vSAN 외 알림", "어제 vSAN 알림 빼고", "지난 24시간 vSAN 데이터스토어 알림",
                  "지난 24시간 심각한 vSAN 알림", "지난 24시간 알림",
                  # a period phrase the reader does not take ("몇 시간") is a word left over, not a period
                  "지난 24시간 vSAN 알림 중 최근 몇 시간"):
            with self.subTest(q=q):
                out = S._ask(A.Lab158(), q)
                self.assertTrue(first(out).startswith("알림(Alerts) 9건 중 9건"), first(out))

    def test_without_a_period_the_vsan_answer_is_as_before(self):
        self.assertTrue(first(S._ask(A.Lab158(), "vSAN 알림 보여줘")).startswith("vSAN 객체(vSAN objects)의 알람 4건"))

    def test_a_period_word_the_reader_does_not_take_is_not_taken_off(self):
        # "지난 999개월" is off the calendar: the body carries no period, so the words stay and main's answer stands.
        svc = S._svc(A.Lab158())
        self.assertIsNone(svc._parse_time_range("지난 999개월 vsan 알림"))
        self.assertEqual(svc._alert_period_off("지난 999개월 vsan 알림"), "지난 999개월 vsan 알림")
        self.assertFalse(svc._alert_vsan_asked("지난 999개월 vsan 알림"))
        self.assertNotEqual(svc._alert_period_off("지난 24시간 vsan 알림"), "지난 24시간 vsan 알림")


class TestTheStaleNodeWarningIsKeptWhenClustersShareASentence(unittest.TestCase):
    """O-15b: with three or more collected clusters the overview says them in one sentence, and the short form (cut
    table) counts them -- both dropped R911 P2-2's "some account nodes are not this cluster's VMs" remark."""

    @staticmethod
    def build(n, stale_at=(0,)):
        import test_vks_zero_497 as Z
        V = Z.V
        guests = [Z.gc(f"gx{i}", f"tkc-team{i:02d}-prod") for i in range(n)]
        stats = {f"gx{i}": Z.ZERO for i in range(n)}
        extra, kids = [], {}
        for i in range(n):
            nodes = [Z.node(f"kx{i}", f"tkc-team{i:02d}-prod-np-a")]
            if i in stale_at:
                nodes.append(Z.node(f"ko{i}", f"tkc-team{i:02d}-prod-np-old"))
            extra += [Z.acc(f"ka{i}", f"acct-team{i:02d}")] + nodes
            kids[f"ka{i}"] = nodes
            kids[f"gx{i}"] = [V.obj(f"rp{i}", f"tkc-team{i:02d}-prod", "ResourcePool", adapter="VMWARE")]
            kids[f"rp{i}"] = [V.obj(f"vm{i}", f"tkc-team{i:02d}-prod-np-a", "VirtualMachine", adapter="VMWARE")]
            stats[f"ka{i}"] = {"Summary|NodeCount": 3, "Summary|PodCount": 40, "Summary|PodsNotRunningCount": 0}
        return Z, Z.site(guests, extra, stats, alerts=V.ALERTS, kids=kids)

    def test_the_shared_sentence_names_the_clusters_with_stale_nodes(self):
        for n in (3, 8):
            with self.subTest(n=n):
                Z, rest = self.build(n, stale_at=(0, 2))
                head = Z.ask(rest, Z.OVERVIEW)["reply"].split("\n\n")[0]
                self.assertEqual(head.count("노드·파드 수는"), 1)
                self.assertIn("tkc-team00-prod, tkc-team02-prod 은 계정 노드 일부가 이 클러스터 VM 에 없음(옛 노드일 수 있음, "
                              "stale nodes?)", head)

    def test_the_short_form_counts_them(self):
        from product_mcp.tools import wire_len
        Z, rest = self.build(8, stale_at=(0, 3))
        out = Z.ask(rest, Z.OVERVIEW, cap=1000)
        self.assertLessEqual(wire_len(out), 1000)
        self.assertIn("Kubernetes 통합 값 8개(옛 노드 의심 2, stale?)", out["reply"])

    def test_no_stale_node_no_remark(self):
        for cap in (1000, 2800):
            with self.subTest(cap=cap):
                Z, rest = self.build(8, stale_at=())
                reply = Z.ask(rest, Z.OVERVIEW, cap=cap)["reply"]
                self.assertNotIn("옛 노드", reply)
                self.assertNotIn("stale", reply.replace("데이터를 받지 못하고", ""))

    def test_one_or_two_clusters_keep_their_own_sentences(self):
        Z, rest = self.build(2, stale_at=(0,))
        head = Z.ask(rest, Z.OVERVIEW)["reply"]
        self.assertIn("tkc-team00-prod: 노드·파드 수는 Kubernetes 통합 계정 'acct-team00' 의 값", head)
        self.assertIn("계정 노드 2개 중 1개는 이 클러스터 VM 에 없음(옛 노드일 수 있음, stale nodes?)", head)
        self.assertNotIn("은 계정 노드 일부가", head)


class TestTheLicenseExpiryIsTheDateCalledTheExpiry(unittest.TestCase):
    day, at = staticmethod(ToolService._license_msg_day), staticmethod(ToolService._license_msg_at)

    def test_a_raise_time_in_front_is_not_the_expiry(self):
        for msg in ("Raised at Dec 10, 2026 1:00:00 AM. License for VMware vSphere 8 Enterprise expires on Dec 20, 2026.",
                    "Raised at Dec 10, 2026. The license about to expire is X. The expiration date is Dec 20, 2026",
                    "Raised Dec 10, 2026 1:00:00 AM; license valid until Dec 20, 2026."):
            with self.subTest(msg=msg):
                self.assertEqual(self.day(msg), _d.date(2026, 12, 20))
        msg = "Raised at Dec 10, 2026. License expires on Dec 20, 2026 11:00:00 PM."
        self.assertEqual(self.day(msg), _d.date(2026, 12, 21))
        self.assertEqual(self.at(msg), _d.datetime(2026, 12, 20, 23, tzinfo=_d.timezone.utc))

    def test_with_no_word_calling_a_date_the_expiry_the_first_date_stands(self):
        # main's reading, pinned by A's review of #1079 and #1079 QA P3-3
        self.assertEqual(self.day("On Dec 15, 2026 11:00:00 PM the license expires"), _d.date(2026, 12, 16))
        self.assertEqual(self.day("License will expire soon. End date: Dec 15, 2026 11:00:00 PM"), _d.date(2026, 12, 16))
        self.assertIsNone(self.at("License will expire soon. End date: Dec 15, 2026 11:00:00 PM"))
        self.assertEqual(self.day("expires on Dec 15, 2026. Raised Dec 1, 2026 11:00:00 PM"), _d.date(2026, 12, 15))
        self.assertIsNone(self.at("License will expire soon. Raised at Dec 15, 2026 1:00:00 AM"))

    def test_a_full_month_name_or_a_24_hour_stamp_is_a_utc_time_too(self):
        for msg in ("The expiration date is December 15, 2026 11:00:00 PM", "The expiration date is Dec 15, 2026 23:00:00",
                    "The expiration date is December 15, 2026 23:00", "The expiration date is Dec. 15, 2026, 11:00 PM"):
            with self.subTest(msg=msg):
                self.assertEqual(self.day(msg), _d.date(2026, 12, 16))
                self.assertEqual(self.at(msg), _d.datetime(2026, 12, 15, 23, tzinfo=_d.timezone.utc))
        self.assertEqual(self.day("The expiration date is December 15, 2026 14:59:59"), _d.date(2026, 12, 15))
        self.assertEqual(self.day("The expiration date is December 15, 2026"), _d.date(2026, 12, 15))


class TestTheLicenseRowSaysDaysLeft(unittest.TestCase):
    _license_service = SM.TestVagueMetricFallsBackToTheKind._license_service
    _detail_service = SM.TestVagueMetricFallsBackToTheKind._detail_service

    def setUp(self):
        SM.pin_clock_kst(self)

    def test_a_raised_at_alert_with_days_left_is_not_called_expired(self):
        kst = _d.timezone(_d.timedelta(hours=9))
        now = _d.datetime.now(kst)
        raised, ends = now - _d.timedelta(days=5), now + _d.timedelta(days=5)
        msg = (f"Raised at {raised:%b} {raised.day}, {raised.year} 1:00:00 AM. License for VMware vSphere 8 Enterprise "
               f"expires on {ends:%b} {ends.day}, {ends.year}.")
        far = int((now + _d.timedelta(days=90)).timestamp() * 1000)
        out = asyncio.run(self._license_service(expires=far, syms=[{"resourceId": "a", "message": msg}])
                          ._license_query("현재 라이선스 내역 알려줘", None))
        row = next(x for x in out["reply"].splitlines() if "알림(alert) 메시지" in x)
        self.assertIn(f"{ends:%Y-%m-%d} (5일 남음, days left)", row)
        self.assertNotIn("만료됨", row)


if __name__ == "__main__":
    unittest.main()
