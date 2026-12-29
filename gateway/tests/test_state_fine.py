"""Two answers about "상태" (statefine.py, the admin's decisions 2026-11-22), on the real products.

G-65: "인프라 상태 괜찮아?" is a yes/no question. Its answer is the main-issues summary with the verdict as the first line --
"모두 정상입니다" only when every product asked was read and said zero; with several infrastructures, one line each.
G-67: "vMotion 이후 상태 어때?" names a product word that is not the subject of "상태": asked back, nothing read; the chips,
pressed, answer.

Both labs are test_issues': Lab (one infrastructure: vCenter, Operations, Logs) and Estate (the admin's three -- the VCF
behind the mounted products, legacy ks-vcs7 and ks-vcs8 behind the fleet router), every product's code real.
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first
import test_incident as TI                                                        # noqa: E402
import test_issues as TS                                                          # noqa: E402

from brcm_mcp import issues, statefine                                            # noqa: E402
from brcm_mcp.handover import asks_for_issues, issues_pick, issues_with_action, pre_route   # noqa: E402

SDDC, VCS7, VCS8 = TS.SDDC, TS.VCS7, TS.VCS8
MOUNTED = TS.MOUNTED
# How long a read is waited for here: a product that hangs sleeps 30 s, so this ends it, and one that answers has to make it. At 0.5 s a busy
# runner cut off reads that would have answered, and the first line named another product as not read.
HELD = 3.0
FINE = "인프라 상태 괜찮아?"
TOOLS = ("ops_query", "vcenter_query", "logs_query")


async def _no_alarms():
    return []


def quiet(make, **kw):
    """A lab whose Operations has no ACTIVE alert and whose vCenters (the mounted one and the legacy copies) no
    triggered alarm. The legacy copies take their alarm reader when built, so the class is patched while they are."""
    with mock.patch.object(TI, "OPS_ALERTS", []), mock.patch.object(TI.VC_DEMO.Vim, "collect_triggered_alarms",
                                                                     lambda self: _no_alarms()):
        lab = make(**kw)
    lab.vc_svc.vim.collect_triggered_alarms = _no_alarms
    return lab


class Case(TS.EstateCase):
    """The estate's environment; one infrastructure when `one()` is used (nothing registered in the fleet)."""

    def one(self, **kw):
        from brcm_mcp import infra
        from brcm_mcp import targets as T
        infra.configure([])
        T.configure([])
        return TS.Lab(**kw)

    def first(self, out):
        return TS.product_first(out.get("reply") or "").split("\n")[0]

    def said(self, out):
        """The product's first line, of a reply or a headline."""
        return TS.product_first(str(out.get("reply") or out.get("headline") or out.get("error") or "")).split("\n")[0]


