"""A registered infrastructure's name with one letter wrong is read as the registered name (infratypo.py; the admin's
decisions 2026-11-21 18:06 and 20:30 asked back, 11-23 15:29 "한글자 틀린 인프라 권고대로 진행" reads it).

159, 11-21 15:43 and 18:10: the user's "ks-sddc9-mgr.rainbow.lab 주요 이슈 정리해줘" reached ops_query as
"ks-sddd9-mgr.rainbow.lab 주요 이슈 정리해줘" (name the same), and the answer was Operations' "'ks-sddd9-mgr…' 이름의
객체 0개 — 전체 알림 34건" instead of that infrastructure's summary (#768 G-58). Asked back, the model misspelt the chip
again ("ks-sddg9", "ks-sdd09") and printed the chip sentence as its answer (#790, 11-23, run 45122862943). The lab is
test_issues' Estate: the admin's three infrastructures with every product real.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _checkout  # noqa: E402,F401 - this checkout's sources first
import test_issues as TI                                             # noqa: E402  (the estate, the real products)

from brcm_mcp import infra, infratypo, ledger                        # noqa: E402
from brcm_mcp.vmtopo import wire_len                                 # noqa: E402

SDDC, VCS7, VCS8 = TI.SDDC, TI.VCS7, TI.VCS8
SAID = "ks-sddd9-mgr.rainbow.lab"                                    # what the model sent on 159 (11-21)
SAID790 = "ks-sddg9-mgr.rainbow.lab"                                 # and on 11-23 (#790)
ISSUES = "주요 이슈 정리해줘"
PROBE = "vm-topology-only"                                           # the one call a question may make: is it a VM?


def off():
    return mock.patch.dict(os.environ, {"BRCM_INFRA_TYPO": "off"})


def ask_back():
    return mock.patch.dict(os.environ, {"BRCM_INFRA_TYPO_ASK": "on"})


def asked(out):
    """The registered name the answer asks about, "" when the answer is not that question."""
    used = out.get("used") or {}
    return used.get("registered", "") if used.get("source") == infratypo.ASK_SOURCE else ""


def read(out):
    """The registered name the answer read the sentence's name as, "" when it read none."""
    return ((out.get("used") or {}).get("read_as") or {}).get("registered", "")


def line(said, label):
    return f"'{said}' 를 등록된 인프라 '{label}' 로 읽었습니다."


SCOPE = " 이 인프라의 Operations 전체를 조회했습니다."


def scope_line(label):
    return f"'{label}' 는 등록된 인프라 이름이라 이 인프라의 Operations 전체를 조회했습니다."


def short(said, label):
    return f"('{said}' → '{label}')"


def unread(out):
    """`out` without the read-as line and its `used` entry: what the right spelling answers."""
    got = dict(out)
    used = dict(got.get("used") or {})
    used.pop("read_as", None)
    used.pop("scope", None)
    got["used"] = used
    first, _, rest = str(got.get("reply") or "").partition("\n")
    if first.endswith("로 읽었습니다.") or first.endswith(SCOPE) or first.startswith("('"):
        got["reply"] = rest
    return got


class TestOneEdit(unittest.TestCase):
    def test_one_substitution_insertion_deletion_or_swap(self):
        for a, b, touched in (("ks-sddd9-mgr", "ks-sddc9-mgr", "dc"), ("ks-sdc9-mgr", "ks-sddc9-mgr", "d"),
                              ("ks-sdddc9-mgr", "ks-sddc9-mgr", "d"), ("ks-sddc9-mrg", "ks-sddc9-mgr", "rg"),
                              ("ks-sdd09-mgr", "ks-sddc9-mgr", "0c"), ("ks-vcs8", "ks-vcs7", "87")):
            with self.subTest(a=a):
                self.assertEqual(infratypo._one_edit(a, b), touched)
        for a, b in (("ks-sddc9-mgr", "ks-sddc9-mgr"), ("ks-sdd09-mgt", "ks-sddc9-mgr"), ("ks-sddc9", "ks-sddc9-mgr"),
                     ("rk-sddc9-mrg", "ks-sddc9-mgr")):
            with self.subTest(a=a):
                self.assertIsNone(infratypo._one_edit(a, b))

    def test_an_edit_of_digits_alone_is_another_machine(self):
        self.assertTrue(infratypo._slip("ks-sdd09-mgr", "ks-sddc9-mgr"))      # a letter became a digit: a slip
        for a, b in (("ks-vcs8", "ks-vcs7"), ("ks-vcs", "ks-vcs7"), ("ks-vcs77", "ks-vcs7"), ("esx12", "esx21")):
            with self.subTest(a=a):
                self.assertFalse(infratypo._slip(a, b))


