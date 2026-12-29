"""#655 K-06 (#536 2-1): "vSphere 7 지원 종료일" opened KB 88698 (ESXi 7.0 on Apple hardware) at three stars.

The bundle had no lifecycle article; Broadcom's End of General Support notices are now in
kb/vcenter/addon-vsphere-eogs-20261116.tar.gz, and the answer is the notice of the version asked -- the date is the KB's.
"""
import asyncio
import json
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_chip_rest_section_552 import KBDIR, service  # noqa: E402
from vcenter_mcp.kb import (VSPHERE_EOS_ALL, VSPHERE_EOS_ALL_EN, VSPHERE_LIFECYCLE, KnowledgeBase, asks_eos_without_product,  # noqa: E402
                            asks_vsphere_eos, eos_version)

ADDON = os.path.join(KBDIR, "addon-vsphere-eogs-20261116.tar.gz")


class TestTheSentence(unittest.TestCase):

    def test_an_end_of_support_question(self):
        for q in ("vSphere 7 지원 종료일", "ESXi 7.0 지원 종료일", "vSphere 7 end of support date", "vCenter 6.7 지원 종료",
                  "ESXi 7 지원 언제까지야?", "vSphere 8 EOGS", "vSAN 7.0 end of general support", "vSphere 7 지원 기간",
                  # R679-1
                  "ESXi 7.0 언제까지 지원돼?", "vSphere 7 지원 종료일 보여줘", "vSphere 8 서포트 종료일",
                  "ESXi 7.0.3 지원 종료일", "vSphere 9 지원 종료일",
                  # R679r2-5: "어떻게 돼?" asks for the state, not a way; R679r2-6: a release written together.
                  "vSphere 7 지원 종료 어떻게 돼?", "ESXi 7 지원 종료 어떻게 되나요?", "ESXi7.0 지원 종료일", "ESXi 7.0U3 지원 종료일"):
            with self.subTest(q):
                self.assertTrue(asks_vsphere_eos(q))

    def test_this_environment_or_another_product_is_not(self):
        # "지원 종료된 ESXi 호스트 있어?" asks for rows (#655 K-13); NSX and Tools have no notice here.
        for q in ("지원 종료된 ESXi 호스트 있어?", "vSphere 7 호스트 목록 보여줘", "NSX 4.1 지원 종료일", "vSphere 7 업그레이드 방법",
                  "KB 415405 요약해줘", "지원 종료일",
                  # R679-3: not a release, or how to move off one.
                  "ESXi SD 카드 부팅 지원 종료", "vSphere 8 에서 지원 종료된 CPU", "vmklinux 드라이버 지원 종료", "vCenter TLS 1.0 지원 종료",
                  "vSphere 7 지원 종료 후 업그레이드 방법", "지원 종료된 vSphere 7 VM 몇 대야?",
                  # R679r2-2: no vSphere word, or another product's -- answered with vSphere 8.0's date before.
                  "지원 종료 공지 있어?", "지원 종료 KB 목록", "Aria Operations 8 EOGS", "NSX-T 3.2 end of general support",
                  "VCF 5.2 지원 종료 공지", "NSX 4.1 지원 종료 공지", "VMware Tools 지원 종료 KB", "Windows Server 2012 지원 종료 KB",
                  "vSphere 8 과 NSX 4 지원 종료일",
                  # R679r2-5: a guest OS, Flash, how to get patches, while it lasts.
                  "vSphere 7 에서 Windows 2012 지원 종료", "vCenter 7 Flash 지원 종료", "vSphere 7 EOS 이후 패치 받는 법", "ESXi 7 지원 종료 후 버전 올리기", "ESXi 7 EOS 후 버전 업그레이드",
                  "ESXi 7 지원 기간 동안 패치",
                  # R679r2-6 and this environment: a host name or address, "이 환경", a count -- now that the notice is
                  # answered before this environment's routes (R679r2-1).
                  "esx8 지원 종료", "esx7-01 지원 종료일", "esx08 은 지원 종료 버전이야?", "10.0.0.7 의 vCenter 지원 종료",
                  "이 환경 ESXi 지원 종료됐어?", "지원 종료된 vCenter 몇 대야", "지원 종료된 ESXi 호스트",
                  # The two other articles of the bundle are found by their own words, not as the notices list.
                  "지원 종료된 vCenter 의 인증서 갱신", "지원 종료 버전 ESXi 설치 파일 받기", "vSphere 7 ISO 다운로드 지원 종료"):
            with self.subTest(q):
                self.assertFalse(asks_vsphere_eos(q))

    def test_the_version(self):
        self.assertEqual([eos_version(q) for q in ("vSphere 7 지원 종료일", "ESXi 6.7 EOS", "vSphere 8.0 지원", "esx08 지원 종료",
                                                   "ESXi 7.0.3 지원 종료일", "vSphere 9.1 지원 종료", "지원 종료 6개월 남은 vSphere 8",
                                                   "10.0.0.7 의 vCenter 지원 종료",
                                                   # R679r2-6: host names are not releases; a release written together is.
                                                   "esx8 지원 종료", "esx7-01 지원 종료일", "ESXi7.0 지원 종료일", "ESXi 7.0U3 지원")],
                         ["7.0", "6.7", "8.0", "", "7.0", "9.1", "8.0", "", "", "", "7.0", "7.0"])


def as_of():
    """The day under the table, as the answer writes it: changed with the rows before packaging, not in these tests."""
    from vcenter_mcp.kb import VSPHERE_LIFECYCLE_AS_OF
    year, month, day = VSPHERE_LIFECYCLE_AS_OF
    return f"{year}년 {month}월 {day}일 기준"


