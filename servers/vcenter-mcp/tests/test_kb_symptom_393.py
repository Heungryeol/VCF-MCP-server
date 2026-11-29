"""#394: the two document-list shapes A's #403 left out, and the admin's record of what that PR fixed.

Developer B's 119 document questions (159, 2026-11-09). A's rung 5'/5'' (#403) made the alarm-name symptom,
"<thing> 는 법", "<term> 가 뭐야" and the plain symptom document questions; this file keeps the sentences from the
159 screen as one ledger and adds the two shapes left for the admin: "지원 안 되는 … 목록" (KB 428874, the host
summary answered) and "빌드 번호 매핑표" (KB 86165, the Tools table answered) -- lists the product publishes, not
rows of this environment. The gateway's use of kb.alert_symptom is in gateway/tests/test_gateway.py.
"""
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from vcenter_mcp import host_info                           # noqa: E402
from vcenter_mcp.kb import KnowledgeBase                   # noqa: E402
from vcenter_mcp.kb import (_told_trouble, alert_symptom, asks_gpu_profile_kinds, expand_kb_terms,   # noqa: E402
                            sweep_beats_kb, wants_kb)


class TestTheSentencesFromThe159Screen(unittest.TestCase):
    """The ledger of B's sentences after #403: alarm names through alert_symptom, the rest through rung 5''."""

    def test_an_alarm_told_by_its_name_is_the_alert_symptom(self):
        for q in ("TRUSTED_ROOTS 인증서 만료 alarm 이 떠", "Operations 에 NSX password expired 경고가 계속 떠"):
            with self.subTest(q=q):
                self.assertTrue(alert_symptom(q), q)
                self.assertTrue(wants_kb(q), q)
                self.assertFalse(sweep_beats_kb(q), q)

    def test_a_plain_symptom_is_a_document_question_too(self):
        for q in ("vGPU 게스트 드라이버가 unlicensed 로 나와", "ESXi NTP 시간이 안 맞아", "VM 이 orphaned 로 보여",
                  "Tools 업그레이드하다 Windows 가 BSOD 났어"):
            with self.subTest(q=q):
                self.assertFalse(alert_symptom(q), q)       # no alert word: not the gateway's alarm route
                self.assertTrue(wants_kb(q), q)
                self.assertFalse(sweep_beats_kb(q), q)

    def test_a_record_or_state_question_about_the_same_alarm_stays_live(self):
        for q in ("TRUSTED_ROOTS 알람 지금 떠 있어?",            # 지금: a state
                  "Certificate Status 알람 몇 건이야",           # a count
                  "TRUSTED_ROOTS 알람 이력 보여줘",              # a record
                  "vCenter 알람 보여줘",                          # no symptom verb
                  "Datastore is running out of disk space 알람이 어떤 데이터스토어에서 발생하지?"):   # rung 2, where
            with self.subTest(q=q):
                self.assertFalse(alert_symptom(q), q)
                self.assertFalse(wants_kb(q), q)

    def test_a_korean_fault_word_or_a_usage_word_is_still_a_question_about_now(self):
        for q in ("오류가 났어", "NSX 에 오류 난 거 있어?", "장애 발생했어?",
                  "esx08 CPU 사용률이 너무 높아", "호스트 메모리 사용률이 너무 높아", "DFW 메모리 사용량이 너무 높아"):
            with self.subTest(q=q):
                self.assertFalse(alert_symptom(q), q)
                self.assertFalse(wants_kb(q), q)


