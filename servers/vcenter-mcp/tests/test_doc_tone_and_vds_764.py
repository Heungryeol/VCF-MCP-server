"""Issue #764 K-11, K-59 (②), K-39: five sentences that are the documents' and went to this environment's tables.

  K-11  "라이선스 서버 다운 영향" (no answer): "다운 영향" as a noun phrase was not an effect asked. Only the license
        server: the review of #827 (R827-1/2) found every other subject took a wrong manual in one copy or the other, and
        the English "download link/url" opened unrelated pages -- left to main.
  K-59  "NIC 카운터 리셋 돼?" (the network list): whether it can be done -- the NIC counters only (R827-3). The English "where can I see", "known issue" and
        "common issues" readings of the first draft were taken back to main by the admin QA of #822 (F1·F3·F5).
  K-39  "VDS 업그레이드 방법" was withheld ("찾지 못했습니다") because the page that is about it spells the abbreviation out.

Run with:  cd tests && PYTHONPATH=../src:. python3 -m unittest test_doc_tone_and_vds_764
"""
import asyncio
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import demo_dryrun                                    # noqa: E402
from vcenter_mcp import kb                            # noqa: E402
from vcenter_mcp.config import Config                  # noqa: E402
from vcenter_mcp.spec_index import ApiIndex            # noqa: E402
from vcenter_mcp.tools import ToolService, slim_result   # noqa: E402


class TestTheDocumentsAreAskedInEnglishToo(unittest.TestCase):

    def test_these_are_document_questions(self):
        for text in ("라이선스 서버 다운 영향", "라이선스 서버 다운 영향 알려줘", "license server 다운 영향?",
                     "NIC 카운터 리셋 돼?", "NIC 카운터 리셋 가능?", "nic 카운터 초기화 가능해?"):
            with self.subTest(text=text):
                self.assertTrue(kb.wants_kb(text), text)

    def test_this_environments_rows_stay_live(self):
        # A named thing, a list asked for, a now: the same words, this environment's.
        for text in ("where can I see the host list?", "where can I find esx08 vmnic stats?", "esx08 다운 영향",
                     "이번 장애 영향 알려줘", "show vmnic error counters", "vmnic 상태 보여줘", "known issue 가 있는 호스트 목록", "알려진 이슈 보여줘",
                     "지금 다운 영향 받는 VM"):
            with self.subTest(text=text):
                self.assertFalse(kb.wants_kb(text), text)


