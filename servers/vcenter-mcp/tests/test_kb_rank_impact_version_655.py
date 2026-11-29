"""#655 K-01·K-02·K-07: impact questions and a version raised -- the article that won was not about the question.

- "VCF Operations 가 다운되면 라이선스에 어떤 영향을 미쳐?" opened p.2657 Add a License, though KB 443240 is titled with the
  sentence: "영향" and "다운되면" reached the index as nothing, so the title words that tell the two apart were not searched.
- "vCenter 재부팅하면 무슨 영향이 있어?" opened KB 372113, a /storage/seat failure after a reboot, over KB 378125 "Best
  practices when rebooting vCenter": the index does not stem, and the glossary gave "reboot" only.
- "vCenter 버전 올리기" opened KB 318864, the host-profile error "unsupported version ... while upgrading vCenter": the version
  raised was searched (twice) and counted as the sentence's subject noun.

A pasted error message ("The selected cluster is not compatible with the current configuration" -> KB 313843) is not handled
here: the first two designs withheld or replaced the right article for English symptoms (#682 R682-1·2·5, R682r2-1·2), and the
admin moved it after the demo (#655). The bundle class keeps the English symptoms those reviews found answered right on main.

The bundle tests run the way kb_line.py builds the service: the defects only show with real articles.
"""
import asyncio
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
KBDIR = os.path.join(REPO, "kb", "vcenter")
from vcenter_mcp import kb


class TestTheImpactWords(unittest.TestCase):

    def test_a_question_about_what_would_happen_gets_the_documents_word_for_impact(self):
        self.assertEqual(kb.impact_terms("라이선스 만료되면 무슨 영향이 있어?"), ["impact"])

    def test_a_thing_that_goes_down_is_downtime_too(self):
        for q in ("VCF Operations 가 다운되면 라이선스에 어떤 영향을 미쳐?", "라이선스 서버 다운되면 어떤 영향이 있나요?",
                  "vCenter 에서 라이선스 서버 다운 시 영향 보여줘"):
            with self.subTest(q=q):
                self.assertEqual(kb.impact_terms(q), ["impact", "downtime"])

    def test_a_download_or_a_shutdown_is_not_downtime(self):
        self.assertEqual(kb.impact_terms("패치 파일 다운로드 받으면 어떤 영향이 있어?"), ["impact"])
        self.assertEqual(kb.impact_terms("셧다운된 호스트 켜면 어떤 영향이 있어?"), ["impact"])

    def test_the_impact_on_this_environment_now_gets_nothing(self):
        for q in ("영향 받는 VM", "이번 장애 영향 알려줘", "인증서 교체 영향", "vCenter 버전 올리기"):
            with self.subTest(q=q):
                self.assertEqual(kb.impact_terms(q), [])
                self.assertNotIn("impact", kb.expand_kb_terms(q))

    def test_a_reboot_asked_about_reaches_the_titles_that_say_rebooting(self):
        self.assertEqual(kb.impact_terms("vCenter 재부팅하면 무슨 영향이 있어?"), ["impact", "rebooting"])
        self.assertIn("rebooting", kb.expand_kb_terms("vCenter 재부팅하면 무슨 영향이 있어?"))

    def test_a_reboot_asked_how_is_left_as_it_was(self):
        # Given to every reboot sentence, "VM 재부팅 방법" and "관리 도메인 재부팅 절차" went to the vCenter reboot article.
        for q in ("VM 재부팅 방법", "관리 도메인 재부팅 절차", "ESXi 호스트가 계속 재부팅돼"):
            with self.subTest(q=q):
                self.assertNotIn("rebooting", kb.expand_kb_terms(q))