class TestHowToSuffixConceptAndLostPassword(unittest.TestCase):
    """A's rung 5'' (#403), kept here as the 159 ledger."""

    def test_a_how_to_with_the_bare_suffix(self):
        for q in ("Recent Tasks 에 멈춘 작업 지우는 법", "VM 파일 잠금 걸린 호스트 찾는 법", "EVC 모드 켜는 법"):
            with self.subTest(q=q):
                self.assertTrue(wants_kb(q), q)

    def test_what_a_term_is_and_what_an_event_means(self):
        for q in ("CBT 가 뭐야?", "FQXSPMA0010J 이벤트가 무슨 뜻이야?", "vMotion 이 뭐야"):
            with self.subTest(q=q):
                self.assertTrue(wants_kb(q), q)
        # A named object stays live (the _CONCEPT guard), and so does a sentence without a subject marker.
        self.assertFalse(wants_kb("esx08 이 뭐야"))
        self.assertFalse(wants_kb("데이터스토어 여유 공간 보여줘"))

    def test_a_lost_password_is_a_symptom(self):
        for q in ("vCenter root 비밀번호 잊어버렸어", "vcenter root password 잊어버렸어", "ESXi root 비밀번호 분실"):
            with self.subTest(q=q):
                self.assertTrue(wants_kb(q), q)

    def test_the_products_own_lists(self):
        # "지원 안 되는 CPU 목록" and "빌드 번호 매핑표" are lists a document publishes, not rows of this environment.
        for q in ("ESX 9.0 에서 지원 안 되는 CPU 목록", "VMware Tools 빌드 번호 매핑표"):
            with self.subTest(q=q):
                self.assertTrue(wants_kb(q), q)
                self.assertFalse(sweep_beats_kb(q), q)
        # ... and the host-info route must not take the first one before the KB path (#394).
        self.assertFalse(host_info.asks_host_info("ESX 9.0 에서 지원 안 되는 CPU 목록"))
        self.assertTrue(host_info.asks_host_info("ESXi 호스트 정보"))
        self.assertFalse(wants_kb("호스트 목록"))
        self.assertFalse(wants_kb("VM 목록"))

    def test_the_same_words_about_this_environments_objects_stay_live(self):
        # A's review of #405: with the KB loaded, a bare 매핑표 opened the port-group manual for "VM 과 포트그룹 매핑표"
        # and a bare 지원 안 되는 opened the support-policy FAQ for "Tools 지원 안 되는 VM 목록" -- rows of this
        # environment (the VM's port group, tools_status, hardware version), not the product's lists.
        for q in ("VM 과 포트그룹 매핑표 보여줘", "VM 디스크 매핑표",
                  "지원 안 되는 하드웨어 버전의 VM 목록", "Tools 지원 안 되는 VM 목록", "이 환경에서 미지원 상태인 VM 몇 대야"):
            with self.subTest(q=q):
                self.assertFalse(wants_kb(q), q)
        # and the ones that ask for rows outright still let the sweep answer first
        for q in ("Tools 지원 안 되는 VM 목록", "이 환경에서 미지원 상태인 VM 몇 대야", "VM 과 포트그룹 매핑표 보여줘"):
            with self.subTest(q=q):
                self.assertTrue(sweep_beats_kb(q), q)


class TestTheNotesOnPr405(unittest.TestCase):
    """A's two low notes on #405 (2026-11-09)."""

    def test_a_named_object_makes_the_unsupported_list_this_environments(self):
        # "esx08 에서 지원 안 되는 장치" went to the documents and ended with "찾지 못했습니다"; a name is an object
        # of this environment as much as the word 호스트 is.
        self.assertFalse(wants_kb("esx08 에서 지원 안 되는 장치"))
        self.assertFalse(wants_kb("esx09 에서 지원 안 되는 하드웨어 버전"))
        # the product's own lists are unchanged, "ESX 9.0" and "NSX-T 3.2" are product words, not names
        for q in ("ESX 9.0 에서 지원 안 되는 CPU 목록", "ESXi 9.0 에서 지원 안 되는 하드웨어 알려줘",
                  "NSX-T 3.2 에서 지원 안 되는 기능 목록"):
            with self.subTest(q=q):
                self.assertTrue(wants_kb(q), q)

    def test_the_tools_version_table_is_searched_as_build_numbers(self):
        # KB 86165 is titled "Build numbers and versions of VMware Tools": 빌드 번호 reached it, 버전 매핑표 did not.
        self.assertIn("build", expand_kb_terms("VMware Tools 버전 매핑표 알려줘"))
        self.assertIn("numbers", expand_kb_terms("VMware Tools 버전 매핑표 알려줘"))
        # and only with Tools in front: the hardware version table is another page
        self.assertNotIn("numbers", expand_kb_terms("하드웨어 버전 매핑표"))
        self.assertNotIn("numbers", expand_kb_terms("ESXi 버전 매핑표"))