class TestTheNameAsTheModelSentIt(TI.EstateCase):
    def same_as_right(self, tool, q, right, out, **args):
        """The answer to the misspelt sentence is the right sentence's, under one line -- reply, chips, error, source."""
        want = TI.Estate().ask(tool, right, **args)
        got = unread(out)
        for key in ("reply", "next", "error", "headline"):
            self.assertEqual(TI.still(str(got.get(key))), TI.still(str(want.get(key))), (q, key))
        self.assertEqual((got.get("used") or {}).get("source"), (want.get("used") or {}).get("source"))

    def test_790_the_name_is_read_as_the_registered_one_and_the_summary_answers(self):
        lab = TI.Estate()
        out = lab.ask("ops_query", f"{SAID790} {ISSUES}", name=SAID790)
        first, _, rest = out["reply"].partition("\n")
        self.assertEqual(first, line(SAID790, SDDC))
        self.assertTrue(rest.startswith(f"{SDDC} 인프라 주요 이슈 -- "), rest[:200])
        self.assertEqual(out["used"]["source"], "gateway-issues")
        self.assertEqual(out["used"]["read_as"], {"said": SAID790, "registered": SDDC})
        self.assertLessEqual(wire_len(out), 2800)                       # the line is inside the cap
        self.assertNotIn("sddg9", rest)
        self.assertNotIn("sddg9", " ".join(out.get("next") or []))
        self.assertNotIn("객체 0개", out["reply"])
        # One probe (is it a VM?), then the very calls the right spelling makes.
        self.assertEqual(lab.calls[0], ("vcenter_query", f"{SAID790} VM 토폴로지 [{PROBE}]", SAID790))
        right = TI.Estate()
        right.ask("ops_query", f"{SDDC} {ISSUES}", name=SDDC)
        self.assertEqual(lab.calls[1:], right.calls)
        self.assertEqual(lab.vc7.calls + lab.vc8.calls, right.vc7.calls + right.vc8.calls)

    def test_790_with_room_the_answer_is_the_right_spellings_byte_for_byte(self):
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": "4000"}):
            for said in (SAID790, "ks-sdd09-mgr.rainbow.lab", SAID, "ks-sdds9-mgr.rainbow.lab"):
                with self.subTest(said=said):
                    out = TI.Estate().ask("ops_query", f"{said} {ISSUES}", name=said)
                    self.assertEqual(out["reply"].split("\n")[0], line(said, SDDC))
                    self.same_as_right("ops_query", said, f"{SDDC} {ISSUES}", out, name=SDDC)

    def test_797_an_alert_sentence_with_only_the_name_beside_it_misspelt_is_read_as_the_registered_one(self):
        # 159, 11-24 #797: the chip "알림 보여줘" reached ops_query with name "ks-sdd09-mgr.rainbow.lab" (the model's copy
        # of the name from the talk before); Operations found no object of that name and answered "알람 0건" while 32
        # alerts were open. The sentence names no infrastructure, so the argument is read as the registered one.
        said = "ks-sdd09-mgr.rainbow.lab"
        lab = TI.Estate()
        out = lab.ask("ops_query", "알림 보여줘", name=said)
        self.assertEqual(out["reply"].split("\n")[0], line(said, SDDC) + SCOPE)
        self.assertEqual(read(out), SDDC)
        self.assertEqual(out["used"]["scope"], "infrastructure")
        self.assertNotIn("sdd09", out["reply"].partition("\n")[2])
        self.assertNotIn("sdd09", " ".join(out.get("next") or []))
        self.assertEqual(lab.calls[0], ("vcenter_query", f"{said} VM 토폴로지 [{PROBE}]", said))   # the VM probe, as ever
        # The admin's proposal on #798: the argument is only the infrastructure's name, so Operations is asked for the
        # whole infrastructure -- the answer is the one with no name, not "그 이름의 대상 알람 0건".
        self.same_as_right("ops_query", said, "알림 보여줘", out)
        self.assertEqual([c[2] for c in lab.calls if c[0] == "ops_query"], [""])     # Operations got no `name`

    def test_797_the_right_name_asks_operations_for_the_whole_infrastructure(self):
        # The admin's proposal on #798: "알림 보여줘" + the registered name is the infrastructure's alerts, not the alerts
        # of one Operations object of that name ("대상 … 알람 0건" beside 30). The line says what was asked.
        lab = TI.Estate()
        out = lab.ask("ops_query", "알림 보여줘", name=SDDC)
        self.assertEqual(out["reply"].split("\n")[0], scope_line(SDDC))
        self.assertEqual(read(out), "")
        self.assertEqual(out["used"]["scope"], "infrastructure")
        self.assertEqual(len([c for c in lab.calls if PROBE in c[1]]), 1)   # a VM of that name is still ruled out first
        self.same_as_right("ops_query", SDDC, "알림 보여줘", out)
        self.assertEqual([c[2] for c in lab.calls if c[0] == "ops_query"], [""])

    def test_797_no_name_is_left_as_it_is(self):
        for args in ({"name": ""}, {}):
            with self.subTest(args=args):
                lab = TI.Estate()
                out = lab.ask("ops_query", "알림 보여줘", **args)
                self.assertEqual(read(out), "")
                self.assertNotIn("scope", out.get("used") or {})
                self.assertEqual([c for c in lab.calls if PROBE in c[1]], [])

    def test_797_an_object_or_a_sentence_that_names_one_keeps_its_name(self):
        # esx08 is an object of Operations, not an infrastructure; a sentence that says the infrastructure chose it itself.
        for q, name in (("알림 보여줘", "esx08"), ("알림 보여줘", "ks-sddc9-mgr-01.rainbow.lab"), (f"{SDDC} 알림 보여줘", SDDC)):
            with self.subTest(q=q, name=name):
                lab = TI.Estate()
                out = lab.ask("ops_query", q, name=name)
                self.assertNotIn("scope", out.get("used") or {})
                self.assertEqual(read(out), "")
                self.assertEqual([c[2] for c in lab.calls if c[0] == "ops_query"], [name])

    def test_797_a_legacy_infrastructure_and_the_ask_back_switch(self):
        # Operations reads the VCF infrastructure; a legacy vCenter's name stays the argument, as before.
        self.assertNotIn("scope", TI.Estate().ask("ops_query", "알림 보여줘", name=VCS7).get("used") or {})
        # BRCM_INFRA_TYPO_ASK=on asks about a misread name; a name that came right was not misread.
        with ask_back():
            out = TI.Estate().ask("ops_query", "알림 보여줘", name=SDDC)
        self.assertEqual(asked(out), "")
        self.assertEqual(out["used"]["scope"], "infrastructure")

    def test_797_the_right_name_to_the_other_tools_is_left_as_it_is(self):
        for tool in ("vcenter_query", "logs_query"):
            with self.subTest(tool=tool):
                self.assertNotIn("scope", TI.Estate().ask(tool, "알림 보여줘", name=SDDC).get("used") or {})

    def test_797_only_operations_and_never_when_it_may_be_a_vm(self):
        said = "ks-sdd09-mgr.rainbow.lab"
        for tool in ("vcenter_query", "logs_query"):
            with self.subTest(tool=tool):
                self.assertEqual(read(TI.Estate().ask(tool, "알림 보여줘", name=said)), "")
        # A VM of exactly that name is what was asked about.
        self.assertEqual(read(VmNamed().ask("ops_query", "알림 보여줘", name="bvx-testvm00")), "")

    def test_every_kind_of_slip_and_either_form_of_the_name(self):
        roomy = {"BRCM_ISSUES_CHARS": "4000", "BRCM_INFRA_CHARS": "4000"}
        for tool, q, said, label, right in (
                ("ops_query", f"ks-sdd09-mgr {ISSUES}", "ks-sdd09-mgr", "ks-sddc9-mgr", f"ks-sddc9-mgr {ISSUES}"),
                ("vcenter_query", f"ks-sddc9-mrg {ISSUES}", "ks-sddc9-mrg", "ks-sddc9-mgr", f"ks-sddc9-mgr {ISSUES}"),
                ("logs_query", "ks-sdc9-mgr 의 주요 이슈를 요약해줘", "ks-sdc9-mgr", "ks-sddc9-mgr", "ks-sddc9-mgr 의 주요 이슈를 요약해줘"),
                ("logs_incident", f"ks-sddd9-mgr {ISSUES}", "ks-sddd9-mgr", "ks-sddc9-mgr", f"ks-sddc9-mgr {ISSUES}"),
                ("ops_query", f"KS-SDDD9-MGR {ISSUES}", "ks-sddd9-mgr", "ks-sddc9-mgr", f"ks-sddc9-mgr {ISSUES}"),
                ("ops_query", f"ks-vsc8.rainbow.lab {ISSUES}", "ks-vsc8.rainbow.lab", VCS8, f"{VCS8} {ISSUES}"),
                ("ops_query", f"ks-vcx7.rainbow.lab {ISSUES}", "ks-vcx7.rainbow.lab", VCS7, f"{VCS7} {ISSUES}"),
                ("vcenter_query", "ks-vsc7 인프라 현황 보여줘", "ks-vsc7", "ks-vcs7", "ks-vcs7 인프라 현황 보여줘"),
                ("ops_query", "ks-sddd9-mgr 인프라 현황 보여줘", "ks-sddd9-mgr", "ks-sddc9-mgr", "ks-sddc9-mgr 인프라 현황 보여줘"),
                ("vcenter_query", "ks-vsc8 환경 버전 알려줘", "ks-vsc8", "ks-vcs8", "ks-vcs8 환경 버전 알려줘"),
                ("ops_query", f"{SAID790} 인프라 현황 보여줘", SAID790, SDDC, f"{SDDC} 인프라 현황 보여줘")):
            with self.subTest(tool=tool, q=q), mock.patch.dict(os.environ, roomy):
                out = TI.Estate().ask(tool, q)
                self.assertEqual(asked(out), "")
                self.assertEqual(read(out), label, out.get("reply", "")[:300])
                self.assertEqual(out["reply"].split("\n")[0], line(said, label))
                self.same_as_right(tool, q, right, out)

    def test_the_name_beside_the_sentence_is_read_too(self):
        out = TI.Estate().ask("ops_query", ISSUES, name="ks-sddd9-mgr")
        self.assertEqual(read(out), "ks-sddc9-mgr")
        self.assertEqual(out["reply"].split("\n")[0], line("ks-sddd9-mgr", "ks-sddc9-mgr"))
        self.assertIn(f"{SDDC} 인프라 주요 이슈 -- ", out["reply"].split("\n")[1])

    def test_the_same_slip_in_both_forms_is_one_reading(self):
        # Review R778-4: the FQDN in the sentence and the short name beside it (or the reverse) are one slip.
        for q, name in ((f"{SAID} {ISSUES}", "ks-sddd9-mgr"), (f"ks-sddd9-mgr {ISSUES}", SAID)):
            with self.subTest(q=q, name=name):
                out = TI.Estate().ask("ops_query", q, name=name)
                self.assertEqual(out["used"]["read_as"], {"said": SAID, "registered": SDDC}, out.get("reply"))
                self.assertEqual(out["reply"].split("\n")[0], line(SAID, SDDC))
                self.assertNotIn("sddd9", out["reply"].split("\n", 1)[1])
                self.assertNotIn("sddd9", " ".join(out.get("next") or []))

    def test_a_slip_beside_a_sentence_that_is_right_is_not_asked_about(self):
        # Review R778r3-1: the sentence names the infrastructure right and only `name` is off: the sentence's name
        # stands, with no line about reading (the user's words were right).
        for tool, q, name, starts in (("ops_query", f"{SDDC} {ISSUES}", SAID, f"{SDDC} 인프라 주요 이슈 -- "),
                                      ("ops_query", f"ks-sddc9-mgr {ISSUES}", "ks-sddd9-mgr", f"{SDDC} 인프라 주요 이슈 -- "),
                                      ("vcenter_query", "ks-vcs7 인프라 현황 보여줘", "ks-vsc7", "**ks-vcs7.rainbow.lab 인프라 토폴로지**")):
            with self.subTest(q=q, name=name):
                lab = TI.Estate()
                out = lab.ask(tool, q, name=name)
                self.assertEqual((asked(out), read(out)), ("", ""), out.get("reply"))
                self.assertTrue(TI.product_first(out["reply"]).startswith(starts), out["reply"][:200])
                right = TI.Estate().ask(tool, q)
                self.assertEqual(TI.still(out["reply"]), TI.still(right["reply"]))

    def test_the_overview_is_read_from_the_two_tools_that_answer_it(self):
        # Review R778r2-2: from Logs' tools the corrected sentence is Logs' own question ("… 로그 0줄").
        for tool in ("logs_query", "logs_incident"):
            with self.subTest(tool=tool):
                out = TI.Estate().ask(tool, "ks-sddd9-mgr 인프라 현황 보여줘")
                self.assertEqual((asked(out), read(out)), ("", ""))


