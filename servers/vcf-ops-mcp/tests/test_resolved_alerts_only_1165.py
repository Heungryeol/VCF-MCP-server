"""#1165 (B, 159 12-22 재실행; 10월 데모 36번): "지난주 해결된(cancelled) 경보 목록" 이 진행 중 17건이 섞인 507건 요약으로 나가고,
"해결된" 이 조치 낱말(_FIX_WORDS 의 "해결")로 읽혀 "해결 방법:" 꼬리까지 붙었다. 해결된 것을 물었는데 진행 중이 답에 든다(규칙 1).
상태 말 + 알림 낱말 꼴(_RESOLVED_ONLY)은 조치 질문이 아니고, 요약은 진행 중을 빼고 첫 줄에 그렇다고 적는다.

"지난주 해결된(cancelled) 경보 목록" came out as the period summary with 17 active alerts among 507, and the fix tail, because "해결된"
matched the fix word "해결". A state word + alert word is not a fix ask; the summary drops active alerts and says so on line one."""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from product_mcp.config import Config  # noqa: E402
from product_mcp.spec_index import ApiIndex  # noqa: E402
from product_mcp.tools import ToolService  # noqa: E402
import test_smoke as T  # noqa: E402


def _alert(name, level, rid, status, day):
    a = {"alertDefinitionName": name, "alertLevel": level, "status": status, "resourceId": rid,
         "startTimeUTC": T._kst_ms(12, day, 9, 0)}
    if status != "ACTIVE":
        a["cancelTimeUTC"] = T._kst_ms(12, day, 10, 0)
    return a


class LabClient:
    """진행 중 3건 + 해소 4건. 모든 알림이 지난 7일 안에 시작했다(기간 걸러내기와 섞이지 않게).
    Three active and four resolved alerts, all started within the last week."""

    def __init__(self):
        self.bodies = []
        import datetime as _dt
        today = _dt.date.today()
        d = today.day if today.month == 12 else 20
        self.alerts = [
            _alert("Password Expired", "CRITICAL", "e1", "ACTIVE", d),
            _alert("VM experiencing CPU contention", "IMMEDIATE", "v1", "ACTIVE", d),
            _alert("NTP Servers are not reachable", "WARNING", "h8", "ACTIVE", d),
            _alert("VM experiencing CPU contention", "IMMEDIATE", "v2", "CANCELED", d),
            _alert("ESXi host CPU utilization has reached a critical level", "CRITICAL", "h8", "CANCELED", d),
            _alert("Adapter instance Object is down", "CRITICAL", "a1", "CANCELED", d),
            _alert("Resource Pool has memory contention", "IMMEDIATE", "r1", "CANCELED", d),
        ]

    async def send(self, prepared):
        if prepared.method == "POST":
            body = prepared.body if isinstance(prepared.body, dict) else {}
            self.bodies.append(body)
            # Like Operations: activeOnly returns the active alerts alone.
            got = [a for a in self.alerts if a["status"] == "ACTIVE"] if body.get("activeOnly") else self.alerts
            return 200, {"alerts": got}, {}
        return 200, {"resourceList": []}, {}


def _svc(client=None):
    index = ApiIndex()
    index.add_spec(T.TARGET_SPEC, "product")
    return ToolService(Config(api_host="product", api_user="u", api_password="p", max_response_chars=2800),
                       index, client or LabClient())


def _ask(request, client=None, **kw):
    return asyncio.run(_svc(client).query(request=request, **kw))


