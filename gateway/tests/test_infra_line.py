"""Which infrastructure an answer was read from (infraline.py; the admin, 2026-11-17).

159 has three infrastructures registered (VCF 9.x, vSphere 8.0, vSphere 7.0) and "데이터스토어 목록 보여줘" answered
"데이터스토어 12개를 표시합니다." with a table: nothing said whose -- and the same of segments, VDS and every other
value that differs per infrastructure. The lab of test_legacy_targets -- the mounted VCF 9.1 vCenter and the legacy
vCenters ks-vcs7, ks-vcs8, each the REAL vCenter product code, behind the gateway's real middleware in compose()'s
order -- asks the same sentences. Operations, Logs and NSX are stand-ins there: what is shown of them is which
appliance the line names, not their answers' shapes. What this cannot show: whether the model on 159 prints the
`note` the guide sentence is in for a table answer (the lead is in `headline`, which it is told to paste as line 1).
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _checkout  # noqa: E402,F401 - this checkout's sources first
import test_legacy_targets as L                                      # noqa: E402  (the lab, the real vCenter code)

from brcm_mcp import fleet, infra, infraline                         # noqa: E402
from brcm_mcp import targets as T                                    # noqa: E402
from brcm_mcp.plain import finished_chips                            # noqa: E402
from brcm_mcp.vmtopo import wire_len                                 # noqa: E402

VC_DEMO = L.VC_DEMO
Q = "데이터스토어 목록 보여줘"
GIB = 1024 ** 3
OWN = ["여유 공간이 가장 적은 데이터스토어 3개 보여줘", "전체 용량이 가장 큰 데이터스토어 3개 보여줘"]
SAID = " 에서 조회한 결과입니다. "
LEAD9 = "**ks-ops.rainbow.lab**(Operations, vCenter ks-vcs9-mgmt)" + SAID
LEAD7 = "**ks-vcs7.rainbow.lab**(레거시 vCenter)" + SAID
LEAD8 = "**ks-vcs8.rainbow.lab**(레거시 vCenter)" + SAID
TOLD = "After the table and its lines, after a blank line, write: "
# What the vCenter lean server ends `note` with (vcenter_mcp.tools.next_into_note): the lines the model copies.
LINES = "End the answer with a blank line, then these lines exactly as written (no other offers, nothing reworded):\n"
LIST_HEAD = "이어서 물어볼 만한 것:\n"


def listed(chips):
    return LIST_HEAD + "\n".join(f"- {c}" for c in chips)


def asked_of(name, q):
    """The chip for `q` asked of the copy called `name`, as the router writes a copy's chips (targets.chip_for)."""
    return f"{name} 의 {q}" if q.startswith(("VM", "가상머신")) else f"{name} {q}"
ENV = dict(L.ENV, BRCM_INFRA_LINE="on", BRCM_INFRA_LINE_CHARS="", VC_MAX_RESPONSE_CHARS="", NSX_HOST="", LOGS_HOST="")
# Lists of the vCenter inventory, as a user asks for them: each is headed and guided, and its chips are pressed.
LISTS = (Q, "VM 목록 보여줘", "네트워크 목록 보여줘", "VDS 목록 보여줘", "클러스터 목록 보여줘", "데이터센터 목록 보여줘",
         "폴더 목록 보여줘", "스토리지 정책 목록 보여줘", "스냅샷 목록 보여줘")


def many(n=40):
    return [{"moid": f"datastore-{i}", "name": f"esx{i:02d}-datastore-bay{i % 9}", "type": "VMFS",
             "capacity": 3577 * GIB, "free": int(3577 * GIB * (i % 10) / 10)} for i in range(n)]


def rows(out):
    return out["data"]["table"].split("\n")[2:]


def first(out):
    return L.head(out)


class Base(L.Base):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in ENV}
        for k, v in ENV.items():
            if v:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)
        infra._RELEASES.clear()
        self._stores, self._build = list(VC_DEMO.STORES), VC_DEMO.build

    def tearDown(self):
        VC_DEMO.STORES[:] = self._stores
        VC_DEMO.build = self._build
        super().tearDown()

    def capped(self, cap, stores=40):
        """Every vCenter of the lab with the product's cap at `cap` and `stores` datastores."""
        build = self._build
        VC_DEMO.build = lambda _cap: build(cap)
        VC_DEMO.STORES[:] = many(stores)
        os.environ["VC_MAX_RESPONSE_CHARS"] = str(cap)

    def off(self, lab, tool, request, **more):
        with mock.patch.dict(os.environ, {"BRCM_INFRA_LINE": "off"}):
            return lab.ask(tool, request, **more)