# ------------------------------------------------------------------ G-65, one infrastructure
class TestIsItFineOnOneInfrastructure(Case):

    def test_alerts_open_say_not_fine_first_and_the_summary_follows(self):
        lab = self.one()
        out = lab.ask("ops_query", "상태 괜찮아?")
        self.assertEqual(out["used"]["source"], "gateway-issues")
        self.assertEqual(self.first(out), "정상이 아닌 것이 있습니다 — Operations 진행 중 알림 10건(CRITICAL 3) · vCenter 트리거된 "
                                          "알람 2건(red 1). 아래는 주요 이슈 정리입니다.")
        reply = out["reply"]
        self.assertEqual(reply.split("\n")[1], "VCF 인프라 주요 이슈 -- Operations 진행 중 알림 + 지난 7일 로그 + vCenter 트리거된 "
                                               "알람을 한 번에 읽은 답입니다.")
        for head in ("1. 진행 중 알림(Operations)", "2. 지난 7일 로그(Logs)", "3. vCenter 알람(트리거됨)", "4. 겹치는 대상"):
            self.assertIn(head, reply)
        self.assertNotIn("모두 정상", reply)
        self.assertIn("esx11.rainbow.lab 왜 문제야?", out["next"])        # the briefing's way on stays
        self.assertLessEqual(issues.wire_len(out), 2800)

    def test_the_verdict_reads_nothing_the_summary_does_not(self):
        on = self.one()
        on.ask("ops_query", "상태 괜찮아?")
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_FINE": "off"}):
            off = self.one()
            off.ask("ops_query", "상태 괜찮아?")
        self.assertEqual(sorted(on.calls), sorted(off.calls))
        self.assertEqual(len(on.calls), 7)          # the password question (12-16) is the summary's too

    def test_nothing_open_says_all_fine_with_what_was_looked_at(self):
        lab = quiet(self.one)
        for q in ("상태 괜찮아?", "전체 상태 좋아?", "인프라 상태 정상이야?"):
            with self.subTest(q=q):
                out = lab.ask("ops_query", q)
                self.assertEqual(self.first(out), "모두 정상입니다 — Operations 진행 중 알림 0건 · vCenter 트리거된 알람 0건(지금 값, "
                                                  "로그 패턴은 판정에 넣지 않음). 아래는 같은 것을 읽은 정리입니다.")
                # The log patterns are not the verdict, and stay in the briefing.
                self.assertIn("2. 지난 7일 로그(Logs)", out["reply"])
                self.assertIn("GPU 가 PCIe 버스에서 떨어짐", out["reply"])

    def test_a_product_not_read_is_never_fine(self):
        cases = (
            # (lab, the first line)
            (dict(ops="down"), "확인하지 못한 것이 있어 정상이라고 말할 수 없습니다 — 읽지 못한 것: Operations 진행 중 알림(조회가 실패해 "
                               "읽지 못함); 읽은 것: vCenter 트리거된 알람 0건. 아래는 읽은 것의 정리입니다."),
            (dict(ops="hang"), "확인하지 못한 것이 있어 정상이라고 말할 수 없습니다 — 읽지 못한 것: Operations 진행 중 알림(제때 답하지 "
                               "않아 읽지 못함); 읽은 것: vCenter 트리거된 알람 0건. 아래는 읽은 것의 정리입니다."),
            (dict(vc="down"), "확인하지 못한 것이 있어 정상이라고 말할 수 없습니다 — 읽지 못한 것: vCenter 트리거된 알람(조회가 실패해 "
                              "읽지 못함); 읽은 것: Operations 진행 중 알림 0건. 아래는 읽은 것의 정리입니다."),
        )
        for how, line in cases:
            with self.subTest(how=how), mock.patch.object(issues, "CALL_TIMEOUT", HELD):
                out = quiet(self.one, **how).ask("ops_query", "상태 괜찮아?")
                self.assertEqual(self.first(out), line)
                self.assertNotIn("모두 정상", out["reply"])

    def test_something_open_beside_a_product_not_read_is_not_fine(self):
        out = self.one(ops="down").ask("ops_query", "상태 괜찮아?")
        self.assertEqual(self.first(out), "정상이 아닌 것이 있습니다 — vCenter 트리거된 알람 2건(red 1); 읽지 못한 것: Operations 진행 중 "
                                          "알림(조회가 실패해 읽지 못함). 아래는 주요 이슈 정리입니다.")

    def test_the_switch_off_is_the_summary_as_it_was(self):
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_FINE": "off"}):
            out = self.one().ask("ops_query", "상태 괜찮아?")
        self.assertTrue(out["reply"].startswith("VCF 인프라 주요 이슈 -- "))
        self.assertEqual(TS.still(out["reply"]), TS.still(self.one().ask("ops_query", "상태 어때?")["reply"]))

    def test_how_is_it_keeps_the_summary_without_a_verdict(self):
        for q in ("상태 어때?", "인프라 상태 어떤지 알려줘", "주요 이슈 정리해줘"):
            with self.subTest(q=q):
                out = self.one().ask("ops_query", q)
                self.assertTrue(out["reply"].startswith("VCF 인프라 주요 이슈 -- "), out["reply"][:80])

    def test_every_tool_gives_the_verdict(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                self.assertTrue(self.first(self.one().ask(tool, FINE)).startswith("정상이 아닌 것이 있습니다 — "))

    def test_under_every_cap_the_verdict_stays_first(self):
        for cap in (1000, 1500, 2000, 2800):
            with self.subTest(cap=cap), mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": str(cap)}):
                out = self.one().ask("ops_query", "상태 괜찮아?")
                plain = self.one().ask("ops_query", "상태 어때?")
                self.assertTrue(self.first(out).startswith("정상이 아닌 것이 있습니다 — "), out["reply"][:80])
                # Past every size the summary sends its smallest shape (1,000 is under it, as on #780): the verdict adds
                # its short form only.
                if issues.wire_len(plain) <= cap:
                    self.assertLessEqual(issues.wire_len(out), cap)
                else:
                    self.assertNotIn("아래는", self.first(out))
                    self.assertLessEqual(issues.wire_len(out), issues.wire_len(plain) + 120)


# ------------------------------------------------------------------ G-65, three infrastructures
class TestIsItFineOnTheEstate(Case):

    def test_one_line_an_infrastructure_in_five_calls(self):
        lab = TS.Estate()
        out = lab.ask("ops_query", FINE)
        self.assertEqual(out["used"]["source"], statefine.FINE_SOURCE)
        self.assertEqual(out["reply"].split("\n"), [
            f"등록된 인프라 3개 중 3개에 정상이 아닌 것이 있습니다: {SDDC}, {VCS7}, {VCS8}.",
            f"- {SDDC}: 정상 아님 — Operations 진행 중 알림 10건(CRITICAL 3) · vCenter 트리거된 알람 2건(red 1)",
            f"- {VCS7}: 정상 아님 — vCenter 트리거된 알람 2건(red 1)",
            f"- {VCS8}: 정상 아님 — vCenter 트리거된 알람 2건(red 1)"])
        self.assertEqual(out["next"], [f"{n} 주요 이슈 정리해줘" for n in (SDDC, VCS7, VCS8)])
        # The VCF: Operations' list and vCenter's alarms; each legacy vCenter: its alarms, through its own copy. Operations
        # is asked its by-object list last, an answer it shows whole, so its "나머지" is no list the user never saw.
        self.assertEqual(sorted(lab.calls), [("ops_query", "진행 중 알림 대상별로 보여줘", ""), ("ops_query", "현재 인프라 주요 이슈", ""),
                                             ("vcenter_query", "vCenter 트리거된 알람 보여줘", "")])
        self.assertEqual([c[1] for c in lab.calls if c[0] == "ops_query"], ["현재 인프라 주요 이슈", "진행 중 알림 대상별로 보여줘"])
        self.assertEqual(lab.vc7.calls, [("vCenter 트리거된 알람 보여줘", "")])
        self.assertEqual(lab.vc8.calls, [("vCenter 트리거된 알람 보여줘", "")])
        self.assertEqual(out["used"]["verdict"], statefine.NOT_FINE)
        self.assertNotIn("ops_alerts", out["used"]["read"])          # "나머지" is not Operations' list the user never saw
        self.assertLessEqual(issues.wire_len(out), 2800)

    def test_the_chips_answer_for_that_infrastructure(self):
        lab = TS.Estate()
        chips = lab.ask("ops_query", FINE)["next"]
        self.assertTrue(lab.ask("ops_query", chips[0])["reply"].startswith(f"{SDDC} 인프라 주요 이슈 -- "))
        self.assertTrue(lab.ask("ops_query", chips[1])["reply"].startswith(f"{VCS7} 인프라의 주요 이슈 — "))

    def test_all_quiet_is_all_fine(self):
        lab = quiet(TS.Estate)
        out = lab.ask("vcenter_query", FINE)
        # The legacy vCenters have no Operations: what was seen is zero, and the first sentence says what was seen of which
        # -- never "모두 정상" over a product not looked at (review R783-6).
        # The "cannot say" first: "읽은 것은 모두 0건입니다" at the head is what a small model copies as "모두 정상" (R783r2-4).
        self.assertEqual(out["reply"].split("\n"), [
            f"모두 정상인지는 말할 수 없습니다 — {VCS7}, {VCS8} 은 Operations 에 연결돼 있지 않아 vCenter 트리거된 알람만 봤습니다. "
            f"읽은 것은 모두 0건입니다 — {SDDC}: Operations 진행 중 알림·vCenter 트리거된 알람(로그 패턴은 판정에 넣지 않음).",
            f"- {SDDC}: 정상 — Operations 진행 중 알림 0건 · vCenter 트리거된 알람 0건",
            f"- {VCS7}: vCenter 트리거된 알람만 확인 — vCenter 트리거된 알람 0건, Operations 는 이 인프라에 연결돼 있지 않아 보지 않음",
            f"- {VCS8}: vCenter 트리거된 알람만 확인 — vCenter 트리거된 알람 0건, Operations 는 이 인프라에 연결돼 있지 않아 보지 않음"])
        self.assertNotIn("모두 정상입니다", out["reply"])     # "모두 정상인지는 말할 수 없습니다" is the opposite
        # Nothing to analyse, so no question of its own -- the starting ones (starter.py), never an analysis chip.
        self.assertEqual(out["next"], ["VM 목록 보여줘", "데이터스토어 목록 보여줘", "호스트 목록 보여줘"])     # asked of vcenter_query
        self.assertEqual(out["used"]["verdict"], statefine.PARTIAL)
        self.assertEqual(out["used"]["infrastructures"], {SDDC: statefine.FINE, VCS7: statefine.PARTIAL,
                                                          VCS8: statefine.PARTIAL})

    def test_a_workload_domain_with_no_account_is_a_vcenter_not_read(self):
        out = quiet(TS.Estate, legacy=("ks-vcs7",), workload=None).ask("ops_query", FINE)
        # A workload domain with no account is a vCenter not read: not all fine.
        self.assertTrue(out["reply"].startswith(f"확인하지 못한 인프라가 있어 모두 정상이라고 말할 수 없습니다 — 확인 못 함 1개: {SDDC}. "
                                                "확인하지 못한 vCenter 1대: ks-wld01-vc01."), out["reply"])
        self.assertIn("vCenter(ks-wld01-vc01) 트리거된 알람(연결 안 됨(계정 없음))", out["reply"])

    def test_an_infrastructure_not_read_is_not_fine_and_says_so(self):
        lab = quiet(TS.Estate, broken=RuntimeError("vCenter unreachable"))
        out = lab.ask("ops_query", FINE)
        lines = out["reply"].split("\n")
        self.assertEqual(lines[0], f"확인하지 못한 인프라가 있어 모두 정상이라고 말할 수 없습니다 — 확인 못 함 1개: {VCS7}.")
        self.assertIn(f"- {VCS7}: 확인 못 함 — vCenter 트리거된 알람(", out["reply"])
        self.assertIn(f"- {SDDC}: 정상 — ", out["reply"])
        self.assertNotIn("모두 정상입니다", out["reply"])
        self.assertEqual(out["next"], [f"{VCS7} 주요 이슈 정리해줘"])

    def test_operations_down_leaves_the_vcf_not_confirmed(self):
        with mock.patch.object(issues, "CALL_TIMEOUT", HELD):
            out = quiet(TS.Estate, ops="hang").ask("ops_query", FINE)
        self.assertIn(f"- {SDDC}: 확인 못 함 — Operations 진행 중 알림(제때 답하지 않아 읽지 못함)", out["reply"])
        self.assertTrue(out["reply"].startswith("확인하지 못한 인프라가 있어 "))

    def test_a_kind_said_is_that_infrastructures_summary_with_the_verdict(self):
        out = TS.Estate().ask("ops_query", "VCF 인프라 상태 괜찮아?")
        self.assertEqual(out["used"]["source"], "gateway-issues")
        lines = out["reply"].split("\n")
        self.assertEqual(lines[0], f"{SDDC} 인프라: 정상이 아닌 것이 있습니다 — Operations 진행 중 알림 10건(CRITICAL 3) · vCenter "
                                   "트리거된 알람 2건(red 1). 아래는 주요 이슈 정리입니다.")
        self.assertTrue(lines[1].startswith(f"{SDDC} 인프라 주요 이슈 -- "))

    def test_how_is_it_still_asks_which_infrastructure(self):
        for q in ("상태 어때?", "주요 이슈 정리해줘", "인프라 상태 어떤지 알려줘"):
            with self.subTest(q=q):
                self.is_question(TS.Estate().ask("ops_query", q))

    def test_the_switch_off_asks_which_infrastructure(self):
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_FINE": "off"}):
            lab = TS.Estate()
            self.is_question(lab.ask("ops_query", FINE))
        self.assertEqual(lab.calls, [])

    def test_under_the_cap_the_first_sentence_stays(self):
        for cap in (300, 500, 800, 1200):
            with self.subTest(cap=cap), mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": str(cap)}):
                out = TS.Estate().ask("ops_query", FINE)
                self.assertTrue(out["reply"].startswith("등록된 인프라 3개 중 3개에 정상이 아닌 것이 있습니다"))
                self.assertLessEqual(issues.wire_len(out), max(cap, issues.wire_len(dict(out, next=[]))))


# ------------------------------------------------------------------ G-67
ASKED = ("vMotion 이후 상태 어때?", "컨트롤러 교체 후 상태 어때?", "DNS 바꾼 뒤 상태 어때?", "스냅샷 다 지웠는데 상태 어때?",
         "전원 켜고 나서 상태 어때?", "재연결 이후 상태 어때?", "에이전트 배포 끝났는데 상태 어때?", "관리 계정 기준 상태 어때?",
         "온도 높았던 날 이후 상태 어때?", "DRS 끄고 나서 상태 어때?", "NTP 서버 바꾼 다음 상태 어떤지 알려줘",
         "지금 연결 끊긴 거 없이 상태 어때?", "업링크 하나 뺐는데 상태 어때?", "tools 업데이트 끝났는데 상태 어때?",
         "계정 잠김 풀었는데 이제 상태 어때?", "HA 페일오버 이후 상태 어때?", "스냅샷 지우고 나서 상태 어떤지 봐줘",
         "동기화 끝나고 상태 어때?", "센서 경고 뜬 뒤로 상태 어때?", "vMotion이후 상태 어때?", "오퍼레이션 화면에서 보면 상태 어때?",
         "DNS 바꾼 다음에 지금 상태 어떻게 돼?")
# The subject right before "상태", the summary's own sentences, a name, an estate word, a how-to, a product subject of the
# summary's list, the rest: each answers as on #780.
KEPT = ("vMotion 상태 어때?", "스냅샷 상태가 어때?", "DRS 의 상태 어때?", "HA 상태 어때?", "NTP 상태는 어떤지", "연결성 상태 어떤지",
        "vMotion상태 어때?", "상태 어때?", "인프라 상태 어때?", "vMotion 이후 인프라 상태 어떤지 알려줘", "tools 말고 인프라 상태 어때?",
        "호스트 상태 어때?", "esx11 상태 어때?", "VM 상태 어때", "vSAN 상태 어때?", "NSX 상태 어때?", "vMotion 이후 호스트 상태 어때?",
        "vMotion 이후 상태 어떻게 확인해?", "ks-vcs7 vMotion 이후 상태 어때?", "나머지 보여줘", "주요 이슈 정리해줘",
        "인프라 상태 괜찮아?", "스냅샷 상태 괜찮아?", "vMotion 이후 문제 있어?", "vMotion 이후 esx11 느려진 뒤 상태 어때?",
        "환경 상태 어때? vMotion 끝났는데", "vMotion 이후 클러스터 상태 어때?", "스냅샷 지운 뒤 데이터스토어 상태 어때?",
        "인프라 하드웨어 쪽까지 상태 어떤지 봐줘", "팬 소리 나던데 상태 어때?", "에이전트가 보기에 상태 어때?")
# Review R783-2..4: the product word beside "상태" (written together, a device number) or with a noun of its own -- what the
# product answered on d034fa3, and not asked back now.
R783_KEPT = ("스냅샷상태 어때?", "vmnic0 상태 어때?", "vmk0 상태 어때?", "업링크상태 어때?", "연결상태 어때?", "전원상태 어떤지",
             "동기화상태 어때?", "vmk1 상태 어때?", "uplink1 상태 어때?", "업링크1 상태 어때?", "HA 구성 상태 어때?",
             "업링크 이중화 상태 어때?", "스냅샷 쪽 상태 어때?", "스냅샷 정리 상태 어때?", "HA 기능 상태 어때?", "vmnic 링크 상태 어때?",
             "NTP 서버 상태 어때?", "DRS 설정 상태 어때?", "EVC 모드 상태 어때?", "복제 진행 상태 어때?", "tools 설치 상태 어때?",
             "Tools 버전 상태 어때?", "계정 잠금 상태 어때?", "전원 공급 장치 상태 어때?", "인증 계정 상태 어때?")


class TestTheStateOfWhat(Case):

    def test_a_product_word_beside_the_state_asks_what_and_reads_nothing(self):
        for q in ASKED:
            for tool in TOOLS:
                with self.subTest(q=q, tool=tool):
                    self.assertEqual(pre_route(tool, q, {}, None, MOUNTED), [(statefine.ROUTE, "the state of what")])
        lab = TS.Estate()
        for q in ASKED[:4]:
            for tool in TOOLS:
                with self.subTest(q=q, tool=tool):
                    lab.forget()
                    out = lab.ask(tool, q)
                    self.assertEqual(out["used"], {"source": statefine.ASK_SOURCE, "view": "question"})
                    self.assertEqual(out["reply"], statefine.ASK_REPLY)
                    self.assertIn("nothing was looked up", out["note"])
                    self.assertEqual(lab.calls + lab.vc7.calls + lab.vc8.calls, [])

    def test_the_chips_are_each_infrastructures_summary_then_the_words_question(self):
        lab = TS.Estate()
        summaries = [f"{n} 주요 이슈 정리해줘" for n in (SDDC, VCS7, VCS8)]
        self.assertEqual(lab.ask("ops_query", "vMotion 이후 상태 어때?")["next"],
                         summaries + ["호스트별 vMotion VMkernel MTU 보여줘"])
        self.assertEqual(lab.ask("ops_query", "DNS 바꾼 뒤 상태 어때?")["next"], summaries)
        one = self.one()
        self.assertEqual(one.ask("ops_query", "vMotion 이후 상태 어때?")["next"],
                         ["주요 이슈 정리해줘", "호스트별 vMotion VMkernel MTU 보여줘"])
        self.assertEqual(one.ask("vcenter_query", "컨트롤러 교체 후 상태 어때?")["next"], ["주요 이슈 정리해줘"])

    def test_every_chip_pressed_answers(self):
        lab = TS.Estate()
        chips = [chip for _rx, chip in statefine.PRODUCT_CHIPS]
        for i, chip in enumerate(chips):
            for tool in ("vcenter_query", "ops_query") if i < statefine.BOTH_TOOLS else ("vcenter_query",):
                with self.subTest(chip=chip, tool=tool):
                    out = lab.ask(tool, chip)
                    self.assertNotEqual((out.get("used") or {}).get("source"), statefine.ASK_SOURCE)
                    self.assertNotIn(out.get("error"), ("no_match", "needs_identifiers"), str(out)[:300])
        for chip in lab.ask("ops_query", "DNS 바꾼 뒤 상태 어때?")["next"]:
            with self.subTest(chip=chip):
                self.assertEqual(lab.ask("ops_query", chip)["used"]["source"], "gateway-issues")
        out = self.one().ask("ops_query", issues.BACK_CHIP)
        self.assertEqual(out["used"]["source"], "gateway-issues")

    def test_the_words_table_has_a_chip_for_each_word_it_names(self):
        for q, chip in (("스냅샷 다 지웠는데 상태 어때?", "스냅샷 있는 VM 보여줘"), ("전원 켜고 나서 상태 어때?", "VM 전원 상태별 개수"),
                        ("지금 연결 끊긴 거 없이 상태 어때?", "ESXi 호스트 연결 상태 보여줘"), ("DRS 끄고 나서 상태 어때?", "클러스터 목록 HA DRS 보여줘"),
                        ("tools 업데이트 끝났는데 상태 어때?", "VMware Tools 상태 보여줘"), ("업링크 하나 뺐는데 상태 어때?", "호스트 업링크 상태 보여줘")):
            with self.subTest(q=q):
                self.assertEqual(statefine.chips_for(q, [], True)[-1], chip)

    def test_the_other_sentences_route_as_they_did(self):
        for q in KEPT:
            for tool in TOOLS + ("nsx_query",):
                with self.subTest(q=q, tool=tool):
                    on = pre_route(tool, q, {}, None, MOUNTED)
                    with mock.patch.dict(os.environ, {"BRCM_STATE_ASK": "off"}):
                        off = pre_route(tool, q, {}, None, MOUNTED)
                    self.assertEqual(on, off)
                    self.assertNotIn(statefine.ROUTE, [t for t, _ in on])

    def test_the_other_sentences_answer_as_they_did(self):
        for q in ("vMotion 상태 어때?", "스냅샷 상태가 어때?", "HA 상태 어때?", "HA 구성 상태 어때?"):
            with self.subTest(q=q):
                on = TS.Estate().text("ops_query", q)
                with mock.patch.dict(os.environ, {"BRCM_STATE_ASK": "off"}):
                    off = TS.Estate().text("ops_query", q)
                self.assertEqual(TS.still(on), TS.still(off))

    def test_every_tool_gives_the_same_route(self):
        # Asked before the rungs: a rung that moves a sentence to vCenter is no rung on vcenter_query, and at pre_route's
        # end "tools 설치 상태 어때?" was the Tools table on two tools and the question on the third (review R783-4).
        for q in ASKED + KEPT + R783_KEPT:
            with self.subTest(q=q):
                routes = [[t for t, _ in pre_route(tool, q, {}, None, MOUNTED)] for tool in TOOLS]
                asked = [statefine.ROUTE in r for r in routes]
                self.assertTrue(all(asked) or not any(asked), routes)
        for q in ("tools 업데이트 끝났는데 상태 어때?", "계정 잠김 풀었는데 이제 상태 어때?"):
            for tool in TOOLS:
                with self.subTest(q=q, tool=tool):
                    self.assertEqual(pre_route(tool, q, {}, None, MOUNTED), [(statefine.ROUTE, "the state of what")])

    def test_a_product_word_with_its_own_noun_is_the_products_sentence(self):
        # Only a time, a condition or the thing set aside is asked back (the admin's decision on R783-2..4): the product
        # word beside "상태", written together, with a number, or with a noun of its own, routes as on d034fa3.
        for q in R783_KEPT:
            for tool in TOOLS + ("nsx_query",):
                with self.subTest(q=q, tool=tool):
                    on = pre_route(tool, q, {}, None, MOUNTED)
                    with mock.patch.dict(os.environ, {"BRCM_STATE_ASK": "off"}):
                        off = pre_route(tool, q, {}, None, MOUNTED)
                    self.assertEqual(on, off)
        lab = TS.Estate()
        for q, tool, head in (("스냅샷상태 어때?", "vcenter_query", "전체 스냅샷 18개 중 15개를 표시합니다."),
                              ("vmk0 상태 어때?", "vcenter_query", "호스트 4대 VMkernel 어댑터"),
                              ("tools 설치 상태 어때?", "vcenter_query", "전체 188대 중 15대를 표시합니다."),
                              ("HA 구성 상태 어때?", "ops_query", "ks-mgmt-cl01 HA Admission Control")):
            with self.subTest(q=q):
                self.assertIn(head, self.said(lab.ask(tool, q)))

    def test_nsx_query_is_not_asked_back(self):
        for q in ASKED:
            with self.subTest(q=q):
                self.assertNotIn(statefine.ROUTE, [t for t, _ in pre_route("nsx_query", q, {}, None, MOUNTED)])

    def test_the_summarys_other_judgements_do_not_move(self):
        for q in ASKED:
            with self.subTest(q=q):
                self.assertFalse(asks_for_issues("ops_query", q, {}, MOUNTED))
        TS.Estate()
        for q in ("ks-vcs7 vMotion 이후 상태 어때?", "vMotion 이후 상태 어때? 가장 시급한 알람 조치 방안 알려줘"):
            with self.subTest(q=q):
                self.assertIsNone(issues_pick("ops_query", q, {}, MOUNTED))
                self.assertFalse(issues_with_action("ops_query", q, {}, MOUNTED))

    def test_a_name_beside_the_sentence_is_not_asked_back(self):
        self.assertNotIn(statefine.ROUTE, [t for t, _ in pre_route("ops_query", "vMotion 이후 상태 어때?", {"name": "esx11"},
                                                                    None, MOUNTED)])

    def test_the_switch_off_is_the_products_answer(self):
        with mock.patch.dict(os.environ, {"BRCM_STATE_ASK": "off"}):
            for q in ASKED:
                with self.subTest(q=q):
                    self.assertNotIn(statefine.ROUTE, [t for t, _ in pre_route("ops_query", q, {}, None, MOUNTED)])
            out = TS.Estate().ask("ops_query", "vMotion 이후 상태 어때?")
        self.assertEqual(out.get("error"), "no_match")

    def test_the_rest_after_the_question_continues_nothing_of_it(self):
        lab = TS.Estate()
        lab.ask("ops_query", "vMotion 이후 상태 어때?")
        self.assertNotEqual((lab.ask("ops_query", "나머지 보여줘").get("used") or {}).get("source"), statefine.ASK_SOURCE)



# ------------------------------------------------------------------ review R783: what the verdict has seen
WLD = "ks-wld01-vc01"
MGMT = "ks-vcs9-mgmt"


def quiet_mounted(make, **kw):
    """Operations with no ACTIVE alert and the mounted vCenter with no alarm; the copies keep the demo's two."""
    with mock.patch.object(TI, "OPS_ALERTS", []):
        lab = make(**kw)
    lab.vc_svc.vim.collect_triggered_alarms = _no_alarms
    return lab


class TestEveryVCenterOfTheInstance(Case):
    """A VCF instance of a management and a workload domain (review R783-1): the verdict read the mounted vCenter alone
    and said "모두 정상" over the workload domain's red alarm."""

    def test_the_workload_domains_alarms_are_read_and_say_not_fine(self):
        lab = quiet_mounted(TS.Estate, legacy=(), workload=True)
        for q in ("인프라 상태 괜찮아?", "VCF 인프라 상태 괜찮아?", f"{SDDC} 인프라 상태 괜찮아?"):
            with self.subTest(q=q):
                lab.forget()
                out = lab.ask("ops_query", q)
                self.assertEqual(self.first(out), f"정상이 아닌 것이 있습니다 — vCenter({WLD}) 트리거된 알람 2건(red 1). 아래 정리의 "
                                                  f"vCenter 알람(3절)은 {MGMT} 의 것입니다. 아래는 주요 이슈 정리입니다.")
                # Its own copy, once, beside the summary's reads -- not through the router.
                self.assertEqual(lab.wld.calls, [("vCenter 트리거된 알람 보여줘", "")])
                self.assertEqual(out["used"]["read"][f"vcenter_alarms:{WLD}.rainbow.lab"], "ok")

    def test_all_quiet_names_every_vcenter_read(self):
        out = quiet(TS.Estate, legacy=(), workload=True).ask("vcenter_query", FINE)
        self.assertEqual(self.first(out), f"모두 정상입니다 — Operations 진행 중 알림 0건 · vCenter({MGMT}) 트리거된 알람 0건 · "
                                          f"vCenter({WLD}) 트리거된 알람 0건(지금 값, 로그 패턴은 판정에 넣지 않음). 아래 정리의 vCenter "
                                          f"알람(3절)은 {MGMT} 의 것입니다. 아래는 같은 것을 읽은 정리입니다.")

    def test_a_vcenter_not_asked_is_named_first_never_fine(self):
        cases = (
            # (why the workload domain is not read, the patch, what the line says of it)
            ("no account", dict(workload=None), "연결 안 됨(계정 없음)"),
            ("past VC_ONLY_SITES", dict(workload=True), "묻지 않음 — 한 번에 0대까지"),
            ("past the call limit", dict(workload=True), "묻지 않음 — 한 답에서 묻는 수를 넘음"),
        )
        for why, kw, said in cases:
            with self.subTest(why=why), \
                    mock.patch.object(issues, "VC_ONLY_SITES", 0 if "VC_ONLY" in why else issues.VC_ONLY_SITES), \
                    mock.patch.object(issues, "MAX_CALLS", 0 if "limit" in why else issues.MAX_CALLS):
                lab = quiet(TS.Estate, legacy=(), **kw)
                out = lab.ask("ops_query", FINE)
                first = self.first(out)
                if "limit" in why:
                    # Nothing at all was asked: every read is the limit's, none is fine.
                    self.assertTrue(first.startswith("확인하지 못한 것이 있어 정상이라고 말할 수 없습니다 — "), first)
                    continue
                self.assertEqual(first, f"확인하지 못한 것이 있어 정상이라고 말할 수 없습니다 — 확인하지 못한 vCenter 1대: {WLD}; 읽지 못한 "
                                        f"것: vCenter({WLD}) 트리거된 알람({said}); 읽은 것: Operations 진행 중 알림 0건 · "
                                        f"vCenter({MGMT}) 트리거된 알람 0건. 아래 정리의 vCenter 알람(3절)은 {MGMT} 의 것입니다. "
                                        "아래는 읽은 것의 정리입니다.")
                self.assertNotIn("모두 정상", out["reply"])

    def test_the_call_limit_reached_by_the_workload_domain_is_not_fine(self):
        # Fewer calls than the verdict's own three reads (Operations, the mounted vCenter, the workload domain's):
        # whichever read the limit cuts, the answer is not "all fine". Which one is cut depends on the order the
        # concurrent reads start in -- a limit of 6 that counted on the summary's reads going first passed here and
        # failed on the CI runner, where the workload domain's read got in before a log read.
        with mock.patch.object(issues, "MAX_CALLS", 2):
            out = quiet(TS.Estate, legacy=(), workload=True).ask("ops_query", FINE)
        self.assertTrue(self.first(out).startswith("확인하지 못한 것이 있어 "), self.first(out))
        self.assertNotIn("모두 정상입니다", out["reply"])

    def test_on_the_estate_the_instances_line_has_both(self):
        out = quiet_mounted(TS.Estate, workload=True).ask("ops_query", FINE)
        self.assertIn(f"- {SDDC}: 정상 아님 — vCenter({WLD}) 트리거된 알람 2건(red 1)", out["reply"].split("\n"))
        out = quiet(TS.Estate, workload=None).ask("ops_query", FINE)
        lines = out["reply"].split("\n")
        self.assertEqual(lines[0], f"확인하지 못한 인프라가 있어 모두 정상이라고 말할 수 없습니다 — 확인 못 함 1개: {SDDC}. 확인하지 못한 "
                                   f"vCenter 1대: {WLD}.")

    def test_look_sites_counts_a_vcenter_past_the_limit_as_not_read(self):
        from brcm_mcp import infra
        sites = [infra.Site(f"vc{i}", infra.LEGACY) for i in range(3)]
        one = infra.Infra("x", infra.VCF, sites)
        look = statefine.look_sites(one, [(sites[0], {"rows": [], "head": "vCenter 에 트리거된 알람이 없습니다"})])
        self.assertEqual(look.state, statefine.UNKNOWN)
        self.assertEqual(look.missed, ["vc1", "vc2"])


class TestWhatWasSeenIsWhatIsSaid(Case):
    """Review R783-6: one product mounted, or a legacy vCenter -- "…만 확인했습니다", never "모두 정상"."""

    def test_one_product_of_the_two_mounted(self):
        for mounted, line in ((("vcenter", "logs"), "vCenter 트리거된 알람만 확인했습니다 — vCenter 트리거된 알람 0건; Operations 는 이 "
                                                    "게이트웨이에 연결돼 있지 않아 보지 않음(지금 값, 로그 패턴은 판정에 넣지 않음). 아래는 같은 것을 "
                                                    "읽은 정리입니다."),
                              (("ops", "logs"), "Operations 진행 중 알림만 확인했습니다 — Operations 진행 중 알림 0건; vCenter 는 이 "
                                                "게이트웨이에 연결돼 있지 않아 보지 않음(지금 값, 로그 패턴은 판정에 넣지 않음). 아래는 같은 것을 "
                                                "읽은 정리입니다.")):
            with self.subTest(mounted=mounted):
                lab = quiet(self.one, mounted=mounted)
                out = lab.ask("logs_query", "상태 괜찮아?")
                self.assertEqual(self.first(out), line)
                self.assertNotIn("모두 정상", out["reply"])

    def test_a_legacy_infrastructure_named(self):
        out = quiet(TS.Estate).ask("ops_query", f"{VCS7} 인프라 상태 괜찮아?")
        self.assertEqual(self.first(out), f"{VCS7} 인프라: vCenter 트리거된 알람만 확인했습니다 — vCenter 트리거된 알람 0건; Operations "
                                          "는 이 인프라에 연결돼 있지 않아 보지 않음(지금 값, 로그 패턴은 판정에 넣지 않음). 아래는 같은 것을 "
                                          "읽은 정리입니다.")


class TestUnknownShapesAreNotRead(Case):
    """Review R783-7: a head the count rules do not know is a count not read -- the verdict is never "fine" on it."""

    def test_the_counts(self):
        self.assertIsNone(statefine.ops_count({"head": "알림(Alerts) 10건 중 5건 표시(showing 5 of 10)."}))
        self.assertIsNone(statefine.ops_count({"head": "알람 10건(진행 중 10건, 해소 0건)이 있고"}))
        self.assertEqual(statefine.ops_count({"head": "지금 진행 중(ACTIVE now) 알람 0건입니다."}), (0, 0))
        self.assertEqual(statefine.ops_count({"head": "알림(Alerts) 진행 중(ACTIVE) 10건 -- CRITICAL 3, IMMEDIATE 3."}), (10, 3))
        # vCenter: an empty table under a head that does not say "no alarm", and rows under a head of no known shape.
        self.assertIsNone(statefine.vc_count({"head": "트리거된 알람 표", "rows": []}))
        self.assertEqual(statefine.vc_count({"head": "트리거된 알람 표", "rows": [{"status": "red"}, {"status": "yellow"}]}), (2, 1))
        self.assertEqual(statefine.vc_count({"head": "vCenter 에 트리거된 알람이 없습니다 (x)", "rows": []}), (0, 0))
        self.assertIsNone(statefine.vc_count({"error": "x"}))

    def test_an_unknown_operations_head_says_not_confirmed(self):
        def odd(payload):
            return {"head": "알림(Alerts) 10건 중 5건 표시(showing 5 of 10).", "rows": []}
        with mock.patch.object(issues, "read_ops_list", odd):
            out = quiet(self.one).ask("ops_query", "상태 괜찮아?")
        self.assertEqual(self.first(out), "확인하지 못한 것이 있어 정상이라고 말할 수 없습니다 — 읽지 못한 것: Operations 진행 중 알림(알림 수를 "
                                          "읽지 못함); 읽은 것: vCenter 트리거된 알람 0건. 아래는 읽은 것의 정리입니다.")

    def test_an_unknown_vcenter_head_says_not_confirmed(self):
        for rows, first in (([], "확인하지 못한 것이 있어 정상이라고 말할 수 없습니다 — 읽지 못한 것: vCenter 트리거된 알람(알람 수를 읽지 못함); "
                                 "읽은 것: Operations 진행 중 알림 0건. 아래는 읽은 것의 정리입니다."),
                            ([{"status": "yellow", "alarm": "a", "entity": "e", "time": "", "acknowledged": ""}],
                             "정상이 아닌 것이 있습니다 — vCenter 트리거된 알람 1건. 아래는 주요 이슈 정리입니다.")):
            def odd(payload, rows=rows):
                return {"head": "트리거된 알람 표", "rows": rows}
            with self.subTest(rows=len(rows)), mock.patch.object(issues, "read_vc_alarms", odd):
                out = quiet(self.one).ask("ops_query", "상태 괜찮아?")
                self.assertEqual(self.first(out), first)


class TestNotNowIsNotTheVerdict(Case):
    """Review R783-8: asked in the negative, of the past or of a change, written apart or together -- the summary as on
    d034fa3, no verdict."""

    def test_the_words(self):
        for q in ("상태 괜찮지않아?", "상태 좋지않아?", "상태 정상아니야?", "상태 괜찮았어?", "상태 좋았어?", "상태 좋아졌어?",
                  "상태 정상화됐어?", "상태 괜찮아졌어?", "상태 괜찮지 않아?", "상태 정상 아니야?"):
            with self.subTest(q=q):
                self.assertFalse(statefine.asks_fine(q))
        for q in ("상태 괜찮아?", "상태 괜찮나요?", "인프라 상태 정상이야?", "전체 상태 좋아?", "상태 정상인가요?"):
            with self.subTest(q=q):
                self.assertTrue(statefine.asks_fine(q))

    def test_the_answer_is_the_summary(self):
        lab = self.one()
        out = lab.ask("ops_query", "상태 좋아졌어?")
        self.assertTrue(out["reply"].startswith("VCF 인프라 주요 이슈 -- "), out["reply"][:80])


class TestAnInfrastructureByName(Case):
    """Review R783-9: "<이름> 인프라 상태 괜찮아?" was no_match. With "인프라/환경" beside the name it is that one's verdict;
    "<이름> 상태 괜찮아?" may be a VM's (a VCSA is one) and stays as on d034fa3."""

    def test_the_name_with_the_estates_word(self):
        lab = TS.Estate()
        for q in (f"{SDDC} 인프라 상태 괜찮아?", f"{SDDC} 환경 상태 정상이야?", "ks-sddc9-mgr 인프라 상태 괜찮아?"):
            with self.subTest(q=q):
                self.assertTrue(self.first(lab.ask("ops_query", q)).startswith(f"{SDDC} 인프라: 정상이 아닌 것이 있습니다 — "))
        self.assertTrue(self.first(lab.ask("vcenter_query", f"{VCS8} 인프라 상태 괜찮아?")).startswith(
            f"{VCS8} 인프라: 정상이 아닌 것이 있습니다 — vCenter 트리거된 알람 2건(red 1)"))

    def test_without_the_estates_word_as_it_was(self):
        for q in (f"{VCS7} 상태 괜찮아?", f"{SDDC} 상태 정상이야?", f"{VCS7} 말고 인프라 상태 괜찮아?"):
            for tool in ("ops_query", "vcenter_query"):
                with self.subTest(q=q, tool=tool):
                    TS.Estate()
                    self.assertIsNone(issues_pick(tool, q, {}, MOUNTED))


class TestTheRestAfterTheVerdict(Case):
    """Review R783-5: the verdict's reads are not the user's turn -- the next "나머지 보여줘" continues what it did on d034fa3
    (the question back, which read nothing)."""

    def test_the_default_vcenters_list_goes_on(self):
        lab = TS.Estate()
        self.assertIn("전체 188대 중 15대를 표시합니다.", self.said(lab.ask("vcenter_query", "VM 목록 보여줘")))
        lab.ask("vcenter_query", FINE)
        self.assertIn("전체 188대 중 16~30번째를 표시합니다.", self.said(lab.ask("vcenter_query", "나머지 보여줘")))
        self.assertIn("전체 188대 중 31~45번째를 표시합니다.", self.said(lab.ask("vcenter_query", "나머지 보여줘")))

    def test_no_copy_is_continued_after_it(self):
        for tool in ("vcenter_query", "ops_query"):
            with self.subTest(tool=tool):
                lab = TS.Estate()
                lab.ask("ops_query", FINE)
                lab.forget()
                out = lab.ask(tool, "나머지 보여줘")
                self.assertEqual(lab.vc7.calls + lab.vc8.calls, [])
                self.assertNotEqual(out.get("error"), "nothing_to_continue", out.get("reply"))

    def test_operations_has_no_list_the_user_never_saw(self):
        lab = TS.Estate()
        lab.ask("ops_query", FINE)
        self.assertIn("이어서 보여줄 Operations 목록이 없습니다", lab.text("ops_query", "나머지 보여줘"))

    def test_the_copys_list_goes_on(self):
        lab = TS.Estate()
        first = self.said(lab.ask("vcenter_query", f"{VCS7} VM 목록 보여줘"))
        lab.ask("ops_query", FINE)
        after = self.said(lab.ask("vcenter_query", "나머지 보여줘"))
        self.assertIn("15대를 표시합니다", first)
        self.assertIn("16~30번째", after)



class TestTheSwitchesNeverSayAllFineOverWhatWasNotSeen(Case):
    """Review R783r2-1: with BRCM_ISSUES_ASK=off or BRCM_INFRA=off the one-infrastructure summary answers a gateway that
    registers three, and said "모두 정상입니다" over the mounted one with the legacy vCenters' red alarms unread."""

    LINE = (f"{SDDC} 인프라: 이 인프라의 Operations 진행 중 알림·vCenter 트리거된 알람만 확인했습니다 — Operations 진행 중 알림 0건 · "
            f"vCenter 트리거된 알람 0건; 등록된 다른 인프라 2개({VCS7}, {VCS8})는 보지 않음(지금 값, 로그 패턴은 판정에 넣지 않음). "
            "아래는 같은 것을 읽은 정리입니다.")

    def test_each_switch_off_names_what_it_did_not_look_at(self):
        for switches in ({"BRCM_ISSUES_ASK": "off"}, {"BRCM_INFRA": "off"}, {"BRCM_ISSUES_ASK": "off", "BRCM_INFRA": "off"}):
            for tool in ("ops_query", "vcenter_query"):
                with self.subTest(switches=switches, tool=tool), mock.patch.dict(os.environ, switches):
                    lab = quiet_mounted(TS.Estate)            # the legacy copies keep the demo's red alarm
                    out = lab.ask(tool, FINE)
                    self.assertEqual(self.first(out), self.LINE)
                    self.assertNotIn("모두 정상", out["reply"])
                    self.assertEqual(lab.vc7.calls + lab.vc8.calls, [])     # as on d034fa3: the switch reads no copy

    def test_something_open_is_still_said_first(self):
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_ASK": "off"}):
            out = TS.Estate().ask("ops_query", FINE)
        self.assertEqual(self.first(out), f"{SDDC} 인프라: 정상이 아닌 것이 있습니다 — Operations 진행 중 알림 10건(CRITICAL 3) · "
                                          f"vCenter 트리거된 알람 2건(red 1); 등록된 다른 인프라 2개({VCS7}, {VCS8})는 보지 않음. "
                                          "아래는 주요 이슈 정리입니다.")

    def test_the_other_switches_give_no_verdict(self):
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_FINE": "off"}):
            self.is_question(quiet_mounted(TS.Estate).ask("ops_query", FINE))
        with mock.patch.dict(os.environ, {"BRCM_ISSUES": "off"}):
            out = quiet_mounted(TS.Estate).ask("ops_query", FINE)
            self.assertNotIn("gateway-issues", str(out.get("used")))
            self.assertNotIn("모두 정상", str(out))

    def test_one_registered_infrastructure_is_still_all_fine(self):
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_ASK": "off"}):
            out = quiet(self.one).ask("ops_query", "상태 괜찮아?")
        self.assertTrue(self.first(out).startswith("모두 정상입니다 — "), self.first(out))


class TestTheDefaultVCentersReplayHasADepth(Case):
    """Review R783r2-2: after the verdict's side read, the default vCenter's "나머지" asks the user's list again up to
    REPLAY_PAGES -- whether or not that vCenter is a fleet target -- and past it says so without a domain's name."""

    def walk(self, primary, rests):
        from brcm_mcp import fleet
        lab = TS.Estate(primary=primary)
        lab.ask("vcenter_query", "VM 목록 보여줘")
        for _ in range(rests):
            lab.ask("vcenter_query", "나머지 보여줘")
        lab.ask("ops_query", FINE)
        before = len([c for c in lab.calls if c[0] == "vcenter_query"])
        out = lab.ask("vcenter_query", "나머지 보여줘")
        asked = len([c for c in lab.calls if c[0] == "vcenter_query"]) - before
        return out, asked, fleet.REPLAY_PAGES

    def test_within_the_depth_the_list_goes_on(self):
        for primary in (True, False):
            with self.subTest(primary=primary):
                out, asked, depth = self.walk(primary, 2)
                self.assertIn("전체 188대 중 46~60번째를 표시합니다.", self.said(out))
                self.assertLessEqual(asked, depth + 1)

    def test_past_the_depth_it_says_so_and_asks_nothing(self):
        from brcm_mcp import targets
        for primary in (True, False):
            with self.subTest(primary=primary):
                out, asked, _ = self.walk(primary, 3)
                self.assertEqual(out.get("error"), "nothing_to_continue", out.get("reply"))
                self.assertEqual(out["reply"], targets.DEFAULT_TOO_DEEP)
                self.assertEqual(out["next"], ["VM 목록 보여줘"])
                self.assertEqual(asked, 0)
                self.assertNotIn("ks-m01", out["reply"])
                self.assertNotIn("인프라 현황", out["reply"])


# ------------------------------------------------------------------ G-65 with nsx_query mounted (review A783-1)
NSX_TESTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "servers", "nsx-mcp", "tests")
_NSX_DEMO = []