class TestAVersionRaised(unittest.TestCase):

    def test_raising_a_version_is_asking_how(self):
        for q in ("vCenter 버전 올리기", "vCenter 버전 업그레이드 절차", "vCenter 버전 올리는 방법", "NSX 버전 올리기"):
            with self.subTest(q=q):
                self.assertTrue(kb.version_raised(q))

    def test_a_release_named_a_version_asked_or_an_order_is_not(self):
        for q in ("ESXi 버전을 9.1 로 올리기", "vCenter 버전 올려줘", "vCenter 버전이 어떻게 돼?", "vCenter 업그레이드 절차 알려줘"):
            with self.subTest(q=q):
                self.assertFalse(kb.version_raised(q))

    def test_the_version_raised_is_not_a_subject_noun(self):
        self.assertEqual(kb.subject_groups("vCenter 버전 올리기"), ())
        self.assertTrue(kb.subject_groups("vCenter 버전 확인 방법"))

    def test_a_parts_own_version_is_the_thing_upgraded_not_a_version_raised(self):
        # R682-3: "분산 스위치 버전 올리기" lost p.2620 "Upgrade vSphere Distributed Switch Versions" to KB 324546.
        for q in ("분산 스위치 버전 올리기", "vDS 버전 업그레이드 방법", "하드웨어 버전 업그레이드 시 영향", "VM 하드웨어 버전 업그레이드 방법",
                  "가상 하드웨어 버전 올리는 방법", "VMFS 버전 업그레이드", "VMware Tools 버전 업그레이드 방법", "디스크 포맷 버전 업그레이드",
                  "분산 스위치의 버전 업그레이드", "VM 버전 올리기 대상"):
            with self.subTest(q=q):
                self.assertFalse(kb.version_raised(q))

    def test_a_products_version_is_still_raised(self):
        for q in ("NSX Edge 버전 업그레이드 방법", "esx08 버전 올리기", "vSphere 7 버전 올리기", "NSX 매니저 버전 올리기"):
            with self.subTest(q=q):
                self.assertTrue(kb.version_raised(q))

    def test_a_part_written_as_one_word_with_what_it_belongs_to_is_a_part(self):
        # R682r2-4: "분산스위치" was read as a product, and its version was taken out of the search.
        for q in ("분산스위치 버전 올리기", "가상하드웨어 버전 업그레이드", "가상머신 버전 올리기", "분산 스위치의 버전 업그레이드",
                  "vDS 버전 업그레이드 방법"):
            with self.subTest(q=q):
                self.assertFalse(kb.version_raised(q))
                self.assertTrue(kb.part_version_raised(q))
        self.assertFalse(kb.part_version_raised("vCenter 버전 올리기"))

    def test_an_end_of_support_is_not_a_version_raised(self):
        # R682r2-3: with the version taken out, "ESXi 7.0 지원 종료 후 버전 업그레이드 방법" opened KB 88698 (Mac hardware).
        for q in ("ESXi 7.0 지원 종료 후 버전 업그레이드 방법", "ESXi 7 지원 종료 후 버전 올리기", "vSphere 7 EoGS 이후 버전 올리기",
                  "vCenter 7 end of general support 전에 버전 올리는 방법", "지원이 끝난 ESXi 버전 업그레이드"):
            with self.subTest(q=q):
                self.assertFalse(kb.version_raised(q))
                self.assertFalse(kb.part_version_raised(q))

    def test_the_switch_and_the_disk_format_get_the_plural_their_pages_are_titled_with(self):
        self.assertEqual(kb.part_version_terms("분산 스위치의 버전 업그레이드"), ["versions"])
        self.assertEqual(kb.part_version_terms("디스크 포맷 버전 업그레이드"), ["versions"])
        # "vDS" is tokenised "v" "ds": the switch's name comes with it.
        self.assertEqual(kb.part_version_terms("vDS 버전 업그레이드 방법"), ["versions", "distributed", "switch"])
        self.assertIn("versions", kb.expand_kb_terms("분산스위치 버전 올리기"))

    def test_the_other_parts_and_the_products_get_no_plural(self):
        # Given to "VM 하드웨어 버전 업그레이드 방법", "versions" opened p.8725, a Python client example.
        for q in ("VM 하드웨어 버전 업그레이드 방법", "VMware Tools 버전 업그레이드 방법", "VMFS 버전 업그레이드", "vCenter 버전 올리기",
                  "분산 스위치 버전 알려줘"):
            with self.subTest(q=q):
                self.assertEqual(kb.part_version_terms(q), [])
                self.assertNotIn("versions", kb.expand_kb_terms(q))


class TestTheWordsAnEndOfSupportAndAnUpdateAre(unittest.TestCase):
    """#764 K-38 (#682 R682r3-3): removing 단종, eol or 만료 from _SUPPORT_ENDED, or 업데이트 from _VERSION_RAISED, passed
    every test -- no sentence said them."""

    def test_an_end_of_support_said_any_way_is_no_version_raised(self):
        for q in ("EoL 된 ESXi 버전 업그레이드 방법", "단종된 서버에서 ESXi 버전 올리기", "지원 만료된 ESXi 버전 업그레이드 방법"):
            with self.subTest(q=q):
                self.assertFalse(kb.version_raised(q))

    def test_an_update_is_a_version_raised(self):
        self.assertTrue(kb.version_raised("vCenter 8 버전 업데이트 방법"))