class TestTheRestOf394And396(unittest.TestCase):
    """What stayed open of #394 and #396 after #403 and #405 (2026-11-10)."""

    def test_the_profile_types_a_card_offers_are_the_vendors_page(self):
        # "L40S vGPU 프로파일 종류" was a VM table: 종류 and 프로파일 are inventory words.
        for q in ("L40S vGPU 프로파일 종류", "L40S 프로파일 종류 알려줘"):
            with self.subTest(q=q):
                self.assertTrue(asks_gpu_profile_kinds(q), q)
                self.assertTrue(wants_kb(q), q)
                self.assertFalse(sweep_beats_kb(q), q)

    def test_the_profiles_of_this_environment_stay_live(self):
        for q in ("vGPU 프로파일 종류", "VM 별 vGPU 프로파일 종류", "지금 쓰는 L40S 프로파일 종류", "ks-vro 의 L40S 프로파일 종류",
                  "esx08 L40S 프로파일 종류", "vgpu 쓰는 VM 의 L40S 프로파일 종류", "vGPU 프로파일 보여줘"):
            with self.subTest(q=q):
                self.assertFalse(asks_gpu_profile_kinds(q), q)
                self.assertFalse(wants_kb(q), q)

    def test_the_recommended_value_is_the_guidance(self):
        # "MTU 권장값이 얼마야?" found nothing: the manual's page is "Guidance to Set Maximum Transmission Unit".
        self.assertTrue(wants_kb("MTU 권장값이 얼마야?"))
        self.assertIn("transmission", expand_kb_terms("MTU 권장값이 얼마야?"))
        # the same words about now are this environment's
        self.assertFalse(wants_kb("현재 MTU 권장값 대비 우리 환경은?"))

    def test_a_symptom_told_as_it_stands_is_trouble(self):
        # The subject check withheld the page for "BSOD 났어" / "unlicensed 로 나와": the rare word was not on the
        # page the words chose, and a sentence with no trouble word is read as a how-to.
        for q in ("Tools 업그레이드하다 Windows 가 BSOD 났어", "vGPU 게스트 드라이버가 unlicensed 로 나와",
                  "ESXi NTP 시간이 안 맞아", "VM 이 orphaned 로 보여", "vMotion 이 실패해"):
            with self.subTest(q=q):
                self.assertTrue(_told_trouble(q), q)
        for q in ("VM 목록 보여줘", "CBT 가 뭐야?", "스냅샷 만드는 방법"):
            with self.subTest(q=q):
                self.assertFalse(_told_trouble(q), q)


def _page(title, sections):
    return ("<html><head><title>" + title + "</title></head><body>"
            + "".join(f"<h2>{head}</h2><p>{body}</p>" for head, body in sections) + "</body></html>")


class TestATroubleToldAsItStandsFindsItsArticle(unittest.TestCase):
    """"Tools 업그레이드하다 Windows 가 BSOD 났어" (#394/#397): the subject check read it as a how-to, and the
    VMware Tools pages that do not say BSOD were withheld; the page that does was the next-ranked one."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        files = {
            "kb-78016.html": _page("vnetflt.sys or vnetWFP Driver: Windows BSOD during VMware Tools upgrade", [
                ("Issue/Introduction", "Windows virtual machines may experience a BSOD or crash during or after a "
                                       "VMware Tools upgrade. Stop code PAGE FAULT IN NONPAGED AREA."),
                ("Resolution", "Remove the outdated vnetflt.sys driver left by the previous VMware Tools package "
                               "and upgrade VMware Tools again.")]),
            "vmtools-upgrading-vmware-tools.html": _page("Upgrading VMware Tools", [
                ("Upgrading VMware Tools", "Upgrade VMware Tools on a Windows virtual machine from the vSphere "
                                           "Client: select the virtual machine, choose Guest OS, and upgrade "
                                           "VMware Tools. Upgrading Windows guest tools needs a reboot.")]),
        }
        for n in range(300):   # filler, so BSOD is a rare word as in the real bundle
            files[f"kb-8{n:05d}.html"] = _page(f"Datastore capacity planning note {n}", [
                ("Resolution", f"Review datastore {n} capacity and check the cluster status before you add "
                               "virtual machines to the host.")])
        for n in range(60):    # and Tools and Windows are common ones: only BSOD is rare, as in the real bundle
            files[f"kb-7{n:05d}.html"] = _page(f"Windows guest note {n}", [
                ("Resolution", f"Update VMware Tools on the Windows guest {n}, then check the virtual machine.")])
        with tarfile.open(os.path.join(self.dir, "kb.tar"), "w") as archive:
            for name, body in files.items():
                data = body.encode()
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        self.kb = KnowledgeBase(source=self.dir, min_score=0.5).load()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_page_is_not_withheld_for_the_rare_word_it_does_not_say(self):
        # The pages chosen first are the Tools manual's; none says BSOD, so the subject check took them back and the
        # sentence got "찾지 못했습니다" although KB 78016 was in the corpus (the real bundle ranks it first, x1.15).
        manual = [{"kb_id": "vmtools-upgrading-vmware-tools", "section": "Upgrading VMware Tools",
                   "excerpt": "Upgrade VMware Tools on a Windows virtual machine from the vSphere Client."}]
        self.assertFalse(self.kb._misses_subject("Tools 업그레이드하다 Windows 가 BSOD 났어", manual))
        # the same sentence as a how-to, with nothing gone wrong, is still held to its rare word
        self.assertTrue(self.kb._misses_subject("Tools 업그레이드하는 방법 BSOD 에 대해 알려줘", manual))
        out = self.kb.answer("Tools 업그레이드하다 Windows 가 BSOD 났어", max_chars=2400, lean=True)
        self.assertIsNotNone(out)


if __name__ == "__main__":
    unittest.main()
