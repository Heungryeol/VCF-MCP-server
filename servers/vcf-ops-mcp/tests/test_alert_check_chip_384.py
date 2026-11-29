"""#384 (a-user, 159 2026-11-09·11-11): "vSAN 클러스터(ks-mgmt-cl01)의 네트워크 통신(vMotion) 이슈 정리해줘" 의 답은 vMotion
VMkernel 핑 시험 실패(CRITICAL 둘)를 가리키는데, 이어서 물어볼 것은 알림 요약·용량 질문뿐이었다. 다음에 할 일은 VMkernel MTU
확인이다 -- 관리자가 "ks-mgmt-cl01 vMotion VMkernel MTU 보여줘" 를 직접 넣었더니 esx08 vmk1 만 MTU 1500 인 것이 바로 보였다.

칩은 눌렀을 때 답이 나와야 한다. 그 답은 vCenter 의 VMkernel 표이고 이 서버(Ops 도구)는 그 값을 읽지 않으므로, 칩이 Ops
도구로 돌아와 어느 전용 경로도 받지 않으면 vCenter 로 넘긴다(전에는 no_match 이거나 객체 목록이 답처럼 나갔다).

PR #621 리뷰(2026-11-14): 넘김이 _shared_routes 맨 앞에 있어 느려짐·관계·알림·방법 문장을 빼앗았다(621-1) -- 넘기는 문장은 양의
조건으로 정하고 자리는 전용 경로 뒤다. 아래 TestTheHandOverTakesNothingFromADedicatedRoute 가 그 문장들을 지킨다.

#384: the answer pointed at two CRITICAL vMotion VMkernel ping-test alerts and offered alert-summary and capacity chips
only. The next step is the VMkernel MTU. A chip must be answered when pressed: vCenter's VMkernel table answers this
one and this server (the Ops tools) does not read the value, so the chip coming back to an Ops tool that no dedicated
route takes is handed to vCenter (before: no_match, or the bare object list as if it were the answer).

Review of PR #621: at the head of _shared_routes the hand-over took slowdown, relations, alert and how-to sentences
(621-1). What is handed over is now decided positively, after the dedicated routes; the class
TestTheHandOverTakesNothingFromADedicatedRoute keeps those sentences.
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import alert_checks, paging, suggest  # noqa: E402
from product_mcp import server as ops_server  # noqa: E402
from product_mcp.config import Config  # noqa: E402
from product_mcp.tools import wire_len  # noqa: E402
import test_alert_chips_413 as C  # noqa: E402
import test_alert_scope_447 as S  # noqa: E402
import test_health_chips_1111 as H  # noqa: E402

ISSUE = "vSAN 클러스터(ks-mgmt-cl01)의 네트워크 통신(vMotion) 이슈 정리해줘"
MTU = "ks-mgmt-cl01 vMotion VMkernel MTU 보여줘"
VSAN_PING = "Ping test with large packet size between all VMKernel adapters with vSAN traffic enabled has issues."

# Ops 도구가 vCenter 로 넘기는 문장 / 넘기지 않는 이웃(알림·방법·변경·이력·추이·원인·다른 지표는 각자의 길).
# Handed to vCenter / neighbours that stay (alerts, how-tos, changes, history, trends, causes, other metrics).
MOVES = (MTU, "ks-mgmt-cl01 vSAN VMkernel MTU 보여줘", "vMotion VMkernel MTU 보여줘", "VMkernel MTU 보여줘",
         "vmk MTU 보여줘", "esx08 vmk1 MTU 알려줘", "VMkernel 어댑터 MTU 목록", "vMotion vmk MTU 값 확인",
         "ks-mgmt-cl01 클러스터에서 vMotion 트래픽 담당하는 Vmkernel NIC MTU 값 정리해서 보여줘",
         "esx08 VMkernel 어댑터 MTU는?", "ks-mgmt-cl01 관리 VMkernel MTU 보여줘", "show vmkernel mtu",
         "esx08 vmk1 MTU 9000 맞아?", "ks-mgmt-cl01의 vMotion VMkernel MTU를 보여줘", "esx08.rainbow.lab vmk1 MTU",
         "what is the mtu of vmk1 on esx08", "list vmkernel adapters with mtu", "VMkernel 어댑터 MTU 설정 보여줘",
         "호스트별 VMkernel MTU 표", "VMkernel MTU 현황", "VMKERNEL MTU 보여줘",
         # R2-2: 비교·판단 문장 -- MTU 불일치를 찾는 것이 이 이슈다. 뒤 둘은 객체 목록이 ok 로 나갔다.
         # Comparing / judging: finding the mismatch is the issue itself. The last two got the object list as ok.
         "VMkernel MTU 불일치 있어?", "VMkernel MTU 비교", "VMkernel MTU 정상이야?", "VMkernel MTU 가 다른 어댑터 있어?",
         "vmkernel mtu mismatch", "vMotion 이랑 vSAN VMkernel MTU 비교", "VMkernel MTU 가 다른 호스트 찾아줘",
         "VMkernel MTU mismatch 확인", "VMkernel MTU 9000 인 호스트",
         # #658 O-06: vMotion 을 말한 MTU 문장은 VMkernel 낱말이 없어도 vCenter 의 VMkernel 표가 받는다(match_fleet_query 로 확인).
         # An MTU sentence naming vMotion is taken by vCenter's VMkernel table without the VMkernel word.
         "vMotion MTU 보여줘", "esx08 vMotion MTU 보여줘", "ks-mgmt-cl01 vMotion MTU 확인해줘")
STAYS = ("VMkernel MTU 알림 보여줘", "vMotion 알림 보여줘", "MTU 관련 알림 있어?", "MTU mismatch alert",
         "ks-mgmt-cl01 알림 있어?", ISSUE, "vSAN Cluster(ks-mgmt-cl01) 알림 보여줘", f"{C.SMALL} 알림 조치 방법은?",
         "VMkernel MTU 변경 방법", "vmkping 으로 vMotion 네트워크 MTU 확인 방법", "esx08 vmk MTU 변경 이력",
         "VMkernel MTU 불일치 알람 조치 방법", "esx08 vmk MTU 9000으로 변경해줘", "vMotion VMkernel MTU 지난 7일 추이",
         "vmk MTU 왜 다른지 원인", "VMkernel MTU 권장값", "VMkernel 어댑터 목록", "esx08 VMkernel 네트워크 사용량",
         "vMotion 네트워크 드롭 있어?", "esx08 네트워크 패킷 드롭", "ks-mgmt-cl01 vMotion 횟수",
         "esx08 MTU 보여줘", "분산 스위치 MTU 보여줘", "호스트 CPU 사용률 상위 5개는?", "esx08 vmk1 MTU 바뀐 기록",
         "VMkernel MTU 설정 가이드", "vmk MTU 히트맵", "지난 7일 알람 요약은?", "진행 중 알림 보여줘",
         # 리뷰 621-1: 막는 낱말 목록에 없던 낱말의 문장 -- 느려짐·관계·알림 요약·방법·변경. 모르는 낱말이 하나라도 있으면 남는다.
         # Review 621-1: sentences whose words were on no blocking list. One unknown word and the sentence stays.
         "esx08 어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아", "esx08 VMkernel MTU 문제로 어제 15시부터 느려졌어",
         "esx08 네트워크 문제로 느려진 것 같아 vmk1 MTU 가 1500 이던데", "esx08 vmk MTU 가 1500 이라서 느린 것 같아",
         "esx08 vmk1 MTU 문제로 느려", "esx08 VMkernel MTU 가 어제 15시부터 이상해", "esx08 VMkernel MTU 관계 보여줘",
         "VMkernel MTU 이슈 정리해줘", "VMkernel MTU 문제 있어?", "VMkernel MTU 어떻게 확인해?", "VMkernel MTU 확인하는 법",
         "VMkernel MTU 9000 으로 설정하려면?", "esx08 vmk1 MTU 를 9000 으로 올려줘", "VMkernel MTU 설정해줘",
         "esx08 vmk1 MTU 9000 적용", "set vmk1 mtu to 9000 on esx08", "VMkernel MTU best practice",
         "esx08 vmk1 MTU 와 CPU 사용률 보여줘", "VMkernel MTU 와 vDS MTU 비교", "VMkernel MTU 보여주고 알림도 보여줘",
         # R2-2 의 경계: vDS·분산 스위치는 VMkernel 표가 답하지 못하는 범위, 점검은 이슈 요약, 문제·이상은 근거가 필요한 판단.
         # The edges of R2-2: vDS is beyond the VMkernel table, 점검 is the digest's, 문제 / 이상 need grounds.
         "VMkernel MTU 랑 분산 스위치 MTU 가 다른 곳", "VMkernel MTU 점검해줘", "VMkernel MTU 상태 이상해",
         # R2-5: 숫자 + 으로/로 는 그 값으로 바꾸라는 말이다. R2-6: 방법.
         # A number + 으로/로 asks for a change to that value. R2-6: a how-to.
         "VMkernel MTU 9000 으로 설정", "VMkernel MTU 9000으로 설정", "VMkernel MTU 9000 으로 설정해줘", "vmk1 MTU 1500 로 설정",
         "VMkernel MTU 설정 방법", "VMkernel MTU 구성 변경",
         # vCenter 는 "… per host" 를 MTU 별 호스트 수로 답한다(VMkernel 표가 아님) -- 답이 안 되는 문장은 넘기지 않는다.
         # vCenter answers "… per host" with a count by MTU, not the VMkernel table: not handed over.
         "VMkernel adapter MTU per host",
         # 낱말 경계(621-10): 이름 속의 vmk·mtu 는 VMkernel·MTU 가 아니다. / Word boundaries: vmk or mtu inside a name.
         "vmk-test-01 VM MTU 보여줘", "vmksvc-01 MTU 보여줘", "vmkernel-lab MTU 보여줘", "smtu-01 VMkernel 상태",
         "VMkernel mtu-01 보여줘", "VMkernel smtu 보여줘", "vmknic MTU 보여줘", "xvmk1 MTU 보여줘")


def ask(q, svc=None, **kw):
    paging.clear()
    return asyncio.run((svc or C.lab()).query(request=q, **kw))


class TestThePingAlertAnswerLeadsToTheVmkernelMtu(unittest.TestCase):

    def test_the_sentence_of_the_issue_offers_the_mtu_check_first(self):
        for kw in ({}, {"name": "ks-mgmt-cl01"}):
            with self.subTest(**kw):
                out = ask(ISSUE, **kw)
                self.assertTrue(out.get("ok"), out)
                self.assertIn("vSAN 객체 'vSAN Cluster(ks-mgmt-cl01)' 에는", out["reply"])
                self.assertEqual(out["next"], [MTU, "vSAN Cluster(ks-mgmt-cl01) 알림 보여줘",
                                               "지난 7일 ks-mgmt-cl01 알림 요약은?"])
                self.assertLessEqual(wire_len(out), 2_800)

    def test_every_alert_answer_that_shows_the_ping_alerts_offers_it_first_with_one_fix_question(self):
        for q, kw in (("알림 보여줘", {}), ("Alert 현황 보여줘", {}), ("진행 중 알림 요약해줘", {}),
                      ("vSAN Cluster(ks-mgmt-cl01) 알림 보여줘", {}), ("알림 있어?", {"name": H.VSAN}),
                      ("vSAN 클러스터 (ks-mgmt-cl01) 이거 왜 Red야?", {}), ("어제부터 오늘까지 발생한 알림이랑 해결방법", {})):
            with self.subTest(q=q, **kw):
                out = ask(q, **kw)
                chips = out.get("next") or []
                self.assertEqual(chips[:1], [MTU], out)
                self.assertEqual(len([c for c in chips if c.endswith("알림 조치 방법은?")]), 1, chips)
                self.assertLessEqual(len(chips), suggest.MAX)
                self.assertLessEqual(wire_len(out), 2_800)

    def test_pressed_on_operations_the_chip_is_handed_to_vcenter_whichever_tool_the_model_picks(self):
        # 실제 도구 셋(server.build_server)으로 본다 -- 서비스의 한 함수만 부르던 시험은 ops_get_metric(name 없음)이 문장에
        # " 지난 24시간 추이" 를 붙여 넘김을 지나치는 것을 못 봤다(리뷰 621-2).
        # Through the real three tools (server.build_server): a test calling one service function missed
        # ops_get_metric without `name` appending " 지난 24시간 추이" and passing the hand-over by (review 621-2).
        for chip in (MTU, "ks-mgmt-cl01 vSAN VMkernel MTU 보여줘", "vMotion VMkernel MTU 보여줘"):
            for tool, args in (("ops_query", {}), ("ops_query", {"name": "ks-mgmt-cl01"}),
                               ("ops_query", {"name": H.VSAN}), ("ops_top_n", {}), ("ops_top_n", {"metric": "MTU"}),
                               ("ops_get_metric", {}), ("ops_get_metric", {"metric": "MTU"}),
                               ("ops_get_metric", {"name": "ks-mgmt-cl01"}),
                               ("ops_get_metric", {"name": "ks-mgmt-cl01", "metric": "MTU"})):
                with self.subTest(chip=chip, tool=tool, **args):
                    got, calls = call(tool, dict(args, request=chip))
                    self.assertEqual((got.get("error"), got.get("other_tool"), got.get("redirect")),
                                     ("not_available_yet", "vcenter_query", "other_tool"), got)
                    self.assertIn("vCenter", got["owner"])
                    self.assertNotIn("data", got)                      # never the bare object list
                    self.assertNotIn("vcenter_query", got["fallback_reply"])     # no tool name in what the user may see
                    # 넘김 자체는 호출이 없다. name 인자가 있으면 그 이름의 카탈로그 조회 한 번이 앞선다(main 은 1~2번).
                    # The hand-over itself calls nothing; with `name` one catalog lookup of it comes first (main: 1-2).
                    self.assertLessEqual(calls, 1 if args.get("name") else 0)

    def test_the_hand_over_does_not_say_what_the_product_lacks(self):
        # 621-11: "Operations 가 읽지 않는 값" 은 확인하지 않은 제품 사실이다 -- 이 서버가 읽지 않는다고만 말한다.
        # "Not read by Operations" is an unverified product fact; only this server is spoken for.
        got = alert_checks.handover(MTU)
        self.assertIn("이 서버(Ops 도구)가 읽지 않는 값", got["fallback_reply"])
        self.assertNotIn("Operations 가 읽지", got["fallback_reply"])

    def test_vcenter_answers_the_chip_from_its_vmkernel_table(self):
        try:
            from vcenter_mcp.vim_client import match_fleet_query
        except ImportError:
            self.skipTest("vcenter_mcp is not installed here (Operations alone)")
        # 넘기는 문장은 모두 vCenter 의 VMkernel 표가 받는 문장이어야 한다 -- 아니면 넘긴 곳에서 다시 빈손이 된다.
        # Every sentence handed over must be one vCenter's VMkernel table takes, or it comes up empty there instead.
        for chip in MOVES:
            with self.subTest(chip=chip):
                self.assertEqual(getattr(match_fleet_query(chip), "key", None), "host_vmk")

    def test_the_named_chip_of_a_target_stays_beside_the_check(self):
        # 확인 칩이 꼬리로 읽히면 _scoped_next 가 "경로가 정한 칩" 으로 보고 대상 이름 칩을 통째로 뺀다.
        # Read as a tail, the check chip made _scoped_next drop every chip naming the target.
        class Ping(S.LabClient):
            async def send(self, prepared):
                status, body, hdr = await super().send(prepared)
                for a in body.get("alerts") or []:
                    if a["alertDefinitionName"].startswith("Host has lost"):
                        a["alertDefinitionName"] = C.SMALL
                return status, body, hdr
        paging.clear()
        out = asyncio.run(C.lab(defs=C.DEFS, client=Ping()).query(request="esx08 알림 있어?"))
        # 호스트는 vCenter 가 그 이름으로 클러스터를 찾지 못한다 -- 이름 없이 묻는다. / A host is no cluster: no name.
        self.assertEqual(out["next"], ["vMotion VMkernel MTU 보여줘", f"{C.SMALL} 알림 조치 방법은?",
                                       "지난 7일 esx08 알림 요약은?"])

    def test_no_chip_for_an_english_sentence_or_an_answer_without_such_an_alert(self):
        self.assertNotIn("next", ask("show alerts"))
        # 0건 + vSAN 안내 답(_alert_scoped)도 영어 문장이면 한국어 확인 칩을 내지 않는다(621-10: 이 검사를 지워도 초록이었다).
        # The zero answer with the vSAN remark offers no Korean check chip to an English sentence either (621-10: the
        # check could be deleted with every test green).
        for q in ("show alerts for ks-mgmt-cl01", "ks-mgmt-cl01 alerts"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertIn("vSAN 객체 'vSAN Cluster(ks-mgmt-cl01)' 에는", out["reply"])
                self.assertFalse([c for c in out.get("next") or [] if alert_checks.is_chip(c)], out.get("next"))
        for q in ("esx08 알림 있어?", "esx10 알림 있어?", "알림 보여줘"):
            with self.subTest(q=q):
                paging.clear()
                out = asyncio.run(C.scoped().query(request=q))
                self.assertFalse([c for c in out.get("next") or [] if alert_checks.is_chip(c)], out.get("next"))


class TestWhichAlertsAndWhichSentences(unittest.TestCase):

    def test_the_period_and_severity_lists_lead_with_the_check_too(self):
        # 621-10: 기간·심각도 목록 갈래(_offer_alert_chips 를 worst 순으로 부르는 자리)의 칩을 보는 시험이 없었다.
        # No test looked at the chips of the period / severity list branch.
        for q in ("지난 24시간 심각도 높은 알람은?", "지난 7일 알람 요약은?"):
            with self.subTest(q=q):
                chips = ask(q).get("next") or []
                self.assertEqual(chips[:2], [MTU, f"{C.SMALL} 알림 조치 방법은?"], chips)
                self.assertLessEqual(len(chips), suggest.MAX)

    def test_only_a_vmkernel_ping_or_mtu_alert_gets_the_check(self):
        for alert, obj, want in (
                (C.SMALL, H.VSAN, MTU), (C.LARGE, H.VSAN, MTU),
                (VSAN_PING, H.VSAN, "ks-mgmt-cl01 vSAN VMkernel MTU 보여줘"),
                (C.SMALL, "esx08.rainbow.lab", "vMotion VMkernel MTU 보여줘"),
                (C.SMALL, "vSAN Cluster(a), vSAN Cluster(b) 외 2", "vMotion VMkernel MTU 보여줘"),
                (C.SMALL, "-", "vMotion VMkernel MTU 보여줘"), (C.SMALL, None, "vMotion VMkernel MTU 보여줘"),
                ("VMkernel adapter MTU mismatch", H.VSAN, "ks-mgmt-cl01 VMkernel MTU 보여줘"),
                ("vMotion has failed", H.VSAN, ""), ("vMotion license is about to expire", H.VSAN, ""),
                ("Host has lost redundant uplinks", "esx08", ""), ("vSAN network latency check has issues", H.VSAN, ""),
                ("Ping to the gateway failed", "esx08", ""), ("The MTU of the distributed switch differs", "vds", ""),
                # 621-8: 맨 "ping" 과 vmk<n>·이름 속 vmk 로는 붙지 않는다. / Not on a bare "ping", vmk<n> or a vmk in a name.
                ("VM vmk-jump01 ping latency is high", "vmk-jump01", ""),
                ("Host VMkernel port vmk1 ping to gateway failed", "esx08", ""),
                ("vSphere HA: VMkernel heartbeat datastore ping failed", H.VSAN, ""),
                ("vmk0 MTU mismatch with distributed switch", "esx08", ""),
                ("Virtual machine vmkernel-lab01 MTU check failed", "vmkernel-lab01", ""),
                ("VMkernel adapter SMTU-01 unreachable", "esx08", ""), ("VMkernel adapter xmtu mismatch", "esx08", ""),
                ("Network adapter jumbo frame mismatch on VMkernel interface", "esx08", "VMkernel MTU 보여줘"),
                ("vSAN: VMkernel ping test (large packet size)", H.VSAN, "ks-mgmt-cl01 vSAN VMkernel MTU 보여줘"),
                ("", H.VSAN, ""), (None, None, "")):
            with self.subTest(alert=alert, obj=obj):
                self.assertEqual(alert_checks.chip(alert, obj), want)

    def test_the_name_in_the_chip_and_which_alert_it_comes_from(self):
        # 부르는 쪽이 준 클러스터 이름은 이름꼴일 때만 싣는다 -- vCenter 가 모르는 꼴을 실으면 그 이름을 찾다 빈손이 된다.
        # A cluster name from the caller rides only when name-shaped; any other shape would be looked up and miss.
        self.assertEqual(alert_checks.chip(C.SMALL, "", cluster="ks-mgmt-cl01"), MTU)
        for odd in ("운영 클러스터", "vSAN Cluster(ks-mgmt-cl01)", "a, b 외 2", " "):
            with self.subTest(cluster=odd):
                self.assertEqual(alert_checks.chip(C.SMALL, "", cluster=odd), "vMotion VMkernel MTU 보여줘")
        # 보인 순서의 첫 알림이 칩을 정한다(표는 가장 높은 단계부터다). / The first alert shown decides the chip.
        self.assertEqual(alert_checks.first_chip([("vMotion has failed", H.VSAN), (VSAN_PING, H.VSAN), (C.SMALL, H.VSAN)]),
                         "ks-mgmt-cl01 vSAN VMkernel MTU 보여줘")
        self.assertEqual(alert_checks.first_chip([("vMotion has failed", H.VSAN)]), "")

    def test_the_sentences_handed_over_and_the_neighbours_that_stay(self):
        for q in MOVES:
            with self.subTest(q=q):
                self.assertTrue(alert_checks.asks_vmk_mtu(q))
                self.assertEqual(ask(q).get("topic"), "vmkernel_mtu")
        for q in STAYS:
            with self.subTest(q=q):
                self.assertFalse(alert_checks.asks_vmk_mtu(q))
                for svc in (C.lab(), C.lab(client=S.LabClient())):
                    self.assertNotEqual(ask(q, svc).get("topic"), "vmkernel_mtu")
        # name 인자는 이름꼴이 아니어도 대상 이름이다. / The `name` argument is an object name whatever its shape.
        self.assertTrue(alert_checks.asks_vmk_mtu("운영클러스터 VMkernel MTU 보여줘", "운영클러스터"))
        self.assertFalse(alert_checks.asks_vmk_mtu("운영클러스터 VMkernel MTU 보여줘"))
        self.assertFalse(alert_checks.asks_vmk_mtu("VMkernel MTU 설정 방법"))          # R2-6: said in so many words
        # R2-3: 모델이 name 칸에 VMkernel 낱말 자체를 넣어도 넘어간다 -- 지우면 문장에 VMkernel 이 남지 않았다.
        # The model putting the VMkernel word itself in `name` still goes over; removed, no VMkernel was left.
        for q, name in (("vmk1 MTU 보여줘", "vmk1"), ("VMkernel MTU 보여줘", "VMkernel"), ("VMkernel MTU 보여줘", "MTU"),
                        ("vmk0 mtu", "VMK0")):
            with self.subTest(q=q, name=name):
                self.assertTrue(alert_checks.asks_vmk_mtu(q, name))
                self.assertEqual(ask(q, name=name).get("topic"), "vmkernel_mtu")
        for tool in ("ops_query", "ops_get_metric"):
            with self.subTest(tool=tool):
                got, _ = call(tool, {"request": "vmk1 MTU 보여줘", "name": "vmk1"})
                self.assertEqual(got.get("other_tool"), "vcenter_query", got)

    def test_every_chip_this_table_can_make_is_one_operations_hands_over(self):
        for alert, obj in ((C.SMALL, H.VSAN), (VSAN_PING, H.VSAN), (C.SMALL, ""), ("VMkernel adapter MTU mismatch", "")):
            chip = alert_checks.chip(alert, obj)
            self.assertTrue(alert_checks.is_chip(chip) and alert_checks.asks_vmk_mtu(chip), chip)



def call(tool, args, client=None):
    """실제 서버의 도구 하나를 부른다(답, Operations 호출 수). / One call of a real server tool: (answer, API calls)."""
    import json
    from fastmcp import Client
    client = client or H.LabClient()
    n = {"c": 0}
    real = client.send

    async def send(prepared):
        n["c"] += 1
        return await real(prepared)
    client.send = send
    cfg = Config(api_host="product", api_user="u", api_password="p", max_response_chars=2800, lean_tools=True)
    mcp = ops_server.build_server(cfg, C.lab().index, client)

    async def run():
        async with Client(mcp) as c:
            r = await c.call_tool(tool, args, raise_on_error=False)
            return "".join(getattr(x, "text", "") for x in r.content)
    paging.clear()
    return json.loads(asyncio.run(run())), n["c"]


class TestTheHandOverTakesNothingFromADedicatedRoute(unittest.TestCase):
    """리뷰 621-1: 넘김이 _shared_routes 맨 앞에 있을 때 다른 전용 경로의 문장이 vCenter 의 VMkernel 표로 갔다. 게이트웨이가
    vcenter_query 에서 Ops 로 보낸 느려짐 문장은 Ops 가 vCenter 로 되넘겨 옮길 곳 없는 답("This is NOT the answer …")이 됐다.
    Review 621-1: at the head of _shared_routes the hand-over sent other routes' sentences to vCenter's VMkernel table,
    and a slowdown sentence the gateway had moved from vcenter_query to Ops was handed back, an answer nothing moved."""

    def _slow_lab(self):
        return C.lab(client=S.LabClient())

    def test_a_slowdown_sentence_that_suspects_the_mtu_is_still_the_slowdown_analysis(self):
        for tool in ("ops_query", "ops_top_n", "ops_get_metric"):
            with self.subTest(tool=tool):
                got, _ = call(tool, {"request": "esx08 어제 15시부터 느려졌어 VMkernel MTU 문제인 것 같아"}, S.LabClient())
                self.assertTrue(got.get("ok"), got)
                self.assertIn("전후 비교", got["reply"])
        for q in ("esx08 vmk MTU 가 1500 이라서 느린 것 같아", "esx08 vmk1 MTU 문제로 느려"):
            for tool in ("ops_query", "ops_top_n", "ops_get_metric"):
                with self.subTest(q=q, tool=tool):
                    got, calls = call(tool, {"request": q}, S.LabClient())
                    self.assertEqual(got.get("error"), "onset_unknown", got)        # asks when, as on main
                    self.assertEqual(calls, 0)
        got = ask("esx08 네트워크 문제로 느려진 것 같아 vmk1 MTU 가 1500 이던데", self._slow_lab())
        self.assertIn("변화 시점 탐색", got["reply"])

    def test_a_relations_sentence_is_still_the_relations_drawing(self):
        got = ask("esx08 VMkernel MTU 관계 보여줘", self._slow_lab())
        self.assertEqual(got["used"]["op_id"], "getRelationship", got)

    def test_an_issue_digest_is_still_the_alert_table(self):
        got = ask("VMkernel MTU 이슈 정리해줘")
        self.assertEqual(got["used"]["op_id"], "post_suite_api_api_alerts_query", got)
        self.assertIn("알림(Alerts) 진행 중", got["reply"])

    def test_a_how_to_or_a_change_is_not_answered_with_a_read(self):
        # 조회가 아닌 문장을 조회 표로 넘기지 않는다 -- 전의 답(문서 게이트 또는 no_match) 그대로.
        # A sentence that is not a read is not handed to a read table: the answer it had (document gate or no_match).
        for q in ("VMkernel MTU 어떻게 확인해?", "VMkernel MTU 9000 으로 설정하려면?", "esx08 vmk1 MTU 를 9000 으로 올려줘",
                  "VMkernel MTU 설정해줘", "VMkernel MTU 확인하는 법"):
            for tool in ("ops_query", "ops_top_n", "ops_get_metric"):
                with self.subTest(q=q, tool=tool):
                    got, _ = call(tool, {"request": q})
                    self.assertNotEqual(got.get("topic"), "vmkernel_mtu", got)
                    self.assertNotEqual(got.get("other_tool"), "vcenter_query", got)

    def test_the_hand_over_is_not_among_the_shared_routes(self):
        # 자리 자체를 지킨다: 양의 조건만으로도 위 문장들은 남지만, 넘김이 전용 경로 묶음 안(앞)에 다시 들어가면 조건에 낱말
        # 하나를 더할 때마다 그 낱말을 쓰는 경로의 문장을 빼앗는다(리뷰 621-1 의 뿌리).
        # The place itself: the positive condition alone keeps the sentences above, but back among (ahead of) the
        # dedicated routes every word later added to it would take that word's sentences (the root of review 621-1).
        for name in ("", "ks-mgmt-cl01"):
            with self.subTest(name=name):
                self.assertIsNone(asyncio.run(C.lab()._shared_routes(MTU, name)))

    def test_a_metric_asked_beside_the_mtu_is_still_the_metric(self):
        got = ask("esx08 CPU 사용률이랑 VMkernel MTU 보여줘", self._slow_lab())
        self.assertNotEqual(got.get("topic"), "vmkernel_mtu", got)


class TestTheZeroAnswerWithTheVsanRemark(unittest.TestCase):
    """리뷰 621-5·621-6: 0건 + "vSAN 객체에는 알람이 N건" 답의 확인 칩. / The check chip of a zero answer with the remark."""

    ALERT_CHIP = "vSAN Cluster(ks-mgmt-cl01) 알림 보여줘"

    def test_a_sentence_about_something_else_gets_no_mtu_chip(self):
        # "용량 알림"·"인증서 알림" 을 물은 답 밑의 MTU 칩은 물은 것과 무관하다. / Unrelated to what was asked.
        for q in ("ks-mgmt-cl01 용량 알림 보여줘", "ks-mgmt-cl01 디스크 알림 있어?", "ks-mgmt-cl01 인증서 알림 있어?",
                  "ks-mgmt-cl01 메모리 알림 있어?", "ks-mgmt-cl01 NTP 알림 있어?", "ks-mgmt-cl01 snapshot 알림 있어?",
                  "ks-mgmt-cl01 license 알림 보여줘",
                  # R2-1: 알림 경로의 낱말 표에 없는 주제 -- 표로 "다른 주제" 를 찾던 때는 칩이 붙었다.
                  # Topics the alert path's word tables do not list; looking there for "another topic" let the chip through.
                  "ks-mgmt-cl01 스토리지 알림", "ks-mgmt-cl01 하드웨어 알림", "ks-mgmt-cl01 성능 알림",
                  "ks-mgmt-cl01 라이선스 알림", "ks-mgmt-cl01 백업 알림", "ks-mgmt-cl01 보안 알림", "ks-mgmt-cl01 전원 알림",
                  "ks-mgmt-cl01 HA 알림", "ks-mgmt-cl01 스냅샷 알림",
                  # 다른 주제 낱말이 있으면 네트워크 낱말이 있어도 그 주제가 이긴다. / Another topic wins over a network word.
                  "ks-mgmt-cl01 디스크 연결 알림", "ks-mgmt-cl01 스토리지 네트워크 알림",
                  # 네트워크 낱말은 낱말 전체여야 한다. / A network word must be the whole word.
                  "ks-mgmt-cl01 연결끊김 알림", "ks-mgmt-cl01 핑거프린트 알림"):
            with self.subTest(q=q):
                out = ask(q)
                self.assertIn("vSAN 객체", out["reply"])
                chips = out.get("next") or []
                self.assertFalse([c for c in chips if alert_checks.is_chip(c)], chips)
                self.assertEqual(chips[0], self.ALERT_CHIP)

    def test_an_unconditioned_or_a_network_sentence_gets_it_first(self):
        for q in ("ks-mgmt-cl01 알림 있어?", "ks-mgmt-cl01 진행 중 알림 보여줘", "지난 7일 ks-mgmt-cl01 알림 요약은?",
                  "ks-mgmt-cl01 critical 알림 있어?", "ks-mgmt-cl01 네트워크 알림 있어?", "ks-mgmt-cl01 vMotion 알림 보여줘",
                  "ks-mgmt-cl01 통신 이슈 정리해줘", "ks-mgmt-cl01 ping 알림 있어?", "ks-mgmt-cl01 vSAN 알림 보여줘", ISSUE,
                  "ks-mgmt-cl01 알람 현황", "ks-mgmt-cl01 warning 알림 있어?", "ks-mgmt-cl01 심각 알림", "ks-mgmt-cl01 연결 알림",
                  "ks-mgmt-cl01 통신 문제 알림", "ks-mgmt-cl01 핑 알림", "ks-mgmt-cl01 MTU 알림", "ks-mgmt-cl01 VMkernel 알림",
                  "ks-mgmt-cl01 이슈 정리해줘", "ks-mgmt-cl01 오늘 알림", "ks-mgmt-cl01 어제 발생한 알림"):
            with self.subTest(q=q):
                self.assertEqual((ask(q).get("next") or [])[:2], [MTU, self.ALERT_CHIP])

    def test_with_room_for_one_chip_the_alert_chip_stays_not_the_check(self):
        # 상한 700·800: 칩 자리가 하나다. 확인 칩만 남으면 무슨 알림인지 보는 길이 없다 -- 확인 칩은 그 답에 다시 나온다.
        # Caps of 700 and 800 leave room for one chip. With the check chip alone there is no way to see which alerts
        # they are; the check chip is offered again under that answer.
        for cap in (700, 800):
            with self.subTest(cap=cap):
                svc = C.lab()
                svc.config.max_response_chars = cap
                out = ask(ISSUE, svc)
                self.assertEqual(out.get("next"), [self.ALERT_CHIP])
                self.assertLessEqual(wire_len(out), cap)
        svc = C.lab()
        svc.config.max_response_chars = 1000
        self.assertEqual(ask(ISSUE, svc)["next"][:2], [MTU, self.ALERT_CHIP])

    def test_when_the_targets_table_shows_alerts_their_chips_come_first_fix_chip_or_not(self):
        # 621-6: 조건이 "조치 칩이 있으면" 이라, 정의에 없는 알림(조치 칩 없음)이 표에 보이는 답에서는 vSAN 객체의 확인 칩이
        # 맨 앞에 섰다. 표에 알림이 보이면 확인 칩은 앞에 서지 않는다 -- vSAN 객체의 알림 칩을 누른 답에 나온다.
        # The condition was "a fix chip exists", so under a table showing an alert no definition carries (no fix chip)
        # the vSAN object's check chip led. With alerts in the table it does not; it comes one press away.
        class Own(H.LabClient):
            async def send(self, prepared):
                status, body, hdr = await super().send(prepared)
                if isinstance(body, dict) and "alerts" in body:
                    body = dict(body, alerts=list(body["alerts"]) + [H._alert("Cluster custom rule fired", "WARNING", "cl1")])
                return status, body, hdr
        for defs in (C.DEFS, None):
            with self.subTest(defs=bool(defs)):
                out = ask("ks-mgmt-cl01 알림 있어?", C.lab(defs=defs, client=Own()))
                self.assertIn("Cluster custom rule fired", out["reply"])
                self.assertIn("vSAN 객체", out["reply"])
                chips = out.get("next") or []
                self.assertFalse([c for c in chips if alert_checks.is_chip(c)], chips)
                self.assertEqual(chips[0], self.ALERT_CHIP)


if __name__ == "__main__":
    unittest.main()