class TestTheAnswerSaysWhoseItIs(Base):
    def test_the_159_sentence_starts_with_the_infrastructure(self):
        lab = L.Lab()
        main = self.off(lab, "vcenter_query", Q)
        self.assertEqual(main["headline"], "데이터스토어 6개를 표시합니다.")           # what 159 printed, nothing in front
        out = lab.ask("vcenter_query", Q)
        self.assertEqual(out["headline"], LEAD9 + "데이터스토어 6개를 표시합니다.")
        self.assertEqual(out["next"], OWN + ["ks-vcs7 데이터스토어 목록 보여줘", "ks-vcs8 데이터스토어 목록 보여줘"])
        # What the real (lean) server gives the model: the product's chips as finished lines (R717-1). The guide is a
        # line of that block, before the list; the added chips are lines of the list -- not a sentence joined onto the
        # last chip's line, and not in `next` alone.
        self.assertEqual(main["note"], LINES + listed(OWN))
        said = ('다른 인프라는 "ks-vcs7 데이터스토어 목록 보여줘" 처럼 인프라 이름을 붙여 물어보세요 — '
                "등록된 다른 인프라(vCenter): ks-vcs7, ks-vcs8.")
        self.assertEqual(out["note"], LINES + said + "\n\n" + listed(out["next"]))
        # Nothing else of the product's answer moved: its table, its `used`, its status.
        for key in main:
            if key not in ("headline", "next", "note"):
                self.assertEqual(out[key], main[key], key)
        self.assertEqual(set(out), set(main))
        self.assertLessEqual(wire_len(out), 2800)

    def test_without_the_products_finished_lines_the_guide_is_an_instruction_of_its_own(self):
        # VC_NEXT_IN_NOTE=0 (or a product that writes no such block): `note` tells the model the sentence, as before.
        with mock.patch.dict(os.environ, {"VC_NEXT_IN_NOTE": "0"}):
            lab = L.Lab()
            self.assertNotIn("note", self.off(lab, "vcenter_query", Q))
            out = lab.ask("vcenter_query", Q)
        self.assertEqual(out["note"], TOLD + '다른 인프라는 "ks-vcs7 데이터스토어 목록 보여줘" 처럼 인프라 이름을 붙여 '
                                             "물어보세요 — 등록된 다른 인프라(vCenter): ks-vcs7, ks-vcs8.")
        self.assertEqual(out["next"], OWN + ["ks-vcs7 데이터스토어 목록 보여줘", "ks-vcs8 데이터스토어 목록 보여줘"])

    def test_the_finished_block_is_the_products(self):
        # The two copies of the block's wording: the gateway's title is the product's, and what the gateway reads back
        # is what next_into_note wrote -- with the cut sentence in front of the list too.
        from vcenter_mcp.tools import NEXT_HEAD, next_into_note
        from brcm_mcp import plain
        self.assertEqual(plain.NEXT_TITLE, NEXT_HEAD)
        plain = next_into_note({"ok": True, "headline": "h", "next": ["a", "b"], "note": "Keep the rows."}, 2800)
        self.assertEqual(finished_chips(plain["note"]), (LINES, ["a", "b"], "\n\nKeep the rows."))
        cut = next_into_note({"ok": True, "headline": "h", "next": ["나머지 보여줘", "b"], "note": (
            "Cut: 15 of 40. After the table, after a blank line, write: 나머지 25개는 '나머지 보여줘' 로. "
            "Then every `next` line.")}, 2800)
        before, chips, after = finished_chips(cut["note"])
        self.assertTrue(before.endswith("나머지 25개는 '나머지 보여줘' 로.\n\n"), before)
        self.assertEqual((chips, after), (["나머지 보여줘", "b"], ""))
        self.assertEqual(infraline._into_note(cut["note"], "안내.", ["c"]),
                         before + "안내.\n\n" + listed(["나머지 보여줘", "b", "c"]))
        self.assertIsNone(finished_chips("Cut: 15 of 40."))
        self.assertIsNone(finished_chips(None))

    def test_the_kind_is_said_once_a_version_was_read_and_never_asked_for(self):
        lab = L.Lab()
        lab.ask("vcenter_query", Q)
        # No call was made for the line: the three vCenters got the one question between them.
        self.assertEqual((lab.vc9.calls, lab.vc7.calls, lab.vc8.calls), ([(Q, "")], [], []))
        lab.ask("vcenter_query", "VMware 인프라 현황 보여줘")                             # reads vcenter_server_info
        out = lab.ask("vcenter_query", Q)
        self.assertTrue(out["headline"].startswith(
            "**ks-ops.rainbow.lab**(Operations, VCF 9.x, vCenter ks-vcs9-mgmt)" + SAID + "데이터스토어 6개"), out["headline"])
        out = lab.ask("vcenter_query", "ks-vcs7 데이터스토어 목록 보여줘")
        self.assertTrue(out["headline"].startswith("**ks-vcs7.rainbow.lab**(vSphere 7.0)" + SAID + "데이터스토어 6개"))

    def test_a_named_copy_is_headed_with_its_own_name_in_one_line(self):
        lab = L.Lab()
        out = lab.ask("vcenter_query", "ks-vcs7 데이터스토어 목록 보여줘")
        self.assertEqual(out["headline"], LEAD7 + "데이터스토어 6개를 표시합니다.")       # not also "[대상(target): …]"
        self.assertEqual(out["target"], "legacy/ks-vcs7")
        self.assertEqual(lab.vc7.calls, [(Q, "")])
        self.assertEqual(lab.vc9.calls, [])
        # No chip without a name under a copy's answer: pressed, it was the default vCenter's answer (R705-14; the
        # admin, 2026-11-17). The sentence still says how the default infrastructure is asked.
        self.assertEqual(out["next"], [f"ks-vcs7 {c}" for c in OWN] + ["ks-vcs8 데이터스토어 목록 보여줘"])
        self.assertTrue(all(c.startswith(("ks-vcs7 ", "ks-vcs8 ")) for c in out["next"]), out["next"])
        said = ('다른 인프라는 "ks-vcs8 데이터스토어 목록 보여줘" 처럼 인프라 이름을 붙여 물어보세요. '
                '이름 없이 "데이터스토어 목록 보여줘" 로 물으면 기본 인프라(ks-ops.rainbow.lab)의 답입니다 — '
                "등록된 다른 인프라(vCenter): ks-vcs8.")
        # The finished lines are the copy's chips as `next` has them (the router names both, line on or off).
        self.assertEqual(self.off(L.Lab(), "vcenter_query", "ks-vcs7 데이터스토어 목록 보여줘")["note"],
                         LINES + listed([f"ks-vcs7 {c}" for c in OWN]))
        self.assertEqual(out["note"], LINES + said + "\n\n" + listed(out["next"]))

    def test_every_list_is_headed_and_every_chip_reaches_the_infrastructure_it_names(self):
        where = {"ks-vcs7": ("vc7", LEAD7), "ks-vcs8": ("vc8", LEAD8)}
        pressed = 0
        for q in LISTS:
            for start in ("", "ks-vcs7 "):
                main = self.off(L.Lab(), "vcenter_query", start + q)
                lab = L.Lab()
                out = lab.ask("vcenter_query", start + q)
                with self.subTest(q=start + q):
                    self.assertNotIn("error", out)
                    self.assertTrue(first(out).startswith(LEAD7 if start else LEAD9), first(out))
                    self.assertEqual(out.get("data"), main.get("data"))
                    added = out["next"][len(main.get("next") or []):]
                    self.assertEqual(out["next"][:len(out["next"]) - len(added)], main.get("next") or [])
                    self.assertEqual(added, [asked_of("ks-vcs8", q)] if start else [asked_of("ks-vcs7", q), asked_of("ks-vcs8", q)])
                    block = finished_chips(out.get("note"))
                    if block is not None:                                  # what the model prints is what `next` holds
                        self.assertEqual(block[1], out["next"])
                    else:
                        self.assertNotIn(LIST_HEAD, out.get("note") or "")
                for chip in added:
                    with self.subTest(q=start + q, chip=chip):
                        before = {n: len(getattr(lab, n).calls) for n in ("vc9", "vc7", "vc8")}
                        got = lab.ask("vcenter_query", chip)
                        copy, lead = where.get(chip.split()[0], ("vc9", LEAD9))     # no name: the mounted vCenter
                        asked = {n: len(getattr(lab, n).calls) - before[n] for n in before}
                        self.assertEqual(asked, {n: int(n == copy) for n in before})
                        self.assertNotIn("error", got)
                        self.assertTrue(first(got).startswith(lead), first(got))
                        self.assertNotIn("[대상(target)", first(got))
                        # The same list of the other infrastructure: the same columns, the same kind of first line.
                        self.assertEqual((got.get("data") or {}).get("columns") if isinstance(got.get("data"), dict) else None,
                                         (out.get("data") or {}).get("columns") if isinstance(out.get("data"), dict) else None)
                        self.assertEqual(lab.asked_elsewhere(), [])
                        pressed += 1
        self.assertEqual(pressed, (2 + 1) * len(LISTS))

    def test_the_products_own_chips_still_answer_where_they_were_offered(self):
        for start, copy, lead in (("", "vc9", LEAD9), ("ks-vcs7 ", "vc7", LEAD7)):
            lab = L.Lab()
            for chip in lab.ask("vcenter_query", start + Q)["next"][:2]:
                with self.subTest(chip=chip):
                    out = lab.ask("vcenter_query", chip)
                    self.assertTrue(out["headline"].startswith(lead + "전체 6개 중 3개"), out["headline"])
                    self.assertEqual(len(getattr(lab, copy).calls), len(lab.vc9.calls + lab.vc7.calls + lab.vc8.calls))

    def test_domains_of_one_vcf_instance_are_told_apart_by_their_vcenter(self):
        lab = L.Lab(sddc=True)
        out = lab.ask("vcenter_query", Q)
        self.assertTrue(out["headline"].startswith(
            "**sddc-a.rainbow.lab**(ks-m01 도메인 vCenter ks-vcs9-mgmt)" + SAID), out["headline"])
        self.assertEqual(out["next"][2:], ["ks-wld01 데이터스토어 목록 보여줘", "ks-vcs7 데이터스토어 목록 보여줘"])
        self.assertIn("등록된 다른 인프라(vCenter): ks-wld01, ks-vcs7, ks-vcs8.\n\n" + LIST_HEAD, out["note"])
        out = lab.ask("vcenter_query", out["next"][2])
        self.assertTrue(out["headline"].startswith(
            "**sddc-a.rainbow.lab**(ks-wld01 도메인 vCenter ks-wld01-vc01)" + SAID), out["headline"])
        self.assertEqual(lab.wld.calls, [(Q, "")])
        # Back to the mounted domain: the question without a name -- said in words, not offered as a chip.
        self.assertEqual(out["next"][2:], ["ks-vcs7 데이터스토어 목록 보여줘", "ks-vcs8 데이터스토어 목록 보여줘"])
        self.assertIn('이름 없이 "데이터스토어 목록 보여줘" 로 물으면 기본 인프라(sddc-a.rainbow.lab)의 답입니다', out["note"])
        out = lab.ask("vcenter_query", Q)
        self.assertEqual(lab.vc9.calls[-1], (Q, ""))
        self.assertTrue(out["headline"].startswith("**sddc-a.rainbow.lab**(ks-m01 도메인 vCenter ks-vcs9-mgmt)"))
        # Asked by its own name, the mounted domain's chips do not carry that name.
        out = lab.ask("vcenter_query", "ks-m01 데이터스토어 목록 보여줘")
        self.assertEqual(out["next"][2:], ["ks-wld01 데이터스토어 목록 보여줘", "ks-vcs7 데이터스토어 목록 보여줘"])

    def test_a_vcenter_nothing_says_is_vcf_is_not_called_vcf(self):
        with mock.patch.dict(os.environ, {"BRCM_PRIMARY_PLATFORM": "", "OPS_HOST": ""}):
            lab = L.Lab()
            self.assertEqual(lab.ask("vcenter_query", Q)["headline"],
                             "**ks-vcs9-mgmt.rainbow.lab**(vCenter)" + SAID + "데이터스토어 6개를 표시합니다.")
            lab.ask("vcenter_query", "VMware 인프라 현황 보여줘")
            head = lab.ask("vcenter_query", Q)["headline"]
            self.assertTrue(head.startswith("**ks-vcs9-mgmt.rainbow.lab**(vCenter 9.1 (VCF 여부 미확인))" + SAID), head)
            self.assertNotIn("VCF 9", head)

    def test_a_finished_reply_keeps_its_first_sentence_right_behind_the_line(self):
        out = L.Lab().ask("vcenter_query", "호스트 목록 보여줘")
        self.assertTrue(out["reply"].startswith(LEAD9 + "호스트 4대 — CPU 평균"), out["reply"][:120])
        # A picture: the line stands above the block, not on its first line.
        out = L.Lab().ask("vcenter_query", "전체 토폴로지 그려줘")
        self.assertTrue(out["reply"].startswith(LEAD9.rstrip() + "\n\n```mermaid\n"), out["reply"][:120])

    def test_one_object_and_a_narrowed_list_are_headed_and_not_guided(self):
        lab = L.Lab()
        for q in ("꺼져 있는 VM 목록", "포트그룹 목록 보여줘"):
            with self.subTest(q=q):
                main = self.off(lab, "vcenter_query", q)
                out = lab.ask("vcenter_query", q)
                self.assertTrue(first(out).startswith(LEAD9), first(out))
                self.assertEqual((out.get("next"), out.get("note")), (main.get("next"), main.get("note")))

    def test_a_vm_found_in_the_default_vcenter_keeps_the_routers_line(self):
        # "[기본 vCenter(<host>) 의 VM]" says the VM asked for by ks-vcs7's name is VCF's (159 run 43903967205): the
        # general line does not, so that answer is main's whole -- not replaced, and no second line (the admin, 11-17).
        vc7 = L.vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800", probe="no")
        vc9 = L.vcenter("vc9", [("ks-mgmt-cl01", 4, "red")], "9.1.1.0", vcsa="ks-vcs7")
        lab = L.Lab(vc7=vc7, vc9=vc9)
        for q, more in (("ks-vcs7 VM 상세 정보", {}), ("VM ks-vcs7 상세 정보", {}), ("VM 상세 정보", {"name": "ks-vcs7"}),
                        ("ks-vcs7 상세 정보", {})):
            with self.subTest(q=q):
                main = self.off(lab, "vcenter_query", q, **more)
                self.assertTrue(first(main).startswith("[기본 vCenter(ks-vcs9-mgmt.rainbow.lab) 의 VM] ks-vcs7:"), first(main))
                out = lab.ask("vcenter_query", q, **more)
                self.assertEqual(out, main)
                self.assertNotIn("조회한 결과입니다", first(out))


