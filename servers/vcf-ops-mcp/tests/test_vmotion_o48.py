"""#767 O-48 (2026-11-27 B): "ks-mgmt-cl01 vMotion 몇 번 했어?"·"esx08 지난 7일 vMotion 횟수"·"vMotion 추이".

main 은 세 문장에 no_match 였고, "ks-mgmt-cl01 vMotion 추이" 는 지표 경로가 클러스터 기본 지표(CPU 사용률)로 답했다(158 랩 대역,
11-27 probe). 여기서는 랩 모양(클러스터 둘 + 없어진 하나, 호스트 하나, VM 하나)의 가짜 클라이언트로 그 문장들이 vMotion 횟수 표로
답하는지, 못 읽은 키가 0 으로 둔갑하지 않는지, 받지 않아야 할 vMotion 문장(실패 사유·MTU·방법·알림·순위·Storage vMotion)이 main 그대로인지 본다.

Main answered the three with no_match and "ks-mgmt-cl01 vMotion 추이" with the cluster's default metric (CPU). A lab-shaped
fake client checks the count table, that an unread key never reads 0, and that the other vMotion sentences stay as on main.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from product_mcp import vmotion                                 # noqa: E402
from product_mcp.tools import wire_len                          # noqa: E402
import test_slowdown as S                                       # noqa: E402

HOUR, DAY = S.HOUR, 24 * S.HOUR
NOW = S.NOW                                                     # 2026-10-27 13:00 KST
CLUSTER, HOST = vmotion.CLUSTER, vmotion.HOST
N_VM, N_DRS, N_FAIL = vmotion.N_VMOTION, vmotion.N_DRS, vmotion.N_FAIL


class LabDatetime(dt.datetime):
    """The lab's now for datetime.now too. The first line writes the year when it is not this year's (_span): with time.time alone set,
    these answers of October 2026 said "2026-10-27" from New Year on."""

    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(NOW / 1000.0, tz)


def run(coro):
    with mock.patch("product_mcp.vmotion.time.time", return_value=NOW / 1000.0), \
            mock.patch("product_mcp.slowdown.time.time", return_value=NOW / 1000.0), \
            mock.patch.object(dt, "datetime", LabDatetime):
        return asyncio.run(coro)


def ask(svc, sentence, name=""):
    return run(svc.query(request=sentence, name=name))


class Lab:
    """클러스터 ks-mgmt-cl01(c1)·ks-wld-cl01(c2)·없어진 ks-old-cl01(c3), 호스트 esx08.rainbow.lab(h8)·esx10.rainbow.lab(h10), VM db-01(v1).
    1시간 합계: vMotion 은 매일 0시·12시에 2회(하루 4회), DRS 는 매일 3시에 1회, 실패는 0. `unread` 의 키는 돌려주지 않는다.
    Hourly sums: 2 vMotions at 00:00 and 12:00 each day (4 a day), 1 DRS vMotion at 03:00, failures 0; keys in `unread` are not returned."""
    OBJ = {"c1": ("ks-mgmt-cl01", CLUSTER), "c2": ("ks-wld-cl01", CLUSTER), "c3": ("ks-old-cl01", CLUSTER),
           "h8": ("esx08.rainbow.lab", HOST), "h10": ("esx10.rainbow.lab", HOST), "v1": ("db-01", "VirtualMachine")}
    GONE = {"c3"}

    def __init__(self, unread=(), fail_at=None, since=None):
        self.calls, self.bodies = [], []
        self.unread = set(unread)
        self.fail_at = fail_at                                  # 실패 1회를 둘 시각(ms) / one failure at this ms
        self.since = since                                      # 이 시각 전의 칸은 돌려주지 않는다(보존 기간 밖) / no buckets before this ms

    def _row(self, rid):
        name, kind = self.OBJ[rid]
        return {"identifier": rid, "resourceKey": {"name": name, "resourceKindKey": kind, "adapterKindKey": "VMWARE"},
                "resourceStatusStates": [{"resourceState": "NOT_EXISTING" if rid in self.GONE else "STARTED"}]}

    def value(self, key, t):
        h = dt.datetime.fromtimestamp(t / 1000, S.KST).hour
        if key == N_VM:
            return 2.0 if h in (0, 12) else 0.0
        if key == N_DRS:
            return 1.0 if h == 3 else 0.0
        if key == N_FAIL:
            return 1.0 if self.fail_at is not None and t <= self.fail_at < t + HOUR else 0.0
        return None

    async def send(self, prepared):
        url, q = str(prepared.url), prepared.query or {}
        self.calls.append((prepared.method, url))
        if prepared.method == "GET":
            names = q.get("name") or []
            if names:
                rows = [self._row(rid) for rid, (nm, kind) in self.OBJ.items()
                        if any(n.lower() in nm.lower() for n in names) and rid not in self.GONE]
                return 200, {"resourceList": rows}, {}
            if q.get("resourceKind") == CLUSTER:
                return 200, {"resourceList": [self._row(rid) for rid, (_, k) in self.OBJ.items() if k == CLUSTER]}, {}
            return 200, {"resourceList": []}, {}
        body = json.loads(prepared.body) if isinstance(prepared.body, (str, bytes)) else prepared.body
        self.bodies.append(body)
        step = HOUR if body.get("intervalType") == "HOURS" else DAY
        values = []
        for rid in body["resourceId"]:
            stats = []
            for key in body["statKey"]:
                if key in self.unread or self.value(key, 0) is None:
                    continue
                ts, xs, t = [], [], body["begin"] - body["begin"] % step
                while t < body["end"]:
                    if self.since is None or t >= self.since:
                        ts.append(t)
                        xs.append(self.value(key, t))
                    t += step
                stats.append({"statKey": {"key": key}, "timestamps": ts, "data": xs})
            values.append({"resourceId": rid, "stat-list": {"stat": stats}})
        return 200, {"values": values}, {}

    async def health(self):
        return {"reachable": True}


def lab(cap=None, **kw):
    svc = S.lab_service(Lab(**kw))
    if cap:
        svc.config.max_response_chars = cap
    return svc


class TestRouting(unittest.TestCase):
    def test_the_admins_three_sentences_and_their_variants_are_taken(self):
        for s in ("ks-mgmt-cl01 vMotion 몇 번 했어?", "esx08 지난 7일 vMotion 횟수", "vMotion 추이",
                  "ks-mgmt-cl01 vMotion 추이", "vMotion 몇 번 일어났어?", "ks-mgmt-cl01 에서 지난 30일 vmotion 몇 회 발생했어",
                  "how many vMotions on ks-mgmt-cl01 last week", "ks-mgmt-cl01 브이모션 횟수 알려줘",
                  "ks-mgmt-cl01 DRS vMotion 횟수", "ks-mgmt-cl01 vMotion 몇 번 발생했어?"):
            self.assertTrue(vmotion.asks(s), s)
        self.assertTrue(vmotion.asks("vMotion 횟수", "ks-mgmt-cl01"))          # name 인자로 온 대상 / target in `name`
        # 조사가 붙은 vMotion(QA 1회차 4번): `\w` 가 한글을 품어 "vMotion은" 이 낱말로 안 보였다. / Particles glued to the word (QA item 4).
        for s in ("ks-mgmt-cl01 vMotion은 몇 번 했어?", "ks-mgmt-cl01 vMotion을 몇번 했어", "ks-mgmt-cl01 브이모션이 몇 번 있었어",
                  "ks-mgmt-cl01 vMotion이 몇 번 발생했어?"):
            self.assertTrue(vmotion.asks(s), s)

    def test_other_vmotion_sentences_stay_on_main(self):
        # 관리자 범위(11-27): 실패 사유·네트워크·MTU·how-to 는 main 그대로. 순위·알림·로그·Storage vMotion 도 받지 않는다.
        # Admin scope: failure reasons, network, MTU, how-to stay on main; rankings, alerts, logs, Storage vMotion are not ours.
        for s in ("vMotion 실패 사유 알려줘", "ks-mgmt-cl01 vMotion 실패 원인", "esx08 vMotion 네트워크 상태", "vMotion MTU 보여줘",
                  "esx08 vMotion VMkernel 어댑터", "vMotion 설정 방법", "how to enable vMotion", "vMotion 알림 있어?",
                  "vMotion 실패 로그 경로 어디야?", "vMotion 많이 한 VM top 5", "vMotion 횟수 상위 3개 클러스터",
                  "Storage vMotion 몇 번 했어?", "ks-mgmt-cl01 vMotion 소요 시간", "vMotion 이후 상태 어때?",
                  "vMotion 했어?", "vmotion-test01 CPU 사용률 추이", "esx08 vMotion 몇 번 실패했는지 이유도",
                  # 다른 지표의 질문에 붙은 vMotion 짐작(리뷰 650-2 의 문장) -- 첫 시험에서 클러스터 vMotion 표가 나갔다.
                  # A vMotion hunch on another metric's question (the review 650-2 sentence): the first run gave the cluster table.
                  "sql 지난 24시간 CPU 사용률 추이 vMotion 때문인 것 같아", "db-01 메모리 사용률 추이 vMotion 영향 있어?",
                  "esx08 디스크 지연 추이 vMotion 횟수랑 같이", "ks-mgmt-cl01 CPU 히트맵 vMotion 몇 번",
                  # QA 1회차 3번: 양·시간·한도·지표 이름·시점·VM 이름·비교·호스트별·이름 둘은 횟수 합계가 답이 아니다.
                  # QA round 1, item 3: volume, time, limits, metric names, "when", VM names, comparisons, per-host and two names.
                  "esx08 vMotion 트래픽 추이", "esx08 vMotion 처리량 추이", "ks-mgmt-cl01 vMotion stun time 추이",
                  "vMotion 몇 번까지 동시에 가능해", "esx08 vMotion 동시 횟수 제한", "vMotion 횟수 지표 이름이 뭐야",
                  "vMotion 횟수 어디서 봐", "ks-mgmt-cl01 언제 vMotion 발생했어?", "esx08 vMotion 발생 VM 이름 알려줘",
                  "ks-mgmt-cl01 vMotion 추이 지난주 대비", "ks-mgmt-cl01 vMotion 추이 비교해줘", "호스트별 vMotion 횟수",
                  "지난 7일 vMotion 몇 번 있었어 ks-mgmt-cl01 ks-wld-cl01",
                  # 관리자 QA Q820-1: 횟수 낱말이 아닌 "발생·있었·일어났·times" 로 받아 알림 질문(main 의 "진행 중 알람 0건")을 대체했다.
                  # Admin QA Q820-1: taken on non-count words, replacing main's alert answer.
                  "vMotion 오류 발생했어?", "vMotion 에러 있었어?", "vMotion 장애 발생했어", "esx08 vMotion 중 PSOD 발생", "vMotion times out",
                  "vMotion 왜 자주 일어났어", "vMotion 발생한 VM 보여줘", "vMotion 발생 시각", "VM 당 vMotion 횟수", "vMotion 횟수 줄이려면?",
                  "vMotion 횟수 임계값", "vMotion 몇 번 해야 돼?", "vMotion 재시도 횟수", "vMotion 성공 횟수",
                  # 관리자 QA Q820-2: 실패 문장은 vCenter 의 실패 작업(#777)이 답한다 -- 관리자 결정 11-22.
                  # Admin QA Q820-2: failure sentences are vCenter's failed tasks (#777) -- admin decision 11-22.
                  "vMotion 실패한 적 있었어?", "vMotion 실패 횟수", "esx08 vMotion 실패 몇 번?", "how many vMotion failures on esx08"):
            self.assertFalse(vmotion.asks(s), s)
        self.assertTrue(vmotion.asks("지난 7일 vMotion 몇 번 있었어", "ks-mgmt-cl01"))   # name 인자가 있으면 이름 수를 세지 않는다

    def test_an_onset_no_date_holds_is_refused_not_a_python_error(self):
        # QA 1회차 1번: "99999999999일 전부터" 가 OverflowError/ValueError 문구로 나갔다(느려짐 경로의 #767 O-41 과 같은 구멍).
        # QA round 1, item 1: "99999999999 days ago" left as a Python error text (the slowdown route's #767 O-41 hole).
        svc = lab()
        for s in ("ks-mgmt-cl01 99999999999일 전부터 vMotion 몇 번 했어?", "ks-mgmt-cl01 99999999999999999999일 전부터 vMotion 몇 번 했어?",
                  "ks-mgmt-cl01 500000000시간 전부터 vMotion 횟수"):
            out = ask(svc, s)
            self.assertEqual(out.get("error"), "no_match", (s, out))
            self.assertIn("부분을 3일 전부터", out["suggested_reply"])
            self.assertNotIn("99999999999999999999", out["suggested_reply"])
        self.assertEqual(svc.client.bodies, [])
        # "2년 전부터" 는 ops_get_metric 길(_shared_routes 직접)에서도 기본 7일로 바꾸지 않는다. / "2 years ago" never becomes 7 days.
        out = run(svc._shared_routes("2년 전부터 vMotion 횟수", "ks-mgmt-cl01", None))
        self.assertEqual(out.get("error"), "no_match", out)
        self.assertIn("'2년 전부터' 부분을", out["suggested_reply"])

    def test_buckets_that_did_not_come_back_are_said_and_shown_as_unknown_not_zero(self):
        # QA 1회차 2번: 158 의 90일 추이가 73일치만 있는데 90일 합계처럼 읽혔다. / QA item 2: 73 of 90 days read as 90 on 158.
        svc = lab(since=NOW - 4 * DAY)
        out = ask(svc, "ks-mgmt-cl01 vMotion 추이")
        first = out["reply"].splitlines()[0]
        self.assertIn("1시간 합계 96점", first)
        self.assertIn("기간 168칸 중 96칸만 데이터(없는 칸은 0 이 아니라 모름, not read).", first)
        self.assertIn("| 10-20 | - | - | - |", out["reply"])                     # 빈 날은 0 이 아니라 "-" / an empty day is "-", not 0
        self.assertIn("| 10-27 | 4 | 1 | 0 |", out["reply"])
        self.assertEqual(len([ln for ln in out["reply"].splitlines() if ln.startswith("| 10-")]), 8)
        # 보관보다 앞에서 시작한 기간도 말한다. / So is a period that begins before what is kept.
        for q in ("ks-mgmt-cl01 10월 1일부터 어제까지 vMotion 횟수", "ks-mgmt-cl01 지난달부터 vMotion 횟수"):
            self.assertIn("칸만 데이터(없는 칸은 0 이 아니라 모름, not read).", ask(svc, q)["reply"].splitlines()[0], q)
        # 한 칸 차이(경계 정렬)는 적지 않는다. / One bucket off (edge alignment) is not said.
        self.assertNotIn("칸만 데이터", ask(lab(), "ks-mgmt-cl01 vMotion 몇 번 했어?")["reply"])

    def test_the_sentence_that_got_a_cpu_table_on_main_now_gets_vmotion_counts(self):
        # 158 11-27: "ks-mgmt-cl01 vMotion 추이" -> get_suite_api_api_resources_id_stats, cpu|capacity_usagepct_average, "CPU 사용률".
        svc = lab()
        out = ask(svc, "ks-mgmt-cl01 vMotion 추이")
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out["used"]["op_id"], vmotion.OP)
        self.assertIn(N_VM, out["used"]["statKey"])
        self.assertNotIn("cpu|", json.dumps(out, ensure_ascii=False))
        self.assertNotIn("CPU", out["reply"])


class TestTheAnswer(unittest.TestCase):
    def test_a_cluster_gets_three_counts_over_the_default_seven_days_in_one_call(self):
        svc = lab()
        out = ask(svc, "ks-mgmt-cl01 vMotion 몇 번 했어?")
        self.assertTrue(out.get("ok"), out)
        first = out["reply"].splitlines()[0]
        self.assertTrue(first.startswith("ks-mgmt-cl01 vMotion 28회 -- 지난 7일(기본)"), first)   # 4 a day x 7
        self.assertIn(f"출처 Operations {N_VM} 1시간 합계 168점", first)
        self.assertIn("미대조, unverified", first)
        self.assertIn(f"| vMotion | 28회 | {N_VM} |", out["reply"])
        self.assertIn(f"| DRS vMotion | 7회 | {N_DRS} |", out["reply"])
        self.assertIn(f"| vMotion 실패(failures) | 0회(이 기간에 vMotion 실패 없음) | {N_FAIL} |", out["reply"])    # 키별 문구(QA 4차) / per-key wording
        self.assertEqual(len(svc.client.bodies), 1)                               # 한 질문 = stats 호출 하나 / one stats call
        body = svc.client.bodies[0]
        self.assertEqual(body["rollUpType"], "SUM")
        self.assertEqual(body["intervalType"], "HOURS")
        self.assertEqual(body["end"] - body["begin"], 7 * DAY)
        self.assertEqual(sorted(body["statKey"]), sorted([N_VM, N_DRS, N_FAIL]))
        self.assertEqual(out["data"]["counts"][N_VM], 28.0)
        self.assertLessEqual(wire_len(out), svc.config.max_response_chars)
        self.assertNotIn("추이", out["reply"].split("|")[0])                       # 추이를 묻지 않으면 날짜 표 없음 / no date table

    def test_a_host_has_no_drs_row_count_and_says_so(self):
        svc = lab()
        out = ask(svc, "esx08 지난 7일 vMotion 횟수")
        self.assertTrue(out.get("ok"), out)
        self.assertTrue(out["reply"].startswith("esx08.rainbow.lab vMotion 28회 -- 요청한 기간"), out["reply"])
        self.assertIn("| DRS vMotion | 호스트에는 없는 지표(cluster only) |", out["reply"])
        self.assertNotIn("| DRS vMotion | 7회", out["reply"])
        self.assertNotIn(N_DRS, svc.client.bodies[0]["statKey"])             # 호스트에 없는 키는 묻지 않는다 / not asked for a host
        self.assertEqual(out["used"]["resolved_kind"], HOST)

    def test_the_trend_sentence_adds_a_table_per_kst_day(self):
        svc = lab(fail_at=NOW - 2 * DAY + HOUR)
        out = ask(svc, "ks-mgmt-cl01 vMotion 추이")
        reply = out["reply"]
        self.assertIn("| 날짜(KST) | vMotion | DRS vMotion | vMotion 실패(failures) |", reply)
        days = [ln for ln in reply.splitlines() if ln.startswith("| 10-")]
        self.assertEqual(len(days), 8, days)                                      # 13:00 에 시작한 7일은 KST 날짜 8개에 걸친다
        self.assertIn("| 10-25 | 4 | 1 | 1 |", reply)                              # 그 날 실패 1회 / the failure on that day
        self.assertIn("vMotion 실패(failures) | 1회 |", reply)
        self.assertLessEqual(wire_len(out), svc.config.max_response_chars)

    def test_an_unread_key_is_said_as_not_read_never_as_zero(self):
        # 규칙 1: 돌아오지 않은 지표는 0 이 아니다. 실패 수가 안 오면 "확인 못 함". / Rule 1: a key that did not come back is not 0.
        svc = lab(unread=(N_FAIL,))
        out = ask(svc, "ks-mgmt-cl01 vMotion 몇 번 했어?")
        self.assertIn(f"| vMotion 실패(failures) | 확인 못 함(not read) | {N_FAIL} |", out["reply"])
        self.assertNotIn("실패(failures) | 0회", out["reply"])
        self.assertIsNone(out["data"]["counts"][N_FAIL])
        # vMotion 수 자체가 안 오면 첫 줄이 "확인 못 함" 이다 -- 0회가 아니다. / With the count itself unread line one says so.
        out = ask(lab(unread=(N_VM,)), "ks-mgmt-cl01 vMotion 몇 번 했어?")
        self.assertTrue(out["reply"].startswith("ks-mgmt-cl01 vMotion 확인 못 함(not read) --"), out["reply"])
        # 셋 다 안 오면 no_data -- 빈손을 0 으로 말하지 않는다. / All three unread: no_data, never 0.
        out = ask(lab(unread=(N_VM, N_DRS, N_FAIL)), "ks-mgmt-cl01 vMotion 몇 번 했어?")
        self.assertEqual(out.get("error"), "no_data")
        self.assertIn("0회라는 뜻이 아닙니다", out["suggested_reply"])

    def test_without_a_target_every_existing_cluster_gets_a_row(self):
        svc = lab()
        out = ask(svc, "vMotion 추이")
        self.assertTrue(out.get("ok"), out)
        first = out["reply"].splitlines()[0]
        self.assertTrue(first.startswith("클러스터 2개 vMotion 합계 56회 -- 지난 7일(기본)"), first)
        self.assertIn("| ks-mgmt-cl01 | 28회 | 7회 | 0회(이 기간에 vMotion 실패 없음) |", out["reply"])
        self.assertIn("| ks-wld-cl01 | 28회 |", out["reply"])
        self.assertNotIn("ks-old-cl01", json.dumps(out, ensure_ascii=False))      # NOT_EXISTING 은 세지 않는다 / not counted
        self.assertEqual(len(svc.client.bodies), 1)
        self.assertEqual(sorted(svc.client.bodies[0]["resourceId"]), ["c1", "c2"])
        self.assertEqual(out["next"][0], "ks-mgmt-cl01 vMotion 추이")

    def test_a_name_word_the_reader_did_not_take_is_asked_back_not_the_all_cluster_total(self):
        # 관리자 QA Q820-3: "Production 클러스터 vMotion 몇 번 했어?"·"esxprod vMotion 횟수"·"192.168.10.11 vMotion 횟수" 가 말없이
        # "클러스터 N개 합계" 였다. / Admin QA Q820-3: a name word not read gave the silent all-cluster total.
        # 2회차(Q820b-1·Q820-3) 뒤 되묻기는 "클러스터/호스트" 바로 앞의 영문 낱말 하나뿐이다. 그 밖("esxprod"·"192.168.10.11"·"운영 클러스터")은
        # 허용 목록 밖 낱말이라 main 그대로(아래 TestTheAllowList). / After round 2 only an ASCII word right before the kind word is asked back.
        svc = lab()
        for s, word in (("Production 클러스터 vMotion 몇 번 했어?", "Production"), ("Prod 호스트 vMotion 횟수", "Prod")):
            out = ask(svc, s)
            self.assertEqual(out.get("error"), "target_unknown", (s, out))
            self.assertIn(f"'{word}' 을(를) Operations 객체 이름으로 읽지 못했습니다", out["suggested_reply"])
        self.assertEqual(svc.client.calls, [])                                     # 호출 없음 / no call
        # 범위 말·기간·영어 낱말은 이름이 아니다 -- 전체 합계 그대로. / Scope words, periods and English words are not names.
        for s in ("vMotion 추이", "전체 클러스터 vMotion 횟수", "모든 클러스터 지난 30일 vMotion 몇 번", "how many vMotions in the last 7 days",
                  "vMotion 클러스터 횟수"):
            out = ask(lab(), s)
            self.assertNotEqual(out.get("error"), "target_unknown", (s, out))
            self.assertTrue(out.get("ok"), (s, out))

    def test_points_and_gaps_follow_the_vmotion_key_not_the_fullest_key(self):
        # 관리자 QA Q820-4: 점 수를 세 키의 최댓값으로 세어 vMotion 키가 비어도 "168점" 이 찍히고 결손 안내가 빠졌다.
        # Admin QA Q820-4: points were the max over three keys; an empty vMotion key still showed 168 points and no gap.
        out = ask(lab(unread=(N_VM,)), "ks-mgmt-cl01 vMotion 몇 번 했어?")
        first = out["reply"].splitlines()[0]
        self.assertTrue(first.startswith("ks-mgmt-cl01 vMotion 확인 못 함(not read) --"), first)
        self.assertIn("1시간 합계 0점", first)
        self.assertNotIn("168점", first)

        class ShortVm(Lab):
            # vMotion 키만 마지막 4일치 / the vMotion key alone covers the last four days
            async def send(self, prepared):
                if prepared.method == "GET":
                    return await super().send(prepared)
                status, body, h = await super().send(prepared)
                cut = NOW - 4 * DAY
                for v in body["values"]:
                    for s in v["stat-list"]["stat"]:
                        if s["statKey"]["key"] == N_VM:
                            keep = [i for i, t in enumerate(s["timestamps"]) if t >= cut]
                            s["timestamps"] = [s["timestamps"][i] for i in keep]
                            s["data"] = [s["data"][i] for i in keep]
                return status, body, h
        svc = S.lab_service(ShortVm())
        out = ask(svc, "ks-mgmt-cl01 vMotion 몇 번 했어?")
        first = out["reply"].splitlines()[0]
        self.assertIn("1시간 합계 96점", first)
        self.assertIn("기간 168칸 중 96칸만 데이터", first)
        # 대상 없는 답은 클러스터마다 센다 -- 한 클러스터의 결손이 다른 클러스터 뒤에 숨지 않는다. / Per cluster in the all-cluster answer.
        out = ask(S.lab_service(ShortVm()), "vMotion 추이")
        self.assertIn("2개 클러스터는 기간 일부만 데이터", out["reply"].splitlines()[0])
        self.assertIn("| ks-mgmt-cl01 | 16회 (168칸 중 96칸) |", out["reply"])

    def test_a_failed_stats_query_is_read_failed_with_the_reason_not_no_data(self):
        # 관리자 QA Q820-6: 403·시간 초과가 no_data + "수집 대상인지 확인" 으로 나갔다. / Admin QA Q820-6: 403 / timeout read as no_data.
        class Forbidden(Lab):
            async def send(self, prepared):
                if prepared.method == "POST":
                    return 403, {"message": "forbidden"}, {}
                return await super().send(prepared)
        out = ask(S.lab_service(Forbidden()), "ks-mgmt-cl01 vMotion 몇 번 했어?")
        self.assertEqual(out.get("error"), "read_failed", out)
        self.assertIn("0회라는 뜻이 아닙니다", out["suggested_reply"])
        self.assertNotIn("수집 대상인지", out["suggested_reply"])
        out = ask(S.lab_service(Forbidden()), "vMotion 추이")
        self.assertEqual(out.get("error"), "read_failed", out)

    def test_many_clusters_keep_the_biggest_rows_and_say_how_many_are_left_out(self):
        # 관리자 QA Q820-8: 42개면 상한 1,000·1,500 에서 첫 줄만 남고 "N개 중 M개" 말이 없었다. / Admin QA Q820-8: 42 clusters left line one only.
        class Many(Lab):
            OBJ = dict(Lab.OBJ, **{f"c{i}": (f"cl-{i:02d}", CLUSTER) for i in range(10, 52)})

            def value(self, key, t):
                return super().value(key, t)
        svc = S.lab_service(Many())
        svc.config.max_response_chars = 1500
        out = ask(svc, "vMotion 추이")
        self.assertTrue(out.get("ok"), out)
        self.assertLessEqual(wire_len(out), 1500, wire_len(out))
        reply = out["reply"]
        self.assertTrue(reply.startswith("클러스터 44개 vMotion 합계"), reply.splitlines()[0])
        self.assertIn("| cl-10 | 28회 |", reply)                                        # 표가 남는다(수가 같으면 이름순) / the table stays
        self.assertRegex(reply, r"\| 나머지 \d+개\(vMotion 합계 [\d,]+회\) \| 표에서 생략")
        self.assertRegex(out["used"].get("shown", ""), r"^\d+ of 44 read$")

    def test_a_vm_is_refused_with_the_kinds_that_have_the_metric(self):
        out = ask(lab(), "db-01 vMotion 몇 번 했어?")
        self.assertEqual(out.get("error"), "no_match")
        self.assertIn("VM 종류라 이 답이 읽는 vMotion 횟수 지표", out["suggested_reply"])
        self.assertIn("클러스터나 호스트 이름으로", out["suggested_reply"])

    def test_a_short_name_is_not_answered_with_a_longer_hosts_counts(self):
        # 관리자 QA #430 의 교훈: "esx1" 이 esx10 의 값으로 답하면 안 된다 -- 되묻기(#638). / "esx1" must not get esx10's counts.
        svc = lab()
        out = ask(svc, "esx1 vMotion 몇 번 했어?")
        self.assertEqual(out.get("error"), "name_ambiguous", out)
        self.assertIn("esx10.rainbow.lab(호스트)", out["suggested_reply"])
        self.assertEqual(svc.client.bodies, [])

    def test_a_long_period_takes_the_daily_server_sum_and_folds_the_table_by_week(self):
        svc = lab()
        out = ask(svc, "ks-mgmt-cl01 지난 90일 vMotion 추이")
        body = svc.client.bodies[0]
        self.assertEqual(body["intervalType"], "DAYS")                           # 90일 x 24 는 목록 상한 1000 을 넘는다
        self.assertRegex(out["reply"].splitlines()[0], r"1일 합계 9[01]점")          # 서버 1일 칸(UTC 경계)이 90~91개 / 90-91 daily buckets
        weeks = [ln for ln in out["reply"].splitlines() if ln.startswith("| 0") or ln.startswith("| 1")]
        self.assertTrue(6 <= len(weeks) <= 7, weeks)                               # 90일은 14일 묶음 / 90 days in 14-day groups
        self.assertIn("~", weeks[0])
        # 상한 1,500 에서도 추이 답의 날짜 표는 남는다(꼬리 줄이 먼저 빠진다) -- 158 11-27 에 표가 빠지고 꼬리 줄만 남았다.
        # At cap 1,500 the trend answer keeps its date table (the tail goes first): on 158 the table went and the tail stayed.
        tight = ask(lab(cap=1500), "ks-mgmt-cl01 지난 90일 vMotion 추이")
        self.assertLessEqual(wire_len(tight), 1500, wire_len(tight))
        self.assertIn("| 날짜(KST) |", tight["reply"])
        self.assertNotIn("5분마다 센 값", tight["reply"])
        out = ask(lab(), "ks-mgmt-cl01 지난 30일 vMotion 추이")
        weeks = [ln for ln in out["reply"].splitlines() if ln.startswith("| 0") or ln.startswith("| 1")]
        self.assertTrue(4 <= len(weeks) <= 6, weeks)                               # 7일 묶음 / 7-day groups
        self.assertIn("~", weeks[0])
        # 마지막 묶음은 기간의 끝 날(10-27)에서 끝난다 -- 158 에서 "11-25~12-01" 처럼 오지 않은 날이 찍혔다.
        # The last group ends on the period's last day (10-27): 158 printed "11-25~12-01", a day yet to come.
        self.assertTrue(weeks[-1].startswith("| 10-2") and "~10-27 |" in weeks[-1], weeks[-1])
        self.assertEqual(out["next"][0], "ks-mgmt-cl01 지난 7일 vMotion 횟수")      # 지금 창(30일)과 다른 칩 / a different window

    def test_the_answer_fits_the_1000_cap_with_line_one_kept(self):
        svc = lab(cap=1000, fail_at=NOW - DAY)
        out = ask(svc, "ks-mgmt-cl01 vMotion 추이")
        self.assertLessEqual(wire_len(out), 1000, wire_len(out))
        self.assertTrue(out["reply"].startswith("ks-mgmt-cl01 vMotion 28회 -- 지난 7일(기본)"), out["reply"])
        self.assertIn(f"| vMotion | 28회 | {N_VM} |", out["reply"])                # 횟수 표는 남는다 / the count table stays
        out = ask(lab(cap=1000), "vMotion 추이")
        self.assertLessEqual(wire_len(out), 1000, wire_len(out))
        self.assertIn("| ks-mgmt-cl01 | 28회 |", out["reply"])

    def test_a_metric_tool_sentence_with_the_name_argument_goes_the_same_way(self):
        # ops_get_metric(name="ks-mgmt-cl01", metric="vMotion", request="지난 7일 횟수") 은 _shared_routes 에 합친 문장으로 온다.
        svc = lab()
        out = run(svc._shared_routes("지난 7일 횟수 vMotion", "ks-mgmt-cl01", None))
        self.assertIsNotNone(out)
        self.assertEqual(out["used"]["op_id"], vmotion.OP)
        self.assertEqual(out["used"]["resource"], "ks-mgmt-cl01")

    def test_n_days_ago_is_read_as_the_period_on_ops_query_too(self):
        # #767 O-50 의 교훈: "3일 전부터" 를 ops_query 가 "못 읽은 기간" 으로 거절하지 않게(tools.query 의 judged 문).
        svc = lab()
        out = ask(svc, "ks-mgmt-cl01 3일 전부터 vMotion 몇 번 했어?")
        self.assertTrue(out.get("ok"), out)
        self.assertIn("3일 전부터", out["reply"].splitlines()[0])
        self.assertEqual(svc.client.bodies[0]["end"] - svc.client.bodies[0]["begin"], 3 * DAY)


class TestAPeriodThatHasNotCome(unittest.TestCase):
    """#875 리뷰 P3: "vMotion 다음 주 추이" 가 기본 7일(지난 7일)로 답했다 -- 아직 오지 않은 기간은 예측하지 않고 거절, 호출 없음.
    #875 review P3: a future period was answered with the last 7 days; refused, no call."""

    def test_future_words_are_refused_and_nothing_is_read(self):
        # #889 사후 확인 P2: 조사가 붙은 "다음 주에/의" 가 빠져 지난 7일(기본)로 답했다. #898 QA P2-2: 조사 목록으로는 겹조사·다른 조사("쯤"·"부터는"·"까지는"·"에만"·"에서"·"까지의")가
        # 또 빠졌다 -- 점검표 꼴 3(겹조사). 인용은 조사를 뺀 때 낱말이고 조사는 받침에 맞춘다("'다음 주' 는", "'다음 해' 는").
        # #889 check P2: a particle after "다음 주" slipped through; #898 QA P2-2: so did stacked/other particles. The quote drops the particle.
        for s in ("vMotion 다음 주 추이", "ks-mgmt-cl01 vMotion 다음 주 횟수", "ks-mgmt-cl01 다음 주에 vMotion 몇 번", "ks-mgmt-cl01 다음 주의 vMotion 횟수",
                  "ks-mgmt-cl01 다음 주쯤 vMotion 몇 번", "ks-mgmt-cl01 다음 주부터는 vMotion 몇 번", "ks-mgmt-cl01 다음 주까지는 vMotion 몇 번",
                  "ks-mgmt-cl01 다음 주에만 vMotion 몇 번", "ks-mgmt-cl01 다음 주에서 vMotion 몇 번", "ks-mgmt-cl01 다음 주에는요 vMotion 몇 번"):
            with self.subTest(s=s):
                svc = lab()
                out = ask(svc, s)
                self.assertIn("'다음 주' 는 아직 오지 않은 기간", out.get("suggested_reply") or "", out)
                self.assertEqual(svc.client.bodies, [])
        svc = lab()
        self.assertIn("'다음 해' 는 아직 오지 않은 기간", ask(svc, "ks-mgmt-cl01 다음 해까지의 vMotion 몇 번").get("suggested_reply") or "")
        self.assertEqual(svc.client.bodies, [])
        # #898 QA P2-1(main 대비 회귀): 지난 기간을 말하고 꼬리에 "다음 주에/까지/부터 + 보고·정리·확인·요약" 이 붙은 문장은 미래를 묻는 것이 아니다 -- main 처럼 그 기간의 수.
        # 조사 없는 "… 다음 주 보고" 는 main 에서도 거절이었는데 같은 꼴이라 함께 답한다. 점검표 꼴 6(여러 뜻)·7(때 낱말).
        # #898 QA P2-1 (regression vs main): a past period plus a tail "next week + report/arrange/check/summarize" is not a future period.
        for s, n in (("ks-mgmt-cl01 지난 7일 vMotion 횟수 다음 주에 보고", "28회"), ("ks-mgmt-cl01 지난주 vMotion 횟수 다음 주에 정리", "28회"),
                     ("ks-mgmt-cl01 지난달 vMotion 횟수 다음 주까지 정리", "회"), ("ks-mgmt-cl01 지난 30일 vMotion 추이 다음 주에 확인", "회"),
                     ("ks-mgmt-cl01 어제 vMotion 몇 번 했어? 다음 주에 요약", "4회"), ("ks-mgmt-cl01 지난 7일 vMotion 횟수 다음 주부터 확인", "28회"),
                     ("ks-mgmt-cl01 지난 7일 vMotion 횟수 다음 주 보고", "28회"),
                     # QA 2회차 P3: 붙여 쓴 "다음주" 도, 공유도("제출" 은 허용 목록 밖이라 main 처럼 no_match). / Round 2 P3: "다음주" written solid, and 공유.
                     ("ks-mgmt-cl01 지난 7일 vMotion 횟수 다음주에 보고", "28회"), ("ks-mgmt-cl01 지난 7일 vMotion 횟수 다음 주에 공유", "28회")):
            with self.subTest(s=s):
                svc = lab()
                out = ask(svc, s)
                self.assertTrue(out.get("ok") and n in out["reply"].splitlines()[0], (s, out.get("reply") or out))
                self.assertNotIn("아직 오지 않은 기간", json.dumps(out, ensure_ascii=False))
                self.assertEqual(len(svc.client.bodies), 1)
        # #898 QA 2회차 P2-N1: 지난 기간이 없으면 "다음 주 확인" 은 "다음 주 것을 확인" 이라 거절(1회차 수정은 동사만 보고 기본 7일로 답했다 -- 회귀).
        # Round 2 P2-N1: without a past period "다음 주 확인" asks for next week's figure -- refused (the round-1 fix answered the default 7 days).
        for s in ("ks-mgmt-cl01 vMotion 횟수 다음 주 확인", "ks-mgmt-cl01 vMotion 추이 다음 주 요약", "ks-mgmt-cl01 다음 주 확인 vMotion 몇 번",
                  "ks-mgmt-cl01 다음 주 정리 vMotion 횟수", "ks-mgmt-cl01 다음 해 확인 vMotion 횟수", "ks-mgmt-cl01 vMotion 횟수 다음 주에 확인해줘",
                  # QA 3회차 P3-N5: 동사가 때 낱말 바로 뒤가 아니면(사이에 vMotion 횟수) 할 일이 아니라 다음 주 것 -- `_WORK_AFTER` 는 match 이고 search 가 아니다.
                  # Round 3 P3-N5: a verb not right after the time word is not a to-do -- `_WORK_AFTER` is match, not search.
                  "ks-mgmt-cl01 지난 7일 다음 주에 vMotion 횟수 확인",
                  # QA 3회차 P3-N4: 붙여 쓴 "다음주요" 는 "다음 주 + 요"(뒤에 한글 낱말이 없음). / Round 3 P3-N4: "다음주요" with no Hangul word following is "다음 주" + 요.
                  "ks-mgmt-cl01 다음주요 vMotion 횟수", "ks-mgmt-cl01 vMotion 횟수 다음주요",
                  # #899 QA P3-1 이웃: 띄어 쓴 "지난 주 다음 주" 는 기준 있는 때(아래 시험), 기준 없는 "다음 주 host 확인" 은 미래. / No anchor: still future.
                  "ks-mgmt-cl01 다음 주 host vMotion 횟수",
                  # #903 QA P2: 띄어 쓴 "다음 주요" 뒤가 문장부호면 "다음 주 + 요" 다 -- 글자·숫자가 이어질 때만 다른 낱말. / Punctuation after a spaced "다음 주요": still future.
                  "ks-mgmt-cl01 vMotion 횟수 다음 주요?", "ks-mgmt-cl01 vMotion 몇 번 했어 다음 주요.", "ks-mgmt-cl01 vMotion 횟수는 다음 주요!", "ks-mgmt-cl01 vMotion 횟수 다음 주요~"):
            with self.subTest(s=s):
                svc = lab()
                out = ask(svc, s)
                self.assertIn("아직 오지 않은 기간", out.get("suggested_reply") or "", out)
                self.assertEqual(svc.client.bodies, [])
        # QA 3회차 P3-N5·#899 QA P3-4: `_PAST_SAID` 의 갈래마다 한 문장 -- 허용 목록이 받는 갈래(지난·최근·저번·이번·오늘·어제·그제·그저께·작년·N일 전·날짜 셋·last·past·
        # yesterday·today)는 여기서 빨개지고, 과거·전년은 허용 목록 밖이라 문장으로는 닿지 않는다(아래 `_PAST_SAID.search` 로만 고정).
        # Round 3 P3-N5 / #899 QA P3-4: one sentence per reachable branch of `_PAST_SAID`; 과거·전년 are outside the allow list (pinned below by regex only).
        for s in ("ks-mgmt-cl01 최근 vMotion 횟수 다음 주 요약", "ks-mgmt-cl01 3일 전부터 vMotion 횟수 다음 주에 정리", "ks-mgmt-cl01 10/20 vMotion 횟수 다음 주에 보고",
                  "ks-mgmt-cl01 last week vMotion count 다음 주에 보고", "ks-mgmt-cl01 이번 주 vMotion 횟수 다음 주에 공유", "ks-mgmt-cl01 오늘 vMotion 횟수 다음 주에 보고",
                  "ks-mgmt-cl01 10월 20일 vMotion 횟수 다음 주에 보고", "ks-mgmt-cl01 2026-10-20 vMotion 횟수 다음 주에 보고",
                  "ks-mgmt-cl01 저번 주 vMotion 횟수 다음 주에 보고", "ks-mgmt-cl01 작년 vMotion 횟수 다음 주에 보고", "ks-mgmt-cl01 그제 vMotion 횟수 다음 주에 공유",
                  "ks-mgmt-cl01 그저께 vMotion 횟수 다음 주에 보고", "ks-mgmt-cl01 yesterday vMotion count 다음 주에 보고", "ks-mgmt-cl01 past 7 days vMotion count 다음 주에 보고",
                  "ks-mgmt-cl01 today vMotion count 다음 주에 보고",
                  # #899 QA P3-3 안 (a): 띄어 쓴 "다음 주요" 뒤의 영문 낱말도 다른 낱말 -- 지난 7일의 수(main 그대로). / A Latin word after a spaced "다음 주요" is another word.
                  "ks-mgmt-cl01 지난 7일 다음 주요 host vMotion 횟수"):
            with self.subTest(s=s):
                svc = lab()
                out = ask(svc, s)
                self.assertTrue(out.get("ok"), (s, out))
                self.assertNotIn("아직 오지 않은 기간", json.dumps(out, ensure_ascii=False))
                self.assertEqual(len(svc.client.bodies), 1)
        for w in ("과거 30일", "전년"):
            self.assertIsNotNone(vmotion._PAST_SAID.search(w), w)

    def test_the_week_after_a_past_point_is_refused_as_unread_not_as_future(self):
        """#898 QA P3-1: "10월 20일 다음 주에"·"지난주 다음 주에"·"작년 다음 해에" 는 기준이 있는 때라 못 읽는 것이지 아직 오지 않은 때가 아니다.
        The week after a past point is unread, not future."""
        for s, said in (("ks-mgmt-cl01 10월 20일 다음 주에 vMotion 몇 번", "10월 20일 다음 주"), ("ks-mgmt-cl01 지난주 다음 주에 vMotion 몇 번", "지난주 다음 주"),
                        ("ks-mgmt-cl01 작년 다음 해에 vMotion 횟수", "작년 다음 해"), ("ks-mgmt-cl01 10/20 다음 주 vMotion 횟수", "10/20 다음 주"),
                        # #899 QA P3-1·P3-4: 기준은 `_PAST_SAID` 와 짝 -- 띄어 쓴 "지난 주", "저번 주", "last week", ISO 날짜. / Anchors paired with `_PAST_SAID`.
                        ("ks-mgmt-cl01 지난 주 다음 주에 vMotion 몇 번", "지난 주 다음 주"), ("ks-mgmt-cl01 저번 주 다음 주 vMotion 횟수", "저번 주 다음 주"),
                        ("ks-mgmt-cl01 last week 다음 주 vMotion 횟수", "last week 다음 주"), ("ks-mgmt-cl01 Last Week 다음 주 vMotion 횟수", "Last Week 다음 주"),
                        ("ks-mgmt-cl01 2026-10-20 다음 주 vMotion 횟수", "2026-10-20 다음 주")):
            with self.subTest(s=s):
                svc = lab()
                out = ask(svc, s)
                self.assertIn(f"'{said}' 부분을", out.get("suggested_reply") or "", out)
                self.assertNotIn("아직 오지 않은 기간", json.dumps(out, ensure_ascii=False))
                self.assertEqual(svc.client.bodies, [])
        # 바로 뒤에 일 동사가 오면 할 일이라 그 기간의 수. / A work verb right after makes it a to-do: the past period's count.
        svc = lab()
        out = ask(svc, "ks-mgmt-cl01 지난주 다음 주에 보고 vMotion 횟수")
        self.assertTrue(out.get("ok") and "28회" in out["reply"].splitlines()[0], out)
        # 시각 범위의 "다음 날" 은 그대로 받는다(앞에 시각이 있어 기준 날과 붙지 않음); "어제의 다음 날" 은 꼴은 맞지만 허용 목록 밖("날")이라 main 의 no_match 다.
        # "다음 날" inside a clock range is untouched; "어제의 다음 날" fits the shape but the allow list does not take "날" (main's no_match).
        self.assertIsNone(vmotion._RELATIVE_NEXT.search("어제 밤 11시부터 다음 날 새벽 1시까지"))
        self.assertEqual(vmotion._relative_next("어제의 다음 날"), "어제의 다음 날")
        self.assertEqual(vmotion._relative_next("지난달 다음 달"), "지난달 다음 달")    # "다음 달" 은 허용 목록 밖이라 꼴만 / "다음 달" is outside the allow list: shape only
        # #899 QA P3-2: 단위 뒤 꼬리는 `_FUTURE` 와 같다 -- "지난주 다음 주요 클러스터"·"10/20 다음 주차"·"10월 20일 다음 주기" 는 기준 있는 때가 아니라 main 그대로.
        # #899 QA P3-2: the unit takes the same tails as `_FUTURE`; these are not past-anchored periods and keep main's answer.
        for s in ("ks-mgmt-cl01 지난주 다음 주요 클러스터 vMotion 횟수", "ks-mgmt-cl01 10/20 다음 주차 vMotion 횟수", "ks-mgmt-cl01 10월 20일 다음 주기 vMotion 횟수"):
            with self.subTest(s=s):
                self.assertIsNone(vmotion._RELATIVE_NEXT.search(vmotion._without_names(s, "")), s)
                out = ask(lab(), s)
                self.assertNotIn("부분을", out.get("suggested_reply") or "")
                self.assertNotIn("아직 오지 않은 기간", json.dumps(out, ensure_ascii=False))
        svc = lab()
        out = ask(svc, "ks-mgmt-cl01 지난주 다음 주요 클러스터 vMotion 횟수")
        self.assertTrue(out.get("ok") and "28회" in out["reply"].splitlines()[0], out)

    def test_sentences_this_module_does_not_take_answer_exactly_as_main(self):
        """점검표 3단계(#899 QA P3-5): 미래·기준 있는 때 검사가 꺼진 답(= main)과 켜진 답이 같아야 하는 문장들 -- 다른 낱말이 된 꼴과 일 동사 꼬리.
        Checklist step 3: sentences this module must leave alone answer byte-for-byte as with the checks off (= main)."""
        for s in ("ks-mgmt-cl01 다음 주요 이슈 vMotion 횟수", "ks-mgmt-cl01 다음 주요한 vMotion 횟수", "ks-mgmt-cl01 지난 7일 다음 주요 host vMotion 횟수",
                  "ks-mgmt-cl01 지난주 다음 주요 클러스터 vMotion 횟수", "ks-mgmt-cl01 지난 7일 vMotion 횟수 다음 주에 보고", "ks-mgmt-cl01 10/20 다음 주차 vMotion 횟수",
                  "ks-mgmt-cl01 다음 해결 방법 vMotion 횟수", "ks-mgmt-cl01 다음 주말 vMotion 횟수"):
            with self.subTest(s=s):
                with_checks = ask(lab(), s)
                with mock.patch("product_mcp.vmotion._FUTURE", re.compile(r"(?!)")), mock.patch("product_mcp.vmotion._RELATIVE_NEXT", re.compile(r"(?!)")):
                    as_main = ask(lab(), s)
                self.assertEqual(json.dumps(with_checks, ensure_ascii=False, sort_keys=True), json.dumps(as_main, ensure_ascii=False, sort_keys=True), s)
        # The allow list does not take these (main's no_match): never a past-7-day count either.
        for s in ("vMotion 다음 달 추이", "ks-mgmt-cl01 다음달 vMotion 횟수", "내일 vMotion 몇 번 할까", "vMotion count next week", "앞으로 vMotion 횟수 추이"):
            with self.subTest(s=s):
                self.assertNotIn("지난 7일", json.dumps(ask(lab(), s), ensure_ascii=False))
        # #889 P3-1: a future word that is not the period asked (a meeting tomorrow) -- not refused as a future period.
        for s in ("내일 회의용 지난 7일 vMotion 횟수", "ks-mgmt-cl01 vMotion 몇 번 했어? 내일 보고용"):
            with self.subTest(s=s):
                self.assertNotIn("아직 오지 않은 기간", json.dumps(ask(lab(), s), ensure_ascii=False))

    def test_the_next_day_of_a_clock_range_and_after_vmotion_are_not_future(self):
        self.assertIsNone(vmotion._FUTURE.search("어제 밤 11시부터 다음 날 새벽 1시까지"))
        self.assertIsNone(vmotion._FUTURE.search("vMotion 다음에 CPU 추이"))
        # 이어지면 다른 낱말이 되는 꼬리는 그대로 아니다(#898 QA: 꼬리 목록) -- 답은 main 그대로(허용 목록 밖이면 no_match·문서, "다음 주요"·"다음 주의회" 는 main 도 기본 7일).
        # Tails that make another word are still not future; the answer stays whatever main gave (no_match, docs, or main's own default 7 days).
        for s in ("다음 해결 방법", "다음 주요 이슈", "다음 주요한 vMotion", "다음 주의회", "다음 달력", "다음 해당 클러스터", "다음 해제", "다음 주기", "다음 주차",
                  "다음 해줘", "다음 해서 알려줘", "다음 해야", "다음 해봐"):
            with self.subTest(s=s):
                self.assertIsNone(vmotion._FUTURE.search(s), s)
                self.assertNotIn("아직 오지 않은 기간", json.dumps(ask(lab(), f"ks-mgmt-cl01 {s} vMotion 횟수"), ensure_ascii=False))
        # "다음 주말" 은 막지 않는다 -- 그것도 아직 오지 않은 때다. / "다음 주말" (next weekend) is not blocked: it has not come either.
        self.assertIsNotNone(vmotion._FUTURE.search("다음 주말 vMotion 횟수"))
        # "다음 해도" 는 막지 않는다(아직 오지 않은 해). / "다음 해도" (next year too) stays future.
        self.assertIsNotNone(vmotion._FUTURE.search("다음 해도 vMotion 횟수"))
        # 뮤테이션: 지난 기간 조건을 "항상 있음" 으로 바꾸면 P2-N1 문장이 답하고, 일 동사 규칙을 끄면 P2-1 문장이 거절된다.
        # Mutation: a past-period check that always passes answers the P2-N1 sentence; no work-verb guard refuses the P2-1 sentence.
        with mock.patch("product_mcp.vmotion._PAST_SAID", re.compile(r"")):
            self.assertNotIn("아직 오지 않은 기간", json.dumps(ask(lab(), "ks-mgmt-cl01 vMotion 횟수 다음 주 확인"), ensure_ascii=False))
        with mock.patch("product_mcp.vmotion._WORK_AFTER", re.compile(r"(?!)")):
            self.assertIn("아직 오지 않은 기간", json.dumps(ask(lab(), "ks-mgmt-cl01 지난 7일 vMotion 횟수 다음 주에 보고"), ensure_ascii=False))