class TestTheLifecycleTable(unittest.TestCase):

    def test_every_date_is_a_day_a_month_or_unknown_and_the_rows_go_newest_first(self):
        from vcenter_mcp.kb import VSPHERE_LIFECYCLE, VSPHERE_LIFECYCLE_AS_OF
        import datetime
        datetime.date(*VSPHERE_LIFECYCLE_AS_OF)
        releases = [tuple(int(p) for p in row[0].split(".")) for row in VSPHERE_LIFECYCLE]
        self.assertEqual(releases, sorted(releases, reverse=True))
        for release, *dates, ids in VSPHERE_LIFECYCLE:
            for d in dates:
                with self.subTest(release=release, date=d):
                    if d is not None:
                        # A day, a month, or one day per product where Broadcom gives them apart (9.0's end of support).
                        self.assertRegex(d, r"^(?:\d{4}-\d{2}(-\d{2})?|vCenter \d{4}-\d{2}-\d{2} / ESXi \d{4}-\d{2}-\d{2})$")
            ga, eogs, eotg = dates
            # The phases in order, where both are known to the day.
            # A cell with one day per product (9.0) is checked day by day (R697-2: it was skipped as not ten long).
            days = lambda d: re.findall(r"\d{4}-\d{2}-\d{2}", d or "") if d and len(d) != 7 else []
            for early, late in ((ga, eogs), (eogs, eotg)):
                for e in days(early):
                    for l in days(late):
                        self.assertLess(e, l)

    def test_both_copies_carry_the_same_table_and_answer(self):
        # The two kb.py are copies; the table, its date and the answer are changed together, in both (R692-7: a bold
        # or a guard dropped from NSX's copy alone went unnoticed when only the table was compared).
        def parts(path):
            text = open(path, encoding="utf-8").read()
            # From the table to eos_version: the judgement's patterns too (R692r2-2: "eotg" dropped from one copy passed).
            start = text.index("VSPHERE_LIFECYCLE_AS_OF = ")
            table = text[start:text.index("\ndef eos_version(", start)]
            start = text.index("    def vsphere_eos_catalog(")
            return table, text[start:text.index("\n    def ", start + 10)]
        mine = os.path.join(HERE, "..", "src", "vcenter_mcp", "kb.py")
        nsx = os.path.join(HERE, "..", "..", "nsx-mcp", "src", "nsx_mcp", "kb.py")
        self.assertEqual(parts(nsx), parts(mine))

    def test_the_state_after_the_end_is_the_table(self):
        # A review R682A-1: "후·뒤" alone sent these to the search (KB 88698, an uplink table).
        for q in ("ESXi 7 지원 종료 후 어떻게 돼?", "ESXi 7.0 지원 종료 뒤 일정", "vSphere 7.0 EOS 후 영향",
                  "vSphere 7 지원 종료 후 어떻게 되나요?", "vSphere 7.0 EoGS 후 지원 범위", "vSphere 7 지원 종료 후 기술 지원 기간",
                  # R682A-2: a patch, an upgrade or an update with no "버전" after the end found nothing better than the
                  # table (KB 88698, an uplink table, "찾지 못했습니다").
                  "ESXi 7 EOS 후 패치", "ESXi 7 지원 종료 후 패치", "vSphere 7 EOS 후 업그레이드", "ESXi 7.0 EoGS 후 업데이트"):
            with self.subTest(q):
                self.assertTrue(asks_vsphere_eos(q))

    def test_the_terms_the_footnotes_teach_ask_for_the_table(self):
        # R692-5: "vSphere 7 EoTG 언제야" was no_match -- the answer's footnote had just taught the word.
        for q in ("vSphere 7 EoTG 언제야", "vSphere 7 기술 안내 종료일", "vSphere 7 End of Technical Guidance",
                  "vCenter 7 technical guidance end date", "vSphere 7 기술 안내 기간 언제까지", "vSphere 7 technical guidance 언제까지"):
            with self.subTest(q):
                self.assertTrue(asks_vsphere_eos(q))
        for q in ("vSphere 7 기술 안내 문서", "vSphere 7 기술 지원 요청 방법", "ESXi SD 카드 부팅 지원 종료",
                  # R692r2-1: a guidance document by name is not its end.
                  "vSphere 8 technical guidance 문서", "vSphere 8 security technical guidance 어디 있어?",
                  "vSAN 8 ESA technical guidance", "vSphere 8 design technical guidance pdf"):
            with self.subTest(q):
                self.assertFalse(asks_vsphere_eos(q))