class TestTheOldQuestion(TI.EstateCase):
    """What is still asked back: a VM probe that did not answer, and BRCM_INFRA_TYPO_ASK=on (main 11-21 ~ 11-23)."""

    OLD = ("'{said}' 은 등록된 인프라 이름이 아닙니다. 한 글자 다른 등록된 인프라 '{label}' 를 뜻하셨나요? "
           "아직 아무것도 조회하지 않았습니다 — 맞으면 아래 질문으로 다시 물어 주세요.")

    def test_switched_to_ask_the_old_question_comes_back_and_nothing_is_read(self):
        with ask_back():
            lab = TI.Estate()
            out = lab.ask("ops_query", f"{SAID} {ISSUES}", name=SAID)
        self.assertEqual(out["reply"], self.OLD.format(said=SAID, label=SDDC))
        self.assertEqual(out["next"], [f"{SDDC} {ISSUES}"])
        self.assertEqual(out["used"], {"source": infratypo.ASK_SOURCE, "view": "question", "said": SAID, "registered": SDDC})
        self.assertEqual(lab.calls, [("vcenter_query", f"{SAID} VM 토폴로지 [{PROBE}]", SAID)])
        self.assertEqual(lab.vc7.calls + lab.vc8.calls, [])
        self.assertLessEqual(wire_len(out), 900)
        pressed = lab.ask("ops_query", out["next"][0])
        self.assertTrue(pressed["reply"].startswith(f"{SDDC} 인프라 주요 이슈 -- "), pressed["reply"][:200])
        # The name beside the sentence makes one sentence to press; the chip says the name once (R778r3-2).
        with ask_back():
            self.assertEqual(TI.Estate().ask("ops_query", ISSUES, name="ks-sddd9-mgr")["next"], [f"ks-sddc9-mgr {ISSUES}"])
            self.assertEqual(TI.Estate().ask("ops_query", f"ks-sddd9-mgr {ISSUES}", name=SAID)["next"],
                             [f"ks-sddc9-mgr {ISSUES}"])

    def test_a_vm_probe_that_did_not_answer_asks_back(self):
        # Whether the name is a VM's was not confirmed: the name may be right, so it is not read as the infrastructure.
        for how in ("hang", "down"):
            with self.subTest(how=how), mock.patch.dict(os.environ, {"BRCM_TARGET_VM_TIMEOUT": "0.3"}):
                lab = TI.Estate(vc=how)
                out = lab.ask("ops_query", f"{SAID790} {ISSUES}", name=SAID790)
                self.assertEqual(out["reply"], self.OLD.format(said=SAID790, label=SDDC))
                self.assertEqual(asked(out), SDDC)
                self.assertEqual(read(out), "")
                self.assertEqual([c for c in lab.calls if PROBE not in c[1]], [])
                self.assertEqual(lab.vc7.calls + lab.vc8.calls, [])


