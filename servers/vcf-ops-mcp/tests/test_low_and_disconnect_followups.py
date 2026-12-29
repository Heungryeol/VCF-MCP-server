"""#956 O-58 와 #1124 QA 3회차 P3 의 후속 -- 낮은 쪽 순위의 다른 말씨, 끊김 알림의 방법·정의 꼬리, 말줄임 B.

O-58: "메모리 적게 쓰는 VM 5개" 는 되묻기, "CPU 사용율 낮은 VM 5개"·"CPU 사용률 낮은 5개 VM" 은 카탈로그의 이름·상태 목록,
"CPU 사용률은 낮은 VM 5개" 는 no route 였다 -- 같은 하위 순위다.
#1124 P3-1: "알림은 어떻게 끄면 되나요?"·"정의 좀 알려줘"·"임계치 몇이야?"·"무시해도 되죠?" 가 그 호스트의 끊김 표였다.
#1124 P3-2: "… 아니고 esx09 쪽은?"·"esx09 서버는?" 가 no_match 였다(말줄임인데 조사만 받았다).

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_low_and_disconnect_followups
"""
import asyncio
import unittest

import test_scope_trend as T
import test_smoke as S
from product_mcp import paging
from product_mcp.tools import ToolService


def low(q, mem=None):
    lab = T.Lab()
    if mem:
        lab.latest["mem|usage_average"] = dict(mem)
    paging.clear()
    return T.ask(T.service(lab), q)