@unittest.skipUnless(os.path.isfile(ADDON), "kb/vcenter end-of-support add-on not in this checkout")
class TestTheAnswer(unittest.TestCase):

    def ask(self, q, svc=None):
        return asyncio.run((svc or service()).query(request=q, limit=20))

    def test_the_notice_of_the_version_asked_comes_first(self):
        for q, kb in (("vSphere 7 지원 종료일", "KB 415405"), ("ESXi 7.0 지원 종료일", "KB 415405"),
                      ("vSphere 8 지원 종료일", "KB 459135"), ("vCenter 6.7 지원 종료", "KB 326984"),
                      ("vSphere 7 end of support date", "KB 415405")):
            with self.subTest(q):
                out = self.ask(q)
                self.assertIn(kb, out["headline"])
                self.assertNotIn("88698", json.dumps(out, ensure_ascii=False))
                self.assertIn(f"{kb} ", " ".join(out.get("next") or []) + " ")
                self.assertNotIn("연장 지원", out["headline"])      # R679-5: none of the six says so
        # R679-4: the date is in the answer, read from the notice, so it needs no second call and no memory.
        for q, date in (("vSphere 8 지원 종료일", "2027-10-11"), ("vCenter 6.7 지원 종료", "2022-10-15"),
                        ("vSphere 6.0 EOS", "2020-03-12")):
            with self.subTest(q):
                self.assertIn(f"(EoGS)는 {date}", self.ask(q)["headline"])

    def test_seven_gives_the_end_of_support_not_the_ga_date(self):
        # R679r2-3: the 7.0 line was the table's header and ESXi row, the GA date (April 2, 2020) first.
        for q in ("vSphere 7 지원 종료일", "vSAN 7 지원 종료일", "vCenter 7 지원 종료일"):
            with self.subTest(q):
                out = self.ask(q)
                self.assertIn(f"(EoGS)는 2025-10-02, 기술 안내 종료(EoTG)는 2027-04-02입니다({as_of()}). "
                              "일반 지원 종료 공지는 KB 415405 입니다.", out["headline"])
                self.assertNotIn("2020-04-02", out["headline"])
                # Its row alone, so not in bold (#702 R702-5).
                self.assertIn("| vSphere 7.0 | 2020-04-02 | 2025-10-02 | 2027-04-02 | 415405, 326984 |", out["reply"])

    def test_one_table_with_the_asked_release_in_bold_and_the_terms_in_footnotes(self):
        # 11-16 (admin request): one table per release -- GA, EoGS, EoTG -- the asked one in bold, terms below.
        for q, label in (("vSphere 8 지원 종료일", "vSphere 8.0"), ("ESXi 6.5 지원 종료", "vSphere 6.5"),
                         ("ESXi 6.7 EOS", "vSphere 6.7"), ("vSphere 6.0 지원 종료 언제야?", "vSphere 6.0"),
                         ("vSphere 9 지원 종료일", "vSphere 9.0"), ("ESXi 9.1 EOS", "vSphere 9.1")):
            with self.subTest(q):
                reply = self.ask(q)["reply"]
                # That release's row alone (#659 G-47: the model cut seven rows down to it and lost the rest), and a row
                # by itself is not in bold (#702 R702-5).
                rows = [line for line in reply.splitlines() if "vSphere " in line and line.startswith("| ")]
                self.assertEqual(len(rows), 1)
                self.assertTrue(rows[0].startswith(f"| {label} |"))
                self.assertNotIn("**", reply)
                self.assertIn("| 버전 | GA¹ | EoGS² | EoTG³ | 공지 KB |", reply)
                self.assertIn(as_of(), reply)
                for mark in ("¹ GA(General Availability)", "² EoGS(End of General Support)",
                             "³ EoTG(End of Technical Guidance)"):
                    self.assertIn(mark, reply)
        # A date the sources do not agree on is said to be unknown, never filled in (9.0's technical guidance), and a
        # month is as much as is written (6.5/6.7's end of technical guidance).
        seven = self.ask("vSphere 모든 버전 지원 종료일")["reply"]
        # GA and end of general support from Broadcom's lifecycle page (11-16): 9.0's differs by product.
        self.assertIn("| vSphere 9.0 | 2025-06-17 | vCenter 2027-09-17 / ESXi 2027-11-12 | 미확인⁴ | - |", seven)
        self.assertIn("| vSphere 9.1 | 2026-05-12 | 2028-08-12 | 미확인⁴ | - |", seven)
        self.assertIn("| vSphere 6.7 | 2018-04-17 | 2022-10-15 | 2023-11⁴ | 326984 |", seven)
        self.assertIn("(EoGS)는 2028-08-12, 기술 안내 종료(EoTG)는 미확인입니다", self.ask("ESXi 9.1 EOS")["headline"])
        six = self.ask("vSphere 6.0 지원 종료 언제야?")["headline"]
        self.assertIn("기술 안내 종료(EoTG)는 2022-03-12", six)
        for q in ("vSphere 지원 종료 정책", "vSphere 6.3 지원 종료일"):
            with self.subTest(q):
                self.assertNotIn("| **", self.ask(q)["reply"])

    def test_the_answer_fits_the_document_cap(self):
        from vcenter_mcp.tools import wire_len
        # Every release asked, not four sentences (R697r2-1: 6.5/6.7 carry the most chips and were the largest, unmeasured).
        from vcenter_mcp.kb import VSPHERE_LIFECYCLE
        asked = [f"vSphere {r} 지원 종료일" for r, *_ in VSPHERE_LIFECYCLE]
        for q in asked + ["vSphere 지원 종료 정책", "vSphere 6.3 지원 종료일"]:
            with self.subTest(q):
                self.assertLess(wire_len(self.ask(q)), 1800)

    def test_the_note_says_to_carry_the_date(self):
        # R679r2-4: "KB 번호만 옮길 것" told the model to drop the date the headline quotes.
        self.assertIn("Print `reply` verbatim", self.ask("vSphere 8 지원 종료일")["note"])
        self.assertNotIn("KB 번호만", self.ask("vSphere 지원 종료 정책")["note"])

    def test_the_tool_answers_before_this_environments_routes(self):
        # R679r2-1: the judgment was true and the tool still answered no_match ("… 보여줘", "서포트 종료일") or the
        # host list ("언제까지야?") -- the first tests looked at asks_vsphere_eos only.
        for q in ("vSphere 7 지원 종료일 보여줘", "vSphere 7 서포트 종료일", "ESXi 7 지원 언제까지야?",
                  "vSphere 7 지원 종료 어떻게 돼?", "vSphere 7 지원 종료 공지 보여줘"):
            with self.subTest(q):
                out = self.ask(q)
                self.assertEqual((out.get("used") or {}).get("matched_by"), "vsphere-eos")
                self.assertIn("KB 415405", out["headline"])

    def test_a_release_named_by_the_model_is_still_the_notice(self):
        out = asyncio.run(service().query(request="지원 종료일 보여줘", name="vSphere 7", limit=20))
        self.assertEqual((out.get("used") or {}).get("matched_by"), "vsphere-eos")

    def test_this_environment_and_other_products_keep_their_answers(self):
        # R679r2-2/-6 through the tool: another product's question got vSphere 8.0's date quoted; the environment's
        # questions keep the routes they had on main.
        for q in ("Aria Operations 8 EOGS", "NSX-T 3.2 end of general support", "VCF 5.2 지원 종료 공지",
                  "esx8 지원 종료", "esx7-01 지원 종료일", "이 환경 ESXi 지원 종료됐어?", "지원 종료된 ESXi 호스트 있어?",
                  "ESXi 7 지원 기간 동안 패치"):
            with self.subTest(q):
                out = self.ask(q)
                self.assertNotEqual((out.get("used") or {}).get("matched_by"), "vsphere-eos")
                self.assertNotIn("October 11, 2027", json.dumps(out, ensure_ascii=False))

    def test_a_licence_or_this_environment_said_as_state_keeps_its_route(self):
        # R679r3-1: ahead of the licence route the early branch answered the licence's support term with the notice list
        # (and quoted 8.0's date). R679r3-2: "현재·대상 목록" is this environment. Both keep main's routes.
        for q in ("vSphere 8 라이선스 지원 만료", "vCenter 8 라이선스 지원 기간 보여줘", "ESXi 7 라이선스 지원 종료일",
                  "vSphere 라이선스 지원 만료", "vSphere 8 SnS 지원 만료일", "현재 ESXi 버전 지원 종료일",
                  "ESXi 7 지원 종료 대상 목록", "ESXi 7 에서 NVMe over TCP 지원 언제부터?", "vSphere 8 에서 vGPU 지원 언제부터 돼?"):
            with self.subTest(q):
                out = self.ask(q)
                self.assertNotEqual((out.get("used") or {}).get("matched_by"), "vsphere-eos")
                self.assertNotIn("October 11, 2027", json.dumps(out, ensure_ascii=False))

    def test_a_release_with_no_notice_is_offered_no_other_releases_kb(self):
        # R679-2: "vSphere 9 지원 종료일" was given vSphere 8.0's KB as its chip. 9.0 has its row now, and no notice.
        out = self.ask("vSphere 9 지원 종료일")
        # To the next clause (R697-2): a day per product is a day, not "(일자 미확인)".
        self.assertIn("vSphere 9.0 의 일반 지원 종료(EoGS)는 vCenter 2027-09-17 / ESXi 2027-11-12, 기술 안내 종료(EoTG)는 미확인입니다",
                      out["headline"])
        # The source of each column, with the rows that are not the Broadcom page's, and the footnote the marks point at.
        self.assertIn("GA·EoGS 는 Broadcom 제품 수명 주기 페이지(9.0 ESXi 는 VCF·VVF 9.0 행, 6.x GA·6.0 EoGS 는 "
                      "공개 집계·KB 318892), EoTG 는 그 페이지에 값이 없어", out["reply"])
        self.assertIn("⁴ 공개 자료끼리 맞지 않아 비워 두거나(미확인) 일자가 맞지 않아 월까지만 적음.", out["reply"])
        # No notice for 9.0, so no KB chip -- only every release's table (#659 G-47).
        self.assertEqual(out.get("next"), ["vSphere 모든 버전 지원 종료일"])
        # A release outside the table is said to be, and is not answered with another row.
        out = self.ask("vSphere 6.3 지원 종료일")
        self.assertIn("표에 없습니다", out["headline"])
        self.assertFalse(out.get("next"))

    def test_the_other_releases_are_one_chip_away(self):
        # #659 G-47: the seven-row table under a one-release question was cut to that row by the agent model, the
        # footnotes and the bold lost. The release asked is answered with its row; the chip asks for every row.
        out = self.ask("vSphere 7 지원 종료일")
        self.assertEqual(out.get("next"), ["KB 415405 요약해줘", "vSphere 모든 버전 지원 종료일"])
        every = self.ask(out["next"][-1])
        self.assertEqual(every["used"]["matched_by"], "vsphere-eos")
        self.assertEqual(every["used"]["version"], "-")
        rows = [line for line in every["reply"].splitlines() if line.startswith("| vSphere ")]
        self.assertEqual([r.split(" | ")[0] for r in rows], [f"| vSphere {r}" for r, *_ in VSPHERE_LIFECYCLE])
        self.assertNotIn("| **", every["reply"])
        self.assertFalse(every.get("next"))
        # In English the chip is English, and lands the same.
        eng = self.ask("vSphere 7 end of support date")
        if (eng.get("used") or {}).get("matched_by") == "vsphere-eos":
            self.assertIn("show the end of support of every vSphere release", eng.get("next") or [])
        self.assertEqual(self.ask("show the end of support of every vSphere release")["used"]["version"], "-")

    def test_anything_but_one_plain_release_is_every_row(self):
        # #702 R702-1: "vSphere 8 과 7 비교" cut to 8.0 alone dropped 7.0. R702r2-1·2: reading every number as a release added
        # 8.0 for "2026년 8월 기준" and dropped 6.3 from "6.3 과 7". So one row only when one release is all the sentence
        # says; anything else is the seven rows as before. Every release asked is in bold (#764 K-43, R692-6: "8 과 7 비교"
        # bolded 8.0 alone); a month beside the release is none (R702r2-1), and its row stays plain.
        for q, first, bold, plain in (("vSphere 8 과 7 지원 종료일 비교", "8.0", {"8.0", "7.0"}, "9.0"),
                                      ("vSphere 7이랑 8 지원 종료일 알려줘", "7.0", {"7.0", "8.0"}, "9.0"),
                                      ("ESXi 7, 8 지원 종료일", "7.0", {"7.0", "8.0"}, "9.0"),
                                      ("vSphere 6.5 6.7 EOS", "6.5", {"6.5", "6.7"}, "7.0"),
                                      ("vSphere 7 지원 종료일 2026년 8월 기준", "7.0", {"7.0"}, "8.0"),
                                      ("vSphere 8 지원 종료일 9월 기준으로 알려줘", "8.0", {"8.0"}, "9.0")):
            with self.subTest(q):
                out = self.ask(q)
                rows = [line for line in out["reply"].splitlines() if line.startswith("| ") and "vSphere" in line]
                self.assertEqual(len(rows), len(VSPHERE_LIFECYCLE))
                self.assertEqual({r.split("**")[1].removeprefix("vSphere ") for r in rows if r.startswith("| **")}, bold)
                self.assertTrue(any(r.startswith(f"| vSphere {plain} |") for r in rows))
                self.assertIn(f"vSphere {first} 의 일반 지원 종료(EoGS)는", out["headline"])
                self.assertNotIn(VSPHERE_EOS_ALL, out.get("next") or [])
                self.assertNotIn(VSPHERE_EOS_ALL_EN, out.get("next") or [])
        # A release outside the table beside one in it is still said to be outside (R702r2-2).
        self.assertIn("vSphere 6.3 의 일정은 아래 표에 없습니다", self.ask("vSphere 6.3 과 7 지원 종료")["headline"])
        # One release with a count, an update or a patch beside it is still one release: its row alone.
        for q in ("vSphere 7 지원 종료 6개월 전", "ESXi 7.0U3 지원 종료일", "vSphere 8.0.2 지원 종료일",
                  "vSphere 7 지원 종료 이상 증상", "vSphere 7 지원 종료 언제부터야?"):
            with self.subTest(q):
                rows = [line for line in self.ask(q)["reply"].splitlines() if line.startswith("| ") and "vSphere" in line]
                self.assertEqual(len(rows), 1)

    def test_a_span_of_releases_is_every_row_with_the_named_in_bold(self):
        # "8 이상" is 8.0, 9.0 and 9.1: every row, the release named in bold (R702-1).
        for q in ("ESXi 8 이하 지원 종료", "vSphere 8 or later end of support", "vSphere 7 이전 버전 지원 종료일"):
            with self.subTest(q):
                rows = [line for line in self.ask(q)["reply"].splitlines() if line.startswith("| ") and "vSphere" in line]
                self.assertEqual(len(rows), len(VSPHERE_LIFECYCLE))
                self.assertEqual(len([r for r in rows if r.startswith("| **")]), 1)
        out = self.ask("vSphere 8 이상 지원 종료일")
        rows = [line for line in out["reply"].splitlines() if line.startswith("| ") and "vSphere" in line]
        self.assertEqual(len(rows), len(VSPHERE_LIFECYCLE))
        self.assertEqual([r for r in rows if r.startswith("| **")], [r for r in rows if r.startswith("| **vSphere 8.0**")])
        self.assertNotIn(VSPHERE_EOS_ALL, out.get("next") or [])

    def test_the_rest_after_each_answer_says_what_is_left(self):
        # R702-4: after every row "나머지" offered the every-row chip back; after the asked row it is that chip.
        from vcenter_mcp.tools import EOS_LIST_NO_MORE, EOS_ROWS_NO_MORE
        from vcenter_mcp.kb import VSPHERE_EOS_ALL
        self.assertIn(VSPHERE_EOS_ALL, EOS_ROWS_NO_MORE)
        self.assertNotIn(VSPHERE_EOS_ALL, EOS_LIST_NO_MORE)
        self.assertEqual(self.ask("vSphere 7 지원 종료일")["used"]["rows"], "asked")
        self.assertEqual(self.ask("vSphere 모든 버전 지원 종료일")["used"]["rows"], "every")
        # And what "나머지 보여줘" really answers after each (R702r2-5: the constants alone passed a function that never chose).
        for first, said in (("vSphere 7 지원 종료일", EOS_ROWS_NO_MORE), ("vSphere 모든 버전 지원 종료일", EOS_LIST_NO_MORE)):
            with self.subTest(first):
                svc = service()
                svc.config.turn_memory = "global"
                svc.turns.mode = "global"
                self.ask(first, svc)
                self.assertIn(said, json.dumps(self.ask("나머지 보여줘", svc), ensure_ascii=False))

    def test_the_unknown_mark_is_explained_only_when_it_is_shown(self):
        # 8.0's row has every day: no "⁴" in it, so no footnote for it. 9.0's has one, and so does the full table.
        eight = self.ask("vSphere 8 지원 종료일")["reply"]
        self.assertNotIn("⁴", eight)
        for q in ("vSphere 9 지원 종료일", "vSphere 모든 버전 지원 종료일"):
            with self.subTest(q):
                self.assertIn("⁴ 공개 자료끼리 맞지 않아", self.ask(q)["reply"])

    def test_no_version_lists_the_notices(self):
        out = self.ask("vSphere 지원 종료 정책")
        self.assertIn("버전별", out["headline"])
        self.assertGreaterEqual(out["reply"].count("\n| vSphere"), 4)

    def test_more_after_the_list_opens_no_other_document(self):
        # R679-6: with the conversation remembered (the first version of this test had turn_memory="none" and passed
        # whatever the code did), neither "나머지" nor "더 자세히" after the list opens the article read before it.
        for follow in ("나머지 보여줘", "더 자세히"):
            with self.subTest(follow):
                svc = service()
                svc.config.turn_memory = "global"
                svc.turns.mode = "global"
                self.ask("vCLS VM 이 없어졌어", svc)
                self.ask("vSphere 7 지원 종료일", svc)
                self.assertNotIn("376425", json.dumps(self.ask(follow, svc), ensure_ascii=False))

    def remembering(self):
        svc = service()
        svc.config.turn_memory = "global"
        svc.turns.mode = "global"
        return svc

    def test_more_after_a_list_answered_before_the_host_route_opens_nothing(self):
        # R679r2-1 with the conversation remembered: the list now comes from the early branch, not the documents block.
        svc = self.remembering()
        self.ask("vCLS VM 이 없어졌어", svc)
        self.assertEqual((self.ask("ESXi 7 지원 언제까지야?", svc).get("used") or {}).get("matched_by"), "vsphere-eos")
        for follow in ("더 자세히", "나머지 보여줘"):
            with self.subTest(follow):
                self.assertNotIn("376425", json.dumps(self.ask(follow, svc), ensure_ascii=False))

    def test_a_remedy_after_the_list_is_the_list_again(self):
        # R679r2-5: "해결 방법은?" after the list opened KB 377738 (Mass ESXi Host "Not Responding") with a
        # "KB 88698 요약해줘" chip -- the article K-06 was about.
        svc = self.remembering()
        self.ask("vCLS VM 이 없어졌어", svc)
        self.ask("vSphere 7 지원 종료일", svc)
        out = self.ask("해결 방법은?", svc)
        said = json.dumps(out, ensure_ascii=False)
        self.assertEqual((out.get("used") or {}).get("matched_by"), "vsphere-eos")
        self.assertIn("지원 종료 일정 표였습니다", out["headline"])
        self.assertTrue(out["reply"].startswith("직전 답("))
        for kb in ("377738", "88698", "376425"):
            self.assertNotIn(kb, said)
        self.assertNotIn("376425", json.dumps(self.ask("더 자세히", svc), ensure_ascii=False))