class TestWhatTheProbeSaid(TI.EstateCase):
    """Only the product's not_a_vm is "no VM": any other answer, and one form of two that did not answer, is not
    confirmed and asks back (review R791-3: these branches were not held by a test)."""

    def lab_with_probe(self, answer):
        """The estate whose vCenter answers the VM probe for each name as `answer(name)` says: a dict to return, an
        exception to raise, or None for the product's own answer."""
        lab = TI.Estate()
        real = lab.vc_svc.query

        async def query(request="", name="", **kw):
            if PROBE in (request or ""):
                got = answer(name)
                if isinstance(got, Exception):
                    raise got
                if got is not None:
                    return got
            return await real(request=request, name=name, **kw)
        lab.vc_svc.query = query
        return lab

    def test_an_error_answer_to_the_probe_is_not_a_no(self):
        lab = self.lab_with_probe(lambda name: {"ok": False, "error": "vim_request_failed", "detail": "session expired"})
        out = lab.ask("ops_query", f"{SAID790} {ISSUES}", name=SAID790)
        self.assertEqual((asked(out), read(out)), (SDDC, ""), out.get("reply", "")[:200])
        self.assertEqual([c for c in lab.calls if PROBE not in c[1]], [])

    def test_one_form_of_two_not_confirmed_asks_back(self):
        # The FQDN in the sentence and the short name beside it are both probed; the short one failing is enough.
        for failing in (RuntimeError("vCenter unreachable"), {"ok": False, "error": "query_failed"}):
            with self.subTest(failing=type(failing).__name__):
                lab = self.lab_with_probe(lambda name: failing if name == "ks-sddg9-mgr" else None)
                out = lab.ask("ops_query", f"{SAID790} {ISSUES}", name="ks-sddg9-mgr")
                probed = sorted(c[2] for c in lab.calls if PROBE in c[1])
                self.assertEqual(probed, ["ks-sddg9-mgr", SAID790])
                self.assertEqual((asked(out), read(out)), (SDDC, ""), out.get("reply", "")[:200])
        # Both forms answered not_a_vm: read.
        lab = self.lab_with_probe(lambda name: None)
        self.assertEqual(read(lab.ask("ops_query", f"{SAID790} {ISSUES}", name="ks-sddg9-mgr")), SDDC)

    def test_the_list_a_continuation_names_is_the_corrected_sentence(self):
        # "<list noun> 나머지 보여줘" continues the last list by the sentence it was asked as (bare_continuation reads
        # Turn.listed): read with the registered name, that is the corrected sentence, as if it had come spelt right.
        lab = TI.Estate()

        out = lab.ask("ops_query", f"{SAID790} {ISSUES}", name=SAID790)
        self.assertEqual(read(out), SDDC)
        owner = next(m for m in lab.parent.middleware if type(m).__name__ == "OwnerHandover")
        turn = owner._turns["global"]
        self.assertEqual(turn.listed, f"{SDDC} {ISSUES}")
        self.assertTrue(turn.more)
        # And the continuation by its list noun goes on as after the right spelling.
        got = lab.ask("ops_query", "알림 나머지 보여줘")
        right = TI.Estate()
        right.ask("ops_query", f"{SDDC} {ISSUES}", name=SDDC)
        want = right.ask("ops_query", "알림 나머지 보여줘")
        self.assertEqual(TI.still(str(got.get("reply"))), TI.still(str(want.get("reply"))))