class TestTheLowSideSaidAnotherWay958(unittest.TestCase):
    MEM = {"v1": 50.0, "v2": 10.0, "v3": 30.0, "v7": 5.0}
    LOW_UNREAD_DETAIL = ("the sentence says the low side (낮은/적은/적게) but no ascending ranking was read; refusing to "
                         "answer with the top or with a catalogue table.")
    LOW_UNREAD_REPLY = ("낮은 쪽을 물으신 것으로 보이는데 이 문장 꼴에서는 방향을 읽지 못했습니다 -- 높은 쪽 표로 대신 답하지 않았습니다. "
                        "낮은 쪽 순위는 '하위' 나 '가장 낮은' 으로(예: \"어제 CPU 사용률 하위 5개 VM\", \"메모리 사용률 가장 낮은 호스트 "
                        "3대\"), 한 대상의 값은 그 이름 뒤에 기간과 지표를 붙여(이름 + 지난 24시간 CPU 사용률) 다시 물어봐 주세요.")

    def test_each_wording_is_the_bottom_ranking(self):
        for q in ("CPU 사용율 낮은 VM 5개", "CPU 사용률은 낮은 VM 5개", "CPU 사용률 낮은 5개 VM", "CPU 사용률이 낮은 3개 VM 보여줘"):
            with self.subTest(q=q):
                reply = str(low(q).get("reply"))
                self.assertIn("VM CPU 사용률 현재(current) 하위", reply)
                rows = [ln for ln in reply.splitlines() if ln.startswith("| ") and "---" not in ln][1:]
                self.assertTrue(rows[0].startswith("| bvx-mcp |"), rows)          # 1.4 %, the lowest, first

    def test_memory_used_little_is_the_bottom_by_memory(self):
        for q in ("메모리 적게 쓰는 VM 5개", "메모리를 적게 쓰는 VM 3개 보여줘", "메모리 사용율 낮은 VM 2개"):
            with self.subTest(q=q):
                reply = str(low(q, self.MEM).get("reply"))
                self.assertIn("VM 메모리 사용률 현재(current) 하위", reply)
                rows = [ln for ln in reply.splitlines() if ln.startswith("| ") and "---" not in ln][1:]
                self.assertEqual([r.split(" | ")[0][2:] for r in rows[:2]], ["prod-db", "bvx-mcp"])     # 5 %, then 10 %
        svc = T.service(T.Lab())
        self.assertEqual(svc._detect_stat_key("메모리 적게 쓰는 VM 5개"), "mem|usage_average")
        # The appended metric argument must agree with the metric said.
        self.assertTrue(svc._says_low_only("메모리 적게 쓰는 VM 5개 memory"))
        self.assertFalse(svc._says_low_only("메모리 적게 쓰는 VM 5개 cpu"))

    def test_what_stays_as_it_was(self):
        svc = T.service(T.Lab())
        # A cluster head is still asked back (#963), and the tail after the kind is still closed (#966 r3) but for the
        # yes/no "있어?". Manager decision 12-22 (#956 O-58): a period head was asked back here too ("어제 CPU 사용률 낮은 VM
        # 5개", "어제 메모리 적게 쓰는 VM 5개", "어제 CPU 사용률 낮은 5개 VM", "지난 7일 CPU 사용율 낮은 호스트 2대") and is the
        # window's ascending ranking now (test_low_period_o58_1222).
        # 12-24 (#956 O-58): "사용률 낮은" under a cluster head ranks that cluster, as "높은" does; "적게 쓰는" is still asked back.
        for q in ("ks-mgmt-cl01 클러스터에서 CPU 사용률 낮은 VM 5개", "ks-mgmt-cl01 클러스터에서 CPU 사용률 낮은 5개 VM"):
            with self.subTest(q=q):
                self.assertRegex(str(low(q).get("reply")), r"^ks-mgmt-cl01 의 VM .*하위")
        self.assertNotIn("낮은 쪽을 물으신", str(low("ks-mgmt-cl01 클러스터에서 메모리 사용률 낮은 호스트 3대")))
        for q in ("ks-mgmt-cl01 클러스터에서 메모리 적게 쓰는 VM 5개", "ks-mgmt-cl01 클러스터에서 메모리 적게 쓰는 호스트 3대"):
            with self.subTest(q=q):
                self.assertIn("낮은 쪽을 물으신", str(low(q).get("suggested_reply")))
        # The particle 은·는 under a head (QA r13 R13-2): _LOW_SAID takes the same particle slot as _LOW_ONLY,
        # so the headed sentence is asked back like its bare twin instead of leaking into a descending table.
        # 머리 + 은·는 꼴도 되묻기 -- _LOW_SAID 의 조사 칸이 _LOW_ONLY 와 같아서다. (때 머리는 12-22 부터 순위다.)
        # The guard is held on a name that does not narrow: a real cluster ranks since 12-24.
        for q in ("nosuch-cl77 클러스터에서 CPU 사용률은 낮은 VM 5개", "nosuch-cl77 클러스터에서 CPU 사용률은 낮은 VM 5개 알려줘"):
            with self.subTest(q=q):
                self.assertTrue(svc._low_side_unread(q))
                self.assertEqual(low(q), {"error": "no_match", "detail": self.LOW_UNREAD_DETAIL,
                                          "suggested_reply": self.LOW_UNREAD_REPLY})
        for q in ("지난주 CPU 사용률은 낮은 VM 5개", "어제 CPU 사용률은 낮은 VM 5개 알려줘"):
            with self.subTest(q=q):
                self.assertFalse(svc._ranking_count(q)[1])
        # "CPU 적게 쓰는 VM 5개 있어?" stood on the list below until 12-22: the yes/no tail is in the shape now.
        self.assertTrue(svc._says_low_only("CPU 적게 쓰는 VM 5개 있어?"))
        for q in ("CPU 사용률 낮은 VM 가", "esx08 은 CPU 사용률 낮은 호스트?", "CPU 사용률은 낮은데 왜 느려?",
                  "메모리 적은 VM 5개", "CPU 사용률 낮은 5개 VM 메모리", "CPU 사용율 낮은지 확인"):
            with self.subTest(q=q):
                self.assertFalse(svc._says_low_only(q))