class TestWhatTheReviewTookBackToMain(unittest.TestCase):
    """#822 admin QA: these readings put documents over live tables (F1·F3·F5) or the license KB over a vCenter question
    (F4); they are main's again."""

    def test_these_stay_this_environments(self):
        for text in ("T0 다운 영향 받는 세그먼트", "NSX Edge 다운 영향 받는 세그먼트", "엣지 다운 영향 받는 게이트웨이",
                     "업링크 다운 영향 받는 세그먼트", "where can I see the segments", "where can I see BGP neighbors",
                     "where can I check NSX Edge CPU", "most common storage path issues?", "스토리지 경로 known issue 있어?",
                     "NIC 드롭 known issue 있어?", "where can I see it", "known issue 있어?", "common issues 없어?",
                     "vCenter down impact", "vCenter downtime impact on HA"):
            with self.subTest(text=text):
                self.assertFalse(kb.wants_kb(text), text)

    def test_what_the_second_review_took_back_to_main(self):
        # #827 review R827-1..4: other subjects of "다운 영향", the English download link, counters other than the NIC's
        # or asked whether they were reset -- each took a wrong page in one copy or the other.
        for text in ("세그먼트 다운 영향", "T0 다운 영향", "ESXi 다운 영향", "SDDC Manager 다운 영향", "PSC 다운 영향",
                     "NTP 서버 다운 영향", "NSX Manager 다운 영향", "NSX Edge 다운 영향 알려줘", "업링크 다운 영향?",
                     "VCF Operations 다운 영향", "VCF Operations 다운 영향?", "셧 다운 영향", "라이선스 서버 셧 다운 영향",
                     "VCF 9 download URL", "VCF 9.0 download link", "ESXi 9.0 download url", "vCenter download url 어디야",
                     "NSX 4.2 download link?", "PowerCLI download page", "카운터 리셋 돼?", "카운터 리셋 되었나요?",
                     "NIC 카운터 리셋 되었는지 확인해줘", "세그먼트 카운터 리셋 돼?", "vmnic 통계 초기화 돼?",
                     "vmnic 통계 초기화 가능?", "esx08 NIC 카운터 리셋 돼?"):
            with self.subTest(text=text):
                self.assertFalse(kb.wants_kb(text), text)
                self.assertFalse(kb.asks_a_document_tone_510(text), text)

    def test_the_whole_sentence_is_the_question(self):
        # Mutation guard: without the anchors the license server's words inside a longer sentence would be a document.
        # The first four are stopped by other guards too; the rest only by the anchors and the narrow words (#827 review
        # P2-1: removing ^, $, the NIC anchors, or letting "되었나요"/the English words in survived the four alone).
        for text in ("라이선스 서버 다운 영향 받는 VM", "지금 라이선스 서버 다운 영향", "NIC 카운터 리셋 돼? esx08 은",
                     "esx08 의 NIC 카운터 리셋 가능?", "VCF 라이선스 서버 다운 영향", "vCenter 라이선스 서버 다운 영향",
                     "만약 라이선스 서버 다운 영향", "라이선스 서버 다운 영향 그리고 HA 영향", "라이선스 서버 다운 영향 vs vCenter 다운 영향",
                     "ESXi NIC 카운터 리셋 돼?", "vSphere NIC 카운터 리셋 가능?", "NSX NIC 카운터 리셋 돼?",
                     "NIC 카운터 리셋 돼 0 이면 정상?", "NIC 카운터 리셋 되었나요?", "license server down impact",
                     "License Server down 영향"):
            with self.subTest(text=text):
                self.assertFalse(kb.asks_a_document_tone_510(text), text)

    def test_shutdown_and_scale_down_are_not_down(self):
        for text in ("셧다운 영향", "스케일 다운 영향", "셧 다운 영향", "라이선스 서버 셧다운 영향"):
            with self.subTest(text=text):
                self.assertIsNone(kb._TONE_IF.search(text))

    def test_only_vds_is_spelt_out(self):
        # The page's words are checked one by one: "vss" -> standard + switch opened a distributed-switch page (F2).
        self.assertEqual(set(kb._SPELT_OUT), {"vds"})


def _page(title, *sections):
    return f"<html><head><title>{title}</title></head><body>" + "".join(f"<h2>{h}</h2><p>{t}</p>" for h, t in sections) + "</body></html>"


# The article that is about it names "VDS" in one section and spells the switch out in the one that answers: "VDS" is rare in
# the corpus (a few sections of a hundred), and the section the answer opens on never says it. Sixty filler pages keep it rare.
FILES = {
    "kb-324546.html": _page(
        "DVS upgrade might fail",
        ("Resolution", "Upgrade the vSphere Distributed Switch during a maintenance window. To upgrade, right-click the "
                       "Distributed Switch, choose Upgrade, and select the target version for the upgrade."),
        ("Notes", "An upgrade of the Distributed Switch version changes it for all hosts at once; upgrade in a maintenance window."),
        ("Symptoms", "The VDS status in the client shows Out of sync after a failed attempt.")),
}
for _n in range(60):
    FILES[f"vcf91-filler-{_n}.html"] = _page(f"Filler topic {_n}", (f"Configure filler item {_n} (p.{9000 + _n})",
                                                                      f"Open the settings of item {_n} and review the defaults."))


class TestAnAbbreviationTheDocumentsSpellOut(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        with tarfile.open(os.path.join(self.dir, "docs.tar"), "w") as archive:
            for name, body in FILES.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        demo_dryrun.build(2800)
        config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True, lean_tools=True,
                        turn_memory="global", kb_source=self.dir, kb_min_score=0.5)
        index = ApiIndex()
        index.add_spec(demo_dryrun.SPEC, "vcenter")
        self.svc = ToolService(config, index, demo_dryrun.Rest())
        self.svc.vim = demo_dryrun.Vim()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _ask(self, sentence):
        return slim_result(asyncio.run(self.svc.query(request=sentence, limit=15)))

    def test_vds_is_the_page_that_says_distributed_switch(self):
        for sentence in ("VDS 업그레이드 방법", "DVS 업그레이드 방법"):
            with self.subTest(sentence):
                head = str(self._ask(sentence).get("headline"))
                self.assertIn("324546", head, head)
                self.assertNotIn("찾지 못했습니다", head)


if __name__ == "__main__":
    unittest.main()