class VmNamed(TI.Estate):
    """The estate with one more legacy vCenter, "bvx-testvn00" (no account): one letter from the demo's VM bvx-testvm00."""
    vc0 = None

    def __init__(self, **kw):
        super().__init__(legacy=("ks-vcs7", "ks-vcs8", "bvx-testvn00"), **kw)


class TestWhatIsLeftAsItCame(TI.EstateCase):
    def same_as_main(self, tool, q, lab=TI.Estate, **args):
        got = lab().ask(tool, q, **args)
        with off():
            main = lab().ask(tool, q, **args)
        for key in ("reply", "headline", "next", "error"):
            self.assertEqual(TI.still(str(got.get(key))), TI.still(str(main.get(key))), (q, key))
        self.assertEqual((asked(got), read(got)), ("", ""))

    def test_a_kind_written_with_its_version_is_not_a_slip(self):
        # Review R778-1 (P1): beside the registered "vcenter-7" and "vc-dr-7", "vCenter7 환경 버전" chose both by their
        # kind on main; read as a slip of "vcenter-7" it answered one of the two.
        estate = [infra.Infra(n, infra.LEGACY, [infra.Site(n, infra.LEGACY)]) for n in ("vcenter-7", "vc-dr-7", "vsphere-8a")]
        for word in ("vcenter7", "vsphere7", "vcenter-8", "vsphere8", "vsphere-8", "vcf9", "vsphere7.0", "vcenter-7u3"):
            with self.subTest(word=word):
                self.assertIsNone(infratypo.read_as(f"{word} 환경 버전 알려줘", "", estate))
        self.assertEqual(infratypo.read_as("vsphere-8b 환경 버전", "", estate).label, "vsphere-8a")
        # The reviewer's lab, end to end: both vSphere 7 infrastructures answer, as on main.
        lab = lambda: TI.Estate(legacy=("vcenter-7", "vc-dr-7"))               # noqa: E731
        for q in ("vCenter7 환경 버전 알려줘", "vSphere7 인프라 현황 보여줘", "vSphere7 환경 현황"):
            with self.subTest(q=q):
                self.same_as_main("vcenter_query", q, lab=lab)

    def test_a_kind_beside_the_sentence_is_not_a_name(self):
        # Review R778r2-1: name="vSphere 7" beside "인프라 현황 보여줘" is a kind and its version, not "vsphere-7" misspelt.
        estate = [infra.Infra(n, infra.LEGACY, [infra.Site(n, infra.LEGACY)]) for n in ("vsphere-7", "vc-dr-7")]
        for name in ("vSphere 7", "vsphere 7", "vSphere7", "VCF 9"):
            with self.subTest(name=name):
                self.assertIsNone(infratypo.read_as("인프라 현황 보여줘", name, estate))
                self.assertIsNone(infratypo.read_as(ISSUES, name, estate))
        lab = lambda: TI.Estate(legacy=("vsphere-7", "vc-dr-7"))               # noqa: E731
        for tool, q, name in (("vcenter_query", "인프라 현황 보여줘", "vSphere 7"), ("ops_query", ISSUES, "vsphere 7")):
            with self.subTest(q=q, name=name):
                self.same_as_main(tool, q, lab=lab, name=name)

    def test_a_sentence_that_chose_by_kind_is_left_alone(self):
        # Whatever stands beside it, a sentence that already chose -- or names a kind -- is not asked about.
        for q in ("vSphere 7 환경 현황 보여줘", "레거시 환경 주요 이슈 정리해줘", "VCF 인프라 현황 보여줘"):
            with self.subTest(q=q):
                self.same_as_main("vcenter_query", q, name="ks-sddd9-mgr")

    def test_a_vm_of_that_very_name_is_what_was_asked(self):
        # Review R778-3: the name was right -- a VM one letter from an infrastructure's name.
        for q in ("bvx-testvm00 환경 버전 알려줘", f"bvx-testvm00 {ISSUES}", "bvx-testvm00 인프라 현황 보여줘"):
            with self.subTest(q=q):
                self.same_as_main("vcenter_query", q, lab=VmNamed)
        # Either form may be the VM's: the FQDN in the sentence, the VM's own short name beside it (review R778r2-3).
        got = VmNamed().ask("vcenter_query", f"bvx-testvm00.rainbow.lab {ISSUES}", name="bvx-testvm00")
        self.assertEqual(asked(got), "")
        self.assertEqual(read(got), "")
        # No VM of that name: the slip, read as for any infrastructure.
        out = VmNamed().ask("vcenter_query", "bvx-testwn00.rainbow.lab 인프라 현황 보여줘")
        self.assertEqual(read(out), "bvx-testvn00.rainbow.lab", out.get("reply"))

    def test_a_name_set_aside_is_not_asked_about(self):
        # Review R778-5: "X 말고 다른 인프라" names the one not wanted.
        for q in (f"ks-sddd9-mgr 환경 말고 다른 인프라 {ISSUES}", f"ks-sddd9-mgr 빼고 {ISSUES}", "ks-vsc7 제외하고 인프라 현황 보여줘"):
            with self.subTest(q=q):
                self.same_as_main("ops_query", q)

    def test_a_neighbour_of_a_vcenter_or_a_domain_is_not_an_infrastructures_slip(self):
        # The gateway knows ks-vcs9-mgmt (the VCF instance's vCenter) and ks-m01 (its domain) as what they are; a word one
        # letter from one of them and from an infrastructure is nobody's.
        TI.Estate()
        others = infratypo._other_names(infra.infras(infra._no_call))
        self.assertIn("ks-vcs9-mgmt", others)
        self.assertIn("ks-m01", others)
        twin = [infra.Infra("ks-vcs9-mgmx", infra.LEGACY, [infra.Site("vc-x", infra.LEGACY)]),
                infra.Infra("other-one", infra.VCF, [infra.Site("ks-vcs9-mgmt", infra.VCF, domain="ks-m01")])]
        self.assertIsNone(infratypo.read_as(f"ks-vcs9-mgmy {ISSUES}", "", twin))   # one from the vCenter too
        self.assertIsNone(infratypo.read_as(f"ks-vcs9-mgmt {ISSUES}", "", twin))   # the vCenter itself
        self.assertEqual(infratypo.read_as(f"other-ohe {ISSUES}", "", twin).label, "other-one")

    def test_a_short_name_has_too_many_neighbours(self):
        short = [infra.Infra("ks-m01", infra.LEGACY, [infra.Site("a", infra.LEGACY)]),
                 infra.Infra("site-prod-east", infra.LEGACY, [infra.Site("b", infra.LEGACY)])]
        self.assertIsNone(infratypo.read_as(f"ks-n01 {ISSUES}", "", short))
        self.assertEqual(infratypo.read_as(f"site-prod-esat {ISSUES}", "", short).label, "site-prod-east")

    def test_a_number_apart_is_another_machine(self):
        # ks-vcs7 and ks-vcs8 are both registered; "ks-vcs6" is neither, and a digit is what tells them apart.
        for q in (f"ks-vcs6 {ISSUES}", f"ks-vcs9.rainbow.lab {ISSUES}", f"ks-vcs77 {ISSUES}", f"ks-sddc8-mgr {ISSUES}"):
            with self.subTest(q=q):
                self.same_as_main("ops_query", q)

    def test_a_word_one_letter_from_two_infrastructures_is_nobodys(self):
        for q in (f"ks-vcsa {ISSUES}", f"ks-vcs.rainbow.lab {ISSUES}"):
            with self.subTest(q=q):
                self.same_as_main("ops_query", q)

    def test_two_letters_off_or_two_slips_or_a_right_name_beside_it(self):
        for q in (f"ks-sdd09-mgt {ISSUES}", f"ks-sddd9-mgr 와 ks-vsc8.rainbow.lab {ISSUES}", f"ks-sddd9-mgr 와 ks-vcs8 {ISSUES}"):
            with self.subTest(q=q):
                self.same_as_main("ops_query", q)

    def test_a_sentence_that_picks_no_infrastructure_by_name(self):
        # A name one letter from an infrastructure's may be a VM's: only the summary and the overview are asked about.
        for tool, q in (("vcenter_query", "ks-sddd9-mgr VM 상세 정보 보여줘"), ("ops_query", "ks-sddd9-mgr CPU 사용률"),
                        ("vcenter_query", "ks-vsc7 호스트 목록 보여줘"), ("ops_query", "ks-sddd9-mgr 상태 어때"),
                        ("logs_query", "ks-sddd9-mgr 오류 로그 보여줘")):
            with self.subTest(q=q):
                lab = TI.Estate()
                self.assertEqual(asked(lab.ask(tool, q)), "")
                self.assertEqual([c for c in lab.calls if PROBE in c[1]], [])      # and no VM is asked after
                self.same_as_main(tool, q)

    def test_names_the_gateway_knows_as_they_stand(self):
        # The vCenter of the VCF instance and the domain are known names, not slips of an infrastructure's.
        for q in (f"ks-vcs9-mgmt {ISSUES}", f"ks-m01 {ISSUES}", f"{SDDC} {ISSUES}", f"ks-vcs8 {ISSUES}"):
            with self.subTest(q=q):
                self.same_as_main("ops_query", q)

    def test_switched_off_is_main(self):
        # Off is main before 11-21 whatever BRCM_INFRA_TYPO_ASK says: Operations' answer for the name as it came.
        for extra in ({}, {"BRCM_INFRA_TYPO_ASK": "on"}):
            with self.subTest(extra=extra), off(), mock.patch.dict(os.environ, extra):
                lab = TI.Estate()
                out = lab.ask("ops_query", f"{SAID} {ISSUES}", name=SAID)
                self.assertEqual((asked(out), read(out)), ("", ""))
                self.assertEqual([c for c in lab.calls if PROBE in c[1]], [])
                self.assertFalse(out["reply"].startswith(f"'{SAID}'"), out["reply"][:200])

    def test_one_infrastructure_registered(self):
        # The summary needs two to choose from (issues.named_pick): with one, the sentence is not a choice by name.
        lab = TI.Estate(legacy=())
        self.assertEqual(infratypo.read_as(f"ks-sddd9-mgr {ISSUES}", "", infra.infras(infra._no_call)).label, "ks-sddc9-mgr")
        self.assertEqual(asked(lab.ask("ops_query", f"ks-sddd9-mgr {ISSUES}")), "")