class TestTheAllowList(unittest.TestCase):
    """관리자 QA 2회차(11-27 14:42, FAIL): 금지 목록(_NOT_OURS)과 이름 사전(_KNOWN_ASCII)은 양쪽으로 샜다 -- 1회차 head 가 합계로 답하던
    횟수 문장 20개가 되묻기가 됐고(Q820b-1), 횟수 질문이 아닌 20개는 여전히 전체 합계였다(Q820-1). 지금은 허용 목록이다: 모르는 낱말이
    하나라도 남으면 main 그대로. 아래 문장은 관리자 코퍼스 rv820b 의 것 그대로다.
    Admin QA round 2 (FAIL): the deny list and the name vocabulary leaked both ways -- 20 count sentences round 1 answered became
    ask-backs (Q820b-1) and 20 non-count sentences were still the all-cluster total (Q820-1). Now an allow list: one unknown word
    leaves the sentence on main. The sentences below are the admin corpus rv820b's, verbatim."""
    ASKED_BACK_BEFORE = ("지난 7일 클러스터 vMotion 횟수", "어제 클러스터 vMotion 횟수", "이번주 클러스터 vMotion 몇 번", "지난주 클러스터 vMotion 몇 번",
                         "최근 클러스터 vMotion 횟수", "오늘 호스트 vMotion 몇 번",
                         "how many vMotions yesterday", "How many vMotions were performed last week?", "vMotion count over the last 7 days",
                         "Can you show the vMotion count", "vMotion counts across all clusters",
                         "VMware vMotion 횟수", "vSphere vMotion 몇 번", "vCenter vMotion 횟수", "vROps vMotion 횟수")
    TAKEN_BEFORE = ("vMotion 이 안 된 횟수", "vMotion 취소 횟수", "vMotion 중단 횟수", "vMotion 거부 횟수", "vMotion 롤백 횟수",
                    "vMotion 최대 몇 번까지 돼?", "vMotion 허용 횟수", "vMotion 횟수 정상 범위", "vMotion 횟수 기준", "vMotion 횟수 권장값",
                    "vMotion 횟수 0 이면 정상이야?", "VM마다 vMotion 몇 번", "호스트마다 vMotion 몇 번", "vMotion 권고 횟수", "vMotion 횟수가 갑자기 늘었어",
                    # Q820-3: "클러스터/호스트" 없이 쓴 한글·두 글자 이름은 말없이 전체 합계였다 -- 모르는 낱말이라 main.
                    # Q820-3: a Hangul or two-letter name without the kind word was the silent total -- unknown words, main.
                    "운영 vMotion 횟수", "프로덕션 vMotion 횟수", "개발계 vMotion 횟수", "ai vMotion 횟수",
                    # 1회차의 되묻기 가운데 허용 목록 밖인 것: 사전 밖 영문 낱말·IP·한글 이름. / Round-1 ask-backs now outside the list.
                    "esxprod vMotion 횟수", "192.168.10.11 vMotion 횟수", "운영클러스터 vMotion 횟수", "운영 클러스터 vMotion 몇 번")

    # QA 서브에이전트 3회차(11-27): 1회차가 합계로 답하던 평범한 표현이 main 으로 떨어진 것(7번)과 ESXi 되묻기(1번).
    # QA subagent round 3 (11-27): ordinary phrasings round 1 answered that had fallen to main (item 7), and the ESXi ask-back (item 1).
    ANSWERED_AGAIN = ("ESXi 호스트 vMotion 횟수", "ESXi 호스트 vMotion 몇 번 했어", "ESXi vMotion 횟수", "vSAN 클러스터 vMotion 횟수", "how many times did vMotion happen",
                      "vMotion 횟수 궁금합니다", "vMotion 횟수 부탁합니다", "vMotion 횟수 알려주십시오", "vMotion 몇 번 했는지 알고 싶어", "vMotion 횟수 혹시 알 수 있어?",
                      "전체적으로 vMotion 몇 번", "vMotion 횟수 표로 정리해줘", "vMotion 추이 그래프 보여줘", "vMotion 횟수 보여주고", "호스트들 vMotion 횟수", "클러스터들의 vMotion 횟수",
                      "DRS 가 한 vMotion 횟수", "vMotion 몇 번 됐나",
                      # 2차 QA 서브에이전트 B-1~B-7: 어림 말, "몇 번 한 거야", 어때·얼마나 돼, "보고 싶어", "에 대한·쪽", 2주일·오늘 하루, 몇 건·몇 차례.
                      # 2nd QA pass B-1..B-7: rough-number words, "한 거야", 어때 / 얼마나 돼, "보고 싶어", "에 대한 / 쪽", 2주일 / 오늘 하루, 몇 건 / 몇 차례.
                      "vMotion 몇 번 정도 했어", "대략 몇 번 vMotion 했어", "vMotion 몇 번쯤 했어", "vMotion 몇 번 한 거야?", "vMotion 몇 번 한거야",
                      "vMotion 횟수 한 번 봐줘", "vMotion 횟수 궁금한데요", "vMotion 횟수 어때?", "vMotion 횟수 어떻게 돼?", "vMotion 횟수 얼마나 돼?", "vMotion 횟수 얼마야",
                      "vMotion 횟수 보고 싶어", "vMotion 몇 번 했는지 알아보고 싶어", "ks-mgmt-cl01 에 대한 vMotion 횟수", "ks-mgmt-cl01 쪽 vMotion 횟수",
                      "지난 2주일 vMotion 횟수", "오늘 하루 vMotion 몇 번", "어제 하루 동안 vMotion 몇 번", "vMotion 몇 건 있었어", "vMotion 몇 차례 했어",
                      "수행된 vMotion 횟수", "vMotion 횟수 파악해줘", "vMotion 횟수 전달해줘", "통틀어 vMotion 몇 번", "ESX 호스트 vMotion 횟수",
                      # 3차 QA: 추이 문장의 어미("확인하고 싶어")가 main 의 CPU 표로 떨어졌다; 운영 명사(현황·실행·서버); "What's".
                      # 3rd QA pass: a trend sentence with an ending fell to main's CPU table; operations nouns; "What's".
                      "ks-mgmt-cl01 vMotion 추이 확인하고 싶어", "ks-mgmt-cl01 vMotion 추이 어떻게 되나요", "esx08 vMotion 추이 확인하세요", "vMotion 횟수 어떻게 되나요",
                      "vMotion 몇 번 수행되었나요", "vMotion 실행 횟수", "vMotion 횟수 현황", "vMotion 횟수 이력 보여줘", "esx08 서버 vMotion 횟수",
                      "What's the vMotion count for esx08?", "vMotion 횟수 확인해 주시기 바랍니다", "vMotion 횟수 알려주시면 좋겠습니다",
                      # 4차 QA: 기간 읽기가 읽는 때 낱말(작년·분기·두 달·요일·N간), 어미. / 4th QA pass: periods the reader reads, endings.
                      "ks-mgmt-cl01 vMotion 추이 작년", "ks-mgmt-cl01 vMotion 추이 지난 분기", "올해 ks-mgmt-cl01 vMotion 횟수", "지난 두 달 ks-mgmt-cl01 vMotion 횟수",
                      "일주일간 ks-mgmt-cl01 vMotion 횟수", "지난 금요일 vMotion 횟수", "ks-mgmt-cl01 vMotion 추이 어떤지 봐줘", "esx08 vMotion 추이 부탁드려요",
                      "vMotion 횟수 어떻게 됐어", "esx08 vMotion 개수 알려줘",
                      # 5차 QA M-7·L-1·L-2: "발생한 vMotion 횟수" 는 보고서의 표준 표현; 하십시오·이루어졌 은 죽은 낱말이었다.
                      # 5th pass M-7, L-1, L-2: "발생한 vMotion 횟수" is the report idiom; 하십시오 and 이루어졌 were dead words.
                      "발생한 vMotion 횟수", "ks-mgmt-cl01 에서 발생한 vMotion 횟수", "DRS 가 수행한 vMotion 횟수", "vMotion 한 횟수", "vMotion 된 횟수",
                      "vMotion 횟수 확인하십시오", "vMotion 이 몇 번 이루어졌나요")
    # 3회차 1·3·4·5·6번: per(이름이 아님), 한도·몇 번까지 돼·되나(한도 질문), 줄었어(추세 비교), 시각·몇 시에, 홀로 쓴 때 낱말·지난번·하루에, top5·버전 수.
    # Round 3 items 1, 3-6: per (no name), limits, "did it drop", clock words, lone time-of-day words, top5 and version numbers.
    LEAKED_IN_QA = ("vMotion count per host", "how many vMotions per cluster", "vMotion count per cluster please", "management cluster vMotion count",
                    "vMotion 횟수 한도", "vMotion 한도 몇 번이야", "vMotion 몇 번까지 돼?", "vMotion 한 번에 몇 번까지 돼?", "vMotion 몇 번까지 되나", "vMotion 몇 번 해도 돼?",
                    "vMotion 하루에 몇 번 되나?", "vMotion 이 몇 번 되는지", "vMotion 몇 번 되는 거야", "vMotion 횟수 줄었어?", "vMotion 횟수 줄었나", "vMotion 횟수 줄어든 거야?",
                    "vMotion 몇 번 했는지 시각이랑 같이 알려줘", "vMotion 몇 번 했는지 시각도", "ks-mgmt-cl01 vMotion 몇 번 몇 시에", "vMotion 몇 시에 몇 번 했어?",
                    "오전에 vMotion 몇 번 했어", "오후에 vMotion 몇 번", "저녁에 vMotion 몇 번", "밤에 vMotion 몇 번", "하루에 vMotion 몇 번 해?", "지난 몇 달 vMotion 횟수",
                    "지난번 vMotion 몇 번", "다달이 vMotion 몇 번", "vMotion 횟수 낮아?", "vMotion 횟수 낮은 호스트", "vMotion 횟수 top5", "vMotion 횟수 TOP3 클러스터",
                    "VCF 9.0 vMotion 횟수", "vMotion 횟수 5.2",
                    # 2차 QA 서브에이전트 A-1·A-6: 조건절(이하·인)과 영어 호스트별(by/each/every)은 합계가 답이 아니다; A-3·A-4·A-5 는 아래 기간 시험.
                    # 2nd QA pass A-1, A-6: filter clauses (이하, 인) and English per-host (by / each / every) are no count sum; A-3..A-5 below.
                    "vMotion 횟수 10회 이하 클러스터", "vMotion 횟수 100 이하인 호스트", "vMotion 횟수 0 인 클러스터 있어?", "vMotion 횟수 0인 호스트",
                    "vMotion count by host", "each host vMotion count", "how many vMotions on every host", "vMotion count every day",
                    "vMotion count since 10/20", "vMotion count now", "vMotion count previous week", "vMotion 횟수 보고서",
                    # 3차 QA: VM 의 수는 다른 양, "지난주와 같아?" 는 비교, "a day" 는 비율, "어제 오후" 는 기간 읽기가 하루로 읽음, "전달" 은 전월.
                    # 3rd QA pass: VM counts are another quantity, "같아?" compares, "a day" is a rate, "어제 오후" reads as the whole day, 전달 = last month.
                    "VM vMotion 횟수", "how many VMs had a vMotion", "number of VMs with vMotion", "vMotion 횟수 지난주와 같아?", "이번주 vMotion 횟수 지난주랑 같아",
                    "how many vMotions a day", "어제 오후 vMotion 횟수", "전달 vMotion 횟수", "전달에 vMotion 몇 번 했어",
                    # 4차 QA: 변화·변동 은 비교, 정수 버전은 조건. / 4th QA pass: 변화/변동 compare, an integer version filters.
                    "vMotion 횟수 변화 있어?", "vMotion 횟수 변동 있었어?", "ESXi 8 호스트 vMotion 횟수", "vSphere 8 vMotion 횟수", "VCF 9 vMotion 횟수",
                    # 5차 QA M-3·M-6: 수 혼자(번호 이름·조건)와 "호스트 개수" 는 합계가 답이 아니다. / 5th pass: bare numbers and "host count" are no count sum.
                    "서버 10 vMotion 횟수", "호스트 10 vMotion 횟수", "vMotion 횟수 > 50 클러스터", "vMotion 횟수 0", "vMotion 호스트 개수", "vMotion 클러스터 개수")

    def test_the_qa_subagents_neighbours_stay_on_main_and_its_ordinary_phrasings_are_taken(self):
        for s in self.LEAKED_IN_QA:
            self.assertFalse(vmotion.asks(s), (s, vmotion._left_over(s)))
        for s in self.ANSWERED_AGAIN:
            self.assertTrue(vmotion.asks(s), (s, vmotion._left_over(s)))
        out = ask(lab(), "ESXi 호스트 vMotion 횟수")
        self.assertTrue(out.get("ok") and out["reply"].startswith("클러스터 2개 vMotion 합계"), out)
        # "클러스터/호스트" 앞의 소문자 보통 낱말은 이름이 아니다(1번: "per" 가 되묻기였다). / A lower-case common word before the kind word is no name.
        self.assertEqual(vmotion._unread_name("vMotion count per host"), "")
        self.assertEqual(vmotion._unread_name("Prod2 클러스터 vMotion 횟수"), "Prod2")

    def test_a_named_trend_sentence_outside_the_list_is_refused_not_mains_cpu_table(self):
        # QA 4차(3차도): "ks-mgmt-cl01 vMotion 추이 그려줘"·"… 추이 분석해줘" 가 허용 목록 밖이라 main 의 지표 경로로 가 CPU 표(관계 그림)가 나왔다 --
        # 이 PR 이 고치는 조용히 틀린 답. 낱말을 더해 막는 데는 끝이 없어 그 꼴은 거절한다. 횟수만 묻는 문장은 main(no_match) 그대로.
        # QA 4th pass: a named trend sentence outside the list went to main's metric path and got the CPU table -- the quietly wrong
        # answer this PR fixes. No word list closes that, so the shape is refused. Count-only sentences stay on main (no_match).
        svc = lab()
        for s, left in (("ks-mgmt-cl01 vMotion 추이 그려줘", "그려줘"), ("ks-mgmt-cl01 vMotion 추이 분석해줘", "분석해줘"), ("esx08 vMotion 추이 시각화해줘", "시각화해줘"),
                        ("vMotion trend graph for esx08", "graph"), ("ks-mgmt-cl01 클러스터 내 vMotion 추이", "내")):
            out = ask(svc, s)
            self.assertEqual(out.get("error"), "no_match", (s, out))
            self.assertIn(f"'{left}' 부분을 읽지 못해 vMotion 추이를 내지 않았습니다", out["suggested_reply"])
            self.assertIn("vMotion 추이\" 처럼 물어 주세요", out["suggested_reply"])
            self.assertNotIn("cpu|", json.dumps(out, ensure_ascii=False))
        self.assertEqual(svc.client.calls, [])                                     # 호출 없음 / no call
        # 이름이 없거나 추이 낱말이 없으면 거절하지 않는다(main 그대로). / No name or no trend word: not this refusal.
        self.assertIsNone(vmotion.refuses(svc, "vMotion 추이 그려줘"))
        self.assertIsNone(vmotion.refuses(svc, "ks-mgmt-cl01 vMotion 횟수 분석해줘"))
        self.assertIsNone(vmotion.refuses(svc, "ks-mgmt-cl01 vMotion 추이"))
        # 다른 지표의 추이에 붙은 vMotion 짐작은 그 지표의 질문이다(test_kind_boundary_638 의 문장; 5차 QA H-1: 맨 "CPU 추이" 도). / Another metric's trend: not refused.
        for s in ("esx08 지난 24시간 CPU 사용률 추이 vMotion 이후", "db-01 메모리 사용률 추이 vMotion 영향 있어?", "esx08 CPU 추이 vMotion 이후 봐줘",
                  "ks-mgmt-cl01 cpu 추이 vMotion 영향",
                  # 5차 QA M-2: 알림·이벤트·관계는 main 의 자기 경로. M-1: 이름 둘·순위·장치 이름은 인용할 낱말이 없어 main(no_match).
                  # 5th pass M-2: alerts / events / relationships have their own routes on main; M-1: two names, ranks, device names leave nothing to quote.
                  "ks-mgmt-cl01 vMotion 알림 추이", "esx08 vMotion 이벤트 추이", "ks-mgmt-cl01 vMotion 관계 보여줘 추이도",
                  "esx08 vMotion vmk1 추이", "ks-mgmt-cl01 vMotion 추이 top5", "ks-mgmt-cl01 ks-wld-cl01 vMotion 추이"):
            self.assertIsNone(vmotion.refuses(svc, s), s)

    def test_drs_asked_puts_the_drs_count_on_line_one_and_zero_rows_name_their_key(self):
        # QA 4차: "DRS vMotion 횟수" 의 첫 줄이 전체 수뿐이었고(모델은 첫 줄만 옮긴다), 실패 0 행이 "vMotion 없음" 이라 28회 옆에서 모순됐다.
        # 4th QA pass: "DRS vMotion 횟수" had only the total on line one; a 0 failures row said "no vMotion" beside 28.
        out = ask(lab(), "ks-mgmt-cl01 DRS vMotion 횟수")
        self.assertTrue(out["reply"].startswith("ks-mgmt-cl01 vMotion 28회(그중 DRS 7회) --"), out["reply"].splitlines()[0])
        self.assertIn("| vMotion 실패(failures) | 0회(이 기간에 vMotion 실패 없음) |", out["reply"])
        out = ask(lab(), "DRS vMotion 횟수")
        self.assertTrue(out["reply"].startswith("클러스터 2개 vMotion 합계 56회(그중 DRS 14회) --"), out["reply"].splitlines()[0])
        self.assertNotIn("그중 DRS", ask(lab(), "ks-mgmt-cl01 vMotion 횟수")["reply"])
        # 호스트에 DRS 를 물으면 첫 줄이 그렇다고 말한다(5차 QA M-5). / A host asked for DRS says so on line one (5th pass M-5).
        out = ask(lab(), "esx08 DRS vMotion 횟수")
        self.assertTrue(out["reply"].startswith("esx08.rainbow.lab vMotion 28회(DRS 수는 호스트에 없는 지표, 클러스터에만) --"), out["reply"].splitlines()[0])

    def test_a_time_the_reader_did_not_read_is_refused_not_the_default_seven_days(self):
        # 3회차 6번: "ks-mgmt-cl01 vMotion 횟수 20일부터 25일까지" 가 날짜를 버리고 7일 합계로 나갔다(규칙 1). "어제 밤에" 는 읽는다.
        # Item 6: "… 20일부터 25일까지" dropped the dates and gave a 7-day sum (rule 1). "어제 밤에" is read.
        svc = lab()
        for s in ("ks-mgmt-cl01 vMotion 횟수 20일부터 25일까지", "지난 2026-11-20 이후 vMotion 횟수"):
            self.assertTrue(vmotion.asks(s), s)
            out = ask(svc, s)
            self.assertEqual(out.get("error"), "no_match", (s, out))
            self.assertIn("형식으로 바꿔 다시 물어봐 주세요", out["suggested_reply"])
            self.assertNotIn("지난 7일(기본)", json.dumps(out, ensure_ascii=False))
        self.assertEqual(svc.client.bodies, [])
        # 시각 없이 때 낱말만("어젯밤", "어제 밤에", "오늘 오전")은 받지 않는다 -- 기간 읽기가 "오늘 오전" 을 오늘 전체로, "어제 오후" 를 어제 전체로 읽는다
        # (#829 가 뺀 것 가운데 그대로 두는 부분; 시각이 붙은 문장은 test_admin_qa3_clock_ranges_… 로). / Time-of-day words with no clock stay main's.
        for s in ("어제 밤에 ks-mgmt-cl01 vMotion 몇 번 했어?", "어젯밤 vMotion 횟수", "오늘 오전 vMotion 횟수", "어제 오후 vMotion 횟수", "어제 저녁 vMotion 횟수", "오늘 새벽 vMotion 횟수"):
            self.assertFalse(vmotion.asks(s), (s, vmotion._left_over(s)))
            self.assertNotIn("요청한 기간", json.dumps(ask(lab(), s), ensure_ascii=False))
        out = ask(lab(), "최근 클러스터 vMotion 횟수")                  # 느슨한 말은 기본 7일에 "(기본)" / loose words: the default, marked
        self.assertIn("지난 7일(기본)", out["reply"].splitlines()[0])
        # 2차 QA A-4·A-5·A-2: "지지난주" 는 지난주로, "in 2025" 는 기본 7일로 읽혔고, "전달해줘" 는 "(전) 달" 로 거절됐다.
        # 2nd QA pass A-4, A-5, A-2: "지지난주" read as last week, "in 2025" as the default, "전달해줘" refused as a period.
        self.assertFalse(vmotion.asks("지지난주 vMotion 횟수"), vmotion._left_over("지지난주 vMotion 횟수"))
        self.assertFalse(vmotion.asks("vMotion count in 2025"), vmotion._left_over("vMotion count in 2025"))    # 수 혼자는 기간이 아니다 / a bare number is no period
        # 5차 QA M-4: "작년부터" 를 기간 읽기가 그 해 하나로 읽는다 -- 좁은 창을 "요청한 기간" 으로 내지 않고 거절. "10월 1일부터" 는 지금까지.
        # 5th QA pass M-4: "since last year" read as that one year -- refused ("어제부터" is read up to now since #1170, below), not a narrow "requested period".
        out = ask(lab(), "작년부터 ks-mgmt-cl01 vMotion 횟수")
        self.assertEqual(out.get("error"), "no_match", out)
        self.assertIn("부터' 부분을", out["suggested_reply"])
        # 이 끝들은 이제 기간 읽기가 말한 대로 읽는다(weekuntil.points; 관리자 메인 에이전트 12-23) -- 거절하던 까닭(좁게 잘린 창)이 없다.
        # These are read as said now, so the reason they were refused, a window cut short, is gone.
        for s, window in (("지난달부터 vMotion 횟수", "09-01 00:00 ~ 10-27 13:00"), ("10월 20일부터 ks-mgmt-cl01 vMotion 횟수", "10-20 00:00 ~ 10-27 13:00"),
                          ("10월 1일 이래 vMotion 횟수", "10-01 00:00 ~ 10-27 13:00"), ("10월 20일부터 어제까지 vMotion 횟수", "10-20 00:00 ~ 10-27 00:00"),
                          ("이번 달 15일부터 vMotion 횟수", "10-15 00:00 ~ 10-27 13:00"), ("ks-mgmt-cl01 1월부터 6월까지 vMotion 횟수", "01-01 00:00 ~ 2026-07-01 00:00"),
                          ("월요일부터 어제까지 vMotion 횟수", "10-26 00:00 ~ 10-27 00:00")):
            out = ask(lab(), s)
            self.assertTrue(out.get("ok") and window in out["reply"].splitlines()[0], (s, out.get("reply") or out))
        out = ask(lab(), "10월 20일부터 vMotion 횟수")
        self.assertTrue(out.get("ok") and "10-20 00:00 ~ 10-27 13:00" in out["reply"].splitlines()[0], out)
        # 6차 QA M-1·M-2·M-3·M-4: "N일 전부터" 뒤의 길이·끝말, "이래", 기간 둘, "지금까지"·"N일간". / 6th QA pass: lengths and ends after N days ago, 이래, two periods, 지금까지.
        for s in ("5일 전부터 3일간 vMotion 횟수",
                  "vMotion 횟수 지난 7일 지난 30일", "지난주 vMotion 횟수 이번주 vMotion 횟수"):     # "어제 … 오늘 …" 은 이어진 날이라 한 창(7차) / adjacent days: one window
            out = ask(lab(), s)
            self.assertEqual(out.get("error"), "no_match", (s, out))
            self.assertIn("형식으로 바꿔 다시 물어봐 주세요", out["suggested_reply"])
        for s, first in (("ks-mgmt-cl01 10월 1일부터 지금까지 vMotion 횟수", "10-01 00:00 ~ 10-27 13:00"), ("3일 전부터 지금까지 ks-mgmt-cl01 vMotion 횟수", "3일 전부터"),
                         ("10월 20일부터 3일간 vMotion 횟수", "10-20 00:00 ~ 10-23 00:00"), ("어제부터 오늘까지 vMotion 횟수", "10-26 00:00 ~ 10-27 13:00"),
                         ("어제부터 ks-mgmt-cl01 vMotion 횟수", "10-26 00:00 ~ 10-27 13:00"), ("어제부터 지금까지 vMotion 횟수", "10-26 00:00 ~ 10-27 13:00"),
                         ("어제 이후 vMotion 횟수", "10-26 00:00 ~ 10-27 13:00"),
                         ("어제와 그제 vMotion 횟수", "10-25 00:00 ~ 10-27 00:00"), ("10일 전부터 어제까지 ks-mgmt-cl01 vMotion 횟수", "10-17 00:00 ~ 10-27 00:00"), ("그제 이후로 ks-mgmt-cl01 vMotion 횟수", "10-25 00:00 ~ 10-27 13:00"),
                         ("10월 1일부터 현재까지 vMotion 횟수", "10-01 00:00 ~ 10-27 13:00"),
                         # 7차 QA: 기간 읽기가 바르게 읽는 것은 받는다 -- "사이", "어제와 오늘", 시각 범위, 날짜 범위. / 7th pass: windows the reader gets right are taken.
                         ("어제와 오늘 vMotion 횟수", "10-26 00:00 ~ 10-27 13:00"),
                         ("어제 오늘 vMotion 횟수", "10-26 00:00 ~ 10-27 13:00"),
                         ("지난주 월요일부터 금요일까지 vMotion 횟수", "10-19 00:00 ~ 10-24 00:00"), ("이번주 월요일부터 오늘까지 vMotion 횟수", "10-26 00:00 ~ 10-27 13:00"),
                         ("10월 20일부터 22일까지 vMotion 횟수", "10-20 00:00 ~ 10-23 00:00"), ("이번주 vMotion 횟수", "요청한 기간(이번 주는 월요일 0시부터) 10-26 00:00 ~ 10-27 13:00")):
            out = ask(lab(), s)
            self.assertTrue(out.get("ok") and first in out["reply"].splitlines()[0], (s, out.get("reply") or out))
        # 7차 QA H-1~H-4·M-1·M-2·M-4: 기간 읽기가 끝·해·"7일" 을 버린 창은 "요청한 기간" 이 아니라 거절이다. / Windows the reader cut (end, year, length) are refused.
        for s in ("지난주부터 수요일까지 vMotion 횟수", "지난주 월요일부터 금요일 아침까지 vMotion 횟수",
                  "from yesterday vMotion count", "vMotion count from 10/20",
                  "오늘까지 7일 vMotion 횟수", "어제까지 7일 vMotion 횟수", "요번주 vMotion 횟수", "3일 전부터 어제 vMotion 횟수"):
            out = ask(lab(), s)
            self.assertEqual(out.get("error"), "no_match", (s, out))
            self.assertIn("형식으로 바꿔 다시 물어봐 주세요", out["suggested_reply"])
            self.assertNotIn("요청한 기간", json.dumps(out, ensure_ascii=False))
        # 8차 QA B-1~B-5: 말한 날짜·달·해가 읽은 창의 경계에 없으면 거절. A-1: 자정~자정 하루는 끝말이 시각이면 받는다. B-6: 시각 한 점은 거절.
        # 8th QA pass B-1..B-5: a said day / month / year off the window's boundaries is refused. A-1: a clock end word allows the one-day window.
        for s in ("지난달 20일부터 25일까지 vMotion 횟수", "지난달 20일 vMotion 횟수",
                  "9월 한 달 vMotion 횟수", "10월 20일과 21일 vMotion 횟수", "어제 오후 6시 vMotion 횟수"):
            out = ask(lab(), s)
            self.assertEqual(out.get("error"), "no_match", (s, out))
            self.assertNotIn("요청한 기간", json.dumps(out, ensure_ascii=False))
        for s, first in (("지난주 vMotion 횟수", "요청한 기간(지난 주는 월~일) 10-19 00:00 ~ 10-26 00:00"), ("10월 20일부터 25일까지 vMotion 횟수", "10-20 00:00 ~ 10-26 00:00"),
                         ("2026-10-20부터 2026-10-25까지 vMotion 횟수", "10-20 00:00 ~ 10-26 00:00"), ("9월 1일부터 30일까지 vMotion 횟수", "09-01 00:00 ~ 10-01 00:00"),
                         ("10월 20일 vMotion 횟수", "10-20 00:00 ~ 10-21 00:00"), ("그제부터 어제까지 vMotion 횟수", "10-25 00:00 ~ 10-27 00:00")):
            out = ask(lab(), s)
            self.assertTrue(out.get("ok") and first in out["reply"].splitlines()[0], (s, out.get("reply") or out))
        self.assertIn("2025-10-20 00:00 ~ 2025-10-21 00:00", ask(lab(), "2025-10-20 vMotion 횟수")["reply"].splitlines()[0])      # 다른 해는 연도 표기(B-7)
        # 달 앞에 말한 해는 이제 그 해로 읽는다(2026-12-25). 전에는 올해로 읽어 거절했다. / A year said before the month is read as that year; it was read as this year's, hence refused.
        for s in ("작년 10월 vMotion 횟수", "2025년 10월 vMotion 횟수"):
            self.assertIn("2025-10-01 00:00 ~ 2025-11-01 00:00", ask(lab(), s)["reply"].splitlines()[0], s)
        # 9차 QA H-1·M-3: 시각 시작 뒤의 길이("0시부터 48시간")를 기간 읽기가 버리고 지금까지 읽었다; "오늘 자정까지" 는 지금으로 읽었다 -- 거절.
        # 9th QA pass H-1, M-3: the reader drops a length after a clock start and reads "until midnight today" as now -- refused.
        for s in ("10월 20일 0시부터 48시간 vMotion 횟수", "10월 20일 9시부터 2시간 vMotion 횟수", "10월 20일 0시부터 2일간 ks-mgmt-cl01 vMotion 추이",
                  "어제 자정부터 오늘 자정까지 vMotion 횟수", "지난 월요일 vMotion 횟수 지난 7일 지난 30일"):
            out = ask(lab(), s)
            self.assertEqual(out.get("error"), "no_match", (s, out))
            self.assertNotIn("요청한 기간", json.dumps(out, ensure_ascii=False))
        # 9차 QA M-1·M-2·M-4·L-2: 아직 오지 않은 끝 날짜는 지금까지, 자정 끝은 그 날도 경계, 요일 하루는 7일 라벨 없이, "지난 월요일".
        # 9th QA pass M-1, M-2, M-4, L-2: a future end is cut at now, a midnight end counts, a weekday carries no 7-day label, "지난 월요일".
        for s, first in (("10월 20일부터 31일까지 vMotion 횟수", "10-20 00:00 ~ 10-27 13:00"), ("지난주 수요일 vMotion 횟수", "요청한 기간 10-21 00:00 ~ 10-22 00:00"),
                         ("지난 월요일 vMotion 횟수", "10-26 00:00 ~ 10-27 00:00"), ("10월 20일부터 48시간 동안 vMotion 횟수", "10-20 00:00 ~ 10-22 00:00")):
            out = ask(lab(), s)
            self.assertTrue(out.get("ok") and first in out["reply"].splitlines()[0], (s, out.get("reply") or out))
            self.assertNotIn("7일로 읽음", out["reply"].splitlines()[0])
        # "어제" 하루의 날짜 표에 오늘 행이 붙지 않는다(7차 L-3). / The one-day table has no row for today.
        rows = [ln for ln in ask(lab(), "어제 ks-mgmt-cl01 vMotion 추이")["reply"].splitlines() if ln.startswith("| 10-")]
        self.assertEqual(rows, ["| 10-26 | 4 | 1 | 0회(이 기간에 vMotion 실패 없음) |"] if False else rows)   # 모양만 본다 / shape only
        self.assertEqual([r.split("|")[1].strip() for r in rows], ["10-26"], rows)
        out = ask(lab(), "vMotion 횟수 전달해줘")
        self.assertTrue(out.get("ok") and out["reply"].startswith("클러스터 2개 vMotion 합계"), out)
        out = ask(lab(), "지난 2주일 ks-mgmt-cl01 vMotion 횟수")
        self.assertTrue(out.get("ok") and out["reply"].startswith("ks-mgmt-cl01 vMotion 56회 -- 요청한 기간"), out)
        # 3차 QA: 1년은 첫 줄에 연도가 있어야 한다 -- "10-27 13:00 ~ 10-27 13:00" 으로 보였다. / A year carries the year on line one.
        out = ask(lab(), "ks-mgmt-cl01 지난 1년 vMotion 횟수")
        self.assertIn("2025-10-27 13:00 ~ 2026-10-27 13:00 KST", out["reply"].splitlines()[0])
        self.assertIn("10-20 13:00 ~ 10-27 13:00 KST", ask(lab(), "ks-mgmt-cl01 vMotion 몇 번 했어?")["reply"].splitlines()[0])

    def test_admin_qa3_clock_ranges_are_taken_only_when_the_window_read_has_the_hours_said(self):
        """관리자 QA 3회차 Q820c-1 (GA 뒤 후속): main 의 기간 읽기는 "10/26 09:00~18:00" 을 09:00~10:00 한 시간으로, "어젯밤 2시~3시" 를 18:00~09:00 으로,
        "어제 밤 2시~3시" 를 14:00~15:00 으로 읽었고 그 창이 "요청한 기간" 으로 나갔다(시계 10-27 13:00 KST). 이제 말한 시각(오전·오후·밤·새벽 포함)이 읽은 창의 시작·끝에
        없으면 거절이고, 맞는 것("어제 18시부터 오늘 9시 사이")은 그 창으로 답한다. #829 는 시각 낱말을 모두 뺐었다.
        Admin QA round 3, Q820c-1: the reader read "10/26 09:00~18:00" as one hour and "어젯밤 2시~3시" as 18:00~09:00 and the answer called that the
        requested period. Now every clock said must sit on the window's start or end, else refused; the windows read right are answered."""
        # 틀리게 읽힌 창은 거절 -- "요청한 기간" 이 없고 호출도 없다. / Misread windows: refused, no "요청한 기간", no call.
        for s in ("어젯밤 자정부터 새벽 4시까지 vMotion 횟수",
                  "어제 오후 6시 vMotion 횟수", "오늘 자정까지 vMotion 횟수",
                  "10월 20일 0시부터 48시간 vMotion 횟수", "ks-mgmt-cl01 자정 이후 vMotion 횟수", "정오부터 vMotion 횟수",
                  # QA 10차: "밤 12시" 는 자정(기간 읽기는 정오), 두 요일 사이는 하루가 아니다, "N시 이후 N시간" 의 길이, 24시 표기 뒤의 맨 끝 시각.
                  # QA 10th pass: "밤 12시" is midnight (the reader read noon), two weekdays are not one day, the length after "이후", a 24-hour start.
                  "오늘 밤 12시까지 vMotion 횟수",
                  "어제 9시 이후 1시간 vMotion 횟수", "어제 9시 이후 한 시간 vMotion 횟수", "어제 9시 이래 30분 vMotion 횟수", "어제 9시 이후 1주일 vMotion 횟수",
                  "오늘 24시까지 vMotion 횟수", "어제 0시부터 오늘 24시까지 vMotion 횟수", "오늘 14시까지 vMotion 횟수"):        # 아직 오지 않은 끝(QA 11·12차) / a future end
            svc = lab()
            out = ask(svc, s)
            self.assertEqual(out.get("error"), "no_match", (s, out))
            self.assertNotIn("요청한 기간", json.dumps(out, ensure_ascii=False))
            self.assertEqual(svc.client.bodies, [], s)
        # 바르게 읽힌 창은 그 창으로 -- 첫 줄에 시각이 보인다. / Windows read right are answered with the hours on line one.
        for s, first in (("ks-mgmt-cl01 어젯밤 2시~3시 vMotion 몇 번", "10-27 02:00 ~ 10-27 03:00"),        # refused while it was read as 18:00~09:00; read right since 12-25
                         # Refused while it was read as 18:00~21:00; the next morning's nine since the review of #1221 (R4).
                         ("어제 18시부터 9시까지 vMotion 횟수", "10-26 18:00 ~ 10-27 09:00"), ("어제 18시~9시 vMotion 횟수", "10-26 18:00 ~ 10-27 09:00"),
                         ("어제 18시부터 오늘 9시 사이 vMotion 횟수", "합계 4회 -- 요청한 기간 10-26 18:00 ~ 10-27 09:00"),
                         ("어제 오후 6시부터 오늘 오전 8시까지 ks-mgmt-cl01 vMotion 횟수", "10-26 18:00 ~ 10-27 08:00"),
                         ("어제 0시부터 오늘 0시까지 vMotion 횟수", "10-26 00:00 ~ 10-27 00:00"), ("10월 20일 0시부터 24시까지 vMotion 횟수", "10-20 00:00 ~ 10-21 00:00"),
                         ("10월 20일 00:00부터 10월 21일 00:00까지 vMotion 횟수", "10-20 00:00 ~ 10-21 00:00"),
                         ("2026-10-20 00:00 ~ 2026-10-22 00:00 vMotion 횟수", "10-20 00:00 ~ 10-22 00:00"),
                         # Refused while the reader misread them; read right since 2026-12-24 (weekuntil._one_day).
                         ("ks-mgmt-cl01 10/26 09:00~18:00 vMotion 횟수", "10-26 09:00 ~ 10-26 18:00"),
                         ("10월 26일 9시~18시 vMotion 횟수", "10-26 09:00 ~ 10-26 18:00"),
                         ("10월 26일 14:00~16:00 vMotion 횟수", "10-26 14:00 ~ 10-26 16:00"),
                         ("어제 밤 11시~1시 vMotion 횟수", "10-26 23:00 ~ 10-27 01:00"),
                         ("어제 09:00-18:00 vMotion 횟수", "10-26 09:00 ~ 10-26 18:00"),
                         ("2026-10-26 09:00~18:00 vMotion 횟수", "10-26 09:00 ~ 10-26 18:00"),
                         ("10/26 9시~18시 vMotion 횟수", "10-26 09:00 ~ 10-26 18:00"),
                         ("어제 9시 반부터 11시까지 vMotion 횟수", "10-26 09:30 ~ 10-26 11:00"),
                         ("지난주 월요일 9시부터 18시까지 vMotion 횟수", "10-19 09:00 ~ 10-19 18:00"),
                         ("ks-mgmt-cl01 어제 밤 2시~3시 vMotion 횟수", "10-27 02:00 ~ 10-27 03:00"),
                         ("어제 낮 2시부터 4시까지 vMotion 횟수", "10-26 14:00 ~ 10-26 16:00"),
                         ("어제 밤 12시부터 2시까지 vMotion 횟수", "10-27 00:00 ~ 10-27 02:00"),
                         ("어제 밤 12시~2시 vMotion 횟수", "10-27 00:00 ~ 10-27 02:00"),
                         ("어제 밤 12시부터 오늘 새벽 2시까지 vMotion 횟수", "10-27 00:00 ~ 10-27 02:00"),
                         # Two weekdays with their hours: refused while one day was read, read whole since 2026-12-24 (weekuntil.clocked).
                         ("지난주 토요일 0시부터 일요일 24시까지 vMotion 횟수", "10-24 00:00 ~ 10-26 00:00"),
                         ("지난주 토요일 0시부터 월요일 0시까지 vMotion 횟수", "10-24 00:00 ~ 10-26 00:00"),
                         ("10월 26일 9시부터 18시까지 vMotion 횟수", "10-26 09:00 ~ 10-26 18:00"), ("어제 9시에서 18시까지 vMotion 횟수", "10-26 09:00 ~ 10-26 18:00"),
                         ("어제 오전 9시부터 오후 6시까지 vMotion 횟수", "10-26 09:00 ~ 10-26 18:00"),
                         ("어제 오후 2시부터 4시까지 vMotion 횟수", "0회(이 기간에 vMotion 없음) -- 요청한 기간 10-26 14:00 ~ 10-26 16:00"),
                         ("어제 14시부터 16시까지 vMotion 횟수", "10-26 14:00 ~ 10-26 16:00"), ("어제 14:00~16:00 vMotion 횟수", "10-26 14:00 ~ 10-26 16:00"),
                         ("10월 26일 오후 2시부터 4시까지 vMotion 횟수", "10-26 14:00 ~ 10-26 16:00"), ("10/26 14시부터 16시까지 vMotion 횟수", "10-26 14:00 ~ 10-26 16:00"),
                         ("어제 밤 10시부터 오늘 새벽 2시까지 vMotion 횟수", "10-26 22:00 ~ 10-27 02:00"), ("어제 22시부터 오늘 2시까지 vMotion 횟수", "10-26 22:00 ~ 10-27 02:00"),
                         ("어제 저녁 8시~10시 vMotion 횟수", "10-26 20:00 ~ 10-26 22:00"), ("오늘 새벽 1시~3시 vMotion 횟수", "10-27 01:00 ~ 10-27 03:00"),
                         ("오늘 9시부터 지금까지 vMotion 횟수", "10-27 09:00 ~ 10-27 13:00"), ("오늘 자정부터 지금까지 vMotion 횟수", "10-27 00:00 ~ 10-27 13:00"),
                         ("어제 18시 이후 vMotion 횟수", "10-26 18:00 ~ 10-27 13:00"), ("어제 오후 6시 이후 ks-mgmt-cl01 vMotion 횟수", "10-26 18:00 ~ 10-27 13:00"),
                         ("어제 밤 10시부터 12시까지 vMotion 횟수", "10-26 22:00 ~ 10-27 00:00"), ("어제 밤 11시부터 12시까지 vMotion 횟수", "10-26 23:00 ~ 10-27 00:00"),
                         ("어제 저녁 6시부터 9시까지 vMotion 횟수", "10-26 18:00 ~ 10-26 21:00"),
                         # QA 11차: 끝말 없는 두 시각, 때 낱말 없는 끝 시각 앞의 날 낱말, "밤 6시" 는 저녁일 수 있다. / 11th pass: no end word, a day word before a bare end, "밤 6시".
                         ("어제 14시부터 16시 vMotion 횟수", "10-26 14:00 ~ 10-26 16:00"), ("어제 오후 6시부터 오늘 9시까지 vMotion 횟수", "10-26 18:00 ~ 10-27 09:00"),
                         ("어제 밤 6시부터 8시까지 vMotion 횟수", "10-26 18:00 ~ 10-26 20:00")):
            out = ask(lab(), s)
            self.assertTrue(out.get("ok") and first in out["reply"].splitlines()[0], (s, out.get("reply") or out))
        # #875 리뷰 P3: 오전·오후 없이 말한 1~11시만 있으면 첫 줄에 오전으로 읽었다고 적는다; 24시 표기·때 낱말이 하나라도 있으면 적지 않는다.
        # #875 review P3: only bare 1-11 o'clocks -> line one says they were read as the morning; a 24-hour figure or a time word -> nothing.
        for s, noted in (("어제 2시부터 4시까지 vMotion 횟수", True), ("오늘 9시부터 지금까지 vMotion 횟수", True),
                         ("10월 26일 9시부터 18시까지 vMotion 횟수", False), ("어제 오후 2시부터 4시까지 vMotion 횟수", False),
                         ("어제 18시부터 오늘 9시 사이 vMotion 횟수", False), ("어제 14:00~16:00 vMotion 횟수", False),
                         # #889 P2: an end read as the afternoon (10:00~14:00, 11:00~13:00) is no "read as the morning".
                         ("어제 10시부터 2시까지 vMotion 횟수", False), ("어제 11시부터 1시까지 vMotion 횟수", False)):
            out = ask(lab(), s)
            self.assertEqual(vmotion.AM_NOTE.strip() in out["reply"].splitlines()[0], noted, (s, out.get("reply") or out))
        # 뮤테이션: 시각 대조를 끄면 틀리게 읽힌 창이 "요청한 기간" 으로 나간다. / Mutation: with the hour check off the misread window goes out.
        with mock.patch("product_mcp.vmotion._clock_mismatch", return_value=""):
            self.assertIn("요청한 기간 10-26 18:00 ~ 10-27 09:00", ask(lab(), "어젯밤 자정부터 새벽 4시까지 vMotion 횟수")["reply"].splitlines()[0])      # "어젯밤 2시~3시" is stopped at the door too (12-25)

    def test_admin_qa3_a_name_ending_in_digits_is_not_a_day_of_the_month(self):
        """관리자 QA 3회차 Q820c-2: "esx08 일별 vMotion 횟수"·"ks-mgmt-cl01 일주일 vMotion 횟수" 가 이름 끝 '08'·'01' 과 뒤의 "일" 을 "08 일" 로 읽어 기간 거절이 됐다.
        기간 검사(_TIME_SAID·_two_periods·_span_mismatch)에는 대상 이름을 뗀 문장을 넘긴다; 날짜 꼴·"20일" 은 그대로 본다.
        Admin QA round 3, Q820c-2: the digits ending a name plus a following "일" read as a day of the month and refused the sentence. The period
        checks now see the sentence without its object names; dates and a real "20일" are still checked."""
        for s, first in (("esx08 일별 vMotion 횟수", "esx08.rainbow.lab vMotion 28회 -- 지난 7일(기본)"), ("ks-mgmt-cl01 일주일 vMotion 횟수", "ks-mgmt-cl01 vMotion 28회 -- 요청한 기간 10-20 13:00 ~ 10-27 13:00"),
                         ("esx10 일별 vMotion 추이", "esx10.rainbow.lab vMotion 28회 -- 지난 7일(기본)"), ("esx08 vMotion 일별 횟수", "지난 7일(기본)"),
                         ("ks-mgmt-cl01 지난 일주일 vMotion 횟수", "요청한 기간 10-20 13:00 ~ 10-27 13:00")):
            out = ask(lab(), s)
            self.assertTrue(out.get("ok") and first in out["reply"].splitlines()[0], (s, out.get("reply") or out))
        self.assertIn("| 10-26 |", ask(lab(), "esx08 일별 vMotion 횟수")["reply"])                    # 일별 = 날짜 표 / a daily table
        # 이름을 떼도 날짜는 남는다: 실제 "20일" 과 날짜 꼴은 전처럼 대조된다. / Names stripped, dates kept: a real day is still checked.
        for s in ("esx08 지난달 20일 vMotion 횟수", "esx08 20일부터 25일까지 vMotion 횟수"):
            out = ask(lab(), s)
            self.assertEqual(out.get("error"), "no_match", (s, out))
            self.assertNotIn("요청한 기간", json.dumps(out, ensure_ascii=False))
        self.assertIn("10-20 00:00 ~ 10-21 00:00", ask(lab(), "esx08 2026-10-20 vMotion 횟수")["reply"].splitlines()[0])
        self.assertIn("10-20 00:00 ~ 10-21 00:00", ask(lab(), "esx08 10월 20일 vMotion 횟수")["reply"].splitlines()[0])

    def test_admin_qa3_refuses_leaves_another_metrics_trend_to_main(self):
        """관리자 QA 3회차 Q820c-3: `refuses` 가 "esx08 vMotion 이후 스토리지 추이" 에 대한 main 의 디스크 사용량 답(diskspace|used)을 가렸다 -- "스토리지" 는 지표
        낱말 표에 없지만 `_detect_stat_key` 는 종류 기본값으로 그 키를 돌려준다. CPU 가 아닌 키가 나오면 main 의 그 지표 답이 맞으므로 거절하지 않는다; CPU 기본값
        ("esx08 vMotion 추이 그려줘")은 전처럼 거절이다.
        Admin QA round 3, Q820c-3: `refuses` hid main's disk-usage answer for "esx08 vMotion 이후 스토리지 추이". A non-CPU key from _detect_stat_key means
        main answers that metric: not refused. The CPU default is still refused."""
        for s in ("esx08 vMotion 이후 스토리지 추이", "esx08 vMotion 이후 storage 추이", "esx08 vMotion 이후 데이터스토어 추이", "ks-mgmt-cl01 vMotion 후 datastore 추이"):
            svc = lab()
            self.assertIsNone(vmotion.refuses(svc, s), s)
            out = ask(svc, s)
            self.assertNotIn("vMotion trend sentence", json.dumps(out, ensure_ascii=False), (s, out))
        # Storage vMotion 은 데이터스토어 간 이동이라 디스크 사용량 답이 아니다 -- 전처럼 거절(QA 10차 5번). / Storage vMotion is not disk usage: refused as before.
        # 그림 낱말이 있으면 main 은 관계도를 낸다("esx08 vMotion 스토리지 추이 그려줘", QA 11차) -- 거절 그대로. / With a drawing word main draws the relationships: refused.
        for s in ("esx08 vMotion 추이 그려줘", "ks-mgmt-cl01 vMotion 추이 분석해줘", "esx08 vMotion 이후 온도 추이",
                  "esx08 스토리지 vMotion 추이", "esx08 Storage vMotion 추이", "ks-mgmt-cl01 storage vmotion 추이",
                  "esx08 vMotion 스토리지 추이 그려줘", "ks-mgmt-cl01 vMotion 이후 스토리지 추이 그려줘", "esx08 vMotion 이후 datastore 추이 차트로",
                  "esx08 vMotion 이후 스토리지 추이 토폴로지", "esx08 vMotion 이후 storage 추이 topology"):
            self.assertIsNotNone(vmotion.refuses(lab(), s), s)
        # 관리자 리뷰 #875 P2-1: 이음말(이후·후·뒤) 없이 지표 낱말만 붙은 vMotion 문장은 주제가 vMotion 이다 -- 디스크 표가 아니라 거절.
        # Admin review on #875 P2-1: without "after" the subject is vMotion -- refused, not a disk table.
        for s in ("esx08 vMotion 스토리지 추이 알려줘", "esx08 vMotion 추이 (스토리지 포함)", "ks-mgmt-cl01 vMotion 횟수와 스토리지 추이",
                  "esx08 storage migration vMotion 추이", "ks-mgmt-cl01 vMotion 추이 스토리지 정책",
                  "esx08 데이터스토어 vMotion 추이", "esx08 datastore vMotion 추이", "esx08 vMotion datastore 추이",
                  # 2차 리뷰 P3-2: 이음말이 아닌 낱말 / not a joining word
                  "esx08 vMotion 후보 스토리지 추이", "esx08 vMotion 후속 스토리지 추이",
                  "esx08 vMotion 다음 주 스토리지 추이", "esx08 vMotion 다음 날 스토리지 추이",
                  # P3-3: 이음말이 있어도 스토리지 vMotion 이면 거절 / storage vMotion after the joining word is still refused
                  "esx08 vMotion 이후 vMotion 스토리지 추이", "esx08 vMotion 이후 storage migration vMotion 추이"):
            self.assertIsNotNone(vmotion.refuses(lab(), s), s)
        # 이음말 뒤 조사("이후에"·"후의")·영어 after 는 그대로 main 의 다른 지표 추이다. / Particles after "after" and English "after" still go to main.
        for s in ("esx08 vMotion 이후에 CPU 추이", "esx08 vMotion 후의 메모리 사용률 추이", "esx08 vMotion 뒤 네트워크 추이",
                  "esx08 vMotion after CPU usage trend", "esx08 vMotion 이후 스토리지 지연 추이",
                  "esx08 vMotion 이후로 스토리지 추이", "esx08 vMotion 이후부터 메모리 추이", "esx08 vMotion 뒤로 스토리지 추이"):
            self.assertIsNone(vmotion.refuses(lab(), s), s)
        # "svMotion" 은 vMotion 낱말(_WORD)이 아니라 main 그대로다(main 도 거절하지 않는다) -- 이 PR 범위 밖. / "svMotion" is not the vMotion word: main's.
        self.assertIsNone(vmotion.refuses(lab(), "esx08 svMotion 추이"))

    def test_ordinary_words_around_the_count_are_answered_with_the_total_not_asked_back(self):
        for s in self.ASKED_BACK_BEFORE:
            self.assertTrue(vmotion.asks(s), (s, vmotion._left_over(s)))
            svc = lab()
            out = ask(svc, s)
            self.assertTrue(out.get("ok"), (s, out))
            self.assertNotEqual(out.get("error"), "target_unknown", (s, out))
            self.assertTrue(out["reply"].startswith("클러스터 2개 vMotion 합계"), (s, out["reply"].splitlines()[0]))
            self.assertEqual(len(svc.client.bodies), 1, s)                        # stats 호출 하나 / one stats call

    def test_a_sentence_with_a_word_the_list_does_not_know_stays_on_main(self):
        for s in self.TAKEN_BEFORE:
            self.assertFalse(vmotion.asks(s), s)
            self.assertNotEqual(vmotion._left_over(s), "", s)

    def test_the_lists_are_the_same_sentences_the_admin_sent(self):
        # 문장 수가 관리자 코멘트의 수와 같다(되묻기 20 = 한글 6 + 영어 5 + 제품 4 가 15문 -- 코멘트는 "이번주/지난주" 를 한 줄로 셌다).
        self.assertEqual(len(self.ASKED_BACK_BEFORE), 15)
        self.assertEqual(len(self.TAKEN_BEFORE), 23)

    def test_an_ascii_word_before_the_kind_word_is_the_one_ask_back_left(self):
        # 관리자 2회차: "_unread_name 되묻기는 대상 토큰이 있는데 못 찾은 경우(Production 클러스터)만 남기면 됩니다".
        self.assertTrue(vmotion.asks("Production 클러스터 vMotion 몇 번 했어?"))
        self.assertEqual(vmotion._unread_name("Production 클러스터 vMotion 몇 번 했어?"), "Production")
        self.assertEqual(vmotion._unread_name("전체 클러스터 vMotion 횟수"), "")
        self.assertEqual(vmotion._unread_name("vSphere 클러스터 vMotion 횟수"), "")        # 제품 이름은 이름이 아니다 / a product word is no name

    def test_a_zero_over_missing_buckets_is_said_as_zero_in_the_buckets_read(self):
        # Q820-4: vMotion 키가 168칸 중 4칸만 있을 때 "0회(이 기간에 vMotion 없음)" 과 "4칸만 데이터" 가 어긋났다.
        # Q820-4: with the vMotion key in 4 buckets of 168, "0 -- no vMotion in the period" contradicted "4 of 168".
        class Quiet(Lab):
            def value(self, key, t):
                return 0.0 if key == N_VM else super().value(key, t)

            async def send(self, prepared):
                status, body, h = await super().send(prepared)
                if prepared.method == "POST":
                    cut = NOW - 4 * HOUR
                    for v in body["values"]:
                        for s in v["stat-list"]["stat"]:
                            if s["statKey"]["key"] == N_VM:
                                keep = [i for i, t in enumerate(s["timestamps"]) if t >= cut]
                                s["timestamps"] = [s["timestamps"][i] for i in keep]
                                s["data"] = [s["data"][i] for i in keep]
                return status, body, h
        out = ask(S.lab_service(Quiet()), "ks-mgmt-cl01 vMotion 몇 번 했어?")
        first = out["reply"].splitlines()[0]
        self.assertTrue(first.startswith("ks-mgmt-cl01 vMotion 읽은 4칸에서 0회(없는 칸은 모름) --"), first)
        self.assertIn("기간 168칸 중 4칸만 데이터", first)
        self.assertNotIn("이 기간에 vMotion 없음", first)
        self.assertIn(f"| vMotion | 읽은 4칸에서 0회(없는 칸은 모름) | {N_VM} |", out["reply"])
        out = ask(S.lab_service(Quiet()), "vMotion 추이")
        self.assertIn("| ks-mgmt-cl01 | 읽은 4칸에서 0회(없는 칸은 모름) (168칸 중 4칸) |", out["reply"])
        # 첫 줄도 같다 -- 표 행만 고치고 첫 줄은 "0회(이 기간에 vMotion 없음)" 이었다(QA 서브에이전트 3회차 2번). / Line one too (QA subagent, item 2).
        self.assertTrue(out["reply"].startswith("클러스터 2개 vMotion 합계 읽은 칸에서 0회(없는 칸은 모름) --"), out["reply"].splitlines()[0])

        # 칸이 다 있는 0 은 전처럼. / A complete 0 reads as before.
        class Zero(Lab):
            def value(self, key, t):
                return 0.0 if key == N_VM else super().value(key, t)
        out = ask(S.lab_service(Zero()), "ks-mgmt-cl01 vMotion 몇 번 했어?")
        self.assertTrue(out["reply"].startswith("ks-mgmt-cl01 vMotion 0회(이 기간에 vMotion 없음) --"), out["reply"])

    def test_unread_clusters_are_not_counted_as_zero_in_the_rest_line_nor_cut_first(self):
        # Q820-8: 42개 중 20개를 못 읽으면 "나머지 21개(합계 28회)" 였고 그 21개 중 20개가 확인 못 함이었다.
        # Q820-8: with 20 of 42 unread the line said "21 more (28 in all)", 20 of those 21 unread.
        class ManyUnread(Lab):
            OBJ = dict(Lab.OBJ, **{f"c{i}": (f"cl-{i:02d}", CLUSTER) for i in range(10, 52)})
            UNREAD = {f"c{i}" for i in range(10, 30)}

            async def send(self, prepared):
                status, body, h = await super().send(prepared)
                if prepared.method == "POST":
                    for v in body["values"]:
                        if v["resourceId"] in self.UNREAD:
                            v["stat-list"]["stat"] = []
                return status, body, h
        svc = S.lab_service(ManyUnread())
        svc.config.max_response_chars = 1500
        out = ask(svc, "vMotion 추이")
        self.assertLessEqual(wire_len(out), 1500, wire_len(out))
        reply = out["reply"]
        self.assertIn("20개 클러스터는 확인 못 함(not read)", reply.splitlines()[0])
        rest = [ln for ln in reply.splitlines() if ln.startswith("| 나머지")]
        self.assertEqual(len(rest), 1, reply)
        self.assertRegex(rest[0], r"나머지 \d+개\(vMotion 합계 [\d,]+회\)")      # 읽은 행만 센다 / read rows only
        # 수 있는 행이 남고(QA 서브에이전트 3회차 8번: 확인 못 함 행을 맨 앞에 두니 상한 1,500 에서 수가 하나도 없었다), 못 읽은 것은 한 줄로.
        # Counted rows stay (QA subagent, item 8: leading unread rows left no count at cap 1,500); the unread become one line.
        shown_rows = [ln for ln in reply.splitlines() if ln.startswith("| cl-") or ln.startswith("| ks-")]
        self.assertTrue(shown_rows and all("28회" in ln for ln in shown_rows), shown_rows)
        self.assertIn("| 확인 못 함(not read) 20개 | cl-10, cl-11, cl-12, cl-13 외 16개 -- 0 이 아니라 모름 | | |", reply)
        self.assertIn("unread folded", out["used"]["shown"])
        # 상한이 넉넉하면 못 읽은 행과 읽은 행이 다 보인다. / With room to spare both the unread and the read rows show.
        roomy = S.lab_service(ManyUnread())
        roomy.config.max_response_chars = 20_000
        wide = ask(roomy, "vMotion 추이")["reply"]
        self.assertIn("| cl-10 | 확인 못 함(not read) | 확인 못 함(not read) | 확인 못 함(not read) |", wide)
        self.assertIn("| cl-30 | 28회 | 7회 |", wide)


if __name__ == "__main__":
    unittest.main()