def nsx_demo():
    """NSX's own demo manager (servers/nsx-mcp/tests/demo_dryrun.py), loaded under a name of its own: the vCenter tests
    have a demo_dryrun.py too."""
    if not _NSX_DEMO:
        import importlib.util
        spec = importlib.util.spec_from_file_location("nsx_demo_state_fine", os.path.join(NSX_TESTS, "demo_dryrun.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _NSX_DEMO.append(module)
    return _NSX_DEMO[0]


def alarm(n, severity, status="OPEN"):
    return {"id": f"x{n}", "severity": severity, "feature_name": "manager_health", "feature_display_name": "Manager Health",
            "event_type": f"event_{n}", "event_type_display_name": f"Event {n}", "node_display_name": "nsx-mgr-01",
            "status": status, "last_reported_time": 1791300000000 - n * 1000}


# The reviewer's lab: three OPEN alarms, CRITICAL 2 and HIGH 1.
OPEN3 = [alarm(1, "CRITICAL"), alarm(2, "CRITICAL"), alarm(3, "HIGH")]
# An answer of NSX's that is no alarm list (a head this reader does not know).
NSX_OTHER = {"ok": True, "status": 200, "used": {"source": "nsx", "query": "overview"}, "headline": "NSX 한눈에 보기",
             "data": []}


def with_nsx(make, how="real"):
    """`make()`'s lab with nsx_query mounted: NSX's real product code on its demo manager (the alarms are the case's,
    NsxCase.alarms), or an NSX that is down, hangs or answers something else. Its calls are `lab.nsx_calls`."""
    import asyncio
    from fastmcp import FastMCP
    from nsx_mcp.tools import slim_result
    real = TI.make_middleware
    with mock.patch.object(TI, "make_middleware", lambda names: real(set(names) | {"nsx_query"})):
        lab = make()
    svc = nsx_demo().build(cap=2800)
    server = FastMCP("nsx")
    lab.nsx_calls = []

    @server.tool(name="nsx_query")
    async def nsx_query(request: str, name: str = ""):
        lab.nsx_calls.append(request)
        if how == "down":
            raise RuntimeError("NSX Manager unreachable")
        if how == "hang":
            await asyncio.sleep(30)
        if how == "other":
            return dict(NSX_OTHER)
        return slim_result(await svc.query(request=request, name=name, limit=15))
    lab.parent.mount(server)
    return lab


class NsxCase(Case):
    """The demo manager's alarm list is the case's (`self.alarms(...)`), put back after."""

    def setUp(self):
        super().setUp()
        demo = nsx_demo()
        saved = list(demo.ALARMS)
        self.addCleanup(lambda: demo.ALARMS.__setitem__(slice(None), saved))

    def alarms(self, rows):
        nsx_demo().ALARMS[:] = rows


ALL_ZERO = ("모두 정상입니다 — Operations 진행 중 알림 0건 · vCenter 트리거된 알람 0건 · NSX 알람 0건(지금 값, 로그 패턴은 판정에 넣지 "
            "않음). 아래는 같은 것을 읽은 정리입니다.")
NSX_NOT_FINE = ("정상이 아닌 것이 있습니다 — NSX 알람 3건(CRITICAL 2, HIGH 1). NSX 알람은 정리에 들지 않습니다 — 'NSX 알람 보여줘' 로 "
                "봅니다. 아래는 주요 이슈 정리입니다.")


class TestTheMountedNsxIsRead(NsxCase):
    """Review A783-1: with nsx_query mounted, NSX's OPEN alarms sat under "모두 정상입니다" -- the verdict read Operations and
    vCenter alone. The admin's choice 11-22 (proposal 1): the verdict reads NSX's alarm list too, one part of the first
    sentence; not read is "확인하지 못한 것"."""

    def test_the_reviewers_lab_is_not_fine_and_counts_nsx_first(self):
        self.alarms(OPEN3)
        lab = with_nsx(lambda: quiet(self.one))
        for q in ("인프라 상태 괜찮아?", "전체 상태 정상이야?"):
            with self.subTest(q=q):
                del lab.nsx_calls[:]
                out = lab.ask("ops_query", q)
                self.assertEqual(self.first(out), NSX_NOT_FINE)
                self.assertNotIn("모두 정상", out["reply"])
                self.assertEqual(out["used"]["verdict"], statefine.NOT_FINE)
                self.assertEqual(lab.nsx_calls, ["NSX 알람 보여줘"])
                self.assertEqual(out["used"]["read"]["nsx_alarms"], "ok")
                # The briefing under it is the summary as it was: NSX's alarms are counted, not listed.
                self.assertIn("1. 진행 중 알림(Operations)", out["reply"])

    def test_no_open_alarm_is_counted_as_zero_and_fine(self):
        for rows in ([], [alarm(1, "CRITICAL", "RESOLVED")]):
            with self.subTest(rows=len(rows)):
                self.alarms(rows)
                out = with_nsx(lambda: quiet(self.one)).ask("ops_query", FINE)
                self.assertEqual(self.first(out), ALL_ZERO)
                self.assertEqual(out["used"]["verdict"], statefine.FINE)

    def test_an_acknowledged_alarm_is_open(self):
        # NSX's own default list: open and acknowledged, not resolved -- as vCenter's acknowledged alarm is still triggered.
        self.alarms([alarm(1, "MEDIUM", "ACKNOWLEDGED"), alarm(2, "LOW", "RESOLVED")])
        out = with_nsx(lambda: quiet(self.one)).ask("ops_query", FINE)
        self.assertTrue(self.first(out).startswith("정상이 아닌 것이 있습니다 — NSX 알람 1건(MEDIUM 1). "), self.first(out))

    def test_nsx_not_read_is_never_fine(self):
        self.alarms([])
        cases = (("down", "조회가 실패해 읽지 못함"), ("hang", "제때 답하지 않아 읽지 못함"), ("other", "알람 표를 돌려주지 않음"))
        for how, why in cases:
            with self.subTest(how=how), mock.patch.object(issues, "CALL_TIMEOUT", HELD):
                out = with_nsx(lambda: quiet(self.one), how).ask("ops_query", FINE)
                self.assertEqual(self.first(out), f"확인하지 못한 것이 있어 정상이라고 말할 수 없습니다 — 읽지 못한 것: NSX 알람({why}); 읽은 "
                                                  "것: Operations 진행 중 알림 0건 · vCenter 트리거된 알람 0건. 아래는 읽은 것의 정리입니다.")
                self.assertNotIn("모두 정상", out["reply"])
                self.assertEqual(out["used"]["verdict"], statefine.UNKNOWN)

    def test_an_alarm_answer_with_no_rows_and_another_head_is_not_read(self):
        # A table of no rows, or a zero said under a condition ("조건에 맞는 알람 0개 …"), is not NSX's "no open alarm".
        empty = {"ok": True, "used": {"source": "nsx", "query": "alarms"}, "headline": "전체 3개입니다.",
                 "data": {"table": "| severity | status |\n|---|---|", "_note": "all 0 rows"}}
        cond = {"ok": True, "used": {"source": "nsx", "query": "alarms"}, "data": [],
                "headline": "조건에 맞는 알람 0개 (열린 알람 전체 2개). 조건을 빼고 다시 물어보면 전체를 볼 수 있습니다."}
        for payload in (empty, cond, {"error": "boom"}, None):
            with self.subTest(payload=payload):
                self.assertIsNone(statefine.nsx_count(statefine.read_nsx(payload)))
        zero = {"ok": True, "used": {"source": "nsx", "query": "alarms"}, "data": [], "headline": "해당하는 알람(이)가 없습니다."}
        self.assertEqual(statefine.nsx_count(statefine.read_nsx(zero)), (0, {}))
        paged = {"ok": True, "used": {"source": "nsx", "query": "alarms"}, "headline": "전체 40개 중 15개를 표시합니다.",
                 "data": {"table": "| severity | status |\n|---|---|\n| CRITICAL | OPEN |", "_note": "1 of 40 rows; paste"}}
        # A page of them: the count is the whole's, the levels are not said.
        self.assertEqual(statefine.nsx_count(statefine.read_nsx(paged)), (40, {}))

    def test_without_nsx_mounted_nothing_is_said_of_it(self):
        out = quiet(self.one).ask("ops_query", FINE)
        self.assertEqual(self.first(out), ALL_ZERO.replace(" · NSX 알람 0건", ""))
        self.assertNotIn("NSX", self.first(out))
        self.assertNotIn("nsx_alarms", out["used"]["read"])

    def test_nsx_query_still_gets_no_verdict(self):
        self.alarms(OPEN3)
        out = with_nsx(lambda: quiet(self.one)).ask("nsx_query", FINE)
        self.assertNotEqual((out.get("used") or {}).get("source"), "gateway-issues")

    def test_under_every_cap_the_nsx_part_stays_in_the_first_sentence(self):
        self.alarms(OPEN3)
        for cap in (1000, 1500, 2000, 2800):
            with self.subTest(cap=cap), mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": str(cap)}):
                out = with_nsx(self.one).ask("ops_query", FINE)
                plain = self.one().ask("ops_query", "상태 어때?")
                self.assertTrue(self.first(out).startswith(
                    "정상이 아닌 것이 있습니다 — Operations 진행 중 알림 10건(CRITICAL 3) · vCenter 트리거된 알람 2건(red 1) · NSX 알람 3건"
                    "(CRITICAL 2, HIGH 1)."), self.first(out))
                if issues.wire_len(plain) <= cap:
                    self.assertLessEqual(issues.wire_len(out), cap)

    def test_the_call_limit_counts_the_nsx_read(self):
        self.alarms([])
        with mock.patch.object(issues, "MAX_CALLS", 3):
            lab = with_nsx(lambda: quiet(self.one))
            out = lab.ask("ops_query", FINE)
        # One call more for the password read (12-16), as for Avi's: it takes no other read's place under the limit.
        self.assertLessEqual(len(lab.calls) + len(lab.nsx_calls), 3 + 1)
        self.assertNotIn("모두 정상", out["reply"])
        self.assertEqual(out["used"]["verdict"], statefine.UNKNOWN)
        if not lab.nsx_calls:
            self.assertIn("NSX 알람(묻지 않음 — 한 답에서 묻는 수를 넘음)", self.first(out))


class TestTheVerdictIsInUsed(NsxCase):
    """Review A783-2: one infrastructure's verdict answer had no `used.verdict`; several infrastructures' had."""

    def test_each_verdict_on_one_infrastructure(self):
        cases = ((self.one, statefine.NOT_FINE), (lambda: quiet(self.one), statefine.FINE),
                 (lambda: quiet(self.one, ops="down"), statefine.UNKNOWN),
                 (lambda: quiet(self.one, mounted=("vcenter", "logs")), statefine.PARTIAL))
        for make, verdict in cases:
            with self.subTest(verdict=verdict), mock.patch.object(issues, "CALL_TIMEOUT", HELD):
                out = make().ask("ops_query", FINE)
                self.assertEqual(out["used"]["source"], "gateway-issues")
                self.assertEqual(out["used"]["verdict"], verdict)

    def test_an_infrastructure_chosen_by_name(self):
        lab = TS.Estate()
        self.assertEqual(lab.ask("ops_query", f"{SDDC} 인프라 상태 괜찮아?")["used"]["verdict"], statefine.NOT_FINE)
        out = lab.ask("ops_query", f"{VCS7} 인프라 상태 괜찮아?")
        self.assertEqual(out["used"]["scope"], "vcenter-only")
        self.assertEqual(out["used"]["verdict"], statefine.NOT_FINE)

    def test_the_summary_has_none(self):
        self.assertNotIn("verdict", self.one().ask("ops_query", "상태 어때?")["used"])


class TestTheEstateReadsTheMountedNsx(NsxCase):

    def test_the_mounted_infrastructures_line_has_nsx_and_the_legacy_ones_not(self):
        self.alarms(OPEN3)
        lab = with_nsx(TS.Estate)
        out = lab.ask("ops_query", FINE)
        self.assertEqual(out["reply"].split("\n")[1],
                         f"- {SDDC}: 정상 아님 — Operations 진행 중 알림 10건(CRITICAL 3) · vCenter 트리거된 알람 2건(red 1) · "
                         "NSX 알람 3건(CRITICAL 2, HIGH 1)")
        self.assertEqual(out["reply"].split("\n")[2], f"- {VCS7}: 정상 아님 — vCenter 트리거된 알람 2건(red 1)")
        self.assertEqual(lab.nsx_calls, ["NSX 알람 보여줘"])
        self.assertEqual(out["used"]["read"][f"{SDDC}:nsx_alarms"], "ok")

    def test_nsx_alone_makes_the_vcf_not_fine(self):
        self.alarms(OPEN3)
        out = with_nsx(lambda: quiet(TS.Estate)).ask("ops_query", FINE)
        self.assertEqual(out["reply"].split("\n")[0], f"등록된 인프라 3개 중 1개에 정상이 아닌 것이 있습니다: {SDDC}.")
        self.assertEqual(out["used"]["infrastructures"][SDDC], statefine.NOT_FINE)

    def test_all_quiet_says_nsx_was_read(self):
        self.alarms([])
        out = with_nsx(lambda: quiet(TS.Estate)).ask("ops_query", FINE)
        lines = out["reply"].split("\n")
        self.assertTrue(lines[0].endswith(f"읽은 것은 모두 0건입니다 — {SDDC}: Operations 진행 중 알림·vCenter 트리거된 알람·NSX 알람"
                                          "(로그 패턴은 판정에 넣지 않음)."), lines[0])
        self.assertEqual(lines[1], f"- {SDDC}: 정상 — Operations 진행 중 알림 0건 · vCenter 트리거된 알람 0건 · NSX 알람 0건")
        self.assertNotIn("모두 정상입니다", out["reply"])

    def test_nsx_not_read_leaves_the_vcf_not_confirmed(self):
        self.alarms([])
        out = with_nsx(lambda: quiet(TS.Estate), "down").ask("ops_query", FINE)
        lines = out["reply"].split("\n")
        self.assertTrue(lines[0].startswith(f"확인하지 못한 인프라가 있어 모두 정상이라고 말할 수 없습니다 — 확인 못 함 1개: {SDDC}."),
                        lines[0])
        self.assertEqual(lines[1], f"- {SDDC}: 확인 못 함 — NSX 알람(조회가 실패해 읽지 못함)")

    def test_under_the_cap_the_first_sentence_stays(self):
        self.alarms(OPEN3)
        for cap in (300, 600, 1000):
            with self.subTest(cap=cap), mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": str(cap)}):
                out = with_nsx(lambda: quiet(TS.Estate)).ask("ops_query", FINE)
                self.assertEqual(out["reply"].split("\n")[0], f"등록된 인프라 3개 중 1개에 정상이 아닌 것이 있습니다: {SDDC}.")


class TestNsxsListAfterTheVerdict(NsxCase):
    """The verdict's NSX read is not the user's turn (the R783-5 rule): NSX has no marked call, so its "나머지 보여줘" memory
    becomes the alarm table. Behind the fleet router the user's NSX list is asked again; without one the hand-over says
    that list cannot be continued -- never the rows of a table the user never saw."""

    SEGMENTS = "NSX 세그먼트 목록 보여줘"

    def test_behind_the_fleet_router_the_users_list_goes_on(self):
        self.alarms(OPEN3)
        lab = with_nsx(TS.Estate)
        self.assertIn("전체 19개 중 15개를 표시합니다.", self.said(lab.ask("nsx_query", self.SEGMENTS)))
        lab.ask("ops_query", FINE)
        self.assertIn("NSX 알람 보여줘", lab.nsx_calls)
        self.assertIn("전체 19개 중 16~19번째를 표시합니다.", self.said(lab.ask("nsx_query", "나머지 보여줘")))

    def test_without_a_router_the_alarm_table_is_never_continued(self):
        # Twenty open alarms: NSX's memory after the verdict is a table of 20 whose first 15 the user never saw.
        self.alarms([alarm(n, "HIGH") for n in range(20)])
        with mock.patch.object(issues, "CALL_TIMEOUT", HELD):
            lab = with_nsx(lambda: self.one(ops="down"))       # no Operations list: "나머지" is not sent to Operations
            self.assertIn("전체 19개 중 15개를 표시합니다.", self.said(lab.ask("nsx_query", self.SEGMENTS)))
            self.assertTrue(self.first(lab.ask("ops_query", FINE)).startswith("정상이 아닌 것이 있습니다 — "))
            asked = len(lab.nsx_calls)
            out = lab.ask("nsx_query", "나머지 보여줘")
        from brcm_mcp import handover
        self.assertEqual(out["reply"], handover.NSX_SIDE_REST["reply"])
        self.assertEqual(len(lab.nsx_calls), asked)                      # NSX is not asked
        self.assertNotIn("16~20", json_text(out))
        # NSX answering the user again ends it: its memory is the user's list.
        self.assertIn("전체 19개 중 15개를 표시합니다.", self.said(lab.ask("nsx_query", self.SEGMENTS)))
        self.assertIn("전체 19개 중 16~19번째를 표시합니다.", self.said(lab.ask("nsx_query", "나머지 보여줘")))

    def test_with_operations_read_the_rest_goes_to_operations_as_before(self):
        self.alarms(OPEN3)
        lab = with_nsx(self.one)
        lab.ask("nsx_query", self.SEGMENTS)
        lab.ask("ops_query", FINE)
        asked = len(lab.nsx_calls)
        out = lab.ask("nsx_query", "나머지 보여줘")
        self.assertEqual(len(lab.nsx_calls), asked)
        self.assertEqual(lab.calls[-1][:2], ("ops_query", "나머지 보여줘"))
        self.assertNotEqual((out.get("used") or {}).get("source"), "gateway-no-rest")

    def test_past_the_routers_depth_the_reply_names_nsx(self):
        from brcm_mcp import targets
        out = targets.default_too_deep("nsx_query", self.SEGMENTS)
        self.assertEqual(out["reply"], targets.DEFAULT_NSX_TOO_DEEP)
        self.assertIn("같은 NSX 를 읽었습니다", out["reply"])
        self.assertEqual(out["next"], [self.SEGMENTS])
        self.assertEqual(targets.default_too_deep("vcenter_query")["reply"], targets.DEFAULT_TOO_DEEP)

    def test_the_verdict_is_one_row_of_the_ledger(self):
        import tempfile
        from brcm_mcp import ledger
        saved = {k: os.environ.get(k) for k in ("BRCM_LEDGER", "BRCM_LEDGER_PATH")}
        os.environ.update(BRCM_LEDGER="on", BRCM_LEDGER_PATH=os.path.join(tempfile.mkdtemp(), "ledger.db"))
        ledger.reset()
        try:
            self.alarms(OPEN3)
            lab = with_nsx(self.one)
            lab.ask("ops_query", FINE)
            rows = ledger.get().recent("global", 10)
        finally:
            ledger.reset()
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.assertEqual([(r["tool"], r["request"]) for r in rows], [("ops_query", FINE)])


# ------------------------------------------------------------------ a workload domain's own NSX (review A783r2-1)
WLD_NSX = "ks-wld01-nsx01.rainbow.lab"
MOUNTED_NSX = "ks-nsx9-mgmt.rainbow.lab"


def nsx_copy(rows, how="real", calls=None):
    """An NSX fleet copy on NSX's real product code: the demo manager with alarm rows of its own (`rows`, or the demo's
    list when None), or an NSX that is down, hangs or answers something else. Its sentences go to `calls`."""
    import asyncio
    from fastmcp import FastMCP
    from nsx_mcp.tools import slim_result
    demo = nsx_demo()

    class Manager(demo.FakeNsx):
        async def send(self, prepared):
            path = prepared.url.split("https://nsx", 1)[1].split("?")[0]
            if rows is not None and path == "/api/v1/alarms":
                self.calls.append(path)
                return 200, demo._paged(list(rows)), {}
            return await super().send(prepared)
    cfg = demo.Config(nsx_host="nsx", nsx_user="u", nsx_password="p", max_response_chars=2800, lean_tools=True,
                      read_only=True, spec_source="/nonexistent")
    svc = demo.ToolService(cfg, demo.ApiIndex(), Manager())
    server = FastMCP("nsx-copy")
    calls = [] if calls is None else calls

    @server.tool(name="nsx_query")
    async def nsx_query(request: str, name: str = ""):
        calls.append(request)
        if how == "down":
            raise RuntimeError("NSX Manager unreachable")
        if how == "hang":
            await asyncio.sleep(30)
        if how == "other":
            return dict(NSX_OTHER)
        return slim_result(await svc.query(request=request, name=name, limit=15))
    server.calls = calls
    return server


def give_nsx(lab, domain, server, host=WLD_NSX):
    """`domain`'s NSX account and copy, as fleet.build_targets gives a domain whose SDDC Manager knows its NSX Manager."""
    from brcm_mcp import fleet
    target = next(t for t in lab.targets if t.domain.name == domain)
    target.domain.nsx = fleet.Account(host, "u", "p")
    if server is not None:
        target.servers["nsx"] = server
    return target


def wld_lab(rows=(), how="real", legacy=(), quiet_lab=True):
    """The reviewer's lab: the management and workload domains of one instance (Estate workload=True), the mounted NSX
    on the demo manager, and ks-wld01's own NSX Manager behind the fleet router -- `lab.wld_nsx.calls`."""
    make = (lambda: quiet(TS.Estate, legacy=legacy, workload=True)) if quiet_lab else \
        (lambda: TS.Estate(legacy=legacy, workload=True))
    lab = with_nsx(make)
    lab.wld_nsx = nsx_copy(list(rows) if rows is not None else None, how)
    give_nsx(lab, "ks-wld01", lab.wld_nsx)
    return lab


WLD_ZERO = (f"모두 정상입니다 — Operations 진행 중 알림 0건 · vCenter({MGMT}) 트리거된 알람 0건 · vCenter({WLD}) 트리거된 알람 0건 · "
            "NSX({own}) 알람 0건 · NSX(ks-wld01-nsx01) 알람 0건(지금 값, 로그 패턴은 판정에 넣지 않음). 아래 정리의 vCenter "
            f"알람(3절)은 {MGMT} 의 것입니다. 아래는 같은 것을 읽은 정리입니다.")


class TestTheWorkloadDomainsNsxIsRead(NsxCase):
    """Review A783r2-1: a workload domain with an NSX Manager of its own (fleet Domain.nsx, not the mounted one) had an
    OPEN alarm there under "모두 정상입니다 — … · NSX 알람 0건". The admin's choice (the reviewer's proposal 1): each such
    NSX is read through its copy, by name, as the instance's vCenters are."""

    def setUp(self):
        super().setUp()
        self.alarms([])                                   # the mounted NSX: nothing open

    def test_the_reviewers_lab_is_not_fine_and_names_the_workload_nsx(self):
        lab = wld_lab(OPEN3)
        # The gateway reaches that NSX: the user's own question goes to the copy.
        self.assertTrue(self.said(lab.ask("nsx_query", "ks-wld01 NSX 알람 보여줘")).startswith(
            "[대상(target): ks-sddc9-mgr/ks-wld01] 전체 3개입니다."))
        self.assertEqual(lab.wld_nsx.calls, ["NSX 알람 보여줘"])
        for tool in ("ops_query", "vcenter_query"):
            for q in ("인프라 상태 괜찮아?", "전체 상태 정상이야?"):
                with self.subTest(tool=tool, q=q):
                    del lab.wld_nsx.calls[:]
                    out = lab.ask(tool, q)
                    self.assertEqual(self.first(out), "정상이 아닌 것이 있습니다 — NSX(ks-wld01-nsx01) 알람 3건(CRITICAL 2, HIGH 1). "
                                                      f"아래 정리의 vCenter 알람(3절)은 {MGMT} 의 것입니다. NSX 알람은 정리에 들지 "
                                                      "않습니다 — 'NSX 알람 보여줘' 로 봅니다. 아래는 주요 이슈 정리입니다.")
                    self.assertNotIn("모두 정상입니다", out["reply"])
                    self.assertEqual(out["used"]["verdict"], statefine.NOT_FINE)
                    self.assertEqual(lab.wld_nsx.calls, ["NSX 알람 보여줘"])
                    self.assertEqual(out["used"]["read"][f"nsx_alarms:{WLD_NSX}"], "ok")
                    self.assertEqual(out["used"]["read"]["nsx_alarms"], "ok")

    def test_both_at_zero_are_fine_each_by_name(self):
        lab = wld_lab([alarm(1, "CRITICAL", "RESOLVED")])
        self.assertEqual(self.first(lab.ask("ops_query", FINE)), WLD_ZERO.format(own="ks-m01"))
        # The mounted NSX by its own host when the gateway is configured with it.
        with mock.patch.dict(os.environ, {"NSX_HOST": f"https://{MOUNTED_NSX}"}):
            lab.forget()
            out = lab.ask("ops_query", FINE)
        self.assertEqual(self.first(out), WLD_ZERO.format(own="ks-nsx9-mgmt"))
        self.assertEqual(out["used"]["verdict"], statefine.FINE)

    def test_the_workload_nsx_not_read_is_never_fine(self):
        cases = (("down", "조회가 실패해 읽지 못함"), ("hang", "제때 답하지 않아 읽지 못함"), ("other", "알람 표를 돌려주지 않음"))
        for how, why in cases:
            with self.subTest(how=how), mock.patch.object(issues, "CALL_TIMEOUT", HELD):
                out = wld_lab([], how).ask("ops_query", FINE)
                self.assertEqual(self.first(out), f"확인하지 못한 것이 있어 정상이라고 말할 수 없습니다 — 읽지 못한 것: NSX(ks-wld01-nsx01) "
                                                  f"알람({why}); 읽은 것: Operations 진행 중 알림 0건 · vCenter({MGMT}) 트리거된 알람 0건 · "
                                                  f"vCenter({WLD}) 트리거된 알람 0건 · NSX(ks-m01) 알람 0건. 아래 정리의 vCenter 알람(3절)은 "
                                                  f"{MGMT} 의 것입니다. 아래는 읽은 것의 정리입니다.")
                self.assertEqual(out["used"]["verdict"], statefine.UNKNOWN)

    def test_the_mounted_nsx_shared_is_read_once(self):
        lab = wld_lab(OPEN3)
        give_nsx(lab, "ks-wld01", lab.wld_nsx, host=MOUNTED_NSX.upper())   # the same NSX Manager as the mounted one
        with mock.patch.dict(os.environ, {"NSX_HOST": MOUNTED_NSX}):
            out = lab.ask("ops_query", FINE)
        self.assertEqual(lab.wld_nsx.calls, [])
        self.assertEqual(lab.nsx_calls, ["NSX 알람 보여줘"])
        self.assertEqual(self.first(out), WLD_ZERO.replace(" · NSX(ks-wld01-nsx01) 알람 0건", "").format(own="ks-nsx9-mgmt"))

    def test_two_workload_domains_sharing_one_nsx_are_read_once(self):
        import test_legacy_targets as LT
        from brcm_mcp import fleet
        lab = wld_lab(OPEN3)
        wld2 = LT.vcenter("wld2", [("wld02-cl01", 2, "green")], "9.1.1.0")
        lab.targets.append(fleet.Target(fleet.Domain(SDDC, "ks-wld02", "VI",
                                                     vcenter=fleet.Account("ks-wld02-vc01.rainbow.lab", "u", "p")),
                                        servers={"vcenter": wld2}))
        other = nsx_copy(OPEN3)
        give_nsx(lab, "ks-wld02", other, host=WLD_NSX)
        from brcm_mcp import infra
        infra.configure(lab.targets)                       # the registry takes a copy of the list
        out = lab.ask("ops_query", FINE)
        self.assertEqual(len(lab.wld_nsx.calls) + len(other.calls), 1)
        self.assertEqual(self.first(out).count("NSX(ks-wld01-nsx01) 알람 3건(CRITICAL 2, HIGH 1)"), 1)
        self.assertNotIn("모두 정상입니다", out["reply"])

    def test_a_domain_with_no_account_or_no_copy_is_as_it_was(self):
        for kind in ("no account", "no copy"):
            with self.subTest(kind=kind):
                lab = with_nsx(lambda: quiet(TS.Estate, legacy=(), workload=True))
                if kind == "no copy":
                    give_nsx(lab, "ks-wld01", None)
                out = lab.ask("ops_query", FINE)
                # The reviewer's proposal: left as it is -- the mounted NSX's part, named as the instance has two domains.
                self.assertEqual(self.first(out), WLD_ZERO.replace(" · NSX(ks-wld01-nsx01) 알람 0건", "").format(own="ks-m01"))
                self.assertNotIn("nsx_alarms:", str(out["used"]["read"]))

    def test_one_domain_keeps_the_sentence_as_it_was(self):
        # One domain of the instance: no name, the first sentence as on 67b1c97 (test_no_open_alarm_is_counted_as_zero_and_fine).
        out = with_nsx(lambda: quiet(TS.Estate, legacy=())).ask("ops_query", FINE)
        self.assertEqual(self.first(out), ALL_ZERO)

    def test_on_the_estate_the_instances_line_has_the_workload_nsx(self):
        lab = wld_lab(OPEN3, legacy=("ks-vcs7", "ks-vcs8"))
        out = lab.ask("ops_query", FINE)
        lines = out["reply"].split("\n")
        self.assertEqual(lines[0], f"등록된 인프라 3개 중 1개에 정상이 아닌 것이 있습니다: {SDDC}.")
        self.assertEqual(lines[1], f"- {SDDC}: 정상 아님 — NSX(ks-wld01-nsx01) 알람 3건(CRITICAL 2, HIGH 1)")
        self.assertEqual(lab.wld_nsx.calls, ["NSX 알람 보여줘"])
        self.assertEqual(out["used"]["read"][f"nsx_alarms:{WLD_NSX}"], "ok")
        quiet_estate = wld_lab([], legacy=("ks-vcs7", "ks-vcs8")).ask("ops_query", FINE)["reply"].split("\n")
        self.assertEqual(quiet_estate[1], f"- {SDDC}: 정상 — Operations 진행 중 알림 0건 · vCenter({MGMT}) 트리거된 알람 0건 · "
                                          f"vCenter({WLD}) 트리거된 알람 0건 · NSX(ks-m01) 알람 0건 · NSX(ks-wld01-nsx01) 알람 0건")
        down = wld_lab([], "down", legacy=("ks-vcs7", "ks-vcs8")).ask("ops_query", FINE)["reply"].split("\n")
        self.assertEqual(down[1], f"- {SDDC}: 확인 못 함 — NSX(ks-wld01-nsx01) 알람(조회가 실패해 읽지 못함)")

    def test_under_every_cap_the_workload_nsx_stays_in_the_first_sentence(self):
        for cap in (1000, 1500, 2000, 2800):
            for legacy in ((), ("ks-vcs7", "ks-vcs8")):
                with self.subTest(cap=cap, legacy=legacy), mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": str(cap)}):
                    lab = wld_lab(OPEN3, legacy=legacy)
                    out = lab.ask("ops_query", FINE)
                    if legacy:
                        self.assertEqual(out["reply"].split("\n")[0], f"등록된 인프라 3개 중 1개에 정상이 아닌 것이 있습니다: {SDDC}.")
                        # The shortest shape (the first sentence, `note`, `used.read`) is past 1000 already on 67b1c97.
                        fits = cap >= 1500
                    else:
                        self.assertTrue(self.first(out).startswith(
                            "정상이 아닌 것이 있습니다 — NSX(ks-wld01-nsx01) 알람 3건(CRITICAL 2, HIGH 1)."), self.first(out))
                        # The verdict over a two-domain instance is past 1000 and 1200 already on 67b1c97 (1179 with the
                        # mounted NSX alone): the summary's smallest shape keeps its four sections. Held from 1500.
                        fits = cap >= 1500
                    if fits:
                        self.assertLessEqual(issues.wire_len(out), cap)
                    self.assertNotIn("모두 정상입니다", out["reply"])

    def test_the_call_limit_counts_the_workload_nsx_read(self):
        with mock.patch.object(issues, "MAX_CALLS", 3):
            lab = wld_lab([])
            out = lab.ask("ops_query", FINE)
        self.assertNotIn("모두 정상입니다", out["reply"])
        self.assertEqual(out["used"]["verdict"], statefine.UNKNOWN)
        if not lab.wld_nsx.calls:
            self.assertIn("NSX(ks-wld01-nsx01) 알람(묻지 않음 — 한 답에서 묻는 수를 넘음)", self.first(out))


class TestTheWorkloadNsxsListAfterTheVerdict(NsxCase):
    """The workload NSX read is not the user's turn either: the copy's "나머지" memory becomes the alarm table, and the
    router asks the user's NSX list of that domain again (Target.side_calls, FleetRouter._replay)."""

    SEGMENTS = "ks-wld01 NSX 세그먼트 목록 보여줘"

    def test_the_users_list_of_that_domain_goes_on(self):
        # Twenty alarms: without the replay the copy would go on with alarms 16-20 the user never saw. With
        # VC_ONLY_SITES=0 the workload vCenter is not asked, so only the NSX read tells the router (infra._copy_call).
        for sites in (issues.VC_ONLY_SITES, 0):
            with self.subTest(vc_only_sites=sites), mock.patch.object(issues, "VC_ONLY_SITES", sites):
                self.alarms([])
                lab = wld_lab([alarm(n, "HIGH") for n in range(20)], legacy=("ks-vcs7", "ks-vcs8"))
                self.assertIn("전체 19개 중 15개를 표시합니다.", self.said(lab.ask("nsx_query", self.SEGMENTS)))
                lab.ask("ops_query", FINE)
                self.assertIn("NSX 알람 보여줘", lab.wld_nsx.calls)
                out = lab.ask("nsx_query", "나머지 보여줘")
                self.assertIn("전체 19개 중 16~19번째를 표시합니다.", self.said(out))
                self.assertNotIn("20개", self.said(out))

    def test_past_the_depth_it_says_so_in_nsxs_words(self):
        from brcm_mcp import targets
        lab = wld_lab([])
        target = next(t for t in lab.targets if t.domain.name == "ks-wld01")
        out = targets.nothing_to_continue(target, "nsx_query", self.SEGMENTS, deep=True)
        self.assertIn("'ks-wld01' 에서 보던 NSX 목록을 이어서 보여줄 수 없습니다 — 그 사이 상태 확인이 'ks-wld01' 의 NSX 알람을", out["reply"])
        self.assertNotIn("vCenter", out["reply"])
        self.assertEqual(len(out["next"]), 1)
        # vCenter's words as they were.
        self.assertIn("의 vCenter 에 다른 것(인프라 현황 등)", targets.nothing_to_continue(target, "vcenter_query", deep=True)["reply"])

    def test_without_a_router_and_no_nsx_list_seen_the_reply_names_none(self):
        from brcm_mcp import handover
        self.alarms([alarm(n, "HIGH") for n in range(20)])
        with mock.patch.object(issues, "CALL_TIMEOUT", HELD):
            lab = with_nsx(lambda: self.one(ops="down"))
            lab.ask("ops_query", FINE)
            out = lab.ask("nsx_query", "나머지 보여줘")
        self.assertEqual(out["reply"], handover.NSX_SIDE_NONE["reply"])
        self.assertNotIn("앞의 NSX 목록", out["reply"])


def json_text(out):
    import json
    return json.dumps(out, ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