# Every sentence these tests ask: (tool, sentence, name, lab). ASKED were asked back on main (3fc941e); LEFT were not.
ASKED = [("ops_query", f"{SAID} {ISSUES}", SAID, TI.Estate), ("ops_query", f"{SAID790} {ISSUES}", SAID790, TI.Estate),
         ("ops_query", f"ks-sdd09-mgr.rainbow.lab {ISSUES}", "ks-sdd09-mgr.rainbow.lab", TI.Estate),
         ("ops_query", f"ks-sdd09-mgr {ISSUES}", "", TI.Estate), ("vcenter_query", f"ks-sddc9-mrg {ISSUES}", "", TI.Estate),
         ("logs_query", "ks-sdc9-mgr 의 주요 이슈를 요약해줘", "", TI.Estate), ("logs_incident", f"ks-sddd9-mgr {ISSUES}", "", TI.Estate),
         ("ops_query", f"KS-SDDD9-MGR {ISSUES}", "", TI.Estate), ("ops_query", f"ks-vsc8.rainbow.lab {ISSUES}", "", TI.Estate),
         ("ops_query", f"ks-vcx7.rainbow.lab {ISSUES}", "", TI.Estate), ("vcenter_query", "ks-vsc7 인프라 현황 보여줘", "", TI.Estate),
         ("ops_query", "ks-sddd9-mgr 인프라 현황 보여줘", "", TI.Estate), ("vcenter_query", "ks-vsc8 환경 버전 알려줘", "", TI.Estate),
         ("ops_query", ISSUES, "ks-sddd9-mgr", TI.Estate), ("ops_query", f"ks-sddd9-mgr {ISSUES}", SAID, TI.Estate),
         ("ops_query", f"{SAID} {ISSUES}", "ks-sddd9-mgr", TI.Estate),
         ("vcenter_query", "bvx-testwn00.rainbow.lab 인프라 현황 보여줘", "", VmNamed)]