class TestReview717(Base):
    """The independent review's findings, round 1 (PR #717)."""

    def selfvm(self):
        # ks-vcs7's VCSA is a VM of its own inventory (the commonest layout); the default vCenter has no such VM.
        return L.Lab(vc7=L.vcenter("vc7", [("legacy7-cl01", 3, "green")], "7.0.3.01800", vcsa="ks-vcs7"),
                     vc9=L.vcenter("vc9", [("ks-mgmt-cl01", 4, "red")], "9.1.1.0", vcsa=False))

    def test_r717_2_a_chip_in_front_of_a_vm_word_is_the_copys_list_not_the_vm_of_that_name(self):
        for q in ("VM 하드웨어 버전 현황", "VM 디스크 type 보여줘", "가상머신 하드웨어 버전 현황", "VM 하드웨어 버전 보여줘",
                  "VM 목록 보여줘"):
            with self.subTest(q=q):
                lab = self.selfvm()
                out = lab.ask("vcenter_query", q)
                want = [f"ks-vcs7 의 {q}", f"ks-vcs8 의 {q}"]
                self.assertEqual(out["next"][-2:], want)
                self.assertIn(f'다른 인프라는 "{want[0]}" 처럼', out["note"])          # the example is the chip, as written
                self.assertEqual(finished_chips(out["note"])[1], out["next"])
                got = lab.ask("vcenter_query", want[0])
                # ks-vcs7's list, as the question was -- not "ks-vcs7: 켜짐, esx10 …", the VM called ks-vcs7.
                self.assertTrue(got["headline"].startswith(LEAD7 + "전체 189대 중 15대"), first(got))
                self.assertEqual(got["data"]["columns"], out["data"]["columns"])
                self.assertEqual(L.asked(lab.vc7), [(q, "")])
                # What the chip was before (name and question joined by a space) is the VM, where the VCSA is its own.
                was = self.selfvm().ask("vcenter_query", f"ks-vcs7 {q}")
                if q != "VM 목록 보여줘":
                    self.assertIn("ks-vcs7: 켜짐", first(was))
                    # One VM's table is not a list: the same words of another infrastructure are its VM list, another
                    # kind of answer, so it is headed and not guided (the product names the object it resolved).
                    self.assertEqual(infraline.classify(was), infraline.ENV)
                    self.assertTrue(was["resolved_name"] == "ks-vcs7" and "다른 인프라는" not in was["note"], was["note"])
                    self.assertTrue(all(c.startswith("ks-vcs7 ") for c in was["next"]), was["next"])

    def test_r717_3_the_line_never_says_less_than_the_routers_tag_did(self):
        self.capped(1500)
        q = "ks-wld01 데이터스토어 목록 보여줘"
        main = self.off(L.Lab(sddc=True), "vcenter_query", q)
        tag = "[대상(target): sddc-a/ks-wld01] "
        self.assertTrue(main["headline"].startswith(tag), main["headline"])
        with mock.patch.object(infraline, "cap", return_value=10 ** 6):
            size = wire_len(L.Lab(sddc=True).ask("vcenter_query", q))
        seen = []
        for _ in range(8):
            os.environ["BRCM_INFRA_LINE_CHARS"] = str(size - 1)
            out = L.Lab(sddc=True).ask("vcenter_query", q)
            self.assertLessEqual(wire_len(out), max(size - 1, wire_len(main)))
            # Whatever the cap left: the workload domain or its vCenter is named, never the instance alone -- that
            # read the same as the management domain's answer.
            self.assertIn("ks-wld01", out["headline"])
            seen.append(out["headline"][:len(out["headline"]) - len(main["headline"]) + len(tag)])
            if out == main:
                break
            size = wire_len(out)
        self.assertEqual(seen[0], "**sddc-a.rainbow.lab**(ks-wld01 도메인 vCenter ks-wld01-vc01)" + SAID)
        self.assertEqual(seen[-1], tag)                         # no room for the parenthesis: the router's tag, whole
        self.assertNotIn("**sddc-a.rainbow.lab**" + SAID, seen)
        self.assertNotIn("**sddc-a.rainbow.lab**: ", seen)
        # The reviewer's case: the product's cap at 1500 with 40 datastores.
        os.environ.pop("BRCM_INFRA_LINE_CHARS")
        out = L.Lab(sddc=True).ask("vcenter_query", q)
        self.assertIn("ks-wld01", out["headline"])
        self.assertLessEqual(wire_len(out), 1500)
        # A legacy copy's name alone still says which copy.
        wld, vc7 = L.Lab(sddc=True).targets[1], L.Lab().targets[0]
        self.assertFalse(infraline._says_which("**sddc-a.rainbow.lab** 에서 조회한 결과입니다. ", wld, "vcenter"))
        self.assertTrue(infraline._says_which("**sddc-a.rainbow.lab**(vCenter ks-wld01-vc01) 에서 …", wld, "vcenter"))
        self.assertTrue(infraline._says_which("**ks-vcs7.rainbow.lab**: ", vc7, "vcenter"))

    def test_decision_1_a_copys_answer_offers_nothing_without_a_name(self):
        # R705-14 with the line on: every chip under a copy's answer names a copy, in `next` and in the lines the model
        # prints; pressed, none reaches the default vCenter.
        for sddc, q, names in ((False, "ks-vcs7 클러스터 목록 보여줘", ("ks-vcs7 ", "ks-vcs8 ")),
                               (False, "ks-vcs8 VM 목록 보여줘", ("ks-vcs7 ", "ks-vcs8 ")),
                               (True, "ks-wld01 데이터스토어 목록 보여줘", ("ks-wld01 ", "ks-vcs7 ", "ks-vcs8 "))):
            with self.subTest(q=q):
                lab = L.Lab(sddc=sddc)
                out = lab.ask("vcenter_query", q)
                chips = out["next"]
                self.assertTrue(chips and all(c.startswith(names) for c in chips), chips)
                block = finished_chips(out.get("note"))
                self.assertEqual(block[1], chips)
                self.assertIn("이름 없이 ", out["note"])                              # in words only
                for c in chips:
                    lab.ask("vcenter_query", c)
                self.assertEqual(lab.vc9.calls, [])

    def test_r717_4_the_guide_never_offers_the_default_infrastructure_by_name(self):
        # "sddc-a 클러스터 목록 보여줘", "ks-vcs9-mgmt 폴더 목록 보여줘": the product reads the default's own names as an
        # object it does not have. No chip and no example puts one in front of a question.
        default = ("ks-vcs9-mgmt", "ks-m01", "sddc-a", "ks-ops")
        for sddc in (False, True):
            for q in LISTS:
                for start in ("", "ks-vcs7 "):
                    with self.subTest(sddc=sddc, q=start + q):
                        lab = L.Lab(sddc=sddc)
                        main = self.off(lab, "vcenter_query", start + q)
                        out = lab.ask("vcenter_query", start + q)
                        added = out["next"][len(main.get("next") or []):]
                        self.assertTrue(added)
                        said = out["note"].split(LIST_HEAD)[0]
                        quoted = said.split('"')[1::2]
                        for text in added + quoted[:1]:
                            self.assertFalse(text.startswith(default), text)
                        self.assertNotIn("등록된 다른 인프라(vCenter): " + "ks-m01", said)
                        for name in default[:2]:
                            self.assertNotIn(name, said.split("등록된 다른 인프라")[-1] if "등록된 다른 인프라" in said else "")

    def test_m2_only_the_query_tools_are_headed(self):
        from brcm_mcp.handover import as_result, result_payload
        L.Lab()
        answer = as_result({"ok": True, "status": 200, "headline": "데이터스토어 6개를 표시합니다."})
        for tool in ("vcenter_server_info", "vcenter_invoke_api", "ops_list_alerts", ""):
            self.assertIs(infraline.headed(answer, "vcenter", tool, {"request": Q}), answer, tool)
        self.assertIs(infraline.headed(answer, None, "vcenter_query", {"request": Q}), answer)
        out = result_payload(infraline.headed(answer, "vcenter", "vcenter_query", {"request": Q}))
        self.assertEqual(out["headline"], LEAD9 + "데이터스토어 6개를 표시합니다.")

    def test_m9_a_question_narrowed_by_the_name_argument_is_not_guided(self):
        # `name` picked an object or a target: "<another infrastructure> <request>" is not the same question.
        for q, name, lead in ((Q, "ks-vcs7", LEAD7), ("VM 목록 보여줘", "ks-vcs8", LEAD8)):
            with self.subTest(q=q, name=name):
                lab = L.Lab()
                main = self.off(lab, "vcenter_query", q, name=name)
                out = lab.ask("vcenter_query", q, name=name)
                self.assertTrue(out["headline"].startswith(lead), out["headline"])
                self.assertEqual(out["next"], main["next"])
                self.assertNotIn("다른 인프라는", out.get("note") or "")
                self.assertEqual(finished_chips(out["note"])[1], out["next"])

    def test_m11_a_name_the_router_reads_as_two_vcenters_is_not_offered(self):
        # Two legacy vCenters called ks-vcs7: neither has a name that reaches it alone, and a chip with it would be the
        # router's "which one?" under a list.
        twin = L.legacy("ks-vcs7.other.lab", L.vcenter("vc7b", [("twin-cl01", 2, "green")], "7.0.3.01800"))
        lab = L.Lab(extra=[twin])
        self.assertEqual(len(fleet.named_targets(lab.targets, T.chip_name(twin, lab.targets))), 2)
        out = lab.ask("vcenter_query", Q)
        self.assertEqual(out["next"], OWN + ["ks-vcs8 데이터스토어 목록 보여줘"])
        self.assertIn("등록된 다른 인프라(vCenter): ks-vcs8.", out["note"])
        self.assertNotIn("ks-vcs7", out["note"])

    def test_m13_an_answer_from_a_target_the_gateway_does_not_know_is_not_called_the_default_infrastructure(self):
        # `target` names a copy that is not (or no longer) registered: whose answer it is is not known, and calling it
        # the mounted vCenter's would name the wrong infrastructure.
        L.Lab()
        answer = {"ok": True, "status": 200, "headline": "데이터스토어 6개를 표시합니다.", "data": {"table": "| a |\n|---|\n| b |"}}
        self.assertEqual(infraline.head(dict(answer), "vcenter", Q)["headline"], LEAD9 + answer["headline"])
        for key in ("legacy/ks-vcs6", "sddc-z.rainbow.lab/ks-wld09"):
            for product in ("vcenter", "nsx"):
                with self.subTest(key=key, product=product), mock.patch.dict(os.environ, {"NSX_HOST": "ks-nsx01.rainbow.lab"}):
                    self.assertIsNone(infraline.head(dict(answer, target=key), product, Q))
                    self.assertIsNone(infraline.head(dict(answer, target=key, headline=f"[대상(target): {key}] x"), product, Q))

    def test_m19_operations_and_logs_lists_are_not_guided(self):
        # A table from Operations or Logs, and a domain that even has a copy of them: which infrastructures an
        # Operations collects is not read anywhere, so "<name> <question>" is promised of no one.
        table = {"status": 200, "ok": True, "headline": "알림 3건을 표시합니다.", "next": ["심각 알림만 보여줘"],
                 "data": {"_format": "markdown", "table": "| 알림 |\n|---|\n| a |"}}
        with mock.patch.dict(os.environ, {"LOGS_HOST": "ks-logs.rainbow.lab"}):
            lab = L.Lab(sddc=True, ops=table, logs=table)
            lab.targets[1].servers.update(ops=L.stand_in("ops_query", "x"), logs=L.stand_in("logs_query", "x"))
            for tool, q, lead in (("ops_query", "알림 목록 보여줘", "**VCF Operations ks-ops.rainbow.lab**"),
                                  ("logs_query", "로그인 실패 기록", "**VCF Operations for Logs ks-logs.rainbow.lab**")):
                with self.subTest(tool=tool):
                    out = lab.ask(tool, q)
                    self.assertEqual(infraline.classify(out), infraline.LIST)
                    self.assertEqual(out["headline"], lead + SAID + "알림 3건을 표시합니다.")
                    self.assertEqual(out["next"], ["심각 알림만 보여줘"])
                    self.assertNotIn("note", out)