# The notices the lifecycle table cites: none of them is an answer to a question the table does not take.
NOTICES = ("459135", "415405", "326984", "318892")


class TestTheSentence764(unittest.TestCase):
    """#764 K-36·K-37·K-43: the sentences the #679·#692 reviews left (R679r3-3·5, R692-6)."""

    def test_a_device_or_a_feature_is_not_a_release(self):
        # K-37 (R679r3-3): the documents path, after the routes, answered these with the release table.
        for q in ("vSphere 8 NFS 3 지원 종료", "vSphere 9 에서 vVols 지원 종료", "vSAN 지원 종료된 디스크 컨트롤러",
                  "ESXi 7 에서 NVMe over TCP 지원 종료", "vSphere 8 vGPU 지원 종료"):
            with self.subTest(q):
                self.assertFalse(asks_vsphere_eos(q))
        # A disk stays the release's question (review R771-2): without the table the search opened KB 88698 (Apple Mac).
        for q in ("ESXi 7 디스크 지원 종료", "vSphere 8 디스크 지원 종료일?", "vSAN 8 디스크 지원 종료", "vSAN 지원 종료된 디스크"):
            with self.subTest(q):
                self.assertTrue(asks_vsphere_eos(q))

    def test_end_of_support_written_with_hyphens(self):
        # K-37 (R679r3-5): "ESXi 7 end-of-support" opened KB 88698 (Mac hardware).
        for q in ("ESXi 7 end-of-support", "vSphere 8 end-of-life", "vCenter 7 end-of-general-support",
                  "vSphere 7 end-of-technical-guidance"):
            with self.subTest(q):
                self.assertTrue(asks_vsphere_eos(q))

    def test_another_product_beside_vsphere_is_not_vsphere_alone(self):
        # K-37 (R679r3-5): taking aria or vcf out of _EOS_OTHER passed every test.
        for q in ("Aria 8 과 vSphere 8 EOGS", "VCF 5.2 의 vSphere 지원 종료일", "vSphere 8 과 Aria 8 지원 종료일"):
            with self.subTest(q):
                self.assertFalse(asks_vsphere_eos(q))

    def test_no_product_at_all_is_asked_back(self):
        # K-36: no product word -- not the table (R679r2-2), and not the search's KB 428874 either.
        for q in ("지원 종료 공지 있어?", "지원 종료 KB 목록", "지원 종료 KB 목록 보여줘", "지원 종료일 알려줘", "EOL 공지 있어?"):
            with self.subTest(q):
                self.assertTrue(asks_eos_without_product(q))
        for q in ("vSphere 7 지원 종료일", "NSX 지원 종료 공지", "EOS 4.22 지원 종료 언제야?", "Arista EOS 지원 종료",
                  "라이선스 지원 만료일", "지원 종료된 호스트 있어?", "이 환경 지원 종료됐어?", "지원 종료 후 업그레이드 방법",
                  "KB 415405 요약해줘", "지원 종료된 인증서 갱신", "SD 카드 지원 종료",
                  # Arista's OS, an upgrade, a policy: their search answers stay (Arista EOS 4.22's End of Software Support
                  # page, KB 318968, the Product Support Notes page).
                  "EOS 지원 종료 언제야?", "지원 만료 전에 버전 올리기", "지원 종료 정책",
                  # Hardware (review R771-1): main opened KB 428874 "Deprecated CPU Systems / Servers in ESX 9.0".
                  "지원 종료된 서버 있어?", "지원 종료된 장비 있어?", "지원 종료된 시스템 알려줘", "EOL server list"):
            with self.subTest(q):
                self.assertFalse(asks_eos_without_product(q))

    def test_a_release_outside_six_to_nine_next_to_a_product_word(self):
        # K-43 (R692-6): "vSphere 5.5" and "vSphere 10" were read as no release. A count is no release ("ESXi 2 대"), and
        # the 6~9 ones are read as before ("ESXi 8 대" stays 8.0, R679r3-5).
        self.assertEqual([eos_version(q) for q in ("vSphere 5.5 지원 종료일", "vSphere 10 지원 종료", "ESXi 4.1 EOL",
                                                   "vCenter5.5 지원 종료일", "ESXi 2 대 지원 종료", "ESXi 8 대 지원 종료")],
                         ["5.5", "10.0", "4.1", "5.5", "", "8.0"])
        # "일반" is no count (review R771-5): the most common Korean form.
        self.assertEqual([eos_version(q) for q in ("vSphere 5.5 일반 지원 종료일", "vSphere 10 일반 지원 종료", "ESXi 5.5 일반지원 종료")],
                         ["5.5", "10.0", "5.5"])
        self.assertTrue(asks_vsphere_eos("vCenter5.5 지원 종료일"))
        # The 6 of "6.7U3" alone is no 6.0 (it was bolded once every release asked was).
        from vcenter_mcp.kb import eos_versions
        self.assertEqual(eos_versions("ESXi 6.7U3 vs 7.0 지원 종료"), ["6.7", "7.0"])


