"""Password expiry in the main-issues summary (issues.py, admin 12-16 23:00 "주요이슈에 포함시켜").

On the lab NSX Manager admin·audit·root and Cloud Proxy root had expired and eight accounts were close to it, and the
summary said nothing: Operations raises no alert for an account's password, so its tiered list never shows one. The
summary now asks Operations its own password question (#1087's answer: EXPIRED* expired, EXPIRING* expiring) beside the
by-object read and says the expired accounts above the sections, the expiring ones alone under Operations' alerts.

Every product is real here as in test_issues: Operations is product_mcp's ToolService on the fix-1026 fake with the
Fleet password management answer added (the accounts as 159 showed them, 12-16).
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import re
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first
from _caches import forget_tool_caches  # noqa: E402 - fastmcp's tool caches kept every lab built (#1118)
from _clock import chips, still  # noqa: E402
import test_incident as TI                                                        # noqa: E402
import test_issues as TS                                                          # noqa: E402

from brcm_mcp import issues, statefine                                            # noqa: E402

DAY = 86_400_000
SENTENCE = TS.THE_SENTENCE
# (component, fqdn, user, status, days to expiry) -- the lab's four expired and eight expiring, then accounts fine.
LAB_ACCOUNTS = ([("NSX Manager", "ks-nsx9-mgr.rainbow.lab", u, "EXPIRED", -3 + k) for k, u in enumerate(("admin", "audit", "root"))]
                + [("Cloud Proxy", "ks-cp01.rainbow.lab", "root", "EXPIRED", -1)]
                + [("NSX Edge", f"ks-edge0{k}.rainbow.lab", "admin", "EXPIRING_30", 4 + k) for k in range(8)]
                + [("vCenter", "ks-vcs9-mgmt.rainbow.lab", "root", "ACTIVE", 120),
                   ("SDDC Manager", "ks-sddc9-mgr.rainbow.lab", "vcf", "ACTIVE", 200)])
EXPIRING_ONLY = [a for a in LAB_ACCOUNTS if not a[3].startswith("EXPIRED")]
ALL_FINE = [a for a in LAB_ACCOUNTS if a[3] == "ACTIVE"]
# QA r1 (#1096 F1): thirty expired, two with no expiry date, Operations' other spellings of the status.
MANY_EXPIRED = [("ESX", f"esx{k:02d}.rainbow.lab", "root", "EXPIRED", -5) for k in range(30)] + EXPIRING_ONLY
NO_DATE = [("SDDC Manager", "ks-sddc.rainbow.lab", "admin", "EXPIRED", None),
           ("vCenter", "ks-vc.rainbow.lab", "root", "EXPIRED", None)] + ALL_FINE
SPELLINGS = [("NSX Manager", "ks-nsx9-mgr-01.rainbow.lab", "admin", "EXPIRED_30", -2),
             ("NSX Manager", "ks-nsx9-mgr-02.rainbow.lab", "admin", "Expired", -2),
             ("ESX", "esx1.rainbow.lab", "root", "expiring_7", 3), ("ESX", "esx10.rainbow.lab", "root", "EXPIRING", 5)] + ALL_FINE
TOP = "비밀번호 만료 4개 계정(NSX Manager admin·audit·root, Cloud Proxy root) · 곧 만료 8개 — Operations 비밀번호 관리."
WARN = "- 비밀번호 곧 만료 8개 계정(NSX Edge admin(4대) 외 4개) — Operations 비밀번호 관리."


def password_fake(accounts, status=200, delay=0.0):
    """test_incident's Operations fake that also answers Fleet password management's account query. `delay`: seconds the
    answer takes (the question has started -- Operations has cleared its page memory -- and waits on the API). Days
    None: an account with no expiry date (expiryDate 0, as Operations shows SDDC Manager admin)."""

    class PasswordOps(TI.OpsFake):
        async def send(self, prepared):
            if prepared.method == "POST" and str(prepared.url).split("?")[0].endswith("/password-management/accounts/query"):
                if delay:
                    await asyncio.sleep(delay)
                if status != 200:
                    return status, {"message": "service unavailable"}, {}
                now = int(time.time() * 1000)
                return 200, {"vcfPasswordAccounts": [
                    {"accountType": "USER", "displayApplianceType": comp, "applianceFqdn": fqdn, "userName": user,
                     "status": st, "expiryDate": now + days * DAY if days is not None else 0}
                    for comp, fqdn, user, st, days in accounts]}, {}
            return await super().send(prepared)
    return PasswordOps


def lab(accounts=LAB_ACCOUNTS, status=200, quiet=False, delay=0.0, **kw):
    forget_tool_caches()
    with mock.patch.object(TI, "OpsFake", password_fake(accounts, status, delay)):
        if quiet:
            return statefine_quiet(kw)
        return TS.Lab(**kw)


def statefine_quiet(kw):
    async def none():
        return []
    with mock.patch.object(TI, "OPS_ALERTS", []), mock.patch.object(TI.VC_DEMO.Vim, "collect_triggered_alarms",
                                                                     lambda self: none()):
        made = TS.Lab(**kw)
    made.vc_svc.vim.collect_triggered_alarms = none
    return made


class Base(unittest.TestCase):
    KEYS = ("LOGS_MAX_RESPONSE_CHARS", "BRCM_ISSUES_CHARS", "BRCM_ISSUES", "BRCM_ISSUES_PASSWORD", "BRCM_ISSUES_FINE")

    def setUp(self):
        from brcm_mcp import infra
        from brcm_mcp import targets as T
        self._env = {k: os.environ.get(k) for k in self.KEYS}
        os.environ["LOGS_MAX_RESPONSE_CHARS"] = "2800"
        for k in self.KEYS[1:]:
            os.environ.pop(k, None)
        infra.configure([])
        T.configure([])

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class TestExpiredAccountsAreSaidFirst(Base):

    def test_the_lab_four_expired_and_eight_expiring(self):
        the = lab()
        out = the.ask("ops_query", SENTENCE)
        lines = out["reply"].split("\n")
        self.assertEqual(out["used"]["source"], "gateway-issues")
        self.assertEqual(out["used"]["read"]["ops_passwords"], "ok")
        # Above the sections: after the title and the overlap line, before Operations' alerts.
        self.assertIn(TOP, lines)
        self.assertLess(lines.index(TOP), lines.index("1. 진행 중 알림(Operations)"))
        self.assertTrue(lines[0].startswith("VCF 인프라 주요 이슈 -- "))
        self.assertNotIn("곧 만료 8개 계정", out["reply"])                      # the expiring count rides on the one line
        # Its chip lists them, right after the alert chips; the page of Operations' list is still offered.
        self.assertIn(issues.PASSWORD_EXPIRED_CHIP, out["next"])
        self.assertIn("나머지 보여줘", out["next"])
        self.assertLessEqual(issues.wire_len(out), 2800)

    def test_the_chip_answers_what_the_line_says(self):
        the = lab()
        out = the.ask("ops_query", SENTENCE)
        self.assertIn(issues.PASSWORD_EXPIRED_CHIP, out["next"])
        chip = the.ask("ops_query", issues.PASSWORD_EXPIRED_CHIP)
        self.assertTrue(chip["reply"].startswith("만료된 계정 4개, 만료 임박 계정 8개입니다."), chip["reply"][:80])
        self.assertIn("| NSX Manager | ks-nsx9-mgr.rainbow.lab | admin | EXPIRED |", chip["reply"])
        # Expiring alone, the chip is last of the answer's own: at the lab's 2,800 the warning line itself takes the
        # room it would have had (charts.attach drops product chips from the end first), so it is seen with room.
        os.environ["BRCM_ISSUES_CHARS"] = "4000"
        the = lab(EXPIRING_ONLY)
        out = the.ask("ops_query", SENTENCE)
        self.assertEqual([c for c in out["next"] if "차트" not in c and "그래프" not in c][-1], issues.PASSWORD_EXPIRING_CHIP)
        chip = the.ask("ops_query", issues.PASSWORD_EXPIRING_CHIP)
        self.assertTrue(chip["reply"].startswith("만료 임박 계정 8개, 만료된 계정 0개입니다."), chip["reply"][:80])

    def test_the_rest_still_pages_operations_list(self):
        # The password question is asked before the tiered list: after it, Operations' "나머지 보여줘" memory would be
        # the password answer's, and the chip would page nothing.
        the = lab()
        the.ask("ops_query", SENTENCE)
        ops = [c[1] for c in the.calls if c[0] == "ops_query"]
        self.assertEqual(ops[-1], issues.OPS_LIST_REQUEST)
        self.assertEqual(sorted(ops[:2]), sorted([issues.OPS_BY_OBJECT_REQUEST, issues.PASSWORD_REQUEST]))
        second = the.ask("logs_query", "나머지 보여줘")
        self.assertTrue(str(second.get("reply", "")).startswith("알림(Alerts) 이어서(continued): IMMEDIATE 3건 중"), second)

    def test_at_a_small_cap_the_line_stays_without_names(self):
        os.environ["BRCM_ISSUES_CHARS"] = "1500"
        out = lab().ask("ops_query", SENTENCE)
        self.assertLessEqual(issues.wire_len(out), 1500)
        self.assertIn("비밀번호 만료 4개 계정", out["reply"])
        self.assertIn("곧 만료 8개", out["reply"])


class TestExpiringAloneIsAWarning(Base):

    def test_under_operations_alerts_and_not_above(self):
        out = lab(EXPIRING_ONLY).ask("ops_query", SENTENCE)
        lines = out["reply"].split("\n")
        self.assertIn(WARN, lines)
        self.assertLess(lines.index("1. 진행 중 알림(Operations)"), lines.index(WARN))
        self.assertLess(lines.index(WARN), lines.index("2. 지난 7일 로그(Logs)"))
        self.assertNotIn("비밀번호 만료 ", out["reply"].split("1. 진행 중 알림(Operations)")[0])
        self.assertNotIn(issues.PASSWORD_EXPIRED_CHIP, out.get("next") or [])
        self.assertLessEqual(issues.wire_len(out), 2800)


class TestNoLineWhenThereIsNothingOrItWasNotRead(Base):
    """Nothing expired or expiring, and a read that failed, give the summary as it was -- byte for byte the summary of
    BRCM_ISSUES_PASSWORD=off. A failed read is no line: never "만료된 계정 없음" from a read not made."""

    def reply_off(self):
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_PASSWORD": "off"}):
            the = lab(ALL_FINE)
            out = the.ask("ops_query", SENTENCE)
        self.assertNotIn(issues.PASSWORD_REQUEST, [c[1] for c in the.calls])
        self.assertNotIn("ops_passwords", out["used"]["read"])
        return still(out["reply"]), chips(out)

    def test_none_expired_or_expiring(self):
        off = self.reply_off()
        the = lab(ALL_FINE)
        out = the.ask("ops_query", SENTENCE)
        self.assertIn(issues.PASSWORD_REQUEST, [c[1] for c in the.calls])        # asked, and nothing to say
        self.assertNotIn("ops_passwords", out["used"]["read"])
        self.assertEqual((still(out["reply"]), chips(out)), off)

    def test_operations_could_not_answer(self):
        off = self.reply_off()
        for how in (dict(status=503), dict(accounts=[], ops="down")):
            with self.subTest(how=how):
                out = lab(**how).ask("ops_query", SENTENCE)
                self.assertNotIn("비밀번호", out["reply"])
                if "ops" not in how:
                    self.assertEqual((still(out["reply"]), chips(out)), off)

    def test_operations_not_mounted_asks_nothing(self):
        the = lab(mounted=("vcenter", "logs"))
        out = the.ask("vcenter_query", SENTENCE)
        self.assertNotIn("ops_passwords", out["used"]["read"])
        self.assertNotIn("비밀번호", out["reply"])


def drawings(chips):
    return [c for c in chips or [] if "차트" in c or "그래프" in c]


class TestTheLineKeepsTheProductChips(Base):
    """At 2,800 the password line lengthens the reply; charts.attach then made room for its drawing chips by dropping the
    answer's own chips from the end -- "왜 문제야?" (the most urgent alarm's action), the log chip, the password chip
    itself (#1096 QA F1). With the line, the answer's own chips stay and the drawings take what room is left, as for an
    infrastructure's titled answer (R718-4)."""

    def own_chips_off(self):
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_PASSWORD": "off"}):
            out = lab(ALL_FINE).ask("ops_query", SENTENCE)
        own = [c for c in out["next"] if c not in drawings(out["next"])]
        self.assertEqual(len(own), 3, out["next"])                    # the log chip, "왜 문제야?", "나머지 보여줘"
        return own

    def test_every_shape_of_the_line(self):
        own = self.own_chips_off()
        for name, accounts, chip in (("thirty expired", MANY_EXPIRED, issues.PASSWORD_EXPIRED_CHIP),
                                     ("expiring alone", EXPIRING_ONLY, issues.PASSWORD_EXPIRING_CHIP),
                                     ("no expiry date", NO_DATE, issues.PASSWORD_EXPIRED_CHIP),
                                     ("other spellings", SPELLINGS, issues.PASSWORD_EXPIRED_CHIP),
                                     ("the lab", LAB_ACCOUNTS, issues.PASSWORD_EXPIRED_CHIP)):
            with self.subTest(name):
                out = lab(accounts).ask("ops_query", SENTENCE)
                self.assertIn("비밀번호", out["reply"])
                self.assertLessEqual(issues.wire_len(out), 2800)
                for c in own + [chip]:
                    self.assertIn(c, out["next"])
                # The drawings come after the answer's own chips, never in their place.
                self.assertEqual(out["next"][:len(out["next"]) - len(drawings(out["next"]))],
                                 [c for c in out["next"] if c not in drawings(out["next"])])
        # The lab's answer keeps every drawing chip too, as it did.
        self.assertEqual(len(drawings(lab().ask("ops_query", SENTENCE)["next"])), 3)

    def test_a_read_that_timed_out_is_the_summary_without_it(self):
        # 12 seconds against a 10-second limit on 159's shape: `used.read` kept "timeout", and that key alone pushed
        # "왜 문제야?" out at 2,800. Not read is no line and no key -- the summary of BRCM_ISSUES_PASSWORD=off.
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_PASSWORD": "off"}):
            off = lab(ALL_FINE).ask("ops_query", SENTENCE)
        with mock.patch.object(issues, "CALL_TIMEOUT", 0.5):
            out = lab(delay=2.0).ask("ops_query", SENTENCE)
        self.assertNotIn("ops_passwords", out["used"]["read"])
        self.assertEqual(sorted(out["used"]["read"]), sorted(off["used"]["read"]))
        self.assertEqual((still(out["reply"]), chips(out)), (still(off["reply"]), chips(off)))


class TestTheSlowPasswordRead(Base):
    """A slow password read is waited for before the tiered list starts (#1096 QA F3 asked whether it could be left
    running beside the list; it cannot be safely): the list is still the last Operations question and its page stays."""

    def test_the_page_is_the_list_after_a_slow_password_read(self):
        the = lab(delay=0.4)
        out = the.ask("ops_query", SENTENCE)
        self.assertIn(TOP, out["reply"])
        read = list(out["used"]["read"])
        self.assertLess(read.index("ops_passwords"), read.index("ops_alerts"))     # the list ended last
        second = the.ask("ops_query", "나머지 보여줘")
        self.assertTrue(str(second.get("reply", "")).startswith("알림(Alerts) 이어서(continued): IMMEDIATE 3건 중"), second)


class TestTheCallLimit(unittest.TestCase):
    """The password read has a call of its own (#1096 QA F4): under the limit it never takes the place of the verdict's
    side reads (another vCenter of the infrastructure, statefine.py)."""

    def test_the_side_read_keeps_its_call(self):
        async def call(tool, arguments):
            return {"ok": True, "status": "ok", "reply": "만료 임박 계정 0개, 만료된 계정 1개입니다."
                    if arguments["request"] == issues.PASSWORD_REQUEST else "-"}

        async def side(ask):
            await asyncio.sleep(0.05)               # after the lanes have taken theirs
            return await ask("other_vcenter", "vcenter_query", {"request": issues.VC_ALARM_REQUEST})

        # Three: the by-object read, the list and the side read -- the calls the summary had before the password read.
        with mock.patch.object(issues, "MAX_CALLS", 3):
            out = asyncio.run(issues.run(call, {"ops": True}, SENTENCE, lead_of=lambda ops, alarms, besides: "", side=side))
        self.assertEqual(out["used"]["read"]["ops_passwords"], "ok")
        self.assertEqual(out["used"]["read"]["other_vcenter"], "ok")


class TestTheVerdict(Base):
    """"괜찮아?" reads the same summary: expired accounts are something not fine -- "모두 정상" was said over them."""

    def test_expired_is_not_fine(self):
        out = lab(quiet=True).ask("ops_query", "상태 괜찮아?")
        first = out["reply"].split("\n")[0]
        self.assertEqual(first, "정상이 아닌 것이 있습니다 — 비밀번호 만료 계정 4개. 아래는 주요 이슈 정리입니다.")
        self.assertEqual(out["used"]["verdict"], statefine.NOT_FINE)
        self.assertIn(TOP, out["reply"])

    def test_expiring_alone_or_not_read_leaves_the_verdict(self):
        fine = ("모두 정상입니다 — Operations 진행 중 알림 0건 · vCenter 트리거된 알람 0건(지금 값, 로그 패턴은 판정에 넣지 않음). "
                "아래는 같은 것을 읽은 정리입니다.")
        for how in (dict(accounts=EXPIRING_ONLY), dict(status=503), dict(accounts=ALL_FINE)):
            with self.subTest(how=how):
                out = lab(quiet=True, **how).ask("ops_query", "상태 괜찮아?")
                self.assertEqual(out["reply"].split("\n")[0], fine)


def without_the_route():
    """The gateway as main had it: no logs_query password rung (the comparison for every sentence left to Logs)."""
    from brcm_mcp import handover
    return mock.patch.object(handover, "_RUNGS", tuple(r for r in handover._RUNGS if r is not handover._logs_password))


_DAYS = re.compile(r"\| -?\d+일 \|")


def table(text):
    """The reply without the clock and the days-left column: Operations counts days from the moment it answers, and an
    account due exactly N days from the fake's clock is N or N-1 days a few milliseconds later."""
    return still(_DAYS.sub("| N일 |", str(text)))


def ops_asked(the, before):
    return [c[1] for c in the.calls[before:] if c[0] == "ops_query"]


# Checklist forms (docs/KOREAN-PHRASING-CHECKLIST.md) of the accounts question, each taken from logs_query to Operations.
TAKEN = {
    "the chips and Operations' own": [issues.PASSWORD_EXPIRED_CHIP, issues.PASSWORD_EXPIRING_CHIP, issues.PASSWORD_REQUEST],
    "spacing": ["비밀번호만료된계정보여줘", "비밀번호 만료임박 계정", "비밀번호 만료 계정 목록"],
    "particles and endings": ["비밀번호가 만료된 계정 보여주세요", "비밀번호 만료된 계정 있나요?", "비밀번호 만료가 임박한 계정 알려주세요",
                              "비밀번호 만료된 계정 몇 개야?", "비밀번호 만료된 계정 좀 보여줄래요",
                              # #1118 QA F1: 몇 개 with a space before 있어, 개수, 다/전부, 보여줘요; F4: the particle 만.
                              "비밀번호 만료된 계정 몇 개 있어?", "비밀번호 만료된 계정은 몇 개 있나요?", "비밀번호 만료된 계정 개수",
                              "비밀번호 만료 계정 다 보여줘", "비밀번호 만료된 계정 전부 보여줘", "비밀번호 만료된 계정 보여줘요",
                              "비밀번호 만료된 계정만 보여줘", "비밀번호 만료됐거나 임박한 계정 보여줘"],
    "other words for it": ["패스워드 만료 임박 계정 알려줘", "비번 만료된 계정 보여줘", "만료된 비밀번호 계정 보여줘", "곧 만료될 비밀번호 계정",
                           "계정 비밀번호 만료 현황 보여줘", "비밀번호 만료 예정 계정 목록"],
    "scope": ["VCF 비밀번호 만료 계정 현황", "전체 비밀번호 만료된 계정 보여줘", "모든 비밀번호 만료 임박 계정 알려줘",
              "VCF 전체 비밀번호 만료된 계정 보여줘", "VCF 전체의 비밀번호 만료 계정 몇 개야"],
    "English and case": ["expired password accounts", "Show me expired password accounts", "Password accounts expiring soon",
                         "password expired accounts", "accounts with expired passwords", "Password 만료된 계정 보여줘"],
    "full-width mark": ["비밀번호 만료된 계정 보여줘？"],
}
# Logs keeps these as on main: the lines themselves, or a sentence the closed list does not read whole.
KEPT = {
    "log search": ["비밀번호 만료 로그 찾아줘", "password expired 메시지 검색", "비밀번호 만료된 계정 로그 보여줘",
                   "비밀번호 만료 이벤트 보여줘", "비밀번호 만료 오류", "password expired log", "show password expired events",
                   "비밀번호 만료된 계정 찾아줘"],
    "negation and setting aside": ["비밀번호 만료 안 된 계정 보여줘", "비밀번호 만료되지 않은 계정", "비밀번호 만료된 계정 말고 보여줘",
                                   "not expired password accounts", "accounts without expired passwords"],
    "head of the ask": ["비밀번호 만료 계정 확인 방법", "비밀번호 만료 정책 보여줘", "비밀번호 계정 보여줘"],
    "period and name": ["어제 비밀번호 만료된 계정", "esx08 비밀번호 만료된 계정", "지난 7일 비밀번호 만료된 계정 보여줘"],
    "two clauses and a fault": ["비밀번호 만료된 계정 그리고 인증서", "비밀번호 만료 계정 로그인 실패", "비밀번호 만료돼서 로그인 안 돼",
                                "비밀번호 만료된 계정 나머지 보여줘"],
    "condition": ["비밀번호 만료되면 계정 잠겨?"],
    # Once expired is history in the lines; Operations' table is today's status (#1118 QA F2).
    "the past": ["비밀번호 만료됐던 계정 있어?", "비밀번호 만료되었던 계정 보여줘"],
    "a count of log lines": ["비밀번호 만료 계정 로그 몇 개야"],
    # Operations reads its password words unspaced: asked "비밀 번호 …" it answers something else, so it is not asked.
    "a spacing Operations does not read": ["비밀 번호 만료 계정 목록", "패스 워드 만료된 계정"],
    "encryption is no password": ["vSAN 암호화 만료 계정"],
}


class TestTheChipAskedOfLogs(Base):
    """#1096 QA F2: the summary's password chip pressed with logs_query was Logs' 24-hour search ("전체 7줄 중 …"),
    not the accounts. Asked of logs_query it is Operations' table now, as from vcenter_query and ops_query."""

    def test_the_chips_after_the_summary_from_logs_query(self):
        the = lab()
        out = the.ask("logs_query", SENTENCE)
        self.assertIn(issues.PASSWORD_EXPIRED_CHIP, out["next"])
        for chip, head in ((issues.PASSWORD_EXPIRED_CHIP, "만료된 계정 4개, 만료 임박 계정 8개입니다."),
                           (issues.PASSWORD_EXPIRING_CHIP, "만료 임박 계정 8개, 만료된 계정 4개입니다.")):
            before = len(the.calls)
            got = the.ask("logs_query", chip)
            self.assertTrue(str(got.get("reply", "")).startswith(head), str(got.get("reply", ""))[:120])
            self.assertIn("| NSX Manager | ks-nsx9-mgr.rainbow.lab | admin | EXPIRED |", got["reply"])
            self.assertEqual(ops_asked(the, before), [chip])
            self.assertNotIn("logs_query", [c[0] for c in the.calls[before:]])

    def test_the_same_table_as_from_ops_query(self):
        for chip in (issues.PASSWORD_EXPIRED_CHIP, issues.PASSWORD_EXPIRING_CHIP):
            got = lab().ask("logs_query", chip)
            ops = lab().ask("ops_query", chip)
            self.assertEqual(table(got["reply"]), table(ops["reply"]))
            self.assertEqual(chips(got), chips(ops))

    def test_every_form_of_the_accounts_question(self):
        for form, sentences in TAKEN.items():
            for s in sentences:
                with self.subTest(form=form, sentence=s):
                    self.assertTrue(issues.asks_password_accounts(s))
                    the = lab()
                    got = the.ask("logs_query", s)
                    self.assertEqual(ops_asked(the, 0), [s])
                    self.assertRegex(str(got.get("reply", "")), r"^만료(?:된| 임박) 계정 \d+개, ")


class TestLogsKeepsTheRest(Base):
    """Everything else is main's answer, byte for byte: the log search the rung must not take, the sentence from the
    other tools, an Operations that is not there or has no password table, a name the model put in `name`."""

    def same_as_main(self, tool, sentence, **kw):
        args = kw.pop("args", {})
        with without_the_route():
            main = lab(**kw).ask(tool, sentence, **args)
        the = lab(**kw)
        got = the.ask(tool, sentence, **args)
        self.assertEqual(table(got.get("reply")), table(main.get("reply")), sentence)
        self.assertEqual({k: v for k, v in got.items() if k != "reply"} | {"used": None, "next": chips(got)},
                         {k: v for k, v in main.items() if k != "reply"} | {"used": None, "next": chips(main)}, sentence)
        return the, got

    def test_a_log_search_and_every_other_shape_stay_with_logs(self):
        for form, sentences in KEPT.items():
            for s in sentences:
                with self.subTest(form=form, sentence=s):
                    self.assertFalse(issues.asks_password_accounts(s))
                    the, _ = self.same_as_main("logs_query", s)
                    self.assertEqual(ops_asked(the, 0), [])

    def test_asked_of_vcenter_or_operations_it_is_as_it_was(self):
        for tool in ("vcenter_query", "ops_query"):
            for s in (issues.PASSWORD_EXPIRED_CHIP, issues.PASSWORD_EXPIRING_CHIP, "비밀번호 만료 로그 찾아줘"):
                with self.subTest(tool=tool, sentence=s):
                    self.same_as_main(tool, s)

    def test_no_operations_or_no_table_is_logs_answer(self):
        for how in (dict(mounted=("vcenter", "logs")), dict(status=503), dict(ops="down")):
            with self.subTest(how=how):
                the, got = self.same_as_main("logs_query", issues.PASSWORD_EXPIRED_CHIP, **how)
                self.assertNotRegex(str(got.get("reply", "")), r"^만료(?:된| 임박) 계정 \d+개, ")
        # Operations was asked and its answer dropped: the next "나머지" is not Operations' (the turn was put back).
        the = lab(status=503)
        the.ask("logs_query", issues.PASSWORD_EXPIRED_CHIP)
        with without_the_route():
            main = lab(status=503)
            main.ask("logs_query", issues.PASSWORD_EXPIRED_CHIP)
            want = main.ask("logs_query", "나머지 보여줘")
        self.assertEqual(still(str(the.ask("logs_query", "나머지 보여줘").get("reply"))), still(str(want.get("reply"))))

    def test_the_switch_off_asks_operations_nothing(self):
        # BRCM_ISSUES_PASSWORD=off: no password call to Operations anywhere -- the chip asked of logs_query is Logs' answer.
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_PASSWORD": "off"}):
            for chip in (issues.PASSWORD_EXPIRED_CHIP, issues.PASSWORD_EXPIRING_CHIP):
                with self.subTest(chip=chip):
                    the, got = self.same_as_main("logs_query", chip)
                    self.assertEqual(ops_asked(the, 0), [])
                    self.assertNotRegex(str(got.get("reply", "")), r"^만료(?:된| 임박) 계정 \d+개, ")

    def test_a_hung_operations_does_not_hold_logs_answer(self):
        # #1118 QA F3: with no limit a hung Operations (30 s here) held the chip asked of logs_query as long as it hung;
        # main answers from Logs without asking Operations. Past the limit it is main's answer.
        with mock.patch.object(issues, "CALL_TIMEOUT", 0.5):
            started = time.monotonic()
            the, got = self.same_as_main("logs_query", issues.PASSWORD_EXPIRED_CHIP, ops="hang")
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(ops_asked(the, 0), [issues.PASSWORD_EXPIRED_CHIP])
        self.assertNotRegex(str(got.get("reply", "")), r"^만료(?:된| 임박) 계정 \d+개, ")

    def test_an_answer_that_is_not_the_table_leaves_nothing_behind(self):
        # #1118 QA F4: Operations answers, without an error, something that is not its password table (an Operations
        # whose spec has no password API answers the sentence some other way). That answer is dropped: the chip is
        # Logs' answer, and what follows is main's -- after the summary, "나머지" from each tool goes on with what the
        # summary promised (Turn.ops_next, put back), and the chips under it are as on main.
        async def other(self, request, budget):
            return {"ok": True, "status": "ok", "reply": "Operations 사용자 3명입니다.\n\n| 사용자 |\n|---|\n| admin |",
                    "next": ["나머지 보여줘"]}

        from product_mcp import tools as ops_tools
        for tool in ("logs_query", "ops_query", "vcenter_query"):
            with self.subTest(rest_from=tool), mock.patch.object(ops_tools.ToolService, "_password_query", other):
                runs = []
                for route in (False, True):
                    with contextlib.ExitStack() as stack:
                        if not route:
                            stack.enter_context(without_the_route())
                        the = lab()
                        runs.append((the, [the.ask("logs_query", SENTENCE), the.ask("logs_query", issues.PASSWORD_EXPIRED_CHIP),
                                           the.ask(tool, "나머지 보여줘")]))
                (_, want), (the, got) = runs
                self.assertIn(("ops_query", issues.PASSWORD_EXPIRED_CHIP), [c[:2] for c in the.calls])
                for g, w in zip(got[1:], want[1:]):
                    self.assertEqual(table(g.get("reply")), table(w.get("reply")))
                    self.assertEqual(chips(g), chips(w))

    def test_a_dropped_answer_does_not_name_the_starting_questions(self):
        # The same dropped answer, and Logs then answers the chip with an error that offers nothing: the starting
        # questions under it are Logs' (the tool the model called), as on main -- not Operations', whose answer the user
        # never saw (starter.FROM).
        async def other(self, request, budget):
            return {"ok": True, "status": "ok", "reply": "Operations 사용자 3명입니다."}

        real = TI.TL.LogsService.query

        async def logs_says_nothing(self, request, *a, **kw):
            if request == issues.PASSWORD_EXPIRED_CHIP:
                return {"error": "no_data", "suggested_reply": "로그를 읽지 못했습니다."}
            return await real(self, request, *a, **kw)

        from product_mcp import tools as ops_tools
        with mock.patch.object(ops_tools.ToolService, "_password_query", other), \
                mock.patch.object(TI.TL.LogsService, "query", logs_says_nothing):
            with without_the_route():
                want = lab().ask("logs_query", issues.PASSWORD_EXPIRED_CHIP)
            the = lab()
            got = the.ask("logs_query", issues.PASSWORD_EXPIRED_CHIP)
        self.assertEqual(ops_asked(the, 0), [issues.PASSWORD_EXPIRED_CHIP])
        self.assertTrue(want.get("next"), want)
        self.assertEqual(chips(got), chips(want))
        self.assertEqual(table(got.get("suggested_reply") or got.get("reply")),
                         table(want.get("suggested_reply") or want.get("reply")))

    def test_a_name_in_the_arguments_stays_with_logs(self):
        the, _ = self.same_as_main("logs_query", issues.PASSWORD_EXPIRED_CHIP, args={"name": "esx08"})
        self.assertEqual(ops_asked(the, 0), [])


class TestReaders(unittest.TestCase):

    def reply(self, head, rows):
        table = ["| 만료일(Expiry) | 남은 일수(Days) | 구성 요소(Component) | FQDN | 계정(Account) | 상태(Status) |",
                 "|---|---|---|---|---|---|"]
        return {"ok": True, "status": "ok", "reply": head + "\n\n" + "\n".join(
            table + [f"| 2026-12-1{k} | -1일 | {c} | {f} | {u} | {s} |" for k, (c, f, u, s) in enumerate(rows)])}

    def test_either_order_of_the_head_and_any_expired_status(self):
        rows = [("NSX Manager", "a.lab", "admin", "EXPIRED_30"), ("ESX", "esx08.lab", "root", "expiring_7")]
        for head in ("만료 임박 계정 1개, 만료된 계정 1개입니다. · 표 내역(Table) …", "만료된 계정 1개, 만료 임박 계정 1개입니다."):
            got = issues.read_passwords(self.reply(head, rows))
            self.assertEqual((got["expired"], got["expiring"]), (1, 1), head)
            self.assertEqual([r["user"] for r in got["expired_rows"]], ["admin"])
            self.assertEqual([r["user"] for r in got["expiring_rows"]], ["root"])

    def test_another_answer_is_not_read(self):
        head = "만료 임박 계정 1개, 만료된 계정 1개입니다."
        for payload in (None, {"ok": False, "error": "request_failed", "detail": "비밀번호 계정 조회가 실패했습니다."},
                        # The password head on an answer that says it did not succeed is not a count (#1096 QA F4).
                        {"ok": False, "reply": head}, {"reply": head}, {"ok": True, "error": "partial", "reply": head},
                        {"ok": True, "reply": "VCF 인증서 57개 …"}, {"ok": True, "reply": "암호화 상태는 …"}):
            self.assertIn("error", issues.read_passwords(payload), payload)
            self.assertEqual(issues.password_line(issues.read_passwords(payload)), ("", ""))

    def test_many_names_and_the_same_user_on_two_appliances(self):
        rows = [{"component": "NSX Manager", "fqdn": f"nsx0{k}.lab", "user": "root"} for k in (1, 2)] + [
            {"component": "Cloud Proxy", "fqdn": "cp.lab", "user": "root"},
            {"component": "ESX", "fqdn": "esx08.lab", "user": "root"}, {"component": "ESX", "fqdn": "esx09.lab", "user": "vcf"}]
        top, warn = issues.password_line({"expired": 7, "expiring": 0, "expired_rows": rows, "expiring_rows": []})
        self.assertEqual(top, "비밀번호 만료 7개 계정(NSX Manager root(2대), Cloud Proxy root, ESX root 외 3개) "
                              "— Operations 비밀번호 관리.")
        self.assertEqual(warn, "")
        # The table named none of them (no expiry date): the count alone, no empty parentheses.
        top, _ = issues.password_line({"expired": 2, "expiring": 1, "expired_rows": [], "expiring_rows": []})
        self.assertEqual(top, "비밀번호 만료 2개 계정 · 곧 만료 1개 — Operations 비밀번호 관리.")
        self.assertEqual(issues.password_line({"expired": 2, "expiring": 1, "expired_rows": rows}, terse=True)[0],
                         "비밀번호 만료 2개 계정 · 곧 만료 1개.")


if __name__ == "__main__":
    unittest.main()