class TestOtherProducts(Base):
    """Operations, Logs and NSX answers name the appliance that gave them -- and an infrastructure only where the
    fleet's discovery tied the two together."""

    def test_the_appliance_is_named_when_it_is_known(self):
        with mock.patch.dict(os.environ, {"NSX_HOST": "https://ks-nsx01.rainbow.lab", "LOGS_HOST": "ks-logs.rainbow.lab"}):
            lab = L.Lab()
            self.assertEqual(lab.ask("ops_query", "CPU 사용률 보여줘")["reply"],
                             "**VCF Operations ks-ops.rainbow.lab**" + SAID + "VCF 9 Operations: vSAN 정상, CPU 41%")
            self.assertEqual(lab.ask("logs_query", "로그인 실패 기록")["reply"],
                             "**VCF Operations for Logs ks-logs.rainbow.lab**" + SAID + "VCF Logs: 0줄")
            out = lab.ask("nsx_query", "세그먼트 목록 보여줘")
            self.assertEqual(out["reply"], "**NSX Manager ks-nsx01.rainbow.lab**" + SAID + "VCF 9 NSX 세그먼트 12개")
            # The other infrastructures here are legacy vCenters: they have no NSX, and no chip offers one -- the only chips are
            # NSX's starting questions (starter.py), which name no infrastructure.
            self.assertEqual(out["next"], ["트랜스포트 노드 상태 보여줘", "열린 알람 보여줘"])
            self.assertNotIn("note", out)

    def test_the_real_nsx_product_beside_two_legacy_vcenters(self):
        """NSX's own code (its demo estate) behind the same middleware: every environment answer names the NSX
        Manager in front of its own first sentence, within NSX's cap, and offers no legacy vCenter (they have no NSX)."""
        import test_vm_topology as V
        from fastmcp import FastMCP
        from brcm_mcp.handover import make_middleware
        from nsx_mcp.tools import slim_result

        def lab(cap):
            svc = V.NSX_DEMO.build(cap=cap)
            m = FastMCP("nsx")

            @m.tool(name="nsx_query")
            async def nsx_query(request: str, name: str = ""):
                return slim_result(await svc.query(request=request, name=name, limit=15))
            targets = [L.legacy("ks-vcs7.rainbow.lab", L.vcenter("vc7", [("c7", 3, "green")], "7.0.3")),
                       L.legacy("ks-vcs8.rainbow.lab", L.vcenter("vc8", [("c8", 3, "green")], "8.0.3"))]
            parent = FastMCP("brcm")
            parent.mount(L.vcenter("vc9", [("c9", 4, "red")], "9.1.1.0"))
            parent.mount(m)
            parent.add_middleware(make_middleware({"vcenter_query", "nsx_query"}))
            infra.configure(targets)
            T.configure(targets)
            parent.add_middleware(T.make_all_targets_middleware(targets))
            parent.add_middleware(fleet.make_fleet_middleware(targets))
            return parent
        lead = "**NSX Manager ks-nsx01.rainbow.lab**" + SAID
        for cap in (2800, 1500, 1000):
            for q in ("세그먼트 목록 보여줘", "Tier-1 게이트웨이 목록 보여줘", "Tier-0 게이트웨이 보여줘", "엣지 클러스터 목록 보여줘",
                      "트랜스포트 노드 목록 보여줘", "분산 방화벽 정책 보여줘", "NSX 알람 보여줘", "NSX 토폴로지 그려줘",
                      "NSX 백업 상태 알려줘"):
                with self.subTest(cap=cap, q=q), mock.patch.dict(os.environ, {"NSX_HOST": "ks-nsx01.rainbow.lab",
                                                                               "NSX_MAX_RESPONSE_CHARS": str(cap)}):
                    with mock.patch.dict(os.environ, {"BRCM_INFRA_LINE": "off"}):
                        main = json.loads(L.G.call_tool(lab(cap), "nsx_query", {"request": q}))
                    out = json.loads(L.G.call_tool(lab(cap), "nsx_query", {"request": q}))
                    self.assertNotIn("error", out)
                    was = first(main)
                    self.assertEqual(first(out), (lead.rstrip() + "\n\n" + was) if was.startswith("```") else lead + was)
                    self.assertEqual(out.get("next"), main.get("next"))             # no chip to a vCenter that has no NSX
                    self.assertEqual(out.get("data"), main.get("data"))
                    self.assertLessEqual(wire_len(out), max(cap, wire_len(main)))
        with mock.patch.dict(os.environ, {"NSX_HOST": "ks-nsx01.rainbow.lab"}):
            out = json.loads(L.G.call_tool(lab(2800), "nsx_query", {"request": "ks-vcs7 세그먼트 목록 보여줘"}))
        self.assertEqual(out["error"], "legacy_vcenter_only")
        self.assertTrue(out["reply"].startswith("'ks-vcs7' 은 "), out["reply"][:60])

    def test_an_appliance_the_gateway_has_no_name_for_is_not_named(self):
        lab = L.Lab()                                       # NSX_HOST and LOGS_HOST are not set
        self.assertEqual(lab.ask("nsx_query", "세그먼트 목록 보여줘")["reply"], "VCF 9 NSX 세그먼트 12개")
        self.assertEqual(lab.ask("logs_query", "로그인 실패 기록")["reply"], "VCF Logs: 0줄")

    def test_nsx_is_the_instances_when_sddc_manager_listed_it_there(self):
        lab = L.Lab(sddc=True)
        lab.targets[0].domain.nsx = fleet.Account("ks-nsx01.rainbow.lab", "u", "p")
        with mock.patch.dict(os.environ, {"NSX_HOST": "ks-nsx01.rainbow.lab"}):
            out = lab.ask("nsx_query", "세그먼트 목록 보여줘")
        self.assertEqual(out["reply"], "**sddc-a.rainbow.lab**(NSX Manager ks-nsx01)" + SAID + "VCF 9 NSX 세그먼트 12개")

    def test_a_legacy_vcenter_named_to_them_is_refused_as_before(self):
        lab = L.Lab()
        for tool, q in (("ops_query", "ks-vcs7 CPU 사용률 보여줘"), ("nsx_query", "ks-vcs7 세그먼트 목록 보여줘"),
                        ("logs_query", "ks-vcs7 로그인 실패 기록")):
            with self.subTest(tool=tool):
                out = lab.ask(tool, q)
                self.assertEqual(out, self.off(L.Lab(), tool, q))
                self.assertEqual(out["error"], "legacy_vcenter_only")