LEFT = [("ops_query", f"{SDDC} {ISSUES}", SAID, TI.Estate), ("ops_query", f"ks-sddc9-mgr {ISSUES}", "ks-sddd9-mgr", TI.Estate),
        ("vcenter_query", "ks-vcs7 인프라 현황 보여줘", "ks-vsc7", TI.Estate),
        ("logs_query", "ks-sddd9-mgr 인프라 현황 보여줘", "", TI.Estate), ("logs_incident", "ks-sddd9-mgr 인프라 현황 보여줘", "", TI.Estate),
        ("vcenter_query", "vSphere 7 환경 현황 보여줘", "ks-sddd9-mgr", TI.Estate),
        ("vcenter_query", "레거시 환경 주요 이슈 정리해줘", "ks-sddd9-mgr", TI.Estate),
        ("vcenter_query", "VCF 인프라 현황 보여줘", "ks-sddd9-mgr", TI.Estate),
        ("vcenter_query", "bvx-testvm00 환경 버전 알려줘", "", VmNamed), ("vcenter_query", f"bvx-testvm00 {ISSUES}", "", VmNamed),
        ("vcenter_query", "bvx-testvm00 인프라 현황 보여줘", "", VmNamed),
        ("vcenter_query", f"bvx-testvm00.rainbow.lab {ISSUES}", "bvx-testvm00", VmNamed),
        ("ops_query", f"ks-sddd9-mgr 환경 말고 다른 인프라 {ISSUES}", "", TI.Estate), ("ops_query", f"ks-sddd9-mgr 빼고 {ISSUES}", "", TI.Estate),
        ("ops_query", "ks-vsc7 제외하고 인프라 현황 보여줘", "", TI.Estate),
        ("ops_query", f"ks-vcs6 {ISSUES}", "", TI.Estate), ("ops_query", f"ks-vcs9.rainbow.lab {ISSUES}", "", TI.Estate),
        ("ops_query", f"ks-vcs77 {ISSUES}", "", TI.Estate), ("ops_query", f"ks-sddc8-mgr {ISSUES}", "", TI.Estate),
        ("ops_query", f"ks-vcsa {ISSUES}", "", TI.Estate), ("ops_query", f"ks-vcs.rainbow.lab {ISSUES}", "", TI.Estate),
        ("ops_query", f"ks-sdd09-mgt {ISSUES}", "", TI.Estate),
        ("ops_query", f"ks-sddd9-mgr 와 ks-vsc8.rainbow.lab {ISSUES}", "", TI.Estate),
        ("ops_query", f"ks-sddd9-mgr 와 ks-vcs8 {ISSUES}", "", TI.Estate),
        ("vcenter_query", "ks-sddd9-mgr VM 상세 정보 보여줘", "", TI.Estate), ("ops_query", "ks-sddd9-mgr CPU 사용률", "", TI.Estate),
        ("vcenter_query", "ks-vsc7 호스트 목록 보여줘", "", TI.Estate), ("ops_query", "ks-sddd9-mgr 상태 어때", "", TI.Estate),
        ("logs_query", "ks-sddd9-mgr 오류 로그 보여줘", "", TI.Estate),
        ("ops_query", f"ks-vcs9-mgmt {ISSUES}", "", TI.Estate), ("ops_query", f"ks-m01 {ISSUES}", "", TI.Estate),
        ("ops_query", f"ks-vcs8 {ISSUES}", "", TI.Estate),
        ("ops_query", f"ks-sddd9-mgr {ISSUES}", "", lambda: TI.Estate(legacy=()))]


class TestTheSentencesReadAreTheSentencesAskedBefore(TI.EstateCase):
    """The decision's boundary: what is read now is exactly what was asked back, and nothing else moved."""

    def test_asked_then_read_now(self):
        for tool, q, name, lab in ASKED:
            with self.subTest(tool=tool, q=q, name=name):
                args = {"name": name} if name else {}
                with ask_back():
                    before = asked(lab().ask(tool, q, **args))
                now = lab().ask(tool, q, **args)
                self.assertTrue(before, q)
                self.assertEqual(read(now), before, now.get("reply", "")[:200])
                self.assertEqual(asked(now), "")

    def test_not_asked_then_not_read_now(self):
        for tool, q, name, lab in LEFT:
            with self.subTest(tool=tool, q=q, name=name):
                args = {"name": name} if name else {}
                with ask_back():
                    before = lab().ask(tool, q, **args)
                now = lab().ask(tool, q, **args)
                self.assertEqual((asked(before), asked(now), read(now)), ("", "", ""), now.get("reply", "")[:200])
                for key in ("reply", "headline", "next", "error"):
                    self.assertEqual(TI.still(str(now.get(key))), TI.still(str(before.get(key))), (q, key))
                self.assertEqual((now.get("used") or {}).get("source"), (before.get("used") or {}).get("source"))


