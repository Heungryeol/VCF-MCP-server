"""netdrop.py -- "sc-fill01 VM 에서 패킷 드롭 있는지 확인해 봐" (이슈 #418 #410, 2026-11-10 B).

159 에서 로그 도구가 "수집된 로그가 없어 확인할 수 없습니다" 라고 답했고, Ops 로 보내도 no_match 였다. 여기서는 랩 대역
(test_slowdown.LabClient)에 드롭 키를 더해 그 문장이 드롭 합계 표로 답하는지, 읽지 못한 방향이 0 으로 둔갑하지 않는지 본다.
랩 VM(ks-ops, 9.1.1)처럼 수신 드롭 수 statkey 가 없고 드롭 비율만 있는 모양도 본다.
"""
from __future__ import annotations

import asyncio
import os
import sys
import json
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import netdrop, slowdown                   # noqa: E402
from product_mcp.tools import wire_len                      # noqa: E402
import test_slowdown as S                                   # noqa: E402

HOUR = S.HOUR
NOW = S.NOW
RX, TX, PCT = netdrop.RX, netdrop.TX, netdrop.PCT
FIVE = 5 * 60000


def rx_from(t_ms, count=1.0):
    """t_ms 부터 5분 표본마다 count 개 수신 드롭, 그 전엔 0. / rx drops of `count` per 5-minute sample from t_ms on, 0 before."""
    return {RX: lambda d, t: 0.0 if t < t_ms else count}


def run(coro):
    with mock.patch("product_mcp.netdrop.time.time", return_value=NOW / 1000.0), \
            mock.patch("product_mcp.slowdown.time.time", return_value=NOW / 1000.0):
        return asyncio.run(coro)


def ask(svc, sentence, name=""):
    return run(svc.query(request=sentence, name=name))


class TestRouting(unittest.TestCase):
    def test_drop_sentences_are_taken_rankings_and_slowdowns_are_not(self):
        for s in ("db-01 VM 에서 packet drop 있는지 확인해 봐.", "db-01 VM 패킷 드롭 확인해줘", "db-01 네트워크 수신 드롭 있어?",
                  "db-01 패킷드롭이 있는지", "db-01 패킷 손실 있어?", "db-01 네트워크 유실 있었어?"):
            self.assertTrue(netdrop.asks(s), s)
        self.assertFalse(netdrop.asks("드롭 많은 VM 상위 5개"))          # 순위는 기존 경로 / rankings keep their path
        self.assertFalse(netdrop.asks("db-01 네트워크 사용량 추이"))
        self.assertFalse(netdrop.asks("데이터 손실 복구 방법"))              # 손실 alone is not a packet drop
        # "느려졌어 … 드롭" 은 느려짐 비교가 먼저 본다(_shared_routes 순서) / the slowdown route is checked first
        self.assertTrue(slowdown.asks("db-01 어제 15시부터 느려졌어 네트워크 드롭 있어?"))

    def test_alert_log_firewall_and_dropdown_sentences_are_not_taken(self):
        # 관리자 QA #430 (11-10): 알림·로그·방화벽 규칙 질문을 지표로 답했고, "드롭다운 메뉴" 에 VM 이름을 되물었다.
        for s in ("sc-fill01 드롭 알림 있어?", "패킷 드롭 알림", "드롭 경보", "sc-fill01 패킷 드롭 로그", "드롭된 패킷 로그 보여줘",
                  "sc-fill01 드롭 이벤트 보여줘", "packet drop events",      # 재QA(낮음): main 에서 알림이던 문장 / alert sentence on main
                  "sc-fill01 방화벽 drop 규칙 있어?", "DFW drop rule 확인", "드롭다운 메뉴에서 VM 선택이 안 돼",
                  "dropdown 메뉴가 안 보여"):
            self.assertFalse(netdrop.asks(s), s)
        # 지표 질문은 그대로 받는다 / plain metric sentences still are ours
        for s in ("sc-fill01 VM 에서 패킷드롭이 있는지 확인해 봐", "esx08 패킷 드롭 있어?", "어젯밤 2시~3시 db-01 드롭"):
            self.assertTrue(netdrop.asks(s), s)

    def test_a_short_name_does_not_fit_a_longer_host(self):
        # 관리자 QA #430: "esx1 패킷 드롭 있어?" 가 esx10.rainbow.lab 의 값으로 답했다(부분 문자열 일치, slowdown 에서 물려받음).
        self.assertFalse(slowdown.name_fits("esx1", "esx10.rainbow.lab"))
        self.assertTrue(slowdown.name_fits("esx10", "esx10.rainbow.lab"))
        self.assertTrue(slowdown.name_fits("esx10.rainbow.lab", "esx10.rainbow.lab"))
        self.assertTrue(slowdown.name_fits("KS-OPS", "ks-ops"))
        self.assertFalse(slowdown.name_fits("db-0", "db-01"))
        self.assertFalse(slowdown.name_fits("", "db-01"))

        class Esx10Client(S.LabClient):
            # "esx1" 로 물으면 Operations 가 esx10 을 돌려준다(부분 일치 조회) -- 그 값으로 답하면 안 된다.
            async def send(self, prepared):
                if prepared.method == "GET":
                    return 200, {"resourceList": [{"identifier": "h10", "resourceKey": {
                        "name": "esx10.rainbow.lab", "resourceKindKey": "HostSystem", "adapterKindKey": "VMWARE"}}]}, {}
                return await super().send(prepared)
        svc = S.lab_service(Esx10Client(extra=rx_from(NOW - HOUR)))
        out = ask(svc, "esx1 패킷 드롭 있어?")
        # #638 650-5/650b-1: "esx1" + another digit is a sibling host -- never answered for as in #430; it is only
        # offered, asked back with that one name.
        self.assertEqual(out.get("error"), "name_ambiguous", out)
        self.assertIn("esx10.rainbow.lab(호스트)", out["suggested_reply"])
        self.assertEqual(svc.client.bodies, [])                # no stats call for the wrong host

    def test_a_short_name_finds_its_own_host_beside_a_longer_one(self):
        # 관리자 재QA #430: esx1·esx10 이 둘 다 있으면 esx10 이 먼저 뽑혀 name_fits 에 걸리고 "esx1 0개" 로 답했다.
        # Admin re-QA #430: with esx1 and esx10 both present, esx10 was picked first and "esx1" was reported missing.
        class BothClient(S.LabClient):
            async def send(self, prepared):
                if prepared.method == "GET":
                    return 200, {"resourceList": [
                        {"identifier": "h10", "resourceKey": {"name": "esx10.rainbow.lab", "resourceKindKey": "HostSystem",
                                                              "adapterKindKey": "VMWARE"}},
                        {"identifier": "h1", "resourceKey": {"name": "esx1.rainbow.lab", "resourceKindKey": "HostSystem",
                                                             "adapterKindKey": "VMWARE"}}]}, {}
                return await super().send(prepared)
        svc = S.lab_service(BothClient(extra=rx_from(NOW - HOUR)))
        out = ask(svc, "esx1 패킷 드롭 있어?")
        self.assertNotEqual(out.get("error"), "not_found", out)
        self.assertIn("esx1.rainbow.lab", json.dumps(out, ensure_ascii=False))
        self.assertNotIn("esx10", json.dumps(out.get("reply") or "", ensure_ascii=False))

    def test_without_a_name_it_asks_for_one_and_calls_nothing(self):
        svc = S.lab()
        out = ask(svc, "VM 에서 패킷 드롭 있는지 확인해 봐")
        self.assertEqual(out.get("error"), "target_unknown")
        self.assertIn("이름", out["suggested_reply"])
        self.assertNotIn("next", out)                          # 답 없는 칩("드롭 많은 VM 상위 5개" -> no_metric) 금지
        self.assertEqual(svc.client.calls, [])