class TestWhichAnswers(Base):
    """The one table (infraline.CLASSES): the product's kind of answer decides, never the words asked."""

    def test_the_kinds(self):
        kind = infraline.classify
        table = {"_format": "markdown", "table": "| name |\n|---|\n| a |"}
        self.assertEqual(kind({"ok": True, "headline": "데이터스토어 6개", "data": table}), infraline.LIST)
        self.assertEqual(kind({"ok": True, "headline": "x", "data": table, "page": "16-30 of 40"}), infraline.ENV)
        self.assertEqual(kind({"ok": True, "headline": "x", "data": table, "filter": "power: 3 of 9"}), infraline.ENV)
        self.assertEqual(kind({"ok": True, "headline": "x", "data": table, "used": {"resolved_name": "vm-1"}}), infraline.ENV)
        self.assertEqual(kind({"ok": True, "headline": "x", "data": table, "resolved_name": "vm-1"}), infraline.ENV)
        self.assertEqual(kind({"ok": True, "reply": "VM 188대"}), infraline.ENV)
        self.assertEqual(kind({"ok": True, "reply": "0줄"}), infraline.ENV)
        for left in ({"error": "not_found", "headline": "'x' 이라는 이름의 호스트가 없습니다."},
                     {"error": "no_match", "suggested_reply": "무엇의 목록인지 알려 주세요."},
                     {"redirect": "ops_query", "suggested_reply": "…"},
                     {"ok": False, "reply": "…"},
                     L.DOC_ANSWER, L.DOC_HANDOFF,
                     {"ok": True, "reply": "…", "used": {"source": "knowledge-base", "matched_by": "outline"}},
                     {"ok": True, "reply": "…", "used": {"source": "gateway-infra"}},
                     {"ok": True, "reply": "…", "used": {"source": "gateway-targets"}},
                     {"ok": True, "reply": "…", "used": {"source": "gateway-chart"}},
                     {"ok": True, "reply": "…", "used": {"source": "gateway-issues"}},
                     {"ok": True, "headline": "어느 것?", "candidates": ["a", "b"]},
                     {"ok": True, "reply": "…", "used": {"source": "follow-up"}},
                     "text", None):
            self.assertEqual(kind(left), infraline.LEFT, left)

    def same(self, lab, tool, q, **more):
        a = lab.raw(tool, q, **more)
        with mock.patch.dict(os.environ, {"BRCM_INFRA_LINE": "off"}):
            b = lab.raw(tool, q, **more)
        self.assertEqual(a, b, q)
        return json.loads(a)

    def test_what_is_not_a_value_of_the_environment_is_left_as_it_was(self):
        lab = L.Lab()
        for q in ("VMware 인프라 현황 보여줘", "ks-vcs7 인프라 현황 보여줘", "ks-vcs7 상세 정보",      # the gateway's, named already
                  "ks-vcs7.rainbow.lab 인프라 토폴로지 보여줘",                                    # its picture too (#710)
                  "전체 환경 데이터스토어 목록 보여줘", "모든 vCenter 버전 알려줘",                    # labelled per target
                  "esx99.rainbow.lab 호스트 정보 보여줘", "리소스 풀 목록 보여줘",                    # not found, asked back
                  "ks-vcs7 리소스 풀 목록 보여줘"):
            with self.subTest(q=q):
                self.same(lab, "vcenter_query", q)
        every = self.same(lab, "vcenter_query", "전체 환경 데이터스토어 목록 보여줘")
        self.assertEqual(every["reply"].count("[대상(target): "), 3)
        self.assertNotIn("조회한 결과입니다", every["reply"])

    def test_a_document_is_left_as_it_was(self):
        lab = L.Lab(ops=L.DOC_ANSWER)
        self.same(lab, "ops_query", "vCenter 어댑터 추가하는 방법")
        lab = L.Lab(ops=L.DOC_HANDOFF)
        self.same(lab, "ops_query", "vCenter 어댑터 추가하는 방법")

    def test_one_infrastructure_is_main_byte_for_byte(self):
        lab = L.Lab()
        infra.configure([])
        T.configure([])                                     # the mounted vCenter alone is registered
        with mock.patch.dict(os.environ, {"NSX_HOST": "ks-nsx01.rainbow.lab", "LOGS_HOST": "ks-logs.rainbow.lab"}):
            for q in LISTS + ("호스트 목록 보여줘", "트리거된 알람 보여줘", "전체 토폴로지 그려줘", OWN[0]):
                self.same(lab, "vcenter_query", q)
            for tool in ("ops_query", "nsx_query", "logs_query"):
                self.same(lab, tool, "목록 보여줘")

    def test_the_switch_is_main(self):
        lab = L.Lab()
        with mock.patch.dict(os.environ, {"BRCM_INFRA_LINE": "off"}):
            out = lab.ask("vcenter_query", Q)
            self.assertEqual((out["headline"], out["next"], out["used"]),
                             ("데이터스토어 6개를 표시합니다.", OWN, {"op_id": "get_api_vcenter_datastore"}))
            self.assertEqual(out["note"], LINES + listed(OWN))
            out = lab.ask("vcenter_query", "ks-vcs7 데이터스토어 목록 보여줘")
            self.assertEqual(out["headline"], "[대상(target): legacy/ks-vcs7] 데이터스토어 6개를 표시합니다.")
            self.assertEqual(out["next"], [f"ks-vcs7 {c}" for c in OWN])
            # The one thing off does not leave as on main: the router names the copy in the product's finished
            # lines as it does in `next` (main named `next` only; the model prints the lines -- 159 11-17).
            self.assertEqual(out["note"], LINES + listed(out["next"]))

    def test_only_the_answer_this_call_ended_with_is_headed(self):
        # A refusal after an answer: the product that answered before is not the one this call is about.
        lab = L.Lab()
        lab.ask("vcenter_query", Q)
        out = lab.ask("vcenter_query", "esx99.rainbow.lab 호스트 정보 보여줘")
        self.assertEqual(out["error"], "not_found")
        self.assertTrue(first(out).startswith("'esx99.rainbow.lab' 이라는 이름의 호스트가 없습니다"), first(out))

    def test_a_call_that_ended_with_no_products_answer_names_no_product(self):
        # The refusal for a legacy vCenter writes no last_product: the vCenter answer before it is not this call's.
        lab = L.Lab()
        lab.ask("vcenter_query", Q)
        seen = []
        real = infraline.headed
        with mock.patch.object(infraline, "headed", side_effect=lambda r, product, *a: seen.append(product) or real(r, product, *a)):
            lab.ask("ops_query", "ks-vcs7 CPU 사용률 보여줘")
            lab.ask("vcenter_query", "VMware 인프라 현황 보여줘")
            lab.ask("vcenter_query", Q)
            lab.ask("ops_query", "CPU 사용률 보여줘")
        self.assertEqual(seen, [None, None, "vcenter", "ops"])
        from brcm_mcp.handover import Turn
        turn = Turn()
        turn.last_product = "vcenter"
        turn.last_product = "vcenter"                       # the same product again is another answer
        self.assertEqual((turn.answers, turn.last_product), (2, "vcenter"))

    def test_a_vcenter_with_no_copy_is_not_offered(self):
        # Registered, but not connected (no account): a chip to it would be the router's "not connected" reply.
        lab = L.Lab(extra=[L.legacy("ks-vcs6.rainbow.lab")])
        out = lab.ask("vcenter_query", Q)
        self.assertEqual(out["next"][2:], ["ks-vcs7 데이터스토어 목록 보여줘", "ks-vcs8 데이터스토어 목록 보여줘"])
        self.assertNotIn("ks-vcs6", out["note"])

    def test_a_failure_in_the_line_costs_nothing(self):
        lab = L.Lab()
        with mock.patch.object(infraline, "head", side_effect=RuntimeError("boom")), self.assertLogs("brcm_mcp.infraline"):
            out = lab.ask("vcenter_query", Q)
        self.assertEqual(out["headline"], "데이터스토어 6개를 표시합니다.")


