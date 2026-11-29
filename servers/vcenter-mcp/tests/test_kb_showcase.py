"""The showcase KB answers against the real bundle in kb/vcenter (2026-10-22 rehearsal on 159).

After KB 344682 Resolution the follow-ups were only "KB 344682 Issue/Introduction" and "Cause",
while the next step of the show -- restarting the management agents -- is KB 320280; and the
excerpts marked linked articles this server does not hold as "(미보유)", which the audience could
not read and the model rewrote as "(미보요)". Skipped when the bundle is not in the checkout.
"""
import asyncio
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
KBDIR = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "vcenter"))

# The 16K profile 159 runs (deploy/photon/brcm-mcp.env.template).
PROFILE = {"VC_KB_TRANSLATE_CHARS": "2000", "VC_KB_SHAPE": "prose"}

SHOWCASE = {
    "ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘": "344682",
    "ESXi Management Agents 재시작 방법": "320280",
    "There is no more space for virtual disk 오류 해결 방법": "318352",
    # F1 follow-up (159, 2026-10-23): after the full-datastore logs answer the gateway sends a fix
    # question as "KB 318352 해결 방법" (the pattern's pinned KB).
    "KB 318352 해결 방법": "318352",
    "vCenter SSO 계정이 잠겼어 해결 방법": "326186",
    # F3 follow-ups (159, 2026-10-22): "잠금 해제" opened a licence page; the gateway sends a fix
    # question after the logs answer as "KB 326186 해결 방법".
    "SSO 계정 잠금 해제 방법": "326186",
    "KB 326186 해결 방법": "326186",
    "스냅샷 삭제가 The parent virtual disk has been modified since the child was created 오류로 실패해 해결 방법": "345254",
    "vMotion 이 실패해, Destination host did not receive data from the source host on the vMotion network "
    "해결 방법": "376473",
}


@unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)),
                     "kb/vcenter bundle not in this checkout")