class TestTheAnswer(unittest.TestCase):
    def test_the_sentence_from_159_gets_rx_total_and_tx_marked_unread(self):
        svc = S.lab(extra=rx_from(NOW - 6 * HOUR))
        out = ask(svc, "db-01 VM 에서 packet drop 있는지 확인해 봐.")
        self.assertTrue(out.get("ok"), out)
        reply = out["reply"]
        self.assertIn("드롭 있음", reply)
        self.assertIn("수신(rx) 72개", reply)                  # 6 hours x 12 five-minute samples of 1
        self.assertIn("송신(tx)·드롭 비율(%) 은 읽지 못해 판정 밖", reply)
        self.assertNotIn("송신(tx) 0개", reply)
        self.assertIn("| 송신(tx) | 읽지 못함(not read) |", reply)
        self.assertIn("6/24", reply)                           # six hourly buckets with drops out of 24
        # 단위는 Operations 5분 값의 합이라고 적고, vCenter 차트와 대조 전임을 숨기지 않는다(관리자 QA #430).
        self.assertIn("Operations 5분 값을 1시간 칸으로 합산", reply)
        self.assertIn("미대조, unverified", reply)
        self.assertEqual(len(svc.client.bodies), 1)            # 한 질문 = 한 stats 호출 / one stats call
        body = svc.client.bodies[0]
        self.assertEqual(body["intervalType"], "MINUTES")
        self.assertEqual(body["intervalQuantifier"], 5)
        self.assertEqual(body["end"] - body["begin"], 24 * HOUR)
        for k in (RX, TX, PCT, "net:Aggregate of all instances|droppedRx_summation"):
            self.assertIn(k, body["statKey"])
        self.assertEqual(out["used"]["op_id"], "post_suite_api_api_resources_stats_query")
        self.assertLessEqual(wire_len(out), svc.config.max_response_chars)

    def test_a_lab_shaped_vm_without_an_rx_key_is_judged_by_tx_and_the_ratio(self):
        # ks-ops(9.1.1): droppedTx_summation 과 droppedPct 만 있다 -- 수신 드롭 수는 없다. 비율이 수신을 세는 것은 158 호스트 4대
        # 7일치로 확인했으므로(#462, 11-17: 송신 0 인 채로 수신 드롭이 있는 148개 표본에서만 비율 > 0) 수신은 비율로 판정하고,
        # #481 의 "확인하지 못함(unverified)"·"판정 밖" 은 더 쓰지 않는다. 표 행은 수가 없다고 밝힌다.
        # Only droppedTx_summation and droppedPct exist: no rx count. The 158 host data showed the ratio counts rx (#462:
        # ratio > 0 in exactly the 148 samples with rx drops while tx stayed 0), so rx is judged on the ratio and #481's
        # "unverified" / "outside the verdict" wording is gone. The table row says there is no count.
        svc = S.lab(extra={TX: lambda d, t: 0.0, PCT: lambda d, t: 0.0})
        out = ask(svc, "db-01 패킷 드롭 있어?")
        reply = out["reply"]
        first = reply.splitlines()[0]
        self.assertEqual(first, "db-01 판정(Verdict): 드롭 없음(0, 송신(tx)·드롭 비율(%) 기준) -- "
                                "VM 의 수신 드롭 수는 메트릭에 없는 수치입니다. 이 VM 의 드롭 비율이 0% 이기 때문에 수신 드롭이 없다고 판단합니다.", first)
        self.assertEqual(out["verdict"], first)
        self.assertIn("| 수신(rx) | 수 없음 -- 드롭 비율로 판정(no count; judged by the ratio) |", reply)
        self.assertNotIn("판정 밖", reply)
        self.assertNotIn("확인하지 못함", reply)
        self.assertNotIn("읽지 못함", reply)
        self.assertNotIn("드롭이 0 이 아니면", reply)
        self.assertTrue(out["data"]["rx_via_pct"])
        self.assertEqual(out["data"]["unread"], [])

    def test_a_ratio_above_zero_with_tx_at_zero_is_called_a_receive_side_drop(self):
        # 158 호스트의 모양 그대로: 송신 0, 비율 > 0 이면 수신 쪽이다. 수신 수가 없는 VM 에서 같은 모양이 오면 그렇게 말한다(#462).
        # The 158 host shape: tx 0 and ratio > 0 is the receive side; a VM without the rx count gets the same reading (#462).
        svc = S.lab(extra={TX: lambda d, t: 0.0, PCT: lambda d, t: 0.4 if t >= NOW - HOUR else 0.0})
        out = ask(svc, "db-01 패킷 드롭 있어?")
        self.assertIn("판정(Verdict): 드롭 있음(drops seen) -- 송신(tx) 0개, 드롭 비율 최대 0.40%. "
                      "VM 의 수신 드롭 수는 메트릭에 없는 수치입니다. 이 VM 의 드롭 비율이 0.40% 이기 때문에 수신 드롭이 있다고 판단합니다.",
                      out["reply"].splitlines()[0])
        self.assertIn("드롭이 0 이 아니면", out["reply"])
        # 3일 넘는 기간은 비율을 읽지 않으므로 수신은 다시 판정 밖이다 -- 비율 없이 "수신 0" 이 되지 않는다.
        # Over three days the ratio is not read, so rx is outside the verdict again -- no "rx 0" without the ratio.
        svc = S.lab(extra={TX: lambda d, t: 0.0, PCT: lambda d, t: 0.0})
        out = ask(svc, "db-01 지난 7일 패킷 드롭 있어?")
        first = out["reply"].splitlines()[0]
        self.assertTrue(first.startswith("db-01 판정(Verdict): 수신(rx)·드롭 비율(%) 은 읽지 못해 판정 밖(not read, not zero); 읽은 송신(tx) 기준 드롭 없음(0)"), first)
        self.assertNotIn("판단합니다", first)
        self.assertFalse(out["data"]["rx_via_pct"])

    def test_the_unread_part_leads_the_verdict_and_the_verdict_is_the_first_line(self):
        # #462 (159 11-10): 서버는 "드롭 없음(0 …). 수신(rx) 은 읽지 못해 판정 밖" 이었는데 모델의 첫 줄은 "드롭은 발생하지
        # 않았습니다" -- 꼬리 문장을 버렸다. 못 읽은 것이 판정의 머리에 오고, 판정이 답의 첫 줄이며, 베낄 문장이 `verdict` 값으로 따로 온다.
        # 수신 수는 비율로 판정하게 되어(#462 11-17) 못 읽은 것이 머리에 오는 모양은 송신·비율이 안 온 경우로 본다.
        # Since rx is judged on the ratio (#462, 11-17) the unread-leads shape is shown with tx and the ratio missing.
        svc = S.lab_service(S.LabClient(extra={RX: lambda d, t: 0.0}))
        out = ask(svc, "db-01 VM 에서 패킷드롭이 있는지 확인해 봐")
        first = out["reply"].splitlines()[0]
        self.assertTrue(first.startswith("db-01 판정(Verdict): 송신(tx)·드롭 비율(%) 은 읽지 못해 판정 밖(not read, not zero)"), first)
        self.assertEqual(out["verdict"], first)
        self.assertIn("네트워크 패킷 드롭(packet drops) --", out["reply"].splitlines()[1])   # 기간 줄은 둘째 줄 / period line second
        self.assertIn("FIRST line must be `verdict`", out["note"])
        self.assertIn("never shorten it to '드롭 없음'", out["note"])
        # 드롭이 있으면 "있음" 이 머리, 못 읽은 것은 뒤 / seen leads, unread follows
        svc = S.lab_service(S.LabClient(extra=rx_from(NOW - HOUR)))
        out = ask(svc, "db-01 VM 에서 패킷드롭이 있는지 확인해 봐")
        self.assertTrue(out["verdict"].startswith("db-01 판정(Verdict): 드롭 있음(drops seen) -- 수신(rx)"), out["verdict"])
        self.assertIn("송신(tx)·드롭 비율(%) 은 읽지 못해 판정 밖", out["verdict"])

    def test_a_ratio_above_zero_with_tx_unread_names_no_direction(self):
        # 관리자 QA #711 F1: 송신 키가 안 왔는데(수신 수도 없음) 비율만 0 을 넘으면 c01cee1 은 "송신이 0 이니 수신(rx) 쪽 드롭. 송신(tx) 은
        # 읽지 못해 판정 밖" 이라고 한 줄에서 모순되게 답했다 -- 못 읽은 송신이 빈 합 0 으로 읽혔다. 방향은 말하지 않는다.
        # Admin QA on #711, F1: with no tx key (and no rx count) and the ratio above 0, c01cee1 said "tx is 0, so rx-side" and
        # "tx not read" on one line -- the unread tx read as an empty sum, 0. No direction is named.
        svc = S.lab(extra={PCT: lambda d, t: 0.4 if t >= NOW - HOUR else 0.0})
        out = ask(svc, "db-01 패킷 드롭 있어?")
        first = out["reply"].splitlines()[0]
        self.assertEqual(first, "db-01 판정(Verdict): 드롭 있음(drops seen) -- 드롭 비율 최대 0.40%. "
                                "VM 의 수신 드롭 수는 메트릭에 없는 수치입니다. "
                                "송신(tx) 은 읽지 못해 판정 밖(not read, not zero) -- "
                                "수신·송신 어느 쪽 드롭인지는 가리지 못함(direction not known).", first)
        self.assertEqual(out["verdict"], first)
        self.assertNotIn("송신이 0", out["reply"])
        self.assertNotIn("수신 드롭이 있다고", out["reply"])
        self.assertNotIn("송신(tx) 0개", out["reply"])
        self.assertEqual(out["data"]["unread"], ["송신(tx)"])
        self.assertTrue(out["data"]["rx_via_pct"])
        self.assertNotIn(TX, out["data"]["drops"])

    def test_a_ratio_above_zero_with_tx_above_zero_is_not_called_a_receive_side_drop(self):
        # 송신 드롭이 있으면 비율이 0 을 넘는 것이 수신 때문인지 알 수 없다 -- "수신 쪽" 이라고 하지 않고 수신은 비율로 봤다고만 적는다
        # (관리자 QA #711 F6: 이 조건을 지워도, 이 꼬리 문장을 지워도 시험이 통과했다).
        # With tx drops the ratio above 0 need not be rx: no "rx-side", only that rx was judged on the ratio (admin QA on #711,
        # F6: the tests passed with this condition removed, and with this clause removed).
        svc = S.lab(extra={TX: lambda d, t: 3.0 if t >= NOW - HOUR else 0.0, PCT: lambda d, t: 0.4 if t >= NOW - HOUR else 0.0})
        out = ask(svc, "db-01 패킷 드롭 있어?")
        first = out["reply"].splitlines()[0]
        self.assertEqual(first, "db-01 판정(Verdict): 드롭 있음(drops seen) -- 송신(tx) 36개, 드롭 비율 최대 0.40%. "
                                "VM 의 수신 드롭 수는 메트릭에 없는 수치입니다. 송신 드롭도 있어 드롭 비율 0.40% 가 수신 드롭인지는 가리지 못합니다.", first)
        self.assertNotIn("수신 드롭이 있다고", out["reply"])
        self.assertNotIn("가리지 못함", out["reply"])
        self.assertEqual(out["data"]["unread"], [])

    def test_without_the_ratio_a_missing_rx_count_stays_outside_the_verdict(self):
        # 비율을 읽지 못했으면 수신을 비율로 봤다고 할 수 없다 -- 송신만 온 VM 의 수신은 판정 밖 그대로다(관리자 QA #711 F6).
        # Without the ratio rx cannot be "judged by the ratio": on a VM with tx only, rx stays outside the verdict (F6).
        svc = S.lab(extra={TX: lambda d, t: 0.0})
        out = ask(svc, "db-01 패킷 드롭 있어?")
        first = out["reply"].splitlines()[0]
        self.assertEqual(first, "db-01 판정(Verdict): 수신(rx)·드롭 비율(%) 은 읽지 못해 판정 밖(not read, not zero); "
                                "읽은 송신(tx) 기준 드롭 없음(0).", first)
        self.assertIn("| 수신(rx) | 읽지 못함(not read) |", out["reply"])
        self.assertNotIn("비율로", out["reply"])
        self.assertFalse(out["data"]["rx_via_pct"])
        self.assertEqual(out["data"]["unread"], ["수신(rx)", "드롭 비율(%)"])

    def test_with_the_rx_count_read_nothing_is_said_to_be_judged_by_the_ratio(self):
        # 수신 수가 있으면 수로 판정한다 -- "수 대신 비율로 봄" 은 수가 없을 때만의 말이다(관리자 QA #711 F6).
        # With the rx count read, the count is the verdict: "judged by the ratio" belongs to the no-count shape only (F6).
        zero = lambda d, t: 0.0                                  # noqa: E731
        svc = S.lab(extra={RX: zero, TX: zero, PCT: zero})
        out = ask(svc, "db-01 패킷 드롭 있어?")
        first = out["reply"].splitlines()[0]
        self.assertEqual(first, "db-01 판정(Verdict): 드롭 없음(0, 수신(rx)·송신(tx)·드롭 비율(%) 기준).", first)
        self.assertNotIn("비율로", out["reply"])
        self.assertFalse(out["data"]["rx_via_pct"])
        # 수신 수가 0 을 넘고 비율도 넘을 때도 같다 -- 수가 답이고 "수신 쪽"·"비율로 봄" 은 붙지 않는다.
        # Same with rx and the ratio above 0: the count answers; neither "rx-side" nor "judged by the ratio" is added.
        svc = S.lab(extra={RX: lambda d, t: 5.0 if t >= NOW - HOUR else 0.0, TX: zero,
                           PCT: lambda d, t: 0.2 if t >= NOW - HOUR else 0.0})
        out = ask(svc, "db-01 패킷 드롭 있어?")
        first = out["reply"].splitlines()[0]
        self.assertEqual(first, "db-01 판정(Verdict): 드롭 있음(drops seen) -- 수신(rx) 60개, 송신(tx) 0개, 드롭 비율 최대 0.20%.", first)
        self.assertFalse(out["data"]["rx_via_pct"])
        # 수신 수로 드롭을 봤고 송신·비율을 못 읽은 답: 방향은 수신 수가 말한다 -- "가리지 못함" 은 붙지 않는다.
        # Drops seen on the rx count with tx and the ratio unread: the count names the direction; no "cannot be told".
        svc = S.lab(extra=rx_from(NOW - HOUR))
        out = ask(svc, "db-01 패킷 드롭 있어?")
        first = out["reply"].splitlines()[0]
        self.assertEqual(first, "db-01 판정(Verdict): 드롭 있음(drops seen) -- 수신(rx) 12개. "
                                "송신(tx)·드롭 비율(%) 은 읽지 못해 판정 밖(not read, not zero).", first)

    def test_a_zero_ratio_with_tx_unread_leaves_only_tx_outside_the_verdict(self):
        # 비율만 왔고 0 이면: 수신은 비율로 봤으니 판정 안, 송신만 판정 밖 -- 못 읽은 것이 머리에 오고 수신의 근거가 꼬리에 남는다
        # (관리자 QA #711 F6: 꼬리를 지워도 통과했다).
        # The ratio alone, at 0: rx is inside the verdict (by the ratio), tx alone is outside; the unread part leads and the
        # reason for rx stays as the tail (F6: the tests passed with the tail removed).
        svc = S.lab(extra={PCT: lambda d, t: 0.0})
        out = ask(svc, "db-01 패킷 드롭 있어?")
        first = out["reply"].splitlines()[0]
        self.assertEqual(first, "db-01 판정(Verdict): 송신(tx) 은 읽지 못해 판정 밖(not read, not zero); "
                                "읽은 드롭 비율(%) 기준 드롭 없음(0) -- "
                                "VM 의 수신 드롭 수는 메트릭에 없는 수치입니다. 이 VM 의 드롭 비율이 0% 이기 때문에 수신 드롭이 없다고 판단합니다.", first)
        self.assertNotIn("가리지 못함", out["reply"])
        self.assertEqual(out["data"]["unread"], ["송신(tx)"])

    def test_a_nonzero_ratio_alone_means_drops_were_seen(self):
        svc = S.lab(extra={TX: lambda d, t: 0.0, PCT: lambda d, t: 0.4 if t >= NOW - HOUR else 0.0})
        out = ask(svc, "db-01 패킷 드롭 있어?")
        self.assertIn("드롭 있음(drops seen) -- 송신(tx) 0개, 드롭 비율 최대 0.40%", out["reply"])
        self.assertIn("| 드롭 비율(%) | 최대 0.40% |", out["reply"])

    def test_all_keys_unread_is_no_data_not_none(self):
        svc = S.lab()                                          # LabClient has no drop keys at all
        out = ask(svc, "db-01 패킷 드롭 있어?")
        self.assertEqual(out.get("error"), "no_data")
        self.assertIn("읽지 못했습니다", out["suggested_reply"])
        self.assertIn("0 이라는 뜻이 아닙니다", out["suggested_reply"])
        self.assertNotIn("없음", out["suggested_reply"])

    def test_last_hour_keeps_five_minute_buckets_and_the_asked_window(self):
        svc = S.lab(extra=rx_from(NOW - 30 * 60000, 3.0))
        out = ask(svc, "db-01 네트워크 수신 드롭 지난 1시간")
        self.assertTrue(out.get("ok"), out)
        body = svc.client.bodies[0]
        self.assertEqual(body["end"] - body["begin"], HOUR)
        self.assertIn("5분 칸", out["reply"])
        self.assertIn("수신(rx) 18개", out["reply"])            # 6 five-minute samples of 3
        self.assertIn("6/12", out["reply"])

    def test_a_seven_day_window_is_hourly_and_the_peak_hour_is_named(self):
        # 3일 넘는 기간은 5분 원본이 1000점 상한(api_client.redact)을 넘으므로 서버의 1시간 SUM 롤업으로 수만 읽는다.
        spike = NOW - 50 * HOUR - (NOW % HOUR)
        svc = S.lab(extra={RX: lambda d, t: 500.0 if t == spike else 1.0, PCT: lambda d, t: 0.0})
        out = ask(svc, "db-01 지난 7일 네트워크 드롭")
        body = svc.client.bodies[0]
        self.assertEqual(body["end"] - body["begin"], 7 * 24 * HOUR)
        self.assertEqual((body["intervalType"], body["rollUpType"]), ("HOURS", "SUM"))
        self.assertNotIn(PCT, body["statKey"])
        self.assertIn("1시간 합계(서버 롤업 SUM)", out["reply"])
        self.assertIn(slowdown.kst(spike) + " 500개", out["reply"])
        self.assertIn("| 드롭 비율(%) | 3일 넘는 기간은 읽지 않음", out["reply"])

    def test_fractional_lab_counts_keep_one_decimal(self):
        svc = S.lab(extra={RX: lambda d, t: 0.3 if t >= NOW - FIVE * 2 else 0.0, TX: lambda d, t: 0.0})
        out = ask(svc, "db-01 패킷 드롭 있어?")
        self.assertIn("수신(rx) 0.6개", out["reply"])
        self.assertNotIn("수신(rx) 1개", out["reply"])

    def test_a_name_that_is_not_in_the_lab_is_not_found(self):
        svc = S.lab(extra=rx_from(NOW - HOUR))
        out = ask(svc, "web-99 패킷 드롭 있어?")
        self.assertIn(out.get("error"), ("not_found", "no_match"))
        self.assertEqual(svc.client.bodies, [])

    def test_the_name_argument_is_the_target(self):
        svc = S.lab(extra=rx_from(NOW - HOUR))
        out = ask(svc, "패킷 드롭 있어?", name="db-01")
        self.assertTrue(out.get("ok"), out)
        self.assertIn("db-01 판정(Verdict)", out["reply"])

    def test_a_tiny_cap_keeps_the_verdict_and_drops_the_table(self):
        svc = S.lab(extra=rx_from(NOW - 6 * HOUR), cap=900)
        out = ask(svc, "db-01 패킷 드롭 있어?")
        self.assertLessEqual(wire_len(out), 900)
        self.assertIn("판정(Verdict): 드롭 있음", out["reply"])
        self.assertNotIn("| 지표(Metric) |", out["reply"])