class TestTheHostsOfOneCluster(Base):
    def test_no_other_vcenter_is_offered_for_it(self):
        # "ks-vcs8 ks-mgmt-cl01 호스트 목록" was: of a cluster that vCenter has not, so every host of it came (159, 12-27).
        lab = L.Lab()
        vim = lab.vc9.svc.vim
        read, builds = vim.collect, vim.collect_host_builds

        async def rows_of(kind, props):
            return [{"name": "ks-mgmt-cl01", "_moid": "domain-c8"}] if kind == "ClusterComputeResource" else await read(kind, props)

        async def builds_of():
            return [r if r.get("_vcenter") else dict(r, cluster="ks-mgmt-cl01") for r in await builds()]
        vim.collect, vim.collect_host_builds = rows_of, builds_of
        for q in ("ks-mgmt-cl01 호스트 목록", "ks-mgmt-cl01 호스트 버전", "ks-mgmt-cl01 호스트 몇 대야?"):
            out = lab.ask("vcenter_query", q)
            self.assertIn("ks-mgmt-cl01 클러스터의 ESXi 호스트 4대", first(out), q)
            self.assertFalse([c for c in out["next"] if "ks-mgmt-cl01" in c], q)
            self.assertNotIn("다른 인프라는", str(out), q)
        self.assertTrue([c for c in lab.ask("vcenter_query", "ks-mgmt-cl99 호스트 목록")["next"] if "ks-mgmt-cl99" in c])           # not of this one: it may be another's