def disc(q):
    """(went to the disconnect table, the first line) for the 158 sentence fake test_smoke uses."""
    d = S.DisconnectClient
    lost = [d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S, d.S + 600_000, "h8"),
            d._alert(None, "Host has lost connection to vCenter Server", "CRITICAL", d.S - 86400_000, d.S - 86000_000, "h9")]
    hosts = [{"id": "h8", "name": "esx08.rainbow.lab"}, {"id": "h9", "name": "esx09.rainbow.lab"}]
    svc = S.TestHostDisconnectGivesCircumstancesNotACause()._leaky(lost, hosts=hosts, cap=2000)
    paging.clear()
    out = asyncio.run(svc.query(request=q)) or {}
    rep = str(out.get("reply") or out.get("suggested_reply") or out.get("error") or "")
    return "vCenter disconnect" in rep, rep.splitlines()[0] if rep else ""


class TestTheHowToTailIsOneShapeForEveryVerb1124(unittest.TestCase):
    BLOCKED = ("알림은 어떻게 끄면 되나요?", "알림 정의 좀 알려줘", "알림 임계치 몇이야?", "알림 무시해도 되죠?",
               "알림 어떻게 막으면 될까요?", "알림 바꿔야 되나요?", "알림 꺼도 괜찮을까요?", "알림 어디서 보면 되죠?",
               "알림 심각도가 어떻게 돼?", "알림 설정 좀 보여줘", "알림 없애려면?", "알림 어떻게 꺼?", "알림 정의가 뭐야?")
    FACTS = ("알림 어떻게 됐어?", "알림 어떻게 처리됐어?", "알림 무시했어?", "알림 설정된 임계치 넘었어?", "알림 기준 시각 알려줘",
             "알림 정의상 몇 분 끊긴 거야?", "알림 끄고 나서 다시 떴어?", "알림 몇 번 떴어?", "알림 확인해줘", "알림 해제됐어?",
             "알림 임계치 몇 번 넘었어?", "알림 좀 보여줘")

    def test_how_to_and_definition_tails_leave_the_disconnect_table(self):
        for tail in self.BLOCKED:
            with self.subTest(tail=tail):
                self.assertFalse(disc("esx08 not responding " + tail)[0])
                self.assertTrue(ToolService._ALERT_NOT_FACT_TAIL.fullmatch(" ".join(tail.split()[1:]).lower()))

    def test_fact_tails_keep_the_disconnect_table(self):
        for tail in self.FACTS:
            with self.subTest(tail=tail):
                self.assertTrue(disc("esx08 not responding " + tail)[0])


class TestAPointingNounIsStillAnEllipsis1124(unittest.TestCase):
    def test_b_with_only_a_pointing_noun_asks_as_question_of_b(self):
        for b in ("esx09 쪽은?", "esx09 서버는?", "esx09 거는?", "esx09 호스트는?", "esx09 경우는?"):
            with self.subTest(b=b):
                went, line = disc("esx08 not responding 알림 몇 번 떴어? 아니고 " + b)
                self.assertTrue(went, line)
                self.assertTrue(line.startswith("esx09.rainbow.lab"), line)
        went, line = disc("esx09 not responding 알림 몇 번 떴어? esx09 아니고 esx08 말이야")
        self.assertTrue(went and line.startswith("esx08.rainbow.lab"), line)

    def test_b_with_a_question_word_is_not_an_ellipsis(self):
        for b in ("esx09 CPU 는?", "esx09 은 괜찮아?", "esx09 서버들은?", "esx09 노드 상태는?", "esx09 거기는?"):
            with self.subTest(b=b):
                self.assertFalse(ToolService._names_only_hosts(b))
        for b in ("esx09 쪽은?", "esx09 서버는?", "esx09.rainbow.lab 경우는?", "esx08 말이야", "esx09 랑 esx10 서버는?"):
            with self.subTest(b=b):
                self.assertTrue(ToolService._names_only_hosts(b))


if __name__ == "__main__":
    unittest.main()
