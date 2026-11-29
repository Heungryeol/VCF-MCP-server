"""#19 on the showcase rehearsal branch (admin review 2026-10-23), against the real bundle in kb/vcenter.

159 shortens the opening KB page to 1,500 (VC_KB_FIRST_PAGE_CHARS); #19's link, summary and bold titles
only came at a cap of 2,000, so they were on no first page. Admin decision: the first page carries the
Broadcom link, the three summary lines come on "나머지 보여줘", titles where the page allows. Also: a
passage on page 1 came back as the first row of page 2 (M2), and an addon's "Article ID" note and title
line were pages of their own (L2). Skipped when the bundle is not in the checkout.
"""
import asyncio
import os
import re
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
KBDIR = os.path.abspath(os.path.join(HERE, "..", "..", "..", "kb", "vcenter"))
HAVE_BUNDLE = os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR))

F1 = "There is no more space for virtual disk 오류 해결 방법"
F2_Q3 = "ESXi Management Agents 재시작 방법"
F4 = "vMotion 이 실패해, Destination host did not receive data from the source host on the vMotion network 해결 방법"
F5 = "스냅샷 삭제가 The parent virtual disk has been modified since the child was created 오류로 실패해 해결 방법"
LINK = "https://knowledge.broadcom.com/external/article/"


def _service(first_page):
    """The 16K profile 159 runs; `first_page` None keeps the default (1,500 for prose)."""
    env = {"VC_KB_TRANSLATE_CHARS": "2000", "VC_KB_SHAPE": "prose"}
    if first_page is not None:
        env["VC_KB_FIRST_PAGE_CHARS"] = str(first_page)
    saved = {k: os.environ.get(k) for k in list(env) + ["VC_KB_CACHE", "VC_KB_FIRST_PAGE_CHARS"]}
    os.environ.update(env)
    cache = tempfile.TemporaryDirectory()
    os.environ["VC_KB_CACHE"] = os.path.join(cache.name, "kb.json")
    try:
        import demo_dryrun
        from vcenter_mcp.config import Config
        from vcenter_mcp.spec_index import ApiIndex
        from vcenter_mcp.tools import ToolService
        demo_dryrun.build(2800)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        cfg = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                     lean_tools=True, turn_memory="global", kb_source=KBDIR, kb_response_chars=2400,
                     kb_translate="all")
        svc = ToolService(cfg, index, demo_dryrun.Rest())
        svc.vim = demo_dryrun.Vim()
        svc.kb.load()
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    return svc, cache


def _ask(svc, sentence):
    from vcenter_mcp.tools import slim_result
    return slim_result(asyncio.run(svc.query(request=sentence, limit=15)))


def _pages(svc, sentence):
    pages = [_ask(svc, sentence)]
    while len(pages) < 8:
        out = _ask(svc, "나머지 보여줘")
        if "문서의 끝" in str(out.get("headline")):
            break
        pages.append(out)
    return pages