class TestTheRestOfTheList(Base):
    """"나머지 보여줘" continues the same list on the same infrastructure, and says whose it is."""

    def off_rest(self, q):
        with mock.patch.dict(os.environ, {"BRCM_INFRA_LINE": "off"}):
            lab = L.Lab()
            lab.ask("vcenter_query", q)
            return lab.ask("vcenter_query", "나머지 보여줘")

    def test_on_the_mounted_vcenter(self):
        self.capped(2800)
        lab = L.Lab()
        one = lab.ask("vcenter_query", Q)
        self.assertEqual(one["headline"], LEAD9 + "전체 40개 중 15개를 표시합니다.")
        self.assertEqual(one["next"][0], "나머지 보여줘")                                # the product's first chip stays first
        self.assertEqual(one["next"][-2:], ["ks-vcs7 데이터스토어 목록 보여줘", "ks-vcs8 데이터스토어 목록 보여줘"])
        rest = lab.ask("vcenter_query", "나머지 보여줘")
        self.assertEqual(rest["headline"], LEAD9 + "데이터스토어 이어서: 전체 40개 중 16~30번째를 표시합니다.")
        main = self.off_rest(Q)
        self.assertEqual(rest["data"], main["data"])
        # Headed, not guided again: the guide stood under the page before.
        self.assertEqual((rest.get("note"), rest["next"]), (main.get("note"), main["next"]))
        self.assertEqual(lab.vc7.calls + lab.vc8.calls, [])

    def test_on_a_legacy_copy(self):
        self.capped(2800)
        for again in ("나머지 보여줘", "ks-vcs7 나머지 보여줘"):                          # typed, and the copy's own chip
            with self.subTest(again=again):
                lab = L.Lab()
                one = lab.ask("vcenter_query", "ks-vcs7 데이터스토어 목록 보여줘")
                self.assertEqual(one["next"][0], "ks-vcs7 나머지 보여줘")
                rest = lab.ask("vcenter_query", again)
                self.assertEqual(rest["headline"], LEAD7 + "데이터스토어 이어서: 전체 40개 중 16~30번째를 표시합니다.")
                self.assertEqual(rest["target"], "legacy/ks-vcs7")
                self.assertEqual(rest["data"], self.off_rest("ks-vcs7 데이터스토어 목록 보여줘")["data"])
                self.assertEqual(lab.vc7.calls, [(Q, ""), ("나머지 보여줘", "")])
                self.assertEqual(lab.vc9.calls, [])
                self.assertEqual(lab.asked_elsewhere(), [])

    def test_the_other_infrastructures_chip_starts_its_own_list(self):
        self.capped(2800)
        lab = L.Lab()
        chip = lab.ask("vcenter_query", Q)["next"][-2]
        self.assertTrue(lab.ask("vcenter_query", chip)["headline"].startswith(LEAD7 + "전체 40개 중 15개"))
        rest = lab.ask("vcenter_query", "나머지 보여줘")                                # of ks-vcs7's, the list last shown
        self.assertEqual(rest["headline"], LEAD7 + "데이터스토어 이어서: 전체 40개 중 16~30번째를 표시합니다.")
        self.assertEqual(len(lab.vc9.calls), 1)