def service():
    import demo_dryrun
    from vcenter_mcp.config import Config
    from vcenter_mcp.spec_index import ApiIndex
    from vcenter_mcp.tools import ToolService
    demo_dryrun.build(2800)
    index = ApiIndex()
    index.add_spec(demo_dryrun.SPEC, "vcenter")
    config = Config(vc_host="vc", vc_user="u", vc_password="p", max_response_chars=2800, enable_vim=True,
                    lean_tools=True, turn_memory="none", kb_source=KBDIR, kb_response_chars=2400, kb_translate="all")
    svc = ToolService(config, index, demo_dryrun.Rest())
    svc.vim = demo_dryrun.Vim()
    return svc


@unittest.skipUnless(os.path.isdir(KBDIR) and any(n.endswith((".tar", ".tar.gz")) for n in os.listdir(KBDIR)),
                     "kb/vcenter bundle not in this checkout")
class TestWithTheVcenterBundle(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.svc = service()

    def headline(self, q):
        return asyncio.run(self.svc.query(request=q, limit=20)).get("headline") or ""

    def test_the_article_titled_with_the_impact_asked_is_the_answer(self):
        for q in ("VCF Operations 가 다운되면 라이선스에 어떤 영향을 미쳐?", "라이선스 서버 다운되면 어떤 영향이 있나요?",
                  "라이선스 서버 끊기면 vCenter 영향 있어?"):
            with self.subTest(q=q):
                self.assertTrue(self.headline(q).startswith("KB 443240"), self.headline(q))

    def test_a_vcenter_reboot_opens_the_rebooting_best_practices_not_one_failure(self):
        self.assertTrue(self.headline("vCenter 재부팅하면 무슨 영향이 있어?").startswith("KB 378125"))

    def test_a_licence_expiry_opens_the_licensing_model_not_the_sts_certificate(self):
        self.assertIn("p.2635", self.headline("라이선스 만료되면 무슨 영향이 있어?"))

    def test_raising_the_vcenter_version_opens_the_upgrade_chapter(self):
        for q in ("vCenter 버전 올리기", "vCenter 버전 올리는 방법"):
            with self.subTest(q=q):
                self.assertIn("p.2581", self.headline(q))
        # The chapter's steps page: the same chapter "vCenter 업그레이드 절차 알려줘" opens (#460).
        self.assertRegex(self.headline("vCenter 버전 업그레이드 절차"), r"p\.25(81|89)\b")

    def test_a_release_named_still_opens_the_esxi_patch_article(self):
        self.assertTrue(self.headline("ESXi 버전을 9.1 로 올리기").startswith("KB 343840"))

    def test_a_symptom_or_a_question_in_english_is_searched_as_before(self):
        # R682-1: these three were "not found", and the third then went to the Logs tool (not_available_yet).
        for q in ("How to fix vCenter not responding?", "vCenter HA failover not working 해결 방법",
                  "vSphere Client login failed after upgrade 해결"):
            with self.subTest(q=q):
                out = asyncio.run(self.svc.query(request=q, limit=20))
                self.assertEqual(out.get("source"), "kb", out.get("error"))
                self.assertNotIn("찾지 못했습니다", out.get("headline") or "")

    def test_the_distributed_switch_version_opens_its_upgrade_page(self):
        # R682-3: KB 324546 (DVS 6.5 known issues) once "version" was taken out. R682r2-4: the other ways to write it went
        # there on main too -- "versions" is the page title's word.
        for q in ("분산 스위치 버전 올리기", "분산스위치 버전 올리기", "분산 스위치의 버전 업그레이드", "vDS 버전 업그레이드 방법",
                  "vDS 버전 올리기"):
            with self.subTest(q=q):
                self.assertIn("p.2620 · Upgrade vSphere Distributed Switch Versions", self.headline(q))
        self.assertIn("p.2620 · Upgrade vSAN On-Disk Format Versions", self.headline("디스크 포맷 버전 업그레이드"))

    def test_an_end_of_support_upgrade_is_searched_as_on_main(self):
        # R682r2-3: KB 88698 (Mac hardware discontinuation) and KB 313460 (a weak-certificate precheck) with the version taken
        # out; main opened KB 316004 and KB 343840. #679 (K-06) answers these with the end-of-support list.
        self.assertNotIn("KB 88698", self.headline("ESXi 7.0 지원 종료 후 버전 업그레이드 방법"))
        self.assertNotIn("KB 313460", self.headline("ESXi 7 지원 종료 후 버전 올리기"))

    def test_another_products_version_raised_is_searched_as_on_main(self):
        # R682r3-1: only the products listed in _VERSIONED_PRODUCT have the version taken out -- "VCF Operations 버전 업그레이드
        # 방법" opened Operations for Networks' pages over main's p.2540 (and Avi, Photon OS, VCSA, vROps went elsewhere).
        for q in ("VCF Operations 버전 업그레이드 방법", "Avi 버전 업그레이드", "Photon OS 버전 업그레이드", "GPU Operator 버전 올리기"):
            with self.subTest(q=q):
                self.assertFalse(kb.version_raised(q))
        self.assertIn("p.2540", self.headline("VCF Operations 버전 업그레이드 방법"))

    def test_the_host_not_responding_article_answers_the_symptom_told_as_a_sentence(self):
        # Kept as on main for the pasted-message redesign (#655). R682r2-1·2: the three-word runs of a sentence written with
        # its small words ("host IS not responding IN THE cluster") shared none with the title "ESXi host not responding or
        # disconnected", and the runs a lower article shared ("to the cluster", "is not responding") opened the vSAN witness
        # page or KB 312831.
        for q in ("host is not responding in the cluster 해결방법", "the host is not responding 상태야",
                  "Cannot add the host to the cluster because it is not responding",
                  "The remote host is not responding to the connection request"):
            with self.subTest(q=q):
                self.assertTrue(self.headline(q).startswith("KB 344682"), self.headline(q))

    def test_an_impact_question_about_another_thing_does_not_open_the_licence_downtime_article(self):
        # R682-4: "impact" and "downtime" alone picked KB 443240 for any "다운되면 영향".
        for q in ("SSO 다운되면 어떤 영향이 있어?", "vCenter 셧다운하면 무슨 영향이 있어?", "NTP 서버가 다운되면 어떤 영향이 있어?"):
            with self.subTest(q=q):
                self.assertFalse(self.headline(q).startswith("KB 443240"), self.headline(q))
        # ... and a page they only moved up stays: the upgrade chapter, not the REST API book's p.8477.
        self.assertIn("p.2581", self.headline("vCenter 업그레이드 시 서비스 중단 영향 있어?"))

    def test_the_impact_form_line_of_a_kb_article_moves_nothing_up(self):
        # #764 K-38 (#682 R682r3-2): Broadcom's "Impact/Risks:" line put KB 318653 (an isolation address error) first for
        # "HA 를 끄면 무슨 영향" where main found nothing, and KB 313044 over main's KB 373078.
        for q in ("HA 를 끄면 무슨 영향", "HA 를 끄면 영향 있어?"):
            with self.subTest(q=q):
                self.assertIn("찾지 못했습니다", self.headline(q))
        self.assertTrue(self.headline("vSphere HA 끄면 무슨 영향이 있어?").startswith("KB 373078"))
        self.assertTrue(kb._impact_only_in_form(kb.Section("kb-1", "HA agent error", "Additional Information",
                                                           "Impact/Risks: HA agent cannot", "kb"), ["impact"]))
        self.assertFalse(kb._impact_only_in_form(kb.Section("kb-1", "t", "h", "Impact/Risks: the impact on VMs", "kb"),
                                                 ["impact"]))

    def test_a_summary_weighs_the_impact_words_as_the_answer_does(self):
        # R682r3-2: the "요약해줘" path searched without the check above and mapped KB 443240 again (main: p.6666).
        out = asyncio.run(self.svc.query(request="SSO 다운되면 무슨 영향인지 요약해줘", limit=20))
        self.assertNotIn("443240", out.get("headline") or "")
        self.assertIn("p.6666", out.get("headline") or "")
        # A summary whose article is titled with the impact asked still maps it.
        self.assertIn("443240", self.headline("VCF Operations 가 다운되면 라이선스에 어떤 영향인지 요약해줘"))


if __name__ == "__main__":
    unittest.main()
