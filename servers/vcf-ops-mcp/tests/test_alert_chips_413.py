"""#413 (159, 2026-11-10·11-12): "알림 보여줘" 가 CRITICAL 알림 표를 보여 주고 "클러스터별 용량 남은 기간은?"·"가장 시급한 개선
항목은?" 을 권했다 -- 방금 보여 준 알림과 상관없는 질문이다. 알림 답의 칩은 표에 보인 알림의 조치 질문이고, 눌렀을 때
그 알림 정의의 권고로 답해야 한다.

#413: an alert answer showed CRITICAL alerts and then offered capacity and improvement questions. Its chips are the fix
questions of the alerts shown, and each one, pressed, answers with that alert definition's recommendation.
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import alert_checks, paging, suggest  # noqa: E402
from product_mcp.tools import wire_len  # noqa: E402
import test_health_chips_1111 as H  # noqa: E402

SMALL, LARGE = (f"Ping test with {k} packet size between all VMKernel adapters with vMotion traffic enabled has issues."
                for k in ("small", "large"))
ALERT_SENTENCES = ("알림 보여줘", "Alert 현황 보여줘", "심각 알림 보여줘", "진행 중 알림 요약해줘", "ks-mgmt-cl01 알림 있어?",
                   "지난 7일 알람 요약은?", "지난 24시간 심각도 높은 알람은?")
GENERIC = ("용량", "개선 항목", "Right-sizing", "유휴 VM")
# #384: 핑 시험 알림이 보인 답의 첫 칩은 VMkernel MTU 확인이고 조치 칩은 하나로 준다(조치 쪽 칩은 그대로 둘까지).
# #384: an answer showing the ping-test alerts leads with the VMkernel MTU check and keeps one fix chip (two action
# chips, as before).
MTU = "ks-mgmt-cl01 vMotion VMkernel MTU 보여줘"
FIXES = tuple(f"{n} 알림 조치 방법은?" for n in (SMALL, LARGE))
WHY_RED = (f"'{H.VSAN}' 이 왜 RED 상태야?", "ks-mgmt-cl01 이 왜 RED 상태야?")


DEFS = [{"name": n, "resourceKindKey": "VirtualSANDCCluster", "description": n,
         "states": [{"severity": "CRITICAL", "recommendationPriorityMap": {f"r-{i}": 1}}]}
        for i, n in enumerate((SMALL, LARGE))]
RECS = {"r-0": "Check the MTU of the vMotion VMkernel adapters and the physical switch ports",
        "r-1": "Check jumbo frame settings end to end on the vMotion network"}


def lab(defs=DEFS, client=None):
    """159 의 모양(vSAN 객체에 CRITICAL 둘) + 알림 정의. defs=None 이면 정의 API 가 없는 스펙.
    The 159 shape plus alert definitions; defs=None is a spec without the definitions API."""
    svc = H._svc()
    if client is not None:
        svc.client = client
    if defs is None:
        return svc
    real_get, real_invoke = svc.index.get, svc.invoke_api
    svc.index.get = lambda op_id, _g=real_get: (type("Op", (), {"op_id": op_id})()
                                                if op_id == "getAlertDefinitions" else _g(op_id))

    async def invoke(op_id, query=None, path_params=None, body=None, **kw):
        if op_id == "getAlertDefinitions":
            return {"data": {"pageInfo": {"totalCount": len(defs)}, "alertDefinitions": defs}}
        if op_id == "getRecommendationById":
            return {"data": {"id": path_params["id"], "description": RECS.get(path_params["id"], "")}}
        return await real_invoke(op_id, query=query, path_params=path_params, body=body, **kw)
    svc.invoke_api = invoke
    return svc


def ask(q, svc=None):
    paging.clear()
    return asyncio.run((svc or lab()).query(request=q))


class TestAlertAnswersOfferWhatFollowsFromTheAlerts(unittest.TestCase):

    def test_no_capacity_or_improvement_chip_after_an_alert_answer(self):
        for q in ALERT_SENTENCES:
            with self.subTest(q=q):
                out = ask(q)
                self.assertTrue(out.get("ok"), out)
                chips = out.get("next") or []
                self.assertTrue(chips, out)
                for chip in chips:
                    self.assertFalse([w for w in GENERIC if w in chip], chips)

    def test_the_first_chips_are_the_fix_questions_of_the_worst_alerts_shown(self):
        # "ks-mgmt-cl01 알림 있어?" 는 #447 뒤로 그 이름의 객체(컴퓨트 클러스터, 0건)만 센다 -- 두 CRITICAL 은 vSAN 객체의
        # 것이라 표에 없고, 그래서 조치 칩도 없다(아래 TestTheChipsOfATargetAnswer447). 같은 알림을 가진 대상은 name 인자로.
        # Since #447 "ks-mgmt-cl01 알림 있어?" counts the object of that name alone (the compute cluster, zero): the two
        # CRITICAL alerts are the vSAN object's, not shown, hence no fix chip (see TestTheChipsOfATargetAnswer447 below).
        for q, kw in (("알림 보여줘", {}), ("Alert 현황 보여줘", {}), ("알림 있어?", {"name": H.VSAN})):
            with self.subTest(q=q, **kw):
                paging.clear()
                chips = asyncio.run(lab().query(request=q, **kw)).get("next") or []
                # 조치 칩은 표의 첫 알림(작은 패킷)의 것 하나다 -- "둘 중 하나" 로 풀어 둔 단언은 어느 알림의 칩인지 보지 않았다(621-10).
                # The one fix chip is the first alert's (small packet); "one of the two" did not check which (621-10).
                self.assertEqual(chips[:2], [MTU, FIXES[0]])
                self.assertFalse([c for c in chips[2:] if c in FIXES], chips)

    def test_each_chip_is_answered(self):
        for q in ("알림 보여줘", "Alert 현황 보여줘"):
            for chip in ask(q).get("next") or []:
                with self.subTest(q=q, chip=chip):
                    got = ask(chip)
                    if alert_checks.is_chip(chip):
                        # vCenter 의 표가 답한다 -- Operations 는 넘긴다(test_alert_check_chip_384 가 끝까지 본다).
                        # vCenter's table answers it; Operations hands it over (test_alert_check_chip_384 follows it).
                        self.assertEqual(got.get("other_tool"), "vcenter_query", got)
                        continue
                    self.assertTrue(got.get("ok"), got)
                    if chip.endswith("알림 조치 방법은?"):
                        self.assertIn(RECS["r-0" if SMALL in chip else "r-1"], got["reply"])
                    else:
                        self.assertRegex(got["reply"], "알람|알림")

    def test_an_alert_without_a_definition_is_not_offered_as_a_fix_question(self):
        # 독립 QA 612-1: 정의가 없는 이름의 조치 칩은 눌렀을 때 문서 검색으로 넘어가거나 "ops_query 를 부르라" 로 되돌아왔다.
        # QA 612-1: a fix chip whose alert has no definition went to the document search or bounced back to ops_query.
        for defs in (None, [], DEFS[:1]):
            with self.subTest(defs=None if defs is None else len(defs)):
                chips = ask("알림 보여줘", lab(defs)).get("next") or []
                fixes = [c for c in chips if c.endswith("알림 조치 방법은?")]
                self.assertEqual(fixes, [f"{SMALL} 알림 조치 방법은?"] if defs else [])
                self.assertIn(suggest.NEXT_TEXT["alert_week"], chips)          # the alert question is still there
                for chip in chips:
                    got = ask(chip, lab(defs))                                   # and every chip offered is answered
                    self.assertTrue(got.get("ok") or (alert_checks.is_chip(chip)
                                                      and got.get("other_tool") == "vcenter_query"), chip)

    def test_a_zero_answer_offers_alert_questions_and_never_the_one_just_asked(self):
        # 159 2026-11-13: "지난 24시간 심각도 높은 알람은?" 0건 밑에 "가장 시급한 개선 항목은?"·"클러스터별 용량 남은 기간은?".
        # 독립 QA 612-2: 0건 답이 방금 물은 질문을 그대로 다시 권했다(진행 중 0건 뒤 "진행 중 알림 보여줘").
        class Quiet(H.LabClient):
            async def send(self, prepared):
                if prepared.method == "POST":
                    return 200, {"alerts": []}, {}
                return await super().send(prepared)

        for q, never in (("지난 24시간 심각도 높은 알람은?", "지난 24시간"), ("진행 중 알림 보여줘", "진행 중 알림 보여줘"),
                         ("알림 보여줘", "진행 중 알림 보여줘"), ("지난 7일 알람 요약은?", "지난 7일 알람 요약은?")):
            with self.subTest(q=q):
                out = ask(q, lab(client=Quiet()))
                self.assertIn("0건", out["reply"])
                chips = out.get("next") or []
                for chip in chips:
                    self.assertFalse([w for w in GENERIC if w in chip], chips)
                    self.assertNotIn(never, chip)
                self.assertNotIn("_alert_chips", out)
        self.assertEqual(ask("지난 24시간 심각도 높은 알람은?", lab(client=Quiet())).get("next"),
                         ["진행 중 알림 보여줘", suggest.NEXT_TEXT["alert_week"]])

    def test_the_period_list_offers_the_worst_alert_first_and_the_marker_never_leaves(self):
        # 독립 QA 612-5: 기간 목록은 API 순서라 INFORMATION·WARNING 의 조치 질문이 CRITICAL 보다 먼저 나왔다.
        names = ("Info thing happened on the host", "Warn thing happened on the host", "Crit thing happened on the host")
        levels = ("INFORMATION", "WARNING", "CRITICAL")

        class Mixed(H.LabClient):
            async def send(self, prepared):
                if prepared.method == "POST":
                    return 200, {"alerts": [H._alert(n, lv, "vs1") for n, lv in zip(names, levels)]}, {}
                return await super().send(prepared)
        defs = [{"name": n, "resourceKindKey": "HostSystem", "description": n, "states": []} for n in names]
        out = ask("어제 발생한 알림", lab(defs, Mixed()))
        fixes = [c for c in out.get("next") or [] if c.endswith("알림 조치 방법은?")]
        self.assertTrue(fixes, out.get("next"))            # never vacuous: the chips must be there (re-QA 612-R2-4)
        self.assertEqual(fixes[0], f"{names[2]} 알림 조치 방법은?")
        for q in ALERT_SENTENCES:
            self.assertNotIn("_alert_chips", ask(q))
            self.assertNotIn("_shown_alerts", ask(q))

    def test_asking_for_one_alert_by_name_still_offers_its_fix_question(self):
        # 독립 QA 612-4: 물은 문장에 알림 이름이 들어 있으면 그 알림의 조치 칩이 "같은 질문" 으로 빠졌다.
        out = ask(f"{SMALL} 알림 보여줘")
        self.assertIn(f"{SMALL} 알림 조치 방법은?", out.get("next") or [], out.get("next"))

    def test_the_answer_stays_inside_the_cap_and_an_english_sentence_gets_no_chips(self):
        for q in ALERT_SENTENCES:
            with self.subTest(q=q):
                self.assertLessEqual(wire_len(ask(q)), 2_800)
        self.assertNotIn("next", ask("show alerts"))


class TestTheChipList(unittest.TestCase):

    def test_a_cut_or_missing_name_is_not_offered(self):
        # 잘린 이름("…")으로는 알림 정의를 찾지 못한다 -- 누르면 "찾지 못함" 인 칩을 권하지 않는다.
        # A cut name cannot find its definition: a chip that would answer "not found" is not offered.
        defs = [{"name": n, "states": []} for n in ("Host is down for a while", "Datastore is full of data", "x" * 121)]
        svc = lab(defs)
        out = {"ok": True, "reply": "x"}
        asyncio.run(svc._offer_alert_chips(
            out, ["nsx_event_id: long text …", "-", "", None, "Host is down for a while", "Host is down for a while",
                  "x" * 121, "No definition has this name", "Datastore is full of data"],
            [suggest.NEXT_TEXT["alert_week"]], "알림 보여줘", 2_800))
        self.assertEqual(out["next"], ["Host is down for a while 알림 조치 방법은?", "Datastore is full of data 알림 조치 방법은?",
                                       suggest.NEXT_TEXT["alert_week"]])

    def test_other_answers_are_still_padded_to_three(self):
        out = {"ok": True, "reply": "x"}
        suggest.offer(out, ["a 는?"], 2_800, wire_len, asked="호스트 목록")
        self.assertEqual(len(out["next"]), 3)
        out = {"ok": True, "reply": "x"}
        suggest.offer(out, ["a 는?"], 2_800, wire_len, asked="호스트 목록", pad=False)
        self.assertEqual(out["next"], ["a 는?"])


class TestTheSecondQaRound612(unittest.TestCase):
    """독립 재QA 612-R2-1~3. / Re-QA round two."""

    def test_slow_definitions_do_not_hold_the_answer_and_a_failure_is_not_retried(self):
        import time
        calls = []
        svc = lab()
        real = svc.invoke_api

        async def slow(op_id, **kw):
            if op_id == "getAlertDefinitions":
                calls.append(op_id)
                await asyncio.sleep(5)
            return await real(op_id, **kw)
        svc.invoke_api = slow
        svc._ALERTDEF_WAIT = 0.05
        began = time.time()
        out = ask("알림 보여줘", svc)
        self.assertLess(time.time() - began, 2.0)
        self.assertTrue(out.get("ok"), out)
        self.assertFalse([c for c in out.get("next") or [] if c.endswith("알림 조치 방법은?")], out.get("next"))
        self.assertTrue(out.get("next"), out)                 # the alert questions are still offered

        failing, tries = lab(), []
        real2 = failing.invoke_api

        async def broken(op_id, **kw):
            if op_id == "getAlertDefinitions":
                tries.append(op_id)
                raise RuntimeError("Operations did not answer")
            return await real2(op_id, **kw)
        failing.invoke_api = broken
        for _ in range(3):
            self.assertTrue(ask("알림 보여줘", failing).get("ok"))
        self.assertEqual(len(tries), 1, tries)                # remembered, not read again on every answer

    def test_the_why_red_answer_offers_no_fix_chip_without_a_definition(self):
        for q in WHY_RED:
            with self.subTest(q=q):
                bare = ask(q, lab(defs=[]))
                self.assertFalse([c for c in bare.get("next") or [] if c.endswith("알림 조치 방법은?")], bare.get("next"))
                self.assertNotIn("_alert_chips", bare)
                known = ask(q)
                fixes = [c for c in known.get("next") or [] if c.endswith("알림 조치 방법은?")]
                if "알람 0건" in known["reply"].splitlines()[0]:
                    # #447 뒤로 "ks-mgmt-cl01" 은 컴퓨트 클러스터 자신(0건)이다 -- 보인 알림이 없으니 조치 칩도 없고, 알림 쪽
                    # 질문은 남는다(612-R3-5: 빈 문장을 한국어 아님으로 읽어 칩이 하나도 없었다).
                    # Since #447 "ks-mgmt-cl01" is the compute cluster itself (zero): no alert shown, no fix chip, and
                    # the alert questions stay (612-R3-5: the empty sentence read as not Korean and left no chip).
                    self.assertEqual(fixes, [], known["next"])
                    self.assertTrue(known.get("next"), known)
                else:
                    self.assertTrue(fixes, known.get("next"))
                for chip in known["next"]:
                    self.assertFalse([w for w in GENERIC if w in chip], known["next"])

    def test_a_seven_day_zero_answer_does_not_offer_itself(self):
        class Empty(H.LabClient):
            async def send(self, prepared):
                if prepared.method == "POST":
                    return 200, {"alerts": []}, {}
                return await super().send(prepared)
        for q in ("지난 7일 알림 요약", "지난 7일 알람 요약은?", "최근 7일 알림 요약해줘"):
            with self.subTest(q=q):
                out = ask(q, lab(client=Empty()))
                self.assertIn("0건", str(out.get("reply")), out)
                self.assertNotIn(suggest.NEXT_TEXT["alert_week"], out.get("next") or [])
        out = ask("지난 24시간 알림 요약", lab(client=Empty()))
        self.assertIn(suggest.NEXT_TEXT["alert_week"], out.get("next") or [])


import test_alert_scope_447 as S  # noqa: E402

S_DEFS = [{"name": n, "resourceKindKey": "HostSystem", "description": n,
           "states": [{"severity": "CRITICAL", "recommendationPriorityMap": {f"r-{i}": 1}}]}
          for i, n in enumerate(("Host has lost redundant uplinks", "NTP Servers are not reachable"))]


def scoped(defs=S_DEFS, cap=2800, health=None, both=False):
    """#447 의 랩(esx08 에 CRITICAL uplink + WARNING NTP, esx10 은 0건) + 알림 정의. health: 객체 id -> 건강 색(그때는
    #612 의 랩). both: NTP 도 CRITICAL -- 단계 표가 둘 다 보인다.
    The #447 lab (esx08: CRITICAL uplink + WARNING NTP; esx10: none) plus alert definitions; health: id -> colour
    (then the #612 lab). both: NTP is CRITICAL too, so the tiered table shows both."""
    svc = lab(defs=defs, client=_Health(health) if health is not None else _Both() if both else S.LabClient())
    svc.config.max_response_chars = cap
    return svc


class _Both(S.LabClient):
    async def send(self, prepared):
        status, body, hdr = await super().send(prepared)
        for a in body.get("alerts") or []:
            a["alertLevel"] = "CRITICAL" if a["alertDefinitionName"].startswith("NTP") else a["alertLevel"]
        return status, body, hdr


class _Health(H.LabClient):
    def __init__(self, health):
        self.health = health

    async def send(self, prepared):
        status, body, hdr = await super().send(prepared)
        if prepared.method != "POST":
            body = {"resourceList": [dict(r, resourceHealth=self.health.get(r["identifier"], "GREEN"))
                                     for r in body["resourceList"]]}
        return status, body, hdr


def chips_of(q, svc=None, **kw):
    paging.clear()
    out = asyncio.run((svc or scoped()).query(request=q, **kw))
    assert out.get("ok"), out
    return out, out.get("next") or []


class TestTheChipsOfATargetAnswer447(unittest.TestCase):
    """#447 위에 #612 를 올리며(2026-11-14): 대상이 있는 알림 답의 칩은 ① 그 대상의 가장 심한 알림의 조치 질문(정의가 있을
    때) → ② 대상 이름 칩 → ③ 알림 쪽 일반 질문. 따로 두면 조치 칩이 있는 답은 대상 이름 칩을 잃고, 대상의 0건 답은 대상을
    모르는 "진행 중 알림 보여줘" 만 남았다.
    #612 on top of #447: a target's alert answer offers (1) the fix question of its worst alerts when a definition
    exists, (2) the chips naming the target, (3) general alert questions. Apart, an answer with fix chips lost the named
    chips and a target's zero answer kept only "진행 중 알림 보여줘", which knows nothing of the target."""

    def test_fix_questions_come_first_then_the_named_chip(self):
        for kw in ({}, {"name": "esx08"}):
            with self.subTest(**kw):
                # 단계 표는 CRITICAL 만 보인다 -- 보이지 않은 WARNING(NTP)의 조치 칩은 없다(#612: 표에 보인 알림).
                # The tiered table shows CRITICAL only: no fix chip for the WARNING (NTP) that is not shown.
                out, chips = chips_of("esx08 알림 있어?", **kw)
                self.assertEqual(chips, ["Host has lost redundant uplinks 알림 조치 방법은?",
                                         "지난 7일 esx08 알림 요약은?", suggest.NEXT_TEXT["critical24"]])
                self.assertLessEqual(wire_len(out), 2800)
                out, chips = chips_of("esx08 알림 있어?", scoped(both=True), **kw)
                self.assertEqual(sorted(chips[:2]), ["Host has lost redundant uplinks 알림 조치 방법은?",
                                                     "NTP Servers are not reachable 알림 조치 방법은?"])
                self.assertEqual(chips[2:], ["지난 7일 esx08 알림 요약은?"])

    def test_the_plain_way_of_asking_keeps_the_named_chip(self):
        # QA 612-M-1: "esx08 알림 보여줘" sits inside "지난 7일 esx08 알림 요약은?", so the sentence comparison dropped
        # every chip naming the target -- for the commonest way of asking.
        for q in ("esx08 알림 보여줘", "esx08 알림 알려줘", "esx08 알림", "esx08 알림은?"):
            with self.subTest(q=q):
                _out, chips = chips_of(q)
                self.assertIn("지난 7일 esx08 알림 요약은?", chips)
                self.assertLessEqual(len(chips), 3)
        # ... and the seven-day answer still does not offer itself.
        _out, chips = chips_of("지난 7일 esx08 알림 요약은?")
        self.assertNotIn("지난 7일 esx08 알림 요약은?", chips)

    def test_each_chip_pressed_without_name_stays_on_the_target_or_answers_the_fix(self):
        _out, chips = chips_of("esx08 알림 있어?")
        for chip in chips:
            with self.subTest(chip=chip):
                got, _ = chips_of(chip)
                first = got["reply"].splitlines()[0]
                if chip.endswith("알림 조치 방법은?"):
                    self.assertIn("권고(Recommendation)", first)
                    self.assertIn("Host has lost redundant uplinks", first)
                elif "esx08" in chip:
                    self.assertIn("대상(object) 'esx08'", first)
                else:                                                   # a general alert question names no object
                    self.assertNotIn("대상(object)", first)
                    self.assertRegex(first, "알람|알림")

    def test_without_a_definition_the_named_chips_lead(self):
        for defs in (None, []):
            with self.subTest(defs=defs):
                _out, chips = chips_of("esx08 알림 있어?", scoped(defs=defs))
                self.assertEqual(chips[0], "지난 7일 esx08 알림 요약은?")
                self.assertFalse([c for c in chips if c.endswith("알림 조치 방법은?")], chips)
                for chip in chips:
                    self.assertFalse([w for w in GENERIC if w in chip], chips)

    def test_only_the_definition_that_exists_is_offered_and_the_named_chip_follows(self):
        _out, chips = chips_of("esx08 알림 있어?", scoped(defs=S_DEFS[1:], both=True))
        self.assertEqual(chips[:2], ["NTP Servers are not reachable 알림 조치 방법은?", "지난 7일 esx08 알림 요약은?"])

    def test_a_targets_zero_answer_carries_the_target_and_never_the_question_just_answered(self):
        # 612-2 를 대상 칩에도: "esx10 알림 있어?" 0건 밑에 "esx10 진행 중 알림 보여줘" 는 같은 질문이다.
        # 612-2 for the named chips: "esx10 진행 중 알림 보여줘" under a zero "esx10 알림 있어?" is the same question.
        _out, chips = chips_of("esx10 알림 있어?")
        self.assertEqual(chips, ["지난 7일 esx10 알림 요약은?", "진행 중 알림 보여줘", suggest.NEXT_TEXT["alert_week"]])
        # 612-R2-3 을 대상 칩에도: "알람" 으로 물어도 7일 0건 답은 자기 자신을 권하지 않는다.
        # 612-R2-3 for the named chips: asked with "알람", the seven-day zero answer still does not offer itself.
        for q in ("지난 7일 esx10 알림 요약은?", "지난 7일 esx10 알람 요약"):
            with self.subTest(q=q):
                out, chips = chips_of(q)
                self.assertIn("'esx10' 알람 0건", out["reply"].splitlines()[0])
                self.assertEqual(chips[0], "esx10 진행 중 알림 보여줘")
                self.assertFalse([c for c in chips if "지난 7일 esx10" in c], chips)

    def test_a_name_the_sentence_cannot_carry_gets_the_fix_chips_and_no_named_chip(self):
        _out, chips = chips_of("알림 보여줘", lab(), name=H.VSAN)
        self.assertEqual(chips[:2], [MTU, FIXES[0]])
        self.assertFalse([c for c in chips[1:] if "ks-mgmt-cl01" in c], chips)

    def test_short_of_room_one_fix_chip_gives_way_so_a_chip_still_carries_the_target(self):
        # 조치 칩 둘이 남은 자리를 다 쓰면 대상 이름 칩이 빠졌다 -- 그때는 가장 심한 것 하나만 두고 대상 칩을 넣는다.
        # Two fix chips used up the room and the named chip fell out: then only the worst one stays beside it.
        full, was = chips_of("esx08 알림 있어?", scoped(both=True))
        bare = wire_len({k: v for k, v in full.items() if k != "next"})
        two = wire_len({"next": was[:2]}) - 2
        out, chips = chips_of("esx08 알림 있어?", scoped(cap=bare + two + 5, both=True))
        self.assertEqual(chips, [was[0], "지난 7일 esx08 알림 요약은?"])
        self.assertLessEqual(wire_len(out), bare + two + 5)

    def test_a_zero_cluster_points_at_its_red_vsan_object_and_nothing_generic_fills_the_gap(self):
        # pad=False: vSAN 칩 뒤 빈자리에 "클러스터별 용량 남은 기간은?" 이 다시 붙었다(#447 리뷰 메모).
        # pad=False: the capacity chip came back in the gap after the vSAN chip (review note on #447).
        svc = scoped(defs=DEFS, health={"vs1": "RED"})
        out, chips = chips_of("ks-mgmt-cl01 이 왜 RED 상태야?", svc)
        self.assertEqual(chips[0], f"'{H.VSAN}' 이 왜 RED 상태야?")
        for chip in chips:
            self.assertFalse([w for w in GENERIC if w in chip], chips)
        _again, pressed = chips_of(chips[0], scoped(defs=DEFS, health={"vs1": "RED"}))
        self.assertEqual(pressed[:2], [MTU, FIXES[0]])


if __name__ == "__main__":
    unittest.main()