class TestResolvedAlertsOnlyAreResolved(unittest.TestCase):

    def _resolved_only_answer(self, q):
        out = _ask(q)
        reply = out.get("reply") or ""
        first = reply.splitlines()[0]
        # the list path says "resolved only" on line one; the summary path (no rows) says "해소된(resolved) 알림만"
        self.assertTrue("해소된 알림만" in first or "해소된(resolved) 알림만" in first, out)
        self.assertNotIn("| ACTIVE |", reply, out)                      # no active row in the table
        self.assertNotIn("진행 중 3건", first, out)
        self.assertNotIn("해결 방법:", reply, out)                        # not a fix ask
        return out, first

    def test_the_159_sentence_drops_the_active_ones_and_says_so(self):
        out, first = self._resolved_only_answer("지난주 해결된(cancelled) 경보 목록")
        self.assertTrue("4건 중 4건" in first or "알람 4건(진행 중 0건, 해소 4건)" in first, out)

    def test_the_other_state_shapes(self):
        for q in ("지난 7일 해소된 알림 목록", "이번 주 알림 중 해결된 것", "last 7 days resolved alerts", "지난주 cancelled alerts"):
            with self.subTest(sentence=q):
                self._resolved_only_answer(q)

    def test_the_summary_without_the_state_word_still_counts_active_ones(self):
        out = _ask("지난주 알림 요약")
        first = (out.get("reply") or "").splitlines()[0]
        self.assertIn("알람 7건(진행 중 3건, 해소 4건)", first, out)
        self.assertNotIn("해소된(resolved) 알림만", first, out)

    def test_a_fix_question_is_still_a_fix_question(self):
        svc = _svc()
        self.assertTrue(svc._asks_alert_fix("NTP Servers are not reachable 알림 해결 방법은?"))
        self.assertTrue(svc._asks_alert_fix("어제부터 오늘까지 발생한 알림이랑 그에따른 해결방법 알려줘"))
        self.assertTrue(svc._asks_alert_fix("해결된 알림 조치 방법 알려줘"))       # "방법" wins: a fix ask as before
        self.assertFalse(svc._asks_alert_fix("지난주 해결된(cancelled) 경보 목록"))
        self.assertFalse(svc._resolved_only("해결 방법 알려줘"))                 # no alert state word
        self.assertFalse(svc._resolved_only("지난주 알림 요약"))


class TestTheThreeFindingsOfTheFirstCodexReview(unittest.TestCase):
    """#1166 Codex r1 (three P2s)."""

    def test_without_a_period_the_resolved_ones_are_still_read(self):
        # activeOnly stayed true without a time range, so filtering the active-only page always left nothing.
        for q in ("해결된 알림 목록", "resolved alerts"):
            with self.subTest(sentence=q):
                client = LabClient()
                out = _ask(q, client)
                self.assertTrue(client.bodies and all(not b.get("activeOnly") for b in client.bodies), client.bodies)
                reply = out.get("reply") or ""
                self.assertIn("4건", reply.splitlines()[0], out)
                self.assertIn("해소된", reply.splitlines()[0], out)
                self.assertNotIn("| ACTIVE |", reply, out)

    def test_a_projection_without_status_still_drops_the_active_rows(self):
        out = _ask("지난주 해결된 알림 목록", select="alert,startTime")
        reply = out.get("reply") or ""
        self.assertIn("4건 중 4건", reply.splitlines()[0], out)
        self.assertNotIn("Password Expired", reply, out)                 # an active alert of the lab
        self.assertNotIn("상태(Status)", reply, out)                      # the column the caller did not ask for stays out

    def test_a_full_page_makes_the_filtered_count_a_lower_bound(self):
        client = LabClient()
        d = client.alerts[0]["startTimeUTC"]
        client.alerts = ([dict(client.alerts[0], resourceId=f"a{i}") for i in range(400)]
                         + [dict(client.alerts[3], resourceId=f"c{i}", startTimeUTC=d) for i in range(600)])
        out = _ask("지난주 해결된 알림 목록", client)
        first = (out.get("reply") or "").splitlines()[0]
        self.assertIn("600건 이상", first, out)
        self.assertIn("600+", first, out)