class TestTheCap(Base):
    def test_the_product_caps(self):
        for cap in (2800, 1500, 1000):
            for q, name in ((Q, "**ks-ops.rainbow.lab**"), ("ks-vcs7 데이터스토어 목록 보여줘", "**ks-vcs7.rainbow.lab**")):
                with self.subTest(cap=cap, q=q):
                    self.capped(cap)
                    main = self.off(L.Lab(), "vcenter_query", q)
                    lab = L.Lab()
                    for ask in (q, "나머지 보여줘"):
                        out = lab.ask("vcenter_query", ask)
                        self.assertLessEqual(wire_len(out), cap, ask)
                        self.assertTrue(out["headline"].startswith(name), out["headline"])
                    out = lab.ask("vcenter_query", q)
                    self.assertEqual(rows(out), rows(main))                             # no row was given up
                    self.assertEqual(out["next"][:len(main["next"])], main["next"])     # nor a chip of the product's
                    self.assertTrue(out["headline"].endswith(main["headline"].split("] ")[-1]))

    def test_what_is_given_up_and_in_which_order(self):
        self.capped(2800)
        main = self.off(L.Lab(), "vcenter_query", Q)
        chips = ["ks-vcs7 데이터스토어 목록 보여줘", "ks-vcs8 데이터스토어 목록 보여줘"]
        with mock.patch.object(infraline, "cap", return_value=10 ** 6):
            size = wire_len(L.Lab().ask("vcenter_query", Q))
        seen = []
        for _ in range(7):
            # One character under the shape before: the next shape is what is left.
            os.environ["BRCM_INFRA_LINE_CHARS"] = str(size - 1)
            out = L.Lab().ask("vcenter_query", Q)
            self.assertLessEqual(wire_len(out), size - 1)
            self.assertEqual(rows(out), rows(main))
            self.assertEqual(out["next"][:len(main["next"])], main["next"])
            shape = ("names" if "등록된 다른 인프라" in out.get("note", "") else
                     "sentence" if "다른 인프라는" in out.get("note", "") else "chips" if out["next"][-2:] == chips else
                     "lead" if out["headline"].startswith(LEAD9) else
                     "brief" if out["headline"].startswith("**ks-ops.rainbow.lab**" + SAID) else
                     "name" if out["headline"].startswith("**ks-ops.rainbow.lab**: 전체 40개") else "as it was")
            seen.append(shape)
            if out == main:
                break
            size = wire_len(out)
        self.assertEqual(seen, ["sentence", "chips", "lead", "brief", "name", "as it was"])

    def test_an_answer_that_filled_its_cap_goes_as_it_was(self):
        self.capped(2800)
        main = self.off(L.Lab(), "vcenter_query", Q)
        os.environ["BRCM_INFRA_LINE_CHARS"] = str(wire_len(main))
        self.assertEqual(L.Lab().ask("vcenter_query", Q), main)
        # A copy's answer gives the router's tag for the name, which is shorter: named still, and no larger.
        q = "ks-vcs7 데이터스토어 목록 보여줘"
        main = self.off(L.Lab(), "vcenter_query", q)
        os.environ["BRCM_INFRA_LINE_CHARS"] = str(wire_len(main))
        out = L.Lab().ask("vcenter_query", q)
        self.assertEqual(out["headline"], "**ks-vcs7.rainbow.lab**: 전체 40개 중 15개를 표시합니다.")
        self.assertLessEqual(wire_len(out), wire_len(main))
        self.assertEqual((rows(out), out["next"], out.get("note")), (rows(main), main["next"], main.get("note")))


if __name__ == "__main__":
    unittest.main()