class TestShowcaseKbAnswers(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._saved = {k: os.environ.get(k) for k in PROFILE}
        os.environ.update(PROFILE)
        import demo_dryrun
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        demo_dryrun.build(2800)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        import tempfile
        cls._cache = tempfile.TemporaryDirectory()
        os.environ["VC_KB_CACHE"] = os.path.join(cls._cache.name, "kb.json")
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                     lean_tools=True, turn_memory="global", kb_source=KBDIR, kb_response_chars=2400,
                     kb_translate="all")
        cls.svc = ToolService(cfg, index, demo_dryrun.Rest())
        cls.svc.vim = demo_dryrun.Vim()

    @classmethod
    def tearDownClass(cls):
        for key, value in cls._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        os.environ.pop("VC_KB_CACHE", None)
        cls._cache.cleanup()

    def ask(self, sentence):
        from vcenter_mcp.tools import slim_result, wire_len
        out = slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))
        self.assertLessEqual(wire_len(out), 2800, sentence)
        return out

    @staticmethod
    def _issue_on_page(out):
        """KB 320280's Issue/Introduction (the restart warnings) shown whole on this page."""
        return any(r.get("title") == "Issue/Introduction" and "services.sh restart" in r.get("excerpt", "")
                   and "로 보기" not in r.get("excerpt", "") for r in out.get("data") or [])

    def test_each_showcase_question_opens_its_kb(self):
        for sentence, number in SHOWCASE.items():
            with self.subTest(q=sentence):
                self.assertTrue(str(self.ask(sentence).get("headline", "")).startswith(f"KB {number} "))

    def test_after_the_not_responding_resolution_the_remedies_are_offered(self):
        nxt = self.ask("ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘").get("next") or []
        self.assertEqual(nxt[0], "나머지 보여줘")                     # the document continues: first
        self.assertIn("ESXi Management Agents 재시작 방법", nxt)        # -> KB 320280, F1 Q3
        self.assertTrue(any(line.startswith("KB 318647 ") for line in nxt), nxt)
        self.assertLessEqual(len(nxt), 4)

    def test_a_step_of_the_same_kb_is_offered_with_its_number(self):
        want = {"vCenter SSO 계정이 잠겼어 해결 방법": "KB 326186 vCenter SSO 계정 Unlock 방법",
                "스냅샷 삭제가 The parent virtual disk has been modified since the child was created 오류로 "
                "실패해 해결 방법": "KB 345254 vim-cmd vmsvc/reload 로 VM 다시 읽는 방법",
                "vMotion 이 실패해, Destination host did not receive data from the source host on the "
                "vMotion network 해결 방법": "KB 376473 vmkping 으로 vMotion 네트워크 MTU 확인 방법"}
        for sentence, line in want.items():
            with self.subTest(q=sentence):
                self.assertIn(line, self.ask(sentence).get("next") or [])

    def test_every_offered_remedy_opens_the_kb_it_names(self):
        expect = {"ESXi Management Agents 재시작 방법": "320280"}
        for sentence in SHOWCASE:
            for line in self.ask(sentence).get("next") or []:
                if line == "나머지 보여줘" or "요약해줘" in line:
                    continue
                m = re.match(r"KB (\d+) ", line)
                number = expect.get(line) or (m.group(1) if m else None)
                if not number:
                    continue
                with self.subTest(q=sentence, offer=line):
                    self.assertTrue(str(self.ask(line).get("headline", "")).startswith(f"KB {number} "))

    def test_an_article_we_do_not_hold_is_its_broadcom_link(self):
        out = self.ask("ESXi 호스트가 응답 없음(Not Responding) 상태야, 해결 방법 알려줘")
        text = str(out.get("data"))
        self.assertNotIn("미보유", text)
        self.assertRegex(text, r"\(https://knowledge\.broadcom\.com/external/article/\d+\)")

    # Opening pages before the first-page cap (16K profile, this bundle, 10-23): wire chars.
    FIRST_PAGE_BEFORE = {"vMotion 이 실패해, Destination host did not receive data from the source host on the "
                         "vMotion network 해결 방법": (2015, "vmkping -I vmkX"),
                         "There is no more space for virtual disk 오류 해결 방법": (2264, "데이터스토어 공간을 확보"),
                         "vCenter SSO 계정이 잠겼어 해결 방법": (2090, "Unlock"),
                         "스냅샷 CID 불일치 해결 방법": (1994, "snapshot_chain_script.sh")}

    def _pages(self, sentence):
        pages = [self.ask(sentence)]
        while len(pages) < 8:
            out = self.ask("나머지 보여줘")
            if "문서의 끝" in str(out.get("headline")):
                break
            pages.append(out)
        return pages

    def test_the_opening_page_is_short_and_holds_the_first_step(self):
        # 159 F4 Q1 (10-23): gemma 26B at 16K went silent twice after KB 376473's full Resolution page.
        from vcenter_mcp.tools import wire_len
        for sentence, (before, step) in self.FIRST_PAGE_BEFORE.items():
            with self.subTest(q=sentence):
                out = self.ask(sentence)
                text = str(out.get("data"))
                self.assertLessEqual(wire_len(out), min(before - 300, 1700))
                self.assertIn(step, text)
                # the agreed match line, unchanged; under the headline when the passages are titled
                self.assertIn("근거 일치도: ★", text + str(out.get("summary", "")))
                if "318352" not in out.get("headline", ""):
                    # KB 318352's Resolution and Additional Information fit page 1 whole (read on, fill).
                    self.assertEqual((out.get("next") or [""])[0], "나머지 보여줘")

    def test_the_pages_continue_without_repeats_and_cover_the_resolution(self):
        sentence = next(iter(self.FIRST_PAGE_BEFORE))
        pages = self._pages(sentence)
        self.assertGreaterEqual(len(pages), 2)
        self.assertIn("vmkping -I vmkX", str(pages[0].get("data")))
        seen = []
        for page in pages:
            for row in page.get("data") or []:
                head = re.sub(r"\s+", " ", row.get("excerpt", ""))[:60]
                self.assertNotIn(head, seen)                          # nothing shown twice
                seen.append(head)
        # Compared as words: the pages are shaped (bullets, code fences), the section is raw.
        def words(text):
            # Hangul too: the showcase KBs are served from the Korean sidecar (10-23).
            return " ".join(re.findall(r"[a-z0-9가-힣]+", text.lower()))
        shown = words(" ".join(r.get("excerpt", "") for p in pages for r in p.get("data") or []))
        kb = self.svc.kb
        checked = 0
        for pos in kb._by_id.get("kb-376473") or []:
            section = kb.sections[pos]
            if section.heading != "Resolution":
                continue
            for sentence_text in re.split(r"(?<=[.:])\s+|\n+", section.text):
                w = words(sentence_text).split()
                if len(w) >= 6:
                    checked += 1
                    with self.subTest(sentence=" ".join(w[:8])):
                        self.assertIn(" ".join(w[:6]), shown)
        self.assertGreater(checked, 10)

    def test_what_the_short_page_leaves_off_is_pointed_to(self):
        # QA M1/L1/L2 on f6cdfa3: KB 320280's Issue/Introduction warnings, KB 318352's Symptoms and a
        # KB 322249 paragraph were on the full page and on no page after the cap.
        from vcenter_mcp.tools import wire_len
        out = self.ask("ESXi Management Agents 재시작 방법")
        text = str(out.get("data"))
        self.assertIn("ESXi Host Client", text)
        if not self._issue_on_page(out):
            # The Korean sidecar is short enough that KB 320280 fits one page; without it the
            # warnings come as a pointer line.
            self.assertIn("주의(KB 320280 Issue/Introduction): ", text)
            self.assertIn("services.sh restart", text)
            self.assertIn("'KB 320280 Issue/Introduction' 로 보기", text)
        self.assertTrue(str(self.ask("KB 320280 Issue/Introduction").get("headline", "")).startswith(
            "KB 320280 · Issue/Introduction"))
        # With #19 "나머지 보여줘" also reads the part of the article before the answer, so KB 318352's
        # Symptoms and KB 322249's script section are on a later page, not a pointer (L1 on #19).
        for sentence, title in (("There is no more space for virtual disk 오류 해결 방법", "Symptoms"),
                                ("VCF 9.1 에서 vCenter 인증서 교체 방법", "Replacing certificates using the script")):
            with self.subTest(q=sentence):
                pages = self._pages(sentence)
                self.assertNotIn(f"'{title}", str(pages[0].get("data")))
                self.assertTrue(any(str(r.get("title", "")).startswith(title)
                                    for p in pages[1:] for r in p.get("data") or []), [p.get("headline") for p in pages])
        # F4 stays short with its first step; a section that paging reaches gets no pointer.
        # 1,400 + the Broadcom link the opening page now carries (admin decision on #19, 10-23).
        f4 = self.ask(next(iter(self.FIRST_PAGE_BEFORE)))
        # Korean (sidecar, pasted not translated) holds two more steps on the page (1,529, 10-23).
        self.assertLessEqual(wire_len(f4), 1560)
        self.assertIn("vmkping -I vmkX", str(f4.get("data")))
        self.assertNotIn("로 보기", str(f4.get("data")))
        self.assertNotIn("로 보기", str(self.ask("vCenter SSO 계정이 잠겼어 해결 방법").get("data")))

    def test_a_warning_pointer_keeps_its_condition(self):
        # QA M1 on 456f4bf: "Do not use the services.sh restart command ... On ESXi hosts:" without its
        # list read as an unconditional ban; the NOTE stopped before what restarting may do.
        out = self.ask("ESXi Management Agents 재시작 방법")
        if self._issue_on_page(out):
            return                       # the warnings are on the page whole, with their conditions
        text = str(out.get("data"))
        line = next(x for x in text.split("'excerpt': ") if "주의(KB 320280" in x)
        # English page or the Korean sidecar (10-23): the condition list comes with the ban either way.
        self.assertRegex(line, r"On ESXi hosts: running vSAN, Link Aggregation Control Protocol \(LACP\), NSX, "
                               r"using shared graphics|사용하지 마세요: vSAN 을 사용하는 경우, LACP\(Link Aggregation "
                               r"Control Protocol\)를 사용하는 경우, 환경에 NSX 가 구성된 경우, View 환경에서 공유 그래픽")
        if "NOTE:" in line:
            self.assertRegex(line, r"NOTE: Restarting ESXi management agents may: \w+")
        if "참고:" in line:
            self.assertRegex(line, r"참고: ESXi 관리 에이전트를 재시작하면 [^:]+: \S+")
        self.assertNotIn("esxcli", line)                                  # no code in the quote

    def test_a_section_opened_by_name_is_whole_and_pages_on(self):
        # QA M2/L2 on 456f4bf: the section stopped at "If NSX is configured in the environment" and
        # "나머지 보여줘" then sent the model to another tool.
        out = self.ask("KB 320280 Issue/Introduction")
        text = str(out.get("data"))
        last = [self.svc.kb.sections[p].text.splitlines()[-1] for p in self.svc.kb._by_id["kb-320280"]
                if self.svc.kb.sections[p].heading == "Issue/Introduction"][0]
        for words in ("esxcli software vib list", "VGPU, vDGA, vSGA", last[:40]):
            self.assertIn(words, text)
        self.assertIn("/etc/init.d/hostd restart", str(self.ask("나머지 보여줘").get("data")))
        end = self.ask("나머지 보여줘")
        self.assertEqual(end.get("headline"), "문서의 끝입니다. 더 볼 내용이 없습니다.")
        self.assertIsNone(end.get("redirect"))
        self.ask("KB 318352 Symptoms")
        more = self.ask("나머지 보여줘")
        self.assertIsNone(more.get("redirect"))
        self.assertIn("(이어서)", str(more.get("headline")))
        # QA L1: a cut title points with a short label that opens the section. With #19 paging reaches
        # that section, so the first page points to nothing; the short label still opens it.
        cert = str(self.ask("VCF 9.1 에서 vCenter 인증서 교체 방법").get("data"))
        self.assertNotIn("is...' 로 보기", cert)
        self.assertTrue(str(self.ask("KB 322249 Replacing certificates using the script").get("headline", ""))
                        .startswith("KB 322249 · Replacing certificates"))

    def test_no_page_about_the_asked_subject_is_not_found(self):
        # 159, 2026-10-26: no document held is about checking hostd, and these came back as KB 317890's
        # qedentv driver fix (★★☆), the IPSec VPN page and the NSX Edge bridge page.
        for sentence in ("호스트의 `hostd` 서비스 상태를 확인하는 방법",
                         "ESX 호스트의 hostd 서비스 상태 확인하는 방법 알려줘",
                         "ESX 호스트의 hostd 서비스 상태 확인하는 방법 알려줘. IPSec VPN 검색하지 마.",
                         "hostd 상태 확인 방법"):
            out = self.ask(sentence)
            self.assertEqual(out.get("headline"), "문서에서 해당 내용을 찾지 못했습니다.", sentence)
            self.assertFalse(out.get("data"), sentence)
            # What was taken back is not offered either.
            if "IPSec" in sentence:
                self.assertNotIn("IPSec", str(out.get("next")), sentence)

    def test_a_page_that_names_the_subject_still_answers(self):
        self.assertIn("320280", str(self.ask("ESXi Management Agents 재시작 방법").get("headline")))
        self.assertIn("IPSec VPN", str(self.ask("IPSec VPN 세션 상태 확인 방법").get("headline")))

    def test_past_the_end_the_note_leaves_no_room_to_write_more(self):
        self.ask("ESXi Management Agents 재시작 방법")
        # The opening page is shorter now (VC_KB_FIRST_PAGE_CHARS): read on to the end.
        for _ in range(6):
            out = self.ask("나머지 보여줘")
            if "문서의 끝" in str(out.get("headline")):
                break
        self.assertEqual(out.get("headline"), "문서의 끝입니다. 더 볼 내용이 없습니다.")
        self.assertIn("기억으로 쓰지 말 것", out.get("note", ""))