class TestTheFirstQaRound(unittest.TestCase):
    """#1166 QA r1. F-1: what follows the shape is read -- turned down, excluded, included or "not" keeps main's answer.
    F-2: the no-such-object lead survives. F-3: a condition between the state word and the alert word."""

    def test_f1_the_opposite_is_not_answered(self):
        svc = _svc()
        for q in ("해결된 알림 말고 진행 중인 것만", "해결된 알림 빼고 보여줘", "해결된 알림이 아닌 것", "not resolved alerts",
                  "해결된 알림은 제외하고 지난 7일 알림", "해결된 알림 포함해서 지난 7일 알림", "해결된 알림까지 보여줘", "해결된 알림도 보여줘",
                  "해결된 것 말고 알림", "미해결된 알림", "해결 안 된 알림", "esx08 알림 해결됐어?", "non-resolved alerts"):
            with self.subTest(sentence=q):
                self.assertFalse(svc._resolved_only(q), q)
        out = _ask("해결된 알림은 제외하고 지난 7일 알림")
        self.assertNotIn("해소된 알림만", out.get("reply") or "", out)
        self.assertNotIn("해소된(resolved) 알림만", out.get("reply") or "", out)

    def test_f1_the_asking_tails_are_still_read(self):
        svc = _svc()
        for q in ("해결된 알림 목록", "해결된 알림 보여줘", "지난주 해결된(cancelled) 경보 목록", "해결된 알림 몇 건이야?", "해결된 알림 있어?",
                  "해결된 알림 지난 7일", "해결된 알림 다 보여줘", "esx08 해결된 알림", "resolved alerts last 7 days", "show me the cleared alarms"):
            with self.subTest(sentence=q):
                self.assertTrue(svc._resolved_only(q), q)

    def test_f3_a_condition_in_between_and_the_among_shape(self):
        svc = _svc()
        for q in ("해결된 critical 알림", "해결된 vSAN 알림", "알림 중에 해결된 것만", "지난주 알림 중 해결된 것", "resolved critical alerts",
                  "해결된 CPU 경합 알림 목록"):
            with self.subTest(sentence=q):
                self.assertTrue(svc._resolved_only(q), q)
        out = _ask("지난주 알림 중에 해결된 것만")
        reply = out.get("reply") or ""
        self.assertNotIn("| ACTIVE |", reply, out)
        self.assertNotIn("진행 중 3건", reply.splitlines()[0], out)

    def test_f2_a_name_no_object_carries_keeps_its_lead(self):
        out = _ask("esx99 해결된 알림")
        first = (out.get("reply") or out.get("suggested_reply") or "").splitlines()[0]
        self.assertIn("esx99", first, out)
        self.assertIn("객체 0개", first, out)
        self.assertIn("해소된(resolved) 알림만", first, out)
        self.assertLess(first.index("객체 0개"), first.index("해소된(resolved) 알림만"), out)


class TestTheSecondQaRound(unittest.TestCase):
    """#1166 QA r2 (and Codex): a state word joined in front, or a negation in front, asked for both states or the opposite,
    and the open alerts were hidden."""

    def test_both_states_or_the_opposite_in_front_keep_mains_reading(self):
        svc = _svc()
        for q in ("지난 7일 진행 중인 알림이랑 해결된 알림", "active or resolved alerts last 7 days", "활성 및 해결된 알림",
                  "열린 알림과 닫힌 알림", "not yet resolved alerts", "exclude resolved alerts", "진행 중인 알림, 해결된 알림",
                  "open and closed alerts", "alerts except resolved alerts", "진행 중 알림 그리고 해소된 알림", "without resolved alerts"):
            with self.subTest(sentence=q):
                self.assertFalse(svc._resolved_only(q), q)
        out = _ask("지난 7일 진행 중인 알림이랑 해결된 알림")
        self.assertNotIn("resolved only", out.get("reply") or "", out)
        self.assertNotIn("해소된(resolved) 알림만", out.get("reply") or "", out)

    def test_the_other_state_turned_down_in_front_is_still_resolved_only(self):
        svc = _svc()
        for q in ("진행 중인 것 말고 해결된 알림", "활성 알림 말고 해결된 알림만", "esx08 해결된 알림", "지난주 해결된(cancelled) 경보 목록",
                  "ks-mgmt-cl01 지난 7일 해결된 critical 알림", "last 7 days resolved alerts"):
            with self.subTest(sentence=q):
                self.assertTrue(svc._resolved_only(q), q)


if __name__ == "__main__":
    unittest.main()