class NamedLab(S.LabClient):
    """랩 대역과 같되 VM 이름·종류를 고른다. / The lab stand-in with a chosen object name and kind."""

    def __init__(self, name, kind="VirtualMachine", extra=None):
        super().__init__(extra=extra)
        self.name, self.kind = name, kind

    async def send(self, prepared):
        if prepared.method == "GET":
            self.calls.append((prepared.method, str(prepared.url)))
            if self.name in ((prepared.query or {}).get("name") or []):
                return 200, {"resourceList": [{"identifier": "v1", "resourceKey": {
                    "name": self.name, "resourceKindKey": self.kind, "adapterKindKey": "VMWARE"}}]}, {}
            return 200, {"resourceList": []}, {}
        return await super().send(prepared)


class TestAdminWording711(unittest.TestCase):
    """관리자 결정(11-17 13:44, #711 F2·F4)과 #711+#714 독립 리뷰(R711-1~5) 가 정한 모양.
    The shapes the admin's decision (11-17 13:44, #711 F2/F4) and the #711+#714 review (R711-1..5) set."""

    def first(self, extra, sentence="db-01 패킷 드롭 있어?", svc=None):
        out = ask(svc or S.lab(extra=extra), sentence)
        return out, out["reply"].splitlines()[0]

    def test_tx_at_zero_and_a_ratio_above_zero_is_the_admins_sentence_exactly(self):
        # R711-5 K10: with `elif` turned into `if` the "있다고" sentence and another clause both went out; assertIn passed.
        out, first = self.first({TX: lambda d, t: 0.0, PCT: lambda d, t: 0.4 if t >= NOW - HOUR else 0.0})
        self.assertEqual(first, "db-01 판정(Verdict): 드롭 있음(drops seen) -- 송신(tx) 0개, 드롭 비율 최대 0.40%. "
                                "VM 의 수신 드롭 수는 메트릭에 없는 수치입니다. 이 VM 의 드롭 비율이 0.40% 이기 때문에 "
                                "수신 드롭이 있다고 판단합니다.", first)
        self.assertEqual(out["verdict"], first)

    def test_a_fractional_tx_is_not_zero(self):
        # R711-5 K13: lab hosts send 0.3-style values; "== 0" turned into "< 1" would call 0.3 zero.
        out, first = self.first({TX: lambda d, t: 0.3 if t >= NOW - FIVE else 0.0,
                                 PCT: lambda d, t: 0.4 if t >= NOW - HOUR else 0.0})
        self.assertIn("송신 드롭도 있어 드롭 비율 0.40% 가 수신 드롭인지는 가리지 못합니다", first)
        self.assertNotIn("수신 드롭이 있다고", out["reply"])

    def test_with_the_rx_count_read_and_tx_unread_the_direction_is_not_doubted(self):
        # R711-5 K08: rx count > 0, tx unread, ratio > 0 -- the count names the direction; the no-count wording is absent.
        out, first = self.first({RX: lambda d, t: 5.0 if t >= NOW - HOUR else 0.0,
                                 PCT: lambda d, t: 0.4 if t >= NOW - HOUR else 0.0})
        self.assertEqual(first, "db-01 판정(Verdict): 드롭 있음(drops seen) -- 수신(rx) 60개, 드롭 비율 최대 0.40%. "
                                "송신(tx) 은 읽지 못해 판정 밖(not read, not zero).", first)
        self.assertNotIn("메트릭에 없는", out["reply"])

    def test_tx_drops_with_the_ratio_at_zero_leave_rx_outside_the_verdict(self):
        # R711-3: tx 36 while the ratio read 0% throughout -- that ratio did not count tx, so "no rx drops" from it is unsaid.
        out, first = self.first({TX: lambda d, t: 3.0 if t >= NOW - HOUR else 0.0, PCT: lambda d, t: 0.0})
        self.assertEqual(first, "db-01 판정(Verdict): 드롭 있음(drops seen) -- 송신(tx) 36개, 드롭 비율 최대 0%. "
                                "VM 의 수신 드롭 수는 메트릭에 없는 수치입니다. 송신 드롭이 있는데 드롭 비율이 0% 라 "
                                "수신은 판정 밖(not judged).", first)
        self.assertIn("| 수신(rx) | 수 없음 -- 송신 드롭이 있는데 드롭 비율이 0% 라 비율로 판정하지 않음 |", out["reply"])
        self.assertNotIn("없다고 판단", out["reply"])
        self.assertFalse(out["data"]["rx_via_pct"])

    def test_a_ratio_with_few_samples_says_how_few(self):
        # R711-2: three ratio samples in a day gave "no rx drops" with nothing to say how thin that was. Counted against the
        # window's 5-minute slots, also with tx unread (R711b-3); the admin's sentence keeps its full stop.
        for extra in ({TX: lambda d, t: 0.0, PCT: lambda d, t: 0.0 if t >= NOW - 15 * 60000 else None},
                      {PCT: lambda d, t: 0.0 if t >= NOW - 15 * 60000 else None}):
            out, first = self.first(extra)
            self.assertRegex(first, r"수신 드롭이 없다고 판단합니다\. 드롭 비율 표본 3개\(이 기간 5분 칸 288개 중\)\.$")

    def test_the_sample_remark_starts_below_half_of_the_window(self):
        # R711b-4 M07/M08: 144 of 288 slots says nothing, 143 says the count.
        for kept, said in ((144, False), (143, True)):
            out, first = self.first({TX: lambda d, t: 0.0,
                                     PCT: lambda d, t, k=kept: 0.0 if t >= NOW - k * FIVE else None})
            self.assertEqual("드롭 비율 표본" in first, said, (kept, first))

    def test_a_host_without_the_rx_count_keeps_rx_outside_the_verdict(self):
        # R711b-1: lab hosts have the rx count, so a host's missing rx is unread, not absent from the metric set; the
        # admin's wording is for VMs. A host is judged as before #711.
        svc = S.lab_service(NamedLab("esx40.rainbow.lab", "HostSystem", {TX: lambda d, t: 0.0, PCT: lambda d, t: 0.0}))
        out, first = self.first(None, "esx40.rainbow.lab 패킷 드롭 있어?", svc)
        self.assertEqual(first, "esx40.rainbow.lab 판정(Verdict): 수신(rx) 은 읽지 못해 판정 밖(not read, not zero); "
                                "읽은 송신(tx)·드롭 비율(%) 기준 드롭 없음(0).", first)
        self.assertNotIn("메트릭에 없는", out["reply"])
        self.assertFalse(out["data"]["rx_via_pct"])

    def test_a_tiny_tx_sum_is_not_zero(self):
        # R711b-2: one 0.04 tx sample rounded to 0 and "rx drops" went out, with "0개" in the table beside a drop.
        out, first = self.first({TX: lambda d, t: 0.04 if t == NOW - (NOW % FIVE) - FIVE else 0.0,
                                 PCT: lambda d, t: 0.4 if t >= NOW - HOUR else 0.0})
        self.assertIn("송신(tx) <0.1개", first)
        self.assertIn("가리지 못합니다", first)
        self.assertNotIn("있다고 판단", out["reply"])
        out, first = self.first({TX: lambda d, t: 0.04 if t == NOW - (NOW % FIVE) - FIVE else 0.0, PCT: lambda d, t: 0.0})
        self.assertTrue(first.startswith("db-01 판정(Verdict): 드롭 있음(drops seen) -- 송신(tx) <0.1개"), first)   # R711c-3 N08
        self.assertIn("수신은 판정 밖(not judged)", first)
        self.assertGreater(out["data"]["drops"][TX]["total"], 0)                                           # R711c-2
        self.assertNotIn("없다고 판단", out["reply"])

    def test_a_tiny_ratio_is_a_drop_not_a_zero(self):
        # R711c-1: 0.0000004% rounded to 0 and "수신 드롭이 없다고 판단" went out beside a table showing 0.00000040%.
        one = NOW - (NOW % FIVE) - FIVE
        for extra in ({TX: lambda d, t: 0.0, PCT: lambda d, t: 4e-7 if t == one else 0.0},
                      {PCT: lambda d, t: 4e-7 if t == one else 0.0}):
            out, first = self.first(extra)
            self.assertTrue(first.startswith("db-01 판정(Verdict): 드롭 있음(drops seen)"), first)
            self.assertNotIn("없다고 판단", out["reply"])
            self.assertGreater(out["data"]["drops"][PCT]["max_pct"], 0)
        out, first = self.first({TX: lambda d, t: 0.0, PCT: lambda d, t: 4e-7 if t == one else 0.0})
        self.assertIn("이 VM 의 드롭 비율이 0.00000040% 이기 때문에 수신 드롭이 있다고 판단합니다", first)
        # R711d-1 D02: with a small tx the unrounded ratio is not "0%" either.
        out, first = self.first({TX: lambda d, t: 0.04 if t == one else 0.0, PCT: lambda d, t: 4e-7 if t == one else 0.0})
        self.assertIn("송신 드롭도 있어 드롭 비율 0.00000040% 가 수신 드롭인지는 가리지 못합니다", first)
        self.assertNotIn("드롭 비율이 0% 라", out["reply"])

    def test_a_thin_ratio_above_zero_says_how_thin(self):
        # R711c-3 N24: the sample remark on the "있다" branch too.
        out, first = self.first({TX: lambda d, t: 0.0, PCT: lambda d, t: 0.4 if t >= NOW - 15 * 60000 else None})
        self.assertRegex(first, r"수신 드롭이 있다고 판단합니다\. 드롭 비율 표본 3개\(이 기간 5분 칸 288개 중\)\.$")

    def test_a_seven_day_answer_offers_another_window(self):
        # R711c-3 N15: the 7-day answer's first chip was the 7-day question again.
        out, _ = self.first({RX: lambda d, t: 0.0, TX: lambda d, t: 0.0}, "db-01 지난 7일 네트워크 드롭")
        self.assertEqual(out["next"][0], "db-01 지난 24시간 네트워크 드롭")

    def test_a_three_day_answer_does_not_offer_the_same_question(self):
        # R711b-6: "지난 3일" answered with "지난 3일" as its first chip.
        out, _ = self.first({TX: lambda d, t: 0.0, PCT: lambda d, t: 0.0}, "db-01 지난 3일 네트워크 드롭")
        self.assertTrue(out["data"]["rx_via_pct"])
        self.assertEqual(out["next"][0], "db-01 지난 24시간 네트워크 드롭")

    def test_a_tiny_ratio_is_written_without_an_exponent(self):
        # R711b-7: "4e-06%" went out inside the admin's sentence.
        self.assertEqual(netdrop._pct(0.000004), "0.0000040%")
        self.assertEqual(netdrop._pct(0.00028), "0.00028%")
        self.assertEqual(netdrop._pct(0.4), "0.40%")

    def test_the_last_rungs_keep_the_verdict_line_whole(self):
        # R711b-4 M17-M20: no test reached the used and period-line rungs, and cutting the verdict line passed.
        name = "ks-prd-oracle-db-cluster-node-01.corp.example.com"
        extra = {TX: lambda d, t: 0.0, PCT: lambda d, t: 0.4 if t >= NOW - HOUR else 0.0}
        wide = ask(S.lab_service(NamedLab(name, extra=extra)), f"{name} 패킷 드롭 있어?")
        for cap, lines in ((850, 2), (540, 1)):
            svc = S.lab_service(NamedLab(name, extra=extra))
            svc.config.max_response_chars = cap
            out = ask(svc, f"{name} 패킷 드롭 있어?")
            self.assertLessEqual(wire_len(out), cap, out)
            self.assertEqual(out["used"]["shrunk"], "over cap")
            self.assertEqual(out["note"], "Copy line 1 of `reply` word for word first.")
            self.assertEqual(len(out["reply"].splitlines()), lines, out["reply"])
            self.assertEqual(out["reply"].splitlines()[0], wide["reply"].splitlines()[0])

    def test_the_first_chip_reads_the_ratio_when_rx_was_judged_by_it(self):
        # R711-4: the 7-day chip does not read the ratio, so rx left the verdict on the very next answer.
        out, _ = self.first({TX: lambda d, t: 0.0, PCT: lambda d, t: 0.4 if t >= NOW - HOUR else 0.0})
        self.assertEqual(out["next"][0], "db-01 지난 3일 네트워크 드롭")
        out, _ = self.first({RX: lambda d, t: 0.0, TX: lambda d, t: 0.0, PCT: lambda d, t: 0.0})
        self.assertEqual(out["next"][0], "db-01 지난 7일 네트워크 드롭")

    def test_a_long_name_with_the_admins_sentence_stays_under_a_1000_cap(self):
        # R711-1: a 49-character name with the ratio alone came to 1020 at cap 1000; the verdict line must stay whole.
        name = "ks-prd-oracle-db-cluster-node-01.corp.example.com"
        for extra in ({PCT: lambda d, t: 0.4 if t >= NOW - HOUR else 0.0},
                      {TX: lambda d, t: 0.0, PCT: lambda d, t: 0.4 if t >= NOW - HOUR else 0.0},
                      {TX: lambda d, t: 3.0 if t >= NOW - HOUR else 0.0, PCT: lambda d, t: 0.0}):
            svc = S.lab_service(NamedLab(name, extra=extra))
            svc.config.max_response_chars = 1000
            out = ask(svc, f"{name} VM 패킷 드롭 있어?")
            self.assertLessEqual(wire_len(out), 1000, out)
            self.assertTrue(out["reply"].startswith(f"{name} 판정(Verdict): 드롭 있음"), out["reply"])
            self.assertIn("메트릭에 없는 수치입니다", out["reply"].splitlines()[0])


if __name__ == "__main__":
    unittest.main()