class TestTheCap(TI.EstateCase):
    """The line stands first at every cap: full while it fits, the short form past it; the answer is never cut for it."""

    def sweep(self, env, tool, q, said, label, right, **args):
        reading = infratypo.Reading(right, "", said, label, None)
        probe = {"reply": "-", "used": {"source": "-"}}
        room = wire_len(infratypo.read_into(probe, reading, limit=10 ** 9)) - wire_len(probe)
        for cap in range(600, 2801, 200):
            with self.subTest(q=q, cap=cap):
                with mock.patch.dict(os.environ, {env: str(cap)}):
                    out = TI.Estate().ask(tool, q, **args)
                # The merged answer kept the full line's room free in its own cap: it is the right sentence's answer
                # under that cap, byte for byte, with the line in front.
                with mock.patch.dict(os.environ, {env: str(cap - room)}):
                    want = TI.Estate().ask(tool, right)
                first, _, rest = out["reply"].partition("\n")
                self.assertIn(first, (line(said, label), short(said, label)))
                self.assertEqual(out["used"]["read_as"], {"said": said, "registered": label})
                got = unread(out)
                for key in ("reply", "next", "error"):
                    self.assertEqual(TI.still(str(got.get(key))), TI.still(str(want.get(key))), (cap, key))
                if first == line(said, label):
                    self.assertLessEqual(wire_len(out), cap)
                else:
                    # Past every rung: the short form, and the answer as the merge left it.
                    self.assertGreater(wire_len(infratypo.read_into(want, reading, tool, limit=10 ** 9)), cap)

    def test_the_summary(self):
        self.sweep("BRCM_ISSUES_CHARS", "ops_query", f"{SAID790} {ISSUES}", SAID790, SDDC, f"{SDDC} {ISSUES}", name=SAID790)

    def test_the_overview(self):
        self.sweep("BRCM_INFRA_CHARS", "vcenter_query", "ks-vsc7 인프라 현황 보여줘", "ks-vsc7", "ks-vcs7", "ks-vcs7 인프라 현황 보여줘")

    def test_the_versions(self):
        self.sweep("BRCM_INFRA_CHARS", "vcenter_query", "ks-vsc8 환경 버전 알려줘", "ks-vsc8", "ks-vcs8", "ks-vcs8 환경 버전 알려줘")

    def test_past_every_rung_the_short_form_and_the_answer_as_it_is(self):
        reading = infratypo.Reading("q", "", SAID790, SDDC, None)
        big = {"reply": "x" * 3000, "used": {"source": "gateway-issues"}}
        with mock.patch.dict(os.environ, {"BRCM_ISSUES_CHARS": "2800"}):
            out = infratypo.read_into(big, reading, "ops_query")
        self.assertEqual(out["reply"], short(SAID790, SDDC) + "\n" + "x" * 3000)
        self.assertEqual(out["used"]["source"], "gateway-issues")
        # A table the model lays out (no finished text): the line goes to the note, `reply` is not made up.
        table = infratypo.read_into({"data": [], "note": "After the table, write: …"}, reading, "vcenter_query")
        self.assertNotIn("reply", table)
        self.assertTrue(table["note"].startswith("Write this line first, as written: " + line(SAID790, SDDC)))


class TestTheAnswerIsTheUsers(TI.EstateCase):
    """Read as the registered name, the answer is the user's answer: "나머지" continues it, the ledger records it."""

    def rest_after(self, tool, q, **args):
        lab = TI.Estate()
        lab.ask(tool, q, **args)
        return lab.ask(tool, "나머지 보여줘")

    def test_the_rest_continues_the_read_answer(self):
        roomy = {"BRCM_ISSUES_CHARS": "4000", "BRCM_INFRA_CHARS": "4000"}
        for tool, q, right, args in (("ops_query", f"{SAID790} {ISSUES}", f"{SDDC} {ISSUES}", {"name": SAID790}),
                                     ("vcenter_query", f"ks-vsc7 {ISSUES}", f"ks-vcs7 {ISSUES}", {}),
                                     ("vcenter_query", "ks-vsc7 인프라 현황 보여줘", "ks-vcs7 인프라 현황 보여줘", {})):
            with self.subTest(q=q), mock.patch.dict(os.environ, roomy):
                got = self.rest_after(tool, q, **args)
                want = self.rest_after(tool, right)
                for key in ("reply", "next", "error"):
                    self.assertEqual(TI.still(str(got.get(key))), TI.still(str(want.get(key))), (q, key))
        # The summary's "나머지" is Operations' next level (test_issues), not the question's chip.
        got = self.rest_after("ops_query", f"{SAID790} {ISSUES}", name=SAID790)
        self.assertTrue(TI.product_first(str(got.get("reply", ""))).startswith("알림(Alerts) 이어서(continued):"),
                        got.get("reply", "")[:200])

    def test_the_ledger_records_it_as_the_right_sentences_answer(self):
        rows = {}
        for key, q, args in (("read", f"{SAID790} {ISSUES}", {"name": SAID790}), ("right", f"{SDDC} {ISSUES}", {}),
                             ("asked", f"{SAID790} {ISSUES}", {"name": SAID790})):
            with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {
                    "BRCM_LEDGER": "on", "BRCM_LEDGER_PATH": os.path.join(tmp, "ledger.db"), "BRCM_ISSUES_CHARS": "4000",
                    **({"BRCM_INFRA_TYPO_ASK": "on"} if key == "asked" else {})}):
                ledger.reset()
                try:
                    TI.Estate().ask("ops_query", q, **args)
                    rows[key] = ledger.get().last("global")
                finally:
                    ledger.reset()
        self.assertIsNotNone(rows["right"])
        self.assertEqual((rows["read"]["tool"], rows["read"]["product"]), (rows["right"]["tool"], rows["right"]["product"]))
        self.assertEqual(rows["read"]["chips"], rows["right"]["chips"])
        # The question is what the user saw last: a row, of no product (#1025, the admin's decision of 12-22; before it
        # nothing was recorded). What follows it: test_name_ask_1025.
        self.assertEqual((rows["asked"]["tool"], rows["asked"]["product"], rows["asked"]["chips"]),
                         ("ops_query", None, [f"{SDDC} {ISSUES}"]))


if __name__ == "__main__":
    unittest.main()