@unittest.skipUnless(os.path.isfile(ADDON), "kb/vcenter end-of-support add-on not in this checkout")
class TestTheAnswer764(unittest.TestCase):

    def ask(self, q, svc=None, **kw):
        return asyncio.run((svc or service()).query(request=q, limit=20, **kw))

    def remembering(self):
        svc = service()
        svc.config.turn_memory = "global"
        svc.turns.mode = "global"
        return svc

    def test_no_product_is_asked_which_with_the_vsphere_table_one_chip_away(self):
        # K-36: KB 428874 (a deprecated CPU list) and the bundle's table of contents.
        for q in ("지원 종료 공지 있어?", "지원 종료 KB 목록", "지원 종료 KB 목록 보여줘"):
            with self.subTest(q):
                out = self.ask(q)
                self.assertEqual((out.get("used") or {}).get("matched_by"), "eos-which-product")
                self.assertTrue(out["reply"].startswith("어느 제품의 지원 종료인지 알려 주세요."))
                self.assertEqual(out.get("next"), [VSPHERE_EOS_ALL])
                self.assertNotIn("428874", json.dumps(out, ensure_ascii=False))
        # The inventory is still the answer to the documents asked about.
        self.assertIn("이 서버가 가진 문서", self.ask("가지고 있는 KB 문서 리스트")["headline"])

    def test_more_after_the_question_back_opens_nothing_read_before_it(self):
        # As after the table (R679-6): "더 자세히" read on from KB 376425 asked before.
        for q in ("지원 종료 공지 있어?", "VCF 5.2 지원 종료 공지"):
            with self.subTest(q):
                svc = self.remembering()
                self.ask("vCLS VM 이 없어졌어", svc)
                self.ask(q, svc)
                self.assertNotIn("376425", json.dumps(self.ask("더 자세히", svc), ensure_ascii=False))

    def test_another_products_notice_is_not_a_vsphere_one(self):
        # K-36·K-37 (R679r3-4): "VCF 5.2 지원 종료 공지" opened KB 326984, vSphere 6.5/6.7/7.0's dates.
        out = self.ask("VCF 5.2 지원 종료 공지")
        said = json.dumps(out, ensure_ascii=False)
        for kb in NOTICES:
            self.assertNotIn(kb, said)
        # Since 2026-12-24 VCF has dates of its own (vcf_eos: 5.2.x is KB 456708's); a sentence it does not read still says there is no notice.
        self.assertIn("Broadcom KB 456708", out["headline"])
        said = self.ask("VCF 5.2 지원 종료되면 Edge 어떻게 돼?")["headline"]
        self.assertIn("VCF 의 지원 종료 공지가 없습니다", said)
        # Another page the search opens for another product stands.
        self.assertIn("p.504", self.ask("NSX 9 지원 종료일")["headline"])
        # NSX 4.x is a row of KB 456708 as well: its date, not the VCF 9.1 manual's page of notes.
        self.assertIn("VMware NSX 4.x 의 지원 종료(End of Service)는 2027-10-11", self.ask("NSX 4.1 지원 종료일")["headline"])
        self.assertIn("End of Feature Support Notice", self.ask("VMware Tools 지원 종료")["headline"])

    def test_a_device_or_a_feature_gets_no_release_notice(self):
        # K-37 (R679r3-3): the release table, then the search's KB 326984 (vSAN releases' dates) for a disk controller.
        for q in ("vSphere 8 NFS 3 지원 종료", "vSphere 9 에서 vVols 지원 종료", "vSAN 지원 종료된 디스크 컨트롤러",
                  "ESXi 7 에서 NVMe over TCP 지원 종료"):
            with self.subTest(q):
                out = self.ask(q)
                self.assertNotEqual((out.get("used") or {}).get("matched_by"), "vsphere-eos")
                for kb in NOTICES:
                    self.assertNotIn(f"KB {kb}", out.get("headline") or "")
        # Review R771-2: the table goes only for the part's own document or "not found" with the reason.
        self.assertIn("vVols", self.ask("vSphere 9 에서 vVols 지원 종료")["headline"])
        for q in ("vSphere 8 NFS 3 지원 종료", "ESXi 7 에서 NVMe over TCP 지원 종료"):
            with self.subTest(q):
                self.assertIn("기능·장치의 지원 종료 문서가 없습니다", self.ask(q)["headline"])

    def test_another_document_for_a_part_is_the_table_again(self):
        # Review R771-2: a document that is not the part's ("Increasing the disk space for the VCSA" for an NFS sentence)
        # is worse than the table main gave.
        svc = service()
        svc.kb.available()
        other = {"status": 200, "ok": True, "source": "kb", "headline": "KB 316602 · Increasing the disk space for the VCSA",
                 "data": [{"excerpt": "-"}], "_article": "kb-316602"}
        out = svc.kb._not_vsphere_notice("vSphere 8 NFS 3 지원 종료", dict(other))
        self.assertEqual((out.get("used") or {}).get("matched_by"), "vsphere-eos")
        own = dict(other, headline="VCF 9.1 문서 p.1 · NFS 4.1 support")
        self.assertIs(svc.kb._not_vsphere_notice("vSphere 8 NFS 3 지원 종료", own), own)

    def test_a_disk_is_the_table_as_on_main(self):
        # Review R771-2: KB 88698 (Apple Mac) ★★★, KB 316602, KB 317689 opened for these once the table left.
        for q in ("ESXi 7 디스크 지원 종료", "vSphere 8 디스크 지원 종료일?", "vSAN 8 디스크 지원 종료"):
            with self.subTest(q):
                self.assertEqual((self.ask(q).get("used") or {}).get("matched_by"), "vsphere-eos")

    def test_hardware_keeps_mains_article(self):
        # Review R771-1.
        for q in ("지원 종료된 서버 있어?", "지원 종료된 장비 있어?"):
            with self.subTest(q):
                self.assertTrue(self.ask(q)["headline"].startswith("KB 428874"))

    def test_the_hyphenated_sentence_is_the_table(self):
        out = self.ask("ESXi 7 end-of-support")
        self.assertEqual((out.get("used") or {}).get("matched_by"), "vsphere-eos")
        self.assertNotIn("88698", json.dumps(out, ensure_ascii=False))

    def test_a_name_that_is_no_release_keeps_its_route(self):
        # K-37 (R679r3-5, M7): opening _RELEASE_NAME's gate passed every test; the name of a host the model lifted is looked
        # up, not taken as the release ("esx-mgmt" has no digit, so the judgement alone does not stop it).
        out = self.ask("ESXi 7 지원 언제까지야?", name="esx-mgmt")
        self.assertNotEqual((out.get("used") or {}).get("matched_by"), "vsphere-eos")
        self.assertIn("esx-mgmt", json.dumps(out, ensure_ascii=False))

    def test_more_after_the_best_practices_list_opens_nothing_read_before_it(self):
        # K-37 (R679r3-5, M14): taking forget_kb() out after the best-practices list passed every test; "더 자세히" then read
        # on from the page before it (p.3020, vSAN encryption).
        svc = self.remembering()
        self.ask("vSAN 암호화 켜는 법", svc)
        self.ask("HA 모범 사례", svc)
        self.assertNotIn("p.3020", json.dumps(self.ask("더 자세히", svc), ensure_ascii=False))

    def test_a_release_outside_the_table_is_said_to_be(self):
        # K-43 (R692-6): the table came with "vSphere 버전별 지원 종료 일정입니다" and no word of the release asked.
        for q, said in (("vSphere 5.5 지원 종료일", "vSphere 5.5 의 일정은 아래 표에 없습니다"),
                        ("vSphere 10 지원 종료", "vSphere 10.0 의 일정은 아래 표에 없습니다")):
            with self.subTest(q):
                out = self.ask(q)
                self.assertEqual((out.get("used") or {}).get("matched_by"), "vsphere-eos")
                self.assertTrue(out["headline"].startswith(said), out["headline"])
                self.assertNotIn("| **", out["reply"])

    def test_vsan_66_is_the_day_its_notice_gives(self):
        # K-43 (R692-6): "vSphere 6.6 의 일정은 표에 없습니다" while KB 326984 gives vSAN 6.6's end of general support.
        out = self.ask("vSAN 6.6 지원 종료일")
        self.assertTrue(out["headline"].startswith("vSAN 6.6 의 일반 지원 종료(EoGS)는 2022-10-15 입니다"), out["headline"])
        self.assertIn("KB 326984 요약해줘", out.get("next") or [])
        self.assertEqual(out["reply"].count("\n| vSphere"), len(VSPHERE_LIFECYCLE))
        self.assertNotIn("| **", out["reply"])
        # vSphere has no 6.6: that sentence is still said to be outside the table.
        self.assertIn("vSphere 6.6 의 일정은 아래 표에 없습니다", self.ask("vSphere 6.6 지원 종료일")["headline"])


if __name__ == "__main__":
    unittest.main()