@unittest.skipUnless(HAVE_BUNDLE, "kb/vcenter bundle not in this checkout")
class TestShortOpeningPage(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.svc, cls._cache = _service(None)

    @classmethod
    def tearDownClass(cls):
        cls._cache.cleanup()

    def test_link_on_the_first_page_summary_on_the_second(self):
        for sentence in (F1, F4, F5):
            with self.subTest(q=sentence):
                pages = _pages(self.svc, sentence)
                self.assertGreaterEqual(len(pages), 2)
                first, second = pages[0], pages[1]
                self.assertIn(LINK, str(first.get("headline")))
                # Page 1 holds no summary lines; the match line stays on page 1 -- in the first
                # passage, or under the headline when the passages carry titles (157, 10-23).
                self.assertNotIn("Issue: ", str(first.get("summary", "")))
                self.assertIn("근거 일치도: ★", str(first.get("data")) + str(first.get("summary", "")))
                self.assertTrue(str(second.get("summary", "")).startswith("Issue: "), second.get("summary"))
                self.assertNotIn("근거 일치도", second["summary"])
                self.assertNotIn("근거 일치도", second.get("note", ""))
                self.assertFalse(any("summary" in p for p in pages[2:]))   # once

    def test_first_page_stays_short(self):
        from vcenter_mcp.tools import wire_len
        out = _ask(self.svc, F4)
        self.assertLessEqual(wire_len(out), 1560)       # 1,529 with the Korean sidecar
        self.assertIn("vmkping -I vmkX", str(out.get("data")))

    def test_no_passage_twice(self):
        for sentence in (F1, F4, F5):
            with self.subTest(q=sentence):
                seen = []
                for page in _pages(self.svc, sentence):
                    for row in page.get("data") or []:
                        head = re.sub(r"\s+", " ", re.sub(r"\*\*근거 일치도[^*]*\*\*", "", row.get("excerpt", "")))
                        head = head.strip()[:60]
                        self.assertNotIn(head, seen)
                        seen.append(head)

    def test_no_page_of_addon_chrome(self):
        titles = [str(r.get("title", "")) for p in _pages(self.svc, F5) for r in p.get("data") or []]
        self.assertFalse([t for t in titles if t == "(intro)" or t.startswith("Article ID")], titles)
        self.assertIn("Cause", titles)                                     # the article before the answer is read

    def test_the_note_counts_the_pointer_line(self):
        out = _ask(self.svc, F2_Q3)
        rows = out.get("data") or []
        said = re.search(r"print all (\d+)", out.get("note", ""))
        if len(rows) > 1:
            self.assertTrue(said, out.get("note"))
            self.assertEqual(int(said.group(1)), len(rows))
            self.assertTrue(all(r.get("title") for r in rows), rows)


@unittest.skipUnless(HAVE_BUNDLE, "kb/vcenter bundle not in this checkout")
class TestWholeFirstPage(unittest.TestCase):
    """VC_KB_FIRST_PAGE_CHARS=0 (157, a full first page): the summary stays on the first page."""

    @classmethod
    def setUpClass(cls):
        cls.svc, cls._cache = _service(0)

    @classmethod
    def tearDownClass(cls):
        cls._cache.cleanup()

    def test_summary_on_the_first_page(self):
        out = _ask(self.svc, F4)
        self.assertIn(LINK, str(out.get("headline")))
        self.assertTrue(str(out.get("summary", "")).startswith("**근거 일치도: ★"), out.get("summary"))
        second = _ask(self.svc, "나머지 보여줘")
        self.assertNotIn("summary", second)


class TestKoreanWarnings(unittest.TestCase):
    """A Korean sidecar's warning keeps its condition on the pointer line, as an English one does
    (showcase F2 Q3: KB 320280's restart warnings on the opening page, 10-23)."""

    def test_the_ban_comes_with_its_list(self):
        from vcenter_mcp.kb import _warning_said, shape_excerpt
        shaped = shape_excerpt("경고:\n다음에 해당하는 ESXi 호스트에서는 services.sh restart 명령을 사용하지 마세요:\n"
                               "vSAN 을 사용하는 경우\n\x04esxcli vsan cluster get\n환경에 NSX 가 구성된 경우",
                               as_written=True)
        said = _warning_said(shaped)
        self.assertIn("사용하지 마세요: vSAN 을 사용하는 경우, 환경에 NSX 가 구성된 경우", said)
        self.assertNotIn("esxcli", said)
        self.assertFalse(said.startswith("경고"))


@unittest.skipUnless(HAVE_BUNDLE, "kb/vcenter bundle not in this checkout")
class TestStepsBeforeBackground(unittest.TestCase):
    """F2 Q3: the restart procedures first, the background (Issue/Introduction) after them."""

    @classmethod
    def setUpClass(cls):
        cls.svc, cls._cache = _service(None)

    @classmethod
    def tearDownClass(cls):
        cls._cache.cleanup()

    def test_both_procedures_and_the_warning_on_the_opening_page(self):
        out = _ask(self.svc, F2_Q3)
        titles = [str(r.get("title", "")) for r in out.get("data") or []]
        self.assertTrue(titles[0].startswith("Restart management agents in ESXi using the Host Client"), titles)
        self.assertTrue(titles[1].startswith("Restart management agents in ESXi Using ESXi Shell"), titles)
        text = str(out.get("data"))
        self.assertIn("/etc/init.d/vpxa restart", text)
        self.assertIn("services.sh restart", text)                    # the warning, whole or as its line

    def test_a_how_to_without_esxi_still_leads_with_the_steps(self):
        # 157 (10-23): "Management Agents 재시작 방법" opened on Issue/Introduction.
        out = _ask(self.svc, "Management Agents 재시작 방법")
        self.assertIn("Host Client", str(out.get("headline")))
        self.assertIn("/etc/init.d/vpxa restart", str(out.get("data")))

    def test_the_match_line_is_not_under_a_passage_title(self):
        # 157 (10-23): "… Host Client: 근거 일치도: ★★☆ 보통" on one line, then dropped.
        out = _ask(self.svc, F2_Q3)
        self.assertTrue(str(out.get("summary", "")).startswith("**근거 일치도: ★"), out.get("summary"))
        self.assertNotIn("근거 일치도", str(out.get("data")))

    def test_a_korean_label_is_no_summary_line(self):
        # 157 (10-23): "Resolution: 중요: 진행하기 전에 Understanding the difference …"
        lines = self.svc.kb.summary_lines("kb-344682")
        self.assertEqual(lines[-1], "Resolution: 아래 문제 해결 단계를 하나씩 확인합니다.")


if __name__ == "__main__":
    unittest.main()
